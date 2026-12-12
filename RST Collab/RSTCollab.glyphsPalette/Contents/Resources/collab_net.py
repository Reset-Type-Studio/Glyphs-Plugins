# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""Collab: the local network side. No Glyphs in here, so it runs in any Python.

Everybody on the same network shouts small JSON packets (who I am, which glyph
I am in, where my cursor is) to a multicast group and to the broadcast address.
There is no server and no connection: whoever listens on the port hears them.
"""
from __future__ import division, print_function, unicode_literals

import errno
import json
import math
import socket
import struct
import sys
import time

MAGIC = "rstc"
VERSION = 1
PORT = 47474
GROUP = "239.255.74.74"
BROADCAST = "255.255.255.255"
MAX_PACKET = 16384

MAX_NAME = 40
MAX_ID = 32
COLORS = 10  # how many colours there are to tell people apart
MAX_TEXT = 120
MAX_POINTS = 60
MAX_TAB = 60  # glyphs of somebody's tab that travel (the ones around the glyph they are in)
MAX_TAB_TEXT = 700  # ... and the characters their names may add up to: a packet stays a packet
NEWLINE = "\n"  # in the list of a tab: a line break
MAX_MESSAGE = 280

# errno values that mean "the system does not let this app talk to the local network"
BLOCKED_ERRORS = (errno.EHOSTUNREACH, errno.ENETUNREACH, errno.EPERM, errno.EACCES, errno.ENETDOWN)


def _text(value, limit):
	"""A string from the network, clipped, without characters that do not print
	(line breaks, direction overrides, halves of surrogate pairs)."""
	if not isinstance(value, str):
		return None
	return "".join(char for char in value[:limit * 2] if char.isprintable())[:limit]


def _number(value):
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		return None
	value = float(value)
	if not math.isfinite(value) or abs(value) > 1e7:
		return None
	return value


def _numbers(value, count):
	if not isinstance(value, (list, tuple)) or len(value) != count:
		return None
	result = [_number(item) for item in value]
	if None in result:
		return None
	return result


def parse(data):
	"""A packet from the network -> a clean message, or None.

	Packets come from anybody on the network: every field is checked and
	clipped, and what is not known is dropped.
	"""
	if len(data) > MAX_PACKET:
		return None
	try:
		raw = json.loads(data.decode("utf-8"))
	except (ValueError, UnicodeDecodeError):
		return None
	if not isinstance(raw, dict) or raw.get("m") != MAGIC or raw.get("v") != VERSION:
		return None
	sender = raw.get("id")
	seq = raw.get("n")
	if not isinstance(sender, str) or not 0 < len(sender) <= MAX_ID or not sender.isalnum():
		return None
	if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
		return None
	bye = raw.get("bye") is True
	name = raw.get("name")
	if not bye and (not isinstance(name, str) or not name.strip()):
		return None  # nobody is nameless
	colour = raw.get("c")
	if isinstance(colour, bool) or not isinstance(colour, int) or not 0 <= colour < COLORS:
		colour = None
	where = raw.get("where")
	if where not in ("edit", "font", "away"):
		where = "away"
	points = []
	rawPoints = raw.get("sel")
	if isinstance(rawPoints, list):
		for item in rawPoints[:MAX_POINTS]:
			point = _numbers(item, 2)
			if point is not None:
				points.append(tuple(point))
	said = raw.get("msg")
	if isinstance(said, list) and len(said) == 2 and isinstance(said[0], int) and not isinstance(said[0], bool) and isinstance(said[1], str) and said[1].strip():
		said = (said[0], said[1].strip()[:MAX_MESSAGE])
	else:
		said = None
	hosting = raw.get("hosting")
	if (
		isinstance(hosting, list) and len(hosting) == 3
		and isinstance(hosting[0], int) and not isinstance(hosting[0], bool) and 0 < hosting[0] < 65536
		and isinstance(hosting[1], int) and not isinstance(hosting[1], bool)
		and isinstance(hosting[2], str)
	):
		hosting = (hosting[0], hosting[1], hosting[2][:MAX_TEXT])
	else:
		hosting = None
	guestOf = raw.get("in")
	if not isinstance(guestOf, str) or not 0 < len(guestOf) <= MAX_ID or not guestOf.isalnum():
		guestOf = None
	tab, tabIndex = None, None
	rawTab = raw.get("tab")
	if isinstance(rawTab, list) and rawTab:
		names = []
		for item in rawTab[:MAX_TAB]:
			entry = NEWLINE if item == NEWLINE else _text(item, MAX_TEXT)
			if not entry:
				names = None
				break
			names.append(entry)
		if names:
			tab = names
			index = raw.get("ti")
			if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < len(names):
				tabIndex = index
	pos = _numbers(raw.get("pos"), 2)
	box = _numbers(raw.get("box"), 4)
	return {
		"id": sender,
		"n": seq,
		"bye": bye,
		"c": colour,
		"cc": raw.get("cc") is True and colour is not None,  # that colour was picked by hand: it wins over one that just fell to somebody
		"name": (_text(name, MAX_NAME) or "?").strip() or "?",
		"font": _text(raw.get("font"), MAX_TEXT),
		"where": where,
		"glyph": _text(raw.get("glyph"), MAX_TEXT),
		"mid": _text(raw.get("mid"), MAX_TEXT),
		"mname": _text(raw.get("mname"), MAX_TEXT),
		"lid": _text(raw.get("lid"), MAX_TEXT),
		"lname": _text(raw.get("lname"), MAX_TEXT),
		"pos": tuple(pos) if pos is not None else None,
		"sel": points,
		"box": tuple(box) if box is not None else None,
		"tab": tab,  # the glyphs in the tab this person is looking at (names; NEWLINE for a line break), around the one they are in
		"ti": tabIndex,  # ... and which of them that one is
		"msg": said,
		"hosting": hosting,  # (TCP port, major version of Glyphs, family) when this person hosts a font
		"in": guestOf,  # id of the host whose shared font this person is looking at right now
		"here": raw.get("here") is True,  # a host looking at the font it shares (and not at another of its windows)
	}


def build(sender, seq, state):
	"""The packet for a state dict (see collab_session.localState)."""
	message = {"m": MAGIC, "v": VERSION, "id": sender, "n": seq}
	message.update(state)
	return json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8", "replace")


def parseAddress(text, defaultPort=PORT):
	"""'192.168.1.20' or '192.168.1.20:47474' -> (host, port), or None."""
	text = (text or "").strip()
	if not text:
		return None
	host, _, port = text.partition(":")
	try:
		port = int(port) if port else defaultPort
	except ValueError:
		return None
	if not host or not 0 < port < 65536:
		return None
	return (host, port)


INTERFACE_NAMES = {}  # address -> "en0": filled by interfaces()


def interfaces():
	"""[(address, broadcast address)] of the IPv4 networks this Mac is on.

	With a VPN or a cable besides the wifi, the default route is not always the
	network the others are on: packets go out through each of them.
	Empty when it cannot be found out (then the default route is used).
	"""
	if sys.platform != "darwin":
		return []
	try:
		import ctypes

		class SockAddr(ctypes.Structure):
			_fields_ = [("len", ctypes.c_uint8), ("family", ctypes.c_uint8), ("port", ctypes.c_uint16), ("addr", ctypes.c_uint8 * 4)]

		class IfAddrs(ctypes.Structure):
			pass

		IfAddrs._fields_ = [
			("next", ctypes.POINTER(IfAddrs)),
			("name", ctypes.c_char_p),
			("flags", ctypes.c_uint),
			("addr", ctypes.POINTER(SockAddr)),
			("netmask", ctypes.POINTER(SockAddr)),
			("dstaddr", ctypes.POINTER(SockAddr)),
			("data", ctypes.c_void_p),
		]
		libc = ctypes.CDLL(None)
		libc.getifaddrs.argtypes = [ctypes.POINTER(ctypes.POINTER(IfAddrs))]
		libc.getifaddrs.restype = ctypes.c_int
		libc.freeifaddrs.argtypes = [ctypes.POINTER(IfAddrs)]
		libc.freeifaddrs.restype = None
		head = ctypes.POINTER(IfAddrs)()
		if libc.getifaddrs(ctypes.byref(head)) != 0:
			return []
		result = []
		try:
			item = head
			while item:
				entry = item.contents
				up = entry.flags & 0x1 and entry.flags & 0x40  # IFF_UP, IFF_RUNNING
				usable = entry.flags & 0x2 and not entry.flags & 0x8  # IFF_BROADCAST, not IFF_LOOPBACK
				if up and usable and entry.addr and entry.netmask and entry.addr.contents.family == socket.AF_INET:
					address = bytes(entry.addr.contents.addr)
					mask = bytes(entry.netmask.contents.addr)
					broadcast = bytes(a | (~m & 0xFF) for a, m in zip(address, mask))
					pair = (socket.inet_ntoa(address), socket.inet_ntoa(broadcast))
					if pair not in result:
						result.append(pair)
						INTERFACE_NAMES[pair[0]] = entry.name.decode("ascii", "replace") if entry.name else ""
				item = entry.next
		finally:
			libc.freeifaddrs(head)
		return result
	except Exception:
		return []


LINKS_REFRESH = 5.0  # seconds: wifi comes and goes


class Channel(object):
	"""One UDP socket: sends to everybody, receives from everybody.

	discovery: shout to the multicast group and to the broadcast address.
	direct: extra (host, port) addresses that get every packet as well, for
	networks that swallow multicast and broadcast.
	"""

	def __init__(self, port=PORT, discovery=True, direct=()):
		self.port = port
		self.discovery = discovery
		self.direct = list(direct)
		self.sock = None
		self.links = []  # [(address, broadcast)] of the networks in use
		self.linksTime = None
		self.joinedOn = []  # interface addresses with a multicast membership ("0.0.0.0" = default route)
		self.error = None  # errno of the last send, when nothing got out
		self.sent = 0
		self.received = 0

	def isOpen(self):
		return self.sock is not None

	def open(self):
		if self.sock is not None:
			return
		sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
		try:
			sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
			if hasattr(socket, "SO_REUSEPORT"):
				# several Glyphs on one Mac (Glyphs 3 and 4, say) share the port
				sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
			sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
			sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
			sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
			sock.bind(("", self.port))
			sock.setblocking(False)
		except OSError:
			sock.close()
			raise
		self.sock = sock
		self.links = []
		self.linksTime = None
		self.joinedOn = []
		self.refreshLinks()

	@property
	def joined(self):
		return bool(self.joinedOn)

	def membership(self, option, address):
		try:
			self.sock.setsockopt(socket.IPPROTO_IP, option, struct.pack("4s4s", socket.inet_aton(GROUP), socket.inet_aton(address)))
			return True
		except OSError:
			return False

	def refreshLinks(self, now=None):
		"""Look at the networks again and listen to the multicast group on each.
		Joining fails while the Mac has no network: it is tried again later."""
		if self.sock is None or not self.discovery:
			return
		now = time.monotonic() if now is None else now
		if self.linksTime is not None and now - self.linksTime < LINKS_REFRESH and self.joinedOn:
			return
		self.linksTime = now
		links = interfaces()
		wanted = [address for address, _ in links] or ["0.0.0.0"]
		if links == self.links and wanted == self.joinedOn:
			return
		for address in self.joinedOn:
			self.membership(socket.IP_DROP_MEMBERSHIP, address)
		self.links = links
		self.joinedOn = [address for address in wanted if self.membership(socket.IP_ADD_MEMBERSHIP, address)]

	def close(self):
		if self.sock is not None:
			try:
				self.sock.close()
			except OSError:
				pass
			self.sock = None
			self.links = []
			self.joinedOn = []

	def targets(self):
		"""[(interface address or None, (host, port))]: where every packet goes."""
		result = []
		if self.discovery:
			if self.links:
				for address, broadcast in self.links:
					result.append((address, (GROUP, self.port)))
					result.append((None, (broadcast, self.port)))
			else:
				result.append((None, (GROUP, self.port)))
				result.append((None, (BROADCAST, self.port)))
		result.extend((None, target) for target in self.direct)
		return result

	def send(self, data):
		"""Send to every target. Returns how many sends went out."""
		if self.sock is None:
			return 0
		self.refreshLinks()
		done = 0
		failure = None
		for interface, target in self.targets():
			try:
				if interface is not None:
					self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(interface))
				self.sock.sendto(data, target)
				done += 1
			except OSError as error:
				if error.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
					failure = error.errno or -1
		self.error = None if done else failure
		self.sent += done
		return done

	def receive(self, limit=200):
		"""Everything that arrived since the last call: [(message, host)]."""
		result = []
		if self.sock is None:
			return result
		for _ in range(limit):
			try:
				data, address = self.sock.recvfrom(65535)
			except (BlockingIOError, InterruptedError):
				break
			except OSError:
				break
			message = parse(data)
			if message is not None:
				self.received += 1
				result.append((message, address[0]))
		return result

	def isBlocked(self):
		"""True when nothing gets out: no network, or the system refuses it to this app."""
		return self.error in BLOCKED_ERRORS

	def hasNetwork(self):
		return bool(self.links) or not self.discovery
