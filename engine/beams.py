from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from itertools import groupby

from engine.score import is_compound, musicxml_meter, musicxml_unit

FLAGS = {"eighth": 1, "16th": 2, "32nd": 3, "64th": 4, "128th": 5}
AFTER_BEAM = {"notations", "lyric", "play", "listen"}
BEAT = Fraction(1)


@dataclass(eq=False)
class Beamed:
    note: ET.Element
    onset: Fraction
    length: Fraction
    flags: int
    tuplet: int | None

    @property
    def plain_eighth(self) -> bool:
        return self.flags == 1 and self.length == Fraction(1, 2)


def write_beams(notes: list[ET.Element], meter: tuple[int, int], onset: Fraction, divisions: Fraction) -> None:
    for run in _runs(notes, onset, divisions):
        for group in _groups(run, meter):
            if len(group) > 1:
                _write(group)


def beam_score(root: ET.Element) -> None:
    for part in root.findall("part"):
        divisions, meter, reached = Fraction(1), (4, 4), Fraction(0)
        for number, bar in enumerate(part.findall("measure")):
            divisions = musicxml_unit(bar.findtext("attributes/divisions")) or divisions
            meter = musicxml_meter(bar.find("attributes/time")) or meter
            stretches: list[tuple[Fraction, list[ET.Element]]] = []
            latest: dict[str, tuple[Fraction, list[ET.Element]]] = {}
            cursor = end = Fraction(0)
            for element in bar:
                length = Fraction(element.findtext("duration") or 0) / divisions
                if element.tag == "backup":
                    cursor -= length
                elif element.tag == "forward":
                    cursor += length
                elif element.tag == "note" and element.find("chord") is None:
                    voice = element.findtext("voice", "1")
                    ends, notes = latest.get(voice, (None, []))
                    if ends != cursor:
                        notes = []
                        stretches.append((cursor, notes))
                    notes.append(element)
                    cursor += length
                    latest[voice] = cursor, notes
                end = max(end, cursor)
            whole = Fraction(4 * meter[0], meter[1])
            begins = max(whole - end, 0) if number == 0 else reached if bar.get("implicit") == "yes" else 0
            for start, notes in stretches:
                write_beams(notes, meter, begins + start, divisions)
            reached = (begins + end) % whole


def beam_anew(root: ET.Element) -> None:
    for note in root.iter("note"):
        for beam in note.findall("beam"):
            note.remove(beam)
    beam_score(root)


def _runs(notes: list[ET.Element], onset: Fraction, divisions: Fraction) -> Iterator[list[Beamed]]:
    run: list[Beamed] = []
    tuplets, inside = 0, []
    for note in notes:
        if note.find("chord") is not None or note.find("grace") is not None:
            continue
        length = Fraction(note.findtext("duration") or 0) / divisions
        for _ in note.findall("notations/tuplet[@type='start']"):
            tuplets += 1
            inside.append(tuplets)
        tuplet = (inside[-1] if inside else 0) if note.find("time-modification") is not None else None
        flags = FLAGS.get(note.findtext("type"), 0)
        beamable = flags and note.find("rest") is None and note.find("beam") is None
        if run and (not beamable or tuplet != run[-1].tuplet):
            yield run
            run = []
        if beamable:
            run.append(Beamed(note, onset, length, flags, tuplet))
        onset += length
        for _ in note.findall("notations/tuplet[@type='stop']"):
            inside = inside[:-1]
    if run:
        yield run


def _groups(run: list[Beamed], meter: tuple[int, int]) -> Iterator[list[Beamed]]:
    if run[0].tuplet is not None:
        yield run
        return
    count, unit = meter
    if unit >= 8:
        yield from _by_units(run, count, unit)
        return
    for group in _split(run, _eighths_together(meter)):
        looks_like_six_eight = meter == (3, 4) and len(group) == 3
        if all(note.plain_eighth for note in group) and not looks_like_six_eight:
            yield group
        else:
            yield from _split(group, BEAT)


def _eighths_together(meter: tuple[int, int]) -> Fraction:
    count, unit = meter
    if unit == 4 and count % 3 == 0:
        return 3 * BEAT
    return 2 * BEAT if unit == 2 or meter == (4, 4) else BEAT


def _by_units(run: list[Beamed], count: int, unit: int) -> Iterator[list[Beamed]]:
    size = 3 if count == 3 or is_compound(count, unit) else 2
    last = max(count // size - 1, 0)
    for _, group in groupby(run, lambda note: min(note.onset // Fraction(4 * size, unit), last)):
        yield list(group)


def _split(run: list[Beamed], span: Fraction) -> Iterator[list[Beamed]]:
    for _, group in groupby(run, lambda note: note.onset // span):
        yield list(group)


def _write(group: list[Beamed]) -> None:
    for level in range(1, max(note.flags for note in group) + 1):
        for joined, stretch in groupby(range(len(group)), lambda place: group[place].flags >= level):
            places = list(stretch)
            if not joined:
                continue
            for place in places:
                _mark(group[place].note, level, _kind(group, place, places))


def _kind(group: list[Beamed], place: int, places: list[int]) -> str:
    if len(places) > 1:
        return "begin" if place == places[0] else "end" if place == places[-1] else "continue"
    note = group[place]
    starts_a_pair = place == 0 or note.onset % (2 * note.length) == 0
    return "forward hook" if starts_a_pair and place < len(group) - 1 else "backward hook"


def _mark(note: ET.Element, level: int, kind: str) -> None:
    beam = ET.Element("beam", number=str(level))
    beam.text = kind
    note.insert(next((i for i, child in enumerate(note) if child.tag in AFTER_BEAM), len(note)), beam)
