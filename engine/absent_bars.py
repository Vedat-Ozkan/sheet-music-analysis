from __future__ import annotations

import copy
import xml.etree.ElementTree as ET
from fractions import Fraction

from engine.score import NOTE_TYPE_LENGTH, bar_length, musicxml_meter


def fill_absent_bars(root: ET.Element) -> bool:
    parts = [part for part in root.findall("part") if part.find("measure") is not None]
    if not parts:
        return False
    fullest = max(parts, key=lambda part: len(part.findall("measure")))
    try:
        return any([fill_from(part, fullest) for part in parts])
    except ValueError:
        return False


def fill_from(part: ET.Element, fullest: ET.Element) -> bool:
    own, every = part.findall("measure"), fullest.findall("measure")
    places = _places([bar.get("number") for bar in own], [bar.get("number") for bar in every]) if len(own) < len(every) else None
    if places is None and own[0].find("attributes") is not None:
        return False
    first_unit = unit = opening_divisions(part) or int(part.findtext("measure/attributes/divisions") or 1)
    bars = own
    if places is not None:
        held, bars = dict(zip(places, own)), []
        for place, (bar, (beside_unit, meter)) in enumerate(zip(every, in_force(every, opening_divisions(fullest)))):
            bars.append(held[place] if place in held else _silent_bar_in_unit(bar, unit, beside_unit or 1, meter))
            unit = _unit(bars[-1]) or unit
    if bars[0] is not own[0] or own[0].find("attributes") is None:
        _open(bars[0], every[0], part, first_unit, own[0], every[places[0]] if places else every[0])
    for bar in own:
        part.remove(bar)
    part.extend(bars)
    return True


def _places(own: list[str], every: list[str]) -> list[int] | None:
    first, last = _earliest(own, every), _earliest(own[::-1], every[::-1])
    return first if first and first == [len(every) - 1 - place for place in reversed(last)] else None


def _earliest(own: list[str], every: list[str]) -> list[int] | None:
    ahead = iter(enumerate(every))
    places = [next((place for place, number in ahead if number == wanted), None) for wanted in own]
    return None if None in places else places


def _open(bar: ET.Element, beside: ET.Element, part: ET.Element, unit: int, entry: ET.Element, beside_entry: ET.Element) -> None:
    attributes = ET.Element("attributes")
    ET.SubElement(attributes, "divisions").text = str(unit)
    for tag in ("key", "time"):
        restated = entry.find(f"attributes/{tag}") is not None and beside_entry.find(f"attributes/{tag}") is None
        attributes.extend(_take(entry.find("attributes"), tag) if restated else copy.deepcopy(beside.findall(f"attributes/{tag}")))
    for tag in ("staves", "clef", "transpose"):
        stated = next((signs for signs in part.iterfind("measure/attributes") if signs.find(tag) is not None), None)
        attributes.extend(_take(stated, tag) if stated is not None else [])
    for written in bar.findall("attributes"):
        bar.remove(written)
    bar.insert(0, attributes)


def _take(stated: ET.Element, tag: str) -> list[ET.Element]:
    signs = stated.findall(tag)
    for sign in signs:
        stated.remove(sign)
    return signs


def _silent_bar_in_unit(beside: ET.Element, unit: int, beside_unit: int, meter: tuple[int, int] | None) -> ET.Element:
    bar = silent_bar(beside, beside_unit, None if beside.get("implicit") == "yes" else meter)
    if beside.get("implicit"):
        bar.set("implicit", beside.get("implicit"))
    bar.find("note/duration").text = str(int(bar.findtext("note/duration")) * unit // beside_unit)
    for divisions in bar.findall("attributes/divisions"):
        divisions.text = str(unit)
    bar.extend(copy.deepcopy(line) for line in beside.findall("barline"))
    return bar


def silent_bar(beside: ET.Element, divisions: int | None, meter: tuple[int, int] | None) -> ET.Element:
    bar = ET.Element("measure", number=beside.get("number"))
    for layout in beside.findall("print"):
        ET.SubElement(bar, "print", {turn: "yes" for turn in ("new-system", "new-page") if layout.get(turn) == "yes"})
    attributes = ET.SubElement(bar, "attributes")
    attributes.extend(copy.deepcopy(element) for element in beside.findall("attributes/*") if element.tag in ("divisions", "key", "time"))
    rest = ET.SubElement(bar, "note")
    ET.SubElement(rest, "rest", measure="yes")
    length = bar_length(*meter) * divisions if divisions and meter else None
    ET.SubElement(rest, "duration").text = str(length if length is not None and length.denominator == 1 else bar_extent(beside))
    return bar


def bar_extent(bar: ET.Element) -> int:
    position = longest = 0
    for element in bar:
        position += advance(element)
        longest = max(longest, position)
    return longest


def advance(element: ET.Element) -> int:
    if element.tag == "backup":
        return -int(element.findtext("duration") or 0)
    if element.tag == "forward":
        return int(element.findtext("duration") or 0)
    if element.tag == "note" and element.find("chord") is None and element.find("grace") is None:
        return int(element.findtext("duration") or 0)
    return 0


def in_force(bars: list[ET.Element], divisions: int | None = None) -> list[tuple[int | None, tuple[int, int] | None]]:
    states, meter = [], None
    for bar in bars:
        divisions = _unit(bar) or divisions
        meter = musicxml_meter(bar.find("attributes/time")) or meter
        states.append((divisions, meter))
    return states


def _unit(bar: ET.Element) -> int | None:
    return int(bar.findtext("attributes/divisions") or 0) or None


def opening_divisions(part: ET.Element) -> int | None:
    opening = []
    for bar in part.findall("measure"):
        if bar.find("attributes/divisions") is not None:
            break
        opening.append(bar)
    if not opening:
        return int(part.findtext("measure/attributes/divisions"))
    units = {Fraction(note.findtext("duration")) / NOTE_TYPE_LENGTH[note.findtext("type")]
             for bar in opening for note in bar.iter("note")
             if note.findtext("type") in NOTE_TYPE_LENGTH and note.findtext("duration") and note.find("dot") is None
             and note.find("time-modification") is None and note.find("grace") is None}
    return int(units.pop()) if len(units) == 1 and next(iter(units)).denominator == 1 else None
