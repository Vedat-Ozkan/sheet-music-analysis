import re
from pathlib import Path

import pytest

from engine import annotate, render
from engine.annotations import AnnotationList
from engine.score import ScoreIndex

DATA = Path(__file__).parent / "data"
THREE_STAVES = DATA / "hidden_staves/written-by-us-third-staff-bars-78-85.musicxml"
CHOPIN = DATA / "chopin_nocturne_op9_no2.mxl"
DVORAK = DATA / "piano" / "dvorak-9-2.mxl"
DEBUSSY = DATA / "part_metres" / "debussy-le-jet-d-eau-openscore.mxl"
HOLMES = DATA / "slurs/holmes-viens-bar-50.musicxml"
NACHTZAUBER = DATA / "lost_beams/wolf-nachtzauber-bars-23-24.musicxml"
ISLE_JOYEUSE = DATA / "local/lost_beams/debussy-isle-joyeuse-bars-188-189.musicxml"


@pytest.fixture(autouse=True)
def nothing_kept():
    render._repairs.clear()
    yield
    render._repairs.clear()


def repairs_counted(monkeypatch) -> list[str]:
    repaired, repair = [], render._importable
    monkeypatch.setattr(render, "_importable", lambda text: repaired.append(text) or repair(text))
    return repaired


def sounds(score: bytes) -> list[tuple]:
    index = ScoreIndex(render.load_toolkit(score, render.UNDRAWN).getMEI())
    return [(measure.number, event.id, event.onset, event.duration, event.pitch, event.staff) for measure in index.measures for event in measure.events]


def beams_over_bar_lines(score: bytes) -> list[str]:
    return [re.sub(r'xml:id="[^"]*"', "", span) for span in re.findall(r"<beamSpan\b[^>]*>", render.load_toolkit(score, render.UNDRAWN).getMEI())]


def test_a_file_read_again_is_not_repaired_again_and_gives_the_same_notes(monkeypatch):
    repaired = repairs_counted(monkeypatch)
    score = THREE_STAVES.read_bytes()
    first, again = sounds(score), sounds(score)
    assert len(repaired) == 1
    assert first == again and first


@pytest.mark.parametrize("path, spans", [(NACHTZAUBER, 2), (ISLE_JOYEUSE, 3)])
def test_a_score_drawn_from_the_kept_repair_has_the_same_beams_over_bar_lines(monkeypatch, path, spans):
    repaired = repairs_counted(monkeypatch)
    score = path.read_bytes()
    first, again = beams_over_bar_lines(score), beams_over_bar_lines(score)
    assert len(repaired) == 1
    assert first == again and len(first) == spans


@pytest.mark.parametrize("path, bars, lines, ties, slurs, long_beams, own_keys, own_metres", [
    (DVORAK, (44, 51), False, True, False, False, True, False),
    (DEBUSSY, (1, 8), True, True, False, False, False, True),
    (HOLMES, (50, 50), False, True, True, False, False, False),
    (NACHTZAUBER, (23, 24), False, True, False, True, False, False),
    (ISLE_JOYEUSE, (188, 189), False, False, False, True, False, False),
])
def test_a_drawing_leaves_the_kept_repair_as_a_new_repair_would_be(path, bars, lines, ties, slurs, long_beams, own_keys, own_metres):
    score = path.read_bytes()
    annotate.render(score, AnnotationList(annotations=[]), measures=bars, view="clean", key=True).print_pages()
    assert list(render._repairs) == [score]
    text = render.musicxml_text(score)
    kept = render._repair_kept(score, text)
    assert kept == render._importable(text)
    assert [bool(values) for values in kept[1:]] == [lines, ties, slurs, long_beams, own_keys, own_metres]


def test_another_file_gets_its_own_repair(monkeypatch):
    repaired = repairs_counted(monkeypatch)
    ours, chopin = sounds(THREE_STAVES.read_bytes()), sounds(CHOPIN.read_bytes())
    assert len(repaired) == 2 and ours != chopin
    assert sounds(THREE_STAVES.read_bytes()) == ours and len(repaired) == 2


def test_no_more_repairs_are_kept_than_the_limit_by_number(monkeypatch):
    monkeypatch.setattr(render, "KEPT_REPAIRS", 1)
    repaired = repairs_counted(monkeypatch)
    for path in (THREE_STAVES, CHOPIN, THREE_STAVES):
        render.load_toolkit(path.read_bytes(), render.UNDRAWN)
    assert len(repaired) == 3 and len(render._repairs) == 1


def test_a_repair_larger_than_the_limit_by_size_is_not_kept(monkeypatch):
    monkeypatch.setattr(render, "KEPT_REPAIR_BYTES", 1024 * 1024)
    render.load_toolkit(DEBUSSY.read_bytes(), render.UNDRAWN)
    assert not render._repairs
    render.load_toolkit(CHOPIN.read_bytes(), render.UNDRAWN)
    assert len(render._repairs) == 1
