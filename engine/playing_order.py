from __future__ import annotations

import copy
import re
import xml.etree.ElementTree as ET
from collections.abc import Collection
from dataclasses import dataclass, replace
from itertools import takewhile

from engine.score import MEI, XML_ID, Measure, ScoreIndex

JUMPS = {"dacapo", "dalsegno", "fine", "tocoda", "segno", "coda"}
A_JUMP = re.compile(r'<sound\b[^>]*\b(?:dacapo|dalsegno)="')
A_MOVEMENT_NUMBER = re.compile(r"[IVX]+\b")


@dataclass
class PlayedAgain:
    after: int
    first: int
    last: int


def movement_by_movement(text: str) -> tuple[str, list[PlayedAgain]]:
    root = ET.fromstring(text)
    parts = root.findall("part")
    if not parts:
        return text, []
    bars = parts[0].findall("measure")
    beginnings = _beginnings(bars)
    marks = [mark for mark in _marks(parts) if mark[0] < len(bars)]
    goes_on_after_a_jump = any(kind in ("dacapo", "dalsegno") and place < len(bars) - 1 for place, kind, _ in marks)
    unmarked = _unmarked_starts(bars, beginnings)
    if not (unmarked or goes_on_after_a_jump or len(beginnings) > 1 and A_JUMP.search(text)):
        return text, []
    for first in unmarked:
        opening = ET.Element("barline", {"location": "left"})
        ET.SubElement(opening, "repeat", {"direction": "forward"})
        bars[first].insert(0, opening)
    for sound in root.iter("sound"):
        for kind in JUMPS & set(sound.keys()):
            del sound.attrib[kind]
    return ET.tostring(root, encoding="unicode"), _played_again(marks, beginnings)


def _beginnings(bars: list[ET.Element]) -> dict[int, bool]:
    found, known = {0: True}, {}
    for place, bar in enumerate(bars):
        opening = list(takewhile(lambda element: element.tag not in ("note", "backup", "forward"), bar))
        headings = ["".join(words.itertext()).strip() for element in opening for words in element.iter("words")]
        stated = {kind: "".join(sign.itertext()).split() for element in opening for kind in ("key", "time")
                  if (sign := element.find(kind)) is not None}
        new = bool(stated) and (any(headings) or any(known.get(kind) != sign for kind, sign in stated.items()))
        known |= stated
        numbered = new and any(A_MOVEMENT_NUMBER.match(heading) for heading in headings)
        if place and (numbered or _closes_the_music(bars[place - 1])):
            found[place] = True
        elif place and new and _ends_a_repeat(bars[place - 1]) and bar.find("barline/ending[@type='start']") is None:
            found[place] = False
    return found


def _closes_the_music(bar: ET.Element) -> bool:
    return any(line.findtext("bar-style") == "light-heavy" and line.find("repeat") is None for line in bar.findall("barline"))


def _ends_a_repeat(bar: ET.Element) -> bool:
    return bar.find("barline/repeat[@direction='backward']") is not None or any(
        ending.get("type") != "start" for ending in bar.findall("barline/ending"))


def _unmarked_starts(bars: list[ET.Element], beginnings: Collection[int]) -> list[int]:
    unmarked, waiting = [], None
    for place, bar in enumerate(bars):
        if place and place in beginnings:
            waiting = place
        for sign in bar.findall("barline/repeat"):
            if sign.get("direction") == "backward" and waiting is not None:
                unmarked.append(waiting)
            waiting = None
    return unmarked


def _marks(parts: list[ET.Element]) -> list[tuple[int, str, str]]:
    return sorted({(place, kind, sound.get(kind)) for part in parts for place, bar in enumerate(part.findall("measure"))
                   for sound in bar.iter("sound") for kind in JUMPS & set(sound.keys())})


def _played_again(marks: list[tuple[int, str, str]], beginnings: dict[int, bool]) -> list[PlayedAgain]:
    found, earlier = [], -1
    for jump in sorted({place for place, kind, _ in marks if kind in ("dacapo", "dalsegno")}):
        movement = max(place for place, a_movement in beginnings.items() if place <= jump and a_movement)
        sign = _sign_of(jump, marks, movement)
        since = earlier + 1 if sign is None else sign
        ends = {kind: [place for place, other, _ in marks if other == kind and since <= place <= jump] for kind in ("fine", "tocoda")}
        marked_end = ends["fine"] or ends["tocoda"]
        last = max(marked_end or [jump])
        first = max(place for place, a_movement in beginnings.items() if place <= last and (a_movement or marked_end)) if sign is None else sign
        if not marked_end:
            last = min([place - 1 for place in beginnings if first < place <= jump], default=jump)
        found.append(PlayedAgain(jump, first, last))
        earlier = jump
    return found


def _sign_of(jump: int, marks: list[tuple[int, str, str]], movement: int) -> int | None:
    names = {name for place, kind, name in marks if place == jump and kind == "dalsegno"}
    signs = [(place, name) for place, kind, name in marks if names and kind == "segno" and place <= jump]
    return max([place for place, name in signs if name in names] or [place for place, _ in signs if place >= movement], default=None)


def bars_as_played(index: ScoreIndex, root: ET.Element, played_again: list[PlayedAgain]) -> list[Measure] | None:
    expansion = root.find(f".//{MEI}expansion")
    if expansion is None and not played_again:
        return None
    counted = _with_the_rests_they_count(index, {bar.get(XML_ID) for bar in root.iter(f"{MEI}measure")})
    written = [segment.id for measure in index.measures for segment in measure.segments]
    order = written if expansion is None else _repeated(root, expansion, counted)
    for again in played_again:
        after = written[again.after]
        if after in order:
            end = len(order) - order[::-1].index(after)
            first_endings = _first_endings(root)
            order = order[:end] + [bar for bar in written[again.first:again.last + 1] if bar not in first_endings] + order[end:]
    return _whole_and_half_bars(order, index)


def _with_the_rests_they_count(index: ScoreIndex, in_the_file: set[str]) -> dict[str, list[str]]:
    counted, opening = {}, ""
    for measure in index.measures:
        for segment in measure.segments:
            opening = segment.id if segment.id in in_the_file else opening
            counted.setdefault(opening, []).append(segment.id)
    return counted


def _repeated(root: ET.Element, expansion: ET.Element, counted: dict[str, list[str]]) -> list[str]:
    parts = {element.get(XML_ID): element for element in root.iter() if element.tag in (f"{MEI}section", f"{MEI}ending")}
    return [name for reference in expansion.get("plist", "").split() if (part := parts.get(reference.lstrip("#"))) is not None
            for bar in part.iter(f"{MEI}measure") for name in counted.get(bar.get(XML_ID), [])]


def _first_endings(root: ET.Element) -> set[str]:
    return {bar.get(XML_ID) for ending in root.iter(f"{MEI}ending") if (bars := ending.findall(f"{MEI}measure"))
            and bars[-1].get("right") in ("rptend", "rptboth") for bar in bars}


def _whole_and_half_bars(order: list[str], index: ScoreIndex) -> list[Measure]:
    place = {segment.id: (measure, number) for measure in index.measures for number, segment in enumerate(measure.segments)}
    runs: list[tuple[Measure, int, int]] = []
    for measure, number in map(place.__getitem__, order):
        if runs and runs[-1][0] is measure and runs[-1][2] == number - 1:
            runs[-1] = measure, runs[-1][1], number
        else:
            runs.append((measure, number, number))
    played, seen = [], set()
    for measure, first, last in runs:
        if (first, last) != (0, len(measure.segments) - 1):
            measure = _half(measure, first, last)
        elif id(measure) in seen:
            measure = copy.copy(measure)
        seen.add(id(measure))
        played.append(measure)
    return played


def _half(measure: Measure, first: int, last: int) -> Measure:
    held = measure.segments[first:last + 1]
    begin = held[0].start
    end = measure.segments[last + 1].start if last + 1 < len(measure.segments) else measure.sounding_length
    names = {segment.id for segment in held}
    return replace(measure, declared_length=end - begin, segments=[replace(segment, start=segment.start - begin) for segment in held],
                   events=[_moved(event, begin) for event in measure.events if event.segment in names],
                   marks=[_moved(mark, begin, "offset") for mark in measure.marks if begin <= mark.offset < end])


def _moved(item, by, moment: str = "onset"):
    moved = copy.copy(item)
    setattr(moved, moment, getattr(item, moment) - by)
    return moved
