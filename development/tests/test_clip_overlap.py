"""Overlapped clip extraction must change scheduling only, not outcomes.

Run: uv run --no-sync --with pytest python -m pytest development/tests/test_clip_overlap.py -q
"""

from __future__ import annotations

import threading
import time
from pathlib import Path  # noqa: TC003

import pytest

from backend.domain import TemporalSegment, TranscriptCue, VideoCandidate, VideoDocument
from backend.evidence import EvidenceArtifactStore, EvidenceExtractor
from backend.evidence.extractor import PendingClip
from backend.generation import EvidenceGroundedAnswerGenerator
from backend.generation.base import AnswerClaimDraft, StructuredAnswerDraft
from backend.services.end_to_end import EndToEndMedicalPipeline
from backend.services.grounded_qa import GroundedMedicalQAPipeline
from backend.video_processing import FrameSample, VideoUnavailableError
from backend.video_processing.base import ClipArtifact
from backend.video_retrieval import VideoCatalog

CUES = (
    TranscriptCue(
        start_seconds=10.0, duration_seconds=5.0, text="apply firm pressure to the wound"
    ),
    TranscriptCue(start_seconds=15.0, duration_seconds=5.0, text="wrap the bandage around the arm"),
)


class Transcripts:
    def load(self, _video_id):
        return CUES


class Frames:
    def extract(self, video_id, timestamps):
        return tuple(FrameSample(video_id, t, b"jpeg") for t in timestamps)


class SlowClips:
    """Writes a real file after a delay; can be told to fail for chosen videos."""

    def __init__(self, delay=0.3, fail=(), fail_preflight=()):
        self.delay = delay
        self.fail = set(fail)
        self.fail_preflight = set(fail_preflight)
        self.encode_threads = []

    def preflight(self, video_id, _start, _end):
        if video_id in self.fail_preflight:
            raise VideoUnavailableError("clip end exceeds video")

    def extract(self, video_id, start, end, output_path: Path):
        self.encode_threads.append(threading.current_thread().name)
        time.sleep(self.delay)
        if video_id in self.fail:
            raise VideoUnavailableError("encode failed")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"mp4")
        return ClipArtifact(output_path, end - start)


class Retriever:
    model_name = "fake-retriever"

    def retrieve(self, _question, *, limit):
        return (
            VideoCandidate("vidA", "A", 0.9, "https://example.org/A"),
            VideoCandidate("vidB", "B", 0.8, "https://example.org/B"),
        )[:limit]


class Localizer:
    model_name = "fake-localizer"

    def localize(self, request):
        score = 0.9 if request.video_id == "vidA" else 0.8
        return TemporalSegment(request.video_id, 10.0, 20.0, score, self.model_name)


class Model:
    model_name = "fake-model"

    def __init__(self, delay=0.3):
        self.delay = delay
        self.calls = []

    def generate(self, request):
        self.calls.append(threading.current_thread().name)
        time.sleep(self.delay)
        return StructuredAnswerDraft(
            claims=(AnswerClaimDraft("Apply firm pressure to the wound.", ("T001",)),)
        )


def build(tmp_path, mode, clips, model=None, max_candidates=1):
    extractor = EvidenceExtractor(
        transcript_repository=Transcripts(),
        frame_extractor=Frames(),
        clip_extractor=clips,
        store=EvidenceArtifactStore(tmp_path / mode),
        clip_mode=mode,
    )
    catalog = VideoCatalog(
        VideoDocument(v, v, 60.0, f"https://example.org/{v}") for v in ("vidA", "vidB")
    )
    evidence = EndToEndMedicalPipeline(
        video_retriever=Retriever(),
        video_catalog=catalog,
        temporal_localizer=Localizer(),
        evidence_extractor=extractor,
        top_k=2,
    )
    return GroundedMedicalQAPipeline(
        evidence_pipeline=evidence,
        answer_generator=EvidenceGroundedAnswerGenerator(model or Model()),
        max_evidence_candidates=max_candidates,
    )


def test_rejects_unknown_mode(tmp_path):
    with pytest.raises(ValueError, match="clip_mode"):
        build(tmp_path, "later", SlowClips())


def test_overlap_matches_inline_outputs(tmp_path):
    inline = build(tmp_path, "inline", SlowClips()).run("How to stop bleeding?")
    overlap = build(tmp_path, "overlap", SlowClips()).run("How to stop bleeding?")
    assert inline.answer.status == overlap.answer.status == "answered"
    assert inline.answer.response == overlap.answer.response
    assert inline.answer.video_id == overlap.answer.video_id == "vidA"
    assert inline.answer.clip_artifact_path == overlap.answer.clip_artifact_path
    # The returned bundle is complete: no PendingClip escapes the pipeline.
    assert not isinstance(overlap.evidence_result.evidence.clip, PendingClip)
    assert overlap.evidence_result.evidence.clip == inline.evidence_result.evidence.clip
    manifest = tmp_path / "overlap" / "bundles" / f"{overlap.answer.evidence_bundle_id}.json"
    assert manifest.is_file()


def test_overlap_runs_encode_concurrently_with_generation(tmp_path):
    clips = SlowClips(delay=0.4)
    started = time.perf_counter()
    build(tmp_path, "overlap", clips, Model(delay=0.4)).run("How to stop bleeding?")
    overlapped = time.perf_counter() - started
    started = time.perf_counter()
    build(tmp_path, "inline", SlowClips(delay=0.4), Model(delay=0.4)).run("How to stop bleeding?")
    sequential = time.perf_counter() - started
    assert clips.encode_threads[0].startswith("medix-clip")
    assert sequential - overlapped > 0.25


def test_preflight_failure_skips_candidate_before_generation(tmp_path):
    model = Model(delay=0)
    result = build(tmp_path, "overlap", SlowClips(fail_preflight={"vidA"}), model).run("q?")
    assert result.answer.video_id == "vidB"
    assert len(model.calls) == 1


def test_late_encode_failure_falls_back_like_inline(tmp_path):
    clips = SlowClips(delay=0.05, fail={"vidA"})
    inline = build(tmp_path, "inline", SlowClips(delay=0.05, fail={"vidA"})).run("q?")
    overlap = build(tmp_path, "overlap", clips).run("q?")
    assert inline.answer.video_id == overlap.answer.video_id == "vidB"
    assert overlap.answer.status == "answered"
    failed = [a for a in overlap.evidence_result.attempts if a.video_id == "vidA"]
    assert failed[0].failure_reason.startswith("EvidenceUnavailableError")


def test_all_encodes_fail_abstains(tmp_path):
    result = build(tmp_path, "overlap", SlowClips(delay=0, fail={"vidA", "vidB"})).run("q?")
    assert result.answer.status == "abstained"
    assert result.evidence_result.evidence is None


def test_describe_reports_effective_mode(tmp_path):
    description = build(tmp_path, "overlap", SlowClips()).describe()
    assert description["clip_mode"] == "overlap"
    assert description["top_k"] == 2


def test_background_encode_spans_reach_request_trace(tmp_path):
    from backend.performance import PerformanceTrace

    trace = PerformanceTrace(route="test")
    with trace.activate():
        build(tmp_path, "overlap", SlowClips(delay=0.2), Model(delay=0.2)).run("q?")
    spans = {s["name"]: s for s in trace.snapshot()["spans"]}
    assert {"evidence.clip", "evidence.clip_start", "evidence.clip_wait"} <= set(spans)
    clip, wait = spans["evidence.clip"], spans["evidence.clip_wait"]
    generation = spans["generation.grounding_validation"]
    # The encode overlaps generation, so the critical-path wait is short.
    assert clip["start_ms"] < generation["start_ms"] + generation["duration_ms"]
    assert wait["duration_ms"] < clip["duration_ms"]
