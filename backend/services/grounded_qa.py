"""Compose evidence acquisition with fail-closed grounded generation."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from backend.domain import (
    EndToEndPipelineResult,
    GroundedAnswer,
    GroundedMedicalPipelineResult,
)
from backend.generation import InvalidGroundedAnswerError
from backend.generation.grounded import GENERATION_ABSTENTION_MESSAGE
from backend.performance import count, timed
from backend.services.end_to_end import LOW_CONFIDENCE_REASON
from backend.services.pipeline import (
    RESTRICTED_SCOPE_MESSAGE,
    SafetyAssessment,
    SafetyTriageService,
)

if TYPE_CHECKING:
    from backend.generation import EvidenceGroundedAnswerGenerator
    from backend.services.end_to_end import EndToEndMedicalPipeline


def low_confidence_message(result: EndToEndPipelineResult) -> str:
    """Reply for a gated question: say so, and name the two closest videos without endorsing them."""
    ranked = sorted(
        (a for a in result.attempts if a.joint_score is not None and a.failure_reason is None),
        key=lambda a: (-a.joint_score, a.retrieval_rank),
    )
    titles = [f'"{a.title.strip()}"' for a in ranked[:2] if a.title and a.title.strip()]
    message = "I'm not confident that any video I have shows exactly this, so I won't point you to a clip."
    if titles:
        message += f" The closest matches were {' and '.join(titles)}; check that one fits your situation first."
    return message


def low_confidence_note(result: EndToEndPipelineResult) -> str:
    """Caution put before an answer whose video is below the confidence cutoff ("warn" mode)."""
    others = sorted(
        (
            a
            for a in result.attempts
            if a.joint_score is not None
            and a.failure_reason is None
            and a.video_id != result.selected_video_id
            and a.title
            and a.title.strip()
        ),
        key=lambda a: (-a.joint_score, a.retrieval_rank),
    )
    note = "I'm not fully sure this video matches your question, so check that it fits your situation before following it."
    if others:
        note += f' Another close match: "{others[0].title.strip()}".'
    return note + "\n\n"


class GroundedMedicalQAPipeline:
    """Run the research evidence pipeline, then answer only from its bundle."""

    def __init__(
        self,
        *,
        evidence_pipeline: EndToEndMedicalPipeline,
        answer_generator: EvidenceGroundedAnswerGenerator,
        safety_triage: SafetyTriageService | None = None,
        max_evidence_candidates: int = 1,
    ):
        if not 1 <= max_evidence_candidates <= 2:
            raise ValueError("max_evidence_candidates must be 1 or 2")
        self.max_evidence_candidates = max_evidence_candidates
        self.evidence_pipeline = evidence_pipeline
        self.answer_generator = answer_generator
        self.safety_triage = safety_triage or SafetyTriageService()

    @timed("qa.total")
    def run(
        self, question: str, *, retrieval_query: str | None = None
    ) -> GroundedMedicalPipelineResult:
        safety = self.safety_triage.assess(question)
        count(f"safety.{safety.disposition}")
        if safety.disposition != "supported":
            count("answer.abstained")
            return self._safety_abstention(question, safety)
        evidence_result = (
            self.evidence_pipeline.run(question, retrieval_query=retrieval_query)
            if retrieval_query is not None
            else self.evidence_pipeline.run(question)
        )
        if evidence_result.evidence is None:
            answer = self._abstain(
                question=evidence_result.question,
                reason=evidence_result.abstention_reason
                or "The evidence pipeline returned no complete bundle.",
            )
            if (evidence_result.abstention_reason or "").startswith(LOW_CONFIDENCE_REASON):
                answer = replace(answer, response=low_confidence_message(evidence_result))
        else:
            evidence_result, answer = self._generate_with_fallback(evidence_result)
            if answer.status == "answered" and evidence_result.low_confidence:
                answer = replace(
                    answer, response=low_confidence_note(evidence_result) + answer.response
                )
        count(f"answer.{answer.status}")
        return GroundedMedicalPipelineResult(
            evidence_result=evidence_result,
            answer=answer,
            safety_assessment=safety,
        )

    def _generate_with_fallback(
        self, evidence_result: EndToEndPipelineResult
    ) -> tuple[EndToEndPipelineResult, GroundedAnswer]:
        """Generate from the best bundle; try one more video if generation abstains.

        With overlapped clip extraction the clip is finalized after generation. A clip
        that then fails is treated like an inline clip failure: the candidate is
        dropped (its answer discarded) without counting toward the generation limit.
        """
        excluded: set[str] = set()
        generated = 0
        while True:
            evidence = evidence_result.evidence
            excluded.add(evidence.video_id)
            try:
                answer = self.answer_generator.generate(evidence)
            except (InvalidGroundedAnswerError, TypeError, ValueError) as exc:
                answer = self.answer_generator.abstain(
                    evidence,
                    f"Generation output failed grounding validation: {exc}",
                )
            finalized = self.evidence_pipeline.finalize_evidence(evidence_result)
            if finalized.evidence is None:
                count("evidence.clip_failed_after_generation")
                alternative = self.evidence_pipeline.alternative_evidence(
                    finalized, excluded=excluded
                )
                if alternative is None:
                    reason = "No retrieved candidate produced complete local evidence."
                    return (
                        replace(
                            finalized,
                            status="abstained",
                            selected_video_id=None,
                            predicted_start_seconds=None,
                            predicted_end_seconds=None,
                            joint_score=None,
                            abstention_reason=reason,
                        ),
                        self._abstain(question=finalized.question, reason=reason),
                    )
                evidence_result = alternative
                continue
            evidence_result = finalized
            generated += 1
            if answer.status == "answered" or generated >= self.max_evidence_candidates:
                return evidence_result, answer
            alternative = self.evidence_pipeline.alternative_evidence(
                evidence_result, excluded=excluded
            )
            if alternative is None:
                return evidence_result, answer
            evidence_result = alternative

    def describe(self) -> dict[str, object]:
        """Effective runtime settings, for evaluation protocols."""
        describe = getattr(self.evidence_pipeline, "describe", None)
        return {
            "answer_model": getattr(self.answer_generator.model, "model_name", None),
            "max_evidence_candidates": self.max_evidence_candidates,
            "minimum_lexical_support": getattr(
                self.answer_generator, "minimum_lexical_support", None
            ),
            **(describe() if describe else {}),
        }

    def _safety_abstention(
        self,
        question: str,
        safety: SafetyAssessment,
    ) -> GroundedMedicalPipelineResult:
        normalized_question = question.strip()
        if not normalized_question:
            raise ValueError("question must not be empty")
        reason = safety.reason or "The question is outside the supported procedure scope."
        response = safety.warning or RESTRICTED_SCOPE_MESSAGE
        evidence_result = EndToEndPipelineResult(
            question=normalized_question,
            status="abstained",
            selected_video_id=None,
            predicted_start_seconds=None,
            predicted_end_seconds=None,
            joint_score=None,
            evidence=None,
            attempts=(),
            abstention_reason=reason,
        )
        answer = GroundedAnswer(
            question=normalized_question,
            status="abstained",
            response=response,
            claims=(),
            citations=(),
            evidence_bundle_id=None,
            video_id=None,
            source_uri=None,
            clip_start_seconds=None,
            clip_end_seconds=None,
            clip_artifact_path=None,
            generation_model="safety-triage-v1",
            abstention_reason=reason,
        )
        return GroundedMedicalPipelineResult(
            evidence_result=evidence_result,
            answer=answer,
            safety_assessment=safety,
        )

    def _abstain(self, *, question: str, reason: str) -> GroundedAnswer:
        return GroundedAnswer(
            question=question,
            status="abstained",
            response=GENERATION_ABSTENTION_MESSAGE,
            claims=(),
            citations=(),
            evidence_bundle_id=None,
            video_id=None,
            source_uri=None,
            clip_start_seconds=None,
            clip_end_seconds=None,
            clip_artifact_path=None,
            generation_model=self.answer_generator.model.model_name,
            abstention_reason=reason,
        )
