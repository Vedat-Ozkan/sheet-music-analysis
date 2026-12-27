from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from fractions import Fraction
from itertools import count, groupby
from operator import attrgetter

from engine.broken_marks import Tone, number, timed

Tie = tuple[ET.Element, ET.Element | None]
Slur = tuple[ET.Element, ET.Element, str | None]
NamedSlur = tuple[str, str, str | None]
SEMITONES = dict(zip("CDEFGAB", (0, 2, 4, 5, 7, 9, 11)))


@dataclass(eq=False)
class SlurEnd:
    sign: ET.Element
    note: ET.Element
    notations: ET.Element
    bar: int
    onset: Fraction
    order: int

    def __post_init__(self):
        self.begins, self.number = self.sign.get("type") == "start", self.sign.get("number", "1")
        self.staff, self.voice = self.note.findtext("staff", "1"), self.note.findtext("voice", "1")
        self.small = self.note.find("grace") is not None
        self.moment = self.onset, not self.small

    def before(self, other: SlurEnd) -> bool:
        return self.note is not other.note and self.moment <= other.moment


SlurPair = tuple[SlurEnd, SlurEnd]


@dataclass(eq=False)
class PlacedTone(Tone):
    order: int
    height: Fraction

    def beside(self, other: PlacedTone) -> tuple[bool, bool, int]:
        return self.staff != other.staff, self.voice != other.voice, other.order


def tied_notes(bars: list[ET.Element]) -> list[Tie]:
    by_height = defaultdict(list)
    try:
        for tone in _tones(bars):
            by_height[tone.height].append(tone)
    except ValueError:
        return []
    ends = {first: last.note for same in by_height.values() for first, last in _joined(same).items()}
    return [(tone.note, ends.get(tone)) for same in by_height.values() for tone in same if tone.tied("start")]


def _joined(same: list[PlacedTone]) -> dict[PlacedTone, PlacedTone]:
    small = {tone for tone in same if tone.note.find("grace") is not None}
    starts, stops = ([tone for tone in same if tone.tied(side)] for side in ("start", "stop"))
    ends: dict[PlacedTone, PlacedTone] = {}
    for first in starts:
        at_once = [tone for tone in same if tone.onset == first.onset and tone.order > first.order] if first in small else []
        if at_once:
            ends[first] = min(at_once, key=first.beside)
    waiting = [tone for tone in starts if tone not in ends]
    free = set(stops)
    pairs = [(first, last) for first in waiting for last in stops if last.onset > first.onset and last.bar <= first.bar + 1]
    for first, last in sorted(pairs, key=lambda pair: (pair[1].onset != pair[0].end, pair[1].onset - pair[0].onset, pair[0].beside(pair[1]))):
        if first not in ends and last in free:
            ends[first] = last
            free.remove(last)
    return ends


def _tones(bars: list[ET.Element]) -> list[PlacedTone]:
    places = {bar: place for place, bar in enumerate(bars)}
    tones = []
    for order, (bar, note, onset, divisions) in enumerate(timed(bars)):
        step, alter, octave = (note.findtext(f"pitch/{part}") or note.findtext(f"unpitched/display-{part}") for part in ("step", "alter", "octave"))
        if note.tag != "note" or step not in SEMITONES:
            continue
        height = SEMITONES[step] + number(alter) + 12 * number(octave)
        length = number(note.findtext("duration")) / divisions if note.find("grace") is None else 0
        tones.append(PlacedTone(note, places[bar], onset, onset + length, order, height))
    return tones


def join_slurs(bars: list[ET.Element]) -> bool:
    try:
        ends = slur_ends(bars)
    except ValueError:
        return False
    pairs = _joined_in_the_order_of_the_file(ends)
    joined = {end for pair in pairs for end in pair}
    pairs += joined_by_time([end for end in ends if end not in joined], lambda first, last: (first.bar, first.staff) == (last.bar, last.staff))
    return keep_slurs(ends, pairs)


def slur_ends(bars: list[ET.Element]) -> list[SlurEnd]:
    places = {bar: place for place, bar in enumerate(bars)}
    found = [(sign, note, notations, places[bar], onset) for bar, note, onset, _ in timed(bars) if note.tag == "note"
             for notations in note.iterfind("notations") for sign in notations.iterfind("slur") if sign.get("type") in ("start", "stop")]
    return [SlurEnd(*end, order) for order, end in enumerate(found)]


def _joined_in_the_order_of_the_file(ends: list[SlurEnd]) -> list[SlurPair]:
    begun, pairs = defaultdict(list), []
    for _, bar in groupby(ends, key=lambda end: end.bar):
        ended = defaultdict(list)
        for end in bar:
            waiting, own = (ended, begun) if end.begins else (begun, ended)
            fitting = [other for other in waiting[end.number] if (end.before(other) if end.begins else other.before(end))]
            if not fitting:
                own[end.number].append(end)
                continue
            other = fitting[0 if end.begins else -1]
            waiting[end.number].remove(other)
            pairs.append((end, other) if end.begins else (other, end))
    return pairs


def joined_by_time(ends: list[SlurEnd], fits: Callable[[SlurEnd, SlurEnd], bool]) -> list[SlurPair]:
    begun: list[SlurEnd] = []
    pairs = []
    for end in sorted(ends, key=attrgetter("moment")):
        if end.begins:
            begun.append(end)
        elif fitting := [first for first in begun if first.before(end) and (first.small or first.onset < end.onset) and fits(first, end)]:
            first = max(fitting, key=lambda first: (first.staff == end.staff, first.voice == end.voice, first.moment, first.order))
            begun.remove(first)
            pairs.append((first, end))
    return pairs


def keep_slurs(ends: list[SlurEnd], pairs: list[SlurPair]) -> bool:
    numbers: dict[SlurEnd, str] = {}
    sounding: list[tuple[int, int]] = []
    for pair in sorted(pairs, key=lambda pair: min(end.order for end in pair)):
        opens, closes = sorted(end.order for end in pair)
        sounding = [(end, number) for end, number in sounding if end > opens]
        number = min(set(range(1, len(sounding) + 2)) - {number for _, number in sounding})
        sounding.append((closes, number))
        numbers |= dict.fromkeys(pair, str(number))
    for end in ends:
        if end in numbers:
            end.sign.set("number", numbers[end])
        else:
            end.notations.remove(end.sign)
    return any(numbers.get(end) != end.number for end in ends)


def take_slurs_on_rests(bars: list[ET.Element]) -> list[Slur]:
    try:
        placed = [(note, onset) for _, note, onset, _ in timed(bars) if note.tag == "note"]
        joined = _joined_in_the_order_of_the_file(slur_ends(bars))
    except ValueError:
        return []
    heard = {(onset, note.findtext("staff", "1")): note for note, onset in placed
             if note.find("rest") is None and note.find("grace") is None and note.get("print-object") != "no"}
    seen = {note: heard.get((onset, note.findtext("staff", "1")), note) if note.get("print-object") == "no" else note for note, onset in placed}
    found = []
    for first, last in joined:
        if first.note.find("rest") is not None or last.note.find("rest") is not None:
            begins, ends = seen[first.note], seen[last.note]
            found.append((begins, ends, first.sign.get("placement") if begins.find("rest") is None or ends.find("rest") is not None else None))
            for end in (first, last):
                end.notations.remove(end.sign)
    return found


def slurs_by_name(slurs: list[Slur]) -> list[NamedSlur]:
    return [(first.get("id"), last.get("id"), side) for first, last, side in slurs]


def place_slurs(mei: str, slurs: list[NamedSlur]) -> str:
    drawn = set(re.findall(r'<(?:note|rest|space|mRest|mSpace)\b[^>]*\bxml:id="([^"]+)"', mei)) if slurs else set()
    signs = defaultdict(list)
    for first, last, side in slurs:
        if {first, last} <= drawn:
            signs[first].append(f'<slur startid="#{first}" endid="#{last}"' + (f' curvedir="{side}"' if side else "") + " />")

    def with_its_slurs(bar: re.Match) -> str:
        return bar[0] + "".join(sign for name in re.findall(r'\bxml:id="([^"]+)"', bar[0]) for sign in signs.get(name, []))

    return re.sub(r"<measure\b.*?(?=</measure>)", with_its_slurs, mei, flags=re.S) if slurs else mei


def name_notes(root: ET.Element, notes: Iterable[ET.Element]) -> None:
    taken = {element.get("id") for element in root.iter()}
    names = (name for serial in count(1) if (name := f"named-note-{serial}") not in taken)
    for note in notes:
        note.set("id", note.get("id") or next(names))


def ends_by_name(tied: list[Tie]) -> dict[str, str | None]:
    return {first.get("id"): last.get("id") if last is not None else None for first, last in tied}


def place_ties(mei: str, ends: dict[str, str | None]) -> str:
    drawn = set(re.findall(r'<note\b[^>]*\bxml:id="([^"]+)"', mei))

    def ended(tie: re.Match) -> str:
        first = re.search(r'\bstartid="#([^"]+)"', tie[0])
        if not first or first[1] not in ends:
            return tie[0]
        end = f' endid="#{ends[first[1]]}"' if ends[first[1]] in drawn else ""
        return re.sub(r'\s*\bendid="[^"]*"', "", tie[0]).removesuffix("/>").rstrip() + f"{end} />"

    return re.sub(r"<tie\b[^>]*/>", ended, mei)
