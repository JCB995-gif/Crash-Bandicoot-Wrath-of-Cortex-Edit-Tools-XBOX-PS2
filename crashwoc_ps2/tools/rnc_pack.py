#!/usr/bin/env python3
"""RNC ProPack packer and unpacker for the PS2 files of Crash Bandicoot: The Wrath of Cortex (the .gsc scenes on
the disc are RNC-packed, method 2, header "RNC" 0x02).

    python rnc_pack.py pack        IN OUT              # pack one file (checked by unpacking it again)
    python rnc_pack.py unpack      IN OUT              # unpack one file (a file that is not packed is copied)
    python rnc_pack.py pack-folder IN_DIR OUT_DIR [--glob "*.gsc"] [--jobs N]
                                                       # pack every matching file (recursive, case-insensitive);
                                                       # a file already packed is copied as it is
    python rnc_pack.py check       FILE...             # pack, unpack, compare; sizes and ratio

rnc_pack_gui.pyw is the same in a window. Standard library only; no game data is included.

Layout
------
    0x00  "RNC" 0x02          signature and method
    0x04  u32 BE              unpacked size
    0x08  u32 BE              packed size (the bytes after the 18-byte header)
    0x0C  u16 BE              CRC-16 of the unpacked data
    0x0E  u16 BE              CRC-16 of the packed data
    0x10  u8                  leeway (how far the unpacked data can run ahead of the packed data, for unpacking
                              in place)
    0x11  u8                  number of chunks
    0x12  packed data

The CRC is the usual RNC one (reflected polynomial 0xA001, start 0). The packed data is one stream of bytes in
which single bits and whole bytes are interleaved: a byte of bits (read from the top bit down) is fetched when the
next bit is needed and the previous byte of bits is used up; a literal byte or an offset byte is fetched when it
is needed. The first two bits are the lock and key flags (both 0 here). Then, repeated:

    0                         one literal byte follows
    1 ...                     a copy or a run of literal bytes:
      1 0           + B       copy 2 bytes, offset B (distance B + 1, up to 256)
      1 1 0         + H + B   copy 3 bytes
      0 0 0         + H + B   copy 4          0 1 0         + H + B   copy 5
      0 0 1 0       + H + B   copy 6          0 0 1 1       + H + B   copy 7
      0 1 1 0       + H + B   copy 8
      0 1 1 1 nnnn            (nnnn + 3) * 4 literal bytes follow (12 to 72)
      1 1 1 + B     + H + B   copy B + 8 bytes (9 to 263)
      1 1 1 + 0               end of a chunk; then one bit: 1 another chunk follows, 0 the end

H is the high part of the offset (distance - 1 = H * 256 + B, so a distance of up to 4096):

    0 -> 0      1 1 0 -> 1      1 0 0 x -> 2 + x      1 a 1 b 1 -> 4 + 2a + b      1 a 1 b 0 x -> 8 + 4a + 2b + x

A copy may overlap the bytes it produces (distance 1 repeats a byte) and may reach back into the previous chunks;
a chunk holds at most 0x3000 unpacked bytes and no copy runs past its end, as in the original files.

The packer looks, at every position, for the longest earlier match within the 4096-byte window (the nearest one
among equals), and lets a longer match at the next byte win over the current one (lazy matching). Every packed
file is unpacked again before it is returned or written: it must give back exactly the input.
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import struct
import sys
import time
from pathlib import Path

MAGIC = b"RNC\x02"
HEADER_SIZE = 18
CHUNK = 0x3000
WINDOW = 4096
MAX_LEN = 263


class RncError(ValueError):
    pass


# ---------------------------------------------------------------------------------------------------- checksum
def _crc_table() -> list[int]:
    table = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
        table.append(c)
    return table


_CRC = _crc_table()


def crc16(data: bytes) -> int:
    """The RNC CRC-16 of data."""
    c, t = 0, _CRC
    for b in data:
        c = t[(c ^ b) & 0xFF] ^ (c >> 8)
    return c


def is_packed(data: bytes) -> bool:
    return bytes(data[:4]) == MAGIC


# ---------------------------------------------------------------------------------------------------- unpacking
def unpack(data: bytes) -> bytes:
    """The unpacked bytes of an RNC method 2 file; the header's sizes and both CRCs are checked."""
    if len(data) < HEADER_SIZE or not is_packed(data):
        raise RncError("not an RNC method 2 file")
    size, packed, crc_u, crc_p = struct.unpack_from(">IIHH", data, 4)
    if HEADER_SIZE + packed > len(data):
        raise RncError(f"RNC data of {packed} bytes in a file of {len(data) - HEADER_SIZE}")
    src = bytes(data[HEADER_SIZE:HEADER_SIZE + packed])
    if crc16(src) != crc_p:
        raise RncError("CRC of the packed data does not match")
    out = bytearray()
    st = [1, src[0] if src else 0, 6]  # position, byte of bits, bits left in it (after the lock and key bits)

    def bit() -> int:
        if not st[2]:
            st[1] = src[st[0]]
            st[0] += 1
            st[2] = 8
        st[2] -= 1
        return st[1] >> st[2] & 1

    try:
        while True:
            if not bit():  # 0: a literal byte
                out.append(src[st[0]])
                st[0] += 1
                continue
            if not bit():
                g = bit()
                if bit():
                    n = (3 + g) * 2 + bit()
                    if n == 9:  # a run of literal bytes
                        k = ((bit() << 3 | bit() << 2 | bit() << 1 | bit()) + 3) * 4
                        if st[0] + k > len(src):
                            raise IndexError
                        out += src[st[0]:st[0] + k]
                        st[0] += k
                        continue
                else:
                    n = 4 + g
            elif not bit():
                d = src[st[0]] + 1
                st[0] += 1
                if d > len(out):
                    raise RncError("RNC copy reaches before the start")
                s = len(out) - d
                out.append(out[s])
                out.append(out[s + 1])
                continue
            else:
                n = 3
                if bit():
                    n = src[st[0]]
                    st[0] += 1
                    if n == 0:  # end of a chunk
                        if bit():
                            continue
                        break
                    n += 8
            if not bit():
                hi = 0
            else:
                a = bit()
                if bit():
                    v = 4 | a << 1 | bit()
                    hi = v if bit() else v << 1 | bit()
                else:
                    hi = 1 if a else 2 | bit()
            d = (hi << 8 | src[st[0]]) + 1
            st[0] += 1
            if d > len(out):
                raise RncError("RNC copy reaches before the start")
            s = len(out) - d
            if d >= n:
                out += out[s:s + n]
            else:
                for j in range(s, s + n):
                    out.append(out[j])
    except IndexError:
        raise RncError("RNC data runs past its end") from None
    if len(out) != size:
        raise RncError(f"RNC unpacked {len(out)} bytes for {size}")
    if crc16(out) != crc_u:
        raise RncError("CRC of the unpacked data does not match")
    return bytes(out)


def unpack_any(data: bytes) -> bytes:
    """The data unpacked when it is RNC-packed, else as it is."""
    return unpack(data) if is_packed(data) else bytes(data)


# ---------------------------------------------------------------------------------------------------- packing
_LEN_BITS = {2: 2, 3: 3, 4: 3, 5: 3, 6: 4, 7: 4, 8: 4}
_HI_BITS = [1, 3, 4, 4, 5, 5, 5, 5, 6, 6, 6, 6, 6, 6, 6, 6]


def _match_bits(n: int, d: int) -> int:
    """Bits of a copy of n bytes at distance d (the flag bit included)."""
    if n == 2:
        return 11
    return 1 + _LEN_BITS.get(n, 11) + _HI_BITS[(d - 1) >> 8] + 8


def _longest(data: bytes, i: int, limit: int) -> tuple[int, int]:
    """(length, distance) of the longest match at i of at most limit bytes (0, 0 when there is none worth it)."""
    if limit < 2:
        return 0, 0
    lo = i - WINDOW if i > WINDOW else 0
    find = data.rfind
    if limit >= 3:
        s = find(data[i:i + 3], lo, i + 2)
    else:
        s = -1
    if s < 0:
        s = find(data[i:i + 2], i - 256 if i > 256 else 0, i + 1)
        return (2, i - s) if s >= 0 else (0, 0)
    best_n, best_s = 0, s
    while True:
        n = best_n + 1 if best_n else 3
        # extend the match found at s as far as it goes
        while n + 16 <= limit and data[s + n:s + n + 16] == data[i + n:i + n + 16]:
            n += 16
        while n < limit and data[s + n] == data[i + n]:
            n += 1
        best_n, best_s = n, s
        if n >= limit:
            break
        s = find(data[i:i + n + 1], lo, i + n)  # the nearest match one byte longer, if any
        if s < 0:
            break
    return best_n, i - best_s


class _Writer:
    """The interleaved stream of bits and bytes, in the order the unpacker reads them."""

    def __init__(self):
        self.out = bytearray(1)
        self.at = 0
        self.free = 6  # the lock and key bits (0, 0) come first

    def bits(self, value: int, count: int) -> None:
        out = self.out
        for k in range(count - 1, -1, -1):
            if not self.free:
                self.at = len(out)
                out.append(0)
                self.free = 8
            self.free -= 1
            if value >> k & 1:
                out[self.at] |= 1 << self.free

    def byte(self, b: int) -> None:
        self.out.append(b)


def _write_hi(w: _Writer, hi: int) -> None:
    if hi == 0:
        w.bits(0, 1)
    elif hi == 1:
        w.bits(0b110, 3)
    elif hi < 4:
        w.bits(0b1000 | (hi & 1), 4)
    elif hi < 8:
        w.bits(0b10101 | ((hi >> 1) & 1) << 3 | (hi & 1) << 1, 5)
    else:
        v = hi >> 1
        w.bits(0b101000 | ((v >> 1) & 1) << 4 | (v & 1) << 2 | (hi & 1), 6)


def _write_literals(w: _Writer, data: bytes, start: int, end: int) -> None:
    i = start
    while end - i >= 12:
        k = min(72, (end - i) & ~3)
        w.bits(0b10111, 5)
        w.bits(k // 4 - 3, 4)
        w.out += data[i:i + k]
        i += k
    while i < end:
        w.bits(0, 1)
        w.out.append(data[i])
        i += 1


def _write_match(w: _Writer, n: int, d: int) -> None:
    off = d - 1
    w.bits(1, 1)
    if n == 2:
        w.bits(0b10, 2)
        w.byte(off)
        return
    if n == 3:
        w.bits(0b110, 3)
    elif n <= 5:
        w.bits(0b000 | (n - 4) << 1, 3)
    elif n <= 8:
        w.bits({6: 0b0010, 7: 0b0011, 8: 0b0110}[n], 4)
    else:
        w.bits(0b111, 3)
        w.byte(n - 8)
    _write_hi(w, off >> 8)
    w.byte(off & 0xFF)


def _parse(data: bytes, start: int, end: int) -> list[tuple[int, int, int]]:
    """The copies (position, length, distance) chosen for data[start:end]; the bytes between them are literals."""
    tokens = []
    i = start
    nxt = None
    while i < end:
        n, d = nxt if nxt is not None else _longest(data, i, min(MAX_LEN, end - i))
        nxt = None
        if n < 2 or (n == 2 and d > 256):
            i += 1
            continue
        gain = 9 * n - _match_bits(n, d)
        if gain <= 0:
            i += 1
            continue
        if n < 64 and i + 1 < end:
            n2, d2 = _longest(data, i + 1, min(MAX_LEN, end - i - 1))
            if (n2 > 2 or d2 <= 256) and 9 * n2 - _match_bits(n2, d2) > gain:
                nxt = (n2, d2)  # a literal now, the longer match next
                i += 1
                continue
        tokens.append((i, n, d))
        i += n
    return tokens


def pack(data: bytes) -> bytes:
    """data packed as an RNC method 2 file (checked: unpacking it gives back data exactly)."""
    data = bytes(data)
    w = _Writer()
    chunks = max(1, -(-len(data) // CHUNK))
    ahead = 0  # how far the unpacked data runs ahead of the packed data read so far
    for c in range(chunks):
        start, end = c * CHUNK, min(len(data), (c + 1) * CHUNK)
        lit = start
        for i, n, d in _parse(data, start, end):
            _write_literals(w, data, lit, i)
            _write_match(w, n, d)
            lit = i + n
            ahead = max(ahead, lit - len(w.out))
        _write_literals(w, data, lit, end)
        ahead = max(ahead, end - len(w.out))
        w.bits(0b1111, 4)
        w.byte(0)
        w.bits(1 if c + 1 < chunks else 0, 1)
    body = bytes(w.out)
    leeway = max(0, ahead - (len(data) - len(body))) + 2  # 2 bytes to spare, as the original files have
    header = MAGIC + struct.pack(">IIHHBB", len(data), len(body), crc16(data), crc16(body), min(leeway, 255),
                                 chunks & 0xFF)  # the count modulo 256, as in the original files
    out = header + body
    if unpack(out) != data:
        raise RncError("internal error: the packed data does not unpack to the input")
    return out


# ---------------------------------------------------------------------------------------------------- files
def pack_file(src: Path, dst: Path) -> str:
    """Packs src into dst (a packed src is copied as it is); a line for the log."""
    raw = Path(src).read_bytes()
    t = time.perf_counter()
    if is_packed(raw):
        unpack(raw)
        out, what = raw, "already packed, copied"
    else:
        out, what = pack(raw), "packed"
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    Path(dst).write_bytes(out)
    return (f"{Path(src).name}: {what}, {len(raw)} -> {len(out)} bytes ({_ratio(len(out), len(raw))})"
            f" in {time.perf_counter() - t:.1f} s")


def unpack_file(src: Path, dst: Path) -> str:
    raw = Path(src).read_bytes()
    out = unpack_any(raw)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    Path(dst).write_bytes(out)
    what = "unpacked" if is_packed(raw) else "not packed, copied"
    return f"{Path(src).name}: {what}, {len(raw)} -> {len(out)} bytes"


def check_file(path: Path) -> tuple[bool, str]:
    """Packs the (unpacked) file and unpacks it again; (same bytes, a line for the log)."""
    raw = Path(path).read_bytes()
    plain = unpack_any(raw)
    t = time.perf_counter()
    packed = pack(plain)
    ok = unpack(packed) == plain
    line = (f"{Path(path).name}: unpacked {len(plain)}, packed {len(packed)} ({_ratio(len(packed), len(plain))})"
            + (f", file {len(raw)}" if is_packed(raw) else "") + f", {time.perf_counter() - t:.1f} s, "
            + ("OK" if ok else "MISMATCH"))
    return ok, line


def find_files(folder: Path, pattern: str = "*.gsc") -> list[Path]:
    """Files under folder (recursive) whose name matches pattern, case-insensitively."""
    pat = pattern.lower()
    return sorted(p for p in Path(folder).rglob("*") if p.is_file() and fnmatch.fnmatchcase(p.name.lower(), pat))


def _ratio(a: int, b: int) -> str:
    return f"{100 * a / b:.1f}%" if b else "-"


def _pack_job(args: tuple[str, str]) -> str:
    try:
        return pack_file(Path(args[0]), Path(args[1]))
    except (OSError, RncError) as e:
        return f"{Path(args[0]).name}: error: {e}"


def pack_folder(src: Path, dst: Path, pattern: str = "*.gsc", jobs: int = 0):
    """Packs every matching file of src into the same place under dst; yields a line per file."""
    src, dst = Path(src), Path(dst)
    work = [(str(p), str(dst / p.relative_to(src))) for p in find_files(src, pattern)]
    if not work:
        yield f"no file matching {pattern} in {src}"
        return
    jobs = jobs or min(len(work), os.cpu_count() or 1)
    if jobs > 1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(jobs) as ex:
            yield from ex.map(_pack_job, work)
    else:
        for w in work:
            yield _pack_job(w)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="RNC (method 2) packer and unpacker for the PS2 files of Crash "
                                             "Bandicoot: The Wrath of Cortex.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack", help="pack a file")
    p.add_argument("src")
    p.add_argument("dst")
    p = sub.add_parser("unpack", help="unpack a file")
    p.add_argument("src")
    p.add_argument("dst")
    p = sub.add_parser("pack-folder", help="pack every matching file of a folder into another folder")
    p.add_argument("src")
    p.add_argument("dst")
    p.add_argument("--glob", default="*.gsc", help="file names to pack (default *.gsc, case-insensitive)")
    p.add_argument("--jobs", type=int, default=0, help="files packed at once (default: one per CPU)")
    p = sub.add_parser("check", help="pack and unpack files, and compare")
    p.add_argument("files", nargs="+")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "pack":
            print(pack_file(Path(a.src), Path(a.dst)))
        elif a.cmd == "unpack":
            print(unpack_file(Path(a.src), Path(a.dst)))
        elif a.cmd == "pack-folder":
            if Path(a.dst).resolve() == Path(a.src).resolve():
                raise RncError("the output folder must differ from the input folder")
            bad = 0
            for line in pack_folder(Path(a.src), Path(a.dst), a.glob, a.jobs):
                print(line, flush=True)
                bad += ": error: " in line
            return 1 if bad else 0
        else:
            bad = 0
            for f in a.files:
                ok, line = check_file(Path(f))
                print(line, flush=True)
                bad += not ok
            return 1 if bad else 0
    except (OSError, RncError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
