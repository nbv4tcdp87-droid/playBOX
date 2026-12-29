#!/usr/bin/env python3
"""Draw witty-pi-wiring.svg: a Witty Pi 4 L3V7 mounted beside the Pi (stdlib only)."""

from pathlib import Path
from xml.sax.saxutils import escape

W, H = 1400, 1000
TOP, PITCH = 190, 34
SOCK_ODD, SOCK_EVEN = 470, 500      # Witty Pi socket columns
PI_ODD, PI_EVEN = 930, 960          # Pi header columns
RED, BLK, BLU, YEL, GRN, ORG, PUR = "#d62828", "#222222", "#1d6fd6", "#c99700", "#2a9d43", "#e8710a", "#7b3fbf"

# pin: (colour, label) -- every lead goes to the SAME pin number on the Pi
LINKS = {
    2: (RED, "5 V power"),
    3: (BLU, "SDA"),
    5: (YEL, "SCL"),
    7: (GRN, "button signal (GPIO4)"),
    8: (PUR, "shutdown seen (GPIO14 TXD)"),
    9: (BLK, "ground"),
    11: (ORG, "Pi is up (GPIO17)"),
    14: (BLK, "ground"),
}
PI_OTHER = {
    1: "3.3 V rail (unchanged)", 4: "amp VIN (unchanged)",
    6: "ground rail (unchanged)", 12: "amp BCLK",
    13: "card reader SCL", 15: "card reader SDA",
    16: "e-paper BUSY", 18: "e-paper DC", 19: "e-paper DIN", 22: "e-paper RST", 23: "e-paper CLK",
    24: "e-paper CS", 29: "Select CLK (stays)", 31: "Select DT (stays)", 32: "Volume CLK",
    33: "Select SW", 35: "amp LRCLK", 36: "Volume DT", 37: "Volume SW", 39: "amp ground",
    40: "amp DIN",
}

out = []


def rect(x, y, w, h, fill, stroke="#444", rx=8, sw=1.5):
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>')


def text(x, y, s, size=15, anchor="start", weight="normal", fill="#111"):
    out.append(f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}" font-weight="{weight}" fill="{fill}">{escape(s)}</text>')


def path(d, colour, width=4):
    out.append(f'<path d="{d}" fill="none" stroke="{colour}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round"/>')


def pin_y(n):
    return TOP + ((n - 1) // 2) * PITCH


def header(odd_x, even_x):
    rect(odd_x - 16, TOP - 18, even_x - odd_x + 32, 19 * PITCH + 36, "#1c1c1c", rx=4)
    for n in range(1, 41):
        x = odd_x if n % 2 else even_x
        y = pin_y(n)
        fill = LINKS[n][0] if n in LINKS else "#d9b65a"
        if fill == BLK:
            fill = "#ffffff"
        rect(x - 11, y - 11, 22, 22, fill, "#777", rx=2 if n == 1 else 11, sw=1)
        text(x, y + 4, str(n), 11, "middle", "bold", "#fff" if fill in (RED, BLU, GRN, PUR, ORG) else "#111")


rect(0, 0, W, H, "#ffffff", "none", rx=0)
text(30, 40, "playBOX: Witty Pi 4 L3V7 beside the Pi (not stacked). Untested.", 24, weight="bold")
text(30, 68, "Rule: each lead joins the SAME pin number on both sides (male end into the Witty Pi socket, female end on the Pi).", 16)

# Witty Pi, button end up, socket on the right
rect(210, 130, 330, 770, "#23352b", "#111", rx=18)
text(375, 115, "Witty Pi 4 L3V7 (component side)", 17, "middle", "bold")
header(SOCK_ODD, SOCK_EVEN)
rect(330, 135, 90, 30, "#e0b84a")
text(375, 155, "button K1", 13, "middle")

# P3 pads
text(300, 232, "P3 pads", 14, "middle", "bold", "#fff")
p3 = ["GND", "CATHODE", "SWITCH", "ALARM", "LED", "3V3", "VOUT"]
p3y = {name: 260 + i * 34 for i, name in enumerate(p3)}
for name, y in p3y.items():
    out.append(f'<circle cx="240" cy="{y}" r="9" fill="#d9b65a" stroke="#fff"/>')
    text(256, y + 5, name, 13, fill="#fff")

# battery connector and back pads
rect(290, 835, 110, 45, "#f1ecdc")
text(345, 862, "PH2.0 BAT  + / -", 13, "middle")
text(300, 600, "P2 pads (on the back)", 14, "middle", "bold", "#fff")
p2y = {"5V": 630, "GND": 668, "BAT": 706}
for name, y in p2y.items():
    rect(228, y - 12, 24, 24, "#d9b65a", "#fff", rx=3)
    text(262, y + 5, name, 13, fill="#fff")

# button
rect(30, 270, 110, 100, "#f4f4f4")
text(85, 300, "NEW", 14, "middle", "bold")
text(85, 320, "momentary", 14, "middle")
text(85, 340, "push button", 14, "middle")
path(f"M140 300 H180 V{p3y['SWITCH']} H231", GRN)
path(f"M140 350 H165 V{p3y['GND']} H170 V{p3y['GND']} H231", BLK)

# USB-C jack
rect(30, 600, 130, 110, "#f4f4f4")
text(95, 630, "Rear USB-C", 14, "middle", "bold")
text(95, 650, "(Adafruit 5993)", 13, "middle")
text(152, 679, "VBUS", 12, "end")
text(152, 700, "GND", 12, "end")
path(f"M160 675 H185 V{p2y['5V']} H228", RED)
path(f"M160 695 H200 V{p2y['GND']} H228", BLK)

# battery
rect(30, 800, 130, 100, "#cfd8e3")
text(95, 840, "2500 mAh", 15, "middle", "bold")
text(95, 862, "LiPo cell", 14, "middle")
path("M160 830 H190 V848 H290", RED)
path("M160 870 H190 V866 H290", BLK)

# Pi header
rect(890, 130, 480, 770, "#1f6b3a", "#111", rx=18)
text(1130, 115, "Raspberry Pi Zero 2 WH header (pin 1 top left)", 17, "middle", "bold")
header(PI_ODD, PI_EVEN)

for n, (colour, label) in LINKS.items():
    y = pin_y(n)
    lane = y - 7 if n % 2 else y + 7
    x0 = (SOCK_ODD if n % 2 else SOCK_EVEN) + 11
    x1 = (PI_ODD if n % 2 else PI_EVEN) - 11
    path(f"M{x0} {y} L{x0 + 14 if not n % 2 else SOCK_EVEN + 25} {lane} H{PI_ODD - 25 if n % 2 else PI_ODD - 18} L{x1} {y}", colour)
    s = f"pin {n}: {label}"
    cx = 800 if n % 2 else 635
    half = len(s) * 3.5 + 6
    rect(cx - half, lane - 8, 2 * half, 16, "#ffffff", colour, rx=8, sw=1.5)
    text(cx, lane + 4.5, s, 12.5, "middle")

for n, label in PI_OTHER.items():
    y = pin_y(n)
    if n % 2:
        text(985, y + 5, f"{n}: {label}", 13, fill="#fff")
    else:
        text(1180, y + 5, f"{n}: {label}", 13, fill="#fff")

rect(30, 925, 1340, 60, "#fff3cd", "#b58900")
text(45, 950, "Before the Pi is connected, check pin 1 with a meter: VOUT pad to socket pins 2 and 4, CATHODE to pin 6, SWITCH to pin 7.", 15, weight="bold")
text(45, 973, "Pi grounds go to socket ground pins, never to the P2 GND pad (that would bypass the current sensor).", 15)

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
       f'font-family="Helvetica, Arial, sans-serif">' + "".join(out) + "</svg>\n")
target = Path(__file__).with_name("witty-pi-wiring.svg")
target.write_text(svg, encoding="utf-8")
print(target)
