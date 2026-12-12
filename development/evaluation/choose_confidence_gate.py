"""Choose the confidence gate: below what selector confidence should Medix say "not sure"?

The learned selector gives each pick a probability. Answering only above a cutoff trades coverage (how
many questions get a video) for accuracy (how often that video is the right one). The cutoff is chosen
on train, where the probabilities are out-of-fold (llm_picker prepare), as the lowest cutoff whose
answered questions reach the target accuracy. Validation is then checked once, never used to choose.

    uv run python -m development.evaluation.choose_confidence_gate \
        --train development/evaluation/results/llm_picker_v1/train.top5.jsonl \
        --val development/evaluation/results/llm_picker_v1/val.top5.jsonl \
        --target 0.9 --write backend/selection/source_selector_v1.json
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np


def load(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """(top probability, right?) per question; questions with no candidate count as unanswered and wrong."""
    rows = [json.loads(line) for line in path.expanduser().open(encoding="utf-8")]
    prob = np.array([r["candidates"][0]["selector_prob"] if r["candidates"] else 0.0 for r in rows])
    right = np.array([r["selector_pick"] == r["gold_video_id"] for r in rows])
    return prob, right


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (math.nan, math.nan)
    p = k / n
    centre, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((centre - half) / (1 + z * z / n), (centre + half) / (1 + z * z / n))


def at(threshold: float, prob: np.ndarray, right: np.ndarray) -> dict:
    answered = prob >= threshold
    n, k = int(answered.sum()), int(right[answered].sum())
    lo, hi = wilson(k, n)
    return {
        "questions": len(prob),
        "answered": n,
        "coverage": round(n / len(prob), 4),
        "accuracy": round(k / n, 4) if n else None,
        "accuracy_ci95": [round(lo, 4), round(hi, 4)],
    }


def choose(prob: np.ndarray, right: np.ndarray, target: float, min_answered: int = 50) -> float:
    """Lowest cutoff whose answered questions are right at least `target` of the time."""
    order = np.argsort(-prob, kind="stable")
    accuracy = np.cumsum(right[order]) / np.arange(1, len(order) + 1)
    ok = [i for i in range(min_answered - 1, len(order)) if accuracy[i] >= target]
    if not ok:
        raise SystemExit(
            f"no cutoff reaches {target:.0%} with at least {min_answered} answered questions"
        )
    return float(prob[order[max(ok)]])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--train", type=Path, required=True, help="llm_picker prepare output (out-of-fold)"
    )
    parser.add_argument("--val", type=Path, required=True)
    parser.add_argument(
        "--target", type=float, default=0.9, help="accuracy wanted on answered questions"
    )
    parser.add_argument("--write", type=Path, help="store the gate in this selector JSON")
    args = parser.parse_args(argv)
    train, val = load(args.train), load(args.val)

    print("cutoff   train: answered  right      val: answered  right")
    for t in (0.9, 0.95, 0.97, 0.98, 0.985, 0.99, 0.995):
        a, b = at(t, *train), at(t, *val)
        print(
            f"  {t:.3f}  {a['coverage']:13.0%}  {a['accuracy'] or 0:5.1%}   {b['coverage']:13.0%}  "
            f"{b['accuracy'] or 0:5.1%}"
        )

    threshold = choose(*train, args.target)
    gate = {
        "threshold": round(threshold, 4),
        "target_accuracy": args.target,
        "signal": "top selector probability",
        "chosen_on": "train, out-of-fold",
        "train": at(threshold, *train),
        "val": at(threshold, *val),
    }
    print(f"\ncutoff for {args.target:.0%} on train: {threshold:.4f}")
    for split in ("train", "val"):
        g = gate[split]
        lo, hi = g["accuracy_ci95"]
        print(
            f"  {split:5s}: answers {g['coverage']:.0%} of questions ({g['answered']}/{g['questions']}), "
            f"right {g['accuracy']:.1%} (95% CI {lo:.1%} - {hi:.1%})"
        )
    if args.write:
        data = json.loads(args.write.read_text(encoding="utf-8"))
        data["confidence_gate"] = gate
        args.write.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"stored in {args.write}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
