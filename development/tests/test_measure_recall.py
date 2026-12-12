"""Search-recall experiment: rewrite parsing, rank fusion and the summary.

Run: uv run --no-sync --with pytest python -m pytest development/tests/test_measure_recall.py -q
"""

from __future__ import annotations

import json

import pytest

from development.evaluation import measure_recall as mr


def test_parse_rewrites_strips_numbering_and_duplicates():
    text = "1. hip stretch lying down\n2) Hip Stretch Lying Down\n- piriformis stretch supine\n\nfigure four stretch\nextra one here"
    assert mr.parse_rewrites(text) == [
        "hip stretch lying down",
        "piriformis stretch supine",
        "figure four stretch",
    ]
    assert mr.parse_rewrites("<think>x y</think>\nQuery 1: knee brace fitting") == [
        "knee brace fitting"
    ]
    assert mr.parse_rewrites("") == []


def test_rrf_rewards_agreement_and_weights():
    assert mr.rrf([["a", "b", "c"], ["c", "b", "a"], ["b"]])[0] == "b"
    assert mr.rrf([["a", "b"], ["b", "a"]], [2.0, 1.0])[0] == "a"
    assert mr.rank_of("c", ["a", "b", "c"]) == 3 and mr.rank_of("z", ["a"]) is None


def test_test_split_is_refused():
    with pytest.raises(SystemExit, match="final report"):
        mr.load_samples("test", None)


def test_summarize_reports_library_gaps_and_recall(tmp_path, capsys):
    rows = [
        {
            "sample_id": "1",
            "gold_video_id": "g1",
            "in_library": True,
            "seconds": 1.0,
            "ranks": {"original": 40, "fused_all": 8, "fused_original_x2": 12},
        },
        {
            "sample_id": "2",
            "gold_video_id": "g2",
            "in_library": True,
            "seconds": 1.0,
            "ranks": {"original": 1, "fused_all": 1, "fused_original_x2": 1},
        },
        {
            "sample_id": "3",
            "gold_video_id": "g3",
            "in_library": False,
            "seconds": 1.0,
            "ranks": {"original": None, "fused_all": None, "fused_original_x2": None},
        },
    ]
    path = tmp_path / "val.recall.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert mr.summarize(type("A", (), {"results": path})) == 0
    out = capsys.readouterr().out
    assert "not in the library: 1 (33.3%" in out
    assert "fused_all" in out and "50.0%" in out and "100.0%" in out
