"""Build medix_pipeline_v2.svg from medix_pipeline.svg: same style, with this month's changes highlighted."""

import re
import sys
from pathlib import Path

src = Path(sys.argv[1]).read_text()
out_path = Path(sys.argv[2])
W, H = 2400, 1100
FONT = "'Comic Sans MS', 'Comic Neue', cursive"
INK = "#1A1A1A"
NEW, CHG, TEST = "#F08A4B", "#E9B23A", "#7B6FD6"
S = f'stroke="{INK}" stroke-width="3.2" stroke-linejoin="round" stroke-linecap="round"'

groups = {}
for line in src.split("\n"):
    m = re.match(r'<g id="([^"]+)">', line)
    if m:
        groups[m.group(1)] = line
defs = re.search(r"<defs>.*?</defs>", src, re.S).group(0)


def move(gid, dx, dy=0):
    return f'<g transform="translate({dx} {dy})">{groups[gid]}</g>'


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


def labels(cx, y_tile, title, sub, sub_color="#333333", sub_hi=None):
    out = text(cx, y_tile + 158, title)
    if sub_hi:  # highlighted subtitle: soft marker band behind it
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


parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">']
extra_markers = (
    f'<marker id="head-new" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="4.2" markerHeight="4.2" '
    f'orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 Z" fill="{NEW}"/></marker>'
    f'<marker id="head-test" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="4.6" markerHeight="4.6" '
    f'orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 Z" fill="{TEST}"/></marker>'
)
parts.append(defs.replace("</defs>", extra_markers + "</defs>"))
parts.append(f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>')
parts.append(
    f'<text transform="translate(44 170) rotate(-90)" text-anchor="middle" font-size="27" font-family="{FONT}" font-weight="bold" fill="#111111">Prepare Once</text>'
)
parts.append(
    f'<text transform="translate(44 745) rotate(-90)" text-anchor="middle" font-size="27" font-family="{FONT}" font-weight="bold" fill="#111111">Answer a Question</text>'
)

# ---- legend (bottom middle, empty space)
lx, ly = 720, 752
parts.append(
    f'<rect x="{lx}" y="{ly}" width="650" height="64" rx="16" fill="#FAFAF7" stroke="#D2D2D2" stroke-width="2"/>'
)
parts.append(text(lx + 22, ly + 40, "What changed:", size=20, anchor="start"))
parts.append(
    pill(lx + 196, ly + 32, "NEW", NEW) + text(lx + 252, ly + 38, "added", size=17, anchor="start")
)
parts.append(
    pill(lx + 346, ly + 32, "CHANGED", CHG, ink=INK)
    + text(lx + 462, ly + 38, "tuned", size=17, anchor="start")
)
parts.append(
    f'<path d="M{lx + 522} {ly + 32} h40" stroke="{TEST}" stroke-width="5" stroke-dasharray="10 7" stroke-linecap="round"/>'
    + text(lx + 572, ly + 38, "testing", size=17, anchor="start")
)

# ---- prepare-once row (unchanged) + new training stage + testing panel + ASU
for gid in (
    "stage-videos",
    "stage-transcripts",
    "stage-embeddings",
    "arrow-videos-transcripts",
    "arrow-transcripts-embeddings",
    "arrow-embeddings-retrieval",
):
    parts.append(groups[gid])
parts.append(move("note-asu-sol", 580, 0))

# NEW: picker training (tile at 1240, 90)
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
parts.append(labels(1300, ty, "Picker Training", "2,710 MedVidQA questions"))
parts.append(arrow("M1300 280 V376", color="#8DB088", head="head-sage"))
parts.append(text(1284, 335, "picker + cutoff", size=21, anchor="end"))

# testing panel
px, py, pw, ph = 1450, 52, 600, 262
parts.append(
    f'<rect x="{px}" y="{py}" width="{pw}" height="{ph}" rx="22" fill="#F6F4FE" stroke="{TEST}" stroke-width="3.5" stroke-dasharray="12 8"/>'
)
# flask icon
fx, fy = px + 34, py + 22
parts.append(
    f'<path d="M{fx + 12} {fy} v22 l-16 30 a6 6 0 0 0 5 9 h42 a6 6 0 0 0 5 -9 l-16 -30 v-22 z" fill="#E4DEFF" {S}/>'
    f'<path d="M{fx + 2} {fy + 46} h40" stroke="{INK}" stroke-width="2.6"/>'
    f'<line x1="{fx + 8}" y1="{fy}" x2="{fx + 36}" y2="{fy}" {S}/>'
)
parts.append(text(px + 96, py + 44, "Testing on Sol now", size=24, anchor="start"))
parts.append(
    text(
        px + 96,
        py + 70,
        "goes into Medix only if it beats today's picker",
        size=16,
        color="#555555",
        anchor="start",
    )
)
items = [
    ("Qwen 3.6 27B picks from the top 10", "can reach 91% right video"),
    ("Fine-tuned reranker (bge-m3, MiniLM)", "trained on Medix's own near-misses"),
    ("Question rewrites for search", "for the 4.7% search never finds"),
]
for i, (a, b) in enumerate(items):
    yy = py + 112 + i * 50
    parts.append(f'<circle cx="{px + 40}" cy="{yy - 7}" r="7" fill="{TEST}"/>')
    parts.append(
        text(px + 58, yy, a, size=19, anchor="start")
        + text(px + 58, yy + 21, b, size=15, color="#555555", anchor="start")
    )

# ---- main row
for gid in (
    "stage-question",
    "stage-api",
    "stage-safety",
    "arrow-question-api",
    "arrow-api-safety",
    "arrow-safety-retrieval",
    "arrow-retrieval-moment",
    "stage-911",
    "arrow-safety-911",
):
    parts.append(groups[gid])

# CHANGED: retrieval (top 30)
parts.append(strip_labels(groups["stage-retrieval"]))
parts.append(
    f'<rect x="780" y="390" width="120" height="120" rx="26.4" fill="none" stroke="{CHG}" stroke-width="4.5"/>'
)
parts.append(pill(788, 394, "CHANGED", CHG, ink=INK))
parts.append(labels(840, 390, "Video Retrieval", "Top 30 videos (was 5)", sub_hi=CHG))

# CHANGED: moment finding, CLIP off
parts.append(strip_labels(groups["stage-moment"]))
parts.append(
    f'<rect x="1010" y="390" width="120" height="120" rx="26.4" fill="none" stroke="{CHG}" stroke-width="4.5"/>'
)
parts.append(
    '<path d="M1104 380 l36 36 M1140 380 l-36 36" stroke="#E0302A" stroke-width="6" stroke-linecap="round"/>'
)
parts.append(pill(1018, 394, "CHANGED", CHG, ink=INK))
parts.append(labels(1070, 390, "Moment Finding", "90 s windows · CLIP off", sub_hi=CHG))
parts.append(text(1070, 602, "text only · 0.9 s faster", size=15, color="#555555"))

# NEW: video picker (tile 1240, 390)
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
parts.append(labels(1300, vy, "Video Picker", "learned · 12 scores"))
parts.append(text(1300, 602, "+ MiniLM reranker", size=15, color="#555555"))

# NEW: confidence check (tile 1470, 390)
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
parts.append(labels(1530, cy0, "Confidence Check", "answers every question"))

# main-row arrows for the new section
parts.append("<g>" + arrow("M1142 450 H1228") + "</g>")
parts.append("<g>" + arrow("M1372 450 H1458") + "</g>")
parts.append("<g>" + arrow("M1602 450 H1688") + text(1645, 432, "sure", size=19) + "</g>")

# shifted right part (+460)
for gid in (
    "stage-evidence",
    "stage-llm",
    "stage-citation",
    "arrow-evidence-llm",
    "arrow-llm-citation",
    "arrow-citation-answer",
):
    parts.append(move(gid, 460))
parts.append(move("stage-retry", 575))  # retry now sits under Answer Writing (cx 1990)
parts.append(move("stage-notsure", 630))  # "I'm not sure" under Evidence (cx 1760)
parts.append(arrow("M1990 582 V716") + text(2006, 668, "not sure", size=21, anchor="start"))
parts.append(
    arrow("M1938 728 Q1800 700 1786 590") + text(1872, 668, "video #2", size=21, anchor="start")
)
parts.append(arrow("M1924 790 H1834") + text(1879, 772, "still unsure", size=17))

# CHANGED: cited answer gets the caution note
ans = strip_labels(groups["stage-answer"])
parts.append(f'<g transform="translate(460 0)">{ans}</g>')
parts.append(pill(2160, 722, "CHANGED", CHG, ink=INK))
parts.append(text(2220, 892, "Cited Answer", size=28))
w = 11 * len("+ ⚠ check-this note") + 18
parts.append(
    f'<rect x="{2220 - w / 2}" y="{904}" width="{w}" height="26" rx="8" fill="{CHG}" opacity="0.35"/>'
)
parts.append(text(2220, 923, "+ ⚠ check-this note", size=18, color="#333333"))
parts.append(text(2220, 947, "steps + [1] video links", size=16, color="#555555"))

# NEW: caution note under the confidence check (tile 1470, 730)
nx, ny = 1470, 730
parts.append(tile(nx, ny, ring=NEW))
parts.append(
    f'<path d="M{nx + 60} {ny + 22} L{nx + 104} {ny + 98} H{nx + 16} Z" fill="#FFE08A" {S}/>'
)
parts.append(text(nx + 60, ny + 88, "!", size=44, color=INK))
parts.append(pill(nx + 8, ny + 4, "NEW", NEW))
parts.append(labels(1530, ny, "Check-This Note", "added to the answer"))
parts.append(text(1530, ny + 207, "API: low_confidence = true", size=15, color="#555555"))
parts.append(arrow("M1530 582 V716", color=NEW, head="head-new"))
parts.append(text(1514, 668, "unsure", size=19, anchor="end"))
parts.append(arrow("M1600 728 Q1712 700 1738 590", color=NEW, head="head-new"))
parts.append(
    text(1622, 650, "still", size=17, anchor="start")
    + text(1622, 670, "answers", size=17, anchor="start")
)

# chat row and the long return arrow
parts.append(groups["stage-chat"])
parts.append(
    '<text x="150" y="940" text-anchor="middle" font-size="16" font-family="'
    + FONT
    + '" font-weight="bold" fill="#333333">also shows "not sure" or 911</text>'
)
parts.append(
    "<g>"
    + arrow("M2220 968 V1040 H300 V790 H222")
    + text(1260, 1028, "sent back and shown in the website chat", size=21)
    + "</g>"
)

# testing panel -> picker (dashed)
parts.append(
    arrow("M1500 316 Q1420 350 1366 388", color=TEST, head="head-test", dashed=True, width=5)
)

parts.append("</svg>")
out_path.write_text("\n".join(parts) + "\n")
print("wrote", out_path)
