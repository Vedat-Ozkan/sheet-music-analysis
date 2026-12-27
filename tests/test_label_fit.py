import json
import re
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import anyio
import music21
import pytest
from mcp.client.client import Client

from engine.comparison import sounding
from engine.render import score_index
from server import app
from tests.test_chatgpt_flow import call, charged, logged, text_of

DATA = Path(__file__).parent / "data"
CHORALE = (Path(music21.__file__).parent / "corpus/bach/bwv40.8.mxl").read_bytes()
FREE_MODEL, CORRECTED, STRONGER_MODEL = (
    json.loads((DATA / "analyses" / f"bach-chorale-8-{answer}.json").read_text())["annotations"]
    for answer in ("free-model-first", "free-model-corrected", "stronger-model"))
NOT_DRAWN = "Nothing is drawn yet"
MINUET = DATA / "local/analyses/mozart-k282-2.mxl"
IN_B_FLAT = DATA / "analyses/mozart-k282-2-bars-48-72-free-model-wrong-key.json"
STILL_DOUBTFUL = 'Warning for the user: "Many of the chord labels on this page probably do not fit the notes.'


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    return app.store


def drawn(marks, style="current", **arguments):
    app.store.put("scores/CHORALE", CHORALE)
    return call("render_analysis", {"score_id": "CHORALE", "annotations": {"style": style, "annotations": marks}, **arguments})


def in_letters(marks):
    letters = {"7": "7a", "65": "7b", "43": "7c", "42": "7d", "64": "c", "6": "b"}

    def lettered(label):
        head, slash, target = label.partition("/")
        found = next((figures for figures in letters if head.endswith(figures)), "")
        return head.removesuffix(found).translate({ord("o"): None, ord("ø"): None}) + letters.get(found, "a") + slash + target

    return [{**mark, "label": lettered(mark["label"])} if mark["type"] == "harmony" else mark for mark in marks]


def test_labels_that_do_not_fit_the_notes_are_asked_for_once_more_before_the_page_is_drawn(server, capsys):
    result = drawn(FREE_MODEL)
    text = text_of(result)
    assert result.is_error and text.startswith(NOT_DRAWN) and charged(server, "render") == 0
    assert "the same list sent again is drawn unchanged" in text
    assert "\nm2: b1 f: iiø65, b2 V7, b3 i\n" in text
    assert logged(capsys, "render_analysis")[-1]["error"] == "LabelsDoNotFit"
    corrected = drawn(CORRECTED)
    assert corrected.structured_content["image_url"] and charged(server, "render") == 1
    assert STILL_DOUBTFUL not in text_of(corrected)


@pytest.mark.parametrize("score, line", [
    pytest.param("piano/dvorak-9-2.mxl", "\nm9: b1 Db: I, b3 I6\n", id="five flats at the opening, five sharps for most of the piece"),
    pytest.param("lines_through/kinkel-traumdeutung-openscore.mxl", "\nm1: b1 F: I\nm2: b2 F: V, b3 I\n", id="chords two octaves above the bass F"),
])
def test_the_count_sent_back_keeps_to_the_key_signature_of_the_bar_and_to_the_real_bass(server, score, line):
    data = (DATA / score).read_bytes()
    server.put("scores/PIECE", data)
    marks = [{"type": "harmony", "at": {"measure": measure.number, "beat": 1}, "key": "F#", "label": "ii"} for measure in score_index(data).measures]
    text = text_of(call("render_analysis", {"score_id": "PIECE", "annotations": {"annotations": marks}}))
    assert text.startswith(NOT_DRAWN) and line in text


def test_the_same_labels_sent_again_are_drawn_unchanged_and_the_reply_opens_with_the_doubt(server, capsys):
    drawn(FREE_MODEL)
    again = drawn(FREE_MODEL)
    assert again.structured_content["image_url"]
    assert text_of(again).startswith("Unless the chord labels are the user's own: " + STILL_DOUBTFUL)
    line = logged(capsys, "render_analysis")[-1]
    assert (line["annotations"], line["left_out"]) == (len(FREE_MODEL), None)


def test_the_same_bars_are_asked_for_once_however_they_are_named(server):
    assert text_of(drawn(FREE_MODEL, measure_range="all")).startswith(NOT_DRAWN)
    assert not drawn(FREE_MODEL, measure_range="1-20").is_error


def test_labels_that_stay_are_not_asked_for_again_in_other_bars_of_the_score(server):
    drawn(FREE_MODEL, measure_range="1-12")
    assert not drawn(FREE_MODEL, measure_range="1-12").is_error
    assert STILL_DOUBTFUL in text_of(drawn(FREE_MODEL, measure_range="8-20"))


def test_other_bars_are_asked_for_after_a_corrected_list(server):
    drawn(FREE_MODEL, measure_range="1-12")
    assert not drawn(CORRECTED, measure_range="1-12").is_error
    assert text_of(drawn(FREE_MODEL, measure_range="8-20")).startswith(NOT_DRAWN)


def test_the_request_for_better_labels_also_names_the_marks_at_places_the_score_does_not_have(server):
    nowhere = {"type": "callout", "at": {"measure": 99, "beat": 1}, "number": 9}
    text = text_of(drawn([*FREE_MODEL, nowhere]))
    assert text.startswith(NOT_DRAWN) and f"annotations[{len(FREE_MODEL)}] (callout): Measure 99 does not exist" in text
    assert "does not exist" not in text_of(drawn(FREE_MODEL, measure_range="1-12"))


def test_labels_that_stay_are_not_asked_for_again_after_a_bar_is_corrected(server):
    drawn(FREE_MODEL)
    assert not drawn(FREE_MODEL).is_error
    part = "P1"
    header, bar = app.correct.bars_from_musicxml(CHORALE, 1, part=part).split("\n", 1)
    changed = re.sub(r"(?<=[ +])[A-G][#b]*(?=\d)", lambda note: "D" if note[0] != "D" else "E", bar, count=1)
    corrected = call("correct_bars", {"score_id": "CHORALE", "part": part, "replacement_bars": f"{header}\n{changed}"})
    again = call("render_analysis", {"score_id": corrected.structured_content["score_id"], "annotations": {"annotations": FREE_MODEL}})
    assert STILL_DOUBTFUL in text_of(again)


def test_one_person_s_answer_about_their_labels_is_not_another_person_s(server):
    app.store.put("scores/CHORALE", CHORALE)

    async def as_person(name):
        async with Client(app.mcp) as client:
            return await client.call_tool("render_analysis", {"score_id": "CHORALE", "annotations": {"annotations": FREE_MODEL}},
                                          meta={"openai/subject": name})

    assert text_of(anyio.run(as_person, "one")).startswith(NOT_DRAWN)
    assert text_of(anyio.run(as_person, "another")).startswith(NOT_DRAWN)
    assert not anyio.run(as_person, "one").is_error


NUMERALS_IN_G = {"G": "I", "G7": "V7/IV", "C": "IV", "Em": "vi", "D": "V", "D7": "V7"}


def printed_chords(score):
    kinds, marks = {"major": "", "dominant": "7", "minor": "m"}, []
    divisions = int(score.find(".//divisions").text)
    for measure in score.iter("measure"):
        beat = Fraction(1)
        for element in measure:
            if element.tag == "harmony":
                marks.append((int(measure.get("number")), float(beat), element.find("root/root-step").text + kinds[element.find("kind").text]))
            elif element.tag == "note" and element.find("chord") is None:
                beat += Fraction(int(element.find("duration").text), divisions)
    return marks


@pytest.mark.parametrize("numerals", [False, True], ids=["as chord symbols", "as numerals"])
def test_the_printed_chords_of_a_melody_are_drawn_at_once(server, numerals):
    score = DATA / "chord_symbols" / "amazing-grace-lead-sheet.musicxml"
    server.put("scores/GRACE", score.read_bytes())
    marks = [{"type": "harmony", "at": {"measure": bar, "beat": beat}, "key": "G", "label": NUMERALS_IN_G[chord] if numerals else chord}
             for bar, beat, chord in printed_chords(ET.parse(score))]
    assert len(marks) == 16
    result = call("render_analysis", {"score_id": "GRACE", "annotations": {"annotations": marks}})
    assert result.structured_content["image_url"] and STILL_DOUBTFUL not in text_of(result)


@pytest.mark.parametrize("marks, style, arguments", [
    pytest.param(STRONGER_MODEL, "current", {}, id="good labels"),
    pytest.param(in_letters(STRONGER_MODEL), "abrsm", {}, id="good labels in ABRSM letters"),
    pytest.param(FREE_MODEL, "figured_bass", {}, id="figured bass"),
    pytest.param(FREE_MODEL, "current", {"view": "voice_leading"}, id="a view without chords"),
    pytest.param(FREE_MODEL, "current", {"measure_range": "1-11"}, id="fewer than twelve bars"),
    pytest.param([mark for mark in FREE_MODEL if mark["type"] == "harmony"][:7], "current", {}, id="fewer than eight chords"),
])
def test_nothing_changes_for(server, marks, style, arguments):
    result = drawn(marks, style, **arguments)
    assert not result.is_error and STILL_DOUBTFUL not in text_of(result)


def test_weak_labels_in_abrsm_letters_are_noticed_too(server):
    assert text_of(drawn(in_letters(FREE_MODEL), "abrsm")).startswith(NOT_DRAWN)


def test_weak_labels_are_noticed_when_most_bars_are_shaded_and_the_count_covers_those_bars(server):
    server.put("scores/CHORALE.shaded", json.dumps(list(range(1, 16))).encode())
    text = text_of(drawn(FREE_MODEL))
    assert text.startswith(NOT_DRAWN) and "\nm1: " in text and "\nm15: " in text


def test_a_good_analysis_is_drawn_at_once_when_most_bars_are_shaded(server):
    server.put("scores/CHORALE.shaded", json.dumps(list(range(1, 16))).encode())
    result = drawn(STRONGER_MODEL)
    assert not result.is_error and STILL_DOUBTFUL not in text_of(result)


def test_labels_nobody_can_read_as_chords_are_not_judged(server):
    marks = [{**mark, "label": "whole tone"} if mark["type"] == "harmony" else mark for mark in FREE_MODEL]
    assert not drawn(marks).is_error


def test_a_good_analysis_of_a_misread_scan_is_drawn_at_once(server):
    server.put("scores/MOZART", (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes())
    marks = json.loads((DATA / "analyses" / "mozart-k545-1-sonnet.json").read_text())["annotations"]
    result = call("render_analysis", {"score_id": "MOZART", "annotations": {"annotations": marks}})
    assert not result.is_error and STILL_DOUBTFUL not in text_of(result)


def test_an_unreadable_chord_label_does_not_stop_the_drawing(server):
    marks = [{**mark, "label": "Ds#"} if mark["type"] == "harmony" and mark["at"]["measure"] == 3 else mark for mark in STRONGER_MODEL]
    assert not drawn(marks).is_error


def minuet_drawn(server, marks):
    server.put("scores/MINUET", MINUET.read_bytes())
    return text_of(call("render_analysis", {"score_id": "MINUET", "measure_range": "48-72", "annotations": {"annotations": marks}}))


@pytest.mark.skipif(not MINUET.exists(), reason="tests/data/local is not on this computer")
def test_the_right_roots_named_in_another_key_are_asked_for_once_more(server):
    marks = json.loads(IN_B_FLAT.read_text())["annotations"]
    text = minuet_drawn(server, marks)
    assert text.startswith(NOT_DRAWN) and "\nm52: b1 Eb: " in text
    assert not minuet_drawn(server, marks).startswith(NOT_DRAWN)


@pytest.mark.skipif(not MINUET.exists(), reason="tests/data/local is not on this computer")
def test_the_same_chords_as_symbols_without_a_key_are_drawn_at_once(server):
    marks = [chord_symbol(mark, "Bb") for mark in json.loads(IN_B_FLAT.read_text())["annotations"]
             if mark["type"] == "harmony" and sounding("Bb", mark["label"])]
    text = minuet_drawn(server, marks)
    assert not text.startswith(NOT_DRAWN) and STILL_DOUBTFUL not in text


def chord_symbol(mark, key):
    chord = sounding(key, mark["label"])
    kind = next(kind for kind, steps in {"": (4, 7), "7": (4, 7, 10), "m": (3, 7), "m7": (3, 7, 10), "dim": (3, 6), "dim7": (3, 6, 9), "m7b5": (3, 6, 10), "maj7": (4, 7, 11)}.items()
                if chord.tones == {(chord.root + step) % 12 for step in (0, *steps)})
    name = ("C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")[chord.root]
    return {"type": "harmony", "at": mark["at"], "label": name + kind}
