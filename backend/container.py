"""Dependency container and production service composition."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from backend.adapters.vision_context import OptionalVisionAdapter
    from backend.config import AppSettings, ProjectPaths
    from backend.services.grounded_qa import GroundedMedicalQAPipeline

LOGGER = logging.getLogger(__name__)


# Defaults chosen on the 2,710 training questions (development/evaluation/measure_selection.py):
# weight 0.8 beat the old 0.5 by +1.7 points (p=0.001); CLIP re-ranking changed 21 of 2,710 choices
# (no clear difference, p=0.078) for ~0.9 s per question, so it is off. The 3,010-question paper run
# used 0.5 and CLIP on; reproduce it with MEDIX_SELECTION_RETRIEVAL_WEIGHT=0.5 MEDIX_CLIP_RERANK=on.
DEFAULT_SELECTION_RETRIEVAL_WEIGHT = 0.8
DEFAULT_CLIP_RERANK = "off"


def selection_overrides(environ: Mapping[str, str]) -> tuple[float, bool]:
    """Read the video-selection switches.

    MEDIX_SELECTION_RETRIEVAL_WEIGHT  weight of the search score when picking among the top 5 (0-1, default 0.8)
    MEDIX_CLIP_RERANK                 "on" re-scores transcript windows with CLIP; "off" (default) skips it.
                                      (Not MEDIX_CLIP_MODE, which schedules encoding of the evidence video clip.)
    """
    raw_weight = environ.get("MEDIX_SELECTION_RETRIEVAL_WEIGHT", "").strip()
    weight = DEFAULT_SELECTION_RETRIEVAL_WEIGHT
    if raw_weight:
        try:
            weight = float(raw_weight)
        except ValueError:
            raise ValueError(
                "MEDIX_SELECTION_RETRIEVAL_WEIGHT must be a number between 0 and 1"
            ) from None
        if not 0 <= weight <= 1:
            raise ValueError("MEDIX_SELECTION_RETRIEVAL_WEIGHT must be a number between 0 and 1")
    clip = (environ.get("MEDIX_CLIP_RERANK", "").strip() or DEFAULT_CLIP_RERANK).lower()
    if clip not in ("on", "off"):
        raise ValueError("MEDIX_CLIP_RERANK must be on or off")
    return weight, clip == "on"


def source_selector_model(environ: Mapping[str, str], visual_rerank: bool) -> Path | None:
    """MEDIX_SOURCE_SELECTOR: "off" (default), "on" (bundled model) or a path to a selector JSON.

    The learned selector (backend/selection/learned.py) was trained on text-only windows, so it
    requires MEDIX_CLIP_RERANK=off. Off by default until it is confirmed end to end.
    """
    from pathlib import Path

    from backend.selection.learned import DEFAULT_MODEL_PATH

    raw = environ.get("MEDIX_SOURCE_SELECTOR", "").strip()
    if raw.lower() in ("", "off"):
        return None
    path = DEFAULT_MODEL_PATH if raw.lower() == "on" else Path(raw).expanduser()
    if not path.is_file():
        raise ValueError(f"MEDIX_SOURCE_SELECTOR model not found: {path}")
    if visual_rerank:
        raise ValueError(
            "MEDIX_SOURCE_SELECTOR needs MEDIX_CLIP_RERANK=off (it was trained without CLIP)"
        )
    return path


def confidence_gate(environ: Mapping[str, str], selector_model: Path | None) -> float | None:
    """MEDIX_CONFIDENCE_GATE: "off" (default), "on" (the cutoff stored with the selector model) or a number.

    Below the cutoff Medix says it is not sure instead of showing a video. The stored cutoff (0.9928) was
    chosen on train out of fold with Learn-then-Test so that, with 90% confidence, at most 10% of answered
    questions cite the wrong video (development/evaluation/gate_guarantee.py).
    Needs MEDIX_SOURCE_SELECTOR, whose probabilities it uses.
    """
    raw = environ.get("MEDIX_CONFIDENCE_GATE", "").strip().lower()
    if raw in ("", "off"):
        return None
    if selector_model is None:
        raise ValueError("MEDIX_CONFIDENCE_GATE needs MEDIX_SOURCE_SELECTOR=on")
    if raw == "on":
        from backend.selection.learned import SelectorModel

        threshold = SelectorModel.load(selector_model).gate_threshold
        if threshold is None:
            raise ValueError(f"MEDIX_CONFIDENCE_GATE=on but {selector_model} has no stored cutoff")
        return float(threshold)
    try:
        threshold = float(raw)
    except ValueError:
        raise ValueError(
            "MEDIX_CONFIDENCE_GATE must be off, on, or a number between 0 and 1"
        ) from None
    if not 0 < threshold < 1:
        raise ValueError("MEDIX_CONFIDENCE_GATE must be off, on, or a number between 0 and 1")
    return threshold


def confidence_gate_mode(environ: Mapping[str, str]) -> str:
    """MEDIX_CONFIDENCE_GATE_MODE: what happens below the cutoff.

    "warn" (default): still answer every question, but start with a caution and flag low_confidence.
    "abstain": show no clip; say Medix is not sure and name the two closest videos.
    """
    mode = environ.get("MEDIX_CONFIDENCE_GATE_MODE", "").strip().lower() or "warn"
    if mode not in ("warn", "abstain"):
        raise ValueError("MEDIX_CONFIDENCE_GATE_MODE must be warn or abstain")
    return mode


@dataclass
class ServiceContainer:
    """Runtime dependencies exposed to the HTTP application."""

    settings: AppSettings
    qa: GroundedMedicalQAPipeline | None
    startup_error: str | None = None
    vision: OptionalVisionAdapter | None = None

    @property
    def ready(self) -> bool:
        return self.settings.research.enabled and self.qa is not None and self.startup_error is None

    @classmethod
    def unavailable(cls, settings: AppSettings, reason: str) -> ServiceContainer:
        return cls(settings=settings, qa=None, startup_error=reason)


class ServiceFactory:
    """Build the production object graph in one explicit location."""

    def __init__(self, settings: AppSettings, paths: ProjectPaths):
        self.settings = settings
        self.paths = paths

    def build(self) -> ServiceContainer:
        if not self.settings.research.enabled:
            return ServiceContainer.unavailable(
                self.settings,
                "The canonical pipeline is disabled. Set research_pipeline.enabled to true.",
            )

        try:
            import os
            from pathlib import Path

            from backend.research_pipeline import ResearchPipelineFactory

            cache_dir = os.environ.get("MEDIX_FEATURE_CACHE")
            clip_mode = os.environ.get("MEDIX_CLIP_MODE", "inline")
            if clip_mode not in ("inline", "overlap"):
                return ServiceContainer.unavailable(
                    self.settings, "MEDIX_CLIP_MODE must be inline or overlap"
                )
            try:
                selection_weight, visual_rerank = selection_overrides(os.environ)
                selector_model = source_selector_model(os.environ, visual_rerank)
                gate = confidence_gate(os.environ, selector_model)
                gate_mode = confidence_gate_mode(os.environ)
            except ValueError as exc:
                return ServiceContainer.unavailable(self.settings, str(exc))
            qa, _components = ResearchPipelineFactory(
                settings=self.settings.research,
                paths=self.paths,
                app_settings=self.settings,
                feature_cache_dir=Path(cache_dir) if cache_dir else None,
                live_transcript_retrieval=True,
                visual_candidate_limit=2,
                clip_mode=clip_mode,
                selection_retrieval_weight=selection_weight,
                visual_rerank=visual_rerank,
                source_selector_model=selector_model,
                confidence_threshold=gate,
                confidence_action=gate_mode,
            ).build()
            max_candidates = int(os.environ.get("MEDIX_MAX_EVIDENCE_CANDIDATES", "2"))
            if max_candidates not in (1, 2):
                return ServiceContainer.unavailable(
                    self.settings, "MEDIX_MAX_EVIDENCE_CANDIDATES must be 1 or 2"
                )
            qa.max_evidence_candidates = max_candidates

            from backend.adapters.vision_context import OptionalVisionAdapter

            vision = None
            provider = os.environ.get("MEDIX_VISION_PROVIDER", "voyager")
            if provider not in {"voyager", "disabled"}:
                return ServiceContainer.unavailable(
                    self.settings, "MEDIX_VISION_PROVIDER must be voyager or disabled"
                )
            if provider == "voyager":
                from backend.adapters.voyager import (
                    VoyagerVisionModel,
                    get_voyager_client,
                    voyager_model,
                )

                vision = OptionalVisionAdapter(
                    VoyagerVisionModel(get_voyager_client(), voyager_model())
                )
            return ServiceContainer(settings=self.settings, qa=qa, vision=vision)
        except Exception as exc:
            LOGGER.exception("Canonical Medix pipeline could not be initialized")
            return ServiceContainer.unavailable(self.settings, str(exc))
