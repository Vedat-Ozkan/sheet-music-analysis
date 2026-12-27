from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from collections.abc import Iterator
from fractions import Fraction
from functools import cmp_to_key
from itertools import permutations, product

from engine.score import XML_ID, Event, ScoreIndex, midi

MEASURE = re.compile(r'<measure\b[^>]*xml:id="([^"]+)".*?</measure>', flags=re.S)
STAFF = re.compile(r'<staff\b[^>]*\bn="(\d+)"[^>]*>.*?</staff>', flags=re.S)
LAYER = re.compile(r'<layer\b[^>]*?\bn="(\d+)"[^>]*>')
VOICE = re.compile(r'<layer\b[^>]*?\bn="(\d+)"[^>]*(?<!/)>(.*?)</layer>', flags=re.S)
STEM = re.compile(r'<(?:note|chord)\b(?=[^>]*\bxml:id="([^"]+)")(?=[^>]*\bstem\.dir="(up|down)")[^>]*>')
NUMBERS_PER_STAFF = 100


class VoiceOrder:
    def __init__(self, mei: str):
        self._stems = dict(STEM.findall(mei))
        self._voices: dict[tuple[str, int], dict[int, list[Event]]] = defaultdict(lambda: defaultdict(list))
        self._unseen: dict[tuple[str, int], set[int]] = defaultdict(set)
        unprinted = {note.get(XML_ID) for element in ET.fromstring(mei).iter() if element.get("visible") == "false" for note in element.iter()}
        for measure in ScoreIndex(mei).measures:
            for event in measure.events:
                if event.id in unprinted:
                    self._unseen[event.segment, event.staff].add(event.layer)
                elif event.pitch and not event.grace:
                    self._voices[event.segment, event.staff][event.layer].append(event)
        self._on_the_staff = Counter()
        for (_, staff), voices in self._voices.items():
            for upper, lower in permutations(voices, 2):
                self._on_the_staff[staff, upper, lower] += _height_over(voices[upper], voices[lower])

    def unseen(self, bar: str, staff: int) -> set[int]:
        return self._unseen[bar, staff] - self._voices[bar, staff].keys()

    def from_the_top(self, bar: str, staff: int, numbers: set[int]) -> list[int]:
        voices = self._voices[bar, staff]

        def compare(a: int, b: int) -> Fraction | int:
            if _share_a_head(voices[b], voices[a]) and (stems := self._stems_oppose(voices[b], voices[a])):
                return stems
            stems, height, number = self._stems_oppose(voices[b], voices[a]), _clearly_over(voices[b], voices[a]), 1 if a > b else -1
            return stems + height + number if stems and height else stems or height or self._on_the_staff[staff, b, a] or number

        return sorted(numbers, key=cmp_to_key(compare))

    def _stems_oppose(self, upper: list[Event], lower: list[Event]) -> int:
        sides = self._stem_side(upper), self._stem_side(lower)
        return sides[0] if sides[0] == -sides[1] else 0

    def _stem_side(self, voice: list[Event]) -> int:
        sides = {self._stems.get(event.attack) for event in voice}
        return {"up": 1, "down": -1}.get(sides.pop(), 0) if len(sides) == 1 else 0


def number_from_the_top(mei: str) -> str:
    order, singers = VoiceOrder(mei), _first_singers(mei)

    def in_bar(bar: re.Match) -> str:
        return STAFF.sub(lambda staff: in_staff(bar.group(1), staff), bar.group(0))

    def in_staff(bar: str, staff: re.Match) -> str:
        number = int(staff.group(1))
        voices = {int(voice) for voice in LAYER.findall(staff.group(0))}
        unseen = order.unseen(bar, number) & voices
        ranked = order.from_the_top(bar, number, voices - unseen)
        outer_then_inner = [*ranked[:1], *ranked[1:][-1:], *ranked[1:-1], *sorted(unseen)]
        above_the_singer = outer_then_inner.index(singers[number]) if singers.get(number) in voices else 0
        drawn = {voice: place for place, voice in enumerate(outer_then_inner, NUMBERS_PER_STAFF * number + 1 - above_the_singer)}
        return LAYER.sub(lambda layer: _renumbered(layer, drawn[int(layer.group(1))]), staff.group(0))

    return MEASURE.sub(in_bar, mei)


def _first_singers(mei: str) -> dict[int, int]:
    singers: dict[int, int] = {}
    for staff in STAFF.finditer(mei):
        number = int(staff.group(1))
        for voice, notes in VOICE.findall(staff.group(0)):
            if "<verse" in notes:
                singers[number] = min(int(voice), singers.get(number, int(voice)))
    return singers


def _renumbered(layer: re.Match, number: int) -> str:
    written = layer.group(1)
    return layer.group(0).replace(f' n="{written}"', f' n="{number}" label="{written}"', 1)


def _share_a_head(one: list[Event], other: list[Event]) -> bool:
    return not {(event.onset, event.pitch) for event in one}.isdisjoint((event.onset, event.pitch) for event in other)


def _clearly_over(upper: list[Event], lower: list[Event]) -> int:
    sides = {side for side, _ in _meetings(upper, lower)}
    return sides.pop() if len(sides) == 1 else 0


def _height_over(upper: list[Event], lower: list[Event]) -> Fraction:
    return sum((side * together for side, together in _meetings(upper, lower)), Fraction(0))


def _meetings(upper: list[Event], lower: list[Event]) -> Iterator[tuple[int, Fraction]]:
    for a, b in product(upper, lower):
        together = min(a.onset + a.duration, b.onset + b.duration) - max(a.onset, b.onset)
        if together > 0 and midi(a.pitch) != midi(b.pitch):
            yield (1 if midi(a.pitch) > midi(b.pitch) else -1), together
