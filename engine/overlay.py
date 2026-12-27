from __future__ import annotations

import functools
import itertools
import math
import re
from collections.abc import Callable, Iterator, Sequence
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from fractions import Fraction
from itertools import pairwise, zip_longest
from statistics import fmean
from typing import NamedTuple

from engine import notation, text
from engine.comparison import sounding
from engine.annotations import FAULT_ARROW_LABELS, Alternative, AnnotationList, Cadence, Callout, Harmony, NonChordTone, Phrase, RangeEnd, Region, VoiceLeading
from engine.score import FARTHEST_ON_A_PAGE, TOLERANCE, Event, Measure, PositionError, ScoreIndex, midi
from engine.slurs import crossings

SVG_NS = "http://www.w3.org/2000/svg"
S = f"{{{SVG_NS}}}"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")

FUNCTION_NAMES = {"T": "tonic", "PD": "pre-dom.", "D": "dominant"}
INK = "#1a1a1a"
ERROR = "#D50000"
ARROW = "#AA3377"
REPEATED = "#707070"

NUMERAL_SIZE = 440
LABEL_SIZE = 330
LINE = 26
NCT_NAMES = {
    "P": "PT", "PT": "PT", "PASSING": "PT", "N": "NT", "NT": "NT", "NEIGHBOR": "NT", "NEIGHBOUR": "NT",
    "S": "SUS", "SUS": "SUS", "SUSPENSION": "SUS", "A": "APP", "APP": "APP", "APPOGGIATURA": "APP",
    "E": "ET", "ET": "ET", "ESCAPE": "ET", "R": "RET", "RET": "RET", "RETARDATION": "RET",
    "ANT": "ANT", "ANTICIPATION": "ANT", "PED": "PED", "PEDAL": "PED",
}
FUNCTION_SIZE = 400
PHRASE_LETTER_SIZE = NUMERAL_SIZE
SECTION_LETTER = re.compile(r"[A-Za-z][′″']*")
LABEL_PAD = 55
MARK_GAP = 90
SPOT_STEP = 60
FARTHEST_LABEL = 1200
OTHER_SIDE = 150
LEFT_SIDE_WITH_A_LINE = 60
SIDEWAYS = 0.7
LINE_PAST, LINE_THROUGH = 540, 720
BRACKET_RISE = 230
CALLOUT_RADIUS = 190
LETTER_BOX = 1.15
ROW_STEP = 1.25 * NUMERAL_SIZE
ASCENT = 0.75
LEADING = 1.2
SIDE_CLEARANCE = 30
BOW_GAP = 90
BOW_RISES = range(270, 1531, 90)
BOW_LINE = 36
BOW_HEAD = 170
BOW_BESIDE = 200
BOW_CLASH = 20
BOW_GAIN = 0.01
MOST_COMPARISONS = 300_000
BOW_WEIGHTS = [((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3) for t in (step / 24 for step in range(25))]
ROOM_LINE, ROOM_MARGIN = 390, 2 * 180

UPRIGHT = re.compile(r"M([-\d.]+) ([-\d.]+) L\1 ([-\d.]+)")
LEVEL = re.compile(r"M([-\d.]+) ([-\d.]+) L([-\d.]+) \2")
CONTAINERS = {"system", "measure", "staff", "layer", "chord", "beam", "tuplet", "section", "score"}
CURVES = {"slur", "tie", "phrase"}


class NotOnPage(Exception):
    pass


@dataclass
class Box:
    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    @property
    def cx(self) -> float:
        return self.x + self.width / 2

    @property
    def cy(self) -> float:
        return self.y + self.height / 2


@dataclass
class MeasureGeometry:
    id: str
    system: int
    staves: list[Box] = field(default_factory=list)
    lines: list[Box] = field(default_factory=list)
    numbered: dict[int, Box] = field(default_factory=dict)
    rooms: dict[int, Box] = field(default_factory=dict)

    @property
    def x0(self) -> float:
        return min(box.x for box in self.staves)

    @property
    def x1(self) -> float:
        return max(box.right for box in self.staves)


@dataclass
class System:
    index: int
    measures: list[MeasureGeometry] = field(default_factory=list)
    content: list[Box] = field(default_factory=list)
    words: list[Box] = field(default_factory=list)
    directions: list[Box] = field(default_factory=list)
    heads: list[Box] = field(default_factory=list)
    notes: list[Box] = field(default_factory=list)
    strokes: list[Box] = field(default_factory=list)

    @property
    def left(self) -> float:
        return self.measures[0].x0

    @property
    def right(self) -> float:
        return self.measures[-1].x1

    @property
    def staff_top(self) -> float:
        return min(box.y for measure in self.measures for box in measure.staves)

    @property
    def staff_bottom(self) -> float:
        return max(box.bottom for measure in self.measures for box in measure.staves)

    def top(self, x0: float | None = None, x1: float | None = None, content: list[Box] | None = None) -> float:
        return min(box.y for box in self._between(x0, x1, content=content))

    def bottom(self, x0: float | None = None, x1: float | None = None) -> float:
        return max(box.bottom for box in self._between(x0, x1, self.words))

    def _between(self, x0: float | None, x1: float | None, words: list[Box] | None = None, content: list[Box] | None = None) -> list[Box]:
        staves = [box for measure in self.measures for box in measure.staves]
        things = (self.content if content is None else content) + (words or [])
        if x0 is None or x1 is None:
            return things + staves
        return [box for box in things if box.right >= x0 and box.x <= x1] + staves


@dataclass
class Segment:

    system: System
    x0: float
    x1: float
    starts: bool
    ends: bool


def _bracket_label_size(label: str) -> float:
    return PHRASE_LETTER_SIZE if SECTION_LETTER.fullmatch(label) else LABEL_SIZE


def drawn_as_letter(mark: Phrase | Region | Callout) -> bool:
    return isinstance(mark, Phrase) and bool(SECTION_LETTER.fullmatch(mark.label))


def height_above(mark: Phrase | Region | Callout) -> float:
    if isinstance(mark, Callout):
        return MARK_GAP + 2 * CALLOUT_RADIUS + LABEL_PAD
    if drawn_as_letter(mark):
        return MARK_GAP + PHRASE_LETTER_SIZE * LETTER_BOX + LABEL_PAD
    return BRACKET_RISE + (MARK_GAP + _bracket_label_size(mark.label) * ASCENT if mark.label else 0)


@dataclass
class Levels:
    level: dict[int, int] = field(default_factory=dict)
    heights: dict[tuple[int, int], float] = field(default_factory=dict)
    covered: dict[int, list[str]] = field(default_factory=dict)

    def below(self, staff: int, level: int) -> float:
        return sum(self.heights[staff, lower] for lower in range(level))


def level_staff(mark: Phrase | Region | Callout, index: ScoreIndex) -> int:
    staff = getattr(mark, "staff", None) or 1
    return 1 if staff in index.lower_hands else staff


def _meet(a: Box, b: Box) -> bool:
    return b.x < a.x + a.width and b.x + b.width > a.x and b.y < a.y + a.height and b.y + b.height > a.y


def _with_pad(box: Box, pad: float = LABEL_PAD) -> Box:
    return Box(box.x - pad, box.y - pad, box.width + 2 * pad, box.height + 2 * pad)


def _covered(box: Box, things: list[Box]) -> float:
    left, top, right, bottom = box.x, box.y, box.right, box.bottom
    return sum((min(right, o.right) - max(left, o.x) + 1) * (min(bottom, o.bottom) - max(top, o.y) + 1)
               for o in things if o.x < right and o.y < bottom and o.x + o.width > left and o.y + o.height > top)


def _along(x0: float, y0: float, x1: float, y1: float, steps: int = 8) -> list[Box]:
    points = [(x0 + (x1 - x0) * step / steps, y0 + (y1 - y0) * step / steps) for step in range(steps + 1)]
    return [Box(min(xa, xb), min(ya, yb), abs(xb - xa), abs(yb - ya)) for (xa, ya), (xb, yb) in pairwise(points)]


@functools.lru_cache(maxsize=256)
def _steps_around(anchor_width: float, anchor_height: float, width: float, height: float, below: bool, left: int) -> list[tuple[float, float, float]]:
    steps = []
    for gap in range(90, FARTHEST_LABEL, SPOT_STEP):
        across, along = (anchor_width + width) / 2 + gap, (anchor_height + height) / 2 + gap
        for shift in range(0, math.ceil(across), SPOT_STEP):
            for under in (below, not below):
                steps += [(gap + SIDEWAYS * shift + OTHER_SIDE * (under != below), sign * shift, along if under else -along) for sign in (1, -1)]
        for shift in range(0, math.ceil(along), SPOT_STEP):
            for x, last in ((across, 0), (-across, left)):
                steps += [(gap + SIDEWAYS * shift + last, x, sign * shift) for sign in (1, -1)]
    return sorted(steps, key=lambda step: step[0])


def _first_least(spots: list, *prices: Callable, at_least: Callable = lambda spot: 0):
    least, best = None, None
    for spot in spots:
        if least is not None and not any(least[:-1]) and at_least(spot) >= least[-1]:
            break
        paid = []
        for price in prices:
            paid.append(price(spot))
            if least is not None and paid > least[:len(paid)]:
                break
        else:
            if least is None or paid < least:
                least, best = paid, spot
    return best


def _bow_points(bow: tuple) -> list[tuple[float, float]]:
    (xa, ya), (xb, yb), (xc, yc), (xd, yd) = bow
    return [(a * xa + b * xb + c * xc + d * xd, a * ya + b * yb + c * yc + d * yd) for a, b, c, d in BOW_WEIGHTS]


@functools.lru_cache(maxsize=1024)
def _bow_boxes(bow: tuple) -> tuple[Box, ...]:
    return tuple(Box(min(xa, xb), min(ya, yb), abs(xb - xa), abs(yb - ya)) for (xa, ya), (xb, yb) in pairwise(_bow_points(bow)))


@functools.lru_cache(maxsize=1024)
def _bow_reach(bow: tuple) -> Box:
    boxes = _bow_boxes(bow)
    left, top = min(box.x for box in boxes), min(box.y for box in boxes)
    return Box(left, top, max(box.right for box in boxes) - left, max(box.bottom for box in boxes) - top)


@functools.lru_cache(maxsize=4096)
def _pieces_on(bow: tuple, other: tuple) -> int:
    reach = _bow_reach(other)
    return sum(any(_meet(piece, taken) for taken in _bow_boxes(other)) for piece in _bow_boxes(bow) if _meet(piece, reach))


def _from_bow(bow: tuple, label: Box) -> float:
    return min(PageLayout._gap(piece, label) for piece in _bow_boxes(bow))


class Move(NamedTuple):
    system_a: System | None
    a: Box | None
    start: Event
    system_b: System | None
    b: Box | None
    goal: Event | None

    @property
    def systems(self) -> list[System]:
        return [system for system in (self.system_a, self.system_b) if system]

    @property
    def here(self) -> Event:
        return self.start if self.system_a else self.goal


@dataclass
class Bow:
    price: float
    above: bool
    strokes: list[tuple[System, tuple]]
    system: System
    label: Box

    @functools.cached_property
    def apart(self) -> float:
        return _from_bow(next(stroke for system, stroke in self.strokes if system is self.system), self.label)


def move_in_words(start: Event, goal: Event) -> str:
    left, reached = (text.pretty_key(note.written.rstrip("-0123456789")) for note in (start, goal))
    if midi(start.pitch) == midi(goal.pitch):
        return f"{left} stays" if left == reached else f"{left} becomes {reached}"
    return f"{left} {'rises' if midi(goal.pitch) > midi(start.pitch) else 'falls'} to {reached}"


def _near(a: Box, b: Box) -> bool:
    return a.x < b.right + SIDE_CLEARANCE and b.x < a.right + SIDE_CLEARANCE and a.y < b.bottom + MARK_GAP and b.y < a.bottom + MARK_GAP


def wrapped(label: str, size: float, width: float) -> tuple[list[str], float]:
    lines: list[str] = []
    for word in label.split():
        if lines and text.width(f"{lines[-1]} {word}", size) <= width:
            lines[-1] = f"{lines[-1]} {word}"
        else:
            lines.append(word)
    widest = max((text.width(line, size) for line in lines), default=0.0)
    return lines, size * min(1.0, width / widest) if widest else size


def _begin(mark: Phrase | Region | Callout, index: ScoreIndex) -> tuple[int, Fraction]:
    place = mark.at if isinstance(mark, Callout) else mark.start
    measure = index.measure(place.measure)
    return measure.index, measure.offset_of(place.beat)


def _reach(mark: Phrase | Region | Callout, index: ScoreIndex) -> tuple[tuple, tuple, list[str]]:
    begin = _begin(mark, index)
    if isinstance(mark, Callout):
        measure, offset = index.measure(mark.at.measure), begin[1]
        return begin, (measure.index, offset + measure.beat_length), [measure.segment_at(offset).id]
    start = index.measure(mark.start.measure)
    if drawn_as_letter(mark):
        return begin, (start.index, start.length), [segment.id for segment in start.segments]
    end = index.measure(mark.end.measure)
    finish = (end.index, end.length if mark.end.beat is None else end.offset_of(mark.end.beat))
    return begin, finish, [segment.id for measure in index.measures for segment in measure.segments
                           if start.index <= segment.index <= end.last_index]


def with_moments(harmonies: list[Harmony], index: ScoreIndex) -> list[tuple[tuple[int, Fraction], Harmony]]:
    placed = [(index.measure(h.at.measure), h) for h in harmonies]
    return sorted((((measure.index, measure.offset_of(h.at.beat)), h) for measure, h in placed), key=lambda item: item[0])


def still_sounding(chords: list[tuple[tuple[int, Fraction], Harmony]], index: ScoreIndex, bar: str) -> tuple[Harmony, str] | None:
    measure, segment = index.locate_segment(bar)
    here = measure.index, segment.start
    before = [(moment, h) for moment, h in chords if moment < here]
    coming = next((moment for moment, _ in chords if moment >= here), None)
    if not before or coming is None:
        return None
    since, last = before[-1]
    until = min(coming, (measure.index, next((later.start for later in measure.segments if later.start > segment.start), math.inf)))
    key = next((h.key for _, h in reversed(before) if h.key), None)
    chord = sounding(key, last.label.split(" ")[0]) if key else None
    if chord is None:
        return None
    for bar_between in index.measures:
        heard = [event for event in bar_between.events if event.pitch and not event.grace and since <= (bar_between.index, event.onset) < until]
        if (heard or bar_between is measure) and 2 * sum(midi(event.pitch) % 12 in chord.tones for event in heard) <= len(heard):
            return None
    return last, key


SCORE_TEXTS = {"dir", "tempo", "reh", "dynam", "mNum"}


def levels_above(annotations: AnnotationList, index: ScoreIndex) -> Levels:
    levels = Levels()
    taken: dict[tuple[int, int], list[tuple[tuple, tuple, int]]] = {}
    for kind in (Callout, Region, Phrase):
        reached = [(mark, *_reach(mark, index)) for mark in annotations.annotations if isinstance(mark, kind)]
        for mark, begin, finish, segments in sorted(reached, key=lambda reach: reach[1]):
            staff = level_staff(mark, index)
            level = 0
            while any(begin < other_finish and other_begin < finish for other_begin, other_finish, _ in taken.get((staff, level), [])):
                level += 1
            taken.setdefault((staff, level), []).append((begin, finish, id(mark)))
            levels.level[id(mark)] = level
            levels.heights[staff, level] = max(levels.heights.get((staff, level), 0.0), height_above(mark))
            levels.covered[id(mark)] = segments
    return levels


def _apart(middles: list[float], widths: list[float], gap: float, left: float, right: float) -> list[float]:
    if not middles:
        return []
    steps = [0.0]
    for a, b in pairwise(widths):
        steps.append(steps[-1] + (a + b) / 2 + gap)
    blocks: list[list[float]] = []
    for middle, step in zip(middles, steps):
        blocks.append([middle - step])
        while len(blocks) > 1 and fmean(blocks[-2]) > fmean(blocks[-1]):
            blocks[-2:] = [blocks[-2] + blocks[-1]]
    first, last = left + widths[0] / 2, right - widths[-1] / 2 - steps[-1]
    places = [max(first, min(last, fmean(block))) for block in blocks for _ in block]
    return [place + step for place, step in zip(places, steps)]


def _beside(bracket: tuple, centre: float) -> float:
    return max(bracket[0] - centre, centre - bracket[1], 0.0)


def _function_words(row: list[tuple], left: float, right: float) -> tuple[float, list[float | None]]:
    def spread(named: list[int], size: int) -> dict[int, float]:
        middles = [(row[n][0] + row[n][1]) / 2 for n in named]
        return dict(zip(named, _apart(middles, [text.width(FUNCTION_NAMES.get(row[n][2], row[n][2]), size) for n in named], size * 0.4, left, right)))

    def beside(placed: dict[int, float]) -> dict[int, float]:
        return {n: away for n, centre in placed.items() if (away := max(row[n][0] - centre, centre - row[n][1])) > 0}

    everyone = list(range(len(row)))
    changes = [n for n in everyone if n == 0 or row[n][2] != row[n - 1][2]]
    for size, named in ((FUNCTION_SIZE, everyone), (LABEL_SIZE, everyone), (LABEL_SIZE, changes)):
        placed = spread(named, size)
        if not beside(placed):
            break
    while beside(placed):
        placed = min((spread([n for n in placed if n != left_out], size) for left_out in placed), key=lambda rest: sum(beside(rest).values()))
    return size, [placed.get(n) for n in everyone]


class PageLayout:
    def __init__(self, svg: str, index: ScoreIndex):
        self.index = index
        self.root = ET.fromstring(svg)
        self.canvas = next(g for g in self.root.iter(f"{S}g") if g.get("class") == "page-margin")
        self.boxes: dict[str, Box] = {}
        self.measures: dict[str, MeasureGeometry] = {}
        self.systems: list[System] = []
        self.harmony_labels: list[tuple[str, Box]] = []
        self.texts: list[tuple[str, Box]] = []
        self.chords: list[list[Box]] = []
        self.bows: dict[tuple[str, str], tuple[str, list[tuple[System, tuple]], Box]] = {}
        self.numerals: dict[tuple[int, float], tuple[int, float, float, float]] = {}
        self.numeral_seq: list[tuple] = []
        self.chord_places: list[tuple[int, float]] = []
        self._callout_x: dict[int, list[float]] = {}
        self.numeral_tops: dict[int, float] = {}
        self.under_staff: dict[int, list[Box]] = {}
        self._words: list[tuple[tuple[str, Box], System]] = []
        self.code_room: list[tuple[Event, str, int, int]] = []
        self.staff_marks: list[tuple[set[int], Box]] = []
        self.staff_of: dict[int, int] = {}
        self.stems: dict[str, str] = {}
        self.shown: set[tuple[str, str]] = set()
        self.style = "current"
        self.spanned_bars: set[int] = set()
        self._ground: dict[int, list[Box]] = {}
        self._engraved: dict[int, int] = {}
        self.level_marks: list[tuple[int, int, Box]] = []
        self.score_texts: dict[int, list[Box]] = {}
        self._bar_lines: list[tuple[ET.Element, ET.Element, float, float, float]] = []
        rooms = self._rooms()
        self._remove({"fing", "analysis-room"})
        for group in self.canvas.iter(f"{S}g"):
            if "system" in group.get("class", "").split() and "bounding-box" not in group.get("class", ""):
                system = System(len(self.systems))
                self._visit(group, system, None)
                if system.measures:
                    self.systems.append(system)
        for measure_id, room, top in rooms:
            measure = self.measures.get(measure_id)
            if measure and top:
                measure.rooms[1] = room
                continue
            below = [staff for staff, lines in (measure.numbered.items() if measure else []) if lines.y >= room.bottom - 1]
            if below:
                staff = min(below, key=lambda staff: measure.numbered[staff].y)
                measure.rooms[staff] = room
        self._strip_bounding_boxes()
        self._drop_foreign_boxes()
        self._engraved = {system.index: len(system.content) for system in self.systems}
        self.dividers = [box for group in self.canvas.iter(f"{S}g") if group.get("class") == "systemDivider" for box in self._beam_boxes(group, 1)]
        self.under = ET.Element(f"{S}g", {"class": "analysis-under"})
        self.over = ET.SubElement(self.canvas, f"{S}g", {"class": "analysis-over"})
        self.canvas.insert(0, self.under)
        self._last_measure = max(
            (measure for measure in index.measures if any(segment.id in self.measures for segment in measure.segments)),
            key=lambda measure: measure.index,
            default=None,
        )

    def _rooms(self) -> list[tuple[str, Box, bool]]:
        found = []
        for measure in self.canvas.iter(f"{S}g"):
            if "measure" not in measure.get("class", "").split():
                continue
            for group in measure.iter(f"{S}g"):
                classes = set(group.get("class", "").split())
                if {"tempo", "analysis-room"} <= classes and (boxes := [box for rect in group.iter(f"{S}rect") if (box := self._rect_box(rect))]):
                    top, bottom = min(box.y for box in boxes), max(box.bottom for box in boxes)
                    left, right = min(box.x for box in boxes), max(box.right for box in boxes)
                    found.append((measure.get("id"), Box(left, top, right - left, bottom - top), "top-room" in classes))
        return found

    def _visit(self, group: ET.Element, system: System, measure: MeasureGeometry | None, staff: int | None = None) -> None:
        classes = group.get("class", "").split()
        if "bounding-box" in classes:
            return
        if "staff" in classes and group.get("data-n", "").isdigit():
            staff = int(group.get("data-n"))
        drawn = len(system.content)
        box = self._own_box(group)
        if box and group.get("id"):
            self.boxes[group.get("id")] = box
        if box and SCORE_TEXTS & set(classes):
            self.score_texts.setdefault(system.index, []).append(box)
        if box and group.get("data-staff"):
            self.staff_marks.append(({int(n) for n in group.get("data-staff").split() if n.isdigit()}, box))
        strokes = self._beam_boxes(group) if measure else []
        if "note" in classes or "chord" in classes:
            stems = self._read_stem(group)
            strokes += stems
            system.notes.extend(stems)
        if box and "note" in classes:
            system.heads.append(box)
        if box and ("note" in classes or "accid" in classes):
            system.notes.append(box)
        if "ledgerLines" in classes:
            strokes += self._ledger_boxes(group)
        if CURVES & set(classes):
            strokes += self._curve_boxes(group) or ([box] if box else [])
        elif box and not CONTAINERS & set(classes):
            system.content.append(box)
        system.content.extend(strokes)
        system.strokes.extend(strokes)
        if "barLine" in classes:
            self._bar_lines += [(group, path, *map(float, piece.groups())) for path in group.findall(f"{S}path")
                                if (piece := UPRIGHT.fullmatch(path.get("d", "")))]
        if "measure" in classes:
            measure = MeasureGeometry(group.get("id"), system.index)
            system.measures.append(measure)
            self.measures[measure.id] = measure
        elif "staff" in classes and measure and box:
            measure.staves.append(box)
            ys = [float(y) for path in group.findall(f"{S}path") for y in re.findall(r"^M[-\d.]+ ([-\d.]+) L", path.get("d", ""))]
            lines = Box(box.x, min(ys), box.width, max(ys) - min(ys)) if ys else box
            measure.lines.append(lines)
            if group.get("data-n", "").isdigit():
                measure.numbered[int(group.get("data-n"))] = lines
        if staff is not None:
            self.staff_of.update((id(box), staff) for box in system.content[drawn:])
        for child in group:
            if child.tag == f"{S}g":
                self._visit(child, system, measure, staff)
            elif child.tag == f"{S}text":
                boxes = list(filter(None, (self._rect_box(rect) for rect in child.iter(f"{S}rect"))))
                system.content.extend(boxes) if boxes else system.words.extend(self._text_boxes(child))
                system.directions.extend(boxes)
            elif child.tag == f"{S}rect" and "syl" in classes and (line := self._rect_box(child)):
                system.words.append(line)

    def _read_stem(self, group: ET.Element) -> list[Box]:
        for child in group:
            if "stem" in child.get("class", "").split():
                path = child.find(f"{S}path")
                found = re.match(r"M([-\d.]+) ([-\d.]+) L[-\d.]+ ([-\d.]+)", path.get("d", "")) if path is not None else None
                if found:
                    x, start, end = (float(v) for v in found.groups())
                    direction = "up" if end < start else "down"
                    for note in [group, *group.iter(f"{S}g")]:
                        if "note" in note.get("class", "").split() and note.get("id"):
                            self.stems[note.get("id")] = direction
                    return [Box(x - 15, min(start, end), 30, abs(end - start))]
                return []
        return []

    @staticmethod
    def _text_boxes(element: ET.Element) -> list[Box]:
        boxes = []
        for span in element.iter(f"{S}tspan"):
            string, size = span.text or "", span.get("font-size", "")
            if not string.strip() or not size.endswith("px"):
                continue
            size = float(size[:-2])
            width = text.width(string, size)
            x, y = float(element.get("x", "0")), float(element.get("y", "0"))
            anchor = element.get("text-anchor", "start")
            x -= width if anchor == "end" else width / 2 if anchor == "middle" else 0
            boxes.append(Box(x, y - size * 0.8, width, size * 1.05))
        return boxes

    def bar_lines(self) -> list[tuple[float, float, float]]:
        return [(x, top, bottom) for _, _, x, top, bottom in self._bar_lines]

    def _own_box(self, group: ET.Element) -> Box | None:
        for child in group:
            if child.tag == f"{S}g" and "bounding-box" in child.get("class", ""):
                rect = child.find(f"{S}rect")
                return self._rect_box(rect) if rect is not None else None
        return None

    @staticmethod
    def _curve_boxes(group: ET.Element, steps: int = 10) -> list[Box]:
        boxes: list[Box] = []
        for path in group.iter(f"{S}path"):
            tokens = re.findall(r"[MC]|-?\d+(?:\.\d+)?", path.get("d", ""))
            numbers: list[float] = []
            start = None
            command = None
            for token in tokens + ["M"]:
                if token in ("M", "C"):
                    command, numbers = token, []
                    continue
                numbers.append(float(token))
                if command == "M" and len(numbers) == 2:
                    start = (numbers[0], numbers[1])
                elif command == "C" and len(numbers) == 6 and start:
                    (x0, y0), (x1, y1, x2, y2, x3, y3) = start, numbers
                    points = []
                    for step in range(steps + 1):
                        t = step / steps
                        a, b, c, d = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t**2 * (1 - t), t**3
                        points.append((a * x0 + b * x1 + c * x2 + d * x3, a * y0 + b * y1 + c * y2 + d * y3))
                    for (xa, ya), (xb, yb) in zip(points, points[1:]):
                        boxes.append(Box(min(xa, xb), min(ya, yb), abs(xb - xa), abs(yb - ya)))
                    start, numbers = (x3, y3), []
        return boxes

    @staticmethod
    def _beam_boxes(group: ET.Element, steps: int = 8) -> list[Box]:
        boxes = []
        for polygon in group.findall(f"{S}polygon"):
            corners = [tuple(map(float, point.split(","))) for point in polygon.get("points").split()]
            left, right = min(x for x, _ in corners), max(x for x, _ in corners)
            edges = [(x, crossings(corners, x)) for x in (left + (right - left) * step / steps for step in range(steps + 1))]
            boxes += [Box(xa, min(a + b), xb - xa, max(a + b) - min(a + b)) for (xa, a), (xb, b) in pairwise(edges) if a and b]
        return boxes

    @staticmethod
    def _ledger_boxes(group: ET.Element) -> list[Box]:
        lines = [LEVEL.fullmatch(path.get("d", "")) for path in group.findall(f"{S}path")]
        return [Box(x0, y, x1 - x0, 0) for x0, y, x1 in (map(float, line.groups()) for line in lines if line)]

    @staticmethod
    def _rect_box(rect: ET.Element) -> Box | None:
        box = Box(*(float(rect.get(name, "0")) for name in ("x", "y", "width", "height")))
        return box if box.width > 0 or box.height > 0 else None

    def _strip_bounding_boxes(self) -> None:
        for parent in self.root.iter():
            for child in list(parent):
                if "bounding-box" in child.get("class", ""):
                    parent.remove(child)

    def _remove(self, css_classes: set[str]) -> None:
        for parent in self.canvas.iter():
            for child in list(parent):
                if not css_classes.isdisjoint(child.get("class", "").split()):
                    parent.remove(child)

    def _drop_foreign_boxes(self) -> None:
        for system in self.systems:
            upper = lower = None
            if system.index > 0:
                upper = (self.systems[system.index - 1].staff_bottom + system.staff_top) / 2
            if system.index + 1 < len(self.systems):
                lower = (system.staff_bottom + self.systems[system.index + 1].staff_top) / 2
            system.content = [
                box
                for box in system.content
                if (upper is None or box.bottom > upper) and (lower is None or box.y < lower)
            ]

    def _is_free(self, system: System, box: Box) -> bool:
        return not self._overlap(system, box)

    @staticmethod
    def _overlap(system: System, box: Box) -> float:
        return _covered(box, system.content + system.words + [line for measure in system.measures for line in measure.lines])

    @staticmethod
    def _reserve(system: System, box: Box, pad: float = LABEL_PAD) -> None:
        system.content.append(_with_pad(box, pad))

    def _reserve_line(self, system: System, x0: float, y0: float, x1: float, y1: float, steps: int = 8) -> None:
        for box in _along(x0, y0, x1, y1, steps):
            self._reserve(system, box, pad=30)

    def _best_spot(self, system: System, anchor: Box, first: list, below: bool, width: float, height: float, limit: float | None = None,
                   leader: Callable[[Box], tuple | None] | None = None, passed: Sequence[float] = ()) -> tuple[float, float]:

        def padded(spot: tuple[float, float, float]) -> Box:
            _, cx, cy = spot
            return Box(cx - width / 2 - LABEL_PAD, cy - height / 2 - LABEL_PAD, width + 2 * LABEL_PAD, height + 2 * LABEL_PAD)

        steps = _steps_around(anchor.width, anchor.height, width, height, below, LEFT_SIDE_WITH_A_LINE if leader else OTHER_SIDE)
        spots = [(0.0, *spot) for spot in first] + [(away, anchor.cx + dx, anchor.cy + dy) for away, dx, dy in steps]
        farthest = system.right + LABEL_PAD - width / 2
        spots = [spot for spot in spots if spot[1] <= farthest] or spots
        if limit is not None:
            lowest = limit - LABEL_PAD - height / 2
            spots = [spot for spot in spots if spot[2] <= lowest] or spots
        left, right = min(x for _, x, _ in spots) - width / 2 - LABEL_PAD, max(x for _, x, _ in spots) + width / 2 + LABEL_PAD
        things = [box for box in system.content + system.words if box.x < right and box.x + box.width > left]
        lines = [line for measure in system.measures for line in measure.lines if line.x < right and line.x + line.width > left]
        strokes = {id(stroke) for stroke in system.strokes}

        def level(boxes: list[Box], cy: float) -> list[Box]:
            top, bottom = cy - height / 2 - LABEL_PAD, cy + height / 2 + LABEL_PAD
            return [box for box in boxes if box.y < bottom and box.y + box.height > top]

        things_at, lines_at = (functools.cache(functools.partial(level, boxes)) for boxes in (things, lines))

        @functools.cache
        def beyond() -> list[Box]:
            return [box for box in things if id(box) not in strokes and not _meet(box, Box(anchor.cx, anchor.cy, 1, 1))]

        def away_with_its_line(spot: tuple[float, float, float]) -> float:
            away, cx, cy = spot
            line = leader and leader(Box(cx - width / 2, cy - height / 2, width, height))
            if not line:
                return away
            pieces, (start, end) = _along(*line), sorted((line[0], line[2]))
            return away + LINE_PAST * sum(start < x < end for x in passed) + LINE_THROUGH * sum(any(_meet(sign, piece) for piece in pieces) for sign in beyond())

        _, cx, cy = _first_least(spots, lambda spot: _covered(padded(spot), things_at(spot[2])), lambda spot: _covered(padded(spot), lines_at(spot[2])),
                                 away_with_its_line, at_least=lambda spot: spot[0])
        return cx, cy

    def _place_label(self, system: System, anchor: Box, width: float, height: float, below: bool = False,
                     limit: float | None = None, leader: Callable[[Box], tuple | None] | None = None, passed: Sequence[float] = ()) -> tuple[float, float]:
        ends = [anchor.bottom + gap + height / 2 if below else anchor.y - gap - height / 2 for gap in (90, 200)]
        first = [(anchor.cx, end) for end in ends] + [(anchor.x - 90 - width / 2, anchor.cy), (anchor.right + 90 + width / 2, anchor.cy)]
        return self._best_spot(system, anchor, first, below, width, height, limit, leader, passed)

    def x_at(self, measure_number: int, offset: Fraction) -> tuple[System, float]:
        measure = self.index.measure(measure_number)
        segment = measure.segment_at(offset)
        geometry = self.measures.get(segment.id)
        if geometry is None:
            raise NotOnPage
        points: dict[Fraction, float] = {}
        end = Fraction(0)
        for event in measure.events:
            box = self.boxes.get(event.id)
            if box is None or event.grace or event.segment != segment.id:
                continue
            points[event.onset] = min(points.get(event.onset, box.x), box.x)
            end = max(end, event.onset + event.duration)
        system = self.systems[geometry.system]
        if not points:
            return system, geometry.x0
        onsets = sorted(points)
        if offset <= onsets[0]:
            return system, points[onsets[0]]
        ladder = [(onset, points[onset]) for onset in onsets] + [(max(end, onsets[-1] + TOLERANCE), geometry.x1)]
        for (onset_a, x_a), (onset_b, x_b) in zip(ladder, ladder[1:]):
            if abs(offset - onset_a) <= TOLERANCE:
                return system, x_a
            if offset < onset_b:
                return system, x_a + (x_b - x_a) * float((offset - onset_a) / (onset_b - onset_a))
        return system, geometry.x1

    def x_of(self, position) -> tuple[System, float]:
        measure = self.index.measure(position.measure)
        if not any(segment.id in self.measures for segment in measure.segments):
            raise NotOnPage
        return self.x_at(position.measure, measure.offset_of(position.beat))

    def note_box(self, ref) -> tuple[System, Box, Event]:
        event = self.index.find_note(ref.measure, ref.beat, ref.staff, ref.pitch)
        if not event.printed or event.id not in self.boxes or event.segment not in self.measures:
            raise NotOnPage
        return self.systems[self.measures[event.segment].system], self.boxes[event.id], event

    def _move(self, mark: VoiceLeading) -> Move:
        def end(ref) -> tuple[System | None, Box | None, Event | None]:
            event = self.index.find_note(ref.measure, ref.beat, ref.staff, ref.pitch) if ref else None
            if not event or event.printed and event.segment not in self.measures:
                return None, None, event
            return self.note_box(ref)

        move = Move(*end(mark.from_note), *end(mark.to_note))
        if not move.systems or not move.a and (mark.kind in ("ring", "bracket") or mark.label == "R") or not move.b and mark.kind == "bracket":
            raise NotOnPage
        return move

    def _content_left(self, system: System) -> float:
        measure, segment = self.index.locate_segment(system.measures[0].id)
        return self.x_at(measure.number, segment.start)[1] - 90

    def segments(self, start, end, gap: float = 70) -> list[Segment]:
        try:
            first_system, x0 = self.x_of(start)
            starts = True
        except NotOnPage:
            if self._last_measure is None or self.index.measure(start.measure).index > self._last_measure.index:
                raise
            first_system, x0, starts = self.systems[0], self._content_left(self.systems[0]), False
        try:
            if getattr(end, "beat", None) is None:
                geometry = self.measures.get(self.index.measure(end.measure).segments[-1].id)
                if geometry is None:
                    raise NotOnPage
                last_system, x1 = self.systems[geometry.system], geometry.x1 - gap
            else:
                last_system, x1 = self.x_of(end)
                x1 -= gap
                if x1 - self._content_left(last_system) < 250 and (last_system.index > first_system.index or not starts):
                    if last_system.index == 0:
                        return []
                    last_system = self.systems[last_system.index - 1]
                    x1 = last_system.right - gap
            ends = True
        except NotOnPage:
            if self.index.measure(end.measure).last_index < self.index.locate_segment(self.systems[0].measures[0].id)[1].index:
                raise
            last_system, ends = self.systems[-1], self._stops_with_the_page(end)
            x1 = last_system.right - (gap if ends else 0)
        pieces = []
        for system in self.systems[first_system.index : last_system.index + 1]:
            is_first, is_last = system is first_system, system is last_system
            pieces.append(
                Segment(
                    system,
                    x0 if is_first else self._content_left(system),
                    x1 if is_last else system.right,
                    starts and is_first,
                    ends and is_last,
                )
            )
        return [piece for piece in pieces if piece.x1 > piece.x0]

    def _stops_with_the_page(self, end) -> bool:
        measure = self.index.measure(end.measure)
        _, last_drawn = self.index.locate_segment(self.systems[-1].measures[-1].id)
        first_onset = min((event.onset for event in measure.events), default=0)
        return end.beat is not None and measure.segments[0].index == last_drawn.index + 1 and measure.offset_of(end.beat) <= first_onset

    def _add(self, tag: str, parent: ET.Element | None = None, **attributes) -> ET.Element:
        names = {key.replace("_", "-"): str(value) for key, value in attributes.items()}
        if "stroke" in names:
            names["style"] = f"stroke:{names['stroke']};" + names.get("style", "")
        return ET.SubElement(self.over if parent is None else parent, f"{S}{tag}", names)

    def _chord(self, chunks: list[text.Chunk], x: float, y: float, fill: str = INK) -> list[Box]:
        self.chords.append([self._text(x + chunk.dx, y + chunk.dy, chunk.text, chunk.size, bold=chunk.bold, fill=fill) for chunk in chunks])
        return self.chords[-1]

    def _text(self, x, y, string, size, *, bold=False, italic=False, fill=INK, anchor="start", halo=False) -> Box:
        total = text.width(string, size, bold)
        left = x - (total if anchor == "end" else total / 2 if anchor == "middle" else 0)
        for outline in ([True, False] if halo else [False]):
            cursor = left
            for run, family in text.runs(string):
                attributes = dict(
                    x=round(cursor),
                    y=round(y),
                    font_family=family,
                    font_size=f"{round(size)}px",
                    fill="#ffffff" if outline else fill,
                    font_weight="bold" if bold else "normal",
                    font_style="italic" if italic and family == text.MAIN else "normal",
                )
                if outline:
                    attributes.update(stroke="#ffffff", stroke_width=round(size * 0.3), stroke_linejoin="round")
                self._add("text", **attributes).text = run
                cursor += text.width(run, size, bold)
        box = Box(left, y - size * ASCENT, total, size)
        self.texts.append((string, box))
        self._open_bar_lines(box)
        return box

    def _open_bar_lines(self, label: Box) -> None:
        left, right, label_top, label_bottom = label.x - LABEL_PAD, label.right + LABEL_PAD, label.y, label.bottom
        for bar_line in list(self._bar_lines):
            group, path, x, top, bottom = bar_line
            if (not left < x < right or top >= label_bottom or bottom <= label_top
                    or any(lines.y - 1 <= top and bottom <= lines.bottom + 1 for measure in self.measures.values() for lines in measure.lines)):
                continue
            group.remove(path)
            self._bar_lines.remove(bar_line)
            for start, end in ((top, label.y - LABEL_PAD), (label.bottom + LABEL_PAD, bottom)):
                if end > start:
                    kept = ET.SubElement(group, path.tag, path.attrib | {"d": f"M{x:g} {round(start)} L{x:g} {round(end)}"})
                    self._bar_lines.append((group, kept, x, float(round(start)), float(round(end))))

    def draw(self, annotations: AnnotationList, view: str = "all", role: str | None = None) -> None:
        def shown(kind: str, cls: type) -> list:
            return [a for a in annotations.annotations if isinstance(a, cls) and annotations.visible(kind, a, view, role)]

        harmonies = sorted(shown("harmony", Harmony), key=lambda h: (self.index.measure(h.at.measure).index, h.at.beat))
        self.chord_places = [(h.at.measure, h.at.beat) for h in harmonies]
        self.style = annotations.style
        if annotations.style != "current":
            active = None
            keys = {}
            for harmony in sorted((a for a in annotations.annotations if isinstance(a, Harmony)),
                                  key=lambda h: (self.index.measure(h.at.measure).index, h.at.beat)):
                active = harmony.key or active
                keys[id(harmony)] = active
            harmonies = [h.model_copy(update={"key": keys[id(h)]}) for h in harmonies]
        banded = {id(h) for h in harmonies if annotations.visible("function", h, view, role)}
        self._draw_harmonies(harmonies, annotations.style, banded)
        for cadence in shown("cadence", Cadence):
            self._draw_cadence(cadence)
        self._draw_function_brackets()
        for alternative in shown("alternative", Alternative):
            self._draw_alternative(alternative)
        self._reserve_shafts(shown("voice_leading", VoiceLeading))
        self._draw_ncts(shown("nct", NonChordTone))
        self._draw_voice_marks(shown("voice_leading", VoiceLeading))
        self._ground = {system.index: list(system.content) for system in self.systems}
        in_order = lambda marks: sorted(marks, key=lambda mark: _begin(mark, self.index))
        for callout in in_order(shown("callout", Callout)):
            self._draw_callout(callout)
        for region in in_order(shown("region", Region)):
            self._draw_phrase(region, dashed=True)
        for phrase in in_order(shown("phrase", Phrase)):
            if drawn_as_letter(phrase):
                self._draw_section_letter(phrase)
            else:
                self._draw_phrase(phrase)

    def _draw_function_brackets(self) -> None:
        sequence = sorted([*self.numeral_seq, *self.repeated], key=lambda entry: entry[2:4])
        pieces: dict[int, list[tuple[float, float, str, bool, bool, bool]]] = {}
        position = 0
        while position < len(sequence):
            function = sequence[position][1]
            following = position + 1
            while following < len(sequence) and function and sequence[following][1] == function and sequence[following][-1] == sequence[position][-1]:
                following += 1
            if function:
                run = [entry[2:] for entry in sequence[position:following]]
                grey = {entry[2] for entry in sequence[position:following] if entry in self.repeated}
                after = sequence[following][2:] if following < len(sequence) else None
                spans = list(dict.fromkeys(entry[0] for entry in run))
                for number, system_index in enumerate(spans):
                    entries = [entry for entry in run if entry[0] == system_index]
                    x0 = entries[0][2]
                    if after and after[0] == system_index and entries[-1] is run[-1]:
                        x1 = after[2] - 60
                    else:
                        x1 = self.systems[system_index].right - 30
                    x1 = max(x1, entries[-1][3])
                    again = system_index in grey and len(entries) == 1
                    name = f"({FUNCTION_NAMES[function]})" if again else FUNCTION_NAMES[function]
                    named = name if not again or text.width(name, FUNCTION_SIZE) <= x1 - x0 else ""
                    pieces.setdefault(system_index, []).append((x0, x1, named, number > 0 or system_index in grey, number < len(spans) - 1, again))
                    self._span(self.systems[system_index], x0, x1)
            position = following
        for system_index, row in pieces.items():
            system = self.systems[system_index]
            hook = NUMERAL_SIZE * 0.2
            top = max(mark.bottom for mark in self.under_staff[system_index])
            y = top + hook
            size, centres = _function_words(row, system.left, system.right)
            for (x0, x1, name, continued, runs_on, again), centre in zip(row, centres):
                colour = REPEATED if again else INK
                start = f"M{round(x0)},{round(y)}" if continued else f"M{round(x0)},{round(y - hook)} L{round(x0)},{round(y)}"
                end = "" if runs_on else f" L{round(x1)},{round(y - hook)}"
                self._add("path", d=f"{start} L{round(x1)},{round(y)}{end}",
                          fill="none", stroke=colour, stroke_width=LINE, stroke_linejoin="round")
                system.content.append(Box(x0, y - hook, x1 - x0, hook))
                if name and centre is not None:
                    self.shown.add(("function", name.strip("()")))
                    system.content.append(self._text(centre, y + NUMERAL_SIZE * 0.2 + FUNCTION_SIZE * 0.68, name, size, fill=colour, anchor="middle"))

    def _bass_centre(self, position, x: float) -> float:
        measure = self.index.measure(position.measure)
        return self._bass_centre_at(measure, measure.offset_of(position.beat), x)

    def _bass_centre_at(self, measure: Measure, offset: Fraction, x: float) -> float:
        segment = measure.segment_at(offset).id
        bass = [e for e in measure.events
                if e.segment == segment and not e.grace and e.pitch and abs(e.onset - offset) <= TOLERANCE and e.id in self.boxes]
        if not bass:
            return x + 100
        lowest = max(bass, key=lambda e: (e.staff, self.boxes[e.id].y))
        return self.boxes[lowest.id].cx

    def _repeat_chord(self, system: System, harmony: Harmony, key: str, style: str, baseline: float, limit: float) -> Box | None:
        measure, segment = self.index.locate_segment(system.measures[0].id)
        chunks, total = notation.numeral(harmony.label, key, style, NUMERAL_SIZE)
        side = text.width("(", NUMERAL_SIZE)
        chunks = [text.Chunk("(", -side, 0, NUMERAL_SIZE), *chunks, text.Chunk(")", total, 0, NUMERAL_SIZE)]
        name = text.pretty_key(key) + ":"
        room = text.width(name, NUMERAL_SIZE) + 0.4 * NUMERAL_SIZE
        x = min(self._bass_centre_at(measure, segment.start, self._content_left(system) + 90) - text.root_centre(chunks[1:-1]), limit - total - side)
        if x - side < system.left:
            return None
        named = Box(x - side - room, baseline - NUMERAL_SIZE * ASCENT, room, NUMERAL_SIZE)
        if named.x >= system.left and not any(_meet(named, slashes) for slashes in self.dividers):
            self._text(named.x, baseline, name, NUMERAL_SIZE, fill=REPEATED)
        boxes = self._chord(chunks, x, baseline, REPEATED)
        self.harmony_labels.append((f"({harmony.label})", Box(x - side, min(box.y for box in boxes), total + 2 * side, NUMERAL_SIZE)))
        self.shown.add(("repeated", ""))
        return Box(x, baseline, total, max(chunk.dy for chunk in chunks) + NUMERAL_SIZE * 0.25)

    def _draw_harmonies(self, harmonies: list[Harmony], style: str = "current", banded: set[int] = frozenset()) -> None:
        by_system: dict[int, list[tuple[float, Harmony, str | None]]] = {}
        earlier: dict[tuple[int, float], list[tuple[Harmony, str | None]]] = {}
        self.numeral_seq = []
        key_at_start: dict[int, str] = {}
        key = None
        for harmony, following in zip_longest(harmonies, harmonies[1:]):
            key = harmony.key or key
            try:
                system, x = self.x_of(harmony.at)
            except NotOnPage:
                continue
            if following and following.at == harmony.at:
                earlier.setdefault((harmony.at.measure, harmony.at.beat), []).append((harmony, key))
                continue
            by_system.setdefault(system.index, []).append((self._bass_centre(harmony.at, x), harmony, key))
            key_at_start.setdefault(system.index, key)
        banded = set(banded)
        for system_index, labels in by_system.items():
            for position, (centre, harmony, key) in enumerate(labels):
                if style != "abrsm" and position and re.fullmatch(r"(?i)cad6/?4", labels[position - 1][1].label) and harmony.label in ("V", "V7") \
                        and key == labels[position - 1][2]:
                    joined = harmony.model_copy(update={"label": "~53" if harmony.label == "V" else "~73"})
                    if id(harmony) in banded:
                        banded.add(id(joined))
                    labels[position] = (centre, joined, key)
        gap = NUMERAL_SIZE * 0.3
        previous = None
        moments = with_moments(harmonies, self.index)
        repeated = {system.index: chord for system in self.systems if (chord := still_sounding(moments, self.index, system.measures[0].id))}
        self.repeated = []
        for system_index in sorted({*by_system, *repeated}):
            labels, again = by_system.get(system_index, []), repeated.get(system_index)
            system = self.systems[system_index]
            key_at_start.setdefault(system_index, previous)
            rise = NUMERAL_SIZE * 0.75
            for label, key in [(harmony.label, key) for _, harmony, key in labels] + ([(again[0].label, again[1])] if again else []):
                rise = max([rise] + [chunk.size * 0.75 - chunk.dy for chunk in notation.numeral(label, key, style, NUMERAL_SIZE)[0]])
            baseline = system.bottom() + 170 + rise
            cursors = [0.0]
            row_begins = len(self.texts)
            if labels and key_at_start[system_index] and key_at_start[system_index] != previous:
                label = text.pretty_key(key_at_start[system_index]) + ":"
                first_centre, first, first_key = labels[0]
                first_x = first_centre - text.root_centre(notation.numeral(first.label, first_key, style, NUMERAL_SIZE)[0])
                left = max(system.left + 80, first_x - 0.4 * NUMERAL_SIZE - text.width(label, NUMERAL_SIZE))
                box = self._text(left, baseline, label, NUMERAL_SIZE)
                self.harmony_labels.append((label, box))
                self.shown.add(("key", label))
                cursors[0] = box.right + 0.4 * NUMERAL_SIZE
            shown_key = key_at_start[system_index]
            marks = self.under_staff[system_index] = []
            deepest = 0.0
            for centre, harmony, key in labels:
                moment = (harmony.at.measure, harmony.at.beat)
                others = [(chord, own_key) for chord, own_key in earlier.get(moment, []) if (chord.label, own_key) != (harmony.label, key)]
                for row, (chord, own_key) in enumerate([(harmony, key), *reversed(others)]):
                    if row == len(cursors):
                        cursors.append(0.0)
                    y = baseline + row * ROW_STEP
                    chunks, total = notation.numeral(chord.label, own_key, style, NUMERAL_SIZE)
                    x, room = centre - text.root_centre(chunks), 0.0
                    if own_key and own_key != (key if row else shown_key):
                        name = text.pretty_key(own_key) + ":"
                        room = text.width(name, NUMERAL_SIZE) + gap
                        x = max(x, cursors[row] + room)
                        self.harmony_labels.append((own_key + ":", self._text(x - room, y, name, NUMERAL_SIZE)))
                    else:
                        x = max(x, cursors[row])
                    boxes = self._chord(chunks, x, y)
                    if boxes:
                        top = min(box.y for box in boxes)
                        bottom = max(box.bottom for box in boxes)
                        self.harmony_labels.append((chord.label, Box(x, top, total, bottom - top)))
                    low = max(0.0, max(chunk.dy for chunk in chunks))
                    deepest = max(deepest, row * ROW_STEP + low)
                    marks.append(Box(x - room, y, room + total, low + NUMERAL_SIZE * 0.25))
                    cursors[row] = x + total + gap
                    if not row:
                        entry = (system_index, x + text.root_centre(chunks), x, x + total)
                        self.numerals[moment] = entry
                        self.numeral_seq.append(((self.index.measure(harmony.at.measure).index, harmony.at.beat),
                                                 harmony.function if id(harmony) in banded else None, *entry, key))
                shown_key = key
            if again:
                limit = min([box.x - gap for _, box in self.texts[row_begins:]], default=system.right)
                if drawn := self._repeat_chord(system, *again, style, baseline, limit):
                    marks.append(drawn)
                    deepest = max(deepest, drawn.height - NUMERAL_SIZE * 0.25)
                    self.repeated.append((None, again[0].function if id(again[0]) in banded else None, system_index, drawn.x, drawn.x, drawn.right, again[1]))
            previous = shown_key
            self.numeral_tops[system_index] = baseline - rise
            system.content.append(Box(system.left, baseline - rise - NUMERAL_SIZE * 0.05, system.right - system.left,
                                      rise + NUMERAL_SIZE * 0.05 + max(NUMERAL_SIZE * 0.25, deepest + NUMERAL_SIZE * 0.1)))
            if style != "current":
                system.content.extend(box for _, box in self.harmony_labels if baseline - NUMERAL_SIZE < box.y < baseline + NUMERAL_SIZE)

    def _draw_cadence(self, cadence: Cadence) -> None:
        try:
            system, x = self.x_of(cadence.at)
        except NotOnPage:
            return
        label = text.with_signs(cadence.label)
        width = text.width(label, LABEL_SIZE) + 2 * NUMERAL_SIZE * 0.2
        height = LABEL_SIZE * 0.66 + 2 * NUMERAL_SIZE * 0.12
        moment = (self.index.measure(cadence.at.measure).index, cadence.at.beat)
        before = [item[2:] for item in self.numeral_seq if item[0][0] == moment[0] and item[0][1] <= moment[1] + 1e-6]
        entry = before[-1] if before else None
        centre = entry[1] if entry and entry[0] == system.index else self._bass_centre(cadence.at, x)
        left, right = centre - width / 2, centre + width / 2
        marks = self.under_staff.setdefault(system.index, [])
        above = [mark.bottom for mark in marks if mark.right > left and mark.x < right]
        top = max(above) + LABEL_PAD if above else system.bottom(left, right) + 90
        self._add("rect", x=round(left), y=round(top), width=round(width), height=round(height),
                  fill="#ffffff", stroke=INK, stroke_width=LINE)
        self._text(centre, top + height / 2 + LABEL_SIZE * 0.33, label, LABEL_SIZE, anchor="middle")
        self._reserve(system, Box(left, top, width, height), pad=30)
        self.shown.add(("cadence", cadence.label))
        marks.append(Box(left, top, width, height + 70))

    def _draw_ncts(self, ncts: list[NonChordTone]) -> None:
        groups: dict[tuple, list[tuple[System, Box, Event]]] = {}
        labels: dict[tuple, str] = {}
        for nct in ncts:
            try:
                system, box, event = self.note_box(nct.note)
            except NotOnPage:
                continue
            key = (event.segment, event.onset, event.staff, nct.label)
            groups.setdefault(key, []).append((system, box, event))
            labels[key] = nct.label
        for key, notes in groups.items():
            self._draw_nct(labels[key], *notes[0][::2], [box for _, box, _ in notes])

    def _draw_nct(self, string: str, system: System, event: Event, boxes: list[Box]) -> None:
        x0, y0 = min(box.x for box in boxes), min(box.y for box in boxes)
        x1, y1 = max(box.right for box in boxes), max(box.bottom for box in boxes)
        rx, ry = (x1 - x0) / 2 + 60, (y1 - y0) / 2 + 60
        circle = Box((x0 + x1) / 2 - rx, (y0 + y1) / 2 - ry, 2 * rx, 2 * ry)
        self._add("ellipse", cx=round(circle.cx), cy=round(circle.cy), rx=round(rx), ry=round(ry),
                  fill="none", stroke=INK, stroke_width=LINE)
        string = NCT_NAMES.get(string.strip().upper(), string)
        self.shown.add(("nct", string))
        width, height = text.width(string, LABEL_SIZE), LABEL_SIZE

        others = [head for head in system.heads if head not in boxes and self._gap(head, circle) < FARTHEST_LABEL]

        def leader(label: Box) -> tuple[float, float, float, float] | None:
            over = label.x < circle.right and label.right > circle.x
            level = label.y < circle.bottom and label.bottom > circle.y
            gap_y = max(circle.y - label.bottom, label.y - circle.bottom)
            gap_x = max(circle.x - label.right, label.x - circle.right)
            own = self._gap(label, circle)
            if ((over and gap_y <= 260) or (level and gap_x <= 260)) and all(self._gap(label, head) >= own for head in others):
                return None
            ex = min(max(circle.cx, label.x - 45), label.right + 45)
            ey = min(max(circle.cy, label.y - 45), label.bottom + 45)
            dx, dy = ex - circle.cx, ey - circle.cy
            t = 1 / math.hypot(dx / rx, dy / ry)
            return circle.cx + dx * t, circle.cy + dy * t, ex, ey

        chords = {(other.segment, other.onset): self.boxes[other.id].cx for measure in system.measures for other in self.index.locate_segment(measure.id)[0].events
                  if other.segment == measure.id and other.staff == event.staff and other.id in self.boxes and (other.segment, other.onset) != (event.segment, event.onset)}
        passed = [measure.x1 for measure in system.measures[:-1]] + list(chords.values())
        cx, cy = self._place_label(system, circle, width, height, below=event.staff > 1, leader=leader, passed=passed)
        label = Box(cx - width / 2, cy - height / 2, width, height)
        if line := leader(label):
            self._add("line", x1=round(line[0]), y1=round(line[1]), x2=round(line[2]), y2=round(line[3]),
                      stroke=INK, stroke_width=LINE - 8)
            self._reserve_line(system, *line)
        self._text(cx, label.bottom - LABEL_SIZE * 0.25, string, LABEL_SIZE, anchor="middle", halo=True)
        self._reserve(system, circle, pad=30)
        self._reserve(system, label)

    def _draw_voice_marks(self, marks: list[VoiceLeading]) -> None:
        unique: dict[tuple, tuple[VoiceLeading, list[str], Move]] = {}
        for mark in marks:
            try:
                move = self._move(mark)
            except (NotOnPage, PositionError):
                continue
            entry = unique.setdefault((mark.kind, move.start.id, move.goal and move.goal.id), (mark, [], move))
            label = "" if mark.kind == "arrow" and mark.label not in FAULT_ARROW_LABELS else text.with_signs(mark.label or "")
            if label and label not in entry[1]:
                entry[1].append(label)
        entries = sorted(unique.values(), key=lambda entry: entry[0].kind != "bracket")
        pairs: dict[tuple, list] = {}
        for entry in entries:
            mark, _, move = entry
            if mark.kind == "line":
                pairs.setdefault((move.start.segment, move.start.onset, move.goal.segment, move.goal.onset), []).append(entry)
        shared = {id(entry): group for group in pairs.values() if len(group) == 2 for entry in group}
        done: set[int] = set()
        rings: list[tuple[System, Box, list[str], Event]] = []
        for entry in entries:
            mark, labels, move = entry
            if id(entry) in done:
                continue
            system_a, a, event, *_ = move
            fault = mark.kind != "arrow" or any(label in FAULT_ARROW_LABELS for label in labels)
            words = [label for member in shared.get(id(entry), [entry]) for label in member[1]]
            self.shown.update([("fault" if fault else "arrow", label) for label in words] or [("fault" if fault else "arrow", "")])
            if mark.kind == "ring":
                ring = self._draw_ring(system_a, a)
                self.staff_of[id(system_a.content[-1])] = event.staff
                staff = self.measures[event.segment].numbered.get(event.staff)
                if staff and not staff.y <= ring.cy <= staff.bottom:
                    side = "above" if ring.cy < staff.y else "below"
                    zone = Box(ring.x, ring.y - LABEL_PAD, ring.width, LABEL_PAD) if side == "above" else Box(ring.x, ring.bottom, ring.width, LABEL_PAD)
                    if any(event.staff not in staves and o.x < zone.right and o.right > zone.x and o.y < zone.bottom and o.bottom > zone.y
                           for staves, o in self.staff_marks):
                        self.code_room.append((event, side, 1, 1))
                rings.append((system_a, ring, labels, event))
                continue
            if mark.kind == "bracket":
                self._draw_square_bracket(labels, system_a, a, move.b)
            elif mark.kind == "line" and id(entry) in shared:
                group = shared[id(entry)]
                done.update(id(member) for member in group)
                self._draw_parallel_pair(group)
            else:
                self._draw_voice_line(mark, labels, move)
        self._place_ring_codes(rings)

    def _place_ring_codes(self, rings: list[tuple[System, Box, list[str], Event]]) -> None:
        for system, ring, labels, event in rings:
            if not labels:
                continue
            word = " ".join(labels)
            width, height = text.width(word, LABEL_SIZE), LABEL_SIZE
            others = [other for other_system, other, _, _ in rings if other_system is system and other is not ring]
            unringed = [head for head in system.heads if abs(head.cx - ring.cx) < 1500 and abs(head.cy - ring.cy) < 1500
                        and not any(r.x <= head.cx <= r.right and r.y <= head.cy <= r.bottom for _, r, _, _ in rings)]
            slide = [0.0] + [sign * step for step in range(60, int(ring.height / 2 + height / 2), 60) for sign in (-1, 1)]
            bar = next(((m.x0, m.x1) for m in system.measures if m.x0 <= ring.cx <= m.x1), (ring.x, ring.right))
            staff = self.measures[event.segment].numbered.get(event.staff)
            nearer = "above" if staff and ring.cy < staff.cy else "below"

            def box_at(spot, pad):
                return Box(spot[0] - width / 2 - pad, spot[1] - height / 2 - pad, width + 2 * pad, height + 2 * pad)

            def own(spot, skip=lambda other: False):
                box = box_at(spot, 0)
                heads = [h for h in unringed if h.x < box.right and h.right > box.x] if abs(spot[0] - ring.cx) < 1 else unringed
                return bar[0] <= box.x and box.right <= bar[1] and all(
                    ratio(other) * self._gap(box, ring) < self._gap(box, other) for other in others + heads if not skip(other))

            def ratio(other):
                return 1 if abs(other.cy - ring.cy) < ring.height / 2 else 1.5

            def spots_at(pad):
                gap = pad + 35
                beside = [(ring.right + gap + width / 2, ring.cy + dy) for dy in slide] + [(ring.x - gap - width / 2, ring.cy + dy) for dy in slide]
                ends = (ring.y - gap - height / 2, ring.bottom + gap + height / 2)
                stack = []
                if staff:
                    column = [o for o in system.content if o.width > 40 and o.x < ring.right and o.right > ring.x
                              and (ring.y - 600 < o.bottom <= ring.y + 30 if nearer == "above" else ring.bottom - 30 <= o.y < ring.bottom + 600)]
                    if column:
                        stack = [(ring.cx, min(o.y for o in column) - pad - 1 - height / 2 if nearer == "above"
                                  else max(o.bottom for o in column) + pad + 1 + height / 2)]
                spots = list(beside)
                for side, y in zip(("above", "below"), ends):
                    spots += [(ring.cx, y)] + (stack if side == nearer else []) + [(ring.cx + shift, y) for shift in (width / 2, -width / 2)]
                if staff:
                    y = staff.y - pad - 1 - height / 2 if nearer == "above" else staff.bottom + pad + 1 + height / 2
                    spots += [(ring.cx, y)] + [(ring.right + gap + width / 2 + shift, y) for shift in (0, 120, 240)]
                    spots += [(ring.x - gap - width / 2 - shift, y) for shift in (0, 120, 240)]
                    sign = -1 if nearer == "above" else 1
                    start = min(ends[0], y) if nearer == "above" else max(ends[1], y)
                    lines = [b for b in self.measures[event.segment].lines if (b.bottom < staff.y if nearer == "above" else b.y > staff.bottom)]
                    stop = (max(b.bottom for b in lines) if nearer == "above" else min(b.y for b in lines)) if lines else start + sign * 1500
                    for step in range(60, int(min(abs(stop - start), FARTHEST_ON_A_PAGE)), 60):
                        cy = start + sign * step
                        if (cy - height / 2 - pad < stop) if nearer == "above" else (cy + height / 2 + pad > stop):
                            break
                        spots += [(ring.cx + shift, cy) for shift in (0, -width / 2, width / 2)]
                    spots += [(edge + sign * shift, y) for shift in (360, 480, 600) for sign, edge in ((1, ring.right + gap + width / 2), (-1, ring.x - gap - width / 2))]
                return spots

            def usable(spot, pad):
                return own(spot) and not self._touching(system, box_at(spot, pad))

            def off_staff(spot):
                return not self._on_staff(system, box_at(spot, 0))

            spot = next((s for s in spots_at(LABEL_PAD) if usable(s, LABEL_PAD) and off_staff(s)), None)
            if spot is None:
                if staff:
                    short, first = self._code_room(system, event, ring, staff, nearer, spots_at(LABEL_PAD), box_at, own, ratio, rings)
                    if short:
                        self.code_room.append((event, nearer, short, first))
                spot = next((s for pad in (LABEL_PAD / 2, 0) for s in spots_at(pad) if usable(s, pad) and off_staff(s)), None) \
                    or next((s for pad in (LABEL_PAD, LABEL_PAD / 2, 0) for s in spots_at(pad) if usable(s, pad)), None) \
                    or self._least_covering(system, spots_at(0), box_at, own)
            self._error_text(system, *spot, word, width, height)
            self.staff_of[id(system.content[-1])] = event.staff

    def _across(self, system: System, event: Event, staff: Box, side: str, staves: dict[int, int]):
        lines = [b for b in self.measures[event.segment].lines if (b.bottom < staff.y if side == "above" else b.y > staff.bottom)]
        if not lines:
            return None
        edge = max(b.bottom for b in lines) if side == "above" else min(b.y for b in lines)
        middle = (edge + staff.y) / 2 if side == "above" else (edge + staff.bottom) / 2

        def far(box):
            if id(box) in staves:
                return staves[id(box)] != event.staff
            return box.bottom < middle if side == "above" else box.y > middle

        return far, edge

    def _room_lines(self, system: System, staff: Box, side: str, far, edge: float, x0: float, x1: float, shortfall: float) -> tuple[int, int]:
        low, high = (edge, staff.y) if side == "above" else (staff.bottom, edge)
        column = [o for o in system.content if o.x < x1 and o.right > x0 and low <= o.cy <= high]
        if side == "above":
            free = min((o.y for o in column if not far(o)), default=staff.y) - max((o.bottom for o in column if far(o)), default=edge)
        else:
            free = min((o.y for o in column if far(o)), default=edge) - max((o.bottom for o in column if not far(o)), default=staff.bottom)
        shortfall, free = min(shortfall, FARTHEST_ON_A_PAGE), min(free, FARTHEST_ON_A_PAGE)
        return math.ceil(shortfall / ROOM_LINE), max(1, math.ceil((shortfall + free - ROOM_MARGIN) / ROOM_LINE))

    @staticmethod
    def _meets(a: Box, b: Box) -> bool:
        return b.x < a.right and b.right > a.x and b.y < a.bottom and b.bottom > a.y

    def _code_room(self, system: System, event: Event, ring: Box, staff: Box, nearer: str, spots: list, box_at, own, ratio,
                   rings: list) -> tuple[int, int]:
        across = self._across(system, event, staff, nearer, {**self.staff_of, **{id(r): e.staff for s, r, _, e in rings if s is system}})
        if across is None:
            return 1, 1
        far, edge = across
        near_things = [o for o in system.content if not far(o)] + (system.words if nearer == "below" else [])
        far_things = [o for o in system.content if far(o)] + (system.words if nearer == "above" else [])
        spot = next((c for c in spots if not self._on_staff(system, box_at(c, 0)) and own(c, skip=far)
                     and not any(self._meets(box_at(c, LABEL_PAD), o) for o in near_things)), None)
        if spot is None:
            return 0, 0
        box, bare = box_at(spot, LABEL_PAD), box_at(spot, 0)
        move = [(o.bottom - box.y if nearer == "above" else box.bottom - o.y) for o in far_things if self._meets(box, o)]
        mine = self._gap(bare, ring)
        for other in [r for s, r, _, _ in rings if s is system and r is not ring and far(r)] + [h for h in system.heads if far(h)]:
            need = ratio(other) * mine + 1
            if self._gap(bare, other) < need:
                dx = max(bare.x - other.right, other.x - bare.right, 0)
                if dx < need:
                    dy = max(bare.y - other.bottom, other.y - bare.bottom, 0)
                    move.append(math.sqrt(need * need - dx * dx) - dy)
        return self._room_lines(system, staff, nearer, far, edge, ring.x, ring.right, max(move, default=0))

    def _least_covering(self, system: System, spots: list, box_at, own) -> tuple[float, float]:
        def cost(spot):
            box = box_at(spot, 0)
            notes = sum(o.x < box.right and o.right > box.x and o.y < box.bottom and o.bottom > box.y for o in system.notes)
            return notes, not own(spot), self._touching(system, box), _covered(box, system.content + system.words)

        return min(spots, key=cost)

    def _shafts(self, move: Move) -> list[tuple[System, float, float, float, float]]:
        system_a, a, _, system_b, b, _ = move
        if system_a is system_b:
            return [(system_a, a.right + 50, a.cy, b.x - 50, b.cy)]
        leaving = [(system_a, a.right + 50, a.cy, system_a.right - 40, a.cy)] if a else []
        return leaving + ([(system_b, self._content_left(system_b) - 250, b.cy, b.x - 50, b.cy)] if b else [])

    def _bows(self, arrow: Move, dearer: float = 0) -> list[Bow]:
        system_a, a, _, system_b, b, _ = arrow
        width = text.width(move_in_words(arrow.start, arrow.goal), LABEL_SIZE)

        def end(system: System, note: Box, above: bool, head: float, sides: tuple[int, int]) -> tuple[float, tuple[float, float]]:
            others = [other for other in system.heads if other is not note]

            def nearest(x: float, y: float) -> bool:
                return all(self._gap(other, Box(x, y, 0, 0)) > self._gap(note, Box(x, y, 0, 0)) for other in others)

            def beside(side: int) -> tuple[float, float]:
                zone = Box(note.right if side > 0 else note.x - BOW_BESIDE, note.y, BOW_BESIDE, note.height)
                signs = [sign for sign in system.notes if sign is not note and sign not in others and _meet(sign, zone)]
                return max([note.right, *(sign.right for sign in signs)]) + BOW_GAP / 2 if side > 0 else min([note.x, *(sign.x for sign in signs)]) - BOW_GAP / 2, note.cy

            for gap in (BOW_GAP, BOW_GAP / 2, BOW_GAP / 4):
                y = note.y - gap if above else note.bottom + gap
                way = Box(note.cx - 40, y - head if above else y, 80, head)
                if nearest(note.cx, y) and not any(_meet(other, way) for other in others):
                    return 0, (note.cx, y)
            return 3, next((point for point in map(beside, sides) if nearest(*point)), beside(sides[0]))

        ends = {above: (a and end(system_a, a, above, 0, (1, -1)), b and end(system_b, b, above, BOW_HEAD, (-1, 1))) for above in (True, False)}

        def drawn(above: bool, rise: float) -> list[tuple[System, tuple]]:
            sign = -1 if above else 1
            start, goal = (reached and reached[1] for reached in ends[above])
            if system_a is system_b:
                level = (min if above else max)(start[1], goal[1]) + sign * rise
                lean = (goal[0] - start[0]) * 0.2
                return [(system_a, (start, (start[0] + lean, level), (goal[0] - lean, level), goal))]
            halves = []
            if start:
                edge, high = system_a.right - 40, start[1] + sign * rise
                halves.append((system_a, (start, (start[0] + (edge - start[0]) * 0.2, high), (edge - (edge - start[0]) * 0.4, high), (edge, high))))
            if goal:
                left, low = self._content_left(system_b) - 250, goal[1] + sign * rise
                halves.append((system_b, ((left, low), (left + (goal[0] - left) * 0.4, low), (goal[0] - (goal[0] - left) * 0.2, low), goal)))
            return halves

        strokes = {id(stroke) for system in arrow.systems for stroke in system.strokes}

        def near(things: list[Box], boxes: list[Box]) -> list[Box]:
            left, top = min(box.x for box in boxes), min(box.y for box in boxes)
            reach = Box(left, top, max(box.right for box in boxes) - left, max(box.bottom for box in boxes) - top)
            return [thing for thing in things if _meet(thing, reach)]

        def weight(thing: Box) -> int:
            return 1 if id(thing) in strokes else 4

        def hits(things: list[Box], boxes: list[Box]) -> int:
            return sum(weight(thing) for thing in near(things, boxes) if any(_meet(thing, box) for box in boxes))

        def beside_the_bow(system: System) -> list[Box]:
            across = [x for above in (True, False) for drawn_in, bow in drawn(above, 0) if drawn_in is system for x, _ in bow]
            left, right = min(across) - 2 * width, max(across) + 2 * width
            return [thing for thing in system.content + system.words if thing.x < right and thing.right > left]

        beside = {system.index: beside_the_bow(system) for system in arrow.systems}

        limits = {system.index: (self.systems[system.index - 1].bottom() if system.index else -math.inf, self.numeral_tops.get(system.index, math.inf))
                  for system in arrow.systems}

        def outside(system: System, boxes: list[Box]) -> int:
            top, bottom = limits[system.index]
            return 100 * (min(box.y for box in boxes) < top or max(box.bottom for box in boxes) > bottom)

        def labels(system: System, bow: tuple, above: bool) -> Iterator[tuple[float, Box, Box]]:
            points = _bow_points(bow)
            edge = (min if above else max)(y for _, y in points)
            gap = BOW_LINE / 2 + LABEL_PAD + 5
            for lift, slide in itertools.product(range(4), range(-4, 5)):
                x = max(system.left, min((points[0][0] + points[-1][0]) / 2 + slide * width / 4, system.right - width / 2) - width / 2)
                off = gap + lift * LABEL_SIZE / 2
                y = edge - off - LABEL_SIZE if above else edge + off
                yield lift + abs(slide) / 4, (label := Box(x, y, width, LABEL_SIZE)), _with_pad(label)

        ways = []
        for rise, above in itertools.product(BOW_RISES, (True, False)):
            course = drawn(above, rise)
            price = sum(reached[0] for reached in ends[above] if reached) + rise / 500 + max(0, rise - abs(course[0][1][3][0] - course[0][1][0][0]) / 2) / 300
            for system, bow in course:
                boxes = _bow_boxes(bow)
                price += outside(system, boxes) + hits(beside[system.index], boxes)
            ways.append((price, above, course))
        least, found = math.inf, []
        for price, above, course in sorted(ways, key=lambda way: way[0]):
            for system, bow in course:
                if price > least + dearer:
                    break
                spots = list(labels(system, bow, above))
                things = near(beside[system.index], [room for _, _, room in spots])
                for away, label, room in spots:
                    if price + away <= least + dearer:
                        total = price + away + 5 * sum(weight(thing) for thing in things if _meet(thing, room)) + outside(system, [room]) + 12 * self._on_staff(system, label)
                        if total <= least + dearer:
                            least = min(least, total)
                            found.append(Bow(total, above, course, system, label))
        return sorted((bow for bow in found if bow.price <= least + dearer), key=lambda bow: bow.price)

    @staticmethod
    def _clash(one: Move, bow: Bow, other: Move, beside: Bow, most: float = math.inf) -> float:
        price = 4 * sum(_pieces_on(stroke, its) for system, stroke in bow.strokes for there, its in beside.strokes if system is there)
        if (one.start.segment, one.start.onset, one.start.staff) == (other.start.segment, other.start.onset, other.start.staff) and one.a and one.a.cy != other.a.cy:
            upper, lower = (bow, beside) if one.a.cy < other.a.cy else (beside, bow)
            price += BOW_CLASH * ((not upper.above) + lower.above)
        if price >= most:
            return price
        price += BOW_CLASH * (bow.system is beside.system and _meet(_with_pad(bow.label), beside.label))
        for mine, theirs in ((bow, beside), (beside, bow)):
            for stroke in (stroke for system, stroke in theirs.strokes if system is mine.system):
                if price >= most:
                    return price
                room, reach = _with_pad(mine.label), _bow_reach(stroke)
                inside = _meet(room, reach) and any(room.bottom > piece.y if theirs.above else room.y < piece.bottom
                                                    for piece in _bow_boxes(stroke) if piece.x < room.right and piece.right > room.x)
                price += BOW_CLASH * (inside or PageLayout._gap(reach, mine.label) < mine.apart and _from_bow(stroke, mine.label) < mine.apart)
        return price

    def _bows_together(self, arrows: list[Move]) -> list[Bow]:
        alone = [self._bows(arrow)[0] for arrow in arrows]
        chosen = list(alone)
        crossed = [{system.index for system in arrow.systems} for arrow in arrows]
        beside = [[other for other in range(len(arrows)) if other != one and crossed[one] & crossed[other]] for one in range(len(arrows))]
        moved, compared = True, 0
        while moved:
            moved = False
            for one, other in ((one, other) for one in range(len(arrows)) for other in beside[one] if one < other):
                if not self._clash(arrows[one], chosen[one], arrows[other], chosen[other]):
                    continue

                def among_the_rest(number: int, bow: Bow) -> float:
                    return bow.price + sum(self._clash(arrows[number], bow, arrows[rest], chosen[rest]) for rest in beside[number] if rest not in (one, other))

                least = among_the_rest(one, chosen[one]) + among_the_rest(other, chosen[other]) + self._clash(arrows[one], chosen[one], arrows[other], chosen[other])
                dearer = least - alone[one].price - alone[other].price
                mine, theirs = (sorted(((among_the_rest(number, bow), bow) for bow in self._bows(arrows[number], dearer)), key=lambda priced: priced[0]) for number in (one, other))
                compared += (len(mine) + len(theirs)) * len(beside[one])
                for price, bow in mine:
                    for its_price, its_bow in theirs:
                        if price + its_price >= least:
                            break
                        compared += 1
                        if compared > MOST_COMPARISONS:
                            return chosen
                        total = price + its_price + self._clash(arrows[one], bow, arrows[other], its_bow, least - price - its_price)
                        if total < least - BOW_GAIN:
                            least, chosen[one], chosen[other], moved = total, bow, its_bow, True
        return chosen

    def _reserve_shafts(self, marks: list[VoiceLeading]) -> None:
        arrows: dict[tuple[str, str], Move] = {}
        for mark in marks:
            if mark.kind not in ("line", "arrow") or mark.label == "R" or not mark.to_note:
                continue
            try:
                move = self._move(mark)
            except (NotOnPage, PositionError):
                continue
            if mark.kind == "arrow":
                arrows[move.start.id, move.goal.id] = move
                continue
            for shaft in self._shafts(move):
                self._reserve_line(*shaft)
        for (notes, arrow), bow in zip(arrows.items(), self._bows_together(list(arrows.values()))):
            self.bows[notes] = move_in_words(arrow.start, arrow.goal), bow.strokes, bow.label
            for system, stroke in bow.strokes:
                for piece in _bow_boxes(stroke):
                    self._reserve(system, piece, pad=30)
            self._reserve(bow.system, bow.label)
            self._ask_room_if_on_words(bow.system, bow.label, arrow.start if bow.system is arrow.system_a else arrow.goal)

    def _draw_parallel_pair(self, group: list) -> None:
        centres, system, labels, staves, events = [], None, [], [], []
        for _, own, move in group:
            staves.append(move.start.staff)
            events.append(move.here)
            shafts = self._shafts(move)
            for _, x0, y0, x1, y1 in shafts:
                self._line_or_arrow(x0, y0, x1, y1, head=False, colour=ERROR)
            system, x0, y0, x1, y1 = shafts[0]
            centres.append(((x0 + x1) / 2, (y0 + y1) / 2))
            labels += [label for label in own if label not in labels]
        if abs(staves[0] - staves[1]) > 1:
            x, y = max(centres, key=lambda centre: centre[1])
        else:
            x, y = sum(c[0] for c in centres) / 2, sum(c[1] for c in centres) / 2
        middle = Box(x - 20, y - 20, 40, 40)
        for label in labels:
            width = text.width(label, LABEL_SIZE)
            cx, cy = self._place_label(system, middle, width, LABEL_SIZE, below=True, limit=self._numeral_top(system))
            self._ask_room_if_on_words(system, self._error_text(system, cx, cy, label, width, LABEL_SIZE), events[0])

    def _ask_room_if_on_words(self, system: System, label: Box, event: Event) -> None:
        if not any(self._meets(label, word) for word in system.words + system.directions):
            return
        staves = sorted(self.measures[event.segment].numbered.items(), key=lambda item: item[1].y)
        above = [number for number, staff in staves if staff.bottom <= label.cy]
        staff, side = (above[-1], "below") if above else (staves[0][0], "above")
        lines = math.ceil((label.height + 2 * LABEL_PAD) / ROOM_LINE)
        self.code_room.append((replace(event, staff=staff), side, lines, lines))

    def _numeral_top(self, system: System) -> float | None:
        return self.numeral_tops.get(system.index)

    def _draw_voice_line(self, line: VoiceLeading, labels: list[str], move: Move) -> None:
        if "R" in labels:
            self._draw_unresolved(line, move.system_a, move.a)
            return
        if line.kind == "arrow":
            self._draw_bow(*self.bows[move.start.id, move.goal.id], arrives=move.b is not None)
            return
        shafts = self._shafts(move)
        for system, x0, y0, x1, y1 in shafts:
            self._line_or_arrow(x0, y0, x1, y1, head=False, colour=ERROR)
        for label in labels:
            width, height = text.width(label, LABEL_SIZE), LABEL_SIZE
            system, x0, y0, x1, y1 = shafts[0]
            middle = Box((x0 + x1) / 2 - 20, (y0 + y1) / 2 - 20, 40, 40)
            cx, cy = self._place_label(system, middle, width, height, below=True, limit=self._numeral_top(system))
            self._ask_room_if_on_words(system, self._error_text(system, cx, cy, label, width, height), move.here)

    def _draw_unresolved(self, mark: VoiceLeading, system: System, note: Box) -> None:
        up = mark.direction == "up"
        _, _, event = self.note_box(mark.from_note)
        stem = self.stems.get(event.id)
        sides = ["below", "above"] if stem == "up" else ["above", "below"]
        length, word = 420, text.width("R", LABEL_SIZE)
        pad = LABEL_PAD
        placements = []
        for distance in (110, 220):
            for side in sides:
                near = note.y - distance if side == "above" else note.bottom + distance
                top = near - length if side == "above" else near
                placements += [(note.cx, top, top + length, beside, True) for beside in (1, -1)]
        staff = next((box for measure in system.measures for box in measure.lines
                      if box.x <= note.cx <= box.right and box.y <= note.cy <= box.bottom), None)
        tail_room, head_room = LABEL_SIZE / 2 + LABEL_PAD + 1, pad + 1
        edges = [staff.bottom if sides[0] == "below" else staff.y] if staff else []
        marks = [box for _, box in self.staff_marks if box.x < note.cx + 100 + pad and box.right > note.cx - 100 - pad
                 and (note.bottom < box.y < note.bottom + 1200 if sides[0] == "below" else note.y - 1200 < box.bottom < note.y)]
        if marks:
            edges.append(max(box.bottom for box in marks) if sides[0] == "below" else min(box.y for box in marks))
        if staff:
            reach = 175 + word + 2 * pad
            hanging = [o for o in system.content if self.staff_of.get(id(o)) == event.staff and abs(o.cx - note.cx) < reach
                       and (o.y < staff.bottom < o.bottom if sides[0] == "below" else o.y < staff.y < o.bottom)]
            if hanging:
                edges.append(max(o.bottom for o in hanging) if sides[0] == "below" else min(o.y for o in hanging))
        outside = len(placements)
        for edge in edges:
            for shaft in (length, 300):
                if sides[0] == "below":
                    top = edge + (head_room if up else tail_room)
                else:
                    top = edge - (tail_room if up else head_room) - shaft
                placements += [(note.cx, top, top + shaft, beside, True) for beside in (1, -1)]
        for shaft in (length, 300):
            top = note.y - 110 - shaft if sides[0] == "above" else note.bottom + 110
            placements += [(note.cx, top, top + shaft, beside, False) for beside in (1, -1)]
        for gap in (110, 60):
            for arrow_side in ((-1, 1) if stem == "up" else (1, -1)):
                x = note.right + gap + 75 if arrow_side == 1 else note.x - gap - 75
                top = note.cy - length / 2
                placements += [(x, top, top + length, beside, False) for beside in (arrow_side, -arrow_side)]
        candidates = []
        stacked = range(outside, outside + 4 * len(edges))
        for along, number, (x, top, bottom, beside, off_staff) in [(a, n, p) for a in (0, 0.5) for n, p in enumerate(placements)]:
            tail, head = (bottom, top) if up else (top, bottom)
            code_x = x + beside * (75 + word / 2 + LABEL_PAD)
            ahead = 450
            arrow = Box(x - 100 - pad, top - pad, 200 + 2 * pad, bottom - top + 2 * pad)
            strip = Box(x - 100 - pad, top - ahead if up else bottom, 200 + 2 * pad, ahead)
            code_y = tail + (head - tail) * along
            code = Box(code_x - word / 2 - LABEL_PAD, code_y - LABEL_SIZE / 2 - LABEL_PAD, word + 2 * LABEL_PAD, LABEL_SIZE + 2 * LABEL_PAD)
            things = system.content + system.words + ([box for measure in system.measures for box in measure.lines] if off_staff else [])
            hits = sum((o.x < mark_box.right and o.right > mark_box.x and o.y < mark_box.bottom and o.bottom > mark_box.y)
                       for o in things for mark_box in (arrow, code, strip))
            area = sum(_covered(mark_box, system.content + system.words) for mark_box in (arrow, code))
            candidates.append((hits * 1e9 + area, arrow, x, code_x, code_y, tail, head, (arrow, code, strip), along == 0 and number in stacked))
        cost, arrow, x, code_x, code_y, tail, head, _, best = next((c for c in candidates if c[0] == 0), None) or min(candidates, key=lambda c: c[0])
        if staff and not best:
            self._arrow_room(system, event, staff, sides[0], note, [c for c in candidates if c[-1]])
        self._line_or_arrow(x, tail, x, head, head=True, colour=ERROR)
        self._reserve(system, Box(x - 100, min(tail, head), 200, abs(head - tail)), pad=30)
        self._error_text(system, code_x, code_y, "R", word, LABEL_SIZE)

    def _arrow_room(self, system: System, event: Event, staff: Box, side: str, note: Box, outside: list) -> None:
        across = self._across(system, event, staff, side, self.staff_of)
        if across is None or not outside:
            return
        far, edge = across
        things = [(o, far(o)) for o in system.content] + [(o, side == "above") for o in system.words]
        boxes = next((c[7] for c in outside if not any(self._meets(box, o) for box in c[7] for o, away in things if not away)), None)
        if boxes is None:
            return
        move = [(o.bottom - box.y if side == "above" else box.bottom - o.y) for box in boxes for o, away in things if away and self._meets(box, o)]
        if move:
            self.code_room.append((event, side, *self._room_lines(system, staff, side, far, edge, note.x, note.right, max(move))))

    def _line_or_arrow(self, x0: float, y0: float, x1: float, y1: float, head: bool, colour: str = ERROR) -> None:
        length = max(((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5, 1)
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        size, half = (190, 75) if head else (0, 0)
        bx, by = x1 - ux * size, y1 - uy * size
        self._add("line", x1=round(x0), y1=round(y0), x2=round(bx), y2=round(by),
                  stroke=colour, stroke_width=45, stroke_linecap="round")
        if head:
            points = [(x1, y1), (bx - uy * half, by + ux * half), (bx + uy * half, by - ux * half)]
            self._add("polygon", points=" ".join(f"{round(px)},{round(py)}" for px, py in points), fill=colour)

    def _draw_bow(self, words: str, bows: list[tuple[System, tuple]], label: Box, arrives: bool) -> None:
        for number, (_, bow) in enumerate(bows):
            self._stroke_bow(bow, head=arrives and number == len(bows) - 1)
        self._text(label.cx, label.cy + LABEL_SIZE * 0.34, words, LABEL_SIZE, fill=ARROW, anchor="middle", halo=True)

    def _stroke_bow(self, bow: tuple, head: bool) -> None:
        start, lift, land, goal = bow
        end = goal
        if head:
            length = math.dist(land, goal)
            ux, uy = (goal[0] - land[0]) / length, (goal[1] - land[1]) / length
            end = goal[0] - ux * BOW_HEAD, goal[1] - uy * BOW_HEAD
            corners = [goal, (end[0] - uy * 70, end[1] + ux * 70), (end[0] + uy * 70, end[1] - ux * 70)]
            self._add("polygon", points=" ".join(f"{round(x)},{round(y)}" for x, y in corners), fill=ARROW)
        path = " ".join(f"{round(x)},{round(y)}" for x, y in (lift, land, end))
        self._add("path", d=f"M{round(start[0])},{round(start[1])} C{path}", fill="none", stroke=ARROW, stroke_width=BOW_LINE, stroke_linecap="round")

    def _error_text(self, system: System, cx: float, cy: float, string: str, width: float, height: float) -> Box:
        box = self._text(cx, cy + LABEL_SIZE * 0.34, string, LABEL_SIZE, fill=ERROR, anchor="middle", halo=True)
        self._reserve(system, box)
        return box

    def _label_beside(self, system: System, anchor: Box, string: str, width: float, height: float) -> None:
        near = [d for d, other in self._words if other is system and d[0] == string and abs(d[1].cy - anchor.cy) < 700
                and d[1].x - width < anchor.right and d[1].right + width > anchor.x]
        if near:
            return
        gap = 90
        sides = [(anchor.right + gap + width / 2, anchor.cy), (anchor.x - gap - width / 2, anchor.cy),
                 (anchor.cx, anchor.y - gap - height / 2), (anchor.cx, anchor.bottom + gap + height / 2)]
        sides += [(cx, cy + dy) for cx, cy in sides[:2] for dy in (-height, height)]
        cx, cy = self._best_spot(system, anchor, sides, False, width, height)
        self._words.append(((string, Box(cx - width / 2, cy - height / 2, width, height)), system))
        self._error_text(system, cx, cy, string, width, height)

    @staticmethod
    def _gap(a: Box, b: Box) -> float:
        return math.hypot(max(a.x - b.right, b.x - a.right, 0), max(a.y - b.bottom, b.y - a.bottom, 0))

    @staticmethod
    def _touching(system: System, box: Box) -> int:
        return sum(o.x < box.right and o.right > box.x and o.y < box.bottom and o.bottom > box.y for o in system.content + system.words)

    @staticmethod
    def _on_staff(system: System, box: Box) -> bool:
        return any(o.x < box.right and o.right > box.x and o.y < box.bottom and o.bottom > box.y
                   for measure in system.measures for o in measure.lines)

    def _draw_ring(self, system: System, note: Box) -> Box:
        rx, ry = max(180, note.width / 2 + 60), max(135, note.height / 2 + 45)
        ring = Box(note.cx - rx, note.cy - ry, 2 * rx, 2 * ry)
        self._add("ellipse", cx=round(note.cx), cy=round(note.cy), rx=round(rx), ry=round(ry),
                  fill="none", stroke=ERROR, stroke_width=30)
        self._reserve(system, ring, pad=30)
        return ring

    def _draw_square_bracket(self, labels: list[str], system: System, a: Box, b: Box) -> None:
        top, bottom = min(a.cy, b.cy), max(a.cy, b.cy)
        tick, base = 72, max(a.right, b.right) + 110
        stop = max(m.x1 for m in system.measures if m.x0 <= base <= m.x1 + 1) if any(m.x0 <= base <= m.x1 + 1 for m in system.measures) else base + 900

        def hits(box: Box) -> bool:
            return any(w.x < box.right and w.right > box.x and w.y < box.bottom and w.bottom > box.y for w in system.words)

        x = base
        for shift in range(0, 1200, 40):
            if base + shift + LABEL_PAD * 2 > stop:
                break
            if not hits(Box(base + shift - LABEL_PAD, top - LABEL_PAD, 2 * LABEL_PAD, bottom - top + 2 * LABEL_PAD)):
                x = base + shift
                break
        self._add("path", d=f"M{round(x - tick)},{round(top)} L{round(x)},{round(top)} L{round(x)},{round(bottom)} L{round(x - tick)},{round(bottom)}",
                  fill="none", stroke=ERROR, stroke_width=30, stroke_linejoin="round")
        self._reserve(system, Box(x - tick, top, tick, bottom - top), pad=30)
        for label in labels:
            self._label_beside(system, Box(x, top, 0, bottom - top), label, text.width(label, LABEL_SIZE), LABEL_SIZE)

    def _draw_callout(self, callout: Callout) -> None:
        try:
            system, x = self.x_of(callout.at)
        except NotOnPage:
            return
        radius = CALLOUT_RADIUS
        cx = x + 110
        taken = self._callout_x.setdefault(system.index, [])
        while any(abs(cx - other) < 2 * radius + 40 for other in taken):
            cx += 2 * radius + 60
        taken.append(cx)
        self.shown.add(("callout", str(callout.number)))
        base = self._base(system, level_staff(callout, self.index), cx - radius, cx + radius)
        cy = self._lowest_free(system, level_staff(callout, self.index), base, lambda cy: [Box(cx - radius, cy - radius, 2 * radius, 2 * radius)], base - MARK_GAP - radius)
        self._add("circle", cx=round(cx), cy=round(cy), r=radius, fill=INK)
        self._text(cx, cy + LABEL_SIZE * 0.34, str(callout.number), LABEL_SIZE, bold=True, fill="#ffffff", anchor="middle")
        self._reserve(system, Box(cx - radius, cy - radius, 2 * radius, 2 * radius))
        self.level_marks.append((id(callout), system.index, Box(cx - radius, cy - radius, 2 * radius, 2 * radius)))

    def alternative_end(self, alternative: Alternative) -> RangeEnd:
        end = alternative.end
        if end.beat is None:
            return end
        where = lambda measure, beat: (self.index.measure(measure).index, beat)
        after = [at for at in self.chord_places if where(*at) > where(end.measure, end.beat)]
        if not after:
            return RangeEnd(measure=end.measure)
        measure, beat = min(after, key=lambda at: where(*at))
        return RangeEnd(measure=measure, beat=beat)

    def _draw_alternative(self, alternative: Alternative) -> None:
        bracket = alternative.model_copy(update={"end": self.alternative_end(alternative), "label": ""})
        try:
            pieces = self.segments(bracket.start, bracket.end)
        except NotOnPage:
            return
        if not pieces:
            return
        key, rest = alternative.key_and_chords()
        lines = {piece.system.index: piece.system.bottom(piece.x0, piece.x1) + 230 for piece in pieces}
        rows = {piece.system.index: (piece, lines[piece.system.index] + 90 + LABEL_SIZE * 0.75) for piece in pieces}
        self._draw_phrase(bracket, below=True)
        tokens = rest.split()
        where = lambda measure, beat: (self.index.measure(measure).index, beat)
        last = where(alternative.end.measure, alternative.end.beat if alternative.end.beat is not None else math.inf)
        replaced = dict.fromkeys(at for at in self.chord_places if where(alternative.start.measure, alternative.start.beat) <= where(*at) <= last)
        chords = [self.numerals.get(at) for at in replaced]
        if len(chords) != len(tokens):
            if not pieces[0].starts:
                return
            piece, _ = rows[min(rows)]
            step = (piece.x1 - piece.x0) / (len(tokens) + 1)
            chords = [(piece.system.index, piece.x0 + step * (n + 1)) for n in range(len(tokens))]
        space = text.width(" ", LABEL_SIZE)
        for n, (token, chord) in enumerate(zip(tokens, chords)):
            if token == "-" or chord is None or chord[0] not in rows:
                continue
            system_index, centre = chord[0], chord[1]
            piece, y = rows[system_index]
            chunks, total = notation.numeral(token, None, "current", LABEL_SIZE)
            x = centre - text.root_centre(chunks)
            drawn = [*self._chord(chunks, x, y)]
            if key and n == 0:
                name = text.pretty_key(key) + ":"
                self.shown.add(("other key", key))
                start = min(p.x0 for p in pieces if p.system.index == system_index)
                drawn.append(self._text(start - space - text.width(name, LABEL_SIZE), lines[system_index] + LABEL_SIZE * 0.35, name, LABEL_SIZE))
            top, bottom = min(box.y for box in drawn), max(box.bottom for box in drawn)
            left, right = min(box.x for box in drawn), max(box.right for box in drawn)
            piece.system.content.append(Box(left, top, right - left, bottom - top))

    def _draw_section_letter(self, phrase: Phrase) -> None:
        try:
            pieces = self.segments(phrase.start, phrase.end)
        except NotOnPage:
            return
        for piece in pieces:
            if not piece.starts:
                continue
            self.shown.add(("letter", phrase.label))
            size = PHRASE_LETTER_SIZE
            height = PHRASE_LETTER_SIZE * LETTER_BOX
            width = max(height, text.width(phrase.label, size, True) + 2 * NUMERAL_SIZE * 0.2)
            left = max(piece.system.left, min(piece.x0, piece.system.right - width))
            base = self._base(piece.system, 1, left, left + width)
            top = self._lowest_free(piece.system, 1, base, lambda top: [Box(left - LINE / 2, top - LINE / 2, width + LINE, height + LINE)],
                                    base - MARK_GAP - height)
            self._add("rect", x=round(left), y=round(top), width=round(width), height=round(height), fill="#ffffff", stroke=INK, stroke_width=LINE)
            self._text(left + width / 2, top + height / 2 + size * 0.33, phrase.label, size, bold=True, anchor="middle")
            self._reserve(piece.system, Box(left, top, width, height))
            self.level_marks.append((id(phrase), piece.system.index, Box(left - LINE / 2, top - LINE / 2, width + LINE, height + LINE)))

    def _draw_phrase(self, phrase: Phrase | Region | Alternative, dashed: bool = False, below: bool = False) -> None:
        try:
            pieces = self.segments(phrase.start, phrase.end)
        except NotOnPage:
            return
        if not pieces:
            return
        self.shown.add((phrase.type, phrase.label))
        if isinstance(phrase, Region):
            for piece in pieces:
                self._span(piece.system, piece.x0, piece.x1)
        tick = -150 if below else 150
        staff = level_staff(phrase, self.index) if not below else 0
        string = text.with_signs(phrase.label)
        fitted = {id(piece): wrapped(string, _bracket_label_size(string), piece.system.right - piece.system.left) for piece in pieces}
        widest = {id(piece): max((text.width(line, size) for line in lines), default=0.0) for piece in pieces for lines, size in [fitted[id(piece)]]}
        wide = [piece for piece in pieces if piece.x1 - piece.x0 >= widest[id(piece)] + 2 * LABEL_PAD]
        labelled = wide or [max(pieces, key=lambda piece: piece.x1 - piece.x0)]

        def middles(piece: Segment) -> list[float]:
            half = widest[id(piece)] / 2
            middle = min(max((piece.x0 + piece.x1) / 2, piece.system.left + half), piece.system.right - half)
            slack = (piece.x1 - piece.x0) / 2 - half - LABEL_PAD
            return [middle] + [middle + sign * shift for shift in range(LABEL_SIZE, math.floor(slack) + 1, LABEL_SIZE) for sign in (-1, 1)]

        def label_at(piece: Segment, y: float, middle: float) -> list[tuple[str, float, float]]:
            lines, size = fitted[id(piece)]
            if below:
                return [(line, middle, y + MARK_GAP + size * ASCENT + number * size * LEADING) for number, line in enumerate(lines)]
            return [(line, middle, y - MARK_GAP - (len(lines) - 1 - number) * size * LEADING) for number, line in enumerate(lines)]

        def shape(piece: Segment, y: float, middle: float) -> list[Box]:
            boxes = [Box(piece.x0 - LINE / 2, min(y, y + tick) - LINE / 2, piece.x1 - piece.x0 + LINE, abs(tick) + LINE)]
            if piece in labelled:
                size = fitted[id(piece)][1]
                boxes += [Box(x - text.width(line, size) / 2, baseline - size * ASCENT, text.width(line, size), size) for line, x, baseline in label_at(piece, y, middle)]
            return boxes

        for piece in pieces:
            middle, *others = middles(piece)
            if below:
                y = piece.system.bottom(piece.x0, piece.x1) + 230
            else:
                base = self._base(piece.system, staff, piece.x0, piece.x1)
                y = self._lowest_free(piece.system, staff, base, lambda y: shape(piece, y, middle), base - BRACKET_RISE)
                if staff > 1:
                    things = piece.system.content + piece.system.words
                    lines = [line for measure in piece.system.measures for line in measure.lines]
                    middle = _first_least([middle, *others], *(lambda x, taken=taken: sum(_covered(box, taken) for box in shape(piece, y, x)[1:]) for taken in (things, lines)))
            path = f"M{round(piece.x0)},{round(y + tick) if piece.starts else round(y)} "
            path += f"L{round(piece.x0)},{round(y)} L{round(piece.x1)},{round(y)}"
            if piece.ends:
                path += f" L{round(piece.x1)},{round(y + tick)}"
            style = {"stroke_dasharray": "1 70", "stroke_linecap": "round"} if below else {"stroke_dasharray": "110 70"} if dashed else {}
            self._add("path", d=path, fill="none", stroke=INK, stroke_width=LINE * 2 if below else LINE, stroke_linejoin="round", **style)
            box = Box(piece.x0, min(y, y + tick), piece.x1 - piece.x0, abs(tick))
            if piece in labelled:
                labels = [self._text(x, baseline, line, fitted[id(piece)][1], anchor="middle") for line, x, baseline in label_at(piece, y, middle)]
                top, bottom = min([box.y] + [label.y for label in labels]), max([box.bottom] + [label.bottom for label in labels])
                box = Box(piece.x0, top, piece.x1 - piece.x0, bottom - top)
            piece.system.content.append(box)
            if not below:
                self.level_marks += [(id(phrase), piece.system.index, drawn) for drawn in shape(piece, y, middle)]

    def _span(self, system: System, x0: float, x1: float) -> None:
        self.spanned_bars |= {self.index.locate_segment(measure.id)[0].number for measure in system.measures
                              if measure.x1 > x0 and measure.x0 < x1}

    def _lowest_free(self, system: System, staff: int, base: float, shape: Callable[[float], list[Box]], y: float) -> float:
        obstacles = [box for _, number, box in self.level_marks if number == system.index]
        if staff == 1:
            obstacles += [box for box in self._ground.get(system.index, system.content) if box.y < base]
        while hits := [box.bottom + MARK_GAP - other.y for box in shape(y) for other in obstacles if _near(box, other)]:
            y -= math.ceil(min(hits))
        return y

    def _base(self, system: System, staff: int, x0: float, x1: float) -> float:
        content = self._ground.get(system.index, system.content)
        measures = [m for m in system.measures if m.x1 > x0 + MARK_GAP and m.x0 < x1 - MARK_GAP] or [m for m in system.measures if m.x1 > x0 and m.x0 < x1]
        rooms = [m.rooms[1].bottom for m in system.measures if 1 in m.rooms]
        if staff == 1 and rooms:
            return min(rooms)
        if not measures or any(staff not in m.numbered for m in measures):
            return system.top(x0, x1, content)
        line = min(m.numbered[staff].y for m in measures)
        higher = [box.bottom for m in measures for box in m.lines if box.bottom < m.numbered[staff].y]
        if not higher:
            return system.top(x0, x1, content)
        above = max(higher)
        middle = (above + line) / 2
        joins_staves = lambda box: box.y < above and box.bottom > line
        return min([line] + [b.y for b in content if b.right > x0 and b.x < x1 and b.cy > middle and b.y < line and not joins_staves(b)])

    def room_needs(self, usable: float) -> dict[str, float]:
        needs: dict[str, float] = {}
        for system in self.systems:
            roomed = [measure for measure in system.measures if 1 in measure.rooms]
            if not roomed:
                continue
            base = min(roomed, key=lambda measure: measure.rooms[1].bottom)
            tops = [box.y for _, number, box in self.level_marks if number == system.index]
            needs.update({measure.id: usable for measure in roomed if measure.rooms[1].height > usable})
            need = min(base.rooms[1].bottom - min(tops) + LABEL_PAD, usable) if tops else 0.0
            if need > base.rooms[1].height:
                needs[base.id] = need
        return needs

    def marks_above_room(self) -> bool:
        return any(box.y < min(measure.rooms[1].y for measure in self.systems[number].measures if 1 in measure.rooms)
                   for _, number, box in self.level_marks if any(1 in measure.rooms for measure in self.systems[number].measures))

    def top_staves(self) -> dict[str, int]:
        return {measure.id: min(staff for other in system.measures for staff in other.numbered)
                for system in self.systems for measure in system.measures if any(other.numbered for other in system.measures)}

    def lift(self, margin: float) -> None:
        x = re.search(r"translate\(([-\d.]+),", self.canvas.get("transform"))[1]
        self.canvas.set("transform", f"translate({x}, {margin - self.systems[0].top():g})")

    def to_svg(self) -> str:
        return ET.tostring(self.root, encoding="unicode")
