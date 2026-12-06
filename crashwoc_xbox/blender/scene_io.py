"""Xbox scenes (.nux, .nus) into Blender and back.

Import: a collection named after the file with
- one mesh per scene object (shared by all its instances) and one object per instance, where the game places it;
  an object of face-on sprites (glows, leaves, snow: they always face the camera) becomes a mesh of small squares,
  one per sprite, as wide and tall as the sprite;
- one Blender material per file material, its texture packed into the .blend and every field of the file's
  material kept as a custom property (`xbox_<field>`, shown in the material's "Crash WoC Xbox" panel), its texture
  animation too;
- one curve object per spline;
- on each instance object its special name (`xbox_special`, the name the game and the cutscenes find it by) and,
  for an animated instance, its animation settings (`xbox_anim_*`), shown in the object's "Crash WoC Xbox" panel,
  and its animation as an action (one per animation, shared by the instances that play it) keying the object's
  delta location, rotation and scale on every frame, as the game moves it. The game uses only an animated
  instance's translation, so its object stands at that place, without rotation or scale, and the action does the
  rest.
  An instance the game does not draw (flags bit 0 clear) is hidden in renders.

Export never rebuilds the file from Blender. It reads the original file again and changes only what differs:
- a mesh whose triangles (places, texture coordinates, vertex colours, normals, materials) or sprites differ from
  its scene object replaces that object's geometry;
- an instance object moved, turned, scaled, hidden or shown in renders, or renamed (`xbox_special`) is written so;
  one that was deleted is taken out of the file; a new object (or a copy of one) becomes a new instance, of a new
  object when its mesh is not from the file;
- a material whose fields changed is written so; a new material (or a copy of one) is added to the file;
- a texture whose pixels were changed is encoded again in its own format; a new image used by a material is added
  as a new texture;
- texture animations, splines and instance animation settings that changed are written again;
- an instance animation action whose keys changed is fitted again (the fewest Hermite keys within 1e-4 of the
  frames' values, 5e-4 radians for angles) into its animation; a new action, or a copy, becomes a new animation,
  and an object that gets one plays it (a still instance gets a new animation state: playing, repeating).
Everything else is copied from the original byte for byte. The result is read back and written again before it is
saved, and every object that was not changed must read back as before; otherwise nothing is written.
"""
from __future__ import annotations

import math
import struct
from pathlib import Path

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from ..formats import anim as fanim
from ..formats import scene as fscene
from ..formats import textures as ftex
from . import common as C
from .anim_io import _hash, _key

ROUND = 4
SPRITES = "crashwoc_sprites"       # mesh: made of the sprites of its scene object
SPLINE = "crashwoc_spline"         # curve object: the spline it was made from
INSTANCES = "crashwoc_instances"   # collection: the instances the import made objects for
FIELD_PREFIX = "xbox_"
TEXANIM = ("xbox_texanim_name", "xbox_texanim_script", "xbox_texanim_frames")
SPECIAL = "xbox_special"
SPLINE_NAME = "xbox_spline_name"
ANIM_PREFIX = "xbox_anim_"
ANIM_KEYS = tuple(k for k in fscene.INST_ANIM_KEYS if k != "anim")  # the action stands for "anim"
ANIM_INDEX = "xbox_anim_index"     # action: the ALIB entry (animation library) it was made from
ANIM_HASH = "xbox_anim_hash"       # action: its curves' hash when imported
DELTA = ("delta_location", "delta_rotation_euler", "delta_scale")
SPRITE_UV = ((-1, -1, (0.0, 1.0)), (1, -1, (1.0, 1.0)), (1, 1, (1.0, 0.0)), (-1, 1, (0.0, 0.0)))


class ExportError(ValueError):
    pass


# ------------------------------------------------------------------ import

def _unit(n) -> tuple:
    length = math.sqrt(sum(x * x for x in n))
    return tuple(x / length for x in n) if length > 1e-12 else (0.0, 0.0, 1.0)


def _colour(c: int) -> tuple:
    """0xAARRGGBB as r, g, b, a (1.0 full)."""
    return ((c >> 16) & 255) / 255.0, ((c >> 8) & 255) / 255.0, (c & 255) / 255.0, ((c >> 24) & 255) / 255.0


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


def _build_mesh(name: str, views: list, mats: list) -> bpy.types.Mesh | None:
    """One Blender mesh from an object's meshes (scene.geometry): vertices as the file has them (none merged),
    triangles turned back to Blender's winding, a material slot per file material, UVs, colours, normals."""
    verts, faces, face_mtl, uvs, cols, nrms, nrms_file = [], [], [], [], [], [], []
    for m in views:
        base = len(verts)
        verts += [C.point(p) for p in m["positions"]]
        uvs += [C.uv(t) for t in m["uvs"]]
        cols += [tuple(c / 255.0 for c in col) for col in m["colours"]]
        nrms += [C.point(n) for n in m["normals"]]
        nrms_file += [tuple(n) for n in m["normals"]]
        for a, b, c in m["triangles"]:
            if a == b or b == c or a == c:
                continue
            faces.append((base + a, base + c, base + b))
            face_mtl.append(m["material"])
    if not faces:
        return None
    me = _mesh(name, verts, faces, face_mtl, uvs, cols, mats)
    me.use_auto_smooth = True
    me.normals_split_custom_set_from_vertices([_unit(n) for n in nrms])
    me.update()
    C.keep_normals(me, nrms_file)
    return me


def _build_sprites(name: str, sets: list, mats: list) -> bpy.types.Mesh | None:
    """A mesh of sprites: each a square of its own four vertices standing where the sprite is (in the game's x/y
    plane), as wide and tall as twice its width and height, coloured as the sprite."""
    verts, faces, face_mtl, uvs, cols = [], [], [], [], []
    for s in sets:
        for f in s["faceons"]:
            x, y, z = f["point"]
            hx, hy = abs(f["width"]), abs(f["height"])
            base = len(verts)
            for cx, cy, t in SPRITE_UV:
                verts.append(C.point((x + cx * hx, y + cy * hy, z)))
                uvs.append(C.uv(t))
                cols.append(_colour(f["colour"]))
            for a, b, c in ((0, 1, 2), (0, 2, 3)):
                faces.append((base + a, base + c, base + b))
                face_mtl.append(s["material"])
    if not faces:
        return None
    me = _mesh(name, verts, faces, face_mtl, uvs, cols, mats)
    me[SPRITES] = 1
    me.update()
    return me


def _to_prop(value):
    """A value as a Blender custom property, whose whole numbers are signed 32-bit: an unsigned word above that
    is kept as its signed value (written back unsigned)."""
    if isinstance(value, int) and value > 0x7FFFFFFF:
        return value - 0x100000000
    return value


def _frames_text(frames: list) -> str:
    return " ".join(str(f) for f in frames)


def _images(data: bytes, stem: str) -> dict:
    images = {}
    try:
        sets = ftex.texsets(data)
    except ftex.TexError:
        sets = []
    for k, t in enumerate(sets[0].textures if sets else []):
        try:
            w, h, rgba = ftex.decode(t)
        except (ftex.TexError, ValueError, KeyError, IndexError):
            continue
        img = C.image_from_rgba(f"{stem}_tex_{k}", w, h, rgba)
        img[C.TEXTURE] = k
        images[k] = img
    return images


def import_scene(context, path: str, textures: bool = True) -> dict:
    path = Path(path)
    data = path.read_bytes()
    doc = fscene.read(data)
    stem = path.stem
    coll = bpy.data.collections.new(path.name)
    context.scene.collection.children.link(coll)
    coll[C.SOURCE] = str(path.resolve())
    coll[C.SOURCE_HASH] = C.sha1(data)
    coll[C.KIND] = "scene"
    images = _images(data, stem) if textures else {}
    texanims = {a["material"]: a for a in fscene.texanims(doc)}
    mats = []
    for i, m in enumerate(doc["materials"]):
        blend = m.get("alpha", 0) in (1, 2, 3)
        mat = C.material(f"{stem}_mat_{i}", i, images.get(m.get("texture", -1)), blend)
        if not blend and m.get("atst"):
            mat.blend_method = "CLIP"
        for key in fscene.MATERIAL_KEYS:
            mat[FIELD_PREFIX + key] = _to_prop(m[key])
        a = texanims.get(i)
        if a is not None:
            mat[TEXANIM[0]], mat[TEXANIM[1]], mat[TEXANIM[2]] = a["name"], a["script"], _frames_text(a["frames"])
        mats.append(mat)
    meshes = []
    for oi, view in enumerate(fscene.geometry(doc)):
        if view["sprites"] and not view["meshes"]:
            me = _build_sprites(f"{stem}_obj_{oi}", view["sprites"], mats)
        else:
            me = _build_mesh(f"{stem}_obj_{oi}", view["meshes"], mats)
        if me is not None:
            me[C.OBJECT] = oi
        meshes.append(me)
    specials: dict = {}
    for s in doc.get("specials") or ():
        specials.setdefault(s["instance"], s["name"])
    anims = {a["inst"]: a for a in fscene.inst_anims(doc)}
    actions: dict = {}
    shown = []
    for n, inst in enumerate(doc["instances"]):
        obj = inst["object"]
        me = meshes[obj] if 0 <= obj < len(meshes) else None
        if me is None:
            continue
        ob = bpy.data.objects.new(specials.get(n) or f"{stem}_inst_{n}", me)
        ob[C.INSTANCE] = n
        if n in specials:
            ob[SPECIAL] = specials[n]
        if n in anims:
            for key in ANIM_KEYS:
                ob[ANIM_PREFIX + key] = _to_prop(anims[n][key])
        act = _instance_action(doc, inst, stem, coll[C.SOURCE], actions)
        if act is not None:  # the game uses only the instance's translation: the action does the rest
            ob.matrix_world = Matrix.Translation(C.matrix_to_blender(inst["matrix"]).translation)
            ob.animation_data_create().action = act
        else:
            ob.matrix_world = C.matrix_to_blender(inst["matrix"])
        if not inst["flags"] & 1:
            ob.hide_render = True
        coll.objects.link(ob)
        shown.append(n)
    coll[INSTANCES] = shown
    for k, s in enumerate(doc.get("splines") or ()):
        name = s["name"] or f"{stem}_spline_{k}"
        cu = bpy.data.curves.new(name, "CURVE")
        cu.dimensions = "3D"
        if s["points"]:  # a spline of no points stays a curve with no splines
            sp = cu.splines.new("POLY")
            sp.points.add(len(s["points"]) - 1)
            for pt, p in zip(sp.points, s["points"]):
                pt.co = (*C.point(p), 1.0)
        ob = bpy.data.objects.new(name, cu)
        ob[SPLINE] = k
        ob[SPLINE_NAME] = s["name"]
        coll.objects.link(ob)
    return {"objects": sum(m is not None for m in meshes), "instances": len(shown), "textures": len(images),
            "animations": len(actions)}


def _instance_action(doc: dict, inst: dict, stem: str, source: str, actions: dict):
    """The action of an animated instance's ALIB entry (made once, shared by every instance it plays on): its
    delta location, rotation and scale keyed on every frame, as the game moves the instance."""
    a = inst.get("anim")
    anims = doc.get("animations") or []
    if a is None or not 0 <= a["anim_ix"] < len(anims) or anims[a["anim_ix"]] is None:
        return None
    ix = a["anim_ix"]
    if ix not in actions:
        ani = fscene._ani(anims[ix])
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

def _corner_key(p, t, c) -> tuple:
    return (round(p[0], ROUND), round(p[1], ROUND), round(p[2], ROUND), round(t[0], ROUND), round(t[1], ROUND),
            *c)


def _f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def _as_blender_keeps(t) -> tuple:
    """A texture coordinate as it comes back from Blender (stored as 32-bit floats, v turned upside down), so
    both sides of the comparison round the same value."""
    return (_f32(t[0]), 1.0 - _f32(1.0 - t[1]))


def _original_triangles(view_meshes: list) -> tuple[list, dict]:
    """The scene object's triangles as sorted corner keys with their material, and per corner key the normals."""
    tris, normals = [], {}
    for m in view_meshes:
        for a, b, c in m["triangles"]:
            if a == b or b == c or a == c:
                continue
            corners = []
            for i in (a, b, c):
                key = _corner_key(m["positions"][i], _as_blender_keeps(m["uvs"][i]), tuple(m["colours"][i]))
                normals.setdefault((m["material"], key), []).append(tuple(m["normals"][i]))
                corners.append(key)
            tris.append((m["material"], tuple(sorted(corners))))
    tris.sort()
    return tris, normals


def _loop_colours(me, loop_v: list) -> list:
    n = len(me.loops)
    col = [1.0] * (n * 4)
    attr = me.color_attributes.get("Col")
    if attr is not None and attr.domain == "CORNER" and len(attr.data) == n:
        attr.data.foreach_get("color", col)
    elif attr is not None and attr.domain == "POINT":
        vc = [1.0] * (len(me.vertices) * 4)
        attr.data.foreach_get("color", vc)
        col = [vc[loop_v[k] * 4 + j] for k in range(n) for j in range(4)]
    return col


def _byte(x: float) -> int:
    return max(0, min(255, int(round(x * 255.0))))


class _Corners:
    """A Blender mesh's triangles in the game's terms: per triangle the file material and three corners
    (place, uv, colour 0..255, normal)."""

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
        col = _loop_colours(me, loop_v)
        slot_mtl = [mat_index.get(mat.name, 0) if mat is not None else 0 for mat in me.materials]
        self.tris = []
        self.flat = []  # zero-area triangles: Blender keeps no custom normal for them
        for lt in me.loop_triangles:
            mtl = slot_mtl[lt.material_index] if lt.material_index < len(slot_mtl) else 0
            corners = []
            for k in lt.loops:
                v = loop_v[k]
                p = (co[v * 3], co[v * 3 + 2], co[v * 3 + 1])              # back to the game's axes
                t = (uv[k * 2], 1.0 - uv[k * 2 + 1])
                c = tuple(_byte(x) for x in col[k * 4:k * 4 + 4])
                corners.append((p, t, c, lnor[k]))
            # Blender's winding back to the game's: (a, c, b)
            self.tris.append((mtl, (corners[0], corners[2], corners[1])))
            self.flat.append(_area2(corners[0][0], corners[1][0], corners[2][0]) < 1e-14)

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

    def meshes(self, doc: dict, old_chain: list | None) -> list:
        """The triangles as file meshes, one per material (vertices shared where everything matches)."""
        tangent = {}
        for g in old_chain or ():
            for m in g.get("meshes") or ():
                if m.get("tangents"):
                    tangent.setdefault(m["material"], list(m["tangents"][0]))
        parts: dict = {}
        for mtl, cs in self.tris:
            part = parts.setdefault(mtl, {"index": {}, "verts": [], "tris": []})
            ids = []
            for p, t, c, nr in cs:
                key = (p, nr, t, c)
                i = part["index"].get(key)
                if i is None:
                    i = part["index"][key] = len(part["verts"])
                    part["verts"].append(key)
                ids.append(i)
            part["tris"].append(tuple(ids))
        nmtl = len(doc["materials"])
        out = []
        for mtl, part in sorted(parts.items()):
            if not 0 <= mtl < nmtl:
                raise ExportError(f"material {mtl}: the scene has {nmtl}")
            if len(part["verts"]) > 0xFFFF:
                raise ExportError(f"material {mtl}: {len(part['verts'])} vertices in one object, at most 65535")
            vs = part["verts"]
            cols = [(c[3] << 24) | (c[0] << 16) | (c[1] << 8) | c[2] for _, _, _, c in vs]
            m = fscene.new_mesh(doc, mtl, [list(v[0]) for v in vs], [list(v[1]) for v in vs],
                                [list(v[2]) for v in vs], part["tris"], cols)
            if doc["root"] == "NUX0" and mtl in tangent:
                m["tangents"] = [list(tangent[mtl]) for _ in vs]
            out.append(m)
        return out


def _area2(a, b, c) -> float:
    u = [b[k] - a[k] for k in range(3)]
    v = [c[k] - a[k] for k in range(3)]
    x = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    return x[0] * x[0] + x[1] * x[1] + x[2] * x[2]


def _set_object(doc: dict, objid: int, meshes: list) -> None:
    chain = doc["objects"][objid]
    kept = [g for g in chain if g.get("type") != 0]
    first = next((g for g in chain if g.get("type") == 0), None)
    if first is None:
        first = fscene.new_object(doc, meshes)[0]
    first["meshes"] = meshes
    doc["objects"][objid] = [first] + kept
    fscene.update_bounds(doc, objid)


# ------------------------------------------------------------------ export: sprites

def _near(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-3 * max(1.0, abs(b))


def _sprite_pieces(me: bpy.types.Mesh, mat_index: dict) -> list:
    """The mesh's pieces (triangles joined through shared vertices): per piece its file material, middle, half
    width and height (in the game's x and y) and colour (0xAARRGGBB, the mean of its corners)."""
    me.calc_loop_triangles()
    n = len(me.loops)
    loop_v = [0] * n
    me.loops.foreach_get("vertex_index", loop_v)
    co = [0.0] * (len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    col = _loop_colours(me, loop_v)
    slot_mtl = [mat_index.get(mat.name, 0) if mat is not None else 0 for mat in me.materials]
    parent = list(range(len(me.vertices)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    tris = list(me.loop_triangles)
    for lt in tris:
        a, b, c = lt.vertices
        parent[find(b)] = find(a)
        parent[find(c)] = find(a)
    pieces: dict = {}
    for lt in tris:
        piece = pieces.setdefault(find(lt.vertices[0]), {"mtl": None, "verts": set(), "loops": []})
        if piece["mtl"] is None:
            piece["mtl"] = slot_mtl[lt.material_index] if lt.material_index < len(slot_mtl) else 0
        piece["verts"].update(lt.vertices)
        piece["loops"] += list(lt.loops)
    out = []
    for piece in pieces.values():
        pts = [(co[v * 3], co[v * 3 + 2], co[v * 3 + 1]) for v in piece["verts"]]
        lo = [min(p[k] for p in pts) for k in range(3)]
        hi = [max(p[k] for p in pts) for k in range(3)]
        mid = [(lo[k] + hi[k]) / 2 for k in range(3)]
        loops = sorted(set(piece["loops"]))
        r, g, b, a = (_byte(sum(col[k * 4 + j] for k in loops) / len(loops)) for j in range(4))
        out.append({"mtl": piece["mtl"], "mid": mid, "hx": (hi[0] - lo[0]) / 2, "hy": (hi[1] - lo[1]) / 2,
                    "colour": (a << 24) | (r << 16) | (g << 8) | b})
    out.sort(key=lambda p: (p["mtl"], p["mid"]))
    return out


def _sprite_sets(pieces: list, old_sets: list) -> list:
    """Pieces made sprites again. A piece where an old sprite of its material is, as large, gives that sprite back
    exactly (in its set, at its place), with the piece's colour if that changed; the others become new sprites at
    the end of the first set of their material (a new set when there is none)."""
    grid: dict = {}
    for si, s in enumerate(old_sets):
        for j, f in enumerate(s["faceons"]):
            key = tuple(math.floor(v) for v in f["point"])
            grid.setdefault(key, []).append((si, j, s["material"], f))
    used, placed, new = set(), [], []
    for p in pieces:
        found = None
        cell = [math.floor(v) for v in p["mid"]]
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for si, j, mtl, f in grid.get((cell[0] + dx, cell[1] + dy, cell[2] + dz), ()):
                        if (si, j) in used or mtl != p["mtl"]:
                            continue
                        if all(_near(a, b) for a, b in zip(p["mid"], f["point"])) and _near(p["hx"], abs(f["width"])) \
                                and _near(p["hy"], abs(f["height"])):
                            found = (si, j, f)
                            break
                    if found:
                        break
                if found:
                    break
            if found:
                break
        if found:
            si, j, f = found
            used.add((si, j))
            f = dict(f)
            if f["colour"] != p["colour"]:
                f["colour"] = p["colour"]
            placed.append((si, j, f))
        else:
            new.append(p)
    sets = [{"material": s["material"], "faceon_type": s["faceon_type"], "radius": s["radius"], "faceons": []}
            for s in old_sets]
    for si, j, f in sorted(placed, key=lambda x: (x[0], x[1])):
        sets[si]["faceons"].append(f)
    like = old_sets[0] if old_sets else {"faceon_type": 0, "radius": 0.0}
    for p in new:
        target = next((s for s in sets if s["material"] == p["mtl"]), None)
        if target is None:
            target = {"material": p["mtl"], "faceon_type": like["faceon_type"], "radius": like["radius"],
                      "faceons": []}
            sets.append(target)
        target["faceons"].append({"point": list(p["mid"]), "width": p["hx"], "height": p["hy"],
                                  "colour": p["colour"]})
    return [s for s in sets if s["faceons"]]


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
    return int(a) & 0xFFFFFFFF == int(b) & 0xFFFFFFFF


def _image_of(mat) -> bpy.types.Image | None:
    if mat is None or not mat.use_nodes:
        return None
    for node in mat.node_tree.nodes:
        if node.type == "TEX_IMAGE" and node.image is not None:
            return node.image
    return None


def _same_pixels(a: bytes, b: bytes) -> bool:
    """Equal within one step (Blender keeps pixels as floats)."""
    return len(a) == len(b) and all(abs(x - y) <= 1 for x, y in zip(a, b))


def _textures(doc: dict, mats: list, info: dict) -> dict:
    """Painted textures encoded again in their own type, new images added as new textures. Image name -> texture
    number."""
    tid_of: dict = {}
    images = {img.name: img for img in (_image_of(m) for m in mats) if img is not None}
    if not images or doc.get("textures") is None:
        return tid_of
    ts = fscene.texture_set(doc)
    changed = False
    for name, img in sorted(images.items()):
        if C.TEXTURE not in img or not 0 <= int(img[C.TEXTURE]) < len(ts.textures):
            continue
        k = int(img[C.TEXTURE])
        tid_of[name] = k
        old = ts.textures[k]
        try:
            ow, oh, orgba = ftex.decode(old)
        except (ftex.TexError, ValueError, KeyError, IndexError):
            continue
        w, h, rgba = C.rgba_from_image(img)
        if (w, h) == (ow, oh) and _same_pixels(rgba, orgba):
            continue
        try:
            ts.textures[k] = C.replacement(old, w, h, rgba)
        except ftex.TexError as e:
            raise ExportError(f"texture {k}: {e}") from e
        info["textures"].append(k)
        changed = True
    if changed:
        fscene.set_texture_set(doc, ts)
    for name, img in sorted(images.items()):
        if name in tid_of:
            continue
        w, h, rgba = C.rgba_from_image(img)
        if w * h == 0:
            continue
        try:
            tid_of[name] = fscene.add_texture(doc, w, h, rgba)
        except fscene.XboxSceneError as e:
            raise ExportError(f"image {name}: {e}") from e
        info["added_textures"].append(tid_of[name])
    return tid_of


def _wanted_fields(mat, tid_of: dict) -> dict:
    """The material's fields as the Blender material holds them (its custom properties), the texture from its
    image node."""
    out = {}
    for key in fscene.MATERIAL_KEYS:
        if FIELD_PREFIX + key in mat:
            v = mat[FIELD_PREFIX + key]
            out[key] = list(v) if hasattr(v, "__len__") and not isinstance(v, str) else v
    img = _image_of(mat)
    if img is not None and img.name in tid_of:
        out["texture"] = tid_of[img.name]
    return out


U32_FIELDS = ("fx1", "fx2", "fx3", "fx4")


def _unsigned(values: dict) -> dict:
    """The unsigned words back to their range (a u32 above 0x7FFFFFFF is kept as a signed custom property)."""
    return {k: (int(v) & 0xFFFFFFFF if k in U32_FIELDS else v) for k, v in values.items()}


def _materials(doc: dict, stem: str, mats: list, tid_of: dict, info: dict) -> dict:
    """Blender material name -> file material: the file's materials with their changed fields written, new ones
    (and copies) added as copies of the material they came from (else of material 0)."""
    file_mats = doc["materials"]
    count = len(file_mats)
    canon = _claims(mats, C.MATERIAL, lambda n: f"{stem}_mat_{n}")
    index = {}
    for n, mat in sorted(canon.items()):
        if not 0 <= n < count:
            continue
        index[mat.name] = n
        want = _wanted_fields(mat, tid_of)
        diff = {k: v for k, v in want.items() if not _same_value(v, file_mats[n][k])}
        if diff:
            _set_material(doc, n, _unsigned(diff), mat.name)
            info["materials"].append(n)
    for mat in sorted(mats, key=lambda m: m.name):
        if mat.name in index:
            continue
        if not count:
            raise ExportError("the scene has no material to copy")
        base = int(mat[C.MATERIAL]) if C.MATERIAL in mat and 0 <= int(mat[C.MATERIAL]) < count else 0
        n = fscene.add_material(doc, base)
        want = _wanted_fields(mat, tid_of)
        diff = {k: v for k, v in want.items() if not _same_value(v, file_mats[base][k])}
        if diff:
            _set_material(doc, n, _unsigned(diff), mat.name)
        index[mat.name] = n
        info["added_materials"].append(n)
    return index


def _set_material(doc: dict, n: int, values: dict, name: str) -> None:
    try:
        fscene.set_material(doc, n, **values)
    except (fscene.XboxSceneError, TypeError, ValueError) as e:
        raise ExportError(f"material {name}: {e}") from e


def _texanims(doc: dict, mats: list, index: dict, info: dict) -> None:
    """Texture animations as the materials hold them (name, script, frames: texture numbers)."""
    old = fscene.texanims(doc)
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
        try:
            fscene.set_texanims(doc, new)
        except (fscene.XboxSceneError, ValueError) as e:
            raise ExportError(f"texture animations: {e}") from e
        info["texanims"] = True


def _splines(doc: dict, coll, info: dict) -> None:
    old = doc.get("splines") or []
    obs = [o for o in coll.all_objects if o.type == "CURVE"]
    canon = _claims(obs, SPLINE, lambda k: (old[k]["name"] or "") if 0 <= k < len(old) else "")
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
        fscene.set_splines(doc, new)
        info["splines"] = True


def _spline_of(ob, fallback: str) -> dict:
    pts = []
    for sp in ob.data.splines:
        for pt in (sp.points if sp.type in ("POLY", "NURBS") else sp.bezier_points):
            v = ob.matrix_world @ Vector(pt.co[:3])
            pts.append([v.x, v.z, v.y])
    return {"name": str(ob.get(SPLINE_NAME, fallback)), "points": pts}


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
    old: the ALIB entry's anim dict it replaces (its setflags and, at the same length, its time are kept)."""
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


def _anim_entries(doc: dict, stem: str, source: str, objs: list, info: dict) -> dict:
    """The ALIB entry of each instance animation action (by action name): an action imported from this file
    that is unchanged keeps its entry; changed, it is written again into it; a new action (or a copy of one)
    becomes a new entry."""
    anims = doc.get("animations") or []
    acts = list({a.name: a for a in (_action(o) for o in objs) if a is not None}.values())
    mine = [a for a in acts if a.get(C.SOURCE) == source and ANIM_INDEX in a]
    claimed = {id(a): n for n, a in _claims(mine, ANIM_INDEX, lambda n: f"{stem}_anim_{n}").items()
               if 0 <= n < len(anims) and anims[n] is not None}
    out = {}
    for act in sorted(acts, key=lambda a: a.name):
        ix = claimed.get(id(act))
        if ix is not None and act.get(ANIM_HASH) == _hash(act.fcurves):
            out[act.name] = ix
            continue
        try:
            anim = _anim_from_action(act, fscene.anim_curves(doc, ix) if ix is not None else None)
            out[act.name] = fscene.set_anim_curves(doc, ix, anim)
        except fscene.XboxSceneError as e:
            raise ExportError(f"action {act.name}: {e}") from e
        info["animations"].append(out[act.name])
    return out


def _play(doc: dict, n: int, ob, entries: dict, info: dict) -> None:
    """Instance n played by its object's action's ALIB entry (a new anim state if it had none)."""
    act = _action(ob)
    if act is None:
        return
    ix = entries[act.name]
    a = doc["instances"][n].get("anim")
    if a is not None and a["anim_ix"] == ix:
        return
    fscene.animate_instance(doc, n, ix)
    info["instance_settings"].append(n)


# ------------------------------------------------------------------ export

def export_scene(coll: bpy.types.Collection, out_path: str, original: str | None = None) -> dict:
    src = Path(original or coll.get(C.SOURCE, ""))
    if not src.is_file():
        raise ExportError(f"the original file was not found: {src} (choose it in the export options)")
    data = src.read_bytes()
    doc = fscene.read(data)
    stem = src.stem
    info = {"objects": [], "moved": [], "added_objects": [], "added_instances": [], "deleted_instances": [],
            "textures": [], "added_textures": [], "materials": [], "added_materials": [], "texanims": False,
            "splines": False, "instance_settings": [], "animations": [],
            "source_changed": coll.get(C.SOURCE_HASH) not in (None, C.sha1(data))}
    views = fscene.geometry(doc)
    before = [repr(chain) for chain in doc["objects"]]
    before_anims = [repr(a) for a in doc.get("animations") or ()]
    obs = [o for o in coll.all_objects if o.type == "MESH"]
    mesh_list = list({o.data.name: o.data for o in obs}.values())
    mats = list({m.name: m for me in mesh_list for m in me.materials if m is not None}.values())
    tid_of = _textures(doc, mats, info)
    mat_index = _materials(doc, stem, mats, tid_of, info)
    _texanims(doc, mats, mat_index, info)

    canon_mesh = _claims(mesh_list, C.OBJECT, lambda n: f"{stem}_obj_{n}")
    mesh_obj: dict = {}
    for n, me in sorted(canon_mesh.items()):
        if not 0 <= n < len(doc["objects"]):
            continue
        mesh_obj[me.name] = n
        if views[n]["sprites"] and not views[n]["meshes"]:
            old_sets = fscene.sprites(doc, n)
            sets = _sprite_sets(_sprite_pieces(me, mat_index), old_sets)
            if repr(sets) == repr(old_sets):
                continue
            if not sets:
                raise ExportError(f"{me.name}: a sprite object cannot be left without sprites; delete its "
                                  "instances instead")
            try:
                fscene.set_sprites(doc, n, sets)
            except fscene.XboxSceneError as e:
                raise ExportError(f"{me.name}: {e}") from e
        else:
            corners = _Corners(me, mat_index)
            tris, normals = _original_triangles(views[n]["meshes"])
            if corners.keyed() == tris and corners.normals_match(normals):
                continue
            _set_object(doc, n, corners.meshes(doc, doc["objects"][n]))
        info["objects"].append(n)
    for me in sorted(mesh_list, key=lambda m: m.name):  # meshes not from the file, or copies of one: new objects
        if me.name in mesh_obj:
            continue
        if me.get(SPRITES):
            raise ExportError(f"{me.name}: a copy of a sprite object cannot become a new object; use a linked "
                              "duplicate (Alt+D) for a new instance of the same sprites")
        corners = _Corners(me, mat_index)
        if not corners.tris:
            continue
        doc["objects"].append(fscene.new_object(doc, corners.meshes(doc, None)))
        mesh_obj[me.name] = len(doc["objects"]) - 1
        info["added_objects"].append(mesh_obj[me.name])

    insts = doc["instances"]
    count = len(insts)
    specials: dict = {}
    for s in doc.get("specials") or ():
        specials.setdefault(s["instance"], s["name"])
    canon_inst = _claims(obs, C.INSTANCE, lambda n: specials.get(n) or f"{stem}_inst_{n}")
    canon_ids = {id(o) for o in canon_inst.values()}
    anims = {a["inst"]: a for a in fscene.inst_anims(doc)}
    entries = _anim_entries(doc, stem, str(src.resolve()), obs, info)
    for n, ob in sorted(canon_inst.items()):
        if not 0 <= n < count or ob.data.name not in mesh_obj:
            continue
        inst = insts[n]
        obj = mesh_obj[ob.data.name]
        if _action(ob) is not None:
            # Animated: the game uses only the instance's translation; the matrix keeps its own rotation.
            m = list(inst["matrix"])
            m[12:15] = C.matrix_to_game(_placement(ob))[12:15]
            if obj != inst["object"] or not _close(m, inst["matrix"]):
                fscene.set_instance(doc, n, matrix=m, obj=obj)
                info["moved"].append(n)
        elif obj != inst["object"] or not _same_place(ob.matrix_world, inst["matrix"]):
            fscene.set_instance(doc, n, matrix=C.matrix_to_game(ob.matrix_world), obj=obj)
            info["moved"].append(n)
        if (not ob.hide_render) != bool(inst["flags"] & 1):
            fscene.set_instance(doc, n, visible=not ob.hide_render)
            info["moved"].append(n)
        _special(doc, n, ob, info)
        a = anims.get(n)
        if a is not None:
            for key in ANIM_KEYS:
                prop = ANIM_PREFIX + key
                if prop in ob and not _same_value(ob[prop], a[key]):
                    value = ob[prop]
                    if key == "flags":
                        value = int(value) & 0xFFFFFFFF
                    try:
                        fscene.set_inst_anim(doc, n, key, value)
                    except (fscene.XboxSceneError, TypeError, ValueError) as e:
                        raise ExportError(f"{ob.name}: {e}") from e
                    info["instance_settings"].append(n)
        _play(doc, n, ob, entries, info)
    for ob in sorted(obs, key=lambda o: o.name):
        if id(ob) in canon_ids or ob.data.name not in mesh_obj:
            continue
        src_n = int(ob[C.INSTANCE]) if C.INSTANCE in ob and 0 <= int(ob[C.INSTANCE]) < count else None
        n = fscene.add_instance(doc, mesh_obj[ob.data.name], C.matrix_to_game(_placement(ob)), copy_of=src_n)
        fscene.set_instance(doc, n, visible=not ob.hide_render)
        _play(doc, n, ob, entries, info)
        name = str(ob.get(SPECIAL, "")).strip()
        if name and name not in {s["name"] for s in doc.get("specials") or ()}:  # a copy keeps no taken name
            fscene.add_special(doc, n, name)
        info["added_instances"].append(n)
    _splines(doc, coll, info)
    imported = set(int(n) for n in coll.get(INSTANCES, ()))
    for n in sorted(imported - set(canon_inst), reverse=True):
        if 0 <= n < count:
            fscene.delete_instance(doc, n)
            info["deleted_instances"].append(n)

    try:
        out = fscene.write(doc)
    except fscene.XboxSceneError as e:
        raise ExportError(str(e)) from e
    if out == data:
        out = data
    else:
        _check(out, before, before_anims, info)
    Path(out_path).write_bytes(out)
    if Path(out_path).resolve() == src.resolve():
        coll[C.SOURCE_HASH] = C.sha1(out)
    info["identical"] = out == data
    return info


def _special(doc: dict, n: int, ob, info: dict) -> None:
    """The instance's special name as the object's xbox_special says: added, renamed or taken away."""
    want = str(ob.get(SPECIAL, "")).strip()
    mine = [k for k, s in enumerate(doc.get("specials") or ()) if s["instance"] == n]
    if mine:
        k = mine[0]
        if not want:
            fscene.remove_special(doc, k)
        elif doc["specials"][k]["name"] != want:
            fscene.rename_special(doc, k, want)
        else:
            return
    elif want:
        fscene.add_special(doc, n, want)
    else:
        return
    info["moved"].append(n)


def _check(out: bytes, before: list, before_anims: list, info: dict) -> None:
    """The written scene reads back, writes again the same, and every object and animation not changed reads back
    as before."""
    try:
        again = fscene.read(out)
        same = fscene.write(again) == out
    except fscene.XboxSceneError as e:
        raise ExportError(f"the written scene does not read back ({e}): nothing was saved") from e
    if not same:
        raise ExportError("the written scene does not read back identically: nothing was saved")
    for n, chain in enumerate(before):
        if n in info["objects"]:
            continue
        if n >= len(again["objects"]) or repr(again["objects"][n]) != chain:
            raise ExportError(f"object {n} would change without being edited: nothing was saved")
    for n, a in enumerate(before_anims):
        if n not in info["animations"] and repr((again.get("animations") or [])[n:n + 1]) != f"[{a}]":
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
