"""The game's .DAT archives (CHARS.DAT: the characters' models, animations and shadows), read.

    python -m crashwoc_ps2.formats.dat ARCHIVE [ENTRY OUT]   # every entry, or one entry unpacked to OUT

Layout
------
    0x00  u32  the directory's offset
    0x04  u32  the directory's size

The directory:

    u32 0xFFFFFFFF
    u32 file count, then per file 4 u32: offset, stored size, unpacked size, flags (bit 0: RNC packed)
    u32 node count, then per node: i16 child, i16 sibling, u32 name (an offset in the names)
    u32 names size, then the names (NUL-terminated)

Node 0 is unused, node 1 is the first of the root's nodes. A node's child above 0 is a folder's first node; 0 or
below is a file: -child is its number in the file table. Its sibling is the next node of the same folder (0: the
last). Paths are the folder names and the file name joined with backslashes ("chars\\a\\crash\\crash.ghg"); the
game looks them up without regard to case.
"""
from __future__ import annotations

import struct
import sys
from dataclasses import dataclass
from pathlib import Path

from . import rnc

MAGIC = 0xFFFFFFFF
PACKED = 1


class DatError(ValueError):
    pass


@dataclass
class Entry:
    path: str        # as the archive spells it, backslash-separated
    number: int      # in the file table
    offset: int
    size: int        # stored
    unpacked: int
    flags: int


class Archive:
    """An archive's entries by path (any case, "/" or "\\")."""

    def __init__(self, path: Path):
        self.path = Path(path)
        with open(self.path, "rb") as f:
            head = f.read(8)
            total = self.path.stat().st_size
            if len(head) < 8:
                raise DatError(f"{self.path.name}: too small for an archive")
            at, size = struct.unpack("<II", head)
            if at < 8 or at > total or size > total - at:
                raise DatError(f"{self.path.name}: directory at {at} of {size} bytes, past the end of the file")
            f.seek(at)
            d = f.read(size)
        try:
            self.entries = _directory(d)
        except (struct.error, ValueError, IndexError) as e:
            raise DatError(f"{self.path.name}: {e}") from None

    def find(self, path: str) -> Entry | None:
        return self.entries.get(path.replace("/", "\\").lower())

    def read(self, entry: Entry) -> bytes:
        """An entry's bytes, unpacked."""
        with open(self.path, "rb") as f:
            f.seek(entry.offset)
            data = f.read(entry.size)
        if len(data) != entry.size:
            raise DatError(f"{entry.path}: past the end of the archive")
        return rnc.unpack(data) if entry.flags & PACKED else data

    def read_path(self, path: str) -> bytes:
        e = self.find(path)
        if e is None:
            raise DatError(f"{self.path.name} has no {path}")
        return self.read(e)


class Loose:
    """An archive unpacked into a folder (as a disc tool's extract leaves CHARS.DAT: each entry a file where the game
    names it, "chars\\a\\crash\\crash.ghg" under the folder): the same lookups as Archive."""

    def __init__(self, folder: Path, top: str):
        self.path = Path(folder)
        self.entries: dict[str, Entry] = {}
        base = self.path / top
        if not base.is_dir():
            raise DatError(f"{self.path}: no {top} folder there")
        for i, f in enumerate(sorted(p for p in base.rglob("*") if p.is_file())):
            rel = "\\".join(f.relative_to(self.path).parts)
            size = f.stat().st_size
            self.entries[rel.lower()] = Entry(rel, i, 0, size, size, 0)

    def find(self, path: str) -> Entry | None:
        return self.entries.get(path.replace("/", "\\").lower())

    def read(self, entry: Entry) -> bytes:
        data = self.path.joinpath(*entry.path.split("\\")).read_bytes()
        return rnc.unpack(data) if rnc.is_rnc(data) else data

    def read_path(self, path: str) -> bytes:
        e = self.find(path)
        if e is None:
            raise DatError(f"{self.path.name} has no {path}")
        return self.read(e)


def _directory(d: bytes) -> dict[str, Entry]:
    if len(d) < 8 or struct.unpack_from("<I", d, 0)[0] != MAGIC:
        raise ValueError("no directory")
    nfiles = struct.unpack_from("<I", d, 4)[0]
    p = 8
    files = [struct.unpack_from("<4I", d, p + 16 * i) for i in range(nfiles)]
    p += 16 * nfiles
    nnodes = struct.unpack_from("<I", d, p)[0]
    p += 4
    nodes = [struct.unpack_from("<hhI", d, p + 8 * i) for i in range(nnodes)]
    p += 8 * nnodes
    nsize = struct.unpack_from("<I", d, p)[0]
    names = d[p + 4:p + 4 + nsize]

    def name(i: int) -> str:
        off = nodes[i][2]
        return names[off:names.index(b"\0", off)].decode("latin-1")

    out: dict[str, Entry] = {}
    seen: set[int] = set()
    todo = [(1, "")] if nnodes > 1 else []
    while todo:  # folders one after another (no recursion: a deep tree cannot overflow)
        node, prefix = todo.pop()
        while node and node not in seen and node < nnodes:
            seen.add(node)
            child, sibling, _ = nodes[node]
            here = prefix + name(node)
            if child > 0:
                todo.append((child, here + "\\"))
            elif -child < nfiles:
                off, stored, unpacked, flags = files[-child]
                out[here.lower()] = Entry(here, -child, off, stored, unpacked, flags)
            node = sibling
    return out


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) not in (1, 3):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        arc = Archive(Path(argv[0]))
        if len(argv) == 1:
            for e in sorted(arc.entries.values(), key=lambda e: e.path.lower()):
                print(f"{e.path}\t{e.size}\t{e.unpacked}{'  (RNC)' if e.flags & PACKED else ''}")
            print(f"{len(arc.entries)} entries")
            return 0
        Path(argv[2]).write_bytes(arc.read_path(argv[1]))
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
