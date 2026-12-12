# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""RST Collab: a session through a server, for people who are not on the same network.

On a local network everybody hears everybody (collab_net) and a guest connects
straight to its host (collab_wire). Across the internet neither is possible:
every Mac sits behind a router. So everybody talks to one server instead, a
relay (relay.php, next to this file), which keeps for each session ("room") the
last presence of each person and the messages waiting for each person.

There is no relay of ours: whoever wants sessions across networks puts relay.php
on a website of their own, once (collab_setup: the window that walks through it).
The file is saved from the plugin with a key in it, and the server takes only who
brings that key. The people of a team never see any of this: the host copies an
invitation, a line of text with the address of the server, its key and the code
of the session, and the others paste it.

The relay is a mailbox and cannot read what it holds. A session has a code
(ten letters and digits the host tells the others); from it come the name of
the room and the keys everything is encrypted and signed with. The code itself
never leaves the Macs.

For the rest of the plugin nothing changes: RelayChannel stands in for the UDP
Channel, RelayLink for a TCP Link, RelayListener for the host's Listener. The
talking to the server happens on threads of its own (RelayClient): one takes
there what I say the moment I say it, one waits for what there is for me, so
that a slow network never holds Glyphs up and nothing waits for a clock.

No Glyphs in here.
"""
from __future__ import division, print_function, unicode_literals

import collections
import ctypes
import hashlib
import hmac
import http.client
import json
import os
import secrets
import socket
import ssl
import subprocess
import threading
import time
import urllib.parse

from collab_net import parse

APP = "rstc4"  # the generation of what is said to the relay: each has rooms of its own
RELAY_REV = 2  # the relay.php that comes with this plugin (REV in that file): an older one on a server has to be replaced
RELAY_NAME = "relay.php"
KEY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
KEY_LENGTH = 16  # a server's key: who brings it gets in (the server keeps only its digest)
CHECK_TIMEOUT = 12.0  # seconds a server gets to answer when it is tried out
VERSION = 1
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no I, O, 0, 1: a code gets read aloud and typed
CODE_LENGTH = 10
WAIT = 10  # seconds the server may hold back its answer to "what is there for me?"
BEAT = 3.0  # seconds between renewals of my presence while it does not change
SPARE_AT = 4  # requests left on a connection when the next one gets opened ahead of time
BUSY_FOR = 3.0  # seconds "something is going on" lasts after the last sign of it
BATCH = 1536 * 1024  # bytes of messages in one request, about
TIMEOUT = 20.0  # seconds a request may take
SILENT = 10.0  # seconds without an answer after which the server is shown as not answering
MAX_OUTBOX = 384 * 1024 * 1024  # bytes waiting to go to one person (see collab_wire)
CLOSE = b"\x00close"  # in place of a message: this side hung up
CONN = 8  # characters that tell the connections between the same two people apart


# ---- the code of a session, and the keys that come from it ---------------------


def newCode():
	return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))


def cleanCode(text):
	"""What somebody typed -> the code, or None when it cannot be one."""
	text = "".join(char for char in str(text or "").upper() if char.isalnum())
	if len(text) != CODE_LENGTH or any(char not in ALPHABET for char in text):
		return None
	return text


def showCode(code):
	return "%s-%s" % (code[:CODE_LENGTH // 2], code[CODE_LENGTH // 2:])


# ---- a server, and the invitation that carries it ------------------------------


def newKey():
	return "".join(secrets.choice(KEY_ALPHABET) for _ in range(KEY_LENGTH))


def cleanKey(text):
	text = "".join(char for char in str(text or "").lower() if char.isalnum())
	return text if len(text) == KEY_LENGTH else None


def cleanAddress(text):
	"""What somebody typed or pasted -> 'https://site/folder/relay.php', or None when it cannot be an address.
	Without 'https://' it is added; plain http only stays for this Mac itself (tests)."""
	text = str(text or "").strip().strip("<>\"'“”‘’").strip()
	text = text.split("#", 1)[0].strip()
	if not text or any(char.isspace() for char in text):
		return None
	if "://" not in text:
		text = "https://" + text.lstrip("/")
	try:
		parts = urllib.parse.urlsplit(text)
		host = parts.hostname or ""
	except ValueError:
		return None
	if parts.scheme not in ("http", "https") or not host or ("." not in host and host != "localhost"):
		return None
	scheme = "http" if parts.scheme == "http" and host in ("localhost", "127.0.0.1") else "https"
	return urllib.parse.urlunsplit((scheme, parts.netloc, parts.path or "/", parts.query, ""))


def readInvitation(text):
	"""What somebody pasted in the field -> dict(url, key, code), each None when it is not in there;
	None when it is nothing I know. An invitation has the three; a code alone is for the server I
	already have; an address with a key and no code is a server (somebody passing theirs on)."""
	text = str(text or "").strip()
	if not text:
		return None
	if "#" not in text and "/" not in text and "." not in text:
		code = cleanCode(text)
		return {"url": None, "key": None, "code": code} if code else None
	url = cleanAddress(text)
	if url is None:
		return None
	tail = "".join(char for char in text.partition("#")[2] if char.isalnum())
	if len(tail) == KEY_LENGTH + CODE_LENGTH:
		code = cleanCode(tail[KEY_LENGTH:])
		if code is None:
			return None
		return {"url": url, "key": tail[:KEY_LENGTH].lower(), "code": code}
	if len(tail) == KEY_LENGTH:
		return {"url": url, "key": tail.lower(), "code": None}
	if not tail:
		return {"url": url, "key": None, "code": None}
	return None


def serverLink(url, key):
	"""A server, as one line of text: what somebody pastes to use the same server."""
	return "%s#%s" % (url, key)


def invitation(url, key, code):
	"""What a host sends its guests: the server and the session, in one line of text."""
	return "%s#%s-%s" % (url, key, code)


def siteOf(url):
	"""'studio.com' out of the address of a server: how it is named to people."""
	try:
		host = urllib.parse.urlsplit(url).netloc
	except ValueError:
		return url
	return host[4:] if host.startswith("www.") else host


def relayFile(key):
	"""The server file with this key in it (its digest: the file never holds the key itself), as bytes."""
	with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), RELAY_NAME), "rb") as handle:
		source = handle.read()
	blank = b"const KEY = '';"
	if source.count(blank) != 1:
		raise IOError("the server file that comes with the plugin is not as expected")
	return source.replace(blank, ("const KEY = '%s';" % hashlib.sha256(key.encode("ascii")).hexdigest()).encode("ascii"))


class Refused(IOError):
	"""The server answered, and said no."""

	def __init__(self, status, why=None, rev=None):
		IOError.__init__(self, "the server said %s%s" % (status, " (%s)" % why if why else ""))
		self.status = status
		self.why = why
		self.rev = rev if isinstance(rev, int) else None


def refusal(status, data):
	why = rev = None
	try:
		head = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
		if isinstance(head, dict):
			why, rev = head.get("why"), head.get("rev")
	except Exception:
		pass
	return Refused(status, why if isinstance(why, str) else None, rev)


def explain(error):
	"""A no of the server, in words for whoever is in front of the palette; None when it is not one I know."""
	if not isinstance(error, Refused):
		return None
	if error.why == "not for me":
		if error.rev is not None and error.rev > RELAY_REV:
			return "This RST Collab is older than the server: update the plugin"
		return "The server file is out of date: save it again (Server…) and upload it"
	if error.why == "no key":
		return "The server does not take this key: ask for a new invitation"
	if error.why == "full":
		return "The server is full: too many people at once"
	if error.why == "not set up":
		return "The server file has no key: save it from Server… and upload it"
	if error.why == "no storage":
		return "The server cannot keep files: see Server…"
	if error.status == 404:
		return "The server file is not at that address any more"
	return None


def fetch(url, body=None, timeout=CHECK_TIMEOUT):
	"""One request, following the site when it sends me elsewhere (to www, to https) -> (status, bytes, the address that answered)."""
	for _ in range(5):
		parts = urllib.parse.urlsplit(url)
		if parts.scheme == "https":
			connection = http.client.HTTPSConnection(parts.netloc, timeout=timeout, context=secureContext())
		else:
			connection = http.client.HTTPConnection(parts.netloc, timeout=timeout)
		try:
			path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
			if body is None:
				connection.request("GET", path, headers={"Accept": "application/json", "User-Agent": "RST Collab"})
			else:
				connection.request("POST", path, body, {"Content-Type": "application/octet-stream", "User-Agent": "RST Collab"})
			response = connection.getresponse()
			data = response.read(2 * 1024 * 1024)
			moved = response.getheader("Location")
		finally:
			connection.close()
		if response.status in (301, 302, 303, 307, 308) and moved:
			url = urllib.parse.urljoin(url, moved)
			continue
		return response.status, data, url
	raise IOError("the site keeps sending me elsewhere")


def checkServer(text, keys):
	"""Try a server out, the way the Test button does: is the file there, does it run, is it the
	one this plugin needs, can it keep things, does it take one of these keys?
	-> dict(ok, message, url, key). The message is for somebody who knows nothing about servers.
	Slow (the network): not for the main thread."""
	result = {"ok": False, "message": "", "url": None, "key": None}
	said = readInvitation(text) if ("#" in str(text or "") or "/" in str(text or "") or "." in str(text or "")) else None
	if said is None or said["url"] is None:
		result["message"] = "That does not look like an address. It is where the file is on your site, like yoursite.com/collab/relay.php"
		return result
	if said["key"]:
		keys = [said["key"]] + [key for key in keys if key != said["key"]]  # somebody passed their server on: its key comes with it
	first = said["url"]
	tries = [first]
	if not urllib.parse.urlsplit(first).path.lower().endswith(".php"):
		tries.append(first.rstrip("/") + "/" + RELAY_NAME)  # the folder was given: the file is in it
	site = siteOf(first)
	found = None
	problem = None
	for url in tries:
		try:
			status, data, where = fetch(url + ("&" if urllib.parse.urlsplit(url).query else "?") + "info")
		except ssl.SSLError:
			result["message"] = "The secure connection (https) to %s does not work. The site needs a valid certificate." % site
			return result
		except Exception as error:
			if isinstance(error, ssl.SSLCertVerificationError) or "CERTIFICATE" in str(error).upper():
				result["message"] = "The secure connection (https) to %s does not work. The site needs a valid certificate." % site
			else:
				result["message"] = "Could not reach %s. Check the address, and that this Mac is online." % site
			return result
		where = where.rsplit("?", 1)[0] if where.endswith("?info") else where.replace("&info", "")
		head = None
		try:
			head = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
		except Exception:
			pass
		if status == 200 and isinstance(head, dict) and head.get("service") == "RST Collab relay":
			found = (head, where)
			break
		if status == 200 and data.lstrip()[:5] == b"<?php":
			problem = "That site does not run PHP: the file comes back as plain text. It needs a hosting with PHP."
		elif status == 200 and (b"Parse error" in data[:2000] or b"Fatal error" in data[:2000]):
			problem = "The site gave an error running the file. It needs PHP 7.1 or newer."  # a site that shows PHP's errors answers 200
		elif status == 200 and isinstance(head, dict) and "why" not in head and "service" not in head:
			problem = problem or "That address answers, but the server file is not there."
		elif status in (404, 410):
			problem = problem or "There is no file at that address. Check the folder and the name of the file."
		elif status in (401, 403):
			problem = problem or "The site does not let that file be opened (%d). Check its permissions with your hosting." % status
		elif status >= 500:
			problem = "The site gave an error running the file (%d). It needs PHP 7.1 or newer." % status
		else:
			problem = problem or "That address answers, but the server file is not there."
	if found is None:
		result["message"] = problem or "That address answers, but the server file is not there."
		return result
	head, url = found
	result["url"] = url
	rev = head.get("rev") if isinstance(head.get("rev"), int) else 1
	if rev < RELAY_REV:
		result["message"] = "That is an older server file. Save it again (step 1) and upload it over the old one."
		return result
	if not head.get("setup"):
		result["message"] = "That file has no key in it. Upload the one saved in step 1."
		return result
	if not head.get("storage"):
		result["message"] = "The file runs, but it cannot make the folder where it keeps things. Ask your hosting to let PHP write in the folder the file is in."
		return result
	if not keys:
		result["message"] = "That server was set up by somebody else. Ask them for an invitation, or upload the file saved in step 1."
		return result
	for key in keys:
		hello = json.dumps({"v": VERSION, "app": APP, "k": key, "hello": True}, separators=(",", ":")).encode("ascii") + b"\n"
		try:
			status, data, _ = fetch(url, hello)
		except Exception:
			result["message"] = "Could not reach %s. Check that this Mac is online." % site
			return result
		if status == 200:
			result.update({"ok": True, "key": key, "message": "Works. You can share now."})
			return result
		no = refusal(status, data)
		if no.why != "no key":
			result["message"] = explain(no) or "The server answered something unexpected (%s)." % status
			if no.why == "not for me":
				result["message"] = "This RST Collab is older than that server file: update the plugin." if rev > RELAY_REV else "That is an older server file. Save it again (step 1) and upload it over the old one."
			return result
	result["message"] = "That server was set up by somebody else. Ask them for an invitation, or upload the file saved in step 1."
	return result


class Keys(object):
	def __init__(self, code):
		material = hashlib.pbkdf2_hmac("sha256", code.encode("ascii"), b"RST Collab room v1", 200000, 64)
		self.cipher = material[:32]
		self.signing = material[32:]
		self.room = hmac.new(self.signing, b"room", hashlib.sha256).hexdigest()[:32]


_library = None


def _crypt(operation, key, vector, data):
	"""AES-256-CBC with padding, by the system's own library (CommonCrypto)."""
	global _library
	if _library is None:
		library = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
		library.CCCrypt.restype = ctypes.c_int32
		library.CCCrypt.argtypes = [
			ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p,
			ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t),
		]
		_library = library
	room = len(data) + 32
	out = ctypes.create_string_buffer(room)
	moved = ctypes.c_size_t(0)
	status = _library.CCCrypt(operation, 0, 1, key, len(key), vector, data, len(data), out, room, ctypes.byref(moved))  # AES, PKCS7
	if status != 0:
		return None
	return out.raw[:moved.value]


def seal(keys, label, data):
	"""bytes -> a blob only the people with the code can read, and nobody can alter or pass
	off as something else (the label says what it is: who it is from, for whom, which number)."""
	vector = os.urandom(16)
	body = vector + _crypt(0, keys.cipher, vector, data)
	return body + hmac.new(keys.signing, label + b"\x00" + body, hashlib.sha256).digest()


def unseal(keys, label, blob):
	"""The reverse; None when it is not what it claims to be."""
	if len(blob) < 16 + 16 + 32:
		return None
	body, tag = blob[:-32], blob[-32:]
	if not hmac.compare_digest(tag, hmac.new(keys.signing, label + b"\x00" + body, hashlib.sha256).digest()):
		return None
	return _crypt(1, keys.cipher, body[:16], body[16:])


_context = None


def secureContext():
	"""The Python inside Glyphs may come without the list of authorities a certificate is checked
	against: then the Mac's own list is taken."""
	global _context
	if _context is None:
		context = ssl.create_default_context()
		try:
			if not context.cert_store_stats().get("x509_ca"):
				roots = subprocess.run(
					["/usr/bin/security", "find-certificate", "-a", "-p", "/System/Library/Keychains/SystemRootCertificates.keychain"],
					capture_output=True, timeout=20,
				).stdout.decode("ascii", "replace")
				if "BEGIN CERTIFICATE" in roots:
					context.load_verify_locations(cadata=roots)
		except Exception:
			pass
		_context = context
	return _context


# ---- the thread that talks to the server ---------------------------------------


class Line(object):
	"""A connection to the server that stays open, and the next one opened ahead of time: the
	server hangs up after a number of requests, and a new connection takes long enough (several
	trips to a server that may be far away) to be felt as a stutter."""

	def __init__(self, host, secure, timeout):
		self.host = host
		self.secure = secure
		self.timeout = timeout
		self.connection = None
		self.spare = None
		self.warming = False
		self.closed = False
		self.opened = 0  # connections made while a request waited for them (the ones that are felt)

	def open(self):
		if self.secure:
			connection = http.client.HTTPSConnection(self.host, timeout=self.timeout, context=secureContext())
		else:
			connection = http.client.HTTPConnection(self.host, timeout=self.timeout)
		connection.connect()
		return connection

	def warm(self):
		try:
			connection = self.open()
		except Exception:
			connection = None
		if self.closed and connection is not None:
			connection.close()
			connection = None
		self.spare = connection
		self.warming = False

	def drop(self):
		connection, self.connection = self.connection, None
		if connection is not None:
			try:
				connection.close()
			except Exception:
				pass

	def close(self):
		"""From any thread: whoever waits for an answer on this line stops waiting."""
		self.closed = True
		for connection in (self.connection, self.spare):
			if connection is not None:
				try:
					if connection.sock is not None:
						connection.sock.shutdown(socket.SHUT_RDWR)
				except Exception:
					pass
				try:
					connection.close()
				except Exception:
					pass
		self.connection = None
		self.spare = None

	def post(self, path, body):
		"""-> what the server answered. Raises when it cannot be reached or says no."""
		for attempt in (0, 1):
			brandNew = False
			if self.connection is None:
				if self.spare is not None:
					self.connection, self.spare = self.spare, None
				else:
					self.connection = self.open()
					self.opened += 1
					brandNew = True
			try:
				self.connection.request("POST", path, body, {"Content-Type": "application/octet-stream", "Connection": "keep-alive"})
				response = self.connection.getresponse()
				data = response.read()
			except Exception:
				self.drop()
				if brandNew or attempt or self.closed:
					raise
				continue  # a connection that had been open for a while: the server may have hung up on it. Once more, on a new one
			left = None
			for part in (response.getheader("Keep-Alive") or "").split(","):
				name, _, value = part.strip().partition("=")
				if name == "max" and value.isdigit():
					left = int(value)
			if (response.getheader("Connection") or "").lower() == "close" or left == 0:
				self.drop()
			elif left is not None and left <= SPARE_AT and self.spare is None and not self.warming and not self.closed:
				self.warming = True
				threading.Thread(target=self.warm, name="RST Collab relay (next connection)", daemon=True).start()
			if response.status != 200:
				raise refusal(response.status, data)
			return data


class RelayClient(object):
	"""One person in one room. Two threads talk to the server: one takes there what I have to
	say the moment I have it, the other waits for what there is for me (the server holds its
	answer back until something happens). Everything else is called from the main thread."""

	def __init__(self, url, key, code, ident):
		parts = urllib.parse.urlsplit(url)
		self.url = url
		self.key = key  # the server's: without it the server takes nobody
		self.secure = parts.scheme != "http"
		self.host = parts.netloc
		self.path = parts.path or "/"
		self.code = code
		self.keys = Keys(code)
		self.address = (ident + secrets.token_hex(4)).lower()  # a new one each time: an earlier me is somebody else
		self.lock = threading.Lock()
		self.wake = threading.Event()  # there is something to take to the server
		self.threads = []
		self.lines = []
		self.leaving = False
		self.deadline = None
		self.presence = None  # my sealed presence, when it has not gone out yet
		self.gone = False  # my presence is to be taken away (a goodbye)
		self.touched = 0.0  # when my presence was last sent or renewed
		self.announced = False  # my presence has reached the server at least once: from then on it can be renewed
		self.outgoing = collections.deque()  # (to, number, blob) in the order they were said
		self.waiting = {}  # to -> bytes not sent yet
		self.numbers = {}  # to -> the number of my last message to them
		self.heardUpTo = {}  # from -> the number of their last message I took
		self.inbox = {}  # (from, connection) -> deque of bytes
		self.dropped = collections.deque(maxlen=64)  # connections that were closed here: what still arrives for them goes nowhere
		self.seen = {}  # address -> their sealed presence as last seen (not opened twice)
		self.news = []  # [(presence packet, address)] not read yet
		self.left = []  # addresses the server no longer hands out: they went away
		self.alive = []  # addresses the server still has, with nothing new to say
		self.tick = -1  # the room's count as last seen: the server answers when it differs
		self.busyUntil = 0.0
		self.error = None  # why the last request failed
		self.refused = None  # ... and, when the server itself said no, that no (see explain)
		self.answered = None  # when the server last answered
		self.started = time.monotonic()
		self.requests = 0
		self.limit = BATCH

	# -- from the main thread

	def start(self):
		if not self.threads:
			for target, name in ((self.talk, "RST Collab relay (out)"), (self.listen, "RST Collab relay (in)")):
				thread = threading.Thread(target=target, name=name, daemon=True)
				self.threads.append(thread)
				thread.start()

	def stop(self, wait=2.5):
		"""Leave the room: what is waiting gets a moment to go out, then my presence is taken away."""
		if not self.threads:
			return
		with self.lock:
			self.leaving = True
			self.gone = True
			self.deadline = time.monotonic() + wait
		self.wake.set()
		self.threads[0].join(wait + 1.0)
		for line in list(self.lines):
			line.close()  # the one that is waiting for an answer stops waiting
		self.threads[1].join(0.5)
		self.threads = []

	def active(self):
		"""Something is going on (kept for the log; nothing waits on a clock any more)."""
		self.busyUntil = time.monotonic() + BUSY_FOR
		self.wake.set()

	def silent(self):
		"""Has the server not answered for a while?"""
		last = self.answered if self.answered is not None else self.started
		return time.monotonic() - last > SILENT

	def setPresence(self, data):
		sealed = seal(self.keys, b"p:" + self.address.encode("ascii"), data)
		with self.lock:
			self.presence = sealed
		self.wake.set()

	def takePresence(self):
		with self.lock:
			news, self.news = self.news, []
		return news

	def takeLeft(self):
		with self.lock:
			left, self.left = self.left, []
		return left

	def takeAlive(self):
		with self.lock:
			alive, self.alive = self.alive, []
		return alive

	def send(self, to, connection, data):
		with self.lock:
			number = self.numbers.get(to, 0) + 1
			self.numbers[to] = number
			label = ("m:%s:%s:%d" % (self.address, to, number)).encode("ascii")
			blob = seal(self.keys, label, connection.encode("ascii") + data)
			self.outgoing.append((to, number, blob))
			self.waiting[to] = self.waiting.get(to, 0) + len(blob)
		self.wake.set()

	def pending(self, to):
		with self.lock:
			return self.waiting.get(to, 0)

	def take(self, key):
		"""The messages that arrived on a connection: key is (from, connection)."""
		with self.lock:
			queue = self.inbox.get(key)
			if not queue:
				return []
			found = list(queue)
			queue.clear()
			return found

	def connections(self):
		with self.lock:
			return list(self.inbox)

	def forget(self, key):
		with self.lock:
			self.inbox.pop(key, None)
			self.dropped.append(key)

	# -- on their own threads

	def head(self):
		return {"v": VERSION, "app": APP, "k": self.key, "room": self.keys.room, "me": self.address}

	def problem(self):
		"""The server says no (another key, an old file, full...): a line for the palette, or None."""
		return explain(self.refused)

	def talk(self):
		"""Take to the server what I have to say, as soon as I have it."""
		line = Line(self.host, self.secure, TIMEOUT)
		self.lines.append(line)
		pause = 0.5
		while True:
			with self.lock:
				leaving = self.leaving
				lastWords = leaving and (not self.outgoing or time.monotonic() > self.deadline)
				presence, self.presence = self.presence, None
				batch = []
				size = 0
				while self.outgoing and not lastWords and (not batch or size + len(self.outgoing[0][2]) <= self.limit):
					item = self.outgoing.popleft()
					batch.append(item)
					size += len(item[2])
			# my presence is renewed with whatever goes to the server, and by itself when nothing does
			renew = presence is None and self.announced and not lastWords
			if presence is None and not batch and not lastWords and not (renew and time.monotonic() - self.touched > BEAT):
				self.wake.wait(0.25)
				self.wake.clear()
				continue
			header = self.head()
			header["quiet"] = True
			header["p"] = -1 if (self.gone and lastWords) else (len(presence) if presence else 0)
			header["out"] = [[to, number, len(blob)] for to, number, blob in batch]
			if renew:
				header["hb"] = True  # still here, nothing new
			body = json.dumps(header, separators=(",", ":")).encode("ascii") + b"\n"
			if presence and header["p"] > 0:
				body += presence
			body += b"".join(blob for _, _, blob in batch)
			try:
				answer = json.loads(line.post(self.path, body).split(b"\n", 1)[0].decode("utf-8"))
				if not isinstance(answer, dict) or answer.get("ok") is not True:
					raise IOError("the server refused: %s" % (answer.get("why") if isinstance(answer, dict) else "?"))
				with self.lock:
					for to, _, blob in batch:
						self.waiting[to] = max(self.waiting.get(to, 0) - len(blob), 0)
					if isinstance(answer.get("post"), int) and answer["post"] > 0:
						self.limit = max(min(BATCH, answer["post"] // 2), 65536)
				self.requests += 1
				self.answered = time.monotonic()
				if presence is not None or renew:
					self.touched = self.answered
					self.announced = True
				self.error = None
				self.refused = None
				pause = 0.5
			except Exception as error:
				self.refused = error if isinstance(error, Refused) else None
				with self.lock:
					# nothing is lost: what did not go out goes first next time
					self.outgoing.extendleft(reversed(batch))
					if presence and self.presence is None:
						self.presence = presence
				self.error = str(error) or error.__class__.__name__
				if leaving and time.monotonic() > self.deadline:
					break
				self.wake.wait(pause)
				self.wake.clear()
				pause = min(pause * 2.0, 4.0)
				continue
			if lastWords:
				break
		line.close()

	def listen(self):
		"""Ask the server what there is for me; it answers when there is something, or after a while."""
		line = Line(self.host, self.secure, WAIT + TIMEOUT)
		self.lines.append(line)
		pause = 0.5
		while not self.leaving:
			with self.lock:
				header = self.head()
				header.update({"p": 0, "out": [], "ack": dict(self.heardUpTo), "max": 4 * 1024 * 1024, "wait": WAIT, "since": self.tick})
			try:
				self.taken(line.post(self.path, json.dumps(header, separators=(",", ":")).encode("ascii") + b"\n"))
				self.requests += 1
				self.answered = time.monotonic()
				self.error = None
				pause = 0.5
			except Exception as error:
				if self.leaving:
					break
				if isinstance(error, Refused):
					self.refused = error
				self.error = str(error) or error.__class__.__name__
				time.sleep(pause)
				pause = min(pause * 2.0, 4.0)
		line.close()

	def taken(self, data):
		"""Read an answer of the server to the listening thread."""
		cut = data.find(b"\n")
		if cut < 0:
			raise IOError("an answer without a head")
		head = json.loads(data[:cut].decode("utf-8"))
		if not isinstance(head, dict) or head.get("ok") is not True:
			raise IOError("the server refused: %s" % (head.get("why") if isinstance(head, dict) else "?"))
		offset = cut + 1
		with self.lock:
			self.tick = head["tick"] if isinstance(head.get("tick"), int) else -1
			present = set()
			for item in head.get("p") or []:
				address, length = str(item[0]), int(item[1])
				blob = data[offset:offset + length]
				offset += length
				present.add(address)
				if self.seen.get(address) == blob:
					self.alive.append(address)  # nothing new from them, and they are there
					continue
				self.seen[address] = blob
				packet = unseal(self.keys, b"p:" + address.encode("ascii", "replace"), blob)
				if packet is not None:
					self.news.append((packet, address))
			for address in list(self.seen):
				if address not in present:
					del self.seen[address]
					self.left.append(address)
			for item in head.get("in") or []:
				sender, number, length = str(item[0]), int(item[1]), int(item[2])
				blob = data[offset:offset + length]
				offset += length
				if number != self.heardUpTo.get(sender, 0) + 1:
					continue  # one I already have, or one ahead of its turn: asked for again
				label = ("m:%s:%s:%d" % (sender, self.address, number)).encode("ascii", "replace")
				message = unseal(self.keys, label, blob)
				self.heardUpTo[sender] = number
				if message is None or len(message) < CONN:
					continue  # not from somebody with the code
				key = (sender, message[:CONN].decode("ascii", "replace"))
				if key in self.dropped:
					continue
				self.inbox.setdefault(key, collections.deque()).append(message[CONN:])


# ---- what the rest of the plugin sees ------------------------------------------


class RelayChannel(object):
	"""In place of the UDP Channel: presence goes to the room and comes from it.
	Without a room (no session yet) it is silent: through a server nobody is around
	until somebody gives me a code."""

	def __init__(self):
		self.client = None
		self.port = 0
		self.discovery = True
		self.direct = []
		self.links = [("server", "")]
		self.joinedOn = ["server"]
		self.error = None
		self.sent = 0
		self.received = 0
		self.mine = None  # what my last packet said, apart from its number
		self.theirs = {}  # address -> the same of the others
		self.last = {}  # address -> their last packet, whole

	def isOpen(self):
		return True

	def open(self):
		pass

	def close(self):
		self.detach()

	def attach(self, client):
		self.client = client
		self.mine = None
		self.theirs = {}
		self.last = {}

	def detach(self, wait=2.5):
		client, self.client = self.client, None
		if client is not None:
			client.stop(wait)

	def refreshLinks(self, now=None):
		pass

	def send(self, data):
		if self.client is None:
			return 0
		self.sent += 1
		try:
			said = json.loads(data.decode("utf-8"))
			said.pop("n", None)
		except Exception:
			said = None
		if said is None or said != self.mine:
			self.mine = said
			self.client.setPresence(data)  # something changed: the others get it at once
		# the same as before but for its number: the thread that talks to the server renews my presence by itself
		return 1

	def receive(self, limit=200):
		result = []
		if self.client is None:
			return result
		for data, address in self.client.takePresence():
			message = parse(data)
			if message is None:
				continue
			self.received += 1
			result.append((message, address))
			self.last[address] = message
			shape = dict(message)
			shape.pop("n", None)
			if self.theirs.get(address) != shape:
				self.theirs[address] = shape
				self.client.active()  # somebody moved: more may follow
		for address in self.client.takeAlive():
			# they are there and have nothing new: so that they do not pass for gone
			last = self.last.get(address)
			if last is not None:
				still = dict(last)
				still["alive"] = True
				result.append((still, address))
		for address in self.client.takeLeft():
			# the server no longer has them: the same as a goodbye, which may not have made it
			last = self.last.pop(address, None)
			self.theirs.pop(address, None)
			if last is not None and not last["bye"]:
				bye = dict(last)
				bye["bye"] = True
				bye["n"] = last["n"] + 1
				result.append((bye, address))
		return result

	def isBlocked(self):
		return False

	def hasNetwork(self):
		return True

	def silent(self):
		return self.client is not None and self.client.silent()


class RelayLink(object):
	"""In place of a TCP Link (collab_wire): JSON messages to one person, in order."""

	def __init__(self, client, peer, connection=None):
		self.client = client
		self.peer = peer
		self.connection = connection or secrets.token_hex(CONN // 2)
		self.key = (peer, self.connection)
		self.address = (peer, 0)
		self.closed = False
		self.error = None
		self.heard = None
		self.sock = None

	def send(self, message):
		if self.closed:
			return
		self.client.send(self.peer, self.connection, json.dumps(message, separators=(",", ":"), ensure_ascii=True).encode("ascii"))
		if self.client.pending(self.peer) > MAX_OUTBOX:
			self.close(-4)

	def pending(self):
		return self.client.pending(self.peer)

	def flush(self):
		self.client.wake.set()

	def drain(self, seconds=0.5):
		"""Before hanging up on purpose: give what is waiting a moment to go out (a server is slower than a cable)."""
		end = time.monotonic() + max(seconds, 3.0)
		while not self.closed and self.client.pending(self.peer) > 0 and time.monotonic() < end:
			self.client.wake.set()
			time.sleep(0.02)

	def close(self, error=None):
		if not self.closed:
			try:
				self.client.send(self.peer, self.connection, CLOSE)  # the other side learns it, as with a cable
			except Exception:
				pass
			self.closed = True
			self.error = error
			self.client.forget(self.key)

	def pump(self, now=None):
		messages = []
		if self.closed:
			return messages
		if self.heard is None:
			self.heard = now
		for data in self.client.take(self.key):
			if data == CLOSE:
				self.closed = True  # the other side hung up
				self.client.forget(self.key)
				break
			self.heard = now
			try:
				message = json.loads(data.decode("utf-8"))
			except Exception:
				self.close(-3)
				break
			if isinstance(message, dict) and isinstance(message.get("t"), str):
				messages.append(message)
		return messages


class RelayListener(object):
	"""In place of the host's Listener: whoever writes to me on a connection I do not know is at the door."""

	port = 1  # a number is expected where a TCP port would be

	def __init__(self, client):
		self.client = client
		self.known = set()
		self.sock = client

	def accept(self):
		links = []
		if self.client is None:
			return links
		for key in self.client.connections():
			if key not in self.known:
				self.known.add(key)
				links.append(RelayLink(self.client, key[0], key[1]))
		return links

	def close(self):
		self.client = None
		self.sock = None
