from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from engine.score import Event, ScoreIndex

SVG = "{http://www.w3.org/2000/svg}"
SPACE = 180
CLEAR = 30
FARTHEST = 8
BEAM_PIECES = 12
OBSTACLES = {"note", "accid", "stem", "flag", "dots"}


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

    def lowered(self, by: float) -> Rect:
        return Rect(self.left, self.top + by, self.right, self.bottom + by)


@dataclass
class Rest:
    id: str
    box: Rect
    line: float


@dataclass
class Voice:
    rests: list[Rest] = field(default_factory=list)
    heads: dict[str, Rect] = field(default_factory=dict)
    drawn: list[Rect] = field(default_factory=list)


@dataclass
class Staff:
    bottom_line: float
    voices: list[Voice]


def clear(toolkit, relayout: Callable[[str], None], index: ScoreIndex) -> None:
    events = {event.id: event for measure in index.measures for event in measure.events}
    original: dict[str, str] = {}
    settled: set[str] = set()
    for _ in range(3):
        moves = {rest: loc for page in range(1, toolkit.getPageCount() + 1)
                 for staff in shared_staves(toolkit.renderToSVG(page)) for rest, loc in _moves(staff, events) if rest not in settled}
        if not moves:
            return

        def place(tag: re.Match) -> str:
            rest = tag.group(1)
            if rest not in moves:
                return tag.group(0)
            if rest in original:
                settled.add(rest)
                return original[rest]
            original[rest] = tag.group(0)
            return re.sub(r'\s(?:ploc|oloc|loc)="[^"]*"', "", tag.group(0)).replace("<rest", f'<rest loc="{moves[rest]}"', 1)

        relayout(re.sub(r'<rest\b[^>]*xml:id="([^"]+)"[^>]*>', place, toolkit.getMEI()))


def shared_staves(svg: str) -> Iterator[Staff]:
    for group in ET.fromstring(svg).iter(f"{SVG}g"):
        if group.get("class") != "staff":
            continue
        layers = [child for child in group if child.get("class") == "layer"]
        lines = [float(path.get("d").split()[1]) for path in group.findall(f"{SVG}path")]
        if len(layers) > 1 and lines:
            yield Staff(max(lines), [_voice(layer) for layer in layers])


def _voice(layer: ET.Element) -> Voice:
    voice = Voice()
    for group in layer.iter(f"{SVG}g"):
        kind = group.get("class")
        if kind == "beam":
            voice.drawn += [piece for polygon in group.iter(f"{SVG}polygon") for piece in _pieces(polygon.get("points"))]
        if kind != "rest" and kind not in OBSTACLES or not (box := _box(group)):
            continue
        if kind == "rest":
            glyph = next(group.iter(f"{SVG}use"))
            voice.rests.append(Rest(group.get("id"), box, float(re.search(r"translate\([-\d.]+, ([-\d.]+)\)", glyph.get("transform"))[1])))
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


def _moves(staff: Staff, events: dict[str, Event]) -> Iterator[tuple[str, int]]:
    placed: list[Rect] = []
    for number, voice in enumerate(staff.voices):
        others = [other for other in staff.voices if other is not voice]
        obstacles = [box for other in others for box in other.drawn]
        for rest in (rest for rest in voice.rests if rest.id in events):
            sounding = _sounding(rest, others, events)
            down = _side(rest, voice, sounding or [box for other in others for box in other.heads.values()], events) or (1 if number else -1)
            beyond = _edge(voice, sounding, down)
            clashes = lambda box: (any(box.meets(other) for other in obstacles + placed)
                                   or beyond is not None and (beyond - (box.top if down > 0 else box.bottom)) * down > 0)
            if clashes(rest.box):
                lowered = (rest.box.lowered(down * step * SPACE) for step in range(1, FARTHEST + 1))
                free = next((box for box in lowered if not clashes(box) and not any(box.meets(near, CLEAR) for near in voice.drawn + obstacles)), None)
                if free:
                    yield rest.id, round((staff.bottom_line - rest.line - free.top + rest.box.top) / SPACE * 2)
                    placed.append(free)
                    continue
            placed.append(rest.box)


def _sounding(rest: Rest, others: list[Voice], events: dict[str, Event]) -> list[Rect]:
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
