import gzip
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests/data"
sys.path.insert(0, str(ROOT / "tools"))

from lost_parts_check import check_file

from engine import correct
from engine.annotate import render
from engine.annotations import AnnotationList
from engine.export import export_musicxml
from engine.render import load_toolkit, musicxml_text, score_index
from engine.score import MEI, ScoreIndex

VOICE_STARTS_A_BAR_LATE = "pdf_warnings/schubert_die_stadt_audiveris.musicxml"
CELLO_ENDS_A_BAR_EARLY = "homr/mendelssohn-op44-3-ii-p1.musicxml"
THREE_PARTS_LACK_BAR_4 = "pdf_warnings/faisst_lied_der_nacht_audiveris.musicxml.gz"
CHORALE = "part_writing_bwv64.4.musicxml"
CHOIR_WITH_A_LONG_SOLO = "movements/choral-songs-02-invalid-page-1.mxl"
NOTHING_LOST = {"page": [], "note table": [], "download": []}
FIRST_CHORD = {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "c"}]}


def losses(score: bytes, folder: Path) -> dict:
    path = folder / "uploaded.musicxml"
    path.write_bytes(score)
    return check_file(path)["losses"]


@pytest.mark.parametrize("name", [VOICE_STARTS_A_BAR_LATE, CELLO_ENDS_A_BAR_EARLY, THREE_PARTS_LACK_BAR_4])
def test_a_score_whose_parts_hold_different_bars_arrives_whole(name, tmp_path):
    data = (DATA / name).read_bytes()
    assert losses(gzip.decompress(data) if name.endswith(".gz") else data, tmp_path) == NOTHING_LOST


def test_the_late_voice_sings_in_its_own_bars_at_its_own_speed():
    measures = ScoreIndex(load_toolkit((DATA / VOICE_STARTS_A_BAR_LATE).read_bytes()).getMEI()).measures
    sung = [(measure.name, float(event.onset), event.pitch) for measure in measures for event in measure.events if event.staff == 1 and event.pitch]
    assert sung[:4] == [("6", 2.75, "G4"), ("7", 0, "G4"), ("7", 1.75, "G4"), ("7", 2, "G4")]


def test_the_download_of_a_score_with_a_late_part_has_every_bar_in_every_part():
    download = ET.fromstring(export_musicxml((DATA / VOICE_STARTS_A_BAR_LATE).read_bytes(), FIRST_CHORD))
    assert [len(part.findall("measure")) for part in download.findall("part")] == [40, 40]


@pytest.mark.parametrize("part", [0, 1, 3])
@pytest.mark.parametrize("bar", [0, 2, -1])
def test_a_bar_missing_from_any_one_part_costs_the_others_nothing(part, bar, tmp_path):
    root = ET.fromstring(musicxml_text((DATA / CHORALE).read_bytes()))
    cut = root.findall("part")[part]
    cut.remove(cut.findall("measure")[bar])
    assert losses(ET.tostring(root), tmp_path) == NOTHING_LOST


def test_a_line_on_which_only_the_part_that_lacks_a_bar_sounds_is_drawn():
    root = ET.fromstring(musicxml_text((DATA / CHOIR_WITH_A_LONG_SOLO).read_bytes()))
    solo = root.findall("part")[6]
    solo.remove(solo.find("measure[@number='85']"))
    assert render(ET.tostring(root), AnnotationList(annotations=[])).svgs


def test_a_part_whose_first_bar_states_no_clef_key_or_unit_is_drawn(tmp_path):
    root = ET.fromstring(musicxml_text((DATA / CHORALE).read_bytes()))
    first = root.findall("part")[1].find("measure")
    first.remove(first.find("attributes"))
    assert losses(ET.tostring(root), tmp_path) == NOTHING_LOST


def test_a_voice_sent_alone_whose_first_bar_states_no_clef_key_or_unit_has_all_its_notes():
    root = ET.fromstring((DATA / VOICE_STARTS_A_BAR_LATE).read_bytes())
    voice, piano = root.findall("part")
    root.remove(piano)
    root.find("part-list").remove(root.find(f"part-list/score-part[@id='{piano.get('id')}']"))
    measures = score_index(ET.tostring(root)).measures
    sung = [(measure.name, float(event.onset), event.pitch) for measure in measures for event in measure.events if event.pitch]
    assert len(measures) == 39 and len(sung) == len(voice.findall("measure/note/pitch")) == 84
    assert sung[:4] == [("6", 2.75, "G4"), ("7", 0, "G4"), ("7", 1.75, "G4"), ("7", 2, "G4")]


def test_notes_can_be_written_into_a_bar_the_file_left_out_and_nothing_else_changes():
    def heard(score: bytes) -> list[tuple]:
        return [(measure.name, event.staff, event.layer, event.onset, event.duration, event.pitch) for measure in score_index(score).measures for event in measure.events]

    before = (DATA / VOICE_STARTS_A_BAR_LATE).read_bytes()
    after = correct.replace_bars(before, "N1 div=1 ts=3/4 ks=3f\nm1 len=3\n1.1: 1 C5 1 D5 1 Eb5", part="P1")
    assert [note for note in heard(after) if note not in heard(before)] == [("1", 1, 1, 0, 1, "C5"), ("1", 1, 1, 1, 1, "D5"), ("1", 1, 1, 2, 1, "Eb5")]
    assert [note for note in heard(before) if note not in heard(after)] == []
    assert correct.review_correction(before, after, part="P1").changed_bars == [1]


def test_corrections_find_the_bar_that_three_parts_of_a_reading_lack():
    score = gzip.decompress((DATA / THREE_PARTS_LACK_BAR_4).read_bytes())
    assert "\nm4 " in correct.bars_from_musicxml(score, 4, part="P5")


def test_a_horn_that_enters_late_in_its_own_key_leaves_the_key_of_the_others_alone():
    def keys(bars_left_out: int) -> list[tuple]:
        root = ET.fromstring(musicxml_text((DATA / "piano/mozart-41.mxl").read_bytes()))
        horn, violin = (root.findall("part")[place] for place in (7, 12))
        for part in root.findall("part"):
            if part not in (horn, violin):
                root.remove(part)
        for entry in root.findall("part-list/*"):
            if entry.get("id") not in (horn.get("id"), violin.get("id")):
                root.find("part-list").remove(entry)
        bars = horn.findall("measure")
        opening = bars[0].find("attributes")
        for bar in bars[:bars_left_out]:
            horn.remove(bar)
        if bars_left_out:
            bars[bars_left_out].insert(0, opening)
        mei = ET.fromstring(load_toolkit(ET.tostring(root)).getMEI())
        return [(place.get("n"), sign.get("sig")) for place in mei.iter() for sign in place.findall(f"{MEI}keySig")]

    assert keys(4) == keys(0) != []
