import subprocess
import sys
import xml.etree.ElementTree as ET

import cv2
import pytest

from engine import read_homr
from engine.homr_ink import repair_from_the_print
from tests.test_read_homr import HOMR, PAGES, with_homr

SCAN = PAGES / "medtner-op34-1-p3.pdf"
LINES = [[0.117, 0.1891], [0.2822, 0.3551], [0.4455, 0.5199], [0.6156, 0.6886], [0.7873, 0.8629]]
NOTE_HEAD = 17.4
DOUBLE_SHARP = (8, "F", "2", "2", "double-sharp")
LOW_NOTES = PAGES / "medtner-op35-1-p1.pdf"
LOW_NOTES_LINES = [[0.1534, 0.224], [0.3049, 0.3739], [0.4635, 0.5381], [0.6332, 0.7018], [0.8136, 0.8834]]
LOW_NOTES_HEAD = 16.8
OCTAVES = PAGES / "medtner-op26-2-p4.pdf"
OCTAVE_LINES = [[0.0766, 0.1403], [0.2455, 0.31], [0.414, 0.4797], [0.586, 0.6607], [0.7866, 0.862]]
OCTAVES_HEAD = 17.2
SIGNS_AS_READ = [(1, "down", "G6"), (5, "stop", "F5"), (15, "down", "G6")]
SIGNS_AS_PRINTED = [(1, "down", "G6"), (4, "stop", "C5"), (15, "down", "G6"), (16, "stop", "E3")]


def as_the_reader_wrote_it(page=SCAN) -> ET.Element:
    return ET.fromstring(page.with_suffix(".musicxml").read_bytes(), parser=read_homr._with_comments())


def pitches(score: ET.Element) -> list[tuple]:
    return [(number, *(note.findtext(f"pitch/{name}") for name in ("step", "alter", "octave")), note.findtext("accidental"))
            for number, bar in enumerate(score.iter("measure"), start=1) for note in bar.findall("note")]


def bar_that_ends_with_the_cross(score: ET.Element) -> tuple[ET.Element, ET.Element]:
    bar = list(score.iter("measure"))[7]
    place, note = next((place, note) for place, note in enumerate(bar) if note.findtext("pitch/step") == "F" and note.findtext("pitch/octave") == "2")
    for element in list(bar)[place + 3:]:
        bar.remove(element)
    note.find("duration").text = "12"
    return bar, note


def low_f(sign: str = "", tie: str = "") -> ET.Element:
    return ET.fromstring(f"<note><pitch><step>F</step><octave>2</octave></pitch><duration>1</duration>{tie}{sign}<staff>2</staff></note>")


def places(score: ET.Element) -> list[tuple[ET.Element, int, int]]:
    comments = [comment for comment in score.iter(ET.Comment) if "imgpos:" in comment.text]
    return [(comment, *map(int, comment.text.split(":")[1].split(","))) for comment in comments]


def drawn(page, folder) -> str:
    subprocess.run([sys.executable, str(read_homr.RENDER_PAGES), str(page), str(folder), str(read_homr.PAGE_WIDTH),
                    str(read_homr.ours.MOST_DRAWN_PIXELS), str(read_homr.TOO_TALL)], check=True)
    return str(folder / "page-1.png")


@pytest.fixture(scope="module")
def picture(tmp_path_factory) -> str:
    return drawn(SCAN, tmp_path_factory.mktemp("page"))


@pytest.fixture(scope="module")
def low_notes(tmp_path_factory) -> str:
    return drawn(LOW_NOTES, tmp_path_factory.mktemp("low-notes"))


@pytest.fixture(scope="module")
def octaves(tmp_path_factory) -> str:
    return drawn(OCTAVES, tmp_path_factory.mktemp("octaves"))


def test_a_printed_double_sharp_read_as_a_natural_is_a_double_sharp_and_no_natural_is_touched(picture):
    score = as_the_reader_wrote_it()
    repair_from_the_print(score, picture, LINES, NOTE_HEAD)
    changed = [(old, new) for old, new in zip(pitches(as_the_reader_wrote_it()), pitches(score)) if old != new]
    assert [new for _, new in changed] == [DOUBLE_SHARP]
    assert sum(sign == "natural" for *_, sign in pitches(score)) > 10


def test_a_double_sharp_reaches_the_same_note_of_another_voice_but_no_later_note_of_the_bar(picture):
    score = as_the_reader_wrote_it()
    bar, _ = bar_that_ends_with_the_cross(score)
    in_another_voice, later = low_f(), [low_f(), low_f("<accidental>natural</accidental>")]
    bar.extend([ET.fromstring("<backup><duration>12</duration></backup>"), in_another_voice, *later])
    repair_from_the_print(score, picture, LINES, NOTE_HEAD)
    assert [note.findtext("pitch/alter") for note in (in_another_voice, *later)] == ["2", None, None]
    assert later[1].findtext("accidental") == "natural"


def test_a_double_sharp_crosses_the_barline_only_to_a_note_tied_to_it(picture):
    score = as_the_reader_wrote_it()
    _, note = bar_that_ends_with_the_cross(score)
    note.insert(2, ET.Element("tie", type="start"))
    tied, in_another_voice = low_f(tie='<tie type="stop"/>'), low_f()
    following = list(score.iter("measure"))[8]
    following.insert(0, in_another_voice)
    following.insert(1, ET.fromstring("<backup><duration>1</duration></backup>"))
    following.insert(2, tied)
    repair_from_the_print(score, picture, LINES, NOTE_HEAD)
    assert (tied.findtext("pitch/alter"), in_another_voice.findtext("pitch/alter")) == ("2", None)


def test_a_double_sharp_is_found_at_the_edge_of_a_large_picture_and_notes_outside_it_stay(picture, tmp_path):
    score = as_the_reader_wrote_it()
    left = 857 - 65
    for comment, x, y in places(score):
        comment.text = f" imgpos: {3 * (x - left)}, {3 * y} "
    cut = cv2.imread(picture, cv2.IMREAD_GRAYSCALE)[:, left:left + 300]
    cv2.imwrite(str(tmp_path / "large.png"), cv2.resize(cut, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC))
    repair_from_the_print(score, str(tmp_path / "large.png"), LINES, 3 * NOTE_HEAD)
    assert [new for old, new in zip(pitches(as_the_reader_wrote_it()), pitches(score)) if old != new] == [DOUBLE_SHARP]


def test_a_double_sharp_is_found_under_a_clef_with_an_8_below(picture):
    score = as_the_reader_wrote_it()
    for clef in score.iterfind(".//clef[@number='2']"):
        ET.SubElement(clef, "clef-octave-change").text = "-1"
    for octave in score.iterfind(".//note[staff='2']/pitch/octave"):
        octave.text = str(int(octave.text) - 1)
    repair_from_the_print(score, picture, LINES, NOTE_HEAD)
    assert [sign for sign in pitches(score) if sign[-1] == "double-sharp"] == [(8, "F", "2", "1", "double-sharp")]


def test_a_page_without_a_picture_or_a_measured_note_head_stays_as_read(picture, tmp_path):
    for image, note_head in ((picture, None), (str(tmp_path / "missing.png"), NOTE_HEAD)):
        score = as_the_reader_wrote_it()
        repair_from_the_print(score, image, LINES, note_head)
        assert pitches(score) == pitches(as_the_reader_wrote_it())


def test_notes_printed_below_the_readers_lowest_go_a_ledger_line_lower_and_the_right_low_notes_stay(low_notes):
    score = as_the_reader_wrote_it(LOW_NOTES)
    repair_from_the_print(score, low_notes, LOW_NOTES_LINES, LOW_NOTES_HEAD)
    as_read = pitches(as_the_reader_wrote_it(LOW_NOTES))
    changed = [(old[0], old[1] + old[3], new[1] + new[3]) for old, new in zip(as_read, pitches(score)) if old != new]
    assert changed == [(7, "E1", "C1"), (14, "E1", "C1"), (18, "E1", "C1"), (19, "D1", "B0"), (19, "E1", "C1")]
    assert sum((step, octave) in (("D", "1"), ("E", "1")) for _, step, _, octave, _ in as_read) == len(changed) + 9


def first_low_note(score: ET.Element) -> tuple[list[ET.Element], ET.Element]:
    bars = list(score.iter("measure"))[6:8]
    return bars, next(note for note in bars[0].iter("note") if note.findtext("pitch/step") + note.findtext("pitch/octave") == "E1")


def test_a_low_note_takes_the_note_tied_to_it_along(low_notes):
    score = as_the_reader_wrote_it(LOW_NOTES)
    (bar, following), note = first_low_note(score)
    for later in list(bar)[list(bar).index(note) + 1:]:
        bar.remove(later)
    note.insert(2, ET.Element("tie", type="start"))
    tied, untied = (ET.fromstring(f"<note><pitch><step>E</step><octave>1</octave></pitch><duration>1</duration>{tie}<staff>2</staff></note>")
                    for tie in ('<tie type="stop"/>', ""))
    following.insert(0, untied)
    following.insert(1, ET.fromstring("<backup><duration>1</duration></backup>"))
    following.insert(2, tied)
    repair_from_the_print(score, low_notes, LOW_NOTES_LINES, LOW_NOTES_HEAD)
    assert [one.findtext("pitch/step") for one in (note, tied, untied)] == ["C", "C", "E"]


@pytest.mark.parametrize("fifths, alter, sign, expected", [
    ("0", "1", "sharp", ("C", "1", "1", "sharp")),
    ("0", "-1", "flat", ("C", "-1", "1", "flat")),
    ("2", None, None, ("C", "1", "1", None)),
    ("-3", "-1", None, ("C", None, "1", None)),
    ("2", "0", "natural", ("C", "1", "1", None)),
    ("7", "0", "natural", ("C", None, "1", "natural")),
])
def test_a_low_note_keeps_its_own_sign_and_otherwise_takes_the_key_signature(low_notes, fifths, alter, sign, expected):
    score = as_the_reader_wrote_it(LOW_NOTES)
    for key in score.iter("fifths"):
        key.text = fifths
    _, note = first_low_note(score)
    if alter:
        pitch = note.find("pitch")
        pitch.insert(1, ET.Element("alter"))
        pitch.find("alter").text = alter
    if sign:
        note.insert(2, ET.Element("accidental"))
        note.find("accidental").text = sign
    repair_from_the_print(score, low_notes, LOW_NOTES_LINES, LOW_NOTES_HEAD)
    assert (*(note.findtext(f"pitch/{name}") for name in ("step", "alter", "octave")), note.findtext("accidental")) == expected


def octave_signs(score: ET.Element) -> list[tuple]:
    found = []
    for number, bar in enumerate(score.iter("measure"), start=1):
        for place, element in enumerate(bar):
            for shift in element.iter("octave-shift"):
                following = next((note for note in list(bar)[place:] if note.find("pitch") is not None), None)
                found.append((number, shift.get("type"), following is not None and following.findtext("pitch/step") + following.findtext("pitch/octave")))
    return found


def test_an_octave_line_ends_where_its_dashes_end_also_when_the_reader_wrote_no_end(octaves):
    score = as_the_reader_wrote_it(OCTAVES)
    assert octave_signs(score) == SIGNS_AS_READ
    repair_from_the_print(score, octaves, OCTAVE_LINES, OCTAVES_HEAD)
    assert octave_signs(score) == SIGNS_AS_PRINTED
    lower = [(old[0], int(old[3]) - int(new[3])) for old, new in zip(pitches(as_the_reader_wrote_it(OCTAVES)), pitches(score)) if old != new]
    assert lower == [(4, 1)] * 3 + [(16, 1)] * 14 + [(17, 1)] * 8


def test_the_sign_of_a_second_octave_line_stays_when_the_first_has_no_end(octaves):
    score = as_the_reader_wrote_it(OCTAVES)
    score.find(".//octave-shift[@type='stop']").set("type", "down")
    repair_from_the_print(score, octaves, OCTAVE_LINES, OCTAVES_HEAD)
    first, end, *later = SIGNS_AS_PRINTED
    assert octave_signs(score) == [first, end, (5, "down", "F5"), *later]


@pytest.mark.parametrize("row, left, inked_until, right", [(141, 783, 783, 880), (151, 1932, 1980, 2140)], ids=["a gap", "dashes run together"])
def test_an_octave_line_goes_on_over_a_fault_in_its_dashes(octaves, tmp_path, row, left, inked_until, right):
    faulty = cv2.imread(octaves, cv2.IMREAD_GRAYSCALE)
    faulty[row - 5:row + 6, left:right] = 255
    faulty[row - 1:row + 2, left:inked_until] = 0
    cv2.imwrite(str(tmp_path / "faulty.png"), faulty)
    score = as_the_reader_wrote_it(OCTAVES)
    repair_from_the_print(score, str(tmp_path / "faulty.png"), OCTAVE_LINES, OCTAVES_HEAD)
    assert octave_signs(score) == SIGNS_AS_PRINTED


def test_an_octave_line_whose_dashes_cannot_be_found_stays_as_read(octaves, tmp_path):
    empty = cv2.imread(octaves, cv2.IMREAD_GRAYSCALE)
    empty[:] = 255
    cv2.imwrite(str(tmp_path / "empty.png"), empty)
    score = as_the_reader_wrote_it(OCTAVES)
    repair_from_the_print(score, str(tmp_path / "empty.png"), OCTAVE_LINES, OCTAVES_HEAD)
    assert pitches(score) == pitches(as_the_reader_wrote_it(OCTAVES)) and octave_signs(score) == SIGNS_AS_READ


def test_an_octave_line_that_reaches_its_last_note_stays_as_read(octaves):
    score = as_the_reader_wrote_it(OCTAVES)
    bar = list(score.iter("measure"))[3]
    for note in bar.findall("note[staff='1']"):
        bar.remove(note)
    before = octave_signs(score)[:2]
    repair_from_the_print(score, octaves, OCTAVE_LINES, OCTAVES_HEAD)
    assert octave_signs(score)[:2] == before


def test_a_right_note_shows_the_sign_that_the_moved_note_before_it_took_along(low_notes):
    score = as_the_reader_wrote_it(LOW_NOTES)
    (bar, _), note = first_low_note(score)
    pitch, sharp = "<pitch><step>E</step><alter>1</alter><octave>1</octave></pitch>", ET.Element("accidental")
    sharp.text = "sharp"
    note.find("pitch").insert(1, ET.Element("alter"))
    note.find("pitch/alter").text = "1"
    note.insert(2, sharp)
    later = [ET.fromstring(f"<note>{pitch}<duration>1</duration><type>quarter</type><staff>2</staff></note>") for _ in range(2)]
    bar.extend(later)
    repair_from_the_print(score, low_notes, LOW_NOTES_LINES, LOW_NOTES_HEAD)
    assert [(one.findtext("pitch/step"), one.findtext("accidental")) for one in (note, *later)] == [("C", "sharp"), ("E", "sharp"), ("E", None)]


@with_homr
def test_the_scan_reader_finds_the_double_sharp_of_a_real_page():
    musicxml = read_homr.read_pdf(SCAN.read_bytes(), HOMR, "/audiveris/is/not/here").musicxml
    assert DOUBLE_SHARP in pitches(ET.fromstring(musicxml))
