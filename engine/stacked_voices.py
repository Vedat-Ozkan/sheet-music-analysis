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
A_STEP = 90
BESIDE = 0.8
STEP = 1024
LONGER_THAN_A_WHOLE = {"breve": 2, "long": 4}


@dataclass
class Sound:
    id: str
    layer: int
    onset: Fraction
    length: Fraction
    heads: list[Rect]
    stem: Rect | None
    grouped: bool

    @property
    def stem_up(self) -> bool:
        return self.stem.top < min(head.top for head in self.heads)


def part(toolkit, relayout: Callable[[str], None], index: ScoreIndex) -> None:
    events = {event.id: event for measure in index.measures for event in measure.events if event.pitch}
    pairs = [pair for page in range(1, toolkit.getPageCount() + 1) for pair in stacked(toolkit.renderToSVG(page), events)]
    if not pairs:
        return
    mei = toolkit.getMEI()
    for id in dict.fromkeys(longer.id for longer, _ in pairs):
        mei = _step_aside(mei, id)
    relayout(mei)


def _step_aside(mei: str, id: str) -> str:
    start = re.search(rf'<(\w+)\b[^>]*xml:id="{re.escape(id)}"[^>]*?(/?)>', mei)
    if _in_tuplet(mei, id):
        return mei
    end = start.end()
    if not start.group(2):
        depth = 1
        for tag in re.compile(rf"<(/?){start.group(1)}\b[^>]*?(/?)>").finditer(mei, end):
            depth += -1 if tag.group(1) else not tag.group(2)
            if not depth:
                end = tag.end()
                break
    whole = _written(start.group(0))
    shortened = f'<tuplet num="{whole.numerator * STEP}" numbase="{whole.numerator * STEP - whole.denominator}" num.visible="false" bracket.visible="false">'
    return f'{mei[:start.start()]}<space dur="{STEP}"/>{shortened}{mei[start.start():end]}</tuplet>{mei[end:]}'


def _in_tuplet(mei: str, id: str) -> bool:
    root = ET.fromstring(mei)
    return any(element.get(XML_ID) == id for tuplet in root.iter(f"{MEI}tuplet") for element in tuplet.iter())


def _written(tag: str) -> Fraction:
    dur = re.search(r'\sdur="(\w+)"', tag).group(1)
    dots = re.search(r'\sdots="(\d+)"', tag)
    return Fraction(LONGER_THAN_A_WHOLE.get(dur) or Fraction(1, int(dur))) * (2 - Fraction(1, 2 ** int(dots.group(1) if dots else 0)))


def stacked(svg: str, events: dict[str, Event]) -> Iterator[tuple[Sound, Sound]]:
    for staff in ET.fromstring(svg).iter(f"{SVG}g"):
        if staff.get("class") != "staff":
            continue
        layers = [group for group in staff if group.get("class") == "layer"]
        together: dict[Fraction, list[Sound]] = {}
        for number, layer in enumerate(layers if len(layers) > 1 else []):
            for sound in _sounds(layer, number, events):
                together.setdefault(sound.onset, []).append(sound)
        for sounds in together.values():
            for pair in combinations(sounds, 2):
                longer, other = sorted(pair, key=lambda sound: sound.length, reverse=True)
                if longer.layer != other.layer and longer.length > other.length and not longer.grouped and _stacked(longer, other):
                    yield longer, other


def _sounds(group: ET.Element, layer: int, events: dict[str, Event], grouped: bool = False) -> Iterator[Sound]:
    for child in group:
        if child.get("class") not in ("note", "chord"):
            yield from _sounds(child, layer, events, True)
            continue
        notes = [note for note in child.iter(f"{SVG}g") if note.get("class") == "note" and note.get("id") in events]
        heads = [box for note in notes if (box := _box(note))]
        if heads:
            first = events[notes[0].get("id")]
            stem = next((box for part in child.iter(f"{SVG}g") if part.get("class") == "stem" and (box := _box(part))), None)
            yield Sound(child.get("id"), layer, first.onset, first.duration, heads, stem, grouped)


def _stacked(one: Sound, other: Sound) -> bool:
    touching = [(head, near) for head in one.heads for near in other.heads if head.meets(near, -TOUCH / 2) and abs(head.left - near.left) > SAME_PLACE]
    if touching and not all(abs(abs(head.middle - near.middle) - A_STEP) < A_STEP / 2 and abs(head.left - near.left) >= BESIDE * (head.right - head.left)
                            for head, near in touching):
        return True
    return bool(one.stem and other.stem and one.stem_up == other.stem_up and SAME_PLACE < abs(one.stem.left - other.stem.left) < STEMS_APART
                and one.stem.top < other.stem.bottom and other.stem.top < one.stem.bottom)
