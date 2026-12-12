# MenuTitle: RST Change Weight
# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
from __future__ import division, print_function, unicode_literals

import traceback
import math

import AppKit
import objc
from AppKit import NSAffineTransform, NSBezierPath, NSButton, NSColor, NSMenuItem, NSSegmentedControl, NSSlider, NSTextField, NSView
from Foundation import NSObject, NSMakePoint, NSMakeRect, NSTimer
from GlyphsApp import Glyphs, CURVE, LINE, OFFCURVE

try:
	from GlyphsApp import DRAWBACKGROUND as BOLDIFY_DRAW_OPERATION
except Exception:
	BOLDIFY_DRAW_OPERATION = None
try:
	from GlyphsApp import DRAWFOREGROUND as BOLDIFY_FALLBACK_DRAW_OPERATION
except Exception:
	BOLDIFY_FALLBACK_DRAW_OPERATION = BOLDIFY_DRAW_OPERATION

try:
	from GlyphsApp import FILTER_MENU
except Exception:
	FILTER_MENU = None

from GlyphsApp.plugins import GeneralPlugin


PLUGIN_VERSION = "0.1"
EPS = 1e-6
MIN_HORIZONTAL_SEGMENT_LENGTH = 25.0
DEFAULT_OFFSET_H = 0.0
DEFAULT_OFFSET_V = 0.0
DEFAULT_WIDTH_GROWTH = 100.0
MIN_WIDTH_PERCENT = 0.0
MAX_WIDTH_PERCENT = 200.0
PREVIEW_DEBOUNCE_SECONDS = 0.16
ARROW_UP_KEY = 126
ARROW_DOWN_KEY = 125
SHIFT_MASK = getattr(AppKit, "NSEventModifierFlagShift", getattr(AppKit, "NSShiftKeyMask", 1 << 17))
COMMAND_MASK = getattr(AppKit, "NSEventModifierFlagCommand", getattr(AppKit, "NSCommandKeyMask", 1 << 20))

# Quadratic non-linear mapping for H/V weight sliders: fine control near center, full range at extremes.
_WEIGHT_SLIDER_MAX = 120.0
_WEIGHT_SLIDER_POWER = 2.0

# Only remove nodes that are almost perfectly redundant; outline fidelity wins over node count.
COLLINEAR_SCORE_THRESHOLD = 0.25

DEBUG_BOLDIFY = False


def _weightSliderToValue(rawPos):
	"""Map linear slider position [-120,120] → non-linear effective value (less sensitive near 0)."""
	if rawPos == 0.0:
		return 0.0
	ratio = abs(rawPos) / _WEIGHT_SLIDER_MAX
	return math.copysign(_WEIGHT_SLIDER_MAX * (ratio ** _WEIGHT_SLIDER_POWER), rawPos)


def _weightValueToSlider(value):
	"""Map effective weight value back to linear slider position."""
	if value == 0.0:
		return 0.0
	ratio = min(abs(value) / _WEIGHT_SLIDER_MAX, 1.0)
	return math.copysign(_WEIGHT_SLIDER_MAX * (ratio ** (1.0 / _WEIGHT_SLIDER_POWER)), value)


def floatOrNone(value):
	try:
		return float(str(value).strip())
	except Exception:
		return None


def drawBoldifyOriginalCallback(layer, info):
	"""Module-level Glyphs drawing callback for original-outline comparison."""
	try:
		plugin = BoldifyPlugin.sharedInstance
		if plugin is not None:
			plugin.drawOriginalOutline(layer, info)
	except Exception:
		print(traceback.format_exc())


class BoldifyNumberField(NSTextField):
	"""Numeric text field with arrow-key stepping."""

	def keyDown_(self, event):
		try:
			if event.keyCode() in (ARROW_UP_KEY, ARROW_DOWN_KEY):
				delegate = self.delegate()
				if delegate is not None and delegate.stepNumberField(self, event):
					return
		except Exception:
			pass
		NSTextField.keyDown_(self, event)


class BoldifyEngine(object):
	"""Live preview engine adapted from the Change Weight script."""

	def __init__(self):
		self.previewBackups = {}
		self.previewSignature = None
		self.previewSettingsSignature = None
		self.offsetCurveFilter = None

	def applyLive(self, settings):
		font = Glyphs.font
		if font is None:
			return "No font open."

		targetLayers, backupLayers = self.layersForCurrentSelection(font, settings.get("mode", "current"))
		if not targetLayers:
			self.resetPreview()
			return "Open or select a glyph."

		signature = self.signatureForLayers(targetLayers)
		settingsSignature = self.settingsSignature(settings)
		if signature == self.previewSignature and settingsSignature == self.previewSettingsSignature:
			return "Preview active."

		if signature != self.previewSignature:
			self.resetPreview()
			self.captureBackups(backupLayers)
			self.previewSignature = signature

		self.previewSettingsSignature = settingsSignature
		self.restorePreview(clear=False)
		status = self.applyToLayers(font, targetLayers, settings, useUndo=False)
		if status != "Preview active.":
			self.previewSettingsSignature = None
		Glyphs.redraw()
		return status or "Preview active."

	def commitPreview(self, settings):
		font = Glyphs.font
		if font is None:
			return "No font open."
		targetLayers, backupLayers = self.layersForCurrentSelection(font, settings.get("mode", "current"))
		if not targetLayers:
			self.resetPreview()
			return "Open or select a glyph."
		self.restorePreview(clear=True)
		status = self.applyToLayers(font, targetLayers, settings, useUndo=True)
		Glyphs.redraw()
		return status or "Applied."

	def resetPreview(self):
		self.restorePreview(clear=True)
		Glyphs.redraw()
		return "Preview reset."

	def layersForCurrentSelection(self, font, mode="current"):
		selectedLayers = [layer for layer in getattr(font, "selectedLayers", []) if layer is not None]
		glyphs = []
		seenGlyphNames = set()
		for layer in selectedLayers:
			glyph = getattr(layer, "parent", None)
			if glyph is not None and glyph.name not in seenGlyphNames:
				seenGlyphNames.add(glyph.name)
				glyphs.append(glyph)

		if not glyphs:
			return [], []

		if mode == "masters":
			targetLayers = []
			for glyph in glyphs:
				targetLayers.extend([layer for layer in glyph.layers if self.isMasterLayer(layer)])
			if not targetLayers:
				targetLayers = selectedLayers
		elif mode == "all":
			targetLayers = []
			for glyph in glyphs:
				targetLayers.extend(list(glyph.layers))
		else:
			targetLayers = selectedLayers

		backupLayers = []
		for glyph in glyphs:
			backupLayers.extend(list(glyph.layers))

		return targetLayers, backupLayers

	def isMasterLayer(self, layer):
		try:
			return bool(layer.isMasterLayer)
		except Exception:
			pass
		try:
			return getattr(layer, "associatedMasterId", None) == getattr(layer, "layerId", None)
		except Exception:
			return False

	def signatureForLayers(self, layers):
		return tuple(
			"%s/%s" % (getattr(getattr(layer, "parent", None), "name", "?"), getattr(layer, "layerId", id(layer)))
			for layer in layers
		)

	def settingsSignature(self, settings):
		return (
			settings.get("mode", "current"),
			round(float(settings.get("offsetH", 0.0)), 3),
			round(float(settings.get("offsetV", 0.0)), 3),
			round(float(settings.get("widthGrowth", 0.0)), 3),
			bool(settings.get("lockWidth")),
			bool(settings.get("lockHeight", True)),
		)

	def captureBackups(self, layers):
		self.previewBackups = {}
		for layer in layers:
			key = self.layerKey(layer)
			backupLayer = self.copyLayer(layer)
			if backupLayer is None:
				continue
			self.previewBackups[key] = {
				"layer": layer,
				"backup": backupLayer,
				"anchors": self.snapshotAnchors(layer),
				"lsb": getattr(layer, "LSB", 0.0),
				"rsb": getattr(layer, "RSB", 0.0),
			}

	def restorePreview(self, clear=False):
		for record in list(self.previewBackups.values()):
			self.restoreLayer(record["layer"], record["backup"], record.get("anchors"))
		if clear:
			self.previewBackups = {}
			self.previewSignature = None
			self.previewSettingsSignature = None

	def layerKey(self, layer):
		glyph = getattr(layer, "parent", None)
		return "%s/%s" % (getattr(glyph, "name", "?"), getattr(layer, "layerId", id(layer)))

	def copyLayer(self, layer):
		try:
			return layer.copy()
		except Exception:
			pass
		try:
			return layer.copyDecomposedLayer()
		except Exception:
			return None

	def restoreLayer(self, layer, backupLayer, anchorsMap=None):
		if layer is None or backupLayer is None:
			return
		try:
			fresh = backupLayer.copy()
		except Exception:
			fresh = backupLayer
		try:
			layer.shapes = fresh.shapes
		except Exception:
			pass
		try:
			layer.width = fresh.width
		except Exception:
			pass
		try:
			layer.anchors = fresh.anchors
		except Exception:
			if anchorsMap:
				self.restoreAnchorPositions(layer, anchorsMap)

	def restoreAnchorPositions(self, layer, anchorsMap):
		try:
			for anchor in layer.anchors:
				if anchor.name in anchorsMap:
					anchor.position = anchorsMap[anchor.name]
		except Exception:
			pass

	def applyToLayers(self, font, targetLayers, settings, useUndo=False):
		offsetH = float(settings.get("offsetH", DEFAULT_OFFSET_H))
		offsetV = float(settings.get("offsetV", DEFAULT_OFFSET_V))
		widthPercent = max(MIN_WIDTH_PERCENT, min(MAX_WIDTH_PERCENT, float(settings.get("widthGrowth", DEFAULT_WIDTH_GROWTH))))
		lockWidth = bool(settings.get("lockWidth"))
		lockHeight = bool(settings.get("lockHeight", True))

		offsetCurve = self.findOffsetCurveFilter()
		if offsetCurve is None:
			Glyphs.showNotification("RST Change Weight", "Offset Curve filter not found.")
			return "Offset Curve unavailable."

		glyphMap = {}
		for layer in targetLayers:
			glyph = getattr(layer, "parent", None)
			if glyph is not None:
				glyphMap.setdefault(glyph, []).append(layer)

		font.disableUpdateInterface()
		try:
			for glyph, layers in glyphMap.items():
				if useUndo:
					try:
						glyph.beginUndo()
					except Exception:
						pass
				try:
					self.applyToGlyph(font, glyph, layers, offsetCurve, offsetH, offsetV, widthPercent, lockWidth, lockHeight)
				finally:
					if useUndo:
						try:
							glyph.endUndo()
						except Exception:
							pass
		except Exception:
			print(traceback.format_exc())
			return "Could not apply."
		finally:
			font.enableUpdateInterface()
		return "Applied." if useUndo else "Preview active."

	def applyToGlyph(self, font, glyph, layers, offsetCurve, offsetH, offsetV, widthPercent, lockWidth, lockHeight=True):
		cache = {}
		for layer in layers:
			if not self.layerHasPaths(layer):
				continue
			boundsTuple = self.layerBoundsTuple(layer)
			lsb, rsb = self.originalSidebearingsForLayer(layer)
			cache[layer.layerId] = {
				"bounds": boundsTuple,
				"outlineWidth": boundsTuple[2],
				"anchors": self.snapshotAnchors(layer),
				"nodes": self.snapshotNodeCounts(layer),
				"nodeSignature": self.snapshotNodeSignature(layer),
				"lsb": lsb,
				"rsb": rsb,
			}

		usedLayerAPI = False
		for layer in layers:
			data = cache.get(layer.layerId)
			nodeSignature = data.get("nodeSignature") if data else None
			if self.layerHasPaths(layer) and self.applyOffsetCurveToLayer(offsetCurve, layer, offsetH, offsetV, nodeSignature):
				usedLayerAPI = True

		if not usedLayerAPI:
			nonTargetBackups = self.captureLocalNonTargetBackups(glyph, layers)
			try:
				offsetCurve.processFont_withArguments_(
					font,
					[
						"GlyphsFilterOffsetCurve",
						str(offsetH),
						str(offsetV),
						"0",
						"0.5",
						"include:%s" % glyph.name,
					],
				)
			except Exception:
				print(traceback.format_exc())
				return
			finally:
				self.restoreNonTargetLayers(nonTargetBackups)

		for layer in layers:
			data = cache.get(layer.layerId)
			if not data:
				continue
			dx, dy = self.restoreBoundsPathsOnly(layer, data["bounds"], lockWidth, lockHeight)
			pivotX = layer.bounds.origin.x
			scaleX = 1.0
			if not lockWidth:
				if abs(widthPercent - DEFAULT_WIDTH_GROWTH) > EPS:
					pivotX, scaleX = self.setOutlineWidthPercent(layer, data["outlineWidth"], widthPercent)
			self.restoreLSBAndRSBFromBounds(layer, data["lsb"], data["rsb"])
			self.applyAnchorXTransformKeepY(layer, data["anchors"], dx=dx, pivotX=pivotX, scaleX=scaleX)
			self.reduceExtraNodesBestEffort(layer, data["nodes"])

	def findOffsetCurveFilter(self):
		if self.offsetCurveFilter is not None:
			return self.offsetCurveFilter
		try:
			for thisFilter in Glyphs.filters:
				if thisFilter.__class__.__name__ == "GlyphsFilterOffsetCurve":
					self.offsetCurveFilter = thisFilter
					return thisFilter
		except Exception:
			pass
		return None

	def captureLocalNonTargetBackups(self, glyph, targetLayers):
		localBackups = []
		targetIds = set([getattr(layer, "layerId", id(layer)) for layer in targetLayers])
		for layer in glyph.layers:
			if getattr(layer, "layerId", id(layer)) in targetIds:
				continue
			backupLayer = self.copyLayer(layer)
			if backupLayer is None:
				continue
			localBackups.append({
				"layer": layer,
				"backup": backupLayer,
				"anchors": self.snapshotAnchors(layer),
			})
		return localBackups

	def restoreNonTargetLayers(self, localBackups):
		for record in localBackups:
			self.restoreLayer(record["layer"], record["backup"], record.get("anchors"))

	def applyOffsetCurveToLayer(self, offsetCurve, layer, offsetH, offsetV, nodeSignature=None):
		if not hasattr(offsetCurve, "filter"):
			return False
		if nodeSignature is None:
			return self.applyOffsetCurveToLayerRaw(offsetCurve, layer, offsetH, offsetV)
		backupLayer = self.copyLayer(layer)
		if backupLayer is None:
			return self.applyOffsetCurveToLayerRaw(offsetCurve, layer, offsetH, offsetV)
		if self.applyOffsetCurveToLayerRaw(offsetCurve, layer, offsetH, offsetV) and self.nodeSignatureMatches(layer, nodeSignature):
			return True
		self.restoreLayer(layer, backupLayer)

		bestLayer = None
		bestFactor = 0.0
		lowFactor = 0.0
		highFactor = 1.0
		for _ in range(12):
			testFactor = (lowFactor + highFactor) * 0.5
			self.restoreLayer(layer, backupLayer)
			if self.applyOffsetCurveToLayerRaw(offsetCurve, layer, offsetH * testFactor, offsetV * testFactor) and self.nodeSignatureMatches(layer, nodeSignature):
				bestFactor = testFactor
				bestLayer = self.copyLayer(layer)
				lowFactor = testFactor
			else:
				highFactor = testFactor

		if bestLayer is not None and bestFactor > 0.0:
			self.restoreLayer(layer, bestLayer)
		else:
			self.restoreLayer(layer, backupLayer)
		return True

	def applyOffsetCurveToLayerRaw(self, offsetCurve, layer, offsetH, offsetV):
		try:
			offsetCurve.filter(layer, False, {0: offsetH, 1: offsetV, 2: 0, 3: 0.5})
			return True
		except Exception:
			return False

	def layerHasPaths(self, layer):
		try:
			return bool(layer and layer.paths and len(layer.paths) > 0)
		except Exception:
			return False

	def layerBoundsTuple(self, layer):
		bounds = layer.bounds
		return (bounds.origin.x, bounds.origin.y, bounds.size.width, bounds.size.height)

	def snapshotAnchors(self, layer):
		anchors = {}
		try:
			for anchor in layer.anchors:
				anchors[anchor.name] = (anchor.position.x, anchor.position.y)
		except Exception:
			pass
		return anchors

	def snapshotNodeCounts(self, layer):
		try:
			result = []
			for path in layer.paths:
				total = len(path.nodes)
				curves = sum(1 for n in path.nodes if n.type == CURVE)
				result.append((total, curves))
			return result
		except Exception:
			return []

	def snapshotNodeSignature(self, layer):
		try:
			return [tuple(node.type for node in path.nodes) for path in layer.paths]
		except Exception:
			return []

	def nodeSignatureMatches(self, layer, signature):
		try:
			current = self.snapshotNodeSignature(layer)
			return current == signature
		except Exception:
			return False

	def applyTransformToPathsOnly(self, layer, transform):
		try:
			for path in layer.paths:
				try:
					path.applyTransform(transform)
				except Exception:
					for node in path.nodes:
						node.position = transform.transformPoint_(node.position)
		except Exception:
			pass

	def restoreBoundsPathsOnly(self, layer, boundsTuple, lockWidth=True, lockHeight=True):
		ox, oy, ow, oh = boundsTuple
		bounds = layer.bounds
		if bounds.size.width == 0 or bounds.size.height == 0:
			return (0.0, 0.0)
		scaleX = (ow / bounds.size.width) if lockWidth else 1.0
		scaleY = (oh / bounds.size.height) if (lockHeight and abs(oh) > EPS) else 1.0
		cx = bounds.origin.x + bounds.size.width / 2.0
		cy = bounds.origin.y + bounds.size.height / 2.0
		transform = NSAffineTransform.alloc().init()
		transform.translateXBy_yBy_(-cx, -cy)
		transform.scaleXBy_yBy_(scaleX, scaleY)
		transform.translateXBy_yBy_(cx, cy)
		self.applyTransformToPathsOnly(layer, transform)
		finalBounds = layer.bounds
		dx = ox - finalBounds.origin.x
		dy = (oy - finalBounds.origin.y) if lockHeight else 0.0
		move = NSAffineTransform.alloc().init()
		move.translateXBy_yBy_(dx, dy)
		self.applyTransformToPathsOnly(layer, move)
		return (dx, dy)

	def setOutlineWidthPercent(self, layer, originalWidth, widthPercent):
		bounds = layer.bounds
		currentWidth = bounds.size.width
		if currentWidth == 0 or originalWidth == 0:
			return (bounds.origin.x, 1.0)
		targetWidth = max(1.0, originalWidth * (widthPercent / 100.0))
		if abs(targetWidth - currentWidth) < 0.0001:
			return (bounds.origin.x, 1.0)
		scaleX = targetWidth / currentWidth
		pivotX = bounds.origin.x
		pivotY = bounds.origin.y + bounds.size.height / 2.0
		transform = NSAffineTransform.alloc().init()
		transform.translateXBy_yBy_(-pivotX, -pivotY)
		transform.scaleXBy_yBy_(scaleX, 1.0)
		transform.translateXBy_yBy_(pivotX, pivotY)
		self.applyTransformToPathsOnly(layer, transform)
		return (pivotX, scaleX)

	def originalSidebearingsForLayer(self, layer):
		record = self.previewBackups.get(self.layerKey(layer))
		if record is not None:
			return (
				record.get("lsb", getattr(layer, "LSB", 0.0)),
				record.get("rsb", getattr(layer, "RSB", 0.0)),
			)
		return (getattr(layer, "LSB", 0.0), getattr(layer, "RSB", 0.0))

	def restoreLSBAndRSBFromBounds(self, layer, lsb, rsb):
		# Keep the original spacing value stable while live preview rebuilds the outlines.
		try:
			layer.LSB = lsb
		except Exception:
			pass
		try:
			layer.RSB = rsb
			return
		except Exception:
			pass
		try:
			bounds = layer.bounds
			layer.width = bounds.origin.x + bounds.size.width + rsb
		except Exception:
			pass

	def applyAnchorXTransformKeepY(self, layer, anchorMap, dx=0.0, pivotX=None, scaleX=1.0):
		if not anchorMap:
			return
		if pivotX is None:
			pivotX = layer.bounds.origin.x
		try:
			for anchor in layer.anchors:
				if anchor.name not in anchorMap:
					continue
				x0, y0 = anchorMap[anchor.name]
				x1 = x0 + dx
				x2 = pivotX + (x1 - pivotX) * scaleX
				anchor.position = (x2, y0)
		except Exception:
			pass

	def reduceExtraNodesBestEffort(self, layer, desiredCounts):
		_TYPE = {LINE: "L", CURVE: "C", OFFCURVE: "O"}
		try:
			paths = layer.paths
		except Exception:
			return
		for pathIndex, path in enumerate(paths):
			if pathIndex >= len(desiredCounts):
				continue
			entry = desiredCounts[pathIndex]
			if isinstance(entry, tuple):
				targetTotal, targetCurves = entry[0], entry[1] if len(entry) >= 2 else None
			else:
				targetTotal, targetCurves = entry, None
			if DEBUG_BOLDIFY:
				try:
					currentCount = len(path.nodes)
					typeSeq = " ".join(_TYPE.get(n.type, "?") for n in path.nodes)
					print("Boldify path[%d]: target=%d(c=%s) current=%d  [%s]" % (
						pathIndex, targetTotal, targetCurves, currentCount, typeSeq))
				except Exception:
					pass
			while True:
				try:
					if len(path.nodes) <= targetTotal:
						break
					nodes = list(path.nodes)
					isClosed = bool(path.closed)
				except Exception:
					break
				currentCurves = sum(1 for n in nodes if n.type == CURVE)
				allowCurveRemoval = (targetCurves is not None and currentCurves > targetCurves)
				candidates = []
				for index, node in enumerate(nodes):
					if not node.prevNode or not node.nextNode:
						continue
					if node.type == LINE:
						if not isClosed and (index == 0 or index == len(nodes) - 1):
							continue
						if node.prevNode.type == OFFCURVE or node.nextNode.type == OFFCURVE:
							continue
						score = self.nodeRemovalScore(node.prevNode.position, node.position, node.nextNode.position)
						candidates.append((score, index))
					elif node.type == CURVE and allowCurveRemoval:
						if node.prevNode.type != OFFCURVE or node.nextNode.type != OFFCURVE:
							continue
						if not isClosed and (index == 0 or index == len(nodes) - 1):
							continue
						offXin = node.prevNode
						offXout = node.nextNode
						if not offXin.prevNode or not offXout.nextNode:
							continue
						score = self.nodeRemovalScore(offXin.position, node.position, offXout.position)
						candidates.append((score, index))
				candidates.sort(key=lambda item: item[0])
				removable = [c for c in candidates if c[0] < COLLINEAR_SCORE_THRESHOLD]
				if DEBUG_BOLDIFY:
					try:
						print("  candidates: %s" % [(round(s, 2), i) for s, i in candidates])
						print("  removable (<%s): %s" % (COLLINEAR_SCORE_THRESHOLD, [(round(s, 2), i) for s, i in removable]))
					except Exception:
						pass
				if not removable:
					if DEBUG_BOLDIFY:
						print("  → nothing removable, stopping")
					break
				try:
					if DEBUG_BOLDIFY:
						print("  → removing index %d (score %.2f)" % (removable[0][1], removable[0][0]))
					del path.nodes[removable[0][1]]
				except Exception:
					break

	def nodeRemovalScore(self, prevPoint, currentPoint, nextPoint):
		def dist(firstPoint, secondPoint):
			dx = firstPoint.x - secondPoint.x
			dy = firstPoint.y - secondPoint.y
			return (dx * dx + dy * dy) ** 0.5
		v1x = prevPoint.x - currentPoint.x
		v1y = prevPoint.y - currentPoint.y
		v2x = nextPoint.x - currentPoint.x
		v2y = nextPoint.y - currentPoint.y
		n1 = (v1x * v1x + v1y * v1y) ** 0.5
		n2 = (v2x * v2x + v2y * v2y) ** 0.5
		if n1 < EPS or n2 < EPS:
			angleDeviation = 0.0
		else:
			dot = max(-1.0, min(1.0, (v1x * v2x + v1y * v2y) / (n1 * n2)))
			angleDeviation = abs(math.pi - math.acos(dot))
		legs = dist(prevPoint, currentPoint) + dist(currentPoint, nextPoint)
		chordNorm = dist(prevPoint, nextPoint) / max(legs, EPS)
		return angleDeviation * 10.0 + chordNorm * 2.0


class BoldifyPlugin(GeneralPlugin):
	sharedInstance = None

	@objc.python_method
	def settings(self):
		self.name = "RST Change Weight"
		self.engine = BoldifyEngine()
		self.filterMenuItem = None
		self.floatingPanel = None
		self.showOriginalOutline = True
		self.drawingCallbackInstalled = False
		BoldifyPlugin.sharedInstance = self

	@objc.python_method
	def start(self):
		self.addFilterMenuItem()
		self.installDrawingCallback()

	@objc.python_method
	def addFilterMenuItem(self):
		if self.filterMenuItem is not None:
			return
		thisItem = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
			"RST Change Weight",
			self.openBoldify_,
			"b",
		)
		thisItem.setTarget_(self)
		try:
			thisItem.setKeyEquivalentModifierMask_(COMMAND_MASK | SHIFT_MASK)
		except Exception:
			pass
		thisMenu = self.filterMenu()
		if thisMenu is None:
			return
		try:
			thisMenu.append(thisItem)
		except Exception:
			try:
				thisMenu.addItem_(thisItem)
			except Exception:
				print(traceback.format_exc())
				return
		self.filterMenuItem = thisItem

	@objc.python_method
	def installDrawingCallback(self):
		if self.drawingCallbackInstalled:
			return
		triedOperations = []
		for operation in (BOLDIFY_DRAW_OPERATION, BOLDIFY_FALLBACK_DRAW_OPERATION):
			if operation is None or operation in triedOperations:
				continue
			triedOperations.append(operation)
			try:
				Glyphs.addCallback(drawBoldifyOriginalCallback, operation)
				self.drawingCallbackInstalled = True
				return
			except Exception:
				pass
		self.drawingCallbackInstalled = False
		print("RST Change Weight: could not install original-outline drawing callback.")

	@objc.python_method
	def filterMenu(self):
		if FILTER_MENU is not None:
			try:
				return Glyphs.menu[FILTER_MENU]
			except Exception:
				pass
		for thisKey in ("Filter", "Filters"):
			try:
				return Glyphs.menu[thisKey]
			except Exception:
				pass
		try:
			mainMenu = AppKit.NSApp.mainMenu()
			for thisItem in mainMenu.itemArray():
				if thisItem.title() in ("Filter", "Filters"):
					return thisItem.submenu()
		except Exception:
			pass
		return None

	def openBoldify_(self, sender):
		if self.floatingPanel is None:
			self.floatingPanel = BoldifyFloatingPanel(self.engine)
		self.floatingPanel.show()

	@objc.python_method
	def drawOriginalOutline(self, layer, info):
		if not self.showOriginalOutline or layer is None:
			return
		record = self.engine.previewBackups.get(self.engine.layerKey(layer))
		if not record:
			return
		backupLayer = record.get("backup")
		if backupLayer is None or not self.engine.layerHasPaths(backupLayer):
			return
		outlinePath = self.bezierPathForLayer(backupLayer)
		if outlinePath is None:
			return
		scale = self.zoomScale(info)
		NSColor.colorWithCalibratedRed_green_blue_alpha_(0.0, 0.45, 0.75, 0.35).setStroke()
		outlinePath.setLineWidth_(1.2 / scale)
		outlinePath.setLineDash_count_phase_([7.0 / scale, 4.0 / scale], 2, 0.0)
		outlinePath.stroke()

	@objc.python_method
	def bezierPathForLayer(self, layer):
		outlinePath = NSBezierPath.bezierPath()
		hasSegments = False
		try:
			paths = layer.paths
		except Exception:
			return None
		for path in paths:
			if self.appendGlyphPathToBezier(path, outlinePath):
				hasSegments = True
		return outlinePath if hasSegments else None

	@objc.python_method
	def appendGlyphPathToBezier(self, glyphPath, outlinePath):
		try:
			nodes = list(glyphPath.nodes)
		except Exception:
			return False
		if not nodes:
			return False
		onCurveIndices = [index for index, node in enumerate(nodes) if not self.isOffcurveNode(node)]
		if not onCurveIndices:
			return False
		closed = bool(getattr(glyphPath, "closed", True))
		startIndex = onCurveIndices[0]
		outlinePath.moveToPoint_(self.nodePoint(nodes[startIndex]))
		if closed:
			segmentPairs = [
				(onCurveIndices[index], onCurveIndices[(index + 1) % len(onCurveIndices)])
				for index in range(len(onCurveIndices))
			]
		else:
			segmentPairs = [
				(onCurveIndices[index], onCurveIndices[index + 1])
				for index in range(len(onCurveIndices) - 1)
			]
		for currentIndex, nextIndex in segmentPairs:
			controls = self.nodesBetween(nodes, currentIndex, nextIndex)
			self.appendSegment(outlinePath, nodes[nextIndex], controls, startNode=nodes[currentIndex])
		if closed:
			try:
				outlinePath.closePath()
			except Exception:
				pass
		return True

	@objc.python_method
	def nodesBetween(self, nodes, firstIndex, secondIndex):
		if secondIndex > firstIndex:
			return nodes[firstIndex + 1:secondIndex]
		return nodes[firstIndex + 1:] + nodes[:secondIndex]

	@objc.python_method
	def appendSegment(self, outlinePath, endNode, controls, startNode=None):
		offcurves = [node for node in controls if self.isOffcurveNode(node)]
		if len(offcurves) >= 2:
			outlinePath.curveToPoint_controlPoint1_controlPoint2_(
				self.nodePoint(endNode),
				self.nodePoint(offcurves[0]),
				self.nodePoint(offcurves[1]),
			)
		elif len(offcurves) == 1:
			endPt = self.nodePoint(endNode)
			offPt = self.nodePoint(offcurves[0])
			if startNode is not None:
				startPt = self.nodePoint(startNode)
				cp1 = NSMakePoint(
					startPt.x + (2.0 / 3.0) * (offPt.x - startPt.x),
					startPt.y + (2.0 / 3.0) * (offPt.y - startPt.y),
				)
				cp2 = NSMakePoint(
					endPt.x + (2.0 / 3.0) * (offPt.x - endPt.x),
					endPt.y + (2.0 / 3.0) * (offPt.y - endPt.y),
				)
			else:
				cp1 = offPt
				cp2 = offPt
			outlinePath.curveToPoint_controlPoint1_controlPoint2_(endPt, cp1, cp2)
		else:
			outlinePath.lineToPoint_(self.nodePoint(endNode))

	@objc.python_method
	def isOffcurveNode(self, node):
		try:
			return node.type == OFFCURVE
		except Exception:
			return str(getattr(node, "type", "")) == str(OFFCURVE)

	@objc.python_method
	def nodePoint(self, node):
		position = node.position
		try:
			return NSMakePoint(position.x, position.y)
		except Exception:
			return NSMakePoint(position[0], position[1])

	@objc.python_method
	def zoomScale(self, info):
		if hasattr(info, "get"):
			for key in ("Scale", "scale", "Zoom", "zoom"):
				value = info.get(key)
				if value is not None:
					try:
						return max(float(value), 0.001)
					except Exception:
						pass
		font = Glyphs.font
		if font is not None and getattr(font, "currentTab", None) is not None:
			try:
				return max(float(font.currentTab.scale), 0.001)
			except Exception:
				pass
		return 1.0

	@objc.python_method
	def __del__(self):
		try:
			self.engine.resetPreview()
		except Exception:
			pass
		try:
			Glyphs.removeCallback(drawBoldifyOriginalCallback)
		except Exception:
			pass
		try:
			if self.filterMenuItem is not None and self.filterMenuItem.menu() is not None:
				self.filterMenuItem.menu().removeItem_(self.filterMenuItem)
		except Exception:
			pass

	@objc.python_method
	def __file__(self):
		return __file__


if True:
	class BoldifyWindowController(NSObject):
		"""Floating Boldify controls."""

		@objc.python_method
		def settings(self):
			self.name = "RST Change Weight"
			self.engine = BoldifyEngine()
			self.pendingApplyTimer = None
			self.syncingLinkedWeights = False
			self.dialog = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 340, 354))
			self.makeControls()

		@objc.python_method
		def makeControls(self):
			self.addLabel("Target", 18, 320, 52)
			self.modeControl = NSSegmentedControl.alloc().initWithFrame_(NSMakeRect(104, 320, 218, 24))
			self.modeControl.setSegmentCount_(3)
			for index, label in enumerate(["Layer", "Master", "All"]):
				self.modeControl.setLabel_forSegment_(label, index)
				self.modeControl.setWidth_forSegment_(72, index)
			self.modeControl.setSelectedSegment_(0)
			self.modeControl.setTarget_(self)
			self.modeControl.setAction_(self.optionChanged_)
			self.dialog.addSubview_(self.modeControl)

			self.livePreview = self.addCheckbox("Live preview", 282, True)
			self.showOriginal = self.addCheckbox("Show original", 258, True)
			self.linkWeights = self.addCheckbox("Link H/V", 234, True)

			y = 200
			self.hSlider, self.hField = self.addSliderRow("H weight", y, -120, 120, DEFAULT_OFFSET_H)
			y -= 36
			self.vSlider, self.vField = self.addSliderRow("V weight", y, -120, 120, DEFAULT_OFFSET_V)
			y -= 36
			self.growthSlider, self.growthField = self.addSliderRow(
				"Width %",
				y,
				MIN_WIDTH_PERCENT,
				MAX_WIDTH_PERCENT,
				DEFAULT_WIDTH_GROWTH,
			)
			self.lockWidth = self.addCheckbox("Lock width", 96, False)
			self.lockHeight = self.addCheckbox("Keep height", 68, True)

			self.statusLabel = NSTextField.alloc().initWithFrame_(NSMakeRect(18, 46, 304, 18))
			self.statusLabel.setStringValue_("Ready.")
			self.statusLabel.setEditable_(False)
			self.statusLabel.setBordered_(False)
			self.statusLabel.setDrawsBackground_(False)
			self.statusLabel.setFont_(AppKit.NSFont.systemFontOfSize_(10))
			self.dialog.addSubview_(self.statusLabel)

			self.applyButton = self.addButton("Apply", 18, 18, 84, self.applyButton_)
			self.resetButton = self.addButton("Reset", 120, 18, 84, self.resetButton_)
			self.cancelButton = self.addButton("Cancel", 222, 18, 84, self.cancelButton_)
			try:
				self.applyButton.setKeyEquivalent_("\r")
				self.resetButton.setKeyEquivalent_("\x1b")
			except Exception:
				pass

		@objc.python_method
		def addLabel(self, title, x, y, w=76):
			label = NSTextField.alloc().initWithFrame_(NSMakeRect(x, y + 4, w, 18))
			label.setStringValue_(title)
			label.setEditable_(False)
			label.setBordered_(False)
			label.setDrawsBackground_(False)
			label.setFont_(AppKit.NSFont.systemFontOfSize_(11))
			self.dialog.addSubview_(label)
			return label

		@objc.python_method
		def addSliderRow(self, title, y, minValue, maxValue, value):
			self.addLabel(title, 18, y)
			slider = NSSlider.alloc().initWithFrame_(NSMakeRect(104, y, 162, 22))
			slider.setMinValue_(float(minValue))
			slider.setMaxValue_(float(maxValue))
			slider.setFloatValue_(float(value))
			slider.setContinuous_(True)
			slider.setTarget_(self)
			slider.setAction_(self.sliderChanged_)
			self.dialog.addSubview_(slider)
			field = BoldifyNumberField.alloc().initWithFrame_(NSMakeRect(274, y + 1, 48, 22))
			field.setStringValue_(self.formatValue(value))
			field.setTarget_(self)
			field.setAction_(self.fieldChanged_)
			field.setDelegate_(self)
			self.dialog.addSubview_(field)
			return slider, field

		@objc.python_method
		def addCheckbox(self, title, y, value):
			button = NSButton.alloc().initWithFrame_(NSMakeRect(18, y, 160, 20))
			button.setTitle_(title)
			try:
				buttonType = getattr(AppKit, "NSButtonTypeSwitch", None)
				if buttonType is None:
					buttonType = getattr(AppKit, "NSSwitchButton", None)
				if buttonType is not None:
					button.setButtonType_(buttonType)
			except Exception:
				pass
			button.setState_(1 if value else 0)
			button.setTarget_(self)
			button.setAction_(self.optionChanged_)
			self.dialog.addSubview_(button)
			return button

		@objc.python_method
		def addButton(self, title, x, y, width, action):
			button = NSButton.alloc().initWithFrame_(NSMakeRect(x, y, width, 26))
			button.setTitle_(title)
			button.setTarget_(self)
			button.setAction_(action)
			try:
				button.setBezelStyle_(1)
			except Exception:
				pass
			self.dialog.addSubview_(button)
			return button

		def sliderChanged_(self, sender):
			self.syncFieldForSlider(sender)
			self.syncLinkedWeightForSlider(sender)
			self.cancelPendingApply()
			if bool(self.livePreview.state()):
				self.applyLive()

		def fieldChanged_(self, sender):
			self.syncSliderForField(sender)
			self.syncLinkedWeightForField(sender)
			self.scheduleLiveApply()

		def controlTextDidChange_(self, notification):
			field = notification.object()
			self.syncSliderForField(field)
			self.syncLinkedWeightForField(field)
			self.scheduleLiveApply()

		def control_textView_doCommandBySelector_(self, control, textView, commandSelector):
			commandName = str(commandSelector)
			if "moveUp" in commandName:
				self.stepNumberField(control, AppKit.NSApp.currentEvent(), direction=1.0)
				return True
			if "moveDown" in commandName:
				self.stepNumberField(control, AppKit.NSApp.currentEvent(), direction=-1.0)
				return True
			return False

		@objc.python_method
		def stepNumberField(self, field, event=None, direction=None):
			slider = self.sliderForField(field)
			if slider is None:
				return False
			effective = floatOrNone(field.stringValue())
			if effective is None:
				effective = _weightSliderToValue(slider.floatValue()) if slider in (self.hSlider, self.vSlider) else slider.floatValue()
			if direction is None:
				direction = 1.0 if event is not None and event.keyCode() == ARROW_UP_KEY else -1.0
			modifierFlags = event.modifierFlags() if event is not None else 0
			step = 10.0 if modifierFlags & SHIFT_MASK else 1.0
			effective = max(-_WEIGHT_SLIDER_MAX, min(_WEIGHT_SLIDER_MAX, effective + direction * step)) if slider in (self.hSlider, self.vSlider) else max(slider.minValue(), min(slider.maxValue(), effective + direction * step))
			if slider in (self.hSlider, self.vSlider):
				slider.setFloatValue_(_weightValueToSlider(effective))
			else:
				slider.setFloatValue_(effective)
			field.setStringValue_(self.formatValue(effective))
			self.syncLinkedWeightForSlider(slider)
			self.scheduleLiveApply()
			return True

		def optionChanged_(self, sender):
			if sender == self.showOriginal:
				self.updateShowOriginalState()
				self.refreshEditView()
				return
			if sender == self.linkWeights and bool(self.linkWeights.state()):
				self.syncLinkedWeightForSlider(self.hSlider)
			self.resetEnginePreview()
			if sender == self.livePreview and not bool(self.livePreview.state()):
				return
			self.scheduleLiveApply()

		def applyButton_(self, sender):
			self.cancelPendingApply()
			status = self.engineForPreview().commitPreview(self.settingsDict())
			self.setStatus(status or "Applied.")
			self.refreshEditView()

		def resetButton_(self, sender):
			self.cancelPendingApply()
			self.resetEnginePreview()
			self.setDefaults()

		def cancelButton_(self, sender):
			self.cancelPendingApply()
			self.resetEnginePreview()
			self.closeWindow()

		@objc.python_method
		def syncFieldForSlider(self, slider):
			field = self.fieldForSlider(slider)
			if field is None:
				return
			raw = slider.floatValue()
			effective = _weightSliderToValue(raw) if slider in (self.hSlider, self.vSlider) else raw
			field.setStringValue_(self.formatValue(effective))

		@objc.python_method
		def syncSliderForField(self, field):
			slider = self.sliderForField(field)
			if slider is None:
				return
			value = floatOrNone(field.stringValue())
			if value is None:
				return
			if slider in (self.hSlider, self.vSlider):
				value = max(-_WEIGHT_SLIDER_MAX, min(_WEIGHT_SLIDER_MAX, value))
				slider.setFloatValue_(_weightValueToSlider(value))
			else:
				value = max(slider.minValue(), min(slider.maxValue(), value))
				slider.setFloatValue_(value)

		@objc.python_method
		def syncLinkedWeightForField(self, field):
			self.syncLinkedWeightForSlider(self.sliderForField(field))

		@objc.python_method
		def syncLinkedWeightForSlider(self, slider):
			if self.syncingLinkedWeights or not bool(self.linkWeights.state()):
				return
			if slider not in (self.hSlider, self.vSlider):
				return
			self.syncingLinkedWeights = True
			try:
				rawPos = slider.floatValue()
				targetSlider, targetField = (self.vSlider, self.vField) if slider == self.hSlider else (self.hSlider, self.hField)
				targetSlider.setFloatValue_(rawPos)
				targetField.setStringValue_(self.formatValue(_weightSliderToValue(rawPos)))
			finally:
				self.syncingLinkedWeights = False

		@objc.python_method
		def fieldForSlider(self, slider):
			if slider == self.hSlider:
				return self.hField
			if slider == self.vSlider:
				return self.vField
			if slider == self.growthSlider:
				return self.growthField
			return None

		@objc.python_method
		def sliderForField(self, field):
			if field == self.hField:
				return self.hSlider
			if field == self.vField:
				return self.vSlider
			if field == self.growthField:
				return self.growthSlider
			return None

		@objc.python_method
		def settingsDict(self):
			mode = ["current", "masters", "all"][max(0, min(2, self.modeControl.selectedSegment()))]
			return {
				"mode": mode,
				"offsetH": _weightSliderToValue(self.hSlider.floatValue()),
				"offsetV": _weightSliderToValue(self.vSlider.floatValue()),
				"widthGrowth": self.growthSlider.floatValue(),
				"lockWidth": bool(self.lockWidth.state()),
				"lockHeight": bool(self.lockHeight.state()),
				"livePreview": bool(self.livePreview.state()),
				"showOriginal": bool(self.showOriginal.state()),
			}

		@objc.python_method
		def applyLive(self):
			self.updateShowOriginalState()
			status = self.engineForPreview().applyLive(self.settingsDict())
			self.setStatus(status or "Preview active.")
			self.refreshEditView()

		@objc.python_method
		def scheduleLiveApply(self):
			if not bool(self.livePreview.state()):
				self.resetEnginePreview()
				return
			self.cancelPendingApply()
			try:
				self.pendingApplyTimer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
					PREVIEW_DEBOUNCE_SECONDS,
					self,
					"performDebouncedApply:",
					None,
					False,
				)
			except Exception:
				self.pendingApplyTimer = None
				self.applyLive()

		def performDebouncedApply_(self, timer):
			self.pendingApplyTimer = None
			self.applyLive()

		@objc.python_method
		def cancelPendingApply(self):
			if self.pendingApplyTimer is not None:
				try:
					self.pendingApplyTimer.invalidate()
				except Exception:
					pass
				self.pendingApplyTimer = None

		@objc.python_method
		def resetEnginePreview(self):
			self.engineForPreview().resetPreview()
			self.refreshEditView()

		@objc.python_method
		def updateShowOriginalState(self):
			plugin = BoldifyPlugin.sharedInstance
			if plugin is not None:
				plugin.showOriginalOutline = bool(self.showOriginal.state())

		@objc.python_method
		def refreshEditView(self):
			font = Glyphs.font
			if font is None or getattr(font, "currentTab", None) is None:
				return
			try:
				font.currentTab.graphicView().setNeedsDisplay_(True)
			except Exception:
				pass

		@objc.python_method
		def closeWindow(self):
			try:
				window = self.dialog.window()
				if window is not None:
					window.close()
			except Exception:
				pass

		def windowWillClose_(self, notification):
			try:
				self.cancelPendingApply()
				self.resetEnginePreview()
			except Exception:
				pass

		@objc.python_method
		def engineForPreview(self):
			plugin = BoldifyPlugin.sharedInstance
			if plugin is not None:
				return plugin.engine
			return self.engine

		@objc.python_method
		def setValues(self, hValue, vValue, growthValue):
			for slider, field, value in [
				(self.hSlider, self.hField, hValue),
				(self.vSlider, self.vField, vValue),
				(self.growthSlider, self.growthField, growthValue),
			]:
				if slider in (self.hSlider, self.vSlider):
					slider.setFloatValue_(_weightValueToSlider(float(value)))
				else:
					slider.setFloatValue_(float(value))
				field.setStringValue_(self.formatValue(float(value)))

		@objc.python_method
		def setDefaults(self):
			self.setValues(DEFAULT_OFFSET_H, DEFAULT_OFFSET_V, DEFAULT_WIDTH_GROWTH)
			self.lockWidth.setState_(0)
			self.lockHeight.setState_(1)
			self.modeControl.setSelectedSegment_(0)
			self.livePreview.setState_(1)
			self.linkWeights.setState_(1)
			self.showOriginal.setState_(1)
			self.updateShowOriginalState()
			self.setStatus("Reset.")

		@objc.python_method
		def setStatus(self, message):
			try:
				self.statusLabel.setStringValue_(message or "")
			except Exception:
				pass

		@objc.python_method
		def formatValue(self, value):
			value = float(value)
			if abs(value - int(value)) < 0.001:
				return str(int(value))
			return "%.1f" % value

		def minHeight(self):
			return 354

		def maxHeight(self):
			return 354

		def __del__(self):
			try:
				self.cancelPendingApply()
			except Exception:
				pass
			try:
				self.resetEnginePreview()
			except Exception:
				pass

		@objc.python_method
		def __file__(self):
			return __file__


	class BoldifyFloatingPanel(object):
		"""Floating window shown from the Filters menu."""

		def __init__(self, engine):
			try:
				self.palette = BoldifyWindowController.alloc().init()
			except Exception:
				self.palette = BoldifyWindowController()
			self.palette.settings()
			self.palette.engine = engine

			styleMask = (
				getattr(AppKit, "NSWindowStyleMaskTitled", getattr(AppKit, "NSTitledWindowMask", 1))
				| getattr(AppKit, "NSWindowStyleMaskClosable", getattr(AppKit, "NSClosableWindowMask", 2))
				| getattr(AppKit, "NSWindowStyleMaskUtilityWindow", getattr(AppKit, "NSUtilityWindowMask", 16))
			)
			backing = getattr(AppKit, "NSBackingStoreBuffered", 2)
			self.window = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
				NSMakeRect(0, 0, 340, 354),
				styleMask,
				backing,
				False,
			)
			self.window.setTitle_("RST Change Weight")
			self.window.setReleasedWhenClosed_(False)
			self.window.setContentView_(self.palette.dialog)
			self.window.setDelegate_(self.palette)
			try:
				self.window.setFloatingPanel_(True)
			except Exception:
				pass
			try:
				self.window.setHidesOnDeactivate_(False)
			except Exception:
				pass

		def show(self):
			try:
				visibleFrame = AppKit.NSScreen.mainScreen().visibleFrame()
				topLeft = NSMakePoint(visibleFrame.origin.x + 24, visibleFrame.origin.y + visibleFrame.size.height - 24)
				self.window.setFrameTopLeftPoint_(topLeft)
			except Exception:
				try:
					self.window.center()
				except Exception:
					pass
			self.window.makeKeyAndOrderFront_(None)
			try:
				AppKit.NSApp.activateIgnoringOtherApps_(True)
			except Exception:
				pass
