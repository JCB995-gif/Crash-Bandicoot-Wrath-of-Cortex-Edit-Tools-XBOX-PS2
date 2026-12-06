"""Xbox character models (.hgo) into Blender and back.

Import: a collection named after the file holding
- an armature, one bone per joint, in the bind pose;
- per layer, one skinned mesh (all the layer's skinned meshes together): a vertex group per joint, the weights as
  the file has them (at most 3 per vertex), a shape key per blend shape ("shape_<slot>");
- per rigid part (a mesh that follows one joint), one mesh object parented to that bone, its vertices in the
  joint's own space; rigid parts with blend shapes get shape keys too;
- the materials, with the textures packed into the .blend.

Export reads the original file again and replaces only what changed:
- a layer's skin is written again when any of its vertices, triangles, materials, colours, normals, weights or
  shape keys differ (the heaviest 3 weights of a vertex are kept and made to sum to 1);
- a rigid part is written again when it differs;
- a texture whose pixels were changed is encoded again in the same format.
The rest is copied byte for byte; the result is read back and written again before it is saved.
"""
from __future__ import annotations

import math
from pathlib import Path

import bpy
from mathutils import Matrix

from ..formats import hgo as fhgo
from ..formats import textures as ftex
from . import common as C

JOINT = "crashwoc_joint"         # bone: the joint number
PART = "crashwoc_part"           # object: "skin:<layer>" or "<joint_objects|blend_joint_objects>:<layer>:<joint>"
LAYOUT = "crashwoc_layout"       # mesh: per file mesh, its vertex count (the order the import laid them out)
MAX_WEIGHTS = 3


class ExportError(ValueError):
    pass


def _unit(n) -> tuple:
    length = math.sqrt(sum(x * x for x in n))
    return tuple(x / length for x in n) if length > 1e-12 else (0.0, 0.0, 1.0)


def _mul(a: list, b: list) -> list:
    """Row-vector matrix product a then b (flat 4x4)."""
    return [sum(a[r * 4 + k] * b[k * 4 + c] for k in range(4)) for r in range(4) for c in range(4)]


def joint_worlds(joints: list) -> list:
    """Each joint's bind matrix in the model's space (local matrices down the parent chain)."""
    out: list = [None] * len(joints)

    def world(i: int) -> list:
        if out[i] is None:
            j = joints[i]
            local = list(j["local_matrix"])
            out[i] = _mul(local, world(j["parent"])) if 0 <= j["parent"] < len(joints) else local
        return out[i]
    for i in range(len(joints)):
        world(i)
    return out


def _chain_meshes(chain) -> list:
    return [m for g in chain or () if g.get("type") == 0 for m in g.get("meshes") or ()]


# ------------------------------------------------------------------ import

def _mesh_from(name: str, meshes: list, mats: list) -> bpy.types.Mesh | None:
    verts, faces, face_mtl, uvs, cols, nrms = [], [], [], [], [], []
    layout = []
    for m in meshes:
        base = len(verts)
        layout.append(len(m["positions"]))
        verts += [C.point(p) for p in m["positions"]]
        uvs += [C.uv(t) for t in m["uvs"]]
        cols += [tuple(((c >> s) & 255) / 255.0 for s in (16, 8, 0, 24)) for c in m["colours"]]
        nrms += [C.point(n) for n in m["normals"]]
        n = len(m["positions"])
        for prim in m["primitives"]:
            for a, b, c in fhgo.triangles(prim):
                if a == b or b == c or a == c or max(a, b, c) >= n:  # some retail strips point past the mesh
                    continue
                faces.append((base + a, base + c, base + b))
                face_mtl.append(m["material"])
    if not verts:
        return None
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me[LAYOUT] = layout
    slots = sorted(set(face_mtl)) or sorted({m["material"] for m in meshes})
    for k in slots:
        me.materials.append(mats[k] if 0 <= k < len(mats) else None)
    slot_of = {k: i for i, k in enumerate(slots)}
    me.polygons.foreach_set("material_index", [slot_of[k] for k in face_mtl])
    loop_v = [0] * len(me.loops)
    me.loops.foreach_get("vertex_index", loop_v)
    uv_layer = me.uv_layers.new(name="UVMap")
    uv_layer.data.foreach_set("uv", [x for v in loop_v for x in uvs[v]])
    col = me.color_attributes.new("Col", "FLOAT_COLOR", "POINT")
    col.data.foreach_set("color", [x for c in cols for x in c])
    me.use_auto_smooth = True
    me.normals_split_custom_set_from_vertices([_unit(n) for n in nrms])
    me.update()
    C.keep_normals(me, [tuple(n) for m in meshes for n in m["normals"]])
    return me


def _add_shapes(ob: bpy.types.Object, meshes: list) -> None:
    """Shape keys from the meshes' blend shapes: one per slot, the offsets of the meshes that have it."""
    slots = max((len(m.get("blend_shapes") or ()) for m in meshes), default=0)
    if not slots:
        return
    ob.shape_key_add(name="Basis", from_mix=False)
    for s in range(slots):
        key = ob.shape_key_add(name=f"shape_{s}", from_mix=False)
        at = 0
        for m in meshes:
            shapes = m.get("blend_shapes") or ()
            if s < len(shapes) and shapes[s].get("offsets"):
                for i, d in enumerate(shapes[s]["offsets"]):
                    if d[0] or d[1] or d[2]:
                        co = key.data[at + i].co
                        dd = C.point(d)
                        key.data[at + i].co = (co[0] + dd[0], co[1] + dd[1], co[2] + dd[2])
            at += len(m["positions"])


def _bone_names(joints: list) -> list:
    """Bone names: the joint's name, cut to Blender's 63 bytes (keeping its end, the most specific part) and made
    unique. The file's names are not touched: export goes by the joint number kept on each bone."""
    names, seen = [], set()
    for i, j in enumerate(joints):
        n = j.get("name") or f"joint{i}"
        if len(n.encode("utf-8")) > 63:
            n = "~" + n.encode("utf-8")[-58:].decode("utf-8", "ignore")
        if n in seen:
            n = f"{n[:56]}_{i}"
        seen.add(n)
        names.append(n)
    return names


def import_model(context, path: str, textures: bool = True) -> dict:
    path = Path(path)
    data = path.read_bytes()
    doc = fhgo.read(data)
    stem = path.stem
    coll = bpy.data.collections.new(path.name)
    context.scene.collection.children.link(coll)
    coll[C.SOURCE] = str(path.resolve())
    coll[C.SOURCE_HASH] = C.sha1(data)
    coll[C.KIND] = "model"
    images = {}
    if textures:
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
    mats = []
    for i, m in enumerate(doc["materials"]):
        blend = m.get("alpha", 0) in (1, 2, 3)
        mat = C.material(f"{stem}_mat_{i}", i, images.get(m.get("texture", -1)), blend)
        if not blend and m.get("atst"):
            mat.blend_method = "CLIP"
        mats.append(mat)
    obj = doc["object"]
    joints = obj["joints"]
    worlds = joint_worlds(joints)
    names = _bone_names(joints)
    arm_data = bpy.data.armatures.new(f"{stem}_skeleton")
    arm = bpy.data.objects.new(f"{stem}_skeleton", arm_data)
    coll.objects.link(arm)
    context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    heads = [C.matrix_to_blender(w).to_translation() for w in worlds]
    ebs = []
    for i, j in enumerate(joints):
        eb = arm_data.edit_bones.new(names[i])
        kids = [k for k, jj in enumerate(joints) if jj["parent"] == i]
        length = max(((heads[k] - heads[i]).length for k in kids), default=0.0)
        length = length if length > 1e-3 else 0.05
        m = C.matrix_to_blender(worlds[i]).normalized()
        eb.head = (0, 0, 0)
        eb.tail = (0, length, 0)
        eb.matrix = m
        ebs.append(eb)
    for i, j in enumerate(joints):
        if 0 <= j["parent"] < len(joints):
            ebs[i].parent = ebs[j["parent"]]
    bpy.ops.object.mode_set(mode="OBJECT")
    for i, n in enumerate(names):
        arm_data.bones[n][JOINT] = i
    rigid_count = 0
    for li, lay in enumerate(obj["layers"]):
        lname = lay.get("name") or f"layer{li}"
        skin_meshes = _chain_meshes(lay.get("skin")) + _chain_meshes(lay.get("blend_skin"))
        if skin_meshes:
            me = _mesh_from(f"{stem}_{lname}", skin_meshes, mats)
            ob = bpy.data.objects.new(f"{stem}_{lname}", me)
            ob[PART] = f"skin:{li}"
            coll.objects.link(ob)
            ob.parent = arm
            mod = ob.modifiers.new("Armature", "ARMATURE")
            mod.object = arm
            groups = {}
            at = 0
            for m in skin_meshes:
                sk = m.get("skin") or {}
                js, ws = sk.get("joints"), sk.get("weights")
                for i in range(len(m["positions"])):
                    if js is None:
                        pairs = [(0, 1.0)]
                    else:
                        pairs = [(int(a), float(b)) for a, b in zip(js[i], ws[i]) if b > 0]
                    for jn, w in pairs:
                        if jn not in groups:
                            groups[jn] = ob.vertex_groups.new(name=names[jn] if jn < len(names) else f"joint{jn}")
                        groups[jn].add([at + i], w, "ADD")
                at += len(m["positions"])
            _add_shapes(ob, skin_meshes)
        for part in ("joint_objects", "blend_joint_objects"):
            for jn, chain in enumerate(lay.get(part) or ()):
                ms = _chain_meshes(chain)
                if not ms:
                    continue
                me = _mesh_from(f"{stem}_{lname}_{names[jn]}", ms, mats)
                ob = bpy.data.objects.new(f"{stem}_{lname}_{names[jn]}", me)
                ob[PART] = f"{part}:{li}:{jn}"
                coll.objects.link(ob)
                ob.parent = arm
                ob.parent_type = "BONE"
                ob.parent_bone = names[jn]
                ob.matrix_parent_inverse = Matrix.Translation((0, -arm_data.bones[names[jn]].length, 0))
                _add_shapes(ob, ms)
                rigid_count += 1
    return {"joints": len(joints), "layers": len(obj["layers"]), "rigid": rigid_count, "textures": len(images)}


# ------------------------------------------------------------------ export

class _Mesh:
    """A Blender mesh object read back in the file's terms, in the file's vertex order."""

    def __init__(self, ob: bpy.types.Object, to_local: Matrix | None, joint_of_group: dict, missing: set):
        me = ob.data
        me.calc_loop_triangles()
        me.calc_normals_split()
        nv = len(me.vertices)
        co = [0.0] * (nv * 3)
        me.vertices.foreach_get("co", co)
        pts = [(co[i * 3], co[i * 3 + 1], co[i * 3 + 2]) for i in range(nv)]
        self.to_local = to_local
        if to_local is not None:
            pts = [tuple(to_local @ _v(p)) for p in pts]
        self.pos = [(p[0], p[2], p[1]) for p in pts]
        nl = len(me.loops)
        loop_v = [0] * nl
        me.loops.foreach_get("vertex_index", loop_v)
        if to_local is None:
            lnor = C.loop_normals(me, loop_v)          # game axes; the file's own value where untouched
        else:
            raw = [0.0] * (nl * 3)
            me.loops.foreach_get("normal", raw)
            rot3 = to_local.to_3x3()
            lnor = []
            for k in range(nl):
                n = tuple(rot3 @ _v(raw[k * 3:k * 3 + 3]))
                lnor.append(_unit((n[0], n[2], n[1])))
        uv = [0.0] * (nl * 2)
        if me.uv_layers.active:
            me.uv_layers.active.data.foreach_get("uv", uv)
        # Per vertex: the uv and normal of its first loop (the import gave every vertex one of each).
        self.uv = [(0.0, 0.0)] * nv
        self.nrm = [(0.0, 1.0, 0.0)] * nv
        self.split = False
        seen = [False] * nv
        rot = to_local.to_3x3() if to_local is not None else None
        for k, v in enumerate(loop_v):
            t = (uv[k * 2], 1.0 - uv[k * 2 + 1])
            n = lnor[k]
            if not seen[v]:
                seen[v] = True
                self.uv[v], self.nrm[v] = t, n
            elif abs(self.uv[v][0] - t[0]) > 1e-6 or abs(self.uv[v][1] - t[1]) > 1e-6:
                self.split = True  # one vertex, two texture coordinates: the export splits it
        self.loop_uv = [(uv[k * 2], 1.0 - uv[k * 2 + 1]) for k in range(nl)]
        self.used = seen  # vertices on some face (the others have no texture coordinates in Blender)
        self.loop_v = loop_v
        self.col = [(1.0, 1.0, 1.0, 1.0)] * nv
        attr = me.color_attributes.get("Col")
        if attr is not None and attr.domain == "POINT":
            c = [1.0] * (nv * 4)
            attr.data.foreach_get("color", c)
            self.col = [tuple(c[i * 4:i * 4 + 4]) for i in range(nv)]
        elif attr is not None and attr.domain == "CORNER":
            c = [1.0] * (nl * 4)
            attr.data.foreach_get("color", c)
            for k, v in enumerate(loop_v):
                self.col[v] = tuple(c[k * 4:k * 4 + 4])
        slot_mtl = []
        for mat in me.materials:
            if mat is not None and C.MATERIAL in mat:
                slot_mtl.append(int(mat[C.MATERIAL]))
            else:
                missing.add(mat.name if mat else "(empty slot)")
                slot_mtl.append(0)
        self.tris = []
        for lt in me.loop_triangles:
            mtl = slot_mtl[lt.material_index] if lt.material_index < len(slot_mtl) else 0
            a, b, c = lt.loops
            self.tris.append((mtl, (a, c, b)))  # loops, in the game's winding
        self.flat = [_area2(*(self.pos[loop_v[k]] for k in t)) < 1e-14 for _, t in self.tris]
        # weights
        names = {g.index: g.name for g in ob.vertex_groups}
        self.weights = []
        for v in me.vertices:
            ws = [(joint_of_group.get(names.get(g.group)), g.weight) for g in v.groups if g.weight > 0]
            self.weights.append([(j, w) for j, w in ws if j is not None])
        # shape keys: per slot, per vertex offsets (game axes, local space)
        self.shapes: dict = {}
        keys = me.shape_keys.key_blocks if me.shape_keys else ()
        basis = None
        for kb in keys:
            if basis is None:
                basis = kb
                continue
            if not kb.name.startswith("shape_"):
                continue
            try:
                slot = int(kb.name[6:].split(".")[0])
            except ValueError:
                continue
            kc = [0.0] * (nv * 3)
            kb.data.foreach_get("co", kc)
            offs = []
            for i in range(nv):
                d = (kc[i * 3] - co[i * 3], kc[i * 3 + 1] - co[i * 3 + 1], kc[i * 3 + 2] - co[i * 3 + 2])
                if rot is not None:
                    d = tuple(rot @ _v(d))
                offs.append((d[0], d[2], d[1]))
            self.shapes[slot] = offs


def _v(p):
    from mathutils import Vector
    return Vector(p)


def _area2(a, b, c) -> float:
    u = [b[k] - a[k] for k in range(3)]
    v = [c[k] - a[k] for k in range(3)]
    x = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    return x[0] * x[0] + x[1] * x[1] + x[2] * x[2]


def _colour_int(c) -> int:
    r, g, b, a = (max(0, min(255, int(round(x * 255.0)))) for x in c)
    return a << 24 | r << 16 | g << 8 | b


def _same(bm: _Mesh, meshes: list, skinned: bool) -> bool:
    r = _same_why(bm, meshes, skinned)
    if r and DEBUG:
        print("WHY", r)
    return not r


DEBUG = False  # print why a mesh counts as changed


def _same_why(bm: _Mesh, meshes: list, skinned: bool) -> str:
    """Whether the Blender mesh still holds exactly the file meshes (same vertices in the same order, same
    triangles and materials, same values)."""
    if bm.split or bm.to_local_changed:
        return "check1"
    pos, uvs, nrms, cols, tris, wts, shapes = [], [], [], [], [], [], {}
    for m in meshes:
        base = len(pos)
        pos += [tuple(p) for p in m["positions"]]
        uvs += [tuple(t) for t in m["uvs"]]
        nrms += [tuple(n) for n in m["normals"]]
        cols += list(m["colours"])
        n = len(m["positions"])
        for prim in m["primitives"]:
            for a, b, c in fhgo.triangles(prim):
                if a != b and b != c and a != c and max(a, b, c) < n:
                    tris.append((m["material"], (base + a, base + b, base + c)))
        sk = m.get("skin") or {}
        js, ws = sk.get("joints"), sk.get("weights")
        for i in range(len(m["positions"])):
            wts.append(sorted((int(a), float(b)) for a, b in zip(js[i], ws[i]) if b > 0) if js else [(0, 1.0)])
        for s, shape in enumerate(m.get("blend_shapes") or ()):
            offs = shape.get("offsets")
            for i in range(len(m["positions"])):
                d = offs[i] if offs else (0.0, 0.0, 0.0)
                shapes.setdefault(s, {})[base + i] = d
    if len(pos) != len(bm.pos):
        return "check2"
    got_tris = [(mtl, tuple(bm.loop_v[k] for k in t)) for mtl, t in bm.tris]
    if sorted(got_tris) != sorted(tris):
        return "check3"
    for i in range(len(pos)):
        if any(abs(a - b) > 1e-5 * max(1.0, abs(b)) for a, b in zip(bm.pos[i], pos[i])):
            return "check4"
        if bm.used[i] and any(abs(a - b) > 1e-5 * max(1.0, abs(b)) for a, b in zip(bm.uv[i], uvs[i][:2])):
            return "check5"
        if _colour_int(bm.col[i]) != cols[i]:
            return "check6"
    for i in range(len(pos)):
        if bm.used[i] and not C.near(bm.nrm[i], nrms[i], 1e-6):
            return "check7"
    if skinned:
        for i in range(len(pos)):
            got = sorted(bm.weights[i])
            if len(got) != len(wts[i]) or any(a[0] != b[0] or abs(a[1] - b[1]) > 1e-5 for a, b in zip(got, wts[i])):
                return "check8"
    if set(s for s, d in shapes.items() if any(any(x) for x in d.values())) != \
            set(s for s, offs in bm.shapes.items() if any(any(abs(x) > 1e-6 for x in o) for o in offs)):
        return "check9"
    for s, d in shapes.items():
        offs = bm.shapes.get(s)
        for i, want in d.items():
            got = offs[i] if offs else (0.0, 0.0, 0.0)
            if any(abs(a - b) > 1e-4 for a, b in zip(got, want)):
                return "check10"
    return ""


def _three(ws: list) -> tuple[list, list, bool]:
    top = sorted(((j, w) for j, w in ws if w > 0), key=lambda t: -t[1])
    cut = len(top) > MAX_WEIGHTS
    top = top[:MAX_WEIGHTS] or [(0, 1.0)]
    total = sum(w for _, w in top)
    top = [(j, w / total) for j, w in top]
    top += [(0, 0.0)] * (MAX_WEIGHTS - len(top))
    for j, _ in top:
        if not 0 <= j < 256:
            raise ExportError(f"joint {j}: a model has at most 256")
    return [j for j, _ in top], [w for _, w in top], cut


def _build(bm: _Mesh, nmtl: int, skinned: bool, slots: int, info: dict) -> tuple[list, list]:
    """The Blender mesh as file meshes, one per material: (plain meshes, meshes with shapes)."""
    parts: dict = {}
    for (mtl, t), flat in zip(bm.tris, bm.flat):
        if not 0 <= mtl < nmtl:
            raise ExportError(f"material {mtl}: the model has {nmtl}")
        part = parts.setdefault(mtl, {"index": {}, "verts": [], "tris": []})
        ids = []
        for k in t:
            v = bm.loop_v[k]
            key = (v, bm.loop_uv[k])
            i = part["index"].get(key)
            if i is None:
                i = part["index"][key] = len(part["verts"])
                part["verts"].append(key)
            ids.append(i)
        part["tris"].append(tuple(ids))
    plain, shaped = [], []
    for mtl, part in sorted(parts.items()):
        vs = part["verts"]
        if len(vs) > 0xFFFF:
            raise ExportError(f"material {mtl}: {len(vs)} vertices in one mesh, at most 65535")
        kw = {}
        if skinned:
            js, ws = [], []
            for v, _ in vs:
                j, w, cut = _three(bm.weights[v])
                info["cut_weights"] += cut
                js.append(j)
                ws.append(w)
            kw = {"skin_joints": js, "skin_weights": ws}
        m = fhgo.new_mesh(mtl, [bm.pos[v] for v, _ in vs], [bm.nrm[v] for v, _ in vs], [t for _, t in vs],
                          part["tris"], colours=[_colour_int(bm.col[v]) for v, _ in vs], **kw)
        moved = {s: any(any(abs(x) > 1e-7 for x in offs[v]) for v, _ in vs) for s, offs in bm.shapes.items()}
        if any(moved.values()):
            n = max(slots, 1 + max(bm.shapes))
            m["blend_shapes"] = [{"id": s, "offsets": [list(bm.shapes[s][v]) for v, _ in vs]
                                  if moved.get(s) else None} for s in range(n)]
            shaped.append(m)
        else:
            plain.append(m)
    return plain, shaped


def _chain(meshes: list):
    return [{"type": 0, "origin": [0.0, 0.0, 0.0], "meshes": meshes}] if meshes else None


def export_model(coll: bpy.types.Collection, out_path: str, original: str | None = None) -> dict:
    src = Path(original or coll.get(C.SOURCE, ""))
    if not src.is_file():
        raise ExportError(f"the original file was not found: {src} (choose it in the export options)")
    data = src.read_bytes()
    doc = fhgo.read(data)
    obj = doc["object"]
    joints = obj["joints"]
    nmtl = len(doc["materials"])
    info = {"skins": [], "rigid": [], "textures": [], "cut_weights": 0, "missing_materials": set(),
            "skipped": [], "source_changed": coll.get(C.SOURCE_HASH) not in (None, C.sha1(data))}
    arm = next((o for o in coll.all_objects if o.type == "ARMATURE"), None)
    if arm is None:
        raise ExportError("the collection has no armature")
    joint_of_group = {b.name: int(b[JOINT]) for b in arm.data.bones if JOINT in b}
    arm_inv = arm.matrix_world.inverted()
    for ob in sorted(coll.all_objects, key=lambda o: o.name):
        if ob.type != "MESH" or PART not in ob:
            if ob.type == "MESH":
                info["skipped"].append(ob.name)
            continue
        part = str(ob[PART]).split(":")
        li = int(part[1])
        if not 0 <= li < len(obj["layers"]):
            continue
        lay = obj["layers"][li]
        if part[0] == "skin":
            to_local = arm_inv @ ob.matrix_world
            bm = _Mesh(ob, None if _identity(to_local) else to_local, joint_of_group, info["missing_materials"])
            bm.to_local_changed = bm.to_local is not None
            old = _chain_meshes(lay.get("skin")) + _chain_meshes(lay.get("blend_skin"))
            if _same(bm, old, True):
                continue
            slots = max((len(m.get("blend_shapes") or ()) for m in _chain_meshes(lay.get("blend_skin"))), default=0)
            plain, shaped = _build(bm, nmtl, True, slots, info)
            lay["skin"], lay["blend_skin"] = _chain(plain), _chain(shaped)
            info["skins"].append(li)
        else:
            kind, jn = part[0], int(part[2])
            if not 0 <= jn < len(joints):
                continue
            bone = arm.data.bones.get(ob.parent_bone) if ob.parent_type == "BONE" else None
            if bone is None or JOINT not in bone or int(bone[JOINT]) != jn:
                raise ExportError(f"{ob.name}: it must stay parented to the bone of joint {jn}")
            to_local = Matrix.Translation((0, bone.length, 0)) @ ob.matrix_parent_inverse @ ob.matrix_basis
            bm = _Mesh(ob, None if _identity(to_local) else to_local, joint_of_group, info["missing_materials"])
            bm.to_local_changed = bm.to_local is not None
            chains = lay.get(kind)
            old = _chain_meshes(chains[jn]) if chains and jn < len(chains) else []
            if _same(bm, old, False):
                continue
            plain, shaped = _build(bm, nmtl, False, 0, info)
            if chains is None:
                lay[kind] = chains = [None] * len(joints)
            chains[jn] = _chain(plain + shaped)
            info["rigid"].append(ob.name)
    out = fhgo.write(doc)
    out = _textures(coll, out, info)
    if fhgo.write(fhgo.read(out)) != out:
        raise ExportError("the written model does not read back identically: nothing was saved")
    Path(out_path).write_bytes(out)
    if Path(out_path).resolve() == src.resolve():
        coll[C.SOURCE_HASH] = C.sha1(out)
    info["identical"] = out == data
    return info


def _identity(m: Matrix) -> bool:
    return all(abs(m[r][c] - (1.0 if r == c else 0.0)) < 1e-6 for r in range(4) for c in range(4))


def _textures(coll, data: bytes, info: dict) -> bytes:
    from .scene_io import _textures as scene_textures
    return scene_textures(coll, data, info)


def describe(info: dict) -> str:
    parts = []
    if info.get("skins"):
        parts.append(f"{len(info['skins'])} layer skins rewritten")
    if info.get("rigid"):
        parts.append(f"{len(info['rigid'])} rigid parts rewritten")
    if info.get("textures"):
        parts.append(f"{len(info['textures'])} textures changed")
    text = ", ".join(parts) if parts else "no changes (the file is identical to the original)"
    if info.get("cut_weights"):
        text += f"; {info['cut_weights']} vertices had more than 3 bones: the 3 heaviest were kept"
    if info.get("missing_materials"):
        text += f"; materials not from the file, written as material 0: {', '.join(sorted(info['missing_materials']))}"
    if info.get("skipped"):
        text += f"; meshes not from the file were not written: {', '.join(info['skipped'][:5])}"
    if info.get("source_changed"):
        text += "; note: the original file changed since it was imported"
    return text
