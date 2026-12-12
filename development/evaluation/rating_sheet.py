"""Human rating of "wrong" video picks: how many are actually acceptable answers?

MedVidQA marks one gold video per question, so a pick of a different video that also shows how to do
it counts as wrong. This samples the learned selector's wrong picks on train (out-of-fold, so the
model never saw the question's video), hides which video is gold, and asks a person whether each clip
answers the question. A few right picks are mixed in as controls to check the rater.

    # 1. build the sheet (100 wrong picks + 20 controls, shuffled and blinded)
    uv run python -m development.evaluation.rating_sheet build \
        --train ~/Downloads/rerank-v1/train.rerank.jsonl --out development/evaluation/results/rating_v1

    # 2. rate items.json (rating page, or ratings.csv with columns id,rating,note)

    # 3. score
    uv run python -m development.evaluation.rating_sheet score \
        --sheet development/evaluation/results/rating_v1 --ratings ratings.csv

Ratings: 2 = yes, the clip shows how to do what was asked; 1 = partly (right topic, but another body
part or variant, or only some of the steps); 0 = no; "skip" = can't tell (video gone, no sound).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
from collections import Counter
from pathlib import Path

from development.evaluation.learn_selector import load, out_of_fold_picks, reranker_key

RERANKER = (
    "ms-marco-MiniLM-L-6-v2"  # the bundled selector (backend/selection/source_selector_v1.json)
)
MODEL, POOL = "logistic", 20
SNIPPET_WORDS = 90
RATINGS = {"2": 2, "1": 1, "0": 0}


def snippet(transcripts: Path | None, video_id: str, start: float, end: float) -> str | None:
    if transcripts is None:
        return None
    path = transcripts / f"{video_id}.json"
    if not path.is_file():
        return None
    cues = json.loads(path.read_text(encoding="utf-8"))
    words = " ".join(str(c["text"]) for c in cues if start - 1 <= float(c["start"]) <= end).split()
    if not words:
        return None
    return " ".join(words[:SNIPPET_WORDS]) + (" ..." if len(words) > SNIPPET_WORDS else "")


def build(args: argparse.Namespace) -> int:
    records = load(args.train)
    key = reranker_key(records, RERANKER)
    chosen = out_of_fold_picks(records, key, MODEL, POOL)
    catalog = {
        d["video_id"]: d for d in json.loads(args.catalog.read_text(encoding="utf-8"))["documents"]
    }

    wrong = [
        i
        for i, (p, r) in enumerate(zip(chosen, records, strict=True))
        if p and p != r["gold_video_id"]
    ]
    right = [
        i for i, (p, r) in enumerate(zip(chosen, records, strict=True)) if p == r["gold_video_id"]
    ]
    rng = random.Random(args.seed)
    sample = [(i, "wrong") for i in rng.sample(wrong, args.wrong)] + [
        (i, "control") for i in rng.sample(right, args.controls)
    ]
    rng.shuffle(sample)

    items, answer_key = [], []
    for n, (i, kind) in enumerate(sample, 1):
        r = records[i]
        picked = next(c for c in r["candidates"] if c["video_id"] == chosen[i])
        gold_rank = next(
            (c["rank"] for c in r["candidates"] if c["video_id"] == r["gold_video_id"]), None
        )
        item_id = f"R{n:03d}"
        start, end = float(picked["window_start"]), float(picked["window_end"])
        items.append(
            {
                "id": item_id,
                "question": r["question"],
                "video_id": picked["video_id"],
                "title": picked["title"],
                "start": round(start),
                "end": round(end),
                "url": f"https://www.youtube.com/watch?v={picked['video_id']}&t={int(start)}s",
                "snippet": snippet(args.transcripts, picked["video_id"], start, end),
            }
        )
        gold = catalog.get(r["gold_video_id"], {})
        answer_key.append(
            {
                "id": item_id,
                "kind": kind,
                "sample_id": r["sample_id"],
                "picked": picked["video_id"],
                "picked_rank": picked["rank"],
                "gold_video_id": r["gold_video_id"],
                "gold_title": gold.get("title"),
                "gold_start": r["gold_start"],
                "gold_end": r["gold_end"],
                "gold_rank_in_top30": gold_rank,
            }
        )

    args.out.mkdir(parents=True, exist_ok=True)
    meta = {
        "train_questions": len(records),
        "right": len(right),
        "wrong": len(wrong),
        "no_pick": len(records) - len(right) - len(wrong),
        "selector": f"{MODEL}, pool {POOL}, {key}",
        "seed": args.seed,
        "sampled_wrong": args.wrong,
        "sampled_controls": args.controls,
    }
    (args.out / "items.json").write_text(json.dumps(items, indent=1) + "\n", encoding="utf-8")
    (args.out / "key.json").write_text(
        json.dumps({"meta": meta, "items": answer_key}, indent=1) + "\n", encoding="utf-8"
    )
    with (args.out / "ratings_template.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "question", "title", "url", "rating", "note"])
        for it in items:
            writer.writerow([it["id"], it["question"], it["title"], it["url"], "", ""])
    with_text = sum(it["snippet"] is not None for it in items)
    print(
        f"right {len(right)} / wrong {len(wrong)} of {len(records)} ({len(right) / len(records):.1%} right)"
    )
    print(
        f"wrote {len(items)} items ({args.wrong} wrong + {args.controls} controls, {with_text} with transcript text)"
        f" -> {args.out}"
    )
    return 0


def packets(args: argparse.Namespace) -> int:
    """Blind packets for an AI rater: question, title and the clip's transcript; never the answer key."""
    items = json.loads((args.sheet / "items.json").read_text(encoding="utf-8"))
    out, missing = [], 0
    for it in items:
        path = args.transcripts / f"{it['video_id']}.json"
        text = None
        if path.is_file():
            cues = json.loads(path.read_text(encoding="utf-8"))
            words = " ".join(
                str(c["text"]) for c in cues if it["start"] - 1 <= float(c["start"]) <= it["end"]
            ).split()
            text = (
                " ".join(words[: args.words]) + (" ..." if len(words) > args.words else "")
                if words
                else ""
            )
        missing += text is None
        out.append(
            {
                "id": it["id"],
                "question": it["question"],
                "title": it["title"],
                "clip": f"{it['start']}-{it['end']} s",
                "transcript": text,
            }
        )
    (args.sheet / "packets.jsonl").write_text(
        "".join(json.dumps(o) + "\n" for o in out), encoding="utf-8"
    )
    print(
        f"wrote {len(out)} packets ({missing} without a transcript) -> {args.sheet / 'packets.jsonl'}"
    )
    return 0


def read_ratings(path: Path) -> dict[str, str]:
    if path.suffix == ".json":
        rows = json.loads(path.read_text(encoding="utf-8"))
        rows = rows.values() if isinstance(rows, dict) else rows
    else:
        rows = list(csv.DictReader(path.open(encoding="utf-8")))
    return {
        str(r["id"]): str(r.get("rating", "")).strip().lower()
        for r in rows
        if str(r.get("rating", "")).strip()
    }


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (math.nan, math.nan)
    p = k / n
    centre, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((centre - half) / (1 + z * z / n), (centre + half) / (1 + z * z / n))


def score(args: argparse.Namespace) -> int:
    sheet = json.loads((args.sheet / "key.json").read_text(encoding="utf-8"))
    meta, key = sheet["meta"], {k["id"]: k for k in sheet["items"]}
    ratings = read_ratings(args.ratings)
    unknown = sorted(set(ratings) - set(key))
    if unknown:
        raise SystemExit(f"ratings for unknown ids: {', '.join(unknown[:5])}")
    bad = sorted(i for i, v in ratings.items() if v not in RATINGS and v != "skip")
    if bad:
        raise SystemExit(f"ratings must be 2, 1, 0 or skip; check {', '.join(bad[:5])}")

    right_rate = meta["right"] / meta["train_questions"]
    wrong_rate = meta["wrong"] / meta["train_questions"]
    print(f"rated {len(ratings)} of {len(key)} items")
    shares = {}
    for kind in ("control", "wrong"):
        scored = [RATINGS[v] for i, v in ratings.items() if key[i]["kind"] == kind and v != "skip"]
        skipped = sum(v == "skip" for i, v in ratings.items() if key[i]["kind"] == kind)
        counts = Counter(scored)
        print(
            f"\n{kind} picks: {len(scored)} rated, {skipped} skipped  "
            f"(yes {counts[2]}, partly {counts[1]}, no {counts[0]})"
        )
        for label, k in (("yes", counts[2]), ("yes or partly", counts[2] + counts[1])):
            lo, hi = wilson(k, len(scored))
            share = k / len(scored) if scored else math.nan
            shares[(kind, label)] = (share, lo, hi)
            print(f"  {label:13s} {share:6.1%}  (95% CI {lo:.1%} - {hi:.1%})")

    print(f"\nofficial right-video rate on train: {right_rate:.1%}")
    for label in ("yes", "yes or partly"):
        share, lo, hi = shares[("wrong", label)]
        est = lambda a: right_rate + wrong_rate * a
        print(
            f"counting '{label}' wrong picks as acceptable: {est(share):.1%} "
            f"(95% CI {est(lo):.1%} - {est(hi):.1%})"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="sample and blind the items")
    b.add_argument(
        "--train", type=Path, required=True, help="measure_rerank.py output for the train split"
    )
    b.add_argument("--catalog", type=Path, default=Path("data/medvidqa_video_catalog.json"))
    b.add_argument("--transcripts", type=Path, default=Path("data/transcript_cache"))
    b.add_argument("--wrong", type=int, default=100)
    b.add_argument("--controls", type=int, default=20)
    b.add_argument("--seed", type=int, default=7)
    b.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("score", help="estimate the true right-video rate from ratings")
    s.add_argument("--sheet", type=Path, required=True)
    s.add_argument(
        "--ratings",
        type=Path,
        required=True,
        help="CSV (id,rating,...) or JSON list of {id, rating}",
    )
    k = sub.add_parser("packets", help="blind transcript packets for an AI rater (no answer key)")
    k.add_argument("--sheet", type=Path, required=True)
    k.add_argument("--transcripts", type=Path, default=Path("data/transcript_cache"))
    k.add_argument("--words", type=int, default=250)
    args = parser.parse_args(argv)
    if args.command == "build" and args.transcripts and not args.transcripts.is_dir():
        args.transcripts = None
    return {"build": build, "score": score, "packets": packets}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
