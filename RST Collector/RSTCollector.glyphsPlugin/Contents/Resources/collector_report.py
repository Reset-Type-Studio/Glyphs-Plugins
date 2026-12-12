# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""RST Collector: the report. Every month and every year of one person's log added up
and written as one HTML page that needs nothing else to be opened or sent.
Nothing here knows about Glyphs: python3 collector_report.py <log folder> <name> writes it."""
from __future__ import division, print_function, unicode_literals

import calendar
import datetime
import io
import json
import os
import sys

from collector_core import fileStem, logFiles

TOP_GLYPHS = 30
TOP_LIST = 15
TOP_POINTS = 400  # glyphs drawn in the chart of time and nodes
GROWTH_POINTS = 60  # points of a growth line
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
TOOLS = {
	"SelectTool": "Select", "DrawTool": "Draw", "TextTool": "Text", "PenTool": "Pencil", "PrimitivesTool": "Primitives",
	"RotateTool": "Rotate", "ScaleTool": "Scale", "TrueTypeTool": "TrueType hinting", "ZoomTool": "Zoom", "HandTool": "Hand",
	"AnnotationTool": "Annotation", "MeasurementTool": "Measurement", "EraserTool": "Eraser", "KnifeTool": "Knife", "SelectAllLayersTool": "Select all layers",
}
WINDOWS = {"GSFontInfoWindowController": "Font Info", "GSMacroWindowController": "Macro Panel", "dialog": "Dialogs"}
ACTIVITIES = ("drawing", "spacing", "kerning", "looking")
SESSION_BUCKETS = ((15 * 60, "Under 15 min"), (30 * 60, "15 to 30 min"), (60 * 60, "30 min to 1 h"), (2 * 3600, "1 to 2 h"), (4 * 3600, "2 to 4 h"), (None, "4 h or more"))
REVISIT_BUCKETS = ((1, "1 day"), (2, "2 days"), (5, "3 to 5 days"), (10, "6 to 10 days"), (None, "11 days or more"))
GROWTH_FIELDS = ("glyphs", "composite", "nodes", "kerning", "features", "masters")


def load(path):
	"""The records of a log file. A line that cannot be read (a crash in the middle
	of a write) is skipped."""
	records = []
	with io.open(path, "r", encoding="utf-8") as handle:
		for line in handle:
			line = line.strip()
			if not line:
				continue
			try:
				record = json.loads(line)
			except ValueError:
				continue
			if isinstance(record, dict):
				records.append(record)
	return records


def middle(values):
	values = sorted(values)
	if not values:
		return 0.0
	half = len(values) // 2
	return values[half] if len(values) % 2 else (values[half - 1] + values[half]) / 2.0


def bucketRows(values, buckets):
	"""[{"label", "count"}] for values sorted into buckets by upper limit (None: no limit)."""
	rows = [{"label": label, "count": 0} for limit, label in buckets]
	for value in values:
		for index, (limit, label) in enumerate(buckets):
			if limit is None or value <= limit:
				rows[index]["count"] += 1
				break
	return rows


def glyphGroup(entry):
	"""The row of "time per glyph, by type" a glyph belongs to. Composites go
	together: they take no drawing, whatever letter they are."""
	if entry["kind"] == "composite":
		return "Composites"
	category = entry.get("cat") or "Other"
	script = entry.get("script")
	suffix = " (%s)" % script if script and script != "latin" else ""
	if category == "Letter":
		case = {"upper": "Uppercase", "lower": "Lowercase", "smallcaps": "Small caps", "minor": "Superiors and inferiors"}.get(entry.get("case"), "Other letters")
		return case + suffix
	return {"Number": "Figures", "Punctuation": "Punctuation", "Symbol": "Symbols", "Mark": "Marks", "Separator": "Spaces"}.get(category, category) + suffix


def aggregate(records, series):
	"""One period added up. series: [(key, short label, long label)], the days of a
	month or the months of a year; a record belongs to the key its end date starts with."""
	total = 0.0
	where = {"edit": 0.0, "font": 0.0, "other": 0.0}
	activities = dict((name, 0.0) for name in ACTIVITIES)
	windows = {}
	byKey = dict((key, 0.0) for key, short, full in series)
	keyLength = len(series[0][0]) if series else 0
	days = {}
	hours = [0.0] * 24
	weekdays = [0.0] * 7
	fonts = {}
	glyphs = {}
	tools = {}
	added, removed, renamed = {}, set(), 0
	commands = {}
	exports = 0
	snapshots = {}  # (family, file) -> [(time, record)]
	launches = {}
	clock = {"open": 0.0, "front": 0.0, "idle": 0.0, "work": 0.0}
	blocks = []
	kerning = {}  # family -> counts
	errors = 0

	def fontEntry(family):
		return fonts.setdefault(family, {"secs": 0.0, "glyphs": set(), "masters": set(), "layers": set(), "added": 0, "removed": 0})

	def glyphEntry(family, name):
		return glyphs.setdefault((family, name), {
			"secs": 0.0, "edits": 0, "undos": 0, "kind": None, "cat": None, "script": None, "case": None,
			"layers": set(), "days": set(), "touched": False, "nodes": None, "contours": None, "seen": "",
			"masters": {},  # "Regular" or "Regular / {400}" -> time and edits in that master
		})

	def masterEntry(entry, label):
		return entry["masters"].setdefault(label, {"secs": 0.0, "edits": 0, "undos": 0, "nodes": None, "seen": "", "days": set()})

	def kerningEntry(family):
		return kerning.setdefault(family, {"secs": 0.0, "pairs": 0, "changes": 0, "added": 0, "removed": 0, "auto": 0})

	for record in records:
		kind = record.get("t")
		family = record.get("font") or "?"
		if kind == "session":
			app = record.get("app") or "?"
			launches[app] = launches.get(app, 0) + 1
		elif kind == "work":
			secs = float(record.get("secs") or 0.0)
			end = record.get("end") or ""
			total += secs
			place = record.get("where") if record.get("where") in where else "other"
			where[place] += secs
			if place == "other":
				window = WINDOWS.get(record.get("window"), "Other windows")
				windows[window] = windows.get(window, 0.0) + secs
			if end[:keyLength] in byKey:
				byKey[end[:keyLength]] += secs
			days[end[:10]] = days.get(end[:10], 0.0) + secs
			try:
				moment = datetime.datetime.strptime(end[:19], "%Y-%m-%dT%H:%M:%S")
				hours[moment.hour] += secs
				weekdays[moment.weekday()] += secs
			except ValueError:
				pass
			if record.get("font"):
				fontEntry(family)["secs"] += secs
			if place == "edit":
				activity = record.get("activity") if record.get("activity") in activities else "looking"
				activities[activity] += secs
				if activity == "kerning":
					kerningEntry(family)["secs"] += secs
				if record.get("tool"):
					tools[record["tool"]] = tools.get(record["tool"], 0.0) + secs
				if record.get("glyph"):
					entry = glyphEntry(family, record["glyph"])
					layer = record.get("master") or "?"
					if record.get("layer"):
						layer += " / " + record["layer"]
					inMaster = masterEntry(entry, layer)
					if activity != "kerning":
						entry["secs"] += secs  # kerning time belongs to the pair, not to the glyph
						inMaster["secs"] += secs
					if record.get("nodes") is not None and end >= inMaster["seen"]:
						inMaster["nodes"] = int(record["nodes"])
						inMaster["seen"] = end
					for field in ("kind", "cat", "script", "case"):
						entry[field] = record.get(field) or entry[field]
					if record.get("nodes") is not None and end >= entry["seen"]:
						entry["nodes"] = int(record["nodes"])
						entry["contours"] = int(record.get("contours") or 0)
						entry["seen"] = end
					entry["undos"] += int(record.get("undos") or 0)
					inMaster["undos"] += int(record.get("undos") or 0)
					edits = int(record.get("edits") or 0)
					if edits:
						entry["edits"] += edits
						entry["touched"] = True
						entry["days"].add(end[:10])
						entry["layers"].add(layer)
						inMaster["edits"] += edits
						inMaster["days"].add(end[:10])
		elif kind == "change":
			kinds = record.get("kinds") or {}
			for name, layers in (record.get("glyphs") or {}).items():
				entry = glyphEntry(family, name)
				entry["touched"] = True
				entry["kind"] = kinds.get(name) or entry["kind"]
				entry["layers"].update(layers or ())
		elif kind == "glyphs":
			for name, glyphKind in (record.get("added") or {}).items():
				added[(family, name)] = glyphKind
				removed.discard((family, name))
			for name in record.get("removed") or ():
				if (family, name) in added:
					del added[(family, name)]  # came and went within the period
				else:
					removed.add((family, name))
			for old, new in (record.get("renamed") or {}).items():
				renamed += 1
				if (family, old) in added:
					added[(family, new)] = added.pop((family, old))
		elif kind == "font":
			if record.get("event") == "export":
				exports += int(record.get("count") or 0)
			elif "glyphs" in record:
				snapshots.setdefault((family, record.get("file") or "?"), []).append((record.get("time") or "", record))
		elif kind == "kerning":
			entry = kerningEntry(family)
			for field in ("pairs", "changes", "added", "removed", "auto"):
				entry[field] += int(record.get(field) or 0)
		elif kind == "clock":
			for field in clock:
				clock[field] += float(record.get(field) or 0.0)
		elif kind == "block":
			blocks.append((record.get("end") or "", float(record.get("secs") or 0.0)))
		elif kind == "menu":
			for command, count in (record.get("counts") or {}).items():
				commands[command] = commands.get(command, 0) + int(count)
		elif kind == "error":
			errors += 1

	# A glyph that was added counts as a composite if that is what it still is.
	for key in list(added):
		if key in glyphs and glyphs[key]["kind"]:
			added[key] = glyphs[key]["kind"]
	worked = dict((key, entry) for key, entry in glyphs.items() if entry["touched"])
	for (family, name), entry in worked.items():
		font = fontEntry(family)
		font["glyphs"].add(name)
		for layer in entry["layers"]:
			font["layers"].add((name, layer))
			font["masters"].add(layer.split(" / ")[0])
	for (family, name) in added:
		fontEntry(family)["added"] += 1
	for (family, name) in removed:
		fontEntry(family)["removed"] += 1

	workedKinds = {}
	for entry in worked.values():
		workedKinds[entry["kind"] or "unknown"] = workedKinds.get(entry["kind"] or "unknown", 0) + 1

	# Time per glyph: glyphs that were worked on and had time spent in them.
	timed = [entry for entry in worked.values() if entry["secs"] >= 1.0]
	drawn = [entry for entry in timed if entry["kind"] not in ("composite", "empty")]
	sized = [entry for entry in drawn if entry["nodes"]]
	nodeSum = sum(entry["nodes"] for entry in sized)
	groups = {}
	for entry in timed:
		groups.setdefault(glyphGroup(entry), []).append(entry)
	groupRows = []
	for label, entries in groups.items():
		values = [entry["secs"] for entry in entries]
		withNodes = [entry["nodes"] for entry in entries if entry["nodes"]]
		groupRows.append({"label": label, "count": len(values), "secs": sum(values), "mean": sum(values) / len(values), "median": middle(values),
			"nodes": (sum(withNodes) / len(withNodes)) if withNodes else None})
	groupRows.sort(key=lambda row: (row["label"] == "Composites", -row["mean"]))

	points = sorted(sized, key=lambda entry: -entry["secs"])[:TOP_POINTS]
	names = dict((id(entry), key) for key, entry in glyphs.items())

	# Revisits: on how many different days each glyph was changed by hand.
	dayCounts = [len(entry["days"]) for entry in worked.values() if entry["days"]]

	scripts = {}
	filters = {}
	others = {}
	for command, count in commands.items():
		if command.startswith("Script > "):
			entry = scripts.setdefault(command.split(" > ")[-1], {"menu": 0, "fast": 0})
			entry["menu"] += count
		elif command.startswith("FastScripts > "):
			entry = scripts.setdefault(command[len("FastScripts > "):], {"menu": 0, "fast": 0})
			entry["fast"] += count
		elif command.startswith("Filter > "):
			filters[command[len("Filter > "):]] = filters.get(command[len("Filter > "):], 0) + count
		else:
			others[command] = others.get(command, 0) + count

	def ranked(counts, limit):
		rows = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
		return [{"name": name, "count": count} for name, count in rows[:limit]], max(0, len(rows) - limit)

	scriptRows = sorted(({"name": name, "count": entry["menu"] + entry["fast"], "menu": entry["menu"], "fast": entry["fast"]} for name, entry in scripts.items()), key=lambda row: (-row["count"], row["name"]))
	filterRows, filterMore = ranked(filters, TOP_LIST)
	commandRows, commandMore = ranked(others, TOP_LIST)

	fontRows = []
	for family, font in sorted(fonts.items(), key=lambda pair: (-pair[1]["secs"], pair[0])):
		fontRows.append({"name": family, "secs": font["secs"], "glyphs": len(font["glyphs"]), "masters": len(font["masters"]), "layers": len(font["layers"]), "added": font["added"], "removed": font["removed"]})

	# Growth: each file from the first to the last time it was opened or saved in the period.
	growth = []
	for (family, fileName), shots in snapshots.items():
		shots.sort(key=lambda pair: pair[0])
		first, last = shots[0][1], shots[-1][1]
		step = max(1, len(shots) // GROWTH_POINTS)
		line = [shot.get("glyphs") for when, shot in shots[::step]]
		if line[-1] != last.get("glyphs") or len(shots) % step:
			line.append(last.get("glyphs"))
		growth.append({
			"name": family, "file": fileName, "from": shots[0][0][:10], "to": shots[-1][0][:10], "count": len(shots),
			"first": dict((field, first.get(field)) for field in GROWTH_FIELDS), "last": dict((field, last.get(field)) for field in GROWTH_FIELDS),
			"line": line,
		})
	growth.sort(key=lambda row: (-(fonts.get(row["name"], {}).get("secs") or 0.0), row["name"], row["file"]))

	kerningTotal = {"secs": 0.0, "pairs": 0, "changes": 0, "added": 0, "removed": 0, "auto": 0}
	kerningRows = []
	for family, entry in kerning.items():
		for field in kerningTotal:
			kerningTotal[field] += entry[field]
		if entry["pairs"] or entry["auto"] or entry["secs"] >= 60.0:
			row = dict(entry)
			row["name"] = family
			kerningRows.append(row)
	kerningRows.sort(key=lambda row: (-row["secs"], -row["pairs"], row["name"]))
	kerningTotal["fonts"] = kerningRows

	blockSecs = [secs for end, secs in blocks if secs > 0]
	blockDays = set(end[:10] for end, secs in blocks if secs > 0)

	glyphRows = sorted(((entry["secs"], family, name, entry) for (family, name), entry in glyphs.items() if entry["secs"] >= 1.0), key=lambda item: (-item[0], item[2]))

	def masterRows(entry):
		# "layer": a layer that is not the master itself (brace, bracket, a dated backup copy…)
		rows = [{"name": label, "master": label.split(" / ")[0], "layer": " / " in label, "secs": m["secs"], "edits": m["edits"], "undos": m["undos"],
			"nodes": m["nodes"], "days": len(m["days"])} for label, m in entry["masters"].items() if m["secs"] >= 1.0 or m["edits"]]
		return sorted(rows, key=lambda row: (-row["secs"], row["name"]))

	# The same glyph name added up over every font and master («a» in all of them together).
	letters = {}
	for (family, name), entry in glyphs.items():
		if entry["secs"] < 1.0:
			continue
		letter = letters.setdefault(name, {"secs": 0.0, "edits": 0, "undos": 0, "fonts": set(), "masters": set(), "days": set(), "kind": ""})
		letter["secs"] += entry["secs"]
		letter["edits"] += entry["edits"]
		letter["undos"] += entry["undos"]
		letter["fonts"].add(family)
		letter["days"].update(entry["days"])
		letter["kind"] = letter["kind"] or entry["kind"] or ""
		for row in masterRows(entry):
			letter["masters"].add((family, row["master"]))      # masters only, not their extra layers
	letterRows = sorted(letters.items(), key=lambda pair: (-pair[1]["secs"], pair[0]))
	activeDays = len([day for day, secs in days.items() if secs >= 60.0])
	return {
		"secs": total,
		"where": where,
		"activities": activities,
		"windows": sorted(({"name": name, "secs": secs} for name, secs in windows.items()), key=lambda row: -row["secs"]),
		"series": [{"label": short, "full": full, "secs": byKey[key]} for key, short, full in series],
		"days": activeDays,
		"hours": hours,
		"weekdays": weekdays,
		"worked": len(worked),
		"workedKinds": workedKinds,
		"layers": sum(len(entry["layers"]) for entry in worked.values()),
		"masters": sum(len(font["masters"]) for font in fonts.values()),
		"fontsWorked": len([font for font in fonts.values() if font["glyphs"]]),
		"added": len(added),
		"addedComposite": len([kind for kind in added.values() if kind == "composite"]),
		"removed": len(removed),
		"renamed": renamed,
		"exports": exports,
		"perGlyph": {
			"count": len(drawn), "median": middle([entry["secs"] for entry in drawn]), "mean": sum(entry["secs"] for entry in drawn) / len(drawn) if drawn else 0.0,
			"sized": len(sized), "per100": (sum(entry["secs"] for entry in sized) / nodeSum * 100.0) if nodeSum else None,
			"nodes": middle([entry["nodes"] for entry in sized]) if sized else None,
		},
		"points": [{"n": names[id(entry)][1], "f": names[id(entry)][0], "s": round(entry["secs"], 1), "k": entry["nodes"]} for entry in points],
		"fonts": fontRows,
		"glyphs": [{"name": name, "font": family, "secs": secs, "edits": entry["edits"], "undos": entry["undos"], "kind": entry["kind"] or "",
			"nodes": entry["nodes"], "days": len(entry["days"]), "masters": masterRows(entry)} for secs, family, name, entry in glyphRows[:TOP_GLYPHS]],
		"glyphsMore": max(0, len(glyphRows) - TOP_GLYPHS),
		"letters": [{"name": name, "secs": letter["secs"], "edits": letter["edits"], "undos": letter["undos"], "fonts": len(letter["fonts"]),
			"masters": len(letter["masters"]), "days": len(letter["days"]), "kind": letter["kind"]} for name, letter in letterRows[:TOP_GLYPHS]],
		"lettersMore": max(0, len(letterRows) - TOP_GLYPHS),
		"groups": groupRows,
		"revisits": {"glyphs": len(dayCounts), "again": len([count for count in dayCounts if count > 1]), "mean": (sum(dayCounts) / len(dayCounts)) if dayCounts else 0.0,
			"buckets": bucketRows(dayCounts, REVISIT_BUCKETS)},
		"sessions": {"count": len(blockSecs), "secs": sum(blockSecs), "median": middle(blockSecs), "longest": max(blockSecs) if blockSecs else 0.0,
			"perDay": (len(blockSecs) / len(blockDays)) if blockDays else 0.0, "buckets": bucketRows(blockSecs, SESSION_BUCKETS)},
		"clock": clock if clock["open"] > 0 else None,
		"kerning": kerningTotal,
		"growth": growth,
		"tools": sorted(({"name": TOOLS.get(tool, tool), "secs": secs} for tool, secs in tools.items()), key=lambda row: -row["secs"]),
		"scripts": scriptRows[:TOP_LIST],
		"scriptsMore": max(0, len(scriptRows) - TOP_LIST),
		"scriptRuns": sum(row["count"] for row in scriptRows),
		"filters": filterRows,
		"filtersMore": filterMore,
		"commands": commandRows,
		"commandsMore": commandMore,
		"undo": others.get("Edit > Undo", 0),
		"launches": dict(sorted(launches.items())),
		"errors": errors,
	}


def periodOf(record):
	"""The month a record belongs to: "2026-12"."""
	return (record.get("end") or record.get("time") or record.get("start") or "")[:7]


def collect(folder, user, extra=None):
	"""{"2026": {"year": summary, "months": {"12": summary}}} from every log file of one
	person, plus extra records that are not written yet (the work session going on)."""
	byMonth = {}
	sources = [load(path) for path in logFiles(folder, user)] + [list(extra or ())]
	for records in sources:
		for record in records:
			month = periodOf(record)
			if len(month) == 7:
				byMonth.setdefault(month, []).append(record)
	years = {}
	for month in sorted(byMonth):
		try:
			year, number = int(month[:4]), int(month[5:7])
		except ValueError:
			continue
		if not 1 <= number <= 12:
			continue
		dayCount = calendar.monthrange(year, number)[1]
		series = []
		for day in range(1, dayCount + 1):
			date = datetime.date(year, number, day)
			series.append(("%s-%02d" % (month, day), str(day), "%s %d %s" % (WEEKDAYS[date.weekday()], day, MONTHS[number - 1])))
		summary = aggregate(byMonth[month], series)
		summary["title"] = "%s %d" % (MONTHS[number - 1], year)
		years.setdefault(str(year), {"months": {}})["months"]["%02d" % number] = summary
	for year, entry in years.items():
		records = []
		for month in sorted(byMonth):
			if month.startswith(year):
				records.extend(byMonth[month])
		series = [("%s-%02d" % (year, number), MONTHS[number - 1][:3], "%s %s" % (MONTHS[number - 1], year)) for number in range(1, 13)]
		entry["year"] = aggregate(records, series)
		entry["year"]["title"] = year
	return years


def reportPath(folder, user):
	return os.path.join(folder, "%s RST Collector Report.html" % fileStem(user))


def build(folder, user, header=None, extra=None):
	"""Writes "<name> RST Collector Report.html" in the log folder and returns its path,
	or None when nothing has been recorded. header: who made it, from which Glyphs, when."""
	years = collect(folder, user, extra)
	if not years:
		return None
	data = {"user": user, "years": years}
	data.update(header or {})
	payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
	page = PAGE.replace("/*DATA*/", payload).replace("<!--TITLE-->", escape("%s · RST Collector" % user))
	target = reportPath(folder, user)
	partial = target + ".part"
	with io.open(partial, "w", encoding="utf-8") as handle:
		handle.write(page)
	os.replace(partial, target)
	return target


def escape(text):
	return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title><!--TITLE--></title>
<style>
:root {
	color-scheme: light;
	--plane: #f9f9f9; --surface: #ffffff; --ink: #191919; --ink-2: #666666;
	--grid: #e7e7e7; --axis: #c2c2c2; --border: rgba(11,11,11,0.10); --wash: rgba(11,11,11,0.05);
	--series-1: #257de0; --series-2: #f47230; --series-3: #00b894; --series-4: #f2a600; --track: #cce3fd;
	--on-1: #ffffff; --on-2: #ffffff; --on-3: #ffffff; --on-4: #0b0b0b;
}
@media (prefers-color-scheme: dark) {
	:root {
		color-scheme: dark;
		--plane: #0b0b0b; --surface: #191919; --ink: #efefef; --ink-2: #9c9c9c;
		--grid: #303030; --axis: #474747; --border: rgba(255,255,255,0.10); --wash: rgba(255,255,255,0.07);
		--series-1: #338ced; --series-2: #e76624; --series-3: #00a888; --series-4: #d28e05; --track: #0e3d7e;
		--on-4: #ffffff;
	}
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body { margin: 0; background: var(--plane); color: var(--ink); font: 14px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; }
.page { max-width: 1120px; margin: 0 auto; padding: 40px 24px 64px; }
.mono { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 0.93em; }
.num { font-variant-numeric: tabular-nums; }
.dim { color: var(--ink-2); }
tr.sub td { color: var(--ink-2); font-size: 0.93em; padding-top: 2px; padding-bottom: 2px; }
tr.sub .meter-bar { opacity: 0.45; }

header.top { display: flex; align-items: flex-end; justify-content: space-between; gap: 24px; flex-wrap: wrap; margin-bottom: 28px; }
.eyebrow { font-size: 12px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--ink-2); }
h1 { margin: 2px 0 0; font-size: 30px; line-height: 1.15; font-weight: 650; letter-spacing: -0.01em; }
.meta { font-size: 12px; color: var(--ink-2); text-align: right; line-height: 1.6; }

.filters { display: flex; flex-direction: column; gap: 8px; margin-bottom: 28px; }
.pills { display: flex; flex-wrap: wrap; gap: 6px; }
.pill { appearance: none; border: 1px solid var(--border); background: var(--surface); color: var(--ink); font: inherit; font-size: 13px; padding: 5px 12px; border-radius: 999px; cursor: pointer; }
.pill:hover { background: var(--wash); }
.pill[aria-pressed="true"] { background: var(--ink); color: var(--surface); border-color: var(--ink); }
.pill:disabled { color: var(--ink-2); opacity: 0.45; cursor: default; background: transparent; }
.pill:focus-visible, .bar:focus-visible, .seg:focus-visible { outline: 2px solid var(--series-1); outline-offset: 2px; }

h2.period { margin: 0 0 16px; font-size: 20px; font-weight: 600; }
.tiles { display: grid; grid-template-columns: 1.7fr repeat(5, 1fr); gap: 12px; margin-bottom: 12px; }
.card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 18px 20px; min-width: 0; }
.tile .label { font-size: 13px; color: var(--ink-2); }
.tile .value { font-size: 28px; font-weight: 600; line-height: 1.2; margin-top: 6px; letter-spacing: -0.01em; }
.tile.hero .value { font-size: 48px; line-height: 1.05; letter-spacing: -0.02em; white-space: nowrap; }
.tile .sub { font-size: 12px; color: var(--ink-2); margin-top: 6px; }
.grid { display: grid; grid-template-columns: repeat(12, 1fr); gap: 12px; }
.span-12 { grid-column: span 12; } .span-3 { grid-column: span 3; } .span-8 { grid-column: span 8; } .span-7 { grid-column: span 7; } .span-6 { grid-column: span 6; } .span-5 { grid-column: span 5; } .span-4 { grid-column: span 4; }
.card h3 { margin: 0; font-size: 15px; font-weight: 600; }
.card .note { margin: 2px 0 0; font-size: 12px; color: var(--ink-2); }
.card .body { margin-top: 16px; }
.empty { color: var(--ink-2); font-size: 13px; padding: 8px 0; }

/* columns */
.cols { display: grid; grid-template-columns: auto 1fr; column-gap: 8px; padding-top: 14px; }
.cols .yaxis { position: relative; font-size: 11px; color: var(--ink-2); min-width: 30px; }
.cols .yaxis span { position: absolute; right: 0; transform: translateY(50%); white-space: nowrap; }
.cols .plot { position: relative; border-bottom: 1px solid var(--axis); }
.cols .gridline { position: absolute; left: 0; right: 0; height: 1px; background: var(--grid); }
.cols .slots { position: absolute; inset: 0; display: flex; align-items: flex-end; }
.cols .slot { flex: 1 1 0; height: 100%; display: flex; align-items: flex-end; justify-content: center; position: relative; padding: 0 1px; min-width: 0; }
.cols .bar { width: 100%; max-width: 24px; background: var(--series-1); border-radius: 4px 4px 0 0; min-height: 0; }
.cols .slot:hover .bar, .cols .bar:focus-visible { filter: brightness(1.15); }
.cols .cap { position: absolute; left: 50%; transform: translateX(-50%); font-size: 11px; white-space: nowrap; color: var(--ink); pointer-events: none; padding-bottom: 3px; }
.cols .xaxis { grid-column: 2; display: flex; font-size: 11px; color: var(--ink-2); padding-top: 6px; }
.cols .xaxis span { flex: 1 1 0; text-align: center; min-width: 0; white-space: nowrap; overflow: visible; }

/* one whole split into parts */
.split { display: flex; gap: 2px; height: 28px; }
.seg { border-radius: 4px; min-width: 0; display: flex; align-items: center; padding: 0 8px; font-size: 12px; font-weight: 600; white-space: nowrap; }
.legend { display: flex; flex-wrap: wrap; gap: 6px 20px; margin-top: 12px; font-size: 13px; }
.legend .key { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 7px; }
.legend .dim { margin-left: 6px; }

/* ranked rows */
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th { text-align: left; font-weight: 500; font-size: 12px; color: var(--ink-2); padding: 0 12px 8px 0; white-space: nowrap; }
td { padding: 5px 12px 5px 0; vertical-align: middle; border-top: 1px solid var(--grid); }
tr:first-child td { border-top: 0; }
th.r, td.r { text-align: right; white-space: nowrap; } th:last-child, td:last-child { padding-right: 0; }
td.name { max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
td.meter { width: 38%; }
.meter-bar { height: 8px; border-radius: 0 4px 4px 0; background: var(--series-1); min-width: 2px; }
.scroll { overflow-x: auto; }
.more { font-size: 12px; color: var(--ink-2); margin-top: 10px; }
details.table { margin-top: 14px; font-size: 12px; }
.figures { display: flex; flex-wrap: wrap; gap: 10px 28px; margin-bottom: 16px; }
.figure .value { font-size: 22px; font-weight: 600; line-height: 1.2; letter-spacing: -0.01em; }
.figure .label { font-size: 12px; color: var(--ink-2); }
svg.scatter { display: block; width: 100%; height: auto; overflow: visible; }
svg .grid { stroke: var(--grid); stroke-width: 1; }
svg .axis { stroke: var(--axis); stroke-width: 1; }
svg .pace { stroke: var(--ink-2); stroke-width: 1; opacity: 0.6; }
svg .tick { fill: var(--ink-2); font-size: 11px; font-variant-numeric: tabular-nums; }
svg .label-halo { paint-order: stroke; stroke: var(--surface); stroke-width: 4px; stroke-linejoin: round; }
svg .dot { fill: var(--series-1); stroke: var(--surface); stroke-width: 2; }
svg .halo { fill: none; stroke: var(--ink); stroke-width: 2; pointer-events: none; }
svg.spark { display: block; overflow: visible; }
svg .spark-line { fill: none; stroke: var(--series-1); stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
.change { color: var(--ink-2); }
details.table summary { cursor: pointer; color: var(--ink-2); width: max-content; }
details.table table { margin-top: 10px; max-width: 360px; }

#tip { position: fixed; z-index: 10; pointer-events: none; background: var(--ink); color: var(--surface); border-radius: 8px; padding: 7px 10px; font-size: 12px; line-height: 1.35; box-shadow: 0 4px 16px rgba(0,0,0,0.18); display: none; max-width: 260px; }
#tip b { display: block; font-size: 14px; font-weight: 600; }
footer { margin-top: 28px; font-size: 12px; color: var(--ink-2); line-height: 1.6; }

@media (max-width: 1100px) {
	.tiles { grid-template-columns: repeat(3, 1fr); }
}
@media (max-width: 900px) {
	.tiles { grid-template-columns: repeat(2, 1fr); } .tile.hero { grid-column: span 2; }
	.span-8, .span-7, .span-6, .span-5, .span-4, .span-3 { grid-column: span 12; }
	.meta { text-align: left; }
}
@media print {
	body { background: #fff; } .filters, details.table { display: none; } .card { break-inside: avoid; }
}
</style>
</head>
<body>
<div class="page">
	<header class="top">
		<div><div class="eyebrow">RST Collector · Glyphs</div><h1 id="who"></h1></div>
		<div class="meta" id="meta"></div>
	</header>
	<div class="filters">
		<div class="pills" id="years" role="group" aria-label="Year"></div>
		<div class="pills" id="months" role="group" aria-label="Month"></div>
	</div>
	<main id="report"></main>
	<footer id="foot"></footer>
</div>
<div id="tip" role="status"></div>
<script type="application/json" id="data">/*DATA*/</script>
<script>
"use strict";
var DATA = JSON.parse(document.getElementById("data").textContent);
var MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
var WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
var state = { year: null, month: null };

function el(tag, className, text) {
	var node = document.createElement(tag);
	if (className) node.className = className;
	if (text !== undefined && text !== null) node.textContent = text;
	return node;
}
function duration(secs) {
	var minutes = Math.round(secs / 60);
	if (minutes < 1) return secs > 0 ? "<1 min" : "0 min";
	if (minutes < 60) return minutes + " min";
	if (minutes >= 6000) return count(Math.round(minutes / 60)) + " h";  // past 100 hours the minutes are noise
	var rest = minutes % 60;
	return Math.floor(minutes / 60) + " h " + (rest < 10 ? "0" : "") + rest;
}
function count(number) { return Number(number).toLocaleString("en-US"); }
function plural(number, word, many) { return count(number) + " " + (number === 1 ? word : (many || word + "s")); }

/* ---- tooltip: the same on hover and on keyboard focus ---- */
var tip = document.getElementById("tip");
function showTip(target, value, label, x, y) {
	tip.textContent = "";
	tip.appendChild(el("b", null, value));
	tip.appendChild(document.createTextNode(label));
	tip.style.display = "block";
	var box = tip.getBoundingClientRect();
	if (x === undefined) { var r = target.getBoundingClientRect(); x = r.left + r.width / 2; y = r.top; }
	var left = Math.min(Math.max(8, x - box.width / 2), window.innerWidth - box.width - 8);
	var top = y - box.height - 10;
	if (top < 8) top = y + 18;
	tip.style.left = left + "px"; tip.style.top = top + "px";
}
function hideTip() { tip.style.display = "none"; }
function withTip(node, value, label) {
	node.addEventListener("pointermove", function (event) { showTip(node, value, label, event.clientX, event.clientY); });
	node.addEventListener("pointerleave", hideTip);
	node.addEventListener("focus", function () { showTip(node, value, label); });
	node.addEventListener("blur", hideTip);
}

/* ---- pieces ---- */
function card(span, title, note) {
	var node = el("section", "card span-" + span);
	node.appendChild(el("h3", null, title));
	if (note) node.appendChild(el("p", "note", note));
	var body = el("div", "body");
	node.appendChild(body);
	node.body = body;
	return node;
}
function tile(label, value, sub, hero) {
	var node = el("div", "card tile" + (hero ? " hero" : ""));
	node.appendChild(el("div", "label", label));
	node.appendChild(el("div", "value", value));
	if (sub) node.appendChild(el("div", "sub", sub));
	return node;
}
function niceStep(max, parts) {
	var steps = [60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 18000, 36000, 72000, 180000, 360000, 720000];
	for (var i = 0; i < steps.length; i++) if (max / steps[i] <= parts) return steps[i];
	return steps[steps.length - 1] * Math.ceil(max / steps[steps.length - 1] / parts);
}
function tick(secs, step) {
	if (secs === 0) return "0";
	return step >= 3600 ? (secs / 3600) + " h" : Math.round(secs / 60) + " min";
}
/* A column per item, one series: no legend, the title says what is plotted. */
function columns(items, height, showLabel, what) {
	var wrap = el("div");
	var max = 0, top = -1;
	items.forEach(function (item, index) { if (item.secs > max) { max = item.secs; top = index; } });
	if (max <= 0) { wrap.appendChild(el("div", "empty", "No active time in this period.")); return wrap; }
	var step = niceStep(max, 4), ceiling = Math.ceil(max / step) * step;
	var chart = el("div", "cols");
	var yaxis = el("div", "yaxis"), plot = el("div", "plot");
	yaxis.style.height = plot.style.height = height + "px";
	for (var value = 0; value <= ceiling; value += step) {
		var label = el("span", "num", tick(value, step));
		label.style.bottom = (value / ceiling * 100) + "%";
		yaxis.appendChild(label);
		if (value > 0) { var line = el("div", "gridline"); line.style.bottom = (value / ceiling * 100) + "%"; plot.appendChild(line); }
	}
	var slots = el("div", "slots"), xaxis = el("div", "xaxis");
	items.forEach(function (item, index) {
		var slot = el("div", "slot");
		var share = item.secs / ceiling * 100;
		if (item.secs > 0) {
			var bar = el("div", "bar");
			bar.style.height = Math.max(share, 1) + "%";
			bar.tabIndex = 0;
			bar.setAttribute("role", "img");
			bar.setAttribute("aria-label", item.full + ": " + duration(item.secs));
			slot.appendChild(bar);
			withTip(slot, duration(item.secs), item.full);
			bar.addEventListener("focus", function () { showTip(bar, duration(item.secs), item.full); });
			bar.addEventListener("blur", hideTip);
			if (index === top) { var cap = el("div", "cap num", duration(item.secs)); cap.style.bottom = share + "%"; slot.appendChild(cap); }
		}
		slots.appendChild(slot);
		xaxis.appendChild(el("span", "num", showLabel(item, index) ? item.label : ""));
	});
	plot.appendChild(slots);
	chart.appendChild(yaxis); chart.appendChild(plot); chart.appendChild(xaxis);
	wrap.appendChild(chart);
	var details = el("details", "table");
	details.appendChild(el("summary", null, "Show as table"));
	var table = el("table"), head = el("tr");
	head.appendChild(el("th", null, what)); head.appendChild(el("th", "r", "Active time"));
	table.appendChild(head);
	items.forEach(function (item) {
		if (item.secs <= 0) return;
		var row = el("tr");
		row.appendChild(el("td", null, item.full)); row.appendChild(el("td", "r num", duration(item.secs)));
		table.appendChild(row);
	});
	details.appendChild(table);
	wrap.appendChild(details);
	return wrap;
}
/* One whole split into a few parts: each part its own block, its share inside where it fits. */
function split(parts) {
	var wrap = el("div");
	var total = parts.reduce(function (sum, part) { return sum + part.secs; }, 0);
	if (total <= 0) { wrap.appendChild(el("div", "empty", "No active time in this period.")); return wrap; }
	var bar = el("div", "split"), legend = el("div", "legend");
	parts.forEach(function (part, index) {
		var share = part.secs / total;
		if (part.secs > 0) {
			var seg = el("div", "seg", share >= 0.09 ? Math.round(share * 100) + "%" : "");
			seg.style.flex = part.secs + " 1 0";
			seg.style.background = "var(--series-" + (index + 1) + ")";
			seg.style.color = "var(--on-" + (index + 1) + ")";
			if (share < 0.09) seg.style.padding = "0";
			seg.tabIndex = 0;
			seg.setAttribute("role", "img");
			seg.setAttribute("aria-label", part.name + ": " + duration(part.secs) + ", " + Math.round(share * 100) + "%");
			withTip(seg, duration(part.secs), part.name + " · " + Math.round(share * 100) + "%");
			bar.appendChild(seg);
		}
		var item = el("span");
		var key = el("span", "key"); key.style.background = "var(--series-" + (index + 1) + ")";
		item.appendChild(key);
		item.appendChild(document.createTextNode(part.name));
		item.appendChild(el("span", "dim num", duration(part.secs)));
		legend.appendChild(item);
	});
	wrap.appendChild(bar); wrap.appendChild(legend);
	return wrap;
}
/* Ranked rows: a name, a bar on one baseline, and the figures. The table is the chart. */
function ranked(columnsSpec, rows, measure, more, moreLabel) {
	var wrap = el("div", "scroll");
	if (!rows.length) { wrap.appendChild(el("div", "empty", "Nothing in this period.")); return wrap; }
	var max = rows.reduce(function (top, row) { return Math.max(top, measure(row)); }, 0);
	var table = el("table"), head = el("tr");
	columnsSpec.forEach(function (column) { head.appendChild(el("th", column.right ? "r" : null, column.title)); });
	table.appendChild(head);
	rows.forEach(function (row) {
		var line = el("tr", row.sub ? "sub" : null);
		columnsSpec.forEach(function (column) {
			var cell;
			if (column.bar) {
				cell = el("td", "meter");
				var bar = el("div", "meter-bar");
				bar.style.width = (max > 0 ? Math.max(measure(row) / max * 100, 0.5) : 0) + "%";
				cell.appendChild(bar);
			} else {
				cell = el("td", (column.right ? "r num" : "name") + (column.mono ? " mono" : "") + (column.dim ? " dim" : ""), column.value(row));
				if (!column.right) cell.title = column.value(row);
			}
			line.appendChild(cell);
		});
		table.appendChild(line);
	});
	wrap.appendChild(table);
	if (more) wrap.appendChild(el("div", "more", "and " + plural(more, "more " + (moreLabel || "row"))));
	return wrap;
}

/* A few figures side by side, above a chart or a list. */
function figures(items) {
	var row = el("div", "figures");
	items.forEach(function (item) {
		var node = el("div", "figure");
		node.appendChild(el("div", "value", item.value));
		node.appendChild(el("div", "label", item.label));
		row.appendChild(node);
	});
	return row;
}
var SVG = "http://www.w3.org/2000/svg";
function svgNode(tag, attributes) {
	var node = document.createElementNS(SVG, tag);
	Object.keys(attributes || {}).forEach(function (name) { node.setAttribute(name, attributes[name]); });
	return node;
}
function niceCount(max, parts) {
	var steps = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 2500, 5000, 10000, 20000, 50000];
	for (var i = 0; i < steps.length; i++) if (max / steps[i] <= parts) return steps[i];
	return steps[steps.length - 1] * Math.ceil(max / steps[steps.length - 1] / parts);
}
function per100(secs, nodes) { return nodes ? duration(secs / nodes * 100) : "–"; }

/* Time against nodes, one dot per drawn glyph; the pointer only has to be near a dot. */
function scatter(points, rate) {
	var wrap = el("div");
	if (!points.length) { wrap.appendChild(el("div", "empty", "No drawn glyphs with a known size in this period.")); return wrap; }
	var W = 560, H = 270, L = 48, R = 14, T = 12, B = 30;
	var maxX = 0, maxY = 0;
	points.forEach(function (point) { maxX = Math.max(maxX, point.k); maxY = Math.max(maxY, point.s); });
	var xStep = niceCount(maxX, 5), xTop = Math.ceil(maxX / xStep) * xStep;
	var yStep = niceStep(maxY, 4), yTop = Math.ceil(maxY / yStep) * yStep;
	function x(value) { return L + value / xTop * (W - L - R); }
	function y(value) { return H - B - value / yTop * (H - T - B); }
	var svg = svgNode("svg", { viewBox: "0 0 " + W + " " + H, class: "scatter", role: "img",
		"aria-label": "Time against nodes for " + plural(points.length, "drawn glyph") + ". The table below lists them." });
	for (var value = 0; value <= yTop; value += yStep) {
		if (value > 0) svg.appendChild(svgNode("line", { x1: L, x2: W - R, y1: y(value), y2: y(value), class: "grid" }));
		var label = svgNode("text", { x: L - 8, y: y(value) + 4, "text-anchor": "end", class: "tick" });
		label.textContent = tick(value, yStep);
		svg.appendChild(label);
	}
	for (var nodes = 0; nodes <= xTop; nodes += xStep) {
		var last = nodes + xStep > xTop;
		var mark = svgNode("text", { x: x(nodes), y: H - B + 18, "text-anchor": last ? "end" : "middle", class: "tick" });
		mark.textContent = count(nodes) + (last ? " nodes" : "");
		svg.appendChild(mark);
	}
	svg.appendChild(svgNode("line", { x1: L, x2: W - R, y1: H - B, y2: H - B, class: "axis" }));
	var endX = rate ? Math.min(xTop, yTop / (rate / 100)) : 0;
	if (rate) {
		// The average pace of the period: time per node, as a line from zero.
		svg.appendChild(svgNode("line", { x1: x(0), y1: y(0), x2: x(endX), y2: y(endX * rate / 100), class: "pace" }));
	}
	var dots = svgNode("g");
	points.forEach(function (point) {
		dots.appendChild(svgNode("circle", { cx: x(point.k), cy: y(point.s), r: 4, class: "dot" }));
	});
	svg.appendChild(dots);
	if (rate) {
		// Its label sits above the dots, on a halo of the surface colour.
		var paceLabel = svgNode("text", { x: x(endX) - 2, y: y(endX * rate / 100) - 8, "text-anchor": "end", class: "tick label-halo" });
		paceLabel.textContent = "average pace";
		svg.appendChild(paceLabel);
	}
	var halo = svgNode("circle", { r: 7, class: "halo", visibility: "hidden" });
	svg.appendChild(halo);
	svg.addEventListener("pointermove", function (event) {
		var box = svg.getBoundingClientRect(), scale = W / box.width;
		var px = (event.clientX - box.left) * scale, py = (event.clientY - box.top) * scale;
		var best = null, bestDistance = 24 * scale;
		points.forEach(function (point) {
			var distance = Math.hypot(x(point.k) - px, y(point.s) - py);
			if (distance < bestDistance) { best = point; bestDistance = distance; }
		});
		if (!best) { halo.setAttribute("visibility", "hidden"); hideTip(); return; }
		halo.setAttribute("cx", x(best.k)); halo.setAttribute("cy", y(best.s)); halo.setAttribute("visibility", "visible");
		showTip(svg, duration(best.s), best.n + " · " + best.f + " · " + count(best.k) + " nodes", event.clientX, event.clientY);
	});
	svg.addEventListener("pointerleave", function () { halo.setAttribute("visibility", "hidden"); hideTip(); });
	wrap.appendChild(svg);
	var details = el("details", "table");
	details.appendChild(el("summary", null, "Show as table"));
	var table = el("table"), head = el("tr");
	["Glyph", "Font", "Nodes", "Time", "Per 100 nodes"].forEach(function (title, index) { head.appendChild(el("th", index > 1 ? "r" : null, title)); });
	table.appendChild(head);
	points.slice(0, 60).forEach(function (point) {
		var row = el("tr");
		row.appendChild(el("td", "mono", point.n)); row.appendChild(el("td", "dim", point.f));
		row.appendChild(el("td", "r num", count(point.k))); row.appendChild(el("td", "r num", duration(point.s))); row.appendChild(el("td", "r num", per100(point.s, point.k)));
		table.appendChild(row);
	});
	details.appendChild(table);
	if (points.length > 60) details.appendChild(el("div", "more", "and " + plural(points.length - 60, "more glyph")));
	wrap.appendChild(details);
	return wrap;
}

/* A small line of how a number moved; the figures beside it carry the values. */
function sparkline(values) {
	values = values.filter(function (value) { return typeof value === "number"; });
	if (values.length < 2) return el("span", "dim", "–");
	var W = 96, H = 24, low = Math.min.apply(null, values), high = Math.max.apply(null, values);
	var span = high - low || 1;
	var svg = svgNode("svg", { viewBox: "0 0 " + W + " " + H, width: W, height: H, class: "spark", "aria-hidden": "true" });
	var coordinates = values.map(function (value, index) {
		return [3 + index / (values.length - 1) * (W - 6), H - 4 - (value - low) / span * (H - 8)];
	});
	svg.appendChild(svgNode("polyline", { points: coordinates.map(function (point) { return point.join(","); }).join(" "), class: "spark-line" }));
	var end = coordinates[coordinates.length - 1];
	svg.appendChild(svgNode("circle", { cx: end[0], cy: end[1], r: 3, class: "dot" }));
	return svg;
}
function withChange(cell, first, last) {
	if (typeof last !== "number") { cell.textContent = "–"; return cell; }
	cell.appendChild(document.createTextNode(count(last)));
	if (typeof first === "number" && last !== first) {
		var change = last - first;
		cell.appendChild(el("span", "change", (change > 0 ? " +" : " −") + count(Math.abs(change))));
	}
	return cell;
}
function growthTable(rows) {
	var wrap = el("div", "scroll");
	if (!rows.length) { wrap.appendChild(el("div", "empty", "No font was opened or saved in this period.")); return wrap; }
	var table = el("table"), head = el("tr");
	[["Font"], ["File"], ["Glyphs over the period"], ["Glyphs", 1], ["Composites", 1], ["Nodes", 1], ["Kerning pairs", 1], ["Features", 1]].forEach(function (column) {
		head.appendChild(el("th", column[1] ? "r" : null, column[0]));
	});
	table.appendChild(head);
	rows.forEach(function (row) {
		var line = el("tr");
		line.appendChild(el("td", "name", row.name));
		var file = el("td", "name dim", row.file); file.title = row.file + " · " + row.from + " to " + row.to + " · " + plural(row.count, "snapshot");
		line.appendChild(file);
		var trend = el("td"); trend.appendChild(sparkline(row.line)); line.appendChild(trend);
		["glyphs", "composite", "nodes", "kerning", "features"].forEach(function (field) {
			line.appendChild(withChange(el("td", "r num"), row.first[field], row.last[field]));
		});
		table.appendChild(line);
	});
	wrap.appendChild(table);
	return wrap;
}

/* ---- the report of one period ---- */
function render() {
	var year = DATA.years[state.year];
	var period = state.month ? year.months[state.month] : year.year;
	var isMonth = !!state.month;
	var root = document.getElementById("report");
	root.textContent = "";
	root.appendChild(el("h2", "period", period.title));
	var kerning = period.kerning, activities = period.activities;
	var kerningHours = activities.kerning / 3600;
	var pairsPerHour = activities.kerning >= 60 && kerning.pairs ? Math.round(kerning.pairs / kerningHours) : null;

	var tiles = el("div", "tiles");
	tiles.appendChild(tile("Active time", duration(period.secs), period.days ? plural(period.days, "day") + " worked · " + duration(period.secs / period.days) + " a day" : "no days worked", true));
	var kinds = ["outline", "composite", "mixed", "empty"].filter(function (kind) { return period.workedKinds[kind]; }).map(function (kind) { return count(period.workedKinds[kind]) + " " + kind; }).join(" · ");
	tiles.appendChild(tile("Glyphs worked", count(period.worked), kinds || "none yet"));
	var pace = period.perGlyph;
	tiles.appendChild(tile("Time per glyph", pace.count ? duration(pace.median) : "–", pace.count ? "median of " + plural(pace.count, "drawn glyph") + (pace.per100 ? " · " + duration(pace.per100) + " per 100 nodes" : "") : "no drawn glyphs timed"));
	tiles.appendChild(tile("Kerning pairs", count(kerning.pairs), pairsPerHour !== null ? "by hand · " + count(pairsPerHour) + " an hour of kerning" : "by hand" + (kerning.auto ? " · " + count(kerning.auto) + " in bulk" : "")));
	tiles.appendChild(tile("Glyphs added", count(period.added), plural(period.addedComposite, "composite") + " (automatic) · " + count(period.removed) + " removed"));
	tiles.appendChild(tile("Layers worked", count(period.layers), plural(period.fontsWorked, "font") + " · " + plural(period.masters, "master")));
	root.appendChild(tiles);

	var grid = el("div", "grid");
	root.appendChild(grid);
	var perDay = card(8, isMonth ? "Active time per day" : "Active time per month", "Time with Glyphs in front and the mouse or keyboard in use.");
	perDay.body.appendChild(columns(period.series, 190, function (item, index) {
		return !isMonth || index === 0 || (index + 1) % 5 === 0;
	}, isMonth ? "Day" : "Month"));
	grid.appendChild(perDay);

	var open = card(4, "Glyphs open", "Idle: Glyphs in front with no mouse or keyboard for more than " + Math.round((DATA.idle || 120) / 60) + " min. It is not counted as work.");
	if (period.clock) {
		var clock = period.clock;
		open.body.appendChild(figures([
			{ value: duration(clock.open), label: "open" },
			{ value: clock.open ? Math.round(clock.work / clock.open * 100) + "%" : "–", label: "of it working" }
		]));
		open.body.appendChild(split([
			{ name: "Working", secs: clock.work },
			{ name: "Idle in front", secs: Math.max(0, clock.front - clock.work) },
			{ name: "In the background", secs: Math.max(0, clock.open - clock.front) }
		]));
	} else {
		open.body.appendChild(el("div", "empty", "Recorded from RST Collector 0.6 on."));
	}
	grid.appendChild(open);

	var places = card(4, "Where the time went");
	places.body.appendChild(split([
		{ name: "In glyphs", secs: period.where.edit },
		{ name: "Font view", secs: period.where.font },
		{ name: "Other windows", secs: period.where.other }
	]));
	if (period.windows.length) {
		var list = el("p", "note");
		list.style.marginTop = "14px";
		list.textContent = "Other windows: " + period.windows.map(function (row) { return row.name + " " + duration(row.secs); }).join(", ") + ".";
		places.body.appendChild(list);
	}
	grid.appendChild(places);

	var doing = card(4, "Time in glyphs, by activity", "Each change makes the next minute in that font count as drawing, spacing or kerning.");
	doing.body.appendChild(split([
		{ name: "Drawing", secs: activities.drawing },
		{ name: "Spacing", secs: activities.spacing },
		{ name: "Kerning", secs: activities.kerning },
		{ name: "No changes", secs: activities.looking }
	]));
	grid.appendChild(doing);

	var sessions = card(4, "Sessions", "A session ends after 15 min without active time.");
	var blocks = period.sessions;
	if (blocks.count) {
		sessions.body.appendChild(figures([
			{ value: count(blocks.count), label: "sessions" },
			{ value: duration(blocks.median), label: "median" },
			{ value: duration(blocks.longest), label: "longest" },
			{ value: blocks.perDay.toFixed(1), label: "a day" }
		]));
		sessions.body.appendChild(ranked([
			{ title: "Length", value: function (row) { return row.label; } },
			{ title: "", bar: true },
			{ title: "Sessions", right: true, value: function (row) { return count(row.count); } }
		], blocks.buckets, function (row) { return row.count; }));
	} else {
		sessions.body.appendChild(el("div", "empty", "Recorded from RST Collector 0.6 on."));
	}
	grid.appendChild(sessions);

	var byType = card(6, "Time per glyph, by type", "Glyphs worked in this period that had time spent in them, kerning left out. A glyph counts once, whatever the number of masters.");
	byType.body.appendChild(ranked([
		{ title: "Type", value: function (row) { return row.label; } },
		{ title: "Glyphs", right: true, value: function (row) { return count(row.count); } },
		{ title: "", bar: true },
		{ title: "Nodes", right: true, value: function (row) { return row.nodes ? count(Math.round(row.nodes)) : "–"; } },
		{ title: "Mean", right: true, value: function (row) { return duration(row.mean); } },
		{ title: "Median", right: true, value: function (row) { return duration(row.median); } }
	], period.groups, function (row) { return row.mean; }));
	grid.appendChild(byType);

	var complexity = card(6, "Time and nodes", pace.per100 ? "Each dot is a drawn glyph. Average pace: " + duration(pace.per100) + " per 100 nodes; median glyph: " + count(Math.round(pace.nodes)) + " nodes." : "Each dot is a drawn glyph.");
	complexity.body.appendChild(scatter(period.points, pace.per100));
	grid.appendChild(complexity);

	var letters = card(12, "Most worked glyphs, all fonts and masters together", "Each glyph name added up over every font and master: «a» is all the a’s. Masters: in how many masters it was worked, counting every font (extra layers left out).");
	letters.body.appendChild(ranked([
		{ title: "Glyph", mono: true, value: function (row) { return row.name; } },
		{ title: "", bar: true },
		{ title: "Time", right: true, value: function (row) { return duration(row.secs); } },
		{ title: "Fonts", right: true, value: function (row) { return count(row.fonts); } },
		{ title: "Masters", right: true, value: function (row) { return count(row.masters); } },
		{ title: "Edits", right: true, value: function (row) { return count(row.edits); } },
		{ title: "Undos", right: true, value: function (row) { return count(row.undos); } },
		{ title: "Days", right: true, value: function (row) { return row.days ? count(row.days) : "–"; } }
	], period.letters || [], function (row) { return row.secs; }, period.lettersMore, "glyph"));
	grid.appendChild(letters);

	// Each glyph of each font, and below it the masters it was worked in (when more than one).
	var glyphRows = [];
	period.glyphs.forEach(function (row) {
		var masters = row.masters || [];
		var realMasters = masters.filter(function (master) { return !master.layer; }), extraLayers = masters.length - realMasters.length;
		var label = realMasters.length === 1 ? realMasters[0].name : realMasters.length ? plural(realMasters.length, "master") : "";
		if (extraLayers) label += (label ? " + " : "") + plural(extraLayers, "layer");
		glyphRows.push(Object.assign({}, row, { master: masters.length === 1 ? masters[0].name : label }));
		if (masters.length > 1) masters.forEach(function (master) {
			glyphRows.push({ sub: true, name: "", font: "", master: master.name, secs: master.secs, nodes: master.nodes, kind: row.kind,
				edits: master.edits, undos: master.undos, days: master.days });
		});
	});
	var glyphs = card(12, "Glyphs by time", "Each glyph of each font; when it was worked in more than one master or layer, they are listed below it (layers: brace, bracket or backup copies). Nodes: in that master. Days: on how many different days it was changed by hand.");
	glyphs.body.appendChild(ranked([
		{ title: "Glyph", mono: true, value: function (row) { return row.name; } },
		{ title: "Font", dim: true, value: function (row) { return row.font; } },
		{ title: "Master", value: function (row) { return row.master; } },
		{ title: "", bar: true },
		{ title: "Time", right: true, value: function (row) { return duration(row.secs); } },
		{ title: "Nodes", right: true, value: function (row) { return row.nodes ? count(row.nodes) : "–"; } },
		{ title: "Per 100 nodes", right: true, value: function (row) { return row.kind === "composite" ? "–" : per100(row.secs, row.nodes); } },
		{ title: "Edits", right: true, value: function (row) { return count(row.edits); } },
		{ title: "Undos", right: true, value: function (row) { return count(row.undos); } },
		{ title: "Days", right: true, value: function (row) { return row.days ? count(row.days) : "–"; } }
	], glyphRows, function (row) { return row.secs; }, period.glyphsMore, "glyph"));
	grid.appendChild(glyphs);

	var revisits = card(4, "Revisits", "On how many different days each glyph was changed by hand.");
	var again = period.revisits;
	if (again.glyphs) {
		revisits.body.appendChild(figures([
			{ value: Math.round(again.again / again.glyphs * 100) + "%", label: "on more than one day" },
			{ value: again.mean.toFixed(1), label: "days a glyph" }
		]));
		revisits.body.appendChild(ranked([
			{ title: "Days", value: function (row) { return row.label; } },
			{ title: "", bar: true },
			{ title: "Glyphs", right: true, value: function (row) { return count(row.count); } }
		], again.buckets, function (row) { return row.count; }));
	} else {
		revisits.body.appendChild(el("div", "empty", "No glyphs changed by hand in this period."));
	}
	grid.appendChild(revisits);

	var kern = card(8, "Kerning", "By hand: pairs changed one at a time. In bulk: more than ten at once (scripts, plug-ins, imports).");
	kern.body.appendChild(figures([
		{ value: duration(activities.kerning), label: "kerning" },
		{ value: count(kerning.pairs), label: "pairs by hand" },
		{ value: pairsPerHour !== null ? count(pairsPerHour) : "–", label: "pairs an hour" },
		{ value: "+" + count(kerning.added) + " / −" + count(kerning.removed), label: "pairs added / removed" },
		{ value: count(kerning.auto), label: "pairs in bulk" }
	]));
	kern.body.appendChild(ranked([
		{ title: "Font", value: function (row) { return row.name; } },
		{ title: "", bar: true },
		{ title: "Time", right: true, value: function (row) { return duration(row.secs); } },
		{ title: "By hand", right: true, value: function (row) { return count(row.pairs); } },
		{ title: "An hour", right: true, value: function (row) { return row.secs >= 60 && row.pairs ? count(Math.round(row.pairs / (row.secs / 3600))) : "–"; } },
		{ title: "In bulk", right: true, value: function (row) { return count(row.auto); } }
	], kerning.fonts, function (row) { return row.secs; }));
	grid.appendChild(kern);

	var fonts = card(12, "Fonts");
	fonts.body.appendChild(ranked([
		{ title: "Font", value: function (row) { return row.name; } },
		{ title: "", bar: true },
		{ title: "Time", right: true, value: function (row) { return duration(row.secs); } },
		{ title: "Glyphs worked", right: true, value: function (row) { return count(row.glyphs); } },
		{ title: "Masters", right: true, value: function (row) { return count(row.masters); } },
		{ title: "Layers", right: true, value: function (row) { return count(row.layers); } },
		{ title: "Added", right: true, value: function (row) { return count(row.added); } },
		{ title: "Removed", right: true, value: function (row) { return count(row.removed); } }
	], period.fonts, function (row) { return row.secs; }));
	grid.appendChild(fonts);

	var growth = card(12, "Growth", "Each file from the first to the last time it was opened or saved in this period. Nodes: every master layer added up.");
	growth.body.appendChild(growthTable(period.growth));
	grid.appendChild(growth);

	var hours = card(5, "Time of day");
	hours.body.appendChild(columns(period.hours.map(function (secs, hour) {
		return { label: String(hour), full: (hour < 10 ? "0" : "") + hour + ":00 to " + (hour < 9 ? "0" : "") + (hour + 1) + ":00", secs: secs };
	}), 130, function (item, index) { return index % 3 === 0; }, "Hour"));
	grid.appendChild(hours);

	var week = card(3, "Day of the week");
	week.body.appendChild(columns(period.weekdays.map(function (secs, day) {
		return { label: WEEKDAYS[day], full: ["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"][day], secs: secs };
	}), 130, function () { return true; }, "Day"));
	grid.appendChild(week);

	var tools = card(4, "Tools", "Time in glyphs with each tool selected.");
	tools.body.appendChild(ranked([
		{ title: "Tool", value: function (row) { return row.name; } },
		{ title: "", bar: true },
		{ title: "Time", right: true, value: function (row) { return duration(row.secs); } }
	], period.tools, function (row) { return row.secs; }));
	grid.appendChild(tools);

	var scripts = card(4, "Scripts", plural(period.scriptRuns, "run") + ", from the Script menu and from FastScripts.");
	scripts.body.appendChild(ranked([
		{ title: "Script", value: function (row) { return row.name; } },
		{ title: "", bar: true },
		{ title: "Runs", right: true, value: function (row) { return count(row.count); } },
		{ title: "FastScripts", right: true, value: function (row) { return count(row.fast); } }
	], period.scripts, function (row) { return row.count; }, period.scriptsMore, "script"));
	grid.appendChild(scripts);

	var filters = card(4, "Filters");
	filters.body.appendChild(ranked([
		{ title: "Filter", value: function (row) { return row.name; } },
		{ title: "", bar: true },
		{ title: "Uses", right: true, value: function (row) { return count(row.count); } }
	], period.filters, function (row) { return row.count; }, period.filtersMore, "filter"));
	grid.appendChild(filters);

	var commands = card(4, "Other commands", plural(period.undo, "undo") + " · " + plural(period.exports, "font file") + " exported · " + plural(period.renamed, "glyph") + " renamed");
	commands.body.appendChild(ranked([
		{ title: "Command", value: function (row) { return row.name; } },
		{ title: "", bar: true },
		{ title: "Uses", right: true, value: function (row) { return count(row.count); } }
	], period.commands, function (row) { return row.count; }, period.commandsMore, "command"));
	grid.appendChild(commands);

	var versions = Object.keys(period.launches).map(function (app) { return app + " (" + plural(period.launches[app], "launch", "launches") + ")"; });
	var foot = document.getElementById("foot");
	foot.textContent = "";
	foot.appendChild(el("div", null, versions.length ? "Recorded in " + versions.join(" and ") + "." : ""));
	foot.appendChild(el("div", null, "A pause without mouse or keyboard longer than " + Math.round((DATA.idle || 120) / 60) + " min is left out. Composites that Glyphs re-aligns by itself do not count as worked. Nodes are counted per master, components left out."));
	if (period.errors) foot.appendChild(el("div", null, plural(period.errors, "error") + " logged by the plug-in in this period."));
}

/* ---- one row of filters above everything they scope ---- */
function pill(text, pressed, disabled, action) {
	var button = el("button", "pill", text);
	button.type = "button";
	button.setAttribute("aria-pressed", pressed ? "true" : "false");
	button.disabled = !!disabled;
	if (!disabled) button.addEventListener("click", action);
	return button;
}
function controls() {
	var years = document.getElementById("years"), months = document.getElementById("months");
	years.textContent = ""; months.textContent = "";
	Object.keys(DATA.years).sort().forEach(function (year) {
		years.appendChild(pill(year, year === state.year, false, function () { state.year = year; state.month = null; update(); }));
	});
	months.appendChild(pill("Whole year", !state.month, false, function () { state.month = null; update(); }));
	MONTHS.forEach(function (name, index) {
		var key = (index < 9 ? "0" : "") + (index + 1);
		var has = !!DATA.years[state.year].months[key];
		months.appendChild(pill(name.slice(0, 3), key === state.month, !has, function () { state.month = key; update(); }));
	});
}
function update() {
	hideTip(); controls(); render();
	try { history.replaceState(null, "", "#" + state.year + (state.month ? "-" + state.month : "")); } catch (error) {}
}

(function start() {
	document.getElementById("who").textContent = DATA.user || "";
	var meta = document.getElementById("meta");
	if (DATA.time) meta.appendChild(el("div", null, "Made on " + DATA.time.slice(0, 10) + " at " + DATA.time.slice(11, 16)));
	if (DATA.app) meta.appendChild(el("div", null, "from " + DATA.app));
	if (DATA.collector) meta.appendChild(el("div", null, "RST Collector " + DATA.collector));
	var years = Object.keys(DATA.years).sort();
	state.year = years[years.length - 1];
	var months = Object.keys(DATA.years[state.year].months).sort();
	state.month = months.length ? months[months.length - 1] : null;
	// A link can point at a period: #2026 or #2026-11
	var asked = /^#(\d{4})(?:-(\d{2}))?$/.exec(location.hash);
	if (asked && DATA.years[asked[1]] && (!asked[2] || DATA.years[asked[1]].months[asked[2]])) { state.year = asked[1]; state.month = asked[2] || null; }
	update();
})();
</script>
</body>
</html>
"""


if __name__ == "__main__":
	print(build(sys.argv[1], sys.argv[2], {"time": datetime.datetime.now().astimezone().isoformat(timespec="seconds")}))
