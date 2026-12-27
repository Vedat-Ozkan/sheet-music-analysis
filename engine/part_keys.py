from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import defaultdict

from engine.score import signature_of_fifths

BAR = re.compile(r"(<measure\b.*?</measure>)", flags=re.S)


def leave_out_hidden_keys(root: ET.Element) -> bool:
    hidden = [(attributes, key) for attributes in root.iter("attributes") for key in attributes.findall("key[@print-object='no']")]
    opening = root.findall("part/measure[1]/attributes/key")
    none_shown_at_first = all(key.get("print-object") == "no" for key in opening)
    for attributes, key in hidden:
        if none_shown_at_first and key in opening:
            key.clear()
            ET.SubElement(key, "fifths").text = "0"
        else:
            attributes.remove(key)
    return bool(hidden)


def keys_of_their_own(root: ET.Element) -> dict[str, dict[int, int]]:
    stated: dict[int, dict[int, int]] = defaultdict(dict)
    given_to_all: dict[int, int] = {}
    bars: dict[int, ET.Element] = {}
    staves = 0
    for part in root.findall("part"):
        count = part.findtext("measure/attributes/staves", "")
        own = range(staves + 1, staves + 1 + (max(int(count), 1) if count.isdigit() else 1))
        for place, bar in enumerate(part.findall("measure")):
            bars.setdefault(place, bar)
            for key in bar.findall("attributes/key"):
                if not staves and (place or bar.find("attributes/measure-style/multiple-rest") is not None):
                    given_to_all.setdefault(place, _fifths(key))
                stated[place] |= {staff: _fifths(key) for number, staff in enumerate(own, 1) if key.get("number", str(number)) == str(number)}
        staves = own[-1]
    in_force = dict.fromkeys(range(1, staves + 1), 0)
    found = {}
    for place in sorted(stated):
        before, in_force = in_force, in_force | stated[place]
        drawn = {given_to_all[place]} if place in given_to_all else set()
        if drawn != set(in_force.values()) and (drawn or place and in_force != before):
            identity = bars[place].get("id") or f"own-keys-{place}"
            bars[place].set("id", identity)
            found[identity] = in_force if place and in_force != before else {}
    return found


def _fifths(key: ET.Element) -> int:
    fifths = key.findtext("fifths", "").strip()
    return int(fifths) if re.fullmatch(r"[-+]?\d", fifths) else 0


def place_keys(mei: str, own: dict[str, dict[int, int]]) -> str:
    if not own:
        return mei
    pieces = BAR.split(mei)
    for place in range(0, len(pieces) - 1, 2):
        identity = re.search(r'\bxml:id="([^"]*)"', pieces[place + 1])
        if identity and identity.group(1) in own:
            pieces[place] = _redefined(pieces[place], own[identity.group(1)])
    return "".join(pieces)


def _redefined(definitions: str, keys: dict[int, int]) -> str:
    opening, end, between = definitions.rpartition("</staffGrp>")
    definitions = opening + end + re.sub(r"<keySig\b[^>]*/>", "", between)
    if not keys:
        return definitions
    staves = "".join(f'<staffDef n="{staff}">{_signature(fifths)}</staffDef>' for staff, fifths in keys.items() if fifths)
    signatures = _signature(0) + (f"<staffGrp>{staves}</staffGrp>" if staves else "")
    before, closing, after = definitions.rpartition("</scoreDef>")
    return f"{before}{signatures}{closing}{after}" if closing else f"{definitions}<scoreDef>{signatures}</scoreDef>"


def _signature(fifths: int) -> str:
    return f'<keySig sig="{signature_of_fifths(fifths)}" />'
