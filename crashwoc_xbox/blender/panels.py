"""The "Crash WoC Xbox" panels: a scene material's fields and an instance's settings, as the scene import keeps
them in custom properties (the export writes back what changed)."""
from __future__ import annotations

import bpy

from ..formats.scene import MATERIAL_KEYS

# The fields shown first, with what they mean; the others follow under "More".
MAIN = (
    ("alpha", "Blending: 0 opaque, 1 blend, 2 additive, 3 subtractive"),
    ("atst", "Alpha test (0 off)"),
    ("aref", "Alpha test reference"),
    ("cull", "Culling"),
    ("zmode", "Depth: 0 test and write, 1 test only, 2 write only, 3 none"),
    ("lighting", "Lighting"),
    ("utc", "U: 0 repeat, 1 clamp"),
    ("vtc", "V: 0 repeat, 1 clamp"),
    ("diffuse", "Colour"),
    ("opacity", "Opacity"),
    ("sort", "Sort priority"),
    ("umode", "Texture scroll mode U (0 still, 1 offset, 2 scroll, 3/4 oscillate)"),
    ("vmode", "Texture scroll mode V"),
    ("du", "Offset U"),
    ("dv", "Offset V"),
    ("su", "Scroll U per second"),
    ("sv", "Scroll V per second"),
)


class MATERIAL_PT_crashwoc_xbox(bpy.types.Panel):
    bl_label = "Crash WoC Xbox"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "material"

    @classmethod
    def poll(cls, context):
        mat = context.material
        return mat is not None and "xbox_alpha" in mat

    def draw(self, context):
        mat = context.material
        col = self.layout.column()
        col.label(text="Texture: the image of the material's Image Texture node")
        for key, label in MAIN:
            if "xbox_" + key in mat:
                col.prop(mat, f'["xbox_{key}"]', text=label)
        box = col.box()
        box.label(text="Texture animation (frames: texture numbers, e.g. 3 4 5)")
        for prop, label in (("xbox_texanim_frames", "Frames"), ("xbox_texanim_name", "Name"),
                            ("xbox_texanim_script", "Script")):
            if prop in mat:
                box.prop(mat, f'["{prop}"]', text=label)
        if "xbox_texanim_frames" not in mat:
            box.operator(MATERIAL_OT_crashwoc_xbox_add_texanim.bl_idname)
        more = col.box()
        more.label(text="More")
        shown = {k for k, _ in MAIN}
        for key in MATERIAL_KEYS:
            if key not in shown and "xbox_" + key in mat:
                more.prop(mat, f'["xbox_{key}"]', text=key)


class MATERIAL_OT_crashwoc_xbox_add_texanim(bpy.types.Operator):
    """Give the material a texture animation"""
    bl_idname = "material.crashwoc_xbox_add_texanim"
    bl_label = "Add texture animation"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        mat = context.material
        tex = 0
        for node in (mat.node_tree.nodes if mat.use_nodes else ()):
            if node.type == "TEX_IMAGE" and node.image is not None and "crashwoc_texture" in node.image:
                tex = int(node.image["crashwoc_texture"])
        mat["xbox_texanim_frames"] = str(tex)
        mat["xbox_texanim_name"] = mat.name
        mat["xbox_texanim_script"] = ""
        return {"FINISHED"}


class OBJECT_PT_crashwoc_xbox(bpy.types.Panel):
    bl_label = "Crash WoC Xbox"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "object"

    @classmethod
    def poll(cls, context):
        ob = context.object
        return ob is not None and ("crashwoc_instance" in ob or "crashwoc_spline" in ob or "xbox_special" in ob)

    def draw(self, context):
        ob = context.object
        col = self.layout.column()
        if "crashwoc_spline" in ob:
            col.prop(ob, '["xbox_spline_name"]', text="Spline name")
            return
        if "xbox_special" in ob:
            col.prop(ob, '["xbox_special"]', text="Special name")
        else:
            col.operator(OBJECT_OT_crashwoc_xbox_add_special.bl_idname)
        col.label(text="Disable in Renders: not drawn in the game")
        if "xbox_anim_speed" in ob or (ob.animation_data and ob.animation_data.action):
            box = col.box()
            box.label(text="Animation (the action's delta transforms)")
            if ob.animation_data:
                box.prop(ob.animation_data, "action", text="Action")
            for key in ("speed", "first", "interval", "start", "flags"):
                if f"xbox_anim_{key}" in ob:
                    box.prop(ob, f'["xbox_anim_{key}"]', text=key)


class OBJECT_OT_crashwoc_xbox_add_special(bpy.types.Operator):
    """Give the instance a special name (the name the game and the cutscenes find it by)"""
    bl_idname = "object.crashwoc_xbox_add_special"
    bl_label = "Add special name"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        context.object["xbox_special"] = context.object.name
        return {"FINISHED"}


CLASSES = (MATERIAL_OT_crashwoc_xbox_add_texanim, OBJECT_OT_crashwoc_xbox_add_special, MATERIAL_PT_crashwoc_xbox,
           OBJECT_PT_crashwoc_xbox)
