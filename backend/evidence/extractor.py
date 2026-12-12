"""Assemble predicted transcript, frame, and clip evidence into one bundle."""

from __future__ import annotations

import contextvars
import hashlib
import json
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

import numpy as np

from backend.domain import (
    ClipEvidence,
    EvidenceBundle,
    FrameEvidence,
    TranscriptEvidence,
)
from backend.performance import timed
from backend.transcripts import TranscriptUnavailableError
from backend.video_processing import VideoUnavailableError

if TYPE_CHECKING:
    from backend.evidence.store import EvidenceArtifactStore
    from backend.transcripts import TranscriptRepository
    from backend.video_processing import ClipExtractor, FrameExtractor


class EvidenceUnavailableError(LookupError):
    """Raised when a complete grounded evidence bundle cannot be produced."""


@dataclass(frozen=True)
class EvidenceExtractionRequest:
    question: str
    video_id: str
    source_uri: str
    start_seconds: float
    end_seconds: float
    localization_model: str
    scores: dict[str, float | None] = field(default_factory=dict)
    provenance: dict[str, str | int | float | bool | None] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.question.strip() or not self.video_id.strip():
            raise ValueError("question and video_id must not be empty")
        if not self.source_uri.strip() or not self.localization_model.strip():
            raise ValueError("source_uri and localization_model must not be empty")
        if self.start_seconds < 0 or self.end_seconds <= self.start_seconds:
            raise ValueError("evidence extraction requires a valid interval")


CLIP_MODES = ("inline", "overlap")


@dataclass(frozen=True, eq=False)
class PendingClip:
    """A clip whose encoding runs in the background; resolved by `finalize`.

    `artifact_path` is the deterministic store path, so answers can reference it
    before encoding finishes. Answer text never depends on the clip.
    """

    start_seconds: float
    end_seconds: float
    artifact_path: str
    future: Future = field(repr=False)


class EvidenceExtractor:
    """Create bundles using only a model-predicted temporal interval.

    clip_mode="inline" encodes the MP4 clip before returning (original behaviour).
    clip_mode="overlap" runs the same preflight checks inline, then encodes in a
    background thread so the encode overlaps answer generation; callers must call
    `finalize` before using the bundle's clip or returning a response.
    """

    def __init__(
        self,
        *,
        transcript_repository: TranscriptRepository,
        frame_extractor: FrameExtractor,
        clip_extractor: ClipExtractor,
        store: EvidenceArtifactStore,
        frames_per_bundle: int = 3,
        clip_mode: str = "inline",
    ):
        if frames_per_bundle < 1:
            raise ValueError("frames_per_bundle must be positive")
        if clip_mode not in CLIP_MODES:
            raise ValueError(f"clip_mode must be one of {', '.join(CLIP_MODES)}")
        self.transcript_repository = transcript_repository
        self.frame_extractor = frame_extractor
        self.clip_extractor = clip_extractor
        self.store = store
        self.frames_per_bundle = frames_per_bundle
        self.clip_mode = clip_mode
        self._clip_pool = (
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="medix-clip")
            if clip_mode == "overlap"
            else None
        )

    @timed("evidence.extract")
    def extract(self, request: EvidenceExtractionRequest) -> EvidenceBundle:
        try:
            transcript = self._transcript(request)
            frames = self._frames(request)
            clip = self._clip(request) if self._clip_pool is None else self._start_clip(request)
        except (TranscriptUnavailableError, VideoUnavailableError) as exc:
            raise EvidenceUnavailableError(str(exc)) from exc

        bundle = EvidenceBundle(
            bundle_id=self._bundle_id(request),
            question=request.question,
            video_id=request.video_id,
            source_uri=request.source_uri,
            predicted_start_seconds=request.start_seconds,
            predicted_end_seconds=request.end_seconds,
            localization_model=request.localization_model,
            transcript=transcript,
            frames=frames,
            clip=clip,
            scores=dict(request.scores),
            provenance={
                **request.provenance,
                "contains_gold_timestamps": False,
                "artifact_schema_version": 1,
            },
        )
        if not isinstance(clip, PendingClip):
            self.store.write_manifest(bundle.bundle_id, bundle.as_dict())
        return bundle

    @timed("evidence.clip_start")
    def _start_clip(self, request: EvidenceExtractionRequest) -> PendingClip:
        preflight = getattr(self.clip_extractor, "preflight", None)
        if preflight is not None:
            preflight(request.video_id, request.start_seconds, request.end_seconds)
        path = self.store.clip_path(request.video_id, request.start_seconds, request.end_seconds)
        # Copy the request context so the background encode keeps reporting its spans
        # to this request's trace; they overlap the generation spans by design.
        context = contextvars.copy_context()
        future = self._clip_pool.submit(context.run, self._clip, request)
        return PendingClip(
            start_seconds=request.start_seconds,
            end_seconds=request.end_seconds,
            artifact_path=self.store.relative_path(path),
            future=future,
        )

    @timed("evidence.clip_wait")
    def finalize(self, bundle: EvidenceBundle) -> EvidenceBundle:
        """Wait for an overlapped clip, persist the manifest and return a complete bundle."""
        clip = bundle.clip
        if not isinstance(clip, PendingClip):
            return bundle
        try:
            resolved = clip.future.result()
        except (TranscriptUnavailableError, VideoUnavailableError) as exc:
            raise EvidenceUnavailableError(str(exc)) from exc
        final = replace(bundle, clip=resolved)
        self.store.write_manifest(final.bundle_id, final.as_dict())
        return final

    @timed("evidence.transcript")
    def _transcript(
        self,
        request: EvidenceExtractionRequest,
    ) -> tuple[TranscriptEvidence, ...]:
        cues = self.transcript_repository.load(request.video_id)
        selected = tuple(
            TranscriptEvidence(
                start_seconds=cue.start_seconds,
                end_seconds=cue.end_seconds,
                text=cue.text,
            )
            for cue in cues
            if cue.end_seconds > request.start_seconds and cue.start_seconds < request.end_seconds
        )
        if not selected:
            raise EvidenceUnavailableError("No transcript overlaps the predicted interval")
        return selected

    @timed("evidence.frames")
    def _frames(
        self,
        request: EvidenceExtractionRequest,
    ) -> tuple[FrameEvidence, ...]:
        timestamps = tuple(
            float(value)
            for value in np.linspace(
                request.start_seconds,
                request.end_seconds,
                self.frames_per_bundle + 2,
            )[1:-1]
        )
        samples = self.frame_extractor.extract(request.video_id, timestamps)
        evidence = []
        for sample in samples:
            path = self.store.frame_path(sample.video_id, sample.timestamp_seconds)
            digest = self.store.write_bytes(path, sample.jpeg_bytes)
            evidence.append(
                FrameEvidence(
                    timestamp_seconds=sample.timestamp_seconds,
                    artifact_path=self.store.relative_path(path),
                    sha256=digest,
                )
            )
        return tuple(evidence)

    @timed("evidence.clip")
    def _clip(self, request: EvidenceExtractionRequest) -> ClipEvidence:
        path = self.store.clip_path(
            request.video_id,
            request.start_seconds,
            request.end_seconds,
        )
        artifact = self.clip_extractor.extract(
            request.video_id,
            request.start_seconds,
            request.end_seconds,
            path,
        )
        return ClipEvidence(
            start_seconds=request.start_seconds,
            end_seconds=request.end_seconds,
            duration_seconds=artifact.duration_seconds,
            artifact_path=self.store.relative_path(artifact.path),
            sha256=self.store.sha256(artifact.path),
        )

    @staticmethod
    def _bundle_id(request: EvidenceExtractionRequest) -> str:
        identity = "\n".join(
            (
                request.video_id,
                f"{request.start_seconds:.3f}",
                f"{request.end_seconds:.3f}",
                request.question.strip(),
                request.localization_model,
                json.dumps(request.scores, sort_keys=True),
                json.dumps(request.provenance, sort_keys=True),
            )
        )
        return hashlib.sha256(identity.encode()).hexdigest()[:24]
