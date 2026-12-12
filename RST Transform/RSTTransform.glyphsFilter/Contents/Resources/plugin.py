# MenuTitle: RST Transform
# -*- coding: utf-8 -*-
# Version: 2.2
# Description: Live-preview transform filter modelled on Glyphs' native
#   Transformations dialog. Translate (X/Y), scale (independent H/V with a
#   proportional lock), slant and rotate the selected glyphs around a chosen
#   Origin metric line, previewing the result on the current glyph in the Edit
#   View. Lives in the Filter menu as a FilterWithDialog. Numeric fields accept
#   arrow-key nudging (up/down = +-1, Shift+arrows = +-10). Apply to the current
#   selection or to all masters of the selected glyphs.
# Author: Fernando Diaz (Reset Type Studio) with help from AI.
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.

from __future__ import division, print_function, unicode_literals

import math
import objc
import vanilla

from AppKit import NSAffineTransform, NSButton, NSTextField
from Foundation import NSMakeRange, NSNotification

try:
    from GlyphsApp import Glyphs, GSLayer
    from GlyphsApp.plugins import FilterWithDialog
except Exception:
    Glyphs = None
    GSLayer = object
    FilterWithDialog = object


# User-defaults keys for persisting dialog state.
KEY_TX = "com.resettype.transformations2.translateX"
KEY_TY = "com.resettype.transformations2.translateY"
KEY_SCALEH = "com.resettype.transformations2.scaleH"
KEY_SCALEV = "com.resettype.transformations2.scaleV"
KEY_SLANT = "com.resettype.transformations2.slant"
KEY_ROTATE = "com.resettype.transformations2.rotate"
KEY_ORIGIN = "com.resettype.transformations2.origin"
KEY_LOCK = "com.resettype.transformations2.lockScale"

# Origin popup: label -> a function of the master metrics giving the pivot's
# Y position. Mirrors the vertical reference lines of the native dialog.
_ORIGIN_OPTIONS = [
    "Cap Height",
    "½ Cap Height",
    "Ascender",
    "½ Ascender",
    "x-Height",
    "½ x-Height",
    "Baseline",
    "Descender",
]
_DEFAULT_ORIGIN_INDEX = _ORIGIN_OPTIONS.index("½ x-Height")

# Arrow-key command selectors -> step amount. Plain arrows nudge by 1; holding
# Shift turns the arrow into a "...AndModifySelection:" command, mapped to 10.
_ARROW_STEPS = {
    "moveUp:": 1,
    "moveDown:": -1,
    "moveUpAndModifySelection:": 10,
    "moveDownAndModifySelection:": -10,
}


# -------------------------
# Helpers
# -------------------------

def _to_float(value, fallback):
    """Coerce a string/number to float, tolerating unit suffixes like % and °."""
    try:
        return float(value)
    except (TypeError, ValueError):
        pass
    try:
        cleaned = "".join(ch for ch in str(value) if ch in "0123456789+-.eE")
        return float(cleaned)
    except (TypeError, ValueError):
        return fallback


def _associated_master(layer):
    try:
        master = layer.master
        if master is not None:
            return master
    except Exception:
        pass
    font = Glyphs.font
    mid = getattr(layer, "associatedMasterId", None)
    if font and mid:
        for master in font.masters:
            if master.id == mid:
                return master
    return None


def _origin_y(layer, originLabel):
    """Resolve the Origin popup label to a Y pivot from the layer's master."""
    master = _associated_master(layer)
    if master is None:
        return 0.0
    asc = float(master.ascender)
    cap = float(master.capHeight)
    xh = float(master.xHeight)
    desc = float(master.descender)
    table = {
        "Cap Height": cap,
        "½ Cap Height": cap / 2.0,
        "Ascender": asc,
        "½ Ascender": asc / 2.0,
        "x-Height": xh,
        "½ x-Height": xh / 2.0,
        "Baseline": 0.0,
        "Descender": desc,
    }
    return table.get(originLabel, xh / 2.0)


# -------------------------
# Arrow-key-aware text fields
# -------------------------

class _ArrowStepTextField(NSTextField):
    """NSTextField that nudges its numeric value with the up/down arrow keys.

    While a field is being edited, key commands are routed to the field
    editor's delegate (the text field) via ``textView:doCommandBySelector:``.
    We intercept the arrow commands here, change the value, and re-fire the
    field's continuous callback so the live preview updates immediately.
    The ``suffix`` class attribute lets subclasses keep a unit (%, °) attached.
    """

    suffix = ""

    def textView_doCommandBySelector_(self, textView, commandSelector):
        key = commandSelector
        if isinstance(key, bytes):
            key = key.decode("ascii", "ignore")
        delta = _ARROW_STEPS.get(key)
        if delta is not None:
            self._stepValue(delta, textView)
            return True
        return objc.super(_ArrowStepTextField, self).textView_doCommandBySelector_(
            textView, commandSelector
        )

    @objc.python_method
    def _stepValue(self, delta, textView):
        current = _to_float(textView.string(), 0.0)
        newString = "%g%s" % (current + delta, self.suffix)
        self.setStringValue_(newString)
        textView.setString_(newString)
        textView.setSelectedRange_(NSMakeRange(0, len(newString)))

        # Programmatic edits don't post the control-text-changed notification,
        # so drive vanilla's continuous callback by hand to refresh the preview.
        delegate = self.delegate()
        if delegate is not None and delegate.respondsToSelector_(b"controlTextDidChange:"):
            note = NSNotification.notificationWithName_object_(
                "NSControlTextDidChangeNotification", self
            )
            delegate.controlTextDidChange_(note)


class _PercentField(_ArrowStepTextField):
    suffix = "%"


class _DegreeField(_ArrowStepTextField):
    suffix = "°"


class _StepEditText(vanilla.EditText):
    nsTextFieldClass = _ArrowStepTextField


class _PercentEditText(vanilla.EditText):
    nsTextFieldClass = _PercentField


class _DegreeEditText(vanilla.EditText):
    nsTextFieldClass = _DegreeField


# -------------------------
# Core transform logic
# -------------------------

def _transform_one_layer(layer, moveX, moveY, scaleX, scaleY, rotateDeg, slantTan, originLabel):
    """Transform a single layer like the native dialog.

    Vertical pivot is the Origin metric line; horizontal scale/slant are
    anchored at x = 0 (the glyph origin). Rotation pivots on the glyph's
    horizontal centre and the Origin line. Translation is applied last.
    """
    originY = _origin_y(layer, originLabel)

    # Rotation: around (horizontal centre, Origin line). Negative = clockwise.
    if rotateDeg != 0:
        bounds = layer.bounds
        centerX = bounds.origin.x + (bounds.size.width / 2.0)
        layer.applyTransform([1, 0, 0, 1, -centerX, -originY])
        rotation = NSAffineTransform.alloc().init()
        rotation.rotateByDegrees_(-rotateDeg)
        layer.applyTransform(rotation.transformStruct())
        layer.applyTransform([1, 0, 0, 1, centerX, originY])

    # Scale + slant: vertical pivot at the Origin line, horizontal at x = 0.
    if scaleX != 1.0 or scaleY != 1.0 or slantTan != 0:
        layer.applyTransform([1, 0, 0, 1, 0, -originY])
        if scaleX != 1.0 or scaleY != 1.0:
            layer.applyTransform([scaleX, 0, 0, scaleY, 0, 0])
        if slantTan != 0:
            layer.applyTransform([1, 0, slantTan, 1, 0, 0])
        layer.applyTransform([1, 0, 0, 1, 0, originY])

    # Translation.
    if moveX != 0 or moveY != 0:
        layer.applyTransform([1, 0, 0, 1, moveX, moveY])


# -------------------------
# Batch helper (selection / all-masters apply)
# -------------------------

def _revert_to_shadow(layer, shadow):
    """Put back what the layer looked like before the live preview transformed it:
    outline and components, anchors and width (from the framework's shadow copy)."""
    try:
        layer.shapes = [shape.copy() for shape in shadow.shapes]
    except Exception:
        try:
            layer.paths = [path.copy() for path in shadow.paths]
            layer.components = [component.copy() for component in shadow.components]
        except Exception:
            return False
    try:
        layer.anchors = [anchor.copy() for anchor in shadow.anchors]
    except Exception:
        pass
    try:
        layer.width = float(shadow.width)
    except Exception:
        pass
    return True


def _without_undo(layer, action):
    """Run action() without leaving a step in the glyph's undo history."""
    manager = None
    try:
        manager = layer.parent.undoManager()
    except Exception:
        manager = None
    if manager is not None:
        try:
            manager.disableUndoRegistration()
        except Exception:
            manager = None
    try:
        return action()
    finally:
        if manager is not None:
            try:
                manager.enableUndoRegistration()
            except Exception:
                pass


def _apply_to_layers(layers, moveX, moveY, scaleX, scaleY, rotateDeg, slantTan, originLabel, shadows=None):
    """Transform every layer once.

    ``shadows`` maps (glyph name, layer id) to the layer as it was before the live
    preview. The glyph open in the edit view still carries the preview's transform
    when the Selection / Masters buttons run, so it is put back first (without an
    undo step); otherwise it would be transformed twice."""
    font = Glyphs.font
    if not font:
        return 0
    shadows = shadows or {}

    count = 0
    try:
        font.disableUpdateInterface()
    except Exception:
        pass

    try:
        for layer in layers:
            if not isinstance(layer, GSLayer):
                continue

            glyph = layer.parent
            try:
                shadow = shadows.get((glyph.name, layer.layerId))
            except Exception:
                shadow = None
            if shadow is not None:
                _without_undo(layer, lambda: _revert_to_shadow(layer, shadow))

            began = False
            try:
                glyph.beginUndo()
                began = True
            except Exception:
                pass

            _transform_one_layer(layer, moveX, moveY, scaleX, scaleY, rotateDeg, slantTan, originLabel)
            count += 1

            if began:
                try:
                    glyph.endUndo()
                except Exception:
                    pass
    finally:
        try:
            font.enableUpdateInterface()
        except Exception:
            pass

    return count


# -------------------------
# Filter plugin (live preview, Filter menu)
# -------------------------

class Transformations2Filter(FilterWithDialog):

    # The NSView shown in the filter dialog.
    dialog = objc.IBOutlet()

    @objc.python_method
    def settings(self):
        self.menuName = "RST Transform"
        # Glyphs always shows a default action button in the dialog chrome; we
        # hide it in start() so the only actions are Cancel / Selection /
        # Masters. The label is kept only as a harmless fallback.
        self.actionButtonLabel = "Apply"

        width = 284
        height = 300
        self.paletteView = vanilla.Window((width, height))
        g = self.paletteView.group = vanilla.Group((0, 0, width, height))

        m = 18
        labelW = 66                 # right-aligned main label column
        axisX = m + labelW + 4      # small X / Y / arrow markers
        axisW = 16
        fieldX = axisX + axisW + 6
        fieldW = 118
        lockX = fieldX + fieldW + 6
        rowH = 21
        y = 16

        def label(text):
            return vanilla.TextBox((m, y + 2, labelW, 17), text, alignment="right")

        def axis(text):
            return vanilla.TextBox((axisX, y + 2, axisW, 17), text, alignment="center")

        # Translate X / Y
        g.translateLabel = label("Translate")
        g.txAxis = axis("X")
        g.tx = _StepEditText((fieldX, y, fieldW, rowH), "0", callback=self.valueCallback_)
        y += 29
        g.tyAxis = axis("Y")
        g.ty = _StepEditText((fieldX, y, fieldW, rowH), "0", callback=self.valueCallback_)
        y += 31

        # Origin popup
        g.originLabel = label("Origin")
        g.origin = vanilla.PopUpButton(
            (fieldX, y - 1, fieldW, 23), _ORIGIN_OPTIONS, callback=self.originCallback_
        )
        y += 33

        # Scale horizontal (+ lock) / vertical
        g.scaleLabel = label("Scale")
        g.scaleHAxis = axis("↔")
        g.scaleH = _PercentEditText((fieldX, y, fieldW, rowH), "100%", callback=self.scaleHCallback_)
        g.lock = vanilla.Button((lockX, y, 26, rowH), "🔒", callback=self.lockCallback_)
        y += 29
        g.scaleVAxis = axis("↕")
        g.scaleV = _PercentEditText((fieldX, y, fieldW, rowH), "100%", callback=self.valueCallback_)
        y += 31

        # Slant
        g.slantLabel = label("Slant")
        g.slantAxis = axis("↕")
        g.slant = _DegreeEditText((fieldX, y, fieldW, rowH), "0°", callback=self.valueCallback_)
        y += 29

        # Rotate (not in the native dialog; kept from your 2.0)
        g.rotateLabel = label("Rotate")
        g.rotateAxis = axis("↻")
        g.rotate = _DegreeEditText((fieldX, y, fieldW, rowH), "0°", callback=self.valueCallback_)
        y += 37

        # Apply scope buttons
        gap = 10
        half = (width - 2 * m - gap) / 2
        g.applySelection = vanilla.Button(
            (m, y, half, 22), "Selection", callback=self.applySelection_
        )
        g.applyMasters = vanilla.Button(
            (m + half + gap, y, half, 22), "Masters", callback=self.applyMasters_
        )

        self.dialog = g.getNSView()

    @objc.python_method
    def start(self):
        # Seed defaults on first run (identity transform = no change).
        Glyphs.registerDefault(KEY_TX, 0.0)
        Glyphs.registerDefault(KEY_TY, 0.0)
        Glyphs.registerDefault(KEY_SCALEH, 100.0)
        Glyphs.registerDefault(KEY_SCALEV, 100.0)
        Glyphs.registerDefault(KEY_SLANT, 0.0)
        Glyphs.registerDefault(KEY_ROTATE, 0.0)
        Glyphs.registerDefault(KEY_ORIGIN, _DEFAULT_ORIGIN_INDEX)
        Glyphs.registerDefault(KEY_LOCK, True)

        g = self.paletteView.group
        g.tx.set("%g" % _to_float(Glyphs.defaults[KEY_TX], 0.0))
        g.ty.set("%g" % _to_float(Glyphs.defaults[KEY_TY], 0.0))
        g.scaleH.set("%g%%" % _to_float(Glyphs.defaults[KEY_SCALEH], 100.0))
        g.scaleV.set("%g%%" % _to_float(Glyphs.defaults[KEY_SCALEV], 100.0))
        g.slant.set("%g°" % _to_float(Glyphs.defaults[KEY_SLANT], 0.0))
        g.rotate.set("%g°" % _to_float(Glyphs.defaults[KEY_ROTATE], 0.0))

        originIndex = int(_to_float(Glyphs.defaults[KEY_ORIGIN], _DEFAULT_ORIGIN_INDEX))
        if not (0 <= originIndex < len(_ORIGIN_OPTIONS)):
            originIndex = _DEFAULT_ORIGIN_INDEX
        g.origin.set(originIndex)

        self._locked = bool(Glyphs.defaults[KEY_LOCK])
        self._applyLockState()

        # Drop the Glyphs-provided action ("Apply") button. The window may not
        # be fully built yet, so try now and once more on the next run loop.
        self._hideActionButton()
        self.performSelector_withObject_afterDelay_("hideActionButtonLater:", None, 0.0)

        self.update()

    # ---- value reading / syncing ----

    @objc.python_method
    def _readValues(self):
        """Return (moveX, moveY, scaleX, scaleY, rotateDeg, slantTan, originLabel)."""
        g = self.paletteView.group
        moveX = _to_float(g.tx.get(), 0.0)
        moveY = _to_float(g.ty.get(), 0.0)
        scaleH = _to_float(g.scaleH.get(), 100.0)
        scaleV = scaleH if self._locked else _to_float(g.scaleV.get(), 100.0)
        rotate = _to_float(g.rotate.get(), 0.0)
        slant = math.tan(math.radians(_to_float(g.slant.get(), 0.0)))
        originLabel = _ORIGIN_OPTIONS[g.origin.get()]
        return moveX, moveY, scaleH / 100.0, scaleV / 100.0, rotate, slant, originLabel

    @objc.python_method
    def _syncDefaults(self):
        g = self.paletteView.group
        Glyphs.defaults[KEY_TX] = _to_float(g.tx.get(), 0.0)
        Glyphs.defaults[KEY_TY] = _to_float(g.ty.get(), 0.0)
        Glyphs.defaults[KEY_SCALEH] = _to_float(g.scaleH.get(), 100.0)
        Glyphs.defaults[KEY_SCALEV] = _to_float(g.scaleV.get(), 100.0)
        Glyphs.defaults[KEY_SLANT] = _to_float(g.slant.get(), 0.0)
        Glyphs.defaults[KEY_ROTATE] = _to_float(g.rotate.get(), 0.0)
        Glyphs.defaults[KEY_ORIGIN] = g.origin.get()
        Glyphs.defaults[KEY_LOCK] = bool(self._locked)

    # ---- lock handling ----

    @objc.python_method
    def _applyLockState(self):
        g = self.paletteView.group
        g.lock.setTitle("🔒" if self._locked else "🔓")
        g.scaleV.enable(not self._locked)
        if self._locked:
            g.scaleV.set(g.scaleH.get())

    @objc.python_method
    def lockCallback_(self, sender):
        self._locked = not self._locked
        self._applyLockState()
        self._syncDefaults()
        self.update()

    # ---- action-button hiding ----

    def hideActionButtonLater_(self, _sender):
        # ObjC-exposed trampoline for performSelector:withObject:afterDelay:.
        self._hideActionButton()

    @objc.python_method
    def _collectButtons(self, view, out):
        try:
            subviews = view.subviews()
        except Exception:
            return
        for sub in subviews:
            if isinstance(sub, NSButton):
                out.append(sub)
            self._collectButtons(sub, out)

    @objc.python_method
    def _hideActionButton(self):
        try:
            window = self.dialog.window()
        except Exception:
            window = None
        if window is None:
            return
        content = window.contentView()
        if content is None:
            return
        buttons = []
        self._collectButtons(content, buttons)
        for button in buttons:
            try:
                if button.keyEquivalent() == "\r":
                    button.setHidden_(True)
            except Exception:
                pass

    # ---- dialog callbacks ----

    @objc.python_method
    def valueCallback_(self, sender):
        self._syncDefaults()
        self.update()

    @objc.python_method
    def scaleHCallback_(self, sender):
        # When locked, the vertical scale tracks the horizontal value.
        if self._locked:
            self.paletteView.group.scaleV.set(self.paletteView.group.scaleH.get())
        self._syncDefaults()
        self.update()

    @objc.python_method
    def originCallback_(self, sender):
        self._syncDefaults()
        self.update()

    @objc.python_method
    def applySelection_(self, sender):
        self._applyBatch("selection")

    @objc.python_method
    def applyMasters_(self, sender):
        self._applyBatch("masters")

    @objc.python_method
    def _applyBatch(self, scope):
        """Selection / Masters buttons.

        Order matters: (1) work out the target layers and keep a copy of what the
        previewed layers looked like before the preview, (2) close the dialog the
        way Glyphs' own Cancel does, which ends the preview session, (3) transform
        each layer once, starting from its pre-preview state."""
        font = Glyphs.font
        if not font:
            return
        self._syncDefaults()
        params = self._readValues()

        selected = list(font.selectedLayers or [])
        if scope == "selection":
            layers = selected
        else:
            # Every layer of every selected glyph (all masters, brace and bracket layers).
            layers = []
            seen = set()
            for layer in selected:
                glyph = layer.parent
                if glyph is None or objc.pyobjc_id(glyph) in seen:
                    continue
                seen.add(objc.pyobjc_id(glyph))
                layers.extend(list(glyph.layers))

        shadows = self._previewShadows()
        self._closeDialog()
        n = _apply_to_layers(layers, *params, shadows=shadows)
        Glyphs.showNotification("RST Transform", "Done (%d layer(s))" % n)

    @objc.python_method
    def _frameworkValue(self, key):
        # Framework-kept values ("shadowLayers", "layers") via KVC, else attribute.
        for getter in (lambda: self.valueForKey_(key), lambda: getattr(self, key, None)):
            try:
                value = getter()
                if value:
                    return value
            except Exception:
                pass
        return None

    @objc.python_method
    def _previewShadows(self):
        """{(glyph name, layer id): copy of the layer as it was before the live preview}."""
        out = {}
        shadows = self._frameworkValue("shadowLayers")
        layers = self._frameworkValue("layers")
        if not shadows or not layers:
            return out
        for real, shadow in zip(list(layers), list(shadows)):
            try:
                key = (real.parent.name, real.layerId)
            except Exception:
                continue
            try:
                out[key] = shadow.copy()  # an independent copy: closing the dialog may change the original
            except Exception:
                out[key] = shadow
        return out

    @objc.python_method
    def _closeDialog(self):
        """Close the dialog through Glyphs' own Cancel.

        That ends the preview session and Glyphs' modal loop. Closing the window
        directly (as version 2.1 did) left Glyphs stuck in the dialog's modal loop,
        with the edit view frozen, and left the preview applied to the open glyph."""
        try:
            w = self.dialog.window()
        except Exception:
            w = None
        if w is None:
            return
        try:
            controller = w.windowController()
        except Exception:
            controller = None
        if controller is not None and controller.respondsToSelector_("cancelDialog:"):
            try:
                controller.cancelDialog_(None)
                return
            except Exception:
                pass
        buttons = []
        self._collectButtons(w.contentView(), buttons)
        for button in buttons:
            try:
                if button.keyEquivalent() == "\x1b":  # Cancel
                    button.performClick_(None)
                    return
            except Exception:
                pass
        try:
            parent = w.sheetParent()
            if parent is not None:
                parent.endSheet_(w)
            else:
                w.close()
        except Exception:
            pass

    # ---- the actual filter (live preview + export) ----

    @objc.python_method
    def filter(self, layer, inEditView, customParameters):
        if customParameters:
            moveX = _to_float(customParameters.get("translateX", 0.0), 0.0)
            moveY = _to_float(customParameters.get("translateY", 0.0), 0.0)
            scaleX = _to_float(customParameters.get("scaleX", 100.0), 100.0) / 100.0
            scaleY = _to_float(customParameters.get("scaleY", 100.0), 100.0) / 100.0
            rotate = _to_float(customParameters.get("rotate", 0.0), 0.0)
            slant = math.tan(math.radians(_to_float(customParameters.get("slant", 0.0), 0.0)))
            originLabel = customParameters.get("origin", _ORIGIN_OPTIONS[_DEFAULT_ORIGIN_INDEX])
        else:
            moveX, moveY, scaleX, scaleY, rotate, slant, originLabel = self._readValues()

        _transform_one_layer(layer, moveX, moveY, scaleX, scaleY, rotate, slant, originLabel)

    @objc.python_method
    def generateCustomParameter(self):
        scaleH = _to_float(Glyphs.defaults[KEY_SCALEH], 100.0)
        scaleV = scaleH if bool(Glyphs.defaults[KEY_LOCK]) else _to_float(Glyphs.defaults[KEY_SCALEV], 100.0)
        originIndex = int(_to_float(Glyphs.defaults[KEY_ORIGIN], _DEFAULT_ORIGIN_INDEX))
        if not (0 <= originIndex < len(_ORIGIN_OPTIONS)):
            originIndex = _DEFAULT_ORIGIN_INDEX
        return "%s; translateX:%g; translateY:%g; scaleX:%g; scaleY:%g; rotate:%g; slant:%g; origin:%s" % (
            self.__class__.__name__,
            _to_float(Glyphs.defaults[KEY_TX], 0.0),
            _to_float(Glyphs.defaults[KEY_TY], 0.0),
            scaleH, scaleV,
            _to_float(Glyphs.defaults[KEY_ROTATE], 0.0),
            _to_float(Glyphs.defaults[KEY_SLANT], 0.0),
            _ORIGIN_OPTIONS[originIndex],
        )

    @objc.python_method
    def __file__(self):
        return __file__
