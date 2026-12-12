"""Video-selection switches: defaults are the training-set winners; overrides are validated.

Run: uv run --no-sync --with pytest python -m pytest development/tests/test_selection_switches.py -q
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.container import selection_overrides
from backend.research_pipeline import ResearchPipelineFactory


def factory(**kwargs) -> ResearchPipelineFactory:
    settings = SimpleNamespace(localizer_strategy="multimodal_window", retrieval_weight=0.0)
    return ResearchPipelineFactory(
        settings=settings, paths=None, live_transcript_retrieval=True, **kwargs
    )


def test_server_defaults_are_weight_08_and_clip_off():
    assert selection_overrides({}) == (0.8, False)
    assert selection_overrides(
        {"MEDIX_SELECTION_RETRIEVAL_WEIGHT": " ", "MEDIX_CLIP_RERANK": ""}
    ) == (0.8, False)


def test_paper_run_settings_are_still_reachable():
    weight, clip = selection_overrides(
        {"MEDIX_SELECTION_RETRIEVAL_WEIGHT": "0.5", "MEDIX_CLIP_RERANK": "on"}
    )
    assert (weight, clip) == (0.5, True)
    # The factory without overrides keeps the old weight logic, so evaluation scripts are unaffected.
    assert factory()._selection_weight() == 0.5


@pytest.mark.parametrize(("raw", "expected"), [("0.8", 0.8), (" 1 ", 1.0), ("0", 0.0)])
def test_weight_override(raw, expected):
    weight, _ = selection_overrides({"MEDIX_SELECTION_RETRIEVAL_WEIGHT": raw})
    assert weight == expected
    assert factory(selection_retrieval_weight=weight)._selection_weight() == expected


@pytest.mark.parametrize("raw", ["1.5", "-0.1", "high"])
def test_bad_weight_is_rejected(raw):
    with pytest.raises(ValueError, match="MEDIX_SELECTION_RETRIEVAL_WEIGHT"):
        selection_overrides({"MEDIX_SELECTION_RETRIEVAL_WEIGHT": raw})
    with pytest.raises(ValueError):
        factory(selection_retrieval_weight=1.5)


@pytest.mark.parametrize(("raw", "on"), [("on", True), ("OFF", False), (" off ", False)])
def test_clip_rerank_switch(raw, on):
    assert selection_overrides({"MEDIX_CLIP_RERANK": raw})[1] is on


def test_bad_clip_value_is_rejected():
    with pytest.raises(ValueError, match="MEDIX_CLIP_RERANK"):
        selection_overrides({"MEDIX_CLIP_RERANK": "maybe"})


def test_clip_mode_does_not_toggle_clip_rerank():
    # MEDIX_CLIP_MODE schedules evidence-clip encoding; it must not switch the CLIP model.
    assert selection_overrides({"MEDIX_CLIP_MODE": "on"})[1] is False


def test_clip_off_uses_the_text_only_localizer():
    text_only = object()
    localizer = factory(visual_rerank=False)._localizer(
        transcripts=None, transcript_localizer=text_only, frames=None
    )
    assert localizer is text_only
