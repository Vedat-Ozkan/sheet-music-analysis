from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from fractions import Fraction
from itertools import count

from engine.broken_marks import advance, number
from engine.score import TOLERANCE, XML_ID, duration_of

TIMED = {"note", "chord", "rest", "space", "mRest", "mSpace"}
BAR_END = Fraction(10**9)
TIMED_CLEF = re.compile(r"clef-(\d+)-at-(\d+)-([1-9]\d*)-per-([1-9]\d*)")
TIMED_CLEF_ELEMENT = re.compile(rf'<clef\b[^>]*\bxml:id="{TIMED_CLEF.pattern}"')


def time_clefs(root: ET.Element) -> bool:
    serial = count(1)
    timed = False
    for part in root.findall("part"):
        try:
            clefs = _clef_times(part)
        except ValueError:
            continue
        for clef, at, divisions in clefs:
            clef.set("id", f"clef-{next(serial)}-at-{at.numerator}-{at.denominator}-per-{max(1, round(divisions))}")
            timed = True
    return timed


def _clef_times(part: ET.Element) -> list[tuple[ET.Element, Fraction, Fraction]]:
    clefs, divisions = [], Fraction(1)
    for place, bar in enumerate(part.findall("measure")):
        time = Fraction(0)
        in_this_bar, units = [], set()
        for element in bar:
            divisions = number(element.findtext("divisions")) or divisions
            if place or time > 0:
                in_this_bar += [(clef, max(time, Fraction(0)), divisions) for clef in element.findall("clef")]
            if advance(element):
                units.add(divisions)
            time += advance(element) / divisions
        if len(units) < 2:
            clefs += in_this_bar
    return clefs


@dataclass(eq=False)
class Event:
    element: ET.Element
    parent: ET.Element
    onset: Fraction


@dataclass
class Layer:
    element: ET.Element
    events: list[Event]
    clefs: list[tuple[str, int]]
    end: Fraction

    def landing(self, time: Fraction) -> int:
        return next((place for place, event in enumerate(self.events) if event.onset >= time - TOLERANCE), len(self.events))

    def starts_at(self, time: Fraction, tags: set[str]) -> bool:
        place = self.landing(time)
        return place < len(self.events) and self.events[place].onset <= time + TOLERANCE and self.events[place].element.tag in tags


def place_clefs(mei: str) -> str:
    def place(staff: re.Match) -> str:
        text = staff.group(0)
        clefs = [tuple(map(int, clef)) for clef in TIMED_CLEF_ELEMENT.findall(text)]
        if not clefs:
            return text
        element = ET.fromstring(text)
        _, _, _, divisions = max(clefs, key=lambda clef: clef[1] > 0)
        return ET.tostring(element, encoding="unicode") if _place_in_staff(element, divisions) else text

    return re.sub(r"<staff\b[^>]*[^/]>.*?</staff>", place, mei, flags=re.S)


def _place_in_staff(staff: ET.Element, ppq: int) -> bool:
    layers = [_read(layer, ppq) for layer in staff.findall("layer")]
    originals = {clef.get(XML_ID): clef for clef in staff.iter("clef") if not clef.get("sameas")}
    if not all(TIMED_CLEF.fullmatch(name) for layer in layers for name, _ in layer.clefs) or any(
            name not in originals for layer in layers for name, _ in layer.clefs):
        return False
    opening = {name for layer in layers for name, place in layer.clefs if place == 0}
    times = {name: _time(name, name in opening) for name in originals}
    in_order = sorted(originals, key=lambda name: (times[name], int(TIMED_CLEF.fullmatch(name).group(1))))
    needed = [name for name, following in zip(in_order, [*in_order[1:], None]) if following is None or times[name] < times[following]]
    shown = {name: _shown_in(layers, times[name]) for name in needed}
    drawn = {name: next(layer for layer in layers if originals[name] in list(layer.element.iter("clef"))) for name in needed}
    fits = all(drawn[name].landing(times[name]) < len(drawn[name].events) or shown[name].landing(times[name]) == len(shown[name].events) for name in needed)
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


def _time(name: str, opening: bool) -> Fraction:
    _, above, below, _ = map(int, TIMED_CLEF.fullmatch(name).groups())
    return Fraction(above, below) if above or opening else BAR_END


def _shown_in(layers: list[Layer], time: Fraction) -> Layer:
    sounding = [layer for layer in layers if layer.starts_at(time, {"note", "chord"})]
    starting = [layer for layer in layers if layer.starts_at(time, TIMED)]
    return (sounding or starting or [max(layers, key=lambda layer: layer.end)])[0]


def _read(element: ET.Element, ppq: int) -> Layer:
    layer = Layer(element, [], [], Fraction(0))

    def walk(parent: ET.Element) -> None:
        for child in parent:
            if child.tag == "clef":
                layer.clefs.append(((child.get("sameas") or "#" + child.get(XML_ID, ""))[1:], len(layer.events)))
            elif child.tag not in TIMED:
                walk(child)
            elif child.get("grace") is None:
                layer.events.append(Event(child, parent, layer.end))
                layer.end += duration_of(child, ppq)

    walk(element)
    return layer
