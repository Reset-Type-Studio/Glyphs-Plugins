# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""Self-test for checking the plug-in in a Glyphs version without a scripting bridge (e.g. Glyphs 4).

Only loaded when Glyphs is started with
	-com.resettype.SmartCorners.selftest /path/to/report.json
It waits for a font, works on a new glyph called "sctest-selftest" in that font
(use a throw-away copy of a font), and writes a JSON report. Never use it on a real font.

The report has two kinds of lines. A check compares a result with what is expected
and counts as a failure when it differs. A line marked "info" only records what this
Glyphs version answers (class names, the tool name...); it fails only if asking raises.
"""
from __future__ import division, print_function, unicode_literals

import json
import sys
import traceback

import AppKit
import objc
from Foundation import NSMakePoint, NSMakeRect
from GlyphsApp import GSGlyph, GSNode, GSPath, Glyphs, LINE

import smartcorners_geometry as geo

GLYPH_NAME = "sctest-selftest"
SHIFT = 1 << 17
CONTROL = 1 << 18
OPTION = 1 << 19


def fill(font, glyph, points=None):
	"""One closed path per master: a rectangle that gets 20 units wider with each master, or ``points(index)``."""
	for index, master in enumerate(font.masters):
		layer = glyph.layers[master.id]
		layer.shapes = []
		path = GSPath()
		corners = points(index) if points is not None else ((100, 0), (500 + index * 20, 0), (500 + index * 20, 600), (100, 600))
		for x, y in corners:
			path.nodes.append(GSNode(NSMakePoint(x, y), LINE))
		path.closed = True
		layer.shapes.append(path)


def prepare():
	"""Build the test glyph (one rectangle per master) and open it in a tab."""
	font = Glyphs.font
	if font.glyphs[GLYPH_NAME] is None:
		font.glyphs.append(GSGlyph(GLYPH_NAME))
	fill(font, font.glyphs[GLYPH_NAME])
	tab = font.newTab("/" + GLYPH_NAME)
	if float(Glyphs.versionNumber) < 4:
		# Glyphs 3 may open the font zoomed in; set a known view one tick before the checks.
		# (Glyphs 4 opens it with the glyph on screen, and its viewPort behaves differently.)
		frameView(tab)
	elif tab.scale * font.upm < 300:
		# Too far out for the dots to be drawn and clicked (the plug-in hides them below 200 pt).
		tab.scale = 0.5


def frameView(tab):
	"""0.5x with the test glyph in the middle of the edit view."""
	tab.scale = 0.5
	origin = tab.selectedLayerOrigin
	port = tab.viewPort
	tab.viewPort = AppKit.NSMakeRect(
		origin.x + 300 * 0.5 - port.size.width / 2, origin.y + 300 * 0.5 - port.size.height / 2,
		port.size.width, port.size.height)


def run(plugin, reportPath):
	results = []
	notes = []

	def record(label, function, informative):
		entry = {"check": label}
		if informative:
			entry["info"] = True
		try:
			value = function()
			if informative:
				entry["ok"] = True
			elif isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], bool):
				entry["ok"], value = value  # (passed, what was found)
			else:
				entry["ok"] = bool(value)
			entry["value"] = repr(value)[:300]
		except Exception:
			entry["ok"] = False
			entry["error"] = traceback.format_exc()[-600:]
		results.append(entry)

	def check(label, function):
		"""Fails unless ``function`` returns something true, or (True, details)."""
		record(label, function, False)

	def note(label, function):
		"""Only records the answer."""
		record(label, function, True)

	font = Glyphs.font
	info = {"glyphsVersion": str(Glyphs.versionNumber), "build": str(Glyphs.buildNumber)}
	module = sys.modules[plugin.__class__.__module__]
	info["pluginVersion"] = str(getattr(module, "PLUGIN_VERSION", "?"))
	dataKey = module.NODE_DATA_KEY
	plugin.notify = notes.append  # messages are collected instead of shown
	try:
		glyph = font.glyphs[GLYPH_NAME]
		layer = font.selectedLayers[0]
		masters = [glyph.layers[master.id] for master in font.masters]

		def reset(points=None):
			fill(font, glyph, points)
			plugin.selectedKeys = set()
			del notes[:]

		def node(index, target=None):
			return (target or layer).paths[0].nodes[index]

		def nodeInfo(index, target=None):
			target = target or layer
			return {"path": target.paths[0], "node": target.paths[0].nodes[index], "pathIndex": 0, "nodeIndex": index}

		def select(*indices):
			layer.clearSelection()
			for index in indices:
				node(index).selected = True

		def selected():
			return len(list(layer.selection))

		def values(target=None):
			"""[(node index, radius, tension)] of the smart corners of a layer."""
			found = []
			for index, candidate in enumerate((target or layer).paths[0].nodes):
				data = plugin.readCornerData(candidate)
				if data is not None:
					found.append((index, round(data[0], 3), round(data[1], 3)))
			return found

		def counts():
			return [len(master.paths[0].nodes) for master in masters]

		def windowPoint(x, y):
			view = plugin.editView()
			origin = font.currentTab.selectedLayerOrigin
			scale = plugin.currentScale()
			return view.convertPoint_toView_(NSMakePoint(origin.x + x * scale, origin.y + y * scale), None)

		def mouseEvent(location, kind, flags=0):
			window = plugin.editView().window()
			return AppKit.NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
				kind, location, flags, 0, window.windowNumber(), None, 0, 1, 1.0)

		def click(location, kind, flags=0):
			"""kind: 1 down, 6 drag, 2 up. Returns what the plug-in hands back to Glyphs (None = taken)."""
			return plugin.handleMouseEvent(mouseEvent(location, kind, flags))

		def key(code, characters="", flags=0):
			window = plugin.editView().window()
			event = AppKit.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
				10, (0, 0), flags, 0, window.windowNumber(), None, characters, characters, False, code)
			return plugin.handleKeyEvent(event)

		def onScreen(x, y):
			return plugin.mouseEventIsInEditView(mouseEvent(windowPoint(x, y), 1))

		def visibleItem():
			"""A smart corner whose dot is on screen and not under the info box."""
			for item in plugin.cornerItems(layer):
				x, y = plugin.dotPosition(item["geometry"], plugin.currentScale())
				if onScreen(x, y):
					return item, (x, y)
			return None, None

		# The outlines are drawn again here: prepare() may have run while the font was still opening,
		# and then some masters stay empty.
		note("paths per master as prepared", lambda: [len(master.paths) for master in masters])
		reset()

		# --- the basics: reading the outline, the data on the node, the scan
		check("layer.paths and node neighbours", lambda: len(layer.paths) == 1 and node(2).prevNode is not None and node(2).nextNode is not None)
		check("corner geometry", lambda: plugin.geometryForNode(layer.paths[0], node(2), 35.0, 1.2)["radius"] == 35.0)
		check("tension 1.0 draws a circle (handle = 0.5523 x radius at 90 degrees)",
			lambda: (abs(geo.arcHandle((35.0, 0.0), (1.0, 0.0), (0.0, 35.0), (0.0, 1.0)) - 19.33) < 0.01, geo.arcHandle((35.0, 0.0), (1.0, 0.0), (0.0, 35.0), (0.0, 1.0))))
		check("node user data write/read, marked with today's formula",
			lambda: plugin.writeCornerData(node(2), 40.0, 1.2) and abs(plugin.readCornerData(node(2))[0] - 40.0) < 1e-6 and plugin.usesCurrentFormula(node(2)))
		check("fast scan finds it", lambda: [(item["pathIndex"], item["nodeIndex"]) for item in plugin.cornerItems(layer)] == [(0, 2)])
		check("clear", lambda: plugin.clearCornerData(node(2)) and plugin.cornerItems(layer) == [])

		# --- adding
		def addOne():
			select(2)
			plugin.createCorners(layer, plugin.selectedCornerInfos(layer) or [nodeInfo(2)])
			return all(values(master) == [(2, 35.0, 1.2)] for master in masters), [values(master) for master in masters]
		check("add on every master", addOne)
		check("adding selects the new blue dot and lets go of the node", lambda: (len(plugin.selectedKeys) == 1 and selected() == 0, (len(plugin.selectedKeys), selected())))
		check("undo name", lambda: (plugin.undoManager(layer).undoActionName() == "Add Smart Corner", plugin.undoManager(layer).undoActionName()))
		check("target layers = all masters", lambda: len(plugin.targetLayers(layer)) == len(font.masters))

		# --- keys
		check("arrow up: radius + 1, key taken", lambda: (key(126) is None and values() == [(2, 36.0, 1.2)], values()))
		check("shift + arrow right: tension + 0.5, key taken", lambda: (key(124, "", SHIFT) is None and values() == [(2, 36.0, 1.7)], values()))
		check("Space is left to Glyphs", lambda: key(49, " ") is not None)

		def mixedSelection():
			select(1)  # a node without smart corner, next to the selected dot
			passed = key(126) is not None
			return passed and values() == [(2, 36.0, 1.7)] and not plugin.selectedKeys, (passed, values(), len(plugin.selectedKeys))
		check("a dot plus another node selected: the arrow is Glyphs', the dot is let go", mixedSelection)

		def deleteKey():
			select(2)
			taken = key(51, "\x7f") is None
			return taken and all(values(master) == [] for master in masters), (taken, [values(master) for master in masters])
		check("Delete with only the corner node selected removes the smart corner everywhere", deleteKey)

		# --- right-click menu
		def menuFor(index):
			menu = AppKit.NSMenu.alloc().init()
			plugin.addMenuItemsForEvent_controller_toMenu_(mouseEvent(windowPoint(node(index).x, node(index).y), 1), None, menu)
			return [str(menu.itemAtIndex_(position).title()) for position in range(menu.numberOfItems())]

		def visibleNode():
			for index in range(len(layer.paths[0].nodes)):
				if onScreen(node(index).x, node(index).y):
					return index
			return None

		def contextMenu():
			index = visibleNode()
			if index is None:
				return False, "no node on screen"
			titles = menuFor(index)
			if titles[:1] != ["RST Smart Corner"]:
				return False, titles
			plugin.addSmartCornerFromContextMenu_(None)
			return all(values(master) == [(index, 35.0, 1.2)] for master in masters), [values(master) for master in masters]
		check("right-click on a sharp corner offers RST Smart Corner, and it adds it", contextMenu)
		check("no right-click item on a corner that already has one", lambda: (menuFor(values()[0][0]) == [], menuFor(values()[0][0])))

		def penTool():
			reset()
			index = visibleNode()
			before = font.tool
			font.tool = "DrawTool"
			try:
				if font.tool == before:
					return True, "this Glyphs did not switch tool: not checked"
				return menuFor(index) == [], menuFor(index)
			finally:
				font.tool = before
		check("pen tool: no right-click item", penTool)

		# --- mouse
		def dotClick():
			reset()
			plugin.createCorners(layer, [nodeInfo(index) for index in range(4)])
			plugin.selectedKeys = set()
			select(0, 1)
			item, dot = visibleItem()
			if item is None:
				return False, "no dot on screen"
			down = click(windowPoint(*dot), 1)
			click(windowPoint(*dot), 2)
			return down is None and plugin.selectedKeys == set([item["key"]]) and selected() == 0, (down is None, len(plugin.selectedKeys), selected())
		check("click on a blue dot selects it and lets go of the nodes", dotClick)

		def dotDrag():
			item, dot = visibleItem()
			if item is None:
				return False, "no dot on screen"
			scale = plugin.currentScale()
			inward = item["geometry"]["bisector"]
			click(windowPoint(*dot), 1)
			for step in range(1, 6):
				click(windowPoint(dot[0] + inward[0] * step * 2.3 / scale, dot[1] + inward[1] * step * 2.3 / scale), 6)
			click(windowPoint(dot[0] + inward[0] * 11.5 / scale, dot[1] + inward[1] * 11.5 / scale), 2)
			radius = plugin.readCornerData(item["node"])[0]
			limit = plugin.maxRadiusForNode(item["path"], item["node"])
			# a drag stops on whole units; only the limit of the side can be a fraction
			return radius > 35.0 and (radius == round(radius) or radius == limit), (radius, limit)
		check("dragging a dot changes the radius, in whole units", dotDrag)
		check("undo name after the drag", lambda: (plugin.undoManager(layer).undoActionName() == "Change Smart Corner", plugin.undoManager(layer).undoActionName()))

		def controlClick():
			plugin.selectedKeys = set()
			item, dot = visibleItem()
			if item is None:
				return False, "no dot on screen"
			passed = click(windowPoint(*dot), 1, CONTROL) is not None
			click(windowPoint(*dot), 2, CONTROL)
			return passed and not plugin.selectedKeys, (passed, len(plugin.selectedKeys))
		check("Control-click on a dot is Glyphs' (its menu), nothing selected", controlClick)

		def band(flags):
			"""Drag a rectangle across a dot, from one side of the corner to the other (both ends off the outline)."""
			plugin.changeValues(layer, plugin.cornerItems(layer), radius=35.0)  # the drag above left a large one
			plugin.selectedKeys = set()
			scale = plugin.currentScale()
			item = start = end = None
			# A corner whose dot and both ends of the drag are on screen: zoomed in, a corner can sit at the edge of the view.
			for candidate in plugin.cornerItems(layer):
				dot = plugin.dotPosition(candidate["geometry"], scale)
				inward = candidate["geometry"]["bisector"]
				across = (-inward[1], inward[0])
				reach = 45.0 / scale
				start = (dot[0] + across[0] * reach - inward[0] * 6.0 / scale, dot[1] + across[1] * reach - inward[1] * 6.0 / scale)
				end = (dot[0] - across[0] * reach + inward[0] * 6.0 / scale, dot[1] - across[1] * reach + inward[1] * 6.0 / scale)
				if onScreen(*dot) and onScreen(*start) and onScreen(*end):
					item = candidate
					break
			if item is None:
				return None
			answers = [click(windowPoint(*start), 1, flags)]
			for step in range(1, 6):
				answers.append(click(windowPoint(start[0] + (end[0] - start[0]) * step / 5.0, start[1] + (end[1] - start[1]) * step / 5.0), 6, flags))
			answers.append(click(windowPoint(*end), 2, flags))
			return item, answers

		def plainBand():
			result = band(0)
			if result is None:
				return False, "no corner with room around its dot on screen"
			return result[1][0] is not None and not plugin.selectedKeys, (result[1][0] is not None, len(plugin.selectedKeys))
		check("plain rectangle: Glyphs' own selection, no blue dots", plainBand)

		def optionBand():
			result = band(OPTION)
			if result is None:
				return False, "no corner with room around its dot on screen"
			item, answers = result
			return all(answer is None for answer in answers) and item["key"] in plugin.selectedKeys, ([answer is None for answer in answers], len(plugin.selectedKeys))
		check("Option + rectangle selects the blue dots, and Glyphs does not see it", optionBand)

		def labelClick():
			item, _dot = visibleItem()
			if item is None:
				return {"ok": False, "why": "no dot on screen"}
			label = plugin.labelInfo(item, plugin.currentScale(), "radius")
			click(windowPoint(*label["center"]), 1)
			field = plugin.inlineField
			if field is None:
				return {"ok": False, "why": "no field"}
			size = field.bounds().size
			centre = field.convertPoint_toView_(NSMakePoint(size.width / 2, size.height / 2), None)
			hit = field.window().contentView().hitTest_(centre)
			details = {
				"ok": hit is not None and plugin.isInside(hit, field),
				"container": field.superview().className(),
				"hit": hit.className() if hit is not None else None,
				"hitParent": hit.superview().className() if hit is not None and hit.superview() is not None else None,
				"fieldFrameInWindow": str(field.convertRect_toView_(field.bounds(), None)),
			}
			plugin.closeInlineEditor(False)
			return details
		check("click on a label opens a field that can be clicked into", lambda: labelClick()["ok"])
		check("first responder after closing the field", lambda: plugin.editView().window().firstResponder().className() == plugin.editView().className())
		note("label field details", lambda: str(labelClick()))

		def labelOffOutline():
			item, _dot = visibleItem()
			if item is None:
				return False, "no dot on screen"
			scale = plugin.currentScale()
			found = {}
			for kind in ("radius", "tension"):
				centre = plugin.labelInfo(item, scale, kind)["center"]
				found[kind] = plugin.outlineNear(layer, centre, 4.0 / scale)
			return not any(found.values()), found
		check("the labels are not on the outline", labelOffOutline)

		def fieldFollowsZoom():
			item, _dot = visibleItem()
			if item is None:
				return False, "no dot on screen"
			tab = font.currentTab
			scale = plugin.currentScale()
			click(windowPoint(*plugin.labelInfo(item, scale, "radius")["center"]), 1)
			if plugin.inlineField is None:
				return False, "no field"
			try:
				tab.scale = scale * 1.25
				if abs(plugin.currentScale() - scale) < 1e-6:
					return True, "this Glyphs did not zoom from a script: not checked"
				plugin.followInlineField()
				noticed = plugin.pendingFieldMove is True
				plugin.moveInlineField_(None)
				if plugin.inlineField is None:
					return False, "the field was closed"
				current = [candidate for candidate in plugin.cornerItems(layer) if candidate["key"] == item["key"]][0]
				expected, _container = plugin.inlineFieldFrame(plugin.labelInfo(current, plugin.currentScale(), "radius"))
				frame = plugin.inlineField.frame()
				return noticed and abs(frame.origin.x - expected.origin.x) < 0.5 and abs(frame.origin.y - expected.origin.y) < 0.5, (noticed, str(frame.origin), str(expected.origin))
			finally:
				plugin.closeInlineEditor(False)
				tab.scale = scale
		check("an open field follows its label when the view zooms", fieldFollowsZoom)

		# --- black preview (Space): the corners are drawn rounded, the layer is not touched
		def blackPreview():
			reset()
			plugin.createCorners(layer, [nodeInfo(1), nodeInfo(2)])
			before = [objc.pyobjc_id(candidate) for candidate in layer.paths[0].nodes]
			bitmap = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
				None, 800, 800, 8, 4, True, False, "NSCalibratedRGBColorSpace", 0, 0)
			context = AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(bitmap)
			AppKit.NSGraphicsContext.saveGraphicsState()
			AppKit.NSGraphicsContext.setCurrentContext_(context)
			try:
				AppKit.NSColor.whiteColor().set()
				AppKit.NSBezierPath.fillRect_(NSMakeRect(0, 0, 800, 800))
				transform = AppKit.NSAffineTransform.transform()
				transform.translateXBy_yBy_(50, 50)
				transform.concat()
				AppKit.NSColor.blackColor().set()
				layer.completeBezierPath.fill()
				plugin.drawForeground(layer, {"Scale": 1.0, "Black": True})
				context.flushGraphics()
			finally:
				AppKit.NSGraphicsContext.restoreGraphicsState()

			def ink(x, y):
				return bitmap.colorAtX_y_(int(x + 50), int(800 - (y + 50))).brightnessComponent() < 0.5
			right = node(1).x
			found = {
				"tips are background": not ink(right - 4, 596) and not ink(right - 4, 4),
				"inside the arcs is ink": ink(right - 20, 585) and ink(right - 20, 15),
				"a corner without smart corner stays sharp": ink(103, 597),
				"same node objects": before == [objc.pyobjc_id(candidate) for candidate in layer.paths[0].nodes],
			}
			return all(found.values()), found
		check("black preview shows the corners rounded and leaves the layer alone", blackPreview)

		# --- building
		def applyAll():
			built = plugin.applyCorners(layer, plugin.cornerItems(layer))
			return counts() == [10] * len(masters) and all(values(master) == [] for master in masters), (built, counts())
		check("apply on every master (two corners: 4 -> 10 nodes)", applyAll)

		# --- a backup layer is edited on its own
		def backupLayer():
			reset()
			backup = layer.copy()
			backup.name = "selftest backup"
			backup.associatedMasterId = layer.associatedMasterId
			glyph.layers.append(backup)
			backup = [candidate for candidate in glyph.layers if candidate.name == "selftest backup"][0]
			try:
				targets = [str(candidate.name) for candidate in plugin.targetLayers(backup)]
				plugin.createCorners(backup, [nodeInfo(1, backup)])
				plugin.applyCorners(backup, plugin.cornerItems(backup))
				ok = targets == ["selftest backup"] and counts() == [4] * len(masters) and all(values(master) == [] for master in masters) and len(backup.paths[0].nodes) == 7
				return ok, (targets, counts(), len(backup.paths[0].nodes))
			finally:
				glyph.removeLayerForId_(backup.layerId)
		check("backup layer: adding and applying there leaves the masters alone", backupLayer)

		# --- a master whose outline does not match is left out, and named
		def skippedMaster():
			reset()
			others = [master for master in masters if objc.pyobjc_id(master) != objc.pyobjc_id(layer)]
			if not others:
				return True, "one master only: not checked"
			odd = others[-1]
			odd.paths[0].nodes.append(GSNode(NSMakePoint(50, 300), LINE))
			plugin.createCorners(layer, [nodeInfo(2)])
			named = [message for message in notes if "not changed" in message and str(odd.name) in message]
			return len(named) == 1 and values(odd) == [] and values() == [(2, 35.0, 1.2)], (list(notes), values(odd), values())
		check("a master that does not match is left out and named in a message", skippedMaster)

		# --- data saved by 1.12 or earlier keeps its curve
		def oldTension():
			reset()
			node(2).setUserData_forKey_({"radius": 35.0, "tension": 1.2}, dataKey)
			unmarked = not plugin.usesCurrentFormula(node(2))
			plugin.cornerItems(layer)  # what every redraw does
			return unmarked and plugin.usesCurrentFormula(node(2)) and values() == [(2, 35.0, 1.2)], (unmarked, values())
		check("a tension saved by 1.12 is converted on sight (at 90 degrees it stays 1.2)", oldTension)

		def oldTensionWide():
			reset(lambda index: ((100, 0), (500, 0), (500, 600), (300, 520), (100, 600)))
			corner = node(3)  # about 136 degrees
			corner.setUserData_forKey_({"radius": 35.0, "tension": 0.6}, dataKey)
			geometry = [item for item in plugin.cornerItems(layer) if item["nodeIndex"] == 3][0]["geometry"]
			tension = plugin.readCornerData(corner)[1]
			away = geometry["incoming"]["away"], geometry["outgoing"]["away"]
			# the handle 1.12 drew for tension 0.6, against the one drawn now
			old = min(geo.legacyHandle(away[0], away[1], 35.0) * 0.6, geo.handleLimit(geometry["start"], away[0], geometry["end"], away[1]))
			ok = plugin.usesCurrentFormula(corner) and abs(tension - 0.6) > 0.01 and abs(geometry["handle"] - old) < 0.02
			return ok, (tension, geometry["handle"], old)
		check("on a wide corner the tension number changes and the curve does not", oldTensionWide)

		# --- zoomed out, only the arcs: no dots, guides or numbers, and no click is taken
		def zoomedOut():
			reset()
			plugin.createCorners(layer, [nodeInfo(index) for index in range(4)])
			item, dot = visibleItem()
			if item is None:
				return False, "no dot on screen"
			tab = font.currentTab
			before = tab.scale
			limit = module.MIN_HANDLES_PT / float(font.upm)
			edges = (plugin.handlesShow(limit), plugin.handlesShow(limit * 0.98))
			try:
				tab.scale = limit * 0.5
				far = plugin.cornerItems(layer)[0]
				farDot = plugin.dotPosition(far["geometry"], plugin.currentScale())
				shown = plugin.handlesShow(plugin.currentScale())
				passed = click(windowPoint(*farDot), 1) is not None
				click(windowPoint(*farDot), 2)
				kept = len(plugin.selectedKeys)
			finally:
				tab.scale = before
			return edges == (True, False) and not shown and passed and kept == 0, (edges, shown, passed, kept)
		check("below 200 pt of zoom the dots are not there: a click where one would be is Glyphs'", zoomedOut)

		# --- the rest: things this Glyphs has to offer
		check("palette class is loaded", lambda: objc.lookUpClass("SmartCornersPalette") is not None)

		def pathMenu():
			import GlyphsApp
			titles = [str(item.title()) for item in Glyphs.menu[GlyphsApp.PATH_MENU].submenu().itemArray()]
			ours = [title for title in titles if title.startswith("RST ") and "Smart Corner" in title]
			return ours == ["RST Smart Corner"], ours
		check("Path menu has RST Smart Corner and nothing else of this plug-in", pathMenu)

		# --- the palette: the button under the title, and radius, tension, Apply and Remove while corners are selected
		def palette():
			number = plugin.editView().window().windowNumber()
			for candidate in module.PALETTES:
				window = candidate.dialog.window()
				if window is not None and window.windowNumber() == number:
					return candidate
			return None

		def pane(shown):
			"""The part of the sidebar that holds the palette and its title."""
			branch = shown.dialog
			ancestor = branch.superview()
			for _level in range(4):
				if ancestor is None:
					break
				if shown.findTitle(ancestor, branch, 3) is not None:
					return ancestor
				branch = ancestor
				ancestor = ancestor.superview()
			return shown.dialog

		def capture(name):
			"""A picture of the palette next to the report, to look at."""
			view = pane(palette())
			view.window().layoutIfNeeded()
			view.window().displayIfNeeded()
			bitmap = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
			view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), bitmap)
			path = "%s %s.png" % (reportPath.rsplit(".", 1)[0], name)
			bitmap.representationUsingType_properties_(4, None).writeToFile_atomically_(path, True)
			return path

		def state():
			shown = palette()
			return {
				"full": shown.full,
				"hidden": [bool(control.isHidden()) for control in shown.detailControls],
				"height": shown.heightConstraint.constant(),
				"fields": (str(shown.radiusField.stringValue()), str(shown.tensionField.stringValue())),
			}

		def typeIn(field, text, action):
			field.setStringValue_(text)
			action(field)

		check("palette is in the sidebar of the font window", lambda: palette() is not None)

		def paletteAlone():
			reset()
			layer.clearSelection()
			plugin.refreshPalettes()
			found = state()
			return not found["full"] and all(found["hidden"]) and found["height"] == module.PALETTE_COMPACT, found
		check("palette: nothing selected, only the Smart Corner button", paletteAlone)

		def paletteUnderTitle():
			shown = palette()
			left = shown.titleLeft()
			button = shown.smartCornerButton
			edge = button.frame().origin.x + button.alignmentRectInsets().left
			return left is not None and abs(edge - left) < 0.6, (left, edge, button.frame().origin.y)
		check("palette: the button starts where the title's text starts", paletteUnderTitle)
		note("palette picture, button alone", lambda: capture("palette alone"))

		def paletteAdd():
			reset()
			select(1, 2)
			palette().smartCornerButton.performClick_(None)
			found = state()
			ok = found["full"] and not any(found["hidden"]) and found["height"] > module.PALETTE_COMPACT and found["fields"] == ("35", "1.2")
			return ok and len(plugin.selectedKeys) == 2 and all(len(values(master)) == 2 for master in masters), (found, values())
		check("palette: the button adds the corners and the fields and buttons appear", paletteAdd)
		note("palette picture, with corners selected", lambda: capture("palette full"))
		note("palette sizes", lambda: (palette().dialog.frame().size.width, palette().titleLeft(), palette().radiusField.frame().size.width))

		def paletteRadius():
			shown = palette()
			typeIn(shown.radiusField, "50", shown.radiusChanged_)
			others = [master for master in masters if objc.pyobjc_id(master) != objc.pyobjc_id(layer)]
			ok = values() == [(1, 50.0, 1.2), (2, 50.0, 1.2)] and all(values(master) == [(1, 35.0, 1.2), (2, 35.0, 1.2)] for master in others)
			return ok and state()["fields"][0] == "50" and plugin.undoManager(layer).undoActionName() == "Change Smart Corner", (values(), state())
		check("palette: a typed radius changes the selected corners on this master only", paletteRadius)

		def paletteTension():
			shown = palette()
			typeIn(shown.tensionField, "0,8", shown.tensionChanged_)
			return values() == [(1, 50.0, 0.8), (2, 50.0, 0.8)] and state()["fields"] == ("50", "0.8"), (values(), state())
		check("palette: a typed tension, with a comma", paletteTension)

		def paletteLimit():
			shown = palette()
			typeIn(shown.radiusField, "5000", shown.radiusChanged_)
			stored = [radius for _index, radius, _tension in values()]
			return max(stored) < 600 and state()["fields"][0] == "%g" % round(stored[0], 1), (values(), state())
		check("palette: a radius that does not fit is limited, and the field shows what was stored", paletteLimit)

		def paletteNotANumber():
			shown = palette()
			before = values()
			beep = module.NSBeep
			module.NSBeep = lambda: None
			try:
				typeIn(shown.tensionField, "abc", shown.tensionChanged_)
			finally:
				module.NSBeep = beep
			return values() == before and state()["fields"][1] == "0.8", (values(), state())
		check("palette: text that is not a number changes nothing", paletteNotANumber)

		def paletteMixed():
			shown = palette()
			both = set(plugin.selectedKeys)
			plugin.selectedKeys = set([objc.pyobjc_id(node(1))])
			plugin.refreshPalettes()
			typeIn(shown.radiusField, "20", shown.radiusChanged_)
			typeIn(shown.tensionField, "1.2", shown.tensionChanged_)
			plugin.selectedKeys = both
			plugin.refreshPalettes()
			typeIn(shown.radiusField, "60", shown.radiusChanged_)
			plugin.selectedKeys = set([objc.pyobjc_id(node(1))])
			plugin.refreshPalettes()
			typeIn(shown.radiusField, "20", shown.radiusChanged_)
			plugin.selectedKeys = both
			plugin.refreshPalettes()
			found = state()
			ok = found["fields"] == ("", "") and str(shown.radiusField.placeholderString()) == "Mixed"
			return ok and values() == [(1, 20.0, 1.2), (2, 60.0, 0.8)], (found, values())
		check("palette: corners with different values leave the fields empty (Mixed)", paletteMixed)

		def paletteArrows():
			shown = palette()
			handledUp = shown.control_textView_doCommandBySelector_(shown.radiusField, None, b"moveUp:")
			handledDown = shown.control_textView_doCommandBySelector_(shown.tensionField, None, b"moveDownAndModifySelection:")
			ok = handledUp and handledDown and values() == [(1, 21.0, 0.7), (2, 61.0, 0.3)]
			return ok, (handledUp, handledDown, values())
		check("palette: arrows in a field nudge each corner from its own value", paletteArrows)

		def paletteApply():
			shown = palette()
			shown.applyButton.performClick_(None)
			found = state()
			return counts() == [10] * len(masters) and not found["full"] and found["height"] == module.PALETTE_COMPACT, (counts(), found)
		check("palette: Apply builds the corners on every master and the palette folds", paletteApply)

		def paletteRemove():
			reset()
			select(1, 2)
			shown = palette()
			shown.smartCornerButton.performClick_(None)
			shown.removeButton.performClick_(None)
			found = state()
			return all(values(master) == [] for master in masters) and counts() == [4] * len(masters) and not found["full"], ([values(master) for master in masters], found)
		check("palette: Remove forgets the corners on every master and keeps the nodes", paletteRemove)

		def paletteSelectedNodes():
			reset()
			plugin.createCorners(layer, [nodeInfo(2)])
			plugin.selectedKeys = set()
			select(2)
			plugin.refreshPalettes()
			withNode = state()
			layer.clearSelection()
			plugin.refreshPalettes()
			return withNode["full"] and withNode["fields"] == ("35", "1.2") and not state()["full"], (withNode, state())
		check("palette: it also shows the smart corner of a selected node", paletteSelectedNodes)
		check("selected layer origin", lambda: font.currentTab.selectedLayerOrigin is not None)
		check("canvas colours", lambda: plugin.editView().canvasColor() is not None and plugin.editView().foregroundColor() is not None)
		check("undo manager", lambda: plugin.undoManager(layer) is not None)
		note("undo manager class", lambda: plugin.undoManager(layer).className())
		note("tool name", lambda: Glyphs.font.tool)
		note("edit view", lambda: plugin.editView().className())
		note("scale", lambda: plugin.currentScale())
		note("scroll views that catch canvas clicks", lambda: [document.className() for _parent, document in plugin.canvasScrollViews(plugin.editView())])
		note("views next to the edit view", lambda: [subview.className() for subview in plugin.editView().superview().subviews()])

		def ancestors():
			view = plugin.editView().superview()
			chain = []
			while view is not None:
				chain.append(view.className())
				view = view.superview()
			return chain
		note("edit view ancestors", ancestors)

		def canvasClick():
			view = plugin.editView()
			visible = view.visibleRect()
			centre = NSMakePoint(visible.origin.x + visible.size.width / 2, visible.origin.y + visible.size.height / 2)
			location = view.convertPoint_toView_(centre, None)
			hit = view.window().contentView().hitTest_(location)
			chain = []
			while hit is not None and len(chain) < 6:
				chain.append(hit.className())
				hit = hit.superview()
			return {"accepted": plugin.mouseEventIsInEditView(mouseEvent(location, 1)), "hit": chain}
		note("what a click in the middle of the canvas hits", lambda: canvasClick()["hit"])
		check("click in the middle of the canvas is accepted", lambda: canvasClick()["accepted"])
		note("first responder", lambda: plugin.editView().window().firstResponder().className())
	except Exception:
		results.append({"check": "setup", "ok": False, "error": traceback.format_exc()[-800:]})
	finally:
		try:
			del plugin.notify
		except Exception:
			pass
	info["checks"] = len([result for result in results if not result.get("info")])
	info["infoLines"] = len([result for result in results if result.get("info")])
	info["failures"] = len([result for result in results if not result["ok"]])
	info["results"] = results
	with open(reportPath, "w") as handle:
		json.dump(info, handle, indent=1)
