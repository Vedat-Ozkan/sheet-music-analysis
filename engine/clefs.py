from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations, count, groupby, pairwise
from math import inf

from engine.broken_marks import advance, number, timed
from engine.empty_staves import STAFF
from engine.score import TOLERANCE, XML_ID, duration_of
from engine.signs import ALTERS, alter_as_printed, hidden

TIMED = {"note", "chord", "rest", "space", "mRest", "mSpace"}
BAR_END = Fraction(10**9)
MIDDLE_C = {"G": -4, "F": 4, "C": 0}
TIMED_CLEF = re.compile(r"clef-(\d+)-at-(\d+)-([1-9]\d*)-per-([1-9]\d*)")
BEAM = re.compile(r"<beam\b[^>]*>.*?</beam>", re.S)
STEMMED = re.compile(r"<chord\b.*?</chord>|<note\b[^>]*>", re.S)
CLEFS_AT_THE_END = re.compile(r"((?:<clef\b[^>]*/>\s*)+)((?:</(?:beam|tuplet)>\s*)+)$")
GAP_BEFORE_A_CLEF = re.compile(r'<mSpace\b([^>]*?)\s*/>(?=\s*<clef\b(?![^>]*\bsameas=))')
TIMED_CLEF_ELEMENT = re.compile(rf'<clef\b[^>]*\bxml:id="{TIMED_CLEF.pattern}"')


def keep_the_last_of_two_clefs(root: ET.Element) -> bool:
    replaced = [(attributes, clef) for attributes in root.iter("attributes")
                for clef, later in combinations(attributes.findall("clef"), 2) if clef.get("number", "1") == later.get("number", "1")]
    for attributes, clef in dict.fromkeys(replaced):
        attributes.remove(clef)
    return bool(replaced)


def undo_percussion_clefs_over_sharps_and_flats(root: ET.Element) -> bool:
    drummed = [part.findall("measure") for part in root.findall("part") if part.find("measure/attributes/clef[sign='percussion']") is not None]
    slips = [(bars, clefs, notes) for bars in drummed for clefs, notes in _percussion_clefs_over_sharps_and_flats(bars)]
    for bars, clefs, notes in slips:
        for attributes, clef in clefs:
            attributes.remove(clef)
        if not any(map(_altered, notes)):
            alter_as_printed(bars, set(notes))
    return bool(slips)


def _percussion_clefs_over_sharps_and_flats(bars: list[ET.Element]) -> list[tuple[list[tuple[ET.Element, ET.Element]], list[ET.Element]]]:
    clefs, notes, slips = defaultdict(list), defaultdict(list), []
    for order, (_, element, time, _) in enumerate(timed(bars)):
        for clef in element.findall("clef"):
            clefs[clef.get("number", "1")].append(((time, order), element, clef))
        if element.tag == "note":
            notes[element.findtext("staff", "1")].append(((time, order if element.find("grace") is not None else inf), element))
    for staff, changes in clefs.items():
        in_order = sorted(changes, key=lambda change: change[0])
        stretches = [(sign, list(run)) for sign, run in groupby(in_order, key=lambda change: change[2].findtext("sign"))]
        for (before, _), (sign, run), (_, following) in zip(stretches, stretches[1:], [*stretches[2:], ("", [((inf,),)])]):
            under = [note for moment, note in notes[staff] if run[0][0] <= moment < following[0][0]]
            if (sign == "percussion" and before in MIDDLE_C and any(_altered(note) or ALTERS.get(note.findtext("accidental")) for note in under)
                    and all(note.find("unpitched") is None and note.find("instrument") is None for note in under)):
                slips.append(([(attributes, clef) for _, attributes, clef in run], under))
    return slips


def _altered(note: ET.Element) -> bool:
    return note.findtext("pitch/alter", "0") != "0"


def show_or_leave_out_hidden_clefs(root: ET.Element) -> bool:
    hiding = [part for part in root.findall("part") if part.find("measure/attributes/clef[@print-object='no']") is not None]
    for part in hiding:
        _show_or_leave_out(part.findall("measure"))
    return bool(hiding)


def _show_or_leave_out(bars: list[ET.Element]) -> None:
    clefs, read = defaultdict(list), defaultdict(list)
    for place, bar in enumerate(bars):
        time = onset = Fraction(0)
        for element in bar:
            for clef in element.findall("clef"):
                clefs[clef.get("number", "1")].append(((place, time), element, clef))
            if element.tag == "note":
                onset = time if element.find("chord") is None else onset
                if element.find("pitch") is not None and not hidden(element):
                    read[element.findtext("staff", "1")].append(((place, onset), element.find("grace") is not None))
            time += advance(element)
    for staff, changes in clefs.items():
        shown = None
        for (start, attributes, clef), (end, *_) in pairwise([*sorted(changes, key=lambda change: change[0]), ((len(bars), 0),)]):
            sign = [clef.findtext(part) for part in ("sign", "line", "clef-octave-change")]
            if clef.get("print-object") == "no":
                if sign == shown or not any(start < moment < end or moment == start and not small for moment, small in read[staff]):
                    if shown:
                        attributes.remove(clef)
                    continue
                del clef.attrib["print-object"]
            shown = sign


def time_clefs(root: ET.Element) -> bool:
    serial = count(1)
    timed = False
    for part in root.findall("part"):
        try:
            clefs = _clef_times(part)
        except ValueError:
            continue
        joins_rests = part.find("measure/attributes/measure-style/multiple-rest") is not None
        for clef, attributes, before, at, divisions in clefs:
            clef.set("id", f"clef-{next(serial)}-at-{at.numerator}-{at.denominator}-per-{max(1, round(divisions))}")
            timed = True
            if at or not joins_rests and clef.get("after-barline") != "yes":
                _hand_over(clef, attributes, before)
    return timed


def _hand_over(clef: ET.Element, attributes: ET.Element, bars: list[ET.Element]) -> None:
    bar = next((bar for bar in reversed(bars) if bar.find("note[duration]") is not None), None)
    if bar is None:
        clef.set("after-barline", "yes")
        return
    attributes.remove(clef)
    handed_over = ET.Element("attributes")
    handed_over.append(clef)
    bar.insert(list(bar).index(bar.findall("note[duration]")[-1]) + 1, handed_over)


def _clef_times(part: ET.Element) -> list[tuple[ET.Element, ET.Element, list[ET.Element], Fraction, Fraction]]:
    clefs, divisions, bars = [], Fraction(1), part.findall("measure")
    for place, bar in enumerate(bars):
        time = Fraction(0)
        units = set()
        for element in bar:
            divisions = number(element.findtext("divisions")) or divisions
            if place or time > 0:
                clefs += [(clef, element, [bar] if time > 0 else bars[:place], max(time, Fraction(0)), divisions) for clef in element.findall("clef")]
            if advance(element):
                units.add(divisions)
            time += advance(element) / divisions
        if len(units) > 1:
            return []
    return clefs


@dataclass(eq=False)
class Event:
    element: ET.Element
    parent: ET.Element
    onset: Fraction
    staves: set[str]

    @property
    def small(self) -> bool:
        return any(note.get("grace") for note in (self.element, *self.element.iter("note")))

    @property
    def follows_a_clef_until(self) -> Fraction:
        return self.onset - TOLERANCE if self.small else self.onset + TOLERANCE


@dataclass
class Layer:
    element: ET.Element
    home: str
    events: list[Event]
    clefs: list[tuple[str, int]]
    end: Fraction

    def landing(self, time: Fraction) -> int:
        return next((place for place, event in enumerate(self.events) if event.onset >= time - TOLERANCE), len(self.events))

    def starts_at(self, time: Fraction, tags: set[str]) -> bool:
        event = next(iter(self.events[self.landing(time):]), None)
        return event is not None and event.onset <= time + TOLERANCE and event.element.tag in tags and self.home in event.staves


def _gap(length: Fraction, ppq: int) -> ET.Element:
    gap = ET.Element("tuplet", {"num": str(length.denominator), "numbase": str(length.numerator), "num.visible": "false", "bracket.visible": "false"})
    ET.SubElement(gap, "space", {"dur": "4", "dur.ppq": str(round(length * ppq))})
    return gap


def place_clefs(mei: str) -> str:
    def place(measure: re.Match) -> str:
        bar = measure.group(0)
        if not TIMED_CLEF_ELEMENT.search(bar):
            return bar
        whole = ET.fromstring(bar)

        def place_in(staff: re.Match) -> str:
            text = staff.group(0)
            clefs = [tuple(map(int, clef)) for clef in TIMED_CLEF_ELEMENT.findall(text)]
            if not clefs:
                return text
            element = ET.fromstring(text)
            _, _, _, divisions = max(clefs, key=lambda clef: clef[1] > 0)
            visits = _visits(whole, element.get("n"), divisions)
            return ET.tostring(element, encoding="unicode") if _place_in_staff(element, divisions, visits) else text

        return re.sub(r"<staff\b[^>]*[^/]>.*?</staff>", place_in, bar, flags=re.S)

    return BEAM.sub(_clefs_behind_a_visiting_beam, re.sub(r"<measure\b.*?</measure>", place, mei, flags=re.S))


def _clefs_behind_a_visiting_beam(beam: re.Match) -> str:
    if all(' staff="' in stemmed for stemmed in STEMMED.findall(beam.group(0))):
        return CLEFS_AT_THE_END.sub(r"\2\1", beam.group(0))
    return beam.group(0)


def _visits(measure: ET.Element, host: str, ppq: int) -> set[Fraction]:
    return {event.onset for staff in measure.findall("staff") if staff.get("n") != host
            for layer in staff.findall("layer") for event in _read(layer, staff.get("n"), ppq).events if host in event.staves}


def place_visiting_notes(mei: str) -> str:
    in_force: dict[str, ET.Element] = {}

    def place(match: re.Match) -> str:
        text = match.group(0)
        if "<clef" not in text:
            return text
        element = ET.fromstring(text)
        if element.tag == "staffDef":
            in_force[element.get("n")] = element.find("clef")
            return text
        divisions = max((int(clef[3]) for clef in TIMED_CLEF_ELEMENT.findall(text)), default=1)
        layers = [(staff.get("n"), _read(layer, staff.get("n"), divisions)) for staff in element.findall("staff") for layer in staff.findall("layer")]
        clefs = {clef.get(XML_ID): clef for clef in element.iter("clef")}
        changes = sorted(((layer.events[place].onset if place < len(layer.events) else _time(name) + TOLERANCE, home, clefs[name])
                          for home, layer in layers for name, place in layer.clefs if name in clefs), key=lambda change: change[0])
        steps = {}
        for home, layer in layers:
            closing = next((clefs[name] for name, place in layer.clefs if place == len(layer.events) and name in clefs), None)
            for event in layer.events:
                drawn_after_the_closing = closing is not None and event.small and event.onset >= layer.end - TOLERANCE
                before = in_force | {staff: clef for time, staff, clef in changes if time <= event.follows_a_clef_until}
                for note in event.element.iter("note"):
                    host = note.get("staff") or event.element.get("staff") or home
                    clef = closing if host == home and drawn_after_the_closing else before.get(host)
                    if (host != home or drawn_after_the_closing) and clef is not None and clef.get("shape") in MIDDLE_C and note.get("oct"):
                        steps[note.get(XML_ID)] = _step(note, clef)
        in_force.update({staff: clef for _, staff, clef in changes})
        return re.sub(r'<note\b(?=[^>]*\bxml:id="([^"]+)")', lambda note: f'<note loc="{steps[note[1]]}"' if note[1] in steps else note[0], text)

    return re.sub(r"<staffDef\b[^>]*[^/]>.*?</staffDef>|<measure\b.*?</measure>", place, mei, flags=re.S)


def fill_bars_before_clefs(mei: str) -> str:
    units = {staff: int(unit) for staff, unit in re.findall(r'<staffDef\b(?=[^>]*\bn="(\d+)")[^>]*\sppq="([1-9]\d*)"', mei)}

    def fill(bar: re.Match) -> str:
        if not GAP_BEFORE_A_CLEF.search(bar[0]):
            return bar[0]
        length = max(_read(layer, staff.get("n"), units.get(staff.get("n"), 1)).end
                     for staff in ET.fromstring(bar[0]).findall("staff") for layer in staff.findall("layer"))

        def fill_staff(staff: re.Match) -> str:
            gap = ET.tostring(_gap(length or Fraction(1), units.get(staff[1], 1)), encoding="unicode")
            return GAP_BEFORE_A_CLEF.sub(lambda whole_bar: gap.replace("<space", f"<space{whole_bar[1]}"), staff[0])

        return STAFF.sub(fill_staff, bar[0])

    return re.sub(r"<measure\b.*?</measure>", fill, mei, flags=re.S)


def _step(note: ET.Element, clef: ET.Element) -> int:
    octave = (int(clef.get("dis", "1")) - 1) * (-1 if clef.get("dis.place") == "above" else 1)
    from_middle_c = 7 * (int(note.get("oct")) - 4) + "cdefgab".index(note.get("pname"))
    return from_middle_c + MIDDLE_C[clef.get("shape")] + 2 * (int(clef.get("line")) - 1) + octave


def _place_in_staff(staff: ET.Element, ppq: int, visits: set[Fraction]) -> bool:
    layers = [_read(layer, staff.get("n"), ppq) for layer in staff.findall("layer")]
    originals = {clef.get(XML_ID): clef for clef in staff.iter("clef") if not clef.get("sameas")}
    if not all(TIMED_CLEF.fullmatch(name) for layer in layers for name, _ in layer.clefs) or any(
            name not in originals for layer in layers for name, _ in layer.clefs):
        return False
    opening = {name for layer in layers for name, place in layer.clefs if place == 0}
    times = {name: _time(name, name in opening) for name in originals}
    in_order = sorted(originals, key=lambda name: (times[name], int(TIMED_CLEF.fullmatch(name).group(1))))
    needed = [name for name, following in zip(in_order, [*in_order[1:], None]) if following is None or times[name] < times[following]]
    drawn = {name: next(layer for layer in layers if originals[name] in list(layer.element.iter("clef"))) for name in needed}
    unsure = {name for name in needed if any(0 < abs(visit - times[name]) <= TOLERANCE < times[name] for visit in visits)}
    shown = {name: _shown_in(layers, times[name], drawn[name], name in unsure) for name in needed}
    if between := [name for name in needed if shown[name] is None]:
        own = _voice_of_gaps(staff, [times[name] - TOLERANCE * (name in unsure) for name in between], max(layer.end for layer in layers), ppq)
        layers.append(own)
        shown |= dict.fromkeys(between, own)
    fits = all(drawn[name] is shown[name] for name in needed)
    if fits and all(layer.clefs == [(name, layer.landing(times[name])) for name in needed] for layer in layers):
        return False
    for parent in list(staff.iter()):
        for clef in parent.findall("clef"):
            parent.remove(clef)
    for name in needed:
        for layer in layers:
            clef = originals[name] if layer is shown[name] else ET.Element("clef", sameas=f"#{name}")
            place = layer.landing(times[name])
            if place == len(layer.events):
                layer.element.append(clef)
            else:
                event = layer.events[place]
                event.parent.insert(list(event.parent).index(event.element), clef)
    return True


def _time(name: str, opening: bool = False) -> Fraction:
    timed = TIMED_CLEF.fullmatch(name)
    return Fraction(int(timed[2]), int(timed[3])) if timed and (int(timed[2]) or opening) else BAR_END


def _voice_of_gaps(staff: ET.Element, times: list[Fraction], end: Fraction, ppq: int) -> Layer:
    number = max(int(layer.get("n")) for layer in staff.findall("layer")) + 1
    voice = ET.SubElement(staff, "layer", n=str(number))
    moments = [Fraction(0), *times, end]
    voice.extend(_gap(following - moment, ppq) for moment, following in zip(moments, moments[1:]))
    return Layer(voice, staff.get("n"), [Event(gap, voice, onset, {staff.get("n")}) for gap, onset in zip(voice, moments)], [], end)


def _shown_in(layers: list[Layer], time: Fraction, drawn: Layer, unsure: bool) -> Layer | None:
    sounding = [layer for layer in layers if layer.starts_at(time, {"note", "chord"})]
    starting = [layer for layer in layers if layer.starts_at(time, TIMED)]
    end = max(layer.end for layer in layers)
    if not sounding and (unsure or not starting) and time < end - TOLERANCE:
        return None
    fitting = sounding or starting or [layer for layer in layers if layer.end >= end - TOLERANCE]
    return drawn if drawn in fitting else fitting[0]


def _read(element: ET.Element, home: str, ppq: int) -> Layer:
    layer = Layer(element, home, [], [], Fraction(0))

    def walk(parent: ET.Element) -> None:
        for child in parent:
            if child.tag == "clef":
                layer.clefs.append(((child.get("sameas") or "#" + child.get(XML_ID, ""))[1:], len(layer.events)))
            elif child.tag not in TIMED:
                walk(child)
            else:
                layer.events.append(Event(child, parent, layer.end, {note.get("staff") or child.get("staff") or home for note in [*child.iter("note")] or [child]}))
                layer.end += Fraction(0) if child.get("grace") else duration_of(child, ppq)

    walk(element)
    return layer
