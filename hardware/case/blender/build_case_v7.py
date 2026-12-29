"""playBOX case v7: the front cover with a card slot and the NFC reader behind it, and the back case with bays for the
battery and the PowerBoost charger. Both parts are made from the untouched v5 files.

FRONT COVER. In the outside face of its plain right-hand half it cuts

* a thin SLOT for a credit-card-size NFC card (standing upright). The card slides in from the top edge and is held by the
  two side walls and the bottom wall, and by thin lips along its sides and bottom that keep it from falling forward. The
  face of the card is open between the lips, so its art shows. The top 3 mm of the slot is a funnel with no lips, and the
  top of the card stands STICKOUT mm above the cover's top edge so it can be pinched and pulled out;
* and on the inside of the plate it adds what holds a PN532 V3 reader right behind the slot, so the reader reads the card
  through the cover's plate: two posts at the board's own two mounting holes (each with an insert hole for an M2.5 heat-set
  insert), two plain pads under the other two corners (the board's flat back rests on all four, READER_POST_H off the plate),
  and four L-shaped corner brackets that locate it. The sizes and the holes come from the builder's own photo of the board.

The cover prints outside face down, so the slot's back wall would have to be printed in mid-air. The default STL therefore
also contains a thin FILLER plate (a separate shell, 0.4 mm clear of everything, one layer below the slot's back wall)
that acts as built-in support; pull it out after printing. A second STL without the filler is written for slicers whose own
supports you prefer.

DISPLAY. v5's OLED holder (three bars) and its tapered window are removed from the cover (the bars are cut away, the old window is
filled flush) and replaced by a window for the Waveshare 2.13 inch e-Paper HAT (V4, 65 x 30.2 mm, active area 48.55 x 23.70 mm):
a tapered window 49.8 x 25.0 mm at the plate's inner face (the viewing area plus 0.25 per side, so the panel's border stays hidden),
1.0 mm wider on each side on the outside, and a holder on the plate's inside: two end walls, a stop along the top edge with two
small lips that reach 1.0 mm over the board's back face, and room for the HAT's 8-pin connector, its tall 40-pin socket and the
flex fold. The HAT slides in from the bottom edge of the cover, glass against the plate; a bead of hot glue along its bottom edge
keeps it there (as v5 did for the OLED).

BACK CASE. Posts, brackets and the other new features are added to the v5 mesh as separate solids (embedded 0.6 mm in the wall they stand on), which
leaves those original faces exactly as they were. The layout, as it is now:

* the battery lies FLAT on the bottom wall (the base of the unit), against the speaker chamber's right-hand wall, held by four low corner brackets (the chamber's wall is its left stop);
* the PowerBoost 1000C charger lies flat on two round posts, each with an insert hole for an M2.5 heat-set insert, at the board's two mounting holes and one plain support under its far half,
  component side up, PB_POST_H above the back wall, turned so that its pad row is on its top edge, its JST battery socket at the bottom (toward the battery) and its micro-USB end at the right;
* the amplifier sits behind the speaker's magnet, inside the speaker chamber, on two 15 mm posts with insert holes (v5's amp posts, their web and wings are cut away);
* the USB-C board moves 11 mm to the right: its four posts and the opening in the rear wall are rebuilt there (v5's are cut away and the old opening is filled flush);
* the divider between the speaker chamber and the Pi's side gets a slot for the amplifier's wires in place of its 3 mm round hole.

v5 itself is edited in four places. The first is the speaker chamber, for the Gikfun 2 inch speaker (a 52.6 mm square plate with four holes on a 42 mm square; v5 was drawn for a
Visaton FRWS 5 with holes on a 44 mm square):

* the faces of v5's four mounting stubs are deleted and the two walls they hung from are patched flat (nothing else is touched);
* a shallow relief is cut in the underside of the divider above the chamber, 1.0 mm deep, from the divider's top edge down to
  h = 58, because the plate is 52.6 mm and the chamber only 52.0 mm tall; the speaker is lowered straight in from the opening;
* four new bosses (a 7 mm round post with an M2.5 insert hole, on a web to the wall) are added as separate solids on the
  Gikfun's 42 mm square, with their tops at the same height as v5's stubs.

The second is the top wall, for the Raspberry Pi Zero 2 WH. The Pi stays on v5's four posts but is turned 180 degrees, so its
40-pin header is on the lower edge and its three connectors face the top wall. The top wall (z 97 to 100) gets one opening for the
micro-USB data port and one for the mini-HDMI port (none for the power port): each is the moulded end of a typical cable plug plus
1.0 mm all round, cut through the wall by splitting its two faces along the outline, deleting the patches and closing the hole with
four side faces, so nothing else in the mesh changes.

The third and fourth are the amplifier's and the USB-C board's old places and the divider: v5's two amp posts, the web between them and the wings round them (one piece standing on the back
wall) are deleted; v5's four USB-C posts likewise, and the wall is patched flat; v5's USB-C opening (a 9.14 x 3.36 mm slot with a wider recess on the outside of the rear wall) is filled flush on both
faces and cut again 11 mm to the right (its walls moved, and a window cut out of each face of the wall and triangulated round the new opening); the divider's round hole is filled and a
rectangular slot cut through it as the Pi's openings are cut through the top wall.

Run headless (millimetres, 1 Blender unit = 1 mm, in the STL files' own coordinates):

    Blender --background --factory-startup --python build_case_v7.py

Environment variables: V5_DIR (folder with the three playbox-case-*-v5.stl files, default ../stl), OUT_DIR
(default ./v7-output), CARD_ART (optional PNG shown on the stand-in card in the previews), RENDER=0 to skip previews.
Writes playbox-case-back-v7.stl, playbox-case-front-v7.stl, playbox-case-front-v7-no-filler.stl, playbox-case-v7.blend and
a fit report (every line starting "[build] fit").
"""
import collections
import json
import math
import os

import bmesh
import bpy
from mathutils import Matrix, Vector, geometry
from mathutils.bvhtree import BVHTree

if not bpy.app.background:
    raise RuntimeError("Run this headless (Blender --background --python build_case_v7.py): it starts from an empty scene and would replace the one you have open.")
HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
V5_DIR = os.environ.get("V5_DIR", os.path.join(HERE, "..", "stl")) + "/"
OUT = os.environ.get("OUT_DIR", os.path.join(HERE, "v7-output")) + "/"
CARD_ART = os.environ.get("CARD_ART", "")
RENDER = os.environ.get("RENDER", "1") == "1"
os.makedirs(OUT, exist_ok=True)

# ---- the card and the slot (mm): change these for another card size, then run the script again --------------------------
CARD_W, CARD_H, CARD_T, CARD_R = 54.0, 85.0, 0.90, 3.18   # credit-card size standing on its short edge (the TimesKey NTAG215 cards are 54 x 85 x 0.8 mm, from the listing's own picture; a standard 85.6 mm card only makes the tab a little taller); CARD_T is the thickest card the slot takes (blank NFC cards are 0.76 to 0.9)
SIDE_CLEAR = 0.30        # play on each side of the card
DEPTH_CLEAR = 0.30       # play in front of / behind the card: the slot is CARD_T + DEPTH_CLEAR high
LIP_T = 0.60             # thickness of the lips that hold the card's face (the first layers on the print bed)
LIP_OVER = 2.00          # how far the lips cover the card's face along its sides and bottom edge; with the card pushed to one side the thinner side still covers LIP_OVER - SIDE_CLEAR
STICKOUT = 5.0           # how far the top of the card stands above the cover's top edge: the tab you pinch
FUNNEL_H, FUNNEL_FLARE = 3.0, 1.4   # the top FUNNEL_H of the slot has no lips and widens by FUNNEL_FLARE each side
XC = 125.0               # across the cover: the middle of the plain right-hand half (x 85 to 165)
TOP_Z = 100.0            # the cover's top edge
READER_Z = None          # height of the middle of the NFC reader; None puts it behind the middle of the card, where a card's coil usually is
# The NFC reader is the builder's own PN532 V3 (the red board), measured from their photo of its component side with cm and inch rulers beside it (18.35 px/mm).
# Photo frame: origin at the board's bottom-left corner, u to the right (41.2 mm), v up (43.2 mm). The four I2C pads (SCL, SDA, VCC, GND, 2.54 mm apart) run along the
# top edge, 6.7 mm in from it; the 2-position mode switch is at the top left, the 8 SPI/HSU pads run down the right edge; the two plated mounting holes are at the top right and the bottom left.
PN532 = (43.2, 41.2)     # the board as it lies in the cover: 43.2 mm across (x), 41.2 mm up (z); the spec says 42.7 x 40.4, the photo 0.5 to 0.8 mm more ("clones vary"), so this is the size to clear
PN532_T, PN532_PARTS_H = 1.6, 4.8                   # the board's thickness and the height of its tallest parts above it: both ASSUMED (the old stand-in was a 6.4 mm slab, board and parts)
PN532_HOLES = ((33.75, 35.77), (7.89, 7.62))        # the two plated mounting holes, photo frame (u, v) in mm: each about 7.5 mm in from its two nearest edges
PN532_PADS = ((7.89, 35.77), (30.0, 7.62))          # the two plain pads under the corners without a hole, photo frame: the first has hole B's u and hole A's v (top left); the second has hole B's v and hole A's u pulled 3.75 mm in, 33.75 -> 30.0 (bottom right), to stay clear of the SPI row's IRQ and RSTO holes, which run down the right edge
PN532_BORE, PN532_RING, PN532_CHAMFER = 3.35, 5.7, 1.5   # hole bore and pad ring (photo); the board's outer corners are cut by about 1.5 to 2.5 mm (photo)
READER_POST_H, READER_POST_R, READER_PAD = 6.0, 3.5, 6.0   # the posts and the two plain pads are this tall (the board's back face rests 6.0 mm off the plate); a post is 7 mm round, a pad 6 x 6 mm
READER_BRACKET_H = 10.0                             # the four corner brackets stand this tall: 2.4 mm above the board's component face (READER_POST_H + PN532_T), level with the screw heads
READER_SCREW = (6.0, 0.5, 5.0, 1.6, 4.7)            # M2.5 x 6 mm screw with an M2.5 washer: length under the head, washer thickness, washer diameter, head height, head diameter
# ---- the back case: the amplifier behind the speaker, the battery on the bottom wall, the PowerBoost charger lying flat, the USB-C board moved sideways (shell frame: x across, z up, h out from the floor) ----
BAT_WALL_X, BAT_WALL_TOP_Z = 81.0, 58.0   # the speaker chamber's right-hand wall: its outer face (the wall is 3.0 mm thick, x 78.0 to 81.0) and the z where it ends (the divider's top face); both measured from the v5 mesh
BATTERY = (7.3, 60.0, 50.0)        # Adafruit 328 cell: thickness (along z: it lies flat), length (along x), width (along h)
BAT_PLAY = 0.2                     # the cell's left side is this far from the speaker chamber's wall, which is its left stop
BAT_X0 = BAT_WALL_X + BAT_PLAY     # the cell lies x 81.2 to 141.2 ...
BAT_H0, BAT_H1 = 9.0, 59.0         # ... and h 9.0 to 59.0: 0.7 mm above the USB-C posts' tops (8.3) and 9.0 mm from the back wall; 59.0 stays 7.0 mm short of the cover's lower rim (h 66)
BAT_Z0 = 3.0                       # on the bottom wall's inner face (v5, measured), so z 3.0 to 10.3; the wall is the support, so no pads
BRK_CLEAR, BRK_BACK_CLEAR, BRK_WALL, BRK_LEG, BRK_H = 0.3, 0.3, 2.0, 10.0, 6.0     # corner brackets round the cell: 0.3 mm clear of it on every side (the chamber's wall is the stop on the left), 2.0 mm walls, legs 10.0 mm long, 6.0 mm tall (z 3.0 to 9.0); the back rib then ends at h 8.7, above the USB-C posts' tops
# The PowerBoost 1000C lies FLAT on the back wall, component side toward the cover, its long axis along x with the micro-USB end at the right (toward the USB-C board), the pad row along the top edge and the JST
# battery socket at the bottom (toward the battery). Board frame (the PCB data, seen from the component side): x_b along the long edge from the micro-USB end, y_b across from the pad-row edge. The component side faces
# +h, so the map from the board to the case must be a ROTATION (determinant +1), here a turn of 180 degrees: x = PB_X0 - x_b, z = PB_Z0 - y_b; the board's underside is at h = PB_POST_H.
PB_L, PB_W, PB_T, PB_CORNER = 36.068, 22.86, 1.6, 2.54    # outline and corner radius (the PCB data); the thickness is ASSUMED
PB_X0, PB_Z0 = 129.0, 36.0                                # the micro-USB end is at x 129.0 and the pad-row edge at z 36.0: the board spans x 92.93 to 129.0 and z 13.14 to 36.0, its USB-A jack reaches x 84.9
PB_POST_H = 7.0                                           # the board's underside is this far above the back wall (like the Pi's posts); the tails under a jack (about 2.6 mm) then still clear the wall by 4.4 mm
PB_HOLES = ((2.54, 2.54), (2.54, 20.32))                  # the two mounting holes, board frame (drill 2.5 mm, pad 3.2 mm)
PB_POST_R = 3.5                                           # a post is 7 mm round like the speaker's bosses, with the same blind hole for an M2.5 heat-set insert (SPK_INSERT_D wide, SPK_INSERT_DEPTH deep)
PB_SUPPORT_UV, PB_SUPPORT_R = (27.8, 11.43), 1.75         # the plain support (no hole) under the board's far half, on its centre line, board frame
PB_SUPPORT_CLEAR = 1.0                                    # the support stays at least this far from every through-hole and tail
PB_PARTS = {                                              # the parts on the board: x_b0, x_b1, y_b0, y_b1 (board frame, from the PCB data) and the height above the board's component face (ASSUMED)
    "usba": (29.8, 44.1, 4.35, 19.15, 5.8),               # USB-A receptacle (it hangs 8.0 mm past the board's end)
    "jst": (6.67, 14.67, 14.8, 22.3, 6.0),                # JST-PH battery socket, mouth toward +y_b (the battery)
    "microusb": (-0.58, 5.37, 7.08, 15.4, 2.7),           # micro-USB receptacle (0.58 mm past the board's end)
    "inductor": (21.9, 26.9, 13.4, 18.4, 4.5),            # 5 x 5 mm inductor centred at (24.4, 15.9)
}
PB_PADS = {"USB": 12.827, "Bat": 15.367, "Vs": 17.907, "EN": 20.447, "GND": 22.987, "LBO": 25.527, "GND2": 28.067, "5V": 30.607}   # the JP2 pad row (x_b, at y_b 1.27): the wire runs start here
PB_TAILS = (                                              # keep-out volumes under the board: x_b0, x_b1, y_b0, y_b1 and how far below the board's underside the solder tails reach (ASSUMED)
    (1.8, 5.8, 7.2, 15.6, 2.6),                           # the micro-USB's four shield legs (holes at x_b 2.42 and 5.22), 0.6 mm round each
    (30.6, 35.1, 4.0, 19.5, 2.6),                         # the USB-A's four signal pins (x_b 31.2) and two shield tabs (x_b 33.9)
    (11.9, 31.5, 0.3, 2.3, 1.5),                          # the JP2 pad row's solder tails and wire ends
)
PB_THROUGH = (                                            # every through-hole the support could come near, board frame: x_b, y_b, drill
    (31.199, 8.25, 1.0), (31.199, 10.75, 1.0), (31.199, 12.75, 1.0), (31.199, 15.25, 1.0),     # USB-A signal pins (drill ASSUMED)
    (33.909, 5.18, 2.3), (33.909, 18.32, 2.3), (33.909, 10.05, 1.0), (33.909, 13.55, 1.0),     # USB-A shield tabs and the two empty X1 holes
    (2.42, 7.83, 1.0), (2.42, 15.03, 1.0), (5.22, 8.13, 1.0), (5.22, 14.73, 1.0),             # micro-USB shield legs (drill ASSUMED)
) + tuple((12.827 + 2.54 * k, 1.27, 1.0) for k in range(8))                                  # the JP2 pad row
# The amplifier (Adafruit MAX98357A breakout 3006, 17.78 x 19.05 mm) sits INSIDE the speaker chamber, directly behind the speaker's magnet, on two posts like v5's (15.0 mm tall, the same blind insert hole).
# Board frame (the PCB data, seen from the component side): x_b across the 17.78 mm width, y_b from the header edge (0) to the terminal-block edge (19.05). The component side faces +h, so again a ROTATION:
# turned 180 degrees, the header edge toward the divider and the terminal block toward the bottom wall: x = AMP_X0 - x_b, z = AMP_ZH - y_b.
AMP_PCB = (17.78, 19.05, 1.57)                            # outline and thickness (the PCB data)
AMP_X0, AMP_ZH = 42.0 + 17.78 / 2, 53.5                   # the board's centre is at x 42.0 (the speaker's) and z 43.975; its header edge is 1.5 mm from the divider's face (z 55.0), as near as it goes: upright Dupont connectors on the header then stand beside the magnet's edge, not under it
AMP_HOLES = ((2.54, 16.51), (15.24, 16.51))               # the two mounting holes, board frame: 12.7 apart (v5's posts were 13.0 apart), 2.54 mm from the terminal-block edge: posts at x 42 +- 6.35, z 36.99 (the centre minus 6.985)
AMP_POST_H, AMP_POST_R = 15.0, 3.5                        # like v5's amp posts: 15.0 mm tall; round and 7 mm like the other posts
AMP_TERMINAL = (5.39, 12.39, 12.4, 19.4, 8.5)             # the 2-pole 3.5 mm terminal block: x_b0, x_b1, y_b0, y_b1 (it overhangs the board's edge by 0.35) and its height above the board (Adafruit 724)
AMP_HEADER = (0.0, 17.78, 1.27, 3.81, 2.5)                # the 7-pin 0.1 inch header's plastic body (pins at y_b 2.54, pitch 2.54): x_b0, x_b1, y_b0, y_b1, height above the board; ASSUMED a straight header on the component side
DUPONT = (2.54, 2.54, 14.0)                               # a Dupont jumper's female end on a header pin: housing width and depth, and its height standing on the header's plastic body, wire boot included (ASSUMED; the brief's size)
AMP_PINS = {"VIN": 16.51, "GND": 13.97, "SD": 11.43, "GAIN": 8.89, "DIN": 6.35, "BCLK": 3.81, "LRC": 1.27}   # the header's pads (x_b, at y_b 2.54) from the PCB data
# The divider between the speaker chamber and the Pi's side has one 3 mm round hole (x 42.0, h 10.0, v5). It is filled and a slot is cut instead, for the five amp wires with their Dupont connectors.
DIV_Z0, DIV_Z1 = 55.0, 58.0                               # the divider's two faces (v5, measured)
DIV_HOLE = (42.0, 10.0, 1.5)                              # the v5 hole: x, h, radius (24-sided)
AMP_PI_PINS = {"VIN": 4, "BCLK": 12, "LRC": 35, "DIN": 40, "GND": 39}   # the Pi header pin each amp wire plugs onto (GND may use pin 20 instead)
DIV_SLOT_MARGIN = 1.5                                     # the slot is sized from the wires' lines (see divider_slot): every crossing of the divider plus this margin all round
CHAMBER_X0, CHAMBER_X1 = 3.0, 78.0                        # the divider runs between the chamber's side walls (their inner faces, v5)
# The USB-C breakout (Adafruit 5993, 30.48 x 15.24 mm) moves sideways only: its slot in the rear wall is filled and cut again further right, its four posts (v5's, 8.3 mm tall) are rebuilt there.
# Board frame (the PCB data, seen from the component side, which faces the back wall, -h): the 2 x 8 pad rows at y_b 2.54 and 12.7; a reflection to the case plane is a rotation here because the component side faces -h:
# x = USBC_X + 15.24 - x_b, z = USBC_Z + (y_b - 7.62), which puts the GND and VBUS pads (x_b 24.13 and 21.59) at the board's left end, nearest the PowerBoost.
USBC_PCB = (30.48, 15.24, 1.57)
USBC_HOLES = ((2.54, 2.54), (27.94, 2.54), (2.54, 12.7), (27.94, 12.7))   # the four mounting holes, board frame: 25.4 x 10.16 apart, 2.54 mm in from every edge (v5's posts sit on them)
USBC_X, USBC_Z = 149.0, 18.875                            # the board's centre and its receptacle: v5 had x 138.0 (11.0 mm to the left); the height is kept
USBC_OLD_X = 138.0
USBC_POST_H, USBC_POST_R = 8.3, 3.5                       # like v5's: 8.3 mm tall, 7 mm round
USBC_PADS = {"GND": 24.13, "VBUS": 21.59}                 # the two pads the PowerBoost's wires go to (x_b; both rows, y_b 2.54 and 12.7)
USBC_RECEPTACLE = (8.94, 3.16, 9.3)                       # the receptacle's outline and its height below the board's component side (Adafruit's drawing); the stand-in has fully rounded ends
RIGHT_WALL_X = 167.0                                      # the right-hand wall's inner face (v5, measured)
# ---- the Raspberry Pi Zero 2 WH: turned 180 degrees on its four posts; its USB data port and mini-HDMI port face the top wall, which gets an opening for each (shell frame) ----
PI_CX, PI_CZ = 42.05, 77.4          # the centre of the board and of v5's four Pi posts (58.7 x 23.0 apart; the board's holes are 58 x 23, so the pattern is symmetric and turning the board 180 degrees needs no new post)
PI_BOARD_L, PI_BOARD_W, PI_BOARD_T, PI_POST_H = 65.0, 30.0, 1.4, 7.0
# u is measured from the board's left edge and v from its bottom edge, with the board drawn as in the Raspberry Pi mechanical drawing (RP-008358-DS-1: header along the top edge, the ports along the bottom edge);
# turned 180 degrees in the case a point (u, v) lies at x = PI_CX + PI_BOARD_L / 2 - u, z = PI_CZ + PI_BOARD_W / 2 - v (so the ports are on the board's upper edge, facing the top wall)
PI_PORTS = {
    "usb": dict(u=41.4, height=2.7, plug=(12.0, 8.0)),      # the micro-USB data port (u 37.65 to 45.15); height above the board ASSUMED; plug = width, thickness of a typical cable's moulded end, ASSUMED
    "hdmi": dict(u=12.4, height=3.3, plug=(17.0, 11.0)),    # the mini-HDMI port (u 7.0 to 17.8); height ASSUMED; plug ASSUMED
}
PI_PLUG_LEN = 25.0                  # how far the plug's keep-out reaches from the receptacle (it goes out through the wall)
PI_OPEN_MARGIN = 1.0                # each opening is the plug plus this much all round
PI_MOUTH_V = {"usb": -0.7, "hdmi": -0.5}   # where the receptacle's front (with its flange) is, v from the board's bottom edge: it stands a little proud of the edge
TOP_WALL_Z0, TOP_WALL_Z1 = 97.0, 100.0     # the top wall's inner and outer faces (v5, measured)
# ---- the speaker: Gikfun 2 inch 4 ohm 3 W (EK1725), sizes from the maker's dimension drawing and product photos (shell frame) ----------------------
SPK_PLATE, SPK_PLATE_T, SPK_CHAMFER = 52.6, 1.0, 4.37       # square steel plate (thickness assumed); each corner is cut 4.37 mm along both edges (4.4 mm from a hole's centre to the cut edge)
SPK_PITCH, SPK_HOLE = 42.0, 5.4                              # four holes on a 42 mm square, 5.4 mm wide
SPK_CX, SPK_CZ = 42.0, 29.5                                  # the plate's centre in the chamber: 0.2 mm clear of the bottom wall (z 3.0) and of the relieved divider (z 56.0)
SPK_TOP_H = 60.0                                             # the plate's rear face rests on the boss tops, at the same height as v5's stubs
SPK_BOSS_R, SPK_BOSS_H0, SPK_WEB = 3.5, 48.0, 4.8            # a boss is 7 mm round and runs from h 48 to 60; a 4.8 mm wide web joins it to the wall
SPK_INSERT_D, SPK_INSERT_DEPTH = 3.0, 4.5                    # the hole for an M2.5 heat-set insert: the same as v5's stubs (3.0 mm wide, 4.5 mm deep)
RELIEF_X0, RELIEF_X1, RELIEF_H0, RELIEF_H1, RELIEF_D = 14.5, 69.5, 58.0, 64.0, 1.0   # the divider's underside, z 55.0 -> 56.0, from h 58 up to its top edge (h 64)
SPK_CREST_D, SPK_CREST_H, SPK_FLANGE_D, SPK_FLANGE_H = 46.0, 5.0, 50.8, 2.0           # stand-in only: the surround stands about 5 mm above the plate (from the product photos), its outer 2 mm lower
SPK_BASKET_D, SPK_MAGNET_D, SPK_MAGNET_H, SPK_DEPTH = 44.0, 39.5, 8.0, 30.0           # stand-in only: basket (about 42 in the photos, 44 to be safe), magnet, and the maker's overall height from the plate's front to the magnet's back
# ---- the display: Waveshare 2.13 inch e-Paper HAT (V4) in the front cover (cover frame: x across, z up, d from the plate's inner face toward the case) ----
# sizes from Waveshare's wiki, product page and panel specification (V4, pp. 5-9) and from pixel measurements of Waveshare's front and back photos; every height above the board is an assumption
EP_PCB_L, EP_PCB_W, EP_PCB_T = 65.0, 30.2, 1.6               # the HAT's board (65 x 30.2 from Waveshare; the thickness is assumed)
EP_GLASS_L, EP_GLASS_W, EP_GLASS_T, EP_TAPE = 59.2, 29.2, 1.0, 0.2   # the e-paper glass (panel spec: 59.2 x 29.2 x 1.0) on about 0.2 mm of tape (assumed)
EP_GLASS_X0, EP_AA_X0 = 2.6, 5.35                            # from the board's end away from the flex: to the glass (photo: 2.3 to 2.6) and to the active area (spec: 2.75 more); the flex end has 3.2 mm of board past the glass
EP_AA = (48.55, 23.7046)                                     # active area (spec)
EP_VA = (49.35, 24.50)                                       # viewing area (spec): the window must show all of it
EP_BORDER = (50.15, 25.30)                                   # border (spec): the window should hide it
EP_WIN_CX, EP_ZC = 48.5, 72.4                                # the window's centre across the cover (the old OLED window's) and the board's centre height (the tall socket and the top rim decide it)
EP_XL = EP_WIN_CX - (EP_AA_X0 + EP_AA[0] / 2)                # the board's end away from the flex; seen from the front the flex end is on the +x side
EP_WIN_W, EP_WIN_H, EP_WIN_BEVEL = 49.8, 25.0, 1.0           # the window at the plate's inner face; its outside edge is wider by EP_WIN_BEVEL on each side (a splayed opening like v5's)
EP_CLR, EP_FLEX_CLR = 0.3, 1.0                               # play round the board; the flex end is given more room so nothing touches the folded flex
EP_WALL, EP_WALL_H, EP_GUIDE = 2.0, 4.8, 3.0                 # end walls: thickness, height, how far they run below the board (the speaker grille's recess starts at z 53, so they stop above it)
EP_TOP_BLOCK, EP_TAB_OVER = 2.0, 1.0                         # the stop along the top edge (thickness in z) and how far each lip reaches over the board's back face
EP_TAB_D0, EP_TAB_D1 = 2.95, 3.75                            # a lip's depth range (the board's back face is at d 2.8)
EP_TAB_X = ((2.0, 12.0), (50.0, 60.0))                       # the two lips, as x ranges from the board's end away from the flex
EP_CONN = (21.7, 43.0, 0.3, 7.5, 7.0)                        # 8-pin PH2.0 connector (white side-entry housing, 2.0 mm pitch, 21.3 mm wide with its end tabs; mouth at the top edge, 7.5 mm deep with the tabs; measured off Waveshare's back photo, +/-0.3 mm): x range from EP_XL, z range down from the top edge, height above the board (assumed)
EP_SOCKET = (6.2, 58.1, 1.5, 7.5, 8.5)                       # 2 x 20 socket along the bottom edge: x range from EP_XL, z range up from the bottom edge, height (standard 8.5)
EP_ZIF = (56.6, 62.3, 6.6, 22.9, 2.0)                        # flex connector at the flex end: x range from EP_XL, z range down from the top edge, height (assumed)
EP_IC = (29.5, 36.8, 13.0, 20.2, 1.5)                        # driver chip (position from the back photo, height assumed)
EP_COIL = (42.2, 46.6, 18.5, 21.8, 3.0)                      # inductor (position from the back photo, height assumed)
EP_FLEX_FOLD = 0.7                                           # how far the folded flex reaches past the board's flex end (assumed)
EP_PLUG_BEYOND, EP_PLUG_STUB, EP_PLUG_HOLE = 3.0, 3.0, 0.5   # the cable's plug reaches this far past the board's top edge, the cable then runs straight this far (assumed); the plug box is this much wider than the connector
# print-in-place filler under the slot's back wall (see the docstring)
FILL_GAP = 0.40          # sideways gap between the filler and everything around it
FILL_Z_GAP = 0.20        # gap between the filler and the slot's back wall: one layer
FILL_HANDLE = 10.0       # the filler continues this far above the cover's top edge so it can be pulled out

PLATE = 3.0              # the cover's plate is 3.0 mm thick; t is the depth measured from the outside face
SLOT_T0, SLOT_T1 = LIP_T, LIP_T + CARD_T + DEPTH_CLEAR      # the card's slot lies between these depths
Z_B = TOP_Z + STICKOUT - CARD_H                              # the slot's bottom wall (the card stands on it)
if READER_Z is None:
    READER_Z = Z_B + CARD_H / 2
CAV_HALF = CARD_W / 2 + SIDE_CLEAR
CAV_R = max(CARD_R - 0.6, 1.0)               # the pocket's bottom corners are a little squarer than the card's, so a card pushed into a corner still seats
WIN_HALF, WIN_ZB, WIN_R = CARD_W / 2 - LIP_OVER, Z_B + LIP_OVER, max(CARD_R - LIP_OVER, 1.0)   # the opening between the lips
Z_F = TOP_Z - FUNNEL_H
FLOOR = PLATE - SLOT_T1                                       # what is left of the plate behind the card
assert FLOOR >= 1.0, "the slot is too deep: less than 1 mm of plate would remain behind the card"
assert LIP_OVER - SIDE_CLEAR >= 1.0, "the lips must still cover at least 1 mm of the card when it is pushed to one side"
assert XC + CAV_HALF + FUNNEL_FLARE <= 154.0 and XC - CAV_HALF - FUNNEL_FLARE >= 90.0, "the slot must stay on the plain right-hand half"
assert Z_B >= 17.0, "the slot would run into the power-LED hole at the lower right (z 10 to 14)"
assert 8.0 <= READER_Z - (PN532[1] + 2.0) / 2 - 2.0 and READER_Z + (PN532[1] + 2.0) / 2 + 2.0 <= 92.0, "the reader's brackets would run into the cover's edge flange (z 94 to 98) or its bottom edge"
assert READER_POST_H - SPK_INSERT_DEPTH >= 1.0, "the insert holes in the reader's posts would end within 1 mm of the plate's inner face (the card's pocket is only FLOOR behind it)"

# ---- frames -------------------------------------------------------------------------------------------------------------
# shell (back): local x = X - SX0, z = Z, h = height above the floor's inner face = SY_FLOOR - Y   (opening at h = 72)
SX0, SY_FLOOR = 662.4629, 406.4236
# cover (front): local x = X - CX0, z = Z, t = depth from the outside face = Y - CY_OUTER (plate inner face at t = 3)
CX0, CY_PLATE, CY_OUTER = 1105.2494, 570.0522, 567.0522
ASSEMBLE = Vector((SX0 - CX0, (SY_FLOOR - 72.0) - CY_PLATE - 0.05, 0.0))   # fitting the cover on the shell is a pure translation

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"
scene.unit_settings.length_unit = "MILLIMETERS"
scene.unit_settings.scale_length = 0.001
report = {"parameters": {k: v for k, v in globals().items() if k.isupper() and isinstance(v, (int, float))}}


def log(*args):
    print("[build]", *args, flush=True)


def new_collection(name):
    collection = bpy.data.collections.new(name)
    scene.collection.children.link(collection)
    return collection


def import_stl(path, name, collection):
    before = set(bpy.data.objects)
    bpy.ops.wm.stl_import(filepath=path, global_scale=1.0, use_scene_unit=False)
    obj = [o for o in bpy.data.objects if o not in before][0]
    obj.name = obj.data.name = name
    for old in list(obj.users_collection):
        old.objects.unlink(obj)
    collection.objects.link(obj)
    return obj


def duplicate(obj, name, collection):
    copy = obj.copy()
    copy.data = obj.data.copy()
    copy.name = copy.data.name = name
    collection.objects.link(copy)
    return copy


def mesh_stats(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    stats = {
        "verts": len(bm.verts), "faces": len(bm.faces),
        "open_edges": sum(1 for e in bm.edges if len(e.link_faces) != 2),
        "volume": round(bm.calc_volume(signed=True), 1),
        "bbox_min": [round(min(v.co[i] for v in bm.verts), 3) for i in range(3)],
        "bbox_max": [round(max(v.co[i] for v in bm.verts), 3) for i in range(3)],
    }
    bm.free()
    return stats


# ---- geometry helpers ----------------------------------------------------------------------------------------------------
def add_box(bm, x0, x1, y0, y1, z0, z1):
    v = [bm.verts.new(c) for c in (
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1))]
    for idx in ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
        bm.faces.new([v[i] for i in idx])


def add_prism(bm, points_xz, y0, y1):
    """a prism along Y over a simple 2-D outline given in (x, z); returns the face at y0 (the front face)"""
    n = len(points_xz)
    low = [bm.verts.new((x, y0, z)) for x, z in points_xz]
    high = [bm.verts.new((x, y1, z)) for x, z in points_xz]
    front = bm.faces.new(low[::-1])
    bm.faces.new(high)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((low[i], low[j], high[j], high[i]))
    return front


def l_bracket(ox, oz, sx, sz, wall, leg):
    """outline of an L-shaped corner bracket wrapped around the corner (ox, oz) of a rectangle (sx, sz: -1 min side, +1 max side)"""
    return [(ox + sx * wall, oz + sz * wall), (ox - sx * leg, oz + sz * wall), (ox - sx * leg, oz),
            (ox, oz), (ox, oz - sz * leg), (ox + sx * wall, oz - sz * leg)]


def u_outline(xc, side, z_bottom, radius, arc_steps=14):
    """a U-shaped outline open at the top: `side` lists (half width, z) going DOWN the left side, ending where the bottom corner
    arc starts; the outline is closed with two rounded bottom corners and mirrored up the right side"""
    half_bottom = side[-1][0]
    pts = [(xc - hw, z) for hw, z in side]
    cz = z_bottom + radius
    cx = xc - half_bottom + radius
    for k in range(1, arc_steps + 1):
        a = math.pi + (math.pi / 2) * k / arc_steps
        pts.append((cx + radius * math.cos(a), cz + radius * math.sin(a)))
    cx = xc + half_bottom - radius
    for k in range(0, arc_steps):
        a = 1.5 * math.pi + (math.pi / 2) * k / arc_steps
        pts.append((cx + radius * math.cos(a), cz + radius * math.sin(a)))
    pts += [(xc + hw, z) for hw, z in reversed(side)]
    return pts


def rounded_rect(x0, x1, z0, z1, radius, arc_steps=14):
    pts = []
    for cx, cz, a0 in ((x1 - radius, z1 - radius, 0.0), (x0 + radius, z1 - radius, 0.5), (x0 + radius, z0 + radius, 1.0), (x1 - radius, z0 + radius, 1.5)):
        for k in range(arc_steps + 1):
            a = math.pi * (a0 + 0.5 * k / arc_steps)
            pts.append((cx + radius * math.cos(a), cz + radius * math.sin(a)))
    return pts


def make_object(name, bm, collection):
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def boolean(target, tool, operation):
    modifier = target.modifiers.new(name="boolean", type="BOOLEAN")
    modifier.operation = operation
    modifier.object = tool
    modifier.solver = "EXACT"
    modifier.use_self = True
    modifier.use_hole_tolerant = False
    with bpy.context.temp_override(object=target, active_object=target, selected_objects=[target], selected_editable_objects=[target]):
        bpy.ops.object.modifier_apply(modifier=modifier.name)


def clean_normals(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(obj.data)
    bm.free()


def cover_box(bm, x0, x1, z0, z1, d0, d1):
    """a box in the cover's inside frame: d is measured from the plate's inner face (d = t - 3), toward the case"""
    add_box(bm, CX0 + x0, CX0 + x1, CY_PLATE + d0, CY_PLATE + d1, z0, z1)


def cover_post(bm, x, z, r, d0, d1, hole_d=None, hole_depth=None, seg=32):
    """a closed round post at cover-frame (x, z) from depth d0 to d1 (d measured from the plate's inner face toward the case), with an optional blind hole (hole_d wide, hole_depth deep) in its top"""
    def ring(rr, d):
        return [bm.verts.new((CX0 + x + rr * math.cos(2 * math.pi * k / seg), CY_PLATE + d, z + rr * math.sin(2 * math.pi * k / seg))) for k in range(seg)]

    out_lo, out_hi = ring(r, d0), ring(r, d1)
    bm.faces.new(out_lo[::-1])
    if hole_d is None:
        bm.faces.new(out_hi)
        for k in range(seg):
            j = (k + 1) % seg
            bm.faces.new((out_lo[k], out_lo[j], out_hi[j], out_hi[k]))
        return
    in_hi, in_lo = ring(hole_d / 2, d1), ring(hole_d / 2, d1 - hole_depth)
    bm.faces.new(in_lo)
    for k in range(seg):
        j = (k + 1) % seg
        bm.faces.new((out_lo[k], out_lo[j], out_hi[j], out_hi[k]))
        bm.faces.new((out_hi[k], out_hi[j], in_hi[j], in_hi[k]))
        bm.faces.new((in_hi[k], in_hi[j], in_lo[j], in_lo[k]))


def plate_with_holes(bm, outline, holes, d0, d1, seg=32):
    """a closed slab in the cover frame: the outline (x, z) from depth d0 to d1, with a round hole (cx, cz, radius) through it for each entry of `holes`"""
    loops = [list(outline)] + [[(cx + r * math.cos(2 * math.pi * k / seg), cz + r * math.sin(2 * math.pi * k / seg)) for k in range(seg)] for cx, cz, r in holes]
    tris = geometry.tessellate_polygon([[Vector((x, z, 0.0)) for x, z in loop] for loop in loops])
    flat = [p for loop in loops for p in loop]
    lo = [bm.verts.new((CX0 + x, CY_PLATE + d0, z)) for x, z in flat]
    hi = [bm.verts.new((CX0 + x, CY_PLATE + d1, z)) for x, z in flat]
    for a, b, c in tris:
        bm.faces.new((lo[a], lo[b], lo[c]))
        bm.faces.new((hi[a], hi[b], hi[c]))
    start = 0
    for loop in loops:
        n = len(loop)
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((lo[start + i], lo[start + j], hi[start + j], hi[start + i]))
        start += n


def shell_box(bm, x0, x1, z0, z1, h0, h1):
    add_box(bm, SX0 + x0, SX0 + x1, SY_FLOOR - h1, SY_FLOOR - h0, z0, z1)


# ---- import the untouched v5 parts and the back case -----------------------------------------------------------------------
c_v5 = new_collection("v5 original (untouched)")
back5 = import_stl(V5_DIR + "playbox-case-back-v5.stl", "case_back_v5", c_v5)
front5 = import_stl(V5_DIR + "playbox-case-front-v5.stl", "case_front_v5", c_v5)
knob5 = import_stl(V5_DIR + "playbox-case-knob-v5.stl", "case_knob_v5", c_v5)
c_new = new_collection("v7 (edited)")
back7 = duplicate(back5, "case_back_v7", c_new)
front7 = duplicate(front5, "case_front_v7", c_new)
c_print = new_collection("print helpers")
c_parts = new_collection("stand-in parts (not for printing)")
c_checks = new_collection("checks (hidden)")
report["v5"] = {o.name: mesh_stats(o) for o in (back5, front5, knob5)}
log("imported", report["v5"])

# ---- the display: take v5's OLED holder out of the cover and put the e-paper window and holder in -------------------------------------------
EP_ZB, EP_ZT, EP_XR = EP_ZC - EP_PCB_W / 2, EP_ZC + EP_PCB_W / 2, EP_XL + EP_PCB_L
EP_PCB_D0 = EP_TAPE + EP_GLASS_T                              # the board's front face (the glass is on it)
EP_PCB_D1 = EP_PCB_D0 + EP_PCB_T                              # the board's back face
EP_EMBED = 0.6
assert 8.0 <= EP_XL - EP_CLR - EP_WALL and EP_XR + EP_FLEX_CLR + EP_WALL <= 94.0, "the display holder must sit between the cover's left rim (x 6) and the card slot (x 96)"
assert EP_ZT + EP_TOP_BLOCK + 0.3 <= 93.0, "the top stop would run into the cover's top rim (z 94 to 97)"
assert EP_ZB - EP_GUIDE >= 53.5, "the end walls would hang over the speaker grille's recess (the plate is thinner below z 53)"
assert EP_WIN_W >= EP_VA[0] + 0.4 and EP_WIN_H >= EP_VA[1] + 0.4 and EP_WIN_W <= EP_BORDER[0] and EP_WIN_H <= EP_BORDER[1], "the window must show the viewing area and hide the border"


def cover_prism_x(bm, profile_zd, xa, xb):
    """a prism along x over a (z, d) outline"""
    n = len(profile_zd)
    lo = [bm.verts.new((CX0 + xa, CY_PLATE + d, z)) for z, d in profile_zd]
    hi = [bm.verts.new((CX0 + xb, CY_PLATE + d, z)) for z, d in profile_zd]
    bm.faces.new(lo[::-1])
    bm.faces.new(hi)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((lo[i], lo[j], hi[j], hi[i]))


def window_frustum(bm, cx, cz, w0, h0, bevel, plate, d_out, d_in):
    """a four-sided frustum: w0 x h0 at the plate's inner face (d = 0), widening by `bevel` per side toward the outside (d = -plate)"""
    slope = bevel / plate
    corners = []
    for d in (d_out, d_in):
        hw, hh = w0 / 2 + slope * (-d), h0 / 2 + slope * (-d)
        corners.append([(cx - hw, cz - hh, d), (cx + hw, cz - hh, d), (cx + hw, cz + hh, d), (cx - hw, cz + hh, d)])
    verts = [[bm.verts.new((CX0 + x, CY_PLATE + d, z)) for x, z, d in ring] for ring in corners]
    bm.faces.new(verts[0][::-1])
    bm.faces.new(verts[1])
    for i in range(4):
        j = (i + 1) % 4
        bm.faces.new((verts[0][i], verts[0][j], verts[1][j], verts[1][i]))


def display_holder(bm, e):
    """the holder: two end walls (they also guide the board in from below), a stop along the top edge in two pieces with a gap for the connector's plug, and two lips"""
    xl, xr, zb, zt = EP_XL, EP_XR, EP_ZB, EP_ZT
    wl0, wl1 = xl - EP_CLR - EP_WALL, xl - EP_CLR                       # left wall (the end away from the flex)
    wr0, wr1 = xr + EP_FLEX_CLR, xr + EP_FLEX_CLR + EP_WALL            # right wall (the flex end, kept clear of the folded flex)
    z_lo, z_hi = zb - EP_GUIDE, zt + 0.3 + EP_TOP_BLOCK
    cover_box(bm, wl0, wl1, z_lo, z_hi, -e, EP_WALL_H)
    cover_box(bm, wr0, wr1, z_lo, z_hi, -e, EP_WALL_H)
    gap0, gap1 = xl + EP_CONN[0] - 1.5, xl + EP_CONN[1] + 1.5           # the plug passes through this gap
    for xa, xb in ((wl0, gap0), (gap1, wr1)):
        cover_box(bm, xa, xb, zt + 0.3, z_hi, -e, EP_WALL_H)
    for ta, tb in EP_TAB_X:                                             # the lips: thin fins on the stop's front face reaching over the board's back face
        cover_box(bm, xl + ta, xl + tb, zt - EP_TAB_OVER, zt + 0.3 + 0.3, EP_TAB_D0, EP_TAB_D1)


def plate_planes(obj):
    """the cover plate's inside and outside planes exactly as they are stored in the mesh (world Y), so cutters and plugs can share them exactly: planes that are 0.00006 mm apart
    (a rounding difference) make sliver triangles in an exact boolean"""
    ys_in, ys_out = collections.Counter(), collections.Counter()
    for v in obj.data.vertices:
        if 4.0 < v.co.x - CX0 < 100.0 and 54.0 < v.co.z < 90.0:
            if abs(v.co.y - CY_PLATE) < 0.005:
                ys_in[v.co.y] += 1
            elif abs(v.co.y - CY_OUTER) < 0.005:
                ys_out[v.co.y] += 1
    return ys_in.most_common(1)[0][0], ys_out.most_common(1)[0][0]


def world_box(bm, x0, x1, z0, z1, y0, y1):
    add_box(bm, CX0 + x0, CX0 + x1, y0, y1, z0, z1)


def edit_cover_display():
    before = mesh_stats(front7)
    y_in, y_out = plate_planes(front7)
    assert abs(y_in - CY_PLATE) < 0.005 and abs(y_out - CY_OUTER) < 0.005 and abs((y_in - y_out) - PLATE) < 0.005, (y_in, y_out)
    # 1) v5's holder: the left and right bars (x 8.0-15.5 and 85.5-93.0) and the top bar (z 80.5-83.5), all 5.5 mm tall on the plate
    bm = bmesh.new()
    world_box(bm, 7.0, 94.0, 58.5, 84.0, y_in, y_in + 7.0)           # its floor is exactly the plate's inside plane
    tool = make_object("old OLED holder cutter", bm, c_checks)
    boolean(front7, tool, "DIFFERENCE")
    bpy.data.objects.remove(tool)
    after_bars = mesh_stats(front7)
    # 2) v5's window is tapered (56 x 19.5 at the inside face, wider outside): fill it flush with a block
    bm = bmesh.new()
    world_box(bm, 19.0, 78.0, 59.0, 81.0, y_out, y_in)                # exactly the plate's two planes
    tool = make_object("old OLED window plug", bm, c_checks)
    boolean(front7, tool, "UNION")
    bpy.data.objects.remove(tool)
    after_plug = mesh_stats(front7)
    # 3) the new window: a frustum from outside (wider) to inside
    bm = bmesh.new()
    window_frustum(bm, EP_WIN_CX, EP_ZC, EP_WIN_W, EP_WIN_H, EP_WIN_BEVEL, PLATE, -PLATE - 0.4, 0.4)
    tool = make_object("e-paper window cutter", bm, c_checks)
    boolean(front7, tool, "DIFFERENCE")
    bpy.data.objects.remove(tool)
    after_window = mesh_stats(front7)
    # 4) the holder, embedded 0.6 mm in the plate
    bm = bmesh.new()
    display_holder(bm, EP_EMBED)
    tool = make_object("e-paper holder", bm, c_checks)
    boolean(front7, tool, "UNION")
    bpy.data.objects.remove(tool)
    clean_normals(front7)
    after = mesh_stats(front7)
    return {"v5 cover": before, "bars cut away": after_bars, "old window filled": after_plug, "new window cut": after_window, "holder added": after}


report["display cover edit"] = edit_cover_display()
log("display: v5's OLED holder removed, e-paper window and holder added", {k: (v["open_edges"], v["volume"]) for k, v in report["display cover edit"].items()})
bm = bmesh.new()                                      # the holder hovering 0.02 mm clear of the plate, for the conflict tests
display_holder(bm, -0.02)
display_hover = make_object("display_holder_hover", bm, c_checks)

# ---- the NFC reader's mount (inside the plate), united with the plate ---------------------------------------------------------
EMBED = 0.6                                           # new features start this far inside the plate so they fuse with it
ix0, ix1 = XC - (PN532[0] + 2.0) / 2, XC + (PN532[0] + 2.0) / 2        # the brackets' opening: the board plus 1.0 mm clear on every side
iz0, iz1 = READER_Z - (PN532[1] + 2.0) / 2, READER_Z + (PN532[1] + 2.0) / 2


def reader_xz(u, v):
    """a point of the board, given in the photo frame (component side up, origin at its bottom-left corner, u to the right, v up), in the cover frame (x across as seen from the front, z up).
    The board lies with its component side toward the case and its flat back toward the card, the long side (43.2) across and the I2C pad edge (the photo's top) on the left as seen from the front,
    on the Pi's side. Seen from behind (from inside the case, where x runs the other way) that is the photo turned a quarter turn clockwise: x = XC + 21.6 - v, z = READER_Z + 20.6 - u."""
    return XC + PN532[0] / 2 - v, READER_Z + PN532[1] / 2 - u


READER_POSTS = [reader_xz(*h) for h in PN532_HOLES]                                                               # at the two mounting holes
READER_PADS = [reader_xz(*uv) for uv in PN532_PADS]                                                              # under the two corners without a hole


def cover_brackets(bm, e):
    for sx, ox in ((-1, ix0), (1, ix1)):
        for sz, oz in ((-1, iz0), (1, iz1)):
            add_prism(bm, [(CX0 + x, z) for x, z in l_bracket(ox, oz, sx, sz, 2.0, 14.0)], CY_PLATE - e, CY_PLATE + READER_BRACKET_H)


def cover_posts(bm, e):
    """the two posts (a blind M2.5 insert hole in each top) and the two plain pads, all READER_POST_H tall, embedded e mm in the plate"""
    for x, z in READER_POSTS:
        cover_post(bm, x, z, READER_POST_R, -e, READER_POST_H, SPK_INSERT_D, SPK_INSERT_DEPTH)
    for x, z in READER_PADS:
        cover_box(bm, x - READER_PAD / 2, x + READER_PAD / 2, z - READER_PAD / 2, z + READER_PAD / 2, -e, READER_POST_H)


def cover_pads_only(bm, e):
    for x, z in READER_PADS:
        cover_box(bm, x - READER_PAD / 2, x + READER_PAD / 2, z - READER_PAD / 2, z + READER_PAD / 2, -e, READER_POST_H)


for name, builder in (("reader brackets", cover_brackets), ("reader posts and pads", cover_posts)):
    bm = bmesh.new()
    builder(bm, EMBED)
    tool = make_object(name, bm, c_checks)
    boolean(front7, tool, "UNION")
    bpy.data.objects.remove(tool)
log("united the reader's brackets, posts and pads")
bracket_bm = bmesh.new()                              # the same features hovering 0.02 mm above the plate, for the conflict tests
for builder in (cover_brackets, cover_posts):
    builder(bracket_bm, -0.02)
cover_hover = make_object("reader_features_hover", bracket_bm, c_checks)
bm = bmesh.new()
cover_pads_only(bm, -0.02)
reader_pads_hover = make_object("reader_pads_hover", bm, c_checks)
bm = bmesh.new()
cover_brackets(bm, -0.02)
reader_brackets_hover = make_object("reader_brackets_hover", bm, c_checks)
reader_probes = {}
for label, radius in (("2.8 mm", 1.4), ("3.2 mm", 1.6)):    # probes that must stay inside the posts' insert holes
    bm = bmesh.new()
    for x, z in READER_POSTS:
        add_prism(bm, [(CX0 + x + radius * math.cos(2 * math.pi * k / 24), z + radius * math.sin(2 * math.pi * k / 24)) for k in range(24)], CY_PLATE + READER_POST_H - SPK_INSERT_DEPTH + 0.1, CY_PLATE + READER_POST_H - 0.05)
    reader_probes[label] = make_object("reader_insert_hole_probes_" + label.split()[0], bm, c_checks)

# ---- the slot: the back pocket (wide), then the opening between the lips (narrow) ----------------------------------------------
cavity_side = [(CAV_HALF + FUNNEL_FLARE, TOP_Z + 2.0), (CAV_HALF + FUNNEL_FLARE, TOP_Z), (CAV_HALF, Z_F), (CAV_HALF, Z_B + CAV_R)]
SLIVER = 0.03   # above the lips the opening is a hair wider than the pocket, so the two cutters never share a wall
window_side = [(CAV_HALF + FUNNEL_FLARE + SLIVER, TOP_Z + 2.0), (CAV_HALF + FUNNEL_FLARE + SLIVER, TOP_Z), (CAV_HALF + SLIVER, Z_F),
               (WIN_HALF, Z_F), (WIN_HALF, WIN_ZB + WIN_R)]
cavity_outline = u_outline(XC, cavity_side, Z_B, CAV_R)
window_outline = u_outline(XC, window_side, WIN_ZB, WIN_R)
for name, outline, t0, t1 in (("slot pocket cutter", cavity_outline, SLOT_T0, SLOT_T1), ("slot opening cutter", window_outline, -1.0, SLOT_T0 + 0.4)):
    bm = bmesh.new()
    add_prism(bm, [(CX0 + x, z) for x, z in outline], CY_OUTER + t0, CY_OUTER + t1)
    tool = make_object(name, bm, c_checks)
    boolean(front7, tool, "DIFFERENCE")
    bpy.data.objects.remove(tool)
clean_normals(front7)
report["front v7"] = mesh_stats(front7)
log("cut the slot", report["front v7"])

# ---- the filler: a separate plate inside the opening, one layer below the pocket's back wall --------------------------------------
FILL_HALF = WIN_HALF - FILL_GAP
filler_outline = rounded_rect(XC - FILL_HALF, XC + FILL_HALF, WIN_ZB + FILL_GAP, TOP_Z + FILL_HANDLE, WIN_R - FILL_GAP)
bm = bmesh.new()
add_prism(bm, [(CX0 + x, z) for x, z in filler_outline], CY_OUTER, CY_OUTER + SLOT_T1 - FILL_Z_GAP)
filler = make_object("card_slot_filler", bm, c_print)

# ---- the back case: the speaker -----------------------------------------------------------------------------------------------------
def shell_pt(x, z, h):
    return Vector((SX0 + x, SY_FLOOR - h, z))


def shell_of(co):
    return co.x - SX0, co.z, SY_FLOOR - co.y


def edit_speaker_chamber(obj):
    """delete v5's four speaker stubs and patch the walls they hung from; cut the relief in the divider's underside. Everything is checked as it goes."""
    tol = 1e-4
    bm = bmesh.new()
    bm.from_mesh(obj.data)

    def non_manifold():
        return sum(1 for e in bm.edges if len(e.link_faces) != 2)

    def winding_errors():
        return sum(1 for e in bm.edges if len(e.link_faces) == 2 and e.link_loops[0].vert == e.link_loops[1].vert)

    before = {"open_edges": non_manifold(), "winding_errors": winding_errors(), "volume": bm.calc_volume(signed=True)}
    # 1) the four stubs (a 7 mm round post and its web, 178 faces each), found by where their faces are; (x, z, the wall's z, which way the wall looks)
    for cx, cz, wall_z, into in ((19.82, 6.56, 3.0, +1), (63.88, 6.51, 3.0, +1), (20.11, 51.40, 55.0, -1), (64.15, 51.35, 55.0, -1)):
        doomed = []
        for f in bm.faces:
            x, z, h = shell_of(f.calc_center_median())
            if math.hypot(x - cx, z - cz) <= 5.0 and 47.8 <= h <= 60.2 and (z - wall_z) * into > 0.02:
                doomed.append(f)
        assert len(doomed) == 178, "expected 178 faces in the stub at (%.2f, %.2f), found %d: is this the v5 back case?" % (cx, cz, len(doomed))
        bmesh.ops.delete(bm, geom=doomed, context="FACES")
        loose = [e for e in bm.edges if len(e.link_faces) == 1 and abs(shell_of(e.verts[0].co)[1] - wall_z) < tol and abs(shell_of(e.verts[1].co)[1] - wall_z) < tol
                 and math.hypot(shell_of(e.verts[0].co)[0] - cx, shell_of(e.verts[0].co)[1] - cz) < 7.0]
        assert len(loose) == 4, "the stub at (%.2f, %.2f) left %d boundary edges, expected the 4 of a rectangle on the wall" % (cx, cz, len(loose))
        (patch,) = bmesh.ops.holes_fill(bm, edges=loose, sides=6)["faces"]
        patch.normal_update()
        if patch.normal.z * into < 0:
            patch.normal_flip()
    after_stubs = {"open_edges": non_manifold(), "volume": bm.calc_volume(signed=True)}

    # 2) the relief: faces of the divider's underside (plane z = 55) and of its top edge (plane h = 64) are cut along the relief's outline, the patch is deleted
    #    and four faces (back, floor, two ends) close the groove, built on the chains of vertices the cut leaves on its rim
    zw, th, x0, x1, h0, h1, depth = 55.0, RELIEF_H1, RELIEF_X0, RELIEF_X1, RELIEF_H0, RELIEF_H1, RELIEF_D

    def in_z(f, z):
        return all(abs(shell_of(v.co)[1] - z) < tol for v in f.verts)

    def in_h(f, h):
        return all(abs(shell_of(v.co)[2] - h) < tol for v in f.verts)

    def reaches(f, bx0, bx1, bz0, bz1, bh0, bh1):
        pts = [shell_of(v.co) for v in f.verts]
        return (min(p[0] for p in pts) <= bx1 and max(p[0] for p in pts) >= bx0 and min(p[1] for p in pts) <= bz1 and max(p[1] for p in pts) >= bz0
                and min(p[2] for p in pts) <= bh1 and max(p[2] for p in pts) >= bh0)

    def under():
        return [f for f in bm.faces if in_z(f, zw) and f.normal.z < -0.999 and reaches(f, x0 - 0.01, x1 + 0.01, zw - 1, zw + 1, h0 - 0.01, h1 + 0.01)]

    def top():
        return [f for f in bm.faces if in_h(f, th) and f.normal.y < -0.999 and reaches(f, x0 - 0.01, x1 + 0.01, zw - 0.01, zw + depth + 0.01, th - 1, th + 1)]

    def geom_of(faces):
        return list(faces) + list({e for f in faces for e in f.edges}) + list({v for f in faces for v in f.verts})

    for x in (x0, x1):
        bmesh.ops.bisect_plane(bm, geom=geom_of(under()), dist=1e-6, plane_co=shell_pt(x, zw, 60.0), plane_no=Vector((1, 0, 0)))
    bmesh.ops.bisect_plane(bm, geom=geom_of(under()), dist=1e-6, plane_co=shell_pt(x0, zw, h0), plane_no=Vector((0, 1, 0)))
    for x in (x0, x1):
        bmesh.ops.bisect_plane(bm, geom=geom_of(top()), dist=1e-6, plane_co=shell_pt(x, zw, th), plane_no=Vector((1, 0, 0)))
    bmesh.ops.bisect_plane(bm, geom=geom_of(top()), dist=1e-6, plane_co=shell_pt(x0, zw + depth, th), plane_no=Vector((0, 0, 1)))
    patch_u = [f for f in bm.faces if in_z(f, zw) and f.normal.z < -0.999 and x0 - tol <= shell_of(f.calc_center_median())[0] <= x1 + tol and h0 - tol <= shell_of(f.calc_center_median())[2] <= h1 + tol]
    patch_t = [f for f in bm.faces if in_h(f, th) and f.normal.y < -0.999 and x0 - tol <= shell_of(f.calc_center_median())[0] <= x1 + tol and zw - tol <= shell_of(f.calc_center_median())[1] <= zw + depth + tol]
    assert abs(sum(f.calc_area() for f in patch_u) - (x1 - x0) * (h1 - h0)) < 0.05 and abs(sum(f.calc_area() for f in patch_t) - (x1 - x0) * depth) < 0.05, "the relief's outline does not tile the divider's faces"
    volume_before_relief = bm.calc_volume(signed=True)
    bmesh.ops.delete(bm, geom=patch_u + patch_t, context="FACES")

    def near(a, b):
        return abs(a - b) < tol

    live = [v for v in bm.verts if v.link_faces]
    a_v, b_v = bm.verts.new(shell_pt(x0, zw + depth, h0)), bm.verts.new(shell_pt(x1, zw + depth, h0))
    chain_top = sorted((v for v in live if near(shell_of(v.co)[1], zw + depth) and near(shell_of(v.co)[2], th) and x0 - tol <= shell_of(v.co)[0] <= x1 + tol), key=lambda v: v.co.x)
    chain_bot = sorted((v for v in live if near(shell_of(v.co)[1], zw) and near(shell_of(v.co)[2], h0) and x0 - tol <= shell_of(v.co)[0] <= x1 + tol), key=lambda v: v.co.x)

    def side(x):
        up = sorted((v for v in live if near(shell_of(v.co)[0], x) and near(shell_of(v.co)[1], zw) and h0 - tol <= shell_of(v.co)[2] <= h1 + tol), key=lambda v: -v.co.y)
        across = sorted((v for v in live if near(shell_of(v.co)[0], x) and near(shell_of(v.co)[2], th) and zw - tol <= shell_of(v.co)[1] <= zw + depth + tol), key=lambda v: v.co.z)
        assert up[-1] is across[0], "the chains at the relief's end do not meet"
        return up + across[1:]

    for loop, want in (([a_v, b_v] + chain_top[::-1], (0, 0, -1)), (chain_bot + [b_v, a_v], (0, -1, 0)), (side(x0) + [a_v], (1, 0, 0)), (side(x1) + [b_v], (-1, 0, 0))):
        f = bm.faces.new(loop)
        f.normal_update()
        if f.normal.dot(Vector(want)) < 0:
            f.normal_flip()
        assert f.normal.dot(Vector(want)) > 0.999
    bm.normal_update()
    after = {"open_edges": non_manifold(), "winding_errors": winding_errors(), "volume": bm.calc_volume(signed=True)}
    assert after["open_edges"] == before["open_edges"] and after["winding_errors"] == before["winding_errors"] == 0, (before, after)
    removed = {"stubs (mm3)": round(before["volume"] - after_stubs["volume"], 1), "relief (mm3)": round(volume_before_relief - after["volume"], 1)}
    assert abs(removed["relief (mm3)"] - (x1 - x0) * (h1 - h0) * depth) < 0.1, removed
    bm.to_mesh(obj.data)
    bm.free()
    return {"open edges before / after": [before["open_edges"], after["open_edges"]], "volume removed": removed}


report["speaker chamber edit"] = edit_speaker_chamber(back7)
log("speaker chamber: four v5 stubs removed, divider relieved", report["speaker chamber edit"])
back_edited = duplicate(back7, "case_back_v7_edited_no_bosses", c_checks)      # the v5 mesh with its stubs removed and the divider relieved, before anything is added (for the fit checks)


def pi_opening(key):
    """the rectangle of the top-wall opening for one of the Pi's ports: (x0, x1, h0, h1) in the shell frame"""
    port = PI_PORTS[key]
    xc = PI_CX + PI_BOARD_L / 2 - port["u"]
    hc = PI_POST_H + PI_BOARD_T + port["height"] / 2
    w, t = port["plug"]
    m = PI_OPEN_MARGIN
    return xc - w / 2 - m, xc + w / 2 + m, hc - t / 2 - m, hc + t / 2 + m


def edit_pi_openings(obj):
    """cut an opening in the top wall (z 97 to 100) for each port in PI_PORTS: the wall's two faces are split along the outline, the patches inside it are deleted and four side faces close the hole. Checked as it goes."""
    tol = 1e-4
    bm = bmesh.new()
    bm.from_mesh(obj.data)

    def non_manifold():
        return sum(1 for e in bm.edges if len(e.link_faces) != 2)

    def winding_errors():
        return sum(1 for e in bm.edges if len(e.link_faces) == 2 and e.link_loops[0].vert == e.link_loops[1].vert)

    def geom_of(faces):
        return list(faces) + list({e for f in faces for e in f.edges}) + list({v for f in faces for v in f.verts})

    def on_plane(f, z, nz):
        return f.normal.z * nz > 0.999 and all(abs(v.co.z - z) < tol for v in f.verts)

    def reaches(f, x0, x1, h0, h1):
        pts = [shell_of(v.co) for v in f.verts]
        return min(p[0] for p in pts) <= x1 and max(p[0] for p in pts) >= x0 and min(p[2] for p in pts) <= h1 and max(p[2] for p in pts) >= h0

    before = {"open_edges": non_manifold(), "winding_errors": winding_errors(), "volume": bm.calc_volume(signed=True)}
    assert before["winding_errors"] == 0
    result = {}
    for key in PI_PORTS:
        x0, x1, h0, h1 = pi_opening(key)
        volume_before = bm.calc_volume(signed=True)
        for z, nz in ((TOP_WALL_Z0, -1), (TOP_WALL_Z1, 1)):
            def wall_faces():
                return [f for f in bm.faces if on_plane(f, z, nz) and reaches(f, x0 - 0.01, x1 + 0.01, h0 - 0.01, h1 + 0.01)]

            for x in (x0, x1):
                bmesh.ops.bisect_plane(bm, geom=geom_of(wall_faces()), dist=1e-6, plane_co=shell_pt(x, z, h0), plane_no=Vector((1, 0, 0)))
            for h in (h0, h1):
                bmesh.ops.bisect_plane(bm, geom=geom_of(wall_faces()), dist=1e-6, plane_co=shell_pt(x0, z, h), plane_no=Vector((0, 1, 0)))
        patches = []
        for z, nz in ((TOP_WALL_Z0, -1), (TOP_WALL_Z1, 1)):
            patch = [f for f in bm.faces if on_plane(f, z, nz) and x0 - tol <= shell_of(f.calc_center_median())[0] <= x1 + tol and h0 - tol <= shell_of(f.calc_center_median())[2] <= h1 + tol]
            assert abs(sum(f.calc_area() for f in patch) - (x1 - x0) * (h1 - h0)) < 0.05, "the %s opening's outline does not tile the wall's face at z = %.1f" % (key, z)
            patches += patch
        bmesh.ops.delete(bm, geom=patches, context="FACES")
        live = [v for v in bm.verts if v.link_faces]

        def chain(sel, order):
            vs = sorted((v for v in live if sel(*shell_of(v.co))), key=order)
            return vs

        def near(a, b):
            return abs(a - b) < tol

        # each side of the hole: the chain of vertices along its inner edge (z = 97) and along its outer edge (z = 100); one polygon joins them
        sides = (
            ("x0", lambda x, z, h, zz: near(x, x0) and near(z, zz) and h0 - tol <= h <= h1 + tol, lambda v: shell_of(v.co)[2], Vector((1, 0, 0))),
            ("x1", lambda x, z, h, zz: near(x, x1) and near(z, zz) and h0 - tol <= h <= h1 + tol, lambda v: shell_of(v.co)[2], Vector((-1, 0, 0))),
            ("h0", lambda x, z, h, zz: near(h, h0) and near(z, zz) and x0 - tol <= x <= x1 + tol, lambda v: shell_of(v.co)[0], Vector((0, -1, 0))),
            ("h1", lambda x, z, h, zz: near(h, h1) and near(z, zz) and x0 - tol <= x <= x1 + tol, lambda v: shell_of(v.co)[0], Vector((0, 1, 0))),
        )
        for name, sel, order, want in sides:
            inner = chain(lambda x, z, h, sel=sel: sel(x, z, h, TOP_WALL_Z0), order)
            outer = chain(lambda x, z, h, sel=sel: sel(x, z, h, TOP_WALL_Z1), order)
            assert len(inner) >= 2 and len(outer) >= 2, (key, name, len(inner), len(outer))
            f = bm.faces.new(inner + outer[::-1])
            f.normal_update()
            if f.normal.dot(want) < 0:
                f.normal_flip()
            assert f.normal.dot(want) > 0.999, (key, name, tuple(f.normal))
        bm.normal_update()
        result[key] = {"x": [round(x0, 2), round(x1, 2)], "h": [round(h0, 2), round(h1, 2)], "removed (mm3)": round(volume_before - bm.calc_volume(signed=True), 1)}
        assert abs(result[key]["removed (mm3)"] - (x1 - x0) * (h1 - h0) * (TOP_WALL_Z1 - TOP_WALL_Z0)) < 0.1, result[key]
    after = {"open_edges": non_manifold(), "winding_errors": winding_errors(), "volume": bm.calc_volume(signed=True)}
    assert after["open_edges"] == before["open_edges"] and after["winding_errors"] == 0, (before, after)
    bm.to_mesh(obj.data)
    bm.free()
    result["open edges before / after"] = [before["open_edges"], after["open_edges"]]
    return result


report["pi openings"] = edit_pi_openings(back7)
log("the top wall's openings for the Pi's USB and HDMI ports", report["pi openings"])


# ---- the back case, third edit: v5's amp posts, USB-C posts and slot, and the divider's hole come out; the divider gets a slot and the rear wall a new USB-C opening ------------------------------
def in_box(p, x0, x1, z0, z1, h0, h1):
    return x0 <= p[0] <= x1 and z0 <= p[1] <= z1 and h0 <= p[2] <= h1


def pi_pin_xz(n):
    """a pin of the Pi's 40-pin header in the shell frame (x, z): pin 1 is at u 8.4, v 25.2 of the mechanical drawing, the board is turned 180 degrees about (PI_CX, PI_CZ)"""
    u, v = 8.4 + 2.54 * ((n - 1) // 2), (25.2 if n % 2 else 27.74)
    return PI_CX + PI_BOARD_L / 2 - u, PI_CZ + PI_BOARD_W / 2 - v


def amp_wire_lines(gnd_pin):
    """the five amp wires as straight lines (x, z, h) from the top of the Dupont connector on the Pi's header pin to the top of the one on the amp's header pad"""
    pi_top = PI_POST_H + PI_BOARD_T + 2.54 + DUPONT[2]
    amp_top = AMP_POST_H + AMP_PCB[2] + AMP_HEADER[4] + DUPONT[2]
    lines = {}
    for name, pin in dict(AMP_PI_PINS, GND=gnd_pin).items():
        px, pz = pi_pin_xz(pin)
        lines[name] = ((px, pz, pi_top), (AMP_X0 - AMP_PINS[name], AMP_ZH - 2.54, amp_top))      # the pad row is at y_b 2.54
    return lines


def plan_crossings(lines):
    """pairs of wires whose lines cross when seen from the front (x, z)"""
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    names = list(lines)
    return [(a, b) for i, a in enumerate(names) for b in names[i + 1:]
            if side(lines[a][0], lines[a][1], lines[b][0]) * side(lines[a][0], lines[a][1], lines[b][1]) < 0 and side(lines[b][0], lines[b][1], lines[a][0]) * side(lines[b][0], lines[b][1], lines[a][1]) < 0]


def divider_crossings(lines):
    """where each line passes through the divider's two faces: (x, h) at z = DIV_Z0 and at z = DIV_Z1"""
    out = {}
    for name, (a, b) in lines.items():
        pts = []
        for z in (DIV_Z0, DIV_Z1):
            t = (a[1] - z) / (a[1] - b[1])
            pts.append((a[0] + (b[0] - a[0]) * t, a[2] + (b[2] - a[2]) * t))
        out[name] = pts
    return out


def divider_slot():
    """the slot through the divider: every crossing of the five wires' lines (for GND on pin 39 and on pin 20) plus DIV_SLOT_MARGIN, rounded out to 0.5 mm"""
    xs, hs = [], []
    for gnd in (39, 20):
        for pts in divider_crossings(amp_wire_lines(gnd)).values():
            xs += [p[0] for p in pts]
            hs += [p[1] for p in pts]
    x0, x1 = math.floor((min(xs) - DIV_SLOT_MARGIN) * 2) / 2, math.ceil((max(xs) + DIV_SLOT_MARGIN) * 2) / 2
    h0, h1 = math.floor((min(hs) - DIV_SLOT_MARGIN) * 2) / 2, math.ceil((max(hs) + DIV_SLOT_MARGIN) * 2) / 2
    assert x1 - x0 <= 30.0, "the wires need a divider slot %.1f mm wide: too wide, fan the wires out on the Pi's side instead" % (x1 - x0)
    assert x0 - CHAMBER_X0 >= 6.0 and CHAMBER_X1 - x1 >= 6.0 and h0 >= 6.0, "less than 6 mm of wall at an end of the divider slot"
    return (x0, x1, h0, h1)


DIV_SLOT = divider_slot()
report["divider slot from the wires"] = {
    "slot x0, x1, h0, h1": list(DIV_SLOT), "size (mm)": [round(DIV_SLOT[1] - DIV_SLOT[0], 1), round(DIV_SLOT[3] - DIV_SLOT[2], 1)],
    "wall left and right of it (mm)": [round(DIV_SLOT[0] - CHAMBER_X0, 1), round(CHAMBER_X1 - DIV_SLOT[1], 1)],
    "plan crossings between the five wires, GND on pin 39": plan_crossings(amp_wire_lines(39)), "plan crossings between the five wires, GND on pin 20": plan_crossings(amp_wire_lines(20)),
    "crossings of the divider, GND on pin 39 (x, h at z 55 and z 58)": {k: [[round(c, 2) for c in p] for p in v] for k, v in divider_crossings(amp_wire_lines(39)).items()},
    "crossings of the divider, GND on pin 20": {k: [[round(c, 2) for c in p] for p in v] for k, v in divider_crossings(amp_wire_lines(20)).items() if k == "GND"},
}
log("the divider slot, sized from the amp wires", report["divider slot from the wires"])


def edit_back_layout(obj):
    """mesh surgery on the v5 back case, each step checked as it goes (nothing else in the mesh is touched):
    1. v5's two amp posts, the web between them and the wings round them (one piece of 355 faces standing on the back wall, plus its 5 base faces) are deleted: the wall under them is whole;
    2. v5's four USB-C posts are deleted and the wall is patched flat;
    3. v5's USB-C opening in the rear wall (a 9.14 x 3.36 mm slot with a wider recess on the outside) is filled flush on both faces, and the same opening is cut again USBC_X - USBC_OLD_X to the right:
       the new walls are the old walls moved, and each face of the wall is re-triangulated round the new opening inside a window that is cut out of it;
    4. the divider's 3 mm round hole is filled flush on both faces, and a rectangular slot (DIV_SLOT) is cut through the divider the way the Pi's openings are cut through the top wall."""
    tol = 1e-4
    bm = bmesh.new()
    bm.from_mesh(obj.data)

    def non_manifold():
        return sum(1 for e in bm.edges if len(e.link_faces) != 2)

    def winding_errors():
        return sum(1 for e in bm.edges if len(e.link_faces) == 2 and e.link_loops[0].vert == e.link_loops[1].vert)

    def volume():
        return bm.calc_volume(signed=True)

    def geom_of(faces):
        return list(faces) + list(dict.fromkeys(e for f in faces for e in f.edges)) + list(dict.fromkeys(v for f in faces for v in f.verts))

    def boundary_edges(box):
        return [e for e in bm.edges if len(e.link_faces) == 1 and all(in_box(shell_of(v.co), *box) for v in e.verts)]

    def loops_of(edges):
        """the closed loops of vertices that a set of boundary edges forms (each vertex has exactly two of them)"""
        adj = collections.defaultdict(list)
        for e in edges:
            for v in e.verts:
                adj[v].append(e)
        assert all(len(es) == 2 for es in adj.values()), "the boundary edges do not form closed loops"
        seen, loops = set(), []
        for e0 in edges:
            if e0 in seen:
                continue
            seen.add(e0)
            loop, prev, cur = [e0.verts[0]], e0, e0.verts[1]
            while cur is not loop[0]:
                loop.append(cur)
                prev = [e for e in adj[cur] if e is not prev][0]
                seen.add(prev)
                cur = prev.other_vert(cur)
            loops.append(loop)
        return loops

    def fill(edges, want):
        """close every loop of boundary edges with triangles whose normals point along `want`"""
        tris = []
        for loop in loops_of(edges):
            face = bm.faces.new(loop)
            face.normal_update()
            if face.normal.dot(want) < 0:
                face.normal_flip()
            assert face.normal.dot(want) > 0.999, "a patch is not flat"
            tris += bmesh.ops.triangulate(bm, faces=[face])["faces"]
        for f in tris:
            f.normal_update()
            assert f.normal.dot(want) > 0.999, "a triangle of a patch points the wrong way"
        return tris

    def trace(label):
        log("   layout step:", label, "| open edges", non_manifold(), "| winding errors", winding_errors(), "| volume", round(volume(), 1))

    before = {"open_edges": non_manifold(), "winding_errors": winding_errors(), "volume": volume(), "slivers": sum(1 for f in bm.faces if f.calc_area() < 1e-7)}
    assert before["winding_errors"] == 0
    steps = {}

    # 1) the amp structure: every face standing on the back wall (h > 0.02) inside the box round it, and the 5 faces of its base (a separate shell standing on the wall)
    v0 = volume()
    amp = [f for f in bm.faces if in_box(shell_of(f.calc_center_median()), 127.0, 149.0, 52.0, 61.0, 0.02, 20.0)]
    assert len(amp) == 355, "expected the 355 faces of v5's amp posts, web and wings, found %d: is this the v5 back case?" % len(amp)
    base = [f for f in bm.faces if in_box(shell_of(f.calc_center_median()), 127.0, 149.0, 52.0, 61.0, -tol, tol) and f.normal.y > 0.99 and all(abs(shell_of(v.co)[2]) < tol for v in f.verts)]
    assert len(base) == 5, "expected the 5 faces of the amp structure's base (it is a separate shell standing on the floor), found %d" % len(base)
    bmesh.ops.delete(bm, geom=amp + base, context="FACES")
    assert not boundary_edges((127.0, 149.0, 52.0, 61.0, -tol, tol)), "the floor under the amp structure is not whole"
    steps["v5's amp posts, web and wings removed (mm3)"] = round(v0 - volume(), 1)
    trace("amp structure removed")

    # 2) the four USB-C posts
    v0 = volume()
    posts = [f for f in bm.faces if in_box(shell_of(f.calc_center_median()), 119.0, 157.0, 8.0, 30.0, 0.02, 12.0)]
    assert len(posts) == 4 * 157, "expected the 4 x 157 faces of v5's USB-C posts, found %d" % len(posts)
    bmesh.ops.delete(bm, geom=posts, context="FACES")
    loose = boundary_edges((119.0, 157.0, 8.0, 30.0, -tol, tol))
    assert len(loose) >= 4 * 8
    fill(loose, Vector((0, -1, 0)))
    steps["v5's four USB-C posts removed (mm3)"] = round(v0 - volume(), 1)
    trace("usb-c posts removed")

    # 3a) v5's USB-C opening: remember its walls (every face between the rear wall's two planes, h = 0 and h = -3), then delete them and close both holes flush
    slot_box = (131.0, 145.0, 15.0, 22.6, -3.0 - tol, tol)
    walls = []
    for f in bm.faces:
        pts = [shell_of(v.co) for v in f.verts]
        if all(in_box(p, *slot_box) for p in pts) and not all(abs(p[2]) < tol for p in pts) and not all(abs(p[2] + 3.0) < tol for p in pts):
            walls.append(f)
    assert len(walls) > 100, len(walls)
    old_walls = [[shell_of(v.co) for v in f.verts] for f in walls]
    rim_in = [p for tri in old_walls for p in tri if abs(p[2]) < tol]
    old_cz = (min(p[1] for p in rim_in) + max(p[1] for p in rim_in)) / 2
    old_cx = (min(p[0] for p in rim_in) + max(p[0] for p in rim_in)) / 2
    assert abs(old_cx - USBC_OLD_X) < 0.01, old_cx
    v0 = volume()
    bmesh.ops.delete(bm, geom=walls, context="FACES")
    inner_loop = boundary_edges((131.0, 145.0, 15.0, 22.6, -tol, tol))
    outer_loop = boundary_edges((131.0, 145.0, 15.0, 22.6, -3.0 - tol, -3.0 + tol))
    assert len(inner_loop) == 28 and len(outer_loop) == 28, (len(inner_loop), len(outer_loop))
    fill(inner_loop, Vector((0, -1, 0)))
    fill(outer_loop, Vector((0, 1, 0)))
    slot_volume = volume() - v0
    steps["v5's USB-C opening filled (mm3 added)"] = round(slot_volume, 1)
    trace("old usb-c opening filled")

    # 4a) the divider's round hole: its 48 wall faces, then both holes closed flush
    v0 = volume()
    hole_box = (DIV_HOLE[0] - 1.6, DIV_HOLE[0] + 1.6, DIV_Z0 - tol, DIV_Z1 + tol, DIV_HOLE[1] - 1.6, DIV_HOLE[1] + 1.6)
    cyl = []
    for f in bm.faces:
        pts = [shell_of(v.co) for v in f.verts]
        if all(in_box(p, *hole_box) for p in pts) and not all(abs(p[1] - DIV_Z0) < tol for p in pts) and not all(abs(p[1] - DIV_Z1) < tol for p in pts):
            cyl.append(f)
    assert len(cyl) == 48, "expected the 48 faces of the divider's round hole, found %d" % len(cyl)
    bmesh.ops.delete(bm, geom=cyl, context="FACES")
    fill(boundary_edges((hole_box[0], hole_box[1], DIV_Z0 - tol, DIV_Z0 + tol, hole_box[4], hole_box[5])), Vector((0, 0, -1)))
    fill(boundary_edges((hole_box[0], hole_box[1], DIV_Z1 - tol, DIV_Z1 + tol, hole_box[4], hole_box[5])), Vector((0, 0, 1)))
    steps["the divider's round hole filled (mm3 added)"] = round(volume() - v0, 1)
    trace("divider hole filled")

    # 4b) the divider's slot: the two faces (z 55 and z 58) are split along the outline, the patches deleted and four side faces close the opening (as for the Pi's ports)
    def on_zplane(f, z, nz):
        return f.normal.z * nz > 0.999 and all(abs(v.co.z - z) < tol for v in f.verts)

    def reaches_xh(f, x0, x1, h0, h1):
        pts = [shell_of(v.co) for v in f.verts]
        return min(p[0] for p in pts) <= x1 and max(p[0] for p in pts) >= x0 and min(p[2] for p in pts) <= h1 and max(p[2] for p in pts) >= h0

    sx0, sx1, sh0, sh1 = DIV_SLOT
    v0 = volume()
    for z, nz in ((DIV_Z0, -1), (DIV_Z1, 1)):
        def wall_faces():
            bm.normal_update()
            return [f for f in bm.faces if on_zplane(f, z, nz) and reaches_xh(f, sx0 - 0.01, sx1 + 0.01, sh0 - 0.01, sh1 + 0.01)]

        for x in (sx0, sx1):
            bmesh.ops.bisect_plane(bm, geom=geom_of(wall_faces()), dist=1e-6, plane_co=shell_pt(x, z, sh0), plane_no=Vector((1, 0, 0)))
        for h in (sh0, sh1):
            bmesh.ops.bisect_plane(bm, geom=geom_of(wall_faces()), dist=1e-6, plane_co=shell_pt(sx0, z, h), plane_no=Vector((0, 1, 0)))
    patches = []
    bm.normal_update()
    for z, nz in ((DIV_Z0, -1), (DIV_Z1, 1)):
        patch = [f for f in bm.faces if on_zplane(f, z, nz) and sx0 - tol <= shell_of(f.calc_center_median())[0] <= sx1 + tol and sh0 - tol <= shell_of(f.calc_center_median())[2] <= sh1 + tol]
        assert abs(sum(f.calc_area() for f in patch) - (sx1 - sx0) * (sh1 - sh0)) < 0.05, "the divider slot's outline does not tile the divider's face at z = %.1f" % z
        patches += patch
    bmesh.ops.delete(bm, geom=patches, context="FACES")
    live = [v for v in bm.verts if v.link_faces]

    def near(a, b):
        return abs(a - b) < tol

    sides = (
        (lambda x, z, h, zz: near(x, sx0) and near(z, zz) and sh0 - tol <= h <= sh1 + tol, lambda v: shell_of(v.co)[2], Vector((1, 0, 0))),
        (lambda x, z, h, zz: near(x, sx1) and near(z, zz) and sh0 - tol <= h <= sh1 + tol, lambda v: shell_of(v.co)[2], Vector((-1, 0, 0))),
        (lambda x, z, h, zz: near(h, sh0) and near(z, zz) and sx0 - tol <= x <= sx1 + tol, lambda v: shell_of(v.co)[0], Vector((0, -1, 0))),
        (lambda x, z, h, zz: near(h, sh1) and near(z, zz) and sx0 - tol <= x <= sx1 + tol, lambda v: shell_of(v.co)[0], Vector((0, 1, 0))),
    )
    for sel, order, want in sides:
        inner = sorted((v for v in live if sel(*shell_of(v.co), DIV_Z0)), key=order)
        outer = sorted((v for v in live if sel(*shell_of(v.co), DIV_Z1)), key=order)
        assert len(inner) >= 2 and len(outer) >= 2, (len(inner), len(outer))
        f = bm.faces.new(inner + outer[::-1])
        f.normal_update()
        if f.normal.dot(want) < 0:
            f.normal_flip()
        assert f.normal.dot(want) > 0.999
    bm.normal_update()
    steps["the divider's slot cut (mm3 removed)"] = round(v0 - volume(), 1)
    assert abs(steps["the divider's slot cut (mm3 removed)"] - (sx1 - sx0) * (sh1 - sh0) * (DIV_Z1 - DIV_Z0)) < 0.1, steps
    trace("divider slot cut")

    # 3b) the new USB-C opening: the old walls moved by (dx, dz) and joined to windows cut out of the two faces of the rear wall
    dx, dz = USBC_X - old_cx, USBC_Z - old_cz
    vmap = {}

    def wall_vertex(p):
        key = (round(p[0] + dx, 4), round(p[1] + dz, 4), round(p[2], 4))
        v = vmap.get(key)
        if v is None:
            v = vmap[key] = bm.verts.new(shell_pt(p[0] + dx, p[1] + dz, p[2]))
        return v

    v0 = volume()
    for tri in old_walls:
        bm.faces.new([wall_vertex(p) for p in tri])
    cx, cz = USBC_X, USBC_Z
    rims = {}

    def plane_faces(h, ny):
        bm.normal_update()
        return [f for f in bm.faces if f.normal.y * ny > 0.999 and all(abs(shell_of(v.co)[2] - h) < tol for v in f.verts)]

    def reaches_xz(f, x0, x1, z0, z1):
        pts = [shell_of(v.co) for v in f.verts]
        return min(p[0] for p in pts) <= x1 and max(p[0] for p in pts) >= x0 and min(p[1] for p in pts) <= z1 and max(p[1] for p in pts) >= z0

    def window_around_opening(h, ny, half_x, half_z):
        """cut a window out of the rear wall's face at height h and fill it with triangles that leave the new opening's rim loop out"""
        x0, x1, z0, z1 = cx - half_x, cx + half_x, cz - half_z, cz + half_z

        def near_window():
            return [f for f in plane_faces(h, ny) if reaches_xz(f, x0 - 0.01, x1 + 0.01, z0 - 0.01, z1 + 0.01)]

        for x in (x0, x1):
            bmesh.ops.bisect_plane(bm, geom=geom_of(near_window()), dist=1e-6, plane_co=shell_pt(x, z0, h), plane_no=Vector((1, 0, 0)))
        for z in (z0, z1):
            bmesh.ops.bisect_plane(bm, geom=geom_of(near_window()), dist=1e-6, plane_co=shell_pt(x0, z, h), plane_no=Vector((0, 0, 1)))
        patch = [f for f in plane_faces(h, ny) if x0 - tol <= shell_of(f.calc_center_median())[0] <= x1 + tol and z0 - tol <= shell_of(f.calc_center_median())[1] <= z1 + tol]
        assert abs(sum(f.calc_area() for f in patch) - (x1 - x0) * (z1 - z0)) < 0.05, "the window round the USB-C opening does not tile the wall's face at h = %.1f" % h
        inside = set(patch)
        boundary_verts = []
        for f in patch:
            for e in f.edges:
                if any(g not in inside for g in e.link_faces):
                    for v in e.verts:
                        if v not in boundary_verts:
                            boundary_verts.append(v)
        rim = [v for key, v in vmap.items() if abs(key[2] - h) < tol]

        def angle(v):
            p = shell_of(v.co)
            return math.atan2(p[1] - cz, p[0] - cx) % (2 * math.pi)

        outer = sorted(boundary_verts, key=angle)                         # a rectangle round the centre and a convex rim inside it: both are in angular order, which is their order round the loop
        inner = sorted(rim, key=angle)
        rim_pts = [(shell_of(v.co)[0], shell_of(v.co)[1]) for v in inner]
        rims[round(h, 1)] = rim_pts
        bmesh.ops.delete(bm, geom=patch, context="FACES")
        # join the two loops with triangles, stepping round both in angular order (each triangle has two vertices on one loop and one on the other, so none is flat)
        n, m = len(outer), len(inner)
        ao, ai = [angle(v) for v in outer], [angle(v) for v in inner]
        i = j = 0
        triples = []
        while i < n or j < m:
            next_o = ao[i + 1] if i + 1 < n else ao[0] + 2 * math.pi
            next_i = ai[j + 1] if j + 1 < m else ai[0] + 2 * math.pi
            if i < n and (j >= m or next_o <= next_i):
                triples.append((outer[i], outer[(i + 1) % n], inner[j % m]))
                i += 1
            else:
                triples.append((outer[i % n], inner[(j + 1) % m], inner[j]))
                j += 1
        made = []
        for tri in triples:
            f = bm.faces.new(tri)
            f.normal_update()
            if f.normal.y * ny < 0:
                f.normal_flip()
            made.append(f)
        rim_area = abs(sum(rim_pts[k][0] * rim_pts[(k + 1) % m][1] - rim_pts[(k + 1) % m][0] * rim_pts[k][1] for k in range(m))) / 2
        assert abs(sum(f.calc_area() for f in made) - ((x1 - x0) * (z1 - z0) - rim_area)) < 0.05, "the window's new triangles do not add up"
        assert min(f.calc_area() for f in made) > 1e-7, "a flat triangle in the window"
        return len(made)

    trace("new walls created")
    n_in = window_around_opening(0.0, -1, 6.5, 4.0)
    n_out = window_around_opening(-3.0, 1, 8.5, 5.0)
    bm.normal_update()
    steps["the new USB-C opening cut (mm3 removed)"] = round(v0 - volume(), 1)
    assert abs(steps["the new USB-C opening cut (mm3 removed)"] - slot_volume) < 0.5, (steps, slot_volume)
    trace("new usb-c opening cut")

    after = {"open_edges": non_manifold(), "winding_errors": winding_errors(), "volume": volume()}
    assert after["open_edges"] == before["open_edges"] and after["winding_errors"] == 0, (before, after)
    sliver = sum(1 for f in bm.faces if f.calc_area() < 1e-7)
    assert sliver <= before["slivers"], "%d zero-area faces (v5 has %d)" % (sliver, before["slivers"])
    bm.to_mesh(obj.data)
    bm.free()
    return rims, {"steps (volume change, mm3)": steps, "open edges before / after": [before["open_edges"], after["open_edges"]], "winding errors after": after["winding_errors"],
                  "zero-area faces before / after": [before["slivers"], sliver],
                  "volume before / after (mm3)": [round(before["volume"], 1), round(after["volume"], 1)], "v5's USB-C opening moved by (x, z)": [round(dx, 3), round(dz, 3)],
                  "triangles in the two windows round the new opening (inner, outer)": [n_in, n_out]}


rims_by_h, report["back layout edit"] = edit_back_layout(back7)
USBC_RIMS = {"inner": rims_by_h[0.0], "outer": rims_by_h[-3.0]}                  # the new opening's two rim loops (x, z): the slot at the wall's inner face and the recess on its outside
log("the back case: amp posts, USB-C posts and opening, divider hole and slot", report["back layout edit"])
back_edited_layout = duplicate(back7, "case_back_v7_edited_layout", c_checks)      # the v5 mesh with all its edits and nothing added: for the new posts' hover tests
SPK_HOLES = [(SPK_CX + sx * SPK_PITCH / 2, SPK_CZ + sz * SPK_PITCH / 2) for sz in (-1, 1) for sx in (-1, 1)]


def spk_bosses(bm, e):
    """four bosses on the speaker's 42 mm square, each a 7 mm post with a blind insert hole in its top and a web to the wall it is nearest (embedded e mm in the wall)"""
    seg = 32
    h0, h1 = SPK_BOSS_H0, SPK_TOP_H
    for hx, hz in SPK_HOLES:
        def ring(r, h):
            return [bm.verts.new(shell_pt(hx + r * math.cos(2 * math.pi * k / seg), hz + r * math.sin(2 * math.pi * k / seg), h)) for k in range(seg)]

        out_lo, out_hi = ring(SPK_BOSS_R, h0), ring(SPK_BOSS_R, h1)
        in_hi, in_lo = ring(SPK_INSERT_D / 2, h1), ring(SPK_INSERT_D / 2, h1 - SPK_INSERT_DEPTH)
        bm.faces.new(out_lo[::-1])
        bm.faces.new(in_lo)
        for k in range(seg):
            j = (k + 1) % seg
            bm.faces.new((out_lo[k], out_lo[j], out_hi[j], out_hi[k]))
            bm.faces.new((out_hi[k], out_hi[j], in_hi[j], in_hi[k]))
            bm.faces.new((in_hi[k], in_hi[j], in_lo[j], in_lo[k]))
        inner = SPK_BOSS_R * 0.7                                                   # the web starts inside the post, clear of its hole
        x_a, x_b = hx - SPK_WEB / 2, hx + SPK_WEB / 2
        if hz < SPK_CZ:                                                            # near the bottom wall (z = 3.0)
            shell_box(bm, x_a, x_b, 3.0 - e, hz - inner, h0, h1)
        else:                                                                      # near the divider: its face is at z = 55.0 up to h 58 and 1 mm further (the relief) above that
            shell_box(bm, x_a, x_b, hz + inner, 55.0 + e, h0, RELIEF_H0)
            shell_box(bm, x_a, x_b, hz + inner, 55.0 + RELIEF_D + e, RELIEF_H0 - (1.0 if e >= 0 else e), h1)       # (the two boxes overlap by 1 mm in height so they fuse; hovering, the upper one starts 0.02 mm above the relief's floor)


# ---- the back case: the new features are separate solids added to the edited v5 mesh, each embedded 0.6 mm in the wall it stands on --------------------------
def pb_xz(xb, yb):
    """a point of the PowerBoost's board frame (x_b along the long edge from the micro-USB end, y_b across from the pad-row edge) in the shell frame (x, z): a turn of 180 degrees (determinant +1)"""
    return PB_X0 - xb, PB_Z0 - yb


def amp_xz(xb, yb):
    """a point of the amplifier's board frame (x_b across, y_b from the header edge) in the shell frame (x, z): a turn of 180 degrees, header edge up (toward the divider), terminal block down"""
    return AMP_X0 - xb, AMP_ZH - yb


def usbc_xz(xb, yb):
    """a point of the USB-C board's frame (seen from its component side, which faces the back wall) in the shell frame (x, z): a flip about the vertical axis, which is a rotation because the board is face down"""
    return USBC_X + USBC_PCB[0] / 2 - xb, USBC_Z + (yb - USBC_PCB[1] / 2)


def map_det(fn):
    """the determinant of the 2 x 2 matrix of a board-to-case map (x_b, y_b) -> (x, z): +1 turns the board (component side toward +h, the viewer), -1 turns it face down (toward -h) or mirrors it"""
    a, b, c = fn(0.0, 0.0), fn(1.0, 0.0), fn(0.0, 1.0)
    return round((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]), 9)


report["board maps: determinant of the 2 x 2 matrix from the board frame to the case (x, z)"] = {
    "PowerBoost (component side toward the cover: +1 required)": map_det(pb_xz), "amplifier (component side toward the cover: +1 required)": map_det(amp_xz),
    "USB-C board (component side toward the back wall: -1 required)": map_det(usbc_xz)}
assert map_det(pb_xz) == 1 and map_det(amp_xz) == 1 and map_det(usbc_xz) == -1, report["board maps: determinant of the 2 x 2 matrix from the board frame to the case (x, z)"]
log("board maps (determinants)", report["board maps: determinant of the 2 x 2 matrix from the board frame to the case (x, z)"])


def round_post(bm, cx, cz, r, h0, h1, hole_d=None, hole_depth=None, seg=32):
    """a closed round post along h at shell-frame (cx, cz) from h0 to h1, with an optional blind hole (hole_d wide, hole_depth deep) in its top"""
    def ring(rr, h):
        return [bm.verts.new(shell_pt(cx + rr * math.cos(2 * math.pi * k / seg), cz + rr * math.sin(2 * math.pi * k / seg), h)) for k in range(seg)]

    out_lo, out_hi = ring(r, h0), ring(r, h1)
    bm.faces.new(out_lo[::-1])
    if hole_d is None:
        bm.faces.new(out_hi)
        for k in range(seg):
            j = (k + 1) % seg
            bm.faces.new((out_lo[k], out_lo[j], out_hi[j], out_hi[k]))
        return
    in_hi, in_lo = ring(hole_d / 2, h1), ring(hole_d / 2, h1 - hole_depth)
    bm.faces.new(in_lo)
    for k in range(seg):
        j = (k + 1) % seg
        bm.faces.new((out_lo[k], out_lo[j], out_hi[j], out_hi[k]))
        bm.faces.new((out_hi[k], out_hi[j], in_hi[j], in_hi[k]))
        bm.faces.new((in_hi[k], in_hi[j], in_lo[j], in_lo[k]))


def pb_posts(bm, e):
    """the PowerBoost's two posts at its mounting holes: 7 mm round, tops at h = PB_POST_H, each with the insert hole in its top (embedded e mm in the floor)"""
    for xb, yb in PB_HOLES:
        cx, cz = pb_xz(xb, yb)
        round_post(bm, cx, cz, PB_POST_R, -e, PB_POST_H, SPK_INSERT_D, SPK_INSERT_DEPTH)


def pb_support(bm, e):
    """the plain support under the board's far half: no hole, its top at the same height as the posts (embedded e mm in the floor)"""
    cx, cz = pb_xz(*PB_SUPPORT_UV)
    round_post(bm, cx, cz, PB_SUPPORT_R, -e, PB_POST_H)


def pb_mount(bm, e):
    pb_posts(bm, e)
    pb_support(bm, e)


def amp_posts(bm, e):
    """the amplifier's two posts at its mounting holes, 15.0 mm tall, with the insert hole in their tops (embedded e mm in the back wall)"""
    for xb, yb in AMP_HOLES:
        cx, cz = amp_xz(xb, yb)
        round_post(bm, cx, cz, AMP_POST_R, -e, AMP_POST_H, SPK_INSERT_D, SPK_INSERT_DEPTH)


def usbc_posts(bm, e):
    """the USB-C board's four posts at its mounting holes, 8.3 mm tall, with the insert hole in their tops (embedded e mm in the back wall)"""
    for xb, yb in USBC_HOLES:
        cx, cz = usbc_xz(xb, yb)
        round_post(bm, cx, cz, USBC_POST_R, -e, USBC_POST_H, SPK_INSERT_D, SPK_INSERT_DEPTH)


def shell_prism_z(bm, pts_xh, z0, z1):
    """a closed prism along z over an outline given in the shell frame's (x, h), from z0 to z1 (an n-gon top and bottom; the outline may be concave)"""
    low = [bm.verts.new((SX0 + x, SY_FLOOR - h, z0)) for x, h in pts_xh]
    high = [bm.verts.new((SX0 + x, SY_FLOOR - h, z1)) for x, h in pts_xh]
    bm.faces.new(low[::-1])
    bm.faces.new(high)
    for i in range(len(pts_xh)):
        j = (i + 1) % len(pts_xh)
        bm.faces.new((low[i], low[j], high[j], high[i]))


def bat_brackets(bm, e):
    """four corner brackets round the battery, 6 mm tall on the bottom wall (embedded e mm in it): the speaker chamber's wall is the cell's left stop, so on the left a bracket is only a rib along x that
    starts in the wall; on the right each is an L (a leg along x and a leg along h, one solid) with a gap between them for the cell's lead"""
    z0, z1 = BAT_Z0 - e, BAT_Z0 + BRK_H
    xr = BAT_X0 + BATTERY[1] + BRK_CLEAR                                  # the clear space's right side
    h_lo, h_hi = BAT_H0 - BRK_BACK_CLEAR, BAT_H1 + BRK_CLEAR              # its back and front sides
    for h_a, h_b in ((h_lo - BRK_WALL, h_lo), (h_hi, h_hi + BRK_WALL)):
        shell_box(bm, BAT_WALL_X - e, BAT_WALL_X + BRK_LEG, z0, z1, h_a, h_b)        # left: a rib that starts in the chamber's wall
    for oh, side in ((h_lo, -1), (h_hi, +1)):                              # right: the L round the corner (xr, oh); side = -1 for the back corner, +1 for the front one
        shell_prism_z(bm, l_bracket(xr, oh, +1, side, BRK_WALL, BRK_LEG), z0, z1)


def append_group(target, builder, name, e):
    """add the solids to the target's mesh as separate closed shells, leaving every original face exactly as it was"""
    bm = bmesh.new()
    builder(bm, e)
    tool = make_object(name, bm, c_checks)           # (recalculates the outward normals of the new solids only)
    merged = bmesh.new()
    merged.from_mesh(target.data)
    merged.from_mesh(tool.data)                      # from_mesh appends
    merged.to_mesh(target.data)
    merged.free()
    bpy.data.objects.remove(tool)


for name, builder in (("battery brackets", bat_brackets), ("speaker bosses", spk_bosses), ("powerboost mount", pb_mount), ("amplifier posts", amp_posts), ("usb-c posts", usbc_posts)):
    append_group(back7, builder, name, EMBED)
log("added the battery's brackets, the speaker bosses, the PowerBoost's posts and support, the amplifier's posts and the USB-C posts to the back case")
bm = bmesh.new()                                      # the bosses hovering 0.02 mm off the walls, and probes that must stay inside the insert holes
spk_bosses(bm, -0.02)
spk_hover = make_object("speaker_bosses_hover", bm, c_checks)
bm = bmesh.new()
for hx, hz in SPK_HOLES:
    add_prism(bm, [(SX0 + hx + 1.4 * math.cos(2 * math.pi * k / 24), hz + 1.4 * math.sin(2 * math.pi * k / 24)) for k in range(24)], SY_FLOOR - (SPK_TOP_H - 0.05), SY_FLOOR - (SPK_TOP_H - SPK_INSERT_DEPTH + 0.1))
spk_hole_probes = make_object("speaker_insert_hole_probes", bm, c_checks)
bm = bmesh.new()                                      # the new features hovering 0.02 mm clear of what they stand on, for the conflict tests against the edited v5 mesh
for builder in (bat_brackets, amp_posts, usbc_posts, pb_mount):
    builder(bm, -0.02)
layout_hover = make_object("layout_features_hover", bm, c_checks)
bm = bmesh.new()                                      # the PowerBoost's posts and support hovering 0.02 mm above the floor, the support alone
pb_mount(bm, -0.02)
pb_hover = make_object("powerboost_mount_hover", bm, c_checks)
bm = bmesh.new()
pb_support(bm, -0.02)
pb_support_hover = make_object("powerboost_support_hover", bm, c_checks)
bm = bmesh.new()
amp_posts(bm, -0.02)
amp_posts_hover = make_object("amp_posts_hover", bm, c_checks)
bm = bmesh.new()
usbc_posts(bm, -0.02)
usbc_posts_hover = make_object("usbc_posts_hover", bm, c_checks)
bm = bmesh.new()
bat_brackets(bm, -0.02)
bat_brackets_hover = make_object("battery_brackets_hover", bm, c_checks)


def insert_probes(centres, top_h, label):
    """probes (a 2.8 mm and a 3.2 mm round bar) that stand in each insert hole: the narrow one must stay clear of the post, the wide one must touch it"""
    probes = {}
    for tag, radius in (("2.8 mm", 1.4), ("3.2 mm", 1.6)):
        bm = bmesh.new()
        for cx, cz in centres:
            add_prism(bm, [(SX0 + cx + radius * math.cos(2 * math.pi * k / 24), cz + radius * math.sin(2 * math.pi * k / 24)) for k in range(24)], SY_FLOOR - (top_h - 0.05), SY_FLOOR - (top_h - SPK_INSERT_DEPTH + 0.1))
        probes[tag] = make_object("%s_insert_hole_probes_%s" % (label, tag.split()[0]), bm, c_checks)
    return probes


pb_probes = insert_probes([pb_xz(xb, yb) for xb, yb in PB_HOLES], PB_POST_H, "powerboost")
amp_probes = insert_probes([amp_xz(xb, yb) for xb, yb in AMP_HOLES], AMP_POST_H, "amp")
usbc_probes = insert_probes([usbc_xz(xb, yb) for xb, yb in USBC_HOLES], USBC_POST_H, "usbc")
report["back v7"] = mesh_stats(back7)

# ---- stand-in parts (fit checks and previews) ---------------------------------------------------------------------------------------
PALETTE = {}


def paint(obj, rgba):
    obj.color = rgba
    key = tuple(round(c, 3) for c in rgba)
    if key not in PALETTE:
        material = bpy.data.materials.new("colour_%d" % len(PALETTE))
        material.diffuse_color = rgba
        PALETTE[key] = material
    obj.data.materials.clear()
    obj.data.materials.append(PALETTE[key])


def ghost(name, color, builder, collection=c_parts):
    bm = bmesh.new()
    builder(bm)
    obj = make_object(name, bm, collection)
    paint(obj, color)
    return obj


def make_card(name, y_front, y_back, collection=c_parts):
    """the card, standing in its slot: rounded corners, a UV map on its front face so a picture can be shown"""
    bm = bmesh.new()
    outline = rounded_rect(XC - CARD_W / 2, XC + CARD_W / 2, Z_B, Z_B + CARD_H, CARD_R)
    front_face = add_prism(bm, [(CX0 + x, z) for x, z in outline], y_front, y_back)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    uv = bm.loops.layers.uv.new("UVMap")
    for loop in front_face.loops:
        loop[uv].uv = ((loop.vert.co.x - CX0 - (XC - CARD_W / 2)) / CARD_W, (loop.vert.co.z - Z_B) / CARD_H)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    paint(obj, (0.16, 0.36, 0.72, 1.0))
    if CARD_ART and os.path.exists(CARD_ART):
        image = bpy.data.images.load(CARD_ART)
        image.pack()
        material = bpy.data.materials.new("card_art")
        material.use_nodes = True
        node = material.node_tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        material.node_tree.links.new(node.outputs["Color"], material.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
        obj.data.materials.clear()
        obj.data.materials.append(material)
    return obj


SEAT_BACK = CY_OUTER + SLOT_T1 - 0.05      # the card pressed against the pocket's back wall, lifted 0.05 mm so touching faces do not count
card = make_card("card_cr80", SEAT_BACK - CARD_T, SEAT_BACK)


def reader_outline(inset=0.0):
    """the board's outline in the cover frame (x, z), corners cut, optionally pulled in by `inset`"""
    x0, x1, z0, z1 = XC - PN532[0] / 2 + inset, XC + PN532[0] / 2 - inset, READER_Z - PN532[1] / 2 + inset, READER_Z + PN532[1] / 2 - inset
    c = PN532_CHAMFER
    return [(x0 + c, z0), (x1 - c, z0), (x1, z0 + c), (x1, z1 - c), (x1 - c, z1), (x0 + c, z1), (x0, z1 - c), (x0, z0 + c)]


def reader_body(bm):
    """the board (its two 3.35 mm holes through it) resting on the posts and the pads, and over it the envelope of its parts: a block pulled in 1 mm from the edges, with a 6 mm well round each screw"""
    plate_with_holes(bm, reader_outline(), [(x, z, PN532_BORE / 2) for x, z in READER_POSTS], READER_POST_H, READER_POST_H + PN532_T)
    plate_with_holes(bm, reader_outline(1.0), [(x, z, 3.0) for x, z in READER_POSTS], READER_POST_H + PN532_T, READER_POST_H + PN532_T + PN532_PARTS_H)


def reader_screws_body(bm):
    """an M2.5 x 6 mm screw with a washer through each hole: the shank reaches (length) below the washer's top, so it ends inside the post's insert hole"""
    length, wt, wd, hh, hd = READER_SCREW
    top = READER_POST_H + PN532_T
    for x, z in READER_POSTS:
        for r, a, b in ((1.25, top + wt - length, top + wt), (wd / 2, top, top + wt), (hd / 2, top + wt, top + wt + hh)):
            add_prism(bm, [(CX0 + x + r * math.cos(2 * math.pi * k / 32), z + r * math.sin(2 * math.pi * k / 32)) for k in range(32)], CY_PLATE + a, CY_PLATE + b)


reader = ghost("pn532_reader_v7", (0.95, 0.55, 0.1, 1.0), reader_body)
reader_screws = ghost("pn532_screws", (0.55, 0.56, 0.60, 1.0), reader_screws_body)
# the parts that sit in the back case
battery = ghost("battery_2500mAh", (0.15, 0.35, 0.95, 1), lambda b: shell_box(b, BAT_X0, BAT_X0 + BATTERY[1], BAT_Z0, BAT_Z0 + BATTERY[0], BAT_H0, BAT_H1))


def pb_box(bm, x0, x1, y0, y1, h0, h1):
    """a box given in the PowerBoost's board frame (x_b0, x_b1, y_b0, y_b1) and shell heights h0, h1"""
    xa, za = pb_xz(x0, y0)
    xb2, zb2 = pb_xz(x1, y1)
    shell_box(bm, min(xa, xb2), max(xa, xb2), min(za, zb2), max(za, zb2), h0, h1)


def pb_part(key):
    x0, x1, y0, y1, ht = PB_PARTS[key]
    return lambda b: pb_box(b, x0, x1, y0, y1, PB_POST_H + PB_T, PB_POST_H + PB_T + ht)


def pb_tails_builder(bm):
    for x0, x1, y0, y1, depth in PB_TAILS:
        pb_box(bm, x0, x1, y0, y1, PB_POST_H - depth, PB_POST_H)


def pb_board_builder(bm):
    """the board's outline with rounded corners (the mounting holes are not drawn), resting on the two posts and the support"""
    outline = rounded_rect(PB_X0 - PB_L, PB_X0, PB_Z0 - PB_W, PB_Z0, PB_CORNER)
    add_prism(bm, [(SX0 + x, z) for x, z in outline], SY_FLOOR - (PB_POST_H + PB_T), SY_FLOOR - PB_POST_H)


powerboost = ghost("powerboost_1000c", (0.9, 0.2, 0.2, 1), pb_board_builder)
pb_usba = ghost("powerboost_usba", (0.72, 0.74, 0.78, 1), pb_part("usba"))
pb_jst = ghost("powerboost_jst", (0.96, 0.96, 0.92, 1), pb_part("jst"))
pb_microusb = ghost("powerboost_microusb", (0.72, 0.74, 0.78, 1), pb_part("microusb"))
pb_inductor = ghost("powerboost_inductor", (0.25, 0.25, 0.28, 1), pb_part("inductor"))
pb_tails = ghost("powerboost_tails", (1.0, 0.0, 0.5, 1), pb_tails_builder)
pb_all = (powerboost, pb_usba, pb_jst, pb_microusb, pb_inductor, pb_tails)


def amp_box(bm, x0, x1, y0, y1, h0, h1):
    """a box given in the amplifier's board frame (x_b0, x_b1, y_b0, y_b1) and shell heights h0, h1"""
    xa, za = amp_xz(x0, y0)
    xb2, zb2 = amp_xz(x1, y1)
    shell_box(bm, min(xa, xb2), max(xa, xb2), min(za, zb2), max(za, zb2), h0, h1)


AMP_TOP = AMP_POST_H + AMP_PCB[2]                                            # the board's component face
amp_pcb = ghost("amp_pcb", (0.2, 0.4, 0.8, 1), lambda b: amp_box(b, 0, AMP_PCB[0], 0, AMP_PCB[1], AMP_POST_H, AMP_TOP))
amp_terminal = ghost("amp_terminal", (0.1, 0.1, 0.1, 1), lambda b: amp_box(b, AMP_TERMINAL[0], AMP_TERMINAL[1], AMP_TERMINAL[2], AMP_TERMINAL[3], AMP_TOP, AMP_TOP + AMP_TERMINAL[4]))
amp_header = ghost("amp_header", (0.05, 0.05, 0.05, 1), lambda b: amp_box(b, AMP_HEADER[0], AMP_HEADER[1], AMP_HEADER[2], AMP_HEADER[3], AMP_TOP, AMP_TOP + AMP_HEADER[4]))
def amp_plug_boxes(bm):
    """an upright Dupont connector on each of the five header pads the wires use"""
    for name in AMP_PI_PINS:
        xb = AMP_PINS[name]
        amp_box(bm, xb - DUPONT[0] / 2, xb + DUPONT[0] / 2, 2.54 - DUPONT[1] / 2, 2.54 + DUPONT[1] / 2, AMP_TOP + AMP_HEADER[4], AMP_TOP + AMP_HEADER[4] + DUPONT[2])


amp_plugs = ghost("amp_connectors_keepout", (1.0, 0.0, 0.5, 1), amp_plug_boxes)
amp_all = (amp_pcb, amp_terminal, amp_header, amp_plugs)
USBC_TOP = USBC_POST_H + USBC_PCB[2]
usbc_pcb = ghost("usbc_pcb", (0.8, 0.2, 0.2, 1), lambda b: shell_box(b, USBC_X - USBC_PCB[0] / 2, USBC_X + USBC_PCB[0] / 2, USBC_Z - USBC_PCB[1] / 2, USBC_Z + USBC_PCB[1] / 2, USBC_POST_H, USBC_TOP))
usbc_receptacle = ghost("usbc_receptacle", (0.7, 0.7, 0.7, 1), lambda b: add_prism(
    b, [(SX0 + x, z) for x, z in rounded_rect(USBC_X - USBC_RECEPTACLE[0] / 2, USBC_X + USBC_RECEPTACLE[0] / 2, USBC_Z - USBC_RECEPTACLE[1] / 2, USBC_Z + USBC_RECEPTACLE[1] / 2, USBC_RECEPTACLE[1] / 2, 12)],
    SY_FLOOR - USBC_POST_H, SY_FLOOR + USBC_RECEPTACLE[2] - USBC_POST_H))
usbc_all = (usbc_pcb, usbc_receptacle)
report["battery on the base (mm)"] = {
    "cell x": [BAT_X0, round(BAT_X0 + BATTERY[1], 2)], "cell h": [BAT_H0, BAT_H1], "cell z": [BAT_Z0, round(BAT_Z0 + BATTERY[0], 2)], "play to the chamber's wall": BAT_PLAY,
    "brackets: clear (right, front), clear (back), wall, leg, height": [BRK_CLEAR, BRK_BACK_CLEAR, BRK_WALL, BRK_LEG, BRK_H],
    "lead exit (end centre) x, h": [round(BAT_X0 + BATTERY[1], 2), round((BAT_H0 + BAT_H1) / 2, 2)],
}
log("battery on the base", report["battery on the base (mm)"])


def plan_distance_to_box(px, pz, x0, x1, z0, z1):
    return math.hypot(max(x0 - px, 0.0, px - x1), max(z0 - pz, 0.0, pz - z1))


sx, sz = pb_xz(*PB_SUPPORT_UV)
support_to_hole = min(math.hypot(PB_SUPPORT_UV[0] - xb, PB_SUPPORT_UV[1] - yb) - PB_SUPPORT_R - drill / 2 for xb, yb, drill in PB_THROUGH)
support_to_tail = min(plan_distance_to_box(*PB_SUPPORT_UV, x0, x1, y0, y1) - PB_SUPPORT_R for x0, x1, y0, y1, _ in PB_TAILS)
post_to_tail = min(plan_distance_to_box(xb, yb, x0, x1, y0, y1) - PB_POST_R for xb, yb in PB_HOLES for x0, x1, y0, y1, _ in PB_TAILS)
post_to_hole = min(math.hypot(xb - hx, yb - hy) - PB_POST_R - drill / 2 for xb, yb in PB_HOLES for hx, hy, drill in PB_THROUGH)
assert support_to_hole >= PB_SUPPORT_CLEAR and support_to_tail >= PB_SUPPORT_CLEAR, "the support must stay %.1f mm clear of every through-hole and tail" % PB_SUPPORT_CLEAR
assert post_to_tail >= 1.0 and post_to_hole >= 1.0, "a post would be less than 1 mm from a through-hole or a tail"
report["powerboost mount (mm)"] = {
    "board": {"x": [round(PB_X0 - PB_L, 3), PB_X0], "z": [round(PB_Z0 - PB_W, 3), PB_Z0], "underside h": PB_POST_H, "top face h": round(PB_POST_H + PB_T, 2)},
    "post centres (x, z)": [[round(c, 2) for c in pb_xz(xb, yb)] for xb, yb in PB_HOLES], "post diameter": 2 * PB_POST_R, "post top h": PB_POST_H,
    "support centre (x, z)": [round(sx, 2), round(sz, 2)], "support diameter": 2 * PB_SUPPORT_R,
    "support to the nearest through-hole's edge": round(support_to_hole, 2), "support to the nearest tail volume": round(support_to_tail, 2),
    "post to the nearest through-hole's edge": round(post_to_hole, 2), "post to the nearest tail volume": round(post_to_tail, 2),
}
log("powerboost mount", report["powerboost mount (mm)"])


def pi_plug_keepout(key):
    """the moulded end of a cable plug in one of the Pi's ports, as a keep-out volume: centred on the receptacle, from its mouth straight out through the top wall"""
    def build(b):
        port = PI_PORTS[key]
        xc = PI_CX + PI_BOARD_L / 2 - port["u"]
        hc = PI_POST_H + PI_BOARD_T + port["height"] / 2
        w, t = port["plug"]
        z0 = PI_CZ + PI_BOARD_W / 2 - PI_MOUTH_V[key]
        shell_box(b, xc - w / 2, xc + w / 2, z0, z0 + PI_PLUG_LEN, hc - t / 2, hc + t / 2)
    return build


pi_plug_usb = ghost("pi_usb_plug_keepout", (1.0, 0.0, 0.5, 1), pi_plug_keepout("usb"))
pi_plug_hdmi = ghost("pi_hdmi_plug_keepout", (1.0, 0.0, 0.5, 1), pi_plug_keepout("hdmi"))


def shell_prism(bm, pts_xz, h0, h1):
    add_prism(bm, [(SX0 + x, z) for x, z in pts_xz], SY_FLOOR - h1, SY_FLOOR - h0)


def circle_pts(cx, cz, r, n=40):
    return [(cx + r * math.cos(2 * math.pi * k / n), cz + r * math.sin(2 * math.pi * k / n)) for k in range(n)]


def spk_plate_pts():
    a, c = SPK_PLATE / 2, SPK_PLATE / 2 - SPK_CHAMFER
    return [(SPK_CX + dx, SPK_CZ + dz) for dx, dz in ((c, -a), (a, -c), (a, c), (c, a), (-c, a), (-a, c), (-a, -c), (-c, -a))]


spk_front = SPK_TOP_H + SPK_PLATE_T                                  # the plate's front face
spk_back = spk_front - SPK_DEPTH                                     # the back of the magnet
spk_magnet_top = spk_back + SPK_MAGNET_H
spk_plate = ghost("speaker_plate", (0.45, 0.30, 0.10, 1), lambda b: shell_prism(b, spk_plate_pts(), SPK_TOP_H, spk_front))


def surround_builder(b):
    shell_prism(b, circle_pts(SPK_CX, SPK_CZ, SPK_CREST_D / 2), spk_front, spk_front + SPK_CREST_H)
    shell_prism(b, circle_pts(SPK_CX, SPK_CZ, SPK_FLANGE_D / 2), spk_front, spk_front + SPK_FLANGE_H)


spk_surround = ghost("speaker_surround", (0.1, 0.1, 0.1, 1), surround_builder)
spk_basket = ghost("speaker_basket", (0.55, 0.38, 0.14, 1), lambda b: shell_prism(b, circle_pts(SPK_CX, SPK_CZ, SPK_BASKET_D / 2), spk_magnet_top, SPK_TOP_H))
spk_magnet = ghost("speaker_magnet", (0.2, 0.2, 0.22, 1), lambda b: shell_prism(b, circle_pts(SPK_CX, SPK_CZ, SPK_MAGNET_D / 2), spk_back, spk_magnet_top))
spk_parts = (spk_plate, spk_surround, spk_basket, spk_magnet)
spk_crest_probe = ghost("speaker_crest_probe", (1, 0, 1, 1), lambda b: shell_prism(b, circle_pts(SPK_CX, SPK_CZ, 15.0), spk_front + SPK_CREST_H, spk_front + SPK_CREST_H + 0.1), collection=c_checks)


def ep_part(rng, from_top=True):
    """(x0, x1, z0, z1, height) in the cover frame for a part listed as (x offsets from EP_XL, z offsets from the top edge, or from the bottom edge if from_top is False, height)"""
    x0, x1, a, b, h = rng
    z0, z1 = (EP_ZT - b, EP_ZT - a) if from_top else (EP_ZB + a, EP_ZB + b)
    return EP_XL + x0, EP_XL + x1, z0, z1, h


def hat_boxes(bm, parts=("glass", "pcb", "flex", "conn", "socket", "zif", "ic", "coil")):
    if "glass" in parts:
        cover_box(bm, EP_XL + EP_GLASS_X0, EP_XL + EP_GLASS_X0 + EP_GLASS_L, EP_ZC - EP_GLASS_W / 2, EP_ZC + EP_GLASS_W / 2, 0.0, EP_PCB_D0)
    if "pcb" in parts:
        cover_box(bm, EP_XL, EP_XR, EP_ZB, EP_ZT, EP_PCB_D0, EP_PCB_D1)
    if "flex" in parts:                                                 # the flex tail's fold round the board's end (it is 14.3 wide in the panel drawing; its thickness and bend are assumed)
        cover_box(bm, EP_XR - 0.5, EP_XR + EP_FLEX_FOLD, EP_ZC - 7.3, EP_ZC + 7.3, 0.4, EP_PCB_D1 + 0.4)
    for key, rng, top in (("conn", EP_CONN, True), ("socket", EP_SOCKET, False), ("zif", EP_ZIF, True), ("ic", EP_IC, True), ("coil", EP_COIL, True)):
        if key in parts:
            x0, x1, z0, z1, h = ep_part(rng, top)
            cover_box(bm, x0, x1, z0, z1, EP_PCB_D1, EP_PCB_D1 + h)


def plug_keepout(bm):
    """the cable's plug beyond the connector's mouth and the first stretch of cable, as a keep-out volume"""
    x0, x1, z0, z1, h = ep_part(EP_CONN, True)                      # z1 is the connector's mouth
    cover_box(bm, x0 - EP_PLUG_HOLE, x1 + EP_PLUG_HOLE, z1, EP_ZT + EP_PLUG_BEYOND, EP_PCB_D1, EP_PCB_D1 + h)
    cover_box(bm, x0, x1, EP_ZT + EP_PLUG_BEYOND, EP_ZT + EP_PLUG_BEYOND + EP_PLUG_STUB, EP_PCB_D1 + 1.7, EP_PCB_D1 + h - 1.0)


ep_parts_colours = {"glass": (0.93, 0.93, 0.90, 1), "pcb": (0.10, 0.28, 0.62, 1), "flex": (0.85, 0.55, 0.15, 1), "conn": (0.95, 0.95, 0.92, 1), "socket": (0.08, 0.08, 0.09, 1), "zif": (0.75, 0.62, 0.30, 1), "ic": (0.15, 0.15, 0.15, 1), "coil": (0.25, 0.25, 0.28, 1)}
ep_ghosts = {key: ghost("epaper_%s" % key, colour, lambda b, key=key: hat_boxes(b, (key,))) for key, colour in ep_parts_colours.items()}
ep_plug = ghost("epaper_plug_keepout", (1.0, 0.0, 0.5, 1), plug_keepout)
bm = bmesh.new()
hat_boxes(bm)
ep_hat = make_object("epaper_hat_all", bm, c_checks)          # every part of the HAT as one body, for the sweeps
for obj in (back7, front7):
    paint(obj, (0.80, 0.80, 0.82, 1))
for obj in (back5, front5, knob5):
    paint(obj, (0.6, 0.6, 0.62, 1))
paint(filler, (0.95, 0.75, 0.25, 1))
paint(cover_hover, (1, 0, 1, 1))


# ---- fit checks -----------------------------------------------------------------------------------------------------------------------
def world_bm(obj, shift=Vector((0, 0, 0))):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.transform(Matrix.Translation(shift) @ obj.matrix_world)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    return bm


def overlaps(a, b, shift_a=Vector((0, 0, 0)), shift_b=Vector((0, 0, 0))):
    bm_a, bm_b = world_bm(a, shift_a), world_bm(b, shift_b)
    found = BVHTree.FromBMesh(bm_a).overlap(BVHTree.FromBMesh(bm_b))
    count = len(found)
    bm_a.free()
    bm_b.free()
    return count


ZERO = Vector((0, 0, 0))
IN = Vector((0, 0.05, 0))
fits = {}
# the card in its slot, at every position it passes through while being pushed in from the top
sweep_bad = []
positions = 0
for dz in (0.05, 3.0, 8.0, 15.0, 25.0, 40.0):                    # from seated (0.05 mm above the bottom wall, so touching faces do not count) up to well above the top edge
    for dx in (-SIDE_CLEAR + 0.05, 0.0, SIDE_CLEAR - 0.05):         # centred, and pushed against either side wall
        for dy in (0.0, -(SLOT_T1 - SLOT_T0 - CARD_T) + 0.1):       # pressed against the back wall, and pushed forward against the lips
            positions += 1
            n = overlaps(card, front7, Vector((dx, dy, dz)))
            if n:
                sweep_bad.append((dz, dx, dy, n))
fits["card sweep: positions tried"] = positions
fits["card sweep: positions that touch the cover"] = len(sweep_bad)
fits["card sweep: first failures"] = sweep_bad[:6]
card_bad_edge = overlaps(card, front7, Vector((SIDE_CLEAR + 0.05, 0, 0)))     # a deliberate collision: proves the test can fail
fits["control: card pushed 0.35 mm into the side wall (must be > 0)"] = card_bad_edge
fits["card vs cover (seated)"] = overlaps(card, front7, Vector((0, 0, 0.05)))
# retention: with the card pushed fully to one side, trying to move it forward must be blocked by the lips (these must all be > 0)
forward = -(SLOT_T1 - 0.05 - CARD_T - (LIP_T - 0.15))                           # forward far enough to put the card's front face 0.15 mm inside the lips' thickness
for label, dx in (("left", -(SIDE_CLEAR - 0.05)), ("right", SIDE_CLEAR - 0.05), ("centred", 0.0)):
    fits["retention: card pushed %s then forward is blocked by the lips (must be > 0)" % label] = overlaps(card, front7, Vector((dx, forward, 0.05)))
fits["reader vs cover (lifted 0.05)"] = overlaps(reader, front7, IN)
fits["reader features (brackets, posts, pads; hovering 0.02) vs v5 cover"] = overlaps(cover_hover, front5)
fits["screws (M2.5 x 6 mm with washers) through the board's holes vs cover"] = overlaps(reader_screws, front7)
fits["control: reader 0.1 mm lower than the posts' tops (must be > 0: it rests on them)"] = overlaps(reader, front7, Vector((0, -0.1, 0)))
fits["control: the same lowered reader touches the plain pads (must be > 0: they are as tall as the posts)"] = overlaps(reader, reader_pads_hover, Vector((0, -0.1, 0)))
fits["reader insert holes: a 2.8 mm probe in each hole touches the cover (must be 0)"] = overlaps(reader_probes["2.8 mm"], front7)
fits["control: a 3.2 mm probe in each reader insert hole touches the cover (must be > 0)"] = overlaps(reader_probes["3.2 mm"], front7)
fits["control: a screw pushed 0.5 mm sideways touches the post's insert hole wall (must be > 0)"] = overlaps(reader_screws, front7, Vector((0.5, 0, 0)))


def pocket_floor_report():
    """rays from inside the card's pocket toward the case over a grid covering each post and pad: where the pocket's back wall is, and how much solid lies behind it before the first free surface"""
    tree = BVHTree.FromBMesh(world_bm(front7))
    wall_y = CY_OUTER + SLOT_T1
    worst_wall, thinnest, n = 0.0, 1e9, 0
    for x, z in READER_POSTS + READER_PADS:
        half = (READER_POST_R if (x, z) in READER_POSTS else READER_PAD / 2) - 0.05          # stay just inside the footprint: a ray exactly on a side face is ambiguous
        steps = int(2 * half / 0.25)
        for i in range(steps + 1):
            for j in range(steps + 1):
                px, pz = x - half + i * 0.25, z - half + j * 0.25
                if (x, z) in READER_POSTS and math.hypot(px - x, pz - z) > half:
                    continue
                hit = tree.ray_cast(Vector((CX0 + px, wall_y - 0.1, pz)), Vector((0, 1, 0)), 2.0)
                if hit[0] is None:
                    continue
                worst_wall = max(worst_wall, abs(hit[0].y - wall_y))
                nxt = tree.ray_cast(hit[0] + Vector((0, 0.001, 0)), Vector((0, 1, 0)), 30.0)
                if nxt[0] is not None:
                    thinnest = min(thinnest, nxt[0].y - hit[0].y)
                n += 1
    return n, round(worst_wall, 4), round(thinnest, 3)


pocket_n, pocket_dev, pocket_thin = pocket_floor_report()
fits["reader mount: sight lines from the card's pocket through each post and pad (points tried)"] = pocket_n
fits["reader mount: how far the pocket's back wall is off its place under the posts and pads (mm; must be 0)"] = pocket_dev
fits["reader mount: thinnest solid behind the pocket's back wall under the posts and pads (mm; the plate alone is %.1f, an insert hole's floor leaves %.1f)" % (FLOOR, FLOOR + READER_POST_H - SPK_INSERT_DEPTH)] = pocket_thin
# the reader's board dropped in from the case side: straight down between the brackets onto the posts, at every height from above the brackets to resting, centred and 0.9 mm off to each side
# (the opening leaves 1.0 mm on every side); 1.1 mm off must touch a bracket, so the 1.0 mm clearance is real
drop, drop_bad = 0, []
for d_at in (16.0, 13.0, 11.0, 10.3, 9.0, 8.0, 7.0, READER_POST_H + 0.05):
    for dx in (-0.9, 0.0, 0.9):
        for dz in (-0.9, 0.0, 0.9):
            drop += 1
            n_touch = overlaps(reader, front7, Vector((dx, d_at - READER_POST_H, dz)))
            if n_touch:
                drop_bad.append((d_at, dx, dz, n_touch))
fits["reader dropped onto the posts between the brackets: positions tried"] = drop
fits["reader dropped onto the posts between the brackets: positions that touch the cover"] = drop_bad[:6]
fits["control: reader 1.1 mm off to the side, level with the brackets, touches a bracket (must be > 0)"] = overlaps(reader, front7, Vector((1.1, 8.0 - READER_POST_H, 0.0)))
# the screws: the heads and washers fit in the envelope's wells; the board can shift 0.4 mm on its screws (the holes are 3.35 mm for a 2.5 mm shank), 0.5 mm it cannot
DOWN = Vector((0, -0.05, 0))                                                      # the board 0.05 mm lower, so the washers lying on it do not count as touching
fits["screws, washers and heads vs the board's envelope (wells 6 mm wide; must be 0)"] = overlaps(reader, reader_screws, DOWN)
for label, vec in (("0.4 mm in x", Vector((0.4, 0, 0))), ("0.4 mm in z", Vector((0, 0, 0.4)))):
    fits["board shifted %s on its screws still clears them (must be 0)" % label] = overlaps(reader, reader_screws, DOWN + vec)
fits["control: board shifted 0.5 mm in x touches the screws (must be > 0)"] = overlaps(reader, reader_screws, DOWN + Vector((0.5, 0, 0)))
# the filler: clear of the cover on every side
for label, shift in (("+x", Vector((0.15, 0, 0))), ("-x", Vector((-0.15, 0, 0))), ("+z", Vector((0, 0, 0.15))), ("-z", Vector((0, 0, -0.15))), ("toward the back wall", Vector((0, 0.15, 0)))):
    fits["filler moved 0.15 mm %s touches the cover" % label] = overlaps(filler, front7, shift)
fits["filler at rest touches the cover"] = overlaps(filler, front7)
# the parts of the back case
UP = Vector((0, -0.05, 0))      # 0.05 mm up from the back wall (h grows toward -Y)
RAISE = Vector((0, 0, 0.05))    # 0.05 mm up from the bottom wall
fits["battery vs back case (lifted 0.05 off the bottom wall)"] = overlaps(battery, back7, RAISE)
drop = 0
drop_bad = []
for dz in (0.05, 2.0, 6.0, 12.0, 25.0, 45.0):                       # lowered straight onto the bottom wall from well above the brackets (nothing else is installed yet)
    for dx in (-BAT_PLAY + 0.05, 0.0, BRK_CLEAR - 0.05):            # against the chamber's wall, centred, against the brackets' end walls
        for dh in (-BRK_BACK_CLEAR + 0.05, 0.0, BRK_CLEAR - 0.05):  # toward the back wall, centred, toward the front
            drop += 1
            n = overlaps(battery, back7, Vector((dx, -dh, dz)))
            if n:
                drop_bad.append((dz, dx, dh, n))
fits["battery lowered onto the bottom wall between the brackets: positions tried"] = drop
fits["battery lowered onto the bottom wall between the brackets: positions that touch the case"] = drop_bad[:6]
for label, vec in (("0.35 mm toward the right-hand brackets", Vector((0.35, 0, 0.05))), ("0.25 mm into the chamber's wall", Vector((-0.25, 0, 0.05))),
                   ("0.35 mm toward the back wall", Vector((0, 0.35, 0.05))), ("0.35 mm toward the front", Vector((0, -0.35, 0.05))), ("0.1 mm into the bottom wall", Vector((0, 0, -0.1)))):
    fits["control: battery moved %s touches the case (must be > 0)" % label] = overlaps(battery, back7, vec)
for part in pb_all + amp_all + (usbc_pcb,):
    fits["%s vs back case (lifted 0.05)" % part.name] = overlaps(part, back7, UP)
fits["usbc_receptacle vs back case (it passes through the slot, 0.1 mm clear all round; must be 0)"] = overlaps(usbc_receptacle, back7)
fits["control: the receptacle moved 0.25 mm sideways touches the slot's rim (must be > 0)"] = overlaps(usbc_receptacle, back7, Vector((0.25, 0, 0)))
fits["the receptacle moved 0.05 mm up or down in z still clears the slot (must be 0)"] = overlaps(usbc_receptacle, back7, Vector((0, 0, 0.05))) + overlaps(usbc_receptacle, back7, Vector((0, 0, -0.05)))
others = pb_all + amp_all + usbc_all + (battery,)
fits["every stand-in of the back case against every other (battery, amp, PowerBoost with its keep-out, USB-C board)"] = sum(overlaps(a, b) for i, a in enumerate(others) for b in others[i + 1:] if not (a.name.startswith("powerboost") and b.name.startswith("powerboost")) and not (a.name.startswith("amp_") and b.name.startswith("amp_")) and not (a.name.startswith("usbc_") and b.name.startswith("usbc_")))
fits["amp parts and the Dupont keep-outs vs the speaker's plate, surround, basket and magnet (must be 0)"] = sum(overlaps(p, q) for p in amp_all for q in (spk_plate, spk_surround, spk_basket, spk_magnet))
fits["control: powerboost board 0.1 mm lower than the posts' tops (must be > 0: it rests on them)"] = overlaps(powerboost, back7, Vector((0, 0.1, 0)))
fits["control: the same lowered board touches the plain support (must be > 0: the support's top is at the posts' height)"] = overlaps(powerboost, pb_support_hover, Vector((0, 0.1, 0)))
fits["control: amp board 0.1 mm lower than the posts' tops (must be > 0: it rests on them)"] = overlaps(amp_pcb, back7, Vector((0, 0.1, 0)))
fits["control: USB-C board 0.1 mm lower than the posts' tops (must be > 0: it rests on them)"] = overlaps(usbc_pcb, back7, Vector((0, 0.1, 0)))
# what v5 had and the new case has not: its volume must be empty (a probe through it touches nothing)
bm = bmesh.new()
shell_box(bm, 128.3, 147.8, 53.1, 59.9, 0.1, 14.9)                                     # v5's amp posts, web and wings
old_amp_probe = make_object("old_amp_structure_probe", bm, c_checks)
bm = bmesh.new()
for x0, x1, z0, z1 in ((121.9, 127.7, 10.3, 17.1), (121.9, 127.7, 20.5, 27.3), (148.2, 154.0, 10.1, 16.9), (148.2, 154.0, 20.5, 27.3)):
    shell_box(bm, x0, x1, z0, z1, 0.1, 8.2)                                            # v5's four USB-C posts
old_usbc_probe = make_object("old_usbc_posts_probe", bm, c_checks)
fits["v5's amp posts, web and wings are gone (a probe through their volume touches the edited case; must be 0)"] = overlaps(old_amp_probe, back_edited_layout)
fits["v5's four USB-C posts are gone (a probe through their volume touches the edited case; must be 0)"] = overlaps(old_usbc_probe, back_edited_layout)
fits["control: the same probes touch the v5 case (must be > 0)"] = overlaps(old_amp_probe, back5) + overlaps(old_usbc_probe, back5)
fits["new features vs the edited v5 case (hovering 0.02): brackets, amp posts, USB-C posts, PowerBoost posts and support"] = overlaps(layout_hover, back_edited_layout)
for label, probes in (("powerboost", pb_probes), ("amp", amp_probes), ("usbc", usbc_probes)):
    fits["%s insert holes: a 2.8 mm probe in each hole touches the case (must be 0)" % label] = overlaps(probes["2.8 mm"], back7)
    fits["control: a 3.2 mm probe in each %s insert hole touches the case (must be > 0)" % label] = overlaps(probes["3.2 mm"], back7)
# the rear wall: rays along h through the old and the new USB-C opening
rear_tree = BVHTree.FromBMesh(world_bm(back7))


def first_h(x, z, h_from, direction):
    hit = rear_tree.ray_cast(Vector((SX0 + x, SY_FLOOR - h_from, z)), Vector((0, direction, 0)), 400.0)
    return None if hit[0] is None else round(SY_FLOOR - hit[0].y, 3)


def inside_polygon(poly, p):
    s = [(poly[(i + 1) % len(poly)][0] - poly[i][0]) * (p[1] - poly[i][1]) - (poly[(i + 1) % len(poly)][1] - poly[i][1]) * (p[0] - poly[i][0]) for i in range(len(poly))]
    return all(v > 0 for v in s) or all(v < 0 for v in s)


def edge_gap(poly, p):
    best = 1e9
    for i in range(len(poly)):
        a, b = poly[i], poly[(i + 1) % len(poly)]
        t = max(0.0, min(1.0, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2)))
        best = min(best, math.hypot(p[0] - (a[0] + t * (b[0] - a[0])), p[1] - (a[1] + t * (b[1] - a[1]))))
    return best


POSTS_HERE = [usbc_xz(xb, yb) for xb, yb in USBC_HOLES] + [pb_xz(xb, yb) for xb, yb in PB_HOLES] + [pb_xz(*PB_SUPPORT_UV)]
rays = collections.Counter()
for ix in range(0, 121):
    for iz in range(0, 41):
        x, z = 128.0 + ix * 0.25, 13.0 + iz * 0.25                      # x 128 to 158, z 13 to 23: the old opening (x 131.4 to 144.6) and the new one (x 142.4 to 155.6) and their surroundings
        near_inner, near_outer = edge_gap(USBC_RIMS["inner"], (x, z)), edge_gap(USBC_RIMS["outer"], (x, z))
        if min(near_inner, near_outer) < 0.2:
            continue                                                    # a ray this close to a rim edge could graze it
        if min(math.hypot(x - px, z - pz) for px, pz in POSTS_HERE) < 3.8:
            continue                                                    # a ray from inside the case that starts inside a post (the new USB-C posts and the PowerBoost's) would meet the post, not the wall
        kind = "through" if inside_polygon(USBC_RIMS["inner"], (x, z)) else ("ledge" if inside_polygon(USBC_RIMS["outer"], (x, z)) else "flat")
        outside = first_h(x, z, -10.0, -1)                              # from outside the rear wall into the case (toward +h is toward -Y)
        inside = first_h(x, z, 5.0, 1)                                  # from inside toward the rear wall
        want_out = {"through": None, "ledge": -1.5, "flat": -3.0}[kind]  # (None: the ray leaves through the case's open front without hitting anything)
        want_in = None if kind == "through" else 0.0                     # (the recess is on the outside only: from inside the wall's face is whole)
        rays[(kind, outside == want_out, inside == want_in)] += 1
fits["rear wall rays along h through x 128..158, z 13..23, from outside and from inside: (where, outside hit as expected, inside hit as expected) -> count"] = {str(k): v for k, v in sorted(rays.items())}
fits["rear wall rays that are NOT as expected (must be 0)"] = sum(v for (kind, a, b), v in rays.items() if not (a and b))
# the Pi's openings: the plug keep-outs must be free of the new back case and must collide with the closed v5 wall (so the openings are what makes room);
# moved by a little less than the margin they must still clear the opening, by a little more they must touch its edge (so the margin is what was designed)
for label, keepout in (("USB", pi_plug_usb), ("HDMI", pi_plug_hdmi)):
    fits["Pi %s plug keep-out vs back case (must be 0)" % label] = overlaps(keepout, back7)
    fits["control: Pi %s plug keep-out vs the v5 back case (must be > 0: its top wall is closed)" % label] = overlaps(keepout, back5)
    for axis, unit in (("x", Vector((1, 0, 0))), ("h", Vector((0, 1, 0)))):
        fits["Pi %s plug keep-out moved %.1f mm along %s still clears the opening (must be 0)" % (label, PI_OPEN_MARGIN - 0.1, axis)] = overlaps(keepout, back7, unit * (PI_OPEN_MARGIN - 0.1))
        fits["control: Pi %s plug keep-out moved %.1f mm along %s touches the opening's edge (must be > 0)" % (label, PI_OPEN_MARGIN + 0.1, axis)] = overlaps(keepout, back7, unit * (PI_OPEN_MARGIN + 0.1))
# the speaker: the plate rests on the boss tops (lifted 0.05 so touching faces do not count); every part of it must clear the case
for label, part in (("plate", spk_plate), ("surround", spk_surround), ("basket", spk_basket), ("magnet", spk_magnet)):
    fits["speaker %s vs back case (lifted 0.05)" % label] = overlaps(part, back7, UP)
fits["speaker bosses (hovering 0.02) vs the v5 case with its stubs removed"] = overlaps(spk_hover, back_edited)
fits["speaker insert holes: a 2.8 mm probe in each hole touches the case (must be 0)"] = overlaps(spk_hole_probes, back7)
lowered = [(h_at, overlaps(spk_plate, back7, Vector((0, -(h_at - SPK_TOP_H), 0)))) for h_at in (60.05, 61, 62, 63, 64, 65, 66, 67, 68, 70, 72, 74, 76, 80)]
fits["speaker plate lowered straight in from above: positions tried"] = len(lowered)
fits["speaker plate lowered straight in from above: positions that touch the case"] = [h_at for h_at, n in lowered if n]
for label, dz in (("toward the bottom wall", -0.15), ("toward the divider", 0.15)):
    fits["speaker plate moved 0.15 mm %s touches the case (must be 0)" % label] = overlaps(spk_plate, back7, UP + Vector((0, 0, dz)))
for label, dz in (("bottom wall", -0.25), ("relieved divider", 0.25)):
    fits["control: speaker plate moved 0.25 mm into the %s (must be > 0)" % label] = overlaps(spk_plate, back7, UP + Vector((0, 0, dz)))
fits["speaker stand-in vs the cover (assembled)"] = sum(overlaps(part, front7, ZERO, ASSEMBLE) for part in spk_parts)
# the e-paper HAT: seated on the plate (lifted 0.05 so touching faces do not count), then slid in from below, then controls that must collide
fits["e-paper HAT vs cover (seated, lifted 0.05)"] = overlaps(ep_hat, front7, IN)
slide = []
for dz in (-40.0, -25.0, -15.0, -8.0, -4.0, -2.0, -1.0, 0.0, 0.25):                   # from well below the cover's opening position up to the stop (the stop is 0.3 above the board)
    for dx in (-0.25, 0.0, 0.25):
        slide.append((dz, dx, overlaps(ep_hat, front7, IN + Vector((dx, 0, dz)))))
fits["e-paper HAT slid in from below: positions tried"] = len(slide)
fits["e-paper HAT slid in from below: positions that touch the cover"] = [(dz, dx) for dz, dx, n in slide if n]
for label, vec in (("0.1 mm into the left end wall", Vector((-(EP_CLR + 0.1), 0, 0))), ("0.05 mm up into the top stop", Vector((0, 0, 0.3 + 0.05))), ("0.2 mm into the plate", Vector((0, -0.25, 0)))):
    fits["control: e-paper HAT moved %s (must be > 0)" % label] = overlaps(ep_hat, front7, IN + vec)
fits["e-paper HAT plug keep-out vs cover"] = overlaps(ep_plug, front7)
fits["e-paper holder (hovering 0.02) vs e-paper HAT, lips and walls (must be 0 when the board is seated)"] = overlaps(display_hover, ep_hat, ZERO, IN)


# assembled on the back case: where do the old v5 parts already touch (the snap tabs), and does v7 add any new contact?
def contact_cells(a, b, shift):
    bm_a, bm_b = world_bm(a, shift), world_bm(b)
    found = BVHTree.FromBMesh(bm_a).overlap(BVHTree.FromBMesh(bm_b))
    bm_a.faces.ensure_lookup_table()
    cells = set()
    for i, _ in found:
        c = bm_a.faces[i].calc_center_median()                       # already shifted into the assembled position
        cells.add((round((c.x - SX0) / 10) * 10, round(c.z / 10) * 10, round((SY_FLOOR - c.y) / 10) * 10))
    bm_a.free()
    bm_b.free()
    return cells


def closest_approach(a, b, shift):
    """the smallest distance from any vertex of `a` (moved by `shift`) to the surface of `b`"""
    bm_a, bm_b = world_bm(a, shift), world_bm(b)
    tree = BVHTree.FromBMesh(bm_b)
    best = min((tree.find_nearest(v.co)[3] for v in bm_a.verts), default=None)
    bm_a.free()
    bm_b.free()
    return None if best is None else round(best, 2)


# closest approaches of the back case's parts (the helper is defined above)
def gap(a, b):
    """the smallest distance between two meshes, from the vertices of either to the surface of the other (mm)"""
    return min(closest_approach(a, b, ZERO), closest_approach(b, a, ZERO))


spk_parts = (spk_plate, spk_surround, spk_basket, spk_magnet)
lower_n, lower_bad = 0, []
for dh in (0.05, 0.5, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0, 14.0, 17.0, 20.0):       # the speaker lowered straight in from the front with the amp already installed behind it
    for dx, dzz in ((0.0, 0.0), (0.25, 0.0), (-0.25, 0.0), (0.0, 0.25), (0.0, -0.25)):         # centred and 0.25 mm each way across and up
        lower_n += 1
        n = sum(overlaps(p, q, Vector((dx, -dh, dzz))) for p in spk_parts for q in amp_all)
        if n:
            lower_bad.append((dh, dx, dzz, n))
fits["speaker lowered straight in with the amp installed: positions tried (14 heights x 5 lateral offsets)"] = lower_n
fits["speaker lowered straight in with the amp installed: positions that touch an amp part or a Dupont keep-out"] = lower_bad[:6]
fits["control: the speaker's magnet moved 0.7 mm up the case, toward the DIN plug, touches the Dupont keep-out (must be > 0)"] = overlaps(spk_magnet, amp_plugs, Vector((0.0, 0.0, 0.7)))
fits["amp: closest approach of the terminal block to the speaker's magnet (mm)"] = gap(amp_terminal, spk_magnet)
fits["amp: closest approach of the header's connector keep-out to the speaker's magnet (mm)"] = gap(amp_plugs, spk_magnet)
fits["amp: closest approach of the amp's parts to the speaker's basket (mm)"] = min(gap(p, spk_basket) for p in amp_all)
fits["amp: closest approach of the amp's parts to the speaker's plate and surround (mm)"] = min(gap(p, q) for p in amp_all for q in (spk_plate, spk_surround))
fits["amp: closest approach of the amp's parts to the walls and divider (mm; the case without the amp's own posts)"] = min(gap(p, back_edited_layout) for p in amp_all)
fits["amp: closest approach of the amp's posts to the speaker's bosses (mm)"] = gap(amp_posts_hover, spk_hover)
fits["battery: closest approach to the USB-C posts (mm)"] = gap(battery, usbc_posts_hover)
fits["powerboost: closest approach of its micro-USB jack to the USB-C posts (mm)"] = gap(pb_microusb, usbc_posts_hover)
fits["powerboost: closest approach of the board and all its parts to the USB-C posts (mm)"] = min(gap(p, usbc_posts_hover) for p in pb_all)
fits["powerboost: closest approach of its USB-A jack to the speaker chamber's wall (mm)"] = gap(pb_usba, back_edited_layout)
fits["battery: closest approach to the brackets (mm; the clear space is BRK_CLEAR)"] = gap(battery, bat_brackets_hover)
fits["battery: gap between the cell's right end and the right-hand wall (mm)"] = round(RIGHT_WALL_X - (BAT_X0 + BATTERY[1]), 2)
fits["battery: gap between the cell and the speaker chamber's wall (mm)"] = round(BAT_X0 - BAT_WALL_X, 2)
fits["battery: gap between the cell and the back wall (mm)"] = BAT_H0
fits["assembled: closest approach of the battery to the cover (mm; its lower rim is at h 66)"] = min(closest_approach(battery, front7, -ASSEMBLE), closest_approach(front7, battery, ASSEMBLE))
fits["assembled: closest approach of the amp's parts to the cover (mm)"] = min(min(closest_approach(p, front7, -ASSEMBLE), closest_approach(front7, p, ASSEMBLE)) for p in amp_all)
baseline_cells = contact_cells(front5, back5, ASSEMBLE)
new_cells = contact_cells(front7, back7, ASSEMBLE)
fits["assembled: contact areas of the old v5 cover on the v5 back case (10 mm cells, the snap tabs)"] = len(baseline_cells)
fits["assembled: contact areas of the v7 cover on the back case"] = len(new_cells)
def near_any(cell, cells, r=10):
    return any(abs(cell[0] - b[0]) <= r and abs(cell[1] - b[1]) <= r and abs(cell[2] - b[2]) <= r for b in cells)


# a cell next to a v5 contact is the same snap-tab line cut into different triangles; only a cell with no v5 contact beside it would be new
fits["assembled: contact areas that are NEW in v7 (none next to a v5 contact; expect an empty list)"] = sorted(c for c in new_cells - baseline_cells if not near_any(c, baseline_cells))
fits["assembled: contact areas of v5 that v7 no longer has (expect an empty list)"] = sorted(c for c in baseline_cells - new_cells if not near_any(c, new_cells))
fits["assembled: closest approach of the speaker surround's stand-in to the cover (mm; its 5 mm height is assumed; the nearest part of the cover is its bottom rim)"] = min(closest_approach(front7, spk_surround, ASSEMBLE), closest_approach(spk_surround, front7, -ASSEMBLE))
fits["assembled: closest approach of the middle of the surround's crest to the cover's plate (mm)"] = closest_approach(spk_crest_probe, front7, -ASSEMBLE)
fits["assembled: card vs back case"] = overlaps(card, back7, ASSEMBLE)
fits["assembled: closest approach of the reader brackets, posts and pads to the back case (mm)"] = closest_approach(cover_hover, back7, ASSEMBLE)
fits["assembled: closest approach of the screws to the back case (mm)"] = closest_approach(reader_screws, back7, ASSEMBLE)
fits["assembled: screws vs back case"] = overlaps(reader_screws, back7, ASSEMBLE)
fits["screws (washers and heads) to the nearest bracket (mm)"] = closest_approach(reader_screws, reader_brackets_hover, ZERO)
fits["reader brackets, posts and pads to the display holder (mm)"] = closest_approach(cover_hover, display_hover, ZERO)
fits["reader (board and parts) to the display holder (mm)"] = closest_approach(reader, display_hover, ZERO)
fits["reader (board and parts) to the card in its slot (mm)"] = closest_approach(reader, card, ZERO)

fits["assembled: closest approach of the reader board to the back case (mm)"] = closest_approach(reader, back7, ASSEMBLE)
fits["assembled: closest approach of the card to the back case (mm)"] = closest_approach(card, back7, ASSEMBLE)
fits["assembled: reader vs back case"] = overlaps(reader, back7, ASSEMBLE)
fits["assembled: reader features vs back case"] = overlaps(cover_hover, back7, ASSEMBLE)
fits["assembled: reader vs the back case's parts"] = sum(overlaps(reader, g, ASSEMBLE) for g in (battery,) + pb_all + amp_all + usbc_all)
fits["assembled: reader features vs the back case's parts"] = sum(overlaps(cover_hover, g, ASSEMBLE) for g in (battery,) + pb_all + amp_all + usbc_all)
fits["assembled: card vs the back case's parts"] = sum(overlaps(card, g, ASSEMBLE) for g in (battery,) + pb_all + amp_all + usbc_all)
fits["assembled: e-paper HAT vs back case"] = overlaps(ep_hat, back7, ASSEMBLE + IN)
fits["assembled: e-paper plug keep-out vs back case"] = overlaps(ep_plug, back7, ASSEMBLE)
fits["assembled: e-paper holder vs back case"] = overlaps(display_hover, back7, ASSEMBLE)
fits["assembled: e-paper HAT, plug and holder vs speaker, battery, powerboost, amp, USB-C board, reader and card"] = sum(overlaps(a, b, ASSEMBLE, shift_b) for a in (ep_hat, ep_plug, display_hover) for b, shift_b in ((spk_plate, ZERO), (spk_surround, ZERO), (battery, ZERO)) + tuple((g, ZERO) for g in pb_all) + ((reader, ASSEMBLE), (card, ASSEMBLE)))
fits["assembled: closest approach of the e-paper HAT to the back case (mm; the socket over the speaker divider)"] = closest_approach(ep_hat, back7, ASSEMBLE)
fits["assembled: closest approach of the e-paper plug keep-out to the back case (mm)"] = closest_approach(ep_plug, back7, ASSEMBLE)
fits["assembled: closest approach of the e-paper plug keep-out to the cover (mm)"] = closest_approach(ep_plug, front7, ZERO)


cover_tree, back_tree = BVHTree.FromBMesh(world_bm(front7, ZERO)), BVHTree.FromBMesh(world_bm(back7, ZERO))


def free_run(x, d, z0, limit=60.0):
    """how far a ray from the cover-frame point (x, d, z0) travels toward +z before it meets the cover or the back case (the back case is tried with the cover assembled)"""
    p = Vector((CX0 + x, CY_PLATE + d, z0))
    best = None
    for tree, origin in ((cover_tree, p), (back_tree, p + ASSEMBLE)):
        hit = tree.ray_cast(origin, Vector((0, 0, 1)), limit)
        if hit[0] is not None:
            best = hit[3] if best is None else min(best, hit[3])
    return best


x_conn0, x_conn1, _, _, conn_h = ep_part(EP_CONN, True)
runs = [free_run(x, d, EP_ZT) for x in (x_conn0, (x_conn0 + x_conn1) / 2, x_conn1) for d in (EP_PCB_D1 + 1.8, EP_PCB_D1 + 3.2, EP_PCB_D1 + conn_h - 1.0)]
fits["e-paper HAT: free straight run above the board's top edge, over the cable's depth range (mm; the plug and 3 mm of cable need %.1f)" % (EP_PLUG_BEYOND + EP_PLUG_STUB)] = round(min(r for r in runs if r is not None), 2)
# the window: every ray from the viewing area (inside the cover, looking out along -d) must get out, every ray over the panel's border must be stopped
def window_rays(inside_margin, outside=False):
    hits = []
    nx, nz = 12, 6
    hw, hh = (EP_VA[0] / 2 + inside_margin), (EP_VA[1] / 2 + inside_margin)
    tree = BVHTree.FromBMesh(world_bm(front7, ZERO))
    pts = [(EP_WIN_CX + hw * (2 * i / nx - 1), EP_ZC + hh * (2 * j / nz - 1)) for i in range(nx + 1) for j in range(nz + 1) if (outside is False or i in (0, nx) or j in (0, nz))]
    for x, z in pts:
        hit = tree.ray_cast(Vector((CX0 + x, CY_PLATE + 0.02, z)), Vector((0, -1, 0)), 10.0)
        hits.append(hit[0] is not None)
    return hits


va_blocked = sum(window_rays(0.0))
border_ring = window_rays(0.35, outside=True)             # a ring 0.35 mm outside the viewing area: inside the panel's 0.4 mm border, so it should be hidden
fits["e-paper window: rays over the whole viewing area that are blocked by the cover (must be 0)"] = va_blocked
fits["e-paper window: rays over the panel's border ring that get out (must be 0: the border is hidden)"] = sum(1 for blocked in border_ring if not blocked)

report["fits"] = fits
for key, value in fits.items():
    log("fit", key, "->", value)


# ---- mesh health and printability --------------------------------------------------------------------------------------------------
def slice_health(obj, y_levels):
    """cut a copy at each Y; count outline vertices that do not have exactly two neighbours (a gap in the outline)"""
    bad_levels, dangling = 0, 0
    for y in y_levels:
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        out = bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], dist=1e-6, plane_co=(0, y, 0), plane_no=(0, 1, 0))
        degree = collections.Counter()
        for g in out["geom_cut"]:
            if isinstance(g, bmesh.types.BMEdge):
                for v in g.verts:
                    degree[v] += 1
        ends = sum(1 for d in degree.values() if d != 2)
        dangling += ends
        bad_levels += 1 if ends else 0
        bm.free()
    return {"levels": len(y_levels), "levels with a gap": bad_levels, "dangling outline vertices": dangling}


levels = [CY_OUTER + t for t in (0.15, 0.3, 0.45, 0.7, 0.9, 1.2, 1.5, 1.7, 1.9, 2.2, 2.6, 2.9)] + [567.3 + 0.347 * k for k in range(33)]
report["slice_health"] = {"front v5": slice_health(front5, levels), "front v7": slice_health(front7, levels), "filler": slice_health(filler, [CY_OUTER + t for t in (0.3, 0.8, 1.3, 1.55)])}
levels_shell = [334.9 + 1.913 * k for k in range(39)]
report["slice_health"]["back v5"] = slice_health(back5, levels_shell)
report["slice_health"]["back v7 (appended shells)"] = slice_health(back7, levels_shell)
log("slice health", report["slice_health"])


def overhangs(obj):
    """faces that look at the print bed (the cover prints outside face down; the bed is at t = 0), grouped by height above it"""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    area = collections.Counter()
    for f in bm.faces:
        if f.normal.y < -0.7:
            t = f.calc_center_median().y - CY_OUTER
            if t > 0.05:
                area[round(t, 1)] += f.calc_area()
    bm.free()
    return {t: round(a, 1) for t, a in sorted(area.items()) if a >= 5.0}


report["overhang_area_by_height_above_bed (mm2)"] = {"front v5": overhangs(front5), "front v7": overhangs(front7)}
log("overhangs", report["overhang_area_by_height_above_bed (mm2)"])


def open_edge_places(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    places = [(round(((e.verts[0].co + e.verts[1].co) / 2).x - CX0, 1), round(((e.verts[0].co + e.verts[1].co) / 2).z, 1), round(((e.verts[0].co + e.verts[1].co) / 2).y - CY_OUTER, 2)) for e in bm.edges if len(e.link_faces) != 2]
    bm.free()
    return places


report["open edges (x, z, t)"] = {"front v5": open_edge_places(front5), "front v7": open_edge_places(front7)}
log("open edges", report["open edges (x, z, t)"])


def top_area(obj, t):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    total = sum(f.calc_area() for f in bm.faces if f.normal.y > 0.9 and abs(f.calc_center_median().y - CY_OUTER - t) < 0.01)
    bm.free()
    return round(total, 1)


back_wall_area = overhangs(front7).get(round(SLOT_T1, 1), 0.0)
filler_top = top_area(filler, SLOT_T1 - FILL_Z_GAP)
report["filler_support"] = {"slot back wall (mm2)": back_wall_area, "filler top (mm2, includes the handle above the cover)": filler_top,
                            "unsupported strip along each side (mm)": round(CAV_HALF - FILL_HALF, 2), "unsupported strip along the bottom (mm)": round(WIN_ZB + FILL_GAP - Z_B, 2)}
log("filler support", report["filler_support"])

# where do the old v5 parts already touch when assembled, and does v7 add any?
report["slot_geometry (mm)"] = {
    "card": [CARD_W, CARD_H, CARD_T], "slot pocket width": round(2 * CAV_HALF, 2), "slot pocket height (depth)": round(SLOT_T1 - SLOT_T0, 2),
    "opening between the lips: width": round(2 * WIN_HALF, 2), "lips: thickness": LIP_T, "lips: overlap on the card": LIP_OVER, "lips: overlap on the thinner side with the card pushed sideways": round(LIP_OVER - SIDE_CLEAR, 2),
    "plate left behind the card": round(FLOOR, 2), "slot bottom wall z": round(Z_B, 2), "card top z": round(Z_B + CARD_H, 2), "tab above the top edge": STICKOUT,
    "slot x range": [round(XC - CAV_HALF, 2), round(XC + CAV_HALF, 2)], "reader centre (x, z)": [XC, READER_Z],
    "reader to the back of the card (mm)": round(FLOOR + READER_POST_H + (SLOT_T1 - SLOT_T0 - CARD_T) / 2, 2),
}
report["reader mount (mm)"] = {
    "board": list(PN532), "board centre (x, z)": [XC, READER_Z], "board x": [round(XC - PN532[0] / 2, 2), round(XC + PN532[0] / 2, 2)], "board z": [round(READER_Z - PN532[1] / 2, 2), round(READER_Z + PN532[1] / 2, 2)],
    "posts (x, z)": [[round(c, 2) for c in p] for p in READER_POSTS], "post diameter": 2 * READER_POST_R, "post top (depth from the plate)": READER_POST_H, "insert hole: width, depth": [SPK_INSERT_D, SPK_INSERT_DEPTH],
    "insert hole floor above the plate's inner face": round(READER_POST_H - SPK_INSERT_DEPTH, 2), "pads (x, z)": [[round(c, 2) for c in p] for p in READER_PADS], "pad size": READER_PAD,
    "brackets: opening x": [round(ix0, 2), round(ix1, 2)], "brackets: opening z": [round(iz0, 2), round(iz1, 2)], "brackets: wall, leg, height": [2.0, 14.0, READER_BRACKET_H],
    "board's back face off the plate": READER_POST_H, "board's component face off the plate": round(READER_POST_H + PN532_T, 2),
    "screw: M2.5 x length": READER_SCREW[0], "screw engagement in a 4 mm insert (length - washer - board)": round(READER_SCREW[0] - READER_SCREW[1] - PN532_T, 2),
    "screw tip above the insert hole's floor": round(READER_POST_H + PN532_T + READER_SCREW[1] - READER_SCREW[0] - (READER_POST_H - SPK_INSERT_DEPTH), 2),
    "board's side edges inside the opening between the lips": round(WIN_HALF - PN532[0] / 2, 2), "board's lower edge above the lips' upper edge": round((READER_Z - PN532[1] / 2) - WIN_ZB, 2),
}
log("reader mount", report["reader mount (mm)"])
log("slot geometry", report["slot_geometry (mm)"])


# ---- export -------------------------------------------------------------------------------------------------------------------------------
def export(obj, filename):
    for other in bpy.data.objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    props = bpy.ops.wm.stl_export.get_rna_type().properties.keys()
    kwargs = dict(filepath=OUT + filename)
    for key, value in (("export_selected_objects", True), ("global_scale", 1.0), ("use_scene_unit", False), ("ascii_format", False), ("apply_modifiers", True)):
        if key in props:
            kwargs[key] = value
    bpy.ops.wm.stl_export(**kwargs)


export(back7, "playbox-case-back-v7.stl")
export(front7, "playbox-case-front-v7-no-filler.stl")
with_filler = duplicate(front7, "case_front_v7_with_filler_for_export", c_checks)
merged = bmesh.new()
merged.from_mesh(with_filler.data)
merged.from_mesh(filler.data)
merged.to_mesh(with_filler.data)
merged.free()
export(with_filler, "playbox-case-front-v7.stl")
report["front v7 with filler"] = mesh_stats(with_filler)
bpy.data.objects.remove(with_filler)
log("exported STL files to", OUT)


# ---- previews ----------------------------------------------------------------------------------------------------------------------------------
scene.render.engine = "BLENDER_WORKBENCH"
scene.render.resolution_x, scene.render.resolution_y = 1600, 1000
display = scene.display
display.shading.light = "STUDIO"
display.shading.color_type = "TEXTURE" if CARD_ART else "OBJECT"
display.shading.show_cavity = True
display.shading.cavity_type = "BOTH"
display.shading.show_shadows = True
if hasattr(display, "shadow_intensity"):
    display.shadow_intensity = 0.5
world = bpy.data.worlds.new("world")
world.color = (0.93, 0.94, 0.96)
scene.world = world


def look_matrix(location, direction, up_hint):
    f = Vector(direction).normalized()
    r = f.cross(Vector(up_hint)).normalized()
    u = r.cross(f)
    return Matrix(((r.x, u.x, -f.x, location.x), (r.y, u.y, -f.y, location.y), (r.z, u.z, -f.z, location.z), (0, 0, 0, 1)))


def render_view(name, location, direction, show, ortho_scale=None, lens=50, up=(0, 0, 1), resolution=(1600, 1000), clip_start=None):
    camera_data = bpy.data.cameras.new(name)
    camera = bpy.data.objects.new(name, camera_data)
    scene.collection.objects.link(camera)
    camera.matrix_world = look_matrix(Vector(location), direction, up)
    if ortho_scale:
        camera_data.type = "ORTHO"
        camera_data.ortho_scale = ortho_scale
    else:
        camera_data.lens = lens
    camera_data.clip_end = 5000
    if clip_start:
        camera_data.clip_start = clip_start                  # everything nearer than this is cut away: a flat section through the model
    scene.camera = camera
    scene.render.resolution_x, scene.render.resolution_y = resolution
    for obj in bpy.data.objects:
        if obj.type == "MESH":
            obj.hide_render = obj.name not in show
    scene.render.filepath = OUT + name + ".png"
    bpy.ops.render.render(write_still=True)
    log("rendered", name)


def thin_slice(source, name, box):
    """a thin slice of a copy of `source` (box = x0, x1, y0, y1, z0, z1 in world mm), so a cross-section can be photographed"""
    copy = duplicate(source, name, c_checks)
    bm = bmesh.new()
    add_box(bm, *box)
    cutter = make_object(name + "_box", bm, c_checks)
    boolean(copy, cutter, "INTERSECT")
    bpy.data.objects.remove(cutter)
    copy.color = source.color
    copy.data.materials.clear()
    copy.data.materials.append(source.data.materials[0])
    return copy


if RENDER:
    try:
        with_card, empty = ("case_front_v7", "card_cr80"), ("case_front_v7",)
        bay_target = Vector((SX0 + 115.0, SY_FLOOR - 10.0, 30.0))
        bay_cam = bay_target + Vector((60.0, -250.0, 120.0))                      # from the front, a little right and above: the battery lies on the bottom wall, the PowerBoost and the USB-C board on the back wall
        bay_parts = ("battery_2500mAh", "powerboost_1000c", "powerboost_usba", "powerboost_jst", "powerboost_microusb", "powerboost_inductor", "amp_pcb", "amp_terminal", "amp_header", "usbc_pcb", "usbc_receptacle")
        render_view("v7-shell-bays", bay_cam, bay_target - bay_cam, ("case_back_v7",) + bay_parts, lens=42)
        render_view("v7-shell-bays-empty", bay_cam, bay_target - bay_cam, ("case_back_v7",), lens=42)
        spk_target = Vector((SX0 + SPK_CX, SY_FLOOR - 58.0, SPK_CZ))
        spk_cam = spk_target + Vector((-70.0, -200.0, 140.0))
        render_view("v7-shell-speaker", spk_cam, spk_target - spk_cam, ("case_back_v7",) + tuple(o.name for o in spk_parts), lens=40)
        render_view("v7-shell-speaker-empty", spk_cam, spk_target - spk_cam, ("case_back_v7",), lens=40)
        cover_mid, oblique = Vector((CX0 + 88, CY_OUTER, 58)), Vector((50, -235, 105))
        render_view("v7-front-with-card", cover_mid + oblique, -oblique, with_card, lens=42)
        render_view("v7-front-empty", cover_mid + oblique, -oblique, empty, lens=42)
        render_view("v7-front-with-filler", cover_mid + oblique, -oblique, ("case_front_v7", "card_slot_filler"), lens=42)
        flat = Vector((CX0 + 85, CY_OUTER - 600, 62))
        render_view("v7-front-flat", flat, (0, 1, 0), with_card, ortho_scale=205)
        render_view("v7-front-flat-empty", flat, (0, 1, 0), empty, ortho_scale=205)
        flat_back = Vector((CX0 + 85, CY_PLATE + 600, 62))
        ep_names = tuple(o.name for o in ep_ghosts.values())
        render_view("v7-back-with-reader", flat_back, (0, -1, 0), ("case_front_v7", "pn532_reader_v7", "pn532_screws") + ep_names, ortho_scale=205)
        disp_mid, disp_look = Vector((CX0 + EP_XL + 34.0, CY_PLATE, EP_ZC)), Vector((-45, 150, 70))
        render_view("v7-display-back-oblique", disp_mid + disp_look, -disp_look, ("case_front_v7",) + ep_names, lens=48)
        render_view("v7-display-back-oblique-empty", disp_mid + disp_look, -disp_look, ("case_front_v7",), lens=48)
        render_view("v7-display-front", Vector((CX0 + EP_WIN_CX, CY_OUTER - 600, EP_ZC)), (0, 1, 0), ("case_front_v7", "epaper_glass", "epaper_pcb"), ortho_scale=95)
        render_view("v7-display-front-empty", Vector((CX0 + EP_WIN_CX, CY_OUTER - 600, EP_ZC)), (0, 1, 0), ("case_front_v7",), ortho_scale=95)
        back_mid, back_look = Vector((CX0 + XC, CY_PLATE, 62)), Vector((-70, 190, 120))
        render_view("v7-back-oblique", back_mid + back_look, -back_look, ("case_front_v7", "pn532_reader_v7", "pn532_screws") + ep_names, lens=45)
        render_view("v7-back-oblique-empty", back_mid + back_look, -back_look, empty, lens=45)
        # close-ups of the top of the slot (funnel, tab) and of its bottom right corner (lips, bottom wall)
        top_mid, top_look = Vector((CX0 + XC - 6, CY_OUTER, TOP_Z - 5)), Vector((-30, -85, 45))
        render_view("v7-slot-top-with-card", top_mid + top_look, -top_look, with_card, lens=60)
        render_view("v7-slot-top-empty", top_mid + top_look, -top_look, empty, lens=60)
        bottom_mid, bottom_look = Vector((CX0 + XC + 12, CY_OUTER, Z_B + 5)), Vector((28, -80, 45))
        render_view("v7-slot-bottom-with-card", bottom_mid + bottom_look, -bottom_look, with_card, lens=60)
        render_view("v7-slot-bottom-empty", bottom_mid + bottom_look, -bottom_look, empty, lens=60)
        # cross-sections: through the right-hand wall of the slot (the plane z = 60) and through its bottom wall (the plane x = XC)
        wall_x = CX0 + XC + CAV_HALF
        thin_slice(front7, "section_cover", (CX0 + 80, CX0 + 175, CY_OUTER - 5, CY_OUTER + 12, 59.9, 60.1))
        thin_slice(card, "section_card", (CX0 + 80, CX0 + 175, CY_OUTER - 5, CY_OUTER + 12, 59.9, 60.1))
        render_view("v7-section-side-wall", Vector((wall_x - 1.0, CY_OUTER + 2.4, 90)), (0, 0, -1), ("section_cover", "section_card"), ortho_scale=9.0, up=(-1, 0, 0))
        thin_slice(front7, "section_cover_b", (CX0 + XC - 0.1, CX0 + XC + 0.1, CY_OUTER - 5, CY_OUTER + 12, 5, 45))
        thin_slice(card, "section_card_b", (CX0 + XC - 0.1, CX0 + XC + 0.1, CY_OUTER - 5, CY_OUTER + 12, 5, 45))
        render_view("v7-section-bottom-wall", Vector((CX0 + XC + 30, CY_OUTER + 2.4, Z_B + 2.0)), (-1, 0, 0), ("section_cover_b", "section_card_b"), ortho_scale=9.0)
    except Exception as error:   # a failed preview must not lose the STL files
        log("preview render failed:", repr(error))

# tidy the scene that gets saved: no preview cameras; the untouched v5 parts, the print filler and the check objects hidden in the viewport
for obj in [o for o in bpy.data.objects if o.type == "CAMERA"]:
    bpy.data.objects.remove(obj)
for obj in bpy.data.objects:
    obj.hide_render = False
for name in ("v5 original (untouched)", "print helpers", "checks (hidden)"):
    bpy.context.view_layer.layer_collection.children[name].hide_viewport = True
bpy.ops.wm.save_as_mainfile(filepath=OUT + "playbox-case-v7.blend")
log("saved", OUT + "playbox-case-v7.blend")
print("REPORT_JSON " + json.dumps(report, default=str))
