import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from engine.render import load_toolkit, musicxml_text
from engine.score import ScoreIndex

DATA = Path(__file__).parent / "data"
SCORES = ["part_writing_bwv303.musicxml", "triplet_mayer.musicxml", "export-brahms-118-2.musicxml", "chord_symbols/amazing-grace-lead-sheet.musicxml", "export-mozart-k458.musicxml"]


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


def with_chord_names_at_the_start_of_the_bar(data: bytes) -> bytes:
    root = ET.fromstring(musicxml_text(data))
    for bar in root.iter("measure"):
        cursor = 0
        for element in list(bar):
            if element.tag == "harmony":
                bar.remove(element)
                ET.SubElement(element, "offset").text = str(cursor)
                bar.insert(next(place for place, other in enumerate(bar) if other.tag == "note"), element)
            elif element.find("chord") is None:
                cursor += int(element.findtext("duration") or 0)
    return ET.tostring(root)


def test_chord_names_placed_by_an_offset_stay_on_their_beats_when_the_time_unit_changes():
    data = (DATA / "chord_symbols/amazing-grace-lead-sheet.musicxml").read_bytes()
    moved = with_chord_names_at_the_start_of_the_bar(data)
    chords = [bar.chord_symbols for bar in index(data).measures]
    assert any(at for bar in chords for at, _ in bar)
    assert [bar.chord_symbols for bar in index(in_three_times_the_unit_from_the_middle(moved)).measures] == chords


BLANKS = ["<duration/>", "<offset/>", "<divisions/>", "<divisions>two</divisions>"]


@pytest.mark.parametrize("blank", BLANKS)
def test_a_blank_number_does_not_stop_a_score_that_changes_its_time_unit(blank):
    data = in_three_times_the_unit_from_the_middle((DATA / "chord_symbols/amazing-grace-lead-sheet.musicxml").read_bytes())
    root = ET.fromstring(data)
    bar = root.findall("part/measure")[-1]
    holder = ET.SubElement(bar, {"<duration/>": "forward", "<offset/>": "direction"}.get(blank, "attributes"))
    holder.append(ET.fromstring(blank))
    assert len(index(ET.tostring(root)).measures) == len(index(data).measures)
