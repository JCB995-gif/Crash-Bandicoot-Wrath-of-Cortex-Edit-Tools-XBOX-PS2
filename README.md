# Crash WoC — Blender add-ons and modding tools

Make custom levels, characters and animations for *Crash Bandicoot: The Wrath of Cortex* in Blender, and play
them in the game. Two Blender add-ons (one for the PS2 version, one for the Xbox version), each with small Windows
programs to put the changed files back into the game.

| Folder | Version of the game | Blender add-on | Windows tools |
|---|---|---|---|
| [`crashwoc-ps2`](crashwoc_ps2/README.md) | PS2 | scenes `.gsc`, characters `.ghg`, animations `.ani` / `.bsa` (from `CHARS.DAT`) | **PS2 Disc**, **RNC Pack** |
| [`crashwoc-xbox`](crashwoc_xbox/README.md) | Xbox (NTSC, PAL, demo) | models `.hgo`, scenes `.nux` / `.nus`, animations `.ani` / `.bsa` | **XBE Patch** |

Each folder's README explains everything in detail.

## Nothing is lost

The add-ons never rebuild a file from Blender. The export opens the original file again and replaces only what
you changed (a mesh you edited, an instance you moved, a texture you painted, a clip you animated); everything
else, including what Blender cannot show, is kept as it was. Before saving, the new file is read back and checked.
Imported and exported without changes, a file comes back byte for byte (checked on the game's own files).

## Install

1. Download `crashwoc_ps2.zip` or `crashwoc_xbox.zip` from the [releases](../../releases) (or zip the
   `crashwoc_ps2` / `crashwoc_xbox` folder yourself).
2. Blender › Edit › Preferences › Add-ons › Install… › choose the zip › enable **Crash WoC PS2** or
   **Crash WoC Xbox**.
3. Use **File › Import** and **File › Export**.

Tested with Blender 3.4. The add-ons are pure Python and need nothing else.

## Windows tools

Separate from the add-ons. Download the `.exe` files from the [releases](../../releases) and run them, or run
the scripts in each folder's `tools/` with Python 3.9+ (standard library only).

- **CrashWoC-PS2-Disc.exe** — unpacks the PS2 disc image (`.bin`/`.cue` or `.iso`) into a folder, with every
  file of `CHARS.DAT`, `ATS.DAT` and `SFX.DAT` as a loose file, and builds a new playable image from it for PCSX2.
  Only the changed files are written again.
- **CrashWoC-PS2-RNC-Pack.exe** — compresses and decompresses the RNC ProPack files of the PS2 version (the
  `.gsc` scenes). The game also reads them uncompressed: this only makes them small again.
- **CrashWoC-XBE-Patch.exe** — patches the Xbox executable (`default.xbe` or `demo.xbe`) so the game loads loose
  files from `Crashdat\` before the `.dat` archives; **Remove patch** gives the original back byte for byte. The
  patched XBE runs on a modded console or in an emulator such as Cxbx-Reloaded.

## From Blender to the game

**PS2**
1. Extract the disc to a folder with **PS2 Disc**.
2. Import a scene (`LEVELS\...\*.GSC`) or a character (`CHARS.DAT` in the folder) in Blender, edit it, export it
   into the folder.
3. Build a new image with **PS2 Disc** and play it in PCSX2.

**Xbox**
1. Patch the game's XBE once with **XBE Patch**.
2. Import a model, scene or animation in Blender, edit it, export it.
3. Put the file in `Crashdat\` with the path it has inside the archive (e.g. `Crashdat\chars\a\crash\crash.hgo`)
   and start the game.

## Formats and tests

`crashwoc_ps2/formats/` and `crashwoc_xbox/formats/` read and write the files without Blender, and each module
documents its format. Each folder's `tests/` holds the tests (`python -m unittest discover tests`) and Blender scripts that import and export every
file of a game folder and check that each comes back unchanged.

No game data is included: you need your own copy of the game.

### AI-Assisted Development

Parts of this project may have been developed with the assistance of AI tools. All AI-assisted contributions are subject to human review and validation.

AI-generated content may contain errors or inaccuracies. The project maintainers retain responsibility for the final implementation and maintenance.
