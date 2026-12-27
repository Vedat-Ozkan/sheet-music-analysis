from __future__ import annotations

import copy
import xml.etree.ElementTree as ET
from dataclasses import dataclass

PLAIN = (None, "", "regular")


@dataclass(eq=False)
class Line:
    place: int
    barline: ET.Element

    @property
    def side(self) -> str:
        return self.barline.get("location", "right")

    @property
    def edge(self) -> int:
        return self.place + (self.side == "right")

    @property
    def sign(self) -> str | None:
        repeat, style = self.barline.find("repeat"), self.barline.findtext("bar-style")
        return repeat.get("direction") if repeat is not None else None if style in PLAIN else style


@dataclass(eq=False)
class Bracket:
    number: str
    start: Line
    stop: Line
    marks: tuple[ET.Element, ET.Element]

    @property
    def span(self) -> tuple[int, int, str]:
        return self.start.edge, self.stop.edge, self.number

    def meets(self, other: Bracket) -> bool:
        return self.start.edge < other.stop.edge and other.start.edge < self.stop.edge


def give_the_first_part_the_lines_of_the_score(root: ET.Element) -> bool:
    parts = [part.findall("measure") for part in root.findall("part")]
    lines = [_lines(bars) for bars in parts]
    if len(parts) < 2:
        return False
    shared = _lines_of_every_sounding_part(parts, lines)
    for line in shared:
        _write(parts[0], line.place, line.side, [mark for mark in line.barline if mark.tag in ("bar-style", "repeat")])
    ends = {line.edge for line in [*lines[0], *shared] if line.sign == "backward"}
    brackets = _brackets_no_part_contradicts(lines, ends, len(parts[0]))
    for bracket in brackets:
        for line, mark in zip((bracket.start, bracket.stop), bracket.marks):
            _write(parts[0], line.place, line.side, [mark])
    return bool(shared or brackets)


def give_every_part_the_lines_of(bars: list[ET.Element], first: int, last: int, root: ET.Element) -> None:
    lines = _lines(bars)
    brackets = [bracket for bracket in _brackets(lines) if bracket.start.edge <= last and bracket.stop.edge > first]
    for part in root.findall("part"):
        written = part.findall("measure")
        for line in (line for line in lines if first <= line.place <= last):
            _write(written, line.place - first, line.side, [mark for mark in line.barline if mark.tag in ("bar-style", "repeat")])
        for bracket in brackets:
            opening, closing = bracket.marks
            goes_on = ET.Element("ending", number=closing.get("number", ""), type="discontinue")
            _write(written, max(bracket.start.edge, first) - first, "left", [opening])
            _write(written, min(bracket.stop.edge - 1, last) - first, "right", [closing if bracket.stop.edge <= last + 1 else goes_on])


def _lines(bars: list[ET.Element]) -> list[Line]:
    return [Line(place, barline) for place, bar in enumerate(bars) for barline in bar.findall("barline") if barline.get("location") != "middle"]


def _lines_of_every_sounding_part(parts: list[list[ET.Element]], lines: list[list[Line]]) -> list[Line]:
    signs = [{(line.edge, line.sign) for line in part} for part in lines]
    drawn = {edge for edge, sign in signs[0] if sign}
    found: dict[tuple[int, str | None], Line] = {}
    for line in (line for part in lines[1:] for line in part if line.sign and line.place < len(parts[0]) and line.edge not in drawn):
        sounding = [number for number, bars in enumerate(parts) if line.place < len(bars) and bars[line.place].find("note/pitch") is not None]
        one_bar_off = {(line.edge - 1, line.sign), (line.edge + 1, line.sign)} & (signs[0] | found.keys())
        if sounding and not one_bar_off and all((line.edge, line.sign) in signs[number] for number in sounding):
            found.setdefault((line.edge, line.sign), line)
    return list(found.values())


def _brackets_no_part_contradicts(lines: list[list[Line]], ends: set[int], bars: int) -> list[Bracket]:
    drawn = [(line.edge, mark.get("type") == "start") for line in lines[0] for mark in line.barline.findall("ending")]
    later = [bracket for part in lines[1:] for bracket in _brackets(part) if bracket.stop.place < bars]
    found = {}
    for bracket in later:
        first, last, _ = bracket.span
        in_the_first_part = any(first <= edge < last if starts else first < edge <= last for edge, starts in drawn)
        at_a_repeat = first in ends or last in ends
        if at_a_repeat and not in_the_first_part and all(other.span == bracket.span for other in later if bracket.meets(other)):
            found.setdefault(bracket.span, bracket)
    return list(found.values())


def _brackets(lines: list[Line]) -> list[Bracket]:
    begun: dict[str, tuple[Line, ET.Element]] = {}
    found = []
    for line, mark in ((line, mark) for line in lines for mark in line.barline.findall("ending")):
        number = mark.get("number", "").strip() or next(reversed(begun), "")
        if mark.get("type") == "start":
            begun[number] = line, mark
        elif number in begun:
            start, opening = begun.pop(number)
            found.append(Bracket(number, start, line, (opening, mark)))
    return found


def _write(bars: list[ET.Element], place: int, side: str, marks: list[ET.Element]) -> None:
    bar = bars[place]
    barline = next((barline for barline in bar.findall("barline") if barline.get("location", "right") == side), None)
    if barline is None:
        barline = ET.Element("barline", location=side)
        bar.insert(0 if side == "left" else len(bar), barline)
    for written in [mark for mark in barline if mark.tag != "ending" and mark.tag in {mark.tag for mark in marks}]:
        barline.remove(written)
    barline.extend(copy.deepcopy(mark) for mark in marks)
