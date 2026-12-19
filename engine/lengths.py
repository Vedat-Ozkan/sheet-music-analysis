from __future__ import annotations

import math
import xml.etree.ElementTree as ET

from engine.score import musicxml_unit


def one_division(part: ET.Element) -> bool:
    units = [int(unit) for element in part.findall("measure/attributes/divisions") if (unit := musicxml_unit(element.text))]
    if len(set(units)) < 2 or 0 in units:
        return False
    common = math.lcm(*units)
    current = units[0]
    for measure in part.iter("measure"):
        for element in measure:
            divisions = element.find("divisions") if element.tag == "attributes" else None
            if divisions is not None and (unit := musicxml_unit(divisions.text)):
                current = int(unit)
                divisions.text = str(common)
            for length in element.findall("duration") + list(element.iter("offset")):
                if length.text:
                    length.text = str(round(float(length.text) * common / current))
    return True
