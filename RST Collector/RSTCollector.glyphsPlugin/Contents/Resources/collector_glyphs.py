# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""RST Collector: everything that is read from Glyphs. Nothing here writes to a font."""
from __future__ import division, print_function, unicode_literals

import ctypes
import os
import time

from AppKit import NSApp
from CoreFoundation import CFPropertyListCreateDeepCopy
from Foundation import NSDate, NSDictionary
from GlyphsApp import Glyphs

from collector_core import workKey

BASELINE_CHUNK = 50  # glyphs classified per tick after a font is opened (about 10 ms with six masters)
SHAPE_PATH = 2  # GSShapeTypePath, the same in Glyphs 3 and 4
AUTO_KERNING = 10  # more pairs than this changing at once is a script, a plug-in or an import
SAME_MOMENT = 0.05  # seconds of slack when asking "did this layer change since the last look?"
SETTLING = 5.0  # seconds a new glyph may keep changing by itself (Glyphs fills in its info)
MAIN_MENUS = ("Glyphs", "File", "Edit", "Glyph", "Path", "Filter", "View", "Script", "Window", "Help")
CASES = {1: "upper", 2: "lower", 3: "smallcaps", 4: "minor"}


def method(obj, name, *args):
	"""Call the Objective-C method itself. The Python wrapper of Glyphs turns some
	methods into properties, and not the same ones in Glyphs 3 and Glyphs 4."""
	return getattr(obj.pyobjc_instanceMethods, name)(*args)


def text(value):
	return None if value is None else str(value)


# ---- is anybody there? ------------------------------------------------------

_secondsSinceInput = None


def idleSeconds():
	"""Seconds since the last mouse or keyboard event on this Mac."""
	global _secondsSinceInput
	if _secondsSinceInput is None:
		library = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
		function = library.CGEventSourceSecondsSinceLastEventType
		function.restype = ctypes.c_double
		function.argtypes = [ctypes.c_int32, ctypes.c_uint32]
		_secondsSinceInput = function
	# 0: all the input of the login session; 0xFFFFFFFF: any kind of event
	return _secondsSinceInput(0, 0xFFFFFFFF)


# ---- where is the person? ---------------------------------------------------

def fontNames(font):
	"""(family name, file name) of a font."""
	fileName = None
	try:
		path = font.filepath
		if path:
			fileName = os.path.basename(str(path))
	except Exception:
		pass
	return text(font.familyName) or "Untitled", fileName or "Untitled"


def layerLabel(font, layer):
	"""(master name, layer name or None). The layer name is only given for layers
	that are not the master's own: backups, intermediate and alternate layers."""
	master = method(font, "fontMasterForId_", method(layer, "associatedMasterId"))
	masterName = text(master.name) if master is not None else None
	if method(layer, "isMasterLayer"):
		return masterName, None
	return masterName, text(method(layer, "name")) or "?"


def labelText(font, layer):
	masterName, layerName = layerLabel(font, layer)
	if layerName is None:
		return masterName or "?"
	return "%s / %s" % (masterName or "?", layerName)


def outlineSize(layer):
	"""(nodes, contours) of the outlines of a layer, components left out."""
	nodes = contours = 0
	for shape in method(layer, "shapes") or ():
		if method(shape, "shapeType") == SHAPE_PATH:
			nodes += int(method(shape, "countOfNodes"))
			contours += 1
	return nodes, contours


def glyphKind(font, glyph):
	"""(kind, number of layers, recipe, automatic, nodes, contours, all nodes), looking
	at the master layers. kind: "composite" (components only: nothing to draw), "outline",
	"mixed" or "empty". recipe: the names of the components of each master. automatic:
	every component is placed by Glyphs (automatic alignment), so the glyph follows its
	parts by itself. nodes and contours: per master, the average of the masters that
	have outlines. all nodes: the nodes of every master layer added up."""
	paths = components = False
	automatic = True
	recipe = []
	nodeTotal = contourTotal = drawn = 0
	for master in font.masters:
		layer = method(glyph, "layerForId_", master.id)
		if layer is None:
			continue
		if method(layer, "countOfPaths"):
			paths = True
			nodes, contours = outlineSize(layer)
			nodeTotal += nodes
			contourTotal += contours
			drawn += 1
		if method(layer, "countOfComponents"):
			components = True
			recipe.append(",".join(str(name) for name in method(layer, "componentNames")))
			if not method(layer, "isAligned"):
				automatic = False
		else:
			recipe.append("")
	if paths:
		kind = "mixed" if components else "outline"
	else:
		kind = "composite" if components else "empty"
	nodes = int(round(nodeTotal / drawn)) if drawn else 0
	contours = int(round(contourTotal / drawn)) if drawn else 0
	return kind, int(method(glyph, "countOfLayers")), ";".join(recipe), automatic and kind == "composite", nodes, contours, nodeTotal


def windowLabel(window):
	controller = window.windowController()
	if controller is not None:
		return str(controller.className())
	return text(window.title()) or "dialog"


def context(window=None):
	"""(font, layer, key, details): the font in front, the layer being edited if a
	glyph is open, the key under which this moment is counted, and the size of that
	glyph ({"nodes", "contours"} or None). Nothing but Nones when no window of Glyphs
	has the keyboard."""
	window = window or NSApp.keyWindow()
	if window is None:
		return None, None, None, None
	font = Glyphs.font
	if font is None:
		return None, None, workKey(where="other", window=windowLabel(window)), None
	family, fileName = fontNames(font)
	document = font.parent
	mainController = document.windowController() if document is not None else None
	if mainController is None or window.windowController() is not mainController:
		return font, None, workKey(family, fileName, "other", window=windowLabel(window)), None
	tool = None
	try:
		tool = text(font.tool)
	except Exception:
		pass
	tab = font.currentTab
	if tab is None:
		return font, None, workKey(family, fileName, "font"), None
	layer = method(tab, "activeLayer")
	glyph = method(layer, "parent") if layer is not None else None
	if glyph is None:
		# A tab with the text cursor between glyphs, or an empty tab.
		return font, None, workKey(family, fileName, "edit", tool=tool), None
	masterName, layerName = layerLabel(font, layer)
	kindInfo = glyphKind(font, glyph)
	kind = kindInfo[0]
	case = None
	try:
		case = CASES.get(int(method(glyph, "case")))
	except Exception:
		pass
	key = workKey(family, fileName, "edit", text(method(glyph, "name")), masterName, layerName, tool, kind,
		text(method(glyph, "category")), text(method(glyph, "script")), case)
	details = {"nodes": kindInfo[4], "contours": kindInfo[5]} if kindInfo[4] else None
	return font, layer, key, details


def layerWidth(layer):
	try:
		return float(method(layer, "width"))
	except Exception:
		return None


# ---- what changed in a font? ------------------------------------------------

class FontWatch(object):
	"""Remembers one open font well enough to say, each time it is asked, which
	glyphs and layers changed, and which glyphs came, went or were renamed."""

	def __init__(self, font):
		self.font = font
		self.family, self.fileName = fontNames(font)
		self.objects = None  # the glyphs at the last look (kept to tell a rename from a removal)
		self.names = None
		self.stamps = None  # their lastChange dates
		self.lookTime = None  # when the last look was, on the clock the layers use
		self.kinds = {}  # glyph name -> what glyphKind says
		self.todo = None  # glyph names still to classify after opening
		self.written = None  # the last snapshot that went to the log
		self.arrivals = {}  # glyph name -> when it was added, for a few seconds
		self.cost = 0.0  # seconds the last look took
		self.kerning = None  # a frozen copy of the kerning at the last look
		self.kerningCost = 0.0

	def look(self):
		"""Returns None when nothing happened, else a dict with "changed"
		{name: [layers]}, "added" {name: kind}, "removed" [names], "renamed" {old: new}."""
		started = time.monotonic()
		font = self.font
		array = method(font, "glyphs")
		names = array.valueForKey_("name")
		stamps = array.valueForKey_("lastChange")
		now = NSDate.timeIntervalSinceReferenceDate()
		try:
			if self.names is None:
				self.todo = [str(name) for name in names]
				return None
			if names.isEqualToArray_(self.names) and stamps.isEqualToArray_(self.stamps):
				return None
			return self.compare(array, names, stamps)
		finally:
			self.objects = array.copy()
			self.names = names
			self.stamps = stamps
			self.lookTime = now
			self.family, self.fileName = fontNames(font)
			self.cost = time.monotonic() - started

	def compare(self, array, names, stamps):
		font = self.font
		oldNames = [str(name) for name in self.names]
		newNames = [str(name) for name in names]
		oldIndex = dict((name, index) for index, name in enumerate(oldNames))
		added, removed, renamed = {}, [], {}
		if oldNames != newNames:
			newSet = set(newNames)
			for name in oldNames:
				if name in newSet:
					continue
				glyph = self.objects.objectAtIndex_(oldIndex[name])
				newName = text(method(glyph, "name"))
				if method(glyph, "parent") is not None and newName in newSet and newName not in oldIndex:
					renamed[name] = newName  # still in the font, under another name
					if name in self.kinds:
						self.kinds[newName] = self.kinds.pop(name)
				else:
					removed.append(name)
					self.kinds.pop(name, None)
			arrived = set(renamed.values())
			for name in newNames:
				if name not in oldIndex and name not in arrived:
					glyph = method(font, "glyphForName_", name)
					if glyph is not None:
						self.kinds[name] = glyphKind(font, glyph)
						added[name] = self.kinds[name][0]
						self.arrivals[name] = self.lookTime
		before = dict((new, old) for old, new in renamed.items())
		changed = {}
		since = self.lookTime - SAME_MOMENT
		for name in [name for name, when in self.arrivals.items() if self.lookTime - when > SETTLING]:
			del self.arrivals[name]
		for index, name in enumerate(newNames):
			oldPlace = oldIndex.get(before.get(name, name))
			if oldPlace is None:
				continue
			if stamps.objectAtIndex_(index).isEqual_(self.stamps.objectAtIndex_(oldPlace)):
				continue
			glyph = array.objectAtIndex_(index)
			layers = [layer for layer in glyph.layers if method(layer, "lastOperation") > since]
			if not layers and (name in before or name in self.arrivals):
				continue  # only the name changed, or a new glyph settling in
			old = self.kinds.get(name)
			new = self.kinds[name] = glyphKind(font, glyph)
			if layers and new[3] and (old is None or (old[3] and old[2] == new[2])):
				# A composite with the same components as before, all placed by Glyphs:
				# it moved because its parts changed. Nobody worked on it.
				continue
			changed[name] = layers
		if not (changed or added or removed or renamed):
			return None
		return {"changed": changed, "added": added, "removed": removed, "renamed": renamed}

	def lookKerning(self):
		"""None when the kerning is as it was, else {"pairs": {(master, left, right)},
		"added": n, "removed": n}. A frozen copy is compared with the live kerning
		(about 4 ms for 50,000 pairs): the live dictionaries cannot compare themselves."""
		started = time.monotonic()
		try:
			kerning = method(self.font, "kerningLTR")
			if kerning is None:
				kerning = NSDictionary.dictionary()
			if self.kerning is None:
				self.kerning = CFPropertyListCreateDeepCopy(None, kerning, 0)
				return None
			if self.kerning.isEqual_(kerning):
				return None
			old, self.kerning = self.kerning, CFPropertyListCreateDeepCopy(None, kerning, 0)
			return kerningDifference(old, self.kerning)
		finally:
			self.kerningCost = time.monotonic() - started

	def classify(self):
		"""After opening: classify a few more glyphs. Returns True the one time the
		whole font has been seen."""
		if not self.todo:
			return False
		font = self.font
		for name in self.todo[:BASELINE_CHUNK]:
			if name not in self.kinds:
				glyph = method(font, "glyphForName_", name)
				if glyph is not None:
					self.kinds[name] = glyphKind(font, glyph)
		del self.todo[:BASELINE_CHUNK]
		return not self.todo

	def ready(self):
		return self.names is not None and not self.todo

	def snapshot(self):
		"""The size of the font now."""
		font = self.font
		counts = {"outline": 0, "composite": 0, "mixed": 0, "empty": 0}
		layers = nodes = 0
		for entry in self.kinds.values():
			counts[entry[0]] += 1
			layers += entry[1]
			nodes += entry[6]
		pairs = 0
		try:
			kerning = method(font, "kerningLTR")
			for masterId in kerning.allKeys():
				for right in kerning.objectForKey_(masterId).allValues():
					pairs += right.count()
		except Exception:
			pairs = None
		shot = {
			"masters": int(method(font, "countOfFontMasters")),
			"instances": int(method(font, "countOfInstances")),
			"axes": int(method(font, "countOfAxes")),
			"glyphs": len(self.kinds),
		}
		shot.update(counts)
		shot["layers"] = layers
		shot["nodes"] = nodes
		if pairs is not None:
			shot["kerning"] = pairs
		try:
			shot["features"] = int(method(font, "countOfFeatures"))
		except Exception:
			pass
		return shot


def kerningDifference(old, new):
	"""The pairs that differ between two frozen copies of the kerning. Whole masters
	and whole first sides that are equal are skipped without looking inside."""
	pairs = set()
	added = removed = 0
	empty = NSDictionary.dictionary()
	for master in set(old.allKeys()) | set(new.allKeys()):
		before = old.objectForKey_(master) or empty
		after = new.objectForKey_(master) or empty
		if before.isEqual_(after):
			continue
		for left in set(before.allKeys()) | set(after.allKeys()):
			rightsBefore = before.objectForKey_(left) or empty
			rightsAfter = after.objectForKey_(left) or empty
			if rightsBefore.isEqual_(rightsAfter):
				continue
			for right in set(rightsBefore.allKeys()) | set(rightsAfter.allKeys()):
				valueBefore = rightsBefore.objectForKey_(right)
				valueAfter = rightsAfter.objectForKey_(right)
				if valueBefore is not None and valueAfter is not None and valueBefore.isEqual_(valueAfter):
					continue
				if valueBefore is None:
					added += 1
				elif valueAfter is None:
					removed += 1
				pairs.add((str(master), str(left), str(right)))
	return {"pairs": pairs, "added": added, "removed": removed}


# ---- menu commands ----------------------------------------------------------

def menuLabel(item):
	""""Filter > Round Corners" for a menu item that was just used, in English for
	the menu bar titles whatever the language of Glyphs. None for items not worth a line."""
	action = str(item.action() or "")
	if action in ("undo:", "redo:"):
		# Their titles change with what there is to undo ("Undo Move Nodes").
		return "Edit > Undo" if action == "undo:" else "Edit > Redo"
	titles = [text(item.title()) or "?"]
	menu = item.menu()
	mainMenu = NSApp.mainMenu()
	top = None
	while menu is not None:
		parent = menu.supermenu()
		if parent is None:
			break
		index = parent.indexOfItemWithSubmenu_(menu)
		if index < 0:
			break
		if parent is mainMenu:
			top = index
			count = mainMenu.numberOfItems()
			titles.append(MAIN_MENUS[index] if count == len(MAIN_MENUS) else text(parent.itemAtIndex_(index).title()) or "?")
		else:
			titles.append(text(parent.itemAtIndex_(index).title()) or "?")
		menu = parent
	titles.reverse()
	if top is None:
		# A contextual menu or the pop-up of a control.
		if len(titles) == 1 and item.menu() is not None and item.menu().numberOfItems() > 40:
			return None  # long pop-ups: fonts, glyph names, languages
		return "Context > " + " > ".join(titles)
	if titles[0] == "Window" and "makeKeyAndOrderFront" in str(item.action() or ""):
		return "Window > (a window)"  # the list of open windows, without the file names
	if titles[0] == "File" and len(titles) > 2:
		return " > ".join(titles[:2])  # File > Open Recent, without the file names
	return " > ".join(titles)


def scriptButtonLabel(event):
	""""FastScripts > Title" when this mouse click lands on a button of the FastScripts
	palette, else None. Its buttons run a script file without going through the menu."""
	window = event.window()
	if window is None:
		return None
	content = window.contentView()
	if content is None:
		return None
	frame = content.superview() or content  # the view that fills the window: its points are window points
	view = frame.hitTest_(event.locationInWindow())
	if view is None or not view.respondsToSelector_("action"):
		return None
	if "runScriptCallback" not in str(view.action() or ""):
		return None
	if not view.isEnabled():
		return None
	title = text(view.title()) if view.respondsToSelector_("title") else None
	if not title or title == "_":
		path = view.representedObject() if view.respondsToSelector_("representedObject") else None
		title = os.path.splitext(os.path.basename(str(path)))[0] if path else "?"
	return "FastScripts > " + title


def pluginNames():
	"""The plug-ins installed for this copy of Glyphs."""
	names = []
	try:
		from GlyphsApp import GSGlyphsInfo
		folder = os.path.join(str(GSGlyphsInfo.applicationSupportPath()), "Plugins")
		for name in sorted(os.listdir(folder)):
			if not name.startswith(".") and ".glyphs" in name:
				names.append(name)
	except Exception:
		pass
	return names
