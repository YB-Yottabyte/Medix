"""One MedVidQA test request, through the real backend HTTP endpoint.

Run from the project root with its Python environment and backend secrets loaded:
  uv run --env-file backend/.env --no-sync python -m development.evaluation.single_question
No batch mode and no automatic retry. Each invocation needs a new output folder.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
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
from datetime import datetime, timezone
from pathlib import Path

from development.evaluation.trace_flame_chart import render

ROOT = Path(__file__).resolve().parents[2]


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def safe_settings(value):
    """Never copy API keys/passwords from the existing YAML into the report."""
    if isinstance(value, dict):
        return {
            k: (
                "[REDACTED]"
                if any(
                    s in k.lower() for s in ("api_key", "secret", "password", "token", "credential")
                )
                and k != "max_tokens"
                else safe_settings(v)
            )
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [safe_settings(v) for v in value]
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--startup-timeout", type=float, default=300)
    args = parser.parse_args()
    if min(args.timeout, args.startup_timeout) <= 0:
        parser.error("Timeouts must be positive")
    os.chdir(ROOT)
    dataset = ROOT / "MedVidQA/test.json"
    question = json.loads(dataset.read_text())[0]
    request_id = uuid.uuid4().hex
    folder = (
        args.output
        or ROOT / "data/performance" / ("single-test-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    ).resolve()
    folder.mkdir(parents=True, exist_ok=False)  # Never overwrite or silently repeat an attempt.
    payload = {"query": question["question"]}  # No gold video, timestamps, or history.
    save(folder / "request.json", payload)
    save(
        folder / "attempt.json",
        {
            "sample_id": question["sample_id"],
            "split": "test",
            "dataset_index": 0,
            "request_id": request_id,
            "attempt": 1,
            "retry_of": None,
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    import yaml

    config = Path(os.getenv("MEDIX_CONFIG", str(ROOT / "backend/config.yaml"))).resolve()
    settings = yaml.safe_load(config.read_text())
    env = os.environ.copy()
    # Reuse existing model/media caches; never clear them or download model weights.
    env.update(
        MEDIX_PERFORMANCE_ENABLED="1",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        PYTHONUNBUFFERED="1",
        MEDIX_PERFORMANCE_LOG=str(folder / "backend.jsonl"),
        MEDIX_RESEARCH_ARTIFACTS=str(folder / "artifacts"),
    )
    allowlist = (
        "ASU_RC_MODEL",
        "MEDIX_VISION_PROVIDER",
        "MEDIX_FEATURE_CACHE",
        "MEDIX_MAX_EVIDENCE_CANDIDATES",
        "MEDIX_VIDEO_CACHE",
        "MEDIX_TRANSCRIPT_CACHE",
        "MEDIX_VIDEO_CATALOG",
        "MEDIX_SUPPORTED_VIDEO_COLLECTION",
        "HF_HOME",
        "OMP_NUM_THREADS",
        "MKL_NUM_THREADS",
        "HF_HUB_OFFLINE",
        "TRANSFORMERS_OFFLINE",
    )
    backend_hash = hashlib.sha256()
    for file in sorted((ROOT / "backend").rglob("*.py")):
        backend_hash.update(str(file.relative_to(ROOT)).encode())
        backend_hash.update(file.read_bytes())
    protocol = {
        "scope": "Backend HTTP pipeline only; excludes frontend composition, auth, browser and streaming",
        "question_count": 1,
        "concurrency": 1,
        "request_path": "/api/query",
        "conversation": "Stateless endpoint; question only; no history or reference labels",
        "measurement_class": "first_request_after_startup; NOT warmed steady-state latency",
        "warmup_requests": 0,
        "warmup_ms": None,
        "cache_policy": "Existing model/media caches reused, feature cache only if configured; fresh process, isolated output artifacts; no model downloads",
        "startup_definition": "Process launch to first healthy /api/health response; includes polling overhead",
        "timeout_seconds": args.timeout,
        "automatic_request_retries": 0,
        "internal_attempts": "Existing pipeline may try an alternate evidence candidate or repair model JSON; spans retain these calls",
        "machine": {
            "hostname": platform.node(),
            "platform": platform.platform(),
            "architecture": platform.machine(),
            "cpu_count": os.cpu_count(),
        },
        "python": sys.version,
        "config_path": str(config),
        "configuration": safe_settings(settings),
        "environment_overrides": {k: env[k] for k in allowlist if k in env},
        "voyager": {
            "model": env.get("ASU_RC_MODEL", "qwen35-27b"),
            "temperature": 0,
            "max_tokens": 2048,
            "execution": "Remote ASU RC gateway; backend runs on this machine",
        },
        "effective_max_evidence_candidates": int(env.get("MEDIX_MAX_EVIDENCE_CANDIDATES", "2")),
        "effective_vision_provider": env.get("MEDIX_VISION_PROVIDER", "voyager"),
        "dataset_sha256": hashlib.sha256(dataset.read_bytes()).hexdigest(),
        "backend_source_sha256": backend_hash.hexdigest(),
        "packages": {
            name: importlib.metadata.version(name)
            for name in ("torch", "transformers", "sentence-transformers", "fastapi", "uvicorn")
        },
    }
    save(folder / "protocol.json", protocol)
    # Dedicated loopback port: leave the user's running app untouched.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    print(f"Output: {folder}", flush=True)
    process = None
    try:
        with (folder / "server.log").open("w") as log:
            start = time.perf_counter()
            process = subprocess.Popen(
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
                env=env,
                stdout=log,
                stderr=log,
            )
            health = None
            while time.perf_counter() - start < args.startup_timeout:
                if process.poll() is not None:
                    raise RuntimeError("Backend exited during startup; see server.log")
                try:
                    with urllib.request.urlopen(base + "/api/health", timeout=1) as response:
                        health = json.load(response)
                    break
                except (urllib.error.URLError, TimeoutError):
                    time.sleep(0.25)
            startup_ms = (time.perf_counter() - start) * 1000
            save(
                folder / "startup.json",
                {
                    "startup_ms": startup_ms,
                    "health": health,
                    "warmup_requests": 0,
                    "warmup_ms": None,
                },
            )
            if not health or health.get("status") != "healthy":
                raise RuntimeError(
                    "Backend not healthy; no dataset question was submitted. See startup.json/server.log"
                )
            print(
                f"Startup: {startup_ms / 1000:.3f}s. Sending test sample {question['sample_id']} once.",
                flush=True,
            )
            start = time.perf_counter()
            # curl enforces a total wall-time deadline, not just a socket inactivity timeout.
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
                    "--request",
                    "POST",
                    "--header",
                    "Content-Type: application/json",
                    "--header",
                    f"x-medix-request-id: {request_id}",
                    "--data-binary",
                    "@" + str(folder / "request.json"),
                    "--dump-header",
                    str(folder / "response-headers.txt"),
                    "--output",
                    str(folder / "response.json"),
                    "--write-out",
                    "%{http_code} %{time_total} %{time_starttransfer}",
                    base + "/api/query",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            client_ms = (time.perf_counter() - start) * 1000
            (folder / "client-error.txt").write_text(call.stderr)
            parts = call.stdout.split()
            http_status = int(parts[0]) if parts and parts[0].isdigit() else None
            try:
                body = json.loads((folder / "response.json").read_text())
            except (OSError, ValueError):
                body = {}
            outcome = (
                "timeout"
                if call.returncode == 28
                else "error"
                if call.returncode or http_status != 200
                else body.get("status", "unclassified")
            )
            result = {
                "sample_id": question["sample_id"],
                "split": "test",
                "dataset_index": 0,
                "question": question["question"],
                "request_id": request_id,
                "attempt": 1,
                "retry_of": None,
                "outcome": outcome,
                "http_status": http_status,
                "curl_exit_code": call.returncode,
                "answer": body.get("response"),
                "abstention_reason": body.get("abstention_reason"),
                "client_elapsed_ms": client_ms,
                "http_total_ms": float(parts[1]) * 1000 if len(parts) == 3 else None,
                "first_response_byte_ms": float(parts[2]) * 1000 if len(parts) == 3 else None,
                "first_answer_ms": None,
                "first_answer_note": "Nonstreaming JSON endpoint; first byte is not first displayed answer",
                "measurement_class": protocol["measurement_class"],
                "provider_tokens": None,
                "provider_cost": None,
                "cost_note": "Current backend adapter does not retain provider usage; cost not measured",
            }
            save(folder / "result.json", result)  # Save outcome before charting.
            trace = None
            for _ in range(40):
                if (folder / "backend.jsonl").exists():
                    for line in (folder / "backend.jsonl").read_text().splitlines():
                        try:
                            candidate = json.loads(line)
                        except ValueError:
                            continue
                        if candidate.get("request_id") == request_id:
                            trace = candidate
                if trace:
                    break
                time.sleep(0.1)
            result["backend_total_ms"] = trace["total_ms"] if trace else None
            result["trace_available"] = trace is not None
            save(folder / "result.json", result)
            if trace:
                save(folder / "trace.json", trace)
                render(trace, folder, question["sample_id"], outcome)
            print(json.dumps(result, indent=2), flush=True)
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    main()
