"""Timestamped transcript storage contracts."""

from medix.transcripts.base import TranscriptRepository, TranscriptUnavailableError
from medix.transcripts.cache import CachedTranscriptRepository

__all__ = [
    "CachedTranscriptRepository",
    "TranscriptRepository",
    "TranscriptUnavailableError",
]
