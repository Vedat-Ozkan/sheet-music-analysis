import copy
import re
from fractions import Fraction
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest
from music21 import converter, midi

from engine import correct, from_notes, midi_score, notes
from engine.performance import marked_index
from engine.read_homr import joined_pages
from engine.read_pdf import GUESSED_METRE, clean, has_fact, mark_doubtful, problem_spots, with_fact, without_slurs
from engine.render import HOMR_READING, NUMBERED_AS_PRINTED, engrave, load_toolkit, musicxml_text, score_index
from engine.score import GUESSED_TIME, ScoreIndex
from kit import note_rules
from tests.test_careful_reading import PAGES
from tests.test_read_homr import page

DATA = Path(__file__).parent / "data/chopin_prelude_op28_no4_audiveris.mxl"
TRUTH = Path(__file__).parents[1] / "spike/omr/truth/chopin-prelude-4.mxl"


def index(score):
    return ScoreIndex(load_toolkit(score).getMEI())


def summary(bar):
    return sorted((e.staff, e.layer, e.onset, e.duration, e.pitch, e.grace) for e in bar.events if e.pitch)


def correction_text():
    truth = TRUTH.read_bytes()
    first = correct.bars_from_musicxml(truth, 12)
    second = correct.bars_from_musicxml(truth, 16)
    return first + "\n" + "\n".join(second.splitlines()[1:])


def test_correct_real_reading():
    reading = without_slurs(clean(DATA.read_bytes()))
    result = correct.replace_bars(reading, correction_text())
    before, after, truth = index(reading), index(result), index(TRUTH.read_bytes())
    for bar in after.measures:
        expected = truth if bar.number in {12, 16} else before
        assert summary(bar) == summary(expected.measure(bar.number))
    assert 12 in problem_spots(reading)[0]
    assert 12 not in problem_spots(result)[0]
    assert engrave(result).page_count > 0
    assert engrave(result, (12, 16)).png().startswith(b"\x89PNG")
    a, b = ET.fromstring(reading), ET.fromstring(result)
    for old, new in zip(a.findall("part/measure"), b.findall("part/measure")):
        if int(old.get("number")) in {12, 16}:
            continue
        old = copy.deepcopy(old)
        for element in old.iter():
            if element.tag in {"divisions", "duration"}:
                element.text = str(int(element.text) * 6)
        assert ET.tostring(old) == ET.tostring(new)


def test_bad_total_and_unknown_bar():
    reading = clean(DATA.read_bytes())
    with pytest.raises(correct.CorrectionError, match="adds up"):
        correct.replace_bars(reading, "N1 div=1 ts=2/2 ks=1s\nm12 len=4\n1.1: 1 C4\n2.1: 4 r")
    with pytest.raises(correct.CorrectionError, match="does not exist"):
        correct.replace_bars(reading, "N1 div=1 ts=2/2 ks=1s\nm99 len=4\n1.1: 4 C4\n2.1: 4 r")


def score():
    return b'''<score-partwise version="4.0"><part-list>
    <score-part id="P1"><part-name>Piano</part-name></score-part>
    <score-part id="P2"><part-name>Other</part-name></score-part></part-list>
    <part id="P1"><measure number="0" implicit="yes"><attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><tie type="start"/><type>quarter</type><notations><tied type="start"/><slur type="start" number="1"/></notations></note></measure>
    <measure number="1"><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><tie type="stop"/><type>whole</type><notations><tied type="stop"/><slur type="stop" number="1"/></notations></note></measure></part>
    <part id="P2"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><rest/><duration>4</duration><type>whole</type></note></measure></part></score-partwise>'''


def test_pickup_part_attributes_and_boundary_marks():
    original = score()
    with pytest.raises(correct.CorrectionError, match="Choose a part"):
        correct.bars_from_musicxml(original, 0)
    text = correct.bars_from_musicxml(original, 0, part="P1")
    assert "m0 len=1" in text
    result = correct.replace_bars(original, text.replace("C4~", "D4"), part="P1")
    a, b = ET.fromstring(original), ET.fromstring(result)
    filled, *own = b.findall("part")[1].findall("measure")
    assert filled.get("number") == "0" and [note.find("rest") is not None for note in filled.iter("note")] == [True]
    assert [ET.tostring(note) for bar in own for note in bar.iter("note")] == [ET.tostring(note) for note in a.findall("part")[1].iter("note")]
    assert ET.tostring(a.find("part/measure/attributes")) == ET.tostring(b.find("part/measure/attributes"))
    assert b.find(".//tie") is None
    assert [slur.get("type") for slur in b.iter("slur")] == ["start", "stop"]
    assert summary(index(result).measure(0))[0][4] == "D4"


def test_explicit_rest_only_voice_and_duplicate_voice():
    original = score()
    text = "N1 div=1 ts=4/4 ks=1s\nm1 len=4\n1.1: 4 r"
    result = correct.replace_bars(original, text, part="P1")
    assert ET.fromstring(result).findall("part")[0].findall("measure")[1].find("note/rest") is not None
    with pytest.raises(correct.CorrectionError, match="repeated voice"):
        correct.replace_bars(original, text + "\n1.1: 4 C4", part="P1")


def test_internal_ties_trailing_rests_and_terminal_ties():
    text = "N1 div=1 ts=4/4 ks=1s\nm1 len=4\n1.1: 1 C4~ C4 2 D4~"
    result = correct.replace_bars(score(), text, part="P1")
    events = [e for e in index(result).measure(1).events if e.pitch]
    assert [(e.pitch, e.tied) for e in events] == [("C4", True), ("C4", False), ("D4", False)]
    text = correct.bars_from_musicxml(TRUTH.read_bytes(), 12)
    assert "2.5: 24 B2+D#3+A3 72 r" in text
    assert all(v.duration > 0 for v in notes.decode(text).measure(12).events)


@pytest.mark.parametrize("text, message", [
    ("N1 div=0 ts=4/4 ks=0\nm1 len=4\n1.1: 4 C4", "positive"),
    ("N1 div=1 ts=4/4 ks=0\nm1 len=4\n1.1: C4", "no duration"),
    ("N1 div=1 ts=4/4 ks=0\nm1 len=4\n1.1: 0 C4", "positive"),
    ("N1 div=1 ts=4/4 ks=0\nm1 len=4\n2.1: 4 C4", "staff 2 does not exist"),
    ("N1 div=1000 ts=4/4 ks=0\nm1 len=4000\n1.1: 1 C4 3999 D4", "cannot be written as one note"),
    ("N1 div=6 ts=4/4 ks=0\nm1 len=24\n1.1: 5 C4 19 D4", "cannot be written as one note"),
])
def test_invalid_voice_data(text, message):
    with pytest.raises(correct.CorrectionError, match=message):
        correct.replace_bars(score(), text, part="P1")


def test_replace_bars_survives_notes_running_past_the_bar_end():
    score = (Path(__file__).parent / "data/correct_missed_triplet.musicxml").read_bytes()
    text = correct.bars_from_musicxml(score, 2)
    result = correct.replace_bars(score, text.replace("F5", "E5"))
    assert correct.bars_from_musicxml(result, 2) == text.replace("F5", "E5")


def test_a_note_list_with_its_marks_lines_corrects_like_one_without():
    score = (Path(__file__).parent / "data/chopin_nocturne_op9_no2.mxl").read_bytes()
    marked = notes.encode(marked_index(score), 2, 2)
    assert "\nx: " in marked
    corrected = ScoreIndex(load_toolkit(correct.replace_bars(score, marked)).getMEI()).measure(2)
    original = ScoreIndex(load_toolkit(score).getMEI()).measure(2)
    assert [(e.onset, e.duration, e.pitch) for e in corrected.events] == [(e.onset, e.duration, e.pitch) for e in original.events]


def test_a_correction_keeps_the_ornaments_of_the_notes_it_does_not_change():
    score = (Path(__file__).parent / "data/chopin_nocturne_op9_no2.mxl").read_bytes()
    corrected = correct.replace_bars(score, correct.bars_from_musicxml(score, 21).replace("2.5: 24 Eb2", "2.5: 24 F2"))
    ornaments = [[(mark.offset, mark.value, mark.pitch) for mark in marked_index(version).bar("21").marks if mark.kind == "ornament"]
                 for version in (score, corrected)]
    assert ornaments[0] == ornaments[1] == [(5, "tr", "Eb5")]


def nocturne_trills(score, bar="21"):
    return [(mark.offset, mark.value, mark.pitch) for mark in marked_index(score).bar(bar).marks if mark.kind == "ornament"]


def test_a_trill_whose_note_is_corrected_away_does_not_move_to_a_note_of_that_pitch_on_another_staff():
    score = (Path(__file__).parent / "data/chopin_nocturne_op9_no2.mxl").read_bytes()
    handed_out = correct.bars_from_musicxml(score, 21)
    moved = handed_out.replace("Eb5 12 Eb5 F5 Eb5 D5", "Eb5 12 Eb5 F5 D5 D5").replace("D3 G3+Eb4", "D3 G3+Eb5")
    assert nocturne_trills(correct.replace_bars(score, moved)) == []


def _signed(score, bar, sign):
    now, found, unit = Fraction(0), [], 1
    for measure in ET.fromstring(score).find("part").findall("measure"):
        unit = int(measure.findtext("attributes/divisions", str(unit)))
        for element in measure if measure.get("number") == str(bar) else ():
            length = Fraction(element.findtext("duration", "0")) / unit * (-1 if element.tag == "backup" else 1)
            if element.find(f"notations//{sign}") is not None:
                found.append((element.findtext("staff", "1"), now))
            now += length if element.find("chord") is None else 0
    return found


@pytest.mark.parametrize("bar, sign, was, now", [
    (5, "accent", "C#2", "D2"),
    (5, "accent", "G#5", "A5"),
    (5, "accent", "C#4+E4", "D4+E4"),
    (12, "staccato", "Db3", "Eb3"),
    (12, "staccato", "Ab3+Db4+F4", "Bb3+Db4+F4")])
def test_a_correction_keeps_the_accents_and_dots_of_the_chords_that_still_begin_there(bar, sign, was, now):
    score = from_notes.hand_in([PAGES[0]]).score
    asked = correct.bars_from_musicxml(score, bar)
    corrected = correct.replace_bars(score, asked.replace(was, now, 1))
    assert was in asked and _signed(corrected, bar, sign) == _signed(score, bar, sign) != []


def test_a_correction_keeps_the_fermatas_of_the_chords_that_still_begin_there():
    score = (DATA.parent / "part_writing_bwv303.musicxml").read_bytes()
    part = ET.fromstring(score).find("part").get("id")
    bar = next(m.get("number") for m in ET.fromstring(score).find("part").findall("measure") if m.find("note/notations/fermata") is not None)
    asked = correct.bars_from_musicxml(score, int(bar), part=part)
    corrected = correct.replace_bars(score, re.sub("[A-G]([#b]?)[45]", r"F\g<1>5", asked, count=1), part=part)
    assert corrected != score and _signed(corrected, bar, "fermata") == _signed(score, bar, "fermata") != []


def test_a_marks_line_without_ornaments_keeps_the_bars_printed_ornaments():
    score = (Path(__file__).parent / "data/chopin_nocturne_op9_no2.mxl").read_bytes()
    handed_out = correct.bars_from_musicxml(score, 21).replace("2.5: 24 Eb2", "2.5: 24 F2")
    with_dynamics = handed_out.replace("m21 len=288\n", "m21 len=288\nx: fp@0\n")
    assert nocturne_trills(correct.replace_bars(score, with_dynamics)) == [(5, "tr", "Eb5")]


def test_a_correction_keeps_a_trill_after_the_repeat_sign_that_splits_its_bar():
    page = (Path(__file__).parent / "data/careful/rules/repeat-and-endings-page1.n1").read_text()
    score = from_notes.score_from_pages([page.replace("m3 len=1\n", "m3 len=1\nx: tr@0:E5\n")])
    corrected = correct.replace_bars(score, correct.bars_from_musicxml(score, 2).replace("D5", "C5"))
    assert nocturne_trills(corrected, "2") == [(3, "tr", "E5")]


@pytest.mark.parametrize("mark", ["tr@0:E5^sharp", "tr@0:C###4"])
def test_an_ornament_the_builder_cannot_read_is_refused_by_the_rules_and_the_builder(mark):
    page = f"N1 page=1 div=1 ts=4/4 ks=0\nm1 len=4\nx: {mark}\n1.1: clef=G 4 E5"
    assert note_rules.problems(page)
    with pytest.raises(notes.NotesError):
        from_notes.score_from_pages([page])


def test_a_marks_line_that_adds_an_ornament_keeps_the_bars_printed_ornaments():
    score = (Path(__file__).parent / "data/chopin_nocturne_op9_no2.mxl").read_bytes()
    handed_out = correct.bars_from_musicxml(score, 21).replace("2.5: 24 Eb2", "2.5: 24 F2")
    added = handed_out.replace("m21 len=288\n", "m21 len=288\nx: mu@0:G5\n")
    assert nocturne_trills(correct.replace_bars(score, added)) == [(0, "mu", "G5"), (5, "tr", "Eb5")]


def test_a_trill_on_the_lower_staff_stays_when_both_staves_write_voice_1():
    def note(step, length, kind, staff, trill=""):
        return (f"<note><pitch><step>{step}</step><octave>4</octave></pitch><duration>{length}</duration><voice>1</voice>"
                f"<type>{kind}</type><staff>{staff}</staff>{trill}</note>")
    attributes = ("<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves>"
                  '<clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>')
    back = "<backup><duration>4</duration></backup>"
    score = ('<score-partwise version="3.1"><part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>'
             f'<part id="P1"><measure number="1">{attributes}{note("C", 4, "whole", 1)}{back}'
             f'{note("C", 2, "half", 2, "<notations><ornaments><trill-mark/></ornaments></notations>")}{note("D", 2, "half", 2)}</measure>'
             f'<measure number="2">{note("C", 4, "whole", 1)}{back}{note("C", 4, "whole", 2)}</measure></part></score-partwise>').encode()
    corrected = correct.replace_bars(score, correct.bars_from_musicxml(score, 1).replace("1.1: 4 C4", "1.1: 4 E4"))
    assert nocturne_trills(corrected, "1") == nocturne_trills(score, "1") == [(0, "tr", "C4")]


@pytest.mark.parametrize("mark", ["mu@0:E5^s", "ml@0:E5_f"])
def test_a_mordent_with_an_accidental_is_refused_by_the_rules_and_the_builder(mark):
    page = f"N1 page=1 div=1 ts=4/4 ks=0\nm1 len=4\nx: {mark}\n1.1: clef=G 4 E5"
    assert note_rules.problems(page)
    with pytest.raises(notes.NotesError):
        from_notes.score_from_pages([page])


READ = DATA.with_name("chopin_prelude_op28_no4_reading.musicxml")
HOMR_PAGE = DATA.parent / "homr" / "dvorak-op8-1-p1.musicxml"
QUARTET = DATA.parent / "homr" / "mendelssohn-op44-3-ii-p1.musicxml"


def joined_page(path: Path) -> bytes:
    return without_slurs(joined_pages([page(path.read_bytes())]))


def with_time_signatures(score: bytes, changes: dict[str, str], part: str | None = None) -> str:
    lines = []
    for bar, meter in changes.items():
        header, *listed = correct.bars_from_musicxml(score, index(score).bar(bar).number, part=part).splitlines()
        named, *voices = listed[next(place for place, line in enumerate(listed) if line.startswith(f"m{bar} ")):]
        lines += [f"{named.split(' ts=')[0]} ts={meter}", *voices]
    return "\n".join([header, *lines])


def meters(score: bytes) -> list[tuple[str, str]]:
    found = []
    for bar in index(score).measures:
        if not found or found[-1][1] != bar.meter:
            found.append((bar.name, bar.meter))
    return found


def sounding(score: bytes) -> list[tuple]:
    return [(bar.name, e.staff, e.onset, e.duration, e.pitch) for bar in index(score).measures for e in bar.events]


def test_a_corrected_time_signature_counts_the_beats_anew_and_keeps_every_note():
    score = with_guessed_time(HOMR_PAGE.read_bytes().replace(b"<software>homr<", f"<software>{HOMR_READING}<".encode()))
    after = correct.replace_bars(score, with_time_signatures(score, {"1": "3/4"}))
    assert meters(score) == [("1", "6/8")] and meters(after) == [("1", "3/4")]
    assert index(after).bar("2").offset_of(2) == 1 and index(score).bar("2").offset_of(2) == Fraction(3, 2)
    assert sounding(after) == sounding(score)
    assert problem_spots(score)[1] and not problem_spots(after)[1]
    review = correct.review_correction(score, after)
    assert review.changed_bars == [1] and "the time signature is now 3/4" in review.notes[1] and len(review.engravings) == 1


def test_a_time_signature_corrected_in_mid_piece_holds_until_the_next_one_in_every_part():
    score = joined_page(QUARTET)
    name = index(score).measures[4].name
    back = index(score).measures[7].name
    after = correct.replace_bars(score, with_time_signatures(score, {name: "3/4", back: "6/8"}, "P2"), part="P2")
    assert meters(after) == [(index(score).measures[0].name, "6/8"), (name, "3/4"), (back, "6/8")]
    assert all(len(part.findall("measure/attributes/time")) == 3 for part in ET.fromstring(after).findall("part"))
    assert sounding(after) == sounding(score)


def beams(score: bytes) -> list[list[tuple]]:
    return [[(beam.get("number"), beam.text) for beam in note.findall("beam")] for note in ET.fromstring(score).iter("note")]


def test_notes_of_a_careful_reading_are_beamed_anew_for_a_corrected_time_signature():
    page = (DATA.parent / "careful/dvorak-silhouette-1-page3.n1").read_text()
    right, misread = (from_notes.score_from_pages([re.sub(r"^N1 (page=\d+ )?", "N1 page=1 ", text)]) for text in (page, page.replace("ts=6/8", "ts=3/4")))
    first = index(misread).measures[0].name
    assert beams(misread) != beams(right) and beams(retimed(misread, {first: "6/8"})) == beams(right)


def test_notes_of_a_midi_file_are_beamed_anew_for_a_corrected_time_signature():
    played = midi.translate.streamToMidiFile(converter.parse(HOMR_PAGE)).writestr()
    score = midi_score.rebuild(played)
    assert index(score).meter == "6/8"
    there = retimed(score, {index(score).measures[0].name: "3/4"})
    assert beams(there) != beams(score) and beams(retimed(there, {index(score).measures[0].name: "6/8"})) == beams(score)


@pytest.mark.parametrize("path", [HOMR_PAGE, DATA.with_name("chopin_nocturne_op9_no2.mxl")], ids=["print", "own-file"])
def test_beams_of_a_print_or_the_users_own_file_stay_after_a_corrected_time_signature(path):
    score = path.read_bytes() if path.suffix == ".mxl" else joined_page(path)
    first = index(score).measures[0]
    other = {"6/8": "3/4", "12/8": "6/4"}[first.meter]
    after = retimed(score, {first.name: other})
    assert index(after).meter == other and any(beams(after))
    before = ET.fromstring(musicxml_text(score))
    assert beams(after) == beams(ET.tostring(before))


def test_a_corrected_time_signature_ends_where_the_print_states_the_old_one_again():
    score = DATA.with_name("triplet_hensel.musicxml").read_bytes()
    signs = [[bar.get("number") for bar in part.findall("measure") if bar.find("attributes/time") is not None] for part in ET.fromstring(score).findall("part")]
    assert signs == [["1", "26"]] * 2 and meters(score) == [("1", "6/8")]
    after = correct.replace_bars(score, with_time_signatures(score, {"20": "3/4"}, "P1"), part="P1")
    assert meters(after) == [("1", "6/8"), ("20", "3/4"), ("26", "6/8")]


@pytest.mark.parametrize("written, said", [
    (("ts=2/2", "ts=3/4"), "ts=3/4 in the first line"), (("ks=1s", "ks=2f"), "ks=2f at bar 5"), (("m5 len=96", "m5 len=96 ks=2f"), "ks=2f at bar 5"),
    (("\n1.1:", "\nx: ff@0\n1.1:"), "the x: line of bar 5"), (("1.1: 72 ", "1.1: 72 ("), "the slurs, dots"),
], ids=["header-time", "header-key", "bar-key", "marks", "slur"])
def test_what_a_correction_leaves_out_is_named(written, said):
    score = READ.read_bytes()
    text = correct.bars_from_musicxml(score, 5)
    assert correct.not_applied(score, text) == [] and text.replace(*written) != text
    [left_out] = correct.not_applied(score, text.replace(*written, 1))
    assert said in left_out


def test_an_accent_that_is_written_with_a_new_clef_is_not_named_as_left_out():
    score = (DATA.parent / "chopin_nocturne_op9_no2.mxl").read_bytes()
    text = correct.bars_from_musicxml(score, 1)
    first = re.search(r"1\.1: \d+ (\S+)", text)
    changed = text.replace(first[0], first[0].replace(first[1], f"clef=C {first[1]}>"))
    accents = [len(ET.fromstring(musicxml_text(one)).findall(".//accent")) for one in (score, correct.replace_bars(score, changed))]
    assert accents[1] == accents[0] + 1 and correct.not_applied(score, changed) == []


@pytest.mark.parametrize("sent", ["m20, m21 ts=3/4", "m20 ts=3/4 m26 ts=6/8"])
def test_a_time_signature_named_with_several_bars_on_one_line_is_written(sent):
    score = DATA.with_name("triplet_hensel.musicxml").read_bytes()
    part, text = correct.as_meant(score, sent, "P1")
    assert meters(correct.replace_bars(score, text, part=part)) == [("1", "6/8"), ("20", "3/4"), ("26", "6/8")]


@pytest.mark.parametrize("path, bars", [
    ("clefs/debussy-reflets-bar-32.musicxml", ["32"]), ("import_faults/debussy-reflets-bar-71.musicxml", ["71"]),
    ("chopin_nocturne_op9_no2.mxl", ["1", "2", "3", "4"]), ("ornament_accidentals.musicxml", ["1", "2"]),
])
def test_nothing_is_named_as_left_out_of_bars_sent_back_as_they_were(path, bars):
    score = (DATA.parent / path).read_bytes()
    _, _, handed_out = correct.bars_to_edit(score, bars)
    assert "x: " in handed_out and correct.not_applied(score, handed_out) == []


def pitches_on(index, name, staves):
    return sorted((event.onset, event.pitch) for event in index.bar(name).events if event.staff in staves and event.pitch and not event.grace)


@pytest.mark.parametrize("part, staves", [("P1", [1]), ("P2", [2]), ("P3", [3, 4])])
def test_a_bar_of_one_part_is_the_bar_the_whole_score_calls_so(part, staves):
    score = (DATA.parent / "song_names/arne-love-relapsd-openscore.mxl").read_bytes()
    for name in ("13", "14", "15", "40", "65"):
        _, _, handed_out = correct.bars_to_edit(score, [name], part)
        assert pitches_on(notes.decode(handed_out), name, [1, 2]) == pitches_on(score_index(score), name, staves), name


@pytest.mark.parametrize("name, right", [("14", "6 C5 D5 E5"), ("15", "6 C5 D5 E5")])
def test_a_correction_lands_in_the_bar_it_names(name, right):
    score = (DATA.parent / "song_names/arne-love-relapsd-openscore.mxl").read_bytes()
    corrected = score_index(correct.replace_bars(score, f"N1 div=6 ts=3/4 ks=2f\nm{name} len=18\n1.1: {right}", part="P2"))
    changed = [bar.name for bar in score_index(score).measures if pitches_on(corrected, bar.name, [1, 2, 3, 4]) != pitches_on(score_index(score), bar.name, [1, 2, 3, 4])]
    assert changed == [name]
    assert pitches_on(corrected, name, [2]) == [(0, "C5"), (1, "D5"), (2, "E5")]


def test_a_part_with_a_metre_of_its_own_can_be_corrected():
    score = (DATA.parent / "part_metres/faisst-dulde-bars-26-30-openscore.musicxml").read_bytes()
    _, _, handed_out = correct.bars_to_edit(score, ["27", "28"], "P1")
    corrected = correct.replace_bars(score, handed_out.replace("Bb4", "C5", 1), part="P1")
    pitches = [[event.pitch for event in score_index(file).bar("28").events if event.staff == 1 and event.pitch] for file in (score, corrected)]
    assert "ts=9/8" in handed_out
    assert pitches[1] == ["C5", *pitches[0][1:]]


def test_a_new_time_signature_reaches_a_part_that_lacks_the_last_bar():
    score = QUARTET.read_bytes()
    changed = correct.replace_bars(score, with_time_signatures(score, {"5": "3/4"}, "P2"), part="P2")
    parts = ET.fromstring(changed).findall("part")
    assert {len(part.findall("measure")) for part in parts} == {51}
    assert len({tuple(place for place, bar in enumerate(part.findall("measure")) if bar.find("attributes/time") is not None) for part in parts}) == 1
    assert [bar.meter for bar in index(changed).measures[4:7]] == ["6/8", "3/4", "3/4"]


def test_parts_whose_bars_cannot_be_matched_are_a_plain_answer():
    root = ET.fromstring(QUARTET.read_bytes())
    root.findall("part")[3].findall("measure")[8].set("number", "unknown")
    score = ET.tostring(root)
    with pytest.raises(correct.NotCorrectable, match="its parts do not all have the same number of bars"):
        correct.replace_bars(score, "N1 div=1 ts=3/4 ks=2s\nm5\n1.1: 3 r", part="P2")


def test_a_new_time_signature_after_a_pickup_keeps_slurs_ties_and_shading():
    root = ET.fromstring(from_notes.score_from_pages(PAGES))
    mark_doubtful(root.findall("part/measure")[1], "bar-1")
    score = ET.tostring(root)
    assert index(score).measures[0].is_pickup
    both = correct.bars_from_musicxml(score, 1).replace("m1 ", "m1 ts=3/4 ")
    alone = "\n".join([both.splitlines()[0], both[both.index("m1 "):]])
    for text in (both, alone):
        after = correct.replace_bars(score, text)
        assert index(after).bar("1").meter == "3/4"
        for kept in ("slur", "tied", "bookmark"):
            assert len(list(ET.fromstring(after).iter(kept))) == len(list(ET.fromstring(score).iter(kept))) > 0


def time(meter: str, guessed: str = "") -> str:
    beats, unit = meter.split("/")
    return f"<time{f' id={guessed!r}' * bool(guessed)}><beats>{beats}</beats><beat-type>{unit}</beat-type></time>"


def small_score(*bars: str, time: str = "4/4") -> bytes:
    first = f"<attributes><divisions>1</divisions>{globals()['time'](time)}</attributes>"
    return ("<score-partwise><identification/><part-list><score-part id='P1'><part-name/></score-part></part-list><part id='P1'>"
            + bars[0].replace(">", f">{first}", 1) + "".join(bars[1:]) + "</part></score-partwise>").encode()


def small_bar(number: str, length: int, extra: str = "", more: str = "") -> str:
    kind = {1: "quarter", 2: "half", 4: "whole"}[length]
    return (f"<measure number='{number}' {extra}><note><pitch><step>C</step><octave>5</octave></pitch><duration>{length}</duration>"
            f"<voice>1</voice><type>{kind}</type></note>{more}</measure>")


QUARTER_REST = "<note><rest/><duration>1</duration><voice>1</voice><type>quarter</type></note>"
REPEAT = "<barline location='right'><repeat direction='backward'/></barline>"


def told_guessed(score: bytes) -> bool:
    return has_fact(ET.fromstring(score), GUESSED_METRE)


def with_guessed_time(score: bytes, part: str | None = None) -> bytes:
    root = ET.fromstring(score)
    for each in root.findall("part" if part is None else f"part[@id='{part}']"):
        each.find("measure/attributes/time").set("id", f"{GUESSED_TIME}-{each.get('id')}")
    return with_fact(ET.tostring(root), GUESSED_METRE)


def retimed(score: bytes, changes: dict[str, str], part: str | None = None) -> bytes:
    return correct.replace_bars(score, with_time_signatures(score, changes, part), part=part)


def test_a_guessed_time_signature_is_told_until_corrections_have_set_every_bar_it_held():
    page = with_guessed_time(joined_page(HOMR_PAGE))
    later = retimed(page, {"5": "3/4"})
    assert told_guessed(later) and not told_guessed(retimed(later, {"1": "3/4"}))
    assert told_guessed(retimed(with_fact(joined_page(HOMR_PAGE), GUESSED_METRE), {"1": "3/4"}))
    quartet = with_guessed_time(joined_page(QUARTET), "P2")
    first = index(quartet).measures[0].name
    assert told_guessed(retimed(quartet, {"5": "3/4"}, "P1")) and not told_guessed(retimed(quartet, {first: "3/4"}, "P1"))


def test_a_guessed_time_signature_is_told_by_the_bars_it_holds_not_by_its_name():
    printed_then_guessed = small_score(*[small_bar(str(n), 2, more=QUARTER_REST) for n in (1, 2)],
                                       small_bar("3", 2, more=QUARTER_REST).replace("<note>", f"<attributes>{time('3/4', GUESSED_TIME)}</attributes><note>", 1),
                                       time="3/4")
    assert not told_guessed(retimed(with_fact(printed_then_guessed, GUESSED_METRE), {"3": "6/8"}))


@pytest.mark.parametrize("bar", ["0", "1"])
def test_a_guessed_time_signature_corrected_on_the_upbeat_or_the_bar_after_it_holds_for_both(bar):
    root = ET.fromstring(HOMR_PAGE.read_bytes())
    for sign in root.iterfind("part/measure/attributes/time"):
        sign.find("beats").text, sign.find("beat-type").text = "3", "4"
    score = with_guessed_time(ET.tostring(root))
    assert meters(score) == [("0", "3/4")] and index(score).measures[0].is_pickup
    after = retimed(score, {bar: "6/8"})
    assert meters(after) == [("0", "6/8")] and not told_guessed(after) and sounding(after) == sounding(score)
    review = correct.review_correction(score, after)
    assert review.changed_bars == [0] and review.ranges == [(0, 1)]
    later = retimed(score, {"2": "6/8"})
    assert meters(later) == [("0", "3/4"), ("2", "6/8")] and told_guessed(later)


@pytest.mark.parametrize("bar", ["1", "2"])
def test_a_time_signature_corrected_after_an_upbeat_the_print_counts_as_bar_1_holds_for_both(bar):
    root = ET.fromstring(HOMR_PAGE.read_bytes())
    for sign in root.iterfind("part/measure/attributes/time"):
        sign.find("beats").text, sign.find("beat-type").text = "3", "4"
    for number, measure in enumerate(root.find("part"), 1):
        measure.set("number", str(number))
    score = with_fact(with_guessed_time(ET.tostring(root)), NUMBERED_AS_PRINTED)
    assert index(score).measures[0].number == 1
    assert meters(retimed(score, {bar: "6/8"})) == [("1", "6/8")]


@pytest.mark.parametrize("score, text", [
    (READ.read_bytes(), with_time_signatures(READ.read_bytes(), {"1": "3/4"})),
    (small_score(*[small_bar(str(n), 2) for n in range(1, 5)], time="2/4"), "N1 div=1 ts=2/4 ks=0\n" + "\n".join(
        f"m{n} len=3{' ts=3/4' * (n == 1)}\n1.1: 3 C5" for n in range(1, 5))),
    (small_score(*[small_bar(str(n), 4) for n in range(1, 5)]), "N1 div=1 ts=4/4 ks=0\nm1 len=4 ts=7/4\n1.1: 4 C5"),
    (small_score(*[small_bar(str(n), 2) for n in range(1, 5)], time="3/4"), "N1 div=1 ts=3/4 ks=0\nm0 len=2 ts=2/4\n1.1: 2 C5"),
], ids=["shorter", "every-bar-sent-anew", "longer-without-pickup", "short-bars-read-as-pickup"])
def test_a_time_signature_with_bars_of_another_length_is_refused_before_anything_is_read(score, text):
    with pytest.raises(correct.CorrectionError, match="The time signature was not changed: it can be changed only to one whose bars are as long as before"):
        correct.replace_bars(score, text)


def test_a_time_signature_with_bars_of_the_same_length_is_set_on_a_score_without_a_pickup():
    score = small_score(*[small_bar(str(n), 4) for n in range(1, 5)])
    after = retimed(score, {"1": "2/2"})
    assert meters(after) == [("1", "2/2")] and sounding(after) == sounding(score)


def test_a_time_signature_is_not_changed_when_the_parts_have_different_ones():
    root = ET.fromstring(joined_page(QUARTET))
    sign = root.find("part[@id='P3']/measure/attributes/time")
    sign.find("beats").text, sign.find("beat-type").text = "3", "4"
    score = ET.tostring(root)
    with pytest.raises(correct.NotCorrectable, match="same time signatures"):
        retimed(score, {index(score).measures[0].name: "3/4"}, "P1")


def test_a_time_signature_is_not_added_to_a_score_that_has_none():
    score = re.sub(rb"<time.*?</time>", b"", small_score(*[small_bar(str(n), 4) for n in range(1, 3)]))
    with pytest.raises(correct.CorrectionError, match="bar 1 has none in this score"):
        correct.replace_bars(score, "N1 div=1 ts=4/4 ks=0\nm1 len=4 ts=4/4\n1.1: 4 C5")


def test_short_endings_that_complete_the_pickup_are_not_named():
    score = small_score(small_bar("0", 1, "implicit='yes'"), *[small_bar(str(n), 2, more=QUARTER_REST) for n in (1, 2)],
                        small_bar("3", 2, more=REPEAT), small_bar("4", 2), small_bar("5", 2, more=QUARTER_REST), time="3/4")
    assert correct.review_correction(score, retimed(score, {"1": "6/8"})).notes[0] == "Bar 0: the time signature is now 6/8, up to bar 5."


@pytest.mark.parametrize("upper, lower", [("1.1001", "2.2001"), ("1.1001", "2.1001"), ("1.2001", "2.1001")])
def test_a_voice_the_score_does_not_name_gets_a_number_no_other_staff_of_the_bar_uses(upper, lower):
    read = from_notes.score_from_pages(["N1 page=1 div=1 ts=4/4 ks=0\nm1 len=4\n1.1: clef=G 4 E5\n2.1: clef=F 4 C3"])
    score = read.replace(b"<voice>1001</voice>", b"<voice>1</voice>")
    assert "1.1: 4 E5\n2.2001: 4 C3" in correct.bars_from_musicxml(score, 1)
    again = correct.replace_bars(score, f"N1 div=1 ts=4/4 ks=0\nm1 len=4\n{upper}: 4 D5\n{lower}: 4 C3")
    assert len({note.findtext("voice") for note in ET.fromstring(again).iter("note")}) == 2
    assert problem_spots(again)[0] == []


def test_two_voices_of_a_staff_that_get_new_numbers_stay_in_their_order():
    read = from_notes.score_from_pages(["N1 page=1 div=1 ts=4/4 ks=0\nm1 len=4\n1.1: clef=G 4 E5\n2.1: clef=F 4 C3"])
    score = read.replace(b"<voice>1001</voice>", b"<voice>1</voice>")
    again = correct.replace_bars(score, "N1 div=1 ts=4/4 ks=0\nm1 len=4\n1.1001: 4 C5\n1.1002: 4 E4\n2.2001: 4 C3")
    upper, lower, left_hand = (int(note.findtext("voice")) for note in ET.fromstring(again).iter("note"))
    assert upper < lower and left_hand not in (upper, lower)
