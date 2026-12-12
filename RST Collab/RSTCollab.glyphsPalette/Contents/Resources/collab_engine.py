# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""RST Collab: the one engine behind every palette.

Each window has its own palette in the sidebar, but there is a single presence
on the network: this object. It ticks, reads the network, publishes my state,
draws the others in the edit view and tells the palettes when to refresh.
"""
from __future__ import division, print_function, unicode_literals

import errno
import hashlib
import os
import platform
import plistlib
import time
import traceback

import objc
from AppKit import NSAlert, NSApp, NSApplicationWillTerminateNotification, NSPasteboard, NSRunLoop, NSRunLoopCommonModes, NSSavePanel
from Foundation import NSFullUserName, NSNotificationCenter, NSObject, NSTimer, NSUserDefaults
from GlyphsApp import DRAWFOREGROUND, DRAWINACTIVE, Glyphs, UPDATEINTERFACE

import collab_font
import collab_glyphs
from collab_invite import InvitePanel
from collab_net import COLORS, MAX_NAME, PORT, Channel, parseAddress
from collab_relay import RelayChannel, RelayClient, RelayLink, RelayListener, cleanAddress, cleanCode, cleanKey, invitation, newCode, readInvitation, showCode, siteOf
from collab_session import Session, place
from collab_sync import PROTO, GuestSession, HostSession

TICK = 1.0 / 30.0  # seconds: how often the network is read and my cursor is looked at
SELECTION_REFRESH = 0.5  # edits made by scripts do not announce themselves: look anyway
BACKGROUND_LOOK = 0.2  # seconds between looks at my own state while Glyphs is not the app in front
BUBBLE_TIME = 8.0  # seconds a message stays next to the cursor of who wrote it
SCAN_EVERY = 4  # ticks between looks at the font for changes to send (7.5 times a second)
REST_GRACE = 15.0  # seconds after a session starts in which Glyphs is still settling the font it opened
NOTICE_TIME = 7.0  # seconds a notice ("Ana is editing n") stays in the palette
MESSAGES_KEPT = 80  # the palette shows five lines and scrolls through the rest
LOG_FOLDER = "~/Library/Logs/RST Collab"  # one file per launch of Glyphs, kept for a while: what gets exported as a report
LOG_KEPT = 14 * 86400.0  # seconds a log file is kept
LOG_PART = 6 * 1024 * 1024  # bytes after which a log starts over (the part before is kept, once)
SERVER_EXPIRE = 30.0  # seconds without news after which somebody is gone, through a server (it says who is there every ten at least)
GLIDE = 0.34  # through a server: the share of the way to where somebody's cursor is that its drawing covers at every tick
RENAME_GRACE = 6.0  # seconds after a glyph was renamed in which what Glyphs adjusts by itself (feature code, kerning) is taken as it comes
REJOIN_TIME = 300.0  # seconds a guest whose connection was lost keeps trying to get back in by itself
SEEK_TIME = 20.0  # seconds a code is tried before giving up: nobody shares with it
SAVED_LOOK = 3.0  # seconds between looks at when the host's file was last saved
SAVED_AGAIN = 60.0  # seconds after which a host says it again (a guest's clock stops while its Mac sleeps)

CHANGED = "RSTCollabChanged"  # notification: the palettes have something new to show

# Preferences (all optional). They can also be given as launch arguments: -<key> <value>
PREF = "com.resettype.Collab."
PREF_NAME = PREF + "name"  # the name the others see; default: the first name of the Mac account
PREF_PORT = PREF + "port"  # UDP port; everybody must use the same
PREF_PEERS = PREF + "peers"  # "192.168.1.20, 192.168.1.21:47474": addresses that get every packet directly
PREF_DISCOVERY = PREF + "discovery"  # NO = only talk to the addresses in peers
PREF_AUTOSTART = PREF + "autostart"  # YES = on as soon as Glyphs starts
PREF_LOG = PREF + "log"  # a file path: what happens gets written there (instead of the log of its own in ~/Library/Logs)
PREF_COLOR = PREF + "color"  # 0-9: the colour picked by hand; absent: the one that falls to me
PREF_ASKLOG = PREF + "asklog"  # NO = do not offer to export the log when a session ends
PREF_MODE = PREF + "mode"  # "local" (the same network; the default) or "server" (anywhere, through the relay)
PREF_SERVER = PREF + "server"  # the address of my server (relay.php on a website): there is none until one is set up or an invitation brings one
PREF_SERVERKEY = PREF + "serverkey"  # ... and its key: without it the server takes nobody
PREF_SETUPKEY = PREF + "setupkey"  # the key of the server file I saved and have not tried out yet (see collab_setup)
PREF_CODE = PREF + "code"  # tests: the code a host shares with, and the one autojoin enters
PREF_SNAPSHOT = PREF + "snapshot"  # a .png path: with log, a picture of the edit view every few seconds
PREF_AUTOHOST = PREF + "autohost"  # YES = host the font in front as soon as the plugin is on
PREF_AUTOJOIN = PREF + "autojoin"  # YES = join the first host that shows up
PREF_AUTOALLOW = PREF + "autoallow"  # YES = let everybody in without asking (only on a network you trust)
PREF_AUTOFOLLOW = PREF + "autofollow"  # tests: seconds; every so often, go where the first person of my session is (a click on them)
PREF_TESTTAB = PREF + "testtab"  # tests: with autofollow, what is done every time (see autoStep)
PREF_TESTPROP = PREF + "testprop"  # tests: "glyph property value": every 8 seconds that property of that glyph is set to the value, then emptied, and so on
PREF_TESTCUT = PREF + "testcut"  # tests: seconds after getting in at which a guest's connection is cut, once (as when the wifi goes)
PREF_TESTRENAME = PREF + "testrename"  # tests: "old new [seconds [seconds]]": that glyph gets the new name once, so long after the session is live (15 s), and its old name back so long after that (12 s)
PREF_TESTCHECK = PREF + "testcheck"  # tests: seconds after the session is live (one or several: "60 130") at which the font is summed up in the log, and a guest compares every glyph with the host again
PREF_TESTSAY = PREF + "testsay"  # tests: "seconds words…": that message is written once, so long after the session is live
PREF_TESTSETUP = PREF + "testsetup"  # tests: an address: a few seconds after the plugin is on, the server window opens with it and tries it out; with snapshot, pictures of the window (<snapshot>.setup0.png as it opens, .setup1.png with the answer)
PREF_TESTSAVE = PREF + "testsave"  # tests: seconds after starting to host at which the host saves its file, once
PREF_NOTIFY = PREF + "notify"  # NO = no notification from Glyphs when somebody writes a message
PREF_INVITE = PREF + "invite"  # NO = do not listen for hosts while the plugin is off, and never show the invitation

_shared = None


def shared():
	global _shared
	if _shared is None:
		_shared = CollabEngine.alloc().init()
	return _shared


def storedName():
	defaults = NSUserDefaults.standardUserDefaults()
	name = defaults.stringForKey_(PREF_NAME) or (NSFullUserName() or "").split(" ")[0]
	return cleanName(name) or "?"


def storedMode():
	return "server" if NSUserDefaults.standardUserDefaults().stringForKey_(PREF_MODE) == "server" else "local"


def storedServer():
	"""(address, key) of the server my sessions go through, or None: there is none of ours,
	everybody uses one of their own (or the one of whoever invited them)."""
	defaults = NSUserDefaults.standardUserDefaults()
	url, key = cleanAddress(defaults.stringForKey_(PREF_SERVER)), cleanKey(defaults.stringForKey_(PREF_SERVERKEY))
	return (url, key) if url and key else None


def storeServer(url, key):
	defaults = NSUserDefaults.standardUserDefaults()
	defaults.setObject_forKey_(url, PREF_SERVER)
	defaults.setObject_forKey_(key, PREF_SERVERKEY)
	defaults.removeObjectForKey_(PREF_SETUPKEY)
def pluginVersion():
	try:
		with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Info.plist"), "rb") as handle:
			return str(plistlib.load(handle).get("CFBundleShortVersionString") or "?")
	except Exception:
		return "?"


def cleanName(name):
	return " ".join(str(name or "").split())[:MAX_NAME]


class CollabEngine(NSObject):
	def init(self):
		self = objc.super(CollabEngine, self).init()
		if self is None:
			return None
		self.session = None
		self.channel = None
		self.timer = None
		self.logPath = None
		self.snapshotPath = None
		self.myName = storedName()
		self.myPlace = None
		self.myState = None
		self.lookTime = 0.0
		self.selection = ([], None)
		self.selectionLayer = None
		self.selectionTime = 0.0
		self.tabSaid = None  # (names, index) of the glyphs in my tab, as last looked at
		self.tabKey = None  # the glyph and layer I was in then
		self.tabTime = 0.0
		self.tabEvery = 1.0  # seconds between looks (longer when a look turns out slow: a very long text)
		self.textMaster = (None, None)  # the master of that text, while I am typing
		self.selectionDirty = True
		self.messages = []  # dicts: color (index), name, text
		self.bubbles = False
		self.draws = 0
		self.statTime = 0.0
		self.slowest = 0.0
		self.failure = None  # why it could not be turned on, for the palette
		self.autostartDone = False
		self.role = None  # None, "host" or "guest"
		self.sync = None  # the HostSession or GuestSession
		self.adapter = None  # the font of the session
		self.hostId = None  # as a guest: whose session
		self.savedStamp = False  # as a host: when my file was last saved (seconds since 1970; None: never; False: not looked at yet)
		self.savedTold = 0.0
		self.savedLooked = 0.0
		self.savedShown = None  # the line about it that the palette shows
		self.ticks = 0
		self.notice = ""
		self.noticeUntil = 0.0
		self.versionQuestion = None  # the dialog "X uses Glyphs N", while it is up
		self.shown = None  # what the palettes last saw of the session
		self.edits = 0
		self.auto = set()  # "host", "join", "allow": things done without a click (preferences)
		self.autoFollow = 0.0  # tests
		self.autoFollowTime = 0.0
		self.autoFollowCount = 0
		self.following = None  # id of the person I follow: I go wherever they go
		self.followSeen = None  # where they were when I last went there
		self.followMine = None  # where that left me: when I am somewhere else, I went there myself
		self.followTab = None  # the tab I was brought to: it is used again
		self.followAt = 0.0
		self.testProp = None
		self.testPropTime = 0.0
		self.questions = {}  # id of somebody asking to join -> the sheet that asks me
		self.restIndex = 0  # which of the parts that are not shared is looked at next
		self.restTold = set()  # the parts already explained in a sheet during this session
		self.sessionStart = 0.0
		self.activeAt = 0.0  # when Glyphs was last the app in front
		self.looks = 0
		self.woken = False
		self.scout = None  # a channel that only listens, while the plugin is off
		self.scoutTimer = None
		self.heardHosts = {}  # id -> dict(id, name, family, ip, port, app, seen): who shares a font, as heard by the scout
		self.declined = set()  # ids of hosts whose invitation I sent away
		self.invite = None  # the invitation panel
		self.hostName = None  # as a guest: the name of the host, in case its presence is not heard
		self.logOwn = False  # the log is the plugin's own file (and not one named in the preferences)
		self.logBytes = 0
		self.logPending = False  # there was a session since the log was last offered for export
		self.logDocument = None  # the document of that session: where the question is asked
		self.logTries = 0
		self.logQuestion = None
		self.quitting = False
		self.mode = "local"  # "local" or "server": how the people of a session reach each other
		self.relay = None  # through a server: my place in the room of the session
		self.roomCode = None  # ... and the code of that room
		self.roomServer = None  # ... and the (address, key) of the server it is on
		self.roomKept = False  # that server was kept as mine (a guest that had none)
		self.setup = None  # the window that walks through setting up a server
		self.seeking = None  # since when I am in a room waiting for its host to show up
		self.keepRoom = False  # the session ends only to start again at once: stay in the room
		self.testCutDone = False
		self.testSaveDone = False
		self.testRenameStep = 0
		self.testChecks = 0  # how many of the testcheck times are done; None: all of them
		self.testSaid = False
		self.testSetupStep = 0  # the steps of testsetup done so far
		self.testSetupAt = None
		self.rejoin = None  # the connection to my host was lost: dict(host, name, until, tried, document) while I try to get back in
		self.hostInfo = None  # as a guest: dict(id, name, family, ip, port, app) of the host, to come back to it
		self.undoneAt = {}  # part -> the times I put it back (three in a minute and I stop: something keeps changing it)
		self.reloadedAt = 0.0
		self.returnTo = None  # (glyph, master id, why) to go back to after the font came again from the host
		self.restArmed = False  # the tripwires on what is not shared are set
		self.restWires = []
		self.hostKeys = {}  # id of a host -> the key it gave me when it let me in (lets me back without asking)
		self.opening = False  # the received font is being opened right now
		self.copies = []  # the documents received from a host: once their session is over, nobody is in them with me
		return self

	# ---- on / off ---------------------------------------------------------

	@objc.python_method
	def isOn(self):
		return self.session is not None

	@objc.python_method
	def autostart(self):
		"""Called by the first palette: on from the start when the preference says so."""
		if self.autostartDone:
			return
		self.autostartDone = True
		if NSUserDefaults.standardUserDefaults().boolForKey_(PREF_AUTOSTART):
			self.performSelector_withObject_afterDelay_("turnOnLater:", None, 1.0)

	def turnOnLater_(self, sender):
		self.setOn(True)

	@objc.python_method
	def setOn(self, on):
		"""Returns True when the engine ended up in the state asked for."""
		try:
			if on and not self.isOn():
				self.turnOn()
			elif not on and self.isOn():
				self.turnOff()
		except Exception as error:
			print(traceback.format_exc())
			self.turnOff()
			if getattr(error, "errno", None) == errno.EADDRINUSE:
				self.failure = "The network port is in use by another app"
			else:
				self.failure = "Could not start: %s" % error
		self.changed()
		return self.isOn() == bool(on)

	@objc.python_method
	def turnOn(self):
		defaults = NSUserDefaults.standardUserDefaults()
		self.failure = None
		self.openLog()
		self.snapshotPath = defaults.stringForKey_(PREF_SNAPSHOT)
		self.auto = set(key for key, pref in (("host", PREF_AUTOHOST), ("join", PREF_AUTOJOIN), ("allow", PREF_AUTOALLOW)) if defaults.boolForKey_(pref))
		self.autoFollow = defaults.doubleForKey_(PREF_AUTOFOLLOW)  # tests
		parts = str(defaults.stringForKey_(PREF_TESTPROP) or "").split()
		self.testProp = tuple(parts) if len(parts) == 3 else None
		self.testPropTime = 0.0
		self.autoFollowTime = 0.0
		port = defaults.integerForKey_(PREF_PORT) or PORT
		discovery = defaults.objectForKey_(PREF_DISCOVERY) is None or defaults.boolForKey_(PREF_DISCOVERY)
		direct = []
		for text in str(defaults.stringForKey_(PREF_PEERS) or "").replace(";", ",").split(","):
			address = parseAddress(text, port)
			if address is not None:
				direct.append(address)

		self.closeScout()
		self.mode = storedMode()
		if self.mode == "server":
			channel = RelayChannel()  # silent until I am in a room: through a server nobody is just around
		else:
			channel = Channel(port=port, discovery=discovery, direct=direct)
		channel.open()
		self.channel = channel
		self.session = Session(channel)
		if self.mode == "server":
			self.session.expire = SERVER_EXPIRE
		if defaults.objectForKey_(PREF_COLOR) is not None:
			self.session.choose(int(defaults.integerForKey_(PREF_COLOR)))
		self.myPlace = None
		self.myState = None
		self.selectionDirty = True
		self.messages = []
		self.draws = 0
		self.statTime = time.monotonic()
		self.log("on: %s, name=%r id=%s port=%s discovery=%s direct=%s networks=%s multicast on %s" % (Glyphs.versionString, self.myName, self.session.id, port, discovery, direct, channel.links, channel.joinedOn))

		Glyphs.addCallback(self.drawForeground, DRAWFOREGROUND)
		Glyphs.addCallback(self.drawInactive, DRAWINACTIVE)
		Glyphs.addCallback(self.interfaceChanged, UPDATEINTERFACE)
		NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(self, "appWillTerminate:", NSApplicationWillTerminateNotification, None)
		self.timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(TICK, self, "tick:", None, True)
		self.timer.setTolerance_(TICK / 3.0)
		NSRunLoop.mainRunLoop().addTimer_forMode_(self.timer, NSRunLoopCommonModes)
		self.tick_(None)

	@objc.python_method
	def turnOff(self):
		"""Off: nothing keeps running and nothing stays drawn."""
		self.rejoin = None
		if self.timer is not None:
			self.timer.invalidate()
			self.timer = None
		wasOn = self.session is not None
		if wasOn:
			try:
				self.endSession(None)
				self.session.goodbye()
			except Exception:
				pass
		if self.channel is not None:
			self.channel.close()
		self.session = None
		self.channel = None
		self.messages = []
		if wasOn:
			NSNotificationCenter.defaultCenter().removeObserver_name_object_(self, NSApplicationWillTerminateNotification, None)
			for callback, hook in ((self.drawForeground, DRAWFOREGROUND), (self.drawInactive, DRAWINACTIVE), (self.interfaceChanged, UPDATEINTERFACE)):
				try:
					Glyphs.removeCallback(callback, hook)
				except Exception:
					print(traceback.format_exc())
			Glyphs.redraw()
			self.log("off")
			self.askAboutLog()

	def appWillTerminate_(self, notification):
		self.quitting = True
		self.turnOff()
		try:
			# leaving Glyphs with a session behind: the last moment to take the log along
			if self.logPending and self.mayAskAboutLog():
				alert = self.logAlert()
				self.logAnswered(alert, alert.runModal())
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def changed(self):
		NSNotificationCenter.defaultCenter().postNotificationName_object_(CHANGED, self)
		if self.invite is not None and self.invite.isOpen():
			self.invite.update()

	# ---- what the palette asks for ----------------------------------------

	@objc.python_method
	def setName(self, name):
		name = cleanName(name)
		if not name or name == self.myName:
			return
		self.myName = name
		NSUserDefaults.standardUserDefaults().setObject_forKey_(name, PREF_NAME)
		self.lookTime = 0.0  # tell the others now
		self.log("name: %r" % name)
		self.changed()

	@objc.python_method
	def chosenColor(self):
		"""The colour I picked by hand, or None."""
		defaults = NSUserDefaults.standardUserDefaults()
		if defaults.objectForKey_(PREF_COLOR) is None:
			return None
		index = int(defaults.integerForKey_(PREF_COLOR))
		return index if 0 <= index < COLORS else None

	@objc.python_method
	def setColor(self, index):
		"""Pick my colour (None: the one that falls to me). The others see it at once."""
		defaults = NSUserDefaults.standardUserDefaults()
		if index is None or not 0 <= index < COLORS:
			index = None
			defaults.removeObjectForKey_(PREF_COLOR)
		else:
			defaults.setInteger_forKey_(index, PREF_COLOR)
		if self.session is not None:
			self.session.choose(index)
			self.lookTime = 0.0
			Glyphs.redraw()
		self.log("colour: %s" % index)
		self.changed()

	@objc.python_method
	def say(self, text):
		"""A message to everybody who is on. True when it went out."""
		if self.session is None:
			return False
		now = time.monotonic()
		if not self.session.say(text, now):
			return False
		self.addMessage(self.session.color, self.myName, self.session.said[1])
		self.lookTime = 0.0
		self.log("said: %r" % self.session.said[1])
		self.changed()
		return True

	@objc.python_method
	def notify(self, title, text):
		"""A notification of Glyphs' own: what somebody writes is seen even with the palette out of sight."""
		defaults = NSUserDefaults.standardUserDefaults()
		if defaults.objectForKey_(PREF_NOTIFY) is not None and not defaults.boolForKey_(PREF_NOTIFY):
			return
		try:
			Glyphs.showNotification(title, text)
			self.log("notification shown: %s" % title)
		except Exception:
			self.log("error: no notification: " + traceback.format_exc())

	@objc.python_method
	def addMessage(self, color, name, text):
		self.messages.append({"color": color, "name": name, "text": text})
		del self.messages[:-MESSAGES_KEPT]

	@objc.python_method
	def pick(self, key):
		"""A click on somebody in the list: go where they are."""
		if self.session is None:
			return
		peer = self.session.peers.get(key)
		if peer is None:
			return
		self.goToPeer(peer, None)

	@objc.python_method
	def goToPeer(self, peer, reuse):
		try:
			done = collab_glyphs.goTo(peer, self.inMySession(peer) and self.lookingAtShared(), reuse)
			self.log("went to %s (%s): %s" % (peer.name, describe(peer.state), collab_glyphs.outcome))
			if done and peer.pos is not None and collab_glyphs.outcome != "already there":
				# a new tab needs a moment to lay itself out before it can be scrolled
				self.performSelector_withObject_afterDelay_("centreOn:", peer.id, 0.35)
			return done
		except Exception:
			self.log("going to %s failed: %s" % (peer.name, traceback.format_exc()))
			print(traceback.format_exc())
			return False

	@objc.python_method
	def autoStep(self, text, count):
		"""Tests (autofollow, testtab): what a person would do with the mouse, every few seconds.
		no text: a click on the first person of the list. "/a/b": a tab of my own, then that click, and so on.
		"/a/b|/c/d": only tabs of my own, one text after the other. "follow": the Follow button of the first
		person, once. "follow|/a/b": and, the fifth time, a tab of my own (which ends the following)."""
		first = next((row["key"] for row in self.rows() if row["key"]), None)
		font = Glyphs.font
		own = None
		if text.startswith("follow"):
			if count == 1 and first is not None:
				self.follow(first)
			elif count == 5 and "|" in text:
				own = text.split("|")[1]
		elif "|" in text:
			texts = text.split("|")
			own = texts[count % len(texts)]
		elif text and count % 2:
			own = text
		elif first is not None:
			self.pick(first)
		if own and font is not None:
			tab = font.newTab(own)  # somewhere else
			tab.textCursor = 0
			self.log("test: a tab of my own, %s" % own)

	# ---- following somebody -----------------------------------------------

	@objc.python_method
	def follow(self, key):
		"""The Follow button of somebody: I go wherever they go, until I go somewhere myself or press it again."""
		if self.following == key:
			self.stopFollowing(None)
			return
		peer = self.session.peers.get(key) if self.session is not None else None
		if peer is None:
			return
		self.following = key
		self.followSeen = None
		self.followMine = None
		self.followTab = None
		self.log("following %s" % peer.name)
		self.changed()

	@objc.python_method
	def stopFollowing(self, why):
		if self.following is None:
			return
		self.log("no longer following (%s)" % (why or "the button"))
		self.following = None
		self.followTab = None
		if why:
			self.tell(why)
		self.changed()

	@objc.python_method
	def followStep(self, now):
		"""Called at every look while I follow somebody: go where they went; stop when I went somewhere myself."""
		peer = self.session.peers.get(self.following) if self.session is not None else None
		if peer is None:
			self.stopFollowing("No longer following: they left")
			return
		myFont = self.myPlace[1] if self.myPlace else None
		if not ((peer.font is not None and peer.font == myFont) or (self.inMySession(peer) and self.lookingAtShared())):
			self.stopFollowing("No longer following %s: not in the same font" % peer.name)
			return
		seen = (peer.where, peer.glyph, peer.lid, peer.mid, tuple(peer.tab or ()), peer.ti)
		state = self.myState or {}
		mine = (state.get("where"), state.get("glyph"), state.get("lid"))
		if seen != self.followSeen:
			if now - self.followAt < 0.3:
				return  # somebody typing: not at every key
			if self.followSeen is not None and self.followMine is not None and mine != self.followMine:
				self.stopFollowing("No longer following %s" % peer.name)  # I had already gone somewhere myself
				return
			self.followSeen = seen
			self.followAt = now
			self.followMine = None
			if peer.where in ("edit", "font"):
				self.goToPeer(peer, self.followTab)
				font = Glyphs.font
				self.followTab = font.currentTab if font is not None else None
		elif self.followMine is None:
			if now - self.followAt > 0.7:
				self.followMine = mine  # where following left me
		elif mine != self.followMine:
			self.stopFollowing("No longer following %s" % peer.name)

	def centreOn_(self, key):
		try:
			peer = self.session.peers.get(key) if self.session is not None else None
			if peer is not None:
				collab_glyphs.centreOn(peer)
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def rows(self):
		"""The other people, for the list: [dict(color, dim, name, detail, key)]."""
		if self.session is None:
			return []
		myFont = self.myPlace[1] if self.myPlace else None
		asking = dict((client.id, client.name) for client in self.sync.asking()) if self.role == "host" else {}
		guests = set(client.id for client in self.sync.guests()) if self.role == "host" else set()
		result = []
		for peer in firstTheHost(self.session.sortedPeers(), self.hostId if self.role == "guest" else None):
			sameFont =(peer.font is not None and peer.font == myFont) or (self.inMySession(peer) and self.lookingAtShared())
			button = None
			joinable = peer.hosting is not None and (self.role is None or (self.role == "host" and not self.sync.guests() and not asking))
			if peer.id in asking:
				button = ("Allow", ("allow", peer.id), True)
			elif joinable:
				button = ("Join", ("join", peer.id), True)
			detail = whereText(peer, sameFont)
			second = None
			if peer.id in asking:
				detail = ""
				second = "wants to join"
			elif joinable:
				detail = ""
				second = "shares “%s”" % peer.hosting[2]
			reachable = sameFont and bool(peer.glyph or (peer.where == "edit" and peer.tab) or peer.where == "font")
			if button is None and (reachable or self.following == peer.id) and second is None:
				# go wherever they go, until I go somewhere myself or press it again
				button = ("Following", ("follow", peer.id), True) if self.following == peer.id else ("Follow", ("follow", peer.id), False)
			badge = None
			if second is not None:
				badge = None  # the second line says it
			elif peer.hosting is not None:
				badge = "HOST"
			elif peer.id in guests or getattr(peer, "in") is not None:
				badge = "GUEST"
			result.append({
				"color": peer.color,
				"dim": not sameFont and button is None,
				"name": peer.name,
				"detail": detail,
				"key": peer.id if reachable else None,
				"button": button,
				"badge": badge,
				"second": second,
			})
			asking.pop(peer.id, None)
		for ident, name in asking.items():
			# somebody asking whose presence has not been heard (yet)
			result.append({"color": 7, "dim": False, "name": name, "detail": "", "key": None, "button": ("Allow", ("allow", ident), True), "badge": None, "second": "wants to join"})
		return result

	@objc.python_method
	def card(self):
		"""What I am right now, for the panel under my name:
		dict(kind, badge, title, sub, button, progress) or None. kind: offer, host, guest, joining."""
		if self.session is None:
			return None
		if self.role == "host":
			names = [client.name for client in self.sync.guests()]
			silent = [client.name for client in self.sync.quiet()]
			if silent:
				sub = "%s not answering…" % ", ".join(silent)
			else:
				sub = "With %s" % ", ".join(names) if names else "No guests yet"
			card = {"kind": "host", "badge": "HOST", "title": self.adapter.family(), "sub": sub, "rule": self.savedLine() or "Only you save the file", "button": ("Stop", ("stop",), False)}
			if self.roomCode:
				card["code"] = showCode(self.roomCode)  # shown; "Copy" takes the whole invitation, which is what the others paste
			return card
		if self.role == "guest":
			name = self.who(self.hostId)[0]
			state = self.sync.state
			if state == "connecting":
				return {"kind": "joining", "title": "Joining %s" % name, "sub": "Looking…", "button": ("Cancel", ("stop",), False)}
			if state == "asked":
				return {"kind": "joining", "title": "Joining %s" % name, "sub": "Waiting for OK…", "button": ("Cancel", ("stop",), False)}
			if state in ("receiving", "opening"):
				return {"kind": "joining", "title": "Joining %s" % name, "sub": "Receiving %d%%" % int(self.sync.progress() * 100), "button": ("Cancel", ("stop",), False), "progress": self.sync.progress()}
			sub = "%s is not answering…" % name if self.sync.quiet(time.monotonic()) else "Host: %s" % name
			return {"kind": "guest", "badge": "GUEST", "title": self.sync.family or "Font", "sub": sub, "rule": self.savedLine() or "Only %s saves the file" % name, "button": ("Leave", ("stop",), False)}
		font = Glyphs.font
		if self.rejoin is not None:
			return {"kind": "joining", "title": "Reconnecting to %s" % self.rejoin["name"], "sub": "Waiting for the connection…", "button": ("Cancel", ("stop",), False)}
		if self.mode == "server":
			if self.seeking is not None:
				return {"kind": "joining", "title": "Joining with an invitation", "sub": "Looking for the session…", "button": ("Cancel", ("stop",), False)}
			# two ways in: share the font in front and get an invitation to send, or paste somebody's
			server = storedServer()
			if server is None:
				# nobody set a server up on this Mac and no invitation brought one: hosting starts there
				return {"kind": "offer", "button": ("Set up a server…", ("setup",), False), "rule": "Once, to host. To join, paste an invitation", "enter": True}
			button = ("Share “%s”" % (font.familyName or "this font"), ("host",), False) if font is not None else None
			return {"kind": "offer", "button": button, "rule": "You host, on %s" % siteOf(server[0]), "enter": True}
		if font is None:
			return None
		# somebody is around and nobody shares anything yet: this is the button to look at
		waiting = bool(self.session.peers) and not any(peer.hosting for peer in self.session.peers.values())
		return {"kind": "offer", "button": ("Share “%s”" % (font.familyName or "this font"), ("host",), waiting), "rule": "You become the host"}

	@objc.python_method
	def savedLine(self):
		"""'Last saved: 5 minutes ago': when the host's file, the one that keeps everybody's work, was last saved.
		None when it is not known (a host with an earlier version of the plugin does not say)."""
		if self.role == "host":
			if self.savedStamp is False:
				return None  # not looked at yet
			return savedText(None if self.savedStamp is None else time.time() - self.savedStamp)
		saved = getattr(self.sync, "saved", None) if self.role == "guest" else None
		if saved is None:
			return None
		return savedText(None if saved[0] == "never" else time.monotonic() - saved[1])

	@objc.python_method
	def lookAtSaved(self, now):
		"""A host tells its guests when its file was last saved; everybody keeps the line in the palette up to date."""
		if now - self.savedLooked < SAVED_LOOK:
			return
		self.savedLooked = now
		if self.role == "host":
			stamp = self.adapter.savedStamp()
			if stamp != self.savedStamp or now - self.savedTold > SAVED_AGAIN:
				if stamp != self.savedStamp and self.savedStamp is not False:
					self.log("the file was saved")
				self.savedStamp = stamp
				self.savedTold = now
				self.sync.tellSaved(None if stamp is None else max(0.0, time.time() - stamp), now)
		line = self.savedLine()
		if line != self.savedShown:
			self.savedShown = line
			self.changed()

	@objc.python_method
	def status(self):
		"""(a quiet line under the list or '', tooltip or None)"""
		if self.session is None:
			return self.failure or "", None
		if self.notice:
			return self.notice, None
		if self.mode == "server":
			if self.relay is not None:
				problem = self.relay.problem()  # the server said no: another key, an old file, full
				if problem:
					return problem, self.relay.error
				if self.relay.silent():
					return "The server is not answering…", self.relay.error
			return "", None
		if not self.channel.hasNetwork():
			return "No network", None
		if self.channel.isBlocked():
			return "No access to the local network", "System Settings > Privacy & Security > Local Network: allow Glyphs."
		if not self.session.peers and self.role is None:
			return "No one else yet", None
		return "", None

	@objc.python_method
	def myColor(self):
		return self.session.color if self.session is not None else None

	# ---- one file, several people -----------------------------------------

	@objc.python_method
	def who(self, ident):
		"""(name, colour index) of somebody by id."""
		if self.session is not None:
			if ident == self.session.id:
				return self.myName, self.session.color
			peer = self.session.peers.get(ident)
			if peer is not None:
				return peer.name, peer.color
		if self.role == "host":
			client = self.sync.client(ident)
			if client is not None:
				return client.name, 7
		if self.role == "guest" and ident == self.hostId:
			return self.sync.hostName or self.hostName or "the host", 7
		return "Somebody", 7

	@objc.python_method
	def tell(self, text):
		"""A line in the palette that goes away by itself."""
		self.notice = text or ""
		self.noticeUntil = time.monotonic() + NOTICE_TIME
		if text:
			self.log("notice: %s" % text)
		self.changed()

	@objc.python_method
	def setMode(self, mode):
		"""Local network or server. Not in the middle of a session."""
		mode = "server" if mode == "server" else "local"
		if mode == storedMode() and (self.session is None or mode == self.mode):
			return
		if self.role is not None or self.relay is not None:
			self.tell("Leave the session first")
			return
		NSUserDefaults.standardUserDefaults().setObject_forKey_(mode, PREF_MODE)
		self.log("mode: %s" % mode)
		if self.session is not None:
			self.turnOff()
			self.setOn(True)
		self.changed()

	@objc.python_method
	def enterRoom(self, code, server=None):
		"""Through a server: go to the room this code opens, on my server or on the one an invitation names."""
		self.leaveRoom(0.5)
		server = server or storedServer()
		if server is None:
			raise IOError("no server is set up")
		url, key = server
		self.relay = RelayClient(url, key, code, self.session.id)
		self.roomCode = code
		self.roomServer = (url, key)
		self.roomKept = False
		self.channel.attach(self.relay)
		self.relay.start()
		self.lookTime = 0.0
		self.log("in a room on %s as %s" % (siteOf(url), self.relay.address))

	@objc.python_method
	def openSetup(self, text=None):
		"""The window that walks through putting the server file on a website (or takes somebody's server, pasted)."""
		try:
			if self.setup is None:
				from collab_setup import ServerPanel
				self.setup = ServerPanel.alloc().initWithEngine_(self)
			self.setup.show(text)
		except Exception:
			print(traceback.format_exc())
			self.tell("Could not open the server window")

	@objc.python_method
	def serverChanged(self):
		"""From the setup window: there is a server now (or another one)."""
		server = storedServer()
		self.log("server: %s" % (siteOf(server[0]) if server else "none"))
		self.changed()

	@objc.python_method
	def leaveRoom(self, wait=2.5):
		if self.relay is None:
			return
		try:
			self.session.goodbye()
		except Exception:
			pass
		self.channel.detach(wait)
		self.relay = None
		self.roomCode = None
		self.roomServer = None
		self.seeking = None
		if self.session is not None:
			self.session.peers = {}
		self.log("left the room")
		Glyphs.redraw()
		self.changed()

	@objc.python_method
	def joinCode(self, text):
		"""Through a server: enter the session of the invitation somebody pasted (the server and the
		session in one line), or of a code alone, which is for the server I already have."""
		if self.session is None or self.role is not None or self.mode != "server":
			return False
		self.rejoin = None
		said = readInvitation(text)
		mine = storedServer()
		if said is None:
			self.tell("That is not an invitation: paste the whole line the host sent")
			return False
		if said["code"] is None:
			if said["key"]:
				self.openSetup(text)  # a server and no session: somebody passed theirs on, to be used as mine
			else:
				self.tell("That is an address, not an invitation: ask the host to copy it again")
			return False
		server = (said["url"], said["key"]) if said["url"] else mine
		if server is None:
			self.tell("Paste the whole invitation, not only the code")
			return False
		code = said["code"]
		try:
			self.enterRoom(code, server)
		except Exception as error:
			print(traceback.format_exc())
			self.tell("Could not reach the server: %s" % error)
			return False
		self.seeking = time.monotonic()
		self.log("looking for the session of a code")
		self.tell("")
		return True
	@objc.python_method
	def hostFont(self):
		"""Share the font in front: the others can join and edit it; only I save it."""
		if self.session is None or self.role is not None:
			return False
		font = Glyphs.font
		if font is None:
			return False
		try:
			self.adapter = collab_font.FontAdapter(font)
			listener = None
			if self.mode == "server":
				if storedServer() is None:
					self.adapter = None
					self.openSetup()  # hosting needs a server, and there is none yet
					return False
				self.enterRoom(cleanCode(NSUserDefaults.standardUserDefaults().stringForKey_(PREF_CODE)) or newCode())
				listener = RelayListener(self.relay)
			self.sync = HostSession(self.session.id, self.myName, self.adapter, collab_font.appVersion(), listener)
			self.sync.apps = collab_font.sharable()
		except Exception as error:
			print(traceback.format_exc())
			self.adapter = None
			self.sync = None
			self.leaveRoom(0.5)
			self.tell("Could not host: %s" % error)
			return False
		self.role = "host"
		self.savedStamp = False
		self.savedTold = self.savedLooked = 0.0
		self.logPending = True
		self.shown = None
		self.lookTime = 0.0
		self.sessionStart = time.monotonic()
		self.restTold = set()
		self.restArmed = False
		if self.logPath:
			self.sync.trace = self.log
		self.log("hosting %r on port %s, Glyphs %s" % (self.adapter.family(), self.sync.port, self.sync.app))
		if self.logPath and NSUserDefaults.standardUserDefaults().boolForKey_("com.resettype.Collab.selftest") and font.filepath:
			try:
				self.log("selftest: %s" % collab_font.selfTest(font.filepath))
			except Exception:
				self.log("selftest error: " + traceback.format_exc())
		self.tell("")
		return True

	@objc.python_method
	def join(self, ident):
		"""Ask the host with this id to let me into their font."""
		if self.session is None or self.role is not None:
			return False
		peer = self.session.peers.get(ident)
		if peer is None or peer.hosting is None:
			return False
		port, app, family = peer.hosting
		return self.joinAt({"id": ident, "name": peer.name, "family": family, "ip": peer.host, "port": port, "app": app})

	@objc.python_method
	def joinAt(self, host):
		"""Ask a host known by its address: dict(id, name, family, ip, port, app)."""
		if self.session is None or self.role is not None:
			return False
		if host["app"] not in collab_font.sharable():
			self.otherVersion(host["name"], host["app"])
			return False
		try:
			link = RelayLink(self.relay, host["ip"]) if self.mode == "server" and self.relay is not None else None
			self.sync = GuestSession(self.session.id, self.myName, collab_font.appVersion(), host["ip"], host["port"], time.monotonic(), self.hostKeys.get(host["id"]), link)
		except Exception as error:
			self.sync = None
			self.tell("Could not reach %s: %s" % (host["name"], error))
			return False
		self.role = "guest"
		self.savedLooked = 0.0
		self.logPending = True
		self.shown = None
		self.hostId = host["id"]
		self.hostName = host["name"]
		self.hostInfo = dict(host)
		if self.logPath:
			self.sync.trace = self.log
		self.adapter = None
		self.log("asking %s (%s:%s) for %r" % (host["name"], host["ip"], host["port"], host["family"]))
		self.tell("")
		return True

	# ---- the invitation ---------------------------------------------------

	@objc.python_method
	def wake(self):
		"""Called once when Glyphs loads the plugin: from then on, a host on the network is noticed
		even while the plugin is off and no document is open, and an invitation to join is shown."""
		if self.woken:
			return
		self.woken = True
		defaults = NSUserDefaults.standardUserDefaults()
		self.openLog()
		self.log("plugin loaded: RST Collab %s (protocol %s), Glyphs %s (%s), macOS %s" % (pluginVersion(), PROTO, Glyphs.versionString, Glyphs.buildNumber, platform.mac_ver()[0]))
		if defaults.objectForKey_(PREF_INVITE) is not None and not defaults.boolForKey_(PREF_INVITE):
			return
		self.scoutTimer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(1.0, self, "scoutTick:", None, True)
		self.scoutTimer.setTolerance_(0.3)
		NSRunLoop.mainRunLoop().addTimer_forMode_(self.scoutTimer, NSRunLoopCommonModes)

	@objc.python_method
	def openScout(self):
		if self.scout is not None or self.session is not None or storedMode() == "server":
			return  # through a server there is nobody to overhear: one enters with a code
		defaults = NSUserDefaults.standardUserDefaults()
		try:
			scout = Channel(port=defaults.integerForKey_(PREF_PORT) or PORT)
			scout.open()
			self.scout = scout
		except Exception:
			self.scout = None  # the port is taken, or there is no network: try again at the next tick

	@objc.python_method
	def closeScout(self):
		if self.scout is not None:
			self.scout.close()
			self.scout = None

	def scoutTick_(self, timer):
		try:
			now = time.monotonic()
			if self.session is None:
				self.openScout()
				if self.scout is not None:
					for message, ip in self.scout.receive():
						if message["hosting"] is not None and not message["bye"]:
							port, app, family = message["hosting"]
							self.heardHosts[message["id"]] = {"id": message["id"], "name": message["name"], "family": family, "ip": ip, "port": port, "app": app, "seen": now}
						else:
							self.heardHosts.pop(message["id"], None)
			else:
				self.closeScout()
				self.heardHosts = {}
				for peer in self.session.peers.values():
					if peer.hosting is not None:
						port, app, family = peer.hosting
						self.heardHosts[peer.id] = {"id": peer.id, "name": peer.name, "family": family, "ip": peer.host, "port": port, "app": app, "seen": now}
			for ident in [ident for ident, host in self.heardHosts.items() if now - host["seen"] > 5.0]:
				del self.heardHosts[ident]
			self.considerInvite()
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def considerInvite(self):
		"""Somebody shares a font and I am in no session: offer to join, once per host."""
		if self.invite is not None and self.invite.isOpen():
			if self.invite.mode == "invite" and (self.role is not None or self.invite.host["id"] not in self.heardHosts):
				self.invite.close()  # they stopped sharing before I answered, or I got into a session another way
			return
		if self.role is not None or (self.session is not None and self.mode == "server"):
			return  # through a server one enters with a code: nothing to be invited to
		mine = collab_font.appVersion()
		for host in sorted(self.heardHosts.values(), key=lambda host: host["name"].lower()):
			if host["id"] in self.declined or host["app"] not in collab_font.sharable():
				continue
			if self.invite is None:
				self.invite = InvitePanel.alloc().initWithEngine_(self)
			self.declined.add(host["id"])  # asked once: after that, the palette has the Join button
			self.invite.show(host)
			self.log("invitation: %s shares %r" % (host["name"], host["family"]))
			return

	@objc.python_method
	def acceptInvite(self, host):
		"""Join from the invitation: turn the plugin on if it is off, then ask the host."""
		if host is None:
			return
		if self.session is None and not self.setOn(True):
			return
		if self.role == "host" and not self.sync.guests():
			self.endSession(None)
		if not self.joinAt(host):
			self.changed()

	@objc.python_method
	def declineInvite(self, host):
		if host is not None:
			self.declined.add(host["id"])

	@objc.python_method
	def allow(self, ident):
		if self.role != "host":
			return False
		self.closeQuestion(ident)
		try:
			done = self.sync.allow(ident)
		except Exception as error:
			print(traceback.format_exc())
			self.tell("Could not send the font: %s" % error)
			return False
		if done:
			self.fontWritten()
		self.changed()
		return done

	@objc.python_method
	def fontWritten(self):
		"""Writing the font out for a guest makes Glyphs tidy it (Glyphs 4 adds the family name to
		the properties): that is not me changing Font Info, and nothing to tell anybody about."""
		if self.restArmed and self.adapter is not None:
			try:
				for part in collab_font.REST_PARTS:
					self.adapter.keep(part)
				self.adapter.arm()
			except Exception:
				print(traceback.format_exc())

	@objc.python_method
	def askHost(self, ident, name):
		"""Somebody wants in: ask me, the host, in a sheet over the font I share."""
		if self.adapter is None or ident in self.questions:
			return
		try:
			window = None
			for controller in self.adapter.document.windowControllers():
				window = controller.window()
				break
			if window is None or window.attachedSheet() is not None:
				return  # the row in the palette still has its Allow button
			alert = NSAlert.alloc().init()
			alert.setMessageText_("%s wants to join “%s”" % (name, self.adapter.family()))
			alert.setInformativeText_("%s will receive this font and be able to edit it with you. Only you save it." % name)
			alert.addButtonWithTitle_("Allow")
			alert.addButtonWithTitle_("Not Now")
			self.questions[ident] = alert

			def answered(code, ident=ident):
				alert = self.questions.pop(ident, None)
				if alert is None or self.role != "host":
					return
				if code == 1000:  # the first button
					self.allow(ident)
				else:
					self.sync.deny(ident)
					self.changed()

			alert.beginSheetModalForWindow_completionHandler_(window, answered)
			NSApp.requestUserAttention_(10)  # a bounce in the Dock if Glyphs is behind
		except Exception:
			print(traceback.format_exc())
			self.questions.pop(ident, None)

	@objc.python_method
	def closeQuestion(self, ident):
		"""Take the sheet about somebody away (they were let in from the palette, or gave up)."""
		alert = self.questions.pop(ident, None)
		if alert is None:
			return
		try:
			sheet = alert.window()
			parent = sheet.sheetParent()
			if parent is not None:
				parent.endSheet_(sheet)
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def endSession(self, notice=""):
		"""Stop hosting, or leave the session I am in. A guest keeps the copy open.
		notice None: say nothing (the whole plugin is being turned off)."""
		if self.role is None:
			return
		try:
			if self.role == "host":
				self.sync.end()
			else:
				self.sync.leave()
		except Exception:
			print(traceback.format_exc())
		for ident in list(self.questions):
			self.closeQuestion(ident)
		self.returnTo = None
		self.log("session over (%s)%s" % (self.role, ": %s" % notice if notice else ""))
		if getattr(self.sync, "trouble", None):
			self.log("trouble: %s" % self.sync.trouble)
		if self.adapter is not None:
			self.logDocument = self.adapter.document
		self.role = None
		self.sync = None
		self.adapter = None
		self.hostId = None
		self.following = None
		self.followTab = None
		self.shown = None
		self.lookTime = 0.0
		if not self.keepRoom:
			self.leaveRoom()  # through a server: the room was for this session
		if notice is not None:
			Glyphs.redraw()
			self.tell(notice)
			self.askAboutLog()

	@objc.python_method
	def act(self, key):
		"""A button of the palette: ("host",), ("stop",), ("join", id), ("allow", id)."""
		try:
			if key[0] in ("host", "stop", "join", "mode", "setup"):
				self.rejoin = None  # I decide myself from here on
			if key[0] == "host":
				self.hostFont()
			elif key[0] == "stop":
				if self.role is None and self.relay is not None:
					self.leaveRoom()  # gave up waiting for the host of a code
				else:
					self.endSession("")
			elif key[0] == "mode":
				self.setMode(key[1])
			elif key[0] == "follow":
				self.follow(key[1])
			elif key[0] == "copycode":
				if self.roomCode and self.roomServer:
					board = NSPasteboard.generalPasteboard()
					board.clearContents()
					board.setString_forType_(invitation(self.roomServer[0], self.roomServer[1], self.roomCode), "public.utf8-plain-text")
					self.tell("Invitation copied: send it to your guests")
			elif key[0] == "setup":
				self.openSetup()
			elif key[0] == "join":
				peer = self.session.peers.get(key[1]) if self.session is not None else None
				if peer is None or peer.hosting is None:
					self.tell("They are not sharing any more")
				elif peer.hosting[1] not in collab_font.sharable():
					self.otherVersion(peer.name, peer.hosting[1])
				else:
					if self.role == "host" and not self.sync.guests():
						self.endSession(None)  # I was hosting my own copy with nobody in it: theirs it is
					self.join(key[1])
			elif key[0] == "show":
				self.showShared()
			elif key[0] == "allow":
				self.allow(key[1])
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def sessionSignature(self):
		silent = (self.relay.silent(), self.relay.problem()) if self.relay is not None else None  # through a server: it stopped answering, or says no
		if self.role == "host":
			return ("host", len(self.sync.guests()), tuple(client.id for client in self.sync.asking()), tuple(client.id for client in self.sync.quiet()), silent)
		if self.role == "guest":
			return ("guest", self.sync.state, int(self.sync.progress() * 20), self.sync.quiet(time.monotonic()), silent)
		font = Glyphs.font
		return (None, str(font.familyName) if font is not None else None, self.mode, self.seeking is not None, silent, self.rejoin is not None, storedServer())

	@objc.python_method
	def decorate(self, state):
		"""Add to my presence what the others need to know about the session."""
		if self.role == "host":
			state["hosting"] = [self.sync.port, self.sync.app, self.adapter.family()]
			if self.lookingAtShared():
				state["here"] = True
		elif self.role == "guest" and self.sync.state == "live" and self.lookingAtShared():
			state["in"] = self.hostId
		return state

	@objc.python_method
	def lookingAtShared(self):
		"""Is the font in front the shared one (and not another window of mine)?"""
		if self.adapter is None:
			return False
		font = Glyphs.font
		return font is not None and font == self.adapter.font

	@objc.python_method
	def peersFor(self, layer):
		"""The people to draw in this layer. While I am in a session, the shared font shows
		who is in it and nobody else; my other windows show only the people who are not.
		(Otherwise a cursor in my own copy of the font would look as if that copy were shared.)"""
		peers = list(self.session.peers.values())
		glyph = layer.parent
		if glyph is not None and self.leftOver(glyph.parent):
			return []
		if self.role is None or self.adapter is None:
			return peers
		shared = glyph is not None and glyph.parent == self.adapter.font
		return [peer for peer in peers if self.inMySession(peer) == shared]

	@objc.python_method
	def inMySession(self, peer, state=None):
		"""Is this person looking at the font I share or am a guest of, right now?"""
		if self.role is None:
			return False
		state = peer.state if state is None else state
		host = self.session.id if self.role == "host" else self.hostId
		return (peer.id == host and state.get("here") is True) or state.get("in") == host

	@objc.python_method
	def leftOver(self, font):
		"""Is this font the copy I received in a session that is over? Then it is nobody's but mine:
		it has the name of the host's font, but the people in that font are not in this copy."""
		if font is None or not self.copies:
			return False
		if self.role == "guest" and self.adapter is not None and self.adapter.font == font:
			return False
		try:
			return any(font.parent == document for document in self.copies)
		except Exception:
			return False

	@objc.python_method
	def sharedLayer(self, layer):
		"""Is this layer part of the shared font?"""
		if self.role is None or self.adapter is None:
			return False
		glyph = layer.parent
		return glyph is not None and glyph.parent == self.adapter.font

	@objc.python_method
	def showShared(self):
		"""Bring the shared font to the front."""
		if self.adapter is None:
			return
		for controller in self.adapter.document.windowControllers():
			controller.window().makeKeyAndOrderFront_(None)
			break

	@objc.python_method
	def tickSession(self, now):
		"""Keep the session going: network every tick, a look at the font a few times a second."""
		self.ticks += 1
		scan = self.ticks % SCAN_EVERY == 0
		sync = self.sync
		if self.role == "host":
			if not self.adapter.alive():
				self.endSession("Hosting stopped: the font was closed")
				return
			sync.tick(now, scan, scan and self.adapter.pressing())
			save = NSUserDefaults.standardUserDefaults().doubleForKey_(PREF_TESTSAVE)
			if save and not self.testSaveDone and now - self.sessionStart > save:
				self.testSaveDone = True
				self.log("test: saving the file")
				self.adapter.document.saveDocument_(None)
			if any(event[0] == "joined" for event in sync.events):
				self.fontWritten()  # somebody came back in without asking: the font was written out for them
		else:
			if self.opening:
				return  # the timer fired again while Glyphs is still opening the font
			sync.tick(now, scan, scan and sync.state == "live" and self.adapter.pressing())
			if sync.key:
				self.hostKeys[self.hostId] = sync.key
			if sync.state == "opening":
				try:
					self.opening = True
					try:
						self.adapter = collab_font.openReceived(sync.fileBytes, sync.family, sync.hostName)
					finally:
						self.opening = False
					self.copies = [document for document in self.copies if document.windowControllers()] + [self.adapter.document]
					sync.attach(self.adapter)
					self.sessionStart = time.monotonic()  # opening can take long: the settling time starts now
					self.restTold = set()
					self.restArmed = False
					self.log("received and opened %r from %s" % (sync.family, sync.hostName))
					back, self.returnTo = self.returnTo, None
					host = self.session.peers.get(self.hostId)
					try:
						if back is not None:
							# the font came again because something I changed could not be put back: return to my place
							glyph = self.adapter.font.glyphForName_(back[0]) if back[0] else None
							layer = glyph.layers[back[1]] if glyph is not None and back[1] else None
							if layer is not None:
								self.adapter.font.newTab([layer])
							self.undone(back[2], True)
						elif host is not None:
							collab_glyphs.goTo(host)  # start where the host is: same glyph, same master
					except Exception:
						print(traceback.format_exc())
				except Exception as error:
					print(traceback.format_exc())
					sync.finish("Could not open the font: %s" % error)
			elif sync.state == "live":
				cut = NSUserDefaults.standardUserDefaults().doubleForKey_(PREF_TESTCUT)
				if cut and not self.testCutDone and now - self.sessionStart > cut:
					self.testCutDone = True
					self.log("test: the connection is cut")
					sync.link.close(-9)
				mine = storedServer()
				if self.roomServer is not None and not self.roomKept and (mine is None or (mine[0] == self.roomServer[0] and mine[1] != self.roomServer[1])):
					self.roomKept = True  # once per room, whatever comes of it
					storeServer(*self.roomServer)  # I had none, or the key of mine was changed: this one works
					self.log("the server of this invitation is mine from now on: %s" % siteOf(self.roomServer[0]))
				if self.rejoin is not None:
					self.log("back in the session")
					self.tell("Back in the session with %s" % self.rejoin["name"])
					if self.rejoin["document"] is not None:
						self.explain("You are back in %s’s session" % self.rejoin["name"], "The connection was lost for a moment and the font was received again. The copy you had before stays open too: it is no longer shared, and what you changed in it while you were disconnected did not reach the host.")
					self.rejoin = None
				if not self.adapter.alive():
					self.endSession("You left the session")
					return
				if scan and sync.myGlyph is None and not self.adapter.pressing() and not sync.quiet(now):
					self.adapter.clean()  # never in the middle of an edit, nor while what I do may not be arriving
			if sync.state == "ended":
				reason = sync.reason
				document = self.adapter.document if self.adapter is not None else None
				host = self.who(self.hostId)[0]
				hostId = self.hostId
				if reason and "lost" in reason:
					self.declined.discard(self.hostId)  # when they are back, offer to join again
				# a connection that was lost (the wifi, the server): get back in by myself when the host is
				# there again. The host knows me (the key it gave me), so nobody has to say yes twice
				lost = bool(reason) and ("lost" in reason or (self.rejoin is not None and "Could not reach" in reason))
				if lost and hostId is not None and (document is not None or self.rejoin is not None):
					if self.rejoin is None:
						self.rejoin = {"host": hostId, "name": host, "until": now + REJOIN_TIME, "tried": now, "document": document}
						self.log("connection lost (%s): trying to get back in for %d s" % (reason, REJOIN_TIME))
					self.rejoin["tried"] = now
					keep, self.keepRoom = self.keepRoom, True  # through a server: the room is where the host will be again
					self.endSession(None)
					self.keepRoom = keep
					Glyphs.redraw()
					self.tell("Connection lost. Joining again when %s is back…" % self.rejoin["name"])
					return
				if self.rejoin is not None:
					document = document or self.rejoin["document"]
					self.rejoin = None
				otherApp = getattr(sync, "otherApp", None)  # the host turned me away: another Glyphs than mine
				self.endSession("" if otherApp else (reason or ""))
				if otherApp:
					self.otherVersion(host, otherApp)
				elif reason and document is not None:
					# I was in, working: make sure I know that from now on nothing I do is shared
					self.explainOver(document, "You are no longer connected to %s" % host, "%s. Your copy stays open, but what you change from now on is not shared and will not reach the file that gets saved. Join again to go on." % reason)
				return
		if scan:
			self.testRename(now)
			self.testCheck(now)
			self.testSay(now)
			self.lookAtTheRest(now)
			if self.sync is None:
				return
			self.lookAtSaved(now)
		if sync.events:
			events, sync.events = sync.events, []
			renameLost = False
			if any(event[0] in ("edit", "blocked") for event in events):
				Glyphs.redraw()  # the font changed under the edit view: show it now
			for event in events:
				if event[0] == "blocked":
					self.tell("%s is editing %s" % (self.who(event[2])[0], event[1]))
				elif event[0] == "asked":
					self.log("%s asks to join" % event[2])
					if "allow" in self.auto:
						self.allow(event[1])
					else:
						self.askHost(event[1], event[2])
				elif event[0] in ("joined", "left", "gaveup"):
					self.log("%s %s" % (event[2], event[0]))
					self.closeQuestion(event[1])
					if event[0] == "joined":
						self.tell("%s joined" % event[2])
					elif event[0] == "left":
						self.tell("%s left" % event[2])
				elif event[0] == "outdated":
					self.log("%s has another version of the plugin" % event[2])
					self.tell("%s has another version of RST Collab" % event[2])
				elif event[0] == "lost":
					self.log("%s lost" % event[2])
					self.closeQuestion(event[1])
					self.tell("%s lost the connection" % event[2])
				elif event[0] == "edit":
					self.edits += 1
				elif event[0] == "renamed":
					pairs = event[1]
					who = self.who(event[2])[0] if event[2] != self.session.id else None
					self.log("renamed by %s: %s" % (who or "me", ", ".join("%s -> %s" % (old, new) for old, new in pairs[:20])))
					if who is not None:
						self.tell("%s renamed %s" % (who, "%s to %s" % tuple(pairs[0]) if len(pairs) == 1 else "%d glyphs" % len(pairs)))
					Glyphs.redraw()
				elif event[0] == "norename":
					why = event[3]
					self.log("name put back: %s (not %s): %s" % (event[1], event[2], why))
					if why == "taken":
						self.tell("There is already a glyph called %s: the name of %s was put back" % (event[2], event[1]))
					elif why == "silent":
						self.tell("The host did not answer: the name of %s was put back" % event[1])
					elif why in ("gone", "failed"):
						self.tell("%s could not be renamed for everybody: its name was put back" % event[1])
					else:
						self.tell("%s is working on %s: its name was put back" % (self.who(why)[0], event[1]))
					Glyphs.redraw()
				elif event[0] == "differs":
					self.log("test: %s differs in layer %s: mine …%s… theirs …%s…" % (event[1], event[2][:4], " ".join(event[3].split()), " ".join(event[4].split())))
				elif event[0] == "renamelost":
					self.log("name not put back: %s (now %s): %s; %s" % (event[1], event[2], event[3], getattr(self.adapter, "renameTrouble", None)))
					renameLost = True
				elif event[0] == "props":
					trouble = getattr(self.adapter, "propTrouble", None)
					done = getattr(self.adapter, "propsSet", [])
					self.log("glyph properties from %s: %s%s" % (self.who(event[2])[0], "; ".join(done[:12]) or "nothing new in %s" % ", ".join(event[1][:12]), " (not set: %s)" % trouble if trouble else ""))
					if self.adapter is not None:
						self.adapter.propTrouble = None
						self.adapter.propsSet = []
			self.changed()
			if renameLost and self.role == "guest":
				# a name the host did not take, and that could not be put back here: only the whole font again will do
				self.reloadFromHost("Renaming glyphs", now)
				return
		if self.notice and now >= self.noticeUntil:
			self.notice = ""
			self.changed()
		signature = (self.sessionSignature(), tuple(sorted(sync.locks.items())), self.lookingAtShared())
		if signature != self.shown:
			if isinstance(self.shown, tuple) and len(self.shown) == 3 and self.shown[1] != signature[1]:
				Glyphs.redraw()  # somebody took or left a glyph: the banner changes
			self.shown = signature
			self.changed()

	@objc.python_method
	def lookAtTheRest(self, now):
		"""A session carries the drawing of the glyphs and nothing else: Font Info, features,
		kerning and what a glyph is called or encodes stay the host's. A guest that changes one
		of them gets it put back as the host's file had it, and is told why; a host is told that
		its guests will not get the change."""
		sync = self.sync
		adapter = self.adapter
		if adapter is None or (self.role == "guest" and sync.state != "live"):
			return
		settling = now - self.sessionStart < REST_GRACE  # Glyphs is still tidying the font it opened
		try:
			# the family name is looked at every time: it goes back the moment the field is left
			if self.role == "guest" and not settling and adapter.baseFamily is not None and str(adapter.font.familyName) != adapter.baseFamily:
				if self.mayUndo("Family name", now):
					adapter.font.familyName = adapter.baseFamily
					adapter.wireMarks[("Font Info", "familyName")] = adapter.baseFamily
					self.undone("Font Info")
				else:
					adapter.keep("Font Info")
			if settling or sync.myGlyph is not None or adapter.pressing():
				return  # not while Glyphs settles the font, and not in the middle of an edit
			if not self.restArmed:
				# once, when the font has settled: this is the state a guest's copy is held to
				for part in collab_font.REST_PARTS:
					adapter.keep(part)
				adapter.arm()
				self.restArmed = True
				self.restWires = adapter.wires()
				return
			wire = self.restWires[self.restIndex % len(self.restWires)]
			self.restIndex += 1
			if not adapter.tripped(wire):
				return  # one cheap look per turn
			part = wire[0]
			if part in ("Features", "Kerning") and time.monotonic() - adapter.renamedAt < RENAME_GRACE:
				# a glyph was just renamed: Glyphs brings the feature code and the kerning along by itself,
				# here as in everybody else's copy. That is not a change of mine to put back
				adapter.keep(part)
				adapter.arm(part)
				self.log("%s followed a renaming" % part)
				if part == "Features" and self.role == "guest" and time.monotonic() - adapter.renamedMine < RENAME_GRACE:
					# renaming by hand, Glyphs rewrites the feature code that names the glyph: in my copy only.
					# The feature code is not shared: the one that counts, the host's, still has the old name
					self.tell("Feature code is not shared: %s's still has the old name" % (self.who(self.hostId)[0] if self.hostId else "the host"))
				return
			what = adapter.differs(part)
			adapter.arm(part)
			if getattr(adapter, "renameTrouble", None):
				self.log("renaming trouble: %s" % adapter.renameTrouble)
				adapter.renameTrouble = None
			if what is None:
				return  # something moved that does not count (a new glyph, an empty table)
			if what == "Glyph properties":
				# these travel: metrics keys, kerning groups, colour, unicode... of the glyphs I changed
				rows = adapter.propsOf(adapter.propsChanged)
				adapter.keep(part)
				sync.tellProps(rows)
				self.log("glyph properties told: %s" % adapter.infoChange)
				adapter.infoChange = None
				return
			self.log("not shared: %s%s" % (what, " (%s)" % adapter.infoChange if getattr(adapter, "infoChange", None) else ""))
			adapter.infoChange = None
			if self.role == "host":
				adapter.keep(part)  # it is my file: this is how it is now
				if self.sync.guests():
					self.tell("%s: your guests do not get it" % what)
					if what not in self.restTold:
						self.restTold.add(what)
						self.explain(
							"“%s” does not reach your guests" % what,
							"It is in your file and will be saved, but a session only shares the glyphs (their drawing and their properties). "
							"Your guests will have it the next time they join.",
						)
				return
			if not self.mayUndo(part, now):
				adapter.keep(part)
				return
			if adapter.putBack(part):
				adapter.arm(part)
				self.undone(what)
			else:
				self.reloadFromHost(what, now)
		except Exception:
			print(traceback.format_exc())
			self.log("error: " + traceback.format_exc())

	@objc.python_method
	def testRename(self, now):
		"""Tests: rename a glyph as somebody would in the font view, and later give it its name back."""
		if self.testRenameStep >= 2:
			return
		words = (NSUserDefaults.standardUserDefaults().stringForKey_(PREF_TESTRENAME) or "").split()
		if len(words) < 2 or (self.role == "guest" and self.sync.state != "live"):
			self.testRenameStep = 2 if len(words) < 2 else self.testRenameStep
			return
		after = float(words[2]) if len(words) > 2 else 15.0
		back = float(words[3]) if len(words) > 3 else 12.0
		step = self.testRenameStep
		if now - self.sessionStart < after + back * step:
			return
		self.testRenameStep += 1
		old, new = (words[0], words[1]) if step == 0 else (words[1], words[0])
		glyph = self.adapter.font.glyphForName_(old)
		self.log("test: renaming %s to %s (%s)" % (old, new, "there" if glyph is not None else "no such glyph"))
		if glyph is not None:
			try:
				glyph.name = new
			except Exception:
				self.log("error: " + traceback.format_exc())

	@objc.python_method
	def testSetup(self, now):
		"""Tests: open the server window, try the address of the preference out, take pictures of the window."""
		if self.testSetupStep is None:
			return
		address = NSUserDefaults.standardUserDefaults().stringForKey_(PREF_TESTSETUP)
		if not address:
			self.testSetupStep = None
			return
		if self.testSetupAt is None:
			self.testSetupAt = now + 6.0
		if now < self.testSetupAt:
			return

		def picture(index):
			if self.snapshotPath and self.setup is not None:
				view = self.setup.window.contentView()
				bitmap = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
				view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), bitmap)
				bitmap.representationUsingType_properties_(4, None).writeToFile_atomically_("%s.setup%d.png" % (self.snapshotPath, index), True)

		try:
			if self.testSetupStep == 0:
				self.openSetup()
				picture(0)
				self.setup.address.setStringValue_(address)
				self.setup.test_(None)
				self.testSetupStep, self.testSetupAt = 1, now + 0.2
			elif not self.setup.testing:
				picture(1)
				self.log("test: the server window says %r; my server: %s" % (str(self.setup.status.stringValue()), storedServer()[0] if storedServer() else None))
				self.setup.window.close()
				self.testSetupStep = None
		except Exception:
			self.log("error: " + traceback.format_exc())
			self.testSetupStep = None

	@objc.python_method
	def testSay(self, now):
		"""Tests: write a message to the others, once."""
		if self.testSaid:
			return
		words = (NSUserDefaults.standardUserDefaults().stringForKey_(PREF_TESTSAY) or "").split()
		try:
			after = float(words[0]) if len(words) > 1 else None
		except ValueError:
			after = None
		if after is None:
			self.testSaid = True
			return
		if (self.role == "guest" and self.sync.state != "live") or now - self.sessionStart < after:
			return
		self.testSaid = True
		self.log("test: saying %r: %s" % (" ".join(words[1:]), self.say(" ".join(words[1:]))))

	@objc.python_method
	def testCheck(self, now):
		"""Tests: what the font holds, in one line (the same line in everybody's log when all is well);
		and a guest compares every glyph with the host again (each "theirs: … arrives" after it is a difference)."""
		if self.testChecks is None:
			return
		try:
			times = [float(word) for word in (NSUserDefaults.standardUserDefaults().stringForKey_(PREF_TESTCHECK) or "").split()]
		except ValueError:
			times = []
		if self.testChecks >= len(times):
			self.testChecks = None
			return
		if (self.role == "guest" and self.sync.state != "live") or now - self.sessionStart < times[self.testChecks]:
			return
		self.testChecks += 1
		try:
			names, refs, marks = [], {}, hashlib.md5()
			for glyph in self.adapter.font.glyphs:
				name = str(glyph.name)
				names.append(name)
				for layer in glyph.layers:
					for component in layer.components:
						refs[str(component.componentName)] = refs.get(str(component.componentName), 0) + 1
				marks.update(("%s %s %s %s|" % (name, glyph.unicodes, glyph.leftKerningGroup, glyph.rightKerningGroup)).encode("utf-8"))
			words = (NSUserDefaults.standardUserDefaults().stringForKey_(PREF_TESTRENAME) or "").split()[:2] or sorted(refs)[:2]
			missing = sorted(name for name in refs if name not in names)
			self.log("test: font summed up: %d glyphs, names and properties %s, components of %s, of no glyph: %s, features %s, kerning %s" % (
				len(names), marks.hexdigest()[:10], ", ".join("%s: %d" % (name, refs.get(name, 0)) for name in words), missing[:6],
				self.adapter.restMark("Features").hex(), self.adapter.restMark("Kerning").hex()))
			if self.role == "guest":
				self.log("test: comparing every glyph with the host: %d" % self.sync.recheck())
		except Exception:
			self.log("error: " + traceback.format_exc())

	@objc.python_method
	def mayUndo(self, part, now):
		"""False when the same part has been put back three times within a minute:
		then it is not somebody typing, something keeps changing it, and fighting it helps nobody."""
		times = [moment for moment in self.undoneAt.get(part, []) if now - moment < 60.0]
		times.append(now)
		self.undoneAt[part] = times
		if len(times) > 3:
			self.log("giving up putting back %s" % part)
			return False
		return True

	@objc.python_method
	def undone(self, what, reloaded=False):
		"""Tell a guest that what it changed was put back, and why (the why in a sheet, once per kind)."""
		host = self.who(self.hostId)[0]
		self.log("put back: %s%s" % (what, " (font received again)" if reloaded else ""))
		self.tell("%s: only %s changes it. Undone" % (what, host))
		if what not in self.restTold:
			self.restTold.add(what)
			self.explain(
				"Only %s can change “%s”" % (host, what),
				"Your change was undone%s. This copy follows %s’s file, the one that gets saved; "
				"a session shares the glyphs: paths, components, anchors, guides, widths, and their properties "
				"(metrics keys, kerning groups, colour, unicode). "
				"Ask %s to make this change." % (": the font was loaded again from the host" if reloaded else "", host, host),
			)

	@objc.python_method
	def reloadFromHost(self, what, now):
		"""What I changed cannot be put back piece by piece (a master, a glyph deleted):
		get the font from the host again and open it where I was."""
		host = self.hostInfo
		adapter = self.adapter
		if host is None or now - self.reloadedAt < 30.0:
			for part in collab_font.REST_PARTS:
				adapter.keep(part)
			self.tell("%s is not shared: it stays in your copy" % what)
			return
		self.reloadedAt = now
		font = adapter.font
		glyph = adapter.activeGlyph()
		master = font.selectedFontMaster
		document = adapter.document
		self.log("receiving the font again: %s" % what)
		self.keepRoom = True
		try:
			self.endSession(None)
		finally:
			self.keepRoom = False
		try:
			document.updateChangeCount_(2)
			document.close()
		except Exception:
			print(traceback.format_exc())
		self.returnTo = (glyph, str(master.id) if master is not None else None, what)
		if not self.joinAt(host):
			self.returnTo = None
			self.leaveRoom()

	@objc.python_method
	def otherVersion(self, name, app):
		"""Somebody shares from another Glyphs than mine: said in a dialog that has to be answered,
		over the window in front (on its own when there is none), and only once at a time."""
		self.log("notice: %s uses Glyphs %s: everybody needs the same version" % (name, app))
		if self.versionQuestion is not None:
			return
		try:
			alert = NSAlert.alloc().init()
			alert.setMessageText_("%s uses Glyphs %s" % (name, app))
			alert.setInformativeText_("Everybody in a session needs the same version of Glyphs, and this is Glyphs %s. To join %s, open RST Collab in Glyphs %s." % (collab_font.appVersion(), name, app))
			alert.addButtonWithTitle_("OK")
			self.versionQuestion = alert

			def answered(code):
				self.versionQuestion = None
			window = NSApp.keyWindow() or NSApp.mainWindow()
			if window is not None and window.isVisible() and window.attachedSheet() is None and window.windowController() is not None and window.windowController().document() is not None:
				alert.beginSheetModalForWindow_completionHandler_(window, answered)
			else:
				alert.runModal()
				self.versionQuestion = None
		except Exception:
			self.versionQuestion = None
			print(traceback.format_exc())

	@objc.python_method
	def explain(self, title, body):
		"""A sheet over the shared font, when nothing else is over it."""
		if self.adapter is not None:
			self.explainOver(self.adapter.document, title, body)

	@objc.python_method
	def explainOver(self, document, title, body):
		try:
			windows = [controller.window() for controller in document.windowControllers()]
			front = NSApp.keyWindow()
			try:
				if front is not None and front not in windows and front.windowController() is not None and front.windowController().document() == document:
					windows.insert(0, front)
			except Exception:
				pass
			for window in windows:
				if window.attachedSheet() is None:
					alert = NSAlert.alloc().init()
					alert.setMessageText_(title)
					alert.setInformativeText_(body)
					alert.addButtonWithTitle_("OK")
					alert.beginSheetModalForWindow_completionHandler_(window, None)
				break
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def lockOwner(self, layer):
		"""Id of who holds the glyph of this layer when it is not me, in the font of the session."""
		if self.sync is None or self.adapter is None:
			return None
		glyph = layer.parent
		if glyph is None or glyph.parent != self.adapter.font:
			return None
		owner = self.sync.locks.get(str(glyph.name))
		if owner is None or owner == self.sync.me:
			return None
		return owner

	# ---- the heartbeat ----------------------------------------------------

	def tick_(self, timer):
		if self.session is None:
			return
		try:
			began = time.monotonic()
			timed = self.step(began)
			if timed:
				self.slowest = max(self.slowest, time.monotonic() - began)
		except Exception:
			# A tick that fails would fail thirty times a second: stop.
			print(traceback.format_exc())
			self.log("error: " + traceback.format_exc())
			self.turnOff()
			self.failure = "Stopped after an error (see Macro Panel)"
			self.changed()

	@objc.python_method
	def step(self, now):
		session = self.session
		timed = True
		if self.testSetupStep is not None:
			self.testSetup(now)

		# 1. me. In the background nothing of mine moves: the others are still read at full speed.
		if self.role is not None:
			self.tickSession(now)
			if self.session is None:
				return True
		else:
			if self.notice and now >= self.noticeUntil:
				self.notice = ""
				self.changed()
			if self.rejoin is not None:
				if now > self.rejoin["until"]:
					gone, self.rejoin = self.rejoin, None
					self.log("gave up getting back in")
					if self.mode == "server":
						self.leaveRoom()
					self.tell("Could not get back to %s" % gone["name"])
					self.askAboutLog()
					if gone["document"] is not None:
						self.explainOver(gone["document"], "You are no longer connected to %s" % gone["name"], "The connection to the host was lost. Your copy stays open, but what you change from now on is not shared and will not reach the file that gets saved. Join again to go on.")
				elif now - self.rejoin["tried"] > 4.0:
					self.rejoin["tried"] = now
					host = session.peers.get(self.rejoin["host"])
					if host is not None and host.hosting is not None:
						self.log("trying to get back in")
						self.join(host.id)
			elif self.seeking is not None:
				host = next((peer for peer in session.peers.values() if peer.hosting is not None), None)
				if host is not None:
					self.seeking = None
					if not self.join(host.id):
						self.leaveRoom()
				elif now - self.seeking > SEEK_TIME:
					problem = self.relay.problem() if self.relay is not None else None
					error = self.relay.error if self.relay is not None and self.relay.silent() else None
					self.leaveRoom(0.5)
					self.tell(problem or ("The server is not answering: %s" % error if error else "Nobody is sharing with that invitation"))
			elif "host" in self.auto and Glyphs.font is not None and (self.mode != "server" or storedServer() is not None):
				self.auto.discard("host")
				self.hostFont()
			elif "join" in self.auto and self.mode == "server":
				self.auto.discard("join")
				self.joinCode(NSUserDefaults.standardUserDefaults().stringForKey_(PREF_CODE))
			elif "join" in self.auto:
				for peer in session.peers.values():
					if peer.hosting is not None:
						self.auto.discard("join")
						self.join(peer.id)
						break
		if self.testProp and self.role is not None and self.adapter is not None and now - self.testPropTime > 8.0 and (self.role == "host" or self.sync.state == "live"):
			self.testPropTime = now
			name, key, value = self.testProp
			glyph = self.adapter.font.glyphForName_(name)
			if glyph is not None:
				new = None if glyph.valueForKey_(key) else value
				glyph.setValue_forKey_(new, key)
				self.log("test: %s.%s = %r" % (name, key, new))
		if self.autoFollow and self.role is not None and now - self.autoFollowTime > self.autoFollow:
			self.autoFollowTime = now
			self.autoFollowCount += 1
			self.autoStep(str(NSUserDefaults.standardUserDefaults().stringForKey_(PREF_TESTTAB) or ""), self.autoFollowCount)
		if self.following is not None:
			self.followStep(now)
		if self.myState is not None and not NSApp.isActive() and now - self.lookTime < BACKGROUND_LOOK:
			state = self.myState
			session.publish(self.decorate(dict(state)), now)
			return self.others(state, now, False)
		self.lookTime = now
		state, view, layer = collab_glyphs.localPlace(self.myName)
		if layer is not None:
			state["pos"] = collab_glyphs.mousePosition(view)
			# the glyphs of my tab, for whoever comes to where I am
			key = (state.get("glyph"), state.get("lid"))
			if key != self.tabKey or now - self.tabTime > self.tabEvery:
				began = time.perf_counter()
				self.tabSaid = collab_glyphs.tabGlyphs(Glyphs.font, layer)
				self.tabKey, self.tabTime = key, now
				self.tabEvery = 1.0 if time.perf_counter() - began < 0.008 else 6.0
			if self.tabSaid is not None:
				state["tab"], state["ti"] = self.tabSaid
			if self.selectionDirty or layer is not self.selectionLayer or now - self.selectionTime > SELECTION_REFRESH:
				self.selection = collab_glyphs.selectionOf(layer)
				self.selectionLayer = layer
				self.selectionTime = now
				self.selectionDirty = False
			points, box = self.selection
			if points:
				state["sel"] = points
			if box:
				state["box"] = box
		else:
			self.selectionLayer = None
			if view is not None:
				# typing (no glyph being edited): the text of my tab and where its cursor is
				key = ("", None)
				if key != self.tabKey or now - self.tabTime > self.tabEvery:
					began = time.perf_counter()
					self.tabSaid = collab_glyphs.tabGlyphs(Glyphs.font, None)
					self.textMaster = collab_glyphs.tabMaster(Glyphs.font) if self.tabSaid is not None else (None, None)
					self.tabKey, self.tabTime = key, now
					self.tabEvery = 1.0 if time.perf_counter() - began < 0.008 else 6.0
				if self.tabSaid is not None:
					state["tab"], state["ti"] = self.tabSaid
					if self.textMaster[0]:
						state["mid"], state["mname"] = self.textMaster
		if state.get("font") and self.leftOver(Glyphs.font):
			state["font"] = "%s (copy)" % state["font"]  # so that nobody takes me for being in the font it came from
		networkBefore = (self.channel.isBlocked(), self.channel.hasNetwork())
		self.myState = dict(state)
		session.publish(self.decorate(state), now)
		myPlace = place(state)
		listChanged = myPlace != self.myPlace or networkBefore != (self.channel.isBlocked(), self.channel.hasNetwork())
		if self.role is None and self.sessionSignature() != self.shown:
			self.shown = self.sessionSignature()  # another font came to the front: the Host button names it
			listChanged = True
		if myPlace != self.myPlace:
			self.myPlace = myPlace
			self.log("me: %s" % describe(state))

		self.others(state, now, listChanged)

		if self.logPath and now - self.statTime >= 5.0:
			self.statTime = now
			self.log("stats: sent=%d received=%d peers=%d draws=%d slowest tick=%.1f ms pos=%s sel=%d color=%d error=%s role=%s edits taken=%d" % (self.channel.sent, self.channel.received, len(session.peers), self.draws, self.slowest * 1000.0, state.get("pos"), len(state.get("sel", ())), session.color, self.channel.error, self.role, self.edits))
			self.slowest = 0.0
			if self.role is not None and self.adapter is not None:
				self.log("session: %s saved=%r" % (self.adapter.describe(self.sync), self.savedLine()))
			if self.relay is not None:
				self.log("server: %d requests, last answer %.1f s ago, error %s" % (self.relay.requests, now - (self.relay.answered or self.relay.started), self.relay.error))
			if self.snapshotPath and view is not None:
				self.log("snapshot: %s" % collab_glyphs.snapshot(view, self.snapshotPath))
				timed = False
		return timed

	@objc.python_method
	def others(self, state, now, listChanged):
		"""Read the network; redraw and refresh the palettes when it matters. Returns True."""
		session = self.session
		myColor = session.color
		redraw = False
		myFont = state.get("font")
		myGlyph = state.get("glyph")
		for peer, old, new in session.receive(now):
			oldPlace = place(old) if old is not None else None
			newPlace = place(new) if new is not None else None
			if oldPlace != newPlace:
				listChanged = True
				redraw = True  # a name tag appears, moves or goes
				self.log("%s %s (%s): %s" % ("gone" if new is None else "new" if old is None else "moved", peer.name, peer.host, describe(new) if new is not None else "-"))
			elif myGlyph is not None and new.get("glyph") == myGlyph and (new.get("font") == myFont or self.inMySession(peer, new)):
				if old.get("pos") != new.get("pos") or old.get("sel") != new.get("sel") or old.get("box") != new.get("box"):
					redraw = True  # a cursor or a selection moved in the glyph I am looking at
		if self.mode == "server" and self.glide(myFont, myGlyph):
			redraw = True
		if session.inbox:
			for peer, text in session.inbox:
				peer.bubble = text
				peer.bubbleUntil = now + BUBBLE_TIME
				self.addMessage(peer.color, peer.name, text)
				self.log("%s says: %r" % (peer.name, text))
				self.notify(peer.name, text)
			session.inbox = []
			self.bubbles = True
			listChanged = True
			redraw = True
		elif self.bubbles:
			# a message next to a cursor has had its time: take it away
			live = False
			for peer in session.peers.values():
				if peer.bubble:
					if now >= peer.bubbleUntil:
						peer.bubble = None
						redraw = True
					else:
						live = True
			self.bubbles = live
		if redraw:
			Glyphs.redraw()
		if listChanged or session.color != myColor:
			self.changed()
		return True

	@objc.python_method
	def glide(self, myFont, myGlyph):
		"""Through a server a cursor's position arrives about five times a second, a quarter of a
		second late. Drawn as it arrives, it jumps. So what is drawn follows the real position part
		of the way at every tick, thirty times a second: it moves as a hand does, a little behind.
		True when a cursor drawn in the glyph I am looking at moved."""
		moved = False
		for peer in self.session.peers.values():
			target = peer.pos
			place = (peer.glyph, peer.lid, peer.mid)
			shown = getattr(peer, "shown", None)
			if target is None or shown is None or getattr(peer, "shownIn", None) != place:
				# it appeared, went away or changed glyph: nothing to glide across
				peer.shown, peer.shownIn = target, place
				continue
			dx, dy = target[0] - shown[0], target[1] - shown[1]
			if dx == 0.0 and dy == 0.0:
				continue
			if abs(dx) < 0.4 and abs(dy) < 0.4:
				peer.shown = target
			else:
				peer.shown = (shown[0] + dx * GLIDE, shown[1] + dy * GLIDE)
			if myGlyph is not None and peer.glyph == myGlyph and (peer.font == myFont or self.inMySession(peer)):
				moved = True
		return moved
	@objc.python_method
	def interfaceChanged(self, sender):
		self.selectionDirty = True

	# ---- drawing ----------------------------------------------------------

	@objc.python_method
	def drawForeground(self, layer, info):
		session = self.session
		if session is None:
			return
		try:
			owner = self.lockOwner(layer)
			if owner is not None:
				name, colour = self.who(owner)
				collab_glyphs.drawBanner(layer, info["Scale"], "%s is editing this glyph" % name, colour)
			if not session.peers:
				return
			self.draws += collab_glyphs.drawActive(layer, info["Scale"], self.peersFor(layer), time.monotonic(), self.sharedLayer(layer))
		except Exception:
			print(traceback.format_exc())
			self.log("draw error: " + traceback.format_exc())

	@objc.python_method
	def drawInactive(self, layer, info):
		session = self.session
		if session is None or not session.peers:
			return
		try:
			self.draws += collab_glyphs.drawInactive(layer, info["Scale"], self.peersFor(layer), time.monotonic(), self.sharedLayer(layer))
		except Exception:
			print(traceback.format_exc())
			self.log("draw error: " + traceback.format_exc())

	# ---- log --------------------------------------------------------------

	@objc.python_method
	def openLog(self):
		"""Where the log goes: the file named in the preferences (tests), or else a file of this
		launch of Glyphs in ~/Library/Logs/RST Collab. It is always written: when something goes
		wrong in a session, what happened is there to be exported and sent along."""
		given = NSUserDefaults.standardUserDefaults().stringForKey_(PREF_LOG)
		if given:
			self.logPath, self.logOwn = given, False
			return
		if self.logOwn and self.logPath:
			return
		try:
			folder = os.path.expanduser(LOG_FOLDER)
			os.makedirs(folder, exist_ok=True)
			for name in os.listdir(folder):
				old = os.path.join(folder, name)
				if name.startswith("RST Collab ") and time.time() - os.path.getmtime(old) > LOG_KEPT:
					os.remove(old)
			self.logPath = os.path.join(folder, "RST Collab %s %d.log" % (time.strftime("%Y-%m-%d %H.%M.%S"), os.getpid()))
			self.logOwn = True
			self.logBytes = 0
		except Exception:
			self.logPath, self.logOwn = None, False

	@objc.python_method
	def log(self, text):
		if not self.logPath:
			return
		try:
			now = time.time()
			line = "%s.%03d [%d %s] %s\n" % (time.strftime("%H:%M:%S", time.localtime(now)), int(now * 1000) % 1000, os.getpid(), self.myName, text)
			with open(self.logPath, "a", encoding="utf-8") as handle:
				handle.write(line)
			if self.logOwn:
				self.logBytes += len(line)
				if self.logBytes > LOG_PART:
					os.replace(self.logPath, self.logPath + ".1")  # a long day: the part before stays, once
					self.logBytes = 0
		except OSError:
			self.logPath = None

	@objc.python_method
	def writeLog(self, path):
		"""The log of this launch of Glyphs (with the part before, if it started over) as one file."""
		if not self.logPath:
			return False
		try:
			with open(path, "wb") as out:
				for part in (self.logPath + ".1", self.logPath):
					if os.path.exists(part):
						with open(part, "rb") as handle:
							out.write(handle.read())
			return True
		except OSError as error:
			self.tell("Could not save the log: %s" % error)
			return False

	@objc.python_method
	def exportLog(self):
		"""Ask where, and save the log there."""
		try:
			if not self.logPath or not os.path.exists(self.logPath):
				self.tell("There is no log yet")
				return
			panel = NSSavePanel.savePanel()
			panel.setTitle_("Export the RST Collab log")
			panel.setNameFieldStringValue_("RST Collab log %s %s.txt" % (time.strftime("%Y-%m-%d %H.%M"), self.myName))
			desktop = os.path.expanduser("~/Desktop")
			if os.path.isdir(desktop):
				from Foundation import NSURL
				panel.setDirectoryURL_(NSURL.fileURLWithPath_(desktop))
			if panel.runModal() == 1 and panel.URL() is not None:
				if self.writeLog(panel.URL().path()):
					self.log("log exported")
					if not self.quitting:
						self.tell("Log saved")
		except Exception:
			print(traceback.format_exc())

	def exportLogLater_(self, sender):
		self.exportLog()

	@objc.python_method
	def mayAskAboutLog(self):
		defaults = NSUserDefaults.standardUserDefaults()
		return bool(self.logPath) and (defaults.objectForKey_(PREF_ASKLOG) is None or defaults.boolForKey_(PREF_ASKLOG))

	@objc.python_method
	def askAboutLog(self):
		"""A session is over: offer its log, in a moment, when nothing else is being asked."""
		if not self.logPending or self.quitting:
			return
		if not self.mayAskAboutLog():
			self.logPending = False
			return
		self.logTries = 0
		NSObject.cancelPreviousPerformRequestsWithTarget_selector_object_(self, "offerLogLater:", None)
		self.performSelector_withObject_afterDelay_("offerLogLater:", None, 0.8)

	@objc.python_method
	def logAlert(self):
		alert = NSAlert.alloc().init()
		alert.setMessageText_("Export the log of this session?")
		alert.setInformativeText_(
			"A text file with what RST Collab did, to send along if something went wrong. "
			"It has the names of the people and of the glyphs, and the messages. Nothing is sent anywhere."
		)
		alert.addButtonWithTitle_("Export…")
		alert.addButtonWithTitle_("Not Now")
		alert.setShowsSuppressionButton_(True)
		alert.suppressionButton().setTitle_("Do not ask again")
		return alert

	@objc.python_method
	def logAnswered(self, alert, code):
		self.logPending = False
		self.logQuestion = None
		try:
			if alert.suppressionButton().state() == 1:
				NSUserDefaults.standardUserDefaults().setBool_forKey_(False, PREF_ASKLOG)  # it stays in the menu of my colour
			self.log("log offered: %s" % ("export" if code == 1000 else "not now"))
			if code == 1000:
				if self.quitting:
					self.exportLog()
				else:
					self.performSelector_withObject_afterDelay_("exportLogLater:", None, 0.3)  # once the sheet is gone
		except Exception:
			print(traceback.format_exc())

	def offerLogLater_(self, sender):
		try:
			if not self.logPending or self.quitting or self.logQuestion is not None:
				return
			if self.role is not None:
				return  # in a session again: asked when that one ends
			window = None
			try:
				for controller in self.logDocument.windowControllers():
					window = controller.window()
					break
			except Exception:
				window = None
			if window is None:
				window = NSApp.mainWindow()
			if window is None or not window.isVisible() or window.attachedSheet() is not None:
				# something else is being said over that window (why the session ended): wait for it
				self.logTries += 1
				if self.logTries < 200:
					self.performSelector_withObject_afterDelay_("offerLogLater:", None, 1.5)
				return
			alert = self.logAlert()
			self.logQuestion = alert
			alert.beginSheetModalForWindow_completionHandler_(window, lambda code, alert=alert: self.logAnswered(alert, code))
		except Exception:
			print(traceback.format_exc())


def firstTheHost(peers, hostId):
	"""The list of people with the host of my session at the top, then whoever else shares a font; the rest as they came."""
	return sorted(peers, key=lambda peer: 0 if peer.id == hostId else 1 if peer.hosting is not None else 2)


def savedText(age):
	"""How long ago the file was saved, in words. age in seconds; None: it never was."""
	if age is None:
		return "Not saved yet"
	age = max(0.0, age)
	if age < 60:
		return "Last saved: just now"
	for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
		if age >= size:
			count = int(age // size)
			return "Last saved: %d %s%s ago" % (count, unit, "" if count == 1 else "s")


def whereText(peer, sameFont):
	if not sameFont:
		return peer.font or ""
	if peer.where == "font":
		return "Font view"
	if peer.glyph:
		layerName = peer.lname or peer.mname
		return "%s · %s" % (peer.glyph, layerName) if layerName else peer.glyph
	return "Edit view" if peer.where == "edit" else ""


def describe(state):
	tab = " [glyph %s of %d in the tab]" % (state.get("ti"), len(state["tab"])) if state.get("tab") else ""
	return "%s / %s / %s / %s%s" % (state.get("font"), state.get("where"), state.get("glyph"), state.get("lname") or state.get("mname"), tab)
