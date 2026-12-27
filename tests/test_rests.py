import re
import xml.etree.ElementTree as ET
from collections import Counter
from itertools import combinations, product
from pathlib import Path
from statistics import median

import pytest

from engine import stacked_voices
from engine.annotate import ANNOTATED_OPTIONS, render
from engine.annotations import AnnotationList
from engine.overlay import PageLayout
from engine.render import VEROVIO_OPTIONS, load_toolkit, new_toolkit
from engine.rests import SVG, _box, staves_of_bars
from engine.score import MEI, XML_ID, ScoreIndex
from tests.data_files import data_files

DATA = Path(__file__).parent / "data"
PIANO_SCORE = "users/piano-shifted-swell-signs.musicxml"
SCORES = sorted({str(path.relative_to(DATA)) for path in data_files("**/*") if path.suffix in (".musicxml", ".mxl")
                 and not path.name.startswith("part_writing") and "verovio-crashes" not in path.parts} | {PIANO_SCORE})
NO_FREE_PLACE_NEAR = ["rests/satie-la-diva-de-lempire-bar-26.musicxml", "local/rests/beethoven-op54-1-bar-110.musicxml"]
TOUCH = 20
A_1024TH_NOTE = 1 / 256
SAME_COLUMN = 20
BESIDE = 0.8
HALF_SPACE = 90
WIDER_THAN_MEASURED = 1.25
SHARED_LEDGER = "a ledger line both voices need: left as the engraver draws it, part of a head off the column"
LEFT_AS_ENGRAVED = {"piano/dvorak-9-2.mxl": SHARED_LEDGER,
                    "pdf_warnings/kinkel_trennung_variant0.mxl": "a third voice starts with them: left as the engraver draws it, part of a head off the column",
                    "local/octave_lines/liszt-chapelle-bars-20-23-scan-reading.musicxml": "the dots of the two chords would meet: left as the engraver draws it, part of a head off the column",
                    "part_metres/debussy-le-jet-d-eau-openscore.mxl": "the natural of one chord would meet the flat of the other: left as the engraver draws it, part of a head off the column",
                    "lyrics/schubert-die-liebe-farbe-opening-openscore.musicxml": "the chord would meet the staccato dot of the short note: left as the engraver draws it, part of a head off the column",
                    "homr/corelli-op4-7-reading.musicxml": "a scan read almost wholly wrong: left as the engraver draws it, part of a head off the column",
                    "homr/medtner-op35-1-p1.musicxml": "two interlocked chords that both hang on beams: left as the engraver draws them, part of a head off the column",
                    "local/lost_beams/beethoven-op27-2-3-bars-163-165.musicxml": "chords spread over more than two voices, most without stems: left as the engraver draws them, part of a head off the column"}
LONGER_NOTE_LEFT_AS_ENGRAVED = {name: LEFT_AS_ENGRAVED[name] for name in ("pdf_warnings/kinkel_trennung_variant0.mxl", "part_metres/debussy-le-jet-d-eau-openscore.mxl", "lyrics/schubert-die-liebe-farbe-opening-openscore.musicxml", "homr/corelli-op4-7-reading.musicxml")}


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


@pytest.mark.parametrize("name", [name for name in SCORES if name not in NO_FREE_PLACE_NEAR])
def test_rests_stand_clear_of_the_notes_of_other_voices_and_staves(name, monkeypatch):
    touching = []
    for number, layout in enumerate(drawn_pages(monkeypatch, read(name), []), 1):
        for staves in staves_of_bars(layout.source):
            voices = [voice for staff in staves for voice in staff.voices]
            for voice in voices:
                others = [box for other in voices if other is not voice for box in other.drawn]
                touching += [(number, rest.id) for rest in voice.rests if any(rest.box.meets(box, -TOUCH / 2) for box in others)]
    assert not touching


@pytest.mark.parametrize("name, bars, closest, usual, widest", [(PIANO_SCORE, (1, 75), 150, 815, 1284), ("chopin_nocturne_op9_no2.mxl", (1, 34), 240, 815, 1106),
                                                                 ("triplet_hensel.musicxml", (1, 24), 430, 815, 655),
                                                                 ("movements/choral-songs-02-invalid-page-1.mxl", (16, 40), 710, 1400, 2124)])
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
        request.applymarker(pytest.mark.xfail(reason=LONGER_NOTE_LEFT_AS_ENGRAVED[name], strict=True))
    times = sounding(load_toolkit(read(name), print_pedals=True))
    assert not [(number, pair) for number, layout in enumerate(drawn_pages(monkeypatch, read(name), []), 1) for pair in overlapping(layout.source, times)]


@pytest.mark.parametrize("name", SCORES)
def test_heads_a_third_or_more_apart_with_stems_apart_share_a_column_or_stand_beside(name, monkeypatch, request):
    if name in LEFT_AS_ENGRAVED:
        request.applymarker(pytest.mark.xfail(reason=LEFT_AS_ENGRAVED[name], strict=True))
    times = sounding(load_toolkit(read(name), print_pedals=True))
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
        toolkit.loadData(stacked_voices._step_aside(toolkit.getMEI(), dict.fromkeys(ids, 1)))
    return change


def notes_in(toolkit, bar, voice):
    return [note.get(XML_ID) for measure in ET.fromstring(toolkit.getMEI()).iter(f"{MEI}measure") if measure.get("n") == bar
            for layer in measure.iter(f"{MEI}layer") if layer.get("n") == voice for note in layer.iter(f"{MEI}note")]


LATE = (A_1024TH_NOTE, 0)
LATE_GRACE = (A_1024TH_NOTE, A_1024TH_NOTE)


def test_the_score_index_reads_the_same_moments_after_a_note_steps_aside():
    toolkit = load_toolkit(read("movements/choral-songs-02-invalid-page-1.mxl"), ANNOTATED_OPTIONS)
    moments = lambda: {event.id: (event.onset, event.duration) for measure in ScoreIndex(toolkit.getMEI()).measures for event in measure.events if event.pitch}
    before = moments()
    set_aside_by_the_engine(toolkit)
    assert 'num.visible="false"' in toolkit.getMEI()
    assert moments() == before


@pytest.mark.parametrize("name", SCORES)
def test_a_note_set_aside_starts_a_moment_late_and_every_other_note_keeps_its_time(name):
    toolkit = load_toolkit(read(name), ANNOTATED_OPTIONS)
    pairs = [[[note.get(XML_ID) for note in sound.iter(f"{MEI}note")] for sound in pair if sound.tag != f"{MEI}clef"] for pair in ET.fromstring(toolkit.getMEI()).iter(f"{MEI}fTrem")]
    moved, graces = moved_by(toolkit, set_aside_by_the_engine)
    for first, second in pairs:
        if first[0] in moved:
            late = moved[first[0]][0]
            assert [moved.pop(id) for id in first + second] == [(late, late / 2)] * len(first) + [(late / 2, 0)] * len(second)
            assert late in (A_1024TH_NOTE, 2 * A_1024TH_NOTE)
    assert {id: (late, end) for id, (late, end) in moved.items() if late not in (A_1024TH_NOTE, 2 * A_1024TH_NOTE) or end != (late if id in graces else 0)} == {}


def test_the_three_notes_set_aside_on_the_choral_page_move_and_nothing_else_does():
    toolkit = load_toolkit(read("movements/choral-songs-02-invalid-page-1.mxl"), ANNOTATED_OPTIONS)
    places = {note.get(XML_ID): (measure.get("n"), staff.get("n"), note.get("pname") + note.get("oct"))
              for measure in ET.fromstring(toolkit.getMEI()).iter(f"{MEI}measure") for staff in measure.iter(f"{MEI}staff")
              for note in staff.iter(f"{MEI}note") if note.get("pname")}
    moved, _ = moved_by(toolkit, set_aside_by_the_engine)
    assert sorted((*places[id], shift) for id, shift in moved.items()) == [
        ("15", "8", "c5", LATE), ("39", "8", "f4", LATE), ("97", "8", "a4", LATE), ("97", "8", "f4", LATE)]


def test_grace_notes_move_with_the_note_they_lead_to():
    toolkit = load_toolkit(read("chopin_ballade_op23_pdmx.mxl"), ANNOTATED_OPTIONS)
    bar = ET.fromstring(toolkit.getMEI()).find(f".//{MEI}measure[@n='25']")
    led_to = bar.find(f".//{MEI}note[@pname='e'][@oct='3'][@dur='2']").get(XML_ID)
    graces = [note.get(XML_ID) for note in bar.iter(f"{MEI}note") if note.get("grace")]
    moved, _ = moved_by(toolkit, set_aside(led_to))
    assert len(graces) == 3 and moved == {led_to: LATE} | dict.fromkeys(graces, LATE_GRACE)


@pytest.mark.parametrize("note", ["in a song by Hensel", "inside a nested tuplet"])
def test_a_note_set_aside_inside_a_printed_tuplet_keeps_its_end_and_moves_no_other_note(note):
    if note == "in a song by Hensel":
        toolkit = load_toolkit(read("triplet_hensel.musicxml"), ANNOTATED_OPTIONS)
        note = notes_in(toolkit, "9", "302")[0]
    else:
        note = "target"
        toolkit = engraved([[f'<tuplet num="3" numbase="2"><tuplet num="3" numbase="2">{THREE}</tuplet><note xml:id="target" pname="c" oct="5" dur="8"/>'
                             '<note xml:id="after" pname="d" oct="5" dur="8"/></tuplet>']])
    moved, _ = moved_by(toolkit, set_aside(note))
    assert list(moved) == [note]
    late, end = moved[note]
    assert 0 < late <= A_1024TH_NOTE and end == 0


def test_the_longer_note_keeps_the_beat_and_the_beam_begins_at_the_shorter_one():
    toolkit = engraved([[f'<note xml:id="top" pname="c" oct="5" dur="4" stem.dir="up"/>{REST}',
                         f'<note xml:id="held" pname="c" oct="4" dur="4" stem.dir="down"/>{REST}',
                         '<beam><note xml:id="short" pname="a" oct="4" dur="8" stem.dir="down"/><note xml:id="next" pname="g" oct="4" dur="8" stem.dir="down"/></beam>'
                         f'{REST}']])
    stacked_voices.part(toolkit, toolkit.loadData, ScoreIndex(toolkit.getMEI()))
    svg = toolkit.renderToSVG(1)
    top, held, short, following = left_edges(svg, "top", "held", "short", "next")
    beam = re.search(r'class="beam">.*?<polygon points="([^"]+)"', svg, re.S).group(1)
    assert top == pytest.approx(held, abs=1)
    assert held + HEAD < short < held + 2 * HEAD < following
    assert min(float(point.split(",")[0]) for point in beam.split()) == pytest.approx(short, abs=SAME_COLUMN)


def test_of_three_voices_that_meet_only_the_one_that_collides_with_both_steps_aside():
    toolkit = engraved([[f'<note xml:id="top" pname="f" oct="5" dur="4" stem.dir="up"/>{REST}', f'<note xml:id="low" pname="a" oct="4" dur="4" stem.dir="down"/>{REST}',
                         '<note xml:id="held" pname="d" oct="5" dur="2" dots="1" stem.dir="down"/><rest dur="4"/>']])
    stacked_voices.part(toolkit, toolkit.loadData, ScoreIndex(toolkit.getMEI()))
    top, held, low = left_edges(toolkit.renderToSVG(1), "top", "held", "low")
    assert top == pytest.approx(low, abs=SAME_COLUMN)
    assert top + HEAD < held < top + 2 * HEAD


def stretches_of_beam(svg):
    pieces = [[tuple(map(float, point.split(","))) for point in polygon.split()] for polygon in re.findall(r'<polygon points="([^"]+)"', svg)]
    rights = {(row, right) for _, (right, row), *_ in pieces}
    return Counter(row for (left, row), *_ in pieces if (row, left) not in rights)


@pytest.mark.parametrize("beam, held", [("g4 8, g4 8., g4 16", '<rest dur="8"/><note pname="d" oct="4" dur="4" dots="1" stem.dir="up"/>'),
                                        ("g4 16, g4 16, g4 16, g4 16", '<rest dur="16"/><note pname="d" oct="4" dur="4" dots="1" stem.dir="up"/>')])
def test_a_note_set_aside_in_the_middle_of_a_beam_leaves_the_beam_as_it_was(beam, held):
    notes = "".join(f'<note pname="{note[0]}" oct="{note[1]}" dur="{dur.rstrip(".")}" dots="{dur.count(".")}" stem.dir="up"/>' for note, dur in (sound.split() for sound in beam.split(", ")))
    toolkit = engraved([[f"<beam>{notes}</beam>", held]])
    before = stretches_of_beam(toolkit.renderToSVG(1))
    stacked_voices.part(toolkit, toolkit.loadData, ScoreIndex(toolkit.getMEI()))
    assert 'num.visible="false"' in toolkit.getMEI()
    assert stretches_of_beam(toolkit.renderToSVG(1)) == before


def test_a_note_does_not_step_aside_for_one_the_file_hides():
    hidden = "".join(f'<note pname="{pitch}" oct="{octave}" visible="false"/>' for pitch, octave in ("e4", "g4", "e5", "g5"))
    toolkit = engraved([[f'<chord dur="8" stem.dir="up">{hidden}</chord><rest dur="8"/><rest dur="4"/><rest dur="2"/>',
                         '<note xml:id="seen" pname="a" oct="4" dur="4" stem.dir="down"/><rest dur="4"/><rest dur="2"/>']])
    before = toolkit.getMEI()
    stacked_voices.part(toolkit, toolkit.loadData, ScoreIndex(before))
    assert toolkit.getMEI() == before


def test_a_chord_with_its_stem_up_stands_left_of_the_longer_note_with_its_stem_down():
    toolkit = engraved([[f'<chord dur="8" stem.dir="up">{"".join(f"""<note xml:id="{pitch}{octave}" pname="{pitch}" oct="{octave}"/>""" for pitch, octave in ("e4", "g4", "e5", "g5"))}</chord><rest dur="8"/><rest dur="4"/><rest dur="2"/>',
                         '<note xml:id="held" pname="c" oct="5" dur="2" dots="1" stem.dir="down"/><rest dur="4"/>'],
                        ['<note xml:id="bass" pname="c" oct="3" dur="1"/>']])
    stacked_voices.part(toolkit, toolkit.loadData, ScoreIndex(toolkit.getMEI()))
    chord, held, bass = left_edges(toolkit.renderToSVG(1), "e4", "held", "bass")
    assert chord == pytest.approx(bass, abs=SAME_COLUMN * 2)
    assert chord + HEAD * BESIDE < held < chord + 2 * HEAD


HEAD = 226
THREE = '<note pname="c" oct="5" dur="16"/><note pname="d" oct="5" dur="16"/><note pname="e" oct="5" dur="16"/>'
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
    layouts = drawn_pages(monkeypatch, read(PIANO_SCORE), [], (4, 4))
    upper = next(staves[0] for staves in staves_of_bars(layouts[0].source))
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


@pytest.mark.parametrize("name", NO_FREE_PLACE_NEAR)
def test_a_rest_is_not_sent_farther_from_its_staff_than_prints_do(monkeypatch, name):
    layouts = drawn_pages(monkeypatch, read(name), [])
    outside = [max(staff.top_line - rest.line, rest.line - staff.bottom_line) / 180 for layout in layouts
               for staves in staves_of_bars(layout.source) for staff in staves for voice in staff.voices for rest in voice.rests]
    assert max(outside) <= 5


def test_a_rest_sign_over_bars_with_notes_does_not_take_them_away():
    score = (DATA / "beethoven-9-iv-triangle-openscore.musicxml").read_text()
    sign = "<attributes><measure-style><multiple-rest>2</multiple-rest></measure-style></attributes>"
    marked = re.sub(r'(<part id="[^"]*">\s*<measure\b[^>]*>)', lambda opening: opening[1] + sign, score)
    assert marked.count(sign) == score.count("<part id=")

    def notes(text: str) -> list[int]:
        return [sum(1 for event in measure.events if event.pitch) for measure in ScoreIndex(load_toolkit(text.encode()).getMEI()).measures]

    assert notes(marked) == notes(score) and all(notes(score))
