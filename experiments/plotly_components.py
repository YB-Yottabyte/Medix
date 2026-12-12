import json
import sys
from pathlib import Path

import plotly.graph_objects as go
import plotly.io as pio

p = Path(sys.argv[1]).resolve()
trace = json.loads((p / "trace.json").read_text())
sections = [
    (
        "Retrieve candidate videos",
        {
            "retrieval.transcript": "Complete retrieval (parent)",
            "retrieval.metadata": "Metadata search (nested)",
        },
    ),
    ("Encode text", {"model.text_embedding_inference": "Text embedding inference"}),
    (
        "Locate transcript segments",
        {
            "localization.transcript": "Transcript matching (parent)",
            "localization.window_features": "Window features (nested)",
            "transcript.load": "Read cached transcript",
        },
    ),
    ("Decode video frames", {"video.frame_decode": "Decode frame"}),
    ("Compare frames and question", {"model.clip_similarity": "CLIP similarity scoring"}),
    (
        "Prepare evidence",
        {
            "evidence.extract": "Evidence bundle (parent)",
            "evidence.transcript": "Transcript evidence",
            "evidence.frames": "Frame evidence",
            "video.clip_extract": "Extract clip with FFmpeg",
        },
    ),
    (
        "Generate backend answer",
        {
            "generation.grounding_validation": "Generation + validation (parent)",
            "generation.structured": "Structured generation (nested)",
            "model.voyager": "Remote LLM request (nested)",
        },
    ),
]
intro = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Medix component analysis</title><style>body{font:16px/1.6 Arial;max-width:1400px;margin:32px auto;padding:0 24px;color:#172535}section{border-top:1px solid #ddd;margin-top:30px}</style><h1>Medix: individual component timings</h1><p>Test sample 2711 · n = 1 · backend only · startup excluded</p><p>Each row is a measured call. Bar position shows when it ran; width shows elapsed time. Hover for exact timings, drag to zoom, double-click to reset. Panels have independent time ranges. Parent durations include their children: do not sum them.</p><h2>From question to displayed answer</h2><p>Browser → Next.js validation, session and history → intent routing / contextualization → FastAPI → candidate retrieval → transcript windows → decoded frames → CLIP comparison → evidence preparation → backend LLM / validation → Next.js evidence selection / answer writing / verification → response delivery → browser display.</p><p><strong>Next.js and browser times are not available in this backend-only test.</strong> Next.js may make additional LLM calls. A shared request ID links traces but does not synchronize their clocks.</p><ol><li>Retrieve videos: search metadata and transcript text for candidates.</li><li>Encode text: convert question/text windows to numerical vectors. These calls occur in retrieval and localization, not in a separate sequential phase.</li><li>Locate segments: compare the question with transcript windows to find relevant times.</li><li>Decode frames: extract images from candidate videos.</li><li>CLIP: score image–question similarity. This model does not write the answer.</li><li>Prepare evidence: collect supporting passages, images and a video clip.</li><li>Generate: call the remote LLM and validate structured claims; enclosing parent bars include the remote call.</li></ol>"""
for n, (title, names) in enumerate(sections):
    fig = go.Figure()
    counts = {}
    for s in sorted(trace["spans"], key=lambda s: s["start_ms"]):
        if s["name"] not in names:
            continue
        key = s["name"]
        counts[key] = counts.get(key, 0) + 1
        fig.add_trace(
            go.Bar(
                x=[s["duration_ms"] / 1000],
                base=[s["start_ms"] / 1000],
                y=[names[key] + " · " + str(counts[key])],
                orientation="h",
                showlegend=False,
                marker_color=["#0072B2", "#009E73", "#CC79A7", "#D55E00"][
                    list(names).index(key) % 4
                ],
                customdata=[
                    [s["start_ms"], s["duration_ms"], s["exclusive_ms"], key, s["parent_id"]]
                ],
                hovertemplate="%{y}<br>Start: %{customdata[0]:.3f} ms<br>Inclusive: %{customdata[1]:.3f} ms<br>Exclusive: %{customdata[2]:.3f} ms<br>Span: %{customdata[3]}<br>Parent: %{customdata[4]}<extra></extra>",
            )
        )
    fig.update_layout(
        title=f"{n+1}. {title}",
        template="plotly_white",
        font=dict(family="Arial", size=14),
        height=max(350, 44 * len(fig.data) + 120),
        margin=dict(l=350, r=35, t=70, b=60),
        barmode="overlay",
        yaxis=dict(autorange="reversed"),
        xaxis_title="Elapsed time since backend request began (s)",
        dragmode="zoom",
    )
    intro += (
        "<section>"
        + pio.to_html(
            fig,
            full_html=False,
            include_plotlyjs=n == 0,
            config={"displaylogo": False, "toImageButtonOptions": {"format": "svg"}},
        )
        + "</section>"
    )
intro += "<p>These are wall-clock spans, not CPU samples. Remote request time includes network and provider wait. The outcome “answered” does not establish correctness.</p>"
(p / "paper-analysis" / "component-dashboard.html").write_text(intro)
print("Generated seven Plotly panels from the original trace.")
