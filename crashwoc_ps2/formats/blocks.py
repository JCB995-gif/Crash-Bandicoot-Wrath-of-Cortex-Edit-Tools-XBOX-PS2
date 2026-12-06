"""The block list of a PS2 scene (.gsc, header NU20), as NuGScnLoadFix walks it.

    python -m crashwoc_ps2.formats.blocks FILE   # every block: tag, offset, size

Header
------
    0x00  "NU20"
    0x04  i32     the file size, usually negative (the sign is kept when a scene is written again)
    0x08  u32     version: 6
    0x0C  u32     0

Blocks follow from 0x10 to the end of the file: a 4-byte tag, an i32 size that counts the 8-byte header (its sign is
ignored), then the data. The loader looks at a block's tag and reads what it knows; it does not need the blocks in any
order, and where a tag appears twice the last one counts. The tags it reads:

    NTBL  names: u32 size, size bytes of NUL-terminated names (records point at them by byte offset)
    TST0  textures (TST2 in some files): the native texture records (textures.py)
    MS00  materials (MS02 in some files): u32 count, u32, count * 0x1D0 numtl_s
    TAS0  texture animations
    OBJ0  objects: the geometry (geometry.py)
    INST  instances: u32 count, u32, count * 0x50
    SPEC  specials (named instances): u32 count, u32, count * 0x50
    SST0  splines
    IABL  the animated instances' animation state; ALIB their animations
    INID  u32 count, u32, count * i16 instance numbers

The texture records' GS uploads must start on 128-byte boundaries of the file. A block that is rewritten with another
size therefore grows or shrinks by whole 128-byte steps (scene.Scene.set_block), so every block after it keeps its
alignment.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

VERSION = 6
# The blocks NuGScnLoadFix reads.
KNOWN = {b"TST2", b"TST0", b"MS02", b"MS00", b"OBJ0", b"INST", b"NTBL", b"SPEC", b"SST0", b"IABL", b"ALIB",
         b"INID", b"TAS0"}


class BlockError(ValueError):
    pass


def walk(d: bytes) -> tuple[list[tuple[bytes, int, int]], int, bool]:
    """The block list: (tag, data offset, data size) per block, how many have a tag the loader does not know, and
    whether the last block runs past the end of the file (the walk stops there)."""
    if d[:4] != b"NU20" or len(d) < 16:
        raise BlockError("not an NU20 scene")
    version = struct.unpack_from("<I", d, 8)[0]
    if version != VERSION:
        raise BlockError(f"scene version {version}")
    out, unknown, off = [], 0, 16
    while off < len(d):
        if len(d) - off < 8:
            return out, unknown, True
        size = abs(struct.unpack_from("<i", d, off + 4)[0])
        if size < 8:
            raise BlockError(f"block at {off:#x} of {size} bytes")
        if size > len(d) - off:
            return out, unknown, True
        tag = bytes(d[off:off + 4])
        out.append((tag, off + 8, size - 8))
        unknown += tag not in KNOWN
        off += size
    return out, unknown, False


def blocks(d: bytes) -> list[tuple[bytes, int, int]]:
    """(tag, data offset, data size) of every block, in file order."""
    return walk(d)[0]


def last(d: bytes) -> dict[bytes, tuple[int, int]]:
    """Each tag's last block: tag -> (data offset, data size)."""
    return {tag: (off, size) for tag, off, size in walk(d)[0]}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    from . import rnc
    try:
        d = rnc.unpack(Path(argv[0]).read_bytes())
        found, unknown, truncated = walk(d)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    for tag, off, size in found:
        print(f"{tag.decode('latin-1'):4}  at {off - 8:#09x}  {size:9} bytes")
    print(f"{len(found)} blocks, {unknown} unknown{', truncated' if truncated else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
