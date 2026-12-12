# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""Engine of RST Axis Components: components that show their base glyph at other axis values.

Glyphs' own smart components are not used. A component that asks for other axis values points
to a non-exporting helper glyph ("_onesuperior.ax") whose master layers hold the base glyph
interpolated at the values wanted in each master. For Glyphs it is a plain component of that
helper, so it draws and exports like any other component, in Glyphs 3 and 4.

Where things are written:
- on the component of each master layer (component.userData): the base glyph and the axis
  values wanted in that master. This is what counts; it is saved with the glyph and an undo in
  the glyph takes it back.
- on the helper glyph (glyph.userData): that it is a helper, of which base glyph and for which
  glyph. Its outlines are only a copy that is made again whenever the base glyph or the wanted
  values change.

A helper belongs to one glyph and keeps its name, so changing a value never adds or removes a
glyph: only giving a plain component its first value does. That matters in Glyphs 4, which can
crash when glyphs are added or removed while it compiles the features of an open tab.
"""
from __future__ import division, print_function, unicode_literals

from GlyphsApp import GSGlyph, GSInstance

KEY = "com.resettype.AxisComponents"
PREFIX = "_"
SUFFIX = ".ax"


# ---------------------------------------------------------------- interpolation

class Interpolator(object):
	"""Interpolated layers of a font at any location (one proxy per location)."""

	def __init__(self, font):
		self.font = font
		self.cache = {}

	def layer(self, glyphName, location):
		key = tuple(round(float(v), 3) for v in location)
		entry = self.cache.get(key)
		if entry is None:
			instance = GSInstance()
			instance.setFont_(self.font)
			instance.axes = [float(v) for v in key]
			entry = (instance, instance.interpolatedFontProxy)
			self.cache[key] = entry
		proxy = entry[1]
		glyph = proxy.glyphForName_(glyphName)
		if glyph is None:
			return None
		layer = glyph.layers[proxy.fontMasterID()]
		if layer is None:
			return None
		if len(layer.components):
			layer = layer.copyDecomposedLayer()
		return layer


# ---------------------------------------------------------------- masters and values

def masterById(font, masterId):
	for master in font.masters:
		if master.id == masterId:
			return master
	return None


def ownLocations(font):
	return dict((master.id, [float(v) for v in master.axes]) for master in font.masters)


def cleanLocations(font, locations):
	"""{masterId: [axis values]} for every master; a master without an entry keeps its own values."""
	clean = {}
	count = len(font.axes)
	for master in font.masters:
		values = locations.get(master.id) if locations else None
		if values is None or len(values) != count:
			values = master.axes
		clean[master.id] = [float(v) for v in values]
	return clean


def isOwn(font, locations):
	for master in font.masters:
		if [round(v, 3) for v in locations[master.id]] != [round(float(v), 3) for v in master.axes]:
			return False
	return True


def axisRange(font, axisIndex):
	values = [float(master.axes[axisIndex]) for master in font.masters]
	return min(values), max(values)


# ---------------------------------------------------------------- stored data

def componentData(component):
	"""(base glyph name, axis values) written on a component, or None."""
	data = component.userData[KEY]
	if not data:
		return None
	try:
		return str(data["source"]), [float(v) for v in data["values"]]
	except Exception:
		return None


def setComponentData(component, source, values):
	wanted = (source, [float(v) for v in values])
	if componentData(component) != wanted:
		component.userData[KEY] = dict(source=source, values=wanted[1])


def clearComponentData(component):
	if component.userData[KEY] is not None:
		try:
			del component.userData[KEY]
		except Exception:
			component.userData[KEY] = None


def helperData(glyph):
	"""{"source": base glyph name, "owner": glyph it was made for} of a helper glyph, or None."""
	if glyph is None:
		return None
	data = glyph.userData[KEY]
	if not data:
		return None
	try:
		return dict(source=str(data["source"]), owner=str(data["owner"]))
	except Exception:
		return None


def componentAt(layer, index):
	components = layer.components
	if index < 0 or index >= len(components):
		return None
	return components[index]


def describe(font, glyph, index):
	"""(base glyph name, {masterId: values}, helper name or None) for the component at `index`.

	A component counts as one of ours when it carries values and points to a helper glyph (or to
	a glyph that is gone, which is a helper to build again). Anything else is a plain component."""
	first = componentAt(glyph.layers[font.masters[0].id], index)
	if first is None:
		return None, None, None
	locations = ownLocations(font)
	source = None
	helper = None
	count = len(font.axes)
	for master in font.masters:
		component = componentAt(glyph.layers[master.id], index)
		if component is None:
			continue
		data = componentData(component)
		if data is None or component.componentName == data[0]:
			continue
		target = font.glyphForName_(component.componentName)
		if target is not None and helperData(target) is None:
			continue  # it points to an ordinary glyph: never treated (or filled) as a helper
		if source is None:
			source, helper = data[0], component.componentName
		if data[0] == source and component.componentName == helper and len(data[1]) == count:
			locations[master.id] = data[1]
	if source is None:
		return first.componentName, locations, None
	return source, locations, helper


# ---------------------------------------------------------------- helpers

def layerSignature(layer):
	sig = [round(layer.width, 3)]
	for path in layer.paths:
		sig.append(bool(path.closed))
		for node in path.nodes:
			sig.append((round(node.position.x, 3), round(node.position.y, 3), node.type, bool(node.smooth)))
	for anchor in layer.anchors:
		sig.append((anchor.name, round(anchor.position.x, 3), round(anchor.position.y, 3)))
	return sig


def numbersApart(a, b):
	"""Largest difference between two signatures of the same shape; None when they are not the same shape."""
	if len(a) != len(b):
		return None
	worst = 0.0
	for x, y in zip(a, b):
		if isinstance(x, tuple) and isinstance(y, tuple):
			if len(x) != len(y) or x[2:] != y[2:]:
				return None
			if isinstance(x[0], float) or isinstance(x[0], int):
				worst = max(worst, abs(x[0] - y[0]), abs(x[1] - y[1]))
			else:
				# an anchor: (name, x, y)
				if x[0] != y[0]:
					return None
				worst = max(worst, abs(x[1] - y[1]), abs(x[2] - y[2]))
		elif isinstance(x, bool) or isinstance(y, bool):
			if x != y:
				return None
		else:
			worst = max(worst, abs(x - y))
	return worst


def gridTolerance(layer):
	"""Glyphs may round what is stored in a layer to the font's grid while an interpolated layer comes
	unrounded (Glyphs 4 does): a stored copy within half a grid step of the fresh one is the same."""
	try:
		font = layer.parent.parent
		grid = float(font.grid)
		parts = float(font.gridSubDivisions) or 1.0
		return 0.001 + (grid / parts) / 2.0 if grid > 0 else 0.001
	except Exception:
		return 0.501


class NoUndo(object):
	"""What is changed inside leaves no undo step on the glyph, and so does not drop what could be redone.

	For what follows from something else: the outline of a helper (it is rebuilt from the values on the
	component, which are what an undo takes back) and the width of a glyph after its helper was refreshed."""

	def __init__(self, glyph):
		self.manager = None
		try:
			self.manager = glyph.undoManager()
		except Exception:
			pass

	def __enter__(self):
		if self.manager is not None:
			try:
				self.manager.disableUndoRegistration()
			except Exception:
				self.manager = None
		return self

	def __exit__(self, kind, value, trace):
		if self.manager is not None:
			try:
				self.manager.enableUndoRegistration()
			except Exception:
				pass
		return False


def fillHelperLayer(target, source):
	"""Copy outline, width and anchors of an interpolated layer; True if something changed."""
	if len(target.components) == 0:
		apart = numbersApart(layerSignature(target), layerSignature(source))
		if apart is not None and apart <= gridTolerance(target):
			return False
	target.shapes = [shape.copy() for shape in source.shapes]
	target.width = source.width
	target.anchors = [anchor.copy() for anchor in source.anchors]
	return True


def fillHelper(font, helper, source, locations, interpolator):
	"""Make the helper's master layers the base glyph at `locations`; True if something changed."""
	changed = False
	with NoUndo(helper):
		for master in font.masters:
			layer = interpolator.layer(source, locations[master.id])
			if layer is not None and fillHelperLayer(helper.layers[master.id], layer):
				changed = True
	return changed


def usedComponentNames(font):
	used = {}
	for glyph in font.glyphs:
		for layer in glyph.layers:
			for component in layer.components:
				used.setdefault(component.componentName, set()).add(glyph.name)
	return used


def helperGlyphs(font):
	return [glyph for glyph in font.glyphs if glyph.name.startswith(PREFIX) and helperData(glyph)]


def removeUnused(font, used=None):
	"""Delete helper glyphs no component points to; returns their names."""
	used = used if used is not None else usedComponentNames(font)
	removed = []
	for glyph in helperGlyphs(font):
		if glyph.name not in used:
			removed.append(glyph.name)
			del font.glyphs[glyph.name]
	return removed


def freeHelperName(font, ownerName):
	base = PREFIX + ownerName.replace(".", "_") + SUFFIX
	number = 1
	while True:
		name = base if number == 1 else "%s%d" % (base, number)
		if font.glyphForName_(name) is None:
			return name
		number += 1


def makeHelper(font, source, ownerName, name=None):
	"""Add an empty helper glyph. This is the one place where a glyph is added to the font."""
	name = name or freeHelperName(font, ownerName)
	glyph = GSGlyph(name)
	font.glyphs.append(glyph)
	glyph = font.glyphForName_(name)
	with NoUndo(glyph):
		glyph.export = False
		glyph.userData[KEY] = dict(source=source, owner=ownerName)
		# for whoever opens the file without the plug-in
		glyph.note = "Made by RST Axis Components for %s: %s at other axis values. Do not edit or delete; it is rebuilt from %s." % (ownerName, source, source)
	if not font.userData[KEY]:
		font.userData[KEY] = dict(used=1)  # lets the first look at a font know it is worth checking for missing helpers
	return glyph


def dependencies(font, glyphName, seen=None):
	"""The glyph and every glyph its components lead to."""
	seen = seen if seen is not None else set()
	if glyphName in seen:
		return seen
	seen.add(glyphName)
	glyph = font.glyphForName_(glyphName)
	if glyph is not None:
		for layer in glyph.layers:
			for component in layer.components:
				dependencies(font, component.componentName, seen)
	return seen


def nestingProblem(font, glyph, index):
	"""Why the component at `index` may not get axis values of its own, or None.

	"base": its base glyph is itself built with axis components. "used": this glyph is (part of)
	the base of some axis component. Either way one would be nested inside the other."""
	source, locations, helper = describe(font, glyph, index)
	if source is None:
		return None
	for name in dependencies(font, source):
		if helperData(font.glyphForName_(name)) is not None:
			return "base"
	for other in helperGlyphs(font):
		data = helperData(other)
		if other.name != helper and glyph.name in dependencies(font, data["source"]):
			return "used"
	return None


def wantedFor(font, ownerGlyph, helperName):
	"""(base glyph name, {masterId: values}) the glyph asks of this helper, or None if it does not use it."""
	most = max(len(ownerGlyph.layers[master.id].components) for master in font.masters)
	for index in range(most):
		source, locations, helper = describe(font, ownerGlyph, index)
		if helper == helperName:
			return source, locations
	return None


def refresh(font, helper, interpolator):
	"""Fill a helper from what the glyph it belongs to asks; True if its outlines changed."""
	data = helperData(helper)
	if data is None:
		return False
	owner = font.glyphForName_(data["owner"])
	if owner is None:
		return False
	wanted = wantedFor(font, owner, helper.name)
	if wanted is None or font.glyphForName_(wanted[0]) is None:
		return False
	if wanted[0] != data["source"]:
		with NoUndo(helper):
			helper.userData[KEY] = dict(source=wanted[0], owner=data["owner"])
	if not fillHelper(font, helper, wanted[0], wanted[1], interpolator):
		return False
	# the glyph follows its helper, and that is not something of its own to undo
	with NoUndo(owner):
		for master in font.masters:
			layer = owner.layers[master.id]
			if any(component.automaticAlignment for component in layer.components):
				realign(layer)
			else:
				freshMetrics(layer)
	return True


def rebuildMissing(font, glyph, interpolator):
	"""Build again the helpers this glyph points to and that are gone; returns their names."""
	done = []
	for index in range(len(glyph.layers[font.masters[0].id].components)):
		source, locations, helper = describe(font, glyph, index)
		if helper is None or font.glyphForName_(helper) is not None or font.glyphForName_(source) is None:
			continue
		made = makeHelper(font, source, glyph.name, name=helper)
		fillHelper(font, made, source, locations, interpolator)
		done.append(helper)
	return done


def sync(font):
	"""Refresh every helper; returns the names of those whose outlines changed."""
	interpolator = Interpolator(font)
	return [glyph.name for glyph in helperGlyphs(font) if refresh(font, glyph, interpolator)]


# ---------------------------------------------------------------- watching a font

class Watcher(object):
	"""Keeps the helpers of one font up to date. Call tick() now and then (it is cheap when nothing changed).

	Glyphs stamps a glyph when it is edited, and that is what tick() looks at. An undo or redo
	leaves the stamp alone, so whoever hears of one calls tick(everything=True)."""

	def __init__(self, font):
		self.font = font
		self.stamps = None
		self.names = None
		self.helpers = None  # names of the helper glyphs; found again when the font's glyph names change
		self.deps = {}

	def changed(self):
		"""Names of the glyphs changed since the last call; None the first time."""
		raw = self.font.pyobjc_instanceMethods.glyphs()
		stamps = raw.valueForKey_("lastChange")
		if self.stamps is not None and stamps.isEqualToArray_(self.stamps):
			return set()
		names = [str(n) for n in raw.valueForKey_("name")]
		if self.stamps is None:
			result = None
		else:
			before = dict(zip(self.names, self.stamps))
			result = set()
			for name, stamp in zip(names, stamps):
				if name not in before or before[name] != stamp:
					result.add(name)
			result.update(set(self.names) - set(names))
		if names != self.names:
			self.helpers = None
		self.stamps = stamps.copy()
		self.names = names
		return result

	def snapshot(self):
		raw = self.font.pyobjc_instanceMethods.glyphs()
		names = [str(n) for n in raw.valueForKey_("name")]
		if names != self.names:
			self.helpers = None
		self.stamps = raw.valueForKey_("lastChange").copy()
		self.names = names

	def helperNames(self):
		if self.helpers is None:
			self.helpers = [glyph.name for glyph in helperGlyphs(self.font)]
		return self.helpers

	def catchUp(self, owners):
		"""Refresh at once the helpers of the glyphs named, right after an undo or redo in them.

		An undo puts back the values on the component and the width of the glyph, but the helper still
		shows the values of before. Glyphs lays an aligned glyph out again straight away: with a stale
		helper it would get the wrong width, as a new undo step, and what could be redone would be lost."""
		font = self.font
		interpolator = None
		done = []
		for name in self.helperNames():
			helper = font.glyphForName_(name)
			data = helperData(helper)
			if data is None or data["owner"] not in owners:
				continue
			interpolator = interpolator or Interpolator(font)
			if refresh(font, helper, interpolator):
				done.append(name)
		return done

	def tick(self, everything=False, lookAlso=()):
		"""Returns the names of the helpers built again or refreshed.

		everything: check all helpers, whatever the stamps say. lookAlso: glyphs to check for
		components whose helper is gone (the glyphs on screen, after an undo)."""
		font = self.font
		changed = self.changed()
		first = changed is None
		if not first and not changed and not everything:
			return []
		whole = first or everything
		changed = changed or set()
		interpolator = Interpolator(font)
		done = []
		suspects = set(lookAlso)
		suspects.update(changed)
		if first and (font.userData[KEY] or self.helperNames()):
			# the font has had helpers: somebody without the plug-in may have deleted some
			for glyph in font.glyphs:
				for layer in glyph.layers:
					if any(font.glyphForName_(component.componentName) is None for component in layer.components):
						suspects.add(glyph.name)
						break
		for name in suspects:
			glyph = font.glyphForName_(name)
			if glyph is not None and helperData(glyph) is None:
				done.extend(rebuildMissing(font, glyph, interpolator))
		if done:
			self.helpers = None
		for name in self.helperNames():
			if name in done:
				continue
			helper = font.glyphForName_(name)
			data = helperData(helper)
			if data is None:
				continue
			if not whole:
				deps = self.deps.get(name)
				if deps is None:
					deps = self.deps[name] = dependencies(font, data["source"])
				if not (deps & changed) and data["owner"] not in changed:
					continue
			self.deps[name] = dependencies(font, data["source"])
			if refresh(font, helper, interpolator):
				done.append(name)
		if done or first:
			self.snapshot()
		return done


# ---------------------------------------------------------------- what the panel does

def outlineBounds(layer):
	"""Bounds of what the layer draws. layer.bounds can lag behind when the glyph a component points to
	was changed in place (which is what a new value does to a helper); the drawn path does not."""
	path = layer.completeBezierPath
	if path is None or path.isEmpty():
		return None
	return path.bounds()


def spacing(layer):
	"""(left side, right side) measured on the outline; None for an empty layer."""
	bounds = outlineBounds(layer)
	if bounds is None:
		return None
	return (bounds.origin.x, layer.width - (bounds.origin.x + bounds.size.width))


def freshMetrics(layer):
	"""Glyphs keeps the sidebearings of a layer made of components in a cache: make it measure again."""
	try:
		layer.updateMetrics()
	except Exception:
		pass


def holdSpacing(layer, index, before):
	"""Put the sidebearings back to `before` after the component changed, when it is the layer's only shape."""
	if before is None or len(layer.shapes) != 1:
		return
	component = componentAt(layer, index)
	if component is None or component.automaticAlignment:
		return
	now = spacing(layer)
	if now is None:
		return
	dx = before[0] - now[0]
	if abs(dx) > 0.001:
		component.position = (component.position.x + dx, component.position.y)
	bounds = outlineBounds(layer)
	width = bounds.origin.x + bounds.size.width + before[1]
	if abs(layer.width - width) > 0.001:
		layer.width = width


def realign(layer):
	try:
		layer.alignComponents()
		layer.updateMetrics()
	except Exception:
		pass


def currentLocations(font, glyph, index):
	"""(base glyph name, locations of every master) for the component at `index`."""
	source, locations, helper = describe(font, glyph, index)
	return source, locations


def setComponent(font, glyph, index, locations=None, scale=None, y=None, interpolator=None, before=None):
	"""Make the component at `index` (same index on every master) show its base glyph at `locations`.

	locations None keeps the values it has; scale is one number (1.0 = same size) and y the
	height of the component's origin, both for every master. Setting size or height turns off
	automatic alignment. An aligned component takes its width from the helper; otherwise the
	sidebearings stay as they were when the component is all there is on the layer
	(`before`, {masterId: spacing}, gives the sidebearings to keep when they were measured earlier).
	A plain component whose values would nest axis components keeps its own values (see nestingProblem).
	Returns the name the component has now."""
	source, current, helperName = describe(font, glyph, index)
	if source is None:
		return None
	locations = cleanLocations(font, locations) if locations is not None else current
	if helperName is None and not isOwn(font, locations) and nestingProblem(font, glyph, index):
		locations = current
	interpolator = interpolator or Interpolator(font)
	if before is None:
		before = dict((master.id, spacing(glyph.layers[master.id])) for master in font.masters)
	if isOwn(font, locations):
		targetName = source
	else:
		helper = font.glyphForName_(helperName) if helperName else None
		data = helperData(helper)
		if helper is not None and data["owner"] != glyph.name:
			other = font.glyphForName_(data["owner"])
			if other is not None and wantedFor(font, other, helperName) is not None:
				helper = None  # it is another glyph's (this one is a copy of that glyph): give this one its own
			else:
				with NoUndo(helper):
					helper.userData[KEY] = dict(source=source, owner=glyph.name)  # the glyph was renamed
		if helper is None:
			if helperName is None or font.glyphForName_(helperName) is not None:
				# a glyph joins the font: take the chance to drop helpers nobody uses any more
				removeUnused(font)
				helper = makeHelper(font, source, glyph.name)
			else:
				helper = makeHelper(font, source, glyph.name, name=helperName)
		targetName = helper.name
		fillHelper(font, helper, source, locations, interpolator)
	for master in font.masters:
		layer = glyph.layers[master.id]
		component = componentAt(layer, index)
		if component is None:
			continue
		if component.componentName != targetName:
			component.componentName = targetName
		if targetName == source:
			clearComponentData(component)
		else:
			setComponentData(component, source, locations[master.id])
		if scale is not None or y is not None:
			if component.automaticAlignment:
				component.automaticAlignment = False
		if scale is not None:
			component.scale = (scale, scale)
		if y is not None:
			component.position = (component.position.x, y)
		if component.automaticAlignment:
			# an aligned component takes its width from the helper, as with any other glyph
			realign(layer)
		else:
			holdSpacing(layer, index, before[master.id])
			freshMetrics(layer)
	return targetName


def setAxisValue(font, glyph, index, masterId, axisIndex, value, interpolator=None, before=None):
	"""One axis value for one master; value None means the master's own. Values outside the masters extrapolate."""
	source, locations = currentLocations(font, glyph, index)
	if source is None:
		return None
	if value is None:
		value = float(masterById(font, masterId).axes[axisIndex])
	locations[masterId][axisIndex] = float(value)
	return setComponent(font, glyph, index, locations=locations, interpolator=interpolator, before=before)


def preview(font, glyph, index, masterId, axisIndex, value, interpolator=None):
	"""Show a value without writing it on the component (while a slider is dragged): only the helper's
	outline changes. False when there is no helper of this glyph's own to draw in yet."""
	source, locations, helperName = describe(font, glyph, index)
	helper = font.glyphForName_(helperName) if helperName else None
	data = helperData(helper)
	if data is None or data["owner"] != glyph.name:
		return False
	locations[masterId][axisIndex] = float(value)
	fillHelper(font, helper, source, locations, interpolator or Interpolator(font))
	return True


def sliderRange(font, axisIndex, beyond=0.25):
	"""The masters' range and a quarter of it more at each end, for extrapolating."""
	low, high = axisRange(font, axisIndex)
	extra = (high - low) * beyond
	return low - extra, high + extra


def offsetAllMasters(font, glyph, index, masterId, interpolator=None):
	"""Give every master the same distance from its own values that `masterId` has (beyond the masters it extrapolates)."""
	source, locations = currentLocations(font, glyph, index)
	if source is None:
		return None
	reference = masterById(font, masterId)
	for axisIndex in range(len(font.axes)):
		delta = locations[masterId][axisIndex] - float(reference.axes[axisIndex])
		for master in font.masters:
			if master.id == masterId:
				continue
			locations[master.id][axisIndex] = float(master.axes[axisIndex]) + delta
	return setComponent(font, glyph, index, locations=locations, interpolator=interpolator)


def reset(font, glyph, index):
	"""Back to a plain component of the base glyph (size and place stay). The helper stays until a glyph next joins the font."""
	return setComponent(font, glyph, index, locations=ownLocations(font))
