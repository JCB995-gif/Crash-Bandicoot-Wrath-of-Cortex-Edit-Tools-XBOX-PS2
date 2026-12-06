"""The scenes of the PS2 Crash Bandicoot: The Wrath of Cortex (.gsc): read, changed and written back as
NuGScnLoadFix reads them. Unchanged parts keep their bytes: read(data).pack() is the unpacked file as it was.

    python -m crashwoc_ps2.formats.scene FILE   # what the scene holds, and whether it is written back identically

The file is RNC-packed on the disc (rnc.py); read() unpacks it, and pack() gives the scene unpacked, which the game
loads as well. blocks.py describes the block list, materials.py the materials, geometry.py the objects, textures.py
the texture records. The blocks this module rewrites:

INST - instances
----------------
    u32 count, u32, count * 0x50:
        0x00  f32[16] the matrix: row-major, row vectors (a point is p * M, the translation in elements 12..14)
        0x40  i32 object
        0x44  u32 flags: bit 0 visible
        0x48  i32 non-zero: the instance is animated (it has a record in IABL, in the order of the animated
              instances)
        0x4C  kept as it is

SPEC - specials (named instances, which the game and the cutscenes find by name)
------------------------------------------------------------------------------
    u32 count, u32, count * 0x50: f32[16] a copy of the instance's matrix, i32 instance, i32 name (NTBL offset),
    the rest kept as it is. Names compare in lower case.

NTBL - names
------------
    u32 size, size bytes of NUL-terminated names; records hold byte offsets into them. The size counts the padding
    when the table grows.

TAS0 - texture animations
-------------------------
    u32 count, u32, count * 0x20 { i32, i32, i32 first frame, i16 frame count, i16, i32 material, i32,
    i32 name (NTBL), i32 script (NTBL) }, then u32 nframes, nframes * i16 texture numbers.

SST0 - splines
--------------
    u32 count, u32 size, count * { u16 points, 2 bytes, i32 name (NTBL), points * f32[3] }

IABL - the animated instances' state: count * 0x60 (f32 speed, first, interval, start at 0x40; u32 flags at 0x50;
u8 animation at 0x5C). INID: u32 count, u32, count * i16 instance numbers.

ALIB - the animation library: u32 count, u32, count * i32 (an offset from the field to an animation, 0 for none),
then the animations as anim.py's records with every pointer an offset from its field (anim.RelAni reads them,
anim.write_library writes them). Node 0 drives the instances: tx, ty, tz, rx, ry, rz (radians), sx, sy, sz.
NuGScnUpdate 0x14a958 moves an instance only when its flags have bits 0 and 2 and it has a state: the time of its
animation (NuAnimDataCalcTime), NuAnimCurveSetApplyToMatrix 0x1440e8 builds the matrix from node 0 (rotate X, Y, Z
by NuMtxSetRotateXYZ when setflags bit 0, each angle times 10430.378 to the 65536 steps of the trig table, else
the identity; NuMtxPreScale by sx, sy, sz when bit 3; NuMtxTranslate by tx, ty, tz; then elements 2, 6, 8, 9, 11,
14 negated, Z mirrored on both sides) and the instance's translation is added. The instance's own rotation and
scale are not used. anim_matrix() gives the result.

Every block that changes size grows by whole 128-byte steps (set_block), so the texture records after it keep the
alignment their GS uploads need; the header's file size follows (its sign kept).
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

from . import blocks as _blocks
from . import geometry as _geometry
from . import textures as _textures
from .geometry import GeomError, Geom, Object, Part, add_object, set_object  # noqa: F401  (public API)
from .materials import MATERIAL_FIELDS, MTL_SIZE, get_field, material_values, set_field  # noqa: F401
from .rnc import unpack

INST_SIZE = 0x50
SPEC_SIZE = 0x50
IABL_SIZE = 0x60
ANIM_SIZE = 0x20
IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


class SceneError(ValueError):
    pass


def cstring(d, at: int) -> str:
    end = d.find(b"\0", at)
    return bytes(d[at:end if end >= 0 else len(d)]).decode("latin-1")


class Scene:
    """A .gsc to read and change: the unpacked bytes (d), its blocks found again after each change."""

    kind = "gsc"

    def __init__(self, data: bytes):
        self.d = bytearray(unpack(data))
        self.found()

    def found(self) -> None:
        listed = _blocks.blocks(bytes(self.d))
        self.blocks = {tag: (off, size) for tag, off, size in listed}  # each tag's last block, as the game reads
        self.order = [tag for tag, _, _ in listed]

    def block(self, tag: bytes) -> tuple[int, int] | None:
        """A block's (data offset, data size), None when the scene has none."""
        return self.blocks.get(tag)

    def pack(self) -> bytes:
        """The scene's bytes (unpacked)."""
        return bytes(self.d)

    # Names (NTBL): offsets into the table.

    def names(self) -> bytes:
        off, _ = self.blocks[b"NTBL"]
        return bytes(self.d[off + 4:off + 4 + struct.unpack_from("<I", self.d, off)[0]])

    def name(self, at: int) -> str:
        return cstring(self.names(), at) if at >= 0 else ""

    def add_name(self, text: str) -> int:
        """A name's offset in the table: one already there (the game compares them in lower case), else added."""
        table = self.names()
        want = text.lower().encode("latin-1", "replace") + b"\0"
        at = 0
        while at < len(table):
            end = table.find(b"\0", at)
            end = len(table) if end < 0 else end
            if table[at:end].lower() + b"\0" == want:
                return at
            at = end + 1
        used = len(table.rstrip(b"\0")) + 1 if table.rstrip(b"\0") else 0
        grown = table[:used] + text.encode("latin-1", "replace") + b"\0"
        self.set_block(b"NTBL", struct.pack("<I", len(grown)) + grown, pad_count=True)
        return used

    # Blocks rebuilt.

    def set_block(self, tag: bytes, body: bytes, after: tuple = (), pad_count: bool = False) -> None:
        """A block's data replaced (or added after the last of after that is there, else at the end): grown by whole
        128-byte steps against what it was, so whatever follows keeps its alignment. pad_count: the padding counted
        in the block's first word too (the name table's size)."""
        old = self.blocks.get(tag)
        body = bytearray(body)
        if old:
            head, size = old[0] - 8, old[1]
        else:
            size = 0
        grow = len(body) - size
        body += bytes(-grow % 128 if old else -(len(body) + 8) % 128)
        if pad_count:
            struct.pack_into("<I", body, 0, len(body) - 4)
        block = tag + struct.pack("<i", 8 + len(body)) + bytes(body)
        if old:
            self.d[head:old[0] + old[1]] = block
        else:
            at = len(self.d)
            for t in reversed(self.order):
                if t in after:
                    o, s = self.blocks[t]
                    at = o + s
                    break
            self.d[at:at] = block
        struct.pack_into("<i", self.d, 4, -len(self.d) if struct.unpack_from("<i", self.d, 4)[0] < 0 else len(self.d))
        self.found()

    def records(self, tag: bytes, size: int) -> list[bytes]:
        """The fixed-size records of a block of a count then records."""
        blk = self.blocks.get(tag)
        if not blk:
            return []
        n = struct.unpack_from("<I", self.d, blk[0])[0]
        return [bytes(self.d[blk[0] + 8 + size * i:blk[0] + 8 + size * (i + 1)]) for i in range(n)]

    def set_count_block(self, tag: bytes, records: list[bytes], size: int) -> None:
        """A block of a count then fixed-size records, written again with these records (its second word kept)."""
        off, _ = self.blocks[tag]
        second = struct.unpack_from("<I", self.d, off + 4)[0]
        self.set_block(tag, struct.pack("<II", len(records), second) + b"".join(records))

    # Materials.

    def material_offsets(self) -> list[int]:
        """Where each material record is in d."""
        blk = self.blocks.get(b"MS00") or self.blocks.get(b"MS02")
        if not blk:
            return []
        return [blk[0] + 8 + i * MTL_SIZE for i in range(struct.unpack_from("<I", self.d, blk[0])[0])]

    def materials(self) -> list[dict]:
        """Every material's fields (materials.MATERIAL_FIELDS: alpha, cull, zmode, atst, aref, ot, diffuse,
        opacity, tid, umode, vmode, du, dv, su, sv, ...)."""
        return [material_values(self.d, off) for off in self.material_offsets()]

    def set_material(self, index: int, **values) -> None:
        """Fields of a material written (set_material(3, alpha=1, tid=7)); the rest of the record kept."""
        off = self.material_offsets()[index]
        for key, value in values.items():
            if key not in dict(MATERIAL_FIELDS):
                raise SceneError(f"no material field {key}")
            set_field(self.d, off, key, value)

    def add_material(self, copy_of: int) -> int:
        """A new material at the end, a copy of another. Its number."""
        tag = b"MS00" if b"MS00" in self.blocks else b"MS02"
        recs = self.records(tag, MTL_SIZE)
        if not 0 <= copy_of < len(recs):
            raise SceneError(f"material {copy_of} of {len(recs)}")
        self.set_count_block(tag, recs + [recs[copy_of]], MTL_SIZE)
        return len(recs)

    # Textures.

    def texture_count(self) -> int:
        blk = self.blocks.get(b"TST0") or self.blocks.get(b"TST2")
        return struct.unpack_from("<I", self.d, blk[0])[0] if blk else 0

    def textures(self) -> list[_textures.Texture]:
        """The texture records (textures.decode(scene.d, tex) gives their pixels)."""
        return _textures.textures(bytes(self.d))

    def replace_texture(self, index: int, w: int, h: int, rgba: bytes, fmt: str = "keep") -> None:
        """textures.replace on this scene."""
        self.d = bytearray(_textures.replace(bytes(self.d), index, w, h, rgba, fmt))
        self.found()

    def add_texture(self, w: int, h: int, rgba: bytes, mips: bool = False, fmt: str = "best") -> int:
        """textures.add_texture on this scene. The new texture's number."""
        data, n = _textures.add_texture(bytes(self.d), w, h, rgba, mips, fmt)
        self.d = bytearray(data)
        self.found()
        return n

    # Texture animations (TAS0): name, script, material, frames (texture numbers).

    def texanims(self) -> list[dict]:
        blk = self.blocks.get(b"TAS0")
        if not blk:
            return []
        off = blk[0]
        n = struct.unpack_from("<I", self.d, off)[0]
        recs = [struct.unpack_from("<iiihhiiii", self.d, off + 8 + ANIM_SIZE * i) for i in range(n)]
        after = off + 8 + ANIM_SIZE * n
        count = struct.unpack_from("<I", self.d, after)[0]
        tids = struct.unpack_from(f"<{count}h", self.d, after + 4)
        return [{"name": self.name(r[7]), "script": self.name(r[8]), "material": r[5],
                 "frames": list(tids[r[2]:r[2] + r[3]])} for r in recs]

    def set_texanims(self, anims: list[dict]) -> None:
        if not anims and b"TAS0" not in self.blocks:
            return
        names = [(self.add_name(a["name"] or a["script"]), self.add_name(a["script"])) for a in anims]
        body = bytearray(struct.pack("<II", len(anims), 0))
        table: list[int] = []
        for a, (nta, script) in zip(anims, names):
            body += struct.pack("<iiihhiiii", 0, 0, len(table), len(a["frames"]), 0, a["material"], 0, nta, script)
            table += a["frames"]
        body += struct.pack("<I", len(table)) + struct.pack(f"<{len(table)}h", *table)
        self.set_block(b"TAS0", bytes(body), after=(b"NTBL", b"TST0", b"TST2", b"MS00", b"MS02"))

    # Instances and specials.

    def instances(self) -> list[dict]:
        """Each instance: mtx (16 floats, row-major, row vectors), objid, visible, at (its offset in d)."""
        blk = self.blocks.get(b"INST")
        if not blk:
            return []
        out = []
        for i in range(struct.unpack_from("<I", self.d, blk[0])[0]):
            at = blk[0] + 8 + i * INST_SIZE
            objid, flags = struct.unpack_from("<iI", self.d, at + 0x40)
            out.append({"at": at, "mtx": list(struct.unpack_from("<16f", self.d, at)), "objid": objid,
                        "visible": bool(flags & 1)})
        return out

    def set_instance(self, index: int, mtx: list | None = None, visible: bool | None = None) -> None:
        """An instance moved or shown / hidden; its specials' copies of the matrix follow."""
        at = self.instances()[index]["at"]
        if mtx is not None:
            struct.pack_into("<16f", self.d, at, *[float(v) for v in mtx])
        if visible is not None:
            flags = struct.unpack_from("<I", self.d, at + 0x44)[0]
            struct.pack_into("<I", self.d, at + 0x44, (flags | 1) if visible else (flags & ~1))
        self.sync_specials(index)

    def specials(self) -> list[dict]:
        """Each special: name, instance, at (its offset in d)."""
        blk = self.blocks.get(b"SPEC")
        if not blk:
            return []
        out = []
        for k in range(struct.unpack_from("<I", self.d, blk[0])[0]):
            at = blk[0] + 8 + k * SPEC_SIZE
            inst, name = struct.unpack_from("<ii", self.d, at + 0x40)
            out.append({"at": at, "instance": inst, "name": self.name(name)})
        return out

    def special_map(self) -> dict[str, int]:
        """name -> instance (a name given twice: the last)."""
        if b"NTBL" not in self.blocks:
            return {}
        return {sp["name"]: sp["instance"] for sp in self.specials()}

    def sync_specials(self, index: int) -> None:
        """A special keeps its instance's matrix (the file holds a copy of it)."""
        at = self.instances()[index]["at"]
        mtx = self.d[at:at + 64]
        for sp in self.specials():
            if sp["instance"] == index:
                self.d[sp["at"]:sp["at"] + 64] = mtx

    def rename_special(self, k: int, name: str) -> None:
        at = self.add_name(name)
        struct.pack_into("<i", self.d, self.specials()[k]["at"] + 0x44, at)

    def animated(self) -> list[int]:
        """The instances that have an animation (their records in IABL, in this order)."""
        return [n for n, inst in enumerate(self.instances()) if struct.unpack_from("<i", self.d, inst["at"] + 0x48)[0]]

    def add_instance(self, objid: int, mtx: list, copy_of: int | None = None) -> int:
        """A new instance at the end: a copy of another (its animation too), or objid put at mtx (visible). Its
        number."""
        insts = self.records(b"INST", INST_SIZE)
        if copy_of is not None:
            rec = bytearray(insts[copy_of])
        else:
            rec = bytearray(INST_SIZE)
            struct.pack_into("<iI", rec, 0x40, objid, 1)
        struct.pack_into("<16f", rec, 0, *[float(v) for v in mtx])
        anims = None
        if struct.unpack_from("<i", rec, 0x48)[0] and b"IABL" in self.blocks:
            k = self.animated().index(copy_of)
            anims = self.records(b"IABL", IABL_SIZE)
            anims.append(anims[k])
        elif struct.unpack_from("<i", rec, 0x48)[0]:
            struct.pack_into("<i", rec, 0x48, 0)
        self.set_count_block(b"INST", insts + [bytes(rec)], INST_SIZE)
        if anims is not None:
            self.set_count_block(b"IABL", anims, IABL_SIZE)
        return len(insts)

    def delete_instance(self, n: int) -> None:
        """An instance taken away; IABL, SPEC (its specials go with it) and INID follow."""
        insts = self.records(b"INST", INST_SIZE)
        animated = self.animated()
        if n in animated and b"IABL" in self.blocks:
            anims = self.records(b"IABL", IABL_SIZE)
            del anims[animated.index(n)]
            self.set_count_block(b"IABL", anims, IABL_SIZE)
        del insts[n]
        self.set_count_block(b"INST", insts, INST_SIZE)
        if b"SPEC" in self.blocks:
            specs = []
            for rec in self.records(b"SPEC", SPEC_SIZE):
                inst = struct.unpack_from("<i", rec, 0x40)[0]
                if inst == n:
                    continue
                rec = bytearray(rec)
                struct.pack_into("<i", rec, 0x40, inst - (inst > n))
                specs.append(bytes(rec))
            self.set_count_block(b"SPEC", specs, SPEC_SIZE)
        if b"INID" in self.blocks:
            off, size = self.blocks[b"INID"]
            count = struct.unpack_from("<I", self.d, off)[0]
            ixs = [i - (i > n) for i in struct.unpack_from(f"<{count}h", self.d, off + 8) if i != n]
            second = struct.unpack_from("<I", self.d, off + 4)[0]
            self.set_block(b"INID", struct.pack("<II", len(ixs), second) + struct.pack(f"<{len(ixs)}h", *ixs))

    def add_special(self, n: int, name: str) -> None:
        """A name the game and the cutscenes find instance n by (a copy of its matrix with it, as the file keeps)."""
        at = self.add_name(name)
        rec = bytearray(SPEC_SIZE)
        inst_at = self.instances()[n]["at"]
        rec[0:64] = self.d[inst_at:inst_at + 64]
        struct.pack_into("<ii", rec, 0x40, n, at)
        specs = self.records(b"SPEC", SPEC_SIZE)
        if b"SPEC" in self.blocks:
            self.set_count_block(b"SPEC", specs + [bytes(rec)], SPEC_SIZE)
        else:
            self.set_block(b"SPEC", struct.pack("<II", 1, 0) + bytes(rec), after=(b"INST", b"IABL", b"ALIB"))

    def remove_special(self, k: int) -> None:
        specs = self.records(b"SPEC", SPEC_SIZE)
        del specs[k]
        self.set_count_block(b"SPEC", specs, SPEC_SIZE)

    # Splines (SST0): name and points.

    def splines(self) -> list[dict]:
        blk = self.blocks.get(b"SST0")
        if not blk:
            return []
        off = blk[0]
        n = struct.unpack_from("<I", self.d, off)[0]
        at, out = off + 8, []
        for _ in range(n):
            length, name = struct.unpack_from("<Hxxi", self.d, at)
            at += 8
            pts = [list(struct.unpack_from("<3f", self.d, at + 12 * j)) for j in range(length)]
            at += 12 * length
            out.append({"name": self.name(name), "points": pts})
        return out

    def set_splines(self, splines: list[dict]) -> None:
        names = [self.add_name(s["name"]) for s in splines]
        data = bytearray()
        for s, name in zip(splines, names):
            data += struct.pack("<Hxxi", len(s["points"]), name)
            for p in s["points"]:
                data += struct.pack("<3f", *[float(v) for v in p])
        self.set_block(b"SST0", struct.pack("<II", len(splines), len(data)) + bytes(data))

    # The animated instances' state (IABL).

    def inst_anims(self) -> list[dict]:
        blk = self.blocks.get(b"IABL")
        if not blk:
            return []
        out = []
        for k, n in enumerate(self.animated()):
            at = blk[0] + 8 + IABL_SIZE * k
            if at + IABL_SIZE > blk[0] + blk[1]:
                break
            tfactor, tfirst, tinterval, ltime = struct.unpack_from("<4f", self.d, at + 0x40)
            flags = struct.unpack_from("<I", self.d, at + 0x50)[0]
            out.append({"inst": n, "at": at, "speed": tfactor, "first": tfirst, "interval": tinterval,
                        "start": ltime, "flags": flags, "anim": self.d[at + 0x5C]})
        return out

    def set_inst_anim(self, k: int, key: str, value) -> None:
        at = self.inst_anims()[k]["at"]
        if key in ("speed", "first", "interval", "start"):
            struct.pack_into("<f", self.d, at + 0x40 + 4 * ("speed", "first", "interval", "start").index(key),
                             float(value))
        elif key == "flags":
            struct.pack_into("<I", self.d, at + 0x50, int(value))
        elif key == "anim":
            self.d[at + 0x5C] = int(value) & 0xFF
        else:
            raise SceneError(f"no instance animation field {key}")

    # The animation library (ALIB).

    def anim_library(self) -> list:
        """ALIB's animations, each an anim.RelAni (None for an empty entry)."""
        from . import anim as _anim
        blk = self.blocks.get(b"ALIB")
        if not blk:
            return []
        data = bytes(self.d[blk[0]:blk[0] + blk[1]])
        out = []
        for i in range(struct.unpack_from("<I", data, 0)[0]):
            field = 8 + 4 * i
            v = struct.unpack_from("<i", data, field)[0]
            out.append(_anim.RelAni(data, field + v) if v else None)
        return out

    def anim_curves(self, ix: int) -> dict:
        """Animation ix as anim.py's anim dict (node 0 drives the instances: tx, ty, tz, rx, ry, rz, sx, sy, sz)."""
        lib = self.anim_library()
        if not 0 <= ix < len(lib) or lib[ix] is None:
            raise SceneError(f"no animation {ix} ({len(lib)} in the library)")
        return lib[ix].to_anim()

    def set_anim_curves(self, ix: int | None, anim: dict) -> int:
        """Animation ix replaced by an anim dict (ix = the count, or None, adds one; an ALIB block is added when the
        scene has none). The library is laid out again: every other animation keeps its values (each channel as
        it was, chunk by chunk). Returns the animation's index."""
        from . import anim as _anim
        lib = self.anim_library()
        if ix is None:
            ix = len(lib)
        if ix == len(lib):
            if ix >= 255:
                raise SceneError("the animation library holds at most 255 animations")
            lib.append(None)
        if not 0 <= ix < len(lib):
            raise SceneError(f"no animation {ix} ({len(lib)} in the library)")
        if not anim.get("nodes") or not anim["nodes"][0].get("curves"):
            raise SceneError("an instance animation needs a node of curves")
        blk = self.blocks.get(b"ALIB")
        second = struct.unpack_from("<I", self.d, blk[0] + 4)[0] if blk else 0
        entries = [(a.to_anim(), a, False) if a is not None else None for a in lib]
        entries[ix] = (anim, None, False)
        self.set_block(b"ALIB", _anim.write_library(entries, second), after=(b"INST", b"IABL"))
        return ix

    def animate_instance(self, n: int, ix: int) -> None:
        """Instance n played by animation ix: a still instance gets a new state (IABL, added when the scene has
        none) that loops the animation from its start (playing, repeating); an animated one only its animation
        number changed."""
        insts = self.records(b"INST", INST_SIZE)
        if not 0 <= n < len(insts):
            raise SceneError(f"no instance {n}")
        if not 0 <= ix < len(self.anim_library()):
            raise SceneError(f"no animation {ix}")
        animated = self.animated()
        if n in animated and b"IABL" in self.blocks:
            self.set_inst_anim(animated.index(n), "anim", ix)
            return
        rec = bytearray(IABL_SIZE)
        rec[0:64] = insts[n][0:64]
        struct.pack_into("<4fI", rec, 0x40, 1.0, 0.0, 0.0, 1.0, 0x0D)
        rec[0x5C] = ix
        k = sum(1 for m in animated if m < n)
        anims = self.records(b"IABL", IABL_SIZE)
        if len(anims) != len(animated):
            raise SceneError(f"{len(animated)} animated instances but {len(anims)} animation states (IABL)")
        anims.insert(k, bytes(rec))
        inst = bytearray(insts[n])
        struct.pack_into("<i", inst, 0x48, 1)
        insts[n] = bytes(inst)
        self.set_count_block(b"INST", insts, INST_SIZE)
        if b"IABL" in self.blocks:
            self.set_count_block(b"IABL", anims, IABL_SIZE)
        else:
            self.set_block(b"IABL", struct.pack("<II", len(anims), 0) + b"".join(anims), after=(b"INST",))

    def inst_anim_matrix(self, n: int, frame: float) -> list:
        """Instance n's matrix at a frame of its animation (anim_matrix with its animation and translation)."""
        animated = self.animated()
        if n not in animated:
            raise SceneError(f"instance {n} has no animation")
        ix = self.inst_anims()[animated.index(n)]["anim"]
        lib = self.anim_library()
        if not 0 <= ix < len(lib) or lib[ix] is None:
            raise SceneError(f"instance {n}: no animation {ix}")
        return anim_matrix(lib[ix], frame, self.instances()[n]["mtx"][12:15])

    # Objects (geometry.py).

    def object_streams(self) -> list[list[tuple]]:
        """Each object's geoms as (kind, material, offset of the DMA chain in d, its size): kind 0 mesh, 1 sprites."""
        if b"OBJ0" not in self.blocks:
            return []
        return _geometry.object_streams(self.d, self.blocks[b"OBJ0"][0])

    def objects(self) -> list[Object]:
        """Every object decoded (geometry.Object: geoms, min, max)."""
        return _geometry.objects(self)

    def set_object(self, objid: int, parts: list[Part]) -> dict:
        return set_object(self, objid, parts)

    def add_object(self, parts: list[Part]) -> tuple[int, dict]:
        return add_object(self, parts)


ANIM_CHANNELS = ("tx", "ty", "tz", "rx", "ry", "rz", "sx", "sy", "sz")


def anim_matrix(ani, frame: float, translation=(0.0, 0.0, 0.0)) -> list:
    """The matrix the game gives an animated instance at a frame (NuGScnUpdate 0x14a958): node 0's channels at the
    frame (NuAnimDataCalcTime clamps it), NuAnimCurveSetApplyToMatrix 0x1440e8 (rotate X, Y, Z when setflags bit 0,
    the angles through the 65536-step trig table, else the identity; each row scaled by sx, sy, sz when bit 3; tx,
    ty, tz added; Z mirrored on both sides), then the instance's translation added (NuMtxTranslate). ani: an
    anim.Ani (anim_library()'s)."""
    import math
    from . import anim as _anim
    node = ani.chunks[0][0] if ani.chunks and ani.chunks[0] else None
    sf = node["flags"] if node else 0
    v = [ani.value(0, k, frame) if node and k < len(node["constants"]) else (1.0 if k >= 6 else 0.0)
         for k in range(9)]
    if sf & 1:
        q = 2 * math.pi / 65536
        r = [x for row in _anim.rotate_xyz(*(_anim._steps(a) * q for a in v[3:6])) for x in row]
    else:
        r = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
    if sf & 8:
        r = [r[k] * v[6 + k // 3] for k in range(9)]
    m = _anim.mirror(_anim.full(r, v[0:3]))
    for k in range(3):
        m[12 + k] += translation[k]
    return m


def read(data: bytes) -> Scene:
    """A scene from the file's bytes (RNC-packed or not)."""
    return Scene(data)


def geometry(scene: Scene) -> list[Object]:
    """Every object of the scene decoded: its geoms (geometry.Geom: mtl, verts, normals, tris, uvrow, sprites,
    faceon_type) and bounds."""
    return scene.objects()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    raw = Path(argv[0]).read_bytes()
    try:
        scene = read(raw)
        objs = geometry(scene)
        texs = scene.textures()
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    insts, specs = scene.instances(), scene.special_map()
    names = {i: n for n, i in specs.items()}
    print(f"{len(texs)} textures, {len(scene.materials())} materials, {len(objs)} objects, {len(insts)} instances, "
          f"{len(specs)} specials, {len(scene.splines())} splines, {len(scene.texanims())} texture animations")
    for i, inst in enumerate(insts):
        obj = objs[inst["objid"]] if 0 <= inst["objid"] < len(objs) else None
        tris = sum(len(g.tris) for g in obj.geoms) if obj else 0
        spr = sum(len(g.sprites) for g in obj.geoms) if obj else 0
        print(f"instance {i}: object {inst['objid']}, {tris} triangles, {spr} sprites"
              f"{'' if inst['visible'] else ', hidden'}{', ' + names[i] if i in names else ''}")
    same = scene.pack() == unpack(raw)
    print("written back identically" if same else "NOT written back identically")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
