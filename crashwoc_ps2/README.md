# Crash WoC PS2 — Blender add-on

Import and export the PS2 files of *Crash Bandicoot: The Wrath of Cortex* in Blender, to make custom levels and
characters for the PS2 version:

| File | What it is | Import | Export |
|---|---|---|---|
| `.gsc` | scene: objects, instances, materials, textures | yes | yes |
| `.ghg` | character model (in `CHARS.DAT`): skeleton, skinned meshes, blend shapes, materials, textures | yes | yes |
| `.ani` / `.bsa` | character animations (in `CHARS.DAT`): skeleton clips and face clips | yes | yes |

Tested with Blender 3.4. The add-on is pure Python and needs nothing else.

## Install

1. Download `crashwoc_ps2.zip` (or zip the `crashwoc_ps2` folder yourself).
2. Blender › Edit › Preferences › Add-ons › Install… › choose the zip › enable **Crash WoC PS2**.

## Use

**File › Import › Crash WoC PS2 scene (.gsc)** — makes a collection named after the file:
- one mesh per scene object (shared by all the places it is used) and one object per instance, where the game puts
  it; hidden instances are hidden in renders;
- objects made of face-on sprites (planets, glows, snow: they always face the camera) as one quad per sprite;
- one curve per spline (camera and character paths);
- one action per instance animation (doors, platforms, fans...), shared by the instances that play it: it keys the
  objects' **delta** location, rotation and scale on every frame (the game uses only an animated instance's
  position, so the object stands there without rotation or scale and the action does the rest);
- materials that show their texture times the vertex colour; the vertex colours are in the colour attribute `Col`,
  with the game's full colour as 1.0 (the game allows colours up to twice as bright, which stay above 1.0).

Edit as you like:
- **Meshes:** move vertices, add or delete faces, paint vertex colours. A new mesh (or a full copy, Shift+D) becomes
  a new object; a linked duplicate (Alt+D) is a new instance of the same object.
- **Sprites:** move, scale or delete the quads, or add new ones (duplicate a quad); each quad stays one sprite of
  the quad's centre and size. A sprite object can be copied only as a linked duplicate.
- **Instances:** move, rotate, scale, delete, duplicate; *Disable in Renders* hides one in the game.
- **Materials:** the **Crash WoC PS2** panel (Material properties) shows the game's material settings (blending,
  alpha, colour, flags, the rest under *More*). A new material (a copy of one of the file's) is added to the file
  with its settings; its texture is the image of its Image Texture node.
- **Textures:** paint them, or use any new image in a material: it is added to the file (in the PS2 format that fits
  it best, 4/8-bit with a palette or 32-bit).
- **Texture animations:** the material panel shows the frames (texture numbers) and the animation's settings;
  *Add texture animation* adds one to a material.
- **Instance animations:** edit the action's delta location, rotation and scale keys (Graph Editor or Dope
  Sheet); every instance that shares the action changes with it (make it single-user to change one alone). Give a
  still instance an action that keys its delta transforms (a new action, or a copy of one) and it becomes
  animated, playing and repeating. The animation length is the action's last frame. The **Crash WoC PS2** panel
  (Object properties) shows the action and the speed, start and other settings.
- **Special points** (named instances the game looks up): their name is in the Object panel; *Add special name*
  names an instance, and an empty name removes it.
- **Splines:** move, add or delete points; a new curve object becomes a new spline.

**File › Export › Crash WoC PS2 scene (.gsc)** — with an object of the imported collection selected.

## Nothing is lost

The export never rebuilds the file from Blender. It opens the original file again (the one imported; another one
can be chosen in the export options) and replaces only what you changed: a mesh you edited (written as the game's
own triangle strips), an instance you moved, a texture you painted (in its own format), a setting you changed.
Everything else is kept as it was. Before saving, the new file is read back, and every object you did not change must read back as before; if
not, nothing is saved. Importing a file and exporting it without changes gives back the same bytes (checked on
every scene of the disc).

The scenes on the disc are compressed (RNC). A changed scene is written uncompressed, which the game reads just as
well (see *Compressing scenes again* below to compress it).

What the PS2 format cannot hold, and so changes on the parts you edit:
- texture coordinates are stored in steps of 1/4096, between -8 and 8;
- a vertex with two different UVs (a seam) becomes two vertices;
- an instance animation you change is sampled on every frame and stored as curves fitted within small
  tolerances (the scene's other animations keep their values); the rotation and scale of an animated instance's
  object (as opposed to its delta transforms) are not used by the game;
- collisions and lights are not part of the scene file, or not covered: they stay as they are.

## Characters

The characters are inside `CHARS.DAT` on the disc: each one a model (`.ghg`) and the clips the game plays for it
(`.ani` for the skeleton, `.bsa` for the face), listed in the game program's tables. The add-on reads them from a
game folder: a copy of the disc's files (with `CHARS.DAT`, `SYSTEM.CNF` and the program), or the folder the PS2
Disc tool extracts (below), where `CHARS.DAT`'s entries are loose under `chars\`.

**File › Import › Crash WoC PS2 character (CHARS.DAT)** — pick `CHARS.DAT` or `SYSTEM.CNF` in the game folder,
then the character in the import options (every character with a model, by name and number). It makes a
collection named after the character:
- an armature with a bone per joint, in the model's rest pose; each bone keeps the joint's number and its
  **role** (below);
- the locators (the points the game hangs things on: hands, feet, eyes...) as empties on their bones;
- per layer of the model, a collection with a mesh per part, skinned to the bones, with its normals, UVs, vertex
  colours and blend shapes (shape keys, driven by the armature's `face_<layer>_<n>` properties);
- the materials and textures, as for scenes;
- one action per clip (named as the game names it: `A/RUN`, `B/IDLE`, `F/FALL`...), keyed on every frame at
  30 fps: the bones from the `.ani`, the face properties from the `.bsa`.

Edit as you like:
- **Meshes:** edit, add or delete them, weight them to any bones (at most 8 bones a triangle, as the game draws
  them); new materials and images are added to the model.
- **Skeleton:** move, add, delete or rename bones, or make a new armature from scratch (at most 127 bones).
- **Roles:** the game finds some joints and locators by their number (the head turn, where things are held or
  attached). The **Crash WoC PS2** panel of Bone properties (and Object properties for a locator empty) shows the
  original joint a bone stands for; on a new skeleton, give the bone that should play that part the original's
  name as its *Role* (several names, comma-separated). The export lists every role no bone takes.
- **Animations:** edit the actions, or make new ones named as the clip they replace (`A/RUN`). An action you did not
  change is written as the disc's clip. When the skeleton changed, every clip is made again for the new bones, and
  a clip with no action becomes the rest pose for the original's length.

**File › Export › Crash WoC PS2 character (chars/...)** — with an object of the character selected, choose a
folder: the model and every clip the game loads for the character are written there as loose files under their
`CHARS.DAT` paths (`chars\a\crash\crash.ghg`, `chars\a\crash\a\run.ani`...). Put them in an extracted folder (or
build from the export folder alone) with the PS2 Disc tool to play them.

- As for scenes, nothing is rebuilt from Blender alone: the original model is read again and only what you changed
  is written anew; imported and exported without changes, every file is the disc's, byte for byte (checked on
  every character of the disc). The export reads the originals from the game folder of the import; if you export
  over that folder, choose the original game folder in the export options for the next export.
- Before writing, the model is read back and checked (joints, weights, every clip with a curve set per joint); if
  something does not fit, nothing is written and the export says why.
- Some characters play another's clips: the Crash skeleton character plays all of Crash's.
  When Crash's skeleton changes, his model is written in its place too, since the old one would not fit the new
  clips.
- The shadow shapes of a joint you delete move to the bone nearest them.
- Joints that do not take their parent's scale in the game (such as the tips of Crash's ears) import with
  *Inherit Scale: None*; a new bone set that way is exported the same.

What the format cannot hold, and so changes on the parts you edit:
- a clip made from an action is sampled on whole frames and fitted with curves within small tolerances;
- texture coordinates in steps of 1/4096, as for scenes; vertex weights in the game's steps;
- the `.shd` shadow files are separate and stay as they are.

## Compressing scenes again (RNC Pack)

The scenes on the disc are compressed with RNC ProPack (method 2). The add-on writes a changed scene uncompressed,
and the game reads it uncompressed just as well, so nothing else is needed to play it. A scene is about twice as
big uncompressed, though: to save space again (for example to rebuild a disc image), compress it with the RNC Pack
tool. It is separate from the add-on and needs nothing but Python 3.9+ (standard library only).

`CrashWoC-PS2-RNC-Pack.exe` (in the release, or `tools/rnc_pack_gui.pyw` with Python) is a small Windows program:
add files or a folder (every `.gsc` under it, or the names of the pattern box), choose an output folder, then
**Compress** or **Decompress**. A file already compressed is copied as it is.

The same from the command line:

    python tools/rnc_pack.py pack        IN.gsc OUT.gsc
    python tools/rnc_pack.py unpack      IN.gsc OUT.gsc
    python tools/rnc_pack.py pack-folder IN_DIR OUT_DIR [--glob "*.gsc"] [--jobs N]
    python tools/rnc_pack.py check       FILE...      # pack, unpack again, compare; sizes and ratio

- Every file compressed is decompressed again before it is written, and must give back exactly the input; the
  header holds the sizes and both checksums (CRC-16) as the game's files do.
- The compressed files come out about as small as the original ones (within 0.1% over all the disc's scenes).
- Compressing takes a few seconds per MB of scene; `pack-folder` compresses several files at once.

How the format works is described at the top of `tools/rnc_pack.py`; `tests/test_rnc_pack.py` holds its tests.

To build the `.exe` yourself (with PyInstaller installed):
`pyinstaller --onefile --windowed --name CrashWoC-PS2-RNC-Pack --paths tools tools/rnc_pack_gui.pyw`.

## Playing your changes (PS2 Disc)

The characters, the scripts and the sounds are inside three archives on the disc: `CHARS.DAT`, `ATS.DAT` and
`SFX.DAT`. The PS2 Disc tool unpacks the whole disc into a folder, with every entry of these archives as a loose
file, and builds a playable image again from that folder. It is separate from the add-on and needs nothing but
Python 3.9+ (standard library only, and `rnc_pack.py` next to it).

`CrashWoC-PS2-Disc.exe` (in the release, or `tools/ps2_disc_gui.pyw` with Python) is a small Windows program:
choose the original disc image (`.bin` with its `.cue`, or `.iso`) and a folder, then:
1. **Extract to folder**: every file of the disc, as on the disc (`LEVELS\...`, `STUFF\...`, `SYS\...`,
   `SLES_503.86`), and the archives' entries where the game names them, unpacked (`chars\a\crash\crash.ghg`,
   `ats\...`, `sfx\...`).
2. Change files in the folder: put the scenes exported from Blender in their place, replace models, sounds...
   A file added under `chars\`, `ats\` or `sfx\` becomes a new entry of its archive.
3. **Build new image**: the original image with the files that changed. Play it in PCSX2 (or burn the `.bin`).

The same from the command line:

    python tools/ps2_disc.py info    IMAGE
    python tools/ps2_disc.py extract IMAGE FOLDER
    python tools/ps2_disc.py build   IMAGE FOLDER OUT.iso      # or OUT.bin (+ .cue), from a .bin
    python tools/ps2_disc.py build   IMAGE FOLDER OUT.iso --keep-order
    python tools/ps2_disc.py build   IMAGE FOLDER OUT.iso --no-pack

- Nothing is rebuilt from scratch: the new image is a copy of the original where only the changed files are
  written again, and an archive keeps every entry you did not change byte for byte. Built from an unchanged folder,
  the image is identical to the original. Every archive written is read back and compared before the image is
  saved.
- The folder may also hold only the files you changed (in the same places): what is missing stays as on the disc.
- A changed entry of `CHARS.DAT` is packed with RNC again, as on the disc (unpacked with `--no-pack` or by
  unticking the box: faster, a bit larger; the game reads both).
- A file that grows keeps its place when the files right after it are smaller (they move to the end of the image),
  else it moves to the end itself; the game finds its files by name.
- **Keep the disc's order** (the box, or `--keep-order`): no file moves elsewhere; every file after one that grew
  shifts forward, as on a disc mastered again. Built from an unchanged folder the image is the same.
- **Size:** the game runs from a CD only, so the new image (`.iso`, or `.bin` with its `.cue`) can hold at most
  360,000 sectors, about 700 MB. The original disc uses about 256,000: some 200 MB to spare. A larger image would
  be a DVD to PCSX2 (and to a console), and the game does not start from a DVD: the BIOS does not boot it, and with
  PCSX2's fast boot the game stops at once (the same with the original disc padded past a CD's size). The tool
  refuses to build one.

To build the `.exe` yourself (with PyInstaller installed):
`pyinstaller --onefile --windowed --name CrashWoC-PS2-Disc --paths tools tools/ps2_disc_gui.pyw`.

## Formats

`crashwoc_ps2/formats/` reads and writes the files without Blender (`python -m crashwoc_ps2.formats.scene FILE`,
`...textures FILE`); each module documents its format. `tests/` holds their tests
(`python -m unittest discover tests`) and `tests/blender_roundtrip.py`, which imports and exports every scene of a
game folder in Blender and checks that each comes back unchanged:
`blender -b --factory-startup --python tests/blender_roundtrip.py -- path/to/game/folder`.
`tests/blender_anim_edit.py` edits the instance animations of one scene in Blender (a curve moved, a still instance
animated) and checks the written file:
`blender -b --factory-startup --python tests/blender_anim_edit.py -- path/to/LEVELS/A/AVALANCH/AVALANCH.GSC`.
`tests/blender_characters.py` imports every character of a game folder (with all its clips) and exports it
unchanged: every file must be the disc's. `tests/blender_custom.py` replaces Crash with a character made in Blender
(a skeleton of its own, a new mesh, material, texture and clips) and checks what is written:
`blender -b --factory-startup --python tests/blender_custom.py -- path/to/game/folder path/to/out`.
The character tests of `tests/test_ghg.py` and `tests/test_anim.py` read the disc's models and clips when the
environment variable `CRASHWOC_PS2_GAME` names a game folder.
