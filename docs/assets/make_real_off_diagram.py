"""Draw docs/assets/real-off-wiring.svg: the optional "real power-off" wiring (Pololu soft-latch switch).

    python3 docs/assets/make_real_off_diagram.py

It replaces the latching power button: a Pololu 2808 Mini Pushbutton Power Switch sits between the
PowerBoost 1000C's Vs and EN pads, and the Pi turns it off through GPIO27 (header pin 13) when it powers down.
The look follows docs/assets/wiring-diagram.svg (box style, 7x7 pads, Dot and Hop marks, wire colours).
If the wiring in docs/battery.md changes, change the numbers below and run this again; the output is deterministic.
"""
import os

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "real-off-wiring.svg")

W, H = 1220, 720

# wire colours (the first six are the ones docs/assets/wiring-diagram.svg already uses)
BROWN = "#8c564b"      # battery and charging (Vs)
MAGENTA = "#c2185b"    # power switch (VOUT to EN, wake button)
BLACK = "#1a1a1a"      # ground
SIGNAL = "#455a64"     # NEW: power-off signal from the Pi (GPIO27 to OFF)
RED = "#d62728"
GOLD = "#e8c766"
INK = "#1a1a1a"
GREY_TXT = "#6b6b6b"
GREY_PAD = "#b8b8b8"
GREY_PAD_TXT = "#9a9a9a"

out = []
add = out.append

# ---- text helpers (Helvetica widths in 1/1000 em, used only to wrap the note and to check that text fits)
_HW = {" ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667, "'": 191, "(": 333, ")": 333, "*": 389,
       "+": 584, ",": 278, "-": 333, ".": 278, "/": 278, ":": 278, ";": 278, "<": 584, "=": 584, ">": 584, "?": 556,
       "A": 667, "B": 667, "C": 722, "D": 722, "E": 667, "F": 611, "G": 778, "H": 722, "I": 278, "J": 500, "K": 667,
       "L": 556, "M": 833, "N": 722, "O": 778, "P": 667, "Q": 778, "R": 722, "S": 667, "T": 611, "U": 722, "V": 667,
       "W": 944, "X": 667, "Y": 667, "Z": 611, "a": 556, "b": 556, "c": 500, "d": 556, "e": 556, "f": 278, "g": 556,
       "h": 556, "i": 222, "j": 222, "k": 500, "l": 222, "m": 833, "n": 556, "o": 556, "p": 556, "q": 556, "r": 333,
       "s": 500, "t": 278, "u": 556, "v": 500, "w": 722, "x": 500, "y": 500, "z": 500, "\u03a9": 768}


def tw(s, size, bold=False):
    w = sum(_HW.get(c, 556) for c in s) * size / 1000.0
    return w * (1.06 if bold else 1.0)


def wrap(s, size, width):
    lines, cur = [], ""
    for word in s.split(" "):
        trial = word if not cur else cur + " " + word
        if tw(trial, size) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    lines.append(cur)
    return lines


def esc(s):
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return "".join(c if ord(c) < 128 else "&#%d;" % ord(c) for c in s)


def text(x, y, s, size=11, anchor="start", weight="normal", fill=INK, style=""):
    st = ' font-style="%s"' % style if style else ""
    return '<text x="%s" y="%s" font-size="%s" text-anchor="%s" font-weight="%s" fill="%s"%s>%s</text>' % (
        x, y, size, anchor, weight, fill, st, esc(s))


def box(x, y, w, h, dash=False, stroke="#555555", fill="#f7f7f7", sw=1.4):
    d = ' stroke-dasharray="6 4"' if dash else ""
    add('<rect x="%s" y="%s" width="%s" height="%s" rx="6" fill="%s" stroke="%s" stroke-width="%s"%s/>' % (x, y, w, h, fill, stroke, sw, d))


def pad(cx, cy, used=True):
    add('<rect x="%s" y="%s" width="7" height="7" fill="%s" />' % (cx - 3.5, cy - 3.5, "#444" if used else GREY_PAD))


def hdr_pin(cx, cy, used):
    if used:
        add('<circle cx="%s" cy="%s" r="6" fill="%s" stroke="#fff" stroke-width="1.2"/>' % (cx, cy, GOLD))
    else:
        add('<circle cx="%s" cy="%s" r="5" fill="#6b6b6b" stroke="#8a8a8a" stroke-width="1"/>' % (cx, cy))


def wire(pts, color, hops=(), width=2.4):
    """Orthogonal wire through pts. hops: x positions where this wire's horizontal runs hop over a vertical wire."""
    d = "M %s %s" % pts[0]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if y0 == y1:
            for hx in sorted((h for h in hops if min(x0, x1) < h < max(x0, x1)), reverse=(x1 < x0)):
                if x1 > x0:
                    d += " L %s %s A 5 5 0 0 1 %s %s" % (hx - 5, y0, hx + 5, y0)
                else:
                    d += " L %s %s A 5 5 0 0 0 %s %s" % (hx + 5, y0, hx - 5, y0)
        d += " L %s %s" % (x1, y1)
    add('<path d="%s" fill="none" stroke="%s" stroke-width="%s" stroke-linejoin="round" stroke-linecap="round"/>' % (d, color, width))


def dot(x, y, color):
    add('<circle cx="%s" cy="%s" r="5" fill="%s" stroke="#ffffff" stroke-width="1.2"/>' % (x, y, color))


def numcircle(x, y, n, r=8):
    add('<circle cx="%s" cy="%s" r="%s" fill="#ffffff" stroke="#333" stroke-width="1.3"/>' % (x, y, r))
    add(text(x, y + 3.8, str(n), 10.5, "middle", "bold", INK))


def check_fit(label, s, size, width, bold=False):
    if tw(s, size, bold) > width:
        print("WARNING: %r is about %d px wide, room for %d" % (label, tw(s, size, bold), width))


# ============================================================ geometry
POL_L, POL_R, POL_T, POL_B = 410, 650, 112, 406          # Pololu box
Y_VIN, Y_VOUT, Y_GND, Y_OFF, Y_A = 196, 220, 244, 276, 304
Y_ON, Y_CTRL, Y_B = 348, 368, 388                         # the greyed group
X_G = 672                                                 # wire 5 runs up here to OFF
Y_BOT = 482                                               # wire 5 runs along here, under the Pololu note

PB_X, PB_Y, PB_W, PB_H = 760, 348, 350, 112               # PowerBoost box; its pad row is on the top edge
PADS = ["5V", "GND", "LBO", "GND", "EN", "Vs", "Bat", "USB"]
USED = {3, 4, 5}                                          # the GND pad next to EN, EN, Vs


def pad_x(i):
    return PB_X + 28 + 42 * i


X_GND, X_EN, X_VS = pad_x(3), pad_x(4), pad_x(5)
Y_RES = 282                                               # the 10 kOhm resistor sits between the GND and EN wires

HDR_BODY_X, HDR_L, HDR_R = 219, 233, 273                  # header snippet: body, left pin column, right pin column
Y_P11, Y_P13 = 388, 414

# ============================================================ drawing
add('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" font-family="Helvetica, Arial, sans-serif">' % (W, H, W, H))
add("<title>playBOX real power-off wiring (optional)</title>")
add('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (W, H))
add(text(30, 44, "playBOX real power-off wiring (optional)", 26, weight="bold"))
add(text(30, 66, "Replaces the latching power button. Drawn from docs/battery.md; check against it before soldering.", 12))

# ---- 1. Raspberry Pi header snippet (pins 11 to 14)
add(text(253, 338, "Raspberry Pi Zero 2 W header", 12.5, "middle", "bold"))
add(text(253, 352, "pins 11-14 only; 11 and 12 are used in the main diagram", 11, "middle", fill="#555", style="italic"))
add('<rect x="%s" y="372" width="68" height="56" rx="4" fill="#2f2f2f" stroke="#111" stroke-width="1.4"/>' % HDR_BODY_X)
hdr_pin(HDR_L, Y_P11, False)
hdr_pin(HDR_R, Y_P11, False)
hdr_pin(HDR_L, Y_P13, True)
hdr_pin(HDR_R, Y_P13, False)
add(text(214, Y_P11 - 5, "11 GPIO17", 11, "end", fill=GREY_TXT))
add(text(292, Y_P11 - 5, "12 GPIO18", 11, "start", fill=GREY_TXT))
add(text(214, Y_P13 - 5, "13 GPIO27 (power-off signal)", 11.5, "end", "bold"))
add(text(292, Y_P13 - 5, "14 GND (spare)", 11, "start", fill=GREY_TXT))

# ---- 2. Pololu 2808
box(POL_L, POL_T, POL_R - POL_L, POL_B - POL_T)
cx = (POL_L + POL_R) / 2
add(text(cx, 131, "Pololu 2808 Mini Pushbutton", 12.5, "middle", "bold"))
add(text(cx, 145, "Power Switch, LV", 12.5, "middle", "bold"))
add(text(cx, 161, "soft latch: remembers on/off", 11, "middle"))
for name, y in (("VIN", Y_VIN), ("VOUT", Y_VOUT), ("GND", Y_GND), ("OFF", Y_OFF), ("A", Y_A)):
    pad(POL_R, y)
    add(text(POL_R - 7, y + 4, name, 11.5, "end", "bold"))
add('<line x1="%s" y1="326" x2="%s" y2="326" stroke="#b0b0b0" stroke-width="1.2" stroke-dasharray="4 4"/>' % (POL_L + 12, POL_R - 12))
add(text(POL_L + 14, Y_CTRL + 4, "not used:", 11, "start", fill=GREY_PAD_TXT, style="italic"))
for name, y in (("ON", Y_ON), ("CTRL", Y_CTRL), ("B", Y_B)):
    pad(POL_R, y, False)
    add(text(POL_R - 7, y + 4, name, 11.5, "end", "bold", GREY_PAD_TXT))
for i, line in enumerate(("Its own tiny red LED and push button", "stay on the board; do not press the", "board's button.")):
    add(text(POL_L, 424 + 14 * i, line, 11))

# ---- 3. PowerBoost 1000C
box(PB_X, PB_Y, PB_W, PB_H)
for i, name in enumerate(PADS):
    used = i in USED
    pad(pad_x(i), PB_Y, used)
    add(text(pad_x(i), PB_Y + 19, name, 11, "middle", "bold", INK if used else GREY_PAD_TXT))
pcx = PB_X + PB_W / 2
add(text(pcx, PB_Y + 50, "PowerBoost 1000C", 12.5, "middle", "bold"))
add(text(pcx, PB_Y + 65, "Adafruit 2465, LiPo charger + 5 V boost", 11, "middle"))
add(text(pcx, PB_Y + 80, "battery stays on the JST socket as before", 11, "middle"))
add(text(pcx, PB_Y + 96, "wires 3, 4 and 6 all land on the GND pad next to EN", 11, "middle", fill="#555", style="italic"))

# ---- callout
cb_x, cb_y, cb_w, cb_h = 760, 128, 350, 44
add('<rect x="%s" y="%s" width="%s" height="%s" rx="6" fill="#fff5f5" stroke="%s" stroke-width="1.8"/>' % (cb_x, cb_y, cb_w, cb_h, RED))
add(text(cb_x + cb_w / 2, cb_y + 19, "Take the old latching button's two wires", 11.5, "middle", "bold"))
add(text(cb_x + cb_w / 2, cb_y + 34, "off EN and GND first.", 11.5, "middle", "bold"))

# ---- wires
# 1  PowerBoost Vs -> Pololu VIN
wire([(POL_R, Y_VIN), (X_VS, Y_VIN), (X_VS, PB_Y)], BROWN)
# 2  Pololu VOUT -> PowerBoost EN
wire([(POL_R, Y_VOUT), (X_EN, Y_VOUT), (X_EN, PB_Y)], MAGENTA)
# 4  Pololu GND -> PowerBoost GND (the pad next to EN)
wire([(POL_R, Y_GND), (X_GND, Y_GND), (X_GND, PB_Y)], BLACK)
# 5  Pi pin 13 -> Pololu OFF (under the Pololu note, then up the gap)
wire([(HDR_L, Y_P13), (208, Y_P13), (208, Y_BOT), (X_G, Y_BOT), (X_G, Y_OFF), (POL_R, Y_OFF)], SIGNAL)
# 6  Pololu A -> wake button -> PowerBoost GND (hops over wire 5 just outside the Pololu)
BTN_L, BTN_R = 728, 762
wire([(POL_R, Y_A), (BTN_L, Y_A)], MAGENTA, hops=(X_G,))
wire([(BTN_R, Y_A), (X_GND, Y_A)], BLACK)
# 3  10 kOhm from EN to GND, between the two vertical wires
rz0, rz1 = X_GND + 7, X_EN - 7
zig = [(rz0, Y_RES)]
n = 6
for k in range(1, n):
    zig.append((rz0 + (rz1 - rz0) * k / n, Y_RES + (-6 if k % 2 else 6)))
zig.append((rz1, Y_RES))
wire([(X_GND, Y_RES), (rz0, Y_RES)], BLACK)
wire(zig, "#333333", width=2)
wire([(rz1, Y_RES), (X_EN, Y_RES)], MAGENTA)
add(text((X_GND + X_EN) / 2, Y_RES - 12, "10 k\u03a9", 11, "middle", "bold"))

# joints (Dot) and the wake button symbol
dot(X_EN, Y_RES, MAGENTA)
dot(X_GND, Y_RES, BLACK)
dot(X_GND, Y_A, BLACK)
add('<circle cx="%s" cy="%s" r="3.6" fill="#ffffff" stroke="#333" stroke-width="1.8"/>' % (BTN_L, Y_A))
add('<circle cx="%s" cy="%s" r="3.6" fill="#ffffff" stroke="#333" stroke-width="1.8"/>' % (BTN_R, Y_A))
add('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#333" stroke-width="2.4" stroke-linecap="round"/>' % (BTN_L + 3.6, Y_A - 3.6, BTN_R - 4, Y_A - 17))
add(text((BTN_L + BTN_R) / 2 + 8, Y_A + 21, "wake button (momentary)", 11, "middle", "bold"))
add(text((BTN_L + BTN_R) / 2 + 8, Y_A + 34, "normally open", 11, "middle", fill="#555", style="italic"))

# wire numbers
numcircle(760, Y_VIN, 1)
numcircle(760, Y_VOUT, 2)
numcircle(760, Y_GND, 4)
numcircle((X_GND + X_EN) / 2, Y_RES + 22, 3)
numcircle(X_G, 400, 5)
numcircle(702, Y_A, 6)

# ---- bottom band: Wires table, how it works, legend
BY = 512
# Wires table
TB_X, TB_W, TB_H = 30, 410, 172
box(TB_X, BY, TB_W, TB_H, fill="#ffffff", stroke="#999")
add(text(TB_X + 14, BY + 22, "Wires", 13, weight="bold"))
ROWS = [
    (1, "PowerBoost Vs -> Pololu VIN", [BROWN]),
    (2, "Pololu VOUT -> PowerBoost EN", [MAGENTA]),
    (3, "10 k\u03a9 resistor from PowerBoost EN to PowerBoost GND", [MAGENTA, BLACK]),
    (4, "Pololu GND -> PowerBoost GND (the pad next to EN)", [BLACK]),
    (5, "Pi pin 13 (GPIO27) -> Pololu OFF", [SIGNAL]),
    (6, "Pololu A -> wake button -> PowerBoost GND", [MAGENTA, BLACK]),
]
for i, (num, label, cols) in enumerate(ROWS):
    y = BY + 48 + 20 * i
    numcircle(TB_X + 26, y - 4, num)
    for j, c in enumerate(cols):
        sw = 20 // len(cols)
        add('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="3"/>' % (TB_X + 42 + j * sw, y - 4, TB_X + 42 + (j + 1) * sw, y - 4, c))
    add(text(TB_X + 70, y, "%s" % label, 11.5))
    check_fit("table row %d" % num, label, 11.5, TB_W - 70 - 8)

# How it works
NT_X, NT_W = 454, 400
box(NT_X, BY, NT_W, TB_H, fill="#ffffff", stroke="#999")
NOTE = ("the Pololu switch remembers on or off. On: it joins Vs to EN, so the PowerBoost makes 5 V. "
        "Wake button: pressing it only turns on (never off). Off: when the Pi powers off, its kernel pulses GPIO27 high, "
        "the Pololu turns off, EN falls to ground through the 10 k\u03a9 resistor and the PowerBoost output goes dead. "
        "The charger keeps working while the player is off.")
lines = wrap("How it works: " + NOTE, 11, NT_W - 28)
for i, line in enumerate(lines):
    y = BY + (TB_H - 16 * len(lines)) / 2 + 12 + 16 * i
    if i == 0:
        head = "How it works:"
        add('<text x="%s" y="%s" font-size="11" text-anchor="start" font-weight="normal" fill="%s"><tspan font-weight="bold">%s</tspan>%s</text>' % (
            NT_X + 14, y, INK, esc(head), esc(line[len(head):])))
    else:
        add(text(NT_X + 14, y, line, 11))
print("note lines:", len(lines))

# Legend
LG_X, LG_W = 868, 322
box(LG_X, BY, LG_W, TB_H, fill="#ffffff", stroke="#999")
add(text(LG_X + 14, BY + 22, "Legend", 13, weight="bold"))
LEG = [
    (BROWN, "Battery and charging (Vs)"),
    (MAGENTA, "Power switch (VOUT to EN, wake button)"),
    (BLACK, "Ground"),
    (SIGNAL, "Power-off signal from the Pi (GPIO27 to OFF)"),
]
y = BY + 44
for color, label in LEG:
    add('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="3"/>' % (LG_X + 14, y - 4, LG_X + 54, y - 4, color))
    add(text(LG_X + 64, y, label, 11.5))
    check_fit("legend " + label, label, 11.5, LG_W - 64 - 8)
    y += 19
add('<circle cx="%s" cy="%s" r="6" fill="%s"/>' % (LG_X + 24, y - 4, GOLD))
add('<circle cx="%s" cy="%s" r="5" fill="#6b6b6b"/>' % (LG_X + 44, y - 4))
add(text(LG_X + 64, y, "Header pin: used (gold), unused (grey)", 11.5))
y += 19
add('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#444" stroke-width="2.4"/>' % (LG_X + 14, y - 4, LG_X + 54, y - 4))
add('<circle cx="%s" cy="%s" r="5" fill="#444" stroke="#fff" stroke-width="1.2"/>' % (LG_X + 34, y - 4))
add(text(LG_X + 64, y, "Dot: splice or joint (connected)", 11.5))
y += 19
add('<path d="M %s %s L %s %s A 5 5 0 0 1 %s %s L %s %s" fill="none" stroke="#444" stroke-width="2.4"/>' % (
    LG_X + 14, y - 4, LG_X + 29, y - 4, LG_X + 39, y - 4, LG_X + 54, y - 4))
add('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#444" stroke-width="2.4"/>' % (LG_X + 34, y - 13, LG_X + 34, y + 5))
add(text(LG_X + 64, y, "Hop: wires cross, not connected", 11.5))

add("</svg>")
with open(OUT, "w", encoding="utf-8") as f:
    f.write("\n".join(out) + "\n")
print("wrote", OUT)
