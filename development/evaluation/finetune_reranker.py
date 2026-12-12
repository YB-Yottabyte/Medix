"""Fine-tune a cross-encoder reranker on MedVidQA train, using Medix's own near-miss videos as negatives.

Every reranker tried so far ran as downloaded. Here each training question becomes one group: its right
video's transcript window (positive) and up to N wrong videos from Medix's top 30 (hard negatives:
the near-misses the pipeline actually confuses). The loss is a softmax over the group, so the model
learns to put the right video first (localized contrastive estimation).

Evaluation is honest: train is split into 5 folds grouped by video; each fold is scored by a model
trained on the other four. Validation is scored once by a model trained on all of train. Scores are
written back into measure_rerank-format files, as a new "score::ft:<model>" key, so the existing tools
work unchanged:

    # Sol (GPU): train + score
    python -m development.evaluation.finetune_reranker --rerank-dir data/performance/rerank-v1 \
        --transcripts <transcript_cache> --models cross-encoder/ms-marco-MiniLM-L-6-v2,BAAI/bge-reranker-v2-m3 \
        --out data/performance/finetune-v1
    # local: does it pick better, alone and inside the learned selector?
    uv run python -m development.evaluation.learn_selector --train .../train.ft.jsonl --eval .../val.ft.jsonl \
        --reranker ft:bge-reranker-v2-m3 --models logistic --pools 20

Positives come from the right video's best transcript window when search found it, otherwise from the
annotated answer span (so questions search missed still teach the model). Test is never touched.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from pathlib import Path

PASSAGE_WORDS = 300


def short(model: str) -> str:
    return model.rstrip("/").split("/")[-1]


def window_text(
    transcripts: Path, video_id: str, start: float, end: float, cache: dict
) -> str | None:
    if video_id not in cache:
        path = transcripts / f"{video_id}.json"
        cache[video_id] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    cues = cache[video_id]
    if not cues:
        return None
    text = " ".join(str(c["text"]) for c in cues if start - 1 <= float(c["start"]) <= end).strip()
    return text or None


def passage(title: str, text: str) -> str:
    """Same text the server's reranker reads (backend/selection/features.py: passage); kept here so this
    script runs on checkouts without that module."""
    return f"{title}. {' '.join(text.split()[:PASSAGE_WORDS])}"


def build_passages(records: list[dict], transcripts: Path) -> None:
    """Attach the passage text to every candidate (and the gold span) in place."""
    cache: dict = {}
    for r in records:
        for c in r["candidates"]:
            if "window_start" in c:
                text = window_text(
                    transcripts,
                    c["video_id"],
                    float(c["window_start"]),
                    float(c["window_end"]),
                    cache,
                )
                c["_passage"] = passage(c["title"], text) if text else None
        gold = next(
            (
                c
                for c in r["candidates"]
                if c["video_id"] == r["gold_video_id"] and c.get("_passage")
            ),
            None,
        )
        if gold is not None:
            r["_positive"] = gold["_passage"]
        else:
            text = window_text(
                transcripts, r["gold_video_id"], float(r["gold_start"]), float(r["gold_end"]), cache
            )
            title = r.get("gold_title") or ""
            r["_positive"] = passage(title, text) if text else None


def groups(records: list[dict], negatives: int, rng: random.Random) -> list[tuple[str, list[str]]]:
    """(question, [positive, negative...]) per question that has a positive and at least one negative."""
    out = []
    for r in records:
        negs = [
            c["_passage"]
            for c in r["candidates"]
            if c["video_id"] != r["gold_video_id"] and c.get("_passage")
        ]
        if r.get("_positive") and negs:
            out.append(
                (r["question"], [r["_positive"], *rng.sample(negs, min(negatives, len(negs)))])
            )
    return out


class Reranker:
    """A Hugging Face sequence-classification cross-encoder with raw-logit scoring and listwise training."""

    def __init__(self, name: str, device: str, max_length: int):
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.torch = torch
        self.device = device
        self.max_length = max_length
        self.tokenizer = AutoTokenizer.from_pretrained(name)
        self.model = AutoModelForSequenceClassification.from_pretrained(name, num_labels=1).to(
            device
        )
        self.dtype = (
            torch.bfloat16 if device.startswith("cuda") and torch.cuda.is_bf16_supported() else None
        )

    def _logits(self, question: str | list[str], passages: list[str]):
        questions = question if isinstance(question, list) else [question] * len(passages)
        batch = self.tokenizer(
            questions,
            passages,
            padding=True,
            truncation="only_second",
            max_length=self.max_length,
            return_tensors="pt",
        ).to(self.device)
        if self.dtype is not None:
            with self.torch.autocast("cuda", dtype=self.dtype):
                return self.model(**batch).logits.float().view(-1)
        return self.model(**batch).logits.float().view(-1)

    def train(
        self,
        data: list[tuple[str, list[str]]],
        *,
        epochs: int,
        lr: float,
        accumulate: int,
        seed: int,
    ) -> None:
        from transformers import get_linear_schedule_with_warmup

        torch = self.torch
        torch.manual_seed(seed)
        self.model.train()
        steps = math.ceil(len(data) * epochs / accumulate)
        optimizer = torch.optim.AdamW(self.model.parameters(), lr=lr, weight_decay=0.01)
        schedule = get_linear_schedule_with_warmup(optimizer, int(0.1 * steps), steps)
        rng = random.Random(seed)
        started, seen, running = time.perf_counter(), 0, 0.0
        for _epoch in range(epochs):
            order = list(range(len(data)))
            rng.shuffle(order)
            for i, idx in enumerate(order, 1):
                question, passages = data[idx]
                logits = self._logits(question, passages)
                loss = torch.nn.functional.cross_entropy(
                    logits.view(1, -1), torch.zeros(1, dtype=torch.long, device=self.device)
                )
                (loss / accumulate).backward()
                running += loss.item()
                seen += 1
                if i % accumulate == 0 or i == len(order):
                    torch.nn.utils.clip_grad_norm_(self.model.parameters(), 1.0)
                    optimizer.step()
                    schedule.step()
                    optimizer.zero_grad()
                if seen % 500 == 0:
                    print(
                        f"    {seen}/{len(data) * epochs} groups, loss {running / 500:.3f}, "
                        f"{time.perf_counter() - started:.0f} s",
                        flush=True,
                    )
                    running = 0.0
        self.model.eval()

    def score(self, question: str, passages: list[str], batch_size: int = 32) -> list[float]:
        out: list[float] = []
        with self.torch.no_grad():
            for i in range(0, len(passages), batch_size):
                out += self._logits(question, passages[i : i + batch_size]).tolist()
        return out


def score_records(model: Reranker, records: list[dict], key: str) -> None:
    for r in records:
        cands = [c for c in r["candidates"] if c.get("_passage")]
        for c, s in zip(
            cands, model.score(r["question"], [c["_passage"] for c in cands]), strict=True
        ):
            c[key] = s


def strip_private(records: list[dict]) -> list[dict]:
    clean = []
    for r in records:
        r = {k: v for k, v in r.items() if not k.startswith("_")}
        r["candidates"] = [
            {k: v for k, v in c.items() if not k.startswith("_")} for c in r["candidates"]
        ]
        clean.append(r)
    return clean


def at1(records: list[dict], key: str) -> list[bool]:
    """Right video ranked first by `key` among scored candidates (search order breaks ties)."""
    out = []
    for r in records:
        scored = [c for c in r["candidates"] if key in c]
        best = max(scored, key=lambda c: (c[key], -c["rank"])) if scored else None
        out.append(best is not None and best["video_id"] == r["gold_video_id"])
    return out


def report(name: str, records: list[dict], key: str, baseline_key: str | None) -> dict:
    from development.evaluation.paired_stats import compare

    videos = [r["gold_video_id"] for r in records]
    search = [
        bool(r["candidates"])
        and min(r["candidates"], key=lambda c: c["rank"])["video_id"] == r["gold_video_id"]
        for r in records
    ]
    tuned = at1(records, key)
    line = {
        "questions": len(records),
        "search_at_1": sum(search) / len(records),
        "tuned_at_1": sum(tuned) / len(records),
        "tuned_vs_search": compare(search, tuned, videos).as_dict(),
    }
    print(
        f"  {name}: search #1 {line['search_at_1']:.1%}, fine-tuned #1 {line['tuned_at_1']:.1%}  "
        f"{compare(search, tuned, videos).line()}"
    )
    if baseline_key and all(any(baseline_key in c for c in r["candidates"]) for r in records[:20]):
        base = at1(records, baseline_key)
        line["untrained_at_1"] = sum(base) / len(records)
        line["tuned_vs_untrained"] = compare(base, tuned, videos).as_dict()
        print(
            f"  {name}: same model untrained #1 {line['untrained_at_1']:.1%}; fine-tuned vs untrained "
            f"{compare(base, tuned, videos).line()}"
        )
    return line


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--rerank-dir", type=Path, required=True, help="has train.rerank.jsonl and val.rerank.jsonl"
    )
    parser.add_argument("--transcripts", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, default=Path("data/medvidqa_video_catalog.json"))
    parser.add_argument(
        "--models", default="cross-encoder/ms-marco-MiniLM-L-6-v2,BAAI/bge-reranker-v2-m3"
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--negatives", type=int, default=15)
    parser.add_argument("--epochs", type=int, default=1)
    parser.add_argument(
        "--lr", type=float, default=None, help="default 3e-5 for MiniLM-size models, 1e-5 otherwise"
    )
    parser.add_argument("--accumulate", type=int, default=8, help="questions per optimizer step")
    parser.add_argument("--max-length", type=int, default=384)
    parser.add_argument("--folds", type=int, default=5)
    parser.add_argument(
        "--limit", type=int, default=0, help="first N train/val questions only (smoke test)"
    )
    parser.add_argument("--device", default=None)
    parser.add_argument(
        "--save-final", action="store_true", help="keep the model trained on all of train"
    )
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--download-only", action="store_true")
    args = parser.parse_args(argv)
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    if args.download_only:
        from huggingface_hub import snapshot_download

        for m in models:
            print(f"caching {m} -> {snapshot_download(m)}")
        return 0

    import numpy as np
    import torch
    from sklearn.model_selection import GroupKFold

    device = args.device or ("cuda" if torch.cuda.is_available() else "cpu")
    load = lambda p: [json.loads(line) for line in p.open(encoding="utf-8")]
    train, val = (
        load(args.rerank_dir / "train.rerank.jsonl"),
        load(args.rerank_dir / "val.rerank.jsonl"),
    )
    if args.limit:
        train, val = train[: args.limit], val[: args.limit]
    titles = {
        d["video_id"]: d["title"]
        for d in json.loads(args.catalog.read_text(encoding="utf-8"))["documents"]
    }
    for r in train + val:
        r["gold_title"] = titles.get(r["gold_video_id"], "")
    build_passages(train + val, args.transcripts)
    print(
        f"train {len(train)}, val {len(val)} questions; positives found for "
        f"{sum(bool(r.get('_positive')) for r in train)} train questions; device {device}",
        flush=True,
    )

    args.out.mkdir(parents=True, exist_ok=True)
    summary = {
        "models": {},
        "negatives": args.negatives,
        "epochs": args.epochs,
        "folds": args.folds,
    }
    folds = list(
        GroupKFold(n_splits=args.folds).split(
            train, groups=np.asarray([r["gold_video_id"] for r in train])
        )
    )
    for name in models:
        key = f"score::ft:{short(name)}"
        lr = args.lr or (3e-5 if "MiniLM" in name else 1e-5)
        print(f"\n== {name} (lr {lr})", flush=True)
        for k, (tr, te) in enumerate(folds, 1):
            print(f"  fold {k}/{len(folds)}: train {len(tr)}, score {len(te)}", flush=True)
            model = Reranker(name, device, args.max_length)
            data = groups([train[i] for i in tr], args.negatives, random.Random(args.seed + k))
            model.train(
                data, epochs=args.epochs, lr=lr, accumulate=args.accumulate, seed=args.seed + k
            )
            score_records(model, [train[i] for i in te], key)
            del model
            torch.cuda.empty_cache() if device.startswith("cuda") else None
        print("  final model on all of train -> validation", flush=True)
        model = Reranker(name, device, args.max_length)
        model.train(
            groups(train, args.negatives, random.Random(args.seed)),
            epochs=args.epochs,
            lr=lr,
            accumulate=args.accumulate,
            seed=args.seed,
        )
        score_records(model, val, key)
        if args.save_final:
            target = args.out / "models" / short(name)
            model.model.save_pretrained(target)
            model.tokenizer.save_pretrained(target)
        del model
        baseline = f"score::{name}"
        summary["models"][name] = {
            "lr": lr,
            "train_out_of_fold": report("train (out-of-fold)", train, key, baseline),
            "val": report("val", val, key, baseline),
        }
        for split, records in (("train", train), ("val", val)):
            with (args.out / f"{split}.ft.jsonl").open("w", encoding="utf-8") as fh:
                for r in strip_private(records):
                    fh.write(json.dumps(r) + "\n")
        (args.out / "summary.json").write_text(
            json.dumps(summary, indent=2) + "\n", encoding="utf-8"
        )
    print(f"\nwrote {args.out}/train.ft.jsonl, val.ft.jsonl, summary.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
