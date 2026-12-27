from __future__ import annotations

import re
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterator
from decimal import Decimal
from fractions import Fraction

from engine.errors import ScoreError
from engine.part_metres import filled_length, written_length
from engine.score import bar_length
from engine.signs import SIGNS

UNREADABLE = ("This file looks like MusicXML but its music could not be read. If it comes from a music program, exporting it again "
              "as MusicXML may work, and so may another copy of the score.")
TOO_LARGE = 10**9
MOST_STAVES = 99
HIGHEST_OCTAVE = 9
STEP_OF_THE_MIDDLE_LINE, OCTAVE_OF_THE_MIDDLE_LINE = "B", "4"
SIGN_WITHOUT_A_NUMBER = "-990099"
NUMBERS = {"divisions", "duration", "offset", "octave", "staves", "degree-value"}
PLACES = {"default-x", "default-y", "relative-x", "relative-y"}
BEFORE_STAVES = {"footnote", "level", "divisions", "key", "time"}
SPACES = " \t\r\n"
PLAIN = re.compile(r"\s*[-+]?[0-9]+(\.[0-9]+)?\s*", re.ASCII)
NUMBER = re.compile(r"[-+]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][-+]?[0-9]{1,2})?")
BRACKETED = re.compile(r"\(([^()]*)\)")
STARTS_ABOVE_ZERO = re.compile(r"\s*\+?0*[1-9]", re.ASCII)


class UnreadableNumbers(ScoreError):
    pass


def settle_numbers(root: ET.Element) -> bool:
    settled = [_settle_place(element, name) for element in root.iter() for name in PLACES & element.attrib.keys()]
    unit = None
    for part in root.findall("part"):
        settled += [_write(number, _plain(number.text) or number.text) for number in part.iter() if number.tag in NUMBERS]
        settled += _settle_units(part, unit)
        settled += _settle_notes_and_signs(part)
        settled.append(_declare_staves(part))
        settled += [_leave_out_unread_degrees(chord) for chord in part.iter("harmony")]
        unit = next((divisions.text for divisions in reversed(list(part.iter("divisions")))), unit)
    return any(settled)


def _plain(text: str | None) -> str | None:
    if text and len(text) < 10 and text.isascii() and text.isdigit():
        return text
    written = unicodedata.normalize("NFKC", text or "").strip().replace(",", ".")
    if not NUMBER.fullmatch(written) or abs(number := Decimal(written)) >= TOO_LARGE:
        return None
    return format(number.normalize(), "f")


def _whole(text: str | None) -> int | None:
    plain = _plain(text)
    return int(plain) if plain and "." not in plain else None


def _write(element: ET.Element, text: str | None) -> bool:
    if (element.text or "").strip(SPACES) == (text or "").strip(SPACES):
        return False
    element.text = text
    return True


def _settle_place(element: ET.Element, name: str) -> bool:
    written = element.attrib[name]
    if PLAIN.fullmatch(written):
        return False
    if place := _plain(written):
        element.set(name, place)
    else:
        del element.attrib[name]
    return True


def _settle_units(part: ET.Element, in_force: str | None) -> Iterator[bool]:
    for divisions, bars in _stretches(part):
        said = _plain(divisions.text)
        if said is None or Fraction(said) < 1:
            unit = _unit_of_the_notes(bars) or in_force
            if unit is None:
                raise UnreadableNumbers(UNREADABLE)
            yield _write(divisions, unit)
        in_force = divisions.text


def _stretches(part: ET.Element) -> Iterator[tuple[ET.Element, list[ET.Element]]]:
    divisions, bars = None, []
    for bar in part.findall("measure"):
        for found in bar.findall("attributes/divisions"):
            if divisions is not None:
                yield divisions, bars
            divisions, bars = found, []
        bars.append(bar)
    if divisions is not None:
        yield divisions, bars


def _unit_of_the_notes(bars: list[ET.Element]) -> str | None:
    units = Counter(Fraction(length) / written for bar in bars for note in bar.iter("note")
                    if note.find("rest") is None and (length := _plain(note.findtext("duration"))) and (written := written_length(note)))
    unit = max(units, key=units.get, default=Fraction(0))
    return str(unit) if unit >= 1 and unit.denominator == 1 else None


def _settle_notes_and_signs(part: ET.Element) -> Iterator[bool]:
    unit = Fraction(1)
    for bar in part.findall("measure"):
        for element in bar:
            if divisions := element.findtext("divisions") if element.tag == "attributes" else None:
                unit = Fraction(divisions)
            for length in element.iter("duration"):
                if _plain(length.text) is None:
                    yield _settle_unread_length(element, length, unit)
            for offset in element.iter("offset"):
                yield _write(offset, offset.text and (_plain(offset.text) or "0"))
            for octave in element.iter("octave"):
                yield _write(octave, str(int(Fraction(_plain(octave.text) or 0))))
            for placed in [*element.iter("rest"), *element.iter("unpitched")]:
                yield _settle_place_on_the_staff(placed)
            for sign in element.findall("accidental"):
                if not (sign.text or "").strip():
                    yield _write(sign, SIGNS.get(float(_plain(element.findtext("pitch/alter")) or 0)))
        for time in bar.findall("attributes/time"):
            for beats, beat_type in zip(time.findall("beats"), time.findall("beat-type")):
                yield _settle_time(beats, beat_type, filled_length(bar, unit))
        for staves in bar.findall("attributes/staves"):
            if not 0 < (_whole(staves.text) or 0) <= MOST_STAVES:
                yield _write(staves, _staves_of_the_notes(part))


def _settle_place_on_the_staff(placed: ET.Element) -> bool:
    step, octave = placed.find("display-step"), placed.find("display-octave")
    if octave is None or 0 <= Fraction(_plain(octave.text) or -1) <= HIGHEST_OCTAVE:
        return False
    if placed.tag == "rest":
        placed[:] = []
        return True
    return any([_write(octave, OCTAVE_OF_THE_MIDDLE_LINE), step is not None and _write(step, STEP_OF_THE_MIDDLE_LINE)])


def _settle_unread_length(element: ET.Element, length: ET.Element, unit: Fraction) -> bool:
    if element.tag == "note" and (written := written_length(element)):
        return _write(length, str(round(written * unit)))
    too_large = NUMBER.fullmatch((length.text or "").strip(SPACES))
    if element.tag in ("note", "backup", "forward") and (length.text or "").strip() and not too_large:
        raise UnreadableNumbers(UNREADABLE)
    return not too_large and _write(length, "0")


def _staves_of_the_notes(part: ET.Element) -> str:
    return str(max((staff for note in part.iter("note") if 0 < (staff := _whole(note.findtext("staff")) or 0) <= MOST_STAVES), default=1))


def _declare_staves(part: ET.Element) -> bool:
    opening, staves = part.find("measure/attributes"), _staves_of_the_notes(part)
    if staves == "1" or opening is None or part.find("measure/attributes/staves") is not None:
        return False
    declared = ET.Element("staves")
    declared.text = staves
    opening.insert(sum(sign.tag in BEFORE_STAVES for sign in opening), declared)
    return True


def _leave_out_unread_degrees(chord: ET.Element) -> bool:
    unread = [degree for degree in chord.findall("degree") if _whole(degree.findtext("degree-value")) is None]
    for degree in unread:
        chord.remove(degree)
    return bool(unread)


def mark_signs_without_a_number(root: ET.Element) -> bool:
    alone = [(chord, degree, number) for chord in root.iter("harmony") for degree in chord.findall("degree") for number in degree.findall("degree-value")
             if _whole(number.text) is None and _whole(degree.findtext("degree-alter")) in (-1, 1)]
    for chord, degree, number in alone:
        number.text = SIGN_WITHOUT_A_NUMBER
        after_the_others = list(chord).index(chord.findall("degree")[-1])
        chord.remove(degree)
        chord.insert(after_the_others, degree)
    return bool(alone)


def take_marks_from_signs(mei: str) -> str:
    return re.sub(r"<harm\b[^>]*>[^<]*", lambda name: re.sub(rf"(?<=[♯♭]){SIGN_WITHOUT_A_NUMBER}", "", name[0]), mei)


def _settle_time(beats: ET.Element, beat_type: ET.Element, full: Fraction) -> bool:
    units = [unit for unit in _readings(beat_type.text) if unit > 0]
    if not units:
        if STARTS_ABOVE_ZERO.match(beat_type.text or ""):
            return False
        raise UnreadableNumbers(UNREADABLE)
    signs = [(count, unit) for count in _readings(beats.text) for unit in units]
    if not signs:
        return _write(beat_type, str(units[0]))
    count, unit = next((sign for sign in signs if bar_length(*sign) == full), signs[0])
    return _write(beats, str(count)) | _write(beat_type, str(unit))


def _readings(text: str | None) -> list[int]:
    plain = unicodedata.normalize("NFKC", text or "")
    written = [BRACKETED.sub(" ", plain), *BRACKETED.findall(plain)]
    return [abs(number) for number in map(_whole, written) if number is not None]
