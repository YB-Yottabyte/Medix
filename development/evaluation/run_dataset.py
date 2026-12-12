"""Sequential backend benchmark. Never sends dataset labels to inference."""

import argparse
import hashlib
import json
import os
import platform
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def dump(p, v):
    p.write_text(json.dumps(v, indent=2) + "\n")


def append(p, v):
    with p.open("a") as f:
        f.write(json.dumps(v) + "\n")
        f.flush()
        os.fsync(f.fileno())


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--mode", choices=["pilot", "full"], required=True)
    a.add_argument("--output", type=Path, required=True)
    a.add_argument("--resume", action="store_true")
    a.add_argument("--dry-run", action="store_true")
    a.add_argument("--timeout", type=int, default=600)
    args = a.parse_args()
    if args.timeout <= 0:
        a.error("timeout must be positive")
    rows = []
    for split, expected, limit in [("train", 2710, 14), ("val", 145, 3), ("test", 155, 3)]:
        values = json.loads((ROOT / "MedVidQA" / f"{split}.json").read_text())
        assert len(values) == expected
        for index, v in enumerate(values if args.mode == "full" else values[:limit]):
            rows.append(
                {
                    "split": split,
                    "sample_id": v["sample_id"],
                    "dataset_index": index,
                    "question": v["question"],
                }
            )
    assert len({(r["split"], r["sample_id"]) for r in rows}) == len(rows)
    if args.dry_run:
        print(
            json.dumps(
                {
                    "mode": args.mode,
                    "questions": len(rows),
                    "selection": "first 14 train, 3 val, 3 test"
                    if args.mode == "pilot"
                    else "all train, val, test",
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
    source = hashlib.sha256()
    for file in sorted((ROOT / "backend").rglob("*.py")):
        source.update(str(file.relative_to(ROOT)).encode())
        source.update(file.read_bytes())
    env_names = [
        "ASU_RC_MODEL",
        "MEDIX_FEATURE_CACHE",
        "MEDIX_VIDEO_CACHE",
        "MEDIX_TRANSCRIPT_CACHE",
        "MEDIX_VIDEO_CATALOG",
        "MEDIX_MAX_EVIDENCE_CANDIDATES",
        "MEDIX_VISION_PROVIDER",
    ]
    protocol = {
        "mode": args.mode,
        "manifest": rows,
        "backend_source_sha256": source.hexdigest(),
        "config": safe_settings(yaml.safe_load(config.read_text())),
        "environment": {k: os.getenv(k) for k in env_names},
        "timeout_seconds": args.timeout,
        "scope": "backend HTTP only",
        "concurrency": 1,
        "warmup_queries": 0,
        "cache_policy": "reuse available disk caches and process caches; first request per process labelled separately",
        "automatic_retries": 0,
    }
    if (out / "protocol.json").exists():
        assert (
            json.loads((out / "protocol.json").read_text()) == protocol
        ), "Protocol changed; use a new output directory"
    else:
        dump(out / "protocol.json", protocol)
    results = out / "results.jsonl"
    started = out / "attempts.jsonl"

    def records(p):
        if not p.exists():
            return []
        return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]

    finished = {r["request_id"] for r in records(results)}
    for r in records(started):
        if r["request_id"] not in finished:
            append(
                results,
                {
                    **r,
                    "outcome": "interrupted",
                    "answer": None,
                    "client_elapsed_ms": None,
                    "note": "Previous attempt has no final client record; not automatically retried",
                },
            )
    done = {(r["split"], r["sample_id"]) for r in records(results)}
    pending = [r for r in rows if (r["split"], r["sample_id"]) not in done]
    if not pending:
        print(f"Coverage complete: {len(done)}/{len(rows)}. No requests sent.")
        return
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    session = uuid.uuid4().hex
    env = os.environ.copy()
    env.update(
        MEDIX_PERFORMANCE_ENABLED="1",
        MEDIX_PERFORMANCE_LOG=str(out / "backend.jsonl"),
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        MEDIX_RESEARCH_ARTIFACTS=str(out / "artifacts"),
    )
    proc = None
    start = time.perf_counter()
    try:
        with (out / f"server-{session}.log").open("w") as log:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "backend.app:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--no-access-log",
                ],
                cwd=ROOT,
                env=env,
                stdout=log,
                stderr=log,
            )
            health = None
            while time.perf_counter() - start < 300:
                if proc.poll() is not None:
                    raise RuntimeError("Backend exited; inspect server log")
                try:
                    with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/health", timeout=1
                    ) as response:
                        health = json.load(response)
                    break
                except (urllib.error.URLError, TimeoutError):
                    time.sleep(0.25)
            append(
                out / "sessions.jsonl",
                {
                    "session_id": session,
                    "startup_ms": (time.perf_counter() - start) * 1000,
                    "host": platform.node(),
                    "platform": platform.platform(),
                    "python": sys.version,
                    "health": health,
                },
            )
            if not health or health.get("status") != "healthy":
                raise RuntimeError("Backend not ready; no questions submitted")
            for index, row in enumerate(pending):
                rid = uuid.uuid4().hex
                item = {
                    **row,
                    "request_id": rid,
                    "session_id": session,
                    "attempt": 1,
                    "retry_of": None,
                    "measurement_class": "first_request_after_startup"
                    if index == 0
                    else "subsequent_request",
                }
                append(started, item)
                folder = out / "requests" / rid
                folder.mkdir(parents=True)
                dump(folder / "request.json", {"query": row["question"]})
                ts = time.perf_counter()
                call = subprocess.run(
                    [
                        "curl",
                        "--silent",
                        "--show-error",
                        "--noproxy",
                        "*",
                        "--retry",
                        "0",
                        "--max-time",
                        str(args.timeout),
                        "-H",
                        "Content-Type: application/json",
                        "-H",
                        f"x-medix-request-id: {rid}",
                        "--data-binary",
                        "@" + str(folder / "request.json"),
                        "-o",
                        str(folder / "response.json"),
                        "-w",
                        "%{http_code}",
                        f"http://127.0.0.1:{port}/api/query",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                elapsed = (time.perf_counter() - ts) * 1000
                try:
                    body = json.loads((folder / "response.json").read_text())
                except (OSError, ValueError):
                    body = {}
                status = int(call.stdout) if call.stdout.isdigit() else None
                outcome = (
                    "timeout"
                    if call.returncode == 28
                    else "error"
                    if call.returncode or status != 200
                    else body.get("status", "unclassified")
                )
                append(
                    results,
                    {
                        **item,
                        "outcome": outcome,
                        "http_status": status,
                        "client_elapsed_ms": elapsed,
                        "answer": body.get("response"),
                        "abstention_reason": body.get("abstention_reason"),
                        "selected_video_id": body.get("video_id"),
                        "first_answer_ms": None,
                        "provider_tokens": None,
                        "provider_cost": None,
                    },
                )
                done.add((row["split"], row["sample_id"]))
                print(
                    f'{len(done)}/{len(rows)} {row["split"]}:{row["sample_id"]} {outcome} {elapsed/1000:.3f}s',
                    flush=True,
                )
                if call.returncode:
                    raise RuntimeError(
                        "Client failure: batch stopped to avoid overlapping requests. Resume explicitly; original outcome retained."
                    )
    finally:
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    main()
