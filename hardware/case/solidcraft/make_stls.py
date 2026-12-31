"""Make the v1 STLs from the SolidCraft models: one set in the repo's coordinates (the ones the Blender checks use) and one
laid flat for printing.

From the repo's top folder:

    python3 hardware/case/solidcraft/make_stls.py [--out-dir DIR] [--print-dir DIR] [--chord MM] [--param NAME=EXPR]...

Writes three files to DIR (default hardware/case/stl), each part where it sits in the assembled player:
  playbox-case-front-v1.stl            the front cover
  playbox-case-card-plate-v1.stl       the card plate, which holds the NFC card against the cover's front (its own print)
  playbox-case-back-v1.stl             the back case
and three to the print folder (default hardware/case/print), each turned to the way it prints and standing on z = 0,
centred on the origin, for a slicer:
  playbox-v1-back-case.stl             back wall down
  playbox-v1-front-cover.stl           outside face down
  playbox-v1-card-plate.stl            front face down (its two pins up)

--chord is how far a facet may sit from a curved face, in mm (default 0.02: a 3 mm hole gets 20 sides, as in v5's mesh).
--param sets a parameter of whichever model has it (card_w is the cover's, bat_len the back case's); a name neither model
has stops the run. Each file is checked before it is written: every edge must be shared by exactly two triangles, and the
parts must be one piece each.

Needs solidcraft-cli 0.53.0 on the PATH; takes about 30 s.
"""
import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FRONT, BACK = os.path.join(HERE, "playbox-case-front-v1.json"), os.path.join(HERE, "playbox-case-back-v1.json")
SHIFT = {"front": (1105.2494, 570.0522, 0.0), "back": (662.4629, 406.4236, 0.0)}   # each model's frame -> the repo's coordinates
VERSION = "0.53.0"

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("--out-dir", default=os.path.join(HERE, "..", "stl"))
ap.add_argument("--print-dir", default=os.path.join(HERE, "..", "print"))
ap.add_argument("--chord", type=float, default=0.02)
ap.add_argument("--param", action="append", default=[], metavar="NAME=EXPR")
args = ap.parse_args()

found = subprocess.run(["solidcraft-cli", "--version"], capture_output=True, text=True).stdout.split()
if found[-1:] != [VERSION]:
    sys.exit("make_stls.py: needs solidcraft-cli %s (found %s); a script from one release is not promised to replay on another" % (VERSION, " ".join(found) or "none"))

scripts = {"front": json.load(open(FRONT)), "back": json.load(open(BACK))}
names = {part: {c["params"]["name"] for c in s["commands"] if c["command"] == "parameters.add"} for part, s in scripts.items()}
params = {"front": [], "back": []}
for p in args.param:
    name = p.split("=", 1)[0].strip()
    parts = [part for part in ("front", "back") if name in names[part]]
    if "=" not in p or not parts:
        sys.exit("make_stls.py: %r is not NAME=EXPR for a parameter of either model" % p)
    for part in parts:
        params[part] += ["--param", p]


def read(path):
    data = open(path, "rb").read()
    n = struct.unpack_from("<I", data, 80)[0]
    assert len(data) == 84 + 50 * n, path + " is not a binary STL"
    return data, n


def check(path, pieces):
    """Every edge in exactly two triangles, and the expected number of pieces; returns (triangles, volume in mm3)."""
    data, n = read(path)
    edges, parent, vol = {}, {}, 0.0

    def find(v):
        while parent.setdefault(v, v) != v:
            parent[v] = parent[parent[v]]
            v = parent[v]
        return v

    for i in range(n):
        f = struct.unpack_from("<12f", data, 84 + 50 * i)
        a, b, c = f[3:6], f[6:9], f[9:12]
        vol += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
        for u, v in ((a, b), (b, c), (c, a)):
            e = (u, v) if u < v else (v, u)
            edges[e] = edges.get(e, 0) + 1
        parent[find(b)] = find(a)
        parent[find(c)] = find(a)
    bad = sum(1 for k in edges.values() if k != 2)
    shells = len({find(v) for v in parent})
    if bad or shells != pieces:
        sys.exit("make_stls.py: %s has %d edges not shared by exactly two triangles and %d pieces (expected 0 and %d)" % (path, bad, shells, pieces))
    return n, vol


def place(src, dst, part, header):
    """Move a SolidCraft export into the repo's coordinates and label it."""
    data, n = read(src)
    data = bytearray(data)
    dx, dy, dz = SHIFT[part]
    for i in range(n):
        off = 84 + 50 * i
        v = list(struct.unpack_from("<12f", data, off))
        for k in (3, 6, 9):
            v[k] += dx
            v[k + 1] += dy
            v[k + 2] += dz
        struct.pack_into("<12f", data, off, *v)
    data[0:80] = header.encode("ascii")[:80].ljust(80, b" ")
    open(dst, "wb").write(data)


def run(cmd, stdin=None):
    done = subprocess.run(cmd, input=stdin, capture_output=True, text=True)
    if done.returncode:
        sys.exit("make_stls.py: %s failed:\n%s%s" % (" ".join(cmd[:3]), done.stdout[-2000:], done.stderr[-2000:]))


def lay_flat(src, dst, part, header):
    """Turn a SolidCraft export to its print orientation (a rotation only, never a mirror), stand it on z = 0 and centre it."""
    data, n = read(src)
    data = bytearray(data)
    tri = []
    for i in range(n):
        v = list(struct.unpack_from("<12f", data, 84 + 50 * i))
        pts = []
        for k in (3, 6, 9):
            x, y, z = v[k:k + 3]
            # the back case's back wall is at +y (its outer face y = 3): turn -90 degrees about x, so -y becomes up;
            # the cover and the plate face -y (their outside faces at the smallest y): turn +90 degrees about x, so +y becomes up
            pts.append((x, z, -y) if part == "back" else (x, -z, y))
        tri.append(pts)
    xs = [p[0] for t in tri for p in t]; ys = [p[1] for t in tri for p in t]; zs = [p[2] for t in tri for p in t]
    cx, cy, z0 = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, min(zs)
    for i, t in enumerate(tri):
        off = 84 + 50 * i
        a, b, c = [(p[0] - cx, p[1] - cy, p[2] - z0) for p in t]
        nx, ny, nz = ((b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1]), (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2]),
                      (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
        ln = (nx * nx + ny * ny + nz * nz) ** 0.5 or 1.0
        struct.pack_into("<12f", data, off, nx / ln, ny / ln, nz / ln, *a, *b, *c)
    data[0:80] = header.encode("ascii")[:80].ljust(80, b" ")
    open(dst, "wb").write(data)
    return max(xs) - min(xs), max(ys) - min(ys), max(zs) - z0


os.makedirs(args.out_dir, exist_ok=True)
os.makedirs(args.print_dir, exist_ok=True)
with tempfile.TemporaryDirectory() as tmp:
    raw = {k: os.path.join(tmp, k + ".stl") for k in ("front", "plate", "back")}
    front = dict(scripts["front"])
    front["commands"] = front["commands"] + [
        {"command": "file.export_stl", "params": {"path": raw["front"], "bodies": ["Cover"], "chord": args.chord}},
        {"command": "file.export_stl", "params": {"path": raw["plate"], "bodies": ["CardPlate"], "chord": args.chord}},
    ]
    run(["solidcraft-cli", "run", "-", "--quiet"] + params["front"], stdin=json.dumps(front))
    run(["solidcraft-cli", "run", BACK, "--out", raw["back"], "--chord", repr(args.chord), "--quiet"] + params["back"])

    jobs = (("front", "front", "playbox-case-front-v1.stl", "playbox-v1-front-cover.stl", "front cover"),
            ("plate", "front", "playbox-case-card-plate-v1.stl", "playbox-v1-card-plate.stl", "card plate"),
            ("back", "back", "playbox-case-back-v1.stl", "playbox-v1-back-case.stl", "back case"))
    for key, frame, name, print_name, what in jobs:
        n, vol = check(raw[key], 1)
        dst = os.path.join(args.out_dir, name)
        place(raw[key], dst, frame, "playBOX case v1 %s, SolidCraft %s, chord %g mm" % (what, VERSION, args.chord))
        print("%-38s %7d triangles  %10.3f mm3  md5 %s" % (name, n, vol, hashlib.md5(open(dst, "rb").read()).hexdigest()))
        pdst = os.path.join(args.print_dir, print_name)
        size = lay_flat(raw[key], pdst, frame, "playBOX case v1 %s, laid flat for printing, SolidCraft %s" % (what, VERSION))
        pn, pvol = check(pdst, 1)
        print("%-38s %7d triangles  %10.3f mm3  %.1f x %.1f x %.1f mm  md5 %s" % (print_name, pn, pvol, *size, hashlib.md5(open(pdst, "rb").read()).hexdigest()))
if args.param:
    print("parameters set:", " ".join(args.param))
