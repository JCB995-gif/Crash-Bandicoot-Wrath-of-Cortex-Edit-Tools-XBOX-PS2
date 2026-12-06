"""Readers and writers of the PS2 file formats of Crash Bandicoot: The Wrath of Cortex, in pure Python (standard
library only). Unchanged data is written back byte for byte, and the modules that have a summary can be run as a
command (python -m crashwoc_ps2.formats.<module> FILE).

    rnc        RNC ProPack method 2 decompression (the disc's scenes are packed)
    blocks     the block list of a scene (NU20)
    scene      scenes (.gsc): read, materials, instances, specials, names, splines, texture animations, objects
               replaced or added, written back
    geometry   the objects' geoms: VIF DMA chains, OT batches and face-on sprites decoded and encoded
    materials  the material records, field by field
    textures   the native texture records of scenes and .ghg models: decode to RGBA (GS swizzle, CLUT), replace
               in place or as a new record
    png        PNG encoding and decoding and a palette quantiser, without a library
"""
