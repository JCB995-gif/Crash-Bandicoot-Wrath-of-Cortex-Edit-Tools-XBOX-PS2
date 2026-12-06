"""PS2 characters (CHARS.DAT: a model .ghg and the clips .ani / .bsa the game plays for it) into Blender and back.

Import, from a game folder (the disc's files: CHARS.DAT, SYSTEM.CNF and the program), one character:
- a collection named after it, holding an armature (a bone per joint, in the bind pose; the joint's number, its
  roles and its rest at import kept on the bone);
- the locators: empties parented to their joint's bone;
- per layer of the model, a collection with a mesh object per part (one geom of the file), in the file's vertex
  order: skinned to the bones (a rigid part is weighted to its one joint), its normals, texture coordinates, vertex
  colours (rigid parts), the joint that turns each vertex's normal (attribute ps2_normal_joint: the joint number + 1,
  0 for the heaviest), and a shape key per blend shape ("shape_<n>"), driven by the armature's property
  "face_<layer>_<n>";
- the materials, their fields as ps2_<field> properties, with the textures packed into the .blend;
- one action per clip the game loads for the character (named as the clip: "A/RUN"), keyed on every frame at 30
  fps: the bones from the .ani, the face properties from the .bsa.

Export writes the files the game loads for the character as loose files under their CHARS.DAT paths
("chars/a/crash/crash.ghg", "chars/a/crash/a/run.ani"), for a disc tool to put back into CHARS.DAT:
- the model, from the original read again: what nobody changed is written as it was (each part, joint, locator,
  material and texture is compared with what the import made); changed or new meshes are encoded anew, their
  untouched vertices taking back the file's exact values; a changed skeleton (bones added, removed, moved) is
  written from the bones, joints that kept their place keeping their records;
- every clip: the disc's bytes while its action and the skeleton are unchanged; else made from its action; a clip
  with no action is filled in (the rest pose for the original's length, a still face) when the skeleton changed;
- before anything is written the model is checked (at most 127 joints, 8 joints a triangle, weights on every
  vertex) and read back.
"""
from __future__ import annotations

import hashlib
import math
import re
import struct
from array import array
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

from ..formats import anim as fanim
from ..formats import chars as fchars
from ..formats import geometry as fgeom
from ..formats import ghg as fghg
from ..formats import materials as fmat
from ..formats import textures as ftex
from . import common as C

KIND = "character"
GAME = "crashwoc_game"            # collection: the game folder
CHARACTER = "crashwoc_character"  # collection: the character's number in the game's table
MODEL = "crashwoc_model"          # collection: the model's path in CHARS.DAT
SKELETON = "crashwoc_skeleton"    # armature: the bones' fingerprint at import
JOINT = "crashwoc_joint"          # bone: its joint number in the original
BIND = "crashwoc_bind"            # bone / empty: its rest matrix at import (armature space, 16 floats)
ROLE = "ps2_role"                 # bone / empty: the original's joints (locators) whose roles in the game it takes
LOCATOR = "crashwoc_locator"      # empty: its locator number in the original
LAYER = "crashwoc_layer"          # collection: the layer it holds
PART = "crashwoc_part"            # mesh object: "<layer>:<part>:<skin|rigid>"
PRINT = "crashwoc_fingerprint"    # mesh object / action: the fingerprint at import
CLIP = "crashwoc_clip"            # action: the clip's file as the game names it ("a\\run")
FRAMES = "crashwoc_frames"        # action: the clip's frame count
VERTEX = "crashwoc_vertex"        # point attribute: the part's vertex + 1 (0: a vertex made in Blender)
CO = "crashwoc_co"                # point attribute: the place at import
LNOR = "crashwoc_lnor"            # corner attribute: the normal at import
NORMAL_JOINT = "ps2_normal_joint" # point attribute: the joint turning the normal + 1 (0: the heaviest)
FACE = "face_{}_{}"               # armature property: a face layer's blend shape weight
FPS = 30
MAX_JOINTS = fghg.MAX_JOINTS
TOL = 1e-6


class CharacterError(ValueError):
    pass


# ------------------------------------------------------------------ matrices (game: 16 floats, row vectors)

def _worlds(t: bytes, parents: list[int]) -> list[list]:
    out: list = []
    for j, p in enumerate(parents):
        local = list(struct.unpack_from("<16f", t, 64 * j))
        out.append(fanim.mul(local, out[p]) if p >= 0 else local)
    return out


def _apply(p, m: list) -> tuple:
    return tuple(p[0] * m[c] + p[1] * m[4 + c] + p[2] * m[8 + c] + m[12 + c] for c in range(3))


def _turn(n, m: list) -> tuple:
    return tuple(n[0] * m[c] + n[1] * m[4 + c] + n[2] * m[8 + c] for c in range(3))


def _unit(n) -> tuple:
    length = math.sqrt(sum(x * x for x in n))
    return tuple(x / length for x in n) if length > 1e-12 else (0.0, 0.0, 1.0)


def _flat(m: Matrix) -> list:
    return [m[r][c] for r in range(4) for c in range(4)]


def _same_matrix(m: Matrix, flat, tol: float = 1e-5) -> bool:
    return flat is not None and len(flat) == 16 and all(abs(m[r][c] - flat[r * 4 + c]) <= tol
                                                        for r in range(4) for c in range(4))


def _f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


# ------------------------------------------------------------------ fingerprints

def _hash_floats(h, values) -> None:
    h.update(array("d", values).tobytes())


def mesh_print(ob: bpy.types.Object) -> str:
    """What a mesh object holds that the export writes: places, faces, materials, texture coordinates, colours,
    weights, shape keys, normals, the normal joints, its place under the armature."""
    me = ob.data
    h = hashlib.sha1()
    n, nl = len(me.vertices), len(me.loops)
    co = [0.0] * (3 * n)
    me.vertices.foreach_get("co", co)
    _hash_floats(h, co)
    lv = [0] * nl
    me.loops.foreach_get("vertex_index", lv)
    h.update(array("i", lv).tobytes())
    starts = [0] * len(me.polygons)
    me.polygons.foreach_get("loop_start", starts)
    mi = [0] * len(me.polygons)
    me.polygons.foreach_get("material_index", mi)
    h.update(array("i", starts + mi).tobytes())
    h.update("|".join(m.name if m else "" for m in me.materials).encode())
    for layer in me.uv_layers[:1]:
        uv = [0.0] * (2 * nl)
        layer.data.foreach_get("uv", uv)
        _hash_floats(h, uv)
    for name in ("Col", NORMAL_JOINT):
        a = me.attributes.get(name)
        if a is not None:
            vals = [0.0] * (len(a.data) * (4 if name == "Col" else 1))
            a.data.foreach_get("color" if name == "Col" else "value", vals)
            h.update(name.encode())
            _hash_floats(h, vals)
    groups = {g.index: g.name for g in ob.vertex_groups}
    for v in me.vertices:
        h.update(repr(sorted((groups.get(g.group, ""), g.weight) for g in v.groups)).encode())
    if me.shape_keys:
        for kb in me.shape_keys.key_blocks:
            kc = [0.0] * (3 * n)
            kb.data.foreach_get("co", kc)
            h.update(kb.name.encode())
            _hash_floats(h, kc)
    me.calc_normals_split()
    ln = [0.0] * (3 * nl)
    me.loops.foreach_get("normal", ln)
    _hash_floats(h, [round(x, 6) for x in ln])
    _hash_floats(h, [x for row in ob.matrix_world for x in row])
    h.update(f"{ob.parent.name if ob.parent else ''}".encode())
    return h.hexdigest()


def skeleton_print(arm: bpy.types.Object) -> str:
    h = hashlib.sha1()
    for b in arm.data.bones:
        h.update(f"{b.name}|{b.parent.name if b.parent else ''}|{b.get(JOINT, -1)}".encode())
        _hash_floats(h, [round(x, 6) for x in _flat(b.matrix_local)])
    return h.hexdigest()


def action_print(act: bpy.types.Action, face: bool) -> str:
    h = hashlib.sha1()
    for fc in sorted(act.fcurves, key=lambda c: (c.data_path, c.array_index)):
        if fc.data_path.startswith('["face_') != face:
            continue
        co = array("f", [0.0]) * (len(fc.keyframe_points) * 2)
        fc.keyframe_points.foreach_get("co", co)
        h.update(f"{fc.data_path}[{fc.array_index}]{fc.mute}".encode())
        h.update(co.tobytes())
    return h.hexdigest()


# ------------------------------------------------------------------ import

def _bone_names(names: list[str]) -> list[str]:
    """Blender keeps 63 bytes of a name; repeated names get the joint's number."""
    out, seen = [], set()
    for i, n in enumerate(names):
        n = n.encode("utf-8")[:63].decode("utf-8", "ignore") or f"joint{i:02d}"
        if n in seen:
            n = f"{n[:56]}.j{i}"
        seen.add(n)
        out.append(n)
    return out


def _images(d: bytes, stem: str) -> dict:
    out = {}
    try:
        texs = ftex.ghg_textures(d)
    except ftex.TexError:
        return out
    for k, t in enumerate(texs):
        try:
            w, h, rgba = ftex.decode(d, t)
        except (ftex.TexError, ValueError, KeyError, IndexError):
            continue
        img = C.image_from_rgba(f"{stem}_tex_{k}", w, h, rgba)
        img[C.TEXTURE] = k
        out[k] = img
    return out


def _materials(g: fghg.Ghg, stem: str, images: dict) -> list:
    from .scene_io import FIELD_PREFIX, TEXANIM, _frames_text, _to_prop
    anims = {a.mtl: a for a in g.texanims}
    out = []
    for k, rec in enumerate(g.materials):
        v = fmat.material_values(rec, 0)
        blend = v.get("alpha", 0) in (1, 2, 3)
        mat = C.material(f"{stem}_mat_{k}", k, images.get(v["tid"] - 1), blend)
        if not blend and v.get("atst"):
            mat.blend_method = "CLIP"
        for key, value in v.items():
            if key != "tid":
                mat[FIELD_PREFIX + key] = _to_prop(value)
        a = anims.get(k)
        if a is not None:
            mat[TEXANIM[0]], mat[TEXANIM[1]] = g.string(a.name), g.string(a.script)
            mat[TEXANIM[2]] = _frames_text(a.frames)
        out.append(mat)
    return out


def _armature(context, coll, g: fghg.Ghg, stem: str):
    joints = fghg.joints(g)
    parents = [j.parent for j in joints]
    worlds = _worlds(g.t, parents)
    names = _bone_names([j.name for j in joints])
    data = bpy.data.armatures.new(f"{stem}_skeleton")
    arm = bpy.data.objects.new(f"{stem}_skeleton", data)
    coll.objects.link(arm)
    context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    heads = [C.matrix_to_blender(w).to_translation() for w in worlds]
    ebs = []
    for i in range(len(joints)):
        eb = data.edit_bones.new(names[i])
        kids = [k for k, p in enumerate(parents) if p == i]
        length = max(((heads[k] - heads[i]).length for k in kids), default=0.0)
        eb.head, eb.tail = (0, 0, 0), (0, length if length > 1e-3 else 0.05, 0)
        eb.matrix = C.matrix_to_blender(worlds[i]).normalized()
        ebs.append(eb)
    for i, p in enumerate(parents):
        if p >= 0:
            ebs[i].parent = ebs[p]
    bpy.ops.object.mode_set(mode="OBJECT")
    roles = {}
    for slot, j in enumerate(fghg.slots(g.joint_slots)):
        if j is not None and j < len(joints):
            roles.setdefault(j, []).append(slot)
    for i, n in enumerate(names):
        b = data.bones[n]
        b[JOINT] = i
        b[BIND] = _flat(b.matrix_local)
        b[ROLE] = joints[i].name if i in roles else ""
    arm[SKELETON] = skeleton_print(arm)
    return arm, names, worlds


def _locators(coll, g: fghg.Ghg, arm, names: list, worlds: list) -> int:
    locs = fghg.locators(g)
    roles = {j for j in fghg.slots(g.locator_slots) if j is not None}
    for i, p in enumerate(locs):
        world = fanim.mul(list(p.matrix), worlds[p.joint]) if p.joint is not None else list(p.matrix)
        ob = bpy.data.objects.new(p.name, None)
        ob.empty_display_type = "ARROWS"
        ob.empty_display_size = 0.05
        coll.objects.link(ob)
        ob.parent = arm
        if p.joint is not None:
            ob.parent_type = "BONE"
            ob.parent_bone = names[p.joint]
        ob.matrix_world = arm.matrix_world @ C.matrix_to_blender(world)
        ob[LOCATOR] = i
        ob[BIND] = _flat(C.matrix_to_blender(world))
        ob[ROLE] = p.name if i in roles else ""
    return len(locs)


def _attr(me, name: str, kind: str, domain: str, values: list, key: str) -> None:
    a = me.attributes.new(name, kind, domain)
    a.data.foreach_set(key, values)


def _part_object(name: str, part: fghg.Part, kind: str, li: int, k: int, mats: list, names: list,
                 worlds: list, nshapes: int):
    """A mesh object of one part: vertices in the file's order (a copy where a face repeats another's)."""
    if kind == "skin":
        s = part.skin
        pos = [C.point(p) for p in s.pos]
        uvs = [C.uv(t) for t in s.uv]
        nrm = [C.point(_unit(n)) for n in s.normals]
        weights = [list(w) for w in s.weights]
        njoint = [j + 1 for j in s.normal_joint]
        cols = None
        tris = s.tris
        deltas = s.deltas
    else:
        r, j = part.rigid, part.joint if part.joint is not None else 0
        w = worlds[j]
        pos = [C.point(_apply(v[:3], w)) for v in r.verts]
        uvs = [C.uv(v[3:5]) for v in r.verts]
        nrm = [C.point(_unit(_turn((n[0], n[1], n[2]), w))) for n in r.normals]
        weights = [[(j, 1.0)] for _ in r.verts]
        njoint = [j + 1] * len(r.verts)
        cols = [tuple(c / 128.0 for c in v[5:9]) for v in r.verts]
        tris = r.tris
        deltas = [[] for _ in r.verts]
    origin = list(range(len(pos)))
    faces, seen = [], set()
    for a, b, c in tris:
        if len({a, b, c}) < 3:
            continue  # two corners one vertex: nothing drawn, and no face for Blender
        key = frozenset((a, b, c))
        if key in seen:  # the back of a double-sided piece: its own copies of the vertices
            for x in (a, b, c):
                origin.append(origin[x])
            a, b, c = len(origin) - 3, len(origin) - 2, len(origin) - 1
        seen.add(frozenset((a, b, c)))
        faces.append((a, c, b))
    me = bpy.data.meshes.new(name)
    me.from_pydata([pos[o] for o in origin], [], faces)
    me.materials.append(mats[part.mtl] if 0 <= part.mtl < len(mats) else None)
    lv = [0] * len(me.loops)
    me.loops.foreach_get("vertex_index", lv)
    uv_layer = me.uv_layers.new(name="UVMap")
    uv_layer.data.foreach_set("uv", [x for v in lv for x in uvs[origin[v]]])
    if cols is not None:
        col = me.color_attributes.new("Col", "FLOAT_COLOR", "CORNER")
        col.data.foreach_set("color", [x for v in lv for x in cols[origin[v]]])
    _attr(me, VERTEX, "INT", "POINT", [o + 1 for o in origin], "value")
    _attr(me, NORMAL_JOINT, "INT", "POINT", [njoint[o] for o in origin], "value")
    me.use_auto_smooth = True
    me.normals_split_custom_set_from_vertices([nrm[o] for o in origin])
    me.update()
    _attr(me, CO, "FLOAT_VECTOR", "POINT", [x for o in origin for x in pos[o]], "vector")
    me.calc_normals_split()
    ln = [0.0] * (3 * len(me.loops))
    me.loops.foreach_get("normal", ln)
    _attr(me, LNOR, "FLOAT_VECTOR", "CORNER", ln, "vector")
    ob = bpy.data.objects.new(name, me)
    ob[PART] = f"{li}:{k}:{kind}"
    groups = {}
    for v, o in enumerate(origin):
        for jn, wt in weights[o]:
            if jn not in groups:
                groups[jn] = ob.vertex_groups.new(name=names[jn])
            groups[jn].add([v], wt, "ADD")
    shapes = sorted({sh for dl in deltas for sh, *_ in dl})
    if shapes:
        ob.shape_key_add(name="Basis", from_mix=False)
        for sh in range(max(shapes) + 1):
            kb = ob.shape_key_add(name=f"shape_{sh}", from_mix=False)
            for v, o in enumerate(origin):
                for s2, dx, dy, dz in deltas[o]:
                    if s2 == sh:
                        d = C.point((dx, dy, dz))
                        kb.data[v].co = Vector(kb.data[v].co) + Vector(d)
    return ob


def _drive(ob, arm, li: int) -> None:
    for kb in ob.data.shape_keys.key_blocks[1:] if ob.data.shape_keys else ():
        if not kb.name.startswith("shape_"):
            continue
        prop = FACE.format(li, kb.name[6:])
        if prop not in arm:
            arm[prop] = 0.0
        fc = kb.driver_add("value")
        drv = fc.driver
        drv.type = "AVERAGE"
        var = drv.variables.new()
        var.name = "w"
        var.targets[0].id = arm
        var.targets[0].data_path = f'["{prop}"]'
        kb.slider_min, kb.slider_max = -10.0, 10.0


def _frame_count(time: float) -> int:
    return max(1, int(math.ceil(float(time) - 1e-6)))


def _key(fc, values: list) -> None:
    n = len(values)
    fc.keyframe_points.add(n)
    fc.keyframe_points.foreach_set("co", [x for f, v in enumerate(values, 1) for x in (float(f), v)])
    linear = bpy.types.Keyframe.bl_rna.properties["interpolation"].enum_items["LINEAR"].value
    fc.keyframe_points.foreach_set("interpolation", [linear] * n)
    fc.update()


def clip_name(key: str) -> str:
    return key.replace("\\", "/").upper()


def _basis_no_scale(parent_pose: Matrix, parent_rest: Matrix, rest: Matrix, target: Matrix) -> tuple:
    """A bone's location, rotation and scale (pose basis) that put it at target (armature space) when it does not
    inherit its parent's scale (Inherit Scale None): its rotation and scale follow the parent's rotation only, its
    head the parent's whole matrix."""
    offs = parent_rest.inverted_safe() @ rest
    loc, rot, _ = parent_pose.decompose()
    rotscale = (Matrix.Translation(loc) @ rot.to_matrix().to_4x4()) @ offs
    basis = rotscale.to_3x3().inverted_safe() @ target.to_3x3()
    head = (parent_pose @ offs).inverted_safe() @ target.translation
    _, q, s = basis.to_4x4().decompose()
    return head, q, s


def _scale_undone(game, ch) -> set:
    """The joints that undo their parent's scale (setflags 0x10) in the character's clips: in Blender, bones that
    do not inherit scale."""
    out = set()
    for need in game.needs(ch):
        if need.ext != ".ani":
            continue
        try:
            for j, f in enumerate(fanim.model_setflags(fanim.Ani(game.archive.read_path(need.path)).to_anim())):
                if f & 0x10:
                    out.add(j)
        except (fanim.AniError, struct.error, IndexError, KeyError):
            continue
    return out


def _import_clip(arm, act, ani: fanim.Ani, bones: list, inv: list, names: list) -> int:
    """The bones' location, rotation and scale on every frame, as the game poses the skeleton."""
    anim = ani.to_anim()
    n = _frame_count(anim["time"])
    rest = [arm.data.bones[nm].matrix_local.copy() for nm in names]
    rest_inv = [m.inverted_safe() for m in rest]
    no_scale = [arm.data.bones[nm].inherit_scale == "NONE" for nm in names]
    pose = fanim.Pose(anim, bones)
    vals = [[[] for _ in range(10)] for _ in names]
    prevq: dict = {}
    for f in range(1, n + 1):
        world = [fanim.mirror(m) for m in pose.world(float(f))]
        d = [C.matrix_to_blender(fanim.mul(inv[j], world[j])) for j in range(len(names))]
        for j in range(len(names)):
            p = bones[j]["parent"]
            if p >= 0 and no_scale[j]:
                loc, q, s = _basis_no_scale(d[p] @ rest[p], rest[p], rest[j], d[j] @ rest[j])
            else:
                dp = d[p].inverted_safe() if p >= 0 else Matrix.Identity(4)
                loc, q, s = (rest_inv[j] @ dp @ d[j] @ rest[j]).decompose()
            if j in prevq and prevq[j].dot(q) < 0:
                q.negate()
            prevq[j] = q
            for k, v in enumerate((*loc, *q, *s)):
                vals[j][k].append(v)
    for j, nm in enumerate(names):
        arm.pose.bones[nm].rotation_mode = "QUATERNION"
        base = f'pose.bones["{bpy.utils.escape_identifier(nm)}"]'
        for k, (prop, idx) in enumerate([("location", i) for i in range(3)] + [("rotation_quaternion", i)
                                                                               for i in range(4)] +
                                        [("scale", i) for i in range(3)]):
            _key(act.fcurves.new(f"{base}.{prop}", index=idx, action_group=nm), vals[j][k])
    return n


def _import_face(arm, act, ani: fanim.Ani, shapes: list[int]) -> int:
    anim = ani.to_anim(face=True)
    n = _frame_count(anim["time"])
    for li, node in enumerate(anim["nodes"]):
        if li >= len(shapes):
            break
        for s, c in enumerate(node["curves"][:shapes[li]]):
            prop = FACE.format(li, s)
            if prop not in arm:
                arm[prop] = 0.0
            cv = fanim.Curve(c)
            _key(act.fcurves.new(f'["{prop}"]', action_group="face"), [cv(float(f)) for f in range(1, n + 1)])
    return n


def import_character(context, game_folder: str, which: str, clips: bool = True, textures: bool = True) -> dict:
    game = fchars.Game(Path(game_folder))
    ch = game.find(which)
    data = game.archive.read_path(ch.model)
    g = fghg.read(data)
    stem = ch.file
    coll = bpy.data.collections.new(ch.name or stem)
    context.scene.collection.children.link(coll)
    coll[C.KIND] = KIND
    coll[GAME] = str(Path(game_folder).resolve())
    coll[CHARACTER] = ch.index
    coll[MODEL] = ch.model
    coll[C.SOURCE_HASH] = C.sha1(data)
    context.scene.render.fps = FPS
    images = _images(bytes(fghg.write(g)), stem) if textures else {}
    mats = _materials(g, stem, images)
    arm, names, worlds = _armature(context, coll, g, stem)
    for j in _scale_undone(game, ch):
        if j < len(names):
            arm.data.bones[names[j]].inherit_scale = "NONE"
    nloc = _locators(coll, g, arm, names, worlds)
    shapes = []
    nparts = 0
    for li, layer in enumerate(g.layers):
        lc = bpy.data.collections.new(f"{stem} {layer.name or f'layer{li}'}")
        lc[LAYER] = li
        coll.children.link(lc)
        nshapes = fghg.shapes(g, li)
        shapes.append(nshapes)
        for k, part in enumerate(fghg.parts(g, li)):
            for kind in ("rigid", "skin"):
                if getattr(part, kind) is None:
                    continue
                ob = _part_object(f"{stem}_{layer.name or li}_{k}", part, kind, li, k, mats, names, worlds,
                                  nshapes)
                lc.objects.link(ob)
                ob.parent = arm
                ob.modifiers.new("Armature", "ARMATURE").object = arm
                if ob.data.shape_keys:
                    _drive(ob, arm, li)
                ob[PRINT] = mesh_print(ob)
                nparts += 1
    out = {"joints": len(names), "locators": nloc, "parts": nparts, "textures": len(images), "clips": 0,
           "skipped": []}
    if clips:
        bones = fanim.bones_from_ghg(g)
        inv = fanim.inverse_binds(g)
        arm.animation_data_create()
        by_key: dict = {}
        for need in game.needs(ch):
            by_key.setdefault(need.key, {})[need.ext] = need
        first = None
        for key, files in by_key.items():
            act = bpy.data.actions.new(clip_name(key))
            act[CLIP] = key
            act.use_fake_user = True
            n = 0
            for ext, face in ((".ani", False), (".bsa", True)):
                if ext not in files:
                    continue
                try:
                    ani = fanim.Ani(game.archive.read_path(files[ext].path))
                    if face:
                        n = max(n, _import_face(arm, act, ani, shapes))
                    else:
                        n = max(n, _import_clip(arm, act, ani, bones, inv, names))
                except (fanim.AniError, struct.error, IndexError, KeyError) as e:
                    out["skipped"].append(f"{files[ext].path}: {e}")
            act[FRAMES] = n
            act[PRINT] = [action_print(act, False), action_print(act, True)]
            out["clips"] += 1
            first = first or act
        if first is not None:
            arm.animation_data.action = first
            context.scene.frame_start, context.scene.frame_end = 1, max(1, int(first.get(FRAMES, 1)))
    return out


# ------------------------------------------------------------------ export: the skeleton

class _Skeleton:
    """The bones as joints: their order, records, matrices, and the original joints' new numbers."""

    def __init__(self, arm, g: fghg.Ghg, info: dict):
        self.arm = arm
        joints = fghg.joints(g)
        self.old_worlds = _worlds(g.t, [j.parent for j in joints])
        bones = list(arm.data.bones)
        self.same = arm.get(SKELETON) == skeleton_print(arm) and len(bones) == len(joints) and \
            all(int(b.get(JOINT, -1)) in range(len(joints)) for b in bones)
        if len(bones) > MAX_JOINTS:
            raise CharacterError(f"{len(bones)} bones; the game takes {MAX_JOINTS} at most")
        if not bones:
            raise CharacterError("the armature has no bones")
        if self.same:
            self.order = sorted(bones, key=lambda b: int(b[JOINT]))
        else:
            def key(b):
                j = b.get(JOINT)
                return (0, int(j)) if j is not None and 0 <= int(j) < len(joints) else (1, b.name)
            self.order = []

            def walk(b):
                self.order.append(b)
                for c in sorted(b.children, key=key):
                    walk(c)
            for root in sorted((b for b in bones if b.parent is None), key=key):
                walk(root)
        self.index = {b.name: i for i, b in enumerate(self.order)}
        self.new_of_old: dict[int, int] = {}
        for i, b in enumerate(self.order):
            j = b.get(JOINT)
            if j is not None and 0 <= int(j) < len(joints) and int(j) not in self.new_of_old:
                self.new_of_old[int(j)] = i
        self.identity = self.same
        if self.same:
            self.worlds = self.old_worlds
            return
        strings = _Strings(g)
        recs, t, inv, worlds = [], bytearray(), bytearray(), []
        kept = []
        for i, b in enumerate(self.order):
            p = self.index[b.parent.name] if b.parent else -1
            j = b.get(JOINT)
            j = int(j) if j is not None and 0 <= int(j) < len(joints) and self.new_of_old.get(int(j)) == i else None
            keep = j is not None and _same_matrix(b.matrix_local, b.get(BIND))
            pj = self.order[p].get(JOINT) if p >= 0 else None
            parent_same = keep and ((p < 0 and joints[j].parent < 0) or
                                    (p >= 0 and pj is not None and int(pj) == joints[j].parent))
            if keep:
                world = self.old_worlds[j]
                rec = bytearray(g.joints[j])
                name = joints[j].name if b.name == _bone_names([joints[j].name])[0] else b.name
                struct.pack_into("<i", rec, 0x4C, strings.add(name))
                struct.pack_into("<b", rec, 0x50, p)
            else:
                world = C.matrix_to_game(b.matrix_local)
                rec = bytearray(struct.pack("<16f3fibB", *fanim.IDENTITY, 0.0, 0.0, 0.0, strings.add(b.name), p, 0)
                                + bytes(14))
            worlds.append(world)
            if keep and parent_same:
                t += g.t[64 * j:64 * j + 64]
            else:
                local = world if p < 0 else fanim.mul(world, fanim.inverse(worlds[p]))
                t += struct.pack("<16f", *local)
            inv += g.inv_wt[64 * j:64 * j + 64] if keep else struct.pack("<16f", *fanim.inverse(world))
            recs.append(bytes(rec))
            kept.append(keep)
        self.worlds = worlds
        g.joints, g.t, g.inv_wt = recs, bytes(t), bytes(inv)
        g.strings = strings.table()
        self.identity = len(self.order) == len(joints) and all(self.new_of_old.get(j) == j for j in range(len(joints)))
        info["joints_kept"] = sum(kept)
        info["joints_new"] = len(kept) - sum(kept)

    def remap(self, j: int) -> int | None:
        return self.new_of_old.get(j)


class _Strings:
    def __init__(self, g: fghg.Ghg):
        self.data = bytearray(g.strings)
        self.at: dict[str, int] = {}
        o = 0
        while o < len(self.data):
            end = self.data.index(b"\0", o)
            self.at.setdefault(self.data[o:end].decode("latin-1"), o)
            o = end + 1

    def add(self, s: str) -> int:
        try:
            raw = s.encode("latin-1")
        except UnicodeEncodeError:
            raise CharacterError(f"the name {s!r} has letters the game cannot store") from None
        if s not in self.at:
            self.at[s] = len(self.data)
            self.data += raw + b"\0"
        return self.at[s]

    def table(self) -> bytes:
        return bytes(self.data)


def _roles(holders: list, old_names: list[str], old_slots: bytes, new_index: dict, info: dict, what: str) -> bytes:
    """A slot table: each slot to the holder that takes the role of the original's row in it (its ROLE property
    names it), else to the holder with the original's name."""
    by_role: dict[str, int] = {}
    for h in holders:
        for n in str(h.get(ROLE, "") or "").split(","):
            if n.strip():
                by_role.setdefault(n.strip(), new_index[h.name])
    by_name = {h.name: new_index[h.name] for h in holders}
    out = bytearray()
    for slot, j in enumerate(fghg.slots(old_slots)):
        if j is None or j >= len(old_names):
            out.append(fghg.NONE)
            continue
        n = old_names[j]
        new = by_role.get(n, by_name.get(n, by_name.get(_bone_names([n])[0])))
        if new is None:
            info["lost_roles"].append(f"{what} slot {slot} ({n})")
            out.append(fghg.NONE)
        else:
            out.append(new)
    return bytes(out)


def _locators_out(coll, arm, g: fghg.Ghg, sk: _Skeleton, old_locs: list, info: dict) -> None:
    empties = [o for o in coll.all_objects if o.type == "EMPTY" and o.parent == arm]
    olds = sorted((o for o in empties if LOCATOR in o and 0 <= int(o[LOCATOR]) < len(old_locs)),
                  key=lambda o: int(o[LOCATOR]))
    seen, first = set(), []
    for o in olds:
        if int(o[LOCATOR]) not in seen:
            seen.add(int(o[LOCATOR]))
            first.append(o)
    order = first + sorted((o for o in empties if o not in first), key=lambda o: o.name)
    if len(order) >= 255:
        raise CharacterError(f"{len(order)} locators; the game takes 254")
    strings = _Strings(g)
    arm_inv = arm.matrix_world.inverted()
    recs = []
    keep = arm.data.pose_position
    arm.data.pose_position = "REST"   # the locators where they stand on the skeleton at rest
    bpy.context.view_layer.update()
    try:
        rest = {o.name: arm_inv @ o.matrix_world for o in order}
    finally:
        arm.data.pose_position = keep
        bpy.context.view_layer.update()
    for o in order:
        joint = sk.index.get(o.parent_bone) if o.parent_type == "BONE" else None
        m = rest[o.name]
        i = int(o[LOCATOR]) if o in first else None
        old_joint = old_locs[i].joint if i is not None else None
        if i is not None and _same_matrix(m, o.get(BIND), 1e-4) and \
                (joint == (sk.remap(old_joint) if old_joint is not None else None)):
            rec = bytearray(g.locators[i])
            rec[0x44] = fghg.NONE if joint is None else joint
        else:
            world = C.matrix_to_game(m)
            local = world if joint is None else fanim.mul(world, fanim.inverse(sk.worlds[joint]))
            rec = bytearray(struct.pack("<16fiB", *local, 0, fghg.NONE if joint is None else joint) + bytes(11))
        cut = old_locs[i].name.encode("utf-8")[:63].decode("utf-8", "ignore") if i is not None else None
        name = old_locs[i].name if cut is not None and re.fullmatch(re.escape(cut) + r"(\.\d+)?", o.name) else o.name
        struct.pack_into("<i", rec, 0x40, strings.add(name))
        recs.append(bytes(rec))
    g.strings = strings.table()
    g.locators = recs
    index = {o.name: k for k, o in enumerate(order)}
    g.locator_slots = _roles(order, [p.name for p in old_locs], g.locator_slots, index, info, "locator") \
        if g.locator_slots else b""


# ------------------------------------------------------------------ export: materials and textures

def _textures_out(g: fghg.Ghg, mats: list, info: dict) -> dict:
    """Image name -> texture number: painted textures written again in their format, new images added."""
    from .scene_io import _image_of, _same_pixels
    tid_of: dict = {}
    images = {img.name: img for img in (_image_of(m) for m in mats) if img is not None}
    for name, img in sorted(images.items()):
        if C.TEXTURE not in img or not 0 <= int(img[C.TEXTURE]) < len(g.textures):
            continue
        k = int(img[C.TEXTURE])
        tid_of[name] = k
        d = fghg.write(g)
        texs = ftex.ghg_textures(d)
        try:
            ow, oh, orgba = ftex.decode(d, texs[k])
        except (ftex.TexError, ValueError, KeyError, IndexError):
            continue
        w, h, rgba = C.rgba_from_image(img)
        if (w, h) == (ow, oh) and _same_pixels(rgba, orgba):
            continue
        try:
            g.textures[k] = fghg.read(ftex.replace(d, k, w, h, rgba, fmt="keep")).textures[k]
        except ftex.TexError as e:
            raise CharacterError(f"texture {k}: {e}") from e
        info["textures"].append(k)
    for name, img in sorted(images.items()):
        if name in tid_of:
            continue
        w, h, rgba = C.rgba_from_image(img)
        if w * h == 0:
            continue
        d = fghg.write(g)
        texs = ftex.ghg_textures(d)
        if not texs:
            raise CharacterError(f"image {name}: the model has no texture to take the format from")
        pic = ftex.Image.from_rgba(w, h, rgba)
        fw, fh = ftex.fit_size(w, h)
        if (fw, fh) != (w, h):
            pic = pic.resized(fw, fh)
        try:
            g.textures.append(ftex.new_record(d, texs[0], ftex.Edit({0: pic}, "best")))
        except ftex.TexError as e:
            raise CharacterError(f"image {name}: {e}") from e
        tid_of[name] = len(g.textures) - 1
        info["added_textures"].append(tid_of[name])
    return tid_of


def _materials_out(g: fghg.Ghg, stem: str, mats: list, tid_of: dict, info: dict) -> dict:
    """Blender material name -> material number: the file's with their changed fields, new ones added as copies."""
    from .scene_io import FIELD_PREFIX, _claims, _image_of, _same_value
    canon = _claims(mats, C.MATERIAL, lambda n: f"{stem}_mat_{n}")
    index = {}

    def fields(mat, rec: bytearray) -> bool:
        changed = False
        for key, _ in fmat.MATERIAL_FIELDS:
            if key == "tid" or FIELD_PREFIX + key not in mat:
                continue
            v = mat[FIELD_PREFIX + key]
            v = list(v) if hasattr(v, "__len__") and not isinstance(v, str) else v
            if fmat.FIELD[key][0] == "u32" and isinstance(v, int):
                v &= 0xFFFFFFFF
            if not _same_value(v, fmat.get_field(rec, 0, key)):
                fmat.set_field(rec, 0, key, v)
                changed = True
        img = _image_of(mat)
        tid = tid_of[img.name] + 1 if img is not None and img.name in tid_of else 0
        if fmat.get_field(rec, 0, "tid") != tid:
            fmat.set_field(rec, 0, "tid", tid)
            changed = True
        return changed

    for n, mat in sorted(canon.items()):
        if not 0 <= n < len(g.materials):
            continue
        rec = bytearray(g.materials[n])
        if fields(mat, rec):
            g.materials[n] = bytes(rec)
            info["materials"].append(n)
        index[mat.name] = n
    for mat in sorted(mats, key=lambda m: m.name):
        if mat.name in index:
            continue
        base = int(mat[C.MATERIAL]) if C.MATERIAL in mat and 0 <= int(mat[C.MATERIAL]) < len(g.materials) else 0
        if not g.materials:
            raise CharacterError("the model has no material to copy")
        rec = bytearray(g.materials[base])
        fields(mat, rec)
        g.materials.append(bytes(rec))
        index[mat.name] = len(g.materials) - 1
        info["added_materials"].append(index[mat.name])
    return index


# ------------------------------------------------------------------ export: meshes

def _get(me, name: str, domain: str, key: str, width: int) -> list | None:
    a = me.attributes.get(name)
    if a is None or a.domain != domain:
        return None
    vals = [0.0 if key in ("vector", "color") else 0] * (len(a.data) * width)
    a.data.foreach_get(key, vals)
    return vals if width == 1 else [tuple(vals[i * width:(i + 1) * width]) for i in range(len(a.data))]


def _limit_joints(s: fghg.Skin) -> int:
    """Triangles over more than 8 joints brought to 8: the joint weighing least on the triangle is taken off its
    corners (the others scaled to the same total) until it fits. How many vertices changed."""
    changed: set[int] = set()
    for _ in range(64 * max(1, len(s.tris))):
        over = next((t for t in s.tris if len(set().union(*({j for j, _ in s.weights[i]} | {s.normal_joint[i]}
                                                            for i in t))) > fghg.GROUP), None)
        if over is None:
            break
        total: dict[int, float] = {}
        for i in over:
            for j, w in s.weights[i]:
                total[j] = total.get(j, 0.0) + w
        drop = min(total, key=lambda j: total[j])
        for i in over:
            ws = [(j, w) for j, w in s.weights[i] if j != drop]
            if ws and len(ws) != len(s.weights[i]):
                t = sum(w for _, w in ws) or 1.0
                s.weights[i] = [(j, w / t) for j, w in ws]
                changed.add(i)
            if s.normal_joint[i] == drop:
                s.normal_joint[i] = max(s.weights[i], key=lambda jw: jw[1])[0]
                changed.add(i)
    return len(changed)


class _Corners:
    """A mesh object read back corner by corner, in the game's axes, taking the original's exact values where a
    vertex is where the import put it."""

    def __init__(self, ob, arm, sk: _Skeleton, mtl_of: dict, original: fghg.Part | None, kind: str, info: dict):
        me = ob.data
        me.calc_loop_triangles()
        me.calc_normals_split()
        self.me, self.kind, self.orig = me, kind, original
        to_arm = arm.matrix_world.inverted() @ ob.matrix_world
        self.moved = any(abs(to_arm[r][c] - (1.0 if r == c else 0.0)) > 1e-6 for r in range(4) for c in range(4))
        n, nl = len(me.vertices), len(me.loops)
        co = [0.0] * (3 * n)
        me.vertices.foreach_get("co", co)
        self.co = [tuple(co[3 * i:3 * i + 3]) for i in range(n)]
        self.pos = [C.point(tuple(to_arm @ Vector(p))) for p in self.co]
        self.loop_v = [0] * nl
        me.loops.foreach_get("vertex_index", self.loop_v)
        ln = [0.0] * (3 * nl)
        me.loops.foreach_get("normal", ln)
        rot = to_arm.to_3x3()
        self.lnor_raw = [tuple(ln[3 * k:3 * k + 3]) for k in range(nl)]
        self.lnor = [C.point(_unit(tuple(rot @ Vector(x)))) for x in self.lnor_raw]
        uv = [0.0] * (2 * nl)
        if me.uv_layers.active:
            me.uv_layers.active.data.foreach_get("uv", uv)
        self.uv = [(uv[2 * k], 1.0 - uv[2 * k + 1]) for k in range(nl)]
        col = me.color_attributes.get("Col")
        self.col = None
        if col is not None:
            c = [1.0] * (len(col.data) * 4)
            col.data.foreach_get("color", c)
            vals = [tuple(c[4 * i:4 * i + 4]) for i in range(len(col.data))]
            self.col = vals if col.domain == "CORNER" else [vals[v] for v in self.loop_v]
        self.vertex = _get(me, VERTEX, "POINT", "value", 1) or [0] * n
        self.co0 = _get(me, CO, "POINT", "vector", 3)
        self.lnor0 = _get(me, LNOR, "CORNER", "vector", 3)
        self.njoint = _get(me, NORMAL_JOINT, "POINT", "value", 1) or [0] * n
        names = {g.index: g.name for g in ob.vertex_groups}
        self.weights = []
        unweighted = 0
        for v in me.vertices:
            ws: dict[int, float] = {}
            for gr in v.groups:
                j = sk.index.get(names.get(gr.group))
                if j is not None and gr.weight > 0:
                    ws[j] = ws.get(j, 0.0) + gr.weight
            if not ws and ob.parent_type == "BONE" and ob.parent_bone in sk.index:
                ws = {sk.index[ob.parent_bone]: 1.0}
            if not ws:
                unweighted += 1
            self.weights.append(sorted(ws.items(), key=lambda jw: -jw[1]))
        if unweighted and kind == "skin":
            raise CharacterError(f"{ob.name}: {unweighted} vertices weigh on no bone of the armature")
        self.shapes: dict[int, list] = {}
        keys = me.shape_keys.key_blocks if me.shape_keys else ()
        for kb in keys[1:]:
            m = re.fullmatch(r"shape_(\d+)(\.\d+)?", kb.name)
            if not m:
                continue
            kc = [0.0] * (3 * n)
            kb.data.foreach_get("co", kc)
            base = kb.relative_key.data
            bc = [0.0] * (3 * n)
            base.foreach_get("co", bc)
            self.shapes[int(m.group(1))] = [C.point(tuple(rot @ Vector((kc[3 * i] - bc[3 * i], kc[3 * i + 1] - bc[3 * i + 1],
                                                                         kc[3 * i + 2] - bc[3 * i + 2]))))
                                            for i in range(n)]
        slot_mtl = []
        for mat in me.materials:
            if mat is None or mat.name not in mtl_of:
                info["missing_materials"].add(mat.name if mat else f"{ob.name}: an empty slot")
                slot_mtl.append(0)
            else:
                slot_mtl.append(mtl_of[mat.name])
        self.tris = []
        for lt in me.loop_triangles:
            mtl = slot_mtl[lt.material_index] if lt.material_index < len(slot_mtl) else 0
            a, b, c = lt.loops
            self.tris.append((mtl, (a, c, b)))

    def untouched(self, v: int) -> int | None:
        """The original's vertex this one still is (where the import put it), else None."""
        o = self.vertex[v] - 1
        if self.orig is None or o < 0 or self.moved or self.co0 is None:
            return None
        n = len(self.orig.skin.pos) if self.kind == "skin" else len(self.orig.rigid.verts)
        if o >= n or any(abs(a - b) > TOL for a, b in zip(self.co[v], self.co0[v])):
            return None
        return o

    def same_normal(self, k: int) -> bool:
        return self.lnor0 is not None and not self.moved and \
            all(abs(a - b) <= 1e-5 for a, b in zip(self.lnor_raw[k], self.lnor0[k]))


def _skin_part(cs: _Corners, mtl: int, tris: list, sk: _Skeleton) -> fghg.Skin:
    s = fghg.Skin(mtl)
    orig = cs.orig.skin if cs.orig is not None and cs.kind == "skin" else None
    index: dict = {}
    out_tris = []
    for t in tris:
        ids = []
        for k in t:
            v = cs.loop_v[k]
            o = cs.untouched(v) if orig is not None else None
            ws = [(j, w) for j, w in cs.weights[v]][:fghg.GROUP]
            total = sum(w for _, w in ws) or 1.0
            ws = [(j, w / total) for j, w in ws]
            nj = cs.njoint[v] - 1
            nj = sk.remap(nj) if nj >= 0 else None
            if nj is None or nj not in {j for j, _ in ws}:
                nj = ws[0][0] if ws else 0
            deltas = sorted((sh, *d) for sh, offs in cs.shapes.items() for d in [offs[v]]
                            if any(abs(x) > 1e-7 for x in d))
            if o is not None:
                pos = orig.pos[o]
                ow = [(sk.remap(j), w) for j, w in orig.weights[o]]
                ot = sum(w for _, w in ow) or 1.0
                a, b = sorted((j, w / ot) for j, w in ow), sorted(ws)
                if all(j is not None for j, _ in ow) and len(a) == len(b) and \
                        all(x[0] == y[0] and abs(x[1] - y[1]) <= 1e-4 for x, y in zip(a, b)):
                    ws = ow
                    onj = sk.remap(orig.normal_joint[o])
                    if onj is not None and cs.njoint[v] - 1 == orig.normal_joint[o]:
                        nj = onj
                od = orig.deltas[o]
                if sorted(d[0] for d in od if any(abs(x) > 1e-7 for x in d[1:])) == [d[0] for d in deltas] and \
                        all(abs(a - b) <= 1e-5 for x, y in zip(sorted(d for d in od if any(abs(x) > 1e-7 for x in d[1:])),
                                                               deltas) for a, b in zip(x[1:], y[1:])):
                    deltas = list(od)
                normal = orig.normals[o] if cs.same_normal(k) else cs.lnor[k]
                uv = orig.uv[o] if all(abs(a - b) <= 1e-6 for a, b in zip(orig.uv[o], cs.uv[k])) else cs.uv[k]
            else:
                pos, normal, uv = cs.pos[v], cs.lnor[k], cs.uv[k]
            key = (pos, uv, normal, tuple(ws), nj, tuple(deltas))
            i = index.get(key)
            if i is None:
                i = index[key] = len(s.pos)
                s.pos.append(tuple(pos))
                s.uv.append(tuple(uv))
                s.normals.append(tuple(normal))
                s.weights.append(list(ws))
                s.normal_joint.append(nj)
                s.deltas.append(list(deltas))
            ids.append(i)
        out_tris.append(tuple(ids))
    s.tris = out_tris
    return s


def _rigid_part(cs: _Corners, mtl: int, tris: list, joint: int, sk: _Skeleton, uvrow: bool) -> fgeom.Geom:
    r = fgeom.Geom(mtl)
    r.uvrow = uvrow
    orig = cs.orig.rigid if cs.orig is not None and cs.kind == "rigid" else None
    to_joint = fanim.inverse(sk.worlds[joint])
    index: dict = {}
    for t in tris:
        ids = []
        for k in t:
            v = cs.loop_v[k]
            o = cs.untouched(v) if orig is not None else None
            col = tuple(max(0, min(255, int(round(c * 128.0)))) for c in cs.col[k]) if cs.col else (128,) * 4
            uv = cs.uv[k]
            if o is not None and tuple(orig.verts[o][5:9]) == col and \
                    all(abs(a - b) <= 1e-6 for a, b in zip(orig.verts[o][3:5], uv)) and cs.same_normal(k):
                vert, nrm = tuple(orig.verts[o]), tuple(orig.normals[o])
            else:
                p = orig.verts[o][:3] if o is not None else _apply(cs.pos[v], to_joint)
                vert = (*p, *uv, *col)
                nrm = _unit(_turn(cs.lnor[k], to_joint))
            key = (vert, nrm)
            i = index.get(key)
            if i is None:
                i = index[key] = len(r.verts)
                r.verts.append(vert)
                r.normals.append(nrm)
            ids.append(i)
        r.tris.append(tuple(ids))
    return r


def _remapped(part: fghg.Part, sk: _Skeleton) -> fghg.Part | None:
    """An untouched part on the new joint numbers (None: a joint it uses is gone)."""
    import copy
    p = copy.deepcopy(part)
    if p.joint is not None:
        p.joint = sk.remap(p.joint)
        if p.joint is None:
            return None
    if p.skin is not None:
        s = p.skin
        for i in range(len(s.pos)):
            ws = [(sk.remap(j), w) for j, w in s.weights[i]]
            if any(j is None for j, _ in ws):
                return None
            s.weights[i] = ws
            s.normal_joint[i] = sk.remap(s.normal_joint[i])
            if s.normal_joint[i] is None:
                return None
    return p


def _layers_out(coll, arm, g: fghg.Ghg, old: fghg.Ghg, sk: _Skeleton, mtl_of: dict, info: dict) -> None:
    layer_of: dict = {}
    for lc in coll.children_recursive:
        if LAYER in lc:
            for ob in lc.objects:
                layer_of[ob.name] = int(lc[LAYER])
    meshes = [o for o in coll.all_objects if o.type == "MESH"]
    for li in range(len(old.layers)):
        originals = fghg.parts(old, li)
        out: list[fghg.Part] = []
        by_part: dict[int, list] = {}
        new_obs = []
        for ob in meshes:
            if layer_of.get(ob.name, 0) != li and not (ob.name not in layer_of and li == 0):
                continue
            bits = str(ob.get(PART, "")).split(":")
            if len(bits) == 3 and bits[0] == str(li) and bits[1].isdigit() and int(bits[1]) < len(originals):
                by_part.setdefault(int(bits[1]), []).append((ob, bits[2]))
            else:
                new_obs.append(ob)
                if ob.name not in layer_of:
                    info["notes"].append(f"{ob.name}: in no layer's collection, written in layer 0")
        for k, part in enumerate(originals):
            obs = by_part.get(k, [])
            if not obs:
                info["dropped_parts"].append(f"layer {li} part {k}")
                continue
            if all(ob.get(PRINT) == mesh_print(ob) for ob, _ in obs) and \
                    len(obs) == (part.rigid is not None) + (part.skin is not None):
                kept = part if sk.identity else _remapped(part, sk)
                if kept is not None:
                    out.append(kept)
                    continue
            for ob, kind in obs:
                out += _object_parts(ob, arm, sk, mtl_of, part, kind, info, li)
            info["rebuilt_parts"].append(f"layer {li} part {k}")
        for ob in sorted(new_obs, key=lambda o: o.name):
            made = _object_parts(ob, arm, sk, mtl_of, None, "skin", info, li)
            out += made
            if made:
                info["new_meshes"].append(ob.name)
        fghg.set_layer(g, li, out)


def _object_parts(ob, arm, sk: _Skeleton, mtl_of: dict, original: fghg.Part | None, kind: str, info: dict,
                  li: int) -> list[fghg.Part]:
    cs = _Corners(ob, arm, sk, mtl_of, original, kind, info)
    by_mtl: dict[int, list] = {}
    for mtl, t in cs.tris:
        by_mtl.setdefault(mtl, []).append(t)
    out = []
    for mtl, tris in sorted(by_mtl.items()):
        if kind == "rigid" and original is not None and not cs.shapes:
            joint = sk.remap(original.joint if original.joint is not None else 0)
            if joint is None:
                kind = "skin"
            else:
                r = _rigid_part(cs, mtl, tris, joint, sk, bool(original.rigid.uvrow))
                out.append(fghg.Part(li, original.joint if original.joint is None else joint, original.blend, mtl,
                                     rigid=r, gobj=original.gobj, source=original.source))
                continue
        s = _skin_part(cs, mtl, tris, sk)
        cut = _limit_joints(s)
        if cut:
            info["notes"].append(f"{ob.name}: {cut} vertices lost a joint (8 at most on a triangle)")
        blend = original.blend if original is not None and kind == "skin" else any(s.deltas)
        joint = original.joint if original is not None and kind == "skin" and original.joint is None else None
        out.append(fghg.Part(li, joint, blend, mtl, skin=s, gobj=original.gobj if original is not None else 0,
                             source=original.source if original is not None and kind == "skin" else None))
    return out


def _nearest_bone(sk: _Skeleton, p_game) -> int:
    """The bone (joint number) whose segment, head to tail, passes nearest a point of the model at rest."""
    p = Vector(C.point(p_game))

    def dist(b) -> float:
        a, d = b.head_local, b.tail_local - b.head_local
        t = 0.0 if d.length_squared < 1e-12 else max(0.0, min(1.0, (p - a).dot(d) / d.length_squared))
        return (a + d * t - p).length
    return min(range(len(sk.order)), key=lambda j: dist(sk.order[j]))


def _shadow_moved(s, m: list):
    """A shadow record's shapes taken through m (old joint space to the new joint's, row vectors): centres and mesh
    vertices as points, axes as vectors (a cylinder's radii in the axes' fourth words kept), mesh normals turned
    and kept unit length."""
    def pt(v):
        return [v[0] * m[0] + v[1] * m[4] + v[2] * m[8] + m[12], v[0] * m[1] + v[1] * m[5] + v[2] * m[9] + m[13],
                v[0] * m[2] + v[1] * m[6] + v[2] * m[10] + m[14]]

    def vec(v):
        return [v[0] * m[0] + v[1] * m[4] + v[2] * m[8], v[0] * m[1] + v[1] * m[5] + v[2] * m[9],
                v[0] * m[2] + v[1] * m[6] + v[2] * m[10]]

    ell = bytearray()
    for k in range(0, len(s.ellipsoids), fghg.ELLIPSOID):
        f = struct.unpack_from("<12f", s.ellipsoids, k)
        ell += struct.pack("<12f", *pt(f[0:3]), *vec(f[3:6]), *vec(f[6:9]), *vec(f[9:12]))
    cyl = bytearray()
    for k in range(0, len(s.cylinders), fghg.CYLINDER):
        f = struct.unpack_from("<14f", s.cylinders, k)
        cyl += struct.pack("<14f", *pt(f[0:3]), *vec(f[3:6]), *vec(f[6:9]), f[9], *vec(f[10:13]), f[13])
        cyl += s.cylinders[k + 0x38:k + fghg.CYLINDER]

    def entries(blob: bytes, f) -> bytes:  # (x, y, z, int count) each
        out = bytearray()
        for k in range(0, len(blob) - len(blob) % 16, 16):
            out += struct.pack("<3f", *f(struct.unpack_from("<3f", blob, k))) + blob[k + 12:k + 16]
        return bytes(out + blob[len(out):])

    def unit(v):
        n = math.sqrt(sum(x * x for x in vec(v)))
        return [x / n for x in vec(v)] if n > 1e-12 else list(v)
    meshes = [(rec, entries(normals, unit), entries(verts, pt)) for rec, normals, verts in s.meshes]
    return bytes(ell), bytes(cyl), meshes


def _shadows_out(g: fghg.Ghg, sk: _Skeleton, info: dict) -> None:
    """The shadow shapes on the joints' new numbers; those of a joint that is gone go, where they stood at rest, to
    the bone nearest them."""
    if sk.identity:
        return
    kept = []
    for s in g.shadows:
        old = s.rec[0xF]
        j = sk.remap(old)
        if j is None:
            w_old = sk.old_worlds[old]
            first = struct.unpack_from("<3f", s.ellipsoids or s.cylinders or (s.meshes[0][2] if s.meshes else
                                                                               bytes(12)))
            centre = [first[0] * w_old[0] + first[1] * w_old[4] + first[2] * w_old[8] + w_old[12],
                      first[0] * w_old[1] + first[1] * w_old[5] + first[2] * w_old[9] + w_old[13],
                      first[0] * w_old[2] + first[1] * w_old[6] + first[2] * w_old[10] + w_old[14]]
            j = _nearest_bone(sk, centre)
            m = fanim.mul(list(w_old), fanim.inverse(list(sk.worlds[j])))
            s.ellipsoids, s.cylinders, s.meshes = _shadow_moved(s, m)
            info["notes"].append(f"the shadow shapes of joint {old} moved to bone {sk.order[j].name}")
        s.rec = s.rec[:0xF] + bytes([j])
        kept.append(s)
    g.shadows = kept


# ------------------------------------------------------------------ export: clips

def _actions() -> dict:
    out = {}
    for act in bpy.data.actions:
        key = act.get(CLIP)
        if key is None:
            m = re.fullmatch(r"\s*(.+?)(\.\d+)?\s*", act.name)
            key = m.group(1).replace("/", "\\").lower() if m else act.name.lower()
        out.setdefault(str(key).lower(), act)
    return out


def _sample(context, arm, act, n: int, sk: _Skeleton, g: fghg.Ghg) -> list:
    """Each frame's joint worlds (game space) as the action poses the bones."""
    bones = fanim.bones_from_ghg(g)
    inv = fanim.inverse_binds(g)
    rest_inv = [b.matrix_local.inverted_safe() for b in sk.order]
    bind = [fanim.inverse(m) for m in inv]
    sc = context.scene
    keep_frame, keep_act = sc.frame_current, arm.animation_data.action if arm.animation_data else None
    arm.animation_data_create()
    arm.animation_data.action = act
    frames = []
    try:
        for f in range(1, n + 1):
            sc.frame_set(f)
            frames.append([fanim.mul(bind[j], C.matrix_to_game(arm.pose.bones[b.name].matrix @ rest_inv[j]))
                           for j, b in enumerate(sk.order)])
    finally:
        arm.animation_data.action = keep_act
        sc.frame_set(keep_frame)
    return frames, bones


def _face_samples(arm, act, n: int, shapes: list[int]) -> list:
    out = []
    for li, ns in enumerate(shapes):
        if not ns:
            out.append(None)
            continue
        layer = []
        for s in range(ns):
            fc = act.fcurves.find(f'["{FACE.format(li, s)}"]')
            layer.append([fc.evaluate(f) for f in range(1, n + 1)] if fc else [0.0] * n)
        out.append(layer)
    return out


def _clips_out(context, game: fchars.Game, ch, arm, g: fghg.Ghg, sk: _Skeleton, same_faces: bool, write, info):
    acts = _actions()
    shapes = [fghg.shapes(g, li) for li in range(len(g.layers))]
    needs: dict = {}
    for need in game.needs(ch):
        needs.setdefault(need.key, {})[need.ext] = need
    for key, files in needs.items():
        act = acts.get(key)
        stored = list(act.get(PRINT, ["", ""])) if act is not None else ["", ""]
        frames = int(act.get(FRAMES, 0)) if act is not None else 0
        for ext, face in ((".ani", False), (".bsa", True)):
            if ext not in files:
                continue
            need = files[ext]
            data = game.archive.read_path(need.path)
            try:
                old_ani = fanim.Ani(data)
                old = old_ani.to_anim(face=face)
            except (fanim.AniError, struct.error, IndexError, KeyError):
                old_ani = old = None
            same_skeleton = sk.same if not face else same_faces
            untouched = act is None or (stored[int(face)] == action_print(act, face) and
                                        _end(act) == frames)
            if same_skeleton and untouched:
                write(need.path, data)
                info["clips_kept"] += 1
                continue
            if old is None:
                write(need.path, data)
                info["notes"].append(f"{need.path}: not a clip this add-on reads; written as on the disc")
                continue
            n = _frame_count(old["time"]) if act is None else _end(act)
            if face:
                samples = _face_samples(arm, act, n, shapes) if act is not None else \
                    [[[0.0] * n for _ in range(ns)] if ns else None for ns in shapes]
                made = fanim.face_anim_from_weights(samples, None)
                out = fanim.write(made, None, face=True)
            else:
                if act is not None:
                    worlds, bones = _sample(context, arm, act, n, sk, g)
                else:
                    bones = fanim.bones_from_ghg(g)
                    worlds = [list(sk.worlds) for _ in range(n)]
                flags = fanim.model_setflags(old)
                setflags = [(flags[int(b[JOINT])] & 0x20 if b.get(JOINT) is not None and int(b[JOINT]) < len(flags)
                             else 0) | (0x10 if b.inherit_scale == "NONE" else 0) for b in sk.order]
                made = fanim.anim_from_worlds(worlds, bones, None, True, setflags)
                out = fanim.write(made, None)
            fanim.Ani(out).to_anim(face=face)
            write(need.path, out)
            (info["clips_made"] if act is not None else info["clips_filled"]).append(need.path)


def _end(act) -> int:
    return max(1, int(round(act.frame_range[1])))


# ------------------------------------------------------------------ export

def character_collection(context) -> bpy.types.Collection | None:
    coll = context.view_layer.active_layer_collection.collection
    while coll is not None:
        if coll.get(C.KIND) == KIND:
            return coll
        coll = next((c for c in bpy.data.collections if coll.name in c.children), None)
    ob = context.active_object
    for c in (ob.users_collection if ob else ()):
        for top in [c] + [p for p in bpy.data.collections if c.name in p.children_recursive]:
            if top.get(C.KIND) == KIND:
                return top
    found = [c for c in bpy.data.collections if c.get(C.KIND) == KIND]
    return found[0] if len(found) == 1 else None


def export_character(context, coll: bpy.types.Collection, out_folder: str, game_folder: str | None = None) -> dict:
    game = fchars.Game(Path(game_folder or coll.get(GAME, "")))
    index = int(coll.get(CHARACTER, -1))
    ch = next((c for c in game.playable() if c.index == index), None)
    if ch is None:
        raise CharacterError(f"character {index} is not in this game's table")
    data = game.archive.read_path(coll.get(MODEL) or ch.model)
    if coll.get(C.SOURCE_HASH) not in (None, C.sha1(data)):
        raise CharacterError(f"{game.folder}: the model there is not the one imported (an export written over "
                             f"it?); choose the game folder it was imported from in the export options")
    old = fghg.read(data)
    g = fghg.read(data)
    arm = next((o for o in coll.all_objects if o.type == "ARMATURE"), None)
    if arm is None:
        raise CharacterError("the collection has no armature")
    info = {"written": [], "textures": [], "added_textures": [], "materials": [], "added_materials": [],
            "rebuilt_parts": [], "dropped_parts": [], "new_meshes": [], "lost_roles": [], "notes": [],
            "missing_materials": set(), "clips_kept": 0, "clips_made": [], "clips_filled": []}
    old_joints = fghg.joints(old)
    sk = _Skeleton(arm, g, info)
    if not sk.same:
        g.joint_slots = _roles(sk.order, [j.name for j in old_joints], old.joint_slots, sk.index, info, "joint")
    _locators_out(coll, arm, g, sk, fghg.locators(old), info)
    mats = sorted({m for o in coll.all_objects if o.type == "MESH" for m in o.data.materials if m is not None},
                  key=lambda m: m.name)
    stem = ch.file
    tid_of = _textures_out(g, mats, info)
    mtl_of = _materials_out(g, stem, mats, tid_of, info)
    _layers_out(coll, arm, g, old, sk, mtl_of, info)
    _shadows_out(g, sk, info)
    model = fghg.write(g)
    back = fghg.read(model)
    if fghg.write(back) != model:
        raise CharacterError("the model does not read back as written: nothing was saved")
    for li in range(len(back.layers)):
        fghg.parts(back, li)
    same_faces = [fghg.shapes(back, li) for li in range(len(back.layers))] == \
        [fghg.shapes(old, li) for li in range(len(old.layers))]
    files: dict[str, bytes] = {}

    def write(path: str, blob: bytes) -> None:
        files[path] = blob

    write(coll.get(MODEL) or ch.model, model)
    if not sk.same:
        # Characters the game plays this one's clips on (Crash's skeleton): clips made for the new joints would
        # not fit their models (the game reads a curve set per joint of the model), so they get this model too.
        for idx, src in fchars.FOLDER_OF.items():
            if src != ch.index:
                continue
            other = next((c for c in game.playable() if c.index == idx), None)
            mine = {n.path for n in game.needs(ch)}
            if other is None or not other.model or not game.archive.find(other.model) or \
                    not any(n.path in mine for n in game.needs(other)):
                continue
            write(other.model, model)
            info["notes"].append(f"{other.name} plays these clips too: {other.model} written as this model "
                                 f"(the new joints would not fit its own)")
    _clips_out(context, game, ch, arm, back, sk, same_faces, write, info)
    root = Path(out_folder)
    for path, blob in files.items():
        target = root.joinpath(*path.split("\\"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blob)
        info["written"].append(str(target))
    info["model_identical"] = model == data
    info["missing_materials"] = sorted(info["missing_materials"])
    return info


def describe(info: dict) -> str:
    out = [f"{len(info['written'])} files written"]
    if info.get("model_identical"):
        out.append("the model as on the disc")
    for key, what in (("rebuilt_parts", "parts rebuilt"), ("new_meshes", "new meshes"),
                      ("dropped_parts", "parts removed"), ("textures", "textures changed"),
                      ("added_textures", "textures added"), ("materials", "materials changed"),
                      ("added_materials", "materials added"), ("clips_made", "clips made from actions"),
                      ("clips_filled", "clips filled in (rest pose or still face)")):
        if info.get(key):
            out.append(f"{len(info[key])} {what}")
    out.append(f"{info.get('clips_kept', 0)} clips as on the disc")
    if info.get("lost_roles"):
        out.append("roles no bone takes: " + ", ".join(info["lost_roles"][:8]))
    if info.get("missing_materials"):
        out.append("materials not from the model, written as material 0: " + ", ".join(info["missing_materials"]))
    out += info.get("notes", [])[:8]
    return "; ".join(out)
