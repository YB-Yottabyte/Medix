"""Rebuild the README's results tables from the released selection features, in one command.

    uv run --group research python -m development.evaluation.reproduce_tables

The feature files (one record per MedVidQA question: its top 30 candidate videos with search, transcript
window and reranker scores; train reranker scores are out of fold) are downloaded from the Hugging Face
dataset below, or read from --data if you already have them. Nothing here calls a language model or needs
a GPU. It recomputes:

  1. Selection accuracy: first search result, fine-tuned reranker alone, selector v1 and v2.
  2. The confidence gate: Learn-then-Test threshold on train, coverage and accuracy on train and val.
  3. The selector ablations (pass --skip-ablations to leave out this slower step).

The BM25 row needs the video transcripts, which are not redistributed, so it is read from the frozen
result in the dataset (development/evaluation/bm25_baseline.py rebuilds it from a local transcript cache).
Each number is checked against the value reported in the README; the command fails if any differs.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from development.evaluation.gate_guarantee import at, ltt_threshold, read
from development.evaluation.learn_selector import (
    dataset,
    load,
    make_model,
    out_of_fold,
    picks,
    reranker_key,
)

DATASET = "sairithwik/medix-selection-features"
FINE_TUNED = "ft:ms-marco-MiniLM-L-6-v2"
STOCK = "cross-encoder/ms-marco-MiniLM-L-6-v2"
POOL = 20
ALPHA = DELTA = 0.1

# (train %, validation %) as reported in README.md
EXPECTED_SELECTION = {
    "Search, first result": (52.7, 56.6),
    "BM25 (title + transcript), first result": (55.6, 57.9),
    "Fine-tuned reranker on its own": (55.9, 56.6),
    "Selector with stock reranker (v1)": (56.6, 58.6),
    "Selector with fine-tuned reranker (v2)": (61.3, 65.5),
}
EXPECTED_GATE = {"train": (29.1, 91.8), "val": (35.2, 92.2)}  # (coverage %, accuracy %)
EXPECTED_ABLATIONS = {
    "Full selector (v2)": (61.3, 65.5),
    "- relative features (gaps, z-scores)": (59.9, 62.8),
    "- reranker (pool and features by search only)": (52.8, 59.3),
    "- rank and fusion features": (60.3, 65.5),
    "pool 10": (61.4, 64.8),
    "pool 30": (61.4, 64.8),
    "stock MiniLM reranker (not fine-tuned)": (56.6, 58.6),
    "bge-m3 reranker, fine-tuned": (61.3, 65.5),
    "25% of training questions (3 draws)": (61.3, 64.8),
    "50% of training questions (3 draws)": (61.0, 64.8),
}


def fetch(data: Path | None, revision: str | None) -> Path:
    if data is not None:
        return data.expanduser()
    from huggingface_hub import snapshot_download

    return Path(snapshot_download(DATASET, repo_type="dataset", revision=revision))


def pct(right: list[bool]) -> float:
    return round(100 * float(np.mean(right)), 1)


def first_search(records: list[dict]) -> list[bool]:
    return [
        min(r["candidates"], key=lambda c: c["rank"])["video_id"] == r["gold_video_id"]
        for r in records
    ]


def reranker_alone(records: list[dict], key: str) -> list[bool]:
    return [
        max((c for c in r["candidates"] if key in c), key=lambda c: c[key])["video_id"]
        == r["gold_video_id"]
        for r in records
    ]


def selector(train: list[dict], val: list[dict], key: str) -> tuple[list[bool], list[bool]]:
    oof = out_of_fold(train, key, "logistic", POOL)
    model = make_model("logistic").fit(*dataset(train, key, POOL))
    chosen = picks(model, val, key, POOL)
    return oof, [p == r["gold_video_id"] for p, r in zip(chosen, val, strict=True)]


def gate(train_path: Path, val_path: Path, work: Path) -> dict:
    """The selector v2's out-of-fold top-5 lists, then the Learn-then-Test threshold on train."""
    subprocess.run(
        [
            sys.executable,
            "-m",
            "development.evaluation.llm_picker",
            "prepare",
            "--train",
            str(train_path),
            "--val",
            str(val_path),
            "--reranker",
            FINE_TUNED,
            "--out",
            str(work),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    tr_c, tr_r = read(work / "train.top5.jsonl")
    va_c, va_r = read(work / "val.top5.jsonl")
    tau = ltt_threshold(tr_c, tr_r, ALPHA, DELTA)
    return {"tau": tau, "train": at(tr_c, tr_r, tau), "val": at(va_c, va_r, tau)}


def ablations(train_path: Path, val_path: Path, work: Path) -> dict:
    subprocess.run(
        [
            sys.executable,
            "-m",
            "development.evaluation.selector_ablations",
            "--train",
            str(train_path),
            "--eval",
            str(val_path),
            "--out",
            str(work),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    return json.loads((work / "ablations.json").read_text())


def table(title: str, header: tuple[str, str, str], rows: dict, expected: dict) -> int:
    print(f"\n{title}\n")
    print(f"| {header[0]} | {header[1]} | {header[2]} | matches README |")
    print("|---|---:|---:|:---:|")
    mismatches = 0
    for name, got in rows.items():
        ok = tuple(got) == expected[name]
        mismatches += not ok
        note = "yes" if ok else f"no (README: {expected[name][0]} / {expected[name][1]})"
        print(f"| {name} | {got[0]} | {got[1]} | {note} |")
    return mismatches


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--data", type=Path, help="folder with train.jsonl, val.jsonl and frozen/")
    parser.add_argument("--revision", help="dataset revision (tag or commit) to download")
    parser.add_argument("--skip-ablations", action="store_true")
    parser.add_argument(
        "--out", type=Path, default=Path("development/evaluation/results/reproduce_tables")
    )
    args = parser.parse_args(argv)

    data = fetch(args.data, args.revision)
    train_path, val_path = data / "train.jsonl", data / "val.jsonl"
    train, val = load(train_path), load(val_path)
    print(f"{len(train)} train and {len(val)} validation questions from {data}")
    ft, stock = reranker_key(train, FINE_TUNED), reranker_key(train, STOCK)
    bm25 = json.loads((data / "frozen" / "bm25.json").read_text())

    v1_train, v1_val = selector(train, val, stock)
    v2_train, v2_val = selector(train, val, ft)
    selection = {
        "Search, first result": (pct(first_search(train)), pct(first_search(val))),
        "BM25 (title + transcript), first result": (
            bm25["train"]["library_first"],
            bm25["val"]["library_first"],
        ),
        "Fine-tuned reranker on its own": (
            pct(reranker_alone(train, ft)),
            pct(reranker_alone(val, ft)),
        ),
        "Selector with stock reranker (v1)": (pct(v1_train), pct(v1_val)),
        "Selector with fine-tuned reranker (v2)": (pct(v2_train), pct(v2_val)),
    }
    mismatches = table(
        "Selection accuracy (%): chosen video is the reference video (BM25 row read from frozen result)",
        ("Method", "Train", "Validation"),
        selection,
        EXPECTED_SELECTION,
    )

    with tempfile.TemporaryDirectory() as tmp:
        g = gate(train_path, val_path, Path(tmp))
    gate_rows = {split: (g[split]["coverage"], g[split]["accuracy"]) for split in ("train", "val")}
    mismatches += table(
        f"Confidence gate (tau = {g['tau']:.4f}, alpha = delta = {ALPHA})",
        ("Questions", "Confident (%)", "Right when confident (%)"),
        gate_rows,
        EXPECTED_GATE,
    )

    result = {"selection": selection, "gate": g}
    if not args.skip_ablations:
        with tempfile.TemporaryDirectory() as tmp:
            abl = ablations(train_path, val_path, Path(tmp))
        abl_rows = {name: (v["train_oof"], v["val"]) for name, v in abl.items()}
        mismatches += table(
            "Selector ablations (%)",
            ("Variant", "Train", "Validation"),
            abl_rows,
            EXPECTED_ABLATIONS,
        )
        result["ablations"] = abl

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "tables.json").write_text(json.dumps(result, indent=1) + "\n")
    print(f"\nwrote {args.out / 'tables.json'}")
    if mismatches:
        print(f"{mismatches} number(s) differ from the README")
        return 1
    print("all numbers match the README")
    return 0


if __name__ == "__main__":
    sys.exit(main())
