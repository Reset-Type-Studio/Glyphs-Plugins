# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""Collab: who is around. No Glyphs in here either.

A Session publishes my state through a Channel and keeps the last state heard
from every other person (a Peer) until they say goodbye or go quiet.
"""
from __future__ import division, print_function, unicode_literals

import uuid

from collab_net import COLORS, MAX_MESSAGE, build

HEARTBEAT = 1.0  # seconds between packets when nothing changes
EXPIRE = 3.5  # seconds of silence after which somebody is gone
SAY_TIME = 6.0  # seconds a message keeps travelling in my packets: packets get lost, six of them do not
MAX_PEERS = 40  # more than this is not a studio, it is somebody flooding the network

# What the list of people shows; the rest (cursor, selection) only matters to the drawing.
PLACE_KEYS = ("name", "font", "where", "glyph", "mid", "mname", "lid", "lname", "c", "hosting", "in", "here")


def colorIndex(ident):
	"""The colour somebody starts with comes from their id."""
	try:
		return int(ident[:8], 16) % COLORS
	except ValueError:
		return sum(ord(char) for char in ident) % COLORS


def place(state):
	return tuple(state.get(key) for key in PLACE_KEYS)


class Peer(object):
	def __init__(self, ident, host, state, now):
		self.id = ident
		self.host = host
		self.state = state
		self.seen = now
		self.heard = None  # number of the last message read from this person
		self.bubble = None  # that message, while it is shown next to their cursor
		self.bubbleUntil = 0.0

	@property
	def color(self):
		"""Everybody sees a person in the same colour: the one that person announces."""
		chosen = self.__dict__["state"].get("c")
		return chosen if chosen is not None else colorIndex(self.id)

	def __getattr__(self, key):
		# peer.glyph, peer.pos, ... read the last state heard
		try:
			return self.__dict__["state"][key]
		except KeyError:
			raise AttributeError(key)


class Session(object):
	def __init__(self, channel, ident=None):
		self.channel = channel
		self.id = ident or uuid.uuid4().hex[:12]
		self.color = colorIndex(self.id)
		self.chosen = None  # the colour I picked by hand, if any
		self.expire = EXPIRE  # seconds of silence after which somebody is gone (longer through a server)
		self.peers = {}
		self.seq = 0
		self.sentState = None
		self.sentTime = 0.0
		self.said = None  # (number, text) of my last message
		self.saidUntil = 0.0
		self.inbox = []  # [(peer, text)] not yet shown

	def say(self, text, now):
		"""Send a message to everybody who is on."""
		text = (text or "").strip()[:MAX_MESSAGE]
		if not text:
			return False
		self.said = ((self.said[0] if self.said else 0) + 1, text)
		self.saidUntil = now + SAY_TIME
		return True

	def sortedPeers(self):
		return sorted(self.peers.values(), key=lambda peer: (peer.name.lower(), peer.id))

	def receive(self, now):
		"""Read the network. Returns [(peer, oldState, newState)]:
		oldState is None for somebody new, newState is None for somebody gone."""
		changes = []
		for message, host in self.channel.receive():
			ident = message["id"]
			if ident == self.id:
				continue  # my own voice
			peer = self.peers.get(ident)
			if peer is not None and message["n"] <= peer.state["n"]:
				if message.get("alive") and host == peer.host:
					peer.seen = now  # through a server: nothing new from them, and they are there
				continue  # the same packet by another road, or an old one
			if peer is not None and host != peer.host:
				continue  # that id speaks from another machine: while the first one is alive, it is the one
			if message["bye"]:
				if peer is not None:
					del self.peers[ident]
					changes.append((peer, peer.state, None))
				continue
			if peer is None:
				if len(self.peers) >= MAX_PEERS:
					continue
				peer = Peer(ident, host, message, now)
				self.peers[ident] = peer
				changes.append((peer, None, message))
			else:
				old = peer.state
				peer.state = message
				peer.host = host
				peer.seen = now
				changes.append((peer, old, message))
			said = message["msg"]
			if said is not None and said[0] != peer.heard:
				peer.heard = said[0]
				self.inbox.append((peer, said[1]))
		for ident, peer in list(self.peers.items()):
			if now - peer.seen > self.expire:
				del self.peers[ident]
				changes.append((peer, peer.state, None))
		if changes:
			self.settleColor()
		return changes

	def choose(self, index):
		"""Pick my colour by hand (None: back to the one that falls to me)."""
		self.chosen = index if index is not None and 0 <= index < COLORS else None
		if self.chosen is None:
			self.color = colorIndex(self.id)
		self.settleColor()

	def settleColor(self):
		"""Nobody shares a colour. Of two people with the same one, the one who picked it by hand
		keeps it; otherwise the one with the smaller id does. The other takes a free colour.
		Everybody applies the same rule, so only one of the two moves."""
		def yields(colour, picked):
			# is there somebody on this colour with a better claim to it than mine?
			for peer in self.peers.values():
				if peer.color == colour:
					theirs = peer.state.get("cc") is True
					if theirs != picked:
						if theirs:
							return True
					elif peer.id < self.id:
						return True
			return False

		wanted = self.chosen if self.chosen is not None else self.color
		if not yields(wanted, self.chosen is not None):
			self.color = wanted
			return
		if self.color != wanted and not yields(self.color, False):
			return  # I already stepped aside, and nobody claims where I stand
		taken = set(peer.color for peer in self.peers.values())
		free = [index for index in range(COLORS) if index not in taken]
		if free:
			# not simply the first free one: several people may be moving at once
			self.color = free[colorIndex(self.id[::-1]) % len(free)]

	def publish(self, state, now):
		"""Send my state when it changed, and once in a while anyway. True if sent."""
		state["c"] = self.color
		if self.chosen is not None and self.color == self.chosen:
			state["cc"] = True
		if self.said is not None and now < self.saidUntil:
			state["msg"] = list(self.said)
		if state == self.sentState and now - self.sentTime < HEARTBEAT:
			return False
		self.seq += 1
		self.channel.send(build(self.id, self.seq, state))
		self.sentState = state
		self.sentTime = now
		return True

	def goodbye(self):
		self.seq += 1
		state = {"bye": True}
		if self.sentState:
			state["name"] = self.sentState.get("name")
		self.channel.send(build(self.id, self.seq, state))
		self.sentState = None
