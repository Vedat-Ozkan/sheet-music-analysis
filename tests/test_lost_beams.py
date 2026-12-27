import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import music21
import pytest

from engine import broken_marks, correct, render, slurs
from engine.broken_marks import mend_marks
from engine.overlay import PageLayout
from engine.score import ScoreIndex

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "tools"))
from drawn_notes_check import numbered_notes  # noqa: E402
from page_gate import cut, heads, in_the_file, measure, ours, page_checks  # noqa: E402
from read_back import groups  # noqa: E402

DATA = HERE / "tests/data"
CORPUS = Path(music21.__file__).parent / "corpus"
FAULTS = ("notes missing", "notes drawn once for two", "beams missing", "ties added", "slurs missing", "signs missing", "notes read with another length", "slurs or ties drawn twice")
SLUR = re.compile(r'<g id="[^"]+" class="slur"[^>]*>(?:\s*<g id="bbox-[^"]*"[^>]*>.*?</g>)?\s*<path d="M([-\d.]+),([-\d.]+) C([-\d.]+),([-\d.]+) ([-\d.]+),([-\d.]+) ([-\d.]+),([-\d.]+)', re.S)
CUT_OFF_BY_THE_EXCERPT = "hairpin"
MEI = "{http://www.music-encoding.org/ns/mei}"


def drawn(name: str) -> tuple[dict, dict[str, list[str]]]:
    score, notes = numbered_notes((DATA / name).read_bytes())
    drawing = ours(score, None, None, False) | {"seconds": 0}
    page = measure(drawing, in_the_file(score, notes), notes)["card"]
    return drawing, {fault: found for fault in FAULTS if (found := [place for place in page[fault] if CUT_OFF_BY_THE_EXCERPT not in place])}


LOST_BY_THE_ENGRAVER = {"local/lost_beams/debussy-voiles-bar-42.musicxml": {"signs missing": ["bar 42 artic"]}}


ROUNDED = "lost_beams/written-by-us-rounded-nonuplet.musicxml"
HIDDEN_TRILLS = "lost_beams/written-by-us-hidden-trills.musicxml"
OP_54 = "local/lost_beams/beethoven-op54-1-bars-132-135.musicxml"
XML = "{http://www.w3.org/XML/1998/namespace}"
MEI = "{http://www.music-encoding.org/ns/mei}"


@pytest.mark.parametrize("name", [HIDDEN_TRILLS, OP_54, "chopin_ballade_op23_pdmx.mxl"])
def test_no_beam_hangs_over_notes_the_file_hides(name):
    root = ET.fromstring(render.load_toolkit((DATA / name).read_bytes()).getMEI())
    beams = [[note.get("visible") != "false" for note in beam.iter(f"{MEI}note")] for beam in root.iter(f"{MEI}beam")]
    assert len(beams) > 5 and all(map(any, beams))


@pytest.mark.parametrize("bars", [(8, 8), (40, 43)])
def test_a_note_that_shares_the_head_of_another_voice_keeps_its_stem(bars):
    checked = page_checks([ET.fromstring(page) for page in ours((DATA / "chopin_ballade_op23_pdmx.mxl").read_bytes(), None, bars, False)["card"]])
    assert checked["beam ends on nothing"] == checked["stems beside their head"] == []


def test_two_voices_that_share_a_black_head_have_it_at_one_place():
    drawing = ours((DATA / "chopin_ballade_op23_pdmx.mxl").read_bytes(), None, (8, 8), False)
    shared = {note.get("{http://www.w3.org/XML/1998/namespace}id") for note in ET.fromstring(drawing["mei"]).iter(f"{MEI}note") if note.get("dots.ges")}
    page = ET.fromstring(drawing["card"][0])
    places = {note.get("id"): heads(note)[0] for note in groups(page, "note") if heads(note)}
    on_the_page = shared & places.keys()
    assert len(on_the_page) == 2 and all(any(places[one] == place for other, place in places.items() if other != one) for one in on_the_page)
    assert not any(groups(note, "dots") for note in groups(page, "note") if note.get("id") in shared)


@pytest.mark.parametrize("name, bars", [("lost_beams/written-by-us-held-broken-chord.musicxml", (1, 1)), ("local/lost_beams/beethoven-op27-2-3-bars-163-165.musicxml", (163, 165))])
@pytest.mark.parametrize("draw", [lambda score, bars: correct._engrave_marked(score, bars, set()), render.engrave, render.engrave_pages])
def test_a_shared_head_has_one_dot_wherever_it_is_drawn(draw, name, bars):
    pages = [ET.fromstring(page) for page in draw((DATA / name).read_bytes(), bars).svgs]
    dots = [dot for page in pages for dot in groups(page, "dots")]
    written = ET.parse(DATA / name).iter("note")
    assert len(dots) == sum(note.find("dot") is not None and note.find("chord") is None and note.get("print-object") != "no" for note in written) > 0


def test_a_white_head_stands_at_its_stem_in_the_preview_of_a_correction(monkeypatch):
    monkeypatch.setattr(PageLayout, "_strip_bounding_boxes", lambda layout: None)
    pages = correct._engrave_marked((DATA / "chopin_ballade_op23_pdmx.mxl").read_bytes(), (8, 10), set()).svgs
    checked = page_checks([ET.fromstring(page) for page in pages])
    assert checked["beam ends on nothing"] == checked["stems beside their head"] == []


def test_a_dot_that_only_the_hidden_note_has_stays_at_the_shared_head():
    page = ET.fromstring(render.engrave((DATA / "lost_beams/schubert-erstarrung-bar-24.musicxml").read_bytes(), (24, 24)).svgs[0])
    written = ET.parse(DATA / "lost_beams/schubert-erstarrung-bar-24.musicxml").iter("note")
    assert len(groups(page, "dots")) == sum(note.find("dot") is not None for note in written) > 0


def test_a_trill_written_out_for_playback_gets_no_stems():
    root = ET.fromstring(render.load_toolkit((DATA / HIDDEN_TRILLS).read_bytes()).getMEI())
    notes = list(root.iter(f"{MEI}note"))
    assert any(note.get("visible") == "false" for note in notes) and not any(note.get("head.visible") or note.get("dots.ges") for note in notes)


def test_a_beam_to_a_hidden_note_alone_is_not_asked_for():
    root = ET.parse(DATA / HIDDEN_TRILLS).getroot()
    small = [note for note in root.iter("note") if note.get("print-object") != "no" and note.findtext("voice") == "2" and note.findtext("beam") == "end"]
    small[-1].set("print-object", "no")
    score, notes = numbered_notes(ET.tostring(root, encoding="utf-8"))
    drawing = ours(score, None, None, False) | {"seconds": 0}
    assert measure(drawing, in_the_file(score, notes), notes)["card"]["beams missing"] == []


@pytest.mark.parametrize("name", [HIDDEN_TRILLS, OP_54])
def test_small_notes_after_a_trill_stay_under_their_own_beam(name):
    assert drawn(name)[1] == {}


@pytest.mark.parametrize("name", ["lost_beams/parry-good-night-bars-1-2.musicxml", "local/lost_beams/debussy-pour-le-piano-bars-1-7.musicxml", "local/lost_beams/prokofiev-toccata-bars-81-82.musicxml", "local/lost_beams/debussy-voiles-bar-42.musicxml"])
def test_a_note_written_in_both_staves_keeps_its_beam_its_accent_and_its_slur(name):
    assert drawn(name)[1] == LOST_BY_THE_ENGRAVER.get(name, {})


@pytest.mark.parametrize("name", [ROUNDED, "local/lost_beams/ravel-barque-bar-102.musicxml"])
def test_a_rounded_length_does_not_split_a_beam(name):
    assert drawn(name)[1] == {}


def test_sixteenths_that_all_end_a_beam_are_beamed_by_the_beat():
    score, notes = numbered_notes((CORPUS / "beethoven/opus132.mxl").read_bytes())
    score, notes = cut(score, notes, lambda place, number: number in ("262", "263"))
    page = measure(ours(score, None, None, False) | {"seconds": 0}, in_the_file(score, notes), notes)["card"]
    assert [fault for fault in FAULTS if page[fault]] == []


@pytest.mark.parametrize("name, first, last", [("opus132", 126, 130), ("opus132", 216, 220), ("opus132", 553, 563), ("opus132", 626, 641), ("opus132", 807, 811), ("opus18no4", 86, 90)])
def test_a_beam_the_file_leaves_open_does_not_run_over_rests_and_bar_lines(name, first, last):
    score, notes = numbered_notes((CORPUS / f"beethoven/{name}.mxl").read_bytes())
    score, notes = cut(score, notes, lambda place, number: number.isdigit() and first <= int(number) <= last)
    drawing = ours(score, None, None, False) | {"seconds": 0}
    page = measure(drawing, in_the_file(score, notes), notes)["card"]
    assert (page["rests on stems and beams"], page["notes missing"]) == ([], [])
    assert "<beamSpan" not in drawing["mei"]


def test_a_beam_the_file_leaves_open_ends_before_a_quarter_rest():
    sixteenth = "<note><pitch><step>E</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>16th</type><beam number='1'>{}</beam></note>".format
    rest = "<note><rest/><duration>4</duration><voice>1</voice><type>quarter</type></note>"
    bar = "".join([*map(sixteenth, ("begin", "continue")), rest, *map(sixteenth, ("continue", "continue", "begin", "continue", "continue", "end")), rest])
    time = "<attributes><divisions>4</divisions><time><beats>14</beats><beat-type>16</beat-type></time></attributes>"
    root = ET.fromstring(f'<score-partwise><part id="P1"><measure number="1">{time}{bar}</measure></part></score-partwise>')
    mend_marks(root)
    assert [note.findtext("beam", "rest") for note in root.iter("note")] == ["begin", "end", "rest", "begin", "end", "begin", "continue", "continue", "end", "rest"]


@pytest.mark.parametrize("bars", [("566", "567"), ("576", "577")])
def test_two_voices_written_in_turn_are_drawn_together(bars):
    score, notes = numbered_notes((CORPUS / "beethoven/opus132.mxl").read_bytes())
    score, notes = cut(score, notes, lambda place, number: number in bars)
    drawing = ours(score, None, None, False) | {"seconds": 0}
    page = measure(drawing, in_the_file(score, notes), notes)["card"]
    assert (page["notes missing"], page["notes read with another length"]) == ([], [])
    first = ET.fromstring(drawing["mei"]).find(f".//{MEI}measure[@n='{bars[0]}']/{MEI}staff[@n='2']")
    voices = [[note.get("pname") for note in layer.iter(f"{MEI}note")] for layer in first.findall(f"{MEI}layer")]
    assert voices == [["b", "d", "f", "f"], ["a"]]


@pytest.mark.parametrize("name, beams", [("lost_beams/wolf-nachtzauber-bars-23-24.musicxml", 2), ("local/lost_beams/debussy-isle-joyeuse-bars-188-189.musicxml", 3)])
def test_a_beam_over_a_bar_line_keeps_its_own_notes_beside_the_beams_of_other_voices(name, beams):
    drawing, found = drawn(name)
    root = ET.fromstring(drawing["mei"])
    bar_of = {event.get(f"{XML}id"): place for place, bar in enumerate(root.iter(f"{MEI}measure")) for event in bar.iter() if event.tag in (f"{MEI}note", f"{MEI}chord")}
    ends = [(bar_of[beam.get("startid")[1:]], bar_of[beam.get("endid")[1:]]) for beam in root.iter(f"{MEI}beamSpan")]
    assert (found.get("beams missing"), ends) == (None, [(0, 1)] * beams)


@pytest.mark.parametrize("bars", [(44, 49), (45, 48), (46, 47)])
def test_a_passage_from_the_inside_of_a_long_beam_keeps_the_beam_in_every_bar(bars):
    score, notes = numbered_notes((DATA / "lost_beams/brahms-in-der-gasse-bars-43-49.musicxml").read_bytes())
    drawing = ours(score, None, bars, False) | {"seconds": 0}
    passage, inside = cut(score, notes, lambda place, number: bars[0] <= int(number) <= bars[1])
    page = measure(drawing, in_the_file(passage, inside), inside)["card"]
    assert (page["notes missing"], page["beams missing"]) == ([], [])


def test_a_beam_that_holds_only_rests_is_taken_off_before_the_drawing():
    score = (DATA / "lost_beams/written-by-us-beam-on-rests-of-the-other-staff.musicxml").read_bytes()
    assert score.count(b"<beam ") == 2
    toolkit = render.load_toolkit(score)
    assert "<beam" not in toolkit.getMEI()
    assert toolkit.renderToSVG(1).count('class="rest"') == 2


def test_a_beam_that_changes_staff_stays_between_the_staves_where_a_line_ends_inside_it():
    page = render.load_toolkit((DATA / "lost_beams/bantock-ghost-road-bars-58-59.musicxml").read_bytes(), {"pageWidth": 2000}).renderToSVG(1)
    stems = re.findall(r'class="stem"[^>]*>\s*<path d="M\S+ (\S+) L\S+ (\S+)"', page)
    assert len(re.findall(r'class="system"', page)) == 2
    assert max(abs(float(top) - float(bottom)) for top, bottom in stems) < 2500


def test_a_chord_with_one_longer_note_keeps_the_beam_that_runs_on_from_it():
    score, notes = numbered_notes((CORPUS / "schubert/Lindenbaum.xml").read_bytes())
    score, notes = cut(score, notes, lambda place, number: number in ("6", "38"))
    page = measure(ours(score, None, None, False) | {"seconds": 0}, in_the_file(score, notes), notes)["card"]
    assert (page["beams missing"], page["notes read with another length"]) == ([], [])


def test_a_run_whose_lengths_are_rounded_keeps_its_beam_where_it_changes_staff():
    assert drawn("lost_beams/chopin-ballade-op23-bars-253-254.musicxml")[1] == {}


@pytest.mark.parametrize("name", ["lost_beams/written-by-us-overlapping-run.musicxml", "local/lost_beams/beethoven-op31-1-ii-bar-91.musicxml"])
def test_a_run_of_small_notes_that_overlap_by_odd_lengths_is_drawn_in_order_under_whole_beams(name):
    drawing, found = drawn(name)
    places = [int(place) for place in re.findall(r'class="notehead"[^>]*>\s*<use[^>]*translate\((\d+)', "".join(drawing["card"]))]
    assert found == {}
    assert len(places) == 72 and places == sorted(places)


@pytest.mark.parametrize("name", ["lost_beams/written-by-us-notes-before-the-bar.musicxml", "local/lost_beams/beethoven-op57-1-bars-69-72.musicxml"])
def test_hidden_notes_the_file_places_long_before_the_bar_do_not_crush_it(name):
    score, notes = numbered_notes((DATA / name).read_bytes())
    page = measure(ours(score, None, None, False) | {"seconds": 0}, in_the_file(score, notes), notes)["card"]
    assert {fault: page[fault] for fault in ("lines too full", "signs on notes", "beams missing", "notes at another moment") if page[fault]} == {}


def test_two_beams_that_overlap_only_where_one_follows_the_other_stay_two_voices():
    score, notes = numbered_notes((DATA / "homr/medtner-op26-4-p3.musicxml").read_bytes())
    page = measure(ours(score, None, None, False) | {"seconds": 0}, in_the_file(score, notes), notes)["card"]
    assert page["notes read at another pitch"] == [] and page["notes at another moment"] == []


def test_a_beam_the_engraver_never_ends_does_not_stop_the_drawing(monkeypatch):
    monkeypatch.setattr(broken_marks, "_run_on_in_one_voice", lambda bars: False)
    monkeypatch.setattr(render, "_repairs", type(render._repairs)())
    drawing, found = drawn("lost_beams/chopin-ballade-op23-bars-253-254.musicxml")
    assert [tag for tag in re.findall(r"<beamSpan\b[^>]*>", drawing["mei"]) if "endid" not in tag]
    assert "notes missing" not in found


CLAIR = "export-debussy-clair.musicxml"
CROSSED = {CLAIR: 1, "local/lost_beams/debussy-clair-de-lune-bar-9.musicxml": 2, "lost_beams/both-hands-16th-chord.musicxml": 2, "lost_beams/both-hands-eighth-chord.musicxml": 2}


def times_drawn(mei: str) -> int:
    return max(Counter((event.onset, event.duration, event.pitch) for event in ScoreIndex(mei).measures[0].events if event.pitch).values())


@pytest.mark.parametrize("name, times", CROSSED.items())
def test_only_a_chord_written_without_a_stem_is_taken_for_a_copy_of_the_beamed_one(name, times):
    drawing, found = drawn(name)
    assert times_drawn(drawing["mei"]) == times
    assert not found.keys() & {"beams missing", "signs missing"}


@pytest.mark.parametrize("mark, drawn_as", [("<articulations><accent/><staccato/></articulations>", "artic"), ('<fermata type="upright"/>', "fermata"), ("<arpeggiate/>", "arpeg"),
                                            ("<ornaments><trill-mark/></ornaments>", "trill"), ("<technical><fingering>5</fingering></technical>", "fing")])
def test_nothing_that_hangs_on_a_copied_chord_is_lost(mark, drawn_as):
    text = (DATA / CLAIR).read_text()
    marked = re.sub(r"(<stem>none</stem>.*?<notations>)", lambda opening: opening.group(1) + mark, text, count=1, flags=re.S)
    toolkit = render.load_toolkit(marked.encode())
    assert f'class="{drawn_as}"' in "".join(toolkit.renderToSVG(page + 1) for page in range(toolkit.getPageCount()))


def test_words_sung_on_a_copied_chord_are_not_lost():
    text = (DATA / CLAIR).read_text()
    sung = re.sub(r"(<stem>none</stem>.*?)</note>", lambda note: note.group(1) + '<lyric number="1"><text>La</text></lyric></note>', text, count=1, flags=re.S)
    assert ">La</syl>" in render.load_toolkit(sung.encode()).getMEI()


def test_each_part_is_read_in_its_own_note_unit():
    root = ET.parse(DATA / ROUNDED).getroot()
    upper = root.find("part")
    opening = ET.Element("measure", number="101")
    opening.append(upper.find("measure/attributes"))
    upper.find("measure").remove(opening[0])
    upper.insert(0, opening)
    lower = ET.fromstring(ET.tostring(upper))
    lower.set("id", "P2")
    root.append(lower)
    ET.SubElement(ET.SubElement(root.find("part-list"), "score-part", id="P2"), "part-name").text = "Piano 2"
    for length in [*lower.iter("duration"), *lower.iter("divisions")]:
        length.text = str(int(length.text) * 100)
    index = render.score_index(ET.tostring(root))
    voices = [[(event.onset, event.pitch, event.layer) for event in index.measures[-1].events if event.pitch and event.staff in staves] for staves in ((1, 2, 3), (4, 5, 6))]
    assert voices[0] and voices[0] == voices[1]


def test_a_slur_between_the_staves_does_not_cut_through_the_beams_under_it():
    page, = drawn("local/lost_beams/debussy-pour-le-piano-bars-1-7.musicxml")[0]["card"]
    _, beams = slurs.obstacles(page)
    curves = [tuple(map(float, curve)) for curve in SLUR.findall(page)]
    points = [slurs._bezier(step / 100, *curve) for curve in curves for step in range(101)]
    assert len(curves) > 10
    assert not [(x, y) for x, y in points for beam in beams if (heights := slurs.crossings(beam, x)) and min(heights) < y < max(heights)]


@pytest.mark.parametrize("name", ["slurs/bantock-return-of-spring-openscore.mxl", "local/lost_beams/ravel-barque-bars-36-37.musicxml"])
def test_a_slur_cut_by_a_line_end_stays_beside_its_note(name):
    halves = [(half, [float(number) for number in re.findall(r"-?\d+(?:\.\d+)?", half.group(5))])
              for page in drawn(name)[0]["card"] for half in slurs.HALF.finditer(page)]
    cut = [half.group(4) for half, _ in halves if half.group(4)]
    heights = [abs(numbers[7] - numbers[1]) / slurs.UNIT for half, numbers in halves if (half.group(2) or half.group(4)) in cut]
    assert len(heights) >= 2 and max(heights) < 10


@pytest.mark.parametrize("name", ["awkward/kinkel-op8-5-trennung-reading.musicxml", "movements/choral-songs-02-invalid-page-3.mxl"])
def test_a_slur_or_tie_the_file_writes_twice_is_drawn_once(name):
    assert "slurs or ties drawn twice" not in drawn(name)[1]


def test_sung_eighths_that_only_end_a_beam_keep_their_flags():
    root = ET.fromstring(render.musicxml_text((CORPUS / "monteverdi/madrigal.4.15.mxl").read_bytes()))
    mend_marks(root)
    canto = root.find("part").findall("measure")[9]
    assert [note.findtext("beam") for note in canto.findall("note")] == [None] * 5


def test_the_beam_of_small_notes_ends_with_them_when_their_tuplet_has_no_end():
    score, notes = numbered_notes((CORPUS / "schumann_clara/opus17/movement3.xml").read_bytes())
    score, notes = cut(score, notes, lambda place, number: number == "11")
    page = measure(ours(score, None, None, False) | {"seconds": 0}, in_the_file(score, notes), notes)["card"]
    assert not page["beams added"] and not page["notes read with another length"]
