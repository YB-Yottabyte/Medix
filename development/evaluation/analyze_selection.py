"""Offline analysis of measure_selection.py output: weight sweeps and error breakdown.

uv run python -m development.evaluation.analyze_selection ~/Downloads/selection-v1/val.candidates.jsonl
"""

from __future__ import annotations

import json
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

from development.evaluation.paired_stats import compare

STOP = set(
    "a an the of to for in on with and or how do does i my is are what can be by at from your you it this that".split()
)


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", (text or "").lower()) if w not in STOP and len(w) > 2}


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.open(encoding="utf-8")]


def pick(record: dict, w: float, key: str) -> dict | None:
    usable = [c for c in record["candidates"] if "failure" not in c]
    if not usable:
        return None
    return max(usable, key=lambda c: (w * c["retrieval_confidence"] + (1 - w) * c[key], -c["rank"]))


def right(records: list[dict], w: float, key: str) -> list[bool]:
    return [
        (p := pick(r, w, key)) is not None and p["video_id"] == r["gold_video_id"] for r in records
    ]


def sweep(records: list[dict]) -> None:
    n = len(records)
    videos = [r["gold_video_id"] for r in records]
    baseline = right(records, 0.5, "moment_score")  # what the server does today
    print("\n== Selection accuracy by retrieval weight (rest = moment score)")
    print("weight  with CLIP  text only")
    for w in [i / 10 for i in range(11)]:
        acc = {k: sum(right(records, w, k)) / n for k in ("moment_score", "text_score")}
        print(f"  {w:.1f}    {acc['moment_score']:6.1%}    {acc['text_score']:6.1%}")
    print(
        "\n== Compared with today (weight 0.5, with CLIP): difference [95% CI, videos resampled], McNemar p"
    )
    for w in (0.6, 0.7, 0.8, 0.9, 1.0):
        for key, label in (("moment_score", "with CLIP"), ("text_score", "text only")):
            print(
                f"  {w:.1f} {label:9s} {compare(baseline, right(records, w, key), videos).line()}"
            )


def selection_misses(records: list[dict], w: float = 0.5) -> None:
    print("\n== Selection misses (right video in top 5, another chosen; current rule)")
    rows = []
    for r in records:
        gold = [
            c for c in r["candidates"] if c["video_id"] == r["gold_video_id"] and "failure" not in c
        ]
        p = pick(r, w, "moment_score")
        if not gold or p is None or p["video_id"] == r["gold_video_id"]:
            continue
        g = gold[0]
        rows.append(
            {
                "gold_rank": g["rank"],
                "chosen_rank": p["rank"],
                "retrieval_gap": g["retrieval_confidence"] - p["retrieval_confidence"],
                "moment_gap": g["moment_score"] - p["moment_score"],
                "gold_dur": g.get("duration_seconds"),
                "chosen_dur": p.get("duration_seconds"),
                "shared_title_word": bool(words(g["title"]) & words(p["title"])),
            }
        )
    if not rows:
        print("  none")
        return
    print(f"  count {len(rows)}")
    print(f"  gold ranked #1 by search but lost: {sum(x['gold_rank'] == 1 for x in rows)}")
    print(
        f"  gold had higher search score but lower moment score: "
        f"{sum(x['retrieval_gap'] > 0 and x['moment_gap'] < 0 for x in rows)}"
    )
    print(
        f"  median moment-score gap (gold - chosen): {statistics.median(x['moment_gap'] for x in rows):+.3f}"
    )
    print(
        f"  chosen title shares a content word with gold title: {sum(x['shared_title_word'] for x in rows)}"
    )
    durs = [(x["gold_dur"], x["chosen_dur"]) for x in rows if x["gold_dur"] and x["chosen_dur"]]
    if durs:
        print(
            f"  chosen video longer than gold: {sum(c > g for g, c in durs)}/{len(durs)}; "
            f"median gold {statistics.median(g for g, _ in durs)/60:.1f} min vs chosen {statistics.median(c for _, c in durs)/60:.1f} min"
        )


def search_misses(records: list[dict]) -> None:
    print("\n== Search misses (right video not in top 5)")
    miss = [r for r in records if all(c["video_id"] != r["gold_video_id"] for c in r["candidates"])]
    print(
        f"  count {len(miss)}; right video missing from library: {sum(not r['gold_in_library'] for r in miss)}"
    )
    top1 = Counter(r["candidates"][0]["video_id"] for r in miss if r["candidates"])
    print(f"  most common #1 videos in these misses: {top1.most_common(5)}")
    q_overlap = [
        bool(words(r["question"]) & words(r["candidates"][0]["title"]))
        for r in miss
        if r["candidates"]
    ]
    print(f"  #1 title shares a word with the question: {sum(q_overlap)}/{len(q_overlap)}")
    for r in miss[:8]:
        print(f"   Q: {r['question'][:70]}")
        print(f"      #1: {r['candidates'][0]['title'][:70] if r['candidates'] else '-'}")


def hubs(records: list[dict]) -> None:
    print("\n== Videos chosen most often (current rule) and how often they were right")
    chosen = Counter()
    right = Counter()
    title = {}
    for r in records:
        p = pick(r, 0.5, "moment_score")
        if p:
            chosen[p["video_id"]] += 1
            right[p["video_id"]] += p["video_id"] == r["gold_video_id"]
            title[p["video_id"]] = p["title"]
    for vid, k in chosen.most_common(8):
        print(f"  {k:3d} chosen, {right[vid]:3d} right  {title[vid][:60]}")


def main(argv: list[str]) -> int:
    records = load(Path(argv[0]).expanduser())
    print(f"{len(records)} questions")
    sweep(records)
    selection_misses(records)
    search_misses(records)
    hubs(records)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
