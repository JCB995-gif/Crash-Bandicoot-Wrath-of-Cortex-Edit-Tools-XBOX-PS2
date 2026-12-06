"""The materials of a PS2 scene (.gsc): the numtl_s records of the MS00 (or MS02) block, field by field.

    MS00: u32 count, u32, count * 0x1D0 numtl_s

The fields this module reads and writes (offsets in the record; the rest of the record is kept as it is):

    0x16C  attrib word 0:  alpha 0-3 (0 opaque, 1 blend, 2 additive, 3 subtractive), filter 4-5, fx 6-7,
                           utc 8-9 and vtc 10-11 (0 repeat, 1 clamp), cull 12-13, zmode 14-15 (0 test and write,
                           1 test only, 2 write only, 3 none), lighting 16-17, colour 18, fill 19, atst 20-22
                           (the GS alpha test), aref 23-30 (its reference)
    0x170  attrib word 1:  afail 0-1, uvmode 2, ot 3 (drawn sorted by depth: the geoms are OT batches, see
                           geometry.py), shade 4, date 5, datm 6
    0x174  ambient         3 * f32
    0x180  diffuse         3 * f32 (the colour, 1.0 full)
    0x18C  fx1..fx4        4 * u32
    0x19C  power           f32
    0x1A0  opacity         f32
    0x1A4  tid             i32: the texture's number in the texture set, -1 none
    0x1A8  sort_pri        i32
    0x1AC  k (i16), l (u8)
    0x1AF  umode (low nibble), vmode (high nibble): how NuMtlAnimate scrolls the texture
    0x1B0  du, dv, su, sv  4 * f32: the scroll
    0x1C5  fxid, special_id  u8 each

A record's next pointer is 0 in the file: records stand alone, so one can be copied to make a new material.
"""
from __future__ import annotations

import struct

MTL_SIZE = 0x1D0

# Every field: (key, kind). Kinds: ("bits", word, shift, width), ("rgb", offset) three floats, ("f32"|"i32"|"u32"|
# "i16"|"u8", offset), ("nibble", shift) of the byte at 0x1AF.
MATERIAL_FIELDS = [
    ("alpha", ("bits", 0, 0, 4)),
    ("filter", ("bits", 0, 4, 2)),
    ("fx", ("bits", 0, 6, 2)),
    ("utc", ("bits", 0, 8, 2)),
    ("vtc", ("bits", 0, 10, 2)),
    ("cull", ("bits", 0, 12, 2)),
    ("zmode", ("bits", 0, 14, 2)),
    ("lighting", ("bits", 0, 16, 2)),
    ("colour", ("bits", 0, 18, 1)),
    ("fill", ("bits", 0, 19, 1)),
    ("atst", ("bits", 0, 20, 3)),
    ("aref", ("bits", 0, 23, 8)),
    ("afail", ("bits", 1, 0, 2)),
    ("uvmode", ("bits", 1, 2, 1)),
    ("ot", ("bits", 1, 3, 1)),
    ("shade", ("bits", 1, 4, 1)),
    ("date", ("bits", 1, 5, 1)),
    ("datm", ("bits", 1, 6, 1)),
    ("ambient", ("rgb", 0x174)),
    ("diffuse", ("rgb", 0x180)),
    ("fx1", ("u32", 0x18C)),
    ("fx2", ("u32", 0x190)),
    ("fx3", ("u32", 0x194)),
    ("fx4", ("u32", 0x198)),
    ("power", ("f32", 0x19C)),
    ("opacity", ("f32", 0x1A0)),
    ("tid", ("i32", 0x1A4)),
    ("sort_pri", ("i32", 0x1A8)),
    ("k", ("i16", 0x1AC)),
    ("l", ("u8", 0x1AE)),
    ("umode", ("nibble", 0)),
    ("vmode", ("nibble", 4)),
    ("du", ("f32", 0x1B0)),
    ("dv", ("f32", 0x1B4)),
    ("su", ("f32", 0x1B8)),
    ("sv", ("f32", 0x1BC)),
    ("fxid", ("u8", 0x1C5)),
    ("special_id", ("u8", 0x1C6)),
]
FIELD = dict(MATERIAL_FIELDS)
_FMT = {"f32": "<f", "i32": "<i", "u32": "<I", "i16": "<h", "u8": "<B"}


def get_field(d, off: int, key: str):
    """A field of the record at off."""
    kind = FIELD[key]
    if kind[0] == "bits":
        word = struct.unpack_from("<I", d, off + 0x16C + 4 * kind[1])[0]
        return (word >> kind[2]) & ((1 << kind[3]) - 1)
    if kind[0] == "nibble":
        return (d[off + 0x1AF] >> kind[1]) & 15
    if kind[0] == "rgb":
        return list(struct.unpack_from("<3f", d, off + kind[1]))
    return struct.unpack_from(_FMT[kind[0]], d, off + kind[1])[0]


def set_field(d: bytearray, off: int, key: str, value) -> None:
    """A field of the record at off written; the bits beside it are kept."""
    kind = FIELD[key]
    if kind[0] == "bits":
        at = off + 0x16C + 4 * kind[1]
        mask = ((1 << kind[3]) - 1) << kind[2]
        word = struct.unpack_from("<I", d, at)[0]
        struct.pack_into("<I", d, at, (word & ~mask) | ((int(value) << kind[2]) & mask))
    elif kind[0] == "nibble":
        b = d[off + 0x1AF]
        d[off + 0x1AF] = (b & ~(15 << kind[1]) & 0xFF) | ((int(value) & 15) << kind[1])
    elif kind[0] == "rgb":
        struct.pack_into("<3f", d, off + kind[1], *[float(v) for v in value])
    else:
        struct.pack_into(_FMT[kind[0]], d, off + kind[1], float(value) if kind[0] == "f32" else int(value))


def material_values(d, off: int) -> dict:
    """Every field of the record at off."""
    return {key: get_field(d, off, key) for key, _ in MATERIAL_FIELDS}
