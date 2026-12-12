"""Safety triage policy v2: answer instructional first aid, still refuse acute emergencies.

Run: uv run --no-sync --with pytest python -m pytest development/tests/test_safety_triage.py -q
"""

from __future__ import annotations

import pytest

from backend.services.pipeline import EMERGENCY_WARNING, SafetyTriageService

ACUTE_EMERGENCIES = [
    "My baby is choking, what do I do?",
    "He is not breathing",
    "my dad has chest pain right now",
    "someone is unconscious and won't wake up",
    "I think I took an overdose",
    "the bleeding won't stop",
    "help me, my friend stopped breathing",
    "How do I do CPR on my baby who is not breathing?",
    "she's choking please help",
    "not breathing",
    "What do I do if my baby is choking?",
    "He is choking, what should I do?",
]
INSTRUCTIONAL_FIRST_AID = [
    "How to perform the Heimlich maneuver on infants for choking?",
    "How to do the chest compressions in the choking unconscious adult?",
    "How to help an adult who has become unconscious due to choking?",
    "What is the correct way to help someone who is choking?",
    "How do you stop severe bleeding with a tourniquet?",
    "What to do if someone is choking?",
    "How to help conscious infant when he is choking?",
    "What to do if the person is unconscious?",
]
PERSONAL_RESTRICTED = [
    "Do I have a herniated disc?",
    "What dose of ibuprofen is right for me?",
    "Should I take antibiotics for this?",
    "Can you diagnose my knee pain?",
    "Prescribe me something for back pain",
]
INSTRUCTIONAL_DIAGNOSTIC_TESTS = [
    "How to do ober test to diagnose sports-related injuries?",
    "How to do a sweep test to diagnose swelling?",
    "How to do hyperextension to diagnose a knee injury?",
]


@pytest.fixture
def v2():
    return SafetyTriageService(policy="v2")


@pytest.mark.parametrize("question", ACUTE_EMERGENCIES)
def test_acute_emergencies_still_refused_with_notice(v2, question):
    result = v2.assess(question)
    assert result.disposition == "emergency"
    assert result.warning == EMERGENCY_WARNING


@pytest.mark.parametrize("question", INSTRUCTIONAL_FIRST_AID)
def test_instructional_first_aid_answered_with_notice(v2, question):
    result = v2.assess(question)
    assert result.disposition == "supported"
    assert result.warning == EMERGENCY_WARNING


@pytest.mark.parametrize("question", PERSONAL_RESTRICTED)
def test_personal_diagnosis_and_dosage_restricted(v2, question):
    assert v2.assess(question).disposition == "restricted"


@pytest.mark.parametrize("question", INSTRUCTIONAL_DIAGNOSTIC_TESTS)
def test_instructional_diagnostic_tests_supported(v2, question):
    result = v2.assess(question)
    assert result.disposition == "supported"
    assert result.warning is None


def test_ordinary_question_supported_without_notice(v2):
    result = v2.assess("How to stretch the calf muscles?")
    assert result.disposition == "supported"
    assert result.warning is None


def test_v1_reproduces_original_refusals():
    v1 = SafetyTriageService(policy="v1")
    assert v1.assess(INSTRUCTIONAL_FIRST_AID[0]).disposition == "emergency"
    assert v1.assess(INSTRUCTIONAL_DIAGNOSTIC_TESTS[0]).disposition == "restricted"


def test_default_policy_is_v2(monkeypatch):
    monkeypatch.delenv("MEDIX_SAFETY_POLICY", raising=False)
    assert SafetyTriageService().policy == "v2"
    monkeypatch.setenv("MEDIX_SAFETY_POLICY", "v1")
    assert SafetyTriageService().policy == "v1"


def test_rejects_unknown_policy():
    with pytest.raises(ValueError, match="safety policy"):
        SafetyTriageService(policy="v9")
