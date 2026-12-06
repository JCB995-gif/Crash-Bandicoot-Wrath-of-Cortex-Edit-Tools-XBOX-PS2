"""Character models (.ghg): read, decoded, and written back byte for byte.

    python -m crashwoc_ps2.formats.ghg FILE   # what the model holds (FILE may be RNC-packed)

Header (0x90 bytes, i32 each; pointers are file offsets, 0 for none)
------
    0x00 file size          0x04 version (0)         0x08 texture count       0x0C texture pointer table
    0x10 material count     0x14 material table      0x18 joint count         0x1C joints
    0x20 T (bind) matrices  0x24 inverse bind (INV_WT)                        0x28 joint slot count
    0x2C joint slots        0x30 string table        0x34 string table size   0x38 locator slot count
    0x3C locator slots      0x40 locator count       0x44 locators            0x48 layer count
    0x4C layers             0x50 shadow shapes       0x54 bounds: f32 sphere (2), box (6), cylinder (3)
    0x80 collision spheres  0x84 f32 scale           0x88 texture animation count  0x8C texture animations

Records
-------
    texture     a native texture record (textures.py), 16-aligned, at its pointer
    material    0x1D0 bytes (materials.py); its tid is the texture's number + 1, 0 for none
    joint       0x60: f32[16] orient, f32[3] pivot, char* name, i8 parent (-1: the root), u8 flags, 14 bytes
    T, INV_WT   f32[16] per joint: the bind pose to the parent, and the inverse of the joint's bind in the model
    slots       a byte per role the game looks up (a hand, the head, ...): a joint (or locator) number, 0xFF none
    locator     0x50: f32[16] matrix, char* name, u8 joint (0xFF: none), 11 bytes
    layer       0x14: char* name, gobj** rigid (a chain per joint, or 0), gobj* skin, gobj** blend rigid,
                gobj* blend skin
    gobj        0x5C: ..., 0x0C geom*, bounds, 0x4C next gobj
    geom        0x10: next geom*, i32 material, rigid DMA*, skin DMA*

A rigid geom's DMA is a scene's (geometry.py), in its joint's space. A skin geom's DMA is a list of tags: per group
of up to 8 joints a CNT, then one REF per joint (the joint's number in the REF's address bits 6..13, its matrix slot
in the VIF code's address - 0x18), then a CALL per batch, and RET at the end. A batch is unpacked to VU memory:

    0x02          the header: the vertex count * 4
    0x03 + 4*i    vertex i: f32 x, y, z, nx (its low byte: 1 + an earlier vertex it repeats, 0 none)
    0x04 + 4*i    f32 u, v, ny, nz; low 3 bits: u the normal's matrix slot, v the count of weights in the first
                  quadword, ny in the second, nz non-zero to start a new strip (ADC)
    0x05 + 4*i..  the weights, a float each, its low 3 bits the matrix slot
    0xD2          the GIF tag (NLOOP = the count)
    MSCAL 0x302   draws it; MSCAL 0x0C first applies a blend shape's deltas (unpacked to 0x38: i32 shape,
                  i32 0x3A + count, then per delta f32 dx, dy, dz and 3 + 4 * the vertex)

Strips are drawn as in a scene: vertex i >= 2 without ADC makes (i-2, i-1, i), (i-2, i, i-1) when i is odd.

Shadow shapes, texture animations and collision spheres are kept as records (written back as they were).

Writing
-------
read() and write() go between the file and its records (Ghg); a file read and written back is the same bytes.
parts() decodes a layer's geoms; set_layer() puts parts (changed, new or as read) back in a layer. A part that still
draws what its source geom drew keeps the source's bytes; another is encoded: encode_rigid (geometry.py's encoder)
or encode_skin, which groups the triangles by the joints they use (8 at most a group: the matrix slots) and lays
each group out as strips in batches of 42 vertices, a vertex repeated in a batch sent as the 8-byte repeat. A gobj
that keeps the same geoms keeps its record; another gets the bounds of its parts.
"""
from __future__ import annotations

import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import geometry, rnc
from .materials import material_values

HEADER = 0x90
MTL, JOINT, MTX, LOCATOR, LAYER, GOBJ, GEOM = 0x1D0, 0x60, 0x40, 0x50, 0x14, 0x5C, 0x10
TEXANIM, SHADOW, SHADOW_MESH, ELLIPSOID, CYLINDER, COLLIDE_SPHERE = 0x20, 0x10, 8, 0x30, 0x40, 0x14
NONE = 0xFF
MAX_JOINTS = 127   # a joint's parent is a signed byte

H_SIZE, H_VERSION, H_NUMTID, H_TIDS, H_NUMMTL, H_MTLS = 0x00, 0x04, 0x08, 0x0C, 0x10, 0x14
H_NJOINTS, H_JOINTS, H_T, H_INVWT, H_NJSLOTS, H_JSLOTS = 0x18, 0x1C, 0x20, 0x24, 0x28, 0x2C
H_STRTAB, H_STRSIZE, H_NLSLOTS, H_LSLOTS, H_NLOCS, H_LOCS = 0x30, 0x34, 0x38, 0x3C, 0x40, 0x44
H_NLAYERS, H_LAYERS, H_SHADOW, H_BOUNDS, H_COLLIDE, H_SCALE = 0x48, 0x4C, 0x50, 0x54, 0x80, 0x84
H_NTEXANIMS, H_TEXANIMS = 0x88, 0x8C


class GhgError(ValueError):
    pass


def _i32(d, o: int) -> int:
    return struct.unpack_from("<i", d, o)[0]


def _u32(d, o: int) -> int:
    return struct.unpack_from("<I", d, o)[0]


def _f32(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", bits & 0xFFFFFFFF))[0]


def align(n: int, a: int) -> int:
    return (n + a - 1) & ~(a - 1)


# --- The container ---------------------------------------------------------------------------------------------------

@dataclass
class Geom:
    mtl: int
    dma: bytes | None = None       # rigid
    skin: bytes | None = None      # skinned


@dataclass
class Gobj:
    head: bytes                    # 0x5C bytes, its pointers (geom 0x0C, next 0x4C) zeroed
    geoms: list[Geom] = field(default_factory=list)


@dataclass
class Layer:
    name: str | None = None
    rigid: list[list[Gobj]] | None = None          # a chain per joint
    blend_rigid: list[list[Gobj]] | None = None
    skin: list[Gobj] = field(default_factory=list)
    blend_skin: list[Gobj] = field(default_factory=list)


@dataclass
class TexAnim:
    rec: bytes                     # 0x20 bytes, its pointers zeroed (its frame count is written from frames)
    mtl: int
    name: int                      # string table offsets
    script: int
    frames: list[int]              # texture numbers


@dataclass
class Shadow:
    rec: bytes                     # 0x10: ellipsoids*, cylinders*, meshes*, u8 counts (3), u8 joint (0xFF ends)
    ellipsoids: bytes = b""
    cylinders: bytes = b""
    meshes: list[tuple[bytes, bytes, bytes]] = field(default_factory=list)  # (record, normals, vertices)


@dataclass
class Ghg:
    version: int = 0
    scale: bytes = struct.pack("<f", 1.0)
    textures: list[bytes] = field(default_factory=list)   # native texture records
    materials: list[bytes] = field(default_factory=list)  # 0x1D0 each
    strings: bytes = b"\0"
    joints: list[bytes] = field(default_factory=list)     # 0x60 each, name = string offset or -1
    t: bytes = b""
    inv_wt: bytes = b""
    joint_slots: bytes = b""
    locator_slots: bytes = b""
    locators: list[bytes] = field(default_factory=list)   # 0x50 each, name = string offset or -1
    layers: list[Layer] = field(default_factory=list)
    bounds: bytes = bytes(H_COLLIDE - H_BOUNDS)
    collide: tuple[bytes, list[tuple[bytes, bytes]]] | None = None
    texanims: list[TexAnim] = field(default_factory=list)
    shadows: list[Shadow] = field(default_factory=list)
    shadow_end: bytes = b""

    def string(self, off: int) -> str:
        if off < 0 or off >= len(self.strings):
            return ""
        return self.strings[off:self.strings.index(b"\0", off)].decode("latin-1")


class _Blobs:
    """A blob runs to the next thing's start: the game's writer leaves no gap but alignment."""

    def __init__(self, d: bytes):
        self.d, self.starts = d, {len(d)}

    def mark(self, o: int) -> int:
        if o:
            self.starts.add(o)
        return o

    def blob(self, o: int) -> bytes:
        return self.d[o:min(s for s in self.starts if s > o)]


def _chain(b: _Blobs, off: int, later: list) -> list[Gobj]:
    out, seen = [], set()
    while off:
        if off in seen or off + GOBJ > len(b.d):
            raise GhgError(f"gobj chain at {off:#x}")
        seen.add(off)
        head = bytearray(b.d[off:off + GOBJ])
        struct.pack_into("<i", head, 0x0C, 0)
        struct.pack_into("<i", head, 0x4C, 0)
        g = Gobj(bytes(head))
        b.mark(off)
        geom = _i32(b.d, off + 0x0C)
        while geom:
            nxt, mtl, dma, skin = struct.unpack_from("<4i", b.d, geom)
            b.mark(geom)
            item = Geom(mtl)
            for key, at in (("dma", dma), ("skin", skin)):
                if at:
                    b.mark(at)
                    later.append((item, key, at))
            g.geoms.append(item)
            geom = nxt
        out.append(g)
        off = _i32(b.d, off + 0x4C)
    return out


def read(data: bytes) -> Ghg:
    """A model's records (data may be RNC-packed)."""
    d = rnc.unpack(data) if rnc.is_rnc(data) else bytes(data)
    if len(d) < HEADER or _i32(d, H_SIZE) != len(d):
        raise GhgError("not a .ghg: the header's size is not the file's")
    try:
        return _read(d)
    except (struct.error, IndexError, ValueError) as e:
        raise GhgError(f"not a .ghg the game reads: {e}") from None


def _read(d: bytes) -> Ghg:
    b = _Blobs(d)
    h = lambda o: _i32(d, o)  # noqa: E731
    g = Ghg(version=h(H_VERSION), scale=d[H_SCALE:H_SCALE + 4], bounds=d[H_BOUNDS:H_COLLIDE])
    tex = [b.mark(_i32(d, h(H_TIDS) + 4 * i)) for i in range(h(H_NUMTID))]
    strtab = b.mark(h(H_STRTAB))
    g.strings = d[strtab:strtab + h(H_STRSIZE)]
    for o in (H_MTLS, H_JOINTS, H_T, H_INVWT, H_JSLOTS, H_LSLOTS, H_LOCS, H_LAYERS, H_SHADOW, H_COLLIDE,
              H_TEXANIMS):
        b.mark(h(o))
    g.materials = [d[o:o + MTL] for o in (b.mark(_i32(d, h(H_MTLS) + 4 * i)) for i in range(h(H_NUMMTL)))]

    def named(rec: bytes, at: int) -> bytes:
        name = _i32(rec, at)
        return rec[:at] + struct.pack("<i", name - strtab if name else -1) + rec[at + 4:]

    nj = h(H_NJOINTS)
    if not 0 <= nj <= 255:
        raise GhgError(f"{nj} joints")
    g.joints = [named(d[h(H_JOINTS) + j * JOINT:h(H_JOINTS) + (j + 1) * JOINT], 0x4C) for j in range(nj)]
    g.t = d[h(H_T):h(H_T) + nj * MTX]
    g.inv_wt = d[h(H_INVWT):h(H_INVWT) + nj * MTX]
    g.joint_slots = d[h(H_JSLOTS):h(H_JSLOTS) + h(H_NJSLOTS)]
    if h(H_NLSLOTS):
        g.locator_slots = d[h(H_LSLOTS):h(H_LSLOTS) + h(H_NLSLOTS)]
    g.locators = [named(d[h(H_LOCS) + i * LOCATOR:h(H_LOCS) + (i + 1) * LOCATOR], 0x40) for i in range(h(H_NLOCS))]

    later: list = []
    for i in range(h(H_NLAYERS)):
        name, rigid, skin, blend, bskin = struct.unpack_from("<5i", d, h(H_LAYERS) + i * LAYER)
        layer = Layer(d[b.mark(name):d.index(b"\0", name)].decode("latin-1") if name else None)
        if rigid:
            layer.rigid = [_chain(b, _i32(d, b.mark(rigid) + 4 * j), later) for j in range(nj)]
        if blend:
            layer.blend_rigid = [_chain(b, _i32(d, b.mark(blend) + 4 * j), later) for j in range(nj)]
        layer.skin = _chain(b, skin, later)
        layer.blend_skin = _chain(b, bskin, later)
        g.layers.append(layer)

    if h(H_COLLIDE):
        head = d[h(H_COLLIDE):h(H_COLLIDE) + 8]
        n, entries = struct.unpack_from("<Ii", head)
        b.mark(entries)
        items = []
        for i in range(n):
            e = d[entries + 8 * i:entries + 8 * i + 8]
            kind, at = struct.unpack_from("<ii", e)
            b.mark(at)
            items.append((e, d[at:at + COLLIDE_SPHERE] if kind == 1 else b""))
        g.collide = (head, items)

    for i in range(h(H_NTEXANIMS)):
        at = h(H_TEXANIMS) + i * TEXANIM
        rec = bytearray(d[at:at + TEXANIM])
        frames, count = _i32(rec, 0x08), struct.unpack_from("<h", rec, 0x0C)[0]
        t = TexAnim(b"", _i32(rec, 0x10), _i32(rec, 0x18) - strtab, _i32(rec, 0x1C) - strtab,
                    list(struct.unpack_from(f"<{count}h", d, frames)))
        for o in (0x08, 0x10, 0x18, 0x1C):
            struct.pack_into("<i", rec, o, 0)
        t.rec = bytes(rec)
        g.texanims.append(t)

    if h(H_SHADOW):
        at = h(H_SHADOW)
        while d[at + 0xF] != NONE:
            rec = d[at:at + SHADOW]
            s = Shadow(rec)
            ne, nc, nm = rec[0xC], rec[0xD], rec[0xE]
            ell, cyl, meshes = struct.unpack_from("<3i", rec)
            s.ellipsoids = d[ell:ell + ne * ELLIPSOID] if ne else b""
            s.cylinders = d[cyl:cyl + nc * CYLINDER] if nc else b""
            for m in range(nm):
                mrec = d[meshes + m * SHADOW_MESH:meshes + (m + 1) * SHADOW_MESH]
                s.meshes.append((mrec, *struct.unpack_from("<ii", mrec)))
            g.shadows.append(s)
            at += SHADOW
        g.shadow_end = d[at:at + SHADOW]
        for s in g.shadows:  # the counts run back to back: each to the next one's start
            for m in s.meshes:
                b.mark(m[1])
                b.mark(m[2])
        for s in g.shadows:
            s.meshes = [(mrec, b.blob(n), b.blob(v)) for mrec, n, v in s.meshes]

    g.textures = [b.blob(o) for o in tex]
    for item, key, at in later:
        setattr(item, key, b.blob(at))
    return g


class _Out:
    def __init__(self):
        self.b = bytearray(HEADER)

    @property
    def at(self) -> int:
        return len(self.b)

    def align(self, a: int) -> int:
        self.b += bytes(align(self.at, a) - self.at)
        return self.at

    def put(self, data: bytes) -> int:
        at = self.at
        self.b += data
        return at

    def i32(self, at: int, v: int) -> None:
        struct.pack_into("<i", self.b, at, v)


def _put_chain(w: _Out, chain: list[Gobj]) -> int:
    first, last = 0, None
    for g in chain:
        at = w.align(4)
        if last is None:
            first = at
        else:
            w.i32(last + 0x4C, at)
        w.put(g.head)
        w.i32(at + 0x10, 0)
        last_geom = None
        for geom in g.geoms:
            og = w.align(4)
            w.i32(at + 0x0C if last_geom is None else last_geom, og)
            w.put(struct.pack("<4i", 0, geom.mtl, 0, 0))
            if geom.dma is not None:
                w.i32(og + 8, w.align(16))
                w.put(geom.dma)
            if geom.skin is not None:
                w.i32(og + 12, w.align(16))
                w.put(geom.skin)
            last_geom = og
        last = at
    return first


def write(g: Ghg) -> bytes:
    """The records laid out as the game's own models are: a model read and written back is the same bytes."""
    w = _Out()
    w.i32(H_VERSION, g.version)
    w.b[H_SCALE:H_SCALE + 4] = g.scale
    w.i32(H_NUMTID, len(g.textures))
    if g.textures:
        table = w.put(bytes(4 * len(g.textures)))
        w.i32(H_TIDS, table)
        for i, t in enumerate(g.textures):
            w.i32(table + 4 * i, w.align(16))
            w.put(t)
    table = w.align(4)
    w.i32(H_NUMMTL, len(g.materials))
    w.i32(H_MTLS, table)
    w.put(bytes(4 * len(g.materials)))
    for i, m in enumerate(g.materials):
        w.i32(table + 4 * i, w.align(16))
        w.put(m)
    strtab = w.put(g.strings)
    w.i32(H_STRTAB, strtab)
    w.i32(H_STRSIZE, len(g.strings))

    def named(rec: bytes, at: int) -> bytes:
        name = _i32(rec, at)
        return rec[:at] + struct.pack("<i", name + strtab if name >= 0 else 0) + rec[at + 4:]

    w.i32(H_NJOINTS, len(g.joints))
    w.i32(H_JOINTS, w.align(16))
    for j in g.joints:
        w.put(named(j, 0x4C))
    w.i32(H_T, w.align(16))
    w.put(g.t)
    w.i32(H_INVWT, w.align(16))
    w.put(g.inv_wt)
    w.i32(H_NJSLOTS, len(g.joint_slots))
    w.i32(H_JSLOTS, w.put(g.joint_slots))
    if g.locator_slots:
        w.i32(H_NLSLOTS, len(g.locator_slots))
        w.i32(H_LSLOTS, w.put(g.locator_slots))
    if g.locators:
        w.i32(H_NLOCS, len(g.locators))
        w.i32(H_LOCS, w.align(16))
        for p in g.locators:
            w.put(named(p, 0x40))

    layers = w.align(4)
    w.i32(H_NLAYERS, len(g.layers))
    w.i32(H_LAYERS, layers)
    w.put(bytes(LAYER * len(g.layers)))
    for i, layer in enumerate(g.layers):
        rec = layers + i * LAYER
        if layer.name is not None:
            w.i32(rec, w.put(layer.name.encode("latin-1") + b"\0"))
        for slot, chains in ((4, layer.rigid), (12, layer.blend_rigid)):
            if chains is not None:
                table = w.align(4)
                w.i32(rec + slot, table)
                w.put(bytes(4 * len(g.joints)))
                for j, chain in enumerate(chains):
                    w.i32(table + 4 * j, _put_chain(w, chain))
        w.i32(rec + 8, _put_chain(w, layer.skin))
        w.i32(rec + 16, _put_chain(w, layer.blend_skin))

    w.b[H_BOUNDS:H_COLLIDE] = g.bounds
    if g.collide:
        head, items = g.collide
        at = w.align(4)
        w.i32(H_COLLIDE, at)
        w.put(head)
        entries = w.put(b"".join(e for e, _ in items))
        w.i32(at + 4, entries)
        w.align(4)
        for i, (_, data) in enumerate(items):
            w.i32(entries + 8 * i + 4, w.put(data))

    w.i32(H_NTEXANIMS, len(g.texanims))
    if g.texanims:
        anims = w.align(16)
        w.i32(H_TEXANIMS, anims)
        w.put(b"".join(a.rec for a in g.texanims))
        for i, a in enumerate(g.texanims):
            rec = anims + i * TEXANIM
            w.i32(rec + 0x08, w.at)
            struct.pack_into("<h", w.b, rec + 0x0C, len(a.frames))
            w.i32(rec + 0x10, a.mtl)
            w.i32(rec + 0x18, a.name + strtab)
            w.i32(rec + 0x1C, a.script + strtab)
            w.put(struct.pack(f"<{len(a.frames)}h", *a.frames))

    if g.shadows:
        out = w.align(16)
        w.i32(H_SHADOW, out)
        w.put(b"".join(s.rec for s in g.shadows) + g.shadow_end)
        ell = w.align(16) if any(s.ellipsoids for s in g.shadows) else 0
        w.put(b"".join(s.ellipsoids for s in g.shadows))
        cyl = w.align(16) if any(s.cylinders for s in g.shadows) else 0
        w.put(b"".join(s.cylinders for s in g.shadows))
        meshes = w.align(16) if any(s.meshes for s in g.shadows) else 0
        w.put(b"".join(m[0] for s in g.shadows for m in s.meshes))
        if any(m[1] or m[2] for s in g.shadows for m in s.meshes):
            w.align(16)
        for i, s in enumerate(g.shadows):
            rec = out + i * SHADOW
            if s.ellipsoids:
                w.i32(rec, ell)
                ell += len(s.ellipsoids)
            if s.cylinders:
                w.i32(rec + 4, cyl)
                cyl += len(s.cylinders)
            if s.meshes:
                w.i32(rec + 8, meshes)
                for _, normals, verts in s.meshes:
                    w.i32(meshes, w.put(normals))
                    w.i32(meshes + 4, w.put(verts))
                    meshes += SHADOW_MESH

    w.i32(H_SIZE, w.at)
    return bytes(w.b)


# --- The decoded model -----------------------------------------------------------------------------------------------

@dataclass
class Joint:
    name: str
    parent: int                    # -1 for the root
    flags: int
    orient: tuple                  # f32[16]
    pivot: tuple                   # f32[3]
    bind: tuple                    # T: f32[16], the bind pose to the parent (row vectors)
    inverse_bind: tuple            # INV_WT: f32[16]


@dataclass
class Locator:
    name: str
    joint: int | None
    matrix: tuple                  # f32[16], in the joint's space


def joints(g: Ghg) -> list[Joint]:
    out = []
    for j, rec in enumerate(g.joints):
        v = struct.unpack_from("<16f3fibB", rec)
        if v[20] >= j or v[20] < -1:
            raise GhgError(f"joint {j}: parent {v[20]} is not before it")
        out.append(Joint(g.string(v[19]) or f"joint{j:02d}", v[20], v[21], v[0:16], v[16:19],
                         struct.unpack_from("<16f", g.t, MTX * j), struct.unpack_from("<16f", g.inv_wt, MTX * j)))
    return out


def locators(g: Ghg) -> list[Locator]:
    out = []
    for i, rec in enumerate(g.locators):
        joint = rec[0x44]
        if joint != NONE and joint >= len(g.joints):
            raise GhgError(f"locator {i}: joint {joint}")
        out.append(Locator(g.string(_i32(rec, 0x40)) or f"locator{i:02d}", None if joint == NONE else joint,
                           struct.unpack_from("<16f", rec)))
    return out


def slots(table: bytes) -> list[int | None]:
    """A slot table: per role the joint (or locator) number, None where empty."""
    return [None if x == NONE else x for x in table]


def material(g: Ghg, k: int) -> dict:
    """A material's fields (materials.py), "texture" the texture's number or None."""
    v = material_values(g.materials[k], 0)
    v["texture"] = v["tid"] - 1 if v["tid"] > 0 else None
    return v


class Skin:
    """The triangles of one material skinned over the joints.

    pos, normals  per vertex, the bind pose in the model's space (normals as stored: not always of unit length)
    uv            per vertex
    weights       per vertex [(joint, weight)]
    normal_joint  per vertex the joint whose matrix turns the normal
    deltas        per vertex [(shape, dx, dy, dz)]: the blend shapes moving it
    tris          (a, b, c) in the game's winding
    """

    def __init__(self, mtl: int):
        self.mtl = mtl
        self.pos: list[tuple] = []
        self.normals: list[tuple] = []
        self.uv: list[tuple] = []
        self.weights: list[list[tuple[int, float]]] = []
        self.normal_joint: list[int] = []
        self.deltas: list[list[tuple]] = []
        self.tris: list[tuple[int, int, int]] = []


MSCAL_SKIN, MSCAL_SHAPE = 0x302, 0x0C
VU_TOP, VU_SHAPE, VU_SHAPE_END = 0xD3, 0x38, 0x63


class _Vu:
    def __init__(self):
        self.mem: dict[int, list[int]] = {}       # the double buffer's quadwords
        self.shape: dict[int, list[int]] = {}     # the blend shape's area
        self.cl = self.wl = 1
        self.joints = [0] * 8
        self.nslots = 0
        self.kicked = self.in_shape = self.blended = False
        self.pending: list[tuple] = []


def _unpack(vu: _Vu, w: int, data: bytes) -> None:
    cmd = (w >> 24) & 0x7F
    vn, vl, addr = (cmd >> 2) & 3, cmd & 3, w & 0x3FF
    n = (w >> 16) & 0xFF or 256
    bits, usn, top = 32 >> vl, bool(w & 0x4000), bool(w & 0x8000)
    if vl == 3 or vu.wl == 0 or vu.wl > vu.cl:
        raise GhgError("skin unpack")
    fmt = {32: "<I", 16: "<H" if usn else "<h", 8: "<B" if usn else "<b"}[bits]
    for i in range(n):
        q = addr + (i // vu.wl) * vu.cl + i % vu.wl
        v = [struct.unpack_from(fmt, data, (i * (vn + 1) + k) * bits // 8)[0] & 0xFFFFFFFF for k in range(vn + 1)]
        v = v * 4 if vn == 0 else v
        if top and q < VU_TOP:
            area, at = vu.mem, q
        elif not top and VU_SHAPE <= q < VU_SHAPE_END:
            area, at = vu.shape, q
        else:
            raise GhgError(f"skin unpack to VU {q:#x}")
        old = area.get(at, [0, 0, 0, 0])
        area[at] = v[:4] if vn in (0, 3) else v + old[len(v):]


def _shape(vu: _Vu) -> None:
    head = vu.shape.get(VU_SHAPE)
    if head is None:
        raise GhgError("blend shape without its header")
    shape = struct.unpack("<i", struct.pack("<I", head[0]))[0]
    count = struct.unpack("<i", struct.pack("<I", head[1]))[0] - 0x3A
    if shape < 0 or not 1 <= count <= VU_SHAPE_END - 0x39:
        raise GhgError("blend shape header")
    for e in range(count):
        q = vu.shape.get(VU_SHAPE + 1 + e)
        if q is None or q[3] < 3 or (q[3] - 3) % 4:
            raise GhgError("blend shape delta")
        vu.pending.append((shape, (q[3] - 3) // 4, _f32(q[0]), _f32(q[1]), _f32(q[2])))
    vu.shape = {}


def _batch(s: Skin, vu: _Vu) -> None:
    hdr = vu.mem.get(2)
    n = hdr[0] // 4 if hdr and 0 < hdr[0] <= 168 and hdr[0] % 4 == 0 else 0
    gif = vu.mem.get(0xD2)
    if not n or not gif or gif[0] & 0x7FFF != n:
        raise GhgError("skin batch header")
    index, adc, repeat = [0] * n, [False] * n, [False] * n
    for i in range(n):
        q0, q1 = vu.mem.get(3 + 4 * i), vu.mem.get(4 + 4 * i)
        if q0 is None or q1 is None:
            raise GhgError("skin vertex not unpacked")
        earlier = q0[3] & 0xFF
        adc[i] = (q1[3] & 7) != 0
        if earlier:
            if earlier - 1 >= i:
                raise GhgError("skin vertex repeats a later one")
            index[i], repeat[i] = index[earlier - 1], True
            continue
        c0, c1 = q1[1] & 7, q1[2] & 7
        if c0 == 0 or c0 > 4 or c1 > 4 or (c1 and c0 != 4):
            raise GhgError("skin weight counts")
        weights = []
        for k in range(c0 + c1):
            q = vu.mem.get(5 + 4 * i + k // 4)
            if q is None:
                raise GhgError("skin weights not unpacked")
            slot = q[k % 4] & 7
            if slot >= vu.nslots:
                raise GhgError("skin weight's matrix slot")
            weights.append((vu.joints[slot], int(_f32(q[k % 4]) * 32768.0) / 32768.0))
        if (q1[0] & 7) >= vu.nslots:
            raise GhgError("skin normal's matrix slot")
        index[i] = len(s.pos)
        s.pos.append((_f32(q0[0]), _f32(q0[1]), _f32(q0[2])))
        s.uv.append((_f32(q1[0]), _f32(q1[1])))
        s.normals.append((_f32(q0[3]), _f32(q1[2]), _f32(q1[3])))
        s.normal_joint.append(vu.joints[q1[0] & 7])
        s.weights.append(weights)
        s.deltas.append([])
    for shape, slot, dx, dy, dz in vu.pending:
        if slot >= n or repeat[slot]:
            raise GhgError("blend shape delta for no vertex")
        s.deltas[index[slot]].append((shape, dx, dy, dz))
    for i in range(2, n):
        if not adc[i]:
            a, b, c = index[i - 2], index[i - 1], index[i]
            s.tris.append((a, c, b) if i & 1 else (a, b, c))
    vu.pending, vu.blended, vu.mem = [], False, {}


def _stream(s: Skin, vu: _Vu, st: bytes) -> None:
    p = 0
    while p < len(st):
        w = _u32(st, p)
        cmd, imm = (w >> 24) & 0x7F, w & 0xFFFF
        p += 4
        if cmd >= 0x60:
            vn, vl = (cmd >> 2) & 3, cmd & 3
            num = (w >> 16) & 0xFF or 256
            size = (num * (vn + 1) * (32 >> vl) // 8 + 3) & ~3
            if cmd & 0x10 or p + size > len(st):
                raise GhgError("skin unpack")
            _unpack(vu, w, st[p:p + size])
            p += size
            continue
        if vu.in_shape and cmd != 0x17:
            raise GhgError("blend shape not ended")
        if cmd in (0x00, 0x10, 0x11, 0x13):
            continue
        if cmd == 0x01:
            vu.cl, vu.wl = imm & 0xFF, imm >> 8
        elif cmd == 0x14 and imm == MSCAL_SHAPE:
            _shape(vu)
            vu.in_shape = vu.blended = True
        elif cmd == 0x14 and imm == MSCAL_SKIN:
            _batch(s, vu)
            vu.kicked = True
        elif cmd == 0x17:
            if vu.in_shape:
                vu.in_shape = False
            elif vu.kicked and not vu.blended:
                _batch(s, vu)
            else:
                raise GhgError("skin MSCNT")
        else:
            raise GhgError(f"VIF command {cmd:#x} {imm:#x} in a skin")
    if vu.in_shape or vu.pending:
        raise GhgError("skin batch not drawn")


def decode_skin(dma: bytes, mtl: int) -> Skin:
    """A skin geom's DMA list (the blob from its start: its CALLs point into it)."""
    s, vu, o = Skin(mtl), _Vu(), 0
    while True:
        if o + 16 > len(dma):
            raise GhgError("skin DMA tag past the end")
        lo, addr, _, vif1 = struct.unpack_from("<4I", dma, o)
        tag = (lo >> 28) & 7
        if tag == 6:      # RET
            return s
        if tag == 1:      # CNT: a new group of joints
            vu.nslots = 0
        elif tag == 3:    # REF: a joint's matrix
            slot = (vif1 & 0x3FF) - 0x18
            if slot != vu.nslots or slot >= 8:
                raise GhgError("skin matrix tag")
            vu.joints[slot] = (addr >> 6) & 0xFF
            vu.nslots += 1
        elif tag == 5:    # CALL: a batch
            at = addr
            rlo = _u32(dma, at)
            qwc = rlo & 0xFFFF
            if (rlo >> 28) & 7 != 6 or at + 16 + qwc * 16 > len(dma):
                raise GhgError("skin CALL")
            _stream(s, vu, dma[at + 8:at + 16 + qwc * 16])
        else:
            raise GhgError(f"skin DMA tag {tag}")
        o += 16


@dataclass
class Part:
    """What one geom draws: its rigid triangles (geometry.Geom, in the joint's space; the first joint's for a rigid
    geom in a skin chain), its skinned ones (Skin), or both.

    joint    the joint whose chain holds it; None: the layer's skin chain
    blend    from the layer's blend chains (drawn after the others: see-through and the face)
    gobj     the gobj of its chain it is in
    source   the geom as read: set_layer writes its bytes again while the part draws what it drew
    """
    layer: int
    joint: int | None
    blend: bool
    mtl: int
    rigid: geometry.Geom | None = None
    skin: Skin | None = None
    gobj: int = 0
    source: Geom | None = None


def _decode_rigid(dma: bytes, mtl: int) -> geometry.Geom:
    rg = geometry.Geom(mtl)
    try:
        geometry.decode(rg, dma)
    except (geometry.GeomError, struct.error) as e:
        raise GhgError(f"rigid geom: {e}") from None
    return rg


def _decode(geom: Geom) -> tuple[geometry.Geom | None, Skin | None]:
    return (None if geom.dma is None else _decode_rigid(geom.dma, geom.mtl),
            None if geom.skin is None else decode_skin(geom.skin, geom.mtl))


def parts(g: Ghg, li: int) -> list[Part]:
    """A layer's geoms decoded, in file order: the rigid chains joint by joint, then the skin, then the blend ones."""
    layer, out = g.layers[li], []

    def add(chain: list[Gobj], joint: int | None, blend: bool) -> None:
        for k, gobj in enumerate(chain):
            for geom in gobj.geoms:
                rigid, skin = _decode(geom)
                out.append(Part(li, joint, blend, geom.mtl, rigid, skin, k, geom))

    for blend, chains, skin in ((False, layer.rigid, layer.skin), (True, layer.blend_rigid, layer.blend_skin)):
        for j, chain in enumerate(chains or []):
            add(chain, j, blend)
        add(skin, None, blend)
    return out


# --- Writing geometry ------------------------------------------------------------------------------------------------

GROUP = 8          # the matrix slots of a skin batch: the joints one group of triangles may use
SKIN_BATCH = 42    # the vertices of a skin batch (its count x 4 at most 168)
GOBJ_FLAGS = 1     # every disc gobj's flags word
_CNT = (1 << 28, 0, 0x01000108, 0)   # CNT; STCYCL 8,1: the matrices' rows go to every eighth quadword
_FLUSHE = 0x10000000
_REF_UNPACK = 0x6C040018             # UNPACK V4-32, 4 quadwords, to VU 0x18 + the slot


def _bits(x: float) -> int:
    return struct.unpack("<I", struct.pack("<f", x))[0]


def _low(x: float, n: int, value: int) -> int:
    """A float's bits with its lowest n replaced by value (where the skin keeps slots, counts and flags)."""
    return _bits(x) & ~((1 << n) - 1) | value


def _joints_of(s: Skin, i: int) -> set[int]:
    return {j for j, _ in s.weights[i]} | {s.normal_joint[i]}


def skin_groups(s: Skin, in_order: bool) -> list[tuple[list[int], list[tuple[int, int, int]]]]:
    """The triangles in groups whose vertices use at most GROUP joints between them, (joints, triangles): in the
    triangles' order, or sorted by the joints they use (fewer groups for triangles in no useful order)."""
    uses = [sorted(set().union(*(_joints_of(s, i) for i in t))) for t in s.tris]
    for t, js in zip(s.tris, uses):
        if len(js) > GROUP:
            raise GhgError(f"a triangle over {len(js)} joints (vertices {t}); the game takes {GROUP}")
    order = range(len(s.tris)) if in_order else sorted(range(len(s.tris)), key=lambda n: uses[n])
    out: list[tuple[list[int], list]] = []
    joints: set[int] = set()
    tris: list = []
    for n in order:
        both = joints | set(uses[n])
        if len(both) > GROUP:
            out.append((sorted(joints), tris))
            both, tris = set(uses[n]), []
        joints = both
        tris.append(s.tris[n])
    if tris:
        out.append((sorted(joints), tris))
    return out


def _unpack32(addr: int, quads: bytes, top: bool = True) -> bytes:
    return geometry.vif_unpack(3, 0, addr, len(quads) // 16, flag=top) + quads


def _batch_stream(s: Skin, batches: list[list[tuple[int, bool]]], slot: dict[int, int]) -> bytes:
    """A group's batches as the VIF stream its CALL sends (with the RET tag in front)."""
    vif = geometry.vif
    out = bytearray(vif(0x01, 0x0101) + vif(0x00))
    for batch in batches:
        n = len(batch)
        out += _unpack32(0xD2, struct.pack("<I", 0x8000 | n) + geometry.GIFTAG_TAIL)
        out += geometry.vif_unpack(3, 1, 2, 1) + struct.pack("<4h", 4 * n, 1, 0, 0)
        out += vif(0x01, 0x0204)     # STCYCL 4,2: a vertex's first two quadwords
        first: dict[int, int] = {}
        weights: list[tuple[int, list[int]]] = []
        shapes: dict[int, list[tuple]] = {}
        run: list[bytes] = []
        run_at = 0
        for i, (vi, adc) in enumerate(batch):
            if vi in first:          # a vertex the batch has already: 8 bytes, its number + 1 and the ADC flag
                if run:
                    out += geometry.vif_unpack(3, 0, 3 + 4 * run_at, 2 * len(run)) + b"".join(run)
                    run = []
                out += geometry.vif_unpack(0, 1, 3 + 4 * i, 2) + struct.pack("<2h", first[vi] + 1, int(adc))
                continue
            first[vi] = i
            if not run:
                run_at = i
            x, y, z = s.pos[vi]
            u, v = s.uv[vi]
            nx, ny, nz = s.normals[vi]
            ws = s.weights[vi]
            c0, c1 = min(4, len(ws)), max(0, len(ws) - 4)
            run.append(struct.pack("<3fI", x, y, z, _low(nx, 8, 0)) +
                       struct.pack("<4I", _low(u, 3, slot[s.normal_joint[vi]]), _low(v, 3, c0), _low(ny, 3, c1),
                                   _low(nz, 3, int(adc))))
            weights.append((i, [_low(w, 3, slot[j]) for j, w in ws]))
            for shape, dx, dy, dz in s.deltas[vi]:
                shapes.setdefault(shape, []).append((i, dx, dy, dz))
        if run:
            out += geometry.vif_unpack(3, 0, 3 + 4 * run_at, 2 * len(run)) + b"".join(run)
        out += vif(0x01, 0x0101)
        for i, ws in weights:        # as many words as weights; past four, a second quadword
            if len(ws) > 4:
                out += _unpack32(5 + 4 * i, struct.pack("<8I", *ws, *[0] * (8 - len(ws))))
            else:
                out += geometry.vif_unpack(len(ws) - 1, 0, 5 + 4 * i, 1) + struct.pack(f"<{len(ws)}I", *ws)
        for shape in sorted(shapes):
            rows = shapes[shape]
            for at in range(0, len(rows), VU_SHAPE_END - VU_SHAPE - 1):
                part = rows[at:at + VU_SHAPE_END - VU_SHAPE - 1]
                out += geometry.vif_unpack(3, 2, VU_SHAPE, 1, flag=False, usn=True)
                out += bytes((shape, 0x3A + len(part), 0, 0))
                out += _unpack32(VU_SHAPE + 1, b"".join(struct.pack("<3fI", dx, dy, dz, 3 + 4 * i)
                                                        for i, dx, dy, dz in part), top=False)
                out += vif(0x14, MSCAL_SHAPE) + vif(0x17)
        out += vif(0x14, MSCAL_SKIN)
    out += bytes(-(len(out) + 8) % 16)
    return struct.pack("<II", (len(out) - 8) // 16 | 6 << 28, 0) + bytes(out)


def _skin_check(s: Skin) -> None:
    n = len(s.pos)
    if not (len(s.uv) == len(s.normals) == len(s.weights) == len(s.normal_joint) == len(s.deltas) == n):
        raise GhgError("a skin's vertex lists differ in length")
    for i in range(n):
        ws = s.weights[i]
        if not 1 <= len(ws) <= GROUP:
            raise GhgError(f"skin vertex {i}: {len(ws)} weights (1 to {GROUP})")
        if any(not 0 <= j <= 255 for j, _ in ws) or not 0 <= s.normal_joint[i] <= 255:
            raise GhgError(f"skin vertex {i}: a joint past 255")
        if any(not 0 <= sh <= 255 for sh, *_ in s.deltas[i]):
            raise GhgError(f"skin vertex {i}: a blend shape past 255")
    if any(not 0 <= i < n for t in s.tris for i in t):
        raise GhgError("a skin triangle uses a vertex it does not have")


def encode_skin(s: Skin) -> bytes:
    """A skin geom's DMA: per group of joints a CNT, a REF per joint's matrix and a CALL of the group's batches,
    then RET; the streams follow (CALLs point at offsets from the start). Grouped in the triangles' order or by their
    joints, whichever is shorter."""
    _skin_check(s)
    best = None
    for in_order in (True, False):
        plan = []
        for joints, tris in skin_groups(s, in_order):
            slot = {j: k for k, j in enumerate(joints)}
            plan.append((joints, _batch_stream(s, geometry.lay_out(tris), slot)))
        size = 16 * (sum(2 + len(js) for js, _ in plan) + 1)
        tags, streams = bytearray(), bytearray()
        for joints, stream in plan:
            tags += struct.pack("<4I", *_CNT)
            for k, j in enumerate(joints):
                tags += struct.pack("<4I", 3 << 28 | 4, j * MTX, _FLUSHE, _REF_UNPACK + k)
            tags += struct.pack("<4I", 5 << 28, size + len(streams), 0, 0)
            streams += stream
        tags += struct.pack("<4I", 6 << 28, 0, 0, 0)
        data = bytes(tags + streams)
        if best is None or len(data) < len(best):
            best = data
    return best


def encode_rigid(rg: geometry.Geom) -> bytes:
    """A rigid geom's DMA (geometry.encode16 where it keeps every number, else encode)."""
    p = geometry.Part.from_geom(rg)
    return geometry.encode16(p) if geometry.compressible(p) else geometry.encode(p)


def _rigid_key(rg: geometry.Geom | None) -> str:
    return "" if rg is None else repr((rg.verts, rg.normals, rg.tris, rg.uvrow, rg.sprites, rg.faceon_type))


def _skin_key(s: Skin | None) -> str:
    return "" if s is None else repr((s.pos, s.normals, s.uv, s.weights, s.normal_joint, s.deltas, s.tris))


def geom_of(p: Part) -> Geom:
    """The geom a part is written as: its source's bytes while it draws what the source drew, else encoded."""
    if p.source is not None:
        rigid, skin = _decode(p.source)
        if _rigid_key(rigid) == _rigid_key(p.rigid) and _skin_key(skin) == _skin_key(p.skin):
            return Geom(p.mtl, p.source.dma, p.source.skin)
    if p.rigid is None and p.skin is None:
        raise GhgError("a part with nothing to draw")
    return Geom(p.mtl, None if p.rigid is None else encode_rigid(p.rigid),
                None if p.skin is None else encode_skin(p.skin))


GOBJ_HEAD = struct.Struct("<5i11f2f3i8x")  # ..., radius, radius^2, box min, max, centre, its radius, radius^2, flags


def gobj_head(points: list[tuple], like: bytes | None = None) -> bytes:
    """A gobj's record with the bounds of its points (the box, its centre, the radius from the origin and from the
    centre); the other fields as like's."""
    pts = points or [(0.0, 0.0, 0.0)]
    lo = [min(p[k] for p in pts) for k in range(3)]
    hi = [max(p[k] for p in pts) for k in range(3)]
    c = [(a + b) / 2 for a, b in zip(lo, hi)]
    r2 = max(x * x + y * y + z * z for x, y, z in pts)
    cr2 = max(sum((a - b) ** 2 for a, b in zip(p, c)) for p in pts)
    v = list(GOBJ_HEAD.unpack(like)) if like else [0] * 5 + [0.0] * 13 + [GOBJ_FLAGS, 0, 0]
    v[5:18] = [r2 ** 0.5, r2, *lo, *hi, *c, cr2 ** 0.5, cr2]
    v[3] = v[19] = 0               # the geom and the next gobj: pointers the writer sets
    return GOBJ_HEAD.pack(*v)


def _points(p: Part) -> list[tuple]:
    out = [] if p.rigid is None else [tuple(v[:3]) for v in p.rigid.verts]
    return out + ([] if p.skin is None else list(p.skin.pos))


def set_layer(g: Ghg, li: int, new_parts: list[Part]) -> None:
    """A layer's geometry made of parts (as parts() gives them, changed or new): each in its joint's chain (or the
    skin chain), blend or not, in its gobj. A gobj that keeps the same geoms keeps its record; one with other geoms
    gets bounds of them."""
    old = g.layers[li]
    nj = len(g.joints)
    chains: dict[tuple, dict[int, list[Part]]] = {}
    for p in new_parts:
        if p.joint is not None and not 0 <= p.joint < nj:
            raise GhgError(f"a part on joint {p.joint}; the model has {nj}")
        if not 0 <= p.mtl < len(g.materials):
            raise GhgError(f"a part of material {p.mtl}; the model has {len(g.materials)}")
        chains.setdefault((p.blend, p.joint), {}).setdefault(p.gobj, []).append(p)

    def old_chain(blend: bool, joint: int | None) -> list[Gobj]:
        if joint is None:
            return old.blend_skin if blend else old.skin
        table = old.blend_rigid if blend else old.rigid
        return table[joint] if table and joint < len(table) else []

    def chain(blend: bool, joint: int | None) -> list[Gobj]:
        was = old_chain(blend, joint)
        groups = chains.get((blend, joint), {})
        out = []
        for k in sorted(groups):
            geoms = [geom_of(p) for p in groups[k]]
            like = was[k] if k < len(was) else (was[0] if was else None)
            if like is not None and k < len(was) and [(x.mtl, x.dma, x.skin) for x in geoms] == \
                    [(x.mtl, x.dma, x.skin) for x in like.geoms]:
                head = like.head
            else:
                head = gobj_head([q for p in groups[k] for q in _points(p)], like.head if like else None)
            out.append(Gobj(head, geoms))
        return out

    layer = Layer(old.name)
    for blend in (False, True):
        table_was = old.blend_rigid if blend else old.rigid
        rigid = [chain(blend, j) for j in range(nj)]
        if table_was is not None or any(rigid):
            setattr(layer, "blend_rigid" if blend else "rigid", rigid)
        setattr(layer, "blend_skin" if blend else "skin", chain(blend, None))
    g.layers[li] = layer


def shapes(g: Ghg, li: int) -> int:
    """How many blend shapes a layer's skins move (a face clip's curves for the layer)."""
    return 1 + max((sh for p in parts(g, li) if p.skin for dl in p.skin.deltas for sh, *_ in dl), default=-1)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        data = Path(argv[0]).read_bytes()
        g = read(data)
        js = joints(g)
        print(f"{len(js)} joints, {len(g.textures)} textures, {len(g.materials)} materials, {len(g.locators)} "
              f"locators, {len(g.layers)} layers, {len(g.texanims)} texture animations, {len(g.shadows)} shadow "
              f"joints")
        for li, layer in enumerate(g.layers):
            ps = parts(g, li)
            skins = [p.skin for p in ps if p.skin]
            tris = sum(len(s.tris) for s in skins) + sum(len(p.rigid.tris) for p in ps if p.rigid)
            print(f"layer {li} {layer.name}: {len(skins)} skins ({sum(len(s.pos) for s in skins)} vertices), "
                  f"{len(ps) - len(skins)} rigid parts, {tris} triangles, {shapes(g, li)} blend shapes")
        unpacked = rnc.unpack(data) if rnc.is_rnc(data) else data
        print("written back: " + ("the same bytes" if write(g) == unpacked else "DIFFERENT"))
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
