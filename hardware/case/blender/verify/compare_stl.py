"""Compare two binary STL files of the playBOX case and list WHERE they really differ.

Run headless (it needs Blender's mathutils for the BVH tree):

    OLD_STL=/path/old.stl NEW_STL=/path/new.stl [FRAME=back|front] [TOL=0.02] \
      /Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python compare_stl.py

What it prints
  * for each file: triangles, open edges, edges shared by more than two faces, winding-inconsistent edges, zero-area triangles,
    signed volume. (The v5 shells have 38 edges with more than two faces at the knob openings: that is normal and not a bug.)
  * how many triangles are identical between the files, and how many exist in only one of them;
  * the REAL changes: a triangle that exists in only one file counts as a real change only if one of its sample points
    is further than TOL mm from the other file's surface (so re-split flat faces are ignored, and so is a different
    triangulation of the same geometry); real changes are clustered by shared vertices and printed as bounding boxes.

FRAME=back (default): x = X - 662.4629, z = Z, h = 406.4236 - Y (h = height above the back wall's inner face, the opening is at h 72).
FRAME=front:          x = X - 1105.2494, z = Z, d = Y - 570.0522 (d = depth from the cover plate's inner face, the outside is d -3).

Known noise: the BVH distance of a very long thin sliver triangle is float32-noisy (0.04 to 0.15 mm off the SAME triangle), so
a few slivers on large flat faces may show up as 'real changes' with a tiny area; judge by area and position.
Two independently modelled meshes (for example from a CAD export) have different triangles everywhere; raise TOL to the
chordal error of the export (a 64-segment circle of radius 3.5 mm is 0.004 mm off) and read the clusters, not the counts.

Optional, for a model that covers only part of the case (both unset by default, which leaves the output as before):
  NEW_SHIFT=dx,dy,dz   added to every vertex of NEW_STL first, in world mm: a file modelled in the frame's own axes needs the
                       frame's offset, for example NEW_SHIFT=1105.2494,570.0522,0 for a front-cover model drawn with
                       X = x, Y = d, Z = z (as hardware/case/solidcraft/ does).
  CROP=x0,x1,z0,z1     compare only inside this box of the frame's x and z (both frames share x and z): both meshes are cut
                       there (bmesh bisect, not capped), and NEW's triangles lying on a crop plane (the pilot's own cut faces)
                       are dropped. The mesh health lines are still for the whole files; the rest is for the box only.
"""
import collections
import os
import struct

from mathutils import Vector
from mathutils.bvhtree import BVHTree

OLD = os.environ["OLD_STL"]
NEW = os.environ["NEW_STL"]
FRAME = os.environ.get("FRAME", "back")
TOL = float(os.environ.get("TOL", "0.02"))
SX0, SY0 = 662.4629, 406.4236
CX0, CY_PLATE = 1105.2494, 570.0522
THIRD = "h" if FRAME == "back" else "d"
NEW_SHIFT = tuple(float(c) for c in os.environ["NEW_SHIFT"].split(",")) if os.environ.get("NEW_SHIFT") else None
CROP = tuple(float(c) for c in os.environ["CROP"].split(",")) if os.environ.get("CROP") else None


def load(p):
    d = open(p, "rb").read()
    n = struct.unpack_from("<I", d, 80)[0]
    tris, off = [], 84
    for _ in range(n):
        v = struct.unpack_from("<12f", d, off)
        tris.append(((v[3], v[4], v[5]), (v[6], v[7], v[8]), (v[9], v[10], v[11])))
        off += 50
    return tris


def sh(v):
    if FRAME == "back":
        return (v[0] - SX0, v[2], SY0 - v[1])
    return (v[0] - CX0, v[2], v[1] - CY_PLATE)


def key(t):
    return tuple(sorted(tuple(round(c, 3) for c in v) for v in t))


def area(t):
    a, b, c = [Vector(v) for v in t]
    return 0.5 * (b - a).cross(c - a).length


def bvh(tris):
    verts, polys = [], []
    for t in tris:
        i = len(verts)
        verts.extend(Vector(v) for v in t)
        polys.append((i, i + 1, i + 2))
    return BVHTree.FromPolygons(verts, polys)


def health(tris, name):
    q = lambda v: tuple(round(c, 3) for c in v)
    ed = collections.defaultdict(list)
    for t in tris:
        vs = [q(v) for v in t]
        for i in range(3):
            a, b = vs[i], vs[(i + 1) % 3]
            ed[(min(a, b), max(a, b))].append(1 if a < b else -1)
    open_e = sum(1 for v in ed.values() if len(v) == 1)
    multi = sum(1 for v in ed.values() if len(v) > 2)
    bad = sum(1 for v in ed.values() if len(v) == 2 and v[0] == v[1])
    # in double precision about the frame's origin: mathutils is single precision, and at world coordinates near 1,100 mm
    # that put the cover's volume about 100 mm3 off
    ox, oy = (SX0, SY0) if FRAME == "back" else (CX0, CY_PLATE)
    vol = 0.0
    for t in tris:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = [(v[0] - ox, v[1] - oy, v[2]) for v in t]
        vol += (ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)) / 6.0
    zero = sum(1 for t in tris if area(t) < 1e-9)
    print("%s: triangles %d, open edges %d, edges with >2 faces %d, winding-inconsistent edges %d, zero-area %d, signed volume %.1f mm3"
          % (name, len(tris), open_e, multi, bad, zero, vol))


def changed(tris, other):
    out = []
    for t in tris:
        a, b, c = [Vector(v) for v in t]
        pts = [(a + b + c) / 3, (a * 2 + b + c) / 4, (a + b * 2 + c) / 4, (a + b + c * 2) / 4]
        worst = 0.0
        for p in pts:
            r = other.find_nearest(p)
            if r[3] is not None:
                worst = max(worst, r[3])
        if worst > TOL:
            out.append(t)
    return out


def clusters(tris):
    par = {}

    def find(a):
        while par.setdefault(a, a) != a:
            par[a] = par[par[a]]
            a = par[a]
        return a

    q = lambda v: tuple(round(c, 2) for c in v)
    for t in tris:
        vs = [q(v) for v in t]
        for v in vs[1:]:
            par[find(v)] = find(vs[0])
    groups = collections.defaultdict(list)
    for t in tris:
        groups[find(q(t[0]))].append(t)
    out = []
    for g in groups.values():
        pts = [sh(v) for t in g for v in t]
        lo = [min(p[i] for p in pts) for i in range(3)]
        hi = [max(p[i] for p in pts) for i in range(3)]
        out.append((len(g), sum(area(t) for t in g), lo, hi))
    out.sort(key=lambda c: -c[0])
    return out


def crop(tris, drop_on_planes):
    """cut a triangle soup to the CROP box (frame x and z); optionally drop the triangles that lie on one of its planes"""
    import bmesh
    x0, x1, z0, z1 = CROP
    xoff = SX0 if FRAME == "back" else CX0
    planes = ((0, xoff + x0, -1.0), (0, xoff + x1, 1.0), (2, z0, -1.0), (2, z1, 1.0))
    bm, verts = bmesh.new(), {}
    for t in tris:
        vs = []
        for v in t:
            k = tuple(round(c, 5) for c in v)
            if k not in verts:
                verts[k] = bm.verts.new(v)
            vs.append(verts[k])
        if len(set(vs)) == 3:
            try:
                bm.faces.new(vs)
            except ValueError:   # the same three vertices twice
                pass
    for axis, c, sign in planes:
        co, no = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
        co[axis], no[axis] = c, sign
        bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], plane_co=co, plane_no=no, dist=1e-5, clear_outer=True)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    out = []
    for f in bm.faces:
        t = tuple(tuple(v.co) for v in f.verts)
        if drop_on_planes and any(all(abs(p[axis] - c) < 1e-4 for p in t) for axis, c, _ in planes):
            continue
        out.append(t)
    bm.free()
    return out


old, new = load(OLD), load(NEW)
if NEW_SHIFT:
    new = [tuple((v[0] + NEW_SHIFT[0], v[1] + NEW_SHIFT[1], v[2] + NEW_SHIFT[2]) for v in t) for t in new]
print("frame:", FRAME, "| tolerance %.3f mm" % TOL + ("" if not NEW_SHIFT else " | NEW shifted by %s" % (NEW_SHIFT,)))
health(old, "old")
health(new, "new")
if CROP:
    old, new = crop(old, False), crop(new, True)
    print("cropped to x %.2f..%.2f, z %.2f..%.2f: old %d triangles, new %d (without its faces on the crop planes)" % (CROP + (len(old), len(new))))
ko, kn = {key(t): t for t in old}, {key(t): t for t in new}
only_old = [ko[k] for k in ko if k not in kn]
only_new = [kn[k] for k in kn if k not in ko]
print("identical triangles %d | old-only %d | new-only %d" % (len(ko.keys() & kn.keys()), len(only_old), len(only_new)))
tree_old, tree_new = bvh(old), bvh(new)
for label, tris, other in (("OLD-ONLY (material or surface really removed)", only_old, tree_new), ("NEW-ONLY (really added)", only_new, tree_old)):
    ch = changed(tris, other)
    print("\n%s: %d of %d triangles are real changes" % (label, len(ch), len(tris)))
    for n, a, lo, hi in clusters(ch):
        print("  %5d tris  area %9.1f  x %7.1f..%7.1f  z %7.1f..%7.1f  %s %7.1f..%7.1f" % (n, a, lo[0], hi[0], lo[1], hi[1], THIRD, lo[2], hi[2]))
