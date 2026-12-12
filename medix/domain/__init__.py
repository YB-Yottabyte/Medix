"""Typed domain objects shared by Medix pipeline stages."""

from medix.domain.answer import EvidenceCitation, GroundedAnswer, GroundedClaim
from medix.domain.evidence import (
    ClipEvidence,
    EvidenceBundle,
    FrameEvidence,
    TranscriptEvidence,
)
from medix.domain.pipeline import (
    CandidateAttempt,
    EndToEndPipelineResult,
    GroundedMedicalPipelineResult,
)
from medix.domain.video import (
    LocalizationRequest,
    TemporalSegment,
    TranscriptCue,
    VideoCandidate,
    VideoDocument,
)

__all__ = [
    "CandidateAttempt",
    "ClipEvidence",
    "EndToEndPipelineResult",
    "EvidenceBundle",
    "EvidenceCitation",
    "FrameEvidence",
    "GroundedAnswer",
    "GroundedClaim",
    "GroundedMedicalPipelineResult",
    "LocalizationRequest",
    "TemporalSegment",
    "TranscriptCue",
    "TranscriptEvidence",
    "VideoCandidate",
    "VideoDocument",
]
