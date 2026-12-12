"""Check Medix's video picking on TREC 2024 MedVidQA, where a question can have many right videos.

MedVidQA marks one right video per question. TREC 2024 MedVidQA had people judge about 52 videos per
question (2 = definitely relevant, 1 = possibly relevant, 0 = not relevant). This script runs Medix's
own search, moment finding, fine-tuned reranker and learned selector (v2) on those questions and asks:
is the video Medix picks one the judges called relevant?

Two steps:

1. ``fetch`` (needs internet; run on a login node or your laptop). Gets captions and titles for every
   judged video and writes a label-free catalog. Re-run it to continue; it skips what is already saved.

       uv run python -m development.evaluation.trec_medvidqa fetch --work data/trec2024 \
           --reuse-transcripts development/evaluation/results/week1/2026-10-04-final-resource-snapshot-v1/transcript_cache

2. ``run`` (offline; CPU is fine, about 15 min). Library = every judged video that has captions.

       uv run python -m development.evaluation.trec_medvidqa run --work data/trec2024 --out data/performance/trec2024-v1

Two views are reported:

* ``pool``: candidates are the videos judged for that question, in Medix's search order. Every
  candidate has a judgment, so this is the fair "does it pick a good one" test.
* ``library``: Medix searches all judged videos (about 1,700). A video not judged for this question
  counts as not relevant (TREC's convention), so this view is stricter.

Methods compared on the same candidates: search top 1, the paper rule (50% search + 50% text moment,
top 5; the paper run also used CLIP, which is not reproduced here), the new default (80/20, top 5),
the fine-tuned reranker alone, and selector v2. Metrics: top-1 definitely relevant, top-1 relevant
(definitely or possibly), nDCG@10 and P@5 with graded judgments, and the source gate's coverage.
No question here was used to train anything in Medix.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import shutil
import statistics
import sys
import time
from pathlib import Path

import numpy as np

from backend.domain import LocalizationRequest
from backend.selection.features import features, fusion_pool, passage, search_confidence
from backend.selection.learned import DEFAULT_MODEL_PATH, SelectorModel, load_cross_encoder
from backend.transcripts import TranscriptUnavailableError
from development.evaluation.paired_stats import PairedResult, compare

LOGGER = logging.getLogger(__name__)
HERE = Path(__file__).resolve().parent
DATA = HERE / "trec2024_medvidqa"
DEPTH = 30
RULES = {"paper_rule_50_50": 0.5, "new_default_80_20": 0.8}
WINDOW_SECONDS, STRIDE_SECONDS, LEXICAL_WEIGHT = 90.0, 45.0, 0.15  # backend/config.example.yaml
PERMANENT_CAPTION_FAILURES = {
    "VideoUnavailable",
    "VideoUnplayable",
    "NoTranscriptFound",
    "TranscriptsDisabled",
    "AgeRestricted",
    "InvalidVideoId",
}


def load_judgments(path: Path = DATA / "trec-vcval-judgement.json") -> dict[str, dict[str, int]]:
    return {
        q: {v: int(g) for v, g in videos.items()}
        for q, videos in json.loads(path.read_text()).items()
    }


def load_questions(path: Path = DATA / "test_questions.json") -> dict[str, str]:
    return json.loads(path.read_text())


# ---------------------------------------------------------------- fetch


def fetch(args: argparse.Namespace) -> int:
    from backend.adapters.transcript import TranscriptFetcher
    from development.scripts.build_video_catalog import YouTubeOEmbedMetadataFetcher

    judgments = load_judgments()
    qids = sorted(judgments, key=lambda q: int(q[1:]))[: args.limit]
    judged = sorted({v for q in qids for v in judgments[q]})
    transcripts = args.work / "transcripts"
    transcripts.mkdir(parents=True, exist_ok=True)
    reused = 0
    for folder in args.reuse_transcripts:
        for vid in judged:
            src, dst = folder / f"{vid}.json", transcripts / f"{vid}.json"
            if src.is_file() and not dst.exists():
                shutil.copyfile(src, dst)
                reused += 1
    LOGGER.info("reused %d caption files from existing caches", reused)

    meta_path, status_path = args.work / "metadata.jsonl", args.work / "caption_status.jsonl"
    meta, status = {}, {}
    if meta_path.exists():
        meta = {r["video_id"]: r for r in map(json.loads, meta_path.open(encoding="utf-8"))}
    if status_path.exists():  # videos whose captions can never be fetched (deleted, none, disabled)
        status = {
            r["video_id"]: r["reason"] for r in map(json.loads, status_path.open(encoding="utf-8"))
        }
    api, oembed = TranscriptFetcher(transcripts).api, YouTubeOEmbedMetadataFetcher()
    blocked = 0
    with (
        meta_path.open("a", encoding="utf-8") as handle,
        status_path.open("a", encoding="utf-8") as status_out,
    ):
        for i, vid in enumerate(judged, 1):
            if not (transcripts / f"{vid}.json").exists() and vid not in status:
                try:
                    cues = [
                        {"start": s.start, "duration": s.duration, "text": s.text}
                        for s in api.fetch(vid).snippets
                    ]
                    (transcripts / f"{vid}.json").write_text(json.dumps(cues), encoding="utf-8")
                    blocked = 0
                except Exception as exc:
                    reason = type(exc).__name__
                    if reason in PERMANENT_CAPTION_FAILURES:
                        status[vid] = reason
                        status_out.write(json.dumps({"video_id": vid, "reason": reason}) + "\n")
                        status_out.flush()
                        blocked = 0
                    else:  # IpBlocked, RequestBlocked, network errors: try again on a later run
                        blocked += 1
                        LOGGER.warning(
                            "captions for %s failed (%s); will retry on a later run", vid, reason
                        )
                        if blocked >= args.stop_after_blocks:
                            LOGGER.error(
                                "YouTube is refusing caption requests from this machine. Stopping; "
                                "re-run later (it continues where it stopped) or from another network."
                            )
                            break
                time.sleep(args.sleep)
            if vid not in meta:
                try:
                    row = {"video_id": vid, **oembed.fetch(vid)}
                except RuntimeError:
                    row = {"video_id": vid, "title": None, "author_name": None}
                meta[vid] = row
                handle.write(json.dumps(row) + "\n")
                handle.flush()
                time.sleep(args.sleep)
            if i % 50 == 0:
                LOGGER.info("checked %d/%d videos", i, len(judged))

    documents, missing = [], {"no_captions": [], "no_title": []}
    for vid in judged:
        path = transcripts / f"{vid}.json"
        cues = json.loads(path.read_text()) if path.exists() else []
        cues = [c for c in cues if str(c.get("text", "")).strip()]
        title = (meta.get(vid) or {}).get("title")
        if not cues:
            missing["no_captions"].append(vid)
            continue
        if not title:
            missing["no_title"].append(vid)
            continue
        duration = max(float(c["start"]) + float(c["duration"]) for c in cues)
        documents.append(
            {
                "video_id": vid,
                "title": title,
                "duration_seconds": max(duration, 1.0),
                "source_uri": f"https://www.youtube.com/watch?v={vid}",
                "author_name": meta[vid].get("author_name") or None,
            }
        )
    (args.work / "catalog.json").write_text(
        json.dumps({"documents": documents}, indent=1), encoding="utf-8"
    )
    missing["no_captions_permanent"] = sorted(v for v in missing["no_captions"] if v in status)
    report = {
        "judged_videos": len(judged),
        "usable": len(documents),
        **{k: len(v) for k, v in missing.items()},
        "missing_ids": missing,
    }
    (args.work / "fetch_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "missing_ids"}, indent=2))
    return 0


# ---------------------------------------------------------------- run


def build(work: Path, device: str | None):
    from sentence_transformers import SentenceTransformer

    from backend.research_pipeline import TEXT_MODEL, TEXT_REVISION
    from backend.temporal_localization.transcript import TranscriptWindowLocalizer
    from backend.transcripts.cache import CachedTranscriptRepository
    from backend.video_retrieval import SemanticVideoRetriever
    from backend.video_retrieval.catalog import VideoCatalog, load_video_documents
    from backend.video_retrieval.transcript import TranscriptVideoRetriever

    documents = load_video_documents(work / "catalog.json")
    encoder = SentenceTransformer(TEXT_MODEL, revision=TEXT_REVISION, device=device)
    repository = CachedTranscriptRepository(work / "transcripts")
    metadata = SemanticVideoRetriever.build(
        documents,
        encoder,
        lexical_weight=LEXICAL_WEIGHT,
        model_name=f"{TEXT_MODEL}@{TEXT_REVISION}:title-author",
    )
    retriever = TranscriptVideoRetriever(metadata=metadata, repository=repository, encoder=encoder)
    localizer = TranscriptWindowLocalizer(
        repository=repository,
        encoder=encoder,
        window_seconds=WINDOW_SECONDS,
        stride_seconds=STRIDE_SECONDS,
        embedding_model_name=f"{TEXT_MODEL}@{TEXT_REVISION}",
        complete_cue_boundaries=True,
    )  # same as the server
    return VideoCatalog(documents), retriever, localizer, len(documents)


def score_candidates(question, ordered, catalog, localizer, reranker) -> list[dict]:
    """Search rank, search score, best 90 s window and reranker score for each candidate (as the server)."""
    rows = []
    for rank, cand in enumerate(ordered, 1):
        try:
            doc = catalog.get(cand.video_id)
            best = localizer.rank_candidates(
                LocalizationRequest(
                    question=question, video_id=cand.video_id, duration_seconds=doc.duration_seconds
                )
            )[0]
        except (KeyError, TranscriptUnavailableError, IndexError):
            continue
        rows.append(
            {
                "rank": rank,
                "video_id": cand.video_id,
                "title": cand.title,
                "retrieval_score": float(cand.retrieval_score),
                "window_score": float(best.transcript_score),
                "text": passage(cand.title or "", best.text),
            }
        )
    if rows:
        scores = reranker.predict(
            [(question, r["text"]) for r in rows], batch_size=32, show_progress_bar=False
        )
        for r, s in zip(rows, scores, strict=True):
            r["rerank_score"] = float(s)
            del r["text"]
    return rows


def rankings(rows: list[dict], model: SelectorModel) -> tuple[dict[str, list[str]], float | None]:
    """Each method's order of the candidates (best first) and the selector's top probability."""
    by_search = [r["video_id"] for r in rows]
    out = {"search": by_search}
    top5 = rows[:5]
    for name, w in RULES.items():
        best = sorted(
            top5,
            key=lambda c: (
                -(w * search_confidence(c["retrieval_score"]) + (1 - w) * c["window_score"]),
                c["rank"],
            ),
        )
        head = [c["video_id"] for c in best]
        out[name] = head + [v for v in by_search if v not in head]
    out["reranker"] = [
        r["video_id"] for r in sorted(rows, key=lambda c: (-c["rerank_score"], c["rank"]))
    ]
    pool = fusion_pool(rows, model.pool)
    top_prob = None
    if pool:
        probs = model.probabilities(features(pool))
        head = [pool[i]["video_id"] for i in np.argsort(-probs, kind="stable")]
        top_prob = float(probs.max())
        out["selector_v2"] = head + [v for v in by_search if v not in head]
    else:
        out["selector_v2"] = by_search
    return out, top_prob


def ndcg(order: list[str], grades: dict[str, int], k: int = 10) -> float | None:
    ideal = sorted(grades.values(), reverse=True)[:k]
    idcg = sum(g / math.log2(i + 2) for i, g in enumerate(ideal))
    if idcg == 0:
        return None
    return sum(grades.get(v, 0) / math.log2(i + 2) for i, v in enumerate(order[:k])) / idcg


def run(args: argparse.Namespace) -> int:
    judgments, questions = load_judgments(), load_questions()
    model = SelectorModel.load(args.selector)
    reranker = load_cross_encoder(model.reranker, model.reranker_revision, args.device)
    catalog, retriever, localizer, n_docs = build(args.work, args.device)
    library = {v for videos in judgments.values() for v in videos}
    args.out.mkdir(parents=True, exist_ok=True)
    out_path = args.out / "trec2024.records.jsonl"
    done = {}
    if args.resume and out_path.exists():
        done = {r["qid"]: r for r in map(json.loads, out_path.open(encoding="utf-8"))}
    elif out_path.exists():
        sys.exit(f"{out_path} exists; pass --resume or choose another --out")

    qids = sorted(judgments, key=lambda q: int(q[1:]))[: args.limit]
    with out_path.open("a", encoding="utf-8") as handle:
        for i, qid in enumerate(qids, 1):
            if qid in done:
                continue
            question, grades = questions[qid], judgments[qid]
            searched = retriever.retrieve(question, limit=n_docs)
            record = {"qid": qid, "question": question, "views": {}}
            for view, ordered in (
                ("pool", [c for c in searched if c.video_id in grades][:DEPTH]),
                ("library", list(searched[:DEPTH])),
            ):
                rows = score_candidates(question, ordered, catalog, localizer, reranker)
                orders, top_prob = rankings(rows, model)
                record["views"][view] = {
                    "candidates": rows,
                    "orders": orders,
                    "top_probability": top_prob,
                }
            done[qid] = record
            handle.write(json.dumps(record) + "\n")
            handle.flush()
            print(
                f"[{i}/{len(qids)}] {qid} pool={len(record['views']['pool']['candidates'])}",
                file=sys.stderr,
            )

    records = [done[q] for q in qids if q in done]
    summary = summarize(records, judgments, model, library_size=n_docs, judged_total=len(library))
    (args.out / "trec2024.summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    report(summary)
    return 0


def summarize(records, judgments, model, *, library_size: int, judged_total: int) -> dict:
    methods = ("search", *RULES, "reranker", "selector_v2")
    summary = {
        "questions": len(records),
        "library_videos_with_captions": library_size,
        "judged_videos": judged_total,
        "gate_threshold": model.gate_threshold,
        "views": {},
    }
    for view in ("pool", "library"):
        # Questions where at least one relevant video could be shown (has captions and a title).
        usable = [
            r
            for r in records
            if any(
                judgments[r["qid"]].get(c["video_id"], 0) > 0
                for c in r["views"][view]["candidates"]
            )
        ]
        v = {
            "questions_with_a_relevant_candidate": len(usable),
            "questions_without": [r["qid"] for r in records if r not in usable],
            "methods": {},
        }
        right = {}
        for m in methods:
            top_def, top_rel, nd, p5 = [], [], [], []
            for r in usable:
                g, order = judgments[r["qid"]], r["views"][view]["orders"][m]
                top_def.append(bool(order) and g.get(order[0], 0) == 2)
                top_rel.append(bool(order) and g.get(order[0], 0) >= 1)
                score = ndcg(order, g)
                if score is not None:
                    nd.append(score)
                p5.append(sum(g.get(x, 0) >= 1 for x in order[:5]) / 5)
            right[m] = (top_def, top_rel)
            v["methods"][m] = {
                "top1_definitely_relevant": statistics.fmean(top_def) if top_def else None,
                "top1_relevant": statistics.fmean(top_rel) if top_rel else None,
                "ndcg_at_10": statistics.fmean(nd) if nd else None,
                "p_at_5_relevant": statistics.fmean(p5) if p5 else None,
            }
        if usable:
            v["selector_vs"] = {
                base: {
                    "definitely": compare(right[base][0], right["selector_v2"][0]).as_dict(),
                    "relevant": compare(right[base][1], right["selector_v2"][1]).as_dict(),
                }
                for base in ("search", "new_default_80_20", "reranker")
            }
            thr = model.gate_threshold
            if thr is not None:
                passed = [
                    (r, ok)
                    for r, ok in zip(usable, right["selector_v2"][0], strict=True)
                    if (r["views"][view]["top_probability"] or 0) >= thr
                ]
                rel = dict(zip([r["qid"] for r in usable], right["selector_v2"][1], strict=True))
                v["gate"] = {
                    "answered": len(passed),
                    "coverage": len(passed) / len(usable),
                    "definitely_relevant_when_answered": statistics.fmean(ok for _, ok in passed)
                    if passed
                    else None,
                    "relevant_when_answered": statistics.fmean(rel[r["qid"]] for r, _ in passed)
                    if passed
                    else None,
                }
        if view == "library":
            unjudged = [
                sum(
                    c["video_id"] not in judgments[r["qid"]]
                    for c in r["views"][view]["candidates"][:10]
                )
                for r in records
            ]
            v["unjudged_in_search_top10_mean"] = statistics.fmean(unjudged) if unjudged else None
        summary["views"][view] = v
    return summary


def report(summary: dict) -> None:
    for view, v in summary["views"].items():
        print(
            f"\n== {view}: {v['questions_with_a_relevant_candidate']} questions with a relevant candidate"
        )
        print(f"{'method':20s} {'top1 def':>9s} {'top1 rel':>9s} {'nDCG@10':>8s} {'P@5':>6s}")
        for m, s in v["methods"].items():
            fmt = lambda x: f"{x:.1%}" if x is not None else "-"
            print(
                f"{m:20s} {fmt(s['top1_definitely_relevant']):>9s} {fmt(s['top1_relevant']):>9s} "
                f"{(s['ndcg_at_10'] or 0):8.3f} {(s['p_at_5_relevant'] or 0):6.2f}"
            )
        for base, res in v.get("selector_vs", {}).items():
            print(
                f"  selector vs {base:18s} definitely: {PairedResult(**res['definitely']).line()}"
            )
        if "gate" in v:
            g = v["gate"]
            print(
                f"  gate: answers {g['answered']} ({g['coverage']:.0%}); definitely relevant when answered "
                f"{(g['definitely_relevant_when_answered'] or 0):.0%}"
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    f = sub.add_parser(
        "fetch", help="get captions and titles for the judged videos (needs internet)"
    )
    f.add_argument("--work", type=Path, required=True)
    f.add_argument(
        "--reuse-transcripts",
        type=Path,
        nargs="*",
        default=[],
        help="caption caches to copy from first",
    )
    f.add_argument("--sleep", type=float, default=3.0, help="seconds between YouTube requests")
    f.add_argument(
        "--stop-after-blocks",
        type=int,
        default=5,
        help="stop after this many refused requests in a row",
    )
    f.add_argument(
        "--limit", type=int, default=None, help="videos of the first N questions only (smoke test)"
    )
    r = sub.add_parser("run", help="score Medix on the TREC questions (offline)")
    r.add_argument("--work", type=Path, required=True)
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--selector", type=Path, default=DEFAULT_MODEL_PATH)
    r.add_argument("--device", default=None)
    r.add_argument("--limit", type=int, default=None, help="first N questions only (smoke test)")
    r.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    return fetch(args) if args.command == "fetch" else run(args)


if __name__ == "__main__":
    raise SystemExit(main())
