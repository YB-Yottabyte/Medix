"""Reranker fine-tuning: passages, training groups, out-of-fold bookkeeping.

Run: uv run --no-sync --with pytest python -m pytest development/tests/test_finetune_reranker.py -q
"""

from __future__ import annotations

import json
import random

from development.evaluation import finetune_reranker as ft


def write_transcript(folder, video, cues):
    (folder / f"{video}.json").write_text(
        json.dumps([{"start": s, "duration": 2, "text": t} for s, t in cues])
    )


def record(gold_found=True):
    cands = [
        {
            "rank": 1,
            "video_id": "knee",
            "title": "Knee stretch",
            "window_start": 0,
            "window_end": 60,
        },
        {
            "rank": 2,
            "video_id": "back",
            "title": "Back stretch",
            "window_start": 0,
            "window_end": 60,
        },
    ]
    if gold_found:
        cands.append(
            {
                "rank": 3,
                "video_id": "hip",
                "title": "Hip stretch",
                "window_start": 0,
                "window_end": 60,
            }
        )
    return {
        "sample_id": "1",
        "question": "How to stretch the hip?",
        "gold_video_id": "hip",
        "gold_start": 10.0,
        "gold_end": 30.0,
        "gold_title": "Hip stretch",
        "candidates": cands,
    }


def test_positive_uses_found_window_else_the_answer_span(tmp_path):
    for video, text in (
        ("knee", "bend the knee"),
        ("back", "arch your back"),
        ("hip", "open the hip"),
    ):
        write_transcript(tmp_path, video, [(5.0, "intro"), (20.0, text)])
    found, missed = record(True), record(False)
    ft.build_passages([found, missed], tmp_path)
    assert found["_positive"].startswith("Hip stretch. intro open the hip")
    assert missed["_positive"] == "Hip stretch. open the hip"  # answer span 10-30 s only
    q, passages = ft.groups([found], negatives=5, rng=random.Random(0))[0]  # noqa: S311
    assert q == found["question"] and passages[0] == found["_positive"] and len(passages) == 3
    assert all("hip" not in p.lower() for p in passages[1:])


def test_question_without_transcripts_is_skipped(tmp_path):
    r = record(True)
    ft.build_passages([r], tmp_path)
    assert r["_positive"] is None and ft.groups([r], 5, random.Random(0)) == []  # noqa: S311


def test_at1_and_private_fields_are_stripped():
    r = record(True)
    r["_positive"] = "x"
    for c, s in zip(r["candidates"], (0.1, 0.2, 0.9), strict=True):
        c["score::ft:m"], c["_passage"] = s, "p"
    assert ft.at1([r], "score::ft:m") == [True]
    clean = ft.strip_private([r])[0]
    assert "_positive" not in clean and all("_passage" not in c for c in clean["candidates"])
    assert clean["candidates"][2]["score::ft:m"] == 0.9


def test_passage_matches_the_server():
    from backend.selection.features import passage as server_passage

    text = " ".join(f"w{i}" for i in range(500))
    assert ft.passage("Hip stretch", text) == server_passage("Hip stretch", text)
