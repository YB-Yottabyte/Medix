"""Paper figures and tables for a completed Medix dataset run.

Reads saved outputs only (results.jsonl, backend.jsonl, protocol.json) plus the
MedVidQA gold labels. Sends no requests and calls no models.

    uv run --no-project --with matplotlib --with numpy \
        python development/evaluation/paper_figures.py RUN_DIR --out OUT_DIR

Gold labels are used only for offline scoring, never as pipeline input.
"""

from __future__ import annotations

import argparse
import collections
import json
import random
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.patches
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Patch

ROOT = Path(__file__).resolve().parents[2]
SPLITS = ("test", "val", "train")
SPLIT_NAMES = {"test": "Test", "val": "Validation", "train": "Train"}

# Palette: matplotlib "tab10" hues (the look of most ML conference figures), reordered so
# that neighbouring series pass colour-vision checks. Lines also differ by marker shape.
BLUE, ORANGE, CYAN, RED, PURPLE, GREEN = (
    "#1f77b4",
    "#ff7f0e",
    "#17becf",
    "#d62728",
    "#9467bd",
    "#2ca02c",
)
GREY, LIGHT = "#bdbdbd", "#e6e6e6"
INK, INK2, MUTED, GRID = "#222222", "#555555", "#8c8c8c", "#e3e3e3"
# Names kept for summarize_ab.py.
CORAL, MINT, GOLD, LAVENDER, ROSE, AQUA, YELLOW, VIOLET, MAGENTA = (
    ORANGE,
    CYAN,
    RED,
    PURPLE,
    GREEN,
    CYAN,
    RED,
    PURPLE,
    GREEN,
)
MARKERS = ("o", "s", "^", "D", "v", "P")

OUTCOMES = (
    ("answered_correct", "Answered, correct video", BLUE),
    ("answered_wrong", "Answered, wrong video", ORANGE),
    ("abstained_model", "Abstained by model", CYAN),
    ("abstained_safety", "Refused by safety filter", RED),
)
PHASES = (
    ("llm", "Remote LLM call", ("model.voyager",), BLUE),
    ("localization", "Segment localization", ("localization.multimodal",), CYAN),
    ("evidence", "Evidence assembly", ("evidence.extract",), RED),
    ("retrieval", "Video retrieval", ("retrieval.transcript",), ORANGE),
)


def style() -> None:
    """Conference-figure look: sans-serif, full thin frame, faint grid, legend on top."""
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
            "mathtext.fontset": "dejavusans",
            "font.size": 8,
            "axes.titlesize": 8.5,
            "axes.titleweight": "normal",
            "axes.titlelocation": "center",
            "axes.titlepad": 5,
            "axes.labelsize": 8,
            "axes.labelweight": "normal",
            "axes.labelcolor": INK,
            "axes.edgecolor": "#444444",
            "axes.linewidth": 0.7,
            "axes.spines.top": True,
            "axes.spines.right": True,
            "axes.grid": True,
            "grid.color": GRID,
            "grid.linewidth": 0.6,
            "grid.linestyle": "-",
            "axes.axisbelow": True,
            "axes.facecolor": "white",
            "figure.facecolor": "white",
            "xtick.color": INK2,
            "ytick.color": INK2,
            "xtick.labelsize": 7.5,
            "ytick.labelsize": 7.5,
            "xtick.direction": "out",
            "ytick.direction": "out",
            "xtick.major.size": 2.5,
            "ytick.major.size": 2.5,
            "xtick.major.width": 0.6,
            "ytick.major.width": 0.6,
            "xtick.minor.size": 0,
            "ytick.minor.size": 0,
            "legend.frameon": False,
            "legend.fontsize": 7.5,
            "legend.handlelength": 1.8,
            "legend.columnspacing": 1.4,
            "legend.borderaxespad": 0.2,
            "lines.linewidth": 1.2,
            "lines.markersize": 4,
            "figure.dpi": 150,
            "savefig.dpi": 300,
            "savefig.bbox": "tight",
            "savefig.pad_inches": 0.03,
            "pdf.fonttype": 42,
            "ps.fonttype": 42,
            "svg.fonttype": "none",
        }
    )


def panel_label(ax, text: str) -> None:
    """Panel caption centred under the axes (below any x label), as in conference figures."""
    ax.annotate(
        text,
        xy=(0.5, 0),
        xycoords="axes fraction",
        xytext=(0, -34 if ax.get_xlabel() else -20),
        textcoords="offset points",
        ha="center",
        va="top",
        fontsize=8,
        color=INK,
    )


def plain_log_axis(axis) -> None:
    axis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _p: f"{v:g}"))
    axis.set_minor_formatter(matplotlib.ticker.NullFormatter())


def save(fig, out: Path, name: str) -> None:
    for extension in ("pdf", "png", "svg"):
        fig.savefig(out / f"{name}.{extension}")
    plt.close(fig)


def load(run: Path):
    results = [
        json.loads(line)
        for line in (run / "results.jsonl").read_text().splitlines()
        if line.strip()
    ]
    traces = {}
    for line in (run / "backend.jsonl").read_text().splitlines():
        if line.strip():
            trace = json.loads(line)
            traces[trace["request_id"]] = trace
    gold = {}
    for split in SPLITS:
        for row in json.loads((ROOT / "MedVidQA" / f"{split}.json").read_text()):
            gold[(split, str(row["sample_id"]))] = row
    for row in results:
        target = gold[(row["split"], str(row["sample_id"]))]
        row["gold_video_id"] = target["video_id"]
        row["correct_video"] = row["selected_video_id"] == target["video_id"]
        row["category"] = categorize(row)
    return results, traces


def categorize(row) -> str:
    if row["outcome"] == "answered":
        return "answered_correct" if row["correct_video"] else "answered_wrong"
    if row["selected_video_id"] is None:
        return "abstained_safety"
    return "abstained_model"


def video_bootstrap(rows, statistic, *, resamples=5000, seed=572):
    """Percentile CI that resamples gold videos and keeps all their questions."""
    by_video = collections.defaultdict(list)
    for row in rows:
        by_video[row["gold_video_id"]].append(row)
    videos = list(by_video)
    rng = random.Random(seed)
    values = []
    for _ in range(resamples):
        sample = [row for video in rng.choices(videos, k=len(videos)) for row in by_video[video]]
        values.append(statistic(sample))
    values.sort()
    return values[int(0.025 * resamples)], values[int(0.975 * resamples) - 1]


def rate(rows, predicate):
    return sum(predicate(row) for row in rows) / len(rows) if rows else float("nan")


def metrics(rows):
    answered = [row for row in rows if row["outcome"] == "answered"]
    return {
        "n": len(rows),
        "answered": rate(rows, lambda r: r["outcome"] == "answered"),
        "correct_video": rate(rows, lambda r: r["correct_video"]),
        "correct_when_answered": rate(answered, lambda r: r["correct_video"]),
        "wrong_video_answers": rate(rows, lambda r: r["category"] == "answered_wrong"),
        "safety_refusals": rate(rows, lambda r: r["category"] == "abstained_safety"),
    }


# ---------------------------------------------------------------- tables


def write_tables(results, traces, out: Path, prior: dict | None) -> dict:
    summary = {}
    for split in SPLITS:
        rows = [row for row in results if row["split"] == split]
        values = metrics(rows)
        latencies = [
            row["client_elapsed_ms"] / 1000
            for row in rows
            if row["measurement_class"] == "subsequent_request"
        ]
        values["latency_median_s"] = float(np.median(latencies))
        values["latency_p95_s"] = float(np.percentile(latencies, 95))
        if split == "test":
            for key in ("correct_video", "wrong_video_answers", "correct_when_answered"):
                if key == "correct_when_answered":

                    def stat(sample):
                        answered = [r for r in sample if r["outcome"] == "answered"]
                        return rate(answered, lambda r: r["correct_video"])
                else:
                    stat = {
                        "correct_video": lambda s: rate(s, lambda r: r["correct_video"]),
                        "wrong_video_answers": lambda s: rate(
                            s, lambda r: r["category"] == "answered_wrong"
                        ),
                    }[key]
                values[f"{key}_ci95"] = video_bootstrap(rows, stat)
        summary[split] = values

    def pct(value):
        return f"{100 * value:.1f}"

    def ci(values, key):
        low, high = values[f"{key}_ci95"]
        return f"{pct(values[key])} {{\\scriptsize[{pct(low)}, {pct(high)}]}}"

    lines = [
        "% Requires \\usepackage{booktabs}. Generated by development/evaluation/paper_figures.py",
        "\\begin{table}[t]",
        "\\centering",
        "\\caption{End-to-end outcomes of the full MedVidQA run (backend only, one request per question). "
        "Correct video compares the selected source video with the annotated reference video. "
        "Test intervals are 95\\% percentile bootstrap intervals resampling reference videos. "
        "Latency excludes the first request after startup.}",
        "\\label{tab:end-to-end}",
        "\\small",
        "\\begin{tabular}{lrrrrrr}",
        "\\toprule",
        " & & \\multicolumn{3}{c}{Video selection (\\%)} & \\multicolumn{2}{c}{Latency (s)} \\\\",
        "\\cmidrule(lr){3-5}\\cmidrule(lr){6-7}",
        "\\textbf{Split} & $n$ & Answered $\\uparrow$ & Correct $\\uparrow$ & Wrong-video answers $\\downarrow$ & Median & P95 \\\\",
        "\\midrule",
    ]
    for split in SPLITS:
        values = summary[split]
        correct = ci(values, "correct_video") if split == "test" else pct(values["correct_video"])
        wrong = (
            ci(values, "wrong_video_answers")
            if split == "test"
            else pct(values["wrong_video_answers"])
        )
        lines.append(
            f"{SPLIT_NAMES[split]} & {values['n']:,} & {pct(values['answered'])} & {correct} & {wrong} & "
            f"{values['latency_median_s']:.1f} & {values['latency_p95_s']:.1f} \\\\"
        )
    lines += ["\\bottomrule", "\\end{tabular}", "\\end{table}", ""]

    if prior:
        test = summary["test"]
        lines += [
            "\\begin{table}[t]",
            "\\centering",
            "\\caption{Test split (155 questions): earlier title-retrieval pipeline versus the current "
            "transcript-retrieval pipeline. Resource coverage also differs between the runs "
            "(Whisper transcripts were added), so the difference is not attributable to retrieval alone.}",
            "\\label{tab:before-after}",
            "\\small",
            "\\begin{tabular}{lrrrr}",
            "\\toprule",
            "\\textbf{Pipeline} & Answered $\\uparrow$ & Correct video $\\uparrow$ & Correct $|$ answered $\\uparrow$ & Wrong-video answers $\\downarrow$ \\\\",
            "\\midrule",
            f"Title retrieval (earlier) & {pct(prior['answered'])} & {pct(prior['correct_video'])} & "
            f"{pct(prior['correct_when_answered'])} & \\textbf{{{pct(prior['wrong_video_answers'])}}} \\\\",
            f"Transcript retrieval (current) & \\textbf{{{pct(test['answered'])}}} & \\textbf{{{pct(test['correct_video'])}}} & "
            f"{pct(test['correct_when_answered'])} & {pct(test['wrong_video_answers'])} \\\\",
            "\\bottomrule",
            "\\end{tabular}",
            "\\end{table}",
            "",
        ]
        summary["prior_test"] = prior
    (out / "tables.tex").write_text("\n".join(lines))
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def prior_test_metrics() -> dict | None:
    path = ROOT / "development/evaluation/results/end_to_end/test/summary.json"
    if not path.exists():
        return None
    old = json.loads(path.read_text())
    answered, n = old["answered"], old["samples"]
    correct = round(old["selected_video_accuracy"] * n)
    correct_answered = round(old["selected_video_accuracy_when_answered"] * answered)
    return {
        "source": str(path.relative_to(ROOT)),
        "answered": answered / n,
        "correct_video": correct / n,
        "correct_when_answered": correct_answered / answered,
        "wrong_video_answers": (answered - correct_answered) / n,
    }


# ---------------------------------------------------------------- figures


def top_legend(fig_or_ax, handles, ncol, y=1.0):
    target = fig_or_ax
    kwargs = {"loc": "lower center", "ncol": ncol, "bbox_to_anchor": (0.5, y)}
    if isinstance(target, plt.Figure):
        target.legend(handles=handles, **kwargs)
    else:
        target.legend(handles=handles, **kwargs)


def fig_outcomes(results, out: Path) -> None:
    fig, ax = plt.subplots(figsize=(6.2, 1.75))
    ax.grid(axis="y", visible=False)
    for y, split in enumerate(SPLITS):
        rows = [row for row in results if row["split"] == split]
        left = 0.0
        for key, _label, color in OUTCOMES:
            share = rate(rows, lambda r, k=key: r["category"] == k)
            ax.barh(
                y,
                share,
                left=left,
                height=0.58,
                color=color,
                alpha=0.85,
                edgecolor="white",
                linewidth=0.8,
            )
            if share >= 0.045:
                ax.text(
                    left + share / 2,
                    y,
                    f"{100 * share:.0f}%",
                    ha="center",
                    va="center",
                    fontsize=7.5,
                    color="white" if color in (BLUE, RED) else INK,
                )
            left += share
    ax.set_yticks(range(len(SPLITS)))
    ax.set_yticklabels(
        [f"{SPLIT_NAMES[s]}\n(n={sum(r['split'] == s for r in results):,})" for s in SPLITS]
    )
    ax.set_ylim(len(SPLITS) - 0.5, -0.5)
    ax.set_xlim(0, 1)
    ax.xaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))
    ax.set_xlabel("Share of questions (%)")
    top_legend(
        ax, [Patch(facecolor=c, alpha=0.85, label=l) for _k, l, c in OUTCOMES], ncol=4, y=1.02
    )
    save(fig, out, "fig1_outcomes_by_split")


def fig_abstention_signal(results, out: Path) -> None:
    """Abstention rate when the selected video is right versus wrong, per split."""
    fig, ax = plt.subplots(figsize=(3.3, 2.2))
    ax.grid(axis="x", visible=False)
    groups = (("Selected video wrong", False, ORANGE), ("Selected video correct", True, BLUE))
    width = 0.36
    x = np.arange(len(SPLITS))
    for offset, (label, correct, color) in zip((-width / 2, width / 2), groups, strict=True):
        values = []
        for split in SPLITS:
            rows = [
                r
                for r in results
                if r["split"] == split
                and r["category"] != "abstained_safety"
                and r["correct_video"] == correct
            ]
            values.append(rate(rows, lambda r: r["outcome"] == "abstained"))
        ax.bar(x + offset, values, width=width * 0.92, color=color, alpha=0.85, label=label)
        for xi, value in zip(x + offset, values, strict=True):
            ax.text(
                xi,
                value + 0.003,
                f"{100 * value:.1f}",
                ha="center",
                va="bottom",
                fontsize=7,
                color=INK2,
            )
    ax.set_xticks(x)
    ax.set_xticklabels([SPLIT_NAMES[s] for s in SPLITS])
    ax.set_ylim(0, 0.16)
    ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0, decimals=0))
    ax.set_ylabel("Abstention rate (%)")
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2)
    save(fig, out, "fig2_abstention_signal")


def phase_seconds(trace) -> dict:
    """Disjoint phase time from the union of each phase's spans; residual is 'other'."""
    values = {}
    for key, _label, names, _color in PHASES:
        intervals = sorted(
            (s["start_ms"], s["start_ms"] + s["duration_ms"])
            for s in trace["spans"]
            if s["name"] in names
        )
        total, end = 0.0, -1.0
        for left, right in intervals:
            total += max(0.0, right - max(left, end))
            end = max(end, right)
        values[key] = total / 1000
    values["total"] = trace["total_ms"] / 1000
    values["other"] = max(0.0, values["total"] - sum(values[k] for k, *_ in PHASES))
    return values


def fig_stage_latency(results, traces, out: Path) -> None:
    rows = [
        phase_seconds(traces[r["request_id"]])
        for r in results
        if r["request_id"] in traces and r["measurement_class"] == "subsequent_request"
    ]
    total = sum(row["total"] for row in rows)
    order = list(PHASES)
    fig, (ax, bx) = plt.subplots(
        1, 2, figsize=(6.2, 2.15), gridspec_kw={"width_ratios": [1.25, 1], "wspace": 0.38}
    )
    x = np.arange(len(order))
    data = [np.maximum([row[key] for row in rows], 1e-2) for key, *_ in order]
    parts = ax.boxplot(
        data,
        positions=x,
        widths=0.55,
        whis=(5, 95),
        showfliers=False,
        patch_artist=True,
        medianprops={"color": INK, "linewidth": 1.0},
        whiskerprops={"color": MUTED, "linewidth": 0.8},
        capprops={"color": MUTED, "linewidth": 0.8},
    )
    for patch, (*_rest, color) in zip(parts["boxes"], order, strict=True):
        patch.set_facecolor(color)
        patch.set_alpha(0.75)
        patch.set_edgecolor(color)
    for xi, values in zip(x, data, strict=True):
        ax.text(
            xi,
            np.percentile(values, 95) * 1.35,
            f"{np.median(values):.2f}",
            ha="center",
            fontsize=7,
            color=INK2,
        )
    ax.set_yscale("log")
    ax.set_ylim(0.01, 150)
    plain_log_axis(ax.yaxis)
    ax.set_xticks(x)
    ax.set_xticklabels(["LLM", "Localize", "Evidence", "Retrieve"])
    ax.set_ylabel("Seconds per request (log)")
    ax.grid(axis="x", visible=False)
    ax.set_xlabel("Pipeline stage")
    panel_label(ax, "(a) Per-request latency (median labelled)")
    shares = [sum(row[key] for row in rows) / total for key, *_ in order]
    bx.bar(x, shares, width=0.6, color=[c for *_rest, c in order], alpha=0.85)
    for xi, share in zip(x, shares, strict=True):
        bx.text(xi, share + 0.012, f"{100 * share:.0f}%", ha="center", fontsize=7.5, color=INK)
    bx.set_ylim(0, 0.72)
    bx.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0, decimals=0))
    bx.set_xticks(x)
    bx.set_xticklabels(["LLM", "Localize", "Evidence", "Retrieve"], fontsize=7)
    bx.set_ylabel("Share of total time (%)")
    bx.grid(axis="x", visible=False)
    bx.set_xlabel("Pipeline stage")
    panel_label(bx, "(b) Share of all backend time")
    save(fig, out, "fig3_stage_latency")


def fig_latency_ecdf(results, out: Path) -> None:
    fig, ax = plt.subplots(figsize=(3.3, 2.3))
    for outcome, color, label in (
        ("answered", BLUE, "Answered"),
        ("abstained", ORANGE, "Abstained"),
    ):
        values = np.sort(
            [
                r["client_elapsed_ms"] / 1000
                for r in results
                if r["outcome"] == outcome and r["measurement_class"] == "subsequent_request"
            ]
        )
        ax.step(
            values,
            np.arange(1, len(values) + 1) / len(values),
            where="post",
            color=color,
            linewidth=1.3,
            label=f"{label} (n={len(values):,})",
        )
        if outcome == "answered":
            for q in (0.5, 0.95):
                x = np.quantile(values, q)
                ax.plot(
                    x,
                    q,
                    "o",
                    color=color,
                    markersize=4,
                    markeredgecolor="white",
                    markeredgewidth=0.6,
                    zorder=3,
                )
                ax.annotate(
                    f"p{int(q * 100)} = {x:.1f} s",
                    xy=(x, q),
                    xytext=(1.2, q + (0.0 if q > 0.9 else 0.12)),
                    ha="right",
                    va="center",
                    fontsize=7,
                    color=INK2,
                    arrowprops={"arrowstyle": "-", "color": MUTED, "linewidth": 0.6, "shrinkB": 3},
                )
    ax.annotate(
        "safety refusals (<0.1 s)",
        xy=(0.06, 0.33),
        xytext=(0.05, 0.16),
        fontsize=7,
        color=INK2,
        arrowprops={"arrowstyle": "-", "color": MUTED, "linewidth": 0.6},
    )
    ax.set_xscale("log")
    ax.set_xlim(0.03, 120)
    plain_log_axis(ax.xaxis)
    ax.set_ylim(0, 1.02)
    ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))
    ax.set_xlabel("End-to-end latency (s, log scale)")
    ax.set_ylabel("Requests completed (%)")
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2)
    save(fig, out, "fig4_latency_ecdf")


def fig_warmup(results, traces, out: Path) -> None:
    """Median stage latency per block of requests, in run order (ICLR-style line + markers)."""
    ordered = [r for r in results if r["request_id"] in traces]
    phases = [phase_seconds(traces[r["request_id"]]) for r in ordered]
    train = [i for i, r in enumerate(ordered) if r["split"] == "train"]
    blocks = [list(chunk) for chunk in np.array_split(train, 9)]
    labels = [f"T{i + 1}" for i in range(len(blocks))]
    for split in ("val", "test"):
        blocks.append([i for i, r in enumerate(ordered) if r["split"] == split])
        labels.append({"val": "Val", "test": "Test"}[split])
    series = (
        ("End-to-end", "total", INK2),
        *((label, key, color) for key, label, _n, color in PHASES),
    )
    fig, ax = plt.subplots(figsize=(6.2, 2.3))
    x = np.arange(len(blocks))
    for (label, key, color), marker in zip(series, MARKERS, strict=False):
        medians = [np.median([max(phases[i][key], 1e-2) for i in block]) for block in blocks]
        ax.plot(
            x,
            medians,
            marker=marker,
            color=color,
            linewidth=1.2,
            markersize=4,
            markeredgecolor="white",
            markeredgewidth=0.5,
            label=label,
        )
    ax.axvspan(8.5, len(blocks) - 0.5, color="#f4f4f4", zorder=0, linewidth=0)
    ax.set_yscale("log")
    ax.set_ylim(0.05, 40)
    plain_log_axis(ax.yaxis)
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_xlim(-0.4, len(blocks) - 0.6)
    ax.set_xlabel(
        "Request block in run order (train split in 9 blocks of ~301, then validation, then test)"
    )
    ax.set_ylabel("Median seconds (log)")
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=5)
    save(fig, out, "fig5_cache_warmup")


# ---- flame graphs

FLAME_NAMES = {
    "qa.total": "Request",
    "evidence.pipeline": "Evidence pipeline",
    "safety.triage": "Safety",
    "retrieval.transcript": "Retrieval",
    "retrieval.metadata": "Title search",
    "model.text_embedding": "Embed",
    "model.text_embedding_inference": "Encoder",
    "localization.multimodal": "Localize",
    "localization.transcript": "Transcript",
    "localization.window_features": "Windows",
    "model.clip_similarity": "CLIP",
    "video.frames": "Frames",
    "video.frame_decode": "Decode",
    "evidence.extract": "Evidence",
    "evidence.frames": "Frames",
    "evidence.clip": "Clip",
    "video.clip_extract": "Encode clip",
    "evidence.transcript": "Cues",
    "transcript.load": "Load",
    "generation.grounding_validation": "Generate + citation check",
    "generation.structured": "Structured generation",
    "model.voyager": "Remote LLM",
    "evidence.alternative": "Second video",
}
FLAME_SHORT = {
    "generation.grounding_validation": "Generate",
    "generation.structured": "Generate",
    "model.voyager": "LLM",
    "evidence.pipeline": "Evidence",
    "localization.multimodal": "Loc.",
    "retrieval.transcript": "Retr.",
    "video.clip_extract": "Encode",
    "model.clip_similarity": "CLIP",
}
FLAME_COLOR = {
    "retrieval.transcript": ORANGE,
    "localization.multimodal": CYAN,
    "video.frames": GREEN,
    "model.clip_similarity": PURPLE,
    "evidence.extract": RED,
    "evidence.alternative": RED,
    "generation.grounding_validation": BLUE,
}
FLAME_LEGEND = (
    ("Retrieval", ORANGE),
    ("Localization", CYAN),
    ("Frame fetch", GREEN),
    ("CLIP scoring", PURPLE),
    ("Evidence + clip", RED),
    ("Generation (LLM)", BLUE),
    ("Orchestration", LIGHT),
)


def flame_color(path: tuple[str, ...]) -> str:
    for name in reversed(path):
        if name in FLAME_COLOR:
            return FLAME_COLOR[name]
    return LIGHT


def span_paths(trace) -> list[tuple[tuple[str, ...], dict]]:
    spans = {s["span_id"]: s for s in trace["spans"]}
    cache = {}

    def path(span):
        if span["span_id"] not in cache:
            parent = spans.get(span["parent_id"])
            cache[span["span_id"]] = (*path(parent), span["name"]) if parent else (span["name"],)
        return cache[span["span_id"]]

    return [(path(s), s) for s in trace["spans"]]


def draw_flame(ax, boxes, total):
    """boxes: (x, width, depth, path). Root at the bottom, as in a classic flame graph."""
    depth_max = max(depth for *_r, depth, _p in boxes)
    axis_points = ax.get_position().width * ax.figure.get_figwidth() * 72
    for x, width, depth, path in boxes:
        color = flame_color(path)
        ax.add_patch(
            matplotlib.patches.Rectangle(
                (x, depth),
                width,
                0.92,
                facecolor=color,
                alpha=0.88 if color != LIGHT else 1.0,
                edgecolor="white",
                linewidth=0.6,
            )
        )
        name = FLAME_NAMES.get(path[-1], path[-1])
        short = FLAME_SHORT.get(path[-1], name)
        for text in (f"{name}  {width:.1f} s", f"{short}  {width:.1f} s", name, short):
            # Label only when the text fits inside the box (DejaVu Sans ~0.6 em per character).
            if len(text) * 6.5 * 0.56 + 4 <= width / total * axis_points:
                ax.text(
                    x + width / 2,
                    depth + 0.46,
                    text,
                    ha="center",
                    va="center",
                    fontsize=6.5,
                    color="white" if color in (BLUE, RED, PURPLE) else INK,
                    clip_on=True,
                )
                break
    ax.set_xlim(0, total)
    ax.set_ylim(0, depth_max + 1)
    ax.set_yticks([d + 0.46 for d in range(depth_max + 1)])
    ax.set_yticklabels([str(d) for d in range(depth_max + 1)])
    ax.set_ylabel("Call depth")
    ax.grid(axis="y", visible=False)


def fig_flame_aggregate(results, traces, out: Path) -> None:
    """Flame graph over every request: width = mean inclusive seconds per request for each call path."""
    rows = [
        traces[r["request_id"]]
        for r in results
        if r["request_id"] in traces and r["measurement_class"] == "subsequent_request"
    ]
    totals, starts = collections.defaultdict(float), collections.defaultdict(list)
    for trace in rows:
        first = {}
        for path, span in span_paths(trace):
            totals[path] += span["duration_ms"] / 1000
            first[path] = min(first.get(path, span["start_ms"]), span["start_ms"])
        for path, start in first.items():
            starts[path].append(start)
    count_ = len(rows)
    children = collections.defaultdict(list)
    for path in totals:
        children[path[:-1]].append(path)
    boxes = []

    def place(path, x, depth):
        width = totals[path] / count_
        boxes.append((x, width, depth, path))
        kids = sorted(children[path], key=lambda p: np.mean(starts[p]))
        used = sum(totals[k] / count_ for k in kids)
        scale = min(1.0, width / used) if used else 1.0
        cursor = x
        for kid in kids:
            place_scaled(kid, cursor, depth + 1, scale)
            cursor += totals[kid] / count_ * scale

    def place_scaled(path, x, depth, scale):
        width = totals[path] / count_ * scale
        boxes.append((x, width, depth, path))
        kids = sorted(children[path], key=lambda p: np.mean(starts[p]))
        cursor = x
        for kid in kids:
            place_scaled(kid, cursor, depth + 1, scale)
            cursor += totals[kid] / count_ * scale

    roots = [p for p in children[()]]
    cursor = 0.0
    for root in roots:
        place(root, cursor, 0)
        cursor += totals[root] / count_
    fig, ax = plt.subplots(figsize=(6.2, 2.6))
    draw_flame(ax, boxes, cursor)
    ax.set_xlabel(f"Mean seconds per request (n={count_:,} requests; widths are inclusive time)")
    ax.legend(
        handles=[Patch(facecolor=c, label=l) for l, c in FLAME_LEGEND],
        loc="lower center",
        bbox_to_anchor=(0.5, 1.0),
        ncol=4,
        handlelength=1.0,
        columnspacing=1.2,
        fontsize=7,
    )
    save(fig, out, "fig7_flame_graph_all_requests")


def fig_flame(results, traces, out: Path) -> dict:
    """Flame charts (x = wall-clock time) for the requests nearest the median and the p95."""
    candidates = [
        r
        for r in results
        if r["outcome"] == "answered"
        and r["request_id"] in traces
        and r["measurement_class"] == "subsequent_request"
    ]
    totals = np.array([traces[r["request_id"]]["total_ms"] for r in candidates])
    picks = {}
    for label, q in (("Typical request (median)", 50), ("Slow request (95th percentile)", 95)):
        picks[label] = candidates[int(np.argmin(np.abs(totals - np.percentile(totals, q))))]
    fig, axes = plt.subplots(2, 1, figsize=(6.2, 4.6), gridspec_kw={"hspace": 0.62})
    chosen = {}
    for letter, ax, (label, row) in zip("ab", axes, picks.items(), strict=True):
        trace = traces[row["request_id"]]
        boxes = [
            (s["start_ms"] / 1000, s["duration_ms"] / 1000, len(path) - 1, path)
            for path, s in span_paths(trace)
        ]
        total_s = trace["total_ms"] / 1000
        draw_flame(ax, boxes, total_s)
        ax.set_xlabel("Seconds since the request arrived")
        verdict = "correct video" if row["correct_video"] else "wrong video"
        panel_label(
            ax,
            f"({letter}) {label}: {total_s:.1f} s, {SPLIT_NAMES[row['split']]} question "
            f"{row['sample_id']}, {verdict}",
        )
        chosen[label] = {
            "request_id": row["request_id"],
            "split": row["split"],
            "sample_id": row["sample_id"],
            "question": row["question"],
            "total_seconds": total_s,
        }
    fig.legend(
        handles=[Patch(facecolor=c, label=l) for l, c in FLAME_LEGEND],
        loc="lower center",
        bbox_to_anchor=(0.5, 0.9),
        ncol=4,
        handlelength=1.0,
        columnspacing=1.2,
        fontsize=7,
    )
    save(fig, out, "fig6_flame_typical_vs_slow")
    return chosen


def failure_examples(results, out: Path) -> None:
    """Stratified examples for manual review; reviewers must judge, not this script."""
    rng = random.Random(572)
    picks = []
    for category in ("answered_wrong", "abstained_model", "abstained_safety", "answered_correct"):
        rows = [r for r in results if r["split"] == "test" and r["category"] == category]
        for row in rng.sample(rows, min(5, len(rows))):
            picks.append(
                {
                    key: row[key]
                    for key in (
                        "category",
                        "split",
                        "sample_id",
                        "question",
                        "gold_video_id",
                        "selected_video_id",
                        "abstention_reason",
                        "answer",
                    )
                }
            )
    (out / "review_examples_test.json").write_text(json.dumps(picks, indent=2) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    style()
    results, traces = load(args.run)
    summary = write_tables(results, traces, args.out, prior_test_metrics())
    fig_outcomes(results, args.out)
    fig_abstention_signal(results, args.out)
    fig_stage_latency(results, traces, args.out)
    fig_latency_ecdf(results, args.out)
    fig_warmup(results, traces, args.out)
    summary["flame_requests"] = fig_flame(results, traces, args.out)
    fig_flame_aggregate(results, traces, args.out)
    failure_examples(results, args.out)
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "flame_requests"}, indent=2))


if __name__ == "__main__":
    main()
