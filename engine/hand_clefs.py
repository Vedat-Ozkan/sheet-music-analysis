from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from itertools import groupby, pairwise

from engine.broken_marks import number, timed
from engine.ledger import BOTTOM_LINE, LEDGER_LINES
from engine.score import LETTERS

CHANGE = 3.0
AWAY_FROM_HOME = 0.1


@dataclass(frozen=True)
class Reading:
    sign: str
    line: str
    octaves: int = 0

    def lines_beyond(self, height: int) -> int:
        above_bottom = height - BOTTOM_LINE[self.sign, self.line] - 7 * self.octaves
        room_above, room_below = LEDGER_LINES * (self.octaves >= 0), LEDGER_LINES * (self.octaves <= 0)
        return max((above_bottom - 8) // 2 - room_above, -above_bottom // 2 - room_below, 0)


TREBLE, BASS = Reading("G", "2"), Reading("F", "4")
READINGS = (TREBLE, BASS, Reading("G", "2", 1), Reading("F", "4", -1))


def give_each_hand_its_clefs(root: ET.Element) -> None:
    for part, home in zip(root.findall("part"), (TREBLE, BASS)):
        bars = part.findall("measure")
        chosen = _easiest(_sounding_together(bars), home)
        in_force = home
        for reading, run in groupby(zip(chosen, bars), key=lambda pair: pair[0]):
            under = [bar for _, bar in run]
            if (reading.sign, reading.line) != (in_force.sign, in_force.line):
                _write_clef(under[0], reading)
            if reading.octaves:
                _write_octave_line(under, reading.octaves)
            in_force = reading


def _height(pitch: ET.Element) -> int:
    return 7 * int(pitch.findtext("octave")) + LETTERS.index(pitch.findtext("step"))


def _sounding_together(bars: list[ET.Element]) -> list[list[tuple[float, set[int]]]]:
    notes = defaultdict(list)
    for bar, element, onset, divisions in timed(bars):
        if element.find("pitch") is not None and element.find("duration") is not None:
            notes[bar].append((onset, onset + number(element.findtext("duration")) / divisions, _height(element.find("pitch"))))
    return [[(float(until - time), {height for start, end, height in notes[bar] if start <= time < end})
             for time, until in pairwise(sorted({edge for start, end, _ in notes[bar] for edge in (start, end)}))] for bar in bars]


def _easiest(bars: list[list[tuple[float, set[int]]]], home: Reading) -> list[Reading]:
    paths: dict[Reading, tuple[float, list[Reading]]] = {reading: (0.0, []) for reading in READINGS}
    for bar in bars:
        before, paths = paths, {}
        for reading in READINGS:
            cost, path = min(((cost + CHANGE * (bool(path) and path[-1] != reading), path) for cost, path in before.values()), key=lambda found: found[0])
            beyond = [(length, max(map(reading.lines_beyond, heights), default=0)) for length, heights in bar]
            here = sum(length * lines for length, lines in beyond) + max((lines for _, lines in beyond), default=0) + AWAY_FROM_HOME * (reading != home)
            paths[reading] = cost + here, [*path, reading]
    return min(paths.values(), key=lambda found: found[0])[1]


def _write_clef(bar: ET.Element, reading: Reading) -> None:
    attributes = bar.find("attributes")
    if attributes is None:
        attributes = ET.Element("attributes")
        bar.insert(0, attributes)
    clef = attributes.find("clef")
    if clef is None:
        clef = ET.SubElement(attributes, "clef")
    clef.clear()
    ET.SubElement(clef, "sign").text = reading.sign
    ET.SubElement(clef, "line").text = reading.line


def _write_octave_line(bars: list[ET.Element], octaves: int) -> None:
    kind, place = ("down", "above") if octaves > 0 else ("up", "below")
    first_note = next(at for at, element in enumerate(bars[0]) if element.tag == "note")
    bars[0].insert(first_note, _octave_sign(kind, place))
    last_note = max(at for at, element in enumerate(bars[-1]) if element.tag == "note")
    bars[-1].insert(last_note + 1, _octave_sign("stop", place))


def _octave_sign(kind: str, place: str) -> ET.Element:
    direction = ET.Element("direction", placement=place)
    ET.SubElement(ET.SubElement(direction, "direction-type"), "octave-shift", type=kind, size="8", number="1")
    return direction
