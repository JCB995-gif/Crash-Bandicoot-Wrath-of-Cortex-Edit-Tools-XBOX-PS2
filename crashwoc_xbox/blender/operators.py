"""The add-on's menu entries: File > Import and File > Export."""
from __future__ import annotations

from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper

from . import common as C
from . import panels

ERRORS = (OSError, ValueError, KeyError, IndexError)


def _target_collection(context) -> bpy.types.Collection | None:
    """The collection to export: the active one, else the one holding the active object, if it was imported."""
    coll = context.view_layer.active_layer_collection.collection
    if coll is not None and C.KIND in coll:
        return coll
    ob = context.active_object
    for c in (ob.users_collection if ob else ()):
        if C.KIND in c:
            return c
    found = [c for c in bpy.data.collections if C.KIND in c]
    return found[0] if len(found) == 1 else None


class IMPORT_OT_crashwoc_xbox_scene(bpy.types.Operator, ImportHelper):
    """Import a Crash Bandicoot: The Wrath of Cortex (Xbox) scene"""
    bl_idname = "import_scene.crashwoc_xbox_scene"
    bl_label = "Import Xbox Scene"
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = ".nux"
    filter_glob: StringProperty(default="*.nux;*.nus", options={"HIDDEN"})
    textures: BoolProperty(name="Textures", description="Import the textures (packed into the .blend)",
                           default=True)

    def execute(self, context):
        from . import scene_io
        try:
            info = scene_io.import_scene(context, self.filepath, self.textures)
        except ERRORS as e:
            self.report({"ERROR"}, f"{Path(self.filepath).name}: {e}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"{info['objects']} objects, {info['instances']} instances, "
                              f"{info['textures']} textures")
        return {"FINISHED"}


class IMPORT_OT_crashwoc_xbox_model(bpy.types.Operator, ImportHelper):
    """Import a Crash Bandicoot: The Wrath of Cortex (Xbox) character model"""
    bl_idname = "import_scene.crashwoc_xbox_model"
    bl_label = "Import Xbox Model"
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = ".hgo"
    filter_glob: StringProperty(default="*.hgo", options={"HIDDEN"})
    textures: BoolProperty(name="Textures", description="Import the textures (packed into the .blend)",
                           default=True)

    def execute(self, context):
        from . import model_io
        try:
            info = model_io.import_model(context, self.filepath, self.textures)
        except ERRORS as e:
            self.report({"ERROR"}, f"{Path(self.filepath).name}: {e}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"{info['joints']} joints, {info['layers']} layers, {info['rigid']} rigid parts, "
                              f"{info['textures']} textures")
        return {"FINISHED"}


class EXPORT_OT_crashwoc_xbox(bpy.types.Operator, ExportHelper):
    """Write an imported Crash WoC Xbox scene or model back: the original file with only what you changed"""
    bl_idname = "export_scene.crashwoc_xbox"
    bl_label = "Export Xbox Scene/Model"
    filename_ext = ""
    filter_glob: StringProperty(default="*.nux;*.nus;*.hgo", options={"HIDDEN"})
    original: StringProperty(name="Original file", subtype="FILE_PATH",
                             description="The file it was imported from (leave empty to use the one remembered "
                                         "at import)")

    def invoke(self, context, event):
        coll = _target_collection(context)
        if coll is None:
            self.report({"ERROR"}, "Select an object of an imported Xbox scene or model first")
            return {"CANCELLED"}
        src = Path(coll.get(C.SOURCE, "untitled"))
        self.filepath = str(src.with_name(src.stem + "_edited" + src.suffix))
        return super().invoke(context, event)

    def check(self, context):
        return False  # keep the name as typed: the extension depends on the file

    def execute(self, context):
        coll = _target_collection(context)
        if coll is None:
            self.report({"ERROR"}, "Select an object of an imported Xbox scene or model first")
            return {"CANCELLED"}
        kind = coll[C.KIND]
        original = bpy.path.abspath(self.original) if self.original else None
        try:
            if kind == "scene":
                from . import scene_io as io
                info = io.export_scene(coll, self.filepath, original)
            else:
                from . import model_io as io
                info = io.export_model(coll, self.filepath, original)
        except ERRORS as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        self.report({"INFO"}, f"{Path(self.filepath).name}: {io.describe(info)}")
        return {"FINISHED"}


class IMPORT_OT_crashwoc_xbox_anim(bpy.types.Operator, ImportHelper):
    """Import a Crash WoC Xbox animation onto an imported model: a .ani as an action on its armature, a .bsa as
    shape key actions"""
    bl_idname = "import_scene.crashwoc_xbox_anim"
    bl_label = "Import Xbox Animation"
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = ".ani"
    filter_glob: StringProperty(default="*.ani;*.bsa", options={"HIDDEN"})

    def execute(self, context):
        from . import anim_io
        try:
            info = anim_io.import_anim(context, self.filepath)
        except (anim_io.AnimError, *ERRORS) as e:
            self.report({"ERROR"}, f"{Path(self.filepath).name}: {e}")
            return {"CANCELLED"}
        what = f"{info['joints']} joints" if info["kind"] == "ani" else f"{info['layers']} layers"
        self.report({"INFO"}, f"{what}, {info['frames']} frames")
        return {"FINISHED"}


class EXPORT_OT_crashwoc_xbox_anim(bpy.types.Operator, ExportHelper):
    """Write the animation of an imported Crash WoC Xbox model: the original file with only what you changed"""
    bl_idname = "export_scene.crashwoc_xbox_anim"
    bl_label = "Export Xbox Animation"
    filename_ext = ""
    filter_glob: StringProperty(default="*.ani;*.bsa", options={"HIDDEN"})
    kind: EnumProperty(name="Animation", items=(
        ("ani", "Skeleton (.ani)", "The armature's action"),
        ("bsa", "Face (.bsa)", "The shape key actions of the model's layers")), default="ani")
    original: StringProperty(name="Original file", subtype="FILE_PATH",
                             description="The animation it was imported from (leave empty to use the one "
                                         "remembered at import); for a new animation, any animation of the model")

    def _source(self, context):
        from . import anim_io
        coll = anim_io.model_collection(context)
        if coll is None:
            return None, None
        for ob in coll.objects:
            data = ob.data if self.kind == "ani" and ob.type == "ARMATURE" else                 (ob.data.shape_keys if self.kind == "bsa" and ob.type == "MESH" else None)
            ad = getattr(ob if self.kind == "ani" else data, "animation_data", None)
            if ad and ad.action is not None:
                return coll, ad.action
        return coll, None

    def invoke(self, context, event):
        from . import anim_io
        coll = anim_io.model_collection(context)
        if coll is None:
            self.report({"ERROR"}, "Select an object of an imported Xbox model first")
            return {"CANCELLED"}
        arm = next((o for o in coll.objects if o.type == "ARMATURE"), None)
        if not (arm and arm.animation_data and arm.animation_data.action):
            self.kind = "bsa"
        coll, act = self._source(context)
        src = Path(act.get(C.SOURCE, "") if act else "") if act and act.get(C.SOURCE) else             Path(coll.get(C.SOURCE, "untitled")).with_suffix("." + self.kind)
        self.filepath = str(src.with_name(src.stem + "_edited" + src.suffix))
        return super().invoke(context, event)

    def check(self, context):
        return False

    def execute(self, context):
        from . import anim_io
        coll = anim_io.model_collection(context)
        if coll is None:
            self.report({"ERROR"}, "Select an object of an imported Xbox model first")
            return {"CANCELLED"}
        original = bpy.path.abspath(self.original) if self.original else None
        try:
            fn = anim_io.export_joint_anim if self.kind == "ani" else anim_io.export_face_anim
            info = fn(context, coll, self.filepath, original)
        except (anim_io.AnimError, *ERRORS) as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        self.report({"INFO"}, f"{Path(self.filepath).name}: {anim_io.describe(info)}")
        return {"FINISHED"}


def menu_import(self, context):
    self.layout.operator(IMPORT_OT_crashwoc_xbox_scene.bl_idname, text="Crash WoC Xbox scene (.nux/.nus)")
    self.layout.operator(IMPORT_OT_crashwoc_xbox_model.bl_idname, text="Crash WoC Xbox model (.hgo)")
    self.layout.operator(IMPORT_OT_crashwoc_xbox_anim.bl_idname, text="Crash WoC Xbox animation (.ani/.bsa)")


def menu_export(self, context):
    self.layout.operator(EXPORT_OT_crashwoc_xbox.bl_idname, text="Crash WoC Xbox scene/model (.nux/.nus/.hgo)")
    self.layout.operator(EXPORT_OT_crashwoc_xbox_anim.bl_idname, text="Crash WoC Xbox animation (.ani/.bsa)")


CLASSES = (IMPORT_OT_crashwoc_xbox_scene, IMPORT_OT_crashwoc_xbox_model, IMPORT_OT_crashwoc_xbox_anim,
           EXPORT_OT_crashwoc_xbox, EXPORT_OT_crashwoc_xbox_anim, *panels.CLASSES)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.TOPBAR_MT_file_import.append(menu_import)
    bpy.types.TOPBAR_MT_file_export.append(menu_export)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(menu_export)
    bpy.types.TOPBAR_MT_file_import.remove(menu_import)
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
