"""The game's characters, read from its program (the ELF the disc boots: SLES_503.86 in Europe, SLUS/SLPM elsewhere):
each character's folder and model in CHARS.DAT, its name, and the animations it plays (file, action, blend frames,
speed, flags, the levels it is loaded in), and from them the files the game loads for it.

    python -m crashwoc_ps2.formats.chars GAME_FOLDER [NAME]   # the characters, or one's files

The tables are found by what is in them, not at fixed addresses, so every release reads the same way (the European
1.0 and Platinum programs have them at different places).

The character table (191 records of 0x34 bytes, ended by a record with no folder and no file)
    0x00  char*  folder in CHARS.DAT's chars\\ ("a\\crash"); empty for an unused record
    0x04  char*  model file name ("crash": chars\\a\\crash\\crash.ghg)
    0x08  char*  name ("CRASH BANDICOOT"; the table is found by the first record's)
    0x0C  ptr    its animation table
    0x2C  f32    speed scale

An animation table: records of 0x18 bytes, up to one with no file or an action outside 0..117
    0x00  char*  file, in the character's folder, with no extension ("a\\run")
    0x04  i16    action
    0x06  u8, u8 frames of blend in and out
    0x08  f32    speed
    0x0C  u16    flags: 2 a joint clip (.ani) is loaded, 4 a face clip (.bsa)
    0x10  u64    levels it is loaded in (bit n: level n)

In some levels the game plays other tables instead of a character's own (the glider, the mosquito, the atlasphere,
the gyrocopter, the mine tub, the credits, Coco's dropship), and the space cutscenes have tables of their own
(26 cutscenes, a pointer pair each, to records of 0x80 bytes: i32 character, then a table of up to 5). Those are
found by their contents.
"""
from __future__ import annotations

import re
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .dat import Archive, Loose

ARCHIVE = "CHARS.DAT"
RECORD, ANIM = 0x34, 0x18
ACTIONS = 118
MAX_CHARACTERS = 256
FIRST_NAME = b"CRASH BANDICOOT"
LEVELS = 44
SPACE_LEVEL, SPACE_CUTS = 0x28, 26

# The tables played instead of a character's own: name, character, the levels it is picked in, and its contents
# (file, action) to find it by.
SPECIAL = (
    ("GLIDER", 0, lambda n: bool((1 << n) & 0x1001002000) and n != 0x1E,
     (("c\\gldridle", 98), ("c\\gldrleft", 101), ("c\\gldrrght", 103), ("h\\gldrvict", 117))),
    ("MOSQUITO", 0, lambda n: bool((1 << n) & 0x40000), (("d\\mosqdrve", 98), ("g\\mosqvict", 117))),
    ("ATLASPHERE", 0, lambda n: bool((1 << n) & 0x100210801),
     (("a\\walk", 113), ("b\\idle", 34), ("b\\itch", 35), ("b\\scratch", 36), ("b\\sigh", 61), ("c\\atlasrun", 104),
      ("c\\coldfing", 41), ("c\\shiver", 40), ("d\\atlsfall", 89), ("e\\taunt", 39))),
    ("GYRO", 0, lambda n: n == 0x1D,
     (("c\\cptrdown", 90), ("c\\cptridle", 98), ("c\\cptrleft", 101), ("c\\cptrrght", 103), ("c\\cptrup", 112),
      ("d\\cptrspin", 105))),
    ("MINETUB", 0, lambda n: n == 0x1C,
     (("e\\tubdie", 89), ("e\\tubidle", 104), ("e\\tubleft", 101), ("e\\tubright", 103))),
    ("CREDITS", 0, lambda n: n == 0x2B, (("g\\boogie", 34),)),
    ("DROPSHIP", 1, lambda n: bool((1 << n) & 0x4000000), (("a\\dropship", 98), ("b\\wave", 117))),
)
# The first space cutscene's first record: character, then its table's first entry (to find the cutscene table).
SPACE_FIRST = (1, 85, "userth1", 6)

# Characters whose animations the game loads from another's folder: index -> the folder's character.
FOLDER_OF = {0x54: 0, 0x9F: 0}
# Clips loaded for a character outside the tables (the loading screen's fall): character -> [(file, what)].
OUTSIDE = {0: [("g\\longfall", "loading screen")], 1: [("b\\falllong", "loading screen")]}


class CharsError(ValueError):
    pass


class Program:
    """The ELF's loaded segments: an address read as the bytes there, and searched."""

    def __init__(self, data: bytes):
        if data[:4] != b"\x7fELF":
            raise CharsError("not an ELF program")
        self.d = data
        phoff = struct.unpack_from("<I", data, 0x1C)[0]
        size, n = struct.unpack_from("<HH", data, 0x2A)
        self.loads = []
        for i in range(n):
            kind, off, vaddr, _, filesz = struct.unpack_from("<5I", data, phoff + i * size)
            if kind == 1:
                self.loads.append((vaddr, off, filesz))
        if not self.loads:
            raise CharsError("an ELF with nothing loaded")

    def at(self, addr: int, size: int) -> bytes | None:
        for vaddr, off, filesz in self.loads:
            if vaddr <= addr and addr + size <= vaddr + filesz:
                return self.d[off + addr - vaddr:off + addr - vaddr + size]
        return None

    def word(self, addr: int) -> int | None:
        b = self.at(addr, 4)
        return None if b is None else struct.unpack("<I", b)[0]

    def cstr(self, addr: int) -> str | None:
        """The NUL-terminated string at addr, or None where there is none (outside, or no end within 256 bytes)."""
        for vaddr, off, filesz in self.loads:
            if vaddr <= addr < vaddr + filesz:
                start = off + addr - vaddr
                end = self.d.find(b"\0", start, min(start + 256, off + filesz))
                return None if end < 0 else self.d[start:end].decode("latin-1")
        return None

    def strings(self, text: bytes) -> list[int]:
        """The addresses of text as a whole NUL-terminated string."""
        out = []
        for vaddr, off, filesz in self.loads:
            seg = self.d[off:off + filesz]
            for m in re.finditer(re.escape(text + b"\0"), seg):
                if m.start() == 0 or seg[m.start() - 1] == 0:
                    out.append(vaddr + m.start())
        return out

    def words(self, value: int) -> list[int]:
        """The 4-aligned addresses holding value."""
        out, pat = [], struct.pack("<I", value)
        for vaddr, off, filesz in self.loads:
            seg = self.d[off:off + filesz]
            i = seg.find(pat)
            while i >= 0:
                if (vaddr + i) % 4 == 0:
                    out.append(vaddr + i)
                i = seg.find(pat, i + 1)
        return out


@dataclass
class Anim:
    file: str
    action: int
    blend_in: int
    blend_out: int
    speed: float
    flags: int
    levbits: int


@dataclass
class Table:
    name: str                        # "" for the character's own
    levels: list[int] | None         # the levels it is picked in; None for the character's own
    anims: list[Anim]


@dataclass
class Character:
    index: int
    path: str                        # folder in chars\\ ("a\\crash"), "" for an unused record
    file: str                        # model file name
    name: str
    scale: float
    tables: list[Table] = field(default_factory=list)   # its own first

    @property
    def model(self) -> str:
        return f"chars\\{self.path}\\{self.file}.ghg"


@dataclass
class Need:
    """A file the game may load for a character: its path in CHARS.DAT and the (table, action) that play it."""
    key: str                         # the anim file as the tables name it, lower case: "a\\run"
    ext: str                         # ".ani" or ".bsa"
    path: str                        # in CHARS.DAT
    actions: list[tuple[str, int]] = field(default_factory=list)


def anim_table(prog: Program, addr: int, limit: int = 256) -> list[Anim]:
    out = []
    while addr and len(out) < limit:
        rec = prog.at(addr, ANIM)
        if rec is None:
            break
        fptr, action, bin_, bout, speed, flags, levbits = struct.unpack_from("<IhBBfH2xQ", rec)
        file = prog.cstr(fptr) if fptr else None
        if not file or not 0 <= action < ACTIONS:
            break
        out.append(Anim(file, action, bin_, bout, speed, flags, levbits))
        addr += ANIM
    return out


def find_table(prog: Program, wanted) -> int | None:
    """The address of the animation table holding exactly these (file, action) entries."""
    file, action = wanted[0]
    for s in prog.strings(file.encode("latin-1")):
        for at in prog.words(s):
            got = anim_table(prog, at, len(wanted) + 1)
            if [(a.file, a.action) for a in got] == list(wanted):
                return at
    return None


def character_table(prog: Program) -> int:
    for s in prog.strings(FIRST_NAME):
        for at in prog.words(s):
            rec = at - 8
            path, file = prog.word(rec), prog.word(rec + 4)
            if path and file and prog.cstr(path) and prog.cstr(file):
                return rec
    raise CharsError("no character table in the program (not this game?)")


def space_tables(prog: Program) -> list[tuple[int, int, list[Anim]]]:
    """(cutscene, character, table) of the space cutscenes."""
    cut1, char, file, action = SPACE_FIRST
    tab = None
    for s in prog.strings(file.encode("latin-1")):
        for at in prog.words(s):
            if prog.at(at + 4, 2) == struct.pack("<h", action) and prog.word(at - 8) == char:
                for ref in prog.words(at - 8):
                    tab = ref - 8 * cut1
                    break
        if tab is not None:
            break
    out = []
    if tab is None:
        return out
    for cut in range(SPACE_CUTS):
        space = prog.word(tab + 8 * cut) or 0
        for k in range(16):
            head = prog.at(space + 0x80 * k, 4) if space else None
            if head is None:
                break
            ch = struct.unpack("<i", head)[0]
            if ch == 0xFF or not 0 <= ch < MAX_CHARACTERS:
                break
            anims = anim_table(prog, space + 0x80 * k + 8, 5)
            if anims:
                out.append((cut, ch, anims))
    return out


def characters(program: bytes) -> tuple[list[Character], list[str]]:
    """The characters, with every table they play; and what could not be found (tables left out)."""
    prog = Program(program)
    at = character_table(prog)
    chars, missing = [], []
    for i in range(MAX_CHARACTERS):
        rec = prog.at(at + RECORD * i, RECORD)
        if rec is None:
            break
        path, file, name, anim = struct.unpack_from("<4I", rec)
        # the table ends at a record that is not one: no folder and no file, or a pointer to nothing
        if not (path or file) or any(p and prog.cstr(p) is None for p in (path, file, name)) or \
                (anim and prog.at(anim, ANIM) is None):
            break
        ch = Character(i, prog.cstr(path) or "" if path else "", prog.cstr(file) or "" if file else "",
                       prog.cstr(name) or "" if name else "", struct.unpack_from("<f", rec, 0x2C)[0])
        ch.tables.append(Table("", None, anim_table(prog, anim) if anim else []))
        chars.append(ch)
    for k, (name, char, picked, wanted) in enumerate(SPECIAL):
        addr = find_table(prog, wanted)
        if addr is None:
            missing.append(f"{name} table")
            continue
        earlier = [p for _, c, p, _ in SPECIAL[:k] if c == char]
        levels = [n for n in range(LEVELS) if picked(n) and not any(p(n) for p in earlier)]
        if char < len(chars):
            chars[char].tables.append(Table(name, levels, anim_table(prog, addr)))
    space = space_tables(prog)
    if not space:
        missing.append("space cutscene tables")
    for cut, ch, anims in space:
        if ch < len(chars):
            chars[ch].tables.append(Table(f"SPACE{cut}", [SPACE_LEVEL], anims))
    return chars, missing


def entries(ch: Character) -> list[tuple[Table, Anim, list[int]]]:
    """Every animation of every table with the levels it is loaded in: its own table's not where a special one is
    picked instead, and the space cutscenes pick theirs in the space level."""
    taken = {n for t in ch.tables if t.levels is not None for n in t.levels}
    out = []
    for t in ch.tables:
        for a in t.anims:
            bits = [n for n in range(LEVELS) if a.levbits >> n & 1]
            loaded = [n for n in bits if n in t.levels] if t.levels is not None else \
                [n for n in bits if n not in taken and n != SPACE_LEVEL]
            out.append((t, a, loaded))
    return out


def folder(chars: list[Character], ch: Character) -> str:
    return "chars\\" + chars[FOLDER_OF.get(ch.index, ch.index)].path + "\\"


def needs(arc: Archive, chars: list[Character], ch: Character) -> list[Need]:
    """The clips the game may load for a character and that CHARS.DAT has (it loads no others), in table order."""
    out: dict[tuple[str, str], Need] = {}
    base = folder(chars, ch)
    for t, a, _ in entries(ch):
        for flag, ext in ((2, ".ani"), (4, ".bsa")):
            if a.flags & flag:
                e = arc.find(base + a.file + ext)
                if e is not None:
                    out.setdefault((a.file.lower(), ext), Need(a.file.lower(), ext, e.path)).actions.append(
                        (t.name, a.action))
    for key, what in OUTSIDE.get(ch.index, ()):
        e = arc.find(base + key + ".ani")
        if e is not None:
            out.setdefault((key, ".ani"), Need(key, ".ani", e.path)).actions.append((what, -1))
    return list(out.values())


def boot_program(game: Path) -> Path:
    """The program the disc boots, from SYSTEM.CNF (BOOT2 = cdrom0:\\SLES_503.86;1), else the one SLxx_ file."""
    cnf = game / "SYSTEM.CNF"
    if cnf.is_file():
        m = re.search(rb"BOOT2\s*=\s*cdrom0:\\?([^;\r\n]+)", cnf.read_bytes())
        if m:
            name = m.group(1).decode("latin-1").strip()
            found = [p for p in game.iterdir() if p.name.lower() == name.lower()]
            if found:
                return found[0]
    found = [p for p in game.iterdir() if re.fullmatch(r"S[CL][EUPK][SMP]_\d{3}\.\d{2}", p.name, re.I)]
    if len(found) == 1:
        return found[0]
    raise CharsError(f"{game}: no SYSTEM.CNF or game program (SLES_503.86, SLUS_..., ...) there")


class Game:
    """A game folder: the disc's files as copied from it (CHARS.DAT, SYSTEM.CNF and the program), or as a disc
    tool extracts them (CHARS.DAT's entries loose under chars\\ instead of the archive)."""

    def __init__(self, folder: Path):
        folder = Path(folder)
        found = [p for p in folder.iterdir() if p.name.lower() == ARCHIVE.lower()] if folder.is_dir() else []
        loose = [p for p in folder.iterdir() if p.name.lower() == "chars" and p.is_dir()] if folder.is_dir() else []
        if not found and not loose:
            raise CharsError(f"{folder}: no {ARCHIVE} or chars folder there (the game folder is the disc's top "
                             f"folder)")
        self.folder = folder
        self.program = boot_program(folder)
        self.archive = Archive(found[0]) if found else Loose(folder, loose[0].name)
        self.characters, self.missing = characters(self.program.read_bytes())

    def playable(self) -> list[Character]:
        """The characters with a model in CHARS.DAT."""
        return [c for c in self.characters if c.path and self.archive.find(c.model) is not None]

    def find(self, which: str) -> Character:
        """A character by number (decimal or 0x..) or by name (whole, or a part only one name has)."""
        chars = self.playable()
        try:
            i = int(which, 0)
            hit = [c for c in chars if c.index == i]
            if hit:
                return hit[0]
        except ValueError:
            pass
        want = which.lower()
        found = [c for c in chars if want in (c.name.lower(), c.file.lower())] or \
            [c for c in chars if want in c.name.lower()]
        if len(found) != 1:
            names = ", ".join(f"{c.index:#04x} {c.name}" for c in found[:12])
            raise CharsError(f"{which!r}: {'no character' if not found else 'more than one: ' + names}")
        return found[0]

    def needs(self, ch: Character) -> list[Need]:
        return needs(self.archive, self.characters, ch)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) not in (1, 2):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        game = Game(Path(argv[0]))
        if len(argv) == 1:
            for c in game.playable():
                print(f"{c.index:#04x}  {c.name:24} {c.model}  {sum(len(t.anims) for t in c.tables)} animations")
        else:
            c = game.find(argv[1])
            print(f"{c.index:#04x} {c.name}: {c.model}")
            for n in game.needs(c):
                print(f"  {n.path}  ({len(n.actions)} uses)")
        for m in game.missing:
            print(f"not found: {m}", file=sys.stderr)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
