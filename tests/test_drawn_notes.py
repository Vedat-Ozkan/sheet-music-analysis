import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests/data"
sys.path.insert(0, str(ROOT / "tools"))

from drawn_notes_check import check_file, numbered_notes
from page_gate import in_the_file, measure, ours

from engine.annotate import render
from engine.annotations import AnnotationList
from engine.render import engrave, load_toolkit, musicxml_text
from engine.score import MEI, XML_ID

READ_BY_THE_PDF_PROGRAM_ITSELF = [
    "chopin_prelude_op28_no4_audiveris.mxl",
    "local/ravel-oiseaux-tristes-scan-verovio-crashed-beam-setting0.mxl",
    "tuplet_rests/ave_maria_variant0.mxl",
    "pdf_warnings/haydn_she_never_told_variant0.mxl",
    "pdf_warnings/kinkel_trennung_variant0.mxl",
    "pdf_warnings/schubert_die_stadt_ly_raw.mxl",
]


def faults(path: Path, *steps: str) -> list[dict]:
    return [note for note in check_file(path)["lost"] if note["step"] in steps]


def never_drawn(path: Path) -> list[dict]:
    return faults(path, "import", "tidy", "page")


@pytest.mark.parametrize("name", READ_BY_THE_PDF_PROGRAM_ITSELF)
def test_a_chord_whose_every_note_names_the_beam_is_drawn(name):
    assert never_drawn(DATA / name) == []


def test_a_note_is_drawn_when_its_double_on_the_other_staff_is_hidden(tmp_path):
    root = ET.parse(DATA / "export-brahms-118-2.musicxml").getroot()
    bar = next(bar for bar in root.iter("measure") if bar.get("number") == "7")
    double = next(note for note in bar.findall("note") if (note.findtext("pitch/step"), note.findtext("pitch/octave"), note.findtext("voice")) == ("B", "2", "5")
                  and note.find("chord") is None)
    double.set("print-object", "no")
    score = tmp_path / "hidden-double.musicxml"
    score.write_bytes(ET.tostring(root))
    assert never_drawn(score) == []


def test_notes_under_an_octave_line_without_an_end_are_drawn_at_their_pitch():
    assert faults(DATA / "chopin_prelude_op28_no4_audiveris.mxl", "octave") == []


@pytest.mark.parametrize("name", [
    "chopin_ballade_op23_pdmx.mxl",
    "chopin_nocturne_op9_no2.mxl",
    "local/ravel-oiseaux-tristes-scan-verovio-crashed-beam-setting0.mxl",
    "octave_lines/bartok-op6-5-bars-76-80-scan-reading.musicxml",
    "local/octave_lines/liszt-chapelle-bars-20-23-scan-reading.musicxml",
    "local/octave_lines/liszt-orage-bars-41-43-scan-reading.musicxml",
    "octave_lines/medtner-op35-4-bars-52-54-scan-reading.musicxml",
    "local/octave_lines/medtner-op48-2-bars-104-110.musicxml",
    "octave_lines/debussy-reflets-bars-29-30.musicxml",
    "octave_lines/debussy-reflets-bars-91-92.musicxml",
])
def test_every_note_moved_by_an_octave_has_the_sign_over_it_and_no_other_note(name):
    assert faults(DATA / name, "octave", "under a sign", "not as the file") == []


def spelled(pitch: str) -> str:
    step, alter, octave = pitch[0], pitch[1:-1], pitch[-1]
    return step + {"": "", "0": "", "-1": "b", "1": "#", "-2": "bb", "2": "##"}[alter] + octave


NOCTURNE = "chopin_nocturne_op9_no2.mxl"
BARTOK = "octave_lines/bartok-op6-5-bars-76-80-scan-reading.musicxml"
MEDTNER = "octave_lines/medtner-op35-4-bars-52-54-scan-reading.musicxml"
BEFORE_THE_NOCTURNE_LINE, AFTER_THE_NOCTURNE_LINE = {("30", 168, "Eb6"): 6}, {("36", 0, "G4"): 4, ("36", 0, "Eb5"): 5}


@pytest.mark.parametrize("name, size, place, before, first, last, after", [
    (NOCTURNE, "8", "above", BEFORE_THE_NOCTURNE_LINE, {("30", 192, "Eb6"): 5, ("30", 192, "Eb7"): 6}, {("35", 90, "D5"): 4}, AFTER_THE_NOCTURNE_LINE),
    (NOCTURNE, "15", "above", BEFORE_THE_NOCTURNE_LINE, {("30", 192, "Eb6"): 4, ("30", 192, "Eb7"): 5}, {("35", 90, "D5"): 3}, AFTER_THE_NOCTURNE_LINE),
    (NOCTURNE, "22", "above", BEFORE_THE_NOCTURNE_LINE, {("30", 192, "Eb6"): 3, ("30", 192, "Eb7"): 4}, {("35", 90, "D5"): 2}, AFTER_THE_NOCTURNE_LINE),
    (BARTOK, "8", "above", {("76", 9, "F6"): 6, ("76", 9, "A5"): 5}, {("77", 0, "F6"): 5, ("77", 0, "A5"): 4},
     {("79", 9, "G6"): 5, ("79", 9, "A6"): 5}, {("80", 0, "G6"): 6, ("80", 0, "A6"): 6}),
    (MEDTNER, "8", "below", {("52", 198, "Bb2"): 2, ("52", 198, "Bb1"): 1}, {("53", 0, "F#2"): 3, ("53", 0, "F#1"): 2},
     {("53", 90, "C#2"): 3, ("53", 90, "C#1"): 2}, {("54", 18, "E0"): 0, ("53", 0, "Bb2"): 2}),
])
def test_a_line_covers_its_first_and_last_note_and_not_the_ones_beside_it(name, size, place, before, first, last, after):
    root = ET.fromstring(musicxml_text((DATA / name).read_bytes()))
    for shift in root.iter("octave-shift"):
        shift.set("size", size)
    score, notes = numbered_notes(ET.tostring(root))
    ids = {(note["bar"], note["at"], spelled(note["pitch"])): id for id, note in notes.items()}
    mei = ET.fromstring(load_toolkit(score).getMEI())
    written = {note.get(XML_ID): int(note.get("oct")) for note in mei.iter(f"{MEI}note")}
    expected = before | first | last | after
    assert {note: written[ids[note]] for note in expected} == expected
    line, = mei.iter(f"{MEI}octave")
    starts = next(element for element in mei.iter() if element.get(XML_ID) == line.get("startid")[1:])
    assert {note.get(XML_ID) for note in starts.iter(f"{MEI}note")} >= {ids[note] for note in first}
    assert line.get("endid")[1:] in {ids[note] for note in last}
    assert (line.get("dis"), line.get("dis.place")) == (size, place)


def place(note: dict) -> tuple[int, float]:
    return int(note["bar"]), note["at"]


@pytest.mark.parametrize("name, expected", [
    ("local/octave_lines/ravel-barque-bar-39", {("1", "below", ("39", "D2"), ("39", "F#1"), 3), ("2", "below", ("39", "D2"), ("39", "F#1"), 4)}),
    ("local/octave_lines/medtner-op48-2-bars-104-110", {("1", "above", ("107", "F5"), ("110", "Eb5"), 36)}),
    ("octave_lines/debussy-reflets-bars-29-30", {("1", "above", ("29", "Bb6"), ("29", "C7"), 2), ("1", "above", ("30", "Bb7"), ("30", "Gb7"), 3)}),
    ("octave_lines/debussy-reflets-bars-91-92", {("1", "above", ("91", "Bb5"), ("91", "F6"), 4), ("2", "above", ("91", "Bb4"), ("91", "F4"), 2)}),
])
def test_a_line_stays_in_its_bar_and_follows_its_voice_to_the_other_staff(name, expected):
    assert lines_drawn((DATA / f"{name}.musicxml").read_bytes()) == expected


def lines_drawn(score: bytes) -> set[tuple]:
    score, notes = numbered_notes(score)
    mei = ET.fromstring(load_toolkit(score).getMEI())
    chords = {chord.get(XML_ID): chord.find(f"{MEI}note").get(XML_ID) for chord in mei.iter(f"{MEI}chord")}
    moved = {note.get(XML_ID) for note in mei.iter(f"{MEI}note") if note.get("oct.ges")}
    drawn = set()
    for line in mei.iter(f"{MEI}octave"):
        first, last = (notes[chords.get(line.get(end)[1:], line.get(end)[1:])] for end in ("startid", "endid"))
        under = [note for name, note in notes.items() if name in moved and note["staff"] == first["staff"] and place(first) <= place(note) <= place(last)]
        drawn.add((line.get("staff"), line.get("dis.place"), *((note["bar"], spelled(note["pitch"])) for note in (first, last)), len(under)))
    return drawn


def read_at_another_pitch(score: bytes) -> list[str]:
    score, notes = numbered_notes(score)
    drawing = ours(score, None, None, False) | {"seconds": 0}
    return measure(drawing, in_the_file(score, notes), notes)["card"]["notes read at another pitch"]


@pytest.mark.parametrize("name", [
    "chopin_nocturne_op9_no2_pdmx.mxl",
    "local/octave_lines/ravel-barque-bars-70-71.musicxml",
    "local/octave_lines/ravel-jeux-deau-bars-47-48.musicxml",
])
def test_a_line_ends_before_the_next_note_of_a_crowded_bar(name):
    assert read_at_another_pitch(musicxml_text((DATA / name).read_bytes()).encode()) == []


def octave_sign(kind: str, staff: str = "1", number: str = "1", size: str = "8", offset: int = 0) -> ET.Element:
    return ET.fromstring(f'<direction><direction-type><octave-shift type="{kind}" size="{size}" number="{number}"/></direction-type>'
                         f"<offset>{offset}</offset><staff>{staff}</staff></direction>")


def bartok(*signs: tuple[str, str, ET.Element], upper_hand: dict[str, str] = {}, bass_voice: str = "2", bass_rests: bool = False) -> bytes:
    root = ET.parse(DATA / BARTOK).getroot()
    bars = {bar.get("number"): bar for bar in root.iter("measure")}
    for bar in bars.values():
        for direction in [direction for direction in bar.findall("direction") if direction.find("direction-type/octave-shift") is not None]:
            bar.remove(direction)
    for number, staff in upper_hand.items():
        upper, bass = ([note for note in bars[number].findall("note") if note.findtext("voice") == voice] for voice in ("1", "2"))
        for note in upper:
            note.find("staff").text = staff
        for note in upper if staff == "rest" else bass if bass_rests else []:
            bars[number].remove(note)
        if staff == "rest":
            bars[number].insert(list(bars[number]).index(bars[number].find("backup")),
                                ET.fromstring("<note><rest/><duration>12</duration><voice>1</voice><type>half</type><staff>1</staff></note>"))
        for note in bass:
            note.find("voice").text = bass_voice
    for number, before, sign in signs:
        bars[number].insert(list(bars[number]).index(bars[number].find(before)), sign)
    root.find("part/measure/attributes/staves").text = "3"
    return ET.tostring(root)


BAR_77 = ("77", "note", octave_sign("down")), ("78", "note", octave_sign("stop"))
WHOLE_BAR = {bar: ((bar, "F6"), (bar, "Bb5")) for bar in ("77", "78")}


@pytest.mark.parametrize("score, expected", [
    (bartok(*BAR_77, upper_hand={"77": "rest"}, bass_voice="1"), set()),
    (bartok(("77", "backup", octave_sign("down", offset=-12)), BAR_77[1], upper_hand={"77": "rest"}), set()),
    (bartok(("76", "backup", octave_sign("down")), BAR_77[1], upper_hand={"77": "2"}), set()),
    (bartok(BAR_77[0], ("79", "note", octave_sign("stop")), upper_hand={"77": "2"}), {("1", "above", *WHOLE_BAR["78"], 16)}),
    (bartok(("77", "note", octave_sign("down", "3")), ("79", "note", octave_sign("stop", "3")), upper_hand={"77": "2"}, bass_rests=True),
     {("2", "above", *WHOLE_BAR["77"], 16)}),
    (bartok(*BAR_77, upper_hand={"77": "2"}), set()),
], ids=["the bass has the same voice number", "the sign stands before the way back to the bass", "the sign stands at the end of the bar before",
        "the voice comes back to the staff of the sign", "the voice goes on to a third staff", "the bass plays on the other staff"])
def test_a_line_over_no_note_of_its_staff_moves_to_another_only_when_the_notes_after_the_sign_are_alone_there(score, expected):
    assert (lines_drawn(score), read_at_another_pitch(score)) == (expected, [])


@pytest.mark.parametrize("score, expected", [
    (bartok(BAR_77[0], ("78", "note", octave_sign("down", size="15")), BAR_77[1], ("79", "note", octave_sign("stop"))),
     {("1", "above", *WHOLE_BAR["77"], 16), ("1", "above", *WHOLE_BAR["78"], 16)}),
    (bartok(BAR_77[0], ("77", "note", octave_sign("up", number="2")), ("78", "note", octave_sign("stop", number="2")), ("79", "note", octave_sign("stop"))),
     {("1", "above", WHOLE_BAR["77"][0], WHOLE_BAR["78"][1], 32)}),
    (bartok(BAR_77[0], ("78", "note", octave_sign("down", number="2", size="15")), ("79", "note", octave_sign("stop", number="2")), ("80", "note", octave_sign("stop"))),
     {("1", "above", *WHOLE_BAR["77"], 16), ("1", "above", *WHOLE_BAR["78"], 16)}),
    (bartok(("77", "note", octave_sign("down", offset=9)), ("77", "note", octave_sign("stop", offset=6))), set()),
], ids=["a new line begins where the old one ends", "two lines begin together", "a line begins inside another", "the end stands before the start"])
def test_a_staff_has_one_line_at_a_time(score, expected):
    assert (lines_drawn(score), read_at_another_pitch(score)) == (expected, [])


def test_a_tempo_written_with_an_octave_sign_is_played():
    root = ET.parse(DATA / BARTOK).getroot()
    direction = next(direction for direction in root.iter("direction") if direction.find("direction-type/octave-shift") is not None)
    ET.SubElement(direction, "sound", tempo="72")
    assert 72 in [moment.get("tempo") for moment in load_toolkit(ET.tostring(root)).renderToTimemap()]


def test_a_passage_cut_out_inside_an_octave_line_has_the_sign():
    score = (DATA / "octave_lines/bartok-op6-5-bars-76-80-scan-reading.musicxml").read_bytes()
    assert 'class="octave' in "".join(engrave(score, (78, 78)).svgs)


def octave_line(kind: str, staff: str) -> ET.Element:
    return ET.fromstring(f'<direction><direction-type><octave-shift type="{kind}" size="8" number="1"/></direction-type><staff>{staff}</staff></direction>')


@pytest.mark.parametrize("open_staff, ended_staff", [("1", "2"), ("2", "1")])
def test_an_octave_line_that_ends_on_one_staff_leaves_an_open_one_on_the_other_no_effect(open_staff, ended_staff, tmp_path):
    root = ET.fromstring(musicxml_text((DATA / "chopin_nocturne_op9_no2.mxl").read_bytes()))
    bars = {bar.get("number"): bar for bar in root.iter("measure")}
    for bar in ("30", "35"):
        for direction in bars[bar].findall("direction"):
            if direction.find("direction-type/octave-shift") is not None:
                bars[bar].remove(direction)
    for staff in (open_staff, ended_staff):
        first = next(note for note in bars["30"].findall("note") if note.findtext("staff") == staff)
        bars["30"].insert(list(bars["30"]).index(first), octave_line("down" if staff == "1" else "up", staff))
    last = [note for note in bars["35"].findall("note") if note.findtext("staff") == ended_staff][-1]
    bars["35"].insert(list(bars["35"]).index(last) + 1, octave_line("stop", ended_staff))
    score = tmp_path / "one-line-open.musicxml"
    score.write_bytes(ET.tostring(root))
    assert faults(score, "octave") == []


def test_words_beside_an_octave_line_without_an_end_stay():
    root = ET.fromstring(musicxml_text((DATA / "chopin_prelude_op28_no4_audiveris.mxl").read_bytes()))
    direction = next(direction for direction in root.iterfind("part/measure[@number='23']/direction") if direction.find("direction-type/octave-shift") is not None)
    words = ET.Element("direction-type")
    ET.SubElement(words, "words").text = "dolce"
    direction.insert(0, words)
    assert any("dolce" in page for page in render(ET.tostring(root), AnnotationList(annotations=[])).svgs)
