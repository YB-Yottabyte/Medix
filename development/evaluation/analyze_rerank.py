"""Does a reranker improve the video Medix finally picks?

measure_rerank.py reports where the right video lands in each reranker's order. Medix, however, picks
its video from the top 5 with ``w x search confidence + (1 - w) x moment score``. This replays that rule
on each method's top 5, using the saved search scores and text-only window scores (CLIP off, the
current default), and compares every method with the plain search order on the same questions.

    uv run python -m development.evaluation.analyze_rerank ~/Downloads/rerank-v1/val.rerank.jsonl
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from development.evaluation.measure_rerank import orderings
from development.evaluation.paired_stats import compare


def models_in(records: list[dict]) -> list[str]:
    keys = {k for c in records[0]["candidates"] for k in c if k.startswith("score::")}
    return sorted(k.removeprefix("score::") for k in keys)


def final_pick(record: dict, order: list[str], weight: float) -> str | None:
    by_id = {c["video_id"]: c for c in record["candidates"]}
    top5 = [by_id[v] for v in order[:5] if "failure" not in by_id[v] and "window_score" in by_id[v]]
    if not top5:
        return None
    conf = lambda c: float(np.clip((c["retrieval_score"] + 1.0) / 2.0, 0.0, 1.0))
    best = max(
        top5,
        key=lambda c: (
            weight * conf(c) + (1 - weight) * c["window_score"],
            -order.index(c["video_id"]),
        ),
    )
    return best["video_id"]


def main(argv: list[str]) -> int:
    path = Path(argv[0]).expanduser()
    weight = float(argv[1]) if len(argv) > 1 else 0.8
    records = [json.loads(line) for line in path.open(encoding="utf-8")]
    models = models_in(records)
    videos = [r["gold_video_id"] for r in records]
    picked: dict[str, list[bool]] = {}
    in_top5: dict[str, list[bool]] = {}
    for r in records:
        for name, order in orderings(r, models).items():
            picked.setdefault(name, []).append(final_pick(r, order, weight) == r["gold_video_id"])
            in_top5.setdefault(name, []).append(r["gold_video_id"] in order[:5])
    n = len(records)
    print(
        f"{n} questions; final pick = {weight} x search + {1 - weight:.1f} x text window score (CLIP off)\n"
    )
    print(f"{'method':36s} {'in top 5':>9s} {'final pick':>11s}")
    for name in sorted(picked, key=lambda k: -sum(picked[k])):
        print(f"{name:36s} {sum(in_top5[name]) / n:9.1%} {sum(picked[name]) / n:11.1%}")
    print(
        "\nFinal pick compared with plain search order (difference [95% CI, videos resampled], McNemar p):"
    )
    for name in sorted(picked, key=lambda k: -sum(picked[k])):
        if name != "search":
            print(f"  {name:36s} {compare(picked['search'], picked[name], videos).line()}")
    print("\nRight video in top 5 compared with plain search order:")
    for name in sorted(in_top5, key=lambda k: -sum(in_top5[k])):
        if name != "search":
            print(f"  {name:36s} {compare(in_top5['search'], in_top5[name], videos).line()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
