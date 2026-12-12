"""Compare text-embedding models for Medix search and moment finding, against today's MiniLM.

For each model this rebuilds the live search index (every 3-line transcript chunk plus every title)
and the transcript-window moment finder with that model, exactly as the server builds them, then runs
the questions through. Questions get the model's query prompt, transcripts its document prompt.
It reports, per model:

* search: right video ranked #1, right video in the top 5
* selection with CLIP off: right video finally picked at retrieval weight 0.5 and 0.8
* time to build the index and per question

and a paired verdict (better / no clear difference / worse) against the first model (the baseline).
No language model, CLIP or API key is needed. A GPU makes index building much faster.

    # once, with internet, to cache the models
    uv run python -m development.evaluation.measure_embeddings --download-only
    uv run python -m development.evaluation.measure_embeddings --split val --output data/performance/embeddings-v1
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import statistics
import sys
import traceback
from pathlib import Path
from time import perf_counter

import numpy as np

DEFAULT_MODELS = (
    "sentence-transformers/all-MiniLM-L6-v2",  # baseline: what Medix uses today
    "Qwen/Qwen3-Embedding-0.6B",
    "google/embeddinggemma-2",
)
QUERY_PROMPTS = ("query", "SearchQuery", "search_query")
DOCUMENT_PROMPTS = ("document", "Document", "search_document", "passage")
SPLITS = {"train": "train", "val": "validation", "test": "test"}
WEIGHTS = (0.5, 0.8)


def short(model: str) -> str:
    return model.split("/")[-1]


class PromptedEncoder:
    """SentenceTransformer wrapper that adds the model's query prompt to registered questions only."""

    def __init__(self, model_id: str, device: str | None, max_seq_length: int = 512):
        import torch
        from sentence_transformers import SentenceTransformer

        self.model_id = model_id
        # float32: EmbeddingGemma 2 returns NaN/degraded vectors in float16 (model card).
        self.model = SentenceTransformer(
            model_id, device=device, model_kwargs={"torch_dtype": torch.float32}
        )
        self.model.max_seq_length = min(self.model.max_seq_length or max_seq_length, max_seq_length)
        prompts = getattr(self.model, "prompts", None) or {}
        self.query_prompt = next((p for p in QUERY_PROMPTS if prompts.get(p)), None)
        self.document_prompt = next((p for p in DOCUMENT_PROMPTS if prompts.get(p)), None)
        self.max_seq_length = self.model.max_seq_length
        self._queries: set[str] = set()
        print(
            f"[{short(model_id)}] device={self.model.device} query_prompt={self.query_prompt!r} "
            f"document_prompt={self.document_prompt!r} max_seq_length={self.max_seq_length}",
            file=sys.stderr,
        )

    def register_queries(self, *texts: str) -> None:
        self._queries = {t for t in texts if t}

    def encode(self, sentences, **kwargs):
        sentences = list(sentences)
        is_query = len(sentences) == 1 and sentences[0] in self._queries
        options = {
            k: kwargs[k]
            for k in ("batch_size", "convert_to_numpy", "normalize_embeddings")
            if k in kwargs
        }
        options["show_progress_bar"] = len(sentences) > 5000
        prompt = self.query_prompt if is_query else self.document_prompt
        if prompt:
            options["prompt_name"] = prompt
        return self.model.encode(sentences, **options)


def build(model_id: str, device: str | None):
    import inspect

    from backend.config import AppSettings, ProjectPaths
    from backend.research_pipeline import ResearchPipelineFactory

    encoder = PromptedEncoder(model_id, device)
    paths = ProjectPaths.discover()
    settings = AppSettings.load(paths.config)
    options = {
        "settings": settings.research,
        "paths": paths,
        "app_settings": settings,
        "text_encoder": encoder,
        "feature_cache_dir": None,  # the shared cache is keyed to MiniLM; never mix models
        "live_transcript_retrieval": True,
        "visual_candidate_limit": 2,
    }
    # Older checkouts (e.g. on Sol) predate the CLIP switch: they build the CLIP localizer, and we use
    # only its transcript part below, so results are identical either way.
    if "visual_rerank" in inspect.signature(ResearchPipelineFactory.__init__).parameters:
        options["visual_rerank"] = False
    started = perf_counter()
    components = ResearchPipelineFactory(**options).build_components()
    index_seconds = perf_counter() - started
    text_localizer = getattr(components.localizer, "transcript_localizer", components.localizer)
    return encoder, components, text_localizer, index_seconds


def measure_question(sample, encoder, components, text_localizer) -> dict:
    from backend.domain import LocalizationRequest
    from backend.transcripts import TranscriptUnavailableError
    from backend.video_processing import VideoUnavailableError

    question = sample.question.strip()
    encoder.register_queries(question, f"{getattr(text_localizer, 'query_prefix', '')}{question}")
    t0 = perf_counter()
    retrieved = components.retriever.retrieve(question, limit=5)
    retrieval_ms = (perf_counter() - t0) * 1000
    candidates = []
    t0 = perf_counter()
    for rank, cand in enumerate(retrieved, 1):
        row = {
            "rank": rank,
            "video_id": cand.video_id,
            "title": cand.title,
            "retrieval_confidence": float(np.clip((cand.retrieval_score + 1.0) / 2.0, 0.0, 1.0)),
        }
        try:
            doc = components.catalog.get(cand.video_id)
            best = text_localizer.rank_candidates(
                LocalizationRequest(
                    question=question, video_id=cand.video_id, duration_seconds=doc.duration_seconds
                )
            )[0]
            row.update(
                text_score=float(best.transcript_score),
                start=float(best.start_seconds),
                end=float(best.end_seconds),
            )
        except (KeyError, TranscriptUnavailableError, VideoUnavailableError) as exc:
            row["failure"] = type(exc).__name__
        candidates.append(row)
    return {
        "sample_id": sample.sample_id,
        "question": question,
        "gold_video_id": sample.video_id,
        "candidates": candidates,
        "timing_ms": {"retrieval": retrieval_ms, "moment": (perf_counter() - t0) * 1000},
    }


def selected(record: dict, weight: float) -> str | None:
    usable = [c for c in record["candidates"] if "failure" not in c]
    if not usable:
        return None
    best = max(
        usable,
        key=lambda c: (
            weight * c["retrieval_confidence"] + (1 - weight) * c["text_score"],
            -c["rank"],
        ),
    )
    return best["video_id"]


def outcomes(records: list[dict]) -> dict[str, list[bool]]:
    out = {"search_at_1": [], "search_in_top5": []}
    for w in WEIGHTS:
        out[f"picked_w{w}"] = []
    for r in records:
        ids = [c["video_id"] for c in sorted(r["candidates"], key=lambda c: c["rank"])]
        out["search_at_1"].append(bool(ids) and ids[0] == r["gold_video_id"])
        out["search_in_top5"].append(r["gold_video_id"] in ids)
        for w in WEIGHTS:
            out[f"picked_w{w}"].append(selected(r, w) == r["gold_video_id"])
    return out


def summarize(runs: dict[str, list[dict]], index_seconds: dict[str, float]) -> dict:
    from development.evaluation.paired_stats import compare

    names = list(runs)
    baseline = names[0]
    common = set.intersection(*({r["sample_id"] for r in recs} for recs in runs.values()))
    aligned = {
        m: sorted((r for r in recs if r["sample_id"] in common), key=lambda r: r["sample_id"])
        for m, recs in runs.items()
    }
    videos = [r["gold_video_id"] for r in aligned[baseline]]
    base = outcomes(aligned[baseline])
    summary = {"questions": len(common), "baseline": baseline, "models": {}}
    for m in names:
        o = outcomes(aligned[m])
        timing = [r["timing_ms"] for r in aligned[m]]
        summary["models"][m] = {
            "metrics": {k: sum(v) / len(v) for k, v in o.items()},
            "index_build_seconds": index_seconds.get(m),
            "median_ms_per_question": {
                k: statistics.median(t[k] for t in timing) for k in ("retrieval", "moment")
            },
            "vs_baseline": {k: compare(base[k], o[k], videos).as_dict() for k in o}
            if m != baseline
            else None,
        }
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--split", choices=sorted(SPLITS), default="val")
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--models",
        default=",".join(DEFAULT_MODELS),
        help="comma-separated; the first is the baseline",
    )
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--device", default=None, help="cuda, mps or cpu (default: best available)")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--download-only", action="store_true")
    parser.add_argument("--dataset", type=Path, default=Path("MedVidQA"))
    parser.add_argument("--allow-test", action="store_true")
    args = parser.parse_args(argv)
    models = [m.strip() for m in args.models.split(",") if m.strip()]

    if args.download_only:
        from huggingface_hub import snapshot_download

        for m in models:
            print(f"caching {m} -> {snapshot_download(m)}", file=sys.stderr)
        return 0
    if args.output is None:
        parser.error("--output is required")
    if args.split == "test" and not args.allow_test:
        parser.error("refusing to use test without --allow-test; tune on train/val")

    from development.evaluation.medvidqa_dataset import OfficialMedVidQADataset

    dataset = OfficialMedVidQADataset.load(args.dataset)
    samples = list(getattr(dataset, SPLITS[args.split]))[: args.limit]
    args.output.mkdir(parents=True, exist_ok=True)
    index_file = args.output / f"{args.split}.index_seconds.json"
    index_seconds = json.loads(index_file.read_text()) if index_file.exists() else {}
    runs: dict[str, list[dict]] = {}
    for model_id in models:
        out = args.output / f"{args.split}.{short(model_id)}.jsonl"
        done = set()
        if out.exists():
            if not args.resume:
                parser.error(f"{out} exists; pass --resume or choose another --output")
            done = {json.loads(line)["sample_id"] for line in out.open(encoding="utf-8")}
        todo = [s for s in samples if s.sample_id not in done]
        if todo:
            try:
                encoder, components, text_localizer, seconds = build(model_id, args.device)
            except Exception:  # one model failing to load must not stop the others
                print(
                    f"SKIPPED {model_id}: could not load\n{traceback.format_exc()}", file=sys.stderr
                )
                continue
            index_seconds[model_id] = seconds
            index_file.write_text(json.dumps(index_seconds, indent=2))
            print(f"[{short(model_id)}] index built in {seconds:.0f} s", file=sys.stderr)
            with out.open("a", encoding="utf-8") as handle:
                for i, sample in enumerate(todo, 1):
                    record = measure_question(sample, encoder, components, text_localizer)
                    handle.write(json.dumps(record) + "\n")
                    handle.flush()
                    if i % 25 == 0 or i == len(todo):
                        print(f"[{short(model_id)}] {i}/{len(todo)} questions", file=sys.stderr)
            del encoder, components, text_localizer
            gc.collect()
        runs[model_id] = [json.loads(line) for line in out.open(encoding="utf-8")]

    if len(runs) < 1:
        print("no model produced results", file=sys.stderr)
        return 1
    summary = summarize(runs, index_seconds)
    (args.output / f"{args.split}.embeddings.summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    from development.evaluation.paired_stats import PairedResult

    print(f"\n{summary['questions']} questions; baseline = {short(summary['baseline'])}")
    print(
        f"{'model':28s} {'search #1':>10s} {'in top 5':>9s} {'picked@0.5':>11s} {'picked@0.8':>11s} {'index s':>8s}"
    )
    for m, s in summary["models"].items():
        x = s["metrics"]
        print(
            f"{short(m):28s} {x['search_at_1']:10.1%} {x['search_in_top5']:9.1%} {x['picked_w0.5']:11.1%} "
            f"{x['picked_w0.8']:11.1%} {s['index_build_seconds'] or 0:8.0f}"
        )
    for m, s in summary["models"].items():
        if s["vs_baseline"]:
            print(f"\n{short(m)} vs {short(summary['baseline'])} (difference [95% CI], McNemar p):")
            for k, v in s["vs_baseline"].items():
                print(f"  {k:16s} {PairedResult(**v).line()}")
    if os.environ.get("MEDIX_SHOW_TIMING"):
        print(
            json.dumps(
                {m: s["median_ms_per_question"] for m, s in summary["models"].items()}, indent=2
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
