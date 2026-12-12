"""Selector ablations for the paper (Table "Selector ablations"): which parts of the learned selector matter.

Uses the saved fine-tune replay (per question: top 30 search results with search, window and reranker
scores; train reranker scores are out of fold). Same features, pool and model as learn_selector.py /
backend/selection/features.py. Train numbers are out of fold (GroupKFold by reference video); validation
numbers come from a model trained on all of train. No model downloads, no LLM.

    uv run --no-sync python -m development.evaluation.selector_ablations \
        --train ~/Downloads/finetune-v1/train.ft.jsonl --eval ~/Downloads/finetune-v1/val.ft.jsonl \
        --out development/evaluation/results/selector_ablations
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from backend.selection.features import FEATURE_NAMES, features, fusion_pool
from development.evaluation.learn_selector import candidates, load, make_model, reranker_key
from development.evaluation.paired_stats import compare

FT_MINILM = "ft:ms-marco-MiniLM-L-6-v2"
ALL = tuple(range(len(FEATURE_NAMES)))
RELATIVE = {1, 2, 4, 5, 7, 8}  # *_minus_max, *_z
RERANK = {6, 7, 8, 10, 11}  # reranker score columns, reranker rank, fused rank
RANKS = {9, 10, 11}  # inverse search rank, inverse reranker rank, fused rank


def search_pool(cands: list[dict], size: int) -> list[dict]:
    """Pool by search rank only (for the variant without any reranker)."""
    pool = fusion_pool(cands, len(cands))
    return sorted(pool, key=lambda c: c["rank"])[:size]


def build(records, key, pool_size, cols, pool_fn):
    rows, labels = [], []
    for r in records:
        pool = pool_fn(candidates(r, key), pool_size)
        if pool:
            rows.append(features(pool)[:, cols])
            labels += [c["video_id"] == r["gold_video_id"] for c in pool]
    return np.vstack(rows), np.asarray(labels, dtype=int)


def pick(model, record, key, pool_size, cols, pool_fn):
    pool = pool_fn(candidates(record, key), pool_size)
    if not pool:
        return None
    return pool[int(np.argmax(model.predict_proba(features(pool)[:, cols])[:, 1]))]["video_id"]


def evaluate(train, val, key, pool_size=20, cols=ALL, pool_fn=fusion_pool, fraction=1.0, seed=0):
    from sklearn.model_selection import GroupKFold

    rng = np.random.default_rng(seed)
    cols = list(cols)

    def subsample(rows):
        if fraction >= 1.0:
            return rows
        videos = sorted({r["gold_video_id"] for r in rows})
        keep = set(
            rng.choice(videos, size=max(1, int(round(fraction * len(videos)))), replace=False)
        )
        return [r for r in rows if r["gold_video_id"] in keep]

    groups = np.asarray([r["gold_video_id"] for r in train])
    oof = [None] * len(train)
    for tr, te in GroupKFold(n_splits=5).split(train, groups=groups):
        fit_rows = subsample([train[i] for i in tr])
        model = make_model("logistic").fit(*build(fit_rows, key, pool_size, cols, pool_fn))
        for i in te:
            oof[i] = pick(model, train[i], key, pool_size, cols, pool_fn)
    model = make_model("logistic").fit(*build(subsample(train), key, pool_size, cols, pool_fn))
    val_picks = [pick(model, r, key, pool_size, cols, pool_fn) for r in val]
    train_right = [p == r["gold_video_id"] for p, r in zip(oof, train, strict=False)]
    val_right = [p == r["gold_video_id"] for p, r in zip(val_picks, val, strict=False)]
    return train_right, val_right


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--train", type=Path, required=True)
    parser.add_argument("--eval", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    train, val = load(args.train), load(args.eval)
    ft = reranker_key(train, FT_MINILM)
    stock = reranker_key(train, "cross-encoder/ms-marco-MiniLM-L-6-v2")
    bge = reranker_key(train, "ft:bge-reranker-v2-m3")

    variants = [
        ("Full selector (v2)", dict(key=ft)),
        (
            "- relative features (gaps, z-scores)",
            dict(key=ft, cols=[c for c in ALL if c not in RELATIVE]),
        ),
        (
            "- reranker (pool and features by search only)",
            dict(key=ft, cols=[c for c in ALL if c not in RERANK], pool_fn=search_pool),
        ),
        ("- rank and fusion features", dict(key=ft, cols=[c for c in ALL if c not in RANKS])),
        ("pool 10", dict(key=ft, pool_size=10)),
        ("pool 30", dict(key=ft, pool_size=30)),
        ("stock MiniLM reranker (not fine-tuned)", dict(key=stock)),
        ("bge-m3 reranker, fine-tuned", dict(key=bge)),
    ]
    results, full = {}, None
    for name, kw in variants:
        tr, va = evaluate(train, val, **kw)
        if full is None:
            full = (tr, va)
        results[name] = {
            "train_oof": round(100 * np.mean(tr), 1),
            "val": round(100 * np.mean(va), 1),
            "vs_full_train": compare(full[0], tr) if name != variants[0][0] else None,
            "vs_full_val": compare(full[1], va) if name != variants[0][0] else None,
        }
        print(
            f"{name:48s} train {results[name]['train_oof']:5.1f}  val {results[name]['val']:5.1f}",
            flush=True,
        )
    for fraction in (0.25, 0.5):
        trs, vas = [], []
        for seed in range(3):
            tr, va = evaluate(train, val, key=ft, fraction=fraction, seed=seed)
            trs.append(100 * np.mean(tr))
            vas.append(100 * np.mean(va))
        name = f"{int(fraction * 100)}% of training questions (3 draws)"
        results[name] = {
            "train_oof": round(float(np.mean(trs)), 1),
            "train_sd": round(float(np.std(trs)), 1),
            "val": round(float(np.mean(vas)), 1),
            "val_sd": round(float(np.std(vas)), 1),
        }
        print(
            f"{name:48s} train {results[name]['train_oof']:5.1f}±{results[name]['train_sd']}  "
            f"val {results[name]['val']:5.1f}±{results[name]['val_sd']}",
            flush=True,
        )
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "ablations.json").write_text(json.dumps(results, indent=2, default=str))


if __name__ == "__main__":
    main()
