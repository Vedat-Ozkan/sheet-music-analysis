from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator

from engine.score import MEI, XML_ID, ScoreIndex
from engine.stacked_voices import within

OTHER_WAY = {"up": "down", "down": "up"}
LEAVES_ITS_DOTS = re.compile(r'<(?:note|chord)\b(?=[^>]*\sdots\.ges=)[^>]*\sxml:id="([^"]+)"')
DOTS = re.compile(r'<g id="[^"]+" class="dots">(?:\s*<g id="bbox-[^"]+"[^>]*>.*?</g>)?(?:\s*<ellipse\b[^>]*/>)*\s*</g>', re.S)
SIDE = {"up": "above", "down": "below"}
WHITE = {"2", "1", "breve", "long"}


class OneDotOnASharedHead:
    def __init__(self, toolkit):
        self._toolkit = toolkit
        self._without_dots: set[str] = set()

    def __getattr__(self, name: str):
        return getattr(self._toolkit, name)

    def loadData(self, data: str) -> bool:
        self._without_dots = set(LEAVES_ITS_DOTS.findall(data)) if " dots.ges=" in data else set()
        return self._toolkit.loadData(data)

    def renderToSVG(self, page: int = 1) -> str:
        svg = self._toolkit.renderToSVG(page)
        for id in self._without_dots & set(re.findall(r'<g id="([^"]+)"', svg)) if self._without_dots else ():
            svg = within(svg, id, lambda sound: DOTS.sub("", sound))
        return svg


def give_shared_heads_their_stems(mei: str) -> str:
    if not re.search(r'<note\b[^>]*\svisible="false"', mei):
        return mei
    root = ET.fromstring(mei)
    chords = {note: chord for chord in root.iter(f"{MEI}chord") for note in chord.iter(f"{MEI}note")}
    unprinted = [[note for note in beam if not _printed(note)] for beam in _beams(root)]
    unprinted = [notes for notes in unprinted if notes and all(note.get("stem.dir") in OTHER_WAY and note not in chords for note in notes)]
    if not unprinted:
        return mei
    places = {event.id: (event.segment, event.staff, event.onset, event.pitch) for measure in ScoreIndex(mei).measures for event in measure.events if event.pitch and not event.grace}
    printed = {(*places[note.get(XML_ID)], chords.get(note, note).get("stem.dir")): chords.get(note, note)
               for note in root.iter(f"{MEI}note") if _printed(note) and note.get(XML_ID) in places}
    owners = {}
    for notes in unprinted:
        found = [printed.get((*places.get(note.get(XML_ID), ()), OTHER_WAY[note.get("stem.dir")])) for note in notes]
        if all(owner is not None for owner in found):
            owners |= dict(zip(notes, found))
    changes = {id: change for note, owner in owners.items() for id, change in _with_a_stem(note, owner).items()}
    mei = re.sub(r'<(?:note|chord)\b[^>]*\sxml:id="([^"]+)"[^>]*>', lambda tag: _changed(tag.group(0), changes[tag.group(1)]) if tag.group(1) in changes else tag.group(0), mei)
    return _slurs_on_the_owners_side(mei, {note.get(XML_ID): owner for note, owner in owners.items()})


def _beams(root: ET.Element) -> Iterator[list[ET.Element]]:
    for beam in root.iter(f"{MEI}beam"):
        yield list(beam.iter(f"{MEI}note"))
    ends = {span.get("startid", "")[1:]: span.get("endid", "")[1:] for span in root.iter(f"{MEI}beamSpan")}
    for layer in root.iter(f"{MEI}layer") if ends else ():
        sounds = [sound for sound in layer.iter() if sound.tag in (f"{MEI}note", f"{MEI}chord")]
        names = [sound.get(XML_ID) for sound in sounds]
        for first, name in enumerate(names):
            if ends.get(name) in names[first:]:
                yield [sound for sound in sounds[first:names.index(ends[name]) + 1] if sound.tag == f"{MEI}note"]


def _printed(note: ET.Element) -> bool:
    return note.get("visible") != "false"


def _with_a_stem(note: ET.Element, owner: ET.Element) -> dict[str, dict[str, str | None]]:
    id, dots = note.get(XML_ID), note.get("dots")
    if owner.get("dur") in WHITE:
        return {id: {"visible": None, "head.visible": "false"}}
    if dots and not owner.get("dots"):
        return {id: {"visible": None}, owner.get(XML_ID): {"dots": dots, "dots.ges": "0"}}
    return {id: {"visible": None, "dots": owner.get("dots"), "dots.ges": dots or "0"}}


def _changed(tag: str, attributes: dict[str, str | None]) -> str:
    for name, value in attributes.items():
        tag = re.sub(rf'\s{re.escape(name)}="[^"]*"', "", tag)
        tag = re.sub(r"^<\w+", lambda start: f'{start.group(0)} {name}="{value}"', tag) if value else tag
    return tag


def _slurs_on_the_owners_side(mei: str, owners: dict[str, ET.Element]) -> str:
    def moved(slur: re.Match) -> str:
        side = re.search(r'\bcurvedir="(\w+)"', slur.group(0))
        return re.sub(r'(\b(?:start|end)id="#)([^"]+)', lambda end: end.group(1) + owners[end.group(2)].get(XML_ID)
                      if end.group(2) in owners and SIDE[owners[end.group(2)].get("stem.dir")] == side.group(1) else end.group(0), slur.group(0)) if side else slur.group(0)

    return re.sub(r"<slur\b[^>]*>", moved, mei)
