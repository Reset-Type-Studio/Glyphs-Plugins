# MenuTitle: RST Axis Components
# -*- coding: utf-8 -*-
# Version: 0.5
# Description: Components that show their base glyph at other axis values (weight, width…) and stay components.
# Author: Reset Type Studio
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
from __future__ import division, print_function, unicode_literals

import time
import traceback

import objc
from AppKit import (
	NSApplication,
	NSBeep,
	NSButton,
	NSColor,
	NSEvent,
	NSFont,
	NSFontAttributeName,
	NSLayoutConstraint,
	NSNotificationCenter,
	NSObject,
	NSPopUpButton,
	NSSlider,
	NSTextAlignmentRight,
	NSTextField,
	NSView,
)
from Foundation import NSMakeRange, NSMakeRect, NSString, NSTimer
from GlyphsApp import GSComponent, Glyphs
from GlyphsApp.plugins import GeneralPlugin, PalettePlugin

import axiscomponents_engine as engine

PLUGIN_VERSION = "0.5"
# Launch argument for checking the plug-in where there is no scripting bridge (see axiscomponents_selftest.py).
SELFTEST_KEY = "com.resettype.AxisComponents.selftest"
CHANGED = "RSTAxisComponentsChanged"
UPDATE_INTERFACE = "GSUpdateInterface"

NSLayoutAttributeHeight = 8
NSLayoutRelationEqual = 0

SIDE = 8.0
ROW = 23.0
LABEL = 74.0
LABEL_MIN = 34.0
FIELD_HEIGHT = 19.0
FIELD_WIDTH = 44.0  # room for four figures (a value beyond the masters, like 1000)
GAP = 6.0
SLIDER_ROW = 21.0  # from an axis' name and value down to its slider
BUTTON_MIN = 66.0  # two buttons narrower than this go one above the other
BUTTON_ROW = 22.0
NOTE = 28.0
HEADER = 22.0
BUTTONS = 26.0
EMPTY_HEIGHT = 30.0
NSViewFrameDidChangeNotification = "NSViewFrameDidChangeNotification"

# the panels alive (one per font window), for the self-test
PALETTES = []


def number(value):
	return "%g" % round(float(value), 3)


# ---------------------------------------------------------------- keeping helpers up to date

class AxisComponentsPlugin(GeneralPlugin):
	"""Refreshes the helper glyphs of the open fonts when their base glyphs change."""

	sharedInstance = None

	@objc.python_method
	def settings(self):
		self.name = "RST Axis Components"
		self.watchers = {}
		self.failed = False
		self.palettes = PALETTES
		self.undoSeen = False
		AxisComponentsPlugin.sharedInstance = self

	@objc.python_method
	def start(self):
		self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(0.5, self, "tick:", None, True)
		# Glyphs does not stamp a glyph on undo and redo: hear of them directly
		center = NSNotificationCenter.defaultCenter()
		center.addObserver_selector_name_object_(self, "undone:", "NSUndoManagerDidUndoChangeNotification", None)
		center.addObserver_selector_name_object_(self, "undone:", "NSUndoManagerDidRedoChangeNotification", None)
		try:
			if Glyphs.defaults[SELFTEST_KEY]:
				NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(2.0, self, "selfTestTimer:", None, True)
		except Exception:
			print(traceback.format_exc())

	def undone_(self, notification):
		self.undoSeen = True  # the next look checks everything
		if self.failed:
			return
		try:
			self.follow(notification.object())
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def follow(self, manager):
		"""The helpers of the glyph that was just undone or redone follow at once (see Watcher.catchUp)."""
		if manager is None:
			return
		done = []
		for font in list(Glyphs.fonts):
			owners = set()
			for layer in list(font.selectedLayers or [])[:200]:
				glyph = layer.parent
				if glyph is not None and glyph.undoManager() == manager:
					owners.add(glyph.name)
			if owners:
				done.extend(self.watcherFor(font).catchUp(owners))
		if done:
			NSNotificationCenter.defaultCenter().postNotificationName_object_(CHANGED, None)

	def tick_(self, timer):
		if self.failed or NSEvent.pressedMouseButtons():
			return
		try:
			everything = self.undoSeen
			self.undoSeen = False
			self.look(everything)
		except Exception:
			# one report is enough: a broken watcher must not fill the Macro window twice a second
			self.failed = True
			print("RST Axis Components stopped watching:\n" + traceback.format_exc())

	@objc.python_method
	def watcherFor(self, font):
		watcher = self.watchers.get(id(font))
		if watcher is None or watcher.font is not font:
			watcher = engine.Watcher(font)
			self.watchers[id(font)] = watcher
		return watcher

	@objc.python_method
	def look(self, everything=False):
		"""One pass over the open fonts; returns the helpers refreshed. `everything` after an undo or redo."""
		fonts = list(Glyphs.fonts)
		alive = set()
		done = []
		for font in fonts:
			alive.add(id(font))
			watcher = self.watcherFor(font)
			onScreen = ()
			if everything:
				# an undo can bring back a component whose helper is gone: it is in a glyph on screen
				onScreen = [layer.parent.name for layer in (font.selectedLayers or []) if layer.parent is not None]
			done.extend(watcher.tick(everything, onScreen))
		for key in list(self.watchers):
			if key not in alive:
				del self.watchers[key]
		if done:
			NSNotificationCenter.defaultCenter().postNotificationName_object_(CHANGED, None)
		return done

	def selfTestTimer_(self, timer):
		"""Runs axiscomponents_selftest once a font is open (only with the launch argument)."""
		if Glyphs.font is None:
			return
		timer.invalidate()
		try:
			import axiscomponents_selftest
			self.selfTestNext = axiscomponents_selftest.run(str(Glyphs.defaults[SELFTEST_KEY]), self, PALETTES)
		except Exception:
			self.selfTestNext = None
			print(traceback.format_exc())
		self.performSelector_withObject_afterDelay_("selfTestStep:", None, 1.2)

	def selfTestStep_(self, sender):
		"""The self-test's later steps, one per pass of the run loop (real undos need that); then quit if asked."""
		following = getattr(self, "selfTestNext", None)
		if following is not None:
			try:
				self.selfTestNext = following()
			except Exception:
				self.selfTestNext = None
				print(traceback.format_exc())
			self.performSelector_withObject_afterDelay_("selfTestStep:", None, 1.2)
			return
		if Glyphs.defaults[SELFTEST_KEY + "Quit"]:
			# test instances close themselves: nothing is saved over the font that was opened
			for document in list(Glyphs.documents):
				document.updateChangeCount_(2)
				document.close()
			NSApplication.sharedApplication().terminate_(None)

	@objc.python_method
	def __file__(self):
		return __file__


# ---------------------------------------------------------------- the panel

class AxisPanelView(NSView):
	"""Plain view with its origin at the top, so rows are laid out downwards.
	It tells `onResize()` when its width changes and `onPlaced()` when it lands in a window."""

	onResize = None
	onPlaced = None

	def isFlipped(self):
		return True

	def setFrameSize_(self, size):
		before = self.frame().size.width
		objc.super(AxisPanelView, self).setFrameSize_(size)
		if abs(self.frame().size.width - before) > 0.5 and self.onResize is not None:
			try:
				self.onResize()
			except Exception:
				print(traceback.format_exc())

	def viewDidMoveToWindow(self):
		objc.super(AxisPanelView, self).viewDidMoveToWindow()
		if self.onPlaced is not None:
			try:
				self.onPlaced()
			except Exception:
				print(traceback.format_exc())


def textWidth(text, font):
	return NSString.stringWithString_(text or "").sizeWithAttributes_({NSFontAttributeName: font}).width


def makeLabel(text, frame, bold=False, grey=False):
	label = NSTextField.alloc().initWithFrame_(frame)
	label.setStringValue_(text)
	label.setBordered_(False)
	label.setDrawsBackground_(False)
	label.setEditable_(False)
	label.setSelectable_(False)
	label.setFont_(NSFont.boldSystemFontOfSize_(11) if bold else NSFont.systemFontOfSize_(11))
	label.setTextColor_(NSColor.secondaryLabelColor() if grey else NSColor.labelColor())
	label.cell().setLineBreakMode_(4)  # cut the end with an ellipsis
	return label


# What the arrow keys do in a number field: up and down change the value by 1, with Shift by 10.
# (While a field is edited the keys reach it as commands of its text editor; Shift turns the
# arrow into the "...AndModifySelection:" command.)
ARROW_STEPS = {
	"moveUp:": 1.0,
	"moveDown:": -1.0,
	"moveUpAndModifySelection:": 10.0,
	"moveDownAndModifySelection:": -10.0,
}


class AxisStepField(NSTextField):
	"""A number field whose value the up and down arrows change; `onStep(field, step)` does it."""

	onStep = None

	def textView_doCommandBySelector_(self, textView, commandSelector):
		key = commandSelector
		if isinstance(key, bytes):
			key = key.decode("ascii", "ignore")
		step = ARROW_STEPS.get(str(key))
		if step is not None and self.onStep is not None:
			try:
				self.onStep(self, step)
			except Exception:
				print(traceback.format_exc())
			return True
		return objc.super(AxisStepField, self).textView_doCommandBySelector_(textView, commandSelector)


class AxisComponentsPalette(PalettePlugin):
	"""Sidebar panel: the axis values of the component of the selected glyphs."""

	@objc.python_method
	def settings(self):
		self.name = "RST Axis Components"
		self.axisFields = []
		self.axisLabels = []
		self.axisSliders = []
		self.axisCount = -1
		self.pending = None  # (axis index, value) shown while a slider is dragged and not yet written on the component
		self.dragSpacing = None  # {glyph name: {master id: sidebearings}} from before the drag
		self.componentIndex = 0
		self.target = None  # (glyph name, master id) the panel shows
		self.lastError = None  # what went wrong the last time a field or button was used
		self.held = None  # (font, [(glyph name, master id)], until when) see heldLayers
		self.showing = None  # what arrange() has to place: None (nothing selected) or dict(several, note)
		self.watchedScroll = None  # the sidebar's scroll view, whose width the panel follows
		view = AxisPanelView.alloc().initWithFrame_(NSMakeRect(0, 0, 220, EMPTY_HEIGHT))
		view.setTranslatesAutoresizingMaskIntoConstraints_(False)
		self.heightConstraint = NSLayoutConstraint.constraintWithItem_attribute_relatedBy_toItem_attribute_multiplier_constant_(
			view, NSLayoutAttributeHeight, NSLayoutRelationEqual, None, 0, 1.0, EMPTY_HEIGHT
		)
		view.addConstraint_(self.heightConstraint)

		self.emptyLabel = makeLabel("Select a glyph with a component", NSMakeRect(SIDE, 7, 220 - SIDE * 2, 16), grey=True)
		view.addSubview_(self.emptyLabel)

		self.baseLabel = makeLabel("", NSMakeRect(SIDE, 4, 100, 16), bold=True)
		view.addSubview_(self.baseLabel)
		self.masterLabel = makeLabel("", NSMakeRect(110, 4, 220 - 110 - SIDE, 16), grey=True)
		self.masterLabel.setAlignment_(NSTextAlignmentRight)
		view.addSubview_(self.masterLabel)

		self.componentPopup = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(SIDE - 2, 2, 104, 20), False)
		self.componentPopup.setFont_(NSFont.boldSystemFontOfSize_(11))
		self.componentPopup.cell().setControlSize_(1)
		self.componentPopup.setBordered_(False)
		self.componentPopup.setTarget_(self)
		self.componentPopup.setAction_("componentPicked:")
		view.addSubview_(self.componentPopup)

		self.noteLabel = makeLabel("", NSMakeRect(SIDE, 0, 220 - SIDE * 2, NOTE), grey=True)
		self.noteLabel.setFont_(NSFont.systemFontOfSize_(10))
		self.noteLabel.cell().setWraps_(True)
		self.noteLabel.cell().setLineBreakMode_(0)
		view.addSubview_(self.noteLabel)

		self.allButton = self.makeButton(view, "All masters", "allMasters:", "Give the other masters the same change this master has. Beyond the masters it extrapolates.")
		self.resetButton = self.makeButton(view, "Reset", "resetValues:", "Back to a plain component of the base glyph. Size and place stay.")
		self.dialog = view
		view.onResize = self.arrange
		view.onPlaced = self.placed
		PALETTES.append(self)

	@objc.python_method
	def makeField(self, view, action, tip, tag=0):
		field = AxisStepField.alloc().initWithFrame_(NSMakeRect(SIDE + LABEL, 0, FIELD_WIDTH, FIELD_HEIGHT))
		field.onStep = self.stepped
		field.setFont_(NSFont.systemFontOfSize_(11))
		field.cell().setControlSize_(1)
		field.cell().setSendsActionOnEndEditing_(True)
		field.setTarget_(self)
		field.setAction_(action)
		field.setTag_(tag)
		field.setToolTip_(tip)
		view.addSubview_(field)
		return field

	@objc.python_method
	def makeButton(self, view, title, action, tip):
		button = NSButton.alloc().initWithFrame_(NSMakeRect(SIDE, 0, 90, 20))
		button.setTitle_(title)
		button.setBezelStyle_(1)
		button.setFont_(NSFont.systemFontOfSize_(11))
		button.cell().setControlSize_(1)
		button.setTarget_(self)
		button.setAction_(action)
		button.setToolTip_(tip)
		view.addSubview_(button)
		return button

	@objc.python_method
	def start(self):
		center = NSNotificationCenter.defaultCenter()
		center.addObserver_selector_name_object_(self, "somethingChanged:", UPDATE_INTERFACE, None)
		center.addObserver_selector_name_object_(self, "somethingChanged:", CHANGED, None)
		self.refresh()

	def __del__(self):
		try:
			NSNotificationCenter.defaultCenter().removeObserver_(self)
		except Exception:
			pass

	def somethingChanged_(self, notification):
		try:
			self.refresh()
		except Exception:
			print(traceback.format_exc())

	def minHeight(self):
		return int(self.heightConstraint.constant())

	def maxHeight(self):
		return int(self.heightConstraint.constant())

	# ---- what is selected -----------------------------------------------------

	@objc.python_method
	def font(self):
		try:
			font = self.windowController().document().font
			if font is not None:
				return font
		except Exception:
			pass
		return Glyphs.font

	@objc.python_method
	def selection(self):
		"""(font, [(glyph, master id)], component index) for the selected layers that have that component."""
		font = self.font()
		if font is None:
			return None, [], 0
		layers = list(font.selectedLayers or [])
		if not layers:
			layers = self.heldLayers(font)
		if not layers:
			return font, [], 0
		first = layers[0]
		index = self.componentIndex
		try:
			components = list(first.components)
			for item in first.selection:
				if isinstance(item, GSComponent):
					for position, component in enumerate(components):
						if component is item:
							index = position
					break
		except Exception:
			pass
		if index >= len(first.components):
			index = 0
		targets = []
		seen = set()
		for layer in layers:
			glyph = layer.parent
			if glyph is None or glyph.name in seen:
				continue
			masterId = layer.associatedMasterId
			if engine.masterById(font, masterId) is None:
				continue
			if engine.componentAt(glyph.layers[font.masters[0].id], index) is None or engine.componentAt(glyph.layers[masterId], index) is None:
				continue
			if engine.helperData(glyph):
				continue  # a helper glyph itself is not edited here
			seen.add(glyph.name)
			targets.append((glyph, masterId))
		return font, targets, index

	@objc.python_method
	def heldLayers(self, font):
		"""The layers this panel just worked on, while Glyphs has nothing selected to offer.

		Glyphs 4 answers an empty selection right after a glyph is added to the font (which is
		what the first value of a component does: its helper glyph is made), until its next pass."""
		held = self.held
		if held is None or held[0] is not font or time.time() > held[2]:
			return []
		layers = []
		for glyphName, masterId in held[1]:
			glyph = font.glyphForName_(glyphName)
			if glyph is not None and glyph.layers[masterId] is not None:
				layers.append(glyph.layers[masterId])
		return layers

	# ---- showing --------------------------------------------------------------

	@objc.python_method
	def buildAxisRows(self, font):
		for control in self.axisFields + self.axisLabels + self.axisSliders:
			control.removeFromSuperview()
		self.axisFields = []
		self.axisLabels = []
		self.axisSliders = []
		for index, axis in enumerate(font.axes):
			label = makeLabel(axis.name, NSMakeRect(SIDE, 0, LABEL, 16))
			self.dialog.addSubview_(label)
			self.axisLabels.append(label)
			field = self.makeField(self.dialog, "axisChanged:", "%s of the base glyph in this master. Empty: the master's own value. Values beyond the masters extrapolate." % axis.name, tag=index)
			self.axisFields.append(field)
			slider = NSSlider.alloc().initWithFrame_(NSMakeRect(SIDE + LABEL + FIELD_WIDTH + 6, 0, 60, FIELD_HEIGHT))
			slider.cell().setControlSize_(1)
			slider.setControlSize_(1)
			slider.setContinuous_(True)
			slider.setTarget_(self)
			slider.setAction_("sliderMoved:")
			slider.setTag_(index)
			slider.setToolTip_("%s of the base glyph in this master: the masters' range and a quarter more at each end." % axis.name)
			self.dialog.addSubview_(slider)
			self.axisSliders.append(slider)
		self.axisCount = len(font.axes)

	@objc.python_method
	def setHeight(self, height):
		if abs(self.heightConstraint.constant() - height) > 0.5:
			self.heightConstraint.setConstant_(height)
			self.dialog.invalidateIntrinsicContentSize()

	@objc.python_method
	def put(self, field, text):
		"""Set a field unless somebody is typing in it."""
		if field.currentEditor() is None and field.stringValue() != text:
			field.setStringValue_(text)

	@objc.python_method
	def refresh(self):
		if self.pending is not None:
			return  # a slider is being dragged: the controls show what is under the mouse, not what is stored
		font, targets, index = self.selection()
		if not targets:
			self.target = None
			self.showing = None
			self.arrange()
			return
		if self.axisCount != len(font.axes) or [label.stringValue() for label in self.axisLabels] != [axis.name for axis in font.axes]:
			self.buildAxisRows(font)
		glyph, masterId = targets[0]
		master = engine.masterById(font, masterId)
		layer = glyph.layers[masterId]
		sourceName, locations = engine.currentLocations(font, glyph, index)

		# header: base glyph (a menu when the glyph has several components) and the master the values are for
		names = [engine.describe(font, glyph, position)[0] or c.componentName for position, c in enumerate(layer.components)]
		several = len(names) > 1
		title = sourceName if len(targets) == 1 else "%s + %d" % (sourceName, len(targets) - 1)
		if several:
			titles = ["%d  %s" % (position + 1, name) for position, name in enumerate(names)]
			if [str(t) for t in self.componentPopup.itemTitles()] != titles:
				self.componentPopup.removeAllItems()
				self.componentPopup.addItemsWithTitles_(titles)
			self.componentPopup.selectItemAtIndex_(index)
		else:
			self.baseLabel.setStringValue_(title)
		self.masterLabel.setStringValue_(master.name)

		# no axis components inside axis components
		modified = not engine.isOwn(font, locations)
		problem = None if modified else engine.nestingProblem(font, glyph, index)
		if problem:
			self.noteLabel.setStringValue_(
				"%s already has axis components: no values here." % sourceName if problem == "base"
				else "%s is the base of an axis component: no values here." % glyph.name
			)
		for axisIndex, field in enumerate(self.axisFields):
			own = float(master.axes[axisIndex])
			value = locations[masterId][axisIndex]
			field.setPlaceholderString_(number(own))
			field.setEnabled_(not problem)
			self.put(field, "" if abs(value - own) < 0.0005 else number(value))
			slider = self.axisSliders[axisIndex]
			low, high = engine.sliderRange(font, axisIndex)
			slider.setMinValue_(low)
			slider.setMaxValue_(high)
			slider.setEnabled_(high > low and not problem)
			slider.setDoubleValue_(value)
		self.allButton.setEnabled_(modified and len(font.masters) > 1)
		self.resetButton.setEnabled_(modified)
		self.showing = dict(several=several, note=bool(problem))
		self.target = (glyph.name, masterId)
		self.arrange()

	# ---- placing: the panel fits the width the sidebar has -----------------------

	@objc.python_method
	def placed(self):
		"""The panel is in a window: follow the width of the sidebar it sits in.

		The panes of the sidebar can be wider than the sidebar itself (they are as wide as the widest
		one asks for), and then they are cut at its edge without being told: the width that counts
		is the one that shows."""
		scroll = self.dialog.enclosingScrollView()
		if scroll is self.watchedScroll:
			return
		center = NSNotificationCenter.defaultCenter()
		if self.watchedScroll is not None:
			center.removeObserver_name_object_(self, NSViewFrameDidChangeNotification, self.watchedScroll)
		self.watchedScroll = scroll
		if scroll is not None:
			scroll.setPostsFrameChangedNotifications_(True)
			center.addObserver_selector_name_object_(self, "sidebarResized:", NSViewFrameDidChangeNotification, scroll)
		self.arrange()

	def sidebarResized_(self, notification):
		try:
			self.arrange()
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def usableWidth(self):
		view = self.dialog
		width = view.bounds().size.width
		for seen in (view.visibleRect().size.width, self.watchedScroll.contentSize().width if self.watchedScroll is not None else 0):
			if 40 < seen < width:
				width = seen
		return width

	@objc.python_method
	def placeButton(self, button, x, y, width):
		"""Put what the button draws at x, that wide (Glyphs 3 draws its buttons inset in their frame)."""
		insets = button.alignmentRectInsets()
		button.setFrame_(NSMakeRect(x - insets.left, y, width + insets.left + insets.right, 20))

	@objc.python_method
	def arrange(self, width=None):
		"""Place what refresh() decided to show, for the width there is (`width` given: to try one out)."""
		rows = self.axisFields + self.axisLabels + self.axisSliders
		controls = [self.baseLabel, self.masterLabel, self.componentPopup, self.allButton, self.resetButton, self.noteLabel]
		width = float(width) if width is not None else self.usableWidth()
		inner = max(width - SIDE * 2, 60.0)
		showing = self.showing
		if showing is None:
			for control in controls + rows:
				control.setHidden_(True)
			self.emptyLabel.setHidden_(False)
			self.emptyLabel.setFrame_(NSMakeRect(SIDE, 7, inner, 16))
			self.setHeight(EMPTY_HEIGHT)
			return
		self.emptyLabel.setHidden_(True)
		small = NSFont.systemFontOfSize_(11)

		# header: the master's name takes what it needs, up to less than half; the glyph's name the rest
		masterWidth = min(textWidth(str(self.masterLabel.stringValue()), small) + 6, inner * 0.45)
		baseWidth = inner - masterWidth - 4
		self.componentPopup.setHidden_(not showing["several"])
		self.baseLabel.setHidden_(showing["several"])
		self.baseLabel.setFrame_(NSMakeRect(SIDE, 4, baseWidth, 16))
		self.componentPopup.setFrame_(NSMakeRect(SIDE - 2, 2, baseWidth + 2, 20))
		self.masterLabel.setHidden_(False)
		self.masterLabel.setFrame_(NSMakeRect(SIDE + inner - masterWidth, 4, masterWidth, 16))
		y = HEADER

		if showing["note"]:
			height = max(self.noteLabel.cell().cellSizeForBounds_(NSMakeRect(0, 0, inner, 400)).height, 14.0)
			self.noteLabel.setHidden_(False)
			self.noteLabel.setFrame_(NSMakeRect(SIDE, y, inner, height))
			y += height + 2
		else:
			self.noteLabel.setHidden_(True)

		# an axis: its name and value on a line, its slider under them, as wide as the panel.
		# The names get the width of the longest one, and the values start where they end.
		texts = [str(label.stringValue()) for label in self.axisLabels]
		wanted = max([textWidth(text, small) for text in texts] or [LABEL]) + 8
		labelWidth = max(min(wanted, inner - FIELD_WIDTH), LABEL_MIN)
		for axisIndex, field in enumerate(self.axisFields):
			label = self.axisLabels[axisIndex]
			label.setHidden_(False)
			label.setFrame_(NSMakeRect(SIDE, y + 2, labelWidth, 16))
			field.setHidden_(False)
			field.setFrame_(NSMakeRect(SIDE + labelWidth, y, FIELD_WIDTH, FIELD_HEIGHT))
			y += SLIDER_ROW
			slider = self.axisSliders[axisIndex]
			slider.setHidden_(False)
			slider.setFrame_(NSMakeRect(SIDE, y, inner, FIELD_HEIGHT))
			y += ROW
		y += 2
		self.allButton.setHidden_(False)
		self.resetButton.setHidden_(False)
		half = (inner - GAP) / 2.0
		if half >= BUTTON_MIN:
			self.placeButton(self.allButton, SIDE, y, half)
			self.placeButton(self.resetButton, SIDE + half + GAP, y, half)
		else:
			self.placeButton(self.allButton, SIDE, y, inner)
			y += BUTTON_ROW
			self.placeButton(self.resetButton, SIDE, y, inner)
		y += BUTTONS
		self.setHeight(y + 2)

	# ---- doing ----------------------------------------------------------------

	@objc.python_method
	def apply(self, action):
		"""Run action(font, glyph, index, masterId) on every selected glyph, as one undo step per glyph."""
		font, targets, index = self.selection()
		if not targets:
			return
		self.held = (font, [(glyph.name, masterId) for glyph, masterId in targets], time.time() + 1.0)
		plugin = AxisComponentsPlugin.sharedInstance
		watcher = plugin.watcherFor(font) if plugin is not None else None
		font.disableUpdateInterface()
		try:
			interpolator = engine.Interpolator(font)
			for glyph, masterId in targets:
				glyph.beginUndo()
				try:
					action(font, glyph, index, masterId, interpolator)
				finally:
					glyph.endUndo()
			self.lastError = None
		except Exception:
			self.lastError = traceback.format_exc()
			print(self.lastError)
		finally:
			font.enableUpdateInterface()
		if watcher is not None and watcher.stamps is not None:
			watcher.snapshot()  # the helpers are already filled: nothing for the next look to do
		self.refresh()
		# and once more when Glyphs has caught up
		self.performSelector_withObject_afterDelay_("somethingChanged:", None, 0.3)

	@objc.python_method
	def typed(self, sender, allowEmpty=False):
		"""(ok, number or None) from a field."""
		text = sender.stringValue().strip().replace(",", ".").replace("%", "")
		if text == "":
			return allowEmpty, None
		try:
			return True, float(text)
		except ValueError:
			NSBeep()
			return False, None

	@objc.python_method
	def stepped(self, field, step):
		"""An arrow key in a field: the value goes up or down by `step` and is applied at once, as if typed.
		An empty axis field starts from the master's own value (the grey number it shows)."""
		ok, value = self.typed(field, allowEmpty=True)
		if not ok:
			return
		if value is None:
			try:
				value = float(str(field.placeholderString() or "").replace(",", "."))
			except ValueError:
				return
		text = number(round(value + step, 3))
		field.setStringValue_(text)
		editor = field.currentEditor()
		if editor is not None:
			editor.setString_(text)
			editor.setSelectedRange_(NSMakeRange(0, len(text)))
		self.axisChanged_(field)

	def axisChanged_(self, sender):
		ok, value = self.typed(sender, allowEmpty=True)
		if not ok:
			self.refresh()
			return
		axisIndex = int(sender.tag())
		self.apply(lambda font, glyph, index, masterId, interpolator: engine.setAxisValue(font, glyph, index, masterId, axisIndex, value, interpolator))

	# A slider shows each value under the mouse in the helper's outline only (no undo steps, nothing
	# written on the component) and writes the value when the mouse lets go.

	def sliderMoved_(self, sender):
		event = NSApplication.sharedApplication().currentEvent()
		dragging = event is not None and event.type() in (1, 6)  # left mouse down, left mouse dragged
		try:
			self.slide(int(sender.tag()), float(round(sender.doubleValue())), dragging)
		except Exception:
			self.lastError = traceback.format_exc()
			print(self.lastError)

	@objc.python_method
	def slide(self, axisIndex, value, dragging):
		font, targets, index = self.selection()
		if not targets:
			return
		self.axisFields[axisIndex].setStringValue_(number(value))
		NSObject.cancelPreviousPerformRequestsWithTarget_selector_object_(self, "commitSlider:", None)
		if dragging:
			if self.pending is None:
				self.dragSpacing = dict((glyph.name, dict((m.id, engine.spacing(glyph.layers[m.id])) for m in font.masters)) for glyph, masterId in targets)
			interpolator = engine.Interpolator(font)
			if all(engine.preview(font, glyph, index, masterId, axisIndex, value, interpolator) for glyph, masterId in targets):
				self.pending = (axisIndex, value)
				Glyphs.redraw()
				# should the mouse be let go without a last message from the slider
				self.performSelector_withObject_afterDelay_("commitSlider:", None, 0.4)
				return
			# a plain component has no helper to draw in yet: its first value is written at once
		self.commit(axisIndex, value)

	def commitSlider_(self, sender):
		if self.pending is None:
			return
		if NSEvent.pressedMouseButtons():
			self.performSelector_withObject_afterDelay_("commitSlider:", None, 0.4)
			return
		self.commit(self.pending[0], self.pending[1])

	@objc.python_method
	def commit(self, axisIndex, value):
		held = self.dragSpacing or {}
		self.pending = None
		self.dragSpacing = None
		self.apply(lambda font, glyph, index, masterId, interpolator: engine.setAxisValue(font, glyph, index, masterId, axisIndex, value, interpolator, before=held.get(glyph.name)))

	def allMasters_(self, sender):
		self.apply(lambda font, glyph, index, masterId, interpolator: engine.offsetAllMasters(font, glyph, index, masterId, interpolator))

	def resetValues_(self, sender):
		self.apply(lambda font, glyph, index, masterId, interpolator: engine.reset(font, glyph, index))

	def componentPicked_(self, sender):
		self.componentIndex = int(sender.indexOfSelectedItem())
		self.refresh()

	@objc.python_method
	def __file__(self):
		return __file__
