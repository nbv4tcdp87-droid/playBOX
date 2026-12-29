"""Fit check of every part of the playBOX in the v2 case. Run it headless:

    Blender --background --factory-startup --python check_parts_fit_v2.py

Each part is a stand-in solid (a board, a connector, a magnet, a battery, a screw ...) placed where the case's posts, bosses and
holders put it; the sizes, places and sources are in part_dimensions_v2.py. The check imports the three case parts where they sit
when assembled (the case model's own frame, so nothing is moved), and reports for every part whether it touches a case part or
another part and how close it comes. Wires are not modelled; connector bodies, the room their plugs need ("keepout" parts) and the
room kept in front of each Dupont plug for its wires to bend away ("wire_room" parts, checked against everything) are. A part
file may also give screwdriver paths ("driver" parts), which are checked against the back shell alone and reported as BLOCKED.

Environment variables: STL_DIR (default ../stl; it reads playbox-case-back-NAME.stl, playbox-case-front-NAME.stl and
playbox-case-card-plate-NAME.stl from it), CASE_NAME (NAME, default v2; v2b for the chosen layout, with DIMS_FILE=part_dimensions_v2b.py;
v2a for its PowerBoost version, with DIMS_FILE=part_dimensions_v2a.py), DIMS_FILE (default part_dimensions_v2.py next to this script), OUT_DIR (default
fit-check-output-v2 next to this script), RENDER=0 to skip the previews, REPORT_BELOW_MM (default 0) to also list pairs of parts
closer than that, and PARTS_GLB=path.glb to also write every part as a glTF file (with a .json naming each part's group), with
PARTS_ONLY=1 to stop after writing it.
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
    raise RuntimeError("Run this headless (Blender --background --python check_parts_fit_v2.py): it starts from an empty scene.")
HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
STL_DIR = os.environ.get("STL_DIR", os.path.join(HERE, "..", "stl"))
DIMS_FILE = os.environ.get("DIMS_FILE", os.path.join(HERE, "part_dimensions_v2.py"))
OUT = os.environ.get("OUT_DIR", os.path.join(HERE, "fit-check-output-v2")) + "/"
os.makedirs(OUT, exist_ok=True)
LIFT = 0.05     # a part resting on a face is built this far off it, so resting does not count as touching

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"
scene.unit_settings.length_unit = "MILLIMETERS"
scene.unit_settings.scale_length = 0.001


def log(*a):
    print("[fit]", *a, flush=True)


def import_stl(path, name):
    before = set(bpy.data.objects)
    bpy.ops.wm.stl_import(filepath=path, global_scale=1.0, use_scene_unit=False)
    obj = [o for o in bpy.data.objects if o not in before][0]
    obj.name = obj.data.name = name
    return obj


NAME = os.environ.get("CASE_NAME", "v2")        # v2b for the suggested rework (with DIMS_FILE=part_dimensions_v2b.py)
CASE = {
    "back": import_stl(os.path.join(STL_DIR, "playbox-case-back-%s.stl" % NAME), "case_back"),
    "front": import_stl(os.path.join(STL_DIR, "playbox-case-front-%s.stl" % NAME), "case_front"),
    "card_plate": import_stl(os.path.join(STL_DIR, "playbox-case-card-plate-%s.stl" % NAME), "case_card_plate"),
}


# ---- geometry helpers, in the case model's frame (X across, Y depth from the front face, Z up) --------------------------------------
def box(bm, x0, x1, y0, y1, z0, z1):
    v = [bm.verts.new(c) for c in ((x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1))]
    for idx in ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
        bm.faces.new([v[i] for i in idx])


def _prism(bm, pts, lo_of, hi_of):
    n = len(pts)
    lo = [bm.verts.new(lo_of(p)) for p in pts]
    hi = [bm.verts.new(hi_of(p)) for p in pts]
    bm.faces.new(lo[::-1])
    bm.faces.new(hi)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((lo[i], lo[j], hi[j], hi[i]))


def yprism(bm, pts_xz, y0, y1):
    """a prism along Y over an outline in (x, z)"""
    _prism(bm, pts_xz, lambda p: (p[0], y0, p[1]), lambda p: (p[0], y1, p[1]))


def zprism(bm, pts_xy, z0, z1):
    _prism(bm, pts_xy, lambda p: (p[0], p[1], z0), lambda p: (p[0], p[1], z1))


def _circle(cx, cy, r, seg=40):
    return [(cx + r * math.cos(2 * math.pi * i / seg), cy + r * math.sin(2 * math.pi * i / seg)) for i in range(seg)]


def yplate(bm, outline_xz, holes, y0, y1, seg=32):
    """a board along Y: the outline (x, z) from y0 to y1 with a round hole (cx, cz, r) through it for each entry of holes"""
    loops = [list(outline_xz)] + [_circle(cx, cz, r, seg) for cx, cz, r in holes]
    tris = geometry.tessellate_polygon([[Vector((x, z, 0.0)) for x, z in loop] for loop in loops])
    flat = [p for loop in loops for p in loop]
    lo = [bm.verts.new((x, y0, z)) for x, z in flat]
    hi = [bm.verts.new((x, y1, z)) for x, z in flat]
    for i, j, k in tris:
        bm.faces.new((lo[i], lo[j], lo[k]))
        bm.faces.new((hi[i], hi[j], hi[k]))
    start = 0
    for loop in loops:
        n = len(loop)
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((lo[start + i], lo[start + j], hi[start + j], hi[start + i]))
        start += n


def rect(x0, x1, z0, z1):
    return [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]


def ycyl(bm, cx, cz, r, y0, y1, seg=40):
    yprism(bm, _circle(cx, cz, r, seg), y0, y1)


def zcyl(bm, cx, cy, r, z0, z1, seg=40):
    zprism(bm, _circle(cx, cy, r, seg), z0, z1)


PARTS = {}


def make(name, builder, group="", role="body", color=(0.6, 0.6, 0.6, 1), lift=False):
    bm = bmesh.new()
    builder(bm)
    if isinstance(lift, (tuple, list)):          # a part resting on a face is built this far off it
        bmesh.ops.translate(bm, verts=bm.verts, vec=Vector(lift))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.color = color
    PARTS[name] = {"obj": obj, "group": group, "role": role, "lift": lift}
    return obj


exec(open(DIMS_FILE).read())      # defines PLACE
for spec in PLACE:
    make(**spec)
log("parts:", len(PARTS))


def export_parts_glb(path):
    """Every part as placed (in metres, as SolidCraft reads a glTF's metres as millimetres x 1000), one named, coloured mesh each."""
    copies = []
    for name, part in PARTS.items():
        if part["role"] == "driver":
            continue          # screwdriver paths are for the check, not the assembly
        part["obj"].name = part["obj"].data.name = name + "__fit"
        mesh = part["obj"].data.copy()
        mesh.name = name
        mesh.transform(Matrix.Scale(0.001, 4))
        mat = bpy.data.materials.new(name)
        mat.diffuse_color = part["obj"].color
        mesh.materials.clear()
        mesh.materials.append(mat)
        obj = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(obj)
        copies.append(obj)
    for o in bpy.data.objects:
        o.select_set(o in copies)
    bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True, export_yup=False, export_apply=False)
    for o in copies:
        bpy.data.objects.remove(o)
    for name, part in PARTS.items():
        if part["role"] != "driver":
            part["obj"].name = part["obj"].data.name = name
    json.dump({n: {"group": p["group"], "role": p["role"]} for n, p in PARTS.items() if p["role"] != "driver"}, open(os.path.splitext(path)[0] + ".json", "w"), indent=1, sort_keys=True)
    log("parts exported to", path)


if os.environ.get("PARTS_GLB"):
    export_parts_glb(os.environ["PARTS_GLB"])
    if os.environ.get("PARTS_ONLY") == "1":
        raise SystemExit(0)


# ---- collision and clearance -----------------------------------------------------------------------------------------------------
def bm_of(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.transform(obj.matrix_world)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    return bm


_CACHE = {}


def tree(obj):
    if obj.name not in _CACHE:
        bm = bm_of(obj)
        _CACHE[obj.name] = (bm, BVHTree.FromBMesh(bm))
    return _CACHE[obj.name]


def overlap(a, b):
    return len(tree(a)[1].overlap(tree(b)[1]))


def nearest(a, b):
    (ba, ta), (bb, tb) = tree(a), tree(b)
    best = 1e9
    for v in ba.verts:
        r = tb.find_nearest(v.co)
        if r[3] is not None:
            best = min(best, r[3])
    for v in bb.verts:
        r = ta.find_nearest(v.co)
        if r[3] is not None:
            best = min(best, r[3])
    return round(best, 2)


def inside(point, obj):
    """is the point inside the closed mesh? (a ray along +X counts crossings)"""
    t = tree(obj)[1]
    n, o = 0, Vector(point)
    while True:
        hit = t.ray_cast(o, Vector((1, 0, 0.0001)), 1000.0)
        if hit[0] is None:
            return n % 2 == 1
        n += 1
        o = hit[0] + Vector((1e-4, 0, 0))


def overlap_places(a, b, cell=4.0, top=4):
    (ba, ta), (bb, tb) = tree(a), tree(b)
    found = ta.overlap(tb)
    ba.faces.ensure_lookup_table()
    bb.faces.ensure_lookup_table()
    cells = collections.Counter()
    for i, j in found:          # the middle of the smaller of the two crossing triangles
        fa, fb = ba.faces[i], bb.faces[j]
        c = (fa if fa.calc_area() < fb.calc_area() else fb).calc_center_median()
        cells[(round(c.x / cell) * cell, round(c.y / cell) * cell, round(c.z / cell) * cell)] += 1
    return [(k, v) for k, v in cells.most_common(top)]


# ---- the e-paper window: is the whole viewing area seen, and the panel's border hidden? ------------------------------------------
window_report = {}
if "EPD" in globals():
    _t = tree(CASE["front"])[1]
    _cx, _cz = EPD["win_cx"], EPD["zc"]

    def _rays(margin, perimeter_only):
        hw, hh = EPD["va"][0] / 2 + margin, EPD["va"][1] / 2 + margin
        pts = [(_cx + hw * (2 * i / 24 - 1), _cz + hh * (2 * j / 12 - 1)) for i in range(25) for j in range(13) if not perimeter_only or i in (0, 24) or j in (0, 12)]
        return [_t.ray_cast(Vector((x, T + 0.02, z)), Vector((0, -1, 0)), 10.0)[0] is not None for x, z in pts]

    window_report = {"viewing-area rays blocked (must be 0)": sum(_rays(0.0, False)),
                     "border-ring rays 0.35 mm outside the viewing area that get out (must be 0)": sum(1 for b in _rays(0.35, True) if not b),
                     "viewing-area rays just inside the edge blocked (must be 0)": sum(_rays(-0.05, True))}
    log("e-paper window:", window_report)

names = list(PARTS)
report = {"vs_case": {}, "between_parts": {}, "e-paper window": window_report}
for n in names:
    row = {}
    for cname, cobj in CASE.items():
        row[cname] = {"touching_triangles": overlap(PARTS[n]["obj"], cobj), "closest_mm": nearest(PARTS[n]["obj"], cobj)}
    report["vs_case"][n] = row
below = float(os.environ.get("REPORT_BELOW_MM", "0"))
for i, a in enumerate(names):
    for b in names[i + 1:]:
        pa, pb = PARTS[a], PARTS[b]
        if pa["group"] and pa["group"] == pb["group"]:
            continue
        if pa["role"] == "keepout" and pb["role"] == "keepout":
            continue          # two plugs' room may overlap; the wire room (role "wire_room") is checked against everything
        if "driver" in (pa["role"], pb["role"]):
            continue          # a screwdriver's path is checked against the back shell only: the parts go in one after another
        n_touch = overlap(pa["obj"], pb["obj"])
        close = nearest(pa["obj"], pb["obj"]) if (n_touch or below) else None
        if n_touch or (close is not None and close < below):
            report["between_parts"]["%s | %s" % (a, b)] = {"touching_triangles": n_touch, "closest_mm": close}

for n, row in report["vs_case"].items():
    if PARTS[n]["role"] == "driver":
        flag = "BLOCKED" if row["back"]["touching_triangles"] else "ok"
        log("%-34s %-8s back %s/%s" % (n, flag, row["back"]["touching_triangles"], row["back"]["closest_mm"]))
        if flag == "BLOCKED":
            log("      where (x, y, z): %s" % overlap_places(PARTS[n]["obj"], CASE["back"]))
        continue
    flag = "TOUCHES" if any(v["touching_triangles"] for v in row.values()) else "ok"
    log("%-34s %-8s %s" % (n, flag, "  ".join("%s %s/%s" % (k, v["touching_triangles"], v["closest_mm"]) for k, v in row.items())))
    if flag == "TOUCHES":
        for cname, cobj in CASE.items():
            if row[cname]["touching_triangles"]:
                log("      where (x, y, z) with %s: %s" % (cname, overlap_places(PARTS[n]["obj"], cobj)))
for k, v in sorted(report["between_parts"].items(), key=lambda kv: (-kv[1]["touching_triangles"], kv[1]["closest_mm"] or 0)):
    log("pair", k, v)
    if v["touching_triangles"]:
        a, b = k.split(" | ")
        log("      where (x, y, z):", overlap_places(PARTS[a]["obj"], PARTS[b]["obj"]))

# ---- previews and the scene --------------------------------------------------------------------------------------------------
for c in CASE.values():
    c.color = (0.78, 0.78, 0.8, 1)
if os.environ.get("RENDER", "1") == "1":
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x, scene.render.resolution_y = 1600, 1100
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "OBJECT"
    scene.display.shading.show_cavity = True
    world = bpy.data.worlds.new("w")
    world.color = (0.93, 0.94, 0.96)
    scene.world = world

    def shot(name, loc, direction, hide=(), ortho=None, lens=45, up=(0, 0, 1)):
        cam_data = bpy.data.cameras.new(name)
        cam = bpy.data.objects.new(name, cam_data)
        scene.collection.objects.link(cam)
        f = Vector(direction).normalized()
        r = f.cross(Vector(up)).normalized()
        u = r.cross(f)
        cam.matrix_world = Matrix(((r.x, u.x, -f.x, loc.x), (r.y, u.y, -f.y, loc.y), (r.z, u.z, -f.z, loc.z), (0, 0, 0, 1)))
        if ortho:
            cam_data.type = "ORTHO"
            cam_data.ortho_scale = ortho
        else:
            cam_data.lens = lens
        cam_data.clip_end = 5000
        scene.camera = cam
        for k, c in CASE.items():
            c.hide_render = k in hide
        scene.render.filepath = OUT + name + ".png"
        bpy.ops.render.render(write_still=True)

    mid = Vector((W / 2, D / 2, H / 2))
    shot("v2-front", Vector((W / 2, -600, H / 2)), (0, 1, 0), ortho=150)
    shot("v2-inside-from-front", Vector((W / 2, -600, H / 2)), (0, 1, 0), hide=("front", "card_plate"), ortho=150)
    shot("v2-inside-oblique", mid + Vector((-90, -230, 150)), -Vector((-90, -230, 150)), hide=("front", "card_plate"), lens=38)
    shot("v2-oblique", mid + Vector((-120, -220, 140)), -Vector((-120, -220, 140)), lens=38)
    shot("v2-back", mid + Vector((90, 260, 110)), -Vector((90, 260, 110)), lens=38)
bpy.ops.wm.save_as_mainfile(filepath=OUT + "playbox-case-%s-parts-fit.blend" % NAME)
print("REPORT_JSON " + json.dumps(report))
