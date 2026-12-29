"""Exact check of compare_stl.py's NEW-only flags that lie on flat faces: do both meshes cover the same points there?

compare_stl.py measures distances with a single-precision BVH, which is noisy on the long sliver triangles that the case STLs use
for large flat faces, so a model triangle lying exactly on such a face can be flagged. For each flagged cluster that is flat
(constant h or z in the back frame, constant d or z in the front frame), this lays a 41 x 41 grid over the cluster's box and
tests every point against both meshes' triangles in that plane with an exact 2-D point-in-triangle test. A point covered by
one mesh only (and still so 0.04 mm to every side, which allows for polygon-versus-circle edges) is a real difference.

Plain python3, no Blender:

    python3 plane_coverage.py FRAME REF.stl MODEL.stl COMPARE_OUTPUT.txt [dx,dy,dz]

FRAME is back or front; COMPARE_OUTPUT.txt is compare_stl.py's printed output; dx,dy,dz is the NEW_SHIFT used there.
"""
import re
import struct
import sys

FRAME, REF, MODEL, OUT = sys.argv[1:5]
SHIFT = tuple(float(c) for c in sys.argv[5].split(",")) if len(sys.argv) > 5 else (0.0, 0.0, 0.0)
SX0, SY0, CX0, CYP = 662.4629, 406.4236, 1105.2494, 570.0522


def frame(X, Y, Z):
    return (X - SX0, Z, SY0 - Y) if FRAME == "back" else (X - CX0, Z, Y - CYP)     # (x, z, h) or (x, z, d)


def load(p, sh):
    d = open(p, "rb").read()
    n = struct.unpack_from("<I", d, 80)[0]
    out = []
    for i in range(n):
        v = struct.unpack_from("<12f", d, 84 + 50 * i)
        out.append([frame(v[3 + 3 * k] + sh[0], v[4 + 3 * k] + sh[1], v[5 + 3 * k] + sh[2]) for k in range(3)])
    return out


def inside(pu, pv, t, U, V):
    a, b, c = [(q[U], q[V]) for q in t]
    d1 = (pu - b[0]) * (a[1] - b[1]) - (a[0] - b[0]) * (pv - b[1])
    d2 = (pu - c[0]) * (b[1] - c[1]) - (b[0] - c[0]) * (pv - c[1])
    d3 = (pu - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (pv - a[1])
    return not ((d1 < -1e-9 or d2 < -1e-9 or d3 < -1e-9) and (d1 > 1e-9 or d2 > 1e-9 or d3 > 1e-9))


ref, model = load(REF, (0.0, 0.0, 0.0)), load(MODEL, SHIFT)
third = "h" if FRAME == "back" else "d"
pattern = r"x\s+([\d.-]+)\.\.\s*([\d.-]+)\s+z\s+([\d.-]+)\.\.\s*([\d.-]+)\s+%s\s+([\d.-]+)\.\.\s*([\d.-]+)" % third
clusters = [tuple(map(float, m)) for m in re.findall(pattern, open(OUT).read().split("NEW-ONLY")[1])]
points = bad = skipped = 0
for x0, x1, z0, z1, t0, t1 in clusters:
    if abs(t1 - t0) < 1e-6:
        A, level, U, V, lo, hi = 2, t0, 0, 1, (x0, z0), (x1, z1)
    elif abs(z1 - z0) < 1e-6:
        A, level, U, V, lo, hi = 1, z0, 0, 2, (x0, t0), (x1, t1)
    else:
        skipped += 1
        continue
    near = lambda tris: [t for t in tris if all(abs(q[A] - level) < 2e-3 for q in t)
                         and max(q[U] for q in t) >= lo[0] - 0.1 and min(q[U] for q in t) <= hi[0] + 0.1
                         and max(q[V] for q in t) >= lo[1] - 0.1 and min(q[V] for q in t) <= hi[1] + 0.1]
    R, M = near(ref), near(model)
    for i in range(41):
        for j in range(41):
            u, v = lo[0] + (hi[0] - lo[0]) * i / 40, lo[1] + (hi[1] - lo[1]) * j / 40
            points += 1
            if any(inside(u, v, t, U, V) for t in R) != any(inside(u, v, t, U, V) for t in M):
                if not any(any(inside(u + du, v + dv, t, U, V) for t in R) == any(inside(u + du, v + dv, t, U, V) for t in M)
                           for du, dv in ((0.04, 0), (-0.04, 0), (0, 0.04), (0, -0.04))):
                    bad += 1
print("flat clusters checked %d (skipped %d not flat) | grid points %d | covered by one mesh only: %d" % (len(clusters) - skipped, skipped, points, bad))
