"""The character model of the Xbox Crash Bandicoot: The Wrath of Cortex (.hgo, NTSC): bytes to a plain-data document
and back, byte-identical for every retail file, and writable after changes (custom models).

    python -m crashwoc_xbox.formats.hgo FILE.hgo   # a summary: chunks, skeleton, layers, meshes, materials, ...

Everything below was read from the NTSC executable (default.xbe, base 0x10000; function names from a symbol list of
the executable) and checked against all the .hgo files of the NTSC disc and of the 2002-07-22 demo. Structure names
are the engine's (the nu3d headers nuhgobj.h and nugobj.h; the Xbox layouts differ from the PS2 ones where noted).

Reading primitives
------------------
The file is read as a stream, field after field, with no pointers or offsets: NuFileRead(fh, buf, n) 0x97b00,
NuFileReadInt 0x97bf0 (u32/i32), NuFileReadChar 0x97c30 (one byte), NuFileReadFloat 0x97bc0 (f32), all little
endian. Every count below is a stored field that the writer recomputes from the document.

Chunks
------
IFF-like: tag (4 bytes), int32 size counting the 8-byte header, payload. A negative size marks a container whose
payload is child chunks. NuFileBlkRead 0x97c50 begins a chunk and returns its tag, NuFileEndBlkRead 0x97ce0 seeks to
the chunk's end, so whatever a reader leaves unread at the end of a chunk is skipped. Every retail chunk is padded
with zeros to a multiple of 4 (the size counts the padding).

    HGOF(-) { NTBL, TST0(-), MS00, [TAS0], HGO0 }       the order of every retail file

NuHGobjLoad 0x9cc80 opens the file, begins HGOF, allocates the NUHGOBJ_s (0x84 bytes, scale = 1.0) and calls
ReadNuIFFHGobj 0x9cae0, which loops over the children by tag:

    NTBL  ReadNuIFFNameTable 0xa9650   the name table
    TST0  ReadNuIFFTextureSet 0xa83c0  the textures (decoded by textures.py; kept here as an opaque blob)
    MS00  ReadNuIFFMaterialSet 0xa8520 the materials
    TAS0  ReadNuIFFTexAnimSet 0x38c20  the texture animations
    HGO0  ReadNuIFFHGobjSet 0x9c3d0    the object: skeleton, layers of geometry, locators, shadow volumes, bounds
    COLL  ReadNuIFFCollideData 0x9c360 collision data (no retail file has it: kept as bytes)
    other 0xa91d0 (does nothing)       kept as bytes, in place

NTBL - name table
-----------------
    u32 size, size bytes of NUL-terminated names (latin-1)
Other chunks name things by an offset into these bytes. Joints, layers and locators store offset + 1 (0 = no name;
the loader does table + value - 1); texture animations store the plain offset. Retail tables repeat names (each
texture animation has its own copy), so the document keeps the table as a list of names and every reference keeps
the offset it was read from (name_offset, a byte offset into the table, 0-based): the writer uses it when the table
still holds that name there, else the first copy of the name, else appends the name to the table.

TST0 - texture set (container)
------------------------------
    TSH0 { u32 count }, then count TXM0 { u32 type, u32 width, u32 height, u32 levels, pixels, palette }
The loader creates each texture and keeps a table texture index -> engine tid (NUHGOBJ_s.tids). Materials and
texture animations refer to textures by their index here. The document keeps the whole payload (textures.data) and
lists count and headers for information (textures.items); see textures.py for the pixels.

MS00 - materials
----------------
    u32 count, count * 0x54-byte numtl_XBOX_s, read raw by NuMtlRead 0x9eeb0
    0x00 i32 next          material number + 1 (<= 0 none); after loading, ReadNuIFFMaterialSet turns it into a
                           pointer to that material and copies its fxid (0x3e)
    0x04 u32 attrib        bit-fields, low bit first: alpha 2 (0 opaque, 1 blend, 2 additive, 3 subtractive),
                           filter 2, fx 2, utc 2, vtc 2 (u/v wrap: 0 repeat, 1 clamp), cull 2, zmode 2 (0 test and
                           write, 1 test only, 2 write only, 3 none), lighting 2, colour 1, fill 1, atst 3 (alpha
                           test function), aref 8 (alpha reference), afail 2, uvmode 1. This is the PS2
                           numtlattrib_s with alpha narrowed to 2 bits: the 32 bits are exactly filled, the loader
                           tests alpha as attrib & 3 and, when it is not 0, sets zmode to 1 (bit 12 on, bit 13 off);
                           the retail values (atst 5, aref 126/127) fit. The widths beyond alpha/zmode are inferred.
    0x08 f32[3] ambient, 0x14 f32[3] diffuse (r, g, b)
    0x20 u32 fx1, fx2, fx3, fx4    per-effect parameters (a union: kept as raw u32)
    0x30 f32 power, 0x34 f32 opacity (numtl alpha)
    0x38 i32 texture       index into the TST0 textures, -1 none (NuSceneMtlUpdate 0xa85c0 maps it to a tid)
    0x3c i16 sort          alpha sort priority
    0x3e u8 fxid, 0x3f u8 special_id, 0x40 u8 k, 0x41 u8 l     (names after the PS2 numtl_s; uncertain on Xbox)
    0x42 u8 texture_flags  overwritten at load by FUN_000aa640(tid) (a property of the texture); kept as read
    0x43 u8 uv animation modes: umode low nibble, vmode high nibble (0 still, 1 offset by du/dv, 2 scroll by su/sv
                           per second, 3/4 oscillate)
    0x44 f32 du, dv, su, sv

TAS0 - texture animations
-------------------------
    u32 count, u32 unused (read and dropped; always 0), count * 0x20-byte nutexanim_s, u32 nframes, nframes * i16
    nutexanim_s: 0x00 succ, 0x04 prev (runtime links: the exporter left its pointers, the loader overwrites them),
    0x08 u32 first (index of the anim's first frame in the i16 array), 0x0c i16 count, 0x0e u16 flags (bit 0
    dynalloc, cleared at load), 0x10 u32 material (index into MS00), 0x14 env (runtime: stale pointer), 0x18 u32 name,
    0x1c u32 script (plain NTBL offsets of the animation's name and of the script that drives it).
    The frames are texture indices (the loader maps them through the texture table). The document keeps each anim's
    frames as a list; first/count and the array are rebuilt (in anim order) unless the array as read still fits.

HGO0 - the object (ReadNuIFFHGobjSet 0x9c3d0, into NUHGOBJ_s)
------------------------------------------------------------
    u8 njoints (0x7c)                                    if 0, everything up to the bounds is absent
    njoints * joint:
        u8 flags                         -> NUJOINTDATA_s 0x54
        f32[16] local matrix             -> T[j]       the bind pose relative to the parent (row vectors,
                                                       translation in the last row): world[j] = T[j] * world[parent]
        f32[16] inverse bind matrix      -> INV_WT[j]  inverse of the joint's bind-pose world matrix (skinning)
        f32[16] orient                   -> joint 0x00 orientation of the joint's frame
        f32[3]  locator offset           -> joint 0x40
        i8      parent (-1 = root)       -> joint 0x50 (sign extended)
        u32     name (NTBL offset + 1)   -> joint 0x4c
    u8 n, n * u8 joint slots (0x7d/0x20)   a game role slot -> joint index (0xff empty)
    u8 n, n * u8 locator slots (0x80/0x2c) a game role slot -> locator index (0xff empty; NuHGobjGetPOI 0x9cab0)
    u8 nlayers (0x7e), nlayers * NULAYERDATA_s (0x14):
        u32 name (NTBL offset + 1)
        u8 has: then njoints * (u8 has: then a gobj chain)  rigid geometry, one chain per joint, drawn with the
                                                            joint's matrix          (layer.joint_objects)
        u8 has: then a gobj chain       skinned geometry (layer.skin)
        u8 has: then njoints * (u8 has: a chain)            the same per joint, with blend shapes (blend_joint_objects)
        u8 has: then a gobj chain       skinned geometry with blend shapes (layer.blend_skin)
    u8 nlocators (0x7f), nlocators * NUPOINTOFINTEREST_s (0x50):
        u8 joint (0x44), f32[16] offset matrix relative to the joint (0x00), u32 name (NTBL offset + 1, 0x40)
        (NuHGobjPOIMtx 0x9ca60: world = offset * joint matrix)
    i8 nshadow (signed; nothing follows when <= 0), nshadow * NUSHADOWDATA_s (shadow volumes per joint):
        u8 n, n * NUELLIPSOID_s (0x30: f32[3] centre, y_axis, x_axis, z_axis)
        u8 n, n * NUCYLINDER_s (0x40: f32[3] centre, f32[3] y_axis, f32[4] x_axis, f32[4] z_axis, 8 pad bytes)
        u8 n, n * NUSHADOWMESH_s: u32 nn, nn * (f32[3] normal, i32 count); u32 nv, nv * (f32[3] vertex, i32 count)
        u8 joint
    f32 sphere_radius, sphere_y, box_min[3], box_max[3], cylinder_y, cylinder_height, cylinder_radius
        (0x40..0x68; a box min of zeros becomes -1,-1,-1 and a max of zeros 1,1,1 at load)

    gobj chain (ReadNuIFFGeom 0xa9960): u32 count, count * gobj:
        u32 type
        type 0 (meshes): f32[3] origin, u32 nmeshes, nmeshes * nugeom (each):
            u32 material                      index into MS00
            u32 nvertices, nvertices * NUVTX_TC1 (36 bytes; vertex type 0x59, a D3D vertex buffer):
                f32[3] position, f32[3] normal, u32 colour (D3DCOLOR 0xAARRGGBB), f32[2] uv
            u32 n, n * f32[3]                 control points (nugeom 0x44/0x48; no retail mesh has any)
            u32 nprims, nprims * (ReadNuIFFGeomPrim 0xa9680):
                u32 type, u32 n, n * u16 vertex indices
                type 5 = triangle list, 6 = triangle strip (Xbox D3DPT values; into a D3D index buffer), 8 = kept
                in system memory (uncertain meaning; no retail file). Any other type reads no count: refused.
            u32 nskin (ReadNuIFFGeomSkin 0xa8850); if not 0: u8 per_vertex;
                per_vertex 1: nvertices * NUVTXSKININFO_s (f32[3] weights, u8[3] joint indices, u8 pad)  (every
                    retail skinned mesh; nskin is 1)
                per_vertex 0: nskin * nuskin_s: u32 vertex_offset, u32 vertex_count, u32 njoints,
                    njoints * u32 joint, njoints * vertex_count * f32 weight (order as stored; no retail file)
            u32 nblend (ReadNuIFFBlendShape 0xa8940); if not 0:
                nblend * u32 id                   the blend shape (face channel) each slot answers to
                u32 size, size bytes of offsets   12 * nvertices bytes (f32 dx, dy, dz a vertex) for each slot that
                                                  has offsets, in slot order; size = 12 * nvertices * that count
                nblend * u8 has_offsets
        type 1 (face-on sprites): u32 nsets, nsets * nufaceongeom_s:
            u32 material, u32 n, u32 faceon_type, f32 radius, n * nufaceon_s (f32[3] point, f32 width, f32 height,
            u32 colour)
        other types: nothing more is read (kept as {"type": n})

The skeleton order is the order of the .ani/.bsa nodes the game drives (anim.py): joint i is node i.

Short HGO0 chunks
-----------------
Seven NTSC models (chars A Geko, Rhino, Snowhog, SnwBlast, StFshBlu, WhartHog, B PenguinF; PenguinF also in the
demo) end their HGO0 (the last chunk of the file) before the bounds: the loader reads past the chunk end, the file end, and
gets zeros (then the zero box becomes -1..1). The reader does the same and keeps object.stored_length; the writer
cuts the body back to that length only when everything past it is zero.

Retail oddities the writer keeps
--------------------------------
chars B BdyParts has triangle indices one past its meshes' vertex counts, chars B Mech FireMech has locators on
joint 255; the writer writes them as they are (it only checks what the file can hold), problems() lists them.

The document
------------
    order          ["NTBL", "TST0", "MS00", "TAS0", "HGO0"]  chunk tags in file order (unknown tags too)
    names          [str]                    NTBL, in table order
    textures       {data: bytes, items: [{type, width, height, levels}] (information only)}
    materials      [{next, alpha, filter, fx, utc, vtc, cull, zmode, lighting, colour, fill, atst, aref, afail,
                     uvmode, ambient[3], diffuse[3], fx1..fx4, power, opacity, texture, sort, fxid, special_id, k,
                     l, texture_flags, umode, vmode, du, dv, su, sv}]
    texanims       {unused, anims: [{name, name_offset, script, script_offset, material, flags, frames: [texture],
                     succ, prev, env}], frame_table?, firsts?} | None     (frame_table/firsts: the layout as read)
    object         {joints, joint_slots, locator_slots, layers, locators, shadows, bounds, stored_length?}
      joint        {name, name_offset, parent, flags, local_matrix[16], inverse_bind_matrix[16], orient[16],
                    locator_offset[3]}
      layer        {name, name_offset, joint_objects: None | [chain | None] * njoints, skin: chain | None,
                    blend_joint_objects: None | [chain | None] * njoints, blend_skin: chain | None}
      chain        [gobj];  gobj {type: 0, origin[3], meshes: [mesh]} | {type: 1, faceon_sets: [...]} | {type: n}
      mesh         {material, positions [[x,y,z]], normals [[x,y,z]], colours [0xAARRGGBB], uvs [[u,v]],
                    control_points [[x,y,z]], primitives [{type, indices}], skin, blend_shapes}
      skin         None | {per_vertex: True, joints [[j0,j1,j2]], weights [[w0,w1,w2]], pad?: [byte]}
                        | {per_vertex: False, records: [{vertex_offset, vertex_count, joints, weights (flat)}]}
      blend_shapes [{id, offsets: None | [[dx,dy,dz]] * nvertices}]
      faceon set   {material, faceon_type, radius, faceons: [{point[3], width, height, colour}]}
      locator      {name, name_offset, joint, matrix[16]}
      shadow       {joint, ellipsoids: [{centre, y_axis, x_axis, z_axis}], cylinders: [{centre, y_axis, x_axis[4],
                    z_axis[4], pad (8 bytes)}], meshes: [{normals: [[x,y,z,count]], vertices: [[x,y,z,count]]}]}
      bounds       {sphere_radius, sphere_y, box_min[3], box_max[3], cylinder_y, cylinder_height, cylinder_radius}
    collision      bytes | None             COLL payload
    other_chunks   [{tag, data, container}] chunks the game ignores, in the order they appear in `order`
    tails          {tag: bytes}             a chunk's bytes after its content when they are not the zero padding
    trailing       bytes                    bytes after the HGOF chunk (none in retail files)

Derived on write (recomputed, never taken from the document): every chunk size and the HGOF size, the padding,
NTBL's size, every count (joints, slots, layers, gobjs, meshes, vertices, control points, primitives and their
index counts, skin records, blend slots, the blend data size, locators, shadows and their parts, materials,
texture animations and frames), the name offsets (from the names, see NTBL), the texture animations' first/count,
nskin of a per-vertex skin (1). Kept as read: every value field, including the stale runtime words of the texture
animations (succ, prev, env), material.next and material.texture_flags (the loader overwrites both), the TST0
payload, unknown chunks and non-zero tails.

A new model needs: names (may be []), textures.data (a TST0 payload, e.g. from textures.py; may hold 0 textures),
materials (fill every key; texture -1 for none), object with joints (local and inverse bind matrices consistent,
parents before children, at most 128 joints can be parents), at least one layer (usually skin: one chain of one
type-0 gobj whose meshes carry per_vertex skins) and bounds; texanims None. new_material(), new_joint(),
new_mesh() give dicts with defaults.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

ROOT = b"HGOF"
KNOWN = ("NTBL", "TST0", "MS00", "TAS0", "HGO0", "COLL")
MATERIAL = struct.Struct("<iI3f3f4I2fih6B4f")      # numtl_XBOX_s, 0x54
TEXANIM = struct.Struct("<IIIhHIIII")             # nutexanim_s, 0x20
VERTEX = struct.Struct("<3f3fI2f")                # NUVTX_TC1, 36 bytes
SKININFO = struct.Struct("<3f4B")                 # NUVTXSKININFO_s, 16 bytes
FACEON = struct.Struct("<3f2fI")                  # nufaceon_s, 24 bytes
ELLIPSOID = struct.Struct("<12f")
CYLINDER = struct.Struct("<14f8s")
SHADOW_VTX = struct.Struct("<3fi")
BOUNDS = struct.Struct("<11f")
MTX = struct.Struct("<16f")
PRIM_TYPES = (5, 6, 8)
TRIANGLE_LIST, TRIANGLE_STRIP = 5, 6
# numtl attrib bit-fields, low bit first (see the module docstring).
ATTRIB = (("alpha", 2), ("filter", 2), ("fx", 2), ("utc", 2), ("vtc", 2), ("cull", 2), ("zmode", 2),
          ("lighting", 2), ("colour", 1), ("fill", 1), ("atst", 3), ("aref", 8), ("afail", 2), ("uvmode", 1))
IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


class XboxHgoError(ValueError):
    pass


def _pad(n: int) -> int:
    return -n % 4


# ---------------------------------------------------------------- reading

class _In:
    """A stream as NuFileRead* sees it: past the end it gives zeros."""

    def __init__(self, d: bytes):
        self.d, self.o = d, 0

    def raw(self, n: int) -> bytes:
        if n < 0:
            raise XboxHgoError(f"negative length at {self.o:#x}")
        b = self.d[self.o:self.o + n]
        self.o += n
        if len(b) < n:
            if n - len(b) > 1 << 24:
                raise XboxHgoError(f"read of {n} bytes past the end of the chunk at {self.o - n:#x}")
            b += bytes(n - len(b))
        return b

    def u8(self) -> int:
        return self.raw(1)[0]

    def i8(self) -> int:
        return struct.unpack("<b", self.raw(1))[0]

    def u32(self) -> int:
        return struct.unpack("<I", self.raw(4))[0]

    def i32(self) -> int:
        return struct.unpack("<i", self.raw(4))[0]

    def f32(self) -> float:
        return struct.unpack("<f", self.raw(4))[0]

    def fs(self, n: int) -> list:
        return list(struct.unpack(f"<{n}f", self.raw(4 * n)))

    def count(self, n: int, size: int) -> int:
        if n * size > len(self.d) - self.o + 64:
            raise XboxHgoError(f"impossible count {n} at {self.o:#x}")
        return n


def _chunks(d: bytes, start: int, end: int) -> list:
    out = []
    o = start
    while o < end:
        if o + 8 > end:
            raise XboxHgoError(f"truncated chunk at {o:#x}")
        tag = d[o:o + 4].decode("latin-1")
        size = struct.unpack_from("<i", d, o + 4)[0]
        n = abs(size)
        if n < 8 or o + n > end:
            raise XboxHgoError(f"chunk {tag!r} at {o:#x}: invalid size {size}")
        out.append((tag, size < 0, d[o + 8:o + n]))
        o += n
    return out


class _Names:
    def __init__(self, table: bytes):
        self.t = table

    def get(self, off: int) -> str | None:
        if not 0 <= off < len(self.t):
            raise XboxHgoError(f"name at {off} outside the name table ({len(self.t)} bytes)")
        end = self.t.find(b"\0", off)
        return self.t[off:end if end >= 0 else len(self.t)].decode("latin-1")


def _named(dst: dict, names: _Names, off: int, one_based: bool, key: str = "name") -> None:
    if one_based:
        if off == 0:
            dst[key], dst[key + "_offset"] = None, None
            return
        off -= 1
    dst[key], dst[key + "_offset"] = names.get(off), off


def _read_material(rec: bytes) -> dict:
    v = MATERIAL.unpack(rec)
    m = {"next": v[0]}
    bits, shift = v[1], 0
    for k, w in ATTRIB:
        m[k] = (bits >> shift) & ((1 << w) - 1)
        shift += w
    m.update(ambient=list(v[2:5]), diffuse=list(v[5:8]), fx1=v[8], fx2=v[9], fx3=v[10], fx4=v[11], power=v[12],
             opacity=v[13], texture=v[14], sort=v[15], fxid=v[16], special_id=v[17], k=v[18], l=v[19],
             texture_flags=v[20], umode=v[21] & 15, vmode=v[21] >> 4, du=v[22], dv=v[23], su=v[24], sv=v[25])
    return m


def _read_mesh(r: _In) -> dict:
    mesh = {"material": r.u32()}
    nv = r.count(r.u32(), VERTEX.size)
    vb = r.raw(nv * VERTEX.size)
    pos, nrm, col, uv = [], [], [], []
    for v in VERTEX.iter_unpack(vb):
        pos.append(list(v[0:3]))
        nrm.append(list(v[3:6]))
        col.append(v[6])
        uv.append(list(v[7:9]))
    mesh.update(positions=pos, normals=nrm, colours=col, uvs=uv)
    n = r.count(r.u32(), 12)
    mesh["control_points"] = [r.fs(3) for _ in range(n)]
    prims = []
    for _ in range(r.count(r.u32(), 8)):
        t = r.u32()
        if t not in PRIM_TYPES:
            raise XboxHgoError(f"unknown primitive type {t} at {r.o - 4:#x}")
        c = r.count(r.u32(), 2)
        prims.append({"type": t, "indices": list(struct.unpack(f"<{c}H", r.raw(2 * c)))})
    mesh["primitives"] = prims
    nskin = r.u32()
    mesh["skin"] = None
    if nskin:
        if r.u8():
            joints, weights, pad = [], [], []
            for s in SKININFO.iter_unpack(r.raw(nv * SKININFO.size)):
                weights.append(list(s[0:3]))
                joints.append(list(s[3:6]))
                pad.append(s[6])
            skin = {"per_vertex": True, "joints": joints, "weights": weights}
            if any(pad):
                skin["pad"] = pad
            if nskin != 1:
                skin["count"] = nskin
        else:
            recs = []
            for _ in range(r.count(nskin, 12)):
                vo, vc, nj = r.u32(), r.u32(), r.u32()
                r.count(nj * vc, 4)
                joints = list(struct.unpack(f"<{nj}I", r.raw(4 * nj)))
                recs.append({"vertex_offset": vo, "vertex_count": vc, "joints": joints,
                             "weights": r.fs(nj * vc)})
            skin = {"per_vertex": False, "records": recs}
        mesh["skin"] = skin
    nb = r.count(r.u32(), 5)
    shapes = []
    if nb:
        ids = struct.unpack(f"<{nb}I", r.raw(4 * nb))
        size = r.u32()
        data = r.raw(r.count(size, 1))
        has = r.raw(nb)
        if size != 12 * nv * sum(1 for h in has if h):
            raise XboxHgoError(f"blend shapes: {size} bytes for {nv} vertices and {sum(map(bool, has))} shapes")
        at = 0
        for i, h in zip(ids, has):
            offs = None
            if h:
                offs = [list(x) for x in struct.iter_unpack("<3f", data[at:at + 12 * nv])]
                at += 12 * nv
            shapes.append({"id": i, "offsets": offs})
    mesh["blend_shapes"] = shapes
    return mesh


def _read_chain(r: _In) -> list:
    out = []
    for _ in range(r.count(r.u32(), 4)):
        t = r.u32()
        g: dict = {"type": t}
        if t == 0:
            g["origin"] = r.fs(3)
            g["meshes"] = [_read_mesh(r) for _ in range(r.count(r.u32(), 8))]
        elif t == 1:
            sets = []
            for _ in range(r.count(r.u32(), 16)):
                mtl, n, ft, rad = r.u32(), r.u32(), r.u32(), r.f32()
                faceons = [{"point": list(f[0:3]), "width": f[3], "height": f[4], "colour": f[5]}
                           for f in FACEON.iter_unpack(r.raw(r.count(n, FACEON.size) * FACEON.size))]
                sets.append({"material": mtl, "faceon_type": ft, "radius": rad, "faceons": faceons})
            g["faceon_sets"] = sets
        out.append(g)
    return out


def _read_per_joint(r: _In, nj: int) -> list:
    return [_read_chain(r) if r.u8() else None for _ in range(nj)]


def _read_object(d: bytes, names: _Names) -> tuple[dict, int]:
    r = _In(d)
    obj: dict = {"joints": [], "joint_slots": [], "locator_slots": [], "layers": [], "locators": [],
                 "shadows": []}
    nj = r.u8()
    if nj:
        for _ in range(nj):
            j: dict = {"flags": r.u8(), "local_matrix": r.fs(16), "inverse_bind_matrix": r.fs(16),
                       "orient": r.fs(16), "locator_offset": r.fs(3), "parent": r.i8()}
            _named(j, names, r.u32(), True)
            obj["joints"].append({k: j[k] for k in ("name", "name_offset", "parent", "flags", "local_matrix",
                                                    "inverse_bind_matrix", "orient", "locator_offset")})
        obj["joint_slots"] = list(r.raw(r.u8()))
        obj["locator_slots"] = list(r.raw(r.u8()))
        for _ in range(r.u8()):
            layer: dict = {}
            _named(layer, names, r.u32(), True)
            layer["joint_objects"] = _read_per_joint(r, nj) if r.u8() else None
            layer["skin"] = _read_chain(r) if r.u8() else None
            layer["blend_joint_objects"] = _read_per_joint(r, nj) if r.u8() else None
            layer["blend_skin"] = _read_chain(r) if r.u8() else None
            obj["layers"].append(layer)
        for _ in range(r.u8()):
            loc: dict = {"joint": r.u8(), "matrix": r.fs(16)}
            _named(loc, names, r.u32(), True)
            obj["locators"].append({k: loc[k] for k in ("name", "name_offset", "joint", "matrix")})
        ns = r.i8()
        if ns < 0:
            raise XboxHgoError(f"negative shadow count ({ns})")
        for _ in range(ns):
            sh: dict = {"ellipsoids": [], "cylinders": [], "meshes": []}
            for _ in range(r.u8()):
                v = ELLIPSOID.unpack(r.raw(ELLIPSOID.size))
                sh["ellipsoids"].append({"centre": list(v[0:3]), "y_axis": list(v[3:6]), "x_axis": list(v[6:9]),
                                         "z_axis": list(v[9:12])})
            for _ in range(r.u8()):
                v = CYLINDER.unpack(r.raw(CYLINDER.size))
                sh["cylinders"].append({"centre": list(v[0:3]), "y_axis": list(v[3:6]), "x_axis": list(v[6:10]),
                                        "z_axis": list(v[10:14]), "pad": v[14]})
            for _ in range(r.u8()):
                nn = r.count(r.u32(), 16)
                normals = [list(x) for x in SHADOW_VTX.iter_unpack(r.raw(16 * nn))]
                nv = r.count(r.u32(), 16)
                verts = [list(x) for x in SHADOW_VTX.iter_unpack(r.raw(16 * nv))]
                sh["meshes"].append({"normals": normals, "vertices": verts})
            sh["joint"] = r.u8()
            obj["shadows"].append(sh)
    b = BOUNDS.unpack(r.raw(BOUNDS.size))
    obj["bounds"] = {"sphere_radius": b[0], "sphere_y": b[1], "box_min": list(b[2:5]), "box_max": list(b[5:8]),
                     "cylinder_y": b[8], "cylinder_height": b[9], "cylinder_radius": b[10]}
    return obj, r.o


def _read_textures(d: bytes) -> dict:
    items = []
    try:
        for tag, _, body in _chunks(d, 0, len(d)):
            if tag == "TXM0" and len(body) >= 16:
                t, w, h, lv = struct.unpack_from("<4I", body)
                items.append({"type": t, "width": w, "height": h, "levels": lv})
    except XboxHgoError:
        pass
    return {"data": bytes(d), "items": items}


def _read_texanims(d: bytes, names: _Names) -> tuple[dict, int]:
    r = _In(d)
    n, unused = r.count(r.u32(), TEXANIM.size), r.u32()
    recs = [TEXANIM.unpack(r.raw(TEXANIM.size)) for _ in range(n)]
    nf = r.count(r.u32(), 2)
    table = list(struct.unpack(f"<{nf}h", r.raw(2 * nf)))
    anims, at = [], 0
    sequential = True
    for succ, prev, first, count, flags, mtl, env, name, script in recs:
        a: dict = {}
        _named(a, names, name, False)
        _named(a, names, script, False, "script")
        a.update(material=mtl, flags=flags, frames=table[first:first + max(count, 0)], succ=succ, prev=prev,
                 env=env)
        anims.append(a)
        sequential &= first == at and count >= 0
        at += max(count, 0)
    out = {"unused": unused, "anims": anims}
    if not sequential or at != nf:
        out["frame_table"] = table
        out["firsts"] = [rec[2] for rec in recs]
        out["counts"] = [rec[3] for rec in recs]
    return out, r.o


def read(data: bytes) -> dict:
    """The document of an .hgo file (see the module docstring)."""
    data = bytes(data)
    if len(data) < 8 or data[:4] != ROOT:
        raise XboxHgoError("not an .hgo: no HGOF chunk")
    size = struct.unpack_from("<i", data, 4)[0]
    if size >= 0 or -size < 8 or -size > len(data):
        raise XboxHgoError(f"HGOF: invalid size {size} (file of {len(data)} bytes)")
    end = -size
    kids = _chunks(data, 8, end)
    doc: dict = {"order": [], "names": [], "textures": None, "materials": [], "texanims": None, "object": None,
                 "collision": None, "other_chunks": [], "tails": {}}
    if end < len(data):
        doc["trailing"] = data[end:]
    table = b""
    for tag, _, body in kids:
        if tag == "NTBL":
            n = struct.unpack_from("<I", body)[0] if len(body) >= 4 else 0
            table = body[4:4 + n]
            if len(table) < n:
                raise XboxHgoError("NTBL: truncated name table")
    names = _Names(table)
    for tag, container, body in kids:
        if tag in KNOWN and tag in doc["order"]:
            raise XboxHgoError(f"repeated chunk {tag}")
        doc["order"].append(tag)
        used = None
        if tag == "NTBL":
            parts = table.split(b"\0")
            if table.endswith(b"\0"):
                parts = parts[:-1]
            else:
                doc["names_unterminated"] = True
            doc["names"] = [p.decode("latin-1") for p in parts]
            used = 4 + len(table)
        elif tag == "TST0":
            doc["textures"] = _read_textures(body)
            doc["textures"]["container"] = container
        elif tag == "MS00":
            n = struct.unpack_from("<I", body)[0]
            if 4 + n * MATERIAL.size > len(body):
                raise XboxHgoError(f"MS00: {n} materials do not fit in the chunk")
            doc["materials"] = [_read_material(body[4 + i * MATERIAL.size:4 + (i + 1) * MATERIAL.size])
                                for i in range(n)]
            used = 4 + n * MATERIAL.size
        elif tag == "TAS0":
            doc["texanims"], used = _read_texanims(body, names)
        elif tag == "HGO0":
            doc["object"], used = _read_object(body, names)
            if used > len(body):
                doc["object"]["stored_length"] = len(body)
                used = len(body)
        elif tag == "COLL":
            doc["collision"] = bytes(body)
        else:
            doc["other_chunks"].append({"tag": tag, "data": bytes(body), "container": container})
        if used is not None:
            if used > len(body):
                raise XboxHgoError(f"chunk {tag}: content past the end of the chunk")
            tail = body[used:]
            if tail != bytes(_pad(8 + used)):
                doc["tails"][tag] = bytes(tail)
    return doc


# ---------------------------------------------------------------- writing

class _NameTable:
    def __init__(self, names: list, unterminated: bool = False):
        self.buf = bytearray()
        self.first: dict = {}
        for n in names:
            b = n.encode("latin-1")
            self.first.setdefault(b, len(self.buf))
            self.buf += b + b"\0"
        self.unterminated = unterminated and bool(self.buf)

    def ref(self, name, offset) -> int:
        """The 0-based offset of the name."""
        try:
            b = name.encode("latin-1")
        except (AttributeError, UnicodeEncodeError):
            raise XboxHgoError(f"invalid name: {name!r}") from None
        if b"\0" in b:
            raise XboxHgoError(f"name with a NUL character: {name!r}")
        if isinstance(offset, int) and 0 <= offset and self.buf[offset:offset + len(b) + 1] == b + b"\0":
            return offset
        if b in self.first:
            return self.first[b]
        if self.unterminated:   # the last name has no NUL yet: give it one before appending
            self.buf += b"\0"
            self.unterminated = False
        at = self.first[b] = len(self.buf)
        self.buf += b + b"\0"
        return at

    def ref1(self, name, offset) -> int:
        return 0 if name is None else self.ref(name, offset) + 1

    def payload(self) -> bytes:
        t = bytes(self.buf[:-1]) if self.unterminated else bytes(self.buf)
        return struct.pack("<I", len(t)) + t


class _Out:
    def __init__(self):
        self.b = bytearray()

    def u8(self, v, what="value") -> None:
        if not isinstance(v, int) or not 0 <= v <= 255:
            raise XboxHgoError(f"{what}: {v!r} does not fit in a byte (0..255)")
        self.b.append(v)

    def i8(self, v, what="value") -> None:
        if not isinstance(v, int) or not -128 <= v <= 127:
            raise XboxHgoError(f"{what}: {v!r} does not fit in a signed byte (-128..127)")
        self.b += struct.pack("<b", v)

    def u32(self, v, what="value") -> None:
        if not isinstance(v, int) or not 0 <= v <= 0xFFFFFFFF:
            raise XboxHgoError(f"{what}: {v!r} is not an unsigned 32-bit integer")
        self.b += struct.pack("<I", v)

    def i32(self, v, what="value") -> None:
        if not isinstance(v, int) or not -0x80000000 <= v <= 0x7FFFFFFF:
            raise XboxHgoError(f"{what}: {v!r} is not a 32-bit integer")
        self.b += struct.pack("<i", v)

    def fs(self, vals, n: int, what="values") -> None:
        if len(vals) != n:
            raise XboxHgoError(f"{what}: {n} numbers needed, {len(vals)} given")
        try:
            self.b += struct.pack(f"<{n}f", *vals)
        except struct.error:
            raise XboxHgoError(f"{what}: not numbers: {vals!r}") from None

    def raw(self, b: bytes) -> None:
        self.b += b


def _attrib(m: dict, where: str) -> int:
    v, shift = 0, 0
    for k, w in ATTRIB:
        x = m[k]
        if not isinstance(x, int) or not 0 <= x < 1 << w:
            raise XboxHgoError(f"{where}: {k} = {x!r} outside 0..{(1 << w) - 1}")
        v |= x << shift
        shift += w
    return v


def _write_material(m: dict, i: int) -> bytes:
    where = f"material {i}"
    try:
        for k in ("umode", "vmode"):
            if not isinstance(m[k], int) or not 0 <= m[k] <= 15:
                raise XboxHgoError(f"{where}: {k} = {m[k]!r} outside 0..15")
        return MATERIAL.pack(m["next"], _attrib(m, where), *m["ambient"], *m["diffuse"], m["fx1"], m["fx2"],
                             m["fx3"], m["fx4"], m["power"], m["opacity"], m["texture"], m["sort"], m["fxid"],
                             m["special_id"], m["k"], m["l"], m["texture_flags"], m["umode"] | m["vmode"] << 4,
                             m["du"], m["dv"], m["su"], m["sv"])
    except KeyError as e:
        raise XboxHgoError(f"{where}: missing field {e.args[0]}") from None
    except struct.error as e:
        raise XboxHgoError(f"{where}: invalid values ({e})") from None


def _write_texanims(ta: dict, names: _NameTable, nmtl: int) -> bytes:
    anims = ta["anims"]
    layout = None
    if ta.get("frame_table") is not None and len(ta.get("firsts") or ()) == len(anims) == len(ta.get("counts") or ()):
        t = ta["frame_table"]
        if all(a["frames"] == t[f:f + max(c, 0)] for a, f, c in zip(anims, ta["firsts"], ta["counts"])):
            layout = (list(t), list(ta["firsts"]), list(ta["counts"]))
    if layout is None:
        table, firsts, counts = [], [], []
        for a in anims:
            firsts.append(len(table))
            counts.append(len(a["frames"]))
            table += a["frames"]
        layout = (table, firsts, counts)
    table, firsts, counts = layout
    o = _Out()
    o.u32(len(anims))
    o.u32(ta.get("unused", 0), "TAS0 unused")
    for i, (a, f, c) in enumerate(zip(anims, firsts, counts)):
        if not isinstance(a["material"], int) or not 0 <= a["material"] < nmtl:
            raise XboxHgoError(f"texture animation {i}: material {a['material']} does not exist")
        if c > 0x7FFF:
            raise XboxHgoError(f"texture animation {i}: too many frames ({c})")
        try:
            o.raw(TEXANIM.pack(a.get("succ", 0), a.get("prev", 0), f, c, a.get("flags", 0), a["material"],
                               a.get("env", 0), names.ref(a["name"], a.get("name_offset")),
                               names.ref(a["script"], a.get("script_offset"))))
        except struct.error as e:
            raise XboxHgoError(f"texture animation {i}: invalid values ({e})") from None
    o.u32(len(table))
    try:
        o.raw(struct.pack(f"<{len(table)}h", *table))
    except struct.error:
        raise XboxHgoError("texture animations: invalid frames (integers -32768..32767)") from None
    return bytes(o.b)


class _ObjWriter:
    def __init__(self, names: _NameTable, nmtl: int):
        self.names, self.nmtl, self.o = names, nmtl, _Out()

    def mesh(self, m: dict, where: str, nj: int) -> None:
        o = self.o
        if not 0 <= m["material"] < self.nmtl:
            raise XboxHgoError(f"{where}: material {m['material']} does not exist ({self.nmtl} materials)")
        o.u32(m["material"])
        nv = len(m["positions"])
        for k in ("normals", "colours", "uvs"):
            if len(m[k]) != nv:
                raise XboxHgoError(f"{where}: {k} has {len(m[k])} items, positions {nv}")
        if nv > 0x10000:
            raise XboxHgoError(f"{where}: {nv} vertices, at most 65536 (16-bit indices)")
        o.u32(nv)
        try:
            for p, n, c, uv in zip(m["positions"], m["normals"], m["colours"], m["uvs"]):
                o.raw(VERTEX.pack(*p, *n, c, *uv))
        except struct.error as e:
            raise XboxHgoError(f"{where}: invalid vertex ({e})") from None
        cps = m.get("control_points") or []
        o.u32(len(cps))
        for cp in cps:
            o.fs(cp, 3, f"{where}: control point")
        o.u32(len(m["primitives"]))
        for k, p in enumerate(m["primitives"]):
            if p["type"] not in PRIM_TYPES:
                raise XboxHgoError(f"{where}, primitive {k}: unknown type {p['type']} (5, 6 or 8)")
            idx = p["indices"]
            if idx and (min(idx) < 0 or max(idx) > 0xFFFF):
                raise XboxHgoError(f"{where}, primitive {k}: index outside 0..65535")
            if p["type"] == TRIANGLE_LIST and len(idx) % 3:
                raise XboxHgoError(f"{where}, primitive {k}: {len(idx)} indices, not a multiple of 3")
            o.u32(p["type"])
            o.u32(len(idx))
            o.raw(struct.pack(f"<{len(idx)}H", *idx))
        skin = m.get("skin")
        if skin is None:
            o.u32(0)
        elif skin["per_vertex"]:
            if len(skin["joints"]) != nv or len(skin["weights"]) != nv:
                raise XboxHgoError(f"{where}: the skin needs joints and weights for each of the {nv} vertices")
            pad = skin.get("pad") or [0] * nv
            o.u32(skin.get("count", 1))
            o.u8(1)
            for js, ws, pd in zip(skin["joints"], skin["weights"], pad):
                if len(js) != 3 or len(ws) != 3:
                    raise XboxHgoError(f"{where}: a skin has 3 joints and 3 weights per vertex")
                for j in js:
                    if not isinstance(j, int) or not 0 <= j < max(nj, 1) or j > 255:
                        raise XboxHgoError(f"{where}: skin joint {j!r} does not exist")
                o.raw(SKININFO.pack(*ws, *js, pd))
        else:
            recs = skin["records"]
            if not recs:
                raise XboxHgoError(f"{where}: skin without records")
            o.u32(len(recs))
            o.u8(0)
            for r in recs:
                o.u32(r["vertex_offset"])
                o.u32(r["vertex_count"])
                o.u32(len(r["joints"]))
                for j in r["joints"]:
                    o.u32(j, f"{where}: skin joint")
                o.fs(r["weights"], len(r["joints"]) * r["vertex_count"], f"{where}: skin weights")
        shapes = m.get("blend_shapes") or []
        o.u32(len(shapes))
        if shapes:
            data = bytearray()
            for s in shapes:
                o.u32(s["id"], f"{where}: blend shape id")
                if s["offsets"] is not None:
                    if len(s["offsets"]) != nv:
                        raise XboxHgoError(f"{where}: blend shape {s['id']} has {len(s['offsets'])} "
                                           f"offsets for {nv} vertices")
                    for d in s["offsets"]:
                        data += struct.pack("<3f", *d)
            o.u32(len(data))
            o.raw(bytes(data))
            for s in shapes:
                o.u8(0 if s["offsets"] is None else 1)

    def chain(self, chain: list, where: str, nj: int) -> None:
        o = self.o
        o.u32(len(chain))
        for gi, g in enumerate(chain):
            w = f"{where}, object {gi}"
            o.u32(g["type"], w)
            if g["type"] == 0:
                o.fs(g["origin"], 3, f"{w}: origin")
                o.u32(len(g["meshes"]))
                for mi, m in enumerate(g["meshes"]):
                    self.mesh(m, f"{w}, mesh {mi}", nj)
            elif g["type"] == 1:
                o.u32(len(g["faceon_sets"]))
                for s in g["faceon_sets"]:
                    if not 0 <= s["material"] < self.nmtl:
                        raise XboxHgoError(f"{w}: material {s['material']} does not exist")
                    o.u32(s["material"])
                    o.u32(len(s["faceons"]))
                    o.u32(s["faceon_type"])
                    o.fs([s["radius"]], 1)
                    for f in s["faceons"]:
                        o.raw(FACEON.pack(*f["point"], f["width"], f["height"], f["colour"]))

    def per_joint(self, chains, where: str, nj: int) -> None:
        if chains is None:
            self.o.u8(0)
            return
        if len(chains) != nj:
            raise XboxHgoError(f"{where}: {nj} entries needed (one per joint), {len(chains)} given")
        self.o.u8(1)
        for j, c in enumerate(chains):
            if c is None:
                self.o.u8(0)
            else:
                self.o.u8(1)
                self.chain(c, f"{where}, joint {j}", nj)

    def object(self, obj: dict) -> bytes:
        o, names = self.o, self.names
        joints = obj.get("joints") or []
        nj = len(joints)
        o.u8(nj, "joint count")
        if nj:
            for i, j in enumerate(joints):
                w = f"joint {i}"
                if not -1 <= j["parent"] < nj or j["parent"] == i:
                    raise XboxHgoError(f"{w}: invalid parent {j['parent']}")
                o.u8(j["flags"], f"{w}: flags")
                o.fs(j["local_matrix"], 16, f"{w}: local matrix")
                o.fs(j["inverse_bind_matrix"], 16, f"{w}: inverse bind matrix")
                o.fs(j["orient"], 16, f"{w}: orient")
                o.fs(j["locator_offset"], 3, f"{w}: locator_offset")
                o.i8(j["parent"], f"{w}: parent (at most 127)")
                o.u32(names.ref1(j["name"], j.get("name_offset")))
            for key, n in (("joint_slots", nj), ("locator_slots", len(obj.get("locators") or []))):
                slots = obj.get(key) or []
                o.u8(len(slots), f"number of {key}")
                for s in slots:
                    if s != 0xFF and not 0 <= s < n:
                        raise XboxHgoError(f"{key}: {s} is not a valid index (nor 255)")
                    o.u8(s, key)
            layers = obj.get("layers") or []
            o.u8(len(layers), "layer count")
            for li, layer in enumerate(layers):
                w = f"layer {li}"
                o.u32(names.ref1(layer["name"], layer.get("name_offset")))
                self.per_joint(layer.get("joint_objects"), w, nj)
                if layer.get("skin") is None:
                    o.u8(0)
                else:
                    o.u8(1)
                    self.chain(layer["skin"], f"{w}, skin", nj)
                self.per_joint(layer.get("blend_joint_objects"), f"{w} (blend)", nj)
                if layer.get("blend_skin") is None:
                    o.u8(0)
                else:
                    o.u8(1)
                    self.chain(layer["blend_skin"], f"{w}, blend skin", nj)
            locs = obj.get("locators") or []
            o.u8(len(locs), "locator count")
            for i, loc in enumerate(locs):
                o.u8(loc["joint"], f"locator {i}: joint")
                o.fs(loc["matrix"], 16, f"locator {i}: matrix")
                o.u32(names.ref1(loc["name"], loc.get("name_offset")))
            shadows = obj.get("shadows") or []
            o.i8(len(shadows), "shadow count (at most 127)")
            for i, sh in enumerate(shadows):
                w = f"shadow {i}"
                o.u8(len(sh["ellipsoids"]), w)
                for e in sh["ellipsoids"]:
                    o.fs(e["centre"] + e["y_axis"] + e["x_axis"] + e["z_axis"], 12, f"{w}: ellipsoid")
                o.u8(len(sh["cylinders"]), w)
                for c in sh["cylinders"]:
                    o.fs(c["centre"] + c["y_axis"] + c["x_axis"] + c["z_axis"], 14, f"{w}: cylinder")
                    pad = bytes(c.get("pad") or bytes(8))
                    if len(pad) != 8:
                        raise XboxHgoError(f"{w}: the cylinder pad is 8 bytes")
                    o.raw(pad)
                o.u8(len(sh["meshes"]), w)
                for m in sh["meshes"]:
                    for key in ("normals", "vertices"):
                        o.u32(len(m[key]))
                        for v in m[key]:
                            o.raw(SHADOW_VTX.pack(*v))
                o.u8(sh["joint"], f"{w}: joint")
        else:
            for key in ("layers", "locators", "shadows", "joint_slots", "locator_slots"):
                if obj.get(key):
                    raise XboxHgoError(f"an object without joints cannot have {key}: the game does not read them")
        b = obj["bounds"]
        o.fs([b["sphere_radius"], b["sphere_y"], *b["box_min"], *b["box_max"], b["cylinder_y"],
              b["cylinder_height"], b["cylinder_radius"]], 11, "bounds")
        body = bytes(o.b)
        n = obj.get("stored_length")
        if isinstance(n, int) and 0 <= n < len(body) and not any(body[n:]):
            body = body[:n]
        return body


def _chunk(tag: str, body: bytes, tail: bytes | None = None, container: bool = False) -> bytes:
    if tail is None:
        tail = bytes(_pad(8 + len(body)))
    n = 8 + len(body) + len(tail)
    return tag.encode("latin-1") + struct.pack("<i", -n if container else n) + body + tail


def write(doc: dict) -> bytes:
    """The .hgo bytes of a document (see the module docstring for what is recomputed)."""
    names = _NameTable(doc.get("names") or [], bool(doc.get("names_unterminated")))
    mtls = doc.get("materials") or []
    tails = doc.get("tails") or {}
    order = list(doc.get("order") or [])
    if not order:
        order = ["NTBL", "TST0", "MS00"] + (["TAS0"] if doc.get("texanims") else []) + ["HGO0"]
        if doc.get("collision") is not None:
            order.append("COLL")
        order += [c["tag"] for c in doc.get("other_chunks") or []]
    for tag, key in (("TAS0", "texanims"), ("HGO0", "object"), ("COLL", "collision"), ("TST0", "textures")):
        if doc.get(key) is not None and tag not in order:
            raise XboxHgoError(f"the document has {key} but the chunk order does not contain {tag}")
    bodies: dict = {}
    if "HGO0" in order:
        if doc.get("object") is None:
            raise XboxHgoError("the object (HGO0) is missing")
        bodies["HGO0"] = _ObjWriter(names, len(mtls)).object(doc["object"])
    if "TAS0" in order:
        if doc.get("texanims") is None:
            raise XboxHgoError("the chunk order contains TAS0 but the document has no texture animations")
        bodies["TAS0"] = _write_texanims(doc["texanims"], names, len(mtls))
    for i, m in enumerate(mtls):
        t = m.get("texture", -1)
        if not isinstance(t, int) or t < -1:
            raise XboxHgoError(f"material {i}: invalid texture {t!r} (-1 = none)")
    bodies["MS00"] = struct.pack("<I", len(mtls)) + b"".join(_write_material(m, i) for i, m in enumerate(mtls))
    bodies["NTBL"] = names.payload()
    out = bytearray()
    others = iter(doc.get("other_chunks") or [])
    seen = set()
    for tag in order:
        if tag in KNOWN:
            if tag in seen:
                raise XboxHgoError(f"chunk {tag} repeated in the order")
            seen.add(tag)
        if tag == "TST0":
            tex = doc.get("textures")
            if tex is None:
                raise XboxHgoError("the textures (TST0) are missing")
            out += _chunk("TST0", bytes(tex["data"]), b"", tex.get("container", True))
        elif tag == "COLL":
            if doc.get("collision") is None:
                raise XboxHgoError("the chunk order contains COLL but the document has no collision data")
            out += _chunk("COLL", bytes(doc["collision"]), tails.get("COLL", b""))
        elif tag in bodies:
            out += _chunk(tag, bodies[tag], tails.get(tag))
        else:
            c = next(others, None)
            if c is None or c["tag"] != tag:
                raise XboxHgoError(f"chunk {tag} in the order but not among other_chunks")
            out += _chunk(tag, bytes(c["data"]), b"", c.get("container", False))
    return ROOT + struct.pack("<i", -(8 + len(out))) + bytes(out) + bytes(doc.get("trailing") or b"")


# ---------------------------------------------------------------- building helpers

def new_material(texture: int = -1) -> dict:
    """A material with the retail defaults (opaque, alpha test >= 126, white diffuse, opacity 1)."""
    m = {"next": -1}
    m.update({k: 0 for k, _ in ATTRIB})
    m.update(filter=1, atst=5, aref=126, afail=1, ambient=[0.0, 0.0, 0.0], diffuse=[1.0, 1.0, 1.0], fx1=0, fx2=0,
             fx3=0, fx4=0, power=1.0, opacity=1.0, texture=texture, sort=0, fxid=0, special_id=0, k=0, l=0,
             texture_flags=0, umode=0, vmode=0, du=0.0, dv=0.0, su=0.0, sv=0.0)
    return m


def new_joint(name: str | None, parent: int = -1, local_matrix=None, inverse_bind_matrix=None) -> dict:
    """A joint with flags 1, an identity orient and no locator offset."""
    return {"name": name, "name_offset": None, "parent": parent, "flags": 1,
            "local_matrix": list(local_matrix or IDENTITY), "inverse_bind_matrix": list(inverse_bind_matrix or IDENTITY),
            "orient": list(IDENTITY), "locator_offset": [0.0, 0.0, 0.0]}


def new_mesh(material: int, positions, normals, uvs, triangles, colours=None, skin_joints=None,
             skin_weights=None) -> dict:
    """A mesh of one triangle list; skin_joints/skin_weights: per vertex, 3 each (pad with joint 0 weight 0)."""
    nv = len(positions)
    skin = None
    if skin_joints is not None:
        skin = {"per_vertex": True, "joints": [list(j) for j in skin_joints],
                "weights": [list(w) for w in skin_weights]}
    return {"material": material, "positions": [list(p) for p in positions], "normals": [list(n) for n in normals],
            "colours": list(colours) if colours is not None else [0xFF7F7F7F] * nv, "uvs": [list(u) for u in uvs],
            "control_points": [], "primitives": [{"type": TRIANGLE_LIST, "indices": [i for t in triangles for i in t]}],
            "skin": skin, "blend_shapes": []}


def meshes(doc: dict):
    """Every (layer index, part, joint or None, gobj index, mesh index, mesh) of the object."""
    obj = doc.get("object") or {}
    for li, layer in enumerate(obj.get("layers") or []):
        for part in ("joint_objects", "blend_joint_objects"):
            for j, chain in enumerate(layer.get(part) or []):
                for gi, g in enumerate(chain or []):
                    for mi, m in enumerate(g.get("meshes") or []):
                        yield li, part, j, gi, mi, m
        for part in ("skin", "blend_skin"):
            for gi, g in enumerate(layer.get(part) or []):
                for mi, m in enumerate(g.get("meshes") or []):
                    yield li, part, None, gi, mi, m


def triangles(prim: dict) -> list:
    """The triangles (index triples) of a primitive: a list as it is, a strip unrolled (degenerates dropped)."""
    idx = prim["indices"]
    if prim["type"] == TRIANGLE_LIST:
        return [tuple(idx[i:i + 3]) for i in range(0, len(idx) - 2, 3)]
    if prim["type"] == TRIANGLE_STRIP:
        out = []
        for i in range(len(idx) - 2):
            a, b, c = idx[i:i + 3]
            if a != b and b != c and a != c:
                out.append((a, b, c) if i % 2 == 0 else (b, a, c))
        return out
    return []


def problems(doc: dict) -> list[str]:
    """What the writer lets through (retail files have some of it) but a model should not have: indices past the
    vertices, references to missing joints, locators, materials or textures, children before their parents."""
    out = []
    obj = doc.get("object") or {}
    nj = len(obj.get("joints") or [])
    nloc = len(obj.get("locators") or [])
    ntex = len((doc.get("textures") or {}).get("items") or [])
    for i, j in enumerate(obj.get("joints") or []):
        if j["parent"] >= i:
            out.append(f"joint {i}: its parent {j['parent']} comes after it")
    for i, loc in enumerate(obj.get("locators") or []):
        if loc["joint"] >= nj:
            out.append(f"locator {i}: joint {loc['joint']} does not exist")
    for key, n in (("joint_slots", nj), ("locator_slots", nloc)):
        for s, v in enumerate(obj.get(key) or []):
            if v != 0xFF and v >= n:
                out.append(f"{key} {s}: {v} does not exist")
    for i, m in enumerate(doc.get("materials") or []):
        if m["texture"] >= ntex:
            out.append(f"material {i}: texture {m['texture']} does not exist ({ntex} textures)")
    for li, part, j, gi, mi, m in meshes(doc):
        where = f"layer {li} {part}{'' if j is None else f' joint {j}'} object {gi} mesh {mi}"
        nv = len(m["positions"])
        for k, p in enumerate(m["primitives"]):
            if p["indices"] and max(p["indices"]) >= nv:
                out.append(f"{where}, primitive {k}: index {max(p['indices'])} past the {nv} vertices")
    return out


# ---------------------------------------------------------------- summary

def summary(doc: dict) -> str:
    """A readable summary of a document."""
    lines = [f"chunks: {' '.join(doc['order'])}", f"names: {len(doc['names'])}"]
    tex = doc.get("textures")
    if tex:
        lines.append(f"textures: {len(tex['items'])} ({len(tex['data'])} bytes)")
    lines.append(f"materials: {len(doc['materials'])}")
    for i, m in enumerate(doc["materials"]):
        lines.append(f"  {i:3}: texture {m['texture']:3}  alpha {m['alpha']}  zmode {m['zmode']}  "
                     f"diffuse {', '.join(f'{x:.2f}' for x in m['diffuse'])}  opacity {m['opacity']:.2f}")
    ta = doc.get("texanims")
    if ta:
        lines.append(f"texture animations: {len(ta['anims'])}")
        for a in ta["anims"]:
            lines.append(f"  {a['name']}/{a['script']}: material {a['material']}, frames {a['frames']}")
    obj = doc.get("object")
    if obj:
        js = obj["joints"]
        lines.append(f"joints: {len(js)}")
        for i, j in enumerate(js):
            t = j["local_matrix"][12:15]
            lines.append(f"  {i:3} {j['name'] or '-':24} parent {j['parent']:3}  flags {j['flags']}  "
                         f"pos {t[0]:.3f} {t[1]:.3f} {t[2]:.3f}")
        if obj["joint_slots"]:
            lines.append(f"joint slots: {obj['joint_slots']}")
        if obj["locator_slots"]:
            lines.append(f"locator slots: {obj['locator_slots']}")
        for li, layer in enumerate(obj["layers"]):
            lines.append(f"layer {li}: {layer['name']}")
        for li, part, j, gi, mi, m in meshes(doc):
            ntri = sum(len(triangles(p)) for p in m["primitives"])
            extra = []
            if m["skin"]:
                extra.append("skinned")
            if m["blend_shapes"]:
                extra.append(f"{len(m['blend_shapes'])} blend shapes")
            lines.append(f"  layer {li} {part}{'' if j is None else f' joint {j}'} object {gi} mesh {mi}: "
                         f"material {m['material']}, {len(m['positions'])} vertices, {ntri} triangles"
                         + (f" ({', '.join(extra)})" if extra else ""))
        for i, loc in enumerate(obj["locators"]):
            lines.append(f"locator {i}: {loc['name']} on joint {loc['joint']}")
        if obj["shadows"]:
            lines.append(f"shadows: {len(obj['shadows'])} (joints {[s['joint'] for s in obj['shadows']]})")
        b = obj["bounds"]
        lines.append(f"bounds: sphere r {b['sphere_radius']:.3f} y {b['sphere_y']:.3f}, box "
                     f"{[round(x, 3) for x in b['box_min']]} - {[round(x, 3) for x in b['box_max']]}")
        if "stored_length" in obj:
            lines.append(f"short HGO0: {obj['stored_length']} bytes in the file (the rest read as zeros)")
    return "\n".join(lines)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: python -m crashwoc_xbox.formats.hgo FILE.hgo")
        return 2
    data = Path(argv[0]).read_bytes()
    try:
        doc = read(data)
    except XboxHgoError as e:
        print(f"error: {e}")
        return 1
    print(summary(doc))
    for p in problems(doc):
        print("warning:", p)
    print("rewrite identical:", "yes" if write(doc) == data else "NO")
    return 0


if __name__ == "__main__":
    sys.exit(main())
