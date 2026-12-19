import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from engine.render import load_toolkit, musicxml_text
from engine.score import ScoreIndex

DATA = Path(__file__).parent / "data"
SCORES = ["part_writing_bwv303.musicxml", "triplet_hensel.musicxml", "export-brahms-118-2.musicxml", "chord_symbols/amazing-grace-lead-sheet.musicxml", "export-mozart-k458.musicxml"]


def index(data: bytes) -> ScoreIndex:
    return ScoreIndex(load_toolkit(data).getMEI())


def facts(data: bytes) -> list:
    return [(bar.name, bar.length, bar.chord_symbols,
             sorted((event.staff, event.onset, event.pitch or "", event.duration, event.grace) for event in bar.events))
            for bar in index(data).measures]


def in_three_times_the_unit_from_the_middle(data: bytes) -> bytes:
    root = ET.fromstring(musicxml_text(data))
    for part in root.findall("part"):
        bars = part.findall("measure")
        divisions = int(part.findtext("measure/attributes/divisions"))
        for bar in bars[len(bars) // 2:]:
            for length in [*bar.iter("duration"), *bar.iter("offset"), *bar.iter("divisions")]:
                length.text = str(int(length.text) * 3)
        middle = bars[len(bars) // 2]
        attributes = ET.Element("attributes")
        ET.SubElement(attributes, "divisions").text = str(divisions * 3)
        middle.insert(0, attributes)
    return ET.tostring(root)


@pytest.mark.parametrize("name", SCORES)
def test_a_score_that_changes_its_time_unit_halfway_reads_the_same(name):
    data = (DATA / name).read_bytes()
    assert facts(in_three_times_the_unit_from_the_middle(data)) == facts(data)
