import io
import json
import re
import time
from itertools import pairwise
import xml.etree.ElementTree as ET
from pathlib import Path

import music21
import pytest
from PIL import Image
from pypdf import PdfReader

from engine import overlay, page_key, part_writing, text
from engine.annotate import render
from engine.annotations import AnnotationList
from engine.overlay import ARROW, ERROR, NUMERAL_SIZE, PageLayout
from engine.render import score_index
from tools import engraving_check
from tools.page_gate import boxes, cover, limits, outline, points, printed_words

LINDENBAUM = (Path(music21.__file__).parent / "corpus/schubert/Lindenbaum.xml").read_bytes()
RED, MAGENTA = (0xD5, 0x00, 0x00), (0xAA, 0x33, 0x77)


def _count(png: bytes, colour: tuple[int, int, int], tolerance: int = 40) -> int:
    pixels = Image.open(io.BytesIO(png)).convert("RGB").getdata()  # noqa
    return sum(1 for p in pixels if all(abs(a - b) <= tolerance for a, b in zip(p, colour)))


def _ref(measure, beat, staff, pitch):
    return {"measure": measure, "beat": beat, "staff": staff, "pitch": pitch}


EB4, D4 = _ref(4, 1.33, 2, "Eb4"), _ref(4, 2.33, 2, "D4")


def _page(chopin, items, measures=(1, 8), **kwargs):
    return render(chopin, AnnotationList.model_validate({"annotations": items}), measures=measures, **kwargs)


def test_fault_marks_are_red_and_analysis_arrows_are_not(chopin):
    fault = [
        {"type": "voice_leading", "kind": "ring", "from_note": EB4, "label": "r"},
        {"type": "voice_leading", "kind": "line", "from_note": EB4, "to_note": D4},
        {"type": "voice_leading", "kind": "arrow", "from_note": EB4, "to_note": D4, "label": "R"},
    ]
    analysis = [{"type": "voice_leading", "kind": "arrow", "from_note": EB4, "to_note": D4, "label": "4–3"}]
    red, plain = _page(chopin, fault), _page(chopin, analysis)
    assert _count(red.png(1), RED) > 200 and _count(red.png(1), MAGENTA) < 20
    assert _count(plain.png(1), MAGENTA) > 200 and _count(plain.png(1), RED) < 20
    assert ARROW in plain.svgs[0] and ERROR not in plain.svgs[0]


def test_bracket_and_ring_are_drawn_in_red_pixels(chopin):
    page = _page(chopin, [
        {"type": "voice_leading", "kind": "bracket", "from_note": EB4, "to_note": D4, "label": "S"},
        {"type": "voice_leading", "kind": "ring", "from_note": D4, "label": "r"},
    ])
    assert _count(page.png(1), RED) > 120

def test_identical_marks_on_the_same_notes_are_drawn_once(chopin):
    ring = {"type": "voice_leading", "kind": "ring", "from_note": EB4, "label": "r"}
    once = _page(chopin, [ring]).svgs[0]
    twice = _page(chopin, [ring, ring]).svgs[0]
    assert twice.count("<ellipse") == once.count("<ellipse") and twice.count(">r<") == once.count(">r<") == 2

def test_two_callouts_on_one_note_sit_side_by_side(chopin):
    at = {"measure": 3, "beat": 2}
    svg = _page(chopin, [{"type": "callout", "at": at, "number": 1}, {"type": "callout", "at": at, "number": 2}]).svgs[0]
    centres = sorted(int(float(x)) for x in re.findall(r'<circle[^>]* cx="([-\d.]+)"', svg))
    assert len(centres) == 2 and centres[1] - centres[0] >= 380


def test_parallel_pair_has_one_label_between_its_two_lines(chopin):
    pair = [{"type": "voice_leading", "kind": "line", "from_note": _ref(4, 1.33, 1, "D6"), "to_note": _ref(4, 2.33, 1, "G5")},
            {"type": "voice_leading", "kind": "line", "from_note": _ref(4, 1.33, 2, "F3"), "to_note": _ref(4, 2.33, 2, "F3"), "label": "P5"}]
    svg = _page(chopin, pair).svgs[0]
    assert svg.count(">P5<") == 2
    ys = [float(y) for y in re.findall(r'<line[^>]* y1="([-\d.]+)"', svg)][-2:]
    text_y = float(re.search(r'<text[^>]* y="([-\d.]+)"[^>]*>P5<', svg).group(1))
    assert min(ys) < text_y < max(ys)


def test_nct_names_are_normalised_in_any_case(chopin):
    note = _ref(4, 2.67, 1, "C5")
    for given, shown in (("p", "PT"), ("pt", "PT"), ("PT", "PT"), ("app", "APP"), ("Neighbor", "NT"), ("sus", "SUS")):
        svg = _page(chopin, [{"type": "nct", "note": note, "label": given}]).svgs[0]
        assert f">{shown}<" in svg, given


def test_function_brackets_span_their_run_and_are_named_in_words(chopin, chopin_annotations):
    page = render(chopin, chopin_annotations, measures=(1, 8), view="harmony")
    layout = page.layouts[-1]
    sequence = layout.numeral_seq
    brackets = [re.findall(r"M(\d+),[\d.]+ L\d+,[\d.]+ L(\d+),", path.get("d")) for path in layout.over.iter(f"{overlay.S}path")
                if path.get("stroke-linejoin") == "round" and path.get("d", "").count("L") == 3]
    spans = [(int(a), int(b)) for found in brackets for a, b in found]
    assert spans
    starts = {round(entry[4]) for entry in sequence}
    nexts = {round(entry[4]) - 60 for entry in sequence} | {round(layout.systems[entry[2]].right - 30) for entry in sequence}
    for x0, x1 in spans:
        assert x0 in starts
        assert x1 in nexts
    function_words = {"tonic", "pre-dom.", "dominant"}
    words = [t.text for t in layout.over.iter(f"{overlay.S}text")]
    assert sum(word in function_words for word in words) >= len(spans) and not {"T", "PD", "D"} & set(words)


def test_no_brackets_without_function(chopin):
    items = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "Eb"},
             {"type": "harmony", "at": {"measure": 2, "beat": 1}, "label": "V7"}]
    svg = _page(chopin, items).svgs[0]
    assert "tonic" not in svg and "dominant" not in svg and ">T<" not in svg


def test_cadence_box_hangs_under_the_numeral_in_force(chopin, chopin_annotations):
    items = [a.model_dump(exclude_none=True) for a in chopin_annotations.annotations if a.type == "harmony"]
    items.append({"type": "cadence", "at": {"measure": 4, "beat": 3}, "label": "PAC"})
    page = render(chopin, AnnotationList.model_validate({"annotations": items}), measures=(1, 8))
    layout = page.layouts[-1]
    rect = next(r for r in layout.over.iter(f"{overlay.S}rect") if r.get("fill") == "#ffffff")
    centre = float(rect.get("x")) + float(rect.get("width")) / 2
    earlier = [e for e in layout.numeral_seq if e[0] <= (layout.index.measure(4).index, 3)][-1]
    *chords, _ = layout.under_staff[earlier[2]]
    assert abs(centre - earlier[3]) < 5 and float(rect.get("y")) > max(mark.bottom for mark in chords if mark.x < centre < mark.right)


def test_key_label_sits_just_before_the_first_numeral(chopin, chopin_annotations):
    page = render(chopin, chopin_annotations, measures=(1, 8))
    layout = page.layouts[-1]
    label, box = next(item for item in layout.harmony_labels if item[0].endswith(":"))
    first = layout.numeral_seq[0][4]
    system = layout.systems[layout.numeral_seq[0][2]]
    assert box.x >= system.left + 80 - 1
    assert abs((first - box.right) - 0.4 * NUMERAL_SIZE) < 5 or box.x == pytest.approx(system.left + 80, abs=1)
    assert first - box.right < 6 * NUMERAL_SIZE


@pytest.mark.parametrize("measures", [(1, 8), (5, 8)])
def test_a_section_is_named_in_any_excerpt_that_shows_part_of_it(chopin, chopin_annotations, measures):
    assert "ornamented repeat" in render(chopin, chopin_annotations, measures=measures, view="form").svgs[0]


def test_an_excerpt_that_draws_the_pickup_names_its_section_over_the_pickup():
    score = (Path(__file__).parent / "data" / "chopin_prelude_op28_no4_reading.musicxml").read_bytes()
    section = AnnotationList.model_validate({"annotations": [
        {"type": "phrase", "start": {"measure": 0}, "end": {"measure": 3}, "label": "A"}]})
    boxes = [re.search(r'<rect x="(\d+)"[^>]*/><text[^>]*>A<', render(score, section, measures=measures, view="form").svgs[0])[1]
             for measures in [(0, 3), (1, 3)]]
    assert boxes[0] == boxes[1]


def test_fault_arrow_words_are_the_ones_part_writing_emits():
    from engine import part_writing
    from engine.annotations import FAULT_ARROW_LABELS

    assert {part_writing.LABELS[rule] for rule in part_writing.ARROWS} == FAULT_ARROW_LABELS


DATA = Path(__file__).parent / "data"


def _chorale(name, marks, measures):
    score = (DATA / f"part_writing_{name}.musicxml").read_bytes()
    return render(score, AnnotationList.model_validate({"annotations": marks}), measures=measures)


def _vl(kind, a, b=None, label=""):
    return {"type": "voice_leading", "kind": kind, "from_note": a, "label": label, **({"to_note": b} if b else {})}


def _word(layout, string):
    node = [t for t in layout.over.iter(f"{overlay.S}text") if t.text == string][-1]
    width = text.width(string, overlay.LABEL_SIZE)
    y = float(node.get("y"))
    return overlay.Box(float(node.get("x")), y - overlay.LABEL_SIZE * 0.75, width, overlay.LABEL_SIZE)


def test_spacing_bracket_keeps_off_lyrics_and_its_word_off_the_bracket():
    page = _chorale("bwv245.14", [_vl("bracket", _ref(9, 3.0, 1, "E5"), _ref(9, 3.0, 2, "C#4"), "S")], (1, 16))
    layout = page.layouts[-1]
    path = next(p for p in layout.over.iter(f"{overlay.S}path") if p.get("d", "").count("L") == 3)
    x, ys = [float(v) for v in re.findall(r"L([-\d.]+),([-\d.]+)", path.get("d"))[0]][0], [float(v) for _, v in re.findall(r"L([-\d.]+),([-\d.]+)", path.get("d"))[:2]]
    words = [w for system in layout.systems for w in system.words]
    assert not any(w.x < x + 30 and w.right > x - 30 and w.y < max(ys) and w.bottom > min(ys) for w in words)
    word = _word(layout, "S")
    assert not (word.x - 30 < x < word.right + 30 and word.y < max(ys) and word.bottom > min(ys))


def test_overlap_rings_both_notes_with_one_code_and_no_leader():
    page = _chorale("bwv64.4", [_vl("ring", _ref(14, 4.0, 1, "A4"), label="VO"), _vl("ring", _ref(14, 1.0, 2, "B4"))], (13, 14))
    svg = page.svgs[0]
    assert len(re.findall(r'<ellipse[^>]*stroke="#D50000"', svg)) == 2 and svg.count(">VO<") == 2
    assert 'stroke-width="20"' not in svg

def test_each_ring_has_its_own_code_beside_it(chopin):
    svg = _page(chopin, [{"type": "voice_leading", "kind": "ring", "from_note": _ref(1, 1.33, 2, "G3"), "label": "VC"},
                         {"type": "voice_leading", "kind": "ring", "from_note": _ref(1, 1.33, 2, "Eb4"), "label": "r"}]).svgs[0]
    assert svg.count(">VC<") == 2 and svg.count(">r<") == 2 and ">r VC<" not in svg


def test_direct_octave_word_sits_under_the_lower_voice_when_the_staves_are_apart():
    page = _chorale("bwv418", [_vl("line", _ref(0, 1.0, 1, "E4"), _ref(1, 1.0, 1, "A4")),
                        _vl("line", _ref(0, 1.0, 4, "A2"), _ref(1, 1.0, 4, "A3"), "H8")], (0, 1))
    layout = page.layouts[-1]
    lower = max(float(line.get("y1")) for line in layout.over.iter(f"{overlay.S}line"))
    assert _word(layout, "H8").y > lower - 200


def _functions(chopin, spec):
    items = [{"type": "harmony", "at": {"measure": m, "beat": b}, "label": label, "function": f, **({"key": k} if k else {})}
             for m, b, label, f, k in spec]
    return _page(chopin, items, view="harmony").svgs[0]


def _function_paths(svg):
    return [[tuple(map(float, point)) for point in re.findall(r"([-\d.]+),([-\d.]+)", d)]
            for d in re.findall(r'<path d="(M[\d,. L-]+)"[^>]*stroke-width="26"', svg) if "C" not in d]


def test_function_run_ends_where_the_key_changes(chopin):
    svg = _functions(chopin, [(1, 1, "I", "T", "Eb"), (2, 1, "I", "T", "Bb")])
    assert svg.count(">tonic<") == 2

def test_function_bracket_is_open_at_a_system_break_and_names_its_word_without_brackets(chopin):
    svg = _functions(chopin, [(1, 1, "I", "T", "Eb"), (3, 1, "I", "T", None)])
    first, second = _function_paths(svg)
    assert first[-1][1] == first[-2][1] and first[0][1] != first[1][1]
    assert second[0][1] == second[1][1] and second[-1][1] != second[-2][1]
    assert "(tonic)" not in svg and svg.count(">tonic<") == 2


def _function_words(chopin, chords):
    layout = _page(chopin, [{"type": "harmony", "at": {"measure": measure, "beat": beat}, "label": label, "function": function, **({"key": key} if key else {})}
                            for measure, beat, label, function, key in chords]).layouts[0]
    return [(string, box) for string, box in layout.texts if string in overlay.FUNCTION_NAMES.values()], [string for string, _ in layout.texts]


def test_short_function_brackets_are_named_in_words_that_stand_apart(chopin):
    chords = [(1, 1, "I", "T", "Eb"), (1, 1.33, "V", "D", None), (1, 1.67, "I", "T", None), (1, 2, "IV", "PD", None), (1, 2.33, "V", "D", None),
              (1, 2.67, "I", "T", None), (3, 1, "I", "T", None), (4, 1, "V", "D", None)]
    named, everything = _function_words(chopin, chords)
    first_line = [(string, box) for string, box in named if box.y == named[0][1].y]
    assert [string for string, _ in first_line] == ["tonic", "dominant", "tonic", "pre-dom.", "dominant", "tonic"]
    assert all(b.x - a.right > overlay.LABEL_PAD for (_, a), (_, b) in pairwise(first_line))
    assert not {"T", "PD", "D"} & set(everything)


def test_a_function_word_whose_middle_cannot_stay_inside_its_bracket_is_left_out():
    brackets_of_mozart_k457_2_last_line = [
        (2909, 4998, "T"), (5058, 7319, "D"), (7379, 9468, "T"), (9528, 11975, "D"), (12035, 15242, "T"), (15302, 16445, "D"), (16505, 16997, "T"),
        (17057, 18200, "D"), (18260, 18752, "T"), (18812, 19977, "D")]
    size, centres = overlay._function_words(brackets_of_mozart_k457_2_last_line, 1312, 20007)
    assert size == overlay.LABEL_SIZE and [n for n, centre in enumerate(centres) if centre is None] == [6]
    assert all(centre is None or x0 <= centre <= x1 for (x0, x1, _), centre in zip(brackets_of_mozart_k457_2_last_line, centres))
    size, centres = overlay._function_words([(3000 * n, 3000 * n + 2900, "T") for n in range(3)], 0, 9000)
    assert size == overlay.FUNCTION_SIZE and centres == [1450, 4450, 7450]
    assert overlay._function_words([(5900, 6000, "D")], 0, 6000)[1] == [None]


def test_cadential_six_four_continues_into_the_next_dominant(chopin):
    items = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "Cad64", "key": "Eb"},
             {"type": "harmony", "at": {"measure": 1, "beat": 2}, "label": "V7"},
             {"type": "harmony", "at": {"measure": 2, "beat": 1}, "label": "I"}]
    svg = _page(chopin, items).svgs[0]
    assert svg.count(">V<") == 1 and ">cad.<" not in svg and svg.count(">-<") == 2
    other = _page(chopin, [items[0], {**items[2], "at": {"measure": 1, "beat": 2}}]).svgs[0]
    assert other.count(">V<") == 1 and ">-<" not in other


def test_abrsm_style_writes_the_cadential_six_four_as_ic_then_v(chopin):
    items = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "Cad64", "key": "Eb"},
             {"type": "harmony", "at": {"measure": 1, "beat": 2}, "label": "V7"},
             {"type": "harmony", "at": {"measure": 2, "beat": 1}, "label": "I"}]
    page = render(chopin, AnnotationList.model_validate({"annotations": items, "style": "abrsm"}), measures=(1, 8))
    svg = page.svgs[0]
    assert ">-<" not in svg and svg.count(">V<") == 1

def _unresolved(direction):
    score = (Path(__file__).parent / "data/part_writing_bwv336.musicxml").read_bytes()
    mark = {"type": "voice_leading", "kind": "arrow", "label": "R", "from_note": _ref(2, 3.0, 1, "G#4"),
            "to_note": _ref(2, 4.0, 1, "C#5"), **({"direction": direction} if direction else {})}
    return render(score, AnnotationList.model_validate({"annotations": [mark]}), measures=(1, 3)).svgs[0]


def test_unresolved_tendency_tone_gets_a_small_arrow_beside_it_pointing_where_it_should_go():
    up, down = _unresolved("up"), _unresolved("down")
    for svg, sign in ((up, -1), (down, 1)):
        shaft = re.search(rf'<line x1="(\d+)" y1="(\d+)" x2="(\d+)" y2="(\d+)" stroke="{ERROR}"', svg)
        x1, y1, x2, y2 = map(int, shaft.groups())
        assert x1 == x2 and abs(y2 - y1) < 400
        assert (y2 - y1) * sign > 0
    assert ">R<" in up


def _draft_marks(name):
    from engine.part_writing import as_text
    from engine.render import load_toolkit
    from engine.score import ScoreIndex

    score = (DATA / f"part_writing_{name}.musicxml").read_bytes()
    marks = []
    for line in as_text(ScoreIndex(load_toolkit(score).getMEI())).splitlines():
        found = re.match(r'\s+draw (\w+) (\{.*?\})(?: -> (\{.*?\}))?(?: label "([^"]*)")?(?: direction "(\w+)")?$', line)
        if found:
            kind, a, b, label, direction = found.groups()
            marks.append({"type": "voice_leading", "kind": kind, "label": label or "", "from_note": json.loads(a),
                          **({"to_note": json.loads(b)} if b else {}), **({"direction": direction} if direction else {})})
    return score, marks


@pytest.fixture
def spied(monkeypatch):
    seen = {"rings": [], "arrows": []}
    place, arrow = PageLayout._place_ring_codes, PageLayout._draw_unresolved

    def fresh(layout):
        if seen.get("layout") is not layout:
            seen.update(layout=layout, rings=[], arrows=[])

    def place_codes(self, rings):
        fresh(self)
        seen["rings"] += [(system, ring, labels) for system, ring, labels, _ in rings]
        return place(self, rings)

    def draw_arrow(self, mark, system, note):
        fresh(self)
        before = [box for box in system.content]
        count = len(list(self.over))
        arrow(self, mark, system, note)
        seen["arrows"].append((before, note, list(self.over)[count:]))

    monkeypatch.setattr(PageLayout, "_place_ring_codes", place_codes)
    monkeypatch.setattr(PageLayout, "_draw_unresolved", draw_arrow)
    return seen


def _gap(a, b):
    return ((max(a.x - b.right, b.x - a.right, 0)) ** 2 + (max(a.y - b.bottom, b.y - a.bottom, 0)) ** 2) ** 0.5


@pytest.mark.parametrize("name, bars", [("bwv418", (11, 11)), ("bwv245.14", (9, 9)), ("bwv102.7", (2, 2)), ("bwv336", (1, 3))])
def test_each_ring_code_is_nearest_its_own_ring(name, bars, spied):
    score, marks = _draft_marks(name)
    page = render(score, AnnotationList.model_validate({"annotations": marks}), measures=bars)
    layout = page.layouts[-1]
    rings = [(ring, " ".join(labels)) for _, ring, labels in spied["rings"] if labels]
    assert rings
    words = [(overlay.Box(float(t.get("x")) - text.width(t.text, overlay.LABEL_SIZE) / 2, float(t.get("y")) - overlay.LABEL_SIZE * 0.75,
                          text.width(t.text, overlay.LABEL_SIZE), overlay.LABEL_SIZE), t.text)
             for t in layout.over.iter(f"{overlay.S}text") if t.get("fill") == ERROR]
    for ring, code in rings:
        own = [box for box, string in words if string == code and min(rings, key=lambda other: _gap(box, other[0]))[0] is ring]
        assert own, f"{name} {bars}: no {code!r} stands nearest the ring at {round(ring.cx)},{round(ring.cy)}"


@pytest.mark.parametrize("name, bars", [("tendency", (1, 6)), ("bwv102.7", (5, 5)), ("bwv64.4", (12, 12)), ("bwv64.4", (7, 7))])
def test_unresolved_arrow_stays_by_its_own_note_and_off_other_notes_and_stems(name, bars, spied):
    score, marks = _draft_marks(name)
    render(score, AnnotationList.model_validate({"annotations": marks}), measures=bars)
    assert spied["arrows"]
    for before, note, drawn in spied["arrows"]:
        line = next(e for e in drawn if e.tag == f"{overlay.S}line")
        xs = [float(line.get("x1")), float(line.get("x2"))]
        ys = [float(line.get("y1")), float(line.get("y2"))]
        arrow = overlay.Box(min(xs) - 75, min(ys) - 75, max(xs) - min(xs) + 150, max(ys) - min(ys) + 150)
        others = [box for box in before if box is not note and not (box.width < 100 and box.height < 100)]
        assert not [box for box in others if _gap(box, arrow) < 60], f"{name} {bars}: arrow touches a note or stem"
        ahead = overlay.Box(arrow.x, arrow.bottom, arrow.width, 400) if float(line.get("y2")) > float(line.get("y1")) else overlay.Box(arrow.x, arrow.y - 400, arrow.width, 400)
        assert not [box for box in others if box.width > 100 and _gap(box, ahead) == 0], f"{name} {bars}: arrow points at a note"
        straight = abs(float(line.get("x1")) - note.cx) < 1
        between = [box for box in before if straight and box.x < arrow.right and box.right > arrow.x
                   and (arrow.bottom <= box.cy <= note.y if arrow.cy < note.cy else note.bottom <= box.cy <= arrow.y)]
        nearest = min([note] + between, key=lambda box: _gap(box, arrow))
        assert _gap(nearest, arrow) <= (450 if straight else 330), f"{name} {bars}: arrow is detached from its note"


@pytest.mark.parametrize("name, bar", [("bwv64.4", 7), ("bwv64.4", 12), ("bwv102.7", 5)])
def test_unresolved_arrow_and_its_code_keep_off_the_staff_on_the_side_away_from_the_stem(name, bar, spied):
    score, marks = _draft_marks(name)
    page = render(score, AnnotationList.model_validate({"annotations": marks}), measures=(bar, bar))
    (_, note, drawn), = spied["arrows"]
    line = next(e for e in drawn if e.tag == f"{overlay.S}line")
    code = next(e for e in drawn if e.tag == f"{overlay.S}text" and e.text == "R")
    system = next(s for s in page.layouts[-1].systems if any(b.y <= note.cy <= b.bottom for m in s.measures for b in m.lines))
    staff = next(box for m in system.measures for box in m.lines if box.y <= note.cy <= box.bottom and box.x <= note.cx <= box.right)
    y1, y2 = float(line.get("y1")), float(line.get("y2"))
    code_y = float(code.get("y")) - overlay.LABEL_SIZE * 0.34
    below = y1 > note.cy
    if below:
        assert min(y1, y2) > staff.bottom + overlay.LABEL_PAD, "the arrow sits on the staff"
        assert code_y - overlay.LABEL_SIZE / 2 > staff.bottom + overlay.LABEL_PAD, "the R sits on the staff"
    else:
        assert max(y1, y2) < staff.y - overlay.LABEL_PAD, "the arrow sits on the staff"
        assert code_y + overlay.LABEL_SIZE / 2 < staff.y - overlay.LABEL_PAD, "the R sits on the staff"
    assert abs(code_y - y1) < 1, "the R is not at the arrow's tail"


@pytest.mark.parametrize("name", ["bwv64.4", "bwv102.7", "bwv418", "bwv245.14"])
def test_every_fault_code_the_draft_proposes_is_drawn_on_the_whole_chorale(name):
    from collections import Counter

    from engine.render import load_toolkit
    from engine.score import ScoreIndex

    score, marks = _draft_marks(name)
    index = ScoreIndex(load_toolkit(score).getMEI())
    page = render(score, AnnotationList.model_validate({"annotations": marks}), measures=(index.measures[0].number, index.measures[-1].number))
    listed = Counter(m["label"] for m in {json.dumps(m, sort_keys=True): m for m in marks if m["label"]}.values())
    drawn = Counter(code for t in page.layouts[-1].over.iter(f"{overlay.S}text") if t.get("fill") == ERROR for code in t.text.split())
    assert listed and all(drawn[code] >= count for code, count in listed.items()), f"{name}: listed {dict(listed)}, drawn {dict(drawn)}"


@pytest.mark.parametrize("name, bars", [("bwv102.7", (2, 2)), *((name, None) for name in sorted(
    p.stem.replace("part_writing_", "") for p in (Path(__file__).parent / "data").glob("part_writing_*.musicxml")))])
def test_no_ring_code_sits_on_a_staff(name, bars, spied):
    from engine.render import load_toolkit
    from engine.score import ScoreIndex

    score, marks = _draft_marks(name)
    if not any(m["kind"] == "ring" and m["label"] for m in marks):
        pytest.skip("no ring codes")
    if bars is None:
        index = ScoreIndex(load_toolkit(score).getMEI())
        first, last = index.measures[0].number, index.measures[-1].number
        bars = (first, min(last, first + 31))
    page = render(score, AnnotationList.model_validate({"annotations": marks}), measures=bars)
    layout = page.layouts[-1]
    codes = {" ".join(labels) for _, _, labels in spied["rings"] if labels}
    words = [(overlay.Box(float(t.get("x")), float(t.get("y")) - overlay.LABEL_SIZE * 0.84,
                          text.width(t.text, overlay.LABEL_SIZE), overlay.LABEL_SIZE), t.text)
             for t in layout.over.iter(f"{overlay.S}text") if t.get("fill") == ERROR and t.text in codes]
    assert words
    on = [(string, round(box.cx), round(box.cy)) for box, string in words if any(layout._on_staff(system, box) for system in layout.systems)]
    assert not on, f"{name} {bars}: codes on a staff: {on}"


def _codes_drawn(layout, spied):
    codes = {" ".join(labels) for _, _, labels in spied["rings"] if labels}
    return [(overlay.Box(float(t.get("x")), float(t.get("y")) - overlay.LABEL_SIZE * 0.84,
                         text.width(t.text, overlay.LABEL_SIZE), overlay.LABEL_SIZE), t.text)
            for t in layout.over.iter(f"{overlay.S}text") if t.get("fill") == ERROR and t.text in codes]


def _whole(name):
    from engine.render import load_toolkit
    from engine.score import ScoreIndex

    index = ScoreIndex(load_toolkit((DATA / f"part_writing_{name}.musicxml").read_bytes()).getMEI())
    first, last = index.measures[0].number, index.measures[-1].number
    return first, min(last, first + 31) if sum(1 for m in index.measures if m.number > 0) > 32 else last


CHORALES = sorted(p.stem.replace("part_writing_", "") for p in DATA.glob("part_writing_*.musicxml"))


@pytest.mark.parametrize("name", CHORALES)
def test_no_ring_code_touches_a_notehead_accidental_or_stem(name, spied):
    score, marks = _draft_marks(name)
    if not any(m["kind"] == "ring" and m["label"] for m in marks):
        pytest.skip("no ring codes")
    page = render(score, AnnotationList.model_validate({"annotations": marks}), measures=_whole(name))
    layout = page.layouts[-1]
    words = _codes_drawn(layout, spied)
    assert words
    hit = [(string, round(box.cx), round(box.cy)) for box, string in words for system in layout.systems
           if any(o.x < box.right and o.right > box.x and o.y < box.bottom and o.bottom > box.y for o in system.notes)]
    assert not hit, f"{name}: codes on a note: {hit}"


def test_a_ring_code_is_nearer_its_own_ring_than_any_unringed_note(spied):
    score, marks = _draft_marks("bwv404")
    page = render(score, AnnotationList.model_validate({"annotations": marks}), measures=_whole("bwv404"))
    layout = page.layouts[-1]
    rings = [ring for _, ring, labels in spied["rings"] if labels]
    words = _codes_drawn(layout, spied)
    for box, string in words:
        ring = min(rings, key=lambda r: _gap(box, r))
        system = next(s for s in layout.systems if s.staff_top - 2000 < box.cy < s.staff_bottom + 2000)
        unringed = [h for h in system.heads if not any(r.x <= h.cx <= r.right and r.y <= h.cy <= r.bottom for r in rings)]
        nearest = min(unringed, key=lambda h: _gap(box, h))
        assert _gap(box, ring) < _gap(box, nearest), f"{string} at {round(box.cx)},{round(box.cy)} stands nearer an unringed note"


@pytest.mark.parametrize("name, bars, draws", [("bwv197.5", (8, 14), 1), ("bwv245.40", (0, 28), 2)])
def test_room_for_codes_opens_in_one_step_and_only_where_it_helps(name, bars, draws, monkeypatch):
    count = [0]
    original = PageLayout.draw

    def spy(self, *args, **kwargs):
        count[0] += 1
        return original(self, *args, **kwargs)

    monkeypatch.setattr(PageLayout, "draw", spy)
    score, marks = _draft_marks(name)
    render(score, AnnotationList.model_validate({"annotations": marks}), measures=bars)
    assert count[0] <= draws


@pytest.mark.parametrize("name, bars", [("bwv102.7", (2, 2)), ("bwv418", (11, 11)), ("bwv245.40", (0, 28))])
def test_ring_codes_keep_clear_space(name, bars, spied):
    score, marks = _draft_marks(name)
    page = render(score, AnnotationList.model_validate({"annotations": marks}), measures=bars)
    layout = page.layouts[-1]
    for box, string in _codes_drawn(layout, spied):
        margin = overlay.LABEL_PAD / 2 - 1
        clear = overlay.Box(box.x - margin, box.y - margin, box.width + 2 * margin, box.height + 2 * margin)
        for system in layout.systems:
            hit = [o for o in system.content + system.words if layout._meets(clear, o)
                   and not (o.x <= box.x + 1 and o.right >= box.right - 1 and o.y <= box.y + 1 and o.bottom >= box.bottom - 1)]
            assert not hit, f"{name}: {string} at {round(box.cx)},{round(box.cy)} touches {[(round(o.x), round(o.y)) for o in hit]}"


def _key_text(svg: str) -> str:
    group = re.search(r'<g class="page-key">(.*?)</g>', svg, re.S)
    return " ".join(re.findall(r">([^<]+)</text>", group.group(1))) if group else ""


def _key_sizes(svg: str) -> set[str]:
    group = re.search(r'<g class="page-key">(.*?)</g>', svg, re.S)
    return set(re.findall(r'font-size="(\d+)px"', group.group(1)))


def test_page_key_is_off_by_default(chopin, chopin_annotations):
    assert 'class="page-key"' not in render(chopin, chopin_annotations, measures=(1, 8)).svgs[0]


def test_page_key_explains_exactly_the_signs_on_the_page(chopin, chopin_annotations):
    key = _key_text(render(chopin, chopin_annotations, measures=(1, 8), key=True).svgs[0])
    for said in ("1 Begin here: each number is explained in the text below.", "E♭: the key: home is E♭ major", "I, V the chord on the 1st, 5th note of the key",
                 "small letters (ii, vi) are minor chords", "small numbers count", "V/ii V, as if ii were home", "° a narrow, tense chord", "tonic home",
                 "pre-dom. moving away from home", "dominant tension that wants to go home", "a a section; if the letter returns, so does the music", "PAC a full close",
                 "PT passes between two chord notes, NT steps away and back, APP clashes first", "a note that leads to the next one"):
        assert said in key, said
    for unused in ("SUS", "HC", "IAC", "red", "another good way", "in common", "misread", "ø", "lowered", "Ger", "b, c, d"):
        assert unused not in key.split() and (" " not in unused or unused not in key), unused


def test_page_key_explains_a_chord_in_grey_only_where_one_is_drawn(chopin, chopin_annotations):
    without = [mark for mark in chopin_annotations.annotations if not (mark.type == "harmony" and (mark.at.measure, mark.at.beat) == (5, 1))]
    said = "(…) the chord from the line before still sounds"
    for marks, explained in ((without, True), (chopin_annotations.annotations, False)):
        page = render(chopin, chopin_annotations.model_copy(update={"annotations": marks}), measures=(1, 8), key=True)
        assert (said in _key_text(page.svgs[0])) is explained


def test_page_key_begins_with_begin_here_when_no_number_is_drawn(chopin):
    key = _key_text(_page(chopin, [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "Eb"}], key=True).svgs[0])
    assert key == "Begin here: what the signs mean. E♭: the key: home is E♭ major I the chord on the 1st note of the key"


@pytest.mark.parametrize("style, said", [("current", "V 7 small numbers count"), ("figured_bass", "V 7 small numbers count"),
                                         ("abrsm", "b at the end: the chord’s 2nd note is the lowest V 7 with a 7 the chord has one more note")])
def test_page_key_explains_inversions_in_the_words_of_the_style(chopin, style, said):
    chords = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "V7", "key": "Eb"}, {"type": "harmony", "at": {"measure": 2, "beat": 1}, "label": "I6"}]
    key = _key_text(render(chopin, AnnotationList.model_validate({"style": style, "annotations": chords}), measures=(1, 8), key=True).svgs[0])
    assert said in key
    assert ("small numbers" in key) != (style == "abrsm")


def test_page_key_explains_a_sign_before_a_figure(chopin):
    chords = {"style": "figured_bass", "annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "V", "key": "f"}]}
    key = _key_text(render(chopin, AnnotationList.model_validate(chords), measures=(1, 8), key=True).svgs[0])
    assert "small numbers count" in key and "♮ before a number: the note it counts has that sign" in key


def test_page_key_says_where_home_moves_to_three_times_at_most(chopin):
    keys = ["Eb", "f", "Eb", "Bb", "c", "Ab"]
    items = [{"type": "harmony", "at": {"measure": bar, "beat": 1}, "label": "V" if key.isupper() or key[0].isupper() else "i", "key": key} for bar, key in enumerate(keys, 1)]
    key = _key_text(_page(chopin, items, key=True).svgs[0])
    assert "E♭: the key: home is E♭ major f: home is now F minor B♭: home is now B♭ major c: home is now C minor" in key and "A♭" not in key
    late = _key_text(_page(chopin, [{key: value for key, value in items[0].items() if key != "key"}, *items[1:]], key=True).svgs[0])
    assert "f: home is now F minor" in late and "the key:" not in late


def test_page_key_tells_a_common_tone_chord_from_a_chord_named_by_its_note(chopin):
    items = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "CT°7", "key": "Eb"}, {"type": "harmony", "at": {"measure": 2, "beat": 1}, "label": "B7"}]
    key = _key_text(_page(chopin, items, key=True).svgs[0])
    assert "a tense chord sharing a note with the next" in key and "B7 a chord built on the note of that name" in key
    assert "built on the note" not in _key_text(_page(chopin, items[:1], key=True).svgs[0])


def test_page_key_names_a_key_that_only_a_second_reading_shows(chopin):
    items = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "Eb"},
             {"type": "alternative", "start": {"measure": 1, "beat": 1}, "end": {"measure": 1}, "label": "Ab: V"}]
    assert "another good way to hear these chords; A♭: home is A♭ major" in _key_text(_page(chopin, items, key=True).svgs[0])


@pytest.mark.parametrize("label, said", [("PAC", "a full close"), ("perfect cadence", "a full close"), ("imperfect", "a pause, like a comma"),
                                         ("interrupted", "a turn to an unexpected chord"), ("plagal", "a soft close, as in Amen"), ("modal", "a kind of close")])
def test_page_key_knows_the_names_of_cadences(chopin, label, said):
    key = _key_text(_page(chopin, [{"type": "cadence", "at": {"measure": 2, "beat": 1}, "label": label}], key=True).svgs[0])
    assert key.endswith(f"{label} {said}")


def test_the_pdf_says_its_callouts_are_explained_in_the_chat_and_the_card_says_below(chopin, chopin_annotations):
    engraving = render(chopin, chopin_annotations, measures=(1, 8), key=True)
    printed = " ".join(PdfReader(io.BytesIO(engraving.pdf())).pages[0].extract_text().split())
    assert "explained in the chat" in printed and "text below" not in printed
    assert "text below" in _key_text(engraving.preview.svgs[0])


BAR_2 = {"measure": 2, "beat": 1}
NO_TIME = {"start": BAR_2, "end": BAR_2}


@pytest.mark.parametrize("mark", [
    {"type": "phrase", **NO_TIME, "label": "A"},
    {"type": "phrase", **NO_TIME, "label": "first theme"},
    {"type": "phrase", **NO_TIME},
    {"type": "phrase", "start": {"measure": 2, "beat": 2}, "end": BAR_2, "label": "A"},
    {"type": "region", **NO_TIME, "label": "pedal on E"},
    {"type": "region", **NO_TIME, "label": "pedal on E", "staff": 2},
    {"type": "harmony", "at": BAR_2, "label": ""},
    {"type": "harmony", "at": BAR_2, "label": " "},
])
def test_a_mark_that_draws_nothing_does_not_count_as_drawn(chopin, mark):
    page = _page(chopin, [mark], key=True)
    assert (page.marked, page.key_drawn) == (False, False)


@pytest.mark.parametrize("mark", [
    {"type": "phrase", "start": BAR_2, "end": {"measure": 3}, "label": "A"},
    {"type": "phrase", "start": BAR_2, "end": {"measure": 3}},
    {"type": "region", "start": BAR_2, "end": {"measure": 3}, "label": "pedal on E"},
    {"type": "alternative", "start": BAR_2, "end": {"measure": 3}, "label": ""},
    {"type": "harmony", "at": BAR_2, "label": "V"},
    {"type": "cadence", "at": BAR_2, "label": "HC"},
    {"type": "callout", "at": BAR_2, "number": 1},
    {"type": "nct", "note": EB4, "label": "PT"},
    {"type": "voice_leading", "kind": "ring", "from_note": EB4},
    *({"type": "voice_leading", "kind": kind, "from_note": EB4, "to_note": D4} for kind in ("line", "arrow", "bracket")),
])
def test_one_mark_of_any_kind_counts_as_drawn(chopin, mark):
    assert _page(chopin, [mark], key=True).marked


def test_page_key_names_exactly_the_part_writing_codes_drawn():
    path = Path(__file__).parent / "data" / "part_writing_bwv102.7.musicxml"
    marks = [{"type": "voice_leading", "kind": "ring", "from_note": _ref(1, 3, 4, "Ab3"), "label": "VO"},
             {"type": "voice_leading", "kind": "ring", "from_note": _ref(1, 2, 3, "G3")},
             {"type": "voice_leading", "kind": "line", "from_note": _ref(2, 3, 1, "C4"), "to_note": _ref(2, 4, 1, "G4")},
             {"type": "voice_leading", "kind": "line", "from_note": _ref(2, 3, 4, "C3"), "to_note": _ref(2, 4, 4, "C4"), "label": "H5"}]
    key = _key_text(_page(path.read_bytes(), marks, key=True).svgs[-1])
    assert "VO a part moves past the last note of its neighbour" in key and "H5 two parts move the same way onto a 5th" in key and "red: a rule" in key
    assert not any(code in key for code in ("P5", "VC", "together", "passes", "the key", "home"))


def test_page_key_is_on_the_first_page_and_explains_the_signs_of_every_page(chopin, chopin_annotations):
    later = {"type": "cadence", "at": {"measure": 34, "beat": 1}, "label": "HC"}
    marks = AnnotationList.model_validate({"annotations": chopin_annotations.model_dump(exclude_none=True)["annotations"] + [later]})
    engraving = render(chopin, marks, key=True, preview_pages=2)
    assert engraving.page_count > 2 and engraving.key_drawn
    printed = engraving.print_pages()
    keys = {name: [svg.count('class="page-key"') for svg in svgs] for name, svgs in
            (("preview", engraving.preview.svgs[:2]), ("all", engraving.svgs), ("print", printed))}
    assert keys == {"preview": [1, 0], "all": [1] + [0] * (engraving.page_count - 1), "print": [1] + [0] * (len(printed) - 1)}
    preview, everything, print_key = _key_text(engraving.preview.svgs[0]), _key_text(engraving.svgs[0]), _key_text(printed[0])
    assert everything.replace("HC a pause, like a comma ", "") == preview != everything
    assert print_key == everything.replace("the text below", "the chat")
    assert str(overlay.NUMERAL_SIZE) in _key_sizes(engraving.preview.svgs[0]) and str(overlay.LABEL_SIZE) in _key_sizes(printed[0])


def test_a_preview_whose_pages_have_nothing_to_explain_has_no_key_though_the_download_has(chopin):
    marks = AnnotationList.model_validate({"annotations": [{"type": "cadence", "at": {"measure": 34, "beat": 1}, "label": "HC"}]})
    engraving = render(chopin, marks, key=True, preview_pages=2)
    assert engraving.key_drawn and not engraving.preview.key_drawn
    assert not any('class="page-key"' in svg for svg in engraving.preview.svgs[:2]) and 'class="page-key"' in engraving.svgs[0]


def test_one_page_render_has_one_key_shared_by_preview_and_download(chopin, chopin_annotations):
    engraving = render(chopin, chopin_annotations, measures=(1, 8), key=True)
    assert engraving.page_count == 1 and engraving.key_drawn
    assert engraving.preview.svgs[0].count('class="page-key"') == engraving.svgs[0].count('class="page-key"') == 1


def test_page_key_names_shaded_bars(chopin, chopin_annotations):
    assert "misread" in _key_text(render(chopin, chopin_annotations, measures=(1, 8), shaded_bars=[6], key=True).svgs[-1])


def test_page_key_has_words_for_every_code_the_engine_draws():
    assert set(page_key.NCT_WORDS) == set(overlay.NCT_NAMES.values()) and set(page_key.FUNCTION_WORDS) == set(overlay.FUNCTION_NAMES.values())
    assert set(page_key.fault_words()) == set(part_writing.LABELS.values())


def _nct(measure, beat, staff, pitch, label="P"):
    return {"type": "nct", "note": _ref(measure, beat, staff, pitch), "label": label}


def _labels_on_print(score, marks, measures):
    with engraving_check.watching():
        page = render(score, AnnotationList.model_validate({"annotations": marks}), measures=measures)
    found = []
    for layout in page.layouts:
        printed = ET.fromstring(layout.source)
        things = [(outline(box), box) for box in boxes(printed, {"note", "accid", "rest", "stem", "artic", "clef", "dynam"})]
        things += [([*beam, beam[0]], limits(beam)) for beam in (points(shape.get("points")) for shape in printed.iter(f"{overlay.S}polygon"))]
        things += printed_words(printed)
        labels = [(string, (box.x, box.y, box.right, box.bottom)) for string, box in layout.labels]
        found += [string for string, box in labels if any(cover((outline(box), box), thing, 0) for thing in things)]
    return page, found


@pytest.mark.parametrize("marks, measures", [
    ([_nct(11, 2.5, 1, "G#4"), _nct(11, 3.33, 1, "G#4")], (9, 16)),
    ([_nct(29, 3, 1, "G4"), _nct(30, 2.75, 2, "B3"), _nct(31, 3.33, 1, "G4"), _nct(32, 2.75, 2, "G4")], (29, 32)),
    ([_vl("arrow", _ref(bar, 1.66, 2, start), _ref(bar, 1.83, 2, end), "7th falls") for bar, start, end in ((45, "D#4", "F#3"), (46, "C5", "C4"), (47, "D#4", "F#3"), (48, "C5", "C4"))], (45, 48)),
    ([_vl("arrow", _ref(bar, 1.75, 2, "E4"), _ref(bar, 1.88, 2, "B3"), "7th falls") for bar in (57, 58)], (57, 60)),
])
def test_a_label_stands_on_no_beam_note_sign_or_sung_word(marks, measures):
    page, found = _labels_on_print(LINDENBAUM, marks, measures)
    assert page.marked and not found


def test_a_label_kept_off_the_sung_words_stays_under_its_note_instead_of_jumping_above_the_staff():
    page, _ = _labels_on_print(LINDENBAUM, [_nct(11, 2.5, 1, "G#4")], (9, 16))
    layout = page.layouts[-1]
    note = layout.note_box(AnnotationList.model_validate({"annotations": [_nct(11, 2.5, 1, "G#4")]}).annotations[0].note)[1]
    assert _word(layout, "PT").y > note.bottom


@pytest.mark.parametrize("score, staff, above", [
    ("chopin_nocturne_op9_no2.mxl", 2, True),
    ("chopin_nocturne_op9_no2_pdmx.mxl", 2, True),
    ("mozart-quartet-k155-reading.musicxml", 4, False),
])
def test_a_bracket_of_the_left_hand_stands_above_the_music_and_one_of_the_cello_at_its_staff(score, staff, above):
    region = {"type": "region", "start": {"measure": 2}, "end": {"measure": 2}, "staff": staff, "label": "pedal on E"}
    layout = _page((Path(__file__).parent / "data" / score).read_bytes(), [region]).layouts[0]
    system = next(measure.system for measure in layout.measures.values() if measure.id == layout.index.measure(2).segments[0].id)
    assert (_word(layout, "pedal on E").bottom < layout.systems[system].staff_top) == above


@pytest.mark.parametrize("start, goal, words, own", [
    (_ref(11, 1, 2, "E4"), _ref(11, 3, 2, "D#4"), "E falls to D♯", "4–3"),
    (_ref(31, 3.33, 2, "D#4"), _ref(32, 1.33, 2, "E4"), "D♯ rises to E", "leading tone"),
    (_ref(50, 1.5, 2, "Ab3"), _ref(51, 1.5, 2, "G#3"), "A♭ becomes G♯", ""),
    (_ref(50, 1.5, 2, "Ab3"), _ref(50, 2.5, 2, "Ab3"), "A♭ stays", "common tone"),
])
def test_an_arrow_runs_as_a_bow_off_its_two_notes_and_its_words_name_them(start, goal, words, own):
    mark = {"type": "voice_leading", "from_note": start, "to_note": goal, "label": own}
    page = _page(LINDENBAUM, [mark], measures=(start["measure"], goal["measure"]))
    layout = page.layouts[0]
    drawn = [path.get("d") for path in layout.root.iter(f"{overlay.S}path") if path.get("stroke") == ARROW]
    texts = {text.text for text in layout.root.iter(f"{overlay.S}text") if text.get("fill") == ARROW}
    assert len(drawn) == 1 and texts == {words}
    x0, _, _, high, _, _, x1, _ = (float(number) for number in re.findall(r"-?\d+", drawn[0]))
    first, second = (layout.note_box(AnnotationList.model_validate({"annotations": [_nct(*note.values())]}).annotations[0].note)[1] for note in (start, goal))
    assert first.x < x0 < first.right + first.width and x0 < x1 < second.right
    assert high < min(first.y, second.y) or high > max(first.bottom, second.bottom)


@pytest.mark.parametrize("start, goal", [
    (_ref(11, 1, 2, "E4"), _ref(11, 3, 2, "D#4")),
    (_ref(17, 3, 3, "A2"), _ref(18, 1, 3, "G#2")),
    (_ref(52, 3.83, 2, "A#3"), _ref(53, 1, 2, "B3")),
    (_ref(67, 1, 3, "A2"), _ref(68, 1, 3, "G#2")),
])
def test_both_ends_of_a_bow_stand_nearest_the_note_they_mean_in_a_chord_too(start, goal):
    layout = _page(LINDENBAUM, [{"type": "voice_leading", "from_note": start, "to_note": goal}], measures=(start["measure"], start["measure"] + 3)).layouts[0]
    paths = [[float(number) for number in re.findall(r"-?\d+", path.get("d"))] for path in layout.root.iter(f"{overlay.S}path") if path.get("stroke") == ARROW]
    tip = [float(number) for number in next(shape.get("points") for shape in layout.root.iter(f"{overlay.S}polygon") if shape.get("fill") == ARROW).replace(",", " ").split()[:2]]
    for note, (x, y) in ((start, paths[0][:2]), (goal, tip)):
        system, own, _ = layout.note_box(AnnotationList.model_validate({"annotations": [_nct(*note.values())]}).annotations[0].note)
        nearest = min(system.heads, key=lambda head: layout._gap(head, overlay.Box(x, y, 0, 0)))
        assert nearest is own


@pytest.mark.parametrize("start, goal", [
    (_ref(52, 3.83, 2, "A#3"), _ref(53, 1, 2, "B3")),
    (_ref(60, 3, 2, "B4"), _ref(61, 1, 2, "A4")),
])
def test_the_words_of_a_bow_that_ends_at_the_start_of_a_line_stay_inside_the_line(start, goal):
    first = start["measure"] - 3
    layout = _page(LINDENBAUM, [{"type": "voice_leading", "from_note": start, "to_note": goal}], measures=(first, first + 11)).layouts[0]
    (_, bows, label), = layout.bows.values()
    assert len(bows) == 2
    assert min(system.left for system in layout.systems) <= label.x


def _arrows(score, *pairs, measures):
    marks = [{"type": "voice_leading", "from_note": start, "to_note": goal} for start, goal in pairs]
    return _page((DATA / score).read_bytes(), marks, measures=measures).layouts[0]


@pytest.mark.parametrize("pitch", ["Eb4", "eb4", "E-4"])
def test_an_arrow_is_drawn_however_the_chat_writes_its_pitch(pitch):
    layout = _arrows("chopin_nocturne_op9_no2.mxl", (_ref(4, 4.333, 2, pitch), _ref(4, 4.667, 2, "G4")), measures=(4, 4))
    assert [words for words, _, _ in layout.bows.values()] == ["E♭ rises to G"]


@pytest.mark.parametrize("score, start, goal, measures, words", [
    ("clarinet-in-b-flat-double-flat.musicxml", _ref(1, 2, 1, "Db4"), _ref(1, 4, 1, "C5"), (1, 1), "E♭ rises to D"),
    ("chopin_nocturne_op9_no2.mxl", _ref(4, 4.333, 2, "G3"), _ref(4, 4.667, 2, "Eb4"), (4, 4), "G rises to E♭"),
])
def test_the_words_of_an_arrow_name_the_notes_as_they_are_printed(score, start, goal, measures, words):
    assert [name for name, _, _ in _arrows(score, (start, goal), measures=measures).bows.values()] == [words]


@pytest.mark.parametrize("score, bar, staff, upper, lower", [
    ("chopin_nocturne_op9_no2.mxl", 2, 2, ((1.333, "E4"), (1.667, "G4")), ((1.333, "G3"), (1.667, "E4"))),
    ("chopin_nocturne_op9_no2.mxl", 9, 2, ((2.333, "D4"), (2.667, "F4")), ((2.333, "F3"), (2.667, "D4"))),
    ("chopin_ballade_op23_pdmx.mxl", 35, 2, ((5, "C#4"), (6, "C4")), ((5, "Bb3"), (6, "A3"))),
    ("chopin_prelude_op28_no4_reading.musicxml", 16, 2, ((1.75, "C#4"), (2, "A#3")), ((1.75, "G3"), (2, "E3"))),
])
def test_of_two_arrows_from_one_chord_the_upper_runs_above_and_the_lower_below(score, bar, staff, upper, lower):
    note = lambda at: _ref(bar, at[0], staff, at[1])
    layout = _arrows(score, tuple(map(note, lower)), tuple(map(note, upper)), measures=(bar, bar))
    above, below = (layout.bows[notes] for notes in sorted(layout.bows, key=lambda notes: layout.boxes[notes[0]].y))
    for (_, ((_, (start, lift, _, goal)),), label), up in ((above, True), (below, False)):
        assert (lift[1] < min(start[1], goal[1])) == up and (label.bottom < min(start[1], goal[1])) == up


@pytest.mark.parametrize("bar", [12, 20])
def test_the_words_of_an_arrow_get_room_beside_words_printed_in_the_music(bar):
    layout = _arrows("chopin_nocturne_op9_no2.mxl", (_ref(bar, 4.333, 2, "Eb4"), _ref(bar, 4.667, 2, "F4")),
                     (_ref(bar, 4.333, 2, "C4"), _ref(bar, 4.667, 2, "Bb3")), measures=(bar, bar))
    assert layout.systems[0].directions
    assert not [label for _, _, label in layout.bows.values() if any(layout._meets(label, word) for word in layout.systems[0].directions)]


def test_a_page_full_of_arrows_is_drawn_without_comparing_for_minutes(chopin):
    ends = {}
    for measure in score_index(chopin).select(1, 8):
        for event in measure.events:
            if event.pitch and not event.grace:
                ends.setdefault((event.staff, measure.index, event.onset), []).append({"measure": measure.number, "beat": float(measure.beat_of(event.onset)), "staff": event.staff, "pitch": event.pitch})
    pairs = [(start, goal) for (first, starts), (second, goals) in pairwise(sorted(ends.items())) if first[0] == second[0] for start, goal in zip(starts, goals)]
    began = time.monotonic()
    render(chopin, AnnotationList.model_validate({"annotations": [{"type": "voice_leading", "kind": "arrow", "from_note": start, "to_note": goal} for start, goal in pairs]}), measures=(1, 8))
    assert len(pairs) > 150 and time.monotonic() - began < 60


def _repeated(chopin, chopin_annotations, taken_out):
    left = [mark for mark in chopin_annotations.annotations if not (mark.type == "harmony" and taken_out(mark.at.measure, mark.at.beat))]
    page = render(chopin, chopin_annotations.model_copy(update={"annotations": left}), measures=(1, 8))
    assert [page.layouts[0].index.locate_segment(system.measures[0].id)[0].number for system in page.layouts[0].systems] == [0, 3, 5, 7]
    grey = [text for text in ET.fromstring(page.svgs[0]).iter(f"{overlay.S}text") if text.get("fill") == overlay.REPEATED]
    return "".join(text.text for text in grey), page.layouts[0]


@pytest.mark.parametrize("taken_out, repeated", [
    (lambda bar, beat: (bar, beat) == (5, 1), "E♭:(I)"),
    (lambda bar, beat: bar == 5, "E♭:(I)(tonic)"),
], ids=["the next chord has the same job", "the next chord has another job"])
def test_a_line_that_begins_while_the_old_chord_sounds_repeats_its_key_and_chord_in_grey(chopin, chopin_annotations, taken_out, repeated):
    words, layout = _repeated(chopin, chopin_annotations, taken_out)
    assert words == repeated
    at_start = _word(layout, "(").x
    assert at_start < min(entry[4] for entry in layout.numeral_seq if entry[2] == 2)


@pytest.mark.parametrize("taken_out", [
    lambda bar, beat: False,
    lambda bar, beat: (bar, beat) == (3, 1),
    lambda bar, beat: bar >= 5,
    lambda bar, beat: 1 < bar < 5 or (bar, beat) == (5, 1),
], ids=["a chord on every first beat", "the notes do not belong to the old chord", "the analysis has stopped", "other chords came between without a label"])
def test_a_line_repeats_no_chord_that_is_new_or_no_longer_sounds(chopin, chopin_annotations, taken_out):
    assert _repeated(chopin, chopin_annotations, taken_out)[0] == ""


@pytest.mark.parametrize("score, note", [
    ("triplet_hensel.musicxml", (2, 1.67, 3, "G3")),
    ("triplet_hensel.musicxml", (5, 2.67, 2, "D4")),
    ("triplet_brahms_fruhlingstrost.musicxml", (4, 3, 2, "D4")),
    ("triplet_brahms_fruhlingstrost.musicxml", (7, 2, 2, "A4")),
])
def test_the_thin_line_of_a_note_label_passes_no_other_chord_of_its_staff(score, note):
    layout = _page((Path(__file__).parent / "data" / score).read_bytes(), [_nct(*note, "SUS")], measures=(note[0], note[0])).layouts[0]
    system, own, event = layout.note_box(AnnotationList.model_validate({"annotations": [_nct(*note, "SUS")]}).annotations[0].note)
    chords = [layout.boxes[other.id].cx for other in layout.index.measure(note[0]).events
              if other.id in layout.boxes and other.staff == event.staff and other.onset != event.onset]
    for line in layout.over.iter(f"{overlay.S}line"):
        left, right = sorted(float(line.get(end)) for end in ("x1", "x2"))
        assert not [x for x in chords if left < x < right]


@pytest.mark.parametrize("score, note, shown", [
    ("word_marks/berg-nacht-bar-11.musicxml", (11, 2, 3, "C#4"), {("nct", "PT")}),
    ("lost_beams/written-by-us-hidden-trills.musicxml", (1, 1, 1, "F4"), set()),
])
def test_a_mark_goes_to_the_head_that_is_printed_and_to_no_hidden_one(score, note, shown):
    layout = _page((DATA / score).read_bytes(), [_nct(*note)], measures=(note[0], note[0])).layouts[0]
    assert layout.shown == shown


def test_of_a_pair_of_lines_the_one_between_printed_notes_is_drawn_alone():
    score = (DATA / "piano/haydn-op76-6-bar-342-openscore.musicxml").read_bytes()
    pair = [_vl("line", _ref(107, 1.5, 1, "C#5"), _ref(107, 1.75, 1, "D5"), "P5"), _vl("line", _ref(107, 1.5, 2, "A4"), _ref(107, 1.75, 2, "G4"), "P5")]
    layout = _page(score, pair, measures=(107, 107)).layouts[0]
    assert layout.shown == {("fault", "P5")}
    assert len([line for line in layout.over.iter(f"{overlay.S}line") if line.get("stroke") == ERROR]) == 1


@pytest.mark.parametrize("kind, colour, words", [("line", ERROR, "P5"), ("arrow", ARROW, "D falls to C♯")])
def test_a_line_over_a_page_break_is_drawn_half_on_each_page(kind, colour, words):
    score = (DATA / "mozart-quartet-k155-reading.musicxml").read_bytes()
    layouts = _page(score, [_vl(kind, _ref(10, 4.75, 1, "D5"), _ref(11, 1, 1, "C#5"), "P5")], measures=None).layouts
    drawn = [layout for layout in layouts if layout.shown]
    assert len(drawn) == 2
    for layout in drawn:
        assert len([mark for mark in layout.over if mark.get("stroke") == colour and mark.tag != f"{overlay.S}text"]) == 1
        assert [mark.text for mark in layout.over if mark.get("fill") == colour and mark.tag == f"{overlay.S}text"] == [words]
    leaving, arriving = drawn
    assert not [mark for mark in leaving.over.iter(f"{overlay.S}polygon")]
    assert len([mark for mark in arriving.over.iter(f"{overlay.S}polygon")]) == (kind == "arrow")


def test_a_line_to_a_note_outside_the_excerpt_is_not_drawn():
    score = (DATA / "mozart-quartet-k155-reading.musicxml").read_bytes()
    layout = _page(score, [_vl("line", _ref(10, 4.75, 1, "D5"), _ref(11, 1, 1, "C#5"), "P5")], measures=(9, 10)).layouts[0]
    assert not layout.shown


def test_a_bracket_the_view_leaves_out_does_not_shorten_the_phrase_it_shows():
    score = (DATA / "part_writing_bwv303.musicxml").read_bytes()
    phrase = {"type": "phrase", "start": {"measure": 1}, "end": {"measure": 3, "beat": 1}, "label": "First phrase"}
    cadence = {"type": "cadence", "at": {"measure": 3}, "label": "PAC"}
    region = {"type": "region", "start": {"measure": 3}, "end": {"measure": 4}, "label": "other view", "views": ["harmony"]}
    layout = _page(score, [phrase, cadence, region], measures=(1, 4), view="form").layouts[0]
    pieces = [mark.get("d") for mark in layout.over.iter(f"{overlay.S}path")]
    assert len(pieces) == len(layout.systems) == 2
    assert int(re.findall(r"\d+", pieces[-1])[-2]) > layout.x_at(3, 0)[1]
