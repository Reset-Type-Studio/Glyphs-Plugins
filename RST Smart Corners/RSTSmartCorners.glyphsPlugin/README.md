# RST Smart Corners 1.14

Rounded corners you can keep adjusting: a smart corner is stored on a sharp corner node, drawn in blue as it would be built, and only turned into real nodes when you apply it. Works in Glyphs 3 and Glyphs 4 (same bundle).

## Installing

Double-click `RSTSmartCorners.glyphsPlugin` (or drag it onto Glyphs) and restart Glyphs.

## Using it

**Add.** Select one or more sharp corner nodes and choose `Path > RST Smart Corner`. You can also right-click a corner node, or use the **Smart Corner** button in the RST Smart Corners palette. The corner is added to every compatible master at once; each master keeps its own radius and tension. The new corners become the selected blue dots (the nodes are let go), so the arrows adjust them right away.

**Adjust.** Use the select tool (the arrow). Each smart corner shows a blue arc, a dotted guide and a blue dot.

| To | Do |
|---|---|
| Change the radius | Drag the blue dot along the dotted guide (whole units; type the value if you need a fraction) |
| Change the tension | Shift-drag the blue dot |
| Type a value | Click the number (radius) or the `T` label (tension), next to the blue dot; Return applies, Escape cancels. Commas work as decimal points. |
| Nudge the radius | ↑ ↓ (1 unit; with Shift 10) |
| Nudge the tension | → ← (0.05; with Shift 0.5), down to 0 |
| Select several corners | Shift-click dots, or hold Option and drag a rectangle from an empty part of the canvas |
| Select every corner | Double-click a dot. Or Cmd+A: after Glyphs' own steps (all nodes, components, everything, anchors), the next Cmd+A selects every smart corner, and the one after starts over |
| Deselect | Escape, or click elsewhere |

Changes to the selected corners apply to the layer you are on; the other masters keep their own values.

**The palette.** While smart corners are selected (blue dots, or nodes that have one), the RST Smart Corners palette shows their **Radius** and **Tension** and the buttons **Apply** and **Remove**; with nothing selected it folds back to the **Smart Corner** button. Type a value and press Return or Tab; Return hands the keys back to the canvas, Escape cancels. In a field, ↑ ↓ change the radius by 1 (with Shift 10) and the tension by 0.05 (with Shift 0.5). When the selected corners differ, the field is empty and says *Mixed*: a typed value goes to all of them, the arrows move each one from its own value. In a narrow sidebar Radius and Tension take a row each.

**Blue dots or nodes, never both.** Clicking a blue dot lets go of the nodes selected in Glyphs. A plain selection rectangle is Glyphs' own and selects nodes, not dots. While anything else is selected in Glyphs (a node without smart corner, an anchor, a component), Return, Delete and the arrows are Glyphs' keys and the blue dots are let go. With nothing selected but corner nodes that have a smart corner, Return builds them and Delete removes the smart corner, not the node.

**See it.** Hold Space: Glyphs shows its filled preview and the corners appear rounded in it.

**Build.** Return, or **Apply** in the palette, turns the selected corners (or the selected corner nodes) into real nodes on every compatible master. To build every corner of the glyph, select them all first (double-click a dot). A corner is only built if it can be built on all those masters, so the outlines stay compatible; if not, a notification says which master is in the way.

**Masters.** Adding, building and removing reach every master, brace and bracket layer whose outline matches the layer you are on. A master that does not match (other paths or node counts) is left as it is, and a notification names it; an empty master is skipped without a word. If a matching master has no smart corner on that node, the corner is built there with the radius and tension of the layer you are on, and a notification says so. On a backup layer everything stays on that layer: the masters are not touched.

**Remove.** Delete, or **Remove** in the palette, removes the selected smart corners (not the nodes), on every compatible master. To remove all of them from the glyph, select them all first (double-click a dot).

Every one of these is a single step for Undo.

## Good to know

- **"Radius"** is the distance cut from the corner along each side. It equals the radius of the arc only at 90°. Tension 1.0 is a circular arc at any angle; the default is 1.2. Handles never reach past the original corner point, so raising the tension stops making a difference at about 1.8 on a 90° corner and about 1.5 on a very open one.
- **How big a corner can get:** if the node at the other end of a side also has a smart corner, the two share that side (each up to almost half of it); otherwise the corner may use almost the whole side. Applying one corner therefore never shrinks its neighbour.
- **Tension 0** is a straight cut (a chamfer). If every master has tension 0 it is built as one straight segment; if only some do, those get zero-length handles so the masters stay compatible. On an inner corner the cut fills the corner (it adds ink); it does not carve into it.
- **Zoomed out below 200 pt** (the size in Glyphs' zoom field) the dots, guides and numbers would be bigger than the corners themselves, so only the blue arcs are drawn and every click is Glyphs'. Zoom in to drag a dot, or select the corner's node and use the palette.
- The keys and clicks above only work on the canvas with the select tool. Everywhere else (text fields, other tools, other windows) keys and clicks behave as usual. The right-click item is only offered with the select tool; Control-click on a blue dot opens Glyphs' own menu.
- A click on a node or on the outline always goes to Glyphs. The labels sit in a row past the blue dot, clear of the outline, and an open number field follows its label when you zoom or scroll.
- In a glyph that has smart corners, Option + rectangle selects blue dots, so Glyphs' own Option + rectangle (nodes without handles) is not available there.
- A smart corner stays on its node while you edit: move the node, add nodes, reverse the path, move the whole glyph. If its node stops being a sharp corner (for example it becomes smooth), a grey dashed ring marks it until you fix the node or remove the corner.
- **Which corners:** any sharp corner node whose two sides meet at between 10° and 175°, so also a very open one, such as a straight side running into a curve at a slight angle. A wide corner rounds only a little. Nodes flatter than 175° count as a straight run and are left alone.
- Only closed paths with straight or cubic sides. TrueType (quadratic) curves, open paths and components are not supported.
- Glyphs draws the other glyphs of the line (inactive) with the corners still sharp.
- **Smart corners are not exported.** Apply them before exporting.
- **What keeps them and what drops them.** Remove Overlap, Correct Path Direction, Add Extremes, Round Coordinates, Tidy up Paths and copying a layer keep the smart corners. Offset Curve rebuilds the nodes and drops every smart corner of the glyph, and so does RST Change Weight, which uses it: apply the corners before changing the weight.
- A brace layer keeps the radius and tension it was created with; they are not interpolated between the masters.
- **Corners made with 1.12 or earlier keep their curve.** Those versions only drew a circle at 90°. The first time a glyph is shown, the tension of each old corner is replaced by the number that draws the same curve today (1.2 on a 140° corner now reads 1.55; at 90° nothing changes). From then on use 1.13 or later on that font: an older version would read the new number its old way.
- Fonts made with version 1.05 or earlier keep their smart corners: they are moved onto the nodes the first time each glyph is shown or edited.

## For whoever maintains it

- `Contents/Resources/plugin.py`: Glyphs side (menus, keyboard, mouse, drawing, undo, masters).
- `Contents/Resources/smartcorners_geometry.py`: the geometry, plain Python.
- `Contents/Resources/smartcorners_selftest.py`: a check for Glyphs versions without a scripting bridge. Start Glyphs on a throw-away copy of a font (`tests/SCTest.glyphs` is made for it) with `--args -com.resettype.SmartCorners.selftest /path/report.json`; it adds a test glyph and writes the report. `failures` must be 0; lines marked `info` only record what that Glyphs answers.
- Data: each corner is `{"radius", "tension", "formula": 2}` in the node's user data under `com.example.smartCorners.corner`. Data without `formula` was saved by 1.12 or earlier and has its tension converted the first time it is read. Version 1.05 kept a list on the layer under `com.example.smartCorners.corners`; it is converted automatically.
- Tests are in the `tests` folder next to the bundle (see `REVIEW.md` and `REVIEW 1.12.md`).
