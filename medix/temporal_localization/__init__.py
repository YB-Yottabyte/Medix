"""Temporal-localization contracts.

Concrete learned models belong in this package. Evaluation-only oracle and
random baselines live under ``evaluation`` so production composition cannot
select them accidentally.
"""

from medix.temporal_localization.base import TemporalLocalizer
from medix.temporal_localization.ccal import (
    CCALSpanLocalizer,
    CCALSpanPrediction,
    TranscriptDocument,
    TransformersCCALSpanPredictor,
)
from medix.temporal_localization.multimodal import (
    MultimodalLocalizationResult,
    MultimodalWindowLocalizer,
)
from medix.temporal_localization.transcript import TranscriptWindowLocalizer

__all__ = [
    "CCALSpanLocalizer",
    "CCALSpanPrediction",
    "MultimodalLocalizationResult",
    "MultimodalWindowLocalizer",
    "TemporalLocalizer",
    "TranscriptDocument",
    "TranscriptWindowLocalizer",
    "TransformersCCALSpanPredictor",
]
