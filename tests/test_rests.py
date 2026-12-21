from pathlib import Path
from statistics import median

import pytest

from engine import stacked_voices
from engine.annotate import ANNOTATED_OPTIONS, render
from engine.annotations import AnnotationList
from engine.overlay import PageLayout
from engine.render import load_toolkit
from engine.rests import shared_staves
from engine.stacked_voices import stacked
from engine.score import ScoreIndex

DATA = Path(__file__).parent / "data"
DEBUSSY = "users/la-plus-que-lente.musicxml"
SCORES = sorted({str(path.relative_to(DATA)) for path in DATA.rglob("*") if path.suffix in (".musicxml", ".mxl")
                 and not path.name.startswith("part_writing") and not path.is_relative_to(DATA / "verovio-crashes")} | {DEBUSSY})
BEAM_FOLLOWS_THE_REST = "ravel-oiseaux-tristes-scan-verovio-crashed-beam-setting0.mxl"
TOUCH = 20
A_1024TH_NOTE = 1 / 256


def read(name):
    path = DATA / name
    if not path.exists():
        pytest.skip(f"{name} is kept out of the repository")
    return path.read_bytes()


def drawn_pages(monkeypatch, data, annotations, measures=None):
    layouts = []
    init = PageLayout.__init__

    def watch(layout, svg, index):
        layout.source = svg
        init(layout, svg, index)
        layouts.append(layout)

    monkeypatch.setattr(PageLayout, "__init__", watch)
    engraving = render(data, AnnotationList.model_validate({"annotations": annotations}), measures=measures)
    return layouts[-engraving.page_count:]


@pytest.mark.parametrize("name", SCORES)
def test_rests_stand_clear_of_the_other_voices_notes(name, monkeypatch, request):
    if name == BEAM_FOLLOWS_THE_REST:
        request.applymarker(pytest.mark.xfail(reason="a wrongly read voice holds the rest under its neighbour's beam, which moves with it", strict=True))
    touching = []
    for number, layout in enumerate(drawn_pages(monkeypatch, read(name), []), 1):
        for staff in shared_staves(layout.source):
            for voice in staff.voices:
                others = [box for other in staff.voices if other is not voice for box in other.drawn]
                touching += [(number, rest.id) for rest in voice.rests if any(rest.box.meets(box, -TOUCH / 2) for box in others)]
    assert not touching


@pytest.mark.parametrize("name, bars, floor", [(DEBUSSY, (1, 75), 300), ("chopin_nocturne_op9_no2.mxl", (1, 34), 300), ("triplet_hensel.musicxml", (1, 24), 300),
                                               ("movements/choral-songs-02-invalid-page-1.mxl", (16, 40), 100)])
def test_systems_stand_close_with_their_labels_clear(name, bars, floor, monkeypatch):
    data = read(name)
    numbers = [measure.number for measure in ScoreIndex(load_toolkit(data).getMEI()).measures if bars[0] <= measure.number <= bars[1]]
    marks = [{"type": "harmony", "at": {"measure": bar, "beat": 1}, "label": "V", "key": "C"} for bar in numbers]
    marks.append({"type": "region", "start": {"measure": numbers[0]}, "end": {"measure": numbers[-1]}, "label": "a"})
    gaps = [lower.top() - upper.bottom() for layout in drawn_pages(monkeypatch, data, marks, (numbers[0], numbers[-1]))
            for upper, lower in zip(layout.systems, layout.systems[1:])]
    assert min(gaps) > floor and median(gaps) < 540, gaps


@pytest.mark.parametrize("name", SCORES)
def test_a_longer_note_on_its_own_stands_clear_of_the_shorter_one_beside_it(name, monkeypatch):
    index = ScoreIndex(load_toolkit(read(name)).getMEI())
    events = {event.id: event for measure in index.measures for event in measure.events if event.pitch}
    assert not [(number, one.id) for number, layout in enumerate(drawn_pages(monkeypatch, read(name), []), 1) for one, _ in stacked(layout.source, events)]


def sounding(toolkit):
    starts, times = {}, {}
    for moment in toolkit.renderToTimemap():
        starts |= dict.fromkeys(moment.get("on", []), moment["qstamp"])
        times |= {id: (starts[id], moment["qstamp"]) for id in moment.get("off", []) if id in starts}
    return times


@pytest.mark.parametrize("name", SCORES)
def test_a_note_set_aside_starts_a_moment_late_and_every_other_note_keeps_its_time(name):
    toolkit = load_toolkit(read(name), ANNOTATED_OPTIONS)
    before = sounding(toolkit)
    stacked_voices.part(toolkit, toolkit.loadData, ScoreIndex(toolkit.getMEI()))
    after = sounding(toolkit)
    moved = {id: (after[id][0] - start, after[id][1] - end) for id, (start, end) in before.items()
             if not any(after[id] == pytest.approx((start + late, end)) for late in (0, A_1024TH_NOTE))}
    assert not moved


def test_a_rest_with_room_stays_inside_the_staff(monkeypatch):
    layouts = drawn_pages(monkeypatch, read(DEBUSSY), [], (4, 4))
    upper = next(staff for staff in shared_staves(layouts[0].source))
    rest = min((rest for voice in upper.voices for rest in voice.rests), key=lambda rest: rest.box.top)
    assert upper.bottom_line - 4 * 180 <= rest.box.middle <= upper.bottom_line - 180


def test_voices_of_a_staff_that_rest_together_for_the_same_time_show_one_rest(monkeypatch):
    from engine.from_notes import score_from_pages
    page = ("N1 page=1 div=4 ts=3/4 ks=0\ni: 1=Piano right hand 2=Piano left hand\nm1 len=12\n"
            "1.1: clef=G 4 r 8 C5\n1.2: 4 r 4 G4 4 r\n2.1: clef=F 12 C3\n")
    layout, = drawn_pages(monkeypatch, score_from_pages([page]), [])
    assert layout.source.count('class="rest"') == 2


def test_a_rest_inside_a_longer_rest_of_another_voice_keeps_its_voice_s_rhythm(monkeypatch):
    from engine.from_notes import score_from_pages
    page = ("N1 page=1 div=2 ts=3/4 ks=0\ni: 1=Piano right hand 2=Piano left hand\nm1 len=6\n"
            "1.1: clef=G 2 C5 4 r\n1.2: 4 G4 1 r 1 A4\n2.1: clef=F 6 C3\n")
    layout, = drawn_pages(monkeypatch, score_from_pages([page]), [])
    assert layout.source.count('class="rest"') == 2
