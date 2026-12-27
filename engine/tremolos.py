from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from fractions import Fraction

from engine.broken_marks import number, timed

MOST_STROKES = 4
KINDS = "start", "stop"
COLOUR = re.compile(r"#7A3E(\d)([01])")
TWICE = {"whole": "breve", "half": "whole", "quarter": "half", "eighth": "quarter", "16th": "eighth", "32nd": "16th"}


def mark_tremolos(root: ET.Element) -> None:
    for note in root.iter("note"):
        note.attrib.pop("color", None)
    for part in root.findall("part"):
        for _, first, second, strokes, _ in pairs_of_notes(part):
            for staff in (staff for note in (*first, *second) for staff in note.findall("staff")):
                staff.text = first[0].findtext("staff")
            for notes, kind in zip((first, second), KINDS):
                for note in notes:
                    note.set("color", colour_of(strokes, kind))


def colour_of(strokes: int, kind: str) -> str:
    return f"#7A3E{strokes}{KINDS.index(kind)}"


def strokes_and_kind(colour: str | None) -> tuple[int, str] | None:
    found = COLOUR.fullmatch(colour or "")
    return (int(found[1]), KINDS[int(found[2])]) if found else None


def write_marked_tremolos(root: ET.Element) -> None:
    for note in root.iter("note"):
        found = strokes_and_kind(note.get("color"))
        if not found:
            continue
        for coloured in note.iter():
            coloured.attrib.pop("color", None)
        for beam in note.findall("beam"):
            note.remove(beam)
        kind = note.find("type")
        kind.text = TWICE[kind.text]
        after = max(at for at, child in enumerate(note) if child.tag in ("type", "dot", "accidental")) + 1
        note.insert(after, ET.fromstring("<time-modification><actual-notes>2</actual-notes><normal-notes>1</normal-notes></time-modification>"))
        if note.find("chord") is None:
            notations = note.find("notations")
            if notations is None:
                notations = ET.SubElement(note, "notations")
            ET.SubElement(ET.SubElement(notations, "ornaments"), "tremolo", type=found[1]).text = str(found[0])


def pairs_of_notes(part: ET.Element) -> list[tuple[ET.Element, list[ET.Element], list[ET.Element], int, Fraction]]:
    found, before, together = [], {}, []
    for bar, note, _, divisions in timed(part.findall("measure")):
        if note.tag != "note" or note.find("grace") is not None:
            continue
        if note.find("chord") is not None:
            together.append(note)
            continue
        voice, together = note.findtext("voice"), [note]
        sign = note.find("notations/ornaments/tremolo")
        first_bar, first = before.get(voice, (None, []))
        before[voice] = bar, together
        started = next((mark for other in first for mark in other.findall("notations/ornaments/tremolo") if mark.get("type") == "start"), None)
        if sign is None or sign.get("type") != "stop" or started is None or first_bar is not bar:
            continue
        strokes = int(number(started.text))
        length = divisions / 2**strokes
        whole = number(first[0].findtext("duration")) + number(note.findtext("duration"))
        if 1 <= strokes <= MOST_STROKES and whole % (2 * length) == 0:
            found.append((bar, first, together, strokes, length))
    return found
