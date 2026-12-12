# RST Smart Italics (Glyphs 4) — Architecture & function reference

A Glyphs.app `FilterWithDialog` plugin (Filter menu) that slants glyphs into italics
with a live edit‑view preview. It shears the outline by the italic angle and, on
apply, restores each glyph's sidebearings along the slant while keeping the advance
intact. Optional extras: a nodes‑at‑extremes cleanup, a Width slider, a Keep stems
slider, and an "Ignore red glyphs" switch. The G4 build adds **Cursivy**: GlyphsCore's optical pre-correction
(Correct contrast / shape / weight), the same routine Glyphs 4's built-in Slanter runs.

All source lives in `Contents/Resources/plugin.py`. This document holds the design
rationale that used to live in long code comments — the code keeps only short notes.

---

## Deploy

This is the Glyphs 4 build (`RSTSmartItalicsG4.glyphsFilter`, bundle id
`com.resettype.smartitalicsg4`, class `SmartItalicsG4Filter`, menu "RST Smart Italics",
its own `com.resettype.smartitalicsg4.*` defaults). It can be installed next to the
Glyphs 3 build without clashing. Install by double-clicking the bundle (or a symlink in
`~/Library/Application Support/Glyphs 4/Plugins/`), clear `__pycache__` after edits,
and fully restart Glyphs.

---

## Key design principles

- **The caller owns `master.italicAngle`.** `_slant_one_layer` never reads or writes
  it. The italic angle is a single per‑master property shared by every glyph, so a
  batch apply must snapshot the pre‑run angle once and set the target once — otherwise
  the first glyph flips the master and every later glyph shears by zero.
- **Relative shear.** Shearing is `tan(target) − tan(current)`, so re‑running (or
  changing the angle) re‑slants from upright instead of compounding.
- **Sidebearings are the invariant.** The angle restores the upright LSB/RSB; Width
  and Keep stems then HOLD those same sidebearings and let only the ADVANCE change.
- **Live preview quirks.** The framework hands `filter()` a layer whose nodes it
  resets each redraw, but it does NOT reset `layer.width`, the background, or the
  guides between redraws. Anything we write to those persists and would accumulate, so
  we snapshot/restore them (background, guides) or cache a stable reference (width).

---

## Module‑level constants

- `WIDTH_MIN/MAX` (50–150 %), `STEM_MIN/MAX` (−100…100 font units; negative thins the
  stems) and `FACTOR_MIN/MAX` (0–1, the Cursivy contrast / shape sliders). Sliders clamp to these; the text fields accept any typed value. Italic angle
  and Stem line (y) are plain fields with no range.
- `KEY_*` — `Glyphs.defaults` keys persisting dialog state.
- `Y_PIVOT` (0.335) — vertical pivot for the preview shear, as a fraction of bbox
  height, so the preview stays roughly centered. Only affects the preview look; the
  apply restores sidebearings afterwards.
- `EPS / MIN_VEC / INFLECT_SAMPLES / CURV_EPS / REQUIRE_STABLE_SIGN` — tuning for the
  nodes‑at‑extremes pruning (axis‑alignment tolerance, sampling, curvature sign).

---


## Offset Curve filter resolution (Keep stems)

Keep stems thickens the vertical stems by offsetting the outline HORIZONTALLY
(`offsetX` only, centered) via Glyphs' built‑in `GlyphsFilterOffsetCurve`. The
selector signature varies across Glyphs versions, so resolution is dynamic:

- `_offset_curve_filter()` — looks up the class LAZILY via `NSClassFromString`
  (caching it). It must be lazy: at plugin import time the class isn't registered yet,
  so an import‑time lookup would stay `None` forever.
- `_offset_args(name, layer, x, drop_error)` — builds the argument list by mapping each
  underscore part of the selector to a value BY NAME (`offsetX`→x, `offsetY`→0,
  `position`→0.5 centered, `makeStroke/autoStroke`→False, caps→0, …), so argument
  order never matters. `drop_error` omits the `(NSError**)error` out‑param, which some
  PyObjC builds bridge as a return value and others require as an explicit arg.
- `_try_offset(target, name, …)` — calls the selector, trying both error forms; returns
  which `drop_error` worked (or None).
- `_offset_layer_horizontal(layer, amount)` — the entry point. Probes candidate
  selector names (and any `offsetLayer_offsetX*` found via `dir`) on the CLASS (class
  methods live on the metaclass, so it scans `type(cls)` too) then on an INSTANCE,
  and CACHES the exact working `(target, name, drop_error)` in `_OFFSET_RESOLVED` so
  the fast path never re‑probes or throws.
- On this build the working selector is
  `offsetLayer:offsetX:offsetY:makeStroke:autoStroke:position:metrics:error:shadow:capStyleStart:capStyleEnd:keepCompatibleOutlines:`
  (a class method) and it needs all 12 args (error NOT dropped).

---

## Cursivy (Glyphs 4 optical correction)

Glyphs 4 ships a built-in *Slanter* filter (compiled, closed source, Georg Seifert). Its
"Cursivy" mode is `-[GSLayer slantX:origin:correctContrast:correctShape:correctThickness:
checkSelection:]` in GlyphsCore: it first runs the pre-correction
`doSlantingCorrectionWithAngle:checkSelection:correctContrast:correctShape:
correctThickness:horizontalStem:verticalStem:center:` and then a plain shear. The
correction pre-distorts the outline so that, after the shear, stems keep their weight,
contrast is compensated and curves keep their shape. We call ONLY the correction (with
explicit stems) and keep our own shear + sidebearing pipeline, so everything else in the
plugin behaves exactly as before.

Facts established by disassembling Glyphs 4.1 (build 4107):
- Angles are in degrees, positive = lean right (same convention as our shear).
- GlyphsCore runs the correction only when |contrast| or |shape| > 0.0001; "Correct
  weight" (thickness factor, fixed 1.0 in Glyphs' UI) alone is a no-op. Both stems must
  be > 1 (`CURSIVY_STEM_MIN`), otherwise nothing happens — silently, like Glyphs.
- The centre for the contrast correction is the bbox centre when |contrast| >= 0.1,
  otherwise the sentinel `2**63` (`CURSIVY_NO_CENTER`).
- Glyphs' dialog negates the contrast factor when the first path is clockwise
  (TrueType direction); `_first_path_is_clockwise` reproduces that.
- Custom-parameter defaults of the Slanter: contrast 0.5, shape 0.5, thickness 1.0.

Functions:
- `_cursivy_available()` — `GSLayer.instancesRespondToSelector_(CURSIVY_SEL_OBJC)`; False
  on Glyphs 3, which disables the UI.
- `_master_stems(master)` — first horizontal / first vertical stem > 1 from
  Font Info > Masters > Stems (`font.stems` metrics + `master.stems` values), mirroring
  `-[GSLayer defaultSettings:verticalStem:]`.
- `_cursivy_correct(layer, angleDeg, hStem, vStem, contrast, shape, thickness)` — the
  PyObjC call, with all the gates above. Returns True if it ran.
- `_cursivy_for_layer(layer, angleDeg, settings)` — resolves "auto" stems from the
  layer's master, applies the direction flip, calls `_cursivy_correct`.
- In `_slant_one_layer` the correction runs right after `shear` is computed and BEFORE
  the shear loop, with `angle = atan(shear)` (the relative shear actually applied), paths
  only. Then the normal pipeline (shear, sidebearing restore, Width, Keep stems, HOLD).
  Like Glyphs' filter it is not idempotent: re-running on an already corrected outline
  corrects again (the relative-shear design only makes the SHEAR idempotent).

Dialog: "Cursivy (optical correction)" master checkbox, "Correct contrast" + factor,
"Correct shape" + factor, "Correct weight", "Stems H / V (u)" fields (empty = auto, the
Font Info values show as placeholders) and a small status line ("Using stems H … / V …",
"No stems … inactive", "Needs Contrast or Shape", or "Needs Glyphs 4"). Cursivy + the
checkboxes + factors persist; the stem overrides reset to auto on every open. Arrow keys
step the factors by 0.1 (Shift 1.0) and the stems by 1 (Shift 10).

- Keep stems (Offset Curve) and Correct weight overlap in purpose; use one or the other.

Export: `cursivy:1; contrast:0.5; shape:0.5; weight:1` (+ `hstem:`/`vstem:` when
overridden). A factor of 0 / `weight:0` disables that part.

---

## Arrow‑key field stepping

`_SIArrowKeyDelegate` (an `NSObject` NSTextField delegate) turns Up/Down into ±1 and
Shift+Up/Down into ±10 on the three numeric fields. It distinguishes Shift by the
field‑editor command name (`moveUpAndModifySelection:` vs `moveUp:`) — no flag query —
and forwards every other delegate message to vanilla's original delegate (via
`respondsToSelector_` + `forwardingTargetForSelector_`) so the normal text callbacks
keep firing. `_selname` normalizes the selector across PyObjC str/bytes bridgings.
Installed by `_installArrowKeys` (delegates kept in `self._arrowDelegates`).

---

## Snapshot / restore helpers

These keep parts of the layer fixed across the LSB/RSB setters (which shift the whole
layer) and across live‑preview redraws:

- `_anchors_iter(layer)` — anchors as a plain list (handles dict/list across versions).
- `_component_center(c, layer)` / `_component_height(c, layer)` — a component's VISUAL
  center / height in parent coords. Try `GSComponent.bounds` first, else derive from the
  base glyph's bounds for this master + the component offset. Center drives the component
  shear and the Width scale; height drives the hanging‑mark size guard (small dot vs main
  shape).
- `_layer_background(layer)` — the background layer only if it has content (reading
  `.background` can lazily create an empty one).
- `_snapshot_positions` / `_restore_positions` — node/anchor/component coordinates of a
  container (used to keep the background fixed as the upright reference).
- `_layer_guides` / `_snapshot_guides` / `_restore_guides` — guide positions + angles.
  Guides ride the LSB/RSB shift like nodes, and the framework doesn't reset them
  between redraws, so without this they crawl left as you drag a slider.
- `_apply_slant_to_guides(container, uprightSnap, shear, yRef)` — slant guides from an
  upright snapshot (see "Slant guides").
- `_revert_node_positions` / `_revert_to_shadow` — copy a pristine shadow layer's
  geometry back onto a previewed layer. Defensive: in current Glyphs the live preview
  leaves the real layer pristine, but this undoes the shear if a version does mutate
  it. Structure always matches because the preview only moves nodes, never adds/removes.

---

## Nodes at extremes (italic cleanup)

Ported from "Nodes At Extremes (Italics)". `_nodes_at_extremes(layer)`:
1. `layer.addNodesAtExtremes(...)`.
2. Removes redundant INTERNAL diagonal‑tangent curve nodes, while keeping: open‑path
   endpoints, non‑smooth ("broken handle") nodes, axis‑aligned tangents, and true
   inflections.

Supporting math: `_vec`, `_cross_z`, `_sign`, `_is_axis_aligned`; on/off‑curve walking
(`_prev_oncurve`, `_next_oncurve`, `_incoming_tangent_vec`, `_outgoing_tangent_vec`);
cubic derivatives and curvature (`_cubic_d1`, `_cubic_d2`, `_curv_indicator`); cubic
extraction around a node (`_get_prev_cubic`, `_get_next_cubic`); inflection detection
(`_stable_side_sign`, `_is_true_inflection_at_join_from_cubics`); and node removal
(`_remove_keep_shape`, `_first_last_oncurve_nodes`, `_is_non_smooth`).

---

## Core slant

### `_pin_sidebearings(layer, anchors, targetLSB, targetRSB, pinWidth=None, keepGuides=True)`
`keepGuides=False` lets the layer's local guides ride the LSB/RSB shift (used when they are
being slanted along with the outline; see "Slant guides").

Sets LSB then RSB (measured ALONG the master italic angle), keeping the background,
guides and anchors put, and re‑pinning anchors to track the outline across the shift.
The LSB/RSB setters shift the whole layer, so it snapshots bg + guides first and
restores them after, and temporarily clears metrics keys so the setters take literal
values.
- `pinWidth` given → force the advance to it afterwards. Used by the upright restore:
  the sheared outline's projected width rounds ~1 unit off the upright bbox width, so
  the restore would inflate the advance by ~1; pinning to the pre‑restore (plain‑shear
  = upright) width undoes that. Critical in the live preview, where the un‑pinned +1
  would accumulate every redraw because the framework persists `layer.width`.
- `pinWidth=None` → the advance is whatever the RSB set produces. Used to HOLD the
  sidebearings while the drawn width changes (Width / Keep stems) — only the advance
  grows/shrinks.

### `_slant_one_layer(layer, targetAngle, currentAngle, capturedSB, stemOffset, widthFactor, uprightGuides=None)`
`uprightGuides` (an upright local‑guide snapshot) opts the layer's guides into slanting; see
"Slant guides".

The per‑layer pipeline:
1. Empty glyph → return.
1b. Cursivy (Glyphs 4): `_cursivy_for_layer` pre-corrects the paths for the shear
   about to be applied (see "Cursivy"); no-op unless enabled + stems available.
2. Shear path nodes, COMPONENT POSITIONS, and anchors by `tan(target) − tan(current)`
   around `Y_PIVOT` — one uniform oblique, which is what an italic slant is. Component
   positions must be sheared too, or composites don't lean: multi‑component glyphs (colon)
   and paths+component glyphs ("!", "?") would keep their components in place while only
   the paths slant. A component is sheared by its VISUAL center (`_component_center`), not
   its origin offset — the origin is usually y=0 while the ink sits higher, so using the
   origin would leave it ~`shear × centerY` too far left. `_component_center` derives the
   center from the base glyph's bounds for this master + the component offset (reliable);
   `GSComponent.bounds` is only a first attempt because it isn't exposed on every Glyphs
   version. This makes composite dots (colon) lean as a group, and Q/Hbar bases and
   accents track the letter.
   - HANGING‑MARK EXCEPTION. A uniform oblique faithfully preserves a component's upright
     horizontal offset from its stroke. For the "!"/"?" dot that is wrong: the dot is a
     small mark sitting in the gap *below* a (often tapered) stem, and its designed offset
     — invisible upright because the fat stem overlaps it — gets exposed by the slant (the
     dot drifts off to the side of the lean). So a SMALL mark hanging BELOW the stroke is
     instead RE‑SEATED onto the stem's slant axis: its center is set to `footCx + shear ×
     (cy − yRef)`, where `footCx` is the x‑center of the paths' bottom band (the stem's
     foot). The dot then sits under the stem, continuing the lean. Detected by:
     `cy < strokeBottomY` (the mark hangs below the paths) AND `_component_height < strokeHeight`
     (it is a small accessory, not a main shape). The size guard is essential — in
     hbar/Hbar the *letter* is the component and the bar is a short, high stroke, so the
     letter is technically "below the bar" but must NOT be re‑seated; without the guard its
     h jumps left onto the bar's foot.
3. If `capturedSB` is given: restore the upright sidebearings via `_pin_sidebearings`
   (pinning the advance), then remember the ACHIEVED `(LSB, RSB)` as `heldSB`.
4. Width: scale paths + components + anchors in X about the bbox center. Scaling X alone
   flattens the slant (a stem at `tan(angle)` becomes `sx·tan(angle)`, so the letter stops
   matching the italic guides/metrics). A compensating shear `comp = shear·(1−sx)` is added
   so the net stem slope stays `sx·shear + shear·(1−sx) = shear` (= the dialog angle). `comp`
   is 0 at sx=1, so Width 100 % is untouched.
5. Keep stems: `_offset_layer_horizontal` (offsetX only; paths only).
6. HOLD: re‑pin `heldSB` with `pinWidth=None`, so Width / Keep stems move only the
   advance, never the sidebearings.

Why HOLD pins the ALONG‑SLANT sidebearings, not the geometric bbox gaps: scaling X
about a vertical line changes the outline's effective slant, so the true italic LSB/RSB
(distance from the slanted margin to the ink) no longer tracks the geometric bbox. An
earlier geometric version held when widening but shifted the spacing when narrowing.
With no Width/Keep stems change, step 6 re‑pins identical values → angle‑only result
is unchanged.

---

## Batch apply — `_apply_to_layers(layers, angle, setItalicAngle, doExtremes, previewShadow, stemOffset, widthFactor, slantGuides=False)`

Runs the real apply over many layers with UI updates suspended:
- Skips empty glyphs (keeps composites — their component positions get sheared).
- Reads each master's pre‑run italic angle ONCE up front (so per‑glyph shears are all
  relative to the original slant).
- For previewed glyphs, reverts geometry from `previewShadow` and captures the
  CORRECT upright sidebearings from the shadow (the live layer's own LSB/RSB cache is
  stale and reports the on‑screen sheared values).
- Phase 1: capture each glyph's upright sidebearings while masters still hold their
  pre‑run angle, then set each involved master's italic angle to the target once.
- Phase 2: `_slant_one_layer` per glyph (relative to its master's pre‑run angle) +
  optional `_nodes_at_extremes`, each wrapped in begin/endUndo.
- If `slantGuides`: passes each layer's upright local‑guide snapshot to `_slant_one_layer`,
  then slants each involved master's GLOBAL guides once (about the baseline).

---

## Slant guides ("Slant guides" checkbox)

Slants the layer's LOCAL guides and the master's GLOBAL guides along with the outline.
- `_apply_slant_to_guides(container, uprightSnap, shear, yRef)` — sets each guide to its
  UPRIGHT state sheared by `shear`: the point shears (`x += shear·(y−yRef)`) and the angle
  transforms with the same shear (`atan2(sin a, cos a + shear·sin a)`), so a vertical guide
  leans and a horizontal one stays put. Computed from the upright snapshot so repeated live
  calls overwrite instead of accumulating.
- LOCAL guides: `_slant_one_layer` slants them from an upright snapshot the caller passes
  (`uprightGuides`), pivoting at the glyph `yRef`; `_pin_sidebearings(keepGuides=False)` then
  lets them ride the LSB/RSB shift, so they track the outline exactly. In the live preview
  `filter()` caches the upright snapshot per (glyph, master) in `_uprightGuidesLocal` and
  passes it each redraw (idempotent); when the option is OFF it restores any previously
  slanted guides from that cache and leaves them fixed.
- GLOBAL (master) guides: slanted live via `_applyLiveGlobalGuides` (cached upright in
  `_uprightGuidesGlobal`, pivot = baseline), tied to the live mechanism so they restore on
  cancel/close, and committed once per master in `_apply_to_layers` on Apply.
- `_restoreLiveGuides` puts both local and global guides back to upright and clears the
  caches; called on dialog close/cancel and before an Apply (so Apply starts upright).

## Show stems (live vertical‑stem overlay)

Draws each vertical stem's width over the edit view, updating with the filter settings, so
the user can dial Keep stems / Cursivy / Width / angle and watch the weights.
- Registered while the dialog is open via `Glyphs.addCallback_forType_(self._drawStems,
  DRAWFOREGROUND)` (added in `start()`, removed on close/cancel/Apply). The bound method is
  stored as `self._drawStemsRef` (a single strong reference): without it the temporary bound
  method is garbage‑collected and the callback silently stops firing, and `removeCallback_`
  wouldn't match a freshly‑created bound method either.
- `_drawStems(layer, info)` — active glyph only. Measures the callback's `layer` DIRECTLY (it
  is already the sheared preview); does NOT use `layer.copy()`, which returns empty bounds in
  this context. Fully defensive (any failure → no overlay).
- `_stemMeasureY(layer)` — returns the "Stem line (y)" field value (`_readStemLine`),
  so the user can drag the measurement height live. (Shear preserves y, so it's valid on the
  sheared layer.)
- `_measureStemWidths(layer, y)` — spans the line from node x‑extents (bounds is flaky in the
  callback), intersects the outline (`intersectionsBetweenPoints_endPoint_`, dropping the
  segment endpoints), sorts the crossings by x and pairs them; each consecutive pair is a
  FILLED span = one vertical stem.
- `_paintStemLabels` — blue rounded "pills" (`NSBezierPath.bezierPathWithRoundedRect…`) with
  white numbers centred on the measurement line, like Glyphs' native readout. Sizes ÷ scale.

---

## The dialog — `SmartItalicsFilter(FilterWithDialog)`

### UI & lifecycle
- `settings()` — builds the vanilla window (angle field, "Set Angle in FontInfo", the
  Cursivy block (master checkbox, Correct contrast / shape checkbox + field + slider,
  Correct weight, Stems H / V, status line), Keep stems field+slider, Width field+slider, "Nodes at Extremes",
  "Slant guides", "Ignore red glyphs", "Show stems", "Stem line (y)" field, and the
  Selection / Master / Font apply buttons), then installs arrow‑key stepping (angle /
  stem / width / stemline / contrast / shape / hstem / vstem).
- `start()` — seeds defaults; FORCES Width=100, Keep stems=0, Nodes‑at‑extremes=off and the stem overrides to auto
  on every open (per‑use, not sticky); angle / Set Angle / Slant guides / Show stems /
  Stem line (y) persist. Inits the upright + guide caches, applies the live angle (+ global
  guides), registers the stem overlay, hides the framework's built‑in OK button, and
  installs the dismissal hooks.

### Live‑angle preview
- `_applyLiveAngle` / `_restoreLiveAngle` — set the current master's italic angle to
  the dialog value while the dialog is open (so the edit view measures sidebearings
  along the slant and preview metrics match the apply), remembering each master's
  original to restore on close. Gated on "Set Angle in FontInfo". `_applyLiveAngle` also
  slants the master's global guides (gated on "Slant guides", via `_applyLiveGlobalGuides`).

### Dismissal (restoring the angle however the dialog closes)
- `installCloseObserver_` / `windowWillClose_` — restore the angle on window close.
- `hookCancelButton_` / `smartItalicsCancel_` — the framework's Cancel often hides
  (not closes) the panel, so the observer may not fire; this reroutes Cancel/Esc
  through a handler that restores the angle, then forwards to the original action.
- Both the close observer and the Cancel handler also call `_restoreLiveGuides` and
  `_removeStemsDrawCallback`, so guides and the overlay are cleaned up however the dialog
  goes away.
- `hideActionButton_` — tries to hide the framework's built‑in OK; on Glyphs 4 the button
  stays visible, which is fine since 2.3: `confirmDialog_` / `cancelDialog_` are overridden
  on the plugin (the dialog's OK / Cancel target the plugin directly), so OK keeps the
  preview + live angle and stops the overlay, Cancel/Esc restores everything.
  `_findButtonByKeyEquiv` finds buttons by their key equivalent.

### Value helpers
`_coerce*/_clamp*/_format*/_read*` for angle, width, stem; `_widthFactor` (% → scale);
`_syncDefaults` (write the dialog state to `Glyphs.defaults`). Formatting rounds for
display (angle 1 decimal, width/stem whole numbers).

### Callbacks
`angleCallback_`, `widthCallback_` / `widthSliderCallback_`, `stemCallback_` /
`stemSliderCallback_`, `stemLineCallback_`,
`cursivyCallback_` and `contrastSliderCallback_` / `shapeSliderCallback_` keep field ↔
slider in sync, sync defaults, (for angle) re‑apply the live angle, and re‑render. `toggleCallback_` handles the two
checkboxes. `_stepField` / `_makeStepper` back the arrow keys.

### Apply path
- `applySelection_` / `applyMaster_` / `applyFont_` → `_runScope(scope)`: resolve the
  target layers BEFORE dismissing (the preview owns the selection), snapshot the
  pristine shadow map, restore the live angle, dismiss the dialog through the framework
  (releases the edit‑view preview lock — a raw close leaves node editing frozen), then
  run `_apply_to_layers`.
- `_previewShadowMap` — `(glyphName, masterId) → independent copy` of each pristine
  shadow layer, captured before dismissal (dismissal re‑shears, and the framework can
  mutate the live shadow during it).
- `_closeDialog` — dismiss via the window controller's `cancelDialog:` (fallbacks:
  click Cancel, or close the window).

### `filter(layer, inEditView, customParameters)` — live preview + export
Reads angle / extremes / keepstems / width / ignorered (and the Cursivy keys, via
`_cursivySettingsFromParameters`) from `customParameters` (export) else the dialog. In the edit‑view preview with "Set Angle" on, it caches the glyph's upright
advance (`self._uprightCache`, keyed by glyph+master) and resets `layer.width` to it
each redraw (undoing the advance‑growth leak so the upright reference stays stable),
captures the upright sidebearings from the pristine bounds, and replicates the apply
via `_slant_one_layer`. Otherwise it just shears. Then optional `_nodes_at_extremes`.

### Export
`generateCustomParameter` emits `angle / extremes / keepstems / width / ignorered` (+ the Cursivy
keys `cursivy / contrast / shape / weight / hstem / vstem` when Cursivy is on) so the slant
can run as a Custom Parameter at export.

---

## Changes in 2.2

- **Show stems overlay no longer survives Apply.** Root cause: `GSApplication` answers the
  ObjC selector `removeCallback:` (a no-op for a Python function), so the old
  `Glyphs.removeCallback_(ref)` "succeeded" and the Python-API fallback never ran. The
  overlay is now registered and removed through `Glyphs.addCallback` /
  `Glyphs.removeCallback(ref, DRAWFOREGROUND)` only, and `_drawStems` also bails out
  unless `self._overlayActive` is set (cleared in `_removeStemsDrawCallback`).
- **Italic angle and Stem line (y)** are plain input fields now (sliders removed, no
  clamping; arrow keys still step them).
- **Correct contrast / Correct shape** got sliders (0–1, like Glyphs' Slanter dialog) that
  mirror the fields; the fields keep two decimals and accept any value.
- **Keep stems removed** (UI, defaults, `keepstems` export key and the whole Offset Curve
  resolution machinery). Correct weight is the corrective now; Width remains the only
  post-shear knob.
- **Ignore red glyphs** (`KEY_IGNORERED`, export key `ignorered:1`): `_apply_to_layers`
  skips glyphs whose colour label is red (`_glyph_is_red`, index 0) and `filter()` returns
  early for them, so the preview shows them upright.
- Dialog height 584. Snapshot of the previous build: `Plugin Backups/SmartItalicsG4V2.1`.

---

## Changes in 2.3

- **Live preview switch** (`KEY_LIVEPREVIEW`, persisted, default on). Off: `filter()`
  returns early in the edit view (the framework has already restored the pristine outline
  each redraw), `_applyLiveAngle` is gated so the master keeps its angle / guides, and
  `livePreviewCallback_` restores both when switching off and re-applies when switching
  on. Apply buttons and export ignore the switch.
- **OK / Cancel cleanup.** The overlay stayed on after the framework's OK because none of
  our hooks ran on that path. `confirmDialog_` and `cancelDialog_` are now overridden on
  the plugin itself (Glyphs 4 wires the dialog buttons to these selectors with the plugin
  as target). OK: stop the overlay, call super (which restores the shadows and re-runs
  `process:` → `filter()` once more, so the guide caches must survive until then), keep
  the live angle / slanted guides (they belong to the applied preview), then drop the
  caches. Cancel / Esc: stop the overlay,
  restore the angle and guides, call super. Our own buttons and the old hooks still work
  (all restore paths are idempotent).
- Dialog height 610. Snapshot of the previous build: `Plugin Backups/SmartItalicsG4V2.2`.

---

## Changes in 2.4

- **Keep stems is back**, exactly as in 2.1 (field + slider, `KEY_STEMOFFSET`, the
  `keepstems` export key and the Offset Curve resolution machinery), between the Cursivy
  block and Width. It runs after the shear and after Width, before the HOLD re-pin, as
  before. The 2.2 note about its removal is superseded. Dialog height 674. Snapshot of
  the previous build: `Plugin Backups/SmartItalicsG4V2.3`.
