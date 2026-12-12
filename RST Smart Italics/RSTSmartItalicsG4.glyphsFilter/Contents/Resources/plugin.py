# MenuTitle: RST Smart Italics
# -*- coding: utf-8 -*-
# Version: 2.4
# Description: Italic-slant filter with live preview (Glyphs 4 build). Shears the outline
#   by the italic angle and restores each glyph's sidebearings along the slant while
#   keeping the advance intact. Optional Cursivy (GlyphsCore's optical correction:
#   contrast / shape / weight, the same routine as Filter > Slanter), Keep stems and
#   Width sliders, nodes-at-extremes cleanup, "Ignore red glyphs" and a live-preview
#   switch.
#   Design notes: ../../ARCHITECTURE.md (bundle root).
# Author: Fernando Díaz (Reset Type Studio) with help from AI.
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.

from __future__ import division, print_function, unicode_literals

import math
import objc
import vanilla

try:
    from GlyphsApp import Glyphs, GSLayer, GSCURVE, GSOFFCURVE
    from GlyphsApp.plugins import FilterWithDialog
except Exception:
    Glyphs = None
    GSLayer = object
    GSCURVE = None
    GSOFFCURVE = None
    FilterWithDialog = object

# Restore the master italic angle when the dialog closes (live-angle preview).
try:
    from Foundation import NSNotificationCenter
except Exception:
    NSNotificationCenter = None
try:
    from AppKit import NSWindowWillCloseNotification
except Exception:
    NSWindowWillCloseNotification = "NSWindowWillCloseNotification"
try:
    from AppKit import NSApplication
except Exception:
    NSApplication = None
try:
    from Foundation import NSObject
except Exception:
    NSObject = object

# Edit-view drawing for the live stem-measurement overlay (Feature: Show stems).
try:
    from GlyphsApp import DRAWFOREGROUND
except Exception:
    DRAWFOREGROUND = "DrawForeground"
try:
    from Foundation import NSMakePoint, NSMakeRect, NSString
except Exception:
    NSMakePoint = None
    NSMakeRect = None
    NSString = None
try:
    from AppKit import (
        NSColor,
        NSFont,
        NSFontAttributeName,
        NSForegroundColorAttributeName,
        NSBezierPath,
    )
except Exception:
    NSColor = None
    NSFont = None
    NSFontAttributeName = "NSFont"
    NSForegroundColorAttributeName = "NSColor"
    NSBezierPath = None

# Keep stems uses Glyphs' Offset Curve filter; look it up LAZILY (the filter classes
# aren't registered at plugin import time). See ARCHITECTURE.md for the full story.
try:
    from Foundation import NSClassFromString
except Exception:
    NSClassFromString = None

_OffsetCurveFilter = None


def _offset_curve_filter():
    global _OffsetCurveFilter
    if _OffsetCurveFilter is None and NSClassFromString is not None:
        try:
            _OffsetCurveFilter = NSClassFromString("GlyphsFilterOffsetCurve")
        except Exception:
            _OffsetCurveFilter = None
    return _OffsetCurveFilter


# Candidate selector spellings across Glyphs versions, probed by name (getattr resolves
# a selector even when dir() doesn't list it). The first is the one this build uses.
_OFFSET_SELECTOR_CANDIDATES = (
    "offsetLayer_offsetX_offsetY_makeStroke_autoStroke_position_metrics_error_shadow_capStyleStart_capStyleEnd_keepCompatibleOutlines_",
    "offsetLayer_offsetX_offsetY_makeStroke_position_metrics_error_shadow_capStyleStart_capStyleEnd_keepCompatibleOutlines_",
    "offsetLayer_offsetX_offsetY_makeStroke_autoStroke_position_metrics_error_shadow_",
    "offsetLayer_offsetX_offsetY_makeStroke_autoStroke_position_error_shadow_",
    "offsetLayer_offsetX_offsetY_makeStroke_position_error_shadow_",
    "offsetLayer_offsetX_offsetY_makeStroke_autoStroke_position_error_",
    "offsetLayer_offsetX_offsetY_makeStroke_position_error_",
)

# Cached resolution: None = unprobed, False = nothing works, or (target, name,
# drop_error) where target is "cls" or a cached instance.
_OFFSET_RESOLVED = None


def _offset_args(name, layer, x, drop_error):
    """Build the argument list for selector `name`, mapping each underscore part to a
    value BY NAME so order never matters. When `drop_error` is True the (NSError **)
    out-param is omitted (PyObjC bridges it as a return value on some builds)."""
    valmap = {
        "offsetLayer": layer,
        "offsetX": x,
        "offsetY": 0.0,
        "makeStroke": False,
        "autoStroke": False,
        "position": 0.5,          # centered: symmetric outset on both sides
        "metrics": None,
        "shadow": None,
        "capStyleStart": 0,
        "capStyleEnd": 0,
        "keepCompatibleOutlines": False,
    }
    args = []
    for p in name.split("_"):
        if not p:
            continue
        if p == "error" and drop_error:
            continue
        args.append(valmap.get(p, None))
    return args


def _try_offset(target, name, layer, x, drop_error_pref=None):
    """Call selector `name` on `target` (class or instance). Returns the `drop_error`
    value of the form that ran without raising, or None if it didn't run. If
    `drop_error_pref` is given, only that form is attempted (fast path)."""
    fn = getattr(target, name, None)
    if fn is None:
        return None
    forms = (drop_error_pref,) if drop_error_pref is not None else (True, False)
    for drop_error in forms:
        try:
            fn(*_offset_args(name, layer, x, drop_error))
            return drop_error
        except Exception:
            pass
    return None


def _offset_layer_horizontal(layer, amount):
    """Thicken `layer` horizontally by `amount` font units (offsetX only, centered)
    via Glyphs' Offset Curve filter. Returns (ok, how). Probes candidate selector
    names on the class then an instance, caching the exact working form."""
    global _OFFSET_RESOLVED
    cls = _offset_curve_filter()
    if cls is None:
        return (False, "no-class")
    x = float(amount)

    # Fast path: reuse the previously resolved (target, selector, drop_error).
    if isinstance(_OFFSET_RESOLVED, tuple):
        target, name, drop_error = _OFFSET_RESOLVED
        tgt = cls if target == "cls" else target
        if _try_offset(tgt, name, layer, x, drop_error) is not None:
            return (True, name)
        _OFFSET_RESOLVED = None  # went stale; re-probe
    if _OFFSET_RESOLVED is False:
        return (False, "no-selector")

    # Probe the class object (class methods), names from candidates + dir().
    # Class methods live on the metaclass, so scan type(cls) too — dir(cls) alone
    # does NOT list them.
    disc_cls = [a for a in dir(cls) if a.startswith("offsetLayer_offsetX")]
    disc_cls += [a for a in dir(type(cls)) if a.startswith("offsetLayer_offsetX")]
    for name in dict.fromkeys(_OFFSET_SELECTOR_CANDIDATES + tuple(disc_cls)):
        de = _try_offset(cls, name, layer, x)
        if de is not None:
            _OFFSET_RESOLVED = ("cls", name, de)
            return (True, name)

    # Probe an instance (instance methods).
    inst = None
    try:
        inst = cls.alloc().init()
    except Exception:
        inst = None
    if inst is not None:
        disc_inst = [a for a in dir(inst) if a.startswith("offsetLayer_offsetX")]
        for name in dict.fromkeys(_OFFSET_SELECTOR_CANDIDATES + tuple(disc_inst)):
            de = _try_offset(inst, name, layer, x)
            if de is not None:
                _OFFSET_RESOLVED = (inst, name, de)
                return (True, name)

    _OFFSET_RESOLVED = False
    return (False, "no-selector")


def _selname(sel):
    """A command selector as a plain str, across PyObjC SEL bridgings (str/bytes)."""
    if isinstance(sel, bytes):
        try:
            return sel.decode("ascii")
        except Exception:
            return str(sel)
    return sel if isinstance(sel, str) else str(sel)


class _SIArrowKeyDelegate(NSObject):
    """NSTextField delegate that turns the Up/Down arrows into value steps (±1) and
    Shift+Up/Down into bigger steps (±10). Every other delegate message is forwarded
    transparently to vanilla's original field delegate, so the normal callbacks
    (controlTextDidChange / controlTextDidEndEditing) keep firing."""

    def initWithStepper_original_(self, stepper, original):
        self = objc.super(_SIArrowKeyDelegate, self).init()
        if self is None:
            return None
        self._stepper = stepper       # python callable(step:int)
        self._original = original      # vanilla's NSTextField delegate (or None)
        return self

    def control_textView_doCommandBySelector_(self, control, textView, commandSelector):
        name = _selname(commandSelector)
        step = None
        if "moveUpAndModifySelection" in name:      # Shift+Up
            step = 10
        elif "moveDownAndModifySelection" in name:  # Shift+Down
            step = -10
        elif "moveUp" in name:                      # Up
            step = 1
        elif "moveDown" in name:                    # Down
            step = -1
        if step is not None:
            try:
                self._stepper(step)
            except Exception:
                pass
            # Push the new value into the active field editor so it shows immediately
            # and isn't overwritten when editing ends; keep the caret at the end.
            try:
                s = control.stringValue()
                textView.setString_(s)
                textView.setSelectedRange_((len(s), 0))
            except Exception:
                pass
            return True
        orig = self._original
        if orig is not None and orig.respondsToSelector_(
            b"control:textView:doCommandBySelector:"
        ):
            return orig.control_textView_doCommandBySelector_(
                control, textView, commandSelector
            )
        return False

    def respondsToSelector_(self, sel):
        if objc.super(_SIArrowKeyDelegate, self).respondsToSelector_(sel):
            return True
        orig = self._original
        return bool(orig is not None and orig.respondsToSelector_(sel))

    def forwardingTargetForSelector_(self, sel):
        orig = self._original
        if orig is not None and orig.respondsToSelector_(sel):
            return orig
        return None



# Width slider range (percent of the paths' horizontal scale). 100 = no change.
# The text field still accepts any typed value.
WIDTH_MIN = 50.0
WIDTH_MAX = 150.0

# Keep-stems slider range (horizontal offset in font units; 0 = no change, negative
# = thin the stems). Generous bounds; the text field accepts ANY value (incl. decimals
# and beyond this range) — the slider just clamps its own handle.
STEM_MIN = -100.0
STEM_MAX = 100.0

# Cursivy factor slider range (Glyphs' own Slanter dialog uses 0–1); the text fields
# accept any typed value.
FACTOR_MIN = 0.0
FACTOR_MAX = 1.0

# User-defaults keys for persisting dialog state.
KEY_ANGLE = "com.resettype.smartitalicsg4.angle"
KEY_EXTREMES = "com.resettype.smartitalicsg4.extremes"
KEY_SETANGLE = "com.resettype.smartitalicsg4.setAngle"
# Keep stems is a horizontal offset amount in font units (0 = off).
KEY_STEMOFFSET = "com.resettype.smartitalicsg4.stemOffset"
# Width is a percentage (100 = no change); horizontally scales the PATHS only.
KEY_WIDTH = "com.resettype.smartitalicsg4.width"
# Slant the layer's local + the master's global guides along with the outline.
KEY_SLANTGUIDES = "com.resettype.smartitalicsg4.slantGuides"
# Show the live vertical-stem-width overlay in the edit view.
KEY_SHOWSTEMS = "com.resettype.smartitalicsg4.showStems"
# Height (y) of the stem-measurement line.
KEY_STEMLINEY = "com.resettype.smartitalicsg4.stemLineY"
# Skip glyphs whose colour label is red (index 0) on apply / export; the preview leaves
# them upright.
KEY_IGNORERED = "com.resettype.smartitalicsg4.ignoreRed"
# Live preview on/off. Off = the edit view keeps showing the upright outline (the
# framework restores it each redraw and filter() leaves it alone) and the live italic
# angle / guides are not applied either. Apply / export are unaffected.
KEY_LIVEPREVIEW = "com.resettype.smartitalicsg4.livePreview"

# Cursivy (Glyphs 4 only): GlyphsCore's optical pre-correction, the routine the built-in
# Slanter filter runs before its shear. See ARCHITECTURE.md "Cursivy".
KEY_CURSIVY = "com.resettype.smartitalicsg4.cursivy"
KEY_CONTRAST = "com.resettype.smartitalicsg4.contrast"  # Correct contrast on/off
KEY_CONTRASTFACTOR = "com.resettype.smartitalicsg4.contrastFactor"
KEY_SHAPE = "com.resettype.smartitalicsg4.shape"  # Correct shape on/off
KEY_SHAPEFACTOR = "com.resettype.smartitalicsg4.shapeFactor"
KEY_WEIGHT = "com.resettype.smartitalicsg4.weight"  # Correct weight on/off
KEY_HSTEM = "com.resettype.smartitalicsg4.hStem"  # "" = auto (Font Info stems)
KEY_VSTEM = "com.resettype.smartitalicsg4.vStem"
CURSIVY_CONTRAST_DEFAULT = 0.5
CURSIVY_SHAPE_DEFAULT = 0.5
# "Correct weight" is a plain checkbox in Glyphs' own dialog; its factor is fixed.
CURSIVY_WEIGHT_FACTOR = 1.0
# GlyphsCore skips the correction unless both stems are above this.
CURSIVY_STEM_MIN = 1.0
# Below this |contrast| GlyphsCore passes a "no centre" sentinel instead of the bbox centre.
CURSIVY_CENTER_CONTRAST_MIN = 0.1
CURSIVY_NO_CENTER = 9.223372036854776e18  # 2**63
# GlyphsCore runs the routine only when contrast or shape is on (weight alone is a no-op).
CURSIVY_EPS = 1e-4
CURSIVY_SEL_OBJC = (
    "doSlantingCorrectionWithAngle:checkSelection:correctContrast:correctShape:"
    "correctThickness:horizontalStem:verticalStem:center:"
)
CURSIVY_SEL = CURSIVY_SEL_OBJC.replace(":", "_")


# Vertical pivot for the live-preview shear, as a fraction of the glyph's
# bounding-box height (from its bottom). Slanting around this optical line keeps
# the preview roughly centered. On a real apply the sidebearings are restored
# afterwards, so the pivot only affects how the preview looks, not the result.
Y_PIVOT = 0.335

# --- Nodes-at-extremes cleanup tuning (from "Nodes At Extremes (Italics)") ---
EPS = 0.01  # axis-alignment tolerance for tangents (font units)
MIN_VEC = 0.001  # if a handle vector is shorter, fall back to on-curve dir
INFLECT_SAMPLES = (0.06, 0.12, 0.20)  # sample offsets from the join
CURV_EPS = 1e-7  # curvature magnitude below this is treated as unreliable
REQUIRE_STABLE_SIGN = True  # curvature sign must be consistent across samples


# -------------------------
# Helpers
# -------------------------


def _anchors_iter(layer):
    a = layer.anchors
    if not a:
        return []
    if hasattr(a, "values"):
        return list(a.values())
    return list(a)


def _glyph_is_red(glyph):
    """True when the glyph's colour label is red (index 0). An unset colour reads as
    None (or NSNotFound on older builds), never as 0."""
    if glyph is None:
        return False
    try:
        c = glyph.color
    except Exception:
        return False
    if c is None:
        return False
    try:
        return int(c) == 0
    except Exception:
        return False


def _component_center(c, layer):
    """Visual center (x, y) of a component in the parent layer's coordinates. Computed
    from the base glyph's bounds for this master + the component offset (reliable);
    GSComponent.bounds is tried first but isn't exposed on every Glyphs version."""
    try:
        b = c.bounds
        if float(b.size.width) > 0 or float(b.size.height) > 0:
            return (
                float(b.origin.x) + float(b.size.width) * 0.5,
                float(b.origin.y) + float(b.size.height) * 0.5,
            )
    except Exception:
        pass
    base = getattr(c, "component", None)
    if base is None:
        try:
            base = Glyphs.font.glyphs[c.componentName]
        except Exception:
            base = None
    if base is not None:
        try:
            bb = base.layers[layer.associatedMasterId].bounds
            return (
                float(c.position.x) + float(bb.origin.x) + float(bb.size.width) * 0.5,
                float(c.position.y) + float(bb.origin.y) + float(bb.size.height) * 0.5,
            )
        except Exception:
            pass
    return (float(c.position.x), float(c.position.y))


def _component_height(c, layer):
    """Visual height of a component, mirroring _component_center's resolution order.
    Used to tell a small accessory mark (the "!"/"?" dot) from a main-shape component
    (the h of hbar) when deciding whether to re-align it to a stroke's foot."""
    try:
        h = float(c.bounds.size.height)
        if h > 0:
            return h
    except Exception:
        pass
    base = getattr(c, "component", None)
    if base is None:
        try:
            base = Glyphs.font.glyphs[c.componentName]
        except Exception:
            base = None
    if base is not None:
        try:
            return float(base.layers[layer.associatedMasterId].bounds.size.height)
        except Exception:
            pass
    return 0.0


def _layer_background(layer):
    # The background layer only if it actually has content. Reading .background can
    # lazily create an empty one; an empty background isn't persisted, but we still
    # only act when there's something to keep fixed.
    try:
        bg = layer.background
    except Exception:
        return None
    if bg is None:
        return None
    try:
        if bg.paths or bg.components:
            return bg
    except Exception:
        pass
    return None


def _snapshot_positions(container):
    """Snapshot node / anchor / component positions of a layer-like container, so
    they can be restored verbatim after an operation that moves them."""
    snap = {"nodes": [], "anchors": [], "comps": []}
    try:
        snap["nodes"] = [
            [(float(n.x), float(n.y)) for n in p.nodes] for p in container.paths
        ]
    except Exception:
        pass
    try:
        snap["anchors"] = [
            (float(a.position.x), float(a.position.y))
            for a in _anchors_iter(container)
        ]
    except Exception:
        pass
    try:
        snap["comps"] = [
            (float(c.position.x), float(c.position.y)) for c in container.components
        ]
    except Exception:
        pass
    return snap


def _restore_positions(container, snap):
    """Put a container's geometry back to a snapshot from _snapshot_positions."""
    if not snap:
        return
    try:
        for p, coords in zip(list(container.paths), snap.get("nodes", [])):
            for n, (x, y) in zip(list(p.nodes), coords):
                n.x = x
                n.y = y
    except Exception:
        pass
    try:
        for a, (x, y) in zip(_anchors_iter(container), snap.get("anchors", [])):
            a.position = (x, y)
    except Exception:
        pass
    try:
        for c, (x, y) in zip(list(container.components), snap.get("comps", [])):
            c.position = (x, y)
    except Exception:
        pass


def _layer_guides(container):
    """The container's local guides, across Glyphs naming (guides / guideLines)."""
    for attr in ("guides", "guideLines"):
        try:
            g = getattr(container, attr)
        except Exception:
            g = None
        if g is not None:
            try:
                return list(g)
            except Exception:
                return []
    return []


def _snapshot_guides(container):
    """Snapshot guide positions + angles so a layer-shifting op (LSB/RSB) can't drag
    them. Like nodes/anchors, guides move with the whole layer when sidebearings are
    set, and in the live preview the framework doesn't reset them between redraws, so
    the shift would accumulate and the guides would crawl left."""
    snap = []
    for g in _layer_guides(container):
        try:
            snap.append((float(g.position.x), float(g.position.y), float(g.angle)))
        except Exception:
            snap.append(None)
    return snap


def _restore_guides(container, snap):
    """Put guides back to a snapshot from _snapshot_guides."""
    if not snap:
        return
    for g, data in zip(_layer_guides(container), snap):
        if not data:
            continue
        x, y, ang = data
        try:
            g.position = (x, y)
            g.angle = ang
        except Exception:
            pass


def _apply_slant_to_guides(container, uprightSnap, shear, yRef):
    """Set each guide to its UPRIGHT state sheared by `shear` about yRef: the point
    shears (x += shear·(y−yRef)) and the angle transforms with the same shear (a vertical
    guide leans, a horizontal one stays put). Computed from the upright snapshot so
    repeated live-preview calls overwrite (never accumulate)."""
    if not uprightSnap:
        return
    for g, data in zip(_layer_guides(container), uprightSnap):
        if not data:
            continue
        x, y, ang = data
        a = math.radians(ang)
        sa, ca = math.sin(a), math.cos(a)
        if abs(sa) < 1e-6:
            # Horizontal guide: an italic slant leaves it horizontal — don't touch it
            # (also avoids pointlessly moving its drag handle).
            continue
        try:
            g.position = (x + shear * (y - yRef), y)
            g.angle = math.degrees(math.atan2(sa, ca + shear * sa))
        except Exception:
            pass


def _revert_node_positions(layer, shadow):
    """Copy the shadow's node + anchor coordinates back onto the layer in place.
    Returns True if the structure matched. Defensive (see ARCHITECTURE.md)."""
    scoords = []
    for spath in shadow.paths:
        for snode in spath.nodes:
            scoords.append((float(snode.x), float(snode.y)))

    total = sum(len(p.nodes) for p in layer.paths)
    if not scoords or total != len(scoords):
        return False

    i = 0
    for path in layer.paths:
        for node in path.nodes:
            node.x, node.y = scoords[i]
            i += 1

    la = _anchors_iter(layer)
    sa = _anchors_iter(shadow)
    if len(la) == len(sa):
        for lanc, sanc in zip(la, sa):
            lanc.position = (sanc.position.x, sanc.position.y)
    return True


def _revert_to_shadow(layer, shadow):
    """Restore a previewed glyph's pristine outline + width + anchors from its shadow.
    Prefers the node-position copy; falls back to a shape-list replacement."""
    if _revert_node_positions(layer, shadow):
        return True
    try:
        layer.shapes = [s.copy() for s in shadow.shapes]
    except Exception:
        try:
            layer.paths = [p.copy() for p in shadow.paths]
        except Exception:
            return False
    try:
        layer.width = float(shadow.width)
    except Exception:
        pass
    try:
        layer.anchors = [a.copy() for a in _anchors_iter(shadow)]
    except Exception:
        pass
    return True


# -------------------------
# Nodes at extremes (italic cleanup)
# Ported from "Nodes At Extremes (Italics)": add extremes, then remove redundant
# internal diagonal-tangent curve nodes while keeping true inflections and
# non-smooth ("broken handle") nodes.
# -------------------------


def _vec(a, b):
    return (float(b.x - a.x), float(b.y - a.y))


def _cross_z(v1, v2):
    return v1[0] * v2[1] - v1[1] * v2[0]


def _is_axis_aligned(vx, vy):
    ax = abs(vx)
    ay = abs(vy)
    if ax <= EPS and ay <= EPS:
        return False
    return (ax <= EPS and ay > EPS) or (ay <= EPS and ax > EPS)


def _sign(v):
    if v > CURV_EPS:
        return 1
    if v < -CURV_EPS:
        return -1
    return 0


def _prev_oncurve(n):
    p = n.prevNode
    guard = 0
    while p is not None and p.type == GSOFFCURVE:
        p = p.prevNode
        guard += 1
        if guard > 4000:
            return None
    return p


def _next_oncurve(n):
    p = n.nextNode
    guard = 0
    while p is not None and p.type == GSOFFCURVE:
        p = p.nextNode
        guard += 1
        if guard > 4000:
            return None
    return p


def _incoming_tangent_vec(oncurve):
    prev = oncurve.prevNode
    if prev is None:
        return None
    if prev.type == GSOFFCURVE:
        vx, vy = _vec(prev.position, oncurve.position)
        if abs(vx) > MIN_VEC or abs(vy) > MIN_VEC:
            return (vx, vy)
    p_on = _prev_oncurve(oncurve)
    if p_on is None:
        return None
    vx, vy = _vec(p_on.position, oncurve.position)
    if abs(vx) > MIN_VEC or abs(vy) > MIN_VEC:
        return (vx, vy)
    return None


def _outgoing_tangent_vec(oncurve):
    nxt = oncurve.nextNode
    if nxt is None:
        return None
    if nxt.type == GSOFFCURVE:
        vx, vy = _vec(oncurve.position, nxt.position)
        if abs(vx) > MIN_VEC or abs(vy) > MIN_VEC:
            return (vx, vy)
    n_on = _next_oncurve(oncurve)
    if n_on is None:
        return None
    vx, vy = _vec(oncurve.position, n_on.position)
    if abs(vx) > MIN_VEC or abs(vy) > MIN_VEC:
        return (vx, vy)
    return None


def _cubic_d1(P0, P1, P2, P3, t):
    mt = 1.0 - t
    x = 3.0 * (
        (P1[0] - P0[0]) * (mt * mt)
        + 2.0 * (P2[0] - P1[0]) * (mt * t)
        + (P3[0] - P2[0]) * (t * t)
    )
    y = 3.0 * (
        (P1[1] - P0[1]) * (mt * mt)
        + 2.0 * (P2[1] - P1[1]) * (mt * t)
        + (P3[1] - P2[1]) * (t * t)
    )
    return (x, y)


def _cubic_d2(P0, P1, P2, P3, t):
    mt = 1.0 - t
    ax = P2[0] - 2.0 * P1[0] + P0[0]
    ay = P2[1] - 2.0 * P1[1] + P0[1]
    bx = P3[0] - 2.0 * P2[0] + P1[0]
    by = P3[1] - 2.0 * P2[1] + P1[1]
    x = 6.0 * (ax * mt + bx * t)
    y = 6.0 * (ay * mt + by * t)
    return (x, y)


def _curv_indicator(P0, P1, P2, P3, t):
    d1 = _cubic_d1(P0, P1, P2, P3, t)
    d2 = _cubic_d2(P0, P1, P2, P3, t)
    return _cross_z(d1, d2)


def _get_prev_cubic(node):
    off2 = node.prevNode
    if off2 is None or off2.type != GSOFFCURVE:
        return None
    off1 = off2.prevNode
    if off1 is None or off1.type != GSOFFCURVE:
        return None
    P0n = _prev_oncurve(node)
    if P0n is None:
        return None
    return (
        (float(P0n.position.x), float(P0n.position.y)),
        (float(off1.position.x), float(off1.position.y)),
        (float(off2.position.x), float(off2.position.y)),
        (float(node.position.x), float(node.position.y)),
    )


def _get_next_cubic(node):
    off1 = node.nextNode
    if off1 is None or off1.type != GSOFFCURVE:
        return None
    off2 = off1.nextNode
    if off2 is None or off2.type != GSOFFCURVE:
        return None
    P3n = _next_oncurve(node)
    if P3n is None:
        return None
    return (
        (float(node.position.x), float(node.position.y)),
        (float(off1.position.x), float(off1.position.y)),
        (float(off2.position.x), float(off2.position.y)),
        (float(P3n.position.x), float(P3n.position.y)),
    )


def _stable_side_sign(cubic, ts):
    P0, P1, P2, P3 = cubic
    first = None
    for t in ts:
        k = _curv_indicator(P0, P1, P2, P3, t)
        s = _sign(k)
        if s == 0:
            return 0
        if first is None:
            first = s
        elif REQUIRE_STABLE_SIGN and s != first:
            return 0
    return first or 0


def _is_true_inflection_at_join_from_cubics(prev_c, next_c):
    prev_ts = [max(0.0, 1.0 - s) for s in INFLECT_SAMPLES]
    next_ts = [min(1.0, s) for s in INFLECT_SAMPLES]
    s_prev = _stable_side_sign(prev_c, prev_ts)
    s_next = _stable_side_sign(next_c, next_ts)
    return s_prev != 0 and s_next != 0 and s_prev != s_next


def _remove_keep_shape(path, node):
    try:
        path.removeNodeCheckKeepShape_(node)
        return True
    except Exception:
        pass
    try:
        path.removeNode_(node)
        return True
    except Exception:
        return False


def _first_last_oncurve_nodes(path):
    oncurves = [n for n in path.nodes if n.type != GSOFFCURVE]
    if not oncurves:
        return (None, None)
    return (oncurves[0], oncurves[-1])


def _is_non_smooth(node):
    try:
        return not bool(node.smooth)
    except Exception:
        return False


def _nodes_at_extremes(layer):
    """Add extremes to every path, then prune redundant diagonal curve nodes."""
    if not layer.paths:
        return

    # 1) Add extrema first.
    layer.addNodesAtExtremes(force=False, checkSelection=False)

    # 2) Remove redundant internal diagonal-tangent curve nodes.
    for path in layer.paths:
        if not path.nodes:
            continue

        open_path = not bool(path.closed)
        first_on, last_on = _first_last_oncurve_nodes(path)

        indexed = [(idx, n) for idx, n in enumerate(path.nodes) if n.type == GSCURVE]
        # Remove back-to-front so indices stay valid.
        indexed.sort(reverse=True, key=lambda t: t[0])

        for _idx, n in indexed:
            # Never touch the on-curve endpoints of an open path.
            if open_path and (n in (first_on, last_on)):
                continue
            # Keep non-smooth ("broken handle") nodes.
            if _is_non_smooth(n):
                continue

            prev_c = _get_prev_cubic(n)
            next_c = _get_next_cubic(n)
            if prev_c is None or next_c is None:
                continue

            inc = _incoming_tangent_vec(n)
            out = _outgoing_tangent_vec(n)
            if inc is None or out is None:
                continue

            # Only prune nodes whose tangents are diagonal on both sides.
            if _is_axis_aligned(*inc) or _is_axis_aligned(*out):
                continue

            # Keep true inflections.
            if _is_true_inflection_at_join_from_cubics(prev_c, next_c):
                continue

            _remove_keep_shape(path, n)


# -------------------------
# Cursivy (Glyphs 4 optical correction)
# GlyphsCore's -[GSLayer doSlantingCorrectionWithAngle:...horizontalStem:verticalStem:
# center:] pre-distorts the outline so that a shear of `angle` keeps the stems, contrast
# and curve shapes. Glyphs' own Slanter filter calls it right before shearing; so do we.
# See ARCHITECTURE.md "Cursivy".
# -------------------------


def _cursivy_available():
    """True when this Glyphs exposes the GlyphsCore correction routine (Glyphs 4)."""
    if GSLayer is object:
        return False
    try:
        return bool(GSLayer.instancesRespondToSelector_(CURSIVY_SEL_OBJC))
    except Exception:
        pass
    try:
        return getattr(GSLayer, CURSIVY_SEL, None) is not None
    except Exception:
        return False


def _proxy_values(proxy):
    """The items of a Glyphs list/dict proxy, by index (works for both proxy kinds)."""
    if proxy is None:
        return []
    try:
        return [proxy[i] for i in range(len(proxy))]
    except Exception:
        try:
            return list(proxy)
        except Exception:
            return []


def _master_stems(master):
    """(hStem, vStem) for `master` from Font Info > Masters > Stems: the first horizontal
    and the first vertical stem whose value is above CURSIVY_STEM_MIN, mirroring
    GlyphsCore's own lookup (-[GSLayer defaultSettings:verticalStem:]). None = missing."""
    if master is None:
        return (None, None)
    try:
        metrics = _proxy_values(master.font.stems)
        values = _proxy_values(master.stems)
    except Exception:
        return (None, None)
    h = v = None
    for metric, value in zip(metrics, values):
        try:
            value = float(value)
        except Exception:
            continue
        if value <= CURSIVY_STEM_MIN:
            continue
        if bool(getattr(metric, "horizontal", False)):
            if h is None:
                h = value
        elif v is None:
            v = value
    return (h, v)


def _first_path_is_clockwise(layer):
    """Glyphs' Slanter dialog negates the contrast factor when the first path is
    clockwise (TrueType direction, GSPath.direction == 1)."""
    try:
        paths = layer.paths
        if not paths:
            return False
        return int(paths[0].direction) == 1
    except Exception:
        return False


def _cursivy_correct(layer, angleDeg, hStem, vStem, contrast, shape, thickness):
    """Run GlyphsCore's pre-correction on `layer` for a shear of `angleDeg` (degrees,
    positive = lean right) with explicit stems. Returns True if it ran. Mirrors the
    gates of -[GSLayer slantX:origin:correctContrast:...]: needs contrast or shape,
    and both stems > CURSIVY_STEM_MIN; otherwise it is a no-op (like Glyphs)."""
    if not layer.paths or abs(float(angleDeg)) < 0.01:
        return False
    if abs(contrast) < CURSIVY_EPS and abs(shape) < CURSIVY_EPS:
        return False
    if hStem is None or vStem is None:
        return False
    if float(hStem) <= CURSIVY_STEM_MIN or float(vStem) <= CURSIVY_STEM_MIN:
        return False
    fn = getattr(layer, CURSIVY_SEL, None)
    if fn is None:
        return False
    cx = cy = CURSIVY_NO_CENTER
    if abs(contrast) >= CURSIVY_CENTER_CONTRAST_MIN:
        try:
            b = layer.bounds
            if float(b.size.width) > 0 or float(b.size.height) > 0:
                cx = float(b.origin.x) + float(b.size.width) * 0.5
                cy = float(b.origin.y) + float(b.size.height) * 0.5
        except Exception:
            pass
    center = NSMakePoint(cx, cy) if NSMakePoint is not None else (cx, cy)
    try:
        fn(
            float(angleDeg),
            False,
            float(contrast),
            float(shape),
            float(thickness),
            float(hStem),
            float(vStem),
            center,
        )
        return True
    except Exception:
        return False


def _cursivy_for_layer(layer, angleDeg, settings):
    """Apply the Cursivy `settings` dict (contrast / shape / thickness / hStem / vStem;
    None stems = the layer's master stems) to `layer` for a shear of `angleDeg`."""
    if not settings:
        return False
    hStem = settings.get("hStem")
    vStem = settings.get("vStem")
    if hStem is None or vStem is None:
        try:
            master = layer.associatedFontMaster()
        except Exception:
            master = None
        mh, mv = _master_stems(master)
        if hStem is None:
            hStem = mh
        if vStem is None:
            vStem = mv
    contrast = float(settings.get("contrast", 0.0) or 0.0)
    if contrast and _first_path_is_clockwise(layer):
        contrast = -contrast
    return _cursivy_correct(
        layer,
        angleDeg,
        hStem,
        vStem,
        contrast,
        float(settings.get("shape", 0.0) or 0.0),
        float(settings.get("thickness", 0.0) or 0.0),
    )


# -------------------------
# Core slant logic
# -------------------------


def _pin_sidebearings(layer, anchors, targetLSB, targetRSB, pinWidth=None, keepGuides=True):
    """Set LSB and RSB to the targets (along the master slant), keeping the background,
    guides and anchors put. pinWidth given → force the advance to it afterwards (upright
    restore); None → let the advance follow the outline (HOLD pass). keepGuides=False lets
    the layer's local guides ride the LSB/RSB shift (used when they are being slanted along
    with the outline). See ARCHITECTURE.md."""
    bg = _layer_background(layer)
    bgSnap = _snapshot_positions(bg) if bg is not None else None
    fgGuideSnap = _snapshot_guides(layer) if keepGuides else None
    bgGuideSnap = _snapshot_guides(bg) if bg is not None else None

    leftKey = layer.leftMetricsKey
    rightKey = layer.rightMetricsKey
    widthKey = layer.widthMetricsKey
    layer.leftMetricsKey = None
    layer.rightMetricsKey = None
    layer.widthMetricsKey = None

    preLeftX = float(layer.bounds.origin.x)
    anchorRel = [
        (a, float(a.position.x) - preLeftX, float(a.position.y)) for a in anchors
    ]

    layer.LSB = targetLSB
    layer.RSB = targetRSB
    if pinWidth is not None:
        layer.width = float(pinWidth)

    newLeftX = float(layer.bounds.origin.x)
    for a, relX, y in anchorRel:
        a.position = (newLeftX + relX, y)

    layer.leftMetricsKey = leftKey
    layer.rightMetricsKey = rightKey
    layer.widthMetricsKey = widthKey

    if bgSnap is not None:
        _restore_positions(bg, bgSnap)
    if fgGuideSnap is not None:
        _restore_guides(layer, fgGuideSnap)
    if bgGuideSnap is not None:
        _restore_guides(bg, bgGuideSnap)


def _slant_one_layer(
    layer,
    targetAngleDeg,
    currentAngleDeg,
    capturedSB,
    stemOffset=0.0,
    widthFactor=1.0,
    uprightGuides=None,
    cursivy=None,
):
    """Shear one layer by (targetAngle - currentAngle), then optionally restore its
    sidebearings and apply Width / Keep stems. Never touches master.italicAngle (the
    caller owns it). See ARCHITECTURE.md for the design rationale.

    currentAngleDeg  slant the outline already has (0 for upright / live preview).
    capturedSB       (LSB, RSB) to restore, or None to skip (just shear).
    stemOffset       Keep stems horizontal offset in font units (0 = off).
    widthFactor      Width scale for the paths (1.0 = none).
    uprightGuides    upright local-guide snapshot to slant along with the outline, or None
                     to leave the guides fixed. See ARCHITECTURE.md.
    cursivy          Cursivy settings dict (see _cursivy_for_layer), or None for a plain
                     shear. Glyphs 4 only. See ARCHITECTURE.md "Cursivy".
    """
    slantGuides = uprightGuides is not None
    hasPaths = bool(layer.paths)
    hasComponents = bool(layer.components)

    # Nothing to slant (empty glyphs).
    if not hasPaths and not hasComponents:
        return

    # Relative shear: subtract the existing slant so the result is always the target
    # angle from upright (re-running doesn't compound). Pivot at an optical Y so the
    # live preview stays roughly centered.
    shear = math.tan(math.radians(float(targetAngleDeg))) - math.tan(
        math.radians(float(currentAngleDeg))
    )

    # Cursivy (Glyphs 4): GlyphsCore's optical pre-correction for exactly this shear,
    # applied BEFORE shearing like the built-in Slanter. Paths only (components get
    # corrected in their own glyphs). No-op when the master has no stems.
    if cursivy and hasPaths and abs(shear) > 1e-9:
        _cursivy_for_layer(layer, math.degrees(math.atan(shear)), cursivy)

    b0 = layer.bounds
    yRef = float(b0.origin.y) + float(b0.size.height) * Y_PIVOT

    # Stroke foot (bottom band of the paths), used to re-seat a hanging mark under its
    # stem (see the component loop and ARCHITECTURE.md).
    footCx = None
    strokeBottomY = None
    strokeHeight = 0.0
    if layer.paths:
        pn = [(float(n.x), float(n.y)) for p in layer.paths for n in p.nodes]
        ys = [y for _, y in pn]
        strokeBottomY, strokeTopY = min(ys), max(ys)
        strokeHeight = strokeTopY - strokeBottomY
        band = strokeBottomY + 0.15 * strokeHeight
        footXs = [x for x, y in pn if y <= band]
        footCx = (min(footXs) + max(footXs)) * 0.5

    # One uniform oblique about yRef for paths, component positions and anchors. Components
    # shear by their VISUAL center (not origin). Exception: a SMALL mark hanging BELOW the
    # stroke (the "!"/"?" dot) is re-seated onto the stem's slant axis instead, so it stays
    # under the stem; the size guard keeps main-shape components (hbar's h) out. See
    # ARCHITECTURE.md.
    for path in layer.paths:
        for node in path.nodes:
            node.x += shear * (node.y - yRef)
    for c in layer.components:
        cx, cy = _component_center(c, layer)
        is_hanging_mark = (
            footCx is not None
            and cy < strokeBottomY
            and _component_height(c, layer) < strokeHeight
        )
        if is_hanging_mark:
            target = footCx + shear * (cy - yRef)
            c.position = (c.position.x + (target - cx), c.position.y)
        else:
            c.position = (c.position.x + shear * (cy - yRef), c.position.y)
    anchors = _anchors_iter(layer)
    for a in anchors:
        a.position = (a.position.x + shear * (a.position.y - yRef), a.position.y)

    # Slant the local guides too (position + angle), set from their upright snapshot so
    # the live preview doesn't accumulate. They then ride the LSB/RSB shift below.
    if slantGuides:
        _apply_slant_to_guides(layer, uprightGuides, shear, yRef)

    sx = float(widthFactor) if widthFactor else 1.0

    # Restore the captured upright sidebearings, then remember the achieved values so
    # the Width / Keep stems passes can hold them fixed.
    heldSB = None
    if capturedSB is not None:
        originalLSB, originalRSB = capturedSB
        wBefore = float(layer.width)
        _pin_sidebearings(
            layer, anchors, originalLSB, originalRSB, pinWidth=wBefore,
            keepGuides=not slantGuides,
        )
        heldSB = (float(layer.LSB), float(layer.RSB))

    # Width: scale paths + components + anchors in X about the bbox center. Scaling X
    # alone flattens the slant (a stem at tan(angle) becomes sx·tan(angle)), so the letter
    # would no longer match the italic guides/metrics. Add a compensating shear
    # comp = shear·(1−sx) so the net stem slope stays exactly `shear` (= the dialog angle):
    # sx·shear + shear·(1−sx) = shear. comp is 0 at sx=1, so Width 100% is untouched.
    if abs(sx - 1.0) > 1e-9:
        bk = layer.bounds
        xRef = float(bk.origin.x) + float(bk.size.width) * 0.5
        comp = shear * (1.0 - sx)
        for path in layer.paths:
            for node in path.nodes:
                node.x = xRef + sx * (node.x - xRef) + comp * (node.y - yRef)
        for c in layer.components:
            cvx, cvy = _component_center(c, layer)
            c.position = (
                c.position.x + (sx - 1.0) * (cvx - xRef) + comp * (cvy - yRef),
                c.position.y,
            )
        for a in anchors:
            a.position = (
                xRef + sx * (a.position.x - xRef) + comp * (a.position.y - yRef),
                a.position.y,
            )

    # Keep stems: thicken the paths horizontally (Offset Curve filter; paths only).
    if hasPaths and stemOffset and abs(float(stemOffset)) > 1e-6:
        _offset_layer_horizontal(layer, float(stemOffset))

    # Hold the sidebearings fixed: re-pin the achieved LSB/RSB so Width / Keep stems
    # move only the advance, never the spacing.
    if heldSB is not None:
        _pin_sidebearings(
            layer, anchors, heldSB[0], heldSB[1], pinWidth=None,
            keepGuides=not slantGuides,
        )


# -------------------------
# Batch helper (whole-master / all-masters apply)
# -------------------------


def _apply_to_layers(
    layers,
    angle,
    setItalicAngle,
    doExtremes,
    previewShadow=None,
    stemOffset=0.0,
    widthFactor=1.0,
    slantGuides=False,
    cursivy=None,
    ignoreRed=False,
):
    font = Glyphs.font
    if not font:
        return 0

    # Collect the layers we'll actually slant: skip empty glyphs (nothing to shear),
    # but keep composites — their component positions get sheared too. With
    # ignoreRed, glyphs whose colour label is red are left untouched.
    targets = []
    for layer in layers:
        if not isinstance(layer, GSLayer):
            continue
        if not layer.paths and not layer.components:
            continue
        if ignoreRed and _glyph_is_red(getattr(layer, "parent", None)):
            continue
        targets.append(layer)

    if not targets:
        return 0

    # The italic angle is a single MASTER property shared by all its glyphs, so we
    # must read each master's pre-run slant ONCE, up front. Reading it per glyph
    # would see the new angle a previously-processed glyph already wrote and shear
    # everything else by zero (the "only the first glyph slants" bug).
    masterById = {m.id: m for m in font.masters}
    masterAngle = {mid: float(m.italicAngle) for mid, m in masterById.items()}

    try:
        font.disableUpdateInterface()
    except Exception:
        pass

    # Correct upright sidebearings for any glyph that's showing the live preview,
    # read from its pristine shadow. We can't trust layer.LSB/RSB on a previewed
    # glyph: the framework leaves the real layer pristine but its cached metrics
    # go stale, so the layer reports the on-screen (sheared) sidebearings. The
    # shadow is a fresh copy and measures correctly. Keyed by id(layer).
    shadowSB = {}

    count = 0
    try:
        # The real font layer is left pristine by the live preview (only a
        # displayed copy is sheared). Reverting its geometry from the shadow is a
        # defensive no-op in current Glyphs, but undoes the shear if a version
        # does mutate the real layer. UI updates are suspended throughout.
        if previewShadow:
            for layer in targets:
                try:
                    key = (layer.parent.name, layer.associatedMasterId)
                except Exception:
                    continue
                shadow = previewShadow.get(key)
                if shadow is None:
                    continue
                # Remember the shadow's correctly-measured upright sidebearings to
                # use at capture time instead of the layer's (stale) ones.
                shadowSB[id(layer)] = (float(shadow.LSB), float(shadow.RSB))
                if not _revert_to_shadow(layer, shadow):
                    try:
                        layer.getCopyOfContentFromLayer_doSelection_(shadow, False)
                    except Exception:
                        pass

        # Phase 1 — capture each glyph's upright sidebearings while every master
        # still holds its pre-run angle, so Glyphs measures them ALONG that slant.
        captured = {}
        if setItalicAngle:
            for layer in targets:
                if masterById.get(layer.associatedMasterId) is None:
                    continue
                # Prefer the previewed glyph's shadow sidebearings (the layer's own
                # are stale); fall back to the layer for everything else.
                sb = shadowSB.get(id(layer))
                if sb is None:
                    sb = (float(layer.LSB), float(layer.RSB))
                captured[id(layer)] = sb

            # Set each involved master's italic angle exactly once.
            for mid in {layer.associatedMasterId for layer in targets}:
                m = masterById.get(mid)
                if m is not None:
                    m.italicAngle = float(angle)

        # Phase 2 — shear (relative to the pre-run angle), restore sidebearings and
        # add extremes. The master angle is now fixed at the target for the whole
        # pass, so the restore measures along the target slant and keeps the width.
        for layer in targets:
            glyph = layer.parent
            began = False
            try:
                glyph.beginUndo()
                began = True
            except Exception:
                pass

            if setItalicAngle:
                currentAngle = masterAngle.get(layer.associatedMasterId, 0.0)
                sb = captured.get(id(layer))
            else:
                currentAngle = 0.0
                sb = None

            # Local guides are upright here (pristine / shadow-reverted); snapshot so
            # _slant_one_layer slants them along with the outline.
            uprightGuides = _snapshot_guides(layer) if slantGuides else None

            _slant_one_layer(
                layer,
                angle,
                currentAngle,
                sb,
                stemOffset,
                widthFactor,
                uprightGuides,
                cursivy,
            )
            if doExtremes:
                _nodes_at_extremes(layer)
            count += 1

            if began:
                try:
                    glyph.endUndo()
                except Exception:
                    pass

        # Global (master) guides: slant once per involved master, about the baseline.
        if slantGuides:
            for mid in {layer.associatedMasterId for layer in targets}:
                m = masterById.get(mid)
                if m is None:
                    continue
                shear = math.tan(math.radians(float(angle))) - math.tan(
                    math.radians(masterAngle.get(mid, 0.0))
                )
                _apply_slant_to_guides(m, _snapshot_guides(m), shear, 0.0)
    finally:
        try:
            font.enableUpdateInterface()
        except Exception:
            pass

    return count


# -------------------------
# Filter plugin (live preview, Filter menu)
# -------------------------


class SmartItalicsG4Filter(FilterWithDialog):
    # The NSView shown in the filter dialog.
    dialog = objc.IBOutlet()

    @objc.python_method
    def settings(self):
        self.menuName = "RST Smart Italics"
        # Fallback label; the framework's OK button is hidden in start().
        self.actionButtonLabel = "Apply"

        # masterId -> pre-preview italic angle, restored when the dialog closes.
        self._liveAngleOrig = {}

        width = 255
        height = 674
        self.paletteView = vanilla.Window((width, height))
        g = self.paletteView.group = vanilla.Group((0, 0, width, height))

        m = 15
        y = 12

        g.angleLabel = vanilla.TextBox((m, y + 2, 110, 17), "Italic angle (°)")
        g.angle = vanilla.EditText(
            (m + 110, y, 55, 22), "9", callback=self.angleCallback_
        )
        y += 30

        g.setAngle = vanilla.CheckBox(
            (m, y, -m, 20),
            "Set Angle in FontInfo",
            value=True,
            callback=self.toggleCallback_,
        )
        y += 26

        # Cursivy (Glyphs 4): GlyphsCore's optical pre-correction, as in Filter > Slanter.
        # Contrast / Shape have a factor each; Weight is a plain checkbox (like Glyphs).
        # Stems default to Font Info > Masters > Stems ("auto"); type values to override.
        g.cursivy = vanilla.CheckBox(
            (m, y, -m, 20),
            "Cursivy (optical correction)",
            value=False,
            callback=self.cursivyCallback_,
        )
        y += 26
        g.contrast = vanilla.CheckBox(
            (m + 12, y, 130, 20),
            "Correct contrast",
            value=True,
            callback=self.cursivyCallback_,
        )
        g.contrastFactor = vanilla.EditText(
            (m + 150, y - 1, 50, 22), "0.5", callback=self.cursivyCallback_
        )
        y += 26
        g.contrastSlider = vanilla.Slider(
            (m + 12, y, -m, 23),
            minValue=FACTOR_MIN,
            maxValue=FACTOR_MAX,
            value=CURSIVY_CONTRAST_DEFAULT,
            tickMarkCount=11,
            continuous=True,
            callback=self.contrastSliderCallback_,
        )
        y += 34
        g.shape = vanilla.CheckBox(
            (m + 12, y, 130, 20),
            "Correct shape",
            value=True,
            callback=self.cursivyCallback_,
        )
        g.shapeFactor = vanilla.EditText(
            (m + 150, y - 1, 50, 22), "0.5", callback=self.cursivyCallback_
        )
        y += 26
        g.shapeSlider = vanilla.Slider(
            (m + 12, y, -m, 23),
            minValue=FACTOR_MIN,
            maxValue=FACTOR_MAX,
            value=CURSIVY_SHAPE_DEFAULT,
            tickMarkCount=11,
            continuous=True,
            callback=self.shapeSliderCallback_,
        )
        y += 34
        g.weight = vanilla.CheckBox(
            (m + 12, y, -m, 20),
            "Correct weight",
            value=True,
            callback=self.cursivyCallback_,
        )
        y += 26
        g.stemsLabel = vanilla.TextBox((m + 12, y + 2, 95, 17), "Stems H / V (u)")
        g.hStem = vanilla.EditText(
            (m + 110, y, 50, 22), "", placeholder="auto", callback=self.cursivyCallback_
        )
        g.vStem = vanilla.EditText(
            (m + 165, y, 50, 22), "", placeholder="auto", callback=self.cursivyCallback_
        )
        y += 28
        g.cursivyStatus = vanilla.TextBox((m + 12, y, -m, 14), "", sizeStyle="small")
        y += 20

        # Keep stems: horizontal offset (font units) that thickens the vertical
        # stems only. 0 = off. Spacing untouched.
        g.keepStemsLabel = vanilla.TextBox((m, y + 2, 110, 17), "Keep stems (u)")
        g.keepStems = vanilla.EditText(
            (m + 110, y, 55, 22), "0", callback=self.stemCallback_
        )
        y += 30

        g.keepStemsSlider = vanilla.Slider(
            (m, y, -m, 23),
            minValue=STEM_MIN,
            maxValue=STEM_MAX,
            value=0,
            tickMarkCount=int(STEM_MAX - STEM_MIN) // 20 + 1,
            continuous=True,
            callback=self.stemSliderCallback_,
        )
        y += 34

        # Width: horizontally scales the PATHS only (spacing untouched). 100 = none.
        g.widthLabel = vanilla.TextBox((m, y + 2, 110, 17), "Width (%)")
        g.width = vanilla.EditText(
            (m + 110, y, 55, 22), "100", callback=self.widthCallback_
        )
        y += 30

        g.widthSlider = vanilla.Slider(
            (m, y, -m, 23),
            minValue=WIDTH_MIN,
            maxValue=WIDTH_MAX,
            value=100,
            tickMarkCount=int(WIDTH_MAX - WIDTH_MIN) // 10 + 1,
            continuous=True,
            callback=self.widthSliderCallback_,
        )
        y += 34

        g.extremes = vanilla.CheckBox(
            (m, y, -m, 20),
            "Nodes at Extremes",
            value=False,
            callback=self.toggleCallback_,
        )
        y += 26

        # Slant the local + global guides along with the outline.
        g.slantGuides = vanilla.CheckBox(
            (m, y, -m, 20),
            "Slant guides",
            value=False,
            callback=self.guidesCallback_,
        )
        y += 26

        # Leave glyphs whose colour label is red untouched on apply / export (the
        # preview shows them upright).
        g.ignoreRed = vanilla.CheckBox(
            (m, y, -m, 20),
            "Ignore red glyphs",
            value=False,
            callback=self.toggleCallback_,
        )
        y += 26

        # Live preview switch: off shows the upright glyph while you set things up.
        g.livePreview = vanilla.CheckBox(
            (m, y, -m, 20),
            "Live preview",
            value=True,
            callback=self.livePreviewCallback_,
        )
        y += 26

        # Live overlay of the vertical-stem widths in the edit view.
        g.showStems = vanilla.CheckBox(
            (m, y, -m, 20),
            "Show stems",
            value=True,
            callback=self.showStemsCallback_,
        )
        y += 28

        # Height (y, font units) of the stem-measurement line. Drag to read stems at a
        # different height; the overlay follows live.
        g.stemLineLabel = vanilla.TextBox((m, y + 2, 110, 17), "Stem line (y)")
        g.stemLine = vanilla.EditText(
            (m + 110, y, 55, 22), "250", callback=self.stemLineCallback_
        )
        y += 30

        # Apply buttons stacked vertically; the framework adds its Cancel button
        # below this view.
        bgap = 6
        g.applySelection = vanilla.Button(
            (m, y, -m, 22), "Selection", callback=self.applySelection_
        )
        y += 22 + bgap
        g.applyMaster = vanilla.Button(
            (m, y, -m, 22), "Master", callback=self.applyMaster_
        )
        y += 22 + bgap
        g.applyFont = vanilla.Button(
            (m, y, -m, 22), "Font", callback=self.applyFont_
        )

        self.dialog = g.getNSView()
        self._installArrowKeys()

    @objc.python_method
    def _installArrowKeys(self):
        # Make Up/Down arrows step each numeric field by ±1, Shift+Up/Down by ±10.
        g = self.paletteView.group
        self._arrowDelegates = []  # keep refs alive
        for field, kind in (
            (g.angle, "angle"),
            (g.keepStems, "stem"),
            (g.width, "width"),
            (g.stemLine, "stemline"),
            (g.contrastFactor, "contrast"),
            (g.shapeFactor, "shape"),
            (g.hStem, "hstem"),
            (g.vStem, "vstem"),
        ):
            try:
                tf = field.getNSTextField()
            except Exception:
                tf = getattr(field, "_nsObject", None)
            if tf is None:
                continue
            try:
                original = tf.delegate()
                d = _SIArrowKeyDelegate.alloc().initWithStepper_original_(
                    self._makeStepper(kind), original
                )
                tf.setDelegate_(d)
                self._arrowDelegates.append(d)
            except Exception:
                pass

    @objc.python_method
    def _makeStepper(self, kind):
        def step(delta):
            self._stepField(kind, delta)
        return step

    @objc.python_method
    def _stepField(self, kind, delta):
        g = self.paletteView.group
        if kind == "angle":
            new = self._coerceAngle(self._readAngle(), 9.0) + delta
            g.angle.set(self._formatAngle(new))
            self.angleCallback_(g.angle)
        elif kind == "stem":
            # Keep stems is unbounded by request: don't clamp the field on arrow steps.
            new = self._readStem() + delta
            g.keepStems.set(self._formatStem(new))
            self.stemCallback_(g.keepStems)
        elif kind == "width":
            new = self._clampWidth(self._readWidth() + delta)
            g.width.set(self._formatWidth(new))
            self.widthCallback_(g.width)
        elif kind == "stemline":
            new = self._readStemLine() + delta
            g.stemLine.set(self._formatStemLine(new))
            self.stemLineCallback_(g.stemLine)
        elif kind in ("contrast", "shape"):
            # Factors step by 0.1 (Shift: 1.0).
            field = g.contrastFactor if kind == "contrast" else g.shapeFactor
            default = (
                CURSIVY_CONTRAST_DEFAULT if kind == "contrast" else CURSIVY_SHAPE_DEFAULT
            )
            new = self._readFactor(field, default) + delta * 0.1
            field.set(self._formatFactor(new))
            self.cursivyCallback_(field)
        elif kind in ("hstem", "vstem"):
            # Stems step by 1 (Shift: 10) starting from the Font Info value when "auto".
            field = g.hStem if kind == "hstem" else g.vStem
            cur = self._coerceOptionalFloat(field.get())
            if cur is None:
                cur = self._autoStem(kind)
            if cur is None:
                cur = 0.0
            field.set("%g" % max(0.0, cur + delta))
            self.cursivyCallback_(field)

    @objc.python_method
    def start(self):
        # Seed defaults on first run.
        Glyphs.registerDefault(KEY_ANGLE, 9.0)
        Glyphs.registerDefault(KEY_EXTREMES, False)
        Glyphs.registerDefault(KEY_SETANGLE, True)
        Glyphs.registerDefault(KEY_STEMOFFSET, 0.0)
        Glyphs.registerDefault(KEY_WIDTH, 100.0)
        Glyphs.registerDefault(KEY_SLANTGUIDES, False)
        Glyphs.registerDefault(KEY_SHOWSTEMS, True)
        Glyphs.registerDefault(KEY_STEMLINEY, 250.0)
        Glyphs.registerDefault(KEY_IGNORERED, False)
        Glyphs.registerDefault(KEY_LIVEPREVIEW, True)
        Glyphs.registerDefault(KEY_CURSIVY, False)
        Glyphs.registerDefault(KEY_CONTRAST, True)
        Glyphs.registerDefault(KEY_CONTRASTFACTOR, CURSIVY_CONTRAST_DEFAULT)
        Glyphs.registerDefault(KEY_SHAPE, True)
        Glyphs.registerDefault(KEY_SHAPEFACTOR, CURSIVY_SHAPE_DEFAULT)
        Glyphs.registerDefault(KEY_WEIGHT, True)
        Glyphs.registerDefault(KEY_HSTEM, "")
        Glyphs.registerDefault(KEY_VSTEM, "")

        # Width / Keep stems / Nodes-at-extremes are per-use, not sticky: always open
        # at their defaults regardless of what a previous session left.
        Glyphs.defaults[KEY_WIDTH] = 100.0
        Glyphs.defaults[KEY_STEMOFFSET] = 0.0
        Glyphs.defaults[KEY_EXTREMES] = False
        # Stem overrides are font-specific: always reopen on "auto" (Font Info stems).
        Glyphs.defaults[KEY_HSTEM] = ""
        Glyphs.defaults[KEY_VSTEM] = ""

        g = self.paletteView.group
        angle = self._coerceAngle(Glyphs.defaults[KEY_ANGLE], 9.0)
        g.angle.set(self._formatAngle(angle))
        g.extremes.set(False)
        g.setAngle.set(bool(Glyphs.defaults[KEY_SETANGLE]))
        g.ignoreRed.set(bool(Glyphs.defaults[KEY_IGNORERED]))
        g.livePreview.set(bool(Glyphs.defaults[KEY_LIVEPREVIEW]))
        g.keepStems.set(self._formatStem(0.0))
        g.keepStemsSlider.set(self._clampStem(0.0))
        g.width.set(self._formatWidth(100.0))
        g.widthSlider.set(self._clampWidth(100.0))
        g.slantGuides.set(bool(Glyphs.defaults[KEY_SLANTGUIDES]))
        g.showStems.set(bool(Glyphs.defaults[KEY_SHOWSTEMS]))
        g.stemLine.set(self._formatStemLine(Glyphs.defaults[KEY_STEMLINEY]))
        g.cursivy.set(bool(Glyphs.defaults[KEY_CURSIVY]))
        g.contrast.set(bool(Glyphs.defaults[KEY_CONTRAST]))
        g.contrastFactor.set(
            self._formatFactor(
                self._coerceFactor(
                    Glyphs.defaults[KEY_CONTRASTFACTOR], CURSIVY_CONTRAST_DEFAULT
                )
            )
        )
        g.shape.set(bool(Glyphs.defaults[KEY_SHAPE]))
        g.shapeFactor.set(
            self._formatFactor(
                self._coerceFactor(Glyphs.defaults[KEY_SHAPEFACTOR], CURSIVY_SHAPE_DEFAULT)
            )
        )
        g.weight.set(bool(Glyphs.defaults[KEY_WEIGHT]))
        g.hStem.set("")
        g.vStem.set("")
        self._syncCursivyUI()

        # Stable per-glyph upright-advance reference for the live preview (see filter).
        self._uprightCache = {}
        # Upright guide snapshots for the live guide-slant preview (accumulation-free).
        self._uprightGuidesLocal = {}
        self._uprightGuidesGlobal = {}

        # Apply the live angle + guides before the first preview so it shows right away.
        self._liveAngleOrig = {}
        self._applyLiveAngle()
        self._addStemsDrawCallback()
        self.update()

        # Hide the framework's OK button and install the dismissal hooks. Done now and
        # again next run-loop tick, since the panel may not exist yet at start().
        self.hideActionButton_(None)
        self.installCloseObserver_(None)
        self.hookCancelButton_(None)
        try:
            self.performSelector_withObject_afterDelay_("hideActionButton:", None, 0.0)
            self.performSelector_withObject_afterDelay_(
                "installCloseObserver:", None, 0.0
            )
            self.performSelector_withObject_afterDelay_(
                "hookCancelButton:", None, 0.0
            )
        except Exception:
            pass

    # ---- framework OK / Cancel: the dialog's buttons target the plugin directly ----
    # (GSFilterPlugin wires them to confirmDialog: / cancelDialog: in
    # makeWindowController), so overriding here catches OK, Cancel and Esc however they
    # are triggered — no button hunting. Not @objc.python_method on purpose.

    def confirmDialog_(self, sender):
        # OK ("Apply preview") keeps the previewed outlines, so the live italic angle and
        # the slanted guides stay as part of the result. Stop the overlay, let the
        # framework finish (it restores the shadows and re-runs process: → filter() one
        # last time, so the guide caches must still be intact here), THEN forget the
        # per-session caches.
        self._removeStemsDrawCallback()
        try:
            objc.super(SmartItalicsG4Filter, self).confirmDialog_(sender)
        except Exception:
            pass
        self._liveAngleOrig = {}
        self._uprightGuidesLocal = {}
        self._uprightGuidesGlobal = {}

    def cancelDialog_(self, sender):
        # Cancel / Esc: stop the overlay, undo the live angle + guides, then let the
        # framework dismiss the dialog and restore the shadow layers.
        self._removeStemsDrawCallback()
        self._restoreLiveAngle()
        self._restoreLiveGuides()
        try:
            objc.super(SmartItalicsG4Filter, self).cancelDialog_(sender)
        except Exception:
            pass

    def hideActionButton_(self, sender):
        # Hide the framework's OK button (Return key equiv) so only our apply buttons
        # remain; the Cancel button (Esc) is left alone.
        try:
            w = self.dialog.window()
        except Exception:
            w = None
        if w is None:
            return
        btn = self._findButtonByKeyEquiv(w.contentView(), "\r")
        if btn is None:
            return
        try:
            btn.setHidden_(True)
            btn.setEnabled_(False)
            btn.setKeyEquivalent_("")
        except Exception:
            pass

    def installCloseObserver_(self, sender):
        # Restore the live-preview italic angle whenever the dialog window closes.
        if NSNotificationCenter is None:
            return
        try:
            w = self.dialog.window()
        except Exception:
            w = None
        if w is None:
            return
        nc = NSNotificationCenter.defaultCenter()
        try:
            nc.removeObserver_name_object_(self, NSWindowWillCloseNotification, None)
        except Exception:
            pass
        try:
            nc.addObserver_selector_name_object_(
                self, "windowWillClose:", NSWindowWillCloseNotification, w
            )
        except Exception:
            pass

    def windowWillClose_(self, notification):
        self._removeStemsDrawCallback()
        self._restoreLiveAngle()
        self._restoreLiveGuides()
        try:
            if NSNotificationCenter is not None:
                NSNotificationCenter.defaultCenter().removeObserver_(self)
        except Exception:
            pass

    def hookCancelButton_(self, sender):
        # Reroute the framework's Cancel/Esc button through smartItalicsCancel_ to
        # restore the angle. The window-close observer often doesn't fire for this
        # dialog's Cancel (it's hidden, not closed), so this is the reliable path.
        try:
            w = self.dialog.window()
        except Exception:
            w = None
        if w is None:
            return
        btn = self._findButtonByKeyEquiv(w.contentView(), "\x1b")
        if btn is None:
            return
        try:
            if str(btn.action()) == "smartItalicsCancel:":
                return  # already hooked
            self._cancelOrigTarget = btn.target()
            self._cancelOrigAction = btn.action()
            btn.setTarget_(self)
            btn.setAction_("smartItalicsCancel:")
        except Exception:
            pass

    def smartItalicsCancel_(self, sender):
        # Undo the live-preview italic angle + guides and stop the overlay, then forward
        # to the framework's original Cancel action so the dialog dismisses normally.
        self._removeStemsDrawCallback()
        self._restoreLiveAngle()
        self._restoreLiveGuides()
        act = getattr(self, "_cancelOrigAction", None)
        tgt = getattr(self, "_cancelOrigTarget", None)
        if act is not None and NSApplication is not None:
            try:
                # sendAction_to_from_ routes up the responder chain when tgt is nil.
                NSApplication.sharedApplication().sendAction_to_from_(act, tgt, sender)
                return
            except Exception:
                pass
        # Fallbacks: cancel via the window controller, else close the window.
        try:
            w = self.dialog.window()
        except Exception:
            w = None
        try:
            wc = w.windowController() if w is not None else None
            if wc is not None and wc.respondsToSelector_("cancelDialog:"):
                wc.cancelDialog_(sender)
                return
        except Exception:
            pass
        try:
            if w is not None:
                w.close()
        except Exception:
            pass

    # ---- helpers ----

    @objc.python_method
    def _fwValue(self, key):
        # Read a framework-maintained value (e.g. "shadowLayers"/"layers") via KVC
        # then plain attribute — the access path differs across Glyphs versions.
        for getter in (
            lambda: self.valueForKey_(key),
            lambda: getattr(self, key, None),
        ):
            try:
                v = getter()
                if v:
                    return v
            except Exception:
                pass
        return None

    @objc.python_method
    def _coerceAngle(self, value, fallback):
        try:
            return float(value)
        except Exception:
            return fallback

    @objc.python_method
    def _formatAngle(self, value):
        # One decimal max (e.g. 9, 9.5) — the slider otherwise emits long floats.
        return "%g" % round(self._coerceAngle(value, 9.0), 1)

    @objc.python_method
    def _readAngle(self):
        try:
            return float(self.paletteView.group.angle.get())
        except Exception:
            return None

    @objc.python_method
    def _coerceWidth(self, value, fallback):
        try:
            return float(value)
        except Exception:
            return fallback

    @objc.python_method
    def _clampWidth(self, value):
        return max(WIDTH_MIN, min(WIDTH_MAX, float(value)))

    @objc.python_method
    def _formatWidth(self, value):
        # Whole percent (no long floats from the slider).
        return "%g" % round(self._coerceWidth(value, 100.0), 0)

    @objc.python_method
    def _readWidth(self):
        # Width as a percentage from the dialog (100 = no change). Falls back to
        # 100 on a bad value so the slant never silently collapses the outline.
        try:
            return float(self.paletteView.group.width.get())
        except Exception:
            return 100.0

    @objc.python_method
    def _widthFactor(self):
        # The percentage as a scale factor for the paths (1.0 = no change).
        return self._readWidth() / 100.0

    @objc.python_method
    def _coerceStem(self, value, fallback):
        try:
            return float(value)
        except Exception:
            return fallback

    @objc.python_method
    def _clampStem(self, value):
        return max(STEM_MIN, min(STEM_MAX, float(value)))

    @objc.python_method
    def _formatStem(self, value):
        # Font units with one decimal (slider snaps to ints; typing keeps decimals).
        return "%g" % round(self._coerceStem(value, 0.0), 1)

    @objc.python_method
    def _readStem(self):
        # Keep-stems horizontal offset in font units (0 = off). Falls back to 0 on
        # a bad value so the slant never accidentally fattens the outline.
        try:
            return float(self.paletteView.group.keepStems.get())
        except Exception:
            return 0.0

    @objc.python_method
    def _formatStemLine(self, value):
        try:
            return "%g" % round(float(value), 0)
        except Exception:
            return "250"

    @objc.python_method
    def _readStemLine(self):
        # Y (font units) of the stem-measurement line.
        try:
            return float(self.paletteView.group.stemLine.get())
        except Exception:
            return 250.0

    @objc.python_method
    def _applyLiveAngle(self):
        # Live master state for the preview: set the master's italic angle (gated on
        # "Set Angle") so the edit view measures sidebearings ALONG the slant, and slant
        # the master's GLOBAL guides (gated on "Slant guides"). Both record their pre-
        # preview state once so the close/cancel hooks can restore it.
        if not hasattr(self, "_liveAngleOrig"):
            self._liveAngleOrig = {}
        # No live preview → no live master state either (leave the font as it is).
        if not bool(Glyphs.defaults[KEY_LIVEPREVIEW]):
            return
        font = Glyphs.font
        if not font:
            return
        m = font.selectedFontMaster
        if m is None:
            return
        angle = self._readAngle()
        if angle is None:
            return
        if bool(Glyphs.defaults[KEY_SETANGLE]):
            try:
                before = float(m.italicAngle)
                self._liveAngleOrig.setdefault(m.id, before)
                if abs(before - float(angle)) > 1e-6:
                    m.italicAngle = float(angle)
            except Exception:
                pass
        if bool(Glyphs.defaults[KEY_SLANTGUIDES]):
            self._applyLiveGlobalGuides(m, angle)

    @objc.python_method
    def _restoreLiveAngle(self):
        # Put every master we touched back to its pre-preview italic angle.
        orig = getattr(self, "_liveAngleOrig", None)
        if not orig:
            self._liveAngleOrig = {}
            return
        font = Glyphs.font
        if font:
            byId = {mm.id: mm for mm in font.masters}
            for mid, a in orig.items():
                mm = byId.get(mid)
                if mm is not None:
                    try:
                        mm.italicAngle = float(a)
                    except Exception:
                        pass
        self._liveAngleOrig = {}

    @objc.python_method
    def _applyLiveGlobalGuides(self, m, angle):
        # Slant the master's global guides from their cached upright snapshot (idempotent).
        if not hasattr(self, "_uprightGuidesGlobal"):
            self._uprightGuidesGlobal = {}
        snap = self._uprightGuidesGlobal.get(m.id)
        if snap is None:
            snap = _snapshot_guides(m)
            self._uprightGuidesGlobal[m.id] = snap
        preRun = 0.0
        if hasattr(self, "_liveAngleOrig"):
            preRun = self._liveAngleOrig.get(m.id, 0.0)
        shear = math.tan(math.radians(float(angle))) - math.tan(math.radians(float(preRun)))
        _apply_slant_to_guides(m, snap, shear, 0.0)

    @objc.python_method
    def _restoreLiveGuides(self):
        # Restore both global (master) and local (per-layer) guides to upright, and clear
        # the caches. Called on dialog close/cancel and before an Apply.
        font = Glyphs.font
        gcache = getattr(self, "_uprightGuidesGlobal", None) or {}
        lcache = getattr(self, "_uprightGuidesLocal", None) or {}
        if font:
            byId = {mm.id: mm for mm in font.masters}
            for mid, snap in gcache.items():
                mm = byId.get(mid)
                if mm is not None:
                    _restore_guides(mm, snap)
            for (gname, mid), snap in lcache.items():
                try:
                    gl = font.glyphs[gname]
                    layer = gl.layers[mid] if gl is not None else None
                except Exception:
                    layer = None
                if layer is not None:
                    _restore_guides(layer, snap)
        self._uprightGuidesGlobal = {}
        self._uprightGuidesLocal = {}

    @objc.python_method
    def _syncDefaults(self):
        g = self.paletteView.group
        a = self._readAngle()
        if a is not None:
            Glyphs.defaults[KEY_ANGLE] = a
        Glyphs.defaults[KEY_EXTREMES] = bool(g.extremes.get())
        Glyphs.defaults[KEY_SETANGLE] = bool(g.setAngle.get())
        Glyphs.defaults[KEY_STEMOFFSET] = self._readStem()
        Glyphs.defaults[KEY_WIDTH] = self._readWidth()
        Glyphs.defaults[KEY_SLANTGUIDES] = bool(g.slantGuides.get())
        Glyphs.defaults[KEY_SHOWSTEMS] = bool(g.showStems.get())
        Glyphs.defaults[KEY_STEMLINEY] = self._readStemLine()
        Glyphs.defaults[KEY_IGNORERED] = bool(g.ignoreRed.get())
        Glyphs.defaults[KEY_LIVEPREVIEW] = bool(g.livePreview.get())
        Glyphs.defaults[KEY_CURSIVY] = bool(g.cursivy.get())
        Glyphs.defaults[KEY_CONTRAST] = bool(g.contrast.get())
        Glyphs.defaults[KEY_CONTRASTFACTOR] = self._readFactor(
            g.contrastFactor, CURSIVY_CONTRAST_DEFAULT
        )
        Glyphs.defaults[KEY_SHAPE] = bool(g.shape.get())
        Glyphs.defaults[KEY_SHAPEFACTOR] = self._readFactor(
            g.shapeFactor, CURSIVY_SHAPE_DEFAULT
        )
        Glyphs.defaults[KEY_WEIGHT] = bool(g.weight.get())
        h = self._coerceOptionalFloat(g.hStem.get())
        v = self._coerceOptionalFloat(g.vStem.get())
        Glyphs.defaults[KEY_HSTEM] = "" if h is None else "%g" % h
        Glyphs.defaults[KEY_VSTEM] = "" if v is None else "%g" % v

    # ---- dialog callbacks ----

    @objc.python_method
    def angleCallback_(self, sender):
        # Typed angle: persist, re-apply the live angle, re-render.
        self._syncDefaults()
        self._applyLiveAngle()
        self.update()

    @objc.python_method
    def widthCallback_(self, sender):
        # Typed Width value: sync the slider (clamped) and re-render the preview.
        w = self._readWidth()
        self.paletteView.group.widthSlider.set(self._clampWidth(w))
        self._syncDefaults()
        self.update()

    @objc.python_method
    def widthSliderCallback_(self, sender):
        value = float(sender.get())
        self.paletteView.group.width.set(self._formatWidth(value))
        self._syncDefaults()
        self.update()

    @objc.python_method
    def stemCallback_(self, sender):
        # Typed Keep stems value: sync the slider (clamped) and re-render.
        s = self._readStem()
        self.paletteView.group.keepStemsSlider.set(self._clampStem(s))
        self._syncDefaults()
        self.update()

    @objc.python_method
    def stemSliderCallback_(self, sender):
        value = float(sender.get())
        self.paletteView.group.keepStems.set(self._formatStem(value))
        self._syncDefaults()
        self.update()

    @objc.python_method
    def toggleCallback_(self, sender):
        self._syncDefaults()
        # Toggling "Set Angle in FontInfo" flips the live preview on/off too.
        if bool(Glyphs.defaults[KEY_SETANGLE]):
            self._applyLiveAngle()
        else:
            self._restoreLiveAngle()
        self.update()

    @objc.python_method
    def guidesCallback_(self, sender):
        # Toggling "Slant guides": slant the global guides now (local ones follow in the
        # next preview redraw), or restore them all to upright when turning it off.
        self._syncDefaults()
        if bool(Glyphs.defaults[KEY_SLANTGUIDES]):
            self._applyLiveAngle()
        else:
            self._restoreLiveGuides()
        self.update()

    @objc.python_method
    def showStemsCallback_(self, sender):
        # Just persist + force a redraw; the overlay reads KEY_SHOWSTEMS live.
        self._syncDefaults()
        self.update()

    @objc.python_method
    def livePreviewCallback_(self, sender):
        # Preview on → apply the live angle / guides again; off → put the master back
        # and let the next redraw show the pristine outline (filter() returns early).
        self._syncDefaults()
        if bool(Glyphs.defaults[KEY_LIVEPREVIEW]):
            self._applyLiveAngle()
        else:
            self._restoreLiveAngle()
            self._restoreLiveGuides()
        self.update()

    @objc.python_method
    def stemLineCallback_(self, sender):
        # Typed stem-line Y: persist and re-render the overlay.
        self._syncDefaults()
        self.update()

    # ---- Cursivy (Glyphs 4) ----

    @objc.python_method
    def _cursivyAvailable(self):
        return _cursivy_available()

    @objc.python_method
    def _coerceOptionalFloat(self, value):
        # "" / None / garbage -> None (meaning "auto"); else a float. Accepts a comma.
        if value is None:
            return None
        try:
            s = str(value).strip()
        except Exception:
            return None
        if not s:
            return None
        try:
            return float(s.replace(",", "."))
        except Exception:
            return None

    @objc.python_method
    def _coerceFactor(self, value, default):
        v = self._coerceOptionalFloat(value)
        return default if v is None else v

    @objc.python_method
    def _readFactor(self, field, default):
        try:
            return self._coerceFactor(field.get(), default)
        except Exception:
            return default

    @objc.python_method
    def _clampFactor(self, value):
        return max(FACTOR_MIN, min(FACTOR_MAX, float(value)))

    @objc.python_method
    def _formatFactor(self, value):
        try:
            return "%g" % round(float(value), 2)
        except Exception:
            return "%g" % CURSIVY_CONTRAST_DEFAULT

    @objc.python_method
    def _selectedMaster(self):
        try:
            return Glyphs.font.selectedFontMaster
        except Exception:
            return None

    @objc.python_method
    def _autoStem(self, kind):
        # The Font Info stem the correction would use when the field is on "auto".
        h, v = _master_stems(self._selectedMaster())
        return h if kind == "hstem" else v

    @objc.python_method
    def _cursivySettings(self):
        # The dialog's Cursivy settings as the dict _slant_one_layer expects, or None when
        # Cursivy is off (or this Glyphs has no GlyphsCore correction routine).
        g = self.paletteView.group
        try:
            on = bool(g.cursivy.get())
        except Exception:
            on = False
        if not on or not self._cursivyAvailable():
            return None
        contrast = 0.0
        if bool(g.contrast.get()):
            contrast = self._readFactor(g.contrastFactor, CURSIVY_CONTRAST_DEFAULT)
        shape = 0.0
        if bool(g.shape.get()):
            shape = self._readFactor(g.shapeFactor, CURSIVY_SHAPE_DEFAULT)
        return {
            "contrast": contrast,
            "shape": shape,
            "thickness": CURSIVY_WEIGHT_FACTOR if bool(g.weight.get()) else 0.0,
            "hStem": self._coerceOptionalFloat(g.hStem.get()),
            "vStem": self._coerceOptionalFloat(g.vStem.get()),
        }

    @objc.python_method
    def _cursivySettingsFromParameters(self, customParameters):
        # Export path: `cursivy:1; contrast:0.5; shape:0.5; weight:1; hstem:80; vstem:90`.
        # A factor of 0 (or weight:0) disables that correction; stems default to Font Info.
        # Without a `cursivy` key the dialog state applies (like the other parameters).
        if "cursivy" not in customParameters:
            return self._cursivySettings()
        try:
            if not int(float(customParameters["cursivy"])):
                return None
        except Exception:
            return None
        if not self._cursivyAvailable():
            return None

        def num(key, default):
            try:
                return float(customParameters[key])
            except Exception:
                return default

        return {
            "contrast": num("contrast", CURSIVY_CONTRAST_DEFAULT),
            "shape": num("shape", CURSIVY_SHAPE_DEFAULT),
            "thickness": CURSIVY_WEIGHT_FACTOR if num("weight", 1.0) else 0.0,
            "hStem": self._coerceOptionalFloat(customParameters.get("hstem")),
            "vStem": self._coerceOptionalFloat(customParameters.get("vstem")),
        }

    @objc.python_method
    def _syncCursivyUI(self):
        # Enable the sub-controls only while Cursivy is on (and available), show the Font
        # Info stems as the "auto" placeholders, and refresh the status line (which stems
        # the correction will use, or why it is inactive).
        g = self.paletteView.group
        available = self._cursivyAvailable()
        on = available and bool(g.cursivy.get())
        try:
            g.cursivy.enable(available)
        except Exception:
            pass
        for w in (
            g.contrast,
            g.contrastFactor,
            g.contrastSlider,
            g.shape,
            g.shapeFactor,
            g.shapeSlider,
            g.weight,
            g.hStem,
            g.vStem,
        ):
            try:
                w.enable(on)
            except Exception:
                pass
        # Sliders follow the typed factors (clamped to 0–1; the fields accept more).
        try:
            g.contrastSlider.set(
                self._clampFactor(self._readFactor(g.contrastFactor, CURSIVY_CONTRAST_DEFAULT))
            )
            g.shapeSlider.set(
                self._clampFactor(self._readFactor(g.shapeFactor, CURSIVY_SHAPE_DEFAULT))
            )
        except Exception:
            pass
        mh, mv = _master_stems(self._selectedMaster())
        for field, val in ((g.hStem, mh), (g.vStem, mv)):
            try:
                field.setPlaceholder("auto" if val is None else "%g" % val)
            except Exception:
                pass
        try:
            g.cursivyStatus.set(self._cursivyStatusText(on, available, mh, mv))
        except Exception:
            pass

    @objc.python_method
    def _cursivyStatusText(self, on, available, mh, mv):
        if not available:
            return "Needs Glyphs 4 (GlyphsCore correction not found)"
        if not on:
            return ""
        g = self.paletteView.group
        if not bool(g.contrast.get()) and not bool(g.shape.get()):
            return "Needs Contrast or Shape (Weight alone is inactive)"
        hOverride = self._coerceOptionalFloat(g.hStem.get())
        vOverride = self._coerceOptionalFloat(g.vStem.get())
        h = mh if hOverride is None else hOverride
        v = mv if vOverride is None else vOverride
        if h is None or v is None or h <= CURSIVY_STEM_MIN or v <= CURSIVY_STEM_MIN:
            return "No stems (Font Info > Masters > Stems): inactive"
        src = "Font Info" if (hOverride is None and vOverride is None) else "custom"
        return "Using stems H %g / V %g (%s)" % (h, v, src)

    @objc.python_method
    def cursivyCallback_(self, sender):
        # Any Cursivy checkbox / field: persist, refresh the sub-controls + status, re-render.
        self._syncDefaults()
        self._syncCursivyUI()
        self.update()

    @objc.python_method
    def contrastSliderCallback_(self, sender):
        # Slider -> field (two decimals), then the normal Cursivy path.
        self.paletteView.group.contrastFactor.set(self._formatFactor(float(sender.get())))
        self.cursivyCallback_(sender)

    @objc.python_method
    def shapeSliderCallback_(self, sender):
        self.paletteView.group.shapeFactor.set(self._formatFactor(float(sender.get())))
        self.cursivyCallback_(sender)

    @objc.python_method
    def applySelection_(self, sender):
        self._runScope("selection")

    @objc.python_method
    def applyMaster_(self, sender):
        self._runScope("master")

    @objc.python_method
    def applyFont_(self, sender):
        self._runScope("font")

    @objc.python_method
    def _runScope(self, scope):
        font = Glyphs.font
        if not font:
            return
        self._syncDefaults()

        angle = self._readAngle()
        if angle is None:
            Glyphs.showNotification("RST Smart Italics", "Invalid angle")
            return

        setItalicAngle = bool(Glyphs.defaults[KEY_SETANGLE])
        doExtremes = bool(Glyphs.defaults[KEY_EXTREMES])
        stemOffset = self._readStem()
        widthFactor = self._widthFactor()
        slantGuides = bool(Glyphs.defaults[KEY_SLANTGUIDES])
        cursivy = self._cursivySettings()
        ignoreRed = bool(Glyphs.defaults[KEY_IGNORERED])

        # Stop drawing the overlay and restore the pre-preview angle + guides so
        # _apply_to_layers starts from the original (un-slanted) geometry.
        self._removeStemsDrawCallback()
        self._restoreLiveAngle()
        self._restoreLiveGuides()

        # Resolve target layers BEFORE dismissing (dismissing clears the preview's
        # selection state).
        if scope == "selection":
            layers = list(font.selectedLayers or [])
        else:
            masters = (
                list(font.masters) if scope == "font" else [font.selectedFontMaster]
            )
            layers = []
            for g in font.glyphs:
                for mst in masters:
                    layer = g.layers[mst.id]
                    if layer:
                        layers.append(layer)

        # Snapshot the pristine shadow layers BEFORE dismissing (dismissal re-shears
        # the edited glyph); _apply_to_layers reverts from these before reading.
        previewShadow = self._previewShadowMap()

        # Dismiss through the framework to release the edit-view preview lock (a raw
        # close leaves node editing frozen).
        self._closeDialog()

        n = _apply_to_layers(
            layers,
            angle,
            setItalicAngle,
            doExtremes,
            previewShadow,
            stemOffset,
            widthFactor,
            slantGuides,
            cursivy,
            ignoreRed,
        )
        Glyphs.showNotification("RST Smart Italics", "Done (%d layer(s))" % n)

    @objc.python_method
    def _previewShadowMap(self):
        # (glyphName, masterId) -> independent copy of each pristine shadow layer the
        # framework keeps in "shadowLayers", captured before dismissal. See ARCHITECTURE.
        out = {}
        shadowLayers = self._fwValue("shadowLayers")
        layers = self._fwValue("layers")
        if not shadowLayers or not layers:
            return out
        for k in range(min(len(shadowLayers), len(layers))):
            real = layers[k]
            shadow = shadowLayers[k]
            try:
                key = (real.parent.name, real.associatedMasterId)
            except Exception:
                continue
            # Store an INDEPENDENT copy: we only use it after _closeDialog(), and
            # the framework can mutate (or alias) the live shadow object during
            # dismissal, so a held reference would no longer be pristine.
            try:
                out[key] = shadow.copy()
            except Exception:
                out[key] = shadow
        return out

    @objc.python_method
    def _closeDialog(self):
        # Dismiss via the window controller's cancelDialog: to release the edit-view
        # preview lock (fallbacks: click Cancel, or close the window).
        try:
            w = self.dialog.window()
        except Exception:
            w = None
        if w is None:
            return

        # Preferred: ask the window controller to cancel the dialog.
        try:
            wc = w.windowController()
        except Exception:
            wc = None
        if wc is not None and wc.respondsToSelector_("cancelDialog:"):
            try:
                wc.cancelDialog_(None)
                return
            except Exception:
                pass

        # Fallback: click the Cancel button (keyEquivalent == Esc) directly.
        btn = self._findButtonByKeyEquiv(w.contentView(), "\x1b")
        if btn is not None:
            try:
                btn.performClick_(None)
                return
            except Exception:
                pass

        # Last resort: close the window outright (old behavior).
        try:
            parent = w.sheetParent()
        except Exception:
            parent = None
        try:
            if parent is not None:
                parent.endSheet_(w)
            else:
                w.close()
        except Exception:
            pass

    @objc.python_method
    def _findButtonByKeyEquiv(self, view, key):
        # Depth-first search for an NSControl whose keyEquivalent matches `key`.
        if view is None:
            return None
        try:
            if str(view.keyEquivalent()) == key:
                return view
        except Exception:
            pass  # not a control / no keyEquivalent
        try:
            subs = list(view.subviews())
        except Exception:
            subs = []
        for sub in subs:
            found = self._findButtonByKeyEquiv(sub, key)
            if found is not None:
                return found
        return None

    # ---- live vertical-stem-width overlay ("Show stems") ----

    @objc.python_method
    def _addStemsDrawCallback(self):
        if Glyphs is None:
            return
        # Hold ONE strong reference to the bound method: otherwise the temporary gets
        # garbage-collected and the callback silently stops firing, and removeCallback
        # wouldn't match a freshly-created bound method either.
        self._drawStemsRef = self._drawStems
        self._overlayActive = True
        # Register through the Python API only (Glyphs.addCallback / removeCallback):
        # it wraps the function and keys it by name, and that pair removes cleanly.
        # Never use the ObjC selectors here — GSApplication does answer
        # removeCallback:, but as a no-op for a Python function, which is what left
        # the overlay running after Apply.
        try:
            Glyphs.addCallback(self._drawStemsRef, DRAWFOREGROUND)
        except Exception:
            pass

    @objc.python_method
    def _removeStemsDrawCallback(self):
        if Glyphs is None:
            return
        # The flag stops _drawStems even if the unregistration below were to fail.
        self._overlayActive = False
        ref = getattr(self, "_drawStemsRef", None)
        if ref is None:
            return
        try:
            Glyphs.removeCallback(ref, DRAWFOREGROUND)
        except Exception:
            try:
                Glyphs.removeCallback(ref)
            except Exception:
                pass
        self._drawStemsRef = None
        try:
            Glyphs.redraw()
        except Exception:
            pass

    @objc.python_method
    def _stemMeasureY(self, layer):
        # The measurement line height comes from the "Stem line (y)" slider/field, so the
        # user can drag it live. Shear preserves y, so this is valid on the sheared layer.
        try:
            return self._readStemLine()
        except Exception:
            return 250.0

    @objc.python_method
    def _measureStemWidths(self, shearedLayer, y):
        # Horizontal widths of the FILLED spans where the line y crosses the outline —
        # i.e. the vertical-stem thicknesses. Returns [(x0, x1, width), ...].
        # Span the line from node-derived extents (bounds can be flaky here).
        try:
            nx = [float(n.x) for p in shearedLayer.paths for n in p.nodes]
            if not nx:
                return []
            x0 = min(nx) - 100.0
            x1 = max(nx) + 100.0
        except Exception:
            return []
        res = None
        p0 = NSMakePoint(x0, y) if NSMakePoint else (x0, y)
        p1 = NSMakePoint(x1, y) if NSMakePoint else (x1, y)
        try:
            res = shearedLayer.intersectionsBetweenPoints_endPoint_(p0, p1)
        except Exception:
            try:
                res = shearedLayer.intersectionsBetweenPoints(p0, p1)
            except Exception:
                res = None
        if not res:
            return []
        pts = list(res)
        if len(pts) >= 2:
            pts = pts[1:-1]  # drop the segment endpoints
        xs = sorted(float(p.x) for p in pts)
        out = []
        for i in range(0, len(xs) - 1, 2):
            out.append((xs[i], xs[i + 1], xs[i + 1] - xs[i]))
        return out

    @objc.python_method
    def _drawStems(self, layer, info):
        # Edit-view overlay: measure the displayed (already-sheared) layer's vertical stems
        # at the measurement line and label each width. Defensive throughout.
        try:
            if not getattr(self, "_overlayActive", False):
                return
            if layer is None or NSColor is None or NSString is None:
                return
            if not bool(Glyphs.defaults[KEY_SHOWSTEMS]):
                return
            # Only the active glyph (skip neighbors in the tab — less clutter, faster).
            try:
                sel = Glyphs.font.selectedLayers
                act = sel[0] if sel else None
                if act is not None and not (
                    layer.parent is not None
                    and act.parent is not None
                    and layer.parent.name == act.parent.name
                    and layer.associatedMasterId == act.associatedMasterId
                ):
                    return
            except Exception:
                pass
            # Measure the displayed layer DIRECTLY (it is already the sheared preview).
            # No layer.copy() — a detached copy returns empty bounds in this context.
            nx = [float(n.x) for p in layer.paths for n in p.nodes]
            if not nx or max(nx) - min(nx) <= 0:
                return
            y = self._stemMeasureY(layer)
            widths = self._measureStemWidths(layer, y)
            if not widths:
                return
            scale = 1.0
            try:
                scale = float(info["Scale"])
            except Exception:
                pass
            if scale <= 0:
                scale = 1.0
            self._paintStemLabels(widths, y, scale)
        except Exception:
            pass

    @objc.python_method
    def _paintStemLabels(self, widths, y, scale):
        # Blue rounded "pills" with white numbers centred on the measurement line, like
        # Glyphs' native measurement readout. Sizes are divided by the view scale so the
        # pills stay a constant on-screen size.
        blue = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.16, 0.44, 0.92, 1.0)
        white = NSColor.whiteColor()
        # Thin measurement line across the measured span.
        try:
            if NSBezierPath is not None:
                x0 = min(w[0] for w in widths)
                x1 = max(w[1] for w in widths)
                line = NSBezierPath.bezierPath()
                line.moveToPoint_(NSMakePoint(x0, y))
                line.lineToPoint_(NSMakePoint(x1, y))
                line.setLineWidth_(1.0 / scale)
                NSColor.colorWithCalibratedRed_green_blue_alpha_(
                    0.16, 0.44, 0.92, 0.30
                ).set()
                line.stroke()
        except Exception:
            pass
        fontSize = 11.0 / scale
        try:
            font = NSFont.boldSystemFontOfSize_(fontSize)
        except Exception:
            font = NSFont.systemFontOfSize_(fontSize)
        attrs = {NSFontAttributeName: font, NSForegroundColorAttributeName: white}
        padX = 6.0 / scale
        padY = 2.5 / scale
        for x0, x1, w in widths:
            try:
                midx = (x0 + x1) * 0.5
                s = NSString.stringWithString_("%d" % int(round(w)))
                tsize = s.sizeWithAttributes_(attrs)
                tw = float(tsize.width)
                th = float(tsize.height)
                rw = tw + 2.0 * padX
                rh = th + 2.0 * padY
                rx = midx - rw * 0.5
                ry = y - rh * 0.5
                if NSBezierPath is not None and NSMakeRect is not None:
                    rect = NSMakeRect(rx, ry, rw, rh)
                    pill = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                        rect, rh * 0.5, rh * 0.5
                    )
                    blue.set()
                    pill.fill()
                s.drawAtPoint_withAttributes_(
                    NSMakePoint(midx - tw * 0.5, ry + padY), attrs
                )
            except Exception:
                pass

    # ---- the actual filter (live preview + Apply to selection + export) ----

    @objc.python_method
    def filter(self, layer, inEditView, customParameters):
        # Live preview off: the framework has already restored the pristine outline for
        # this redraw; leave it alone. Custom parameters / export are unaffected.
        if inEditView and not bool(Glyphs.defaults[KEY_LIVEPREVIEW]):
            return

        # Angle: from a custom parameter on export, else the dialog value.
        if "angle" in customParameters:
            try:
                angle = float(customParameters["angle"])
            except Exception:
                return
        else:
            angle = self._readAngle()
            if angle is None:
                return

        if "extremes" in customParameters:
            doExtremes = bool(int(customParameters["extremes"]))
        else:
            doExtremes = bool(Glyphs.defaults[KEY_EXTREMES])

        if "width" in customParameters:
            try:
                widthFactor = float(customParameters["width"]) / 100.0
            except Exception:
                widthFactor = 1.0
        else:
            widthFactor = self._widthFactor()

        if "keepstems" in customParameters:
            try:
                stemOffset = float(customParameters["keepstems"])
            except Exception:
                stemOffset = 0.0
        else:
            stemOffset = self._readStem()

        # Ignore red glyphs: leave them untouched (the preview shows them upright).
        if "ignorered" in customParameters:
            try:
                ignoreRed = bool(int(float(customParameters["ignorered"])))
            except Exception:
                ignoreRed = False
        else:
            ignoreRed = bool(Glyphs.defaults[KEY_IGNORERED])
        if ignoreRed and _glyph_is_red(getattr(layer, "parent", None)):
            return

        # Cursivy (Glyphs 4): from the custom parameter on export, else the dialog.
        cursivy = self._cursivySettingsFromParameters(customParameters)

        # Local guides: in the edit view, slant them from a cached upright snapshot when
        # "Slant guides" is on (idempotent, no accumulation); otherwise leave them put,
        # and if they were slanted earlier in this session restore them to upright.
        uprightGuides = None
        if inEditView:
            if "slantguides" in customParameters:
                slantGuides = bool(int(customParameters["slantguides"]))
            else:
                slantGuides = bool(Glyphs.defaults[KEY_SLANTGUIDES])
            if not hasattr(self, "_uprightGuidesLocal"):
                self._uprightGuidesLocal = {}
            gkey = (
                layer.parent.name if layer.parent is not None else "?",
                getattr(layer, "associatedMasterId", None),
            )
            if slantGuides:
                uprightGuides = self._uprightGuidesLocal.get(gkey)
                if uprightGuides is None:
                    uprightGuides = _snapshot_guides(layer)
                    self._uprightGuidesLocal[gkey] = uprightGuides
            else:
                cached = self._uprightGuidesLocal.get(gkey)
                if cached is not None:
                    _restore_guides(layer, cached)

        # currentAngle is 0 (the framework hands us the pristine outline each redraw).
        # In the edit-view preview WITH "Set Angle" on we replicate the apply: shear +
        # restore the upright sidebearings (+ Width / Keep stems). Otherwise just shear.
        setAngle = bool(Glyphs.defaults[KEY_SETANGLE])
        if inEditView and setAngle:
            # Keep stems / Width let the advance grow, which leaks into layer.width
            # (the framework persists width across redraws). Cache the upright advance
            # on first sight and reset it each redraw so the reference stays stable.
            if not hasattr(self, "_uprightCache"):
                self._uprightCache = {}
            ukey = (
                layer.parent.name if layer.parent is not None else "?",
                getattr(layer, "associatedMasterId", None),
            )
            uw = self._uprightCache.setdefault(ukey, float(layer.width))
            try:
                layer.width = float(uw)
            except Exception:
                pass
            b = layer.bounds
            capturedSB = (
                float(b.origin.x),
                float(uw) - (float(b.origin.x) + float(b.size.width)),
            )
            _slant_one_layer(
                layer,
                angle,
                0.0,
                capturedSB,
                stemOffset,
                widthFactor,
                uprightGuides,
                cursivy,
            )
        else:
            _slant_one_layer(
                layer, angle, 0.0, None, stemOffset, widthFactor, uprightGuides, cursivy
            )

        # Optional nodes-at-extremes cleanup (also runs in the live preview; the real
        # layer stays pristine, so worst case is a cosmetic preview glitch).
        if doExtremes:
            _nodes_at_extremes(layer)

    @objc.python_method
    def generateCustomParameter(self):
        s = "%s; angle:%s; extremes:%s; keepstems:%s; width:%s; ignorered:%d" % (
            self.__class__.__name__,
            self._formatAngle(Glyphs.defaults[KEY_ANGLE]),
            1 if bool(Glyphs.defaults[KEY_EXTREMES]) else 0,
            self._formatStem(Glyphs.defaults[KEY_STEMOFFSET]),
            self._formatWidth(Glyphs.defaults[KEY_WIDTH]),
            1 if bool(Glyphs.defaults[KEY_IGNORERED]) else 0,
        )
        if bool(Glyphs.defaults[KEY_CURSIVY]):
            contrast = 0.0
            if bool(Glyphs.defaults[KEY_CONTRAST]):
                contrast = self._coerceFactor(
                    Glyphs.defaults[KEY_CONTRASTFACTOR], CURSIVY_CONTRAST_DEFAULT
                )
            shape = 0.0
            if bool(Glyphs.defaults[KEY_SHAPE]):
                shape = self._coerceFactor(
                    Glyphs.defaults[KEY_SHAPEFACTOR], CURSIVY_SHAPE_DEFAULT
                )
            s += "; cursivy:1; contrast:%s; shape:%s; weight:%d" % (
                self._formatFactor(contrast),
                self._formatFactor(shape),
                1 if bool(Glyphs.defaults[KEY_WEIGHT]) else 0,
            )
            for key, name in ((KEY_HSTEM, "hstem"), (KEY_VSTEM, "vstem")):
                v = self._coerceOptionalFloat(Glyphs.defaults[key])
                if v is not None:
                    s += "; %s:%g" % (name, v)
        return s

    @objc.python_method
    def __file__(self):
        return __file__
