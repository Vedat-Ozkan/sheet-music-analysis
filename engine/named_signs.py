from __future__ import annotations

import functools
import re
import xml.etree.ElementTree as ET
from importlib.resources import files
from xml.sax.saxutils import quoteattr, unescape

TEXT_TAG = re.compile(r"</?(?:b|i|u|s|sub|sup|font|sym)\b[^<>]*>")
NAMED_SYMBOL = re.compile(r"<sym>(\w+)</sym>")
ENDING = re.compile(r"""<ending\b(?=[^>]*\btype=["']start)(?=[^>]*\bnumber=["']([^"']*))[^>]*?(?:/>|>([^<]*)</ending>)""")
ORNAMENTS = {"ornamentTrill": "trill-mark", "ornamentTurn": "turn", "ornamentShortTrill": "inverted-mordent"}


def write_named_signs(root: ET.Element) -> bool:
    return any([_words_without_tags(root), _ornaments_by_their_names(root), _open_notes(root)])


def _words_without_tags(root: ET.Element) -> bool:
    tagged = [words for words in root.iter() if words.tag in ("words", "other-dynamics") and TEXT_TAG.search(words.text or "")]
    for words in tagged:
        words.text = TEXT_TAG.sub("", NAMED_SYMBOL.sub(lambda symbol: _symbols().get(symbol[1], ""), words.text))
    return bool(tagged)


def _ornaments_by_their_names(root: ET.Element) -> bool:
    named = [(notations, group, sign) for notations in root.iter("notations") if notations.get("print-object") != "no"
             for group in notations.findall("articulations") for sign in group.findall("other-articulation") if sign.get("smufl") in ORNAMENTS]
    for notations, group, sign in named:
        group.remove(sign)
        placement = {"placement": sign.get("placement")} if sign.get("placement") else {}
        ET.SubElement(ET.SubElement(notations, "ornaments"), ORNAMENTS[sign.get("smufl")], placement)
    return bool(named)


def print_endings_with_their_words(mei: str, musicxml: str) -> str:
    endings = next(filter(None, (ENDING.findall(part) for part in musicxml.split("<part "))), [])
    if [number for number, _ in endings] != re.findall(r'<ending\b[^>]*\bn="([^"]*)"', mei):
        return mei
    printed = (text.strip() if text.strip() and re.findall(r"\d+", text) != re.findall(r"\d+", number) else number for number, text in endings)
    return re.sub(r'(<ending\b[^>]*\bn=)"[^"]*"', lambda ending: ending[1] + quoteattr(unescape(next(printed))), mei)


def _open_notes(root: ET.Element) -> bool:
    circles = [sign for group in root.iter("technical") for sign in group.findall("open")]
    for circle in circles:
        circle.tag = "open-string"
    return bool(circles)


@functools.cache
def _symbols() -> dict[str, str]:
    table = (files("verovio") / "data/Leipzig.xml").read_text()
    return {name: chr(int(code, 16)) for code, name in re.findall(r'<g c="(\w+)"[^>]*\bn="(\w+)"', table)}
