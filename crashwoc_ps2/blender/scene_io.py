"""PS2 scenes (.gsc) into Blender and back.

Import: a collection named after the file with
- one mesh per scene object (shared by all its instances) and one object per instance, where the game places it;
  an object of face-on sprites (planets, glows, snow: they always face the camera) becomes a mesh of small squares,
  one per sprite;
- one Blender material per file material, its texture packed into the .blend and every field of the file's
  material kept as a custom property (`ps2_<field>`, shown in the material's "Crash WoC PS2" panel), its texture
  animation too;
- one curve object per spline;
- on each instance object its special name (`ps2_special`, the name the game and the cutscenes find it by) and, for
  an animated instance, its animation settings (`ps2_anim_*`), shown in the object's "Crash WoC PS2" panel, and its
  animation as an action (one per animation, shared by the instances that play it) keying the object's delta
  location, rotation and scale on every frame, as the game moves it. The game uses only an animated instance's
  translation, so its object stands at that place, without rotation or scale, and the action does the rest.
Vertex colours go to the colour attribute "Col" with the game's full colour (0x80) as 1.0, so colours brighter
than full stay above 1.0.

Export never rebuilds the file from Blender. It reads the original file again and changes only what differs:
- a mesh whose triangles (places, texture coordinates, vertex colours, normals, materials) or sprites differ from
  its scene object replaces that object's geometry (triangles written as the game's own tri-strips);
- an instance object moved, turned, scaled, hidden from render or renamed (`ps2_special`) is written so; one that
  was deleted is taken out of the file; a new object (or a copy of one) becomes a new instance, of a new object
  when its mesh is not from the file;
- a material whose fields changed is written so; a new material (or a copy of one) is added to the file;
- a texture whose pixels were changed is written again in its own format; a new image used by a material is added
  as a new texture;
- texture animations, splines and instance animation settings that changed are written again;
- an instance animation action whose keys changed is fitted again (the fewest Hermite keys within 1e-4 of the
  frames' values, 5e-4 radians for angles) into its animation; a new action, or a copy, becomes a new animation,
  and an object that gets one plays it (a still instance gets a new animation state: playing, repeating).
With nothing changed the original file is written back as it is (packed, as on the disc). Otherwise the scene is
written unpacked, which the game reads as well; it is read back and written again before it is saved, and every
object that was not changed must decode as before, or nothing is written.
"""
from __future__ import annotations

import hashlib
import math
import struct
from array import array
from pathlib import Path

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from ..formats import anim as fanim
from ..formats import geometry as fgeom
from ..formats import scene as fscene
from ..formats import textures as ftex
from ..formats.materials import FIELD, MATERIAL_FIELDS
from . import common as C

ROUND = 4
FULL = 128.0                       # the game's full vertex colour
SPRITES = "crashwoc_sprites"       # mesh: made of the sprites of its scene object
SPLINE = "crashwoc_spline"         # curve object: the spline it was made from
INSTANCES = "crashwoc_instances"   # collection: the instances the import made objects for
FIELD_PREFIX = "ps2_"
TEXANIM = ("ps2_texanim_name", "ps2_texanim_script", "ps2_texanim_frames")
SPECIAL = "ps2_special"
ANIM_KEYS = ("speed", "first", "interval", "start", "flags")  # the action stands for "anim"
ANIM_INDEX = "ps2_anim_index"      # action: the animation (ALIB) it was made from
ANIM_HASH = "ps2_anim_hash"        # action: its curves' hash when imported
DELTA = ("delta_location", "delta_rotation_euler", "delta_scale")


class ExportError(ValueError):
    pass


# ------------------------------------------------------------------ import

def _unit(n) -> tuple:
    length = math.sqrt(sum(x * x for x in n))
    return tuple(x / length for x in n) if length > 1e-12 else (0.0, 0.0, 1.0)


def _triangle_geoms(obj) -> list:
    return [g for g in obj.geoms if g.tris and not g.sprites]


def _sprite_geoms(obj) -> list:
    return [g for g in obj.geoms if g.sprites]


def _mesh(name: str, verts, faces, face_mtl, uvs, cols, mats) -> bpy.types.Mesh:
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    slots = sorted(set(face_mtl))
    for k in slots:
        me.materials.append(mats[k] if 0 <= k < len(mats) else None)
    slot_of = {k: i for i, k in enumerate(slots)}
    me.polygons.foreach_set("material_index", [slot_of[k] for k in face_mtl])
    loop_v = [0] * len(me.loops)
    me.loops.foreach_get("vertex_index", loop_v)
    uv_layer = me.uv_layers.new(name="UVMap")
    uv_layer.data.foreach_set("uv", [x for v in loop_v for x in uvs[v]])
    col = me.color_attributes.new("Col", "FLOAT_COLOR", "CORNER")
    col.data.foreach_set("color", [x for v in loop_v for x in cols[v]])
    return me


def _build_mesh(name: str, geoms: list, mats: list) -> bpy.types.Mesh | None:
    """One Blender mesh from an object's geoms: vertices as the file has them (none merged), triangles turned back
    to Blender's winding, a material slot per file material, UVs, colours, normals."""
    verts, faces, face_mtl, uvs, cols, nrms, nrms_file = [], [], [], [], [], [], []
    for g in geoms:
        base = len(verts)
        n = len(g.verts)
        for v, nw in zip(g.verts, g.normals):
            verts.append(C.point(v[0:3]))
            uvs.append(C.uv(v[3:5]))
            cols.append(tuple(c / FULL for c in v[5:9]))
            nrms.append(C.point(nw))
            nrms_file.append(tuple(nw))
        for a, b, c in g.tris:
            if a == b or b == c or a == c or max(a, b, c) >= n:
                continue
            faces.append((base + a, base + c, base + b))
            face_mtl.append(g.mtl)
    if not faces:
        return None
    me = _mesh(name, verts, faces, face_mtl, uvs, cols, mats)
    me.use_auto_smooth = True
    me.normals_split_custom_set_from_vertices([_unit(n) for n in nrms])
    me.update()
    C.keep_normals(me, nrms_file)
    return me


def _build_sprites(name: str, geoms: list, mats: list) -> bpy.types.Mesh | None:
    """A mesh of sprites: each a small square standing where the sprite is, as large as the game draws it,
    coloured as the sprite."""
    verts, faces, face_mtl, uvs, cols = [], [], [], [], []
    for g in geoms:
        for sp in g.sprites:
            hx, hy = fgeom.sprite_half(sp, g.faceon_type)
            x, y, z = sp[0:3]
            base = len(verts)
            for cx, cy, t in ((-1, -1, (0.0, 1.0)), (1, -1, (1.0, 1.0)), (1, 1, (1.0, 0.0)), (-1, 1, (0.0, 0.0))):
                verts.append(C.point((x + cx * hx, y + cy * hy, z)))
                uvs.append(C.uv(t))
                cols.append(tuple(c / FULL for c in sp[5:9]))
            for a, b, c in ((0, 1, 2), (0, 2, 3)):
                faces.append((base + a, base + c, base + b))
                face_mtl.append(g.mtl)
    if not faces:
        return None
    me = _mesh(name, verts, faces, face_mtl, uvs, cols, mats)
    me[SPRITES] = 1
    me.update()
    return me


def _images(data: bytes, stem: str) -> dict:
    images = {}
    try:
        texs = ftex.textures(data)
    except ftex.TexError:
        return images
    for k, t in enumerate(texs):
        try:
            w, h, rgba = ftex.decode(data, t)
        except (ftex.TexError, ValueError, KeyError, IndexError):
            continue
        img = C.image_from_rgba(f"{stem}_tex_{k}", w, h, rgba)
        img[C.TEXTURE] = k
        images[k] = img
    return images


def _to_prop(value):
    """A value as a Blender custom property, whose whole numbers are signed 32-bit: an unsigned word above that
    is kept as its signed value (written back unsigned)."""
    if isinstance(value, int) and value > 0x7FFFFFFF:
        return value - 0x100000000
    return value


def _frames_text(frames: list) -> str:
    return " ".join(str(f) for f in frames)


def import_scene(context, path: str, textures: bool = True) -> dict:
    path = Path(path)
    data = path.read_bytes()
    sc = fscene.read(data)
    stem = path.stem
    coll = bpy.data.collections.new(path.name)
    context.scene.collection.children.link(coll)
    coll[C.SOURCE] = str(path.resolve())
    coll[C.SOURCE_HASH] = C.sha1(data)
    coll[C.KIND] = "scene"
    images = _images(bytes(sc.d), stem) if textures else {}
    texanims = {a["material"]: a for a in sc.texanims()}
    mats = []
    for i, m in enumerate(sc.materials()):
        blend = m.get("alpha", 0) in (1, 2, 3)
        mat = C.material(f"{stem}_mat_{i}", i, images.get(m.get("tid", -1)), blend)
        if not blend and m.get("atst"):
            mat.blend_method = "CLIP"
        for key, value in m.items():
            mat[FIELD_PREFIX + key] = _to_prop(value)
        a = texanims.get(i)
        if a is not None:
            mat[TEXANIM[0]], mat[TEXANIM[1]], mat[TEXANIM[2]] = a["name"], a["script"], _frames_text(a["frames"])
        mats.append(mat)
    meshes = []
    for oi, obj in enumerate(fscene.geometry(sc)):
        if _sprite_geoms(obj):
            me = _build_sprites(f"{stem}_obj_{oi}", _sprite_geoms(obj), mats)
        else:
            me = _build_mesh(f"{stem}_obj_{oi}", _triangle_geoms(obj), mats)
        if me is not None:
            me[C.OBJECT] = oi
        meshes.append(me)
    specials: dict = {}
    for s in sc.specials():
        specials.setdefault(s["instance"], s["name"])
    anims = {a["inst"]: a for a in sc.inst_anims()}
    library = sc.anim_library()
    actions: dict = {}
    shown = []
    for n, inst in enumerate(sc.instances()):
        obj = inst["objid"]
        me = meshes[obj] if 0 <= obj < len(meshes) else None
        if me is None:
            continue
        ob = bpy.data.objects.new(specials.get(n) or f"{stem}_inst_{n}", me)
        ob[C.INSTANCE] = n
        if n in specials:
            ob[SPECIAL] = specials[n]
        if n in anims:
            for key in ANIM_KEYS:
                ob["ps2_anim_" + key] = anims[n][key]
        act = _instance_action(library, anims.get(n), stem, coll[C.SOURCE], actions)
        if act is not None:  # the game uses only the instance's translation: the action does the rest
            ob.matrix_world = Matrix.Translation(C.matrix_to_blender(inst["mtx"]).translation)
            ob.animation_data_create().action = act
        else:
            ob.matrix_world = C.matrix_to_blender(inst["mtx"])
        if not inst["visible"]:
            ob.hide_render = True
        coll.objects.link(ob)
        shown.append(n)
    coll[INSTANCES] = shown
    for k, s in enumerate(sc.splines()):
        cu = bpy.data.curves.new(s["name"] or f"{stem}_spline_{k}", "CURVE")
        cu.dimensions = "3D"
        if s["points"]:  # a spline of no points stays a curve with no splines
            sp = cu.splines.new("POLY")
            sp.points.add(len(s["points"]) - 1)
            for pt, p in zip(sp.points, s["points"]):
                pt.co = (*C.point(p), 1.0)
        ob = bpy.data.objects.new(s["name"] or f"{stem}_spline_{k}", cu)
        ob[SPLINE] = k
        ob["ps2_spline_name"] = s["name"]
        coll.objects.link(ob)
    return {"objects": sum(m is not None for m in meshes), "instances": len(shown), "textures": len(images),
            "animations": len(actions)}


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


def _instance_action(library: list, a: dict | None, stem: str, source: str, actions: dict):
    """The action of an animated instance's animation (made once, shared by every instance it plays on): its
    delta location, rotation and scale keyed on every frame, as the game moves the instance."""
    if a is None or not 0 <= a["anim"] < len(library) or library[a["anim"]] is None:
        return None
    ix = a["anim"]
    if ix not in actions:
        ani = library[ix]
        n = max(1, int(math.ceil(ani.time - 1e-6)))
        values: list = [[] for _ in range(9)]
        prev = None
        for f in range(1, n + 1):
            loc, rot, scale = C.matrix_to_blender(fscene.anim_matrix(ani, float(f))).decompose()
            prev = rot.to_euler("XYZ", prev) if prev is not None else rot.to_euler("XYZ")
            for k, v in enumerate((*loc, *prev, *scale)):
                values[k].append(v)
        act = bpy.data.actions.new(f"{stem}_anim_{ix}")
        for k in range(9):
            _key(act.fcurves.new(DELTA[k // 3], index=k % 3, action_group="Animation"), values[k])
        act[ANIM_INDEX] = ix
        act[C.SOURCE] = source
        act[ANIM_HASH] = _hash(act.fcurves)
        actions[ix] = act
    return actions[ix]


# ------------------------------------------------------------------ export: geometry

def _f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def _corner_key(p, t, c) -> tuple:
    return (round(p[0], ROUND), round(p[1], ROUND), round(p[2], ROUND), round(t[0], ROUND), round(t[1], ROUND),
            *c)


def _as_blender_keeps(t) -> tuple:
    """A texture coordinate as it comes back from Blender (32-bit floats, v turned upside down)."""
    return (_f32(t[0]), 1.0 - _f32(1.0 - t[1]))


def _colour(x: float) -> int:
    return max(0, min(255, int(round(x * FULL))))


def _original_triangles(geoms: list) -> tuple[list, dict]:
    """The object's triangles as sorted corner keys with their material, and per corner key the normals."""
    tris, normals = [], {}
    for g in geoms:
        n = len(g.verts)
        for a, b, c in g.tris:
            if a == b or b == c or a == c or max(a, b, c) >= n:
                continue
            corners = []
            for i in (a, b, c):
                v = g.verts[i]
                key = _corner_key(v[0:3], _as_blender_keeps(v[3:5]), tuple(_colour(_f32(x / FULL)) for x in v[5:9]))
                normals.setdefault((g.mtl, key), []).append(tuple(g.normals[i]))
                corners.append(key)
            tris.append((g.mtl, tuple(sorted(corners))))
    tris.sort()
    return tris, normals


class _Corners:
    """A Blender mesh's triangles in the game's terms: per triangle the file material and three corners
    (place, uv, colour 0..255 with 0x80 full, normal)."""

    def __init__(self, me: bpy.types.Mesh, mat_index: dict):
        me.calc_loop_triangles()
        me.calc_normals_split()
        n = len(me.loops)
        loop_v = [0] * n
        me.loops.foreach_get("vertex_index", loop_v)
        co = [0.0] * (len(me.vertices) * 3)
        me.vertices.foreach_get("co", co)
        lnor = C.loop_normals(me, loop_v)
        uv = [0.0] * (n * 2)
        if me.uv_layers.active:
            me.uv_layers.active.data.foreach_get("uv", uv)
        col = [1.0] * (n * 4)
        attr = me.color_attributes.get("Col")
        if attr is not None and attr.domain == "CORNER" and len(attr.data) == n:
            attr.data.foreach_get("color", col)
        elif attr is not None and attr.domain == "POINT":
            vc = [1.0] * (len(me.vertices) * 4)
            attr.data.foreach_get("color", vc)
            col = [vc[loop_v[k] * 4 + j] for k in range(n) for j in range(4)]
        slot_mtl = [mat_index.get(mat.name, 0) if mat is not None else 0 for mat in me.materials]
        self.tris = []
        for lt in me.loop_triangles:
            mtl = slot_mtl[lt.material_index] if lt.material_index < len(slot_mtl) else 0
            corners = []
            for k in lt.loops:
                v = loop_v[k]
                p = (co[v * 3], co[v * 3 + 2], co[v * 3 + 1])              # back to the game's axes
                t = (uv[k * 2], 1.0 - uv[k * 2 + 1])
                c = tuple(_colour(x) for x in col[k * 4:k * 4 + 4])
                corners.append((p, t, c, lnor[k]))
            self.tris.append((mtl, (corners[0], corners[2], corners[1])))  # Blender's winding back to the game's

    def keyed(self) -> list:
        return sorted((mtl, tuple(sorted(_corner_key(p, t, c) for p, t, c, _ in cs))) for mtl, cs in self.tris)

    def normals_match(self, normals: dict) -> bool:
        """Whether every corner's normal is the file's (an untouched normal comes back as the file's own value)."""
        for mtl, cs in self.tris:
            for p, t, c, nr in cs:
                got = normals.get((mtl, _corner_key(p, t, c)))
                if not got or not any(C.near(nr, o, 1e-6) for o in got):
                    return False
        return True

    def parts(self) -> list:
        """The triangles as the game's parts, one per material (vertices shared where everything matches)."""
        parts: dict = {}
        for mtl, cs in self.tris:
            part = parts.setdefault(mtl, fgeom.Part(mtl))
            ids = [part.vertex((*p, *t, *c, *nr)) for p, t, c, nr in cs]
            if len(set(ids)) == 3:
                part.tris.append(tuple(ids))
        return [p for _, p in sorted(parts.items()) if p.tris]


def _sprite_set(geoms: list) -> list:
    return sorted((g.mtl, g.faceon_type, tuple(sp)) for g in geoms for sp in g.sprites)


def _geom_values(obj) -> list:
    return [(g.mtl, g.verts, g.normals, g.tris, g.sprites, g.uvrow) for g in obj.geoms]


# ------------------------------------------------------------------ export: instances

def _close(a, b) -> bool:
    # Blender keeps the rotation as Euler angles: near gimbal lock they come back about 1e-4 off.
    return all(abs(x - y) <= 1e-3 * max(1.0, abs(y)) for x, y in zip(a, b))


def _same_place(world, game: list) -> bool:
    """Whether an object still stands where the instance's matrix puts it. Blender keeps an object's place as
    location, rotation and scale, so a matrix with shear comes back as the nearest of those: that counts as the
    same place too (and the file keeps its own matrix)."""
    if _close(C.matrix_to_game(world), game):
        return True
    loc, rot, scale = C.matrix_to_blender(game).decompose()
    return _close(C.matrix_to_game(world), C.matrix_to_game(Matrix.LocRotScale(loc, rot, scale)))


def _claims(items, prop: str, name_of) -> dict:
    """Which Blender datablock speaks for each file index: of those carrying the index, the one still named as
    the import named it, else the first by name. The others are copies."""
    by_index: dict = {}
    for it in sorted(items, key=lambda x: x.name):
        if prop in it:
            by_index.setdefault(int(it[prop]), []).append(it)
    out = {}
    for n, its in by_index.items():
        named = [it for it in its if it.name == name_of(n)]
        out[n] = (named or its)[0]
    return out


# ------------------------------------------------------------------ export: materials and textures

def _same_value(a, b) -> bool:
    if isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same_value(x, y) for x, y in zip(a, b))
    if isinstance(b, float):
        return _f32(float(a)) == _f32(b) or (a != a and b != b)
    return int(a) == int(b)


def _image_of(mat) -> bpy.types.Image | None:
    if mat is None or not mat.use_nodes:
        return None
    for node in mat.node_tree.nodes:
        if node.type == "TEX_IMAGE" and node.image is not None:
            return node.image
    return None


def _textures(sc, mats: list, info: dict) -> dict:
    """Painted textures written again in their own format, new images added as new textures. Image name ->
    texture number."""
    tid_of: dict = {}
    images = {img.name: img for img in (_image_of(m) for m in mats) if img is not None}
    count = sc.texture_count()
    for name, img in sorted(images.items()):
        if C.TEXTURE not in img or not 0 <= int(img[C.TEXTURE]) < count:
            continue
        k = int(img[C.TEXTURE])
        tid_of[name] = k
        texs = sc.textures()
        try:
            ow, oh, orgba = ftex.decode(bytes(sc.d), texs[k])
        except (ftex.TexError, ValueError, KeyError, IndexError):
            continue
        w, h, rgba = C.rgba_from_image(img)
        if (w, h) == (ow, oh) and _same_pixels(rgba, orgba):
            continue
        try:
            sc.replace_texture(k, w, h, rgba, fmt="keep")
        except ftex.TexError as e:
            raise ExportError(f"texture {k}: {e}") from e
        info["textures"].append(k)
    for name, img in sorted(images.items()):
        if name in tid_of:
            continue
        w, h, rgba = C.rgba_from_image(img)
        if w * h == 0:
            continue
        try:
            tid_of[name] = sc.add_texture(w, h, rgba, mips=False, fmt="best")
        except ftex.TexError as e:
            raise ExportError(f"image {name}: {e}") from e
        info["added_textures"].append(tid_of[name])
    return tid_of


def _wanted_fields(mat, tid_of: dict) -> dict:
    """The material's fields as the Blender material holds them (its custom properties), the texture from its
    image node."""
    out = {}
    for key, _ in MATERIAL_FIELDS:
        if FIELD_PREFIX + key in mat:
            v = mat[FIELD_PREFIX + key]
            v = list(v) if hasattr(v, "__len__") and not isinstance(v, str) else v
            if FIELD[key][0] == "u32" and isinstance(v, int):
                v &= 0xFFFFFFFF
            out[key] = v
    img = _image_of(mat)
    if img is not None and img.name in tid_of:
        out["tid"] = tid_of[img.name]
    return out


def _materials(sc, stem: str, mats: list, tid_of: dict, info: dict) -> dict:
    """Blender material name -> file material: the file's materials with their changed fields written, new ones
    (and copies) added as copies of the material they came from (else of material 0)."""
    file_mats = sc.materials()
    canon = _claims(mats, C.MATERIAL, lambda n: f"{stem}_mat_{n}")
    index = {}
    for n, mat in sorted(canon.items()):
        if not 0 <= n < len(file_mats):
            continue
        index[mat.name] = n
        want = _wanted_fields(mat, tid_of)
        diff = {k: v for k, v in want.items() if not _same_value(v, file_mats[n][k])}
        if diff:
            _set_material(sc, n, diff, mat.name)
            info["materials"].append(n)
    for mat in sorted(mats, key=lambda m: m.name):
        if mat.name in index:
            continue
        base = int(mat[C.MATERIAL]) if C.MATERIAL in mat and 0 <= int(mat[C.MATERIAL]) < len(file_mats) else 0
        if not file_mats:
            raise ExportError("the scene has no material to copy")
        n = sc.add_material(base)
        want = _wanted_fields(mat, tid_of)
        diff = {k: v for k, v in want.items() if not _same_value(v, file_mats[base][k])}
        if diff:
            _set_material(sc, n, diff, mat.name)
        index[mat.name] = n
        info["added_materials"].append(n)
    return index


def _set_material(sc, n: int, values: dict, name: str) -> None:
    try:
        sc.set_material(n, **values)
    except (fscene.SceneError, struct.error, TypeError, ValueError) as e:
        raise ExportError(f"material {name}: {e}") from e


def _texanims(sc, mats: list, index: dict, info: dict) -> None:
    """Texture animations as the materials hold them (name, script, frames: texture numbers)."""
    old = sc.texanims()
    by_mtl = {}
    for mat in mats:
        if mat.name not in index:
            continue
        frames = str(mat.get(TEXANIM[2], "")).replace(",", " ").split()
        if not frames:
            continue
        try:
            frames = [int(f) for f in frames]
        except ValueError as e:
            raise ExportError(f"material {mat.name}: texture animation frames must be texture numbers") from e
        by_mtl[index[mat.name]] = {"name": str(mat.get(TEXANIM[0], "")), "script": str(mat.get(TEXANIM[1], "")),
                                   "material": index[mat.name], "frames": frames}
    kept = {a["material"] for a in old}
    for a in old:  # a material that is not in Blender any more keeps its animation
        if a["material"] not in index.values():
            by_mtl.setdefault(a["material"], a)
    new = [by_mtl[a["material"]] for a in old if a["material"] in by_mtl]
    new += [a for m, a in sorted(by_mtl.items()) if m not in kept]
    if new != old:
        sc.set_texanims(new)
        info["texanims"] = True


def _splines(sc, coll, info: dict) -> None:
    old = sc.splines()
    obs = [o for o in coll.all_objects if o.type == "CURVE"]
    canon = _claims(obs, SPLINE, lambda k: old[k]["name"] if 0 <= k < len(old) else "")
    new = []
    for k in range(len(old)):
        ob = canon.get(k)
        if ob is not None:
            new.append(_spline_of(ob, old[k]["name"]))
    canon_ids = {id(o) for o in canon.values()}
    for ob in sorted(obs, key=lambda o: o.name):
        if id(ob) not in canon_ids:
            new.append(_spline_of(ob, ob.name))
    same = len(new) == len(old) and all(
        a["name"] == b["name"] and len(a["points"]) == len(b["points"]) and
        all(_close(p, q) for p, q in zip(a["points"], b["points"])) for a, b in zip(new, old))
    if not same:
        sc.set_splines(new)
        info["splines"] = True


def _spline_of(ob, fallback: str) -> dict:
    pts = []
    for sp in ob.data.splines:
        for pt in (sp.points if sp.type in ("POLY", "NURBS") else sp.bezier_points):
            v = ob.matrix_world @ Vector(pt.co[:3])
            pts.append([v.x, v.z, v.y])
    return {"name": str(ob.get("ps2_spline_name", fallback)), "points": pts}


def _same_pixels(a: bytes, b: bytes) -> bool:
    """Equal within one step (Blender keeps pixels as floats)."""
    return len(a) == len(b) and all(abs(x - y) <= 1 for x, y in zip(a, b))


# ------------------------------------------------------------------ export: instance animations

def _action(ob):
    """The object's action when it moves it by its delta transforms (an instance animation), else None."""
    ad = ob.animation_data
    act = ad.action if ad else None
    if act is None or not any(fc.data_path in DELTA for fc in act.fcurves):
        return None
    return act


def _placement(ob) -> Matrix:
    """Where an object stands without its delta transforms (an animated instance's own place)."""
    if ob.rotation_mode == "QUATERNION":
        rot = ob.rotation_quaternion
    elif ob.rotation_mode == "AXIS_ANGLE":
        rot = Quaternion(ob.rotation_axis_angle[1:], ob.rotation_axis_angle[0])
    else:
        rot = ob.rotation_euler
    m = Matrix.LocRotScale(ob.location, rot, ob.scale)
    if ob.parent is not None:
        m = ob.parent.matrix_world @ ob.matrix_parent_inverse @ m
    return m


def _anim_from_action(act, old: dict | None) -> dict:
    """An anim dict from an action's delta transforms on frames 1..its last: node 0's channels as the game
    builds the matrix (fscene.anim_matrix backwards), each fitted with the fewest keys within fanim.TOLERANCE.
    old: the animation's anim dict it replaces (its setflags and, at the same length, its time are kept)."""
    n = max(1, int(round(act.frame_range[1])))
    fcs = {(fc.data_path, fc.array_index): fc for fc in act.fcurves if not fc.mute}

    def at(path: str, i: int, f: int, default: float) -> float:
        fc = fcs.get((path, i))
        return fc.evaluate(f) if fc is not None else default

    values: list = [[] for _ in range(9)]
    prev = None
    for f in range(1, n + 1):
        b = Matrix.LocRotScale(Vector([at(DELTA[0], i, f, 0.0) for i in range(3)]),
                               Euler([at(DELTA[1], i, f, 0.0) for i in range(3)], "XYZ"),
                               Vector([at(DELTA[2], i, f, 1.0) for i in range(3)]))
        local = fanim.mirror(C.matrix_to_game(b))
        scale, rot = fanim.scale_rotation(fanim.part3(local))
        prev = fanim.euler_near(rot, prev)
        for k, v in enumerate(local[12:15] + prev + scale):
            values[k].append(v)
    curves = [{"channel": fscene.ANIM_CHANNELS[k], **fanim.fit(values[k], fanim.TOLERANCE["trs"[k // 3]])}
              for k in range(9)]
    old_node = old["nodes"][0] if old and old["nodes"] else None
    sf = int(old_node["setflags"] or 0) if old_node else 0
    if any(fanim.keyed(c) or abs(c["value"]) > fanim.TOLERANCE["r"] for c in curves[3:6]):
        sf |= 1
    if any(fanim.keyed(c) or abs(c["value"] - 1.0) > fanim.TOLERANCE["s"] for c in curves[6:9]):
        sf |= 8
    same_length = old is not None and max(1, int(math.ceil(fanim.unf32(old["time"]) - 1e-6))) == n
    return {"time": float(old["time"]) if same_length else float(n), "nchunks": 1, "ncurves": 9,
            "nodes": [{"setflags": sf, "curves": curves}]}


def _anim_entries(sc, stem: str, source: str, objs: list, info: dict) -> dict:
    """The animation of each instance animation action (by action name): an action imported from this file that
    is unchanged keeps its animation; changed, it is written again into it; a new action (or a copy of one)
    becomes a new animation."""
    library = sc.anim_library()
    acts = list({a.name: a for a in (_action(o) for o in objs) if a is not None}.values())
    mine = [a for a in acts if a.get(C.SOURCE) == source and ANIM_INDEX in a]
    claimed = {id(a): n for n, a in _claims(mine, ANIM_INDEX, lambda n: f"{stem}_anim_{n}").items()
               if 0 <= n < len(library) and library[n] is not None}
    out = {}
    for act in sorted(acts, key=lambda a: a.name):
        ix = claimed.get(id(act))
        if ix is not None and act.get(ANIM_HASH) == _hash(act.fcurves):
            out[act.name] = ix
            continue
        try:
            anim = _anim_from_action(act, sc.anim_curves(ix) if ix is not None else None)
            out[act.name] = sc.set_anim_curves(ix, anim)
        except (fscene.SceneError, fanim.AniError) as e:
            raise ExportError(f"action {act.name}: {e}") from e
        info["animations"].append(out[act.name])
    return out


def _play(sc, n: int, ob, entries: dict, info: dict) -> None:
    """Instance n played by its object's action's animation (a new animation state if it had none)."""
    act = _action(ob)
    if act is None:
        return
    ix = entries[act.name]
    animated = sc.animated()
    if n in animated and sc.inst_anims()[animated.index(n)]["anim"] == ix:
        return
    sc.animate_instance(n, ix)
    info["instance_settings"].append(n)


# ------------------------------------------------------------------ export

def export_scene(coll: bpy.types.Collection, out_path: str, original: str | None = None) -> dict:
    src = Path(original or coll.get(C.SOURCE, ""))
    if not src.is_file():
        raise ExportError(f"the original file was not found: {src} (choose it in the export options)")
    data = src.read_bytes()
    sc = fscene.read(data)
    start = bytes(sc.d)
    stem = src.stem
    info = {"objects": [], "moved": [], "added_objects": [], "added_instances": [], "deleted_instances": [],
            "textures": [], "added_textures": [], "materials": [], "added_materials": [], "texanims": False,
            "splines": False, "instance_settings": [], "animations": [],
            "source_changed": coll.get(C.SOURCE_HASH) not in (None, C.sha1(data))}
    objs = fscene.geometry(sc)
    library = sc.anim_library()
    obs = [o for o in coll.all_objects if o.type == "MESH"]
    mesh_list = list({o.data.name: o.data for o in obs}.values())
    mats = list({m.name: m for me in mesh_list for m in me.materials if m is not None}.values())
    tid_of = _textures(sc, mats, info)
    mat_index = _materials(sc, stem, mats, tid_of, info)
    _texanims(sc, mats, mat_index, info)

    canon_mesh = _claims(mesh_list, C.OBJECT, lambda n: f"{stem}_obj_{n}")
    mesh_obj: dict = {}
    for n, me in sorted(canon_mesh.items()):
        if not 0 <= n < len(objs):
            continue
        mesh_obj[me.name] = n
        corners = _Corners(me, mat_index)
        if _sprite_geoms(objs[n]):
            parts = fgeom.to_sprites(corners.parts(), objs[n].geoms)
            if _sprite_set([p for p in parts]) == _sprite_set(objs[n].geoms):
                continue
            if not any(p.sprites for p in parts):
                raise ExportError(f"{me.name}: a sprite object cannot be left without sprites; delete its "
                                  "instances instead")
        else:
            old = _triangle_geoms(objs[n])
            tris, normals = _original_triangles(old)
            if corners.keyed() == tris and corners.normals_match(normals):
                continue
            parts = corners.parts()
            if not parts:
                raise ExportError(f"{me.name}: an object of the scene cannot be left without triangles; "
                                  "delete its instances instead")
            fgeom.keep_old(parts, objs[n].geoms)
        try:
            fscene.set_object(sc, n, parts)
        except (fscene.SceneError, fgeom.GeomError) as e:
            raise ExportError(f"{me.name}: {e}") from e
        info["objects"].append(n)
    for me in sorted(mesh_list, key=lambda m: m.name):  # meshes not from the file, or copies of one: new objects
        if me.name in mesh_obj:
            continue
        if me.get(SPRITES):
            raise ExportError(f"{me.name}: a copy of a sprite object cannot become a new object; use a linked "
                              "duplicate (Alt+D) for a new instance of the same sprites")
        parts = _Corners(me, mat_index).parts()
        if not parts:
            continue
        try:
            objid, _ = fscene.add_object(sc, parts)
        except (fscene.SceneError, fgeom.GeomError) as e:
            raise ExportError(f"{me.name}: {e}") from e
        mesh_obj[me.name] = objid
        info["added_objects"].append(objid)

    insts = sc.instances()
    specials = {}
    for s in sc.specials():
        specials.setdefault(s["instance"], s["name"])
    canon_inst = _claims(obs, C.INSTANCE, lambda n: specials.get(n) or f"{stem}_inst_{n}")
    canon_ids = {id(o) for o in canon_inst.values()}
    entries = _anim_entries(sc, stem, str(src.resolve()), obs, info)
    for n, ob in sorted(canon_inst.items()):
        if not 0 <= n < len(insts) or ob.data.name not in mesh_obj:
            continue
        inst = insts[n]
        obj = mesh_obj[ob.data.name]
        if _action(ob) is not None:
            # Animated: the game uses only the instance's translation; the matrix keeps its own rotation.
            m = list(inst["mtx"])
            m[12:15] = C.matrix_to_game(_placement(ob))[12:15]
            moved = not _close(m, inst["mtx"])
        else:
            m = C.matrix_to_game(ob.matrix_world)
            moved = not _same_place(ob.matrix_world, inst["mtx"])
        if obj != inst["objid"] or moved:
            if obj != inst["objid"]:
                struct.pack_into("<i", sc.d, inst["at"] + 0x40, obj)
            sc.set_instance(n, mtx=m)
            info["moved"].append(n)
        if (not ob.hide_render) != inst["visible"]:
            sc.set_instance(n, visible=not ob.hide_render)
            info["moved"].append(n)
        _special(sc, n, ob, info)
    anims = {a["inst"]: k for k, a in enumerate(sc.inst_anims())}
    for n, ob in sorted(canon_inst.items()):
        k = anims.get(n)
        if k is None:
            continue
        a = sc.inst_anims()[k]
        for key in ANIM_KEYS:
            prop = "ps2_anim_" + key
            if prop in ob and not _same_value(ob[prop], a[key]):
                sc.set_inst_anim(k, key, ob[prop])
                info["instance_settings"].append(n)
    for n, ob in sorted(canon_inst.items()):
        if 0 <= n < len(insts) and ob.data.name in mesh_obj:
            _play(sc, n, ob, entries, info)
    for ob in sorted(obs, key=lambda o: o.name):
        if id(ob) in canon_ids or ob.data.name not in mesh_obj:
            continue
        src_n = int(ob[C.INSTANCE]) if C.INSTANCE in ob and 0 <= int(ob[C.INSTANCE]) < len(insts) else None
        n = sc.add_instance(mesh_obj[ob.data.name], C.matrix_to_game(_placement(ob)), copy_of=src_n)
        if src_n is not None and mesh_obj[ob.data.name] != insts[src_n]["objid"]:
            struct.pack_into("<i", sc.d, sc.instances()[n]["at"] + 0x40, mesh_obj[ob.data.name])
        if ob.hide_render:
            sc.set_instance(n, visible=False)
        _play(sc, n, ob, entries, info)
        name = str(ob.get(SPECIAL, "")).strip()
        if name and name not in {s["name"] for s in sc.specials()}:  # a copy does not take its source's name
            sc.add_special(n, name)
        info["added_instances"].append(n)
    _splines(sc, coll, info)
    imported = set(int(n) for n in coll.get(INSTANCES, ()))
    for n in sorted(imported - set(canon_inst), reverse=True):
        if 0 <= n < len(insts):
            sc.delete_instance(n)
            info["deleted_instances"].append(n)

    changed = bytes(sc.d) != start
    out = sc.pack() if changed else data
    if changed:
        _check(out, objs, library, info)
    Path(out_path).write_bytes(out)
    if Path(out_path).resolve() == src.resolve():
        coll[C.SOURCE_HASH] = C.sha1(out)
    info["identical"] = out == data
    return info


def _special(sc, n: int, ob, info: dict) -> None:
    """The instance's special name as the object's ps2_special says: added, renamed or taken away."""
    want = str(ob.get(SPECIAL, "")).strip()
    mine = [k for k, s in enumerate(sc.specials()) if s["instance"] == n]
    if mine:
        k = mine[0]
        if not want:
            sc.remove_special(k)
        elif sc.specials()[k]["name"] != want:
            sc.rename_special(k, want)
        else:
            return
    elif want:
        sc.add_special(n, want)
    else:
        return
    info["moved"].append(n)


def _check(out: bytes, objs: list, library: list, info: dict) -> None:
    """The written scene reads back, writes again the same, and every object not changed decodes as before, every
    animation not changed gives the same values."""
    again = fscene.read(out)
    if again.pack() != out:
        raise ExportError("the written scene does not read back identically: nothing was saved")
    new = fscene.geometry(again)
    for n, obj in enumerate(objs):
        if n in info["objects"]:
            continue
        if n >= len(new) or _geom_values(new[n]) != _geom_values(obj):
            raise ExportError(f"object {n} would change without being edited: nothing was saved")
    if not info["animations"]:
        return
    new_lib = again.anim_library()
    for n, a in enumerate(library):
        if a is not None and n not in info["animations"] and \
                (n >= len(new_lib) or new_lib[n] is None or not fanim.same_values(a, new_lib[n])):
            raise ExportError(f"animation {n} would change without being edited: nothing was saved")


def describe(info: dict) -> str:
    parts = []
    for key, label in (("objects", "objects changed"), ("moved", "instances changed"),
                       ("added_objects", "objects added"), ("added_instances", "instances added"),
                       ("deleted_instances", "instances deleted"), ("materials", "materials changed"),
                       ("added_materials", "materials added"), ("textures", "textures changed"),
                       ("added_textures", "textures added"), ("instance_settings", "instance animations changed"),
                       ("animations", "animation curves written")):
        if info.get(key):
            parts.append(f"{len(set(info[key]))} {label}")
    if info.get("texanims"):
        parts.append("texture animations changed")
    if info.get("splines"):
        parts.append("splines changed")
    text = ", ".join(parts) if parts else "no changes (the file is identical to the original)"
    if info.get("source_changed"):
        text += "; note: the original file changed since it was imported"
    return text
