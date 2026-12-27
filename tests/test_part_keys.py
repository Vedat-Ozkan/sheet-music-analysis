import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from engine.part_keys import keys_of_their_own
from engine.render import engrave_pages, musicxml_text, score_index
from engine.score import signature_of_fifths

DATA = Path(__file__).parent / "data"
SVG = "{http://www.w3.org/2000/svg}"
SHARP, FLAT, NATURAL = "E262", "E260", "E261"


def drawn_keys(name: str, bars: tuple[int, int], bar: int) -> list[str]:
    pages = engrave_pages((DATA / name).read_bytes(), bars).svgs
    measures = [group for page in pages for group in ET.fromstring(page).iter(f"{SVG}g") if group.get("class", "").split()[:1] == ["measure"]]
    staves = [group for group in measures[bar - bars[0]] if group.get("class", "").split()[:1] == ["staff"]]
    return [_key_before_the_notes(staff) for staff in staves]


def _key_before_the_notes(staff: ET.Element) -> str:
    glyphs = []
    for child in staff:
        if child.get("class", "").split()[:1] == ["layer"]:
            break
        if child.get("class", "").split()[:1] == ["keySig"]:
            glyphs = [use.get("{http://www.w3.org/1999/xlink}href")[1:5] for use in child.iter(f"{SVG}use")]
    return "".join({SHARP: "#", FLAT: "b", NATURAL: "n"}[glyph] for glyph in glyphs)


def keys_in_file(name: str, bar: int) -> list[int]:
    keys = []
    for part in ET.fromstring(musicxml_text((DATA / name).read_bytes())).findall("part"):
        stated = {}
        for measure in part.findall("measure")[:bar]:
            for key in measure.findall("attributes/key"):
                stated[key.get("number")] = int(key.findtext("fifths"))
        staves = int(part.findtext("measure/attributes/staves", "1"))
        keys += [stated.get(str(staff), stated.get(None, 0)) for staff in range(1, staves + 1)]
    return keys


@pytest.mark.parametrize("name,bars,bar", [
    ("piano/dvorak-9-2.mxl", (45, 47), 46),
    ("piano/dvorak-9-2.mxl", (50, 51), 50),
    ("movements/choral-songs-02-invalid-page-3.mxl", (41, 42), 41),
])
def test_each_staff_is_drawn_in_its_own_key(name, bars, bar):
    drawn = [key.count("#") - key.count("b") for key in drawn_keys(name, bars, bar)]
    assert drawn == keys_in_file(name, bar)


def test_a_key_cancelled_in_one_part_shows_its_naturals_there_only():
    assert drawn_keys("mozart-quartet-k155-reading.musicxml", (6, 7), 7) == ["##", "##", "##", "nn"]


def test_the_analysis_reads_the_key_of_the_same_staff_throughout():
    name = "homr/corelli-op3-7-reading.musicxml"
    measures = score_index((DATA / name).read_bytes()).measures
    assert [measure.key_signature or "0" for measure in measures] == [
        signature_of_fifths(keys_in_file(name, bar)[0]) for bar in range(1, len(measures) + 1)]


def test_a_hidden_key_is_no_change_on_the_page_nor_for_the_analysis():
    name = "hidden_keys/bridge-love-went-a-riding-openscore.mxl"
    assert drawn_keys(name, (53, 54), 53) == ["####"] * 3
    assert [measure.key_signature for measure in score_index((DATA / name).read_bytes()).measures[50:53]] == ["4s"] * 3


@pytest.mark.parametrize("parts_that_hide_it,told", [(2, "0"), (1, "4s")])
def test_an_opening_key_the_page_does_not_show_is_not_replaced_by_a_later_one(parts_that_hide_it, told):
    root = ET.fromstring(musicxml_text((DATA / "hidden_keys/bridge-love-went-a-riding-openscore.mxl").read_bytes()))
    for part in root.findall("part")[:parts_that_hide_it]:
        part.find("measure/attributes/key").set("print-object", "no")
    index = score_index(ET.tostring(root))
    assert index.key_signature == told
    assert [measure.key_signature for measure in index.measures[:27]] == [told] * 26 + ["3f"]


def test_only_an_opening_rest_of_several_bars_makes_the_engraver_read_the_first_bar_again():
    root = ET.fromstring(musicxml_text((DATA / "piano/dvorak-9-2.mxl").read_bytes()))
    assert "own-keys-0" not in keys_of_their_own(root)
    first = root.find("part/measure/attributes")
    ET.SubElement(ET.SubElement(first, "measure-style"), "multiple-rest").text = "2"
    assert "own-keys-0" in keys_of_their_own(root)


def test_the_key_of_the_piece_is_not_taken_from_a_drum_staff_on_top():
    score = ET.fromstring((DATA / "piano/beethoven-9-iv-bars-192-193-openscore.musicxml").read_bytes())
    told = score_index(ET.tostring(score)).key_signature
    triangle = next(part for part in score.findall("part") if part.findtext("measure/attributes/clef/sign") == "percussion")
    parts = score.find("part-list")
    listed = parts.find(f"score-part[@id='{triangle.get('id')}']")
    for found, of_all in ((triangle, score), (listed, parts)):
        of_all.remove(found)
        of_all.insert(list(of_all).index(of_all.find(found.tag)), found)
    index = score_index(ET.tostring(score))
    assert index.key_signature == told != "0"
    assert {measure.key_signature for measure in index.measures} == {told}
