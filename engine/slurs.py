from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import replace
from fractions import Fraction

from engine.score import midi
from engine.score import ScoreIndex

SLUR = re.compile(r'<g id="([^"]+)" class="slur"[^>]*>\s*<path d="M([-\d.]+),([-\d.]+) C([-\d.]+),([-\d.]+) ([-\d.]+),([-\d.]+) ([-\d.]+),([-\d.]+)')
OVER_A_LINE_BREAK = re.compile(r'class="slur id-([^" ]+) spanning"')
HALF = re.compile(r'(<g (?:id="([^"]+)" class="slur"|class="slur id-([^" ]+) spanning")[^>]*>(?:\s*<g id="bbox-[^"]*"[^>]*>.*?</g>)?\s*<path d=")(M[^"]+)"', re.S)
STAFF_LINE = re.compile(r'd="M[-\d.]+ [-\d.]+ L([-\d.]+) ')
BOX = re.compile(r'class="(stem|note|tupletNum|tie) bounding-box"[^>]*>\s*<rect x="([-\d.]+)" y="([-\d.]+)" height="([-\d.]+)" width="([-\d.]+)"')
MARK = re.compile(BOX.pattern.replace("stem|note|tupletNum|tie", "dynam|tempo|dir|text"))
LINE = re.compile(r'<polyline\b[^>]*points="([^"]+)"')
POLYGON = re.compile(r'<polygon points="([^"]+)"')
SVG = "{http://www.w3.org/2000/svg}"
END_ZONE = 0.15
CLEAR = 25
STEP = 40
UNIT = 180
THICKNESS = 60
MAX_LIFT = 8


def untangle(toolkit, relayout: Callable[[str], None]) -> set[str]:
    mei = toolkit.getMEI()
    sides, between_staves = _sides(mei, [toolkit.renderToSVG(page) for page in range(1, toolkit.getPageCount() + 1)])
    for slur, side in sides.items():
        mei = _set(mei, slur, "curvedir", side)
    if sides:
        relayout(mei)
    if between_staves:
        mei = _bend_both_ways(toolkit, relayout, mei, between_staves)
    lifted: dict[str, int] = {}
    for _ in range(4):
        lift = {slur: need for slur, (need, _) in _collisions(toolkit).items() if need > 0 and slur not in between_staves}
        if lift:
            broken = _over_line_breaks(toolkit)
            lift = {slur: need for slur, need in lift.items() if slur not in broken}
        if not lift:
            break
        for slur, (height, need) in _heights(toolkit, lift).items():
            step = math.ceil(need / UNIT)
            lifted[slur] = lifted[slur] + step if slur in lifted else math.ceil((height + need) / UNIT)
            mei = _set(mei, slur, "bulge", f"{lifted[slur]} 50")
        relayout(mei)
    return between_staves


def redraw_at_line_breaks(svg: str, between_staves: set[str]) -> str:
    right_edge = max(map(float, STAFF_LINE.findall(svg)), default=0.0)
    boxes, beams = _obstacles(svg)
    boxes += [(kind, *map(float, (x, y, w, h))) for kind, x, y, h, w in MARK.findall(svg)]
    for points in LINE.findall(svg):
        line = [tuple(map(float, point.split(","))) for point in points.split()]
        boxes += [("line", min(xa, xb), min(ya, yb), abs(xb - xa), abs(yb - ya)) for (xa, ya), (xb, yb) in zip(line, line[1:])]

    def redraw(match: re.Match) -> str:
        opening, first, later, path = match.groups()
        numbers = [float(number) for number in re.findall(r"-?\d+(?:\.\d+)?", path)]
        if len(numbers) != 14:
            return match.group(0)
        outer, inner = numbers[:8], [*numbers[12:], *numbers[10:12], *numbers[8:10], *numbers[6:8]]
        goes_on = outer[6] > right_edge - UNIT / 2
        if not later and not goes_on:
            return match.group(0)
        x0, y0, x1, y1, x2, y2, x3, y3 = outer
        side = 1 if (x3 - x0) * (y1 + y2 - 2 * y0) > (y3 - y0) * (x1 + x2 - 2 * x0) else -1
        moves = (bool(later), True, True, goes_on)
        if (first or later) in between_staves and not (later and goes_on):
            outer = _beside_its_note(outer, side, goes_on)
            inner = [value - side * THICKNESS if place in (3, 5) else value for place, value in enumerate(outer)]
        a = _clear_of_marks(outer, side, moves, boxes, beams)
        if a == numbers[:8]:
            return match.group(0)
        b = [value + moved - before for value, moved, before in zip(inner, a, outer)]
        return '{}M{:.0f},{:.0f} C{:.0f},{:.0f} {:.0f},{:.0f} {:.0f},{:.0f} C{:.0f},{:.0f} {:.0f},{:.0f} {:.0f},{:.0f}"'.format(opening, *a, *b[4:6], *b[2:4], *b[:2])

    return HALF.sub(redraw, svg)


def _beside_its_note(curve: list[float], side: int, goes_on: bool) -> list[float]:
    x0, y0, *_, x3, y3 = curve
    note = y0 if goes_on else y3
    depth = min((x3 - x0) / 2, 2 * UNIT)
    heights = [0, 0.8, 1, 0.8] if goes_on else [0.8, 1, 0.8, 0]
    xs = [x0, x0 + (x3 - x0) / 4, x0 + (x3 - x0) * 3 / 4, x3]
    return [value for x, height in zip(xs, heights) for value in (x, note + side * depth * height)]


def _clear_of_marks(curve: list[float], side: int, moves: tuple[bool, ...], boxes, beams) -> list[float]:
    x0, x3 = curve[0], curve[6]
    ends = [x for x, moving in ((x0, moves[0]), (x3, moves[3])) if not moving]
    near = [b for b in boxes if b[1] - CLEAR <= x3 and b[1] + b[3] + CLEAR >= x0 and not any(b[1] - CLEAR <= x <= b[1] + b[3] + CLEAR for x in ends)]
    steps = max(int((x3 - x0) / STEP), 10)
    taken = []
    for t in (step / steps for step in range(steps + 1)):
        x = _bezier(t, *curve)[0]
        if (moves[0] or x > x0 + UNIT) and (moves[3] or x < x3 - UNIT):
            heights = [(y - CLEAR, y + h + CLEAR) for _, bx, y, w, h in near if bx - CLEAR <= x <= bx + w + CLEAR]
            heights += [(min(ys) - CLEAR, max(ys) + CLEAR) for beam in beams if (ys := _crossings(beam, x))]
            taken.append((t, heights))
    most = min(MAX_LIFT, int((x3 - x0) / UNIT / 2))
    best, fewest = curve, None
    for half_spaces in range(2 * most + 1):
        for share in (1, 0.5, 0):
            lifts = [side * half_spaces * UNIT / 2 * (share if point in (0, 3) else 1) * moving for point, moving in enumerate(moves)]
            lifted = [value + lifts[place // 2] if place % 2 else value for place, value in enumerate(curve)]
            touching = sum(any(top <= y <= bottom for top, bottom in heights) for y, heights in ((_bezier(t, *lifted)[1], heights) for t, heights in taken if heights))
            if fewest is None or touching < fewest:
                best, fewest = lifted, touching
            if not touching:
                return best
    return best


def _crossings(polygon: list[tuple[float, float]], x: float) -> list[float]:
    return [ya + (x - xa) * (yb - ya) / (xb - xa) for (xa, ya), (xb, yb) in zip(polygon, polygon[1:] + polygon[:1]) if min(xa, xb) <= x <= max(xa, xb) and xa != xb]


def _bend_both_ways(toolkit, relayout: Callable[[str], None], mei: str, between_staves: set[str]) -> str:
    one_way = {slur: hits for slur, (_, hits) in _collisions(toolkit).items() if hits and slur in between_staves}
    if not one_way:
        return mei
    bent = mei
    for slur in one_way:
        bent = _set(bent, slur, "curvedir", "mixed")
    relayout(bent)
    both_ways = {slur: hits for slur, (_, hits) in _collisions(toolkit).items()}
    better = [slur for slur, hits in one_way.items() if both_ways.get(slur, hits) < hits]
    if len(better) == len(one_way):
        return bent
    for slur in better:
        mei = _set(mei, slur, "curvedir", "mixed")
    relayout(mei)
    return mei


def _sides(mei: str, svgs: list[str]) -> tuple[dict[str, str], set[str]]:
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
    beam_of = {id: number for number, beam in enumerate(re.findall(r"<beam\b.*?</beam>", mei, flags=re.S)) for id in re.findall(r'<note\b[^>]*xml:id="([^"]+)"', beam)}
    crossing = []
    for first, last in re.findall(r'<beamSpan\b[^>]*startid="#([^"]+)"[^>]*endid="#([^"]+)"', mei):
        first, last = first_note.get(first, first), first_note.get(last, last)
        if first in events and last in events and events[first].staff != events[last].staff and written[first] == written[last]:
            crossing.append((written[first], start[first], start[last]))
    stems = _stem_directions(svgs)
    drawn = {slur for svg in svgs for slur, *_ in SLUR.findall(svg)}
    sides, between_staves = {}, set()
    for tag in re.findall(r"<slur\b[^>]*/>", mei):
        ids = dict(re.findall(r'\b(xml:id|startid|endid|curvedir)="#?([^"]+)"', tag))
        if ids.get("xml:id") not in drawn or "startid" not in ids or "endid" not in ids:
            continue
        a, b = (events.get(first_note.get(ids[key], ids[key])) for key in ("startid", "endid"))
        if not a or not b or start[b.id] < start[a.id]:
            continue
        if a.staff != b.staff:
            between_staves.add(ids["xml:id"])
            continue
        t0, t1 = start[a.id], start[b.id]
        voice = [e for e in events.values() if e.staff == a.staff and e.layer == a.layer and e.pitch and t0 <= start[e.id] <= t1]
        other_layers = [
            e for e in events.values()
            if e.staff == a.staff and e.layer != a.layer and start[e.id] < t1 + (b.duration or 0) and start[e.id] + e.duration > t0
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
    return sides, between_staves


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


def _set(mei: str, slur: str, attribute: str, value: str) -> str:
    def replace(match: re.Match) -> str:
        tag = re.sub(rf'\s+{attribute}="[^"]*"', "", match.group(0))
        return tag.replace("<slur ", f'<slur {attribute}="{value}" ', 1)

    return re.sub(rf'<slur\b[^>]*xml:id="{re.escape(slur)}"[^>]*/>', replace, mei, count=1)


def _obstacles(svg: str) -> tuple[list, list]:
    boxes = [(kind, float(x), float(y), float(w), float(h)) for kind, x, y, h, w in BOX.findall(svg)]
    beams = [[tuple(map(float, point.split(","))) for point in points.split()] for points in POLYGON.findall(svg)]
    return boxes, beams


def _curves(toolkit):
    for page in range(1, toolkit.getPageCount() + 1):
        svg = toolkit.renderToSVG(page)
        boxes, beams = _obstacles(svg)
        for slur, *numbers in SLUR.findall(svg):
            yield slur, tuple(map(float, numbers)), boxes, beams


def _over_line_breaks(toolkit) -> set[str]:
    return {slur for page in range(1, toolkit.getPageCount() + 1) for slur in OVER_A_LINE_BREAK.findall(toolkit.renderToSVG(page))}


def _collisions(toolkit) -> dict[str, tuple[float, int]]:
    result = {}
    for slur, (x0, y0, x1, y1, x2, y2, x3, y3), boxes, beams in _curves(toolkit):
        steps = max(int(abs(x3 - x0) / STEP), 10)
        points = [_bezier(t / steps, x0, y0, x1, y1, x2, y2, x3, y3) for t in range(steps + 1)]
        middle = [p for p in points if x0 + (x3 - x0) * END_ZONE < p[0] < x3 - (x3 - x0) * END_ZONE]
        above = points[len(points) // 2][1] < (y0 + y3) / 2
        need, hits = 0.0, 0
        if not middle:
            result[slur] = need, hits
            continue
        left, right = min(px for px, _ in middle), max(px for px, _ in middle)
        top, bottom = min(py for _, py in middle) - CLEAR, max(py for _, py in middle) + CLEAR
        obstacles = [b for b in boxes if b[1] - CLEAR <= right and left <= b[1] + b[3] + CLEAR and b[2] <= bottom and top <= b[2] + b[4]
                     and (b[0] != "note" or not any(b[1] - CLEAR <= x <= b[1] + b[3] + CLEAR for x in (x0, x3)))]
        near_beams = [beam for beam in beams if min(x for x, _ in beam) <= right and left <= max(x for x, _ in beam)
                      and min(y for _, y in beam) <= bottom and top <= max(y for _, y in beam)]
        for px, py in middle:
            blocked = False
            for _, bx, by, bw, bh in obstacles:
                if bx - CLEAR <= px <= bx + bw + CLEAR and by - CLEAR <= py <= by + bh + CLEAR:
                    blocked = True
                    need = max(need, py - (by - CLEAR) if above else (by + bh + CLEAR) - py)
            for beam in near_beams:
                if any(_inside(px, py + dy, beam) for dy in (-CLEAR, 0, CLEAR)):
                    blocked = True
                    ys = [y for _, y in beam]
                    need = max(need, py - (min(ys) - CLEAR) if above else (max(ys) + CLEAR) - py)
            hits += blocked
        result[slur] = need, hits
    return result


def _heights(toolkit, wanted: dict[str, float]) -> dict[str, tuple[float, float]]:
    result = {}
    for slur, (x0, y0, x1, y1, x2, y2, x3, y3), _, _ in _curves(toolkit):
        if slur in wanted:
            apex = _bezier(0.5, x0, y0, x1, y1, x2, y2, x3, y3)[1]
            result[slur] = (abs(apex - (y0 + y3) / 2), wanted[slur])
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
