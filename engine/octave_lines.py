from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from bisect import bisect_left
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise, takewhile
from typing import NamedTuple

from engine.broken_marks import Sign, signs_of, timed
from engine.score import MEI, XML_ID
from engine.slurs import group_end

OCTAVES = {"8": 1, "15": 2, "22": 3}
DIRECTIONS = {"down": 1, "up": -1}
OVER, UNTIL, BESIDE = "octave-line-over-", "::", ":"
SIGN = re.compile(rf'<g (?:(id)="|class="octave id-){OVER}([^" ]+?){UNTIL}([^" ]+)')
LINE_START = re.compile(r'(<use [^>]*translate\()([-\d.]+)(.*?<path d="M)([-\d.]+)', re.S)
LINE_END = re.compile(r'(<path d="M[-\d.]+ [-\d.]+ L)([-\d.]+)([^>]*>\s*<polyline [^>]*points=")([^"]+)')

Moment = tuple[int, Fraction]


class NamedLine(NamedTuple):
    notes: tuple[tuple[str, Moment], ...]
    size: str
    octaves: int


@dataclass(eq=False)
class OctaveLine:
    sign: Sign
    start: Moment
    end: Moment
    sounding: list[tuple[Moment, ET.Element]]

    @property
    def notes(self) -> list[ET.Element]:
        return [note for _, note in self.sounding]

    @property
    def octaves(self) -> int:
        return OCTAVES.get(self.sign.element.get("size", "8"), 0) * DIRECTIONS.get(self.sign.element.get("type"), 0)

    def named(self) -> NamedLine:
        return NamedLine(tuple((note.get("id"), at) for at, note in self.sounding), self.sign.element.get("size", "8"), self.octaves)


def octave_lines(bars: list[ET.Element]) -> list[OctaveLine]:
    try:
        return _lines(bars)
    except ValueError:
        return []


def _lines(bars: list[ET.Element]) -> list[OctaveLine]:
    place = {bar: index for index, bar in enumerate(bars)}
    paired = [OctaveLine(start, (place[start.bar], start.at), (place[end.bar], end.at), []) for start, end in _paired(bars)[0]]
    lines = sorted((line for line in paired if line.octaves), key=lambda line: (line.sign.staff, line.start, line.end))
    if not lines:
        return []
    for line, following in pairwise(lines):
        if line.sign.staff == following.sign.staff:
            line.end = min(line.end, following.start)
    sounding = sorted((((place[bar], at), note) for bar, note, at, _ in timed(bars) if note.tag == "note" and note.find("pitch") is not None),
                      key=lambda found: (found[0], found[1].find("grace") is None))
    for line in lines:
        first, after = (bisect_left(sounding, moment, key=lambda found: found[0]) for moment in (line.start, line.end))
        line.sounding = ([(at, note) for at, note in sounding[first:after] if note.findtext("staff", "1") == line.sign.staff]
                         or _on_one_other_staff(line.sign, sounding[first:after], lines))
    return [line for line in lines if line.sounding]


def _on_one_other_staff(sign: Sign, under: list[tuple[Moment, ET.Element]], lines: list[OctaveLine]) -> list[tuple[Moment, ET.Element]]:
    after = list(sign.bar)[list(sign.bar).index(sign.direction):]
    written = set(takewhile(lambda element: element.tag != "backup", after))
    moments, staves = [at for at, note in under if note in written], {note.findtext("staff", "1") for _, note in under if note in written}
    sounding = [(at, note) for at, note in under if note.findtext("staff", "1") in staves and at <= moments[-1]]
    running = any(line.sign.staff in staves and line.start <= moments[-1] and moments[0] < line.end for line in lines)
    return sounding if len(staves) == 1 and written.issuperset(note for _, note in sounding) and not running else []


def drop_open_octave_lines(bars: list[ET.Element]) -> None:
    for sign in _paired(bars)[1]:
        sign.remove()


def _paired(bars: list[ET.Element]) -> tuple[list[tuple[Sign, Sign]], list[Sign]]:
    place = {bar: index for index, bar in enumerate(bars)}
    running: dict[tuple[str, str], Sign] = {}
    pairs, unended = [], []
    for sign in sorted(signs_of(bars, "octave-shift"), key=lambda sign: (place[sign.bar], sign.at, sign.starts)):
        before = running.pop((sign.staff, sign.number), None)
        if sign.starts:
            running[sign.staff, sign.number] = sign
            unended += [before] if before else []
        elif before:
            pairs.append((before, sign))
    return pairs, [*unended, *running.values()]


def take_octave_signs(bars: list[ET.Element]) -> bool:
    signs = [Sign(Fraction(0), False, bar, direction, shift) for bar in bars for direction in bar.findall("direction")
             for shift in direction.findall("direction-type/octave-shift")]
    for sign in signs:
        sign.remove()
    return bool(signs)


def place_octave_lines(mei: str, lines: list[NamedLine]) -> str:
    if not lines:
        return mei
    octaves = {name: line.octaves for line in lines for name, _ in line.notes}
    drawn = _drawn_notes(mei)

    def written(tag: re.Match) -> str:
        name = re.search(r'\bxml:id="([^"]+)"', tag[0])
        if not name or name[1] not in octaves:
            return tag[0]
        return re.sub(r'\boct="(\d+)"', lambda octave: f'oct="{int(octave[1]) - octaves[name[1]]}" oct.ges="{octave[1]}"', tag[0])

    signs: dict[str, str] = {}
    for line in lines:
        notes = [(drawn[name], at) for name, at in line.notes if name in drawn]
        if notes:
            (first, start), (last, end) = notes[0], notes[-1]
            opening, closing = (BESIDE.join(note.name for note, at in notes if at == moment) for moment in (start, end))
            signs[first.bar] = signs.get(first.bar, "") + (
                f'<octave xml:id="{OVER}{opening}{UNTIL}{closing}" staff="{first.staff}" startid="#{first.attack}" endid="#{last.name}" '
                f'dis="{line.size}" dis.place="{"above" if line.octaves > 0 else "below"}" />')
    mei = re.sub(r"<note\b[^>]*>", written, mei)
    return re.sub(r'<measure\b[^>]*\bxml:id="([^"]+)".*?(?=</measure>)', lambda bar: bar[0] + signs.get(bar[1], ""), mei, flags=re.S)


def reach_over_every_note(svg: str) -> str:
    signs = list(SIGN.finditer(svg))
    if not signs:
        return svg
    heads = {name: (float(left), float(left) + float(width)) for name, left, width in
             re.findall(r'<g id="bbox-([^"]+)" class="note bounding-box">\s*<rect x="([-\d.]+)" y="[^"]*" height="[^"]*" width="([-\d.]+)"', svg)}
    pieces, drawn = [], 0
    for sign in signs:
        opening, closing = ([heads[name] for name in names.split(BESIDE) if name in heads] for names in sign.group(2, 3))
        end = group_end(svg, sign.start())
        line = svg[sign.start():end]
        if closing:
            line = LINE_END.sub(lambda found: _ended(found, max(right for _, right in closing)), line, count=1)
        if opening and sign[1]:
            line = LINE_START.sub(lambda found: _begun(found, opening[0][0] - min(left for left, _ in opening)), line, count=1)
        pieces += [svg[drawn:sign.start()], line]
        drawn = end
    return "".join([*pieces, svg[drawn:]])


def _ended(line: re.Match, last_note: float) -> str:
    beyond = float(line[2]) - last_note
    return f"{line[1]}{last_note:g}{line[3]}" + re.sub(r"([-\d.]+),", lambda x: f"{float(x[1]) - beyond:g},", line[4])


def _begun(line: re.Match, before: float) -> str:
    return f"{line[1]}{float(line[2]) - before:g}{line[3]}{float(line[4]) - before:g}"


class DrawnNote(NamedTuple):
    bar: str
    name: str
    attack: str
    staff: str


def _drawn_notes(mei: str) -> dict[str, DrawnNote]:
    drawn: dict[str, DrawnNote] = {}
    for bar in ET.fromstring(mei).iter(f"{MEI}measure"):
        for staff in bar.iter(f"{MEI}staff"):
            for attack in (element for element in staff.iter() if element.tag in (f"{MEI}chord", f"{MEI}note")):
                for note in attack.iter(f"{MEI}note"):
                    name = note.get(XML_ID, "")
                    if "false" not in (note.get("visible"), note.get("head.visible"), attack.get("visible")):
                        drawn.setdefault(name, DrawnNote(bar.get(XML_ID, ""), name, attack.get(XML_ID, ""),
                                                         note.get("staff") or attack.get("staff") or staff.get("n", "1")))
    return drawn
