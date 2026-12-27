from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from engine.score import ALTERATIONS, MEI, XML_ID, fifths_of_signature

SHARPS = "fcgdaeb"
SHOWN = {1: "s", 2: "x", 0: "n", -1: "f", -2: "ff"}


def show_signs_of_notes_tied_in(mei: str, ties: dict[str, str]) -> str:
    if not ties:
        return mei
    root = ET.fromstring(mei)
    tied_in = set(ties.values())
    shared, own, signs = 0, {}, {}
    for element in root.iter():
        signature = element.find(f"{MEI}keySig") if element.tag in (f"{MEI}scoreDef", f"{MEI}staffDef") else None
        if signature is not None and element.tag == f"{MEI}scoreDef":
            shared, own = fifths_of_signature(signature.get("sig", "0")), {}
        elif signature is not None:
            own[element.get("n")] = fifths_of_signature(signature.get("sig", "0"))
        elif element.tag == f"{MEI}staff":
            fifths = own.get(element.get("n"), shared)
            notes = list(element.iter(f"{MEI}note"))
            for place, note in enumerate(notes):
                if note.get(XML_ID) in tied_in and _has_no_sign(note) and _altered(note) != _altered_by_the_key(note.get("pname"), fifths):
                    signs[note.get(XML_ID)] = SHOWN[_altered(note)]
                    on_its_line = [later for later in notes[place + 1:] if (later.get("pname"), later.get("oct")) == (note.get("pname"), note.get("oct"))]
                    other = next((later for later in on_its_line if _altered(later) != _altered(note)), None)
                    if other is not None and _has_no_sign(other):
                        signs[other.get(XML_ID)] = SHOWN[_altered(other)]
    return re.sub(r'<note\b(?=[^>]*\bxml:id="([^"]+)")', lambda note: f'<note accid="{signs[note[1]]}"' if note[1] in signs else note[0], mei) if signs else mei


def _has_no_sign(note: ET.Element) -> bool:
    return not any(holder.get("accid") for holder in (note, *note.findall(f"{MEI}accid")))


def _altered(note: ET.Element) -> int:
    return next((ALTERATIONS[sign] for holder in (note, *note.findall(f"{MEI}accid")) for sign in (holder.get("accid"), holder.get("accid.ges")) if sign in ALTERATIONS), 0)


def _altered_by_the_key(letter: str, fifths: int) -> int:
    place = SHARPS.index(letter)
    return (fifths > place) - (-fifths > 6 - place)
