# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""RST Collab: the reliable connection between a host and its guests.

Presence (collab_net) is shouted over UDP and may get lost. The font file and
the edits may not: they go through TCP. A Link is one connection carrying
JSON messages, each preceded by its length. Nothing here blocks: everything
is polled from the timer on the main thread. No Glyphs in here.
"""
from __future__ import division, print_function, unicode_literals

import base64
import errno
import json
import socket
import struct
import zlib

MAX_FRAME = 8 * 1024 * 1024  # bytes: a message larger than this is not one of ours
CHUNK = 256 * 1024  # the font file travels in pieces of this size
READ_BUDGET = 4 * 1024 * 1024  # bytes read per poll, so that a big file does not freeze the app
MAX_OUTBOX = 384 * 1024 * 1024  # bytes waiting to go out to one peer; a font file fits many times over

NOT_YET = (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINPROGRESS, errno.ENOTCONN, errno.EALREADY, errno.EINTR)


def squeeze(data):
	"""bytes -> text that fits in JSON (compressed)."""
	return base64.b64encode(zlib.compress(data, 6)).decode("ascii")


def unsqueeze(text, limit=64 * 1024 * 1024):
	"""The reverse; None when it is not valid or absurdly large."""
	try:
		unpacker = zlib.decompressobj()
		data = unpacker.decompress(base64.b64decode(text, validate=True), limit)
		if unpacker.unconsumed_tail or not unpacker.eof:
			return None  # larger than allowed, or cut short
		return data
	except Exception:
		return None


def pieces(data):
	"""A file as a list of texts for 'file' messages."""
	packed = zlib.compress(data, 6)
	return [base64.b64encode(packed[start:start + CHUNK]).decode("ascii") for start in range(0, len(packed), CHUNK)] or [""]


def assemble(texts, limit=512 * 1024 * 1024):
	try:
		packed = b"".join(base64.b64decode(text, validate=True) for text in texts)
		unpacker = zlib.decompressobj()
		data = unpacker.decompress(packed, limit)
		if unpacker.unconsumed_tail or not unpacker.eof:
			return None  # larger than allowed, or cut short
		return data
	except Exception:
		return None


class Link(object):
	"""One TCP connection, non blocking, carrying JSON messages."""

	def __init__(self, sock, address=None):
		sock.setblocking(False)
		try:
			sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
		except OSError:
			pass
		self.sock = sock
		self.address = address
		self.inbox = bytearray()
		self.outbox = bytearray()
		self.closed = False
		self.error = None
		self.heard = None  # when something last arrived (the clock is the caller's)

	@classmethod
	def connect(cls, host, port):
		sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
		sock.setblocking(False)
		try:
			sock.connect((host, port))
		except OSError as error:
			if error.errno not in NOT_YET:
				sock.close()
				raise
		return cls(sock, (host, port))

	def send(self, message):
		if self.closed:
			return
		# ASCII with escapes: a name holding half of a surrogate pair cannot make this fail
		data = json.dumps(message, separators=(",", ":"), ensure_ascii=True).encode("ascii")
		self.outbox += struct.pack(">I", len(data)) + data
		if len(self.outbox) > MAX_OUTBOX:
			self.close(-4)  # the other side is not reading: do not pile up memory for it

	def pending(self):
		return len(self.outbox)

	def close(self, error=None):
		if not self.closed:
			self.closed = True
			self.error = error
			try:
				self.sock.close()
			except OSError:
				pass

	def drain(self, seconds=0.5):
		"""Before hanging up on purpose: give what is waiting a moment to go out."""
		import time
		end = time.monotonic() + seconds
		while self.outbox and not self.closed and time.monotonic() < end:
			self.flush()
			if self.outbox:
				time.sleep(0.005)

	def flush(self):
		while self.outbox and not self.closed:
			try:
				sent = self.sock.send(bytes(self.outbox[:CHUNK]))
			except OSError as error:
				if error.errno not in NOT_YET:
					self.close(error.errno or -1)
				return
			if sent <= 0:
				return
			del self.outbox[:sent]

	def pump(self, now=None):
		"""Send what is waiting, read what arrived. Returns the complete messages."""
		messages = []
		if self.closed:
			return messages
		if self.heard is None:
			self.heard = now
		self.flush()
		read = 0
		while not self.closed and read < READ_BUDGET:
			try:
				data = self.sock.recv(CHUNK)
			except OSError as error:
				if error.errno not in NOT_YET:
					self.close(error.errno or -1)
				break
			if not data:
				self.close()  # the other side hung up
				break
			self.inbox += data
			read += len(data)
			self.heard = now
		while len(self.inbox) >= 4:
			(size,) = struct.unpack(">I", bytes(self.inbox[:4]))
			if size > MAX_FRAME:
				self.close(-2)
				break
			if len(self.inbox) < 4 + size:
				break
			raw = bytes(self.inbox[4:4 + size])
			del self.inbox[:4 + size]
			try:
				message = json.loads(raw.decode("utf-8"))
			except Exception:  # not JSON, not UTF-8, or nested so deep that reading it gives up
				self.close(-3)
				break
			if isinstance(message, dict) and isinstance(message.get("t"), str):
				messages.append(message)
		return messages


class Listener(object):
	"""The host's door: a TCP port of the system's choosing."""

	def __init__(self):
		sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
		sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
		sock.bind(("", 0))
		sock.listen(16)
		sock.setblocking(False)
		self.sock = sock
		self.port = sock.getsockname()[1]

	def accept(self):
		links = []
		if self.sock is None:
			return links
		for _ in range(16):
			try:
				sock, address = self.sock.accept()
			except OSError:
				break
			links.append(Link(sock, address))
		return links

	def close(self):
		if self.sock is not None:
			try:
				self.sock.close()
			except OSError:
				pass
			self.sock = None
