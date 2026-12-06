# Crash WoC Xbox — Blender add-on

Import and export the Xbox files of *Crash Bandicoot: The Wrath of Cortex* in Blender, to make custom models,
levels and animations for the Xbox version:

| File | What it is | Import | Export |
|---|---|---|---|
| `.hgo` | character model: skeleton, skinned meshes, rigid parts, face shapes, textures | yes | yes |
| `.nux` / `.nus` | scene: objects, sprites, instances, special points, splines, materials, textures, texture and instance animations | yes | yes |
| `.ani` | skeleton animation | yes | yes |
| `.bsa` | face (blend shape) animation | yes | yes |

Tested with Blender 3.4. The add-on is pure Python and needs nothing else.

## Install

1. Download `crashwoc_xbox.zip` (or zip the `crashwoc_xbox` folder yourself).
2. Blender › Edit › Preferences › Add-ons › Install… › choose the zip › enable **Crash WoC Xbox**.

## Use

**File › Import › Crash WoC Xbox model (.hgo)** — makes a collection named after the file with:
- an armature, one bone per joint, in the bind pose (each bone remembers its joint number);
- one skinned mesh per layer, with a vertex group per joint and a shape key per face shape (`shape_<n>`);
- one mesh per rigid part, parented to its bone;
- the materials, with the textures packed into the .blend.

**File › Import › Crash WoC Xbox scene (.nux/.nus)** — makes a collection named after the file:
- one mesh per scene object (shared by all the places it is used) and one object per instance, where the game puts
  it; instances the game does not draw are disabled in renders;
- objects made of face-on sprites (glows, leaves, snow: they always face the camera) as one quad per sprite, as wide
  and tall as the sprite;
- one curve per spline (camera and character paths);
- one action per instance animation (doors, platforms, fans...), shared by the instances that play it: it keys the
  objects' **delta** location, rotation and scale on every frame (the game uses only an animated instance's
  position, so the object stands there without rotation or scale and the action does the rest);
- materials that show their texture times the vertex colour (attribute `Col`), with the game's settings in the
  **Crash WoC Xbox** panel.

**File › Import › Crash WoC Xbox animation (.ani/.bsa)** — with an object of an imported model selected:
- a `.ani` becomes an action on the armature (location, quaternion rotation and scale of every bone, keyed on
  every frame);
- a `.bsa` becomes an action on the shape keys of each layer (the value of every `shape_<n>`, keyed on every
  frame).

The model's `.hgo` must still be where it was imported from: the animations need its skeleton.

Edit as you like. Models: move vertices, add or delete faces, paint vertex colours (attribute `Col`), change
weights or shape keys, paint the textures, pose and key the bones, key the shape keys. Scenes:
- **Meshes:** move vertices, add or delete faces, paint vertex colours. A new mesh (or a full copy, Shift+D) becomes
  a new object; a linked duplicate (Alt+D) is a new instance of the same object.
- **Sprites:** move, scale, recolour or delete the quads, or add new ones (duplicate a quad); each quad stays one
  sprite of the quad's centre, size and colour. A sprite object can be copied only as a linked duplicate.
- **Instances:** move, rotate, scale, delete, duplicate (a copy of an animated instance keeps its animation);
  *Disable in Renders* hides one in the game.
- **Materials:** the **Crash WoC Xbox** panel (Material properties) shows the game's material settings (blending,
  alpha test, culling, colour, texture scrolling, the rest under *More*). A new material (a copy of one of the
  file's) is added to the file with its settings; its texture is the image of its Image Texture node.
- **Textures:** paint them, or use any new image in a material: it is added to the file (8-bit with a palette when
  it has 256 colours or fewer, else 32-bit; in a `.nux` with its mip levels, and resized to the nearest powers of
  two if its sides are not).
- **Texture animations:** the material panel shows the frames (texture numbers) and the animation's name and
  script; *Add texture animation* adds one to a material.
- **Instance animations:** edit the action's delta location, rotation and scale keys (Graph Editor or Dope
  Sheet); every instance that shares the action changes with it (make it single-user to change one alone). Give a
  still instance an action that keys its delta transforms (a new action, or a copy of one) and it becomes
  animated, playing and repeating. The animation length is the action's last frame. The **Crash WoC Xbox** panel
  (Object properties) shows the action and the speed, start and other settings.
- **Special points** (named instances the game and the cutscenes look up): their name is in the Object panel;
  *Add special name* names an instance, and an empty name removes it.
- **Splines:** move, add or delete points, rename them in the Object panel; a new curve object becomes a new
  spline, a deleted one is removed.

**File › Export › Crash WoC Xbox scene/model** — with an object of the imported collection selected.

**File › Export › Crash WoC Xbox animation** — with an object of the model selected; choose *Skeleton (.ani)* or
*Face (.bsa)*. A new action (one you made rather than imported) needs any animation of the same model as
*Original file*: the model's per-joint animation flags are taken from it.

## Nothing is lost

The export never rebuilds the file from Blender. It opens the original file again (the one imported; another one
can be chosen in the export options) and replaces only what you changed: a mesh you edited, an instance you
moved, a texture you painted, a setting you changed, a bone or a layer you animated. Everything else — including
all the data Blender cannot show — is kept as it was. Before saving, the new file is read back and checked (for a
scene, every object you did not change must read back as before); if the check fails, nothing is saved.
Importing a file and exporting it without changes gives back the same bytes (checked on every model, scene and
animation of the NTSC release, and on every scene of the 2002-07-22 demo).

What the Xbox formats cannot hold, and so changes on the parts you edit:
- at most **3 bones per vertex**: extra weights are dropped (the 3 heaviest are kept and made to sum to 1);
- at most **65,535 vertices** per material in one mesh;
- a vertex with two different UVs (a seam) becomes two vertices;
- a painted texture in a format the add-on does not write (16-bit, DXT) is written back as 32-bit;
- an instance animation you change is sampled on every frame and stored as curves fitted within small
  tolerances; the rotation and scale of an animated instance's object (as opposed to its delta transforms) are
  not used by the game;
- a bone you animate is sampled on every frame and stored as rotation, translation and scale curves fitted
  within small tolerances; shear (from scaling a parent unevenly) cannot be stored.

## In the game

The game loads its files from `.dat` archives. To use a modified file, put it as a loose file in `Crashdat\` (with
the path it has inside the archive, e.g. `Crashdat\chars\a\crash\crash.hgo`) and patch the game executable once so
that it prefers loose files, with **XBE Patch** below.

## XBE Patch (separate program)

`CrashWoC-XBE-Patch.exe` (in the release, or `tools/xbe_patch_gui.pyw` with Python 3.9+) is a small Windows program,
separate from the Blender add-on. Choose the extracted game folder (the one with `default.xbe` or `demo.xbe` and
`Crashdat\`) or an `.xbe`, then **Apply patch**. It recognises the version from the XBE certificate. Each version
was started patched in Cxbx-Reloaded with all its `.dat` archives emptied, loading the game from loose files only:

| Version | File | Patch |
|---|---|---|
| NTSC (USA) | `default.xbe` | yes |
| PAL (Europe) | `default.xbe` | yes |
| Demo (2002-07-22) | `demo.xbe` | yes |

- The original is kept beside it as `default.xbe.orig` (unless you untick the option).
- **Remove patch** gives back the original file byte for byte.
- An unknown version is refused, unless you tick *Try an unsupported version*: it is then patched only if all the
  code it changes is found exactly as in the supported versions.
- A patched XBE no longer carries a valid signature: like any modified XBE, it runs on a modded console or in an
  emulator such as Cxbx-Reloaded.
- When no loose file is there, the game reads its `.dat` archives as before.

The same from the command line: `python tools/xbe_patch.py info|patch|unpatch GAME.xbe` (or the game folder; `-o`
to write elsewhere). No game data is included: the program finds what to change in your own XBE. How the patch
works is described at the top of `tools/xbe_patch.py`.

To build the `.exe` yourself (with PyInstaller installed):
`pyinstaller --onefile --windowed --name CrashWoC-XBE-Patch --paths tools tools/xbe_patch_gui.pyw`.

## Formats

`crashwoc_xbox/formats/` reads and writes the files without Blender (`python -m crashwoc_xbox.formats.hgo FILE`,
`...scene FILE`, `...textures FILE`, `...anim FILE`); each module documents its format. `tests/` holds their tests
and those of the XBE patch (`python -m unittest discover tests`) and `tests/blender_roundtrip.py`, which imports and exports every file of
a game folder in Blender and checks that each comes back unchanged:
`blender -b --factory-startup --python tests/blender_roundtrip.py -- path/to/Crashdat`.
`tests/blender_edit.py` edits one scene in Blender (materials, textures, sprites, instances, special points,
splines, animations) and checks every change in the written file:
`blender -b --factory-startup --python tests/blender_edit.py -- path/to/Crashdat/levels/c/snow_b/snow_b.nux`.
