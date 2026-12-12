"""Paired, interleaved A/B latency experiment for one backend change.

Each question is sent to both arms, one after the other, never concurrently. Which arm
goes first is randomized per question with an equal split, so drift in the remote model
or shared disk caches affects both arms alike. Only the question text is sent; dataset
labels are never used here (score offline with summarize_ab.py).

Default arms compare clip extraction inline (before generation) with clip extraction
overlapped with generation (MEDIX_CLIP_MODE). Everything else must be identical: the
runner aborts if the arms report different effective settings.

    python -m development.evaluation.run_ab --output data/performance/ab-clip-v1 --dry-run
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPLIT_SIZES = {"train": 2710, "val": 145, "test": 155}
DEFAULT_ARMS = {"inline": {"MEDIX_CLIP_MODE": "inline"}, "overlap": {"MEDIX_CLIP_MODE": "overlap"}}
# Each experiment: its two arms (environment overrides) and the /api/health settings allowed to differ.
EXPERIMENTS = {
    "clip": {"arms": DEFAULT_ARMS, "varied": {"clip_mode"}},
    # Today's default (fixed 0.8 rule over the top 5) vs the fine-tuned learned selector v2 with the
    # confidence gate in "warn" mode (every question answered; low-confidence answers flagged).
    "selector": {
        "arms": {
            "rule": {
                "MEDIX_SOURCE_SELECTOR": "off",
                "MEDIX_CONFIDENCE_GATE": "off",
                "MEDIX_CLIP_RERANK": "off",
            },
            "v2": {
                "MEDIX_SOURCE_SELECTOR": "on",
                "MEDIX_CONFIDENCE_GATE": "on",
                "MEDIX_CONFIDENCE_GATE_MODE": "warn",
                "MEDIX_CLIP_RERANK": "off",
            },
        },
        "varied": {
            "source_selector",
            "retrieval_weight",
            "top_k",
            "confidence_threshold",
            "confidence_action",
        },
    },
}
RECORDED_ENV = (
    "ASU_RC_MODEL",
    "MEDIX_CONFIG",
    "MEDIX_FEATURE_CACHE",
    "MEDIX_VIDEO_CACHE",
    "MEDIX_TRANSCRIPT_CACHE",
    "MEDIX_VIDEO_CATALOG",
    "MEDIX_SUPPORTED_VIDEO_COLLECTION",
    "MEDIX_MAX_EVIDENCE_CANDIDATES",
    "MEDIX_VISION_PROVIDER",
    "MEDIX_SELECTION_RETRIEVAL_WEIGHT",
)


def dump(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n")


def append(path: Path, value) -> None:
    with path.open("a") as handle:
        handle.write(json.dumps(value) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def records(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def file_sha256(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def manifest(splits: list[str], limit: int | None) -> list[dict]:
    rows = []
    for split in splits:
        values = json.loads((ROOT / "MedVidQA" / f"{split}.json").read_text())
        if len(values) != SPLIT_SIZES[split]:
            raise ValueError(f"{split}.json has {len(values)} rows, expected {SPLIT_SIZES[split]}")
        for index, value in enumerate(values[:limit] if limit else values):
            rows.append(
                {
                    "split": split,
                    "sample_id": value["sample_id"],
                    "dataset_index": index,
                    "question": value["question"],
                }
            )
    if len({(r["split"], r["sample_id"]) for r in rows}) != len(rows):
        raise ValueError("duplicate dataset keys in manifest")
    return rows


def balanced_orders(count: int, arms: list[str], seed: int) -> list[list[str]]:
    """Each arm goes first for half the questions (one extra if the count is odd)."""
    firsts = [arms[i % 2] for i in range(count)]
    random.Random(seed).shuffle(firsts)
    return [[first, arms[1] if first == arms[0] else arms[0]] for first in firsts]


def warmup_questions(count: int) -> list[str]:
    """Train questions from the end of the file, used only to warm each process."""
    values = json.loads((ROOT / "MedVidQA" / "train.json").read_text())
    return [value["question"] for value in values[-count:]] if count else []


def backend_source_sha256() -> str:
    digest = hashlib.sha256()
    for file in sorted((ROOT / "backend").rglob("*.py")):
        digest.update(str(file.relative_to(ROOT)).encode())
        digest.update(file.read_bytes())
    return digest.hexdigest()


def git_commit() -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "backend"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip() + ("+dirty-backend" if dirty.stdout.strip() else "")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def get_json(url: str, timeout: float = 2.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.load(response)


def post_query(port: int, question: str, request_id: str, timeout: int):
    body = json.dumps({"query": question}).encode()
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/query",
        data=body,
        headers={"Content-Type": "application/json", "x-medix-request-id": request_id},
        method="POST",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read()
            status = response.status
    except urllib.error.HTTPError as error:
        payload, status = error.read(), error.code
    elapsed_ms = (time.perf_counter() - started) * 1000
    return status, payload, elapsed_ms


class Arm:
    def __init__(self, name: str, overrides: dict[str, str], out: Path, server: str):
        self.name = name
        self.overrides = overrides
        self.dir = out / name
        self.server = server
        self.port = free_port()
        self.process = None
        self.log = None
        self.health = None
        self.startup_ms = None

    def start(self, session: str) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.update(
            MEDIX_PERFORMANCE_ENABLED="1",
            MEDIX_PERFORMANCE_LOG=str(self.dir / "backend.jsonl"),
            MEDIX_RESEARCH_ARTIFACTS=str(self.dir / "artifacts"),
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            **self.overrides,
        )
        self.log = (self.dir / f"server-{session}.log").open("w")
        self.started_at = time.perf_counter()
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                self.server,
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "--no-access-log",
            ],
            cwd=ROOT,
            env=env,
            stdout=self.log,
            stderr=self.log,
        )

    def wait_healthy(self, limit_seconds: float) -> None:
        while time.perf_counter() - self.started_at < limit_seconds:
            if self.process.poll() is not None:
                raise RuntimeError(f"{self.name} backend exited; inspect {self.dir}/server-*.log")
            try:
                self.health = get_json(f"http://127.0.0.1:{self.port}/api/health")
                break
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                time.sleep(0.5)
        self.startup_ms = (time.perf_counter() - self.started_at) * 1000
        if not self.health or self.health.get("status") != "healthy":
            raise RuntimeError(f"{self.name} backend not healthy: {self.health}")

    def effective(self) -> dict:
        return self.health.get("canonical_pipeline", {}).get("effective") or {}

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.log:
            self.log.close()


def check_arms(arms: list[Arm], varied: set[str] = frozenset({"clip_mode"})) -> None:
    """Abort unless the arms differ only in the settings the experiment changes."""
    for arm in arms:
        effective = arm.effective()
        if not effective:
            raise RuntimeError(
                f"{arm.name}: /api/health has no effective settings; deploy current backend code"
            )
        expected = arm.overrides.get("MEDIX_CLIP_MODE")
        if expected and effective.get("clip_mode") != expected:
            raise RuntimeError(
                f"{arm.name}: backend reports clip_mode={effective.get('clip_mode')}, expected {expected}"
            )
        selector = arm.overrides.get("MEDIX_SOURCE_SELECTOR")
        if selector == "off" and effective.get("source_selector"):
            raise RuntimeError(
                f"{arm.name}: expected no learned selector, backend reports {effective['source_selector']}"
            )
        if selector == "on" and not str(effective.get("source_selector") or "").startswith(
            "learned-source-selector-v2"
        ):
            raise RuntimeError(
                f"{arm.name}: expected selector v2, backend reports {effective.get('source_selector')}"
            )
        if selector is not None and effective.get("visual_rerank"):
            raise RuntimeError(f"{arm.name}: CLIP re-ranking is on; both arms must run text-only")
    first = {k: v for k, v in arms[0].effective().items() if k not in varied}
    for arm in arms[1:]:
        other = {k: v for k, v in arm.effective().items() if k not in varied}
        if other != first:
            raise RuntimeError(f"Arms differ beyond the tested change: {first} vs {other}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--splits", default="val,test", help="comma-separated: train,val,test")
    parser.add_argument(
        "--limit", type=int, default=None, help="first N questions per split (pilot)"
    )
    parser.add_argument("--seed", type=int, default=572)
    parser.add_argument(
        "--warmup", type=int, default=3, help="unscored train questions per arm at startup"
    )
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--startup-timeout", type=int, default=1800)
    parser.add_argument("--server", default="backend.app:app", help="ASGI app (tests use a stub)")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--experiment", choices=sorted(EXPERIMENTS), default="clip")
    args = parser.parse_args()
    arms_spec = EXPERIMENTS[args.experiment]["arms"]

    splits = [s.strip() for s in args.splits.split(",") if s.strip()]
    if not splits or any(s not in SPLIT_SIZES for s in splits):
        parser.error("--splits must name train, val and/or test")
    rows = manifest(splits, args.limit)
    arm_names = list(arms_spec)
    orders = balanced_orders(len(rows), arm_names, args.seed)
    for row, order in zip(rows, orders, strict=True):
        row["order"] = order
    if args.dry_run:
        firsts = {name: sum(r["order"][0] == name for r in rows) for name in arm_names}
        print(
            json.dumps(
                {
                    "questions": len(rows),
                    "requests": 2 * len(rows),
                    "splits": splits,
                    "first_arm_counts": firsts,
                    "warmup_per_arm": args.warmup,
                    "requests_sent": 0,
                }
            )
        )
        return

    import fcntl

    import yaml

    from development.evaluation.single_question import safe_settings

    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=args.resume)
    lock = (out / "run.lock").open("w")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    config = Path(os.environ.get("MEDIX_CONFIG", str(ROOT / "backend/config.yaml")))
    collection = os.environ.get("MEDIX_SUPPORTED_VIDEO_COLLECTION")
    protocol = {
        "experiment": "paired interleaved A/B",
        "experiment_name": args.experiment,
        "arms": arms_spec,
        "manifest": rows,
        "seed": args.seed,
        "warmup_questions_per_arm": args.warmup,
        "backend_source_sha256": backend_source_sha256(),
        "git_commit": git_commit(),
        "config": safe_settings(yaml.safe_load(config.read_text())) if config.is_file() else None,
        "environment": {name: os.getenv(name) for name in RECORDED_ENV},
        "supported_collection_sha256": file_sha256(Path(collection)) if collection else None,
        "timeout_seconds": args.timeout,
        "concurrency": 1,
        "scope": "backend HTTP only; arms never run concurrently",
        "automatic_retries": 0,
        "server": args.server,
    }
    protocol_path = out / "protocol.json"
    if protocol_path.exists():
        saved = json.loads(protocol_path.read_text())
        saved.pop("git_commit", None)
        current = {k: v for k, v in protocol.items() if k != "git_commit"}
        if saved != current:
            raise SystemExit(
                "Protocol changed (code, config, data or manifest); use a new output directory"
            )
    else:
        dump(protocol_path, protocol)

    results_path, attempts_path = out / "results.jsonl", out / "attempts.jsonl"
    finished = {r["request_id"] for r in records(results_path)}
    for attempt in records(attempts_path):
        if attempt["request_id"] not in finished:
            append(
                results_path,
                {
                    **attempt,
                    "outcome": "interrupted",
                    "client_elapsed_ms": None,
                    "note": "No final client record; outcome unknown, not retried",
                },
            )
    done = {(r["split"], r["sample_id"], r["arm"]) for r in records(results_path)}
    pending = [
        (row, arm)
        for row in rows
        for arm in row["order"]
        if (row["split"], row["sample_id"], arm) not in done
    ]
    if not pending:
        print(f"Coverage complete: {len(done)}/{2 * len(rows)} requests. Nothing sent.")
        return

    session = uuid.uuid4().hex
    arms = {name: Arm(name, overrides, out, args.server) for name, overrides in arms_spec.items()}
    try:
        for arm in arms.values():  # start together; startup is not part of the comparison
            arm.start(session)
        for arm in arms.values():
            arm.wait_healthy(args.startup_timeout)
        check_arms(list(arms.values()), EXPERIMENTS[args.experiment]["varied"])
        for arm in arms.values():
            warm = []
            for question in warmup_questions(args.warmup):
                status, _payload, elapsed = post_query(
                    arm.port, question, uuid.uuid4().hex, args.timeout
                )
                warm.append({"http_status": status, "client_elapsed_ms": elapsed})
            append(
                out / "sessions.jsonl",
                {
                    "session_id": session,
                    "arm": arm.name,
                    "startup_ms": arm.startup_ms,
                    "warmup": warm,
                    "host": platform.node(),
                    "platform": platform.platform(),
                    "python": sys.version,
                    "health": arm.health,
                },
            )
        total = 2 * len(rows)
        for row, arm_name in pending:
            arm = arms[arm_name]
            request_id = uuid.uuid4().hex
            item = {
                "split": row["split"],
                "sample_id": row["sample_id"],
                "dataset_index": row["dataset_index"],
                "question": row["question"],
                "arm": arm_name,
                "position": row["order"].index(arm_name) + 1,
                "request_id": request_id,
                "session_id": session,
                "attempt": 1,
            }
            append(attempts_path, item)
            folder = out / "requests" / request_id
            folder.mkdir(parents=True)
            try:
                status, payload, elapsed = post_query(
                    arm.port, row["question"], request_id, args.timeout
                )
            except (TimeoutError, urllib.error.URLError, ConnectionError) as error:
                append(
                    results_path,
                    {
                        **item,
                        "outcome": "timeout" if isinstance(error, TimeoutError) else "error",
                        "client_elapsed_ms": None,
                        "error": type(error).__name__,
                    },
                )
                raise RuntimeError(
                    "Client failure: stopped to avoid overlapping work. Resume explicitly."
                ) from error
            (folder / "response.json").write_bytes(payload)
            try:
                body = json.loads(payload)
            except ValueError:
                body = {}
            outcome = body.get("status", "unclassified") if status == 200 else "error"
            append(
                results_path,
                {
                    **item,
                    "outcome": outcome,
                    "http_status": status,
                    "client_elapsed_ms": elapsed,
                    "selected_video_id": body.get("video_id"),
                    "start_seconds": body.get("start_seconds"),
                    "end_seconds": body.get("end_seconds"),
                    "confidence": body.get("confidence"),
                    "citation_count": len(body.get("citations") or []),
                    "abstention_reason": body.get("abstention_reason"),
                    "low_confidence": body.get("low_confidence"),
                    "answer": body.get("response"),
                },
            )
            done.add((row["split"], row["sample_id"], arm_name))
            print(
                f"{len(done)}/{total} {row['split']}:{row['sample_id']} {arm_name} {outcome} {elapsed / 1000:.2f}s",
                flush=True,
            )
    finally:
        for arm in arms.values():
            arm.stop()


if __name__ == "__main__":
    main()
