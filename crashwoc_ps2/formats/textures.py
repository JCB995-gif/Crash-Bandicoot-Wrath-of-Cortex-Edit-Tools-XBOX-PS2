"""The textures of a PS2 scene (.gsc) or character model (.ghg): the native texture records, decoded to RGBA and
written back.

    python -m crashwoc_ps2.formats.textures FILE [OUTDIR]   # lists the textures, writes OUTDIR/tex_NNN.png

FILE is a .gsc (RNC-packed or not) or a .ghg. Every function here takes the unpacked bytes (rnc.unpack).

Where the records are
---------------------
A scene's textures are the records of its last TST0/TST2 block (ReadTextureSet; the game keeps only that one):

    u32 count, u32
    count * { u32 record size, u32 skip, skip bytes (padding: the record starts on a 128-byte boundary of the
              file), the record }

A skip of 0 means 8. A model (.ghg, NuGHGRead) has a header whose words are: i32 file size, i32 version, i32 texture
count, i32 offset of the texture table; the table holds the file offset of each record.

The native record (NuTexCreateNative)
-------------------------------------
    header, 16 bytes. Version 1:
        u16 width, u16 version (1), u16 height, u16, u32 GS memory used,
        u8 type, u8 psm (the sampled pixel format), u8 the uploaded psm, u8 levels (bits 0-6) | TCC (bit 7)
    version 0 (the u16 at 2 is 0): u32 width, u32 height, u32, u8 type, u8 psm (sampled and uploaded), u8 levels,
        u8 TCC
    CLUT (paletted types): u32 size (counting these 16 bytes), u32, u32, u32 psm (PSMCT32), then a GS upload of
        8x2 (16 colours) or 16x16 (256 colours, in the CSM1 order: bits 3 and 4 of the index swapped)
    per mip level: a level header (version 1: u32 size, u32 GS memory, u32 TBW, u32 DBW, u32 padding; version 0:
        u32 size, u32, u32 TBW, u32 padding), padding bytes, then the GS upload of the level

    type  sampled  uploaded  texels
    2     PSMCT24  PSMCT24   r, g, b
    3     PSMCT32  PSMCT32   r, g, b, a
    4     PSMT4    PSMT4     4-bit CLUT indices, the even texel in the low nibble
    5     PSMT8    PSMT8     8-bit CLUT indices
    6     PSMT4    PSMCT32   4-bit indices uploaded as a PSMCT32 image of w/2 x h/4 ("swizzled")
    7     PSMT8    PSMCT32   8-bit indices uploaded as a PSMCT32 image of w/2 x h/2 ("swizzled")

Each GS upload is a DMA chain (CNT tags go on, RET and END stop; each tag's upper word holds a VIF DIRECT) of GIF
packets: an A+D packet setting BITBLTBUF, TRXPOS, TRXREG (which must give the upload's width and height) and TRXDIR,
then IMAGE packets carrying the texels. The swizzled types are written to GS memory as PSMCT32 at buffer width DBW
and read back as PSMT8/PSMT4 at TBW: the GS memory tables below give where each texel lands (swizzle()).

Colours and alpha are the GS's: 0x80 is opaque. decode() gives RGBA with the alpha doubled (at most 255), as a PNG
shows it; the colour channels are as stored.

Writing
-------
replace() and apply_edits() write new texels and CLUTs into the IMAGE data of the record in place while a texture
keeps its size and type, so every packet stays as it was (and a texture whose pixels did not change keeps its
bytes). A texture given another size (a power of two from 8 to 1024 a side) or format gets a new record, laid out as
the game's exporter lays one out (header version 1, linear types 3, 4 or 5), and the texture set is rebuilt around
it: every record on a 128-byte boundary, the block grown by whole 128-byte steps so that the blocks after it keep
their alignment. In a model a new record goes at the end of the file, its table entry and the header's file size made
to match.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

from . import blocks as _blocks
from . import png as _png
from .rnc import is_rnc, unpack

TEXSETS = (b"TST0", b"TST2")
PSMCT32, PSMCT24, PSMT8, PSMT4 = 0x00, 0x01, 0x13, 0x14
# nutex_s.type: the sampled and the uploaded psm.
TYPES = {2: (PSMCT24, PSMCT24), 3: (PSMCT32, PSMCT32), 4: (PSMT4, PSMT4), 5: (PSMT8, PSMT8),
         6: (PSMT4, PSMCT32), 7: (PSMT8, PSMCT32)}
TYPE_NAMES = {2: "24 bit", 3: "32 bit", 4: "16 colours (4 bit)", 5: "256 colours (8 bit)",
              6: "16 colours (4 bit, swizzled)", 7: "256 colours (8 bit, swizzled)"}
MAX_SIZE = 1024  # the largest side a texture can have
MAX_LEVELS = 7


class TexError(ValueError):
    pass


# GS local memory: where a texel of each psm lands (the GS manual's block, column and pixel tables).

BLOCK32 = ((0, 1, 4, 5, 16, 17, 20, 21), (2, 3, 6, 7, 18, 19, 22, 23), (8, 9, 12, 13, 24, 25, 28, 29),
           (10, 11, 14, 15, 26, 27, 30, 31))
BLOCK4 = ((0, 2, 8, 10), (1, 3, 9, 11), (4, 6, 12, 14), (5, 7, 13, 15), (16, 18, 24, 26), (17, 19, 25, 27),
          (20, 22, 28, 30), (21, 23, 29, 31))
COLUMN32 = (
    (0, 1, 4, 5, 8, 9, 12, 13), (2, 3, 6, 7, 10, 11, 14, 15), (16, 17, 20, 21, 24, 25, 28, 29),
    (18, 19, 22, 23, 26, 27, 30, 31), (32, 33, 36, 37, 40, 41, 44, 45), (34, 35, 38, 39, 42, 43, 46, 47),
    (48, 49, 52, 53, 56, 57, 60, 61), (50, 51, 54, 55, 58, 59, 62, 63))
COLUMN8 = (
    (0, 4, 16, 20, 32, 36, 48, 52, 2, 6, 18, 22, 34, 38, 50, 54),
    (8, 12, 24, 28, 40, 44, 56, 60, 10, 14, 26, 30, 42, 46, 58, 62),
    (33, 37, 49, 53, 1, 5, 17, 21, 35, 39, 51, 55, 3, 7, 19, 23),
    (41, 45, 57, 61, 9, 13, 25, 29, 43, 47, 59, 63, 11, 15, 27, 31),
    (96, 100, 112, 116, 64, 68, 80, 84, 98, 102, 114, 118, 66, 70, 82, 86),
    (104, 108, 120, 124, 72, 76, 88, 92, 106, 110, 122, 126, 74, 78, 90, 94),
    (65, 69, 81, 85, 97, 101, 113, 117, 67, 71, 83, 87, 99, 103, 115, 119),
    (73, 77, 89, 93, 105, 109, 121, 125, 75, 79, 91, 95, 107, 111, 123, 127),
    (128, 132, 144, 148, 160, 164, 176, 180, 130, 134, 146, 150, 162, 166, 178, 182),
    (136, 140, 152, 156, 168, 172, 184, 188, 138, 142, 154, 158, 170, 174, 186, 190),
    (161, 165, 177, 181, 129, 133, 145, 149, 163, 167, 179, 183, 131, 135, 147, 151),
    (169, 173, 185, 189, 137, 141, 153, 157, 171, 175, 187, 191, 139, 143, 155, 159),
    (224, 228, 240, 244, 192, 196, 208, 212, 226, 230, 242, 246, 194, 198, 210, 214),
    (232, 236, 248, 252, 200, 204, 216, 220, 234, 238, 250, 254, 202, 206, 218, 222),
    (193, 197, 209, 213, 225, 229, 241, 245, 195, 199, 211, 215, 227, 231, 243, 247),
    (201, 205, 217, 221, 233, 237, 249, 253, 203, 207, 219, 223, 235, 239, 251, 255),
)
COLUMN4 = (
    (0, 8, 32, 40, 64, 72, 96, 104, 2, 10, 34, 42, 66, 74, 98, 106, 4, 12, 36, 44, 68, 76, 100, 108, 6, 14, 38, 46,
     70, 78, 102, 110),
    (16, 24, 48, 56, 80, 88, 112, 120, 18, 26, 50, 58, 82, 90, 114, 122, 20, 28, 52, 60, 84, 92, 116, 124, 22, 30,
     54, 62, 86, 94, 118, 126),
    (65, 73, 97, 105, 1, 9, 33, 41, 67, 75, 99, 107, 3, 11, 35, 43, 69, 77, 101, 109, 5, 13, 37, 45, 71, 79, 103,
     111, 7, 15, 39, 47),
    (81, 89, 113, 121, 17, 25, 49, 57, 83, 91, 115, 123, 19, 27, 51, 59, 85, 93, 117, 125, 21, 29, 53, 61, 87, 95,
     119, 127, 23, 31, 55, 63),
    (192, 200, 224, 232, 128, 136, 160, 168, 194, 202, 226, 234, 130, 138, 162, 170, 196, 204, 228, 236, 132, 140,
     164, 172, 198, 206, 230, 238, 134, 142, 166, 174),
    (208, 216, 240, 248, 144, 152, 176, 184, 210, 218, 242, 250, 146, 154, 178, 186, 212, 220, 244, 252, 148, 156,
     180, 188, 214, 222, 246, 254, 150, 158, 182, 190),
    (129, 137, 161, 169, 193, 201, 225, 233, 131, 139, 163, 171, 195, 203, 227, 235, 133, 141, 165, 173, 197, 205,
     229, 237, 135, 143, 167, 175, 199, 207, 231, 239),
    (145, 153, 177, 185, 209, 217, 241, 249, 147, 155, 179, 187, 211, 219, 243, 251, 149, 157, 181, 189, 213, 221,
     245, 253, 151, 159, 183, 191, 215, 223, 247, 255),
    (256, 264, 288, 296, 320, 328, 352, 360, 258, 266, 290, 298, 322, 330, 354, 362, 260, 268, 292, 300, 324, 332,
     356, 364, 262, 270, 294, 302, 326, 334, 358, 366),
    (272, 280, 304, 312, 336, 344, 368, 376, 274, 282, 306, 314, 338, 346, 370, 378, 276, 284, 308, 316, 340, 348,
     372, 380, 278, 286, 310, 318, 342, 350, 374, 382),
    (321, 329, 353, 361, 257, 265, 289, 297, 323, 331, 355, 363, 259, 267, 291, 299, 325, 333, 357, 365, 261, 269,
     293, 301, 327, 335, 359, 367, 263, 271, 295, 303),
    (337, 345, 369, 377, 273, 281, 305, 313, 339, 347, 371, 379, 275, 283, 307, 315, 341, 349, 373, 381, 277, 285,
     309, 317, 343, 351, 375, 383, 279, 287, 311, 319),
    (448, 456, 480, 488, 384, 392, 416, 424, 450, 458, 482, 490, 386, 394, 418, 426, 452, 460, 484, 492, 388, 396,
     420, 428, 454, 462, 486, 494, 390, 398, 422, 430),
    (464, 472, 496, 504, 400, 408, 432, 440, 466, 474, 498, 506, 402, 410, 434, 442, 468, 476, 500, 508, 404, 412,
     436, 444, 470, 478, 502, 510, 406, 414, 438, 446),
    (385, 393, 417, 425, 449, 457, 481, 489, 387, 395, 419, 427, 451, 459, 483, 491, 389, 397, 421, 429, 453, 461,
     485, 493, 391, 399, 423, 431, 455, 463, 487, 495),
    (401, 409, 433, 441, 465, 473, 497, 505, 403, 411, 435, 443, 467, 475, 499, 507, 405, 413, 437, 445, 469, 477,
     501, 509, 407, 415, 439, 447, 471, 479, 503, 511),
)


def addr32(x: int, y: int, bw: int) -> int:
    page = (y >> 5) * bw + (x >> 6)
    return (page * 2048 + BLOCK32[(y & 31) >> 3][(x & 63) >> 3] * 64 + COLUMN32[y & 7][x & 7]) * 4


def addr8(x: int, y: int, bw: int) -> int:
    page = (y >> 6) * (bw >> 1) + (x >> 7)
    return page * 8192 + BLOCK32[(y & 63) >> 4][(x & 127) >> 4] * 256 + COLUMN8[y & 15][x & 15]


def addr4(x: int, y: int, bw: int) -> int:
    page = (y >> 7) * (bw >> 1) + (x >> 7)
    return page * 16384 + BLOCK4[(y & 127) >> 4][(x & 127) >> 5] * 512 + COLUMN4[y & 15][x & 31]


_SWIZZLES: dict = {}


def swizzle(w: int, h: int, uw: int, uh: int, tbw: int, dbw: int, psmt4: bool) -> list:
    """For each texel of a PSMT8/PSMT4 image, the byte (PSMT8) or nibble (PSMT4) of the PSMCT32 upload holding it:
    the upload written at dbw and the image read back at tbw. None for a texel in GS memory the upload does not
    write (small PSMT4 images), which reads as 0."""
    key = (w, h, uw, uh, tbw, dbw, psmt4)
    if key not in _SWIZZLES:
        if dbw == 0 or dbw * 64 < uw or tbw < 2 or tbw * 64 < w:
            raise TexError(f"buffer widths {dbw}/{tbw} for {w}x{h}")
        word = {addr32(x, y, dbw) >> 2: y * uw + x for y in range(uh) for x in range(uw)}
        out = []
        for y in range(h):
            for x in range(w):
                n = addr4(x, y, tbw) if psmt4 else addr8(x, y, tbw) * 2
                b = n >> 1
                k = word.get(b >> 2)
                out.append(None if k is None else ((k * 4 + (b & 3)) * 2 + (n & 1) if psmt4 else k * 4 + (b & 3)))
        mapped = [k for k in out if k is not None]
        if len(set(mapped)) != len(mapped):
            raise TexError(f"swizzle of {w}x{h} maps two texels to one")
        _SWIZZLES[key] = out
    return _SWIZZLES[key]


# The records.

def u32(d, o) -> int:
    return struct.unpack_from("<I", d, o)[0]


def upload(d: bytes, start: int, end: int, w: int, h: int, size: int) -> list[tuple[int, int]]:
    """Where an upload's IMAGE bytes are: (offset, length) runs of the DMA chain from start (CNT tags go on, RET and
    END stop; the A+D TRXREG must say w x h)."""
    runs, got, p, trxreg = [], 0, start, False
    while got < size:
        if end - p < 16:
            raise TexError(f"upload of {w}x{h} runs past its block")
        tag = u32(d, p)
        tag_id, qwc = tag >> 28 & 7, tag & 0xFFFF
        if tag_id not in (1, 6, 7):
            raise TexError(f"DMA tag id {tag_id}")
        if u32(d, p + 12) >> 24 != 0x50:
            raise TexError("DMA tag without DIRECT")
        q = p + 16
        qend = end if (end - q) // 16 < qwc else q + qwc * 16
        while end - q >= 16 and q < qend and got < size:
            nloop, flg, nreg = u32(d, q) & 0x7FFF, u32(d, q + 4) >> 26 & 3, u32(d, q + 4) >> 28
            q += 16
            if flg == 0 and nreg == 1 and u32(d, q - 8) == 0xE:
                for _ in range(nloop):
                    if qend - q < 16:
                        raise TexError("A+D data runs past its DMA tag")
                    if d[q + 8] == 0x52:
                        trxreg = u32(d, q) & 0xFFF == w and u32(d, q + 4) & 0xFFF == h
                        if not trxreg:
                            raise TexError(f"TRXREG for an upload of {w}x{h}")
                    q += 16
            elif flg == 2:
                if not trxreg:
                    raise TexError("IMAGE data before TRXREG")
                n = min(nloop * 16, qend - q, size - got)
                runs.append((q, n))
                got += n
                q += min(nloop * 16, qend - q)
            else:
                raise TexError(f"GIF tag FLG {flg} NREG {nreg}")
        if tag_id != 1 or qend == end:
            break
        p = qend
    if got < size:
        raise TexError(f"upload of {w}x{h} has {got} of {size} bytes")
    return runs


def gather(d: bytes, runs) -> bytes:
    return b"".join(d[o:o + n] for o, n in runs)


def scatter(d: bytearray, runs, data: bytes) -> None:
    pos = 0
    for o, n in runs:
        d[o:o + n] = data[pos:pos + n]
        pos += n


def csm1(i: int) -> int:
    """A 256-colour CLUT's upload position of colour i (CSM1 swaps bits 3 and 4); its own inverse."""
    return (i & 0xE7) | (i & 0x10) >> 1 | (i & 0x08) << 1


class Level:
    """One mip level's upload: its size, the upload's size and buffer widths, and where its IMAGE bytes are."""

    def __init__(self, tex: "Texture", d: bytes, w: int, h: int, tbw: int, dbw: int, start: int, end: int):
        self.width, self.height, self.tbw, self.dbw = w, h, tbw, dbw
        swizzled = tex.type >= 6
        self.uw, self.uh = (w // 2, h // 4 if tex.psmt4 else h // 2) if swizzled else (w, h)
        n = w * h
        if swizzled:
            size = self.uw * self.uh * 4
        else:
            size = n // 2 if tex.psmt4 else n * 3 if tex.type == 2 else n * 4 if tex.type == 3 else n
        upload_shape = self.uw * 2 == w and self.uh * (4 if tex.psmt4 else 2) == h
        if self.uw == 0 or self.uh == 0 or swizzled and not upload_shape or tex.psmt4 and w & 1:
            raise TexError(f"type {tex.type} level of {w}x{h}")
        self.runs = upload(d, start, end, self.uw, self.uh, size)


class Texture:
    """One native record: its header and where its CLUT and the texels of each level are in the file.

    off, size      the record's place in the file
    width, height  level 0's size
    type           2..7 (TYPES); psmt4, ncolours (0, 16 or 256) follow from it
    version, tcc   the header version and the TCC bit (whether the texture's alpha is used)
    levels         one Level per mip level
    """

    def __init__(self, d: bytes, off: int, size: int):
        self.off, self.size = off, size
        end = off + size
        if size < 16:
            raise TexError(f"record of {size} bytes")
        self.version = struct.unpack_from("<H", d, off + 2)[0]
        if self.version == 1:  # u16 sizes, the upload psm, the level count and TCC in one byte
            self.width, self.height = struct.unpack_from("<H", d, off)[0], struct.unpack_from("<H", d, off + 4)[0]
            uppsm, mips, self.tcc = d[off + 14], d[off + 15] & 0x7F, bool(d[off + 15] >> 7)
        elif self.version == 0:  # u32 sizes
            self.width, self.height = u32(d, off), u32(d, off + 4)
            uppsm, mips, self.tcc = d[off + 13], d[off + 14], d[off + 15] != 0
        else:
            raise TexError(f"header version {self.version}")
        self.type, psm = d[off + 12], d[off + 13]
        if TYPES.get(self.type) != (psm, uppsm):
            raise TexError(f"type {self.type} with psm {psm:#x} uploaded as {uppsm:#x}")
        if not 1 <= mips <= MAX_LEVELS or not 0 < self.width <= MAX_SIZE or not 0 < self.height <= MAX_SIZE:
            raise TexError(f"{self.width}x{self.height} with {mips} levels")
        self.psmt4 = self.type in (4, 6)
        self.ncolours = (16 if self.psmt4 else 256) if self.type >= 4 else 0
        c = off + 16
        self.clut_runs = []
        if self.ncolours:
            csize = u32(d, c)
            if csize < 16 or csize > end - c or u32(d, c + 12) != PSMCT32:
                raise TexError("CLUT block")
            self.clut_runs = upload(d, c + 16, c + csize, 8 if self.psmt4 else 16, 2 if self.psmt4 else 16,
                                    self.ncolours * 4)
            c += csize
        head = 0x14 if self.version == 1 else 0x10
        self.levels = []
        for i in range(mips):
            if end - c < head:
                raise TexError(f"level {i} runs past the record")
            msize, tbw = u32(d, c), u32(d, c + 8)
            dbw, pad = (u32(d, c + 12), u32(d, c + 16)) if self.version == 1 else (tbw, u32(d, c + 12))
            if msize < head or c + pad + msize > end:
                raise TexError(f"level {i} of {msize} bytes runs past the record")
            self.levels.append(Level(self, d, max(self.width >> i, 1), max(self.height >> i, 1), tbw, dbw,
                                     c + head + pad, c + msize + pad))
            c += msize + pad
        self.end = c  # where the record's last level ends

    def clut(self, d: bytes) -> list[tuple[int, int, int, int]]:
        """The palette in index order, (r, g, b, a) with GS alpha (0x80 opaque)."""
        raw = gather(d, self.clut_runs)
        order = range(self.ncolours) if self.psmt4 else (csm1(i) for i in range(self.ncolours))
        return [tuple(raw[4 * j:4 * j + 4]) for j in order]

    def set_clut(self, d: bytearray, colours) -> None:
        raw = bytearray(4 * self.ncolours)
        for i, c in enumerate(colours):
            j = i if self.psmt4 else csm1(i)
            raw[4 * j:4 * j + 4] = bytes(c)
        scatter(d, self.clut_runs, raw)

    def texels(self, d: bytes, level: int = 0) -> list:
        """CLUT indices for the paletted types, else (r, g, b, a) per texel (GS alpha); row-major, top row first."""
        lv = self.levels[level]
        raw = gather(d, lv.runs)
        n = lv.width * lv.height
        if self.type >= 6:
            perm = swizzle(lv.width, lv.height, lv.uw, lv.uh, lv.tbw, lv.dbw, self.psmt4)
            if self.psmt4:
                return [0 if k is None else raw[k >> 1] >> (k & 1) * 4 & 15 for k in perm]
            return [0 if k is None else raw[k] for k in perm]
        if self.type == 4:
            return [raw[i >> 1] >> (i & 1) * 4 & 15 for i in range(n)]
        if self.type == 5:
            return list(raw)
        if self.type == 2:
            return [(raw[3 * i], raw[3 * i + 1], raw[3 * i + 2], 0x80) for i in range(n)]
        return [tuple(raw[4 * i:4 * i + 4]) for i in range(n)]

    def set_texels(self, d: bytearray, texels: list, level: int = 0) -> None:
        lv = self.levels[level]
        n = lv.width * lv.height
        if self.type >= 6:
            perm = swizzle(lv.width, lv.height, lv.uw, lv.uh, lv.tbw, lv.dbw, self.psmt4)
            raw = bytearray(gather(d, lv.runs))  # upload bytes no texel reads keep what they were
            if self.psmt4:
                for t, k in zip(texels, perm):
                    if k is not None:
                        raw[k >> 1] = raw[k >> 1] & (0xF0 if k & 1 == 0 else 0x0F) | t << (k & 1) * 4
            else:
                for t, k in zip(texels, perm):
                    if k is not None:
                        raw[k] = t
        elif self.type == 4:
            raw = bytearray(n // 2)
            for i, t in enumerate(texels):
                raw[i >> 1] |= t << (i & 1) * 4
        elif self.type == 5:
            raw = bytes(texels)
        elif self.type == 2:
            raw = b"".join(bytes(t[:3]) for t in texels)
        else:
            raw = b"".join(bytes(t) for t in texels)
        scatter(d, lv.runs, raw)

    def rgba(self, d: bytes, level: int = 0) -> bytes:
        """A level as RGBA bytes, the alpha doubled (at most 255)."""
        clut = self.clut(d) if self.ncolours else None
        out = bytearray()
        for t in self.texels(d, level):
            r, g, b, a = clut[t] if clut else t
            out += bytes((r, g, b, min(255, a * 2)))
        return bytes(out)


GHG_HEADER = 0x88


def is_ghg(d: bytes) -> bool:
    """Whether data is a character model (.ghg): not a scene's NU20, a header whose file size is the file's (at
    most) and a texture table inside it."""
    if len(d) < GHG_HEADER or bytes(d[:4]) in (b"NU20", b"RNC\x02"):
        return False
    size, _version, n, table = struct.unpack_from("<4i", d, 0)
    return 0 < size <= len(d) and 0 <= n <= 4096 and (n == 0 or GHG_HEADER <= table <= len(d) - 4 * n)


def ghg_textures(d: bytes) -> list[Texture]:
    """A model's records, where its texture table points, each as long as its levels."""
    _, _, n, table = struct.unpack_from("<4i", d, 0)
    out = []
    for i in range(n):
        off = struct.unpack_from("<i", d, table + 4 * i)[0]
        if not 0 < off < len(d):
            raise TexError(f"texture {i} at {off:#x}, outside the model")
        t = Texture(d, off, len(d) - off)
        t.size = t.end - off
        out.append(t)
    return out


def textures(d: bytes) -> list[Texture]:
    """The records of a scene's last texture set, as the game keeps them (a model's, from its texture table). d must
    be unpacked."""
    if is_rnc(d):
        raise TexError("RNC-packed data: unpack it first (rnc.unpack)")
    if is_ghg(d):
        return ghg_textures(d)
    found = _blocks.blocks(bytes(d))
    sets = [(off, size) for tag, off, size in found if tag in TEXSETS]
    if not sets:
        return []
    off, size = sets[-1]
    end = off + size
    n = u32(d, off)
    if n > size // 16:
        raise TexError(f"texture set of {size} bytes with {n} textures")
    p, out = off + 8, []
    for _ in range(n):
        rsize, skip = u32(d, p), u32(d, p + 4)
        p += 8 + (skip or 8)
        if p + rsize > end:
            raise TexError("texture set runs past its block")
        out.append(Texture(d, p, rsize))
        p += rsize
    return out


def decode(d: bytes, tex: Texture, level: int = 0) -> tuple[int, int, bytes]:
    """A texture level as (width, height, RGBA bytes): rows top to bottom, alpha doubled (0x80 -> 255)."""
    lv = tex.levels[level]
    return lv.width, lv.height, tex.rgba(d, level)


# Pictures and edits.

def gs_alpha(a: int) -> int:
    """A PNG alpha (255 opaque) as the GS's (0x80 opaque)."""
    return (a + 1) // 2


def png_alpha(a: int) -> int:
    """A GS alpha as a PNG's."""
    return min(255, a * 2)


def downsample(rgba: list, w: int, h: int) -> list:
    """The next mip level of an image: each texel the mean of the 2x2 (or 2x1) it covers."""
    nw, nh = max(w >> 1, 1), max(h >> 1, 1)
    out = []
    for y in range(nh):
        for x in range(nw):
            px = [rgba[min(2 * y + dy, h - 1) * w + min(2 * x + dx, w - 1)] for dy in (0, 1) for dx in (0, 1)]
            out.append(tuple((sum(c[k] for c in px) + 2) // 4 for k in range(4)))
    return out


class Image:
    """A picture for one level: RGBA tuples in PNG terms (alpha 255 opaque), with the palette and indices of an
    indexed PNG when it has them."""

    def __init__(self, w: int, h: int, rgba: list, indices: list | None = None, palette: list | None = None):
        self.width, self.height, self.rgba, self.indices, self.palette = w, h, rgba, indices, palette

    @classmethod
    def from_rgba(cls, w: int, h: int, rgba: bytes) -> "Image":
        if len(rgba) != w * h * 4:
            raise TexError(f"{len(rgba)} bytes of RGBA for {w}x{h}")
        return cls(w, h, list(struct.iter_unpack("4B", bytes(rgba))))

    @classmethod
    def from_png(cls, data: bytes, name: str = "PNG") -> "Image":
        w, h, pixels, palette = _png.png_decode(data, name)
        if palette is None:
            return cls(w, h, pixels)
        rgba = [palette[i] if i < len(palette) else (0, 0, 0, 0) for i in pixels]
        return cls(w, h, rgba, pixels, palette)

    def png(self) -> bytes:
        if self.indices is not None:
            return _png.png_bytes(self.width, self.height, bytes(self.indices), self.palette)
        return _png.png_bytes(self.width, self.height, b"".join(bytes(p) for p in self.rgba))

    def resized(self, w: int, h: int) -> "Image":
        """Bilinear (box when shrinking by halves) to w x h; the palette is dropped."""
        if (w, h) == (self.width, self.height):
            return self
        img = self
        while img.width >= 2 * w and img.height >= 2 * h:
            img = Image(max(img.width >> 1, 1), max(img.height >> 1, 1), downsample(img.rgba, img.width, img.height))
        if (w, h) == (img.width, img.height):
            return img
        src, sw, sh, out = img.rgba, img.width, img.height, []
        for y in range(h):
            fy = max(0.0, (y + 0.5) * sh / h - 0.5)
            y0 = min(int(fy), sh - 1)
            y1, ty = min(y0 + 1, sh - 1), fy - int(fy)
            for x in range(w):
                fx = max(0.0, (x + 0.5) * sw / w - 0.5)
                x0 = min(int(fx), sw - 1)
                x1, tx = min(x0 + 1, sw - 1), fx - int(fx)
                a, b, c, d = src[y0 * sw + x0], src[y0 * sw + x1], src[y1 * sw + x0], src[y1 * sw + x1]
                out.append(tuple(int((a[k] * (1 - tx) + b[k] * tx) * (1 - ty) + (c[k] * (1 - tx) + d[k] * tx) * ty
                                     + 0.5) for k in range(4)))
        return Image(w, h, out)


def texture_image(d: bytes, t: Texture, level: int = 0) -> Image:
    """A texture level as a picture: an indexed one (the CLUT as its palette) for the paletted types."""
    lv = t.levels[level]
    rgba = list(struct.iter_unpack("4B", t.rgba(d, level)))
    if t.ncolours:
        palette = [(r, g, b, png_alpha(a)) for r, g, b, a in t.clut(d)]
        return Image(lv.width, lv.height, rgba, t.texels(d, level), palette)
    return Image(lv.width, lv.height, rgba)


def png_bytes(d: bytes, t: Texture, level: int = 0) -> bytes:
    """A texture level as a PNG (indexed for the paletted types)."""
    return texture_image(d, t, level).png()


# The formats an edit can ask for, by their type: "best" keeps a paletted texture's format while the picture's
# colours fit its palette and goes to 32 bit when they do not, so that nothing is lost; "keep" keeps the format and
# quantises to the palette when the colours do not fit.
FORMATS = {"best": None, "keep": None, "16": 4, "256": 5, "32bit": 3}
NEW_RECORD = {2: 3, 6: 4, 7: 5}  # a new record is written linear, and in 32 bit where the texture was 24


def power_of_two(n: int) -> bool:
    return n >= 8 and n & (n - 1) == 0


def fit_size(w: int, h: int) -> tuple[int, int]:
    """For each side the power of two from 8 that holds it, at most MAX_SIZE."""
    def fit(n: int) -> int:
        p = 8
        while p < MAX_SIZE and p < n:
            p *= 2
        return p
    return fit(w), fit(h)


def lossless_type(images: dict[int, Image], t: Texture) -> int:
    """The texture's own type while the pictures fit it exactly, else 32 bit."""
    colours = {c for img in images.values() for c in img.rgba}
    if t.ncolours:
        return t.type if len(colours) <= t.ncolours else 3
    if t.type == 2 and any(c[3] != 255 for c in colours):
        return 3
    return t.type


class Edit:
    """What a texture should become: level 0 (and any mip level given), in a format (a FORMATS key); or a whole
    record as it is."""

    def __init__(self, images: dict[int, Image], fmt: str = "best", record: bytes | None = None):
        if fmt not in FORMATS:
            raise TexError(f"format {fmt}")
        self.images, self.format, self.record = images, fmt, record

    def target(self, t: Texture) -> tuple[int, int, int]:
        """The type, width and height the texture gets."""
        img = self.images[0]
        tex_type = lossless_type(self.images, t) if self.format == "best" else FORMATS[self.format] or t.type
        if tex_type != t.type or (img.width, img.height) != (t.width, t.height):
            tex_type = NEW_RECORD.get(tex_type, tex_type)
        return tex_type, img.width, img.height

    def in_place(self, t: Texture) -> bool:
        tex_type, w, h = self.target(t)
        return tex_type == t.type and (w, h) == (t.width, t.height) and \
            all(lv not in self.images or (img.width, img.height) == (t.levels[lv].width, t.levels[lv].height)
                for lv, img in self.images.items())


def unchanged(d: bytes, t: Texture, images: dict[int, Image], fmt: str) -> bool:
    """Whether the pictures show what the texture already holds (in the format asked for)."""
    if FORMATS[fmt] is not None and FORMATS[fmt] != t.type:
        return False
    for lv, img in images.items():
        if lv >= len(t.levels) or (img.width, img.height) != (t.levels[lv].width, t.levels[lv].height):
            return False
        if b"".join(bytes(p) for p in img.rgba) != t.rgba(d, lv):
            return False
        if img.palette is not None and t.ncolours and \
                (img.palette[:t.ncolours] != [(r, g, b, png_alpha(a)) for r, g, b, a in t.clut(d)]
                 or img.indices != t.texels(d, lv)):
            return False
    return True


def level_images(edit: Edit, t: Texture, d: bytes, tex_type: int, w: int, h: int) -> list[Image]:
    """Every level the result gets: the given ones, the others made from the level above."""
    nlevels = min(len(t.levels), 1 + min(w, h).bit_length() - 4) if (w, h) != (t.width, t.height) else len(t.levels)
    nlevels = max(nlevels, 1)
    out = []
    for lv in range(nlevels):
        lw, lh = max(w >> lv, 1), max(h >> lv, 1)
        img = edit.images.get(lv)
        if img is not None and (img.width, img.height) == (lw, lh):
            out.append(img)
        elif lv > 0:
            above = out[-1]
            out.append(Image(lw, lh, downsample(above.rgba, above.width, above.height)))
        else:
            raise TexError(f"level 0 of {img.width}x{img.height} for {lw}x{lh}")
    return out


def encode_levels(images: list[Image], ncolours: int) -> tuple[list | None, list]:
    """A CLUT (GS alpha) and the texels of each level: an indexed picture's palette and indices when they fit, else
    a palette quantised from level 0 and the nearest colour; for the direct types, the colours."""
    if not ncolours:
        return None, [[(r, g, b, gs_alpha(a)) for r, g, b, a in img.rgba] for img in images]
    pal = images[0].palette
    if pal is not None and all(img.palette == pal and img.indices is not None for img in images) and \
            max(max(img.indices) for img in images) < ncolours:
        colours, levels = pal[:ncolours], [img.indices for img in images]
    else:
        colours, first = _png.quantise(images[0].rgba, ncolours)
        levels = [first] + [_png.nearest(colours, img.rgba) for img in images[1:]]
    clut = [(r, g, b, gs_alpha(a)) for r, g, b, a in colours]
    return clut + [(0, 0, 0, 0)] * (ncolours - len(clut)), levels


GS_PAGE = {PSMCT32: (64, 32), PSMCT24: (64, 32), PSMT8: (128, 64), PSMT4: (128, 128)}  # a page's texels


def pages(psm: int, w: int, h: int) -> int:
    pw, ph = GS_PAGE[psm]
    return -(-w // pw) * -(-h // ph)


def upload_packet(w: int, h: int, data: bytes) -> bytes:
    """A GS upload as the exporter writes one: DMA tags with DIRECT, an A+D packet for TRXPOS, TRXREG and TRXDIR, then
    IMAGE packets (CNT tags while more follow, RET on the last)."""
    data = data + bytes(-len(data) % 16)
    gif = [struct.pack("<QQ", 3 | 1 << 15 | 1 << 60, 0xE) + struct.pack("<QQ", 0, 0x51) +
           struct.pack("<QQ", w | h << 32, 0x52) + struct.pack("<QQ", 0, 0x53)]
    for pos in range(0, len(data), 0x7FFF * 16):
        part = data[pos:pos + 0x7FFF * 16]
        gif.append(struct.pack("<QQ", len(part) // 16 | 1 << 15 | 2 << 58, 0) + part)
    tags, cur = [], b""
    for g in gif:
        if cur and (len(cur) + len(g)) // 16 > 0xFFFF:
            tags.append(cur)
            cur = b""
        cur += g
    tags.append(cur)
    out = b""
    for i, body in enumerate(tags):
        qwc = len(body) // 16
        out += struct.pack("<IIII", (6 if i == len(tags) - 1 else 1) << 28 | qwc, 0, 0, 0x50 << 24 | qwc) + body
    return out


def build_record(tex_type: int, w: int, h: int, levels: list, clut: list | None, tcc: bool) -> bytes:
    """A native record (header version 1) as the exporter lays one out from a 128-byte boundary: the CLUT upload,
    then per level its header, padding to 128 bytes and the upload."""
    psm, uppsm = TYPES[tex_type]
    used = pages(psm, w, h) + (1 if clut else 0)
    out = bytearray(struct.pack("<HHHHI4B", w, 1, h, 0, used * 32, tex_type, psm, uppsm, len(levels) | tcc << 7))
    if clut is not None:
        raw = bytearray(4 * len(clut))
        for i, c in enumerate(clut):
            j = i if len(clut) == 16 else csm1(i)
            raw[4 * j:4 * j + 4] = bytes(c)
        packet = upload_packet(8, 2, bytes(raw)) if len(clut) == 16 else upload_packet(16, 16, bytes(raw))
        out += struct.pack("<IIII", 16 + len(packet), 0x2000, 1, PSMCT32) + packet
    for lv, texels in enumerate(levels):
        lw, lh = max(w >> lv, 1), max(h >> lv, 1)
        if tex_type == 3:
            raw = b"".join(bytes(t) for t in texels)
            tbw = max(1, -(-lw // 64))
        else:
            if tex_type == 4:
                packed = bytearray(lw * lh // 2)
                for i, t in enumerate(texels):
                    packed[i >> 1] |= t << (i & 1) * 4
                raw = bytes(packed)
            else:
                raw = bytes(texels)
            tbw = max(2, -(-lw // 64))
            tbw += tbw & 1
        packet = upload_packet(lw, lh, raw)
        pad = -(len(out) + 0x14) % 128
        out += struct.pack("<IIIII", 0x14 + len(packet), pages(psm, lw, lh) * 8192, tbw, tbw, pad)
        out += bytes(pad) + packet
    return bytes(out)


def new_record(d: bytes, t: Texture, edit: Edit) -> bytes:
    tex_type, w, h = edit.target(t)
    if not (power_of_two(w) and power_of_two(h)) or w > MAX_SIZE or h > MAX_SIZE:
        raise TexError(f"{w}x{h}: each side must be a power of two from 8 to {MAX_SIZE}")
    images = level_images(edit, t, d, tex_type, w, h)
    clut, levels = encode_levels(images, {4: 16, 5: 256}.get(tex_type, 0))
    return build_record(tex_type, w, h, levels, clut, t.tcc)


def write_in_place(d: bytearray, t: Texture, edit: Edit) -> None:
    images = [edit.images.get(lv) or texture_image(d, t, lv) for lv in range(len(t.levels))]
    if 0 in edit.images:
        for lv in range(1, len(t.levels)):
            if lv not in edit.images:
                above = images[lv - 1]
                images[lv] = Image(above.width >> 1 or 1, above.height >> 1 or 1,
                                   downsample(above.rgba, above.width, above.height))
    clut, levels = encode_levels(images, t.ncolours)
    if clut is not None:
        t.set_clut(d, clut)
    for lv, texels in enumerate(levels):
        t.set_texels(d, texels, lv)


def rebuild_texset(d: bytes, records: list[bytes]) -> bytes:
    """The scene with its last texture set holding these records, each on a 128-byte boundary of the file (the
    entry's skip pads to it) and the block padded so that the blocks after it keep their alignment."""
    found = _blocks.blocks(bytes(d))
    off, size = [(o, s) for tag, o, s in found if tag in TEXSETS][-1]
    head = off - 8
    body = bytearray(d[off:off + 8])
    struct.pack_into("<I", body, 0, len(records))
    for rec in records:
        at = off + len(body) + 8
        skip = -at % 128 or 128
        body += struct.pack("<II", len(rec), skip) + bytes(skip) + rec
    body += bytes((size - len(body)) % 128)
    sign = -1 if struct.unpack_from("<i", d, head + 4)[0] < 0 else 1
    out = bytearray(d[:head]) + d[head:head + 4] + struct.pack("<i", sign * (8 + len(body))) + body + \
        d[off + size:]
    struct.pack_into("<i", out, 4, -len(out) if struct.unpack_from("<i", d, 4)[0] < 0 else len(out))
    return bytes(out)


def apply_ghg_edits(d: bytearray, texs: list[Texture], edits: dict[int, Edit]) -> bytes:
    """A model with the edits written: in place when a texture keeps its type and size, else a new record at the end
    of the file (on a 128-byte boundary, over the old one when that was last), its table entry and the header's file
    size set to match."""
    table = struct.unpack_from("<i", d, 12)[0]
    for i, edit in sorted(edits.items()):
        if i >= len(texs):
            raise TexError(f"texture {i} of {len(texs)}")
        t = texs[i]
        if edit.record is not None:
            if edit.record == bytes(d[t.off:t.off + t.size]):
                continue
            rec = edit.record
        elif edit.in_place(t):
            write_in_place(d, t, edit)
            continue
        else:
            rec = new_record(d, t, edit)
        if t.off + t.size >= len(d) - 127 and not any(u is not t and u.off >= t.off for u in texs):
            del d[t.off:]
        d += bytes(-len(d) % 128)
        at = len(d)
        d += rec
        struct.pack_into("<i", d, table + 4 * i, at)
        texs[i] = Texture(d, at, len(rec))
    struct.pack_into("<i", d, 0, len(d))
    return bytes(d)


def apply_edits(data: bytes, edits: dict[int, Edit]) -> bytes:
    """The unpacked scene (or model) with the edits written: in place when a texture keeps its type and size, else
    as new records in a rebuilt texture set (a model: apply_ghg_edits)."""
    d = bytearray(unpack(data))
    texs = textures(d)
    if is_ghg(d):
        return apply_ghg_edits(d, texs, edits)
    rebuilt = {}
    for i, edit in sorted(edits.items()):
        if i >= len(texs):
            raise TexError(f"texture {i} of {len(texs)}")
        if edit.record is not None:
            if edit.record != bytes(d[texs[i].off:texs[i].off + texs[i].size]):
                rebuilt[i] = edit.record
        elif edit.in_place(texs[i]):
            write_in_place(d, texs[i], edit)
        else:
            rebuilt[i] = new_record(d, texs[i], edit)
    if not rebuilt:
        return bytes(d)
    records = [rebuilt.get(i) or bytes(d[t.off:t.off + t.size]) for i, t in enumerate(texs)]
    return rebuild_texset(bytes(d), records)


def replace(data: bytes, index: int, w: int, h: int, rgba: bytes, fmt: str = "keep",
            indices: list | None = None, palette: list | None = None) -> bytes:
    """The unpacked file with texture index showing a new level 0 (smaller levels made from it): w x h RGBA bytes,
    rows top to bottom, alpha 255 opaque (as decode gives them). With indices and palette (RGBA tuples, alpha 255
    opaque) a paletted texture takes them as they are instead of a quantised palette.

    fmt (FORMATS): "keep" keeps the type (a paletted texture is quantised when the colours do not fit), "best" keeps
    it while nothing is lost and else writes 32 bit, "16", "256", "32bit" ask for one. Same size and type: written in
    place; else a new record. Pixels that show what the texture already holds leave the file as it is."""
    d = unpack(data)
    texs = textures(d)
    if not 0 <= index < len(texs):
        raise TexError(f"texture {index} of {len(texs)}")
    img = Image.from_rgba(w, h, rgba)
    if indices is not None or palette is not None:
        if indices is None or palette is None or len(indices) != w * h:
            raise TexError("indices and palette go together, an index per pixel")
        img.indices, img.palette = list(indices), [tuple(c) for c in palette]
    if unchanged(d, texs[index], {0: img}, fmt):
        return bytes(d)
    return apply_edits(d, {index: Edit({0: img}, fmt)})


def add_texture(data: bytes, w: int, h: int, rgba: bytes, mips: bool = False, fmt: str = "best") -> tuple[bytes, int]:
    """A scene with a picture added at the end of its texture set (its sides made powers of two from 8, its format
    the first texture's family as fmt chooses; with mips, its smaller levels too, down to 16 texels, at most 7). The
    new scene and the texture's number."""
    import copy
    d = unpack(data)
    if is_ghg(d):
        raise TexError("add_texture takes a scene")
    texs = textures(d)
    if not texs:
        raise TexError("the scene has no texture set to add to")
    img = Image.from_rgba(w, h, rgba)
    fw, fh = fit_size(w, h)
    if (fw, fh) != (w, h):
        img = img.resized(fw, fh)
    like = texs[0]
    if mips:  # a stand-in with as many levels as the picture can have, so the record gets them all
        like = copy.copy(like)
        like.levels = [like.levels[0]] * max(1, min(MAX_LEVELS, min(fw, fh).bit_length() - 4))
    record = new_record(d, like, Edit({0: img}, fmt))
    records = [bytes(d[t.off:t.off + t.size]) for t in texs] + [record]
    return rebuild_texset(d, records), len(texs)


def png_name(index: int, level: int) -> str:
    return f"tex_{index:03d}.png" if level == 0 else f"tex_{index:03d}_mip{level}.png"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) not in (1, 2):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        d = unpack(Path(argv[0]).read_bytes())
        texs = textures(d)
        out = Path(argv[1]) if len(argv) == 2 else None
        if out:
            out.mkdir(parents=True, exist_ok=True)
        for i, t in enumerate(texs):
            print(f"{i:3}: {t.width}x{t.height} type {t.type} ({TYPE_NAMES[t.type]}), {len(t.levels)} levels, "
                  f"header version {t.version}, at {t.off:#x}")
            if out:
                for lv in range(len(t.levels)):
                    (out / png_name(i, lv)).write_bytes(png_bytes(d, t, lv))
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"{len(texs)} textures")
    return 0


if __name__ == "__main__":
    sys.exit(main())
