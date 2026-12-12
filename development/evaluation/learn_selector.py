"""Learn how to pick the video from the candidates, instead of a fixed 0.8 x search + 0.2 x moment rule.

Inputs are measure_rerank.py runs (per question: up to 30 retrieved videos with the search score, the
best transcript-window score and each reranker's score). A small model is trained on the *train*
questions to score each candidate, and the highest-scoring candidate in the pool is picked. It is then
evaluated once on *validation* against today's rule on the same questions, with the paired verdict.

Features and the candidate pool come from backend/selection/features.py, the same code the server
uses, so a model exported here behaves identically in Medix. Model type and pool size are chosen by
cross-validation on train (grouped by video); validation is never used for choices.

    uv run python -m development.evaluation.learn_selector \
        --train ~/Downloads/rerank-v1/train.rerank.jsonl --eval ~/Downloads/rerank-v1/val.rerank.jsonl \
        --reranker ms-marco-MiniLM-L-6-v2 --models logistic --pools 20 \
        --export backend/selection/source_selector_v1.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from backend.selection.features import FEATURE_NAMES, features, fusion_pool, search_confidence
from development.evaluation.paired_stats import compare

BASE_WEIGHT = (
    0.8  # today's rule: 0.8 x search confidence + 0.2 x text window score, among search's top 5
)
RERANKER_REVISIONS = {
    "cross-encoder/ms-marco-MiniLM-L-6-v2": "233902d25c440f23af6f7d6e94d2946bac0bee0a"
}


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.expanduser().open(encoding="utf-8")]


def reranker_key(records: list[dict], name: str) -> str:
    keys = sorted(
        {k for r in records[:50] for c in r["candidates"] for k in c if k.startswith("score::")}
    )
    matches = [k for k in keys if name.lower() in k.lower()]
    if len(matches) != 1:
        raise SystemExit(f"--reranker {name!r} must match exactly one of {keys}")
    return matches[0]


def candidates(record: dict, key: str) -> list[dict]:
    """Saved candidates in the shape backend.selection.features expects."""
    out = []
    for c in record["candidates"]:
        if "window_score" not in c or key not in c:
            continue
        out.append(
            {
                "rank": c["rank"],
                "video_id": c["video_id"],
                "retrieval_score": c["retrieval_score"],
                "window_score": c["window_score"],
                "rerank_score": c[key],
            }
        )
    return out


def baseline_pick(record: dict) -> str | None:
    top5 = [
        c for c in sorted(record["candidates"], key=lambda c: c["rank"])[:5] if "window_score" in c
    ]
    if not top5:
        return None
    score = (
        lambda c: BASE_WEIGHT * search_confidence(c["retrieval_score"])
        + (1 - BASE_WEIGHT) * c["window_score"]
    )
    return max(top5, key=lambda c: (score(c), -c["rank"]))["video_id"]


def dataset(records: list[dict], key: str, pool_size: int):
    rows, labels = [], []
    for r in records:
        pool = fusion_pool(candidates(r, key), pool_size)
        if pool:
            rows.append(features(pool))
            labels += [c["video_id"] == r["gold_video_id"] for c in pool]
    return np.vstack(rows), np.asarray(labels, dtype=int)


def make_model(name: str):
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    if name == "logistic":
        return make_pipeline(
            StandardScaler(), LogisticRegression(C=1.0, max_iter=2000, class_weight="balanced")
        )
    return HistGradientBoostingClassifier(
        max_depth=3, learning_rate=0.05, max_iter=200, class_weight="balanced", random_state=0
    )


def picks(model, records: list[dict], key: str, pool_size: int) -> list[str | None]:
    out = []
    for r in records:
        pool = fusion_pool(candidates(r, key), pool_size)
        out.append(
            pool[int(np.argmax(model.predict_proba(features(pool))[:, 1]))]["video_id"]
            if pool
            else None
        )
    return out


def out_of_fold_picks(
    records: list[dict], key: str, model_name: str, pool_size: int, folds: int = 5
) -> list[str | None]:
    """Each question's pick from a model that never saw that question's video (GroupKFold by video)."""
    from sklearn.model_selection import GroupKFold

    groups = np.asarray([r["gold_video_id"] for r in records])
    chosen: list[str | None] = [None] * len(records)
    for tr, te in GroupKFold(n_splits=folds).split(records, groups=groups):
        model = make_model(model_name).fit(*dataset([records[i] for i in tr], key, pool_size))
        for i, p in zip(te, picks(model, [records[i] for i in te], key, pool_size), strict=True):
            chosen[i] = p
    return chosen


def out_of_fold(
    records: list[dict], key: str, model_name: str, pool_size: int, folds: int = 5
) -> list[bool]:
    chosen = out_of_fold_picks(records, key, model_name, pool_size, folds)
    return [p == r["gold_video_id"] for p, r in zip(chosen, records, strict=True)]


def export(
    model,
    path: Path,
    *,
    reranker: str,
    pool: int,
    depth: int,
    train_n: int,
    cv: dict,
    reranker_path: str | None = None,
) -> None:
    scaler, logistic = model[0], model[-1]
    payload = {
        "version": "v1",
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "trained_on": f"MedVidQA train ({train_n} questions), development/evaluation/learn_selector.py",
        "depth": depth,
        "pool": pool,
        "reranker": reranker_path or reranker,
        "reranker_revision": None if reranker_path else RERANKER_REVISIONS.get(reranker),
        "reranker_scores_from": reranker,
        "features": list(FEATURE_NAMES),
        "mean": scaler.mean_.tolist(),
        "scale": scaler.scale_.tolist(),
        "coef": logistic.coef_.ravel().tolist(),
        "intercept": float(logistic.intercept_[0]),
        "train_cross_validation_vs_rule": cv,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--train", type=Path, required=True)
    parser.add_argument("--eval", type=Path, required=True)
    parser.add_argument(
        "--reranker", default="ms-marco-MiniLM-L-6-v2", help="substring of the saved reranker id"
    )
    parser.add_argument("--models", default="logistic,boosted")
    parser.add_argument("--pools", default="10,20,30", help="pool sizes to try in cross-validation")
    parser.add_argument(
        "--export", type=Path, help="write the chosen logistic model as the production JSON"
    )
    parser.add_argument(
        "--reranker-path",
        help="where the server loads the reranker from, e.g. a fine-tuned folder "
        "data/models/medvidqa-reranker-minilm-v1 (default: the Hugging Face id)",
    )
    args = parser.parse_args(argv)
    train, val = load(args.train), load(args.eval)
    key = reranker_key(train, args.reranker)
    reranker = key.removeprefix("score::")
    depth = max(len(r["candidates"]) for r in train)
    print(f"train {len(train)} questions, eval {len(val)}; reranker {reranker}; depth {depth}")

    groups = [r["gold_video_id"] for r in train]
    base = [baseline_pick(r) == r["gold_video_id"] for r in train]
    print(
        f"\ncross-validation on train (5 folds, grouped by video); today's rule: {sum(base) / len(base):.1%}"
    )
    best = None
    for model_name in args.models.split(","):
        for size in (int(s) for s in args.pools.split(",")):
            oof = out_of_fold(train, key, model_name, size)
            result = compare(base, oof, groups)
            print(f"  {model_name:9s} pool {size:2d}: {sum(oof) / len(oof):.1%}  {result.line()}")
            if best is None or sum(oof) > best[0]:
                best = (sum(oof), model_name, size, result)
    _, model_name, size, cv_result = best
    model = make_model(model_name).fit(*dataset(train, key, size))

    videos = [r["gold_video_id"] for r in val]
    base_val = [baseline_pick(r) == r["gold_video_id"] for r in val]
    learned = [
        p == r["gold_video_id"] for p, r in zip(picks(model, val, key, size), val, strict=True)
    ]
    print(f"\nchosen on train: {model_name}, pool {size}")
    print(
        f"eval ({len(val)} questions): today's rule {sum(base_val) / len(val):.1%}; "
        f"learned selector {sum(learned) / len(val):.1%}"
    )
    print(f"learned vs today: {compare(base_val, learned, videos).line()}")
    if args.export:
        if model_name != "logistic":
            parser.error("--export writes logistic models only; pass --models logistic")
        export(
            model,
            args.export,
            reranker=reranker,
            pool=size,
            depth=depth,
            train_n=len(train),
            cv=cv_result.as_dict(),
            reranker_path=args.reranker_path,
        )
        print(f"exported -> {args.export}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
