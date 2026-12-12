"""Learned source selector: choose the video from the top search results with a trained model.

Replaces the fixed ``w x search + (1 - w) x moment`` rule. For one question it
1. takes the top ``depth`` search results,
2. finds each video's best transcript window (text only, as trained),
3. scores "title. window text" against the question with a cross-encoder,
4. builds a pool of ``pool`` candidates by rank fusion and scores them with a logistic model.
Candidates are returned best first; the second becomes the retry video.

The model is a plain JSON file (see development/evaluation/learn_selector.py --export).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from backend.domain import CandidateAttempt, LocalizationRequest
from backend.performance import timed
from backend.selection.features import (
    FEATURE_NAMES,
    features,
    fusion_pool,
    passage,
    search_confidence,
)
from backend.transcripts import TranscriptUnavailableError
from backend.video_processing import VideoUnavailableError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from backend.domain import VideoCandidate

# v2 uses a MiniLM reranker fine-tuned on MedVidQA train (development/evaluation/finetune_reranker.py);
# its weights live in data/models/ (not in git). v1 uses the stock MiniLM cross-encoder from Hugging Face.
DEFAULT_MODEL_PATH = Path(__file__).with_name("source_selector_v2.json")
V1_MODEL_PATH = Path(__file__).with_name("source_selector_v1.json")
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def reranker_location(name: str) -> str | Path:
    """A Hugging Face id, or a local folder for a fine-tuned reranker (absolute, or relative to the project)."""
    if not (name.startswith(("data/", "./", "/", "~")) or name.endswith("/")):
        return name
    path = Path(name).expanduser()
    path = path if path.is_absolute() else PROJECT_ROOT / path
    if not (path / "config.json").is_file():
        raise FileNotFoundError(
            f"fine-tuned reranker not found at {path}. Copy it from Sol "
            "(data/performance/finetune-v1/models/ms-marco-MiniLM-L-6-v2), or use the v1 selector: "
            f"MEDIX_SOURCE_SELECTOR={V1_MODEL_PATH.relative_to(PROJECT_ROOT)}"
        )
    return path


@dataclass(frozen=True)
class SelectorModel:
    version: str
    depth: int
    pool: int
    reranker: str
    reranker_revision: str | None
    mean: np.ndarray
    scale: np.ndarray
    coef: np.ndarray
    intercept: float
    gate_threshold: float | None = (
        None  # stored by development/evaluation/gate_guarantee.py (Learn-then-Test)
    )

    @classmethod
    def load(cls, path: Path) -> SelectorModel:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if tuple(data["features"]) != FEATURE_NAMES:
            raise ValueError(f"{path}: feature list does not match this code version")
        return cls(
            version=data["version"],
            depth=int(data["depth"]),
            pool=int(data["pool"]),
            reranker=data["reranker"],
            reranker_revision=data.get("reranker_revision"),
            mean=np.asarray(data["mean"], dtype=float),
            scale=np.asarray(data["scale"], dtype=float),
            coef=np.asarray(data["coef"], dtype=float),
            intercept=float(data["intercept"]),
            gate_threshold=(data.get("confidence_gate") or {}).get("threshold"),
        )

    def probabilities(self, rows: np.ndarray) -> np.ndarray:
        z = ((rows - self.mean) / self.scale) @ self.coef + self.intercept
        return 1 / (1 + np.exp(-z))


def load_cross_encoder(name: str, revision: str | None = None, device: str | None = None):
    """Load a cross-encoder that returns raw scores (the scale the selector was trained on)."""
    import torch
    from sentence_transformers import CrossEncoder

    location = reranker_location(name)
    if isinstance(location, Path):
        name, revision = str(location), None

    identity = torch.nn.Identity()
    for kwargs in ({"activation_fn": identity}, {"default_activation_function": identity}, {}):
        try:
            return CrossEncoder(name, max_length=512, revision=revision, device=device, **kwargs)
        except TypeError:
            continue
    raise RuntimeError(f"could not load cross-encoder {name}")


class LearnedSourceSelector:
    """Rank retrieved videos with the learned model; text-only windows, as trained."""

    def __init__(self, model: SelectorModel, *, text_localizer: Any, reranker: Any):
        self.model = model
        self.text_localizer = text_localizer
        self.reranker = reranker

    @property
    def depth(self) -> int:
        return self.model.depth

    @property
    def model_name(self) -> str:
        return f"learned-source-selector-{self.model.version}:{self.model.reranker}:pool-{self.model.pool}"

    @timed("selection.learned")
    def rank(self, question: str, retrieved: Sequence[VideoCandidate], catalog: Any):
        """Return (all attempts, [(probability, rank, attempt, document)] best first)."""
        rows, attempts, documents = [], [], {}
        for rank, cand in enumerate(retrieved, 1):
            conf = search_confidence(cand.retrieval_score)
            try:
                document = catalog.get(cand.video_id)
                best = self.text_localizer.rank_candidates(
                    LocalizationRequest(
                        question=question,
                        video_id=cand.video_id,
                        duration_seconds=document.duration_seconds,
                    )
                )[0]
            except (KeyError, TranscriptUnavailableError, VideoUnavailableError, IndexError) as exc:
                attempts.append(
                    self._attempt(cand, rank, conf, failure=f"{type(exc).__name__}: {exc}")
                )
                continue
            documents[cand.video_id] = document
            rows.append(
                {
                    "rank": rank,
                    "video_id": cand.video_id,
                    "title": cand.title,
                    "retrieval_score": float(cand.retrieval_score),
                    "window_score": float(best.transcript_score),
                    "start": float(best.start_seconds),
                    "end": float(best.end_seconds),
                    "text": passage(cand.title or "", best.text),
                }
            )
        if not rows:
            return attempts, []
        scores = self.reranker.predict(
            [(question, r["text"]) for r in rows], batch_size=32, show_progress_bar=False
        )
        for r, s in zip(rows, scores, strict=True):
            r["rerank_score"] = float(s)
        pool = fusion_pool(rows, self.model.pool)
        probs = self.model.probabilities(features(pool)) if pool else np.empty(0)
        prob_of = {c["video_id"]: float(p) for c, p in zip(pool, probs, strict=True)}
        ordered = []
        for r in rows:
            p = prob_of.get(r["video_id"])  # outside the pool: kept as an attempt, never selected
            attempt = self._attempt_from_row(r, p)
            attempts.append(attempt)
            if p is not None:
                ordered.append((p, r["rank"], attempt, documents[r["video_id"]]))
        ordered.sort(key=lambda item: (-item[0], item[1]))
        attempts.sort(key=lambda a: a.retrieval_rank)
        return attempts, ordered

    @staticmethod
    def _attempt(cand, rank: int, conf: float, *, failure: str) -> CandidateAttempt:
        return CandidateAttempt(
            video_id=cand.video_id,
            title=cand.title,
            retrieval_rank=rank,
            retrieval_score=cand.retrieval_score,
            retrieval_confidence=conf,
            localization_score=None,
            joint_score=None,
            predicted_start_seconds=None,
            predicted_end_seconds=None,
            evidence_bundle_id=None,
            failure_reason=failure,
        )

    @staticmethod
    def _attempt_from_row(r: dict, probability: float | None) -> CandidateAttempt:
        return CandidateAttempt(
            video_id=r["video_id"],
            title=r["title"],
            retrieval_rank=r["rank"],
            retrieval_score=r["retrieval_score"],
            retrieval_confidence=search_confidence(r["retrieval_score"]),
            localization_score=r["window_score"],
            joint_score=probability,
            predicted_start_seconds=r["start"],
            predicted_end_seconds=r["end"],
            evidence_bundle_id=None,
            failure_reason=None,
        )


def build_selector(
    text_localizer: Any, *, model_path: Path | None = None, device: str | None = None
) -> LearnedSourceSelector:
    model = SelectorModel.load(model_path or DEFAULT_MODEL_PATH)
    reranker = load_cross_encoder(model.reranker, model.reranker_revision, device)
    return LearnedSourceSelector(model, text_localizer=text_localizer, reranker=reranker)
