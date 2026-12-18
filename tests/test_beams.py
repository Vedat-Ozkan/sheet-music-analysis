import copy
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from engine import from_notes, midi_score, piano
from engine.beams import FLAGS, beam_score

DATA = Path(__file__).parent / "data"
SIGNS = {"begin": "(", "continue": "-", "end": ")", "forward hook": ">", "backward hook": "<", None: "."}
NOTE_LISTS = sorted(path.name for path in (DATA / "careful").glob("*.n1"))
MIDI_FILES = sorted(path.name for path in DATA.glob("*mutopia.mid"))
PIANO_SCORES = sorted(path.name for path in (DATA / "piano").glob("*.mxl"))
SCORES = sorted(str(path.relative_to(DATA)) for path in DATA.rglob("*") if path.suffix in (".musicxml", ".mxl")
                and not path.is_relative_to(DATA / "users") and path.name != "musescore-roman-latin1.musicxml")
AGREEMENT_WITH_PRINTED_EDITIONS = {
    "piano/mozart-41.mxl": 0.97,
    "piano/haydn-104.mxl": 0.99,
    "piano/dvorak-9-2.mxl": 0.97,
    "chopin_ballade_op23_pdmx.mxl": 0.98,
    "chopin_nocturne_op9_no2.mxl": 0.96,
    "chopin_nocturne_op9_no2_pdmx.mxl": 0.93,
    "export-mozart-k458.musicxml": 1.0,
    "export-debussy-clair.musicxml": 1.0,
    "pdf_warnings/schubert_die_stadt.mxl": 0.86,
    "tuplet_rests/ave_maria_truth.mxl": 0.87,
}


def musicxml(path):
    data = path.read_bytes()
    if not zipfile.is_zipfile(path):
        return ET.fromstring(data)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return ET.fromstring(archive.read(next(name for name in archive.namelist() if name.endswith("xml") and "META" not in name)))


def beamable(root):
    return [note for note in root.iter("note") if note.findtext("type") in FLAGS and all(
        note.find(tag) is None for tag in ("rest", "chord", "grace", "cue"))]


def beamed_by_us(edition):
    ours = copy.deepcopy(edition)
    for note in ours.iter("note"):
        for beam in note.findall("beam"):
            note.remove(beam)
    beam_score(ours)
    return ours


def beams_of(note):
    return {int(beam.get("number")): beam.text for beam in note.findall("beam")}


def broken_inner_beams(root):
    return [(bar.get("number"), level) for bar in root.iter("measure") for voice in voices_of(bar)
            for note, following in zip(voice, voice[1:]) if beams_of(note).get(1) in ("begin", "continue")
            for level in range(2, min(FLAGS[note.findtext("type")], FLAGS[following.findtext("type")]) + 1)
            if beams_of(note).get(level) not in ("begin", "continue")]


def voices_of(bar):
    voices = {}
    for note in beamable(bar):
        voices.setdefault(note.findtext("voice", "1"), []).append(note)
    return voices.values()


def beamed(meter, *lines):
    page = [f"N1 page=1 div=24 ts={meter} ks=0"]
    for number, line in enumerate(lines, 1):
        length = sum(int(word) * len(notes.split()) for word, notes in line)
        page += [f"m{number} len={length}", "1.1: " + " ".join(f"{word} {notes}" for word, notes in line)]
    root = ET.fromstring(from_notes.score_from_pages(["\n".join(page)]))
    return [tuple("".join(SIGNS[beams_of(note).get(level)] for note in beamable(bar)) for level in (1, 2, 3))
            for bar in root.iter("measure")]


def notes(count, rest_first=False):
    return " ".join((["r"] if rest_first else []) + ["C5"] * count)


@pytest.mark.parametrize("meter,line,expected", [
    ("4/4", [("6", notes(16))], ("(--)" * 4, "(--)" * 4, "." * 16)),
    ("4/4", [("12", notes(8))], ("(--)(--)", "." * 8, "." * 8)),
    ("4/4", [("12", notes(3, True)), ("12", notes(4))], ("(-)(--)", "." * 7, "." * 7)),
    ("4/4", [("12", notes(2)), ("6", notes(4)), ("48", notes(1))], ("()(--)", "..(--)", "." * 6)),
    ("4/4", [("6", notes(3, True)), ("72", notes(1))], ("(-)", "(-)", "...")),
    ("4/4", [("12", notes(1)), ("24", notes(3)), ("12", notes(1))], ("..", "..", "..")),
    ("4/4", [("18", notes(1)), ("6", notes(1)), ("18", notes(1)), ("3", notes(2)), ("48", notes(1))], ("()(-)", ".<.()", "...()")),
    ("4/4", [("6", notes(1)), ("12", notes(1)), ("6", notes(1)), ("72", notes(1))], ("(-)", ">.<", "...")),
    ("4/4", [("8", notes(6)), ("48", notes(1))], ("(-)(-)", "......", "......")),
    ("2/4", [("12", notes(4))], ("()()", "....", "....")),
    ("2/4", [("3", notes(8)), ("24", notes(1))], ("(------)",) * 3),
    ("2/2", [("12", notes(4)), ("6", notes(8))], ("(--)" * 3, "....(--)(--)", "." * 12)),
    ("3/4", [("12", notes(6))], ("(----)", "......", "......")),
    ("3/4", [("36", notes(1)), ("12", notes(3))], (".()", "...", "...")),
    ("3/8", [("6", notes(6))], ("(----)", "(----)", "......")),
    ("6/8", [("12", notes(6))], ("(-)(-)", "......", "......")),
    ("6/8", [("18", notes(1)), ("6", notes(1)), ("12", notes(1)), ("36", notes(1))], ("(-)", ".<.", "...")),
    ("9/8", [("6", notes(6)), ("12", notes(6))], ("(----)(-)(-)", "(----)......", "." * 12)),
    ("12/8", [("12", notes(12))], ("(-)" * 4, "." * 12, "." * 12)),
])
def test_notes_are_beamed_by_the_beats_of_the_time_signature(meter, line, expected):
    assert beamed(meter, line) == [expected]


def test_a_pickup_is_beamed_from_the_beat_it_falls_on():
    page = "N1 page=1 div=4 ts=4/4 ks=0\nm0 len=5\n1.1: 1 C5 2 D5 E5\nm1 len=16\n1.1: 16 C5"
    pickup = ET.fromstring(from_notes.score_from_pages([page])).find(".//measure")
    assert "".join(SIGNS[beams_of(note).get(1)] for note in beamable(pickup)) == ".()"


@pytest.mark.parametrize("name", NOTE_LISTS)
def test_no_careful_reading_breaks_an_inner_beam(name):
    page = (DATA / "careful" / name).read_text()
    root = ET.fromstring(from_notes.score_from_pages([re.sub(r"^N1 (page=\d+ )?", "N1 page=1 ", page)]))
    assert beamable(root) and broken_inner_beams(root) == []


@pytest.mark.parametrize("name", MIDI_FILES)
def test_no_midi_score_breaks_an_inner_beam(name):
    root = ET.fromstring(midi_score.rebuild((DATA / name).read_bytes()))
    assert any(beams_of(note) for note in beamable(root)) and broken_inner_beams(root) == []


@pytest.mark.parametrize("name", PIANO_SCORES)
def test_no_piano_version_breaks_an_inner_beam(name):
    root = ET.fromstring(piano.reduce((DATA / "piano" / name).read_bytes(), (1, 12)))
    assert any(beams_of(note) for note in beamable(root)) and broken_inner_beams(root) == []


@pytest.mark.parametrize("name", SCORES)
def test_no_score_beamed_by_us_has_a_broken_inner_beam(name):
    assert broken_inner_beams(beamed_by_us(musicxml(DATA / name))) == []


@pytest.mark.parametrize("name,least", AGREEMENT_WITH_PRINTED_EDITIONS.items())
def test_our_beams_agree_with_the_editions_own(name, least):
    edition = musicxml(DATA / name)
    ours = beamed_by_us(edition)
    pairs = [beams_of(theirs) == beams_of(our) for theirs, our in zip(beamable(edition), beamable(ours))]
    assert sum(pairs) / len(pairs) >= least
