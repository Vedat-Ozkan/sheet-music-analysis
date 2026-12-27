from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from engine.score import Event, ScoreIndex
from engine.slurs import SLUR, _bezier

SVG = "{http://www.w3.org/2000/svg}"
SPACE = 180
CLEAR = 30
FARTHEST = 8
FARTHEST_FROM_A_CLASH = 12
OUTSIDE_THE_STAFF = 5
FROM_ITS_PLACE = 3
ROUNDS = 4
BEAM_PIECES = 12
SLUR_PIECES = 20
RESTS = {"rest", "mRest"}
OBSTACLES = {"note", "accid", "stem", "flag", "dots", "clef", "artic"}


@dataclass
class Rect:
    left: float
    top: float
    right: float
    bottom: float

    @property
    def middle(self) -> float:
        return (self.top + self.bottom) / 2

    def meets(self, other: Rect, gap: float = 0.0) -> bool:
        return (self.left < other.right + gap and other.left < self.right + gap
                and self.top < other.bottom + gap and other.top < self.bottom + gap)

    def taller(self, by: float) -> Rect:
        return Rect(self.left, self.top - by, self.right, self.bottom + by)

    def lowered(self, by: float) -> Rect:
        return Rect(self.left, self.top + by, self.right, self.bottom + by)


@dataclass
class Rest:
    id: str
    box: Rect
    line: float
    whole_bar: bool


@dataclass
class Voice:
    rests: list[Rest] = field(default_factory=list)
    heads: dict[str, Rect] = field(default_factory=dict)
    drawn: list[Rect] = field(default_factory=list)


@dataclass
class Staff:
    top_line: float
    bottom_line: float
    voices: list[Voice]

    def distance(self, box: Rect) -> float:
        return max(self.top_line - box.bottom, box.top - self.bottom_line, 0)

    def visited_by(self, other: Staff) -> list[Rect]:
        return [box for voice in other.voices for box in voice.drawn if self.distance(box) <= other.distance(box)]


def merge(mei: str, index: ScoreIndex) -> str:
    alone = set(re.findall(r'<rest\b(?![^>]*\sstaff=)[^>]*xml:id="([^"]+)"', mei))
    hidden = set()
    for measure in index.measures:
        resting = [event for event in measure.events if event.id in alone]
        hidden |= {rest.id for rest in resting if any(_covers(other, rest) for other in resting if other.staff == rest.staff and other.layer != rest.layer)}
    return re.sub(r'<rest\b([^>]*xml:id="([^"]+)")', lambda tag: f"<space{tag.group(1)}" if tag.group(2) in hidden else tag.group(0), mei)


def _covers(other: Event, rest: Event) -> bool:
    return (other.onset, other.duration) == (rest.onset, rest.duration) and other.layer < rest.layer


def clear(toolkit, relayout: Callable[[str], None], index: ScoreIndex) -> None:
    events = {event.id: event for measure in index.measures for event in measure.events}
    original: dict[str, str] = {}
    tried: dict[str, list[int]] = {}
    settled: set[str] = set()
    for _ in range(ROUNDS):
        moves = {rest: height for svg in map(toolkit.renderToSVG, range(1, toolkit.getPageCount() + 1)) for slurs in [_slurs(svg)] for bar in staves_of_bars(svg)
                 for rest, height in _moves(bar, slurs, events, tried) if rest not in settled}
        if not moves:
            return

        def place(tag: re.Match) -> str:
            rest = tag.group(2)
            if rest not in moves:
                return tag.group(0)
            original.setdefault(rest, tag.group(0))
            if moves[rest] is None:
                settled.add(rest)
                return original[rest]
            return re.sub(r'\s(?:ploc|oloc|loc)="[^"]*"', "", tag.group(0)).replace(f"<{tag.group(1)}", f'<{tag.group(1)} loc="{moves[rest]}"', 1)

        relayout(re.sub(r'<(m?[Rr]est)\b[^>]*xml:id="([^"]+)"[^>]*>', place, toolkit.getMEI()))


def staves_of_bars(svg: str) -> Iterator[list[Staff]]:
    for bar in ET.fromstring(svg).iter(f"{SVG}g"):
        if bar.get("class") != "measure":
            continue
        staves = []
        for group in bar.findall(f"{SVG}g"):
            if group.get("class") == "staff" and (lines := [float(path.get("d").split()[1]) for path in group.findall(f"{SVG}path")]):
                staves.append(Staff(min(lines), max(lines), [_voice(layer) for layer in group if layer.get("class") == "layer"]))
        yield staves


def _slurs(svg: str) -> list[Rect]:
    curves = [[_bezier(n / SLUR_PIECES, *map(float, numbers)) for n in range(SLUR_PIECES + 1)] for _, *numbers in SLUR.findall(svg)]
    return [Rect(x, min(y, z), w, max(y, z)) for curve in curves for (x, y), (w, z) in zip(curve, curve[1:])]


def _voice(layer: ET.Element) -> Voice:
    voice = Voice()
    for group in layer.iter(f"{SVG}g"):
        kind = group.get("class")
        if kind == "beam":
            voice.drawn += [piece for polygon in group.iter(f"{SVG}polygon") for piece in _pieces(polygon.get("points"))]
        if kind not in RESTS and kind not in OBSTACLES or not (box := _box(group)):
            continue
        if kind in RESTS:
            glyph = next(group.iter(f"{SVG}use"))
            voice.rests.append(Rest(group.get("id"), box, float(re.search(r"translate\([-\d.]+, ([-\d.]+)\)", glyph.get("transform"))[1]), kind == "mRest"))
        else:
            voice.drawn.append(box)
        if kind == "note":
            voice.heads[group.get("id")] = box
    return voice


def _box(group: ET.Element) -> Rect | None:
    for child in group:
        if child.get("class", "").endswith("bounding-box") and (rect := child.find(f"{SVG}rect")) is not None:
            x, y, width, height = (float(rect.get(name)) for name in ("x", "y", "width", "height"))
            return Rect(x, y, x + width, y + height) if width else None
    return None


def _pieces(points: str) -> list[Rect]:
    corners = [tuple(map(float, point.split(","))) for point in points.split()]
    left, right = min(x for x, _ in corners), max(x for x, _ in corners)
    starts, ends = ([y for x, y in corners if x == side] for side in (left, right))
    at = lambda edge, part: edge(starts) + (edge(ends) - edge(starts)) * part / BEAM_PIECES
    return [Rect(left + (right - left) * n / BEAM_PIECES, min(at(min, n), at(min, n + 1)),
                 left + (right - left) * (n + 1) / BEAM_PIECES, max(at(max, n), at(max, n + 1))) for n in range(BEAM_PIECES)]


def _moves(staves: list[Staff], slurs: list[Rect], events: dict[str, Event], tried: dict[str, list[int]]) -> Iterator[tuple[str, int | None]]:
    placed: list[Rect] = []
    for staff in staves:
        visits = [(1 if other.top_line < staff.top_line else -1, box) for other in staves if other is not staff for box in staff.visited_by(other)]
        for number, voice in enumerate(staff.voices):
            others = [other for other in staff.voices if other is not voice]
            beside = [box for other in others for box in other.drawn]
            obstacles = beside + [box for _, box in visits]
            for rest in (rest for rest in voice.rests if rest.whole_bar or rest.id in events):
                sounding = _sounding(rest, others, events)
                visitor = next((away for away, box in visits if rest.box.meets(box)), 0)
                side = _side(rest, voice, sounding or [box for other in others for box in other.heads.values()], events)
                down = side or (0 if any(rest.box.meets(box) for box in beside) else visitor) or (1 if number else -1)
                beyond = _edge(voice, sounding, down)
                touches = lambda box: any(box.meets(other) for other in obstacles + placed if other != box)
                clashes = touches(rest.box)
                out_of_order = lambda box: beyond is not None and (beyond - (box.top if down > 0 else box.bottom)) * down > 0
                has_room = lambda box: not touches(box) and not any(box.meets(thing, CLEAR) for thing in obstacles) and not any(
                    box.meets(thing.taller(CLEAR)) for thing in voice.drawn)
                stands_free = lambda box: has_room(box) and not out_of_order(box)
                height = round((staff.bottom_line - rest.line) / SPACE * 2)
                at = lambda box: height - round((box.top - rest.box.top) / SPACE * 2)
                free = rest.box
                if clashes or rest.id not in tried and out_of_order(rest.box):
                    farthest = FARTHEST_FROM_A_CLASH if clashes else FARTHEST
                    before = tried.setdefault(rest.id, [height])
                    first = rest.box.lowered((height - before[0]) * SPACE / 2)
                    near = lambda box: abs(box.top - first.top) <= FROM_ITS_PLACE * SPACE or abs(at(box) - 4) <= 4 + 2 * OUTSIDE_THE_STAFF
                    ways = [(down, stands_free), (-down, has_room)] if clashes else [(down, stands_free)]
                    places = ([box for step in range(1, farthest + 1) if near(box := first.lowered(way * step * SPACE)) and at(box) not in before and fits(box)] for way, fits in ways)
                    free = next((min(found, key=lambda box: sum(box.meets(piece) for piece in slurs)) for found in places if found), None)
                    if free:
                        before.append(at(free))
                        yield rest.id, at(free)
                    elif len(before) > 1:
                        yield rest.id, None
                    free = free or first
                placed.append(free)


def _sounding(rest: Rest, others: list[Voice], events: dict[str, Event]) -> list[Rect]:
    if rest.whole_bar:
        return []
    start = events[rest.id].onset
    return [box for other in others for note, box in other.heads.items()
            if note in events and events[note].onset <= start < events[note].onset + events[note].duration]


def _side(rest: Rest, voice: Voice, others: list[Rect], events: dict[str, Event]) -> int:
    own = [note for note in voice.heads if note in events]
    if not own or not others:
        return 0
    start = events[rest.id].onset
    nearest = min((events[note].onset for note in own), key=lambda onset: (abs(onset - start), -onset))
    beside = [voice.heads[note].middle for note in own if events[note].onset == nearest]
    heights = [box.middle for box in others]
    return (min(beside) >= max(heights)) - (max(beside) <= min(heights))


def _edge(voice: Voice, sounding: list[Rect], down: int) -> float | None:
    if not sounding:
        return None
    edge = (max if down > 0 else min)(box.middle for box in sounding)
    return None if any((box.middle - edge) * down < 0 for box in voice.heads.values()) else edge
