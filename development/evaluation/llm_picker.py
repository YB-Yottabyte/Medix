"""Can an LLM pick the right video from the learned selector's top 5?

The right video is usually close: on train it is in the learned selector's top 5 for 83% of questions
but picked first for only 57%. Misses are often near-misses (hip vs knee, Heimlich on yourself vs on
someone else) that a small cross-encoder misses but an LLM reading the transcripts may catch.

Three steps, so the slow LLM part runs on Sol and everything with labels stays local:

    # 1. local: the learned selector's top K per question (train is out-of-fold, so the selector
    #    never saw that question's video; val uses a selector trained on all of train)
    uv run python -m development.evaluation.llm_picker prepare \
        --train ~/Downloads/rerank-v1/train.rerank.jsonl --val ~/Downloads/rerank-v1/val.rerank.jsonl \
        --out development/evaluation/results/llm_picker_v1

    # 2. Sol: ask the LLM (development/evaluation/llm_picker.sbatch). The prompt never contains the
    #    gold video; question, titles and transcript windows only.
    python -m development.evaluation.llm_picker run --input .../val.top5.jsonl \
        --transcripts <transcript_cache> --url http://127.0.0.1:11434 --model qwen3.6:27b --out .../val.llm.jsonl

    # 3. local: LLM pick vs the learned selector's pick on the same questions, with the paired verdict
    uv run python -m development.evaluation.llm_picker score \
        --input .../train.top5.jsonl --results .../train.llm.jsonl

The LLM may answer NONE. Then the learned selector's pick is kept, and NONE is reported separately as
a possible "not sure" signal for the confidence gate.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LETTERS = "ABCDEFGHIJ"
EXCERPT_WORDS = 220
PROMPT_VERSION = "picker-v1"
SYSTEM = (
    "You help a caregiver find an instructional video. You are given a medical how-to question and "
    "several video clips (title and transcript of the clip). Choose the clip that best shows how to do "
    "exactly what the question asks. Check the details: the body part and side, who it is done on "
    "(yourself or another person), the age group, and the specific technique or exercise named. "
    "A clip that only talks about the topic without showing the steps is a worse match."
)


# ---------------------------------------------------------------- prepare (local, has labels)


def prepare(args: argparse.Namespace) -> int:
    import numpy as np
    from sklearn.model_selection import GroupKFold

    from backend.selection.features import features, fusion_pool
    from development.evaluation.learn_selector import (
        candidates,
        dataset,
        load,
        make_model,
        reranker_key,
    )

    train = load(args.train)
    key = reranker_key(train, args.reranker)

    def ranked(model, record):
        pool = fusion_pool(candidates(record, key), args.pool)
        if not pool:
            return []
        probs = model.predict_proba(features(pool))[:, 1]
        by_id = {c["video_id"]: c for c in record["candidates"]}
        order = np.argsort(-probs, kind="stable")
        return [
            {**_candidate(by_id[pool[j]["video_id"]]), "selector_prob": round(float(probs[j]), 4)}
            for j in order
        ]

    def row(record, cands):
        return {
            "sample_id": record["sample_id"],
            "question": record["question"],
            "gold_video_id": record["gold_video_id"],  # used by `score` only, never sent to the LLM
            "selector_pick": cands[0]["video_id"] if cands else None,
            "candidates": cands[: args.k],
        }

    args.out.mkdir(parents=True, exist_ok=True)
    groups = np.asarray([r["gold_video_id"] for r in train])
    rows: list[dict | None] = [None] * len(train)
    for tr, te in GroupKFold(n_splits=5).split(train, groups=groups):
        model = make_model("logistic").fit(*dataset([train[i] for i in tr], key, args.pool))
        for i in te:
            rows[i] = row(train[i], ranked(model, train[i]))
    _write(args.out / f"train.top{args.k}.jsonl", rows)
    _report("train", rows)

    if args.val:
        model = make_model("logistic").fit(*dataset(train, key, args.pool))
        val_rows = [row(r, ranked(model, r)) for r in load(args.val)]
        _write(args.out / f"val.top{args.k}.jsonl", val_rows)
        _report("val", val_rows)
    return 0


def _candidate(c: dict) -> dict:
    return {
        "video_id": c["video_id"],
        "title": c["title"],
        "window_start": c["window_start"],
        "window_end": c["window_end"],
    }


def _write(path: Path, rows) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


def _report(name: str, rows: list[dict]) -> None:
    n = len(rows)
    first = sum(r["selector_pick"] == r["gold_video_id"] for r in rows)
    in_k = sum(any(c["video_id"] == r["gold_video_id"] for c in r["candidates"]) for r in rows)
    print(
        f"{name}: {n} questions; selector right {first / n:.1%}; right video in the top "
        f"{len(rows[0]['candidates'])} {in_k / n:.1%} (best an LLM picker can do)"
    )


# ---------------------------------------------------------------- run (Sol, no labels used)


def excerpt(transcripts: Path, video_id: str, start: float, end: float) -> str:
    path = transcripts / f"{video_id}.json"
    if not path.is_file():
        return "(no transcript)"
    cues = json.loads(path.read_text(encoding="utf-8"))
    words = " ".join(str(c["text"]) for c in cues if start - 1 <= float(c["start"]) <= end).split()
    if not words:
        return "(no speech in this part)"
    return " ".join(words[:EXCERPT_WORDS]) + (" ..." if len(words) > EXCERPT_WORDS else "")


def build_prompt(record: dict, transcripts: Path, seed: int) -> tuple[str, list[str]]:
    """The prompt and the video id behind each letter. Order is shuffled per question to avoid a
    bias towards the first clip (the selector's favourite)."""
    cands = list(record["candidates"])
    random.Random(f"{seed}:{record['sample_id']}").shuffle(cands)
    blocks = []
    for letter, c in zip(LETTERS, cands, strict=False):
        start, end = float(c["window_start"]), float(c["window_end"])
        blocks.append(
            f"[{letter}] Title: {c['title']}\nTranscript ({_mmss(start)}-{_mmss(end)}): "
            f"{excerpt(transcripts, c['video_id'], start, end)}"
        )
    letters = LETTERS[: len(blocks)]
    prompt = (
        f"Question: {record['question']}\n\nClips:\n\n"
        + "\n\n".join(blocks)
        + f"\n\nWhich clip best shows how to do exactly what the question asks? Answer with one letter "
        f"({', '.join(letters)}), or NONE if no clip shows it. Reply with the answer only."
    )
    return prompt, [c["video_id"] for c in cands[: len(blocks)]]


def _mmss(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 60}:{s % 60:02d}"


def parse_choice(text: str, n: int) -> str | None:
    """'C' -> 'C'; 'NONE' -> 'NONE'; anything unreadable -> None."""
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip().upper()
    if re.match(r"^\W*NONE\b", cleaned):
        return "NONE"
    m = re.match(r"^\W*(?:CLIP\s*)?([A-J])\b", cleaned)
    if m and LETTERS.index(m.group(1)) < n:
        return m.group(1)
    return None


def ask_ollama(url: str, model: str, prompt: str, timeout: float, think: bool = False) -> str:
    # With reasoning on, the model thinks first (Ollama returns that separately); the reply is the letter.
    return ollama_chat(
        url,
        model,
        [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
        timeout=timeout,
        num_predict=4096 if think else 8,
        think=think,
    )


def ollama_chat(
    url: str,
    model: str,
    messages: list[dict],
    *,
    timeout: float,
    num_predict: int,
    think: bool = False,
) -> str:
    """One non-streaming, deterministic Ollama chat call; returns the reply text (not the reasoning)."""
    body = {
        "model": model,
        "stream": False,
        "think": think,
        "messages": messages,
        "options": {
            "temperature": 0,
            "num_predict": num_predict,
            "num_ctx": 16384 if think else 8192,
            "seed": 0,
        },
    }
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"--url must start with http:// or https://, got {url!r}")
    request = urllib.request.Request(
        f"{url.rstrip('/')}/api/chat",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())["message"]["content"]


def run(args: argparse.Namespace) -> int:
    records = [json.loads(line) for line in args.input.open(encoding="utf-8")]
    if args.limit:
        records = records[: args.limit]
    done = set()
    if args.out.exists():
        done = {json.loads(line)["sample_id"] for line in args.out.open(encoding="utf-8")}
    todo = [r for r in records if r["sample_id"] not in done and r["candidates"]]
    print(
        f"{len(records)} questions, {len(done)} already done, {len(todo)} to ask {args.model}",
        flush=True,
    )

    def one(record: dict) -> dict:
        prompt, ids = build_prompt(record, args.transcripts, args.seed)
        started = time.perf_counter()
        raw, error = "", None
        for attempt in range(3):
            try:
                raw = ask_ollama(args.url, args.model, prompt, args.timeout, think=args.think)
                error = None
                break
            except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as exc:
                error = f"{type(exc).__name__}: {exc}"
                time.sleep(2 * (attempt + 1))
        choice = parse_choice(raw, len(ids)) if error is None else None
        return {
            "sample_id": record["sample_id"],
            "model": args.model,
            "think": args.think,
            "prompt_version": PROMPT_VERSION,
            "order": ids,
            "raw": raw[:200],
            "choice": choice,
            "llm_pick": ids[LETTERS.index(choice)] if choice and choice != "NONE" else None,
            "error": error,
            "seconds": round(time.perf_counter() - started, 2),
        }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    with args.out.open("a", encoding="utf-8") as fh, ThreadPoolExecutor(args.workers) as pool:
        for n, result in enumerate(pool.map(one, todo), 1):
            fh.write(json.dumps(result) + "\n")
            fh.flush()
            if n % 25 == 0 or n == len(todo):
                rate = (time.perf_counter() - started) / n
                print(
                    f"  {n}/{len(todo)}  {rate:.1f} s/question, ~{rate * (len(todo) - n) / 60:.0f} min left",
                    flush=True,
                )
    return 0


# ---------------------------------------------------------------- score (local, uses labels)


def score(args: argparse.Namespace) -> int:
    from collections import Counter

    from development.evaluation.paired_stats import compare

    records = {r["sample_id"]: r for r in map(json.loads, args.input.open(encoding="utf-8"))}
    results = {r["sample_id"]: r for r in map(json.loads, args.results.open(encoding="utf-8"))}
    ids = [s for s in records if s in results]
    if not ids:
        raise SystemExit("no overlapping questions between --input and --results")
    rec = [records[s] for s in ids]
    res = [results[s] for s in ids]
    gold = [r["gold_video_id"] for r in rec]
    selector = [r["selector_pick"] == g for r, g in zip(rec, gold, strict=True)]
    final = [
        (x["llm_pick"] or r["selector_pick"]) == g for r, x, g in zip(rec, res, gold, strict=True)
    ]
    ceiling = [
        any(c["video_id"] == g for c in r["candidates"]) for r, g in zip(rec, gold, strict=True)
    ]
    n = len(ids)
    choices = Counter(
        x["choice"] if x["choice"] else ("error" if x["error"] else "unreadable") for x in res
    )

    mode = "reasoning on" if res[0].get("think") else "reasoning off"
    print(
        f"{n} questions ({res[0]['model']}, {mode}, {res[0]['prompt_version']}); right video in the top "
        f"{len(rec[0]['candidates'])}: {sum(ceiling) / n:.1%}"
    )
    print(f"  learned selector alone:        {sum(selector) / n:.1%}")
    print(f"  LLM picks (selector if NONE):  {sum(final) / n:.1%}")
    print(f"  verdict: {compare(selector, final, gold).line()}")
    letters = {k: v for k, v in choices.items() if k in LETTERS}
    print(f"\nanswers: {dict(sorted(choices.items()))}")
    print(
        f"  letter spread (should be roughly even after shuffling): {dict(sorted(letters.items()))}"
    )

    agree = [
        i for i, x in enumerate(res) if x["llm_pick"] and x["llm_pick"] == rec[i]["selector_pick"]
    ]
    differ = [
        i for i, x in enumerate(res) if x["llm_pick"] and x["llm_pick"] != rec[i]["selector_pick"]
    ]
    none = [i for i, x in enumerate(res) if x["choice"] == "NONE"]
    for name, group in (
        ("LLM agrees with selector", agree),
        ("LLM picks a different video", differ),
        ("LLM says NONE", none),
    ):
        if group:
            print(f"\n{name}: {len(group)} ({len(group) / n:.0%})")
            print(
                f"  selector right {sum(selector[i] for i in group) / len(group):.1%}, "
                f"final right {sum(final[i] for i in group) / len(group):.1%}"
            )
    secs = sorted(x["seconds"] for x in res)
    print(f"\nLLM time per question: median {secs[len(secs) // 2]:.1f} s")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare", help="local: the learned selector's top K per question")
    p.add_argument("--train", type=Path, required=True)
    p.add_argument("--val", type=Path)
    p.add_argument("--k", type=int, default=5)
    p.add_argument("--pool", type=int, default=20)
    p.add_argument(
        "--reranker",
        default="cross-encoder/ms-marco-MiniLM-L-6-v2",
        help="substring of the saved reranker score, e.g. ft:ms-marco for the fine-tuned one",
    )
    p.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("run", help="Sol: ask the LLM to pick")
    r.add_argument("--input", type=Path, required=True)
    r.add_argument("--transcripts", type=Path, required=True)
    r.add_argument("--url", default="http://127.0.0.1:11434")
    r.add_argument("--model", default="qwen3.6:27b")
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--workers", type=int, default=4)
    r.add_argument("--timeout", type=float, default=180)
    r.add_argument("--limit", type=int, default=0, help="only the first N questions (smoke test)")
    r.add_argument("--seed", type=int, default=0)
    r.add_argument(
        "--think", action="store_true", help="let the model reason before answering (slower)"
    )
    s = sub.add_parser("score", help="local: LLM vs learned selector, paired")
    s.add_argument("--input", type=Path, required=True)
    s.add_argument("--results", type=Path, required=True)
    args = parser.parse_args(argv)
    for name in ("train", "val", "input", "results"):
        if getattr(args, name, None) is not None:
            setattr(args, name, getattr(args, name).expanduser())
    return {"prepare": prepare, "run": run, "score": score}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
