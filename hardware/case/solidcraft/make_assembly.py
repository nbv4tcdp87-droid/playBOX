"""Make the whole player as one SolidCraft design: both case parts and every stand-in part, assembled.

From the repo's top folder:

    python3 hardware/case/solidcraft/make_assembly.py [--out-dir DIR]

Writes to DIR (default hardware/case/solidcraft/assembly):
  playbox-v1-parts.glb, .json   the stand-in parts (from ../blender/part_dimensions_v1.py, made by the fit check's own builders), named
                                and coloured, seated where the case's posts and openings put them, and each part's group
  playbox-case-back-v1.sc       the two case models, saved from their scripts
  playbox-case-front-v1.sc
  playbox-v1-assembly.sc        the assembly: the back case, the cover seated on it (its two bodies: Cover and CardPlate) and the parts, each
                                part converted from its mesh to a solid; open it in SolidCraft
  interference.json             SolidCraft's own interference check of every solid against every other

The assembly uses the back case model's axes (X = x, Y = -h, Z = z; the cover is its own model moved by Y -72). The case parts are
linked components: after changing a case script, run this again (or save the part's design over its .sc and use Update Links).
The .sc files are made from the scripts and are large (the back case's is about 21 MB), so nothing in DIR is meant to be committed
(the default folder has a .gitignore that says so).

Needs solidcraft-cli 0.53.0 or 0.76.0 (it has run with both) and Blender (BLENDER, default /Applications/Blender.app/Contents/MacOS/Blender); takes about a minute.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_CASE = os.path.dirname(HERE)
ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("--out-dir", default=os.path.join(HERE, "assembly"))
args = ap.parse_args()
out = os.path.abspath(args.out_dir)
os.makedirs(out, exist_ok=True)
blender = os.environ.get("BLENDER", "/Applications/Blender.app/Contents/MacOS/Blender")


def run(cmd, env=None):
    done = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if done.returncode:
        sys.exit("make_assembly.py: %s failed:\n%s%s" % (" ".join(cmd[:3]), done.stdout[-3000:], done.stderr[-3000:]))
    return done.stdout


# 1. the parts, from the fit check's own builders
glb = os.path.join(out, "playbox-v1-parts.glb")
with tempfile.TemporaryDirectory() as tmp:
    env = dict(os.environ, PARTS_GLB=glb, PARTS_ONLY="1", RENDER="0", OUT_DIR=tmp)
    run([blender, "--background", "--factory-startup", "--python", os.path.join(REPO_CASE, "blender", "check_parts_fit_v1.py")], env)
parts = json.load(open(os.path.splitext(glb)[0] + ".json"))

# 2. the two case models
for name in ("playbox-case-back-v1", "playbox-case-front-v1"):
    run(["solidcraft-cli", "run", os.path.join(HERE, name + ".json"), "--save", os.path.join(out, name + ".sc"), "--quiet"])

# 3. the assembly
groups = {}
for n, p in parts.items():
    if p["group"]:
        groups.setdefault(p["group"], []).append(n)
same_group = [[a, b] for g in groups.values() for i, a in enumerate(g) for b in g[i + 1:]]
steps = [
    {"command": "component.insert_design", "params": {"path": os.path.join(out, "playbox-case-back-v1.sc"), "name": "Back case"}},
    {"command": "component.insert_design", "params": {"path": os.path.join(out, "playbox-case-front-v1.sc"), "name": "Front cover", "translate": [0, -72, 0]}},
    {"command": "file.insert_mesh", "params": {"path": glb, "up": "z", "name": "Parts"}},
] + [{"command": "mesh.convert", "params": {"body": n, "name": "Solid " + n}} for n in sorted(parts) if parts[n]["closed"]] + [
    {"command": "inspect.interference", "params": {"exclude_pairs": same_group}},
]
script = os.path.join(out, "playbox-v1-assembly-script.json")
json.dump({"commands": steps}, open(script, "w"), indent=1)
results = os.path.join(out, "assembly-results.json")
run(["solidcraft-cli", "run", script, "--save", os.path.join(out, "playbox-v1-assembly.sc"), "--results", "--json-out", results, "--quiet"])
res = json.load(open(results))
res = res if isinstance(res, list) else res.get("results", res)
inter = res[-1]
json.dump(inter, open(os.path.join(out, "interference.json"), "w"), indent=1)
os.remove(results)

pairs = inter.get("interferences", [])
print("assembly: %s" % os.path.join(out, "playbox-v1-assembly.sc"))
print("parts that stay meshes (not closed in the fit check's builders, so SolidCraft cannot make solids of them):", ", ".join(n for n in sorted(parts) if not parts[n]["closed"]) or "none")
print("parts: %d; interference check: %d solids, %d pairs intersected exactly, %d overlapping, %d not checked"
      % (len(parts), inter.get("checked", 0), inter.get("pairs_intersected", 0), len(pairs), len(inter.get("unchecked", []))))
for p in sorted(pairs, key=lambda p: -p.get("volume_mm3", 0)):
    print("  %-34s %-34s %10.4f mm3" % (p.get("a"), p.get("b"), p.get("volume_mm3", 0)))
for u in inter.get("unchecked", []):
    print("  not checked:", u)
