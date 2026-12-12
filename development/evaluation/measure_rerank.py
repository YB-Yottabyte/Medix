"""Compare rerankers for video selection: retrieve the top N, rerank, see who finds the right video.

For every question this pulls the top ``--depth`` videos (default 30) from the live transcript
retriever, builds one passage per video (title + its best 90 s transcript window, found by the same
MiniLM window ranker the server uses), and scores the passages with each cross-encoder. It reports,
per method, how often the right video is ranked #1 and within the top 5, plus the reranking time.

Methods
* ``search``          the current retriever order (baseline)
* ``<model>``         order by the cross-encoder score
* ``<model>+rrf``     reciprocal-rank fusion of the retriever and cross-encoder ranks (k=60)

No language model, evidence extraction or API key is needed. Tune on train/val; keep test for the end.

    # once, on a node with internet (e.g. the Sol login node), to cache the models
    uv run python -m development.evaluation.measure_rerank --download-only
    uv run python -m development.evaluation.measure_rerank --split val --output data/performance/rerank-v1
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from time import perf_counter

DEFAULT_MODELS = (
    "cross-encoder/ms-marco-MiniLM-L-6-v2",
    "ncbi/MedCPT-Cross-Encoder",
    "BAAI/bge-reranker-v2-m3",
    "Qwen/Qwen3-Reranker-0.6B",
)
SPLITS = {"train": "train", "val": "validation", "test": "test"}
RRF_K = 60
PASSAGE_WORDS = 300


def short(model: str) -> str:
    return model.split("/")[-1]


RERANK_INSTRUCTION = "Given a medical how-to question, judge whether this instructional video passage shows how to do it"


class Qwen3Reranker:
    """Qwen3-Reranker scores relevance as P("yes") from a causal LM (model card recipe), not a cross-encoder head."""

    PREFIX = (
        "<|im_start|>system\nJudge whether the Document meets the requirements based on the Query and the "
        'Instruct provided. Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n'
    )
    SUFFIX = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"

    def __init__(self, name: str, device: str | None = None, max_length: int = 1024):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self.tokenizer = AutoTokenizer.from_pretrained(name, padding_side="left")
        self.model = (
            AutoModelForCausalLM.from_pretrained(name, torch_dtype=torch.float32)
            .to(self.device)
            .eval()
        )
        self.yes = self.tokenizer.convert_tokens_to_ids("yes")
        self.no = self.tokenizer.convert_tokens_to_ids("no")
        self.prefix_ids = self.tokenizer.encode(self.PREFIX, add_special_tokens=False)
        self.suffix_ids = self.tokenizer.encode(self.SUFFIX, add_special_tokens=False)
        self.max_length = max_length

    def predict(self, pairs, batch_size: int = 8, show_progress_bar: bool = False):  # noqa: ARG002 (CrossEncoder API)
        scores = []
        body_limit = self.max_length - len(self.prefix_ids) - len(self.suffix_ids)
        for i in range(0, len(pairs), batch_size):
            texts = [
                f"<Instruct>: {RERANK_INSTRUCTION}\n<Query>: {q}\n<Document>: {d}"
                for q, d in pairs[i : i + batch_size]
            ]
            enc = self.tokenizer(
                texts,
                padding=False,
                truncation="longest_first",
                return_attention_mask=False,
                max_length=body_limit,
            )
            enc["input_ids"] = [self.prefix_ids + ids + self.suffix_ids for ids in enc["input_ids"]]
            batch = self.tokenizer.pad(enc, padding=True, return_tensors="pt").to(self.device)
            with self.torch.inference_mode():
                logits = self.model(**batch).logits[:, -1, :]
            pair = self.torch.stack([logits[:, self.no], logits[:, self.yes]], dim=1)
            scores.extend(self.torch.log_softmax(pair, dim=1)[:, 1].exp().tolist())
        return scores


def load_rerankers(models: list[str], device: str | None):
    from sentence_transformers import CrossEncoder

    loaded = {}
    for m in models:
        if "qwen3-reranker" in m.lower():
            loaded[m] = Qwen3Reranker(m, device=device)
        else:
            loaded[m] = CrossEncoder(m, max_length=512, device=device)
    return loaded


def passage(title: str, window_text: str) -> str:
    words = window_text.split()
    return f"{title}. {' '.join(words[:PASSAGE_WORDS])}"


def measure_question(sample, components, text_localizer, rerankers, depth: int) -> dict:
    from backend.domain import LocalizationRequest
    from backend.transcripts import TranscriptUnavailableError
    from backend.video_processing import VideoUnavailableError

    question = sample.question.strip()
    t0 = perf_counter()
    retrieved = components.retriever.retrieve(question, limit=depth)
    timing = {"retrieval_ms": (perf_counter() - t0) * 1000}
    candidates, passages = [], []
    t0 = perf_counter()
    for rank, cand in enumerate(retrieved, 1):
        row = {
            "rank": rank,
            "video_id": cand.video_id,
            "title": cand.title,
            "retrieval_score": float(cand.retrieval_score),
        }
        try:
            doc = components.catalog.get(cand.video_id)
            best = text_localizer.rank_candidates(
                LocalizationRequest(
                    question=question, video_id=cand.video_id, duration_seconds=doc.duration_seconds
                )
            )[0]
            row.update(
                window_start=float(best.start_seconds),
                window_end=float(best.end_seconds),
                window_score=float(best.transcript_score),
            )
            passages.append(passage(cand.title or "", best.text))
        except (KeyError, TranscriptUnavailableError, VideoUnavailableError) as exc:
            row["failure"] = type(exc).__name__
            passages.append(cand.title or "")
        candidates.append(row)
    timing["passages_ms"] = (perf_counter() - t0) * 1000
    for model, encoder in rerankers.items():
        t0 = perf_counter()
        batch = 8 if isinstance(encoder, Qwen3Reranker) else 32
        scores = encoder.predict(
            [(question, p) for p in passages], batch_size=batch, show_progress_bar=False
        )
        timing[f"{short(model)}_ms"] = (perf_counter() - t0) * 1000
        for row, score in zip(candidates, scores, strict=True):
            row[f"score::{model}"] = float(score)
    return {
        "sample_id": sample.sample_id,
        "question": question,
        "gold_video_id": sample.video_id,
        "gold_start": float(sample.answer_start_seconds),
        "gold_end": float(sample.answer_end_seconds),
        "candidates": candidates,
        "timing_ms": timing,
    }


def orderings(record: dict, models: list[str]) -> dict[str, list[str]]:
    cands = record["candidates"]
    by_search = [c["video_id"] for c in sorted(cands, key=lambda c: c["rank"])]
    out = {"search": by_search}
    for model in models:
        key = f"score::{model}"
        if not all(key in c for c in cands):
            continue
        ranked = sorted(cands, key=lambda c: (-c[key], c["rank"]))
        out[short(model)] = [c["video_id"] for c in ranked]
        rerank_pos = {c["video_id"]: i for i, c in enumerate(ranked, 1)}
        fused = sorted(
            cands,
            key=lambda c: (
                -(1 / (RRF_K + c["rank"]) + 1 / (RRF_K + rerank_pos[c["video_id"]])),
                c["rank"],
            ),
        )
        out[f"{short(model)}+rrf"] = [c["video_id"] for c in fused]
    return out


def summarize(records: list[dict], models: list[str]) -> dict:
    from development.evaluation.paired_stats import compare

    n = len(records)
    depth_hit = sum(
        any(c["video_id"] == r["gold_video_id"] for c in r["candidates"]) for r in records
    )
    methods: dict[str, dict] = {}
    right_at1: dict[str, list[bool]] = {}
    for r in records:
        for name, order in orderings(r, models).items():
            m = methods.setdefault(name, {"at1": 0, "at5": 0, "rr": 0.0})
            right_at1.setdefault(name, []).append(bool(order) and order[0] == r["gold_video_id"])
            if r["gold_video_id"] in order:
                pos = order.index(r["gold_video_id"]) + 1
                m["at1"] += pos == 1
                m["at5"] += pos <= 5
                m["rr"] += 1 / pos if pos <= 5 else 0.0
    timings = {}
    for key in records[0]["timing_ms"]:
        vals = [r["timing_ms"][key] for r in records if key in r["timing_ms"]]
        timings[key] = {"mean": statistics.fmean(vals), "median": statistics.median(vals)}
    return {
        "questions": n,
        "depth": max(len(r["candidates"]) for r in records),
        "right_video_within_depth": depth_hit / n,
        "methods": {
            k: {
                "right_video_at_1": v["at1"] / n,
                "recall_at_5": v["at5"] / n,
                "mrr_at_5": v["rr"] / n,
            }
            for k, v in methods.items()
        },
        # Every method must keep the same question set to be compared with search, so skip partial ones.
        "vs_search_at_1": {
            k: compare(right_at1["search"], v, [r["gold_video_id"] for r in records]).as_dict()
            for k, v in right_at1.items()
            if k != "search" and len(v) == n
        },
        "timing_ms_per_question": timings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--split", choices=sorted(SPLITS), default="val")
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--models", default=",".join(DEFAULT_MODELS), help="comma-separated cross-encoder ids"
    )
    parser.add_argument("--depth", type=int, default=30, help="how many retrieved videos to rerank")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--device", default=None, help="cpu, cuda or mps for the rerankers")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--download-only", action="store_true", help="cache the models and exit")
    parser.add_argument(
        "--summarize-only", action="store_true", help="re-summarize an existing run"
    )
    parser.add_argument("--dataset", type=Path, default=Path("MedVidQA"))
    parser.add_argument("--allow-test", action="store_true")
    args = parser.parse_args(argv)
    models = [m.strip() for m in args.models.split(",") if m.strip()]

    if args.download_only:
        from huggingface_hub import snapshot_download

        for model in models:
            print(f"caching {model} -> {snapshot_download(model)}", file=sys.stderr)
        return 0
    if args.output is None:
        parser.error("--output is required")
    if args.split == "test" and not args.allow_test:
        parser.error("refusing to use test without --allow-test; tune on train/val")
    args.output.mkdir(parents=True, exist_ok=True)
    out = args.output / f"{args.split}.rerank.jsonl"

    if not args.summarize_only:
        from development.evaluation.measure_selection import build_components
        from development.evaluation.medvidqa_dataset import OfficialMedVidQADataset

        dataset = OfficialMedVidQADataset.load(args.dataset)
        samples = list(getattr(dataset, SPLITS[args.split]))[: args.limit]
        done = set()
        if args.resume and out.exists():
            done = {json.loads(line)["sample_id"] for line in out.open(encoding="utf-8")}
        elif out.exists():
            parser.error(f"{out} exists; pass --resume or choose another --output")
        components, text_localizer, _ = build_components(visual_device=None)
        rerankers = load_rerankers(models, args.device)
        with out.open("a", encoding="utf-8") as handle:
            for i, sample in enumerate(samples, 1):
                if sample.sample_id in done:
                    continue
                record = measure_question(sample, components, text_localizer, rerankers, args.depth)
                handle.write(json.dumps(record) + "\n")
                handle.flush()
                hit = any(c["video_id"] == record["gold_video_id"] for c in record["candidates"])
                print(
                    f"[{i}/{len(samples)}] right video in top {args.depth}: {hit}", file=sys.stderr
                )

    records = [json.loads(line) for line in out.open(encoding="utf-8")]
    summary = summarize(records, models)
    (args.output / f"{args.split}.rerank.summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    print(
        f"{summary['questions']} questions; right video anywhere in top {summary['depth']}: "
        f"{summary['right_video_within_depth']:.1%}"
    )
    print(f"{'method':38s} {'#1':>7s} {'top 5':>7s} {'MRR@5':>7s}")
    for name, m in sorted(summary["methods"].items(), key=lambda kv: -kv[1]["right_video_at_1"]):
        print(
            f"{name:38s} {m['right_video_at_1']:7.1%} {m['recall_at_5']:7.1%} {m['mrr_at_5']:7.3f}"
        )
    print(
        "time per question (ms, median):",
        {k: round(v["median"]) for k, v in summary["timing_ms_per_question"].items()},
    )
    from development.evaluation.paired_stats import PairedResult

    print("\nRight video at #1 compared with search (difference [95% CI], McNemar p):")
    for name, result in sorted(
        summary["vs_search_at_1"].items(), key=lambda kv: -kv[1]["difference"]
    ):
        print(f"  {name:36s} {PairedResult(**result).line()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
