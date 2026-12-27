import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from engine import correct, piano
from engine.broken_marks import timed
from engine.export import export_midi, export_musicxml
from engine.render import load_toolkit, score_index
from engine.score import MEI
from tests.data_files import data_files
from tests.test_performance import onsets

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests/data"
sys.path.insert(0, str(ROOT / "tools"))

from page_gate import boxes, in_the_file, measure, numbered_notes, ours

CORELLI = DATA / "homr/corelli-op3-7-reading.musicxml"
SVG = "{http://www.w3.org/2000/svg}"
BARLINE = DATA / "clefs/written-by-us-clef-at-the-barline.musicxml"

MOZART = DATA / "clefs/mozart-k465-ii-bars-52-60-openscore.musicxml"
FAURE = DATA / "clefs/faure-op121-iii-bars-35-36-59-60-openscore.musicxml"
FIRST_VIOLIN_IN_THE_EDITORS_FILE = {
    MOZART: "A4 Bb4 C5 F5 G5 F5 E5 F5 G5 A5 Bb5 Bb5 G5 E5 C5 Bb4 A4 F5 F5 D5 C5 A5 G5 F5 E5 D5 C5 Bb4 Bb4 A4 G4 F4 F4 C5 C5 "
            "G5 F5 Eb5 D5 C5 Bb4 A4 C5 Bb4 Bb4 A4 C5 B4 D5 C5 C5 B4 D5 C5 Eb5 D5 D5 C#5 Eb5 D5",
    FAURE: "A5 A5 G5 G5 A5 G#4 G#4 A4",
}


def misread(file: bytes, bars: tuple[int, int] | None = None) -> list[str]:
    score, notes = numbered_notes(file)
    found = measure(ours(score, None, bars, False) | {"seconds": 0}, in_the_file(score, notes), notes)["card"]
    return found["notes read at another pitch"] + found["notes without a clef"]


def clefs_on(file: bytes) -> list[int]:
    score, _ = numbered_notes(file)
    [page] = map(ET.fromstring, ours(score, None, None, False)["card"])
    return [sum(sign.get("class") == "clef" and sign.find(f"{SVG}use") is not None for sign in bar.iter(f"{SVG}g"))
            for bar in page.iter(f"{SVG}g") if bar.get("class") == "measure"]


@pytest.mark.parametrize("passage", data_files("clefs/*.musicxml") + data_files("octave_lines/*-openscore.musicxml"), ids=lambda passage: passage.stem)
def test_every_note_is_read_off_the_page_at_its_pitch(passage):
    assert misread(passage.read_bytes()) == []


@pytest.mark.parametrize("name", ["hold-until-40", "a..b"])
def test_an_octave_line_reaches_its_notes_whatever_the_file_calls_them(name):
    score, notes = numbered_notes((DATA / "octave_lines/kralik-die-bekehrte-bar-40-openscore.musicxml").read_bytes())
    root = ET.fromstring(score)
    first = next(note for note in root.findall("part")[-1].iter("note") if note.findtext("pitch/step") == "G" and note.findtext("pitch/octave") == "5")
    notes[name] = notes.pop(first.get("id"))
    first.set("id", name)
    score = ET.tostring(root)
    assert measure(ours(score, None, None, False) | {"seconds": 0}, in_the_file(score, notes), notes)["card"]["notes read at another pitch"] == []


@pytest.mark.parametrize("passage", data_files("clefs/*.musicxml"), ids=lambda passage: passage.stem)
def test_every_line_begins_with_the_clef_its_notes_are_read_by(passage):
    bars = [bar.number for bar in score_index(passage.read_bytes()).measures]
    assert [wrong for bar in bars for wrong in misread(passage.read_bytes(), (bar, bar))] == []


def test_a_hidden_clef_after_the_last_small_notes_of_a_bar_stays_hidden():
    root = ET.parse(DATA / "clefs/kinkel-so-wahr-die-sonne-bars-3-4-openscore.musicxml").getroot()
    before = clefs_on(ET.tostring(root))
    list(root.iter("clef"))[-1].set("print-object", "no")
    assert clefs_on(ET.tostring(root)) == [*before[:-1], before[-1] - 1]


def test_a_clef_the_file_hides_stays_hidden_where_only_unseen_notes_are_read_by_it():
    assert clefs_on((DATA / "clefs/boulanger-les-lilas-bars-28-30-openscore.musicxml").read_bytes()) == [4, 1, 0]


@pytest.mark.parametrize("passage", data_files("clefs/*.musicxml"), ids=lambda passage: passage.stem)
def test_no_clef_lies_on_a_note_or_its_sign(passage):
    score, _ = numbered_notes(passage.read_bytes())
    for page in map(ET.fromstring, ours(score, None, None, False)["card"]):
        music = boxes(page, {"note", "accid"})
        for left, top, right, bottom in boxes(page, {"clef"}):
            assert not [box for box in music if box[0] < right and left < box[2] and box[1] < bottom and top < box[3]]


def test_a_clef_after_a_bar_with_a_hidden_rest_is_drawn_at_its_end():
    root = ET.parse(BARLINE).getroot()
    bar = root.find("part/measure")
    length = str(3 * int(bar.findtext("attributes/divisions")))
    ET.SubElement(ET.SubElement(bar, "backup"), "duration").text = length
    hidden = ET.SubElement(bar, "note", {"print-object": "no"})
    ET.SubElement(hidden, "rest", measure="yes")
    for tag, text in (("duration", length), ("voice", "5"), ("staff", "2")):
        ET.SubElement(hidden, tag).text = text
    assert misread(ET.tostring(root)) == []


def test_a_clef_at_the_barline_after_a_bar_played_on_the_other_staff_is_drawn():
    root = ET.fromstring(load_toolkit(BARLINE.read_bytes()).getMEI())
    first, _ = root.iter(f"{MEI}measure")
    assert [clef.get("shape") for clef in first.findall(f"{MEI}staff[@n='2']//{MEI}clef")] == ["F"]


def test_a_clef_after_a_rest_of_several_bars_is_drawn():
    root = ET.parse(CORELLI).getroot()
    names, (*violins, bass) = root.find("part-list"), root.findall("part")
    for part in violins:
        root.remove(part)
        names.remove(names.find(f"score-part[@id='{part.get('id')}']"))
    for bar in bass.findall("measure")[58:61]:
        for note in bar.findall("note"):
            for child in [child for child in note if child.tag != "duration"]:
                note.remove(child)
            note.insert(0, ET.Element("rest"))
    opening = ET.Element("attributes")
    ET.SubElement(ET.SubElement(opening, "measure-style"), "multiple-rest").text = "3"
    bass.findall("measure")[58].insert(0, opening)
    assert bass.findall("measure")[61].find("attributes/clef/sign").text == "C"
    drawn = ET.fromstring(load_toolkit(ET.tostring(root)).getMEI())
    assert [clef.get("shape") for clef in drawn.iter(f"{MEI}clef") if clef.get("shape")] == ["F", "C"]


def first_violin(file: bytes) -> str:
    return " ".join(event.pitch for measure in score_index(file).measures for event in measure.events if event.staff == 1 and event.pitch)


def played(midi: bytes) -> list[tuple[int, int]]:
    return [(moment, pitch) for moment, pitch, _ in onsets(midi)]


@pytest.mark.parametrize("key_shown", ["yes", "no"])
@pytest.mark.parametrize("passage", FIRST_VIOLIN_IN_THE_EDITORS_FILE, ids=lambda passage: passage.stem)
def test_a_violin_under_a_percussion_clef_gets_its_clef_sharps_and_flats_back_on_every_road(passage, key_shown):
    root = ET.parse(passage).getroot()
    for key in root.iter("key"):
        key.set("print-object", key_shown)
    file, as_written = ET.tostring(root), FIRST_VIOLIN_IN_THE_EDITORS_FILE[passage]
    download = export_musicxml(file, {"annotations": []})
    last = score_index(file).measures[-1].number
    corrected = correct.replace_bars(file, correct.bars_from_musicxml(file, last, part="P1"), part="P1")
    assert [first_violin(score) for score in (file, download, corrected)] == [as_written] * 3
    assert all(b"percussion</sign>" not in score for score in (download, corrected))
    assert played(export_midi(file)) == played(export_midi(download))
    assert played(export_midi(piano.reduce(file, None))) == played(export_midi(piano.reduce(download, None)))
    score, _ = numbered_notes(file)
    _, notes = numbered_notes(download)
    assert measure(ours(score, None, None, False) | {"seconds": 0}, in_the_file(score, notes), notes)["card"]["accidentals misread"] == []


@pytest.mark.parametrize("passage, part, bar, staff, first", [
    ("part_metres/faisst-dulde-bars-26-29-openscore", 1, 1, "2", 10),
    ("import_faults/debussy-reflets-bar-24", 0, 0, "1", 10),
], ids=["two voices", "under an octave line"])
def test_a_percussion_clef_set_by_mistake_in_the_middle_of_a_bar_changes_no_pitch(passage, part, bar, staff, first):
    root = ET.parse(DATA / f"{passage}.musicxml").getroot()
    as_written = [[event.pitch for event in measure.events] for measure in score_index(ET.tostring(root)).measures]
    bars = root.findall("part")[part].findall("measure")
    moments = [(element, time) for _, element, time, _ in timed(bars)]
    start = dict(moments)[bars[bar][first]]
    for note, time in moments:
        if time >= start and note.findtext("staff", "1") == staff:
            for pitch in note.findall("pitch"):
                for alter in pitch.findall("alter"):
                    pitch.remove(alter)
    slip = ET.Element("attributes")
    ET.SubElement(ET.SubElement(slip, "clef", number=staff), "sign").text = "percussion"
    bars[bar].insert(first, slip)
    assert [[event.pitch for event in measure.events] for measure in score_index(ET.tostring(root)).measures] == as_written


def without_sharps_and_flats(note: ET.Element) -> None:
    for sign in note.findall("accidental"):
        note.remove(sign)


def as_a_drum(note: ET.Element) -> None:
    if (pitch := note.find("pitch")) is not None:
        pitch.tag = "unpitched"
        for part in pitch:
            part.tag = f"display-{part.tag}"


def by_one_of_several_instruments(note: ET.Element) -> None:
    ET.SubElement(note, "instrument", id="P1-I1")


@pytest.mark.parametrize("change", [without_sharps_and_flats, as_a_drum, by_one_of_several_instruments])
def test_a_percussion_clef_that_may_be_meant_stays(change):
    root = ET.parse(MOZART).getroot()
    for note in root.find("part").iter("note"):
        change(note)
    drawn = ET.fromstring(load_toolkit(ET.tostring(root)).getMEI())
    assert [clef.get("shape") for clef in drawn.iter(f"{MEI}clef")].count("perc") == 1
