"""Summarize a selector A/B run (run_ab.py --experiment selector): today's rule vs selector v2, end to end.

Per arm: answered share, right video, answer-moment overlap (IoU) and latency, from the real HTTP
backend. v2 also reports the confidence gate: how often answers were flagged and how often flagged and
unflagged answers had the right video. Differences are paired by question, with an exact McNemar test
and a bootstrap over videos (development/evaluation/paired_stats.py).

    python -m development.evaluation.summarize_selector_ab data/performance/ab-selector-full-v1
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

from development.evaluation.paired_stats import compare

ROOT = Path(__file__).resolve().parents[2]


def load_gold(dataset: Path) -> dict:
    gold = {}
    for split in ("train", "val", "test"):
        path = dataset / f"{split}.json"
        if path.is_file():
            for row in json.loads(path.read_text(encoding="utf-8")):
                gold[(split, str(row["sample_id"]))] = row
    return gold


def iou(row: dict, target: dict) -> float:
    if row.get("selected_video_id") != target["video_id"] or row.get("start_seconds") is None:
        return 0.0
    start, end = row["start_seconds"], row["end_seconds"]
    g0, g1 = target["answer_start_second"], target["answer_end_second"]
    inter = max(0.0, min(end, g1) - max(start, g0))
    union = max(end, g1) - min(start, g0)
    return inter / union if union > 0 else 0.0


def summarize(run: Path, dataset: Path) -> dict:
    protocol = json.loads((run / "protocol.json").read_text(encoding="utf-8"))
    base, treated = list(protocol["arms"])
    gold = load_gold(dataset)
    by_key: dict = defaultdict(dict)
    for line in (run / "results.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            by_key[(row["split"], str(row["sample_id"]))][row["arm"]] = row
    pairs = [
        (k, arms)
        for k, arms in by_key.items()
        if all(a in arms and arms[a].get("client_elapsed_ms") is not None for a in (base, treated))
    ]
    if not pairs:
        raise SystemExit("no complete question pairs yet")
    videos = [gold[k]["video_id"] for k, _ in pairs]
    out = {"run": str(run), "questions": len(pairs), "arms": {}}
    measures = {}
    for arm in (base, treated):
        rows = [arms[arm] for _, arms in pairs]
        right = [
            r.get("selected_video_id") == gold[k]["video_id"]
            for (k, _), r in zip(pairs, rows, strict=True)
        ]
        ious = [iou(r, gold[k]) for (k, _), r in zip(pairs, rows, strict=True)]
        secs = [r["client_elapsed_ms"] / 1000 for r in rows]
        measures[arm] = {"right": right, "iou50": [x >= 0.5 for x in ious]}
        stats = {
            "answered": sum(r["outcome"] == "answered" for r in rows) / len(rows),
            "right_video": sum(right) / len(rows),
            "mean_iou": sum(ious) / len(rows),
            "iou_at_0.5": sum(x >= 0.5 for x in ious) / len(rows),
            "median_seconds": statistics.median(secs),
        }
        flagged = [r.get("low_confidence") for r in rows]
        if any(f is not None for f in flagged):
            low = [ok for ok, f in zip(right, flagged, strict=True) if f]
            high = [ok for ok, f in zip(right, flagged, strict=True) if f is False]
            stats["flagged_share"] = len(low) / len(rows)
            stats["right_when_flagged"] = sum(low) / len(low) if low else None
            stats["right_when_confident"] = sum(high) / len(high) if high else None
        out["arms"][arm] = stats
    out["right_video"] = compare(
        measures[base]["right"], measures[treated]["right"], videos
    ).as_dict()
    out["iou_at_0.5"] = compare(
        measures[base]["iou50"], measures[treated]["iou50"], videos
    ).as_dict()
    out["median_seconds_difference"] = statistics.median(
        arms[treated]["client_elapsed_ms"] / 1000 - arms[base]["client_elapsed_ms"] / 1000
        for _, arms in pairs
    )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("run", type=Path)
    parser.add_argument("--dataset", type=Path, default=ROOT / "MedVidQA")
    args = parser.parse_args(argv)
    result = summarize(args.run.resolve(), args.dataset)
    (args.run / "selector_summary.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    print(f"{result['questions']} questions answered by both arms")
    for arm, s in result["arms"].items():
        line = (
            f"  {arm:5s}: answered {s['answered']:.1%}, right video {s['right_video']:.1%}, "
            f"IoU>=0.5 {s['iou_at_0.5']:.1%}, mean IoU {s['mean_iou']:.3f}, median {s['median_seconds']:.1f} s"
        )
        if "flagged_share" in s:
            line += (
                f"\n         flagged 'check this' {s['flagged_share']:.0%}; right when confident "
                f"{s['right_when_confident'] or 0:.1%}, when flagged {s['right_when_flagged'] or 0:.1%}"
            )
        print(line)
    for name in ("right_video", "iou_at_0.5"):
        r = result[name]
        print(
            f"{name}: {r['difference']:+.1%} [{r['ci_low']:+.1%}, {r['ci_high']:+.1%}] p={r['p_value']:.3f} "
            f"({r['only_b_right']} gained, {r['only_a_right']} lost) {r['verdict']}"
        )
    print(f"median time difference per question: {result['median_seconds_difference']:+.2f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
