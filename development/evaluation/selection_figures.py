"""Paper figures for source selection: "found vs chosen" and risk-coverage of the source gate.

Inputs are saved outputs only (no models are run):
  --selection  selection replay folder ({train,val}.candidates.jsonl: top 5 per question with rule scores)
  --selector   learned selector v2 outputs ({train,val}.top5.jsonl; train is out of fold)
Outputs fig8_found_vs_chosen and fig9_risk_coverage (.pdf/.png) and a JSON of every plotted number.

    uv run --no-sync python -m development.evaluation.selection_figures \
        --selection ~/Downloads/selection-v1 --selector development/evaluation/results/selector_v2 \
        --out development/paper/chil2027/figures
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from development.evaluation.paper_figures import (
    BLUE,
    CYAN,
    GREY,
    INK,
    INK2,
    ORANGE,
    save,
    style,
)

# Search recall@k from the full top-30 replay (measure_recall.py); reported in the paper's Table 2.
RECALL = {"val": {5: 76.6, 30: 92.4}, "train": {5: 77.7, 30: 91.3}}
GATE = 0.9928  # Learn-then-Test, alpha=0.10, delta=0.10 (gate_guarantee.py)


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.open()]


def rule_scores(
    rows: list[dict], weight: float, moment_key: str
) -> list[tuple[float, float, bool]]:
    """(top score, margin over the runner-up, right?); the margin is the stronger confidence for a rule for a fixed search/moment rule."""
    out = []
    for r in rows:
        scores = sorted(
            (
                (weight * c["retrieval_confidence"] + (1 - weight) * c[moment_key], c["video_id"])
                for c in r["candidates"]
            ),
            reverse=True,
        )
        margin = scores[0][0] - scores[1][0] if len(scores) > 1 else scores[0][0]
        out.append((scores[0][0], margin, scores[0][1] == r["gold_video_id"]))
    return out


def risk_coverage(
    confidence: np.ndarray, right: np.ndarray
) -> tuple[np.ndarray, np.ndarray, float]:
    """Accuracy when answering at every coverage, answering the most confident questions first; AURC on risk."""
    order = np.argsort(-confidence, kind="stable")
    hits = np.cumsum(right[order])
    n = np.arange(1, len(right) + 1)
    accuracy = hits / n
    return n / len(right), accuracy, float(np.mean(1 - accuracy))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--selector", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    style()
    numbers: dict = {}

    data = {}
    for split in ("val", "train"):
        replay = read(args.selection / f"{split}.candidates.jsonl")
        selector = read(args.selector / f"{split}.top5.jsonl")
        sel_conf = np.array([max(c["selector_prob"] for c in r["candidates"]) for r in selector])
        sel_right = np.array([r["selector_pick"] == r["gold_video_id"] for r in selector])
        original = rule_scores(replay, 0.5, "moment_score")
        new = rule_scores(replay, 0.8, "text_score")
        search_right = np.mean(
            [
                max(r["candidates"], key=lambda c: c["retrieval_confidence"])["video_id"]
                == r["gold_video_id"]
                for r in replay
            ]
        )
        data[split] = {"selector": (sel_conf, sel_right), "original": original, "new": new}
        numbers[split] = {
            "questions": len(replay),
            "in_top30": RECALL[split][30],
            "in_top5": RECALL[split][5],
            "search_first": round(100 * search_right, 1),
            "original_rule": round(100 * np.mean([x[2] for x in original]), 1),
            "new_rule": round(100 * np.mean([x[2] for x in new]), 1),
            "selector_v2": round(100 * sel_right.mean(), 1),
        }

    # ---- Figure 8: found vs chosen
    rows = [
        ("In search top 30", "in_top30"),
        ("In search top 5", "in_top5"),
        ("Search, first result", "search_first"),
        ("Original rule (50/50)", "original_rule"),
        ("New rule (80/20)", "new_rule"),
        ("Learned selector", "selector_v2"),
    ]
    fig, ax = plt.subplots(figsize=(3.3, 2.35))
    y = np.arange(len(rows))[::-1].astype(float)
    h = 0.36
    for offset, split, color, label in (
        (h / 2, "val", BLUE, "Validation"),
        (-h / 2, "train", ORANGE, "Train (out of fold)"),
    ):
        values = [numbers[split][key] for _name, key in rows]
        ax.barh(
            y + offset,
            values,
            height=h * 0.92,
            color=color,
            alpha=0.85,
            label=label,
            edgecolor="white",
            linewidth=0.5,
        )
        for yi, v in zip(y + offset, values, strict=False):
            ax.text(v + 0.8, yi, f"{v:.1f}", va="center", fontsize=6.5, color=INK2)
    ax.axhspan(y[1] - 0.5, y[0] + 0.5, color="#f2f2f2", zorder=0, linewidth=0)
    ax.set_yticks(y)
    ax.set_yticklabels([name for name, _k in rows])
    ax.set_xlim(0, 104)
    ax.set_xlabel("Questions with the reference video (%)")
    ax.grid(axis="y", visible=False)
    ax.legend(loc="lower center", bbox_to_anchor=(0.42, 1.0), ncol=2)
    save(fig, args.out, "fig8_found_vs_chosen")

    # ---- Figure 9: risk-coverage, accuracy when answering vs coverage
    fig, axes = plt.subplots(1, 2, figsize=(6.6, 2.3), sharey=True, gridspec_kw={"wspace": 0.08})
    curves = (
        ("selector", "Learned selector (top probability)", BLUE, "-"),
        ("new", "New rule (score margin)", ORANGE, "--"),
        ("original", "Original rule (score margin)", CYAN, ":"),
    )
    for ax, split, title in (
        (axes[0], "train", "Train (out of fold)"),
        (axes[1], "val", "Validation"),
    ):
        numbers[split]["aurc"] = {}
        for key, label, color, dash in curves:
            if key == "selector":
                conf, right = data[split]["selector"]
            else:
                conf = np.array([x[1] for x in data[split][key]])
                right = np.array([x[2] for x in data[split][key]])
            cov, acc, aurc = risk_coverage(conf, right.astype(float))
            numbers[split]["aurc"][key] = round(aurc, 3)
            # The top score is the weaker confidence for a rule; record its AURC too.
            if key != "selector":
                top = np.array([x[0] for x in data[split][key]])
                numbers[split]["aurc"][key + "_top_score"] = round(
                    risk_coverage(top, right.astype(float))[2], 3
                )
            start = max(1, int(0.03 * len(cov)))  # skip the noisy first few questions
            ax.plot(
                100 * cov[start:],
                100 * acc[start:],
                color=color,
                linestyle=dash,
                linewidth=1.3,
                label=f"{label}",
            )
        conf, right = data[split]["selector"]
        answered = conf >= GATE
        gx, gy = 100 * answered.mean(), 100 * right[answered].mean()
        numbers[split]["gate"] = {"coverage": round(gx, 1), "accuracy": round(gy, 1)}
        ax.plot(
            gx,
            gy,
            "o",
            color=BLUE,
            markersize=5,
            markeredgecolor="white",
            markeredgewidth=0.8,
            zorder=4,
        )
        ax.annotate(
            f"gate: {gx:.0f}% answered,\n{gy:.0f}% right",
            xy=(gx, gy),
            xytext=(gx + 8, gy + 4),
            fontsize=6.5,
            color=INK,
            arrowprops={"arrowstyle": "-", "color": GREY, "linewidth": 0.6},
        )
        ax.axhline(90, color=GREY, linewidth=0.6, linestyle="-", zorder=1)
        ax.set_title(title)
        ax.set_xlim(0, 100)
        ax.set_ylim(40, 101)
        ax.set_xlabel("Coverage: questions answered (%)")
    axes[0].set_ylabel("Right video when\nanswering (%)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles, labels, loc="lower center", bbox_to_anchor=(0.5, 0.98), ncol=3, frameon=False
    )
    save(fig, args.out, "fig9_risk_coverage")

    (args.out / "selection_figures.json").write_text(json.dumps(numbers, indent=2))
    print(json.dumps(numbers, indent=2))


if __name__ == "__main__":
    main()
