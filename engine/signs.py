from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from itertools import groupby
from math import inf, isfinite

SIGNS = {-3: "triple-flat", -2: "flat-flat", -1: "flat", 0: "natural", 1: "sharp", 2: "double-sharp", 3: "triple-sharp"}
AFTER_SIGN = {"time-modification", "stem", "notehead", "notehead-text", "staff", "beam", "notations", "lyric", "play", "listen"}
CLEFS_WITHOUT_SIGNS = {"percussion", "TAB"}
OCTAVES = {"8": 1, "15": 2, "22": 3}
SHARPS, FLATS = "FCGDAEB", "BEADGCF"


@dataclass
class Staff:
    signature: dict[str, int] = field(default_factory=dict)
    takes_signs: bool = True
    octaves_up: int = 0


@dataclass(eq=False)
class Sounding:
    note: ET.Element
    time: tuple[float, float]
    line: tuple[str, str, int]
    alter: float
    in_key: int

    @property
    def printed(self) -> bool:
        return self.note.find("accidental") is not None

    @property
    def pitch(self) -> tuple[str, str, float]:
        return self.line[1], self.note.findtext("pitch/octave"), self.alter

    def tied(self, side: str) -> bool:
        return any(tie.get("type") == side for tie in self.note.findall("tie") + self.note.findall("notations/tied"))


def write_signs(bars: list[ET.Element]) -> bool:
    staves: dict[str, Staff] = {}
    tied_in_bar: dict[tuple[str, str, float], int] = {}
    written = False
    for number, bar in enumerate(bars):
        altered: dict[tuple[str, str, int], float] = {}
        for _, together in groupby(sorted(_sounding(bar, staves), key=lambda found: found.time), key=lambda found: found.time):
            notes = list(together)
            altered |= {found.line: found.alter for found in notes if found.printed}
            held = [found for found in notes if found.tied("stop") and tied_in_bar.get(found.pitch, number - 2) >= number - 1]
            tied_in_bar |= {found.pitch: number for found in notes if found.tied("start")}
            on_one_line = {line for line, count in Counter(line for line, _ in {(found.line, found.alter) for found in notes}).items() if count > 1}
            for found in notes:
                if found.printed or found in held:
                    continue
                if found.alter in SIGNS and (found.line in on_one_line or found.alter != altered.get(found.line, found.in_key)):
                    _write(found)
                    written = True
                altered[found.line] = found.alter
    return written


def _sounding(bar: ET.Element, staves: dict[str, Staff]) -> list[Sounding]:
    found = []
    cursor = onset = 0.0
    graces = 0
    for element in bar:
        if element.tag in {"backup", "forward"}:
            cursor += _number(element, "duration") * (-1 if element.tag == "backup" else 1)
        elif element.tag == "attributes":
            _read_attributes(element, staves)
        elif element.tag == "direction":
            for shift in element.findall("direction-type/octave-shift"):
                size = OCTAVES.get(shift.get("size", "8"), 0)
                _staff(staves, element.findtext("staff", "1")).octaves_up = {"down": size, "up": -size}.get(shift.get("type"), 0)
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
            line = number, step, int(_number(element, "pitch/octave")) - staff.octaves_up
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
