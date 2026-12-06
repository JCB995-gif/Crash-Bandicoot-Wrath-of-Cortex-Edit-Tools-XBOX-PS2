"""The "Crash WoC PS2" panels: a material's fields and an instance's settings, a character's bone and locator roles,
as the import keeps them in custom properties (the export writes back what changed)."""
from __future__ import annotations

import bpy

from ..formats.materials import MATERIAL_FIELDS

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
    ("ot", "Drawn sorted by depth (water)"),
    ("diffuse", "Colour"),
    ("opacity", "Opacity"),
    ("umode", "Texture scroll mode U"),
    ("vmode", "Texture scroll mode V"),
    ("du", "Scroll U"),
    ("dv", "Scroll V"),
    ("su", "Scroll U (2)"),
    ("sv", "Scroll V (2)"),
)


class MATERIAL_PT_crashwoc_ps2(bpy.types.Panel):
    bl_label = "Crash WoC PS2"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "material"

    @classmethod
    def poll(cls, context):
        mat = context.material
        return mat is not None and "ps2_alpha" in mat

    def draw(self, context):
        mat = context.material
        col = self.layout.column()
        col.label(text="Texture: the image of the material's Image Texture node")
        for key, label in MAIN:
            if "ps2_" + key in mat:
                col.prop(mat, f'["ps2_{key}"]', text=label)
        box = col.box()
        box.label(text="Texture animation (frames: texture numbers, e.g. 3 4 5)")
        for prop, label in (("ps2_texanim_frames", "Frames"), ("ps2_texanim_name", "Name"),
                            ("ps2_texanim_script", "Script")):
            if prop in mat:
                box.prop(mat, f'["{prop}"]', text=label)
        if "ps2_texanim_frames" not in mat:
            box.operator(MATERIAL_OT_crashwoc_ps2_add_texanim.bl_idname)
        more = col.box()
        more.label(text="More")
        shown = {k for k, _ in MAIN}
        for key, _ in MATERIAL_FIELDS:
            if key not in shown and "ps2_" + key in mat:
                more.prop(mat, f'["ps2_{key}"]', text=key)


class MATERIAL_OT_crashwoc_ps2_add_texanim(bpy.types.Operator):
    """Give the material a texture animation"""
    bl_idname = "material.crashwoc_ps2_add_texanim"
    bl_label = "Add texture animation"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        mat = context.material
        tex = 0
        for node in (mat.node_tree.nodes if mat.use_nodes else ()):
            if node.type == "TEX_IMAGE" and node.image is not None and "crashwoc_texture" in node.image:
                tex = int(node.image["crashwoc_texture"])
        mat["ps2_texanim_frames"] = str(tex)
        mat["ps2_texanim_name"] = mat.name
        mat["ps2_texanim_script"] = ""
        return {"FINISHED"}


class OBJECT_PT_crashwoc_ps2(bpy.types.Panel):
    bl_label = "Crash WoC PS2"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "object"

    @classmethod
    def poll(cls, context):
        ob = context.object
        return ob is not None and ("crashwoc_instance" in ob or "crashwoc_spline" in ob or "ps2_special" in ob)

    def draw(self, context):
        ob = context.object
        col = self.layout.column()
        if "crashwoc_spline" in ob:
            col.prop(ob, '["ps2_spline_name"]', text="Spline name")
            return
        if "ps2_special" in ob:
            col.prop(ob, '["ps2_special"]', text="Special name")
        else:
            col.operator(OBJECT_OT_crashwoc_ps2_add_special.bl_idname)
        col.label(text="Hide in render: hidden in the game")
        if "ps2_anim_speed" in ob or (ob.animation_data and ob.animation_data.action):
            box = col.box()
            box.label(text="Animation (the action's delta transforms)")
            if ob.animation_data:
                box.prop(ob.animation_data, "action", text="Action")
            for key in ("speed", "first", "interval", "start", "flags"):
                if f"ps2_anim_{key}" in ob:
                    box.prop(ob, f'["ps2_anim_{key}"]', text=key)


class OBJECT_OT_crashwoc_ps2_add_special(bpy.types.Operator):
    """Give the instance a special name (the name the game and the cutscenes find it by)"""
    bl_idname = "object.crashwoc_ps2_add_special"
    bl_label = "Add special name"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        context.object["ps2_special"] = context.object.name
        return {"FINISHED"}


ROLE = "ps2_role"  # bone / empty: the original joints (locators) whose places in the game it takes


def _character_armature(ob) -> bool:
    return ob is not None and ob.type == "ARMATURE" and "crashwoc_skeleton" in ob


def _active_bone(context):
    return context.edit_bone if context.mode == "EDIT_ARMATURE" else context.bone


class BONE_PT_crashwoc_ps2(bpy.types.Panel):
    """A character bone's role: which of the original's joints it stands for (head turns and the like)."""
    bl_label = "Crash WoC PS2"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "bone"

    @classmethod
    def poll(cls, context):
        return _character_armature(context.object) and _active_bone(context) is not None

    def draw(self, context):
        b = _active_bone(context)
        col = self.layout.column()
        col.label(text=f"Joint {int(b['crashwoc_joint'])} of the original" if "crashwoc_joint" in b
                  else "A new joint")
        if ROLE in b:
            col.prop(b, f'["{ROLE}"]', text="Role")
        else:
            col.operator(BONE_OT_crashwoc_ps2_add_role.bl_idname)
        col.label(text="Role: the original joints it stands for, comma-separated")


class BONE_OT_crashwoc_ps2_add_role(bpy.types.Operator):
    """Let this bone take the role of one of the original's joints (then type that joint's name)"""
    bl_idname = "armature.crashwoc_ps2_add_role"
    bl_label = "Add role"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        b = _active_bone(context)
        if b is None:
            return {"CANCELLED"}
        b[ROLE] = ""
        return {"FINISHED"}


class OBJECT_PT_crashwoc_ps2_character(bpy.types.Panel):
    """A character's locator (an empty on its armature) and its role, or a note on the armature."""
    bl_label = "Crash WoC PS2 character"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "object"

    @classmethod
    def poll(cls, context):
        ob = context.object
        return _character_armature(ob) or (ob is not None and ob.type == "EMPTY" and _character_armature(ob.parent))

    def draw(self, context):
        ob = context.object
        col = self.layout.column()
        if ob.type == "ARMATURE":
            col.label(text="An action named as a clip (A/RUN, B/IDLE...)")
            col.label(text="is written as that clip; roles: Bone properties.")
            return
        col.label(text=f"Locator {int(ob['crashwoc_locator'])} of the original" if "crashwoc_locator" in ob
                  else "A new locator")
        if ROLE in ob:
            col.prop(ob, f'["{ROLE}"]', text="Role")
        else:
            col.operator(OBJECT_OT_crashwoc_ps2_add_role.bl_idname)


class OBJECT_OT_crashwoc_ps2_add_role(bpy.types.Operator):
    """Let this locator take the role of one of the original's locators (then type that locator's name)"""
    bl_idname = "object.crashwoc_ps2_add_role"
    bl_label = "Add role"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        context.object[ROLE] = ""
        return {"FINISHED"}


CLASSES = (MATERIAL_OT_crashwoc_ps2_add_texanim, OBJECT_OT_crashwoc_ps2_add_special, MATERIAL_PT_crashwoc_ps2,
           OBJECT_PT_crashwoc_ps2, BONE_OT_crashwoc_ps2_add_role, OBJECT_OT_crashwoc_ps2_add_role,
           BONE_PT_crashwoc_ps2, OBJECT_PT_crashwoc_ps2_character)
