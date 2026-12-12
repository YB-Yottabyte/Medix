"""Paper figures from an existing Medix trace. Never starts Medix or calls a model.

uv run --no-project --with matplotlib==3.11.2 python development/evaluation/plot_single_question.py RUN_DIRECTORY
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.ticker import MultipleLocator

LABELS = {
    "qa.total": "Question-answering pipeline",
    "safety.triage": "Question safety screening",
    "evidence.pipeline": "Evidence acquisition (parent)",
    "retrieval.transcript": "Video retrieval (metadata + transcript)",
    "retrieval.metadata": "Video metadata retrieval",
    "model.text_embedding_inference": "Text embedding inference",
    "localization.multimodal": "Video-segment localization",
    "localization.transcript": "Transcript-based localization",
    "localization.window_features": "Transcript-window features",
    "transcript.load": "Load cached transcript",
    "video.frames": "Retrieve / decode video frames",
    "video.frame_decode": "Decode one video frame",
    "model.clip_similarity": "CLIP image–text similarity",
    "evidence.extract": "Prepare evidence bundle",
    "evidence.transcript": "Prepare transcript evidence",
    "evidence.frames": "Prepare frame evidence",
    "evidence.clip": "Prepare evidence video clip",
    "video.clip_extract": "Extract video clip (FFmpeg)",
    "generation.grounding_validation": "Answer generation + validation (parent)",
    "generation.structured": "Structured answer generation (parent)",
    "model.voyager": "Remote model request (network + provider)",
}
# Distinct hues, also identified by row text: no color-only encodings.
COLORS = {
    "retrieval": "#0072B2",
    "localization": "#009E73",
    "evidence": "#CC79A7",
    "generation": "#D55E00",
    "other": "#777777",
}


def union_length(intervals):
    end, covered = float("-inf"), 0.0
    for left, right in sorted(intervals):
        covered += max(0.0, right - max(left, end))
        end = max(end, right)
    return covered


def intervals(spans):
    return [(s["start_ms"], s["start_ms"] + s["duration_ms"]) for s in spans]


def validate(trace):
    spans = trace["spans"]
    index = {s["span_id"]: s for s in spans}
    assert len(index) == len(spans), "Duplicate span IDs"
    for s in spans:
        assert s["duration_ms"] >= 0 and s["start_ms"] >= 0
        if s["parent_id"]:
            p = index[s["parent_id"]]
            assert p["start_ms"] <= s["start_ms"] + 0.01
            assert s["start_ms"] + s["duration_ms"] <= p["start_ms"] + p["duration_ms"] + 0.01


def save_figure(fig, folder, name):
    for extension in ("png", "svg", "pdf"):
        fig.savefig(folder / f"{name}.{extension}", dpi=300, facecolor="white")
    plt.close(fig)


def clean_axis(ax):
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.spines["bottom"].set_color("#aab1b9")
    ax.tick_params(axis="y", length=0, pad=10)
    ax.set_axisbelow(True)
    ax.grid(axis="x", color="#e5e7eb", linewidth=0.7)


def timing_axis(ax, rows, total_ms, *, duration_column=True):
    """Each row is (label, list of spans, color). Labels never sit inside bars."""
    for i, (label, group, color) in enumerate(rows):
        for span in group:
            ax.broken_barh(
                [(span["start_ms"] / 1000, span["duration_ms"] / 1000)],
                (i - 0.30, 0.60),
                facecolors=color,
                edgecolors="none",
            )
        if duration_column:
            elapsed = union_length(intervals(group)) / 1000
            displayed = "<0.001" if 0 < elapsed < 0.0005 else f"{elapsed:.3f}"
            ax.text(
                1.025,
                i,
                displayed,
                transform=ax.get_yaxis_transform(),
                va="center",
                fontsize=10,
                color="#253248",
            )
    labels = []
    for label, _, _ in rows:
        nesting = (len(label) - len(label.lstrip())) // 4
        labels.append(("↳ " * nesting) + label.strip())
    ax.set_yticks(range(len(rows)), labels)
    ax.set_ylim(len(rows) - 0.45, -0.75)
    ax.set_xlim(0, total_ms / 1000)
    ax.set_xlabel("Elapsed time since backend request began (s)", labelpad=10)
    if duration_column:
        ax.text(
            1.025, 1.025, "Duration (s)", transform=ax.transAxes, fontsize=10, fontweight="bold"
        )
    clean_axis(ax)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    run = args.run.resolve()
    trace = json.loads((run / "trace.json").read_text())
    result = json.loads((run / "result.json").read_text())
    startup = json.loads((run / "startup.json").read_text())
    validate(trace)
    assert trace["request_id"] == result["request_id"]
    total = trace["total_ms"]
    spans = sorted(trace["spans"], key=lambda s: (s["start_ms"], -s["duration_ms"]))
    select = lambda name: [s for s in spans if s["name"] == name]
    folder = run / "paper-analysis"
    folder.mkdir(exist_ok=True)
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 11,
            "axes.titlesize": 13,
            "axes.labelsize": 11,
            "pdf.fonttype": 42,
            "ps.fonttype": 42,
            "svg.fonttype": "none",
            "axes.unicode_minus": False,
        }
    )

    # Choose distinct phases, not their descendants. Check they really are disjoint.
    definitions = [
        ("Remote model request", "Network + provider service", "model.voyager", "generation"),
        (
            "Video-segment localization",
            "Five candidate videos",
            "localization.multimodal",
            "localization",
        ),
        (
            "Evidence preparation",
            "Transcript, frames and video clip",
            "evidence.extract",
            "evidence",
        ),
        ("Video retrieval", "Metadata + transcript search", "retrieval.transcript", "retrieval"),
    ]
    stages = []
    all_intervals = []
    for name, description, raw, category in definitions:
        group = select(raw)
        assert group, f"Missing required measured phase: {raw}"
        blocks = intervals(group)
        duration = union_length(blocks)
        all_intervals.extend(blocks)
        stages.append(
            {
                "stage": name,
                "description": description,
                "raw_span": raw,
                "calls": len(group),
                "duration_ms": duration,
                "percent_backend": 100 * duration / total,
                "category": category,
            }
        )
    measured = sum(s["duration_ms"] for s in stages)
    assert (
        abs(measured - union_length(all_intervals)) < 0.01
    ), "Phase overlap: additive chart is invalid"
    assert measured <= total + 0.01
    stages.append(
        {
            "stage": "Other backend time",
            "description": "Residual outside the four phases",
            "raw_span": "residual",
            "calls": "",
            "duration_ms": total - measured,
            "percent_backend": 100 * (total - measured) / total,
            "category": "other",
        }
    )
    assert abs(sum(s["duration_ms"] for s in stages) - total) < 0.001
    with (folder / "stage-breakdown.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(stages[0]))
        writer.writeheader()
        writer.writerows(stages)

    # Figure 1: independent, additive contributors. Full labels outside the bars.
    fig, ax = plt.subplots(figsize=(10.5, 5.7))
    fig.subplots_adjust(left=0.34, right=0.96, top=0.80, bottom=0.20)
    fig.text(0.035, 0.94, "Backend response-time breakdown", fontsize=17, weight="bold")
    fig.text(
        0.035,
        0.885,
        f"MedVidQA test sample {result['sample_id']}  |  One request  |  Backend total: {total/1000:.3f} s",
        fontsize=11,
    )
    for i, stage in enumerate(stages):
        value = stage["duration_ms"] / 1000
        ax.barh(i, value, height=0.55, color=COLORS[stage["category"]])
        ax.text(
            value + 0.13,
            i,
            f"{value:.3f} s  ({stage['percent_backend']:.2f}%)",
            va="center",
            fontsize=11,
        )
    ax.set_yticks(range(len(stages)), [s["stage"] + "\n" + s["description"] for s in stages])
    ax.tick_params(axis="y", labelsize=10)
    ax.set_ylim(len(stages) - 0.4, -0.65)
    ax.set_xlim(0, max(s["duration_ms"] / 1000 for s in stages) * 1.43)
    ax.xaxis.set_major_locator(MultipleLocator(2))
    ax.set_xlabel("Contribution to backend response time (s)")
    clean_axis(ax)
    fig.text(
        0.035,
        0.085,
        "The five contributions are disjoint and sum to the measured backend total.",
        fontsize=10,
    )
    fig.text(
        0.035,
        0.045,
        f"First request after startup; existing disk caches reused. Startup ({startup['startup_ms']/1000:.3f} s) is excluded. No repeat measurements.",
        fontsize=9,
        color="#4b5563",
    )
    save_figure(fig, folder, "01-latency-breakdown")

    # Figure 2: hierarchical flame timeline, with exact times in a separate column.
    locals_ = select("localization.multimodal")
    timeline = [
        ("Full backend request", [{"start_ms": 0, "duration_ms": total}], "#374151"),
        ("Evidence acquisition [parent]", select("evidence.pipeline"), "#526477"),
        ("    Video retrieval", select("retrieval.transcript"), COLORS["retrieval"]),
    ]
    timeline += [
        (f"    Localize candidate {i+1}", [span], COLORS["localization"])
        for i, span in enumerate(locals_)
    ]
    timeline += [
        ("    Prepare evidence bundle", select("evidence.extract"), COLORS["evidence"]),
        ("        Extract video clip (FFmpeg)", select("video.clip_extract"), "#95618B"),
        (
            "Answer generation + validation [parent]",
            select("generation.grounding_validation"),
            "#BD865C",
        ),
        ("    Structured generation [parent]", select("generation.structured"), "#C17243"),
        ("        Remote model request", select("model.voyager"), COLORS["generation"]),
    ]
    fig, ax = plt.subplots(figsize=(12, 7.8))
    fig.subplots_adjust(left=0.355, right=0.885, top=0.82, bottom=0.19)
    fig.text(0.025, 0.955, "Hierarchical request timeline", fontsize=17, weight="bold")
    fig.text(
        0.025,
        0.91,
        "Selected parent and child spans · full labels · durations in a separate column",
        fontsize=11,
    )
    timing_axis(ax, timeline, total)
    ax.xaxis.set_major_locator(MultipleLocator(2))
    fig.text(
        0.025,
        0.095,
        "Arrows indicate nested work. Parent bars include their children; these rows must not be summed.",
        fontsize=10,
    )
    fig.text(
        0.025,
        0.055,
        "Candidate numbers indicate processing order, not dataset IDs. Tiny intervals retain their true width.",
        fontsize=10,
        color="#4b5563",
    )
    save_figure(fig, folder, "02-request-timeline")

    # Figure 3: zoom evidence processing, so the small phases can be read.
    evidence = select("evidence.pipeline")[0]
    rows = [("Video retrieval", select("retrieval.transcript"), COLORS["retrieval"])]
    rows += [
        (f"Localize candidate {i+1}", [s], COLORS["localization"]) for i, s in enumerate(locals_)
    ]
    rows += [("Prepare evidence bundle", select("evidence.extract"), COLORS["evidence"])]
    fig, ax = plt.subplots(figsize=(11, 5.9))
    fig.subplots_adjust(left=0.26, right=0.87, top=0.77, bottom=0.28)
    fig.text(
        0.03,
        0.94,
        f"Evidence processing: first {(evidence['start_ms']+evidence['duration_ms'])/1000:.2f} seconds",
        fontsize=17,
        weight="bold",
    )
    fig.text(
        0.03,
        0.875,
        "Expanded time axis reveals retrieval and five successive localization calls",
        fontsize=11,
    )
    timing_axis(ax, rows, evidence["start_ms"] + evidence["duration_ms"])
    ax.xaxis.set_major_locator(MultipleLocator(1))
    first_local = locals_[0]["duration_ms"] / 1000
    later_low = min(s["duration_ms"] for s in locals_[1:]) / 1000
    later_high = max(s["duration_ms"] for s in locals_[1:]) / 1000
    fig.text(
        0.03,
        0.095,
        f"First localization call: {first_local:.3f} s; later calls: {later_low:.3f}–{later_high:.3f} s. Candidates contain different evidence.",
        fontsize=10,
    )
    fig.text(
        0.03,
        0.045,
        "This difference alone cannot separate first-use overhead from differences in candidate workload.",
        fontsize=10,
        color="#4b5563",
    )
    save_figure(fig, folder, "03-evidence-detail")

    # Preserve every span and the definition of each label in an auditable supplement.
    fields = [
        "label",
        "name",
        "span_id",
        "parent_id",
        "start_ms",
        "duration_ms",
        "exclusive_ms",
        "status",
    ]
    with (folder / "all-spans.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for s in spans:
            writer.writerow(
                {**{k: s.get(k) for k in fields[1:]}, "label": LABELS.get(s["name"], s["name"])}
            )
    with PdfPages(folder / "all-spans-timeline.pdf") as pdf:
        for page, offset in enumerate(range(0, len(spans), 25), 1):
            group = spans[offset : offset + 25]
            rows = [
                (f"{offset+i+1:02d}  {LABELS.get(s['name'],s['name'])}", [s], "#0072B2")
                for i, s in enumerate(group)
            ]
            fig, ax = plt.subplots(figsize=(14, 11))
            fig.subplots_adjust(left=0.40, right=0.88, top=0.88, bottom=0.12)
            fig.text(
                0.025, 0.96, f"All instrumented spans · page {page}", fontsize=17, weight="bold"
            )
            fig.text(
                0.025,
                0.92,
                "Chronological order; nested durations overlap. Use all-spans.csv for exact IDs and millisecond values.",
                fontsize=10,
            )
            timing_axis(ax, rows, total)
            ax.tick_params(axis="y", labelsize=9)
            fig.text(
                0.025,
                0.035,
                "This is an instrumented request timeline, not a sampled CPU profile. Remote service internals are not observed.",
                fontsize=10,
            )
            pdf.savefig(fig)
            plt.close(fig)

    table = "\n".join(
        f"| {s['stage']} | {s['duration_ms']/1000:.3f} | {s['percent_backend']:.2f}% |"
        for s in stages
    )
    report = f"""# Medix: single-request latency case study

## Scope and observation

Test sample **{result['sample_id']}**: “{result['question']}”
Exactly one stateless request was submitted to `POST /api/query`; only question text
was supplied. No dataset reference video or timestamps were used as input.
The backend ran on the Mac, while `qwen35-27b` generation ran through the ASU RC
Voyager gateway. Outcome: **{result['outcome']}**, HTTP **{result['http_status']}**.
This is an illustrative case study, not a full-dataset performance result.

## Timing measurements

- Process startup to healthy endpoint: **{startup['startup_ms']/1000:.3f} s**, measured separately.
- HTTP response time at the client: **{result['http_total_ms']/1000:.3f} s**.
- Backend middleware duration: **{total/1000:.3f} s**.
- Warm-up requests: **0**. This is the first request in a fresh backend process;
  existing model and media files were reused. It is not a clean-cache benchmark.
- Recorded spans: **{len(spans)}**. Request ID: `{trace['request_id']}`.

| Disjoint phase | Seconds | Share of backend time |
|---|---:|---:|
{table}

The selected phase intervals were checked for overlap. Their union plus residual
equals the backend total. “Other backend time” is the residual outside these phases,
not a measured function or a CPU-idle estimate. Duration values use wall-clock time;
the precision shown does not imply measurement accuracy to the millisecond.

## What the labels mean

- **Video retrieval:** search the available video metadata and transcripts for
  candidate videos relevant to the question.
- **Video-segment localization:** find the relevant time interval inside each
  candidate video, using transcript information and image–text similarity (CLIP).
- **Evidence preparation:** assemble supporting transcript passages, frames and
  an extracted video clip for the selected evidence.
- **Remote model request:** send the generation request to Voyager and wait for
  its response. This includes network and provider service time.
- **Parent / inclusive time:** the full operation, including work performed by
  operations inside it. **Exclusive time** subtracts the time covered by direct
  child spans; it is not a CPU utilization measurement.

## Interpretation

1. **The remote model call is the largest measured component in this request.**
   It accounts for {stages[0]['percent_backend']:.2f}% of backend latency. Its duration includes
   network transport, provider queueing and model execution; this trace cannot
   distinguish those causes. A provider-side trace would be needed to do so.
2. **Evidence acquisition occupies 5.141 s.** Inside it, five localization calls
   take 3.332 s, evidence preparation takes 1.754 s, and retrieval takes 0.055 s.
   These are components of evidence acquisition, not additional time beyond it.
3. **Frame decoding and clip extraction merit measurement across more requests.**
   Thirty frame-decoding spans total 2.458 s across the localization calls.
   FFmpeg clip extraction takes 1.748 s inside evidence preparation. Neither
   duration should be added again to the phase breakdown. The trace counters report
   30 frame-cache misses, 3 frame-cache hits and 5 window-cache misses.
4. **The first localization call is slower than the following four.** It takes
   1.379 s versus 0.466–0.529 s for the others. Its first decoded frame takes
   0.593 s. Different candidates and possible first-use overhead are confounded;
   this is not evidence that caching alone caused the difference.
5. **The validation label in the raw trace is misleading without its children.**
   `generation.grounding_validation` takes 8.112 s inclusively, but includes the
   remote model request. Its recorded exclusive duration is only 0.477 ms.
   It is labelled “Answer generation + validation” in the new timeline.

## Answer-quality check

The selected video is `AtKU8zw2Jxg`; the annotated reference for this sample is
`h5MvX50zTLM`. Thus the top selected video does not match the dataset reference.
This does not by itself prove the text answer is clinically incorrect: inspect
the answer, source context, temporal segment and citations independently.
The response discusses a towel-assisted chin-tuck/turn variation; its relevance
to the question and reference should be reviewed. The pipeline's `answered`
status is not a human correctness label. No clinical accuracy claim is made here.

## Paper-ready caption for Figure 1

**Figure X. Backend latency decomposition for one MedVidQA test request (sample
2711).** The first request after process initialization completed in 13.260 s.
The remote model request occupied 8.112 s (61.17%), video-segment localization
3.332 s (25.13%), evidence preparation 1.754 s (13.23%), and video retrieval
0.055 s (0.41%); remaining backend time was 0.007 s (0.06%). Contributions use
disjoint measured intervals. Startup (37.686 s) is reported separately. Existing
disk caches were retained and no warm-up queries were issued. This figure describes
one observation and does not estimate dataset-level latency or uncertainty.

## Caption for Figure 2

**Figure Y. Hierarchical request timeline.** Bars show start time and wall-clock
duration of selected instrumented spans. Arrows identify nested operations;
parent durations include children and cannot be summed. Full labels and a separate
duration column keep small spans readable. Candidate numbers denote processing order.
This is a request-span flame timeline, not a CPU sampling profile.

## Limits and next measurements

- No mean/median/p95 distribution, confidence interval, speedup or general
  bottleneck claim can be supported from one observation. No error bars are invented.
- Frontend routing, its extra answer-composition step, browser rendering and user
  perceived first-answer latency are excluded. The nonstreaming endpoint provides
  response-byte timing, not a measured first displayed answer.
- Provider token usage and cost were not retained and remain unknown.
- Local and Sol measurements represent different deployments; keep their summaries
  separate and record configurations, hardware and cache state.
- Next, run the planned pilot with the fixed protocol, preserve all outcomes, and
  verify warm-up/cache policy before the full run. Examine repeated measurements
  separately if estimating variability. Do not tune thresholds on this test result.
- Evaluate answer/citation quality separately from timing. Investigate the source
  mismatch before presenting this sample as a successful retrieval example.

## Reproduce the figures without another model request

From the Medix project root:

```bash
uv run --no-project --with matplotlib==3.11.2 python development/evaluation/plot_single_question.py data/performance/single-test-2711-mac-20261031
```

PDF and SVG files are vector exports; PNG files are exported at 300 dpi. The
`stage-breakdown.csv` and `all-spans.csv` files preserve plotted values. Use the
latency breakdown as the main paper figure, the hierarchical timeline as its
companion, and the full 87-span timeline as supplementary material. Font size
must be checked again at the journal's final column width.
"""
    (folder / "analysis.md").write_text(report)
    images = "".join(
        f'<figure><img src="{n}.svg" alt="{html.escape(title)}"><figcaption>{html.escape(title)} · <a href="{n}.pdf">Vector PDF</a> · <a href="{n}.png">300-dpi PNG</a></figcaption></figure>'
        for n, title in [
            ("01-latency-breakdown", "Figure 1. Disjoint latency contributions"),
            (
                "02-request-timeline",
                "Figure 2. Hierarchical request timeline; do not sum nested rows",
            ),
            ("03-evidence-detail", "Figure 3. Evidence processing on an expanded time axis"),
        ]
    )
    detail = "".join(
        f'<tr><td>{html.escape(LABELS.get(s["name"],s["name"]))}<small>{html.escape(s["name"])}</small></td><td>{s["start_ms"]:.3f}</td><td>{s["duration_ms"]:.3f}</td><td>{s["exclusive_ms"]:.3f}</td></tr>'
        for s in spans
    )
    (folder / "index.html").write_text(
        """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Medix single-request latency analysis</title>
<style>body{font:16px/1.6 system-ui,sans-serif;max-width:1200px;margin:32px auto;padding:0 24px;color:#172535;background:#fff}h1{font-size:32px;line-height:1.2}a{color:#07579b}figure{margin:32px 0;border-top:1px solid #ddd;padding-top:16px}img{width:100%;height:auto}figcaption{font-size:14px}table{border-collapse:collapse;width:100%;font-size:14px}th,td{padding:9px;text-align:left;border-bottom:1px solid #ddd}small{display:block;color:#596777}input{font:inherit;padding:8px;width:90%;max-width:500px}pre{white-space:pre-wrap;font:15px/1.6 system-ui}summary{cursor:pointer;font-weight:600}</style>
<h1>Medix: one request, explained</h1><p>Test sample 2711 · 13.260 s backend latency · First request after startup · <strong>n = 1</strong></p>
<p>Three readable views of the same saved measurement. No new request was sent. “Answered” describes the pipeline outcome, not validated correctness.</p>
<p><a href="analysis.md">Detailed analysis and paper captions</a> · <a href="stage-breakdown.csv">Phase data</a> · <a href="all-spans.csv">All spans</a> · <a href="all-spans-timeline.pdf">Full timeline supplement</a></p>"""
        + images
        + '<h2>All 87 spans: exact measurements</h2><p>Inclusive duration contains child work; exclusive duration subtracts the union of direct children.</p><input aria-label="Filter spans" placeholder="Filter by name, e.g. frame or model" oninput="for(const row of document.querySelectorAll(\'tbody tr\'))row.hidden=!row.textContent.toLowerCase().includes(this.value.toLowerCase())"><div style="overflow:auto"><table><thead><tr><th>Operation</th><th>Start (ms)</th><th>Inclusive (ms)</th><th>Exclusive (ms)</th></tr></thead><tbody>'
        + detail
        + "</tbody></table></div><h2>Analysis and methods</h2><pre>"
        + html.escape(report)
        + "</pre></html>"
    )
    (folder / "figure-manifest.json").write_text(
        json.dumps(
            {
                "trace_sha256": hashlib.sha256((run / "trace.json").read_bytes()).hexdigest(),
                "request_id": trace["request_id"],
                "matplotlib": matplotlib.__version__,
                "span_count": len(spans),
                "accounted_ms": sum(s["duration_ms"] for s in stages),
                "backend_total_ms": total,
                "phase_overlap_check": "passed",
                "startup_excluded": True,
                "source_trace_modified": False,
                "new_requests_sent": 0,
            },
            indent=2,
        )
    )
    print(f"Created research figures and analysis: {folder}")
    print(f"Accounting check: {sum(s['duration_ms'] for s in stages):.3f} ms = {total:.3f} ms")


if __name__ == "__main__":
    main()
