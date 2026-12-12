"""Build the paper's teaser (Figure 1) in the same hand-drawn style as the pipeline figure.

One real validation question (sample 3043) from the audit run and the selector replay:
  audit answer: cited "Hook Test | Distal Biceps Tendon Rupture" (search rank 5), every claim passed the
  citation check; reference "Inspection and Palpation of the Biceps Muscle" was search rank 1;
  learned selector v2 picks the reference with probability 0.9991 (gate threshold 0.9928, Learn-then-Test).
Sources: ~/Downloads/medix-full-3010/results.jsonl, ~/Downloads/selection-v1/val.candidates.jsonl,
development/evaluation/results/selector_v2/val.top5.jsonl. No logos or lab names (double-blind).

    python3 development/figures/make_teaser_paper.py development/figures/medix_pipeline.svg \
        development/figures/medix_teaser_paper.svg
Then print to PDF with headless Chrome at 1000x1500 px.
"""

import re
import sys
from pathlib import Path

src = Path(sys.argv[1]).read_text()
out_path = Path(sys.argv[2])
W, H = 1000, 1500
FONT = "'Comic Sans MS', 'Comic Neue', cursive"
INK = "#1A1A1A"
TEAL, SAGE, RED, GREEN, ORANGE, GOLD = (
    "#3FBFA4",
    "#8DB088",
    "#E0302A",
    "#2E9E5B",
    "#F08A4B",
    "#E9B23A",
)
S = f'stroke="{INK}" stroke-width="3.2" stroke-linejoin="round" stroke-linecap="round"'

groups = {}
for line in src.split("\n"):
    m = re.match(r'<g id="([^"]+)">', line)
    if m:
        groups[m.group(1)] = line
defs = re.search(r"<defs>.*?</defs>", src, re.S).group(0)


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def text(x, y, s, size=28, color="#111111", anchor="middle", weight="bold", italic=False):
    style = ' font-style="italic"' if italic else ""
    return (
        f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" font-family="{FONT}" '
        f'font-weight="{weight}" fill="{color}"{style}>{esc(s)}</text>'
    )


def lines(x, y, rows, size=24, gap=30, **kw):
    return "".join(text(x, y + i * gap, r, size=size, **kw) for i, r in enumerate(rows))


def tile(cx, cy, size=120, ring=None):
    x, y, r = cx - size / 2, cy - size / 2, size * 0.22
    stroke = f'stroke="{ring}" stroke-width="4.5"' if ring else 'stroke="#D2D2D2" stroke-width="2"'
    return (
        f'<rect x="{x + 3}" y="{y + 5}" width="{size}" height="{size}" rx="{r}" fill="#E4E4E4"/>'
        f'<rect x="{x}" y="{y}" width="{size}" height="{size}" rx="{r}" fill="#FFFFFF" {stroke}/>'
    )


def card(x, y, w, h, fill="#FFFFFF", stroke="#D2D2D2", width=2):
    return (
        f'<rect x="{x + 3}" y="{y + 5}" width="{w}" height="{h}" rx="22" fill="#E4E4E4"/>'
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="22" fill="{fill}" stroke="{stroke}" stroke-width="{width}"/>'
    )


def reuse(gid, from_c, to_c, scale=1.0):
    g = re.sub(r"<image [^>]*/>", "", groups[gid])
    g = re.sub(r'<text x="[\d.]+" y="(?:8[5-9]\d|9\d\d)(?:\.0)?"[^>]*>[^<]*</text>', "", g)
    (fx, fy), (tx, ty) = from_c, to_c
    return f'<g transform="translate({tx} {ty}) scale({scale}) translate({-fx} {-fy})">{g}</g>'


def arrow(d, color=TEAL, head="head-teal", width=7):
    return f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linecap="round" marker-end="url(#{head})"/>'


def badge(cx, cy, ok, r=20):
    color = GREEN if ok else RED
    mark = (
        f'<path d="M{cx - 9} {cy} l6 7 l12 -14" fill="none" stroke="#FFFFFF" stroke-width="4.5" stroke-linecap="round" stroke-linejoin="round"/>'
        if ok
        else f'<path d="M{cx - 8} {cy - 8} l16 16 M{cx + 8} {cy - 8} l-16 16" stroke="#FFFFFF" stroke-width="4.5" stroke-linecap="round"/>'
    )
    return (
        f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{color}" stroke="#FFFFFF" stroke-width="3"/>'
        + mark
    )


def video(cx, cy, fill):
    return (
        tile(cx, cy)
        + f'<rect x="{cx - 44}" y="{cy - 32}" width="88" height="62" rx="9" fill="{fill}" {S}/>'
        + f'<path d="M{cx - 11} {cy - 15} l26 14 l-26 14 z" fill="#FFFFFF" stroke="{INK}" stroke-width="2.6" stroke-linejoin="round"/>'
        + f'<line x1="{cx - 34}" y1="{cy + 21}" x2="{cx + 34}" y2="{cy + 21}" stroke="#FFFFFF" stroke-width="4" stroke-linecap="round"/>'
        + f'<line x1="{cx - 34}" y1="{cy + 21}" x2="{cx - 6}" y2="{cy + 21}" stroke="{INK}" stroke-width="4" stroke-linecap="round"/>'
    )


def pill(cx, cy, label, color, ink="#FFFFFF", size=21):
    w = 18 + 12.5 * len(label)
    return (
        f'<rect x="{cx - w / 2}" y="{cy - 17}" width="{w}" height="34" rx="17" fill="{color}"/>'
        + text(cx, cy + 7, label, size=size, color=ink)
    )


def gauge(cx, cy):
    gx, gy = cx, cy + 14
    return (
        tile(cx, cy, ring=ORANGE)
        + f'<path d="M{gx - 40} {gy} A40 40 0 0 1 {gx - 20} {gy - 34.6}" fill="none" stroke="#F3A0A0" stroke-width="12"/>'
        f'<path d="M{gx - 20} {gy - 34.6} A40 40 0 0 1 {gx + 20} {gy - 34.6}" fill="none" stroke="#F7D488" stroke-width="12"/>'
        f'<path d="M{gx + 20} {gy - 34.6} A40 40 0 0 1 {gx + 40} {gy}" fill="none" stroke="#A3D69F" stroke-width="12"/>'
        f'<path d="M{gx - 46} {gy} A46 46 0 0 1 {gx + 46} {gy}" fill="none" {S}/>'
        f'<line x1="{gx}" y1="{gy}" x2="{gx + 30}" y2="{gy - 26}" stroke="{INK}" stroke-width="4" stroke-linecap="round"/>'
        f'<circle cx="{gx}" cy="{gy}" r="6" fill="{INK}"/>'
        f'<line x1="{gx - 50}" y1="{gy + 12}" x2="{gx + 50}" y2="{gy + 12}" {S}/>'
        + text(gx, gy + 36, "0.999", size=17, color=INK)
    )


def ranklist(cx, cy):
    out = tile(cx, cy, ring=ORANGE)
    x, y = cx - 60, cy - 60
    for i, fill in enumerate(("#D8F0DA", "#FFFFFF", "#FFFFFF")):
        yy = y + 22 + i * 28
        out += f'<rect x="{x + 36}" y="{yy}" width="64" height="21" rx="6" fill="{fill}" {S}/>'
        out += f'<circle cx="{x + 24}" cy="{yy + 10.5}" r="9" fill="#FFFFFF" {S}/>' + text(
            x + 24, yy + 16, str(i + 1), size=13, color=INK
        )
        out += f'<line x1="{x + 45}" y1="{yy + 10.5}" x2="{x + 78}" y2="{yy + 10.5}" stroke="{INK}" stroke-width="2.4" stroke-linecap="round"/>'
    out += f'<path d="M{x + 82} {y + 32} l5 5 l9 -10" fill="none" stroke="{GREEN}" stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/>'
    return out


parts = [
    f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">',
    defs,
    f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>',
]

# ---- side brackets
parts.append(
    f'<path d="M72 22 H56 V935 H72" fill="none" stroke="{SAGE}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>'
)
parts.append(
    f'<text transform="translate(34 478) rotate(-90)" text-anchor="middle" font-size="30" font-family="{FONT}" font-weight="bold" fill="#111111">Audited Medix</text>'
)
parts.append(
    f'<path d="M72 985 H56 V1480 H72" fill="none" stroke="{TEAL}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>'
)
parts.append(
    f'<text transform="translate(34 1232) rotate(-90)" text-anchor="middle" font-size="30" font-family="{FONT}" font-weight="bold" fill="#111111">With the repair</text>'
)

# ---- 1. question
parts.append(tile(160, 90, size=100))
parts.append(
    f'<path d="M126 {90 + 40} C126 {90 + 6} 194 {90 + 6} 194 {90 + 40} Z" fill="#9CC3F5" {S}/>'
)
parts.append(f'<circle cx="160" cy="{90 - 14}" r="19" fill="#F6D2B0" {S}/>')
parts.append(
    f'<path d="M141 {90 - 18} C142 {90 - 40} 178 {90 - 40} 179 {90 - 18} C170 {90 - 26} 150 {90 - 26} 141 {90 - 18} Z" fill="#3A3F4B" stroke="{INK}" stroke-width="2.2" stroke-linejoin="round"/>'
)
parts.append(
    '<path d="M240 40 H930 a16 16 0 0 1 16 16 V124 a16 16 0 0 1 -16 16 H256 a16 16 0 0 1 -16 -16 V104 L222 92 L240 82 V56 a16 16 0 0 1 16 -16 Z" '
    'fill="#F4F8FF" stroke="#9CC3F5" stroke-width="3" transform="translate(-16 0)"/>'
)
parts.append(
    lines(
        250,
        82,
        ["“How to inspect and palpation", "of the biceps muscles?”"],
        size=27,
        gap=36,
        anchor="start",
        color="#222222",
        weight="normal",
        italic=True,
    )
)

# ---- 2. Medix answer
parts.append(arrow("M160 150 V196", color=SAGE, head="head-sage"))
parts.append(card(100, 210, 846, 196))
parts.append(text(124, 250, "Medix answers:", size=24, color="#555555", anchor="start"))
parts.append(
    lines(
        124,
        292,
        [
            "“Use your index finger to try to hook under",
            "the biceps tendon [1]. … If the distal biceps",
            "tendon is avulsed, … a positive test [1].”",
        ],
        size=26,
        gap=36,
        anchor="start",
        color="#111111",
        weight="normal",
    )
)
parts.append(pill(800, 252, "✓ citations valid", GREEN))

# ---- 3. cited vs reference video
parts.append(arrow("M250 412 V484", color=ORANGE, head="head-orange"))
r3 = 560
parts.append(video(250, r3, "#F6B98F") + badge(302, r3 - 52, False))
parts.append(text(250, r3 + 100, "Cited video [1]", size=27))
parts.append(
    lines(
        250,
        r3 + 134,
        ["Hook Test: Distal", "Biceps Tendon Rupture"],
        size=23,
        gap=28,
        color="#333333",
    )
)
parts.append(pill(250, r3 + 210, "search rank #5", "#F7D9C4", ink=INK, size=20))
parts.append(text(500, r3 + 20, "≠", size=78, color=RED))
parts.append(video(750, r3, "#9ED9CB") + badge(802, r3 - 52, True))
parts.append(text(750, r3 + 100, "Reference video", size=27))
parts.append(
    lines(
        750,
        r3 + 134,
        ["Inspection and Palpation", "of the Biceps Muscle"],
        size=23,
        gap=28,
        color="#333333",
    )
)
parts.append(pill(750, r3 + 210, "search rank #1", "#CDEFE6", ink=INK, size=20))

# ---- 4. headline number (audit)
parts.append(card(100, 820, 846, 100, fill="#FDECEA", stroke="#F3A0A0"))
parts.append(text(200, 885, "47.1%", size=44, color=RED))
parts.append(
    lines(
        300,
        860,
        ["of test questions answered from a", "wrong video, every citation valid"],
        size=24,
        gap=30,
        anchor="start",
        color="#7A1F1A",
    )
)

# ---- 5. repair on the same question
r5 = 1075
parts.append(ranklist(200, r5))
parts.append(text(200, r5 + 100, "Learned selector", size=26))
parts.append(lines(200, r5 + 130, ["picks the reference"], size=22, color="#333333"))
parts.append(arrow(f"M272 {r5} H418"))
parts.append(gauge(500, r5))
parts.append(text(500, r5 + 100, "Source gate", size=26))
parts.append(lines(500, r5 + 130, ["0.999 ≥ 0.993: answer"], size=22, color="#333333"))
parts.append(arrow(f"M572 {r5} H718"))
parts.append(reuse("stage-chat", (150, 790), (800, r5)))
parts.append(badge(852, r5 - 52, True))
parts.append(text(800, r5 + 100, "Answer + clip", size=26))
parts.append(lines(800, r5 + 130, ["from the right video"], size=22, color="#333333"))
parts.append(
    text(500, r5 - 85, "same question", size=22, color="#555555", italic=True, weight="normal")
)

# ---- 6. headline numbers (repair, validation)
parts.append(card(100, 1270, 846, 190, fill="#E8F7F3", stroke="#9ED9CB"))
parts.append(
    text(124, 1312, "Validation, all 145 questions:", size=23, color="#555555", anchor="start")
)
parts.append(text(124, 1362, "right video", size=26, anchor="start", color="#1F5F52"))
parts.append(text(330, 1364, "53.1% → 65.5%", size=36, anchor="start", color="#1F7A66"))
parts.append(text(124, 1420, "gate answers 35%,", size=26, anchor="start", color="#1F5F52"))
parts.append(text(380, 1422, "92% right", size=36, anchor="start", color="#1F7A66"))

parts.append("</svg>")
svg = "\n".join(parts)
if 'id="head-orange"' not in svg:
    svg = svg.replace(
        "</defs>",
        f'<marker id="head-orange" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="4.2" '
        f'markerHeight="4.2" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 Z" fill="{ORANGE}"/></marker></defs>',
        1,
    )
for banned in ("ASU", "Sol", "Voyager", "Arizona", "Next.js"):
    assert not re.search(
        rf">[^<]*\b{re.escape(banned)}\b[^<]*<", svg
    ), f"name left in figure: {banned}"
out_path.write_text(svg.rstrip("\n") + "\n")
print("wrote", out_path)
