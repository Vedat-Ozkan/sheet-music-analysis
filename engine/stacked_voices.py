from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from itertools import chain, combinations, count

from engine.rests import OBSTACLES, SVG, Rect, _box
from engine.score import MEI, XML_ID, Event, ScoreIndex

STEMS_APART = 90
TOUCH = 25
SAME_PLACE = 20
A_STEP = 90
BESIDE = 0.8
LEDGER = re.compile(r"M(-?[\d.]+) (-?[\d.]+) L(-?[\d.]+) -?[\d.]+")
CURVE = re.compile(r'<g (?:id="([^"]+)" class="(?:tie|slur)"|class="(?:tie|slur) id-([^" ]+) spanning")>(?:\s*<g id="bbox-[^"]*"[^>]*>(?:(?!</g>).)*</g>)?\s*<path d="([^"]+)"', re.S)
GLYPHS = OBSTACLES | {"rest"}
STEP = 1024
DUR = r'\sdur="(\w+)"'
LONGER_THAN_A_WHOLE = {"breve": 2, "long": 4}
TREMOLOS = (f"{MEI}bTrem", f"{MEI}fTrem")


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

    @property
    def from_the_left(self) -> tuple[int, Fraction]:
        return 0 if not self.stem else -1 if self.stem_up else 1, -self.length


def part(toolkit, relayout: Callable[[str], None], index: ScoreIndex) -> None:
    events = {event.id: event for measure in index.measures for event in measure.events if event.pitch}
    pairs = [sorted(pair, key=lambda sound: sound.from_the_left) for page in range(1, toolkit.getPageCount() + 1) for pair in stacked(toolkit.renderToSVG(page), events)]
    if not pairs:
        return
    relayout(_step_aside(toolkit.getMEI(), _places(pairs)))


def _places(pairs: list[list[Sound]]) -> dict[str, int]:
    places: dict[str, int] = {}
    for sound in sorted(chain(*pairs), key=lambda sound: sound.from_the_left):
        taken = {places[other.id] for pair in pairs for other in pair if sound in pair and other.id in places and other.id != sound.id}
        places[sound.id] = next(place for place in count() if place not in taken)
    return {id: place for id, place in places.items() if place}


def _step_aside(mei: str, places: dict[str, int]) -> str:
    root = ET.fromstring(mei)
    around = {child: parent for parent in root.iter() for child in parent}
    for sound, place in [(element, places[element.get(XML_ID)]) for element in root.iter() if element.get(XML_ID) in places]:
        if around[sound].tag in TREMOLOS:
            if around[sound][0] is not sound:
                continue
            sound = around[sound]
        id, begins = sound.get(XML_ID), sound
        while around[begins].tag in (f"{MEI}beam", f"{MEI}tuplet") and around[begins][0] is begins:
            begins = around[begins]
        start, end = _span(mei, id)
        written = _written(mei[start:end])
        wait = Fraction(place, STEP)
        unseen = f'<space dur.ppq="0" dur="{re.search(DUR, mei[start:end]).group(1)}"/>'
        shorter = _lasting(written * _pace(sound, around) - wait, mei[start:end], written)
        before = _span(mei, begins.get(XML_ID))[0]
        mei = mei[:before] + _lasting(wait, unseen, _written(unseen)) + mei[before:start] + shorter + mei[end:]
    return mei


def _lasting(length: Fraction, sound: str, written: Fraction) -> str:
    pace = length / written
    return f'<tuplet num="{pace.denominator}" numbase="{pace.numerator}" num.visible="false" bracket.visible="false">{sound}</tuplet>'


def _span(mei: str, id: str) -> tuple[int, int]:
    start = re.search(rf'<(\w+)\b[^>]*xml:id="{re.escape(id)}"[^>]*?(/?)>', mei)
    end, depth = start.end(), not start.group(2)
    for tag in re.compile(rf"<(/?){start.group(1)}\b[^>]*?(/?)>").finditer(mei, end) if depth else ():
        depth += -1 if tag.group(1) else not tag.group(2)
        if not depth:
            end = tag.end()
            break
    return start.start(), end


def _pace(element: ET.Element, around: dict[ET.Element, ET.Element]) -> Fraction:
    while (element := around.get(element)) is not None:
        if element.tag == f"{MEI}tuplet":
            return Fraction(int(element.get("numbase")), int(element.get("num")))
    return Fraction(1)


def _written(tag: str) -> Fraction:
    dur = re.search(DUR, tag).group(1)
    dots = re.search(r'\sdots\.ges="(\d+)"', tag) or re.search(r'\sdots="(\d+)"', tag)
    return Fraction(LONGER_THAN_A_WHOLE.get(dur) or Fraction(1, int(dur))) * (2 - Fraction(1, 2 ** int(dots.group(1) if dots else 0)))


def into_columns(toolkit, page: int, index: ScoreIndex) -> str:
    svg = toolkit.renderToSVG(page)
    if not any(staff.count('class="layer"') > 1 for staff in svg.split('class="staff"')[1:]):
        return svg
    events = {event.id: event for measure in index.measures for event in measure.events if event.pitch}
    attached, on_another_staff = None, set()
    root = ET.fromstring(svg)
    signs = [box for group in root.iter(f"{SVG}g") if group.get("class") == "dynam" and (box := _box(group))]
    for staff in [group for group in root.iter(f"{SVG}g") if group.get("class") == "staff"]:
        tried: set[str] = set()
        moves = _moves(staff, events)
        while move := next((move for move in moves if move[0].id not in tried), None):
            sound, beside, shift = move
            tried.add(sound.id)
            if attached is None:
                mei = toolkit.getMEI()
                attached, on_another_staff = _ends_of_curves(mei), _shown_on_another_staff(mei)
            follow = _curves_to_follow(svg, attached, sound, beside)
            if follow is None or {sound.id, beside.id, *sound.notes, *beside.notes} & on_another_staff \
                    or not _own_ledgers(staff, sound) or not _clear(staff, sound, beside, shift) or _onto_a_sign(signs, staff, sound, shift):
                continue
            svg = within(svg, staff.get("id"), lambda drawn: _ledgers_follow(within(drawn, sound.id, lambda group: _shifted(group, shift)), sound, shift))
            for curve, at_start in follow:
                svg = within(svg, curve, lambda group: _curve_follows(group, at_start, shift))
            start, end = _ends(svg, staff.get("id"))
            staff = ET.fromstring(f'<svg xmlns="{SVG[1:-1]}" xmlns:xlink="http://www.w3.org/1999/xlink">{svg[start:end]}</svg>')[0]
            moves = _moves(staff, events)
    return svg


def _moves(staff: ET.Element, events: dict[str, Event]) -> Iterator[tuple[Sound, Sound, float]]:
    return chain(_off_the_column(staff, events), _off_a_shared_head(staff, events))


def _off_the_column(staff: ET.Element, events: dict[str, Event]) -> Iterator[tuple[Sound, Sound, float]]:
    together: dict[Fraction, list[Sound]] = {}
    for number, layer in enumerate(group for group in staff if group.get("class") == "layer"):
        for sound in _sounds(layer, number, events):
            together.setdefault(sound.onset, []).append(sound)
    for sounds in together.values():
        if len(sounds) != 2 or sounds[0].layer == sounds[1].layer or not all(sound.length for sound in sounds):
            continue
        one, other = sounds
        apart = _apart(one, other)
        if apart and not other.grouped:
            yield other, one, -apart
        elif apart and not one.grouped:
            yield one, other, apart


def _off_a_shared_head(staff: ET.Element, events: dict[str, Event]) -> Iterator[tuple[Sound, Sound, float]]:
    headless = [Sound(note.get("id"), -1, event.onset, event.duration, [], stem, True, [note.get("id")]) for note in staff.iter(f"{SVG}g")
                if note.get("class") == "note" and note.get("visibility") != "hidden" and (event := events.get(note.get("id")))
                and not any(part.get("class") == "notehead" for part in note) and (stem := _stem(note))]
    printed = [sound for number, layer in enumerate(group for group in staff if group.get("class") == "layer") for sound in _sounds(layer, number, events)] if headless else []
    for stem in headless:
        for sound in printed:
            head = next((head for id, head in zip(sound.notes, sound.heads) if (events[id].onset, events[id].pitch) == (stem.onset, events[stem.id].pitch)), None)
            if head and not sound.grouped:
                upwards = stem.stem.top < head.top
                shift = stem.stem.right - head.right if upwards else stem.stem.left - head.left
                if abs(shift) > SAME_PLACE:
                    yield sound, stem, shift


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


def _shown_on_another_staff(mei: str) -> set[str]:
    return {id for placed in re.finditer(r'<(chord|note)\b[^>]*\sstaff="[^>]*?(?:/>|>.*?</\1>)', mei, flags=re.S) for id in re.findall(r'\sxml:id="([^"]+)"', placed.group(0))}


def _ends_of_curves(mei: str) -> dict[str | None, tuple[str | None, str | None]]:
    curves = [dict(re.findall(r'\b(xml:id|startid|endid)="#?([^"]+)"', tag)) for tag in re.findall(r"<(?:tie|slur)\b[^>]*>", mei)]
    return {ids.get("xml:id"): (ids.get("startid"), ids.get("endid")) for ids in curves}


def _curves_to_follow(svg: str, attached: dict[str | None, tuple[str | None, str | None]], sound: Sound, beside: Sound) -> list[tuple[str, bool]] | None:
    near = Rect(min(head.left for head in sound.heads) - 2 * A_STEP, min(head.top for head in sound.heads) - 2 * A_STEP,
                max(head.right for head in sound.heads) + 2 * A_STEP, max(head.bottom for head in sound.heads) + 2 * A_STEP)
    own, other = {sound.id, *sound.notes}, {beside.id, *beside.notes}
    follow = []
    for curve, spanning, path in CURVE.findall(svg):
        xs, ys = (list(map(float, values)) for values in zip(*re.findall(r"(-?[\d.]+),(-?[\d.]+)", path)))
        for at_start, x, y in ((True, xs[0], ys[0]), (False, xs[3], ys[3])):
            end = attached.get(curve or spanning, (None, None))[0 if at_start else 1]
            beside_x = near.left < x < near.right
            if end in own:
                if spanning or not beside_x:
                    return None
                follow.append((curve, at_start))
            elif beside_x and (not end or near.top < y < near.bottom) and (spanning or end not in other):
                return None
    return follow


def _curve_follows(group: str, at_start: bool, shift: float) -> str:
    path = re.search(r'<path d="([^"]+)"', group).group(1)
    xs = [float(x) for x in re.findall(r"(-?[\d.]+),", path)]
    start, end = xs[0], xs[3]
    moved = lambda x: x + shift * ((end - x) / (end - start) if at_start else (x - start) / (end - start))
    group = group.replace(path, re.sub(r"(-?[\d.]+),", lambda x: f"{moved(float(x.group(1))):.0f},", path))
    box = re.search(r'<rect x="(-?[\d.]+)"([^>]*?) width="(-?[\d.]+)"', group)
    left, right = moved(float(box.group(1))), moved(float(box.group(1)) + float(box.group(3)))
    return group.replace(box.group(0), f'<rect x="{left:.0f}"{box.group(2)} width="{right - left:.0f}"')


def _ledgers(staff: ET.Element) -> Iterator[tuple[float, float, float, int]]:
    for group in staff.iter(f"{SVG}g"):
        if group.get("class") in ("ledgerLines above", "ledgerLines below"):
            away = 1 if group.get("class").endswith("below") else -1
            for line in group.iter(f"{SVG}path"):
                x1, y, x2 = (float(line_part) for line_part in LEDGER.search(line.get("d")).groups())
                yield x1, y, x2, away


def _needs(head: Rect, x1: float, y: float, x2: float, away: int) -> bool:
    return head.left < x2 and x1 < head.right and away * (head.middle - y) > -A_STEP / 2


def _own_ledgers(staff: ET.Element, sound: Sound) -> bool:
    others = [box for group in staff.iter(f"{SVG}g") if group.get("class") == "note" and group.get("id") not in sound.notes and (box := _box(group))]
    return not any(any(_needs(head, *line) for head in sound.heads) and any(_needs(head, *line) for head in others) for line in _ledgers(staff))


def _ledgers_follow(staff: str, sound: Sound, shift: float) -> str:
    def follow(lines: re.Match) -> str:
        away = 1 if lines.group(2) == "below" else -1

        def line(match: re.Match) -> str:
            x1, y, x2 = (float(match.group(n)) for n in (1, 2, 3))
            if not any(_needs(head, x1, y, x2, away) for head in sound.heads):
                return match.group(0)
            return f"M{x1 + shift:.0f} {y:.0f} L{x2 + shift:.0f} {y:.0f}"

        return LEDGER.sub(line, lines.group(1))

    return re.sub(r'(<g class="ledgerLines (above|below)">.*?</g>)', follow, staff, flags=re.S)


def _clear(staff: ET.Element, sound: Sound, beside: Sound, shift: float) -> bool:
    groups = {group.get("id"): group for group in staff.iter(f"{SVG}g")}
    moving = {id(group) for group in groups[sound.id].iter(f"{SVG}g")}
    partner = {id(group): group.get("class") for group in groups[beside.id].iter(f"{SVG}g")}
    glyphs = [(group, box) for group in staff.iter(f"{SVG}g") if group.get("class") in GLYPHS and (box := _box(group))]
    for group, box in glyphs:
        if id(group) not in moving:
            continue
        moved = Rect(box.left + shift, box.top, box.right + shift, box.bottom)
        for other, still in glyphs:
            beside_kind = partner.get(id(other))
            meant = group.get("class") == "note" and beside_kind in ("note", "stem") or group.get("class") == "stem" and beside_kind == "note"
            if id(other) not in moving and not meant and moved.meets(still):
                return False
    return True


def _onto_a_sign(signs: list[Rect], staff: ET.Element, sound: Sound, shift: float) -> bool:
    moving = next(group for group in staff.iter(f"{SVG}g") if group.get("id") == sound.id)
    parts = [box for group in moving.iter(f"{SVG}g") if group.get("class") in GLYPHS and (box := _box(group))]
    return any(Rect(box.left + shift, box.top, box.right + shift, box.bottom).meets(sign) and not box.meets(sign) for box in parts for sign in signs)


def within(svg: str, id: str, change: Callable[[str], str]) -> str:
    start, end = _ends(svg, id)
    return svg[:start] + change(svg[start:end]) + svg[end:]


def _ends(svg: str, id: str) -> tuple[int, int]:
    start = re.search(rf'<g id="{re.escape(id)}"[^>]*>', svg)
    depth = 1
    for tag in re.compile(r"<(/?)g\b[^>]*?(/?)>").finditer(svg, start.end()):
        depth += -1 if tag.group(1) else not tag.group(2)
        if not depth:
            return start.start(), tag.end()
    return start.start(), len(svg)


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
        notes = [note for note in child.iter(f"{SVG}g") if note.get("class") == "note" and note.get("id") in events and note.get("visibility") != "hidden"]
        heads = [box for note in notes if (box := _box(note))]
        if heads:
            first = events[notes[0].get("id")]
            yield Sound(child.get("id"), layer, first.onset, first.duration, heads, _stem(child), grouped, [note.get("id") for note in notes])


def _stem(group: ET.Element) -> Rect | None:
    return next((box for part in group.iter(f"{SVG}g") if part.get("class") == "stem" and (box := _box(part))), None)


def _stacked(one: Sound, other: Sound) -> bool:
    touching = [(head, near) for head in one.heads for near in other.heads if head.meets(near, -TOUCH / 2) and abs(head.left - near.left) > SAME_PLACE]
    if touching and not all(abs(abs(head.middle - near.middle) - A_STEP) < A_STEP / 2 and abs(head.left - near.left) >= BESIDE * (head.right - head.left)
                            for head, near in touching):
        return True
    return bool(one.stem and other.stem and one.stem_up == other.stem_up and SAME_PLACE < abs(one.stem.left - other.stem.left) < STEMS_APART
                and one.stem.top < other.stem.bottom and other.stem.top < one.stem.bottom)
