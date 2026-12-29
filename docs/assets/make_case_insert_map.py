"""Draw docs/assets/case-insert-map.svg: where each heat-set insert goes in the v7 case.

    python3 docs/assets/make_case_insert_map.py

Every position comes from the case models' parameters (hardware/case/solidcraft/playbox-case-back-v7.json and
playbox-case-front-v7.json); x is across from the case's left edge and z up from its bottom edge, both in mm, seen from the front.
If a post moves in a model, change its line in INSERTS and run this again.
"""
import os

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "case-insert-map.svg")

# kind: (fill, label in the key)
KINDS = {
    "deep": ("#e0a526", "M2.5, hole 3.0-3.1 x 4.5 mm, at the bottom of the case (post top 7 to 8.3 mm above the back wall)"),
    "speaker": ("#2a9d8f", "M2.5, hole 3.0 x 4.5 mm, on a boss top near the front (60 mm above the back wall)"),
    "corner": ("#3a6fd8", "M2.5, hole 3.0 x 6.5 mm, corner boss for a cover screw (63.3 mm above the back wall)"),
    "encoder": ("#7b4fc9", "M2.5, hole 3.0-3.1 x 4.5 mm, in a post under the top wall: the hole faces DOWN"),
    "pb": ("#d9542b", "M2.5 (or M2, see the guide), hole 3.0 x 4.5 mm, at the bottom of the case"),
    "cover": ("#c2185b", "M2.5, hole 3.0 x 4.5 mm, on the cover's inside (post 6 mm tall)"),
}

# number, what, x, z, kind  (back case, seen from the front)
INSERTS = [
    (1, "Pi", 13.111, 65.889, "deep"), (2, "Pi", 13.111, 88.889, "deep"), (3, "Pi", 71.111, 65.889, "deep"), (4, "Pi", 71.111, 88.889, "deep"),
    (5, "Amp", 35.65, 36.99, "deep"), (6, "Amp", 48.35, 36.99, "deep"),
    (7, "Speaker", 27.5, 9.0, "speaker"), (8, "Speaker", 69.5, 9.0, "speaker"), (9, "Speaker", 27.5, 51.0, "speaker"), (10, "Speaker", 69.5, 51.0, "speaker"),
    (11, "PowerBoost", 126.46, 33.46, "pb"), (12, "PowerBoost", 126.46, 15.68, "pb"),
    (13, "USB-C", 149.92, 12.3, "deep"), (14, "USB-C", 160.08, 12.3, "deep"), (15, "USB-C", 149.92, 37.7, "deep"), (16, "USB-C", 160.08, 37.7, "deep"),
    # each encoder has two posts at almost the same x and z, one behind the other (31 and 48 mm from the back wall): drawn side by side
    (17, "Select knob", 110.805, 79.5, "encoder"), (18, "Select knob", 110.774, 79.5, "encoder"),
    (19, "Volume knob", 145.805, 79.5, "encoder"), (20, "Volume knob", 145.774, 79.5, "encoder"),
    (21, "Cover screw", 7.75, 7.75, "corner"), (22, "Cover screw", 162.25, 7.75, "corner"), (23, "Cover screw", 7.75, 92.25, "corner"), (24, "Cover screw", 162.25, 92.25, "corner"),
]
# the cover's two reader posts, x as seen from the FRONT (drawn mirrored, as seen from behind)
COVER = [(25, "Reader", 110.83, 49.35), (26, "Reader", 138.98, 75.21)]

S = 4.0                       # px per mm
W, H = 170.0, 100.0
PX, PY = 40, 120              # back-case panel origin (its top-left corner)
CX, CY = 40 + 170 * S + 70, 120
out = []
add = out.append


def bx(x):
    return PX + x * S


def by(z):
    return PY + (H - z) * S


def cx(x):                    # cover seen from behind: mirrored
    return CX + (W - x) * S


def rrect(x0, y0, w, h, r, **kw):
    attrs = " ".join('%s="%s"' % (k.replace("_", "-"), v) for k, v in kw.items())
    return '<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="%.1f" %s/>' % (x0, y0, w, h, r, attrs)


def text(x, y, s, size=12, anchor="start", weight="normal", fill="#1a1a1a", style=""):
    st = ' font-style="%s"' % style if style else ""
    return '<text x="%.1f" y="%.1f" font-size="%s" text-anchor="%s" font-weight="%s" fill="%s"%s>%s</text>' % (x, y, size, anchor, weight, fill, st, s)


def ghost(x0, z0, x1, z1, label, f=bx):
    xa, xb = sorted((f(x0), f(x1)))
    add(rrect(xa, by(z1), xb - xa, (z1 - z0) * S, 3, fill="none", stroke="#9a9a9a", stroke_width=1.2, stroke_dasharray="5 4"))
    if label:
        add(text((xa + xb) / 2, by(z1) + 14, label, 11, "middle", fill="#777"))


def marker(x, y, n, kind):
    fill = KINDS[kind][0]
    add('<circle cx="%.1f" cy="%.1f" r="11" fill="%s" stroke="#fff" stroke-width="1.5"/>' % (x, y, fill))
    add(text(x, y + 4, str(n), 11, "middle", "bold", "#ffffff"))


total_h = PY + H * S + 60 + 26 * (len(KINDS) + 1) + 40
total_w = CX + W * S + 40
add('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" font-family="Helvetica, Arial, sans-serif">' % (total_w, total_h, total_w, total_h))
add('<title>playBOX v7 case: where the heat-set inserts go</title>')
add(rrect(0, 0, total_w, total_h, 0, fill="#ffffff"))
add(text(40, 44, "playBOX v7 case: where the heat-set inserts go", 24, weight="bold"))
add(text(40, 68, "24 inserts in the back case and 2 in the cover, all M2.5 (about 4 mm long, about 3.5 mm across the knurl). Numbers match the table in docs/case-build-guide.md.", 12.5))
add(text(40, 88, "Positions in mm: x across from the left edge, z up from the bottom edge.", 12.5, fill="#555"))

# ---- back case, seen from the front (open side toward you)
add(text(PX, PY - 14, "Back case, seen from the front (open side toward you)", 15, weight="bold"))
add(rrect(bx(0), by(H), W * S, H * S, 12 * S, fill="#f4f4f4", stroke="#333", stroke_width=2))
add(rrect(bx(3), by(H - 3), (W - 6) * S, (H - 6) * S, 9 * S, fill="#ffffff", stroke="#888", stroke_width=1.2))
# speaker chamber: right wall x 78..81 up to the divider z 55..58
add('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="#d8d8d8"/>' % (bx(78), by(58), 3 * S, 55 * S))
add('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="#d8d8d8"/>' % (bx(3), by(58), 78 * S, 3 * S))
add(text(bx(40.5), by(4.5), "speaker chamber", 11, "middle", fill="#777"))
ghost(9.55, 62.4, 74.55, 92.4, "Pi Zero 2 WH")
ghost(33.1, 34.5, 50.9, 53.5, "amp")
ghost(92.9, 13.1, 129.0, 36.0, "PowerBoost")
ghost(147.4, 9.8, 162.6, 40.2, "")
add(text(bx(155.0), by(25.0) + 4, "USB-C", 11, "middle", fill="#777"))
ghost(81.2, 3.0, 141.2, 10.3, "")
add(text(bx(111.2), by(6.0) + 4, "battery (lies on the bottom wall)", 10.5, "middle", fill="#777"))
add(text(bx(128), by(H) - 6, "top wall: the Select and Volume knobs", 11, "middle", fill="#777"))
for n, what, x, z, kind in INSERTS:
    dx = 0 if kind != "encoder" else (-12 if n % 2 else 12)        # odd: the post nearer the back wall
    marker(bx(x) + dx, by(z), n, kind)
for x in (110.8, 145.8):
    add(text(bx(x), by(79.5) + 26, "one behind the other", 10, "middle", fill="#555"))

# ---- cover, seen from behind (its inside toward you)
add(text(CX, CY - 14, "Front cover, seen from behind (inside toward you)", 15, weight="bold"))
add(rrect(CX, CY, W * S, H * S, 12 * S, fill="#f4f4f4", stroke="#333", stroke_width=2))
# card plate is on the far side, on the right as seen from the front, so on the LEFT here
add(rrect(cx(170), CY, 90 * S, H * S, 2 * S, fill="none", stroke="#c2185b", stroke_width=1.2, stroke_dasharray="6 4"))
add(text(cx(125), CY + H * S - 10, "card plate, on the other side", 11, "middle", fill="#c2185b"))
ghost(48.5 - 32.5, 72.4 - 15.1, 48.5 + 32.5, 72.4 + 15.1, "e-paper holder", f=cx)
ghost(125 - 21.6, 62.5 - 20.6, 125 + 21.6, 62.5 + 20.6, "", f=cx)
add(text(cx(125), by(62.5) + 4 + (CY - PY), "NFC reader", 11, "middle", fill="#777"))
for n, what, x, z in COVER:
    marker(cx(x), CY + (H - z) * S, n, "cover")
add(text(CX + W * S - 8, CY + 18, "grille side", 11, "end", fill="#777"))

# ---- key
ky = PY + H * S + 50
add(text(PX, ky, "Key (all holes are blind; the insert goes in from the open side, flush with the top of its post)", 14, weight="bold"))
for i, (kind, (fill, label)) in enumerate(KINDS.items()):
    y = ky + 24 + 24 * i
    add('<circle cx="%.1f" cy="%.1f" r="8" fill="%s"/>' % (PX + 8, y - 4, fill))
    add(text(PX + 24, y, label, 12.5))
add(text(total_w - 40, total_h - 16, "Drawn by docs/assets/make_case_insert_map.py from the case models' parameters.", 11, "end", fill="#777", style="italic"))
add("</svg>")
open(OUT, "w").write("\n".join(out) + "\n")
print("wrote", OUT)
