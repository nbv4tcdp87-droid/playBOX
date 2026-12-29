"""Move a binary STL by (dx, dy, dz) mm, so a SolidCraft export lines up with the repo's STLs.

The SolidCraft models here are drawn in the cover frame itself (X = x, Y = d, Z = z); the repo's STLs, and so the Blender
fit check and probes, use v5's world coordinates. For the front cover the shift is (1105.2494, 570.0522, 0):

    python3 hardware/case/solidcraft/shift_stl.py IN.stl OUT.stl 1105.2494 570.0522 0
"""
import struct
import sys

src, dst = sys.argv[1], sys.argv[2]
dx, dy, dz = (float(a) for a in sys.argv[3:6])
data = bytearray(open(src, "rb").read())
n = struct.unpack_from("<I", data, 80)[0]
assert len(data) == 84 + 50 * n, "not a binary STL"
for i in range(n):
    off = 84 + 50 * i
    v = list(struct.unpack_from("<12f", data, off))
    for k in (3, 6, 9):
        v[k] += dx
        v[k + 1] += dy
        v[k + 2] += dz
    struct.pack_into("<12f", data, off, *v)
open(dst, "wb").write(data)
print("moved %d triangles by (%g, %g, %g) mm into %s" % (n, dx, dy, dz, dst))
