"""Selector A/B: arm checks and the end-to-end summary.

Run: uv run --no-sync --with pytest python -m pytest development/tests/test_selector_ab.py -q
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from development.evaluation import run_ab
from development.evaluation.summarize_selector_ab import summarize


def arm(name, effective):
    overrides = run_ab.EXPERIMENTS["selector"]["arms"][name]
    return SimpleNamespace(name=name, overrides=overrides, effective=lambda: effective)


BASE = {
    "clip_mode": "inline",
    "visual_rerank": False,
    "localizer_model": "minilm",
    "frames_per_bundle": 3,
}
RULE = {
    **BASE,
    "source_selector": None,
    "retrieval_weight": 0.8,
    "top_k": 5,
    "confidence_threshold": None,
}
V2 = {
    **BASE,
    "source_selector": "learned-source-selector-v2:data/models/x:pool-20",
    "retrieval_weight": None,
    "top_k": 30,
    "confidence_threshold": 0.9928,
    "confidence_action": "warn",
}
VARIED = run_ab.EXPERIMENTS["selector"]["varied"]


def test_arms_may_differ_only_in_selection():
    run_ab.check_arms([arm("rule", RULE), arm("v2", V2)], VARIED)
    with pytest.raises(RuntimeError, match="beyond the tested change"):
        run_ab.check_arms([arm("rule", RULE), arm("v2", {**V2, "frames_per_bundle": 5})], VARIED)


def test_wrong_selector_or_clip_on_is_refused():
    with pytest.raises(RuntimeError, match="selector v2"):
        run_ab.check_arms([arm("rule", RULE), arm("v2", {**V2, "source_selector": None})], VARIED)
    with pytest.raises(RuntimeError, match="no learned selector"):
        run_ab.check_arms(
            [arm("rule", {**RULE, "source_selector": "learned-source-selector-v1"}), arm("v2", V2)],
            VARIED,
        )
    with pytest.raises(RuntimeError, match="CLIP"):
        run_ab.check_arms(
            [
                arm("rule", {**RULE, "visual_rerank": True}),
                arm("v2", {**V2, "visual_rerank": True}),
            ],
            VARIED,
        )


def test_summary_pairs_questions_and_reports_the_gate(tmp_path):
    dataset = tmp_path / "MedVidQA"
    dataset.mkdir()
    gold = [
        {"sample_id": i, "video_id": f"g{i}", "answer_start_second": 10, "answer_end_second": 50}
        for i in range(4)
    ]
    (dataset / "val.json").write_text(json.dumps(gold))
    run = tmp_path / "run"
    run.mkdir()
    (run / "protocol.json").write_text(json.dumps({"arms": {"rule": {}, "v2": {}}}))
    rows = []
    for i in range(4):
        rows.append(
            {
                "split": "val",
                "sample_id": i,
                "arm": "rule",
                "outcome": "answered",
                "client_elapsed_ms": 9000,
                "selected_video_id": "g0" if i == 0 else "other",
                "start_seconds": 10,
                "end_seconds": 50,
            }
        )
        rows.append(
            {
                "split": "val",
                "sample_id": i,
                "arm": "v2",
                "outcome": "answered",
                "client_elapsed_ms": 8000,
                "selected_video_id": f"g{i}" if i < 3 else "other",
                "start_seconds": 10,
                "end_seconds": 50,
                "low_confidence": i >= 2,
            }
        )
    (run / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    out = summarize(run, dataset)
    assert out["questions"] == 4
    assert out["arms"]["rule"]["right_video"] == 0.25 and out["arms"]["v2"]["right_video"] == 0.75
    assert out["arms"]["v2"]["flagged_share"] == 0.5
    assert (
        out["arms"]["v2"]["right_when_confident"] == 1.0
        and out["arms"]["v2"]["right_when_flagged"] == 0.5
    )
    assert out["right_video"]["only_b_right"] == 2 and out["median_seconds_difference"] == -1.0
