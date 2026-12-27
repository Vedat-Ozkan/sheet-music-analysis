import copy
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import anyio
import pikepdf
import pytest
from mcp.client.client import Client

from engine import absent_bars, correct, read_homr
from engine import read_pdf as pdf_reader
from engine.broken_marks import timed
from engine.missing_staves import lines_read_before_each_left_out
from engine.octave_lines import octave_lines
from engine.read_homr import joined_pages, regroup_voices
from engine.read_pdf import preview, problem_spots, without_slurs
from engine.render import score_index
from engine.score import CARRIED_TIME
from server import app
from tests.test_chatgpt_flow import text_of


def pages_of_paper(count: int) -> bytes:
    pdf, out = pikepdf.new(), io.BytesIO()
    for _ in range(count):
        pdf.add_blank_page()
    pdf.save(out)
    return out.getvalue()


HOMR = os.environ.get("HOMR", read_homr.HOMR)
AUDIVERIS = os.environ.get("AUDIVERIS", pdf_reader.AUDIVERIS)
DATA = Path(__file__).parent / "data"
PAGES = DATA / "homr"
PICKUP, NO_PICKUP = (PAGES / "dvorak-op8-1-p1.musicxml").read_bytes(), (PAGES / "medtner-op26-2-p1.musicxml").read_bytes()
SCAN, TYPESET = DATA / "chopin-op67-small-page-scan.pdf", DATA / "chopin-28-4-mutopia.pdf"
READING = (DATA / "chopin_prelude_op28_no4_reading.musicxml").read_bytes()
QUARTET = [(PAGES / f"mendelssohn-op44-3-ii-p{page}.musicxml").read_bytes() for page in (1, 2)]
SMALL_NOTE_AFTER_A_VOICE = (PAGES / "medtner-op26-2-p4.musicxml").read_bytes()
CERTAINTY = "cost of the lengths, least certain length, pitch, accidental: {}"
LIKELY_RIGHT = CERTAINTY.format("0 0.97 0.99 0.99")
THREE_PAGES = pages_of_paper(3)
with_homr = pytest.mark.skipif(not os.path.exists(HOMR), reason="homr is not installed; set HOMR")
with_audiveris = pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")


def page(musicxml: bytes, certainty: str | None = LIKELY_RIGHT) -> ET.Element:
    root = ET.fromstring(musicxml)
    for measure in root.iter("measure"):
        if certainty:
            measure.append(ET.Comment(certainty))
    return root


def notes_in_time(measure: ET.Element) -> tuple[Counter, dict[str, list[tuple[int, int]]]]:
    found, voices, cursor, onset = Counter(), defaultdict(list), 0, 0
    for element in measure:
        length = int(element.findtext("duration") or 0)
        if element.tag == "backup":
            cursor -= length
        elif element.tag == "forward":
            cursor += length
        elif element.tag == "note":
            if element.find("chord") is None:
                onset = cursor
                cursor += length
            if element.find("chord") is None and element.find("grace") is None:
                voices[element.findtext("voice", "1")].append((onset, cursor))
            pitch = element.find("pitch")
            found[(element.findtext("staff", "1"), onset, length,
                   None if pitch is None else (pitch.findtext("step"), pitch.findtext("octave"), pitch.findtext("alter")))] += 1
    return found, voices


@pytest.mark.parametrize("page", [PICKUP, NO_PICKUP, SMALL_NOTE_AFTER_A_VOICE, QUARTET[1]], ids=["dvorak", "medtner", "medtner-p4", "mendelssohn"])
def test_regrouped_voices_keep_every_note_in_time_and_never_overlap(page):
    for measure in ET.fromstring(page).iter("measure"):
        before, _ = notes_in_time(measure)
        regroup_voices(measure)
        after, voices = notes_in_time(measure)
        assert after == before, measure.get("number")
        for spans in voices.values():
            assert all(end <= start for (_, end), (start, _) in zip(spans, spans[1:])), measure.get("number")


def clef_and_octave_line_of_each_note(score: ET.Element) -> list[Counter]:
    found = []
    for part in score.iter("part"):
        bars, under, clefs, notes = part.findall("measure"), {}, {}, Counter()
        for line in octave_lines(bars):
            under |= dict.fromkeys(line.notes, line.octaves)
        for _, element, *_ in sorted(timed(bars), key=lambda one: (one[2], one[1].tag == "note")):
            clefs |= {clef.get("number", "1"): clef.findtext("sign") for clef in element.findall("clef")}
            if element.find("pitch") is not None and element.find("grace") is None:
                staff = element.findtext("staff", "1")
                notes[staff, element.findtext("pitch/step"), element.findtext("pitch/octave"), clefs.get(staff), under.get(element, 0)] += 1
        found.append(notes)
    return found


@pytest.mark.parametrize("name", sorted(file.name for file in PAGES.glob("*-p[0-9]*.musicxml")))
def test_every_note_keeps_its_clef_and_its_octave_line(name):
    read = ET.fromstring((PAGES / name).read_bytes())
    assert clef_and_octave_line_of_each_note(ET.fromstring(joined_pages([copy.deepcopy(read)]))) == clef_and_octave_line_of_each_note(read)


def test_a_clef_at_a_moment_where_no_note_begins_stays_in_the_bar():
    note = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><staff>1</staff></note>"
    bar = ET.fromstring(f'<measure>{note}<backup><duration>2</duration></backup><attributes><clef number="1"><sign>F</sign></clef></attributes><backup><duration>2</duration></backup></measure>')
    regroup_voices(bar)
    assert len(bar.findall("attributes/clef")) == 1 and len(bar.findall("note")) == 1


@pytest.mark.parametrize("page, first", [(PICKUP, "0"), (NO_PICKUP, "1")], ids=["dvorak", "medtner"])
def test_only_a_narrow_opening_bar_is_numbered_as_a_pickup(page, first):
    read = ET.fromstring(page, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
    assert score_index(without_slurs(joined_pages([read]))).measures[0].name == first


def test_pages_join_into_one_score():
    musicxml = joined_pages([page(PICKUP), page(PICKUP)])
    assert problem_spots(musicxml) == ([], False)
    bars = len(ET.fromstring(PICKUP).find("part").findall("measure"))
    score = without_slurs(musicxml)
    assert [len(part.findall("measure")) for part in ET.fromstring(score).findall("part")] == [2 * bars]
    assert preview(score, problem_spots(score)).page_count >= 1


def test_a_bar_lost_in_one_staff_moves_no_later_page_and_its_line_is_doubtful():
    musicxml = joined_pages([page(read) for read in QUARTET])
    parts = ET.fromstring(musicxml).findall("part")
    assert [len(part.findall("measure")) for part in parts] == [102] * 4
    page_2 = ET.fromstring(QUARTET[1]).findall("part")
    for part, read in zip(parts, page_2):
        assert [bar.findtext("note/pitch/step") for bar in part.findall("measure")[51:]] == [
            bar.findtext("note/pitch/step") for bar in read.findall("measure")]
    in_doubt = [measure for measure in score_index(musicxml).measures if measure.number in problem_spots(musicxml)[0]]
    assert [segment.index for measure in in_doubt for segment in measure.segments] == list(range(32, 42))


def test_a_bar_our_reader_split_at_a_repeat_moves_no_later_number():
    [chorus] = [page(PICKUP, None)]
    bars = chorus.findall("part/measure")
    full, halves = bars[3], [copy.deepcopy(bars[3]) for _ in range(2)]
    for half in halves:
        for element in half.findall("*"):
            if element.tag in read_homr.TIMED:
                half.remove(element)
        note = ET.SubElement(half, "note")
        pitch = ET.SubElement(note, "pitch")
        ET.SubElement(pitch, "step").text, ET.SubElement(pitch, "octave").text = "C", "5"
        ET.SubElement(note, "duration").text = str(absent_bars.bar_extent(full) // 2)
    ET.SubElement(ET.SubElement(halves[0], "barline", location="right"), "repeat", direction="backward")
    halves[1].set("number", "X")
    halves[1].set("implicit", "yes")
    part = chorus.find("part")
    place = list(part).index(full)
    part[place:place + 1] = halves
    names = [measure.name for measure in score_index(joined_pages([page(NO_PICKUP), chorus, page(NO_PICKUP)])).measures]
    assert names == [str(number) for number in range(1, len(names) + 1)]
    assert len(names) == 2 * len(page(NO_PICKUP).findall("part/measure")) + len(bars)


STAND_IN = """#!{python}
import json, shutil, sys
from pathlib import Path
script, arguments = sys.argv[2], sys.argv[3:]
if script.endswith("homr_pages.py"):
    for page in (1, 2, 3):
        Path(arguments[1], f"page-{{page}}.png").touch()
    sys.exit()
for number, image in enumerate(arguments[1:], start=1):
    output = Path(image).with_suffix(".musicxml")
    record = {{"image": image, "outcome": "done", "note_head": 17.0}}
    text = Path({page!r}).read_text().replace("</measure>", "<!-- {certainty} --></measure>")
    if number in {faulty_pages}:
        {fault}
    output.write_text(text)
    print(json.dumps(record), flush=True)
"""


def homr_with_a_fault(tmp_path, fault, faulty_pages=(2,)) -> str:
    stand_in = tmp_path / "homr"
    stand_in.write_text(STAND_IN.format(python=sys.executable, page=str(PAGES / "dvorak-op8-1-p1.musicxml"),
                                        certainty=LIKELY_RIGHT, fault=fault, faulty_pages=faulty_pages))
    stand_in.chmod(0o755)
    return str(stand_in)


def read_with_a_fault(tmp_path, monkeypatch, fault, ours=pdf_reader.PdfReading(READING, 3, True), faulty_pages=(2,)):
    asked = []
    monkeypatch.setattr(pdf_reader, "read_pdf", lambda *args, **kwargs: asked.append(args) or ours)
    return read_homr.read_pdf(THREE_PAGES, homr_with_a_fault(tmp_path, fault, faulty_pages)), asked


def test_a_page_homr_says_has_no_music_is_left_out(tmp_path, monkeypatch):
    reading, asked = read_with_a_fault(tmp_path, monkeypatch, 'record["outcome"] = "no music"')
    assert asked == [] and reading.skipped == [2]


def test_the_user_is_told_when_the_time_signature_was_guessed(tmp_path, monkeypatch):
    guessed, _ = read_with_a_fault(tmp_path, monkeypatch, 'text = text.replace("<time>", "<time id=\\"guessed-time-1\\">", 1)', faulty_pages=(1,))
    read, _ = read_with_a_fault(tmp_path, monkeypatch, "pass")
    told = [pdf_reader.METRE_GUESSED in pdf_reader.notice(without_slurs(reading.musicxml), True, []) for reading in (guessed, read)]
    assert told == [True, False]


@pytest.mark.parametrize("fault", [
    'text = text.replace("<duration>", "<duration>0.5", 3)',
    'text = text.replace("<software>homr</software>", "")',
    'print("a library says hello")',
    'print(json.dumps(record)[:20]); sys.exit(1)',
], ids=["broken-duration", "no-software", "stray-line", "cut-off"])
def test_our_reader_reads_the_pdf_when_anything_goes_wrong_on_a_page(tmp_path, monkeypatch, fault):
    reading, asked = read_with_a_fault(tmp_path, monkeypatch, fault)
    assert len(asked) == 1 and reading.musicxml == READING
    assert reading.passes[-1]["outcome"] == "given up"


HOMR_FAILS = 'record.update(outcome="failed", problem="IndexError: index 258 is out of bounds")'


HOMR_FINDS_NO_BARS = 'record["lines"] = [[100.0, 200.0]]; text = "<score-partwise><part-list/></score-partwise>"'


@pytest.mark.parametrize("fault", [HOMR_FAILS, HOMR_FINDS_NO_BARS], ids=["refused", "no-bars"])
def test_a_page_homr_cannot_read_is_read_by_our_reader_alone_and_doubted(tmp_path, monkeypatch, fault):
    reading, asked = read_with_a_fault(tmp_path, monkeypatch, fault)
    assert [len(pdf_reader.open_pdf(data).pages) for data, _ in asked] == [1]
    bars, between = len(page(PICKUP).findall("part/measure")), len(ET.fromstring(READING).findall("part/measure"))
    [part] = ET.fromstring(reading.musicxml).findall("part")
    assert len(part.findall("measure")) == 2 * bars + between
    measures = score_index(reading.musicxml).measures
    doubted = [segment.index for measure in measures if measure.number in problem_spots(reading.musicxml)[0] for segment in measure.segments]
    assert doubted == list(range(bars + 1, bars + between + 1))


def notes_and_numbers(reading) -> list[tuple]:
    [part] = ET.fromstring(reading.musicxml).findall("part")
    found, quarter = [], 0
    for bar in part.findall("measure"):
        quarter = int(bar.findtext("attributes/divisions") or quarter)
        notes = {(staff, Fraction(onset, quarter), Fraction(length, quarter), pitch): count
                 for (staff, onset, length, pitch), count in notes_in_time(bar)[0].items()}
        found.append((bar.get("number"), notes))
    return found


def bars_in(reading) -> int:
    return len(ET.fromstring(reading.musicxml).findall("part[1]/measure"))


BARS_OF_HOMR = len(page(PICKUP).findall("part/measure"))


def test_a_page_with_other_staves_than_homr_found_is_left_out_and_named(tmp_path, monkeypatch):
    quartet = pdf_reader.PdfReading(QUARTET[0], 1, True)
    reading, asked = read_with_a_fault(tmp_path, monkeypatch, HOMR_FAILS, quartet)
    assert [len(pdf_reader.open_pdf(data).pages) for data, *_ in asked] == [1]
    assert reading.skipped == [2] and bars_in(reading) == 2 * BARS_OF_HOMR
    notice = pdf_reader.notice(reading.musicxml, reading.scan, reading.skipped)
    assert "Page 2 could not be read, so that music is missing." in notice


def test_a_page_our_reader_finds_no_staves_on_is_left_out_and_named(tmp_path, monkeypatch):
    found_nothing = {"outcome": "no music", "problems": ["no staff lines found"]}

    def nothing(*args, **kwargs):
        raise pdf_reader.ReadError(pdf_reader.NOTHING_READ, [found_nothing])

    monkeypatch.setattr(pdf_reader, "read_pdf", nothing)
    reading = read_homr.read_pdf(THREE_PAGES, homr_with_a_fault(tmp_path, HOMR_FAILS))
    assert reading.skipped == [2] and bars_in(reading) == 2 * BARS_OF_HOMR
    assert reading.passes[-1] == found_nothing | {"page": 2}


def test_a_page_with_as_many_staves_grouped_otherwise_is_kept_and_doubted(tmp_path, monkeypatch):
    two_instruments = ET.fromstring(QUARTET[0])
    for part in two_instruments.findall("part")[2:]:
        two_instruments.remove(part)
        two_instruments.find("part-list").remove(two_instruments.find(f"part-list/score-part[@id='{part.get('id')}']"))
    ours = pdf_reader.PdfReading(ET.tostring(two_instruments), 1, True)
    reading, asked = read_with_a_fault(tmp_path, monkeypatch, HOMR_FAILS, ours)
    between = len(two_instruments.findall("part[1]/measure"))
    assert len(asked) == 1 and reading.skipped == [] and bars_in(reading) == 2 * BARS_OF_HOMR + between
    marked = {segment.index for measure in score_index(reading.musicxml).measures
              if measure.number in problem_spots(reading.musicxml)[0] for segment in measure.segments}
    assert marked == set(range(BARS_OF_HOMR + 1, BARS_OF_HOMR + between + 1))


def test_the_pickup_our_reader_found_on_page_1_stays_bar_0(tmp_path, monkeypatch):
    with_pickup = ET.fromstring(READING)
    for number, bar in enumerate(with_pickup.findall("part/measure")):
        bar.set("number", str(number))
    first = with_pickup.find("part/measure")
    first.set("implicit", "yes")
    for note in first.findall("note")[1:] + first.findall("backup"):
        first.remove(note)
    ours = pdf_reader.PdfReading(ET.tostring(with_pickup), 1, True)
    reading, _ = read_with_a_fault(tmp_path, monkeypatch, HOMR_FAILS, ours, faulty_pages=(1,))
    assert [measure.name for measure in score_index(reading.musicxml).measures][:3] == ["0", "1", "2"]


HOMR_IS_LATE = 'record["outcome"] = "timeout"'


@pytest.mark.parametrize("fault, final", [(HOMR_FAILS, True), (HOMR_IS_LATE, False), ('record["outcome"] = "crashed"', False), (None, False)],
                         ids=["refused", "late", "crashed", "not-there"])
def test_no_music_found_is_final_only_when_homr_itself_refused_every_page(tmp_path, monkeypatch, fault, final):
    def nothing(*args, **kwargs):
        raise pdf_reader.ReadError(pdf_reader.NOTHING_READ, [], lasting=True)

    monkeypatch.setattr(pdf_reader, "read_pdf", nothing)
    homr = homr_with_a_fault(tmp_path, fault, (1, 2, 3)) if fault else str(tmp_path / "no-homr-here")
    with pytest.raises(pdf_reader.ReadError) as unread:
        read_homr.read_pdf(THREE_PAGES, homr)
    assert unread.value.lasting is final


@pytest.mark.parametrize("fault", [HOMR_FAILS, HOMR_IS_LATE, HOMR_FINDS_NO_BARS], ids=["refused", "late", "no-bars"])
@pytest.mark.parametrize("ours, faulty_pages", [
    (pdf_reader.ScanTooSmall("too small"), (2,)),
    (pdf_reader.ReadError("nothing read", [{"outcome": "no music", "problems": ["staff lines too close"]}]), (2,)),
    (pdf_reader.ReadError("too long", [{"setting": 0, "outcome": "timeout"}, {"setting": 1, "outcome": "crashed"}]), (2,)),
    (pdf_reader.ReadError("nothing read", [{"setting": 0, "outcome": "no music"}, {"setting": 1, "outcome": "timeout"}]), (2,)),
    (pdf_reader.PdfReading(QUARTET[0], 1, True), (1, 2)),
], ids=["too-small", "staves-too-close", "too-slow", "refused-and-the-other-setting-too-slow", "most-pages-have-other-staves"])
def test_pages_homr_read_are_kept_when_our_reader_does_not_read_the_others(tmp_path, monkeypatch, fault, ours, faulty_pages):
    asked = []

    def read(data, *args, **kwargs):
        asked.append(len(pdf_reader.open_pdf(data).pages))
        if isinstance(ours, Exception):
            raise ours
        return ours

    monkeypatch.setattr(pdf_reader, "read_pdf", read)
    reading = read_homr.read_pdf(THREE_PAGES, homr_with_a_fault(tmp_path, fault, faulty_pages))
    assert asked == [1] * len(faulty_pages) and reading.skipped == list(faulty_pages)
    assert bars_in(reading) == (3 - len(faulty_pages)) * BARS_OF_HOMR
    no_time_left = fault == HOMR_IS_LATE or "too long" in str(ours)
    assert pdf_reader.pages_late(reading.passes, reading.skipped) == (list(faulty_pages) if no_time_left else [])


@pytest.mark.parametrize("certainty, doubted", [(LIKELY_RIGHT, False), (CERTAINTY.format("30 0.97 0.99 0.99"), True),
                                                (CERTAINTY.format("0 0.5 0.5 0.5"), True), (None, True),
                                                (CERTAINTY.format("0 0.97 0.99 0.85"), True), (CERTAINTY.format("0 0.97 0.99 0.95"), False)],
                         ids=["sure", "lengths-do-not-fit", "symbols-unsure", "no-certainty", "an-accidental-unsure", "accidentals-sure"])
def test_a_bar_is_doubted_by_what_homr_was_sure_of(certainty, doubted):
    musicxml = joined_pages([page(PICKUP, certainty)])
    bars = [measure.number for measure in score_index(musicxml).measures]
    assert problem_spots(musicxml)[0] == (bars if doubted else [])


@pytest.mark.parametrize("pages, doubted", [([PICKUP, PICKUP, QUARTET[0]], range(35, 86)), ([PICKUP, QUARTET[0]], range(1, 69)),
                                            ([QUARTET[0], PICKUP], range(1, 69))], ids=["odd-page-out", "piano-first", "quartet-first"])
def test_every_bar_of_a_page_without_the_usual_staves_is_doubted(pages, doubted):
    musicxml = joined_pages([page(read) for read in pages])
    marked = {segment.index for measure in score_index(musicxml).measures if measure.number in problem_spots(musicxml)[0]
              for segment in measure.segments}
    assert marked == set(doubted)


@pytest.mark.parametrize("height, drawn", [(842, True), (2000, False)], ids=["a4", "strip"])
def test_a_very_tall_page_is_refused_before_it_is_drawn(tmp_path, height, drawn):
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(595, height))
    pdf.save(tmp_path / "score.pdf")
    command = [sys.executable, str(read_homr.RENDER_PAGES), str(tmp_path / "score.pdf"), str(tmp_path),
               str(read_homr.PAGE_WIDTH), str(pdf_reader.MOST_DRAWN_PIXELS)]
    assert (subprocess.run(command).returncode == 0) is drawn
    assert (tmp_path / "page-1.png").exists() is drawn


@with_homr
@with_audiveris
def test_the_title_page_and_index_before_a_sonata_do_not_spoil_its_reading():
    reading = read_homr.read_pdf((DATA / "mozart-sonatas-peters-title-pages-scan.pdf").read_bytes(), HOMR, AUDIVERIS)
    assert reading.skipped == [1, 2, 3]
    [part] = ET.fromstring(reading.musicxml).findall("part")
    assert [key.findtext("fifths") for key in part.iter("key")] == ["-1"] and len(part.findall("measure")) == 25


@with_homr
@with_audiveris
def test_a_song_after_a_worksheet_is_read_in_its_own_key():
    scan = DATA / "users/worksheet-then-song-two-kinds-of-pages.pdf"
    if not scan.exists():
        pytest.skip("users' files are kept out of the repository")
    reading = read_homr.read_pdf(scan.read_bytes(), HOMR, AUDIVERIS)
    parts = ET.fromstring(reading.musicxml).findall("part")
    assert reading.skipped == [1] and [len(part.findall("measure")) for part in parts] == [10, 10]
    assert {key.findtext("fifths") for part in parts for key in part.iter("key")} == {"0"}


@with_homr
def test_homr_reads_a_real_scan():
    reading = read_homr.read_pdf(SCAN.read_bytes(), HOMR, "/audiveris/is/not/here")
    assert reading.scan and reading.skipped == []
    assert [(record["reader"], record["outcome"]) for record in reading.passes] == [("homr", "done")] * reading.pages
    assert len(ET.fromstring(reading.musicxml).find("part").findall("measure")) > 10


@with_homr
def test_a_time_signature_homr_carries_onto_the_next_page_is_not_stated_again():
    scan = DATA / "users/piano-six-flats-scan.pdf"
    if not scan.exists():
        pytest.skip("users' files are kept out of the repository")
    reading = read_homr.read_pdf(pdf_reader.only_pages(scan.read_bytes(), [1, 2]), HOMR, "/audiveris/is/not/here")
    assert reading.pages == 2 and len(list(ET.fromstring(reading.musicxml).iter("time"))) == 1


@with_homr
def test_homr_fills_the_bars_of_a_real_scan_and_doubts_only_some_of_them():
    musicxml = read_homr.read_pdf(SCAN.read_bytes(), HOMR, "/audiveris/is/not/here").musicxml
    measures = score_index(musicxml).measures
    inside = measures[1:-1]
    assert sum(measure.length == measure.full_length for measure in inside) >= 0.9 * len(inside)
    assert 0 < len(problem_spots(musicxml)[0]) < len(measures)


SOLVE = """
import sys, json
sys.path.append({engine!r})
import numpy as np, homr_lengths as solver
from homr.transformer.vocabulary import EncodedSymbol
def note(token, beam="_"):
    symbol = EncodedSymbol(token, "C4", "_", "_", beam, "upper")
    symbol.chances = [np.zeros(len(solver.default_config.rhythm_vocab))]
    symbol.chances[0][solver.TOKENS[token]] = 20
    return [symbol]
solver.MOST_FOR_A_BAR = {most_ways}
bars = [chord for notes in [{opening}] * bool({opening}) + [{notes}] * {count} for chord in (*[note(*one) for one in notes], [EncodedSymbol("barline")])]
sign = [[EncodedSymbol({sign!r})]] if {sign!r} else []
before = {before!r} and solver.Carried(EncodedSymbol({before!r}), False)
chords, carried = solver.in_the_metre(sign + bars, before)
solver.trust_the_upbeats_all_parts_share([chords])
metre = carried.sign and solver.printed_metre(carried.sign)
symbols = [symbol for chord in chords for symbol in chord]
print(json.dumps(dict(metre=metre and metre / solver.WHOLE, guessed=[s.rhythm for chord in chords for s in chord if getattr(s, "guessed", False)], signs=[s.rhythm for s in symbols if s.rhythm.startswith("time")],
                      lengths=[s.rhythm for s in symbols if solver.is_timed(s)],
                      costs=[float(getattr(s, "cost_of_the_bar", 0)) for s in symbols if solver.is_timed(s)])))
"""


def solved(sign=None, before=None, most_ways=20, notes=(("note_4",),) * 3, opening=(), count=6) -> dict:
    script = SOLVE.format(engine=str(read_homr.READ_IMAGES.parent), sign=sign, before=before, most_ways=most_ways, notes=notes, opening=opening, count=count)
    return json.loads(subprocess.run([HOMR, "-c", script], capture_output=True, check=True).stdout)


@with_homr
@pytest.mark.parametrize("sign, before, count, metre, signs, guessed", [
    (None, "timeSignature2/4", 6, 0.5, [], []), ("timeSignature2/4", "timeSignature3/4", 6, 0.5, ["timeSignature2/4"], []),
    ("timeSignature3/4", "timeSignature2/4", 6, 0.75, ["timeSignature3/4"], []),
    ("timeSignature/4", "timeSignature2/4", 6, 0.75, ["timeSignature3/4"], ["timeSignature3/4"]), (None, None, 6, 0.75, ["timeSignature3/4"], ["timeSignature3/4"]),
    ("timeSignature/4", "timeSignature2/4", 2, 0.75, ["timeSignature3/4"], ["timeSignature3/4"]), (None, None, 3, None, [], []),
], ids=["carried-on", "printed", "printed-anew", "printed-without-beats", "nothing-printed",
        "printed-without-beats-over-two-bars", "nothing-printed-over-three-bars"])
def test_bars_are_solved_and_doubted_in_the_metre_the_score_shows(sign, before, count, metre, signs, guessed):
    read = solved(sign, before, count=count)
    assert (read["metre"], read["signs"], read["guessed"]) == (metre, signs, guessed)
    assert all((cost == 0) == (metre in (0.75, None)) for cost in read["costs"])


def beamed(*tokens: str) -> list[tuple[str, str]]:
    return [(token, "beamStart" if place == 0 else "beamStop" if place == len(tokens) - 1 else "beamContinue")
            for place, token in enumerate(tokens)]


@with_homr
@pytest.mark.parametrize("notes, sign", [
    (beamed(*["note_8"] * 3) * 2, "timeSignature6/8"), (beamed(*["note_8"] * 2) * 3, "timeSignature3/4"),
    (beamed(*["note_8"] * 6), "timeSignature3/4"), (beamed(*["note_12"] * 3) * 3, "timeSignature3/4"),
], ids=["threes", "twos", "one-beam", "triplets"])
def test_a_guessed_time_signature_counts_eighths_when_the_beams_hold_three_of_them(notes, sign):
    assert solved(notes=notes)["signs"] == [sign]


SOLVE_PAGES = """
import sys, json
sys.path.append({engine!r})
import numpy as np, homr_lengths as solver
from homr.transformer.vocabulary import EncodedSymbol
def symbol(token, beam, position):
    made = EncodedSymbol(token, "C4", "_", "_", beam, position)
    made.chances = [np.zeros(len(solver.default_config.rhythm_vocab))]
    made.chances[0][solver.TOKENS[token]] = 20
    return made
before = {before!r} and solver.Carried(EncodedSymbol({before!r}), False)
carried, read = dict(), [[] for part in {pages}[0]]
for page in {pages}:
    parts = []
    for number, items in enumerate(page):
        chords = []
        for item in items:
            if isinstance(item, str):
                chords.append([EncodedSymbol(item)])
            else:
                line, bar = item
                chords += [[symbol(*one) for one in chord] for chord in bar] + [[EncodedSymbol(line)]]
        written, carried[number] = solver.in_the_metre(chords, carried.get(number, before))
        parts.append(written)
    solver.trust_the_upbeats_all_parts_share(parts)
    for number, written in enumerate(parts):
        for bar in solver.in_bars(written):
            timed = [s for chord in bar for s in chord if solver.is_timed(s)]
            if timed:
                read[number].append(dict(lengths=[s.rhythm for s in timed], cost=float(max(getattr(s, "cost_of_the_bar", 0) for s in timed))))
print(json.dumps(read))
"""


def parts_read(pages: list, before: str | None = None) -> list[list[dict]]:
    script = SOLVE_PAGES.format(engine=str(read_homr.READ_IMAGES.parent), pages=pages, before=before)
    return json.loads(subprocess.run([HOMR, "-c", script], capture_output=True, check=True).stdout)


def bars_read(pages: list, before: str | None = None) -> list[dict]:
    return parts_read([[page] for page in pages], before)[0]


def voice(*tokens: str, position: str = "upper", beam: bool = True) -> list[list[tuple[str, str, str]]]:
    marks = [mark for _, mark in beamed(*tokens)] if beam and len(tokens) > 1 else ["_"] * len(tokens)
    return [[(token, mark, position)] for token, mark in zip(tokens, marks)]


def together(upper: list, lower: list) -> list:
    return [upper[0] + lower[0], *upper[1:], *lower[1:]]


def doubted(bar: dict) -> bool:
    return read_homr.chance_of_a_right_bar(page(PICKUP, CERTAINTY.format(f"{bar['cost']} 1 1 1")).findall("part/measure")[:1]) < read_homr.RIGHT_BARS["limit"]


EIGHTHS = ("barline", voice("note_8", "note_8", "note_8") + voice("note_8", "note_8", "note_8"))
FIVE_EIGHTHS = voice("note_8", "note_8") + voice("note_8", "note_8", "note_8", beam=False)
TWO_EIGHTHS = voice("note_8", "note_8")


@with_homr
@pytest.mark.parametrize("sign, before, compound", [
    ("timeSignature6/8", None, True), (None, "timeSignature6/8", True), ("timeSignature3/4", None, False), (None, "timeSignature3/4", False),
], ids=["compound", "compound-carried", "simple", "simple-carried"])
def test_two_notes_in_the_time_of_three_are_read_only_in_a_compound_metre(sign, before, compound):
    bar = ("barline", together(voice("note_8", "note_8"), voice("note_4.", position="lower"))
           + together(voice("note_8", "note_8", "note_8"), voice("note_4.", position="lower")))
    read = bars_read([[*([sign] if sign else []), EIGHTHS, bar, EIGHTHS]], before)
    assert read[1]["lengths"] == (["note_8.", "note_4.", "note_8."] if compound else ["note_8", "note_4.", "note_8"]) + ["note_8", "note_4.", "note_8", "note_8"]


@with_homr
def test_two_quarters_in_the_time_of_three_are_read_in_six_four():
    bar = ("barline", together(voice("note_4", "note_4"), voice("note_2.", position="lower")) + together([[("note_2.", "_", "upper")]], voice("note_2.", position="lower")))
    read = bars_read([["timeSignature6/4", ("barline", voice("note_2.", "note_2.", beam=False)), bar]])
    assert read[1]["lengths"] == ["note_4.", "note_2.", "note_4.", "note_2.", "note_2."]


@with_homr
@pytest.mark.parametrize("sign, group, compound", [
    ("timeSignature3/8", voice("note_8", "note_8", "note_8"), True),
    ("timeSignature3/8", voice("note_12", "note_12", "note_12") + voice("note_8"), False),
    ("timeSignature3/4", voice("note_6", "note_6", "note_6") + voice("note_4"), False),
], ids=["three-straight-eighths", "eighth-triplets-in-three-eight", "quarter-triplets-in-three-four"])
def test_only_a_straight_group_of_three_shows_compound_time(sign, group, compound):
    unit = "note_8" if sign.endswith("/8") else "note_4"
    upper, lower = voice(unit, unit), voice(f"{unit}.", position="lower") if unit == "note_8" else voice("note_2.", position="lower")
    read = bars_read([[sign, ("barline", group), ("barline", together(upper, lower))]])
    assert read[1]["lengths"][0] == (f"{unit}." if compound else unit)


@with_homr
@pytest.mark.parametrize("pages", [
    [["timeSignature3/8", ("barline", voice("note_8", "note_8", "note_8")), ("doublebarline", voice("note_8", "note_8", "note_8")), "timeSignature6/8", "PICKUP", EIGHTHS]],
    [["timeSignature6/8", EIGHTHS, ("doublebarline", EIGHTHS[1])], ["PICKUP", EIGHTHS]],
], ids=["at-a-change-of-time", "over-a-page-turn"])
@pytest.mark.parametrize("pickup, doubt", [(TWO_EIGHTHS, False), (FIVE_EIGHTHS, True)], ids=["two-eighths", "five-eighths"])
def test_a_short_bar_after_a_double_bar_line_is_kept_as_printed(pages, pickup, doubt):
    pages = [[("barline", pickup) if item == "PICKUP" else item for item in items] for items in pages]
    read = bars_read(pages)
    kept = next(bar for bar in read if len(bar["lengths"]) == len(pickup))
    assert kept["lengths"] == ["note_8"] * len(pickup) and doubted(kept) == doubt


@with_homr
@pytest.mark.parametrize("pages", [
    [["timeSignature6/8", ("barline", FIVE_EIGHTHS), EIGHTHS]],
    [["timeSignature6/8", EIGHTHS, ("barline", FIVE_EIGHTHS), EIGHTHS]],
    [["timeSignature3/8", ("barline", TWO_EIGHTHS), ("barline", voice("note_8", "note_8", "note_8"))]],
], ids=["five-eighths-opening", "five-eighths-inside-a-section", "two-eighths-opening-three-eight"])
def test_a_short_bar_that_could_be_a_pickup_or_a_filled_bar_is_kept_as_printed_and_doubted(pages):
    short = min(len(bar[1]) for page in pages for bar in page if isinstance(bar, tuple))
    kept = next(bar for bar in bars_read(pages) if len(bar["lengths"]) == short)
    assert kept["lengths"] == ["note_8"] * short and doubted(kept)


@with_homr
def test_a_bar_without_any_way_to_fill_it_stays_as_read_and_is_doubted():
    read = solved("timeSignature3/4", most_ways=0)
    assert read["lengths"] == ["note_4"] * 18
    chance = read_homr.chance_of_a_right_bar(page(PICKUP, CERTAINTY.format(f"{read['costs'][0]} 1 1 1")).findall("part/measure")[:1])
    assert chance < read_homr.RIGHT_BARS["limit"]


def two_on_one_sheet(scan: Path) -> bytes:
    import pypdfium2
    from PIL import Image

    [page] = pypdfium2.PdfDocument(scan.read_bytes())
    picture = page.render(scale=1800 / page.get_width()).to_pil().convert("L")
    sheet, out = Image.new("L", (2 * picture.width, picture.height)), io.BytesIO()
    for place in (0, picture.width):
        sheet.paste(picture, (place, 0))
    sheet.save(out, "PDF", resolution=200)
    return out.getvalue()


def one_pdf_of(*pdfs: bytes) -> bytes:
    joined, out = pikepdf.new(), io.BytesIO()
    for pdf in pdfs:
        joined.pages.extend(pikepdf.open(io.BytesIO(pdf)).pages)
    joined.save(out)
    return out.getvalue()


@with_homr
@with_audiveris
def test_a_page_neither_reader_can_read_is_named_and_the_others_are_kept():
    scan = one_pdf_of(SCAN.read_bytes(), (PAGES / "bach-bwv269-1-bars-left-edge-cut.pdf").read_bytes())
    reading = read_homr.read_pdf(scan, HOMR, AUDIVERIS)
    assert [record["outcome"] for record in reading.passes if record.get("reader") == "homr"] == ["done", "failed"]
    assert reading.skipped == [2] and "Page 2 could not be read, so that music is missing." in pdf_reader.notice(reading.musicxml, True, reading.skipped)
    assert notes_and_numbers(reading) == notes_and_numbers(read_homr.read_pdf(SCAN.read_bytes(), HOMR, AUDIVERIS))


@with_homr
@with_audiveris
def test_only_the_page_homr_refuses_goes_to_our_reader():
    reading = read_homr.read_pdf(one_pdf_of(SCAN.read_bytes(), two_on_one_sheet(SCAN), SCAN.read_bytes()), HOMR, AUDIVERIS)
    by_homr = [record for record in reading.passes if record.get("reader") == "homr"]
    assert [record["outcome"] for record in by_homr] == ["done", "failed", "done"]
    assert {record["page"] for record in reading.passes if record not in by_homr} == {2}
    measures, marked = score_index(reading.musicxml).measures, problem_spots(reading.musicxml)[0]
    alone = len(score_index(read_homr.read_pdf(SCAN.read_bytes(), HOMR, "/audiveris/is/not/here").musicxml).measures)
    assert len(measures) > 2 * alone
    assert all(measure.number in marked for measure in measures[alone:-alone])
    assert not all(measure.number in marked for measure in measures[-alone:])


def without_its_left_edge(scan: Path, share: float) -> bytes:
    pdf, out = pikepdf.open(scan), io.BytesIO()
    for page in pdf.pages:
        left, bottom, right, top = (float(edge) for edge in page.cropbox)
        page.CropBox = pikepdf.Array([left + share * (right - left), bottom, right, top])
    pdf.save(out)
    return out.getvalue()


@with_homr
def test_piano_staves_stay_together_without_the_line_at_their_left_edge():
    cut = without_its_left_edge(DATA / "chopin-op67-joseffy-80dpi-scan.pdf", 0.0915)
    reading = read_homr.read_pdf(cut, HOMR, "/audiveris/is/not/here")
    parts = ET.fromstring(reading.musicxml).findall("part")
    assert [part.findtext("measure/attributes/staves") for part in parts] == ["2"]


@with_homr
@pytest.mark.parametrize("scan, cut", [(PAGES / "mendelssohn-op44-3-iii-p1-left-edge-cut.pdf", 0),
                                       (PAGES / "mendelssohn-op44-3-iii-p2-tilted-close-up.pdf", 0),
                                       (PAGES / "ravel-jeux-deau-p4-left-edge-cut.pdf", 0), (SCAN, 0.0935)],
                         ids=["quartet-read-staff-after-staff", "quartet-systems-cut-in-two", "piano-with-few-bar-lines",
                              "two-piano-systems-read-as-one"])
def test_a_page_whose_staves_are_grouped_wrongly_is_not_a_reading(scan, cut):
    with pytest.raises(read_homr.HomrFailed, match="GroupingNotKnown"):
        read_homr._read_scan(without_its_left_edge(scan, cut), HOMR, [])


@with_homr
def test_homr_goes_on_after_a_page_it_cannot_read(tmp_path):
    for page in (1, 2):
        (tmp_path / f"page-{page}.png").write_bytes(b"not a picture")
    images = {page: tmp_path / f"page-{page}.png" for page in (1, 2)}
    env = {"PATH": os.defpath, "HOME": str(tmp_path)}
    read = read_homr._read_images(HOMR, images, env, time.monotonic() + 120)
    assert [record["outcome"] for record in read] == ["crashed", "crashed"]


GOES_WRONG = """#!{homr}
import os, runpy, sys, time
from pathlib import Path
import homr.main
import homr.staff_parsing
sys.argv = sys.argv[2:]
search_page, read_staff = homr.main.detect_staffs_in_image, homr.staff_parsing.parse_staff_image
def end_once_another_page_is_read(folder):
    while not list(folder.glob("*.musicxml")):
        time.sleep(0.1)
    time.sleep(2)
    os._exit(9)
{fault}
runpy.run_path(sys.argv[0], run_name="__main__")
"""
ENDS_IN_THE_SEARCH_OF_PAGE_2 = """
def search(image, config):
    return end_once_another_page_is_read(Path(image).parent) if image.endswith("page-2.png") else search_page(image, config)
homr.main.detect_staffs_in_image = search
"""
ENDS_IN_A_STAFF_OF_PAGE_1 = """
def read_a_staff(debug, number, *staff):
    if number == 0 and debug.base_filename.endswith("page-1"):
        end_once_another_page_is_read(Path(debug.base_filename).parent)
    return read_staff(debug, number, *staff)
homr.staff_parsing.parse_staff_image = read_a_staff
"""
PAGE_1_IS_READ_LAST = """
def read_a_staff(debug, number, *staff):
    while debug.base_filename.endswith("page-1") and not number and not list(Path(debug.base_filename).parent.glob("*.musicxml")):
        time.sleep(0.1)
    return read_staff(debug, number, *staff)
homr.staff_parsing.parse_staff_image = read_a_staff
"""
FIRST_STAFF_FAILS_AND_THE_OTHERS_NEVER_END = """
def read_a_staff(debug, number, *staff):
    if number == 0:
        raise ValueError("a staff that cannot be read")
    time.sleep(3600)
homr.staff_parsing.parse_staff_image = read_a_staff
"""
IS_STOPPED_ONCE_TWO_PAGES_ARE_READ = """
import signal, threading
def stop_once_two_pages_are_read(folder):
    while len(list(folder.glob("*.musicxml"))) < 2:
        time.sleep(0.1)
    (folder / "stopped").touch()
    os.kill(os.getpid(), signal.SIGKILL)
if not (Path(sys.argv[2]).parent / "stopped").exists():
    threading.Thread(target=stop_once_two_pages_are_read, args=(Path(sys.argv[2]).parent,), daemon=True).start()
"""
WRITES_DOWN_ITS_HIGHEST_MEMORY = """
leave = os._exit
def write_the_memory_and_leave(code):
    Path(__file__).with_name("kilobytes").write_text(Path("/proc/self/status").read_text().split("VmHWM:")[1].split()[0])
    leave(code)
os._exit = write_the_memory_and_leave
"""
A_STAFF_OF_PAGE_2_NEVER_ENDS = """
def read_a_staff(debug, number, *staff):
    if number == 0 and debug.base_filename.endswith("page-2"):
        time.sleep(3600)
    return read_staff(debug, number, *staff)
homr.staff_parsing.parse_staff_image = read_a_staff
"""


def homr_that_goes_wrong(tmp_path, fault) -> Path:
    program = tmp_path / "homr"
    program.write_text(GOES_WRONG.format(homr=HOMR, fault=fault))
    program.chmod(0o755)
    return program


def pages_read_when(tmp_path, scan, pages, fault, seconds) -> list[dict]:
    (tmp_path / "score.pdf").write_bytes(pdf_reader.only_pages((DATA / scan).read_bytes(), pages))
    program = homr_that_goes_wrong(tmp_path, fault)
    subprocess.run([HOMR, "-I", str(read_homr.RENDER_PAGES), str(tmp_path / "score.pdf"), str(tmp_path), str(read_homr.PAGE_WIDTH),
                    str(pdf_reader.MOST_DRAWN_PIXELS), str(read_homr.TOO_TALL)], check=True)
    images = {page: tmp_path / f"page-{page}.png" for page in range(1, len(pages) + 1)}
    return read_homr._read_images(str(program), images, {"PATH": os.defpath, "HOME": str(tmp_path)}, time.monotonic() + seconds)


@with_homr
@pytest.mark.parametrize("fault, outcomes", [(ENDS_IN_A_STAFF_OF_PAGE_1, ["crashed", "done"]), (ENDS_IN_THE_SEARCH_OF_PAGE_2, ["done", "crashed"])],
                         ids=["page-1", "page-2"])
def test_a_page_that_is_read_is_kept_whatever_another_page_does(tmp_path, fault, outcomes):
    read = pages_read_when(tmp_path, "chopin-op67-joseffy-two-mazurkas-scan.pdf", [1, 2], fault, 120)
    assert [record["outcome"] for record in read] == outcomes
    assert [record.get("reader_exits") for record in read] == [[9, 9] if outcome == "crashed" else None for outcome in outcomes]


@with_homr
def test_the_pages_left_by_a_reader_that_was_stopped_are_read_as_if_it_had_not_been(tmp_path):
    readings = []
    for name, fault in (("stopped", IS_STOPPED_ONCE_TWO_PAGES_ARE_READ), ("not-stopped", "")):
        folder = tmp_path / name
        folder.mkdir()
        records = pages_read_when(folder, "mozart-k545-1-scan.pdf", [1, 2, 3, 4], fault, 270)
        pages = [ET.parse(folder / f"page-{page}.musicxml").getroot() for page in (1, 2, 3, 4)]
        readings.append(([(record["outcome"], record.get("metre")) for record in records],
                         [[notes_in_time(bar)[0] for bar in page.iter("measure")] for page in pages],
                         [[(sign.get("id"), sign.findtext("beats")) for sign in page.iter("time")] for page in pages]))
        exits = [record.get("reader_exits") for record in records]
        assert exits == ([None, None, [-9], [-9]] if fault else [None] * 4)
    assert readings[0] == readings[1]


@with_homr
def test_the_scan_reader_gives_back_the_memory_it_has_finished_with(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    scan = pdf_reader.only_pages((DATA / "mozart-k545-1-scan.pdf").read_bytes(), [1, 2])
    read_homr._read_scan(scan, str(homr_that_goes_wrong(tmp_path, WRITES_DOWN_ITS_HIGHEST_MEMORY)), [])
    assert int((tmp_path / "kilobytes").read_text()) < 1_500_000


@with_homr
def test_a_page_read_before_the_page_it_follows_still_gets_its_time_signature(tmp_path):
    read = pages_read_when(tmp_path, "mozart-k545-1-scan.pdf", [1, 2], PAGE_1_IS_READ_LAST, 200)
    assert [(record["outcome"], record.get("metre")) for record in read] == [("done", None), ("done", None)]
    [time_sign] = ET.parse(tmp_path / "page-2.musicxml").iter("time")
    assert time_sign.get("id").startswith(CARRIED_TIME) and time_sign.findtext("beats") == "4"


@with_homr
def test_a_page_with_a_staff_that_fails_does_not_wait_for_its_other_staves(tmp_path):
    started = time.monotonic()
    [read] = pages_read_when(tmp_path, SCAN.name, [1], FIRST_STAFF_FAILS_AND_THE_OTHERS_NEVER_END, 90)
    assert "a staff that cannot be read" in read["problem"] and time.monotonic() - started < 90


@with_homr
@with_audiveris
def test_a_page_the_scan_reader_had_no_time_for_is_read_by_our_reader_in_its_place(tmp_path, monkeypatch):
    scan = (DATA / "mozart-k545-1-scan.pdf").read_bytes()
    monkeypatch.setattr(read_homr, "SECONDS_WITHOUT_A_PAGE", 60)
    late = read_homr.read_pdf(pdf_reader.only_pages(scan, [1, 2, 3]), str(homr_that_goes_wrong(tmp_path, A_STAFF_OF_PAGE_2_NEVER_ENDS)), AUDIVERIS)
    assert late.skipped == [] and {record["page"] for record in late.passes if "setting" in record} == {2}
    numbers, notes = zip(*notes_and_numbers(late))
    assert numbers == tuple(str(number) for number in range(1, 57))
    without_page_2 = read_homr.read_pdf(pdf_reader.only_pages(scan, [1, 3]), HOMR, AUDIVERIS)
    assert notes[:19] + notes[37:] == tuple(found for _, found in notes_and_numbers(without_page_2))
    assert set(range(20, 38)) <= set(problem_spots(late.musicxml)[0])


@with_homr
@with_audiveris
def test_a_page_both_readers_had_no_time_for_is_named_and_the_others_are_kept(tmp_path, monkeypatch):
    scan = (DATA / "chopin-op67-joseffy-two-mazurkas-scan.pdf").read_bytes()
    monkeypatch.setattr(read_homr, "SECONDS_WITHOUT_A_PAGE", 60)
    monkeypatch.setattr(pdf_reader, "TIMEOUT", 62)
    late = read_homr.read_pdf(scan, str(homr_that_goes_wrong(tmp_path, A_STAFF_OF_PAGE_2_NEVER_ENDS)), AUDIVERIS)
    assert late.skipped == [2] and pdf_reader.pages_late(late.passes, late.skipped) == [2]
    assert "I had no time left for page 2" in pdf_reader.notice(late.musicxml, late.scan, late.skipped, late=[2])
    alone = read_homr.read_pdf(pdf_reader.only_pages(scan, [1]), HOMR, AUDIVERIS)
    assert notes_and_numbers(late) == notes_and_numbers(alone)


@with_homr
def test_the_rewritten_decoder_reads_a_staff_as_the_original_does():
    check = Path(app.__file__).with_name("check_homr_decoder.py")
    subprocess.run([HOMR, "-I", str(check), str(DATA / "chopin-op67-one-staff.png")], check=True)


@with_audiveris
def test_our_reader_reads_a_scan_that_homr_cannot():
    reading = read_homr.read_pdf(SCAN.read_bytes(), "/homr/is/not/here", AUDIVERIS)
    assert reading.passes[0]["outcome"] == "given up" and len(reading.passes) > 1
    assert "<software>Audiveris" in reading.musicxml.decode()


def test_the_server_gives_scans_to_homr_and_other_pdfs_to_our_reader(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "HOMR_READS_SCANS", True)
    used = []
    for name, reader in (("homr", app.read_homr), ("ours", app.pdf_reader)):
        monkeypatch.setattr(reader, "read_pdf", lambda data, name=name: used.append(name) or pdf_reader.PdfReading(READING, 1, name == "homr"))

    async def send(pdf):
        async def download(url):
            return pdf.read_bytes()

        monkeypatch.setattr(app, "download", download)
        async with Client(app.mcp) as client:
            return await client.call_tool("read_pdf", {"pdf_file": {"download_url": "https://example.com/score.pdf", "file_id": "file-1"}})

    for pdf in (SCAN, TYPESET, SCAN, TYPESET):
        anyio.run(send, pdf)
    assert used == ["homr", "ours"]
    for pdf, version in ((SCAN, read_homr.READER), (TYPESET, pdf_reader.READER)):
        assert app.store.get(f"scores/pdf-card-{version}-{hashlib.sha256(pdf.read_bytes()).hexdigest()}.json")


def test_the_card_the_warning_and_a_correction_shade_only_the_bars_homr_leaves_in_doubt(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "HOMR_READS_SCANS", True)
    piano = page(PICKUP)
    doubtful = piano.findall("part/measure")[:20]
    for measure in doubtful:
        measure.remove(measure[-1])
    musicxml = joined_pages([piano])
    monkeypatch.setattr(app.read_homr, "read_pdf", lambda data: pdf_reader.PdfReading(musicxml, 1, True))

    async def read():
        await app.read_pdf_data(SCAN.read_bytes(), "other", None, "read_pdf")
        card = json.loads(app.store.get(app.card_of(hashlib.sha256(SCAN.read_bytes()).hexdigest(), homr=True)))
        score = app.store.get(f"scores/{card['score_id']}")
        bar = correct.bars_from_musicxml(score, 5)
        changed = re.sub(r"\b([A-G])(#|b)?(\d)\b", lambda note: f"{note[1]}{note[2] or ''}{int(note[3]) + 1}", bar, count=1)
        async with Client(app.mcp) as client:
            corrected = await client.call_tool("correct_bars", {"score_id": card["score_id"], "replacement_bars": changed})
        return (card, await app.shaded_bars(card["score_id"]), await app.shaded_bars(corrected.structured_content["score_id"]),
                app.jobs.doubtful_reading(score, score_index(score), len(card["shaded_bars"])))

    card, shaded, after_the_correction, warning = anyio.run(read)
    assert len(shaded) == len(doubtful) and len(card["shaded_bars"]) == len(doubtful)
    assert after_the_correction == [bar for bar in shaded if bar != 5]
    assert "may be misread: the reader was not sure" in card["notice"] and "add up" not in card["notice"]
    assert f"{len(doubtful)} of its" in warning and "because they may be misread." in warning


def test_a_chosen_scan_homr_has_read_is_named_by_its_score(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "HOMR_READS_SCANS", True)
    scan = SCAN.read_bytes()
    app.store.put("scores/CARD.pdf", scan)
    app.store.put(app.card_of(hashlib.sha256(scan).hexdigest(), homr=True), json.dumps({"score_id": "READBYHOMR"}).encode())

    async def analyse():
        async with Client(app.mcp) as client:
            return await client.call_tool("draft_analysis", {"score_id": "CARD"})

    assert "READBYHOMR" in anyio.run(analyse).content[0].text


@pytest.mark.parametrize("scan", [True, False])
def test_a_scan_of_any_length_goes_to_the_scan_reader_and_a_typeset_pdf_does_not(monkeypatch, scan):
    monkeypatch.setattr(app, "HOMR_READS_SCANS", True)
    monkeypatch.setattr(app.pdf_reader, "is_scan", lambda pdf: scan)
    assert app.for_homr(pages_of_paper(20)) is scan


def test_our_reader_gets_the_time_homr_leaves_when_homr_never_answers(tmp_path, monkeypatch):
    clock, given = [0.0], []

    def never_answers(command, timeout, **_):
        clock[0] += timeout
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(read_homr.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(read_homr.subprocess, "run", never_answers)
    monkeypatch.setattr(pdf_reader, "read_pdf",
                        lambda *args, seconds: given.append(seconds) or pdf_reader.PdfReading(READING, 1, True))
    read_homr.read_pdf(pages_of_paper(1))
    assert given == [pdf_reader.TIMEOUT - read_homr.SECONDS_WITHOUT_A_PAGE]


SLOW_PAGE, PAGE_THAT_NEVER_ENDS = "import time; time.sleep(1)", "import time; time.sleep(60)"
STOPS_ONCE_AND_THEN_NEVER_ENDS = """
        import os, time
        if not Path(image).with_name("stopped").exists():
            time.sleep(4)
            Path(image).with_name("stopped").touch()
            os._exit(9)
        time.sleep(60)
"""


def test_the_scan_reader_goes_on_as_long_as_pages_keep_coming(tmp_path, monkeypatch):
    monkeypatch.setattr(read_homr, "SECONDS_WITHOUT_A_PAGE", 2.5)
    reading, asked = read_with_a_fault(tmp_path, monkeypatch, SLOW_PAGE, faulty_pages=(1, 2, 3))
    assert [record["outcome"] for record in reading.passes] == ["done"] * 3 and asked == [] and reading.skipped == []


@pytest.mark.parametrize("fault, exits", [(PAGE_THAT_NEVER_ENDS, {}), (STOPS_ONCE_AND_THEN_NEVER_ENDS, {"reader_exits": [9]})], ids=["hangs", "stops-then-hangs"])
def test_a_page_that_never_ends_stops_the_scan_reader_and_pages_read_before_do_not_count_again(tmp_path, monkeypatch, fault, exits):
    monkeypatch.setattr(read_homr, "SECONDS_WITHOUT_A_PAGE", 6)
    started = time.monotonic()
    records = read_homr._read_images(homr_with_a_fault(tmp_path, fault), {page: tmp_path / f"page-{page}.png" for page in (1, 2, 3)}, {}, started + 60)
    assert 6 < time.monotonic() - started < 9.5
    assert [record["outcome"] for record in records] == ["done", "timeout", "timeout"]
    assert [{name: record[name] for name in record if name == "reader_exits"} for record in records] == [{}, exits, exits]


@pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_scan_reader_that_says_something_else_and_never_ends_is_stopped(tmp_path, monkeypatch):
    started = time.monotonic()
    _, asked = read_with_a_fault(tmp_path, monkeypatch, f"print('something else', flush=True); {PAGE_THAT_NEVER_ENDS}")
    assert time.monotonic() - started < 30 and len(asked) == 1


TELLS_A_PAGE_AND_IS_STOPPED_IN_THE_NEXT = """#!/bin/sh
echo '{"image": "'$4'", "outcome": "done"}'
printf '{"image": "'$5'", "outc'
kill -9 $$
"""
TELLS_A_PAGE_AND_LEAVES_A_PROGRAM_BEHIND = """#!/bin/sh
echo '{"image": "'$4'", "outcome": "done"}'
sleep 30 &
sleep 30
"""


@pytest.mark.parametrize("program, second_page", [(TELLS_A_PAGE_AND_IS_STOPPED_IN_THE_NEXT, "crashed"), (TELLS_A_PAGE_AND_LEAVES_A_PROGRAM_BEHIND, "timeout")])
def test_a_page_told_before_the_scan_reader_is_stopped_is_kept(tmp_path, monkeypatch, program, second_page):
    monkeypatch.setattr(read_homr, "SECONDS_WITHOUT_A_PAGE", 1)
    reader = tmp_path / "reader"
    reader.write_text(program)
    reader.chmod(0o755)
    started = time.monotonic()
    records = read_homr._read_images(str(reader), {1: tmp_path / "page-1.png", 2: tmp_path / "page-2.png"}, {"PATH": os.defpath}, started + 60)
    assert time.monotonic() - started < 10
    assert [record["outcome"] for record in records] == ["done", second_page]


def test_the_scan_reader_ends_with_the_whole_reading_though_pages_keep_coming(tmp_path, monkeypatch):
    monkeypatch.setattr(pdf_reader, "TIMEOUT", 2.5)
    reading, _ = read_with_a_fault(tmp_path, monkeypatch, SLOW_PAGE, faulty_pages=(1, 2, 3))
    assert [record["outcome"] for record in reading.passes[:3]] == ["done", "done", "timeout"]


def ask_in_chat(tool, **arguments):
    async def go():
        async with Client(app.mcp) as client:
            return await client.call_tool(tool, arguments, meta={"openai/subject": "ann"})

    return text_of(anyio.run(go))


@pytest.fixture
def asked_about_a_scan(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", {"other"})
    joined = joined_pages([page(PICKUP)])
    monkeypatch.setattr(app.read_homr, "read_pdf", lambda data: pdf_reader.PdfReading(joined, 1, True))
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda data: pdf_reader.PdfReading(READING, 1, True))
    app.store.put("scores/CARD.pdf", SCAN.read_bytes())

    def ask(homr):
        monkeypatch.setattr(app, "HOMR_READS_SCANS", homr)
        question = ask_in_chat("read_fetched_pdf", pdf_id="CARD")
        return re.search(r"careful_reading with the reading id (\w+)\.", question)[1]

    return ask


def quick_reading():
    return re.search(r"score_id: (\w+)", ask_in_chat("read_fetched_pdf", pdf_id="CARD"))[1]


def assert_both_ids_name(quick, reading):
    for code in (reading, "CARD"):
        assert f"its quick reading is score_id {quick}," in ask_in_chat("draft_analysis", score_id=code)
    assert f"score_id {quick} is ready for draft_analysis" in ask_in_chat("careful_reading", score_id=reading)


@pytest.mark.parametrize("homr", [False, True], ids=["switched-on", "switched-off"])
def test_a_question_finds_the_reading_made_after_the_reader_changed(asked_about_a_scan, monkeypatch, homr):
    reading = asked_about_a_scan(homr)
    monkeypatch.setattr(app, "HOMR_READS_SCANS", not homr)
    assert_both_ids_name(quick_reading(), reading)


@pytest.mark.parametrize("homr", [False, True], ids=["switched-on", "switched-off"])
def test_a_question_finds_the_reading_made_before_the_reader_changed(asked_about_a_scan, monkeypatch, homr):
    reading = asked_about_a_scan(homr)
    quick = quick_reading()
    monkeypatch.setattr(app, "HOMR_READS_SCANS", not homr)
    assert_both_ids_name(quick, reading)
    again = quick_reading()
    assert again != quick
    assert_both_ids_name(again, reading)


@pytest.mark.parametrize("read_before", [False, True])
def test_a_question_stored_by_the_release_before_homr_finds_its_reading(asked_about_a_scan, monkeypatch, read_before):
    reading = asked_about_a_scan(False)
    quick = quick_reading() if read_before else None
    stored = app.reading_key(reading)
    question = json.loads(app.store.get(stored))
    del question["card"]
    app.store.put(stored, json.dumps(question).encode())
    if read_before:
        app.store.put(app.fact_key(reading, "quick"), b"")
    monkeypatch.setattr(app, "HOMR_READS_SCANS", True)
    assert_both_ids_name(quick or quick_reading(), reading)


def test_a_question_asked_with_homr_finds_the_reading_made_after_rolling_back_to_the_release_before_homr(asked_about_a_scan, monkeypatch):
    reading = asked_about_a_scan(True)
    monkeypatch.setattr(app, "HOMR_READS_SCANS", False)
    quick = quick_reading()
    app.store.put(app.fact_key(reading, "quick"), b"")
    monkeypatch.setattr(app, "HOMR_READS_SCANS", True)
    assert_both_ids_name(quick, reading)


MISSING_WORDS = ("If the user asks about missing words or symbols: the quick reading of this scan leaves out lyrics, tempo words, "
                 "printed chord symbols, pedal marks and the long wedges for getting louder or softer. Otherwise this is not mentioned.")


@pytest.mark.parametrize("chat", ["claude", "chatgpt"])
@pytest.mark.parametrize("read_by, times", [("homr", 1), ("ours", 0)])
def test_only_the_chat_is_told_which_words_are_missing_when_homr_read_the_scan(asked_about_a_scan, monkeypatch, chat, read_by, times):
    monkeypatch.setattr(app, "HOMR_READS_SCANS", True)
    monkeypatch.setattr(app, "client_of", lambda headers: chat)
    if read_by == "ours":
        monkeypatch.setattr(app.read_homr, "read_pdf", lambda data: pdf_reader.PdfReading(READING, 1, True))

    async def go():
        async with Client(app.mcp) as client:
            reading = await client.call_tool("read_fetched_pdf", {"pdf_id": "CARD"})
            quick = re.search(r"score_id: (\w+)", text_of(reading))[1]
            score = app.store.get(f"scores/{quick}")
            bar = app.jobs.note_list.encode(app.jobs.marked_index(score), 3, 3)
            changed = re.sub(r"\b([A-G])(#|b)?(\d)\b", lambda note: f"{note[1]}{note[2] or ''}{int(note[3]) + 1}", bar, count=1)
            corrected = await client.call_tool("correct_bars", {"score_id": quick, "replacement_bars": changed})
            after = corrected.structured_content["score_id"]
            assert after != quick
            return [reading, *[await client.call_tool("draft_analysis", {"score_id": score_id}) for score_id in (quick, after)]]

    reading, *drafts = anyio.run(go)
    for answer in (reading, *drafts):
        assert text_of(answer).count(MISSING_WORDS) == times
    for_the_user = dict(reading.structured_content)
    if chat == "claude":
        assert for_the_user.pop("message").count(MISSING_WORDS) == times
    assert "missing words" not in json.dumps(for_the_user)
    note = re.search(r'Note for the user about the reading .*?: "(.*?)"\n', text_of(reading))[1]
    assert "lyrics" not in note and "chord symbols" not in note


@with_homr
@pytest.mark.parametrize("spacing, refused", [(5, False), (2.5, True)])
def test_a_scan_is_refused_only_below_the_size_homr_can_use(spacing, refused):
    import pypdfium2
    from PIL import Image

    [page] = pypdfium2.PdfDocument(SCAN.read_bytes())
    picture = page.render(scale=2480 / page.get_width()).to_pil().convert("L")
    measured = read_homr._read_scan(SCAN.read_bytes(), HOMR, passes := [])
    [head] = [record["note_head"] for record in passes]
    small = picture.resize((round(2480 * spacing / head), round(picture.height * spacing / head)), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    small.save(out, "PDF", resolution=small.width / 8.27)
    assert measured.musicxml
    if refused:
        with pytest.raises(pdf_reader.ScanTooSmall, match="too small to read"):
            read_homr.read_pdf(out.getvalue(), HOMR, "/audiveris/is/not/here")
    else:
        assert read_homr.read_pdf(out.getvalue(), HOMR, "/audiveris/is/not/here").musicxml


SURE = """
import sys, json
sys.path.append({engine!r})
import numpy as np, homr_lengths as solver
from homr.transformer.vocabulary import EncodedSymbol
def bar(tokens):
    for token in tokens:
        symbol = EncodedSymbol(token, "C4", "_", "_", "_", "upper")
        symbol.chances = [np.zeros(len(solver.default_config.rhythm_vocab))]
        symbol.chances[0][solver.TOKENS[token]] = {certainty}
        yield [symbol]
    yield [EncodedSymbol("barline")]
part = [chord for tokens in {bars} for chord in bar(tokens)]
doubted = [any(getattr(symbol, "cost_of_the_bar", 0) for chord in bar for symbol in chord) for bar in solver.in_bars(solver.with_tuplets_doubted(part))]
print(json.dumps([solver.is_unmeasured([part] * {parts}), doubted]))
"""
UNEQUAL_BARS = [["note_8"] * count for count in (15, 19, 7, 12, 4)]


def unmeasured(bars, certainty=20, parts=1) -> list:
    script = SURE.format(engine=str(read_homr.READ_IMAGES.parent), bars=bars, certainty=certainty, parts=parts)
    return json.loads(subprocess.run([HOMR, "-c", script], capture_output=True, check=True).stdout)


@with_homr
@pytest.mark.parametrize("bars, certainty, expected", [
    (UNEQUAL_BARS, 20, True), (UNEQUAL_BARS, 1, False), ([["note_4"] * 3] * 4 + UNEQUAL_BARS, 20, False), (UNEQUAL_BARS[:3], 20, False),
], ids=["sure-and-unequal", "not-sure", "some-bars-alike", "too-few-bars"])
def test_music_is_unmeasured_only_when_surely_read_bars_have_no_common_length(bars, certainty, expected):
    assert unmeasured(bars, certainty)[0] is expected


@with_homr
def test_a_triplet_in_unmeasured_music_is_doubted():
    assert unmeasured([*UNEQUAL_BARS, ["note_12"] * 3])[1] == [False] * 5 + [True]


@with_homr
def test_one_voice_is_read_line_by_line_without_a_time_signature():
    scan = DATA / "users/one-voice-no-time-signature-scan.pdf"
    if not scan.exists():
        pytest.skip("users' files are kept out of the repository")
    reading = read_homr.read_pdf(scan.read_bytes(), HOMR, "/audiveris/is/not/here")
    [part] = ET.fromstring(reading.musicxml).findall("part")
    assert reading.skipped == [] and len(part.findall("measure")) == 34 and part.find(".//time") is None
    assert len(part.findall(".//clef")) == 1
    uneven, guessed = problem_spots(reading.musicxml)
    assert {2, 22, 23} <= set(uneven) and len(uneven) <= 5 and not guessed
    assert pdf_reader.NO_METRE in pdf_reader.notice(reading.musicxml, True, [])


@with_homr
def test_pages_of_one_line_each_keep_their_lengths_and_bring_no_time_signature():
    lines = DATA / "users/one-voice-no-time-signature-one-line-a-page.pdf"
    if not lines.exists():
        pytest.skip("users' files are kept out of the repository")
    score = ET.fromstring(read_homr.read_pdf(lines.read_bytes(), HOMR, "/audiveris/is/not/here").musicxml)
    assert score.find(".//time") is None and len(score.findall(".//clef")) == 1
    assert score.find(".//dot") is None


def drawn_as_pdf(*pictures) -> bytes:
    out = io.BytesIO()
    pictures[0].save(out, "PDF", save_all=True, append_images=pictures[1:], resolution=200)
    return out.getvalue()


def pictures_of(pdf: Path) -> list:
    import pypdfium2

    return [page.render(scale=1800 / page.get_width()).to_pil().convert("L") for page in pypdfium2.PdfDocument(pdf.read_bytes())]


@with_homr
@pytest.mark.parametrize("bars", [1, 2])
def test_a_short_choir_excerpt_without_its_left_edge_is_not_one_long_melody(bars):
    with pytest.raises(read_homr.HomrFailed, match="GroupingNotKnown"):
        read_homr._read_scan((PAGES / f"bach-bwv269-{bars}-bars-left-edge-cut.pdf").read_bytes(), HOMR, [])


@with_homr
@pytest.mark.parametrize("short_page_first", [False, True])
def test_a_short_page_of_one_voice_brings_no_time_signature_back(short_page_first):
    scan = DATA / "users/one-voice-no-time-signature-scan.pdf"
    if not scan.exists():
        pytest.skip("users' files are kept out of the repository")
    full, second = pictures_of(scan)
    pages = [full, second.crop((0, 0, second.width, int(0.45 * second.height)))]
    reading = read_homr._read_scan(drawn_as_pdf(*(reversed(pages) if short_page_first else pages)), HOMR, [])
    score = ET.fromstring(reading.musicxml)
    assert len(score.findall("part/measure")) > 20 and score.find(".//time") is None
    assert 3 * len(problem_spots(reading.musicxml)[0]) < len(score.findall("part/measure"))


def printed_at(*lines: float, music: bool = True, space: float = 10) -> dict:
    return {"height": 1000, "space": space, "systems": [{"tops": [line], "music": lambda: [music]} for line in lines]}


@pytest.mark.parametrize("printed, read, left_out", [
    (printed_at(100, 300, 500), [[0.1], [0.3], [0.5]], []),
    (printed_at(100, 300, 500, 700), [[0.102], [0.698]], [1, 1]),
    (printed_at(100, 300, 500), [[0.3], [0.5]], [0]),
    (printed_at(100, 130, 300), [[0.11], [0.3]], []),
    (printed_at(100, 300), [[0.1], [0.2]], []),
    (printed_at(100, 300, music=False), [[0.1]], []),
], ids=["all-read", "two-in-the-middle", "the-first", "one-line-found-in-two-halves", "places-that-do-not-agree", "a-line-without-notes"])
def test_printed_lines_the_scan_reader_missed_are_found_by_their_place(printed, read, left_out):
    assert lines_read_before_each_left_out(printed, read) == left_out


LINES_OF_PAGE_1 = [[0.1114, 0.178], [0.2665, 0.3283], [0.4132, 0.4754], [0.5603, 0.619], [0.7058, 0.7692], [0.8565, 0.9203]]
READS_ONLY_PAGE_1 = """#!{python}
import json, os, shutil, sys
script, arguments = sys.argv[2], sys.argv[3:]
if script.endswith("homr_pages.py"):
    os.execv({python!r}, [{python!r}, *sys.argv[2:]])
shutil.copy({read!r}, arguments[1].replace(".png", ".musicxml"))
print(json.dumps({{"image": arguments[1], "outcome": "done", "lines": {lines}}}))
print(json.dumps({{"image": arguments[2], "outcome": "failed"}}))
"""


def checks_run_out_of_time(monkeypatch, looking_at: int, clock: list[float]) -> None:
    check = pdf_reader._drawn_apart

    def checked(work, data, *numbers):
        if looking_at not in numbers and f"page-{looking_at}.png".encode() not in data:
            return check(work, data, *numbers)
        clock[0] += pdf_reader.STAFF_CHECK_SECONDS
        return []

    monkeypatch.setattr(pdf_reader, "_drawn_apart", checked)


@pytest.mark.parametrize("hidden", [0, 2], ids=["all-read", "two-lines-missed"])
def test_lines_missed_on_a_page_are_told_when_the_next_page_fails(tmp_path, monkeypatch, hidden):
    score = ET.parse(PAGES / "chopin-op67-joseffy-p1.musicxml")
    part = score.find("part")
    lines = read_homr._lines_of_music(part)
    for bar in sum(lines[2:2 + hidden], []):
        part.remove(bar)
    score.write(tmp_path / "read.musicxml")
    stand_in = tmp_path / "homr"
    stand_in.write_text(READS_ONLY_PAGE_1.format(python=sys.executable, read=str(tmp_path / "read.musicxml"),
                                                 lines=LINES_OF_PAGE_1[:2] + LINES_OF_PAGE_1[2 + hidden:]))
    stand_in.chmod(0o755)

    def nothing(*args, **kwargs):
        raise pdf_reader.ReadError(pdf_reader.NOTHING_READ, [{"outcome": "no music", "problems": ["no staff lines found"]}])

    monkeypatch.setattr(pdf_reader, "read_pdf", nothing)
    checks_run_out_of_time(monkeypatch, 2, [0.0])
    reading = read_homr._read_scan((DATA / "chopin-op67-joseffy-two-mazurkas-scan.pdf").read_bytes(), str(stand_in), [])
    last = score_index(reading.musicxml).measures[len(lines[0] + lines[1]) - 1].printed
    told = f"2 whole lines of music printed after bar {last} in your copy were not read, so that music is left out."
    assert reading.skipped == [2] and (told in pdf_reader.notice(reading.musicxml, True, [2])) == bool(hidden)


@pytest.mark.parametrize("faulty_pages, left", [((1, 2, 3), pdf_reader.TIMEOUT), ((2,), pdf_reader.TIMEOUT - pdf_reader.STAFF_CHECK_SECONDS)],
                         ids=["no-page-read", "one-page-not-read"])
def test_no_check_takes_time_from_our_reader_before_it_is_needed(tmp_path, monkeypatch, faulty_pages, left):
    clock, given = [0.0], []
    monkeypatch.setattr(read_homr, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    checks_run_out_of_time(monkeypatch, 1, clock)
    monkeypatch.setattr(pdf_reader, "read_pdf", lambda *args, seconds: given.append(seconds) or pdf_reader.PdfReading(READING, 3, True))
    read_homr.read_pdf(THREE_PAGES, homr_with_a_fault(tmp_path, 'record["outcome"] = "crashed"', faulty_pages))
    assert given[0] == left


@with_homr
def test_music_in_the_middle_of_a_wide_page_is_read_as_well_as_on_a_narrow_one():
    from PIL import Image

    [picture] = pictures_of(SCAN)
    wide = Image.new("L", (int(2.5 * picture.width), picture.height), 255)
    wide.paste(picture, (int(0.75 * picture.width), 0))
    narrow_bars, wide_bars = (len(score_index(read_homr._read_scan(drawn_as_pdf(one), HOMR, []).musicxml).measures) for one in (picture, wide))
    assert narrow_bars == wide_bars


@with_homr
def test_a_short_excerpt_of_ordinary_size_is_not_enlarged_and_each_staff_of_a_piano_reports_its_place():
    from PIL import Image

    [picture] = pictures_of(SCAN)
    excerpt = Image.new("L", picture.size, 255)
    excerpt.paste(picture.crop((0, 0, int(0.4 * picture.width), picture.height)), (0, 0))
    heads = {}
    for name, one in (("whole", picture), ("excerpt", excerpt)):
        passes = []
        try:
            read_homr._read_scan(drawn_as_pdf(one), HOMR, passes)
        except read_homr.HomrFailed:
            pass
        heads[name] = passes[0]["note_head"]
        if name == "whole":
            assert {len(system) for system in passes[0]["lines"]} == {2}
    assert abs(heads["excerpt"] - heads["whole"]) < 0.15 * heads["whole"]


def slurred(*bars: list[tuple[str, ...]]) -> ET.Element:
    written = "".join(f'<measure number="{number}">' + "".join(
        "<note><pitch><step>C</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><staff>1</staff><notations>"
        + "".join(f'<slur type="{kind}" number="1"/>' for kind in note) + "</notations></note>" for note in bar) + "</measure>" for number, bar in enumerate(bars, 1))
    return ET.fromstring(f"<part>{written}</part>")


def slurs_of(part: ET.Element) -> list[tuple[int, int]]:
    opened, found = {}, []
    for place, note in enumerate(part.iter("note")):
        for slur in note.iter("slur"):
            if slur.get("type") == "start":
                opened[slur.get("number")] = place
            else:
                found.append((opened.pop(slur.get("number")), place))
    assert not opened
    return sorted(found)


@pytest.mark.parametrize("bars, slurs", [
    ([[("start",), ("start",), ("stop",), ("stop",)]], [(0, 3), (1, 2)]),
    ([[("start",), (), ("start",), ("stop",)]], [(2, 3)]),
    ([[("stop",), ("start",), ("stop", "start"), ("stop",)]], [(1, 2), (2, 3)]),
    ([[("start",)], *[[()]] * 12, [("stop",)]], []),
], ids=["nested", "one never ends", "end to end", "too far apart"])
def test_each_slur_ends_where_the_nearest_open_one_fits(bars, slurs):
    part = slurred(*bars)
    read_homr.pair_slurs(part)
    assert slurs_of(part) == slurs


def test_a_slur_from_a_grace_note_ends_on_the_note_it_leads_to():
    part = slurred([("start",), ("stop",)], [()], [("start",), ("stop",)])
    for bar in (part[0], part[2]):
        bar[0].remove(bar[0].find("duration"))
        bar[0].insert(0, ET.Element("grace"))
    read_homr.pair_slurs(part)
    assert slurs_of(part) == [(0, 1), (3, 4)]


def ties_of(score: bytes) -> list[tuple]:
    starts, stops = [], {}
    for part in ET.fromstring(score).findall("part"):
        bar_end, divisions = Fraction(0), Fraction(1)
        for number, bar in enumerate(part.findall("measure"), start=1):
            time = onset = bar_start = bar_end
            for element in bar:
                divisions = Fraction(element.findtext("divisions") or divisions)
                length = Fraction(element.findtext("duration") or 0) / divisions
                if element.tag == "backup":
                    time -= length
                elif element.tag == "forward":
                    time += length
                elif element.find("chord") is None:
                    onset, time = time, time + length
                bar_end = max(bar_end, time)
                pitch = "".join(element.findtext(f"pitch/{name}", "") for name in ("step", "alter", "octave") if element.findtext(f"pitch/{name}") != "0")
                sounding = part.get("id"), element.findtext("staff"), pitch
                note = number, float(onset - bar_start), element.findtext("voice")
                for tie in element.findall("tie"):
                    if tie.get("type") == "start":
                        starts.append(((sounding, onset + length), note, pitch))
                    else:
                        stops.setdefault((sounding, onset), []).append(note)
    ties = [(pitch, note, stops[place].pop(0) if stops.get(place) else None) for place, note, pitch in starts]
    assert not any(stops.values())
    return sorted(ties, key=lambda tie: tie[1])


def a_page(name: str) -> ET.Element:
    return page((PAGES / f"{name}.musicxml").read_bytes())


HELD_IN_ANOTHER_VOICE = [("E-15", (4, 3.5, "1"), (5, 0, "2")), ("G5", (5, 1.5, "1"), (5, 2, "2")), ("G4", (6, 1.5, "1"), (6, 2, "2")),
                         ("F4", (6, 3.5, "1"), (7, 0, "2")), ("A4", (7, 1.5, "1"), (7, 2, "2"))]


def test_a_note_held_in_another_voice_stays_tied():
    assert ties_of(joined_pages([a_page("medtner-op35-3-p4")])) == HELD_IN_ANOTHER_VOICE


def test_a_note_held_over_a_page_turn_stays_tied():
    ties = ties_of(joined_pages([a_page("medtner-op26-4-p3"), a_page("medtner-op26-4-p4")]))
    assert [tie for tie in ties if tie[1][0] == 15] == [("A4", (15, 0, "4"), (16, 0, "4")), ("C15", (15, 1.75, "3"), (16, 0, "3"))]


def tied_in(part: ET.Element) -> list[tuple]:
    read_homr.tie_held_notes(part)
    score = ET.Element("score-partwise")
    score.append(part)
    return ties_of(ET.tostring(score))


@pytest.mark.parametrize("length, ties", [(48, [("A4", (1, 0, "6"), (2, 0, "6"))]), (42, [])])
def test_a_note_that_ends_before_its_bar_is_not_tied_over_the_bar_line(length, ties):
    part, after = a_page("medtner-op26-4-p3").find("part"), a_page("medtner-op26-4-p4").find("part/measure")
    *earlier, last = part.findall("measure")
    held = last.findall("note")[-1]
    held.find("duration").text = str(length)
    for bar in earlier:
        part.remove(bar)
    for element in list(last):
        if element is not held:
            last.remove(element)
    last.insert(0, copy.deepcopy(earlier[0].find("attributes")))
    ET.SubElement(ET.SubElement(last, "forward"), "duration").text = str(48 - length)
    part.append(after)
    assert [tie for tie in tied_in(part) if tie[1][0] == 1] == ties


@pytest.mark.parametrize("played_short, ties", [(False, [("F14", (22, 1.5, "1"), (22, 2, "1"))]), (True, [])])
def test_a_note_held_into_a_chord_is_tied_unless_it_is_played_short(played_short, ties):
    read = a_page("medtner-op34-1-p3")
    if played_short:
        for note in read.findall("part/measure")[21].findall("note"):
            if note.find("notations/slur[@type='start']") is not None:
                ET.SubElement(ET.SubElement(note.find("notations"), "articulations"), "staccato")
    assert [tie for tie in ties_of(joined_pages([read])) if tie[1][0] == 22 and tie[0] == "F14"] == ties


@pytest.mark.parametrize("first, second, over_the_bar_line, ties", [
    ("C", "CE", False, ["C4"]), ("C", "CE", True, ["C4"]), ("CE", "GCE", True, ["C4", "E4"]),
    ("CE", "E", True, ["E4"]), ("CE", "E", False, []), ("CE", "EG", True, [])])
def test_a_slur_between_two_chords_is_a_tie_when_one_holds_the_other(first, second, over_the_bar_line, ties):
    def chord(steps, slur):
        return "".join(f"<note>{'<chord/>' if place else ''}<pitch><step>{step}</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><staff>1</staff>"
                       f"{'' if place else f'<notations><slur type={chr(34)}{slur}{chr(34)}/></notations>'}</note>" for place, step in enumerate(steps))
    line = "</measure><measure>" if over_the_bar_line else ""
    part = ET.fromstring(f"<part><measure><attributes><divisions>1</divisions></attributes>{chord(first, 'start')}{line}{chord(second, 'stop')}</measure></part>")
    assert [pitch for pitch, *_ in tied_in(part)] == ties
    assert len(part.findall(".//slur")) == (0 if ties else 2)


@pytest.mark.parametrize("grace", [False, True])
def test_a_curve_on_a_note_that_stands_twice_in_its_chord_does_not_stop_the_reading(grace):
    page = a_page("medtner-op34-1-p3")
    note = next(note for note in page.findall("part/measure")[21].findall("note") if note.find("notations/slur[@type='start']") is not None)
    again = copy.deepcopy(note)
    again.remove(again.find("notations"))
    if again.find("chord") is None:
        again.insert(0, ET.Element("chord"))
    if grace:
        again.remove(again.find("duration"))
        again.insert(0, ET.Element("grace"))
    bar = page.findall("part/measure")[21]
    bar.insert(list(bar).index(note) + 1, again)
    read_homr.tie_held_notes(page.find("part"))
    assert [tie.get("type") for tie in note.findall("tie")] == ["start"]


@pytest.mark.parametrize("dotted, ties, slurs", [(("start", "stop"), [], ["start", "stop"]), (("start",), ["C4", "E4"], []), (("stop",), ["C4", "E4"], [])])
def test_two_chords_the_reader_tied_are_struck_again_under_a_slur_when_both_have_dots(dotted, ties, slurs):
    def chord(kind):
        dot = "<articulations><staccato/></articulations>" if kind in dotted else ""
        return "".join(f"<note>{'<chord/>' if step == 'E' else ''}<pitch><step>{step}</step><octave>4</octave></pitch><duration>2</duration><tie type='{kind}'/>"
                       f"<voice>1</voice><staff>1</staff><notations><tied type='{kind}'/>{dot if step == 'C' else ''}</notations></note>" for step in "CE")
    part = ET.fromstring(f"<part><measure><attributes><divisions>1</divisions></attributes>{chord('start')}{chord('stop')}</measure></part>")
    assert [pitch for pitch, *_ in tied_in(part)] == ties
    assert [slur.get("type") for slur in part.iter("slur")] == slurs and len(part.findall(".//tied")) == 2 * len(ties)


def test_a_tied_note_that_stands_twice_in_its_chord_and_is_struck_again_does_not_stop_the_reading():
    def played(kind, signs, second=""):
        return (f"<note>{second}<pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><tie type='{kind}'/><voice>1</voice><staff>1</staff>"
                f"<notations><tied type='{kind}'/>{signs}</notations></note>")
    dot = "<articulations><staccato/></articulations>"
    part = ET.fromstring("<part><measure><attributes><divisions>1</divisions></attributes>"
                         f"{played('start', dot)}{played('start', '', '<chord/>')}{played('stop', '<slur type=%sstop%s/>' % (chr(34), chr(34)) + dot)}</measure></part>")
    read_homr.tie_held_notes(part)
    assert [slur.get("type") for slur in part.iter("slur")] == ["start", "stop"]
    assert part.findall(".//tie") + part.findall(".//tied") == []


def test_a_slur_from_rest_to_rest_is_not_a_tie():
    rests = "".join(f"<note><rest/><duration>1</duration><voice>1</voice><staff>1</staff><notations><slur type='{kind}'/></notations></note>" for kind in ("start", "stop"))
    part = ET.fromstring(f"<part><measure><attributes><divisions>1</divisions></attributes>{rests}</measure></part>")
    read_homr.tie_held_notes(part)
    assert part.findall(".//tie") == []


def test_a_note_stays_tied_where_the_timing_unit_changes_inside_a_bar():
    part = a_page("medtner-op35-3-p4").find("part")
    bar = part.findall("measure")[4]
    change = ET.Element("attributes")
    ET.SubElement(change, "divisions").text = str(2 * int(part.findtext("measure/attributes/divisions")))
    bar.insert(list(bar).index(bar.find("backup")), change)
    timed = list(part.iter())
    for duration in timed[timed.index(change):]:
        if duration.tag == "duration":
            duration.text = str(2 * int(duration.text))
    assert tied_in(part) == HELD_IN_ANOTHER_VOICE


@pytest.mark.parametrize("name, number", [("written-by-us-grace-slur", 1), ("../local/homr/polish-103-p1", 8)])
def test_a_slur_from_grace_notes_to_the_same_note_stays_a_slur(name, number):
    score = joined_pages([a_page(name)])
    assert not [tie for tie in ties_of(score) if tie[1][0] == number]
    bar = ET.fromstring(score).findall("part/measure")[number - 1]
    grace, held = [note for note in bar.findall("note") if note.find("grace") is not None or note.findtext("duration") == "8"][::2]
    assert [(slur.get("type"), slur.get("number")) for note in (grace, held) for slur in note.iter("slur")] == [("start", "1"), ("stop", "1")]


def test_a_page_repeats_no_clef_or_time_that_still_holds():
    first, second = page(PICKUP), page(PICKUP)
    second.find("part/measure/attributes/time").set("id", f"{pdf_reader.CARRIED_TIME}-2-P1-1")
    bars = len(second.findall("part/measure"))
    score = ET.fromstring(joined_pages([first, second]))
    opening = score.findall("part/measure")[bars]
    assert not opening.findall("attributes/time") and not opening.findall("attributes/clef")


def test_a_plain_note_tied_over_into_the_same_note_with_a_double_flat_has_it_too():
    def note(alter: str, sign: str, tie: str = "", chord: bool = False) -> str:
        return (f"<note>{'<chord/>' if chord else ''}<pitch><step>B</step>{alter}<octave>3</octave></pitch><duration>1</duration>"
                f"{f'<tie type={chr(34)}{tie}{chr(34)}/>' if tie else ''}<staff>1</staff><accidental>{sign}</accidental></note>")

    def d_flat(tie: str) -> str:
        return f'<note><pitch><step>D</step><alter>-1</alter><octave>4</octave></pitch><duration>1</duration><tie type="{tie}"/><staff>1</staff></note>'

    tied = ET.fromstring("<measure>" + d_flat("start") + note("", "natural", chord=True) + d_flat("stop")
                         + note("<alter>-2</alter>", "flat-flat", chord=True) + "</measure>")
    printed = ET.fromstring("<measure>" + note("", "natural") + note("<alter>-2</alter>", "flat-flat") + "</measure>")
    for bar in (tied, printed):
        read_homr.carry_double_flats(bar)
    assert [note.findtext("pitch/alter", "0") for note in tied if note.findtext("pitch/step") == "B"] == ["-2", "-2"]
    assert [note.findtext("pitch/alter", "0") for note in printed] == ["0", "-2"]


@pytest.mark.parametrize("own_voice, pitches", [(False, ["-2", "-2"]), (True, ["0", "-2"])], ids=["in the tied chord", "in another voice"])
def test_only_a_tie_in_its_own_chord_makes_a_natural_the_double_flat_it_leads_to(own_voice, pitches):
    read = page(PICKUP)
    bar = read.find("part/measure[@number='7']")
    notes = bar.findall("note")
    for note, alter, sign in ((notes[1], "0", "natural"), (notes[3], "-2", "flat-flat")):
        note.remove(note.find("tie"))
        note.find("pitch/alter").text = alter
        ET.SubElement(note, "accidental").text = sign
        if own_voice:
            bar.remove(note)
            note.remove(note.find("chord"))
            note.find("voice").text = "2"
    if own_voice:
        back, on = (ET.fromstring(f"<{tag}><duration>{length}</duration></{tag}>") for tag, length in (("backup", 12), ("forward", 2)))
        place = list(bar).index(bar.find("backup"))
        bar[place:place] = [back, notes[1], notes[3], on]
    joined = ET.fromstring(joined_pages([read])).find("part/measure[@number='7']")
    found = [note.findtext("pitch/alter") for note in joined.findall("note") if note.findtext("pitch/step") + note.findtext("pitch/octave") == "A5"]
    assert found == pitches


def test_slurs_open_at_once_never_share_a_number():
    part = slurred([("start",), *[("start",), ("stop",)] * 17, ("stop",)])
    read_homr.pair_slurs(part)
    assert slurs_of(part)[0] == (0, 35) and len(slurs_of(part)) == 18


def test_a_slur_begins_at_the_last_of_the_small_notes_before_the_chord():
    bar = ET.fromstring(joined_pages([a_page("dvorak-op8-1-p1")])).find("part/measure[@number='15']")
    signs = [(note.findtext("pitch/step") + note.findtext("pitch/octave"), slur.get("type")) for note in bar.findall("note") for slur in note.iter("slur")]
    assert signs[:2] == [("E5", "start"), ("E6", "stop")]


def test_a_slur_from_one_staff_to_the_other_keeps_both_ends():
    part = slurred([("start",), ()], [("stop",)])
    part.findall("measure/note")[-1].find("staff").text = "2"
    read_homr.pair_slurs(part)
    assert slurs_of(part) == [(0, 2)]


def test_a_page_that_prints_its_time_signature_again_keeps_it():
    first, second = page(PICKUP), page(PICKUP)
    bars = len(second.findall("part/measure"))
    opening = ET.fromstring(joined_pages([first, second])).findall("part/measure")[bars]
    assert opening.findall("attributes/time") and not opening.findall("attributes/clef")


def test_a_page_of_other_parts_keeps_the_clef_that_changes_its_staff():
    first = page(PICKUP)
    piano = first.find("part")
    voice = copy.deepcopy(piano)
    for bar in voice.findall("measure"):
        for element in bar.findall("*"):
            if element.tag == "backup" or element.findtext("staff", "1") == "2":
                bar.remove(element)
        for attributes in bar.findall("attributes"):
            for element in attributes.findall("*"):
                if element.tag in ("staves", "part-symbol") or element.get("number") == "2":
                    attributes.remove(element)
    first.insert(list(first).index(piano), voice)
    piano.set("id", "P2")
    ET.SubElement(first.find("part-list"), "score-part", id="P2").append(ET.fromstring("<part-name>Piano</part-name>"))
    low = piano.find("measure/attributes/clef[@number='1']")
    low.find("sign").text, low.find("line").text = "F", "4"
    bars = len(piano.findall("measure"))
    joined = ET.fromstring(joined_pages([first, page(PICKUP)])).findall("part")[1]
    assert joined.findall("measure")[bars].find("attributes/clef[@number='1']/sign").text == "G"


QUARTERS = ("barline", voice("note_4", "note_4", "note_4", beam=False))


@with_homr
@pytest.mark.parametrize("others, doubt", [
    ([("barline", voice("note_4", "note_16", "note_16", "note_16", "note_16")), QUARTERS], False),
    ([QUARTERS, QUARTERS], True),
    ([("barline", voice("note_4", beam=False)), QUARTERS], True),
], ids=["as-short-in-every-part", "filled-by-another-part", "shorter-in-another-part"])
def test_a_short_opening_bar_costs_nothing_only_when_every_part_is_as_short(others, doubt):
    short = ("barline", voice("note_4", "note_16", "note_16", "note_16", "note_16"))
    first, second = parts_read([[["timeSignature3/4", short, QUARTERS, QUARTERS], ["timeSignature3/4", *others, QUARTERS]]])
    assert first[0]["lengths"] == ["note_4"] + ["note_16"] * 4 and (first[0]["cost"] > 0) == doubt
    assert first[1]["cost"] == second[1]["cost"] == 0


PIANO_FULL = together(voice("note_4", "note_4", "note_4", beam=False), voice("note_2.", position="lower"))
PIANO_SHORT = together(voice("note_4", "note_4", beam=False), voice("note_2", position="lower"))
TWO_QUARTERS = voice("note_4", "note_4", beam=False)


@with_homr
def test_no_short_bar_is_trusted_when_the_parts_do_not_have_the_same_number_of_bars():
    piano = ["timeSignature3/4", ("barline", PIANO_FULL + PIANO_FULL), ("doublebarline", PIANO_FULL), ("barline", PIANO_SHORT), ("barline", PIANO_FULL)]
    song = ["timeSignature3/4", QUARTERS, ("doublebarline", QUARTERS[1]), ("barline", TWO_QUARTERS), QUARTERS, QUARTERS]
    piano_read, song_read = parts_read([[piano, song]])
    assert (len(piano_read), len(song_read)) == (4, 5)
    assert piano_read[2]["lengths"] == ["note_4", "note_2", "note_4"] and song_read[2]["lengths"] == ["note_4", "note_4"]
    assert piano_read[2]["cost"] > 0 and song_read[2]["cost"] > 0


@with_homr
@pytest.mark.parametrize("song, others, trusted", [
    ([[("rest_1", "_", "upper")]], [], True), ([[("rest_4", "_", "upper")]], [], True),
    ([[("rest_4", "_", "upper")]], [QUARTERS[1]], False),
], ids=["a-whole-bar-rest", "a-rest-as-short", "a-rest-as-short-beside-a-full-part"])
def test_a_part_that_only_rests_neither_confirms_nor_contradicts_an_upbeat(song, others, trusted):
    upbeat = together(voice("note_4"), voice("note_4", position="lower"))
    parts = [["timeSignature3/4", ("barline", upbeat), ("barline", PIANO_FULL)], ["timeSignature3/4", ("barline", song), QUARTERS],
             *(["timeSignature3/4", ("barline", bar), QUARTERS] for bar in others)]
    piano_read, *_ = parts_read([parts])
    assert piano_read[0]["lengths"] == ["note_4", "note_4"] and (piano_read[0]["cost"] == 0) == trusted


@with_homr
def test_a_short_opening_bar_that_the_other_parts_fill_is_doubted():
    trio = DATA / "users/trio-four-staves-scan-mostly-shaded.pdf"
    if not trio.exists():
        pytest.skip("users' files are kept out of the repository")
    reading = read_homr._read_scan(trio.read_bytes(), HOMR, [])
    assert 1 in problem_spots(reading.musicxml)[0]
