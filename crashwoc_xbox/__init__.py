"""Crash Bandicoot: The Wrath of Cortex (Xbox) files in Blender: models (.hgo), scenes (.nux/.nus), animations
(.ani/.bsa) and their textures. Exports write the original file again with only what was changed.

formats/ reads and writes the files without Blender; blender/ is the add-on."""

bl_info = {
    "name": "Crash WoC Xbox",
    "author": "crashwoc-xbox contributors",
    "version": (1, 2, 0),
    "blender": (3, 4, 0),
    "location": "File > Import / Export",
    "description": "Import and export Crash Bandicoot: The Wrath of Cortex (Xbox) models, scenes, animations "
                   "and textures, without losing anything",
    "category": "Import-Export",
}


def register():
    from .blender import operators
    operators.register()


def unregister():
    from .blender import operators
    operators.unregister()
