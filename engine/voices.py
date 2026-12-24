from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from fractions import Fraction
from functools import cmp_to_key
from itertools import permutations, product

from engine.score import Event, ScoreIndex, midi

MEASURE = re.compile(r'<measure\b[^>]*xml:id="([^"]+)".*?</measure>', flags=re.S)
STAFF = re.compile(r'<staff\b[^>]*\bn="(\d+)"[^>]*>.*?</staff>', flags=re.S)
LAYER = re.compile(r'<layer\b[^>]*?\bn="(\d+)"[^>]*>')
STEM = re.compile(r'<(?:note|chord)\b(?=[^>]*\bxml:id="([^"]+)")(?=[^>]*\bstem\.dir="(up|down)")[^>]*>')
NUMBERS_PER_STAFF = 100


class VoiceOrder:
    def __init__(self, mei: str):
        self._stems = dict(STEM.findall(mei))
        self._voices: dict[tuple[str, int], dict[int, list[Event]]] = defaultdict(lambda: defaultdict(list))
        for measure in ScoreIndex(mei).measures:
            for event in measure.events:
                if event.pitch and not event.grace:
                    self._voices[event.segment, event.staff][event.layer].append(event)
        self._on_the_staff = Counter()
        for (_, staff), voices in self._voices.items():
            for upper, lower in permutations(voices, 2):
                self._on_the_staff[staff, upper, lower] += _height_over(voices[upper], voices[lower])

    def from_the_top(self, bar: str, staff: int, numbers: set[int]) -> list[int]:
        voices = self._voices[bar, staff]

        def compare(a: int, b: int) -> Fraction | int:
            return (self._stems_oppose(voices[b], voices[a]) or _clearly_over(voices[b], voices[a])
                    or self._on_the_staff[staff, b, a] or a - b)

        return sorted(numbers, key=cmp_to_key(compare))

    def _stems_oppose(self, upper: list[Event], lower: list[Event]) -> int:
        sides = self._stem_side(upper), self._stem_side(lower)
        return sides[0] if sides[0] == -sides[1] else 0

    def _stem_side(self, voice: list[Event]) -> int:
        sides = {self._stems.get(event.attack) for event in voice}
        return {"up": 1, "down": -1}.get(sides.pop(), 0) if len(sides) == 1 else 0


def number_from_the_top(mei: str) -> str:
    order = VoiceOrder(mei)

    def in_bar(bar: re.Match) -> str:
        return STAFF.sub(lambda staff: in_staff(bar.group(1), staff), bar.group(0))

    def in_staff(bar: str, staff: re.Match) -> str:
        number = int(staff.group(1))
        ranked = order.from_the_top(bar, number, {int(voice) for voice in LAYER.findall(staff.group(0))})
        outer_then_inner = [*ranked[:1], *ranked[1:][-1:], *ranked[1:-1]]
        drawn = {voice: place for place, voice in enumerate(outer_then_inner, NUMBERS_PER_STAFF * number + 1)}
        return LAYER.sub(lambda layer: _renumbered(layer, drawn[int(layer.group(1))]), staff.group(0))

    return MEASURE.sub(in_bar, mei)


def _renumbered(layer: re.Match, number: int) -> str:
    written = layer.group(1)
    return layer.group(0).replace(f' n="{written}"', f' n="{number}" label="{written}"', 1)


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
