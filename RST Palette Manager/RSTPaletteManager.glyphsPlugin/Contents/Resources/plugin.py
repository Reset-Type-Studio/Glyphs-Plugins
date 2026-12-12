# MenuTitle: RST Palette Manager
# -*- coding: utf-8 -*-
# Version: 0.2
# Description: Reorder and hide the palettes of the right sidebar. Drag a palette by its title to move it, click the eye in its title bar (or right-click the title) to hide it, Window > RST Palette Manager to show it again. Glyphs 3 and Glyphs 4.
# Author: Reset Type Studio
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
from __future__ import division, print_function, unicode_literals

import traceback

import objc
from AppKit import NSMenuItem
from GlyphsApp import Glyphs, WINDOW_MENU
from GlyphsApp.plugins import GeneralPlugin

from rstsidebar_manager import RSTSidebarManager


class RSTSidebarPlugin(GeneralPlugin):
	"""Window > RST Palette Manager lists the palettes; the title bars in the sidebar do the rest."""

	@objc.python_method
	def settings(self):
		self.name = "RST Palette Manager"
		self.manager = None

	@objc.python_method
	def start(self):
		try:
			self.manager = RSTSidebarManager.alloc().init()
			item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(self.name, None, "")
			item.setSubmenu_(self.manager.windowMenu)
			Glyphs.menu[WINDOW_MENU].append(item)
			self.manager.start()
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def __file__(self):
		"""Please leave this method unchanged"""
		return __file__
