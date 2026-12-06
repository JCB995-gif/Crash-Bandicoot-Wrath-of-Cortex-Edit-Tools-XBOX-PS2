"""RNC ProPack method 2 decompression, as the game's NuPPUnpack runs it on the PS2 scenes (.gsc) of the disc.

    python -m crashwoc_ps2.formats.rnc FILE [OUT]   # the unpacked size, and the unpacked bytes written to OUT

Layout
------
    0x00  "RNC" 0x02          signature and method
    0x04  u32 BE              unpacked size
    0x08  u32 BE              packed size (the bytes after the 18-byte header)
    0x0C  u16 BE, u16 BE      checksums of the unpacked and the packed data (not checked here)
    0x10  u8, u8              leeway, number of chunks
    0x12  packed data

The packed data is a bit stream read MSB first, one byte at a time, with literal runs and back references (offset
and length coded with variable-length prefixes); the stream of each chunk ends with a zero-length marker. unpack()
runs the same state machine as the game, so a file decodes to exactly the bytes the game sees. The game also reads an
unpacked scene (NuFileLoadBuffer takes either), so nothing here packs: a scene written back stays unpacked.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

MAGIC = b"RNC\x02"


class RncError(ValueError):
    pass


def is_rnc(data: bytes) -> bool:
    return bytes(data[:4]) == MAGIC


def rnc_unpack(data: bytes) -> bytes:
    """The unpacked bytes of an RNC method 2 file."""
    if data[:4] != MAGIC or len(data) < 18:
        raise RncError("not an RNC method 2 file")
    size, packed = struct.unpack_from(">II", data, 4)
    if 18 + packed > len(data):
        raise RncError(f"RNC data of {packed} bytes in a file of {len(data)}")
    d, out = data, bytearray()
    st = {"bits": 0, "carry": 1, "i": 18}

    def refill():
        st["bits"] = (d[st["i"]] << 1) + st["carry"]
        st["i"] += 1
        st["carry"] = st["bits"] >> 8 & 1

    def nextbit():
        st["bits"] = st["bits"] << 1 & 0x1FF
        st["carry"] = st["bits"] >> 8 & 1

    def getbit() -> int:
        nextbit()
        st["bits"] &= 0xFF
        if st["bits"] == 0:
            refill()
        return st["carry"]

    def byte() -> int:
        st["i"] += 1
        return d[st["i"] - 1]

    refill()
    st["bits"] = st["bits"] << 1 & 0x1FF  # the two lock and key bits
    state, count, length = "next", 0, 0
    try:
        while True:
            if state == "next":
                nextbit()
                if not st["carry"]:
                    out.append(byte())
                    nextbit()
                    if not st["carry"]:
                        state = "literal"
                        continue
                st["bits"] &= 0xFF
                if st["bits"] == 0:
                    refill()
                    state = "copy" if st["carry"] else "literal"
                else:
                    state = "copy"
            elif state == "literal":
                out.append(byte())
                state = "next"
            elif state == "copy":
                count, length = 2, 0
                if not getbit():
                    state = "getlen"
                elif not getbit():
                    state = "getoffs"
                else:
                    count = 3
                    if getbit():
                        count = byte()
                        if count == 0:
                            state = "chunkend"
                            continue
                        count += 8
                    state = "getoffs_hi"
            elif state == "getlen":
                count = (count << 1) + getbit()
                state = "getoffs_hi"
                if getbit():
                    count = ((count - 1) << 1) + getbit()
                    if count == 9:
                        count = 3
                        for _ in range(4):
                            length = (length << 1) + getbit()
                        length += 2
                        for _ in range((length + 1) * 4):
                            out.append(byte())
                        state = "next"
            elif state == "getoffs_hi":
                state = "getoffs"
                if getbit():
                    length = (length << 1) + getbit()
                    if getbit():
                        length = ((length << 1) + getbit()) | 4
                        state = "swap" if getbit() else "getoffs_lo"
                    elif length != 0:
                        state = "swap"
                    else:
                        length = 1
                        state = "getoffs_lo"
            elif state == "getoffs_lo":
                length = (length << 1) + getbit()
                state = "swap"
            elif state == "swap":
                length = (length >> 8) | (length << 8 & 0xFF00)
                state = "getoffs"
            elif state == "getoffs":
                odd = count & 1
                length = byte() | (length & 0xFF00)
                count >>= 1
                src = len(out) - length - 1
                if odd:
                    out.append(out[src])
                    src += 1
                count -= 1
                if length == 0:
                    out += bytes([out[src]]) * (2 * (max(count, 0) + 1))
                else:
                    for _ in range(2 * (max(count, 0) + 1)):
                        out.append(out[src])
                        src += 1
                state = "next"
            else:  # chunkend
                nextbit()
                st["bits"] &= 0xFF
                if st["bits"] == 0:
                    refill()
                if not st["carry"]:
                    break
                state = "next"
    except IndexError:
        raise RncError("RNC data runs past the file") from None
    if len(out) != size:
        raise RncError(f"RNC unpacked {len(out)} bytes for {size}")
    return bytes(out)


def unpack(data: bytes) -> bytes:
    """The data unpacked when it is RNC-packed, else as it is."""
    return rnc_unpack(data) if is_rnc(data) else bytes(data)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) not in (1, 2):
        print(__doc__, file=sys.stderr)
        return 2
    data = Path(argv[0]).read_bytes()
    try:
        out = unpack(data)
    except RncError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"{'RNC-packed' if is_rnc(data) else 'not packed'}: {len(data)} -> {len(out)} bytes")
    if len(argv) == 2:
        Path(argv[1]).write_bytes(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
