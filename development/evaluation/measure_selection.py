"""Measure where Medix picks the wrong video: search (top 5) or selection (within the top 5).

Runs only the retrieval and moment-finding stages of the canonical pipeline, with the same settings
the server uses, so no language model, evidence extraction or API key is needed. For every question
it records the five candidates with their retrieval, text-only and text+CLIP moment scores, then
replays three selection rules on the same candidates:

* ``current``   0.5 x retrieval confidence + 0.5 x (0.8 text + 0.2 CLIP) moment score (the server)
* ``no_clip``   0.5 x retrieval confidence + 0.5 x text-only moment score
* ``search_only`` the highest-ranked candidate that could be localized

Use the train and validation splits for decisions; keep test for the final report.

    uv run python -m development.evaluation.measure_selection --split val --output data/performance/selection-val
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from collections import Counter
from pathlib import Path
from time import perf_counter

import numpy as np

from backend.config import AppSettings, ProjectPaths
from backend.domain import LocalizationRequest
from backend.research_pipeline import ResearchPipelineFactory
from backend.transcripts import TranscriptUnavailableError
from backend.video_processing import VideoUnavailableError
from development.evaluation.medvidqa_dataset import OfficialMedVidQADataset
from development.evaluation.paired_stats import PairedResult, compare

RULES = ("current", "no_clip", "search_only")
SPLITS = {"train": "train", "val": "validation", "test": "test"}


def interval_iou(
    gold_start: float, gold_end: float, start: float | None, end: float | None
) -> float:
    """Temporal IoU (kept local so the script runs on older checkouts without metrics.py)."""
    if start is None or end is None:
        return 0.0
    overlap = max(0.0, min(gold_end, end) - max(gold_start, start))
    union = max(gold_end, end) - min(gold_start, start)
    return overlap / union if union > 0 else 0.0


def build_components(visual_device: str | None):
    paths = ProjectPaths.discover()
    settings = AppSettings.load(paths.config)
    cache = os.environ.get("MEDIX_FEATURE_CACHE")
    factory = ResearchPipelineFactory(
        settings=settings.research,
        paths=paths,
        app_settings=settings,
        feature_cache_dir=Path(cache) if cache else None,
        live_transcript_retrieval=True,  # same as backend/container.py
        visual_candidate_limit=2,
        visual_device=visual_device,
    )
    components = factory.build_components()
    localizer = components.localizer
    text_localizer = getattr(localizer, "transcript_localizer", None)
    if text_localizer is None:
        raise SystemExit(
            "Expected the multimodal localizer; check research_pipeline.localizer_strategy."
        )
    weight = components.evidence_pipeline.retrieval_weight
    return components, text_localizer, weight


def measure_question(sample, components, text_localizer, top_k: int) -> dict:
    question = sample.question.strip()
    started = perf_counter()
    retrieved = components.retriever.retrieve(question, limit=top_k)
    retrieval_ms = (perf_counter() - started) * 1000
    candidates = []
    text_ms = multimodal_ms = 0.0
    for rank, cand in enumerate(retrieved, 1):
        row = {
            "rank": rank,
            "video_id": cand.video_id,
            "title": cand.title,
            "retrieval_score": float(cand.retrieval_score),
            "retrieval_confidence": float(np.clip((cand.retrieval_score + 1.0) / 2.0, 0.0, 1.0)),
        }
        try:
            doc = components.catalog.get(cand.video_id)
            row["duration_seconds"] = getattr(doc, "duration_seconds", None)
            request = LocalizationRequest(
                question=question, video_id=cand.video_id, duration_seconds=doc.duration_seconds
            )
            t0 = perf_counter()
            best_text = text_localizer.rank_candidates(request)[0]
            text_ms += (perf_counter() - t0) * 1000
            row.update(
                text_score=float(best_text.transcript_score),
                text_start=float(best_text.start_seconds),
                text_end=float(best_text.end_seconds),
            )
            t0 = perf_counter()
            segment = components.localizer.localize(request)
            multimodal_ms += (perf_counter() - t0) * 1000
            row.update(
                moment_score=float(segment.localization_score),
                moment_start=float(segment.start_seconds),
                moment_end=float(segment.end_seconds),
            )
        except (KeyError, TranscriptUnavailableError, VideoUnavailableError) as exc:
            row["failure"] = type(exc).__name__
        candidates.append(row)
    return {
        "sample_id": sample.sample_id,
        "question": question,
        "gold_video_id": sample.video_id,
        "gold_start": float(sample.answer_start_seconds),
        "gold_end": float(sample.answer_end_seconds),
        "gold_in_library": _in_library(components, sample.video_id),
        "candidates": candidates,
        "timing_ms": {
            "retrieval": retrieval_ms,
            "text_moment": text_ms,
            "text_plus_clip_moment": multimodal_ms,
        },
    }


def _in_library(components, video_id: str) -> bool:
    try:
        components.catalog.get(video_id)
        return True
    except KeyError:
        return False


def select(record: dict, rule: str, weight: float) -> dict | None:
    usable = [c for c in record["candidates"] if "failure" not in c]
    if not usable:
        return None
    if rule == "search_only":
        return min(usable, key=lambda c: c["rank"])
    key = "moment_score" if rule == "current" else "text_score"
    return max(
        usable,
        key=lambda c: (weight * c["retrieval_confidence"] + (1 - weight) * c[key], -c["rank"]),
    )


def summarize(records: list[dict], weight: float) -> dict:
    n = len(records)
    gold_rank = []
    for r in records:
        ranks = [c["rank"] for c in r["candidates"] if c["video_id"] == r["gold_video_id"]]
        gold_rank.append(ranks[0] if ranks else None)
    in_top5 = [g is not None for g in gold_rank]
    summary = {
        "questions": n,
        "selection_weight_retrieval": weight,
        "gold_video_in_library": sum(r["gold_in_library"] for r in records) / n,
        "search": {
            "recall_at_1": sum(g == 1 for g in gold_rank) / n,
            "recall_at_5": sum(in_top5) / n,
            "mrr_at_5": sum(1 / g for g in gold_rank if g) / n,
        },
        "rules": {},
    }
    right_by_rule: dict[str, list[bool]] = {}
    for rule in RULES:
        correct = in_top_not_chosen = 0
        ious, chosen = [], Counter()
        right_by_rule[rule] = []
        for r, top5 in zip(records, in_top5, strict=True):
            pick = select(r, rule, weight)
            right_by_rule[rule].append(pick is not None and pick["video_id"] == r["gold_video_id"])
            if pick is None:
                continue
            chosen[pick["video_id"]] += 1
            if pick["video_id"] == r["gold_video_id"]:
                correct += 1
                s, e = (
                    (pick["moment_start"], pick["moment_end"])
                    if rule == "current"
                    else (pick["text_start"], pick["text_end"])
                )
                ious.append(interval_iou(r["gold_start"], r["gold_end"], s, e))
            elif top5:
                in_top_not_chosen += 1
        top10 = chosen.most_common(10)
        summary["rules"][rule] = {
            "right_video": correct / n,
            "gold_in_top5_but_not_chosen": in_top_not_chosen / n,
            "gold_not_in_top5": (n - sum(in_top5)) / n,
            "mean_iou_when_right": statistics.fmean(ious) if ious else None,
            "iou_at_0.5_when_right": (sum(i >= 0.5 for i in ious) / len(ious)) if ious else None,
            "most_chosen_videos": top10,
        }
    videos = [r["gold_video_id"] for r in records]
    summary["vs_current"] = {
        rule: compare(right_by_rule["current"], right_by_rule[rule], videos).as_dict()
        for rule in RULES
        if rule != "current"
    }
    t = [r["timing_ms"] for r in records]
    summary["timing_ms_per_question"] = {
        k: {"mean": statistics.fmean(x[k] for x in t), "median": statistics.median(x[k] for x in t)}
        for k in ("retrieval", "text_moment", "text_plus_clip_moment")
    }
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--split", choices=sorted(SPLITS), default="val")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument(
        "--visual-device", default=None, help="cpu, cuda or mps (default: the server's choice)"
    )
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--dataset", type=Path, default=Path("MedVidQA"))
    parser.add_argument(
        "--allow-test", action="store_true", help="test is for the final report only"
    )
    args = parser.parse_args(argv)
    if args.split == "test" and not args.allow_test:
        parser.error("refusing to use test without --allow-test; tune on train/val")

    dataset = OfficialMedVidQADataset.load(args.dataset)
    samples = list(getattr(dataset, SPLITS[args.split]))[: args.limit]
    args.output.mkdir(parents=True, exist_ok=True)
    out = args.output / f"{args.split}.candidates.jsonl"
    done = set()
    if args.resume and out.exists():
        done = {json.loads(line)["question"] for line in out.open(encoding="utf-8")}
    elif out.exists():
        parser.error(f"{out} exists; pass --resume or choose another --output")

    components, text_localizer, weight = build_components(args.visual_device)
    with out.open("a", encoding="utf-8") as handle:
        for i, sample in enumerate(samples, 1):
            if sample.question.strip() in done:
                continue
            record = measure_question(sample, components, text_localizer, args.top_k)
            record["split"] = args.split
            handle.write(json.dumps(record) + "\n")
            handle.flush()
            print(
                f"[{i}/{len(samples)}] gold in top 5: "
                f"{any(c['video_id'] == record['gold_video_id'] for c in record['candidates'])}",
                file=sys.stderr,
            )

    records = [json.loads(line) for line in out.open(encoding="utf-8")]
    summary = summarize(records, weight)
    (args.output / f"{args.split}.summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    print(
        json.dumps({k: v for k, v in summary.items() if k not in ("rules", "vs_current")}, indent=2)
    )
    for rule, s in summary["rules"].items():
        print(
            f"{rule:12s} right video {s['right_video']:.1%}  in top 5 but not chosen "
            f"{s['gold_in_top5_but_not_chosen']:.1%}  not in top 5 {s['gold_not_in_top5']:.1%}"
        )
    print("\nCompared with the current rule (difference [95% CI], McNemar p):")
    for rule, result in summary["vs_current"].items():
        print(f"  {rule:12s} {PairedResult(**result).line()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
