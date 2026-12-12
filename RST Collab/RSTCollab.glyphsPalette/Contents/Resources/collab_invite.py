# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""RST Collab: the invitation.

When somebody on the network is sharing a font and I am not in a session, a
small panel says so and offers to join: one click asks the host, receives the
font and opens it. It needs no document window (the palette lives in one), so
it works right after Glyphs starts with nothing open. It never blocks the app:
it floats, and "Not Now" sends it away for that host.
"""
from __future__ import division, print_function, unicode_literals

import objc
from AppKit import (
	NSBackingStoreBuffered,
	NSButton,
	NSColor,
	NSFont,
	NSMakeRect,
	NSObject,
	NSPanel,
	NSProgressIndicator,
	NSScreen,
	NSTextField,
)

WIDTH, HEIGHT = 380.0, 150.0
STYLE = 1 | 2  # titled, closable
NSFloatingWindowLevel = 3
NSBezelStyleRounded = 1
NSProgressIndicatorBarStyle = 0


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


class InvitePanel(NSObject):
	"""mode: invite (Join / Not Now), joining (progress, Cancel), failed (the reason, OK)."""

	def initWithEngine_(self, engine):
		self = objc.super(InvitePanel, self).init()
		if self is None:
			return None
		self.engine = engine
		self.host = None  # dict(id, name, family, ip, port, app)
		self.mode = None
		self.closing = False
		window = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(0, 0, WIDTH, HEIGHT), STYLE, NSBackingStoreBuffered, False)
		window.setTitle_("RST Collab")
		window.setFloatingPanel_(True)
		window.setLevel_(NSFloatingWindowLevel)
		window.setHidesOnDeactivate_(False)
		window.setReleasedWhenClosed_(False)
		window.setDelegate_(self)
		content = window.contentView()
		self.title = label(NSMakeRect(20, HEIGHT - 44, WIDTH - 40, 22), 14, True)
		self.info = label(NSMakeRect(20, 52, WIDTH - 40, 52), 12, False, NSColor.secondaryLabelColor())
		self.bar = NSProgressIndicator.alloc().initWithFrame_(NSMakeRect(20, 50, WIDTH - 40, 12))
		self.bar.setStyle_(NSProgressIndicatorBarStyle)
		self.bar.setIndeterminate_(False)
		self.bar.setMinValue_(0.0)
		self.bar.setMaxValue_(1.0)
		self.bar.setHidden_(True)
		self.second = NSButton.alloc().initWithFrame_(NSMakeRect(WIDTH - 232, 12, 106, 30))
		self.second.setBezelStyle_(NSBezelStyleRounded)
		self.second.setTarget_(self)
		self.second.setAction_("secondPressed:")
		self.first = NSButton.alloc().initWithFrame_(NSMakeRect(WIDTH - 126, 12, 106, 30))
		self.first.setBezelStyle_(NSBezelStyleRounded)
		self.first.setKeyEquivalent_("\r")
		self.first.setTarget_(self)
		self.first.setAction_("firstPressed:")
		for view in (self.title, self.info, self.bar, self.second, self.first):
			content.addSubview_(view)
		self.window = window
		return self

	@objc.python_method
	def isOpen(self):
		return self.window.isVisible()

	@objc.python_method
	def show(self, host):
		"""Offer to join this host."""
		self.host = host
		self.setMode("invite")
		screen = NSScreen.mainScreen()
		if screen is not None:
			area = screen.visibleFrame()
			self.window.setFrameOrigin_((area.origin.x + (area.size.width - WIDTH) / 2.0, area.origin.y + area.size.height * 0.66))
		self.window.orderFrontRegardless()

	@objc.python_method
	def close(self):
		self.closing = True
		self.window.close()
		self.closing = False
		self.mode = None

	def windowWillClose_(self, notification):
		# the close box: the same as "Not Now" (or Cancel, on the way in)
		if not self.closing:
			if self.mode == "invite":
				self.engine.declineInvite(self.host)
			elif self.mode == "joining":
				self.engine.endSession("")
			self.mode = None

	@objc.python_method
	def setMode(self, mode, reason=""):
		self.mode = mode
		host = self.host or {}
		name = host.get("name") or "Somebody"
		if mode == "invite":
			self.title.setStringValue_("%s is sharing “%s”" % (name, host.get("family") or "a font"))
			self.info.setStringValue_("Join to work on it together over this network. %s keeps the file and is the only one who saves it." % name)
			self.bar.setHidden_(True)
			self.second.setTitle_("Not Now")
			self.second.setHidden_(False)
			self.first.setTitle_("Join")
		elif mode == "joining":
			self.title.setStringValue_("Joining %s…" % name)
			self.second.setHidden_(True)
			self.first.setTitle_("Cancel")
			self.update()
		else:
			self.title.setStringValue_("Could not join %s" % name)
			self.info.setStringValue_(reason or "Something went wrong.")
			self.info.setHidden_(False)
			self.bar.setHidden_(True)
			self.second.setHidden_(True)
			self.first.setTitle_("OK")

	@objc.python_method
	def update(self):
		"""Follow the engine while I am on my way in."""
		if self.mode != "joining":
			return
		engine = self.engine
		if engine.role != "guest":
			# it ended before I was in: say why (or just go, if it was my own Cancel)
			if engine.notice:
				self.setMode("failed", engine.notice)
			else:
				self.close()
			return
		state = engine.sync.state
		if state == "live":
			self.close()
			return
		if state in ("receiving", "opening"):
			self.info.setHidden_(True)
			self.bar.setHidden_(False)
			self.bar.setDoubleValue_(engine.sync.progress())
			self.title.setStringValue_("Receiving “%s”…" % (engine.sync.family or "the font"))
		else:
			self.bar.setHidden_(True)
			self.info.setHidden_(False)
			name = (self.host or {}).get("name") or "the host"
			self.info.setStringValue_("Looking for their Mac…" if state == "connecting" else "Waiting for %s to say OK. They see a question on their screen." % name)

	def firstPressed_(self, sender):
		if self.mode == "invite":
			# ask first: turning the plugin on and connecting tell me to update, and until
			# the engine is on its way in, an update would take the panel away
			self.engine.acceptInvite(self.host)
			if self.engine.role == "guest":
				self.setMode("joining")
			elif self.engine.session is None and self.engine.failure:
				self.setMode("failed", self.engine.failure)  # the plugin itself could not be turned on
			elif self.engine.notice:
				self.setMode("failed", self.engine.notice)
			else:
				self.close()
		elif self.mode == "joining":
			self.engine.endSession("")
			self.close()
		else:
			self.close()

	def secondPressed_(self, sender):
		self.engine.declineInvite(self.host)
		self.close()
