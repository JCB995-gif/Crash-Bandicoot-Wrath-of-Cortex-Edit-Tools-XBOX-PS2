"""The add-on's menu entries: File > Import and File > Export (scenes and characters)."""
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
    if coll is not None and coll.get(C.KIND) == "scene":
        return coll
    ob = context.active_object
    for c in (ob.users_collection if ob else ()):
        if c.get(C.KIND) == "scene":
            return c
    found = [c for c in bpy.data.collections if c.get(C.KIND) == "scene"]
    return found[0] if len(found) == 1 else None


class IMPORT_OT_crashwoc_ps2_scene(bpy.types.Operator, ImportHelper):
    """Import a Crash Bandicoot: The Wrath of Cortex (PS2) scene"""
    bl_idname = "import_scene.crashwoc_ps2_scene"
    bl_label = "Import PS2 Scene"
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = ".gsc"
    filter_glob: StringProperty(default="*.gsc;*.GSC", options={"HIDDEN"})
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


class EXPORT_OT_crashwoc_ps2_scene(bpy.types.Operator, ExportHelper):
    """Write an imported Crash WoC PS2 scene back: the original file with only what you changed"""
    bl_idname = "export_scene.crashwoc_ps2_scene"
    bl_label = "Export PS2 Scene"
    filename_ext = ".gsc"
    filter_glob: StringProperty(default="*.gsc;*.GSC", options={"HIDDEN"})
    original: StringProperty(name="Original file", subtype="FILE_PATH",
                             description="The file it was imported from (leave empty to use the one remembered "
                                         "at import)")

    def invoke(self, context, event):
        coll = _target_collection(context)
        if coll is None:
            self.report({"ERROR"}, "Select an object of an imported PS2 scene first")
            return {"CANCELLED"}
        src = Path(coll.get(C.SOURCE, "untitled.gsc"))
        self.filepath = str(src.with_name(src.stem + "_edited" + src.suffix))
        return super().invoke(context, event)

    def execute(self, context):
        from . import scene_io
        coll = _target_collection(context)
        if coll is None:
            self.report({"ERROR"}, "Select an object of an imported PS2 scene first")
            return {"CANCELLED"}
        original = bpy.path.abspath(self.original) if self.original else None
        try:
            info = scene_io.export_scene(coll, self.filepath, original)
        except ERRORS as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        self.report({"INFO"}, f"{Path(self.filepath).name}: {scene_io.describe(info)}")
        return {"FINISHED"}


_CHARACTERS: dict = {}  # game folder -> enum items (Blender needs the strings kept alive)


def _game_folder(path: str) -> Path:
    """The game folder of a file picked in it (CHARS.DAT, SYSTEM.CNF, the program), or the folder itself."""
    p = Path(bpy.path.abspath(path)) if path else Path()
    return p if p.is_dir() else p.parent


def _character_items(self, context):
    folder = _game_folder(self.filepath)
    key = str(folder)
    if key not in _CHARACTERS:
        from ..formats import chars
        try:
            game = chars.Game(folder)
            _CHARACTERS[key] = [(str(c.index), f"{c.name or c.file} ({c.index:#04x})", c.model)
                                for c in game.playable()]
        except (OSError, ValueError):
            _CHARACTERS[key] = []
    return _CHARACTERS[key] or [("-1", "Pick a file in the game folder first", "")]


class IMPORT_OT_crashwoc_ps2_character(bpy.types.Operator, ImportHelper):
    """Import a character of Crash Bandicoot: The Wrath of Cortex (PS2): pick a file in the game folder (CHARS.DAT
    or SYSTEM.CNF), then the character"""
    bl_idname = "import_scene.crashwoc_ps2_character"
    bl_label = "Import PS2 Character"
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = ""
    filter_glob: StringProperty(default="CHARS.DAT;SYSTEM.CNF;*.DAT;*.CNF", options={"HIDDEN"})
    character: EnumProperty(name="Character", items=_character_items,
                            description="The character to import (the game's table, with a model in CHARS.DAT)")
    clips: BoolProperty(name="Animations", default=True,
                        description="Import every clip the game plays for the character as an action")
    textures: BoolProperty(name="Textures", default=True, description="Import the textures (packed into the .blend)")

    def execute(self, context):
        from . import character_io
        if self.character in ("", "-1"):
            self.report({"ERROR"}, "No character: pick CHARS.DAT or SYSTEM.CNF in the game folder")
            return {"CANCELLED"}
        try:
            info = character_io.import_character(context, str(_game_folder(self.filepath)), self.character,
                                                 self.clips, self.textures)
        except ERRORS as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        skipped = f"; {len(info['skipped'])} clips not read" if info["skipped"] else ""
        self.report({"INFO"}, f"{info['joints']} joints, {info['parts']} parts, {info['textures']} textures, "
                              f"{info['clips']} clips{skipped}")
        return {"FINISHED"}


def _character_collection(context) -> bpy.types.Collection | None:
    from . import character_io
    return character_io.character_collection(context)


class EXPORT_OT_crashwoc_ps2_character(bpy.types.Operator):
    """Write an imported character back: its model and clips as loose files under their CHARS.DAT paths
    (chars/...), what you did not change as on the disc"""
    bl_idname = "export_scene.crashwoc_ps2_character"
    bl_label = "Export PS2 Character"
    directory: StringProperty(name="Folder", subtype="DIR_PATH",
                              description="Where to write chars/... (e.g. the folder a disc tool extracted)")
    filter_folder: BoolProperty(default=True, options={"HIDDEN"})
    game: StringProperty(name="Game folder", subtype="DIR_PATH",
                         description="The game folder to read the originals from (leave empty to use the one "
                                     "remembered at import)")

    def invoke(self, context, event):
        if _character_collection(context) is None:
            self.report({"ERROR"}, "Select an object of an imported PS2 character first")
            return {"CANCELLED"}
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        from . import character_io
        coll = _character_collection(context)
        if coll is None:
            self.report({"ERROR"}, "Select an object of an imported PS2 character first")
            return {"CANCELLED"}
        game = bpy.path.abspath(self.game) if self.game else None
        try:
            info = character_io.export_character(context, coll, bpy.path.abspath(self.directory), game)
        except ERRORS as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        level = {"WARNING"} if info["lost_roles"] or info["missing_materials"] else {"INFO"}
        self.report(level, character_io.describe(info))
        return {"FINISHED"}


def menu_import(self, context):
    self.layout.operator(IMPORT_OT_crashwoc_ps2_scene.bl_idname, text="Crash WoC PS2 scene (.gsc)")
    self.layout.operator(IMPORT_OT_crashwoc_ps2_character.bl_idname, text="Crash WoC PS2 character (CHARS.DAT)")


def menu_export(self, context):
    self.layout.operator(EXPORT_OT_crashwoc_ps2_scene.bl_idname, text="Crash WoC PS2 scene (.gsc)")
    self.layout.operator(EXPORT_OT_crashwoc_ps2_character.bl_idname, text="Crash WoC PS2 character (chars/...)")


CLASSES = (IMPORT_OT_crashwoc_ps2_scene, EXPORT_OT_crashwoc_ps2_scene, IMPORT_OT_crashwoc_ps2_character,
           EXPORT_OT_crashwoc_ps2_character, *panels.CLASSES)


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
