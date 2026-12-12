"""Tiny stand-in for the Medix API, used only to test the A/B runner locally.

It mimics /api/health (including effective settings) and /api/query, sleeps to imitate
work (less in overlap mode), and writes a minimal backend.jsonl trace per request.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from fastapi import FastAPI, Request

app = FastAPI()
MODE = os.environ.get("MEDIX_CLIP_MODE", "inline")
VIDEOS = ("vidA", "vidB", "vidC")


@app.get("/api/health")
def health():
    return {
        "status": "healthy",
        "canonical_pipeline": {
            "ready": True,
            "effective": {
                "clip_mode": MODE,
                "top_k": 5,
                "retrieval_weight": 0.5,
                "transcript_weight": 0.8,
            },
        },
    }


@app.post("/api/query")
async def query(request: Request):
    body = await request.json()
    request_id = request.headers.get("x-medix-request-id", "")
    digest = int(hashlib.sha256(body["query"].encode()).hexdigest(), 16)
    llm, clip = 0.02 + (digest % 5) / 200, 0.03
    started = time.perf_counter()
    time.sleep(llm + (0 if MODE == "overlap" else clip))
    total = (time.perf_counter() - started) * 1000
    spans = [
        {
            "span_id": "a",
            "parent_id": None,
            "name": "model.voyager",
            "start_ms": 0.0,
            "duration_ms": llm * 1000,
            "status": "ok",
        },
        {
            "span_id": "b",
            "parent_id": None,
            "name": "evidence.extract",
            "start_ms": 0.0,
            "duration_ms": 1.0 if MODE == "overlap" else clip * 1000,
            "status": "ok",
        },
        {
            "span_id": "c",
            "parent_id": None,
            "name": "evidence.clip_wait",
            "start_ms": 0.0,
            "duration_ms": 0.5,
            "status": "ok",
        },
    ]
    log = Path(os.environ["MEDIX_PERFORMANCE_LOG"])
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a") as handle:
        handle.write(
            json.dumps(
                {
                    "request_id": request_id,
                    "total_ms": total,
                    "spans": spans,
                    "counters": {},
                    "status": "ok",
                }
            )
            + "\n"
        )
    answered = digest % 7 != 0
    return {
        "status": "answered" if answered else "abstained",
        "response": "stub",
        "video_id": VIDEOS[digest % 3],
        "start_seconds": 10.0,
        "end_seconds": 100.0,
        "confidence": (digest % 100) / 100,
        "citations": [],
        "abstention_reason": None if answered else "stub abstention",
    }
