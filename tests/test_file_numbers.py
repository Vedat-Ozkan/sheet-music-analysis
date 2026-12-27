import asyncio
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from engine.annotate import render
from engine.annotations import AnnotationList
from engine import correct, piano
from engine.export import export_musicxml
from engine.file_numbers import settle_numbers
from engine.notes import decode, encode
from engine.performance import performance_midi
from engine.reduce import LOST_NUMBER, as_text
from engine.render import UNREADABLE, ScoreError, load_toolkit, musicxml_text, score_index
from server import app

DATA = Path(__file__).parent / "data"
REFLETS = DATA / "octave_lines/debussy-reflets-bars-91-92.musicxml"
MOZART = DATA / "export-mozart-k458.musicxml"
SWALLOWS = DATA / "import_faults/white-swallows-bars-31-33.musicxml"
BERG = DATA / "file_numbers/berg-op3-ii-bars-9-12.musicxml"
LEAD_SHEET = DATA / "chord_symbols/amazing-grace-lead-sheet.musicxml"
SCORES = pytest.mark.parametrize("score", [REFLETS, MOZART], ids=lambda path: path.stem)


def with_first(tag: str, text: str, file: Path = REFLETS) -> bytes:
    root = ET.fromstring(musicxml_text(file.read_bytes()))
    next(root.iter(tag)).text = text
    return ET.tostring(root)


def notes_of(score: bytes) -> str:
    load_toolkit(score)
    try:
        piano.reduce(score, None)
    except piano.PianoError:
        pass
    performance_midi(score)
    return encode(score_index(score))


def chord_names_with(degree: str) -> list[str]:
    drawn = ET.fromstring(load_toolkit(LEAD_SHEET.read_bytes().replace(b"</harmony>", degree.encode() + b"</harmony>", 1)).getMEI())
    return ["".join(name.itertext()).strip() for name in drawn.iter("{http://www.music-encoding.org/ns/mei}harm")]


@SCORES
@pytest.mark.parametrize("tag, written", [("duration", "{}e0"), ("duration", "{},0"), ("duration", "\u00a0{}"), ("duration", "+{}.0"), ("duration", "long"),
                                          ("duration", "1/0"), ("duration", "nan"), ("duration", "1000000000"),
                                          ("divisions", "{}e0"), ("divisions", "{},0"), ("divisions", "\u00a0{}"), ("divisions", ""), ("divisions", "0"),
                                          ("divisions", "two"), ("divisions", "1/0"), ("divisions", "-1"), ("divisions", "1000000000"),
                                          ("octave", "{}.0"), ("octave", "{},0"), ("octave", "\u00a0{}"),
                                          ("beats", "{},0"), ("beats", "\u00a0{}"), ("beat-type", "{}.0"), ("beat-type", "\u00a0{}"), ("beat-type", "({})"), ("beat-type", "-{}")])
def test_a_number_written_oddly_is_read_as_the_number_it_is(score, tag, written):
    root = ET.fromstring(musicxml_text(score.read_bytes()))
    number = next(root.iter(tag)).text
    assert notes_of(with_first(tag, written.replace("{}", number), score)) == notes_of(ET.tostring(root))


DEGREE = "<degree><degree-value>{}</degree-value><degree-alter>{}</degree-alter><degree-type>add</degree-type></degree>"


@pytest.mark.parametrize("value, read", [("\uff19", "9"), ("9,0", "9")])
def test_the_degree_of_a_chord_name_is_read_as_the_number_it_is(value, read):
    assert chord_names_with(DEGREE.format(value, -1)) == chord_names_with(DEGREE.format(read, -1)) != chord_names_with("")


@pytest.mark.parametrize("value", ["", "\u266d", "1000000000000"])
def test_a_chord_name_keeps_the_sign_of_a_degree_whose_number_is_lost(value):
    name, *others = chord_names_with("")
    assert chord_names_with(DEGREE.format(value, -1)) == [f"{name}(\u266d)", *others]
    assert chord_names_with(DEGREE.format(value, 1) + DEGREE.format("9", 0)) == [f"{name}(add9\u266f)", *others]
    assert chord_names_with(DEGREE.format(value, 0)) == [name, *others]


def test_a_chord_name_keeps_a_nought_of_its_own_after_a_flat():
    whole = LEAD_SHEET.read_text()
    named = re.sub(r"<root>.*?</root>\s*<kind\b.*?(?:</kind>|/>)", '<root><root-step>G</root-step><root-alter>-1</root-alter></root><kind text="07">diminished-seventh</kind>', whole, count=1, flags=re.S)
    assert named != whole
    assert re.findall(r"<harm\b[^>]*>([^<]*)", load_toolkit(named.encode()).getMEI())[0] == "G♭07"


def test_the_download_leaves_out_a_degree_whose_number_is_lost():
    damaged = LEAD_SHEET.read_bytes().replace(b"</harmony>", DEGREE.format("", -1).encode() + b"</harmony>", 1)
    downloaded = ET.fromstring(export_musicxml(damaged, {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "G"}]}))
    assert len(list(downloaded.iter("harmony"))) > 1 and downloaded.find(".//degree") is None


def test_the_chat_is_told_that_a_sign_of_a_chord_name_lost_its_number():
    whole = LEAD_SHEET.read_bytes()
    told = as_text(score_index(whole.replace(b"</harmony>", DEGREE.format("", -1).encode() + b"</harmony>", 1)))
    assert "(b)@" in told and LOST_NUMBER in told
    assert LOST_NUMBER not in as_text(score_index(whole))


@pytest.mark.parametrize("staves", ["2,0", "\u00a02", "0", "two", "", "1000000000"])
def test_the_number_of_staves_is_read_or_counted_from_the_notes(staves):
    assert notes_of(with_first("staves", staves)) == notes_of(REFLETS.read_bytes())


def test_a_staff_the_notes_name_and_the_file_does_not_declare_is_drawn():
    declared = REFLETS.read_text()
    assert declared.count("<staves>2</staves>") == 1
    assert notes_of(declared.replace("<staves>2</staves>", "").encode()) == notes_of(declared.encode())


@SCORES
@pytest.mark.parametrize("octave, drawn", [("-1", "-1"), ("", "0"), ("high", "0")])
def test_one_note_in_an_unusual_octave_does_not_stop_the_score(score, octave, drawn):
    damaged = with_first("octave", octave, score)
    listed = notes_of(damaged)
    assert re.search(rf"[A-G][#b]*{drawn}(?![0-9])", listed) and encode(decode(listed)) == listed


def test_a_note_in_an_octave_above_the_piano_is_not_moved():
    damaged = with_first("octave", "10", MOZART)
    assert 'oct="10"' in load_toolkit(damaged).getMEI() and re.search("[A-G][#b]*10", encode(score_index(damaged)))


def test_a_bar_with_a_note_below_the_lowest_octave_is_accepted_back():
    score = with_first("octave", "-1", MOZART)
    _, _, bars = correct.bars_to_edit(score, ["0"], "P1")
    assert "-1" in bars and correct.review_correction(score, correct.replace_bars(score, bars, part="P1"), part="P1").changed_bars == []


@pytest.mark.parametrize("beat_type", ["0", "four", ""])
def test_a_time_signature_without_a_lower_number_is_refused(beat_type):
    with pytest.raises(ScoreError, match=UNREADABLE):
        load_toolkit(with_first("beat-type", beat_type))


@pytest.mark.parametrize("tool", ["draft_analysis", "correct_bars"])
def test_the_user_is_told_that_the_file_could_not_be_read(tool, tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    app.store.put("scores/DAMAGED", with_first("beat-type", "four"))
    asked = {"score_id": "DAMAGED"} | ({"replacement_bars": "N1 div=1 ts=4/4 ks=0\nm91 len=4\n1.1: 4 C4"} if tool == "correct_bars" else {})
    result = asyncio.run(app.mcp.call_tool(tool, asked))
    assert result.is_error and UNREADABLE in result.content[0].text
    assert "on our side" not in result.content[0].text and "replacement bars" not in result.content[0].text


def test_time_signatures_in_brackets_are_drawn_without_them():
    score = BERG.read_bytes()
    assert [bar.meter for bar in score_index(score).measures] == ["6/8", "3/8", "3/8", "3/8"]
    assert set(re.findall(r'<(?:meterSig|staffDef)\b[^>]*?\b(?:meter\.)?count="([^"]*)"', load_toolkit(score).getMEI())) == {"6", "3"}


@pytest.mark.parametrize("part", ["P2", "P3", "P4", "P5"])
def test_the_bars_of_a_part_with_time_signatures_in_brackets_are_accepted_back(part):
    score = BERG.read_bytes()
    _, _, bars = correct.bars_to_edit(score, ["10", "12"], part)
    assert "ts=3/8" in bars and correct.review_correction(score, correct.replace_bars(score, bars, part=part), part=part).changed_bars == []


@pytest.mark.parametrize("name", ["part_writing_bwv282", "triplet_hensel", "import_faults/white-swallows-bars-31-33", "export-mozart-k458"])
@pytest.mark.parametrize("times", [1, 3])
def test_a_later_part_without_a_time_unit_takes_the_one_its_notes_are_written_in(name, times):
    root = ET.fromstring((DATA / f"{name}.musicxml").read_bytes())
    later = root.findall("part")[1]
    for number in (element for element in later.iter() if element.tag in ("divisions", "duration", "offset")):
        number.text = str(int(number.text) * times)
    whole = ET.tostring(root)
    for unit in later.iter("divisions"):
        unit.text = "0"
    assert encode(score_index(ET.tostring(root))) == encode(score_index(whole))
    assert load_toolkit(ET.tostring(root)).getPageCount() == load_toolkit(whole).getPageCount()


def test_an_upbeat_of_a_part_that_only_rests_keeps_the_unit_of_the_part_before():
    root = ET.fromstring(MOZART.read_bytes())
    for part in root.findall("part"):
        for bar in part.findall("measure")[1:]:
            part.remove(bar)
    whole = encode(score_index(ET.tostring(root)))
    next(root.findall("part")[3].iter("divisions")).text = "0"
    assert encode(score_index(ET.tostring(root))) == whole


@pytest.mark.parametrize("score, typed", [(MOZART, False), (DATA / "word_marks/lindsay-good-night-bar-39.musicxml", True)], ids=["without note types", "no whole number"])
def test_a_time_unit_is_not_guessed(score, typed):
    root = ET.fromstring(score.read_bytes())
    for unit in root.iter("divisions"):
        unit.text = "0"
    for note in root.iter("note") if not typed else []:
        for kind in note.findall("type"):
            note.remove(kind)
    with pytest.raises(ScoreError, match=UNREADABLE):
        load_toolkit(ET.tostring(root))


@pytest.mark.parametrize("annotations", [[], [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "Bb"}]], ids=["clean copy", "analysis"])
def test_the_musicxml_download_holds_the_numbers_that_were_drawn(annotations):
    original = ET.fromstring(MOZART.read_bytes())
    downloaded = ET.fromstring(export_musicxml(with_first("duration", "long", MOZART), {"annotations": annotations}))
    assert [length.text for length in downloaded.iter("duration")] == [length.text for length in original.iter("duration")]


@pytest.mark.parametrize("place", ["default-x", "default-y"])
def test_a_sign_whose_place_cannot_be_read_is_drawn_and_reduced(place):
    root = ET.fromstring(SWALLOWS.read_bytes())
    next(sign for sign in root.iter("dynamics") if place in sign.attrib).set(place, "word")
    assert load_toolkit(ET.tostring(root)) and piano.reduce(ET.tostring(root), None)


@pytest.mark.parametrize("path", [REFLETS, MOZART, SWALLOWS, DATA / "chopin_nocturne_op9_no2.mxl"], ids=lambda path: path.stem)
def test_an_ordinary_file_is_left_as_it_is(path):
    root = ET.fromstring(musicxml_text(path.read_bytes()))
    before = ET.tostring(root)
    assert not settle_numbers(root) and ET.tostring(root) == before


def test_printed_places_with_a_decimal_comma_are_kept():
    def heights(written: str) -> list[str]:
        return re.findall(r'<(?:dir|dynam|hairpin)\b[^>]*?vgrp="([^"]*)"', load_toolkit(written.encode()).getMEI())

    score = SWALLOWS.read_text()
    assert heights(re.sub(r'(default-y="-?\d+)\.', r"\1,", score)) == heights(score) != []


@pytest.mark.parametrize("found, damage", [
    (r"<display-octave>\d<", "<display-octave>1434<"),
    (r"<rest\s*/>", "<rest><display-step>B</display-step><display-octave>-36</display-octave></rest>"),
], ids=["drum note", "rest"])
def test_a_sign_in_an_impossible_octave_stays_with_its_staff(found, damage):
    score = (DATA / "beethoven-9-iv-triangle-openscore.musicxml").read_text()
    damaged = re.sub(found, damage, score)
    assert damaged != score

    def height(text: str) -> int:
        page = render(text.encode(), AnnotationList(annotations=[]), view="clean", key=True).svgs[0]
        return int(re.search(r'viewBox="0 0 \d+ (\d+)', page)[1])

    assert height(damaged) <= height(score) + 20
