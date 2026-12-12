# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""Reorders and hides the palettes of the right sidebar, in every font window.

Glyphs builds the sidebar as a stack of panes, one per palette, in its own order.
That list is never touched here: only the position of each pane in the stack and
whether it is hidden. So Glyphs' own order is always there to go back to.
"""
from __future__ import division, print_function, unicode_literals

import traceback

import objc
from AppKit import (
	NSAnimationContext,
	NSApp,
	NSButton,
	NSColor,
	NSControl,
	NSCursor,
	NSImage,
	NSMenu,
	NSMenuItem,
	NSSplitViewDidResizeSubviewsNotification,
	NSStackView,
	NSTextField,
	NSTrackingArea,
	NSView,
	NSViewHeightSizable,
	NSViewWidthSizable,
	NSWindowDidBecomeKeyNotification,
	NSWindowDidBecomeMainNotification,
)
from Foundation import NSEqualRects, NSMakeRect, NSMaxX, NSMidY, NSMinX, NSNotificationCenter, NSObject
from GlyphsApp import Glyphs

from rstsidebar_order import order_for, placed, to_save, visible_slot

PREF_ORDER = "com.resettype.Sidebar.order"
PREF_HIDDEN = "com.resettype.Sidebar.hidden"

DRAG_ALPHA = 0.55
DRAG_SLOP = 3.0  # points the pointer travels before a click turns into a drag
MOVE_SECONDS = 0.15
SETTLE_SECONDS = 0.1

EYE_WIDTH = 18.0
EYE_MARGIN = 6.0  # from the right end of the title bar
EYE_GAP = 2.0  # between the eye and a button of Glyphs next to it
EYE_POINT_SIZE = 11.0
LABEL_INSET = 2.0  # where a label starts its text, from its left edge

ON, OFF = 1, 0

# AppKit values, by number so that an older PyObjC does not miss a name
TRACK_ENTERED_EXITED, TRACK_MOVED, TRACK_CURSOR = 0x01, 0x02, 0x04
TRACK_IN_ACTIVE_APP, TRACK_VISIBLE_RECT = 0x40, 0x200
IMAGE_ONLY = 1  # NSImageOnly
MOMENTARY_CHANGE = 5  # NSButtonTypeMomentaryChange


class Pane(object):
	"""One palette of one window: its pane in the stack and what names it."""

	def __init__(self, key, title, view, controller):
		self.key = key
		self.title = title
		self.view = view
		self.controller = controller


def strings(value):
	try:
		return [str(item) for item in value or []]
	except Exception:
		return []


def optional(target, name):
	"""target.name(), or None when Glyphs has no such thing in this version."""
	try:
		if target is not None and target.respondsToSelector_(name):
			return getattr(target, name)()
	except Exception:
		pass
	return None


def private(target, name):
	"""A value Glyphs keeps to itself. None when this version names it differently."""
	try:
		return target.valueForKey_(name)
	except Exception:
		return None


def isButton(view, header):
	"""True for the arrow and any other control of a title bar. Its plain title is not one."""
	while view is not None and view != header:
		if isinstance(view, NSControl):
			if not isinstance(view, NSTextField) or view.isEditable() or view.isSelectable():
				return True
		view = view.superview()
	return False


def eyeImage():
	image = None
	try:
		image = NSImage.imageWithSystemSymbolName_accessibilityDescription_("eye", "Hide")
		from AppKit import NSImageSymbolConfiguration
		image = image.imageWithSymbolConfiguration_(NSImageSymbolConfiguration.configurationWithPointSize_weight_(EYE_POINT_SIZE, 0.0)) or image
	except Exception:
		pass
	if image is None:
		image = NSImage.imageNamed_("NSQuickLookTemplate")  # the eye of older systems
	return image


class RSTSidebarGrip(NSView):
	"""Lies over the title bar of a palette: it is what the pointer takes hold of to
	drag the palette, and where its menu opens. While the pointer is on the title bar
	it shows a hand, and an eye at the right end that hides the palette. The arrow and
	the other buttons of the title bar keep their clicks."""

	manager = None
	titleField = None
	eye = None
	origin = None
	dragging = False

	@objc.python_method
	def setUp(self, manager, titleField):
		self.manager = manager
		self.titleField = titleField
		options = TRACK_ENTERED_EXITED | TRACK_MOVED | TRACK_CURSOR | TRACK_IN_ACTIVE_APP | TRACK_VISIBLE_RECT
		self.addTrackingArea_(NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(self.bounds(), options, self, None))
		eye = NSButton.alloc().initWithFrame_(NSMakeRect(0, 0, EYE_WIDTH, self.bounds().size.height))
		eye.setButtonType_(MOMENTARY_CHANGE)
		eye.setBordered_(False)
		eye.setTitle_("")
		eye.setImage_(eyeImage())
		eye.setImagePosition_(IMAGE_ONLY)
		if eye.respondsToSelector_("setContentTintColor:"):
			eye.setContentTintColor_(NSColor.secondaryLabelColor())
		eye.setRefusesFirstResponder_(True)
		eye.setToolTip_("Hide")
		eye.setTarget_(self)
		eye.setAction_("hideClicked:")
		eye.setHidden_(True)
		self.addSubview_(eye)
		self.eye = eye

	@objc.python_method
	def placeEye(self):
		"""At the right end of the title bar, left of the buttons Glyphs has there."""
		bounds = self.bounds()
		header = self.superview()
		taken = []  # (left, right) of every button of the title bar that shows
		if header is not None:
			header.layoutSubtreeIfNeeded()
			pending = [view for view in header.subviews() if view != self]
			while pending:
				view = pending.pop()
				if view.isHidden():
					continue
				if isButton(view, view.superview()):
					frame = self.convertRect_fromView_(view.bounds(), view)
					taken.append((NSMinX(frame), NSMaxX(frame)))
				else:
					pending.extend(view.subviews())
		x = bounds.size.width - EYE_WIDTH - EYE_MARGIN
		for left, right in sorted(taken, reverse=True):
			if left < x + EYE_WIDTH and right > x:
				x = left - EYE_GAP - EYE_WIDTH
		field = self.titleField
		if taken and field is not None and field.window() is not None:
			# A long title in a narrow sidebar: rather past the buttons than on the title.
			title = self.convertRect_fromView_(field.bounds(), field)
			end = NSMinX(title) + min(LABEL_INSET + field.attributedStringValue().size().width, title.size.width)
			past = max(right for left, right in taken) + EYE_GAP
			if x < end and past + EYE_WIDTH <= bounds.size.width:
				x = past
		frame = NSMakeRect(int(max(x, 0.0)), 0, EYE_WIDTH, bounds.size.height)
		if not NSEqualRects(frame, self.eye.frame()):
			self.eye.setFrame_(frame)

	def placeLater_(self, sender):
		# Glyphs 4 shows its arrow when the pointer comes in: make room once it is there.
		try:
			if self.eye is not None and not self.eye.isHidden():
				self.placeEye()
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def updateCursor(self):
		"""A hand where the palette can be taken hold of, the arrow on the buttons."""
		if self.dragging or self.origin is not None:
			NSCursor.closedHandCursor().set()
			return
		window = self.window()
		header = self.superview()
		if window is None or header is None:
			return
		here = header.convertPoint_fromView_(window.mouseLocationOutsideOfEventStream(), None)
		if self.hitTest_(here) == self:
			NSCursor.openHandCursor().set()
		else:
			NSCursor.arrowCursor().set()

	def mouseEntered_(self, event):
		try:
			if self.eye is not None and self.manager is not None and self.manager.drag is None:
				self.placeEye()
				self.eye.setHidden_(False)
				self.performSelector_withObject_afterDelay_("placeLater:", None, 0.0)
			self.updateCursor()
		except Exception:
			print(traceback.format_exc())

	def mouseExited_(self, event):
		try:
			if self.eye is not None:
				self.eye.setHidden_(True)
			if not self.dragging and self.origin is None:
				NSCursor.arrowCursor().set()
		except Exception:
			print(traceback.format_exc())

	def mouseMoved_(self, event):
		try:
			if self.eye is not None and not self.eye.isHidden():
				self.placeEye()
			self.updateCursor()
		except Exception:
			print(traceback.format_exc())

	def cursorUpdate_(self, event):
		try:
			self.updateCursor()
		except Exception:
			print(traceback.format_exc())

	def hideClicked_(self, sender):
		try:
			self.eye.setHidden_(True)
			NSCursor.arrowCursor().set()
			if self.manager is not None:
				self.manager.hideFrom(self)
		except Exception:
			print(traceback.format_exc())

	def hitTest_(self, point):
		hit = objc.super(RSTSidebarGrip, self).hitTest_(point)
		if hit is None:
			return None
		try:
			header = self.superview()
			for sibling in reversed(list(header.subviews())):  # the one in front first
				if sibling == self:
					continue
				under = sibling.hitTest_(point)
				if under is not None:
					return under if isButton(under, header) else hit
		except Exception:
			pass
		return hit

	def mouseDownCanMoveWindow(self):
		return False

	def acceptsFirstMouse_(self, event):
		return True

	def mouseDown_(self, event):
		self.origin = event.locationInWindow()
		self.dragging = False
		NSCursor.closedHandCursor().set()

	def mouseDragged_(self, event):
		try:
			if self.manager is None or self.origin is None:
				return
			if not self.dragging:
				here = event.locationInWindow()
				if max(abs(here.x - self.origin.x), abs(here.y - self.origin.y)) < DRAG_SLOP:
					return
				self.dragging = self.manager.beginDrag(self)
				if not self.dragging:
					self.origin = None
					return
				if self.eye is not None:
					self.eye.setHidden_(True)
			self.manager.dragTo(event)
		except Exception:
			print(traceback.format_exc())

	def mouseUp_(self, event):
		try:
			self.origin = None
			if self.dragging:
				self.dragging = False
				self.manager.endDrag()
			self.updateCursor()
		except Exception:
			print(traceback.format_exc())

	def menuForEvent_(self, event):
		try:
			if self.manager is not None:
				return self.manager.menuFor(self)
		except Exception:
			print(traceback.format_exc())
		return None


class RSTSidebarManager(NSObject):

	def init(self):
		self = objc.super(RSTSidebarManager, self).init()
		if self is None:
			return None
		self.drag = None
		self.menuSidebar = None
		self.windowMenu = self.newMenu()
		self.headerMenu = self.newMenu()
		return self

	@objc.python_method
	def newMenu(self):
		menu = NSMenu.alloc().initWithTitle_("RST Palette Manager")
		menu.setAutoenablesItems_(False)
		menu.setDelegate_(self)
		return menu

	@objc.python_method
	def start(self):
		center = NSNotificationCenter.defaultCenter()
		for name in (
			NSWindowDidBecomeMainNotification,
			NSWindowDidBecomeKeyNotification,
			NSSplitViewDidResizeSubviewsNotification,  # the sidebar being shown
		):
			center.addObserver_selector_name_object_(self, "windowsChanged:", name, None)
		self.applySoon()

	def windowsChanged_(self, notification):
		self.applySoon()

	@objc.python_method
	def applySoon(self):
		NSObject.cancelPreviousPerformRequestsWithTarget_selector_object_(self, "applyLater:", None)
		self.performSelector_withObject_afterDelay_("applyLater:", None, SETTLE_SECONDS)

	def applyLater_(self, sender):
		try:
			if self.drag is None:
				self.applyAll()
		except Exception:
			print(traceback.format_exc())

	# ---- what is saved ----------------------------------------------------

	@objc.python_method
	def savedOrder(self):
		return strings(Glyphs.defaults[PREF_ORDER])

	@objc.python_method
	def savedHidden(self):
		return strings(Glyphs.defaults[PREF_HIDDEN])

	@objc.python_method
	def saveOrder(self, order):
		Glyphs.defaults[PREF_ORDER] = list(order) if order else None

	@objc.python_method
	def saveHidden(self, hidden):
		Glyphs.defaults[PREF_HIDDEN] = sorted(hidden) if hidden else None

	# ---- the sidebars -----------------------------------------------------

	@objc.python_method
	def sidebarOf(self, windowController):
		"""(sidebar controller, stack of panes) of a font window, or None."""
		controller = optional(windowController, "panelSidebarViewController")
		if controller is None or not controller.isViewLoaded():
			return None
		stack = private(controller, "panelView")
		if stack is None:
			scroll = optional(controller, "panelScrollView")
			stack = scroll.documentView() if scroll is not None else None
		if stack is None or not isinstance(stack, NSStackView):
			return None
		return controller, stack

	@objc.python_method
	def sidebars(self):
		found = []
		for document in NSApp.orderedDocuments() or []:
			for windowController in document.windowControllers() or []:
				sidebar = self.sidebarOf(windowController)
				if sidebar is not None:
					found.append(sidebar)
		return found

	@objc.python_method
	def frontSidebar(self):
		for window in (NSApp.mainWindow(), NSApp.keyWindow()):
			if window is not None:
				sidebar = self.sidebarOf(window.windowController())
				if sidebar is not None:
					return sidebar
		found = self.sidebars()
		return found[0] if found else None

	@objc.python_method
	def panesOf(self, sidebar):
		"""The palettes of a sidebar in Glyphs' own order."""
		controller, stack = sidebar
		palettes = list(private(controller, "paletteInstances") or [])
		panes = []
		used = set()
		for paneController in private(stack, "viewControllers") or []:
			view = paneController.view()
			title = str(optional(paneController, "title") or "")
			if not title:
				field = optional(paneController, "titleTextField")
				title = str(field.stringValue()) if field is not None else ""
			key = None
			for palette in palettes:
				content = optional(palette, "theView")
				if content is not None and content.isDescendantOf_(view):
					key = str(palette.className())
					break
			if key is None:
				key = "title:" + title
			while key in used:
				key += "+"
			used.add(key)
			panes.append(Pane(key, title or key, view, paneController))
		return panes

	@objc.python_method
	def locate(self, view):
		"""(sidebar, panes, pane) the view belongs to, or None."""
		for sidebar in self.sidebars():
			panes = self.panesOf(sidebar)
			for pane in panes:
				if view == pane.view or view.isDescendantOf_(pane.view):
					return sidebar, panes, pane
		return None

	# ---- arranging --------------------------------------------------------

	@objc.python_method
	def apply(self, sidebar, animated=False):
		controller, stack = sidebar
		panes = self.panesOf(sidebar)
		arranged = list(stack.arrangedSubviews())
		views = [pane.view for pane in panes]
		if not panes or len(arranged) != len(views) or any(view not in arranged for view in views):
			return  # not the sidebar this was written for: leave it alone
		byKey = dict((pane.key, pane) for pane in panes)
		order = order_for(self.savedOrder(), [pane.key for pane in panes])
		hidden = set(self.savedHidden())
		wanted = [byKey[key].view for key in order]
		changed = False
		if arranged != wanted:
			changed = True
			for index, view in enumerate(wanted):
				if stack.arrangedSubviews()[index] != view:
					stack.removeArrangedSubview_(view)
					stack.insertArrangedSubview_atIndex_(view, index)
		first = True
		for key in order:
			pane = byKey[key]
			hide = key in hidden
			if bool(pane.view.isHidden()) != hide:
				pane.view.setHidden_(hide)
				changed = True
			if hide:
				continue
			line = optional(pane.controller, "headerLine")  # no line above the top palette
			if line is not None and bool(line.isHidden()) != first:
				line.setHidden_(first)
			first = False
		self.install(panes)
		if changed and animated:
			def move(context):
				context.setDuration_(MOVE_SECONDS)
				context.setAllowsImplicitAnimation_(True)
				stack.layoutSubtreeIfNeeded()
			NSAnimationContext.runAnimationGroup_completionHandler_(move, None)

	@objc.python_method
	def applyAll(self, animated=False):
		for sidebar in self.sidebars():
			self.apply(sidebar, animated)

	@objc.python_method
	def install(self, panes):
		"""Gives every title bar its grip."""
		for pane in panes:
			header = optional(pane.controller, "headerView")
			if header is None or any(isinstance(view, RSTSidebarGrip) for view in header.subviews()):
				continue
			grip = RSTSidebarGrip.alloc().initWithFrame_(header.bounds())
			grip.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
			grip.setUp(self, optional(pane.controller, "titleTextField"))
			header.addSubview_(grip)

	# ---- changes ----------------------------------------------------------

	@objc.python_method
	def orderOf(self, sidebar):
		return order_for(self.savedOrder(), [pane.key for pane in self.panesOf(sidebar)])

	@objc.python_method
	def setOrder(self, order, everywhere=True, only=None):
		self.saveOrder(to_save(order, self.savedOrder()))
		if only is not None:
			self.apply(only, animated=True)
		if everywhere:
			self.applyAll(animated=True)

	@objc.python_method
	def move(self, sidebar, key, slot):
		if sidebar is None:
			return
		order = self.orderOf(sidebar)
		if key in order:
			self.setOrder(placed(order, set(self.savedHidden()), key, slot))

	@objc.python_method
	def setHidden(self, key, hide):
		hidden = set(self.savedHidden())
		if hide:
			hidden.add(key)
		else:
			hidden.discard(key)
		self.saveHidden(hidden)
		self.applyAll(animated=True)

	# ---- dragging a title bar ---------------------------------------------

	@objc.python_method
	def beginDrag(self, grip):
		found = self.locate(grip)
		if found is None:
			return False
		sidebar, panes, pane = found
		self.drag = {"sidebar": sidebar, "key": pane.key, "view": pane.view}
		pane.view.setAlphaValue_(DRAG_ALPHA)
		return True

	@objc.python_method
	def dragTo(self, event):
		if self.drag is None:
			return
		sidebar = self.drag["sidebar"]
		stack = sidebar[1]
		stack.autoscroll_(event)
		y = stack.convertPoint_fromView_(event.locationInWindow(), None).y
		flipped = stack.isFlipped()
		slot = 0  # how many shown palettes are above the pointer
		for view in stack.arrangedSubviews():
			if view == self.drag["view"] or view.isHidden():
				continue
			middle = NSMidY(view.frame())
			if (middle < y) if flipped else (middle > y):
				slot += 1
		order = self.orderOf(sidebar)
		hidden = set(self.savedHidden())
		key = self.drag["key"]
		if key in order and slot != visible_slot(order, hidden, key):
			self.setOrder(placed(order, hidden, key, slot), everywhere=False, only=sidebar)

	@objc.python_method
	def endDrag(self):
		if self.drag is None:
			return
		self.drag["view"].setAlphaValue_(1.0)
		self.drag = None
		self.applyAll(animated=True)

	# ---- menus ------------------------------------------------------------

	def menuNeedsUpdate_(self, menu):
		# The menu of a title bar is filled when it is asked for, in menuFor.
		try:
			if menu == self.windowMenu:
				self.menuSidebar = self.frontSidebar()
				self.fill(menu, self.menuSidebar, None)
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def hideFrom(self, grip):
		found = self.locate(grip)
		if found is not None:
			self.setHidden(found[2].key, True)

	@objc.python_method
	def menuFor(self, grip):
		found = self.locate(grip)
		if found is None:
			return None
		self.menuSidebar = found[0]
		self.fill(self.headerMenu, found[0], found[2])
		return self.headerMenu

	@objc.python_method
	def item(self, menu, title, action, key=None, enabled=True, state=OFF, tag=0):
		item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, "")
		item.setTarget_(self)
		item.setRepresentedObject_(key)
		item.setEnabled_(enabled)
		item.setState_(state)
		item.setTag_(tag)
		menu.addItem_(item)
		return item

	@objc.python_method
	def fill(self, menu, sidebar, pane):
		menu.removeAllItems()
		if sidebar is None:
			self.item(menu, "Open a font to arrange its sidebar", None, enabled=False)
			return
		panes = self.panesOf(sidebar)
		natural = [p.key for p in panes]
		titles = dict((p.key, p.title) for p in panes)
		order = order_for(self.savedOrder(), natural)
		hidden = set(self.savedHidden())
		shown = [key for key in order if key not in hidden]
		if pane is not None and pane.key in shown:
			slot = shown.index(pane.key)
			last = len(shown) - 1
			self.item(menu, "Hide “%s”" % pane.title, "hidePalette:", pane.key)
			menu.addItem_(NSMenuItem.separatorItem())
			self.item(menu, "Move Up", "movePalette:", pane.key, enabled=slot > 0, tag=slot - 1)
			self.item(menu, "Move Down", "movePalette:", pane.key, enabled=slot < last, tag=slot + 1)
			self.item(menu, "Move to Top", "movePalette:", pane.key, enabled=slot > 0, tag=0)
			self.item(menu, "Move to Bottom", "movePalette:", pane.key, enabled=slot < last, tag=last)
			menu.addItem_(NSMenuItem.separatorItem())
		for key in order:
			self.item(menu, titles[key], "togglePalette:", key, state=OFF if key in hidden else ON)
		menu.addItem_(NSMenuItem.separatorItem())
		self.item(menu, "Show All", "showAll:", enabled=bool(hidden.intersection(natural)))
		self.item(menu, "Reset Order", "resetOrder:", enabled=order != natural)

	def hidePalette_(self, sender):
		try:
			self.setHidden(str(sender.representedObject()), True)
		except Exception:
			print(traceback.format_exc())

	def togglePalette_(self, sender):
		try:
			key = str(sender.representedObject())
			self.setHidden(key, key not in self.savedHidden())
		except Exception:
			print(traceback.format_exc())

	def movePalette_(self, sender):
		try:
			self.move(self.menuSidebar or self.frontSidebar(), str(sender.representedObject()), int(sender.tag()))
		except Exception:
			print(traceback.format_exc())

	def showAll_(self, sender):
		try:
			self.saveHidden(None)
			self.applyAll(animated=True)
		except Exception:
			print(traceback.format_exc())

	def resetOrder_(self, sender):
		try:
			self.saveOrder(None)
			self.applyAll(animated=True)
		except Exception:
			print(traceback.format_exc())
