from __future__ import annotations

import copy
import math
import xml.etree.ElementTree as ET
from fractions import Fraction

from engine.broken_marks import number
from engine.tremolos import pairs_of_notes

SHORT_NOTES = {1: "eighth", 2: "16th", 3: "32nd", 4: "64th"}
OF_THE_LONG_NOTE = {"tie", "dot", "time-modification", "beam", "notations", "lyric", "accidental"}
TIMES = {"divisions", "duration", "offset"}


def write_out_tremolos(root: ET.Element) -> bool:
    pairs = [(bar, first, second, SHORT_NOTES[strokes], length) for part in root.findall("part") for bar, first, second, strokes, length in pairs_of_notes(part)]
    finer = math.lcm(*(length.denominator for *_, length in pairs))
    if finer > 1:
        for time in root.iter():
            if time.tag in TIMES and time.text:
                time.text = str(number(time.text) * finer)
    for bar, first, second, kind, length in pairs:
        _write_out(bar, first, second, kind, length * finer)
    return bool(pairs)


def _write_out(bar: ET.Element, first: list[ET.Element], second: list[ET.Element], kind: str, length: Fraction) -> None:
    place = list(bar).index(first[0])
    last = int((number(first[0].findtext("duration")) + number(second[0].findtext("duration"))) / length) - 1
    struck = [_short(note, kind, length, stroke == 0, stroke == last)
              for stroke in range(last + 1) for note in (second if stroke % 2 else first)]
    for note in [*first, *second]:
        bar.remove(note)
    bar[place:place] = struck


def _short(note: ET.Element, kind: str, length: Fraction, opens: bool, closes: bool) -> ET.Element:
    note = copy.deepcopy(note)
    for child in list(note):
        if child.tag in OF_THE_LONG_NOTE and not (child.tag == "tie" and {"stop": opens, "start": closes}.get(child.get("type"))):
            note.remove(child)
    note.find("type").text, note.find("duration").text = kind, str(length)
    return note
