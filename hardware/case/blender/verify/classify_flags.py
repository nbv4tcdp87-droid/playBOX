"""Sort compare_stl.py's OLD-only real changes by what a CLEAN model says on both sides of each flagged reference triangle.

The v5 and v7 case STLs contain faces INSIDE the solid: v5's encoder posts and their blocks are separate overlapping shells, and
the builder adds every v7 post, web, rib and bracket as a separate shell embedded 0.6 mm in its wall. compare_stl.py flags such
faces as "real changes" against a model that is one clean solid. This script says which flags are those internal faces.

Run headless (OLD_STL = the reference, NEW_STL = the clean model, NEW_SHIFT and FRAME as for compare_stl.py):

    OLD_STL=ref.stl NEW_STL=model.stl NEW_SHIFT=dx,dy,dz FRAME=back TOL=0.1 \
      /Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python classify_flags.py

For each reference triangle farther than TOL from the model, the points 0.05 mm on either side of its centroid are tested against
the model by their winding number (the model must be closed; unlike counting a ray's crossings, it cannot be fooled by a ray that
grazes an edge of a finely tessellated model):
  solid both sides -> the reference face is INTERNAL to the solid (not a surface anyone can touch)
  empty both sides -> the reference has a surface where the model has neither material nor a face: a feature the model lacks
  one of each      -> a real surface that the model has, but more than TOL away from this centroid (a shift, or a long
                      triangle that only partly lies inside: judge those by position)
Only the centroid is tested, so a long sliver that crosses a feature can land in either of the last two classes.
"""
import collections, os, struct, math
import numpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

OLD, NEW = os.environ["OLD_STL"], os.environ["NEW_STL"]
TOL = float(os.environ.get("TOL", "0.1"))
SH = tuple(float(c) for c in os.environ.get("NEW_SHIFT", "0,0,0").split(","))
FRAME = os.environ.get("FRAME", "back")
SX0, SY0, CX0, CYP = 662.4629, 406.4236, 1105.2494, 570.0522


def load(p, sh=(0, 0, 0)):
    d = open(p, "rb").read(); n = struct.unpack_from("<I", d, 80)[0]; out = []
    for i in range(n):
        v = struct.unpack_from("<12f", d, 84 + 50 * i)
        out.append(tuple((v[3 + 3 * k] + sh[0], v[4 + 3 * k] + sh[1], v[5 + 3 * k] + sh[2]) for k in range(3)))
    return out


def bvh(tris):
    verts, polys = [], []
    for t in tris:
        i = len(verts); verts.extend(Vector(v) for v in t); polys.append((i, i + 1, i + 2))
    return BVHTree.FromPolygons(verts, polys)


old, new = load(OLD), load(NEW, SH)
t_new = bvh(new)
key = lambda t: tuple(sorted(tuple(round(c, 3) for c in v) for v in t))
kn = set(key(t) for t in new)
T_NEW = numpy.array(new, dtype=numpy.float64)


def inside(p):
    """Generalized winding number of p (1 inside a closed mesh, 0 outside): the solid angles of all triangles over 4 pi."""
    A, B, C = T_NEW[:, 0] - p, T_NEW[:, 1] - p, T_NEW[:, 2] - p
    a, b, c = (numpy.linalg.norm(X, axis=1) for X in (A, B, C))
    det = numpy.einsum("ij,ij->i", A, numpy.cross(B, C))
    den = a * b * c + numpy.einsum("ij,ij->i", A, B) * c + numpy.einsum("ij,ij->i", B, C) * a + numpy.einsum("ij,ij->i", C, A) * b
    return numpy.sum(numpy.arctan2(det, den)) / (2 * math.pi) > 0.5


def sh(v):
    if FRAME == "back":
        return (v[0] - SX0, v[2], SY0 - v[1])
    return (v[0] - CX0, v[2], v[1] - CYP)


classes = collections.defaultdict(list)
for t in old:
    if key(t) in kn:
        continue
    a, b, c = [Vector(v) for v in t]
    nrm = (b - a).cross(c - a)
    if nrm.length < 1e-9:
        continue
    pts = [(a + b + c) / 3, (a * 2 + b + c) / 4, (a + b * 2 + c) / 4, (a + b + c * 2) / 4]
    worst = max(t_new.find_nearest(p)[3] or 0 for p in pts)
    if worst <= TOL:
        continue
    nrm.normalize()
    ctr = (a + b + c) / 3
    i1, i2 = inside(numpy.array(ctr + nrm * 0.05)), inside(numpy.array(ctr - nrm * 0.05))
    cls = "internal (solid both sides in the model)" if i1 and i2 else ("model lacks it (empty both sides in the model)" if not i1 and not i2 else "real surface elsewhere in the model")
    classes[cls].append(t)


def clusters(tris):
    par = {}
    def find(x):
        while par.setdefault(x, x) != x:
            par[x] = par[par[x]]; x = par[x]
        return x
    q = lambda v: tuple(round(c, 2) for c in v)
    for t in tris:
        vs = [q(v) for v in t]
        for v in vs[1:]:
            par[find(v)] = find(vs[0])
    g = collections.defaultdict(list)
    for t in tris:
        g[find(q(t[0]))].append(t)
    out = []
    for grp in g.values():
        P = [sh(v) for t in grp for v in t]
        area = sum(0.5 * (Vector(t[1]) - Vector(t[0])).cross(Vector(t[2]) - Vector(t[0])).length for t in grp)
        out.append((len(grp), area, [min(p[i] for p in P) for i in range(3)], [max(p[i] for p in P) for i in range(3)]))
    return sorted(out, key=lambda c: -c[1])


third = "h" if FRAME == "back" else "d"
for cls, tris in sorted(classes.items()):
    print("\n%s: %d triangles" % (cls, len(tris)))
    for n, a, lo, hi in clusters(tris):
        print("  %5d tris  area %8.1f  x %7.2f..%7.2f  z %7.2f..%7.2f  %s %7.2f..%7.2f" % (n, a, lo[0], hi[0], lo[1], hi[1], third, lo[2], hi[2]))
