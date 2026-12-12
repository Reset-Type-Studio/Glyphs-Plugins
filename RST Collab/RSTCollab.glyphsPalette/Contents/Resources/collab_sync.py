# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""RST Collab: one file, several people. The rules, without Glyphs.

One person is the host: their document is the real one and the only one that
gets saved. The others are guests: they receive the host's file over the
network and work on that copy. Every change to a glyph travels to the host,
which applies it and passes it on.

A glyph is edited by one person at a time: whoever is changing it holds it,
and lets go a few seconds after the last change. Looking at a glyph does not
hold it, so one person can edit while the others watch. The host decides who
holds what. A change made to a glyph that somebody else holds is taken back.

The font itself is reached through an adapter (collab_font.FontAdapter):
  changedGlyphs() -> names of glyphs touched since the last call
  glyphNames()    -> every glyph name
  layers(name)    -> {layer id: bytes} or None when there is no such glyph
  apply(name, layers, order) -> put these layers in; drop the ones not in order
  activeGlyph()   -> name of the glyph open for editing, or None
  pressing()      -> True while the mouse button is down in that glyph (a drag)
  fileData()      -> the whole font as bytes (host)
  touch()         -> mark the document as changed (host)
  renames()       -> [(old name, new name)] of the glyphs I renamed since the last call
  rename(old, new) -> give a glyph another name on behalf of somebody else (not reported by renames); True when done
  has(name)       -> is there a glyph with this name?
"""
from __future__ import division, print_function, unicode_literals

import hashlib
import hmac
import re
import secrets
import struct
import time

from collab_net import MAX_ID, MAX_NAME, MAX_TEXT
from collab_wire import Link, Listener, assemble, pieces, squeeze, unsqueeze

PROTO = 4  # what host and guests say to each other, and how they compare layers: everybody must be on the same
CONNECT_TIMEOUT = 8.0  # seconds a guest waits for the host to answer at all
HOLD = 3.0  # seconds a glyph stays mine after my last change to it
RENEW = 1.0  # seconds between a guest's reminders to the host that it still holds a glyph
LEASE = 9.0  # seconds without news after which the host takes a glyph back from a guest
LOOK_BUDGET = 0.006  # seconds per look spent on glyphs other than the one being edited
LAZY = 8  # looks between two checks of the glyph I have open when nothing says I am changing it (about once a second)
PING = 2.0  # seconds between signs of life on a connection with nothing else to say
QUIET = 8.0  # seconds of silence after which the other side is shown as not answering
LOST = 45.0  # ... and after which it is taken for gone. Long, because a Glyphs that is exporting fonts answers nobody
BUSY = 240.0  # seconds a side may stay silent after saying it is busy (opening a large font)
SETTLE = 3.0  # seconds a glyph is left alone before a guest checks with the host that both have the same
MAX_LAYER = 16 * 1024 * 1024  # bytes of one layer, unpacked
MAX_GLYPH = 48 * 1024 * 1024  # bytes of all the layers in one message, unpacked
MAX_CLIENTS = 24  # connections a host keeps at once
MAX_ASKING = 8  # of them, people waiting to be let in
MAX_HELD = 8  # glyphs one guest can hold at once
BACKLOG = 8 * 1024 * 1024  # bytes waiting to go out to a guest above which its questions are not answered
MAX_LAYERS = 400  # layers of one glyph in one message
RENAME_WAIT = 10.0  # seconds a guest waits for the host's word on a glyph it renamed; then the name goes back
MAX_RENAMES = 2000  # glyphs renamed in one go (a find and replace over a whole font)
OUTDATED = "The host has another version of RST Collab: everybody needs the same"


MAX_AGE = 20 * 365 * 86400.0  # seconds: a file saved longer ago than this is not a date, it is noise


def glyphMessage(name, layers, order, by):
	return {"t": "glyph", "g": name, "l": dict((lid, squeeze(data)) for lid, data in layers.items()), "o": order, "by": by}


def readGlyphMessage(message):
	"""-> (name, {layer id: bytes}, order or None), or None when it is not well formed."""
	name = cleanText(message.get("g"))
	packed = message.get("l")
	order = message.get("o")
	if name is None or not isinstance(packed, dict) or len(packed) > MAX_LAYERS:
		return None
	layers = {}
	room = MAX_GLYPH
	for lid, text in packed.items():
		if cleanText(lid) is None or not isinstance(text, str):
			return None
		data = unsqueeze(text, min(MAX_LAYER, room))
		if data is None:
			return None
		room -= len(data)
		layers[lid] = data
	if order is not None:
		if not isinstance(order, list) or len(order) > MAX_LAYERS or not all(cleanText(lid) is not None for lid in order):
			return None
	return name, layers, order


def cleanText(value):
	"""A glyph name or layer id from the network, or None: a string of sensible length that can be sent on."""
	if not isinstance(value, str) or not 0 < len(value) <= MAX_TEXT:
		return None
	try:
		value.encode("utf-8")
	except UnicodeError:
		return None
	return value


def readLocks(message):
	table = message.get("l")
	if not isinstance(table, dict) or len(table) > 100000:
		return None
	if not all(cleanText(name) is not None and isinstance(owner, str) for name, owner in table.items()):
		return None
	return table


MAX_PROP = 20000  # characters of one property of a glyph (a note can be long)


def propOk(value):
	"""A property of a glyph as it travels: nothing, a truth, a number, a text or a list of texts."""
	if value is None or isinstance(value, (bool, int, float)):
		return True
	if isinstance(value, str):
		return len(value) <= MAX_PROP
	return isinstance(value, list) and len(value) <= 256 and all(isinstance(item, str) and len(item) <= 256 for item in value)


def readProps(message):
	"""-> {glyph: {property: value}} of a "props" message, or None when it is not well formed."""
	rows = message.get("r")
	if not isinstance(rows, dict) or not rows or len(rows) > 100000:
		return None
	for name, row in rows.items():
		if cleanText(name) is None or not isinstance(row, dict) or not row or len(row) > 64:
			return None
		for key, value in row.items():
			if not isinstance(key, str) or not 0 < len(key) <= 64 or not propOk(value):
				return None
	return rows


def readRenames(pairs, width=2):
	"""-> [[old name, new name, ...]] of a "rename" or "renamed" message, or None when it is not well formed."""
	if not isinstance(pairs, list) or len(pairs) > MAX_RENAMES:
		return None
	for pair in pairs:
		if not isinstance(pair, list) or len(pair) != width or cleanText(pair[0]) is None or cleanText(pair[1]) is None or pair[0] == pair[1]:
			return None
		if width == 3 and not isinstance(pair[2], str):
			return None
	return pairs


def cleanId(value):
	if isinstance(value, str) and 0 < len(value) <= MAX_ID and value.isalnum():
		return value
	return None


NUMBER = re.compile(rb"<(?:real|integer)>([^<]*)</(?:real|integer)>")
SIDES = re.compile(rb"<key>(?:LSB|RSB|TSB|BSB)</key>\s*<(?:real|integer)>[^<]*</(?:real|integer)>\s*")
MARKS = {}  # digest of a layer as written -> its fingerprint: the same bytes are not worked out twice
MAX_MARKS = 200000


def single(match):
	try:
		return b"<n>" + struct.pack("<f", float(match.group(1))) + b"</n>"
	except (ValueError, OverflowError):
		return match.group(0)


def mark(data):
	"""A short digest of a layer that is the same for everybody who has that layer.

	The bytes themselves are not: a layer that travelled comes back from Glyphs with its numbers
	at single precision (a scale of 1.15 read from the file is 1.1499999999999999, the same one
	taken in from the network 1.1499999761581421), whole numbers may turn into reals, and the
	sidebearings Glyphs writes along are worked out from the rest and can land one unit apart.
	Compared as written, the host and a guest would never agree on such a glyph and send it
	back and forth for ever. So: every number at single precision, and no sidebearings."""
	raw = hashlib.blake2b(data, digest_size=8).digest()
	found = MARKS.get(raw)
	if found is None:
		if len(MARKS) >= MAX_MARKS:
			MARKS.clear()
		found = MARKS[raw] = hashlib.blake2b(NUMBER.sub(single, SIDES.sub(b"", data)), digest_size=8).digest()
	return found


def fingerprint(layers):
	"""{layer id: bytes} -> {layer id: a short digest}: enough to tell whether a glyph changed."""
	return dict((lid, mark(data)) for lid, data in layers.items())


class Core(object):
	"""What host and guests do alike: notice my changes, take in the others'.

	For every glyph looked at so far there is a fingerprint of how everybody
	has it (sums). Glyphs reports a glyph as touched more often than it really
	changed (Glyphs 4 does so for every glyph that uses a changed one as a
	component): only a different fingerprint is a change. The full bytes are
	kept only for glyphs somebody else holds, to put them back if I touch them.
	"""

	def __init__(self, me, font):
		self.me = me
		self.font = font
		self.sums = {}  # glyph name -> {layer id: digest}: the state everybody agrees on
		self.keep = {}  # glyph name -> {layer id: bytes}, for the glyphs somebody else holds
		self.locks = {}  # glyph name -> id of who holds it
		self.myGlyph = None  # the glyph I asked to hold
		self.busyUntil = 0.0  # until when I keep it without touching it
		self.suspects = []  # glyphs reported as touched, not yet looked at
		self.todo = None  # glyphs without a fingerprint yet (None: not started)
		self.trace = None  # a function taking a line of text: every step, for the diagnostic log
		self.recent = {}  # glyph name -> when it last changed, here or elsewhere: to compare with the host once it is quiet
		self.clock = 0.0
		self.caught = False  # my own changes were looked at during this turn, before anything of the others was taken in
		self.caughtOpen = False  # ... and the glyph I have open was written out for it, reported as touched or not
		self.pressed = False  # the mouse button is down in the edit view
		self.idleLooks = 0  # looks since the glyph I have open was last checked without Glyphs reporting it
		self.lastActive = None  # the glyph I had open at the last look
		self.fresh = []  # glyphs just fingerprinted for the first time: a guest compares each with the host once
		self.touched = []  # for the diagnostic log: the last glyphs Glyphs reported as touched
		self.told = 0  # ... and how many changes of mine went out
		self.events = []  # tuples for the interface: ("blocked", glyph, owner id), ...
		self.renaming = {}  # a guest: new name of a glyph I renamed -> (its name before, when I asked the host)
		self.waiting = []  # glyphs touched while their new name is not settled: looked at once it is
		self.diffing = False  # tests: say where each glyph that arrives differs from mine
		self.again = set()  # glyphs to look at once more: a renaming changes other glyphs too (see lookAgain)
		self.againDue = False
		self.mentions = set()  # the names of that renaming, as bytes: a glyph that holds one of them may be one of those

	def note(self, text, name=None):
		if self.trace is not None:
			peek = getattr(self.font, "peek", None)
			self.trace(text + (" | now: %s" % peek(name) if name is not None and peek is not None else ""))

	def desire(self, now, changed, pressing):
		"""The glyph I should be holding now: the one open in the edit view,
		from my first change to it until I have left it alone for a while."""
		active = self.font.activeGlyph()
		if active is None:
			return None
		if active in changed:
			self.busyUntil = now + HOLD
			return active
		if active == self.myGlyph:
			if pressing:
				self.busyUntil = now + HOLD  # in the middle of a drag, even if the mouse rests
			if now < self.busyUntil:
				return active
		return None

	def setLocks(self, table):
		if dict(table) != self.locks:
			self.note("holders: %s" % dict(table))
		self.locks = dict(table)
		if self.font is None:
			return
		for name in list(self.keep):
			if table.get(name) in (None, self.me):
				del self.keep[name]
		for name, owner in table.items():
			# remember how a glyph was when somebody else took it: my changes to it get undone to that
			if owner != self.me and name not in self.keep:
				current = self.font.layers(name)
				if current is not None:
					self.keep[name] = current
					self.sums.setdefault(name, fingerprint(current))

	def localChanges(self, about=None):
		"""What I changed since the last look: [(glyph, {layer id: bytes}, order)].
		The glyphs reported as touched are looked at, the one open in the edit view
		first and the others within a time budget (the rest next time).

		Glyphs does not always report a change at once (in the middle of a drag, say), so the
		glyph I have open is also looked at unreported: at every look while I am at it (the
		mouse is down, I changed it a moment ago, I hold it), when somebody else's change or
		hold is about that very glyph (about), when I leave it, and otherwise only now and
		then. Writing a glyph out takes several milliseconds: doing it seven times a second
		for a glyph nobody touches made Glyphs less smooth for nothing."""
		touched = self.font.changedGlyphs()
		renamed = self.font.renames()
		if renamed:
			self.iRenamed(renamed)  # before anything is looked at under a name the others do not know
		if self.againDue:
			self.againDue = False
			self.todo = list(self.font.glyphNames())
			self.again = set(self.todo)
		for name in touched:
			self.touched = (self.touched + [name])[-6:]
			if name not in self.suspects:
				self.suspects.append(name)
		active = self.font.activeGlyph()
		result = []
		began = time.perf_counter()
		if self.lastActive and self.lastActive != active and self.lastActive not in self.suspects:
			self.look(self.lastActive, False, result)  # I left it: whatever I did there last goes out now
		self.lastActive = active
		if active:
			if active in self.suspects:
				self.suspects.remove(active)
				self.idleLooks = 0
				self.look(active, True, result)
			elif self.atIt(active, about):
				self.idleLooks = 0
				self.look(active, False, result)  # a drag in progress may not have been announced yet
		while self.suspects and time.perf_counter() - began < LOOK_BUDGET:
			self.look(self.suspects.pop(0), True, result)
		# and with the time left, fingerprints for the glyphs nobody touched yet
		if self.todo is None:
			self.todo = list(self.font.glyphNames())
		while self.todo and time.perf_counter() - began < LOOK_BUDGET:
			name = self.todo.pop()
			if name in self.again:
				if name != active and name not in self.suspects and name not in self.renaming:
					self.lookAgain(name)  # (the others get their turn at the next look at them)
			elif name not in self.sums and name not in self.suspects:
				current = self.font.layers(name)
				if current is not None:
					self.sums[name] = fingerprint(current)
					self.fresh.append(name)
		if not self.todo and self.mentions:
			# all looked at again, but the ones that get their turn at the next look at them (see look)
			self.again &= set(self.suspects) | set(self.waiting) | set(self.renaming) | {active}
			if not self.again:
				self.mentions = set()
		return result

	def lookAgain(self, name):
		"""After a renaming. Glyphs itself changes the glyphs that use the renamed one (their components
		get the new name) without reporting them as touched, and not in the same way in every copy: in
		a guest's, the components in the background of a layer keep the old name. So everybody looks at
		every glyph once more, at leisure: what it holds now is how I have it (not a change of mine to
		send), and a guest asks the host about each one that changed or that names one of those glyphs
		(a check: the host answers with its own when they differ, and that is how it ends up for all)."""
		self.again.discard(name)
		current = self.font.layers(name)
		if current is None:
			return
		marks = fingerprint(current)
		base = self.sums.get(name)
		same = base is not None and base == marks and list(base) == list(marks)
		self.sums[name] = marks
		if not same and name in self.keep:
			self.keep[name] = current
		if (not same or any(word in data for data in current.values() for word in self.mentions)) and name not in self.fresh:
			self.fresh.append(name)

	def atIt(self, active, about):
		"""Is the glyph I have open worth writing out though Glyphs did not report it as touched?"""
		if self.pressed or active == about or active == self.myGlyph or self.clock < self.busyUntil + 1.0 or active not in self.sums:
			return True
		self.idleLooks += 1
		return self.idleLooks >= LAZY

	def moveName(self, old, new):
		"""A glyph has another name: what is known about it goes along."""
		for table in (self.sums, self.keep, self.recent):
			if old in table:
				table[new] = table.pop(old)
		for names in (self.suspects, self.fresh, self.waiting) + ((self.todo,) if self.todo is not None else ()):
			for index, name in enumerate(names):
				if name == old:
					names[index] = new
		if self.myGlyph == old:
			self.myGlyph = new
		if self.lastActive == old:
			self.lastActive = new
		self.againDue = True  # (see lookAgain)
		self.mentions.update((old.encode("utf-8"), new.encode("utf-8")))

	def noteDifference(self, name, layers):
		"""Tests: where what arrives differs from what I have, in the words of the layer itself."""
		mine = self.font.layers(name) or {}
		for lid, data in layers.items():
			have = mine.get(lid)
			if have != data:
				if have is None:
					self.events.append(("differs", name, lid, "I do not have this layer", ""))
					return
				at = next((index for index, (a, b) in enumerate(zip(have, data)) if a != b), min(len(have), len(data)))
				start = max(0, at - 90)
				self.events.append(("differs", name, lid, have[start:at + 110].decode("utf-8", "replace"), data[start:at + 110].decode("utf-8", "replace")))
				return

	def recheck(self):
		"""Tests: a guest compares every glyph with the host again, as the font holds it now. -> how many.
		From then on, each glyph that arrives says in the log where it differs from mine (see the engine)."""
		self.diffing = True
		count = 0
		for name in self.font.glyphNames():
			current = self.font.layers(name)
			if current is not None:
				self.sums[name] = fingerprint(current)
				if name not in self.fresh:
					self.fresh.append(name)
				count += 1
		return count

	def iRenamed(self, pairs):
		"""I gave glyphs another name: [(old, new)]. The host tells everybody, a guest asks the host."""
		for old, new in pairs:
			self.moveName(old, new)

	def look(self, name, touched, result):
		if name in self.renaming:
			if name not in self.waiting:
				self.waiting.append(name)  # the host has not said yet whether it keeps this name
			return
		if name in self.again:
			if not touched:
				self.lookAgain(name)  # what a renaming did to the glyph I have open is not a change of mine
				return
			# I changed it, too: it goes out as any change of mine, and once it is quiet a guest asks the host about it
			self.again.discard(name)
			self.recent[name] = self.clock
		current = self.font.layers(name)
		if current is None:
			return
		marks = fingerprint(current)
		base = self.sums.get(name)
		if base is None and not touched:
			self.sums[name] = marks  # first look at the glyph I am in: nothing to tell
			return
		if base is not None and base == marks and list(base) == list(marks):
			return  # reported as touched, but it is as everybody has it
		owner = self.locks.get(name)
		if owner is not None and owner != self.me and name in self.keep:
			kept = self.keep[name]
			self.note("my change to %s is undone: %s holds it" % (name, owner), name)
			self.font.apply(name, kept, list(kept))
			self.sums[name] = fingerprint(kept)
			self.events.append(("blocked", name, owner))
			self.note("put back %s" % name, name)
			return
		changed = dict((lid, data) for lid, data in current.items() if base is None or base.get(lid) != marks[lid])
		self.sums[name] = marks
		self.told += 1
		self.recent[name] = self.clock
		result.append((name, changed, list(current)))
		self.note("mine: %s changed in layers %s (had a fingerprint: %s, reported by Glyphs: %s)" % (name, [lid[:4] for lid in changed], base is not None, touched), name)

	def lastChanges(self):
		"""Every change of mine not told yet, however many glyphs that is: for the moment before
		leaving or ending, when there will be no later look to pick up the rest."""
		result = []
		try:
			for _ in range(100000):
				result.extend(self.localChanges(self.font.activeGlyph()))
				if not self.suspects:
					break
		except Exception:
			pass  # the document is already closing: what could be read is told
		return result

	def remote(self, name, layers, order):
		"""A change made by somebody else."""
		self.recent[name] = self.clock
		self.note("theirs: %s arrives, layers %s; before" % (name, [lid[:4] for lid in layers]), name)
		if self.diffing:
			self.noteDifference(name, layers)
		self.font.apply(name, layers, order)
		self.note("theirs: %s applied" % name, name)
		current = self.font.layers(name)
		if current is not None:
			self.sums[name] = fingerprint(current)
			owner = self.locks.get(name)
			if owner is not None and owner != self.me:
				self.keep[name] = current
		if name in self.suspects:
			self.suspects.remove(name)


class Client(object):
	"""A guest, as the host sees it."""

	def __init__(self, link):
		self.link = link
		self.id = None
		self.name = "?"
		self.state = "new"  # new -> asked -> ready; or refused
		self.quietUntil = 0.0  # it said it will be busy until then
		self.unheard = []  # the renamings it was told and has not said it heard: [[[old, new], ...], ...] (see nowCalled)


class HostSession(Core):
	def __init__(self, me, name, font, app, listener=None):
		Core.__init__(self, me, font)
		self.name = name
		self.app = app  # my major version of Glyphs
		self.apps = (app,)  # the versions let in: only mine (Glyphs 3 and 4 do not write a layer the same way; see tests/MIXING.md)
		self.listener = listener or Listener()  # a door of another kind when the session goes through a server
		self.port = self.listener.port
		self.clients = []
		self.stamps = {}  # glyph name -> when its holder last gave news
		self.now = 0.0
		self.trusted = {}  # id let in once -> the key it was given: with it, it may come back without asking
		self.ended = False
		self.pinged = 0.0
		self.saved = None  # (seconds since my file was last saved or None for never, when that was so): told to the guests

	# ---- people -----------------------------------------------------------

	def client(self, ident):
		for client in self.clients:
			if client.id == ident:
				return client
		return None

	def guests(self):
		return [client for client in self.clients if client.state == "ready"]

	def quiet(self):
		"""The guests that have given no sign of life for a while (and did not say they were busy)."""
		return [client for client in self.guests() if client.link.heard is not None and self.now - client.link.heard > QUIET and self.now > client.quietUntil]

	def asking(self):
		return [client for client in self.clients if client.state == "asked"]

	def allow(self, ident):
		"""Let somebody in: they get the font as it is now."""
		client = self.client(ident)
		if client is None or client.state != "asked":
			return False
		for name, layers, order in self.localChanges(self.font.activeGlyph()):
			self.broadcast(glyphMessage(name, layers, order, self.me))
		data = self.font.fileData()
		parts = pieces(data)
		key = self.trusted.get(ident) or secrets.token_hex(16)
		client.link.send({"t": "welcome", "v": PROTO, "host": self.name, "family": self.font.family(), "n": len(parts), "size": len(data), "key": key})
		for index, part in enumerate(parts):
			client.link.send({"t": "file", "i": index, "d": part})
		client.link.send({"t": "locks", "l": self.locks})
		client.link.send({"t": "ready"})
		client.state = "ready"
		if self.saved is not None:
			client.link.send(self.savedMessage())
		self.trusted[ident] = key
		self.events.append(("joined", client.id, client.name))
		return True

	def deny(self, ident):
		client = self.client(ident)
		if client is None or client.state != "asked":
			return False
		client.link.send({"t": "no", "why": "denied"})
		client.state = "refused"
		return True

	def drop(self, client, lost=False):
		if client not in self.clients:
			return
		self.clients.remove(client)
		wasIn = client.state == "ready"
		client.link.flush()
		client.link.close()
		if client.id is not None:
			changed = False
			for name, owner in list(self.locks.items()):
				if owner == client.id:
					self.free(name)
					changed = True
			if changed:
				self.locksChanged()
			if wasIn:
				self.events.append(("lost" if lost else "left", client.id, client.name))
			elif client.state == "asked":
				self.events.append(("gaveup", client.id, client.name))

	# ---- who holds what ---------------------------------------------------

	def request(self, name, who):
		"""True when the glyph is (now) held by who."""
		owner = self.locks.get(name)
		if owner is None:
			self.locks[name] = who
			self.stamps[name] = self.now
			self.locksChanged()
			return True
		if owner == who:
			self.stamps[name] = self.now
			return True
		return False

	def free(self, name):
		self.locks.pop(name, None)
		self.stamps.pop(name, None)

	def release(self, name, who):
		if self.locks.get(name) == who:
			self.free(name)
			self.locksChanged()

	def expire(self):
		"""A guest that holds a glyph and gives no news (frozen, asleep) loses it."""
		changed = False
		for name, owner in list(self.locks.items()):
			if owner != self.me and self.now - self.stamps.get(name, self.now) > LEASE:
				self.free(name)
				changed = True
		if changed:
			self.locksChanged()

	def locksChanged(self):
		self.setLocks(self.locks)
		self.broadcast({"t": "locks", "l": self.locks})

	def tellProps(self, rows):
		"""I changed properties of glyphs (metrics keys, kerning groups, colour...): {glyph: {property: value}}."""
		if rows:
			self.broadcast({"t": "props", "r": rows, "by": self.me})

	# ---- a glyph gets another name -----------------------------------------

	def mayRename(self, old, new, who):
		"""None when who may rename this glyph; else why not: the id of who holds it, "gone" or "taken"."""
		if not self.font.has(old):
			return "gone"  # (somebody else renamed it in the same instant, most likely)
		for name in (old, new):
			owner = self.locks.get(name)
			if owner is not None and owner != who:
				return owner  # somebody is working on it
		if self.font.has(new):
			return "taken"
		return None

	def tellRenamed(self, done, by, skip=None):
		"""Everybody (but who did it) hears that these glyphs have another name, and says so when it has."""
		for client in self.guests():
			if client is not skip:
				client.link.send({"t": "rename", "r": done, "by": by})
				client.unheard.append(done)

	def nowCalled(self, name, client):
		"""The glyph a guest means by this name. Its change or hold may have left before it heard that
		somebody else renamed the glyph: taken under the old name, it would make a second, half glyph.
		Exact, not a matter of time: a guest answers "heard" to each renaming, and what it says before
		that is in the names of before (after it, the old name may well be a new glyph of its own)."""
		for batch in client.unheard:
			for old, new in batch:
				if name == old:
					name = new
					break
		return name

	def moveLock(self, old, new):
		if old in self.locks:
			self.locks[new] = self.locks.pop(old)
			self.stamps[new] = self.stamps.pop(old, self.now)
			return True
		return False

	def iRenamed(self, pairs):
		"""I, the host, renamed glyphs. One that a guest is working on keeps its name; the rest is told to everybody."""
		done = []
		moved = False
		for old, new in pairs:
			owner = self.locks.get(old)
			if owner is not None and owner != self.me:
				if self.font.rename(new, old):
					self.events.append(("norename", old, new, owner))
					continue
			self.moveName(old, new)
			moved = self.moveLock(old, new) or moved
			done.append([old, new])
		if done:
			self.tellRenamed(done, self.me)
			if moved:
				self.locksChanged()
			self.events.append(("renamed", done, self.me))

	def tellSaved(self, ago, now):
		"""My file was last saved this many seconds ago (None: it never was). The guests show it:
		it is their work too that a save keeps. An age and not a time of day: clocks differ."""
		self.saved = (ago, now)
		self.broadcast(self.savedMessage())

	def savedMessage(self):
		ago, moment = self.saved
		return {"t": "saved", "ago": None if ago is None else int(max(0.0, ago + self.now - moment))}

	def broadcast(self, message, skip=None):
		for client in self.guests():
			if client is not skip:
				client.link.send(message)

	# ---- the heartbeat ----------------------------------------------------

	def tick(self, now, scan=True, pressing=False):
		if self.ended:
			return
		self.now = now
		self.caught = False
		self.caughtOpen = False
		self.clock = now
		if scan:
			self.pressed = pressing
		for link in self.listener.accept():
			if len(self.clients) >= MAX_CLIENTS:
				link.close()  # more connections than a session of people makes
			else:
				self.clients.append(Client(link))
		ping = now - self.pinged >= PING
		if ping:
			self.pinged = now
		for client in list(self.clients):
			try:
				for message in client.link.pump(now):
					self.handle(client, message)
					if client not in self.clients:
						break
			except Exception:
				# whatever a guest sends, the host goes on: that guest is out
				import traceback
				self.note("trouble with %s: %s" % (client.name, traceback.format_exc()))
				self.drop(client, lost=True)
			if client not in self.clients:
				continue
			if client.link.closed:
				self.drop(client, lost=client.link.error is not None)
			elif client.state == "refused" and not client.link.pending():
				self.drop(client)
			elif client.link.heard is not None and now - client.link.heard > LOST and now > client.quietUntil:
				self.drop(client, lost=True)  # no sign of life: asleep, or off the network
			elif ping and client.state in ("asked", "ready"):
				client.link.send({"t": "ping"})
		if scan:
			changes = self.localChanges()
			want = self.desire(now, [change[0] for change in changes], pressing)
			if want != self.myGlyph:
				if self.myGlyph is not None:
					self.release(self.myGlyph, self.me)
				self.myGlyph = want if want is not None and self.request(want, self.me) else None
			for name, layers, order in changes:
				self.broadcast(glyphMessage(name, layers, order, self.me))
			self.expire()
		for client in self.clients:
			client.link.flush()

	def handle(self, client, message):
		kind = message["t"]
		if client.state == "new":
			ident = cleanId(message.get("id"))
			name = message.get("name")
			if kind != "hello" or ident is None or ident == self.me or not isinstance(name, str) or not name.strip():
				client.link.close()
				return
			if message.get("app") not in self.apps:
				client.link.send({"t": "no", "why": "version", "app": self.app})
				client.state = "refused"
				return
			if message.get("v") != PROTO:
				client.link.send({"t": "no", "why": "plugin"})
				client.state = "refused"
				self.events.append(("outdated", ident, "".join(char for char in name if char.isprintable()).strip()[:MAX_NAME] or "?"))
				return
			# an id proves nothing (everybody hears it in the presence packets): what lets somebody
			# back in without asking, and in place of its earlier connection, is the key it was given
			key = message.get("key")
			known = self.trusted.get(ident)
			proven = isinstance(key, str) and known is not None and hmac.compare_digest(key.encode("utf-8", "replace"), known.encode("utf-8"))
			old = self.client(ident)
			if old is not None:
				if not proven:
					client.link.close()  # somebody else is in with that id
					return
				self.drop(old)  # the same person again: the new connection counts
			if not proven and len(self.asking()) >= MAX_ASKING:
				client.link.send({"t": "no", "why": "busy"})
				client.state = "refused"
				return
			client.id = ident
			client.name = "".join(char for char in name if char.isprintable()).strip()[:MAX_NAME] or "?"
			client.state = "asked"
			client.link.send({"t": "wait"})
			if proven:
				self.allow(ident)
			else:
				self.events.append(("asked", client.id, client.name))
			return
		if kind == "bye":
			self.drop(client)
			return
		if client.state != "ready":
			return  # not let in yet: nothing they say counts
		if kind == "busy":
			client.quietUntil = self.now + BUSY  # it is opening the font: that can take a while
			return
		client.quietUntil = 0.0  # it speaks again: from now on silence means it is gone
		if kind in ("lock", "glyph", "rename"):
			# before a guest's change or hold is taken in, my own changes of this instant go out:
			# otherwise they would pass for agreed and never travel. Once a turn; and once more,
			# writing out the glyph I have open, when what arrives is about that very glyph
			mine = message.get("g") == self.font.activeGlyph()
			if not self.caught or (mine and not self.caughtOpen):
				self.caught = True
				self.caughtOpen = self.caughtOpen or mine
				for change in self.localChanges(message.get("g")):
					self.broadcast(glyphMessage(change[0], change[1], change[2], self.me))
		if kind == "heard":
			if client.unheard:
				client.unheard.pop(0)
			return
		if client.unheard and isinstance(message.get("g"), str):
			message["g"] = self.nowCalled(message["g"], client)
		if kind == "lock" or kind == "unlock":
			name = cleanText(message.get("g"))
			if name is not None:
				if kind == "unlock":
					self.release(name, client.id)
				elif self.locks.get(name) == client.id or sum(1 for owner in self.locks.values() if owner == client.id) < MAX_HELD:
					self.request(name, client.id)
		elif kind in ("ask", "check"):
			# ask: how is this glyph now?  check: I have it like this (fingerprints), tell me if you do not
			name = cleanText(message.get("g"))
			if name is None or client.link.pending() > BACKLOG:
				return  # a guest that does not read what it is sent gets no more
			truth = self.font.layers(name)
			if truth is None:
				return
			if kind == "check":
				theirs = message.get("f")
				mine = dict((lid, mark.hex()) for lid, mark in fingerprint(truth).items())
				if theirs == mine or self.locks.get(name) == client.id:
					return  # the same; or it holds the glyph, and then what it has is the newer
			client.link.send(glyphMessage(name, truth, list(truth), self.locks.get(name) or self.me))
		elif kind == "glyph":
			parsed = readGlyphMessage(message)
			if parsed is None:
				return
			name, layers, order = parsed
			owner = self.locks.get(name)
			if owner == client.id:
				self.stamps[name] = self.now
			if owner is not None and owner != client.id:
				# somebody else holds this glyph: the change does not count, here is how it really is
				truth = self.font.layers(name)
				if truth is not None:
					refusal = glyphMessage(name, truth, list(truth), owner)
					refusal["no"] = True  # so that the guest knows its change was not taken, and tells its user
					client.link.send(refusal)
				return
			self.remote(name, layers, order)
			self.font.touch()
			self.broadcast(glyphMessage(name, layers, order, client.id), skip=client)
			self.events.append(("edit", name, client.id))
		elif kind == "props":
			rows = readProps(message)
			if rows is None:
				return
			if client.unheard:
				rows = dict((self.nowCalled(name, client), row) for name, row in rows.items())
			self.font.applyProps(rows)
			self.font.touch()
			# to everybody, the sender too: what the host says, in the order it says it, is how things are.
			# Two people changing the same property at once end up with the same value this way
			self.broadcast({"t": "props", "r": rows, "by": client.id})
			self.events.append(("props", sorted(rows), client.id))
		elif kind == "rename":
			# a guest gave glyphs another name. Each one is taken when nobody else is working on that
			# glyph and the name is free; the guest hears which were, and puts the others back
			pairs = readRenames(message.get("r"))
			if pairs is None:
				return
			done, refused = [], []
			moved = False
			for old, new in pairs:
				why = self.mayRename(old, new, client.id)
				if why is None and not self.font.rename(old, new):
					why = "failed"
				if why is not None:
					refused.append([old, new, why])
					continue
				self.moveName(old, new)
				moved = self.moveLock(old, new) or moved
				done.append([old, new])
			if done:
				self.font.touch()
				self.tellRenamed(done, client.id, skip=client)
				self.events.append(("renamed", done, client.id))
			client.link.send({"t": "renamed", "ok": done, "no": refused})
			if moved:
				self.locksChanged()

	def end(self):
		if self.ended:
			return
		self.ended = True
		for name, layers, order in self.lastChanges():
			self.broadcast(glyphMessage(name, layers, order, self.me))  # the guests' copies end as my font is
		for client in list(self.clients):
			client.link.send({"t": "end"})
			client.link.drain()
			client.link.close()
		self.clients = []
		self.listener.close()


class GuestSession(Core):
	def __init__(self, me, name, app, host, port, now, key=None, link=None):
		Core.__init__(self, me, None)
		self.key = key  # given by this host the last time it let me in: lets me back without asking
		self.name = name
		self.state = "connecting"  # connecting -> asked -> receiving -> opening -> live; ended
		self.reason = None  # why it ended, for the interface
		self.otherApp = None  # the Glyphs of a host that turned me away for using another one
		self.hostName = None
		self.family = None
		self.total = 0
		self.parts = []
		self.fileBytes = None
		self.queue = []  # what arrives while the font is being opened
		self.born = now
		self.renewed = 0.0
		self.pinged = now
		self.quietUntil = 0.0
		self.clock = now
		self.saved = None  # ("at", when on my clock) or ("never", None) once the host has said when it last saved; None: it has not
		self.link = link or Link.connect(host, port)  # a link of another kind when the session goes through a server
		hello = {"t": "hello", "v": PROTO, "id": me, "name": name, "app": app}
		if key:
			hello["key"] = key
		self.link.send(hello)

	def progress(self):
		return len(self.parts) / self.total if self.total else 0.0

	def quiet(self, now):
		"""Has the host given no sign of life for a while?"""
		return self.state == "live" and self.link.heard is not None and now - self.link.heard > QUIET

	def finish(self, reason):
		if self.state != "ended":
			self.state = "ended"
			self.reason = reason
			self.link.flush()
			self.link.close()

	def leave(self):
		if self.state != "ended":
			if self.state == "live" and self.font is not None:
				for name, layers, order in self.lastChanges():
					self.link.send(glyphMessage(name, layers, order, self.me))  # what I did in the last instant still counts
			self.link.send({"t": "bye"})
			self.link.drain()
			self.finish(None)

	def tellProps(self, rows):
		"""I changed properties of glyphs: the host takes them and tells everybody."""
		if rows and self.state == "live":
			self.link.send({"t": "props", "r": rows, "by": self.me})

	# ---- a glyph gets another name -----------------------------------------

	def iRenamed(self, pairs):
		"""I renamed glyphs: the host says which of them keep the new name (see settleRenames)."""
		asked = []
		for old, new in pairs:
			before = self.renaming.pop(old, None)  # renamed again before the host answered about the first time
			self.moveName(old, new)
			asked.append([old, new])
			if before is not None and before[0] == new:
				continue  # back to the name it had: nothing left to wait for
			# should the host say no, the glyph goes back to the last name the host knows it by
			self.renaming[new] = (before[0] if before is not None else old, self.clock)
		if asked:
			self.link.send({"t": "rename", "r": asked, "by": self.me})

	def asIKnow(self, name):
		"""The name I have for the glyph the host calls this: another one while the host has not answered a renaming."""
		for new, (old, asked) in self.renaming.items():
			if old == name:
				return new
		return name

	def nameBack(self, new, why):
		"""The host did not take a name I gave: the glyph gets the one it had."""
		old = self.renaming.pop(new)[0]
		if self.font.rename(new, old):
			self.moveName(new, old)
			self.events.append(("norename", old, new, why))
		else:
			self.events.append(("renamelost", old, new, why))  # it cannot be put back: only the whole font again will do
		if new in self.waiting:
			self.waiting.remove(new)
			self.suspects.append(old if self.font.has(old) else new)

	def settled(self, name):
		"""The host took the name: what I did to the glyph meanwhile goes out now."""
		self.renaming.pop(name, None)
		if name in self.waiting:
			self.waiting.remove(name)
			if name not in self.suspects:
				self.suspects.append(name)

	def attach(self, font):
		"""The received font is open: start working on it."""
		self.font = font
		self.fileBytes = None
		self.state = "live"
		self.link.heard = None  # the time spent opening the font does not count as silence
		queue, self.queue = self.queue, []
		for message in queue:
			self.take(message)

	def tick(self, now, scan=True, pressing=False):
		if self.state == "ended":
			return
		self.caught = False
		self.caughtOpen = False
		self.clock = now
		if scan:
			self.pressed = pressing
		try:
			for message in self.link.pump(now):
				self.handle(message)
				if self.state == "ended":
					return
		except Exception:
			import traceback
			self.trouble = traceback.format_exc()  # for the log
			self.finish("The host sent something unexpected")
			return
		if self.link.closed:
			self.finish("The connection to the host was lost" if self.state != "connecting" else "Could not reach the host")
			return
		if self.state != "connecting":
			if self.link.heard is not None and now - self.link.heard > LOST and now > self.quietUntil:
				self.finish("The connection to the host was lost")  # no sign of life from the host
				return
			if now - self.pinged >= PING:
				self.pinged = now
				self.link.send({"t": "ping"})
		if self.state == "connecting" and now - self.born > CONNECT_TIMEOUT:
			self.finish("Could not reach the host")
			return
		if self.state == "live" and scan:
			changes = self.localChanges()
			for new, (old, asked) in list(self.renaming.items()):
				if now - asked > RENAME_WAIT:
					self.nameBack(new, "silent")  # no word from the host
			want = self.desire(now, [change[0] for change in changes], pressing)
			if want != self.myGlyph:
				if self.myGlyph is not None:
					self.link.send({"t": "unlock", "g": self.myGlyph})
				self.myGlyph = want
				if want is not None:
					self.link.send({"t": "lock", "g": want})  # before the change itself
					self.renewed = now
			elif want is not None and now - self.renewed > RENEW:
				self.link.send({"t": "lock", "g": want})
				self.renewed = now
			for name, layers, order in changes:
				self.link.send(glyphMessage(name, layers, order, self.me))
			# a glyph that changed and has been quiet for a while: make sure the host and I have the same
			# (two changes that crossed on the way can leave us different; the host's is the one that counts)
			# ... and, once after joining, every glyph: the font I received and the host's are the same
			while self.fresh and not self.renaming and self.link.pending() < BACKLOG:
				name = self.fresh.pop()
				marks = self.sums.get(name)
				if marks is not None and name not in self.recent and self.locks.get(name) != self.me:
					self.link.send({"t": "check", "g": name, "f": dict((lid, mark.hex()) for lid, mark in marks.items())})
			sent = 0
			for name, moment in list(self.recent.items()):
				if now - moment < SETTLE or self.locks.get(name) == self.me or name == self.myGlyph or name in self.renaming:
					continue
				del self.recent[name]
				current = self.font.layers(name)
				if current is not None:
					self.link.send({"t": "check", "g": name, "f": dict((lid, mark.hex()) for lid, mark in fingerprint(current).items())})
				sent += 1
				if sent >= 4:
					break
		self.link.flush()

	def handle(self, message):
		kind = message["t"]
		if kind == "wait":
			if self.state == "connecting":
				self.state = "asked"
		elif kind == "no":
			if message.get("why") == "version":
				self.otherApp = message.get("app")  # the engine says this one in a dialog
				self.finish("The host uses Glyphs %s: everybody needs the same version" % message.get("app"))
			elif message.get("why") == "plugin":
				self.finish(OUTDATED)
			else:
				self.finish("The host did not let you in")
		elif kind == "welcome":
			total = message.get("n")
			if isinstance(total, bool) or not isinstance(total, int) or not 0 < total <= 4096:
				self.finish("The host sent something unexpected")
				return
			if message.get("v") != PROTO:
				self.finish(OUTDATED)  # a host from before this was asked
				return
			self.total = total
			self.parts = []
			if isinstance(message.get("key"), str):
				self.key = message["key"][:64]
			self.hostName = str(message.get("host") or "?")[:MAX_NAME]
			self.family = str(message.get("family") or "Font")[:MAX_TEXT]
			self.state = "receiving"
		elif kind == "file":
			part = message.get("d")
			if self.state == "receiving" and isinstance(part, str) and len(self.parts) < self.total:
				self.parts.append(part)
		elif kind == "ready":
			if self.state != "receiving" or len(self.parts) != self.total:
				self.finish("The file did not arrive complete")
				return
			data = assemble(self.parts)
			self.parts = []
			if data is None:
				self.finish("The file arrived damaged")
				return
			self.fileBytes = data
			self.state = "opening"
			self.link.send({"t": "busy"})  # opening a font can keep me from answering for a while
			self.link.flush()
		elif kind == "end":
			self.finish("The host ended the session")
		elif kind == "saved":
			ago = message.get("ago")
			if ago is None:
				self.saved = ("never", None)
			elif not isinstance(ago, bool) and isinstance(ago, (int, float)) and 0 <= ago < MAX_AGE:
				self.saved = ("at", self.clock - ago)
		elif kind in ("locks", "glyph", "props", "rename", "renamed"):
			if self.font is None:
				self.queue.append(message)
			else:
				self.take(message)

	def take(self, message):
		if message["t"] == "props":
			rows = readProps(message)
			if rows is not None:
				for name in list(rows):
					if name in self.renaming:
						self.nameBack(name, "taken")  # (see the glyph that comes under a name I gave to another one)
					if self.asIKnow(name) != name:
						rows[self.asIKnow(name)] = rows.pop(name)
				self.font.applyProps(rows)
				if message.get("by") != self.me:
					self.events.append(("props", sorted(rows), message.get("by")))
			return
		if message["t"] == "renamed":
			# the host's word on the names I gave. First, the names I gave in this very instant (renaming again,
			# or back): what I keep about each pending name has to be how the font is now
			for change in self.localChanges():
				self.link.send(glyphMessage(change[0], change[1], change[2], self.me))
			done = readRenames(message.get("ok"))
			refused = readRenames(message.get("no"), 3)
			for old, new in done or ():
				if new in self.renaming:
					self.settled(new)
				else:
					# I renamed it again meanwhile: from now on the host knows it by this name
					for name, (before, asked) in list(self.renaming.items()):
						if before == old:
							self.renaming[name] = (new, asked)
			for old, new, why in refused or ():
				if new in self.renaming:
					self.nameBack(new, why)
				elif why != "gone" and self.font.has(new) and not self.font.has(old) and self.font.rename(new, old):
					# I had taken a renaming back, and the host did not follow: it has the glyph under the name
					# I first gave it. (Not when the host has no glyph called that: then somebody else renamed
					# it in the same instant, and I heard of that already)
					self.moveName(new, old)
					self.events.append(("norename", old, new, why))
			return
		if message["t"] == "rename":
			# somebody else renamed glyphs, and the host took it
			pairs = readRenames(message.get("r"))
			if pairs is None:
				return
			for change in self.localChanges():
				self.link.send(glyphMessage(change[0], change[1], change[2], self.me))  # my own names of this instant first
			self.link.send({"t": "heard"})  # what I say from here on is in the new names (see the host's nowCalled)
			done = []
			for old, new in pairs:
				mine = next((name for name, before in self.renaming.items() if before[0] == old), None)
				if mine is not None:
					# I had renamed that very glyph and the host has not answered: its word is this name
					del self.renaming[mine]
					if mine in self.waiting:
						self.waiting.remove(mine)
						self.suspects.append(mine)
					old = mine
				if new in self.renaming:
					self.nameBack(new, "taken")  # I gave that name to another glyph: the host gave it to this one first
				if old != new and self.font.rename(old, new):
					self.moveName(old, new)
					done.append([old, new])
				elif old != new and self.font.has(old) and self.font.has(new):
					# I made a glyph with that very name in the same instant: two glyphs here, one for the host
					self.events.append(("renamelost", old, new, "taken"))
			if done:
				self.events.append(("renamed", done, message.get("by")))
			return
		# my own changes of this instant go out before the host's are taken in (see the host)
		active = self.font.activeGlyph()
		table = message.get("l") if message["t"] == "locks" else None
		mine = bool(active) and (message.get("g") == active or (isinstance(table, dict) and active in table))
		if not self.caught or (mine and not self.caughtOpen):
			self.caught = True
			self.caughtOpen = self.caughtOpen or mine
			for name, layers, order in self.localChanges(active if mine else None):
				self.link.send(glyphMessage(name, layers, order, self.me))
		if message["t"] == "locks":
			table = readLocks(message)
			if table is not None:
				self.setLocks(table)
		else:
			parsed = readGlyphMessage(message)
			if parsed is not None:
				name, layers, order = parsed
				if name in self.renaming:
					# the host has another glyph under the name I just gave to one of mine (it made it in the same
					# instant): mine gets its name back before this one comes in, or it would be drawn over
					self.nameBack(name, "taken")
				# a glyph I renamed a moment ago, still under the name the host knows: it is the one I have
				# under the new name (taken as it comes, a second glyph would appear under the old name)
				name = self.asIKnow(name)
				self.remote(name, layers, order)
				if message.get("no") is True:
					self.events.append(("blocked", name, message.get("by")))  # my change was not taken: this is how it is
				else:
					self.events.append(("edit", name, message.get("by")))
