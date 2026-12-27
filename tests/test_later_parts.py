import copy
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from engine.export import export_musicxml
from engine.performance import marked_index
from engine.render import engrave_pages, load_toolkit, musicxml_text
from engine.score import XML_ID

DATA = Path(__file__).parent / "data"
SONGS = DATA / "later_parts"
SCHUBERT = SONGS / "schubert-des-baches-wiegenlied-openscore.mxl"
CORNELIUS = SONGS / "cornelius-wiegenlied-openscore.mxl"
KINKEL = SONGS / "kinkel-op8-5-trennung-pdf-reading.mxl"
MEI, SVG = "{http://www.music-encoding.org/ns/mei}", "{http://www.w3.org/2000/svg}"


def played(path: Path) -> list[str]:
    index = marked_index(path.read_bytes())
    return [bar.name for bar in index.played or index.measures]


def bars(first: int, last: int) -> list[str]:
    return [str(number) for number in range(first, last + 1)]


def lines(path: Path) -> dict[str, tuple[str, ...]]:
    mei = load_toolkit(path.read_bytes()).getMEI()
    found = {}
    for bar in re.findall(r"<measure\b[^>]*>", mei):
        signs = tuple(re.findall(r'\b(?:left|right)="(rptstart|rptend|rptboth|dbl|end)"', bar))
        if signs:
            found[re.search(r'\bn="([^"]*)"', bar).group(1)] = signs
    return found


def arpeggios(path: Path, bar: str) -> list[tuple[str, dict[str, str]]]:
    root = ET.fromstring(load_toolkit(path.read_bytes()).getMEI())
    measure = next(measure for measure in root.iter(f"{MEI}measure") if measure.get("n") == bar)
    staves = {element.get(XML_ID): (staff.get("n"), element) for staff in measure.iter(f"{MEI}staff") for element in staff.iter()}
    found = []
    for sign in measure.iter(f"{MEI}arpeg"):
        covered = {}
        for name in sign.get("plist").replace("#", "").split():
            staff, element = staves[name]
            covered[staff] = covered.get(staff, "") + "".join(note.get("pname") + note.get("oct") for note in element.iter(f"{MEI}note"))
        found.append(("bracket" if sign.get("order") == "nonarp" else "wave", covered))
    return found


def drawn(path: Path, bar: int) -> int:
    return sum(group.get("class", "").split()[:1] == ["arpeg"] and len(group) > 0
               for page in engrave_pages(path.read_bytes(), (bar, bar)).svgs for group in ET.fromstring(page).iter(f"{SVG}g"))


def test_a_repeat_only_the_piano_part_has_is_drawn_and_played():
    assert lines(KINKEL) == {"13": ("rptend",)}
    assert played(KINKEL) == bars(0, 13) * 2


@pytest.mark.parametrize("path, order", [
    (SCHUBERT, bars(0, 22) + bars(5, 22) * 3 + bars(5, 21) + bars(23, 25)),
    (CORNELIUS, bars(1, 16) + bars(1, 15) + ["17"]),
])
def test_endings_only_the_piano_part_has_are_drawn_and_played(path, order):
    assert load_toolkit(path.read_bytes()).getMEI().count("<ending ") == 2
    assert played(path) == order


def changed(path: Path, change) -> bytes:
    root = ET.fromstring(musicxml_text(path.read_bytes()))
    change(root)
    return ET.tostring(root)


def lines_in(score: bytes) -> list[str]:
    return re.findall(r'\b(?:left|right)="(?:rptstart|rptend|rptboth|dbl|end)"|<ending\b[^>]*\bn="[^"]*"', load_toolkit(score).getMEI())


def silence_bar_13(root: ET.Element) -> None:
    for note in root.findall("part/measure[@number='13']/note[pitch]"):
        note.remove(note.find("pitch"))
        note.insert(0, ET.Element("rest"))


def repeat_bar_12_too(root: ET.Element) -> None:
    voice, piano = (part.findall("measure") for part in root.findall("part"))
    piano[12].extend(copy.deepcopy(piano[13].findall("barline")))
    for note in voice[12].findall("note"):
        voice[12].remove(note)


def test_a_bar_in_which_nobody_plays_brings_no_repeat():
    assert lines_in(changed(KINKEL, silence_bar_13)) == []


def test_two_bars_in_a_row_do_not_both_get_the_repeat():
    assert lines_in(changed(KINKEL, repeat_bar_12_too)) == ['right="rptend"']


def lose_the_end_of_the_first_ending_and_the_start_of_the_second(root: ET.Element) -> None:
    for bar, kind in (("22", "stop"), ("23", "start")):
        barline = root.findall("part")[1].find(f"measure[@number='{bar}']/barline/ending[@type='{kind}']/..")
        barline.remove(barline.find("ending"))


def add_a_part_whose_first_ending_has_another_number(root: ET.Element) -> None:
    other = copy.deepcopy(root.findall("part")[1])
    other.set("id", "P9")
    ET.SubElement(ET.SubElement(root.find("part-list"), "score-part", id="P9"), "part-name").text = "Piano"
    for ending in other.iterfind("measure[@number='22']/barline/ending"):
        ending.set("number", "1")
    root.append(other)


@pytest.mark.parametrize("change, numbers", [
    (lose_the_end_of_the_first_ending_and_the_start_of_the_second, []),
    (add_a_part_whose_first_ending_has_another_number, ["5"]),
])
def test_an_ending_that_does_not_close_or_that_another_part_contradicts_is_left_out(change, numbers):
    endings = [found for found in lines_in(changed(SCHUBERT, change)) if found.startswith("<ending")]
    assert [re.search(r'\bn="([^"]*)"', ending).group(1) for ending in endings] == numbers


def test_a_double_line_the_silent_first_part_lacks_is_drawn_and_endings_without_a_repeat_are_not():
    choir = DATA / "movements/choral-songs-02-invalid-page-1.mxl"
    assert lines(choir) == {"103": ("dbl",)}
    assert "<ending " not in load_toolkit(choir.read_bytes()).getMEI()


def test_repeats_the_parts_place_in_different_bars_stay_as_the_first_part_has_them():
    assert lines(DATA / "homr/corelli-op3-7-reading.musicxml") == {"21": ("rptstart",), "44": ("rptend",), "45": ("rptstart",), "62": ("rptend",)}


@pytest.mark.parametrize("path, bar, signs", [
    (DATA / "octave_lines/medtner-op35-4-bars-52-54-scan-reading.musicxml", "54", [("wave", {"1": "b2g2e2"})]),
    (SONGS / "quatre-heures-du-matin-openscore.mxl", "31", [("wave", {"2": "e4f4", "3": "c4"}), ("wave", {"2": "d4g4", "3": "e3"})]),
    (SONGS / "elgar-queen-marys-song-openscore.mxl", "16", [("wave", {"2": "e4", "3": "f3a3"})]),
], ids=["the chord is in another voice", "both hands carry a sign", "only one hand carries the sign"])
def test_an_arpeggio_on_one_note_covers_its_chord(path, bar, signs):
    assert arpeggios(path, bar) == signs
    assert drawn(path, int(bar)) == len(signs)


def test_a_wave_is_not_joined_over_a_chord_that_is_not_to_be_rolled():
    assert arpeggios(SONGS / "disturb-it-not-openscore.mxl", "39") == [("wave", {"2": "c5e5f5c6"}), ("bracket", {"2": "e4f4a4"}), ("wave", {"3": "g3"})]


def test_the_download_keeps_the_endings_and_repeats_where_the_file_has_them():
    chord = {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I"}]}
    for path in (SCHUBERT, CORNELIUS, KINKEL):
        original = path.read_bytes()
        assert signs_by_part(export_musicxml(original, chord)) == signs_by_part(original)


def signs_by_part(score: bytes) -> list[list[tuple[str, str]]]:
    return [[(measure.get("number"), mark.tag) for measure in part.iter("measure") for mark in measure.iterfind("barline/*")]
            for part in ET.fromstring(musicxml_text(score)).findall("part")]
