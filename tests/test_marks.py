import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

import pytest

from engine.broken_marks import mend_marks
from engine.clefs import TIMED_CLEF
from engine.render import load_toolkit, musicxml_text
from engine.score import MEI, XML_ID, ScoreIndex, duration_of
from engine.signs import hidden
from tests.data_files import data_files

DATA = Path(__file__).parent / "data"
SWELL_SIGNS = DATA / "users/piano-shifted-swell-signs.musicxml"
LOUDNESS = re.compile(r"(p{1,4}|f{1,4}|mp|mf)\b")


def scores():
    found = [path for pattern in ("*.musicxml", "*.mxl") for path in data_files(f"**/{pattern}") if path.parent.name != "verovio-crashes"]
    return found + ([] if SWELL_SIGNS in found or not SWELL_SIGNS.exists() else [SWELL_SIGNS])


def faults(score: bytes) -> list[str]:
    root = ET.fromstring(load_toolkit(score).getMEI())
    hairpins, dynamics, found = defaultdict(list), defaultdict(list), []
    for bar, measure in enumerate(root.iter(f"{MEI}measure")):
        for mark in measure:
            side = mark.get("staff"), mark.get("place") or "below"
            at = bar, float(mark.get("tstamp") or 0)
            text = "".join(mark.itertext()).strip()
            if mark.tag == f"{MEI}hairpin" and mark.get("tstamp2"):
                ahead, beat = mark.get("tstamp2").split("m+")
                hairpins[side].append((at, (bar + int(ahead), float(beat)), measure.get("n")))
            elif mark.tag == f"{MEI}dynam" and LOUDNESS.match(text):
                dynamics[side].append(at)
            elif mark.tag == f"{MEI}tempo" and text in ("T", "t"):
                found.append(f"bar {measure.get('n')}: a lone {text} at a tempo change")
    for side, drawn in hairpins.items():
        drawn.sort()
        found += [f"bar {name}: hairpins overlap" for (_, end, name), (start, _, _) in zip(drawn, drawn[1:]) if start < end]
        found += [f"bar {name}: hairpin through a dynamic" for start, end, name in drawn for at in dynamics[side] if start < at < end]
    return found


def unfinished_beams(score: bytes) -> list[str]:
    root = ET.fromstring(musicxml_text(score))
    mend_marks(root)
    found = []
    for part in root.iter("part"):
        still_open: set[str] = set()
        for bar in part.findall("measure"):
            opened = set(still_open)
            for note in bar.findall("note"):
                mark, voice = note.findtext("beam[@number='1']"), note.findtext("voice", "1")
                if mark not in ("begin", "continue", "end") or note.find("grace") is not None or note.find("chord") is not None:
                    continue
                if mark == "continue" and voice not in opened:
                    found.append(f"bar {bar.get('number')}: beam without a beginning in voice {voice}")
                (opened.discard if mark == "end" else opened.add)(voice)
            still_open = opened
    return found


@pytest.mark.parametrize("path", scores(), ids=lambda path: path.name)
def test_hairpins_keep_apart_and_no_tempo_marker_is_printed(path):
    assert faults(path.read_bytes()) == []


@pytest.mark.parametrize("path", scores(), ids=lambda path: path.name)
def test_no_beam_goes_on_from_nothing(path):
    assert unfinished_beams(path.read_bytes()) == []


@pytest.fixture(scope="module")
def swell_signs():
    if not SWELL_SIGNS.exists():
        pytest.skip("the user's file is not on this machine")
    return load_toolkit(SWELL_SIGNS.read_bytes()).getMEI()


def bar(mei: str, name: str) -> ET.Element:
    return next(measure for measure in ET.fromstring(mei).iter(f"{MEI}measure") if measure.get("n") == name)


@pytest.mark.parametrize("name, hairpins", [
    ("34", [("dim", "2", "1m+1.5")]), ("35", [("cres", "1.5", "0m+4")]), ("37", [("cres", "1.5", "1m+1.5")]),
    ("41", [("cres", "1.5", "0m+4")]), ("42", [("dim", "2", "0m+3")]), ("49", [("cres", "1", "0m+4")]),
    ("55", [("cres", "1", "0m+4")]), ("65", [("cres", "1", "0m+4")]), ("72", [("dim", "1", "1m+4")]), ("104", [("dim", "1", "0m+4")]),
])
def test_hairpins_with_shifted_ends_stop_where_the_print_stops(swell_signs, name, hairpins):
    assert [(mark.get("form"), mark.get("tstamp"), mark.get("tstamp2")) for mark in bar(swell_signs, name).iter(f"{MEI}hairpin")] == hairpins


@pytest.mark.parametrize("name, length", [("27", 6), ("68", 12)])
def test_run_shared_by_the_hands_has_one_beam(swell_signs, name, length):
    measure = bar(swell_signs, name)
    spans = [(beam.get("startid")[1:], beam.get("endid")[1:]) for beam in measure.iter(f"{MEI}beamSpan")]
    shared = []
    for layer in measure.iter(f"{MEI}layer"):
        notes = [note for note in layer.iter() if note.tag in (f"{MEI}note", f"{MEI}chord") and note.get("dur")]
        ids = [note.get(XML_ID) for note in notes]
        beams = [[note for note in beam.iter() if note in notes] for beam in layer.iter(f"{MEI}beam")]
        beams += [notes[ids.index(first):ids.index(last) + 1] for first, last in spans if first in ids and last in ids]
        shared += [len(beam) for beam in beams if len({note.get("staff") for note in beam}) == 2]
    assert shared == [length]


def test_tempo_markers_go_and_their_tempo_stays(swell_signs):
    tempos = [float(mark.get("midi.bpm")) for name in ("24", "25", "26", "28", "29") for mark in bar(swell_signs, name).iter(f"{MEI}tempo")]
    assert tempos == [85.5, 87.5, 100, 107, 110]


def test_dashes_follow_their_word_up_to_the_next_dynamic(swell_signs):
    words = {name: [(mark.get("place"), mark.get("extender"), mark.get("tstamp2")) for mark in bar(swell_signs, name) if mark.get("extender")]
             for name in ("30", "38", "57", "59")}
    assert words == {"30": [("below", "true", "1m+4")], "38": [("below", "true", "2m+4")],
                     "57": [("below", "true", "1m+4")], "59": [("below", "true", "0m+4")]}
    assert "<bracketSpan" not in swell_signs


def test_a_word_joined_to_a_loudness_sign_keeps_its_dashes():
    mei = load_toolkit((DATA / "hidden_keys/holmes-le-ruban-rose-openscore.mxl").read_bytes()).getMEI()
    lines = {name: [(" ".join("".join(mark.itertext()).split()), mark.get("tstamp2")) for mark in bar(mei, name) if mark.get("extender") and mark.get("staff") == "2"]
             for name in ("40", "122")}
    assert lines == {"40": [("p molto rall.", "1m+5")], "122": [("p molto rall.", "2m+5")]}


STAVES_DO_NOT_LINE_UP = {"schubert_die_stadt_audiveris.musicxml"}
PERCUSSION_CLEF_SET_BY_MISTAKE = {"mozart-k465-ii-bars-52-60-openscore.musicxml", "faure-op121-iii-bars-35-36-59-60-openscore.musicxml", "mozart-k465-minuet-trio-and-start-of-the-finale-openscore.mxl"}
CLEF_IMPORTED_ON_THE_OTHER_STAFF = {"ravel-oiseaux-tristes-scan-verovio-crashed-beam-setting0.mxl"}


def clef_of_each_note(bars) -> dict[tuple, str]:
    in_force, read = {}, {}
    for number, (clefs, notes) in enumerate(bars):
        clefs.sort(key=lambda clef: clef[1])
        for staff, time in notes:
            before = [sign for on, at, sign in clefs if on == staff and at <= time]
            read[number, staff, time] = before[-1] if before else in_force.get(staff)
        in_force.update((staff, sign) for staff, _, sign in clefs)
    return read


def written_bars(part: ET.Element, staves_above: int):
    divisions = Fraction(1)
    for bar in part.findall("measure"):
        time, clefs, notes = Fraction(0), [], []
        for element in bar:
            divisions = Fraction(element.findtext("divisions") or divisions)
            length = Fraction(element.findtext("duration") or 0) / divisions
            clefs += [(staves_above + int(clef.get("number", 1)), time, clef.findtext("sign")) for clef in element.findall("clef")]
            if element.tag == "note" and (element.find("chord") is not None or element.find("grace") is not None):
                continue
            if element.find("pitch") is not None and not hidden(element):
                notes.append((staves_above + int(element.findtext("staff") or 1), time))
            time += -length if element.tag == "backup" else length
        yield clefs, notes


def drawn_bars(mei: str):
    index = ScoreIndex(mei)
    events = {event.id: event for measure in index.measures for event in measure.events}
    starting = [(int(staff.get("n")), Fraction(0), clef.get("shape")) for staff in ET.fromstring(mei).iter(f"{MEI}staffDef") for clef in staff.iter(f"{MEI}clef")]
    unit = index.ppq
    for measure in ET.fromstring(mei).iter():
        if measure.tag in (f"{MEI}scoreDef", f"{MEI}staffDef"):
            unit = int(measure.get("ppq", unit))
        if measure.tag != f"{MEI}measure":
            continue
        clefs, notes, starting = starting, [], []
        shapes = {clef.get(XML_ID): clef.get("shape") for clef in measure.iter(f"{MEI}clef") if clef.get("shape")}
        for staff in measure.findall(f"{MEI}staff"):
            for layer in staff.findall(f"{MEI}layer"):
                end, waiting = Fraction(0), []
                for element in layer.iter():
                    event = events.get(element.get(XML_ID))
                    if element.tag == f"{MEI}clef" and element.get("shape"):
                        timed = TIMED_CLEF.fullmatch(element.get("sameas", element.get(XML_ID, "")).lstrip("#"))
                        waiting.append((int(staff.get("n")), element.get("shape"), Fraction(int(timed[2]), int(timed[3])) if timed and timed[2] != "0" else Fraction(10**6)))
                    elif element.tag == f"{MEI}space" or (event and not element.get("grace")):
                        at = event.onset if event else end
                        clefs += [(number, at, sign) for number, sign, _ in waiting]
                        waiting, end = [], at + (event.duration if event else duration_of(element, unit))
                        if event and event.pitch:
                            notes.append((int(element.get("staff") or event.staff), at))
                clefs += [(number, at, sign) for number, sign, at in waiting]
            carried_on = [shapes.get(clef.get("sameas", "")[1:], clef.get("shape")) for clef in staff.iter(f"{MEI}clef")]
            clefs += [(int(staff.get("n")), Fraction(10**7), sign) for sign in carried_on[-1:] if sign]
        yield clefs, notes


@pytest.mark.parametrize("path", scores(), ids=lambda path: path.name)
def test_every_note_is_read_in_the_clef_of_the_file(path):
    if path.name in STAVES_DO_NOT_LINE_UP | CLEF_IMPORTED_ON_THE_OTHER_STAFF:
        pytest.skip("the engraver's import changes the staves of this scan reading")
    if path.name in PERCUSSION_CLEF_SET_BY_MISTAKE:
        pytest.skip("the clef of the file is a slip, see test_clefs")
    written, staves = {}, 0
    for part in ET.fromstring(musicxml_text(path.read_bytes())).findall("part"):
        written.update(clef_of_each_note(written_bars(part, staves)))
        staves += max([int(count.text) for count in part.iter("staves")], default=1)
    drawn = clef_of_each_note(drawn_bars(load_toolkit(path.read_bytes()).getMEI()))
    assert [(place, written[place], sign) for place, sign in drawn.items() if written.get(place, sign) not in (sign, None)] == []


BRAHMS = DATA / "export-brahms-118-2.musicxml"


def brahms() -> tuple[ET.Element, list[ET.Element]]:
    root = ET.parse(BRAHMS).getroot()
    bars = root.find("part").findall("measure")
    for measure in bars:
        for direction in measure.findall("direction"):
            measure.remove(direction)
    return root, bars


def mark(measure: ET.Element, inside: str, *, staff: int = 1, side: str = "below", offset: int = 0, beat: int = 1) -> None:
    direction = ET.fromstring(f'<direction placement="{side}" id="mark-{measure.get("number")}-{staff}-{beat}-{len(measure)}"><direction-type>{inside}</direction-type>'
                              f"<offset>{offset + 12 * (beat - 1)}</offset><staff>{staff}</staff></direction>")
    measure.insert(next(place for place, element in enumerate(measure) if element.tag == "note"), direction)


def wedge(kind: str, number: int) -> str:
    return f'<wedge type="{kind}" number="{number}"/>'


def drawn(root: ET.Element) -> str:
    return load_toolkit(ET.tostring(root)).getMEI()


def hairpins(mei: str) -> list[tuple]:
    return [(measure.get("n"), hairpin.get("staff"), hairpin.get("tstamp"), hairpin.get("tstamp2"))
            for measure in ET.fromstring(mei).iter(f"{MEI}measure") for hairpin in measure.iter(f"{MEI}hairpin")]


@pytest.mark.parametrize("beside", ['<bracket type="start" number="2" line-type="dashed" line-end="none"/>', "<words>rit.</words>"])
def test_a_dashed_line_that_could_belong_elsewhere_is_left_alone(beside):
    root, bars = brahms()
    mark(bars[2], '<bracket type="start" number="1" line-type="dashed" line-end="none"/>', side="above", beat=3)
    mark(bars[2], beside, side="above", beat=3)
    mark(bars[2], "<words>cresc.</words>", beat=3)
    mark(bars[3], '<bracket type="stop" number="1" line-type="dashed" line-end="none"/>', side="above", beat=2)
    mark(bars[3], '<bracket type="stop" number="2" line-type="dashed" line-end="none"/>', side="above", beat=2)
    mei = drawn(root)
    assert "extender=" not in mei and "<bracketSpan" in mei


def test_hairpins_that_alternate_between_staves_keep_their_ends():
    root, bars = brahms()
    for start in (4, 3, 2, 1):
        hand = 2 - start % 2
        mark(bars[start], wedge("crescendo", hand), staff=hand)
        mark(bars[start + 2], wedge("stop", hand), staff=hand)
    assert sorted(hairpins(drawn(root))) == [(str(start), str(2 - start % 2), "1", "2m+1") for start in (1, 2, 3, 4)]


def test_marks_beside_a_spare_stop_stay():
    root, bars = brahms()
    for start in (1, 2, 3, 4, 5):
        mark(bars[start], wedge("crescendo", 2 - start % 2))
    for stop in (3, 4, 5, 6):
        mark(bars[stop], wedge("stop", 2 - stop % 2))
    mark(bars[7], f'{wedge("stop", 1)}</direction-type><direction-type><dynamics><ff/></dynamics>')
    mei = drawn(root)
    assert [(start, end) for start, _, _, end in hairpins(mei)] == [(str(start), "1m+1") for start in (1, 2, 3, 4, 5)]
    assert "ff" in "".join(bar(mei, "7").itertext())


def test_an_unreadable_offset_does_not_stop_the_score():
    root, _ = brahms()
    expected = len(ScoreIndex(drawn(root)).measures)
    mark(root.find("part").findall("measure")[3], "<dynamics><p/></dynamics>")
    mark(root.find("part").findall("measure")[4], wedge("crescendo", 1))
    for offset in root.iter("offset"):
        offset.text = "?"
    assert len(ScoreIndex(drawn(root)).measures) == expected


def beams(mei: str, name: str) -> list[int]:
    return [len(list(beam.iter(f"{MEI}note"))) for beam in bar(mei, name).iter(f"{MEI}beam")]


@pytest.mark.parametrize("repeat", [False, True])
def test_beams_parted_by_a_long_note_or_a_repeat_do_not_join(repeat):
    root, bars = brahms()
    before = drawn(root)
    ends = [[note for note in measure.findall("note") if note.findtext("voice") == "1" and note.find("beam") is not None] for measure in bars[:2]]
    if repeat:
        for note in [note for note in bars[1].findall("note") if note.findtext("voice") == "1"][:2]:
            bars[1].remove(note)
        bars[1].insert(0, ET.fromstring("<forward><duration>24</duration></forward>"))
        bars[0].append(ET.fromstring('<barline location="right"><repeat direction="backward"/></barline>'))
    ends[0][-1].find("beam").text = ends[1][0].find("beam").text = "continue"
    after = drawn(root)
    assert [beams(after, name) for name in ("0", "1")] == [beams(before, name) for name in ("0", "1")]


def test_a_hairpin_from_before_the_first_beat_ends_after_it_begins():
    root, bars = brahms()
    mark(bars[0], wedge("crescendo", 1), offset=-6)
    mark(bars[0], wedge("stop", 1), offset=6)
    mark(bars[0], "<dynamics><p/></dynamics>")
    assert hairpins(drawn(root)) == [("0", "1", "0.5", "0m+1")]


def test_a_hairpin_reaches_the_note_where_the_next_begins():
    mei = load_toolkit((DATA / "hairpins/schumann-op41-1-bar-11.musicxml").read_bytes()).getMEI()
    assert hairpins(mei) == [("11", "1", "1", "0m+1.5"), ("11", "1", "1.5", "0m+2")]


def test_a_hairpin_does_not_end_before_the_bar_of_a_dynamic_with_an_impossible_offset():
    root = ET.parse(DATA / "verovio-crashes/webern-op3-2-bars-2-3.musicxml").getroot()
    first, second = root.findall("part")[1].findall("measure")
    stop = next(element for element in first.findall("direction") if element.find("direction-type/wedge[@type='stop'][@number='2']") is not None)
    first.remove(stop)
    second.insert(list(second).index(second.find("note")) + 1, stop)
    assert ("2", "2", "2.25", "1m+0") in hairpins(load_toolkit(ET.tostring(root)).getMEI())


def test_a_swell_of_one_bar_shows_both_halves():
    root, bars = brahms()
    mark(bars[1], wedge("crescendo", 1))
    mark(bars[1], wedge("diminuendo", 2))
    mark(bars[2], wedge("stop", 1))
    mark(bars[2], wedge("stop", 2))
    assert hairpins(drawn(root)) == [("1", "1", "1", "0m+2.5"), ("1", "1", "2.5", "1m+1")]


@pytest.mark.parametrize("parts", [slice(None), slice(1, None)], ids=["every part", "all but the first part"])
def test_clefs_keep_their_place_when_the_time_unit_changes(parts):
    root = ET.fromstring(musicxml_text(next(DATA.rglob("schubert_die_stadt.mxl")).read_bytes()))
    shown = [re.findall(r"<(clef|note|rest|space)\b", measure) for measure in drawn(root).split("</measure>")]
    for part in root.findall("part"):
        bars = part.findall("measure")
        finer = 4 if part in root.findall("part")[parts] else 1
        divisions = int(next(part.iter("divisions")).text) * finer
        for length in [length for measure in bars[1:] for tag in ("duration", "offset") for length in measure.iter(tag)]:
            length.text = str(int(length.text) * finer)
        bars[1].insert(0, ET.fromstring(f"<attributes><divisions>{divisions}</divisions></attributes>"))
    assert [re.findall(r"<(clef|note|rest|space)\b", measure) for measure in drawn(root).split("</measure>")] == shown


def test_hairpins_on_the_other_side_keep_their_ends():
    root, bars = brahms()
    for start in (4, 3, 2, 1):
        mark(bars[start], wedge("crescendo", start), side="above" if start == 1 else "below")
        mark(bars[start + 2], wedge("stop", start))
        next(direction for direction in bars[start + 2].findall("direction") if direction.find("direction-type/wedge[@type='stop']") is not None).attrib.pop("placement")
    assert ("1", "1", "1", "2m+1") in hairpins(drawn(root))


def test_a_beam_over_a_barline_stays_when_the_hands_share_a_voice_number():
    root, bars = brahms()
    for measure in bars[3:]:
        root.find("part").remove(measure)
    for place, measure in enumerate(bars[1:3]):
        for element in list(measure):
            if element.tag != "attributes":
                measure.remove(element)
        notes = "".join(f"<note><pitch><step>C</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>eighth</type><staff>1</staff>"
                        f"{'<beam>' + beam + '</beam>' if beam else ''}</note>" for beam in (["", "", "", "", "", "begin"], ["end", "", "", "", "", ""])[place])
        measure.extend(ET.fromstring(f"<bar>{notes}<backup><duration>36</duration></backup><note><pitch><step>C</step><octave>3</octave></pitch>"
                                     "<duration>36</duration><voice>1</voice><type>half</type><dot/><staff>2</staff></note></bar>"))
    assert not mend_marks(root)


def changes_of_clef() -> tuple[ET.Element, list[list[str]]]:
    root = ET.fromstring(musicxml_text(next(DATA.rglob("schubert_die_stadt.mxl")).read_bytes()))
    return root, signs_in_order(root)


def signs_in_order(root: ET.Element) -> list[list[str]]:
    return [re.findall(r"<(clef|note|rest|space)\b", measure) for measure in drawn(root).split("</measure>")]


def test_clefs_keep_their_place_when_the_time_unit_changes_inside_the_bar():
    root, shown = changes_of_clef()
    for part in root.findall("part"):
        divisions = int(next(part.iter("divisions")).text) * 4
        finer = False
        for measure in part.findall("measure")[1:]:
            elements = list(measure)
            clef = next((place for place, element in enumerate(elements) if element.find("clef") is not None and any(e.tag == "note" for e in elements[:place])), None)
            for place, element in enumerate(elements):
                if place == clef and not finer:
                    element.insert(0, ET.fromstring(f"<divisions>{divisions}</divisions>"))
                    finer = True
                for length in [length for tag in ("duration", "offset") for length in element.iter(tag)] if finer else []:
                    length.text = str(int(length.text) * 4)
    assert signs_in_order(root) == shown


def test_a_note_named_like_a_timed_clef_changes_nothing():
    root, shown = changes_of_clef()
    for place, note in enumerate(root.iter("note")):
        note.set("id", f"clef-{place + 1}-at-1-1-per-{place % 2}")
    assert signs_in_order(root) == shown


@pytest.mark.parametrize("name, bar, expected", [
    ("piano/dvorak-9-2.mxl", "24", 7),
    ("triplet_hensel.musicxml", "35", 0),
])
def test_hairpins_whose_length_the_file_does_not_give_are_left_out_and_the_others_drawn(name, bar, expected):
    toolkit = load_toolkit((DATA / name).read_bytes())
    ends = [end for measure, _, _, end in hairpins(toolkit.getMEI()) if measure == bar]
    pages = "".join(toolkit.renderToSVG(page) for page in range(1, toolkit.getPageCount() + 1))
    signs = [mark.get(XML_ID) for measure in ET.fromstring(toolkit.getMEI()).iter(f"{MEI}measure") if measure.get("n") == bar for mark in measure.iter(f"{MEI}hairpin")]
    assert None not in ends
    assert [bool(re.search(rf'id="{sign}"[^>]*>\s*<polyline', pages)) for sign in signs] == [True] * expected


def test_a_hairpin_without_an_end_reaches_the_next_loudness_sign_of_its_staff_in_the_bar():
    root, bars = brahms()
    mark(bars[1], "<dynamics><p/></dynamics>", beat=3)
    mark(bars[1], "<dynamics><f/></dynamics>", beat=2, staff=2)
    mark(bars[1], wedge("crescendo", 1))
    mark(bars[2], wedge("stop", 2), beat=3)
    mark(bars[2], wedge("diminuendo", 2), beat=2)
    mark(bars[2], wedge("crescendo", 1))
    mark(bars[3], wedge("crescendo", 1))
    mark(bars[4], "<dynamics><p/></dynamics>")
    assert sorted(hairpins(drawn(root))) == [("1", "1", "1", "0m+3"), ("2", "1", "1", "0m+2"), ("2", "1", "2", "0m+3")]
