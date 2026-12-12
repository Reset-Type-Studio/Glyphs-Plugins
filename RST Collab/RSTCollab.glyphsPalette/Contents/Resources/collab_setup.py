# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""RST Collab: setting up a server.

Sessions between different networks go through a small file (relay.php) on a
website. There is no server of ours: a team uses its own. One person puts the
file there, once; this window walks them through it in three steps and says, in
plain words, what is wrong when it does not work. Everybody else never sees it:
the invitation they paste carries the server.

  1  Save the server file      the plugin writes relay.php with a key of its own in it
  2  Upload it to your website (theirs to do: file manager or FTP)
  3  Paste its address, Test   the file is looked for, tried out, and kept as my server

The same window updates a server (save the file again, upload it over the old
one) and takes a server somebody passed on as a line of text (address#key).
"""
from __future__ import division, print_function, unicode_literals

import os
import threading
import traceback

import objc
from AppKit import (
	NSBackingStoreBuffered,
	NSButton,
	NSColor,
	NSFont,
	NSMakeRect,
	NSObject,
	NSPanel,
	NSSavePanel,
	NSScreen,
	NSTextField,
)
from Foundation import NSURL, NSUserDefaults

import collab_relay

WIDTH, HEIGHT = 470.0, 386.0
STYLE = 1 | 2  # titled, closable
NSBezelStyleRounded = 1
LEFT = 24.0
STEP = LEFT + 26.0  # where the text of a step starts, after its number

PREF = "com.resettype.Collab."
PREF_SERVER = PREF + "server"
PREF_SERVERKEY = PREF + "serverkey"
PREF_SETUPKEY = PREF + "setupkey"


def label(frame, size, bold=False, colour=None):
	field = NSTextField.alloc().initWithFrame_(frame)
	field.setBordered_(False)
	field.setDrawsBackground_(False)
	field.setEditable_(False)
	field.setSelectable_(False)
	field.setFont_(NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size))
	field.setTextColor_(colour or NSColor.labelColor())
	field.cell().setWraps_(True)
	field.cell().setLineBreakMode_(0)  # by word
	return field


def button(frame, title, target, action):
	control = NSButton.alloc().initWithFrame_(frame)
	control.setBezelStyle_(NSBezelStyleRounded)
	control.setTitle_(title)
	control.setTarget_(target)
	control.setAction_(action)
	return control


class ServerPanel(NSObject):
	def initWithEngine_(self, engine):
		self = objc.super(ServerPanel, self).init()
		if self is None:
			return None
		self.engine = engine
		self.testing = False
		self.run = 0  # which test is the one whose answer counts (a new one makes the earlier one stale)
		window = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(0, 0, WIDTH, HEIGHT), STYLE, NSBackingStoreBuffered, False)
		window.setTitle_("RST Collab")
		window.setReleasedWhenClosed_(False)
		window.setHidesOnDeactivate_(False)
		content = window.contentView()
		grey = NSColor.secondaryLabelColor()
		wide = WIDTH - LEFT * 2
		y = HEIGHT - 46
		self.title = label(NSMakeRect(LEFT, y, wide, 22), 15, True)
		self.title.setStringValue_("Set up a server")
		y -= 56
		self.intro = label(NSMakeRect(LEFT, y, wide, 50), 12, False, grey)
		self.intro.setStringValue_("To work with people on other networks, RST Collab needs a small file on a website. One person in the team does this once. The others only paste the invitation they are sent.")
		views = [self.title, self.intro]

		# 1
		y -= 40
		views.append(self.number("1", y))
		one = label(NSMakeRect(STEP, y, 200, 18), 13, True)
		one.setStringValue_("Save the server file")
		self.saveButton = button(NSMakeRect(WIDTH - LEFT - 150, y - 6, 156, 30), "Save relay.php…", self, "saveFile:")
		views += [one, self.saveButton]

		# 2
		y -= 44
		views.append(self.number("2", y))
		two = label(NSMakeRect(STEP, y, wide - 26, 18), 13, True)
		two.setStringValue_("Upload it to your website")
		y -= 36
		how = label(NSMakeRect(STEP, y, wide - 26, 34), 11.5, False, grey)
		how.setStringValue_("Into any folder, with your hosting’s file manager or FTP. Whoever looks after your site can do it in a minute.")
		views += [two, how]

		# 3
		y -= 34
		views.append(self.number("3", y))
		three = label(NSMakeRect(STEP, y, wide - 26, 18), 13, True)
		three.setStringValue_("Paste the address where you put it")
		y -= 32
		self.address = NSTextField.alloc().initWithFrame_(NSMakeRect(STEP, y, wide - 26 - 84, 23))
		self.address.setFont_(NSFont.systemFontOfSize_(12))
		self.address.setPlaceholderString_("yoursite.com/collab/relay.php")
		self.address.cell().setScrollable_(True)
		self.address.cell().setUsesSingleLineMode_(True)
		self.address.cell().setSendsActionOnEndEditing_(False)  # Return tests, clicking elsewhere does not
		self.address.setTarget_(self)
		self.address.setAction_("test:")
		self.testButton = button(NSMakeRect(WIDTH - LEFT - 78, y - 4, 84, 30), "Test", self, "test:")
		views += [three, self.address, self.testButton]

		y -= 50
		self.status = label(NSMakeRect(STEP, y - 12, wide - 26, 56), 12)
		self.status.setSelectable_(True)
		views.append(self.status)

		self.done = button(NSMakeRect(WIDTH - LEFT - 84, 14, 90, 30), "Done", self, "close:")
		self.done.setKeyEquivalent_("\x1b")
		views.append(self.done)
		for view in views:
			content.addSubview_(view)
		self.window = window
		return self

	@objc.python_method
	def number(self, text, y):
		field = label(NSMakeRect(LEFT, y, 22, 18), 13, True, NSColor.tertiaryLabelColor())
		field.setStringValue_(text)
		return field

	# ---- what is kept ------------------------------------------------------

	@objc.python_method
	def stored(self):
		"""(address, key) of my server, or None."""
		defaults = NSUserDefaults.standardUserDefaults()
		url, key = collab_relay.cleanAddress(defaults.stringForKey_(PREF_SERVER)), collab_relay.cleanKey(defaults.stringForKey_(PREF_SERVERKEY))
		return (url, key) if url and key else None

	@objc.python_method
	def fileKey(self):
		"""The key that goes into the file I save: the one of my server when there is one (the new file
		replaces the old one and everybody's invitations go on working), else one made for this Mac,
		kept until the server it was uploaded to has been tried out."""
		stored = self.stored()
		if stored is not None:
			return stored[1]
		defaults = NSUserDefaults.standardUserDefaults()
		key = collab_relay.cleanKey(defaults.stringForKey_(PREF_SETUPKEY))
		if key is None:
			key = collab_relay.newKey()
			defaults.setObject_forKey_(key, PREF_SETUPKEY)
		return key

	@objc.python_method
	def keys(self):
		"""The keys a server may take from me, the likeliest first."""
		defaults = NSUserDefaults.standardUserDefaults()
		found = []
		for key in (collab_relay.cleanKey(defaults.stringForKey_(PREF_SETUPKEY)), (self.stored() or (None, None))[1]):
			if key and key not in found:
				found.append(key)
		return found

	# ---- the window --------------------------------------------------------

	@objc.python_method
	def isOpen(self):
		return self.window.isVisible()

	@objc.python_method
	def show(self, text=None):
		"""Open it. With a text: a server somebody passed on (address#key), tried out at once.
		With a server of mine already: it is shown and looked at again, so that what is wrong with it is said here."""
		stored = self.stored()
		if not self.window.isVisible():
			screen = NSScreen.mainScreen()
			if screen is not None:
				area = screen.visibleFrame()
				self.window.setFrameOrigin_((area.origin.x + (area.size.width - WIDTH) / 2.0, area.origin.y + (area.size.height - HEIGHT) * 0.62))
		if text:
			self.address.setStringValue_(collab_relay.cleanAddress(text) or str(text))
			self.pasted = str(text)
		else:
			self.pasted = None
			if stored is not None and not str(self.address.stringValue()).strip():
				self.address.setStringValue_(stored[0])
		self.title.setStringValue_("Your server" if stored is not None and not text else "Set up a server")
		self.window.makeKeyAndOrderFront_(None)
		if text or stored is not None:
			self.startTest()
		else:
			self.say("", None)

	def close_(self, sender):
		self.window.close()

	@objc.python_method
	def say(self, text, good):
		"""The line under the steps. good: True (it works), False (something is wrong), None (just saying)."""
		colour = NSColor.labelColor()
		if good is True:
			colour = NSColor.systemGreenColor()
			text = "✓  " + text
		elif good is False:
			colour = NSColor.systemRedColor()
		elif good is None:
			colour = NSColor.secondaryLabelColor()
		self.status.setTextColor_(colour)
		self.status.setStringValue_(text or "")

	# ---- 1: the file -------------------------------------------------------

	def saveFile_(self, sender):
		try:
			source = collab_relay.relayFile(self.fileKey())
			panel = NSSavePanel.savePanel()
			panel.setTitle_("Save the server file")
			panel.setMessage_("Save the file on this Mac, then upload it to your website.")
			panel.setNameFieldStringValue_(collab_relay.RELAY_NAME)
			panel.setCanCreateDirectories_(True)
			desktop = os.path.expanduser("~/Desktop")
			if os.path.isdir(desktop):
				panel.setDirectoryURL_(NSURL.fileURLWithPath_(desktop))
			if panel.runModal() != 1 or panel.URL() is None:
				return
			with open(panel.URL().path(), "wb") as handle:
				handle.write(source)
			if self.stored() is not None:
				self.say("Saved. Upload it over the file that is on your site now, then press Test.", None)
			else:
				self.say("Saved. Now upload it to your website (step 2), then paste its address here.", None)
			self.engine.log("server file saved")
		except Exception as error:
			print(traceback.format_exc())
			self.say("Could not save the file: %s" % error, False)

	# ---- 3: trying the server out ------------------------------------------

	def test_(self, sender):
		self.pasted = None  # what is in the field now is what counts
		self.startTest()

	@objc.python_method
	def startTest(self):
		text = self.pasted or str(self.address.stringValue()).strip()
		if not text:
			self.say("Paste the address of the file first, like yoursite.com/collab/relay.php", False)
			return
		self.run += 1
		self.testing = True
		self.testButton.setEnabled_(False)
		self.say("Looking for the server…", None)
		threading.Thread(target=self.check, args=(self.run, text, self.keys()), name="RST Collab (server test)", daemon=True).start()

	@objc.python_method
	def check(self, run, text, keys):
		"""On a thread of its own: the network may take its time."""
		try:
			result = collab_relay.checkServer(text, keys)
		except Exception as error:
			print(traceback.format_exc())
			result = {"ok": False, "message": "Something went wrong trying the server: %s" % error, "url": None, "key": None}
		result["run"] = run
		self.performSelectorOnMainThread_withObject_waitUntilDone_("checked:", result, False)

	def checked_(self, result):
		try:
			if result["run"] != self.run:
				return  # an earlier test: another one is on its way
			self.testing = False
			self.testButton.setEnabled_(True)
			if not result["ok"]:
				self.say(result["message"], False)
				return
			defaults = NSUserDefaults.standardUserDefaults()
			defaults.setObject_forKey_(result["url"], PREF_SERVER)
			defaults.setObject_forKey_(result["key"], PREF_SERVERKEY)
			defaults.removeObjectForKey_(PREF_SETUPKEY)
			self.pasted = None
			self.address.setStringValue_(result["url"])
			self.title.setStringValue_("Your server")
			self.say("Works. Share a font and send the invitation: nobody else has to do any of this.", True)
			self.engine.serverChanged()
		except Exception:
			print(traceback.format_exc())
