# MenuTitle: RST Smart Corners
# -*- coding: utf-8 -*-
# Version: 1.14
# Description: Non-destructive smart corners for Glyphs 3 and 4: preview, edit and apply rounded corners.
# Author: Reset Type Studio
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
from __future__ import division, print_function, unicode_literals

import math
import traceback

import AppKit
import objc
from AppKit import (
	NSAffineTransform,
	NSBeep,
	NSBezierPath,
	NSButton,
	NSColor,
	NSEvent,
	NSFont,
	NSFontAttributeName,
	NSForegroundColorAttributeName,
	NSGraphicsContext,
	NSLayoutConstraint,
	NSMenuItem,
	NSTextField,
	NSView,
)
from Foundation import (
	NSMakePoint,
	NSMakeRect,
	NSNotificationCenter,
	NSNull,
	NSRunLoop,
	NSRunLoopCommonModes,
	NSString,
	NSTimer,
)
from GlyphsApp import (
	CURVE,
	DRAWFOREGROUND,
	LINE,
	OFFCURVE,
	PATH_MENU,
	GSNode,
	Glyphs,
)

try:
	from GlyphsApp.plugins import GeneralPlugin, PalettePlugin
except Exception:
	from GlyphsApp.plugins import GeneralPlugin
	PalettePlugin = None

try:
	from GlyphsApp import GSCallbackHandler
except Exception:
	GSCallbackHandler = None

try:
	from GlyphsApp import GSContextMenuCallbackName
except Exception:
	GSContextMenuCallbackName = None

try:
	from GlyphsApp import SMOOTH
except Exception:
	SMOOTH = "smooth"

try:
	from Quartz import CGEventSourceKeyState, kCGEventSourceStateCombinedSessionState
except Exception:
	CGEventSourceKeyState = None
	kCGEventSourceStateCombinedSessionState = None

import smartcorners_geometry as geo


PLUGIN_VERSION = "1.14"
DEBUG = False

# Each smart corner lives on its own node, so it follows the node when the outline is edited.
NODE_DATA_KEY = "com.example.smartCorners.corner"
# Versions up to 1.05 kept a list of {pathIndex, nodeIndex, ...} on the layer; it is moved to the nodes on sight.
LEGACY_LAYER_KEY = "com.example.smartCorners.corners"
# Which handle formula a stored tension is meant for. Corners saved by 1.12 or earlier have no "formula"
# entry: their tension is converted, on sight, to the one that draws the same curve (see upgradeTension).
FORMULA = 2

# Launch argument for checking the plug-in where there is no scripting bridge (see smartcorners_selftest.py).
SELFTEST_KEY = "com.resettype.SmartCorners.selftest"

DEFAULT_RADIUS = 35.0
DEFAULT_TENSION = 1.2
SELECT_TOOL = "SelectTool"

# Sizes on screen, in pixels (divided by the zoom before use).
DOT_PX = 11.0
DOT_HIT_PX = 10.0
DOT_MIN_OFFSET_PX = 16.0  # keeps the dot clear of its node when the radius is small
NODE_HIT_PX = 6.0
OUTLINE_HIT_PX = 4.0
LABEL_GAP_PX = 6.0  # from the dot to the first label, and between the two labels
LABEL_FONT_PX = 8.0
LABEL_PAD_PX = 4.0
RUBBER_BAND_PX = 4.0
WEDGE_PUSH_PX = 2.0  # how far the preview's corner patch reaches past the old corner, to hide its soft edge
TENSION_DRAG_PX = 80.0
# Zoomed out below this size (the "pt" of Glyphs' zoom field) the dots, guides and numbers are bigger than the
# corners they belong to: only the blue arc is drawn, and no click is taken.
MIN_HANDLES_PT = 200.0

# The palette, in points. Its controls start where the text of its title starts in the sidebar.
PALETTE_SIDE = 8.0  # right margin, and the left one when the title cannot be found
PALETTE_TOP = 2.0
PALETTE_BOTTOM = 8.0
PALETTE_GAP = 6.0  # between rows
PALETTE_BUTTON_HEIGHT = 20.0
PALETTE_FIELD_HEIGHT = 19.0
PALETTE_FIELD_WIDTH = 44.0
PALETTE_FIELD_NARROW = 36.0  # with less room than this per field, Radius and Tension go on a row each
PALETTE_STACK_GAP = 4.0
PALETTE_MAIN_WIDTH = 104.0  # the Smart Corner button
PALETTE_ACTION_WIDTH = 70.0  # Apply and Remove
PALETTE_COMPACT = PALETTE_TOP + PALETTE_BUTTON_HEIGHT + PALETTE_BOTTOM  # height with the Smart Corner button alone
PALETTES = []  # one per font window

# Steps of the arrow keys: on the canvas and inside the palette's fields.
RADIUS_STEP = 1.0
RADIUS_BIG_STEP = 10.0
TENSION_STEP = 0.05
TENSION_BIG_STEP = 0.5

RETURN_KEYS = (36, 76)
DELETE_KEYS = (51, 117)
ESCAPE_KEY = 53
SPACE_KEY = 49
A_KEY = 0
ARROW_UP = 126
ARROW_DOWN = 125
ARROW_LEFT = 123
ARROW_RIGHT = 124
ARROW_KEYS = (ARROW_UP, ARROW_DOWN, ARROW_LEFT, ARROW_RIGHT)

KEY_DOWN_MASK = getattr(AppKit, "NSEventMaskKeyDown", getattr(AppKit, "NSKeyDownMask", 1 << 10))
KEY_DOWN = getattr(AppKit, "NSEventTypeKeyDown", getattr(AppKit, "NSKeyDown", 10))
MOUSE_MASK = (
	getattr(AppKit, "NSEventMaskLeftMouseDown", getattr(AppKit, "NSLeftMouseDownMask", 1 << 1))
	| getattr(AppKit, "NSEventMaskLeftMouseDragged", getattr(AppKit, "NSLeftMouseDraggedMask", 1 << 6))
	| getattr(AppKit, "NSEventMaskLeftMouseUp", getattr(AppKit, "NSLeftMouseUpMask", 1 << 2))
)
LEFT_MOUSE_DOWN = getattr(AppKit, "NSEventTypeLeftMouseDown", getattr(AppKit, "NSLeftMouseDown", 1))
LEFT_MOUSE_DRAGGED = getattr(AppKit, "NSEventTypeLeftMouseDragged", getattr(AppKit, "NSLeftMouseDragged", 6))
LEFT_MOUSE_UP = getattr(AppKit, "NSEventTypeLeftMouseUp", getattr(AppKit, "NSLeftMouseUp", 2))
SHIFT_MASK = getattr(AppKit, "NSEventModifierFlagShift", getattr(AppKit, "NSShiftKeyMask", 1 << 17))
CONTROL_MASK = getattr(AppKit, "NSEventModifierFlagControl", getattr(AppKit, "NSControlKeyMask", 1 << 18))
OPTION_MASK = getattr(AppKit, "NSEventModifierFlagOption", getattr(AppKit, "NSAlternateKeyMask", 1 << 19))
CMD_MASK = getattr(AppKit, "NSEventModifierFlagCommand", getattr(AppKit, "NSCommandKeyMask", 1 << 20))

NSNULL = NSNull.null()


def log(message):
	if DEBUG:
		print("RST Smart Corners: %s" % message)


def drawForegroundCallback(layer, info):
	"""Glyphs calls this for the active layer (also while Space shows the black preview)."""
	plugin = SmartCornersPlugin.sharedInstance
	if plugin is not None:
		plugin.drawForeground(layer, info)


def point(node):
	return (float(node.x), float(node.y))


def sameObject(first, second):
	if first is None or second is None:
		return False
	return objc.pyobjc_id(first) == objc.pyobjc_id(second)


class SmartCornersPlugin(GeneralPlugin):
	"""Stores, previews, edits and applies smart corners."""

	sharedInstance = None

	@objc.python_method
	def settings(self):
		self.name = "RST Smart Corners"
		self.keyMonitor = None
		self.mouseMonitor = None
		self.contextMenuInstalled = False
		self.pendingContextCorner = None
		self.selectionLayer = None  # identity of the layer the blue-dot selection belongs to
		self.selectedKeys = set()  # identities of the selected corner nodes
		self.drag = None
		self.rubberBand = None
		self.inlineField = None
		self.inlineEdit = None
		self.pendingSelectAll = None
		self.selectionLayerRef = None  # the layer and nodes of the selection are kept alive,
		self.heldNodes = []  # so their identities cannot pass on to other objects
		self.pendingFieldMove = False
		self.pendingPaletteRefresh = False
		SmartCornersPlugin.sharedInstance = self

	@objc.python_method
	def start(self):
		self.addMenuItems()
		self.installEventMonitors()
		Glyphs.addCallback(drawForegroundCallback, DRAWFOREGROUND)
		self.installContextMenuCallback()
		# Selecting nodes, changing layer or glyph and undoing all end in this notification: the palette follows them.
		NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(self, "interfaceChanged:", "GSUpdateInterface", None)
		try:
			if Glyphs.defaults[SELFTEST_KEY]:
				NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(2.0, self, "selfTestTimer:", None, True)
		except Exception:
			print(traceback.format_exc())

	def selfTestTimer_(self, timer):
		"""Runs smartcorners_selftest once a font is open (only with the launch argument).

		First tick with a font: build the test glyph and open its tab. Next tick, once
		the window is laid out: run the checks and write the report."""
		if Glyphs.font is None:
			return
		try:
			import smartcorners_selftest
			if not getattr(self, "selfTestPrepared", False):
				self.selfTestPrepared = True
				smartcorners_selftest.prepare()
				return
			timer.invalidate()
			smartcorners_selftest.run(self, str(Glyphs.defaults[SELFTEST_KEY]))
		except Exception:
			timer.invalidate()
			print(traceback.format_exc())

	# ------------------------------------------------------------------ menus

	@objc.python_method
	def addMenuItems(self):
		item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("RST Smart Corner", self.addSmartCorner_, "")
		item.setTarget_(self)
		Glyphs.menu[PATH_MENU].append(item)

	@objc.python_method
	def installContextMenuCallback(self):
		if GSCallbackHandler is None or GSContextMenuCallbackName is None or self.contextMenuInstalled:
			return
		try:
			GSCallbackHandler.addCallback_forOperation_(self, GSContextMenuCallbackName)
			self.contextMenuInstalled = True
		except Exception:
			print(traceback.format_exc())

	def addMenuItemsForEvent_controller_toMenu_(self, event, controller, menu):
		"""Offer RST Smart Corner at the top of the right-click menu over a sharp corner node."""
		try:
			self.pendingContextCorner = None
			layer = self.activeLayer()
			if layer is None or event is None or not self.selectToolIsActive():
				return
			location = self.layerPointForEvent(event)
			if location is None:
				return
			info = self.cornerNodeNear(layer, location, 12.0 / self.currentScale())
			if info is None:
				return
			self.pendingContextCorner = info
			item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
				"RST Smart Corner", self.addSmartCornerFromContextMenu_, ""
			)
			item.setTarget_(self)
			menu.insertItem_atIndex_(item, 0)
			menu.insertItem_atIndex_(NSMenuItem.separatorItem(), 1)
		except Exception:
			print(traceback.format_exc())

	def addSmartCorner_(self, sender):
		"""Path > RST Smart Corner: add smart corners to the selected sharp corner nodes."""
		try:
			layer = self.activeLayer()
			if layer is None:
				return
			infos = self.selectedCornerInfos(layer)
			if not infos:
				self.notify("Select one or more sharp corner nodes.")
				return
			self.createCorners(layer, infos)
		except Exception:
			print(traceback.format_exc())

	def addSmartCornerFromContextMenu_(self, sender):
		try:
			layer = self.activeLayer()
			info = self.pendingContextCorner
			self.pendingContextCorner = None
			if layer is None or info is None:
				return
			self.createCorners(layer, [info])
		except Exception:
			print(traceback.format_exc())

	# ------------------------------------------------------------------ palette

	@objc.python_method
	def paletteTargets(self, geometry=False):
		"""(layer, corners) the palette shows and changes: the blue-dot selection, or else the smart corners of the selected nodes."""
		layer = self.activeLayer()
		if layer is None or self.editView() is None:
			return None, []
		items = self.cornerItems(layer, geometry=False)
		if not items:
			return layer, []
		keys = self.selectedKeys if self.layerIdentity(layer) == self.selectionLayer else set()
		chosen = [item for item in items if item["key"] in keys]
		if not chosen:
			chosen = [item for item in items if self.isNodeSelected(item["node"])]
		if geometry:
			for item in chosen:
				item["geometry"] = self.geometryForNode(item["path"], item["node"], item["radius"], item["tension"])
		return layer, chosen

	@objc.python_method
	def changePaletteTargets(self, kind, value=None, delta=0.0):
		"""Set (value) or nudge (delta) the radius or the tension of the palette's corners."""
		layer, chosen = self.paletteTargets()
		if not chosen:
			return
		if kind == "tension":
			self.changeValues(layer, chosen, tension=value, tensionDelta=delta)
		else:
			self.changeValues(layer, chosen, radius=None if value is None else max(value, 0.0), radiusDelta=delta)

	@objc.python_method
	def applyPaletteTargets(self):
		layer, chosen = self.paletteTargets()
		if chosen:
			self.syncSelection(layer)
			self.applyCorners(layer, chosen)

	@objc.python_method
	def removePaletteTargets(self):
		layer, chosen = self.paletteTargets()
		if chosen:
			self.syncSelection(layer)
			self.removeCorners(layer, chosen)

	@objc.python_method
	def refreshPalettes(self):
		for palette in list(PALETTES):
			try:
				palette.refresh()
			except Exception:
				print(traceback.format_exc())

	@objc.python_method
	def palettesNeedRefresh(self):
		"""Refresh the palettes right after what is going on now (drawing, a notification); several calls make one refresh."""
		if not PALETTES or self.pendingPaletteRefresh:
			return
		self.pendingPaletteRefresh = True
		timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(0.0, self, "refreshPalettesTimer:", None, False)
		NSRunLoop.currentRunLoop().addTimer_forMode_(timer, NSRunLoopCommonModes)

	def refreshPalettesTimer_(self, timer):
		self.pendingPaletteRefresh = False
		self.refreshPalettes()

	def interfaceChanged_(self, notification):
		self.palettesNeedRefresh()

	@objc.python_method
	def commitPaletteFields(self):
		"""A value being typed in the palette is taken before a click on the canvas changes what is selected."""
		for palette in list(PALETTES):
			try:
				palette.commitEditing()
			except Exception:
				print(traceback.format_exc())

	# ------------------------------------------------------------------ stored data

	@objc.python_method
	def cornerValue(self, node):
		"""The dictionary stored on a node, or None."""
		if node is None:
			return None
		try:
			return node.userDataForKey_(NODE_DATA_KEY)
		except Exception:
			try:
				return node.userData[NODE_DATA_KEY]
			except Exception:
				return None

	@objc.python_method
	def readCornerData(self, node):
		"""(radius, tension) stored on a node, or None."""
		value = self.cornerValue(node)
		if value is None:
			return None
		try:
			return float(value["radius"]), float(value["tension"])
		except Exception:
			return None

	@objc.python_method
	def usesCurrentFormula(self, node):
		"""False for a tension saved by version 1.12 or earlier (it meant something else away from 90 degrees)."""
		value = self.cornerValue(node)
		try:
			return value is not None and int(value["formula"]) >= FORMULA
		except Exception:
			return False

	@objc.python_method
	def writeCornerData(self, node, radius, tension, formula=FORMULA):
		"""Store radius and tension on a node. Returns False when nothing changed.

		``formula=None`` leaves the formula mark out: for values that come from
		version 1.12 or earlier and still have to be converted."""
		radius = float(radius)
		tension = float(tension)
		current = self.readCornerData(node)
		if (
			current is not None and abs(current[0] - radius) < 1e-4 and abs(current[1] - tension) < 1e-4
			and self.usesCurrentFormula(node) == (formula is not None)
		):
			return False
		value = {"radius": radius, "tension": tension}
		if formula is not None:
			value["formula"] = formula
		try:
			node.setUserData_forKey_(value, NODE_DATA_KEY)
		except Exception:
			node.userData[NODE_DATA_KEY] = value
		return True

	@objc.python_method
	def clearCornerData(self, node):
		if node is None:
			return False
		try:
			if node.userDataForKey_(NODE_DATA_KEY) is None:
				return False
			node.removeUserDataForKey_(NODE_DATA_KEY)
			return True
		except Exception:
			try:
				if NODE_DATA_KEY in node.userData:
					del node.userData[NODE_DATA_KEY]
					return True
			except Exception:
				print(traceback.format_exc())
		return False

	@objc.python_method
	def nodesWithData(self, path):
		"""[(nodeIndex, node, (radius, tension))] for the nodes of a path that carry a smart corner."""
		found = []
		try:
			nodes = path.pyobjc_instanceMethods.nodes()
			userDatas = nodes.valueForKey_("userData")
			for index in range(len(userDatas)):
				userData = userDatas[index]
				if userData is None or userData is NSNULL:
					continue
				try:
					if userData.objectForKey_(NODE_DATA_KEY) is None:
						continue
				except Exception:
					continue
				node = nodes[index]
				data = self.readCornerData(node)
				if data is not None:
					found.append((index, node, data))
			return found
		except Exception:
			found = []
		for index, node in enumerate(path.nodes):
			data = self.readCornerData(node)
			if data is not None:
				found.append((index, node, data))
		return found

	@objc.python_method
	def cornerItems(self, layer, geometry=True):
		"""Every smart corner on a layer, in path order.

		Each item: path, node, pathIndex, nodeIndex, key (node identity), radius,
		tension and geometry (None when the node cannot be rounded right now).
		Data from older versions is brought up to date on the way."""
		if layer is None:
			return []
		self.migrateLegacyRecords(layer)
		items = []
		try:
			paths = list(layer.paths)
		except Exception:
			return items
		for pathIndex, path in enumerate(paths):
			for nodeIndex, node, data in self.nodesWithData(path):
				if not self.usesCurrentFormula(node):
					data = self.upgradeTension(layer, path, node, data)
				item = {
					"path": path,
					"node": node,
					"pathIndex": pathIndex,
					"nodeIndex": nodeIndex,
					"key": objc.pyobjc_id(node),
					"radius": data[0],
					"tension": data[1],
					"geometry": None,
				}
				if geometry:
					item["geometry"] = self.geometryForNode(path, node, data[0], data[1])
				items.append(item)
		return items

	@objc.python_method
	def upgradeTension(self, layer, path, node, data):
		"""Give a corner saved by version 1.12 or earlier the tension that draws the same curve with today's formula.

		Written without an undo step, like the 1.05 conversion. A node that is not a
		usable corner right now is left for later: the conversion needs its angle."""
		sides = self.cornerSides(path, node)
		if sides is None:
			return data
		corner, sideIn, sideOut, sharedIn, sharedOut = sides
		tension = geo.convertLegacyTension(corner, sideIn, sideOut, data[0], data[1], sharedIn, sharedOut)
		if tension is None:
			return data
		manager = self.disableUndo(layer)
		try:
			self.writeCornerData(node, data[0], tension)
		except Exception:
			print(traceback.format_exc())
			return data
		finally:
			self.enableUndo(manager)
		return data[0], tension

	@objc.python_method
	def migrateLegacyRecords(self, layer):
		"""Move version 1.05 records (a list on the layer) onto their nodes, without an undo step."""
		try:
			legacy = layer.userDataForKey_(LEGACY_LAYER_KEY)
		except Exception:
			try:
				legacy = layer.userData.get(LEGACY_LAYER_KEY)
			except Exception:
				return
		if legacy is None:
			return
		manager = self.disableUndo(layer)
		try:
			for record in list(legacy):
				try:
					record = dict(record)
					pathIndex = int(record["pathIndex"])
					nodeIndex = int(record["nodeIndex"])
					radius = float(record.get("radius", DEFAULT_RADIUS))
					tension = float(record.get("tension", DEFAULT_TENSION))
					position = record.get("originalNodePosition")
					position = (float(position[0]), float(position[1])) if position is not None else None
				except Exception:
					continue
				node = self.legacyNode(layer, pathIndex, nodeIndex, position)
				if node is not None and self.readCornerData(node) is None:
					self.writeCornerData(node, radius, tension, formula=None)  # converted by upgradeTension
			try:
				layer.removeUserDataForKey_(LEGACY_LAYER_KEY)
			except Exception:
				del layer.userData[LEGACY_LAYER_KEY]
			log("Moved old smart corner records to nodes on %s." % layer.name)
		except Exception:
			print(traceback.format_exc())
		finally:
			self.enableUndo(manager)

	@objc.python_method
	def legacyNode(self, layer, pathIndex, nodeIndex, position):
		"""The node an old record meant: its index if it is still there, else the on-curve node at its old position."""
		paths = layer.paths
		if pathIndex < 0 or pathIndex >= len(paths):
			return None
		nodes = paths[pathIndex].nodes
		if 0 <= nodeIndex < len(nodes):
			node = nodes[nodeIndex]
			if node.type != OFFCURVE and (position is None or geo.distance(point(node), position) < 2.0):
				return node
		if position is None:
			return None
		best = None
		bestDistance = 2.0
		for node in nodes:
			if node.type == OFFCURVE:
				continue
			distance = geo.distance(point(node), position)
			if distance < bestDistance:
				best = node
				bestDistance = distance
		return best

	# ------------------------------------------------------------------ outline geometry

	@objc.python_method
	def isSharp(self, node):
		try:
			if bool(node.smooth):
				return False
		except Exception:
			pass
		try:
			if getattr(node, "connection", None) == SMOOTH:
				return False
		except Exception:
			pass
		return True

	@objc.python_method
	def sideFromNode(self, node, incoming):
		"""(side, otherEnd) for one side of a corner node, or None if the side is not a line or a cubic.

		``side`` is the geometry tuple; ``otherEnd`` is the on-curve node at the far end of the side."""
		step = (lambda thisNode: thisNode.prevNode) if incoming else (lambda thisNode: thisNode.nextNode)
		neighbor = step(node)
		if neighbor is None or sameObject(neighbor, node):
			return None
		if neighbor.type != OFFCURVE:
			segmentType = node.type if incoming else neighbor.type
			if segmentType != LINE:
				return None
			return ("line", point(neighbor)), neighbor
		far = step(neighbor)
		if far is None or far.type != OFFCURVE:
			return None
		outer = step(far)
		if outer is None or outer.type == OFFCURVE or sameObject(outer, node):
			return None
		segmentType = node.type if incoming else outer.type
		if segmentType != CURVE:  # quadratic (TrueType) segments are not supported
			return None
		return ("curve", point(neighbor), point(far), point(outer)), outer

	@objc.python_method
	def plainSides(self, path, node):
		"""(corner, sideIn, sideOut, nodeIn, nodeOut) for a sharp on-curve node of a closed path, or None.

		``nodeIn`` / ``nodeOut`` are the on-curve nodes at the other end of each side."""
		if path is None or node is None or not getattr(path, "closed", False):
			return None
		if node.type == OFFCURVE or not self.isSharp(node):
			return None
		incoming = self.sideFromNode(node, True)
		outgoing = self.sideFromNode(node, False)
		if incoming is None or outgoing is None:
			return None
		corner = point(node)
		if not geo.isSupported(corner, incoming[0], outgoing[0]):
			return None
		return corner, incoming[0], outgoing[0], incoming[1], outgoing[1]

	@objc.python_method
	def cornerSides(self, path, node):
		"""(corner, sideIn, sideOut, sharedIn, sharedOut) for a sharp on-curve node of a closed path, or None.

		``shared``: the node at the other end of that side has a smart corner that can be
		rounded too, so the two corners split that side between them."""
		plain = self.plainSides(path, node)
		if plain is None:
			return None
		corner, sideIn, sideOut, nodeIn, nodeOut = plain
		return corner, sideIn, sideOut, self.sharesSide(path, nodeIn), self.sharesSide(path, nodeOut)

	@objc.python_method
	def sharesSide(self, path, node):
		return self.readCornerData(node) is not None and self.plainSides(path, node) is not None

	@objc.python_method
	def geometryForNode(self, path, node, radius, tension):
		sides = self.cornerSides(path, node)
		if sides is None:
			return None
		corner, sideIn, sideOut, sharedIn, sharedOut = sides
		return geo.cornerGeometry(corner, sideIn, sideOut, radius, tension, sharedIn, sharedOut)

	@objc.python_method
	def maxRadiusForNode(self, path, node):
		sides = self.cornerSides(path, node)
		if sides is None:
			return None
		corner, sideIn, sideOut, sharedIn, sharedOut = sides
		return geo.maxRadius(corner, sideIn, sideOut, sharedIn, sharedOut)

	@objc.python_method
	def pathAndNode(self, layer, key):
		pathIndex, nodeIndex = key
		paths = layer.paths
		if pathIndex < 0 or pathIndex >= len(paths):
			return None, None
		path = paths[pathIndex]
		nodes = path.nodes
		if nodeIndex < 0 or nodeIndex >= len(nodes):
			return path, None
		return path, nodes[nodeIndex]

	@objc.python_method
	def nextOnCurveIndex(self, path, nodeIndex):
		nodes = path.nodes
		count = len(nodes)
		for step in range(1, count):
			index = (nodeIndex + step) % count
			if nodes[index].type != OFFCURVE:
				return index
		return None

	@objc.python_method
	def selectedCornerInfos(self, layer):
		"""Selected sharp corner nodes of the layer, as dicts with path, node, pathIndex, nodeIndex."""
		infos = []
		for pathIndex, path in enumerate(layer.paths):
			if not getattr(path, "closed", False):
				continue
			for nodeIndex, node in enumerate(path.nodes):
				if node.type == OFFCURVE or not self.isNodeSelected(node):
					continue
				if self.cornerSides(path, node) is None:
					continue
				infos.append({"path": path, "node": node, "pathIndex": pathIndex, "nodeIndex": nodeIndex})
		return infos

	@objc.python_method
	def isNodeSelected(self, node):
		try:
			return bool(node.selected)
		except Exception:
			return False

	@objc.python_method
	def cornerNodeNear(self, layer, location, tolerance):
		"""The nearest sharp corner node without a smart corner, within tolerance."""
		best = None
		bestDistance = tolerance
		for pathIndex, path in enumerate(layer.paths):
			if not getattr(path, "closed", False):
				continue
			for nodeIndex, node in enumerate(path.nodes):
				if node.type == OFFCURVE:
					continue
				distance = geo.distance(point(node), location)
				if distance > bestDistance:
					continue
				if self.readCornerData(node) is not None or self.cornerSides(path, node) is None:
					continue
				best = {"path": path, "node": node, "pathIndex": pathIndex, "nodeIndex": nodeIndex}
				bestDistance = distance
		return best

	# ------------------------------------------------------------------ masters

	@objc.python_method
	def compatibilitySignature(self, layer):
		try:
			signature = layer.compareString()
			if signature is not None:
				return str(signature)
		except Exception:
			pass
		return tuple(tuple(node.type for node in path.nodes) for path in layer.paths)

	@objc.python_method
	def isMasterOrSpecialLayer(self, layer):
		for attribute in ("isMasterLayer", "isSpecialLayer"):
			try:
				if bool(getattr(layer, attribute, False)):
					return True
			except Exception:
				pass
		try:
			return getattr(layer, "associatedMasterId", None) == getattr(layer, "layerId", None)
		except Exception:
			return False

	@objc.python_method
	def layersForChange(self, layer):
		"""(targets, skipped) for a change made on ``layer``.

		On a master, brace or bracket layer: that layer plus every other one of those
		with the same outline structure; the ones that do not match (and are not
		empty) are ``skipped``. On any other layer (a backup): only that layer, so
		working on a draft never changes the masters."""
		glyph = getattr(layer, "parent", None)
		if glyph is None or not self.isMasterOrSpecialLayer(layer):
			return [layer], []
		targets = [layer]
		skipped = []
		signature = self.compatibilitySignature(layer)
		for other in glyph.layers:
			if sameObject(other, layer) or not self.isMasterOrSpecialLayer(other):
				continue
			if self.compatibilitySignature(other) != signature:
				if self.hasShapes(other):
					skipped.append(other)
				continue
			targets.append(other)
		return targets, skipped

	@objc.python_method
	def targetLayers(self, layer):
		return self.layersForChange(layer)[0]

	@objc.python_method
	def hasShapes(self, layer):
		try:
			return len(layer.shapes) > 0
		except Exception:
			try:
				return len(layer.paths) > 0 or len(layer.components) > 0
			except Exception:
				return True

	@objc.python_method
	def skippedNote(self, skipped):
		return "%s not changed: outline does not match" % ", ".join(self.layerLabel(layer) for layer in skipped)

	@objc.python_method
	def notifyNotes(self, notes):
		notes = [note for note in notes if note]
		if notes:
			self.notify(". ".join(notes) + ".")

	@objc.python_method
	def layerLabel(self, layer):
		return "“%s”" % (getattr(layer, "name", None) or "?")

	# ------------------------------------------------------------------ commands

	@objc.python_method
	def createCorners(self, layer, infos):
		"""Add smart corners to the given nodes of the active layer and to the same node on every compatible master.

		A corner is only added when it can be rounded on all of them, so applying it later keeps the masters compatible.
		The new corners become the blue-dot selection, in place of the node selection."""
		targets, skipped = self.layersForChange(layer)
		for target in targets:
			self.cornerItems(target, geometry=False)  # brings data from older versions up to date
		writes = []
		createdKeys = set()
		problems = []
		for info in infos:
			if self.readCornerData(info["node"]) is not None:
				continue
			key = (info["pathIndex"], info["nodeIndex"])
			plan = []
			for target in targets:
				path, node = self.pathAndNode(target, key)
				geometry = self.geometryForNode(path, node, DEFAULT_RADIUS, DEFAULT_TENSION)
				if geometry is None:
					problems.append("not a sharp corner in %s" % self.layerLabel(target))
					plan = None
					break
				if self.readCornerData(node) is None:
					plan.append((node, geometry["radius"]))
			if plan is None:
				continue
			writes.extend(plan)
			createdKeys.add(objc.pyobjc_id(info["node"]))
		for node, radius in writes:
			self.writeCornerData(node, radius, DEFAULT_TENSION)
		if writes:
			self.nameUndo(layer, "Add Smart Corner")
		if createdKeys:
			self.syncSelection(layer)
			self.selectedKeys = createdKeys
			self.clearGlyphsSelection(layer)
		notes = []
		if problems:
			notes.append("%d corner(s) not added: %s" % (len(problems), "; ".join(sorted(set(problems)))))
		if writes and skipped:
			notes.append(self.skippedNote(skipped))
		self.notifyNotes(notes)
		self.redraw()

	@objc.python_method
	def removeCorners(self, layer, items):
		"""Forget smart corners on the active layer and on the same nodes of every compatible master."""
		keys = [(item["pathIndex"], item["nodeIndex"]) for item in items]
		changed = False
		for item in items:
			changed = self.clearCornerData(item["node"]) or changed
		targets, skipped = self.layersForChange(layer)
		for target in targets[1:]:
			self.migrateLegacyRecords(target)
			for key in keys:
				_path, node = self.pathAndNode(target, key)
				changed = self.clearCornerData(node) or changed
		if changed:
			self.nameUndo(layer, "Remove Smart Corner")
			if skipped:
				self.notifyNotes([self.skippedNote(skipped)])
		self.selectedKeys = set()
		self.redraw()

	@objc.python_method
	def applyCorners(self, layer, items):
		"""Turn smart corners into real nodes on the active layer and every compatible master.

		All geometry is worked out first; a corner is built only if it can be built on
		every one of those layers, so their outlines stay compatible."""
		keys = sorted(set((item["pathIndex"], item["nodeIndex"]) for item in items))
		if not keys:
			return 0
		fallback = dict(((item["pathIndex"], item["nodeIndex"]), (item["radius"], item["tension"])) for item in items)
		targets, skipped = self.layersForChange(layer)
		for target in targets:
			self.cornerItems(target, geometry=False)  # brings data from older versions up to date

		# 1. geometry for every corner on every layer, before anything changes
		plans = []
		borrowed = {}  # corner -> layers that had no smart corner there and get the active layer's values
		for target in targets:
			geometries = {}
			for key in keys:
				path, node = self.pathAndNode(target, key)
				data = self.readCornerData(node)
				if data is None:
					data = fallback[key]
					if node is not None:
						borrowed.setdefault(key, []).append(target)
				geometries[key] = self.geometryForNode(path, node, data[0], data[1]) if node is not None else None
			plans.append((target, geometries))

		decisions = {}
		problems = []
		for key in keys:
			bad = [target for target, geometries in plans if geometries[key] is None]
			if bad:
				decisions[key] = "skip"
				problems.append("not a sharp corner in %s" % self.layerLabel(bad[0]))
				continue
			flat = [target for target, geometries in plans if geometries[key]["radius"] <= 0]
			if len(flat) == len(plans):
				decisions[key] = "clear"
			elif flat:
				decisions[key] = "skip"
				problems.append("radius 0 in %s" % self.layerLabel(flat[0]))
			else:
				decisions[key] = "build"

		# 2. two corners on the same curved segment must agree on what is left of it
		for target, geometries in plans:
			for key in keys:
				if decisions[key] != "build":
					continue
				path, _node = self.pathAndNode(target, key)
				nextIndex = self.nextOnCurveIndex(path, key[1])
				nextKey = (key[0], nextIndex)
				if nextIndex is None or nextKey == key or decisions.get(nextKey) != "build":
					continue
				if not geo.fixSharedSegment(geometries[key], geometries[nextKey]):
					decisions[key] = decisions[nextKey] = "skip"
					problems.append("two corners overlap on one curve in %s" % self.layerLabel(target))

		# Tension 0 on every layer: a straight cut with no handles. If only some layers
		# have it, those get zero-length handles so the masters stay compatible.
		for key in keys:
			if decisions[key] == "build":
				straight = all(geometries[key]["handle"] < 1e-6 for _target, geometries in plans)
				for _target, geometries in plans:
					geometries[key]["straight"] = straight

		# 3. build, highest node index first so lower indexes stay valid
		built = 0
		changed = False
		glyph = getattr(layer, "parent", None)
		self.beginUndo(glyph)
		try:
			for target, geometries in plans:
				for key in sorted(keys, reverse=True):
					path, node = self.pathAndNode(target, key)
					if decisions[key] == "build":
						self.buildCorner(path, node, key[1], geometries[key])
						changed = True
						if sameObject(target, layer):
							built += 1
					elif decisions[key] == "clear":
						changed = self.clearCornerData(node) or changed
		finally:
			self.endUndo(glyph)
		self.nameUndo(layer, "Apply Smart Corner")
		self.selectedKeys = set()
		notes = []
		if problems:
			notes.append("%d corner(s) not applied: %s" % (len(problems), "; ".join(sorted(set(problems)))))
		lent = []
		for key in keys:
			if decisions[key] == "build":
				lent.extend(target for target in borrowed.get(key, []) if not any(sameObject(target, other) for other in lent))
		if lent:
			notes.append("%s had no smart corner there: built with the values of %s" % (
				", ".join(self.layerLabel(target) for target in lent), self.layerLabel(layer)))
		if changed and skipped:
			notes.append(self.skippedNote(skipped))
		self.notifyNotes(notes)
		self.redraw()
		return built

	@objc.python_method
	def buildCorner(self, path, node, nodeIndex, geometry):
		"""Replace one corner node with the rounded curve (the stored data goes away with the node)."""
		incoming = geometry["incoming"]
		outgoing = geometry["outgoing"]
		if incoming["curve"]:
			near = node.prevNode
			self.moveNode(near, incoming["kept"][1])
			self.moveNode(near.prevNode, incoming["kept"][2])
		if outgoing["curve"]:
			near = node.nextNode
			self.moveNode(near, outgoing["kept"][1])
			self.moveNode(near.nextNode, outgoing["kept"][2])
		startNode = GSNode(NSMakePoint(*geometry["start"]), CURVE if incoming["curve"] else LINE)
		del path.nodes[nodeIndex]
		path.nodes.insert(nodeIndex, startNode)
		if geometry.get("straight"):
			# tension 0 on every master: a straight cut, two corner nodes
			path.nodes.insert(nodeIndex + 1, GSNode(NSMakePoint(*geometry["end"]), LINE))
			return
		path.nodes.insert(nodeIndex + 1, GSNode(NSMakePoint(*geometry["control1"]), OFFCURVE))
		path.nodes.insert(nodeIndex + 2, GSNode(NSMakePoint(*geometry["control2"]), OFFCURVE))
		path.nodes.insert(nodeIndex + 3, GSNode(NSMakePoint(*geometry["end"]), CURVE))
		smooth = geometry["handle"] >= 1e-6
		try:
			path.nodes[nodeIndex].smooth = smooth
			path.nodes[nodeIndex + 3].smooth = smooth
		except Exception:
			pass

	@objc.python_method
	def moveNode(self, node, position):
		if node is None or position is None or node.type != OFFCURVE:
			return
		try:
			node.position = NSMakePoint(position[0], position[1])
		except Exception:
			node.x = position[0]
			node.y = position[1]

	@objc.python_method
	def changeValues(self, layer, items, radiusDelta=0.0, tensionDelta=0.0, radius=None, tension=None):
		"""Set or nudge radius/tension of some corners of the active layer (one undo step)."""
		changed = False
		for item in items:
			maximum = self.maxRadiusForNode(item["path"], item["node"])
			if maximum is None:
				continue
			newRadius = item["radius"] if radius is None else radius
			newTension = item["tension"] if tension is None else tension
			newRadius = geo.clamp(min(newRadius, maximum) + radiusDelta, 0.0, maximum)
			newTension = geo.clamp(newTension + tensionDelta, geo.MIN_TENSION, geo.MAX_TENSION)
			changed = self.writeCornerData(item["node"], newRadius, newTension) or changed
		if changed:
			self.nameUndo(layer, "Change Smart Corner")
		self.redraw()

	# ------------------------------------------------------------------ edit view

	@objc.python_method
	def activeLayer(self):
		font = Glyphs.font
		if font is None:
			return None
		try:
			layers = font.selectedLayers
			if layers:
				return layers[0]
		except Exception:
			pass
		return None

	@objc.python_method
	def editView(self):
		font = Glyphs.font
		tab = getattr(font, "currentTab", None) if font is not None else None
		if tab is None:
			return None
		try:
			return tab.graphicView()
		except Exception:
			return None

	@objc.python_method
	def currentScale(self):
		font = Glyphs.font
		tab = getattr(font, "currentTab", None) if font is not None else None
		if tab is not None:
			try:
				return max(float(tab.scale), 0.001)
			except Exception:
				pass
		return 1.0

	@objc.python_method
	def handlesShow(self, scale):
		"""False when the view is zoomed out too far for dots, guides and numbers (see MIN_HANDLES_PT)."""
		try:
			unitsPerEm = float(Glyphs.font.upm)
		except Exception:
			unitsPerEm = 1000.0
		return scale * unitsPerEm >= MIN_HANDLES_PT - 0.01

	@objc.python_method
	def scaleFromInfo(self, info):
		try:
			value = info["Scale"]
			if value is not None:
				return max(float(value), 0.001)
		except Exception:
			pass
		return self.currentScale()

	@objc.python_method
	def selectToolIsActive(self):
		try:
			tool = Glyphs.font.tool
		except Exception:
			return True
		return tool is None or tool == SELECT_TOOL

	@objc.python_method
	def spaceKeyIsDown(self):
		if CGEventSourceKeyState is None:
			return False
		try:
			return bool(CGEventSourceKeyState(kCGEventSourceStateCombinedSessionState, SPACE_KEY))
		except Exception:
			return False

	@objc.python_method
	def spacePreviewIsShowing(self):
		"""True while Space is held over the edit view, i.e. Glyphs is showing its filled preview.

		Only used for drawing: the key itself always goes to Glyphs."""
		if not self.spaceKeyIsDown():
			return False
		try:
			if not AppKit.NSApplication.sharedApplication().isActive():
				return False
		except Exception:
			pass
		view = self.editView()
		window = view.window() if view is not None else None
		if window is None or not window.isKeyWindow():
			return False
		responder = window.firstResponder()
		if responder is None or responder.isKindOfClass_(AppKit.NSText):
			return False
		try:
			return Glyphs.font.tool != "TextTool"
		except Exception:
			return True

	@objc.python_method
	def eventIsInEditWindow(self, event, view):
		window = view.window()
		eventWindow = event.window()
		return window is not None and eventWindow is not None and window.windowNumber() == eventWindow.windowNumber()

	@objc.python_method
	def isInside(self, view, ancestor):
		target = objc.pyobjc_id(ancestor)
		while view is not None:
			if objc.pyobjc_id(view) == target:
				return True
			view = view.superview()
		return False

	@objc.python_method
	def keyEventIsForEditView(self, event):
		"""True only when the keystroke goes to the edit view itself, not to a text field or another window."""
		view = self.editView()
		if view is None or not self.eventIsInEditWindow(event, view):
			return False
		responder = view.window().firstResponder()
		if responder is None or responder.isKindOfClass_(AppKit.NSText):
			return False
		return responder.isKindOfClass_(NSView) and self.isInside(responder, view)

	@objc.python_method
	def canvasScrollViews(self, view):
		"""[(parent, documentView)] for the transparent scroll views that receive clicks on the canvas.

		Glyphs lays a scroll view (GSNotifyingScrollView with a GSFrameView) over the
		edit view: next to it in Glyphs 3, two levels up in Glyphs 4."""
		found = []
		ancestor = view.superview()
		for _level in range(3):
			if ancestor is None:
				break
			for sibling in ancestor.subviews():
				if sibling.isKindOfClass_(AppKit.NSScrollView):
					document = sibling.documentView()
					if document is not None and not self.isInside(view, document):
						found.append((ancestor, document))
			ancestor = ancestor.superview()
		return found

	@objc.python_method
	def mouseEventIsInEditView(self, event):
		"""True for clicks on the canvas, not on the info box, scrollers, sidebar or another window."""
		view = self.editView()
		if view is None or not self.eventIsInEditWindow(event, view):
			return False
		contentView = view.window().contentView()
		if contentView is None:
			return False
		hit = contentView.hitTest_(event.locationInWindow())
		if hit is None:
			return False
		if self.isInside(hit, view):
			return True
		return any(self.isInside(hit, document) for _parent, document in self.canvasScrollViews(view))

	@objc.python_method
	def layerPointForEvent(self, event):
		"""The event location in the active layer's units, as a tuple."""
		font = Glyphs.font
		tab = getattr(font, "currentTab", None) if font is not None else None
		if tab is None:
			return None
		try:
			viewPoint = tab.graphicView().convertPoint_fromView_(event.locationInWindow(), None)
			origin = tab.selectedLayerOrigin
		except Exception:
			return None
		if origin is None:
			return None
		scale = self.currentScale()
		return ((viewPoint.x - origin.x) / scale, (viewPoint.y - origin.y) / scale)

	@objc.python_method
	def layerIdentity(self, layer):
		return objc.pyobjc_id(layer) if layer is not None else None

	@objc.python_method
	def syncSelection(self, layer):
		"""Forget the blue-dot selection when the user is now on another layer, glyph or font."""
		identity = self.layerIdentity(layer)
		if identity == self.selectionLayer:
			return
		if self.inlineField is not None:
			self.closeInlineEditor(False)
		self.selectionLayer = identity
		self.selectionLayerRef = layer
		self.selectedKeys = set()
		self.heldNodes = []
		self.drag = None
		self.rubberBand = None

	@objc.python_method
	def clearGlyphsSelection(self, layer):
		"""Blue dots and Glyphs' own selection do not mix: choosing dots lets go of the nodes."""
		try:
			if layer.selection:
				layer.clearSelection()
		except Exception:
			pass

	@objc.python_method
	def glyphsSelectionHasOthers(self, layer):
		"""True when Glyphs' own selection holds anything that is not a node with a smart corner."""
		try:
			selection = list(layer.selection or [])
		except Exception:
			return False
		nodeClass = objc.lookUpClass("GSNode")
		for selected in selection:
			try:
				if not selected.isKindOfClass_(nodeClass) or self.readCornerData(selected) is None:
					return True
			except Exception:
				return True
		return False

	@objc.python_method
	def targetItems(self, items):
		"""Corners chosen by blue dots, or else the smart corners whose own nodes are selected."""
		if self.selectedKeys:
			chosen = [item for item in items if item["key"] in self.selectedKeys]
			if chosen:
				return chosen
		return [item for item in items if self.isNodeSelected(item["node"])]

	# ------------------------------------------------------------------ keyboard

	@objc.python_method
	def installEventMonitors(self):
		try:
			if self.keyMonitor is None:
				self.keyMonitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(KEY_DOWN_MASK, self.handleKeyEvent)
			if self.mouseMonitor is None:
				self.mouseMonitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(MOUSE_MASK, self.handleMouseEvent)
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def handleKeyEvent(self, event):
		try:
			return self.handleKey(event)
		except Exception:
			print(traceback.format_exc())
			return event

	@objc.python_method
	def handleKey(self, event):
		"""Return applies, Delete removes, arrows change radius (up/down) and tension (left/right).

		Glyphs comes first: while its own selection holds anything but nodes with a
		smart corner, these keys are Glyphs' and the blue-dot selection is dropped."""
		if event.type() != KEY_DOWN:
			return event
		keyCode = event.keyCode()
		if self.inlineField is not None:
			if keyCode in RETURN_KEYS:
				self.closeInlineEditor(True)
				return None
			if keyCode == ESCAPE_KEY:
				self.closeInlineEditor(False)
				return None
			return event
		if not self.keyEventIsForEditView(event) or not self.selectToolIsActive():
			return event
		layer = self.activeLayer()
		if layer is None:
			return event
		self.syncSelection(layer)
		flags = event.modifierFlags()
		if flags & CMD_MASK and not flags & (SHIFT_MASK | OPTION_MASK | CONTROL_MASK) and self.isLetterA(event):
			return self.selectAllKey(layer, event)
		if flags & (CMD_MASK | OPTION_MASK | CONTROL_MASK):
			return event
		if keyCode == ESCAPE_KEY:
			if self.selectedKeys:
				self.selectedKeys = set()
				self.redraw()
			return event
		if not (keyCode in RETURN_KEYS or keyCode in DELETE_KEYS or keyCode in ARROW_KEYS):
			return event
		if keyCode in ARROW_KEYS and not self.selectedKeys:
			return event
		items = self.cornerItems(layer, geometry=False)
		if not items:
			return event
		if self.glyphsSelectionHasOthers(layer):
			if self.selectedKeys:
				self.selectedKeys = set()
				self.redraw()
			return event
		if keyCode in ARROW_KEYS:
			chosen = [item for item in items if item["key"] in self.selectedKeys]
			if not chosen:
				return event
			big = bool(flags & SHIFT_MASK)
			radiusStep = RADIUS_BIG_STEP if big else RADIUS_STEP
			tensionStep = TENSION_BIG_STEP if big else TENSION_STEP
			if keyCode == ARROW_UP:
				self.changeValues(layer, chosen, radiusDelta=radiusStep)
			elif keyCode == ARROW_DOWN:
				self.changeValues(layer, chosen, radiusDelta=-radiusStep)
			elif keyCode == ARROW_RIGHT:
				self.changeValues(layer, chosen, tensionDelta=tensionStep)
			else:
				self.changeValues(layer, chosen, tensionDelta=-tensionStep)
			return None
		chosen = self.targetItems(items)
		if not chosen:
			return event
		if keyCode in RETURN_KEYS:
			self.applyCorners(layer, chosen)
		else:
			self.removeCorners(layer, chosen)
		return None

	@objc.python_method
	def isLetterA(self, event):
		"""The key that types "a" on this keyboard (its position differs between layouts)."""
		try:
			return (event.charactersIgnoringModifiers() or "").lower() == "a"
		except Exception:
			return event.keyCode() == A_KEY

	@objc.python_method
	def selectAllKey(self, layer, event):
		"""Cmd+A: smart corners are one more step in Glyphs' select-all cycle.

		Glyphs picks the next step from what is selected now (all nodes, components,
		everything, anchors, then all nodes again). When it is about to start over,
		the smart corners get their turn; the next Cmd+A goes back to Glyphs' cycle."""
		self.pendingSelectAll = None
		if not self.cornerItems(layer, geometry=False):
			return event
		if self.selectedKeys:
			self.selectedKeys = set()
			self.redraw()
			return event  # Glyphs starts its cycle again from here
		self.pendingSelectAll = {"layer": self.layerIdentity(layer), "before": self.selectionByKind(layer)}
		timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(0.0, self, "selectAllFollowUp:", None, False)
		NSRunLoop.currentRunLoop().addTimer_forMode_(timer, NSRunLoopCommonModes)
		return event

	def selectAllFollowUp_(self, timer):
		"""Runs right after Glyphs handled Cmd+A: if its cycle just started over, select the smart corners instead."""
		try:
			pending = self.pendingSelectAll
			self.pendingSelectAll = None
			layer = self.activeLayer()
			if pending is None or layer is None or self.layerIdentity(layer) != pending["layer"]:
				return
			before = pending["before"]
			after = self.selectionByKind(layer)
			if not (self.isWholeSelectAllStep(layer, before) and self.isAllNodes(layer, after)):
				return
			items = self.cornerItems(layer, geometry=False)
			if not items:
				return
			layer.clearSelection()
			self.syncSelection(layer)
			self.selectedKeys = set(item["key"] for item in items)
			self.redraw()
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def selectionByKind(self, layer):
		"""{"nodes": ids, "components": ids, "anchors": ids, "other": ids} of the layer selection."""
		kinds = {"nodes": set(), "components": set(), "anchors": set(), "other": set()}
		classes = (("nodes", "GSNode"), ("components", "GSComponent"), ("anchors", "GSAnchor"))
		for selected in list(layer.selection or []):
			for kind, className in classes:
				try:
					if selected.isKindOfClass_(objc.lookUpClass(className)):
						kinds[kind].add(objc.pyobjc_id(selected))
						break
				except Exception:
					pass
			else:
				kinds["other"].add(objc.pyobjc_id(selected))
		return kinds

	@objc.python_method
	def onCurveIds(self, layer):
		return set(objc.pyobjc_id(node) for path in layer.paths for node in path.nodes if node.type != OFFCURVE)

	@objc.python_method
	def isAllNodes(self, layer, selection):
		onCurve = self.onCurveIds(layer)
		return bool(onCurve) and onCurve <= selection["nodes"] and not (selection["components"] or selection["anchors"] or selection["other"])

	@objc.python_method
	def isWholeSelectAllStep(self, layer, selection):
		"""True when the selection is one of Glyphs' select-all steps: whole kinds only, nothing partial."""
		if selection["other"] or not (selection["nodes"] or selection["components"] or selection["anchors"]):
			return False
		if selection["nodes"] and not self.onCurveIds(layer) <= selection["nodes"]:
			return False
		components = set(objc.pyobjc_id(component) for component in (getattr(layer, "components", None) or []))
		if selection["components"] and selection["components"] != components:
			return False
		anchors = set(objc.pyobjc_id(anchor) for anchor in (getattr(layer, "anchors", None) or []))
		if selection["anchors"] and selection["anchors"] != anchors:
			return False
		return True

	# ------------------------------------------------------------------ mouse

	@objc.python_method
	def handleMouseEvent(self, event):
		try:
			eventType = event.type()
			if eventType == LEFT_MOUSE_DOWN:
				return self.mouseDown(event)
			if eventType == LEFT_MOUSE_DRAGGED:
				return self.mouseDragged(event)
			if eventType == LEFT_MOUSE_UP:
				return self.mouseUp(event)
		except Exception:
			print(traceback.format_exc())
			self.drag = None
			self.rubberBand = None
		return event

	@objc.python_method
	def mouseDown(self, event):
		"""Who gets a click, in this order: a node (Glyphs), a blue dot, the outline (Glyphs), a label, the canvas.

		A drag on the canvas is Glyphs' selection rectangle; with Option it selects blue dots instead."""
		self.drag = None
		self.rubberBand = None
		if self.inlineField is not None:
			if self.eventHitsInlineField(event):
				return event
			self.closeInlineEditor(True)
		flags = event.modifierFlags()
		if flags & CONTROL_MASK:  # the right-click of a one-button mouse: Glyphs' context menu
			return event
		if not self.mouseEventIsInEditView(event):
			return event
		self.commitPaletteFields()
		if not self.selectToolIsActive() or self.spaceKeyIsDown():
			return event
		layer = self.activeLayer()
		if layer is None:
			return event
		self.syncSelection(layer)
		location = self.layerPointForEvent(event)
		if location is None:
			return event
		items = self.cornerItems(layer)
		if not items:
			return event
		scale = self.currentScale()
		shift = bool(flags & SHIFT_MASK)
		if not self.handlesShow(scale):
			# Zoomed out, there are no dots or numbers to click: the click is Glyphs', and it lets go of the corners.
			if not shift and self.selectedKeys:
				self.selectedKeys = set()
				self.redraw()
			return event

		# Nodes always win: a click on a node goes to Glyphs.
		if self.nodeNear(layer, location, NODE_HIT_PX / scale):
			if not shift and self.selectedKeys:
				self.selectedKeys = set()
				self.redraw()
			return event

		item = self.hitDot(items, location, scale)
		if item is not None:
			key = item["key"]
			if shift and key in self.selectedKeys and len(self.selectedKeys) > 1:
				self.selectedKeys.discard(key)
				self.redraw()
				return None
			if event.clickCount() >= 2:
				self.selectedKeys = set(other["key"] for other in items if other["geometry"] is not None)
			elif shift:
				self.selectedKeys.add(key)
			elif key not in self.selectedKeys:
				self.selectedKeys = set([key])
			self.clearGlyphsSelection(layer)
			self.beginDrag(layer, items, item, location)
			self.redraw()
			return None

		# The outline wins over the labels: a click on a segment is Glyphs'.
		onOutline = self.outlineNear(layer, location, OUTLINE_HIT_PX / scale)
		hit = None if onOutline else self.hitLabel(items, location, scale)
		if hit is not None:
			item, kind = hit
			if item["key"] not in self.selectedKeys:
				self.selectedKeys = set([item["key"]])
			if kind == "radius" and shift:
				kind = "tension"
			self.clearGlyphsSelection(layer)
			self.redraw()
			self.openInlineEditor(layer, item, kind)
			return None

		if not shift and self.selectedKeys:
			self.selectedKeys = set()
		self.redraw()
		if flags & OPTION_MASK and not onOutline:
			# Option-drag from the canvas: a rectangle that selects blue dots; Glyphs does not see it.
			self.rubberBand = {
				"start": location,
				"current": location,
				"active": False,
				"base": set(self.selectedKeys),
				"layer": self.layerIdentity(layer),
			}
			return None
		return event

	@objc.python_method
	def mouseDragged(self, event):
		if self.drag is not None:
			layer = self.activeLayer()
			location = self.layerPointForEvent(event)
			if layer is None or location is None or self.layerIdentity(layer) != self.drag["layer"]:
				return None
			self.updateDrag(layer, location, bool(event.modifierFlags() & SHIFT_MASK))
			return None
		if self.rubberBand is not None:
			layer = self.activeLayer()
			location = self.layerPointForEvent(event)
			if layer is None or location is None or self.layerIdentity(layer) != self.rubberBand["layer"]:
				return None
			band = self.rubberBand
			band["current"] = location
			if not band["active"] and geo.distance(band["start"], location) >= RUBBER_BAND_PX / self.currentScale():
				band["active"] = True
			if band["active"]:
				self.selectDotsInRubberBand(layer)
				self.redraw()
			return None
		return event

	@objc.python_method
	def mouseUp(self, event):
		if self.drag is not None:
			layer = self.activeLayer()
			if layer is not None and self.layerIdentity(layer) == self.drag["layer"]:
				self.finishDrag(layer)
			self.drag = None
			self.redraw()
			return None
		if self.rubberBand is not None:
			layer = self.activeLayer()
			if self.selectedKeys and layer is not None and self.layerIdentity(layer) == self.rubberBand["layer"]:
				self.clearGlyphsSelection(layer)
			self.rubberBand = None
			self.redraw()
			return None
		return event

	@objc.python_method
	def beginDrag(self, layer, items, item, location):
		chosen = [other for other in items if other["key"] in self.selectedKeys]
		self.drag = {
			"layer": self.layerIdentity(layer),
			"start": location,
			"bisector": item["geometry"]["bisector"],
			"items": chosen,
			"startValues": dict((other["key"], (other["radius"], other["tension"])) for other in chosen),
			"moved": False,
		}

	@objc.python_method
	def updateDrag(self, layer, location, tensionMode):
		"""Dragging along the dotted guide changes the radius; with Shift, the tension.

		While the mouse is down the values change without undo steps; finishDrag records one."""
		drag = self.drag
		offset = geo.dot(
			(location[0] - drag["start"][0], location[1] - drag["start"][1]),
			drag["bisector"],
		)
		scale = self.currentScale()
		manager = self.disableUndo(layer)
		try:
			for item in drag["items"]:
				startRadius, startTension = drag["startValues"][item["key"]]
				maximum = self.maxRadiusForNode(item["path"], item["node"])
				if maximum is None:
					continue
				if tensionMode:
					radius = startRadius
					tension = geo.clamp(
						round(startTension - offset / max(TENSION_DRAG_PX / scale, 20.0), 2), geo.MIN_TENSION, geo.MAX_TENSION
					)
				else:
					# whole units, so the label never hides a fraction
					radius = geo.clamp(round(min(startRadius, maximum) + offset / geo.DOT_FRACTION), 0.0, maximum)
					tension = startTension
				if self.writeCornerData(item["node"], radius, tension):
					drag["moved"] = True
		finally:
			self.enableUndo(manager)
		self.redraw()

	@objc.python_method
	def finishDrag(self, layer):
		drag = self.drag
		if not drag["moved"]:
			return
		finals = []
		for item in drag["items"]:
			data = self.readCornerData(item["node"])
			if data is not None:
				finals.append((item["node"], data, drag["startValues"][item["key"]]))
		manager = self.disableUndo(layer)
		try:
			for node, _final, start in finals:
				self.writeCornerData(node, start[0], start[1])
		finally:
			self.enableUndo(manager)
		changed = False
		for node, final, _start in finals:
			changed = self.writeCornerData(node, final[0], final[1]) or changed
		if changed:
			self.nameUndo(layer, "Change Smart Corner")

	@objc.python_method
	def selectDotsInRubberBand(self, layer):
		band = self.rubberBand
		minimumX = min(band["start"][0], band["current"][0])
		maximumX = max(band["start"][0], band["current"][0])
		minimumY = min(band["start"][1], band["current"][1])
		maximumY = max(band["start"][1], band["current"][1])
		scale = self.currentScale()
		inside = set()
		for item in self.cornerItems(layer):
			if item["geometry"] is None:
				continue
			dotX, dotY = self.dotPosition(item["geometry"], scale)
			if minimumX <= dotX <= maximumX and minimumY <= dotY <= maximumY:
				inside.add(item["key"])
		self.selectedKeys = band["base"] | inside

	@objc.python_method
	def nodeNear(self, layer, location, tolerance):
		for path in layer.paths:
			for node in path.nodes:
				if abs(node.x - location[0]) <= tolerance and abs(node.y - location[1]) <= tolerance:
					return True
		for anchor in getattr(layer, "anchors", None) or []:
			try:
				if geo.distance(point(anchor), location) <= tolerance:
					return True
			except Exception:
				pass
		return False

	@objc.python_method
	def outlineNear(self, layer, location, tolerance):
		"""True when a click would grab a segment or a component (so Glyphs moves it instead of rubber-banding)."""
		for path in layer.paths:
			nodes = list(path.nodes)
			count = len(nodes)
			if count < 2:
				continue
			onCurve = [index for index in range(count) if nodes[index].type != OFFCURVE]
			for position, index in enumerate(onCurve):
				if position == 0 and not getattr(path, "closed", False):
					continue
				previous = onCurve[position - 1]
				between = [nodes[(previous + step) % count] for step in range(1, (index - previous) % count or count)]
				if len(between) == 2:
					curve = (point(nodes[previous]), point(between[0]), point(between[1]), point(nodes[index]))
					points = [geo.cubicPoint(curve, step / 24.0) for step in range(25)]
				else:
					points = [point(nodes[previous])] + [point(node) for node in between] + [point(nodes[index])]
				for first, second in zip(points, points[1:]):
					if self.distanceToSegment(location, first, second) <= tolerance:
						return True
		for shape in getattr(layer, "components", None) or []:
			try:
				if shape.bezierPath.containsPoint_(NSMakePoint(location[0], location[1])):
					return True
			except Exception:
				pass
		return False

	@objc.python_method
	def distanceToSegment(self, location, first, second):
		deltaX = second[0] - first[0]
		deltaY = second[1] - first[1]
		lengthSquared = deltaX * deltaX + deltaY * deltaY
		if lengthSquared <= 1e-12:
			return geo.distance(location, first)
		t = geo.clamp(((location[0] - first[0]) * deltaX + (location[1] - first[1]) * deltaY) / lengthSquared, 0.0, 1.0)
		return geo.distance(location, (first[0] + deltaX * t, first[1] + deltaY * t))

	@objc.python_method
	def dotPosition(self, geometry, scale):
		distance = max(geometry["radius"] * geo.DOT_FRACTION, DOT_MIN_OFFSET_PX / scale)
		corner = geometry["corner"]
		direction = geometry["bisector"]
		return (corner[0] + direction[0] * distance, corner[1] + direction[1] * distance)

	@objc.python_method
	def hitDot(self, items, location, scale):
		best = None
		bestDistance = DOT_HIT_PX / scale
		for item in items:
			if item["geometry"] is None:
				continue
			distance = geo.distance(location, self.dotPosition(item["geometry"], scale))
			if distance <= bestDistance:
				best = item
				bestDistance = distance
		return best

	@objc.python_method
	def hitLabel(self, items, location, scale):
		for item in items:
			if item["geometry"] is None:
				continue
			for kind in ("tension", "radius"):
				info = self.labelInfo(item, scale, kind)
				if info is not None and self.pointInLabel(location, info, scale):
					return item, kind
		return None

	@objc.python_method
	def labelText(self, geometry, kind):
		if kind == "tension":
			return "T %.2f" % geometry["tension"]
		return "%g" % round(geometry["radius"], 1)

	@objc.python_method
	def labelInfo(self, item, scale, kind):
		"""Position, angle and size of the radius or tension label of a corner.

		The two sit in a row past the blue dot, away from the corner (next to the
		guide they covered the outline): first the radius, then the tension."""
		geometry = item["geometry"]
		direction = geometry["bisector"]
		if direction == (0.0, 0.0):
			return None
		dotPoint = self.dotPosition(geometry, scale)
		fontSize = LABEL_FONT_PX / scale
		gap = LABEL_GAP_PX / scale

		def width(text):
			return max(len(text) * fontSize * 0.55, 12.0 / scale)

		text = self.labelText(geometry, kind)
		radiusWidth = width(self.labelText(geometry, "radius"))
		along = DOT_PX * 0.8 / scale + gap  # clear of the ring of a selected dot
		if kind == "tension":
			along += radiusWidth + gap + width(text) * 0.5
		else:
			along += radiusWidth * 0.5
		return {
			"text": text,
			"center": (dotPoint[0] + direction[0] * along, dotPoint[1] + direction[1] * along),
			"angle": geo.uprightAngle(math.atan2(direction[1], direction[0])),
			"width": width(text),
			"height": fontSize * 1.35,
			"fontSize": fontSize,
		}

	@objc.python_method
	def pointInLabel(self, location, info, scale):
		deltaX = location[0] - info["center"][0]
		deltaY = location[1] - info["center"][1]
		cosine = math.cos(-info["angle"])
		sine = math.sin(-info["angle"])
		localX = deltaX * cosine - deltaY * sine
		localY = deltaX * sine + deltaY * cosine
		padding = LABEL_PAD_PX / scale
		return abs(localX) <= info["width"] * 0.5 + padding and abs(localY) <= info["height"] * 0.5 + padding

	# ------------------------------------------------------------------ inline editor

	@objc.python_method
	def eventHitsInlineField(self, event):
		field = self.inlineField
		if field is None or field.window() is None or not self.eventIsInEditWindow(event, field):
			return False
		contentView = field.window().contentView()
		hit = contentView.hitTest_(event.locationInWindow()) if contentView is not None else None
		return hit is not None and self.isInside(hit, field)

	@objc.python_method
	def viewState(self):
		"""Zoom and scroll position of the edit view: when they change, an open field has to follow its label."""
		view = self.editView()
		font = Glyphs.font
		tab = getattr(font, "currentTab", None) if font is not None else None
		if view is None or tab is None:
			return None
		try:
			visible = view.visibleRect().origin
			origin = tab.selectedLayerOrigin
			return (round(self.currentScale(), 5), round(visible.x, 1), round(visible.y, 1), round(origin.x, 1), round(origin.y, 1))
		except Exception:
			return None

	@objc.python_method
	def inlineFieldFrame(self, info):
		"""(frame, container) for the field over a label: on top of the scroll view that covers the edit view, so it can be clicked into."""
		view = self.editView()
		font = Glyphs.font
		if view is None or font is None or font.currentTab is None or info is None:
			return None, None
		scale = self.currentScale()
		origin = font.currentTab.selectedLayerOrigin
		centerX = origin.x + info["center"][0] * scale
		centerY = origin.y + info["center"][1] * scale
		width = max(44.0, info["width"] * scale + 14.0)
		height = 20.0
		overlays = self.canvasScrollViews(view)
		container = overlays[0][0] if overlays else (view.superview() or view)
		frame = view.convertRect_toView_(NSMakeRect(centerX - width * 0.5, centerY - height * 0.5, width, height), container)
		return frame, container

	@objc.python_method
	def openInlineEditor(self, layer, item, kind):
		"""A small text field over the label; Return applies, Escape cancels."""
		info = self.labelInfo(item, self.currentScale(), kind)
		frame, container = self.inlineFieldFrame(info)
		if container is None:
			return
		field = NSTextField.alloc().initWithFrame_(frame)
		if kind == "tension":
			field.setStringValue_("%.2f" % item["geometry"]["tension"])
		else:
			field.setStringValue_(self.labelText(item["geometry"], "radius"))
		field.setFont_(NSFont.systemFontOfSize_(11.0))
		field.setTarget_(self)
		field.setAction_("inlineEditorAction:")
		container.addSubview_positioned_relativeTo_(field, AppKit.NSWindowAbove, None)
		field.window().makeFirstResponder_(field)
		field.selectText_(None)
		self.inlineField = field
		self.inlineEdit = {"key": item["key"], "kind": kind, "layer": self.layerIdentity(layer), "viewState": self.viewState()}

	@objc.python_method
	def followInlineField(self):
		"""Called while drawing: if the view was zoomed or scrolled, move the open field right after this redraw."""
		if self.inlineField is None or self.pendingFieldMove or self.inlineEdit is None:
			return
		if self.inlineEdit.get("viewState") == self.viewState():
			return
		self.pendingFieldMove = True
		timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(0.0, self, "moveInlineField:", None, False)
		NSRunLoop.currentRunLoop().addTimer_forMode_(timer, NSRunLoopCommonModes)

	def inlineEditorAction_(self, sender):
		self.closeInlineEditor(True)

	def moveInlineField_(self, timer):
		"""Put the open field back over its label after a zoom or a scroll; close it if the label is gone."""
		try:
			self.pendingFieldMove = False
			field = self.inlineField
			edit = self.inlineEdit
			if field is None or edit is None:
				return
			layer = self.activeLayer()
			frame = None
			if layer is not None and self.layerIdentity(layer) == edit["layer"] and self.handlesShow(self.currentScale()):
				for item in self.cornerItems(layer):
					if item["key"] == edit["key"] and item["geometry"] is not None:
						frame, _container = self.inlineFieldFrame(self.labelInfo(item, self.currentScale(), edit["kind"]))
			if frame is None:
				self.closeInlineEditor(False)
				return
			field.setFrame_(frame)
			edit["viewState"] = self.viewState()
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def closeInlineEditor(self, apply):
		field = self.inlineField
		edit = self.inlineEdit
		self.inlineField = None
		self.inlineEdit = None
		if field is None:
			return
		text = field.stringValue()
		window = field.window()
		field.removeFromSuperview()
		editView = self.editView()
		if window is not None and editView is not None:
			window.makeFirstResponder_(editView)  # keys go back to the canvas
		self.redraw()
		if not apply:
			return
		try:
			value = float(str(text).strip().replace(",", "."))
		except Exception:
			self.notify("Please enter a number.")
			return
		layer = self.activeLayer()
		if layer is None or self.layerIdentity(layer) != edit["layer"]:
			return
		items = [
			item for item in self.cornerItems(layer, geometry=False)
			if item["key"] == edit["key"] or item["key"] in self.selectedKeys
		]
		if edit["kind"] == "tension":
			self.changeValues(layer, items, tension=value)
		else:
			self.changeValues(layer, items, radius=max(value, 0.0))

	# ------------------------------------------------------------------ drawing

	@objc.python_method
	def drawForeground(self, layer, info):
		try:
			if layer is None:
				return
			self.followInlineField()
			self.palettesNeedRefresh()
			items = self.cornerItems(layer)
			if not items:
				return
			scale = self.scaleFromInfo(info)
			black = False
			try:
				black = bool(info["Black"])
			except Exception:
				pass
			if black or self.spacePreviewIsShowing():
				self.drawFilledCorners(layer, items, scale)
			else:
				self.drawEditingPreview(layer, items, scale)
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def viewColors(self):
		"""(canvas, ink): the edit view's background and glyph colours."""
		view = self.editView()
		canvas = None
		ink = None
		if view is not None:
			try:
				canvas = view.canvasColor()
				ink = view.foregroundColor()
			except Exception:
				pass
		return canvas or NSColor.textBackgroundColor(), ink or NSColor.textColor()

	@objc.python_method
	def drawFilledCorners(self, layer, items, scale):
		"""Show the corners rounded in Glyphs' filled Space preview of the active glyph.

		(Inactive glyphs are not covered: Glyphs calls the inactive-layer callback
		before it fills them, so ink could be added there but never taken away.)

		Glyphs fills the original sharp outline; this paints over the sliver between
		each corner and its arc: background colour where the corner loses ink, glyph
		colour where it gains ink (inner corners and counters)."""
		canvas, ink = self.viewColors()
		try:
			wholeGlyph = layer.completeBezierPath
		except Exception:
			wholeGlyph = None
		if wholeGlyph is None:
			return
		othersByPath = {}
		for item in items:
			geometry = item["geometry"]
			if geometry is None or geometry["radius"] <= 0:
				continue
			probe = NSMakePoint(*geo.wedgeTestPoint(geometry))
			if wholeGlyph.containsPoint_(probe):
				others = othersByPath.get(item["pathIndex"])
				if others is None:
					others = self.otherShapesPath(layer, item["pathIndex"])
					othersByPath[item["pathIndex"]] = others
				if others.containsPoint_(probe):
					continue  # another contour still covers this sliver
				color = canvas
			else:
				color = ink
			color.set()
			self.wedgePath(geometry, WEDGE_PUSH_PX / scale).fill()

	@objc.python_method
	def otherShapesPath(self, layer, pathIndex):
		combined = NSBezierPath.bezierPath()
		for index, path in enumerate(layer.paths):
			if index == pathIndex or not getattr(path, "closed", False):
				continue
			try:
				combined.appendBezierPath_(path.bezierPath)
			except Exception:
				pass
		for component in getattr(layer, "components", None) or []:
			try:
				combined.appendBezierPath_(component.bezierPath)
			except Exception:
				pass
		return combined

	@objc.python_method
	def appendSide(self, bezier, piece, reverse):
		"""Append a removed side piece (line or cubic, corner-outward) to a path being drawn."""
		if len(piece) == 4:
			if reverse:
				bezier.curveToPoint_controlPoint1_controlPoint2_(
					NSMakePoint(*piece[0]), NSMakePoint(*piece[2]), NSMakePoint(*piece[1])
				)
			else:
				bezier.curveToPoint_controlPoint1_controlPoint2_(
					NSMakePoint(*piece[3]), NSMakePoint(*piece[1]), NSMakePoint(*piece[2])
				)
		else:
			bezier.lineToPoint_(NSMakePoint(*(piece[0] if reverse else piece[1])))

	@objc.python_method
	def removedEdgesPath(self, geometry):
		"""The original outline from the start of the arc, through the corner, to its end."""
		bezier = NSBezierPath.bezierPath()
		bezier.moveToPoint_(NSMakePoint(*geometry["start"]))
		self.appendSide(bezier, geometry["incoming"]["removed"], True)
		self.appendSide(bezier, geometry["outgoing"]["removed"], False)
		return bezier

	@objc.python_method
	def wedgePath(self, geometry, push=0.0):
		"""The sliver between the original corner and the new arc.

		``push`` moves only the tip outward along the bisector, so the soft edge of
		Glyphs' fill along the removed sides is covered too, while the arc side stays
		exact (the outline that remains is never shaved)."""
		corner = geometry["corner"]
		direction = geometry["bisector"]
		tip = NSMakePoint(corner[0] - direction[0] * push, corner[1] - direction[1] * push)
		incoming = geometry["incoming"]["removed"]  # from the corner to the start of the arc
		outgoing = geometry["outgoing"]["removed"]  # from the corner to the end of the arc
		bezier = NSBezierPath.bezierPath()
		bezier.moveToPoint_(NSMakePoint(*geometry["start"]))
		if len(incoming) == 4:
			bezier.curveToPoint_controlPoint1_controlPoint2_(tip, NSMakePoint(*incoming[2]), NSMakePoint(*incoming[1]))
		else:
			bezier.lineToPoint_(tip)
		if len(outgoing) == 4:
			bezier.curveToPoint_controlPoint1_controlPoint2_(
				NSMakePoint(*geometry["end"]), NSMakePoint(*outgoing[1]), NSMakePoint(*outgoing[2])
			)
		else:
			bezier.lineToPoint_(NSMakePoint(*geometry["end"]))
		bezier.curveToPoint_controlPoint1_controlPoint2_(
			NSMakePoint(*geometry["start"]), NSMakePoint(*geometry["control2"]), NSMakePoint(*geometry["control1"])
		)
		bezier.closePath()
		return bezier

	@objc.python_method
	def drawEditingPreview(self, layer, items, scale):
		"""Blue arcs, dotted guides, dots and labels on the layer being edited."""
		selectedHere = self.selectedKeys if self.layerIdentity(layer) == self.selectionLayer else set()
		if self.layerIdentity(layer) == self.selectionLayer:
			self.heldNodes = [item["node"] for item in items if item["key"] in selectedHere]
		band = self.rubberBand
		if band is not None and band["active"] and band["layer"] == self.layerIdentity(layer):
			self.drawRubberBand(band, scale)
		blue = NSColor.systemBlueColor()
		handles = self.handlesShow(scale)
		for item in items:
			geometry = item["geometry"]
			if geometry is None:
				self.drawUnusableCorner(item, scale)
				continue
			selected = item["key"] in selectedHere
			color = blue if selected else blue.colorWithAlphaComponent_(0.75)
			color.set()

			arc = NSBezierPath.bezierPath()
			arc.setLineWidth_((2.2 if selected else 1.5) / scale)
			arc.moveToPoint_(NSMakePoint(*geometry["start"]))
			arc.curveToPoint_controlPoint1_controlPoint2_(
				NSMakePoint(*geometry["end"]), NSMakePoint(*geometry["control1"]), NSMakePoint(*geometry["control2"])
			)
			arc.stroke()
			if not handles:
				continue

			dotPoint = self.dotPosition(geometry, scale)
			guide = NSBezierPath.bezierPath()
			guide.setLineWidth_(0.75 / scale)
			guide.setLineDash_count_phase_([3.0 / scale, 3.0 / scale], 2, 0.0)
			guide.moveToPoint_(NSMakePoint(*geometry["corner"]))
			guide.lineToPoint_(NSMakePoint(*dotPoint))
			guide.stroke()

			trim = self.removedEdgesPath(geometry)
			trim.setLineWidth_(0.5 / scale)
			trim.stroke()

			dotSize = DOT_PX / scale
			NSBezierPath.bezierPathWithOvalInRect_(
				NSMakeRect(dotPoint[0] - dotSize * 0.5, dotPoint[1] - dotSize * 0.5, dotSize, dotSize)
			).fill()
			if selected:
				ring = NSBezierPath.bezierPathWithOvalInRect_(
					NSMakeRect(dotPoint[0] - dotSize * 0.8, dotPoint[1] - dotSize * 0.8, dotSize * 1.6, dotSize * 1.6)
				)
				ring.setLineWidth_(1.0 / scale)
				ring.stroke()
			for kind in ("radius", "tension"):
				if self.inlineEdit is not None and self.inlineEdit["key"] == item["key"] and self.inlineEdit["kind"] == kind:
					continue
				self.drawLabel(self.labelInfo(item, scale, kind), color)

	@objc.python_method
	def drawUnusableCorner(self, item, scale):
		"""A grey ring on a node that has a smart corner but cannot be rounded right now (e.g. it became smooth)."""
		NSColor.systemGrayColor().set()
		size = DOT_PX / scale
		node = item["node"]
		ring = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(node.x - size, node.y - size, size * 2, size * 2))
		ring.setLineWidth_(1.0 / scale)
		ring.setLineDash_count_phase_([2.0 / scale, 2.0 / scale], 2, 0.0)
		ring.stroke()

	@objc.python_method
	def drawLabel(self, info, color):
		if info is None:
			return
		context = NSGraphicsContext.currentContext()
		if context is not None:
			context.saveGraphicsState()
		try:
			transform = NSAffineTransform.transform()
			transform.translateXBy_yBy_(info["center"][0], info["center"][1])
			transform.rotateByRadians_(info["angle"])
			transform.concat()
			attributes = {
				NSFontAttributeName: NSFont.systemFontOfSize_(info["fontSize"]),
				NSForegroundColorAttributeName: color,
			}
			NSString.stringWithString_(info["text"]).drawAtPoint_withAttributes_(
				NSMakePoint(-info["width"] * 0.5, -info["height"] * 0.5), attributes
			)
		finally:
			if context is not None:
				context.restoreGraphicsState()

	@objc.python_method
	def drawRubberBand(self, band, scale):
		minimumX = min(band["start"][0], band["current"][0])
		minimumY = min(band["start"][1], band["current"][1])
		rect = NSMakeRect(
			minimumX, minimumY,
			abs(band["current"][0] - band["start"][0]),
			abs(band["current"][1] - band["start"][1]),
		)
		blue = NSColor.systemBlueColor()
		blue.colorWithAlphaComponent_(0.08).setFill()
		NSBezierPath.bezierPathWithRect_(rect).fill()
		blue.colorWithAlphaComponent_(0.55).setStroke()
		outline = NSBezierPath.bezierPathWithRect_(rect)
		outline.setLineWidth_(0.8 / scale)
		outline.setLineDash_count_phase_([4.0 / scale, 3.0 / scale], 2, 0.0)
		outline.stroke()

	# ------------------------------------------------------------------ undo and helpers

	@objc.python_method
	def undoManager(self, layer):
		glyph = getattr(layer, "parent", None) if layer is not None else None
		for owner in (glyph, getattr(glyph, "parent", None) if glyph is not None else None):
			if owner is None:
				continue
			try:
				manager = owner.undoManager()
				if manager is not None:
					return manager
			except Exception:
				pass
		return None

	@objc.python_method
	def disableUndo(self, layer):
		manager = self.undoManager(layer)
		if manager is None:
			return None
		try:
			manager.disableUndoRegistration()
			return manager
		except Exception:
			return None

	@objc.python_method
	def enableUndo(self, manager):
		if manager is not None:
			try:
				manager.enableUndoRegistration()
			except Exception:
				pass

	@objc.python_method
	def nameUndo(self, layer, name):
		manager = self.undoManager(layer)
		if manager is not None:
			try:
				manager.setActionName_(name)
			except Exception:
				pass

	@objc.python_method
	def beginUndo(self, glyph):
		if glyph is not None and hasattr(glyph, "beginUndo"):
			glyph.beginUndo()

	@objc.python_method
	def endUndo(self, glyph):
		if glyph is not None and hasattr(glyph, "endUndo"):
			glyph.endUndo()

	@objc.python_method
	def redraw(self):
		try:
			Glyphs.redraw()
		except Exception:
			pass
		view = self.editView()
		if view is not None:
			try:
				view.setNeedsDisplay_(True)
			except Exception:
				pass
		self.refreshPalettes()

	@objc.python_method
	def notify(self, message):
		"""Only for things that did not work: routine actions stay silent."""
		log(message)
		try:
			Glyphs.showNotification("RST Smart Corners", message)
		except Exception:
			print("RST Smart Corners: %s" % message)

	@objc.python_method
	def __del__(self):
		try:
			Glyphs.removeCallback(drawForegroundCallback)
		except Exception:
			pass
		try:
			NSNotificationCenter.defaultCenter().removeObserver_(self)
		except Exception:
			pass
		if self.contextMenuInstalled and GSCallbackHandler is not None and GSContextMenuCallbackName is not None:
			try:
				GSCallbackHandler.removeCallback_forOperation_(self, GSContextMenuCallbackName)
			except Exception:
				pass
		for monitor in (self.keyMonitor, self.mouseMonitor):
			if monitor is not None:
				try:
					NSEvent.removeMonitor_(monitor)
				except Exception:
					pass
		self.keyMonitor = None
		self.mouseMonitor = None

	@objc.python_method
	def __file__(self):
		return __file__


class SmartCornersPaletteView(NSView):
	"""The palette's view: origin at the top, and its controls are laid out again whenever its width changes."""

	def isFlipped(self):
		return True

	def setFrameSize_(self, size):
		objc.super(SmartCornersPaletteView, self).setFrameSize_(size)
		palette = getattr(self, "palette", None)
		if palette is not None:
			try:
				palette.layoutControls()
			except Exception:
				print(traceback.format_exc())


def parseNumber(text):
	"""A typed number (a comma also works as decimal point), or None."""
	try:
		value = float(str(text).strip().replace(",", "."))
	except Exception:
		return None
	return value if math.isfinite(value) else None


if PalettePlugin is not None:
	class SmartCornersPalette(PalettePlugin):
		"""The Smart Corner button and, while smart corners are selected, their radius, tension, Apply and Remove."""

		@objc.python_method
		def settings(self):
			self.name = "RST Smart Corners"
			self.shown = {"radius": "", "tension": ""}  # what the fields show for the stored values
			self.full = False
			self.returnPressed = False
			view = SmartCornersPaletteView.alloc().initWithFrame_(NSMakeRect(0, 0, 220, PALETTE_COMPACT))
			view.setTranslatesAutoresizingMaskIntoConstraints_(False)
			self.heightConstraint = NSLayoutConstraint.constraintWithItem_attribute_relatedBy_toItem_attribute_multiplier_constant_(
				view, AppKit.NSLayoutAttributeHeight, AppKit.NSLayoutRelationEqual, None, 0, 1.0, PALETTE_COMPACT
			)
			view.addConstraint_(self.heightConstraint)

			self.smartCornerButton = self.makeButton(
				view, "Smart Corner", "smartCornerButton:", "Add a smart corner to the selected corner nodes."
			)
			self.radiusLabel = self.makeLabel(view, "Radius")
			self.radiusField = self.makeField(
				view, "radiusChanged:",
				"Distance cut from the corner along each side, in this master. Arrow up and down: 1 unit, with Shift 10.",
			)
			self.tensionLabel = self.makeLabel(view, "Tension")
			self.tensionField = self.makeField(
				view, "tensionChanged:",
				"How full the curve is, in this master: 1 is a circular arc, 0 a straight cut. Arrow up and down: 0.05, with Shift 0.5.",
			)
			self.radiusField.setNextKeyView_(self.tensionField)
			self.tensionField.setNextKeyView_(self.radiusField)
			self.applyButton = self.makeButton(
				view, "Apply", "applyButton:", "Build the selected smart corners as real nodes, on every compatible master (Return)."
			)
			self.removeButton = self.makeButton(
				view, "Remove", "removeButton:", "Remove the selected smart corners, on every compatible master; the nodes stay (Delete)."
			)
			self.detailControls = (
				self.radiusLabel, self.radiusField, self.tensionLabel, self.tensionField, self.applyButton, self.removeButton
			)
			for control in self.detailControls:
				control.setHidden_(True)
			self.dialog = view
			view.palette = self
			PALETTES.append(self)
			self.layoutControls()

		# ---- controls ---------------------------------------------------------

		@objc.python_method
		def makeButton(self, view, title, action, tip):
			button = NSButton.alloc().initWithFrame_(NSMakeRect(0, 0, 90, PALETTE_BUTTON_HEIGHT))
			button.setTitle_(title)
			button.setBezelStyle_(1)
			button.setFont_(NSFont.systemFontOfSize_(11))
			button.cell().setControlSize_(1)
			button.setTarget_(self)
			button.setAction_(action)
			button.setToolTip_(tip)
			view.addSubview_(button)
			return button

		@objc.python_method
		def makeLabel(self, view, text):
			label = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 60, 14))
			label.setStringValue_(text)
			label.setBordered_(False)
			label.setDrawsBackground_(False)
			label.setEditable_(False)
			label.setSelectable_(False)
			label.setFont_(NSFont.systemFontOfSize_(11))
			label.setTextColor_(NSColor.labelColor())
			label.sizeToFit()
			view.addSubview_(label)
			return label

		@objc.python_method
		def makeField(self, view, action, tip):
			field = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, PALETTE_FIELD_WIDTH, PALETTE_FIELD_HEIGHT))
			field.setFont_(NSFont.systemFontOfSize_(11))
			field.cell().setControlSize_(1)
			field.cell().setSendsActionOnEndEditing_(True)
			field.cell().setScrollable_(True)
			field.setTarget_(self)
			field.setAction_(action)
			field.setDelegate_(self)
			field.setToolTip_(tip)
			view.addSubview_(field)
			return field

		@objc.python_method
		def titleLeft(self):
			"""Where the text of the palette's title starts in the sidebar, as an x of the palette's view (None when not found)."""
			view = self.dialog
			branch = view
			ancestor = view.superview()
			for _level in range(4):
				if ancestor is None:
					break
				title = self.findTitle(ancestor, branch, 3)
				if title is not None:
					# the text of a label starts 2 pt inside its frame
					return view.convertRect_fromView_(title.bounds(), title).origin.x + 2.0
				branch = ancestor
				ancestor = ancestor.superview()
			return None

		@objc.python_method
		def findTitle(self, parent, skip, depth):
			for subview in parent.subviews():
				if sameObject(subview, skip):
					continue
				if subview.isKindOfClass_(NSTextField) and subview.stringValue() == self.name:
					return subview
				if depth > 0:
					found = self.findTitle(subview, skip, depth - 1)
					if found is not None:
						return found
			return None

		@objc.python_method
		def layoutControls(self):
			"""Everything starts under the first letter of the title; the fields give way when the sidebar is narrow."""
			view = self.dialog
			left = self.titleLeft()
			if left is None or not 2.0 <= left <= 60.0:
				left = PALETTE_SIDE
			available = max(view.bounds().size.width - left - PALETTE_SIDE, 80.0)
			insets = self.smartCornerButton.alignmentRectInsets()

			def placeButton(button, x, y, width):
				# a button's frame is wider than what is drawn: the drawn edge goes where asked
				button.setFrame_(NSMakeRect(x - insets.left, y, width + insets.left + insets.right, PALETTE_BUTTON_HEIGHT))

			placeButton(self.smartCornerButton, left, PALETTE_TOP, min(available, PALETTE_MAIN_WIDTH))

			y = PALETTE_TOP + PALETTE_BUTTON_HEIGHT + PALETTE_GAP
			radiusWidth = self.radiusLabel.frame().size.width
			tensionWidth = self.tensionLabel.frame().size.width
			between = 8.0
			x = left - 2.0  # the text of a label starts 2 pt inside its frame
			fieldWidth = (available + 2.0 - radiusWidth - tensionWidth - between) * 0.5
			stacked = fieldWidth < PALETTE_FIELD_NARROW
			self.radiusLabel.setFrameOrigin_(NSMakePoint(x, y + 2.0))
			if stacked:
				labelWidth = max(radiusWidth, tensionWidth)
				fieldWidth = geo.clamp(available + 2.0 - labelWidth, 26.0, PALETTE_FIELD_WIDTH)
				self.radiusField.setFrame_(NSMakeRect(x + labelWidth, y, fieldWidth, PALETTE_FIELD_HEIGHT))
				y += PALETTE_FIELD_HEIGHT + PALETTE_STACK_GAP
				self.tensionLabel.setFrameOrigin_(NSMakePoint(x, y + 2.0))
				self.tensionField.setFrame_(NSMakeRect(x + labelWidth, y, fieldWidth, PALETTE_FIELD_HEIGHT))
			else:
				fieldWidth = min(fieldWidth, PALETTE_FIELD_WIDTH)
				x += radiusWidth
				self.radiusField.setFrame_(NSMakeRect(x, y, fieldWidth, PALETTE_FIELD_HEIGHT))
				x += fieldWidth + between
				self.tensionLabel.setFrameOrigin_(NSMakePoint(x, y + 2.0))
				x += tensionWidth
				self.tensionField.setFrame_(NSMakeRect(x, y, fieldWidth, PALETTE_FIELD_HEIGHT))

			y += PALETTE_FIELD_HEIGHT + PALETTE_GAP
			actionWidth = min((available - PALETTE_GAP) * 0.5, PALETTE_ACTION_WIDTH)
			placeButton(self.applyButton, left, y, actionWidth)
			placeButton(self.removeButton, left + actionWidth + PALETTE_GAP, y, actionWidth)
			self.setHeight(y + PALETTE_BUTTON_HEIGHT + PALETTE_BOTTOM if self.full else PALETTE_COMPACT)

		@objc.python_method
		def setHeight(self, height):
			if abs(self.heightConstraint.constant() - height) > 0.5:
				self.heightConstraint.setConstant_(height)
				self.dialog.invalidateIntrinsicContentSize()

		def minHeight(self):
			return int(self.heightConstraint.constant())

		def maxHeight(self):
			return int(self.heightConstraint.constant())

		# ---- what it shows ----------------------------------------------------

		@objc.python_method
		def targets(self):
			"""The smart corners this palette works on: none while its window is not the one being edited."""
			plugin = SmartCornersPlugin.sharedInstance
			window = self.dialog.window()
			if plugin is None or window is None:
				return []
			editView = plugin.editView()
			editWindow = editView.window() if editView is not None else None
			if editWindow is None or editWindow.windowNumber() != window.windowNumber():
				return []
			return plugin.paletteTargets(geometry=True)[1]

		@objc.python_method
		def commonText(self, chosen, kind, decimals):
			"""The value all the corners share, as text; empty when they differ."""
			texts = set()
			for item in chosen:
				geometry = item["geometry"]
				value = geometry[kind] if geometry is not None else item[kind]
				texts.add("%g" % round(value, decimals))
			return texts.pop() if len(texts) == 1 else ""

		@objc.python_method
		def refresh(self):
			chosen = self.targets()
			full = bool(chosen)
			if full:
				self.shown = {"radius": self.commonText(chosen, "radius", 1), "tension": self.commonText(chosen, "tension", 2)}
				for field, kind in ((self.radiusField, "radius"), (self.tensionField, "tension")):
					field.setPlaceholderString_("" if self.shown[kind] else "Mixed")
					if field.currentEditor() is None and field.stringValue() != self.shown[kind]:
						field.setStringValue_(self.shown[kind])
			if full != self.full:
				self.full = full
				if not full:
					for field in (self.radiusField, self.tensionField):
						if field.currentEditor() is not None:
							field.abortEditing()
							self.focusCanvas()
				for control in self.detailControls:
					control.setHidden_(not full)
			self.layoutControls()

		# ---- actions ----------------------------------------------------------

		def smartCornerButton_(self, sender):
			plugin = SmartCornersPlugin.sharedInstance
			if plugin is not None:
				plugin.addSmartCorner_(sender)

		def applyButton_(self, sender):
			try:
				plugin = SmartCornersPlugin.sharedInstance
				if plugin is not None:
					plugin.applyPaletteTargets()
			except Exception:
				print(traceback.format_exc())

		def removeButton_(self, sender):
			try:
				plugin = SmartCornersPlugin.sharedInstance
				if plugin is not None:
					plugin.removePaletteTargets()
			except Exception:
				print(traceback.format_exc())

		def radiusChanged_(self, sender):
			self.fieldChanged(sender, "radius")

		def tensionChanged_(self, sender):
			self.fieldChanged(sender, "tension")

		@objc.python_method
		def fieldChanged(self, field, kind):
			"""Return, Tab or leaving the field: take the typed value, then show what was stored (it may have been limited)."""
			try:
				returned = self.returnPressed
				self.returnPressed = False
				text = str(field.stringValue()).strip()
				plugin = SmartCornersPlugin.sharedInstance
				if plugin is not None and self.full and text != self.shown[kind]:
					value = parseNumber(text)
					if value is None:
						if text:
							NSBeep()
					else:
						plugin.changePaletteTargets(kind, value=value)
				self.refresh()
				field.setStringValue_(self.shown[kind])
				if returned:
					# after this action the field selects its text again: the canvas takes the keys right after that
					timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(0.0, self, "focusCanvasTimer:", None, False)
					NSRunLoop.currentRunLoop().addTimer_forMode_(timer, NSRunLoopCommonModes)
			except Exception:
				print(traceback.format_exc())

		def control_textView_doCommandBySelector_(self, control, textView, selector):
			"""Return applies and goes back to the canvas, Escape cancels, the arrows nudge the value."""
			try:
				name = selector.decode() if isinstance(selector, bytes) else str(selector)
				kind = "tension" if sameObject(control, self.tensionField) else "radius"
				if name == "insertNewline:":
					self.returnPressed = True
					return False
				if name == "cancelOperation:":
					control.abortEditing()
					control.setStringValue_(self.shown[kind])
					self.focusCanvas()
					return True
				if name in ("moveUp:", "moveDown:", "moveUpAndModifySelection:", "moveDownAndModifySelection:"):
					self.nudge(control, kind, 1.0 if "Up" in name else -1.0, "Modify" in name)
					return True
			except Exception:
				print(traceback.format_exc())
			return False

		@objc.python_method
		def nudge(self, field, kind, direction, big):
			plugin = SmartCornersPlugin.sharedInstance
			if plugin is None or not self.full:
				return
			if kind == "tension":
				step = TENSION_BIG_STEP if big else TENSION_STEP
			else:
				step = RADIUS_BIG_STEP if big else RADIUS_STEP
			text = str(field.stringValue()).strip()
			if text != self.shown[kind]:
				value = parseNumber(text)
				if value is None:
					NSBeep()
					return
				plugin.changePaletteTargets(kind, value=value + direction * step)
			else:
				# nothing typed: each corner moves from its own value, so a mixed selection stays mixed
				plugin.changePaletteTargets(kind, delta=direction * step)
			field.abortEditing()
			self.refresh()
			if self.full:
				field.setStringValue_(self.shown[kind])
				field.selectText_(None)

		@objc.python_method
		def commitEditing(self):
			for field in (self.radiusField, self.tensionField):
				if field.currentEditor() is not None:
					self.focusCanvas()

		@objc.python_method
		def focusCanvas(self):
			"""Hand the keys back to the canvas (a field that is being edited sends its value on the way)."""
			plugin = SmartCornersPlugin.sharedInstance
			window = self.dialog.window()
			editView = plugin.editView() if plugin is not None else None
			if window is None or editView is None or editView.window() is None:
				return
			if editView.window().windowNumber() == window.windowNumber():
				window.makeFirstResponder_(editView)

		def focusCanvasTimer_(self, timer):
			try:
				if self.radiusField.currentEditor() is not None or self.tensionField.currentEditor() is not None:
					self.focusCanvas()
			except Exception:
				print(traceback.format_exc())

		@objc.python_method
		def __file__(self):
			return __file__
