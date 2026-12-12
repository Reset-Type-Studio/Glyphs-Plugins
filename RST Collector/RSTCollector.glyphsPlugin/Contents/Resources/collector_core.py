# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""RST Collector: what gets counted and how it is written. Nothing here knows about Glyphs.

The log is JSON Lines: one record per line, one file per person and month
("<name> 2026-12.jsonl"). Record types ("t"):

session  Glyphs was started: who, which app, which plug-ins, the idle limit in use.
work     Active time in one place. "secs" only counts time with Glyphs in front and
         the mouse or keyboard in use; a pause longer than the idle limit is left out.
         "where" is "edit" (a glyph open in a tab), "font" (font view) or "other"
         (Font Info, Macro Panel, dialogs). "edits" counts the changes seen in that
         glyph layer while it was the one being edited, "undos" the times something was
         undone there (from the menu or with the keyboard). "activity" says what the last change in that font was, if it
         was less than a minute before: "drawing" (outlines, components, anchors),
         "spacing" (the width of the glyph changed) or "kerning" (pairs changed by hand).
         No "activity": nothing was changed in the last minute (looking, proofing).
         "nodes" and "contours": the size of the glyph the last time it was seen,
         per master (the average of the masters that have outlines).
change   Glyph layers that changed without being the layer open for editing: scripts,
         filters, commands run on a selection, editing several masters at once.
         "glyphs" maps each glyph to the layers that changed (none: only its name,
         colour, metrics keys or the like), "kinds" to what the glyph is made of.
glyphs   Glyphs added to, removed from or renamed in a font. The value of an added
         glyph is its kind: "composite" (components only), "outline", "mixed", "empty".
font     The size of a font when it is opened, saved (only if the numbers moved),
         exported or closed. "nodes" adds up the nodes of every master layer.
kerning  Kerning pairs changed in a font. "pairs": different pairs changed by hand,
         "changes": every change seen (a pair kerned in two masters counts twice),
         "added" and "removed" pairs, "auto": pairs changed many at a time (more than
         ten at once: scripts, plug-ins, imports), which are not counted as by hand.
block    A work session: active time with no break longer than 15 minutes. "secs" is
         the active time inside it.
clock    How long Glyphs was open ("open"), in front of the other applications
         ("front"), in front but with no mouse or keyboard for longer than the idle
         limit ("idle": left out of the work time), and counted as work ("work").
menu     How often each menu command was used.
error    Something failed inside the plug-in.

Records are written every few minutes, each kind in turn: the lines of a file are not
in strict order of time. Every record carries its own time.
"""
from __future__ import division, print_function, unicode_literals

import datetime
import io
import json
import os
import re

SCHEMA = 2
IDLE_LIMIT = 120.0  # seconds without mouse or keyboard after which time stops counting
FLUSH_INTERVAL = 300.0  # seconds between writes: what a crash can lose
MAX_STEP = 5.0  # a tick never counts for more than this (sleep, a script blocking Glyphs)
VIA_WINDOW = 3.0  # a change this soon after a menu command is credited to it
MAX_QUEUE = 20000  # records kept in memory while the log folder cannot be written
BLOCK_GAP = 900.0  # seconds without active time that end a work session

WORK_FIELDS = ("font", "file", "where", "glyph", "master", "layer", "tool", "kind", "cat", "script", "case", "window", "activity")


def stamp(wall):
	"""Local time with its UTC offset, to the second: 2026-12-06T01:00:14-03:00."""
	return datetime.datetime.fromtimestamp(wall).astimezone().isoformat(timespec="seconds")


def monthOf(wall):
	return datetime.datetime.fromtimestamp(wall).strftime("%Y-%m")


def fileStem(name):
	"""The person's name as it can stand in a file name."""
	stem = re.sub(r'[/\\:*?"<>|\x00-\x1f]', "", name or "").strip(" .")
	return stem[:60] or "Unnamed"


def logPath(folder, user, wall):
	return os.path.join(folder, "%s %s.jsonl" % (fileStem(user), monthOf(wall)))


def logFiles(folder, user):
	"""The month files of one person, oldest first."""
	pattern = re.compile(r"^%s \d{4}-\d{2}\.jsonl$" % re.escape(fileStem(user)))
	try:
		names = sorted(name for name in os.listdir(folder) if pattern.match(name))
	except OSError:
		names = []
	return [os.path.join(folder, name) for name in names]


MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def monthLabel(month):
	""""2026-12" -> "December 2026"."""
	try:
		return "%s %s" % (MONTH_NAMES[int(month[5:7]) - 1], month[:4])
	except (ValueError, IndexError):
		return month


def resetChoices(folder, user, wall):
	"""What Reset Data offers, as [(label, [paths])], None standing for a separator:
	each month, newest first; each year when there is more than one; everything when
	there is more than one month. Only this person's month files are offered."""
	months = sorted(((os.path.basename(path)[-len("2026-12.jsonl"):-len(".jsonl")], path) for path in logFiles(folder, user)), reverse=True)
	if not months:
		return []
	current = monthOf(wall)
	choices = [(monthLabel(month) + (" (this month)" if month == current else ""), [path]) for month, path in months]
	years = sorted(set(month[:4] for month, path in months), reverse=True)
	if len(years) > 1:
		choices.append(None)
		for year in years:
			choices.append(("All of %s" % year, [path for month, path in months if month.startswith(year)]))
	if len(months) > 1:
		choices.append(None)
		choices.append(("Everything", [path for month, path in months]))
	return choices


def countRecords(paths):
	count = 0
	for path in paths:
		try:
			with io.open(path, "r", encoding="utf-8") as handle:
				count += sum(1 for line in handle if line.strip())
		except (OSError, IOError):
			pass
	return count


class Writer(object):
	"""Appends records to the month file of the moment they end."""

	def __init__(self, folder, user):
		self.folder = folder
		self.user = user
		self.failed = None

	def write(self, records):
		"""records: [(wall time, dict)]. Returns True when everything is on disk."""
		if not records:
			return True
		byFile = {}
		for wall, record in records:
			byFile.setdefault(logPath(self.folder, self.user, wall), []).append(record)
		try:
			if not os.path.isdir(self.folder):
				os.makedirs(self.folder)
			for path in sorted(byFile):
				text = "".join(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n" for record in byFile[path])
				with io.open(path, "a", encoding="utf-8") as handle:
					handle.write(text)
			self.failed = None
			return True
		except (OSError, IOError) as error:
			self.failed = str(error)
			return False


class Recorder(object):
	"""Adds up active time, edits, changes and menu commands, and hands them to the
	writer every few minutes. Times: "mono" is a steady clock for measuring, "wall"
	the time of day for the records."""

	def __init__(self, writer, idleLimit=IDLE_LIMIT, flushInterval=FLUSH_INTERVAL):
		self.writer = writer
		self.idleLimit = idleLimit
		self.flushInterval = flushInterval
		self.lastMono = None
		self.lastWall = None
		self.pendingKey = None  # where the time since the last input would go
		self.pendingSecs = 0.0
		self.work = {}  # key -> {"start", "end", "secs", "edits", "undos"}
		self.details = {}  # key -> {"nodes", "contours"}: the size of the glyph there
		self.kerning = {}  # (font, file) -> what changed in its kerning
		self.block = None  # the work session going on: {"start", "end", "secs"}
		self.clock = None  # {"start", "end", "open", "front", "idle", "work"}
		self.changes = {}  # (font, file, via) -> {"start", "end", "glyphs": {name: set(layers)}}
		self.menu = {}  # command -> count
		self.menuStart = None
		self.menuEnd = None
		self.queue = []  # [(wall, record)] ready to be written
		self.firstUnwritten = None  # mono time of the oldest thing not yet on disk
		self.lastMenu = None  # (command, mono)

	# ---- time ---------------------------------------------------------------

	def tick(self, mono, wall, active, idle, key):
		"""One heartbeat. active: Glyphs is the front application. idle: seconds since
		the last mouse or keyboard event. key: where the person is (see workKey) or None."""
		elapsed = 0.0 if self.lastMono is None else max(0.0, mono - self.lastMono)
		step = min(elapsed, MAX_STEP)
		if self.lastWall is not None and datetime.date.fromtimestamp(wall) != datetime.date.fromtimestamp(self.lastWall):
			self.flush(self.lastWall, commit=False)  # midnight: yesterday's work is written with yesterday's date
		self.lastMono = mono
		self.lastWall = wall
		self.clockAdd(wall, "open", step)
		if active:
			self.clockAdd(wall, "front", step)
		if not active or key is None:
			# Leaving takes a click or a key, so the person was there until now.
			self.commitPending(wall)
			self.endBlockIfOver(wall)
			return
		if self.pendingKey is not None and key != self.pendingKey:
			# Going somewhere else also takes input: the wait belongs to the old place.
			self.commitPending(wall)
		if idle >= self.idleLimit:
			# Away for too long: the whole wait is left out.
			self.clockAdd(wall, "idle", self.pendingSecs + step)
			self.pendingKey = None
			self.pendingSecs = 0.0
			self.endBlockIfOver(wall)
			return
		if idle < elapsed:
			# Mouse or keyboard since the last tick: the wait before it was work too.
			self.pendingKey = key
			self.pendingSecs += step
			self.commitPending(wall)
		else:
			self.pendingKey = key
			self.pendingSecs += step

	def commitPending(self, wall):
		if self.pendingKey is not None and self.pendingSecs > 0.0:
			self.addWork(self.pendingKey, self.pendingSecs, 0, wall)
		self.pendingKey = None
		self.pendingSecs = 0.0

	def addWork(self, key, secs, edits, wall, undos=0):
		entry = self.work.get(key)
		if entry is None:
			entry = self.work[key] = {"start": wall - secs, "end": wall, "secs": 0.0, "edits": 0, "undos": 0}
		entry["secs"] += secs
		entry["edits"] += edits
		entry["undos"] += undos
		entry["end"] = wall
		if secs > 0.0:
			self.clockAdd(wall, "work", secs)
			self.extendBlock(wall - secs, wall, secs)
		self.touch()

	def addEdit(self, key, wall):
		"""The layer being edited changed."""
		self.addWork(key, 0.0, 1, wall)

	def addUndo(self, key, wall):
		"""Edit > Undo was used while working there."""
		self.addWork(key, 0.0, 0, wall, undos=1)

	def note(self, key, details):
		"""What is known about the place a key stands for, such as the size of the glyph."""
		self.details[key] = details

	# ---- sessions and the clock ------------------------------------------------

	def clockAdd(self, wall, field, secs):
		"""The clock is written with everything else and never asks for a write by
		itself, so a Glyphs left open in the back does not fill the log."""
		if secs <= 0.0:
			return
		if self.clock is None:
			self.clock = {"start": wall, "end": wall, "open": 0.0, "front": 0.0, "idle": 0.0, "work": 0.0}
		self.clock[field] += secs
		self.clock["end"] = wall

	def extendBlock(self, start, end, secs):
		if self.block is not None and start - self.block["end"] > BLOCK_GAP:
			self.closeBlock()
		if self.block is None:
			self.block = {"start": start, "end": end, "secs": 0.0}
		self.block["secs"] += secs
		self.block["end"] = max(self.block["end"], end)

	def endBlockIfOver(self, wall):
		if self.block is not None and wall - self.block["end"] > BLOCK_GAP:
			self.closeBlock()

	def blockRecord(self, block):
		return {"t": "block", "start": stamp(block["start"]), "end": stamp(block["end"]), "secs": round(block["secs"], 1)}

	def closeBlock(self):
		block, self.block = self.block, None
		if block is not None and block["secs"] > 0.0:
			self.add(self.blockRecord(block), block["end"])

	def openRecords(self):
		"""Records that are not finished yet and so not written: the session going on."""
		if self.block is not None and self.block["secs"] > 0.0:
			return [self.blockRecord(self.block)]
		return []

	# ---- everything else ----------------------------------------------------

	def via(self, mono):
		"""The menu command that probably caused what is happening now."""
		if self.lastMenu is not None and mono - self.lastMenu[1] <= VIA_WINDOW:
			return self.lastMenu[0]
		return None

	def addChange(self, font, fileName, glyphs, kinds, mono, wall):
		"""glyphs: {glyph name: [layer labels]} that changed outside the edited layer.
		kinds: {glyph name: kind} for those glyphs."""
		if not glyphs:
			return
		key = (font, fileName, self.via(mono))
		entry = self.changes.get(key)
		if entry is None:
			entry = self.changes[key] = {"start": wall, "end": wall, "glyphs": {}, "kinds": {}}
		entry["end"] = wall
		for name, layers in glyphs.items():
			entry["glyphs"].setdefault(name, set()).update(layers)
			if kinds.get(name):
				entry["kinds"][name] = kinds[name]
		self.touch()

	def addGlyphs(self, font, fileName, added, removed, renamed, mono, wall):
		if not (added or removed or renamed):
			return
		record = {"t": "glyphs", "time": stamp(wall), "font": font, "file": fileName}
		if added:
			record["added"] = added
		if removed:
			record["removed"] = sorted(removed)
		if renamed:
			record["renamed"] = renamed
		via = self.via(mono)
		if via:
			record["via"] = via
		self.add(record, wall)

	def addKerning(self, font, fileName, pairs, changes, added, removed, auto, wall):
		"""pairs: the (left, right) pairs changed by hand. auto: pairs changed in bulk."""
		entry = self.kerning.get((font, fileName))
		if entry is None:
			entry = self.kerning[(font, fileName)] = {"start": wall, "end": wall, "pairs": set(), "changes": 0, "added": 0, "removed": 0, "auto": 0}
		entry["end"] = wall
		entry["pairs"].update(pairs)
		entry["changes"] += changes
		entry["added"] += added
		entry["removed"] += removed
		entry["auto"] += auto
		self.touch()

	def addMenu(self, command, mono, wall, credit=True):
		"""credit: changes that follow within a moment are put down to this command."""
		self.menu[command] = self.menu.get(command, 0) + 1
		if self.menuStart is None:
			self.menuStart = wall
		self.menuEnd = wall
		if credit:
			self.lastMenu = (command, mono)
		self.touch()

	def add(self, record, wall):
		"""Any finished record."""
		self.queue.append((wall, record))
		self.touch()

	def touch(self):
		if self.firstUnwritten is None:
			self.firstUnwritten = self.lastMono if self.lastMono is not None else 0.0

	# ---- writing ------------------------------------------------------------

	def due(self, mono):
		return self.firstUnwritten is not None and mono - self.firstUnwritten >= self.flushInterval

	def flush(self, wall, commit=True, final=False):
		"""Write everything gathered so far. Returns True when nothing is left behind.
		commit: the wait since the last input is counted now (the person just did
		something: left Glyphs, quit, asked for the report). final: Glyphs is quitting
		or recording stops, so the session going on ends."""
		if commit:
			self.commitPending(wall)
		if final:
			self.closeBlock()
		for key in sorted(self.work, key=lambda k: self.work[k]["start"]):
			entry = self.work[key]
			record = {"t": "work", "start": stamp(entry["start"]), "end": stamp(entry["end"]), "secs": round(entry["secs"], 1)}
			for field, value in zip(WORK_FIELDS, key):
				if value is not None:
					record[field] = value
			if entry["edits"]:
				record["edits"] = entry["edits"]
			if entry["undos"]:
				record["undos"] = entry["undos"]
			for field, value in sorted((self.details.get(key) or {}).items()):
				if value is not None:
					record[field] = value
			self.queue.append((entry["end"], record))
		self.work = {}
		self.details = dict((key, value) for key, value in self.details.items() if key == self.pendingKey)
		for key in sorted(self.kerning, key=lambda k: self.kerning[k]["start"]):
			entry = self.kerning[key]
			record = {"t": "kerning", "start": stamp(entry["start"]), "end": stamp(entry["end"]), "font": key[0], "file": key[1], "pairs": len(entry["pairs"])}
			for field in ("changes", "added", "removed", "auto"):
				if entry[field]:
					record[field] = entry[field]
			self.queue.append((entry["end"], record))
		self.kerning = {}
		if self.clock is not None:
			clock, self.clock = self.clock, None
			record = {"t": "clock", "start": stamp(clock["start"]), "end": stamp(clock["end"])}
			for field in ("open", "front", "idle", "work"):
				record[field] = round(clock[field], 1)
			self.queue.append((clock["end"], record))
		for key in sorted(self.changes, key=lambda k: self.changes[k]["start"]):
			entry = self.changes[key]
			font, fileName, via = key
			record = {"t": "change", "start": stamp(entry["start"]), "end": stamp(entry["end"]), "font": font, "file": fileName}
			if via:
				record["via"] = via
			record["glyphs"] = dict((name, sorted(layers)) for name, layers in sorted(entry["glyphs"].items()))
			record["kinds"] = dict(sorted(entry["kinds"].items()))
			self.queue.append((entry["end"], record))
		self.changes = {}
		if self.menu:
			record = {"t": "menu", "start": stamp(self.menuStart), "end": stamp(self.menuEnd), "counts": dict(sorted(self.menu.items()))}
			self.queue.append((self.menuEnd, record))
			self.menu = {}
			self.menuStart = self.menuEnd = None
		if not self.queue:
			self.firstUnwritten = None
			return True
		if self.writer.write(self.queue):
			self.queue = []
			self.firstUnwritten = None
			return True
		# The folder cannot be written (a disk that is not there): keep everything and try later.
		del self.queue[:-MAX_QUEUE]
		self.firstUnwritten = self.lastMono
		return False


def workKey(font=None, fileName=None, where=None, glyph=None, master=None, layer=None, tool=None, kind=None, cat=None, script=None, case=None, window=None, activity=None):
	"""Where the person is, as the key under which time is added up. Same order as WORK_FIELDS."""
	return (font, fileName, where, glyph, master, layer, tool, kind, cat, script, case, window, activity)


def withActivity(key, activity):
	return key[:-1] + (activity,)
