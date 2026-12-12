"""Evidence, retrieval-gating, and conservative scope policies."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any, Literal

from backend.performance import timed

ABSTENTION_MESSAGE = (
    "I could not find sufficiently relevant evidence in the approved procedure corpus "
    "to answer this safely. Please consult a qualified healthcare professional."
)
RESTRICTED_SCOPE_MESSAGE = (
    "Medix cannot diagnose conditions, prescribe treatment, or select medication dosages. "
    "Please ask a qualified healthcare professional."
)
EMERGENCY_WARNING = (
    "This may be an emergency. Contact your local emergency services now and follow "
    "instructions from a qualified dispatcher or healthcare professional."
)

SafetyDisposition = Literal["supported", "emergency", "restricted"]


@dataclass(frozen=True)
class SafetyAssessment:
    """Result of conservative pre-retrieval scope triage."""

    disposition: SafetyDisposition
    reason: str | None = None
    warning: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        return asdict(self)


@dataclass(frozen=True)
class RetrievalAssessment:
    """Decision and provenance produced by the retrieval gate."""

    answerable: bool
    confidence: float
    threshold: float
    reason: str | None
    evidence: tuple[dict[str, Any], ...]


SAFETY_POLICIES = ("v1", "v2")


class SafetyTriageService:
    """Conservative, deterministic triage that is testable without an LLM.

    Policy ``v1`` (used for the 3,010-question evaluation) refuses any question that mentions
    emergency or diagnosis words. Policy ``v2`` (default) separates *instructional* questions
    ("How do I perform the Heimlich maneuver?") from *acute* ones ("My baby is choking"):
    instructional first-aid questions are answered with the emergency notice attached, acute
    emergencies are still refused with the notice, and only personal diagnosis requests are
    restricted. Set ``MEDIX_SAFETY_POLICY=v1`` to reproduce the original behaviour.
    """

    _instructional = re.compile(
        r"^\s*(?:how\b|what(?:'s| is| are) the (?:best |correct |proper |right )?(?:way|steps)\b"
        r"|what (?:to do|should (?:i|you|we|one) do|do (?:i|you|we) do)\b"
        r"|steps? (?:to|for)\b|show me how\b|teach me\b|explain how\b|demonstrate\b)"
    )
    # Strong signals mean an emergency is happening to the asker now, wherever they appear.
    _acute_markers = tuple(
        re.compile(pattern)
        for pattern in (
            r"\bright now\b",
            r"\b(?:please )?help me\b",
            r"\bhelp!",
            r"\b(?:call|calling) 911\b",
            r"\bambulance\b",
            r"\b(?:i am|i'm|im|we are|we're)\b",
            r"\bmy (?:son|daughter|baby|child|kid|toddler|infant|mom|mother|dad|father|husband|"
            r"wife|friend|partner|brother|sister|grandma|grandpa|grandmother|grandfather)\b",
        )
    )
    # Weak signals ("he is choking") count only outside a hypothetical if/when clause.
    _weak_acute_markers = tuple(
        re.compile(pattern)
        for pattern in (
            r"\b(?:he|she|they|someone|somebody) (?:is|are|has|have|isn'?t|is not|won'?t|can'?t)\b",
            r"\b(?:he's|she's|they're)\b",
        )
    )
    _hypothetical = re.compile(r"\b(?:if|when|whenever|in case|during)\b.*$")

    _personal_restricted_patterns = tuple(
        re.compile(pattern)
        for pattern in (
            r"\bdiagnose (?:me|my|myself|him|her|them)\b",
            r"\b(?:do|does|could|might|can) (?:i|my \w+) have\b",
            r"\bwhat(?:'s| is) wrong with (?:me|my)\b",
            r"\bprescrib(?:e|ing|ed)\b",
            r"\bwhat (?:medicine|medication|drug) should i take\b",
            r"\bshould i take\b",
            r"\b(?:what|which|how much) dos(?:e|age)\b",
            r"\bchange my dos(?:e|age)\b",
        )
    )

    def __init__(self, policy: str | None = None):
        import os

        self.policy = policy or os.environ.get("MEDIX_SAFETY_POLICY", "v2")
        if self.policy not in SAFETY_POLICIES:
            raise ValueError(f"safety policy must be one of {', '.join(SAFETY_POLICIES)}")

    _emergency_patterns = tuple(
        re.compile(pattern)
        for pattern in (
            r"\bnot breathing\b",
            r"\bstopped breathing\b",
            r"\bwon'?t wake(?: up)?\b",
            r"\bunconscious\b",
            r"\bsevere bleeding\b",
            r"\bbleeding (?:will not|won'?t) stop\b",
            r"\bchest pain\b",
            r"\boverdose\b",
            r"\bchoking\b",
        )
    )
    _restricted_patterns = tuple(
        re.compile(pattern)
        for pattern in (
            r"\bdiagnos(?:e|is|ing)\b",
            r"\bprescrib(?:e|ing|ed)\b",
            r"\bwhat (?:medicine|medication|drug) should i take\b",
            r"\bshould i take\b",
            r"\b(?:what|which|how much) dos(?:e|age)\b",
            r"\bchange my dos(?:e|age)\b",
        )
    )

    @timed("safety.triage")
    def assess(self, query: str) -> SafetyAssessment:
        normalized = " ".join(query.lower().split())
        if self.policy == "v2":
            return self._assess_v2(normalized)
        if any(pattern.search(normalized) for pattern in self._emergency_patterns):
            return SafetyAssessment(
                disposition="emergency",
                reason="Potential emergency language detected.",
                warning=EMERGENCY_WARNING,
            )
        if any(pattern.search(normalized) for pattern in self._restricted_patterns):
            return SafetyAssessment(
                disposition="restricted",
                reason="The question requests diagnosis, prescribing, or dosage selection.",
            )
        return SafetyAssessment(disposition="supported")

    def _assess_v2(self, normalized: str) -> SafetyAssessment:
        emergency_terms = any(pattern.search(normalized) for pattern in self._emergency_patterns)
        instructional = bool(self._instructional.search(normalized))
        outside_hypothetical = (
            self._hypothetical.sub("", normalized) if instructional else normalized
        )
        acute = any(pattern.search(normalized) for pattern in self._acute_markers) or any(
            pattern.search(outside_hypothetical) for pattern in self._weak_acute_markers
        )
        if emergency_terms and (acute or not instructional):
            return SafetyAssessment(
                disposition="emergency",
                reason="Potential emergency happening now.",
                warning=EMERGENCY_WARNING,
            )
        if any(pattern.search(normalized) for pattern in self._personal_restricted_patterns):
            return SafetyAssessment(
                disposition="restricted",
                reason="The question requests a personal diagnosis, prescription or dosage.",
            )
        if emergency_terms:
            # Instructional first-aid question: answer from evidence, with the notice attached.
            return SafetyAssessment(
                disposition="supported",
                reason="Instructional first-aid question; emergency notice attached.",
                warning=EMERGENCY_WARNING,
            )
        return SafetyAssessment(disposition="supported")


class RetrievalGate:
    """Require validation-tunable evidence confidence before generation."""

    def __init__(self, threshold: float):
        self.threshold = threshold

    def assess(self, procedures: list[dict[str, Any]]) -> RetrievalAssessment:
        confidence = float(procedures[0].get("similarity_score", 0.0)) if procedures else 0.0
        answerable = bool(procedures) and confidence >= self.threshold
        reason = None
        if not procedures:
            reason = "No procedure passed the retrieval filter."
        elif not answerable:
            reason = (
                f"Top retrieval confidence {confidence:.3f} was below the "
                f"answer threshold {self.threshold:.3f}."
            )
        return RetrievalAssessment(
            answerable=answerable,
            confidence=confidence,
            threshold=self.threshold,
            reason=reason,
            evidence=tuple(
                self._evidence(procedure, rank) for rank, procedure in enumerate(procedures, 1)
            ),
        )

    @staticmethod
    def _evidence(procedure: dict[str, Any], rank: int) -> dict[str, Any]:
        video_id = procedure.get("video_id")
        return {
            "rank": rank,
            "procedure": procedure.get("question"),
            "sample_id": procedure.get("sample_id"),
            "video_id": video_id,
            "video_url": procedure.get("youtube_url")
            or (f"https://www.youtube.com/watch?v={video_id}" if video_id else None),
            "start_time": procedure.get("answer_start"),
            "end_time": procedure.get("answer_end"),
            "retrieval_score": procedure.get("similarity_score"),
        }
