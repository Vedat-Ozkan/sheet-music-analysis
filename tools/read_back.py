"""Read the notes of drawn pages as a player reads them and say which are not the notes of the file: a part of tools/page_gate.py.

A note is read from what is printed: the height of its head on the staff, the clef and the key signature before it, the octave line
over or under it, its own accidental, an earlier one on the same line of the bar or the one a tie carries over the barline; the
shape of its head, its flags or beams and its dots. Only the name of a note, its staff and the notes a tie joins come from
the engraver. The file's side is the note as numbered_notes read it from the MusicXML, so no step of ours stands on both sides.
Not read: tuplet numbers, rests, quarter tones, notes without a clef for pitches, special heads, how clearly anything is printed.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import defaultdict

from drawn_notes_check import MEI, XML_ID

S = "{http://www.w3.org/2000/svg}"
GLYPH = "{http://www.w3.org/1999/xlink}href"
PLACE = re.compile(r"translate\(([-\d.]+), ?([-\d.]+)\)")
LINE = re.compile(r"M([-\d.]+)[ ,]([-\d.]+) L([-\d.]+)[ ,]([-\d.]+)")
STEPS = "CDEFGAB"
HALF = 90
SIGNS = {"E260": -1, "E261": 0, "E262": 1, "E263": 2, "E264": -2, "E266": -3, "E265": 3, "E267": -1, "E268": 1}
CLEFS = {"E050": 32, "E051": 18, "E052": 25, "E053": 39, "E054": 46, "E05C": 28, "E05D": 21, "E062": 24, "E07A": 32, "E07B": 28, "E07C": 24, "E063": 10, "E064": 17, "E065": 31, "E066": 38}
OCTAVES = {"E510": 1, "E511": 1, "E512": 1, "E513": 1, "E51C": 1, "E514": 2, "E515": 2, "E516": 2, "E51D": 2, "E517": 3, "E518": 3, "E519": 3, "E51E": 3}
HEADS = {"E0A0": "breve", "E0A1": "breve", "E0A2": "whole", "E0A3": "half", "E0A4": "black"}
SHORTER = ["quarter", "eighth", "16th", "32nd", "64th", "128th", "256th", "512th", "1024th"]
ALTERS = {-3: "bbb", -2: "bb", -1: "b", 0: "", 1: "#", 2: "x", 3: "#x"}


def kind(group: ET.Element) -> str:
    names = (group.get("class") or "").split()
    return names[0] if names and "bounding-box" not in names else ""


def name(group: ET.Element) -> str:
    return group.get("id") or next((part[3:] for part in (group.get("class") or "").split() if part.startswith("id-")), "")


def groups(element: ET.Element, *kinds: str) -> list[ET.Element]:
    return [group for group in element.iter(f"{S}g") if kind(group) in kinds]


def glyphs(group: ET.Element) -> list[tuple[str, float, float]]:
    return [(use.get(GLYPH)[1:5], *map(float, PLACE.search(use.get("transform")).groups())) for use in group.iter(f"{S}use")]


def called(place: int, alter: int) -> str:
    return f"{STEPS[place % 7]}{ALTERS[alter]}{place // 7}"


def beam_lines(beam: ET.Element) -> list[tuple[float, float, float, float]]:
    lines = []
    for polygon in beam.findall(f"{S}polygon"):
        corners = sorted(tuple(map(float, corner.split(","))) for corner in polygon.get("points").split())
        lines.append((corners[0][0], (corners[0][1] + corners[1][1]) / 2, corners[-1][0], (corners[-1][1] + corners[-2][1]) / 2))
    return [line for line in lines if line[0] < line[2]]


def beams_at(stem: tuple[float, float, float], lines: list[tuple[float, float, float, float]]) -> int:
    x, *ends = stem
    stacks = [[]]
    for y in sorted(left_y + (right_y - left_y) * (x - left) / (right - left) for left, left_y, right, right_y in lines if left - 20 <= x <= right + 20):
        if stacks[-1] and y - stacks[-1][-1] > 160:
            stacks.append([])
        if not stacks[-1] or y - stacks[-1][-1] > 45:
            stacks[-1].append(y)
    return max((len(stack) for stack in stacks if stack and stack[0] - 100 <= max(ends) and min(ends) <= stack[-1] + 100), default=0)


def without_the_hidden(page: ET.Element) -> ET.Element:
    for parent in list(page.iter()):
        for child in [child for child in parent if child.get("visibility") == "hidden"]:
            parent.remove(child)
    return page


def read(root: ET.Element, pages: list[ET.Element]) -> dict[str, dict]:
    staff_of, ties = {}, defaultdict(list)
    for staff in root.iter(f"{MEI}staff"):
        for holder in [staff, *staff.iter(f"{MEI}chord")]:
            staff_of |= {note.get(XML_ID): note.get("staff") or holder.get("staff") or staff.get("n") for note in holder.iter(f"{MEI}note")}
    lines = {line.get(XML_ID): line.get("staff") for line in root.iter(f"{MEI}octave")}
    spans = [(span.get(XML_ID), *((span.get(end) or "").lstrip("#") for end in ("startid", "endid"))) for span in root.iter(f"{MEI}beamSpan")]
    order = [event.get(XML_ID) for event in root.iter() if event.tag in (f"{MEI}note", f"{MEI}chord")]
    spanned = defaultdict(list)
    for span, first, last in spans:
        for event in order[order.index(first):order.index(last) + 1] if first in order and last in order else []:
            spanned[event].append(span)
    drawn = {name(tie) for page in pages for tie in groups(page, "tie") if tie.find(f"{S}path") is not None}
    for tie in root.iter(f"{MEI}tie"):
        if tie.get(XML_ID) in drawn:
            ties[(tie.get("endid") or "").lstrip("#")].append((tie.get("startid") or "").lstrip("#"))
    notes = {}
    for system in (system for page in pages for system in groups(page, "system")):
        read_line(system, staff_of, lines, spanned, ties, notes)
    return notes


def read_line(system: ET.Element, staff_of: dict, lines: dict, spanned: dict, ties: dict, notes: dict) -> None:
    height, clefs, keys, octaves = {}, defaultdict(list), defaultdict(list), defaultdict(list)
    for staff in groups(system, "staff"):
        ys = sorted({float(line[2]) for path in staff.findall(f"{S}path") if (line := LINE.match(path.get("d", ""))) and line[2] == line[4]})
        if len(ys) > 1:
            height[staff.get("data-n")] = ys[-1], (ys[-1] - ys[0]) / (len(ys) - 1) / 2, ys[0]
    for staff in groups(system, "staff"):
        number = staff.get("data-n")
        for clef in groups(staff, "clef") if number in height else []:
            for glyph, x, y in glyphs(clef):
                bottom, half, _ = height[number]
                clefs[number].append((x + 1.5 * half, CLEFS[glyph] - round((bottom - y) / half) if glyph in CLEFS else None))

    def before(changes: list, x: float):
        return max((change for change in changes if change[0] <= x), key=lambda change: change[0], default=(0, None))[1]

    for staff in groups(system, "staff"):
        number = staff.get("data-n")
        for key in groups(staff, "keySig"):
            found = [(STEPS[(clef + round((height[number][0] - y) / height[number][1])) % 7], SIGNS[glyph], x) for glyph, x, y in glyphs(key)
                     if glyph in SIGNS and (clef := before(clefs[number], x)) is not None]
            if found:
                keys[number].append((min(x for *_, x in found), {step: alter for step, alter, _ in found}))
    for line in groups(system, "octave"):
        number, signs = lines.get(name(line)), glyphs(line)
        ends = [float(x) for path in line.iter(f"{S}path") for x in LINE.match(path.get("d")).group(1, 3)] + [x for _, x, _ in signs]
        if number in height and signs:
            up = signs[0][2] < height[number][2]
            octaves[number].append((min(ends), max(ends), OCTAVES.get(signs[0][0], 0) * (1 if up else -1)))
    spans, beams = defaultdict(list), {}
    for span in groups(system, "beamSpan"):
        spans[name(span)] += beam_lines(span)
    for beam in groups(system, "beam"):
        beams |= dict.fromkeys(groups(beam, "note", "chord"), beam_lines(beam))
    for bar in groups(system, "measure"):
        heads, signs = [], defaultdict(list)
        in_chords = {note for chord in groups(bar, "chord") for note in groups(chord, "note")}
        for event in (event for event in groups(bar, "chord", "note") if event not in in_chords):
            stem = next((tuple(map(float, line.group(1, 2, 4))) for stem in groups(event, "stem") for path in stem.findall(f"{S}path") if (line := LINE.match(path.get("d")))), None)
            flags = max((int(glyph[3], 16) // 2 + 1 for flag in groups(event, "flag") for glyph, _, _ in glyphs(flag)), default=0)
            beamed = not flags and stem and beams_at(stem, beams.get(event, [line for span in spanned[name(event)] for line in spans[span]])) or 0
            tails = flags or beamed
            drawn = [(note, staff_of.get(name(note)), *head[0]) for note in groups(event, "note")
                     if (head := [found for group in groups(note, "notehead") for found in glyphs(group)])]
            near = (1.5 + (len(drawn) > 1)) * HALF
            rows = {y for *_, y in drawn}
            points = {(cx, cy) for group in groups(event, "dots") for dot in group.iter(f"{S}ellipse") for cx, cy in [(float(dot.get("cx")), float(dot.get("cy")))]
                      if any(abs(cy - y) <= near and x < cx < x + 9 * HALF for *_, x, y in drawn)}
            dots = len(points) // len(rows) if rows else 0
            for note, number, glyph, x, y in drawn:
                clef = before(clefs[number], x)
                if number not in height or clef is None:
                    line = octave = own = None
                else:
                    bottom, half, _ = height[number]
                    line = clef + round((bottom - y) / half)
                    octave = next((shift for left, right, shift in octaves[number] if left - half < max(x for *_, x, _ in drawn) and min(x for *_, x, _ in drawn) < right - 1.5 * half), 0)
                    own = None
                    for sign, sign_x, sign_y in (found for accid in groups(note, "accid") for found in glyphs(accid) if found[0] in SIGNS):
                        at = line if sign_x > x else clef + round((bottom - sign_y) / half)
                        signs[number, at].append((sign_x, SIGNS[sign]))
                        own = signs[number, at][-1] if at == line else own
                length = (SHORTER[min(tails, len(SHORTER) - 1)] if tails or HEADS[glyph] == "black" else HEADS[glyph], dots) if glyph in HEADS else None
                heads.append((name(note), number, x, line, octave, own, length, beamed > 0))
        for note, number, x, line, octave, own, length, beamed in heads:
            alter = None
            if line is not None:
                carried = [notes[start]["alter"] for start in ties.get(note, []) if start in notes and notes[start]["line"] == line]
                earlier = before(signs[number, line], x)
                alter = own[1] if own else carried[0] if carried else earlier if earlier is not None else (before(keys[number], x) or {}).get(STEPS[line % 7], 0)
            notes[note] = {"bar": name(bar), "line": line, "alter": alter, "octave": octave, "length": length, "beamed": beamed}


def difference(file: dict, seen: dict) -> tuple[str, str] | None:
    pitch = re.fullmatch(r"([A-G])(-?[0-3])?(\d)", file["pitch"]) if "unpitched" not in file["traits"] else None
    if pitch and seen["line"] is not None:
        line, alter, place = STEPS.index(pitch[1]) + 7 * int(pitch[3]), int(pitch[2] or 0), seen["line"] + 7 * seen["octave"]
        if (line, alter) != (place, seen["alter"]):
            return "notes read at another pitch" if line != place else "accidentals misread", f"{called(line, alter)} as {called(place, seen['alter'])}"
    if seen["length"] and file["type"] and file["plain"] and seen["length"] != (file["type"], file["dots"]):
        return "notes read with another length", f"{file['type']}{'.' * file['dots']} as {seen['length'][0]}{'.' * seen['length'][1]}"
    return None


def without_a_clef(file: dict, seen: dict | None) -> bool:
    return bool(seen) and seen["line"] is None and "unpitched" not in file["traits"]


def unread(seen: dict | None) -> bool:
    return not seen or seen["length"] is None


def misread(page: dict[str, dict], notes: dict[str, dict]) -> dict[str, list[str]]:
    wrong = {"notes read at another pitch": [], "accidentals misread": [], "notes read with another length": []}
    for note, seen in page.items():
        if note in notes and (found := difference(notes[note], seen)):
            wrong[found[0]].append(f"bar {notes[note]['bar']} {found[1]}")
    return wrong
