#!/usr/bin/env python3
"""Crash WoC PS2 Disc: unpack the disc image of the PS2 version of Crash Bandicoot: The Wrath of Cortex into a
folder of loose files (the .DAT archives ATS.DAT, CHARS.DAT and SFX.DAT included, one file per entry), then build a
playable image again from that folder with your changes.

    python ps2_disc.py info    IMAGE                    # the files on the disc
    python ps2_disc.py extract IMAGE FOLDER             # every file, the archives' entries loose
    python ps2_disc.py build   IMAGE FOLDER OUT.iso     # the image with the files of FOLDER that changed
    python ps2_disc.py build   IMAGE FOLDER OUT.bin     # the same as a CD image (.bin + .cue)
    python ps2_disc.py build   IMAGE FOLDER OUT.iso --keep-order  # files after a grown one shift forward

IMAGE is the original disc: a .bin (raw 2352-byte sectors, with its .cue) or an .iso (2048-byte sectors).
ps2_disc_gui.pyw is the same in a window. Standard library only (and rnc_pack.py next to it); no game data is
included.

The folder
    extract writes every file of the disc under FOLDER as it is on the disc (LEVELS\\..., STUFF\\..., SYS\\...,
    SLES_503.86), except the archives: each entry of an archive goes where the game names it, unpacked (ats\\...,
    chars\\a\\crash\\crash.ghg, sfx\\...). It also writes ps2_disc.json, which lists what came from where, so that
    build can tell quickly which files changed.

    Edit, replace or add files in the folder. A file that is missing from the folder stays as on the disc, so a
    folder that holds only your changed files (in the same places) works as well. A file added under an archive's
    folder (e.g. chars\\a\\crash\\new.ani) becomes a new entry of that archive; a file added elsewhere is not on
    the disc and is reported, not added.

The build
    Nothing is rebuilt from scratch. The image is a copy of the original in which only the changed files are
    written again: an archive keeps every entry not changed as it was (its stored bytes, packed or not), in the
    same order; a changed entry is packed again with RNC if it was packed. A file that still fits in its sectors
    stays there. A file grown past them keeps its place when the files right after it are smaller than it: they
    move to the end of the image (e.g. SLES_503.86 and SYSTEM.CNF when SFX.DAT grows); else it moves to the end
    itself. The game finds its files by name. The directory records and the volume size are updated.

    With --keep-order no file moves elsewhere: the files keep the disc's order and every file after one that
    grew shifts forward, as on a disc mastered again (more of the image is written again, which takes longer for
    a .bin). With no change, the output is identical to the input.
    Every archive written is read back and every entry compared before the image is written.

    A .bin output has its sectors' EDC/ECC computed again (Mode 2 Form 1) and a .cue next to it. A .bin from a
    .bin or an .iso from an .iso is a copy of the input with the changed sectors patched; an .iso from a .bin
    keeps only each sector's 2048 bytes of data. A CD holds at most 360,000 sectors (about 700 MB); an .iso has
    no raw sectors but the same limit: an image larger than a CD is a DVD to PCSX2 (and to a console), and the
    game does not start from a DVD (the BIOS does not boot it, and with PCSX2's fast boot the game stops at once:
    checked with the original disc padded past a CD's size). So no image is built past 360,000 sectors; the
    original disc uses about 256,000.

Archive format (ATS.DAT, CHARS.DAT, SFX.DAT): u32 directory offset, u32 directory size, the entries' data, then
the directory: u32 0xFFFFFFFF, u32 entry count, per entry (u32 offset, u32 stored size, u32 size, u32 flags: 1 RNC
packed), u32 node count, per node (i16 child, i16 sibling, u32 name offset), u32 names size, the names (each ending
in 0). Node 1 is the first of the root folder; a node's child above 0 is the first node of that folder, else -child
is a file entry; sibling is the next node of the same folder (0: the last). In the disc's archives the entries are
stored in their order, one after the other (SFX.DAT: each starting on a 2048-byte boundary, zeros between), and the
directory follows the last.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import operator
import os
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rnc_pack  # noqa: E402

SECTOR = 2048
RAW = 2352
CD_SECTORS = 360_000
MANIFEST = "ps2_disc.json"
DIR_MAGIC = 0xFFFFFFFF
PACKED = 1


class DiscError(ValueError):
    pass


def _log(msg: str) -> None:
    print(msg, flush=True)


# ------------------------------------------------------------------ CD sectors (Mode 2 Form 1)

def _edc_table() -> list[int]:
    t = []
    for i in range(256):
        e = i
        for _ in range(8):
            e = (e >> 1) ^ (0xD8018001 if e & 1 else 0)
        t.append(e)
    return t


_EDC = _edc_table()
_F = bytes(((i << 1) ^ (0x11D if i & 0x80 else 0)) & 0xFF for i in range(256))
_B = bytearray(256)
for _i in range(256):
    _B[_i ^ _F[_i]] = _i
_B = bytes(_B)


def edc(data: bytes) -> int:
    e, t = 0, _EDC
    for b in data:
        e = (e >> 8) ^ t[(e ^ b) & 0xFF]
    return e


def _ecc_plan(major_count: int, minor_count: int, major_mult: int, minor_inc: int) -> list:
    """For each minor step, a getter of the byte of every major (the bytes the ECC folds, column by column)."""
    size = major_count * minor_count
    rows = [[] for _ in range(minor_count)]
    for major in range(major_count):
        index = (major >> 1) * major_mult + (major & 1)
        for minor in range(minor_count):
            rows[minor].append(index)
            index += minor_inc
            if index >= size:
                index -= size
    return [operator.itemgetter(*r) for r in rows]


_P = (_ecc_plan(86, 24, 2, 86), 86)
_Q = (_ecc_plan(52, 43, 86, 88), 52)


def _xor(a: bytes, b: bytes) -> bytes:
    n = len(a)
    return (int.from_bytes(a, "little") ^ int.from_bytes(b, "little")).to_bytes(n, "little")


def _ecc(src: bytes, plan) -> bytes:
    getters, n = plan
    a = b = bytes(n)
    for g in getters:
        row = bytes(g(src))
        a = _xor(a, row).translate(_F)
        b = _xor(b, row)
    a = _xor(a.translate(_F), b).translate(_B)
    return a + _xor(a, b)


def _bcd(n: int) -> int:
    return (n // 10) << 4 | n % 10


def raw_sector(lba: int, data: bytes, submode: int) -> bytes:
    """A Mode 2 Form 1 sector: sync, header (address, mode 2), subheader, 2048 bytes, EDC, ECC P and Q."""
    a = lba + 150
    header = bytes((_bcd(a // 4500), _bcd(a // 75 % 60), _bcd(a % 75), 2))
    sub = bytes((0, 0, submode, 0)) * 2
    body = sub + data
    s = bytearray(b"\x00" + b"\xff" * 10 + b"\x00") + bytes(4) + body + edc(body).to_bytes(4, "little")
    p = _ecc(bytes(s[12:12 + 2064]), _P)
    q = _ecc(bytes(s[12:12 + 2064]) + p, _Q)
    s[12:16] = header
    return bytes(s) + p + q


# ------------------------------------------------------------------ disc image

class File:
    def __init__(self, path: str, lba: int, size: int, rec_sector: int, rec_offset: int):
        self.path, self.lba, self.size = path, lba, size
        self.rec_sector, self.rec_offset = rec_sector, rec_offset  # where its directory record is

    @property
    def sectors(self) -> int:
        return max(1, -(-self.size // SECTOR))


class Image:
    """An ISO 9660 image of 2048-byte sectors (.iso) or raw 2352-byte Mode 2 sectors (.bin)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        n = self.path.stat().st_size
        self.f = open(self.path, "rb")
        self.raw = None
        for raw, off in ((RAW, 24), (SECTOR, 0)):
            if n % raw == 0 and n >= 17 * raw:
                self.f.seek(16 * raw + off)
                if self.f.read(6) == b"\x01CD001":
                    self.raw, self.off = raw, off
                    break
        if self.raw is None:
            raise DiscError(f"{self.path.name}: not a disc image (.bin of 2352-byte sectors or .iso)")
        self.count = n // self.raw
        pvd = self.read(16)
        self.volume_sectors = struct.unpack_from("<I", pvd, 80)[0]
        self.files: list[File] = []
        self.dirs: list[tuple[str, int, int]] = []
        root = pvd[156:190]
        self._walk(struct.unpack_from("<I", root, 2)[0], struct.unpack_from("<I", root, 10)[0], "", set())

    def close(self) -> None:
        self.f.close()

    def read(self, lba: int, count: int = 1) -> bytes:
        if self.raw == SECTOR:
            self.f.seek(lba * SECTOR)
            return self.f.read(count * SECTOR)
        out = []
        for i in range(count):
            self.f.seek((lba + i) * RAW + self.off)
            out.append(self.f.read(SECTOR))
        return b"".join(out)

    def read_file(self, fl: File) -> bytes:
        return self.read(fl.lba, fl.sectors)[:fl.size]

    def _walk(self, lba: int, size: int, prefix: str, seen: set) -> None:
        if lba in seen:
            return
        seen.add(lba)
        self.dirs.append((prefix, lba, size))
        for k in range(-(-size // SECTOR)):
            d = self.read(lba + k)
            i = 0
            while i < SECTOR and d[i]:
                n = d[i]
                ext, length, flags, nl = (struct.unpack_from("<I", d, i + 2)[0], struct.unpack_from("<I", d, i + 10)[0],
                                          d[i + 25], d[i + 32])
                name = d[i + 33:i + 33 + nl]
                if name not in (b"\0", b"\1"):
                    nm = name.decode("latin-1").split(";")[0]
                    if flags & 2:
                        self._walk(ext, length, prefix + nm + "/", seen)
                    else:
                        self.files.append(File(prefix + nm, ext, length, lba + k, i))
                i += n

    def find(self, path: str) -> File | None:
        p = path.replace("\\", "/").lower()
        return next((f for f in self.files if f.path.lower() == p), None)


# ------------------------------------------------------------------ archives

class Entry:
    def __init__(self, path: str, offset: int, stored: int, size: int, flags: int):
        self.path, self.offset, self.stored, self.size, self.flags = path, offset, stored, size, flags


class Archive:
    """An archive's entries (index order), its node tree and names, as stored."""

    def __init__(self, data: bytes, name: str = "archive"):
        self.name = name
        if len(data) < 8:
            raise DiscError(f"{name}: too small for an archive")
        at, size = struct.unpack_from("<II", data)
        if at < 8 or at + size != len(data) or size < 16 or struct.unpack_from("<I", data, at)[0] != DIR_MAGIC:
            raise DiscError(f"{name}: not an archive")
        d = data[at:]
        n = struct.unpack_from("<I", d, 4)[0]
        self.entries = [Entry("", *struct.unpack_from("<4I", d, 8 + 16 * i)) for i in range(n)]
        p = 8 + 16 * n
        nn = struct.unpack_from("<I", d, p)[0]
        self.nodes = [list(struct.unpack_from("<hhI", d, p + 4 + 8 * i)) for i in range(nn)]
        p += 4 + 8 * nn
        ns = struct.unpack_from("<I", d, p)[0]
        self.names = bytearray(d[p + 4:p + 4 + ns])
        self.data = data
        self.dir_at = at
        offs = [e.offset for e in self.entries]
        if offs != sorted(offs):
            raise DiscError(f"{name}: entries not stored in their order")
        self.align = SECTOR if n and all(o % SECTOR == 0 for o in offs) else 1
        self._paths()

    def _name(self, node: int) -> str:
        off = self.nodes[node][2]
        return self.names[off:self.names.index(b"\0", off)].decode("latin-1")

    def _paths(self) -> None:
        seen = set()

        def walk(node: int, prefix: str) -> None:
            while node and node not in seen and node < len(self.nodes):
                seen.add(node)
                child, sibling, _ = self.nodes[node]
                here = prefix + self._name(node)
                if child > 0:
                    walk(child, here + "\\")
                elif -child < len(self.entries):
                    self.entries[-child].path = here
                node = sibling

        if len(self.nodes) > 1:
            walk(1, "")

    def stored(self, e: Entry) -> bytes:
        return self.data[e.offset:e.offset + e.stored]

    def unpacked(self, e: Entry) -> bytes:
        s = self.stored(e)
        return rnc_pack.unpack(s) if e.flags & PACKED else s

    def roots(self) -> set[str]:
        return {e.path.split("\\")[0].lower() for e in self.entries if e.path}

    def add(self, path: str) -> Entry:
        """A new entry at path (folders made as needed), linked as the last of its folder."""
        parts = [p for p in path.split("\\") if p]
        parent = 0  # the folder node whose list we are in (0: the root, whose list starts at node 1)
        for k, part in enumerate(parts):
            last = k == len(parts) - 1
            prev, cur = 0, self.nodes[parent][0] if parent else (1 if len(self.nodes) > 1 else 0)
            found = 0
            while cur:
                if self._name(cur).lower() == part.lower():
                    found = cur
                    break
                prev, cur = cur, self.nodes[cur][1]
            if found and not last:
                if self.nodes[found][0] <= 0:
                    raise DiscError(f"{path}: {part} is a file in {self.name}")
                parent = found
                continue
            if found and last:
                raise DiscError(f"{path}: already in {self.name}")
            new = len(self.nodes)
            self.nodes.append([0, 0, len(self.names)])
            self.names.extend(part.encode("latin-1") + b"\0")
            if prev:
                self.nodes[prev][1] = new
            elif parent:
                self.nodes[parent][0] = new
            if new > 0x7FFF:
                raise DiscError(f"{self.name}: too many entries")
            if last:
                e = Entry(path, 0, 0, 0, 0)
                self.nodes[new][0] = -len(self.entries)
                self.entries.append(e)
                return e
            parent = new  # a new folder: its first node is made on the next step
        raise DiscError(f"{path}: empty path")

    def build(self, new_data: dict[int, tuple[bytes, int, int]]) -> bytes:
        """The archive with the entries of new_data ({index: (stored bytes, flags, size)}) replaced, the others as
        they were, in the same order and layout; then the directory."""
        out = bytearray(self.data[:8])
        first = self.entries[0].offset if self.entries else 8
        out.extend(self.data[8:first] if first <= self.dir_at else b"")
        rows = []
        for i, e in enumerate(self.entries):
            if len(out) % self.align:
                out.extend(bytes(-len(out) % self.align))
            if i in new_data:
                stored, flags, size = new_data[i]
            else:
                stored, flags, size = self.stored(e), e.flags, e.size
            rows.append([len(out), len(stored), size, flags])
            out.extend(stored)
        d = struct.pack("<II", DIR_MAGIC, len(rows)) + b"".join(struct.pack("<4I", *r) for r in rows)
        d += struct.pack("<I", len(self.nodes)) + b"".join(struct.pack("<hhI", *n) for n in self.nodes)
        d += struct.pack("<I", len(self.names)) + bytes(self.names)
        struct.pack_into("<II", out, 0, len(out), len(d))
        return bytes(out) + d


def _archive_of(img: Image, fl: File) -> Archive | None:
    if not fl.path.lower().endswith(".dat") or fl.size < 24:
        return None
    head = img.read(fl.lba)[:8]
    at, size = struct.unpack_from("<II", head)
    if at + size != fl.size or size < 16:
        return None
    try:
        return Archive(img.read_file(fl), fl.path)
    except DiscError:
        return None


# ------------------------------------------------------------------ folder

def _sha1(b: bytes) -> str:
    return hashlib.sha1(b).hexdigest()


def _local(folder: Path, rel: str) -> Path:
    parts = [p for p in rel.replace("\\", "/").split("/") if p]
    if not parts or any(p in (".", "..") or ":" in p for p in parts):
        raise DiscError(f"{rel}: not a relative path")
    return folder.joinpath(*parts)


def _index(folder: Path) -> dict[str, Path]:
    """Every file under folder by its lower-case '/'-separated path."""
    out = {}
    for root, _, files in os.walk(folder):
        for n in files:
            p = Path(root) / n
            out[p.relative_to(folder).as_posix().lower()] = p
    return out


def info(image: Path, log=_log) -> None:
    img = Image(image)
    try:
        kind = ".bin (2352-byte sectors)" if img.raw == RAW else ".iso (2048-byte sectors)"
        log(f"{image.name}: {kind}, {img.volume_sectors} sectors, {len(img.files)} files")
        for fl in sorted(img.files, key=lambda f: f.lba):
            arc = _archive_of(img, fl) if fl.path.lower().endswith(".dat") else None
            extra = f"  archive of {len(arc.entries)} entries" if arc else ""
            log(f"{fl.lba:8d} {fl.size:11d}  {fl.path}{extra}")
    finally:
        img.close()


def extract(image: Path, folder: Path, log=_log, overwrite: bool = False) -> dict:
    """Every file of the image under folder, the archives' entries loose (unpacked), and the manifest."""
    img = Image(image)
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {"image": image.name, "files": {}, "archives": {}}
    count = kept = 0
    try:
        for fl in sorted(img.files, key=lambda f: f.lba):
            arc = _archive_of(img, fl)
            if arc is None:
                data = img.read_file(fl)
                manifest["files"][fl.path] = _sha1(data)
                count += 1
                kept += not _write(folder, fl.path, data, overwrite)
                continue
            log(f"{fl.path}: {len(arc.entries)} entries")
            entries = {}
            for e in arc.entries:
                data = arc.unpacked(e)
                entries[e.path] = _sha1(data)
                count += 1
                kept += not _write(folder, e.path, data, overwrite)
            manifest["archives"][fl.path] = {"sha1": _sha1(arc.data), "entries": entries}
    finally:
        img.close()
    (folder / MANIFEST).write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    log(f"{count} files in {folder}" + (f" ({kept} already there kept)" if kept else ""))
    return {"files": count, "kept": kept}


def _write(folder: Path, rel: str, data: bytes, overwrite: bool) -> bool:
    p = _local(folder, rel)
    if p.exists() and not overwrite:
        return False
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return True


# ------------------------------------------------------------------ build

def build(image: Path, folder: Path, out: Path, log=_log, pack: bool = True, keep_order: bool = False) -> dict:
    """The image with the files of folder that differ from the disc. Returns what changed. keep_order: the files
    keep the disc's order (see _layout_ordered)."""
    image, folder, out = Path(image), Path(folder), Path(out)
    if out.resolve() == image.resolve():
        raise DiscError("the output must not be the original image")
    want_raw = out.suffix.lower() == ".bin"
    if out.suffix.lower() not in (".bin", ".iso"):
        raise DiscError("the output must be a .bin or an .iso")
    img = Image(image)
    if want_raw and img.raw != RAW:
        img.close()
        raise DiscError("a .bin output needs a .bin original (an .iso has no raw sectors to keep)")
    try:
        manifest = {}
        mp = folder / MANIFEST
        if mp.is_file():
            manifest = json.loads(mp.read_text(encoding="utf-8"))
        loose = _index(folder)
        loose.pop(MANIFEST.lower(), None)
        used: set[str] = set()
        changed: dict[str, bytes] = {}
        report = {"files": [], "entries": [], "added": [], "ignored": []}
        known = manifest.get("files", {})
        for fl in img.files:
            arc = _archive_of(img, fl)
            if arc is not None:
                new = _build_archive(img, fl, arc, folder, loose, used, manifest.get("archives", {}).get(fl.path), pack,
                                     report, log)
                if new is not None:
                    changed[fl.path] = new
                continue
            p = loose.get(fl.path.lower())
            if p is None:
                continue
            used.add(fl.path.lower())
            if p.stat().st_size == fl.size:
                data = p.read_bytes()
                if known.get(fl.path) == _sha1(data) or data == img.read_file(fl):
                    continue
            changed[fl.path] = p.read_bytes()
            report["files"].append(fl.path)
        report["ignored"] = sorted(k for k in loose if k not in used)
        for k in report["ignored"]:
            log(f"not on the disc, left out: {k}")
        result = _write_image(img, changed, out, want_raw, log, keep_order)
        report.update(result)
    finally:
        img.close()
    return report


def _build_archive(img: Image, fl: File, arc: Archive, folder: Path, loose: dict, used: set, man: dict | None, pack: bool,
                   report: dict, log) -> bytes | None:
    hashes = (man or {}).get("entries", {}) if man and man.get("sha1") == _sha1(arc.data) else {}
    new: dict[int, tuple[bytes, int, int]] = {}
    for i, e in enumerate(arc.entries):
        key = e.path.replace("\\", "/").lower()
        p = loose.get(key)
        if p is None:
            continue
        used.add(key)
        if p.stat().st_size == e.size:
            data = p.read_bytes()
            h = hashes.get(e.path)
            if (h == _sha1(data)) if h else data == arc.unpacked(e):
                continue
        data = p.read_bytes()
        new[i] = _store(data, e.flags & PACKED and pack)
        report["entries"].append(f"{fl.path}: {e.path}")
    roots = arc.roots()
    packed_most = sum(e.flags & PACKED for e in arc.entries) * 2 > len(arc.entries)
    for key in sorted(loose):
        if key in used or key.split("/")[0] not in roots:
            continue
        e = arc.add("\\".join(Path(loose[key]).relative_to(folder).parts))
        new[len(arc.entries) - 1] = _store(Path(loose[key]).read_bytes(), packed_most and pack)
        used.add(key)
        report["added"].append(f"{fl.path}: {e.path}")
    if not new:
        return None
    log(f"{fl.path}: {len(new)} entries changed or added, rebuilding")
    out = arc.build(new)
    _check_archive(out, arc, new, fl.path)
    return out


def _store(data: bytes, packed: bool) -> tuple[bytes, int, int]:
    if not packed:
        return data, 0, len(data)
    s = rnc_pack.pack(data)
    if rnc_pack.unpack(s) != data:
        raise DiscError("RNC packing did not give back the same bytes")
    return s, PACKED, len(data)


def _check_archive(out: bytes, old: Archive, new: dict, name: str) -> None:
    a = Archive(out, name)
    if len(a.entries) != len(old.entries) or len(a.entries) < len(new):
        raise DiscError(f"{name}: the rebuilt archive has {len(a.entries)} entries, not {len(old.entries)}")
    for i, (e, o) in enumerate(zip(a.entries, old.entries)):
        if e.path.lower() != o.path.lower():
            raise DiscError(f"{name}: entry {i} reads back as {e.path}, not {o.path}")
        want = new[i] if i in new else (old.stored(o), o.flags, o.size)
        if a.stored(e) != want[0] or e.flags != want[1] or e.size != want[2]:
            raise DiscError(f"{name}: entry {e.path} does not read back as written")


def _sectors(n: int) -> int:
    return max(1, -(-n // SECTOR))


def _layout(img: Image, changed: dict[str, bytes]) -> tuple[dict[str, tuple[int, bytes]], int]:
    """Where each file to write goes: {path: (lba, data)} and the image's new size in sectors. A changed file that
    still fits stays; one that grows takes the sectors after it when the files there are smaller than it (they
    move to the end), else it moves to the end itself."""
    at = {f.path: [f.lba, f.sectors] for f in img.files}
    reserved = [(0, min(lba for _, lba, _ in img.dirs))] + [(lba, _sectors(size)) for _, lba, size in img.dirs]
    end = max([img.volume_sectors] + [lba + n for lba, n in at.values()])
    place: dict[str, tuple[int, bytes]] = {}

    def data_of(path: str) -> bytes:
        return changed[path] if path in changed else img.read_file(img.find(path))

    for path in sorted(changed, key=lambda p: at[p][0]):
        if path in place:  # already moved out of the way of another file
            continue
        lba, old = at[path]
        need = _sectors(len(changed[path]))
        if need <= old:
            place[path] = (lba, changed[path])
            continue
        lo, hi = lba + old, lba + need
        blocked = any(a < hi and lo < a + n for a, n in reserved)
        blockers = [q for q, (a, n) in at.items() if q != path and a < hi and lo < a + n]
        cost = sum(_sectors(len(changed[q])) if q in changed else at[q][1] for q in blockers)
        if not blocked and cost < need:
            end = max(end, hi)
            for q in sorted(blockers, key=lambda q: at[q][0]):
                d = data_of(q)
                place[q] = (end, d)
                at[q] = [end, _sectors(len(d))]
                end += _sectors(len(d))
            place[path] = (lba, changed[path])
            at[path] = [lba, need]
        else:
            place[path] = (end, changed[path])
            at[path] = [end, need]
            end += need
    return place, end


def _layout_ordered(img: Image, changed: dict[str, bytes]) -> tuple[dict[str, tuple[int, bytes]], int]:
    """The files keep their order; every file after one that grew shifts forward by the sectors it gained (a file
    that shrinks keeps its sectors). No file moves elsewhere."""
    files = sorted(img.files, key=lambda f: f.lba)
    first_grown = min((f.lba for f in files if f.path in changed and _sectors(len(changed[f.path])) > f.sectors),
                      default=None)
    if first_grown is not None and any(lba >= first_grown for _, lba, _ in img.dirs):
        raise DiscError("a folder of the disc lies after the files: build without keeping the order")
    place: dict[str, tuple[int, bytes]] = {}
    shift = 0
    for f in files:
        if f.path in changed:
            place[f.path] = (f.lba + shift, changed[f.path])
            shift += max(0, _sectors(len(changed[f.path])) - f.sectors)
        elif shift:
            place[f.path] = (f.lba + shift, img.read_file(f))
    return place, img.volume_sectors + shift


def _write_image(img: Image, changed: dict[str, bytes], out: Path, want_raw: bool, log,
                 ordered: bool = False) -> dict:
    """Copy the image (as .bin or .iso) with the changed files written in place or elsewhere (see _layout and
    _layout_ordered)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".part")
    place, total = (_layout_ordered if ordered else _layout)(img, changed)
    if total > CD_SECTORS:
        raise DiscError(f"the image would be {total} sectors, more than a CD holds ({CD_SECTORS}, about 700 MB): "
                        "the game does not start from a larger image (a DVD); make the changed files smaller")
    same_kind = (img.raw == RAW) == want_raw
    log(f"writing {out.name} ({total} sectors)…")
    moved = []
    with open(tmp, "wb") as w:
        if same_kind:
            with open(img.path, "rb") as r:
                shutil.copyfileobj(r, w, 1 << 22)
        else:
            for lba in range(0, img.count, 512):
                w.write(img.read(lba, min(512, img.count - lba)))
        unit = RAW if want_raw else SECTOR
        records: dict[int, bytearray] = {}  # directory sectors patched so far

        def put(lba: int, payload: bytes, last: bool) -> None:
            w.seek(lba * unit)
            if want_raw:
                w.write(raw_sector(lba, payload, 0x89 if last else 0x08))
            else:
                w.write(payload)

        for path, (lba, data) in sorted(place.items(), key=lambda kv: kv[1][0]):
            fl = img.find(path)
            n = _sectors(len(data))
            for k in range(n):
                put(lba + k, data[k * SECTOR:(k + 1) * SECTOR].ljust(SECTOR, b"\0"), k == n - 1)
            if lba == fl.lba:
                for k in range(n, fl.sectors):  # the rest of its old sectors: zeros
                    put(lba + k, bytes(SECTOR), False)
            else:
                moved.append(path)
            if lba != fl.lba or len(data) != fl.size:  # its directory record
                sec = records.setdefault(fl.rec_sector, bytearray(img.read(fl.rec_sector)))
                struct.pack_into("<I", sec, fl.rec_offset + 2, lba)
                struct.pack_into(">I", sec, fl.rec_offset + 6, lba)
                struct.pack_into("<I", sec, fl.rec_offset + 10, len(data))
                struct.pack_into(">I", sec, fl.rec_offset + 14, len(data))
        for lba, sec in records.items():
            put(lba, bytes(sec), _submode(img, lba) == 0x89)
        if total != img.volume_sectors:
            pvd = bytearray(img.read(16))
            struct.pack_into("<I", pvd, 80, total)
            struct.pack_into(">I", pvd, 84, total)
            put(16, bytes(pvd), _submode(img, 16) == 0x89)
        w.truncate(max(total, img.count if same_kind else img.volume_sectors) * unit)
    os.replace(tmp, out)
    if want_raw:
        _write_cue(img.path, out)
    if ordered:
        if moved:
            log(f"{len(moved)} files after the grown ones shifted forward by up to {total - img.volume_sectors} "
                "sectors")
    else:
        for p in moved:
            log(f"{p}: moved to sector {place[p][0]}" + ("" if p in changed else " (to make room)"))
    return {"sectors": total, "moved": moved, "changed": sorted(changed)}


def _submode(img: Image, lba: int) -> int:
    if img.raw != RAW:
        return 0x08
    img.f.seek(lba * RAW + 18)
    return img.f.read(1)[0]


def _write_cue(src: Path, out: Path) -> None:
    cue = src.with_suffix(".cue")
    text = None
    if cue.is_file():
        lines = cue.read_text(encoding="latin-1").splitlines()
        if sum(1 for line in lines if line.strip().upper().startswith("FILE")) == 1:
            text = "\n".join(f'FILE "{out.name}" BINARY' if line.strip().upper().startswith("FILE") else line
                             for line in lines) + "\n"
    if text is None:
        text = f'FILE "{out.name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n'
    out.with_suffix(".cue").write_text(text, encoding="latin-1", newline="\r\n" if "\r\n" in text else "\n")


# ------------------------------------------------------------------ command line

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("info", help="the files on the disc")
    a.add_argument("image", type=Path)
    a = sub.add_parser("extract", help="every file, the archives' entries loose")
    a.add_argument("image", type=Path)
    a.add_argument("folder", type=Path)
    a.add_argument("--overwrite", action="store_true", help="replace files already in the folder")
    a = sub.add_parser("build", help="the image with the files of the folder that changed")
    a.add_argument("image", type=Path)
    a.add_argument("folder", type=Path)
    a.add_argument("out", type=Path)
    a.add_argument("--no-pack", action="store_true", help="store changed entries unpacked (faster, larger)")
    a.add_argument("--keep-order", action="store_true",
                   help="keep the disc's order: files after a grown one shift forward instead of moving to the end")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "info":
            info(args.image)
        elif args.cmd == "extract":
            extract(args.image, args.folder, overwrite=args.overwrite)
        else:
            r = build(args.image, args.folder, args.out, pack=not args.no_pack, keep_order=args.keep_order)
            n = len(r["files"]) + len(r["entries"]) + len(r["added"])
            _log(f"{args.out}: {n} files changed or added" if n else
                 f"{args.out}: no changes (identical to the original)")
    except (DiscError, rnc_pack.RncError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
