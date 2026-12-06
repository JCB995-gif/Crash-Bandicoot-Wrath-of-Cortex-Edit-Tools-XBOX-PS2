"""Joint animations (.ani) and face / blend-shape animations (.bsa) of Crash Bandicoot: The Wrath of Cortex, the
same files on the PS2 as on the Xbox, and the evaluation that turns them into joint matrices.

    python -m crashwoc_ps2.formats.anim FILE [FRAME]   # nodes, moving channels, values at a frame, rewrite check

The file (anim data version 1, read by NuAnimDataLoadBuff)
----------------------------------------------------------
A memory image written by the exporter: every pointer is an exporter address and `address` (the second word of the
file) is the address of the file's first byte, so a pointer's file offset is pointer - address.

    header        i32 version (1), u32 address, ptr anim data
    anim data     f32 time (the length in frames), ptr node names (0 or NUL-separated, ending in two NULs),
                  i32 nchunks, ptr chunk table (nchunks pointers)
    chunk         i32 numnodes, i32 valid (a .ani counts its curve sets; most .bsa chunks hold 0), ptr curve-set
                  table (numnodes pointers, 0 for a node the chunk leaves alone), 2 words
    curve set     i32 flags (setflags), ptr constants (n f32), ptr curve table (n pointers, 0 for a constant
                  channel), i8 n (the channel count)
    curve         u32 mask (a bit per frame of the chunk that has a key), ptr keys, u32 nkeys, u32 flags (bit 0:
                  step curve)
    key           f32 time, f32 dtime (1 / the time to the next key), f32 slope, f32 value

An animation is cut into chunks of 32 frames (frames 1..32, 33..64, ...). In each chunk a channel is a constant or
a curve of keys: the first key is the last one at or before the chunk's first frame (mask bit 0), then one key for
each mask bit set, then one key past the chunk (the next key, or the end key past the last). A constant of FLT_MAX
marks a channel that has a curve.

A node is a joint of the model in a .ani (node i drives joint i of the skeleton) and a layer of the model in a .bsa
(a channel a blend shape weight). The nine joint channels are tx, ty, tz, rx, ry, rz (radians), sx, sy, sz
(NuAnimCurve2SetApplyToJoint).

The value of a channel at a frame (Ani.value, the game's NuAnimDataCalcTime then NuAnimCurveCalcVal2): the frame is
clamped to 1..time (a frame at or past the end reads time - 0.01, or 1 for a one-frame anim); the chunk is
(int(t) - 1) >> 5; in it the key is the one of the last set mask bit at or before the frame, and the value is the
Hermite cubic from that key to the next (or the key's value for a step curve).

The anim dict
-------------
Ani.to_anim gives the file as a dict that holds each channel over the whole anim (not chunk by chunk); write()
takes the same dict back:

    {"time": float, "nchunks": int, "ncurves": int,
     "nodes": [{"setflags": int, "curves": [curve, ...]}]}
    curve: {"channel": "tx".."sz" | "shapeN", "type": "constant", "value": float}
         | {"channel": ..., "type": "hermite" | "step",
            "keys": [{"frame": int, "time": float, "dtime": float, "value": float, "slope": float}],
            "end_key"?: {"time", "dtime", "value", "slope"}}

A key's `frame` is the frame whose mask bit holds it; `time` its time (usually the same). The end key is the key
after the last, which the last Hermite segment runs to. curve_value(curve, frame) evaluates a curve of this dict;
write(anim, like) lays the dict out as chunks again (a key put where each chunk starts, on the same cubic, so the
game's values are the same) and keeps every channel the dict did not change as `like` (the file read) has it.
A file rewritten from its own anim dict gives the same value for every channel at every frame (not the same
bytes: the writer lays the records out in its own order).

Posing a skeleton (what the game's NuHGobjEvalAnim2 does, before its Z mirror)
------------------------------------------------------------------------------
Matrices are 16 floats, row-major, for row vectors: a point p (x, y, z, 1) is transformed as p * M, so the rows
0..2 are the local X, Y, Z axes in the parent's space and elements 12..14 are the translation. Composition reads
left to right: world[j] = local[j] * world[parent[j]] (a root's world is its local).

The game works in a space mirrored in Z: the .ghg matrices (joint T, INV_WT, the vertex
positions) are in that mirrored space. The curves are in the exporter's own space (right-handed, Y up, the 3D
program's), which is the mirrored space's mirror: mirror(m) negates elements 2, 6, 8, 9, 11, 14 (it is S * m * S
with S = diag(1, 1, -1, 1)), turning a matrix of one space into the same transform in the other. mirror() of a
product is the product of the mirrors, so locals and worlds can be mirrored either before or after composing.

    bones = bones_from_ghg(g)             the skeleton of a model (formats.ghg.read; bind = T, game space)
    pose = Pose(anim, bones)               anim: an anim dict (a .ani's to_anim()), or None
    pose.local(i, frame, parent_scale)     joint i's local matrix in the exporter's space, and the scale its
                                           children inherit
    pose.world(frame)                      every joint's world matrix in the exporter's space
    pose_world(anim, bones, frame)         every joint's world matrix in the game's space (what a viewer draws)
    pose_locals(anim, bones, frame)        every joint's local matrix in the game's space
    skin_matrices(world, inverse_binds)    per joint inverse_bind * world: a bind-pose vertex (game space) times
                                           it gives the posed vertex
    face_weights(face_anim, frame)         a .bsa's weights per layer and blend shape at a frame

A joint the anim does not drive (no node, or a node without curves) keeps its bind pose (mirror(bind) in the
exporter's space). Per node, setflags (NuAnimCurve2SetApplyToJoint) decide what the channels do: 1 rotate by
rx, ry, rz (NuMtxSetRotateXYZ, the angles through the game's 65536-step trig table), 2 translate, 8 scale by sx, sy,
sz (then the children inherit the scale), 0x10 undo the parent's scale, 0x20 apply the joint's orient after the
rotation, 0x40 (on a root) the children do not inherit its scale. The joint's flag 8 makes the rotation and scale
turn about its locator_offset instead of its origin.

From poses back to curves (export)
----------------------------------
    anim_from_locals(frames, bones, old=None, setflags=None)   per-frame local matrices (game space) -> anim dict
    anim_from_worlds(frames, bones, old=None, setflags=None)   per-frame world matrices (game space) -> anim dict
    model_setflags(anim)                           the per-joint setflags bits that belong to the model (0x10,
                                                   0x20): take them from any retail .ani of the model
    face_anim_from_weights(samples, old=None)      per-frame blend shape weights -> face anim dict
    fit(samples, tol)                              a channel sampled on frames 1..n as a constant or Hermite keys

Frame f of the list is the anim's frame f + 1 (the first sample is frame 1).
"""
from __future__ import annotations

import bisect
import json
import math
import struct
import sys
from pathlib import Path

FLT_MAX = 3.4028234663852886e38
CHUNK = 32
# What the game reads from each curve of a node (NuAnimCurve2SetApplyToJoint); a face node: a weight per shape.
CHANNELS = {
    "joint": ("tx", "ty", "tz", "rx", "ry", "rz", "sx", "sy", "sz"),
    "face": (),
}
JOINT_CHANNELS = CHANNELS["joint"]
IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
MIRROR = (2, 6, 8, 9, 11, 14)  # the entries the game negates: Z mirrored on both sides
# Tolerances of the keys fitted to sampled channels: radians, units, scale.
TOLERANCE = {"t": 1e-4, "r": 5e-4, "s": 1e-4}
FACE_TOLERANCE = 1e-3


class AniError(ValueError):
    pass


# ---------------------------------------------------------------- floats and curves of the anim dict

def f32(x: float) -> float | str:
    """A float32 as a JSON-safe value: a number, or its bits as a hex string when JSON cannot hold it (NaN, inf)."""
    return x if math.isfinite(x) else f"0x{struct.unpack('<I', struct.pack('<f', x))[0]:08x}"


def unf32(x: float | str) -> float:
    """The float of a value f32() gave (a number as it is, a hex string as its float32 bits)."""
    return struct.unpack("<f", struct.pack("<I", int(x, 16)))[0] if isinstance(x, str) else x


def keyed(curve: dict) -> bool:
    """Whether a curve of the anim dict has keys (else it is a constant)."""
    return curve["type"] not in ("constant", 0)


def curve_value(curve: dict, frame: float) -> float:
    """A curve at a frame as NuAnimCurve2CalcVal works it out: the last key at or before the frame, Hermite to the
    key after it (the end key past the last), or that key's value for a step curve; the first key before it."""
    if not keyed(curve):
        return unf32(curve["value"])
    keys = sorted(curve["keys"], key=lambda k: k["frame"])
    if not keys:
        return 0.0
    i = max(0, sum(1 for k in keys if k["frame"] <= frame) - 1)
    key = keys[i]
    if curve["type"] == "step":
        return unf32(key["value"])
    nxt = keys[i + 1] if i + 1 < len(keys) else curve.get("end_key")
    if nxt is None:
        return unf32(key["value"])  # the last key, nothing after it to go to
    t0, t1 = unf32(key["time"]), unf32(nxt["time"])
    v0, v1 = unf32(key["value"]), unf32(nxt["value"])
    dt = t1 - t0
    u = (frame - t0) * unf32(key["dtime"]) if frame != t0 else 0.0  # a last key's dtime can be 1/0
    a, b, c = v0 - v1, unf32(key["slope"]) * dt, unf32(nxt["slope"]) * dt
    return ((u * (2 * a + b + c) - 3 * a - 2 * b - c) * u + b) * u + v0


def set_dtimes(curve: dict, around: int | None = None) -> None:
    """A Hermite curve's dtime (1 / the time to the next key; 1 for the last) after keys moved: for the keys next to
    index around, or for all."""
    if curve["type"] != "hermite":
        return
    keys = curve["keys"]
    keys.sort(key=lambda k: k["frame"])
    for i in range(len(keys)) if around is None else (around - 1, around):
        if 0 <= i < len(keys):
            nxt = keys[i + 1] if i + 1 < len(keys) else curve.get("end_key")
            dt = unf32(nxt["time"]) - unf32(keys[i]["time"]) if nxt else 0.0
            keys[i]["dtime"] = 1.0 / dt if dt > 0 else 1.0


# ---------------------------------------------------------------- the file

class Ani:
    """The file as it is: version, address, time, raw node names, chunks (a list a node: None or a curve set)."""

    def __init__(self, data: bytes):
        if len(data) < 12:
            raise AniError("file too short")
        self.version, self.base, ptr = struct.unpack_from("<iIi", data, 0)
        if self.version != 1:
            raise AniError(f"version {self.version}: the game reads only version 1")
        self.d = data
        off = self.at(ptr, 16)
        self.time, names, nchunks, chunks = struct.unpack_from("<fiii", data, off)
        self.names = None
        self.chunks: list[list] = []
        self.valid: list[int] = []
        for c in range(max(0, nchunks)):
            co = self.at(struct.unpack_from("<i", data, self.at(chunks, 4 * nchunks) + 4 * c)[0], 20)
            numnodes, valid, sets, _, _ = struct.unpack_from("<iiiii", data, co)
            nodes = []
            for j in range(max(0, numnodes)):
                sp = struct.unpack_from("<i", data, self.at(sets, 4 * numnodes) + 4 * j)[0]
                nodes.append(self.curveset(sp) if sp else None)
            self.chunks.append(nodes)
            self.valid.append(valid)
        if names:
            start = self.at(names, 1)
            self.names = data[start:data.find(b"\0\0", start) + 1]

    def at(self, ptr: int, size: int) -> int:
        off = (ptr - self.base) & 0xFFFFFFFF
        if ptr == 0 or off + size > len(self.d):
            raise AniError(f"record at {off:#x} outside the file")
        return off

    def curveset(self, ptr: int) -> dict:
        o = self.at(ptr, 16)
        flags, consts, setp, n = struct.unpack_from("<iiib", self.d, o)
        n = max(0, n)
        constants = list(struct.unpack_from(f"<{n}f", self.d, self.at(consts, 4 * n))) if consts else [0.0] * n
        curves = []
        for k in range(n):
            cp = struct.unpack_from("<i", self.d, self.at(setp, 4 * n) + 4 * k)[0] if setp else 0
            if not cp:
                curves.append(None)
                continue
            mask, keys, nkeys, cflags = struct.unpack_from("<IiII", self.d, self.at(cp, 16))
            kl = [struct.unpack_from("<4f", self.d, self.at(keys, 16 * nkeys) + 16 * i) for i in range(nkeys)]
            curves.append({"mask": mask, "flags": cflags, "keys": kl})
        return {"flags": flags, "constants": constants, "curves": curves}

    # The game's values.

    def value(self, node: int, k: int, frame: float) -> float:
        """NuAnimDataCalcTime then NuAnimCurveCalcVal2 (or the constant)."""
        if frame >= self.time:
            t = 1.0 if self.time == 1.0 else self.time - 0.01
        else:
            t = max(1.0, frame)
        c = min((int(t) - 1) >> 5, len(self.chunks) - 1)
        cs = self.chunks[c][node]
        if cs is None:
            return 0.0
        curve = cs["curves"][k] if k < len(cs["curves"]) else None
        if curve is None:
            return cs["constants"][k] if k < len(cs["constants"]) else 0.0
        bit = int(math.floor(t - c * CHUNK)) - 1
        nkey = bin(curve["mask"] & ((1 << (bit + 1)) - 1)).count("1")
        key, nxt = curve["keys"][nkey - 1], curve["keys"][min(nkey, len(curve["keys"]) - 1)]
        if curve["flags"] & 1:
            return key[3]
        dt = nxt[0] - key[0]
        u = (t - key[0]) * key[1]
        b, cc, a = key[2] * dt, nxt[2] * dt, key[3] - nxt[3]
        v = u * (a + a + b + cc) + a * -3.0 - (b + b) - cc
        return u * (u * v + b) + key[3]

    # As an anim dict.

    def to_anim(self, face: bool = False) -> dict:
        """The anim dict (see the module docstring): a node a joint (face: a layer), curves over the whole anim."""
        nnodes = max((len(c) for c in self.chunks), default=0)
        nodes = []
        for j in range(nnodes):
            sets = [c[j] if j < len(c) else None for c in self.chunks]
            first = next((s for s in sets if s), None)
            if first is None:
                nodes.append({"setflags": 0, "curves": []})
                continue
            ncurves = len(first["curves"])
            curves = []
            for k in range(ncurves):
                name = JOINT_CHANNELS[k] if not face and k < len(JOINT_CHANNELS) else f"shape{k}"
                curves.append(dict(self.merged(sets, k), channel=name))
            nodes.append({"setflags": first["flags"], "curves": curves})
        ncurves = max((len(n["curves"]) for n in nodes), default=0)
        return {"time": float(self.time), "nchunks": len(self.chunks), "ncurves": ncurves, "nodes": nodes}

    def merged(self, sets: list, k: int) -> dict:
        """A channel over every chunk: a constant, or keys (a chunk that holds it still gets a key at its first and
        last frames), the last chunk's key past its mask the end key."""
        curves = [s["curves"][k] if s and k < len(s["curves"]) else None for s in sets]
        consts = [s["constants"][k] if s and k < len(s["constants"]) else 0.0 for s in sets]
        if all(c is None for c in curves) and len({round(v, 7) for v in consts}) <= 1:
            return {"type": "constant", "value": float(consts[0] if consts else 0.0)}
        step = any(c and c["flags"] & 1 for c in curves)
        keys, end = [], None
        for c, (curve, const) in enumerate(zip(curves, consts)):
            if curve is None:
                for f in (c * CHUNK + 1, c * CHUNK + CHUNK):
                    if f <= max(1, int(self.time)) and not (keys and keys[-1]["frame"] >= f):
                        keys.append({"frame": f, "time": float(f), "dtime": 1.0, "value": float(const), "slope": 0.0})
                continue
            frames = [c * CHUNK + b + 1 for b in range(CHUNK) if curve["mask"] >> b & 1]
            for i, (f, key) in enumerate(zip(frames, curve["keys"])):
                # A key's frame is its mask bit's (the game's, even where the exporter put it a frame late). The
                # first is the last key before the chunk carried over: left out when it is the one already there.
                if i == 0 and keys and keys[-1]["time"] == float(key[0]) and keys[-1]["value"] == float(key[3]):
                    continue
                if keys and keys[-1]["frame"] >= f:
                    keys.pop()  # a still chunk's last key: this chunk's key wins
                keys.append({"frame": f, "time": float(key[0]), "dtime": float(key[1]), "value": float(key[3]),
                             "slope": float(key[2])})
            if c == len(curves) - 1 and len(curve["keys"]) > len(frames):
                key = curve["keys"][len(frames)]
                end = {"time": float(key[0]), "dtime": float(key[1]), "value": float(key[3]), "slope": float(key[2])}
        out = {"type": "step" if step else "hermite", "keys": keys}
        if end:
            out["end_key"] = end
        return out


class RelAni(Ani):
    """The same records inside a PS2 scene's animation library (ALIB), each pointer an offset from the field that
    holds it (0 for none). Each key keeps where it is in the data (key_offs), so a value can be changed in place."""

    def __init__(self, data: bytes, off: int):
        self.version, self.base, self.d, self.names = 1, 0, data, None
        self.time, nchunks = struct.unpack_from("<f", data, off)[0], struct.unpack_from("<i", data, off + 8)[0]
        table = self.rel(off + 12)
        self.chunks, self.valid = [], []
        for c in range(max(0, nchunks) if table is not None else 0):
            co = self.rel(table + 4 * c)
            if co is None:
                self.chunks.append([])
                self.valid.append(0)
                continue
            numnodes, valid = struct.unpack_from("<ii", data, co)
            sets = self.rel(co + 8)
            nodes = []
            for j in range(max(0, numnodes) if sets is not None else 0):
                so = self.rel(sets + 4 * j)
                nodes.append(self.rel_curveset(so) if so is not None else None)
            self.chunks.append(nodes)
            self.valid.append(valid)

    def rel(self, field: int) -> int | None:
        if field < 0 or field + 4 > len(self.d):
            raise AniError(f"field at {field:#x} outside the data")
        v = struct.unpack_from("<i", self.d, field)[0]
        if v == 0:
            return None
        if not 0 <= field + v < len(self.d):
            raise AniError(f"record at {field + v:#x} outside the data")
        return field + v

    def rel_curveset(self, o: int) -> dict:
        flags, n = struct.unpack_from("<i", self.d, o)[0], max(0, struct.unpack_from("<b", self.d, o + 12)[0])
        consts = self.rel(o + 4)
        constants = list(struct.unpack_from(f"<{n}f", self.d, consts)) if consts is not None else [0.0] * n
        setp = self.rel(o + 8)
        curves = []
        for k in range(n):
            co = self.rel(setp + 4 * k) if setp is not None else None
            if co is None:
                curves.append(None)
                continue
            mask, nkeys, cflags = struct.unpack_from("<I", self.d, co)[0], *struct.unpack_from("<II", self.d, co + 8)
            ko = self.rel(co + 4)
            offs = [ko + 16 * i for i in range(nkeys)] if ko is not None else []
            curves.append({"mask": mask, "flags": cflags, "key_offs": offs,
                           "keys": [struct.unpack_from("<4f", self.d, at) for at in offs]})
        return {"flags": flags, "constants": constants, "const_off": consts, "curves": curves}


def chunk_keys(curve: dict, c: int, last: int) -> tuple[int, list]:
    """A keyed channel's keys for chunk c as the exporter lays them out: the last key at or before the chunk's first
    frame (mask bit 0), the keys inside it (a bit each), then the next one past it (or the end key); each key's 1/dt
    to the key after it in this list."""
    lo, hi = c * CHUNK + 1, min(c * CHUNK + CHUNK, last)
    keys = sorted(curve["keys"], key=lambda k: k["frame"])
    before = [k for k in keys if k["frame"] <= lo]
    first = before[-1] if before else keys[0]
    inside = [k for k in keys if lo < k["frame"] <= hi]
    seq = [first] + inside
    mask = 1
    for k in inside:
        mask |= 1 << (k["frame"] - lo)
    later = [k for k in keys if k["frame"] > hi]
    if later:
        seq.append(later[0])
    elif curve.get("end_key"):
        seq.append(curve["end_key"])
    out = []
    for i, k in enumerate(seq):
        t = unf32(k["time"])
        t1 = unf32(seq[i + 1]["time"]) if i + 1 < len(seq) else None
        out.append((t, 1.0 / (t1 - t) if t1 is not None and t1 != t else 0.0, unf32(k.get("slope", 0.0)),
                    unf32(k["value"])))
    return mask, out


def emit(out: bytearray, anim: dict, like: Ani | None, face: bool, link) -> int:
    """An anim's records appended to out (as to_anim gives it; every channel unchanged from like written as like
    has it, chunk by chunk, since a chunk that holds a channel still between moving ones has no single curve that
    matches it). Pointers are left to link(field, target), both offsets in out. Returns the anim data's offset."""
    old = like.to_anim(face) if like else None
    time = unf32(anim["time"])
    last = max(1, int(math.ceil(time)))
    # NuAnimDataCalcTime reads at most time - 0.01: the chunk of frame time - 1 is the last one needed.
    nchunks = max(1, len(like.chunks) if like else 0, ((last - 2) >> 5) + 1)
    nodes = anim["nodes"]

    def kept(j: int, k: int, cv: dict) -> bool:
        return bool(old) and j < len(old["nodes"]) and k < len(old["nodes"][j]["curves"]) and \
            old["nodes"][j]["curves"][k] == cv and len(like.chunks) == nchunks

    def alloc(size: int, align: int = 4) -> int:
        out.extend(bytes(-len(out) % align))
        at = len(out)
        out.extend(bytes(size))
        return at

    chunk_offs = []
    for c in range(nchunks):
        set_offs = []
        for j, node in enumerate(nodes):
            curves = node["curves"]
            # A node like holds unchanged and has no set in this chunk keeps none (the game reads it so).
            if not curves or (like and c < len(like.chunks) and j < len(like.chunks[c]) and like.chunks[c][j] is None and
                              all(kept(j, k, cv) for k, cv in enumerate(curves))):
                set_offs.append(None)
                continue
            n = len(curves)
            consts = alloc(4 * n)
            same = {k for k, cv in enumerate(curves) if kept(j, k, cv)}
            orig = like.chunks[c][j] if same and c < len(like.chunks) and j < len(like.chunks[c]) else None
            for k, cv in enumerate(curves):
                if k in same and orig:
                    v = orig["constants"][k]
                else:
                    v = unf32(cv["value"]) if not keyed(cv) else FLT_MAX
                struct.pack_into("<f", out, consts + 4 * k, v)
            cptrs = alloc(4 * n)
            for k, cv in enumerate(curves):
                if k in same and orig:
                    oc = orig["curves"][k]
                    if oc is None:
                        continue
                    mask, keys, cflags = oc["mask"], oc["keys"], oc["flags"]
                elif not keyed(cv):
                    continue
                else:
                    (mask, keys), cflags = chunk_keys(cv, c, last), 1 if cv["type"] == "step" else 0
                ko = alloc(16 * len(keys), 16)
                for i, key in enumerate(keys):
                    struct.pack_into("<4f", out, ko + 16 * i, *key)
                co = alloc(16)
                struct.pack_into("<IiII", out, co, mask, 0, len(keys), cflags)
                link(co + 4, ko)
                link(cptrs + 4 * k, co)
            so = alloc(16)
            setflags = node["setflags"] or 0
            # Flags like changes chunk by chunk (a part that rests in some): its own in each chunk, where the node
            # has the flags like has in its first chunk or in all of them.
            if like and c < len(like.chunks) and j < len(like.chunks[c]) and like.chunks[c][j] is not None:
                theirs = [ch[j]["flags"] for ch in like.chunks if j < len(ch) and ch[j] is not None]
                every = 0
                for f in theirs:
                    every |= f
                if setflags in (theirs[0], every & 0xFF, every):
                    setflags = like.chunks[c][j]["flags"]
            struct.pack_into("<iiib", out, so, setflags, 0, 0, n)
            link(so + 4, consts)
            link(so + 8, cptrs)
            set_offs.append(so)
        sets = alloc(4 * len(nodes))
        for j, so in enumerate(set_offs):
            if so is not None:
                link(sets + 4 * j, so)
        co = alloc(20)
        # A .ani counts its sets; a .bsa of the disc has 0 there (674 chunks of 709).
        valid = like.valid[c] if like and c < len(like.valid) else \
            0 if face else sum(1 for so in set_offs if so is not None)
        struct.pack_into("<iiiii", out, co, len(nodes), valid, 0, 0, 0)
        link(co + 8, sets)
        chunk_offs.append(co)
    chunks = alloc(4 * nchunks)
    for c, co in enumerate(chunk_offs):
        link(chunks + 4 * c, co)
    names = None
    if like and like.names:
        names = alloc(len(like.names) + 1)
        out[names:names + len(like.names)] = like.names
    data = alloc(16)
    struct.pack_into("<fiii", out, data, time, 0, nchunks, 0)
    if names is not None:
        link(data + 4, names)
    link(data + 12, chunks)
    return data


def write(anim: dict, like: Ani | None = None, face: bool = False) -> bytes:
    """An anim dict as a version 1 .ani/.bsa file: the same address and node names as like (pointers are the
    address plus the offset)."""
    base = like.base if like else 0x10000000
    out = bytearray(12)
    links = []
    data = emit(out, anim, like, face, lambda field, target: links.append((field, target)))
    for field, target in links:
        struct.pack_into("<I", out, field, (base + target) & 0xFFFFFFFF)
    struct.pack_into("<iII", out, 0, 1, base, (base + data) & 0xFFFFFFFF)
    out.extend(bytes(-len(out) % 16))
    return bytes(out)


def unchanged(anim: dict, like: Ani, face: bool = False) -> bool:
    """Whether an anim dict is still the file's own (to_anim of it, NaN keys counted as the same)."""
    return repr(anim) == repr(like.to_anim(face=face))


def write_like(anim: dict, like: Ani | None = None, face: bool = False) -> bytes:
    """write(), except that an anim dict nobody changed gives the file's own bytes."""
    if like is not None and unchanged(anim, like, face):
        return like.d
    return write(anim, like, face)


def write_library(anims: list, second: int = 0) -> bytes:
    """A PS2 scene's animation library (ALIB's data): the count, a word, a pointer each (None for none), then each
    anim (anim, like, face) as emit lays it out; every pointer an offset from the field that holds it."""
    out = bytearray(8 + 4 * len(anims))
    struct.pack_into("<II", out, 0, len(anims), second)
    links = []
    for i, entry in enumerate(anims):
        if entry is not None:
            data = emit(out, *entry, lambda field, target: links.append((field, target)))
            links.append((8 + 4 * i, data))
    for field, target in links:
        struct.pack_into("<i", out, field, target - field)
    return bytes(out)


def same_values(a: Ani, b: Ani) -> bool:
    """Whether two files give every channel of every node the same value at every frame and half frame."""
    if a.time != b.time:
        return False
    nn = max((len(c) for c in a.chunks), default=0)
    for j in range(nn):
        nk = max((len(c[j]["curves"]) for c in a.chunks if j < len(c) and c[j]), default=0)
        for k in range(nk):
            for f in range(1, int(a.time) + 2):
                for fr in (float(f), f + 0.5):
                    x, y = a.value(j, k, fr), b.value(j, k, fr)
                    if x != y and not (x != x and y != y):   # NaN (garbage keys) on both sides counts as the same
                        return False
    return True


# ---------------------------------------------------------------- matrices (16 floats, rows, row vectors)

def mul(a: list, b: list) -> list:
    """a * b: first a, then b (row vectors)."""
    return [a[r * 4] * b[c] + a[r * 4 + 1] * b[4 + c] + a[r * 4 + 2] * b[8 + c] + a[r * 4 + 3] * b[12 + c]
            for r in range(4) for c in range(4)]


def mul3(a: list, b: list) -> list:
    """The 3x3s of two matrices multiplied (row-major 9 floats)."""
    return [sum(a[r * 3 + k] * b[k * 3 + c] for k in range(3)) for r in range(3) for c in range(3)]


def inverse3(m: list) -> list:
    """The inverse of a row-major 3x3."""
    a, b, c, d, e, f, g, h, i = m
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    if abs(det) < 1e-20:
        raise AniError("a joint matrix without an inverse (a zero scale)")
    return [(e * i - f * h) / det, (c * h - b * i) / det, (b * f - c * e) / det,
            (f * g - d * i) / det, (a * i - c * g) / det, (c * d - a * f) / det,
            (d * h - e * g) / det, (b * g - a * h) / det, (a * e - b * d) / det]


def part3(m: list) -> list:
    """The 3x3 of a 4x4 (row-major 9 floats)."""
    return [m[0], m[1], m[2], m[4], m[5], m[6], m[8], m[9], m[10]]


def full(r: list, t: list) -> list:
    """A 4x4 of a 3x3 and a translation."""
    return [r[0], r[1], r[2], 0.0, r[3], r[4], r[5], 0.0, r[6], r[7], r[8], 0.0, t[0], t[1], t[2], 1.0]


def inverse(m: list) -> list:
    """The inverse of an affine 4x4."""
    r = inverse3(part3(m))
    t = m[12:15]
    return full(r, [-(t[0] * r[k] + t[1] * r[3 + k] + t[2] * r[6 + k]) for k in range(3)])


def mirror(m: list) -> list:
    """A matrix moved between the game's Z-mirrored space and the exporter's (S * m * S, S = diag(1, 1, -1, 1));
    its own inverse."""
    out = list(m)
    for i in MIRROR:
        out[i] = -out[i]
    return out


def rotate_xyz(rx: float, ry: float, rz: float) -> list[list[float]]:
    """NuMtxSetRotateXYZ's 3x3 (rows) for angles in radians: X first, then Y, then Z."""
    sx, cx, sy, cy, sz, cz = math.sin(rx), math.cos(rx), math.sin(ry), math.cos(ry), math.sin(rz), math.cos(rz)
    return [[cy * cz, cy * sz, -sy],
            [sx * sy * cz - cx * sz, sx * sy * sz + cx * cz, sx * cy],
            [cx * sy * cz + sx * sz, cx * sy * sz - sx * cz, cx * cy]]


def euler_xyz(r: list[list[float]]) -> tuple[float, float, float]:
    """The angles (radians) rotate_xyz builds r (3 rows) from."""
    ry = math.asin(max(-1.0, min(1.0, -r[0][2])))
    if abs(math.cos(ry)) > 1e-6:
        return math.atan2(r[1][2], r[2][2]), ry, math.atan2(r[0][1], r[0][0])
    return math.atan2(r[1][0] * -r[0][2], r[1][1]), ry, 0.0


# ---------------------------------------------------------------- posing a skeleton

def bones_from_ghg(g) -> list[dict]:
    """The skeleton of a model (formats.ghg.read) as Pose takes it: per joint name, parent (-1 for a root), flags,
    orient and locator (the exporter's space), bind (the joint's T: its bind pose relative to its parent, in the
    game's mirrored space). The inverse bind matrices are inverse_binds(g)."""
    from . import ghg
    return [{"name": j.name, "parent": j.parent, "flags": j.flags, "orient": list(j.orient), "locator": list(j.pivot),
             "bind": list(j.bind)} for j in ghg.joints(g)]


def inverse_binds(g) -> list[list]:
    """Each joint's inverse bind matrix (game space), the model's INV_WT."""
    from . import ghg
    return [list(j.inverse_bind) for j in ghg.joints(g)]


def unique_names(bones: list[dict]) -> list[str]:
    """The bones' names, a repeated one numbered (name.1, name.2, ...)."""
    seen, out = {}, []
    for b in bones:
        n = b["name"]
        seen[n] = seen.get(n, 0) + 1
        out.append(n if seen[n] == 1 else f"{n}.{seen[n] - 1}")
    return out


class Curve:
    """A curve of the anim dict evaluated fast (keys sorted once, a bisect per value); the same values as
    curve_value."""

    def __init__(self, curve: dict):
        self.const = None
        if not keyed(curve):
            self.const = unf32(curve["value"])
            return
        keys = sorted(curve["keys"], key=lambda k: k["frame"])
        self.step = curve["type"] == "step"
        self.frames = [k["frame"] for k in keys]
        u = unf32
        self.keys = [(u(k["time"]) if "time" in k else float(k["frame"]), u(k.get("dtime", 1.0)), u(k["value"]),
                      u(k.get("slope", 0.0))) for k in keys]
        end = curve.get("end_key")
        self.end = (u(end["time"]), u(end["dtime"]), u(end["value"]), u(end["slope"])) if end else None

    def __call__(self, frame: float) -> float:
        if self.const is not None:
            return self.const
        if not self.keys:
            return 0.0
        i = max(0, bisect.bisect_right(self.frames, frame) - 1)
        t0, dtime, v0, s0 = self.keys[i]
        if self.step:
            return v0
        if i + 1 >= len(self.keys) and not self.end:
            return v0  # the last key, nothing after it to go to
        t1, _, v1, s1 = self.keys[i + 1] if i + 1 < len(self.keys) else self.end
        dt = t1 - t0
        u = (frame - t0) * dtime if frame != t0 else 0.0  # a last key's dtime can be 1/0
        a, b, c = v0 - v1, s0 * dt, s1 * dt
        return ((u * (2 * a + b + c) - 3 * a - 2 * b - c) * u + b) * u + v0


def _steps(angle: float) -> int:
    """An angle in the game's 65536 steps per turn, truncated as the game's float-to-int does. A NaN or infinite
    angle (garbage keys in a few retail files) becomes 0x80000000 there: a whole number of turns, so 0."""
    if angle != angle or angle in (math.inf, -math.inf):
        return 0
    return int(angle * 10430.378)


class Pose:
    """A joint anim (anim dict, or None) against a skeleton (bones_from_ghg): each joint's matrix at a frame, in the
    exporter's space (before the game's Z mirror)."""

    Q = 2 * math.pi / 65536  # the angles go through the game's trig table of 65536 steps

    def __init__(self, anim: dict | None, bones: list[dict]):
        self.bones = bones
        self.end = unf32(anim["time"]) if anim else None
        self.nodes = []
        for i, b in enumerate(bones):
            node = anim["nodes"][i] if anim and i < len(anim["nodes"]) else None
            if node:
                curves = [Curve(c) for c in node["curves"][:9]]
                self.nodes.append((node["setflags"] or 0, curves))
            else:
                self.nodes.append(None)

    def clamp(self, frame: float) -> float:
        """NuAnimDataCalcTime: the frame kept within the anim, held just before its end past it (the last keys'
        curves are not to be read beyond)."""
        if self.end is None:
            return frame
        if frame >= self.end:
            return 1.0 if self.end == 1.0 else self.end - 0.01
        return max(1.0, frame)

    def local(self, i: int, frame: float, parent_scale: list) -> tuple[list, list]:
        """NuAnimCurve2SetApplyToJoint (or ...Basic) without the mirror: the joint to its parent, and its scale for
        its children (setflags 8 scale, 0x10 the parent's scale undone, 0x20 the joint's orient)."""
        frame = self.clamp(frame)
        b = self.bones[i]
        if self.nodes[i] is None:
            return mirror(b["bind"]), list(parent_scale)
        sf, curves = self.nodes[i]
        v = [c(frame) for c in curves] + [1.0] * (9 - len(curves))
        whole = sf & 0x1A or b["flags"] & 8
        if sf & 1 or not whole:
            r = rotate_xyz(*(_steps(a) * self.Q for a in v[3:6]))
            r = [x for row in r for x in row]
        else:
            r = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
        if sf & 0x20:
            r = mul3(r, part3(b["orient"]))
        scale = list(parent_scale)
        if whole and sf & 8:
            s = v[6:9]
            r = [r[k] * s[k // 3] for k in range(9)]
            scale = [s[k] * parent_scale[k] for k in range(3)]
        if whole and sf & 0x10:
            inv = [1.0 / v if v else 1.0 for v in parent_scale]
            r = [r[k] * inv[k % 3] for k in range(9)]
            scale = [scale[k] * inv[k] for k in range(3)]
        t = v[0:3]
        if whole and b["flags"] & 8:
            lo = b["locator"]
            t = [lo[0] * r[k] + lo[1] * r[3 + k] + lo[2] * r[6 + k] + t[k] - lo[k] for k in range(3)]
        return full(r, t), scale

    def locals(self, frame: float) -> list[list]:
        """Every joint's local matrix at a frame (exporter's space), the parents' scales carried down."""
        out, scales = [], []
        for i, b in enumerate(self.bones):
            p = b["parent"]
            m, s = self.local(i, frame, scales[p] if p >= 0 else [1.0, 1.0, 1.0])
            if p < 0:
                node = self.nodes[i]
                if node and node[0] & 0x40:
                    s = [1.0, 1.0, 1.0]
            out.append(m)
            scales.append(s)
        return out

    def world(self, frame: float) -> list[list]:
        """Every joint's matrix in the character's space (NuHGobjEvalAnim2: the local times the parent's)."""
        out = []
        for i, m in enumerate(self.locals(frame)):
            p = self.bones[i]["parent"]
            out.append(m if p < 0 else mul(m, out[p]))
        return out


def rest_world(bones: list[dict]) -> list[list]:
    """The bind pose's world matrices (exporter's space)."""
    out = []
    for b in bones:
        m = mirror(b["bind"])
        out.append(m if b["parent"] < 0 else mul(m, out[b["parent"]]))
    return out


def still_world(bones: list[dict]) -> list[list]:
    """The joints as the game shows a model its anims leave still (exporter's space): rest_world with each joint's
    scale taken out of its bind matrix. An anim's joint has no scale unless its channels give one, so the scale some
    models keep in the bind matrix is never seen; for most models the same as rest_world."""
    out = []
    for b in bones:
        m = mirror(b["bind"])
        for r in range(3):
            n = math.sqrt(sum(m[r * 4 + k] ** 2 for k in range(3)))
            if n > 1e-12:
                for k in range(3):
                    m[r * 4 + k] /= n
        out.append(m if b["parent"] < 0 else mul(m, out[b["parent"]]))
    return out


def pose_world(anim: dict | None, bones: list[dict], frame: float) -> list[list]:
    """Every joint's world matrix at a frame in the game's (mirrored) space, as a viewer draws the model: without an
    anim the still pose (still_world), else Pose.world, mirrored. With inverse_binds these skin the .ghg's vertices
    (skin_matrices)."""
    world = still_world(bones) if anim is None else Pose(anim, bones).world(frame)
    return [mirror(m) for m in world]


def pose_locals(anim: dict | None, bones: list[dict], frame: float) -> list[list]:
    """Every joint's local matrix (relative to its parent) at a frame in the game's space; world[j] =
    local[j] * world[parent] gives pose_world (with an anim)."""
    return [mirror(m) for m in Pose(anim, bones).locals(frame)]


def skin_matrices(world: list[list], inv_binds: list[list]) -> list[list]:
    """Per joint inverse_bind * world: a bind-pose vertex (row vector, game space) times it is the posed vertex."""
    return [mul(inv, w) for inv, w in zip(inv_binds, world)]


def face_weights(face: dict | None, frame: float) -> list[tuple]:
    """A face anim's (a .bsa's to_anim(face=True)) weights at a frame: per node (a layer of the model) a weight per
    blend shape slot (NuHGobjEvalDwa2: curve k is the shape whose id is k)."""
    return [tuple(Curve(c)(frame) for c in nd["curves"]) for nd in (face or {}).get("nodes", [])]


# ---------------------------------------------------------------- from poses back to curves

def cross(a: list, b: list) -> list:
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def scale_rotation(m3: list, fallback: list | None = None) -> tuple[list, list]:
    """A 3x3 as its row scales and rotation; a row scaled to nothing (a joint shrunk away) takes its direction from
    the other rows, or from fallback's rotation when there are none."""
    rows = [m3[0:3], m3[3:6], m3[6:9]]
    s = [math.sqrt(sum(v * v for v in row)) for row in rows]
    eps = 1e-8
    unit = [[v / s[k] for v in row] if s[k] > eps else None for k, row in enumerate(rows)]
    ok = [u is not None for u in unit]
    if sum(ok) == 0:
        r = list(fallback or [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0])
        return [0.0, 0.0, 0.0], r
    if sum(ok) == 1:
        k = ok.index(True)
        a = unit[k]
        helper = [0.0, 1.0, 0.0] if abs(a[1]) < 0.9 else [1.0, 0.0, 0.0]
        b = cross(helper, a) if k != 1 else cross(a, helper)
        n = math.sqrt(sum(v * v for v in b))
        unit[(k + 1) % 3] = [v / n for v in b]
        ok[(k + 1) % 3] = True
    if sum(ok) == 2:
        k = ok.index(False)
        unit[k] = cross(unit[(k + 1) % 3], unit[(k + 2) % 3])
    r = [v for u in unit for v in u]
    if r[0] * (r[4] * r[8] - r[5] * r[7]) - r[1] * (r[3] * r[8] - r[5] * r[6]) + r[2] * (r[3] * r[7] - r[4] * r[6]) < 0:
        k = s.index(max(s)) if any(x <= eps for x in s) else 0
        s[k] = -s[k]
        r[k * 3:k * 3 + 3] = [-v for v in r[k * 3:k * 3 + 3]]
    return [x if abs(x) > eps else 0.0 for x in s], r


def euler_near(r: list, prev: list | None) -> list:
    """rotate_xyz's angles of a rotation (row-major 9 floats), of its two solutions and their turns the one nearest
    prev."""
    rows = [r[0:3], r[3:6], r[6:9]]
    a = list(euler_xyz(rows))
    if prev is None:
        return a
    b = [a[0] + math.pi, math.pi - a[1], a[2] + math.pi]

    def near(x: float, p: float) -> float:
        return x + 2 * math.pi * round((p - x) / (2 * math.pi))

    a = [near(x, p) for x, p in zip(a, prev)]
    b = [near(x, p) for x, p in zip(b, prev)]
    return a if sum((x - p) ** 2 for x, p in zip(a, prev)) <= sum((x - p) ** 2 for x, p in zip(b, prev)) else b


def joint_values(local: list, b: dict, sf: int, ps: list, prev: list | None) -> tuple[list, list]:
    """Pose.local backwards: the tx..sz that give a joint's local matrix (exporter's space) under setflags sf (its
    parent's scale ps), the angles nearest prev; and the joint's scale for its children."""
    r = part3(local)
    if sf & 0x10:
        r = [r[k] * ps[k % 3] for k in range(9)]
    orient = part3(b["orient"])
    prev_r = None
    if prev is not None:  # a joint shrunk to nothing keeps the last angles it had
        prev_r = [x for row in rotate_xyz(*prev) for x in row]
        if sf & 0x20:
            prev_r = mul3(prev_r, orient)
    s, r = scale_rotation(r, prev_r)
    if sf & 0x20:
        r = mul3(r, inverse3(orient))
    pos = local[12:15]
    if b["flags"] & 8:
        lo, a3 = b["locator"], part3(local)
        pos = [pos[k] - (lo[0] * a3[k] + lo[1] * a3[3 + k] + lo[2] * a3[6 + k]) + lo[k] for k in range(3)]
    own = [s[k] * ps[k] for k in range(3)]
    if sf & 0x10:
        own = [own[k] / ps[k] if ps[k] else own[k] for k in range(3)]
    return pos + euler_near(r, prev) + s, own


def fit(samples: list[float], tol: float) -> dict:
    """A channel sampled on frames 1..n as a constant, or the fewest Hermite keys (slopes from the samples) that
    pass within tol of every sample, plus the end key the game reads past the last."""
    lo, hi = min(samples), max(samples)
    if hi - lo <= tol:
        return {"type": "constant", "value": (lo + hi) / 2}
    n = len(samples)

    def slope(i: int) -> float:
        if n == 1:
            return 0.0
        if i == 0:
            return samples[1] - samples[0]
        if i == n - 1:
            return samples[-1] - samples[-2]
        return (samples[i + 1] - samples[i - 1]) / 2

    def fits(a: int, b: int) -> bool:
        v0, v1, s0, s1 = samples[a], samples[b], slope(a), slope(b)
        dt = b - a
        x, y, z = v0 - v1, s0 * dt, s1 * dt
        for k in range(a + 1, b):
            u = (k - a) / dt
            if abs(((u * (2 * x + y + z) - 3 * x - 2 * y - z) * u + y) * u + v0 - samples[k]) > tol:
                return False
        return True

    keys, a = [0], 0
    while a < n - 1:
        step, good = 1, a + 1
        while good + step < n and fits(a, good + step):
            good += step
            step *= 2
        while step > 1:  # back down: the largest end that fits, about
            step //= 2
            if good + step < n and fits(a, good + step):
                good += step
        keys.append(good)
        a = good
    out = []
    for j, k in enumerate(keys):
        nxt = keys[j + 1] if j + 1 < len(keys) else k + 1
        out.append({"frame": k + 1, "time": float(k + 1), "dtime": 1.0 / (nxt - k), "value": samples[k],
                    "slope": slope(k)})
    last = keys[-1]
    return {"type": "hermite", "keys": out,
            "end_key": {"time": float(last + 2), "dtime": 1.0, "value": samples[last], "slope": 0.0}}


def new_setflags(node: dict | None) -> int:
    """A new joint node's setflags: rotation (1), and the old node's orient (0x20) and scale undoing (0x10), which
    belong to the model; 2 (translation) and 8 (scale) are added when the curves need them."""
    return 1 | ((node["setflags"] or 0) & 0x30 if node else 0)


def model_setflags(anim: dict | None) -> list[int]:
    """The setflags bits of an anim's nodes that belong to the model rather than to the motion (0x10 undo the
    parent's scale, 0x20 apply the orient), per node; any retail .ani of a model gives them."""
    return [(nd["setflags"] or 0) & 0x30 for nd in (anim or {}).get("nodes", [])]


def anim_from_locals(frames: list, bones: list[dict], old: dict | None = None, game_space: bool = True,
                     setflags: list | None = None) -> dict:
    """An anim dict (for write()) from each joint's local matrix (relative to its parent) on frames 1..n:
    frames[f][j] is joint j's local matrix at frame f + 1, or None for a joint to leave as `old` (the anim dict
    being replaced, if any) has it, or still in its bind pose. game_space: the matrices are in the game's mirrored
    space (as pose_locals gives them), else in the exporter's (as Pose.local). Each channel is fitted with the
    fewest Hermite keys within TOLERANCE; setflags as new_setflags, plus 2 and 8 when the translation or scale move.
    The 0x10 / 0x20 bits come from old's nodes, or from `setflags` (per joint, e.g. model_setflags of any retail
    .ani of the model) when given: a joint that undoes its parent's scale cannot be matched without its 0x10."""
    n = len(frames)
    if n < 1:
        raise AniError("no frames")
    old_nodes = old["nodes"] if old else []
    model_nodes = [{"setflags": f} for f in setflags] if setflags is not None else old_nodes
    pose = Pose(old, bones)
    driven = [any(fr[i] is not None for fr in frames) for i in range(len(bones))]
    values = [[[] for _ in range(9)] for _ in bones]
    prev_euler: list = [None] * len(bones)
    for f, mats in enumerate(frames, 1):
        scales = []
        for i, b in enumerate(bones):
            p = b["parent"]
            ps = scales[p] if p >= 0 else [1.0, 1.0, 1.0]
            m = mats[i] if driven[i] else None
            if m is None:
                if driven[i]:  # a gap: as the frame before
                    for k in range(9):
                        values[i][k].append(values[i][k][-1] if values[i][k] else 0.0)
                    scales.append(list(ps))
                    continue
                _, s_old = pose.local(i, float(f), ps)
                scales.append(s_old)
                continue
            local = mirror(m) if game_space else list(m)
            sf = new_setflags(model_nodes[i] if i < len(model_nodes) else None)
            v, own = joint_values(local, b, sf, ps, prev_euler[i])
            prev_euler[i] = v[3:6]
            for k in range(9):
                values[i][k].append(v[k])
            scales.append(own)
    nodes = []
    for i, b in enumerate(bones):
        if not driven[i]:
            if i < len(old_nodes):
                node = json.loads(json.dumps(old_nodes[i]))
                for c in node["curves"]:
                    c.pop("key_ixs", None)
                nodes.append(node)
            else:  # a joint past the old anim's nodes: still, in its bind pose
                consts, _ = joint_values(mirror(b["bind"]), b, 1, [1.0, 1.0, 1.0], None)
                sf = 1 | (8 if any(abs(s - 1.0) > TOLERANCE["s"] for s in consts[6:9]) else 0)
                nodes.append({"setflags": sf, "curves": [{"channel": JOINT_CHANNELS[k], "type": "constant",
                                                          "value": v} for k, v in enumerate(consts)]})
            continue
        curves = [{"channel": JOINT_CHANNELS[k], **fit(values[i][k], TOLERANCE["trs"[k // 3]])} for k in range(9)]
        sf = new_setflags(model_nodes[i] if i < len(model_nodes) else None)
        if any(keyed(c) for c in curves[0:3]):
            sf |= 2
        if any(keyed(c) or abs(c["value"] - 1.0) > TOLERANCE["s"] for c in curves[6:9]):
            sf |= 8
        nodes.append({"setflags": sf, "curves": curves})
    kept = old is not None and not all(driven)
    time = max(n, unf32(old["time"])) if kept else n
    nchunks = max(-(-n // CHUNK), old["nchunks"] if kept else 1)
    return {"time": float(time), "nchunks": nchunks, "ncurves": 9, "nodes": nodes}


def anim_from_worlds(frames: list, bones: list[dict], old: dict | None = None, game_space: bool = True,
                     setflags: list | None = None) -> dict:
    """anim_from_locals from each joint's world matrix (the skeleton's space) instead: frames[f][j] is joint j's
    world matrix at frame f + 1 (None: left as old has it, its world then taken from old)."""
    locals_ = []
    for f, worlds in enumerate(frames, 1):
        fallback = Pose(old, bones).world(float(f))
        if game_space:
            fallback = [mirror(m) for m in fallback]
        full_world = [w if w is not None else fallback[i] for i, w in enumerate(worlds)]
        row = []
        for i, b in enumerate(bones):
            w, p = worlds[i], b["parent"]
            if w is None:
                row.append(None)
                continue
            try:
                row.append(list(w) if p < 0 else mul(w, inverse(full_world[p])))
            except AniError:  # under a joint shrunk to nothing
                row.append(None)
        locals_.append(row)
    return anim_from_locals(locals_, bones, old, game_space, setflags)


def face_anim_from_weights(samples: list, old: dict | None = None, tol: float = FACE_TOLERANCE) -> dict:
    """A face anim dict (for write(..., face=True)) from blend shape weights on frames 1..n: samples[layer] is None
    (left as old has it, or all zero) or a list per shape slot of its weights per frame. Each node gets as many
    curves as the largest one (the file's layout)."""
    old_nodes = (old or {}).get("nodes", [])
    nodes, length = [], 0
    for li, layer in enumerate(samples):
        prev = old_nodes[li] if li < len(old_nodes) else None
        if layer is None:
            nodes.append(prev if prev else {"setflags": 0, "curves": [{"type": "constant", "value": 0.0}]})
            continue
        length = max([length] + [len(s) for s in layer])
        curves = [fit(list(s), tol) if s else {"type": "constant", "value": 0.0} for s in layer]
        nodes.append({"setflags": prev["setflags"] if prev else 0, "curves": curves or
                      [{"type": "constant", "value": 0.0}]})
    ncurves = max((len(nd["curves"]) for nd in nodes), default=0)
    for nd in nodes:
        nd["curves"] = list(nd["curves"]) + [{"type": "constant", "value": 0.0}] * (ncurves - len(nd["curves"]))
    old_time = unf32(old["time"]) if old else 0.0
    time = max(length, old_time, 1)
    return {"time": float(time), "nchunks": max(-(-int(time) // CHUNK), old["nchunks"] if old else 1),
            "ncurves": ncurves, "nodes": nodes}


# ---------------------------------------------------------------- command line

def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or len(argv) > 2:
        print("usage: python -m crashwoc_ps2.formats.anim FILE.ani|FILE.bsa [FRAME]")
        return 2
    data = Path(argv[0]).read_bytes()
    try:
        ani = Ani(data)
    except (AniError, struct.error) as e:
        print(f"error: {e}")
        return 1
    frame = float(argv[1]) if len(argv) > 1 else 1.0
    face = argv[0].lower().endswith(".bsa")
    anim = ani.to_anim(face=face)
    print(f"{ani.time:g} frames, {len(ani.chunks)} chunks, {len(anim['nodes'])} nodes")
    for j, node in enumerate(anim["nodes"]):
        moving = [c["channel"] for c in node["curves"] if keyed(c)]
        print(f"node {j}: flags {node['setflags']:#x}, moving {moving}, at frame {frame:g}: "
              f"{[round(ani.value(j, k, frame), 4) for k in range(len(node['curves']))]}")
    again = write(anim, ani, face)
    print("rewrite identical:", "yes" if same_values(ani, Ani(again)) else "NO",
          "(every channel at every frame; the bytes are " + ("the same)" if again == data else "laid out anew)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
