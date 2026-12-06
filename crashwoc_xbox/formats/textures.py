"""The textures of the Xbox Crash Bandicoot: The Wrath of Cortex: the texture set (TST0) of an .hgo model, a .nux
scene and a .nus scene, decoded to RGBA, encoded back, exported and imported as PNG.

    python -m crashwoc_xbox.formats.textures FILE [OUTDIR]   # lists the textures, writes OUTDIR/tex_NNN.png

FILE is an .hgo, .nux or .nus. Everything below was read from the NTSC executable (default.xbe, base 0x10000); the
VAs are of that build.

Chunks
------
The files are IFF-like: a 4-byte tag, an int32 size that counts the 8-byte header, then the payload. A negative size
marks a container whose payload is child chunks; the reader (begin block 0x97c50) takes the absolute value and does
not look at the sign, and end block (0x97ce0) seeks to the start plus the size, so whatever a reader leaves unread at
the end of a chunk is skipped. The texture set is a direct child of the file's root chunk:

    HGOF(-){ NTBL, TST0, MS00, TAS0, HGO0 }        .hgo   model: the HGOF loader calls 0xa83c0 at 0x9cbd1
    GSC0(-){ NTBL, TST0, ... }                    .nus   scene: the root switch at 0xa9ff0 -> 0xa9d40 -> 0xa83c0
    NUX0(-){ NTBL, TST0, MS00, GST0, ... }         .nux   scene: the root switch at 0xa9ff0 -> 0xa9750 -> 0xaee70

TST0 is negative (a container) in .hgo/.nus and positive in .nux; its payload is the same either way and the sign is
kept as it is. Inside it:

    TSH0  u32 count [u32 0]       the number of TXM0 that follow (old .nux add a zero: TSH0 size 16, not 12)
    TXM0  * count                 one texture each

Two TXM0 readers exist, one per root: 0xa83c0 for HGOF and GSC0 (the "hgo" layout) and 0xaee70 for NUX0 (the "nux"
layout). Each texture's index in the set is what the materials refer to.

The hgo layout (.hgo, .nus): reader 0xa83c0
-------------------------------------------
    u32 type, u32 width, u32 height, u32 levels
    level 0 pixels                       aa780(type, w, h) = w * h * bpp / 8 bytes, rows top to bottom, linear
    palette                              aa840(type): 64 bytes for type 4, 1024 for type 5, none otherwise

The reader reads type/width/height, reads `levels` and drops it, reads the pixels and the palette and hands them to
0xaa5a0 -> 0x3cfe0, which converts every texel to a D3DCOLOR (through D3DXColorAdjust* at 1.0, an identity) and makes
the D3D texture itself (swizzling, optional DXT compression). The .hgo files have levels 0 or 1 and one level. The
.nus files have levels 0 or the full chain count (log2 of the larger side + 1), and then the chunk holds every mip
level after level 0, each half the size of the one before (sides clamped at 1, w * h * bpp / 8 bytes rounded
down), then the palette; chunks of the .nus are padded to 4 bytes. The game's reader would take the first bytes of
level 1 as the palette of such a texture (every .nus has a .nux of the same scene next to it, read by the other
path; whether the game loads the .nus at all was not checked); this module decodes them as they were written:
levels, then palette.

    type  bpp  texel bytes in the file                    on load (0x3cfe0)
    0     16   u16 LE: R bits 10-14, G 5-9, B 0-4          A = 255 if bit 0 is set, else 0 (as 0x3d0c0 does)
    1     16   as type 0
    2     24   B, G, R                                    A = 255
    3     32   A, B, G, R  (u32 LE = R<<24|G<<16|B<<8|A)   (big-endian RGBA, the GameCube layout)
    4     4    index, low nibble = the even texel         palette of 16 entries, each A, B, G, R as type 3
    5     8    index                                      palette of 256 entries, each A, B, G, R as type 3

The nux layout (.nux): reader 0xaee70
-------------------------------------
    u32 type, u32 width, u32 height, u32 levels, u32 alpha
    level 0 .. levels-1                  each read straight into the locked D3D surface: the Xbox hardware layout
    palette (types 4 and 5)              1024 bytes, read into a D3D palette of 256 entries (0x3ce90/0x3cec0)

`alpha` is read as a u16 into the texture table slot (+0x18 of the descriptor 0xaa650 copies) that 0x3cfe0 sets,
for an hgo-layout texture, when any texel has alpha <= 246. In the .nux files it is a flag of the exporter: every
texture with it set has such texels, but about one translucent texture in six has 0, so it is kept as read and an
encoded texture gets 1 when a texel has alpha <= 246.

`type` maps to an Xbox D3DFORMAT (the jump table at 0xaf060) passed to D3DDevice_CreateTexture (0x3cee0 -> 0xfe9c0)
with width, height and levels; the size of each level comes from GetLevelDesc (0x3cf70), so it is the Xbox surface
size:

    type  D3DFORMAT                   bytes per level                          texel / block layout
    0     0x05 D3DFMT_R5G6B5           w * h * 2                                swizzled, u16 LE
    1     0x02 D3DFMT_A1R5G5B5         w * h * 2                                swizzled, u16 LE
    3     0x06 D3DFMT_A8R8G8B8         w * h * 4                                swizzled, B, G, R, A
    5     0x0B D3DFMT_P8               w * h                                    swizzled index; palette B, G, R, A
    8     0x0C D3DFMT_DXT1             ceil(w/4) * ceil(h/4) * 8                DXT1 blocks, rows of blocks, linear
    9,10  0x0E D3DFMT_DXT2 / DXT3      ceil(w/4) * ceil(h/4) * 16               explicit 4-bit alpha + DXT1 colour
    11,12 0x0F D3DFMT_DXT4 / DXT5      ceil(w/4) * ceil(h/4) * 16               interpolated alpha + DXT1 colour

Types 2, 4, 6 and 7 have no entry (the format variable keeps a stale value) and are not used in .nux. Levels go down
with each side halved and clamped at 1 (a 1x1 DXT level is one block); the .nux files always carry the full chain.
The files use types 3, 5 and 12. "Swizzled" is the Xbox (NV2A) Morton order of a power-of-two surface: the texel
offset interleaves the bits of x and y, x first (bit 0 = x bit 0, bit 1 = y bit 0, ...), and once the shorter side
runs out of bits the longer side's remaining bits follow in order. DXT2 and DXT4 store premultiplied colour; it is
decoded as stored.

In the files: .hgo uses types 2, 3, 4, 5 (one level); .nus 2, 3, 4, 5 (some with mips); .nux 3, 5, 12.

Old .nux files (stuff/oldwumpa.nux, levels/b/logos/japlogos.nux, the demo's logos.nux) have TSH0 of 16 bytes (a
zero after the count), most TXM0 4 bytes longer than their levels (P8: the palette 4-byte aligned after the levels,
then 12 bytes more; the stray bytes end in pointer-like values) and 8 stray bytes at the end of the TST0. The reader
reads such a TXM0 the same way (end block skips the rest), except that it would read a P8 palette 1 to 3 bytes too
early; this module reads it aligned, as written. Texture.data keeps the stray bytes and TexSet.tail the TST0 ones.

API
---
    texsets(data) -> [TexSet]               every TST0 of a file, with its offset and layout
    TexSet.to_bytes()                       the TST0 chunk again, byte-identical when nothing changed
    replace_texset(data, ts) -> bytes       the file with a TexSet written back (container sizes updated)
    decode(tex, level=0) -> (w, h, rgba)    RGBA bytes, alpha 255 opaque, rows top to bottom
    encode(w, h, rgba, type, layout, levels=None) -> Texture
    export_png(tex, path), import_png(path, type, layout, ...) -> Texture
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

from . import png

HGO, NUX = "hgo", "nux"
ROOTS = {b"HGOF": HGO, b"GSC0": HGO, b"NUX0": NUX}
BPP = {0: 16, 1: 16, 2: 24, 3: 32, 4: 4, 5: 8}                 # aa780 (hgo layout)
PALETTE = {4: 16, 5: 256}                                     # aa840 (hgo layout), entries
D3DFORMAT = {0: 0x05, 1: 0x02, 3: 0x06, 5: 0x0B, 8: 0x0C, 9: 0x0E, 10: 0x0E, 11: 0x0F, 12: 0x0F}  # 0xaf060
NUX_BPP = {0: 16, 1: 16, 3: 32, 5: 8}
DXT_BLOCK = {8: 8, 9: 16, 10: 16, 11: 16, 12: 16}
TYPE_NAMES = {0: "16 bit", 1: "16 bit", 2: "24 bit", 3: "32 bit", 4: "16 colours (4 bit)", 5: "256 colours (8 bit)",
              8: "DXT1", 9: "DXT2", 10: "DXT3", 11: "DXT4", 12: "DXT5"}
ENCODABLE = {HGO: (2, 3, 4, 5), NUX: (3, 5)}


class TexError(ValueError):
    pass


def u32(d: bytes, o: int) -> int:
    return struct.unpack_from("<I", d, o)[0]


def i32(d: bytes, o: int) -> int:
    return struct.unpack_from("<i", d, o)[0]


def level_dims(w: int, h: int, n: int) -> list[tuple[int, int]]:
    """The (width, height) of each of n levels, each side halved and clamped at 1."""
    return [(max(1, w >> i), max(1, h >> i)) for i in range(max(1, n))]


def full_chain(w: int, h: int) -> int:
    """The number of levels of a full mip chain."""
    return max(w, h).bit_length()


class Texture:
    """One TXM0: the header fields and the payload after the header as it is in the file (any bytes after the levels
    and the palette included). `old`: a texture of an old .nux, whose palette starts 4-byte aligned."""

    def __init__(self, layout: str, type: int, width: int, height: int, levels: int, data: bytes,
                 alpha: int = 0, old: bool = False) -> None:
        self.layout, self.type, self.width, self.height = layout, type, width, height
        self.levels, self.alpha, self.old, self.data = levels, alpha, old, bytes(data)

    def __repr__(self) -> str:
        return (f"Texture({self.layout}, type {self.type}, {self.width}x{self.height}, levels {self.levels}, "
                f"{len(self.data)} bytes)")

    def header(self) -> bytes:
        head = struct.pack("<4I", self.type, self.width, self.height, self.levels)
        if self.layout == NUX:
            head += struct.pack("<I", self.alpha)
        return head

    def to_bytes(self) -> bytes:
        body = self.header() + self.data
        return b"TXM0" + struct.pack("<i", 8 + len(body)) + body

    def level_count(self) -> int:
        return max(1, self.levels) if self.layout == NUX or self.levels > 1 else 1

    def level_sizes(self) -> list[int]:
        dims = level_dims(self.width, self.height, self.level_count())
        if self.layout == HGO:
            if self.type not in BPP:
                raise TexError(f"unknown texture type {self.type}")
            return [w * h * BPP[self.type] // 8 for w, h in dims]
        if self.type in NUX_BPP:
            return [w * h * NUX_BPP[self.type] // 8 for w, h in dims]
        if self.type in DXT_BLOCK:
            return [((w + 3) // 4) * ((h + 3) // 4) * DXT_BLOCK[self.type] for w, h in dims]
        raise TexError(f"texture type {self.type} is not used by the .nux format")

    def palette_size(self) -> int:
        if self.layout == HGO:
            return PALETTE.get(self.type, 0) * 4
        return 1024 if self.type in (4, 5) else 0

    def parts(self) -> tuple[list[bytes], bytes]:
        """The level bytes and the palette bytes."""
        sizes, pos, levels = self.level_sizes(), 0, []
        start = sum(sizes)
        if self.old and self.palette_size():
            start += -start % 4
        need = start + self.palette_size()
        if len(self.data) < need:
            raise TexError(f"texture {self.width}x{self.height} type {self.type}: {len(self.data)} bytes of data, "
                           f"{need} needed")
        for n in sizes:
            levels.append(self.data[pos:pos + n])
            pos += n
        if self.layout == HGO and self.type == 4 and sizes[-1] == 0:
            levels[-1] = bytes(1)  # a 1x1 level of 4 bits is 0 bytes long (aa780 rounds down): read it as index 0
        return levels, self.data[start:need]


def expected_size(layout: str, type: int, w: int, h: int, levels: int) -> int:
    """The bytes of levels and palette a texture of these fields holds."""
    t = Texture(layout, type, w, h, levels, b"")
    return sum(t.level_sizes()) + t.palette_size()


def parse_texture(chunk: bytes, layout: str, old: bool = False) -> Texture:
    """A TXM0 chunk (header included); `old`: a TXM0 of an old .nux (TSH0 of 16 bytes)."""
    if chunk[:4] != b"TXM0":
        raise TexError(f"expected TXM0, found {chunk[:4]!r}")
    size = abs(i32(chunk, 4))
    t, w, h, n = struct.unpack_from("<4I", chunk, 8)
    if layout == HGO:
        return Texture(HGO, t, w, h, n, chunk[24:size])
    return Texture(NUX, t, w, h, n, chunk[28:size], u32(chunk, 24), old)


class TexSet:
    """A TST0 chunk: its TSH0 payload (count, and any further words) and the textures."""

    def __init__(self, layout: str, textures: list[Texture], negative: bool = True, tsh_extra: bytes = b"",
                 offset: int = -1, size: int = 0, tail: bytes = b"") -> None:
        self.layout, self.textures, self.negative, self.tsh_extra = layout, textures, negative, tsh_extra
        self.tail = tail  # bytes after the last TXM0 (8 in the old .nux files)
        self.offset, self.size = offset, size  # where it was read from, and its length in bytes

    def to_bytes(self) -> bytes:
        tsh = struct.pack("<I", len(self.textures)) + self.tsh_extra
        body = b"TSH0" + struct.pack("<i", 8 + len(tsh)) + tsh
        body += b"".join(t.to_bytes() for t in self.textures) + self.tail
        size = 8 + len(body)
        return b"TST0" + struct.pack("<i", -size if self.negative else size) + body


def parse_texset(d: bytes, offset: int, layout: str) -> TexSet:
    """The TST0 chunk at offset of d."""
    if d[offset:offset + 4] != b"TST0":
        raise TexError(f"expected TST0 at {offset:#x}")
    size = i32(d, offset + 4)
    end = offset + abs(size)
    pos = offset + 8
    if d[pos:pos + 4] != b"TSH0":
        raise TexError(f"TST0 at {offset:#x} without TSH0")
    tsh = abs(i32(d, pos + 4))
    count = u32(d, pos + 8)
    extra = d[pos + 12:pos + tsh]
    pos += tsh
    textures = []
    for i in range(count):
        n = abs(i32(d, pos + 4)) if pos + 8 <= end else 0
        if d[pos:pos + 4] != b"TXM0" or n < 24 or pos + n > end:
            raise TexError(f"TST0 at {offset:#x}: texture {i} of {count} is invalid")
        textures.append(parse_texture(d[pos:pos + n], layout, bool(extra) and layout == NUX))
        pos += n
    return TexSet(layout, textures, size < 0, extra, offset, abs(size), d[pos:end])


def root_layout(d: bytes) -> str:
    """The TXM0 layout of a file, from its root chunk."""
    layout = ROOTS.get(d[:4])
    if layout is None:
        raise TexError(f"unrecognised file (header {d[:4]!r}): .hgo, .nux or .nus needed")
    return layout


def texsets(d: bytes) -> list[TexSet]:
    """Every TST0 among the root chunk's children."""
    layout = root_layout(d)
    end = min(len(d), abs(i32(d, 4)))
    pos, out = 8, []
    while pos + 8 <= end:
        tag, size = d[pos:pos + 4], abs(i32(d, pos + 4))
        if size < 8:
            break
        if tag == b"TST0":
            out.append(parse_texset(d, pos, layout))
        pos += size
    return out


def replace_texset(d: bytes, ts: TexSet) -> bytes:
    """The file with the TST0 read at ts.offset replaced by ts, the root chunk's size updated."""
    new = ts.to_bytes()
    out = bytearray(d[:ts.offset] + new + d[ts.offset + ts.size:])
    root = i32(d, 4)
    grow = len(new) - ts.size
    struct.pack_into("<i", out, 4, root - grow if root < 0 else root + grow)
    return bytes(out)


# Swizzling (Xbox NV2A Morton order).

_SWIZZLE: dict = {}


def swizzle_table(w: int, h: int) -> list[int]:
    """For each linear texel (y * w + x) its index in the swizzled surface."""
    key = (w, h)
    if key not in _SWIZZLE:
        if w & (w - 1) or h & (h - 1):
            raise TexError(f"a swizzled texture needs power-of-two sides, not {w}x{h}")
        wb, hb = w.bit_length() - 1, h.bit_length() - 1
        xbits, ybits, bit = [], [], 0
        for i in range(max(wb, hb)):
            if i < wb:
                xbits.append(bit)
                bit += 1
            if i < hb:
                ybits.append(bit)
                bit += 1
        xs = [sum(((x >> k) & 1) << b for k, b in enumerate(xbits)) for x in range(w)]
        ys = [sum(((y >> k) & 1) << b for k, b in enumerate(ybits)) for y in range(h)]
        _SWIZZLE[key] = [yy + xx for yy in ys for xx in xs]
    return _SWIZZLE[key]


def unswizzle(data: bytes, w: int, h: int, bpp: int) -> bytes:
    """Swizzled texels of `bpp` bytes to linear order."""
    table = swizzle_table(w, h)
    if bpp == 1:
        return bytes(data[s] for s in table)
    return b"".join(data[s * bpp:(s + 1) * bpp] for s in table)


def swizzle(data: bytes, w: int, h: int, bpp: int) -> bytes:
    """Linear texels of `bpp` bytes to swizzled order."""
    table = swizzle_table(w, h)
    out = bytearray(w * h * bpp)
    for i, s in enumerate(table):
        out[s * bpp:(s + 1) * bpp] = data[i * bpp:(i + 1) * bpp]
    return bytes(out)


# Texel formats.

def _abgr(entries: bytes) -> list[bytes]:
    """A, B, G, R entries (hgo type 3 and hgo palettes) as RGBA."""
    return [bytes((entries[i + 3], entries[i + 2], entries[i + 1], entries[i])) for i in range(0, len(entries), 4)]


def _bgra(entries: bytes) -> list[bytes]:
    """B, G, R, A entries (D3DCOLOR: nux A8R8G8B8 and nux palettes) as RGBA."""
    return [bytes((entries[i + 2], entries[i + 1], entries[i], entries[i + 3])) for i in range(0, len(entries), 4)]


def _rgb565(v: int) -> bytes:
    r, g, b = v >> 11 & 31, v >> 5 & 63, v & 31
    return bytes((r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2, 255))


def _argb1555(v: int) -> bytes:
    r, g, b = v >> 10 & 31, v >> 5 & 31, v & 31
    return bytes((r << 3 | r >> 2, g << 3 | g >> 2, b << 3 | b >> 2, 255 if v & 0x8000 else 0))


def _hgo16(v: int) -> bytes:
    return bytes(((v >> 10 & 31) << 3, (v >> 5 & 31) << 3, (v & 31) << 3, 255 if v & 1 else 0))


def _colours565(c0: int, c1: int, four: bool) -> list[tuple]:
    def rgb(c):
        r, g, b = c >> 11 & 31, c >> 5 & 63, c & 31
        return (r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2)
    a, b = rgb(c0), rgb(c1)
    if four or c0 > c1:
        return [a + (255,), b + (255,), tuple((2 * x + y + 1) // 3 for x, y in zip(a, b)) + (255,),
                tuple((x + 2 * y + 1) // 3 for x, y in zip(a, b)) + (255,)]
    return [a + (255,), b + (255,), tuple((x + y) // 2 for x, y in zip(a, b)) + (255,), (0, 0, 0, 0)]


def decode_dxt(data: bytes, w: int, h: int, type: int) -> bytes:
    """RGBA of a DXT level (types 8..12)."""
    bw, bh = (w + 3) // 4, (h + 3) // 4
    size = DXT_BLOCK[type]
    out = bytearray(w * h * 4)
    for by in range(bh):
        for bx in range(bw):
            o = (by * bw + bx) * size
            alpha = None
            if type in (9, 10):
                bits = int.from_bytes(data[o:o + 8], "little")
                alpha = [(bits >> 4 * i & 15) * 17 for i in range(16)]
                o += 8
            elif type in (11, 12):
                a0, a1 = data[o], data[o + 1]
                bits = int.from_bytes(data[o + 2:o + 8], "little")
                if a0 > a1:
                    table = [a0, a1] + [((7 - i) * a0 + i * a1 + 3) // 7 for i in range(1, 7)]
                else:
                    table = [a0, a1] + [((5 - i) * a0 + i * a1 + 2) // 5 for i in range(1, 5)] + [0, 255]
                alpha = [table[bits >> 3 * i & 7] for i in range(16)]
                o += 8
            c0, c1, idx = struct.unpack_from("<HHI", data, o)
            cols = _colours565(c0, c1, type != 8)
            for i in range(16):
                x, y = bx * 4 + (i & 3), by * 4 + (i >> 2)
                if x < w and y < h:
                    c = cols[idx >> 2 * i & 3]
                    p = (y * w + x) * 4
                    out[p:p + 3] = bytes(c[:3])
                    out[p + 3] = c[3] if alpha is None else alpha[i]
    return bytes(out)


def decode(tex: Texture, level: int = 0) -> tuple[int, int, bytes]:
    """(width, height, RGBA) of one level, rows top to bottom, alpha 255 opaque."""
    levels, pal = tex.parts()
    if not 0 <= level < len(levels):
        raise TexError(f"level {level} does not exist (the texture has {len(levels)})")
    w, h = level_dims(tex.width, tex.height, len(levels))[level]
    data, t = levels[level], tex.type
    if tex.layout == HGO:
        if t in (0, 1):
            px = [_hgo16(v) for v in struct.unpack_from(f"<{w * h}H", data)]
        elif t == 2:
            px = [bytes((data[i + 2], data[i + 1], data[i], 255)) for i in range(0, w * h * 3, 3)]
        elif t == 3:
            px = _abgr(data)
        elif t == 4:
            cols = _abgr(pal)
            px = [cols[data[i >> 1] >> 4 * (i & 1) & 15] for i in range(w * h)]
        else:
            cols = _abgr(pal)
            px = [cols[i] for i in data]
        return w, h, b"".join(px)
    if t in DXT_BLOCK:
        return w, h, decode_dxt(data, w, h, t)
    data = unswizzle(data, w, h, NUX_BPP[t] // 8)
    if t == 3:
        px = _bgra(data)
    elif t == 5:
        cols = _bgra(pal)
        px = [cols[i] for i in data]
    else:
        conv = _rgb565 if t == 0 else _argb1555
        px = [conv(v) for v in struct.unpack(f"<{w * h}H", data)]
    return w, h, b"".join(px)


# Encoding.

def _pixels(rgba: bytes) -> list[tuple]:
    return [tuple(rgba[i:i + 4]) for i in range(0, len(rgba), 4)]


def mip(w: int, h: int, rgba: bytes) -> tuple[int, int, bytes]:
    """The next level: a 2x2 box filter (a side already 1 stays 1)."""
    nw, nh = max(1, w // 2), max(1, h // 2)
    sx, sy = (2 if w > 1 else 1), (2 if h > 1 else 1)
    out = bytearray(nw * nh * 4)
    for y in range(nh):
        for x in range(nw):
            acc = [0, 0, 0, 0]
            for dy in range(sy):
                for dx in range(sx):
                    p = ((y * sy + dy) * w + x * sx + dx) * 4
                    for c in range(4):
                        acc[c] += rgba[p + c]
            n = sx * sy
            out[(y * nw + x) * 4:(y * nw + x) * 4 + 4] = bytes((v + n // 2) // n for v in acc)
    return nw, nh, bytes(out)


def has_alpha(rgba: bytes) -> bool:
    """What 0x3cfe0 sets the texture's alpha flag on: a texel with alpha <= 246."""
    return any(a <= 246 for a in rgba[3::4])


def encode(width: int, height: int, rgba: bytes, type: int, layout: str = HGO, levels: int | None = None,
           palette: list | None = None, alpha: int | None = None) -> Texture:
    """A texture of `type` from RGBA (alpha 255 opaque). hgo layout: types 2, 3, 4, 5, one level unless `levels`
    (> 1, as in .nus) asks for a chain; nux layout: types 3 (A8R8G8B8) and 5 (P8), swizzled, with the full mip chain
    unless `levels` says otherwise. Paletted types keep the colours exactly when they fit the palette (`palette`, a
    list of RGBA tuples, forces one); otherwise they are quantised. `alpha` is the .nux alpha flag (default: whether
    any texel has alpha <= 246)."""
    if layout not in ENCODABLE:
        raise TexError(f"unknown layout {layout!r}")
    if type not in ENCODABLE[layout]:
        raise TexError(f"type {type} cannot be written in the .{layout} layout "
                       f"(possible types: {', '.join(map(str, ENCODABLE[layout]))})")
    if len(rgba) != width * height * 4 or width < 1 or height < 1:
        raise TexError(f"{len(rgba)} bytes of RGBA data for {width}x{height}")
    if layout == NUX or (levels or 0) > 1:
        if width & (width - 1) or height & (height - 1):
            raise TexError(f"the sides must be powers of two, not {width}x{height}")
    if layout == NUX:
        count = levels or full_chain(width, height)
    else:
        count = max(1, levels or 0)
    images = [(width, height, bytes(rgba))]
    while len(images) < count:
        images.append(mip(*images[-1]))
    pal_bytes = b""
    if type in (4, 5):
        n = PALETTE[type]
        if palette is None:
            palette, _ = png.quantise(_pixels(rgba), n)
        palette = [tuple(c) for c in palette][:n]
        if layout == HGO:
            pal_bytes = b"".join(bytes((a, b, g, r)) for r, g, b, a in palette)
            pal_bytes += bytes(n * 4 - len(pal_bytes))
        else:
            pal_bytes = b"".join(bytes((b, g, r, a)) for r, g, b, a in palette)
            pal_bytes += bytes(1024 - len(pal_bytes))
    out = []
    for w, h, px in images:
        if type in (4, 5):
            idx = png.nearest(palette, _pixels(px))
            if type == 4:
                idx += [0] * (len(idx) & 1)
                data = bytes(idx[i] | idx[i + 1] << 4 for i in range(0, len(idx), 2))[:w * h * 4 // 8]
            else:
                data = bytes(idx)
        elif type == 2:
            data = b"".join(bytes((px[i + 2], px[i + 1], px[i])) for i in range(0, len(px), 4))
        elif layout == HGO:   # type 3: A, B, G, R
            data = b"".join(bytes((px[i + 3], px[i + 2], px[i + 1], px[i])) for i in range(0, len(px), 4))
        else:                 # type 3: B, G, R, A
            data = b"".join(bytes((px[i + 2], px[i + 1], px[i], px[i + 3])) for i in range(0, len(px), 4))
        if layout == NUX:
            data = swizzle(data, w, h, 1 if type == 5 else 4)
        out.append(data)
    body = b"".join(out) + pal_bytes
    if layout == HGO:
        body += bytes(-len(body) % 4)
        return Texture(HGO, type, width, height, levels or 0, body)
    return Texture(NUX, type, width, height, count, body, alpha=int(has_alpha(rgba)) if alpha is None else alpha)


# PNG.

def png_bytes(tex: Texture, level: int = 0) -> bytes:
    """A level of the texture as an RGBA PNG."""
    w, h, rgba = decode(tex, level)
    return png.png_bytes(w, h, rgba)


def export_png(tex: Texture, path: Path | str, level: int = 0) -> None:
    Path(path).write_bytes(png_bytes(tex, level))


def read_png(path: Path | str) -> tuple[int, int, bytes, list | None]:
    """(width, height, RGBA, palette of an indexed PNG or None)."""
    path = Path(path)
    try:
        w, h, pixels, palette = png.png_decode(path.read_bytes(), path.name)
    except png.PngError as e:
        raise TexError(str(e)) from None
    if palette is not None:
        pixels = [palette[i] if i < len(palette) else (0, 0, 0, 0) for i in pixels]
    return w, h, b"".join(bytes(p) for p in pixels), palette


def import_png(path: Path | str, type: int, layout: str = HGO, levels: int | None = None) -> Texture:
    """A texture from a PNG; an indexed PNG whose palette fits keeps it as the texture's palette."""
    w, h, rgba, palette = read_png(path)
    if type in (4, 5) and palette is not None and len(palette) > PALETTE[type]:
        palette = None
    return encode(w, h, rgba, type, layout, levels, palette)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help") or len(argv) > 2:
        print(__doc__.split("\n\n")[1])
        return 0 if argv else 2
    path = Path(argv[0])
    out = Path(argv[1]) if len(argv) > 1 else None
    try:
        data = path.read_bytes()
        sets = texsets(data)
    except (OSError, TexError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if out:
        out.mkdir(parents=True, exist_ok=True)
    rebuilt = data
    for s, ts in enumerate(sets):
        print(f"TST0 at {ts.offset:#x} ({ts.layout}): {len(ts.textures)} textures")
        for i, t in enumerate(ts.textures):
            print(f"  {i:3d}  type {t.type:2d} {TYPE_NAMES.get(t.type, '?'):19s} {t.width:4d}x{t.height:<4d} "
                  f"levels {t.levels}  {len(t.data)} bytes")
            if out:
                name = f"tex_{i:03d}.png" if len(sets) == 1 else f"set{s}_tex_{i:03d}.png"
                try:
                    export_png(t, out / name)
                except TexError as e:
                    print(f"       cannot be decoded: {e}", file=sys.stderr)
        rebuilt = replace_texset(rebuilt, ts)
    print("rewrite identical:", "yes" if rebuilt == data else "NO")
    return 0


if __name__ == "__main__":
    sys.exit(main())
