from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from dataclasses import replace
from fractions import Fraction

from engine.score import Event, ScoreIndex, midi

SLUR = re.compile(r'<g id="([^"]+)" class="slur"[^>]*>\s*<path d="M([-\d.]+),([-\d.]+) C([-\d.]+),([-\d.]+) ([-\d.]+),([-\d.]+) ([-\d.]+),([-\d.]+)')
OVER_A_LINE_BREAK = re.compile(r'class="slur id-([^" ]+) spanning"')
HALF = re.compile(r'(<g (?:id="([^"]+)" class="(slur|tie)"|class="slur id-([^" ]+) spanning")[^>]*>(?:\s*<g id="bbox-[^"]*"[^>]*>.*?</g>)?\s*<path d=")(M[^"]+)"', re.S)
STAFF_LINE = re.compile(r'd="M[-\d.]+ [-\d.]+ L([-\d.]+) ')
BOX = re.compile(r'class="(stem|note|tupletNum|tie) bounding-box"[^>]*>\s*<rect x="([-\d.]+)" y="([-\d.]+)" height="([-\d.]+)" width="([-\d.]+)"')
MARK = re.compile(BOX.pattern.replace("stem|note|tupletNum|tie", "dynam|tempo|dir|text"))
SIGN = re.compile(BOX.pattern.replace("stem|note|tupletNum|tie", "accid|artic|clef|rest"))
OWN = re.compile(BOX.pattern.replace("stem|note|tupletNum|tie", "note|stem|artic|accid"))
LINE = re.compile(r'<polyline\b[^>]*points="([^"]+)"')
ROOM = re.compile(r'<g id="([^"]+)" class="[^"]*\banalysis-room\b')
GROUP_TAG = re.compile(r"<g\b(?![^>]*/>)|</g>")
POLYGON = re.compile(r'<polygon points="([^"]+)"')
SVG = "{http://www.w3.org/2000/svg}"
END_ZONE = 0.15
CLEAR = 25
STEP = 40
UNIT = 180
THICKNESS = 60
MAX_LIFT = 8
MAX_DEPTH = 13
GAP = 60
DEPTH_COST = 5
STEEP = 2
LEANING = 4
SYSTEM = re.compile(r'<g\b[^>]*class="system"')
NEST_STEPS = 30
NEST_GAP = 110
MOST_NEST_ROOM = 3 * UNIT


def untangle(toolkit, relayout: Callable[[str], None]) -> dict[str, tuple[str, str, bool]]:
    mei = toolkit.getMEI()
    if "<slur" not in mei:
        return _sides(mei, [])[1]
    sides, between_staves = _sides(mei, _pages(toolkit))
    mei = _set(mei, "curvedir", sides)
    if sides:
        relayout(mei)
    lifted: dict[str, int] = {}
    for _ in range(4):
        svgs = _pages(toolkit)
        broken = {slur for svg in svgs for slur in OVER_A_LINE_BREAK.findall(svg)}
        lift = {slur: found for slur, found in _collisions(svgs).items() if found[0] > 0 and slur not in between_staves and slur not in broken}
        if not lift:
            break
        for slur, (need, height) in lift.items():
            step = math.ceil(need / UNIT)
            lifted[slur] = lifted[slur] + step if slur in lifted else math.ceil((height + need) / UNIT)
        mei = _set(mei, "bulge", {slur: f"{lifted[slur]} 50" for slur in lift})
        relayout(mei)
    return between_staves


def redraw(svg: str, between_staves: dict[str, tuple[str, str, bool]]) -> str:
    right_edge = max(map(float, STAFF_LINE.findall(svg)), default=0.0)
    over_a_line_break = set(OVER_A_LINE_BREAK.findall(svg)) | {id for id, (_, last, _) in between_staves.items() if f'id="{last}"' not in svg}
    drawn = _without_rooms(svg)
    boxes, beams = _obstacles(drawn)
    signs = _boxes(SIGN, drawn)
    accidentals = [box for box in signs if box[0] == "accid"]
    boxes += signs + _boxes(MARK, drawn)
    for points in LINE.findall(drawn):
        line = [tuple(map(float, point.split(","))) for point in points.split()]
        boxes += [("line", min(xa, xb), min(ya, yb), abs(xb - xa), abs(yb - ya)) for (xa, ya), (xb, yb) in zip(line, line[1:])]

    def redrawn(match: re.Match) -> str:
        opening, first, kind, later, path = match.groups()
        numbers = [float(number) for number in re.findall(r"-?\d+(?:\.\d+)?", path)]
        if len(numbers) != 14:
            return match.group(0)
        outer, inner = numbers[:8], [*numbers[12:], *numbers[10:12], *numbers[8:10], *numbers[6:8]]
        goes_on = outer[6] > right_edge - UNIT / 2 or first in over_a_line_break
        x0, y0, x1, y1, x2, y2, x3, y3 = outer
        side = 1 if (x3 - x0) * (y1 + y2 - 2 * y0) > (y3 - y0) * (x1 + x2 - 2 * x0) else -1
        if later or goes_on and kind == "slur":
            moves = (bool(later), True, True, goes_on)
            if (first or later) in between_staves and not (later and goes_on):
                outer = _beside_its_note(outer, side, goes_on)
                inner = _thinner(outer, side)
            a = _clearest(_lifted(outer, side, moves), [point for point, moving in (((x0, y0), moves[0]), ((x3, y3), moves[3])) if not moving], boxes, beams)[0]
            b = [value + moved - before for value, moved, before in zip(inner, a, outer)]
        elif first in between_staves and not goes_on:
            if kind == "slur" and abs(y3 - y0) > STEEP * abs(x3 - x0):
                return match.group(0)
            *ends, stated = between_staves[first]
            notes = [_boxes(OWN, _group(svg, id)) for id in ends]
            if not all(any(box[0] == "note" for box in boxes) for boxes in notes):
                return match.group(0)
            others = [box for box in boxes if box not in notes[0] and box not in notes[1]]
            if kind == "tie":
                notes = [[_beside_the_head(boxes, edge)] for boxes, edge in zip(notes, (1, 0))]
            shapes = [(side, side)]
            if kind == "tie":
                shapes.append((-side, -side))
            elif stated and _facing(notes)[0] == side and _stems_face(notes):
                shapes = [_facing(notes)]
            else:
                shapes.append(_facing(notes))
            found = [(_clearest([(outer, 0)], None, others, beams, kind == "slur"), 0)]
            found += [(_clearest(_between(notes, sides), None, others, beams, kind == "slur"), int(sides[0] != sides[1])) for sides in shapes]
            a = min(found, key=lambda pair: pair[0][1] + _ends_against_a_head(pair[0][0], others) + pair[1])[0][0]
            b = _thinner(a, side)
        elif kind == "slur" and _clearest([(outer, 0)], None, accidentals, [])[1]:
            a = _clearest(_lifted(outer, side, (False, True, True, False)), None, boxes, beams)[0]
            b = [value + moved - before for value, moved, before in zip(inner, a, outer)]
        else:
            return match.group(0)
        if a == numbers[:8]:
            return match.group(0)
        return '{}M{:.0f},{:.0f} C{:.0f},{:.0f} {:.0f},{:.0f} {:.0f},{:.0f} C{:.0f},{:.0f} {:.0f},{:.0f} {:.0f},{:.0f}"'.format(opening, *a, *b[4:6], *b[2:4], *b[:2])

    return _nested(HALF.sub(redrawn, svg))


def _nested(svg: str) -> str:
    curves = {match.start(): numbers for match in HALF.finditer(svg) if len(numbers := [float(number) for number in re.findall(r"-?\d+(?:\.\d+)?", match.group(5))]) == 14}
    systems = [system.start() for system in SYSTEM.finditer(svg)]
    together: dict[int, list[list[float]]] = {}
    for place, curve in curves.items():
        together.setdefault(bisect_left(systems, place), []).append(curve)
    raised = {place: room for place, outer in curves.items()
              if (room := max((_room_wanted(outer, inner) for inner in together[bisect_left(systems, place)] if inner is not outer), default=0))}

    def raise_it(match: re.Match) -> str:
        if match.start() not in raised:
            return match.group(0)
        numbers = curves[match.start()]
        lift = _bow(numbers) * raised[match.start()] * 4 / 3
        for place in (3, 5, 9, 11):
            numbers[place] += lift
        return '{}M{:.0f},{:.0f} C{:.0f},{:.0f} {:.0f},{:.0f} {:.0f},{:.0f} C{:.0f},{:.0f} {:.0f},{:.0f} {:.0f},{:.0f}"'.format(match.group(1), *numbers)

    return HALF.sub(raise_it, svg)


def _bow(curve: list[float]) -> int:
    return 1 if curve[3] + curve[5] > curve[1] + curve[7] else -1


def _room_wanted(outer: list[float], inner: list[float]) -> float:
    side = _bow(outer)
    if _bow(inner) != side or inner[0] < outer[0] or inner[6] > outer[6] or inner[6] - inner[0] > outer[6] - outer[0] - UNIT:
        return 0
    points = [_bezier(step / NEST_STEPS, *outer[:8]) for step in range(NEST_STEPS + 1)]
    inside = [side * (_height_at(points, x) - y) for x, y in (_bezier(step / NEST_STEPS, *inner[:8]) for step in range(NEST_STEPS + 1))]
    return min(max(0, NEST_GAP - min(inside)), MOST_NEST_ROOM) if inside[0] > 0 and inside[-1] > 0 else 0


def _height_at(points: list[tuple[float, float]], x: float) -> float:
    return next((ya + (x - xa) * (yb - ya) / (xb - xa or 1) for (xa, ya), (xb, yb) in zip(points, points[1:]) if x <= xb), points[-1][1])


def _boxes(pattern: re.Pattern, svg: str) -> list[tuple]:
    return [(kind, *map(float, (x, y, w, h))) for kind, x, y, h, w in pattern.findall(svg)]


def _without_rooms(svg: str) -> str:
    kept, end = [], 0
    for room in ROOM.finditer(svg):
        if room.start() >= end:
            kept.append(svg[end:room.start()])
            end = _group_end(svg, room.start())
    return "".join([*kept, svg[end:]])


def _group(svg: str, id: str) -> str:
    start = svg.find(f'<g id="{id}"')
    return svg[start:_group_end(svg, start)] if start >= 0 else ""


def _group_end(svg: str, start: int) -> int:
    depth = 0
    for tag in GROUP_TAG.finditer(svg, start):
        depth += 1 if tag.group(0) == "<g" else -1
        if not depth:
            return tag.end()
    return start


def _thinner(curve: list[float], side: int) -> list[float]:
    return [value - side * THICKNESS if place in (3, 5) else value for place, value in enumerate(curve)]


def _beside_its_note(curve: list[float], side: int, goes_on: bool) -> list[float]:
    x0, y0, *_, x3, y3 = curve
    note = y0 if goes_on else y3
    depth = min((x3 - x0) / 2, 2 * UNIT)
    heights = [0, 0.8, 1, 0.8] if goes_on else [0.8, 1, 0.8, 0]
    xs = [x0, x0 + (x3 - x0) / 4, x0 + (x3 - x0) * 3 / 4, x3]
    return [value for x, height in zip(xs, heights) for value in (x, note + side * depth * height)]


def _lifted(curve: list[float], side: int, moves: tuple[bool, ...]):
    for half_spaces in range(2 * min(MAX_LIFT, int((curve[6] - curve[0]) / UNIT / 2)) + 1):
        for share in (1, 0.5, 0):
            lifts = [side * half_spaces * UNIT / 2 * (share if point in (0, 3) else 1) * moving for point, moving in enumerate(moves)]
            yield [value + lifts[place // 2] if place % 2 else value for place, value in enumerate(curve)], 0


def _beside_the_head(boxes: list[tuple], edge: int) -> tuple:
    _, x, y, w, h = next(box for box in boxes if box[0] == "note")
    return "head", x + edge * w + (edge - 0.5) * GAP, y + h / 2, 0, 0


def _ends_against_a_head(curve: list[float], boxes: list[tuple]) -> int:
    return sum(any(kind == "note" and left - GAP < x < left + w + GAP and top - GAP < y < top + h + GAP for kind, left, top, w, h in boxes)
               for x, y in (curve[:2], curve[6:]))


def _facing(notes: list[list[tuple]]) -> tuple[int, int]:
    (_, _, first, *_), (_, _, last, *_) = (boxes[0] for boxes in notes)
    return (1, -1) if first < last else (-1, 1)


def _stems_face(notes: list[list[tuple]]) -> bool:
    upper, lower = sorted(notes, key=lambda boxes: boxes[0][2])
    return _stem_points(upper) > 0 > _stem_points(lower)


def _stem_points(boxes: list[tuple]) -> float:
    heads = [y + h / 2 for kind, _, y, _, h in boxes if kind == "note"]
    return next((y + h / 2 - sum(heads) / len(heads) for kind, _, y, _, h in boxes if kind == "stem" and heads), 0)


def _between(notes: list[list[tuple]], sides: tuple[int, int]):
    (x0, y0), (x3, y3) = (_end(boxes, side) for boxes, side in zip(notes, sides))
    length = max(1, math.hypot(x3 - x0, y3 - y0) / UNIT)
    least = min(max(1, round(length / 8)), MAX_DEPTH - 1)
    depths = sorted(((a, b) for a in range(least, MAX_DEPTH) for b in range(least, MAX_DEPTH)), key=lambda pair: sum(pair) + abs(pair[0] - pair[1]))
    steep_start = sides[0] * (y3 - y0) > 0
    shapes = [(0.25, 0.75), (0.08, 0.6) if steep_start else (0.4, 0.92)]
    for near, far in shapes if abs(y3 - y0) < LEANING * UNIT else shapes[::-1]:
        for a, b in depths:
            yield [x0, y0, x0 + (x3 - x0) * near, y0 + (y3 - y0) * near + sides[0] * a * UNIT,
                   x0 + (x3 - x0) * far, y0 + (y3 - y0) * far + sides[1] * b * UNIT, x3, y3], DEPTH_COST * (a + b) / 2 / length


def _end(boxes: list[tuple], side: int) -> tuple[float, float]:
    _, x, y, w, h = max(boxes, key=lambda box: side * (box[2] + box[4] / 2) + box[4] / 2)
    return x + w / 2, y + h + GAP if side > 0 else y - GAP


def _clearest(curves, ends: list[tuple[float, float]] | None, boxes, beams, clearance: bool = False) -> tuple[list[float], float]:
    curves = list(curves)
    boxes, beams = _within_reach([curve for curve, _ in curves], boxes, beams)
    best, fewest, taken, xs = None, None, [], None
    for curve, cost in curves:
        if fewest is not None and cost >= fewest:
            continue
        if curve[::2] != xs:
            xs = curve[::2]
            taken = _taken(curve, boxes, beams)
        fixed = [(curve[0], curve[1]), (curve[6], curve[7])] if ends is None else ends
        touching = cost
        for t, x, heights in taken:
            if fewest is not None and touching >= fewest:
                break
            y = _bezier(t, *curve)[1]
            if any(math.hypot(x - ex, y - ey) <= UNIT for ex, ey in fixed):
                continue
            gap = min(max(top - y, y - bottom) for top, bottom in heights)
            if gap <= 0:
                touching += 1
            if clearance:
                touching += max(0, 1 - max(0, gap) / UNIT) * STEP / UNIT
        if fewest is None or touching < fewest:
            best, fewest = curve, touching
        if not touching:
            break
    return best, fewest


def _within_reach(curves: list[list[float]], boxes, beams) -> tuple[list, list]:
    xs, ys = ([value for curve in curves for value in curve[axis::2]] for axis in (0, 1))
    left, right, top, bottom = min(xs) - CLEAR, max(xs) + CLEAR, min(ys) - CLEAR, max(ys) + CLEAR
    return ([box for box in boxes if box[1] <= right and box[1] + box[3] >= left and box[2] <= bottom and box[2] + box[4] >= top],
            [beam for beam in beams if min(x for x, _ in beam) <= right and max(x for x, _ in beam) >= left
             and min(y for _, y in beam) <= bottom and max(y for _, y in beam) >= top])


def _taken(curve: list[float], boxes, beams) -> list[tuple[float, float, list[tuple[float, float]]]]:
    left, right = min(curve[::2]), max(curve[::2])
    near = [b for b in boxes if b[1] - CLEAR <= right and b[1] + b[3] + CLEAR >= left]
    steps = max(int(math.hypot(curve[6] - curve[0], curve[7] - curve[1]) / STEP), 10)
    taken = []
    for t in (step / steps for step in range(steps + 1)):
        x = _bezier(t, *curve)[0]
        heights = [(y - CLEAR, y + h + CLEAR) for _, bx, y, w, h in near if bx - CLEAR <= x <= bx + w + CLEAR]
        heights += [(min(ys) - CLEAR, max(ys) + CLEAR) for beam in beams if (ys := _crossings(beam, x))]
        if heights:
            taken.append((t, x, heights))
    return taken


def _crossings(polygon: list[tuple[float, float]], x: float) -> list[float]:
    return [ya + (x - xa) * (yb - ya) / (xb - xa) for (xa, ya), (xb, yb) in zip(polygon, polygon[1:] + polygon[:1]) if min(xa, xb) <= x <= max(xa, xb) and xa != xb]


def _sides(mei: str, svgs: list[str]) -> tuple[dict[str, str], dict[str, tuple[str, str, bool]]]:
    index = ScoreIndex(mei)
    events, start = {}, {}
    time = Fraction(0)
    for measure in index.measures:
        for event in measure.events:
            events[event.id], start[event.id] = event, time + event.onset
        time += measure.length
    written = {id: (event.staff, event.layer) for id, event in events.items()}
    for match in re.finditer(r'<(chord|note)\b[^>]*\bstaff="(\d+)"(?:[^>]*/>|.*?</\1>)', mei, flags=re.S):
        staff = match.group(2)
        for id in re.findall(r'<note\b[^>]*xml:id="([^"]+)"', match.group(0)):
            if id in events:
                events[id] = replace(events[id], staff=int(staff))
    first_note = {chord: note for chord, note in re.findall(r'<chord\b[^>]*xml:id="([^"]+)"[^>]*>(?:(?!</chord>).)*?<note\b[^>]*xml:id="([^"]+)"', mei, flags=re.S)}
    beam_of = _beams(mei)
    crossing = []
    for first, last in re.findall(r'<beamSpan\b[^>]*startid="#([^"]+)"[^>]*endid="#([^"]+)"', mei):
        first, last = first_note.get(first, first), first_note.get(last, last)
        if first in events and last in events and events[first].staff != events[last].staff and written[first] == written[last]:
            crossing.append((written[first], start[first], start[last]))
    by_staff: dict[int, list[Event]] = {}
    for event in sorted(events.values(), key=lambda event: start[event.id]):
        by_staff.setdefault(event.staff, []).append(event)
    starts = {staff: [start[event.id] for event in line] for staff, line in by_staff.items()}
    longest = max((event.duration for event in events.values()), default=0)
    stems = _stem_directions(svgs)
    drawn = {slur for svg in svgs for slur, *_ in SLUR.findall(svg)}
    sides, between_staves = {}, {}
    for tag in re.findall(r"<slur\b[^>]*/>", mei):
        ids = dict(re.findall(r'\b(xml:id|startid|endid|curvedir)="#?([^"]+)"', tag))
        if ids.get("xml:id") not in drawn or "startid" not in ids or "endid" not in ids:
            continue
        a, b = (events.get(first_note.get(ids[key], ids[key])) for key in ("startid", "endid"))
        if not a or not b or start[b.id] < start[a.id]:
            continue
        if a.staff != b.staff:
            between_staves[ids["xml:id"]] = ids["startid"], ids["endid"], "curvedir" in ids
            continue
        t0, t1 = start[a.id], start[b.id]
        begin, end = bisect_left(starts[a.staff], t0 - longest), bisect_right(starts[a.staff], t1 + (b.duration or 0))
        near = by_staff[a.staff][begin:end]
        voice = [e for e in near if e.layer == a.layer and e.pitch and t0 <= start[e.id] <= t1]
        other_layers = [
            e for e in near
            if e.layer != a.layer and start[e.id] < t1 + (b.duration or 0) and start[e.id] + e.duration > t0
        ]
        others = [e for e in other_layers if e.pitch]
        under_one_beam = a.id in beam_of and beam_of[a.id] == beam_of.get(b.id)
        beside_rests_only = other_layers and not others
        if any(written[a.id] == line and written[b.id] == line and t_first <= t0 and t1 <= t_last for line, t_first, t_last in crossing):
            side = "above"
        elif "curvedir" in ids and (not under_one_beam or beside_rests_only):
            side = ids["curvedir"]
        elif others:
            side = "above" if _top_line(voice, start) >= _top_line(others, start) else "below"
        else:
            directions = {stems[e.id] for e in ([a] if a.grace and t0 == t1 else voice) if e.id in stems}
            side = "below" if directions == {"up"} else "above"
        sides[ids["xml:id"]] = side
    for tie, first, last in re.findall(r'<tie\b[^>]*xml:id="([^"]+)"[^>]*startid="#([^"]+)"[^>]*endid="#([^"]+)"', mei):
        if first in events and last in events and events[first].staff != events[last].staff:
            between_staves[tie] = first, last, False
    return sides, between_staves


def _beams(mei: str) -> dict[str, int]:
    beam_of, depth, number = {}, 0, 0
    for tag, note in re.findall(r'<(/?beam)\b[^>]*>|<note\b[^>]*xml:id="([^"]+)"', mei):
        if note:
            if depth:
                beam_of[note] = number
        else:
            number += tag == "beam" and not depth
            depth += 1 if tag == "beam" else -1
    return beam_of


def _top_line(events, start) -> float:
    tops: dict[Fraction, int] = {}
    for event in events:
        tops[start[event.id]] = max(tops.get(start[event.id], 0), midi(event.pitch))
    return sum(tops.values()) / len(tops)


def _stem_directions(svgs: list[str]) -> dict[str, str]:
    result = {}
    for svg in svgs:
        root = ET.fromstring(svg)
        for group in root.iter(f"{SVG}g"):
            kind = group.get("class", "").split()
            if "note" not in kind and "chord" not in kind:
                continue
            stem = next((child for child in group if child.get("class") == "stem"), None)
            if stem is None:
                continue
            stem_box = _rect(stem, "stem")
            heads = [box for head in group.iter(f"{SVG}g") if (box := _rect(head, "note"))]
            if not stem_box or not heads:
                continue
            direction = "up" if stem_box[1] < min(head[1] for head in heads) - 10 else "down"
            notes = [group] if "note" in kind else [child for child in group.iter(f"{SVG}g") if child.get("class") == "note"]
            for note in notes:
                result[note.get("id")] = direction
    return result


def _rect(group: ET.Element, kind: str) -> tuple[float, float, float, float] | None:
    for box in group:
        if box.get("class") == f"{kind} bounding-box":
            rect = box.find(f"{SVG}rect")
            if rect is not None:
                return tuple(float(rect.get(key)) for key in ("x", "y", "width", "height"))
    return None


def _set(mei: str, attribute: str, values: dict[str, str]) -> str:
    def replace(match: re.Match) -> str:
        if match.group(1) not in values:
            return match.group(0)
        tag = re.sub(rf'\s+{attribute}="[^"]*"', "", match.group(0))
        return tag.replace("<slur ", f'<slur {attribute}="{values[match.group(1)]}" ', 1)

    return re.sub(r'<slur\b[^>]*xml:id="([^"]+)"[^>]*/>', replace, mei)


def _obstacles(svg: str) -> tuple[list, list]:
    boxes = _boxes(BOX, svg)
    beams = [[tuple(map(float, point.split(","))) for point in points.split()] for points in POLYGON.findall(svg)]
    return boxes, beams


def _pages(toolkit) -> list[str]:
    return [toolkit.renderToSVG(page) for page in range(1, toolkit.getPageCount() + 1)]


def _curves(svgs: list[str]):
    for svg in svgs:
        boxes, beams = _obstacles(svg)
        for slur, *numbers in SLUR.findall(svg):
            yield slur, tuple(map(float, numbers)), boxes, beams


def _collisions(svgs: list[str]) -> dict[str, tuple[float, float]]:
    result = {}
    for slur, (x0, y0, x1, y1, x2, y2, x3, y3), boxes, beams in _curves(svgs):
        steps = max(int(abs(x3 - x0) / STEP), 10)
        points = [_bezier(t / steps, x0, y0, x1, y1, x2, y2, x3, y3) for t in range(steps + 1)]
        middle = [p for p in points if x0 + (x3 - x0) * END_ZONE < p[0] < x3 - (x3 - x0) * END_ZONE]
        above = points[len(points) // 2][1] < (y0 + y3) / 2
        need, height = 0.0, abs(_bezier(0.5, x0, y0, x1, y1, x2, y2, x3, y3)[1] - (y0 + y3) / 2)
        if not middle:
            result[slur] = need, height
            continue
        left, right = min(px for px, _ in middle), max(px for px, _ in middle)
        top, bottom = min(py for _, py in middle) - CLEAR, max(py for _, py in middle) + CLEAR
        obstacles = [b for b in boxes if b[1] - CLEAR <= right and left <= b[1] + b[3] + CLEAR and b[2] <= bottom and top <= b[2] + b[4]
                     and (b[0] != "note" or not any(b[1] - CLEAR <= x <= b[1] + b[3] + CLEAR for x in (x0, x3)))
                     and not (b[0] == "tie" and b[1] <= x0 and x3 <= b[1] + b[3])]
        near_beams = [beam for beam in beams if min(x for x, _ in beam) <= right and left <= max(x for x, _ in beam)
                      and min(y for _, y in beam) <= bottom and top <= max(y for _, y in beam)]
        for px, py in middle:
            for _, bx, by, bw, bh in obstacles:
                if bx - CLEAR <= px <= bx + bw + CLEAR and by - CLEAR <= py <= by + bh + CLEAR:
                    need = max(need, py - (by - CLEAR) if above else (by + bh + CLEAR) - py)
            for beam in near_beams:
                if any(_inside(px, py + dy, beam) for dy in (-CLEAR, 0, CLEAR)):
                    ys = [y for _, y in beam]
                    need = max(need, py - (min(ys) - CLEAR) if above else (max(ys) + CLEAR) - py)
        result[slur] = need, height
    return result


def _bezier(t, x0, y0, x1, y1, x2, y2, x3, y3) -> tuple[float, float]:
    a, b, c, d = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t**2 * (1 - t), t**3
    return a * x0 + b * x1 + c * x2 + d * x3, a * y0 + b * y1 + c * y2 + d * y3


def _inside(x: float, y: float, polygon: list[tuple[float, float]]) -> bool:
    inside = False
    for (xa, ya), (xb, yb) in zip(polygon, polygon[1:] + polygon[:1]):
        if (ya > y) != (yb > y) and x < xa + (y - ya) * (xb - xa) / (yb - ya):
            inside = not inside
    return inside
