# Glyphs Plugins Collection by Reset Type Studio 🧩

A collection of plugins that streamline workflows in **Glyphs App**.

Each plugin lives in its own folder and appears in Glyphs under the name shown below, with an **RST** prefix. Unless noted otherwise, one bundle works in both Glyphs 3 and Glyphs 4.

---

## **Available Plugins**

### **Drawing**

- **🔵 RST Smart Corners** · *Path menu, right-click and a palette*
  - Rounded corners you can keep adjusting. A smart corner is stored on a sharp corner node, drawn in blue as it would be built, and only turned into real nodes when you apply it.
  - Select sharp corner nodes and choose **Path → RST Smart Corner**. The corner is added to every compatible master, and each master keeps its own radius and tension.
  - With the select tool, drag the blue dot to change the radius and Shift-drag it to change the tension. You can also click the numbers to type a value, or nudge with the arrow keys.
  - Return builds the selected corners and Delete removes them. The palette shows the **Radius** and **Tension** of the selected corners, with **Apply** and **Remove** buttons.
  - Hold Space to see the corners rounded in Glyphs' filled preview.
  - Smart corners are not exported: apply them before exporting.
  - The full manual is in [RST Smart Corners/RSTSmartCorners.glyphsPlugin/README.md](RST%20Smart%20Corners/RSTSmartCorners.glyphsPlugin/README.md).

  <img src="images/RSTSmartCorners.png" width="480" alt="RST Smart Corners">

- **🧬 RST Axis Components** · *Palette*
  - Components that show their base glyph at other axis values and stay components. Made for superiors, inferiors and the like: put the figure in as a component, make it smaller, move it up and give it more weight.
  - The palette has one field and one slider per axis for the current master. Values beyond the masters extrapolate. Size and place are set as for any component.
  - In a field, the up and down arrow keys change the value by 1, and by 10 with Shift.
  - **All masters** gives the other masters the same change the current master has. **Reset** turns the component back into a plain one, keeping its size and place.
  - Each component with values points to a helper glyph named `_<glyph>.ax` that does not export. The plugin keeps it up to date when the base glyph changes.
  - A file made with the plugin opens, draws and exports the same without it. Only the palette and the automatic update are missing.
  - Nested axis components are not supported.

  <img src="images/RSTAxisComponents.png" width="640" alt="RST Axis Components">

### **Filters**

- **💪 RST Change Weight** · *Filter menu, Cmd-Shift-B*
  - Makes the selected glyphs bolder or lighter with Glyphs' own Offset Curve, with a live preview.
  - **H weight** and **V weight** set the horizontal and vertical change, linked or separately. **Width %** sets the width of the outline as a percentage of the original.
  - **Lock width** keeps the outline as wide as it was. **Keep height** keeps its height and vertical position.
  - Sidebearings are kept, and anchors follow the outline.
  - **Target** applies the change to the current layer, the current master or all masters.
  - It drops the smart corners of the glyph: apply them first.

  <img src="images/RSTChangeWeight.png" width="640" alt="RST Change Weight">

- **✍️ RST Smart Italics** · *Filter menu*
  - An italic-slant filter with a live preview. It shears the outline by the italic angle and restores the sidebearings of each glyph along the slant, keeping the advance width.
  - **Keep stems** thickens the vertical stems that slanting makes thinner. **Width** scales the outlines without touching the spacing.
  - It can add the nodes at extremes and remove the diagonal ones left after slanting.
  - The Glyphs 4 build adds **Cursivy** (Glyphs' own optical correction, the same as in Filter → Slanter), **Ignore red glyphs** and a switch for the live preview.
  - There are two bundles: `RSTSmartItalics.glyphsFilter` for Glyphs 3 and `RSTSmartItalicsG4.glyphsFilter` for Glyphs 4.

  <img src="images/RSTSmartItalics.png" width="640" alt="RST Smart Italics">

- **📐 RST Transform** · *Filter menu*
  - A transform filter with a live preview, modelled on Glyphs' Transformations dialog.
  - Translate, scale (horizontal and vertical, with a proportional lock), slant and rotate the selected glyphs around the metric line you choose as origin: baseline, descender, x-height, cap height or ascender, or half the height of one of the last three.
  - The number fields accept the arrow keys: up and down change the value by 1, with Shift by 10.
  - Apply to the current selection or to all masters of the selected glyphs.

  <img src="images/RSTTransform.png" width="360" alt="RST Transform">

### **Interface**

- **👁️ RST Palette Manager** · *Works in the sidebar, Window menu*
  - Reorder and hide the palettes of the right sidebar (Window → Palette).
  - Drag a palette by its title to move it.
  - An eye appears at the right end of the title while the pointer is over it: click it to hide the palette. Right-clicking the title offers the same, plus Move Up, Move Down, Move to Top and Move to Bottom.
  - **Window → RST Palette Manager** lists every palette with a tick, to show the hidden ones again. **Show All** and **Reset Order** go back to Glyphs' own layout.
  - The layout is saved and applies to every font window. A hidden palette stays loaded, it is only out of sight.

  <img src="images/RSTPaletteManager.png" width="270" alt="RST Palette Manager">

- **🔤 RST Preview** · *Window menu*
  - A text window that previews masters and instances of several open fonts together, for example Regular and Italic in the same paragraph. It updates by itself while you edit the fonts.
  - Type as in a text editor and give each selection its own master or instance. Bold and Italic follow the style linking set in Font Info.
  - Size, leading, alignment, underline and strikethrough, and a menu to switch OpenType features on and off.
  - Glyphs can be typed by name as in Glyphs: `/name` followed by a space.
  - The **Sample text** menu has pangrams in several languages and the proofing texts by Hoefler&Co. (CC BY-NC-SA 4.0, from https://github.com/hoeflerco/proofs).
  - Right-to-left text and mark positioning are not supported.

  <img src="images/RSTPreview.png" width="640" alt="RST Preview">

### **Teamwork**

- **👥 RST Collab** · *Palette*
  - Work on one font with other people at the same time. One person hosts the font and is the only one who saves it. The others join and edit the same glyphs, one person per glyph at a time.
  - Everybody sees the others' cursor, selection and messages, and where each person is. Click a person to go to the tab they have open, or follow them.
  - Glyph layers, glyph properties (metrics keys, kerning groups, color…) and glyph renames travel to everybody.
  - Sessions run on the local network, or in **Server** mode with a session code through a relay server. In Server mode everything is encrypted between the plugins.
  - There is no server of ours: for Server mode, one person of the team puts a small PHP file on a website of their own, once. **Server → Set up a server…** in the palette saves the file and tests it, and the invitations carry the server to everybody else. More in `RST Collab/server/README.md`.
  - Everybody in a session needs the same version of the plugin and the same version of Glyphs: Glyphs 3 and Glyphs 4 cannot be mixed.
  - Kerning, features and Font Info are not shared yet.

  <img src="images/RSTCollab.png" width="640" alt="RST Collab">

- **⏱️ RST Collector** · *Window menu*
  - Keeps a log of the work done in Glyphs: active minutes per glyph and per node, time spent drawing, spacing and kerning, kerning pairs, undos, glyphs added and removed, work sessions, idle time, font growth, and the menu commands and scripts used.
  - Time only counts while Glyphs is in front and there is activity.
  - It starts recording every time Glyphs starts. **Window → RST Collector → Recording** pauses it until you quit Glyphs.
  - **Report** builds an HTML page with the months and years recorded. **Show Log Folder** opens the folder with the data: one JSON Lines file per person and month, kept on your Mac.
  - **Reset Data…** moves the months you choose to the Trash.

  <img src="images/RSTCollector.png" width="640" alt="RST Collector">

---

## Installation & Usage
1. Download the folder of the plugin you want.
2. Double-click the bundle inside it (`.glyphsPlugin`, `.glyphsFilter` or `.glyphsPalette`), or drag it onto the Glyphs icon. Glyphs copies it to its Plugins folder.
3. Restart Glyphs.

To remove a plugin, choose **Script → Open Scripts Folder**, go to the **Plugins** folder next to it, delete the bundle and restart Glyphs.

Requirements:
- Glyphs 3 or Glyphs 4.
- The Python module for Glyphs: install **Python** from **Window → Plugin Manager → Modules**.
- RST Smart Italics and RST Transform also need the **Vanilla** module, and RST Preview needs **FontTools** for the OpenType features. Both are in the same list.

## Contributions & Feedback
- Found a bug? Have an idea for a new feature?
- Write to Reset Type Studio.

## License
Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.

These plugins are free to use, but they are not open source:

- You may install and use them free of charge, for personal and commercial work. The fonts you make with them are entirely yours.
- You may share complete, unmodified copies free of charge, as long as the license is included.
- You may not modify them, copy their code into other software, or sell them.

The full terms are in the `LICENSE.txt` of each plugin.
