# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""Collab: the Glyphs side. Where am I, and how the others are drawn.

Written against what Glyphs 3 and Glyphs 4 share: the edit view controller's
graphicView (activeLayer, activePosition, scale) and the drawing callbacks.
"""
from __future__ import division, print_function, unicode_literals

from AppKit import (
	NSApp,
	NSAttributedString,
	NSBezierPath,
	NSColor,
	NSFont,
	NSFontAttributeName,
	NSForegroundColorAttributeName,
	NSMakeRect,
	NSPointInRect,
)
from GlyphsApp import Glyphs

from collab_net import COLORS, MAX_POINTS, MAX_TAB, MAX_TAB_TEXT, NEWLINE

try:
	from GlyphsApp import GSControlLayer
except ImportError:  # then a tab is opened without its line breaks
	GSControlLayer = None

NSRoundLineJoinStyle = 1

# One colour per person, readable on the light and the dark edit view.
PALETTE = (
	(0.86, 0.20, 0.18),  # red
	(0.12, 0.47, 0.90),  # blue
	(0.20, 0.60, 0.26),  # green
	(0.93, 0.46, 0.00),  # orange
	(0.56, 0.14, 0.67),  # purple
	(0.00, 0.59, 0.62),  # teal
	(0.85, 0.11, 0.52),  # magenta
	(0.47, 0.33, 0.28),  # brown
	(0.25, 0.27, 0.75),  # indigo
	(0.50, 0.53, 0.05),  # olive
)
COLOR_NAMES = ("Red", "Blue", "Green", "Orange", "Purple", "Teal", "Magenta", "Brown", "Indigo", "Olive")
assert len(PALETTE) == COLORS == len(COLOR_NAMES)


def color(index, alpha=1.0):
	red, green, blue = PALETTE[index % len(PALETTE)]
	return NSColor.colorWithSRGBRed_green_blue_alpha_(red, green, blue, alpha)


# ---- where am I ---------------------------------------------------------------


def activeEditView(font):
	"""(tab, view) of the edit view in front, or (None, None) in the font view."""
	tab = font.currentTab
	if tab is None:
		return None, None
	return tab, tab.graphicView()


def mousePosition(view):
	"""The mouse in the coordinates of the active layer, or None when it is elsewhere."""
	window = view.window()
	if window is None or not NSApp.isActive() or not window.isMainWindow():
		return None
	point = view.convertPoint_fromView_(window.mouseLocationOutsideOfEventStream(), None)
	if not NSPointInRect(point, view.visibleRect()):
		return None
	return viewToLayer(view, point)


def viewToLayer(view, point):
	"""A point of the edit view in the coordinates of the active layer."""
	scale = view.scale()
	if not scale:
		return None
	origin = view.activePosition()
	return (round((point.x - origin.x) / scale, 1), round((point.y - origin.y) / scale, 1))


def snapshot(view, path):
	"""A picture of the edit view as it is drawn now, for the diagnostic log."""
	rect = view.visibleRect()
	bitmap = view.bitmapImageRepForCachingDisplayInRect_(rect)
	view.cacheDisplayInRect_toBitmapImageRep_(rect, bitmap)
	return bool(bitmap.representationUsingType_properties_(4, None).writeToFile_atomically_(path, True))  # 4 = PNG


def selectionOf(layer):
	"""Selected nodes, anchors and components as points; a box when they are too many."""
	points = []
	for item in layer.selection:
		try:
			position = item.position
			points.append([round(position.x, 1), round(position.y, 1)])
		except Exception:
			continue  # a guide, a hint: no position worth showing
	if len(points) <= MAX_POINTS:
		return points, None
	xs = [point[0] for point in points]
	ys = [point[1] for point in points]
	return [], [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]


def activeLayerOf(font):
	"""(view, layer) being edited in the front window, or (view, None)."""
	tab, view = activeEditView(font)
	if view is None:
		return None, None
	return view, view.activeLayer()


WHICH = " "  # in the name of a glyph of a tab: what follows says which layer ("#2": the third master; else a layer id)


def entryLayer(font, entry, master):
	"""The layer an entry of somebody's tab stands for, in my font: "a" (in their master), "a #2", "a <layer id>".
	None when I do not have the glyph."""
	name, _, which = entry.partition(WHICH)
	glyph = font.glyphForName_(name)
	if glyph is None:
		return None
	layer = None
	if which.startswith("#"):
		try:
			layer = glyph.layers[font.masters[int(which[1:])].id]
		except Exception:
			layer = None
	elif which:
		layer = glyph.layers[which]
	return layer if layer is not None else glyph.layers[master.id]


def tabGlyphs(font, active):
	"""(names, index) of the glyphs in the tab in front, for the others to open the same:
	names of glyphs with NEWLINE for a line break, index of the glyph being edited among them.
	Of a long text only the part around that glyph. None when there is nothing to tell.
	active None: I am typing (the text tool): the index is where the text cursor is."""
	try:
		tab = font.currentTab
		if tab is None:
			return None
		names = []
		first = None
		layers = list(tab.layers)
		main = active.associatedMasterId if active is not None else tabMaster(font)[0]
		masters = [master.id for master in font.masters]
		for layer in layers:
			if GSControlLayer is not None and isinstance(layer, GSControlLayer):
				names.append(NEWLINE)
				continue
			glyph = layer.parent
			if glyph is None:
				names.append(NEWLINE)
				continue
			if first is None and active is not None and layer == active:
				first = len(names)
			# a glyph shown in another master, or in a layer that is not a master: which one, after a space
			lid = layer.layerId
			if lid == main or main is None:
				names.append(str(glyph.name))
			elif lid in masters:
				names.append("%s%s#%d" % (glyph.name, WHICH, masters.index(lid)))
			else:
				names.append("%s%s%s" % (glyph.name, WHICH, lid))
		# the same glyph may be in the text several times: the one where the cursor is, when the tab says so
		index = first
		try:
			cursor = int(tab.layersCursor)
			if active is None:
				if not any(name != NEWLINE for name in names):
					return None  # an empty text
				index = min(max(cursor, 0), len(names) - 1)
			elif 0 <= cursor < len(layers) and layers[cursor] == active:
				index = cursor
		except Exception:
			pass
		if index is None or (len(names) < 2 and active is not None):
			return None  # one glyph alone: the glyph says it all
		if len(names) > MAX_TAB:
			start = min(max(index - MAX_TAB // 2, 0), len(names) - MAX_TAB)
			names = names[start:start + MAX_TAB]
			index -= start
		while sum(len(name) for name in names) > MAX_TAB_TEXT and len(names) > 1:
			# still too much to say: drop from the end that is farther from the glyph
			if index > len(names) - 1 - index:
				names.pop(0)
				index -= 1
			else:
				names.pop()
		return names, index
	except Exception:
		return None
def tabMaster(font):
	"""(id, name) of the master of the text in the tab in front, for when no glyph is being
	edited: that of the glyph nearest to the text cursor."""
	try:
		tab = font.currentTab
		layers = list(tab.layers)
		cursor = int(tab.layersCursor)
		for index in sorted(range(len(layers)), key=lambda index: abs(index - cursor)):
			layer = layers[index]
			if (GSControlLayer is not None and isinstance(layer, GSControlLayer)) or layer.parent is None:
				continue
			master = font.fontMasterForId_(layer.associatedMasterId)
			if master is not None:
				return str(master.id), str(master.name)
	except Exception:
		pass
	return None, None


def localPlace(name):
	"""My state without cursor and selection, plus the view and layer it came from."""
	state = {"name": name, "where": "away"}
	font = Glyphs.font
	if font is None:
		return state, None, None
	state["font"] = font.familyName
	view, layer = activeLayerOf(font)
	if view is None:
		state["where"] = "font"
		return state, None, None
	state["where"] = "edit"
	if layer is None or layer.parent is None:
		return state, view, None
	state["glyph"] = layer.parent.name
	state["lid"] = layer.layerId
	state["lname"] = layer.name
	masterId = layer.associatedMasterId
	state["mid"] = masterId
	master = font.fontMasterForId_(masterId) if masterId else None
	if master is not None:
		state["mname"] = master.name
	return state, view, layer


# ---- how the others are drawn -------------------------------------------------


def sameLayer(peer, layer, masterName):
	"""Is this person in the very layer being drawn (and not in another master of the glyph)?"""
	layerId = layer.layerId
	if peer.lid == layerId:
		return True
	peerOnMaster = peer.lid is not None and peer.lid == peer.mid
	meOnMaster = layerId == layer.associatedMasterId
	return peerOnMaster and meOnMaster and peer.mname is not None and peer.mname == masterName


def peersInLayer(layer, peers, anyFamily=False):
	"""[(peer, same layer?)] for the people who are in the glyph of this layer.
	anyFamily: the peers are known to be in this very font (a session), whatever its name says
	on their side: a guest may have renamed the family in its copy."""
	glyph = layer.parent
	if glyph is None or not peers:
		return []
	font = glyph.parent
	if font is None:
		return []
	family = font.familyName
	name = glyph.name
	found = [peer for peer in peers if peer.where == "edit" and peer.glyph == name and (anyFamily or peer.font == family)]
	if not found:
		return []
	master = font.fontMasterForId_(layer.associatedMasterId)
	masterName = master.name if master is not None else None
	return [(peer, sameLayer(peer, layer, masterName)) for peer in found]


def tagString(text, unit):
	attributes = {
		NSFontAttributeName: NSFont.boldSystemFontOfSize_(10.0 * unit),
		NSForegroundColorAttributeName: NSColor.whiteColor(),
	}
	return NSAttributedString.alloc().initWithString_attributes_(text, attributes)


def drawTag(text, x, y, fill, unit):
	"""A name on a rounded patch; (x, y) is its lower left corner. Returns its width."""
	string = tagString(text, unit)
	size = string.size()
	width = size.width + 10.0 * unit
	height = size.height + 3.0 * unit
	patch = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(x, y, width, height), 4.0 * unit, 4.0 * unit)
	fill.set()
	patch.fill()
	string.drawAtPoint_((x + 5.0 * unit, y + 1.5 * unit))
	return width


def drawCursor(position, fill, hollow, unit):
	"""An arrow with its tip at position. Hollow: somebody in another layer of this glyph."""
	x, y = position
	arrow = NSBezierPath.bezierPath()
	arrow.moveToPoint_((x, y))
	arrow.lineToPoint_((x, y - 16.0 * unit))
	arrow.lineToPoint_((x + 4.4 * unit, y - 11.8 * unit))
	arrow.lineToPoint_((x + 11.4 * unit, y - 11.8 * unit))
	arrow.closePath()
	arrow.setLineJoinStyle_(NSRoundLineJoinStyle)
	if hollow:
		arrow.setLineWidth_(3.5 * unit)
		NSColor.whiteColor().set()
		arrow.stroke()
		arrow.fill()
		arrow.setLineWidth_(1.5 * unit)
		fill.set()
		arrow.stroke()
		return
	arrow.setLineWidth_(2.0 * unit)
	NSColor.whiteColor().set()
	arrow.stroke()
	fill.set()
	arrow.fill()


def drawSelection(peer, unit):
	stroke = color(peer.color)
	soft = color(peer.color, 0.22)
	radius = 5.5 * unit
	for x, y in peer.sel:
		ring = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - radius, y - radius, radius * 2, radius * 2))
		soft.set()
		ring.fill()
		stroke.set()
		ring.setLineWidth_(1.5 * unit)
		ring.stroke()
	if peer.box is not None:
		x, y, width, height = peer.box
		pad = 6.0 * unit
		box = NSBezierPath.bezierPathWithRect_(NSMakeRect(x - pad, y - pad, width + pad * 2, height + pad * 2))
		box.setLineWidth_(1.5 * unit)
		box.setLineDash_count_phase_([4.0 * unit, 3.0 * unit], 2, 0.0)
		stroke.set()
		box.stroke()


def topOf(layer):
	"""Where the name tags of a glyph sit: above the ascender."""
	try:
		master = layer.parent.parent.fontMasterForId_(layer.associatedMasterId)
		return float(master.ascender)
	except Exception:
		return 800.0


def drawTags(layer, entries, unit, now=0.0):
	"""Name tags in a row above the glyph."""
	x = 0.0
	y = topOf(layer) + 14.0 * unit
	for peer, here in entries:
		x += drawTag(tagText(peer, here, now), x, y, color(peer.color), unit) + 4.0 * unit


def tagText(peer, here, now):
	text = peer.name if here or not peer.lname else "%s · %s" % (peer.name, peer.lname)
	if peer.bubble and now < peer.bubbleUntil:
		said = peer.bubble if len(peer.bubble) <= 70 else peer.bubble[:69] + "…"
		text = "%s: %s" % (text, said)
	return text


def drawActive(layer, scale, peers, now=0.0, anyFamily=False):
	"""The glyph being edited: selections, cursors and names of the people in it.
	Returns how many people were drawn."""
	entries = peersInLayer(layer, peers, anyFamily)
	if not entries or not scale:
		return 0
	unit = 1.0 / scale
	away = []
	for peer, here in entries:
		if here:
			drawSelection(peer, unit)
	for peer, here in entries:
		if peer.pos is None:
			away.append((peer, here))
			continue
		fill = color(peer.color)
		spot = getattr(peer, "shown", None) or peer.pos  # through a server the drawn cursor glides after the real one
		drawCursor(spot, fill, not here, unit)
		drawTag(tagText(peer, here, now), spot[0] + 11.0 * unit, spot[1] - 31.0 * unit, fill, unit)
	if away:
		drawTags(layer, away, unit, now)
	return len(entries)


def drawBanner(layer, scale, text, colorIndex):
	"""A line above the glyph: somebody else is editing it, my changes will not stay."""
	if not scale:
		return
	unit = 1.0 / scale
	drawTag(text, 0.0, topOf(layer) + 34.0 * unit, color(colorIndex), unit)


def drawInactive(layer, scale, peers, now=0.0, anyFamily=False):
	"""The other glyphs of the tab: only the names of who is in them."""
	entries = peersInLayer(layer, peers, anyFamily)
	if not entries or not scale:
		return 0
	drawTags(layer, entries, 1.0 / scale, now)
	return len(entries)


# ---- going to somebody --------------------------------------------------------


def centreOn(peer):
	"""Scroll the edit view so that somebody's cursor is in the middle (when I am in their glyph)."""
	font = Glyphs.font
	if font is None or peer.pos is None:
		return False
	tab = font.currentTab
	if tab is None:
		return False
	view = tab.graphicView()
	layer = view.activeLayer()
	if layer is None or layer.parent is None or layer.parent.name != peer.glyph:
		return False
	origin = view.activePosition()
	scale = view.scale()
	port = tab.viewPort
	port.origin.x = origin.x + peer.pos[0] * scale - port.size.width / 2.0
	port.origin.y = origin.y + peer.pos[1] * scale - port.size.height / 2.0
	tab.viewPort = port
	return True


outcome = ""  # what the last goTo did, and why, for the log


def say(text):
	global outcome
	outcome = text


def showFontView(font):
	"""Bring the font view (the first tab of the window) to the front. True when it is."""
	try:
		bar = font.parent.windowController().tabBarControl()
		bar.selectTabItem_(bar.tabItemAtIndex_(0))
		return font.currentTab is None
	except Exception as error:
		say("the font view could not be shown: %r" % (error,))
		return False


def fill(font, layers, reuse):
	"""A tab with these layers: the one I was brought to before (reuse) when it is still in front, so that
	following somebody who types or moves does not open tab after tab; else a new one."""
	if reuse is not None:
		try:
			if font.currentTab is not None and font.currentTab == reuse:
				reuse.layers = layers
				return reuse
		except Exception:
			pass
	return font.newTab(layers)


def goTo(peer, anyFamily=False, reuse=None):
	"""Show the glyph and master somebody is working on. True when it could be done.

	The glyph is opened in a tab of its own, the way a double click in the font
	view does. Moving the text cursor of the current tab to it instead looks the
	same but, in Glyphs 4, leaves the glyph not open for editing: its nodes do
	not answer to the mouse until it is double clicked.
	"""
	say("nothing to go to")
	font = Glyphs.font
	if font is None or not (anyFamily or peer.font == font.familyName):
		return False
	if peer.where == "font":
		if font.currentTab is None:
			say("already in the font view")
			return True
		if showFontView(font):
			say("the font view")
			return True
		return False
	if not peer.glyph:
		return goToText(font, peer, reuse)
	glyph = font.glyphForName_(peer.glyph)
	if glyph is None:
		say("I do not have the glyph %s" % peer.glyph)
		return False
	master = masterOf(font, peer)
	layer = glyph.layers[peer.lid] if peer.lid else None  # the very layer they are in (a layer that is not a master, too)
	if layer is None:
		layer = glyph.layers[master.id]
	if layer is None:
		say("%s has no layer in %s here" % (peer.glyph, master.name))
		return False
	theirs = getattr(peer, "tab", None)
	tab = font.currentTab
	if tab is not None:
		active = tab.graphicView().activeLayer()
		if active is not None and active == layer:
			mine = tabGlyphs(font, active)
			if not theirs or (mine is not None and mine[0] == theirs):
				say("already there")
				return True  # already there, with the same glyphs around
		if theirs and active is not None and sameText(font, tab, theirs, master) and standOn(tab, getattr(peer, "ti", None), peer.glyph):
			say("the cursor moved to %s inside the tab I had (%d glyphs)" % (peer.glyph, len(theirs)))
			return True  # I already had their glyphs in front: they only moved to another of them
	if theirs:
		if openTab(font, peer, theirs, layer, master, reuse):
			say("a tab with their %d glyphs, standing on %s" % (len(theirs), peer.glyph))
			return True
		why = outcome
		done = fill(font, [layer], reuse) is not None
		say("%s alone, because their tab of %d could not be opened: %s" % (peer.glyph, len(theirs), why))
		return done
	done = fill(font, [layer], reuse) is not None
	say("%s alone (they have nothing else in the tab)" % peer.glyph)
	return done


def masterOf(font, peer):
	"""My master that is the one this person is in."""
	for candidate in font.masters:
		if candidate.id == peer.mid:
			return candidate
	for candidate in font.masters:
		if candidate.name == peer.mname:
			return candidate
	return font.selectedFontMaster


def goToText(font, peer, reuse=None):
	"""They are in no glyph: they are typing. The same text, with the cursor where theirs is."""
	names = getattr(peer, "tab", None)
	if not names:
		say("they are in no glyph and in no text")
		return False
	try:
		master = masterOf(font, peer)
		index = getattr(peer, "ti", None) or 0
		tab = font.currentTab
		if tab is not None and sameText(font, tab, names, master):
			tab.layersCursor = index
			say("already in their text (%d glyphs)" % len(names))
			return True
		layers = []
		at = 0
		found = False
		for position, name in enumerate(names):
			if position == index:
				at = len(layers)
			if name == NEWLINE:
				if GSControlLayer is not None:
					layers.append(lineBreak())
				continue
			other = entryLayer(font, name, master)
			if other is not None:
				layers.append(other)
				found = True
		if not found:
			say("I have none of the glyphs of their text")
			return False
		tab = fill(font, layers, reuse)
		if tab is None:
			say("no tab was made")
			return False
		tab.layersCursor = at
		say("a tab with their text (%d glyphs), the cursor at #%d" % (len(names), index))
		return True
	except Exception as error:
		say("their text could not be opened: %r" % (error,))
		return False


def sameText(font, tab, names, master):
	"""Does this tab hold exactly these glyphs, in this master?"""
	try:
		layers = list(tab.layers)
		if len(layers) != len(names):
			return False
		for layer, name in zip(layers, names):
			if GSControlLayer is not None and isinstance(layer, GSControlLayer):
				if name != NEWLINE:
					return False
			elif name == NEWLINE or layer.parent is None:
				return False
			elif WHICH in name:
				wanted = entryLayer(font, name, master)
				if wanted is None or wanted.layerId != layer.layerId:
					return False
			elif layer.parent.name != name or layer.associatedMasterId != master.id:
				return False
		return True
	except Exception:
		return False


def standOn(tab, index, name):
	"""Put the cursor of a tab on one of its glyphs. True when that glyph is then the one being edited."""
	try:
		if index is None:
			return False
		try:
			tab.layersCursor = index
		except Exception:
			tab.textCursor = index
		try:
			tab.textRange = 0
		except Exception:
			pass
		active = tab.graphicView().activeLayer()
		if active is not None and active.parent is not None and active.parent.name == name:
			return True
		say("the cursor was put on #%s and the glyph in front is %s, not %s" % (index, active.parent.name if active is not None and active.parent is not None else None, name))
		return False
	except Exception as error:
		say("the cursor could not be moved: %r" % (error,))
		return False


def lineBreak():
	"""The layer that stands for a line break in the text of a tab."""
	try:
		return GSControlLayer.alloc().initWithChar_(10)
	except Exception:
		# Glyphs 4.1: GSControlLayer.newline() itself fails ("__empty__init__() takes 1 positional argument")
		return GSControlLayer.newline()


def openTab(font, peer, names, layer, master, reuse=None):
	"""Open a tab with the glyphs somebody has in theirs, standing on the glyph they are in.
	False when that could not be done (then that glyph is opened alone, as before)."""
	try:
		layers = []
		at = None
		for index, name in enumerate(names):
			if name == NEWLINE:
				if GSControlLayer is not None:
					layers.append(lineBreak())
				continue
			if index == getattr(peer, "ti", None) and name.partition(WHICH)[0] == peer.glyph:
				at = len(layers)
				layers.append(layer)
				continue
			other = entryLayer(font, name, master)
			if other is not None:
				layers.append(other)  # a glyph I do not have is left out
		if at is None or len(layers) < 2:
			say("their glyph is not where they say (#%s of %d)" % (getattr(peer, "ti", None), len(names)))
			return False
		tab = fill(font, layers, reuse)
		if tab is None:
			say("no tab was made")
			return False
		if not standOn(tab, at, peer.glyph):
			# the cursor did not land on their glyph: better that glyph alone than a tab standing elsewhere
			if tab is not reuse:
				try:
					tab.close()
				except Exception:
					pass
			return False
		return True
	except Exception as error:
		say("%r" % (error,))
		return False
