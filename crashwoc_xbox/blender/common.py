"""Conversions between the game's space and Blender's, shared by the importers and exporters.

The game is Y-up with row vectors (a point times a matrix, the translation in elements 12..14 of a flat 4x4).
Blender is Z-up with column vectors. A game point (x, y, z) is shown in Blender as (x, z, y): the swap is a mirror,
so it also turns every triangle's winding around, which the importers undo by writing triangles as (a, c, b).
Texture rows are stored top first, Blender's v axis points up: v_blender = 1 - v_game.
"""
from __future__ import annotations

import hashlib

import bpy
from mathutils import Matrix

from ..formats import textures as ftex

SWAP = Matrix(((1, 0, 0, 0), (0, 0, 1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))

# Custom properties the importers write and the exporters read.
SOURCE = "crashwoc_source"          # collection: the original file
SOURCE_HASH = "crashwoc_sha1"       # collection: its SHA-1 when imported
KIND = "crashwoc_kind"              # collection: "scene", "model"
OBJECT = "crashwoc_object"          # mesh data: the scene object it was made from
INSTANCE = "crashwoc_instance"      # object: the scene instance it stands for
MATERIAL = "crashwoc_material"      # material: the file's material number
TEXTURE = "crashwoc_texture"        # image: the file's texture number


def point(p) -> tuple:
    return (p[0], p[2], p[1])


def uv(t) -> tuple:
    return (t[0], 1.0 - t[1])


def matrix_to_blender(m) -> Matrix:
    """A game matrix (16 floats, row vectors) as a Blender matrix."""
    col = Matrix(((m[0], m[4], m[8], m[12]), (m[1], m[5], m[9], m[13]),
                  (m[2], m[6], m[10], m[14]), (m[3], m[7], m[11], m[15])))
    return SWAP @ col @ SWAP


def matrix_to_game(b: Matrix) -> list:
    """A Blender matrix as a game matrix (16 floats, row vectors)."""
    col = SWAP @ b @ SWAP
    return [col[r][c] for c in range(4) for r in range(4)]


def sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def image_from_rgba(name: str, w: int, h: int, rgba: bytes) -> bpy.types.Image:
    """An image packed into the .blend (so it travels with it), rows flipped to Blender's bottom-first order."""
    img = bpy.data.images.new(name, w, h, alpha=True)
    row = w * 4
    flipped = b"".join(rgba[(h - 1 - y) * row:(h - y) * row] for y in range(h))
    img.pixels.foreach_set([c / 255.0 for c in flipped])
    img.pack()
    return img


def rgba_from_image(img: bpy.types.Image) -> tuple[int, int, bytes]:
    """An image's pixels as game RGBA bytes (rows top first)."""
    w, h = img.size
    px = [0.0] * (w * h * 4)
    img.pixels.foreach_get(px)
    data = bytes(max(0, min(255, int(round(c * 255.0)))) for c in px)
    row = w * 4
    return w, h, b"".join(data[(h - 1 - y) * row:(h - y) * row] for y in range(h))


def material(name: str, index: int, image: bpy.types.Image | None, blend: bool) -> bpy.types.Material:
    """A material showing its texture times the vertex colour (attribute "Col")."""
    mat = bpy.data.materials.new(name)
    mat[MATERIAL] = index
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    attr = nt.nodes.new("ShaderNodeVertexColor")
    attr.layer_name = "Col"
    attr.location = (-600, 100)
    if image is not None:
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = image
        tex.location = (-600, 400)
        mix = nt.nodes.new("ShaderNodeMixRGB")
        mix.blend_type = "MULTIPLY"
        mix.inputs[0].default_value = 1.0
        mix.location = (-300, 300)
        nt.links.new(tex.outputs["Color"], mix.inputs[1])
        nt.links.new(attr.outputs["Color"], mix.inputs[2])
        nt.links.new(mix.outputs["Color"], bsdf.inputs["Base Color"])
        if blend:
            nt.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
    else:
        nt.links.new(attr.outputs["Color"], bsdf.inputs["Base Color"])
    if blend:
        mat.blend_method = "BLEND"
    bsdf.inputs["Roughness"].default_value = 1.0
    return mat


def replacement(old, w: int, h: int, rgba: bytes):
    """New pixels as a texture of the same kind as old: its type and its mip levels when it had them. A type the
    encoder does not write (16-bit, DXT) becomes 32-bit."""
    t = old.type
    if old.layout == ftex.NUX and t not in (3, 5):
        t = 3
    if old.layout == ftex.HGO and t not in (2, 3, 4, 5):
        t = 3
    levels = old.levels if old.level_count() > 1 else None
    return ftex.encode(w, h, rgba, t, old.layout, levels)


FILE_NORMAL = "crashwoc_normal"     # point attribute: the file's normal (game axes, as stored, even zero)
IMPORT_LNOR = "crashwoc_lnor"       # corner attribute: Blender's normal right after the import


def near(a, b, tol: float) -> bool:
    """Two vectors equal within tol per component; NaN (a few retail files hold it) equals NaN."""
    return all(abs(x - y) <= tol or (x != x and y != y) for x, y in zip(a, b))


def keep_normals(me, file_normals: list) -> None:
    """Remember the file's normals and what Blender made of them, so an export can tell the normals that were
    not touched (and write the file's own values back) from the ones that were changed."""
    a = me.attributes.new(FILE_NORMAL, "FLOAT_VECTOR", "POINT")
    a.data.foreach_set("vector", [x for n in file_normals for x in n])
    me.calc_normals_split()
    ln = [0.0] * (len(me.loops) * 3)
    me.loops.foreach_get("normal", ln)
    b = me.attributes.new(IMPORT_LNOR, "FLOAT_VECTOR", "CORNER")
    b.data.foreach_set("vector", ln)


def loop_normals(me, loop_v: list) -> list:
    """Per loop, its normal in the game's axes: the file's own value where Blender's normal is the one the import
    made, else Blender's current normal. Call after calc_normals_split."""
    n = len(me.loops)
    cur = [0.0] * (n * 3)
    me.loops.foreach_get("normal", cur)
    fa, la = me.attributes.get(FILE_NORMAL), me.attributes.get(IMPORT_LNOR)
    filen = imp = None
    if fa is not None and la is not None and fa.domain == "POINT" and la.domain == "CORNER" \
            and len(fa.data) == len(me.vertices) and len(la.data) == n:
        filen = [0.0] * (len(me.vertices) * 3)
        fa.data.foreach_get("vector", filen)
        imp = [0.0] * (n * 3)
        la.data.foreach_get("vector", imp)
    out = []
    for k in range(n):
        c = (cur[k * 3], cur[k * 3 + 1], cur[k * 3 + 2])
        if imp is not None and near(c, imp[k * 3:k * 3 + 3], 1e-5):
            v = loop_v[k]
            out.append(tuple(filen[v * 3:v * 3 + 3]))
        else:
            out.append((c[0], c[2], c[1]))
    return out
