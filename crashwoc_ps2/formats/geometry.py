"""The geometry of a PS2 scene (.gsc): the objects of the OBJ0 block, decoded from their VIF DMA chains and written
back as the game's own scenes pack them.

    python -m crashwoc_ps2.formats.scene FILE   # a summary of a scene (this module has no command of its own)

OBJ0
----
    i32 nobjects, i32 colourref
    nobjects * object:
        i32 nsub, 3 * i32
        nsub * sub-object:
            i32 kind
            kind 0 (meshes): i32 ngeoms, f32[3] origin, i32 triangle count, 2 * i32
                ngeoms * { i32 0, i32 skip, i32 material, skip bytes (the stream starts on a 128-byte boundary of
                           the file), i32 size, size bytes: the geom's DMA chain }
            kind 1 (face-on sprites): i32 ngeoms, 2 * i32
                ngeoms * { i32 material, i32 faceon_type (0 faceon, 1 facey), f32 radius, i32 size, the chain }
            f32[3] min, f32[3] max (the bounds), 2 * i32
        colourref 1 only: i32 n, 3 * i32, n bytes (per-triangle colour references; no retail-like edit writes them)

The DMA chain (meshes and sprites)
----------------------------------
A chain of DMA tags (CNT goes on, NEXT jumps, RET and END stop); each tag's upper 8 bytes are two VIF codes and the
quadwords after it are VIF data. chain() gives the VIF stream in the order the DMA sends it. A mesh geom's stream:

    STMOD 0, UNPACK V4-32 to VU 0x56 (the GIF registers), then per batch (at most 42 vertices):
        UNPACK V4-32 to 0xD2: the GIF tag (NLOOP = the vertex count)
        UNPACK to 2: the header (V4-16 count*3, or V4-32 count*3 and the bases of the 16-bit positions)
        STCYCL 3,1
        positions at 3, either
            V4-32: x, y, z, and a word holding the normal's x in its upper 16 bits (as a float's upper half) and the
                   ADC flag (bit 15: the vertex starts a strip and draws nothing); or
            V4-16 under STMOD 1 (the STROW row added): each coordinate is f32(row + c) - base, the header's base
                   (a compressed grid; the fourth value non-zero is the ADC flag)
        texcoords at 4: V2-16 or V4-16, u and v in 4096ths (V4-16: the normal's y and z in 4096ths too), under
            STMOD 1 when the material's UV scroll row is added to them (Geom.uvrow), else STMOD 0
        colours at 5: V4-8 unsigned r, g, b, a with 0x80 the full colour (and full opacity); values above 0x80
            are brighter than full
        STCYCL 1,1, MSCAL 0x300 (the triangle strip program)

Within a batch vertex i >= 2 without the ADC flag draws (i-2, i-1, i) when i is even, (i-2, i, i-1) when odd.

A material with the ot flag (drawn sorted by depth, as water) has an OT batch instead of a chain: u32 count, 12 bytes,
then per triangle a DMA tag (16 bytes) and three vertices of 0x30 bytes: f32 x, y, z, u32 normal word / i32 u, v,
normal y, normal z (4096ths) / i32 r, g, b, a.

A face-on geom's stream: per batch (at most 20) the GIF tag at 0, the count*3 at 1, then under STCYCL 3,1 the points
(V3-32 at 4), the sizes (V2-32 at 5) and the colours (V4-8 at 6), kicked at MSCAL 0x304 (faceon: sizes in GS units)
or 0x306 (facey: sizes in world units).

Conventions of the decoded data
-------------------------------
Positions are in the game's space as stored (Y up). Texcoords are as stored divided by 4096 (v not flipped).
Colours are 0..255 with 0x80 = 1.0. Triangles are vertex index triples in the game's winding.

Writing
-------
set_object() replaces an object's geoms. A geom given back unchanged (the same material and the same triangles by
their corners, whatever their order) keeps its stream byte for byte; others are packed as the game packs them: V4-16
positions when the vertices carry no normals and no UV scroll (encode16), else V4-32 (encode); OT batches of at most
2048 triangles; sprites in batches of 20. The object's record keeps its length modulo 128, so every other object and
block stays aligned as it was.
"""
from __future__ import annotations

import math
import struct

from .materials import get_field

MSCAL_TRI, MSCAL_FACEON, MSCAL_FACEY = 0x300, 0x304, 0x306
GIFTAG = 0xD2
MAX_BATCH = 42  # the most vertices the game puts in a V4-32 batch
FLAG = 0x8000  # an unpack's address is relative to the VU double buffer
GIF_REGS = bytes.fromhex("0080000000c002301205000000000000")  # what every geom of the game unpacks to VU 0x56 first
GIFTAG_TAIL = bytes.fromhex("004002301205000000000000")
UV_LIMIT = 32767 / 4096.0
OT_MAX = 0x800  # the most triangles one OT batch is sorted with
OT_TAG = (0x30000009, 0x00A70000, 0, 0x6C098003)  # each triangle's DMA REF of 9 quadwords and its unpack
SPRITE_BATCH = 20  # the most sprites the game puts in a batch
SPRITE_TAIL = {0: bytes.fromhex("004003502125050000000000"), 1: bytes.fromhex("004002c01225511225510000")}
SPRITE_MSCAL = {0: MSCAL_FACEON, 1: MSCAL_FACEY}
# A faceon sprite's GS units as world units, for a viewer (the 0.75 field of view on the PS2's 640x448 screen, a
# field of 224 lines).
SPRITE_X = math.tan(0.75 / 2) * (4 / 3) / (8 * 640)
SPRITE_Y = math.tan(0.75 / 2) / (8 * 224)


class GeomError(ValueError):
    pass


def u32(d: bytes, off: int) -> int:
    return struct.unpack_from("<I", d, off)[0]


def f32(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", bits & 0xFFFFFFFF))[0]


f32bits = f32


def finite(x: float) -> bool:
    return x == x and abs(x) != float("inf")


# Reading.

class Geom:
    """Triangles (or sprites) of one material.

    verts      (x, y, z, u, v, r, g, b, a): colours 0..255 with 0x80 = 1.0
    normals    per vertex the normal words (nx, ny, nz): nx the V4-32 position's fourth word read as a float (its
               upper half is the normal's x; the low bits hold the ADC flag), ny and nz the V4-16 texcoord's third
               and fourth values / 4096 (0.0 where the stream has none: nx of V4-16 positions, ny and nz of V2-16 texcoords)
    tris       (a, b, c) indices into verts
    uvrow      the texcoords are unpacked under STMOD 1: the material's UV scroll row is added to them
    sprites    face-on geoms: (x, y, z, w, h, r, g, b, a)
    faceon_type  0 faceon (sizes in GS units), 1 facey (sizes in world units)
    """

    def __init__(self, mtl: int):
        self.mtl = mtl
        self.verts: list[tuple] = []
        self.normals: list[tuple] = []
        self.uvrow = False
        self.tris: list[tuple[int, int, int]] = []
        self.sprites: list[tuple] = []
        self.faceon_type = 0


class Object:
    """An object's geoms (meshes and sprites alike, in file order) and its bounds."""

    def __init__(self):
        self.geoms: list[Geom] = []
        self.min = (0.0, 0.0, 0.0)
        self.max = (0.0, 0.0, 0.0)


class Cursor:
    def __init__(self, d: bytes, off: int):
        self.d, self.off = d, off

    def int(self) -> int:
        v = struct.unpack_from("<i", self.d, self.off)[0]
        self.off += 4
        return v

    def vec(self) -> tuple:
        v = struct.unpack_from("<3f", self.d, self.off)
        self.off += 12
        return v

    def take(self, n: int) -> bytes:
        if n < 0 or self.off + n > len(self.d):
            raise GeomError(f"{n} bytes at {self.off:#x} past the end")
        b = self.d[self.off:self.off + n]
        self.off += n
        return b


def read_objset(d: bytes, off: int, ot: list) -> list[Object]:
    """The objects of the OBJ0 block whose data starts at off: each object's geoms (meshes, sprites) and bounds. ot:
    each material's ot flag (its geoms are OT batches). A geom whose stream does not decode is left empty, as the
    game draws nothing of it."""
    c = Cursor(d, off)
    nobjs, colourref = c.int(), c.int()
    out = []
    for _ in range(nobjs):
        obj = Object()
        nsub = c.int()
        c.take(12)
        for _ in range(nsub):
            kind = c.int()
            if kind == 0:
                count = c.int()
                c.vec()
                c.take(12)
                for _ in range(count):
                    c.int()
                    skip = c.int()
                    mtl = c.int()
                    c.take(skip)
                    size = c.int()
                    stream = c.take(size)
                    g = Geom(mtl)
                    try:
                        if 0 <= mtl < len(ot) and ot[mtl]:
                            otbatch(g, stream)
                        else:
                            decode(g, stream)
                    except GeomError:
                        g = Geom(mtl)
                    obj.geoms.append(g)
            elif kind == 1:
                count = c.int()
                c.take(8)
                for _ in range(count):
                    mtl = c.int()
                    ftype = c.int()
                    c.take(4)
                    stream = c.take(c.int())
                    g = Geom(mtl)
                    try:
                        sprites(g, stream)
                    except GeomError:
                        g = Geom(mtl)
                    g.faceon_type = ftype
                    obj.geoms.append(g)
            else:
                raise GeomError(f"geom type {kind}")
            obj.min, obj.max = c.vec(), c.vec()
            c.take(8)
        if colourref == 1:
            n = c.int()
            c.take(12)
            c.take(n)
        out.append(obj)
    return out


def chain(g: bytes) -> bytes:
    """The DMA chain's VIF stream in the order the DMA sends it."""
    out, off = bytearray(), 0
    while True:
        if off + 16 > len(g) or off & 15:
            raise GeomError(f"DMA tag at {off:#x} outside the geom")
        lo, addr = struct.unpack_from("<II", g, off)
        qwc, tag = lo & 0xFFFF, (lo >> 28) & 7
        end = off + 16 + qwc * 16
        if end > len(g) or len(out) + 8 + qwc * 16 > len(g):
            raise GeomError(f"DMA tag at {off:#x} runs past the geom")
        out += g[off + 8:off + 16] + g[off + 16:end]
        if tag in (6, 7):
            return bytes(out)
        if tag == 1:
            off = end
        elif tag == 2:
            off = addr
        else:
            raise GeomError(f"DMA tag id {tag}")


def decode(geom: Geom, data: bytes) -> None:
    """A mesh geom's chain: batches of positions (V4-32, or V4-16 plus the row less the header), texcoords and
    colours under STCYCL 3,1, kicked at MSCAL 0x300 as tri-strips that restart where a vertex has the ADC bit."""
    s = chain(data)
    row, hdr = [0] * 4, [0] * 4
    cl = wl = mode = nloop = 0
    pos = tex = col = nrm = None
    adc: list[bool] = []
    p = 0
    while p < len(s):
        w = u32(s, p)
        cmd, imm = (w >> 24) & 0x7F, w & 0xFFFF
        p += 4
        if cmd >= 0x60:
            vn, vl, addr = (cmd >> 2) & 3, cmd & 3, w & 0x3FF
            num = (w >> 16) & 0xFF or 256
            usn = bool(w & 0x4000)
            if cmd & 0x10:
                raise GeomError("masked unpack")
            size = num * 2 if vl == 3 else num * (vn + 1) * (32 >> vl) // 8
            size = (size + 3) & ~3
            if p + size > len(s):
                raise GeomError("unpack past the end")
            d = s[p:p + size]
            p += size
            if addr == 3 and cl == 3 and wl == 1:
                if pos is not None:
                    raise GeomError("second position unpack in a batch")
                if vn != 3 or vl > 1:
                    raise GeomError("position unpack")
                if vl == 0:
                    pos = [v[:3] for v in struct.iter_unpack("<4f", d[:num * 16])]
                    adc = [bool(x & 0x8000) for (x,) in struct.iter_unpack("<12xI", d[:num * 16])]
                    nrm = [f32(x) for (x,) in struct.iter_unpack("<12xI", d[:num * 16])]
                else:
                    nrm = [0.0] * num
                    fmt = "<4H" if usn else "<4h"
                    base = [f32(hdr[k + 1]) for k in range(3)]
                    pos, adc = [], []
                    for c in struct.iter_unpack(fmt, d[:num * 8]):
                        pos.append(tuple(f32(row[k] + c[k]) - base[k] for k in range(3)))
                        adc.append(c[3] != 0)
                tex = col = None
            elif pos is not None and addr == 4:
                if vl != 1 or vn not in (1, 3) or len(pos) != num:
                    raise GeomError("texcoord unpack")
                tex = [(v[0] / 4096.0, v[1] / 4096.0) for v in struct.iter_unpack(f"<{vn + 1}h", d[:num * (vn + 1) * 2])]
                geom.uvrow = mode == 1
                if nrm is not None:
                    yz = [(v[2] / 4096.0, v[3] / 4096.0) for v in struct.iter_unpack("<4h", d[:num * 8])] if vn == 3 \
                        else [(0.0, 0.0)] * num
                    nrm = [(x, *v) for x, v in zip(nrm, yz)]
            elif pos is not None and addr == 5:
                if vn != 3 or vl != 2 or len(pos) != num:
                    raise GeomError("colour unpack")
                col = list(struct.iter_unpack("<4B", d[:num * 4]))
            elif vn == 3 and vl == 0 and addr == 2:
                hdr = list(struct.unpack_from("<4I", d))
            elif vn == 3 and vl == 0 and addr == GIFTAG and num == 1:
                nloop = u32(d, 0) & 0x7FFF
            continue
        if cmd == 0x01:
            cl, wl = imm & 0xFF, imm >> 8
        elif cmd == 0x05:
            mode = imm & 3
        elif cmd == 0x30:
            row = list(struct.unpack_from("<4I", s, p))
        elif cmd in (0x14, 0x15, 0x17) and pos is not None:
            if imm != MSCAL_TRI or tex is None or col is None or nloop != len(pos):
                raise GeomError("batch kicked without its texcoords, colours or GIF tag")
            base = len(geom.verts)
            geom.verts += [(*v, *t, *c) for v, t, c in zip(pos, tex, col)]
            geom.normals += nrm
            for i in range(2, len(pos)):
                if adc[i] or not all(map(finite, pos[i - 2] + pos[i - 1] + pos[i])):
                    continue
                b = base + i
                geom.tris.append((b - 2, b, b - 1) if i & 1 else (b - 2, b - 1, b))
            pos = None
        elif cmd not in (0x00, 0x02, 0x03, 0x04, 0x06, 0x07, 0x10, 0x11, 0x13, 0x14, 0x15, 0x17, 0x20, 0x31):
            raise GeomError(f"VIF command {cmd:#x}")
        p += 4 if cmd == 0x20 else 16 if cmd in (0x30, 0x31) else 0
    if pos is not None:
        raise GeomError("batch not kicked")


def otbatch(geom: Geom, data: bytes) -> None:
    """An OT batch: a count, then per triangle a tag and three vertices of x, y, z, nx / u, v, ny, nz / r, g, b, a."""
    if len(data) < 16:
        raise GeomError("short OT batch")
    count = u32(data, 0)
    if count > (len(data) - 16) // 0xA0:
        raise GeomError("OT batch count")
    for t in range(count):
        o = 16 + t * 0xA0 + 16
        base = len(geom.verts)
        for k in range(3):
            v = o + k * 0x30
            x, y, z = struct.unpack_from("<3f", data, v)
            u, w, ny, nz = struct.unpack_from("<4i", data, v + 16)
            r, g, b, a = struct.unpack_from("<4i", data, v + 32)
            geom.verts.append((x, y, z, u / 4096.0, w / 4096.0, r & 0xFF, g & 0xFF, b & 0xFF, a & 0xFF))
            geom.normals.append((f32(u32(data, v + 12)), max(-32768, min(32767, ny)) / 4096.0,
                                 max(-32768, min(32767, nz)) / 4096.0))
        geom.tris.append((base, base + 1, base + 2))


def sprites(geom: Geom, data: bytes) -> None:
    """A face-on geom's chain: per batch the count x3 at VU 1, points, sizes and colours under STCYCL 3,1."""
    s = chain(data)
    p, count, cl, wl = 0, 0, 1, 1
    pts = sizes = cols = None
    while p < len(s):
        w = u32(s, p)
        cmd, imm, addr = (w >> 24) & 0x7F, w & 0xFFFF, w & 0x3FF
        p += 4
        if cmd < 0x60:
            if cmd == 0x01:
                cl, wl = imm & 0xFF, imm >> 8
            elif cmd == 0x14:
                if imm not in (MSCAL_FACEON, MSCAL_FACEY) or None in (pts, sizes, cols):
                    raise GeomError("face-on batch")
                geom.sprites += [(*a, *b, *c) for a, b, c in zip(pts, sizes, cols)]
                pts = sizes = cols = None
            elif cmd != 0x00:
                raise GeomError(f"VIF command {cmd:#x} in a face-on geom")
            continue
        vn, vl = (cmd >> 2) & 3, cmd & 3
        num = (w >> 16) & 0xFF or 256
        size = (num * (vn + 1) * (32 >> vl) // 8 + 3) & ~3
        d = s[p:p + size]
        p += size
        if addr == 1 and vn == 3 and vl == 1:
            count = struct.unpack_from("<H", d)[0] // 3
            continue
        if addr < 4 or addr > 6:
            continue
        if cl != 3 or wl != 1 or num != count:
            raise GeomError("face-on unpack")
        if addr == 4:
            pts = list(struct.iter_unpack("<3f", d[:num * 12]))
        elif addr == 5:
            sizes = list(struct.iter_unpack("<2f", d[:num * 8]))
        else:
            cols = list(struct.iter_unpack("<4B", d[:num * 4]))


def object_streams(d, off: int) -> list[list[tuple]]:
    """Each object's geoms as (kind, material, offset of the chain, its size): kind 0 mesh, 1 sprites. off: the
    OBJ0 block's data."""
    at = off
    nobjs, colourref = struct.unpack_from("<ii", d, at)
    at += 8
    out = []
    for _ in range(nobjs):
        geoms = []
        nsub = struct.unpack_from("<i", d, at)[0]
        at += 16
        for _ in range(nsub):
            kind = struct.unpack_from("<i", d, at)[0]
            at += 4
            if kind == 0:
                count = struct.unpack_from("<i", d, at)[0]
                at += 4 + 12 + 12
                for _ in range(count):
                    skip, mtl = struct.unpack_from("<ii", d, at + 4)
                    at += 12 + skip
                    size = struct.unpack_from("<i", d, at)[0]
                    geoms.append((0, mtl, at + 4, size))
                    at += 4 + size
            else:
                count = struct.unpack_from("<i", d, at)[0]
                at += 4 + 8
                for _ in range(count):
                    mtl = struct.unpack_from("<i", d, at)[0]
                    at += 4 + 8
                    size = struct.unpack_from("<i", d, at)[0]
                    geoms.append((1, mtl, at + 4, size))
                    at += 4 + size
            at += 12 + 12 + 8
        if colourref == 1:
            n = struct.unpack_from("<i", d, at)[0]
            at += 16 + n
        out.append(geoms)
    return out


def object_spans(scene) -> list[tuple[int, int]]:
    """Where each object's record starts and ends in the file."""
    off, _ = scene.blocks[b"OBJ0"]
    d = scene.d
    nobjs, colourref = struct.unpack_from("<ii", d, off)
    at = off + 8
    out = []
    for _ in range(nobjs):
        start = at
        nsub = struct.unpack_from("<i", d, at)[0]
        at += 16
        for _ in range(nsub):
            kind, count = struct.unpack_from("<ii", d, at)
            at += 4
            if kind == 0:
                at += 28
                for _ in range(count):
                    skip = struct.unpack_from("<i", d, at + 4)[0]
                    at += 12 + skip
                    at += 4 + struct.unpack_from("<i", d, at)[0]
            else:
                at += 12
                for _ in range(count):
                    at += 12
                    at += 4 + struct.unpack_from("<i", d, at)[0]
            at += 32
        if colourref == 1:
            at += 16 + struct.unpack_from("<i", d, at)[0]
        out.append((start, at))
    return out


def ot_flags(scene) -> list[bool]:
    return [bool(get_field(scene.d, off, "ot")) for off in scene.material_offsets()]


def objects(scene) -> list[Object]:
    """Every object of the scene, decoded (empty without an OBJ0 block)."""
    if b"OBJ0" not in scene.blocks:
        return []
    return read_objset(bytes(scene.d), scene.blocks[b"OBJ0"][0], ot_flags(scene))


def object_kind(scene, objid: int) -> int:
    """0: an object of triangles, 1: of sprites."""
    start, end = object_spans(scene)[objid]
    return struct.unpack_from("<i", scene.d, start + 16)[0] if struct.unpack_from("<i", scene.d, start)[0] else 0


# Writing.

class Part:
    """One geom to write: a material and its triangles (or sprites).

    verts      (x, y, z, u, v, r, g, b, a, nx, ny, nz) in the game's space, colours 0..255 with 0x80 = 1.0, the
               normal words as Geom.normals gives them (all zero: no normals)
    tris       (a, b, c) indices into verts, in the game's winding
    sprites    a sprite object's: (x, y, z, w, h, r, g, b, a)
    uvrow      texcoords under STMOD 1 (the material's UV scroll row added); None: as the material scrolls
    faceon_type, radius   a sprite geom's
    coloured   False when the source had no vertex colours (keep_old / to_sprites then keep the old ones)
    """

    def __init__(self, mtl: int):
        self.mtl = mtl
        self.verts: list[tuple] = []
        self.tris: list[tuple[int, int, int]] = []
        self.index: dict[tuple, int] = {}
        self.coloured = True
        self.sprites: list[tuple] = []
        self.uvrow: bool | None = None
        self.faceon_type, self.radius = 0, 0.0

    def vertex(self, v: tuple) -> int:
        """The index of a vertex, added when it is new (equal vertices are shared)."""
        i = self.index.get(v)
        if i is None:
            i = self.index[v] = len(self.verts)
            self.verts.append(v)
        return i

    @classmethod
    def from_geom(cls, g: Geom) -> "Part":
        """A decoded geom as a part, every vertex and triangle as it is: written back unchanged it keeps its bytes."""
        p = cls(g.mtl)
        if g.sprites:
            p.sprites, p.faceon_type = list(g.sprites), g.faceon_type
            return p
        ids = [p.vertex(tuple(v[:9]) + tuple(n)) for v, n in zip(g.verts, g.normals)]
        p.tris = [(ids[a], ids[b], ids[c]) for a, b, c in g.tris]
        p.uvrow = g.uvrow
        return p


# Tri-strips as the VU code reads them (see the module docstring); the first two of every strip carry the flag.

def strips(tris: list[tuple[int, int, int]]) -> list[list[int]]:
    """The triangles as strips (each strip's own index parity giving the windings above), greedily."""
    by_edge: dict[tuple[int, int], list[int]] = {}
    tris = [t for t in tris if len(set(t)) == 3]
    for n, (a, b, c) in enumerate(tris):
        for e in ((a, b), (b, c), (c, a)):
            by_edge.setdefault(e, []).append(n)
    used = [False] * len(tris)

    def walk(s: list[int], mark: bool) -> list[int]:
        s = list(s)
        taken: set[int] = set()
        while True:
            i = len(s)
            edge = (s[i - 2], s[i - 1]) if i % 2 == 0 else (s[i - 1], s[i - 2])
            nxt = next((n for n in by_edge.get(edge, ()) if not used[n] and n not in taken), None)
            if nxt is None:
                break
            taken.add(nxt)
            s.append(next(v for v in tris[nxt] if v not in edge))
        if mark:
            for n in taken:
                used[n] = True
        return s

    out = []
    for n, (a, b, c) in enumerate(tris):
        if used[n]:
            continue
        used[n] = True
        best = max(((a, b, c), (b, c, a), (c, a, b)), key=lambda r: len(walk(list(r), False)))
        out.append(walk(list(best), True))
    return out


def strips_in_order(tris: list[tuple[int, int, int]]) -> list[list[int]]:
    """The triangles as strips without changing their order: a strip goes on while the next triangle continues it.
    The game's own triangles (read back from its strips) come out as the game's strips, drawn in the same order."""
    out: list[list[int]] = []
    for t in tris:
        if len(set(t)) < 3:
            continue
        if out:
            s = out[-1]
            i = len(s)
            edge = (s[i - 2], s[i - 1]) if i % 2 == 0 else (s[i - 1], s[i - 2])
            for r in (t, t[1:] + t[:1], t[2:] + t[:2]):
                if (r[0], r[1]) == edge if i % 2 == 0 else (r[2], r[0]) == edge:
                    s.append(r[2] if i % 2 == 0 else r[1])
                    break
            else:
                out.append(list(t))
            continue
        out.append(list(t))
    return out


def lay_out(tris: list[tuple[int, int, int]]) -> list[list[tuple[int, bool]]]:
    """The batches to send: the strips in the triangles' order, or reordered for longer strips when that sends fewer
    vertices."""
    kept = batches(strips_in_order(tris))
    joined = batches(strips(tris))
    return kept if sum(map(len, kept)) <= sum(map(len, joined)) else joined


def batches(strip_list: list[list[int]]) -> list[list[tuple[int, bool]]]:
    """The strips laid in batches of (vertex, ADC): a strip that goes on in the next batch starts again from its last
    two vertices, and a vertex repeated with the flag keeps every strip on its parity. A strip of an odd count of
    vertices that would need that vertex goes backwards instead: the same triangles, drawn on the other parity (the
    game's own models lay single triangles out so, 14 to a batch)."""
    out: list[list[tuple[int, bool]]] = [[]]
    for s in strip_list:
        flip = 0
        if len(s) % 2 and (len(out[-1]) & 1) and len(out[-1]) + len(s) <= MAX_BATCH:
            s, flip = s[::-1], 1
        i = 2
        while i < len(s):
            batch = out[-1]
            j = i - 2
            pad = (len(batch) - j + flip) & 1
            room = MAX_BATCH - len(batch) - pad - 2
            if room < 1:
                out.append([])
                continue
            take = min(room, len(s) - i)
            batch += [(s[j], True)] * pad + [(s[j], True), (s[j + 1], True)]
            batch += [(v, False) for v in s[i:i + take]]
            i += take
    return [b for b in out if b]


def vif_unpack(vn: int, vl: int, addr: int, num: int, flag: bool = True, usn: bool = False) -> bytes:
    cmd = 0x60 | vn << 2 | vl
    return struct.pack("<I", cmd << 24 | (num & 0xFF) << 16 | (FLAG if flag else 0) | (0x4000 if usn else 0) | addr)


def vif(cmd: int, imm: int = 0) -> bytes:
    return struct.pack("<I", cmd << 24 | imm)


def _q(x: float) -> int:
    """A texcoord or normal value in 4096ths, as a signed 16-bit value."""
    return max(-32768, min(32767, int(round(x * 4096))))


def encode(part: Part) -> bytes:
    """A mesh geom's DMA chain with V4-32 positions: one RET tag and the VIF stream it sends (texcoords under
    STMOD 1 when part.uvrow, so the material's UV scroll moves them; else STMOD 0)."""
    s = bytearray(vif(0x05, 0) + vif_unpack(3, 0, 0x56, 1, flag=False) + GIF_REGS)
    yz = any(v[10] or v[11] for v in part.verts)  # the normal's y and z: V4-16 texcoords, else V2-16 as the game
    for batch in lay_out(part.tris):
        n = len(batch)
        s += vif_unpack(3, 0, 0xD2, 1) + struct.pack("<I", 0x8000 | n) + GIFTAG_TAIL
        s += vif_unpack(3, 1, 2, 1) + struct.pack("<4h", 3 * n, 0, 0, 0)
        s += vif(0x01, 0x103) + vif_unpack(3, 0, 3, n)
        for vi, adc in batch:
            v = part.verts[vi]
            nx = struct.unpack("<I", struct.pack("<f", v[9]))[0] & 0xFFFF0000
            s += struct.pack("<3fI", v[0], v[1], v[2], nx | (0x8001 if adc else 0))
        s += vif(0x05, 1 if part.uvrow else 0) + vif_unpack(3 if yz else 1, 1, 4, n)
        for vi, _ in batch:
            v = part.verts[vi]
            s += struct.pack("<4h" if yz else "<2h", *(_q(x) for x in ((v[3], v[4], v[10], v[11]) if yz else v[3:5])))
        s += vif(0x05, 0) + vif_unpack(3, 2, 5, n, usn=True)
        for vi, _ in batch:
            s += bytes(max(0, min(255, int(c))) for c in part.verts[vi][5:9])
        s += vif(0x01, 0x101) + vif(0x14, MSCAL_TRI)
    s += bytes(-(len(s) + 8) % 16)  # NOPs to the last whole quadword
    qwc = (len(s) - 8) // 16
    return struct.pack("<II", qwc | 6 << 28, 0) + bytes(s)


def axis_grid(lo: float, hi: float) -> tuple[int, float, float]:
    """STMOD 1's compressed coordinate on one axis, as the game's V4-16 geoms have it: the row a float 2^e with
    0x8000 in its mantissa (so -32768..32767 added to its bits stays in [2^e, 2^(e+1))), the header's base what is
    taken off. (row bits, base, the step) for values from lo to hi."""
    span = max(hi - lo, 1e-30)
    e = max(-100, math.ceil(math.log2(span / 65535.0)) + 23)
    while 65535.0 * 2.0 ** (e - 23) < span:
        e += 1
    step = 2.0 ** (e - 23)
    row = struct.unpack("<I", struct.pack("<f", 2.0 ** e))[0] + 0x8000
    mid = (lo + hi) / 2
    base = struct.unpack("<f", struct.pack("<f", 2.0 ** e + 0x8000 * step - mid))[0]
    return row, base, step


def encode16(part: Part) -> bytes:
    """A mesh geom without normals and without the UV scroll row, as the game packs most such: positions V4-16 under
    STMOD 1 (STROW a row per axis, each batch's header the base taken off, the ADC flag in the fourth), texcoords
    V2-16 under STMOD 0, colours V4-8. 16 bytes a vertex instead of 28; positions on a grid of 1/65535 of the geom's
    size on each axis."""
    grid = [axis_grid(min(v[k] for v in part.verts), max(v[k] for v in part.verts)) for k in range(3)]
    row = [g[0] for g in grid] + [0]
    base = [struct.unpack("<I", struct.pack("<f", g[1]))[0] for g in grid]
    s = bytearray(vif(0x00) + vif(0x00) + vif(0x30) + struct.pack("<4I", *row))
    s += vif_unpack(3, 0, 0x56, 1, flag=False) + GIF_REGS
    for batch in lay_out(part.tris):
        n = len(batch)
        s += vif_unpack(3, 0, 0xD2, 1) + struct.pack("<I", 0x8000 | n) + GIFTAG_TAIL
        s += vif_unpack(3, 0, 2, 1) + struct.pack("<4I", 3 * n, *base)
        s += vif(0x01, 0x103) + vif(0x05, 1) + vif_unpack(3, 1, 3, n)
        for vi, adc in batch:
            v = part.verts[vi]
            c = []
            for k in range(3):
                r, b, step = grid[k]
                want = v[k] + b - f32(r - 0x8000)  # from the bottom of the row's binade
                c.append(max(-32768, min(32767, int(round(want / step)) - 0x8000)))
            s += struct.pack("<4h", *c, -32767 if adc else 0)
        s += vif(0x05, 0) + vif_unpack(1, 1, 4, n)
        for vi, _ in batch:
            s += struct.pack("<2h", *(_q(x) for x in part.verts[vi][3:5]))
        s += vif_unpack(3, 2, 5, n, usn=True)
        for vi, _ in batch:
            s += bytes(max(0, min(255, int(c))) for c in part.verts[vi][5:9])
        s += vif(0x01, 0x101) + vif(0x14, MSCAL_TRI)
    s += bytes(-(len(s) + 8) % 16)
    qwc = (len(s) - 8) // 16
    return struct.pack("<II", qwc | 6 << 28, 0) + bytes(s)


def compressible(part: Part) -> bool:
    """No normals to carry and no UV scroll row: the 16-bit positions lose nothing the game draws."""
    return not part.uvrow and all(v[9] == v[10] == v[11] == 0 for v in part.verts)


def nx_word(nx: float, adc: bool) -> int:
    """The position's fourth word: the normal's x (its upper half) with the ADC flags."""
    return struct.unpack("<I", struct.pack("<f", nx))[0] & 0xFFFF0000 | (0x8001 if adc else 0)


def encode_ot(part: Part) -> bytes:
    """An OT batch: its count, then each triangle as its DMA tag and three vertices (x, y, z, normal x / u, v, normal
    y, z as whole 4096ths / r, g, b, a as words), and a closing quadword, as the game's batches end."""
    out = bytearray(struct.pack("<I", len(part.tris)) + bytes(12))
    for t, tri in enumerate(part.tris):
        tag = list(OT_TAG)
        tag[1] += (t + 1) * 0xA0 & 0xFFFF
        out += struct.pack("<4I", *tag)
        for k, vi in enumerate(tri):
            v = part.verts[vi]
            out += struct.pack("<3fI", v[0], v[1], v[2], nx_word(v[9], k < 2))
            out += struct.pack("<4i", *(_q(x) for x in v[3:5]), *(int(round(x * 4096)) for x in v[10:12]))
            out += struct.pack("<4i", *(max(0, min(255, int(c))) for c in v[5:9]))
    return bytes(out) + bytes(16)


def encode_sprites(part: Part) -> bytes:
    """A face-on geom's DMA chain: batches of 20 (GIF tag, count, then under STCYCL 3,1 points, sizes, colours),
    each kicked at faceon's or facey's program."""
    ftype = 1 if part.faceon_type == 1 else 0
    s = bytearray(vif(0x00) + vif(0x00))
    if ftype == 1:  # facey's geoms start with the registers' unpack, as meshes do
        s += vif_unpack(3, 0, 0x56, 1, flag=False) + GIF_REGS
    for b in range(0, len(part.sprites), SPRITE_BATCH):
        chunk = part.sprites[b:b + SPRITE_BATCH]
        n = len(chunk)
        s += vif_unpack(3, 0, 0x00, 1) + struct.pack("<I", 0x8000 | n) + SPRITE_TAIL[ftype]
        s += vif_unpack(3, 1, 0x01, 1) + struct.pack("<4h", 3 * n, 0, 0, 0)
        s += vif(0x01, 0x103) + vif_unpack(2, 0, 4, n) + b"".join(struct.pack("<3f", *sp[:3]) for sp in chunk)
        s += vif_unpack(1, 0, 5, n) + b"".join(struct.pack("<2f", *sp[3:5]) for sp in chunk)
        s += vif_unpack(3, 2, 6, n, usn=True) + b"".join(bytes(max(0, min(255, int(c))) for c in sp[5:9])
                                                         for sp in chunk)
        s += vif(0x01, 0x101) + vif(0x14, SPRITE_MSCAL[ftype])
    s += bytes(-(len(s) + 8) % 16)
    qwc = (len(s) - 8) // 16
    return struct.pack("<II", qwc | 6 << 28, 0) + bytes(s)


def tri_set(verts, normals, tris, uvrow) -> tuple:
    """A geom's triangles by their corners (turned to start at the smallest), whatever their order."""
    out = []
    for tri in tris:
        cs = [tuple(verts[i][:9]) + tuple(normals[i]) for i in tri]
        k = cs.index(min(cs))
        out.append(tuple(cs[(k + r) % 3] for r in range(3)))
    return bool(uvrow), tuple(sorted(out))


def old_streams(scene, objid: int) -> dict:
    """The object's geoms as they are now, by what they draw: (material, what) -> the stream's bytes, so a geom
    that comes back the same is written as it was (the game's own packing, often smaller)."""
    out = {}
    mtls = scene.material_offsets()
    for kind, mtl, at, size in scene.object_streams()[objid]:
        data = bytes(scene.d[at:at + size])
        g = Geom(mtl)
        try:
            if kind == 1:
                sprites(g, data)
                out[(mtl, ("sprites", tuple(g.sprites)))] = data
                continue
            ot = 0 <= mtl < len(mtls) and get_field(scene.d, mtls[mtl], "ot")
            (otbatch if ot else decode)(g, data)
        except (GeomError, struct.error):
            continue
        out[(mtl, tri_set(g.verts, g.normals, g.tris, g.uvrow if not ot else False))] = data
    return out


def material_normals(scene) -> dict[int, bool]:
    """Whether the scene gives each material's vertices normals anywhere (V4-32 positions with a normal word):
    a material the game never gives normals to is drawn without them, so new geometry for it needs none."""
    out: dict[int, bool] = {}
    mtls = scene.material_offsets()
    for geoms in scene.object_streams():
        for kind, mtl, at, size in geoms:
            if kind or out.get(mtl) or not 0 <= mtl < len(mtls) or get_field(scene.d, mtls[mtl], "ot"):
                if kind == 0 and 0 <= mtl < len(mtls):
                    out.setdefault(mtl, True)
                continue
            try:
                s = chain(bytes(scene.d[at:at + size]))
            except GeomError:
                continue
            found = False
            p = 0
            while p + 4 <= len(s) and not found:
                w = struct.unpack_from("<I", s, p)[0]
                cmd = (w >> 24) & 0x7F
                p += 4
                if cmd >= 0x60:
                    vn, vl, addr = (cmd >> 2) & 3, cmd & 3, w & 0x3FF
                    num = (w >> 16) & 0xFF or 256
                    size_ = num * 2 if vl == 3 else num * (vn + 1) * (32 >> vl) // 8
                    if addr == 3 and vl == 0:
                        found = any(struct.unpack_from("<I", s, p + 16 * i + 12)[0] >> 16 for i in range(num))
                    p += (size_ + 3) & ~3
                    continue
                p += 4 if cmd == 0x20 else 16 if cmd in (0x30, 0x31) else 0
            out[mtl] = out.get(mtl, False) or found
    return out


def drop_normals(scene, parts: list[Part]) -> int:
    """Normals taken off the parts whose material the game never gives normals (so they pack in 16 bits as its own
    geoms of that material do). How many parts."""
    has = material_normals(scene)
    n = 0
    for p in parts:
        if p.tris and has.get(p.mtl) is False and any(v[9:12] != (0.0, 0.0, 0.0) for v in p.verts):
            verts = [v[:9] + (0.0, 0.0, 0.0) for v in p.verts]
            p.verts, p.index = [], {}
            remap = [p.vertex(v) for v in verts]
            p.tris = [(remap[a], remap[b], remap[c]) for a, b, c in p.tris]
            n += 1
    return n


def fit_uvs(part: Part) -> int:
    """Texcoords moved by whole repeats so they fit the game's +-8 (the texture repeats, so nothing shows); how many
    vertices are still outside and get clamped."""
    if not part.verts:
        return 0
    us = [v[3] for v in part.verts]
    vs = [v[4] for v in part.verts]
    du = math.floor((min(us) + max(us)) / 2)
    dv = math.floor((min(vs) + max(vs)) / 2)
    out = 0
    verts = []
    for v in part.verts:
        u, t = v[3] - du, v[4] - dv
        if abs(u) > UV_LIMIT or abs(t) > UV_LIMIT:
            out += 1
        verts.append(v[:3] + (u, t) + v[5:])
    part.verts = verts
    part.index = {v: i for i, v in reversed(list(enumerate(verts)))}
    return out


def _no_colourref(scene) -> None:
    off, _ = scene.blocks[b"OBJ0"]
    if struct.unpack_from("<i", scene.d, off + 4)[0] == 1:
        raise GeomError("this scene has per-triangle colour references (colourref 1), which cannot be rewritten")


def set_object(scene, objid: int, parts: list[Part]) -> dict:
    """The object's geoms replaced by parts (triangles for an object of triangles, OT batches where the material is
    drawn sorted; sprites for an object of sprites); its bounds, counts and every later alignment kept right.
    Returns what was written: geoms, tris, sprites, batches, verts (vertices sent) and kept (geoms kept as they
    were, when any)."""
    off, size = scene.blocks[b"OBJ0"]
    d = scene.d
    _no_colourref(scene)
    spans = object_spans(scene)
    if not 0 <= objid < len(spans):
        raise GeomError(f"object {objid} of {len(spans)}")
    start, end = spans[objid]
    nsub = struct.unpack_from("<i", d, start)[0]
    head = struct.unpack_from("<3i", d, start + 4)
    kind = struct.unpack_from("<i", d, start + 16)[0] if nsub else 0
    tail = struct.unpack_from("<2i", d, end - 8) if nsub else (0, 0)
    mtls = scene.material_offsets()
    for p in parts:
        if not 0 <= p.mtl < len(mtls):
            raise GeomError(f"material {p.mtl} of {len(mtls)}")
    info = {"geoms": 0, "tris": 0, "sprites": 0, "batches": 0, "verts": 0}
    if kind == 1:
        parts = [p for p in parts if p.sprites]
        if not parts:
            raise GeomError("no sprites to write (an object of sprites takes sprites)")
        sub = struct.unpack_from("<2i", d, start + 24)
        kept = old_streams(scene, objid) if nsub else {}
        # The game's bounds reach past the points by the sprites' size: the old object's reach kept.
        old_min, old_max = struct.unpack_from("<3f", d, end - 32), struct.unpack_from("<3f", d, end - 20)
        pts_old = [sp for g in objects(scene)[objid].geoms for sp in g.sprites]
        below = [min(sp[k] for sp in pts_old) - old_min[k] if pts_old else 0.0 for k in range(3)]
        above = [old_max[k] - max(sp[k] for sp in pts_old) if pts_old else 0.0 for k in range(3)]
        streams = [kept.get((p.mtl, ("sprites", tuple(p.sprites)))) or encode_sprites(p) for p in parts]
        pts = [sp[:3] for p in parts for sp in p.sprites]
        mn = tuple(min(v[k] for v in pts) - below[k] for k in range(3))
        mx = tuple(max(v[k] for v in pts) + above[k] for k in range(3))

        def record(extra_pad: int) -> bytes:
            rec = bytearray(struct.pack("<4i", 1, *head) + struct.pack("<ii2i", 1, len(parts), *sub))
            for k, (p, stream) in enumerate(zip(parts, streams)):
                if k == len(parts) - 1:
                    stream += bytes(extra_pad)
                rec += struct.pack("<iifi", p.mtl, p.faceon_type, p.radius, len(stream)) + stream
            rec += struct.pack("<3f3f2i", *mn, *mx, *tail)
            return bytes(rec)
        info.update(geoms=len(parts), sprites=len(pts),
                    batches=sum(-(-len(p.sprites) // SPRITE_BATCH) for p in parts))
    else:
        parts = [p for p in parts if p.tris]
        if not parts:
            raise GeomError("no triangles to write (an object of triangles takes triangles)")
        origin, extra = (0.0, 0.0, 0.0), (0, 0)
        if nsub:
            origin = struct.unpack_from("<3f", d, start + 24)
            extra = struct.unpack_from("<2i", d, start + 40)
        geoms = []  # (material, stream)
        kept = old_streams(scene, objid) if nsub else {}
        for p in parts:
            ot = get_field(d, mtls[p.mtl], "ot")
            if not ot and p.uvrow is None:  # new: the scroll row only where the material scrolls
                p.uvrow = bool(get_field(d, mtls[p.mtl], "umode") or get_field(d, mtls[p.mtl], "vmode"))
            same = kept.get((p.mtl, tri_set(p.verts, [v[9:12] for v in p.verts], p.tris, p.uvrow and not ot)))
            if same is not None and len(p.tris) <= (OT_MAX if ot else 1 << 30):
                geoms.append((p.mtl, same))
                info["kept"] = info.get("kept", 0) + 1
                info["verts"] += 3 * len(p.tris) if ot else sum(map(len, lay_out(p.tris)))
                continue
            if ot:
                for b in range(0, len(p.tris), OT_MAX):  # one batch sorted whole
                    q = Part(p.mtl)
                    q.verts, q.tris = p.verts, p.tris[b:b + OT_MAX]
                    geoms.append((p.mtl, encode_ot(q)))
                    info["batches"] += 1
                    info["verts"] += 3 * len(q.tris)
            else:
                geoms.append((p.mtl, encode16(p) if compressible(p) else encode(p)))
                laid = lay_out(p.tris)
                info["batches"] += len(laid)
                info["verts"] += sum(len(b) for b in laid)
        tricount = sum(len(p.tris) for p in parts)
        pts = [v[:3] for p in parts for v in p.verts]
        mn = tuple(min(v[k] for v in pts) for k in range(3))
        mx = tuple(max(v[k] for v in pts) for k in range(3))

        def record(extra_pad: int) -> bytes:
            rec = bytearray(struct.pack("<4i", 1, *head))
            rec += struct.pack("<ii3f3i", 0, len(geoms), *origin, tricount, *extra)
            for k, (mtl, stream) in enumerate(geoms):
                if k == len(geoms) - 1:
                    stream += bytes(extra_pad)
                skip = -(start + len(rec) + 16) % 128  # the stream on a 128-byte line, as the game puts them
                rec += struct.pack("<3i", 0, skip, mtl) + bytes(skip) + struct.pack("<i", len(stream)) + stream
            rec += struct.pack("<3f3f2i", *mn, *mx, *tail)
            return bytes(rec)
        info.update(geoms=len(geoms), tris=tricount)

    rec = record(0)
    grow = len(rec) - (end - start)
    if grow % 16:
        raise GeomError("the object's record does not end on 16 bytes")
    rec = record(-grow % 128)
    body = bytes(d[off:start]) + rec + bytes(d[end:off + size])
    scene.set_block(b"OBJ0", body)
    return info


def add_object(scene, parts: list[Part]) -> tuple[int, dict]:
    """A new object of triangles after the others, made of parts (set_object on an empty record). Its number and
    what was written."""
    if not any(p.tris for p in parts):
        raise GeomError("no triangles to write")
    off, size = scene.blocks[b"OBJ0"]
    d = scene.d
    _no_colourref(scene)
    spans = object_spans(scene)
    end = spans[-1][1] if spans else off + 8
    empty = struct.pack("<4i", 1, 0, 0, 0) + struct.pack("<ii3f3i", 0, 0, 0, 0, 0, 0, 0, 0) + bytes(24 + 8)
    body = bytearray(d[off:off + size])
    struct.pack_into("<i", body, 0, len(spans) + 1)
    body[end - off:end - off] = empty
    scene.set_block(b"OBJ0", bytes(body))
    objid = len(spans)
    return objid, set_object(scene, objid, parts)


def sprite_half(sp: tuple, ftype: int) -> tuple[float, float]:
    """A sprite's half width and height in the world (a faceon's as a viewer draws it: SPRITE_X, SPRITE_Y)."""
    if ftype == 1:
        return abs(sp[3]), abs(sp[4])
    return abs(sp[3]) * SPRITE_X, abs(sp[4]) * SPRITE_Y


def to_sprites(parts: list[Part], old_geoms: list) -> list[Part]:
    """Triangles made sprites again (a sprite shown as a small quad standing where it is): each piece (triangles
    that share corners) one sprite, at its middle, as wide and tall as it is, coloured as its corners. A piece
    still where an old sprite was, as large, gives that sprite back exactly (its size's units and sign, its colour
    beyond full). old_geoms: the object's decoded geoms."""
    olds = [g for g in old_geoms if g.sprites]
    by_mtl = {g.mtl: g for g in olds}
    old_at: dict = {}
    for g in olds:
        for sp in g.sprites:
            old_at.setdefault(tuple(round(x, 3) for x in sp[:3]), []).append((g.faceon_type, sp))
    out = []
    for p in parts:
        like = by_mtl.get(p.mtl) or (olds[0] if olds else None)
        q = Part(p.mtl)
        q.faceon_type = like.faceon_type if like else 0
        sign = -1.0 if like and like.sprites and like.sprites[0][3] < 0 else 1.0
        # pieces: corners joined through the triangles (a corner is its place: texcoords may split it)
        parent = list(range(len(p.verts)))
        place: dict[tuple, int] = {}

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        for i, v in enumerate(p.verts):
            k = tuple(round(x, 5) for x in v[:3])
            if k in place:
                parent[find(i)] = find(place[k])
            else:
                place[k] = i
        for a, b, c in p.tris:
            parent[find(b)] = find(a)
            parent[find(c)] = find(a)
        pieces: dict[int, list[int]] = {}
        for a, b, c in p.tris:
            for i in (a, b, c):
                pieces.setdefault(find(i), []).append(i)
        for corners in pieces.values():
            vs = [p.verts[i] for i in set(corners)]
            lo = [min(v[k] for v in vs) for k in range(3)]
            hi = [max(v[k] for v in vs) for k in range(3)]
            mid = tuple((lo[k] + hi[k]) / 2 for k in range(3))
            hx, hy = (hi[0] - lo[0]) / 2, (hi[1] - lo[1]) / 2
            col = tuple(int(round(sum(v[5 + c] for v in vs) / len(vs))) for c in range(4))
            sp = None
            for ftype, o in old_at.get(tuple(round(x, 3) for x in mid), ()):
                ox, oy = sprite_half(o, ftype)
                if abs(ox - hx) <= 1e-3 * max(1.0, ox) and abs(oy - hy) <= 1e-3 * max(1.0, oy):
                    keep = o[5:9] if all(abs((min(255, c * 2) + 1) // 2 - x) <= 1 for c, x in zip(o[5:8], col)) \
                        or not p.coloured else col
                    sp = o[:5] + tuple(keep)
                    break
            if sp is None:  # moved or new: an old sprite's size and colour where they are the same
                if q.faceon_type == 1:
                    w, h = sign * hx, sign * hy
                else:
                    w, h = sign * hx / SPRITE_X, sign * hy / SPRITE_Y
                for ftype, o in (x for got in old_at.values() for x in got):
                    ox, oy = sprite_half(o, ftype)
                    if ftype == q.faceon_type and abs(ox - hx) <= 1e-3 * max(1.0, ox) and \
                            abs(oy - hy) <= 1e-3 * max(1.0, oy):
                        w, h = o[3:5]
                        break
                for ftype, o in (x for got in old_at.values() for x in got):
                    if p.coloured and all(abs((min(255, c * 2) + 1) // 2 - x) <= 1 for c, x in zip(o[5:8], col)):
                        col = tuple(o[5:9])
                        break
                sp = mid + (w, h) + col
            q.sprites.append(sp)
        out.append(q)
    return out


def keep_old(parts: list[Part], old_geoms: list) -> int:
    """What an exchange format cannot carry given back to the vertices still where they were (same place and
    texcoords, to 3 decimals): colours brighter than full and alpha, where the colour is still the one exported
    (colours exported doubled may come back a step off), and the game's normal words, where the normal was not
    turned (or never was a unit normal). old_geoms: the object's decoded geoms. The parts take the old geoms' uvrow
    when theirs is None. How many vertices took something back."""
    for p in parts:
        same = [g.uvrow for g in old_geoms if g.mtl == p.mtl and g.verts]
        if same and p.uvrow is None:
            p.uvrow = max(set(same), key=same.count)
    old: dict = {}
    for g in old_geoms:
        for v, nw in zip(g.verts, g.normals):
            old.setdefault(tuple(round(x, 3) for x in v[:5]), []).append((tuple(v[5:9]), tuple(nw)))
    n = 0
    for p in parts:
        verts = []
        for v in p.verts:
            got = old.get(tuple(round(x, 3) for x in v[:5]), ())
            new = v
            for col, nw in got:
                if not p.coloured or all(abs((min(255, c * 2) + 1) // 2 - x) <= 1 for c, x in zip(col[:3], v[5:8])):
                    new = new[:5] + col + new[9:]
                    break
            for col, nw in got:
                length = math.sqrt(sum(x * x for x in nw))
                if not 0.9 <= length <= 1.1 or sum(a * b for a, b in zip(nw, v[9:12])) / length > 0.999:
                    new = new[:9] + nw
                    break
            n += new != v
            verts.append(new)
        # Vertices made the same again are one again (the strips grow longer).
        p.verts, p.index = [], {}
        remap = [p.vertex(v) for v in verts]
        p.tris = [(remap[a], remap[b], remap[c]) for a, b, c in p.tris]
    return n


def unit(v) -> tuple:
    n = math.sqrt(sum(x * x for x in v))
    return tuple(x / n for x in v) if n > 1e-12 else (0.0, 1.0, 0.0)


def face_normals(pos: list, tris: list) -> list:
    """Smooth vertex normals from the triangles (the area-weighted sum of each corner's faces; counter-clockwise
    faces the front)."""
    acc = [[0.0, 0.0, 0.0] for _ in pos]
    for a, b, c in tris:
        u = [pos[b][k] - pos[a][k] for k in range(3)]
        w = [pos[c][k] - pos[a][k] for k in range(3)]
        n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
        for i in (a, b, c):
            for k in range(3):
                acc[i][k] += n[k]
    return [unit(n) for n in acc]
