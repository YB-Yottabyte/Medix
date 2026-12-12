"""BM25 baseline for the paper (Table "Selection accuracy", row "BM25 on transcripts, first result").

Indexes every library video (title + full transcript) with Okapi BM25 (k1=1.5, b=0.75) and ranks the
whole library for each question. Also reports BM25 restricted to the same top-30 candidates the selector
sees. No models, no LLM.

    uv run --no-sync --with rank-bm25 python -m development.evaluation.bm25_baseline \
        --train ~/Downloads/finetune-v1/train.ft.jsonl --eval ~/Downloads/finetune-v1/val.ft.jsonl \
        --catalog data/medvidqa_video_catalog.json \
        --transcripts development/evaluation/results/week1/2026-10-04-final-resource-snapshot-v1/transcript_cache \
        --out development/evaluation/results/bm25_baseline
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np
from rank_bm25 import BM25Okapi

STOP = set(
    """a an the and or of to in on for with is are was were be been how what which who when why do does
can i my you your it this that these those at by from as into about should could would will his her their
its we our me us they them he she not no if so than then there""".split()
)


def tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOP]


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.open()]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--train", type=Path, required=True)
    p.add_argument("--eval", type=Path, required=True)
    p.add_argument("--catalog", type=Path, required=True)
    p.add_argument("--transcripts", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()

    docs = json.loads(a.catalog.read_text())["documents"]
    ids, corpus, missing = [], [], 0
    for d in docs:
        f = a.transcripts / f"{d['video_id']}.json"
        text = " ".join(s["text"] for s in json.loads(f.read_text())) if f.exists() else ""
        missing += not text
        ids.append(d["video_id"])
        corpus.append(tokens(f"{d['title']} {d['title']} {text}"))  # title counted twice
    bm25 = BM25Okapi(corpus)
    index = {v: i for i, v in enumerate(ids)}

    results = {"library_videos": len(ids), "without_transcript": missing}
    for split, path in (("train", a.train), ("val", a.eval)):
        recs = load(path)
        lib_right, lib_top5, pool_right = [], [], []
        for r in recs:
            s = bm25.get_scores(tokens(r["question"]))
            order = np.argsort(-s)
            lib_right.append(ids[order[0]] == r["gold_video_id"])
            lib_top5.append(r["gold_video_id"] in {ids[i] for i in order[:5]})
            cands = [c["video_id"] for c in r["candidates"][:30] if c["video_id"] in index]
            best = max(cands, key=lambda v: s[index[v]]) if cands else None
            pool_right.append(best == r["gold_video_id"])
        results[split] = {
            "n": len(recs),
            "library_first": round(100 * np.mean(lib_right), 1),
            "library_top5": round(100 * np.mean(lib_top5), 1),
            "top30_candidates_first": round(100 * np.mean(pool_right), 1),
        }
        results[split + "_right"] = [bool(x) for x in lib_right]
        print(split, results[split], flush=True)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "bm25.json").write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
