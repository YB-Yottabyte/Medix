"""Render measured request spans as a time-ordered flame chart, without dependencies.

Horizontal width = elapsed time. Rows = parent/child depth. Overlapping siblings
get separate lanes. This is a request-span chart, not a sampled CPU profile.
"""

import html
import json
from pathlib import Path


def render(trace, folder, sample_id, outcome):
    folder = Path(folder)
    spans = trace["spans"]
    by_id = {s["span_id"]: s for s in spans}

    def depth(span):
        seen = {span["span_id"]}
        parent = span.get("parent_id")
        level = 1
        while parent in by_id:
            if parent in seen:
                raise ValueError("Cyclic span parents")
            seen.add(parent)
            level += 1
            parent = by_id[parent].get("parent_id")
        return level

    rows = [
        {
            "name": "Backend request",
            "start_ms": 0,
            "duration_ms": trace["total_ms"],
            "status": trace["status"],
            "depth": 0,
        }
    ]
    lanes = {}
    for span in sorted(spans, key=lambda s: (s["start_ms"], -s["duration_ms"])):
        d = depth(span)
        ends = lanes.setdefault(d, [])
        lane = next((i for i, end in enumerate(ends) if end <= span["start_ms"]), len(ends))
        if lane == len(ends):
            ends.append(0)
        ends[lane] = span["start_ms"] + span["duration_ms"]
        rows.append({**span, "depth": d, "lane": lane})
    offsets = {0: 0}
    count = 1
    for d in sorted(lanes):
        offsets[d] = count
        count += len(lanes[d])
    width, left, right, top, row_height = 1440, 24, 24, 130, 38
    plot_width = width - left - right
    height = top + row_height * count + 88
    total = max(trace["total_ms"], 0.001)
    colors = {
        "retrieval": "#2563eb",
        "model": "#c2410c",
        "generation": "#7c3aed",
        "localization": "#0f766e",
        "video": "#0369a1",
        "evidence": "#4d7c0f",
    }
    esc = lambda value: html.escape(str(value), quote=True)
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="Medix request flame chart">',
        "<style>text{font-family:Arial,sans-serif} .bar:hover{stroke:#0f172a;stroke-width:2}</style>",
        f'<rect width="{width}" height="{height}" fill="#f8fafc"/>',
        f'<text x="24" y="32" font-size="22" fill="#0f172a">Medix · test {esc(sample_id)} · {esc(outcome)}</text>',
        f'<text x="24" y="58" font-size="14" fill="#334155">Backend {total/1000:.3f}s · first request after startup · startup excluded</text>',
        f'<text x="24" y="80" font-size="12" fill="#475569">Request ID: {esc(trace["request_id"])}</text>',
    ]
    for i in range(9):
        x = left + plot_width * i / 8
        svg.extend(
            [
                f'<line x1="{x}" x2="{x}" y1="120" y2="{height-64}" stroke="#cbd5e1"/>',
                f'<text x="{x}" y="110" text-anchor="{"end" if i == 8 else "start"}" font-size="12" fill="#475569">{total*i/8000:.2f}s</text>',
            ]
        )
    for i, row in enumerate(rows):
        x = left + row["start_ms"] / total * plot_width
        y = top + (offsets[row["depth"]] + row.get("lane", 0)) * row_height
        w = row["duration_ms"] / total * plot_width
        color = (
            "#b91c1c"
            if row["status"] == "error"
            else colors.get(row["name"].split(".")[0], "#475569")
        )
        label = f'{row["name"]} · {row["duration_ms"]/1000:.3f}s'
        tip = f'{label}; start {row["start_ms"]/1000:.3f}s; status {row["status"]}' + (
            f'; exclusive {row["exclusive_ms"]/1000:.3f}s' if "exclusive_ms" in row else ""
        )
        # No artificial widening: tiny spans remain true to their measured duration.
        short = label[: max(0, int((w - 12) / 7))] if w >= 70 else ""
        if short and short != label:
            short = short[:-1] + "…"
        svg.extend(
            [
                f'<clipPath id="clip{i}"><rect x="{x}" y="{y}" width="{w}" height="30"/></clipPath>',
                f'<g class="bar"><title>{esc(tip)}</title><rect x="{x}" y="{y}" width="{w}" height="30" rx="3" fill="{color}"/>',
                f'<text x="{x+6}" y="{y+20}" font-size="12" fill="white" clip-path="url(#clip{i})">{esc(short)}</text></g>',
            ]
        )
    svg.extend(
        [
            f'<text x="24" y="{height-34}" font-size="13" fill="#475569">Width = elapsed time; lower rows = nested work. Overlapping durations must not be added.</text>',
            f'<text x="24" y="{height-14}" font-size="12" fill="#475569">Blank space is uninstrumented time. Remote model spans include network and provider wait. Hover for details.</text>',
            "</svg>",
        ]
    )
    image = "\n".join(svg)
    (folder / "flame-chart.svg").write_text(image)
    table = "".join(
        f'<tr><td>{esc(r["name"])}</td><td>{r["start_ms"]:.3f}</td><td>{r["duration_ms"]:.3f}</td><td>{esc(r.get("exclusive_ms", "—"))}</td><td>{esc(r["status"])}</td></tr>'
        for r in rows
    )
    (folder / "flame-chart.html").write_text(
        '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Medix first-question flame chart</title><style>body{margin:24px;font:15px system-ui;background:#f8fafc;color:#0f172a}svg{width:100%;min-width:1000px}section{overflow:auto}table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:8px;border-bottom:1px solid #ddd}input{width:280px}button{margin:12px}</style>"
        "<h1>One-question backend timing</h1><p>Zoom horizontally, then hover a bar for its timing. The table retains tiny spans.</p>"
        '<label>Zoom <input type="range" min="1" max="8" step=".25" value="1" oninput="document.querySelector(\'svg\').style.width=(this.value*100)+\'%\'"></label>'
        "<section>"
        + image
        + "</section><table><tr><th>Span</th><th>Start (ms)</th><th>Duration (ms)</th><th>Exclusive (ms)</th><th>Status</th></tr>"
        + table
        + "</table>"
    )
    # Perfetto/Chrome Trace compatible export, with separate lanes for concurrency.
    events = [
        {
            "name": r["name"],
            "cat": "backend",
            "ph": "X",
            "pid": 1,
            "tid": offsets[r["depth"]] + r.get("lane", 0),
            "ts": r["start_ms"] * 1000,
            "dur": r["duration_ms"] * 1000,
            "args": {"status": r["status"], "parent_id": r.get("parent_id")},
        }
        for r in rows
    ]
    (folder / "trace-events.json").write_text(json.dumps({"traceEvents": events}))
