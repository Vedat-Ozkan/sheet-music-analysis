import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

import pytest

from engine.broken_marks import mend_marks
from engine.render import load_toolkit, musicxml_text
from engine.score import MEI, XML_ID, ScoreIndex, duration_of

DATA = Path(__file__).parent / "data"
LENTE = DATA / "users/la-plus-que-lente.musicxml"
LOUDNESS = re.compile(r"(p{1,4}|f{1,4}|mp|mf)\b")


def scores():
    found = [path for pattern in ("*.musicxml", "*.mxl") for path in sorted(DATA.rglob(pattern)) if path.parent.name != "verovio-crashes"]
    return found + ([] if LENTE in found or not LENTE.exists() else [LENTE])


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
def lente():
    if not LENTE.exists():
        pytest.skip("the user's file is not on this machine")
    return load_toolkit(LENTE.read_bytes()).getMEI()


def bar(mei: str, name: str) -> ET.Element:
    return next(measure for measure in ET.fromstring(mei).iter(f"{MEI}measure") if measure.get("n") == name)


@pytest.mark.parametrize("name, hairpins", [
    ("34", [("dim", "2", "1m+1")]), ("35", [("cres", "1.5", "0m+4")]), ("37", [("cres", "1.5", "1m+1.5")]),
    ("41", [("cres", "1.5", "0m+4")]), ("42", [("dim", "2", "0m+3")]), ("49", [("cres", "1", "0m+4")]),
    ("55", [("cres", "1", "0m+4")]), ("65", [("cres", "1", "0m+4")]), ("72", [("dim", "1", "1m+4")]), ("104", [("dim", "1", "0m+4")]),
])
def test_hairpins_with_shifted_ends_stop_where_the_print_stops(lente, name, hairpins):
    assert [(mark.get("form"), mark.get("tstamp"), mark.get("tstamp2")) for mark in bar(lente, name).iter(f"{MEI}hairpin")] == hairpins


@pytest.mark.parametrize("name, length", [("27", 6), ("68", 12)])
def test_run_shared_by_the_hands_has_one_beam(lente, name, length):
    measure = bar(lente, name)
    spans = [(beam.get("startid")[1:], beam.get("endid")[1:]) for beam in measure.iter(f"{MEI}beamSpan")]
    shared = []
    for layer in measure.iter(f"{MEI}layer"):
        notes = [note for note in layer.iter() if note.tag in (f"{MEI}note", f"{MEI}chord") and note.get("dur")]
        ids = [note.get(XML_ID) for note in notes]
        beams = [[note for note in beam.iter() if note in notes] for beam in layer.iter(f"{MEI}beam")]
        beams += [notes[ids.index(first):ids.index(last) + 1] for first, last in spans if first in ids and last in ids]
        shared += [len(beam) for beam in beams if len({note.get("staff") for note in beam}) == 2]
    assert shared == [length]


def test_tempo_markers_go_and_their_tempo_stays(lente):
    tempos = [float(mark.get("midi.bpm")) for name in ("24", "25", "26", "28", "29") for mark in bar(lente, name).iter(f"{MEI}tempo")]
    assert tempos == [85.5, 87.5, 100, 107, 110]


def test_dashes_follow_their_word_up_to_the_next_dynamic(lente):
    words = {name: [(mark.get("place"), mark.get("extender"), mark.get("tstamp2")) for mark in bar(lente, name) if mark.get("extender")]
             for name in ("30", "38", "57", "59")}
    assert words == {"30": [("below", "true", "1m+4")], "38": [("below", "true", "2m+4")],
                     "57": [("below", "true", "1m+4")], "59": [("below", "true", "0m+4")]}
    assert "<bracketSpan" not in lente


STAVES_DO_NOT_LINE_UP = {"schubert_die_stadt_audiveris.musicxml"}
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
            if element.find("pitch") is not None:
                notes.append((staves_above + int(element.findtext("staff") or 1), time))
            time += -length if element.tag == "backup" else length
        yield clefs, notes


def drawn_bars(mei: str):
    index = ScoreIndex(mei)
    events = {event.id: event for measure in index.measures for event in measure.events}
    starting = [(int(staff.get("n")), Fraction(0), clef.get("shape")) for staff in ET.fromstring(mei).iter(f"{MEI}staffDef") for clef in staff.iter(f"{MEI}clef")]
    for measure in ET.fromstring(mei).iter(f"{MEI}measure"):
        clefs, notes, starting = starting, [], []
        shapes = {clef.get(XML_ID): clef.get("shape") for clef in measure.iter(f"{MEI}clef") if clef.get("shape")}
        for staff in measure.findall(f"{MEI}staff"):
            for layer in staff.findall(f"{MEI}layer"):
                end, waiting = Fraction(0), []
                for element in layer.iter():
                    event = events.get(element.get(XML_ID))
                    if element.tag == f"{MEI}clef" and element.get("shape"):
                        waiting.append((int(staff.get("n")), element.get("shape")))
                    elif element.tag == f"{MEI}space" or (event and not element.get("grace")):
                        at = event.onset if event else end
                        clefs += [(number, at, sign) for number, sign in waiting]
                        waiting, end = [], at + (event.duration if event else duration_of(element, index.ppq))
                        if event and event.pitch:
                            notes.append((int(element.get("staff") or event.staff), event.onset))
                clefs += [(number, Fraction(10**6), sign) for number, sign in waiting]
            carried_on = [shapes.get(clef.get("sameas", "")[1:], clef.get("shape")) for clef in staff.iter(f"{MEI}clef")]
            clefs += [(int(staff.get("n")), Fraction(10**7), sign) for sign in carried_on[-1:] if sign]
        yield clefs, notes


@pytest.mark.parametrize("path", scores(), ids=lambda path: path.name)
def test_every_note_is_read_in_the_clef_of_the_file(path):
    if path.name in STAVES_DO_NOT_LINE_UP | CLEF_IMPORTED_ON_THE_OTHER_STAFF:
        pytest.skip("the engraver's import changes the staves of this scan reading")
    written, staves = {}, 0
    for part in ET.fromstring(musicxml_text(path.read_bytes())).findall("part"):
        written.update(clef_of_each_note(written_bars(part, staves)))
        staves += max([int(count.text) for count in part.iter("staves")], default=1)
    drawn = clef_of_each_note(drawn_bars(load_toolkit(path.read_bytes()).getMEI()))
    assert [(place, written[place], sign) for place, sign in drawn.items() if written.get(place, sign) not in (sign, None)] == []
