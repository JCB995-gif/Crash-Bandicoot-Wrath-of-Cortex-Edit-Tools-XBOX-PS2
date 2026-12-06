#!/usr/bin/env python3
"""Loose-files patch for the Xbox executable of Crash Bandicoot: The Wrath of Cortex (default.xbe, or demo.xbe of
the demo): the patched game reads a loose file in Crashdat\\ before the copy inside the .dat archives, so a mod is
just a file put in its place (for example Crashdat\\chars\\a\\crash\\crash.hgo).

    python xbe_patch.py info    GAME.xbe               # version and state
    python xbe_patch.py patch   GAME.xbe [-o OUT.xbe]  # without -o: keeps GAME.xbe.orig and changes GAME.xbe
    python xbe_patch.py unpatch GAME.xbe [-o OUT.xbe]  # puts the original bytes back (identical to the original)

xbe_patch_gui.pyw is the same in a window. Standard library only; no game data is included.

Supported versions, told apart by the XBE certificate (title id and header time stamp):

    NTSC (USA)            default.xbe
    PAL (Europe)          default.xbe
    Demo (2002-07-22)     demo.xbe

Another version can be tried with --force: it is patched only if every signature below is found exactly once.

How the game reads a file (NuFileOpen, NuFileSize, NuFileLoadBuffer): first the character archive of the level
(<level>chars.dat or chars.dat, "A"), then memoryfiles.dat ("B"), and only when the file is in neither, the disc
(d:\\Crashdat\\...). The patch replaces the five places where the game reads an archive pointer (mov eax,[A] /
mov eax,[B]) with a call to a small stub that answers "no archive" when the file exists loose (fopen of
d:\\Crashdat\\<name>): the game then goes on as for a file that is not in the archives. When there is no loose file,
everything stays as it was.

The added code lives in the empty space after the XBE header (up to 0x1000, a page the header takes anyway):
SizeOfHeaders grows to cover it and the SHA-1 digest of .text is computed again. The block starts with a table of
the original bytes of every changed place, so the patch can be removed exactly. The path is built in NuFileOpen's
own path buffer (which NuFileOpen rebuilds on every open). The RSA signature of the header cannot be redone: like
any modified XBE, the patched one runs on a modded console or in an emulator (e.g. Cxbx-Reloaded).
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import struct
import sys
from pathlib import Path

MAGIC = b"CWOC-LOOSE1\0"
HEADER_PAGE = 0x1000


class Build:
    def __init__(self, key: str, name: str, sha1: str, run_in_emulator: bool):
        self.key, self.name, self.sha1, self.run_in_emulator = key, name, sha1, run_in_emulator


# (title id, XBE header time stamp) -> build; sha1 is the unpatched retail file's. run_in_emulator: the patched XBE
# was started in Cxbx-Reloaded with every .dat archive emptied and loaded the game from loose files (NTSC to the hub,
# PAL to the title screen, the demo into its level).
KNOWN = {
    (0x56550003, 0x3C9685AE): Build("ntsc", "NTSC (USA)", "bb84b95040e88ace5c39a8e59e3657022a3f69a9", True),
    (0x56560001, 0x3C9789AE): Build("pal", "PAL (Europe)", "0ec4fe7432d71e133030b54f83859cc9dbb1ed53", True),
    (0x494D000A, 0x3C8CBFFC): Build("demo", "Demo (2002-07-22)", "6ad8578c7022422fe38795bbcd842b280136b562", True),
}

SIG_OPEN = re.compile(  # NuFileOpen: NuDatFileOpen on A, then on B
    rb"\xa1(?P<A>....)\x85\xc0\x53\x8b\x5c\x24\x08\x55\x8b\x6c\x24\x10\x74\x13\x55\x53\x50\xe8....\x83\xc4\x0c"
    rb"\x85\xc0\x0f\x85....(?P<siteB>\xa1)(?P<B>....)\x85\xc0\x74\x13\x55\x53\x50\xe8", re.S)
SIG_SIZE = re.compile(  # NuFileSize: the entry's unpacked size when A holds it
    rb"\xa1(?P<A>....)\x56\x8b\x74\x24\x08\x57\x83\xcf\xff\x85\xc0\x74\x22\x50\x8b\xc6\xe8", re.S)
SIG_LOAD = re.compile(  # NuFileLoadBuffer: NuDatFileLoadBuffer on B, then on A
    rb"\xa1(?P<B>....)\x83\xec\x64\x53\x8b\x5c\x24\x74\x55\x8b\x6c\x24\x74\x56\x33\xf6\x85\xc0\x57\x8b\x7c\x24\x78"
    rb"\x74\x0e\x53\x55\x57\x50\xe8....\x83\xc4\x10\x8b\xf0(?P<siteA>\xa1)(?P<A>....)\x85\xc0\x74\x14", re.S)
SIG_EXIST = re.compile(  # NuFileExist: root + name, fopen(path, "r"), fclose
    rb"\x81\xec\x80\x00\x00\x00\x53\x55\x56\x8b\xb4\x24\x90\x00\x00\x00\x56\x33\xdb\x33\xed\xe8....\x83\xc4\x04"
    rb"\x83\xf8\xff\x75.\x33\xc0\x8a\x88(?P<root>....).{20,100}?\x68(?P<mode>....)\x50\xe8(?P<fopen>....)"
    rb".{8,30}?\x53\xe8(?P<fclose>....)\x83\xc4\x04", re.S)
SIG_PATH = re.compile(  # NuFileOpen: "z:\" written into the path buffer it builds the name in
    rb"\x83\xc4\x04\x83\xf8\xff\x74\x3b\x8b\xc3\xc7\x05(?P<path>....)\x7a\x3a\x5c\x00", re.S)


class PatchError(ValueError):
    pass


def u32(b: bytes) -> int:
    return struct.unpack("<I", b)[0]


def p32(v: int) -> bytes:
    return struct.pack("<I", v & 0xFFFFFFFF)


class Xbe:
    def __init__(self, data: bytes):
        if len(data) < HEADER_PAGE or data[:4] != b"XBEH":
            raise PatchError("not an XBE file")
        self.d = bytearray(data)
        try:
            self.base, self.hsize = struct.unpack_from("<II", self.d, 0x104)
            cert = struct.unpack_from("<I", self.d, 0x118)[0] - self.base
            self.title_id = struct.unpack_from("<I", self.d, cert + 8)[0]
            self.timestamp = struct.unpack_from("<I", self.d, 0x114)[0]
            nsec, at = struct.unpack_from("<II", self.d, 0x11C)
            self.sections = []
            for i in range(nsec):
                off = at - self.base + 56 * i
                fl, va, vs, raw, rs, name = struct.unpack_from("<6I", self.d, off)
                nm = bytes(self.d[name - self.base:self.d.index(0, name - self.base)]).decode("latin-1")
                self.sections.append({"name": nm, "hdr": off, "va": va, "vsize": vs, "raw": raw, "rsize": rs})
        except (struct.error, ValueError) as e:
            raise PatchError(f"damaged XBE header ({e})") from None
        self.text = next((s for s in self.sections if s["name"] == ".text"), None)
        if not self.text:
            raise PatchError("the XBE has no .text section")

    @property
    def build(self) -> Build | None:
        return KNOWN.get((self.title_id, self.timestamp))

    def version(self) -> str:
        b = self.build
        return b.name if b else f"unknown (title id {self.title_id:08X}, time stamp {self.timestamp:08X})"

    def off(self, va: int) -> int:
        for s in self.sections:
            if s["va"] <= va < s["va"] + s["rsize"]:
                return s["raw"] + va - s["va"]
        if self.base <= va < self.base + HEADER_PAGE:
            return va - self.base
        raise PatchError(f"address {va:#x} is outside the file")

    def text_bytes(self) -> bytes:
        t = self.text
        return bytes(self.d[t["raw"]:t["raw"] + t["rsize"]])

    def _text_digest(self) -> bytes:
        return hashlib.sha1(struct.pack("<I", self.text["rsize"]) + self.text_bytes()).digest()

    def fix_text_digest(self) -> None:
        h = self.text["hdr"]
        self.d[h + 0x24:h + 0x38] = self._text_digest()

    def text_digest_ok(self) -> bool:
        h = self.text["hdr"]
        return bytes(self.d[h + 0x24:h + 0x38]) == self._text_digest()

    def cave(self) -> int | None:
        """File offset of the patch block in the header page, when the file is patched."""
        at = bytes(self.d[:HEADER_PAGE]).find(MAGIC)
        return at if at >= 0 else None


def locate(x: Xbe) -> dict:
    """The five places and what the added code calls, found by signature in .text; each must match exactly once."""
    text, tva = x.text_bytes(), x.text["va"]
    found = {}
    for key, sig in (("NuFileOpen", SIG_OPEN), ("NuFileSize", SIG_SIZE), ("NuFileLoadBuffer", SIG_LOAD),
                     ("NuFileExist", SIG_EXIST), ("path buffer", SIG_PATH)):
        hits = list(sig.finditer(text))
        if len(hits) != 1:
            raise PatchError(f"signature {key}: found {len(hits)} times instead of once (unsupported version, or an "
                             "XBE already changed)")
        found[key] = hits[0]
    o, s, ld, e = found["NuFileOpen"], found["NuFileSize"], found["NuFileLoadBuffer"], found["NuFileExist"]
    A, B = u32(o["A"]), u32(o["B"])
    if u32(s["A"]) != A or u32(ld["A"]) != A or u32(ld["B"]) != B:
        raise PatchError("the archive pointers differ between NuFileOpen, NuFileSize and NuFileLoadBuffer")

    def call_target(m, group: str) -> int:
        return (tva + m.start(group) + 4 + struct.unpack("<i", m[group])[0]) & 0xFFFFFFFF

    return {
        "A": A, "B": B, "root": u32(e["root"]), "mode": u32(e["mode"]), "path": u32(found["path buffer"]["path"]),
        "fopen": call_target(e, "fopen"), "fclose": call_target(e, "fclose"),
        # (address, where the stub finds the file name, which archive)
        "sites": [(tva + o.start(), "stack", "A"),        # NuFileOpen entry
                  (tva + o.start("siteB"), "ebx", "B"),   # NuFileOpen, second archive
                  (tva + s.start(), "stack", "A"),        # NuFileSize entry
                  (tva + ld.start(), "stack", "B"),       # NuFileLoadBuffer entry
                  (tva + ld.start("siteA"), "edi", "A")],  # NuFileLoadBuffer, second archive
    }


class Asm:
    """Just enough x86 to place the added code: bytes, labels, short jumps and rel32 calls."""

    def __init__(self, va: int):
        self.va, self.b, self.labels, self.fix = va, bytearray(), {}, []

    def here(self) -> int:
        return self.va + len(self.b)

    def emit(self, *parts) -> None:
        for p in parts:
            self.b += p if isinstance(p, (bytes, bytearray)) else bytes([p])

    def label(self, name: str) -> None:
        self.labels[name] = len(self.b)

    def short(self, opcode: int, name: str) -> None:
        self.emit(opcode, 0)
        self.fix.append(("short", len(self.b) - 1, name))

    def rel32(self, opcode: int, target) -> None:
        self.emit(opcode, b"\0\0\0\0")
        self.fix.append(("rel32", len(self.b) - 4, target))

    def done(self) -> bytes:
        for kind, at, target in self.fix:
            if kind == "short":
                rel = self.labels[target] - (at + 1)
                if not -128 <= rel <= 127:
                    raise PatchError(f"short jump to {target} out of range")
                self.b[at] = rel & 0xFF
            else:
                dest = self.va + self.labels[target] if isinstance(target, str) else target
                struct.pack_into("<i", self.b, at, dest - (self.va + at + 4))
        return bytes(self.b)


def code(va: int, loc: dict) -> tuple[bytes, dict]:
    """The added code at va: loose_exists(name), then one stub per (name source, archive)."""
    a = Asm(va)
    # int loose_exists(const char *name): fopen(root + name, "r"), closed again; 0 for NULL or "".
    # The path is built in NuFileOpen's own path buffer (256 bytes), not on the stack: some threads that load files
    # (the sound one at boot) have little stack.
    a.label("exists")
    a.emit(0x56, 0x57)                                    # push esi; push edi
    a.emit(0x8B, 0x74, 0x24, 0x0C)                        # mov esi, [esp+0xC]
    a.emit(0x85, 0xF6); a.short(0x74, "no")               # test esi, esi; je no
    a.emit(0x80, 0x3E, 0x00); a.short(0x74, "no")         # cmp byte [esi], 0; je no
    a.emit(0xBF, p32(loc["path"]))                        # mov edi, path
    a.emit(0xBA, p32(loc["path"] + 0xFF))                 # mov edx, path + 255
    a.emit(0xB9, p32(loc["root"]))                        # mov ecx, root
    a.label("root")
    a.emit(0x8A, 0x01, 0x88, 0x07, 0x41, 0x47)            # mov al,[ecx]; mov [edi],al; inc ecx; inc edi
    a.emit(0x3B, 0xFA); a.short(0x73, "no")               # cmp edi, edx; jae no
    a.emit(0x84, 0xC0); a.short(0x75, "root")             # test al, al; jne root
    a.emit(0x4F)                                          # dec edi
    a.label("name")
    a.emit(0x8A, 0x06, 0x88, 0x07, 0x46, 0x47)            # mov al,[esi]; mov [edi],al; inc esi; inc edi
    a.emit(0x3B, 0xFA); a.short(0x77, "no")               # cmp edi, edx; ja no
    a.emit(0x84, 0xC0); a.short(0x75, "name")             # test al, al; jne name
    a.emit(0x68, p32(loc["mode"]))                        # push "r"
    a.emit(0x68, p32(loc["path"]))                        # push path
    a.rel32(0xE8, loc["fopen"])                           # call fopen
    a.emit(0x83, 0xC4, 0x08)                              # add esp, 8
    a.emit(0x85, 0xC0); a.short(0x74, "no")               # test eax, eax; je no
    a.emit(0x50); a.rel32(0xE8, loc["fclose"])            # push eax; call fclose
    a.emit(0x83, 0xC4, 0x04)                              # add esp, 4
    a.emit(0xB8, p32(1)); a.short(0xEB, "out")            # mov eax, 1; jmp out
    a.label("no")
    a.emit(0x33, 0xC0)                                    # xor eax, eax
    a.label("out")
    a.emit(0x5F, 0x5E, 0xC3)                              # pop edi; pop esi; ret
    # One self-contained stub per (name source, archive), in place of mov eax,[archive]: eax = 0 when the file is
    # loose, else the archive pointer; ecx and edx kept; a plain ret (a shared tail ending in "ret n" made
    # Cxbx-Reloaded crash).
    stubs = {}
    for src in ("stack", "ebx", "edi"):
        for dat in ("A", "B"):
            if not any(s[1] == src and s[2] == dat for s in loc["sites"]):
                continue
            k = f"{src}{dat}"
            stubs[(src, dat)] = a.here()
            a.label(k)
            a.emit(0x51, 0x52)                            # push ecx; push edx
            # the name: the patched function's first argument ([esp+0x10] here), or a register
            a.emit({"stack": b"\xff\x74\x24\x10", "ebx": b"\x53", "edi": b"\x57"}[src])
            a.rel32(0xE8, "exists")                       # call exists
            a.emit(0x83, 0xC4, 0x04)                      # add esp, 4
            a.emit(0x85, 0xC0); a.short(0x75, k + "loose")  # test eax, eax; jne loose
            a.emit(0xA1, p32(loc[dat]))                   # mov eax, [archive]
            a.emit(0x5A, 0x59, 0xC3)                      # pop edx; pop ecx; ret
            a.label(k + "loose")
            a.emit(0x33, 0xC0, 0x5A, 0x59, 0xC3)          # xor eax, eax; pop edx; pop ecx; ret
    return a.done(), stubs


def is_patched(data: bytes) -> bool:
    return Xbe(data).cave() is not None


def _patch(data: bytes, force: bool) -> bytes:
    x = Xbe(data)
    if x.cave() is not None:
        raise PatchError("the XBE is already patched")
    if x.build is None and not force:
        raise PatchError(f"version {x.version()} is not supported")
    if not x.text_digest_ok():
        raise PatchError("the .text digest does not match: the XBE was already changed by something else")
    loc = locate(x)
    if min(s["raw"] for s in x.sections) < HEADER_PAGE:
        raise PatchError("no free space after the header")
    start = (x.hsize + 15) & ~15
    sites = loc["sites"]
    # block: magic, old SizeOfHeaders, count, (address, 5 original bytes, 3 pad) per place, then the code
    table = MAGIC + struct.pack("<II", x.hsize, len(sites))
    for va, _, _ in sites:
        o = x.off(va)
        table += p32(va) + bytes(x.d[o:o + 5]) + b"\0\0\0"
    code_at = (start + len(table) + 15) & ~15
    body, stubs = code(x.base + code_at, loc)
    end = code_at + len(body)
    if end > HEADER_PAGE or any(x.d[start:end]):
        raise PatchError(f"the space after the header is too small or not empty ({start:#x}-{end:#x})")
    x.d[start:start + len(table)] = table
    x.d[code_at:end] = body
    struct.pack_into("<I", x.d, 0x108, end)  # SizeOfHeaders: the kernel loads the block with the header
    for va, src, dat in sites:
        o = x.off(va)
        if x.d[o] != 0xA1 or u32(x.d[o + 1:o + 5]) != loc[dat]:
            raise PatchError(f"{va:#x} is not mov eax,[{dat}]")
        x.d[o] = 0xE8
        struct.pack_into("<i", x.d, o + 1, stubs[(src, dat)] - (va + 5))
    x.fix_text_digest()
    return bytes(x.d)


def unpatch(data: bytes) -> bytes:
    x = Xbe(data)
    at = x.cave()
    if at is None:
        raise PatchError("the XBE is not patched")
    old, n = struct.unpack_from("<II", x.d, at + len(MAGIC))
    p = at + len(MAGIC) + 8
    for _ in range(n):
        o = x.off(u32(x.d[p:p + 4]))
        x.d[o:o + 5] = x.d[p + 4:p + 9]
        p += 12
    end = struct.unpack_from("<I", x.d, 0x108)[0]
    x.d[at:end] = bytes(end - at)
    struct.pack_into("<I", x.d, 0x108, old)
    x.fix_text_digest()
    return bytes(x.d)


def patch(data: bytes, force: bool = False) -> bytes:
    """The patched XBE; checked before it is returned: it reads back as patched, with a valid .text digest, and
    removing the patch gives back exactly the input."""
    out = _patch(data, force)
    x = Xbe(out)
    if x.cave() is None or not x.text_digest_ok() or unpatch(out) != data:
        raise PatchError("internal check failed: the patched XBE does not give back the original")
    return out


def describe(data: bytes) -> dict:
    """What the GUI and `info` show: version, state, whether the file is the known retail one, whether it can be
    patched."""
    x = Xbe(data)
    b = x.build
    patched = x.cave() is not None
    out = {"version": x.version(), "key": b.key if b else None, "supported": b is not None, "patched": patched,
           "run_in_emulator": bool(b and b.run_in_emulator), "retail": None, "signatures": None}
    if not patched:
        out["retail"] = bool(b and hashlib.sha1(data).hexdigest() == b.sha1)
        try:
            locate(x)
            out["signatures"] = "found"
        except PatchError as e:
            out["signatures"] = str(e)
    else:
        try:
            out["retail"] = bool(b and hashlib.sha1(unpatch(data)).hexdigest() == b.sha1)
        except PatchError:
            out["retail"] = False
    return out


def info_lines(data: bytes) -> list[str]:
    d = describe(data)
    lines = [f"version:  {d['version']}" + ("" if d["supported"] else "  (not supported)"),
             f"state:    {'patched' if d['patched'] else 'original'}"]
    if d["supported"]:
        lines.append("file:     " + ("the retail file" if d["retail"] else "differs from the retail file"))
        lines.append("tested:   " + ("started in Cxbx-Reloaded" if d["run_in_emulator"]
                                     else "checked on the file only (not started in an emulator yet)"))
    if d["signatures"] is not None:
        lines.append(f"patch:    {'can be applied' if d['signatures'] == 'found' else d['signatures']}")
    return lines


def backup_path(xbe: Path) -> Path:
    return xbe.with_name(xbe.name + ".orig")


def patch_file(xbe: Path, out: Path | None = None, force: bool = False, backup: bool = True) -> list[str]:
    """Patch xbe (in place, or into out); in place, a copy of the original is kept as <xbe>.orig unless one is
    already there. Returns what was done."""
    data = xbe.read_bytes()
    new = patch(data, force)
    done = []
    if out is None and backup and not backup_path(xbe).exists():
        shutil.copy2(xbe, backup_path(xbe))
        done.append(f"original kept as {backup_path(xbe).name}")
    target = out or xbe
    target.write_bytes(new)
    if target.read_bytes() != new:
        raise PatchError(f"{target}: the file written reads back different")
    done.append(f"patched: {target}")
    return done


def unpatch_file(xbe: Path, out: Path | None = None) -> list[str]:
    new = unpatch(xbe.read_bytes())
    target = out or xbe
    target.write_bytes(new)
    if target.read_bytes() != new:
        raise PatchError(f"{target}: the file written reads back different")
    return [f"patch removed: {target}"]


def find_xbes(path: Path) -> list[Path]:
    """The XBEs for a path given by the user: the file itself, or the .xbe files of a folder (default.xbe first)."""
    if path.is_file():
        return [path]
    if path.is_dir():
        return sorted((p for p in path.iterdir() if p.is_file() and p.suffix.lower() == ".xbe"),
                      key=lambda p: (p.name.lower() != "default.xbe", p.name.lower()))
    return []


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Loose-files patch for Crash Bandicoot: The Wrath of Cortex (Xbox).")
    ap.add_argument("cmd", choices=("info", "patch", "unpatch"))
    ap.add_argument("xbe", type=Path, help="the .xbe, or the game folder that holds it")
    ap.add_argument("-o", "--out", type=Path, help="file to write (without it the XBE itself is changed)")
    ap.add_argument("--no-backup", action="store_true", help="patch in place without keeping <xbe>.orig")
    ap.add_argument("--force", action="store_true", help="also try a version that is not supported")
    a = ap.parse_args(argv)
    xbes = find_xbes(a.xbe)
    if not xbes:
        print(f"error: no .xbe in {a.xbe}", file=sys.stderr)
        return 1
    if a.out and len(xbes) > 1:
        print("error: -o needs a single .xbe", file=sys.stderr)
        return 1
    status = 0
    for xbe in xbes:
        try:
            if a.cmd == "info":
                lines = info_lines(xbe.read_bytes())
            elif a.cmd == "patch":
                lines = patch_file(xbe, a.out, a.force, not a.no_backup)
            else:
                lines = unpatch_file(xbe, a.out)
            print(f"{xbe.name}:\n  " + "\n  ".join(lines))
        except (OSError, PatchError) as e:
            hint = " (--force to try it anyway)" if "not supported" in str(e) else ""
            print(f"{xbe.name}: error: {e}{hint}", file=sys.stderr)
            status = 1
    return status


if __name__ == "__main__":
    sys.exit(main())
