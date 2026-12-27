from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from itertools import accumulate
from math import lcm

STAFF = re.compile(r"<staff\b[^>]*>.*?</staff>", flags=re.S)
TREMOLOS = {"bTrem": Fraction(1), "fTrem": Fraction(1, 2)}
NOTICEABLE = Fraction(1, 32)
ROUNDED = NOTICEABLE / 8
SHORTEST = Fraction(1, 512)
QUARTER = "4"
LARGEST_THE_ENGRAVER_COUNTS = 2 ** 31


@dataclass
class Timed:
    element: ET.Element
    parent: ET.Element
    place: int
    written: Fraction
    drawn: Fraction
    in_file: Fraction

    @property
    def is_gap(self) -> bool:
        return self.element.tag == "space"

    def continues(self, first: Timed, last: Timed) -> bool:
        equal = (self.written, self.drawn) == (first.written, first.drawn) and abs(self.in_file - first.in_file) <= ROUNDED
        return self.parent is last.parent and self.place == last.place + 1 and self.is_gap == last.is_gap and (self.is_gap or equal)


def keep_time_with_the_file(mei: str) -> str:
    units = {staff: Fraction(1, int(unit)) for staff, unit in re.findall(r'<staffDef\b(?=[^>]*\bn="(\d+)")[^>]*\bppq="([1-9]\d*)"', mei)}

    def corrected(match: re.Match) -> str:
        unit = units.get(re.search(r'\bn="(\d+)"', match[0])[1])
        staff = ET.fromstring(match[0]) if unit else ()
        changed = [_correct(list(_timed(layer, Fraction(1), unit)), unit) for layer in staff if layer.tag == "layer"]
        return ET.tostring(staff, encoding="unicode") if any(changed) else match[0]

    return STAFF.sub(corrected, mei)


def _timed(parent: ET.Element, ratio: Fraction, unit: Fraction) -> Iterator[Timed]:
    for place, element in enumerate(parent):
        if element.tag == "beam":
            yield from _timed(element, ratio, unit)
        if element.tag == "tuplet":
            yield from _timed(element, Fraction(int(element.get("numbase", "1")), int(element.get("num", "1"))), unit)
        note = next(iter(element), element) if element.tag in TREMOLOS else element
        if note.tag in ("note", "chord", "rest", "space") and not note.get("grace") and note.get("dur", QUARTER).isdigit():
            written = Fraction(4, int(note.get("dur", QUARTER))) * (2 - Fraction(1, 2 ** int(note.get("dots", "0")))) * TREMOLOS.get(element.tag, 1)
            drawn, in_file = written * ratio, int(note.get("dur.ppq", "0")) * unit
            as_drawn = 0 <= drawn - in_file < unit or not note.get("dur.ppq") if note.tag == "space" else in_file <= 0
            yield Timed(element, parent, place, written, drawn, drawn if as_drawn else in_file)


def _correct(voice: list[Timed], unit: Fraction) -> bool:
    if len(voice) < 2 or all(abs(drift) <= max(unit, NOTICEABLE) for drift in accumulate(timed.drawn - timed.in_file for timed in voice)):
        return False
    runs = _runs(voice)
    grid = lcm(*(_note_length(run).denominator for run in runs if not run[0].is_gap))
    parts_nearest_the_grid = sorted([*range(1, 17), 32], key=lambda part: lcm(part, grid))
    late, begins, timed_runs = Fraction(0), [Fraction(0)], []
    for run in runs:
        first = run[0]
        drawn, in_file = (sum(lengths, Fraction(0)) for lengths in zip(*((timed.drawn, timed.in_file) for timed in run)))
        elements, written, lasts = [timed.element for timed in run], first.written, first.drawn
        if first.is_gap and drawn != in_file:
            elements, written = [ET.Element("space", {"dur": QUARTER, "dur.ppq": str(round(in_file / unit))})], Fraction(1)
            gap = max(in_file - late, Fraction(0))
            lasts = drawn = gap if gap.denominator in parts_nearest_the_grid else _simplest(gap, NOTICEABLE / 2, parts_nearest_the_grid)
        elif not first.is_gap:
            lasts = _note_length(run)
            drawn = lasts * len(run)
        late += drawn - in_file
        begins += [begins[-1] + lasts * number / 4 for number in range(1, len(elements) + 1)]
        if lasts != first.drawn or len(elements) < len(run):
            timed_runs.append((run, elements, lasts / written))
    if max(begin.numerator for begin in begins) * max(begin.denominator for begin in begins) >= LARGEST_THE_ENGRAVER_COUNTS:
        return False
    for run, elements, ratio in timed_runs:
        tuplet = ET.Element("tuplet", {"num": str(ratio.denominator), "numbase": str(ratio.numerator), "num.visible": "false", "bracket.visible": "false"})
        tuplet.extend(elements)
        parent = run[0].parent
        start = list(parent).index(run[0].element)
        parent[start:start + len(run)] = [tuplet] if ratio else []
    return True


def _note_length(run: list[Timed]) -> Fraction:
    in_file = sum((timed.in_file for timed in run), Fraction(0)) / len(run)
    allowed = min(in_file / 64, ROUNDED)
    return run[0].drawn if abs(run[0].drawn - in_file) <= allowed else _simplest(in_file, allowed, range(1, SHORTEST.denominator + 1))


def _runs(voice: list[Timed]) -> list[list[Timed]]:
    runs: list[list[Timed]] = []
    for timed in voice:
        if runs and timed.continues(runs[-1][0], runs[-1][-1]):
            runs[-1].append(timed)
        else:
            runs.append([timed])
    return runs


def _simplest(length: Fraction, allowed: Fraction, parts: Iterable[int]) -> Fraction:
    return next((near for part in parts if abs((near := Fraction(round(length * part), part)) - length) <= allowed), SHORTEST)
