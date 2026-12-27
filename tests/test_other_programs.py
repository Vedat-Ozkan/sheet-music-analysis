import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import music21
import pytest

from engine.performance import marked_index, perform
from engine.render import index_and_copy, load_toolkit, musicxml_text
from engine.score import XML_ID, midi
from engine.ties import join_slurs
from tests.test_marks_and_slurs import drawn, drawn_pages
from tools.page_gate import MEI, S, numbered_notes, printed_words

CORPUS = Path(music21.__file__).parent / "corpus"


def test_a_loudness_sign_above_a_staff_is_not_taken_for_a_second_one_below_it():
    pages = drawn_pages((CORPUS / "beethoven/opus18no3.mxl").read_bytes(), bars=(69, 69))
    assert len(drawn(pages, "dynam")) == 4


def test_words_whose_file_gives_only_their_height_stand_on_that_side_of_the_staff():
    pages = drawn_pages((CORPUS / "schubert/Lindenbaum.xml").read_bytes(), bars=(1, 1))
    feet_of_words = [foot for page in pages for _, (_, _, _, foot) in printed_words(page)]
    rest_of_the_singer = drawn(pages, "mRest", "rest")[0].find(f".//{S}rect")
    assert min(feet_of_words) < float(rest_of_the_singer.get("y"))


def test_no_slur_runs_from_one_player_to_another():
    score, _ = numbered_notes((CORPUS / "beethoven/opus18no1/movement2.mxl").read_bytes())
    mei = ET.fromstring(load_toolkit(score).getMEI())
    staves = {event.get(XML_ID): staff.get("n") for staff in mei.iter(f"{MEI}staff") for event in staff.iter()}
    players = [[staves.get(slur.get(end, "").lstrip("#")) for end in ("startid", "endid")] for slur in mei.iter(f"{MEI}slur")]
    assert len(players) > 400
    assert not [pair for pair in players if len(set(pair)) > 1]


def test_a_slur_whose_end_has_the_number_of_the_slur_inside_it_is_drawn():
    score, notes = numbered_notes((CORPUS / "beethoven/opus18no4.mxl").read_bytes())
    first, second, third = [name for name, note in notes.items() if note["part"] == "P1" and note["bar"] == "161"][:3]
    mei = ET.fromstring(load_toolkit(score).getMEI())
    ends = [(slur.get("startid"), slur.get("endid")) for slur in mei.iter(f"{MEI}slur")]
    assert ("#" + first, "#" + second) in ends and ("#" + first, "#" + third) in ends


def slurs_drawn(path, part, bars):
    score, notes = numbered_notes(path.read_bytes())
    places = {name: (note["bar"], float(note["moment"])) for name, note in notes.items() if note["part"] == part}
    mei = ET.fromstring(load_toolkit(score).getMEI())
    ends = [[places.get(slur.get(end, "").lstrip("#")) for end in ("startid", "endid")] for slur in mei.iter(f"{MEI}slur")]
    return sorted((*first, *last) for first, last in ends if first and last and first[0] in bars)


@pytest.mark.parametrize("path, part, bars, slurs", [
    ("beethoven/opus18no1/movement2.mxl", "P2", ("65",), [("65", 0.25, "65", 1.25), ("65", 3.25, "65", 4.25)]),
    ("beethoven/opus18no1/movement1.mxl", "P2", ("230", "231"), [("230", 0.5, "230", 1.0), ("230", 1.5, "230", 2.0), ("230", 2.5, "231", 0.0), ("231", 0.5, "231", 1.0)]),
    ("beethoven/opus18no1/movement1.mxl", "P2", ("255",), [("255", 1.0, "255", 1.5), ("255", 1.5, "255", 2.5)]),
], ids=["a stray end before a slur", "a stray end before a chain of slurs", "a slur that ends where the next one begins"])
def test_every_slur_of_the_file_is_drawn_beside_a_stray_end(path, part, bars, slurs):
    assert slurs_drawn(CORPUS / path, part, bars) == slurs


def test_a_slur_from_a_small_chord_ends_at_the_note_beside_it():
    score = ET.fromstring(musicxml_text(Path("tests/data/later_parts/kinkel-op8-5-trennung-pdf-reading.mxl").read_bytes()))
    bars = score.findall("part")[1].findall("measure")
    join_slurs(bars)
    signs = [(note.findtext("pitch/step") + note.findtext("pitch/octave"), slur.get("type"), slur.get("number")) for note in bars[10].iter("note") for slur in note.iter("slur")]
    assert signs == [("E3", "start", "1"), ("E2", "stop", "1"), ("E2", "start", "1"), ("D3", "stop", "1"), ("E3", "start", "1"), ("F2", "stop", "1")]


def test_a_whole_rest_that_fills_a_shorter_bar_is_a_rest_for_the_bar():
    score = (CORPUS / "schubert/Lindenbaum.xml").read_bytes()
    alone = [bar for bar in ET.fromstring(musicxml_text(score)).find("part").findall("measure") if bar.find("note/rest") is not None and len(bar.findall("note")) == 1]
    voice = [bar.find(f"{MEI}staff") for bar in ET.fromstring(load_toolkit(score).getMEI()).iter(f"{MEI}measure")]
    assert len([staff for staff in voice if staff.find(f".//{MEI}mRest") is not None]) == len(alone) > 0


GLORIA_WITH_SIGNS_WITHOUT_A_NAME = CORPUS / "trecento/PMFC_13_07-Gloria Laus Honor.xml"


def pitches_in_the_file(struck_only=False):
    notes = [note for note in ET.parse(GLORIA_WITH_SIGNS_WITHOUT_A_NAME).iter("note") if note.find("pitch") is not None and not (struck_only and note.find("tie[@type='stop']") is not None)]
    return Counter(round(music21.pitch.Pitch(note.findtext("pitch/step") + note.findtext("pitch/octave")).midi + float(note.findtext("pitch/alter") or 0)) for note in notes)


def test_a_sign_without_a_name_leaves_every_note_at_the_pitch_the_file_gives():
    index, _ = index_and_copy(GLORIA_WITH_SIGNS_WITHOUT_A_NAME.read_bytes())
    assert Counter(midi(event.pitch) for bar in index.measures for event in bar.events if event.pitch) == pitches_in_the_file()


def test_a_sign_without_a_name_is_played_at_the_pitch_the_file_gives():
    played, _, _ = perform(marked_index(GLORIA_WITH_SIGNS_WITHOUT_A_NAME.read_bytes()))
    d_of_bar_104_that_ends_a_tie_nothing_begins = Counter([midi("D4")])
    assert Counter(note.pitch for note in played) == pitches_in_the_file(struck_only=True) + d_of_bar_104_that_ends_a_tie_nothing_begins


def test_no_line_is_drawn_inside_a_word():
    score, _ = numbered_notes((CORPUS / "trecento/PMFC_12_3-Gloria Gherardello.xml").read_bytes())
    syllables = list(ET.fromstring(load_toolkit(score).getMEI()).iter(f"{MEI}syl"))
    inside = [syllable for syllable in syllables if syllable.get("wordpos") in ("i", "m")]
    assert len(inside) > 100
    assert {syllable.get("con") for syllable in inside} == {"d"}
    assert any(syllable.get("con") == "u" for syllable in syllables)
