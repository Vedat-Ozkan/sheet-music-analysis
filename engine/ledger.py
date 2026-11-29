from __future__ import annotations

import xml.etree.ElementTree as ET
from itertools import groupby

from engine.score import LETTERS, MEI, XML_ID, ScoreIndex, _pitch, plain_name, spelled

LEDGER_LINES = 3
MIN_BARS = 2
KEYBOARDS = {"piano", "keyboard", "harpsichord", "organ"}
KEYBOARD_SOUNDS = range(24)
BOTTOM_LINE = {("G", "2"): 4 * 7 + 2, ("F", "4"): 2 * 7 + 4}
SIDE_NAMES = {"above": ("high above the {clef} staff", {"bass": "switch to treble clef", "treble": "write them an octave lower under an 8va sign"}),
              "below": ("far below the {clef} staff", {"bass": "write them an octave higher under an 8vb sign", "treble": "switch to bass clef"})}


def _clefs(root: ET.Element) -> dict[str, tuple[int, str] | None]:
    shapes = {element.get(XML_ID): element for element in root.iter(f"{MEI}clef")}
    current: dict[int, tuple[int, str] | None] = {}
    found = {}

    def read(element: ET.Element, staff: int) -> None:
        element = shapes.get((element.get("sameas") or "").lstrip("#"), element)
        key = (element.get("shape"), element.get("line"))
        shift = 7 if element.get("dis") == "8" and element.get("dis.place") == "above" else -7 if element.get("dis") == "8" else 0
        current[staff] = (BOTTOM_LINE[key] + shift, "treble" if key[0] == "G" else "bass") if key in BOTTOM_LINE else None

    for element in root.iter():
        if element.tag == f"{MEI}staffDef":
            for clef in element.iter(f"{MEI}clef"):
                read(clef, int(element.get("n", "1")))
            if element.get("clef.shape"):
                read(ET.Element("clef", shape=element.get("clef.shape"), line=element.get("clef.line", "")), int(element.get("n", "1")))
        elif element.tag == f"{MEI}measure":
            for staff in element.iter(f"{MEI}staff"):
                number = int(staff.get("n", "1"))
                opening = closing = current.get(number)
                for layer in staff.iter(f"{MEI}layer"):
                    current[number] = opening
                    for item in layer.iter():
                        if item.tag == f"{MEI}clef":
                            read(item, number)
                        elif item.tag == f"{MEI}note":
                            found[item.get(XML_ID)] = current.get(number)
                    if current.get(number) != opening:
                        closing = current.get(number)
                current[number] = closing
    return found


def _label(element: ET.Element) -> str:
    for label in element.findall(f"{MEI}label"):
        for line_break in label.iter(f"{MEI}lb"):
            line_break.text = " "
        if name := plain_name("".join(label.itertext())):
            return name
    return ""


def _part_names(root: ET.Element) -> dict[int, str]:
    names = {}
    for group in root.iter(f"{MEI}staffGrp"):
        outer = _label(group)
        for staff in group.findall(f"{MEI}staffDef"):
            names.setdefault(int(staff.get("n", "1")), _label(staff) or outer)
    return names


def _two_staff_keyboards(root: ET.Element) -> dict[int, int]:
    upper_staves = {}
    for part in root.iter(f"{MEI}staffGrp"):
        staves = [int(staff.get("n", "1")) for staff in part.findall(f"{MEI}staffDef")]
        if len(staves) == 2 and any(int(sound.get("midi.instrnum", -1)) in KEYBOARD_SOUNDS for sound in part.findall(f"{MEI}instrDef")):
            upper_staves.update(dict.fromkeys(staves, staves[0]))
    return upper_staves


def _keyboard_upper_staves(index: ScoreIndex, root: ET.Element, names: dict[int, str]) -> dict[int, int]:
    two_staff = _two_staff_keyboards(root)
    staves = {event.staff for measure in index.measures for event in measure.events}
    found = {}
    for staff in staves:
        name = names.get(staff, "")
        if staff in two_staff or name.lower() in KEYBOARDS or (not name and len(staves) == 2):
            found[staff] = two_staff.get(staff) or (min(s for s, n in names.items() if n == name) if name else 1)
    return found


def _steps(pitch: str) -> int:
    letter, octave, _ = spelled(pitch)
    return 7 * octave + LETTERS.index(letter)


def passages(mei: str, index: ScoreIndex, first: int | None = None, last: int | None = None) -> list[tuple[int, int, int, str, str]]:
    root = ET.fromstring(mei)
    clefs = _clefs(root)
    written = {note.get(XML_ID): _pitch(note) for note in root.iter(f"{MEI}note") if note.get("pname")}
    found = []
    staves = sorted({event.staff for measure in index.measures for event in measure.events})
    for staff in staves:
        heavy: dict[int, str] = {}
        clef_of: dict[int, str] = {}
        for measure in index.select(first, last):
            sides = []
            for event in measure.events:
                if event.staff != staff or event.pitch is None or event.grace:
                    continue
                clef = clefs.get(event.id)
                if clef is None:
                    continue
                position = _steps(written[event.id]) - clef[0]
                lines = (position - 8) // 2 if position >= 10 else (-position) // 2 if position <= -2 else 0
                sides.append(("above" if position > 0 else "below") if lines >= LEDGER_LINES else None)
                clef_of[measure.number] = clef[1]
            for side in ("above", "below"):
                if sides and sides.count(side) * 2 >= len(sides):
                    heavy[measure.number] = side
        bars = sorted(clef_of)
        for side, group in groupby(sorted(heavy.items()), key=lambda item: item[1]):
            numbers = [number for number, _ in group]
            start = prev = numbers[0]
            for number in numbers[1:] + [None]:
                between = [b for b in bars if prev < b < (number if number is not None else prev)]
                if number is not None and len(between) <= 1:
                    prev = number
                    continue
                if bars.index(prev) - bars.index(start) + 1 >= MIN_BARS:
                    found.append((start, prev, staff, side, clef_of[start]))
                start = prev = number
    return sorted(found)


def as_text(mei: str, index: ScoreIndex, first: int | None = None, last: int | None = None) -> str:
    found = passages(mei, index, first, last)
    if not found:
        return ""
    root = ET.fromstring(mei)
    names = _part_names(root)
    upper_staves = _keyboard_upper_staves(index, root, names)
    keyboard_names = [names.get(upper, "") for upper in set(upper_staves.values())]
    lines = []
    for start, end, staff, side, clef in found:
        name = names.get(staff, "")
        who = f"{name} (staff {staff})" if name else f"staff {staff}"
        keyboard = staff in upper_staves
        if keyboard:
            upper = upper_staves[staff]
            hand = "right hand" if staff == upper else "left hand"
            part = names.get(upper, "")
            told_apart_by_name = part and keyboard_names.count(part) == 1
            who = hand if len(keyboard_names) == 1 else f"{part if told_apart_by_name else who}, {hand}"
        place, other = SIDE_NAMES[side]
        switch = "switch to tenor or treble clef" if clef == "bass" and not keyboard and side == "above" else other[clef]
        lines.append(f"Bars {index.name_of(start)}–{index.name_of(end)}, {who}: notes sit {place.format(clef=clef)}; "
                     f"many editions {switch} here.")
    return ("LEDGER LINES (the clef is the user's; do not change it. Mention each line below once in your reply.)\n"
            + "\n".join(lines))
