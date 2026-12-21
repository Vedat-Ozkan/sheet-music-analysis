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
LEDGER = re.compile(r"M(-?[\d.]+) (-?[\d.]+) L(-?[\d.]+) -?[\d.]+")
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
    notes: list[str]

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


def into_columns(toolkit, page: int, index: ScoreIndex) -> str:
    svg = toolkit.renderToSVG(page)
    events = {event.id: event for measure in index.measures for event in measure.events if event.pitch}
    moved = []
    for staff in ET.fromstring(svg).iter(f"{SVG}g"):
        if staff.get("class") == "staff":
            moves = list(_off_the_column(staff, events))
            if moves:
                svg = _within(svg, staff.get("id"), lambda drawn: _into_column(drawn, moves))
                moved += moves
    if moved:
        ends = _curve_ends(toolkit.getMEI())
        for sound, _, shift in moved:
            for id in [sound.id, *sound.notes]:
                for curve, at_start in ends.get(id, []):
                    svg = _curve_follows(svg, curve, at_start, sound, shift)
    return svg


def _curve_ends(mei: str) -> dict[str, list[tuple[str, bool]]]:
    ends: dict[str, list[tuple[str, bool]]] = {}
    for tag in re.findall(r"<(?:tie|slur)\b[^>]*>", mei):
        ids = dict(re.findall(r'\b(xml:id|startid|endid)="#?([^"]+)"', tag))
        for key in ("startid", "endid"):
            if key in ids:
                ends.setdefault(ids[key], []).append((ids["xml:id"], key == "startid"))
    return ends


def _curve_follows(svg: str, curve: str, at_start: bool, sound: Sound, shift: float) -> str:
    left, right = min(head.left for head in sound.heads) - 2 * A_STEP, max(head.right for head in sound.heads) + 2 * A_STEP

    def follow(match: re.Match) -> str:
        xs = [float(x) for x in re.findall(r"(-?[\d.]+),", match.group(2))]
        start, end = xs[0], xs[3]
        if start == end or not left < (start if at_start else end) < right:
            return match.group(0)
        weight = lambda x: (end - x) / (end - start) if at_start else (x - start) / (end - start)
        return match.group(1) + re.sub(r"(-?[\d.]+),", lambda x: f"{float(x.group(1)) + shift * weight(float(x.group(1))):.0f},", match.group(2))

    return re.sub(rf'(<g (?:id="{re.escape(curve)}" class="(?:tie|slur)"|class="(?:tie|slur) id-{re.escape(curve)} spanning")>(?:\s*<g id="bbox-[^"]*"[^>]*>.*?</g>)?\s*<path d=")([^"]+)',
                  follow, svg, flags=re.S)


def _off_the_column(staff: ET.Element, events: dict[str, Event]) -> Iterator[tuple[Sound, Sound, float]]:
    layers = [group for group in staff if group.get("class") == "layer"]
    together: dict[Fraction, list[Sound]] = {}
    for number, layer in enumerate(layers if len(layers) > 1 else []):
        for sound in _sounds(layer, number, events):
            together.setdefault(sound.onset, []).append(sound)
    moved = set()
    for sounds in together.values():
        for one, other in combinations(sounds, 2):
            apart = _apart(one, other)
            if one.layer == other.layer or not apart or {one.id, other.id} & moved:
                continue
            if not other.grouped:
                moved.add(other.id)
                yield other, one, -apart
            elif not one.grouped:
                moved.add(one.id)
                yield one, other, apart


def _apart(one: Sound, other: Sound) -> float | None:
    pairs = [(head, near) for head in one.heads for near in other.heads]
    offsets = {near.left - head.left for head, near in pairs if head.top < near.bottom and near.top < head.bottom}
    width = min(head.right - head.left for head in one.heads + other.heads)
    if one.stem and other.stem and one.stem_up == other.stem_up:
        return None
    if len(offsets) != 1 or any(abs(head.middle - near.middle) < 1.5 * A_STEP for head, near in pairs):
        return None
    apart = offsets.pop()
    return apart if SAME_PLACE < abs(apart) < BESIDE * width else None


def _into_column(staff: str, moves: list[tuple[Sound, Sound, float]]) -> str:
    for sound, beside, shift in moves:
        staff = _within(staff, sound.id, lambda drawn: _shifted(drawn, shift))
        old = sound.heads + beside.heads
        new = [Rect(head.left + shift, head.top, head.right + shift, head.bottom) for head in sound.heads] + beside.heads

        def ledger(line: re.Match, away: int) -> str:
            x1, y, x2 = (float(line.group(n)) for n in (1, 2, 3))
            under = [n for n, head in enumerate(old) if head.left < x2 and x1 < head.right and away * (head.middle - y) > -A_STEP / 2]
            if not any(n < len(sound.heads) for n in under):
                return line.group(0)
            left = min(new[n].left for n in under) - (min(old[n].left for n in under) - x1)
            right = max(new[n].right for n in under) + (x2 - max(old[n].right for n in under))
            return f'M{left:.0f} {y:.0f} L{right:.0f} {y:.0f}'

        staff = re.sub(r'(<g class="ledgerLines (above|below)">.*?</g>)',
                       lambda lines: LEDGER.sub(lambda line: ledger(line, 1 if lines.group(2) == "below" else -1), lines.group(1)), staff, flags=re.S)
    return staff


def _within(svg: str, id: str, change: Callable[[str], str]) -> str:
    start = re.search(rf'<g id="{re.escape(id)}"[^>]*>', svg)
    depth = 1
    for tag in re.compile(r"<(/?)g\b[^>]*?(/?)>").finditer(svg, start.end()):
        depth += -1 if tag.group(1) else not tag.group(2)
        if not depth:
            return svg[:start.start()] + change(svg[start.start():tag.end()]) + svg[tag.end():]
    return svg


def _shifted(drawn: str, shift: float) -> str:
    move = lambda x: f"{float(x) + shift:g}"
    drawn = re.sub(r'(\bc?x=")(-?[\d.]+)', lambda m: m.group(1) + move(m.group(2)), drawn)
    drawn = re.sub(r"(translate\()(-?[\d.]+)", lambda m: m.group(1) + move(m.group(2)), drawn)
    return re.sub(r'(\sd=")([^"]*)', lambda m: m.group(1) + re.sub(r"(-?[\d.]+)([ ,]-?[\d.]+)", lambda p: move(p.group(1)) + p.group(2), m.group(2)), drawn)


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
            yield Sound(child.get("id"), layer, first.onset, first.duration, heads, stem, grouped, [note.get("id") for note in notes])


def _stacked(one: Sound, other: Sound) -> bool:
    touching = [(head, near) for head in one.heads for near in other.heads if head.meets(near, -TOUCH / 2) and abs(head.left - near.left) > SAME_PLACE]
    if touching and not all(abs(abs(head.middle - near.middle) - A_STEP) < A_STEP / 2 and abs(head.left - near.left) >= BESIDE * (head.right - head.left)
                            for head, near in touching):
        return True
    return bool(one.stem and other.stem and one.stem_up == other.stem_up and SAME_PLACE < abs(one.stem.left - other.stem.left) < STEMS_APART
                and one.stem.top < other.stem.bottom and other.stem.top < one.stem.bottom)
