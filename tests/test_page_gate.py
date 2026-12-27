import copy
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import pytest
from music21 import corpus

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests/data"
sys.path.insert(0, str(ROOT / "tools"))

import page_gate
from read_back import GLYPH, misread, read
from page_gate import S, bare, changes, chords_of, cut, drawn, in_the_file, joined_by_beams, measure, numbered_notes, ours
from tests.conftest import MAIN

BRAHMS = DATA / "export-brahms-118-2.musicxml"
NOCTURNE = DATA / "chopin_nocturne_op9_no2.mxl"
CORPUS = Path(corpus.__file__).parent
KYRIE_WITH_THREE_VERSES = CORPUS / "trecento/PMFC_23_15b-Kyrie Humano Generi b.xml"
STOPS_THE_ENGRAVER = DATA / "verovio-crashes/chaminade-l-absente-bar-46.musicxml"
ALBORADA = MAIN / "out/robustness/scores/ravel-alborada.musicxml"


def counted(drawing: dict, score: bytes, notes: dict) -> dict:
    return measure(drawing | {"seconds": 0}, in_the_file(score, notes), notes)["card"]


def without(score: bytes, *tags: str) -> bytes:
    root = ET.fromstring(score)
    for parent in root.iter():
        for child in [child for child in parent if child.tag in tags]:
            parent.remove(child)
    return ET.tostring(root, encoding="utf-8")


@pytest.mark.parametrize("draw", [bare, lambda score: ours(score, None, None, False)], ids=["engraver alone", "our drawing"])
def test_bars_of_the_file_that_are_not_drawn_are_counted_as_missing(draw):
    score, notes = numbered_notes(BRAHMS.read_bytes())
    half, left = cut(score, notes, lambda place, number: place < 4)
    found = counted(draw(half), score, notes)
    assert len(found["notes missing"]) == len(notes) - len(left) > 40
    whole = counted(draw(score), score, notes)
    assert (whole["notes missing"], whole["words missing"], whole["slurs missing"]) == ([], [], [])
    assert found["slurs missing"] and found["words missing"] and len(found["signs missing"]) > len(whole["signs missing"])


def test_beams_and_ties_the_page_lacks_are_counted():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    file = in_the_file(score, notes)
    plain = counted(bare(score), score, notes)
    assert plain["beams missing"] == [] and plain["ties missing"] == []
    found = counted(bare(without(score, "beam", "tie", "tied")), score, notes)
    assert len(found["beams missing"]) == len(file["beamed"]) > 500
    assert len(found["ties missing"]) == len(file["ties"]) > 5


def test_beams_between_the_hands_are_counted_as_missing_only_when_they_are_gone():
    score, notes = numbered_notes((DATA / "homr/medtner-op26-2-p1.musicxml").read_bytes())
    drawing = bare(score)
    found = counted(drawing, score, notes)
    assert found["beams missing"] == [] and found["beams added"] == []
    left = re.sub(r"<beamSpan\b[^>]*/>", "", drawing["mei"]).encode()
    assert len(counted(bare(left), score, notes)["beams missing"]) == 32


def test_notes_drawn_at_another_moment_than_the_file_says_are_counted():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    assert counted(bare(score), score, notes)["notes at another moment"] == []
    longer = counted(bare(without(score, "time-modification", "tuplet")), score, notes)
    assert len(longer["notes at another moment"]) > 30


def test_a_voice_in_9_8_over_a_piano_in_3_4_is_at_its_moment_only_where_both_fill_the_same_bar():
    score, notes = numbered_notes((DATA / "part_metres/faisst-dulde-bars-26-29-openscore.musicxml").read_bytes())
    assert counted(ours(score, None, None, False), score, notes)["notes at another moment"] == []
    assert {"bar 27", "bar 28", "bar 29"} == set(counted(bare(score), score, notes)["notes at another moment"])


@pytest.mark.parametrize("song", ["debussy-le-jet-d-eau-openscore.mxl", "mahler-wenn-mein-schatz-bars-91-92-openscore.musicxml"])
def test_lengths_that_contradict_the_note_values_and_steps_back_before_the_bar_are_not_taken_for_misplaced_notes(song):
    score, notes = numbered_notes((DATA / "part_metres" / song).read_bytes())
    assert counted(ours(score, None, None, False), score, notes)["notes at another moment"] == []


def test_what_a_player_can_no_longer_read_off_the_page_is_counted():
    score, notes = numbered_notes((DATA / "chopin_ballade_op23_pdmx.mxl").read_bytes())
    drawing = bare(score)
    before = misread(read(ET.fromstring(drawing["mei"]), [ET.fromstring(svg) for svg in drawing["card"]]), notes)
    assert before["notes read with another length"] == []
    for kind, fault in (("accid", "accidentals misread"), ("octave", "notes read at another pitch"), ("dots", "notes read with another length"), ("flag", "notes read with another length")):
        pages = [ET.fromstring(svg) for svg in drawing["card"]]
        for group in (group for page in pages for group in page.iter(f"{S}g") if page_gate.kind(group) == kind):
            group.clear()
        found = misread(read(ET.fromstring(drawing["mei"]), pages), notes)
        assert {name for name in found if len(found[name]) > len(before[name]) + 20} == {fault}


def test_a_score_with_a_staff_of_one_line_is_read_back():
    score, notes = numbered_notes((DATA / "beethoven-9-iv-triangle-openscore.musicxml").read_bytes())
    found = counted(ours(score, None, None, False), score, notes)
    assert found["notes read at another pitch"] == found["notes without a clef"] == found["notes not read"] == []


@pytest.mark.parametrize("kind, spoil, fault", [
    ("accid", lambda sign: [use.set("transform", use.get("transform").replace(", ", ", 1", 1)) for use in sign.iter(f"{S}use")], "accidentals misread"),
    ("dots", lambda dots: [dot.set("cy", str(float(dot.get("cy")) - 600)) for dot in dots.iter(f"{S}ellipse")], "notes read with another length"),
    ("dots", lambda dots: dots.set("visibility", "hidden"), "notes read with another length"),
    ("clef", lambda clef: clef.clear(), "notes without a clef"),
    ("clef", lambda clef: [use.set(GLYPH, "#E999") for use in clef.iter(f"{S}use")], "notes without a clef"),
], ids=["sign at another height", "dot moved away", "dot hidden", "no clef", "unknown clef"])
def test_signs_that_do_not_stand_where_they_belong_are_noticed(kind, spoil, fault):
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    drawing = bare(score)
    assert counted(drawing, score, notes)[fault] == []
    pages = [ET.fromstring(svg) for svg in drawing["card"]]
    for group in [group for page in pages for group in page.iter(f"{S}g") if page_gate.kind(group) == kind]:
        spoil(group)
    spoiled = drawing | {"card": [ET.tostring(page, encoding="unicode") for page in pages]}
    assert len(counted(spoiled, score, notes)[fault]) > 50


def bars_of(score: bytes) -> tuple[ET.Element, list[ET.Element]]:
    root = ET.fromstring(score)
    return root, root.find("part").findall("measure")


def hide(bar: ET.Element, staff: str, shown: str) -> None:
    bar.insert(0, ET.fromstring(f'<attributes><staff-details number="{staff}" print-object="{shown}" /></attributes>'))


def test_a_staff_the_file_does_not_hide_counts_as_missing_when_it_is_drawn_hidden():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    root, bars = bars_of(score)
    hide(bars[8], "2", "no")
    half_hidden = ET.tostring(root, encoding="utf-8")
    found = counted(bare(half_hidden), half_hidden, notes)
    assert len(found["notes missing"]) == sum(note["bar"] == bars[8].get("number") for note in notes.values()) > 10
    assert found["rests and signs not seen"] and counted(bare(score), score, notes)["rests and signs not seen"] == []


def test_a_staff_stays_hidden_until_the_file_shows_it_but_never_where_it_sounds():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    root, bars = bars_of(score)
    hide(bars[2], "2", "no")
    hide(bars[7], "2", "yes")
    bars[4].insert(0, ET.Element("print", {"new-system": "yes"}))
    lower = {place: {note.get("id") for note in bars[place].findall("note") if note.findtext("staff") == "2"} for place in range(2, 9)}
    silent = lower[3] | lower[6] | lower[8]
    assert page_gate.hidden_in_the_file(root.find("part"), {name: note for name, note in notes.items() if name not in silent}) == lower[3] | lower[6] != set()


def test_a_rest_hidden_on_a_staff_that_shows_is_counted():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    drawing = bare(score)
    pages = [ET.fromstring(svg) for svg in drawing["card"]]
    next(group for page in pages for group in page.iter(f"{S}g") if page_gate.kind(group) == "rest").set("visibility", "hidden")
    assert len(counted(drawing | {"card": [ET.tostring(page, encoding="unicode") for page in pages]}, score, notes)["rests and signs not seen"]) == 1


def test_a_beam_mark_on_one_note_alone_asks_for_no_beam():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    root, bars = bars_of(score)
    for bar in bars:
        for note in [note for note in bar.findall("note") if note.find("beam") is not None][1:]:
            for beam in note.findall("beam"):
                note.remove(beam)
    alone = ET.tostring(root, encoding="utf-8")
    found = counted(bare(alone), alone, notes)
    assert found["beams missing"] == []


def bar_of(meter: str, *notes: str) -> ET.Element:
    beats, unit = meter.split("/")
    written = []
    for number, note in enumerate(notes):
        length, voice, *marks = note.split()
        rest, beams = "<rest />" * ("rest" in marks), "".join(f'<beam number="{level}">{mark}</beam>' for level, mark in enumerate((mark for mark in marks if mark != "rest"), 1))
        written.append(f'<note id="{"abcdefgh"[number]}">{rest}<duration>{length}</duration><voice>{voice}</voice>{beams}</note>' if voice != "back" else f"<backup><duration>{length}</duration></backup>")
    return ET.fromstring(f"<measure><attributes><divisions>8</divisions><time><beats>{beats}</beats><beat-type>{unit}</beat-type></time></attributes>{''.join(written)}</measure>")


def part_of(*bars: ET.Element) -> ET.Element:
    part = ET.Element("part", {"id": "P1"})
    part.extend(bars)
    return part


@pytest.mark.parametrize("meter, notes, beamed", [
    ("2/4", ("4 1 begin", "4 1 rest", "8 back", "4 2 end", "4 2"), ""),
    ("2/4", ("4 1 begin", "4 1 rest", "4 back", "4 2 end", "4 2 begin"), "ad"),
    ("2/4", ("2 1 end continue", "1 1 end end backward", "1 1 rest"), "ab"),
    ("4/4", ("2 1 end end", "2 1 end end", "2 1 end end", "2 1 end end"), "abcd"),
    ("3/8", ("2 1 end", "2 1 begin", "4 1 rest"), "ab"),
    ("2/4", ("4 1 end", "4 1 rest", "4 1 end", "4 1 rest"), ""),
    ("3/4", ("8 1", "4 1 rest", "4 1 end", "4 1 end", "4 1 end"), "de"),
    ("6/8", ("8 1", "4 1 end", "4 1 end", "8 1"), ""),
    ("2/4", ("2 1 begin begin", "2 1 rest", "4 1 end", "8 1"), "ac"),
    ("2/4", ("4 1 begin", "4 1 rest", "4 1 end", "4 1 rest"), "ac"),
    ("2/4", ("4 1 begin", "4 1 rest continue", "4 1 end", "4 1 rest"), "abc"),
    ("2/4", ("4 1 begin", "4 1 rest", "4 1 continue", "4 1 rest"), ""),
    ("3/8", ("2 1 begin", "2 1 continue", "2 1 rest", "2 1 continue", "2 1 rest", "2 1 continue"), "ab"),
    ("2/4", ("2 1 begin", "2 1 rest", "2 1 continue", "2 1 rest", "8 1"), "ac"),
], ids=["another voice, too early", "goes on in another voice", "joined at the second level", "every note says end", "end and begin in one beat", "between rests",
        "over the beat", "over the half bar", "over a rest", "whole over a rest into another beat", "whole over a rest that has a mark of its own", "left open before a rest", "left open before rests in 3/8", "left open, a rest inside the beat"])
def test_a_beam_is_asked_for_where_one_is_meant(meter, notes, beamed):
    assert joined_by_beams(chords_of(part_of(bar_of(meter, *notes)))) == set(beamed)


def test_notes_that_all_end_a_beam_ask_for_none_in_a_part_with_words():
    part = part_of(bar_of("4/4", "4 1 end", "4 1 end", "4 1 begin", "4 1 end"))
    assert joined_by_beams(chords_of(part)) == {"a", "b", "c", "d"}
    ET.SubElement(part[0][1], "lyric")
    assert joined_by_beams(chords_of(part)) == {"c", "d"}


def test_a_time_signature_of_two_meters_can_be_read():
    assert joined_by_beams(chords_of(part_of(bar_of("3  2/8  4", "2 1 end", "2 1 end")))) == {"a", "b"}


def test_a_line_drawn_hidden_as_a_whole_is_still_measured():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    drawing = bare(score)
    pages = [ET.fromstring(svg) for svg in drawing["card"]]
    line = next(group for group in pages[0].iter(f"{S}g") if page_gate.kind(group) == "system")
    for staff in [group for group in line.iter(f"{S}g") if page_gate.kind(group) == "staff"]:
        staff.set("visibility", "hidden")
    hidden, whole = (counted(drawing | {"card": card}, score, notes) for card in ([ET.tostring(page, encoding="unicode") for page in pages], drawing["card"]))
    assert hidden["lines"] == whole["lines"] and len(hidden["notes missing"]) > 30


@pytest.mark.parametrize("next_bar, half_empty", [(0.5, 1), (0.7, 0)], ids=["the next bar would fit", "the next bar would crowd the line"])
def test_a_line_is_half_empty_only_when_the_next_bar_would_fit(next_bar, half_empty):
    score, _ = numbered_notes(NOCTURNE.read_bytes())
    pages = [ET.fromstring(svg) for svg in bare(score)["card"]]
    lines = [page_gate.bars_of(line) for page in pages for line in page_gate.groups(page, "system")]
    natural = {name: right - left for bars in lines for name, left, right in bars}
    room = lines[1][-1][2] - lines[1][0][1]
    natural |= {name: 0.5 * width for name, width in natural.items() if name in {name for name, _, _ in lines[1]}} | {lines[2][0][0]: next_bar * room}
    assert len(page_gate.line_fills(pages, natural)["lines half empty"]) == half_empty


def test_a_lone_short_note_before_rests_does_not_join_the_next_bar():
    part = part_of(bar_of("3/8", "4 1 begin", "4 1 rest", "4 1 rest"), bar_of("3/8", "4 1 continue", "4 1 continue", "4 1"))
    part[1][1].set("id", "x")
    part[1][2].set("id", "y")
    assert joined_by_beams(chords_of(part)) == {"x", "y"}


@pytest.mark.parametrize("first_beam, over_the_bar_line", [("begin end", True), ("begin continue", False)], ids=["the part writes its ends", "the part leaves them out"])
def test_a_beam_goes_over_a_bar_line_only_when_the_part_writes_its_ends(first_beam, over_the_bar_line):
    part = part_of(*(bar_of("2/4", *(f"4 1 {mark}" for mark in marks.split())) for marks in (first_beam, first_beam, "begin continue", "end")))
    notes = [str(number) for number, note in enumerate(part.iter("note")) if not note.set("id", str(number))]
    assert joined_by_beams(chords_of(part)) == set(notes if over_the_bar_line else notes[:-1])


def test_beams_our_drawing_loses_at_the_second_level_are_counted():
    score, notes = numbered_notes((DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes())
    score, notes = cut(score, notes, lambda place, number: number in ("1", "60", "61", "62"))
    lost = counted(ours(score, None, None, False), score, notes)["beams missing"]
    assert sorted(lost) == ["bar 60"] * 3 + ["bar 62"] * 3


def test_words_that_begin_outside_the_page_are_counted_as_missing():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    drawing = bare(score)
    assert counted(drawing, score, notes)["words missing"] == []
    pages = [ET.fromstring(svg) for svg in drawing["card"]]
    for text in [text for page in pages for group in page.iter(f"{S}g") if page_gate.kind(group) == "dir" for text in group.iter(f"{S}text") if text.get("x")]:
        text.set("x", "90000")
    assert counted(drawing | {"card": [ET.tostring(page, encoding="unicode") for page in pages]}, score, notes)["words missing"]


def test_verses_printed_over_each_other_are_counted_and_ours_stand_on_lines_of_their_own():
    score, notes = numbered_notes(KYRIE_WITH_THREE_VERSES.read_bytes())
    score, notes = cut(score, notes, lambda place, number: place < 8)
    alone, drawing = (counted(draw, score, notes) for draw in (bare(score), ours(score, None, None, False)))
    assert len(alone["words on words"]) > 20
    assert drawing["words on words"] == drawing["syllables missing"] == drawing["syllables added"] == []


def test_ties_and_slurs_of_notes_the_file_hides_are_those_of_the_file():
    score, notes = numbered_notes((DATA / "chopin_ballade_op23_pdmx.mxl").read_bytes())
    found = counted(bare(score), score, notes)
    assert found["ties added"] == found["slurs added"] == found["ties to another note"] == []
    assert len(counted(bare(without(score, "slur")), score, notes)["slurs missing"]) > 100


def test_a_chord_whose_ties_all_bend_one_way_is_counted():
    score, notes = numbered_notes((DATA / "chopin_ballade_op23_pdmx.mxl").read_bytes())
    root = ET.fromstring(score)
    for tie in root.iter("tied"):
        tie.set("orientation", "over")
    one_way = ET.tostring(root, encoding="utf-8")
    assert len(counted(bare(one_way), one_way, notes)["ties on one side"]) > len(counted(bare(score), score, notes)["ties on one side"])


def test_a_head_far_beside_the_others_of_its_moment_is_counted():
    score, notes = numbered_notes((DATA / "side_by_side/lehmann-woodpigeon-bars-17-18-openscore.musicxml").read_bytes())
    drawing = ours(score, None, None, False)
    assert counted(drawing, score, notes)["notes far beside their moment"] == []
    low = next(name for name, note in notes.items() if note["pitch"] == "A-13" and note["bar"] == "17")
    away = re.compile(rf'(<g id="{low}" class="note">.*?class="notehead">.*?translate\()([\d.]+)', re.S)
    drawing["card"] = [away.sub(lambda head: f"{head[1]}{float(head[2]) + 600}", page, count=1) for page in drawing["card"]]
    assert counted(drawing, score, notes)["notes far beside their moment"] == ["bar 17"]


def test_ties_and_slurs_without_an_end_in_the_file_are_counted_apart():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    root = ET.fromstring(score)
    for parent in root.iter():
        for end in [child for child in parent if child.tag in ("tie", "tied", "slur") and child.get("type") == "stop"]:
            parent.remove(end)
    endless = ET.tostring(root, encoding="utf-8")
    found = counted(bare(without(score, "tie", "tied", "slur")), endless, notes)
    file = in_the_file(score, notes)
    assert found["ties missing"] == found["slurs missing"] == []
    assert len(found["ties left open"]) == len(file["ties"]) > 5 and len(found["slurs left open"]) == len({start for start, _ in file["joined by slurs"]}) > 5


def test_signs_are_counted_as_the_engraver_names_them_and_not_when_the_file_hides_them():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    before = counted(bare(score), score, notes)
    root = ET.fromstring(score)
    plain = [note for note in root.iter("note") if note.get("id") in notes and note.find("notations") is None and note.find("chord") is None and note.find("grace") is None]
    signs = dict(zip((note.get("id") for note in plain[::9]), ("caesura", "breath", "artic", "artic", "artic")))
    for note, sign in zip(plain[::9], ("articulations/caesura", "articulations/breath-mark", "articulations/detached-legato", "technical/up-bow", "technical/down-bow")):
        group, name = sign.split("/")
        ET.SubElement(ET.SubElement(ET.SubElement(note, "notations"), group), name)
    hidden = ET.SubElement(plain[60], "notations", {"print-object": "no"})
    ET.SubElement(ET.SubElement(hidden, "articulations"), "accent")
    marked = ET.tostring(root, encoding="utf-8")
    found = counted(bare(marked), marked, notes)
    assert (found["signs missing"], found["signs added"]) == (before["signs missing"], before["signs added"])
    lost = counted(bare(score), marked, notes)["signs missing"]
    asked = [f"bar {notes[name]['bar']} {sign}" for name, sign in signs.items()] + [f"bar {notes[plain[18].get('id')]['bar']} artic"]
    assert sorted(lost) == sorted([*before["signs missing"], *asked])


def test_open_strings_and_rehearsal_letters_are_counted():
    score, notes = numbered_notes((DATA / "named_signs/dvorak-op61-bar-267.musicxml").read_bytes())
    root = ET.fromstring(score)
    letter = ET.fromstring('<direction placement="above"><direction-type><rehearsal>A</rehearsal></direction-type></direction>')
    root.find("part/measure").insert(1, letter)
    marked = ET.tostring(root, encoding="utf-8")
    alone, found = (counted(drawing, marked, notes) for drawing in (bare(marked), ours(marked, None, None, False)))
    assert alone["signs missing"] == ["bar 267 artic"] * 7
    assert not found["signs missing"] and not found["words missing"]
    assert counted(ours(score, None, None, False), marked, notes)["words missing"] == ["bar 267 A"]


@pytest.fixture
def words():
    score, notes = numbered_notes(BRAHMS.read_bytes())

    def written(*texts: str, times: int = 1, place: int = 2) -> tuple[bytes, dict]:
        root = ET.fromstring(score)
        bar = root.find("part").findall("measure")[place]
        direction = ET.Element("direction", {"placement": "above"})
        for text in texts:
            ET.SubElement(ET.SubElement(direction, "direction-type"), "words").text = text
        for _ in range(times):
            bar.insert(1, copy.deepcopy(direction))
        return ET.tostring(root, encoding="utf-8"), notes

    return written


@pytest.mark.parametrize("texts, times", [(("poco rit", "ard."), 1), (("dolce assai",), 2)], ids=["one word in two pieces", "written twice on one beat"])
def test_words_printed_as_a_reader_expects_are_not_missing(words, texts, times):
    score, notes = words(*texts, times=times)
    found = counted(ours(score, None, None, False), score, notes)
    assert (found["words missing"], found["words added"]) == ([], [])
    assert counted(ours(words()[0], None, None, False), score, notes)["words missing"]


def test_words_printed_without_the_space_between_them_are_missing(words):
    score, notes = words("un tr\u00e8s\n", "l\u00e9ger")
    found = counted(bare(score), score, notes)
    assert (found["words missing"], found["words added"]) == (["bar 2 tr\u00e8s", "bar 2 l\u00e9ger"], ["bar 2 tr\u00e8sl\u00e9ger"])


def test_a_line_with_the_number_of_the_work_is_a_title_only_in_the_first_bar(words):
    plain = ours(words()[0], None, None, False)
    assert counted(plain, *words("From the Intermezzo, Op. 118 No. 2", place=0))["words missing"] == counted(plain, *words())["words missing"]
    assert len(counted(plain, *words("Tempo I as in Op. 118 No. 2"))["words missing"]) == len(counted(plain, *words())["words missing"]) + 6


def test_words_about_the_pedal_are_asked_for_but_not_a_typed_pedal_sign(words):
    plain = bare(words()[0])
    assert counted(plain, *words("Ped."))["words missing"] == []
    assert counted(plain, *words("senza Ped."))["words missing"] == ["bar 2 senza", "bar 2 Ped"]


def test_pedal_signs_that_are_lost_new_or_in_the_way_are_counted():
    score, notes = numbered_notes((DATA / "pedals/faure-en-sourdine-bars-4-8.musicxml").read_bytes())
    alone = counted(bare(score), score, notes)
    assert alone["pedal signs missing"] == alone["pedal signs added"] == []
    assert alone["pedal signs on pedal signs"]
    without_signs = counted(bare(without(score, "pedal")), score, notes)
    assert sum(in_the_file(score, notes)["pedal signs"].values()) == len(without_signs["pedal signs missing"]) > 20
    drawing = bare(score)
    head = re.search(r'class="notehead">\s*<use [^>]*(translate\([^)]*\))', drawing["card"][0])[1]
    drawing["card"][0] = re.sub(r'(<use [^>]*#E650[^>]*)translate\([^)]*\)', rf"\1{head}", drawing["card"][0], count=1)
    assert len(counted(drawing, score, notes)["pedal signs on music"]) == len(alone["pedal signs on music"]) + 1


def test_a_line_printed_twice_is_added_unless_the_file_has_it_twice(words):
    twice = bare(words("sempre dolce", times=2)[0])
    assert counted(twice, *words("sempre dolce", times=2))["words added"] == []
    assert counted(twice, *words("sempre dolce"))["words added"] == ["bar 2 sempre", "bar 2 dolce"]


@pytest.fixture
def marks_at():
    def written(*heights: int) -> tuple[bytes, dict]:
        score, notes = numbered_notes(BRAHMS.read_bytes())
        root = ET.fromstring(score)
        bar = root.find("part").findall("measure")[2]
        for height in heights:
            loudness, opens, closes = (ET.Element("direction") for _ in range(3))
            ET.SubElement(ET.SubElement(loudness, "direction-type"), "dynamics", {"default-y": str(height)}).append(ET.Element("sffz"))
            for direction, kind, number in ((opens, "crescendo", 0), (closes, "stop", len(bar))):
                ET.SubElement(ET.SubElement(direction, "direction-type"), "wedge", {"type": kind, "number": "5", "default-y": str(height)})
                bar.insert(number, direction)
            bar.insert(0, loudness)
        return ET.tostring(root, encoding="utf-8"), notes

    return written


def test_a_mark_above_the_staff_and_the_same_one_below_are_two(marks_at):
    one, before = bare(marks_at(-70)[0]), counted(bare(marks_at()[0]), *marks_at())
    found = counted(one, *marks_at(-70, 29))
    assert Counter(found["words missing"]) - Counter(before["words missing"]) == Counter(["bar 2 sffz"])
    assert Counter(found["signs missing"]) - Counter(before["signs missing"]) == Counter(["bar 2 hairpin"])


def test_a_mark_the_file_writes_twice_on_one_side_is_asked_for_once(marks_at):
    score, notes = marks_at(-70, -62)
    before = counted(bare(marks_at()[0]), *marks_at())
    for drawing in (bare(score), bare(marks_at(-70)[0])):
        found = counted(drawing, score, notes)
        assert all(found[count] == before[count] for count in ("words missing", "words added", "signs missing", "signs added"))


def test_two_words_printed_as_one_are_missing(words):
    score, notes = words("molto", "cantabile")
    found = counted(bare(score), score, notes)
    assert (found["words missing"], found["words added"]) == (["bar 2 molto", "bar 2 cantabile"], ["bar 2 moltocantabile"])


def test_a_metronome_mark_without_words_is_asked_for():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    root, bars = bars_of(score)
    bars[5].insert(0, ET.fromstring("<direction><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>77</per-minute></metronome></direction-type></direction>"))
    marked = ET.tostring(root, encoding="utf-8")
    assert counted(bare(marked), marked, notes)["tempo missing"] == []
    assert counted(bare(score), marked, notes)["tempo missing"] == [f"bar {bars[5].get('number')} =77"]


def test_one_of_two_slurs_on_a_beat_is_missed():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    root, bars = bars_of(score)
    upper, lower = ([note for note in bars[3].findall("note") if note.findtext("staff") == staff and note.find("chord") is None and note.find("rest") is None and note.find("grace") is None] for staff in "12")
    first = next(note for note in lower if notes[note.get("id")]["at"] == 0)
    for number, note, sort in ((5, first, "start"), (6, first, "start"), (5, lower[1], "stop"), (6, lower[3], "stop")):
        ET.SubElement(ET.SubElement(note, "notations"), "slur", {"type": sort, "number": str(number)})
    slurred = ET.tostring(root, encoding="utf-8")
    drawing, plain = bare(slurred), counted(bare(slurred), slurred, notes)["slurs missing"]
    for start, end in ((first, lower[1]), (first, lower[3])):
        left = re.sub(rf'<slur\b[^>]*startid="#{start.get("id")}"[^>]*endid="#{end.get("id")}"[^>]*/>', "", drawing["mei"])
        assert left != drawing["mei"]
        assert len(counted(drawing | {"mei": left}, slurred, notes)["slurs missing"]) == len(plain) + 1


def test_a_slur_drawn_to_another_note_is_counted():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    drawing = bare(score)
    slur = re.search(r'<slur\b[^>]*endid="#([^"]+)"[^>]*/>', drawing["mei"])
    other = next(name for name in notes if notes[name]["bar"] == "20")
    turned = drawing["mei"].replace(slur[0], slur[0].replace(f'endid="#{slur[1]}"', f'endid="#{other}"'))
    assert not counted(drawing, score, notes)["slurs to another note"]
    assert len(counted(drawing | {"mei": turned}, score, notes)["slurs to another note"]) == 1


@pytest.mark.parametrize("notes, slurs, joined, left_open, unclear", [
    (("8 1", "8 1", "8 1", "8 1"), "a< b> c< d>", [("a", "b"), ("c", "d")], [], []),
    (("8 1", "8 1", "16 back", "8 2", "8 2"), "b> e<", [], ["e"], []),
    (("16 1", "16 1", "32 back", "8 2", "24 2"), "a< e> d< b>", [("a", "b"), ("d", "e")], [], []),
    (("16 1", "16 1", "32 back", "8 2", "24 3"), "a< d< e>", [], [], ["a", "d"]),
    (("8 1", "8 1", "16 1", "32 back", "4 2", "4 3", "24 4"), "a< e< f> g< c>", [], [], ["a", "e", "g"]),
])
def test_slurs_of_the_file_are_joined_by_time_and_left_unclear_in_doubt(notes, slurs, joined, left_open, unclear):
    part = part_of(bar_of("4/4", *notes))
    for name, side in slurs.split():
        note = part.find(f".//note[@id='{name}']")
        ET.SubElement(ET.SubElement(note, "notations"), "slur", {"type": "start" if side == "<" else "stop"})
    found = page_gate.slurs_of(part)
    assert (sorted(found[0]), found[1], sorted(found[2])) == (joined, left_open, unclear)


def test_a_slur_that_moves_to_the_note_drawn_for_two_is_not_missing():
    root = part_of(bar_of("2/4", "8 1", "8 1", "16 back", "8 2", "8 2"))
    notes = {name: {"part": "P1", "bar": "1", "at": at, "pitch": pitch, "traits": []} for name, at, pitch in (("a", 0, "C4"), ("b", 8, "E4"), ("d", 0, "C4"), ("e", 8, "G4"))}
    assert page_gate.heads_of(chords_of(root), notes) == {"a": "a", "b": "b", "d": "a", "e": "e"}


def test_an_octave_line_set_at_the_end_of_a_bar_belongs_to_the_next():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    root, bars = bars_of(score)
    for bar, sort in ((bars[3], "down"), (bars[4], "stop")):
        bar.append(ET.fromstring(f'<direction><direction-type><octave-shift type="{sort}" size="8" number="5" /></direction-type><staff>2</staff></direction>'))
    lined = ET.tostring(root, encoding="utf-8")
    found, lost = counted(bare(lined), lined, notes), counted(bare(score), lined, notes)
    assert "octave" not in " ".join(found["signs missing"] + found["signs added"])
    assert [sign for sign in lost["signs missing"] if "octave" in sign] == [f"bar {bars[4].get('number')} octave"]


def test_a_lost_bowing_and_an_accent_too_many_do_not_cancel_out():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    marked = {}
    for sign, place in (("technical/up-bow", 3), ("articulations/accent", 9)):
        root, bars = bars_of(score)
        note = next(note for note in bars[place].findall("note") if note.get("id") in notes and note.find("notations") is None and note.find("chord") is None)
        group, name = sign.split("/")
        ET.SubElement(ET.SubElement(ET.SubElement(note, "notations"), group), name)
        marked[place] = ET.tostring(root, encoding="utf-8"), f"bar {bars[place].get('number')} artic"
    found = counted(bare(marked[9][0]), marked[3][0], notes)
    assert (found["signs missing"], found["signs added"]) == ([marked[3][1]], [marked[9][1]])


def shaping(found: dict) -> dict[str, list[str]]:
    return {name: places for name, places in found.items() if places and name.rsplit(" ", 1)[0] in
            ("bar lines", "endings", "time signatures", "tuplet numbers", "tremolos", "arpeggios", "ornaments", "syllables", "bars", "bars drawn", "bars out of")}


def on_the_first_note(sign: str):
    return lambda bar: next(note for note in bar.findall("note") if note.find("pitch") is not None and note.find("notations") is None and note.find("lyric") is None
                            and note.find("grace") is None and note.find("chord") is None).append(ET.fromstring(sign))


def on_the_first_chord(sign: str):
    return lambda bar: next(note for note, above in zip(bar, bar[1:]) if above.find("chord") is not None and note.find("notations") is None and note.find("chord") is None).append(ET.fromstring(sign))


def at_the_start(sign: str):
    return lambda bar: bar.insert(0, ET.fromstring(sign))


@pytest.mark.parametrize("add, told", [
    (at_the_start('<barline location="left"><bar-style>heavy-light</bar-style><repeat direction="forward" /></barline>'), {"bar lines missing": ["bar 5 repeat begins"]}),
    (lambda bar: bar.append(ET.fromstring('<barline><bar-style>light-heavy</bar-style><repeat direction="backward" /></barline>')), {"bar lines missing": ["bar 6 repeat ends"]}),
    (lambda bar: bar.append(ET.fromstring("<barline><bar-style>light-light</bar-style></barline>")), {"bar lines missing": ["bar 6 double"]}),
    (lambda bar: (at_the_start('<barline location="left"><ending number="2" type="start" /></barline>')(bar),
                  bar.append(ET.fromstring('<barline><ending number="2" type="stop" /></barline>'))), {"endings missing": ["bar 5 2"]}),
    (at_the_start("<attributes><time><beats>6</beats><beat-type>4</beat-type></time></attributes>"), {"time signatures missing": ["bar 5 6/4"] * 2}),
    (at_the_start('<attributes><time symbol="common"><beats>4</beats><beat-type>4</beat-type></time></attributes>'), {"time signatures missing": ["bar 5 C"] * 2}),
    (on_the_first_note('<notations><ornaments><tremolo type="single">2</tremolo></ornaments></notations>'), {"tremolos missing": ["bar 5 2"]}),
    (on_the_first_chord("<notations><arpeggiate /></notations>"), {"arpeggios missing": ["bar 5 roll"]}),
    (on_the_first_note("<notations><ornaments><mordent /></ornaments></notations>"), {"ornaments missing": ["bar 5 mordent"]}),
    (on_the_first_note("<notations><ornaments><inverted-turn /></ornaments></notations>"), {"ornaments missing": ["bar 5 inverted turn"]}),
    (on_the_first_note("<lyric><syllabic>single</syllabic><text>l'\u00e2me,</text></lyric>"), {"syllables missing": ["bar 5 l\u00e2me"]}),
    (on_the_first_note("<lyric><syllabic>single</syllabic><text>6</text><elision> </elision><syllabic>single</syllabic><text>5</text></lyric>"), {"syllables missing": ["bar 5 65"]}),
    (on_the_first_note("<lyric><syllabic>single</syllabic><text>1. Al</text></lyric>"), {"syllables missing": ["bar 5 1Al"]}),
], ids=["repeat begins", "repeat ends", "double line", "ending", "time signature", "common time", "tremolo", "arpeggio", "mordent", "turn", "syllable", "two under one note", "number of a verse"])
def test_a_sign_that_shapes_the_music_is_asked_for_and_told_when_it_is_lost_or_too_many(add, told):
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    root, bars = bars_of(score)
    add(next(bar for bar in bars if bar.get("number") == "5"))
    marked = ET.tostring(root, encoding="utf-8")
    assert shaping(counted(bare(score), score, notes)) == shaping(counted(bare(marked), marked, notes)) == {}
    assert shaping(counted(bare(score), marked, notes)) == told
    assert shaping(counted(bare(marked), score, notes)) == {name.replace("missing", "added"): places for name, places in told.items()}


def test_a_tremolo_without_strokes_does_not_stop_the_check():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    root, bars = bars_of(score)
    on_the_first_note('<notations><ornaments><tremolo type="single" /></ornaments></notations>')(bars[5])
    assert shaping(counted(bare(score), ET.tostring(root), notes)) == {}


def test_the_number_of_a_tuplet_is_asked_for_once_and_not_when_the_file_hides_it():
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    drawing = bare(score)
    pages = [ET.fromstring(svg) for svg in drawing["card"]]
    numbers = [group for page in pages for group in page.iter(f"{S}g") if page_gate.kind(group) == "tupletNum"]
    for group in numbers:
        group.clear()
    lost = counted(drawing | {"card": [ET.tostring(page, encoding="unicode") for page in pages]}, score, notes)
    assert len(lost["tuplet numbers missing"]) == len(numbers) > 5
    root = ET.fromstring(score)
    for tuplet in root.iter("tuplet"):
        tuplet.set("show-number", "none")
    silent = ET.tostring(root, encoding="utf-8")
    assert shaping(counted(bare(silent), silent, notes)) == {}
    assert len(counted(drawing, silent, notes)["tuplet numbers added"]) == len(numbers)


def test_a_syllable_under_the_next_note_is_told():
    score, notes = numbered_notes((DATA / "lyrics/twinkle-melody-with-words.musicxml").read_bytes())
    assert shaping(counted(bare(score), score, notes)) == {}
    root = ET.fromstring(score)
    first, second = [note for note in root.iter("note") if note.find("lyric") is not None][:2]
    words = first.find("lyric"), second.find("lyric")
    first.append(words[1]), second.append(words[0])
    first.remove(words[0]), second.remove(words[1])
    found = shaping(counted(bare(ET.tostring(root, encoding="utf-8")), score, notes))
    assert found.keys() == {"syllables missing", "syllables added"} and len(found["syllables missing"]) == 2


def test_a_syllable_far_from_its_note_is_told():
    score, notes = numbered_notes((DATA / "lyrics/twinkle-melody-with-words.musicxml").read_bytes())
    drawing = bare(score)
    pages = [ET.fromstring(svg) for svg in drawing["card"]]
    line = next(line for group in pages[0].iter(f"{S}g") if page_gate.kind(group) == "syl" for line in group.iter(f"{S}text"))
    line.set("x", str(float(line.get("x")) + 900))
    moved = counted(drawing | {"card": [ET.tostring(page, encoding="unicode") for page in pages]}, score, notes)
    assert len(moved["syllables missing"]) == 1 and not moved["syllables added"]


def test_a_passage_is_asked_for_with_the_time_signature_it_starts_in_and_with_its_unnumbered_bars():
    score, _ = numbered_notes(BRAHMS.read_bytes())
    root, bars = bars_of(score)
    for part in root.findall("part"):
        part.findall("measure")[5].set("number", "X1")
    score = ET.tostring(root, encoding="utf-8")
    first, last = page_gate.places_asked(score, 4, 7)
    assert (first, last) == (places := [bar.get("number") for bar in bars].index("4"), places + 3)
    passage, notes = cut(*numbered_notes(score), lambda place, number: first <= place <= last)
    assert shaping(counted(bare(score, (4, 7)), passage, notes)) == {}


@pytest.mark.parametrize("change, told", [
    (lambda part, bars: (part.remove(bars[4]), part.insert(6, bars[4])), {"bars out of order": 1}),
    (lambda part, bars: part.remove(bars[4]), {"bars missing": 1}),
    (lambda part, bars: part.insert(8, copy.deepcopy(bars[4])), {"bars drawn twice": 1, "bars out of order": 1}),
], ids=["swapped", "lost", "drawn twice"])
def test_the_bars_stand_in_the_order_of_the_file(change, told):
    score, notes = numbered_notes(BRAHMS.read_bytes())
    root, bars = bars_of(score)
    change(root.find("part"), bars)
    found = shaping(counted(bare(ET.tostring(root, encoding="utf-8")), score, notes))
    assert {name: len(places) for name, places in found.items() if name.startswith("bars ")} == told


def test_the_order_of_the_bars_is_read_from_names_in_the_class_too():
    system = ET.fromstring(f'<g xmlns="{S[1:-1]}" class="system">' + "".join(f'<g class="measure"><g class="note id-{note}" /></g>' for note in ("a", "c", "b")) + "</g>")
    assert list(page_gate.places_of([system], {"a": 0, "b": 1, "c": 2}).values()) == [0, 2, 1]


TITLES = {"bare": "engraver alone", "base": "main", "new": "working tree"}


def told(capsys, results: dict, crashes: dict = {}, titles: dict = TITLES) -> tuple[bool, str]:
    failed = page_gate.report(results, titles, [], crashes)
    return failed, capsys.readouterr().out


def test_the_standing_faults_say_whose_they_are_and_what_the_base_had(capsys):
    def card(*bars: str) -> dict:
        return {"card": {"beams missing": [f"bar {bar}" for bar in bars], "notes": 90, "pages": 2}}

    failed, printed = told(capsys, {
        "theirs": {"bare": card("1", "2", "3"), "base": card("1", "2", "3"), "new": card("1", "2", "3")},
        "own": {"bare": card(), "base": card("4"), "new": card("4", "5")},
        "both": {"bare": card("6"), "base": card("7"), "new": card("7")},
        "clean": {"bare": card(), "base": card(), "new": card()},
        "engraver stops": {"bare": {"error": f"{page_gate.CRASHED} 11"}, "base": card("8"), "new": card("8")},
    }, {"engraver stops": "alone"})
    lines = [" ".join(line.split()) for line in printed.splitlines()]
    at = lines.index("card: beams missing 4 5 6")
    assert lines[at + 1:at + 4] == ["theirs 3 (base 3, engraver alone 3): the engraver's", "own 2 (base 1, engraver alone 0): ours", "both 1 (base 1, engraver alone 1): ours"]
    assert "not in these sums, because a version stopped: engraver stops: beams missing 1" in lines
    assert failed and "card: beams missing 1 -> 2, engraver alone 0: bar 5" in lines


@pytest.mark.parametrize("base, new, crashes, failed", [
    ("no answer after 600 s", "no answer after 600 s", {}, True),
    ("no answer after 600 s", "KeyError: 'broken'", {}, True),
    ("no answer after 600 s", None, {}, True),
    (f"{page_gate.CRASHED} 11", f"{page_gate.CRASHED} 11", {}, True),
    (f"{page_gate.CRASHED} 11", f"{page_gate.CRASHED} 11", {"a score": "alone"}, True),
    (f"{page_gate.CRASHED} 11", f"{page_gate.CRASHED} 11", {"a score": "always"}, False),
    ("no answer after 600 s", "no answer after 600 s", {"a score": "always"}, True),
], ids=["both too long", "two errors", "only the base", "both crash", "listed for the engraver alone", "listed", "listed but too long"])
def test_a_score_that_stops_fails_the_gate_unless_it_is_listed(capsys, base, new, crashes, failed):
    results = {"a score": {version: {"error": error} if error else {"card": {"pages": 1}} for version, error in (("bare", base), ("base", base), ("new", new))}}
    assert told(capsys, results, crashes)[0] == failed


def test_an_output_or_a_count_that_is_gone_is_worse():
    full, part = {"card": {"spike": []}, "PDF": {"spike": []}}, {"card": {}}
    assert changes(full, part, {}, ())[0] == ["PDF: spike is gone, so nothing is compared", "card: spike is gone, so nothing is compared"]
    assert changes(part, full, {}, ())[0] == ["PDF: spike is not in the base, so nothing is compared", "card: spike is not in the base, so nothing is compared"]


def test_a_fault_repaired_does_not_hide_a_new_one_of_its_kind():
    worse, better = changes({"card": {"slurs missing": ["bar 3"]}}, {"card": {"slurs missing": ["bar 9"]}}, {}, ())
    assert worse == ["card: slurs missing 1 -> 1: bar 9"] and better == ["card: slurs missing 1 -> 1: bar 3"]


def test_against_the_engraver_alone_only_the_cards_are_compared(capsys):
    both = {"card": {"spike": [], "labels on something": 0}, "PDF": {"spike": []}}
    alone = {"card": {"spike": []}}
    assert told(capsys, {"a score": {"bare": alone, "base": alone, "new": both}}, titles=TITLES | {"base": TITLES["bare"]})[0] is False


def test_the_check_leaves_the_way_pages_are_written_as_it_was():
    page = '<svg xmlns="http://www.w3.org/2000/svg"><g /></svg>'
    score, notes = numbered_notes(BRAHMS.read_bytes())
    counted(bare(score), score, notes)
    assert ET.tostring(ET.fromstring(page), encoding="unicode") == page


def test_a_drawing_that_cannot_be_read_is_an_error():
    with pytest.raises(ValueError, match="time its notes"):
        page_gate.moments("<notmei/>")
    with pytest.raises(ValueError, match="measure its bars"):
        page_gate.natural_widths("<notmei/>")
    score, notes = numbered_notes(BRAHMS.read_bytes())
    with pytest.raises(ValueError, match="no page"):
        counted(bare(score) | {"card": []}, score, notes)


@pytest.mark.skipif(not ALBORADA.exists(), reason="the long public scores are in the main checkout only")
def test_the_moments_of_a_long_piece_do_not_run_away():
    score, notes = numbered_notes(ALBORADA.read_bytes())
    late = {name: at - notes[name]["moment"] for name, at in page_gate.moments(bare(score)["mei"]).items() if name in notes}
    assert max(map(abs, late.values())) < 10


def test_a_tie_whose_end_belongs_to_another_tie_or_stands_two_bars_on_is_left_open_by_the_file():
    for score, start in ((CORPUS / "schumann_robert/dichterliebe_no2.xml", ("5", "A4")), (CORPUS / "schubert/Lindenbaum.xml", ("45", "C2"))):
        score, notes = numbered_notes(score.read_bytes())
        file = in_the_file(score, notes)
        assert start in {(bar, pitch) for _, bar, _, pitch, _ in file["ties left open"]}
        assert len(file["ties left open"]) <= 2 < len(file["ties"])


def test_notes_the_engraver_gives_no_moment_are_counted(monkeypatch):
    score, notes = numbered_notes(NOCTURNE.read_bytes())
    drawing = bare(score)
    assert counted(drawing, score, notes)["notes without a moment"] == []
    monkeypatch.setattr(page_gate, "moments", lambda mei: {})
    assert len(counted(drawing, score, notes)["notes without a moment"]) == sum("grace" not in note["traits"] for note in notes.values()) > 1000


def test_what_the_engraver_alone_draws_badly_is_seen_on_its_page():
    score, notes = numbered_notes((DATA / "local/ravel-oiseaux-tristes-scan-verovio-crashed-beam-setting0.mxl").read_bytes())
    found = counted(bare(score), score, notes)
    assert all(found[fault] for fault in ("slur through", "mark on mark", "rests on notes", "signs on notes", "staves with only rests", "lines half empty", "notes missing"))
    assert found["lines"] > 10


def pages_of(name: str) -> list[ET.Element]:
    return [ET.fromstring(page) for page in bare(numbered_notes((DATA / name).read_bytes())[0])["card"]]


@pytest.mark.parametrize("name", ["berg-op3-2-bars-176-179", "berg-op3-2-bars-219-221", "bridge-tis-but-a-week-bars-17-18"])
def test_lines_far_off_the_page_are_counted_and_our_pages_have_none(name):
    score, notes = numbered_notes((DATA / "slurs" / f"{name}.musicxml").read_bytes())
    assert counted(bare(score), score, notes)["lines off the page"]
    assert not counted(page_gate.ours(score, None, None, pdf=False), score, notes)["lines off the page"]


def test_a_rest_on_the_stem_of_another_voice_is_counted():
    assert len(page_gate.page_checks(pages_of("slurs/debussy-harmonie-du-soir-bar-67.musicxml"))["rests on stems and beams"]) == 2


def test_a_rest_on_a_beam_is_counted_and_one_beside_the_short_beam_of_the_next_note_is_not():
    pages = pages_of("homr/chopin-op67-joseffy-p1.musicxml")
    assert page_gate.page_checks(pages)["rests on stems and beams"] == []
    beamed = [(page_gate.points(beam.find(f"{S}polygon").get("points")), box) for page in pages for beam in page_gate.groups(page, "beam")
              for rest in page_gate.groups(beam, "rest") for box in rest.iter(f"{S}rect")]
    for outline, box in beamed:
        height = min(page_gate.height_at([*outline, outline[0]], float(box.get("x")) + float(box.get("width")) / 4))
        box.set("y", str(height - float(box.get("height")) / 2))
    assert len(page_gate.page_checks(pages)["rests on stems and beams"]) == len(beamed) == 8


def test_a_rest_on_a_note_written_across_from_the_other_hand_is_counted():
    pages = pages_of("local/ravel-oiseaux-tristes-scan-verovio-crashed-beam-setting0.mxl")
    on_their_own_staff = sum(any(page_gate.touch(rest, head) for head in page_gate.heads(staff)) for page in pages
                             for staff in page_gate.groups(page, "staff") for rest in page_gate.boxes(staff, {"rest"}))
    assert len(page_gate.page_checks(pages)["rests on notes"]) > on_their_own_staff > 0


@pytest.mark.parametrize("name, crossings", [("slurs/bridge-tis-but-a-week-bar-37.musicxml", 2), ("octave_lines/debussy-reflets-bars-29-30.musicxml", 0),
                                             ("part_metres/debussy-le-jet-d-eau-openscore.mxl", 0)], ids=["octave line on a stem", "octave line above", "dashes that go on after a line break"])
def test_a_line_that_runs_through_other_signs_is_counted(name, crossings):
    pages = pages_of(name)
    assert any(page_gate.lines_along(system) for page in pages for system in page_gate.groups(page, "system"))
    assert len(page_gate.page_checks(pages)["line through"]) == crossings


def test_a_staff_that_only_the_notes_name_is_counted_like_a_declared_one():
    score, notes = numbered_notes((DATA / "octave_lines/debussy-reflets-bars-91-92.musicxml").read_bytes())
    silent = score.replace(b"<staves>2</staves>", b"")
    assert silent != score
    assert counted(ours(silent, None, None, False), silent, notes) == counted(ours(score, None, None, False), score, notes)


def test_a_printed_page_whose_next_line_did_not_fit_is_counted_as_an_empty_foot():
    drawing = page_gate.ours(numbered_notes((DATA / "movements/choral-songs-02-invalid-page-3.mxl").read_bytes())[0], None, None, True)
    lines = [len(page_gate.groups(ET.fromstring(page), "system")) for page in drawing["PDF"]]
    assert page_gate.empty_feet([ET.fromstring(page) for page in drawing["PDF"]]) == [f"page {number}" for number in range(2, len(lines))]
    assert set(lines) == {1}


def test_a_score_that_stops_the_program_is_an_error_and_the_worst_result():
    stopped = drawn({"name": "stops", "path": STOPS_THE_ENGRAVER}, ROOT, None, 300)
    assert "signal" in stopped["error"]
    assert changes({"card": {"notes missing": []}}, stopped, {}, ())[0] == [f"STOPS WITH AN ERROR: {stopped['error']}"]


def test_a_missing_score_fails_the_gate(tmp_path, monkeypatch, capsys):
    scores = tmp_path / "scores.tsv"
    scores.write_text("twinkle\tsong\trepo:tests/data/lyrics/twinkle-melody-with-words.musicxml\nnot there\tsong\trepo:tests/data/no-such-score.musicxml\n")
    monkeypatch.setattr(page_gate, "LIST", scores)
    monkeypatch.setattr(sys, "argv", ["page_gate.py", "bare", "--jobs", "1"])
    with pytest.raises(SystemExit) as stop:
        page_gate.main()
    assert stop.value.code == 1
    assert "MISSING SCORE not there" in capsys.readouterr().out


def test_the_answers_of_an_earlier_run_are_taken_for_the_same_code_and_line_of_the_list_and_never_when_a_drawing_stopped(tmp_path, monkeypatch, capsys):
    scores = tmp_path / "scores.tsv"
    monkeypatch.setattr(page_gate, "LIST", scores)
    monkeypatch.setattr(page_gate, "MEASURED_BY", ("LICENSE",))

    def run(line: str, *sides: str) -> tuple[str, str]:
        scores.write_text(line)
        monkeypatch.setattr(sys, "argv", ["page_gate.py", *(sides or ["HEAD"]), "--jobs", "1", "--answers", str(tmp_path / "answers")])
        with pytest.raises(SystemExit):
            page_gate.main()
        _, told, said = capsys.readouterr().out.split("\n", 2)
        return re.sub(r" from [^,]+", "", told), said

    twinkle = "twinkle\tsong\trepo:tests/data/lyrics/twinkle-melody-with-words.musicxml"
    first, second, other = run(twinkle), run(twinkle), run(twinkle + "\tbars=2")
    assert first[0] == other[0] == "engraver alone and base: 0 answers taken, 2 drawn"
    assert second == ("engraver alone and base: 2 answers taken, 0 drawn", first[1])
    three_bars = twinkle + "\tbars=3"
    assert run(three_bars, "bare", "HEAD")[0] == "engraver alone and base: 0 answers taken, 1 drawn"
    assert run(three_bars)[0] == "engraver alone and base: 1 answers taken, 1 drawn"
    stops = "stops\todd\trepo:tests/data/verovio-crashes/chaminade-l-absente-bar-46.musicxml"
    before = run(stops)
    assert "signal" in before[1] and run(stops) == before


def test_sung_words_pressed_together_on_a_line_that_is_too_full_are_counted_and_syllables_of_one_word_are_not():
    from engine.annotate import ANNOTATED_OPTIONS

    score, notes = numbered_notes((DATA / "lyrics/davies-a-little-old-man-openscore.mxl").read_bytes())

    def with_bars_a_line(count: int) -> dict:
        broken = ET.fromstring(score)
        for bar in broken.find("part").findall("measure")[count::count]:
            bar.insert(0, ET.Element("print", {"new-system": "yes"}))
        toolkit = page_gate.loaded(ET.tostring(broken, encoding="unicode"), {**ANNOTATED_OPTIONS, "breaks": "encoded"}, "not read")
        return {"mei": toolkit.getMEI(), "card": [toolkit.renderToSVG(page) for page in range(1, toolkit.getPageCount() + 1)]}

    crowded = counted(with_bars_a_line(7), score, notes)
    as_the_engraver_breaks_it = counted(bare(score), score, notes)
    assert crowded["words close together"].count("page 1 line 1") > 30
    assert len(as_the_engraver_breaks_it["words close together"]) < 5
    assert crowded["words on words"] == []
    crushed = with_bars_a_line(11)
    every_pair = page_gate.page_checks([ET.fromstring(page) for page in crushed["card"]])["words close together"]
    assert len(every_pair) > len(counted(crushed, score, notes)["words close together"]) > 100


def test_the_first_line_of_our_drawing_is_broken_for_the_width_its_part_names_leave():
    score, notes = numbered_notes((DATA / "song_names/franz-traenen-openscore.mxl").read_bytes())
    drawing = counted(ours(score, None, None, False), score, notes)
    assert "page 1 line 1" not in drawing["words close together"]


@pytest.mark.parametrize("bars, fault", [
    ("import_faults/schumann-op48-10-bar-21", "signs on stems and beams"),
    ("import_faults/written-by-us-beam-on-the-other-staff", "beams far from their notes"),
    ("local/import_faults/ravel-jeux-deau-bar-23", "signs on stems and beams"),
    ("local/import_faults/ravel-jeux-deau-bars-53-54", "beams far from their notes"),
])
def test_our_marks_and_beams_stand_where_they_can_be_read(bars, fault):
    pages = [ET.fromstring(page) for page in ours((DATA / f"{bars}.musicxml").read_bytes(), None, None, False)["card"]]
    assert page_gate.page_checks(pages)[fault] == []


def test_beams_on_beams_and_signs_on_beams_are_counted():
    pages = pages_of("import_faults/schumann-op48-10-bar-21.musicxml")
    beams = page_gate.groups(pages[0], "beam")
    assert page_gate.page_checks(pages)["beams on beams"] == []
    beams[0].append(copy.deepcopy(beams[1].find(f"{S}polygon")))
    sign = next(box for artic in page_gate.groups(pages[0], "artic") for box in artic.iter(f"{S}rect"))
    x, y = page_gate.points(beams[1].find(f"{S}polygon").get("points"))[0]
    sign.set("x", str(x + 100)), sign.set("y", str(y - 50))
    checked = page_gate.page_checks(pages)
    assert len(checked["beams on beams"]) == 1 and checked["signs on stems and beams"]


@pytest.mark.parametrize("sort", ["clef", "flag", "slur"])
def test_a_slur_through_a_clef_a_flag_or_another_slur_is_told_by_its_bar(sort):
    drawing = bare(numbered_notes((DATA / "movements/choral-songs-02-invalid-page-1.mxl").read_bytes())[0])
    pages = [ET.fromstring(page) for page in drawing["card"]]
    bar_of = {slur.get(page_gate.XML_ID): bar.get("n") for bar in ET.fromstring(drawing["mei"]).iter(f"{page_gate.MEI}measure") for slur in bar.iter(f"{page_gate.MEI}slur")}
    before = Counter(page_gate.page_checks(pages, bar_of=bar_of)["slur through"])
    system = next(system for page in pages for system in page_gate.groups(page, "system") if page_gate.boxes(system, {"flag"}) and page_gate.groups(system, "slur"))
    slur, *others = page_gate.groups(system, "slur")
    x, y = page_gate.curve(slur)[10]
    if sort == "slur":
        others[-1].find(f"{S}path").set("d", f"M{x - 300},{y - 900} C{x - 100},{y - 300} {x + 100},{y + 300} {x + 300},{y + 900}")
    else:
        box = next(box for box in system.iter(f"{S}g") if box.get("class") == f"{sort} bounding-box" and box.find(f"{S}rect") is not None).find(f"{S}rect")
        for side, value in {"x": x - 100, "y": y - 100, "width": 200, "height": 200}.items():
            box.set(side, str(value))
    assert f"bar {bar_of[slur.get('id')]}" in Counter(page_gate.page_checks(pages, bar_of=bar_of)["slur through"]) - before
