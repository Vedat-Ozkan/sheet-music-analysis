from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import groupby

from engine.lengths import WRITTEN, one_division
from engine.part_keys import BAR
from engine.score import METRE_OF_THE_SCORE, musicxml_unit

QUARTERS = {spelling: length for length, spelling in WRITTEN.items()} | {("256th", 0): Fraction(1, 64)}
ROUNDING = Fraction(1, 32)
SOUNDING = re.compile(r"<(?:note|chord|rest|space)\b")
LOOKS = {"common": ' sym="common"', "cut": ' sym="cut"', "single-number": ' form="num"'}


@dataclass(frozen=True)
class Metre:
    count: str
    unit: str
    symbol: str | None

    @property
    def length(self) -> Fraction:
        return Fraction(4 * sum(map(int, self.count.split("+"))), int(self.unit))

    def written(self, *, visible: bool) -> str:
        return f'<meterSig count="{self.count}" unit="{self.unit}"{LOOKS.get(self.symbol, "")} visible="{str(visible).lower()}" />'


@dataclass
class OwnMetres:
    shared: Metre
    units: dict[int, int]
    signs: dict[int, str] | None = None
    stretched: dict[int, Fraction] = field(default_factory=dict)

    def beats_of(self, staves: str | None) -> float:
        shared = int(self.shared.unit)
        return float(self.shared.length * self.units.get(int((staves or "1").split(" ")[0]), shared) / 4)


def metres_of_their_own(root: ET.Element) -> dict[str, OwnMetres]:
    parts = root.findall("part")
    if len(parts) < 2 or not all(_metre(sign) for sign in root.iter("time")):
        return {}
    for part in parts:
        one_division(part)
    staves = list(_staves(parts))
    divisions = [musicxml_unit(part.findtext("measure/attributes/divisions")) or Fraction(1) for part in parts]
    bars = list(zip(*(part.findall("measure") for part in parts)))
    found: dict[int, OwnMetres] = {}
    shared = None
    in_force = list(_in_force(bars))
    for metres, run in groupby(range(len(bars)), key=in_force.__getitem__):
        places = list(run)
        length = _length_of_the_score([bars[place] for place in places], metres, divisions)
        fitting = [metre for metre in metres if metre and metre.length == length]
        if not fitting:
            continue
        shared = shared if shared in fitting else fitting[0]
        units = {staff: int((metre or shared).unit) for metre, numbers in zip(metres, staves) for staff in numbers}
        for place in places:
            own = OwnMetres(shared, units, _signs_apart(bars[place], in_force[place - 1], staves) if place else None)
            filled = any(metre and metre.length == length == filled_length(bar, unit) for bar, metre, unit in zip(bars[place], metres, divisions))
            for bar, metre, unit, numbers in zip(bars[place], metres, divisions, staves):
                if filled and metre and _stretch(bar, unit, metre.length, length):
                    own.stretched |= dict.fromkeys(numbers, length / metre.length)
            if own.signs or len(set(metres)) > 1:
                found[place] = own
    if any(own.stretched for own in found.values()):
        for part in parts:
            _in_whole_numbers(part)
    for place in found:
        bars[place][0].set("id", bars[place][0].get("id") or f"own-metres-{place}")
    return {bars[place][0].get("id"): own for place, own in found.items()}


def _metre(sign: ET.Element) -> Metre | None:
    count, unit = (" ".join(element.text or "" for element in sign.findall(tag)) for tag in ("beats", "beat-type"))
    readable = re.fullmatch(r"[1-9]\d*(\+\d+)*", count) and re.fullmatch(r"[1-9]\d*", unit) and sign.get("number") is None
    return Metre(count, unit, sign.get("symbol")) if readable else None


def _staves(parts: list[ET.Element]) -> Iterator[range]:
    first = 1
    for part in parts:
        count = part.findtext("measure/attributes/staves", "")
        numbers = range(first, first + (max(int(count), 1) if count.isdigit() else 1))
        yield numbers
        first = numbers.stop


def _in_force(bars: list[tuple[ET.Element, ...]]) -> Iterator[tuple[Metre | None, ...]]:
    metres: tuple[Metre | None, ...] = (None,) * len(bars[0]) if bars else ()
    for bar in bars:
        stated = [measure.find("attributes/time") for measure in bar]
        metres = tuple(metre if sign is None else _metre(sign) for metre, sign in zip(metres, stated))
        yield metres


def _signs_apart(bar: tuple[ET.Element, ...], before: tuple[Metre | None, ...], staves: list[range]) -> dict[int, str] | None:
    signs = [_sign(measure.find("attributes/time"), metre) for measure, metre in zip(bar, before)]
    return {staff: sign for sign, numbers in zip(signs, staves) if sign for staff in numbers} if len(set(signs)) > 1 else None


def _sign(stated: ET.Element | None, before: Metre | None) -> str | None:
    if stated is None:
        return None
    metre, visible = _metre(stated), stated.get("print-object") != "no"
    says_nothing_new = not visible and before and (metre.count, metre.unit) == (before.count, before.unit)
    return None if says_nothing_new else metre.written(visible=visible)


def _length_of_the_score(bars: list[tuple[ET.Element, ...]], metres: tuple[Metre | None, ...], divisions: list[Fraction]) -> Fraction | None:
    lengths = [metre.length for metre in metres if metre]
    if len(set(lengths)) < 2:
        return next(iter(lengths), None)
    by_rests, by_steps_back = Counter(), Counter()
    for measure, metre, unit in (of_part for bar in bars for of_part in zip(bar, metres, divisions)):
        for element in measure if metre else ():
            time = _time(element) / unit
            if element.tag == "backup":
                by_steps_back[time] += time in lengths
            elif element.find("rest") is not None:
                length = time * metre.length / (written_length(element) or metre.length)
                by_rests[length] += length in lengths and length != metre.length
    for said in (by_rests, by_steps_back, Counter(lengths)):
        most = max(said.values(), default=0)
        if most:
            return max(length for length, times in said.items() if times == most)
    return None


def _time(element: ET.Element) -> Fraction:
    silent = element.tag not in ("note", "backup", "forward") or element.find("grace") is not None
    return Fraction(0) if silent else Fraction(element.findtext("duration") or 0)


def written_length(note: ET.Element) -> Fraction | None:
    length = QUARTERS.get((note.findtext("type"), len(note.findall("dot"))))
    if length is None or note.find("time-modification") is None:
        return length
    normal, actual = (musicxml_unit(note.findtext(f"time-modification/{notes}")) for notes in ("normal-notes", "actual-notes"))
    return length * normal / actual if normal and actual else None


def filled_length(bar: ET.Element, unit: Fraction) -> Fraction:
    now = full = Fraction(0)
    for element in bar:
        if element.find("chord") is None:
            now += _time(element) / unit * (-1 if element.tag == "backup" else 1)
            full = max(full, now)
    return full


def write_exact_lengths(root: ET.Element) -> None:
    for part in root.findall("part"):
        unit = Fraction(1)
        for bar in part.findall("measure"):
            unit = musicxml_unit(bar.findtext("attributes/divisions")) or unit
            _write_exact_lengths_in(bar, unit)


def _write_exact_lengths_in(bar: ET.Element, unit: Fraction) -> None:
    now = then = Fraction(0)
    moved = {now: then}
    for element in bar:
        time = new = _time(element)
        if element.tag == "backup":
            time, new = -time, moved.get(now - time, then - time) - then
        elif time and element.find("time-modification") is not None and (written := written_length(element)) and abs(written * unit - time) < 1:
            new = written * unit
        if new != time:
            element.find("duration").text = str(float(abs(new)))
        if element.find("chord") is None:
            now, then = now + time, then + new
            moved[now] = then


def _stretch(bar: ET.Element, unit: Fraction, own: Fraction, shared: Fraction) -> bool:
    ratio = shared / own
    if ratio == 1 or any(((musicxml_unit(normal.text) or 0) * ratio).denominator > 1 for normal in bar.iterfind("note/time-modification/normal-notes")):
        return False
    now = then = full = before = Fraction(0)
    times = {}
    for element in bar:
        time = new = _time(element) / unit
        if not time:
            continue
        if element.tag == "backup":
            new = then if time == now else time
        elif element.tag == "note":
            written = written_length(element)
            new = shared if element.find("rest") is not None and not written else (written or time) * ratio
        times[element] = new
        if element.find("chord") is None:
            now += -time if element.tag == "backup" else time
            then += -new if element.tag == "backup" else new
        if element.tag == "note":
            full, before = max(full, then), max(before, now)
    in_step = filled_length(bar, unit) == shared and all(abs(_time(note) / unit - written) < ROUNDING for note in times if (written := written_length(note)))
    if in_step or abs(full - shared) >= ROUNDING:
        return False
    for element, time in times.items():
        element.find("duration").text = str(time * unit)
    for offset in bar.iter("offset"):
        offset.text = str(Fraction(offset.text or 0) * full / before)
    return any(written_length(element) for element in times)


def _in_whole_numbers(part: ET.Element) -> None:
    numbers = [element for element in part.iter() if element.tag in ("divisions", "duration", "offset") and element.text]
    scale = math.lcm(*(Fraction(number.text).denominator for number in numbers))
    for number in numbers if scale > 1 else []:
        number.text = str(int(Fraction(number.text) * scale))


def place_metres(mei: str, own: dict[str, OwnMetres]) -> str:
    if not own:
        return mei
    pieces = BAR.split(mei)
    found = [own.get(_attribute(bar, "xml:id")) for bar in pieces[1::2]]
    for number, metres in enumerate(found):
        place = 2 * number
        pieces[place + 1] = _counted_in_the_shared_unit(pieces[place + 1], found[number:])
        if metres is None:
            continue
        pieces[place] = _signs(pieces[place], metres, opening=not place)
        for staff, ratio in metres.stretched.items():
            pieces[place + 1] = _staff(staff).sub(lambda drawn: _grouped(drawn.group(0), ratio), pieces[place + 1])
        last = max(metres.units)
        if metres.units[last] != int(metres.shared.unit):
            pieces[place + 1] = _staff(last).sub(lambda drawn: re.sub(r"<layer\b[^>]*(?<!/)>", lambda layer: layer.group(0) + metres.shared.written(visible=False), drawn.group(0)), pieces[place + 1])
    return "".join(pieces)


def _staff(number: int) -> re.Pattern[str]:
    return re.compile(rf'<staff\b[^>]*\bn="{number}".*?</staff>', flags=re.S)


def _attribute(tag: str, name: str) -> str:
    found = re.search(rf'\b{name}="([^"]*)"', tag)
    return found.group(1) if found else ""


def _counted_in_the_shared_unit(bar: str, found: list[OwnMetres | None]) -> str:
    def beat(staff: str, metres: OwnMetres | None, written: str) -> str:
        if metres is None:
            return written
        shared = int(metres.shared.unit)
        return f"{(float(written) - 1) * shared / metres.units.get(int(staff or 1), shared) + 1:g}"

    def sign(tag: re.Match[str]) -> str:
        staff = _attribute(tag.group(0), "staff").split(" ")[0]
        begun = re.sub(r'\btstamp="([^"]*)"', lambda at: f'tstamp="{beat(staff, found[0], at.group(1))}"', tag.group(0))
        return re.sub(r'\btstamp2="(\d+)m\+([^"]*)"', lambda at: f'tstamp2="{at.group(1)}m+{beat(staff, (found[int(at.group(1)):] or [None])[0], at.group(2))}"', begun)

    return re.sub(r'<\w+\b[^>]*\btstamp2?="[^>]*>', sign, bar)


def _signs(definitions: str, metres: OwnMetres, *, opening: bool) -> str:
    if not opening and metres.signs is None:
        return definitions
    if not opening:
        definitions = re.sub(r"<meterSig\b[^>]*/>", "", definitions)
    if "<scoreDef" not in definitions:
        definitions += "<scoreDef></scoreDef>"
    definitions = re.sub(r"<scoreDef\b", f'<scoreDef type="{METRE_OF_THE_SCORE}{metres.shared.count}/{metres.shared.unit}"', definitions, count=1)
    if opening:
        return definitions
    if "</staffGrp>" not in definitions:
        definitions = definitions.replace("</scoreDef>", "<staffGrp></staffGrp></scoreDef>")
    for staff, sign in metres.signs.items():
        if f'<staffDef n="{staff}">' not in definitions:
            definitions = definitions.replace("</staffGrp>", f'<staffDef n="{staff}"></staffDef></staffGrp>')
        definitions = re.sub(rf'(<staffDef n="{staff}">.*?)</staffDef>', rf"\1{sign}</staffDef>", definitions, flags=re.S)
    return definitions


def _grouped(staff: str, ratio: Fraction) -> str:
    staff = re.sub(r'(<tuplet\b[^>]*\bnumbase=")(\d+)', lambda group: group.group(1) + str(int(group.group(2)) * ratio), staff)
    group = f'<tuplet num="{ratio.denominator}" numbase="{ratio.numerator}" num.visible="false" bracket.visible="false">'
    return re.sub(r"(<layer\b[^>]*(?<!/)>)(.*?)(</layer>)",
                  lambda layer: f"{layer.group(1)}{group}{layer.group(2)}</tuplet>{layer.group(3)}" if SOUNDING.search(layer.group(2)) else layer.group(0),
                  staff, flags=re.S)
