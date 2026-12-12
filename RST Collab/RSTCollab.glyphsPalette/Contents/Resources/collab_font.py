# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""RST Collab: a Glyphs font as the session rules (collab_sync) want to see it.

A layer travels as the property list Glyphs itself writes to a file (XML, so
that equal layers give equal bytes). Taking a layer in means building a new
GSLayer from those bytes and putting it in the glyph in place of the old one:
the result is exactly what was sent, and the edit view follows.
"""
from __future__ import division, print_function, unicode_literals

import hashlib
import os
import re
import shutil
import tempfile
import time

from AppKit import NSApp, NSEvent, NSMakeRect, NSScreen
from Foundation import NSArray, NSMutableArray, NSMutableDictionary, NSMutableOrderedSet, NSNull, NSOrderedSet, NSPropertyListSerialization
from GlyphsApp import Glyphs, GSFont, GSFontMaster, GSGlyph, GSLayer

XML = 100  # NSPropertyListXMLFormat_v1_0

# What a session does not carry (yet). Looked at one part at a time, when nothing is being edited.
REST_PARTS = ("Font Info", "Features", "Kerning", "Glyph properties")  # of these, the properties of the glyphs do travel (see propsOf)
FONT_KEYS = ("unitsPerEm", "versionMajor", "versionMinor", "note", "customParameters", "axes", "properties", "fontMasters", "instances", "stems", "numbers", "metrics", "grid", "gridSubDivision")
MASTER_OWN = ("guides", "userData", "visible", "iconName")  # of a master: not compared (see FontAdapter.plain)
FONT_SIMPLE = ("unitsPerEm", "versionMajor", "versionMinor", "note", "grid", "gridSubDivision")  # put back by value
FONT_LISTS = ("customParameters", "properties", "instances", "stems", "numbers")  # put back as copies of what was kept
GLYPH_KEYS = ("unicodes", "export", "category", "subCategory", "script", "colorIndex", "leftMetricsKey", "rightMetricsKey", "widthMetricsKey", "leftKerningGroup", "rightKerningGroup", "production", "tags", "note")
CHANGE_DONE, CHANGE_CLEARED = 0, 2  # NSDocumentChangeType


def plainProp(value):
	"""A property of a glyph in a form that travels and compares: None, bool, number, str or [str]."""
	if value is None or value is NSNull.null():
		return None
	if isinstance(value, bool):
		return bool(value)
	if isinstance(value, int):
		return int(value)
	if isinstance(value, float):
		return float(value)
	if isinstance(value, str):
		return str(value)
	try:
		return [str(item) for item in value]
	except TypeError:
		return str(value)


def sharable():
	"""The major versions of Glyphs that can be in a session with mine: the same one. Glyphs 3 and 4
	do not write a layer the same way (tests/MIXING.md); the preference mix lets them in together, for tests only."""
	mine = appVersion()
	try:
		from Foundation import NSUserDefaults
		if NSUserDefaults.standardUserDefaults().boolForKey_("com.resettype.Collab.mix"):
			return (3, 4) if mine in (3, 4) else (mine,)
	except Exception:
		pass
	return (mine,)


def appVersion():
	"""My major version of Glyphs."""
	try:
		from Foundation import NSUserDefaults
		pretend = NSUserDefaults.standardUserDefaults().integerForKey_("com.resettype.Collab.pretend")  # tests only
		if pretend:
			return int(pretend)
	except Exception:
		pass
	try:
		return int(float(Glyphs.versionNumber))
	except Exception:
		return int(str(Glyphs.versionString).split(".")[0])


def selfTest(path, limit=3):
	"""For the tests (preference selftest): read the file again, aside, and send every glyph through
	what a session does to it (write out, take in, write out). -> a line for the log."""
	import difflib
	import time
	from collab_sync import fingerprint, mark
	began = time.time()
	adapter = FontAdapter(GSFont(path))
	written, different, errors, shown = 0, [], [], []
	special = 0
	for name in adapter.glyphNames():
		try:
			first = adapter.layers(name)
			special += sum(1 for data in first.values() if b"<key>attr</key>" in data)
			adapter.apply(name, first, list(first))
			second = adapter.layers(name)
			written += first != second
			if fingerprint(first) != fingerprint(second) or list(first) != list(second):
				different.append(name)
				if len(shown) < limit:
					for lid in first:
						if lid not in second or mark(first[lid]) != mark(second[lid]):
							lines = list(difflib.unified_diff(first[lid].decode("utf-8", "replace").splitlines(), second.get(lid, b"").decode("utf-8", "replace").splitlines(), lineterm="", n=1))
							shown.append("%s/%s: %s" % (name, lid[:4], " ¦ ".join(line.strip() for line in lines[2:26])))
							break
		except Exception as error:
			errors.append("%s: %s" % (name, str(error)[:120]))
	return "%d glyphs in %.1f s, %d layers with attributes; differ as written %d; differ by fingerprint %d %s; errors %d %s; refused layers %d; %s" % (
		len(adapter.glyphNames()), time.time() - began, special, written, len(different), different[:10], len(errors), errors[:3], adapter.refused, " || ".join(shown))


class FontAdapter(object):
	def __init__(self, font):
		self.font = font
		self.document = font.parent
		self.format = font.formatVersion
		try:
			from Foundation import NSUserDefaults
			self.format = NSUserDefaults.standardUserDefaults().integerForKey_("com.resettype.Collab.format") or self.format  # tests only
		except Exception:
			pass
		self.mixing = len(sharable()) > 1  # tests: Glyphs 3 and 4 in one session
		self.packTrouble = None
		self.propsChanged = {}  # glyph -> the properties found changed at the last look (differs)
		self.propTrouble = None  # a property that could not be set, for the log
		self.propsSet = []  # ... and the ones that were, as they are after it
		self.restBase = {}  # part of the font that is not shared -> its fingerprint when it was kept
		self.restKept = {}  # ... -> what it takes to put it back
		self.wireMarks = {}  # tripwire -> its cheap mark
		self.baseFamily = None
		self.stamps = {}  # glyph name -> lastChange as last seen
		self.seen = None  # the arrays of the last look, to answer "nothing changed" fast
		self.refused = 0  # layers that arrived and could not be taken in
		self.ids = None  # id of a glyph (it stays when the name changes) -> its name at the last look
		self.renamed = []  # [(old name, new name)] of the glyphs I renamed, until renames() hands them over
		self.renamedAt = 0.0  # when a glyph last got another name, by me or by somebody else
		self.renamedMine = 0.0  # ... by me, in Glyphs itself
		self.renameTrouble = None  # for the log: why a name could not be set
		self.made = set()  # glyphs made here because somebody else made them: their properties are theirs to tell
		self.changedGlyphs()

	def alive(self):
		"""False once the document has been closed."""
		try:
			return self.document is not None and len(self.document.windowControllers()) > 0
		except Exception:
			return False

	def savedStamp(self):
		"""When the file was last saved, in seconds since 1970; None when it never was."""
		try:
			document = self.document
			if document is None or document.fileURL() is None:
				return None
			date = document.fileModificationDate()
			return float(date.timeIntervalSince1970()) if date is not None else None
		except Exception:
			return None

	def family(self):
		return str(self.font.familyName or "Font")

	# ---- noticing changes -------------------------------------------------

	def changedGlyphs(self):
		"""Names of the glyphs touched (or added) since the last call."""
		glyphs = self.font.valueForKey_("glyphs")
		names = glyphs.valueForKey_("name")
		stamps = glyphs.valueForKey_("lastChange")
		if self.seen is not None and names.isEqualToArray_(self.seen[0]) and stamps.isEqualToArray_(self.seen[1]):
			return []
		if self.ids is None or self.seen is None or not names.isEqualToArray_(self.seen[0]):
			self.noticeNames(glyphs, names)
		first = self.seen is None
		self.seen = (names, stamps)
		null = NSNull.null()
		changed = []
		current = {}
		for name, stamp in zip(names, stamps):
			if stamp is null:
				stamp = None
			name = str(name)
			current[name] = stamp
			if not first and (name not in self.stamps or self.stamps[name] != stamp):
				changed.append(name)
		self.stamps = current
		return changed

	def glyphNames(self):
		return [str(name) for name in self.font.valueForKey_("glyphs").valueForKey_("name")]

	# ---- names ------------------------------------------------------------

	def noticeNames(self, glyphs=None, names=None):
		"""The list of names is not what it was: which glyphs are the same ones under another name?
		Those are renamings of mine (renames()); the rest are glyphs that came or went."""
		try:
			if glyphs is None:
				glyphs = self.font.valueForKey_("glyphs")
				names = glyphs.valueForKey_("name")
			current = dict((str(ident), str(name)) for ident, name in zip(glyphs.valueForKey_("id"), names))
		except Exception as error:
			self.renameTrouble = "ids: %r" % error
			return
		before, self.ids = self.ids, current
		if before is None:
			return
		for ident, name in current.items():
			old = before.get(ident)
			if old is not None and old != name:
				self.renamed.append((old, name))
				self.moved(old, name)
				self.renamedMine = self.renamedAt

	def renames(self):
		"""[(old name, new name)] of the glyphs I renamed since the last call."""
		renamed, self.renamed = self.renamed, []
		return renamed

	def has(self, name):
		return self.font.glyphForName_(name) is not None

	def moved(self, old, new):
		"""A glyph has another name: what is kept about it goes along. And what Glyphs itself adjusts
		when a name changes (feature code, the names in the kerning) is from now on how the font is."""
		base = self.restBase.get("Glyph properties")
		kept = self.restKept.get("Glyph properties")
		if base is not None and old in base:
			base[new] = base.pop(old)
		if kept is not None and old in kept:
			kept[new] = kept.pop(old)
		if old in self.stamps:
			self.stamps[new] = self.stamps.pop(old)
		if old in self.made:
			self.made.discard(old)
			self.made.add(new)
		self.renamedAt = time.monotonic()

	def rename(self, old, new):
		"""Somebody else renamed a glyph, or a renaming of mine is taken back: mine gets that name.
		Not reported by renames(). True when it is done."""
		font = self.font
		glyph = font.glyphForName_(old)
		if glyph is None or font.glyphForName_(new) is not None:
			return False
		undos = [undo for undo in (font.undoManager(), glyph.undoManager()) if undo is not None]
		font.disableUpdateInterface()
		for undo in undos:
			undo.disableUndoRegistration()
		try:
			glyph.name = new
		except Exception as error:
			self.renameTrouble = "%s -> %s: %r" % (old, new, error)
			return False
		finally:
			for undo in undos:
				undo.enableUndoRegistration()
			font.enableUpdateInterface()
		if str(glyph.name) != new:
			self.renameTrouble = "%s -> %s: it is called %s" % (old, new, glyph.name)
			return False
		try:
			if self.ids is not None:
				self.ids[str(glyph.valueForKey_("id"))] = new
		except Exception:
			self.ids = None
		self.moved(old, new)
		self.settle(glyph)
		self.refreshTabs()
		return True

	def settle(self, glyph):
		"""A glyph was changed by me on behalf of somebody else: that is not news."""
		self.stamps[str(glyph.name)] = glyph.valueForKey_("lastChange")
		self.seen = None

	# ---- layers as bytes --------------------------------------------------

	def pack(self, layer):
		if layer.respondsToSelector_("propertyListValueFormat:error:"):
			plist = layer.propertyListValueFormat_error_(self.format, None)
			if isinstance(plist, tuple):
				plist = plist[0]
		else:
			plist = layer.propertyListValueFormat_(self.format)
		if plist is None:
			return None
		# Glyphs 4 also writes the width of the background; Glyphs 3 does not (it is the layer's).
		# One of the differences between the two (tests/MIXING.md); only looked at when they are let in together
		try:
			background = plist.get("background") if self.mixing else None
			if background is not None and "width" in background:
				background = NSMutableDictionary.dictionaryWithDictionary_(background)
				background.removeObjectForKey_("width")
				plist = NSMutableDictionary.dictionaryWithDictionary_(plist)
				plist.setObject_forKey_(background, "background")
		except Exception as error:
			self.packTrouble = repr(error)  # for the log
		data = NSPropertyListSerialization.dataWithPropertyList_format_options_error_(plist, XML, 0, None)
		if isinstance(data, tuple):
			data = data[0]
		return bytes(data) if data is not None else None

	def unpack(self, data):
		plist = NSPropertyListSerialization.propertyListWithData_options_format_error_(data, 0, None, None)
		if isinstance(plist, tuple):
			plist = plist[0]
		if plist is None or not hasattr(plist, "keys"):
			return None
		return GSLayer.alloc().initWithDict_format_(plist, self.format)

	def finish(self, layer):
		"""A layer made from what arrived is only half read until it is in its glyph: what depends on
		the font (the axis rules of an alternate layer, the place of an intermediate one: lists in the
		file, tables by axis in memory) is completed by the step Glyphs itself runs after reading a file.
		False when the layer still cannot be written out again."""
		try:
			layer.postRead_format_(None, self.format)
		except Exception:
			pass
		try:
			# should that step ever not do it: the two attributes known to need it, by hand
			axes = [str(axis.axisId) for axis in self.font.axes]
			for key in ("axisRules", "coordinates"):
				value = layer.attributeForKey_(key)
				if value is not None and not hasattr(value, "keys"):
					table = dict((axes[index], item) for index, item in enumerate(list(value)[:len(axes)]) if item is not None and (not hasattr(item, "keys") or len(item)))
					layer.setAttribute_forKey_(table, key)
		except Exception:
			pass
		try:
			return self.pack(layer) is not None
		except Exception:
			return False

	def layers(self, name):
		glyph = self.font.glyphForName_(name)
		if glyph is None:
			return None
		result = {}
		for layer in glyph.layers:
			data = self.pack(layer)
			if data is not None:
				result[str(layer.layerId)] = data
		return result

	def apply(self, name, layers, order):
		"""Put these layers into the glyph (making the glyph if it is not there);
		with an order, the layers not in it go away (never a master layer)."""
		font = self.font
		glyph = font.glyphForName_(name)
		if glyph is None:
			glyph = GSGlyph(name)
			font.glyphs.append(glyph)
			glyph = font.glyphForName_(name)
			if glyph is None:
				return
			self.made.add(name)
			try:
				if self.ids is not None:
					self.ids[str(glyph.valueForKey_("id"))] = name
			except Exception:
				self.ids = None
		undo = glyph.undoManager()
		font.disableUpdateInterface()
		if undo is not None:
			undo.disableUndoRegistration()
		try:
			for layerId, data in layers.items():
				layer = self.unpack(data)
				if layer is not None:
					before = glyph.layers[layerId]
					glyph.layers[layerId] = layer
					if not self.finish(glyph.layers[layerId]):
						# it cannot be written out again: a layer like that would take Glyphs down when the file is saved
						if before is not None:
							glyph.layers[layerId] = before
						else:
							del glyph.layers[layerId]
						self.refused += 1
			if order is not None:
				keep = set(order)
				for layer in list(glyph.layers):
					layerId = str(layer.layerId)
					if layerId not in keep and layerId != layer.associatedMasterId:
						del glyph.layers[layerId]
		finally:
			if undo is not None:
				undo.enableUndoRegistration()
			font.enableUpdateInterface()
		if undo is not None:
			# undoing here would bring back a state the others no longer have
			undo.removeAllActions()
		self.settle(glyph)
		self.refreshTabs()

	def refreshTabs(self):
		"""Make every edit tab look its layers up again.

		A tab keeps the layer objects it laid out. The glyph being edited follows a
		replaced layer by itself, but the other glyphs of the text (the ones in black)
		and everything built from components would keep showing the layer that was
		there before, until the tab is laid out again.
		"""
		try:
			for tab in self.font.tabs:
				if tab.respondsToSelector_("forceRedraw"):
					tab.forceRedraw()  # Glyphs 3
				elif tab.respondsToSelector_("reflow"):
					tab.reflow()  # Glyphs 4
		except Exception:
			pass

	# ---- what is not shared -----------------------------------------------

	def plain(self, value):
		"""Something of the font as text that changes when, and only when, its content does.
		Of a master, the guides and what plugins note down in it are left out: a guest may put
		global guides in its copy for itself, and that is no reason to receive the font again."""
		if value is None:
			return ""
		if isinstance(value, str):
			return value
		if hasattr(value, "objectEnumerator") and not hasattr(value, "keyEnumerator"):
			return "[" + ",".join(self.plain(item) for item in value) + "]"
		if hasattr(value, "respondsToSelector_"):
			found = None
			if value.respondsToSelector_("propertyListValueFormat:error:"):
				found = value.propertyListValueFormat_error_(self.format, None)
				found = found[0] if isinstance(found, tuple) else found
			elif value.respondsToSelector_("propertyListValueFormat:"):
				found = value.propertyListValueFormat_(self.format)
			if found is not None:
				if value.isKindOfClass_(GSFontMaster) and hasattr(found, "keys"):
					return str(dict((str(key), str(found[key])) for key in sorted(found.keys()) if str(key) not in MASTER_OWN))
				return str(found)
		return str(value)

	def restMark(self, part):
		"""A fingerprint of one of the parts a session does not carry."""
		font = self.font
		if part == "Font Info":
			pieces = [str(font.familyName)]
			for key in FONT_KEYS:
				try:
					pieces.append(self.plain(font.valueForKey_(key)))
				except Exception:
					pieces.append("?")
			before, self.infoPieces = getattr(self, "infoPieces", None), pieces
			if before is not None and before != pieces:
				# for the log: which piece of Font Info it was, and how it was and is
				def around(old, new):
					start = next((index for index, (a, b) in enumerate(zip(old, new)) if a != b), min(len(old), len(new)))
					start = max(0, start - 60)
					return " ".join(old[start:start + 240].split()), " ".join(new[start:start + 240].split())
				self.infoChange = "; ".join("%s: …%s… -> …%s…" % ((key,) + around(old, new)) for key, old, new in zip(("familyName",) + FONT_KEYS, before, pieces) if old != new)
			return hashlib.blake2b("\x00".join(pieces).encode("utf-8", "replace"), digest_size=8).digest()
		if part == "Features":
			pieces = []
			for group in (font.features, font.classes, font.featurePrefixes):
				for item in group:
					pieces.append("%s\x01%s\x01%s" % (item.name, item.code, getattr(item, "automatic", "")))
			return hashlib.blake2b("\x00".join(pieces).encode("utf-8", "replace"), digest_size=8).digest()
		if part == "Kerning":
			# by pair, with names: asking Glyphs for a pair that is not there leaves an empty entry
			# behind in its tables, and that must not count as a change
			try:
				pairs = self.kerningPairs()
				flat = sorted((masterId, left, right, value) for masterId, lefts in pairs.items() for left, rights in lefts.items() for right, value in rights.items())
			except Exception:
				flat = "?"
			other = []
			for key in ("kerningRTL", "kerningVertical"):
				try:
					table = font.valueForKey_(key)
					other.append(str(table) if table is not None and any(len(table[master]) for master in table.keys()) else "")
				except Exception:
					other.append("")
			return hashlib.blake2b(repr((flat, other)).encode("utf-8", "replace"), digest_size=8).digest()
		# "Glyph properties": per glyph, so that glyphs coming and going are told apart from edits
		glyphs = font.valueForKey_("glyphs")
		names = [str(name) for name in glyphs.valueForKey_("name")]
		columns = []
		for key in GLYPH_KEYS:
			try:
				columns.append([str(value) for value in glyphs.valueForKey_(key)])
			except Exception:
				columns.append(["?"] * len(names))  # this Glyphs has no such property: the same for everybody
		return dict(zip(names, zip(*columns)))

	# Looking at a whole part takes tens of milliseconds: too much to do while somebody works.
	# So each part has cheap tripwires, looked at one at a time; only when one trips is the part
	# really compared (differs) and, for a guest, put back.

	def wires(self):
		return (
			[("Font Info", "familyName")] + [("Font Info", key) for key in FONT_KEYS]
			+ [("Features", None), ("Kerning", None), ("Glyph properties", "name")]
			+ [("Glyph properties", key) for key in GLYPH_KEYS]
		)

	def wireMark(self, wire):
		part, key = wire
		font = self.font
		try:
			if part == "Font Info":
				return str(font.familyName) if key == "familyName" else self.plain(font.valueForKey_(key))
			if part == "Features":
				return self.restMark(part)
			if part == "Kerning":
				return "\x00".join(str(font.valueForKey_(table)) for table in ("kerningLTR", "kerningRTL", "kerningVertical") if font.respondsToSelector_(table))
			column = font.valueForKey_("glyphs").valueForKey_(key)
			return hashlib.blake2b("\x00".join(str(value) for value in column).encode("utf-8", "replace"), digest_size=8).digest()
		except Exception:
			return "?"

	def arm(self, part=None):
		"""Set the tripwires (of one part, or all) to how things are now."""
		for wire in self.wires():
			if part is None or wire[0] == part:
				self.wireMarks[wire] = self.wireMark(wire)

	def tripped(self, wire):
		mark = self.wireMark(wire)
		if self.wireMarks.get(wire) == mark:
			return False
		self.wireMarks[wire] = mark
		return True

	# What is kept of each part, to notice a change and to put the part back as it was.

	def glyphRow(self, glyph):
		"""The properties of one glyph, as they are (not as text)."""
		row = []
		for key in GLYPH_KEYS:
			try:
				row.append(glyph.valueForKey_(key))
			except Exception:
				row.append(None)
		return row

	# The properties of the glyphs travel: whoever changes one tells the others (collab_sync "props").

	def propsOf(self, changed):
		"""{glyph: [properties]} -> {glyph: {property: value}} as they are now, in a form that travels:
		nothing, a truth, a number, a text or a list of texts."""
		rows = {}
		for name, keys in changed.items():
			glyph = self.font.glyphForName_(name)
			if glyph is None:
				continue
			row = {}
			for key in keys:
				try:
					row[key] = plainProp(glyph.valueForKey_(key))
				except Exception:
					pass
			if row:
				rows[name] = row
		return rows

	def applyProps(self, rows):
		"""Somebody else changed properties of glyphs: mine get the same values, and that is from
		now on how those glyphs are (it is not a change of mine to tell or to put back)."""
		font = self.font
		undo = font.undoManager()
		font.disableUpdateInterface()
		if undo is not None:
			undo.disableUndoRegistration()
		done = []
		try:
			for name, row in rows.items():
				glyph = font.glyphForName_(name)
				if glyph is None:
					continue
				for key in GLYPH_KEYS:
					if key not in row:
						continue
					try:
						current = glyph.valueForKey_(key)
						if plainProp(current) == row[key]:
							continue
						value = row[key]
						if isinstance(value, list):
							value = NSMutableOrderedSet.orderedSetWithArray_(value) if isinstance(current, NSOrderedSet) else NSMutableArray.arrayWithArray_(value)
						glyph.setValue_forKey_(value, key)
						self.propsSet.append("%s.%s = %r" % (name, key, plainProp(glyph.valueForKey_(key))))
					except Exception as error:
						self.propTrouble = "%s.%s: %r" % (name, key, error)  # for the log
				done.append(name)
				base = self.restBase.get("Glyph properties")
				kept = self.restKept.get("Glyph properties")
				if base is not None and kept is not None:
					one = NSArray.arrayWithObject_(glyph)
					marks = []
					for key in GLYPH_KEYS:
						try:
							marks.append(str(one.valueForKey_(key)[0]))
						except Exception:
							marks.append("?")
					base[name] = tuple(marks)
					kept[name] = self.glyphRow(glyph)
		finally:
			if undo is not None:
				undo.enableUndoRegistration()
			font.enableUpdateInterface()
		return done

	def kerningPairs(self):
		"""{master id: {left: {right: value}}} with glyph names instead of glyph ids."""
		font = self.font
		pairs = {}
		kerning = font.kerning
		for masterId in kerning.keys():
			lefts = {}
			for left, rights in kerning[masterId].items():
				leftName = self.kerningName(left)
				if leftName is None:
					continue
				lefts[leftName] = dict((self.kerningName(right), float(value)) for right, value in rights.items() if self.kerningName(right) is not None)
			pairs[str(masterId)] = lefts
		return pairs

	def kerningName(self, key):
		key = str(key)
		if key.startswith("@"):
			return key
		glyph = self.font.glyphForId_(key)
		return str(glyph.name) if glyph is not None else None

	def keep(self, part):
		"""Take this part as it is now for the state to hold on to: its fingerprint, and what it takes to put it back."""
		font = self.font
		self.restBase[part] = self.restMark(part)
		if part == "Font Info":
			self.baseFamily = str(font.familyName)
			kept = {"simple": {}, "lists": {}, "plain": {}}
			for key in FONT_SIMPLE:
				try:
					kept["simple"][key] = font.valueForKey_(key)
				except Exception:
					pass
			for key in FONT_LISTS:
				try:
					value = font.valueForKey_(key)
					kept["lists"][key] = [item.copy() for item in value] if value is not None else None
					kept["plain"][key] = self.plain(value)
				except Exception:
					pass
			try:
				kept["masters"] = self.plain(font.valueForKey_("fontMasters"))
			except Exception:
				kept["masters"] = None
			self.restKept[part] = kept
		elif part == "Features":
			self.restKept[part] = dict((key, [item.copy() for item in font.valueForKey_(key)]) for key in ("features", "classes", "featurePrefixes"))
		elif part == "Kerning":
			try:
				self.restKept[part] = self.kerningPairs()
			except Exception:
				self.restKept[part] = None
		else:
			self.restKept[part] = dict((str(glyph.name), self.glyphRow(glyph)) for glyph in font.valueForKey_("glyphs"))

	def differs(self, part):
		"""How this part differs from what was kept, in words, or None."""
		base = self.restBase.get(part)
		if base is None:
			self.keep(part)
			return None
		mark = self.restMark(part)
		if part != "Glyph properties":
			return part if mark != base else None
		kept = self.restKept[part]
		if any(name not in mark for name in base):
			self.noticeNames()  # a glyph that only has another name is not gone
		made = {}
		for name in mark:
			if name not in base:  # a new glyph (those travel): hold on to it from now on
				base[name] = mark[name]
				glyph = self.font.glyphForName_(name)
				if glyph is not None:
					kept[name] = self.glyphRow(glyph)
					if name not in self.made:
						# I made it (a new glyph, a copy of another): its properties are mine to tell, all of them
						made[name] = list(GLYPH_KEYS)
		self.made &= set(mark)
		gone = [name for name in base if name not in mark]
		if gone:
			self.infoChange = "no longer there: %s" % ", ".join(gone[:6])  # for the log
			return "Deleting glyphs"
		changed = [name for name in base if base[name] != mark[name]]
		if made and not changed:
			self.infoChange = "%d new glyphs: %s" % (len(made), ", ".join(sorted(made)[:8]))
			self.propsChanged = made
			return "Glyph properties"
		if changed:
			# for the log: which glyphs, which property, how it was and is
			told = []
			for name in changed[:4]:
				for key, old, new in zip(GLYPH_KEYS, base[name], mark[name]):
					if old != new:
						told.append("%s.%s: %s -> %s" % (name, key, old[:60], new[:60]))
			self.infoChange = "%d glyphs; %s" % (len(changed), "; ".join(told[:8]))
			self.propsChanged = dict((name, [key for key, old, new in zip(GLYPH_KEYS, base[name], mark[name]) if old != new]) for name in changed)
			self.propsChanged.update(made)
			return "Glyph properties"
		return None

	def putBack(self, part):
		"""Put this part back as it was kept. True when it is exactly so afterwards;
		False when it could not be done piece by piece (then the whole font has to come again)."""
		font = self.font
		kept = self.restKept.get(part)
		if kept is None:
			return False
		undo = font.undoManager()
		font.disableUpdateInterface()
		if undo is not None:
			undo.disableUndoRegistration()
		try:
			if part == "Font Info":
				if str(font.familyName) != self.baseFamily:
					font.familyName = self.baseFamily
				for key, value in kept["simple"].items():
					if self.plain(font.valueForKey_(key)) != self.plain(value):
						font.setValue_forKey_(value, key)
				for key, items in kept["lists"].items():
					if items is not None and self.plain(font.valueForKey_(key)) != kept["plain"][key]:
						font.setValue_forKey_(NSMutableArray.arrayWithArray_([item.copy() for item in items]), key)
			elif part == "Features":
				for key, items in kept.items():
					font.setValue_forKey_(NSMutableArray.arrayWithArray_([item.copy() for item in items]), key)
			elif part == "Kerning":
				now = self.kerningPairs()
				for masterId in set(kept) | set(now):
					was, has = kept.get(masterId, {}), now.get(masterId, {})
					for left in set(was) | set(has):
						for right in set(was.get(left, {})) | set(has.get(left, {})):
							before, after = was.get(left, {}).get(right), has.get(left, {}).get(right)
							if before == after:
								continue
							if before is None:
								font.removeKerningForPair(masterId, left, right)
							else:
								font.setKerningForPair(masterId, left, right, before)
			else:
				base = self.restBase[part]
				mark = self.restMark(part)
				if any(name not in mark for name in base):
					return False  # a glyph is gone or has another name
				for name, row in base.items():
					if mark[name] == row:
						continue
					glyph = font.glyphForName_(name)
					values = kept.get(name)
					if glyph is None or values is None:
						return False
					for key, text, was, value in zip(GLYPH_KEYS, mark[name], row, values):
						if text != was:
							glyph.setValue_forKey_(value, key)
		except Exception:
			return False
		finally:
			if undo is not None:
				undo.enableUndoRegistration()
			font.enableUpdateInterface()
		return self.differs(part) is None

	# ---- where I am -------------------------------------------------------

	def activeGlyph(self):
		"""The glyph I have open for editing in this font, when it is the font in front."""
		font = Glyphs.font
		if font is None or font != self.font:
			return None
		tab = font.currentTab
		if tab is None:
			return None
		layer = tab.graphicView().activeLayer()
		if layer is None or layer.parent is None:
			return None
		return str(layer.parent.name)

	def describe(self, core):
		"""One line for the diagnostic log: is this font the one Glyphs thinks is in front, and what was noticed."""
		front = Glyphs.font
		document = self.document
		try:
			windows = [str(controller.window().title()) for controller in document.windowControllers()]
		except Exception:
			windows = ["?"]
		try:
			registered = document in list(Glyphs.documents)
		except Exception:
			registered = "?"
		return "front font is the session's=%s (front: %s) registered=%s windows=%s active=%r mine=%r holders=%s touched=%s told=%d fingerprints=%d edited=%s %s" % (
			front is not None and front == self.font,
			front.parent.displayName() if front is not None and front.parent is not None else None,
			registered, windows, self.activeGlyph(), core.myGlyph, dict(core.locks), core.touched, core.told, len(core.sums), bool(document.isDocumentEdited()),
			self.geometry(),
		)

	def peek(self, name):
		"""For the diagnostic log: the first nodes of a glyph in the master shown, as the font holds
		them and as the edit view shows them, and whether those are the same layer object."""
		try:
			glyph = self.font.glyphForName_(name)
			if glyph is None:
				return "no such glyph"
			spots = lambda layer: [(round(node.position.x), round(node.position.y)) for path in layer.paths for node in path.nodes][:3] or [(round(c.position.x), round(c.position.y)) for c in layer.components][:3]
			tab = self.font.currentTab
			shown = tab.graphicView().activeLayer() if tab is not None else None
			if shown is not None and shown.parent is not None and shown.parent.name == name:
				held = glyph.layers[shown.layerId]
				undo = glyph.undoManager()
				return "held %s shown %s same=%s undoLevel=%s edited=%s" % (spots(held), spots(shown), shown == held, undo.groupingLevel() if undo is not None else "?", bool(self.document.isDocumentEdited()))
			master = self.font.selectedFontMaster
			return "held %s (not in view)" % spots(glyph.layers[master.id])
		except Exception as error:
			return "peek error: %s" % error

	def geometry(self):
		"""For the diagnostic log: where on the screen the origin of the active layer is, the scale,
		the height of the main screen, whether a sheet covers the window, and whether the layer the
		edit view shows is the one the glyph holds (and not one that was replaced under it)."""
		try:
			tab = self.font.currentTab
			if tab is None:
				return "geo=none"
			view = tab.graphicView()
			window = view.window()
			origin = view.activePosition()
			spot = window.convertRectToScreen_(view.convertRect_toView_(NSMakeRect(origin.x, origin.y, 0, 0), None)).origin
			shown = view.activeLayer()
			held = None
			if shown is not None and shown.parent is not None:
				held = shown.parent.layers[shown.layerId]
			return "geo=%.1f,%.1f,%.5f,%.0f sheet=%s shownIsHeld=%s tabs=%d" % (
				spot.x, spot.y, view.scale(), NSScreen.screens()[0].frame().size.height,
				window.attachedSheet() is not None, shown is not None and held is not None and shown == held, len(self.font.tabs),
			)
		except Exception as error:
			return "geo=error:%s" % error

	def pressing(self):
		"""True while the mouse button is held down with this font in front: a drag in progress."""
		if not NSApp.isActive() or not (NSEvent.pressedMouseButtons() & 1):
			return False
		font = Glyphs.font
		return font is not None and font == self.font

	# ---- the file ---------------------------------------------------------

	def fileData(self):
		"""The font as it is now, unsaved changes included, without touching the document's own file."""
		folder = tempfile.mkdtemp(prefix="RSTCollab-")
		try:
			path = os.path.join(folder, "font.glyphs")
			self.font.save(path, makeCopy=True)
			with open(path, "rb") as handle:
				return handle.read()
		finally:
			shutil.rmtree(folder, ignore_errors=True)

	def touch(self):
		"""A guest changed the host's font: the document has something to save."""
		self.document.updateChangeCount_(CHANGE_DONE)

	def clean(self):
		"""A guest's copy never asks to be saved: the real file is the host's."""
		if self.document.isDocumentEdited():
			self.document.updateChangeCount_(CHANGE_CLEARED)


def asSavedHere(data):
	"""The font file, marked as saved by this very build of Glyphs.

	A file keeps the build number of the app that last saved it for real, and
	Glyphs puts a warning sheet over the window of a file saved by another
	build. The host's copy carries whatever its file on disk says; a guest
	would get that sheet, blocking the window, every time it joins.
	"""
	try:
		build = str(int(float(Glyphs.buildNumber))).encode("ascii")
	except Exception:
		return data
	head = re.sub(rb'(\.appVersion = ")[0-9]+(";)', rb"\g<1>" + build + rb"\g<2>", data[:4096], count=1)
	return head + data[4096:]


def openReceived(data, family, hostName):
	"""Open the font a host sent, as a document without a file of its own."""
	data = asSavedHere(data)
	folder = tempfile.mkdtemp(prefix="RSTCollab-")
	try:
		safe = "".join(char for char in family if char.isalnum() or char in " -_") or "Font"
		path = os.path.join(folder, safe + ".glyphs")
		with open(path, "wb") as handle:
			handle.write(data)
		font = Glyphs.open(path, False)
		if font is None:
			raise ValueError("Glyphs could not open the file")
		document = font.parent
		document.setFileURL_(None)
		document.setDisplayName_("%s — %s’s session" % (family, hostName))
		document.makeWindowControllers()
		document.showWindows()
	finally:
		shutil.rmtree(folder, ignore_errors=True)
	return FontAdapter(font)
