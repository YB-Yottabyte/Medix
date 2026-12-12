"""Build the paper's anonymous pipeline figure (repaired Medix) from medix_pipeline.svg.

Same hand-drawn style as make_pipeline_v2.py, but for a double-blind paper: no lab, university, cluster or
hosted-model names or logos; no "testing" panel. Shows the repaired system: top-30 search, text-only moment,
learned source selector with the fine-tuned reranker, source gate (warn or abstain), no second-video retry.

    python3 development/figures/make_pipeline_paper.py development/figures/medix_pipeline.svg \
        development/figures/medix_pipeline_paper.svg
Then print to PDF with headless Chrome (see development/paper/chil2027/README.md).
"""

import re
import sys
from pathlib import Path

src = Path(sys.argv[1]).read_text()
out_path = Path(sys.argv[2])
W, H = 2400, 1100
FONT = "'Comic Sans MS', 'Comic Neue', cursive"
INK = "#1A1A1A"
NEW, CHG, GONE = "#F08A4B", "#E9B23A", "#9A9A9A"
S = f'stroke="{INK}" stroke-width="3.2" stroke-linejoin="round" stroke-linecap="round"'

groups = {}
for line in src.split("\n"):
    m = re.match(r'<g id="([^"]+)">', line)
    if m:
        groups[m.group(1)] = line
defs = re.search(r"<defs>.*?</defs>", src, re.S).group(0)


def move(g, dx, dy=0, opacity=None):
    op = f' opacity="{opacity}"' if opacity is not None else ""
    return f'<g transform="translate({dx} {dy})"{op}>{g}</g>'


def text(x, y, s, size=25, color="#111111", anchor="middle", weight="bold"):
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return (
        f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" font-family="{FONT}" '
        f'font-weight="{weight}" fill="{color}">{s}</text>'
    )


def tile(x, y, ring=None, dashed=False):
    stroke = f'stroke="{ring}" stroke-width="4.5"' if ring else 'stroke="#D2D2D2" stroke-width="2"'
    dash = ' stroke-dasharray="10 7"' if dashed else ""
    return (
        f'<rect x="{x + 3}" y="{y + 5}" width="120" height="120" rx="26.4" fill="#E4E4E4"/>'
        f'<rect x="{x}" y="{y}" width="120" height="120" rx="26.4" fill="#FFFFFF" {stroke}{dash}/>'
    )


def pill(x, y, label, color, ink="#FFFFFF"):
    w = 14 + 11.5 * len(label)
    return (
        f'<rect x="{x - 16}" y="{y - 15}" width="{w}" height="28" rx="14" fill="{color}" stroke="#FFFFFF" stroke-width="2.5"/>'
        + text(x - 16 + w / 2, y + 5, label, size=16, color=ink)
    )


def labels(cx, y_tile, title, sub, sub_color="#333333", sub_hi=None, size=25):
    out = text(cx, y_tile + 158, title, size=size)
    if sub_hi:
        w = 11 * len(sub) + 18
        out += f'<rect x="{cx - w / 2}" y="{y_tile + 168}" width="{w}" height="26" rx="8" fill="{sub_hi}" opacity="0.35"/>'
    return out + text(cx, y_tile + 185, sub, size=18, color=sub_color)


def arrow(d, color="#3FBFA4", head="head-teal", dashed=False, width=7):
    dash = ' stroke-dasharray="14 10"' if dashed else ""
    return (
        f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linecap="round"{dash} '
        f'marker-end="url(#{head})"/>'
    )


def strip_labels(g):
    """Drop a stage group's title/subtitle texts (we redraw them)."""
    return re.sub(
        r'<text x="[\d.]+" y="(?:5[0-9]{2}|8[0-9]{2}|9[0-9]{2}|2[0-9]{2})(?:\.0)?"[^>]*>[^<]*</text>',
        "",
        g,
    )


def ring(x, y, color):
    return f'<rect x="{x}" y="{y}" width="120" height="120" rx="26.4" fill="none" stroke="{color}" stroke-width="4.5"/>'


parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">']
extra_markers = (
    f'<marker id="head-new" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="4.2" markerHeight="4.2" '
    f'orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 Z" fill="{NEW}"/></marker>'
)
parts.append(defs.replace("</defs>", extra_markers + "</defs>"))
parts.append(f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>')
parts.append(
    f'<text transform="translate(44 170) rotate(-90)" text-anchor="middle" font-size="27" font-family="{FONT}" font-weight="bold" fill="#111111">Prepare Once</text>'
)
parts.append(
    f'<text transform="translate(44 745) rotate(-90)" text-anchor="middle" font-size="27" font-family="{FONT}" font-weight="bold" fill="#111111">Answer a Question</text>'
)

# ---- legend
lx, ly = 720, 752
parts.append(
    f'<rect x="{lx}" y="{ly}" width="680" height="64" rx="16" fill="#FAFAF7" stroke="#D2D2D2" stroke-width="2"/>'
)
parts.append(text(lx + 22, ly + 40, "Repair:", size=20, anchor="start"))
parts.append(
    pill(lx + 122, ly + 32, "NEW", NEW) + text(lx + 178, ly + 38, "added", size=17, anchor="start")
)
parts.append(
    pill(lx + 272, ly + 32, "CHANGED", CHG, ink=INK)
    + text(lx + 388, ly + 38, "tuned", size=17, anchor="start")
)
parts.append(
    pill(lx + 470, ly + 32, "REMOVED", GONE)
    + text(lx + 586, ly + 38, "dropped", size=17, anchor="start")
)

# ---- prepare-once row
for gid in (
    "stage-videos",
    "stage-transcripts",
    "stage-embeddings",
    "arrow-videos-transcripts",
    "arrow-transcripts-embeddings",
    "arrow-embeddings-retrieval",
):
    parts.append(groups[gid])

# NEW: selector training (tile at 1240, 90)
tx, ty = 1240, 90
parts.append(tile(tx, ty, ring=NEW))
parts.append(
    f'<rect x="{tx + 24}" y="{ty + 18}" width="72" height="86" rx="8" fill="#FFF6DC" {S}/>'
)
for i, ok in enumerate((True, False, True, True)):
    yy = ty + 36 + i * 19
    parts.append(f'<line x1="{tx + 36}" y1="{yy}" x2="{tx + 66}" y2="{yy}" {S}/>')
    if ok:
        parts.append(
            f'<path d="M{tx + 73} {yy} l5 5 l9 -10" fill="none" stroke="#2E9E5B" stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/>'
        )
    else:
        parts.append(
            f'<path d="M{tx + 74} {yy - 5} l9 9 M{tx + 83} {yy - 5} l-9 9" stroke="#E0302A" stroke-width="3.6" stroke-linecap="round"/>'
        )
parts.append(pill(tx + 8, ty + 4, "NEW", NEW))
parts.append(labels(1300, ty, "Selector Training", "2,710 train questions"))
parts.append(text(1300, ty + 209, "reranker fine-tuned on near-misses", size=15, color="#555555"))
parts.append(arrow("M1300 318 V376", color="#8DB088", head="head-sage"))
parts.append(text(1316, 356, "reranker + selector + threshold", size=19, anchor="start"))

# ---- main row
for gid in (
    "stage-question",
    "stage-api",
    "arrow-question-api",
    "arrow-api-safety",
    "arrow-safety-retrieval",
    "arrow-retrieval-moment",
    "stage-911",
    "arrow-safety-911",
):
    parts.append(groups[gid])

# CHANGED: safety filter (instructional vs emergency)
parts.append(strip_labels(groups["stage-safety"]))
parts.append(ring(550, 390, CHG) + pill(558, 394, "CHANGED", CHG, ink=INK))
parts.append(labels(610, 390, "Safety Filter", "first aid allowed", sub_hi=CHG))

# CHANGED: retrieval (top 30)
parts.append(strip_labels(groups["stage-retrieval"]))
parts.append(ring(780, 390, CHG) + pill(788, 394, "CHANGED", CHG, ink=INK))
parts.append(labels(840, 390, "Video Search", "top 30 (was 5)", sub_hi=CHG))

# CHANGED: moment finding, CLIP off
parts.append(strip_labels(groups["stage-moment"]))
parts.append(ring(1010, 390, CHG))
parts.append(
    '<path d="M1104 380 l36 36 M1140 380 l-36 36" stroke="#E0302A" stroke-width="6" stroke-linecap="round"/>'
)
parts.append(pill(1018, 394, "CHANGED", CHG, ink=INK))
parts.append(labels(1070, 390, "Moment Finding", "text only, 90 s", sub_hi=CHG))
parts.append(text(1070, 602, "image check (CLIP) off", size=15, color="#555555"))

# NEW: source selector (tile 1240, 390)
vx, vy = 1240, 390
parts.append(tile(vx, vy, ring=NEW))
for i, fill in enumerate(("#D8F0DA", "#FFFFFF", "#FFFFFF")):
    yy = vy + 20 + i * 28
    parts.append(f'<rect x="{vx + 36}" y="{yy}" width="64" height="21" rx="6" fill="{fill}" {S}/>')
    parts.append(
        f'<circle cx="{vx + 24}" cy="{yy + 10.5}" r="9" fill="#FFFFFF" {S}/>'
        + text(vx + 24, yy + 16, str(i + 1), size=13, color=INK)
    )
    parts.append(
        f'<line x1="{vx + 45}" y1="{yy + 10.5}" x2="{vx + 78}" y2="{yy + 10.5}" stroke="{INK}" stroke-width="2.4" stroke-linecap="round"/>'
    )
parts.append(
    f'<path d="M{vx + 82} {vy + 30} l5 5 l9 -10" fill="none" stroke="#2E9E5B" stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/>'
)
parts.append(f'<rect x="{vx + 30}" y="{vy + 100}" width="60" height="6" rx="3" fill="#E7A0C0"/>')
parts.append(pill(vx + 8, vy + 4, "NEW", NEW))
parts.append(labels(1300, vy, "Source Selector", "reranker · 12 features"))
parts.append(text(1300, 602, "picks 1 of 20 videos", size=15, color="#555555"))

# NEW: source gate (tile 1470, 390)
cx0, cy0 = 1470, 390
gx, gy = cx0 + 60, cy0 + 78
parts.append(tile(cx0, cy0, ring=NEW))
parts.append(
    f'<path d="M{gx - 40} {gy} A40 40 0 0 1 {gx - 20} {gy - 34.6}" fill="none" stroke="#F3A0A0" stroke-width="12"/>'
    f'<path d="M{gx - 20} {gy - 34.6} A40 40 0 0 1 {gx + 20} {gy - 34.6}" fill="none" stroke="#F7D488" stroke-width="12"/>'
    f'<path d="M{gx + 20} {gy - 34.6} A40 40 0 0 1 {gx + 40} {gy}" fill="none" stroke="#A3D69F" stroke-width="12"/>'
    f'<path d="M{gx - 46} {gy} A46 46 0 0 1 {gx + 46} {gy}" fill="none" {S}/>'
    f'<line x1="{gx}" y1="{gy}" x2="{gx + 26}" y2="{gy - 30}" stroke="{INK}" stroke-width="4" stroke-linecap="round"/>'
    f'<circle cx="{gx}" cy="{gy}" r="6" fill="{INK}"/>'
    f'<line x1="{gx - 50}" y1="{gy + 12}" x2="{gx + 50}" y2="{gy + 12}" {S}/>'
)
parts.append(text(gx, gy + 34, "0.99", size=15, color=INK))
parts.append(pill(cx0 + 8, cy0 + 4, "NEW", NEW))
parts.append(labels(1530, cy0, "Source Gate", "selector confidence"))

parts.append("<g>" + arrow("M1142 450 H1228") + "</g>")
parts.append("<g>" + arrow("M1372 450 H1458") + "</g>")
parts.append("<g>" + arrow("M1602 450 H1688") + text(1645, 432, "sure", size=19) + "</g>")

# right part (+460): evidence, answer writing, citation check
for gid in (
    "stage-evidence",
    "stage-citation",
    "arrow-evidence-llm",
    "arrow-llm-citation",
    "arrow-citation-answer",
):
    parts.append(move(groups[gid], 460))

# answer writing: generic icon, no hosted-service logo or name
llm = re.sub(r"<image [^>]*/>", "", strip_labels(groups["stage-llm"]))
parts.append(move(llm, 460))
bx, by = 1930, 390
parts.append(
    f'<path d="M{bx + 22} {by + 30} h76 a10 10 0 0 1 10 10 v40 a10 10 0 0 1 -10 10 h-44 l-18 16 v-16 h-14 '
    f'a10 10 0 0 1 -10 -10 v-40 a10 10 0 0 1 10 -10 z" fill="#E3ECFB" {S}/>'
)
for i, wdt in enumerate((52, 40, 46)):
    parts.append(
        f'<line x1="{bx + 34}" y1="{by + 46 + i * 14}" x2="{bx + 34 + wdt}" y2="{by + 46 + i * 14}" stroke="{INK}" stroke-width="3" stroke-linecap="round"/>'
    )
parts.append(
    f'<path d="M{bx + 98} {by + 14} l4 10 l10 4 l-10 4 l-4 10 l-4 -10 l-10 -4 l10 -4 z" fill="#F7D488" stroke="{INK}" stroke-width="2"/>'
)
parts.append(labels(1990, by, "Answer Writing", "27B open model · temp. 0"))

# model abstains -> I'm not sure (directly; no retry)
parts.append(move(groups["stage-notsure"], 860))
parts.append(arrow("M1990 612 V716") + text(2006, 668, "not sure", size=21, anchor="start"))

# REMOVED: second-video retry, faded under Evidence
retry = strip_labels(groups["stage-retry"])
parts.append(move(retry, 345, 0, opacity=0.35))
parts.append(
    f'<rect x="1700" y="730" width="120" height="120" rx="26.4" fill="none" stroke="{GONE}" stroke-width="4" stroke-dasharray="10 7"/>'
)
parts.append(
    '<path d="M1722 752 l76 76 M1798 752 l-76 76" stroke="#E0302A" stroke-width="6" stroke-linecap="round" opacity="0.8"/>'
)
parts.append(pill(1708, 734, "REMOVED", GONE))
parts.append(text(1760, 888, "Video #2 Retry", size=23, color="#777777"))
parts.append(text(1760, 915, 'turned most "not sure"', size=16, color="#777777"))
parts.append(text(1760, 936, "into wrong answers", size=16, color="#777777"))

# CHANGED: cited answer may carry a warning
ans = strip_labels(groups["stage-answer"])
parts.append(f'<g transform="translate(460 0)">{ans}</g>')
parts.append(pill(2160, 722, "CHANGED", CHG, ink=INK))
parts.append(text(2220, 892, "Cited Answer", size=28))
w = 11 * len("+ ⚠ warning if unsure") + 18
parts.append(
    f'<rect x="{2220 - w / 2}" y="{904}" width="{w}" height="26" rx="8" fill="{CHG}" opacity="0.35"/>'
)
parts.append(text(2220, 923, "+ ⚠ warning if unsure", size=18, color="#333333"))
parts.append(text(2220, 947, "steps + [1] video links", size=16, color="#555555"))

# NEW: warn or abstain under the gate (tile 1470, 730)
nx, ny = 1470, 730
parts.append(tile(nx, ny, ring=NEW))
parts.append(
    f'<path d="M{nx + 60} {ny + 22} L{nx + 104} {ny + 98} H{nx + 16} Z" fill="#FFE08A" {S}/>'
)
parts.append(text(nx + 60, ny + 88, "!", size=44, color=INK))
parts.append(pill(nx + 8, ny + 4, "NEW", NEW))
parts.append(labels(1530, ny, "Warn or Abstain", "names the 2 closest videos"))
parts.append(arrow("M1530 612 V716", color=NEW, head="head-new"))
parts.append(text(1514, 668, "unsure", size=19, anchor="end"))
parts.append(arrow("M1600 728 Q1700 650 1738 590", color=NEW, head="head-new"))
parts.append(text(1648, 628, "warn", size=17, anchor="start"))

# chat row and the long return arrow
parts.append(groups["stage-chat"])
parts.append(
    f'<text x="150" y="940" text-anchor="middle" font-size="16" font-family="{FONT}" font-weight="bold" fill="#333333">also shows "not sure" or 911</text>'
)
parts.append(
    "<g>"
    + arrow("M2220 968 V1040 H300 V790 H222")
    + text(1260, 1028, "sent back and shown in the chat", size=21)
    + "</g>"
)

parts.append("</svg>")
svg = "\n".join(parts)
for banned in ("ASU", "Sol", "Voyager", "Arizona"):
    assert not re.search(rf">[^<]*\b{banned}\b[^<]*<", svg), f"name left in figure: {banned}"
out_path.write_text(svg.rstrip("\n") + "\n")
print("wrote", out_path)
