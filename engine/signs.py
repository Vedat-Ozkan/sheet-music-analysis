from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from itertools import groupby
from math import inf, isfinite

from engine.octave_lines import OctaveLine, octave_lines

SIGNS = {-3: "triple-flat", -2: "flat-flat", -1: "flat", 0: "natural", 1: "sharp", 2: "double-sharp", 3: "triple-sharp"}
ALTERS = {name: alter for alter, name in SIGNS.items()}
AFTER_SIGN = {"time-modification", "stem", "notehead", "notehead-text", "staff", "beam", "notations", "lyric", "play", "listen"}
CLEFS_WITHOUT_SIGNS = {"percussion", "TAB"}
SHARPS, FLATS = "FCGDAEB", "BEADGCF"


@dataclass
class Staff:
    signature: dict[str, int] = field(default_factory=dict)
    takes_signs: bool = True


@dataclass(eq=False)
class Sounding:
    note: ET.Element
    time: tuple[float, float]
    line: tuple[str, str, int]
    alter: float
    in_key: int

    @property
    def printed(self) -> bool:
        return self.note.find("accidental") is not None or self.note.find("notations/accidental-mark") is not None

    @property
    def is_grace(self) -> bool:
        return self.time[1] != inf

    @property
    def pitch(self) -> tuple[str, str, float]:
        return self.line[1], self.note.findtext("pitch/octave"), self.alter

    def tied(self, side: str) -> bool:
        return any(tie.get("type") == side for tie in self.note.findall("tie") + self.note.findall("notations/tied"))


def hidden(note: ET.Element) -> bool:
    return note.get("print-object") == "no" or note.findtext("notehead") == "none"


def set_unseen_graces_apart(root: ET.Element) -> bool:
    unseen = [note for bar in root.iter("measure") for chord in _chords(bar) if all(map(_unseen_grace, chord)) for note in chord]
    for note in unseen:
        note.set("print-object", "no")
        for mark in note.findall("chord") + note.findall("beam"):
            note.remove(mark)
    return bool(unseen)


def _chords(bar: ET.Element) -> list[list[ET.Element]]:
    chords: list[list[ET.Element]] = []
    for note in bar.findall("note"):
        if chords and note.find("chord") is not None:
            chords[-1].append(note)
        else:
            chords.append([note])
    return chords


def _unseen_grace(note: ET.Element) -> bool:
    return note.find("grace") is not None and (note.get("print-object") == "no" or note.findtext("notehead") == note.findtext("stem") == "none")


def drop_signs_of_hidden_notes(bars: list[ET.Element]) -> bool:
    signs = [(note, sign) for bar in bars for note in bar.findall("note") if hidden(note) for sign in note.findall("accidental")]
    for note, sign in signs:
        note.remove(sign)
    return bool(signs)


def write_signs(bars: list[ET.Element], lines: list[OctaveLine], on_hidden_notes: bool = True) -> bool:
    octaves_up = {note: line.octaves for line in lines for note in line.notes}
    staves: dict[str, Staff] = {}
    tied_in_bar: dict[tuple[str, str, float], int] = {}
    written = False
    for number, bar in enumerate(bars):
        altered: dict[tuple[str, str, int], float | None] = {}
        for _, together in groupby(sorted(_sounding(bar, staves, octaves_up), key=lambda found: found.time), key=lambda found: found.time):
            notes = list(together)
            seen = [found for found in notes if on_hidden_notes or not hidden(found.note)]
            altered |= {found.line: found.alter for found in seen if found.printed}
            held = [found for found in notes if found.tied("stop") and tied_in_bar.get(found.pitch, number - 2) >= number - 1]
            tied_in_bar |= {found.pitch: number for found in seen if found.tied("start")}
            on_one_line = _with_two_pitches(seen)
            for found in seen:
                if found.printed or found in held:
                    continue
                if found.alter in SIGNS and (found.line in on_one_line or found.alter != altered.get(found.line, found.in_key)):
                    _write(found)
                    written = True
                altered[found.line] = found.alter
            altered |= dict.fromkeys(_with_two_pitches([found for found in seen if found.printed]))
    return written


def alter_as_printed(bars: list[ET.Element], notes: set[ET.Element]) -> None:
    octaves_up = {note: line.octaves for line in octave_lines(bars) for note in line.notes}
    staves: dict[str, Staff] = {}
    held: dict[tuple[str, str], float] = {}
    for bar in bars:
        altered: dict[tuple[str, str, int], float] = {}
        for found in sorted(_sounding(bar, staves, octaves_up), key=lambda found: found.time):
            height = found.pitch[:2]
            sign = ALTERS.get(found.note.findtext("accidental"))
            if sign is not None:
                altered[found.line] = sign
            if found.note in notes:
                tied = held.get(height) if found.tied("stop") else None
                found.alter = next(alter for alter in (sign, tied, altered.get(found.line), found.in_key) if alter is not None)
                pitch = found.note.find("pitch")
                for unaltered in pitch.findall("alter"):
                    pitch.remove(unaltered)
                if found.alter:
                    written = ET.Element("alter")
                    written.text = str(int(found.alter))
                    pitch.insert(1, written)
            if found.tied("start"):
                held[height] = found.alter


def drop_repeated_signs(bars: list[ET.Element]) -> None:
    staves: dict[str, Staff] = {}
    for bar in bars:
        shown: dict[tuple[str, str, int], float | None] = {}
        for _, together in groupby(sorted(_sounding(bar, staves, {}), key=lambda found: found.time), key=lambda found: found.time):
            printed = [found for found in together if found.printed]
            on_one_line = _with_two_pitches(printed)
            for found in printed:
                if found.line not in on_one_line and shown.get(found.line) == found.alter:
                    for sign in found.note.findall("accidental"):
                        found.note.remove(sign)
            if printed and not printed[0].is_grace:
                shown |= {found.line: found.alter for found in printed} | dict.fromkeys(on_one_line)


def _with_two_pitches(notes: list[Sounding]) -> set[tuple[str, str, int]]:
    pitches = Counter(line for line, _ in {(found.line, found.alter) for found in notes})
    return {line for line, count in pitches.items() if count > 1}


def _sounding(bar: ET.Element, staves: dict[str, Staff], octaves_up: dict[ET.Element, int]) -> list[Sounding]:
    found = []
    cursor = onset = 0.0
    graces = 0
    for element in bar:
        if element.tag in {"backup", "forward"}:
            cursor += _number(element, "duration") * (-1 if element.tag == "backup" else 1)
        elif element.tag == "attributes":
            _read_attributes(element, staves)
        elif element.tag == "note":
            grace = element.find("grace") is not None
            if element.find("chord") is None:
                onset = cursor
                graces = graces + 1 if grace else 0
                if not grace:
                    cursor += _number(element, "duration")
            number = element.findtext("staff", "1")
            staff = _staff(staves, number)
            if element.find("pitch") is None or not staff.takes_signs:
                continue
            step = element.findtext("pitch/step", "")
            line = number, step, int(_number(element, "pitch/octave")) - octaves_up.get(element, 0)
            found.append(Sounding(element, (onset, graces or inf), line, _number(element, "pitch/alter"),
                                  staff.signature.get(step, 0)))
    return found


def _staff(staves: dict[str, Staff], number: str) -> Staff:
    if number not in staves:
        staves[number] = Staff(staves["all"].signature if "all" in staves else {})
    return staves[number]


def _read_attributes(attributes: ET.Element, staves: dict[str, Staff]) -> None:
    for key in attributes.findall("key"):
        fifths = int(_number(key, "fifths"))
        signature = dict.fromkeys(SHARPS[:max(fifths, 0)], 1) | dict.fromkeys(FLATS[:max(-fifths, 0)], -1)
        _staff(staves, key.get("number", "all")).signature = signature
        if key.get("number") is None:
            for staff in staves.values():
                staff.signature = signature
    for clef in attributes.findall("clef"):
        _staff(staves, clef.get("number", "1")).takes_signs = clef.findtext("sign") not in CLEFS_WITHOUT_SIGNS


def _number(element: ET.Element, path: str) -> float:
    try:
        value = float(element.findtext(path, "0"))
    except ValueError:
        return 0.0
    return value if isfinite(value) else 0.0


def _write(found: Sounding) -> None:
    sign = ET.Element("accidental")
    sign.text = SIGNS[int(found.alter)]
    place = next((i for i, child in enumerate(found.note) if child.tag in AFTER_SIGN), len(found.note))
    found.note.insert(place, sign)
