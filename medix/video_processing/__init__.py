"""Offline local-video and frame-extraction adapters."""

from medix.video_processing.base import (
    ClipArtifact,
    ClipExtractor,
    FrameExtractor,
    FrameSample,
    VideoUnavailableError,
)
from medix.video_processing.ffmpeg import (
    FFmpegClipExtractor,
    FFmpegFrameExtractor,
    LocalVideoRepository,
)
from medix.video_processing.on_demand import OnDemandVideoRepository

__all__ = [
    "ClipArtifact",
    "ClipExtractor",
    "FFmpegClipExtractor",
    "FFmpegFrameExtractor",
    "FrameExtractor",
    "FrameSample",
    "LocalVideoRepository",
    "OnDemandVideoRepository",
    "VideoUnavailableError",
]
