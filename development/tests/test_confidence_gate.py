"""Confidence gate: stored cutoff, switch, low-confidence abstention and the "not sure" reply.

Run: uv run --no-sync --with pytest python -m pytest development/tests/test_confidence_gate.py -q
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from backend.container import confidence_gate, confidence_gate_mode
from backend.domain import EvidenceCitation, GroundedAnswer, GroundedClaim, VideoCandidate
from backend.research_pipeline import ResearchPipelineFactory
from backend.selection.learned import DEFAULT_MODEL_PATH, LearnedSourceSelector, SelectorModel
from backend.services.end_to_end import LOW_CONFIDENCE_REASON, EndToEndMedicalPipeline
from backend.services.grounded_qa import GroundedMedicalQAPipeline
from development.evaluation.choose_confidence_gate import choose
from development.tests.test_learned_selector import Localizer, Reranker, catalog, rerank_only_model


class Retriever:
    model_name = "fake-retriever"

    def retrieve(self, _question, *, limit):
        return (
            VideoCandidate("x1", "Knee stretch", 0.9),
            VideoCandidate("gold", "Hip stretch", 0.5),
        )[:limit]


class Extractor:
    def __init__(self):
        self.calls = 0

    def extract(self, request):
        self.calls += 1
        return SimpleNamespace(bundle_id=f"b-{request.video_id}", video_id=request.video_id)


def pipeline(threshold, action="abstain"):
    extractor = Extractor()
    selector = LearnedSourceSelector(
        rerank_only_model(), text_localizer=Localizer(), reranker=Reranker()
    )
    return EndToEndMedicalPipeline(
        video_retriever=Retriever(),
        video_catalog=catalog("x1", "gold"),
        temporal_localizer=Localizer(),
        evidence_extractor=extractor,
        source_selector=selector,
        confidence_threshold=threshold,
        confidence_action=action,
    ), extractor


def test_bundled_model_stores_the_cutoff():
    assert 0.9 < SelectorModel.load(DEFAULT_MODEL_PATH).gate_threshold < 1


def test_switch_parsing():
    assert confidence_gate({}, DEFAULT_MODEL_PATH) is None
    assert confidence_gate({"MEDIX_CONFIDENCE_GATE": "off"}, None) is None
    assert (
        confidence_gate({"MEDIX_CONFIDENCE_GATE": "on"}, DEFAULT_MODEL_PATH)
        == SelectorModel.load(DEFAULT_MODEL_PATH).gate_threshold
    )
    assert confidence_gate({"MEDIX_CONFIDENCE_GATE": "0.95"}, DEFAULT_MODEL_PATH) == 0.95
    with pytest.raises(ValueError, match="MEDIX_SOURCE_SELECTOR"):
        confidence_gate({"MEDIX_CONFIDENCE_GATE": "on"}, None)
    for bad in ("1.5", "0", "maybe"):
        with pytest.raises(ValueError, match="between 0 and 1"):
            confidence_gate({"MEDIX_CONFIDENCE_GATE": bad}, DEFAULT_MODEL_PATH)


def test_low_confidence_pick_abstains_without_extracting():
    p, extractor = pipeline(0.99)  # the fake selector's best probability is sigmoid(3) = 0.95
    result = p.run("How do I stretch my hip?")
    assert result.status == "abstained" and result.evidence is None
    assert result.abstention_reason.startswith(LOW_CONFIDENCE_REASON)
    assert result.joint_score == pytest.approx(1 / (1 + np.exp(-3)), abs=1e-3)
    assert extractor.calls == 0
    assert p.describe()["confidence_threshold"] == 0.99


def test_confident_pick_still_answers():
    p, extractor = pipeline(0.9)
    result = p.run("How do I stretch my hip?")
    assert (
        result.status == "answered" and result.selected_video_id == "gold" and extractor.calls == 1
    )


def test_gate_needs_the_selector():
    with pytest.raises(ValueError, match="selector"):
        EndToEndMedicalPipeline(
            video_retriever=Retriever(),
            video_catalog=catalog("x1"),
            temporal_localizer=Localizer(),
            evidence_extractor=Extractor(),
            confidence_threshold=0.9,
        )
    settings = SimpleNamespace(localizer_strategy="transcript_window", retrieval_weight=0.0)
    with pytest.raises(ValueError, match="selector"):
        ResearchPipelineFactory(
            settings=settings, paths=None, visual_rerank=False, confidence_threshold=0.9
        )


class Generator:
    model = SimpleNamespace(model_name="fake-generator")

    def generate(self, evidence):
        return GroundedAnswer(
            question="How do I stretch my hip?",
            status="answered",
            response="Lie on your back and pull one knee in.",
            claims=(GroundedClaim("Pull one knee in.", ("c1",)),),
            citations=(EvidenceCitation("c1", 31.0, 33.0, "pull one knee in"),),
            evidence_bundle_id=evidence.bundle_id,
            video_id=evidence.video_id,
            source_uri=f"https://example.org/{evidence.video_id}",
            clip_start_seconds=30.0,
            clip_end_seconds=90.0,
            clip_artifact_path="clip.mp4",
            generation_model="fake-generator",
            abstention_reason=None,
        )


def qa_for(p):
    return GroundedMedicalQAPipeline(
        evidence_pipeline=p,
        answer_generator=Generator(),
        safety_triage=SimpleNamespace(assess=lambda _q: SimpleNamespace(disposition="supported")),
    )


def test_reply_names_the_two_closest_videos():
    p, _ = pipeline(0.99)
    answer = qa_for(p).run("How do I stretch my hip?").answer
    assert answer.status == "abstained" and answer.video_id is None
    assert "not confident" in answer.response
    assert answer.response.index('"Hip stretch"') < answer.response.index(
        '"Knee stretch"'
    )  # best first


def test_choose_picks_lowest_cutoff_reaching_target():
    prob = np.linspace(1, 0, 200)
    right = np.array([True] * 90 + [False] * 10 + [True, False] * 50)
    t = choose(prob, right, target=0.9, min_answered=50)
    assert np.mean(right[prob >= t]) >= 0.9
    assert t == pytest.approx(
        prob[100]
    )  # 91 of the first 101 right; one more wrong drops below 90%


# ---- warn mode: answer every question, flagged


def test_warn_mode_answers_and_flags_low_confidence():
    p, extractor = pipeline(0.99, action="warn")
    result = p.run("How do I stretch my hip?")
    assert (
        result.status == "answered" and result.selected_video_id == "gold" and extractor.calls == 1
    )
    assert result.low_confidence is True
    assert pipeline(0.9, action="warn")[0].run("How do I stretch my hip?").low_confidence is False


def test_warn_mode_reply_starts_with_a_caution_naming_another_match():
    p, _ = pipeline(0.99, action="warn")
    result = qa_for(p).run("How do I stretch my hip?")
    assert result.evidence_result.low_confidence
    assert result.answer.response.startswith("I'm not fully sure this video matches")
    assert '"Knee stretch"' in result.answer.response
    assert result.answer.response.endswith("Lie on your back and pull one knee in.")


def test_gate_mode_switch():
    assert confidence_gate_mode({}) == "warn"
    assert confidence_gate_mode({"MEDIX_CONFIDENCE_GATE_MODE": "Abstain"}) == "abstain"
    with pytest.raises(ValueError, match="warn or abstain"):
        confidence_gate_mode({"MEDIX_CONFIDENCE_GATE_MODE": "hide"})
    with pytest.raises(ValueError, match="abstain or warn"):
        pipeline(0.9, action="hide")
