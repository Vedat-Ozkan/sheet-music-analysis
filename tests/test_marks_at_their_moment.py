import re
from pathlib import Path

import music21
import pytest

from engine import overlay
from engine.annotate import render
from engine.annotations import AnnotationList
from engine.comparison import from_romantext
from test_awkward import load, score_ids

CORPUS = Path(music21.__file__).parent / "corpus"
PATH = f"{overlay.S}path"


def _drawn(data, items, measures):
    return render(data, AnnotationList.model_validate({"annotations": items}), measures=measures).layouts


def _bars(index, count=6):
    return [bar for bar in index.measures if bar.number > 0 and any(event.pitch and not event.grace and event.onset == 0 for event in bar.events)][:count]


def _first_notes(layouts, bar):
    return [box for layout in layouts for event in bar.events if event.pitch and not event.grace and event.onset == 0
            if (box := layout.boxes.get(event.id))]


def _bracket_ends(layouts):
    return [max(float(x) for x in re.findall(r"[ML]([-\d.]+),", path.get("d")))
            for layout in layouts for path in layout.over.iter(PATH) if path.get("fill") == "none"]


def _chord(bar, label="I", **more):
    return {"type": "harmony", "at": {"measure": bar.number}, "label": label, **more}


def _boxes(layouts, name):
    return [box for layout in layouts for label, box in layout.harmony_labels if label == name]


def _function_brackets(layouts):
    names = {*overlay.FUNCTION_NAMES, *overlay.FUNCTION_NAMES.values()}
    words = [(element.get("x"), "".join(element.itertext())) for layout in layouts for element in layout.over.iter(f"{overlay.S}text")
             if "".join(element.itertext()) in names]
    return words, _bracket_ends(layouts)


@score_ids
def test_of_two_chords_on_one_beat_the_last_stays_in_the_row_with_its_key(name):
    data, index = load(name)
    bars = _bars(index)
    labels = [_chord(bars[0], "IV", key="C"), _chord(bars[0], "vi", key="G"), *map(_chord, bars[1:])]
    layouts = _drawn(data, labels, (bars[0].number, bars[-1].number))
    drawn = [entry for layout in layouts for entry in layout.numeral_seq]
    assert len(drawn) == len(bars) and {entry[-1] for entry in drawn} == {"G"}
    for bar, entry in zip(bars, drawn):
        assert min(abs(entry[3] - box.cx) for box in _first_notes(layouts, bar)) < overlay.NUMERAL_SIZE
    (upper,), (lower,), (new_key,), (old_key,) = (_boxes(layouts, name) for name in ("vi", "IV", "G:", "C:"))
    assert abs(upper.cx - lower.cx) < overlay.NUMERAL_SIZE and lower.y > upper.bottom
    assert abs(new_key.y - upper.y) < 100 and abs(old_key.y - lower.y) < 100


@score_ids
@pytest.mark.parametrize("function", ["D", "PD", None])
def test_the_lower_of_two_chords_on_one_beat_leaves_the_function_brackets_alone(name, function):
    data, index = load(name)
    bars = _bars(index)
    row = [_chord(bar, function=of) for bar, of in zip(bars, ("T", "D", "D", "PD", "D", "T"))]
    place = min(1, len(bars) - 1)
    with_lower = [*row[:place], _chord(bars[place], "IV", function=function), *row[place:]]
    alone, both = (_drawn(data, labels, (bars[0].number, bars[-1].number)) for labels in (row, with_lower))
    assert _boxes(both, "IV") and _function_brackets(alone)[0]
    assert _function_brackets(both) == _function_brackets(alone)


@score_ids
@pytest.mark.parametrize("function", ["D", None])
def test_a_cadence_on_a_beat_with_two_chords_covers_neither_and_nothing_reaches_the_next_line(name, function):
    data, index = load(name)
    bars = _bars(index)
    labels = [item for bar in bars for item in (
        _chord(bar, "V", key="C", function=function), _chord(bar, "I", key="G", function=function),
        {"type": "cadence", "at": {"measure": bar.number}, "label": "PAC"})]
    layouts = _drawn(data, labels, (bars[0].number, bars[-1].number))
    cadences = [overlay.Box(*(float(rect.get(side)) for side in ("x", "y", "width", "height")))
                for layout in layouts for rect in layout.over.iter(f"{overlay.S}rect") if rect.get("fill") == "#ffffff"]
    chords = [box for layout in layouts for _, box in layout.harmony_labels]
    assert len(cadences) == len(bars) and len(_boxes(layouts, "V")) == len(_boxes(layouts, "I")) == len(bars)
    assert not [box for box in chords for cadence in cadences
                if box.x < cadence.right and box.right > cadence.x and box.y < cadence.bottom and box.bottom > cadence.y]
    assert all(lower.top() > upper.bottom() for layout in layouts for upper, lower in zip(layout.systems, layout.systems[1:]))


@pytest.mark.parametrize("madrigal, bars", [("3.4", (17, 28)), ("3.12", (4, 17)), ("3.18", (44, 59))])
def test_marks_below_the_last_line_of_a_printed_page_stay_on_the_page(madrigal, bars, caplog):
    data = (CORPUS / f"monteverdi/madrigal.{madrigal}.mxl").read_bytes()
    items = [mark for bar in range(bars[0], bars[1] + 1) for at in [{"measure": bar}]
             for mark in ({"type": "harmony", "at": at, "label": "V", "key": "G", "function": "D"},
                          {"type": "harmony", "at": at, "label": "I", "key": "C", "function": "T"},
                          {"type": "cadence", "at": at, "label": "PAC"})]
    assert render(data, AnnotationList.model_validate({"annotations": items}), measures=bars).print_pages()
    assert not [record.getMessage() for record in caplog.records if "inside its page" in record.getMessage() and "PDF" in record.getMessage()]


@score_ids
def test_the_same_chord_twice_on_one_beat_is_printed_once(name):
    data, index = load(name)
    bars = _bars(index, 1)
    twice = [_chord(bars[0], "iv", key="C", function="PD"), _chord(bars[0], "iv", function="PD")]
    other_key = [_chord(bars[0], "iv", key="C"), _chord(bars[0], "iv", key="G")]
    assert [len(_boxes(_drawn(data, labels, (bars[0].number,) * 2), "iv")) for labels in (twice, other_key)] == [1, 2]


@score_ids
@pytest.mark.parametrize("kind", ["phrase", "region"])
def test_a_bracket_that_ends_on_a_first_beat_takes_in_its_notes_when_a_cadence_stands_there(name, kind):
    data, index = load(name)
    first, last = index.measures[0], _bars(index, 3)[-1]
    bracket = {"type": kind, "start": {"measure": first.number}, "end": {"measure": last.number, "beat": 1}, "label": "sequence"}
    cadence = {"type": "cadence", "at": {"measure": last.number, "beat": 1}, "label": "PAC"}
    closed, open_ = (_drawn(data, items, (first.number, last.number)) for items in ([bracket, cadence], [bracket]))
    assert _bracket_ends(closed)[-1] > max(box.cx for box in _first_notes(closed, last))
    assert max(_bracket_ends(open_)[-1:], default=0) < min(box.cx for box in _first_notes(open_, last))


def test_a_bracket_takes_in_its_closing_cadence_but_not_the_start_of_the_next_bracket(chopin):
    phrase = {"type": "phrase", "start": {"measure": 1}, "end": {"measure": 4, "beat": 3}, "label": "opening phrase"}
    cadence = {"type": "cadence", "at": {"measure": 4, "beat": 3}, "label": "PAC"}
    following = {"type": "phrase", "start": {"measure": 4, "beat": 3}, "end": {"measure": 6}, "label": "following phrase"}

    def reaches_the_beat(items):
        layouts = _drawn(chopin, items, (1, 6))
        beat_3, after_it = (layouts[0].x_at(4, layouts[0].index.measure(4).offset_of(beat))[1] for beat in (3, 3.33))
        return any(beat_3 < end < after_it for end in _bracket_ends(layouts))

    assert reaches_the_beat([phrase, cadence])
    assert not reaches_the_beat([phrase])
    assert not reaches_the_beat([phrase, cadence, following])


@score_ids
def test_a_cadence_in_a_bar_without_a_chord_stands_in_that_bar(name):
    data, index = load(name)
    first, last = index.measures[0], _bars(index, 3)[-1]
    layouts = _drawn(data, [{"type": "harmony", "at": {"measure": first.number}, "label": "V"},
                            {"type": "cadence", "at": {"measure": last.number}, "label": "PAC"}], (first.number, last.number))
    box, = [rect for layout in layouts for rect in layout.over.iter(f"{overlay.S}rect") if rect.get("fill") == "#ffffff"]
    centre = float(box.get("x")) + float(box.get("width")) / 2
    assert min(abs(centre - note.cx) for note in _first_notes(layouts, last)) < overlay.NUMERAL_SIZE


def test_a_variant_line_of_a_roman_numeral_file_is_no_chord():
    assert [label.figure for label in from_romantext("m1 C: I b3 V\nm1 var1 I b3 V7\nm2var1 IV\nm2 I")] == ["I", "V", "I"]


def test_the_first_key_and_beat_of_a_roman_numeral_line_are_kept():
    assert [(label.key, label.beat, label.figure) for label in from_romantext("m1 e: i\nm2 b2 V\nm3a I")] == [("e", 1.0, "i"), ("e", 2.0, "V"), ("e", 1.0, "I")]
