"""Joint animations (.ani) and face animations (.bsa) on an imported model, and back.

Import (onto a model imported with this add-on, which must still find its .hgo):
- a .ani becomes an action on the armature: per bone, its location, rotation (quaternion) and scale keyed on
  every frame 1..n, as the game poses the skeleton;
- a .bsa becomes, per layer, an action on the layer's shape keys: each `shape_<slot>` value keyed on every frame.

Export writes the original animation file again and replaces only what changed:
- a joint (or a layer of a face animation) whose keys are still the ones the import made keeps its curves from
  the original file as they are;
- the others are sampled on every frame (constraints and drivers included, for joints) and fitted with as few
  Hermite keys as the game's tolerances allow;
- with nothing changed, the original bytes are written back.
Before saving, every kept joint or layer is checked to give the original values at every frame.
A new action (not imported) needs an existing animation of the same model as "Original file": the model's
per-joint flags are taken from it.
"""
from __future__ import annotations

import hashlib
import math
import struct
from array import array
from pathlib import Path

import bpy
from mathutils import Matrix

from ..formats import anim as fanim
from ..formats import hgo as fhgo
from . import common as C
from .model_io import JOINT, PART

CHANNELS = "crashwoc_channels"   # action: per joint (or layer), a hash of its keys right after the import
FRAMES = "crashwoc_frames"       # action: the frame count at import
LAYER = "crashwoc_layer"         # shape-key action: the layer it animates
ERRORS = (fanim.AniError, struct.error, IndexError, KeyError)


class AnimError(ValueError):
    pass


# ------------------------------------------------------------------ helpers

def model_collection(context) -> bpy.types.Collection | None:
    """The imported model the active object (or active collection) belongs to."""
    coll = context.view_layer.active_layer_collection.collection
    if coll is not None and coll.get(C.KIND) == "model":
        return coll
    ob = context.active_object
    for c in (ob.users_collection if ob else ()):
        if c.get(C.KIND) == "model":
            return c
    found = [c for c in bpy.data.collections if c.get(C.KIND) == "model"]
    return found[0] if len(found) == 1 else None


def _model(coll) -> dict:
    src = coll.get(C.SOURCE)
    if not src or not Path(src).is_file():
        raise AnimError(f"the model's file {src or '?'} is not there any more: animations need it for the skeleton")
    return fhgo.read(Path(src).read_bytes())


def _armature(coll) -> bpy.types.Object:
    for ob in coll.objects:
        if ob.type == "ARMATURE":
            return ob
    raise AnimError(f"no armature in {coll.name}")


def _bones_by_joint(arm) -> dict:
    return {int(b[JOINT]): b for b in arm.data.bones if JOINT in b}


def _frame_count(time: float) -> int:
    return max(1, int(math.ceil(float(time) - 1e-6)))


def _hash(fcurves) -> str:
    h = hashlib.sha1()
    for fc in sorted(fcurves, key=lambda c: (c.data_path, c.array_index)):
        co = array("f", [0.0]) * (len(fc.keyframe_points) * 2)
        fc.keyframe_points.foreach_get("co", co)
        h.update(f"{fc.data_path}[{fc.array_index}]{fc.mute}".encode())
        h.update(co.tobytes())
    return h.hexdigest()


def _key(fc, values: list) -> None:
    """Key an f-curve on frames 1..n, linear in between."""
    n = len(values)
    fc.keyframe_points.add(n)
    fc.keyframe_points.foreach_set("co", [x for f, v in enumerate(values, 1) for x in (float(f), v)])
    fc.keyframe_points.foreach_set("interpolation", [bpy.types.Keyframe.bl_rna.properties["interpolation"]
                                                     .enum_items["LINEAR"].value] * n)
    fc.update()


def _stamp(act, path: Path, data: bytes, kind: str, n: int) -> None:
    act[C.SOURCE] = str(path.resolve())
    act[C.SOURCE_HASH] = C.sha1(data)
    act[C.KIND] = kind
    act[FRAMES] = n
    act.use_fake_user = True


def _read(path: Path, face: bool):
    data = path.read_bytes()
    try:
        ani = fanim.Ani(data)
        return data, ani, ani.to_anim(face)
    except ERRORS as e:
        raise AnimError(f"{path.name}: {e}") from e


# ------------------------------------------------------------------ import

def import_anim(context, path: str, coll=None) -> dict:
    path = Path(path)
    coll = coll or model_collection(context)
    if coll is None:
        raise AnimError("Select an object of an imported Xbox model first")
    face = path.suffix.lower() == ".bsa"
    data, _, anim = _read(path, face)
    doc = _model(coll)
    n = _frame_count(anim["time"])
    info = (_import_face if face else _import_joints)(coll, doc, anim, n, path, data)
    sc = context.scene
    sc.frame_start, sc.frame_end = 1, n
    sc.frame_set(1)
    info["frames"] = n
    return info


def _import_joints(coll, doc, anim, n, path, data) -> dict:
    bones = fanim.bones_from_hgo(doc)
    inv = fanim.inverse_binds(doc)
    arm = _armature(coll)
    by_joint = _bones_by_joint(arm)
    rest = {j: b.matrix_local.copy() for j, b in by_joint.items()}
    rest_inv = {j: m.inverted_safe() for j, m in rest.items()}
    pose = fanim.Pose(anim, bones)
    vals = {j: [[] for _ in range(10)] for j in by_joint}
    prevq = {}
    for f in range(1, n + 1):
        world = [fanim.mirror(m) for m in pose.world(float(f))]
        d = [C.matrix_to_blender(fanim.mul(inv[j], world[j])) for j in range(len(bones))]
        for j in by_joint:
            p = bones[j]["parent"]
            dp = d[p].inverted_safe() if 0 <= p < len(d) else Matrix.Identity(4)
            basis = rest_inv[j] @ dp @ d[j] @ rest[j]
            loc, q, s = basis.decompose()
            if j in prevq and prevq[j].dot(q) < 0:
                q.negate()
            prevq[j] = q
            for k, v in enumerate((*loc, *q, *s)):
                vals[j][k].append(v)
    act = bpy.data.actions.new(path.name)
    hashes = {}
    for j, b in by_joint.items():
        pb = arm.pose.bones[b.name]
        pb.rotation_mode = "QUATERNION"
        base = f'pose.bones["{bpy.utils.escape_identifier(b.name)}"]'
        fcs = []
        for k, (prop, idx) in enumerate([("location", i) for i in range(3)] +
                                        [("rotation_quaternion", i) for i in range(4)] +
                                        [("scale", i) for i in range(3)]):
            fc = act.fcurves.new(f"{base}.{prop}", index=idx, action_group=b.name)
            _key(fc, vals[j][k])
            fcs.append(fc)
        hashes[str(j)] = _hash(fcs)
    _stamp(act, path, data, "ani", n)
    act[CHANNELS] = hashes
    arm.animation_data_create()
    arm.animation_data.action = act
    return {"joints": len(by_joint), "kind": "ani"}


def _layer_objects(coll, layer: int) -> list:
    out = []
    for ob in coll.objects:
        part = str(ob.get(PART, ""))
        bits = part.split(":")
        if ob.type == "MESH" and len(bits) >= 2 and bits[1] == str(layer) and ob.data.shape_keys:
            out.append(ob)
    return sorted(out, key=lambda o: (not str(o.get(PART, "")).startswith("skin:"), o.name))


def _import_face(coll, doc, anim, n, path, data) -> dict:
    layers = 0
    for li, node in enumerate(anim["nodes"]):
        obs = _layer_objects(coll, li)
        if not obs:
            continue
        curves = [fanim.Curve(c) for c in node["curves"]]
        samples = [[cv(float(f)) for f in range(1, n + 1)] for cv in curves]
        for ob in obs:
            key = ob.data.shape_keys
            act = bpy.data.actions.new(f"{path.name} {ob.name}")
            fcs = []
            for s, vals in enumerate(samples):
                kb = key.key_blocks.get(f"shape_{s}")
                if kb is None:
                    continue
                kb.slider_min = max(-10.0, min(0.0, math.floor(min(vals))))
                kb.slider_max = min(10.0, max(1.0, math.ceil(max(vals))))
                fc = act.fcurves.new(f'key_blocks["shape_{s}"].value')
                _key(fc, vals)
                fcs.append(fc)
            _stamp(act, path, data, "bsa", n)
            act[LAYER] = li
            act[CHANNELS] = {str(li): _hash(fcs)}
            key.animation_data_create()
            key.animation_data.action = act
        layers += 1
    return {"layers": layers, "kind": "bsa"}


# ------------------------------------------------------------------ export

def _original(act, original: str | None, face: bool):
    """(data, Ani, anim dict, whether act was imported from it)."""
    src = original or (act.get(C.SOURCE) if act is not None else None)
    if not src:
        raise AnimError("a new animation needs an animation of the same model as Original file")
    if not Path(src).is_file():
        raise AnimError(f"the original file {src} is not there; choose it as Original file")
    data, ani, anim = _read(Path(src), face)
    same = act is not None and act.get(C.SOURCE) and Path(act[C.SOURCE]).resolve() == Path(src).resolve() \
        and act.get(C.SOURCE_HASH) == C.sha1(data)
    return data, ani, anim, bool(same)


def _end(acts) -> int:
    return max(1, max(int(round(a.frame_range[1])) for a in acts))


def _write(out_path, data: bytes) -> None:
    Path(out_path).write_bytes(data)


def _check_kept(old: fanim.Ani, new_data: bytes, nodes: list, n: int) -> None:
    """Every kept node gives the original values on every frame."""
    new = fanim.Ani(new_data)
    new.to_anim()
    for j in nodes:
        nk = max((len(c[j]["curves"]) for c in old.chunks if j < len(c) and c[j]), default=0)
        for k in range(nk):
            for f in range(1, n + 1):
                a, b = old.value(j, k, float(f)), new.value(j, k, float(f))
                if a != b and not (a != a and b != b) and abs(a - b) > 1e-5 * max(1.0, abs(a)):
                    raise AnimError(f"node {j} channel {k} frame {f}: {a} became {b}; nothing was saved")


def export_joint_anim(context, coll, out_path: str, original: str | None = None) -> dict:
    arm = _armature(coll)
    act = arm.animation_data.action if arm.animation_data else None
    if act is None:
        raise AnimError(f"{arm.name} has no action to export")
    data, old_ani, old, same = _original(act, original, False)
    doc = _model(coll)
    bones = fanim.bones_from_hgo(doc)
    inv = fanim.inverse_binds(doc)
    by_joint = _bones_by_joint(arm)
    n = _end([act])
    stored = dict(act.get(CHANNELS, {})) if same else {}
    changed = []
    for j, b in by_joint.items():
        prefix = f'pose.bones["{bpy.utils.escape_identifier(b.name)}"].'
        fcs = [fc for fc in act.fcurves if fc.data_path.startswith(prefix)]
        if stored.get(str(j)) != _hash(fcs):
            changed.append(j)
    if same and not changed and n == act.get(FRAMES):
        _write(out_path, data)
        return {"identical": True, "changed": [], "frames": n, "kind": "ani"}
    if not same:
        changed = sorted(by_joint)
    sc = context.scene
    keep_frame = sc.frame_current
    rest_inv = {j: by_joint[j].matrix_local.inverted_safe() for j in changed}
    bind = {j: fanim.inverse(inv[j]) for j in changed}
    frames = []
    try:
        for f in range(1, n + 1):
            sc.frame_set(f)
            row = [None] * len(bones)
            for j in changed:
                d = arm.pose.bones[by_joint[j].name].matrix @ rest_inv[j]
                row[j] = fanim.mul(bind[j], C.matrix_to_game(d))
            frames.append(row)
    finally:
        sc.frame_set(keep_frame)
    anim = fanim.anim_from_worlds(frames, bones, old if same else None, True, fanim.model_setflags(old))
    out = fanim.write(anim, like=old_ani if same else None)
    kept = [j for j in range(len(bones)) if j not in changed and j < len(old["nodes"])] if same else []
    _check_kept(old_ani, out, kept, min(n, _frame_count(old["time"])))
    _write(out_path, out)
    return {"identical": False, "changed": changed, "frames": n, "kind": "ani"}


def export_face_anim(context, coll, out_path: str, original: str | None = None) -> dict:
    acts = []
    for ob in coll.objects:
        key = ob.data.shape_keys if ob.type == "MESH" else None
        act = key.animation_data.action if key and key.animation_data else None
        if act is not None and act.get(C.KIND, "bsa") == "bsa":
            acts.append((ob, act))
    if not acts:
        raise AnimError("no shape key animation to export")
    first = next((a for _, a in acts if a.get(C.SOURCE)), acts[0][1])
    data, old_ani, old, same = _original(first, original, True)
    n = _end([a for _, a in acts])
    nlayers = max(len(old["nodes"]), 1 + max(int(str(ob.get(PART, "x:0")).split(":")[1]) for ob, _ in acts))
    samples: list = [None] * nlayers
    for ob, act in acts:
        li = int(act.get(LAYER, str(ob.get(PART, "x:0")).split(":")[1]))
        mine = same and act.get(C.SOURCE) and Path(act[C.SOURCE]).resolve() == Path(first[C.SOURCE]).resolve()
        if mine and dict(act.get(CHANNELS, {})).get(str(li)) == _hash(act.fcurves) and n == act.get(FRAMES):
            continue
        if samples[li] is not None:
            continue  # another object of the layer was changed already; the first one wins
        node = old["nodes"][li] if li < len(old["nodes"]) else {"curves": []}
        nslots = max(len(node["curves"]), sum(1 for kb in ob.data.shape_keys.key_blocks
                                             if kb.name.startswith("shape_")))
        layer = []
        for s in range(nslots):
            fc = act.fcurves.find(f'key_blocks["shape_{s}"].value')
            kb = ob.data.shape_keys.key_blocks.get(f"shape_{s}")
            if fc is not None:
                layer.append([fc.evaluate(f) for f in range(1, n + 1)])
            elif kb is not None:
                layer.append([kb.value] * n)
            elif s < len(node["curves"]):
                cv = fanim.Curve(node["curves"][s])
                layer.append([cv(float(f)) for f in range(1, n + 1)])
            else:
                layer.append([0.0] * n)
        samples[li] = layer
    if same and all(s is None for s in samples):
        _write(out_path, data)
        return {"identical": True, "changed": [], "frames": n, "kind": "bsa"}
    anim = fanim.face_anim_from_weights(samples, old)
    out = fanim.write(anim, like=old_ani, face=True)
    kept = [li for li, s in enumerate(samples) if s is None and li < len(old["nodes"])]
    _check_kept(old_ani, out, kept, min(n, _frame_count(old["time"])))
    _write(out_path, out)
    return {"identical": False, "changed": [li for li, s in enumerate(samples) if s is not None], "frames": n,
            "kind": "bsa"}


def describe(info: dict) -> str:
    if info["identical"]:
        return "no changes (the file is identical to the original)"
    what = "joints" if info["kind"] == "ani" else "layers"
    return f"{len(info['changed'])} {what} rewritten, {info['frames']} frames"
