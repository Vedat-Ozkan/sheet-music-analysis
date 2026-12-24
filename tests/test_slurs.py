import math
import re
from pathlib import Path

import pytest

from engine import slurs
from engine.annotate import ANNOTATED_OPTIONS, render
from engine.annotations import AnnotationList
from engine.render import load_toolkit
from engine.score import ScoreIndex, midi

DATA = Path(__file__).parent / "data"
SCORES = {
    "debussy-lente": DATA / "users" / "la-plus-que-lente.musicxml",
    "chopin-ballade": DATA / "chopin_ballade_op23_pdmx.mxl",
    "chopin-nocturne": DATA / "chopin_nocturne_op9_no2_pdmx.mxl",
    "chopin-nocturne-unstated": DATA / "chopin_nocturne_op9_no2.mxl",
    "brahms": DATA / "export-brahms-118-2.musicxml",
    "haydn": DATA / "piano" / "haydn-104.mxl",
    "schubert-song": DATA / "pdf_warnings" / "schubert_die_stadt.mxl",
    "dvorak": DATA / "homr" / "dvorak-op8-1-p1.musicxml",
    "medtner": DATA / "homr" / "medtner-op26-2-p1.musicxml",
}
DAMAGED = {"choral-songs": DATA / "movements" / "choral-songs-02-invalid-page-1.mxl"}
CURVE = re.compile(r'<g id="([^"]+)" class="(?:slur|tie)"[^>]*>(?:\s*<g id="bbox-[^"]*"[^>]*>.*?</g>)?\s*<path d="M([-\d.]+),([-\d.]+) C([-\d.]+),([-\d.]+) ([-\d.]+),([-\d.]+) ([-\d.]+),([-\d.]+)', re.S)
HALF = re.compile(CURVE.pattern.replace('<g id="([^"]+)" class="(?:slur|tie)"', '<g (?:id="([^"]+)" class="slur"|class="slur id-([^" ]+) spanning")'), re.S)
MUSIC = re.compile(r'class="(?:note|stem) bounding-box"[^>]*>\s*<rect x="([-\d.]+)" y="([-\d.]+)" height="([-\d.]+)" width="([-\d.]+)"')
ACCIDENTAL = re.compile(MUSIC.pattern.replace("(?:note|stem)", "accid"))
GRAZE = 1
CROSSED = 8
STRAIGHT = 0.04
SPIKE = 0.6
NEAR_ITS_NOTE = 250
NEAR_ITS_END = 540


class Drawing:
    def __init__(self, path):
        toolkit = load_toolkit(path.read_bytes(), ANNOTATED_OPTIONS)
        self.stated = {tag["xml:id"]: tag for tag in map(_attributes, re.findall(r"<slur\b[^>]*/>", toolkit.getMEI()))}
        self.ties = [_attributes(tag) for tag in re.findall(r"<tie\b[^>]*/>", toolkit.getMEI())]

        def relayout(mei):
            toolkit.loadData(mei)
            toolkit.redoLayout()

        between_staves = slurs.untangle(toolkit, relayout)
        mei = toolkit.getMEI()
        self.pages = [toolkit.renderToSVG(page) for page in range(1, toolkit.getPageCount() + 1)]
        self.finished = [slurs.redraw(page, between_staves) for page in self.pages]
        self.curves = {id: _bows(*map(float, numbers)) for page in self.finished for id, *numbers in CURVE.findall(page)}
        self.events = {event.id: event for measure in ScoreIndex(mei).measures for event in measure.events if event.pitch}
        for chord in re.finditer(r'<chord\b[^>]*xml:id="([^"]+)".*?</chord>', mei, flags=re.S):
            notes = [self.events[id] for id in re.findall(r'<note\b[^>]*xml:id="([^"]+)"', chord.group(0)) if id in self.events]
            if notes:
                self.events[chord.group(1)] = notes[0]
        self.moved = {id for tag in re.finditer(r'<(chord|note)\b[^>]*\bstaff="\d+"(?:[^>]*/>|.*?</\1>)', mei, flags=re.S)
                      for id in re.findall(r'xml:id="([^"]+)"', tag.group(0))}

    def ends(self, tag):
        return [self.events.get(tag.get(key, "")[1:]) for key in ("startid", "endid")]


def broken_halves(pages):
    broken = {later for page in pages for _, later, *_ in HALF.findall(page) if later}
    for page in pages:
        music = [tuple(map(float, box)) for box in MUSIC.findall(page)]
        for first, later, *numbers in HALF.findall(page):
            if later or first in broken:
                yield first or later, bool(first), tuple(map(float, numbers)), music


def whole_slurs(drawing):
    broken = {later for page in drawing.finished for _, later, *_ in HALF.findall(page) if later}
    for page in drawing.finished:
        for id, *numbers in CURVE.findall(page):
            if id in drawing.stated and id not in broken and all(drawing.ends(drawing.stated[id])):
                yield *drawing.ends(drawing.stated[id]), tuple(map(float, numbers)), page


def through(curve, boxes, near_ends):
    x0, y0, x1, y1, x2, y2, x3, y3 = curve
    touching = 0
    for step in range(101):
        t = step / 100
        weights = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t**2 * (1 - t), t**3
        x, y = (sum(w * value for w, value in zip(weights, values)) for values in ((x0, x1, x2, x3), (y0, y1, y2, y3)))
        if not near_ends(x, y) and any(left < x < left + width and top < y < top + height for left, top, height, width in boxes):
            touching += 1
    return touching


def through_music(is_start, curve, music):
    return through(curve, music, lambda x, _: (x - curve[0] if is_start else curve[6] - x) <= NEAR_ITS_NOTE)


def _attributes(tag):
    return dict(re.findall(r'([\w:]+)="([^"]*)"', tag))


def _bows(x0, y0, x1, y1, x2, y2, x3, y3):
    length = ((x3 - x0) ** 2 + (y3 - y0) ** 2) ** 0.5
    return [((x3 - x0) * (y - y0) - (y3 - y0) * (x - x0)) / length**2 for x, y in ((x1, y1), (x2, y2))]


@pytest.fixture(scope="module", params=list(SCORES))
def drawing(request):
    path = (SCORES | DAMAGED)[request.param]
    if not path.exists():
        pytest.skip(f"{path.name} is not on this computer")
    return Drawing(path)


def test_a_slur_over_a_barline_stays_on_the_side_the_file_states(drawing):
    moved = []
    for id, tag in drawing.stated.items():
        first, last = drawing.ends(tag)
        if "curvedir" in tag and first and last and first.measure < last.measure and id in drawing.curves:
            start, end = drawing.curves[id]
            bow = start if start * end < 0 else start + end
            if (bow > 0) != (tag["curvedir"] == "below"):
                moved.append(f"bar {first.measure}, staff {first.staff}: {tag['curvedir']} in the file")
    assert not moved


def test_a_slur_between_staves_is_a_curve(drawing):
    straight = []
    for id, tag in drawing.stated.items():
        first, last = drawing.ends(tag)
        if first and last and first.staff != last.staff and id in drawing.curves:
            if max(map(abs, drawing.curves[id])) < STRAIGHT:
                straight.append(f"bar {first.measure}: {drawing.curves[id]}")
    assert not straight


def test_a_tie_under_another_voice_curves_away_from_it(drawing):
    crossing = []
    for tag in drawing.ties:
        note, last = drawing.ends(tag)
        if not note or not last or tag["xml:id"] not in drawing.curves or tag["startid"][1:] in drawing.moved:
            continue
        same_staff = [e for e in drawing.events.values() if e.measure == note.measure and e.staff == note.staff and e.id not in drawing.moved]
        chord = [e for e in same_staff if e.layer == note.layer and e.onset == note.onset]
        above = [e for e in same_staff if e.layer != note.layer and e.duration > 0 and e.onset <= note.onset + note.duration and e.onset + e.duration > note.onset]
        if above and min((midi(e.pitch), -e.layer) for e in above) > max((midi(e.pitch), -e.layer) for e in chord) and sum(drawing.curves[tag["xml:id"]]) < 0:
            crossing.append(f"bar {note.measure}, staff {note.staff}: {note.pitch}")
    assert not crossing


def test_a_slur_over_a_line_break_clears_the_music_without_a_spike(drawing):
    halves = list(broken_halves(drawing.finished))
    assert not [id for id, is_start, curve, music in halves if through_music(is_start, curve, music)]
    assert not [id for id, _, curve, _ in halves if max(map(abs, _bows(*curve))) > SPIKE]


def test_a_slur_between_staves_clears_the_music(drawing):
    crossing = []
    for first, last, curve, page in whole_slurs(drawing):
        ends = curve[:2], curve[6:]
        music = [tuple(map(float, box)) for box in MUSIC.findall(page)]
        if first.staff != last.staff and through(curve, music, lambda x, y: any(math.dist((x, y), end) <= NEAR_ITS_NOTE for end in ends)) > GRAZE:
            crossing.append(f"bar {first.measure}")
    assert not crossing


def test_a_slur_clears_the_accidentals(drawing):
    crossing = []
    for first, last, curve, page in whole_slurs(drawing):
        accidentals = [tuple(map(float, box)) for box in ACCIDENTAL.findall(page)]
        if first.staff == last.staff and through(curve, accidentals, lambda x, y: False):
            crossing.append(f"bar {first.measure}, staff {first.staff}")
    assert not crossing


@pytest.mark.parametrize("drawing", [*SCORES, *DAMAGED], indirect=True)
def test_a_redrawn_slur_starts_and_ends_at_the_same_notes(drawing):
    moved = []
    for drawn, finished in zip(drawing.pages, drawing.finished):
        for (first, later, *before), (_, _, *after) in zip(HALF.findall(drawn), HALF.findall(finished)):
            if any(abs(float(before[place]) - float(after[place])) > NEAR_ITS_END for place in (0, 6)):
                moved.append(first or later)
    assert not moved


def _curve_at(curve, x):
    points = [slurs._bezier(step / 60, *curve) for step in range(61)]
    return next((ya + (x - xa) * (yb - ya) / (xb - xa or 1) for (xa, ya), (xb, yb) in zip(points, points[1:]) if xa <= x <= xb), None)


def test_a_slur_inside_a_longer_curve_does_not_cross_it(drawing):
    crossing = []
    for number, page in enumerate(drawing.finished, 1):
        curves = [tuple(map(float, numbers)) for _, *numbers in CURVE.findall(page)]
        for outer in curves:
            for inner in curves:
                if inner is outer or not outer[0] <= inner[0] < inner[6] <= outer[6]:
                    continue
                apart = [_curve_at(outer, x) - _curve_at(inner, x) for x in (inner[0] + (inner[6] - inner[0]) * step / 20 for step in range(1, 20))]
                if apart[0] * apart[-1] > 0 and min(apart) < -CROSSED and max(apart) > CROSSED:
                    crossing.append((number, inner[:2]))
    assert not crossing


def test_a_slur_between_staves_keeps_a_space_clear_of_the_beam_under_it():
    page = render(SCORES["chopin-ballade"].read_bytes(), AnnotationList(annotations=[])).print_pages()[5]
    curve, = [tuple(map(float, numbers)) for id, *numbers in CURVE.findall(page) if id == "a14sgxd0"]
    _, beams = slurs._obstacles(page)
    gaps = []
    for step in range(20, 81):
        x, y = slurs._bezier(step / 100, *curve)
        for beam in beams:
            if heights := slurs._crossings(beam, x):
                gaps.append(max(min(heights) - y, y - max(heights)))
    assert min(gaps) > slurs.UNIT


def test_a_slur_carried_into_a_line_keeps_its_arc_when_room_is_reserved_above_it():
    score = DAMAGED["choral-songs"].read_bytes()
    index = ScoreIndex(load_toolkit(score).getMEI())
    bars = [measure.number for measure in index.measures if 16 <= measure.number <= 40]
    numerals = [{"type": "harmony", "at": {"measure": bar, "beat": 1}, "label": "V", "key": "C"} for bar in bars]
    region = {"type": "region", "start": {"measure": bars[0]}, "end": {"measure": bars[-1]}, "label": "a"}

    def highest_slur(marks):
        page = render(score, AnnotationList.model_validate({"annotations": marks}), measures=(bars[0], bars[-1])).svgs[0]
        line = next(part for part in page.split('class="system"')[1:] if f'id="{index.measure(37).id}"' in part)
        top = float(re.search(r'<path d="M[-\d.]+ ([-\d.]+)', line).group(1))
        return max(top - min(float(y) for y in re.findall(r",([-\d.]+)", path)) for _, _, path in
                   re.findall(r'<g (?:id="([^"]+)" class="slur"|class="slur id-([^" ]+) spanning")[^>]*>\s*<path d="([^"]+)"', line))

    assert highest_slur(numerals + [region]) < highest_slur(numerals) + slurs.UNIT


def test_a_tie_to_a_hidden_note_keeps_the_engravers_curve():
    page = render((DATA / "debussy-voiles-bar-17.musicxml").read_bytes(), AnnotationList(annotations=[])).svgs[0]
    assert page.count('class="tie"') == 8
