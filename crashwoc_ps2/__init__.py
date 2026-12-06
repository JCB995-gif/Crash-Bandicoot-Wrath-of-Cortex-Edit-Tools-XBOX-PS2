"""Crash Bandicoot: The Wrath of Cortex (PS2) files in Blender: scenes (.gsc) and their textures, characters (models
.ghg and animations .ani / .bsa of CHARS.DAT). Exports write the original files again with only what was changed.

formats/ reads and writes the files without Blender; blender/ is the add-on."""

bl_info = {
    "name": "Crash WoC PS2",
    "author": "crashwoc-ps2 contributors",
    "version": (1, 1, 0),
    "blender": (3, 4, 0),
    "location": "File > Import / Export",
    "description": "Import and export Crash Bandicoot: The Wrath of Cortex (PS2) scenes, textures and "
                   "characters, without losing anything",
    "category": "Import-Export",
}


def register():
    from .blender import operators
    operators.register()


def unregister():
    from .blender import operators
    operators.unregister()
