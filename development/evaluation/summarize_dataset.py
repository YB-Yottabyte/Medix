"""Analyze saved results; no model calls. Latencies are client wall time."""

import collections
import json
import statistics
import sys
from pathlib import Path

import plotly.graph_objects as go
import plotly.io as pio

p = Path(sys.argv[1]).resolve()
rows = [json.loads(x) for x in (p / "results.jsonl").read_text().splitlines() if x.strip()]
protocol = json.loads((p / "protocol.json").read_text())
expected = {(r["split"], r["sample_id"]) for r in protocol["manifest"]}
seen = {(r["split"], r["sample_id"]) for r in rows}
assert len(seen) == len(rows), "Repeated dataset key: analyze attempts separately"
assert seen <= expected
counts = collections.Counter(r["outcome"] for r in rows)


def stats(values):
    values = sorted(values)
    if not values:
        return {"n": 0}
    position = 0.95 * (len(values) - 1)
    low = int(position)
    high = min(low + 1, len(values) - 1)
    return {
        "n": len(values),
        "mean_seconds": statistics.mean(values),
        "median_seconds": statistics.median(values),
        "p95_seconds": values[low] + (position - low) * (values[high] - values[low]),
        "maximum_seconds": max(values),
    }


summary = {
    "completed": len(seen),
    "expected": len(expected),
    "remaining": len(expected - seen),
    "outcomes": dict(counts),
    "latency_scope": "client elapsed HTTP including subprocess overhead; timeouts excluded from latency distribution; first requests separated",
    "groups": [],
}
figs = []
for outcome in ["answered", "abstained"]:
    eligible = [
        r
        for r in rows
        if r["outcome"] == outcome
        and r["client_elapsed_ms"] is not None
        and r["measurement_class"] == "subsequent_request"
    ]
    values = [r["client_elapsed_ms"] / 1000 for r in eligible]
    for split in ["all", "train", "val", "test"]:
        subset = [
            r["client_elapsed_ms"] / 1000 for r in eligible if split == "all" or r["split"] == split
        ]
        summary["groups"].append({"outcome": outcome, "split": split, **stats(subset)})
    if values:
        f = go.Figure(go.Histogram(x=values))
        f.update_layout(
            title=f"{outcome}: subsequent-request latency distribution (n={len(values)})",
            xaxis_title="Client elapsed time (s)",
            yaxis_title="Number of questions",
        )
        figs.append(f)
        ordered = sorted(values)
        f = go.Figure(
            go.Scatter(
                x=ordered,
                y=[(i + 1) / len(ordered) for i in range(len(ordered))],
                mode="lines",
                line_shape="hv",
            )
        )
        f.update_layout(
            title=f"{outcome}: empirical cumulative distribution",
            xaxis_title="Client elapsed time (s)",
            yaxis_title="Fraction of questions completed within this time",
        )
        figs.append(f)
f = go.Figure(
    go.Bar(
        x=list(counts), y=list(counts.values()), text=list(counts.values()), textposition="outside"
    )
)
f.update_layout(
    title="All recorded outcomes, including failures",
    xaxis_title="Outcome",
    yaxis_title="Questions",
)
figs.append(f)
f = go.Figure()
for outcome in counts:
    selected = [
        (i + 1, r)
        for i, r in enumerate(rows)
        if r["outcome"] == outcome and r["client_elapsed_ms"] is not None
    ]
    f.add_trace(
        go.Scatter(
            x=[i for i, r in selected],
            y=[r["client_elapsed_ms"] / 1000 for i, r in selected],
            mode="markers",
            name=outcome,
            customdata=[[r["split"], r["sample_id"], r["measurement_class"]] for i, r in selected],
            hovertemplate="Request %{x}<br>%{y:.3f}s<br>%{customdata}<extra>%{fullData.name}</extra>",
        )
    )
f.update_layout(
    title="Request latency in execution order",
    xaxis_title="Recorded request order",
    yaxis_title="Client elapsed time (s); timeout points are censored",
)
figs.append(f)
page = (
    '<meta charset="utf-8"><title>Medix evaluation</title><h1>Backend evaluation</h1><p>No heatmaps. First requests, errors and timeouts are excluded from answered/abstained latency distributions and preserved in outcome/order views. No frontend latency is measured.</p><pre>'
    + json.dumps(summary, indent=2)
    + "</pre>"
)
for i, f in enumerate(figs):
    f.update_layout(template="plotly_white", font=dict(size=15), height=460)
    page += pio.to_html(f, full_html=False, include_plotlyjs=i == 0)
(p / "analysis.html").write_text(page)
(p / "summary.json").write_text(json.dumps(summary, indent=2))
print(json.dumps(summary, indent=2))
