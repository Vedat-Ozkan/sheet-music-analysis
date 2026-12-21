import re
import xml.etree.ElementTree as ET
from itertools import combinations, product
from pathlib import Path
from statistics import median

import pytest

from engine import stacked_voices
from engine.annotate import ANNOTATED_OPTIONS, render
from engine.annotations import AnnotationList
from engine.overlay import PageLayout
from engine.render import VEROVIO_OPTIONS, load_toolkit, new_toolkit
from engine.rests import SVG, _box, shared_staves
from engine.score import MEI, XML_ID, ScoreIndex

DATA = Path(__file__).parent / "data"
DEBUSSY = "users/la-plus-que-lente.musicxml"
SCORES = sorted({str(path.relative_to(DATA)) for path in DATA.rglob("*") if path.suffix in (".musicxml", ".mxl")
                 and not path.name.startswith("part_writing") and not path.is_relative_to(DATA / "verovio-crashes")} | {DEBUSSY})
BEAM_FOLLOWS_THE_REST = "ravel-oiseaux-tristes-scan-verovio-crashed-beam-setting0.mxl"
TOUCH = 20
A_1024TH_NOTE = 1 / 256
SAME_COLUMN = 20
BESIDE = 0.8
HALF_SPACE = 90
WIDER_THAN_MEASURED = 1.25
SHARED_LEDGER = "a ledger line both voices need: left as the engraver draws it, part of a head off the column"
LEFT_AS_ENGRAVED = {"pdf_warnings/haydn_she_never_told_variant0.mxl": SHARED_LEDGER, "pdf_warnings/haydn_she_never_told_variant1.mxl": SHARED_LEDGER,
                    "pdf_warnings/haydn_she_never_told_variant2.mxl": SHARED_LEDGER, "piano/dvorak-9-2.mxl": SHARED_LEDGER,
                    "pdf_warnings/kinkel_trennung_variant0.mxl": "a third voice starts with them: left as the engraver draws it, part of a head off the column"}
LONGER_NOTE_LEFT_AS_ENGRAVED = {"pdf_warnings/haydn_she_never_told_variant0.mxl", "pdf_warnings/haydn_she_never_told_variant1.mxl",
                                "pdf_warnings/haydn_she_never_told_variant2.mxl", "pdf_warnings/kinkel_trennung_variant0.mxl"}


def read(name):
    path = DATA / name
    if not path.exists():
        pytest.skip(f"{name} is kept out of the repository")
    return path.read_bytes()


def drawn_pages(monkeypatch, data, annotations, measures=None):
    init = PageLayout.__init__

    def watch(layout, svg, index):
        layout.source = svg
        init(layout, svg, index)

    monkeypatch.setattr(PageLayout, "__init__", watch)
    engraving = render(data, AnnotationList.model_validate({"annotations": annotations}), measures=measures)
    return engraving.layouts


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


@pytest.mark.parametrize("name, bars, closest, usual, widest", [(DEBUSSY, (1, 75), 150, 815, 630), ("chopin_nocturne_op9_no2.mxl", (1, 34), 240, 815, 1106),
                                                                 ("triplet_hensel.musicxml", (1, 24), 430, 815, 655),
                                                                 ("movements/choral-songs-02-invalid-page-1.mxl", (16, 40), 710, 1075, 2124)])
def test_systems_stand_close_with_their_labels_clear(name, bars, closest, usual, widest, monkeypatch):
    data = read(name)
    numbers = [measure.number for measure in ScoreIndex(load_toolkit(data).getMEI()).measures if bars[0] <= measure.number <= bars[1]]
    marks = [{"type": "harmony", "at": {"measure": bar, "beat": 1}, "label": "V", "key": "C"} for bar in numbers]
    marks.append({"type": "region", "start": {"measure": numbers[0]}, "end": {"measure": numbers[-1]}, "label": "a"})
    gaps = [lower.top() - upper.bottom() for layout in drawn_pages(monkeypatch, data, marks, (numbers[0], numbers[-1]))
            for upper, lower in zip(layout.systems, layout.systems[1:])]
    assert min(gaps) > closest and median(gaps) < usual and max(gaps) < WIDER_THAN_MEASURED * widest, gaps


def drawn_notes(group, beamed=False):
    for child in group:
        kind = child.get("class")
        if kind in ("note", "chord"):
            heads = {note.get("id"): box for note in child.iter(f"{SVG}g") if note.get("class") == "note" and (box := _box(note))}
            stem = stem_of(child) or next((stem_of(note) for note in child.iter(f"{SVG}g") if note.get("class") == "note" and stem_of(note)), None)
            up = bool(stem and heads) and stem.top < min(box.top for box in heads.values())
            yield from ((id, box, stem, up, beamed) for id, box in heads.items())
        else:
            yield from drawn_notes(child, beamed or kind == "beam")


def stem_of(group):
    return next((_box(part) for part in group if part.get("class") == "stem"), None)


def together(svg, times):
    for staff in ET.fromstring(svg).iter(f"{SVG}g"):
        voices = [[note for note in drawn_notes(layer) if note[0] in times] for layer in staff if layer.get("class") == "layer"]
        for one, other in combinations(voices, 2):
            yield from ((first, second) for first, second in product(one, other) if times[first[0]][0] == pytest.approx(times[second[0]][0]))


def overlapping(svg, times):
    for (first, first_box, first_stem, first_up, first_beamed), (second, second_box, second_stem, second_up, second_beamed) in together(svg, times):
        (start, end), (other_start, other_end) = times[first], times[second]
        longer_beamed = first_beamed if end - start > other_end - other_start else second_beamed
        if end != pytest.approx(other_end) and not longer_beamed and (
                crowded(first_box, second_box, BESIDE * min(first_box.right - first_box.left, second_box.right - second_box.left))
                or first_stem and second_stem and first_up == second_up and crowded(first_stem, second_stem, HALF_SPACE)):
            yield first, second


def off_the_column(svg, times):
    for (first, first_box, first_stem, first_up, _), (second, second_box, second_stem, second_up, _) in together(svg, times):
        if not (first_stem and second_stem and first_up == second_up) and abs(first_box.middle - second_box.middle) > 1.5 * HALF_SPACE and crowded(first_box, second_box, BESIDE * min(first_box.right - first_box.left, second_box.right - second_box.left)):
            yield first, second


def crowded(one, other, apart):
    return SAME_COLUMN < abs(one.left - other.left) < apart and one.top < other.bottom and other.top < one.bottom


@pytest.mark.parametrize("name", SCORES)
def test_a_longer_note_on_its_own_stands_clear_of_the_shorter_one_beside_it(name, monkeypatch, request):
    if name in LONGER_NOTE_LEFT_AS_ENGRAVED:
        request.applymarker(pytest.mark.xfail(reason=LEFT_AS_ENGRAVED[name], strict=True))
    times = sounding(load_toolkit(read(name)))
    assert not [(number, pair) for number, layout in enumerate(drawn_pages(monkeypatch, read(name), []), 1) for pair in overlapping(layout.source, times)]


@pytest.mark.parametrize("name", SCORES)
def test_heads_a_third_or_more_apart_with_stems_apart_share_a_column_or_stand_beside(name, monkeypatch, request):
    if name in LEFT_AS_ENGRAVED:
        request.applymarker(pytest.mark.xfail(reason=LEFT_AS_ENGRAVED[name], strict=True))
    times = sounding(load_toolkit(read(name)))
    assert not [(number, pair) for number, layout in enumerate(drawn_pages(monkeypatch, read(name), []), 1) for pair in off_the_column(layout.source, times)]


def sounding(toolkit):
    starts, times = {}, {}
    for moment in toolkit.renderToTimemap():
        starts |= dict.fromkeys(moment.get("on", []), moment["qstamp"])
        times |= {id: (starts[id], moment["qstamp"]) for id in moment.get("off", []) if id in starts}
    return times


def moved_by(toolkit, change):
    before = sounding(toolkit)
    graces = {note.get(XML_ID) for element in ET.fromstring(toolkit.getMEI()).iter() if element.get("grace") for note in element.iter(f"{MEI}note")}
    change(toolkit)
    after = sounding(toolkit)
    shifts = {id: (round(after[id][0] - start, 9), round(after[id][1] - end, 9)) for id, (start, end) in before.items()}
    return {id: shift for id, shift in shifts.items() if shift != (0, 0)}, graces


def set_aside_by_the_engine(toolkit):
    stacked_voices.part(toolkit, toolkit.loadData, ScoreIndex(toolkit.getMEI()))


def set_aside(*ids):
    def change(toolkit):
        mei = toolkit.getMEI()
        for id in ids:
            mei = stacked_voices._step_aside(mei, id)
        toolkit.loadData(mei)
    return change


LATE = (A_1024TH_NOTE, 0)
LATE_GRACE = (A_1024TH_NOTE, A_1024TH_NOTE)


@pytest.mark.parametrize("name", SCORES)
def test_a_note_set_aside_starts_a_moment_late_and_every_other_note_keeps_its_time(name):
    moved, graces = moved_by(load_toolkit(read(name), ANNOTATED_OPTIONS), set_aside_by_the_engine)
    assert {id: shift for id, shift in moved.items() if shift != (LATE_GRACE if id in graces else LATE)} == {}


def test_the_three_notes_set_aside_on_the_choral_page_move_and_nothing_else_does():
    moved, _ = moved_by(load_toolkit(read("movements/choral-songs-02-invalid-page-1.mxl"), ANNOTATED_OPTIONS), set_aside_by_the_engine)
    assert moved == dict.fromkeys(["g1ms4ru8", "f1nh3cti", "c12whccv", "f101hww9"], LATE)


def test_grace_notes_move_with_the_note_they_lead_to():
    moved, _ = moved_by(load_toolkit(read("chopin_ballade_op23_pdmx.mxl"), ANNOTATED_OPTIONS), set_aside("b1mzifn5"))
    assert moved == {"b1mzifn5": LATE} | dict.fromkeys(["w7fjdns", "y1sb7lu2", "a1momvnb"], LATE_GRACE)


def test_a_note_after_a_nested_tuplet_inside_a_printed_one_is_not_set_aside():
    mei = ('<mei xmlns="http://www.music-encoding.org/ns/mei"><layer><tuplet num="3" numbase="2"><tuplet num="3" numbase="2">'
           '<note xml:id="inner" dur="16"/></tuplet><note xml:id="target" dur="8"/></tuplet></layer></mei>')
    assert stacked_voices._step_aside(mei, "target") == mei


def test_a_note_inside_a_printed_tuplet_is_not_set_aside():
    moved, _ = moved_by(load_toolkit(read("triplet_hensel.musicxml"), ANNOTATED_OPTIONS), set_aside("u5s0531"))
    assert moved == {}


REST = '<rest dur="4"/><rest dur="2"/>'
LOW = '<note xml:id="low" pname="e" oct="4" dur="4"/>'
HIGH = '<note xml:id="high" pname="g" oct="4" dur="4"/>'


def engraved(staves, control=""):
    definitions = "".join(f'<staffDef n="{n}" lines="5" clef.shape="{"GF"[n - 1]}" clef.line="{(2, 4)[n - 1]}"/>' for n in range(1, len(staves) + 1))
    music = "".join(f'<staff n="{n}">' + "".join(f'<layer n="{number}">{layer}</layer>' for number, layer in enumerate(layers, 1)) + "</staff>"
                    for n, layers in enumerate(staves, 1))
    toolkit = new_toolkit()
    toolkit.setOptions({**VEROVIO_OPTIONS, **ANNOTATED_OPTIONS})
    toolkit.loadData('<?xml version="1.0"?><mei xmlns="http://www.music-encoding.org/ns/mei" meiversion="5.0"><music><body><mdiv><score>'
                     f'<scoreDef meter.count="4" meter.unit="4"><staffGrp>{definitions}</staffGrp></scoreDef>'
                     f'<section><measure n="1">{music}{control}</measure></section></score></mdiv></body></music></mei>')
    return toolkit


def left_edges(svg, *ids):
    return [float(re.search(rf'<g id="{id}" class="note">\s*<g id="bbox-{id}"[^>]*>\s*<rect x="(-?[\d.]+)"', svg).group(1)) for id in ids]


def columns(toolkit, *ids):
    before = toolkit.renderToSVG(1)
    after = stacked_voices.into_columns(toolkit, 1, ScoreIndex(toolkit.getMEI()))
    return left_edges(before, *ids), left_edges(after, *ids)


def test_a_head_crossed_a_third_away_is_set_back_into_the_column():
    (low, high), after = columns(engraved([[LOW + REST, HIGH + REST]]), "low", "high")
    assert high != low and after == [low, low]


@pytest.mark.parametrize("staves, control, ids", [
    ([[LOW + REST, HIGH + REST, '<note pname="c" oct="4" dur="4"/>' + REST]], "", ("low", "high")),
    ([[LOW + REST, '<note grace="acc" pname="a" oct="4" dur="8"/>' + HIGH + REST]], "", ("low", "high")),
    ([[LOW + REST, '<chord dur="4"><note xml:id="high" pname="g" oct="4"/><note pname="e" oct="3" staff="2"/></chord>' + REST], ['<rest dur="1"/>']], "", ("low", "high")),
    ([['<note xml:id="low" pname="a" oct="5" dur="4"/>' + REST, '<note xml:id="high" pname="c" oct="6" dur="4"/>' + REST]], "", ("low", "high")),
    ([[LOW + '<note pname="e" oct="4" dur="4"/><rest dur="2"/>', HIGH + REST]], '<slur staff="1" tstamp="1" tstamp2="0m+3"/>', ("low", "high")),
], ids=["a third voice", "a grace note", "a note of the chord on the other staff", "a ledger line both heads need", "a slur placed by beat"])
def test_crossed_heads_stay_as_engraved_when_moving_one_is_not_clearly_safe(staves, control, ids):
    before, after = columns(engraved(staves, control), *ids)
    assert before[0] != before[1] and after == before


class WithADot:
    def __init__(self, toolkit):
        self.toolkit = toolkit

    def renderToSVG(self, page):
        svg = self.toolkit.renderToSVG(page)
        low, high = left_edges(svg, "low", "high")
        top = float(re.search(r'<g id="bbox-high"[^>]*>\s*<rect x="[^"]+" y="(-?[\d.]+)"', svg).group(1))
        dot = f'<g id="dot" class="dots"><g id="bbox-dot" class="dots bounding-box"><rect x="{high + 226 + 20:.0f}" y="{top + 60:.0f}" height="40" width="40"/></g></g>'
        return svg.replace('<g id="low" class="note">', dot + '<g id="low" class="note">')

    def getMEI(self):
        return self.toolkit.getMEI()


def test_a_head_stays_where_moving_it_would_touch_a_glyph_that_stays():
    toolkit = engraved([[LOW + REST, HIGH + REST]])
    drawn = WithADot(toolkit).renderToSVG(1)
    after = stacked_voices.into_columns(WithADot(toolkit), 1, ScoreIndex(toolkit.getMEI()))
    assert left_edges(after, "low", "high") == left_edges(drawn, "low", "high")


@pytest.mark.parametrize("kind, control", [("tie", '<tie xml:id="curve" startid="#high" endid="#next"/>'),
                                           ("slur", '<slur xml:id="curve" startid="#high" endid="#next" curvedir="below"/>')], ids=["a tie", "a slur from the stem end"])
def test_a_curve_from_a_head_set_back_into_the_column_moves_with_its_bounds(kind, control):
    toolkit = engraved([[LOW + REST, HIGH + '<note xml:id="next" pname="g" oct="4" dur="4"/><rest dur="2"/>']], control)
    before = toolkit.renderToSVG(1)
    after = stacked_voices.into_columns(toolkit, 1, ScoreIndex(toolkit.getMEI()))
    curve = lambda svg: [float(x) for x in re.search(rf'<g id="curve" class="{kind}">\s*<path d="M(-?[\d.]+),.*?<rect x="(-?[\d.]+)"', svg, re.S).groups()]
    shift = left_edges(after, "high")[0] - left_edges(before, "high")[0]
    assert shift and curve(after) == [x + shift for x in curve(before)]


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
