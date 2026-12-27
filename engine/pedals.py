from __future__ import annotations

import copy
import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from collections.abc import Collection
from fractions import Fraction

from engine.broken_marks import Sign, advance, number, signs_of, timed

PED_BEFORE_THE_LINE, STAR_SOON_AFTER_ITS_PED = "ped-before-the-line", "star-soon-after-its-ped"
UNSEEN = {"#00000000", "#FFFFFF"}
UNKNOWN_TO_THE_ENGRAVER = {"discontinue": "stop", "resume": "start"}
BEFORE_THE_BAR_LINE, ROOM_FOR_A_PED, SOON = Fraction(1, 2), 1, Fraction(1, 2)


def pedals_as_printed(text: str) -> str:
    try:
        return _settled(text) if "<pedal" in text else text
    except (ET.ParseError, ValueError):
        return text


def pedals_as_held(text: str) -> str:
    return re.sub(r'(<pedal\b[^>]*?\btype=")(discontinue|resume)"', lambda pedal: f'{pedal[1]}{UNKNOWN_TO_THE_ENGRAVER[pedal[2]]}"', text)


def _settled(text: str) -> str:
    root = ET.fromstring(text)
    for part in root.findall("part"):
        _stand_alone(part.findall("measure"))
        printed: dict[tuple, list[Sign]] = {}
        on_two_staves = any(int(staves.text) > 1 for staves in part.iterfind("measure/attributes/staves"))
        for sign in signs_of(part.findall("measure"), "pedal"):
            if _is_printed(sign.element):
                if on_two_staves and sign.staff in ("1", "2"):
                    _under_the_lower_staff(sign.direction)
                printed.setdefault((sign.staff, sign.bar, sign.at), []).append(sign)
            else:
                sign.remove()
        for together in printed.values():
            _settle(together)
        _drop_ends_of_no_line(part.findall("measure"))
        _stars_before_the_bar_line(part.findall("measure"))
    return ET.tostring(root, encoding="unicode")


def _stand_alone(bars: list[ET.Element]) -> None:
    for sign in signs_of(bars, "pedal"):
        if len(sign.direction.findall("direction-type/*")) > 1:
            alone = ET.Element("direction", sign.direction.attrib)
            ET.SubElement(alone, "direction-type").append(sign.element)
            alone.extend(copy.deepcopy([*sign.direction.findall("offset"), *sign.direction.findall("voice"), *sign.direction.findall("staff")]))
            sign.bar.insert(list(sign.bar).index(sign.direction) + 1, alone)
            sign.remove()


def pedals_side_by_side(mei: str) -> str:
    mei = re.sub(rf'(<pedal\b[^>]*?) color="{PED_BEFORE_THE_LINE}"([^>]*?) form="line"', r'\1\2 form="pedline"', mei)
    return mei.replace(f'color="{STAR_SOON_AFTER_ITS_PED}"', 'ho="1.5"')


def _under_the_lower_staff(direction: ET.Element) -> None:
    staff = direction.find("staff")
    if staff is None:
        staff = ET.SubElement(direction, "staff")
    staff.text = "2"
    direction.set("placement", "below")


def _is_printed(pedal: ET.Element) -> bool:
    return "type" in pedal.attrib and pedal.get("color") not in UNSEEN and (pedal.get("line") == "yes" or pedal.get("sign") != "no" and pedal.get("type") != "discontinue")


def _settle(together: list[Sign]) -> None:
    for sign in together:
        pedal = sign.element
        for height in ("default-y", "relative-y"):
            pedal.attrib.pop(height, None)
        pedal.set("type", UNKNOWN_TO_THE_ENGRAVER.get(pedal.get("type"), pedal.get("type")))
        if pedal.get("line") == pedal.get("sign") == "yes" and pedal.get("type") == "start":
            pedal.set("color", PED_BEFORE_THE_LINE)
    lines = _once_of_each([sign for sign in together if sign.element.get("line") == "yes" and sign.element.get("type") != "stop"])
    for change in [sign for sort, sign in lines.items() if sort == "change"]:
        _change_the_line(change, lines.keys())
    signs = _once_of_each([sign for sign in together if sign.element.get("line") != "yes"])
    if len(signs) > 1:
        first, *others = signs.values()
        first.element.set("type", "change")
        for sign in others:
            sign.remove()


def _once_of_each(signs: list[Sign]) -> dict[str, Sign]:
    kept: dict[str, Sign] = {}
    for sign in signs:
        if kept.setdefault(sign.element.get("type"), sign) is not sign:
            sign.remove()
    return kept


def _drop_ends_of_no_line(bars: list[ET.Element]) -> None:
    running: Counter[str] = Counter()
    lines = [sign for sign in signs_of(bars, "pedal") if sign.element.get("line") == "yes"]
    for sign in sorted(lines, key=lambda sign: (sign.at, sign.element.get("type") == "start")):
        if sign.element.get("type") == "start":
            running[sign.staff] += 1
        elif running[sign.staff]:
            running[sign.staff] -= 1
        else:
            sign.remove()


def _stars_before_the_bar_line(bars: list[ET.Element]) -> None:
    ends, last = defaultdict(Fraction), defaultdict(Fraction)
    quarter = {}
    for bar, element, time, divisions in timed(bars):
        quarter[bar] = divisions
        if element.tag == "note":
            ends[bar] = max(ends[bar], time + (advance(element) if element.find("chord") is None else 0) / divisions)
            last[bar] = max(last[bar], time)
    pressed = Fraction(-1)
    for sign in signs_of(bars, "pedal"):
        if sign.element.get("line") == "yes":
            continue
        if sign.element.get("type") != "stop":
            pressed = sign.at
            continue
        if sign.at - pressed <= SOON:
            sign.element.set("color", STAR_SOON_AFTER_ITS_PED)
        if sign.at == ends[sign.bar] and sign.at - pressed > ROOM_FOR_A_PED:
            offset = sign.direction.find("offset")
            if offset is None:
                offset = ET.Element("offset")
                sign.direction.insert(1, offset)
            offset.text = str(int(number(offset.text) - min(BEFORE_THE_BAR_LINE, ends[sign.bar] - last[sign.bar]) * quarter[sign.bar]))


def _change_the_line(change: Sign, beside: Collection[str]) -> None:
    if "start" not in beside:
        anew = copy.deepcopy(change.direction)
        anew.find("direction-type/pedal").set("type", "start")
        change.bar.insert(list(change.bar).index(change.direction) + 1, anew)
    change.element.set("type", "stop")
