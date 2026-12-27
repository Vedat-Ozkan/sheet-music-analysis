from __future__ import annotations

import copy
import math
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction

from engine.beams import beam_score
from engine.score import musicxml_meter, musicxml_unit

NOTE_TYPES = ("breve", "whole", "half", "quarter", "eighth", "16th", "32nd", "64th", "128th")
WRITTEN = {Fraction(8, 2**power) * (2 - Fraction(1, 2**dots)): (kind, dots) for power, kind in enumerate(NOTE_TYPES) for dots in range(3)}
NORMAL_NOTES = {1: 1, 3: 2, 5: 4, 7: 4}
MAXIMA = 32


@dataclass
class Piece:
    length: Fraction
    written: Fraction
    actual: int = 1


def one_division(part: ET.Element) -> bool:
    units = [int(unit) for element in part.findall("measure/attributes/divisions") if (unit := musicxml_unit(element.text))]
    if len(set(units)) < 2 or 0 in units:
        return False
    common = math.lcm(*units)
    current = units[0]
    for measure in part.iter("measure"):
        for element in measure:
            divisions = element.find("divisions") if element.tag == "attributes" else None
            if divisions is not None and (unit := musicxml_unit(divisions.text)):
                current = int(unit)
                divisions.text = str(common)
            for length in element.findall("duration") + list(element.iter("offset")):
                if length.text:
                    length.text = str(round(float(length.text) * common / current))
    return True


def write_types(root: ET.Element) -> bool:
    written = [_write_types_in(part) for part in root.findall("part")]
    if any(written) and root.find(".//beam") is None:
        beam_score(root)
    return any(written)


def mark_rests_that_fill_the_bar(root: ET.Element) -> bool:
    return any([_mark_rests_that_fill_the_bar_in(part) for part in root.findall("part")])


def _mark_rests_that_fill_the_bar_in(part: ET.Element) -> bool:
    divisions, changed = Fraction(1), False
    for bar in part.findall("measure"):
        divisions = musicxml_unit(bar.findtext("attributes/divisions")) or divisions
        voices = Counter(note.findtext("voice", "1") for note in bar.findall("note"))
        for note in bar.findall("note"):
            if (note.find("rest") is not None and note.findtext("type") == "whole" and note.find("dot") is None and note.find("time-modification") is None
                    and voices[note.findtext("voice", "1")] == 1 and Fraction(note.findtext("duration") or 0) != 4 * divisions):
                note.find("rest").set("measure", "yes")
                changed = True
    return changed


def write_halved_notes(root: ET.Element) -> bool:
    if root.find(".//tuplet") is not None or root.find(".//tremolo") is not None:
        return False
    halved = [(note.find("type"), note) for note in root.iter("note") if note.findtext("type") in NOTE_TYPES[:-1]
              and (note.findtext("time-modification/actual-notes"), note.findtext("time-modification/normal-notes")) == ("2", "1")]
    for kind, note in halved:
        kind.text = NOTE_TYPES[NOTE_TYPES.index(kind.text) + 1]
        note.remove(note.find("time-modification"))
    return bool(halved)


def _write_types_in(part: ET.Element) -> bool:
    divisions, bar_length, changed = Fraction(1), None, False
    for bar in part.findall("measure"):
        divisions = musicxml_unit(bar.findtext("attributes/divisions")) or divisions
        if meter := musicxml_meter(bar.find("attributes/time")):
            bar_length = Fraction(4 * meter[0], meter[1])
        tuplet, tuplet_end = [], None
        for onset, chord in list(_chords(bar, divisions)):
            first = chord[0]
            length = Fraction(first.findtext("duration") or 0) / divisions
            if first.find("type") is not None or length > MAXIMA or _rests_for_the_whole_bar(first, length, bar_length):
                continue
            if first.find("grace") is not None:
                _write_type(chord, Fraction(1, 2))
                changed = True
                continue
            ratio = first.find("time-modification")
            pieces = list(_pieces(onset, length)) if ratio is None else [_piece_in_tuplet(ratio, length)]
            if not all(pieces):
                continue
            changed = True
            if onset != tuplet_end:
                tuplet = []
            tuplet_end = onset + length
            for piece, notes in zip(pieces, _split(bar, chord, pieces, divisions)):
                _write_type(notes, piece.written)
                if piece.actual == 1:
                    continue
                _write_ratio(notes, piece.actual)
                tuplet.append((piece.length, notes[0]))
                if _odd_part(sum(length for length, _ in tuplet)) == 1:
                    _mark_tuplet(tuplet)
                    tuplet = []
    return changed


def _chords(bar: ET.Element, divisions: Fraction) -> Iterator[tuple[Fraction, list[ET.Element]]]:
    cursor = onset = Fraction(0)
    chord: list[ET.Element] = []
    for element in bar:
        length = Fraction(element.findtext("duration") or 0) / divisions
        if element.tag == "note" and element.find("chord") is not None and chord:
            chord.append(element)
            continue
        if element.tag not in {"note", "backup", "forward"}:
            continue
        if chord:
            yield onset, chord
        onset, chord = cursor, [element] if element.tag == "note" else []
        cursor += -length if element.tag == "backup" else length
    if chord:
        yield onset, chord


def _rests_for_the_whole_bar(note: ET.Element, length: Fraction, bar_length: Fraction | None) -> bool:
    rest = note.find("rest")
    return rest is not None and (rest.get("measure") == "yes" or length == bar_length)


def _piece_in_tuplet(ratio: ET.Element, length: Fraction) -> Piece | None:
    actual, normal = (musicxml_unit(ratio.findtext(notes)) for notes in ("actual-notes", "normal-notes"))
    written = length * actual / normal if actual and normal else None
    return Piece(length, written) if written in WRITTEN else None


def _odd_part(length: Fraction) -> int:
    return length.denominator // (length.denominator & -length.denominator)


def _pieces(onset: Fraction, length: Fraction) -> Iterator[Piece | None]:
    actual = math.lcm(_odd_part(onset), _odd_part(length))
    if actual not in NORMAL_NOTES:
        actual = _odd_part(length)
    if actual not in NORMAL_NOTES:
        yield None
        return
    stretch = Fraction(actual, NORMAL_NOTES[actual])
    written = length * stretch
    if written in WRITTEN and (actual == 1 or length <= 1 or length < 2 and WRITTEN[written][1] == 0):
        yield Piece(length, written, actual)
        return
    end = onset + length
    beats = [beat for beat in (math.ceil(onset), math.floor(end)) if onset < beat < end]
    if beats:
        places = sorted({onset, *beats, end})
        for start, stop in zip(places, places[1:]):
            yield from _pieces(start, stop - start)
        return
    longest = max((value for value in WRITTEN if value < written), default=None)
    if longest is None:
        yield None
        return
    yield Piece(longest / stretch, longest, actual)
    yield from _pieces(onset + longest / stretch, length - longest / stretch)


def _split(bar: ET.Element, chord: list[ET.Element], pieces: list[Piece], divisions: Fraction) -> list[list[ET.Element]]:
    chords = [chord] + [copy.deepcopy(chord) for _ in pieces[1:]]
    if len(chords) == 1:
        return chords
    place = list(bar).index(chord[-1]) + 1
    bar[place:place] = [note for following in chords[1:] for note in following]
    for number, (piece, notes) in enumerate(zip(pieces, chords)):
        for note in notes:
            note.find("duration").text = str(piece.length * divisions)
            ties = {tie.get("type") for tie in [*note.findall("tie"), *note.findall("notations/tied")]}
            for tie in note.findall("tie"):
                note.remove(tie)
            notations = note.find("notations")
            for tied in note.findall("notations/tied"):
                notations.remove(tied)
            if number:
                for extra in note.findall("notations") + note.findall("lyric") + note.findall("accidental"):
                    note.remove(extra)
            if note.find("rest") is not None:
                continue
            if number or "stop" in ties:
                _write_tie(note, "stop")
            if number < len(pieces) - 1 or "start" in ties:
                _write_tie(note, "start")
    return chords


def _notations(note: ET.Element) -> ET.Element:
    found = note.find("notations")
    return found if found is not None else ET.SubElement(note, "notations")


def _write_tie(note: ET.Element, kind: str) -> None:
    ET.SubElement(note, "tie", type=kind)
    ET.SubElement(_notations(note), "tied", type=kind)


def _write_type(chord: list[ET.Element], written: Fraction) -> None:
    kind, dots = WRITTEN[written]
    for note in chord:
        for stated in note.findall("type") + note.findall("dot"):
            note.remove(stated)
        ET.SubElement(note, "type").text = kind
        for _ in range(dots):
            ET.SubElement(note, "dot")


def _write_ratio(chord: list[ET.Element], actual: int) -> None:
    for note in chord:
        ratio = ET.SubElement(note, "time-modification")
        ET.SubElement(ratio, "actual-notes").text = str(actual)
        ET.SubElement(ratio, "normal-notes").text = str(NORMAL_NOTES[actual])


def _mark_tuplet(tuplet: list[tuple[Fraction, ET.Element]]) -> None:
    for (_, note), kind in ((tuplet[0], "start"), (tuplet[-1], "stop")):
        ET.SubElement(_notations(note), "tuplet", type=kind, number="1")
