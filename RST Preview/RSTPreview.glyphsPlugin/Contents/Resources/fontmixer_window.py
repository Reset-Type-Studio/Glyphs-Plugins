# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""RST Preview window.

A small text editor whose text is drawn with the masters and instances of the
fonts that are open in Glyphs: every stretch of text can use a master or an
instance of any open file. It only reads the fonts (outlines, widths, kerning)
and redraws when they change, so it works as a live preview of several files.

The editing itself is a plain NSTextView. Its real glyphs are never drawn: the
text is set in a 1 pt font and every character gets a kern value equal to the
advance of the Glyphs layer that stands for it, so Cocoa lays out, wraps and
selects the text with our metrics, and the layout manager draws our outlines.

OpenType features are applied by CoreText, shaping each stretch of text with
the feature-only font that Glyphs compiles for its own Edit view. Glyphs
without a Unicode value are typed the Glyphs way: /name followed by a space.
Instances come from the interpolation proxy Glyphs keeps for each instance,
which interpolates glyphs and kerning on demand and follows the masters.

The same code runs in Glyphs 3 and in Glyphs 4. The one thing they do
differently is how they hand over the feature font: see Source.featureFont.
"""
from __future__ import division, print_function, unicode_literals

import io
import math
import os
import platform
import re
import struct
import traceback

import objc
from AppKit import (
	NSAffineTransform,
	NSAttributedString,
	NSBackingStoreBuffered,
	NSBezierPath,
	NSBox,
	NSColor,
	NSEvent,
	NSFont,
	NSFontAttributeName,
	NSForegroundColorAttributeName,
	NSKernAttributeName,
	NSLayoutManager,
	NSLigatureAttributeName,
	NSMenu,
	NSMenuItem,
	NSMutableAttributedString,
	NSMutableParagraphStyle,
	NSParagraphStyleAttributeName,
	NSPopUpButton,
	NSScrollView,
	NSSlider,
	NSStrikethroughStyleAttributeName,
	NSTextContainer,
	NSTextField,
	NSTextStorage,
	NSTextView,
	NSTrackingArea,
	NSUnderlineStyleAttributeName,
	NSView,
	NSWindow,
)
from CoreFoundation import CFPropertyListCreateDeepCopy
from Foundation import NSData, NSMakeRange, NSMakeRect, NSObject
from GlyphsApp import Glyphs

from fontmixer_texts import PANGRAMS, allPangrams, proofingTexts

try:
	import CoreText
	from fontTools.ttLib import TTFont, newTable
except Exception:  # without them the window still works, only without features
	CoreText = TTFont = newTable = None

STYLE = "FontMixerStyle"  # text attribute: "<font key>\t<master id or instance:Name>"
UNDERLINE = "FontMixerUnderline"  # text attributes: true where the text is underlined or struck through
STRIKE = "FontMixerStrike"
LINES = ((UNDERLINE, "u"), (STRIKE, "s"))  # with the letter each is saved as
INSTANCE = "instance:"
PREF_TEXT = "com.resettype.FontMixer.text"
PREF_RUNS = "com.resettype.FontMixer.runs"
PREF_LINES = "com.resettype.FontMixer.lines"
PREF_SIZE = "com.resettype.FontMixer.size"
PREF_LEADING = "com.resettype.FontMixer.leading"
PREF_ALIGNMENT = "com.resettype.FontMixer.alignment"
PREF_FEATURES = "com.resettype.FontMixer.features"
PREF_FOLDED = "com.resettype.FontMixer.folded"
WINDOW_FRAME_NAME = "com.resettype.FontMixer.window"
DEFAULT_TEXT = "Hamburgefonstiv"
DEFAULT_SIZE = 72.0
MIN_SIZE = 8.0
# The size has no upper limit; this is only how far the slider reaches. Beyond
# it the size is typed, or stepped with the arrows.
SLIDER_MAX_SIZE = 300.0
DEFAULT_LEADING = 1.25  # line height, as a multiple of the size
MIN_LEADING, MAX_LEADING = 0.5, 3.0
LEADING_STEP = 0.05
# What Glyphs exports when Font Info says nothing, for 1000 units per em; the
# strikeout sits at half the x-height.
DEFAULT_UNDERLINE = (-100.0, 50.0)  # top of the line, thickness
DEFAULT_STRIKEOUT_SIZE = 50.0
LINE_PARAMETERS = ("underlinePosition", "underlineThickness", "strikeoutPosition", "strikeoutSize")
REGULAR = "Regular"  # the style a bold or an italic is linked to when Font Info names none
DESCENT = 0.28  # of the size: room kept under the baseline in every line
MISSING_ADVANCE = 0.5  # of the size, for characters of a font that has no .notdef either
NOTDEF = ".notdef"  # the glyph a font shows for the characters it does not have
NOT_FOUND = 1e18  # kerning lookups answer NSNotFound (9.2e18) when there is no pair
LEFT_TO_RIGHT = 0  # the writing direction, for kerning lookups
UNREADABLE = object()
NO_GLYPH = object()  # in place of an outline: the font has no glyph for this
LINE_BREAKS = (0x0A, 0x0D, 0x09, 0x2028, 0x2029)
DEFAULT_FEATURES = ["ccmp", "locl", "liga", "calt", "rlig"]  # what text apps apply on their own
HIDDEN_FEATURES = ("aalt",)
# /name ends at a space (which belongs to it) or at the next slash; // is a slash.
ESCAPE = re.compile(r"//|/([A-Za-z0-9_.\-]+)( |(?=/)|$)")
SLASH = 0x2F

# Layout: a bar of controls across the top, the list of faces at the left
BAR = 44.0
TOOL = 28.0  # a button of the bar
ARROWS = 16.0  # the part of a number field that steps it
SIZE_FIELD = 54.0  # the size field with up to three digits; it widens for more
SIZE_FIELD_WIDEST = 130.0
SIDEBAR = 208.0
PAD = 12.0
ROW = 21.0
TITLE = 24.0
SUBTITLE = 20.0
GROUP_GAP = 12.0
INDENT = 12.0  # of what hangs from a heading
TEXT_INSET = (26.0, 18.0)
MASTERS, INSTANCES = "masters", "instances"  # the two groups of faces of a font

# AppKit constants, by value so they work across PyObjC versions
WINDOW_STYLE = 1 | 2 | 4 | 8  # titled, closable, miniaturizable, resizable
WIDTH_SIZABLE, HEIGHT_SIZABLE = 2, 16
STICK_TO_TOP = 8  # the margin below is the one that stretches
TRUNCATE_TAIL, TRUNCATE_MIDDLE = 4, 5
BOX_SEPARATOR = 2
STATE_ON, STATE_OFF = 1, 0
CONTROL_SMALL = 1
TRACKING = 0x01 | 0x80 | 0x200  # entered/exited, active always, in visible rect
# Centre and right swap their values between Intel and Apple silicon.
ARM = platform.machine() == "arm64"
ALIGNMENTS = [0, 1 if ARM else 2, 2 if ARM else 1, 3]  # left, centre, right, justified
ALIGNMENT_TOOLS = ["left", "centre", "right", "justify"]  # in the order of ALIGNMENTS
TOOL_TIPS = {
	"bold": "Bold", "italic": "Italic", "strike": "Strikethrough", "underline": "Underline",
	"left": "Align left", "centre": "Centre", "right": "Align right", "justify": "Justify",
}
LEFT_MOUSE_UP, PERIODIC = 2, 16  # event types
SHIFT_KEY = 1 << 17


def fontKey(font):
	"""What a font is called in the text: its file, so it is found again when reopened."""
	path = font.filepath
	return str(path) if path else "untitled:%d" % objc.pyobjc_id(font)


def fontLabels(fonts):
	"""A short name per font: the family name, or the file name when families repeat."""
	families = [f.familyName or "" for f in fonts]
	if all(families) and len(set(families)) == len(families):
		return families
	labels = []
	for font in fonts:
		path = font.filepath
		labels.append(os.path.splitext(os.path.basename(path))[0] if path else (font.familyName or "Untitled"))
	if len(set(labels)) != len(labels):
		labels = ["%s (%d)" % (label, i + 1) for i, label in enumerate(labels)]
	return labels


class Source(object):
	"""An open font, with what has been read from it so far.

	A "face" is what text can be set in: a master (named by its id) or an
	instance (named "instance:" plus its name).
	"""

	def __init__(self, font, key):
		self.font = font
		self.key = key
		self.label = ""
		self.masters = []  # (face, name)
		self.masterAxes = {}  # face -> axis values
		self.instances = []  # (face, name, axis values, family, bold, italic, linked style)
		self.family = ""
		self.lineParameters = None  # what Font Info says about underline and strikeout
		self.lineCache = {}  # face -> (underline top, underline thickness, strikeout top, strikeout thickness)
		self.tags = []  # feature tags, in the order of the font
		self.upm = 1000.0
		self.layers = {}  # (face, glyph name) -> (outline, width, layer, glyph) or None
		self.pairs = {}  # (face, left glyph name, right glyph name) -> kerning
		self.names = {}  # character -> glyph name or None
		self.proxies = {}  # instance face -> interpolation proxy of Glyphs, or None
		# Shaping: the feature font of Glyphs, made usable by CoreText.
		self.shaperToken = None
		self.shaperFont = None  # the object the token was read from, kept so the token stays unique
		self.shaperBroken = False
		self.descriptor = None
		self.glyphOrder = []
		self.shapingFonts = {}  # enabled features -> CTFont
		self.shaped = {}  # (enabled features, text) -> [(index, glyph name or None)]
		self.triedCompiling = False
		# Snapshots that let "did it change?" be answered in a few native calls.
		self.glyphNames = None
		self.dates = None
		self.kerning = None

	def flush(self):
		self.layers = {}
		self.pairs = {}
		self.names = {}
		self.lineCache = {}

	def changed(self):
		"""True if the font changed since the last time this was asked."""
		font = self.font
		result = False
		masters = [(str(m.id), str(m.name)) for m in font.masters]
		masterAxes = dict((str(m.id), tuple(m.axes)) for m in font.masters)
		family = str(font.familyName or "")
		# Underline and strikeout can be set on the font, on a master or on an instance.
		parameters = [font.customValueForKey_(key) for key in LINE_PARAMETERS]
		for master in font.masters:
			parameters.extend(master.customValueForKey_(key) for key in LINE_PARAMETERS)
			parameters.append(master.xHeight)
		instances = []
		for instance in font.instances:
			name = str(instance.name)
			if instance.type == 0 and not any(name == other[1] for other in instances):  # not a variable font setting
				link = instance.linkStyle
				instances.append((
					INSTANCE + name, name, tuple(instance.axes), str(instance.familyName or family),
					bool(instance.isBold), bool(instance.isItalic), str(link) if link else "",
				))
				parameters.extend(instance.customValueForKey_(key) for key in LINE_PARAMETERS)
		upm = float(font.upm or 1000)
		tags = []
		for feature in font.features:
			tag = str(feature.name)
			if tag not in tags and tag not in HIDDEN_FEATURES:
				tags.append(tag)
		now = (masters, masterAxes, instances, upm, tags, family, parameters)
		if now != (self.masters, self.masterAxes, self.instances, self.upm, self.tags, self.family, self.lineParameters):
			self.masters, self.masterAxes, self.instances, self.upm, self.tags, self.family, self.lineParameters = now
			# The proxies follow edits to glyphs by themselves, but not a new design space.
			for proxy in self.proxies.values():
				if proxy is not None:
					proxy.resetCache()
			self.proxies = {}
			result = True
		glyphs = font.pyobjc_instanceMethods.glyphs()
		names = glyphs.valueForKey_("name")
		dates = glyphs.valueForKey_("lastChange")
		if self.glyphNames is None or not names.isEqualToArray_(self.glyphNames) or not dates.isEqualToArray_(self.dates):
			self.glyphNames, self.dates = names, dates
			result = True
		if self.kerningChanged():
			result = True
		if self.shaperChanged():
			result = True
		return result

	def hasFace(self, face):
		return any(face == m[0] for m in self.masters) or any(face == i[0] for i in self.instances)

	def kerningChanged(self):
		if self.kerning is UNREADABLE:
			return False
		try:
			kerning = self.font.kerningLTR
			if self.kerning is not None and kerning is not None:
				# The snapshot has to be the receiver: Glyphs' own dictionary only compares identity.
				if self.kerning.isEqual_(kerning):
					return False
			elif self.kerning is None and not kerning:
				return False
			snapshot = CFPropertyListCreateDeepCopy(None, kerning, 0) if kerning is not None else None
			self.kerning = snapshot if (snapshot is not None or kerning is None) else UNREADABLE
			return True
		except Exception:
			self.kerning = UNREADABLE
			return False

	# ---- shaping ----------------------------------------------------------

	def featureFont(self):
		"""(what tells one compilation from the next, a function that reads the font) or None.

		Glyphs 3 keeps the compiled feature font as data. Glyphs 4 keeps it as a
		font object, which knows the file it was written to and can also write
		itself out again.
		"""
		font = self.font
		if font.respondsToSelector_("tempOTFFontData"):  # Glyphs 3
			data = font.tempOTFFontData()
			if data is None:
				return None
			return data, (objc.pyobjc_id(data), int(data.length())), lambda: bytes(data)
		if not font.respondsToSelector_("tempTTFont"):
			return None
		temp = font.tempTTFont()  # Glyphs 4
		if temp is None:
			return None
		path = temp.path() if temp.respondsToSelector_("path") else None
		path = str(path) if path else None
		stamp = None
		if path and os.path.isfile(path):
			stamp = (os.path.getmtime(path), os.path.getsize(path))

		def read():
			if stamp is not None:
				with io.open(path, "rb") as handle:
					return handle.read()
			data = temp.fontDataError_(None)
			if isinstance(data, tuple):  # (data, error)
				data = data[0]
			return bytes(data) if data is not None else None

		return temp, (objc.pyobjc_id(temp), stamp), read

	def shaperChanged(self):
		"""Glyphs compiled the features again (or for the first time): shape with the new ones."""
		if TTFont is None or self.shaperBroken:
			return False
		try:
			found = self.featureFont()
			if found is None and not self.triedCompiling:
				self.triedCompiling = True
				self.font.compileTempFontError_(None)
				found = self.featureFont()
			holder, token, read = found if found is not None else (None, None, None)
			if token == self.shaperToken:
				return False
			self.shaperToken, self.shaperFont = token, holder
			self.descriptor, self.glyphOrder, self.shapingFonts, self.shaped = None, [], {}, {}
			data = read() if read is not None else None
			if data:
				font = TTFont(io.BytesIO(data))
				order = font.getGlyphOrder()
				if "hmtx" not in font:
					# Glyphs leaves the metrics out; CoreText refuses a font without them.
					metrics = newTable("hmtx")
					metrics.metrics = dict((name, (500, 0)) for name in order)
					font["hmtx"] = metrics
				output = io.BytesIO()
				font.save(output)
				fixed = output.getvalue()
				self.descriptor = CoreText.CTFontManagerCreateFontDescriptorFromData(NSData.dataWithBytes_length_(fixed, len(fixed)))
				self.glyphOrder = order
			return True
		except Exception:
			# Without the feature font the text is still drawn, one glyph per character.
			print(traceback.format_exc())
			self.descriptor = None
			self.shaperBroken = True  # once is enough: this is asked every second
			return True

	def shapingFont(self, enabled):
		font = self.shapingFonts.get(enabled)
		if font is None:
			# Every feature is stated, so the ones CoreText applies by itself can be switched off.
			settings = [
				{CoreText.kCTFontOpenTypeFeatureTag: tag, CoreText.kCTFontOpenTypeFeatureValue: 1 if tag in enabled else 0}
				for tag in self.tags if len(tag) == 4
			]
			descriptor = CoreText.CTFontDescriptorCreateCopyWithAttributes(self.descriptor, {CoreText.kCTFontFeatureSettingsAttribute: settings})
			font = self.shapingFonts[enabled] = CoreText.CTFontCreateWithFontDescriptor(descriptor, 100.0, None)
		return font

	def shape(self, text, enabled):
		"""The glyphs of a text with the enabled features: [(UTF-16 index, glyph name or None)]."""
		key = (enabled, text)
		result = self.shaped.get(key)
		if result is not None:
			return result
		result = None
		if self.descriptor is not None:
			try:
				result = self.shapeWithFeatures(text, enabled)
			except Exception:
				print(traceback.format_exc())
				self.descriptor = None  # do not fail again on every keystroke
		if result is None:
			result = []
			index = 0
			for character in text:
				code = ord(character)
				result.append((index, self.nameForCharacter(code)))
				index += 2 if code > 0xFFFF else 1
		if len(self.shaped) > 3000:
			self.shaped = {}
		self.shaped[key] = result
		return result

	def shapeWithFeatures(self, text, enabled):
		font = self.shapingFont(enabled)
		string = NSAttributedString.alloc().initWithString_attributes_(text, {CoreText.kCTFontAttributeName: font})
		line = CoreText.CTLineCreateWithAttributedString(string)
		order = self.glyphOrder
		result = []
		for run in CoreText.CTLineGetGlyphRuns(line):
			count = CoreText.CTRunGetGlyphCount(run)
			if not count:
				continue
			# A character the font lacks comes back in a run set in some system font.
			own = CoreText.CTRunGetAttributes(run)[CoreText.kCTFontAttributeName] == font
			glyphs = CoreText.CTRunGetGlyphs(run, (0, count), None)
			indexes = CoreText.CTRunGetStringIndices(run, (0, count), None)
			for glyph, index in zip(glyphs, indexes):
				result.append((int(index), order[glyph] if own and 0 < glyph < len(order) else None))
		return result

	# ---- glyphs -----------------------------------------------------------

	def nameForCharacter(self, character):
		try:
			return self.names[character]
		except KeyError:
			glyph = self.font.glyphForCharacter_(character)
			name = self.names[character] = str(glyph.name) if glyph is not None else None
			return name

	def proxy(self, face):
		"""The interpolation proxy Glyphs keeps for an instance."""
		try:
			return self.proxies[face]
		except KeyError:
			pass
		proxy = None
		try:
			instance = self.instance(face)
			if instance is not None:
				proxy = instance.interpolatedFontProxy
		except Exception:
			print(traceback.format_exc())
		self.proxies[face] = proxy
		return proxy

	def instance(self, face):
		name = face[len(INSTANCE):]
		for instance in self.font.instances:
			if instance.type == 0 and str(instance.name) == name:
				return instance
		return None

	def lines(self, face):
		"""Underline and strikeout of a face, in font units: (top, thickness, top, thickness).

		Font Info is asked from the most specific place to the least: the
		instance, the master (interpolated for an instance), the font. What is
		set nowhere gets the value Glyphs would export.
		"""
		try:
			return self.lineCache[face]
		except KeyError:
			pass
		font = self.font
		if face.startswith(INSTANCE):
			proxy = self.proxy(face)
			master = proxy.fontMaster() if proxy is not None else None
			holders = [self.instance(face), master, font]
		else:
			master = font.fontMasterForId_(face)
			holders = [master, font]

		def value(key, default):
			for holder in holders:
				found = holder.customValueForKey_(key) if holder is not None else None
				if found is not None:
					try:
						return float(found)
					except (TypeError, ValueError):
						pass
			return default

		unit = self.upm / 1000.0
		xHeight = float(master.xHeight) if master is not None and master.xHeight else 500.0 * unit
		result = self.lineCache[face] = (
			value("underlinePosition", DEFAULT_UNDERLINE[0] * unit),
			value("underlineThickness", DEFAULT_UNDERLINE[1] * unit),
			value("strikeoutPosition", round(xHeight / 2.0)),
			value("strikeoutSize", DEFAULT_STRIKEOUT_SIZE * unit),
		)
		return result

	def layer(self, face, name):
		"""(outline, width, layer, glyph) of a glyph in a face, or None if the font lacks it."""
		key = (face, name)
		try:
			return self.layers[key]
		except KeyError:
			pass
		result = None
		if name:
			glyph = layer = None
			if face.startswith(INSTANCE):
				proxy = self.proxy(face)
				if proxy is not None:
					glyph = proxy.glyphForName_(name)
					if glyph is not None:
						layer = glyph.layers[proxy.fontMasterID()]
			else:
				# By name only: font.glyphs["2"] would also answer the glyph of the character 2.
				glyph = self.font.glyphForName_(name)
				if glyph is not None:
					layer = glyph.layers[face]
			if layer is not None:
				outline = layer.completeBezierPath
				result = (outline.copy() if outline is not None else None, float(layer.width), layer, glyph)
		self.layers[key] = result
		return result

	def pair(self, face, left, right):
		key = (face, left, right)
		try:
			return self.pairs[key]
		except KeyError:
			pass
		value = 0.0
		first, second = self.layer(face, left), self.layer(face, right)
		if first is not None and second is not None:
			# The font answers for its masters, the proxy of an instance for the instance.
			if face.startswith(INSTANCE):
				owner = self.proxy(face)
				master = owner.fontMasterID()
			else:
				owner, master = self.font, face
			kerning = owner.kerningForFontMasterID_firstGlyph_secondGlyph_direction_(master, first[3], second[3], LEFT_TO_RIGHT)
			if kerning is not None and abs(kerning) < NOT_FOUND:
				value = float(kerning)
		self.pairs[key] = value
		return value

	def clusters(self, units, start, end, enabled, endsText):
		"""What to draw for the characters start..end, which share this font and a face.

		Returns [(first character, character after the last, [glyph names])]: one
		entry per group of characters that turns into glyphs together (a single
		letter, a ligature, a /name).
		"""
		text = "".join(map(chr, units[start:end]))  # one item per UTF-16 unit, so indexes match
		result = []

		def shapeText(a, b):
			if a >= b:
				return
			piece = text[a:b].encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
			groups = []
			for index, name in self.shape(piece, enabled):
				index = min(max(index, 0), b - a - 1)
				if groups and index <= groups[-1][0]:
					groups[-1][1].append(name)  # left to right text only
				else:
					groups.append((index, [name]))
			for position, (index, names) in enumerate(groups):
				first = start + a + (index if position else 0)
				last = start + a + (groups[position + 1][0] if position + 1 < len(groups) else b - a)
				result.append((first, last, names))

		position = 0
		for match in ESCAPE.finditer(text):
			if match.group(0) == "//":
				names = [self.nameForCharacter(SLASH)]
			else:
				name = match.group(1)
				if match.group(2) == "" and match.end() == len(text) and endsText:
					continue  # still being typed
				if self.font.glyphForName_(name) is None:
					continue  # not a glyph of this font: ordinary text
				names = [name]
			shapeText(position, match.start())
			result.append((start + match.start(), start + match.end(), names))
			position = match.end()
		shapeText(position, len(text))
		return result


class FontMixerFlippedView(NSView):
	"""Lays its rows out from the top."""

	def isFlipped(self):
		return True


class FontMixerRow(NSView):
	"""A master or an instance in the sidebar: lights up under the mouse, filled when in use."""

	def drawRect_(self, rect):
		bounds = self.bounds()
		selected = getattr(self, "selected", False)
		color = NSColor.labelColor()
		if selected:
			NSColor.controlAccentColor().setFill()
			NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(bounds, 5.0, 5.0).fill()
			color = NSColor.alternateSelectedControlTextColor()
		elif getattr(self, "hovered", False):
			NSColor.quaternaryLabelColor().setFill()
			NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(bounds, 5.0, 5.0).fill()
		paragraph = NSMutableParagraphStyle.alloc().init()
		paragraph.setLineBreakMode_(TRUNCATE_TAIL)
		attributes = {
			NSFontAttributeName: NSFont.systemFontOfSize_(12.0),
			NSForegroundColorAttributeName: color,
			NSParagraphStyleAttributeName: paragraph,
		}
		title = NSAttributedString.alloc().initWithString_attributes_(getattr(self, "title", ""), attributes)
		title.drawInRect_(NSMakeRect(8.0, (bounds.size.height - 16.0) / 2.0, bounds.size.width - 16.0, 16.0))

	def updateTrackingAreas(self):
		for area in list(self.trackingAreas()):
			self.removeTrackingArea_(area)
		self.addTrackingArea_(NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(self.bounds(), TRACKING, self, None))

	def mouseEntered_(self, event):
		self.hovered = True
		self.setNeedsDisplay_(True)

	def mouseExited_(self, event):
		self.hovered = False
		self.setNeedsDisplay_(True)

	def acceptsFirstMouse_(self, event):
		return True

	def mouseDown_(self, event):
		controller = getattr(self, "mixer", None)
		if controller is not None:
			controller.faceClicked(self.style)

	@objc.python_method
	def select(self, selected):
		if getattr(self, "selected", False) != selected:
			self.selected = selected
			self.setNeedsDisplay_(True)


class FontMixerHeading(NSView):
	"""A font, or one of its groups of faces, in the sidebar: a click folds it away or back."""

	def drawRect_(self, rect):
		bounds = self.bounds()
		major = getattr(self, "major", False)
		folded = getattr(self, "folded", False)
		middle = bounds.size.height / 2.0
		# The arrow: to the side when folded, down when open.
		(NSColor.secondaryLabelColor() if major else NSColor.tertiaryLabelColor()).setStroke()
		arrow = NSBezierPath.bezierPath()
		x, reach = 6.0, (3.5 if major else 3.0)
		if folded:
			arrow.moveToPoint_((x - reach / 2.0, middle + reach))
			arrow.lineToPoint_((x + reach / 2.0, middle))
			arrow.lineToPoint_((x - reach / 2.0, middle - reach))
		else:
			arrow.moveToPoint_((x - reach, middle + reach / 2.0))
			arrow.lineToPoint_((x, middle - reach / 2.0))
			arrow.lineToPoint_((x + reach, middle + reach / 2.0))
		arrow.setLineWidth_(1.5)
		arrow.setLineCapStyle_(1)  # round
		arrow.setLineJoinStyle_(1)
		arrow.stroke()

		paragraph = NSMutableParagraphStyle.alloc().init()
		paragraph.setLineBreakMode_(TRUNCATE_MIDDLE if major else TRUNCATE_TAIL)
		if major:
			font, color, height = NSFont.boldSystemFontOfSize_(13.0), NSColor.labelColor(), 17.0
		else:
			font, color, height = NSFont.systemFontOfSize_weight_(9.5, 0.3), NSColor.tertiaryLabelColor(), 13.0
		title = NSMutableAttributedString.alloc().initWithString_attributes_(
			getattr(self, "title", ""), {NSFontAttributeName: font, NSForegroundColorAttributeName: color, NSParagraphStyleAttributeName: paragraph}
		)
		# Folded, it still says what it holds: how many faces, or the one in use.
		detail = getattr(self, "detail", "")
		if detail:
			color = NSColor.controlAccentColor() if getattr(self, "active", False) else NSColor.tertiaryLabelColor()
			title.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(
				"   " + detail,
				{NSFontAttributeName: NSFont.systemFontOfSize_(11.0), NSForegroundColorAttributeName: color, NSParagraphStyleAttributeName: paragraph},
			))
		title.drawInRect_(NSMakeRect(INDENT + 4.0, (bounds.size.height - height) / 2.0, bounds.size.width - INDENT - 4.0, height))

	def acceptsFirstMouse_(self, event):
		return True

	def mouseDown_(self, event):
		controller = getattr(self, "mixer", None)
		if controller is not None:
			controller.headingClicked(self.identity)

	@objc.python_method
	def show(self, detail, active):
		if getattr(self, "detail", None) != detail or getattr(self, "active", None) != active:
			self.detail, self.active = detail, active
			self.setNeedsDisplay_(True)


class FontMixerTool(NSView):
	"""A button of the bar: a sign on nothing, on a soft patch of the accent colour when it is on."""

	def drawRect_(self, rect):
		bounds = self.bounds()
		on = getattr(self, "on", False)
		enabled = getattr(self, "enabled", True)
		if on:
			NSColor.controlAccentColor().colorWithAlphaComponent_(0.16).setFill()
			NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(bounds, 7.0, 7.0).fill()
			color = NSColor.controlAccentColor()
		else:
			if enabled and getattr(self, "hovered", False):
				NSColor.quaternaryLabelColor().setFill()
				NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(bounds, 7.0, 7.0).fill()
			color = NSColor.labelColor() if enabled else NSColor.tertiaryLabelColor()
		kind = getattr(self, "kind", "")
		middleX, middleY = bounds.size.width / 2.0, bounds.size.height / 2.0
		if kind in ALIGNMENT_TOOLS:
			# Four lines of text, long and short, pushed to a side.
			color.setStroke()
			lines = NSBezierPath.bezierPath()
			for index, length in enumerate((14.0, 9.0, 14.0, 9.0)):
				if kind == "justify":
					length = 14.0
				x = middleX - 7.0
				if kind == "centre":
					x = middleX - length / 2.0
				elif kind == "right":
					x = middleX + 7.0 - length
				y = middleY + 5.25 - index * 3.5
				lines.moveToPoint_((x, y))
				lines.lineToPoint_((x + length, y))
			lines.setLineWidth_(1.5)
			lines.setLineCapStyle_(1)
			lines.stroke()
			return
		attributes = {NSFontAttributeName: NSFont.systemFontOfSize_(14.0), NSForegroundColorAttributeName: color}
		letter = "B"
		if kind == "bold":
			attributes[NSFontAttributeName] = NSFont.boldSystemFontOfSize_(14.0)
		elif kind == "italic":
			letter = "I"
			attributes[NSFontAttributeName] = NSFont.fontWithName_size_("Georgia-Italic", 15.0) or NSFont.systemFontOfSize_(14.0)
		elif kind == "strike":
			letter = "S"
			attributes[NSStrikethroughStyleAttributeName] = 1
		elif kind == "underline":
			letter = "U"
			attributes[NSUnderlineStyleAttributeName] = 1
		sign = NSAttributedString.alloc().initWithString_attributes_(letter, attributes)
		size = sign.size()
		sign.drawAtPoint_((middleX - size.width / 2.0, middleY - size.height / 2.0))

	def updateTrackingAreas(self):
		for area in list(self.trackingAreas()):
			self.removeTrackingArea_(area)
		self.addTrackingArea_(NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(self.bounds(), TRACKING, self, None))

	def mouseEntered_(self, event):
		self.hovered = True
		self.setNeedsDisplay_(True)

	def mouseExited_(self, event):
		self.hovered = False
		self.setNeedsDisplay_(True)

	def acceptsFirstMouse_(self, event):
		return True

	def mouseDown_(self, event):
		controller = getattr(self, "mixer", None)
		if controller is not None and getattr(self, "enabled", True):
			controller.toolClicked(self.kind)

	@objc.python_method
	def show(self, on, enabled, tip):
		if (getattr(self, "on", None), getattr(self, "enabled", None)) != (on, enabled):
			self.on, self.enabled = on, enabled
			self.setNeedsDisplay_(True)
		if getattr(self, "tip", None) != tip:
			self.tip = tip
			self.setToolTip_(tip)


class FontMixerNumber(NSView):
	"""A number to type, with arrows at its right that step it up and down."""

	def drawRect_(self, rect):
		bounds = self.bounds()
		frame = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(0.5, 0.5, bounds.size.width - 1.0, bounds.size.height - 1.0), 6.0, 6.0)
		NSColor.textBackgroundColor().setFill()
		frame.fill()
		NSColor.separatorColor().setStroke()
		frame.setLineWidth_(1.0)
		frame.stroke()
		NSColor.secondaryLabelColor().setStroke()
		arrows = NSBezierPath.bezierPath()
		x, middle = bounds.size.width - ARROWS / 2.0 - 2.0, bounds.size.height / 2.0
		for direction in (1.0, -1.0):
			arrows.moveToPoint_((x - 3.0, middle + direction * 2.5))
			arrows.lineToPoint_((x, middle + direction * 5.5))
			arrows.lineToPoint_((x + 3.0, middle + direction * 2.5))
		arrows.setLineWidth_(1.3)
		arrows.setLineCapStyle_(1)
		arrows.setLineJoinStyle_(1)
		arrows.stroke()

	def acceptsFirstMouse_(self, event):
		return True

	def mouseDown_(self, event):
		controller = getattr(self, "mixer", None)
		if controller is None:
			return
		point = self.convertPoint_fromView_(event.locationInWindow(), None)
		bounds = self.bounds()
		if point.x < bounds.size.width - ARROWS - 2.0:
			self.window().makeFirstResponder_(self.field)  # beside the number: type in it
			return
		step = 1 if point.y >= bounds.size.height / 2.0 else -1
		if event.modifierFlags() & SHIFT_KEY:
			step *= 10
		controller.stepNumber(self.name, step)
		# Held down, it keeps going.
		NSEvent.startPeriodicEventsAfterDelay_withPeriod_(0.4, 0.07)
		try:
			while True:
				following = self.window().nextEventMatchingMask_((1 << LEFT_MOUSE_UP) | (1 << PERIODIC))
				if following is None or following.type() == LEFT_MOUSE_UP:
					break
				controller.stepNumber(self.name, step)
		finally:
			NSEvent.stopPeriodicEvents()


class FontMixerLayoutManager(NSLayoutManager):
	"""Draws Glyphs outlines where the text system would draw its own glyphs."""

	def drawGlyphsForGlyphRange_atPoint_(self, glyphRange, origin):
		controller = getattr(self, "mixer", None)
		if controller is not None:
			try:
				controller.drawGlyphs(self, glyphRange, origin)
			except Exception:
				print(traceback.format_exc())


class FontMixerTextView(NSTextView):

	def paste_(self, sender):
		self.pasteAsPlainText_(sender)

	def underline_(self, sender):
		# The text system would draw its own line, measured on the stand-in font.
		controller = self.delegate()
		if controller is not None:
			controller.toolClicked("underline")

	def setNeedsDisplayInRect_avoidAdditionalLayout_(self, rect, flag):
		# Outlines overhang their advance (italics, accents), so a partial redraw
		# would clip them: always redraw what is visible.
		objc.super(FontMixerTextView, self).setNeedsDisplayInRect_avoidAdditionalLayout_(self.visibleRect(), flag)


class FontMixerController(NSObject):
	"""The RST Preview window."""

	def init(self):
		self = objc.super(FontMixerController, self).init()
		if self is None:
			return None
		self.window = None
		self.textView = None
		self.storage = None
		self.sidebar = None
		self.bar = None
		self.barItems = []  # (view, gap after it, True if it goes when the window is narrow)
		self.barWidth = 0.0  # the least width of the bar, with the size field at its narrowest
		self.sizeSlider = self.sizeField = None
		self.leadingSlider = self.leadingField = None
		self.tools = {}  # kind -> button of the bar
		self.featuresButton = self.sampleButton = None
		self.sources = {}  # font key -> Source
		self.order = []  # font keys, as listed in the sidebar
		self.rows = {}  # style -> row
		self.headings = {}  # font key, or font key + tab + group -> (heading, [(style, name)])
		self.folded = {}  # the same names -> True if folded, for the ones that were clicked
		self.signature = None
		self.items = []  # per character: (scale, [(outline, x offset)]) or None
		self.kerns = []
		self.units = ()  # the text, as UTF-16 units
		self.widths = []  # per character: its advance, in points
		self.lineItems = []  # per character: (underline, strikeout), each (top, thickness) in points or None
		self.laidOut = None  # the settings the text attributes were last written with
		self.size = DEFAULT_SIZE
		self.leading = DEFAULT_LEADING
		self.alignment = 0  # index into ALIGNMENTS
		self.features = set(DEFAULT_FEATURES)
		self.featureTags = None  # as listed in the Features menu
		self.advances = {}  # character -> advance of the stand-in font
		self.onClose = None
		return self

	# ---- window -----------------------------------------------------------

	@objc.python_method
	def isOpen(self):
		return self.window is not None

	@objc.python_method
	def open(self):
		if self.window is not None:
			self.window.makeKeyAndOrderFront_(None)
			return
		width, height = 960.0, 560.0
		window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(0, 0, width, height), WINDOW_STYLE, NSBackingStoreBuffered, False)
		window.setTitle_("RST Preview")
		window.setReleasedWhenClosed_(False)
		window.center()
		window.setFrameAutosaveName_(WINDOW_FRAME_NAME)
		size = window.contentView().frame().size
		width, height = size.width, size.height
		content = window.contentView()

		# The bar sets how narrow the window may get.
		barWidth = self.barWidth = self.buildBar(content, width, height)
		window.setContentMinSize_((barWidth, 300.0))
		if width < barWidth:
			frame = window.frame()
			window.setFrame_display_(NSMakeRect(frame.origin.x, frame.origin.y, frame.size.width + barWidth - width, frame.size.height), False)
			width = barWidth
		self.layoutBar()
		height -= BAR + 1  # what is left under the bar

		sidebar = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, SIDEBAR, height))
		sidebar.setAutoresizingMask_(HEIGHT_SIZABLE)
		sidebar.setDrawsBackground_(False)
		sidebar.setHasVerticalScroller_(True)
		sidebar.setAutohidesScrollers_(True)
		content.addSubview_(sidebar)
		self.sidebar = sidebar

		separator = NSBox.alloc().initWithFrame_(NSMakeRect(SIDEBAR, 0, 1, height))
		separator.setBoxType_(BOX_SEPARATOR)
		separator.setAutoresizingMask_(HEIGHT_SIZABLE)
		content.addSubview_(separator)

		textWidth = width - SIDEBAR - 1
		scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(SIDEBAR + 1, 0, textWidth, height))
		scroll.setAutoresizingMask_(WIDTH_SIZABLE | HEIGHT_SIZABLE)
		scroll.setHasVerticalScroller_(True)
		scroll.setAutohidesScrollers_(True)
		content.addSubview_(scroll)

		storage = NSTextStorage.alloc().init()
		layoutManager = FontMixerLayoutManager.alloc().init()
		layoutManager.mixer = self
		container = NSTextContainer.alloc().initWithContainerSize_((textWidth, 1.0e7))
		container.setWidthTracksTextView_(True)
		container.setLineFragmentPadding_(0)
		layoutManager.addTextContainer_(container)
		storage.addLayoutManager_(layoutManager)
		textView = FontMixerTextView.alloc().initWithFrame_textContainer_(NSMakeRect(0, 0, textWidth, height), container)
		textView.setMinSize_((0, height))
		textView.setMaxSize_((1.0e7, 1.0e7))
		textView.setVerticallyResizable_(True)
		textView.setHorizontallyResizable_(False)
		textView.setAutoresizingMask_(WIDTH_SIZABLE)
		textView.setTextContainerInset_(TEXT_INSET)
		textView.setRichText_(True)
		textView.setImportsGraphics_(False)
		textView.setUsesFontPanel_(False)
		textView.setUsesRuler_(False)
		textView.setAllowsUndo_(True)
		# The text is a proof, not prose: nothing may rewrite what was typed.
		textView.setAutomaticQuoteSubstitutionEnabled_(False)
		textView.setAutomaticDashSubstitutionEnabled_(False)
		textView.setAutomaticTextReplacementEnabled_(False)
		textView.setAutomaticSpellingCorrectionEnabled_(False)
		textView.setContinuousSpellCheckingEnabled_(False)
		textView.setGrammarCheckingEnabled_(False)
		textView.setAutomaticLinkDetectionEnabled_(False)
		textView.setAutomaticDataDetectionEnabled_(False)
		textView.setBackgroundColor_(NSColor.textBackgroundColor())
		textView.setInsertionPointColor_(NSColor.textColor())
		textView.setDelegate_(self)
		scroll.setDocumentView_(textView)

		self.window, self.textView, self.storage = window, textView, storage
		window.setDelegate_(self)

		self.refreshSources()
		self.restoreState()
		self.updateValueLabels()
		self.buildSidebar()
		self.buildFeaturesMenu()
		self.buildSampleMenu()
		self.relayout()
		window.makeKeyAndOrderFront_(None)
		window.makeFirstResponder_(textView)
		self.refreshRows()

	@objc.python_method
	def buildBar(self, content, width, height):
		"""Size, leading, styles, alignment, features and sample texts, in a row across the top.

		Returns the least width the row needs: the sliders go when the window
		is narrow, the numbers beside them stay.
		"""
		small = NSFont.smallSystemFontSize()
		bar = NSView.alloc().initWithFrame_(NSMakeRect(0, height - BAR, width, BAR))
		bar.setAutoresizingMask_(WIDTH_SIZABLE | STICK_TO_TOP)
		content.addSubview_(bar)
		line = NSBox.alloc().initWithFrame_(NSMakeRect(0, height - BAR - 1, width, 1))
		line.setBoxType_(BOX_SEPARATOR)
		line.setAutoresizingMask_(WIDTH_SIZABLE | STICK_TO_TOP)
		content.addSubview_(line)
		self.bar, self.barItems, self.tools = bar, [], {}
		within, between = 6.0, 16.0  # gaps inside a group of controls and between groups

		def place(view, viewWidth, viewHeight, gap, optional=False):
			view.setFrame_(NSMakeRect(0, round((BAR - viewHeight) / 2.0), viewWidth, viewHeight))
			bar.addSubview_(view)
			self.barItems.append((view, gap, optional))
			return view

		def label(text):
			field = NSTextField.labelWithString_(text)
			field.setFont_(NSFont.systemFontOfSize_(small))
			field.setTextColor_(NSColor.secondaryLabelColor())
			field.sizeToFit()
			size = field.frame().size
			return place(field, size.width, size.height, within)

		def slider(sliderWidth, low, high, action):
			control = NSSlider.alloc().initWithFrame_(NSMakeRect(0, 0, sliderWidth, 20))
			control.setControlSize_(CONTROL_SMALL)
			control.setMinValue_(low)
			control.setMaxValue_(high)
			control.setContinuous_(True)
			control.setRefusesFirstResponder_(True)
			control.setTarget_(self)
			control.setAction_(action)
			return place(control, sliderWidth, 20.0, within, True)

		def number(name, numberWidth, action):
			holder = FontMixerNumber.alloc().initWithFrame_(NSMakeRect(0, 0, numberWidth, 26))
			field = NSTextField.alloc().initWithFrame_(NSMakeRect(5, 4, numberWidth - ARROWS - 8, 17))
			field.setBezeled_(False)
			field.setDrawsBackground_(False)
			field.setEditable_(True)
			field.setSelectable_(True)
			field.setFocusRingType_(1)  # none: the frame around it is drawn by the holder
			field.setFont_(NSFont.monospacedDigitSystemFontOfSize_weight_(12.0, 0.0))
			field.setAlignment_(ALIGNMENTS[2])
			field.cell().setSendsActionOnEndEditing_(True)
			field.cell().setScrollable_(True)
			field.setTarget_(self)
			field.setAction_(action)
			field.setDelegate_(self)
			holder.addSubview_(field)
			holder.field, holder.name, holder.mixer = field, name, self
			place(holder, numberWidth, 26.0, between)
			return field

		def tool(kind, gap):
			button = FontMixerTool.alloc().initWithFrame_(NSMakeRect(0, 0, TOOL, TOOL))
			button.kind, button.mixer = kind, self
			button.on, button.enabled, button.hovered = False, True, False
			self.tools[kind] = place(button, TOOL, TOOL, gap)

		def menu(title, menuWidth, gap):
			button = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, menuWidth, 24), True)
			button.setControlSize_(CONTROL_SMALL)
			button.setFont_(NSFont.systemFontOfSize_(small))
			button.setRefusesFirstResponder_(True)
			button.addItemWithTitle_(title)  # a pull-down shows its first item as its title
			return place(button, menuWidth, 24.0, gap)

		label("Size")
		self.sizeSlider = slider(90.0, MIN_SIZE, SLIDER_MAX_SIZE, "sizeChanged:")
		self.sizeField = number("size", SIZE_FIELD, "sizeTyped:")
		label("Leading")
		self.leadingSlider = slider(80.0, MIN_LEADING, MAX_LEADING, "leadingChanged:")
		self.leadingField = number("leading", 60.0, "leadingTyped:")

		for kind in ("bold", "italic", "strike", "underline"):
			tool(kind, 2.0 if kind != "underline" else 8.0)
		rule = NSBox.alloc().initWithFrame_(NSMakeRect(0, 0, 1, 22))
		rule.setBoxType_(BOX_SEPARATOR)
		place(rule, 1.0, 22.0, 8.0)
		for kind in ALIGNMENT_TOOLS:
			tool(kind, 2.0 if kind != ALIGNMENT_TOOLS[-1] else between)

		self.featuresButton = menu("Features", 92.0, within + 2.0)
		self.sampleButton = menu("Sample text", 112.0, PAD)
		return PAD + sum(view.frame().size.width + gap for view, gap, optional in self.barItems if not optional)

	@objc.python_method
	def layoutBar(self):
		"""Line the controls up from the left; the sliders only when there is room for them."""
		if self.bar is None:
			return
		everything = PAD + sum(view.frame().size.width + gap for view, gap, optional in self.barItems)
		roomy = self.bar.frame().size.width >= everything
		x = PAD
		for view, gap, optional in self.barItems:
			view.setHidden_(optional and not roomy)
			if optional and not roomy:
				continue
			view.setFrameOrigin_((x, view.frame().origin.y))
			x += view.frame().size.width + gap

	def windowDidResize_(self, notification):
		try:
			self.layoutBar()
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def close(self):
		if self.window is not None:
			self.window.close()  # windowWillClose_ does the rest

	def windowWillClose_(self, notification):
		try:
			self.saveState()
		except Exception:
			print(traceback.format_exc())
		layoutManager = self.textView.layoutManager() if self.textView is not None else None
		if layoutManager is not None:
			layoutManager.mixer = None
		for view in list(self.rows.values()) + [heading for heading, faces in self.headings.values()] + list(self.tools.values()):
			view.mixer = None
		for field in (self.sizeField, self.leadingField):
			if field is not None:
				field.setDelegate_(None)
				field.superview().mixer = None
		if self.textView is not None:
			self.textView.setDelegate_(None)
		if self.window is not None:
			self.window.setDelegate_(None)
		self.window = self.textView = self.storage = self.sidebar = None
		self.sizeSlider = self.sizeField = self.leadingSlider = self.leadingField = None
		self.bar, self.barItems, self.tools = None, [], {}
		self.featuresButton = self.sampleButton = None
		self.featureTags = None
		self.sources, self.order, self.rows, self.headings, self.signature = {}, [], {}, {}, None
		self.items, self.kerns, self.laidOut = [], [], None
		self.units, self.widths, self.lineItems = (), [], []
		if self.onClose is not None:
			self.onClose()

	# ---- state between sessions -------------------------------------------

	@objc.python_method
	def saveState(self):
		storage = self.storage
		length = storage.length()
		runs = []
		index = 0
		while index < length:
			value, effective = storage.attribute_atIndex_longestEffectiveRange_inRange_(STYLE, index, None, NSMakeRange(index, length - index))
			if value:
				runs.append([int(effective.location), int(effective.length), str(value)])
			index = effective.location + max(effective.length, 1)
		lines = []
		for attribute, letter in LINES:
			index = 0
			while index < length:
				value, effective = storage.attribute_atIndex_longestEffectiveRange_inRange_(attribute, index, None, NSMakeRange(index, length - index))
				if value:
					lines.append([int(effective.location), int(effective.length), letter])
				index = effective.location + max(effective.length, 1)
		Glyphs.defaults[PREF_TEXT] = str(storage.string())
		Glyphs.defaults[PREF_RUNS] = runs
		Glyphs.defaults[PREF_LINES] = lines
		Glyphs.defaults[PREF_SIZE] = float(self.size)
		Glyphs.defaults[PREF_LEADING] = float(self.leading)
		Glyphs.defaults[PREF_ALIGNMENT] = int(self.alignment)
		Glyphs.defaults[PREF_FEATURES] = sorted(self.features)
		Glyphs.defaults[PREF_FOLDED] = dict((name, bool(folded)) for name, folded in self.folded.items())

	@objc.python_method
	def restoreState(self):
		def number(key, default, low, high):
			try:
				value = float(Glyphs.defaults[key])
			except Exception:
				value = default
			if not math.isfinite(value):
				value = default
			return min(max(value, low), high) if high is not None else max(value, low)

		self.size = number(PREF_SIZE, DEFAULT_SIZE, MIN_SIZE, None)
		self.leading = round(number(PREF_LEADING, DEFAULT_LEADING, MIN_LEADING, MAX_LEADING), 2)  # saved as a short float
		self.alignment = int(number(PREF_ALIGNMENT, 0, 0, len(ALIGNMENTS) - 1))
		features = Glyphs.defaults[PREF_FEATURES]
		self.features = set(str(tag) for tag in features) if features is not None else set(DEFAULT_FEATURES)
		try:
			self.folded = dict((str(name), bool(folded)) for name, folded in (Glyphs.defaults[PREF_FOLDED] or {}).items())
		except Exception:
			self.folded = {}
		text = Glyphs.defaults[PREF_TEXT]
		runs = Glyphs.defaults[PREF_RUNS] or []
		if not text:
			text, runs = DEFAULT_TEXT, []
			front = Glyphs.font
			if front is not None and front.currentTab is not None and front.currentTab.text:
				text = front.currentTab.text
		storage = self.storage
		storage.replaceCharactersInRange_withString_(NSMakeRange(0, storage.length()), text)
		length = storage.length()
		for run in runs:
			try:
				location, count, key = int(run[0]), int(run[1]), str(run[2])
				if 0 <= location and location + count <= length:
					storage.addAttribute_value_range_(STYLE, key, NSMakeRange(location, count))
			except Exception:
				pass
		letters = dict((letter, attribute) for attribute, letter in LINES)
		for run in (Glyphs.defaults[PREF_LINES] or []) if runs else []:
			try:
				location, count, attribute = int(run[0]), int(run[1]), letters[str(run[2])]
				if 0 <= location and location + count <= length:
					storage.addAttribute_value_range_(attribute, True, NSMakeRange(location, count))
			except Exception:
				pass

	# ---- sources ----------------------------------------------------------

	@objc.python_method
	def refreshSources(self):
		"""Follow the fonts that are open. Returns True if anything to draw changed."""
		fonts = [f for f in Glyphs.fonts if f is not None]
		labels = fontLabels(fonts)
		changed = False
		order = []
		for font, label in zip(fonts, labels):
			key = fontKey(font)
			source = self.sources.get(key)
			if source is None or source.font != font:
				source = self.sources[key] = Source(font, key)
				changed = True
			source.label = label
			if source.changed():
				source.flush()
				changed = True
			order.append(key)
		for key in [k for k in self.sources if k not in order]:
			del self.sources[key]
			changed = True
		if order != self.order:
			self.order = order
			changed = True
		return changed

	@objc.python_method
	def defaultStyle(self):
		"""The master in use in the font in front, for text that has no style of its own."""
		if not self.order:
			return None
		source = self.sources[self.order[0]]
		front = Glyphs.font
		if front is not None:
			source = self.sources.get(fontKey(front), source)
		masters = source.font.masters
		try:
			master = masters[source.font.masterIndex]
		except Exception:
			master = masters[0]
		return "%s\t%s" % (source.key, master.id)

	@objc.python_method
	def resolve(self, style, cache):
		"""(source, face, scale, canonical style) for a style, or None with no fonts open."""
		if style in cache:
			return cache[style]
		result = None
		for candidate in (style, self.defaultStyle()):
			if not candidate or "\t" not in candidate:
				continue
			key, face = candidate.rsplit("\t", 1)
			source = self.sources.get(key)
			if source is None:
				continue
			if not source.hasFace(face):
				if not source.masters:
					continue
				face = source.masters[0][0]
			result = (source, face, self.size / source.upm, "%s\t%s" % (key, face))
			break
		cache[style] = result
		return result

	@objc.python_method
	def tick(self, interface=False):
		"""Look at the fonts again and redraw if they changed."""
		if self.window is None:
			return
		changed = self.refreshSources()
		if interface and not self.window.isKeyWindow():
			# The font being worked on changes while it is dragged, before Glyphs
			# stamps the glyph as changed: read it again every time.
			front = Glyphs.font
			source = self.sources.get(fontKey(front)) if front is not None else None
			if source is not None:
				source.flush()
				changed = True
		if changed:
			if self.sidebarGroups() != self.signature:
				self.buildSidebar()
			if self.allFeatureTags() != self.featureTags:
				self.buildFeaturesMenu()
			self.relayout()
			self.refreshRows()

	# ---- layout and drawing -----------------------------------------------

	@objc.python_method
	def lineHeight(self):
		return float(round(self.size * self.leading))

	@objc.python_method
	def baseline(self):
		"""From the top of a line to its baseline."""
		return self.lineHeight() - self.size * DESCENT

	@objc.python_method
	def baseAttributes(self):
		paragraph = NSMutableParagraphStyle.alloc().init()
		lineHeight = self.lineHeight()
		paragraph.setMinimumLineHeight_(lineHeight)
		paragraph.setMaximumLineHeight_(lineHeight)
		paragraph.setAlignment_(ALIGNMENTS[self.alignment])
		return {
			NSFontAttributeName: NSFont.userFixedPitchFontOfSize_(1.0),
			NSParagraphStyleAttributeName: paragraph,
			NSLigatureAttributeName: 0,
		}

	@objc.python_method
	def standInAdvance(self, character):
		try:
			return self.advances[character]
		except KeyError:
			if 0xD800 <= character <= 0xDFFF:
				return 0.6  # half of a pair: no advance of its own worth measuring
			string = NSAttributedString.alloc().initWithString_attributes_(chr(character), {NSFontAttributeName: NSFont.userFixedPitchFontOfSize_(1.0)})
			advance = self.advances[character] = float(string.size().width)
			return advance

	@objc.python_method
	def relayout(self):
		"""Give every character the advance of its Glyphs layer and remember what to draw."""
		textView, storage = self.textView, self.storage
		length = storage.length()
		units = struct.unpack("<%dH" % length, str(storage.string()).encode("utf-16-le", "surrogatepass")) if length else ()
		default = self.defaultStyle()

		styles = [None] * length
		unstyled = []
		index = 0
		while index < length:
			value, effective = storage.attribute_atIndex_longestEffectiveRange_inRange_(STYLE, index, None, NSMakeRange(index, length - index))
			style = str(value) if value else None
			if style is None:
				style = default
				unstyled.append(effective)
			end = effective.location + max(effective.length, 1)
			for position in range(index, min(end, length)):
				styles[position] = style
			index = end

		def flagged(attribute):
			"""Per character: True where the text carries the attribute."""
			flags = [False] * length
			index = 0
			while index < length:
				value, effective = storage.attribute_atIndex_longestEffectiveRange_inRange_(attribute, index, None, NSMakeRange(index, length - index))
				end = effective.location + max(effective.length, 1)
				if value:
					for position in range(index, min(end, length)):
						flags[position] = True
				index = end
			return flags

		underlined, struck = flagged(UNDERLINE), flagged(STRIKE)

		# What to draw goes on the first character of each group of characters
		# that becomes glyphs together; the advance of the group is shared out
		# among its characters, so the cursor steps through a ligature.
		resolved = {}
		items = [None] * length
		kerns = [None] * length
		widths = [0.0] * length
		lineItems = [None] * length
		missingAdvance = self.size * MISSING_ADVANCE
		index = 0
		while index < length:
			if units[index] in LINE_BREAKS:
				index += 1
				continue
			# A run: neighbouring characters set in the same face of the same font.
			found = self.resolve(styles[index], resolved)
			canonical = found[3] if found is not None else None
			end = index + 1
			while end < length and units[end] not in LINE_BREAKS:
				other = self.resolve(styles[end], resolved)
				if (other[3] if other is not None else None) != canonical:
					break
				end += 1
			if found is None:
				for position in range(index, end):
					items[position] = (self.size / 1000.0, [(NO_GLYPH, 0.0)])
					kerns[position] = round(missingAdvance - self.standInAdvance(units[position]), 3)
					widths[position] = missingAdvance
				index = end
				continue
			source, face, scale, canonical = found
			enabled = tuple(tag for tag in source.tags if tag in self.features)
			clusters = source.clusters(units, index, end, enabled, end == length)
			sequence = [name for cluster in clusters for name in cluster[2]]
			glyph = 0
			for first, last, names in clusters:
				x = 0.0
				drawing = []
				for name in names:
					glyph += 1
					layer = source.layer(face, name) if name else None
					if layer is None:
						# What the font itself shows for a character it does not have.
						layer = source.layer(face, NOTDEF)
						if layer is None:
							drawing.append((NO_GLYPH, x))
							x += missingAdvance
						else:
							drawing.append((layer[0], x))
							x += layer[1] * scale
						continue
					drawing.append((layer[0], x))
					advance = layer[1]
					# Kerning only exists inside one face of one font.
					if glyph < len(sequence) and sequence[glyph]:
						advance += source.pair(face, name, sequence[glyph])
					x += advance * scale
				items[first] = (scale, drawing)
				share = x / max(last - first, 1)
				for position in range(first, last):
					kerns[position] = round(share - self.standInAdvance(units[position]), 3)
					widths[position] = share
			# Underline and strikeout sit where the Font Info of the face puts them.
			if any(underlined[index:end]) or any(struck[index:end]):
				top, thickness, strikeTop, strikeThickness = source.lines(face)
				under = (top * scale, max(thickness * scale, 0.5))
				through = (strikeTop * scale, max(strikeThickness * scale, 0.5))
				for position in range(index, end):
					if underlined[position] or struck[position]:
						lineItems[position] = (under if underlined[position] else None, through if struck[position] else None)
			index = end

		settings = (self.size, self.leading, self.alignment)
		if kerns != self.kerns or unstyled or self.laidOut != settings:
			base = self.baseAttributes()
			typing = dict(textView.typingAttributes() or {})
			full = NSMakeRange(0, length)
			storage.beginEditing()
			for name, value in base.items():
				storage.addAttribute_value_range_(name, value, full)
			if default:
				for effective in unstyled:
					storage.addAttribute_value_range_(STYLE, default, effective)
			storage.removeAttribute_range_(NSKernAttributeName, full)
			start = 0
			for index in range(1, length + 1):
				if index == length or kerns[index] != kerns[start]:
					if kerns[start] is not None:
						storage.addAttribute_value_range_(NSKernAttributeName, kerns[start], NSMakeRange(start, index - start))
					start = index
			storage.endEditing()
			# Editing the storage resets what the next typed character will look like.
			typing.update(base)
			typing.pop(NSKernAttributeName, None)
			if not typing.get(STYLE) and default:
				typing[STYLE] = default
			textView.setTypingAttributes_(typing)
			# With tight leading the first line needs room above for its ascenders.
			textView.setTextContainerInset_((TEXT_INSET[0], TEXT_INSET[1] + max(0.0, self.size - self.baseline())))
			self.laidOut = settings
		self.items, self.kerns = items, kerns
		self.units, self.widths, self.lineItems = units, widths, lineItems
		textView.setNeedsDisplay_(True)

	@objc.python_method
	def drawGlyphs(self, layoutManager, glyphRange, origin):
		items = self.items
		count = len(items)
		size = self.size
		baseline = self.baseline()
		NSColor.textColor().set()
		glyph = glyphRange.location
		end = glyph + glyphRange.length
		while glyph < end:
			rect, lineRange = layoutManager.lineFragmentRectForGlyphAtIndex_effectiveRange_(glyph, None)
			lineEnd = min(end, lineRange.location + lineRange.length)
			x0 = origin.x + rect.origin.x
			y = origin.y + rect.origin.y + baseline
			for index in range(glyph, lineEnd):
				character = layoutManager.characterIndexForGlyphAtIndex_(index)
				if character >= count or items[character] is None:
					continue
				scale, drawing = items[character]
				start = x0 + layoutManager.locationForGlyphAtIndex_(index).x
				for outline, offset in drawing:
					x = start + offset
					if outline is NO_GLYPH:
						NSColor.tertiaryLabelColor().set()
						box = NSBezierPath.bezierPathWithRect_(NSMakeRect(x + size * 0.07, y - size * 0.68, size * 0.36, size * 0.68))
						box.setLineWidth_(1.0)
						box.stroke()
						NSColor.textColor().set()
					elif outline is not None:
						transform = NSAffineTransform.transform()
						transform.translateXBy_yBy_(x, y)
						transform.scaleXBy_yBy_(scale, -scale)  # the text view is flipped
						transform.transformBezierPath_(outline).fill()
			self.drawLines(layoutManager, glyph, lineEnd, lineRange, x0, y)
			glyph = max(lineEnd, glyph + 1)

	@objc.python_method
	def drawLines(self, layoutManager, start, end, lineRange, x0, y):
		"""Underline and strikeout of the glyphs start..end, which are on one line with its baseline at y."""
		lineItems, widths, units = self.lineItems, self.widths, self.units
		count = len(lineItems)
		lineEnd = lineRange.location + lineRange.length
		# The spaces a line ends with are not underlined, as nothing is in the margin.
		last = lineEnd
		while last > lineRange.location:
			character = layoutManager.characterIndexForGlyphAtIndex_(last - 1)
			if character < count and units[character] not in LINE_BREAKS and units[character] != 0x20:
				break
			last -= 1
		end = min(end, last)
		for which in (0, 1):
			open_ = None  # [line, from x, to x] of the stretch being gathered
			for index in range(start, end + 1):
				line = None
				if index < end:
					character = layoutManager.characterIndexForGlyphAtIndex_(index)
					if character < count and lineItems[character] is not None:
						line = lineItems[character][which]
				if line is not None:
					left = x0 + layoutManager.locationForGlyphAtIndex_(index).x
					if index + 1 < lineEnd:
						right = x0 + layoutManager.locationForGlyphAtIndex_(index + 1).x
					else:
						right = left + widths[character]
					if right < left:
						right = left + widths[character]
					if open_ is not None and open_[0] == line and abs(open_[2] - left) < 0.01:
						open_[2] = right
						continue
				if open_ is not None:
					top, thickness = open_[0]
					NSBezierPath.fillRect_(NSMakeRect(open_[1], y - top, open_[2] - open_[1], thickness))
					open_ = None
				if line is not None:
					open_ = [line, left, right]

	# ---- text view delegate -----------------------------------------------

	def textDidChange_(self, notification):
		try:
			self.relayout()
			self.refreshRows()
		except Exception:
			print(traceback.format_exc())

	def textViewDidChangeSelection_(self, notification):
		try:
			self.refreshRows()
		except Exception:
			print(traceback.format_exc())

	# ---- sidebar: fonts, masters, instances -------------------------------

	@objc.python_method
	def sidebarGroups(self):
		"""Per font: its key, its label and the (style, name) of its masters and of its instances."""
		groups = []
		for key in self.order:
			source = self.sources[key]
			masters = [("%s\t%s" % (key, face), name) for face, name in source.masters]
			instances = [("%s\t%s" % (key, instance[0]), instance[1]) for instance in source.instances]
			groups.append((key, source.label, masters, instances))
		return groups

	@objc.python_method
	def isFolded(self, name):
		"""Fonts and masters start open; instances, which tend to be many, start folded."""
		folded = self.folded.get(name)
		if folded is None:
			return name.endswith("\t" + INSTANCES)
		return bool(folded)

	@objc.python_method
	def headingClicked(self, name):
		try:
			self.folded[name] = not self.isFolded(name)
			self.buildSidebar()
			self.refreshRows()
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def buildSidebar(self):
		groups = self.sidebarGroups()
		self.signature = groups
		for view in list(self.rows.values()) + [heading for heading, faces in self.headings.values()]:
			view.mixer = None
		self.rows, self.headings = {}, {}
		right = SIDEBAR - PAD
		content = FontMixerFlippedView.alloc().initWithFrame_(NSMakeRect(0, 0, SIDEBAR, 10))
		y = PAD - 6

		def heading(name, title, major, faces, x, height):
			view = FontMixerHeading.alloc().initWithFrame_(NSMakeRect(x, y, right - x, height))
			view.identity, view.title, view.major, view.mixer = name, title, major, self
			view.folded = self.isFolded(name)
			view.detail, view.active = "", False
			if major:
				view.setToolTip_(title)
			content.addSubview_(view)
			self.headings[name] = (view, faces)
			return view.folded

		left = PAD - 4.0
		for position, (key, label, masters, instances) in enumerate(groups):
			if position:
				line = NSBox.alloc().initWithFrame_(NSMakeRect(PAD, y, right - PAD, 1))
				line.setBoxType_(BOX_SEPARATOR)
				content.addSubview_(line)
				y += GROUP_GAP - 4
			# The font, and under it its masters and its instances; each can be folded away.
			if not heading(key, label, True, masters + instances, left, TITLE):
				y += TITLE - 2
				for group, caption, faces in ((MASTERS, "MASTERS", masters), (INSTANCES, "INSTANCES", instances)):
					if not faces:
						continue
					if heading("%s\t%s" % (key, group), caption, False, faces, left + INDENT, SUBTITLE):
						y += SUBTITLE
						continue
					y += SUBTITLE - 1
					for style, title in faces:
						x = left + INDENT + 8.0
						row = FontMixerRow.alloc().initWithFrame_(NSMakeRect(x, y, right - x, ROW - 1))
						row.title, row.style, row.mixer = title, style, self
						row.selected = row.hovered = False
						row.setToolTip_(title)
						content.addSubview_(row)
						self.rows[style] = row
						y += ROW
					y += 3
				y += GROUP_GAP - 4
			else:
				y += TITLE + 4
		if not groups:
			field = NSTextField.labelWithString_("Open a font in Glyphs to start.")
			field.setFont_(NSFont.systemFontOfSize_(NSFont.smallSystemFontSize()))
			field.setTextColor_(NSColor.tertiaryLabelColor())
			field.setFrame_(NSMakeRect(PAD, y + 6, right - PAD, 18))
			content.addSubview_(field)
			y += 28
		content.setFrameSize_((SIDEBAR, y + PAD - 4))
		# Folding rebuilds the list: stay where it was scrolled to.
		clip = self.sidebar.contentView()
		scrolled = clip.bounds().origin.y if self.sidebar.documentView() is not None else 0.0
		self.sidebar.setDocumentView_(content)
		scrolled = max(0.0, min(scrolled, content.frame().size.height - clip.bounds().size.height))
		clip.scrollToPoint_((0.0, scrolled))
		self.sidebar.reflectScrolledClipView_(clip)

	@objc.python_method
	def currentStyle(self):
		"""The style of the selection, or of what would be typed at the cursor."""
		textView, storage = self.textView, self.storage
		selection = textView.selectedRange()
		style = None
		if selection.length > 0 and selection.location < storage.length():
			value = storage.attribute_atIndex_effectiveRange_(STYLE, selection.location, None)
			style = value[0] if isinstance(value, tuple) else value
		else:
			style = (textView.typingAttributes() or {}).get(STYLE)
		found = self.resolve(str(style) if style else None, {})
		return found[3] if found is not None else None

	@objc.python_method
	def refreshRows(self):
		if self.window is None:
			return
		current = self.currentStyle()
		for style, row in self.rows.items():
			row.select(style == current)
		# A folded heading says which of its faces is in use, or how many it holds.
		for heading, faces in self.headings.values():
			used = [title for style, title in faces if style == current]
			if not heading.folded:
				heading.show("", False)
			elif used:
				heading.show(used[0], True)
			else:
				heading.show("" if heading.major else "%d" % len(faces), False)
		self.refreshTools(current)

	# ---- bold and italic: the style links of Font Info ---------------------

	@objc.python_method
	def linkTable(self):
		"""(family, base style, bold, italic) -> [styles], for the instances of the open fonts.

		Font Info > Exports links an instance to a base style as its bold, its
		italic or its bold italic; with no style named, the base is Regular.
		"""
		table = {}
		for key in self.order:
			for face, name, axes, family, bold, italic, link in self.sources[key].instances:
				base = link or (REGULAR if bold or italic else name)
				table.setdefault((family, base, bold, italic), []).append("%s\t%s" % (key, face))
		return table

	@objc.python_method
	def linkOf(self, style):
		"""(family, base style, bold, italic) of a style, or None if it takes no part in the links."""
		found = self.resolve(style, {})
		if found is None:
			return None
		source, face = found[0], found[1]
		if face.startswith(INSTANCE):
			matches = [instance for instance in source.instances if instance[0] == face]
		else:
			# A master stands for the instance that sits on it, if there is one.
			axes = source.masterAxes.get(face)
			matches = [instance for instance in source.instances if instance[2] == axes]
		if not matches:
			return None
		face, name, axes, family, bold, italic, link = matches[0]
		return (family, link or (REGULAR if bold or italic else name), bold, italic)

	@objc.python_method
	def linked(self, style, table, bold=None, italic=None):
		"""The style that is to this one its bold or italic (or what it is the bold or italic of)."""
		link = self.linkOf(style)
		if link is None:
			return None
		family, base = link[0], link[1]
		wanted = (link[2] if bold is None else bold, link[3] if italic is None else italic)
		candidates = table.get((family, base) + wanted)
		if not candidates:
			# The italic may be a file with a family name of its own: take it if it is the only candidate.
			candidates = [found for key, styles in table.items() if key[1] == base and key[2:] == wanted for found in styles]
			if len(candidates) != 1:
				return None
		# Two open files can hold the same family: the file the text is already in comes first.
		font = self.resolve(style, {})[3].rsplit("\t", 1)[0]
		for candidate in candidates:
			if candidate.rsplit("\t", 1)[0] == font:
				return candidate
		return candidates[0]

	@objc.python_method
	def selectedRuns(self, attribute):
		"""[(range, value)] for the stretches of the selection with one value of an attribute."""
		storage, selection = self.storage, self.textView.selectedRange()
		runs = []
		index, end = selection.location, selection.location + selection.length
		while index < end:
			value, effective = storage.attribute_atIndex_longestEffectiveRange_inRange_(attribute, index, None, NSMakeRange(index, end - index))
			runs.append((effective, value))
			index = effective.location + max(effective.length, 1)
		return runs

	@objc.python_method
	def toggleTrait(self, trait):
		"""Bold or italic, on or off, through the style links: for the selection or for what is typed next."""
		textView = self.textView
		table = self.linkTable()
		position = 2 if trait == "bold" else 3
		selection = textView.selectedRange()
		if selection.length > 0:
			runs = [(effective, str(value) if value else None) for effective, value in self.selectedRuns(STYLE)]
		else:
			style = (textView.typingAttributes() or {}).get(STYLE)
			runs = [(None, str(style) if style else None)]
		links = [self.linkOf(style) for effective, style in runs]
		# As in a word processor: if all of it is bold already it stops being so, else all becomes bold.
		turnOn = not all(link is not None and link[position] for link in links)
		changed = False
		for effective, style in runs:
			target = self.linked(style, table, **{trait: turnOn})
			if target is None:
				continue
			if effective is None:
				typing = dict(textView.typingAttributes() or {})
				typing[STYLE] = target
				textView.setTypingAttributes_(typing)
			else:
				self.storage.addAttribute_value_range_(STYLE, target, effective)
				changed = True
		if changed:
			self.relayout()
			textView.setSelectedRange_(selection)

	@objc.python_method
	def toggleLine(self, attribute):
		"""Underline or strikeout, on or off: for the selection or for what is typed next."""
		textView, storage = self.textView, self.storage
		selection = textView.selectedRange()
		if selection.length > 0:
			if all(value for effective, value in self.selectedRuns(attribute)):
				storage.removeAttribute_range_(attribute, selection)
			else:
				storage.addAttribute_value_range_(attribute, True, selection)
			self.relayout()
			textView.setSelectedRange_(selection)
		else:
			typing = dict(textView.typingAttributes() or {})
			if typing.get(attribute):
				del typing[attribute]
			else:
				typing[attribute] = True
			textView.setTypingAttributes_(typing)

	@objc.python_method
	def toolClicked(self, kind):
		try:
			if kind in ("bold", "italic"):
				self.toggleTrait(kind)
			elif kind == "underline":
				self.toggleLine(UNDERLINE)
			elif kind == "strike":
				self.toggleLine(STRIKE)
			elif kind in ALIGNMENT_TOOLS:
				self.alignment = ALIGNMENT_TOOLS.index(kind)
				self.relayout()
			self.window.makeFirstResponder_(self.textView)
			self.refreshRows()
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def refreshTools(self, current):
		"""Show on the buttons of the bar what holds where the cursor is."""
		if not self.tools:
			return
		table = self.linkTable()
		link = self.linkOf(current) if current else None
		for kind, position in (("bold", 2), ("italic", 3)):
			on = bool(link is not None and link[position])
			enabled = bool(current) and self.linked(current, table, **{kind: not on}) is not None
			tip = TOOL_TIPS[kind]
			if not enabled:
				tip += ": Font Info > Exports links no %s style to this one" % ("regular" if on else kind)
			self.tools[kind].show(on, enabled, tip)
		textView, storage = self.textView, self.storage
		selection = textView.selectedRange()
		for kind, attribute in (("underline", UNDERLINE), ("strike", STRIKE)):
			if selection.length > 0 and selection.location < storage.length():
				value = storage.attribute_atIndex_effectiveRange_(attribute, selection.location, None)
				value = value[0] if isinstance(value, tuple) else value
			else:
				value = (textView.typingAttributes() or {}).get(attribute)
			self.tools[kind].show(bool(value), True, TOOL_TIPS[kind])
		for index, kind in enumerate(ALIGNMENT_TOOLS):
			self.tools[kind].show(index == self.alignment, True, TOOL_TIPS[kind])

	@objc.python_method
	def faceClicked(self, style):
		"""Set the selection in a master or instance; with no selection, what is typed next."""
		try:
			textView = self.textView
			selection = textView.selectedRange()
			if selection.length > 0:
				self.storage.addAttribute_value_range_(STYLE, style, selection)
				self.relayout()
				textView.setSelectedRange_(selection)
			else:
				typing = dict(textView.typingAttributes() or {})
				typing[STYLE] = style
				textView.setTypingAttributes_(typing)
			self.window.makeFirstResponder_(textView)
			self.refreshRows()
		except Exception:
			print(traceback.format_exc())

	# ---- controls ---------------------------------------------------------

	@objc.python_method
	def allFeatureTags(self):
		"""The features of the open fonts, in the order they are met."""
		tags = []
		for key in self.order:
			for tag in self.sources[key].tags:
				if tag not in tags:
					tags.append(tag)
		return tags

	@objc.python_method
	def buildFeaturesMenu(self):
		button = self.featuresButton
		tags = self.allFeatureTags()
		self.featureTags = tags
		button.removeAllItems()
		button.addItemWithTitle_("Features")  # a pull-down shows its first item as its title
		active = [tag for tag in tags if tag in self.features]
		if CoreText is None:
			tip = "Features need the fontTools module (Glyphs > Settings > Addons > Modules)."
		elif not tags:
			tip = "The open fonts have no features."
		else:
			tip = "On: " + (", ".join(active) if active else "none")
		button.setToolTip_(tip)
		button.setEnabled_(bool(tags) and CoreText is not None)
		for tag in tags:
			item = button.menu().addItemWithTitle_action_keyEquivalent_(tag, "featureToggled:", "")
			item.setTarget_(self)
			item.setState_(STATE_ON if tag in self.features else STATE_OFF)

	@objc.python_method
	def buildSampleMenu(self):
		"""Pangrams by language, and the proofing texts of the texts folder."""
		button = self.sampleButton
		button.removeAllItems()
		button.addItemWithTitle_("Sample text")
		button.setToolTip_("Replaces the selection, or goes in at the cursor")

		def add(menu, title, text):
			item = menu.addItemWithTitle_action_keyEquivalent_(title, "sampleChosen:", "")
			item.setTarget_(self)
			item.setRepresentedObject_(text)

		pangrams = NSMenu.alloc().initWithTitle_("Pangrams")
		add(pangrams, "All languages", allPangrams())
		pangrams.addItem_(NSMenuItem.separatorItem())
		for language, text in PANGRAMS:
			add(pangrams, language, text)
		button.menu().addItemWithTitle_action_keyEquivalent_("Pangrams", None, "").setSubmenu_(pangrams)
		texts = proofingTexts()
		if texts:
			button.menu().addItem_(NSMenuItem.separatorItem())
			for title, text in texts:
				add(button.menu(), title, text)

	def sampleChosen_(self, sender):
		"""Like typing it: in place of the selection, in the face in use there."""
		try:
			text = sender.representedObject()
			textView = self.textView
			if not text or textView is None:
				return
			self.window.makeFirstResponder_(textView)
			textView.insertText_replacementRange_(text, textView.selectedRange())
			textView.scrollRangeToVisible_(textView.selectedRange())
		except Exception:
			print(traceback.format_exc())

	def featureToggled_(self, sender):
		try:
			tag = str(sender.title())
			if tag in self.features:
				self.features.discard(tag)
			else:
				self.features.add(tag)
			self.buildFeaturesMenu()
			self.relayout()
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def setSize(self, value):
		self.size = float(max(round(value), MIN_SIZE))  # no upper limit
		self.updateValueLabels()
		self.relayout()

	@objc.python_method
	def setLeading(self, value):
		self.leading = min(max(round(value * 100.0) / 100.0, MIN_LEADING), MAX_LEADING)
		self.updateValueLabels()
		self.relayout()

	@objc.python_method
	def stepNumber(self, name, steps):
		"""The arrows of a number field, or the arrow keys inside it."""
		try:
			if name == "size":
				self.setSize(self.size + steps)
			else:
				self.setLeading(round(self.leading / LEADING_STEP + steps) * LEADING_STEP)
		except Exception:
			print(traceback.format_exc())

	def sizeChanged_(self, sender):
		try:
			self.setSize(sender.doubleValue())
		except Exception:
			print(traceback.format_exc())

	def leadingChanged_(self, sender):
		try:
			self.setLeading(round(sender.doubleValue() / LEADING_STEP) * LEADING_STEP)
		except Exception:
			print(traceback.format_exc())

	@objc.python_method
	def typed(self, sender, apply):
		"""A number was typed in a field: use it if it is one, and go back to the text."""
		try:
			try:
				value = float(str(sender.stringValue()).strip().replace(",", "."))
			except ValueError:
				value = None
			if value is not None and not math.isfinite(value):
				value = None  # "inf" and "nan" read as numbers
			if value is not None:
				apply(value)
			else:
				self.updateValueLabels()  # put back what was there
			if self.window is not None and self.window.firstResponder() == self.window:
				self.window.makeFirstResponder_(self.textView)
		except Exception:
			print(traceback.format_exc())

	def sizeTyped_(self, sender):
		self.typed(sender, self.setSize)

	def leadingTyped_(self, sender):
		self.typed(sender, self.setLeading)

	def control_textView_doCommandBySelector_(self, control, fieldEditor, selector):
		"""In a number field, the up and down keys step the number."""
		try:
			steps = {"moveUp:": 1, "moveDown:": -1, "moveUpAndModifySelection:": 10, "moveDownAndModifySelection:": -10}.get(str(selector))
			if steps is None or control not in (self.sizeField, self.leadingField):
				return False
			control.abortEditing()
			self.stepNumber("size" if control == self.sizeField else "leading", steps)
			control.selectText_(None)
			return True
		except Exception:
			print(traceback.format_exc())
			return False

	@objc.python_method
	def fitSizeField(self):
		"""The size has no upper limit, so its field widens with the digits in it."""
		field = self.sizeField
		holder = field.superview()
		inside = SIZE_FIELD - ARROWS - 8.0
		needed = float(math.ceil(field.cell().cellSize().width))
		width = min(SIZE_FIELD + max(0.0, needed - inside), SIZE_FIELD_WIDEST)
		if holder is None or holder.frame().size.width == width:
			return
		holder.setFrameSize_((width, holder.frame().size.height))
		field.setFrameSize_((width - ARROWS - 8.0, field.frame().size.height))
		holder.setNeedsDisplay_(True)
		# The window stays wide enough for the whole row.
		window, least = self.window, self.barWidth + width - SIZE_FIELD
		if window is not None:
			window.setContentMinSize_((least, 300.0))
			short = least - window.contentView().frame().size.width
			if short > 0:
				frame = window.frame()
				window.setFrame_display_(NSMakeRect(frame.origin.x, frame.origin.y, frame.size.width + short, frame.size.height), True)
		self.layoutBar()

	@objc.python_method
	def updateValueLabels(self):
		if self.sizeField is None:
			return
		self.sizeField.setStringValue_("%d" % self.size)
		self.fitSizeField()
		self.leadingField.setStringValue_("%.2f" % self.leading)
		self.sizeSlider.setDoubleValue_(self.size)
		self.leadingSlider.setDoubleValue_(self.leading)
