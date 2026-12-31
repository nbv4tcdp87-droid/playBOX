"""Ray probes of the playBOX v1 BACK case: every feature of the current layout must be where it should be. PASS/FAIL per probe.

Run headless (Blender supplies the BVH tree):

    [BACK_STL=/path/to/back.stl] /Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python probe_back_layout.py

Default file: ../../stl/playbox-case-back-v1.stl (the repo's). Use BACK_STL to test another file, for example a rebuilt model's STL export:
the probes are the acceptance test for any rebuild, so it must reach the same answers within TOL.

Shell frame: x = X - 662.4629 (across, seen from the front), z = Z (up), h = 406.4236 - Y (height above the back wall's inner face;
the opening is at h 72, the rear wall's outer face at h -3). A ray is cast from the start point along -h (toward the back wall),
+h, +z or -z; the answer is the coordinate (h for rays along h, z for rays along z) of the FIRST surface it meets, or None.
Expected values were read from the verified layout of 1 December 2026 (back STL md5 781b80c8c27bb7b85bafc08aca4dfae2) and updated on
2 December 2026 for the SolidCraft model's changes: 7.5 mm amp posts, the divider slot that follows from them, and four bosses for
the cover's screws. Updated again later on 2 December: v5's tab and hook above the divider removed, and the USB-C board turned 90 degrees
and moved to (155, 25); then a D-hole for the power switch above the PowerBoost, with I and O engraved beside it, which became a rectangular cutout for a
rocker switch (with a pocket in the inner face and the marks moved beside its ends) the same day, then a cutout for a DaierTek KCD1-101
without marks; and the speaker's bosses moved to centre it behind the cover's grille. Last, the switch left the back wall (filled
again) for a 12 mm push button in the top wall. On 3 December: the divider slot doubled, the Pi's openings fitted to the plugs'
ends with rounded corners, and the back-left battery bracket removed. On 11 December: the right-hand battery brackets moved 1 mm right (room for the
battery's lead along its end), and the divider's front edge cut back (x 24.5..77.5, h 60.2 forward) under the e-paper HAT's 40-pin socket.
"""
import collections
import os
import struct

from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
BACK = os.environ.get("BACK_STL", os.path.join(HERE, "..", "..", "stl", "playbox-case-back-v1.stl"))
TOL = float(os.environ.get("TOL", "0.06"))
SX0, SY0 = 662.4629, 406.4236

d = open(BACK, "rb").read()
n = struct.unpack_from("<I", d, 80)[0]
verts, polys, off = [], [], 84
for i in range(n):
    v = struct.unpack_from("<12f", d, off)
    verts += [Vector(v[3:6]), Vector(v[6:9]), Vector(v[9:12])]
    polys.append((3 * i, 3 * i + 1, 3 * i + 2))
    off += 50
TREE = BVHTree.FromPolygons(verts, polys)
DIR = {"-h": Vector((0, 1, 0)), "+h": Vector((0, -1, 0)), "+z": Vector((0, 0, 1)), "-z": Vector((0, 0, -1))}


def first(x, z, h, dirn):
    r = TREE.ray_cast(Vector((x + SX0, SY0 - h, z)), DIR[dirn], 300)
    if r[0] is None:
        return None
    p = r[0]
    return (p[0] - SX0, p[2], SY0 - p[1])      # x, z, h of the hit


def answer(x, z, h, dirn):
    r = first(x, z, h, dirn)
    if r is None:
        return None
    return r[2] if dirn in ("-h", "+h") else r[1]


results = []


def check(name, x, z, h, dirn, expect, mode="eq"):
    """mode eq: answer == expect (None = no hit); lt: answer is None or < expect; ge: answer is None or >= expect."""
    a = answer(x, z, h, dirn)
    if mode == "eq":
        ok = (a is None) if expect is None else (a is not None and abs(a - expect) <= TOL)
    elif mode == "lt":
        ok = a is None or a < expect
    else:
        ok = a is None or a >= expect
    results.append(ok)
    print("%s  %-58s (%.2f, %.2f, %.1f) %s -> %s  [expect %s %s]" % ("PASS" if ok else "FAIL", name, x, z, h, dirn, None if a is None else round(a, 3), mode, expect))


print("AMP: two 7.5 mm posts Ø7 with insert holes 4.5 deep (hole floor h 3.0), v5's old amp posts gone")
for px in (35.65, 48.35):
    check("amp post centre (insert hole floor)", px, 36.99, 40, "-h", 3.0)
    check("amp post rim (top)", px + (3.3 if px < 42 else -3.3), 36.99, 40, "-h", 7.5)
    check("beside the amp post: bare wall", px, 41.59, 40, "-h", 0.0)
check("old amp post position (132, 56.5): bare wall", 132.0, 56.5, 40, "-h", 0.0)
check("old amp post position (145, 56.5): bare wall", 145.0, 56.5, 40, "-h", 0.0)

print("\nDIVIDER (wall z 55..58): a slot x 14.5..64.5, h 21.75..28.75 (doubled on 3 Dec from x 27..52, h 23.5..27); the old 3 mm hole at (42, h 10)")
print("and the old slot (h 27..33) are filled; rays along -z from z 70")
for h in (22.5, 25.25, 28.0):
    for x in (15.5, 25.0, 40.0, 55.0, 63.5):
        check("inside the slot: open", x, 70, h, "-z", 56.0, "lt")
for (x, h, nm) in ((13.5, 25.25, "just left of the slot"), (65.5, 25.25, "just right of the slot"), (40.0, 21.0, "just below the slot"),
                   (40.0, 29.5, "just above the slot"), (42.0, 10.0, "old 3 mm hole, filled"), (40.0, 18.0, "below the slot"),
                   (40.0, 32.5, "old slot (h 27..33), filled"), (8.0, 25.25, "far left")):
    check("wall face: " + nm, x, 70, h, "-z", 58.0)

print("\nPI PORT OPENINGS (top wall, z 97..100): each the plug's moulded end plus 0.5 mm, corners rounded 1.5 mm (3 Dec; they were plain rectangles");
print("with 1 mm margins): USB x 26.65..39.65, h 5.25..14.25; HDMI x 53.15..71.15, h 4.05..16.05; rays along -z from z 110")
for (tag, x0, x1, h0, h1) in (("USB", 26.65, 39.65, 5.25, 14.25), ("HDMI", 53.15, 71.15, 4.05, 16.05)):
    xc, hc = (x0 + x1) / 2, (h0 + h1) / 2
    for (x, h, nm) in ((xc, hc, "centre"), (x0 + 0.2, hc, "near the left edge"), (x1 - 0.2, hc, "near the right edge"),
                       (xc, h0 + 0.2, "near the back edge"), (xc, h1 - 0.2, "near the front edge"), (x0 + 0.75, h0 + 0.75, "inside the rounded corner")):
        check("%s opening: open, %s" % (tag, nm), x, 110, h, "-z", 96.9, "lt")
    for (x, h, nm) in ((x0 - 0.2, hc, "left of it"), (x1 + 0.2, hc, "right of it"), (xc, h0 - 0.2, "behind it"), (xc, h1 + 0.2, "in front of it"),
                       (x0 + 0.3, h0 + 0.3, "in the rounded-off corner")):
        check("%s opening: top face %s" % (tag, nm), x, 110, h, "-z", 100.0)

print("\nPOWER BUTTON (top wall, z 97..100): a 12.2 mm hole at (120.0, h 15.0) for a DMWD 12 mm latching push button; the back wall's")
print("earlier switch openings (the rocker's cutout and pocket at (110, 45)) are filled, so the wall there is a plain 3 mm again")
for (x, h, nm) in ((120.0, 15.0, "centre"), (125.9, 15.0, "near the right edge"), (114.1, 15.0, "near the left edge"), (120.0, 20.9, "near the front edge"), (120.0, 9.1, "near the back edge")):
    check("button hole from above: open, " + nm, x, 110, h, "-z", 96.9, "lt")
for (x, h, nm) in ((126.4, 15.0, "right of the hole"), (113.6, 15.0, "left of the hole"), (120.0, 21.4, "in front of the hole"), (120.0, 8.6, "behind the hole")):
    check("button hole: top face round it, " + nm, x, 110, h, "-z", 100.0)
    check("button hole: top wall's inner face round it, " + nm, x, 90, h, "+z", 97.0)
check("button hole from inside: open, centre", 120.0, 90, 15.0, "+z", None)
for (x, h, nm) in ((120.0, 6.5, "between POWER and the button's head"), (120.0, 23.5, "between the button's head and ON/OFF"), (120.0, -1.0, "behind POWER, at the back edge"), (120.0, 30.5, "in front of ON/OFF")):
    check("power label: plain top face " + nm, x, 110, h, "-z", 100.0)
for (x, z, nm) in ((110.0, 45.0, "old switch centre"), (100.5, 38.5, "old cutout, lower left"), (119.5, 51.5, "old cutout, upper right")):
    check("back wall filled where the switch was: outer face, " + nm, x, z, -10, "+h", -3.0)
for (x, z, nm) in ((110.0, 45.0, "old switch centre"), (99.0, 45.0, "old pocket, left"), (121.0, 45.0, "old pocket, right"), (110.0, 53.0, "old pocket, top")):
    check("back wall filled where the switch was: inner face, " + nm, x, z, 30, "-h", 0.0)
for (x, z, nm) in ((125.0, 45.0, "the NKK rocker's I mark"), (95.0, 45.0, "the NKK rocker's O ring"), (110.0, 54.0, "the toggle's I mark"), (110.0, 36.0, "the toggle's O mark")):
    check("old mark filled: " + nm, x, z, -10, "+h", -3.0)

print("\nSPEAKER MOUNT: four bosses on a 42 mm square centred (48.5, 30.0), behind the cover's grille (it was centred (42.0, 29.5)); bosses h 48..60,")
print("insert holes 4.5 deep (floor h 55.5); the divider's relief for the plate, x 21..76, h 58 up, into the divider to z 56.5 (it was x 14.5..69.5, to z 56)")
for (bx, bz) in ((27.5, 9.0), (69.5, 9.0), (27.5, 51.0), (69.5, 51.0)):
    check("speaker boss (%.1f, %.1f): insert hole floor" % (bx, bz), bx, bz, 70, "-h", 55.5)
    check("speaker boss (%.1f, %.1f): top beside the hole" % (bx, bz), bx + 2.5, bz, 70, "-h", 60.0)
for (bx, bz) in ((21.0, 8.5), (63.0, 8.5), (21.0, 50.5), (63.0, 50.5)):
    check("old speaker boss (%.1f, %.1f): gone, down to the floor" % (bx, bz), bx, bz, 70, "-h", 0.0)
for (x, h, nm, z) in ((40.0, 59.0, "in the relief", 56.5), (60.0, 59.5, "in the relief, behind the 11 Dec trim", 56.5), (18.0, 59.0, "old relief (x 14.5..21), filled", 55.0),
                      (77.0, 59.0, "past the relief's right end", 55.0), (40.0, 57.0, "below the relief (h 58)", 55.0)):
    check("divider's lower face from inside the chamber: " + nm, x, 40, h, "+z", z)
print("\nDIVIDER TRIM (11 Dec): the divider cut back from h 60.2 forward, x 24.5..77.5, so the e-paper HAT's 40-pin socket can sit 1.7 mm lower")
for (x, h, nm) in ((50.0, 62.0, "middle"), (26.0, 63.0, "near its left end"), (77.0, 61.0, "near its right end"), (50.0, 60.5, "just in front of its back edge")):
    check("trimmed, open past the divider's old top (z 58): " + nm, x, 50, h, "+z", 60.0, "ge")
for (x, h, nm, z) in ((50.0, 59.8, "just behind the trim, in the relief", 56.5), (23.5, 62.0, "left of the trim, in the relief", 56.5), (20.0, 62.0, "left of the trim and the relief", 55.0)):
    check("divider kept: " + nm, x, 50, h, "+z", z)

print("\nTAB ABOVE THE DIVIDER: v5's tab and hook (x 78..81, h 49..59, z 58..83) removed; the divider's top is at z 58")
for h in (50.0, 54.0, 57.5):
    check("over the old tab/hook: the divider top", 79.5, 95, h, "-z", 58.0)
check("in front of the microSD space, toward the opening: nothing", 79.5, 70, 40, "+h", None)

print("\nBATTERY on the base (cell x 81.2..141.2, h 9.0..59.0, z 3.0..10.3, in a bay to x 142.5 since 11 Dec): the volume must be empty; brackets 2 mm walls, 6 mm tall")
blocked = []
for xi in range(822, 1422, 10):
    for hi in range(91, 590, 10):
        x, h = xi / 10.0, hi / 10.0
        a = answer(x, 3.05, h, "+z")
        if a is not None and a < 10.3:
            blocked.append((x, h, a))
ok = not blocked
results.append(ok)
print("%s  cells of the cell's volume blocked by something: %d (expect 0)%s" % ("PASS" if ok else "FAIL", len(blocked), "" if ok else "  first few: %s" % blocked[:5]))
for (x, h, nm) in ((143.5, 12.0, "right-hand bracket, lower leg"), (136.0, 7.5, "right-hand bracket, lower foot"), (143.5, 55.0, "right-hand bracket, upper leg"),
                   (136.0, 60.5, "right-hand bracket, upper foot"), (86.0, 60.5, "left-hand bracket, upper")):
    check("bracket top at z 9.0: " + nm, x, 3.05, h, "+z", 9.0)
check("left-hand lower bracket removed (3 Dec, room for the battery's cable): nothing up to its old top", 86.0, 3.05, 7.5, "+z", 9.5, "ge")
check("lead gap in the right-hand brackets (h 34): open", 143.5, 3.05, 34.0, "+z", 10.3, "ge")
check("right-hand brackets moved 1 mm right (11 Dec): their old inner face (x 141.5..142.5) is open", 142.0, 3.05, 12.0, "+z", 10.3, "ge")
check("right-hand brackets moved 1 mm right: the old start of the lower foot (x 131.5..132.5) is open", 132.0, 3.05, 7.5, "+z", 9.5, "ge")
check("right-hand brackets moved 1 mm right: material out to x 144.5", 144.2, 3.05, 12.0, "+z", 9.0)

print("\nPOWERBOOST: posts Ø7, 7 mm tall, insert holes (floor h 2.5); plain support Ø3.5, 7 mm tall; the old posts gone")
for (px, pz) in ((126.46, 33.46), (126.46, 15.68)):
    check("PowerBoost post centre (hole floor)", px, pz, 40, "-h", 2.5)
    check("PowerBoost post rim", px - 3.3, pz, 40, "-h", 7.0)
    check("beside the post: bare wall", px - 4.6, pz, 40, "-h", 0.0)
check("PowerBoost support top", 101.2, 24.57, 40, "-h", 7.0)
check("beside the support: bare wall", 98.8, 24.57, 40, "-h", 0.0)
for (x, z) in ((118.32, 73.46), (100.54, 73.46)):
    check("old PowerBoost post/support position: bare wall", x, z, 40, "-h", 0.0)
check("old PowerBoost support position (109.43, 48.2): bare wall", 109.43, 48.2, 40, "-h", 0.0)

print("\nUSB-C BOARD (turned 90 degrees): four posts on a 10.16 x 25.4 pattern centred (155.0, 25.0), 8.3 mm tall (hole floor h 3.8); the old posts gone")
for px in (149.92, 160.08):
    for pz in (12.3, 37.7):
        inward = 3.3 if px < 155 else -3.3
        check("USB-C post centre (hole floor)", px, pz, 40, "-h", 3.8)
        check("USB-C post rim", px + inward, pz, 40, "-h", 8.3)
        check("beside the post: bare wall", px + inward * 4.6 / 3.3, pz, 40, "-h", 0.0)
for (x, z) in ((136.3, 13.795), (136.3, 23.955), (161.7, 23.955), (125.0, 24.0)):
    check("old USB-C post position: bare wall", x, z, 40, "-h", 0.0)

print("\nREAR WALL (outer face h -3.0, rays from h -10 along +h): v5's opening at x 138 and the flat board's at (149, 18.875) are filled flush;")
print("the new one at (155, 25) is open, its long side up: slot 3.36 x 9.14, recess 7.36 x 13.14, 1.5 deep")
check("v5 opening centre, filled flush", 138.0, 18.875, -10, "+h", -3.0)
check("v5 recess ring (left), filled flush", 132.5, 18.875, -10, "+h", -3.0)
check("flat board's opening centre (149, 18.875), filled flush", 149.0, 18.875, -10, "+h", -3.0)
check("flat board's recess ledge (143.5, 18.875), filled flush", 143.5, 18.875, -10, "+h", -3.0)
for z in (21.0, 25.0, 29.0):
    check("new opening: open", 155.0, z, -10, "+h", None)
check("new slot is 3.36 wide: 2.3 mm left of centre is the recess ledge", 152.7, 25.0, -10, "+h", -1.5)
check("new recess ledge, left", 152.5, 25.0, -10, "+h", -1.5)
check("new recess ledge, right", 157.5, 25.0, -10, "+h", -1.5)
check("new recess ledge, above", 155.0, 30.5, -10, "+h", -1.5)
check("new recess ledge, below", 155.0, 19.5, -10, "+h", -1.5)
check("outside the new recess, left", 150.5, 25.0, -10, "+h", -3.0)
check("outside the new recess, above", 155.0, 32.5, -10, "+h", -3.0)
odd = collections.Counter()
for xi in range(1200, 1696, 5):
    for zi in range(80, 361, 5):
        a = answer(xi / 10.0, zi / 10.0, -10, "+h")
        if a is None or abs(a + 3.0) < 0.03 or abs(a + 1.5) < 0.03:
            continue
        odd[round(a, 2)] += 1
ok = not odd
results.append(ok)
print("%s  rear-wall grid x 120..169.5, z 8..36: first hits other than -3.0 or -1.5 (or open): %s (expect none)" % ("PASS" if ok else "FAIL", dict(odd) or "none"))

print("\nSNAP GROOVES: kept, so a v5 cover still snaps in (the v1 cover has no beads and is held by four screws); apex h 69, 1.5 mm deep, x 22..148")
for x in (30.0, 85.0, 140.0):
    check("bottom wall: groove apex", x, 50, 69.0, "-z", 1.5)
    check("top wall: groove apex", x, 50, 69.0, "+z", 98.5)
    check("bottom wall below the groove: flat", x, 50, 66.0, "-z", 3.0)

print("\nCOVER SCREW BOSSES: one in each corner, axis 7.75 mm in from both outside edges; top h 63.3, straight to h 56.3, then 45 degrees to h 52.9;")
print("M2.5 insert hole 3.0 wide, floor h 56.8; outline reaches 3.5 mm past the axis (round there)")
for right, top in ((False, False), (True, False), (False, True), (True, True)):
    ax, az = (170 - 7.75 if right else 7.75), (100 - 7.75 if top else 7.75)
    tag = ("top " if top else "bottom ") + ("right" if right else "left")
    sx = -1 if right else 1
    check("%s boss: insert hole floor" % tag, ax, az, 70, "-h", 56.8)
    check("%s boss: top beside the hole" % tag, ax + sx * 2.5, az, 70, "-h", 63.3)
    zfrom, zdir, face = (70, "+z", 100 - 11.25) if top else (30, "-z", 11.25)
    check("%s boss: side face (straight part, h 60)" % tag, ax, zfrom, 60.0, zdir, face)
    check("%s boss: 45-degree part (h 54, 2.3 mm in)" % tag, ax, zfrom, 54.0, zdir, face + 2.3 if top else face - 2.3)
print("\nSUMMARY: %d of %d probes passed" % (sum(results), len(results)))
