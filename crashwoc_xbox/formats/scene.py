"""The scenes of the Xbox Crash Bandicoot: The Wrath of Cortex (.nux, root NUX0, and .nus, root GSC0): bytes to a
plain-data document and back, byte-identical for every retail file of the NTSC disc and of the 2002-07-22 demo, and
writable after changes (geometry, sprites, instances, specials, splines, materials, textures, texture and
instance animations).

    python -m crashwoc_xbox.formats.scene FILE   # a summary, the problems found, whether it is rewritten identically

FILE is a .nux or a .nus. Everything below was read from the NTSC executable (default.xbe, base 0x10000; function
names from a symbol list of the executable, structure names from the nu3d headers nugscn.h, nugobj.h, nuanim.h) and
checked with code against all the .nux/.nus files of both copies. hgo.py describes the records the two formats share
(names, materials, texture animations, the GSC0 geometry) and this module uses its functions for them.

Reading primitives and chunks
-----------------------------
NuFileRead 0x97b00, NuFileReadInt 0x97bf0, NuFileReadChar 0x97c30, NuFileReadFloat 0x97bc0: little endian, no
offsets or pointers in the stream. Chunks: tag (4 bytes), int32 size counting the 8-byte header, payload; a negative
size marks a container. NuFileBlkRead 0x97c50 begins a chunk and returns its tag (0 ends the loop), NuFileEndBlkRead
0x97ce0 seeks to the chunk's end, so whatever a reader leaves unread is skipped.

NuSceneLoad 0xa9f60 opens the file; the root switch at 0xa9ff0 (tag test near 0xaa004) sends GSC0 to
ReadNuIFFGScene 0xa9d40 and NUX0 to ReadNuIFFGScene_NUX20 0xa9750. Both loop over the root's children by tag until a
tag of 0, then call NuSceneMtlUpdate 0xa85c0 and, if a TAS0 was seen (its position kept by 0x97720), seek back to it
(0x97a60) and call ReadNuIFFTexAnimSet 0x38c20. GSC0 also calls 0xa9490 (below). The tags (both roots unless noted):

    NTBL  inline (0xa9895 / 0xa9e85)     u32 size, size bytes of NUL-terminated names -> nugscn 0x34
    TST0  NUX0: 0xaee70, GSC0: 0xa83c0   the textures (textures.py); kept here as an opaque blob
    MS00  ReadNuIFFMaterialSet 0xa8520   the materials (u32 count, count * 0x54 numtl_XBOX_s, as in .hgo)
    TAS0  ReadNuIFFTexAnimSet 0x38c20    the texture animations (as in .hgo), read after everything else
    LDIR  0xa8740                        per-vertex light directions (GSC0 files only)
    GST0  NUX0: ReadNuIFFGobjSet 0xaf330, GSC0: ReadGobjSet 0xa9bf0      the geometry objects
    INST  0xa9340                        the instances (and their animation state) -> nugscn 0x18/0x1c/0x44
    SPEC  0xa93d0                        the special objects -> nugscn 0x20/0x24
    SST0  0xa87a0                        the splines -> nugscn 0x2c (count), 0x28 (data), 0x30 (headers)
    ALIB  ReadNuIFFAnimationLibrary 0xa86b0   the animations of the animated instances -> nugscn 0x4c/0x48
    INC0  0xa82d0, INID (u32 n, n * i16 -> nugscn 0x50/0x54)    handled by the loader, in no retail file
    SPHE  not handled by either loader (.nus only): skipped by the game, kept and decoded for information
    other / tag 0: an unknown tag is skipped; a tag of 0 ends the loop (see "end marker")

Retail order: NUX0 { NTBL, TST0, MS00, [TAS0], GST0, INST, [ALIB], [SPEC], SST0 } and GSC0 { NTBL, TST0(-), MS00,
[TAS0], [LDIR], GST0, INST, [ALIB], [SPEC], SST0, [SPHE] }. TST0 is a positive-size chunk in .nux, a container in
.nus (the sign is kept).

Padding and tails
-----------------
GSC0 chunks are padded with zeros to a payload multiple of 4. NUX0 chunks are not padded, except ALIB: its payload
is padded with zeros to a multiple of 4 and then holds a copy of the next chunk's 8-byte header (the real header
follows at the chunk's end; the exporter counted it twice). The writer rebuilds those tails (the copy from the next
chunk as written); a chunk whose bytes after its content differ from that (old .nux files: japlogos, logos,
oldwumpa carry stale bytes there) keeps them in doc["tails"].

End marker: two NTSC .nux (japlogos, oldwumpa) and three demo .nux (japlogos, logos, oldwumpa) end the NUX0 payload
with a chunk tag of 0 and a meaningless size (8 bytes: 00000000 6d010500); the loader stops there. The bytes from
that tag to the root's end are doc["end_marker"].

NTBL - names
------------
As in .hgo (hgo.py). Scene records refer to names by plain byte offsets (0-based): specials, splines, texture
animations. The document keeps the names as a list and each reference keeps the offset it was read from.

TST0 - textures
---------------
NUX0: 0xaee70 reads TSH0 { u32 count } and count TXM0 { u32 type, width, height, levels, alpha, levels of Xbox
surface data, palette } (D3D textures); GSC0: 0xa83c0, the .hgo layout. See textures.py (texsets, replace_texset,
decode, encode). The document keeps the payload (textures.data) and lists the headers (textures.items).

MS00 - materials
----------------
u32 count, count * 0x54 numtl_XBOX_s read by NuMtlRead 0x9eeb0: identical to .hgo (hgo._read_material).

TAS0 - texture animations
-------------------------
Identical to .hgo (hgo._read_texanims / _write_texanims): u32 count, u32 unused, count * 0x20 nutexanim_s
(name and script are plain NTBL offsets, material an MS00 index), u32 nframes, nframes * i16 texture indices.

GST0 - geometry objects, NUX0 layout (ReadNuIFFGobjSet 0xaf330 -> ReadNuIFFGeomDef 0xaf1b0)
------------------------------------------------------------------------------------------
    u32 nobjects (nugscn 0x10; gobjs 0x14), nobjects * object:
        u32 ngobjs                        -> nugobj 0x48. The loader creates one nugobj (NuGobjCreate 0x99b70, 0x64
                                             bytes, next_gobj 0) and walks next_gobj for the following ones, so more
                                             than 1 would write through a null pointer: every retail object has 1.
        ngobjs * gobj:
            u32 type                      -> 0x08
            f32 radius, radius_sq         -> 0x14 r, 0x18 r2: the largest distance of a vertex from the object's
                                             origin (0,0,0), and its square (all retail objects)
            f32[3] box_min, box_max       -> 0x1c, 0x28: the vertex extents (type 0; face-on sets are wider)
            f32[3] centre                 -> 0x34: the middle of the box
            f32 centre_radius             -> 0x40: sqrt(centre_radius_sq) times the largest scale among the
                                             object's static instances (36221 of 37277 retail gobjs), kept as read
            f32 centre_radius_sq          -> 0x44: the largest squared distance of a vertex from the centre (all)
            u32 dynamic                   -> 0x60: 1 on some objects only used by animated / special instances
                                             (the GSC0 loader computes the same field in 0xa9490); kept as read
            type 0 (meshes): f32[3] origin (0x50; zero in every file), u32 nmeshes, nmeshes * geom (0xaf0a0):
                u32 material              MS00 index (-> nugeom 0x08 / 0x04)
                u32 nvertices             -> 0x14
                u32 ntangents             0 or nvertices: then the vertex buffer is created by 0x9a1e0, else 0x9a1a0
                nvertices * NUVTX_TC1     36 bytes: f32[3] position, f32[3] normal, u32 colour 0xAARRGGBB, f32[2] uv
                ntangents * 24 bytes      f32[3], f32[3] a vertex (read into a second buffer, 0x9a270). Every retail
                                          mesh that has them uses a material with fxid 4 or 135 (bump mapping):
                                          taken to be tangent and binormal (the names are a guess)
                u32 nprims, nprims * primitive:
                    u32 type (5 triangle list, 6 triangle strip), u32 n (NuPrimCreate 0x9a460(n, type)),
                    n * u16 vertex indices, 32 bytes read into the Xbox nuprim at 0x1c (zero in every file)
            type 1 (face-on sprites): u32 nsets, nsets * { u32 material, u32 n, u32 faceon_type, f32 radius,
                n * nufaceon_s (f32[3] point, f32 width, f32 height, u32 colour) }   (as in .hgo)
            other types: nothing more

GST0 - geometry objects, GSC0 layout (ReadGobjSet 0xa9bf0 -> ReadNuIFFGeom 0xa9960)
-----------------------------------------------------------------------------------
    u32 nobjects, nobjects * gobj chain exactly as the .hgo geometry (hgo.py: u32 count, gobjs of type 0 with
    origin and meshes - material, NUVTX_TC1 vertices, control points, primitives, skin, blend shapes - or type 1
    face-on sets). No bounds are stored: the loader computes them (0x96dc0, 0x9b290).
    The triangle strips (type 6) of every .nus are sequences of length-prefixed runs - n, n indices, n, ... - (the
    PS2 exporter's layout; all 17284 retail strips parse so, each run's indices below the vertex count) while
    ReadNuIFFGeomPrim 0xa9680 copies the indices as they are into a D3D index buffer: the Xbox game would draw
    them wrong, so the .nus files are most likely leftovers it does not load (each has a .nux of the same scene).
    The .nux strips are plain D3D strips, the runs joined by repeated indices; their triangles are the same as the
    .nus runs' (17163 of 17171 meshes compared; 7145 differ in winding where a run has an odd length).

LDIR - light directions (GSC0; 0xa8740)
---------------------------------------
    u32 word0, u32 n, u32 word2, u32 word3 (the three words are 0 in every file), n * f32[3]
n is the total vertex count of the GST0 meshes: ReadNuIFFGeom hands each geom, in file order, to 0x9b110, which
takes the next nvertices directions and, when the material's effect (0xb63f0) is 0x15, writes them over the vertex
normals; other geoms just skip theirs. The document keeps them per mesh (mesh["light_dirs"]); a mesh without them
gets its normals on write.

INST - instances (0xa9340)
--------------------------
    u32 n, n * nuinstance_s (0x50):
        0x00 f32[16] matrix (row vectors, translation in the last row, like the PS2's)
        0x40 i32 object (GST0 index)     0x44 u32 flags: bit 0 visible, 1 onscreen, 2 visitest, 3 isanimated
        0x48 u32 anim: non-zero (a stale exporter pointer) when the instance has an animation state
        0x4c i16 room_group, 0x4e i8 special_flag (the SPEC loader sets it to 1), 0x4f u8 pad
    u32 nanims, nanims * nuinstanim_s (0x60), given in order to the instances whose anim word is not 0:
        0x00 f32[16] matrix (the loader overwrites it with the instance's), 0x40 f32 tfactor, tfirst, tinterval,
        ltime, 0x50 u32 flags (bit 0 playing, 1 backwards, 2 waiting, 3 repeating, 4 oscillate), 0x54 u32[2] ipad,
        0x5c u8 anim_ix (ALIB index), 0x5d 3 pad bytes
0xa9490 (GSC0 only, runtime): for each object, 1 at nugobj 0x60 when an instance is special or animated, and the
centre radius scaled by the largest scale of its static instances.

SPEC - special objects (0xa93d0)
--------------------------------
    u32 n, n * nuspecial_s (0x50): 0x00 f32[16] matrix, 0x40 i32 instance, 0x44 u32 name (NTBL offset), 0x48 i32
    flags, 0x4c u32 pad
The loader copies the instance's matrix over the special's (equal in every retail file: derived on write), turns
the index and the offset into pointers and sets the instance's special_flag. flags and pad hold exporter garbage in
most records: kept as read.

SST0 - splines (0xa87a0)
------------------------
    u32 nsplines, u32 size, size bytes: nsplines * { i16 len, i16 ptsize (0 in the files; the loader sets 12),
    i32 name (NTBL offset; the loader reads only its low i16), len * f32[3] points }

ALIB - animation library (ReadNuIFFAnimationLibrary 0xa86b0)
------------------------------------------------------------
    u8 count (-> nugscn 0x4c), count * { u8 present; if present: NuAnimDataRead 0x92540 }
    animation data: u32 size, size bytes of node names; f32 time; u32 nchunks, nchunks * nuanimdatachunk_s:
        u32 numnodes, u32 nkeys, nkeys * nuanimkey_s (f32 time, dtime, c, d), u32 ncurves, ncurves *
        nuanimcurve_s (u32 mask, u32 animkeys (stale pointer), u32 numkeys, u32 flags), numnodes * curve set:
        i8 n; if not 0: u32 flags, n * f32 constants
    After reading, every constant equal to FLT_MAX (0x7f7fffff) takes the next curve record, and each curve record
    the next numkeys keys (every retail chunk has exactly as many FLT_MAX constants as curves). Some key words are
    signalling NaNs (garbage): they are kept as RawF32 objects, which write back bit for bit.
    The layout is the .ani one (formats/anim.py) streamed: 32-frame chunks, a mask bit per keyed frame, Hermite
    keys; node 0 drives the instances, its channels tx, ty, tz, rx, ry, rz (radians), sx, sy, sz.

How the game moves an animated instance (the scene update at 0x37340, once per instance each frame): only when
its flags have bits 0 and 2 and it has an anim state; when playing, ltime += dt * tfactor, wrapped or held by the
repeating / oscillate / backwards bits against the entry's time (tinterval waits between runs). 0x90be0 finds the
chunk of the time, 0x91dc0 builds the matrix from node 0: NuMtxSetRotateXYZ 0xa1270 of rx, ry, rz (each times
10430.378 to the 65536 steps of the trig table) when its setflags have bit 0, else the identity; each row scaled
by sx, sy, sz (0xa0e10) when bit 3; tx, ty, tz added (0xa0c70); then elements 2, 6, 8, 9, 11, 14 negated (Z
mirrored on both sides, as for joints). The result goes to the anim state's matrix and 0xa0c70 adds the instance's
translation. The instance's own rotation and scale are not used: its stored matrix is the exporter's snapshot of
some frame of the animation (anim_matrix() gives the game's).

SPHE - instance spheres (.nus only, not read by the game)
---------------------------------------------------------
    u32 word0, u32 n (the instance count in every file), u32 word2, u32 word3, n * f32[4] (centre, radius)

The document
------------
    root           "NUX0" | "GSC0"
    order          chunk tags in file order (unknown ones too)
    names          [str] (NTBL); names_unterminated?: True
    textures       {data: bytes, container: bool, items: [{type, width, height, levels[, alpha]}] (information)}
    materials      [material] (hgo's keys)
    texanims       hgo's texanims dict | None
    objects        [chain]; chain [gobj]
      NUX0 gobj    {type, radius, radius_sq, box_min[3], box_max[3], centre[3], centre_radius, centre_radius_sq,
                    dynamic, origin[3] + meshes: [mesh] (type 0) | faceon_sets: [...] (type 1)}
      NUX0 mesh    {material, positions [[x,y,z]], normals [[x,y,z]], colours [0xAARRGGBB], uvs [[u,v]],
                    tangents None | [[tx,ty,tz,bx,by,bz]], primitives [{type, indices[, extra (32 bytes)]}]}
      GSC0 gobj    hgo's gobj; its meshes carry light_dirs [[x,y,z]] when the file has LDIR
      faceon set   {material, faceon_type, radius, faceons: [{point[3], width, height, colour}]}
    light_words    [word0, word2, word3] of LDIR (when present)
    instances      [{matrix[16], object, flags, anim_word, room_group, special_flag, pad, anim: None | {matrix[16],
                     tfactor, tfirst, tinterval, ltime, flags, ipad[2], anim_ix, pad (3 bytes)}}]
    specials       [{name, name_offset, instance, flags, pad}]
    splines        [{name, name_offset, ptsize, points [[x,y,z]]}]
    animations     None | [None | {node_names: bytes, time, chunks: [{keys [[4 f32]], curves [[mask, animkeys,
                     numkeys, flags]], nodes [None | {flags, constants [f32]}]}]}]
    spheres        None | {words: [word0, word2, word3], spheres [[x,y,z,r]]}
    other_chunks   [{tag, data, container}];  tails {tag: bytes};  end_marker bytes;  trailing bytes

Derived on write: every chunk size and the root size, the padding (and the NUX0 ALIB copy of the next header),
NTBL's size and the name offsets (hgo's rule: the offset as read if the name is still there, else the first
copy, else appended), every count (objects, gobjs, meshes, vertices, tangents, primitives and indices, face-ons,
instances, animation states, specials, splines and the spline data size, points, LDIR's n and its directions from
the meshes, animation library entries, chunks, keys, curves, curve sets, SPHE's n), each special's matrix (its
instance's), an instance's anim word (0 without anim; with one, the word as read or 1). Kept as read: every value,
the stored bounds of the NUX0 gobjs (update_bounds() recomputes them), stale words (anim words, curve animkeys,
specials' flags/pad), unknown chunks, non-default tails, the end marker.

For a viewer: geometry(doc) gives, per object, its meshes as positions / normals / uvs / colours (r, g, b, a bytes)
/ triangles and material (GSC0 strips decoded as runs), and its face-on sets; instances(doc) gives (matrix[16],
object, flags) per instance. Editing: update_bounds() after moving NUX0 vertices or sprites, new_instance(),
new_mesh(), new_object(), and these, which change the document in place:

    set_material(doc, i, **fields), add_material(doc, copy_of)          MATERIAL_KEYS are the fields
    texture_set(doc), set_texture_set(doc, ts), replace_texture(doc, i, tex), add_texture(doc, w, h, rgba)
    texanims(doc), set_texanims(doc, [{name, script, material, frames}])
    set_instance(doc, n, matrix=, visible=, obj=), add_instance(doc, obj, matrix, copy_of=), delete_instance(doc, n)
    add_special(doc, n, name), rename_special(doc, k, name), remove_special(doc, k)
    set_splines(doc, [{name, points}])
    inst_anims(doc), set_inst_anim(doc, n, key, value)                  speed, first, interval, start, flags, anim
    anim_curves(doc, ix), set_anim_curves(doc, ix, anim), animate_instance(doc, n, ix)   anim dicts of formats/anim.py
    inst_anim_matrix(doc, n, frame)                                     the game's matrix of an animated instance
    sprites(doc, obj), set_sprites(doc, obj, sets)

A new chunk (TAS0, SPEC, ALIB) goes where the retail order has it; removing every texture animation drops TAS0.
"""
from __future__ import annotations

import copy
import math
import struct
import sys
from pathlib import Path

from . import hgo

ROOTS = (b"NUX0", b"GSC0")
KNOWN = ("NTBL", "TST0", "MS00", "TAS0", "LDIR", "GST0", "INST", "SPEC", "SST0", "ALIB", "SPHE")
MATERIAL = hgo.MATERIAL
VERTEX = hgo.VERTEX
FACEON = hgo.FACEON
INSTANCE = struct.Struct("<16fiIIhbB")        # nuinstance_s, 0x50
INSTANIM = struct.Struct("<16f4fI2iB3s")      # nuinstanim_s, 0x60
SPECIAL = struct.Struct("<16fiIiI")           # nuspecial_s, 0x50
GOBJ_HEAD = struct.Struct("<2f3f3f3f2fI")     # the NUX0 gobj header after the type
TANGENT = struct.Struct("<6f")
FLT_MAX = 0x7F7FFFFF
TRIANGLE_LIST, TRIANGLE_STRIP = hgo.TRIANGLE_LIST, hgo.TRIANGLE_STRIP


class XboxSceneError(ValueError):
    pass


def _pad(n: int) -> int:
    return -n % 4


def _f32_bits(x) -> int:
    if isinstance(x, RawF32):
        return x.bits
    return struct.unpack("<I", struct.pack("<f", x))[0]


class RawF32:
    """A float32 that a Python float would not give back bit for bit (a signalling NaN: converting it to double
    sets its quiet bit). Retail ALIB data has some among its garbage words."""
    __slots__ = ("bits",)

    def __init__(self, bits: int):
        self.bits = bits

    def __eq__(self, other) -> bool:
        return isinstance(other, RawF32) and other.bits == self.bits

    def __hash__(self) -> int:
        return hash(self.bits)

    def __float__(self) -> float:
        return float("nan")

    def __repr__(self) -> str:
        return f"RawF32({self.bits:#010x})"

    def __reduce__(self):
        return RawF32, (self.bits,)


def _f32s_exact(b: bytes) -> list:
    """The floats of b, a RawF32 for any that a float would not write back identically."""
    vals = list(struct.unpack(f"<{len(b) // 4}f", b))
    for i, v in enumerate(vals):
        if v != v and struct.pack("<f", v) != b[4 * i:4 * i + 4]:
            vals[i] = RawF32(struct.unpack_from("<I", b, 4 * i)[0])
    return vals


def _pack_f32s(vals, n: int, what: str) -> bytes:
    if len(vals) != n:
        raise XboxSceneError(f"{what}: {n} numbers needed, {len(vals)} given")
    try:
        return b"".join(struct.pack("<I", v.bits) if isinstance(v, RawF32) else struct.pack("<f", v) for v in vals)
    except struct.error:
        raise XboxSceneError(f"{what}: not numbers: {vals!r}") from None


# ---------------------------------------------------------------- reading

class _In:
    """A chunk payload read field by field; reading past its end is an error."""

    def __init__(self, d: bytes, where: str):
        self.d, self.o, self.where = d, 0, where

    def raw(self, n: int) -> bytes:
        if n < 0 or self.o + n > len(self.d):
            raise XboxSceneError(f"{self.where}: read past the end of the chunk at {self.o:#x}")
        b = self.d[self.o:self.o + n]
        self.o += n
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
        if n * size > len(self.d) - self.o:
            raise XboxSceneError(f"{self.where}: impossible count {n} at {self.o - 4:#x}")
        return n


def _children(d: bytes, start: int, end: int) -> tuple[list, int]:
    """(tag, container, payload offset, chunk end) of each child; stops at a tag of 0. Also the stop offset."""
    out = []
    o = start
    while o + 8 <= end:
        if d[o:o + 4] == bytes(4):
            break
        tag = d[o:o + 4].decode("latin-1")
        size = struct.unpack_from("<i", d, o + 4)[0]
        n = abs(size)
        if n < 8 or o + n > end:
            raise XboxSceneError(f"chunk {tag!r} at {o:#x}: invalid size {size}")
        out.append((tag, size < 0, o + 8, o + n))
        o += n
    return out, o


def _read_materials(body: bytes) -> tuple[list, int]:
    if len(body) < 4:
        raise XboxSceneError("truncated MS00")
    n = struct.unpack_from("<I", body)[0]
    if 4 + n * MATERIAL.size > len(body):
        raise XboxSceneError(f"MS00: {n} materials do not fit in the chunk")
    return [hgo._read_material(body[4 + i * MATERIAL.size:4 + (i + 1) * MATERIAL.size]) for i in range(n)], \
        4 + n * MATERIAL.size


def _read_nux_mesh(r: _In) -> dict:
    mesh: dict = {"material": r.u32()}
    nv = r.count(r.u32(), VERTEX.size)
    nt = r.u32()
    pos, nrm, col, uv = [], [], [], []
    for v in VERTEX.iter_unpack(r.raw(nv * VERTEX.size)):
        pos.append(list(v[0:3]))
        nrm.append(list(v[3:6]))
        col.append(v[6])
        uv.append(list(v[7:9]))
    mesh.update(positions=pos, normals=nrm, colours=col, uvs=uv)
    if nt:
        if nt != nv:
            raise XboxSceneError(f"{r.where}: {nt} tangents for {nv} vertices")
        mesh["tangents"] = [list(t) for t in TANGENT.iter_unpack(r.raw(nv * TANGENT.size))]
    else:
        mesh["tangents"] = None
    prims = []
    for _ in range(r.count(r.u32(), 40)):
        t = r.u32()
        c = r.count(r.u32(), 2)
        p = {"type": t, "indices": list(struct.unpack(f"<{c}H", r.raw(2 * c)))}
        extra = r.raw(32)
        if any(extra):
            p["extra"] = extra
        prims.append(p)
    mesh["primitives"] = prims
    return mesh


def _read_faceon_sets(r) -> list:
    sets = []
    for _ in range(r.count(r.u32(), 16)):
        mtl, n, ft, rad = r.u32(), r.u32(), r.u32(), r.f32()
        faceons = [{"point": list(f[0:3]), "width": f[3], "height": f[4], "colour": f[5]}
                   for f in FACEON.iter_unpack(r.raw(r.count(n, FACEON.size) * FACEON.size))]
        sets.append({"material": mtl, "faceon_type": ft, "radius": rad, "faceons": faceons})
    return sets


def _read_nux_objects(body: bytes) -> tuple[list, int]:
    r = _In(body, "GST0")
    objects = []
    for _ in range(r.count(r.u32(), 4)):
        chain = []
        for _ in range(r.count(r.u32(), 4 + GOBJ_HEAD.size)):
            t = r.u32()
            h = GOBJ_HEAD.unpack(r.raw(GOBJ_HEAD.size))
            g: dict = {"type": t, "radius": h[0], "radius_sq": h[1], "box_min": list(h[2:5]),
                       "box_max": list(h[5:8]), "centre": list(h[8:11]), "centre_radius": h[11],
                       "centre_radius_sq": h[12], "dynamic": h[13]}
            if t == 0:
                g["origin"] = r.fs(3)
                g["meshes"] = [_read_nux_mesh(r) for _ in range(r.count(r.u32(), 16))]
            elif t == 1:
                g["faceon_sets"] = _read_faceon_sets(r)
            chain.append(g)
        objects.append(chain)
    return objects, r.o


def _read_gsc_objects(body: bytes) -> tuple[list, int]:
    r = hgo._In(body)
    try:
        n = r.count(r.u32(), 4)
        objects = [hgo._read_chain(r) for _ in range(n)]
    except hgo.XboxHgoError as e:
        raise XboxSceneError(f"GST0: {e}") from None
    if r.o > len(body):
        raise XboxSceneError("GST0: geometry past the end of the chunk")
    return objects, r.o


def _gsc_meshes(objects: list):
    for chain in objects:
        for g in chain:
            for m in g.get("meshes") or []:
                yield m


def _read_ldir(body: bytes) -> tuple[list, list, int]:
    r = _In(body, "LDIR")
    w0, n, w2, w3 = r.u32(), r.u32(), r.u32(), r.u32()
    r.count(n, 12)
    dirs = [list(v) for v in struct.iter_unpack("<3f", r.raw(12 * n))]
    return [w0, w2, w3], dirs, r.o


def _read_instances(body: bytes) -> tuple[list, int]:
    r = _In(body, "INST")
    n = r.count(r.u32(), INSTANCE.size)
    insts = []
    for _ in range(n):
        v = INSTANCE.unpack(r.raw(INSTANCE.size))
        insts.append({"matrix": list(v[0:16]), "object": v[16], "flags": v[17], "anim_word": v[18],
                      "room_group": v[19], "special_flag": v[20], "pad": v[21], "anim": None})
    na = r.count(r.u32(), INSTANIM.size)
    animated = [i for i in insts if i["anim_word"]]
    if na != len(animated):
        raise XboxSceneError(f"INST: {na} animation states for {len(animated)} animated instances")
    for inst in animated:
        v = INSTANIM.unpack(r.raw(INSTANIM.size))
        inst["anim"] = {"matrix": list(v[0:16]), "tfactor": v[16], "tfirst": v[17], "tinterval": v[18],
                        "ltime": v[19], "flags": v[20], "ipad": [v[21], v[22]], "anim_ix": v[23], "pad": v[24]}
    return insts, r.o


def _read_specials(body: bytes, names, insts: list) -> tuple[list, int]:
    r = _In(body, "SPEC")
    out = []
    for k in range(r.count(r.u32(), SPECIAL.size)):
        v = SPECIAL.unpack(r.raw(SPECIAL.size))
        s: dict = {}
        hgo._named(s, names, v[17], False)
        s.update(instance=v[16], flags=v[18], pad=v[19])
        if not 0 <= v[16] < len(insts):
            raise XboxSceneError(f"SPEC {k}: instance {v[16]} does not exist")
        if list(v[0:16]) != insts[v[16]]["matrix"]:
            s["matrix"] = list(v[0:16])     # never in retail files: the loader copies the instance's anyway
        out.append(s)
    return out, r.o


def _read_splines(body: bytes, names) -> tuple[list, int]:
    r = _In(body, "SST0")
    n, size = r.u32(), r.u32()
    start = r.o
    out = []
    for _ in range(r.count(n, 8)):
        ln, ps, name = struct.unpack("<hhi", r.raw(8))
        if ln < 0:
            raise XboxSceneError(f"SST0: spline of {ln} points")
        s: dict = {}
        hgo._named(s, names, name, False)
        s.update(ptsize=ps, points=[list(p) for p in struct.iter_unpack("<3f", r.raw(12 * ln))])
        out.append(s)
    if r.o - start != size:
        raise XboxSceneError(f"SST0: the splines take {r.o - start} bytes, the chunk declares {size}")
    return out, r.o


def _read_animdata(r: _In) -> dict:
    n = r.count(r.u32(), 1)
    a: dict = {"node_names": r.raw(n), "time": _f32s_exact(r.raw(4))[0], "chunks": []}
    for _ in range(r.count(r.u32(), 12)):
        nn = r.count(r.u32(), 1)
        flat = _f32s_exact(r.raw(16 * r.count(r.u32(), 16)))
        keys = [flat[i:i + 4] for i in range(0, len(flat), 4)]
        curves = [list(c) for c in struct.iter_unpack("<4I", r.raw(16 * r.count(r.u32(), 16)))]
        nodes = []
        for _ in range(nn):
            c = r.i8()
            if c:
                if c < 0:
                    raise XboxSceneError(f"ALIB: curve set of {c} curves")
                nodes.append({"flags": r.u32(), "constants": _f32s_exact(r.raw(4 * c))})
            else:
                nodes.append(None)
        a["chunks"].append({"keys": keys, "curves": curves, "nodes": nodes})
    return a


def _read_alib(body: bytes) -> tuple[list, int]:
    r = _In(body, "ALIB")
    out = [_read_animdata(r) if r.u8() else None for _ in range(r.u8())]
    return out, r.o


def _read_spheres(body: bytes) -> tuple[dict, int]:
    r = _In(body, "SPHE")
    w0, n, w2, w3 = r.u32(), r.u32(), r.u32(), r.u32()
    spheres = [list(s) for s in struct.iter_unpack("<4f", r.raw(16 * r.count(n, 16)))]
    return {"words": [w0, w2, w3], "spheres": spheres}, r.o


def _texture_items(data: bytes, offset: int, root: str) -> list:
    try:
        from . import textures
        ts = textures.parse_texset(data, offset, textures.NUX if root == "NUX0" else textures.HGO)
    except Exception:  # noqa: BLE001 - the list is information only
        return []
    out = []
    for t in ts.textures:
        item = {"type": t.type, "width": t.width, "height": t.height, "levels": t.levels}
        if root == "NUX0":
            item["alpha"] = t.alpha
        out.append(item)
    return out


def _default_tail(root: str, tag: str, used: int, next_header: bytes | None) -> bytes:
    if root == "GSC0":
        return bytes(_pad(used))
    if tag == "ALIB":
        return bytes(_pad(used)) + (next_header or b"")
    return b""


def read(data: bytes) -> dict:
    """The document of a .nux or .nus file (see the module docstring)."""
    data = bytes(data)
    if len(data) < 8 or data[:4] not in ROOTS:
        raise XboxSceneError("not an Xbox scene: no NUX0 or GSC0 chunk")
    root = data[:4].decode()
    size = struct.unpack_from("<i", data, 4)[0]
    if size >= 0 or -size < 8 or -size > len(data):
        raise XboxSceneError(f"{root}: invalid size {size} (file of {len(data)} bytes)")
    end = -size
    kids, stop = _children(data, 8, end)
    doc: dict = {"root": root, "order": [], "names": [], "textures": None, "materials": [], "texanims": None,
                 "objects": [], "instances": [], "specials": [], "splines": [], "animations": None,
                 "spheres": None, "other_chunks": [], "tails": {}}
    if stop < end:
        doc["end_marker"] = data[stop:end]
    if end < len(data):
        doc["trailing"] = data[end:]
    tags = [k[0] for k in kids]
    for tag in KNOWN:
        if tags.count(tag) > 1:
            raise XboxSceneError(f"repeated chunk {tag}")
    bodies = {tag: data[o:e] for tag, _, o, e in kids}
    table = b""
    if "NTBL" in bodies:
        b = bodies["NTBL"]
        n = struct.unpack_from("<I", b)[0] if len(b) >= 4 else 0
        table = b[4:4 + n]
        if len(table) < n:
            raise XboxSceneError("NTBL: truncated name table")
    names = hgo._Names(table)
    light_dirs = None
    insts: list = []
    if "INST" in bodies:
        insts, _ = _read_instances(bodies["INST"])
    for i, (tag, container, o, e) in enumerate(kids):
        body = data[o:e]
        doc["order"].append(tag)
        used = None
        try:
            if tag == "NTBL":
                parts = table.split(b"\0")
                if table.endswith(b"\0"):
                    parts = parts[:-1]
                elif table:
                    doc["names_unterminated"] = True
                doc["names"] = [p.decode("latin-1") for p in parts] if table else []
                used = 4 + len(table)
            elif tag == "TST0":
                doc["textures"] = {"data": body, "container": container,
                                   "items": _texture_items(data, o - 8, root)}
            elif tag == "MS00":
                doc["materials"], used = _read_materials(body)
            elif tag == "TAS0":
                doc["texanims"], used = hgo._read_texanims(body, names)
            elif tag == "LDIR" and root == "GSC0":
                doc["light_words"], light_dirs, used = _read_ldir(body)
            elif tag == "GST0":
                doc["objects"], used = (_read_nux_objects if root == "NUX0" else _read_gsc_objects)(body)
            elif tag == "INST":
                doc["instances"], used = _read_instances(body)
            elif tag == "SPEC":
                doc["specials"], used = _read_specials(body, names, insts)
            elif tag == "SST0":
                doc["splines"], used = _read_splines(body, names)
            elif tag == "ALIB":
                doc["animations"], used = _read_alib(body)
            elif tag == "SPHE":
                doc["spheres"], used = _read_spheres(body)
            else:
                doc["other_chunks"].append({"tag": tag, "data": body, "container": container})
        except hgo.XboxHgoError as err:
            raise XboxSceneError(f"chunk {tag}: {err}") from None
        if used is not None:
            if used > len(body):
                raise XboxSceneError(f"chunk {tag}: content past the end of the chunk")
            nxt = data[e:e + 8] if i + 1 < len(kids) else None
            tail = body[used:]
            if tail != _default_tail(root, tag, used, nxt):
                doc["tails"][tag] = tail
    if light_dirs is not None:
        meshes = list(_gsc_meshes(doc["objects"]))
        total = sum(len(m["positions"]) for m in meshes)
        if total != len(light_dirs):
            raise XboxSceneError(f"LDIR: {len(light_dirs)} directions for {total} vertices")
        at = 0
        for m in meshes:
            nv = len(m["positions"])
            m["light_dirs"] = light_dirs[at:at + nv]
            at += nv
    return doc


# ---------------------------------------------------------------- writing

class _Out(hgo._Out):
    def f32s(self, vals, n: int, what: str) -> None:
        try:
            self.fs(vals, n, what)
        except hgo.XboxHgoError as e:
            raise XboxSceneError(str(e)) from None


def _check_index(v, n: int, what: str) -> None:
    if not isinstance(v, int) or not 0 <= v < n:
        raise XboxSceneError(f"{what}: {v!r} does not exist ({n} available)")


def _write_faceon_sets(o: _Out, sets: list, nmtl: int, where: str) -> None:
    o.u32(len(sets))
    for s in sets:
        _check_index(s["material"], nmtl, f"{where}: material")
        o.u32(s["material"])
        o.u32(len(s["faceons"]))
        o.u32(s["faceon_type"], f"{where}: faceon_type")
        o.f32s([s["radius"]], 1, f"{where}: radius")
        for f in s["faceons"]:
            try:
                o.raw(FACEON.pack(*f["point"], f["width"], f["height"], f["colour"]))
            except struct.error as e:
                raise XboxSceneError(f"{where}: invalid sprite ({e})") from None


def _write_nux_mesh(o: _Out, m: dict, nmtl: int, where: str) -> None:
    _check_index(m["material"], nmtl, f"{where}: material")
    nv = len(m["positions"])
    for k in ("normals", "colours", "uvs"):
        if len(m[k]) != nv:
            raise XboxSceneError(f"{where}: {k} has {len(m[k])} items, positions {nv}")
    if nv > 0x10000:
        raise XboxSceneError(f"{where}: {nv} vertices, at most 65536 (16-bit indices)")
    tangents = m.get("tangents")
    if tangents is not None and len(tangents) != nv:
        raise XboxSceneError(f"{where}: {len(tangents)} tangents for {nv} vertices")
    o.u32(m["material"])
    o.u32(nv)
    o.u32(nv if tangents else 0)
    try:
        for p, n, c, uv in zip(m["positions"], m["normals"], m["colours"], m["uvs"]):
            o.raw(VERTEX.pack(*p, *n, c, *uv))
        for t in tangents or ():
            o.raw(TANGENT.pack(*t))
    except struct.error as e:
        raise XboxSceneError(f"{where}: invalid vertex ({e})") from None
    o.u32(len(m["primitives"]))
    for k, p in enumerate(m["primitives"]):
        idx = p["indices"]
        if idx and (min(idx) < 0 or max(idx) > 0xFFFF):
            raise XboxSceneError(f"{where}, primitive {k}: index outside 0..65535")
        if p["type"] == TRIANGLE_LIST and len(idx) % 3:
            raise XboxSceneError(f"{where}, primitive {k}: {len(idx)} indices, not a multiple of 3")
        o.u32(p["type"], f"{where}, primitive {k}: type")
        o.u32(len(idx))
        o.raw(struct.pack(f"<{len(idx)}H", *idx))
        extra = bytes(p.get("extra") or bytes(32))
        if len(extra) != 32:
            raise XboxSceneError(f"{where}, primitive {k}: extra must be 32 bytes")
        o.raw(extra)


def _write_nux_objects(objects: list, nmtl: int) -> bytes:
    o = _Out()
    o.u32(len(objects))
    for oi, chain in enumerate(objects):
        o.u32(len(chain))
        for gi, g in enumerate(chain):
            w = f"object {oi}, gobj {gi}"
            o.u32(g["type"], f"{w}: type")
            try:
                o.raw(GOBJ_HEAD.pack(g["radius"], g["radius_sq"], *g["box_min"], *g["box_max"], *g["centre"],
                                     g["centre_radius"], g["centre_radius_sq"], g["dynamic"]))
            except (struct.error, KeyError, TypeError) as e:
                raise XboxSceneError(f"{w}: invalid bounds ({e})") from None
            if g["type"] == 0:
                o.f32s(g["origin"], 3, f"{w}: origin")
                o.u32(len(g["meshes"]))
                for mi, m in enumerate(g["meshes"]):
                    _write_nux_mesh(o, m, nmtl, f"{w}, mesh {mi}")
            elif g["type"] == 1:
                _write_faceon_sets(o, g["faceon_sets"], nmtl, w)
    return bytes(o.b)


def _write_gsc_objects(objects: list, names, nmtl: int) -> bytes:
    w = hgo._ObjWriter(names, nmtl)
    w.o.u32(len(objects))
    try:
        for oi, chain in enumerate(objects):
            w.chain(chain, f"object {oi}", 0)
    except hgo.XboxHgoError as e:
        raise XboxSceneError(str(e)) from None
    return bytes(w.o.b)


def _write_ldir(doc: dict) -> bytes:
    words = list(doc.get("light_words") or [0, 0, 0])
    dirs = bytearray()
    n = 0
    for m in _gsc_meshes(doc["objects"]):
        nv = len(m["positions"])
        ld = m.get("light_dirs")
        if ld is None or len(ld) != nv:
            ld = m["normals"]
        for v in ld:
            dirs += struct.pack("<3f", *v)
        n += nv
    o = _Out()
    o.u32(words[0], "LDIR")
    o.u32(n)
    o.u32(words[1], "LDIR")
    o.u32(words[2], "LDIR")
    return bytes(o.b) + bytes(dirs)


def _write_instances(insts: list, nobj: int) -> bytes:
    o = _Out()
    o.u32(len(insts))
    anims = []
    for i, inst in enumerate(insts):
        w = f"instance {i}"
        if not isinstance(inst["object"], int):
            raise XboxSceneError(f"{w}: invalid object {inst['object']!r}")
        anim = inst.get("anim")
        word = 0 if anim is None else (inst.get("anim_word") or 1)
        if anim is not None:
            anims.append(anim)
        try:
            o.raw(INSTANCE.pack(*inst["matrix"], inst["object"], inst["flags"], word, inst.get("room_group", 0),
                                inst.get("special_flag", 0), inst.get("pad", 0)))
        except (struct.error, TypeError) as e:
            raise XboxSceneError(f"{w}: invalid values ({e})") from None
    o.u32(len(anims))
    for i, a in enumerate(anims):
        try:
            o.raw(INSTANIM.pack(*a["matrix"], a["tfactor"], a["tfirst"], a["tinterval"], a["ltime"], a["flags"],
                                *a.get("ipad", [0, 0]), a["anim_ix"], bytes(a.get("pad") or bytes(3))))
        except (struct.error, KeyError, TypeError) as e:
            raise XboxSceneError(f"animation state {i}: invalid values ({e})") from None
    return bytes(o.b)


def _write_specials(specs: list, insts: list, names) -> bytes:
    o = _Out()
    o.u32(len(specs))
    for k, s in enumerate(specs):
        _check_index(s["instance"], len(insts), f"special {k}: instance")
        mtx = s.get("matrix") or insts[s["instance"]]["matrix"]
        try:
            o.raw(SPECIAL.pack(*mtx, s["instance"], names.ref(s["name"], s.get("name_offset")),
                               s.get("flags", 0), s.get("pad", 0)))
        except (struct.error, TypeError) as e:
            raise XboxSceneError(f"special {k}: invalid values ({e})") from None
    return bytes(o.b)


def _write_splines(splines: list, names) -> bytes:
    data = bytearray()
    for k, s in enumerate(splines):
        pts = s["points"]
        if len(pts) > 0x7FFF:
            raise XboxSceneError(f"spline {k}: too many points ({len(pts)})")
        try:
            data += struct.pack("<hhi", len(pts), s.get("ptsize", 0), names.ref(s["name"], s.get("name_offset")))
            for p in pts:
                data += struct.pack("<3f", *p)
        except (struct.error, TypeError) as e:
            raise XboxSceneError(f"spline {k}: invalid values ({e})") from None
    return struct.pack("<II", len(splines), len(data)) + bytes(data)


def _write_animdata(o: _Out, a: dict, where: str) -> None:
    nn = bytes(a["node_names"])
    o.u32(len(nn))
    o.raw(nn)
    o.raw(_pack_f32s([a["time"]], 1, f"{where}: time"))
    o.u32(len(a["chunks"]))
    for ci, c in enumerate(a["chunks"]):
        w = f"{where}, chunk {ci}"
        o.u32(len(c["nodes"]))
        o.u32(len(c["keys"]))
        for k in c["keys"]:
            o.raw(_pack_f32s(k, 4, f"{w}: key"))
        o.u32(len(c["curves"]))
        for cv in c["curves"]:
            try:
                o.raw(struct.pack("<4I", *cv))
            except struct.error as e:
                raise XboxSceneError(f"{w}: invalid curve ({e})") from None
        for node in c["nodes"]:
            if node is None:
                o.u8(0)
                continue
            n = len(node["constants"])
            if not 1 <= n <= 127:
                raise XboxSceneError(f"{w}: a curve set has 1..127 constants, not {n}")
            o.u8(n)
            o.u32(node["flags"], f"{w}: flags")
            o.raw(_pack_f32s(node["constants"], n, f"{w}: constants"))


def _write_alib(anims: list) -> bytes:
    o = _Out()
    if len(anims) > 255:
        raise XboxSceneError(f"animation library: {len(anims)} entries, at most 255")
    o.u8(len(anims))
    for i, a in enumerate(anims):
        if a is None:
            o.u8(0)
        else:
            o.u8(1)
            _write_animdata(o, a, f"animation {i}")
    return bytes(o.b)


def _write_spheres(sph: dict) -> bytes:
    w = list(sph.get("words") or [0, 0, 0])
    o = _Out()
    o.u32(w[0], "SPHE")
    o.u32(len(sph["spheres"]))
    o.u32(w[1], "SPHE")
    o.u32(w[2], "SPHE")
    for s in sph["spheres"]:
        o.f32s(s, 4, "SPHE: sphere")
    return bytes(o.b)


def _header(tag: str, n: int, container: bool) -> bytes:
    return tag.encode("latin-1") + struct.pack("<i", -n if container else n)


def write(doc: dict) -> bytes:
    """The .nux / .nus bytes of a document (see the module docstring for what is recomputed)."""
    try:
        return _write(doc)
    except hgo.XboxHgoError as e:
        raise XboxSceneError(str(e)) from None
    except KeyError as e:
        raise XboxSceneError(f"missing field {e.args[0]}") from None


def _write(doc: dict) -> bytes:
    root = doc.get("root", "NUX0")
    if root not in ("NUX0", "GSC0"):
        raise XboxSceneError(f"unknown root {root!r} (NUX0 or GSC0)")
    try:
        names = hgo._NameTable(doc.get("names") or [], bool(doc.get("names_unterminated")))
    except hgo.XboxHgoError as e:
        raise XboxSceneError(str(e)) from None
    mtls = doc.get("materials") or []
    insts = doc.get("instances") or []
    tails = doc.get("tails") or {}
    order = list(doc.get("order") or [])
    if not order:
        order = ["NTBL", "TST0", "MS00"] + (["TAS0"] if doc.get("texanims") else [])
        if root == "GSC0" and any(True for _ in _gsc_meshes(doc.get("objects") or [])) and "light_words" in doc:
            order.append("LDIR")
        order += ["GST0", "INST"] + (["ALIB"] if doc.get("animations") is not None else [])
        order += (["SPEC"] if doc.get("specials") else []) + ["SST0"]
        order += ["SPHE"] if doc.get("spheres") is not None else []
        order += [c["tag"] for c in doc.get("other_chunks") or []]
    seen = set()
    for tag in order:
        if tag in KNOWN:
            if tag in seen:
                raise XboxSceneError(f"chunk {tag} repeated in the order")
            seen.add(tag)
    for tag, key in (("TAS0", "texanims"), ("ALIB", "animations"), ("SPHE", "spheres"), ("TST0", "textures")):
        if doc.get(key) is not None and tag not in order:
            raise XboxSceneError(f"the document has {key} but the chunk order does not contain {tag}")
    for i, m in enumerate(mtls):
        t = m.get("texture", -1)
        if not isinstance(t, int) or t < -1:
            raise XboxSceneError(f"material {i}: invalid texture {t!r} (-1 = none)")
    bodies: dict = {}
    if "GST0" in order:
        objs = doc.get("objects") or []
        bodies["GST0"] = _write_nux_objects(objs, len(mtls)) if root == "NUX0" else \
            _write_gsc_objects(objs, names, len(mtls))
    if "LDIR" in order and root == "GSC0":
        bodies["LDIR"] = _write_ldir(doc)
    if "INST" in order:
        bodies["INST"] = _write_instances(insts, len(doc.get("objects") or []))
    if "SPEC" in order:
        bodies["SPEC"] = _write_specials(doc.get("specials") or [], insts, names)
    if "SST0" in order:
        bodies["SST0"] = _write_splines(doc.get("splines") or [], names)
    if "ALIB" in order:
        if doc.get("animations") is None:
            raise XboxSceneError("the chunk order contains ALIB but the document has no animations")
        bodies["ALIB"] = _write_alib(doc["animations"])
    if "SPHE" in order:
        if doc.get("spheres") is None:
            raise XboxSceneError("the chunk order contains SPHE but the document has no spheres")
        bodies["SPHE"] = _write_spheres(doc["spheres"])
    if "TAS0" in order:
        if doc.get("texanims") is None:
            raise XboxSceneError("the chunk order contains TAS0 but the document has no texture animations")
        try:
            bodies["TAS0"] = hgo._write_texanims(doc["texanims"], names, len(mtls))
        except hgo.XboxHgoError as e:
            raise XboxSceneError(str(e)) from None
    try:
        bodies["MS00"] = struct.pack("<I", len(mtls)) + b"".join(hgo._write_material(m, i)
                                                                 for i, m in enumerate(mtls))
    except hgo.XboxHgoError as e:
        raise XboxSceneError(str(e)) from None
    bodies["NTBL"] = names.payload()
    # (tag, payload, tail or None for the default, container)
    parts = []
    others = iter(doc.get("other_chunks") or [])
    for tag in order:
        if tag == "TST0":
            tex = doc.get("textures")
            if tex is None:
                raise XboxSceneError("the textures (TST0) are missing")
            parts.append([tag, bytes(tex["data"]), b"", bool(tex.get("container", root == "GSC0"))])
        elif tag in bodies:
            parts.append([tag, bodies[tag], tails.get(tag), False])
        else:
            c = next(others, None)
            if c is None or c["tag"] != tag:
                raise XboxSceneError(f"chunk {tag} in the order but not among other_chunks")
            parts.append([tag, bytes(c["data"]), b"", bool(c.get("container", False))])
    for i in range(len(parts) - 1, -1, -1):   # backwards: an ALIB tail copies the next header as written
        p = parts[i]
        if p[2] is None:
            nxt = None
            if i + 1 < len(parts):
                q = parts[i + 1]
                nxt = _header(q[0], 8 + len(q[1]) + len(q[2]), q[3])
            p[2] = _default_tail(root, p[0], len(p[1]), nxt)
    out = bytearray()
    for tag, body, tail, container in parts:
        out += _header(tag, 8 + len(body) + len(tail), container) + body + tail
    out += bytes(doc.get("end_marker") or b"")
    return root.encode() + struct.pack("<i", -(8 + len(out))) + bytes(out) + bytes(doc.get("trailing") or b"")


# ---------------------------------------------------------------- helpers for editing and viewing

def strip_runs(indices: list, nvertices: int | None = None) -> list | None:
    """A GSC0 strip index list as its runs ([n, i1..in, n, ...] -> [[i1..in], ...]); None if it is not one."""
    out, o = [], 0
    while o < len(indices):
        n = indices[o]
        run = indices[o + 1:o + 1 + n]
        if n < 1 or len(run) < n or (nvertices is not None and any(i >= nvertices for i in run)):
            return None
        out.append(run)
        o += 1 + n
    return out


def triangles(prim: dict, root: str = "NUX0", nvertices: int | None = None) -> list:
    """The triangles (index triples) of a primitive: a list as it is, a strip unrolled with degenerates dropped
    (hgo.triangles). A GSC0 strip is a sequence of length-prefixed runs, each unrolled on its own (if the
    indices do not parse as runs, as one plain strip)."""
    if root == "GSC0" and prim["type"] == TRIANGLE_STRIP:
        runs = strip_runs(prim["indices"], nvertices)
        if runs is not None:
            return [t for run in runs for t in hgo.triangles({"type": TRIANGLE_STRIP, "indices": run})]
    return hgo.triangles(prim)


def mesh_view(mesh: dict, root: str = "NUX0") -> dict:
    """What a viewer draws of a mesh: positions, normals, uvs, colours (r, g, b, a bytes, 255 = 1.0), triangles."""
    cols = [((c >> 16) & 255, (c >> 8) & 255, c & 255, (c >> 24) & 255) for c in mesh["colours"]]
    nv = len(mesh["positions"])
    tris = [t for p in mesh["primitives"] for t in triangles(p, root, nv)]
    return {"material": mesh["material"], "positions": mesh["positions"], "normals": mesh["normals"],
            "uvs": mesh["uvs"], "colours": cols, "triangles": tris}


def geometry(doc: dict) -> list:
    """Per object: {"meshes": [mesh_view], "sprites": [faceon set]} (all gobjs of the object's chain together)."""
    out = []
    for chain in doc.get("objects") or []:
        meshes, sprites = [], []
        for g in chain:
            meshes += [mesh_view(m, doc.get("root", "NUX0")) for m in g.get("meshes") or []]
            sprites += list(g.get("faceon_sets") or [])
        out.append({"meshes": meshes, "sprites": sprites})
    return out


def instances(doc: dict) -> list:
    """(matrix[16] row vectors with the translation in elements 12..14, object index, flags) per instance."""
    return [(list(i["matrix"]), i["object"], i["flags"]) for i in doc.get("instances") or []]


def matrix_scale(m) -> float:
    """The largest scale of a row-vector matrix (the length of its longest axis row)."""
    return max(math.sqrt(m[r * 4] ** 2 + m[r * 4 + 1] ** 2 + m[r * 4 + 2] ** 2) for r in range(3))


def update_bounds(doc: dict, index: int | None = None) -> None:
    """Recompute the stored bounds of the NUX0 gobjs (all objects, or one) from their vertices or sprites, as the
    exporter did: radius from (0,0,0), box, centre, centre_radius_sq, and centre_radius = its root times the
    largest scale of the object's static (not special, not animated) instances, or 1. A sprite counts as the cube
    of its point +- the larger of its width and height for the box and centre_radius_sq (its point alone for the
    radius), as in all 691 retail face-on gobjs. GSC0 files store no bounds."""
    if doc.get("root") != "NUX0":
        return
    special = {s["instance"] for s in doc.get("specials") or []}
    scale: dict = {}
    for i, inst in enumerate(doc.get("instances") or []):
        if i in special or inst.get("anim") is not None:
            continue
        scale[inst["object"]] = max(scale.get(inst["object"], 0.0), matrix_scale(inst["matrix"]))
    for oi, chain in enumerate(doc.get("objects") or []):
        if index is not None and oi != index:
            continue
        for g in chain:
            if g["type"] == 0:
                pts = [(p, 0.0) for m in g["meshes"] for p in m["positions"]]
            elif g["type"] == 1:
                pts = [(f["point"], max(f["width"], f["height"])) for s in g["faceon_sets"] for f in s["faceons"]]
            else:
                continue
            if not pts:
                continue
            mn = [min(p[k] - e for p, e in pts) for k in range(3)]
            mx = [max(p[k] + e for p, e in pts) for k in range(3)]
            c = [(a + b) / 2 for a, b in zip(mn, mx)]
            r2 = max(p[0] ** 2 + p[1] ** 2 + p[2] ** 2 for p, _ in pts)
            cr2 = max(sum((abs(p[k] - c[k]) + e) ** 2 for k in range(3)) for p, e in pts)
            g.update(radius=math.sqrt(r2), radius_sq=r2, box_min=mn, box_max=mx, centre=c, centre_radius_sq=cr2,
                     centre_radius=math.sqrt(cr2) * scale.get(oi, 1.0))


def new_instance(obj: int, matrix=None, visible: bool = True) -> dict:
    """A static instance of object `obj` (flags as retail: visitest, plus visible)."""
    return {"matrix": list(matrix or hgo.IDENTITY), "object": obj, "flags": 4 | (1 if visible else 0),
            "anim_word": 0, "room_group": 0, "special_flag": 0, "pad": 0, "anim": None}


def new_mesh(doc: dict, material: int, positions, normals, uvs, tris, colours=None) -> dict:
    """A mesh of one triangle list in the layout of the document's root."""
    if doc.get("root") == "GSC0":
        m = hgo.new_mesh(material, positions, normals, uvs, tris, colours)
        m["light_dirs"] = [list(n) for n in normals]
        return m
    nv = len(positions)
    return {"material": material, "positions": [list(p) for p in positions], "normals": [list(n) for n in normals],
            "colours": list(colours) if colours is not None else [0xFFFFFFFF] * nv, "uvs": [list(u) for u in uvs],
            "tangents": None, "primitives": [{"type": TRIANGLE_LIST, "indices": [i for t in tris for i in t]}]}


def new_object(doc: dict, meshes: list) -> list:
    """An object (a chain of one type-0 gobj) holding `meshes`; NUX0 bounds computed from them."""
    if doc.get("root") == "GSC0":
        return [{"type": 0, "origin": [0.0, 0.0, 0.0], "meshes": meshes}]
    g = {"type": 0, "radius": 0.0, "radius_sq": 0.0, "box_min": [0.0] * 3, "box_max": [0.0] * 3,
         "centre": [0.0] * 3, "centre_radius": 0.0, "centre_radius_sq": 0.0, "dynamic": 0,
         "origin": [0.0, 0.0, 0.0], "meshes": meshes}
    tmp = {"root": "NUX0", "objects": [[g]], "instances": [], "specials": []}
    update_bounds(tmp)
    return [g]


# ---------------------------------------------------------------- editing: materials, textures, instances, ...
#
# Each function changes the document in place; write() then lays out the file again, so only the records changed
# here (and the counts and sizes that follow from them) differ from the original bytes.

MATERIAL_KEYS = ("next", *(k for k, _ in hgo.ATTRIB), "ambient", "diffuse", "fx1", "fx2", "fx3", "fx4", "power",
                 "opacity", "texture", "sort", "fxid", "special_id", "k", "l", "texture_flags", "umode", "vmode",
                 "du", "dv", "su", "sv")
INST_ANIM_KEYS = {"speed": "tfactor", "first": "tfirst", "interval": "tinterval", "start": "ltime",
                  "flags": "flags", "anim": "anim_ix"}


def _insert_chunk(doc: dict, tag: str, after: tuple) -> None:
    """tag put in the chunk order after the last of `after` that is there (else at the end)."""
    order = doc.setdefault("order", [])
    if tag in order:
        return
    at = len(order)
    for t in reversed(order):
        if t in after:
            at = order.index(t) + 1
            break
    order.insert(at, tag)


def set_material(doc: dict, index: int, **values) -> None:
    """Fields of a material changed (set_material(doc, 3, alpha=1, texture=7)); the others kept."""
    mtls = doc["materials"]
    _check_index(index, len(mtls), "material")
    for key, value in values.items():
        if key not in MATERIAL_KEYS:
            raise XboxSceneError(f"no material field {key}")
        old = mtls[index][key]
        if isinstance(old, list):
            value = [float(v) for v in value]
            if len(value) != len(old):
                raise XboxSceneError(f"material {index}: {key} takes {len(old)} numbers")
        elif isinstance(old, float):
            value = float(value)
        else:
            value = int(value)
        mtls[index][key] = value
    try:
        hgo._write_material(mtls[index], index)   # a value the record cannot hold
    except hgo.XboxHgoError as e:
        raise XboxSceneError(str(e)) from None


def add_material(doc: dict, copy_of: int) -> int:
    """A new material at the end, a copy of another. Its number."""
    mtls = doc["materials"]
    _check_index(copy_of, len(mtls), "material to copy")
    mtls.append(copy.deepcopy(mtls[copy_of]))
    return len(mtls) - 1


def _layout(doc: dict) -> str:
    from . import textures
    return textures.NUX if doc.get("root") == "NUX0" else textures.HGO


def texture_set(doc: dict):
    """The scene's textures as a textures.TexSet (decode() gives their pixels)."""
    from . import textures
    tex = doc.get("textures")
    if tex is None:
        raise XboxSceneError("the scene has no texture set (TST0)")
    data = bytes(tex["data"])
    size = 8 + len(data)
    head = b"TST0" + struct.pack("<i", -size if tex.get("container") else size)
    try:
        return textures.parse_texset(head + data, 0, _layout(doc))
    except textures.TexError as e:
        raise XboxSceneError(f"TST0: {e}") from None


def set_texture_set(doc: dict, ts) -> None:
    """The texture set written back into the document (its list of headers too)."""
    from . import textures
    data = ts.to_bytes()[8:]
    doc["textures"]["data"] = data
    items = []
    for t in ts.textures:
        item = {"type": t.type, "width": t.width, "height": t.height, "levels": t.levels}
        if t.layout == textures.NUX:
            item["alpha"] = t.alpha
        items.append(item)
    doc["textures"]["items"] = items


def textures_count(doc: dict) -> int:
    return len(texture_set(doc).textures) if doc.get("textures") is not None else 0


def _power_of_two(n: int) -> int:
    """The power of two nearest to n (at least 1, at most 1024)."""
    p = 1
    while p < n and p < 1024:
        p *= 2
    return p if p == 1 or p - n <= n - p // 2 else p // 2


def _resize(w: int, h: int, rgba: bytes, nw: int, nh: int) -> bytes:
    """Nearest-neighbour resampling."""
    out = bytearray(nw * nh * 4)
    for y in range(nh):
        sy = min(h - 1, y * h // nh)
        for x in range(nw):
            sx = min(w - 1, x * w // nw)
            out[(y * nw + x) * 4:(y * nw + x) * 4 + 4] = rgba[(sy * w + sx) * 4:(sy * w + sx) * 4 + 4]
    return bytes(out)


def add_texture(doc: dict, w: int, h: int, rgba: bytes, type: int | None = None) -> int:
    """A new texture at the end of the scene's set, from RGBA bytes (rows top first). .nux: 256 colours or fewer
    become 8-bit paletted (type 5), else 32-bit (type 3), with the full mip chain; sides that are not powers of two
    are resampled to the nearest ones (the Xbox swizzled surfaces need them). .nus: the same types, one level, any
    size. Its number."""
    from . import textures
    ts = texture_set(doc)
    if type is None:
        few = len({rgba[i:i + 4] for i in range(0, len(rgba), 4)}) <= 256
        # an old .nux reads a paletted texture's palette 4-byte aligned: give those plain 32-bit
        type = 5 if few and not (ts.layout == textures.NUX and ts.tsh_extra) else 3
    if ts.layout == textures.NUX:
        nw, nh = _power_of_two(w), _power_of_two(h)
        if (nw, nh) != (w, h):
            rgba, w, h = _resize(w, h, rgba, nw, nh), nw, nh
    try:
        tex = textures.encode(w, h, rgba, type, ts.layout)
    except textures.TexError as e:
        raise XboxSceneError(f"new texture: {e}") from None
    ts.textures.append(tex)
    set_texture_set(doc, ts)
    return len(ts.textures) - 1


def replace_texture(doc: dict, index: int, tex) -> None:
    """Texture index replaced by tex (a textures.Texture of the scene's layout)."""
    ts = texture_set(doc)
    _check_index(index, len(ts.textures), "texture")
    ts.textures[index] = tex
    set_texture_set(doc, ts)


def texanims(doc: dict) -> list:
    """The texture animations: [{name, script, material, frames (texture numbers)}]."""
    ta = doc.get("texanims")
    return [{"name": a["name"], "script": a["script"], "material": a["material"], "frames": list(a["frames"])}
            for a in (ta["anims"] if ta else [])]


def set_texanims(doc: dict, anims: list) -> None:
    """The texture animations replaced by these ({name, script, material, frames}); an animation of a material
    that had one keeps its other words (links, flags, the name offsets). None left: the TAS0 chunk goes."""
    ta = doc.get("texanims")
    old = {a["material"]: a for a in (ta["anims"] if ta else [])}
    new = []
    for a in anims:
        rec = dict(old.get(a["material"]) or {"succ": 0, "prev": 0, "flags": 0, "env": 0, "name_offset": None,
                                              "script_offset": None})
        rec.update(name=str(a["name"]), script=str(a["script"]), material=int(a["material"]),
                   frames=[int(f) for f in a["frames"]])
        new.append(rec)
    if not new:
        if ta is not None:
            doc["texanims"] = None
            doc["order"] = [t for t in doc.get("order") or [] if t != "TAS0"]
            (doc.get("tails") or {}).pop("TAS0", None)
        return
    if ta is None:
        doc["texanims"] = {"unused": 0, "anims": new}
        _insert_chunk(doc, "TAS0", ("MS00",))
    else:
        ta["anims"] = new


def set_instance(doc: dict, n: int, matrix=None, visible: bool | None = None, obj: int | None = None) -> None:
    """An instance moved (a 16-float row-vector matrix), shown or hidden (flags bit 0), or pointed at another
    object."""
    insts = doc["instances"]
    _check_index(n, len(insts), "instance")
    if matrix is not None:
        insts[n]["matrix"] = [float(v) for v in matrix]
    if visible is not None:
        insts[n]["flags"] = (insts[n]["flags"] | 1) if visible else (insts[n]["flags"] & ~1)
    if obj is not None:
        insts[n]["object"] = int(obj)


def _sphere(doc: dict, inst: dict) -> list:
    pts = [p for g in doc["objects"][inst["object"]] for m in g.get("meshes") or () for p in m["positions"]] \
        if 0 <= inst["object"] < len(doc["objects"]) else []
    return [*inst["matrix"][12:15], max((x * x + y * y + z * z) ** 0.5 for x, y, z in pts) if pts else 0.0]


def add_instance(doc: dict, obj: int, matrix, copy_of: int | None = None) -> int:
    """A new instance at the end: a copy of another (its flags and animation state too, not its special names),
    or a static, visible one; of object obj at matrix. A .nus gets its sphere (SPHE) too. Its number."""
    insts = doc["instances"]
    if copy_of is not None:
        _check_index(copy_of, len(insts), "instance to copy")
        inst = copy.deepcopy(insts[copy_of])
        inst["special_flag"] = 0
    else:
        inst = new_instance(obj)
    inst["object"] = int(obj)
    inst["matrix"] = [float(v) for v in matrix]
    insts.append(inst)
    sph = doc.get("spheres")
    if sph is not None and len(sph["spheres"]) == len(insts) - 1:
        sph["spheres"].append(_sphere(doc, inst))
    return len(insts) - 1


def delete_instance(doc: dict, n: int) -> None:
    """An instance taken away with its animation state, its specials and its sphere; the specials of the
    instances after it follow their new numbers."""
    insts = doc["instances"]
    _check_index(n, len(insts), "instance")
    del insts[n]
    specs = []
    for s in doc.get("specials") or []:
        if s["instance"] == n:
            continue
        if s["instance"] > n:
            s["instance"] -= 1
        specs.append(s)
    doc["specials"] = specs
    sph = doc.get("spheres")
    if sph is not None and n < len(sph["spheres"]):
        del sph["spheres"][n]


def add_special(doc: dict, n: int, name: str) -> int:
    """A name the game and the cutscenes find instance n by. Its number among the specials."""
    _check_index(n, len(doc["instances"]), "instance")
    doc.setdefault("specials", []).append({"name": str(name), "name_offset": None, "instance": n, "flags": 0,
                                           "pad": 0})
    _insert_chunk(doc, "SPEC", ("INST", "ALIB"))
    return len(doc["specials"]) - 1


def rename_special(doc: dict, k: int, name: str) -> None:
    _check_index(k, len(doc["specials"]), "special")
    doc["specials"][k]["name"] = str(name)


def remove_special(doc: dict, k: int) -> None:
    _check_index(k, len(doc["specials"]), "special")
    del doc["specials"][k]


def set_splines(doc: dict, splines: list) -> None:
    """The splines replaced by these ({name, points [[x, y, z]]}); the k-th keeps the k-th's stored words."""
    old = doc.get("splines") or []
    new = []
    for k, s in enumerate(splines):
        rec = {"name": str(s["name"]), "name_offset": old[k].get("name_offset") if k < len(old) else None,
               "ptsize": old[k].get("ptsize", 0) if k < len(old) else 0,
               "points": [[float(v) for v in p] for p in s["points"]]}
        new.append(rec)
    doc["splines"] = new
    _insert_chunk(doc, "SST0", ("SPEC", "ALIB", "INST"))


def inst_anims(doc: dict) -> list:
    """The animated instances' settings: [{inst, speed, first, interval, start, flags, anim}]."""
    out = []
    for n, inst in enumerate(doc.get("instances") or []):
        a = inst.get("anim")
        if a is not None:
            out.append({"inst": n, **{k: a[f] for k, f in INST_ANIM_KEYS.items()}})
    return out


def set_inst_anim(doc: dict, n: int, key: str, value) -> None:
    """A setting of instance n's animation (speed, first, interval, start: floats; flags; anim: ALIB index)."""
    _check_index(n, len(doc["instances"]), "instance")
    a = doc["instances"][n].get("anim")
    if a is None:
        raise XboxSceneError(f"instance {n} has no animation")
    if key not in INST_ANIM_KEYS:
        raise XboxSceneError(f"no instance animation field {key}")
    if key in ("flags", "anim"):
        value = int(value)
        if not 0 <= value <= (0xFF if key == "anim" else 0xFFFFFFFF):
            raise XboxSceneError(f"instance {n}: animation {key} {value} out of range")
    else:
        value = float(value)
    a[INST_ANIM_KEYS[key]] = value


ANIM_CHANNELS = ("tx", "ty", "tz", "rx", "ry", "rz", "sx", "sy", "sz")


def _ani(entry: dict):
    """An ALIB entry as formats.anim.Ani holds an .ani (chunks of curve sets), for its values and to_anim."""
    from . import anim as fanim
    ani = object.__new__(fanim.Ani)
    ani.time = float(entry["time"])
    ani.names = entry["node_names"] or None
    ani.chunks, ani.valid = [], []
    for ci, c in enumerate(entry["chunks"]):
        curves, keys, ki, nodes = iter(c["curves"]), c["keys"], 0, []
        for node in c["nodes"]:
            if node is None:
                nodes.append(None)
                continue
            cl = []
            for v in node["constants"]:
                if isinstance(v, RawF32) or v != fanim.FLT_MAX:
                    cl.append(None)
                    continue
                cv = next(curves, None)
                if cv is None:
                    raise XboxSceneError(f"ALIB chunk {ci}: more FLT_MAX constants than curves")
                mask, _, n, flags = cv
                if n < 1 or ki + n > len(keys):
                    raise XboxSceneError(f"ALIB chunk {ci}: a curve of {n} keys past the chunk's keys")
                cl.append({"mask": mask, "flags": flags, "keys": [tuple(float(x) for x in k) for k in keys[ki:ki + n]]})
                ki += n
            nodes.append({"flags": node["flags"], "constants": [float(x) for x in node["constants"]], "curves": cl})
        ani.chunks.append(nodes)
        ani.valid.append(len(nodes))
    return ani


def anim_curves(doc: dict, ix: int) -> dict:
    """ALIB entry ix as formats.anim's anim dict ({time, nchunks, ncurves, nodes: [{setflags, curves}]}; node 0 drives
    the instances, its channels tx, ty, tz, rx, ry, rz (radians), sx, sy, sz)."""
    anims = doc.get("animations") or []
    _check_index(ix, len(anims), "animation")
    if anims[ix] is None:
        raise XboxSceneError(f"animation {ix} is empty")
    return _ani(anims[ix]).to_anim()


def alib_entry(anim: dict) -> dict:
    """An anim dict as an ALIB entry: chunks of 32 frames, each keyed channel a FLT_MAX constant and a curve of the
    keys formats.anim.chunk_keys gives (as the exporter lays out an .ani)."""
    from . import anim as fanim
    time = fanim.unf32(anim["time"])
    last = max(1, int(math.ceil(time)))
    nchunks = max(1, int(anim.get("nchunks") or 0), ((last - 2) >> 5) + 1)
    chunks = []
    for c in range(nchunks):
        keys, curves, nodes = [], [], []
        for node in anim["nodes"]:
            consts = []
            for cv in node["curves"]:
                if fanim.keyed(cv):
                    mask, ks = fanim.chunk_keys(cv, c, last)
                    curves.append([mask, 0, len(ks), 1 if cv["type"] == "step" else 0])
                    keys += [list(k) for k in ks]
                    consts.append(fanim.FLT_MAX)
                else:
                    consts.append(fanim.unf32(cv["value"]))
            nodes.append({"flags": int(node["setflags"] or 0), "constants": consts} if consts else None)
        chunks.append({"keys": keys, "curves": curves, "nodes": nodes})
    return {"node_names": b"", "time": float(time), "chunks": chunks}


def set_anim_curves(doc: dict, ix: int, anim: dict) -> int:
    """ALIB entry ix replaced by an anim dict (ix = the entry count, or None, appends one; an ALIB chunk is added
    when the scene has none). Returns the entry's index."""
    anims = doc.get("animations")
    if anims is None:
        anims = doc["animations"] = []
        _insert_chunk(doc, "ALIB", ("INST",))
    if ix is None:
        ix = len(anims)
    if ix == len(anims):
        if ix >= 255:
            raise XboxSceneError("the animation library holds at most 255 animations")
        anims.append(None)
    _check_index(ix, len(anims), "animation")
    if not anim.get("nodes") or not anim["nodes"][0].get("curves"):
        raise XboxSceneError("an instance animation needs a node of curves")
    anims[ix] = alib_entry(anim)
    return ix


def animate_instance(doc: dict, n: int, ix: int) -> None:
    """Instance n played by ALIB entry ix: its anim state, if it has none, a new one that loops the animation from
    its start (playing, waiting cleared, repeating); else only its anim_ix changed."""
    _check_index(n, len(doc["instances"]), "instance")
    _check_index(ix, len(doc.get("animations") or []), "animation")
    inst = doc["instances"][n]
    if inst.get("anim") is None:
        inst["anim"] = {"matrix": list(inst["matrix"]), "tfactor": 1.0, "tfirst": 0.0, "tinterval": 0.0,
                        "ltime": 1.0, "flags": 0x0D, "ipad": [0, 0], "anim_ix": ix, "pad": bytes(3)}
    else:
        inst["anim"]["anim_ix"] = ix


def anim_matrix(ani, frame: float, translation=(0.0, 0.0, 0.0)) -> list:
    """The matrix the game gives an animated instance at a frame (the update at 0x37340): node 0's channels at the
    frame (NuAnimDataCalcTime clamps it), rotate X, Y, Z (setflags bit 0; the angles through the 65536-step trig
    table) or identity, each row scaled by sx, sy, sz (bit 3), tx, ty, tz added, Z mirrored on both sides, then the
    instance's translation added. ani: _ani(entry)."""
    from . import anim as fanim
    node = ani.chunks[0][0] if ani.chunks and ani.chunks[0] else None
    sf = node["flags"] if node else 0
    v = [ani.value(0, k, frame) if node and k < len(node["constants"]) else (1.0 if k >= 6 else 0.0)
         for k in range(9)]
    if sf & 1:
        q = 2 * math.pi / 65536
        r = [x for row in fanim.rotate_xyz(*(fanim._steps(a) * q for a in v[3:6])) for x in row]
    else:
        r = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
    if sf & 8:
        r = [r[k] * v[6 + k // 3] for k in range(9)]
    m = fanim.mirror(fanim.full(r, v[0:3]))
    for k in range(3):
        m[12 + k] += translation[k]
    return m


def inst_anim_matrix(doc: dict, n: int, frame: float) -> list:
    """Instance n's matrix at a frame of its animation (anim_matrix with its ALIB entry and translation)."""
    inst = doc["instances"][n]
    a = inst.get("anim")
    if a is None:
        raise XboxSceneError(f"instance {n} has no animation")
    anims = doc.get("animations") or []
    _check_index(a["anim_ix"], len(anims), f"instance {n}: animation")
    if anims[a["anim_ix"]] is None:
        raise XboxSceneError(f"instance {n}: animation {a['anim_ix']} is empty")
    return anim_matrix(_ani(anims[a["anim_ix"]]), frame, inst["matrix"][12:15])


def sprites(doc: dict, objid: int) -> list:
    """The face-on sets of an object ([{material, faceon_type, radius, faceons [{point, width, height, colour}]}])."""
    return [s for g in doc["objects"][objid] for s in g.get("faceon_sets") or []]


def set_sprites(doc: dict, objid: int, sets: list) -> None:
    """An object's face-on sprites replaced (on its first face-on gobj; one is made if it has none). Width and
    height are half sizes in world units, colour 0xAARRGGBB. NUX0 bounds recomputed."""
    _check_index(objid, len(doc["objects"]), "object")
    chain = doc["objects"][objid]
    g = next((g for g in chain if g.get("type") == 1), None)
    if g is None:
        g = {"type": 1}
        if doc.get("root") == "NUX0":
            g.update(radius=0.0, radius_sq=0.0, box_min=[0.0] * 3, box_max=[0.0] * 3, centre=[0.0] * 3,
                     centre_radius=0.0, centre_radius_sq=0.0, dynamic=0)
        chain.append(g)
    g["faceon_sets"] = [{"material": int(s["material"]), "faceon_type": int(s["faceon_type"]),
                         "radius": float(s.get("radius", 0.0)),
                         "faceons": [{"point": [float(v) for v in f["point"]], "width": float(f["width"]),
                                      "height": float(f["height"]), "colour": int(f["colour"])}
                                     for f in s["faceons"]]} for s in sets]
    for g2 in chain:
        if g2 is not g and g2.get("type") == 1:
            g2["faceon_sets"] = []
    update_bounds(doc, objid)


def _all_meshes(doc: dict):
    for oi, chain in enumerate(doc.get("objects") or []):
        for gi, g in enumerate(chain):
            for mi, m in enumerate(g.get("meshes") or []):
                yield oi, gi, mi, g, m


def problems(doc: dict) -> list[str]:
    """What the writer lets through (some of it in retail files) but the game would mind or that is stale."""
    out = []
    nobj = len(doc.get("objects") or [])
    nmtl = len(doc.get("materials") or [])
    ntex = len((doc.get("textures") or {}).get("items") or [])
    insts = doc.get("instances") or []
    anims = doc.get("animations")
    for i, m in enumerate(doc.get("materials") or []):
        if ntex and m["texture"] >= ntex:
            out.append(f"material {i}: texture {m['texture']} does not exist ({ntex} textures)")
    for oi, chain in enumerate(doc.get("objects") or []):
        if doc.get("root") == "NUX0" and len(chain) != 1:
            out.append(f"object {oi}: {len(chain)} gobjs (the .nux loader handles only one)")
    for oi, gi, mi, g, m in _all_meshes(doc):
        where = f"object {oi} gobj {gi} mesh {mi}"
        nv = len(m["positions"])
        if not 0 <= m["material"] < nmtl:
            out.append(f"{where}: material {m['material']} does not exist")
        for k, p in enumerate(m["primitives"]):
            if doc.get("root") == "GSC0" and p["type"] == TRIANGLE_STRIP:
                if strip_runs(p["indices"], nv) is None:
                    out.append(f"{where}, primitive {k}: the strip is not a sequence of runs (n, n indices)")
            elif p["indices"] and max(p["indices"]) >= nv:
                out.append(f"{where}, primitive {k}: index {max(p['indices'])} past the {nv} vertices")
        if "LDIR" in (doc.get("order") or []) and len(m.get("light_dirs") or []) != nv:
            out.append(f"{where}: no light directions (LDIR): the normals will be written")
        if doc.get("root") == "NUX0" and nv:
            lo, hi = g["box_min"], g["box_max"]
            eps = 1e-3 * max(1.0, *map(abs, lo), *map(abs, hi))
            if any(p[k] < lo[k] - eps or p[k] > hi[k] + eps for p in m["positions"] for k in range(3)):
                out.append(f"{where}: vertices outside the stored bounds (update_bounds recomputes them)")
    for i, inst in enumerate(insts):
        if not 0 <= inst["object"] < nobj:
            out.append(f"instance {i}: object {inst['object']} does not exist ({nobj} objects)")
        a = inst.get("anim")
        if a is not None and (anims is None or not 0 <= a["anim_ix"] < len(anims) or anims[a["anim_ix"]] is None):
            out.append(f"instance {i}: animation {a['anim_ix']} missing from the library")
    for k, s in enumerate(doc.get("specials") or []):
        if not 0 <= s["instance"] < len(insts):
            out.append(f"special {k} ({s['name']}): instance {s['instance']} does not exist")
    names = hgo._NameTable(doc.get("names") or [])
    for k, s in enumerate(doc.get("splines") or []):
        if names.ref(s["name"], s.get("name_offset")) > 0x7FFF:
            out.append(f"spline {k} ({s['name']}): name past the 32767 bytes of the table (read as i16)")
    for ai, a in enumerate(anims or []):
        if a is None:
            continue
        for ci, c in enumerate(a["chunks"]):
            nconst = sum(1 for n in c["nodes"] if n for v in n["constants"] if _f32_bits(v) == FLT_MAX)
            if nconst != len(c["curves"]):
                out.append(f"animation {ai} chunk {ci}: {nconst} FLT_MAX constants for {len(c['curves'])} curves")
            elif sum(cv[2] for cv in c["curves"]) > len(c["keys"]):
                out.append(f"animation {ai} chunk {ci}: the curves ask for more keys than the {len(c['keys'])}")
    sph = doc.get("spheres")
    if sph is not None and len(sph["spheres"]) != len(insts):
        out.append(f"SPHE: {len(sph['spheres'])} spheres for {len(insts)} instances (the game does not read them)")
    return out


# ---------------------------------------------------------------- summary

def summary(doc: dict) -> str:
    """A readable summary of a document."""
    lines = [f"root: {doc['root']} ({'.nux' if doc['root'] == 'NUX0' else '.nus'})",
             f"chunks: {' '.join(doc['order'])}", f"names: {len(doc['names'])}"]
    tex = doc.get("textures")
    if tex:
        lines.append(f"textures: {len(tex['items'])} ({len(tex['data'])} bytes)")
    lines.append(f"materials: {len(doc['materials'])}")
    ta = doc.get("texanims")
    if ta:
        lines.append(f"texture animations: {len(ta['anims'])}")
    nv = nt = nm = ns = 0
    for oi, gi, mi, g, m in _all_meshes(doc):
        nm += 1
        nv += len(m["positions"])
        nt += sum(len(triangles(p, doc["root"], len(m["positions"]))) for p in m["primitives"])
    for chain in doc["objects"]:
        for g in chain:
            ns += sum(len(s["faceons"]) for s in g.get("faceon_sets") or [])
    lines.append(f"objects: {len(doc['objects'])} ({nm} meshes, {nv} vertices, {nt} triangles, {ns} sprites)")
    if "light_words" in doc:
        lines.append(f"light directions (LDIR): {nv}")
    na = sum(1 for i in doc["instances"] if i.get("anim") is not None)
    lines.append(f"instances: {len(doc['instances'])} ({na} animated)")
    if doc["specials"]:
        lines.append(f"special objects: {len(doc['specials'])}")
        for s in doc["specials"]:
            t = doc["instances"][s["instance"]]["matrix"][12:15] if 0 <= s["instance"] < len(doc["instances"]) \
                else [0.0, 0.0, 0.0]
            lines.append(f"  {s['name']}: instance {s['instance']}, pos {t[0]:.2f} {t[1]:.2f} {t[2]:.2f}")
    if doc["splines"]:
        lines.append(f"splines: {len(doc['splines'])}")
        for s in doc["splines"]:
            lines.append(f"  {s['name']}: {len(s['points'])} points")
    if doc.get("animations") is not None:
        a = doc["animations"]
        lines.append(f"animation library: {len(a)} entries ({sum(1 for x in a if x is not None)} present)")
    if doc.get("spheres") is not None:
        lines.append(f"instance spheres (SPHE, ignored by the game): {len(doc['spheres']['spheres'])}")
    for c in doc.get("other_chunks") or []:
        lines.append(f"unknown chunk {c['tag']!r}: {len(c['data'])} bytes")
    if doc.get("tails"):
        lines.append(f"bytes left after the content: {', '.join(f'{k} {len(v)}' for k, v in doc['tails'].items())}")
    if doc.get("end_marker"):
        lines.append(f"end marker (tag 0): {len(doc['end_marker'])} bytes")
    return "\n".join(lines)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: python -m crashwoc_xbox.formats.scene FILE.nux|FILE.nus")
        return 2
    data = Path(argv[0]).read_bytes()
    try:
        doc = read(data)
    except XboxSceneError as e:
        print(f"error: {e}")
        return 1
    print(summary(doc))
    for p in problems(doc):
        print("warning:", p)
    print("rewrite identical:", "yes" if write(doc) == data else "NO")
    return 0


if __name__ == "__main__":
    sys.exit(main())
