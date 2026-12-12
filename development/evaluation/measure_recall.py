"""Does rewriting the question help search find the right video?

Search misses the right video entirely for some questions (train: 4.7% of questions whose video is in
the library are not in the top 30). Questions often use different words from the video ("rise and
plies" vs "blood circulation exercises"). Here Qwen rewrites each question three ways (plain words,
medical terms, the named technique), search runs for the original and each rewrite, and the rankings
are merged with reciprocal-rank fusion. Measured: how often the right video is in the top 1/5/10/30/100,
original vs fused, with the paired verdict. Questions whose video is not in the library are reported
separately; no search can find them.

    # Sol, step 1 (Ollama): rewrites, resumable
    python -m development.evaluation.measure_recall rewrite --split train --url http://127.0.0.1:11434 \
        --model qwen3.6:27b --out data/performance/recall-v1/train.rewrites.jsonl
    # Sol, step 2 (search; MiniLM + transcripts): ranks of the right video, resumable
    python -m development.evaluation.measure_recall measure --split train \
        --rewrites data/performance/recall-v1/train.rewrites.jsonl --out data/performance/recall-v1/train.recall.jsonl
    # anywhere: summary
    python -m development.evaluation.measure_recall summarize --results .../train.recall.jsonl

The test split is refused: tune on train/val only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

SPLITS = {"train": "train", "val": "validation"}
RRF_K = 60
DEPTH = 100
CUTOFFS = (1, 5, 10, 30, 100)
PROMPT_VERSION = "rewrite-v1"
REWRITE_PROMPT = (
    'A caregiver asked: "{question}"\n\n'
    "Write 3 different short search queries (4 to 10 words each) that would find an instructional "
    "video showing how to do exactly this:\n"
    "1. the same request in plain everyday words\n"
    "2. the same request using the medical or anatomical terms\n"
    "3. the name of the specific exercise, test, device or technique involved\n"
    "Keep the body part, side and who it is done on. One query per line, no numbering, nothing else."
)


def load_samples(split: str, dataset: Path):
    if split not in SPLITS:
        raise SystemExit("only train or val; test is for the final report")
    from development.evaluation.medvidqa_dataset import OfficialMedVidQADataset

    return list(getattr(OfficialMedVidQADataset.load(dataset), SPLITS[split]))


def parse_rewrites(text: str, limit: int = 3) -> list[str]:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    out = []
    for line in text.splitlines():
        line = (
            re.sub(r"^\s*(?:[-*•]|\d+[.)]|query\s*\d*:)\s*", "", line, flags=re.IGNORECASE)
            .strip()
            .strip('"')
        )
        if len(line.split()) >= 2 and line.lower() not in {q.lower() for q in out}:
            out.append(line)
    return out[:limit]


def rrf(rankings: list[list[str]], weights: list[float] | None = None, k: int = RRF_K) -> list[str]:
    """Merge rankings: each video scores sum(weight / (k + rank)); ties keep first-seen order."""
    weights = weights or [1.0] * len(rankings)
    score: dict[str, float] = {}
    for ranking, weight in zip(rankings, weights, strict=True):
        for rank, video in enumerate(ranking, 1):
            score[video] = score.get(video, 0.0) + weight / (k + rank)
    return sorted(score, key=lambda v: -score[v])


def rank_of(video: str, ranking: list[str]) -> int | None:
    return ranking.index(video) + 1 if video in ranking else None


def _resume(path: Path) -> set[str]:
    return (
        {json.loads(line)["sample_id"] for line in path.open(encoding="utf-8")}
        if path.exists()
        else set()
    )


def rewrite(args: argparse.Namespace) -> int:
    from development.evaluation.llm_picker import ollama_chat

    samples = load_samples(args.split, args.dataset)[: args.limit or None]
    done = _resume(args.out)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    started, n = time.perf_counter(), 0
    with args.out.open("a", encoding="utf-8") as fh:
        for sample in samples:
            if sample.sample_id in done:
                continue
            raw, error = "", None
            try:
                raw = ollama_chat(
                    args.url,
                    args.model,
                    [
                        {
                            "role": "user",
                            "content": REWRITE_PROMPT.format(question=sample.question.strip()),
                        }
                    ],
                    timeout=args.timeout,
                    num_predict=120,
                )
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
            fh.write(
                json.dumps(
                    {
                        "sample_id": sample.sample_id,
                        "question": sample.question,
                        "model": args.model,
                        "prompt_version": PROMPT_VERSION,
                        "rewrites": parse_rewrites(raw),
                        "raw": raw[:500],
                        "error": error,
                    }
                )
                + "\n"
            )
            fh.flush()
            n += 1
            if n % 50 == 0:
                print(
                    f"  rewrites: {n} done, {(time.perf_counter() - started) / n:.1f} s/question",
                    flush=True,
                )
    print(f"rewrites written to {args.out}")
    return 0


def measure(args: argparse.Namespace) -> int:
    from development.evaluation.measure_selection import build_components

    samples = load_samples(args.split, args.dataset)[: args.limit or None]
    rewrites = {}
    for line in args.rewrites.open(encoding="utf-8"):
        r = json.loads(line)
        rewrites[r["sample_id"]] = r["rewrites"]
    done = _resume(args.out)
    components, _text_localizer, _ = build_components(visual_device=None)
    library = components.catalog
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("a", encoding="utf-8") as fh:
        for i, sample in enumerate(samples, 1):
            if sample.sample_id in done:
                continue
            gold = sample.video_id
            try:
                library.get(gold)
                in_library = True
            except KeyError:
                in_library = False
            started = time.perf_counter()
            queries = [sample.question.strip(), *rewrites.get(sample.sample_id, [])]
            rankings = [
                [c.video_id for c in components.retriever.retrieve(q, limit=DEPTH)] for q in queries
            ]
            seconds = time.perf_counter() - started
            variants = {
                "original": rankings[0],
                "fused_all": rrf(rankings),
                "fused_original_x2": rrf(rankings, [2.0] + [1.0] * (len(rankings) - 1)),
            }
            fh.write(
                json.dumps(
                    {
                        "sample_id": sample.sample_id,
                        "gold_video_id": gold,
                        "in_library": in_library,
                        "queries": queries,
                        "ranks": {name: rank_of(gold, r) for name, r in variants.items()},
                        "top30": {name: r[:30] for name, r in variants.items()},
                        "seconds": round(seconds, 2),
                    }
                )
                + "\n"
            )
            fh.flush()
            if i % 50 == 0:
                print(
                    f"  [{i}/{len(samples)}] {seconds:.1f} s for {len(queries)} searches",
                    flush=True,
                )
    return summarize(argparse.Namespace(results=args.out))


def summarize(args: argparse.Namespace) -> int:
    from development.evaluation.paired_stats import compare

    rows = [json.loads(line) for line in args.results.open(encoding="utf-8")]
    lib = [r for r in rows if r["in_library"]]
    print(
        f"{len(rows)} questions; right video not in the library: {len(rows) - len(lib)} "
        f"({(len(rows) - len(lib)) / len(rows):.1%}, no search can find these)"
    )
    print(
        f"\non the {len(lib)} questions whose video is in the library, right video within the top ..."
    )
    print(f"  {'variant':20s}" + "".join(f"{k:>8d}" for k in CUTOFFS))
    names = list(lib[0]["ranks"]) if lib else []
    for name in names:
        hits = [
            sum(1 for r in lib if r["ranks"][name] is not None and r["ranks"][name] <= k) / len(lib)
            for k in CUTOFFS
        ]
        print(f"  {name:20s}" + "".join(f"{h:8.1%}" for h in hits))
    videos = [r["gold_video_id"] for r in lib]
    for k in (10, 30):
        base = [r["ranks"]["original"] is not None and r["ranks"]["original"] <= k for r in lib]
        for name in names[1:]:
            new = [r["ranks"][name] is not None and r["ranks"][name] <= k for r in lib]
            print(f"\ntop {k}, {name} vs original: {compare(base, new, videos).line()}")
    secs = sorted(r["seconds"] for r in rows)
    print(f"\nsearch time per question (all queries): median {secs[len(secs) // 2]:.1f} s")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    w = sub.add_parser("rewrite", help="Sol: Qwen rewrites each question three ways")
    w.add_argument("--split", default="val")
    w.add_argument("--dataset", type=Path, default=Path("MedVidQA"))
    w.add_argument("--url", default="http://127.0.0.1:11434")
    w.add_argument("--model", default="qwen3.6:27b")
    w.add_argument("--timeout", type=float, default=180)
    w.add_argument("--limit", type=int, default=0)
    w.add_argument("--out", type=Path, required=True)
    m = sub.add_parser("measure", help="Sol: search with the original and the rewrites")
    m.add_argument("--split", default="val")
    m.add_argument("--dataset", type=Path, default=Path("MedVidQA"))
    m.add_argument("--rewrites", type=Path, required=True)
    m.add_argument("--limit", type=int, default=0)
    m.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("summarize", help="recall table and paired verdicts")
    s.add_argument("--results", type=Path, required=True)
    args = parser.parse_args(argv)
    return {"rewrite": rewrite, "measure": measure, "summarize": summarize}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
