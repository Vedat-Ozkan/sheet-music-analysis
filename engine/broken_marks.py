from __future__ import annotations

import copy
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import count
from typing import Callable, Iterable

SHIFTED_STOPS = 3
NUMBER = re.compile(r"\s*[-+]?[\d.]{1,20}\s*")


def mend_marks(root: ET.Element) -> bool:
    repairs = _drop_tempo_markers, _return_hairpin_stops, _join_beams_across_staves, _complete_beams
    return any([_mend(repair, part.findall("measure")) for part in root.findall("part") for repair in repairs])


def _mend(repair: Callable[[list[ET.Element]], bool], bars: list[ET.Element]) -> bool:
    try:
        return repair(bars)
    except ValueError:
        return False


def number(text: str | None) -> Fraction:
    if text and not NUMBER.fullmatch(text):
        raise ValueError(f"not a number: {text[:20]}")
    return Fraction(text or 0)


def _drop_tempo_markers(bars: list[ET.Element]) -> bool:
    changed = False
    for bar in bars:
        for mark, following in zip(list(bar), [*list(bar)[1:], None]):
            if mark.tag != "direction" or _words(mark) not in ("T", "t") or {kind.tag for kind in mark.iterfind("direction-type/*")} != {"words"}:
                continue
            if mark.find("sound[@tempo]") is not None:
                for words in mark.iter("words"):
                    words.text = None
                changed = True
            elif (following is not None and following.tag == "direction" and not _words(following)
                  and following.find("sound[@tempo]") is not None and following.findtext("offset") == mark.findtext("offset")):
                bar.remove(mark)
                changed = True
    return changed


def _words(direction: ET.Element) -> str:
    return "".join(words.text or "" for words in direction.iter("words")).strip()


@dataclass(eq=False)
class Wedge:
    at: Fraction
    starts: bool
    bar: ET.Element
    direction: ET.Element
    element: ET.Element

    @property
    def number(self) -> str:
        return self.element.get("number", "1")

    @property
    def side(self) -> tuple[str, str]:
        return self.direction.findtext("staff", "1"), self.direction.get("placement", "below")

    def remove(self) -> None:
        for kind in self.direction.findall("direction-type"):
            if self.element in list(kind):
                kind.remove(self.element)
                if not len(kind):
                    self.direction.remove(kind)
        if self.direction.find("direction-type") is None:
            self.bar.remove(self.direction)


def _wedges(bars: list[ET.Element]) -> list[Wedge]:
    wedges, divisions, begins = [], Fraction(1), Fraction(0)
    for bar in bars:
        time = end = begins
        for element in bar:
            divisions = number(element.findtext("divisions")) or divisions
            if element.tag == "direction" and element.find("direction-type/wedge") is not None:
                at = time + number(element.findtext("offset")) / divisions
                wedges += [Wedge(at, wedge.get("type") != "stop", bar, element, wedge)
                           for wedge in element.iter("wedge") if wedge.get("type") != "continue"]
            time += advance(element) / divisions
            end = max(end, time)
        begins = end
    return sorted(wedges, key=lambda wedge: (wedge.at, wedge.starts))


def advance(element: ET.Element) -> Fraction:
    if element.tag not in ("note", "backup", "forward") or element.find("chord") is not None or element.find("grace") is not None:
        return Fraction(0)
    return number(element.findtext("duration")) * (-1 if element.tag == "backup" else 1)


@dataclass(eq=False)
class ShiftedStop:
    wedge: Wedge
    named: Wedge | None
    latest: Wedge


def _return_hairpin_stops(bars: list[ET.Element]) -> bool:
    started: list[Wedge] = []
    closing: dict[str, Wedge] = {}
    runs: list[list[ShiftedStop]] = [[]]
    for wedge in _wedges(bars):
        if wedge.starts:
            started.append(wedge)
            closing[wedge.number] = wedge
            continue
        named = closing.pop(wedge.number, None)
        if len(started) > 1 and named is started[-2] and (wedge if wedge.direction.get("placement") else named).side == started[-1].side:
            runs[-1].append(ShiftedStop(wedge, named, started[-1]))
        elif runs[-1]:
            runs[-1].append(ShiftedStop(wedge, named, started[-1]))
            runs.append([])
    shifted = [run for run in runs if len(run) > SHIFTED_STOPS]
    for run in shifted:
        for stop in run[:-1]:
            stop.wedge.element.set("number", stop.latest.number)
            stop.wedge.element.attrib.pop("spread", None)
        _stop_before(run[0].latest, run[0].named)
        if run[-1].named is run[-2].latest:
            run[-1].wedge.remove()
    return bool(shifted)


def _stop_before(start: Wedge, unstopped: Wedge) -> None:
    stop = ET.Element("direction", {name: value for name, value in start.direction.attrib.items() if name != "id"})
    ET.SubElement(ET.SubElement(stop, "direction-type"), "wedge", type="stop", number=unstopped.number)
    stop.extend(child for child in start.direction if child.tag in ("offset", "staff"))
    start.bar.insert(list(start.bar).index(start.direction), stop)


@dataclass(eq=False)
class Item:
    onset: Fraction
    length: Fraction
    note: ET.Element
    chord: list[ET.Element] = field(default_factory=list)

    @property
    def beam(self) -> str | None:
        return _level(self.note, 1)

    @property
    def hidden_rest(self) -> bool:
        return self.note.find("rest") is not None and self.note.get("print-object") == "no"

    @property
    def end(self) -> Fraction:
        return self.onset + self.length


def _level(note: ET.Element, number: int) -> str | None:
    return next((beam.text for beam in note.findall("beam") if beam.get("number", "1") == str(number)), None)


def _stretches(bar: ET.Element) -> list[list[Item]]:
    stretches: list[list[Item]] = []
    latest: dict[str, list[Item]] = {}
    time, item = Fraction(0), None
    for element in bar:
        if element.tag == "note" and element.find("grace") is None:
            if element.find("chord") is not None:
                if item:
                    item.chord.append(element)
                continue
            voice = element.findtext("voice", "1")
            item = Item(time, advance(element), element)
            if voice not in latest or abs(latest[voice][-1].end - time) >= max(latest[voice][-1].length, Fraction(1)):
                latest[voice] = []
                stretches.append(latest[voice])
            latest[voice].append(item)
        time += advance(element)
    return stretches


def _join_beams_across_staves(bars: list[ET.Element]) -> bool:
    return any([_join_beams_in(bar) for bar in bars])


def _join_beams_in(bar: ET.Element) -> bool:
    stretches = _stretches(bar)
    changed = False
    for away in stretches:
        for run in _unopened_runs(away):
            for home in stretches:
                if home is not away and _splice(bar, run, home):
                    changed = True
                    break
    return changed


def _unopened_runs(stretch: list[Item]) -> list[list[Item]]:
    runs: list[list[Item]] = []
    opened = False
    for item in stretch:
        if item.beam in ("continue", "end") and not opened:
            if runs and runs[-1][-1].end == item.onset and runs[-1][-1].beam == "continue":
                runs[-1].append(item)
            else:
                runs.append([item])
        else:
            opened = item.beam in ("begin", "continue")
    return runs


def _splice(bar: ET.Element, run: list[Item], home: list[Item]) -> bool:
    before = next((item for item in home if item.end == run[0].onset), None)
    gap = [item for item in home if run[0].onset <= item.onset < run[-1].end]
    if (before is None or before.beam not in ("begin", "continue") or before.note.findtext("staff") == run[0].note.findtext("staff")
            or not gap or not all(item.hidden_rest for item in gap) or gap[-1].end < run[-1].end):
        return False
    children = list(bar)
    place = children.index(gap[0].note)
    if children[place:place + len(gap)] != [item.note for item in gap]:
        return False
    moved = [note for item in run for note in (item.note, *item.chord)]
    for item in run:
        bar.insert(list(bar).index(item.note), _forward(item.length, item.note))
    for note in moved:
        bar.remove(note)
        for voice in note.findall("voice"):
            voice.text = before.note.findtext("voice", "1")
    place = list(bar).index(gap[0].note)
    for item in gap:
        bar.remove(item.note)
    if gap[-1].end > run[-1].end:
        moved.append(_forward(gap[-1].end - run[-1].end, before.note))
    for offset, element in enumerate(moved):
        bar.insert(place + offset, element)
    home[home.index(gap[0]):home.index(gap[-1]) + 1] = run
    return True


def _forward(length: Fraction, note: ET.Element) -> ET.Element:
    forward = ET.Element("forward")
    ET.SubElement(forward, "duration").text = f"{float(length):.12g}"
    forward.extend(copy.deepcopy(child) for child in note if child.tag in ("voice", "staff"))
    return forward


def _complete_beams(bars: list[ET.Element]) -> bool:
    changed = False
    carried: set[tuple[str, int]] = set()
    voices = [_voices(bar) for bar in bars]
    for bar, items_of, next_items_of in zip(bars, voices, [*voices[1:], {}]):
        repeats = bar.find("barline/repeat[@direction='backward']") is not None
        crossing = {voice for voice, items in items_of.items() if not repeats and voice in next_items_of
                    and _first_beam(reversed(items)) in ("begin", "continue") and _first_beam(next_items_of[voice]) in ("continue", "end")}
        for voice, items in items_of.items():
            groups = _beam_groups(items)
            for group in groups:
                from_before, into_next = group is groups[0] and voice in carried, group is groups[-1] and voice in crossing
                changed |= _complete(group, from_before, into_next)
        carried = crossing
    return changed


def _voices(bar: ET.Element) -> dict[tuple[str, int], list[Item]]:
    voices: dict[tuple[str, int], list[Item]] = {}
    for stretch in _stretches(bar):
        voice = stretch[0].note.findtext("voice", "1")
        line = next(line for line in count() if (voice, line) not in voices or voices[voice, line][-1].end <= stretch[0].onset)
        voices.setdefault((voice, line), []).extend(stretch)
    return voices


def _first_beam(items: Iterable[Item]) -> str | None:
    return next((item.beam for item in items if item.beam or item.note.find("rest") is None), None)


def _beam_groups(items: list[Item]) -> list[list[Item]]:
    groups: list[list[Item]] = []
    joined = False
    for item, following in zip(items, [*items[1:], None]):
        if item.beam not in ("begin", "continue", "end"):
            joined = joined and item.note.find("rest") is not None
            continue
        if joined and item.beam != "begin":
            groups[-1].append(item)
        else:
            groups.append([item])
        lone_end = len(groups[-1]) == 1 and item.beam == "end"
        joined = item.beam != "end" or (lone_end and following is not None and following.beam in ("continue", "end"))
    return groups


def _complete(group: list[Item], from_before: bool, into_next: bool) -> bool:
    changed = False
    if len(group) == 1 and not from_before and not into_next:
        for beam in group[0].note.findall("beam"):
            group[0].note.remove(beam)
        return True
    for end, mark, fine in ((group[0], "begin", from_before), (group[-1], "end", into_next)):
        for beam in end.note.findall("beam"):
            wrong = ("begin", "continue", "end") if beam.get("number", "1") == "1" else ("continue",)
            if not fine and beam.text in wrong and beam.text != mark:
                beam.text = mark
                changed = True
    return changed
