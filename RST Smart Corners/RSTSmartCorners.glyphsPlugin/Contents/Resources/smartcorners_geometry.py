# -*- coding: utf-8 -*-
# Copyright © 2026 Fernando Díaz & Reset Type Studio. All rights reserved.
# Free to use. Not to be modified or sold. See LICENSE.txt.
"""Geometry for RST Smart Corners.

Nothing here imports Glyphs, so it can be tested with plain python3
(see tests/test_geometry.py next to the plug-in).

Points are (x, y) tuples. A corner has two sides, each described from the
corner outward:

	("line", outer)                 straight side ending at the next on-curve point
	("curve", near, far, outer)     cubic side: the handle next to the corner,
	                                the far handle, and the next on-curve point

"Radius" is the distance trimmed from the corner along each side (it equals the
radius of the arc only at 90 degrees). Tension scales the handles; 1.0 is a
circular arc (at any angle, between straight sides) and 0 is a straight cut
(a chamfer). Up to version 1.12 the handle formula was only right at 90
degrees; convertLegacyTension() turns a tension saved back then into the one
that draws the same curve now.

How far a corner may cut along a side depends on what is at the other end of
that side: if that node has a smart corner too, the two share the side and
each may use almost half of it; otherwise almost all of it.
"""
from __future__ import division

import math

SHARED_FRACTION = 0.5  # a side whose other end also has a smart corner: each may use half of it ...
SIDE_MARGIN = 1.0  # ... minus this many units in all, so the cuts never meet in one point
MIN_ANGLE = math.pi / 18  # 10 degrees between the two sides
MAX_ANGLE = math.pi * 35 / 36  # 175 degrees: anything flatter is a straight run, not a corner
DOT_FRACTION = 0.6  # the blue dot sits this many radii along the bisector
MIN_TENSION = 0.0  # a straight cut
MAX_TENSION = 2.5


def clamp(value, minimum, maximum):
	return max(minimum, min(maximum, value))


def unit(deltaX, deltaY):
	length = math.hypot(deltaX, deltaY)
	if length <= 1e-12:
		return (0.0, 0.0)
	return (deltaX / length, deltaY / length)


def distance(first, second):
	return math.hypot(second[0] - first[0], second[1] - first[1])


def lerp(first, second, factor):
	return (first[0] + (second[0] - first[0]) * factor, first[1] + (second[1] - first[1]) * factor)


def dot(first, second):
	return first[0] * second[0] + first[1] * second[1]


def cubicPoint(curve, t):
	p0, p1, p2, p3 = curve
	mt = 1.0 - t
	a = mt * mt * mt
	b = 3.0 * mt * mt * t
	c = 3.0 * mt * t * t
	d = t * t * t
	return (
		a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0],
		a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1],
	)


def cubicSplit(curve, t):
	"""Split a cubic at t; returns (left, right), each a 4-point tuple."""
	p0, p1, p2, p3 = curve
	q0 = lerp(p0, p1, t)
	q1 = lerp(p1, p2, t)
	q2 = lerp(p2, p3, t)
	r0 = lerp(q0, q1, t)
	r1 = lerp(q1, q2, t)
	s = lerp(r0, r1, t)
	return (p0, q0, r0, s), (s, r1, q2, p3)


def tAtChord(curve, chord):
	"""Return the first t whose point lies ``chord`` (straight-line distance) away from curve[0]."""
	start = curve[0]
	low = 0.0
	high = 1.0
	# On a side that turns a lot the distance can grow, shrink and grow again:
	# walk along it to the first stretch that crosses ``chord``, then bisect there.
	steps = 32
	for step in range(1, steps + 1):
		if distance(start, cubicPoint(curve, step / float(steps))) >= chord:
			low = (step - 1) / float(steps)
			high = step / float(steps)
			break
	for _step in range(48):
		middle = (low + high) * 0.5
		if distance(start, cubicPoint(curve, middle)) < chord:
			low = middle
		else:
			high = middle
	return (low + high) * 0.5


def sideCurve(corner, side):
	"""The side as a cubic from the corner outward, or None for a straight side."""
	if side[0] != "curve":
		return None
	return (corner, side[1], side[2], side[3])


def sideTangent(corner, side):
	"""Unit direction leaving the corner along a side (skips zero-length handles)."""
	for point in side[1:]:
		direction = unit(point[0] - corner[0], point[1] - corner[1])
		if direction != (0.0, 0.0):
			return direction
	return None


def sideChord(corner, side):
	return distance(corner, side[-1])


def cornerAngle(corner, sideIn, sideOut):
	"""Angle in radians between the two sides at the corner (pi = straight line)."""
	tangentIn = sideTangent(corner, sideIn)
	tangentOut = sideTangent(corner, sideOut)
	if tangentIn is None or tangentOut is None:
		return None
	return math.acos(clamp(dot(tangentIn, tangentOut), -1.0, 1.0))


def isSupported(corner, sideIn, sideOut):
	if sideIn is None or sideOut is None:
		return False
	if sideChord(corner, sideIn) <= 0 or sideChord(corner, sideOut) <= 0:
		return False
	angle = cornerAngle(corner, sideIn, sideOut)
	return angle is not None and MIN_ANGLE < angle < MAX_ANGLE


def sideLimit(corner, side, shared):
	"""How far a corner may cut along one side."""
	chord = sideChord(corner, side)
	if shared:
		return max(0.0, chord * SHARED_FRACTION - SIDE_MARGIN * 0.5)
	return max(0.0, chord - SIDE_MARGIN)


def maxRadius(corner, sideIn, sideOut, sharedIn=True, sharedOut=True):
	return min(sideLimit(corner, sideIn, sharedIn), sideLimit(corner, sideOut, sharedOut))


def bisector(corner, sideIn, sideOut):
	tangentIn = sideTangent(corner, sideIn)
	tangentOut = sideTangent(corner, sideOut)
	return unit(tangentIn[0] + tangentOut[0], tangentIn[1] + tangentOut[1])


def trimSide(corner, side, radius):
	"""Where one side is cut, and what is kept and removed of it.

	Returns a dict:
		trim     the new on-curve point
		away     unit tangent at the trim point, pointing away from the corner
		curve    True when the side is a cubic
		kept     for a cubic, the part that stays: (trim, handleNearTrim, handleNearOuter, outer)
		removed  the part that disappears, from the corner to the trim point
		         (a 4-point cubic, or a 2-point line)
		t        for a cubic, the split parameter measured from the corner
	"""
	tangent = sideTangent(corner, side)
	curve = sideCurve(corner, side)
	if curve is None:
		trim = (corner[0] + tangent[0] * radius, corner[1] + tangent[1] * radius)
		return {"trim": trim, "away": tangent, "curve": False, "kept": None, "removed": (corner, trim), "t": None}
	t = tAtChord(curve, radius)
	left, right = cubicSplit(curve, t)
	trim = right[0]
	away = unit(right[1][0] - trim[0], right[1][1] - trim[1])
	if away == (0.0, 0.0):
		away = unit(right[2][0] - trim[0], right[2][1] - trim[1])
	if away == (0.0, 0.0):
		away = tangent
	return {"trim": trim, "away": away, "curve": True, "kept": right, "removed": left, "t": t}


def handleLimit(start, awayIn, end, awayOut):
	"""Longest handle that does not pass the point where the two trim tangents meet.

	Handles longer than that put the curve outside the original sharp corner."""
	# Solve start - s * awayIn == end - u * awayOut for s and u.
	determinant = -awayIn[0] * awayOut[1] + awayOut[0] * awayIn[1]
	chordHalf = distance(start, end) * 0.5
	if abs(determinant) < 1e-9:
		return chordHalf
	deltaX = start[0] - end[0]
	deltaY = start[1] - end[1]
	s = (-deltaX * awayOut[1] + awayOut[0] * deltaY) / determinant
	u = (awayIn[0] * deltaY - awayIn[1] * deltaX) / determinant
	if s <= 0 or u <= 0:
		return chordHalf
	return min(s, u)


def arcHandle(start, awayIn, end, awayOut):
	"""Handle length of a circular arc from ``start`` to ``end`` that leaves and arrives along the trim tangents.

	For an arc that turns by t over a chord c this is c / (3 cos^2(t / 4)): the usual
	4/3 tan(t / 4) R with R = c / (2 sin(t / 2)). It tends to c / 3, a straight line,
	as the turn goes to 0, so very open corners need no special case."""
	interior = math.acos(clamp(dot(awayIn, awayOut), -1.0, 1.0))
	turn = math.pi - interior
	return distance(start, end) / (3.0 * math.cos(turn / 4.0) ** 2)


def legacyHandle(awayIn, awayOut, radius):
	"""Handle length for tension 1 in versions up to 1.12: it took the angle between the sides for the turn of the arc."""
	interior = math.acos(clamp(dot(awayIn, awayOut), -1.0, 1.0))
	return (4.0 / 3.0) * math.tan(interior / 4.0) * radius


def convertLegacyTension(corner, sideIn, sideOut, radius, tension, sharedIn=True, sharedOut=True):
	"""The tension that draws, with today's formula, the curve versions up to 1.12 drew for ``tension``.

	None if the node cannot be rounded right now (the angle is needed)."""
	if not isSupported(corner, sideIn, sideOut):
		return None
	clampedRadius = clamp(float(radius), 0.0, maxRadius(corner, sideIn, sideOut, sharedIn, sharedOut))
	oldTension = clamp(float(tension), MIN_TENSION, MAX_TENSION)
	if clampedRadius <= 0:
		return oldTension
	incoming = trimSide(corner, sideIn, clampedRadius)
	outgoing = trimSide(corner, sideOut, clampedRadius)
	start, end = incoming["trim"], outgoing["trim"]
	awayIn, awayOut = incoming["away"], outgoing["away"]
	oldHandle = min(legacyHandle(awayIn, awayOut, clampedRadius) * oldTension, handleLimit(start, awayIn, end, awayOut))
	unitHandle = arcHandle(start, awayIn, end, awayOut)
	if unitHandle <= 1e-9:
		return oldTension
	return round(clamp(oldHandle / unitHandle, MIN_TENSION, MAX_TENSION), 3)


def cornerGeometry(corner, sideIn, sideOut, radius, tension, sharedIn=True, sharedOut=True):
	"""Everything needed to preview or build one rounded corner, or None if it cannot be rounded.

	``sharedIn`` / ``sharedOut``: the node at the other end of that side has a smart corner too.
	Keys: radius, tension, handle, corner, start, control1, control2, end, dot, bisector,
	incoming, outgoing (the trimSide dicts), sideIn, sideOut (the sides as given)."""
	if not isSupported(corner, sideIn, sideOut):
		return None
	clampedRadius = clamp(float(radius), 0.0, maxRadius(corner, sideIn, sideOut, sharedIn, sharedOut))
	clampedTension = clamp(float(tension), MIN_TENSION, MAX_TENSION)
	incoming = trimSide(corner, sideIn, clampedRadius)
	outgoing = trimSide(corner, sideOut, clampedRadius)
	start = incoming["trim"]
	end = outgoing["trim"]
	awayIn = incoming["away"]
	awayOut = outgoing["away"]
	handle = arcHandle(start, awayIn, end, awayOut) * clampedTension
	if clampedRadius > 0:
		handle = min(handle, handleLimit(start, awayIn, end, awayOut))
	direction = bisector(corner, sideIn, sideOut)
	dotDistance = clampedRadius * DOT_FRACTION
	return {
		"radius": clampedRadius,
		"tension": clampedTension,
		"handle": handle,
		"corner": (float(corner[0]), float(corner[1])),
		"start": start,
		"control1": (start[0] - awayIn[0] * handle, start[1] - awayIn[1] * handle),
		"control2": (end[0] - awayOut[0] * handle, end[1] - awayOut[1] * handle),
		"end": end,
		"dot": (corner[0] + direction[0] * dotDistance, corner[1] + direction[1] * dotDistance),
		"bisector": direction,
		"incoming": incoming,
		"outgoing": outgoing,
		"sideIn": sideIn,
		"sideOut": sideOut,
	}


def arcCurve(geometry):
	return (geometry["start"], geometry["control1"], geometry["control2"], geometry["end"])


def sharedSegmentHandles(segment, tFromStart, tFromEnd):
	"""Handles for the piece of one cubic segment that survives when both of its ends are rounded.

	``segment`` is the original cubic in path order (A, handle, handle, B).
	``tFromStart`` is where A's corner cuts it, measured from A; ``tFromEnd`` is
	where B's corner cuts it, measured from B. Returns the two inner control
	points of the middle piece in path order, or None when the two cuts overlap."""
	tEnd = 1.0 - tFromEnd
	if tFromStart >= tEnd - 1e-6:
		return None
	left, _right = cubicSplit(segment, tEnd)
	_left, middle = cubicSplit(left, tFromStart / tEnd)
	return middle[1], middle[2]


def fixSharedSegment(first, second):
	"""Make two corners that share one cubic segment agree on its handles.

	``first`` is the corner where the segment starts (its outgoing side is the
	segment); ``second`` is the corner where it ends (its incoming side is the
	same segment). Both geometries are updated in place. Returns False when the
	two cuts overlap and the corners cannot both be built."""
	outgoing = first["outgoing"]
	incoming = second["incoming"]
	if not outgoing["curve"] or not incoming["curve"]:
		return True
	side = first["sideOut"]
	segment = (first["corner"], side[1], side[2], side[3])
	handles = sharedSegmentHandles(segment, outgoing["t"], incoming["t"])
	if handles is None:
		return False
	nearFirst, nearSecond = handles
	outgoing["kept"] = (outgoing["kept"][0], nearFirst, nearSecond, outgoing["kept"][3])
	incoming["kept"] = (incoming["kept"][0], nearSecond, nearFirst, incoming["kept"][3])
	return True


def wedgeTestPoint(geometry):
	"""A point inside the sliver between the original corner and the new arc."""
	middle = cubicPoint(arcCurve(geometry), 0.5)
	corner = geometry["corner"]
	return ((middle[0] + corner[0]) * 0.5, (middle[1] + corner[1]) * 0.5)


def uprightAngle(angle):
	"""Rotate a text angle by 180 degrees when it would read upside down."""
	if angle > math.pi / 2:
		return angle - math.pi
	if angle < -math.pi / 2:
		return angle + math.pi
	return angle
