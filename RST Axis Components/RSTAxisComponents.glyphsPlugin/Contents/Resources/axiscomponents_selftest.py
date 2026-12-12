# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""Self-test for checking the plug-in in a Glyphs version without a scripting bridge (e.g. Glyphs 4).

Only loaded when Glyphs is started with
	-com.resettype.AxisComponents.selftest /path/to/report.json
It works on the front font, adds glyphs called "axctest…", exports it next to the report
and writes a JSON report. Never use it on a real font: open a throw-away copy.

A check compares a result with what is expected and fails when it differs. A line marked
"info" only records what this Glyphs version answers; it fails only if asking raises.

Cmd+Z: a Glyphs in the background closes an undo step only when it handles an event, so the later
steps (one per pass of the run loop) each end by posting one; with that, undo and redo go through
the window as the menu does and take back one step at a time.
"""
from __future__ import division, print_function, unicode_literals

import glob
import json
import os
import time
import traceback

import GlyphsApp
from Foundation import NSNotificationCenter
from GlyphsApp import GSComponent, GSGlyph, GSInstance, Glyphs

import axiscomponents_engine as engine

TEST = "axctest"
SCALE = 0.6
SHIFT = (20.0, 300.0)


class Report(object):

	def __init__(self, progress=None):
		self.lines = []
		self.progress = progress  # a file that gets one line per step as it starts

	def check(self, name, got, expected=True):
		self.lines.append(dict(name=name, ok=bool(got == expected), got=repr(got), expected=repr(expected)))

	def info(self, name, value):
		self.lines.append(dict(name=name, info=True, ok=True, got=repr(value)))

	def step(self, name, function):
		if self.progress:
			with open(self.progress, "a") as handle:
				handle.write("%s  %s\n" % (time.strftime("%H:%M:%S"), name))
		try:
			function()
		except Exception:
			self.lines.append(dict(name=name, ok=False, got=traceback.format_exc()))


def box(layer):
	b = layer.bounds
	return (b.origin.x, b.origin.y, b.origin.x + b.size.width, b.origin.y + b.size.height)


def drawnBox(layer):
	b = layer.completeBezierPath.bounds()
	return (b.origin.x, b.origin.y, b.origin.x + b.size.width, b.origin.y + b.size.height)


def size(b):
	return (b[2] - b[0], b[3] - b[1])


def placed(b):
	return (b[0] * SCALE + SHIFT[0], b[1] * SCALE + SHIFT[1], b[2] * SCALE + SHIFT[0], b[3] * SCALE + SHIFT[1])


def near(a, b, tolerance=0.11):
	return max(abs(x - y) for x, y in zip(a, b)) <= tolerance


def wantedLocations(font, axisIndex):
	"""Each master asks for the value of the next master on that axis (the last one keeps its own)."""
	values = sorted(set(float(m.axes[axisIndex]) for m in font.masters))
	locations = {}
	for master in font.masters:
		own = [float(v) for v in master.axes]
		position = values.index(own[axisIndex])
		if position + 1 < len(values):
			# half way to the next master when there are only two, else the next master's value
			own[axisIndex] = values[position + 1] if len(values) > 2 else (values[0] + values[1]) / 2.0
		locations[master.id] = own
	return locations


def newComposite(font, name, base, aligned=True):
	if font.glyphForName_(name):
		del font.glyphs[name]
	glyph = GSGlyph(name)
	font.glyphs.append(glyph)
	glyph = font.glyphForName_(name)
	for master in font.masters:
		layer = glyph.layers[master.id]
		layer.shapes.append(GSComponent(base))
		layer.width = font.glyphForName_(base).layers[master.id].width
		if not aligned:
			layer.components[0].automaticAlignment = False
	return glyph


def helperNames(font):
	return sorted(glyph.name for glyph in engine.helperGlyphs(font))


def quietAlerts(report, reportPath):
	"""Alerts would stop a test nobody is watching (and sit on somebody's screen): write them down instead.

	Only for this test run: NSAlert's runModal answers at once with the first button."""
	import objc
	from AppKit import NSAlert
	seen = []

	def runModal(alert):
		text = "%s | %s" % (alert.messageText(), alert.informativeText())
		seen.append(text)
		if len(seen) <= 40:
			report.info("alert", text[:600])
			with open(reportPath + ".alerts.txt", "a") as handle:
				handle.write(text.replace("\n", " ") + "\n")
		return 1000

	objc.classAddMethods(NSAlert, [objc.selector(runModal, selector=b"runModal", signature=b"q@:")])
	return seen


def run(reportPath, plugin=None, palettes=()):
	report = Report(reportPath + ".progress.txt")
	font = Glyphs.font
	state = {}
	if plugin is not None:
		state["alerts"] = quietAlerts(report, reportPath)
	folder = os.path.join(os.path.dirname(reportPath), "export-%s" % Glyphs.buildNumber)
	if not os.path.isdir(folder):
		os.makedirs(folder)
	for path in glob.glob(os.path.join(folder, "*")):
		os.remove(path)

	def versions():
		report.info("Glyphs", "%s (%s)" % (Glyphs.versionNumber, Glyphs.buildNumber))
		report.info("axes", [(a.name, a.axisTag) for a in font.axes])
		report.info("masters", [(m.name, [float(v) for v in m.axes]) for m in font.masters])
		names = [a.name for a in font.axes]
		state["axis"] = names.index("Weight") if "Weight" in names else 0
		state["base"] = "one" if font.glyphForName_("one") else [g.name for g in font.glyphs if len(g.layers[0].paths)][0]
		report.info("base glyph, axis", (state["base"], names[state["axis"]]))
	report.step("versions", versions)

	def interpolation():
		interpolator = engine.Interpolator(font)
		base = font.glyphForName_(state["base"])
		for master in font.masters:
			layer = interpolator.layer(state["base"], [float(v) for v in master.axes])
			report.check("interpolating at master %s gives that master" % master.name, engine.layerSignature(layer), engine.layerSignature(base.layers[master.id]))
	report.step("interpolation", interpolation)

	def build():
		locations = wantedLocations(font, state["axis"])
		state["locations"] = locations
		glyph = newComposite(font, TEST, state["base"])
		for master in font.masters:
			glyph.layers[master.id].width = 300
		started = time.time()
		helper = engine.setComponent(font, glyph, 0, locations=locations, scale=SCALE, y=SHIFT[1])
		for master in font.masters:
			component = glyph.layers[master.id].components[0]
			component.position = (SHIFT[0], component.position.y)
		report.info("helper built in seconds", round(time.time() - started, 3))
		state["helper"] = helper
		helperGlyph = font.glyphForName_(helper)
		report.check("helper is named after the glyph", helper, "_" + TEST + ".ax")
		report.check("helper exists", helperGlyph is not None)
		report.check("helper does not export", bool(helperGlyph.export), False)
		report.check("helper masters compatible", bool(helperGlyph.mastersCompatible))
		report.check("composite masters compatible", bool(glyph.mastersCompatible))
		report.check("helper knows its base glyph and its glyph", engine.helperData(helperGlyph), dict(source=state["base"], owner=TEST))
		report.check("helper says what it is, for whoever opens the file without the plug-in", "RST Axis Components" in str(helperGlyph.note or ""))
		report.check("the font remembers it has helpers", bool(font.userData[engine.KEY]))
		interpolator = engine.Interpolator(font)
		for master in font.masters:
			layer = glyph.layers[master.id]
			expected = placed(box(interpolator.layer(state["base"], locations[master.id])))
			got = drawnBox(layer)
			report.check("drawn outline in %s is the base at %s" % (master.name, locations[master.id]), near(got, expected))
			report.check("still a component in %s" % master.name, (len(layer.components), len(layer.paths), layer.components[0].componentName), (1, 0, helper))
			report.check("the values are written on the component in %s" % master.name, engine.componentData(layer.components[0]), (state["base"], locations[master.id]))
		report.check("read back", engine.describe(font, glyph, 0), (state["base"], locations, helper))
	report.step("build", build)

	def values():
		"""New values go into the same helper: no glyph is added or removed."""
		glyph = newComposite(font, TEST + "2", state["base"], aligned=False)
		axis = state["axis"]
		low, high = engine.axisRange(font, axis)
		middle = [m for m in font.masters if low < float(m.axes[axis]) < high]
		chosen = middle[0] if middle else font.masters[0]
		state["chosen"] = chosen
		own = float(chosen.axes[axis])
		step = min(60.0, (high - own) / 2.0) if high > own else -min(60.0, (own - low) / 2.0)
		state["step"] = step
		spacingBefore = dict((m.id, engine.spacing(glyph.layers[m.id])) for m in font.masters)
		first = engine.setAxisValue(font, glyph, 0, chosen.id, axis, own + step)
		report.check("a second glyph gets its own helper", (first, first != state["helper"]), ("_" + TEST + "2.ax", True))
		count = len(font.glyphs)
		source, locations = engine.currentLocations(font, glyph, 0)
		report.check("one value for one master", (source, locations[chosen.id][axis], [locations[m.id] == [float(v) for v in m.axes] for m in font.masters if m.id != chosen.id].count(False)), (state["base"], own + step, 0))
		report.check("sidebearings kept after the value", all(near(engine.spacing(glyph.layers[m.id]), spacingBefore[m.id], 0.01) for m in font.masters))
		interpolator = engine.Interpolator(font)
		layer = glyph.layers[chosen.id]
		report.check("drawn at the value", near(size(drawnBox(layer)), size(box(interpolator.layer(state["base"], locations[chosen.id])))))
		second = engine.setAxisValue(font, glyph, 0, chosen.id, axis, own + step / 2.0)
		report.check("another value: same helper, same number of glyphs", (second, len(font.glyphs)), (first, count))
		source, locations = engine.currentLocations(font, glyph, 0)
		report.check("drawn at the other value", near(size(drawnBox(layer)), size(box(interpolator.layer(state["base"], locations[chosen.id])))))
		third = engine.offsetAllMasters(font, glyph, 0, chosen.id)
		source, locations = engine.currentLocations(font, glyph, 0)
		expected = [float(m.axes[axis]) + step / 2.0 for m in font.masters]
		report.check("the same change in all masters, beyond the masters too", [locations[m.id][axis] for m in font.masters], expected)
		# beyond the last master the outline goes on along the line of the last two masters
		stops = sorted(set(float(m.axes[axis]) for m in font.masters))
		top = [m for m in font.masters if float(m.axes[axis]) == stops[-1]][0]
		lower = [m for m in font.masters if float(m.axes[axis]) == stops[-2] and [v for i, v in enumerate(m.axes) if i != axis] == [v for i, v in enumerate(top.axes) if i != axis]][0]
		baseGlyph = font.glyphForName_(state["base"])
		topSize, lowerSize = size(box(baseGlyph.layers[top.id])), size(box(baseGlyph.layers[lower.id]))
		ratio = (locations[top.id][axis] - stops[-1]) / (stops[-1] - stops[-2])
		predicted = tuple(a + (a - b) * ratio for a, b in zip(topSize, lowerSize))
		drawn = size(drawnBox(glyph.layers[top.id]))
		report.info("beyond the last master: value, drawn, predicted, at the last master", (locations[top.id][axis], drawn, predicted, topSize))
		report.check("a value beyond the last master extrapolates", (step > 0, near(drawn, predicted, 1.5), near(drawn, topSize, 0.2)), (True, True, False))
		report.check("all masters: same helper, same number of glyphs", (third, len(font.glyphs)), (first, count))
		report.check("sidebearings kept after all masters", all(near(engine.spacing(glyph.layers[m.id]), spacingBefore[m.id], 0.01) for m in font.masters))
		engine.setComponent(font, glyph, 0, scale=0.5, y=250.0)
		report.check("size and height in every master", [(round(glyph.layers[m.id].components[0].scale.x, 4), round(glyph.layers[m.id].components[0].position.y, 2)) for m in font.masters], [(0.5, 250.0)] * len(font.masters))
		# half sizes land between grid units: the component's place is rounded to the font's grid
		report.check("sidebearings kept after the size (within one unit)", all(near(engine.spacing(glyph.layers[m.id]), spacingBefore[m.id], 1.01) for m in font.masters))
		wanted = box(interpolator.layer(state["base"], locations[chosen.id]))
		report.check("drawn size is half the base at the wanted value", near(size(drawnBox(layer)), (size(wanted)[0] * 0.5, size(wanted)[1] * 0.5)))
		report.check("the first glyph was not touched", engine.describe(font, font.glyphForName_(TEST), 0), (state["base"], state["locations"], state["helper"]))
		state["second"] = first
		stored = font.glyphForName_(first).layers[chosen.id]
		fresh = interpolator.layer(state["base"], locations[chosen.id])
		report.info("stored helper against a fresh interpolation, units apart", engine.numbersApart(engine.layerSignature(stored), engine.layerSignature(fresh)))
		report.check("a helper just filled needs no refresh", engine.sync(font), [])
	report.step("values", values)

	def sliding():
		"""What a slider does: show values without writing them, then write the last one."""
		glyph = font.glyphForName_(TEST + "2")
		chosen = state["chosen"]
		axis = state["axis"]
		low, high = engine.axisRange(font, axis)
		reach = engine.sliderRange(font, axis)
		report.check("the slider goes a quarter beyond the masters at each end", reach, (low - (high - low) * 0.25, high + (high - low) * 0.25))
		layer = glyph.layers[chosen.id]
		scale = layer.components[0].scale.x
		source, before = engine.currentLocations(font, glyph, 0)
		stored = [engine.componentData(glyph.layers[m.id].components[0]) for m in font.masters]
		spacingBefore = dict((m.id, engine.spacing(glyph.layers[m.id])) for m in font.masters)
		interpolator = engine.Interpolator(font)
		count = len(font.glyphs)

		def sizeAt(value):
			location = list(before[chosen.id])
			location[axis] = value
			wanted = size(box(interpolator.layer(state["base"], location)))
			return (wanted[0] * scale, wanted[1] * scale)

		shown = engine.preview(font, glyph, 0, chosen.id, axis, reach[1], interpolator)
		report.check("a value under the slider is drawn", (shown, near(size(drawnBox(layer)), sizeAt(reach[1]))), (True, True))
		report.check("but not written on the component", [engine.componentData(glyph.layers[m.id].components[0]) for m in font.masters], stored)
		report.check("and no glyph is added", len(font.glyphs), count)
		engine.setAxisValue(font, glyph, 0, chosen.id, axis, reach[1], interpolator, before=spacingBefore)
		report.check("letting go writes it", engine.currentLocations(font, glyph, 0)[1][chosen.id][axis], reach[1])
		report.check("sidebearings as before the slider moved (within one unit)", all(near(engine.spacing(glyph.layers[m.id]), spacingBefore[m.id], 1.01) for m in font.masters))
		far = high + (high - low)
		engine.setAxisValue(font, glyph, 0, chosen.id, axis, far, interpolator)
		report.check("a typed value may go further than the slider", (engine.currentLocations(font, glyph, 0)[1][chosen.id][axis], near(size(drawnBox(layer)), sizeAt(far))), (far, True))
		report.check("masters still compatible that far out", bool(glyph.mastersCompatible and font.glyphForName_(state["second"]).mastersCompatible))
		engine.setComponent(font, glyph, 0, locations=before, interpolator=interpolator)
		report.check("and back", engine.currentLocations(font, glyph, 0), (source, before))
		report.check("a helper just filled still needs no refresh", engine.sync(font), [])
	report.step("sliding", sliding)

	def aligned():
		glyph = newComposite(font, TEST + "3", state["base"])
		chosen = state["chosen"]
		axis = state["axis"]
		helper = engine.setAxisValue(font, glyph, 0, chosen.id, axis, float(chosen.axes[axis]) + state["step"])
		report.check("an aligned component takes the helper's width", [glyph.layers[m.id].width for m in font.masters], [font.glyphForName_(helper).layers[m.id].width for m in font.masters])
		# a copy of a glyph points to the same helper: its first new value gives it a helper of its own
		copy = newComposite(font, TEST + "4", state["base"])
		for master in font.masters:
			component = copy.layers[master.id].components[0]
			component.componentName = helper
			engine.setComponentData(component, *engine.componentData(glyph.layers[master.id].components[0]))
		report.check("a copy reads the same values", engine.describe(font, copy, 0), engine.describe(font, glyph, 0))
		before = engine.describe(font, glyph, 0)
		own = engine.setAxisValue(font, copy, 0, chosen.id, axis, float(chosen.axes[axis]) + state["step"] / 2.0)
		report.check("a new value in the copy makes its own helper", (own != helper, engine.helperData(font.glyphForName_(own))["owner"]), (True, TEST + "4"))
		report.check("and leaves the original alone", engine.describe(font, glyph, 0), before)
		# reset: a plain component again; the helper waits until a glyph next joins the font
		report.check("reset goes back to the base glyph", engine.reset(font, glyph, 0), state["base"])
		report.check("reset clears the values", [engine.componentData(glyph.layers[m.id].components[0]) for m in font.masters], [None] * len(font.masters))
		report.check("the helper is still there", font.glyphForName_(helper) is not None)
		again = engine.setAxisValue(font, glyph, 0, chosen.id, axis, float(chosen.axes[axis]) + state["step"])
		report.check("the next first value drops the unused helper and makes a new one", (again, helperNames(font)), (helper, sorted([state["helper"], state["second"], own, helper])))
		del font.glyphs[TEST + "3"]
		del font.glyphs[TEST + "4"]
		report.check("helpers of deleted glyphs are removed when asked", sorted(engine.removeUnused(font)), sorted([helper, own]))
	report.step("aligned", aligned)

	def follow():
		glyph = font.glyphForName_(TEST)
		master = font.masters[0]
		watcher = engine.Watcher(font)
		report.check("first look finds everything in step", watcher.tick(), [])
		before = drawnBox(glyph.layers[master.id])
		base = font.glyphForName_(state["base"])
		for m in font.masters:
			for path in base.layers[m.id].paths:
				for node in path.nodes:
					node.position = (node.position.x + 50, node.position.y)
		report.check("the watcher refreshes the helpers after the base moves", sorted(watcher.tick()), sorted([state["helper"], state["second"]]))
		after = drawnBox(glyph.layers[master.id])
		report.check("composite follows the base (50 units x %s)" % SCALE, near((after[0] - before[0], after[2] - before[2]), (50 * SCALE, 50 * SCALE)))
		report.check("nothing more to do", watcher.tick(), [])
		for m in font.masters:
			for path in base.layers[m.id].paths:
				for node in path.nodes:
					node.position = (node.position.x - 50, node.position.y)
		watcher.tick()
		report.check("and comes back", near(drawnBox(glyph.layers[master.id]), before))
		state["watcher"] = watcher
	report.step("follow", follow)

	def afterUndo():
		"""What an undo leaves: older values on the component, no stamp on the glyph, perhaps a helper that is gone."""
		glyph = font.glyphForName_(TEST + "2")
		watcher = state["watcher"]
		chosen = state["chosen"]
		axis = state["axis"]
		layer = glyph.layers[chosen.id]
		helper = state["second"]
		older = [engine.componentData(glyph.layers[m.id].components[0]) for m in font.masters]
		olderBox = drawnBox(layer)
		engine.setAxisValue(font, glyph, 0, chosen.id, axis, float(chosen.axes[axis]) + state["step"] / 4.0)
		report.check("a newer value changes the outline", near(size(drawnBox(layer)), size(olderBox)), False)
		for master, data in zip(font.masters, older):
			engine.setComponentData(glyph.layers[master.id].components[0], *data)
		watcher.snapshot()
		report.check("a plain look does not notice older values coming back", watcher.tick(), [])
		report.check("a look at everything refreshes the helper", watcher.tick(True), [helper])
		report.check("and the glyph is as it was", near(drawnBox(layer), olderBox))
		del font.glyphs[helper]
		watcher.snapshot()
		report.check("a helper that is gone is built again for the glyphs on screen", (watcher.tick(True, [glyph.name]), font.glyphForName_(helper) is not None), ([helper], True))
		report.check("with the same outline", near(drawnBox(layer), olderBox))
		# somebody without the plug-in deleted the helper: the first look at the font builds it again
		del font.glyphs[helper]
		fresh = engine.Watcher(font)
		report.check("a helper deleted while the plug-in was away is built again on opening", (fresh.tick(), font.glyphForName_(helper) is not None), ([helper], True))
		report.check("with the same outline again", near(drawnBox(layer), olderBox))
		watcher.snapshot()
	report.step("after an undo", afterUndo)

	def careful():
		"""A component that carries values but points to an ordinary glyph is left alone, and so is that glyph."""
		other = [g.name for g in font.glyphs if g.name in ("two", "three", "zero") and g.name != state["base"]]
		if not other:
			report.info("ordinary glyph check", "no second glyph to try with")
			return
		target = font.glyphForName_(other[0])
		signatures = [engine.layerSignature(target.layers[m.id]) for m in font.masters]
		glyph = newComposite(font, TEST + "5", other[0])
		for master in font.masters:
			engine.setComponentData(glyph.layers[master.id].components[0], state["base"], state["locations"][master.id])
		report.check("read as a plain component", engine.describe(font, glyph, 0), (other[0], engine.ownLocations(font), None))
		engine.sync(font)
		state["watcher"].tick(True, [glyph.name])
		report.check("the ordinary glyph is untouched", [engine.layerSignature(target.layers[m.id]) for m in font.masters], signatures)
		del font.glyphs[TEST + "5"]
		state["watcher"].tick()
	report.step("careful", careful)

	def nesting():
		"""No axis components inside axis components, in either direction."""
		chosen = state["chosen"]
		axis = state["axis"]
		value = float(chosen.axes[axis]) + state["step"]
		count = len(font.glyphs)
		outer = newComposite(font, TEST + "7", TEST)  # made of the test glyph, which has an axis component
		report.check("a glyph whose base has axis components is told so", engine.nestingProblem(font, outer, 0), "base")
		answer = engine.setAxisValue(font, outer, 0, chosen.id, axis, value)
		report.check("and gets no values", (answer, engine.describe(font, outer, 0)[2], len(font.glyphs)), (TEST, None, count + 1))
		report.check("a plain component has no helper for a slider to draw in", engine.preview(font, outer, 0, chosen.id, axis, value), False)
		engine.setComponent(font, outer, 0, scale=0.8, y=10.0)
		report.check("its size and height can still be set", [(round(outer.layers[m.id].components[0].scale.x, 4), outer.layers[m.id].components[0].componentName) for m in font.masters], [(0.8, TEST)] * len(font.masters))
		report.check("the glyph inside keeps its own values", (engine.nestingProblem(font, font.glyphForName_(TEST), 0), engine.describe(font, font.glyphForName_(TEST), 0)), (None, (state["base"], state["locations"], state["helper"])))
		made = [TEST + "7"]
		other = [g.name for g in font.glyphs if g.name in ("two", "three", "zero") and g.name != state["base"]]
		if other:
			inner = newComposite(font, TEST + "8", other[0])
			report.check("an ordinary composite may get values", engine.nestingProblem(font, inner, 0), None)
			user = newComposite(font, TEST + "9", TEST + "8")
			helper = engine.setAxisValue(font, user, 0, chosen.id, axis, value)
			helperGlyph = font.glyphForName_(helper)
			report.check("a composite can be the base: its helper holds outlines", (helper, [(len(helperGlyph.layers[m.id].paths) > 0, len(helperGlyph.layers[m.id].components)) for m in font.masters]), ("_" + TEST + "9.ax", [(True, 0)] * len(font.masters)))
			report.check("then that composite is told it is a base", engine.nestingProblem(font, inner, 0), "used")
			before = len(font.glyphs)
			answer = engine.setAxisValue(font, inner, 0, chosen.id, axis, value)
			report.check("and gets no values either", (answer, engine.describe(font, inner, 0)[2], len(font.glyphs)), (other[0], None, before))
			again = engine.setAxisValue(font, user, 0, chosen.id, axis, value - state["step"] / 2.0)
			report.check("the glyph that has values keeps taking new ones", (engine.nestingProblem(font, user, 0), again, engine.currentLocations(font, user, 0)[1][chosen.id][axis]), (None, helper, value - state["step"] / 2.0))
			made += [TEST + "9", TEST + "8"]
		for name in made:
			del font.glyphs[name]
		engine.removeUnused(font)
		report.check("nothing left behind", (len(font.glyphs), helperNames(font)), (count, sorted([state["helper"], state["second"]])))
		state["watcher"].tick()
	report.step("nesting", nesting)

	def loaded():
		if plugin is None:
			report.info("plug-in classes", "not checked (run without the plug-in)")
			return
		report.check("watching plug-in loaded", type(plugin).sharedInstance is plugin)
		report.check("a pass of the watching plug-in runs", isinstance(plugin.look(), list))
	report.step("loaded", loaded)

	def export():
		from fontTools.ttLib import TTFont
		interpolator = engine.Interpolator(font)
		locations = state["locations"]
		axis = state["axis"]
		values = sorted(set(float(m.axes[axis]) for m in font.masters))
		first = [m for m in font.masters if float(m.axes[axis]) == values[0]][0]
		second = [m for m in font.masters if float(m.axes[axis]) == values[1] and [v for i, v in enumerate(m.axes) if i != axis] == [v for i, v in enumerate(first.axes) if i != axis]][0]
		where = [float(v) for v in first.axes]
		where[axis] = (values[0] + values[1]) / 2.0
		instance = GSInstance()
		instance.name = "AXCTest"
		font.instances.append(instance)
		instance.axes = where
		try:
			result = instance.generate(Format="TTF", FontPath=folder, AutoHint=False, RemoveOverlap=False)
		except TypeError:
			result = instance.generate(format="TTF", fontPath=folder, autoHint=False, removeOverlap=False)
		report.info("static export answer", result)
		font.instances.remove(instance)
		files = glob.glob(os.path.join(folder, "*.ttf"))
		report.check("static file written", len(files), 1)
		a = box(interpolator.layer(state["base"], locations[first.id]))
		b = box(interpolator.layer(state["base"], locations[second.id]))
		expected = placed(tuple((x + y) / 2.0 for x, y in zip(a, b)))
		ttfont = TTFont(files[0])
		g = ttfont["glyf"][TEST]
		report.check("static outline half way between two masters", near((g.xMin, g.yMin, g.xMax, g.yMax), expected, 1.01))
		report.check("helpers are not in the exported font", [n for n in ttfont.getGlyphOrder() if n.endswith(engine.SUFFIX)], [])
		staticFile = files[0]
		try:
			result = font.export(format=GlyphsApp.VARIABLE, fontPath=folder)
		except TypeError:
			result = font.export(Format=GlyphsApp.VARIABLE, FontPath=folder)
		report.info("variable export answer", result)
		files = [f for f in glob.glob(os.path.join(folder, "*.ttf")) if f != staticFile]
		report.check("variable file written", len(files), 1)
		if files:
			from fontTools.varLib import instancer
			tags = [a.axisTag for a in TTFont(files[0])["fvar"].axes]
			report.check("helpers are not in the variable font", [n for n in TTFont(files[0]).getGlyphOrder() if n.endswith(engine.SUFFIX)], [])
			fontTags = [a.axisTag for a in font.axes]
			for master in font.masters:
				spot = dict((tag, float(master.axes[fontTags.index(tag)])) for tag in tags)
				part = instancer.instantiateVariableFont(TTFont(files[0]), spot)
				g = part["glyf"][TEST]
				expected = placed(box(interpolator.layer(state["base"], locations[master.id])))
				report.check("variable font at %s shows the base at %s" % (master.name, locations[master.id]), near((g.xMin, g.yMin, g.xMax, g.yMax), expected, 1.01))
	report.step("export", export)

	def saved():
		path = os.path.join(os.path.dirname(reportPath), "saved-%s.glyphs" % Glyphs.buildNumber)
		font.save(path)
		text = open(path, "rb").read().decode("utf-8", "replace")
		start = text.find("glyphname = %s;" % TEST)
		end = text.find("glyphname = ", start + 12)
		mine = text[start:end] if 0 <= start < end else ""
		report.check("the values are in the saved file, on the glyph's components", (mine.count(engine.KEY), ("ref = %s;" % state["helper"]) in mine or ('ref = "%s";' % state["helper"]) in mine), (len(font.masters), True))
	report.step("saved", saved)

	def live():
		"""The real panel of this window: show the test glyph, type a value, take a picture."""
		if plugin is None:
			return
		# (the plug-in's own module cannot be imported by name: every plug-in's main file is called plugin.py)
		panels = [p for p in palettes if p.font() is font]
		report.info("panels for this font", len(panels))
		if not panels:
			return
		panel = panels[0]
		state["panel"] = panel
		font.newTab("/" + TEST)
		layer = font.selectedLayers[0]
		masterId = layer.associatedMasterId
		state["masterId"] = masterId
		axis = state["axis"]
		panel.refresh()
		report.check("panel shows the test glyph", panel.target, (TEST, masterId))
		report.check("one field per axis", len(panel.axisFields), len(font.axes))
		wanted = state["locations"][masterId][axis]
		own = float(engine.masterById(font, masterId).axes[axis])
		report.check("field shows the value of this master", str(panel.axisFields[axis].stringValue()), "" if wanted == own else "%g" % wanted)
		slider = panel.axisSliders[axis]
		report.check("one slider per axis, over the masters' range and a quarter more, at the value", (len(panel.axisSliders), (slider.minValue(), slider.maxValue()), slider.doubleValue(), bool(slider.isEnabled())), (len(font.axes), engine.sliderRange(font, axis), wanted, True))
		low, high = engine.axisRange(font, axis)
		typed = (low + high) / 2.0 + 7
		count = len(font.glyphs)
		field = panel.axisFields[axis]
		field.setStringValue_("%g" % typed)
		panel.axisChanged_(field)
		glyph = font.glyphForName_(TEST)
		report.check("no error in the panel", panel.lastError, None)
		report.check("typing a value in the panel sets it", engine.currentLocations(font, glyph, 0)[1][masterId][axis], typed)
		report.check("without adding or removing glyphs", len(font.glyphs), count)
		interpolator = engine.Interpolator(font)
		location = engine.currentLocations(font, glyph, 0)[1][masterId]
		expected = box(interpolator.layer(state["base"], location))
		report.check("and the glyph shows it", near(size(drawnBox(glyph.layers[masterId])), (size(expected)[0] * SCALE, size(expected)[1] * SCALE)))
		# a slider: each value under the mouse is drawn, the last one is written
		slid = float(round(high + (high - low) * 0.1))
		there = list(location)
		there[axis] = slid
		panel.slide(axis, slid, True)
		report.check("dragging a slider shows the value and does not write it", (panel.pending, engine.currentLocations(font, glyph, 0)[1][masterId][axis], str(field.stringValue())), ((axis, slid), typed, "%g" % slid))
		expected = box(interpolator.layer(state["base"], there))
		report.check("the glyph shows it while dragging", near(size(drawnBox(glyph.layers[masterId])), (size(expected)[0] * SCALE, size(expected)[1] * SCALE)))
		panel.refresh()
		report.check("the panel keeps the dragged value meanwhile", str(field.stringValue()), "%g" % slid)
		panel.commit(*panel.pending)
		report.check("letting go writes the value, beyond the masters", (panel.lastError, panel.pending, engine.currentLocations(font, glyph, 0)[1][masterId][axis], slider.doubleValue()), (None, None, slid, slid))
		report.check("the glyph shows the written value", near(size(drawnBox(glyph.layers[masterId])), (size(expected)[0] * SCALE, size(expected)[1] * SCALE)))
		slider.setDoubleValue_(typed)
		panel.sliderMoved_(slider)  # a click on the slider's track: one message, no dragging
		report.check("a click on the slider writes at once", (panel.lastError, panel.pending, engine.currentLocations(font, glyph, 0)[1][masterId][axis]), (None, None, float(round(typed))))
		report.check("sliders: still without adding or removing glyphs", len(font.glyphs), count)
		# the first value of a plain component adds its helper: Glyphs 4 then answers an empty selection for a moment
		plain = newComposite(font, TEST + "6", state["base"])
		font.newTab("/" + TEST + "6")
		panel.refresh()
		report.check("panel shows a plain component", (panel.target, str(panel.axisFields[axis].stringValue())), ((TEST + "6", font.selectedLayers[0].associatedMasterId), ""))
		field.setStringValue_("%g" % typed)
		panel.axisChanged_(field)
		report.check("first value through the panel", (panel.lastError, engine.describe(font, plain, 0)[2]), (None, "_" + TEST + "6.ax"))
		selected = font.selectedLayers
		report.info("selection right after a glyph was added", len(selected) if selected else 0)
		field.setStringValue_("%g" % (typed + 5))
		panel.axisChanged_(field)
		report.check("the next value still works right away", (panel.lastError, engine.currentLocations(font, plain, 0)[1][masterId][axis]), (None, typed + 5))
		# the arrow keys in a field: one up or down, ten with Shift; an empty field starts from the master's own value
		arrows = newComposite(font, TEST + "9", state["base"])
		font.newTab("/" + TEST + "9")
		panel.refresh()
		own = float(engine.masterById(font, masterId).axes[axis])
		got = []
		for key in ("moveUp:", "moveUpAndModifySelection:", "moveDown:", "moveDownAndModifySelection:"):
			handled = field.textView_doCommandBySelector_(None, key)
			got.append((bool(handled), engine.currentLocations(font, arrows, 0)[1][masterId][axis], str(field.stringValue())))
		report.check("arrow keys in an axis field: 1, with Shift 10, from the master's own value", (panel.lastError, got), (None, [(True, own + 1, "%g" % (own + 1)), (True, own + 11, "%g" % (own + 11)), (True, own + 10, "%g" % (own + 10)), (True, own, "")]))
		report.check("other keys are left to the field", bool(field.textView_doCommandBySelector_(None, "insertNewline:")), False)

		def picture(name):
			view = panel.dialog
			view.layoutSubtreeIfNeeded()
			bounds = view.bounds()
			report.info("panel size", (bounds.size.width, bounds.size.height))
			if bounds.size.width > 1 and bounds.size.height > 1:
				rep = view.bitmapImageRepForCachingDisplayInRect_(bounds)
				view.cacheDisplayInRect_toBitmapImageRep_(bounds, rep)
				data = rep.representationUsingType_properties_(4, None)
				data.writeToFile_atomically_(os.path.join(os.path.dirname(reportPath), name % Glyphs.buildNumber), True)

		font.newTab("/" + TEST)
		panel.refresh()
		picture("panel-%s.png")

		# the panel fits the width of the sidebar that shows, whatever the width of its own view
		def drawn(control):
			"""Where the control draws (Glyphs 3 draws a button inset in its frame)."""
			return control.alignmentRectForFrame_(control.frame())

		def rightmost():
			return max(drawn(c).origin.x + drawn(c).size.width for c in panel.dialog.subviews() if not c.isHidden())

		def edges(controls):
			return [(round(drawn(c).origin.x), round(drawn(c).size.width)) for c in controls]

		def frames(controls):
			return [(round(c.frame().origin.x), round(c.frame().size.width)) for c in controls]

		def under(upper, lower):
			return [a.frame().origin.y + a.frame().size.height <= b.frame().origin.y + 0.5 for a, b in zip(upper, lower)]

		scroll = panel.watchedScroll
		usable = panel.usableWidth()
		report.info("widths: the panel's view, what shows of it, the sidebar", (panel.dialog.bounds().size.width, panel.dialog.visibleRect().size.width, scroll.contentSize().width if scroll is not None else None))
		chainWidths = []
		view = panel.dialog
		while view is not None:
			chainWidths.append((type(view).__name__.replace("NSKVONotifying_", ""), round(view.frame().size.width, 1)))
			view = view.superview()
		report.info("widths up from the panel", chainWidths)
		try:
			stack = panel.dialog.superview().superview()
			titles = {}
			for controller in stack.valueForKey_("_viewControllers") or []:
				titles[controller.view()] = str(controller.titleTextField().stringValue())
			report.info("width each pane of the sidebar asks for", [(titles.get(pane, "?"), round(pane.fittingSize().width, 1)) for pane in stack.arrangedSubviews()])
			report.info("width the panel itself asks for", round(panel.dialog.fittingSize().width, 1))
		except Exception:
			report.info("width each pane of the sidebar asks for", traceback.format_exc()[-300:])
		report.check("the panel follows the sidebar it is in", scroll is not None)
		report.check("it is placed for the width that shows", usable <= (scroll.contentSize().width if scroll is not None else usable) + 0.5)
		report.check("nothing goes past the width that shows", rightmost() <= usable - 7.5)
		report.check("fields have room for four figures", set(round(f.frame().size.width) for f in panel.axisFields), {44})
		report.check("only the axes: a name, a field and a slider each", sorted(type(c).__name__ for c in panel.dialog.subviews() if not c.isHidden() and c not in (panel.baseLabel, panel.masterLabel, panel.allButton, panel.resetButton)), sorted(["NSTextField", "AxisStepField", "NSSlider"] * len(font.axes)))
		report.check("each slider is under its axis' name and value, as wide as the panel", (under(panel.axisFields, panel.axisSliders), frames(panel.axisSliders)), ([True] * len(font.axes), [(8, round(usable - 16))] * len(font.axes)))
		report.check("the buttons start where the names do", edges([panel.allButton])[0][0], 8)
		if scroll is not None:
			scroll.layoutSubtreeIfNeeded()
			bounds = scroll.bounds()
			rep = scroll.bitmapImageRepForCachingDisplayInRect_(bounds)
			scroll.cacheDisplayInRect_toBitmapImageRep_(bounds, rep)
			rep.representationUsingType_properties_(4, None).writeToFile_atomically_(os.path.join(os.path.dirname(reportPath), "sidebar-%s.png" % Glyphs.buildNumber), True)
		panel.arrange(300)
		report.check("wide: sliders up to the edge, buttons side by side", (rightmost(), frames(panel.axisSliders), panel.allButton.frame().origin.y == panel.resetButton.frame().origin.y), (292.0, [(8, 284)] * len(panel.axisSliders), True))
		panel.arrange(105)
		report.check("narrow: buttons one above the other, nothing past the edge", (rightmost() <= 97.5, frames(panel.axisSliders), edges([panel.allButton, panel.resetButton]), panel.allButton.frame().origin.y < panel.resetButton.frame().origin.y), (True, [(8, 89)] * len(panel.axisSliders), [(8, 89), (8, 89)], True))
		panel.arrange()
		report.check("and back to the width there is", rightmost() <= usable - 7.5)
		# a glyph made of the test glyph: no values for it, and the panel says why
		newComposite(font, TEST + "7", TEST)
		font.newTab("/" + TEST + "7")
		panel.refresh()
		report.check("the panel says why a nested glyph gets no values", (panel.target[0], bool(panel.noteLabel.isHidden()), bool(panel.axisFields[axis].isEnabled()), bool(panel.axisSliders[axis].isEnabled())), (TEST + "7", False, False, False))
		report.info("the panel's note", str(panel.noteLabel.stringValue()))
		picture("panel-%s-nested.png")
	report.step("live", live)

	def finish():
		failures = [line for line in report.lines if not line["ok"]]
		with open(reportPath, "w") as handle:
			json.dump(dict(failures=len(failures), checks=len([l for l in report.lines if not l.get("info")]), lines=report.lines), handle, indent=1)
		return None

	# The running plug-in, left alone between passes of the run loop: each function below is one pass.
	if plugin is None or "panel" not in state:
		return finish()
	chain = {}

	def guarded(function, following):
		def step():
			with open(report.progress, "a") as handle:
				handle.write("%s  later: %s\n" % (time.strftime("%H:%M:%S"), function.__name__))
			try:
				function()
			except Exception:
				report.lines.append(dict(name="running plug-in", ok=False, got=traceback.format_exc()))
				return finish()
			endOfAction()
			return following
		return step

	def endOfAction():
		"""What a click or a key ends with: the application handles an event, and Glyphs closes the undo step."""
		from AppKit import NSApplication, NSEvent
		event = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(15, (0, 0), 0, 0, 0, None, 0, 0, 0)
		NSApplication.sharedApplication().postEvent_atStart_(event, False)

	def moveBase():
		glyph = font.glyphForName_(TEST)
		chain["layer"] = glyph.layers[state["masterId"]]
		chain["box"] = drawnBox(chain["layer"])
		base = font.glyphForName_(state["base"])
		for master in font.masters:
			for path in base.layers[master.id].paths:
				for node in path.nodes:
					node.position = (node.position.x + 40, node.position.y)

	def movedBase():
		moved = drawnBox(chain["layer"])
		scale = chain["layer"].components[0].scale.x
		report.check("the running plug-in follows an edit of the base glyph", near((moved[0] - chain["box"][0], moved[2] - chain["box"][2]), (40 * scale, 40 * scale)))
		base = font.glyphForName_(state["base"])
		for master in font.masters:
			for path in base.layers[master.id].paths:
				for node in path.nodes:
					node.position = (node.position.x - 40, node.position.y)

	def olderValues():
		report.check("and the edit back", near(drawnBox(chain["layer"]), chain["box"]))
		# as after an undo: older values on the component, no stamp, and the notice Glyphs posts
		glyph = font.glyphForName_(TEST)
		for master in font.masters:
			engine.setComponentData(glyph.layers[master.id].components[0], state["base"], state["locations"][master.id])
		plugin.watcherFor(font).snapshot()
		chain["count"] = len(font.glyphs)
		NSNotificationCenter.defaultCenter().postNotificationName_object_("NSUndoManagerDidUndoChangeNotification", glyph.undoManager())

	def afterOlderValues():
		interpolator = engine.Interpolator(font)
		expected = box(interpolator.layer(state["base"], state["locations"][state["masterId"]]))
		scale = chain["layer"].components[0].scale.x
		report.check("the running plug-in redraws after an undo is announced", near(size(drawnBox(chain["layer"])), (size(expected)[0] * scale, size(expected)[1] * scale)))
		report.check("without adding or removing glyphs either", len(font.glyphs), chain["count"])
		report.check("the watcher is still running", plugin.failed, False)

	# ---- real undo and redo: a value, a rotation, another value; back one by one and forth again ----
	UNDO = TEST + "8"

	def undoState():
		glyph = font.glyphForName_(UNDO)
		layer = glyph.layers[state["masterId"]]
		source, locations, helper = engine.describe(font, glyph, 0)
		return (helper, locations[state["masterId"]][state["axis"]], round(layer.components[0].rotation, 1), float(round(layer.width)), bool(glyph.undoManager().canRedo()))

	def perform(action):
		"""Undo or redo through the window, as the menu does."""
		glyph = font.glyphForName_(UNDO)
		responder = font.parent.windowController().window().firstResponder()
		chain["responder"] = type(responder).__name__
		if responder is not None and responder.tryToPerform_with_(action, None):
			return
		chain["responder"] += " (not taken: asked the glyph)"
		manager = glyph.undoManager()
		manager.undo() if action == "undo:" else manager.redo()

	def typeValue(value):
		panel = state["panel"]
		panel.refresh()
		field = panel.axisFields[state["axis"]]
		field.setStringValue_("%g" % value)
		panel.axisChanged_(field)
		return panel.lastError

	def undoSetup():
		axis = state["axis"]
		masterId = state["masterId"]
		own = [float(v) for v in engine.masterById(font, masterId).axes]
		low, high = engine.axisRange(font, axis)
		first = float(round(low + (high - low) * 0.25))
		second = float(round(low + (high - low) * 0.5))
		if abs(first - own[axis]) < 1 or abs(second - own[axis]) < 1:
			first, second = float(round(low + (high - low) * 0.7)), float(round(low + (high - low) * 0.85))
		interpolator = engine.Interpolator(font)

		def widthAt(name, value):
			there = list(own)
			there[axis] = value
			return float(round(interpolator.layer(name, there).width))  # whole units: Glyphs 4 interpolates unrounded and stores rounded

		chain["undo"] = None
		for name in ["a", "n", "o", "zero", "two", state["base"]]:
			glyph = font.glyphForName_(name)
			if glyph is None or engine.helperData(glyph) or len(glyph.layers[masterId].components):
				continue
			widths = (widthAt(name, own[axis]), widthAt(name, first), widthAt(name, second))
			if len(set(widths)) == 3:
				chain["undo"] = dict(base=name, own=own[axis], first=first, second=second, widths=widths)
				break
		report.info("undo test: base glyph, values, widths", chain["undo"])
		if chain["undo"] is None:
			return
		newComposite(font, UNDO, chain["undo"]["base"])
		font.newTab("/" + UNDO)

	def undoFirst():
		if chain["undo"] is None:
			return
		chain["helper"] = "_" + UNDO + ".ax"
		report.check("undo test: first value", (typeValue(chain["undo"]["first"]), state["panel"].target), (None, (UNDO, state["masterId"])))

	def undoRotate():
		if chain["undo"] is None:
			return
		u = chain["undo"]
		report.check("an aligned glyph has the width of its helper", undoState(), (chain["helper"], u["first"], 0.0, u["widths"][1], False))
		chain["helperUndo"] = str(font.glyphForName_(chain["helper"]).undoManager().undoMenuItemTitle())
		font.glyphForName_(UNDO).layers[state["masterId"]].components[0].rotation = 20

	def undoSecond():
		if chain["undo"] is None:
			return
		report.check("undo test: second value, on the rotated component", typeValue(chain["undo"]["second"]), None)

	def undoOne():
		if chain["undo"] is None:
			return
		u = chain["undo"]
		report.check("the rotation stays and the width follows", undoState(), (chain["helper"], u["second"], 20.0, u["widths"][2], False))
		perform("undo:")
		report.info("undo and redo go through", chain["responder"])

	def undoTwo():
		if chain["undo"] is None:
			return
		u = chain["undo"]
		report.check("undo 1 takes back the last value and its width, and can be redone", undoState(), (chain["helper"], u["first"], 20.0, u["widths"][1], True))
		glyph = font.glyphForName_(UNDO)
		interpolator = engine.Interpolator(font)
		there = engine.currentLocations(font, glyph, 0)[1][state["masterId"]]
		report.check("and the glyph shows the value that is back", near(size(drawnBox(font.glyphForName_(chain["helper"]).layers[state["masterId"]])), size(box(interpolator.layer(u["base"], there)))))
		perform("undo:")

	def undoThree():
		if chain["undo"] is None:
			return
		u = chain["undo"]
		report.check("undo 2 takes back the rotation only", undoState(), (chain["helper"], u["first"], 0.0, u["widths"][1], True))
		perform("undo:")

	def redoOne():
		if chain["undo"] is None:
			return
		u = chain["undo"]
		report.check("undo 3 takes back the first value: a plain component again", undoState(), (None, u["own"], 0.0, u["widths"][0], True))
		perform("redo:")

	def redoTwo():
		if chain["undo"] is None:
			return
		u = chain["undo"]
		report.check("redo 1 brings the first value back", undoState(), (chain["helper"], u["first"], 0.0, u["widths"][1], True))
		perform("redo:")

	def redoThree():
		if chain["undo"] is None:
			return
		u = chain["undo"]
		report.check("redo 2 brings the rotation back", undoState(), (chain["helper"], u["first"], 20.0, u["widths"][1], True))
		perform("redo:")

	def afterRedo():
		if chain["undo"] is None:
			return
		u = chain["undo"]
		report.check("redo 3 brings the second value back", undoState(), (chain["helper"], u["second"], 20.0, u["widths"][2], False))
		helper = font.glyphForName_(chain["helper"])
		# (a glyph is born with one step, its name; filling it must not add any)
		report.check("a helper gathers no undo steps of its own", str(helper.undoManager().undoMenuItemTitle()), chain["helperUndo"])
		report.check("the watcher is still running after the undos", plugin.failed, False)

	order = [
		moveBase, movedBase, olderValues, afterOlderValues,
		undoSetup, undoFirst, undoRotate, undoSecond, undoOne, undoTwo, undoThree, redoOne, redoTwo, redoThree, afterRedo,
	]
	step = finish
	for function in reversed(order):
		step = guarded(function, step)
	return step
