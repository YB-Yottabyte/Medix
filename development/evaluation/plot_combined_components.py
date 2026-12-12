import csv
import json
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import plotly.graph_objects as go

p = Path("/Users/sairithwikk/Developer/Medix/data/performance/single-test-2711-mac-20261031")
t = json.loads((p / "trace.json").read_text())
total = t["total_ms"]
buckets = defaultdict(float)
labels = {
    "model.voyager": "Remote LLM request (network + provider)",
    "video.frame_decode": "Decode video frames",
    "video.clip_extract": "Extract evidence clip (FFmpeg)",
    "model.clip_similarity": "CLIP image–text comparison",
    "model.text_embedding_inference": "Text embedding inference",
    "retrieval.transcript": "Transcript search / scoring logic",
    "retrieval.metadata": "Metadata search / ranking logic",
    "localization.transcript": "Rank transcript segments",
    "localization.window_features": "Prepare transcript windows",
    "localization.multimodal": "Combine transcript and visual scores",
    "video.frames": "Frame selection / cache handling",
    "evidence.clip": "Clip preparation overhead",
    "evidence.frames": "Prepare frame evidence",
    "evidence.transcript": "Prepare transcript evidence",
    "evidence.extract": "Assemble evidence bundle",
    "evidence.pipeline": "Evidence orchestration",
    "qa.total": "Question-answering orchestration",
    "safety.triage": "Question safety screening",
    "generation.grounding_validation": "Generation / validation logic",
    "generation.structured": "Structured response handling",
    "transcript.load": "Read cached transcripts",
}
for s in t["spans"]:
    buckets[s["name"]] += s["exclusive_ms"]
remaining = total - sum(buckets.values())
assert remaining >= -0.02
rows = [
    {"component": labels.get(k, k), "exclusive_ms": v, "percent": 100 * v / total, "span_name": k}
    for k, v in buckets.items()
]
rows.append(
    {
        "component": "HTTP / other uninstrumented time",
        "exclusive_ms": max(0, remaining),
        "percent": 100 * max(0, remaining) / total,
        "span_name": "residual",
    }
)
rows.sort(key=lambda r: r["exclusive_ms"], reverse=True)
out = p / "paper-analysis"
out.mkdir(exist_ok=True)
colors = [
    "#D55E00"
    if r["span_name"] == "model.voyager"
    else "#0072B2"
    if r["span_name"].startswith(("video.", "model.clip"))
    else "#009E73"
    if r["span_name"].startswith(("retrieval.", "localization.", "model.text", "transcript."))
    else "#777777"
    for r in rows
]
plt.rcParams.update(
    {"font.family": "DejaVu Serif", "font.size": 8, "pdf.fonttype": 42, "svg.fonttype": "none"}
)
from matplotlib.lines import Line2D
from matplotlib.ticker import NullLocator

fig = plt.figure(figsize=(7.16, 6.8), facecolor="white")
# Four independent columns share the same row coordinates.
bottom, height = 0.23, 0.67
label_ax = fig.add_axes([0.02, bottom, 0.425, height])
ax = fig.add_axes([0.465, bottom, 0.305, height], sharey=label_ax)
time_ax = fig.add_axes([0.79, bottom, 0.10, height], sharey=label_ax)
share_ax = fig.add_axes([0.91, bottom, 0.075, height], sharey=label_ax)
axes = [label_ax, ax, time_ax, share_ax]
y = list(range(len(rows)))
vals = [r["exclusive_ms"] for r in rows]
for a in axes:
    a.set_ylim(len(rows) - 0.45, -0.65)
for a in [label_ax, time_ax, share_ax]:
    a.set_xlim(0, 1)
    a.axis("off")
number_artists = []
for i, r in enumerate(rows):
    weight = "normal"
    label_ax.text(
        0.01, i, r["component"], ha="left", va="center", fontsize=8, color="#222222", weight=weight
    )
    for a, text in [
        (time_ax, f"{r['exclusive_ms']:,.3f}"),
        (share_ax, "<0.001" if r["percent"] < 0.001 else f"{r['percent']:.3f}"),
    ]:
        artist = a.text(
            0.98,
            i,
            text,
            ha="right",
            va="center",
            fontsize=8,
            fontfamily="DejaVu Serif",
            weight=weight,
            color="#222222",
        )
        number_artists.append((a, artist))
ax.set_xscale("log")
ax.set_xlim(0.01, 20000)
ax.hlines(y, 0.01, vals, color=colors, linewidth=0.7, alpha=0.6, zorder=2)
ax.scatter(vals, y, c=colors, s=12, edgecolors="white", linewidth=0.6, zorder=3)
ax.set_yticks([])
ax.set_xticks(
    [0.01, 0.1, 1, 10, 100, 1000, 10000], ["0.01", "0.1", "1", "10", "100", r"$10^3$", r"$10^4$"]
)
ax.xaxis.set_minor_locator(NullLocator())
ax.tick_params(axis="x", labelsize=7.5, length=3, pad=4, color="#94a3b8")
ax.set_xlabel("Exclusive elapsed time (ms)", labelpad=6, fontsize=8, color="#334155")
ax.grid(axis="x", which="major", color="#dce2e8", linewidth=0.7, zorder=1)
ax.spines[["top", "right", "left"]].set_visible(False)
ax.spines["bottom"].set_color("#94a3b8")
for a, title, alignment, x in [
    (label_ax, "Component", "left", 0.01),
    (ax, "Duration (log scale)", "left", 0),
    (time_ax, "Time (ms)", "right", 0.98),
    (share_ax, "Share (%)", "right", 0.98),
]:
    a.text(
        x,
        1.025,
        title,
        transform=a.transAxes,
        ha=alignment,
        va="bottom",
        fontsize=8,
        weight="normal",
        color="#222222",
    )
legend = [
    Line2D(
        [0],
        [0],
        marker="o",
        color="none",
        markerfacecolor=c,
        markeredgecolor="none",
        markersize=3.5,
        label=l,
    )
    for c, l in [
        ("#D55E00", "Remote model"),
        ("#0072B2", "Video / visual processing"),
        ("#009E73", "Text / retrieval"),
        ("#777777", "Coordination / other"),
    ]
]
fig.legend(
    handles=legend,
    loc="upper left",
    bbox_to_anchor=(0.012, 0.995),
    ncol=4,
    frameon=False,
    fontsize=7.5,
    handletextpad=0.3,
    columnspacing=1.2,
)
# Single academic caption; wrap using measured font widths, not character counts.
caption = (
    f"Fig. 1. Backend latency for test sample 2711 (n = 1; {total/1000:.3f} s): remote LLM, "
    "frame decoding, and clip extraction contribute 61.174%, 18.541%, and 13.180%, respectively. "
    "Exclusive durations subtract child spans and combine repeated calls; the residual covers uninstrumented time, "
    "and remote LLM time includes network and provider waiting. "
    "The first request reused disk caches; startup, Next.js, and browser rendering are excluded."
)
fig.canvas.draw()
renderer = fig.canvas.get_renderer()
probe = fig.text(0, 0, "", fontsize=8)
lines = []
line = ""
for word in caption.split():
    candidate = (line + " " + word).strip()
    probe.set_text(candidate)
    if probe.get_window_extent(renderer).width > fig.bbox.width * 0.96:
        lines.append(line)
        line = word
    else:
        line = candidate
lines.append(line)
probe.remove()
caption_artist = fig.text(
    0.02,
    0.125,
    "\n".join(lines),
    fontsize=8,
    linespacing=1.25,
    color="#222222",
    va="top",
    ha="left",
)
fig.canvas.draw()
renderer = fig.canvas.get_renderer()
for a, artist in number_artists:
    box = artist.get_window_extent(renderer)
    cell = a.get_window_extent(renderer)
    assert box.x0 >= cell.x0 and box.x1 <= cell.x1, "Numeric column overflow"
for artist in label_ax.texts:
    if artist.get_transform() == label_ax.transData:
        assert (
            artist.get_window_extent(renderer).x1 < ax.get_window_extent(renderer).x0
        ), "Component label overlaps plot"
for a in [time_ax, share_ax]:
    ends = [artist.get_window_extent(renderer).x1 for owner, artist in number_artists if owner is a]
    assert max(ends) - min(ends) < 0.01, "Numeric values are not aligned"
# Validate every text boundary and adjacent label/column row separation.
from matplotlib.text import Text

for artist in fig.findobj(Text):
    if not artist.get_visible() or not artist.get_text():
        continue
    box = artist.get_window_extent(renderer)
    assert fig.bbox.contains(box.x0, box.y0) and fig.bbox.contains(
        box.x1, box.y1
    ), f"Text outside figure: {artist.get_text()}"
for column in [label_ax, time_ax, share_ax]:
    cells = [
        artist.get_window_extent(renderer)
        for artist in column.texts
        if artist.get_transform() == column.transData
    ]
    for first, second in zip(cells, cells[1:], strict=False):
        assert not first.overlaps(second), "Overlapping component rows"
assert (
    caption_artist.get_window_extent(renderer).y1 < ax.xaxis.label.get_window_extent(renderer).y0
), "Caption overlaps axis label"
for ext in ["png", "pdf", "svg"]:
    fig.savefig(out / f"combined-components.{ext}", dpi=600, facecolor="white")
print("Layout verified: two right-aligned numeric columns; all values fit their fixed-width cells.")
f = go.Figure(
    go.Scatter(
        x=vals,
        y=[r["component"] for r in rows],
        mode="markers",
        marker=dict(size=11, color=colors),
        customdata=[[r["percent"], r["span_name"]] for r in rows],
        hovertemplate="%{y}<br>Exclusive: %{x:.3f} ms<br>Share: %{customdata[0]:.4f}%<br>Raw span: %{customdata[1]}<extra></extra>",
    )
)
f.update_layout(
    title="All backend components · exclusive time · n = 1<br><sup>Log scale: each step is ×10. Next.js, browser and startup excluded. Hover for values.</sup>",
    template="plotly_white",
    height=1000,
    margin=dict(l=350, r=50, t=90, b=100),
    xaxis=dict(type="log", title="Exclusive duration (ms); logarithmic scale"),
    yaxis=dict(autorange="reversed"),
    font=dict(size=14),
)
f.write_html(out / "combined-components.html", include_plotlyjs=True)
with (out / "combined-components.csv").open("w", newline="") as file:
    writer = csv.DictWriter(file, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
assert abs(sum(r["exclusive_ms"] for r in rows) - total) < 0.02
print(
    "Verified accounting:", sum(r["exclusive_ms"] for r in rows), "ms;", len(rows), "component rows"
)
