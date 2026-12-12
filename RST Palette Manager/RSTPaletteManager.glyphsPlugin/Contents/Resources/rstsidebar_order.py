# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""The order of the palettes as plain lists of keys. Nothing here touches Glyphs."""
from __future__ import division, print_function, unicode_literals


def unique(keys):
	seen = set()
	result = []
	for key in keys:
		if key not in seen:
			seen.add(key)
			result.append(key)
	return result


def merged(first, second):
	"""`first`, plus the keys that only `second` has. Each of those lands after the
	key it follows in `second`, or at the start when nothing it follows is known."""
	result = unique(first)
	known = set(result)
	second = unique(second)
	for i, key in enumerate(second):
		if key in known:
			continue
		position = 0
		for before in reversed(second[:i]):
			if before in known:
				position = result.index(before) + 1
				break
		result.insert(position, key)
		known.add(key)
	return result


def order_for(saved, natural):
	"""The palettes of one window (`natural`, in Glyphs' own order) in the saved order.
	A palette the saved order does not know stays next to its neighbour."""
	present = set(natural)
	return [key for key in merged(saved, natural) if key in present]


def to_save(order, saved):
	"""What to keep after a window was reordered: its order, plus the saved palettes
	that are not loaded right now, so they come back where they were."""
	return merged(order, saved)


def visible_slot(order, hidden, key):
	"""Position of `key` counting only the palettes that are shown."""
	return [k for k in order if k == key or k not in hidden].index(key)


def placed(order, hidden, key, slot):
	"""`order` with `key` moved to position `slot` among the shown palettes (0 is the top)."""
	rest = [k for k in order if k != key]
	shown = [k for k in rest if k not in hidden]
	if slot <= 0:
		position = 0
	elif slot >= len(shown):
		position = rest.index(shown[-1]) + 1 if shown else len(rest)
	else:
		position = rest.index(shown[slot])
	return rest[:position] + [key] + rest[position:]
