"""Readers and writers of the Xbox file formats of Crash Bandicoot: The Wrath of Cortex, in pure Python (standard
library only). Every module turns a file into plain data (dicts, lists, numbers, bytes) and back, byte-identical for
the retail files, and can be run as a command (python -m crashwoc_xbox.formats.<module> FILE) for a summary.

    hgo        character models (.hgo): skeleton, layers of skinned and rigid meshes, blend shapes, materials,
               texture animations, locators, shadow volumes
    scene      scenes (.nux, and the .nus leftovers): geometry objects, instances, special objects, splines,
               instance animations, materials, texture animations
    textures   the texture sets inside .hgo, .nux and .nus files: decode to RGBA, encode, PNG export and import
    png        PNG encoding and decoding and a palette quantiser, without a library
    anim       joint animations (.ani) and face / blend-shape animations (.bsa), the same files as on the PS2: read,
               write, the game's curve values, posing a skeleton (local and world joint matrices per frame) and
               turning per-frame poses back into curves
"""
