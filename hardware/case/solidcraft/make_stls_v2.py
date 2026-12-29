"""Make the STLs of a v2-family case from its SolidCraft model: one set where each part sits in the assembled player (the
coordinates the Blender fit check uses) and one laid flat for printing.

From the repo's top folder:

    python3 hardware/case/solidcraft/make_stls_v2.py [--model v2b|v2a|v2] [--out-dir DIR] [--print-dir DIR] [--chord MM] [--param NAME=EXPR]...

--model picks the design: v2b (the default: playbox-case-v2b.json, since 29 December 2026 with the Witty Pi 4 L3V7 power board), v2a
(playbox-case-v2a.json, the same layout with the PowerBoost 1000C, which was called v2b until then) or v2 (playbox-case-v2.json, the
first layout). Each model is one design with three bodies, all in the assembled player's frame: X across
(0 at the left face, seen from the front), Y depth (0 at the front plate's outside face, 60 at the back face), Z up. Writes to DIR
(default hardware/case/stl), in that frame, for MODEL:
  playbox-case-back-MODEL.stl          the back shell
  playbox-case-front-MODEL.stl         the front plate
  playbox-case-card-plate-MODEL.stl    the card plate
and to the print folder (default hardware/case/print), each turned to the way it prints, standing on z = 0 and centred:
  playbox-MODEL-back-shell.stl         back wall down
  playbox-MODEL-front-plate.stl        outside face down
  playbox-MODEL-card-plate.stl         front face down (its peg up; v2's has two pins)

--chord is how far a facet may sit from a curved face, in mm (default 0.02). --param sets one of the model's parameters.
Each file is checked before it is written: every edge must be shared by exactly two triangles, and each part must be one piece.

Needs solidcraft-cli 0.76.0 on the PATH; takes about 15 s. (0.76.0 rebuilds the models saved by 0.68.0 to the same volumes.)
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
VERSION = "0.76.0"

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("--model", choices=("v2b", "v2a", "v2"), default="v2b")
ap.add_argument("--out-dir", default=os.path.join(HERE, "..", "stl"))
ap.add_argument("--print-dir", default=os.path.join(HERE, "..", "print"))
ap.add_argument("--chord", type=float, default=0.02)
ap.add_argument("--param", action="append", default=[], metavar="NAME=EXPR")
args = ap.parse_args()
MODEL = os.path.join(HERE, "playbox-case-%s.json" % args.model)
PARTS = (("Back", "back", "playbox-case-back-%s.stl" % args.model, "playbox-%s-back-shell.stl" % args.model, "back shell"),
         ("Front", "front", "playbox-case-front-%s.stl" % args.model, "playbox-%s-front-plate.stl" % args.model, "front plate"),
         ("CardPlate", "front", "playbox-case-card-plate-%s.stl" % args.model, "playbox-%s-card-plate.stl" % args.model, "card plate"))

found = subprocess.run(["solidcraft-cli", "--version"], capture_output=True, text=True).stdout.split()
if found[-1:] != [VERSION]:
    sys.exit("make_stls_v2.py: needs solidcraft-cli %s (found %s); a script from one release is not promised to replay on another" % (VERSION, " ".join(found) or "none"))
script = json.load(open(MODEL))
names = {c["params"]["name"] for c in script["commands"] if c["command"] == "parameters.add"}
params = []
for p in args.param:
    if "=" not in p or p.split("=", 1)[0].strip() not in names:
        sys.exit("make_stls_v2.py: %r is not NAME=EXPR for a parameter of the model" % p)
    params += ["--param", p]


def read(path):
    data = open(path, "rb").read()
    n = struct.unpack_from("<I", data, 80)[0]
    assert len(data) == 84 + 50 * n, path + " is not a binary STL"
    return data, n


def check(path, pieces=1):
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
        sys.exit("make_stls_v2.py: %s has %d edges not shared by exactly two triangles and %d pieces (expected 0 and %d)" % (path, bad, shells, pieces))
    return n, vol


def label(src, dst, header):
    data = bytearray(open(src, "rb").read())
    data[0:80] = header.encode("ascii")[:80].ljust(80, b" ")
    open(dst, "wb").write(data)


def lay_flat(src, dst, part, header):
    """Turn an export to its print orientation (a rotation only, never a mirror), stand it on z = 0 and centre it."""
    data, n = read(src)
    data = bytearray(data)
    tri = []
    for i in range(n):
        v = list(struct.unpack_from("<12f", data, 84 + 50 * i))
        # the back shell's back wall is at +y: turn -90 degrees about x, so -y becomes up;
        # the front plate and the card plate face -y: turn +90 degrees about x, so +y becomes up
        tri.append([(x, z, -y) if part == "back" else (x, -z, y) for x, y, z in (v[3:6], v[6:9], v[9:12])])
    xs = [p[0] for t in tri for p in t]
    ys = [p[1] for t in tri for p in t]
    zs = [p[2] for t in tri for p in t]
    cx, cy, z0 = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, min(zs)
    for i, t in enumerate(tri):
        a, b, c = [(p[0] - cx, p[1] - cy, p[2] - z0) for p in t]
        nx, ny, nz = ((b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1]), (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2]),
                      (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
        ln = (nx * nx + ny * ny + nz * nz) ** 0.5 or 1.0
        struct.pack_into("<12f", data, 84 + 50 * i, nx / ln, ny / ln, nz / ln, *a, *b, *c)
    data[0:80] = header.encode("ascii")[:80].ljust(80, b" ")
    open(dst, "wb").write(data)
    return max(xs) - min(xs), max(ys) - min(ys), max(zs) - z0


os.makedirs(args.out_dir, exist_ok=True)
os.makedirs(args.print_dir, exist_ok=True)
with tempfile.TemporaryDirectory() as tmp:
    raw = {body: os.path.join(tmp, body + ".stl") for body, *_ in PARTS}
    job = dict(script)
    job["commands"] = script["commands"] + [{"command": "file.export_stl", "params": {"path": raw[body], "bodies": [body], "chord": args.chord}} for body, *_ in PARTS]
    done = subprocess.run(["solidcraft-cli", "run", "-", "--quiet"] + params, input=json.dumps(job), capture_output=True, text=True)
    if done.returncode:
        sys.exit("make_stls_v2.py: solidcraft-cli run failed:\n%s%s" % (done.stdout[-2000:], done.stderr[-2000:]))
    for body, part, name, print_name, what in PARTS:
        n, vol = check(raw[body])
        dst = os.path.join(args.out_dir, name)
        label(raw[body], dst, "playBOX case %s %s, SolidCraft %s, chord %g mm" % (args.model, what, VERSION, args.chord))
        print("%-34s %7d triangles  %10.3f mm3  md5 %s" % (name, n, vol, hashlib.md5(open(dst, "rb").read()).hexdigest()))
        pdst = os.path.join(args.print_dir, print_name)
        size = lay_flat(raw[body], pdst, part, "playBOX case %s %s, laid flat for printing, SolidCraft %s" % (args.model, what, VERSION))
        pn, pvol = check(pdst)
        print("%-34s %7d triangles  %10.3f mm3  %.1f x %.1f x %.1f mm  md5 %s" % (print_name, pn, pvol, *size, hashlib.md5(open(pdst, "rb").read()).hexdigest()))
