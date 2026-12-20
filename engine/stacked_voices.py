from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations

from engine.rests import SVG, Rect, _box
from engine.score import MEI, XML_ID, Event, ScoreIndex

STEMS_APART = 90
TOUCH = 25
SAME_PLACE = 20
GROUPS = {f"{MEI}beam", f"{MEI}tuplet"}
STEP = 1024


@dataclass
class Sound:
    id: str
    layer: int
    onset: Fraction
    length: Fraction
    heads: list[Rect]
    stem: Rect | None

    @property
    def stem_up(self) -> bool:
        return self.stem.top < min(head.top for head in self.heads)


def part(toolkit, relayout: Callable[[str], None], index: ScoreIndex) -> None:
    lengths = {event.id: event.duration for measure in index.measures for event in measure.events}
    events = {event.id: event for measure in index.measures for event in measure.events if event.pitch}
    pairs = [pair for page in range(1, toolkit.getPageCount() + 1) for pair in stacked(toolkit.renderToSVG(page), events)]
    if not pairs:
        return
    mei = toolkit.getMEI()
    openings = _openings(mei, lengths)
    aside = dict(openings[movable[0]] for pair in pairs if (movable := [sound.id for sound in pair if sound.id in openings]))
    for id, length in aside.items():
        mei = _step_aside(mei, id, length)
    relayout(mei)


def _openings(mei: str, lengths: dict[str, Fraction]) -> dict[str, tuple[str, Fraction]]:
    openings = {}
    for layer in ET.fromstring(mei).iter(f"{MEI}layer"):
        for element in layer:
            first, length = element, _length(element, lengths)
            while first.tag in GROUPS and len(first):
                first = first[0]
            if length:
                openings[first.get(XML_ID)] = element.get(XML_ID), length
    return openings


def _length(element: ET.Element, lengths: dict[str, Fraction]) -> Fraction | None:
    if element.tag in GROUPS:
        parts = [_length(child, lengths) for child in element]
        return sum(parts) if parts and all(parts) else None
    if element.tag == f"{MEI}chord":
        return next((lengths[note.get(XML_ID)] for note in element if note.get(XML_ID) in lengths), None)
    return lengths.get(element.get(XML_ID))


def _step_aside(mei: str, id: str, length: Fraction) -> str:
    start = re.search(rf'<(\w+)\b[^>]*xml:id="{re.escape(id)}"[^>]*?(/?)>', mei)
    end = start.end()
    if not start.group(2):
        depth = 1
        for tag in re.compile(rf"<(/?){start.group(1)}\b[^>]*?(/?)>").finditer(mei, end):
            depth += -1 if tag.group(1) else not tag.group(2)
            if not depth:
                end = tag.end()
                break
    whole = length / 4
    shortened = f'<tuplet num="{whole.numerator * STEP}" numbase="{whole.numerator * STEP - whole.denominator}" num.visible="false" bracket.visible="false">'
    return f'{mei[:start.start()]}<space dur="{STEP}"/>{shortened}{mei[start.start():end]}</tuplet>{mei[end:]}'


def stacked(svg: str, events: dict[str, Event]) -> Iterator[list[Sound]]:
    for staff in ET.fromstring(svg).iter(f"{SVG}g"):
        if staff.get("class") != "staff":
            continue
        layers = [group for group in staff if group.get("class") == "layer"]
        together: dict[Fraction, list[Sound]] = {}
        for number, layer in enumerate(layers if len(layers) > 1 else []):
            for sound in _sounds(layer, number, events):
                together.setdefault(sound.onset, []).append(sound)
        for sounds in together.values():
            for one, other in combinations(sounds, 2):
                if one.layer != other.layer and _stacked(one, other):
                    yield sorted((one, other), key=lambda sound: (sound.length, sound.layer), reverse=True)


def _sounds(group: ET.Element, layer: int, events: dict[str, Event]) -> Iterator[Sound]:
    for child in group:
        if child.get("class") not in ("note", "chord"):
            yield from _sounds(child, layer, events)
            continue
        notes = [note for note in child.iter(f"{SVG}g") if note.get("class") == "note" and note.get("id") in events]
        heads = [box for note in notes if (box := _box(note))]
        if heads:
            first = events[notes[0].get("id")]
            stem = next((box for part in child.iter(f"{SVG}g") if part.get("class") == "stem" and (box := _box(part))), None)
            yield Sound(child.get("id"), layer, first.onset, first.duration, heads, stem)


def _stacked(one: Sound, other: Sound) -> bool:
    if any(head.meets(near, -TOUCH / 2) and abs(head.left - near.left) > SAME_PLACE for head in one.heads for near in other.heads):
        return True
    return bool(one.stem and other.stem and one.stem_up == other.stem_up and SAME_PLACE < abs(one.stem.left - other.stem.left) < STEMS_APART
                and one.stem.top < other.stem.bottom and other.stem.top < one.stem.bottom)
