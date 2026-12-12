# MenuTitle: RST Preview
# -*- coding: utf-8 -*-
# Version: 0.5
# Description: A text window that previews masters and instances of several open fonts (e.g. Regular + Italic) together. Glyphs 3 and Glyphs 4.
# Author: Reset Type Studio
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
from __future__ import division, print_function, unicode_literals

import traceback

import objc
from AppKit import NSMenuItem, NSRunLoop, NSRunLoopCommonModes
from Foundation import NSTimer
from GlyphsApp import Glyphs, Message, UPDATEINTERFACE, WINDOW_MENU
from GlyphsApp.plugins import GeneralPlugin

from fontmixer_window import FontMixerController

SYNC_DELAY = 0.05  # seconds between a change in a font and the redraw of the preview
POLL_INTERVAL = 1.0  # changes made by scripts do not announce themselves: look anyway
STATE_ON, STATE_OFF = 1, 0


class FontMixerPlugin(GeneralPlugin):
	"""Window > RST Preview shows or hides the preview window."""

	@objc.python_method
	def settings(self):
		self.name = "RST Preview"
		self.controller = None
		self.timer = None
		self.pollTimer = None

	@objc.python_method
	def start(self):
		item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(self.name, self.toggleMixer_, "")
		item.setTarget_(self)
		Glyphs.menu[WINDOW_MENU].append(item)
		Glyphs.addCallback(self.interfaceChanged, UPDATEINTERFACE)

	# ---- on / off ---------------------------------------------------------

	@objc.python_method
	def isOn(self):
		return self.controller is not None and self.controller.isOpen()

	def toggleMixer_(self, sender):
		try:
			if self.isOn():
				self.controller.close()
			else:
				if self.controller is None:
					self.controller = FontMixerController.alloc().init()
					self.controller.onClose = self.windowClosed
				self.controller.open()
				self.startPolling()
		except Exception:
			print(traceback.format_exc())
			Message("Something went wrong. Details are in Window > Macro Panel.", "RST Preview")

	def validateMenuItem_(self, item):
		item.setState_(STATE_ON if self.isOn() else STATE_OFF)
		return True

	@objc.python_method
	def windowClosed(self):
		"""Off: nothing keeps running."""
		for name in ("timer", "pollTimer"):
			timer = getattr(self, name)
			if timer is not None:
				timer.invalidate()
				setattr(self, name, None)

	# ---- live update ------------------------------------------------------

	@objc.python_method
	def interfaceChanged(self, sender):
		"""Something changed somewhere in Glyphs: look at the fonts shortly."""
		if not self.isOn() or self.timer is not None:
			return
		self.timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(SYNC_DELAY, self, "syncTimer:", None, False)
		NSRunLoop.mainRunLoop().addTimer_forMode_(self.timer, NSRunLoopCommonModes)

	def syncTimer_(self, timer):
		self.timer = None
		self.tick(True)

	@objc.python_method
	def startPolling(self):
		if self.pollTimer is None:
			self.pollTimer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(POLL_INTERVAL, self, "pollTimer:", None, True)
			self.pollTimer.setTolerance_(POLL_INTERVAL / 3.0)
			NSRunLoop.mainRunLoop().addTimer_forMode_(self.pollTimer, NSRunLoopCommonModes)

	def pollTimer_(self, timer):
		self.tick(False)

	@objc.python_method
	def tick(self, interface):
		if not self.isOn():
			return
		try:
			self.controller.tick(interface)
		except Exception:
			# A preview that cannot refresh would fail on every change: close it.
			print(traceback.format_exc())
			self.controller.close()

	@objc.python_method
	def __file__(self):
		"""Please leave this method unchanged"""
		return __file__
