import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import pytest

from engine.check_analysis import from_musicxml
from engine.export import export_musicxml
from engine.performance import marked_index
from engine.render import engrave_pages, load_toolkit, musicxml_text, score_index
from engine.score import MEI

SONGS = Path(__file__).parent / "data" / "part_metres"
BIZET = SONGS / "bizet-chant-d-amour-openscore.mxl"
CHABRIER = SONGS / "chabrier-gros-dindons-openscore.mxl"
FAISST = SONGS / "faisst-dulde-bars-26-30-openscore.musicxml"
DEBUSSY = SONGS / "debussy-le-jet-d-eau-openscore.mxl"
JAELL = SONGS / "jaell-nourmahal-openscore.mxl"
SCHUMANN = SONGS / "schumann-schneegloeckchen-openscore.mxl"
SVG = "{http://www.w3.org/2000/svg}"
DIGITS = {f"E08{digit}": str(digit) for digit in range(10)}


def drawn_signatures(path: Path, bar: int, first: int) -> list[str]:
    pages = engrave_pages(path.read_bytes(), (first, bar)).svgs
    measures = [group for page in pages for group in ET.fromstring(page).iter(f"{SVG}g") if group.get("class", "").split()[:1] == ["measure"]]
    staves = [group for group in measures[bar - first] if group.get("class", "").split()[:1] == ["staff"]]
    return ["".join(DIGITS.get(use.get("{http://www.w3.org/1999/xlink}href")[1:5], "?")
                    for group in staff.iter(f"{SVG}g") if group.get("class", "").split()[:1] == ["meterSig"] for use in group.iter(f"{SVG}use"))
            for staff in staves]


def notehead(note: ET.Element) -> float:
    return float(next(note.iter(f"{SVG}use")).get("transform").split("(")[1].split(",")[0])


def ends(path: Path) -> list[set[Fraction]]:
    return [{max(event.onset + event.duration for event in bar.events if event.staff == staff) for staff in {event.staff for event in bar.events}}
            for bar in score_index(path.read_bytes()).measures]


def test_voice_in_common_time_keeps_step_with_a_piano_in_12_8():
    bar = score_index(BIZET.read_bytes()).measure(3)
    assert [(event.pitch, event.onset, event.duration) for event in bar.events if event.staff == 1 and event.pitch] == [
        ("C5", 0, Fraction(3, 2)), ("Bb4", Fraction(3, 2), Fraction(3, 4)), ("Eb5", 3, Fraction(9, 4)), ("Ab4", Fraction(21, 4), Fraction(3, 4))]
    assert bar.meter == "12/8"


@pytest.mark.parametrize(("path", "bars"), [(BIZET, 73), (DEBUSSY, 21)], ids=["bizet", "debussy"])
def test_every_staff_reaches_the_end_of_a_bar_with_unlike_signatures_together(path, bars):
    assert [number for number, found in enumerate(ends(path)[:bars], 1) if len(found) > 1] == []


def test_a_signature_only_the_voice_has_is_drawn_on_the_voice_alone():
    assert drawn_signatures(SCHUMANN, 23, first=22) == ["24", "", ""]


def test_an_excerpt_after_that_place_opens_with_the_signature_of_each_part():
    assert drawn_signatures(SCHUMANN, 24, first=24) == ["24", "34", "34"]


def test_a_signature_the_voice_hides_is_still_drawn_in_the_piano():
    assert drawn_signatures(CHABRIER, 18, first=17) == ["", "68", "68"]


def test_an_excerpt_shows_the_signature_the_voice_keeps_while_the_piano_changes():
    assert drawn_signatures(JAELL, 27, first=27) == ["44", "64", "64"]


def test_a_loudness_sign_in_the_voice_stands_at_the_note_it_is_written_before():
    page = ET.fromstring(engrave_pages(BIZET.read_bytes(), (1, 1)).svgs[0])
    groups = [group for group in page.iter(f"{SVG}g")]
    sign = next(group for group in groups if group.get("class", "").split()[:1] == ["dynam"])
    note = next(group for group in groups if group.get("class", "").split()[:1] == ["note"])
    assert float(sign.find(f"{SVG}text").get("x")) == pytest.approx(notehead(note), abs=100)
    assert [(mark.value, mark.offset) for mark in marked_index(BIZET.read_bytes()).measures[0].marks if mark.kind == "dynamic"] == [("p", 0), ("p", 3)]


def test_a_word_placed_by_an_offset_stands_at_the_same_note_as_one_written_before_it():
    def beat(change) -> str:
        score = ET.parse(FAISST).getroot()
        bar = score.find("part")[1]
        change(bar, bar.find("direction"))
        [word] = [mark for mark in ET.fromstring(load_toolkit(ET.tostring(score)).getMEI()).iter(f"{MEI}dir") if "Etwas" in "".join(mark.itertext())]
        return word.get("tstamp")

    def before_the_second_note(bar, word):
        bar.remove(word)
        bar.insert(2, word)

    def by_an_offset(bar, word):
        ET.SubElement(word, "offset").text = "12"

    assert beat(by_an_offset) == beat(before_the_second_note)


def test_dashes_up_to_the_next_loudness_sign_end_with_the_bar_as_it_is_counted():
    [cresc] = [mark for mark in ET.fromstring(load_toolkit(FAISST.read_bytes()).getMEI()).iter(f"{MEI}dynam") if "cresc" in "".join(mark.itertext())]
    assert (cresc.get("staff"), cresc.get("tstamp2")) == ("2", "0m+4")


def test_chord_labels_stay_under_the_notes_of_a_stretched_bass():
    score = DEBUSSY.read_bytes()
    labels = [{"type": "harmony", "at": {"measure": 2, "beat": beat}, "label": label, "key": "C"} for beat, label in ((1, "I"), (2, "IV"), (3, "V"))]
    exported = export_musicxml(score, {"annotations": labels})
    bass = ET.fromstring(exported).findall("part")[-1].findall("measure")[1]
    assert [note.findtext("lyric/text") for note in bass.findall("note") if note.find("lyric") is not None] == ["C: I", "IV", "V"]
    assert [(label.measure, label.beat) for label in from_musicxml(exported, index=score_index(score))] == [(2, 1), (2, 2), (2, 3)]


def test_the_download_keeps_the_lengths_and_signatures_of_the_file():
    score = DEBUSSY.read_bytes()
    exported = ET.fromstring(export_musicxml(score, {"annotations": [{"type": "harmony", "at": {"measure": 2, "beat": 1}, "label": "I", "key": "C"}]}))
    original = ET.fromstring(musicxml_text(score))
    for tag in ("divisions", "duration", "beats", "beat-type"):
        assert [element.text for element in exported.iter(tag)] == [element.text for element in original.iter(tag)]


@pytest.mark.parametrize("staves, staff", [("2", "3"), ("1", "2")], ids=["a sign names a third staff", "the piano says it has one staff"])
def test_a_sign_on_a_staff_the_part_does_not_have_does_not_stop_the_drawing(staves, staff):
    root = ET.fromstring(musicxml_text(BIZET.read_bytes()))
    piano = root.findall("part")[1]
    piano.find("measure/attributes/staves").text = staves
    piano.find("measure/direction/direction-type/dynamics/../../staff").text = staff
    assert len(score_index(ET.tostring(root)).measures) == 73
