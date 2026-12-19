from __future__ import annotations

import math
import xml.etree.ElementTree as ET


def one_division(part: ET.Element) -> bool:
    changes = part.findall("measure/attributes/divisions")
    values = {int(float(element.text)) for element in changes}
    if len(values) < 2 or 0 in values:
        return False
    common = math.lcm(*values)
    current = int(float(changes[0].text))
    for measure in part.iter("measure"):
        for element in measure:
            divisions = element.find("divisions") if element.tag == "attributes" else None
            if divisions is not None:
                current = int(float(divisions.text))
                divisions.text = str(common)
            for length in element.findall("duration") + list(element.iter("offset")):
                length.text = str(round(float(length.text) * common / current))
    return True
