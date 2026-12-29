"""Fit check of every part of the playBOX in the v7 case. Run it headless:

    Blender --background --factory-startup --python check_parts_fit_v7.py

Each part is a stand-in solid (a board, a connector, a magnet, a battery ...) placed where the case's own posts put it; the sizes
and where each came from are in part_dimensions_v7.py. The check imports the back case and the front cover, fits the cover onto
the back case, and reports for every part whether it touches the case or another part and how close it comes. Wires are not
modelled; connector bodies are. The scene is saved as fit-check-output/playbox-case-v7-parts-fit.blend with previews.

Frames. Back case: x = X - 662.4629, z = Z, h = height above the floor = 406.4236 - Y (the opening is at h = 72).
Cover: x = X - 1105.2494, z = Z, d = depth from the plate's inner face = Y - 570.0522 (the outside face is at d = -3).

Environment variables: BACK_STL, FRONT_STL, CARD_PLATE_STL (default ../stl/playbox-case-back-v7.stl, playbox-case-front-v7.stl and
playbox-case-card-plate-v7.stl; the card plate is joined to the cover, as it is screwed to it; CARD_PLATE_STL="" leaves it out),
DIMS_FILE (default part_dimensions_v7.py next to this script), OUT_DIR (default fit-check-output next to this script), RENDER=0
to skip the previews, PARTS_GLB=path.glb to also write every part (seated, in the SolidCraft back case model's axes, named and
coloured) as a glTF file with a .json beside it naming each part's group, and PARTS_ONLY=1 to stop after writing it (for
../solidcraft/make_assembly.py).
"""
import collections
import json
import math
import os

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

if not bpy.app.background:
    raise RuntimeError("Run this headless (Blender --background --python check_parts_fit_v7.py): it starts from an empty scene and would replace the one you have open.")
HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
BACK_STL = os.environ.get("BACK_STL", os.path.join(HERE, "..", "stl", "playbox-case-back-v7.stl"))
FRONT_STL = os.environ.get("FRONT_STL", os.path.join(HERE, "..", "stl", "playbox-case-front-v7.stl"))
CARD_PLATE_STL = os.environ.get("CARD_PLATE_STL", os.path.join(HERE, "..", "stl", "playbox-case-card-plate-v7.stl"))
DIMS_FILE = os.environ.get("DIMS_FILE", os.path.join(HERE, "part_dimensions_v7.py"))
OUT = os.environ.get("OUT_DIR", os.path.join(HERE, "fit-check-output")) + "/"
os.makedirs(OUT, exist_ok=True)
SX0, SY_FLOOR = 662.4629, 406.4236
CX0, CY_PLATE, CY_OUTER = 1105.2494, 570.0522, 567.0522
ASSEMBLE = Vector((SX0 - CX0, (SY_FLOOR - 72.0) - CY_PLATE - 0.05, 0.0))
ZERO = Vector((0, 0, 0))
LIFT_SHELL = Vector((0, -0.05, 0))    # h + 0.05: a part resting on the floor or on posts does not count as touching it
LIFT_COVER = Vector((0, 0.05, 0))     # d + 0.05: a part resting on the plate's inner face likewise


bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"
scene.unit_settings.length_unit = "MILLIMETERS"
scene.unit_settings.scale_length = 0.001


def log(*a):
    print("[asm]", *a, flush=True)


def import_stl(path, name):
    before = set(bpy.data.objects)
    bpy.ops.wm.stl_import(filepath=path, global_scale=1.0, use_scene_unit=False)
    obj = [o for o in bpy.data.objects if o not in before][0]
    obj.name = obj.data.name = name
    return obj


back = import_stl(BACK_STL, "case_back")
front = import_stl(FRONT_STL, "case_front")
if CARD_PLATE_STL:                                 # the card plate (its own print since 3 Dec) is part of the front: join it to the cover
    plate = import_stl(CARD_PLATE_STL, "card_plate")
    bpy.ops.object.select_all(action="DESELECT")
    plate.select_set(True)
    front.select_set(True)
    bpy.context.view_layer.objects.active = front
    bpy.ops.object.join()


# ---- geometry helpers (shell frame in, world out) ------------------------------------------------------------------------------
def add_box_world(bm, x0, x1, y0, y1, z0, z1):
    v = [bm.verts.new(c) for c in ((x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1))]
    for idx in ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
        bm.faces.new([v[i] for i in idx])


def sbox(bm, x0, x1, z0, z1, h0, h1):
    add_box_world(bm, SX0 + x0, SX0 + x1, SY_FLOOR - h1, SY_FLOOR - h0, z0, z1)


def cbox(bm, x0, x1, z0, z1, d0, d1):
    add_box_world(bm, CX0 + x0, CX0 + x1, CY_PLATE + d0, CY_PLATE + d1, z0, z1)


def zcyl(bm, cx, ch, r, z0, z1, seg=40):
    """a cylinder whose axis is Z (vertical), centred at shell-frame (x, h)"""
    wx, wy = SX0 + cx, SY_FLOOR - ch
    lo = [bm.verts.new((wx + r * math.cos(2 * math.pi * i / seg), wy + r * math.sin(2 * math.pi * i / seg), z0)) for i in range(seg)]
    hi = [bm.verts.new((wx + r * math.cos(2 * math.pi * i / seg), wy + r * math.sin(2 * math.pi * i / seg), z1)) for i in range(seg)]
    bm.faces.new(lo[::-1])
    bm.faces.new(hi)
    for i in range(seg):
        j = (i + 1) % seg
        bm.faces.new((lo[i], lo[j], hi[j], hi[i]))


def hcyl(bm, cx, cz, r, h0, h1, seg=40):
    """a cylinder whose axis is the case depth (h), centred at shell-frame (x, z)"""
    wx = SX0 + cx
    y0, y1 = SY_FLOOR - h1, SY_FLOOR - h0
    lo = [bm.verts.new((wx + r * math.cos(2 * math.pi * i / seg), y0, cz + r * math.sin(2 * math.pi * i / seg))) for i in range(seg)]
    hi = [bm.verts.new((wx + r * math.cos(2 * math.pi * i / seg), y1, cz + r * math.sin(2 * math.pi * i / seg))) for i in range(seg)]
    bm.faces.new(lo[::-1])
    bm.faces.new(hi)
    for i in range(seg):
        j = (i + 1) % seg
        bm.faces.new((lo[i], lo[j], hi[j], hi[i]))


def hprism(bm, pts_xz, h0, h1):
    """a prism along the case depth (h) over an outline given in shell-frame (x, z), from height h0 to h1"""
    n = len(pts_xz)
    lo = [bm.verts.new((SX0 + x, SY_FLOOR - h1, z)) for x, z in pts_xz]
    hi = [bm.verts.new((SX0 + x, SY_FLOOR - h0, z)) for x, z in pts_xz]
    bm.faces.new(lo[::-1])
    bm.faces.new(hi)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((lo[i], lo[j], hi[j], hi[i]))


def obox(bm, org, th, u0, u1, v0, v1, z0, z1):
    """a box in a board's own frame (u along the board, v across it, both in the XH plane of the case), rotated by th (radians)
    about the vertical and placed with its origin at shell-frame (x, h) = org; z0..z1 are shell-frame heights along Z"""
    c, s = math.cos(th), math.sin(th)

    def w(u, v, z):
        x = org[0] + u * c - v * s
        h = org[1] + u * s + v * c
        return bm.verts.new((SX0 + x, SY_FLOOR - h, z))

    pts = [w(u0, v0, z0), w(u1, v0, z0), w(u1, v1, z0), w(u0, v1, z0), w(u0, v0, z1), w(u1, v0, z1), w(u1, v1, z1), w(u0, v1, z1)]
    for idx in ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
        bm.faces.new([pts[i] for i in idx])


def ocyl(bm, org, th, u, v, r, z0, z1, seg=36):
    """a vertical cylinder at board-frame (u, v)"""
    c, s = math.cos(th), math.sin(th)
    x = org[0] + u * c - v * s
    h = org[1] + u * s + v * c
    zcyl(bm, x, h, r, z0, z1, seg)


def fit_board(board_pts, case_pts):
    """rigid motion (angle, origin) in the XH plane taking two board points onto two case points (u, v) -> (x, h)"""
    (u1, v1), (u2, v2) = board_pts
    (x1, h1), (x2, h2) = case_pts
    th = math.atan2(h2 - h1, x2 - x1) - math.atan2(v2 - v1, u2 - u1)
    c, s = math.cos(th), math.sin(th)
    org = (x1 - (u1 * c - v1 * s), h1 - (u1 * s + v1 * c))
    return th, org


def board_to_case(th, org, u, v):
    c, s = math.cos(th), math.sin(th)
    return (org[0] + u * c - v * s, org[1] + u * s + v * c)


PARTS = {}      # name -> dict(obj, frame, group, role)


def make(name, builder, frame="shell", group="", role="body", color=(0.6, 0.6, 0.6, 1), lift=False, mine=False):
    bm = bmesh.new()
    builder(bm)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.color = color
    PARTS[name] = {"obj": obj, "frame": frame, "group": group, "role": role, "lift": lift, "mine": mine}
    return obj


# build everything declared in the dimension table
exec(open(DIMS_FILE).read())      # defines PLACE (and prints its own placement notes)
for spec in PLACE:
    make(**spec)
log("parts:", len(PARTS))


def export_parts_glb(path):
    """Every part, seated exactly (no lift), in the SolidCraft back case model's axes (X = x, Y = -h, Z = z; the cover sits at Y = d - 72),
    one named, coloured mesh each, as a binary glTF in metres (SolidCraft reads a glTF's metres as millimetres x 1000)."""
    before = set(bpy.data.objects)
    copies = []
    for name, part in PARTS.items():
        part["obj"].name = part["obj"].data.name = name + "__fit"        # free the name for the copy (restored below)
        world = Matrix.Translation(Vector((-CX0, -72.0 - CY_PLATE, 0.0)) if part["frame"] == "cover" else Vector((-SX0, -SY_FLOOR, 0.0)))
        mesh = part["obj"].data.copy()
        mesh.name = name
        mesh.transform(Matrix.Scale(0.001, 4) @ world @ part["obj"].matrix_world)
        mat = bpy.data.materials.new(name)
        if not mat.node_tree:
            mat.use_nodes = True
        mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = part["obj"].color
        mat.diffuse_color = part["obj"].color
        mesh.materials.clear()
        mesh.materials.append(mat)
        bmc = bmesh.new()
        bmc.from_mesh(mesh)
        bmesh.ops.remove_doubles(bmc, verts=bmc.verts, dist=1e-9)      # as SolidCraft reads it: corners at one point are one corner
        part["closed"] = all(len(e.link_faces) == 2 and e.is_contiguous for e in bmc.edges)
        bmc.free()
        obj = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(obj)
        copies.append(obj)
    for o in bpy.data.objects:
        o.select_set(o in copies)
    bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True, export_yup=False, export_apply=False)
    for o in copies:
        bpy.data.objects.remove(o)
    for name, part in PARTS.items():
        part["obj"].name = part["obj"].data.name = name
    side = os.path.splitext(path)[0] + ".json"      # each part's group (parts of one group may overlap: a header and its pins) and role
    json.dump({n: {"group": p["group"], "role": p["role"], "frame": p["frame"], "closed": p["closed"]} for n, p in PARTS.items()}, open(side, "w"), indent=1, sort_keys=True)
    log("parts exported to", path, len(copies), "and", side)


if os.environ.get("PARTS_GLB"):
    export_parts_glb(os.environ["PARTS_GLB"])
    if os.environ.get("PARTS_ONLY") == "1":
        raise SystemExit(0)


# ---- collision / clearance machinery ------------------------------------------------------------------------------------------------
def bm_of(obj, shift):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.transform(Matrix.Translation(shift) @ obj.matrix_world)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    return bm


def shift_for(part):
    s = ASSEMBLE if part["frame"] == "cover" else ZERO
    if part["lift"]:
        if isinstance(part["lift"], (tuple, list)):
            s = s + Vector(part["lift"])          # a lift along another axis (the battery lies on the bottom wall, so it is lifted in z)
        else:
            s = s + (LIFT_COVER if part["frame"] == "cover" else LIFT_SHELL)
    return s


def overlap(a_obj, a_shift, b_obj, b_shift):
    ba, bb = bm_of(a_obj, a_shift), bm_of(b_obj, b_shift)
    n = len(BVHTree.FromBMesh(ba).overlap(BVHTree.FromBMesh(bb)))
    ba.free()
    bb.free()
    return n


def nearest(a_obj, a_shift, b_obj, b_shift):
    """smallest vertex-to-surface distance between the two meshes, tried in both directions"""
    ba, bb = bm_of(a_obj, a_shift), bm_of(b_obj, b_shift)
    ta, tb = BVHTree.FromBMesh(ba), BVHTree.FromBMesh(bb)
    best = 1e9
    for v in ba.verts:
        r = tb.find_nearest(v.co)
        if r[3] is not None:
            best = min(best, r[3])
    for v in bb.verts:
        r = ta.find_nearest(v.co)
        if r[3] is not None:
            best = min(best, r[3])
    ba.free()
    bb.free()
    return round(best, 2)


def overlap_places(a_obj, a_shift, b_obj, b_shift, cell=4.0, top=4):
    ba, bb = bm_of(a_obj, a_shift), bm_of(b_obj, b_shift)
    found = BVHTree.FromBMesh(ba).overlap(BVHTree.FromBMesh(bb))
    ba.faces.ensure_lookup_table()
    cells = collections.Counter()
    for i, _ in found:
        c = ba.faces[i].calc_center_median()
        cells[(round((c.x - SX0) / cell) * cell, round(c.z / cell) * cell, round((SY_FLOOR - c.y) / cell) * cell)] += 1
    ba.free()
    bb.free()
    return [(k, v) for k, v in cells.most_common(top)]


# ---- the e-paper window: does the real cover STL show the whole viewing area and hide the panel's border? (needs EPD from the dimension table) ---------------------------
window_report = {}
if "EPD" in globals():
    _tree = BVHTree.FromBMesh(bm_of(front, ZERO))
    _cx, _cz = EPD["win_cx"], EPD["zc"]

    def _rays(margin, perimeter_only):
        hw, hh = EPD["va"][0] / 2 + margin, EPD["va"][1] / 2 + margin
        pts = [(_cx + hw * (2 * i / 24 - 1), _cz + hh * (2 * j / 12 - 1)) for i in range(25) for j in range(13) if not perimeter_only or i in (0, 24) or j in (0, 12)]
        return [_tree.ray_cast(Vector((CX0 + x, CY_PLATE + 0.02, z)), Vector((0, -1, 0)), 10.0)[0] is not None for x, z in pts]

    window_report = {"viewing-area rays blocked by the cover (must be 0)": sum(_rays(0.0, False)),
                     "border-ring rays (0.35 mm outside the viewing area) that get out (must be 0)": sum(1 for blocked in _rays(0.35, True) if not blocked),
                     "viewing-area rays just inside the edge (-0.05 mm) blocked (must be 0)": sum(_rays(-0.05, True))}
    log("e-paper window:", window_report)


case = {"case_back": (back, ZERO), "case_front": (front, ASSEMBLE)}
names = list(PARTS)
report = {"vs_case": {}, "between_parts": {}, "keepout": {}, "e-paper window": window_report}
for n in names:
    p = PARTS[n]
    row = {}
    for cname, (cobj, cshift) in case.items():
        row[cname] = {"touching_triangles": overlap(p["obj"], shift_for(p), cobj, cshift), "closest_mm": nearest(p["obj"], shift_for(p), cobj, cshift)}
    report["vs_case"][n] = row
for i, a in enumerate(names):
    for b in names[i + 1:]:
        pa, pb = PARTS[a], PARTS[b]
        if pa["group"] and pa["group"] == pb["group"]:
            continue          # parts of one assembly (a board and its own connector) are meant to touch
        n_touch = overlap(pa["obj"], shift_for(pa), pb["obj"], shift_for(pb))
        close = nearest(pa["obj"], shift_for(pa), pb["obj"], shift_for(pb))
        if n_touch or close < float(os.environ.get("REPORT_BELOW_MM", "0")):
            report["between_parts"]["%s | %s" % (a, b)] = {"touching_triangles": n_touch, "closest_mm": close}

for n, row in report["vs_case"].items():
    flag = "TOUCHES" if any(v["touching_triangles"] for v in row.values()) else "ok"
    log("%-34s %-8s back: %s  front: %s" % (n, flag, row["case_back"], row["case_front"]))
    if flag == "TOUCHES":
        for cname, (cobj, cshift) in case.items():
            if row[cname]["touching_triangles"]:
                log("      overlap places (x, z, h) with %s: %s" % (cname, overlap_places(PARTS[n]["obj"], shift_for(PARTS[n]), cobj, cshift)))
# the nearest neighbours of each of my additions, among everything else
report["neighbours_of_mine"] = {}
for n in names:
    if not PARTS[n]["mine"]:
        continue
    rows = []
    for m in names:
        if m == n or (PARTS[n]["group"] and PARTS[n]["group"] == PARTS[m]["group"]):
            continue
        rows.append((nearest(PARTS[n]["obj"], shift_for(PARTS[n]), PARTS[m]["obj"], shift_for(PARTS[m])), overlap(PARTS[n]["obj"], shift_for(PARTS[n]), PARTS[m]["obj"], shift_for(PARTS[m])), m))
    rows.sort()
    report["neighbours_of_mine"][n] = [(m, d, t) for d, t, m in rows[:5]]
    log("nearest to %-22s %s" % (n, [(m, d, ("TOUCHES %d" % t) if t else "") for d, t, m in rows[:4]]))
for k, v in sorted(report["between_parts"].items(), key=lambda kv: (-kv[1]["touching_triangles"], kv[1]["closest_mm"])):
    log("pair", k, v)

# ---- save a scene and previews -----------------------------------------------------------------------------------------------------
for n in names:
    p = PARTS[n]
    p["obj"].location = shift_for(p) if p["frame"] == "cover" else Vector((0, 0, 0))     # bring cover-frame parts to the assembled position
    for o in (p["obj"],):
        o.hide_render = False
back.color = (0.78, 0.78, 0.8, 1)
front.color = (0.78, 0.78, 0.8, 1)
front.location = ASSEMBLE
if os.environ.get("RENDER", "1") == "1":
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x, scene.render.resolution_y = 1600, 1000
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "OBJECT"
    scene.display.shading.show_cavity = True
    world = bpy.data.worlds.new("w")
    world.color = (0.93, 0.94, 0.96)
    scene.world = world

    def shot(name, loc, direction, hide_front=True, ortho=None, lens=45, up=(0, 0, 1)):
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
        front.hide_render = hide_front
        for p in PARTS.values():
            if p["frame"] == "cover":
                p["obj"].hide_render = hide_front          # the card and the reader sit in the cover: hidden when the cover is, so the inside can be seen
        scene.render.filepath = OUT + name + ".png"
        bpy.ops.render.render(write_still=True)

    mid = Vector((SX0 + 85, SY_FLOOR - 30, 50))
    shot("assembly-from-opening", Vector((SX0 + 85, SY_FLOOR - 700, 50)), (0, 1, 0), ortho=200)
    shot("assembly-oblique", mid + Vector((-60, -260, 170)), -Vector((-60, -260, 170)), lens=38)
    shot("assembly-oblique-low", mid + Vector((60, -280, -60)), -Vector((60, -280, -60)), lens=38)
bpy.ops.wm.save_as_mainfile(filepath=OUT + "playbox-case-v7-parts-fit.blend")
print("REPORT_JSON " + json.dumps(report))
