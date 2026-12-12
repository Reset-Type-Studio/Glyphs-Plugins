# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""RST Collab: the view that sits in the sidebar.

From the top:
  me            colour (click: pick another, export the log), name (click to change), on/off switch
  mode          how a session is reached: the local network, or a server (with an invitation)
  card          what I am right now: nothing shared (a button to share the font
                in front), HOST of a font, GUEST in somebody's font, on my way in,
                or looking at a window that is not the shared one
  people        the others, with HOST / GUEST next to their name and a button to
                join a host or to let somebody in
  status        a quiet line
  messages      the conversation (it scrolls once it is taller than five lines)
                and the field to write a message

People, card and buttons are drawn by hand; name, switch, conversation and
field are controls laid over the drawing.
"""
from __future__ import division, print_function, unicode_literals

import objc
from AppKit import (
	NSAttributedString,
	NSBezierPath,
	NSButton,
	NSColor,
	NSFont,
	NSFontAttributeName,
	NSForegroundColorAttributeName,
	NSLineBreakByTruncatingTail,
	NSMakeRect,
	NSMakeSize,
	NSMutableAttributedString,
	NSMutableParagraphStyle,
	NSParagraphStyleAttributeName,
	NSTrackingActiveAlways,
	NSTrackingArea,
	NSTrackingInVisibleRect,
	NSTrackingMouseEnteredAndExited,
	NSTrackingMouseMoved,
	NSView,
)

import collab_glyphs

ME = 26.0  # height of my own row
MODE = 20.0  # height of the choice between local network and server
ENTER = 22.0  # height of the row where a code is entered
ROW = 22.0  # height of the row of somebody else, when there is only the name to show
TALL = 38.0  # ... when it has a second line: where they are, or what they ask for
PILL = 16.0  # height of a drawn button
BIG = 22.0  # height of the wide button that shares the font
STATUS = 20.0
FIELD = 22.0  # height of the message field
GAP = 6.0
SIDE = 10.0  # left and right margin
DOT = 9.0
TEXT_LEFT = SIDE + DOT + 7.0
SWITCH_ROOM = 40.0
SWITCH_WIDTH, SWITCH_HEIGHT = 28.0, 16.0  # the on/off switch

CARD_HEIGHT = {"offer": BIG + 24.0, "host": 62.0, "guest": 62.0, "joining": 50.0, "elsewhere": 30.0}

NSStringDrawingUsesLineFragmentOrigin = 1
NSCenterTextAlignment = 1 if __import__("platform").machine() == "arm64" else 2


def lineAttributes(size, colour, bold=False, centred=False):
	style = NSMutableParagraphStyle.alloc().init()
	style.setLineBreakMode_(NSLineBreakByTruncatingTail)
	if centred:
		style.setAlignment_(NSCenterTextAlignment)
	return {
		NSFontAttributeName: NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size),
		NSForegroundColorAttributeName: colour,
		NSParagraphStyleAttributeName: style,
	}


def text(string, size, colour, bold=False, centred=False):
	return NSAttributedString.alloc().initWithString_attributes_(string or "", lineAttributes(size, colour, bold, centred))


def messageString(message):
	"""'Name  what they wrote', the name in that person's colour."""
	string = NSMutableAttributedString.alloc().initWithString_attributes_(
		message["name"] + "  ",
		{NSFontAttributeName: NSFont.boldSystemFontOfSize_(11), NSForegroundColorAttributeName: collab_glyphs.color(message["color"])},
	)
	string.appendAttributedString_(
		NSAttributedString.alloc().initWithString_attributes_(
			message["text"],
			{NSFontAttributeName: NSFont.systemFontOfSize_(11), NSForegroundColorAttributeName: NSColor.labelColor()},
		)
	)
	return string


def cardHeight(card):
	height = CARD_HEIGHT.get(card["kind"], 30.0)
	if card["kind"] == "offer":
		if card.get("button") is None:
			height = 0.0
		if card.get("enter"):
			height += ENTER + 10.0  # the row where a code is entered (the field itself is a control laid over it)
	elif card.get("code"):
		height += 20.0  # the line with the code of the session
	return height
def under(row):
	"""What goes on the line under somebody's name: what they ask for or share, else where they are."""
	return row.get("second") or row.get("detail") or ""


class CollabSwitch(NSButton):
	"""On / off. Drawn by hand, so that on is always in the accent colour: the system's small
	switch came out grey in the sidebar, and on looked like off."""

	def initWithFrame_(self, frame):
		self = objc.super(CollabSwitch, self).initWithFrame_(frame)
		if self is not None:
			self.setButtonType_(6)  # on / off: a click changes the state
			self.setBordered_(False)
			self.setTitle_("")
			self.setToolTip_("On / off")
		return self

	def acceptsFirstMouse_(self, event):
		return True

	def drawRect_(self, rect):
		bounds = self.bounds()
		width, height = bounds.size.width, bounds.size.height
		on = self.state() == 1
		if on:
			try:
				colour = NSColor.controlAccentColor()
			except AttributeError:  # before macOS 10.14
				colour = NSColor.alternateSelectedControlColor()
		else:
			colour = NSColor.tertiaryLabelColor()
		colour.set()
		NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(bounds, height / 2.0, height / 2.0).fill()
		if self.isHighlighted():
			NSColor.colorWithCalibratedWhite_alpha_(0.0, 0.15).set()  # while it is pressed
			NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(bounds, height / 2.0, height / 2.0).fill()
		knob = height - 4.0
		left = width - knob - 2.0 if on else 2.0
		NSColor.colorWithCalibratedWhite_alpha_(0.0, 0.18).set()  # a hint of shadow under the knob
		NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(left - 0.5, 1.5, knob + 1.0, knob + 1.0)).fill()
		NSColor.whiteColor().set()
		NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(left, 2.0, knob, knob)).fill()


class CollabPaletteView(NSView):
	def initWithFrame_(self, frame):
		self = objc.super(CollabPaletteView, self).initWithFrame_(frame)
		if self is None:
			return None
		self.on = False
		self.myColor = None  # colour index, None while off
		self.card = None  # dict(kind, badge, title, sub, button, progress); see collab_engine.card
		self.rows = []  # dicts: color, dim, name, detail, key, button, badge
		self.status = ""
		self.messagesHeight = 0.0  # height given to the conversation (a scrolling text laid over the view)
		self.hover = -1
		self.hits = []  # [(rect, key)] of the buttons as last drawn
		self.pressed = None
		self.onPick = None
		self.onAction = None
		self.onWidth = None  # called when the width changed: messages wrap differently
		self.onMe = None  # called with the event of a click on my own colour
		self.mode = None  # "local" or "server"; None: the choice is not shown
		self.modeLocked = False  # in a session: it cannot be changed now
		self.lastWidth = frame.size.width
		area = NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
			NSMakeRect(0, 0, 0, 0),
			NSTrackingMouseEnteredAndExited | NSTrackingMouseMoved | NSTrackingActiveAlways | NSTrackingInVisibleRect,
			self,
			None,
		)
		self.addTrackingArea_(area)
		return self

	def isFlipped(self):
		return True

	def acceptsFirstMouse_(self, event):
		return True

	def setFrameSize_(self, size):
		objc.super(CollabPaletteView, self).setFrameSize_(size)
		if abs(size.width - self.lastWidth) > 0.5:
			self.lastWidth = size.width
			if self.onWidth is not None:
				self.onWidth()

	# ---- where things go --------------------------------------------------

	@objc.python_method
	def metrics(self, width=None):
		"""Tops of every part for a given width: dict(card, rows, status, messages, field, total)."""
		width = self.bounds().size.width if width is None else width
		y = ME
		result = {}
		if not self.on:
			result.update({"card": y, "rows": y, "status": y, "messages": None, "field": None})
			if self.status:
				y += STATUS
			result["total"] = y + 2.0
			return result
		y += 2.0
		result["mode"] = None
		if self.mode is not None:
			result["mode"] = y
			y += MODE + 6.0
		result["card"] = y
		result["enter"] = None
		if self.card is not None:
			if self.card.get("enter"):
				result["enter"] = y + cardHeight(self.card) - ENTER - 4.0
			y += cardHeight(self.card) + 4.0
		result["rows"] = y
		y += sum(self.rowHeights())
		result["status"] = y
		if self.status:
			y += STATUS
		result["messages"] = None
		if self.messagesHeight:
			y += GAP / 2
			result["messages"] = y
			y += self.messagesHeight
		y += GAP
		result["field"] = y
		result["total"] = y + FIELD + GAP
		return result

	@objc.python_method
	def rowHeights(self):
		return [TALL if under(row) else ROW for row in self.rows]

	# ---- mouse ------------------------------------------------------------

	@objc.python_method
	def rowAt(self, event):
		if not self.on:
			return -1
		point = self.convertPoint_fromView_(event.locationInWindow(), None)
		y = self.metrics()["rows"]
		for index, height in enumerate(self.rowHeights()):
			if y <= point.y < y + height:
				return index if self.rows[index].get("key") is not None else -1
			y += height
		return -1

	@objc.python_method
	def buttonAt(self, event):
		point = self.convertPoint_fromView_(event.locationInWindow(), None)
		for rect, key in self.hits:
			if rect.origin.x - 3 <= point.x <= rect.origin.x + rect.size.width + 3 and rect.origin.y - 3 <= point.y <= rect.origin.y + rect.size.height + 3:
				return key
		return None

	@objc.python_method
	def setHover(self, index):
		if index != self.hover:
			self.hover = index
			self.setNeedsDisplay_(True)

	def mouseMoved_(self, event):
		self.setHover(self.rowAt(event))

	def mouseEntered_(self, event):
		self.setHover(self.rowAt(event))

	def mouseExited_(self, event):
		self.setHover(-1)

	def mouseDown_(self, event):
		# a click on the drawing ends the editing of the name or the message
		window = self.window()
		if window is not None:
			window.makeFirstResponder_(None)
		point = self.convertPoint_fromView_(event.locationInWindow(), None)
		if point.y < ME and point.x < TEXT_LEFT and self.onMe is not None:
			self.onMe(event)  # my colour: a menu to pick another
			return
		self.pressed = self.buttonAt(event)
		if self.pressed is not None:
			self.setNeedsDisplay_(True)

	def mouseUp_(self, event):
		pressed, self.pressed = self.pressed, None
		if pressed is not None:
			self.setNeedsDisplay_(True)
			if self.buttonAt(event) == pressed and self.onAction is not None:
				self.onAction(pressed)
			return
		index = self.rowAt(event)
		if index >= 0 and self.onPick is not None:
			self.onPick(self.rows[index]["key"])

	# ---- drawing ----------------------------------------------------------

	@objc.python_method
	def drawButton(self, button, right, top, height, room, left=None):
		"""A small drawn button ending at x = right, centred in a line. Returns its left edge.
		With left: it starts at x = left instead, and its right edge is returned."""
		title, key, strong = button
		pressed = self.pressed == key
		label = text(title, 11, NSColor.whiteColor() if strong else NSColor.labelColor())
		width = min(label.size().width + 16.0, max(room, 30.0))
		rect = NSMakeRect(right - width if left is None else left, top + (height - PILL) / 2.0, width, PILL)
		if strong:
			NSColor.controlAccentColor().colorWithAlphaComponent_(0.75 if pressed else 1.0).set()
		else:
			NSColor.labelColor().colorWithAlphaComponent_(0.2 if pressed else 0.1).set()
		NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, PILL / 2.0, PILL / 2.0).fill()
		label.drawInRect_(NSMakeRect(rect.origin.x + 8.0, rect.origin.y + 1.0, width - 16.0, 14.0))
		self.hits.append((rect, key))
		return rect.origin.x if left is None else rect.origin.x + width

	@objc.python_method
	def drawBadge(self, word, x, y, colour=None):
		"""HOST / GUEST as a small label; (x, y) is its top left. Returns its width.
		colour: the one of the person it is about (a host wears their own colour); None: grey."""
		label = text(word, 8.5, NSColor.whiteColor(), True)
		width = label.size().width + 9.0
		(colour or NSColor.secondaryLabelColor()).set()
		NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(x, y, width, 13.0), 3.5, 3.5).fill()
		label.drawAtPoint_((x + 4.5, y + 1.0))
		return width

	@objc.python_method
	def drawMode(self, top, width):
		"""Two halves of one bar: the way a session is reached. The chosen half is the lit one."""
		left, right = SIDE, width - SIDE
		half = (right - left) / 2.0
		NSColor.labelColor().colorWithAlphaComponent_(0.07).set()
		NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(left, top, right - left, MODE), 6.0, 6.0).fill()
		for index, (key, title) in enumerate((("local", "Local network"), ("server", "Server"))):
			rect = NSMakeRect(left + index * half, top, half, MODE)
			chosen = self.mode == key
			if chosen:
				NSColor.labelColor().colorWithAlphaComponent_(0.16 if not self.modeLocked else 0.1).set()
				NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(rect.origin.x + 2.0, top + 2.0, half - 4.0, MODE - 4.0), 4.5, 4.5).fill()
			colour = NSColor.labelColor() if chosen else (NSColor.tertiaryLabelColor() if self.modeLocked else NSColor.secondaryLabelColor())
			text(title, 10.5, colour, chosen, True).drawInRect_(NSMakeRect(rect.origin.x + 2.0, top + 3.5, half - 4.0, 14.0))
			if not chosen and not self.modeLocked:
				self.hits.append((rect, ("mode", key)))
	@objc.python_method
	def drawCard(self, card, top, width):
		kind = card["kind"]
		height = cardHeight(card)
		left, right = SIDE, width - SIDE
		if kind == "offer":
			if card.get("button") is not None:
				# one wide button: share the font in front
				title, key, strong = card["button"]
				pressed = self.pressed == key
				rect = NSMakeRect(left, top + 4.0, right - left, BIG)
				if strong:
					NSColor.controlAccentColor().colorWithAlphaComponent_(0.75 if pressed else 1.0).set()
				else:
					NSColor.labelColor().colorWithAlphaComponent_(0.2 if pressed else 0.1).set()
				NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, 6.0, 6.0).fill()
				text(title, 11.5, NSColor.whiteColor() if strong else NSColor.labelColor(), False, True).drawInRect_(NSMakeRect(left + 8.0, top + 8.0, right - left - 16.0, 15.0))
				self.hits.append((rect, key))
				if card.get("rule"):
					text(card["rule"], 10, NSColor.tertiaryLabelColor(), False, True).drawInRect_(NSMakeRect(left, top + BIG + 7.0, right - left, 13.0))
			if card.get("enter"):
				# ... or paste the invitation to somebody's session: the field is a control, the button is drawn
				self.drawButton(("Join", ("joincode",), True), right, top + height - ENTER - 4.0, ENTER, 50.0)
			return
		# a soft panel that sets my situation apart from the list of people
		NSColor.labelColor().colorWithAlphaComponent_(0.06).set()
		NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(left - 4.0, top, right - left + 8.0, height), 6.0, 6.0).fill()
		x = left + 2.0
		edge = right - 2.0
		if kind == "elsewhere":
			# one line: what this window is, and the way to the shared one
			edge = self.drawButton(card["button"], edge, top + 5.0, 20.0, 70.0) - 6.0
			text(card.get("title"), 11, NSColor.labelColor()).drawInRect_(NSMakeRect(x, top + 8.0, max(edge - x, 10.0), 15.0))
			return
		# line 1: what I am and of which font
		if card.get("badge"):
			x += self.drawBadge(card["badge"], x, top + 6.5, collab_glyphs.color(self.myColor) if kind == "host" and self.myColor is not None else None) + 5.0
		text(card.get("title"), 11.5, NSColor.labelColor(), True).drawInRect_(NSMakeRect(x, top + 5.0, max(edge - x, 10.0), 15.0))
		# line 2: with whom, and the way out
		if card.get("button") is not None:
			edge = self.drawButton(card["button"], edge, top + 22.0, 20.0, 70.0) - 6.0
		if card.get("sub"):
			text(card["sub"], 11, NSColor.labelColor()).drawInRect_(NSMakeRect(left + 2.0, top + 25.0, max(edge - left - 2.0, 10.0), 15.0))
		# line 3: the rule
		if card.get("rule"):
			text(card["rule"], 10, NSColor.secondaryLabelColor()).drawInRect_(NSMakeRect(left + 2.0, top + 43.0, right - left - 4.0, 13.0))
		# line 4, through a server: the code of the session; Copy takes the whole invitation (server and code), which is what the others paste
		if card.get("code"):
			copy = self.drawButton(("Copy invitation", ("copycode",), False), None, top + 58.0, 20.0, 110.0, left + 2.0) + 6.0
			code = NSAttributedString.alloc().initWithString_attributes_(card["code"], {NSFontAttributeName: NSFont.monospacedDigitSystemFontOfSize_weight_(11.5, 0.4), NSForegroundColorAttributeName: NSColor.labelColor()})
			if code.size().width <= right - 2.0 - copy:
				code.drawAtPoint_((right - 2.0 - code.size().width, top + 61.0))  # for who is on the same server already; in a narrow sidebar the button alone
		progress = card.get("progress")
		if progress is not None:
			track = NSMakeRect(left + 2.0, top + height - 8.0, right - left - 4.0, 3.0)
			NSColor.labelColor().colorWithAlphaComponent_(0.12).set()
			NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(track, 1.5, 1.5).fill()
			NSColor.controlAccentColor().set()
			NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(track.origin.x, track.origin.y, track.size.width * max(0.0, min(1.0, progress)), 3.0), 1.5, 1.5).fill()

	def drawRect_(self, rect):
		width = self.bounds().size.width
		metrics = self.metrics(width)
		self.hits = []

		# me: the dot is hollow while off
		if self.on and self.myColor is not None:
			collab_glyphs.color(self.myColor).set()
			NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(SIDE, ME / 2 - DOT / 2, DOT, DOT)).fill()
		else:
			NSColor.tertiaryLabelColor().set()
			ring = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(SIDE + 0.6, ME / 2 - DOT / 2 + 0.6, DOT - 1.2, DOT - 1.2))
			ring.setLineWidth_(1.2)
			ring.stroke()

		if self.on:
			if metrics["mode"] is not None:
				self.drawMode(metrics["mode"], width)
			if self.card is not None:
				self.drawCard(self.card, metrics["card"], width)

			y = metrics["rows"]
			for index, row in enumerate(self.rows):
				below = under(row)  # where they are goes under the name, on a line of its own
				tall = bool(below)
				if index == self.hover:
					NSColor.labelColor().colorWithAlphaComponent_(0.08).set()
					NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(SIDE - 5, y + 1, width - SIDE * 2 + 10, (TALL if tall else ROW) - 2), 5, 5).fill()
				collab_glyphs.color(row["color"], 0.4 if row["dim"] else 1.0).set()
				NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(SIDE, y + ROW / 2 - DOT / 2, DOT, DOT)).fill()
				right = width - SIDE
				if row.get("button") is not None:
					right = self.drawButton(row["button"], right, y, TALL if tall else ROW, 70.0) - 6.0
				if tall:
					text(below, 10.5, NSColor.secondaryLabelColor()).drawInRect_(NSMakeRect(TEXT_LEFT, y + 20.0, max(right - TEXT_LEFT, 10.0), 14.0))
				room = right - TEXT_LEFT
				name = text(row["name"], 12, NSColor.labelColor(), True)
				badge = row.get("badge")
				badgeRoom = 40.0 if badge else 0.0
				nameWidth = min(name.size().width + 1, max(room - badgeRoom, 20.0))
				name.drawInRect_(NSMakeRect(TEXT_LEFT, y + 3, nameWidth, 16))
				if badge:
					self.drawBadge(badge, TEXT_LEFT + nameWidth + 5.0, y + 5.0, collab_glyphs.color(row["color"]) if badge == "HOST" else None)
				y += TALL if tall else ROW

		if self.status:
			text(self.status, 11, NSColor.tertiaryLabelColor()).drawInRect_(NSMakeRect(TEXT_LEFT, metrics["status"] + 2, width - TEXT_LEFT - SIDE, 15))
