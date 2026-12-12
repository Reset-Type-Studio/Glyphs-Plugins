# MenuTitle: RST Collab
# -*- coding: utf-8 -*-
# Version: 0.21
# Description: Work on one font with other people on the local network. One person hosts the font and is the only one who saves it; the others join and edit the same glyphs, one person per glyph at a time. Everybody sees the others' cursor, selection and messages. A palette in the sidebar; no server. Glyphs 3 and Glyphs 4.
# Author: Reset Type Studio
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
from __future__ import division, print_function, unicode_literals

import traceback

import objc
from AppKit import (
	NSApp,
	NSAttributedString,
	NSBezierPath,
	NSButton,
	NSColor,
	NSFont,
	NSFontAttributeName,
	NSForegroundColorAttributeName,
	NSImage,
	NSLayoutAttributeHeight,
	NSLayoutConstraint,
	NSMakeRect,
	NSMakeSize,
	NSMenu,
	NSMenuItem,
	NSMutableAttributedString,
	NSScrollView,
	NSTextField,
	NSTextView,
	NSView,
)
from Foundation import NSNotificationCenter
from GlyphsApp.plugins import PalettePlugin

import collab_engine
import collab_glyphs
from collab_net import COLORS, MAX_MESSAGE, MAX_NAME
from collab_palette import ENTER, FIELD, ME, SIDE, SWITCH_HEIGHT, SWITCH_ROOM, SWITCH_WIDTH, TEXT_LEFT, CollabPaletteView, CollabSwitch, messageString

MESSAGE_LINES = 5  # the conversation grows to this many lines, then it scrolls
EMOTICON = 22.0  # width of the button next to the message field
# the ones at hand; "More…" opens the system's own picker with all of them
EMOTICONS = (
	"👍", "👎", "👌", "🙏", "👏", "💪", "👀", "✅",
	"❌", "❓", "❗", "⚠️", "😀", "😂", "😅", "😉",
	"😍", "🤔", "😬", "😭", "🎉", "❤️", "🔥", "✏️",
)
EMOTICON_COLUMNS = 8
EMOTICON_CELL = 26.0

# Glyphs loads this file when it starts: from then on a host on the network is noticed,
# and an invitation to join shown, even with the plugin off and no document open.
try:
	collab_engine.shared().wake()
except Exception:
	print(traceback.format_exc())

WIDTH = 220.0  # only a start: the sidebar decides
NSLayoutRelationEqual = 0
NSViewWidthSizable = 2
NSViewMinXMargin = 1
NSControlSizeSmall = 1
STATE_ON, STATE_OFF = 1, 0


def swatch(index):
	"""A dot in the colour of a person, for a menu."""
	def draw(rect):
		collab_glyphs.color(index).set()
		NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(2.0, 2.0, 10.0, 10.0)).fill()
		return True
	return NSImage.imageWithSize_flipped_drawingHandler_(NSMakeSize(14.0, 14.0), False, draw)


class RSTCollabPalette(PalettePlugin):
	"""One per window; they all show the same engine (collab_engine.shared())."""

	@objc.python_method
	def settings(self):
		self.name = "RST Collab"
		self.engine = collab_engine.shared()

		view = CollabPaletteView.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, ME + 2))
		view.setTranslatesAutoresizingMaskIntoConstraints_(False)
		view.onPick = self.engine.pick
		view.onAction = self.act
		view.onWidth = self.fit
		view.onMe = self.showMyMenu
		self.heightConstraint = NSLayoutConstraint.constraintWithItem_attribute_relatedBy_toItem_attribute_multiplier_constant_(
			view, NSLayoutAttributeHeight, NSLayoutRelationEqual, None, 0, 1.0, ME + 2
		)
		view.addConstraint_(self.heightConstraint)

		# my name: looks like a label, a click edits it
		field = NSTextField.alloc().initWithFrame_(NSMakeRect(TEXT_LEFT - 2, 4, WIDTH - TEXT_LEFT - SWITCH_ROOM - SIDE, 18))
		field.setBordered_(False)
		field.setDrawsBackground_(False)
		field.setFont_(NSFont.boldSystemFontOfSize_(12))
		field.setTextColor_(NSColor.labelColor())
		field.setEditable_(True)
		field.setFocusRingType_(1)  # none: the cursor in the text says enough
		field.cell().setScrollable_(True)
		field.cell().setUsesSingleLineMode_(True)
		field.setPlaceholderString_("Your name")
		field.setToolTip_("Your name, as the others see it")
		field.setAutoresizingMask_(NSViewWidthSizable)
		field.setTarget_(self)
		field.setAction_("nameChanged:")
		view.addSubview_(field)
		self.nameField = field

		# on / off
		toggle = CollabSwitch.alloc().initWithFrame_(NSMakeRect(WIDTH - SIDE - SWITCH_WIDTH, (ME - SWITCH_HEIGHT) / 2, SWITCH_WIDTH, SWITCH_HEIGHT))
		toggle.setAutoresizingMask_(NSViewMinXMargin)
		toggle.setTarget_(self)
		toggle.setAction_("toggled:")
		view.addSubview_(toggle)
		self.toggle = toggle

		# through a server: the code of the session to join
		code = NSTextField.alloc().initWithFrame_(NSMakeRect(SIDE, ME, WIDTH - SIDE * 2 - 56.0, ENTER))
		code.setControlSize_(NSControlSizeSmall)
		code.setFont_(NSFont.systemFontOfSize_(11))
		code.setBezelStyle_(1)  # rounded
		code.setPlaceholderString_("Paste an invitation")
		code.setToolTip_("The line of text the host of a session sent you (or its code alone, when you are on the same server)")
		code.cell().setScrollable_(True)
		code.cell().setUsesSingleLineMode_(True)
		code.cell().setSendsActionOnEndEditing_(False)  # Return joins, clicking elsewhere does not
		code.setTarget_(self)
		code.setAction_("joinWithCode:")
		code.setHidden_(True)
		view.addSubview_(code)
		self.codeField = code
		# a message to the others
		message = NSTextField.alloc().initWithFrame_(NSMakeRect(SIDE, ME, WIDTH - SIDE * 2 - EMOTICON - 2.0, FIELD))
		message.setControlSize_(NSControlSizeSmall)
		message.setFont_(NSFont.systemFontOfSize_(11))
		message.setBezelStyle_(1)  # rounded
		message.setPlaceholderString_("Message")
		message.cell().setScrollable_(True)
		message.cell().setUsesSingleLineMode_(True)
		message.cell().setSendsActionOnEndEditing_(False)  # Return sends, clicking elsewhere does not
		message.setAutoresizingMask_(NSViewWidthSizable)
		message.setTarget_(self)
		message.setAction_("sendMessage:")
		message.setHidden_(True)
		view.addSubview_(message)
		self.messageField = message

		# emoticons for the message
		face = NSButton.alloc().initWithFrame_(NSMakeRect(WIDTH - SIDE - EMOTICON, ME, EMOTICON, FIELD))
		face.setBordered_(False)
		face.setAttributedTitle_(NSAttributedString.alloc().initWithString_attributes_("☺", {NSFontAttributeName: NSFont.systemFontOfSize_(16), NSForegroundColorAttributeName: NSColor.secondaryLabelColor()}))
		face.setToolTip_("Emoticons")
		face.setAutoresizingMask_(NSViewMinXMargin)
		face.setTarget_(self)
		face.setAction_("showEmoticons:")
		face.setHidden_(True)
		view.addSubview_(face)
		self.faceButton = face

		# the conversation: a text that scrolls once it is taller than a few lines
		scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(SIDE, ME, WIDTH - SIDE * 2, 10))
		scroll.setHasVerticalScroller_(True)
		scroll.setAutohidesScrollers_(True)
		scroll.setScrollerStyle_(1)  # overlay: the scroller takes no room from the text
		scroll.setBorderType_(0)
		scroll.setDrawsBackground_(False)
		scroll.setAutoresizingMask_(NSViewWidthSizable)
		talk = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH - SIDE * 2, 10))
		talk.setEditable_(False)
		talk.setSelectable_(True)
		talk.setDrawsBackground_(False)
		talk.setTextContainerInset_((0, 0))
		talk.textContainer().setLineFragmentPadding_(0)
		talk.setVerticallyResizable_(True)
		talk.setHorizontallyResizable_(False)
		talk.setAutoresizingMask_(NSViewWidthSizable)
		talk.textContainer().setWidthTracksTextView_(True)
		scroll.setDocumentView_(talk)
		scroll.setHidden_(True)
		view.addSubview_(scroll)
		self.talkScroll = scroll
		self.talk = talk
		self.talkShown = None  # the messages the text holds now

		self.dialog = view

	@objc.python_method
	def start(self):
		NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(self, "engineChanged:", collab_engine.CHANGED, None)
		self.refresh()
		self.engine.autostart()

	def __del__(self):
		try:
			NSNotificationCenter.defaultCenter().removeObserver_(self)
		except Exception:
			pass

	# ---- from the engine --------------------------------------------------

	def engineChanged_(self, notification):
		try:
			self.refresh()
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def refresh(self):
		engine = self.engine
		view = self.dialog
		on = engine.isOn()
		status, tooltip = engine.status()
		view.on = on
		view.myColor = engine.myColor()
		view.rows = engine.rows()
		view.mode = engine.mode if on else None
		view.modeLocked = engine.role is not None or engine.relay is not None
		view.card = engine.card()
		if engine.role is not None and engine.adapter is not None:
			# a palette belongs to one window: say so when that window is not the shared font
			try:
				mine = self.windowController().document()
			except Exception:
				mine = None
			if mine is not None and mine != engine.adapter.document:
				view.card = {"kind": "elsewhere", "title": "Not shared", "button": ("Show", ("show",), True)}
		view.status = status
		messages = list(engine.messages) if on else []
		if messages != self.talkShown:
			self.talkShown = messages
			text = NSMutableAttributedString.alloc().init()
			for index, message in enumerate(messages):
				if index:
					text.appendAttributedString_(NSAttributedString.alloc().initWithString_("\n"))
				text.appendAttributedString_(messageString(message))
			self.talk.textStorage().setAttributedString_(text)
			self.talkNew = True
		view.hover = -1
		view.setToolTip_(tooltip)
		self.toggle.setState_(STATE_ON if on else STATE_OFF)
		# do not pull the name from under somebody who is typing it
		if self.nameField.currentEditor() is None and self.nameField.stringValue() != engine.myName:
			self.nameField.setStringValue_(engine.myName)
		self.fit()

	@objc.python_method
	def fit(self):
		"""Give the palette the height its content needs and put the message field at the bottom."""
		view = self.dialog
		# the conversation first: its height depends on how the text wraps at this width
		width = max(view.bounds().size.width - SIDE * 2, 40.0)
		talk = self.talk
		if self.talkShown:
			frame = self.talkScroll.frame()
			self.talkScroll.setFrame_(NSMakeRect(SIDE, frame.origin.y, width, frame.size.height))
			manager = talk.layoutManager()
			container = talk.textContainer()
			manager.ensureLayoutForTextContainer_(container)
			used = manager.usedRectForTextContainer_(container).size.height
			line = manager.defaultLineHeightForFont_(NSFont.systemFontOfSize_(11))
			view.messagesHeight = float(int(min(used, line * MESSAGE_LINES) + 1.5))
		else:
			view.messagesHeight = 0.0
		metrics = view.metrics()
		if metrics["messages"] is None:
			self.talkScroll.setHidden_(True)
		else:
			self.talkScroll.setFrame_(NSMakeRect(SIDE, metrics["messages"], width, view.messagesHeight))
			self.talkScroll.setHidden_(False)
			if getattr(self, "talkNew", False):
				self.talkNew = False
				talk.scrollRangeToVisible_((talk.textStorage().length(), 0))  # the newest message in sight
		code = self.codeField
		if metrics.get("enter") is None:
			code.setHidden_(True)
		else:
			code.setFrame_(NSMakeRect(SIDE, metrics["enter"], max(view.bounds().size.width - SIDE * 2 - 56.0, 30.0), ENTER))
			code.setHidden_(False)
		field = self.messageField
		face = self.faceButton
		if metrics["field"] is None:
			field.setHidden_(True)
			face.setHidden_(True)
		else:
			whole = view.bounds().size.width
			field.setFrame_(NSMakeRect(SIDE, metrics["field"], max(whole - SIDE * 2 - EMOTICON - 2.0, 30.0), FIELD))
			field.setHidden_(False)
			face.setFrame_(NSMakeRect(whole - SIDE - EMOTICON, metrics["field"], EMOTICON, FIELD))
			face.setHidden_(False)
		if abs(self.heightConstraint.constant() - metrics["total"]) > 0.5:
			self.heightConstraint.setConstant_(metrics["total"])
			view.invalidateIntrinsicContentSize()
		view.setNeedsDisplay_(True)
		if self.engine.snapshotPath and self.engine.logPath:
			# diagnostics: a picture of the palette next to the one of the edit view
			self.performSelector_withObject_afterDelay_("snapshotPalette:", None, 0.5)

	def snapshotPalette_(self, sender):
		try:
			view = self.dialog
			if view.window() is None:
				return
			bitmap = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
			view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), bitmap)
			bitmap.representationUsingType_properties_(4, None).writeToFile_atomically_(self.engine.snapshotPath + ".palette.png", True)
		except Exception:
			print(traceback.format_exc())

	# ---- from the controls ------------------------------------------------

	@objc.python_method
	def act(self, key):
		"""A drawn button. The one next to the code field needs what is written in it."""
		if key[0] == "joincode":
			self.joinWithCode_(self.codeField)
		else:
			self.engine.act(key)

	def joinWithCode_(self, sender):
		try:
			sender.validateEditing()
			if self.engine.joinCode(str(sender.stringValue())):
				sender.setStringValue_("")
				window = sender.window()
				if window is not None:
					window.makeFirstResponder_(None)
			self.refresh()
		except Exception:
			print(traceback.format_exc())
	def toggled_(self, sender):
		self.engine.setOn(sender.state() == STATE_ON)
		self.refresh()  # also puts the switch back if it could not be turned on

	def nameChanged_(self, sender):
		name = collab_engine.cleanName(sender.stringValue()[:MAX_NAME * 2])
		if name:
			self.engine.setName(name)
		sender.setStringValue_(self.engine.myName)
		window = sender.window()
		if window is not None and sender.currentEditor() is not None:
			window.makeFirstResponder_(None)  # Return: done, the name is a label again

	def sendMessage_(self, sender):
		text = str(sender.stringValue())[:MAX_MESSAGE]
		if self.engine.say(text):
			sender.setStringValue_("")

	# ---- my colour, and the log --------------------------------------------

	@objc.python_method
	def showMyMenu(self, event):
		"""A click on my colour: pick another one; and the way to the log."""
		try:
			NSMenu.popUpContextMenu_withEvent_forView_(self.myMenu(), event, self.dialog)
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def myMenu(self):
		if True:
			engine = self.engine
			menu = NSMenu.alloc().initWithTitle_("")
			menu.setAutoenablesItems_(False)
			title = menu.addItemWithTitle_action_keyEquivalent_("RST Collab %s" % collab_engine.pluginVersion(), None, "")
			title.setEnabled_(False)
			menu.addItem_(NSMenuItem.separatorItem())
			chosen = engine.chosenColor()
			taken = set(peer.color for peer in engine.session.peers.values()) if engine.session is not None else set()
			item = menu.addItemWithTitle_action_keyEquivalent_("Automatic colour", "pickColor:", "")
			item.setTarget_(self)
			item.setTag_(-1)
			item.setState_(1 if chosen is None else 0)
			for index in range(COLORS):
				name = collab_glyphs.COLOR_NAMES[index]
				item = menu.addItemWithTitle_action_keyEquivalent_(name + ("  ·  in use" if index in taken else ""), "pickColor:", "")
				item.setTarget_(self)
				item.setTag_(index)
				item.setImage_(swatch(index))
				item.setState_(1 if chosen == index else 0)
			menu.addItem_(NSMenuItem.separatorItem())
			item = menu.addItemWithTitle_action_keyEquivalent_("Server…", "showServer:", "")
			item.setTarget_(self)
			item = menu.addItemWithTitle_action_keyEquivalent_("Export Log…", "exportLog:", "")
			item.setTarget_(self)
			return menu

	def pickColor_(self, sender):
		try:
			index = int(sender.tag())
			self.engine.setColor(index if index >= 0 else None)
		except Exception:
			print(traceback.format_exc())

	def exportLog_(self, sender):
		self.engine.exportLog()

	def showServer_(self, sender):
		self.engine.openSetup()

	# ---- emoticons ---------------------------------------------------------

	def showEmoticons_(self, sender):
		try:
			self.emoticonMenu = self.emoticonsMenu()
			self.emoticonMenu.popUpMenuPositioningItem_atLocation_inView_(None, (0.0, sender.bounds().size.height + 4.0), sender)
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def emoticonsMenu(self):
		if True:
			menu = NSMenu.alloc().initWithTitle_("")
			rows = (len(EMOTICONS) + EMOTICON_COLUMNS - 1) // EMOTICON_COLUMNS
			grid = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, EMOTICON_COLUMNS * EMOTICON_CELL + 12.0, rows * EMOTICON_CELL + 4.0))
			for index, sign in enumerate(EMOTICONS):
				column, row = index % EMOTICON_COLUMNS, index // EMOTICON_COLUMNS
				button = NSButton.alloc().initWithFrame_(NSMakeRect(6.0 + column * EMOTICON_CELL, 2.0 + (rows - 1 - row) * EMOTICON_CELL, EMOTICON_CELL, EMOTICON_CELL))
				button.setBordered_(False)
				button.setTitle_(sign)
				button.setFont_(NSFont.systemFontOfSize_(16))
				button.setTarget_(self)
				button.setAction_("emoticonPicked:")
				grid.addSubview_(button)
			item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("", None, "")
			item.setView_(grid)
			menu.addItem_(item)
			menu.addItem_(NSMenuItem.separatorItem())
			more = menu.addItemWithTitle_action_keyEquivalent_("More…", "moreEmoticons:", "")
			more.setTarget_(self)
			return menu

	def emoticonPicked_(self, sender):
		try:
			menu = getattr(self, "emoticonMenu", None)
			if menu is not None:
				menu.cancelTracking()
			self.insertInMessage(str(sender.title()))
		except Exception:
			print(traceback.format_exc())

	def moreEmoticons_(self, sender):
		"""The system's own picker, typing into the message field."""
		try:
			self.insertInMessage("")
			NSApp.orderFrontCharacterPalette_(self.messageField)
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def insertInMessage(self, text):
		"""Put this where the cursor is in the message field (at the end, if nobody was writing in it)."""
		field = self.messageField
		window = field.window()
		if window is None:
			return
		editor = field.currentEditor()
		if editor is None:
			window.makeFirstResponder_(field)
			editor = field.currentEditor()
			if editor is not None:
				editor.setSelectedRange_((len(str(field.stringValue()).encode("utf-16-le")) // 2, 0))  # taking the field selects it all: not to be replaced
		if editor is None:
			field.setStringValue_(str(field.stringValue()) + text)
		elif text:
			editor.insertText_(text)

	@objc.python_method
	def __file__(self):
		"""Please leave this method unchanged"""
		return __file__
