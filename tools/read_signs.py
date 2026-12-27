"""Read the signs that shape the music off drawn pages and off the file, in one form, and say which differ: a part of tools/page_gate.py.

A sign is (kind, what it says, bar, staff, moment); a bar line stands at the bar that begins at it. What a sign says is read from what is printed: digits,
dots, thin and thick lines, strokes, the letters of a syllable. Only the note a sign belongs to comes from the engraver.
Not asked for: a sign of a bar or staff that is not on the page (its notes are counted as missing), and what the file hides. A repeat hides the style of its line.
Not told apart: arpeggios of one moment in one part, a tuplet number on the other staff of its part, the style of a repeat's lines, a bar line drawn in one part only.
Not read: how far an ending or an arpeggio reaches, the bracket of a tuplet, dashed and dotted bar lines, an accidental over an ornament, which verse a
syllable belongs to.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict

from drawn_notes_check import MEI, XML_ID, timed
from read_back import LINE, S, glyphs, groups, kind, name

STAFF_LINE = re.compile(r"M([-\d.]+)[ ,][-\d.]+ L([-\d.]+)")
STYLES = {"light-light": "double", "light-heavy": "final", "heavy-light": "thick and thin", "heavy-heavy": "two thick", "none": "no line"}
LINES = {("thin", "thin"): "double", ("thin", "thick"): "final", ("thick", "thin"): "thick and thin", ("thick", "thick"): "two thick"}
ORNAMENTS = {"mordent": "mordent", "inverted-mordent": "short trill", "turn": "turn", "delayed-turn": "turn", "inverted-turn": "inverted turn", "delayed-inverted-turn": "inverted turn"}
GLYPHS = {"E56C": "short trill", "E56D": "mordent", "E567": "turn", "E568": "inverted turn", "E08A": "C", "E08B": "cut C", "E08D": "+",
          "E220": "1", "E221": "2", "E222": "3", "E223": "4", "E224": "5"} | {f"E08{digit}": str(digit) for digit in range(10)} | {f"E88{digit}": str(digit) for digit in range(10)}
DOT, THICK, UNDER_ITS_NOTE = "E044", 50, 450


def letters(text: str) -> str:
    return "".join(character for character in text if character.isalnum())


def said(group: ET.Element) -> str:
    rows = defaultdict(list)
    for glyph, x, y in glyphs(group):
        if glyph in GLYPHS:
            rows[y].append((x, GLYPHS[glyph]))
    return "/".join("".join(sign for _, sign in sorted(rows[y])) for y in sorted(rows))


def number_of(tuplet: ET.Element) -> str:
    return "".join(said(number) for number in tuplet if kind(number) == "tupletNum")


def strokes(tremolo: ET.Element) -> str:
    own = ET.Element("g")
    own.extend(tremolo.findall(f"{S}use"))
    return said(own) or str(len(tremolo.findall(f"{S}polygon")) or "")


DRAWN = {"tuplet": ("tuplet numbers", number_of), "bTrem": ("tremolos", strokes), "fTrem": ("tremolos", strokes), "arpeg": ("arpeggios", lambda group: "roll" if glyphs(group) else ""),
         "mordent": ("ornaments", said), "turn": ("ornaments", said)}


def first_notes(root: ET.Element) -> dict[str, str]:
    return {chord.get(XML_ID): note.get(XML_ID) for chord in root.iter(f"{MEI}chord") for note in list(chord.iter(f"{MEI}note"))[:1]}


def staves_of(root: ET.Element) -> list[tuple[str, str]]:
    counts = {part.get("id"): [int(staves.text) for staves in part.iter("staves")] or [int(note.findtext("staff", "1")) for note in part.iter("note")] for part in root.findall("part")}
    return [(part, str(number)) for part, staves in counts.items() for number in range(1, max(staves, default=1) + 1)]


def signs_in_the_file(root: ET.Element, printed: dict[str, dict]) -> Counter:
    found, once, sung, of_the_score, staves = Counter(), set(), set(), set(), staves_of(root)
    for part in root.findall("part"):
        tuplets, running, voice = set(), {}, "1"
        for place, _, element, at, _ in timed(part):
            for line in [element] if element.tag == "barline" else []:
                boundary = place + (line.get("location", "right") == "right")
                of_the_score |= {("bar lines", "repeat begins" if repeat.get("direction") == "forward" else "repeat ends", boundary, None, None) for repeat in line.findall("repeat")}
                if line.findtext("bar-style") in STYLES:
                    of_the_score.add(("bar lines", STYLES[line.findtext("bar-style")], boundary, None, None))
                of_the_score |= {("endings", letters(ending.text or ending.get("number", "")), place, None, None) for ending in line.findall("ending[@type='start']") if ending.get("print-object") != "no"}
            for time in element.findall("time") if element.tag == "attributes" else []:
                meters = [f"{''.join(beats.text.split())}/{''.join(unit.text.split())}" for beats, unit in zip(time.findall("beats"), time.findall("beat-type"))]
                once |= {("time signatures", {"common": "C", "cut": "cut C"}.get(time.get("symbol"), meter), place, staff, None)
                         for staff in staves for meter in meters if staff[0] == part.get("id") and time.get("number", staff[1]) == staff[1] and time.get("print-object") != "no"}
            if element.tag != "note":
                continue
            own = part.get("id"), element.findtext("staff", "1")
            voice = voice if element.find("chord") is not None else element.findtext("voice", "1")
            shows = element.get("id") in printed or element.find("rest") is not None and element.get("print-object") != "no"
            for nested, tuplet in enumerate(element.iterfind("notations/tuplet[@type='start']")):
                number = tuplet.findtext("tuplet-actual/tuplet-number") or element.findtext("time-modification/actual-notes")
                if tuplet.get("show-number") != "none" and number:
                    running[voice, tuplet.get("number")] = number, place, own, at, voice, nested
            tuplets |= {tuplet for (sounding, _), tuplet in running.items() if sounding == voice} if shows else set()
            for tuplet in element.iterfind("notations/tuplet[@type='stop']"):
                running.pop((voice, tuplet.get("number")), None)
            once |= {("arpeggios", sign, place, (part.get("id"), ""), at) for tag, sign in (("arpeggiate", "roll"), ("non-arpeggiate", "bracket")) if element.find(f"notations/{tag}") is not None}
            if not shows:
                continue
            once |= {("tremolos", tremolo.text.strip(), place, own, at) for tremolo in element.iterfind("notations/ornaments/tremolo") if tremolo.text and tremolo.get("type") != "stop"}
            found.update(("ornaments", ORNAMENTS[sign.tag], place, own, at) for sign in element.iterfind("notations/ornaments/*") if sign.tag in ORNAMENTS)
            for lyric in element.findall("lyric"):
                if lyric.get("print-object") != "no" and (text := letters("".join(syllable.text or "" for syllable in lyric.findall("text")))):
                    sung.add((lyric.get("number", "1"), text, place, own, at))
        found.update(("tuplet numbers", number, place, (own[0], ""), None) for number, place, own, *_ in tuplets)
    found.update(("syllables", *syllable) for _, *syllable in sung)
    return found + Counter(once) + Counter(of_the_score)


def bars_of(system: ET.Element) -> list[tuple[str, float, float]]:
    found = []
    for bar in system.iter(f"{S}g"):
        ends = [tuple(map(float, line.groups())) for staff in bar if kind(staff) == "staff" for path in staff.findall(f"{S}path")
                if (line := STAFF_LINE.match(path.get("d", "")))] if kind(bar) == "measure" else []
        if ends:
            found.append((name(bar), min(left for left, _ in ends), max(right for _, right in ends)))
    return found


def bar_line(group: ET.Element) -> tuple[list[str] | None, float]:
    lines = sorted({(float(line[1]), "thick" if float(path.get("stroke-width", 0)) > THICK else "thin") for path in group.findall(f"{S}path") if (line := LINE.match(path.get("d")))})
    dots = [x for glyph, x, _ in glyphs(group) if glyph == DOT]
    if not lines:
        return None, 0
    repeats = [f"repeat {side}" for side, there in (("ends", any(x < lines[0][0] for x in dots)), ("begins", any(x > lines[-1][0] for x in dots))) if there]
    style = LINES.get(tuple(thickness for _, thickness in lines))
    return repeats or [style] if repeats or style else [], lines[0][0]


def places_of(systems: list[ET.Element], places: dict[str, int]) -> dict[ET.Element, int]:
    found, before = {}, -1
    for bar in (bar for system in systems for bar in groups(system, "measure")):
        inside = Counter(places[name(group)] for group in bar.iter(f"{S}g") if name(group) in places)
        before = found[bar] = inside.most_common(1)[0][0] if inside else before + 1
    return found


def signs_on_the_pages(root: ET.Element, systems: list[ET.Element], staves: list[tuple[str, str]], notes: dict[str, dict], place_of: dict[ET.Element, int]) -> tuple[Counter, set[tuple]]:
    first_of = first_notes(root)
    labels = {verse.get(XML_ID): {label.get(XML_ID) for label in verse.iter(f"{MEI}label")} for verse in root.iter(f"{MEI}verse")}
    begins = {element.get(XML_ID): (element.get("startid") or element.get("plist") or "").replace("#", "").split() for element in root.iter() if element.get("startid") or element.get("plist")}
    found, once, shown, bracketed, lined = Counter(), set(), set(), set(), set()

    def moment(names: list[str]) -> tuple:
        note = next((notes[first_of.get(name, name)] for name in names if first_of.get(name, name) in notes), None)
        return ((note["part"], note["staff"]), note["at"]) if note else ((None, "?"), None)

    for system in systems:
        across = [(left, right, name) for name, left, right in bars_of(system)]
        by_name = {name(bar): place_of[bar] for bar in groups(system, "measure")}
        for ending in groups(system, "ending"):
            corner = [float(line[1]) for path in ending.iter(f"{S}path") if (line := LINE.match(path.get("d")))]
            if corner and name(ending) not in bracketed:
                bracketed.add(name(ending))
                bar = min(across, key=lambda bar: abs(bar[0] - min(corner)))[2]
                found["endings", letters("".join(text for written in ending.iter(f"{S}text") for text in written.itertext())), by_name[bar], None, None] += 1
        for bar in groups(system, "measure"):
            place, middle = place_of[bar], next(((left + right) / 2 for left, right, name_ in across if name_ == name(bar)), 0)
            heads = [x for layer in groups(bar, "layer") for _, x, _ in glyphs(layer)]
            for group in groups(bar, "barLine", "staff", "note", "chord", *DRAWN):
                sort = kind(group)
                if sort == "barLine":
                    signs, x = bar_line(group)
                    boundary = place + (x > min(heads, default=middle))
                    if signs is not None:
                        lined.add(boundary)
                        once |= {("bar lines", sign, boundary, None, None) for sign in signs}
                elif sort == "staff":
                    staff = staves[int(group.get("data-n")) - 1]
                    shown |= {(place, staff), (place, (staff[0], ""))}
                    for meter in groups(group, "meterSig"):
                        courtesy = heads and min(x for _, x, _ in glyphs(meter)) > max(heads) if glyphs(meter) else False
                        once |= {("time signatures", said(meter), place + bool(courtesy), staff, None)} if said(meter) else set()
                elif sort in DRAWN:
                    what, read = DRAWN[sort]
                    staff, at = moment(begins.get(name(group)) or [name(inner) for inner in groups(group, "note", "rest")])
                    if says := read(group):
                        found[what, says, place, (staff[0], "") if what in ("arpeggios", "tuplet numbers") else staff, None if what == "tuplet numbers" else at] += 1
                else:
                    note = [x for head in groups(group, "notehead") for _, x, _ in glyphs(head)]
                    for verse in (verse for verse in group if kind(verse) == "verse"):
                        written = [line for syllable in groups(verse, "syl") for line in syllable.iter(f"{S}text")]
                        before = [label for label in group if name(label) in labels.get(name(verse), ())]
                        text = letters("".join(text for line in (*before, *written) for text in line.itertext()))
                        if text and written and (not note or abs(float(written[0].get("x")) - min(note)) < UNDER_ITS_NOTE):
                            found["syllables", text, place, *moment([name(group)])] += 1
    once |= {("bar lines", "no line", place + 1, None, None) for place in place_of.values() if place + 1 not in lined}
    arpeggios = {sign for sign in found if sign[0] == "arpeggios"}
    return Counter({sign: 1 if sign in arpeggios else count for sign, count in found.items()}) + Counter(once), shown


def differences(file: Counter, page: Counter, shown: set[tuple], places: list[int], numbers: list[str]) -> dict[str, list[str]]:
    drawn, found = set(places), {}
    repeated = {place for what, says, place, *_ in (*file, *page) if what == "bar lines" and says.startswith("repeat")}
    file, page = (Counter({sign: count for sign, count in signs.items() if sign[0] != "bar lines" or sign[1].startswith("repeat") or sign[2] not in repeated}) for signs in (file, page))

    def said_of(sign: tuple) -> str:
        what, says, place, *_ = sign
        return f"bar {numbers[min(place, len(numbers) - 1)]}{' end' if place == len(numbers) else ''} {says}"

    for what in ("bar lines", "endings", "time signatures", "tuplet numbers", "tremolos", "arpeggios", "ornaments", "syllables"):
        missing, added = file - page, page - file
        found[f"{what} missing"] = [said_of(sign) for sign in missing.elements() if sign[0] == what
                                    and (sign[2] in drawn or sign[2] - 1 in drawn if sign[3] is None else (sign[2], sign[3]) in shown)]
        found[f"{what} added"] = [said_of(sign) for sign in added.elements() if sign[0] == what]
    found["bars missing"] = [f"bar {numbers[place]}" for place in range(len(numbers)) if place not in drawn]
    found["bars drawn twice"] = [f"bar {numbers[place]}" for place in (Counter(places) - Counter(drawn)).elements()]
    found["bars out of order"] = [f"bar {numbers[place]}" for number, place in enumerate(places) if place < max(places[:number], default=-1)]
    return found
