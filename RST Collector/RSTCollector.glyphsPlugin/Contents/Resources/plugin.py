# MenuTitle: RST Collector
# -*- coding: utf-8 -*-
# Version: 0.8
# Description: Keeps a log of the work done in Glyphs: active minutes per glyph and per node, drawing, spacing and kerning time, kerning pairs, undos, glyphs added and removed, work sessions, idle time, font growth, menu commands and scripts used. One JSON Lines file per person and month, and an HTML report. Glyphs 3 and Glyphs 4.
# Author: Reset Type Studio
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
from __future__ import division, print_function, unicode_literals

import os
import time
import traceback

import objc
from AppKit import (NSAlert, NSApp, NSApplicationWillTerminateNotification, NSEvent, NSFont, NSMakeRect, NSMenu, NSMenuItem,
	NSPopUpButton, NSRunLoop, NSRunLoopCommonModes, NSTextField, NSView, NSWorkspace)
from Foundation import NSFileManager, NSFullUserName, NSNotificationCenter, NSTimer, NSURL, NSUserDefaults
from GlyphsApp import DOCUMENTEXPORTED, DOCUMENTWASSAVED, Glyphs, Message, WINDOW_MENU
from GlyphsApp.plugins import GeneralPlugin

import collector_core
import collector_glyphs
import collector_report
from collector_core import FLUSH_INTERVAL, IDLE_LIMIT, SCHEMA, Recorder, Writer, stamp, withActivity

VERSION = "0.8"
ACTIVITY_WINDOW = 60.0  # seconds after a change during which the time in that font counts as that activity
TICK = 1.0  # seconds between heartbeats
MAX_FAILURES = 5  # heartbeats that may fail in a row before the log stops itself
STATE_ON, STATE_OFF = 1, 0
MENU_USED = "NSMenuDidSendActionNotification"
UNDONE = "NSUndoManagerDidUndoChangeNotification"
REDONE = "NSUndoManagerDidRedoChangeNotification"
LEFT_MOUSE_DOWN = 1 << 1  # NSEventMaskLeftMouseDown
FIRST_BUTTON = 1000  # NSAlertFirstButtonReturn
CHANGING_MENUS = ("Script", "Filter", "Glyph", "Path", "Edit", "Context")

# Preferences (all optional). They can also be given as launch arguments: -<key> <value>
PREF = "com.resettype.RSTCollector."
PREF_NAME = PREF + "name"  # whose log this is; default: the name of the Mac account
PREF_FOLDER = PREF + "folder"  # where the log files go; default: ~/Library/Application Support/RST Collector
PREF_IDLE = PREF + "idle"  # seconds without mouse or keyboard after which time stops counting
PREF_SELFTEST = PREF + "selftest"  # YES = once a font is open, run a few heartbeats as if Glyphs were in front and
# write the result to the log: for checking a copy of Glyphs that cannot be driven from outside

DEFAULT_FOLDER = "~/Library/Application Support/RST Collector"


def appName():
	"""Glyphs 3.5.1 (3536)"""
	name = "Glyphs"
	try:
		name += " %s" % Glyphs.versionString
		build = Glyphs.buildNumber
		try:
			build = int(float(build))
		except (TypeError, ValueError):
			pass
		name += " (%s)" % build
	except Exception:
		pass
	return name


class RSTCollectorPlugin(GeneralPlugin):
	"""Records in the background from the moment Glyphs starts, every time.
	Window > RST Collector can pause it until Glyphs is quit, and makes the report."""

	shared = None

	@objc.python_method
	def settings(self):
		self.name = "RST Collector"
		self.recorder = None
		self.timer = None
		self.clickMonitor = None
		self.user = "?"
		self.folder = None
		self.watches = {}  # id(font) -> FontWatch
		self.exports = {}  # (family, file) -> {extension: count}
		self.saved = []  # fonts saved since the last heartbeat
		self.previous = (None, None)  # the layer and key of the heartbeat before
		self.width = (None, None)  # the layer being edited and its width at the heartbeat before
		self.activity = None  # (id of the font, "drawing" | "spacing" | "kerning", mono time of the change)
		self.wasActive = False
		self.nextLook = 0.0
		self.failures = 0
		self.selfTestTries = 0
		self.resetOptions = []  # what the Reset Data dialog offers: [(label, [paths])]
		self.resetLabel = None

	@objc.python_method
	def start(self):
		RSTCollectorPlugin.shared = self
		try:
			submenu = NSMenu.alloc().initWithTitle_(self.name)
			for title, action in (("Recording", self.toggleRecording_), (None, None), ("Report", self.showReport_), ("Show Log Folder", self.showFolder_), ("Reset Data…", self.resetData_)):
				if title is None:
					submenu.addItem_(NSMenuItem.separatorItem())
					continue
				item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, "")
				item.setTarget_(self)
				submenu.addItem_(item)
			parent = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(self.name, None, "")
			parent.setSubmenu_(submenu)
			Glyphs.menu[WINDOW_MENU].append(parent)
			self.turnOn()  # always: a pause never outlives the session
		except Exception:
			print(traceback.format_exc())

	# ---- on / off ---------------------------------------------------------

	@objc.python_method
	def isOn(self):
		return self.recorder is not None

	def toggleRecording_(self, sender):
		try:
			if self.isOn():
				self.turnOff()
			else:
				self.turnOn()
		except Exception:
			print(traceback.format_exc())
			Message("Something went wrong. Details are in Window > Macro Panel.", self.name)

	def validateMenuItem_(self, item):
		if "toggleRecording" in str(item.action()):
			item.setState_(STATE_ON if self.isOn() else STATE_OFF)
		return True

	@objc.python_method
	def readPreferences(self):
		defaults = NSUserDefaults.standardUserDefaults()
		self.user = str(defaults.stringForKey_(PREF_NAME) or NSFullUserName() or "").strip() or "?"
		self.folder = os.path.expanduser(str(defaults.stringForKey_(PREF_FOLDER) or DEFAULT_FOLDER))
		return defaults.doubleForKey_(PREF_IDLE) or IDLE_LIMIT

	@objc.python_method
	def turnOn(self):
		idleLimit = self.readPreferences()
		self.recorder = Recorder(Writer(self.folder, self.user), idleLimit, FLUSH_INTERVAL)
		self.watches = {}
		self.exports = {}
		self.saved = []
		self.previous = (None, None)
		self.width = (None, None)
		self.activity = None
		self.wasActive = False
		self.nextLook = 0.0
		self.failures = 0
		wall = time.time()
		self.recorder.add({
			"t": "session",
			"time": stamp(wall),
			"user": self.user,
			"app": appName(),
			"collector": VERSION,
			"schema": SCHEMA,
			"idle": idleLimit,
			"plugins": collector_glyphs.pluginNames(),
		}, wall)
		self.recorder.flush(wall)

		center = NSNotificationCenter.defaultCenter()
		center.addObserver_selector_name_object_(self, "menuUsed:", MENU_USED, None)
		# Undo and redo are counted where they happen, whether from the menu or the keyboard.
		center.addObserver_selector_name_object_(self, "undone:", UNDONE, None)
		center.addObserver_selector_name_object_(self, "redone:", REDONE, None)
		center.addObserver_selector_name_object_(self, "appWillTerminate:", NSApplicationWillTerminateNotification, None)
		Glyphs.addCallback(self.documentSaved, DOCUMENTWASSAVED)
		Glyphs.addCallback(self.documentExported, DOCUMENTEXPORTED)
		self.clickMonitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(LEFT_MOUSE_DOWN, self.mouseWentDown)
		self.timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(TICK, self, "tick:", None, True)
		self.timer.setTolerance_(TICK / 4.0)
		NSRunLoop.mainRunLoop().addTimer_forMode_(self.timer, NSRunLoopCommonModes)
		if NSUserDefaults.standardUserDefaults().boolForKey_(PREF_SELFTEST):
			self.selfTestTries = 12
			self.performSelector_withObject_afterDelay_("selfTest:", None, 5.0)

	def selfTest_(self, sender):
		if self.recorder is None:
			return
		font = Glyphs.font
		if font is None:
			self.selfTestTries -= 1
			if self.selfTestTries > 0:
				self.performSelector_withObject_afterDelay_("selfTest:", None, 5.0)
			return
		original = collector_glyphs.context
		try:
			window = font.parent.windowController().window()
			collector_glyphs.context = lambda ignored=None: original(window)
			mono = time.monotonic()
			for beat in range(12):
				self.step(mono + beat, time.time(), True, 0.0)
			wall = time.time()
			watches = dict((watch.fileName, [watch.ready(), len(watch.kinds)]) for watch in self.watches.values())
			self.recorder.add({"t": "selftest", "time": stamp(wall), "key": [str(part) for part in original(window)[2]], "fonts": watches, "failures": self.failures}, wall)
			self.flush(wall)
		except Exception:
			self.failed("selftest", traceback.format_exc())
			self.flush(time.time())
		finally:
			collector_glyphs.context = original

	@objc.python_method
	def turnOff(self, write=True):
		"""Off: what was gathered is written (unless write is False: Reset Data deletes
		it) and nothing keeps running."""
		if self.timer is not None:
			self.timer.invalidate()
			self.timer = None
		if self.clickMonitor is not None:
			NSEvent.removeMonitor_(self.clickMonitor)
			self.clickMonitor = None
		if self.recorder is None:
			return
		center = NSNotificationCenter.defaultCenter()
		center.removeObserver_name_object_(self, MENU_USED, None)
		center.removeObserver_name_object_(self, UNDONE, None)
		center.removeObserver_name_object_(self, REDONE, None)
		center.removeObserver_name_object_(self, NSApplicationWillTerminateNotification, None)
		for callback, hook in ((self.documentSaved, DOCUMENTWASSAVED), (self.documentExported, DOCUMENTEXPORTED)):
			try:
				Glyphs.removeCallback(callback, hook)
			except Exception:
				print(traceback.format_exc())
		if write:
			try:
				self.flush(time.time(), final=True)
			except Exception:
				print(traceback.format_exc())
		self.recorder = None
		self.watches = {}
		self.previous = (None, None)
		self.width = (None, None)

	def appWillTerminate_(self, notification):
		self.turnOff()

	# ---- the heartbeat ----------------------------------------------------

	def tick_(self, timer):
		if self.recorder is None:
			return
		try:
			self.step(time.monotonic(), time.time(), bool(NSApp.isActive()), collector_glyphs.idleSeconds())
			self.failures = 0
		except Exception:
			self.failed("heartbeat", traceback.format_exc())

	@objc.python_method
	def step(self, mono, wall, active, idle):
		recorder = self.recorder
		font, layer, key, details = collector_glyphs.context() if active else (None, None, None, None)

		# Fonts are looked at while Glyphs is in front, and once more as it goes to the back.
		edits = []
		if (active and mono >= self.nextLook) or (self.wasActive and not active):
			cost, edits = self.lookAtFonts(mono, wall, font, layer, key)
			# A very large font takes longer to look at: do it less often.
			self.nextLook = mono + max(TICK * 0.9, cost * 50.0)

		# Time in a glyph counts as what was last changed in that font, for a minute.
		if key is not None and key[2] == "edit":
			key = withActivity(key, self.recentActivity(font, mono))
		for which in edits:
			target = key if which == "now" else self.previous[1]
			if target is not None:
				recorder.addEdit(target, wall)
		recorder.tick(mono, wall, active, idle, key)
		if key is not None and details:
			recorder.note(key, details)

		self.classifyFonts(wall)
		self.previous = (layer, key)
		self.width = (layer, collector_glyphs.layerWidth(layer) if layer is not None else None)

		if self.wasActive and not active:
			self.flush(wall)
		elif recorder.due(mono):
			self.flush(wall, commit=False)  # the person may be away: the wait is not counted yet
		self.wasActive = active

	@objc.python_method
	def recentActivity(self, font, mono):
		if self.activity is None or font is None:
			return None
		fontId, kind, when = self.activity
		if fontId == id(font) and mono - when <= ACTIVITY_WINDOW:
			return kind
		return None

	@objc.python_method
	def lookAtFonts(self, mono, wall, front, layer, key):
		"""Returns (seconds it took, the edits of the layer being edited: "now" for the
		layer of this heartbeat, "before" for the one of the heartbeat before)."""
		recorder = self.recorder
		fonts = [font for font in Glyphs.fonts if font is not None]
		open_ = set(id(font) for font in fonts)
		for fontId in [fontId for fontId in self.watches if fontId not in open_]:
			self.watches.pop(fontId)  # the font was closed
		cost = 0.0
		edits = []
		for font in fonts:
			watch = self.watches.get(id(font))
			if watch is None:
				watch = self.watches[id(font)] = collector_glyphs.FontWatch(font)
			found = watch.look()
			kerning = watch.lookKerning()
			cost += watch.cost + watch.kerningCost
			if kerning is not None:
				self.kerningChanged(font, front, watch, kerning, mono, wall)
			if found is None:
				continue
			others = {}
			for name, layers in found["changed"].items():
				labels = []
				for changedLayer in layers:
					# The layer open for editing, now or a heartbeat ago: an edit of that glyph.
					if changedLayer is layer and key is not None:
						edits.append("now")
						self.activity = (id(font), self.editKind(changedLayer), mono)
					elif changedLayer is self.previous[0] and self.previous[1] is not None:
						edits.append("before")
						self.activity = (id(font), "drawing", mono)
					else:
						labels.append(collector_glyphs.labelText(font, changedLayer))
				if labels or not layers:
					others[name] = labels
			kinds = dict((name, watch.kinds[name][0]) for name in others if name in watch.kinds)
			recorder.addChange(watch.family, watch.fileName, others, kinds, mono, wall)
			recorder.addGlyphs(watch.family, watch.fileName, found["added"], found["removed"], found["renamed"], mono, wall)
		return cost, edits

	@objc.python_method
	def editKind(self, layer):
		"""Spacing when the width of the glyph moved (a sidebearing or the width itself),
		else drawing: outlines, components and anchors."""
		before, width = self.width
		if before is layer and width is not None:
			now = collector_glyphs.layerWidth(layer)
			if now is not None and abs(now - width) > 0.001:
				return "spacing"
		return "drawing"

	@objc.python_method
	def kerningChanged(self, font, front, watch, change, mono, wall):
		pairs = change["pairs"]
		if len(pairs) > collector_glyphs.AUTO_KERNING:
			self.recorder.addKerning(watch.family, watch.fileName, (), 0, 0, 0, len(pairs), wall)
			return
		byHand = set((left, right) for master, left, right in pairs)
		self.recorder.addKerning(watch.family, watch.fileName, byHand, len(pairs), change["added"], change["removed"], 0, wall)
		if font is front:
			self.activity = (id(font), "kerning", mono)

	@objc.python_method
	def classifyFonts(self, wall):
		"""The size of each font goes to the log when it has been read after opening,
		and again after a save if the numbers moved."""
		saved, self.saved = self.saved, []
		for watch in self.watches.values():
			event = None
			if watch.classify():
				event = "open"
			elif watch.ready() and any(font is watch.font for font in saved):
				event = "save"
			if event is None:
				continue
			shot = watch.snapshot()
			if event == "save" and shot == watch.written:
				continue
			watch.written = shot
			record = {"t": "font", "time": stamp(wall), "event": event, "font": watch.family, "file": watch.fileName}
			record.update(shot)
			self.recorder.add(record, wall)

	@objc.python_method
	def flush(self, wall, commit=True, final=False):
		for (family, fileName), formats in sorted(self.exports.items()):
			self.recorder.add({"t": "font", "time": stamp(wall), "event": "export", "font": family, "file": fileName, "count": sum(formats.values()), "formats": formats}, wall)
		self.exports = {}
		self.recorder.flush(wall, commit, final)

	@objc.python_method
	def failed(self, where, details):
		"""Something broke: say so in the log itself, and stop if it keeps breaking."""
		self.failures += 1
		print("RST Collector (%s):\n%s" % (where, details))
		try:
			wall = time.time()
			self.recorder.add({"t": "error", "time": stamp(wall), "where": where, "text": details[-1500:]}, wall)
		except Exception:
			pass
		if self.failures >= MAX_FAILURES:
			print("RST Collector stopped after %d errors in a row. Window > RST Collector > Recording turns it back on." % self.failures)
			self.turnOff()

	# ---- things Glyphs tells us -------------------------------------------

	def menuUsed_(self, notification):
		if self.recorder is None:
			return
		try:
			item = notification.userInfo().objectForKey_("MenuItem")
			label = collector_glyphs.menuLabel(item) if item is not None else None
			if label and label not in ("Edit > Undo", "Edit > Redo"):  # those are counted by undone: and redone:
				# Only commands that can change glyphs get the credit for a change that follows.
				credit = label.split(" > ")[0] in CHANGING_MENUS
				self.recorder.addMenu(label, time.monotonic(), time.time(), credit)
		except Exception:
			self.failed("menu", traceback.format_exc())

	def undone_(self, notification):
		self.undoSeen(notification, "Edit > Undo")

	def redone_(self, notification):
		self.undoSeen(notification, "Edit > Redo")

	@objc.python_method
	def undoSeen(self, notification, label):
		"""Every undo manager posts these, text fields and the Macro Panel too: only those
		of Glyphs (glyphs, fonts) count. An undo goes to the glyph being edited."""
		if self.recorder is None:
			return
		try:
			manager = notification.object()
			if manager is None:
				return
			ours = str(manager.className()).startswith("GS")
			if not ours:
				font = Glyphs.font
				document = font.parent if font is not None else None
				ours = document is not None and manager is document.undoManager()
			if not ours:
				return
			wall = time.time()
			self.recorder.addMenu(label, time.monotonic(), wall, False)
			where = self.previous[1]
			if label == "Edit > Undo" and where is not None and where[2] == "edit" and where[3]:
				self.recorder.addUndo(where, wall)
		except Exception:
			self.failed("undo", traceback.format_exc())

	@objc.python_method
	def mouseWentDown(self, event):
		"""Every click in Glyphs passes here on its way: it must come out untouched."""
		try:
			if self.recorder is not None:
				label = collector_glyphs.scriptButtonLabel(event)
				if label:
					self.recorder.addMenu(label, time.monotonic(), time.time(), True)
		except Exception:
			try:
				self.failed("click", traceback.format_exc())
			except Exception:
				pass
		return event

	@objc.python_method
	def documentSaved(self, notification):
		try:
			document = notification.object()
			font = getattr(document, "font", None)
			if font is not None:
				self.saved.append(font)
		except Exception:
			self.failed("save", traceback.format_exc())

	@objc.python_method
	def documentExported(self, notification):
		try:
			# Glyphs sends a dictionary with the path of the font file that was written.
			source = notification.object()
			path = None
			instance = None
			for holder in (source, notification.userInfo()):
				if holder is not None and hasattr(holder, "objectForKey_"):
					path = path or holder.objectForKey_("fontFilePath")
					instance = instance or holder.objectForKey_("instance")
			font = getattr(instance, "font", None) or getattr(source, "font", None) or Glyphs.font
			if font is None or not hasattr(font, "familyName"):
				return
			extension = os.path.splitext(str(path))[1].lstrip(".").lower() if path else ""
			formats = self.exports.setdefault(collector_glyphs.fontNames(font), {})
			formats[extension or "font"] = formats.get(extension or "font", 0) + 1
			self.recorder.touch()
		except Exception:
			self.failed("export", traceback.format_exc())

	# ---- the menu ---------------------------------------------------------

	def showFolder_(self, sender):
		try:
			self.readPreferences()
			if self.recorder is not None:
				self.flush(time.time())
			if not os.path.isdir(self.folder):
				os.makedirs(self.folder)
			NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(self.folder))
		except Exception:
			print(traceback.format_exc())
			Message("Something went wrong. Details are in Window > Macro Panel.", self.name)

	def showReport_(self, sender):
		"""Every month and year recorded so far as one HTML page, opened in the browser."""
		try:
			idleLimit = self.readPreferences()
			wall = time.time()
			if self.recorder is not None:
				self.flush(wall)
			extra = self.recorder.openRecords() if self.recorder is not None else []
			path = collector_report.build(self.folder, self.user, self.reportHeader(wall, idleLimit), extra)
			if path is None:
				Message("Nothing has been recorded yet.", self.name)
			else:
				NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(path))
		except Exception:
			print(traceback.format_exc())
			Message("Something went wrong. Details are in Window > Macro Panel.", self.name)

	def resetData_(self, sender):
		"""Asks which months to delete, then moves their files to the Trash."""
		try:
			idleLimit = self.readPreferences()
			wall = time.time()
			if self.recorder is not None:
				self.flush(wall)
			choices = collector_core.resetChoices(self.folder, self.user, wall)
			if not choices:
				Message("There is no recorded data to delete.", self.name)
				return
			paths = self.askWhatToReset(choices)
			if paths:
				self.resetPaths(paths, time.time(), idleLimit)
		except Exception:
			print(traceback.format_exc())
			Message("Something went wrong. Details are in Window > Macro Panel.", self.name)

	@objc.python_method
	def askWhatToReset(self, choices):
		"""The paths chosen in the dialog, or None when it was cancelled."""
		alert = NSAlert.alloc().init()
		alert.setMessageText_("Reset Data")
		alert.setInformativeText_("Choose what to delete from %s's record. The files go to the Trash, so they can still be taken back from there." % self.user)
		deleteButton = alert.addButtonWithTitle_("Move to Trash")
		alert.addButtonWithTitle_("Cancel")
		try:
			deleteButton.setHasDestructiveAction_(True)
		except Exception:
			pass
		view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 320, 60))
		popup = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(-2, 30, 300, 26), False)
		popup.removeAllItems()
		self.resetOptions = []
		for choice in choices:
			if choice is None:
				popup.menu().addItem_(NSMenuItem.separatorItem())
				continue
			item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(choice[0], None, "")
			item.setTag_(len(self.resetOptions))
			popup.menu().addItem_(item)
			self.resetOptions.append(choice)
		popup.setTarget_(self)
		popup.setAction_("resetChoiceChanged:")
		label = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 320, 22))
		for setter in ("setBezeled_", "setDrawsBackground_", "setEditable_", "setSelectable_"):
			getattr(label, setter)(False)
		label.setFont_(NSFont.systemFontOfSize_(NSFont.smallSystemFontSize()))
		self.resetLabel = label
		view.addSubview_(popup)
		view.addSubview_(label)
		alert.setAccessoryView_(view)
		self.resetChoiceChanged_(popup)
		try:
			answer = alert.runModal()
		finally:
			self.resetLabel = None
		if answer != FIRST_BUTTON:
			return None
		item = popup.selectedItem()
		return list(self.resetOptions[item.tag()][1]) if item is not None else None

	def resetChoiceChanged_(self, popup):
		item = popup.selectedItem()
		if item is None or self.resetLabel is None:
			return
		label, paths = self.resetOptions[item.tag()]
		records = collector_core.countRecords(paths)
		text = "%d month%s, %s record%s." % (len(paths), "" if len(paths) == 1 else "s", "{:,}".format(records), "" if records == 1 else "s")
		current = collector_core.logPath(self.folder, self.user, time.time())
		if any(os.path.basename(path) == os.path.basename(current) for path in paths):
			text += " Recording starts again from now."
		self.resetLabel.setStringValue_(text)

	@objc.python_method
	def resetPaths(self, paths, wall, idleLimit):
		"""Moves the month files to the Trash. When the month going on is one of them,
		what was gathered but not yet written goes too, and recording starts afresh."""
		current = collector_core.logPath(self.folder, self.user, wall)
		restart = self.recorder is not None and any(os.path.basename(path) == os.path.basename(current) for path in paths)
		if restart:
			self.turnOff(write=False)
		manager = NSFileManager.defaultManager()
		moved, failed = [], []
		for path in paths:
			if not os.path.exists(path):
				continue
			done, where, error = manager.trashItemAtURL_resultingItemURL_error_(NSURL.fileURLWithPath_(path), None, None)
			(moved if done else failed).append(path)
		# The report would still show what was deleted: make it again, or send it along.
		report = collector_report.reportPath(self.folder, self.user)
		if os.path.exists(report):
			if collector_core.logFiles(self.folder, self.user):
				collector_report.build(self.folder, self.user, self.reportHeader(wall, idleLimit))
			else:
				manager.trashItemAtURL_resultingItemURL_error_(NSURL.fileURLWithPath_(report), None, None)
		if restart:
			self.turnOn()
		if failed:
			Message("%d file%s could not be moved to the Trash:\n%s" % (len(failed), "" if len(failed) == 1 else "s", "\n".join(os.path.basename(path) for path in failed)), self.name)
		return moved

	@objc.python_method
	def reportHeader(self, wall, idleLimit):
		"""Who made the report, from which copy of Glyphs, and when."""
		return {"time": stamp(wall), "app": appName(), "collector": VERSION, "idle": idleLimit}

	@objc.python_method
	def __file__(self):
		"""Please leave this method unchanged"""
		return __file__
