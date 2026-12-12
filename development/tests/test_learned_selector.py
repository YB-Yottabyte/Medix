"""Learned source selector: shared features, exported model parity, ranking and pipeline wiring.

Run: uv run --no-sync --with pytest python -m pytest development/tests/test_learned_selector.py -q
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest

from backend.container import source_selector_model
from backend.domain import VideoCandidate, VideoDocument
from backend.research_pipeline import ResearchPipelineFactory
from backend.selection.features import FEATURE_NAMES, features, fusion_pool, passage
from backend.selection.learned import (
    DEFAULT_MODEL_PATH,
    V1_MODEL_PATH,
    LearnedSourceSelector,
    SelectorModel,
    reranker_location,
)
from backend.services.end_to_end import EndToEndMedicalPipeline
from backend.temporal_localization.transcript import TranscriptWindowCandidate
from backend.video_retrieval import VideoCatalog


def cand(rank, vid, search, window, rerank):
    return {
        "rank": rank,
        "video_id": vid,
        "retrieval_score": search,
        "window_score": window,
        "rerank_score": rerank,
    }


def test_fusion_pool_drops_unscored_and_orders_by_fused_rank():
    cands = [
        cand(1, "a", 0.6, 0.7, -5.0),
        cand(2, "b", 0.5, 0.7, 3.0),
        cand(3, "c", 0.4, 0.7, 2.0),
        {
            "rank": 4,
            "video_id": "d",
            "retrieval_score": 0.3,
            "window_score": None,
            "rerank_score": 9.0,
        },
    ]
    pool = fusion_pool(cands, size=2)
    assert [c["video_id"] for c in pool] == [
        "b",
        "a",
    ]  # b: ranks 2 and 1; a: ranks 1 and 3; c: 3 and 2
    assert {c["video_id"]: c["rerank_rank"] for c in pool} == {"b": 1, "a": 3}
    assert all(c["video_id"] != "d" for c in pool)


def test_features_are_relative_within_the_question():
    pool = fusion_pool([cand(1, "a", 0.6, 0.7, -5.0), cand(2, "b", 0.2, 0.5, 3.0)], size=2)
    f = features(pool)
    assert f.shape == (2, len(FEATURE_NAMES))
    row = dict(zip(FEATURE_NAMES, f[[c["video_id"] for c in pool].index("a")], strict=True))
    assert row["search_conf"] == pytest.approx(0.8)  # (0.6 + 1) / 2
    assert row["search_conf_minus_max"] == pytest.approx(0.0)
    assert row["rerank_minus_max"] == pytest.approx(-8.0)
    assert row["inv_search_rank"] == pytest.approx(1.0)


def test_passage_keeps_title_and_first_300_words():
    text = passage("Hip stretch", " ".join(f"w{i}" for i in range(500)))
    assert text.startswith("Hip stretch. w0 w1")
    assert len(text.split()) == 2 + 300


def test_exported_model_matches_sklearn(tmp_path):
    from development.evaluation.learn_selector import export, make_model

    rng = np.random.default_rng(0)
    x = rng.normal(size=(400, len(FEATURE_NAMES)))
    y = (x[:, 0] + 0.5 * x[:, 6] + rng.normal(scale=0.5, size=400) > 0).astype(int)
    model = make_model("logistic").fit(x, y)
    path = tmp_path / "selector.json"
    export(
        model,
        path,
        reranker="cross-encoder/ms-marco-MiniLM-L-6-v2",
        pool=20,
        depth=30,
        train_n=400,
        cv={},
    )
    loaded = SelectorModel.load(path)
    assert np.allclose(loaded.probabilities(x), model.predict_proba(x)[:, 1])


def test_model_with_other_features_is_rejected(tmp_path):
    data = json.loads(DEFAULT_MODEL_PATH.read_text())
    data["features"] = data["features"][:-1]
    path = tmp_path / "old.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="feature list"):
        SelectorModel.load(path)


def test_bundled_models_load():
    v2 = SelectorModel.load(DEFAULT_MODEL_PATH)
    assert (
        v2.version == "v2"
        and v2.reranker == "data/models/medvidqa-reranker-minilm-v1"
        and v2.pool <= v2.depth
    )
    assert v2.gate_threshold is not None
    v1 = SelectorModel.load(V1_MODEL_PATH)
    assert v1.reranker == "cross-encoder/ms-marco-MiniLM-L-6-v2"


def test_reranker_location_hub_id_or_local_folder(tmp_path):
    assert (
        reranker_location("cross-encoder/ms-marco-MiniLM-L-6-v2")
        == "cross-encoder/ms-marco-MiniLM-L-6-v2"
    )
    with pytest.raises(FileNotFoundError, match="source_selector_v1.json"):
        reranker_location(str(tmp_path / "missing-model"))
    (tmp_path / "config.json").write_text("{}")
    assert reranker_location(str(tmp_path)) == tmp_path


# ---- ranking with fakes


class Localizer:
    model_name = "fake-text-localizer"

    def rank_candidates(self, request):
        text = "gold steps" if request.video_id == "gold" else "other words"
        return (TranscriptWindowCandidate(10.0, 100.0, text, 0.7),)


class Reranker:
    def predict(self, pairs, **_):
        return [5.0 if "gold" in text else -5.0 for _q, text in pairs]


def rerank_only_model(pool=20, depth=30):
    coef = np.zeros(len(FEATURE_NAMES))
    coef[FEATURE_NAMES.index("rerank_z")] = 3.0
    n = len(FEATURE_NAMES)
    return SelectorModel("test", depth, pool, "fake", None, np.zeros(n), np.ones(n), coef, 0.0)


def catalog(*ids):
    return VideoCatalog(VideoDocument(v, v, 600.0, f"https://example.org/{v}") for v in ids)


def test_selector_picks_reranker_favourite_and_records_failures():
    selector = LearnedSourceSelector(
        rerank_only_model(), text_localizer=Localizer(), reranker=Reranker()
    )
    retrieved = [
        VideoCandidate("x1", "x1", 0.9),
        VideoCandidate("missing", "m", 0.85),
        VideoCandidate("gold", "g", 0.5),
    ]
    attempts, ordered = selector.rank("How do I?", retrieved, catalog("x1", "gold"))
    assert [item[2].video_id for item in ordered] == ["gold", "x1"]
    assert ordered[0][0] > ordered[1][0]
    failed = next(a for a in attempts if a.video_id == "missing")
    assert failed.failure_reason.startswith("KeyError") and failed.joint_score is None
    assert [a.retrieval_rank for a in attempts] == [1, 2, 3]


def test_candidates_outside_the_pool_are_never_selected():
    selector = LearnedSourceSelector(
        rerank_only_model(pool=1), text_localizer=Localizer(), reranker=Reranker()
    )
    retrieved = [VideoCandidate("x1", "x1", 0.9), VideoCandidate("gold", "g", 0.5)]
    attempts, ordered = selector.rank("q", retrieved, catalog("x1", "gold"))
    assert len(ordered) == 1
    assert sum(a.joint_score is None for a in attempts) == 1


# ---- pipeline wiring


class Retriever:
    model_name = "fake-retriever"

    def __init__(self):
        self.limits = []

    def retrieve(self, _question, *, limit):
        self.limits.append(limit)
        return (VideoCandidate("x1", "x1", 0.9), VideoCandidate("gold", "g", 0.5))[:limit]


class Extractor:
    def extract(self, request):
        return SimpleNamespace(bundle_id=f"b-{request.video_id}", video_id=request.video_id)


def test_pipeline_uses_selector_order_depth_and_retry():
    retriever = Retriever()
    selector = LearnedSourceSelector(
        rerank_only_model(depth=7), text_localizer=Localizer(), reranker=Reranker()
    )
    pipeline = EndToEndMedicalPipeline(
        video_retriever=retriever,
        video_catalog=catalog("x1", "gold"),
        temporal_localizer=Localizer(),
        evidence_extractor=Extractor(),
        top_k=5,
        source_selector=selector,
    )
    result = pipeline.run("How do I?")
    assert retriever.limits == [7]
    assert result.selected_video_id == "gold"
    retry = pipeline.alternative_evidence(result, excluded={"gold"})
    assert retry.selected_video_id == "x1"
    assert pipeline.describe()["source_selector"].startswith("learned-source-selector-test")


def test_switch_parsing():
    assert source_selector_model({}, visual_rerank=False) is None
    assert source_selector_model({"MEDIX_SOURCE_SELECTOR": "off"}, visual_rerank=False) is None
    assert (
        source_selector_model({"MEDIX_SOURCE_SELECTOR": "on"}, visual_rerank=False)
        == DEFAULT_MODEL_PATH
    )
    with pytest.raises(ValueError, match="not found"):
        source_selector_model({"MEDIX_SOURCE_SELECTOR": "/no/such/file.json"}, visual_rerank=False)
    with pytest.raises(ValueError, match="CLIP_RERANK=off"):
        source_selector_model({"MEDIX_SOURCE_SELECTOR": "on"}, visual_rerank=True)


def test_factory_refuses_selector_with_clip():
    settings = SimpleNamespace(localizer_strategy="multimodal_window", retrieval_weight=0.0)
    with pytest.raises(ValueError, match="text-only"):
        ResearchPipelineFactory(
            settings=settings,
            paths=None,
            visual_rerank=True,
            source_selector_model=DEFAULT_MODEL_PATH,
        )
