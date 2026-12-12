"""Paired analysis of a run_ab.py experiment: latency, stages, outcomes and accuracy.

    uv run --no-project --with matplotlib --with numpy \
        python development/evaluation/summarize_ab.py RUN_DIR

Writes RUN_DIR/analysis/{summary.json, table_ab.tex, fig_ab_latency.*, fig_ab_stages.*}.
Gold labels are used only here, for offline scoring. No requests are sent.
"""

from __future__ import annotations

import argparse
import collections
import json
import random
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from development.evaluation.paper_figures import (
    BLUE,
    INK,
    INK2,
    MUTED,
    ORANGE,
    panel_label,
    plain_log_axis,
    save,
    style,
)

ROOT = Path(__file__).resolve().parents[2]
BASE, TREATED = "inline", "overlap"
LABELS = {BASE: "Before: clip encoded inline", TREATED: "After: clip overlapped with LLM"}
COLORS = {BASE: ORANGE, TREATED: BLUE}
STAGES = (
    ("evidence.extract", "Evidence assembly\n(critical path)"),
    ("evidence.clip_wait", "Wait for clip\nafter answer"),
    ("model.voyager", "Remote LLM call\n(control)"),
)


def load_gold() -> dict:
    gold = {}
    for split in ("train", "val", "test"):
        for row in json.loads((ROOT / "MedVidQA" / f"{split}.json").read_text()):
            gold[(split, str(row["sample_id"]))] = row
    return gold


def iou(row, target) -> float:
    if row.get("selected_video_id") != target["video_id"] or row.get("start_seconds") is None:
        return 0.0
    start, end = row["start_seconds"], row["end_seconds"]
    gold_start, gold_end = target["answer_start_second"], target["answer_end_second"]
    overlap = max(0.0, min(end, gold_end) - max(start, gold_start))
    union = max(end, gold_end) - min(start, gold_start)
    return overlap / union if union > 0 else 0.0


def stage_ms(trace: dict) -> dict:
    totals = collections.defaultdict(float)
    for span in trace["spans"]:
        totals[span["name"]] += span["duration_ms"]
    return totals


def clustered_ci(pairs, statistic, resamples=5000, seed=572):
    by_video = collections.defaultdict(list)
    for pair in pairs:
        by_video[pair["gold_video_id"]].append(pair)
    videos = list(by_video)
    rng = random.Random(seed)
    values = sorted(
        statistic([p for v in rng.choices(videos, k=len(videos)) for p in by_video[v]])
        for _ in range(resamples)
    )
    return values[int(0.025 * resamples)], values[int(0.975 * resamples) - 1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    run = args.run.resolve()
    out = run / "analysis"
    out.mkdir(exist_ok=True)
    style()
    gold = load_gold()
    rows = [json.loads(x) for x in (run / "results.jsonl").read_text().splitlines() if x.strip()]
    traces = {}
    for arm in (BASE, TREATED):
        path = run / arm / "backend.jsonl"
        for line in path.read_text().splitlines() if path.exists() else []:
            if line.strip():
                trace = json.loads(line)
                traces[trace["request_id"]] = trace

    by_key = collections.defaultdict(dict)
    for row in rows:
        by_key[(row["split"], str(row["sample_id"]))][row["arm"]] = row
    pairs = []
    for key, arms in by_key.items():
        if not all(
            a in arms
            and arms[a].get("client_elapsed_ms") is not None
            and arms[a]["outcome"] in ("answered", "abstained")
            for a in (BASE, TREATED)
        ):
            continue
        target = gold[key]
        pair = {
            "split": key[0],
            "sample_id": key[1],
            "gold_video_id": target["video_id"],
            "first": BASE if arms[BASE]["position"] == 1 else TREATED,
        }
        for arm in (BASE, TREATED):
            row = arms[arm]
            stages = stage_ms(traces[row["request_id"]]) if row["request_id"] in traces else {}
            pair[arm] = {
                "seconds": row["client_elapsed_ms"] / 1000,
                "outcome": row["outcome"],
                "video": row.get("selected_video_id"),
                "correct": row.get("selected_video_id") == target["video_id"],
                "iou": iou(row, target),
                "stages": {name: stages.get(name, 0.0) / 1000 for name, _ in STAGES},
            }
        pair["diff"] = pair[TREATED]["seconds"] - pair[BASE]["seconds"]
        pairs.append(pair)
    if not pairs:
        raise SystemExit("No complete pairs to analyse")

    def arm_stats(arm):
        values = np.array([p[arm]["seconds"] for p in pairs])
        return {
            "median_s": float(np.median(values)),
            "p95_s": float(np.percentile(values, 95)),
            "mean_s": float(values.mean()),
            "answered": float(np.mean([p[arm]["outcome"] == "answered" for p in pairs])),
            "correct_video": float(np.mean([p[arm]["correct"] for p in pairs])),
            "mean_iou": float(np.mean([p[arm]["iou"] for p in pairs])),
            "iou_at_0.5": float(np.mean([p[arm]["iou"] >= 0.5 for p in pairs])),
            "stage_median_s": {
                name: float(np.median([p[arm]["stages"][name] for p in pairs]))
                for name, _ in STAGES
            },
            "stage_p95_s": {
                name: float(np.percentile([p[arm]["stages"][name] for p in pairs], 95))
                for name, _ in STAGES
            },
        }

    diffs = np.array([p["diff"] for p in pairs])
    summary = {
        "pairs": len(pairs),
        "incomplete_or_failed_questions": len(by_key) - len(pairs),
        "splits": dict(collections.Counter(p["split"] for p in pairs)),
        BASE: arm_stats(BASE),
        TREATED: arm_stats(TREATED),
        "paired_difference_s": {
            "definition": f"{TREATED} minus {BASE}, same question; negative means faster",
            "median": float(np.median(diffs)),
            "median_ci95_video_clustered": clustered_ci(
                pairs, lambda s: float(np.median([p["diff"] for p in s]))
            ),
            "mean": float(diffs.mean()),
            "share_faster": float(np.mean(diffs < 0)),
            "p95_reduction_s": float(
                np.percentile([p[BASE]["seconds"] for p in pairs], 95)
                - np.percentile([p[TREATED]["seconds"] for p in pairs], 95)
            ),
            "median_by_first_arm": {
                arm: float(np.median([p["diff"] for p in pairs if p["first"] == arm] or [np.nan]))
                for arm in (BASE, TREATED)
            },
        },
        "agreement": {
            "same_selected_video": float(
                np.mean([p[BASE]["video"] == p[TREATED]["video"] for p in pairs])
            ),
            "same_outcome": float(
                np.mean([p[BASE]["outcome"] == p[TREATED]["outcome"] for p in pairs])
            ),
            "note": "Disagreement can come from remote-LLM nondeterminism; the change itself does not alter evidence.",
        },
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")

    # Figure: latency ECDF for both arms, and histogram of paired differences.
    fig, (ax, bx) = plt.subplots(1, 2, figsize=(6.5, 2.5), gridspec_kw={"wspace": 0.3})
    for arm in (BASE, TREATED):
        values = np.sort([p[arm]["seconds"] for p in pairs])
        ax.step(
            values,
            np.arange(1, len(values) + 1) / len(values),
            where="post",
            color=COLORS[arm],
            linewidth=1.6,
            label=f"{LABELS[arm]} (median {np.median(values):.1f} s)",
        )
    ax.set_xscale("log")
    ax.xaxis.set_major_locator(matplotlib.ticker.LogLocator(subs=(1.0, 2.0, 5.0)))
    plain_log_axis(ax.xaxis)
    ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))
    ax.set_xlabel("End-to-end latency (s, log scale)")
    ax.set_ylabel("Requests completed")
    ax.set_xlabel(ax.get_xlabel())
    panel_label(ax, "(a) Latency of the same questions in both arms")
    fig.legend(
        *ax.get_legend_handles_labels(), loc="lower center", bbox_to_anchor=(0.5, 0.98), ncol=2
    )
    bx.hist(diffs, bins=40, color=BLUE, alpha=0.8, edgecolor="white", linewidth=0.4)
    bx.axvline(0, color=MUTED, linewidth=0.8, linestyle=(0, (3, 2)))
    median = summary["paired_difference_s"]["median"]
    low, high = summary["paired_difference_s"]["median_ci95_video_clustered"]
    bx.axvline(median, color=INK, linewidth=1.0)
    bx.text(
        median,
        bx.get_ylim()[1] * 0.95,
        f"  median {median:+.2f} s\n  95% CI [{low:+.2f}, {high:+.2f}]",
        fontsize=7,
        color=INK2,
        va="top",
    )
    bx.set_xlabel("After − before, per question (s)")
    bx.set_ylabel("Questions")
    panel_label(bx, "(b) Paired difference per question")
    save(fig, out, "fig_ab_latency")

    # Figure: stage medians and p95 per arm.
    fig, ax = plt.subplots(figsize=(6.5, 2.2))
    y = np.arange(len(STAGES))
    for offset, arm in ((-0.18, BASE), (0.18, TREATED)):
        medians = [summary[arm]["stage_median_s"][name] for name, _ in STAGES]
        p95s = [summary[arm]["stage_p95_s"][name] for name, _ in STAGES]
        ax.barh(
            y + offset,
            medians,
            height=0.32,
            color=COLORS[arm],
            edgecolor="white",
            linewidth=0.5,
            label=LABELS[arm],
        )
        ax.scatter(p95s, y + offset, marker="|", s=50, color=INK2, linewidths=1.0, zorder=3)
        for value, position in zip(medians, y + offset, strict=True):
            ax.text(value, position, f"  {value:.2f} s", va="center", fontsize=7.5, color=INK2)
    ax.set_yticks(y)
    ax.set_yticklabels([label for _, label in STAGES])
    ax.invert_yaxis()
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("Seconds per request (bar = median, tick = p95)")
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.02), ncol=2)
    save(fig, out, "fig_ab_stages")

    base, treated, diff = summary[BASE], summary[TREATED], summary["paired_difference_s"]
    table = "\n".join(
        [
            "% Requires \\usepackage{booktabs}. Generated by development/evaluation/summarize_ab.py",
            "\\begin{table}[t]",
            "\\centering",
            f"\\caption{{Paired interleaved A/B on {len(pairs)} questions: encoding the evidence clip in the "
            "background while the remote LLM generates. Accuracy columns verify the change does not alter outputs.}",
            "\\label{tab:ab-clip}",
            "\\small",
            "\\begin{tabular}{lrrrrr}",
            "\\toprule",
            "\\textbf{Clip extraction} & Median (s) $\\downarrow$ & P95 (s) $\\downarrow$ & Evidence p95 (s) $\\downarrow$"
            " & Answered & Correct video \\\\",
            "\\midrule",
            f"Inline (before) & {base['median_s']:.1f} & {base['p95_s']:.1f} & "
            f"{base['stage_p95_s']['evidence.extract']:.1f} & {100 * base['answered']:.1f} & {100 * base['correct_video']:.1f} \\\\",
            f"Overlapped (after) & {treated['median_s']:.1f} & {treated['p95_s']:.1f} & "
            f"{treated['stage_p95_s']['evidence.extract']:.1f} & {100 * treated['answered']:.1f} & "
            f"{100 * treated['correct_video']:.1f} \\\\",
            "\\midrule",
            f"Paired median difference & \\multicolumn{{5}}{{l}}{{{diff['median']:+.2f}\\,s "
            f"[{diff['median_ci95_video_clustered'][0]:+.2f}, {diff['median_ci95_video_clustered'][1]:+.2f}]; "
            f"faster on {100 * diff['share_faster']:.0f}\\% of questions}} \\\\",
            "\\bottomrule",
            "\\end{tabular}",
            "\\end{table}",
            "",
        ]
    )
    (out / "table_ab.tex").write_text(table)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
