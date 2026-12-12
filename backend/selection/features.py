"""Candidate pool and features for the learned source selector.

Shared by training (development/evaluation/learn_selector.py) and serving (backend/selection/learned.py)
so the two can never compute features differently. A candidate is a mapping with:

    rank           1-based position in the search order
    retrieval_score  raw search score (cosine-like, roughly -1..1)
    window_score   best transcript-window score for the question (0..1)
    rerank_score   cross-encoder score of question vs. "title. best window text" (raw logit)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

RRF_K = 60
PASSAGE_WORDS = 300

FEATURE_NAMES = (
    "search_conf",
    "search_conf_minus_max",
    "search_conf_z",
    "window",
    "window_minus_max",
    "window_z",
    "rerank",
    "rerank_minus_max",
    "rerank_z",
    "inv_search_rank",
    "inv_rerank_rank",
    "rrf",
)


def passage(title: str, window_text: str) -> str:
    """Text the reranker reads for one video: its title and the start of its best window."""
    return f"{title}. {' '.join(window_text.split()[:PASSAGE_WORDS])}"


def search_confidence(retrieval_score: float) -> float:
    return float(np.clip((retrieval_score + 1.0) / 2.0, 0.0, 1.0))


def fusion_pool(candidates: Sequence[Mapping], size: int) -> list[dict]:
    """Top ``size`` candidates by reciprocal-rank fusion of search rank and reranker rank.

    Returns copies with ``rerank_rank`` and ``rrf`` added; candidates without a window score are dropped.
    """
    usable = [dict(c) for c in candidates if c.get("window_score") is not None]
    by_rerank = sorted(usable, key=lambda c: (-c["rerank_score"], c["rank"]))
    for position, c in enumerate(by_rerank, 1):
        c["rerank_rank"] = position
        c["rrf"] = 1 / (RRF_K + c["rank"]) + 1 / (RRF_K + position)
    return sorted(usable, key=lambda c: (-c["rrf"], c["rank"]))[:size]


def features(pool: Sequence[Mapping]) -> np.ndarray:
    """One row per candidate, mostly relative to the other candidates of the same question."""

    def relative(values) -> list[np.ndarray]:
        v = np.asarray(values, dtype=float)
        return [v, v - v.max(), (v - v.mean()) / (v.std() + 1e-6)]

    cols = []
    cols += relative([search_confidence(c["retrieval_score"]) for c in pool])
    cols += relative([c["window_score"] for c in pool])
    cols += relative([c["rerank_score"] for c in pool])
    cols.append(np.asarray([1 / c["rank"] for c in pool], dtype=float))
    cols.append(np.asarray([1 / c["rerank_rank"] for c in pool], dtype=float))
    cols.append(np.asarray([c["rrf"] for c in pool], dtype=float))
    return np.stack(cols, axis=1)
