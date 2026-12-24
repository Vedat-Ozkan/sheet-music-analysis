from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field

SECTION_ENDS = {"light-light", "light-heavy", "heavy-light", "heavy-heavy"}


@dataclass
class Line:
    positions: list[int] = field(default_factory=list)
    opening: dict = field(default_factory=dict)
    closing: dict = field(default_factory=dict)
    ends_a_section: bool = False


def positions_under_a_sign_of_one_line(root: ET.Element, judged: set[str]) -> list[int]:
    starts, section_ends = {1}, set()
    for part in root.iter("part"):
        for position, bar in enumerate(part.iter("measure"), start=1):
            if any(laid_out.get("new-system") == "yes" or laid_out.get("new-page") == "yes" for laid_out in bar.iter("print")):
                starts.add(position)
            for line in bar.iter("barline"):
                if line.findtext("bar-style") in SECTION_ENDS:
                    section_ends.add(position - 1 if line.get("location") == "left" else position)
    found = set()
    for part in root.iter("part"):
        lines = _lines(part, starts, section_ends)
        usual = Counter(item for line in lines for item in line.opening.items())
        for before, line, after in zip(lines, lines[1:], lines[2:]):
            if _has_a_sign_of_its_own(before, line, after, usual, judged):
                found.update(line.positions)
    return sorted(found)


def _has_a_sign_of_its_own(before: Line, line: Line, after: Line, usual: Counter, judged: set[str]) -> bool:
    between_sections = before.ends_a_section or line.ends_a_section
    return any(sign[0] in judged and sign in before.closing and line.closing[sign] == read
               and before.closing[sign] == after.opening.get(sign) != read
               and usual[sign, read] <= usual[sign, after.opening[sign]]
               and not (sign[0] == "key" and between_sections)
               for sign, read in line.opening.items())


def _lines(part: ET.Element, starts: set[int], section_ends: set[int]) -> list[Line]:
    lines, signs = [], {}
    staves = max([int(count.text) for count in part.iter("staves")], default=1)
    for position, bar in enumerate(part.iter("measure"), start=1):
        if position in starts:
            lines.append(Line())
        for element in bar:
            if element.tag == "attributes":
                _take(signs, element, staves)
            if element.tag == "note" and not lines[-1].opening:
                lines[-1].opening = dict(signs)
        lines[-1].positions.append(position)
        lines[-1].closing = dict(signs)
        lines[-1].ends_a_section = position in section_ends
    return lines


def _take(signs: dict, attributes: ET.Element, staves: int) -> None:
    for key in attributes.findall("key"):
        for staff in [key.get("number")] if key.get("number") else map(str, range(1, staves + 1)):
            signs["key", staff] = key.findtext("fifths")
    for clef in attributes.findall("clef"):
        signs["clef", clef.get("number", "1")] = tuple(clef.findtext(name) for name in ("sign", "line", "clef-octave-change"))
