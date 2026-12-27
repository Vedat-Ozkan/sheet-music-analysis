import asyncio
import hashlib
import io
import itertools
import json
import os
import random
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import pytest
from PIL import Image

from engine import correct, from_notes, notes, render
from engine import read_pdf as pdf_reader
from engine.performance import marked_index
from engine.render import load_toolkit, score_index
from engine.score import ScoreIndex
from kit import note_rules, notetool
from music21.common import opFrac
from music21.duration import quarterConversion
from server import app, careful_pages
from tests.data_files import data_files
from tests.test_chord_symbols import LEAD_SHEET, PRINTED, printed_symbols

DATA = Path(__file__).parent / "data"
RULES = DATA / "careful/rules"
PAGES = [(DATA / f"careful/dvorak-silhouette-1-page{number}.n1").read_text() for number in (1, 2, 3)]
QUICK_READING = DATA / "chopin_prelude_op28_no4_reading.musicxml"
LEAD_SHEET_PAGE = (DATA / "chord_symbols/amazing-grace-lead-sheet-page.n1").read_text()
@pytest.fixture(autouse=True)
def careful_reading_on(monkeypatch):
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", {"other"})


def paged_file(path):
    if (text := path.read_text()).startswith("N1 page="):
        return text
    found = re.search(r"page(\d+)$", path.stem)
    return text.replace("N1 ", f"N1 page={found[1] if found else 1} ", 1)


def text_of(result):
    return next(item.text for item in result.content if item.type == "text")


def notes_of(bar):
    return [note for note in bar.findall("note") if note.find("pitch") is not None]


def test_a_careful_reading_made_after_an_unusable_quick_one_is_not_called_unusable(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    app.store.put("scores/QUICK1", QUICK_READING.read_bytes())
    app.store.put(app.shaded_key("QUICK1"), json.dumps(list(range(1, 26))).encode())
    app.store.put(app.unusable_key("QUICK1"), b"[]")
    app.store.put(app.reading_key("QUICK1"), json.dumps({"pages": 3}).encode())
    asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": "QUICK1"}))
    read = text_of(asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": "QUICK1", "pages": PAGES})))
    careful = re.search(r"score_id:? (\w+)", read)[1]
    said = {score_id: "well enough" in text_of(asyncio.run(app.mcp.call_tool("draft_analysis", {"score_id": score_id}))) for score_id in ("QUICK1", careful)}
    assert said == {"QUICK1": True, careful: False}


def test_a_scan_is_offered_a_careful_reading_and_the_pages_become_a_score(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    app.store.put("scores/QUICK1", QUICK_READING.read_bytes())
    card = {"score_id": "QUICK1", "pages": 3, "scan": True, "measures": "1 to 25", "bars": 25, "notice": "",
            "image_url": "", "pdf_url": "", "page_images": []}
    reading, typeset, elsewhere = (text_of(asyncio.run(app.pdf_card_result(given, "read_pdf", source))) for given, source in (
        (card, "other"), ({**card, "scan": False}, "other"), (card, "claude")))
    assert reading == typeset == elsewhere
    assert "careful" not in reading and reading.endswith("\nscore_id QUICK1 is ready for draft_analysis.")
    assert "it needs no check by the user first" in reading
    assert ("takes about 15 to 25 minutes with one helper per page on Sonnet at high effort, uses a lot of your plan's usage "
            "allowance (as a guide, a 10-page piece") in app.careful_warning(3, "claude")

    refused = asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": "QUICK1"}))
    assert refused.is_error
    app.store.put(app.reading_key("QUICK1"), json.dumps({"pages": 3}).encode())
    steps = text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": "QUICK1"})))
    assert f"{app.PUBLIC_BASE_URL}/kit/$f" in steps and "kit/reader.md" in steps and "page N of 3" in steps
    assert "automatic reader" not in steps and "If they say no, the quick reading stays: score_id QUICK1 is ready" in steps

    result = asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": "QUICK1", "pages": PAGES}))
    assert not result.is_error and "It holds" not in text_of(result)
    first_page_only = text_of(asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": "QUICK1", "pages": PAGES[:1]})))
    assert "It holds page 1 of the PDF's 3 pages; a page left out is taken to have no music." in first_page_only
    assert ('Note for the user, if a page with music cannot be read: "This careful reading covers only page 1 of your '
            "score's 3 pages") in first_page_only
    code = text_of(result).split("score_id: ")[1].split()[0]
    score = app.store.get(f"scores/{code}")
    index = ScoreIndex(load_toolkit(score).getMEI())
    assert [measure.number for measure in index.measures] == list(range(54))
    assert [measure.name for measure in index.measures[:2]] == ["0", "1"] and index.measures[0].is_pickup
    assert [(measure.number, measure.key_signature) for measure in index.measures if measure.number in (0, 6, 48)] == [(0, "4s"), (6, "5f"), (48, "4s")]
    bars = ET.fromstring(score).find("part").findall("measure")
    printed_sharps = [(note.findtext("pitch/step"), note.findtext("accidental")) for note in notes_of(bars[4]) if note.find("accidental") is not None]
    assert printed_sharps == [("B", "sharp"), ("B", "sharp")]
    assert len(ET.fromstring(score).findall(".//slur[@type='start']")) == len(ET.fromstring(score).findall(".//slur[@type='stop']")) == 14
    assert len(ET.fromstring(score).findall(".//staccato")) == 7

    draft = asyncio.run(app.mcp.call_tool("draft_analysis", {"score_id": code}))
    assert not draft.is_error


def test_a_page_that_cannot_be_built_comes_back_with_what_to_fix(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    app.store.put(app.reading_key("QUICK1"), json.dumps({"pages": 3}).encode())
    broken = PAGES[0].replace("1.1: 2 (G#3+G#4", "1.1: 4 (G#3+G#4", 1)
    assert broken != PAGES[0]
    result = asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": "QUICK1", "pages": [broken, *PAGES[1:]]}))
    assert result.is_error
    assert "Page 1: Bar 0, voice 1.1 adds up to 1" in text_of(result) and "a corrected hand-in takes every page again" in text_of(result)
    second = PAGES[1].replace("m1 len=24", "m1 len=20", 1)
    wrong_second = asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": "QUICK1", "pages": [PAGES[0], second, PAGES[2]]}))
    assert wrong_second.is_error and "Page 2: Bar 1, voice 1.1 adds up to" in text_of(wrong_second)
    pickup_as_bar_1 = re.sub(r"^m(\d+)", lambda bar: f"m{int(bar[1]) + 1}", PAGES[0], flags=re.M)
    taken = asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": "QUICK1", "pages": [pickup_as_bar_1]}))
    assert "measures 0 to 16." in text_of(taken)
    for pages, reason in (([], "No pages"), ([PAGES[0]] * 4, "This PDF has 3 pages"),
                          ([PAGES[0].replace("\n2.1: ", "\n40.1: ")], "Staves are numbered 1 to 32"),
                          ([PAGES[0].replace(" len=", " len=99999", 1)], "longer than 64 quarter notes")):
        refused = asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": "QUICK1", "pages": pages}))
        assert refused.is_error and reason in text_of(refused), text_of(refused)
    voice_line = next(line for line in PAGES[1].splitlines() if line.startswith("1.1:"))
    entries = voice_line.split()
    first_note = next(position for position, entry in enumerate(entries) if position and not entry.isdigit())
    entries[first_note] = "(" + entries[first_note]
    unclosed = asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": "QUICK1", "pages": [PAGES[1].replace(voice_line, " ".join(entries), 1)]}))
    assert unclosed.is_error and "never ends" in text_of(unclosed)


def test_a_hand_in_counts_as_a_draft_and_is_refused_at_the_daily_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    app.store.put(app.reading_key("QUICK1"), json.dumps({"pages": 3}).encode())
    assert not asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": "QUICK1", "pages": PAGES})).is_error
    usage = next((tmp_path / "usage").glob("*.json"))
    assert json.loads(usage.read_text())["draft"] == 1
    usage.write_text(json.dumps({"draft": app.DAILY_LIMITS["draft"]}))
    refused = asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": "QUICK1", "pages": PAGES}))
    assert refused.is_error and text_of(refused) == app.with_reset(app.LIMIT_MESSAGE)


def test_pages_with_different_units_join_into_one_numbered_score():
    joined = from_notes.join_pages(PAGES)
    assert joined.splitlines()[0] == "N1 div=8 ts=6/8 ks=4s"
    bars = [line for line in joined.splitlines() if line.startswith("m")]
    assert [line.split()[0] for line in bars] == [f"m{number}" for number in range(54)]
    assert [line for line in bars if "ks=" in line or "ts=" in line] == ["m6 len=24 ks=5f", "m48 len=4 ks=4s"]
    assert bars[17] == "m17 len=24"


def test_words_are_written_under_the_notes_they_are_sung_on():
    score = ET.fromstring(from_notes.score_from_notes((DATA / "careful/schubert-kraehe-voice-opening.n1").read_text()))
    sung = [(note.findtext("lyric/syllabic"), note.findtext("lyric/text")) for note in score.iter("note") if note.find("lyric") is not None]
    assert sung[-6:] == [("single", "Um"), ("single", "mein"), ("single", "Haupt"), ("begin", "ge"), ("middle", "flo"), ("end", "gen.")]
    words = [word for line in (DATA / "careful/schubert-kraehe-voice-opening.n1").read_text().splitlines() if line.startswith("1.1w:") for word in line.split()[1:] if word != "_"]
    assert len(sung) == len(words)


def syllables_under_notes(score):
    return [(note.findtext("pitch/step"), [tie.get("type") for tie in note.findall("tie")], note.findtext("lyric/text"))
            for note in ET.fromstring(score).iter("note") if note.find("pitch") is not None]


def test_a_syllable_printed_under_a_note_that_continues_a_tie_is_written_there():
    page = ("N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 4 A4 B4 A4 A4~\n1.1w: me e na- _\n"
            "m2 len=16\n1.1: 4 A4 D5~ D5~ D5\n1.1w: ~mo re- ~ ~que")
    assert syllables_under_notes(from_notes.hand_in([page]).score) == [
        ("A", [], "me"), ("B", [], "e"), ("A", [], "na"), ("A", ["start"], None),
        ("A", ["stop"], "mo"), ("D", ["start"], "re"), ("D", ["stop", "start"], None), ("D", ["stop"], "que")]


@pytest.mark.parametrize("words", ["la ~li", "~la li", "la li ~lu ~lo"])
def test_a_syllable_for_a_tied_note_that_is_not_there_is_refused(words):
    page = f"N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 4 A4 8 B4~ 4 B4\n1.1w: {words}"
    with pytest.raises(notes.NotesError, match="Page 1: Bar 1, 1.1w: "):
        from_notes.hand_in([page])


@pytest.mark.parametrize("before, words, after, following, syllables", [
    (16, "la", "m1 len=16\n1.1: 8 A4~ A4", "ti ~tus", ["la", "ti", "tus"]),
    (16, "la", "m1 len=16\n1.1: 8 A4~ A4", "_ ~tus", ["la", None, "tus"]),
    (8, "la", "m1 len=8\n1.1: 4 A4 B4", "ti na", ["la", "ti", "na"]),
])
def test_a_syllable_under_a_note_tied_in_over_the_page_turn_stays_under_it(before, words, after, following, syllables):
    pages = [f"N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 16 r\nm2 len={before}\n1.1: {before} A4~\n1.1w: {words}",
             f"N1 page=2 div=4 ts=4/4? ks=0\n{after}\n1.1w: {following}"]
    assert [syllable for _, _, syllable in syllables_under_notes(from_notes.hand_in(pages).score)] == syllables


def test_words_in_two_voices_keep_their_own_hyphens():
    page = "N1 page=1 div=1 ts=2/4 ks=0\nm1 len=2\n1.1: 2 C5\n1.1w: Hal-\n2.1: 2 C3\n2.1w: la\nm2 len=2\n1.1: 2 D5\n1.1w: lo\n2.1: 2 D3\n2.1w: la"
    score = ET.fromstring(from_notes.score_from_notes(page))
    sung = {(note.findtext("staff"), note.findtext("lyric/text")): note.findtext("lyric/syllabic") for note in score.iter("note") if note.find("lyric") is not None}
    assert sung == {("1", "Hal"): "begin", ("1", "lo"): "end", ("2", "la"): "single"}


def test_a_later_page_without_a_time_signature_keeps_the_one_before():
    later = PAGES[1].replace("ts=6/8", "ts=", 1)
    assert later != PAGES[1]
    assert from_notes.join_pages([PAGES[0], later]) == from_notes.join_pages(PAGES[:2])


def clefs_in_bars(score):
    bars = []
    for bar in ET.fromstring(score).find("part").findall("measure"):
        elements = list(bar)
        first_notes = {}
        for position, element in enumerate(elements):
            if element.tag == "note":
                first_notes.setdefault(element.findtext("staff"), position)
        bars.append([(clef.get("number"), clef.findtext("sign"), position < first_notes[clef.get("number")])
                     for position, element in enumerate(elements) for clef in element.findall("clef")])
    return bars


@pytest.mark.parametrize("pages", [
    ["N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 16 C5\n2.1: clef=G 16 C4 clef=F\nm2 len=16\n1.1: 16 D5\n2.1: 16 D3"],
    ["N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 16 C5\n2.1: clef=G 16 C4 clef=F",
     "N1 page=2 div=4 ts=4/4 ks=0\nm2 len=16\n1.1: 16 D5\n2.1: 16 D3"],
], ids=["next-bar", "next-page"])
def test_a_clef_printed_at_the_end_of_a_bar_starts_the_next_bar_in_that_clef(pages):
    assert all(note_rules.problems(page) == [] for page in pages)
    bars = clefs_in_bars(from_notes.score_from_pages(pages))
    assert bars[0] == [("1", "G", True), ("2", "G", True)] and bars[1] == [("2", "F", True)]


def test_a_clef_change_is_written_where_it_is_printed():
    page = PAGES[0].replace("2.1: 2 r", "2.1: clef=F 2 r", 1).replace("m6 len=12 ks=5f\n1.1:", "m6 len=12 ks=5f\n1.1: clef=G", 1)
    lower = next(line for line in page.splitlines()[page.splitlines().index("m6 len=12 ks=5f"):] if line.startswith("2.1:"))
    page = page.replace(lower, lower.replace("2.1: ", "2.1: clef=G ", 1), 1)
    bars = ET.fromstring(from_notes.score_from_notes(page)).find("part").findall("measure")
    changes = [(bar.get("number"), clef.get("number"), clef.findtext("sign")) for bar in bars[1:] for clef in bar.findall("attributes/clef")]
    assert changes == [("6", "2", "G")]


def test_a_corrected_bar_keeps_its_accidental_signs():
    before = QUICK_READING.read_bytes()
    lines = correct.bars_from_musicxml(before, 18).splitlines()
    replacement = "\n".join(lines[:2] + ["1.1: 12 D5 C5 8 E5 E4 A4 36 F#4 12 A4"] + [line for line in lines if line.startswith("2.")])
    after = correct.replace_bars(before, replacement)

    def lower_staff_signs(score):
        bar = ET.fromstring(score).find("part").findall("measure")[17]
        return [(note.findtext("pitch/step"), note.findtext("pitch/octave"), note.findtext("accidental")) for note in notes_of(bar) if note.findtext("staff") == "2"]

    assert any(sign for _, _, sign in lower_staff_signs(before))
    assert lower_staff_signs(after) == lower_staff_signs(before)


def bars_of(code):
    return [(measure.name, measure.length, [event.pitch for event in measure.events if event.pitch])
            for measure in ScoreIndex(load_toolkit(app.store.get(f"scores/{code}")).getMEI()).measures]


def hand_in(pages, score_id="QUICK1"):
    return asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": score_id, "pages": pages}))


def careful_id(scan="QUICK1"):
    app.store.put(f"scores/{scan}", QUICK_READING.read_bytes())
    steps = text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": scan})))
    return re.search(r"own score_id \((\w+)\)", steps)[1]


@pytest.mark.parametrize("pages, bars", [
    (["N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 16 C4\nm2 len=16\n1.1: 16 D4\nm3 len=8\n1.1: 8 E4",
      "N1 page=2 div=4 ts=4/4 ks=0\nm1 len=8\n1.1: 8 F4\n1.2: 8 A3\nm2 len=16\n1.1: 16 G4\nm3 len=16\n1.1: 16 A4"],
     [("1", 4, ["C4"]), ("2", 4, ["D4"]), ("3", 4, ["E4", "F4", "A3"]), ("4", 4, ["G4"]), ("5", 4, ["A4"])]),
    (["N1 page=1 div=2 ts=3/4 ks=1s\nm1 len=6\n1.1: 6 G4\nm2 len=4\n1.1: 4 B4",
      "N1 page=2 div=2 ts=3/4 ks=1s\nm1 len=2\n1.1: 2 D5\nm2 len=6\n1.1: 6 C5"],
     [("1", 3, ["G4"]), ("2", 3, ["B4", "D5"]), ("3", 3, ["C5"])]),
    (["N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 16 C4\nm2 len=12\n1.1: 12 D4\nm2 len=4 ks=1s\n1.1: 4 E4\nm3 len=16\n1.1: 16 F#4"],
     [("1", 4, ["C4"]), ("2", 4, ["D4", "E4"]), ("3", 4, ["F#4"])]),
], ids=["bar-split-across-the-page-turn", "section-pickup-at-the-top-of-a-page", "bar-split-where-the-key-changes"])
def test_a_later_page_may_begin_with_the_rest_of_a_bar_and_the_two_halves_are_one_bar(tmp_path, monkeypatch, pages, bars):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    app.store.put(app.reading_key("QUICK1"), json.dumps({"pages": 2}).encode())
    result = hand_in(pages)
    assert not result.is_error, text_of(result)
    code = text_of(result).split()[1]
    assert f"measures 1 to {bars[-1][0]}." in text_of(result)
    assert [(name, float(length), sorted(pitches)) for name, length, pitches in bars_of(code)] == [
        (name, float(length), sorted(pitches)) for name, length, pitches in bars]


def test_a_later_page_that_begins_with_a_short_bar_is_checked_by_its_own_bar_names(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    app.store.put(app.reading_key("QUICK1"), json.dumps({"pages": 2}).encode())
    first = "N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 16 C4\nm2 len=8\n1.1: 8 E4"
    for second, bar in (("N1 page=2 div=4 ts=4/4 ks=0\nm1 len=8\n1.1: 4 F4\nm2 len=16\n1.1: 16 G4", "1"),
                        ("N1 page=2 div=4 ts=4/4 ks=0\nm1 len=8\n1.1: 8 F4\nm2 len=16\n1.1: 8 G4", "2")):
        refused = hand_in([first, second])
        assert refused.is_error and f"Page 2: Bar {bar}, voice 1.1 adds up to" in text_of(refused), text_of(refused)
        assert "Bar 0" not in text_of(refused) and "-1" not in text_of(refused)
    short_first_page = hand_in(["N1 page=2 div=4 ts=4/4 ks=0\nm1 len=8\n1.1: 8 F4\nm2 len=16\n1.1: 16 G4"])
    assert [name for name, *_ in bars_of(text_of(short_first_page).split()[1])] == ["0", "1"]


SPLIT_AT_THE_TURN = ("N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 16 C4\nm2 len=8\n1.1: 8 E4{first}",
                     "N1 page=2 div=4 ts=4/4 ks=0\nm1 len=8\n1.1: 8 F4{second}\nm2 len=16\n1.1: 16 G4")


def test_a_slur_across_a_page_turn_is_refused_on_the_page_where_it_starts():
    first, second = SPLIT_AT_THE_TURN
    with pytest.raises(notes.NotesError, match="Page 1: A slur starts in voice 1.1 and never ends"):
        from_notes.score_from_pages([first.format(first="").replace("8 E4", "8 (E4"), second.format(second="").replace("8 F4", "8 F4)")])


def test_a_tie_into_a_voice_the_next_page_leaves_out_is_dropped():
    first, second = SPLIT_AT_THE_TURN
    score = ET.fromstring(from_notes.score_from_pages([first.format(first="\n1.2: 8 A3~"), second.format(second="")]))
    tied = [note for note in score.iter("note") if note.findtext("pitch/step") == "A"]
    assert len(tied) == 1 and tied[0].find("notations/tied") is None and tied[0].find("tie") is None


@pytest.mark.parametrize("before_the_turn, after_the_turn, sung", [
    ("\n1.1w: ki", "", [("E", "ki"), ("F", None), ("A", None), ("G", "lo")]),
    ("", "\n1.1w: la _", [("E", None), ("F", "la"), ("A", None), ("G", "lo")]),
], ids=["words-only-before-the-turn", "words-only-after-the-turn"])
def test_words_on_one_half_of_a_bar_split_by_the_page_turn_stay_on_their_notes(before_the_turn, after_the_turn, sung):
    pages = ["N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 16 C4\n1.1w: Ah\nm2 len=8\n1.1: 8 E4" + before_the_turn,
             "N1 page=2 div=4 ts=4/4 ks=0\nm1 len=8\n1.1: 4 F4 A4" + after_the_turn + "\nm2 len=16\n1.1: 16 G4\n1.1w: lo"]
    score = ET.fromstring(from_notes.score_from_pages(pages))
    words = [(note.findtext("pitch/step"), note.findtext("lyric/text")) for note in score.iter("note") if note.find("pitch") is not None]
    assert words == [("C", "Ah"), *sung]


@pytest.mark.parametrize("pages, sung", [
    (["N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 8 E4 C4~\n1.1w: Ah ki",
      "N1 page=2 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 8 C4 D4\n1.1w: _ la\nm2 len=16\n1.1: 16 G4\n1.1w: lo"],
     [("E4", "Ah"), ("C4", "ki"), ("C4", None), ("D4", "la"), ("G4", "lo")]),
    (["N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 16 C4\n1.1w: Ah\nm2 len=8\n1.1: 4 E4 D4~\n1.1w: ki ra",
      "N1 page=2 div=4 ts=4/4 ks=0\nm1 len=8\n1.1: 4 D4 A4\n1.1w: _ la\nm2 len=16\n1.1: 16 G4\n1.1w: lo"],
     [("C4", "Ah"), ("E4", "ki"), ("D4", "ra"), ("D4", None), ("A4", "la"), ("G4", "lo")]),
], ids=["between-two-whole-bars", "in-a-bar-split-by-the-turn"])
def test_a_sung_note_tied_over_the_page_turn_keeps_the_words_after_it_on_their_notes(pages, sung):
    score = ET.fromstring(from_notes.score_from_pages(pages))
    words = [(note.findtext("pitch/step") + note.findtext("pitch/octave"), note.findtext("lyric/text"))
             for note in score.iter("note") if note.find("pitch") is not None]
    assert words == sung
    tied = [note.find("tie").get("type") for note in score.iter("note") if note.find("tie") is not None]
    assert tied == ["start", "stop"]


def test_a_note_tied_in_from_the_page_before_still_needs_its_words_entry_on_its_own_page():
    pages = ["N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 8 E4 C4~\n1.1w: Ah ki",
             "N1 page=2 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 8 C4 D4\n1.1w: la"]
    with pytest.raises(notes.NotesError, match="Page 2: Bar 1, 1.1w: 1 entries for 2 sung notes"):
        from_notes.score_from_pages(pages)


def chord_symbols_of(score):
    return [(measure.name, at, symbol) for measure in ScoreIndex(load_toolkit(score).getMEI()).measures
            for at, symbol in measure.chord_symbols]


def drawn_symbols(score):
    signs = str.maketrans({"\uea64": "b", "\uea66": "#"})
    return [symbol.translate(signs) for svg in pdf_reader.preview(score).svgs for symbol in printed_symbols(svg)]


def test_a_lead_sheet_read_carefully_has_the_chord_symbols_of_the_score_it_was_printed_from():
    built = from_notes.score_from_pages([LEAD_SHEET_PAGE])
    assert chord_symbols_of(built) == chord_symbols_of(LEAD_SHEET)
    assert drawn_symbols(built) == PRINTED


def test_a_chord_symbol_line_gives_each_symbol_its_place_in_the_bar():
    index = notes.decode("N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\nc: Am7@0 D7/F#@10\n1.1: 16 A4")
    assert index.measures[0].chord_symbols == [(0, "Am7"), (Fraction(5, 2), "D7/F#")]


@pytest.mark.parametrize("entry", ["Am7", "Am7@16", "Am7@2.5", "@0", "Am7@-1"])
def test_a_chord_symbol_without_a_place_inside_its_bar_is_refused_on_its_page(entry):
    page = f"N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\nc: {entry}\n1.1: 16 A4"
    with pytest.raises(notes.NotesError, match=f"Page 1: Bar 1: a chord symbol is written as symbol@position.*not '{entry}'"):
        from_notes.score_from_pages([page])


def test_chord_symbols_on_both_sides_of_a_page_turn_keep_their_places():
    pages = ["N1 page=1 div=2 ts=4/4 ks=0\nm1 len=8\nc: C@0\n1.1: 8 C4\nm2 len=4\nc: F@2\n1.1: 4 E4",
             "N1 page=2 div=4 ts=4/4 ks=0\nm1 len=8\nc: G7@4\n1.1: 8 F4\nm2 len=16\nc: C@12\n1.1: 16 G4"]
    joined = from_notes.join_pages(pages)
    assert [line for line in joined.splitlines() if line.startswith("c:")] == ["c: C@0", "c: F@4 G7@12", "c: C@12"]
    assert chord_symbols_of(from_notes.score_from_pages(pages)) == [("1", 0, "C"), ("2", 1, "F"), ("2", 3, "G7"), ("3", 3, "C")]


def test_the_lead_sheet_split_over_two_pages_keeps_every_chord_symbol_in_its_bar():
    lines = LEAD_SHEET_PAGE.splitlines()
    turn = lines.index("m9 len=6")
    second = re.sub(r"^m(\d+)", lambda bar: f"m{int(bar[1]) - 8}", "\n".join([lines[0].replace("page=1", "page=2"), *lines[turn:]]), flags=re.M)
    assert chord_symbols_of(from_notes.score_from_pages(["\n".join(lines[:turn]), second])) == chord_symbols_of(LEAD_SHEET)


@pytest.mark.parametrize("written, listed", [
    ("Am7", "Am7"), ("D7/F#", "D7/F#"), ("Bb", "Bb"), ("B\u266dmaj7", "Bbmaj7"), ("F#m7b5", "F#m7b5"), ("C6/9", "C6/9"),
    ("C7(b9)", "C7(b9)"), ("G/B", "G/B"), ("N.C.", "N.C."), ("H7", None), ("(Am)", None), ("%", None), ("A<&B", "A<&B"),
])
def test_a_chord_symbol_is_printed_as_it_was_written_and_listed_when_it_names_a_chord(written, listed):
    built = from_notes.score_from_pages([f"N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\nc: {written}@0\n1.1: 16 A4"])
    assert [symbol for _, _, symbol in chord_symbols_of(built)] == ([listed] if listed else [])
    shown = written.replace("\u266d", "b").replace("<", "&lt;").replace("&B", "&amp;B")
    assert drawn_symbols(built) == [shown]


def test_a_chord_symbol_stands_where_no_note_starts_in_pickups_rest_bars_and_triplets():
    page = ("N1 page=1 div=3 ts=2/4 ks=0\nm0 len=3\nc: C@1\n1.1: 3 G4\nm1 len=6\nc: F@0 G7@4\n1.1: 6 r\n2.1: 6 C3\n"
            "m2 len=6\nc: C@5\n1.1: 1 C4 D4 E4 3 C4")
    assert chord_symbols_of(from_notes.score_from_pages([page])) == [
        ("0", Fraction(1, 3), "C"), ("1", 0, "F"), ("1", Fraction(4, 3), "G7"), ("2", Fraction(5, 3), "C")]


def test_a_correction_of_a_carefully_read_bar_keeps_its_chord_symbols():
    before = from_notes.score_from_pages([LEAD_SHEET_PAGE])
    handed_out = correct.bars_from_musicxml(before, 13)
    after = correct.replace_bars(before, handed_out.replace("1.1: 4 G4 1 B4 G4", "1.1: 6 G4"))
    assert after != before and chord_symbols_of(after) == chord_symbols_of(before)
    with pytest.raises(correct.CorrectionError, match="Bar 13: leave out the c: line"):
        correct.replace_bars(before, handed_out.replace("1.1:", "c: C@0\n1.1:"))


TRIAL = Path("/home/kema/sheet-music-gate/careful-vs-reader")
MEI_NS = "{http://www.music-encoding.org/ns/mei}"


def _note_list_pieces():
    pieces = {}
    for page in data_files("**/*.n1"):
        pieces.setdefault(re.sub(r"-page\d+$", "", page.stem), []).append(page)
    for page in sorted(TRIAL.glob("*/page*.n1")):
        pieces.setdefault(page.parent.name, []).append(page)
    return pieces


def _written_clefs(texts: list[str]) -> dict[str, list[tuple]]:
    written = {}
    for page, text in enumerate(texts):
        div = int(re.search(r"div=(\d+)", text)[1])
        bar, name = -1, "0"
        for line in text.splitlines():
            if bar_line := re.match(r"m(\S+) ", line):
                bar, name = bar + 1, bar_line[1]
                continue
            label, _, body = line.partition(":")
            if not notes.VOICE_LABEL.fullmatch(label.strip()):
                continue
            onset = Fraction(0)
            for group in correct._read_voice(body, div, name, label)[1]:
                if group.clef:
                    written.setdefault(label.split(".")[0], []).append(((page, bar, onset), notes.CLEFS[group.clef]))
                if group.names != "r":
                    written.setdefault(label.split(".")[0], []).append(((page, bar, onset), "note"))
                onset += group.duration
    return {staff: sorted(found, key=lambda event: (event[0], event[1] == "note")) for staff, found in written.items()}


def _clefs_a_staff_shows(events: list[tuple], default: tuple) -> list[tuple]:
    before_the_first_note = [clef for _, clef in itertools.takewhile(lambda event: event[1] != "note", events)]
    shown = [(before_the_first_note or [default])[0]]
    for _, clef in events:
        if clef != "note" and clef != shown[-1]:
            shown.append(clef)
    return shown


def _drawn_clefs(mei: ET.Element) -> dict[str, list[tuple]]:
    def clef_of(element, prefix=""):
        shape, line, octave = (element.get(f"{prefix}{name}") for name in ("shape", "line", "dis"))
        sign = 1 if element.get(f"{prefix}dis.place") == "above" else -1
        return shape, int(line), sign * {"8": 1, "15": 2}[octave] if octave else 0

    drawn = {}
    for definition in mei.iter(f"{MEI_NS}staffDef"):
        clef = definition.find(f"{MEI_NS}clef")
        if definition.get("n") not in drawn:
            drawn[definition.get("n")] = [clef_of(clef) if clef is not None else clef_of(definition, "clef.")]
    for measure in mei.iter(f"{MEI_NS}measure"):
        for staff in measure.iter(f"{MEI_NS}staff"):
            for clef in staff.iter(f"{MEI_NS}clef"):
                if clef.get("sameas") is None and clef_of(clef) != drawn[staff.get("n")][-1]:
                    drawn[staff.get("n")].append(clef_of(clef))
    return drawn


@pytest.mark.parametrize("pages", list(_note_list_pieces().values()), ids=list(_note_list_pieces()))
def test_every_staff_shows_the_clefs_its_note_list_states_from_its_first_note_on(pages):
    texts = [paged_file(page) for page in pages]
    drawn = _drawn_clefs(ET.fromstring(load_toolkit(from_notes.score_from_pages(texts)).getMEI()))
    written = _written_clefs(texts)
    wanted = {staff: _clefs_a_staff_shows(events, notes.CLEFS["F" if int(staff) == len(drawn) > 1 else "G"])
              for staff, events in written.items()}
    assert {staff: drawn[staff] for staff in wanted} == wanted



def test_a_clef_stated_on_a_bar_where_every_staff_rests_is_drawn_from_there_on():
    heading, *lines = (DATA / "careful/schubert-kraehe-voice-opening.n1").read_text().splitlines()
    turn = lines.index("m4 len=48")
    pages = [heading + "\n" + "\n".join(lines[:turn]).replace("1.1: 48 r", "1.1: clef=F 48 r", 1),
             heading.replace("page=1", "page=2") + "\n" + "\n".join(lines[turn:]).replace("1.1: 48 r", "1.1: clef=G 48 r", 1)]
    drawn = _drawn_clefs(ET.fromstring(load_toolkit(from_notes.score_from_pages(pages)).getMEI()))
    assert drawn == {"1": _clefs_a_staff_shows(_written_clefs(pages)["1"], notes.CLEFS["G"])} == {"1": [notes.CLEFS["F"], notes.CLEFS["G"]]}

def test_a_careful_reading_covers_every_page_of_a_scan_longer_than_the_quick_reading(tmp_path, monkeypatch):
    import pikepdf
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    pages_read = []

    def read(data):
        pages_read.append(len(pdf_reader.open_pdf(data).pages))
        return pdf_reader.PdfReading(QUICK_READING.read_bytes(), pages_read[-1], True)

    monkeypatch.setattr(app.pdf_reader, "read_pdf", read)
    pdf = pikepdf.new()
    for _ in range(pdf_reader.READ_PAGES + 4):
        pdf.add_blank_page()
    out = io.BytesIO()
    pdf.save(out)
    asked = text_of(asyncio.run(app.read_pdf_data(out.getvalue(), "other", None, "read_pdf")))
    assert f"it has {pdf_reader.READ_PAGES + 4} pages, " in asked and pages_read == []
    card = asyncio.run(app.read_pdf_data(out.getvalue(), "other", None, "read_pdf"))
    score_id = text_of(card).split("score_id: ")[1].split()[0]
    total = pdf_reader.READ_PAGES + 4
    assert pages_read == [pdf_reader.READ_PAGES]
    steps = text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": score_id})))
    assert f"Your score has {total} pages; I show you the analysis of the first 2" in steps and f"page N of {total}" in steps
    pages = [f"N1 page={bar} div=1 ts=4/4 ks=0\nm{bar} len=4\n1.1: 4 C4" for bar in range(1, total + 1)]
    result = asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": score_id, "pages": pages}))
    assert not result.is_error and "It holds" not in text_of(result)
    assert f"read from their {total}-page PDF" in text_of(card)
    assert (f"Pages {pdf_reader.READ_PAGES + 1}-{total} were not read, to keep the wait short; to analyse them, send those "
            "pages as a separate PDF (it becomes a score of its own), or ask for the careful reading if I offered it.") in text_of(card)
    assert "reads up to" not in text_of(card)

    card_key = app.card_of(hashlib.sha256(out.getvalue()).hexdigest())
    saved = json.loads(app.store.get(card_key))
    del saved["of_pages"]
    app.store.put(card_key, json.dumps(saved).encode())
    app.store.put(app.reading_key(score_id), json.dumps({"pages": pdf_reader.READ_PAGES}).encode())
    again = asyncio.run(app.read_pdf_data(out.getvalue(), "other", None, "read_pdf"))
    assert pages_read == [pdf_reader.READ_PAGES] and f"read from their {total}-page PDF" in text_of(again)
    assert json.loads(app.store.get(app.reading_key(score_id))) == {"pages": total, "pdf_digest": hashlib.sha256(out.getvalue()).hexdigest()}


def test_a_page_a_helper_could_not_read_is_left_out_and_named_for_the_user(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    app.store.put("scores/QUICK1", QUICK_READING.read_bytes())
    app.store.put(app.reading_key("QUICK1"), json.dumps({"pages": 3}).encode())
    not_read = [f"NOT READ page={page}: too blurred to make out the notes" for page in (2, 3)]

    def handed_in(pages):
        return asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": "QUICK1", "pages": pages}))

    first_only = text_of(handed_in([PAGES[0], *not_read]))
    assert first_only.startswith("score_id: ") and "It holds" not in first_only
    assert ('Note for the user: "I could not make out the notes on pages 2 and 3 of your score, so those pages are not in this '
            'careful reading."') in first_only
    nothing = handed_in(not_read)
    assert nothing.is_error and text_of(nothing) == app.NOTHING_READ + app.FALLING_BACK.format(when=app.NO_CAREFUL_READING, kept=app.QUICK_AS_IT_IS)
    beyond = handed_in([PAGES[0], "NOT READ page=9: too blurred"])
    assert beyond.is_error and text_of(beyond).startswith("This PDF has 3 pages")
    read_after_all = text_of(handed_in([PAGES[0], not_read[0], PAGES[1]]))
    assert read_after_all.startswith("score_id: ") and "could not make out" not in read_after_all


def test_a_pdf_longer_than_the_careful_page_limit_is_read_up_to_its_first_pages_with_music_and_says_what_is_left(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    app.store.put("scores/QUICK1", QUICK_READING.read_bytes())
    total = app.CAREFUL_PAGES + 6
    app.store.put(app.reading_key("QUICK1"), json.dumps({"pages": total}).encode())
    offer = app.careful_warning(total, "other")
    assert f"Your score has {total} pages (a careful reading takes the first {app.CAREFUL_PAGES} with music); I show you" in offer
    steps = text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": "QUICK1"})))
    assert offer in steps and f"page N of {total} pages" in steps
    assert f"A careful reading takes the first {app.CAREFUL_PAGES} pages that have music." in steps
    pages = [f"N1 page={page} div=1 ts=4/4 ks=0\nm{page} len=4\n1.1: 4 C4" for page in range(1, total + 1)]

    def handed_in(numbers):
        return text_of(asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": "QUICK1", "pages": [pages[n - 1] for n in numbers]})))

    whole = handed_in(range(1, total + 1))
    assert f"measures 1 to {app.CAREFUL_PAGES}." in whole and "It holds" not in whole
    assert (f"A careful reading takes at most {app.CAREFUL_PAGES} pages with music, so pages {app.CAREFUL_PAGES + 1} to {total} "
            "of the PDF are not in it.") in whole
    assert (f'"This careful reading covers pages 1 to {app.CAREFUL_PAGES} of your score\'s {total} pages, as many pages with music '
            f'as a careful reading takes, so pages {app.CAREFUL_PAGES + 1} to {total} are not in it."') in whole
    after_a_title = handed_in(range(3, app.CAREFUL_PAGES + 3))
    assert f"measures 1 to {app.CAREFUL_PAGES}." in after_a_title
    assert f"It holds pages 3 to {app.CAREFUL_PAGES + 2} of the PDF's {total} pages; a page left out is taken to have no music." in after_a_title
    assert "handing it in with the others" not in after_a_title
    assert f"so pages {app.CAREFUL_PAGES + 3} to {total} of the PDF are not in it." in after_a_title
    late = handed_in([app.CAREFUL_PAGES + 1])
    assert "measures 1 to 1." in late and "handing it in with the others gives the whole piece" in late


def test_a_careful_reading_id_says_what_it_is(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    app.store.put("scores/QUICK1", QUICK_READING.read_bytes())
    app.store.put(app.reading_key("QUICK1"), json.dumps({"pages": 3}).encode())
    steps = text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": "QUICK1"})))
    reading_id = re.search(r"careful reading's own score_id \((\w+)\)", steps)[1]
    for tool, arguments in (("draft_analysis", {}),
                            ("render_analysis", {"annotations": {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"}]}})):
        refused = asyncio.run(app.mcp.call_tool(tool, {"score_id": reading_id, **arguments}))
        assert refused.is_error and text_of(refused) == app.A_CAREFUL_READING_ID, tool


@pytest.mark.parametrize("pages, in_claude", [(1, "15 to 25"), (3, "15 to 25"), (6, "15 to 25"), (7, "30 to 50"), (10, "30 to 50"),
                                              (13, "45 to 75"), (17, "45 to 75"), (19, "60 to 100"), (26, "60 to 100")])
def test_the_time_named_for_a_careful_reading_is_the_measured_one_for_its_product_and_pages(pages, in_claude):
    assert f"takes about {in_claude} minutes with one helper per page" in app.careful_warning(pages, "claude")
    in_chatgpt = app.careful_warning(pages, "chatgpt")
    assert ("takes about 5 to 10 minutes, far longer" if pages <= 2 else "goes 2 pages at a time") in in_chatgpt
    assert app.ALLOWANCE_FOR_TWO_PAGES in in_chatgpt and "Settings, then Usage" in in_chatgpt


BAR = "N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n"
STAFF_KEY_LINE = ("Line {line}: a staff key line looks like 't: 2 ks=0', once for a staff where it prints another key "
                  "signature than the bar line's: the staff, numbered 1 to 32, and the key signature printed on it")
BAD_PAGES = [
    (BAR + "1.1: 16 C4" + " " * note_rules.MAX_CHARS, "The note list is too long"),
    (BAR + "1.1: 16 C4\n1.1w: la\x01", "The note list holds a control character; write only plain text"),
    ("N1 page=1 div=4 ts=4/4\nm1 len=16\n1.1: 16 C4", note_rules.HEADING),
    ("N1 page=1 div=4 ts=4-4 ks=0\nm1 len=16\n1.1: 16 C4", "A time signature looks like ts=3/4, not ts=4-4"),
    ("N1 page=1 div=4 ts= ks=0\nm1 len=16\n1.1: 16 C4", "A time signature looks like ts=3/4, not ts="),
    ("N1 page=1 div=4 ts=4/4 ks=8s\nm1 len=16\n1.1: 16 C4", "A key signature looks like ks=0, ks=2s or ks=3f, not ks=8s"),
    ("N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16 foo\n1.1: 16 C4", "a bar line looks like 'm3 len=96', not 'm1 len=16 foo'"),
    ("N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16 ts=x\n1.1: 16 C4", "A time signature looks like ts=3/4, not ts=x"),
    ("N1 page=1 div=4 ts=4/4 ks=0\n1.1: 16 C4\n" + BAR[28:] + "1.1: 16 C4", "Line 2: a voice line needs a bar line like 'm3 len=96' before it"),
    ("N1 page=1 div=4 ts=4/4 ks=0\nx: f@0\n" + BAR[28:] + "1.1: 16 C4", "Line 2: a marks line needs a bar line like 'm3 len=96' before it"),
    ("N1 page=1 div=4 ts=4/4 ks=0\nc: C@0\n" + BAR[28:] + "1.1: 16 C4", "Line 2: a chord symbol line needs a bar line like 'm3 len=96' before it"),
    ("N1 page=1 div=4 ts=4/4 ks=0", "The note list has no measures"),
    ("N1 page=1 div=1 ts=1/4 ks=0\n" + "\n".join(f"m{bar} len=1\n1.1: 1 C4" for bar in range(1, note_rules.MAX_BARS + 2)),
     "The note list has 1001 bars; at most 1000 can be built"),
    ("N1 page=1 div=4 ts=4/4 ks=0\nm5 len=16\n1.1: 16 C4\nm3 len=16\n1.1: 16 D4",
     "Bar 3: bar numbers go up from one bar to the next, and m5 comes before it"),
    ("N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 16 C4\nm1 len=4\n1.1: 4 D4", "Bar 1: only the two parts of a bar split by the end "
     "of a line or a double bar line have one number, and together they last 4 quarter notes, not 5"),
    ("N1 page=1 div=4 ts=4/4 ks=0\nm1 len=260\n1.1: 260 C4", "Bar 1: len= makes this bar longer than 64 quarter notes"),
    ("N1 page=1 div=3 ts=4/4 ks=0\nm1 len=12\n1.1: 12 C4\nm2 len=5\n1.1: 4 C4 1 D4", "Bar 2: len= gives a length no bar can have"),
    ("N1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 16 C4", note_rules.HEADING),
    (BAR + "1-1: 16 C4", "Line 3: expected 'staff.voice: tokens', e.g. '1.1: 24 C4'"),
    (BAR + "40.1: 16 C4", "Staves are numbered 1 to 32 from the top and voices 1 to 8"),
    (BAR + "0.1: 16 C4", "Bar 1: invalid or repeated voice 0.1"),
    (BAR + "1.1: 16 C4\n1.1: 16 D4", "Bar 1: invalid or repeated voice 1.1"),
    (BAR + "1.1: 16 C4\n2.1: 16 r", "Bar 1: include all 1 staves"),
    (BAR + "1.1: 16 H4", "Bar 1: invalid pitch 'H4'"),
    (BAR + "1.1: 16 C10", "Bar 1: invalid pitch 'C10'"),
    (BAR + "1.1: 16 C###4", "Bar 1: invalid pitch 'C###4'"),
    (BAR + "x: q=0@0\n1.1: 16 C4", "Bar 1: 'q=0@0' is not a speed that can be played. A tempo is written in quarter notes per minute, "
     "from 10 to 1000, such as q=96@0."),
    (BAR.replace("4/4", "4/3") + "1.1: 16 C4", "A time signature looks like ts=3/4, not ts=4/3"),
    (BAR.replace("4/4", "400/400") + "1.1: 16 C4", "A time signature looks like ts=3/4, not ts=400/400"),
    (BAR + "1.1: gr 16 C4", "Grace rests are not supported"),
    (BAR + "1.1: 0 C4 16 C4", "Bar 1: duration must be positive"),
    (BAR + "1.1: C4 16 C4", "Bar 1: note/rest has no duration"),
    ("N1 page=1 div=5 ts=4/4 ks=0\nm1 len=20\n1.1: 7 C4 3 D4 10 E4", "Bar 1: a duration of 7 at div=5 cannot be written as one "
     "note; use plain or dotted note values, notes of a simple tuplet such as a triplet, or tied notes"),
    (BAR + "1.1: 12 C4", "Bar 1, voice 1.1 adds up to 3; expected 4 quarter notes"),
    (BAR + "1.1w: la\n1.1: 16 C4", "Bar 1: the words line 1.1w needs its voice line 1.1 before it"),
    (BAR + "1.1: 16 C4\n1.1w: la la", "Bar 1, 1.1w: 2 entries for 1 sung notes; write one entry for each note that is not "
     "a rest, a grace note or the continuation of a tie, and _ where no syllable is printed"),
    (BAR + "c: C@16\n1.1: 16 C4", "Bar 1: a chord symbol is written as symbol@position, without spaces, with the position "
     "in units from the start of the bar and below its len, e.g. D7@0, not 'C@16'"),
    (BAR + "x: zz\n1.1: 16 C4", "The note list could not be read: unknown mark 'zz'"),
    (BAR + "1.1: 16 C4)", "Bar 1, voice 1.1: a slur ends here that was never started; write ( before its first note"),
    (BAR + "1.1: 16 " + "(" * 17 + "C4" + ")" * 16, "Bar 1, voice 1.1: more than 16 slurs are open at once"),
    (BAR + "1.1: 16 (C4", "A slur starts in voice 1.1 and never ends; close it with ) after its last note"),
    (BAR.replace("len=16", "len=16 rep=twice") + "1.1: 16 C4", "A repeat sign is written rep=start, rep=end or rep=both, not rep=twice"),
    (BAR.replace("len=16", "len=16 ending=a") + "1.1: 16 C4", "An ending is written ending=1, ending=2 and so on, or ending=1,2 for a bracket marked 1.2., not ending=a"),
    ("N1 page=1 div=4 ts=4/4 ks=0\ni: Flute\n" + BAR[28:] + "1.1: 16 C4", "Line 2: the instruments line looks like 'i: 1=Flute "
     "2=Clarinet in Bb', one number=name for each staff, numbered 1 to 32 from the top"),
    ("N1 page=1 div=4 ts=4/4 ks=0\nt: 1 ks=flat\n" + BAR[28:] + "1.1: 16 C4", STAFF_KEY_LINE.format(line=2)),
    (BAR + "t: 1 ks=1f\nt: 1 ks=2f\n1.1: 16 C4", STAFF_KEY_LINE.format(line=4)),
    (BAR + "1.1: 8va( 16 C4", "An octave line starts in staff 1 and never ends; close it with )8va (or )8vb, )15ma, )15mb) "
     "after the last note under it"),
    (BAR + "1.1: 16 C4 )8va", "Bar 1, staff 1: an octave line ends here that was never started; write 8va( before the first "
     "note under it"),
    (BAR + "1.1: clef=G^15 16 C8", "Bar 1: invalid pitch 'C8' (it sounds as C10, with the clef's 8 and the octave lines)"),
]
RULES_ONLY = {"A time signature looks like ts=3/4, not ts=4/3", "A time signature looks like ts=3/4, not ts=400/400", "Staves are numbered 1 to 32 from the top and voices 1 to 8", "The note list has 1001 bars; at most 1000 can be built",
              "Bar 1: len= makes this bar longer than 64 quarter notes",
              "Bar 1: include all 1 staves", "A repeat sign is written rep=start, rep=end or rep=both, not rep=twice",
              "An ending is written ending=1, ending=2 and so on, or ending=1,2 for a bracket marked 1.2., not ending=a"}


def builds_without_the_rules(page):
    try:
        from_notes.score_from_notes(from_notes.join_pages([page]))
        from_notes.score_from_notes(page)
    except Exception:
        return False
    return True


@pytest.mark.parametrize("page, sentence", BAD_PAGES, ids=[sentence[:50] for _, sentence in BAD_PAGES])
def test_every_page_the_builder_refuses_gets_the_rules_sentence_first(page, sentence):
    assert note_rules.problems(page) == [sentence]
    with pytest.raises(notes.NotesError) as refused:
        from_notes.score_from_pages([page])
    assert str(refused.value) == ("Page 1: " if note_rules.page_number(page) else "Note list 1: ") + sentence
    assert builds_without_the_rules(page) == (sentence in RULES_ONLY)


@pytest.mark.parametrize("pages, sentence", [
    ([f"N1 page={page} div=1 ts=1/4 ks=0\n" + "\n".join(f"m{bar} len=1\n1.1: 1 C4" for bar in range(1, 601)) for page in (1, 2)],
     "The pages have 1200 bars together; at most 1000 can be built"),
    ([BAR + "1.1: 16 C4" + " " * (note_rules.MAX_CHARS // 2), BAR.replace("page=1", "page=2") + "1.1: 16 C4" + " " * (note_rules.MAX_CHARS // 2)], "The pages are longer than 200000 characters together"),
], ids=["bars", "characters"])
def test_pages_too_big_together_are_refused_before_they_are_joined(pages, sentence):
    assert note_rules.join_problems(pages) == [sentence]
    with pytest.raises(notes.NotesError, match=f"^{re.escape(sentence)}$"):
        from_notes.score_from_pages(pages)


BENCH = TRIAL / "bench"
REAL_PAGES = data_files("**/*.n1") + sorted(TRIAL.glob("*/page*.n1")) + sorted(BENCH.glob("codex/*/page*.n1")) + \
    sorted(BENCH.glob("sonnet/*/page*.n1"))


@pytest.mark.parametrize("page", [paged_file(path) for path in REAL_PAGES] + [page for page, _ in BAD_PAGES],
                         ids=[str(path.relative_to(path.parents[2])) for path in REAL_PAGES] + [s[:50] for _, s in BAD_PAGES])
def test_the_rules_pass_a_page_exactly_when_it_builds(page):
    found = note_rules.problems(page)
    try:
        from_notes.score_from_pages([page])
    except notes.NotesError as refused:
        assert found and str(refused).endswith(found[0])
    else:
        assert found == []


def test_the_real_pages_are_all_in_the_sweep():
    if not TRIAL.exists():
        pytest.skip("the trial's pages are not on this computer")
    assert len(list(BENCH.glob("codex/*/page*.n1"))) == len(list(BENCH.glob("sonnet/*/page*.n1"))) == 4


def music21_written_as(duration):
    found = quarterConversion(opFrac(duration))
    tuplet = found.tuplet
    return ([(shape.type, shape.dots) for shape in found.components],
            (tuplet.numberNotesActual, tuplet.numberNotesNormal, tuplet.durationNormal.type, tuplet.durationNormal.dots) if tuplet else None)


def lengths_up_to_a_whole_note(divs):
    return sorted({Fraction(units, div) for div in divs for units in range(1, 4 * div + 1)})


def test_the_rules_write_every_length_as_the_engraver_does():
    sample = random.Random(960).sample(lengths_up_to_a_whole_note(range(65, 961, 7)), 3000)
    lengths = lengths_up_to_a_whole_note(range(1, 65)) + sample
    assert [length for length in lengths if note_rules.written_as(length) != music21_written_as(length)] == []


def test_the_rules_write_every_length_up_to_div_960_as_the_engraver_does():
    if not os.environ.get("FULL_DURATION_PIN"):
        pytest.skip("about 40 processor minutes; set FULL_DURATION_PIN=1 to run it")
    lengths = lengths_up_to_a_whole_note(range(1, 961))
    assert [length for length in lengths if note_rules.written_as(length) != music21_written_as(length)] == []


REFUSED_BEFORE_THE_RULE_FILE = {9, 15, 17, 18, 19, 21, 23, 25, 27, 29, 30, 31}
GROUPS = {f"{count} notes in {span} quarter{'s' * (span > 1)}":
          f"N1 page=1 div={count} ts=4/4 ks=0\nm1 len={4 * count}\n1.1: {span} " + " ".join(["C5"] * count)
          + (f" {(4 - span) * count} r" if span < 4 else "")
          for count in range(2, 33) if count not in REFUSED_BEFORE_THE_RULE_FILE for span in (1, 2, 4)}
GROUPS["32 128ths"] = "N1 page=1 div=32 ts=4/4 ks=0\nm1 len=128\n1.1: 1 " + " ".join(["C5"] * 32) + " 96 r"
WRITTEN_AS_ONE_STAFF = {TRIAL / "efficiency/k-all-lean/s-song2/page1.n1", TRIAL / "efficiency/v3/d1/page1.n1",
                        TRIAL / "efficiency/v3/m1/page1.n1"}
LOCAL_PAGES = sorted(set(TRIAL.rglob("page*.n1")) - WRITTEN_AS_ONE_STAFF)


@pytest.mark.parametrize("path", sorted(path for path in WRITTEN_AS_ONE_STAFF if path.exists()), ids=str)
def test_a_trial_page_that_wrote_two_staves_as_one_is_refused(path):
    assert any("one staff has one clef" in problem for problem in note_rules.problems(path.read_text()))


@pytest.mark.parametrize("page", [*GROUPS.values(), *(paged_file(path) for path in data_files("**/*.n1") + LOCAL_PAGES)],
                         ids=[*GROUPS, *(str(path) for path in data_files("**/*.n1") + LOCAL_PAGES)])
def test_every_page_that_built_before_the_rule_file_passes_the_rules(page):
    assert note_rules.problems(page) == []
    from_notes.score_from_pages([page])


@pytest.mark.parametrize("count", sorted(REFUSED_BEFORE_THE_RULE_FILE))
def test_a_tuplet_the_engraver_cannot_write_is_refused_by_the_rules(count):
    page = f"N1 page=1 div={count} ts=4/4 ks=0\nm1 len={4 * count}\n1.1: 1 " + " ".join(["C5"] * count) + f" {3 * count} r"
    assert note_rules.problems(page) == [f"Bar 1: a duration of 1 at div={count} cannot be written as one note; use plain or "
                                         "dotted note values, notes of a simple tuplet such as a triplet, or tied notes"]


@pytest.mark.parametrize("text, reported", [
    (BAR + "1.1: 12 C4", "Bar 1, voice 1.1 adds up to 3; expected 4 quarter notes\n1 errors, 0 pitches outside the key signature"),
    (BAR + "1.1: 16 F#4", "0 errors, 1 pitches outside the key signature"),
    ("N1 page=1 div=4 ts=4/4 ks=2f\nt: 1 ks=0\nm1 len=16\n1.1: 16 E5\n2.1: 16 Eb4",
     "0 errors, 0 pitches outside the key signature"),
    ((RULES / "clarinet-own-key-page1.n1").read_text(), "0 errors, 0 pitches outside the key signature"),
    ((RULES / "clarinet-key-change-unstated-page1.n1").read_text(), "0 errors, 0 pitches outside the key signature"),
    ((RULES / "tie-carries-the-sharp-page1.n1").read_text(), "0 errors, 7 pitches outside the key signature"),
], ids=["bad", "good", "a-staff-in-its-own-key", "its-own-key-changes", "its-own-key-stays-when-the-page-key-changes",
        "a-tie-carries-the-sharp-into-the-next-bar"])
def test_the_kit_check_reports_what_the_builder_would_refuse(tmp_path, text, reported):
    page = tmp_path / "page1.n1"
    page.write_text(text)
    assert run_kit("check", page).strip().endswith(reported)


@pytest.mark.parametrize("scan, bars, marked", [
    ("chopin-op67-joseffy-two-mazurkas-scan", [5, 5, 6, 5, 6, 5], []),
    ("chopin-op67-small-page-scan", [5, 5, 6, 5, 6, 5], []),
    ("chopin-op67-joseffy-80dpi-scan", [5, 5, 6, 5, 6, 4], [(6, 3)]),
])
def test_the_kit_finds_the_printed_bars_or_marks_the_box_that_holds_two(tmp_path, scan, bars, marked):
    run_kit("pages", DATA / f"{scan}.pdf", tmp_path, needs="pypdfium2")
    systems = run_kit("layout", tmp_path / "page1.png", tmp_path / "overview.png").split("\nsystem ")[1:]
    assert [int(re.search(r"bars \((\d+)\)", system)[1]) for system in systems] == bars
    assert [(number, int(box)) for number, system in enumerate(systems, 1)
            for box in re.findall(r"bar (\d+) is much wider", system)] == marked


def test_the_kit_labels_carry_the_key_signature_until_it_changes(tmp_path):
    run_kit("pages", DATA / "chopin-28-4-mutopia.pdf", tmp_path, needs="pypdfium2")

    def systems(*key):
        out = run_kit("label", tmp_path / "page1.png", tmp_path / "crops", "--clefs", "G,F", *key)
        return [[line for line in system.splitlines() if line.startswith("  ")] for system in re.split(r"^system ", out, flags=re.M)[1:]]

    def sharpened(lines):
        return [re.sub(r"\bF(\d)", r"F#\1", line) for line in lines]

    bare = systems()
    assert not any("#" in line for system in bare for line in system)
    assert systems("--key", "1#") == [sharpened(system) for system in bare]
    assert any("F#" in line for line in sharpened(bare[0]))
    assert systems("--key", "1#,2@0=0") == [sharpened(bare[0])] + bare[1:]
    assert systems("--key", "0,2@0=1#") == [bare[0]] + [sharpened(system) for system in bare[1:]]
    keys = run_kit("label", tmp_path / "page1.png", tmp_path / "crops", "--clefs", "G,F", "--key", "1#,1@600=3b,2@0=0")
    assert re.findall(r"^system \d+: key ([^,]+),", keys, flags=re.M)[:3] == ["1# then 3b from x=600", "0", "0"]


def test_the_kit_puts_no_labels_on_the_clef_and_brace(tmp_path):
    run_kit("pages", DATA / "chopin-op67-joseffy-two-mazurkas-scan.pdf", tmp_path, needs="pypdfium2")
    out = run_kit("label", tmp_path / "page1.png", tmp_path / "crops", "--clefs", "G,F")
    assert "  1.1: x330 G3?(ledger)\n" in out


def test_the_kit_says_when_the_key_given_differs_from_the_key_printed(tmp_path):
    run_kit("pages", DATA / "chopin-28-4-mutopia.pdf", tmp_path, needs="pypdfium2")

    def differs(key):
        out = run_kit("label", tmp_path / "page1.png", tmp_path / "crops", "--clefs", "G,F", "--key", key)
        return re.findall(r"^KEY DIFFERS in system (\d+): the tool counts 1 sharp in the key signature .* the key given is (\S+)\.", out, flags=re.M)

    assert differs("0") == [(system, "0") for system in ("1", "2", "4", "5", "6")]
    assert differs("1#") == []
    assert [system for system, _ in differs("2#")] == ["1", "2", "4", "5", "6"]


def test_the_kit_check_gives_the_same_reminders_when_the_file_starts_with_an_empty_line(tmp_path):
    page = tmp_path / "page1.n1"
    said = []
    for opening in ("", "\n"):
        page.write_text(opening + BAR + "1.1: 16 C#4")
        said.append(run_kit("check", page))
    assert "C#4 departs from the key signature" in said[0] and said[1] == said[0]


def test_the_kit_check_notes_a_clef_that_gains_an_8_on_the_same_staff(tmp_path):
    def noted(voices):
        page = tmp_path / "page1.n1"
        page.write_text("N1 page=1 div=1 ts=1/4 ks=0\n" + "".join(f"m{bar} len=1\n1.1: {voice}\n" for bar, voice in enumerate(voices, 1)))
        return [line for line in run_kit("check", page).splitlines() if "small 8" in line]

    assert noted(["clef=G 1 C5", "clef=G^8 1 C5"]) == [f"m2 1.1: NOTE clef=G^8 after clef=G on this staff: {notetool.OCTAVE_CLEF}"]
    assert noted(["clef=G^8 1 C5", "clef=G^8 1 C5"]) == noted(["clef=G 1 C5", "clef=F 1 C3"]) == []


@pytest.mark.parametrize("bars, reminders", [
    ("m1 len=16\n1.1: 8 F4+Ab4~ F4+Ab4", ["m1 1.1: F4+Ab4~ ties only Ab4; the next chord has F4 again"]),
    ("m1 len=16\n1.1: 16 C4+F4+Ab4~\nm2 len=16\n1.1: 16 C4+F4+Ab4", ["m1 1.1: C4+F4+Ab4~ ties only Ab4; the next chord has C4 and F4 again"]),
    ("m1 len=16\n1.1: 8 F4~+Ab4~ F4+Ab4\nm2 len=16\n1.1: 8 F4+Ab4~ E4+Ab4", []),
    ("m1 len=16\n1.1: 4 Bb4 C5 B4 B4", ["m1 1.1: B4 comes after Bb4 in this bar"]),
    ("m1 len=16\nt: 1 ks=1s\n1.1: 4 F4 C5 F#4 G4", ["m1 1.1: F#4 comes after F4 in this bar"]),
    ("m1 len=16\n1.1: 8 r 8 B4\n1.2: 4 Bb4 12 r", ["m1 1.1: B4 comes after Bb4 in this bar"]),
    ("m1 len=16\n1.1: 4 Bb4 C5 B5 Bb4~\nm2 len=16\n1.1: 8 Bb4 B4", []),
])
def test_the_kit_check_asks_about_a_chord_tied_in_part_and_a_note_that_goes_back_to_the_key(tmp_path, bars, reminders):
    (tmp_path / "page.n1").write_text(f"N1 page=1 div=4 ts=4/4 ks=0\n{bars}\n")
    said = run_kit("check", tmp_path / "page.n1").splitlines()
    asked = [line for line in said if "ties only" in line or "comes after" in line]
    assert len(asked) == len(reminders) and all(map(str.startswith, asked, reminders))
    assert said[-1].startswith("0 errors")


def test_parts_written_as_voices_of_one_staff_are_named_for_the_helper(tmp_path):
    page = tmp_path / "page1.n1"
    page.write_text("N1 page=1 div=1 ts=1/4 ks=0\nm1 len=1\n1.1: clef=G 1 C5\n1.2: clef=C 1 C4\n1.3: clef=F 1 C3\n"
                    "m2 len=1\n1.1: clef=G 1 C5\n1.2: 1 E4\n2.1: clef=F 1 C3\n")
    assert [line for line in run_kit("check", page).splitlines() if "one clef" in line] == [
        "Bar 1: the voices of staff 1 start with clef=C and clef=F and clef=G, but one staff has one clef; a part printed "
        "on its own staff is written with that staff's number, as in 3.1"]


def test_the_kit_shows_the_page_or_an_area_as_printed_with_rulers(tmp_path):
    run_kit("pages", DATA / "chopin-28-4-mutopia.pdf", tmp_path, needs="pypdfium2")
    page, area = tmp_path / "page.png", tmp_path / "area.png"
    assert run_kit("plain", tmp_path / "page1.png", page).strip() == f"{page}: {notetool.PLAIN}"
    run_kit("plain", tmp_path / "page1.png", area, "--area", 400, 500, 400, 450)
    assert Image.open(page).size == (notetool.PAGE_WIDTH + 60, 3508 + 30) and Image.open(area).size == (4 * 100 + 60, 4 * 50 + 30)
    with pytest.raises(subprocess.CalledProcessError):
        run_kit("plain", tmp_path / "page1.png", area, "--area", 400, 9000, 400, 450)


@pytest.mark.parametrize("answer, said", [
    ("NOT READ page=1: the scan is too faint", "0 errors; NOT READ page=1: is a whole answer without notes"),
    ("NO MUSIC page=1: a title page", "0 errors; NO MUSIC is a whole answer without notes"),
])
def test_the_check_takes_an_answer_without_notes_as_no_error(tmp_path, answer, said):
    page = tmp_path / "page1.n1"
    page.write_text(answer)
    assert run_kit("check", page).startswith(said)


BARS_TOO_LONG = """N1 page=1 div=8 ts=4/4 ks=0
m1 len=52
1.1: clef=G 8 C5 E5 4 (D5 C5 B4 A4) 8 G4 F4 4 E4
2.1: clef=F 32 C3+G3 20 C3
m2 len=32
1.1: 16 F4 A4
2.1: 32 F2
m3 len=32
1.1: 16 G4 B4
2.1: 32 G2
m4 len=43
1.1: 8 C5 1 (D5 C5 B4) 16 C5 G4
2.1: 32 C3 11 C2
"""


def test_the_check_says_what_to_look_for_in_a_bar_that_is_too_long(tmp_path):
    page = tmp_path / "page1.n1"
    page.write_text(BARS_TOO_LONG)
    said = run_kit("check", page).splitlines()
    assert [line.split(":")[0] for line in said if "is longer than a full bar" in line] == ["m1", "m4"]


def run_kit(*command, needs="cv2"):
    python = next((python for python in (sys.executable, shutil.which("python3")) if python and subprocess.run(
        [python, "-c", f"import cv2, scipy, {needs}"], capture_output=True).returncode == 0), None)
    if python is None:
        pytest.skip("no Python with the kit's image packages on this computer")
    kit = Path(__file__).parent.parent / "kit" / "notetool.py"
    return subprocess.run([python, str(kit), *map(str, command)], capture_output=True, text=True, check=True).stdout


@pytest.mark.parametrize("voice, sentence", [
    ("clef=G^8 8va( 8 F5>~ )8va 8 F5", "Bar 1: invalid pitch 'F5>~' (it sounds as F7>~, with the clef's 8 and the octave lines)"),
    ("8va( 8 (E5 F5))8va 8 r", "Bar 1: write )8va as an entry of its own, with a space before and after it, not 'F5))8va'"),
], ids=["names-what-was-written", "octave-line-stuck-to-a-slur"])
def test_a_check_message_quotes_what_the_helper_wrote(voice, sentence):
    assert note_rules.problems(BAR + "1.1: " + voice)[0] == sentence
    with pytest.raises(notes.NotesError, match=re.escape(sentence)):
        from_notes.score_from_pages([BAR + "1.1: " + voice])


def trial_pages(case, *numbers):
    if not (TRIAL / case).exists():
        pytest.skip("the trial's pages are not on this computer")
    return [paged_file(TRIAL / case / f"page{number}.n1") for number in numbers]


def events_of(score):
    return [(measure.name, event.staff, event.pitch) for measure in ScoreIndex(load_toolkit(score).getMEI()).measures
            for event in measure.events if event.pitch]


def test_a_page_with_fewer_unnamed_staves_is_sent_back_once_then_kept_on_the_staves_of_its_clefs_and_shaded(tmp_path, monkeypatch, caplog):
    pages = trial_pages("c0306c", 1, 2)
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "platform", lambda ctx: "claude")
    app.store.put(app.reading_key("QUICK1"), json.dumps({"pages": 4}).encode())
    caplog.set_level("WARNING", logger="engine.output_checks")
    reading = careful_id()
    first = hand_in(pages, reading)
    assert not first.is_error and "score_id:" not in text_of(first)
    assert "The careful reading is not stored yet" in text_of(first)
    assert "Page 2 has 1 staff in a system and page 1 has 2 staves: count the staves again" in text_of(first)
    assert "output check failed: pages agree on their staves (pages 2)" in caplog.messages
    caplog.clear()
    second = hand_in(pages, reading)
    assert not second.is_error, text_of(second)
    assert ("Page 2 of my careful reading did not agree with page 1: it has 1 staff where page 1 has 2 staves, and its "
            "staves were placed on page 1's by their clefs") in text_of(second)
    code = text_of(second).split()[1]
    assert asyncio.run(app.shaded_bars(code)) == list(range(17, 33))
    assert {event[1] for event in events_of(app.store.get(f"scores/{code}")) if int(event[0]) >= 17} == {1}
    assert "output check on a second reading: pages agree on their staves (page 2) confirmed" in caplog.messages


ORCHESTRA = ["Flute 1", "Flute 2", "Oboe 1", "Oboe 2", "Clarinet in Bb 1", "Clarinet in Bb 2", "Bassoon 1", "Bassoon 2",
             "Horn in F 1.3", "Horn in F 2.4", "Trumpet in Bb 1", "Trumpet in Bb 2", "Trombone 1", "Trombone 2", "Tuba",
             "Timpani", "Snare drum", "Bass drum", "Cymbals", "Harp", "Harp", "Violins 1", "Violins 2", "Violas", "Cellos",
             "Double bass"]


def with_names(page, kept, line="i: concert"):
    places = {old: new for new, old in enumerate(kept, 1)}
    lines = page.splitlines()
    named = [lines[0], line + " " + " ".join(f"{places[staff]}={ORCHESTRA[staff - 1]}" for staff in kept)] if line else [lines[0]]
    for text in lines[1:]:
        voice = re.fullmatch(r"(\d+)\.(\d+)(w?):(.*)", text)
        if voice and int(voice[1]) not in places:
            continue
        named.append(f"{places[int(voice[1])]}.{voice[2]}{voice[3]}:{voice[4]}" if voice else text)
    return "\n".join(named)


def test_a_later_page_that_leaves_out_resting_staves_and_names_its_instruments_is_taken(tmp_path, monkeypatch):
    fourth, fifth = trial_pages("4a3d12", 4, 5)
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    app.store.put(app.reading_key("QUICK1"), json.dumps({"pages": 6}).encode())
    resting = [staff for staff in range(1, 27) if not re.search(rf"^{staff}\.\d+: .*[A-G][#b]*\d", fifth, re.M)]
    kept = [staff for staff in range(1, 27) if staff not in resting[:6]]
    unnamed = hand_in([with_names(fourth, range(1, 27), ""), with_names(fifth, kept, "")], careful_id())
    assert "Page 5 has 20 staves in a system and page 4 has 26 staves" in text_of(unnamed)
    taken = hand_in([with_names(fourth, range(1, 27)), with_names(fifth, kept)])
    assert "score_id:" in text_of(taken) and "shaded" not in text_of(taken), text_of(taken)
    score = app.store.get(f"scores/{text_of(taken).split()[1]}")
    root = ET.fromstring(score)
    assert [part.findtext("part-name") for part in root.iter("score-part")] == list(dict.fromkeys(ORCHESTRA))
    assert root.find(".//transpose") is None
    fifth_page = {(name, staff) for name, staff, _ in events_of(score) if int(name) > 7}
    assert {staff for _, staff in fifth_page} == {staff for staff in range(1, 27) if staff not in resting}


def test_a_page_that_takes_its_time_signature_follows_the_one_in_force_at_the_end_of_the_page_before():
    pages = trial_pages("831deb/whole", *range(1, 9))
    taken = [pages[0]] + [re.sub(r"ts=(\S+) ks", r"ts=\1? ks", page, count=1) for page in pages[1:]]
    joined = from_notes.hand_in(taken)
    meters = {measure.number: measure.meter for measure in ScoreIndex(load_toolkit(joined.score).getMEI()).measures}
    assert (meters[93], meters[94], meters[95], meters[122], meters[123], meters[198]) == ("6/8", "6/8", "2/2", "2/2", "2/2", "2/2")
    assert joined.doubts == []
    as_printed = ScoreIndex(load_toolkit(from_notes.score_from_pages(pages)).getMEI())
    assert (as_printed.measure(94).meter, as_printed.measure(123).meter) == ("3/4", "4/4")


def test_an_assumed_time_signature_with_bars_of_another_length_is_a_doubt():
    first = "N1 page=1 div=2 ts=6/8 ks=0\nm1 len=6\n1.1: 6 C4\nm2 len=6\n1.1: 6 D4"
    doubts = from_notes.hand_in([first, "N1 page=2 div=2 ts=4/4? ks=0\nm1 len=8\n1.1: 8 E4"]).doubts
    assert [(doubt.rule, doubt.page) for doubt in doubts] == [(from_notes.TIME, 2)]
    assert doubts[0].reason.startswith("Page 2 takes the time signature 4/4 without one printed, but page 1 ends in 6/8")


def test_a_bar_split_by_a_repeat_sign_is_drawn_as_two_measures_of_one_bar():
    pages = trial_pages("04fc05", 1, 2)
    unmarked = ScoreIndex(load_toolkit(from_notes.score_from_pages(pages)).getMEI()).measures
    assert [measure.number for measure in unmarked] == list(range(22))
    marked = pages[0].replace("m8 len=180", "m8 len=180 rep=end").replace("m10 len=192", "m10 len=192 rep=end", 1)
    score = from_notes.score_from_pages([marked, pages[1]])
    bars = ScoreIndex(load_toolkit(score).getMEI()).measures
    assert [measure.number for measure in bars] == list(range(21)) and bars[8].length == 4 and len(bars[8].segments) == 2
    drawn = ET.fromstring(score).find("part").findall("measure")
    assert [measure.get("number") for measure in drawn[8:11]] == ["8", "8a", "9"]
    assert [(measure.get("number"), line.findtext("bar-style")) for measure in drawn for line in measure.iter("barline")] == [
        ("8", "light-heavy"), ("9", "light-heavy")]


def test_an_octave_clef_and_an_octave_line_turn_printed_pitches_into_sounding_ones_and_the_clef_is_drawn_as_printed():
    page = ("N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: clef=G^8 8 C5 8va( E5 )8va\n2.1: clef=F_8 16 C3\n"
            "m2 len=16\n1.1: 8 C5 clef=G 8 C5\n2.1: 8vb( 16 C3 )8vb")
    score = from_notes.score_from_pages([page])
    assert sorted(events_of(score)) == [("1", 1, "C6"), ("1", 1, "E7"), ("1", 2, "C2"), ("2", 1, "C5"), ("2", 1, "C6"), ("2", 2, "C1")]
    clefs = [(clef.findtext("sign"), clef.findtext("clef-octave-change")) for clef in ET.fromstring(score).iter("clef")]
    assert clefs == [("G", "1"), ("F", "-1"), ("G", None)]




def rules(*names):
    return [(RULES / f"{name}.n1").read_text() for name in names]


def stored(result):
    return app.store.get(f"scores/{text_of(result).split()[1]}")


def parts_of(score):
    root = ET.fromstring(score)
    return [(name.findtext("part-name"), part.findtext("measure/attributes/key/fifths"), part.findtext("measure/attributes/transpose/chromatic"),
             part.findtext("measure/attributes/transpose/octave-change"))
            for name, part in zip(root.iter("score-part"), root.iter("part"))]


@pytest.fixture
def scan_of_three_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "platform", lambda ctx: "claude")
    app.store.put(app.reading_key("QUICK1"), json.dumps({"pages": 3}).encode())


def test_a_clean_copy_of_a_careful_reading_keeps_its_words_and_slurs_and_says_what_may_be_missing(scan_of_three_pages):
    page = (DATA / "careful/schubert-kraehe-voice-opening.n1").read_text().replace("1.1: 12 C5 B4 C5 G4", "1.1: 12 (C5 B4 C5 G4)", 1)
    code = text_of(hand_in([page])).split()[1]
    corrected = asyncio.run(app.mcp.call_tool("correct_bars", {"score_id": code, "replacement_bars": "N1 div=24 ts=2/4 ks=3f\nm7 len=48\n1.1: 24 Bb4 24 G4"}))
    missing = 'Note for the user: "The title, the signs for loud and soft, and some other signs of your score may be missing."'
    for score_id in (code, corrected.structured_content["score_id"]):
        drawn = asyncio.run(app.mcp.call_tool("render_analysis", {"score_id": score_id, "annotations": {"annotations": []}, "view": "clean"}))
        assert missing in text_of(drawn) and "words, slurs" not in text_of(drawn)
        kept = ET.fromstring(app.store.get(f"files/{drawn.structured_content['musicxml_url'].rsplit('/', 1)[1]}"))
        assert "Krä" in [syllable.text for syllable in kept.iter("text")] and kept.find(".//slur") is not None
        reduced = text_of(asyncio.run(app.mcp.call_tool("render_analysis", {"score_id": score_id, "annotations": {"annotations": []}, "view": "clean", "piano": True})))
        assert "This piano version leaves out the title, slurs, pedal marks and some other signs of your score. It may also leave out some inner notes where two hands cannot reach them all. The words of a song stay only when the voice has most of the melody." in reduced
        assert "may be missing" not in reduced


def test_bars_longer_than_their_time_signature_are_sent_back_once_then_only_they_are_shaded(scan_of_three_pages):
    reading, page = careful_id(), BARS_TOO_LONG
    first = text_of(hand_in([page], reading))
    assert "not stored yet" in first
    assert "m1 (6.5 quarter notes where 4/4 holds 4), m4 (5.38 quarter notes where 4/4 holds 4)" in first
    second = text_of(hand_in([page], reading))
    assert ("On page 1, bars 1 and 4 do not keep to the time signature: my reading has more beats there than it allows, "
            "and a second reading did not change that. They are shaded") in second
    assert asyncio.run(app.shaded_bars(second.split()[1])) == [1, 4]


@pytest.mark.parametrize("name", ["schubert-kraehe-voice-opening", "rules/pickup-page2", "rules/repeat-and-endings-page1"])
def test_a_pickup_and_a_bar_split_by_a_repeat_are_not_too_long(name):
    doubts = from_notes.hand_in([(DATA / f"careful/{name}.n1").read_text()]).doubts
    assert from_notes.LENGTH not in [doubt.rule for doubt in doubts]


def test_a_page_that_disagrees_is_sent_back_once_then_shaded_and_named_by_its_pdf_page(scan_of_three_pages):
    reading = careful_id()
    first = text_of(hand_in(rules("octave-apart-page2", "octave-apart-page3"), reading))
    assert "not stored yet" in first and "Page 2 has staff 1 around G4, page 3 has it around G5 in the same clef" in first
    assert f"score_id {reading}" in first
    assert not list(app.store.folder.glob("usage/*.json"))
    second = hand_in(rules("octave-apart-page2", "octave-apart-page3"), reading)
    assert ('Note for the user: "Page 3 of my careful reading did not agree with page 2: staff 1 sounds about an octave away '
            'from page 2, and a second reading did not change that. Its bars (3 to 4) are shaded') in text_of(second)
    assert asyncio.run(app.shaded_bars(text_of(second).split()[1])) == [3, 4]
    assert json.loads(next(app.store.folder.glob("usage/*.json")).read_text())["draft"] == 1


def test_a_hand_in_with_the_pdfs_score_id_is_shaded_at_once_and_says_it_was_not_checked_again(scan_of_three_pages):
    result = text_of(hand_in(rules("octave-apart-page2", "octave-apart-page3")))
    assert "not stored yet" not in result
    assert "staff 1 sounds about an octave away from page 2, and I could not check it again. Its bars (3 to 4)" in result
    assert app.store.get(app.careful_key("QUICK1")) is None


def test_two_chats_with_one_pdf_each_get_their_own_reading_and_send_back(scan_of_three_pages):
    first_chat, second_chat = careful_id(), careful_id()
    assert first_chat != second_chat
    assert "not stored yet" in text_of(hand_in(rules("octave-apart-page2", "octave-apart-page3"), first_chat))
    assert "not stored yet" in text_of(hand_in(rules("octave-apart-page2", "octave-apart-page3"), second_chat))
    assert "a second reading did not change that" in text_of(hand_in(rules("octave-apart-page2", "octave-apart-page3"), first_chat))


def test_one_page_alone_keeps_its_page_number_and_logs_no_second_reading_of_a_page_it_does_not_hold(scan_of_three_pages, caplog):
    reading = careful_id()
    hand_in(rules("octave-apart-page2", "octave-apart-page3"), reading)
    caplog.set_level("WARNING", logger="engine.output_checks")
    caplog.clear()
    alone = text_of(hand_in(rules("octave-apart-page2"), reading))
    assert "It holds page 2 of the PDF's 3 pages; a page left out is taken to have no music." in alone
    assert [message for message in caplog.messages if " not run: " not in message] == []


def test_a_page_with_fewer_staves_is_matched_by_the_names_it_shares_with_the_page_with_most_staves(scan_of_three_pages):
    score = stored(hand_in(rules("three-staves-page1", "violin-rests-page2"), careful_id()))
    assert [name for name, *_ in parts_of(score)] == ["Flute", "Violin", "Cello"]
    assert sorted(events_of(score)) == [("1", 1, "D5"), ("1", 2, "B4"), ("1", 3, "G2"), ("2", 1, "E5"), ("2", 3, "C3")]


def test_pages_with_the_same_number_of_staves_are_matched_by_position_whatever_their_names(scan_of_three_pages):
    result = hand_in(rules("three-staves-page1", "other-spellings-page2"), careful_id())
    assert "score_id:" in text_of(result) and "shaded" not in text_of(result)
    assert [name for name, *_ in parts_of(stored(result))] == ["Flute", "Violin", "Cello"]


def test_a_page_with_fewer_unnamed_staves_is_sent_back_with_the_names_then_shaded_without_a_new_part(scan_of_three_pages):
    reading = careful_id()
    first = text_of(hand_in(rules("three-staves-page1", "two-staves-unnamed-page2"), reading))
    assert ("Page 2 has 2 staves in a system and page 1 has 3 staves: count the staves again. Page 1 names these staves: "
            "Flute, Violin, Cello; write your i: line with these names for the staves your page shows.") in first
    second = hand_in(rules("three-staves-page1", "two-staves-unnamed-page2"), reading)
    assert ("Page 2 of my careful reading did not agree with page 1: it has 2 staves where page 1 has 3 staves, and its "
            "staves 1 and 2 could not be matched to one of page 1's, so their music is left out, and a second reading did not "
            "change that. Its bar 2 is shaded because it may be misread.") in text_of(second)
    assert [name for name, *_ in parts_of(stored(second))] == ["Flute", "Violin", "Cello"]
    assert [event for event in events_of(stored(second)) if event[0] == "2"] == []


def test_a_piano_named_by_hands_keeps_each_hand_on_its_staves_where_a_page_prints_it_on_four(scan_of_three_pages):
    result = hand_in(rules("piano-hands-page1", "piano-hands-on-four-staves-page2"), careful_id())
    assert "score_id:" in text_of(result) and "shaded" not in text_of(result), text_of(result)
    score = stored(result)
    assert [name for name, *_ in parts_of(score)] == ["Piano"]
    assert sorted(events_of(score)) == [("1", 1, "E5"), ("1", 3, "C3"), ("2", 1, "F5"), ("2", 3, "D3"), ("3", 1, "B5"), ("3", 3, "G4"),
                                        ("4", 1, "C6"), ("4", 2, "A5"), ("4", 3, "C3"), ("4", 4, "C2")]


def test_a_staff_name_in_brackets_is_not_printed_and_is_drawn_only_where_another_page_prints_it(scan_of_three_pages):
    unnamed_piano = [page.replace("1=Piano right hand 2=Piano left hand", "1=[Piano right hand] 2=[Piano left hand]")
                     for page in rules("piano-hands-page1")]
    first_page = "N1 page=1 div=1 ts=3/4 ks=0\ni: 1=Violin 2=[Cello]\nm1 len=3\n1.1: clef=G 3 E5\n2.1: clef=F 3 C3"
    second_page = "N1 page=2 div=1 ts=3/4? ks=0\ni: 1=[Violin] 2=[Cello]\nm1 len=3\n1.1: clef=G 3 F5\n2.1: clef=F 3 D3"
    piano = hand_in(unnamed_piano, careful_id())
    strings = hand_in([first_page, second_page], careful_id())
    assert [name for name, *_ in parts_of(stored(piano))] == [""] and "shaded" not in text_of(piano)
    assert [name for name, *_ in parts_of(stored(strings))] == ["Violin", ""] and "shaded" not in text_of(strings)
    assert sorted(events_of(stored(strings))) == [("1", 1, "E5"), ("1", 2, "C3"), ("2", 1, "F5"), ("2", 2, "D3")]


def test_pages_with_the_same_number_of_staves_in_another_order_are_matched_by_their_names(scan_of_three_pages):
    result = hand_in(rules("ossia-above-page1", "ossia-below-page2"), careful_id())
    assert "score_id:" in text_of(result) and "shaded" not in text_of(result), text_of(result)
    assert sorted(events_of(stored(result))) == [("1", 1, "C6"), ("1", 2, "E5"), ("1", 3, "C3"), ("2", 1, "D6"), ("2", 2, "F5"),
                                                 ("2", 3, "D3")]


def test_a_piano_page_without_hands_against_a_piano_on_four_staves_is_sent_back_with_the_names(scan_of_three_pages):
    first = text_of(hand_in(rules("piano-unnamed-hands-page1", "piano-hands-on-four-staves-page2"), careful_id()))
    assert ("Page 1 has 2 staves in a system and page 2 has 4 staves: count the staves again. Page 2 does not name Piano, Piano. "
            "Page 2 names these staves: Piano right hand, Piano right hand, Piano left hand, Piano left hand") in first


def test_a_staff_that_matches_no_staff_of_the_page_with_most_staves_is_put_on_none(scan_of_three_pages):
    reading = careful_id()
    first = text_of(hand_in(rules("three-staves-page1", "flute-and-abbreviated-cello-page2"), reading))
    assert "Page 1 does not name Vc.. Page 1 names these staves: Flute, Violin, Cello" in first
    second = text_of(hand_in(rules("three-staves-page1", "flute-and-abbreviated-cello-page2"), reading))
    assert "its staff 2 (Vc.) could not be matched to one of page 1's, so its music is left out" in second
    assert [event for event in events_of(stored(hand_in(rules("three-staves-page1", "flute-and-abbreviated-cello-page2"), reading)))
            if event[0] == "2"] == [("2", 1, "E5")]


def test_a_time_signature_written_with_a_question_mark_gives_way_to_the_one_in_force_when_the_bars_are_as_long():
    pages = rules("meter-printed-page1", "meter-assumed-page2", "meter-printed-page3", "meter-assumed-page4")
    built = from_notes.hand_in(pages)
    meters = [measure.meter for measure in ScoreIndex(load_toolkit(built.score).getMEI()).measures]
    assert meters == ["6/8"] * 4 + ["2/2"] * 4 and built.doubts == []


def test_a_bar_split_by_a_repeat_sign_is_one_bar_8_and_8a_and_two_endings_stay_two_bars(scan_of_three_pages):
    result = hand_in(rules("repeat-and-endings-page1"))
    score = stored(result)
    bar_2 = correct.bars_from_musicxml(score, 2)
    assert bar_2.splitlines()[1:] == ["m2 len=4", "1.1: 3 D5 1 E5"]
    corrected = asyncio.run(app.mcp.call_tool("correct_bars", {"score_id": text_of(result).split()[1],
                                                               "replacement_bars": bar_2.replace("3 D5", "3 F5")}))
    assert not corrected.is_error and "Bar 2: D5 changed to F5." in text_of(corrected)
    drawn = ET.fromstring(score).find("part").findall("measure")
    assert [measure.get("number") for measure in drawn] == ["1", "2", "2a", "3", "4", "5"]
    assert [(measure.get("number"), line.get("location"), line.find("repeat").get("direction"))
            for measure in drawn for line in measure.iter("barline") if line.find("repeat") is not None] == [
        ("1", "left", "forward"), ("2", "right", "backward"), ("3", "left", "forward"), ("4", "right", "backward")]
    assert [measure.number for measure in ScoreIndex(load_toolkit(score).getMEI()).measures] == [1, 2, 3, 4, 5]


def keys_of_parts(score):
    return [(name.findtext("part-name"), [bar.findtext("attributes/key/fifths") for bar in part.findall("measure")],
             part.find(".//transpose") is not None)
            for name, part in zip(ET.fromstring(score).iter("score-part"), ET.fromstring(score).iter("part"))]


def shown_as_printed(parts):
    return (f"My reading shows {parts} as printed: where an instrument is a transposing one, its notes sound at a different "
            "pitch than shown, and the analysis across the parts may be off there.")


CLARINET_SHOWN_AS_PRINTED = shown_as_printed("the Clarinet in Bb part")


@pytest.mark.parametrize("names, parts, pitches, said", [
    (["clarinet-own-key-page1"], [("Clarinet in Bb", ["0", "-1"], False), ("Piano", ["-2", "-3"], False)],
     ["D5", "Bb4"], [CLARINET_SHOWN_AS_PRINTED]),
    (["clarinet-key-change-unstated-page1"], [("Clarinet in Bb", ["0", None], False), ("Piano", ["-2", "-3"], False)],
     ["D5", "B4"], [CLARINET_SHOWN_AS_PRINTED]),
    (["clarinet-named-only-page1"], [("Clarinet in Bb", ["-2"], False), ("Piano", ["-2"], False)], ["D5"],
     [CLARINET_SHOWN_AS_PRINTED]),
    (["clarinet-with-sounds-page1"], [("Clarinet in Bb", ["0"], False), ("Piano", ["-2"], False)], ["D5"],
     [CLARINET_SHOWN_AS_PRINTED]),
    (["clarinet-own-key-page1", "clarinet-in-a-page2", "clarinet-unstated-page3"],
     [("Clarinet in Bb", ["0", "-1", "1", "-2"], False), ("Piano", ["-2", "-3", "-2", None], False)],
     ["D5", "Bb4", "E5", "D5"], [CLARINET_SHOWN_AS_PRINTED]),
    (["octave-instruments-page1"], [("Piccolo", ["0"], False), ("Guitar", ["0"], False), ("Double bass", ["0"], False)],
     ["C6"], []),
    (["horn-and-timpani-page1"], [("Horn in F", ["0"], False), ("Timpani", ["0"], False), ("Cello", ["-2"], False)], ["G4"],
     [shown_as_printed("the Horn in F part")]),
    (["unnamed-staff-own-key-page1"], [("", ["1"], False), ("", ["-2"], False)], ["D5"],
     [shown_as_printed("the part on staff 1")]),
    (["timpani-with-a-tuning-page1"], [("Timpani in A", ["-2"], False), ("Cello", ["-2"], False)], ["A2"],
     [shown_as_printed("the Timpani in A part")]),
    (["concert-horn-page1"], [("Horn in F", ["-2"], False), ("Cello", ["-2"], False)], ["G4"], []),
    (["piano-staves-differ-page1"], [("Piano", ["-2"], False)], ["B4"],
     [shown_as_printed("the Piano part"), "The staves of the Piano part print different key signatures. My reading draws them all with the top staff's key "
      "signature, and their notes keep their printed pitches."]),
    (["key-before-the-turn-page1", "key-after-the-turn-page2"],
     [("Clarinet in Bb", ["0", "-1", None], False), ("Cello", ["-2", None, None], False)], ["D5", "E5", "F5", "G5"],
     [CLARINET_SHOWN_AS_PRINTED]),
    (["transposing-names-alone-page1"],
     [("Horn", ["0"], False), ("Alto Saxophone", ["-2"], False), ("Cor anglais", ["-2"], False), ("Cello", ["-2"], False)], ["G4"],
     [shown_as_printed("the Horn part, the Alto Saxophone part and the Cor anglais part")]),
], ids=["own-key-and-its-change", "change-not-stated", "named-only", "old-sounds", "each-page-its-own", "octave-instruments",
        "horn-by-name-timpani-not", "unnamed", "timpani-with-a-tuning", "concert-pitch", "staves-of-one-part-differ",
        "key-stated-after-a-bar-split-by-the-turn", "named-alone-without-in"])
def test_every_staff_is_written_as_printed_in_the_key_signature_its_page_states_and_named_once_when_it_may_sound_elsewhere(
        names, parts, pitches, said):
    built = from_notes.hand_in(rules(*names))
    assert keys_of_parts(built.score) == parts and built.notes == said and built.doubts == []
    assert [pitch for bar, staff, pitch in events_of(built.score) if staff == 1] == pitches


def test_a_staff_key_line_for_a_staff_the_page_does_not_have_is_refused_by_the_rules_and_the_builder():
    page = "N1 page=1 div=1 ts=4/4 ks=2f\ni: 1=Flute\nt: 7 ks=2s\nm1 len=4\n1.1: 4 D5"
    said = ("Line 3: this staff key line is for staff 7, and the highest staff with a voice line or a name on this page "
            "is 1")
    assert note_rules.problems(page) == [said]
    with pytest.raises(notes.NotesError, match=f"Page 1: {said}"):
        from_notes.hand_in([page])


def test_a_correction_of_a_part_shown_as_printed_takes_the_printed_pitches(scan_of_three_pages):
    code = text_of(hand_in(rules("clarinet-named-only-page1"), careful_id())).split()[1]
    bar = correct.bars_from_musicxml(app.store.get(f"scores/{code}"), 1, part="Clarinet in Bb")
    assert "D5" in bar
    corrected = asyncio.run(app.mcp.call_tool("correct_bars", {"score_id": code, "part": "Clarinet in Bb",
                                                               "replacement_bars": bar.replace("D5", "E5")}))
    assert not corrected.is_error, text_of(corrected)
    score = app.store.get(f"scores/{corrected.structured_content['score_id']}")
    assert [pitch for number, staff, pitch in events_of(score) if staff == 1] == ["E5"]
    assert [part[2] for part in keys_of_parts(score)] == [False, False]
    listed = {tool.name: tool.description for tool in asyncio.run(app.mcp.list_tools())}
    assert "a transposing part, such as a clarinet in Bb, keeps its printed pitches in a careful reading" in listed["correct_bars"]


def test_a_correction_under_an_octave_clef_is_told_to_count_the_clef_in_where_its_bars_are_handed_out(scan_of_three_pages):
    code = text_of(hand_in(rules("octave-instruments-page1"), careful_id())).split()[1]

    def corrected(bars):
        return asyncio.run(app.mcp.call_tool("correct_bars", {"score_id": code, "part": "Guitar", "replacement_bars": bars}))

    refused = text_of(corrected("N1 div=1 ts=4/4 ks=0\nm1 len=4\n1.1: 3 D4"))
    handed_out = refused[refused.index(app.OCTAVES_COUNTED_IN):]
    assert "4 C3" in handed_out and "a note printed as C4 under a clef with an 8 below it is C3 here" in handed_out
    listed = {tool.name: tool.description for tool in asyncio.run(app.mcp.list_tools())}
    assert app.OCTAVES_COUNTED_IN in listed["correct_bars"]
    done = corrected(re.search(r"N1 .*", handed_out, re.S)[0].replace("4 C3", "4 D3"))
    assert [pitch for _, staff, pitch in events_of(app.store.get(f"scores/{code_of(done)}")) if staff == 2] == ["D3"]


def test_a_page_may_name_only_the_staves_it_prints_names_for():
    built = from_notes.hand_in(rules("one-name-of-three-page1"))
    assert [name for name, *_ in keys_of_parts(built.score)] == ["Flute", "", ""]


def test_a_short_first_bar_is_a_pickup_on_the_lowest_page_and_completes_the_bar_before_on_a_later_page():
    built = from_notes.hand_in(rules("pickup-page2", "completes-the-turn-page3"))
    bars = ScoreIndex(load_toolkit(built.score).getMEI()).measures
    assert [(measure.number, measure.length) for measure in bars] == [(0, 1), (1, 4), (2, 4), (3, 4)] and bars[0].is_pickup
    assert built.doubts == [] and built.bars == {2: [0, 1, 2], 3: [2, 3]}


@pytest.mark.parametrize("pages,numbered", [
    (["mazurka-ends-page1", "mazurka-opens-page2"], [(1, 3), (2, 1), (3, 3), (4, 3)]),
    (["mazurka-ends-page1", "pickup-same-signatures-page2"], [(1, 3), (2, 1), (3, 3)]),
    (["mazurka-ends-page1", "pickup-new-time-page2"], [(1, 3), (2, 1), (3, 2)]),
    (["pickup-page2", "does-not-complete-page3"], [(0, 1), (1, 4), (2, 2), (3, 1), (4, 4)]),
], ids=["new-piece-in-a-new-key", "same-signatures", "new-time", "the-bar-before-short-by-another-amount"])
def test_a_later_page_that_opens_with_a_pickup_is_stored_at_once_unshaded_and_counted_on(scan_of_three_pages, pages, numbered):
    said = text_of(hand_in(rules(*pages), careful_id()))
    assert "not stored yet" not in said and "shaded" not in said
    code = said.split()[1]
    bars = ScoreIndex(load_toolkit(app.store.get(f"scores/{code}")).getMEI()).measures
    assert [(bar.number, bar.length) for bar in bars] == numbered
    assert json.loads(app.store.get(app.doubted_key(code))) == []


def test_a_hand_in_without_its_title_page_names_the_pages_it_holds(scan_of_three_pages):
    result = text_of(hand_in(rules("pickup-page2", "completes-the-turn-page3")))
    assert "measures 0 to 3." in result and "It holds pages 2 and 3 of the PDF's 3 pages; a page left out is taken to have no music." in result


def test_a_correction_keeps_the_careful_readings_doubt_shading(scan_of_three_pages):
    code = text_of(hand_in(rules("octave-apart-page2", "octave-apart-page3"))).split()[1]
    bar_1 = correct.bars_from_musicxml(app.store.get(f"scores/{code}"), 1)
    corrected = asyncio.run(app.mcp.call_tool("correct_bars", {"score_id": code, "replacement_bars": bar_1.replace("4 E4", "4 F4")}))
    assert not corrected.is_error, text_of(corrected)
    assert asyncio.run(app.shaded_bars(corrected.structured_content["score_id"])) == [3, 4]


def test_a_doubted_bar_is_no_longer_shaded_once_it_is_corrected_and_the_bars_handed_in_unchanged_with_it_stay_shaded(scan_of_three_pages):
    code = text_of(hand_in(rules("octave-apart-page2", "octave-apart-page3"))).split()[1]

    def after_a_note_is_changed(code, *numbers):
        bars = [correct.bars_from_musicxml(app.store.get(f"scores/{code}"), number) for number in numbers]
        bars[0] = re.sub(r"[A-G]5", lambda note: "C5" if note[0] != "C5" else "D5", bars[0], count=1)
        text = "\n".join([bars[0], *(bar.split("\n", 1)[1] for bar in bars[1:])])
        corrected = asyncio.run(app.mcp.call_tool("correct_bars", {"score_id": code, "replacement_bars": text}))
        assert corrected.structured_content["changed_bars"] == [numbers[0]], text_of(corrected)
        return corrected.structured_content["score_id"]

    def shaded_on_the_page(code):
        drawn = asyncio.run(app.mcp.call_tool("render_analysis", {"score_id": code, "annotations": {"annotations": []}, "view": "clean"}))
        return drawn.structured_content["shaded_bars"]

    assert shaded_on_the_page(code) == [3, 4]
    once = after_a_note_is_changed(code, 3, 4)
    assert shaded_on_the_page(once) == [4]
    twice = after_a_note_is_changed(once, 4)
    assert shaded_on_the_page(twice) == [] and app.store.get(app.doubted_key(twice)) == b"[]"


@pytest.mark.parametrize("pages,corrected_bar", [
    (["mazurka-ends-page1", "pickup-same-signatures-page2"], 3),
    (["pickup-page2", "does-not-complete-page3"], 4),
], ids=["a-pickup-inside-the-piece", "a-pickup-at-its-start"])
def test_a_correction_shades_no_bar_the_careful_reading_left_unshaded(scan_of_three_pages, pages, corrected_bar):
    code = text_of(hand_in(rules(*pages), careful_id())).split()[1]
    assert asyncio.run(app.shaded_bars(code)) == []
    bar = correct.bars_from_musicxml(app.store.get(f"scores/{code}"), corrected_bar)
    changed = re.sub(r"([A-G])(\d)", lambda note: f"{'D' if note[1] == 'C' else 'C'}{note[2]}", bar, count=1)
    corrected = asyncio.run(app.mcp.call_tool("correct_bars", {"score_id": code, "replacement_bars": changed}))
    assert not corrected.is_error, text_of(corrected)
    assert corrected.structured_content["changed_bars"] == [corrected_bar]
    assert asyncio.run(app.shaded_bars(corrected.structured_content["score_id"])) == []


def test_a_careful_reading_with_several_parts_says_how_to_correct_it(scan_of_three_pages):
    result = text_of(hand_in(rules("three-staves-page1")))
    assert "It has 3 parts, so a correction with correct_bars names the part it is for (part=)" in result


def test_first_and_second_endings_become_brackets_over_their_bars():
    page = ("N1 page=1 div=1 ts=4/4 ks=0\nm1 len=4 rep=start\n1.1: 4 C5\nm2 len=4 ending=1\n1.1: 4 D5\nm3 len=4 ending=1 rep=end\n"
            "1.1: 4 E5\nm4 len=4 ending=2\n1.1: 4 F5")
    bars = ET.fromstring(from_notes.score_from_pages([page])).find("part").findall("measure")
    found = [(bar.get("number"), line.get("location"), line.findtext("repeat") is not None or line.find("repeat") is not None,
              [(ending.get("number"), ending.get("type")) for ending in line.findall("ending")]) for bar in bars for line in bar.findall("barline")]
    assert found == [("1", "left", True, []), ("2", "left", False, [("1", "start")]), ("3", "right", True, [("1", "stop")]),
                     ("4", "left", False, [("2", "start")]), ("4", "right", False, [("2", "stop")])]


def test_an_ending_for_the_first_two_times_is_one_bracket_marked_1_2_and_is_played_twice():
    page = ("N1 page=1 div=1 ts=4/4 ks=0\nm1 len=4 rep=start\n1.1: 4 C5\nm2 len=4 ending=1,2 rep=end\n1.1: 4 D5\n"
            "m3 len=4 ending=3\n1.1: 4 E5")
    score = from_notes.hand_in([page]).score
    endings = [(ending.get("number"), ending.get("type"), ending.text) for ending in ET.fromstring(score).iter("ending")]
    assert endings == [("1, 2", "start", "1.2."), ("1, 2", "stop", "1.2."), ("3", "start", "3."), ("3", "stop", "3.")]
    assert [measure.name for measure in marked_index(score).played] == ["1", "2", "1", "2", "1", "3"]


def test_a_careful_reading_that_cannot_be_handed_in_leaves_the_chat_the_quick_reading_to_analyse(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    app.store.put("scores/QUICK1", QUICK_READING.read_bytes())
    app.store.put(app.reading_key("PDF1"), json.dumps({"pages": 2, "digest": "D1", "again": "read_pdf"}).encode())
    app.store.put(app.card_of("D1"), json.dumps({"score_id": "QUICK1"}).encode())
    asyncio.run(app.keep_fact("PDF1", "quick"))
    unread = hand_in([f"NOT READ page={page}: the helper stopped" for page in (1, 2)], "PDF1")
    refused = hand_in([BAR + "1.1: 12 C4"], "PDF1")
    app.store.put(app.reading_key("PDF2"), json.dumps({"pages": 1, "digest": "D2", "again": "read_pdf"}).encode())
    unread_without_a_quick_reading = hand_in(["NOT READ page=1: the helper stopped"], "PDF2")
    for result, when in ((unread, app.NO_CAREFUL_READING), (refused, app.REFUSED_AGAIN)):
        assert result.is_error and text_of(result).endswith(app.FALLING_BACK.format(when=when, kept=app.QUICK_STAYS.format(score_id="QUICK1")))
    assert "score_id QUICK1 is ready for draft_analysis" in text_of(unread)
    assert text_of(unread_without_a_quick_reading).endswith(app.FALLING_BACK.format(when=app.NO_CAREFUL_READING, kept=app.QUICK_FOLLOWS.format(again="read_pdf")))


def test_the_bench_pages_still_build():
    pages = sorted(BENCH.glob("*/*/page*.n1"))
    if not pages:
        pytest.skip("the trial's pages are not on this computer")
    assert len(pages) == 8
    for page in pages:
        from_notes.score_from_pages([paged_file(page)])


def test_a_whole_piece_over_a_limit_is_not_offered_a_corrected_hand_in(scan_of_three_pages):
    pages = [f"N1 page={page} div=1 ts=1/4 ks=0\n" + "\n".join(f"m{bar} len=1\n1.1: 1 C4" for bar in range(1, 601)) for page in (1, 2)]
    refused = hand_in(pages)
    assert refused.is_error and text_of(refused) == ("The careful reading cannot be built: The pages have 1200 bars together; "
                                                     "at most 1000 can be built" + app.FALLING_BACK.format(when=app.NO_CAREFUL_READING, kept=app.QUICK_AS_IT_IS))
    one_page = hand_in([BAR + "1.1: 12 C4"])
    assert text_of(one_page).startswith("A page does not fit; a corrected hand-in takes every page again: Page 1: Bar 1,")


def test_every_doubt_of_a_page_reaches_the_user_and_only_a_doubt_sent_back_is_said_to_have_been_read_again(scan_of_three_pages):
    reading = careful_id()
    first = text_of(hand_in(rules("octave-apart-page2", "octave-apart-page3"), reading))
    assert "not stored yet" in first and "without one printed" not in first
    second = text_of(hand_in(rules("octave-apart-page2", "octave-apart-and-assumed-meter-page3"), reading))
    assert ("staff 1 sounds about an octave away from page 2, and a second reading did not change that. Its bars (3 to 4)"
            in second)
    assert "its time signature does not follow from page 2, and I could not check it again. Its bars (3 to 4)" in second


def test_both_doubts_of_one_page_are_said_when_the_page_was_not_sent_back(scan_of_three_pages):
    said = text_of(hand_in(rules("octave-apart-page2", "octave-apart-and-assumed-meter-page3")))
    assert said.count("and I could not check it again. Its bars (3 to 4)") == 2


def test_a_hand_in_at_the_daily_limit_is_refused_before_it_is_built_or_sent_back(scan_of_three_pages):
    reading = careful_id()
    usage = app.store.folder / f"usage/{app.today()}.json"
    usage.parent.mkdir(parents=True, exist_ok=True)
    usage.write_text(json.dumps({"draft": app.DAILY_LIMITS["draft"]}))
    refused = hand_in(rules("octave-apart-page2", "octave-apart-page3"), reading)
    assert refused.is_error and text_of(refused) == app.with_reset(app.LIMIT_MESSAGE)
    assert "sent_back" not in json.loads(app.store.get(app.careful_key(reading)))


def test_two_short_bars_inside_a_page_without_a_repeat_sign_stay_two_bars():
    page = "N1 page=1 div=1 ts=4/4 ks=0\nm1 len=4\n1.1: clef=G 4 C5\nm2 len=3\n1.1: 3 D5\nm3 len=1\n1.1: 1 E5\nm4 len=4\n1.1: 4 F5"
    measures = ScoreIndex(load_toolkit(from_notes.hand_in([page]).score).getMEI()).measures
    assert [(measure.name, measure.length) for measure in measures] == [("1", 4), ("2", 3), ("3", 1), ("4", 4)]


def test_a_bar_that_runs_over_the_end_of_a_line_is_one_bar_when_both_parts_have_its_number():
    page = ("N1 page=1 div=1 ts=4/4 ks=0\nm0 len=1\n1.1: clef=G 1 C5\n1.1w: And\nm1 len=4\n1.1: 4 D5\n1.1w: sin-\nm2 len=3\nc: C@0\n"
            "1.1: 3 E5~\n1.1w: ners\nm2 len=1\nc: F@0\n1.1: 1 E5\n1.1w: ~plunged\nm3 len=4\n1.1: 4 F5\n1.1w: be-")
    built = from_notes.hand_in([page])
    measures = ScoreIndex(load_toolkit(built.score).getMEI()).measures
    assert [(measure.name, measure.length) for measure in measures] == [("0", 1), ("1", 4), ("2", 4), ("3", 4)]
    assert syllables_under_notes(built.score)[2:4] == [("E", ["start"], "ners"), ("E", ["stop"], "plunged")]
    assert chord_symbols_of(built.score) == [("2", 0, "C"), ("2", 3, "F")]
    assert built.written == {1: [0, 1, 2, 2, 3]}


OPENING = "N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 16 A4~\n1.1w: ah\n"


@pytest.mark.parametrize("pages, sung", [
    ([OPENING + "m2 len=12\n1.1: 8 A4 8va( 4 C5~\n1.1w: ~oh la\nm2 len=4\n1.1: 4 C5 )8va\n1.1w: ~ti"],
     [("A", "ah"), ("A", "oh"), ("C", "la"), ("C", "ti")]),
    ([OPENING + "m2 len=12\n1.1: 8 A4 8va( 4 C5~ )8va\n1.1w: la",
      "N1 page=2 div=4 ts=4/4? ks=0\nm1 len=4\n1.1: 8va( 4 C5 )8va\n1.1w: ti"],
     [("A", "ah"), ("A", None), ("C", "la"), ("C", "ti")]),
    ([OPENING, "N1 page=2 div=4 ts=4/4? ks=0\nm1 len=16\n1.1: 8va( 8 A4 )8va E5\n1.1w: oh re"],
     [("A", "ah"), ("A", "oh"), ("E", "re")]),
], ids=["split-by-the-end-of-a-line", "split-by-the-page-turn", "tied-over-the-page-turn"])
def test_words_under_an_octave_line_stay_on_their_notes_where_bars_meet(pages, sung):
    assert [(step, word) for step, _, word in syllables_under_notes(from_notes.hand_in(pages).score)] == sung


def test_pages_are_joined_in_page_order_whatever_order_they_are_handed_in():
    built = from_notes.hand_in(rules("completes-the-turn-page3", "pickup-page2"))
    bars = ScoreIndex(load_toolkit(built.score).getMEI()).measures
    assert [(measure.number, measure.length) for measure in bars] == [(0, 1), (1, 4), (2, 4), (3, 4)]
    assert built.doubts == [] and built.bars == {2: [0, 1, 2], 3: [2, 3]}


def test_a_misprinted_beat_keeps_its_printed_values_with_the_last_note_made_up_and_is_no_tuplet():
    score = from_notes.hand_in(rules("misprinted-beat-page1")).score
    durations = [int(note.findtext("duration")) for note in ET.fromstring(score).iter("note")]
    assert durations == [4, 4, 4, 4, 4, 4, 2, 6, 32]
    assert not list(ET.fromstring(score).iter("time-modification"))


def test_notes_under_an_optional_octave_line_are_written_where_they_are_printed():
    score = from_notes.hand_in(rules("octave-line-ad-lib-page2")).score
    assert [pitch for _, _, pitch in events_of(score)] == ["C5", "D5", "E5", "F5", "G5"]
    assert not list(ET.fromstring(score).iter("octave-shift"))


def test_a_trill_on_a_pages_marks_line_is_drawn_on_its_note():
    page = (DATA / "careful/picture/28nov-medium.n1").read_text().replace("\nm10 len=144\n", "\nm10 len=144\nx: tr@0:E5\n")
    bar = marked_index(from_notes.score_from_pages([page])).bar("10")
    assert [(mark.offset, mark.value, mark.pitch) for mark in bar.marks if mark.kind == "ornament"] == [(0, "tr", "E5")]


def test_trills_and_pauses_are_written_on_their_notes_and_rests_in_every_part():
    page = ("N1 page=1 div=4 ts=4/4 ks=2s\ni: 1=Violin 2=Piano right hand 3=Piano left hand\n"
            "m1 len=16\n1.1: clef=G 8 (D5 8va( E5tr) )8va\n2.1: clef=G 12 F#4+A4tr 2 gG4 E4 F#4\n3.1: clef=F 16 D3\n"
            "m2 len=16\n1.1: 8 D5.>fm rfm\n2.1: 16 D4+F#4fm\n3.1: 16 D3fm\nm3 len=16\n1.1: 16 rfm\n2.1: 16 r\n3.1: 16 r")
    score = from_notes.hand_in([page]).score
    marked = [(part.get("id"), measure.get("number"), note.findtext("pitch/step") or "rest", sign.tag) for part in ET.fromstring(score).iter("part")
              for measure in part for note in measure.findall("note") for sign in note.iter() if sign.tag in ("trill-mark", "fermata")]
    assert marked == [("P1", "1", "E", "trill-mark"), ("P1", "2", "D", "fermata"), ("P1", "2", "rest", "fermata"), ("P1", "3", "rest", "fermata"),
                      ("P2", "1", "F", "trill-mark"), ("P2", "2", "D", "fermata"), ("P2", "2", "D", "fermata")]
    drawn = ET.fromstring(load_toolkit(score).getMEI())
    assert [len(list(drawn.iter("{http://www.music-encoding.org/ns/mei}" + sign))) for sign in ("trill", "fermata")] == [2, 5]


def test_pause_signs_of_two_voices_on_one_staff_stand_above_and_below_it():
    score = from_notes.hand_in(["N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 16 E5fm\n1.2: 16 C4fm"]).score
    drawn = ET.fromstring(load_toolkit(score).getMEI()).iter("{http://www.music-encoding.org/ns/mei}fermata")
    assert sorted(sign.get("place") for sign in drawn) == ["above", "below"]


def one_bar_page(number, pitch="C4"):
    return f"N1 page={number} div=1 ts=4/4 ks=0\nm{number} len=4\n1.1: 4 {pitch}"


@pytest.fixture
def reading_in_groups(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", {"claude"})
    monkeypatch.setattr(app, "platform", lambda ctx: "claude")
    monkeypatch.setattr(app, "counter_lock", asyncio.Lock())

    def start(pages):
        app.store.put("scores/QUICK1", QUICK_READING.read_bytes())
        app.store.put(app.reading_key("QUICK1"), json.dumps({"pages": pages}).encode())
        steps = text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": "QUICK1"})))
        return re.search(r"own score_id \((\w+)\)", steps)[1], steps

    return start


def code_of(result):
    return re.search(r"score_id: (\w+)", text_of(result))[1]


def drafts_counted():
    return sum(json.loads(path.read_text()).get("draft", 0) for path in app.store.folder.glob("usage/*.json"))


def test_groups_handed_in_one_after_the_other_build_the_score_all_pages_at_once_build(reading_in_groups):
    pages = [
        "N1 page=1 div=4 ts=3/4 ks=2f\nm1 len=12\n1.1: clef=G 12 Bb4\n2.1: clef=F 12 Bb2\nm2 len=4\n1.1: 4 D5~\n2.1: 4 Bb2",
        "N1 page=2 div=4 ts=3/4? ks=2f\nm3 len=8\n1.1: 4 D5 4 C5\n2.1: 8 F2\nm4 len=12\n1.1: 12 Bb4~\n2.1: 12 Bb2",
        "N1 page=3 div=8 ts=3/4? ks=2f\nm5 len=24\n1.1: 24 Bb4\n2.1: 24 Bb2",
        "N1 page=4 div=4 ts=2/4 ks=2f\nm6 len=8\n1.1: 8 Bb4\n2.1: 8 Bb2",
        "N1 page=5 div=4 ts=2/4? ks=2f\nm7 len=8\n1.1: 8 A4\n2.1: 8 F2",
        "N1 page=6 div=4 ts=2/4? ks=2f\nm8 len=4\n1.1: 4 Bb4~\n2.1: 4 Bb2",
        "N1 page=7 div=4 ts=2/4? ks=2f\nm9 len=4\n1.1: 4 Bb4\n2.1: 4 F2\nm10 len=8\n1.1: 8 A4\n2.1: 8 F2",
        "N1 page=8 div=4 ts=2/4? ks=2f\nm10 len=8\n1.1: 8 Bb4\n2.1: 8 Bb2",
    ]
    reading, _ = reading_in_groups(8)
    hand_in(pages[:6], reading)
    last = hand_in(pages[6:], reading)
    assert "The careful reading is stored: measures 1 to 9." in text_of(last) and "not handed in yet" not in text_of(last)
    assert app.store.get(f"scores/{code_of(last)}") == from_notes.score_from_pages(pages)


def test_a_first_group_is_a_score_that_says_everywhere_that_it_is_only_part_of_the_piece(reading_in_groups):
    reading, steps = reading_in_groups(17)
    assert "6 pages at a time: first pages 1 to 6" in steps and "{" not in steps
    assert "should take about 45 to 75 minutes. I read 6 pages at a time and tell you after each group which pages are done." in steps
    first = hand_in([one_bar_page(number) for number in range(1, 7)], reading)
    said = text_of(first)
    assert "It is not the whole piece: pages 7 to 17 are not handed in yet." in said
    assert "I have read pages 1 to 6 of your score's 17 pages so far. Pages 7 to 17 are not read yet, so the piece is not complete." in said
    assert "Next: pages 7 to 12, a helper for each" in said and f"score_id {reading}" in said
    warning = ('Warning for the user: "This is only part of your score: it holds pages 1 to 6 of 17 pages. Pages 7 to 17 are '
               'not in it."')
    marks = {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "C"}]}
    corrected = asyncio.run(app.mcp.call_tool("correct_bars", {
        "score_id": code_of(first), "replacement_bars": "N1 div=1 ts=4/4 ks=0\nm2 len=4\n1.1: 4 D4"}))
    for code in (code_of(first), code_of(corrected)):
        assert text_of(asyncio.run(app.mcp.call_tool("draft_analysis", {"score_id": code}))).startswith(warning)
        drawn = asyncio.run(app.mcp.call_tool("render_analysis", {"score_id": code, "annotations": marks}))
        assert text_of(drawn).startswith(warning)
        assert drawn.structured_content["caption"] == "Analysis of the whole score, only pages 1 to 6 of 17 pages"
    hand_in([one_bar_page(number) for number in range(7, 13)], reading)
    whole = hand_in([one_bar_page(number) for number in range(13, 18)], reading)
    assert "measures 1 to 17." in text_of(whole)
    assert text_of(asyncio.run(app.mcp.call_tool("draft_analysis", {"score_id": code_of(whole)}))).startswith("score_id: ")


def test_groups_out_of_order_are_put_in_page_order_and_the_missing_pages_are_named_until_they_come(reading_in_groups):
    reading, _ = reading_in_groups(14)
    hand_in([one_bar_page(number) for number in range(1, 7)], reading)
    early = hand_in([one_bar_page(13), one_bar_page(14, "D4")], reading)
    assert "from pages 1 to 6, 13 and 14 of the PDF's 14 pages" in text_of(early)
    assert "Next: pages 7 to 12," in text_of(early)
    assert "Pages 7 to 12 are not in it. Bar numbers after a missing page may be too low." in app.store.get(app.partial_key(code_of(early))).decode()
    whole = hand_in([one_bar_page(number) for number in range(7, 13)], reading)
    assert app.store.get(f"scores/{code_of(whole)}") == from_notes.score_from_pages(
        [one_bar_page(number, "D4" if number == 14 else "C4") for number in range(1, 15)])


def test_a_group_sent_back_takes_only_the_doubted_page_again_and_counts_the_reading_once(reading_in_groups):
    reading, _ = reading_in_groups(8)
    hand_in([one_bar_page(number) for number in range(1, 7)], reading)
    sent_back = text_of(hand_in([one_bar_page(7, "C6"), one_bar_page(8, "C6")], reading))
    assert sent_back.startswith("These pages are kept but not in the score yet") and "- Page 7 has" not in sent_back
    assert "page 7 has it around C6" in sent_back and "only these pages are then handed in again" in sent_back
    whole = hand_in([one_bar_page(7), one_bar_page(8)], reading)
    assert "measures 1 to 8." in text_of(whole) and asyncio.run(app.shaded_bars(code_of(whole))) == []
    assert drafts_counted() == 1


def test_a_group_that_cannot_be_built_leaves_the_part_read_before(reading_in_groups):
    reading, _ = reading_in_groups(8)
    first = code_of(hand_in([one_bar_page(number) for number in range(1, 7)], reading))
    refused = hand_in([one_bar_page(7), "N1 page=8 div=1 ts=4/4 ks=0\nm8 len=4\n1.1: 3 C4"], reading)
    assert refused.is_error and text_of(refused).startswith("A page does not fit; a corrected hand-in takes every page of this group again: Page 8")
    assert f"the part read before stays, score_id {first}" in text_of(refused) and "quick reading" not in text_of(refused)
    assert "measures 1 to 8." in text_of(hand_in([one_bar_page(7), one_bar_page(8)], reading))


def test_pages_without_music_and_stopped_helpers_are_accounted_for_group_by_group(reading_in_groups):
    reading, _ = reading_in_groups(9)
    nothing = text_of(hand_in(["NO MUSIC page=2"], reading))
    assert "there is no score_id yet" in nothing and "Next: pages 1 and 3 to 7," in nothing
    app.store.put(app.checked_key(reading, 8), one_bar_page(8).encode())
    part = text_of(hand_in(["NO MUSIC page=1", *map(one_bar_page, (3, 4, 5)), "NOT READ page=6: the helper stopped"], reading))
    assert "Pages 7 to 9 are not read yet" in part
    assert "could not make out the notes on page 6" in part
    whole = text_of(hand_in([one_bar_page(7), "NOT READ page=8: the helper stopped", one_bar_page(9)], reading))
    assert "The careful reading is stored: measures 1 to 6." in whole
    assert "The reading of page 8 stopped before it was finished" in whole and "handing it in with the others" not in whole


def test_a_pdf_over_the_page_limit_ends_at_its_twentieth_page_with_music(reading_in_groups):
    reading, steps = reading_in_groups(26)
    assert "takes the first 20 pages that have music." in steps and "one more for the next page" not in steps
    for start in (1, 7, 13):
        said = text_of(hand_in([one_bar_page(number) for number in range(start, start + 6)], reading))
    assert "Next: pages 19 and 20," in said
    whole = text_of(hand_in([one_bar_page(19), one_bar_page(20)], reading))
    assert "measures 1 to 20." in whole and "so pages 21 to 26 of the PDF are not in it." in whole


def test_six_pages_are_one_group_and_keep_the_steps_and_answers_they_had(reading_in_groups):
    reading, steps = reading_in_groups(6)
    assert "all at the same time where possible. Each helper runs on" in steps and "group" not in steps
    part = text_of(hand_in([one_bar_page(number) for number in range(1, 5)], reading))
    assert "The careful reading is stored: measures 1 to 4. It holds pages 1 to 4 of the PDF's 6 pages; a page left out is taken to have no music." in part
    assert "measures 1 to 2." in text_of(hand_in([one_bar_page(5), one_bar_page(6)], reading))
    assert app.store.get(app.handed_key(reading)) is None


def pages_of(numbers, pitch="C4"):
    return [one_bar_page(number, pitch) for number in numbers]


def reading_record(reading):
    return json.loads(app.store.get(app.handed_key(reading)))


def all_at_once(reading, *groups):
    async def calls():
        return await asyncio.gather(*(app.mcp.call_tool("use_careful_reading", {"score_id": reading, "pages": group}) for group in groups))

    return asyncio.run(calls())


def drafted(code):
    return text_of(asyncio.run(app.mcp.call_tool("draft_analysis", {"score_id": code})))


def caption_of(code):
    marks = {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "C"}]}
    return asyncio.run(app.mcp.call_tool("render_analysis", {"score_id": code, "annotations": marks})).structured_content["caption"]


def test_a_finished_reading_with_a_page_nobody_could_read_never_passes_for_the_whole_score(reading_in_groups):
    reading, _ = reading_in_groups(8)
    hand_in(pages_of(range(1, 7)), reading)
    code = code_of(hand_in(["NOT READ page=7: illegible", one_bar_page(8)], reading))
    assert drafted(code).startswith(
        'Warning for the user: "This is only part of your score: it holds pages 1 to 6 and 8 of 8 pages. The notes on page 7 could '
        'not be made out, so it is not in it. Bar numbers after a missing page may be too low."\n')
    assert caption_of(code) == "Analysis of the whole score, only pages 1 to 6 and 8 of 8 pages"


def test_a_reading_cut_at_twenty_pages_says_so_with_every_analysis(reading_in_groups):
    reading, _ = reading_in_groups(26)
    for start in (1, 7, 13):
        hand_in(pages_of(range(start, start + 6)), reading)
    code = code_of(hand_in(pages_of((19, 20)), reading))
    assert drafted(code).startswith(
        'Warning for the user: "This is only part of your score: it holds pages 1 to 20 of 26 pages. A careful reading takes at '
        'most 20 pages with music, so pages 21 to 26 are not in it."\n')


@pytest.mark.parametrize("platform", ["claude", "other"])
def test_a_small_reading_with_an_unread_page_warns_with_every_analysis_too(reading_in_groups, monkeypatch, platform):
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", {platform})
    monkeypatch.setattr(app, "platform", lambda ctx: platform)
    reading, _ = reading_in_groups(3)
    code = code_of(hand_in([one_bar_page(1), "NOT READ page=2: too blurred", one_bar_page(3)], reading))
    assert "it holds pages 1 and 3 of 3 pages. The notes on page 2 could not be made out" in drafted(code).splitlines()[0]
    assert drafted(code_of(hand_in(pages_of((1, 2, 3)), reading))).startswith("score_id: ")


def test_a_pdf_reopened_after_an_incomplete_reading_says_what_that_reading_lacks(tmp_path, monkeypatch):
    import pikepdf
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    pdf = pikepdf.new()
    for _ in range(3):
        pdf.add_blank_page()
    out = io.BytesIO()
    pdf.save(out)

    def opened():
        return asyncio.run(app.read_pdf_data(out.getvalue(), "other", None, "read_pdf"))

    chosen = re.search(r"with the reading id (\w+)\.", text_of(opened()))[1]
    steps = text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": chosen})))
    reading = re.search(r"own score_id \((\w+)\)", steps)[1]
    hand_in([one_bar_page(1), "NOT READ page=2: too blurred", one_bar_page(3)], reading)
    again = opened()
    assert "has been read carefully already" in text_of(again) and "The notes on page 2 could not be made out" in text_of(again)
    assert again.structured_content["status"] == "Your score has already been read carefully, only pages 1 and 3 of 3 pages."


@pytest.mark.parametrize("first, groups", [
    ((), (range(1, 7), range(7, 9))), ((), (range(7, 9), range(1, 7))), (range(1, 7), ((7,), (8,))),
    ((), ((1, 2), (3, 4), (5, 6), (7, 8))), ((), (range(1, 9), range(1, 9), range(1, 9)))])
def test_simultaneous_hand_ins_end_in_the_one_complete_score_charged_once(reading_in_groups, first, groups):
    reading, _ = reading_in_groups(8)
    if first:
        hand_in(pages_of(first), reading)
    answers = all_at_once(reading, *map(pages_of, groups))
    whole = [answer for answer in answers if "The careful reading is stored: measures 1 to 8." in text_of(answer)]
    assert whole and len({text_of(answer) for answer in whole}) == 1
    assert app.store.get(f"scores/{code_of(whole[0])}") == from_notes.score_from_pages(pages_of(range(1, 9)))
    assert text_of(hand_in(pages_of(groups[0]), reading)) == text_of(whole[0])
    assert drafts_counted() == 1


def test_an_answer_built_while_another_group_arrives_is_built_again_with_it(reading_in_groups, monkeypatch):
    reading, _ = reading_in_groups(8)
    build, arrived = from_notes.hand_in, []

    def slow_build(pages):
        built = build(pages)
        if len(pages) == 7 and not arrived:
            arrived.append(True)
            record = careful_pages.Record.load(app.store.get(app.handed_key(reading)))
            app.store.put(app.handed_key(reading), record.with_answers([careful_pages.parsed(page) for page in pages_of((8,))], {}).dump())
        return built

    monkeypatch.setattr(app.jobs, "hand_in", slow_build)
    hand_in(pages_of(range(1, 7)), reading)
    assert "measures 1 to 8." in text_of(hand_in(pages_of((7,)), reading)) and arrived


def test_a_page_with_notes_keeps_them_when_another_answer_says_it_has_no_music_and_the_user_is_told(reading_in_groups):
    reading, _ = reading_in_groups(8)
    hand_in(pages_of(range(1, 7)), reading)
    whole = text_of(hand_in(["NO MUSIC page=2", *pages_of((7, 8))], reading))
    assert "measures 1 to 8." in whole
    assert ('Note for the user: "One reading of page 2 found notes there and another found no music. I kept the notes, so check '
            'that page against your copy."') in whole


def test_only_a_second_list_for_a_page_counts_as_its_second_reading(reading_in_groups):
    reading, _ = reading_in_groups(9)
    hand_in(pages_of(range(1, 7)), reading)
    sent_back = text_of(hand_in(pages_of((7, 8), "C6"), reading))
    assert "page 7 has it around C6" in sent_back and "READ AGAIN page=N" in sent_back
    assert text_of(hand_in(pages_of((7, 8), "C6"), reading)) == sent_back
    still = text_of(hand_in([one_bar_page(9, "C6")], reading))
    assert "page 7 has it around C6" in still and "a second reading" not in still and drafts_counted() == 1
    whole = text_of(hand_in([f"READ AGAIN page=7\n{one_bar_page(7, 'C6')}"], reading))
    assert "measures 1 to 9." in whole and "a second reading did not change that. Its bar 7 is shaded" in whole


def test_a_page_sent_back_that_cannot_be_read_again_stays_as_first_read_and_says_so(reading_in_groups):
    reading, _ = reading_in_groups(8)
    hand_in(pages_of(range(1, 7)), reading)
    hand_in(pages_of((7, 8), "C6"), reading)
    whole = text_of(hand_in(["NOT READ page=7: the helper stopped"], reading))
    assert "measures 1 to 8." in whole and "I could not check it again. Its bar 7 is shaded" in whole


def test_a_gap_filled_at_the_page_limit_moves_the_limit_past_an_unfinished_page(reading_in_groups):
    reading, _ = reading_in_groups(21)
    app.store.put(app.checked_key(reading, 21), one_bar_page(21).encode())
    for numbers in (range(2, 8), range(8, 14), range(14, 20)):
        hand_in(pages_of(numbers), reading)
    hand_in([one_bar_page(20), "NOT READ page=21: the helper stopped"], reading)
    whole = text_of(hand_in([one_bar_page(1)], reading))
    assert "measures 1 to 20." in whole and "page 21 of the PDF is not in it" in whole and "stopped before" not in whole


def test_a_repeated_last_group_returns_the_same_answer_free_of_charge_at_the_daily_limit(reading_in_groups, monkeypatch):
    monkeypatch.setitem(app.DAILY_LIMITS, "draft", 1)
    reading, _ = reading_in_groups(8)
    hand_in(pages_of(range(1, 7)), reading)
    whole = text_of(hand_in(pages_of((7, 8)), reading))
    assert "measures 1 to 8." in whole
    assert text_of(hand_in(pages_of((7, 8)), reading)) == whole == text_of(hand_in(pages_of(range(1, 7)), reading))
    assert drafts_counted() == 1


def test_a_list_checked_before_its_helper_stopped_is_used_though_a_quick_reading_exists(tmp_path, monkeypatch, reading_in_groups):
    async def quick(pdf):
        return "QUICK1"

    monkeypatch.setattr(app, "quick_score_id", quick)
    app.store.put("scores/QUICK1", QUICK_READING.read_bytes())
    app.store.put(app.reading_key("PDF1"), json.dumps({"pages": 7, "digest": "d", "again": "read_fetched_pdf", "card": "c"}).encode())
    steps = text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": "PDF1"})))
    reading = re.search(r"own score_id \((\w+)\)", steps)[1]
    app.store.put(app.checked_key(reading, 1), one_bar_page(1).encode())
    hand_in(["NOT READ page=1: the helper stopped", *(f"NO MUSIC page={number}" for number in range(2, 7))], reading)
    whole = text_of(hand_in(["NO MUSIC page=7"], reading))
    assert "measures 1 to 1. It holds page 1 of the PDF's 7 pages; pages 2 to 7 have no music." in whole
    assert "The reading of page 1 stopped before it was finished" in whole


def test_a_reading_without_any_notes_says_why(reading_in_groups):
    reading, _ = reading_in_groups(7)
    nothing = hand_in([f"NO MUSIC page={number}" for number in range(1, 8)], reading)
    assert nothing.is_error and "NOT READ" not in text_of(nothing) and "I found no music on the pages of your PDF" in text_of(nothing)
    reading, _ = reading_in_groups(7)
    mixed = text_of(hand_in([*(f"NO MUSIC page={number}" for number in range(1, 7)), "NOT READ page=7: blurred"], reading))
    assert "I could not make out the notes on page 7 of your score and found no music on pages 1 to 6" in mixed


def long_page(number, bars):
    return f"N1 page={number} div=1 ts=4/4 ks=0\n" + "\n".join(f"m{bar} len=4\n1.1: 4 C4" for bar in range(1, bars + 1))


def test_a_group_that_makes_the_piece_too_long_leaves_the_reading_as_it_was(reading_in_groups):
    reading, _ = reading_in_groups(8)
    first = text_of(hand_in([long_page(1, 510)], reading))
    kept = app.store.get(app.handed_key(reading))
    refused = hand_in([long_page(2, 510)], reading)
    assert refused.is_error and "1020 bars together" in text_of(refused) and f"score_id {code_of_text(first)}" in text_of(refused)
    assert app.store.get(app.handed_key(reading)) == kept
    assert text_of(hand_in([long_page(1, 510)], reading)) == first
    assert "measures 1 to 511, from pages 1 and 3" in text_of(hand_in([one_bar_page(3)], reading))


def code_of_text(text):
    return re.search(r"score_id: (\w+)", text)[1]


def test_a_reading_refused_at_the_daily_limit_is_never_seen_as_charged(reading_in_groups, monkeypatch):
    monkeypatch.setitem(app.DAILY_LIMITS, "draft", 1)
    reading, _ = reading_in_groups(8)
    take, others = app.take, []

    async def someone_else_first(kind, source, amount=1):
        if not others:
            others.append(await take(kind, "someone else"))
            others.append(await app.mcp.call_tool("use_careful_reading", {"score_id": reading, "pages": pages_of((7, 8))}))
        return await take(kind, source, amount)

    monkeypatch.setattr(app, "take", someone_else_first)
    refused = hand_in(pages_of(range(1, 7)), reading)
    assert text_of(refused) == text_of(others[1]) == app.with_reset(app.LIMIT_MESSAGE)
    assert app.store.get(app.handed_key(reading)) is None and drafts_counted() == 1
    monkeypatch.setitem(app.DAILY_LIMITS, "draft", 2)
    hand_in(pages_of(range(1, 7)), reading)
    assert "measures 1 to 8." in text_of(hand_in(pages_of((7, 8)), reading)) and drafts_counted() == 2


def test_the_charge_is_given_back_when_the_score_cannot_be_stored(reading_in_groups, monkeypatch):
    reading, _ = reading_in_groups(8)

    async def broken(*_):
        raise OSError("no room")

    monkeypatch.setattr(app, "store_careful_score", broken)
    assert "Something went wrong on our side" in text_of(hand_in(pages_of(range(1, 7)), reading))
    assert drafts_counted() == 0 and app.store.get(app.handed_key(reading)) is None


@pytest.mark.parametrize("wrong", [
    "", "NO MUSIC", "READ AGAIN page=7\n", "READ AGAIN page=7", "NOT READ: blurred", f"READ AGAIN page=7\n{one_bar_page(8)}",
    f"READ AGAIN page=99\n{one_bar_page(7)}", "READ AGAIN page=7\nNO MUSIC page=8", one_bar_page(9), "NO MUSIC page=9", one_bar_page(8, "D4")])
def test_a_hand_in_with_an_answer_for_no_page_of_its_own_is_refused_whole(reading_in_groups, wrong):
    reading, _ = reading_in_groups(8)
    hand_in(pages_of(range(1, 7)), reading)
    kept = app.store.get(app.handed_key(reading))
    refused = hand_in([one_bar_page(8), wrong], reading)
    assert refused.is_error and text_of(refused).startswith("Nothing of this hand-in is kept: entry 2 ")
    assert app.store.get(app.handed_key(reading)) == kept


@pytest.mark.parametrize("answer, said", [
    ("NO MUSIC page=7", "and a second reading found no music there. Its bar 7 is shaded"),
    ("NOT READ page=7: blurred", "and I could not check it again. Its bar 7 is shaded")])
@pytest.mark.parametrize("marked", ["", "READ AGAIN page=7\n"])
def test_a_page_sent_back_may_be_answered_without_notes_and_the_user_hears_one_story(reading_in_groups, answer, said, marked):
    reading, _ = reading_in_groups(8)
    hand_in(pages_of(range(1, 7)), reading)
    hand_in(pages_of((7, 8), "C6"), reading)
    whole = text_of(hand_in([marked + answer], reading))
    assert "measures 1 to 8." in whole and said in whole
    assert ("could not check it again" in whole) != ("found no music" in whole)


def test_the_kept_answer_goes_when_a_stopped_helpers_list_arrives_or_an_earlier_list_returns(reading_in_groups):
    reading, _ = reading_in_groups(8)
    hand_in(pages_of(range(1, 7)), reading)
    stopped = ["NOT READ page=7: the helper stopped", one_bar_page(8)]
    assert "measures 1 to 7." in text_of(hand_in(stopped, reading))
    app.store.put(app.checked_key(reading, 7), one_bar_page(7).encode())
    assert "measures 1 to 8." in text_of(hand_in(stopped, reading))
    for pitch in ("D4", "C4"):
        changed = hand_in([one_bar_page(2, pitch)], reading)
        assert app.store.get(f"scores/{code_of(changed)}") == from_notes.score_from_pages(
            [one_bar_page(number, pitch if number == 2 else "C4") for number in range(1, 9)])
    assert drafts_counted() == 1


def test_every_page_a_partial_score_lacks_is_named_with_its_reason(reading_in_groups):
    reading, _ = reading_in_groups(26)
    hand_in([one_bar_page(1), "NO MUSIC page=2", "NOT READ page=3: blurred", *pages_of((4, 5, 6))], reading)
    for start in (7, 13):
        hand_in(pages_of(range(start, start + 6)), reading)
    part = hand_in(pages_of((21, 22, 23)), reading)
    reasons = ("The notes on page 3 could not be made out, so it is not in it. Page 2 was taken to have no music. A careful reading "
               "takes at most 20 pages with music, so pages 24 to 26 are not in it.")
    assert f"Pages 19 and 20 are not read yet, so the piece is not complete. {reasons} If this chat stops" in text_of(part)
    assert f"Pages 19 and 20 are not in it. {reasons} Bar numbers" in drafted(code_of(part)).splitlines()[0]


@pytest.mark.parametrize("group", [
    ["NOT READ page=7: the helper stopped", one_bar_page(8, "C6")], [one_bar_page(7, "C6"), one_bar_page(8, "C6")],
    ["NO MUSIC page=7", one_bar_page(8, "C6")]])
def test_an_exact_repeat_of_a_group_sent_back_gets_the_same_answer_whatever_its_pages_hold(reading_in_groups, group):
    reading, _ = reading_in_groups(8)
    hand_in(pages_of(range(1, 7)), reading)
    app.store.put(app.checked_key(reading, 7), one_bar_page(7, "C6").encode())
    first = text_of(hand_in(group, reading))
    assert text_of(hand_in(group, reading)) == first
    if "kept but not in the score yet" in first:
        assert drafts_counted() == 1


def test_an_empty_hand_in_is_refused(reading_in_groups):
    reading, _ = reading_in_groups(8)
    nothing = hand_in([], reading)
    assert nothing.is_error and text_of(nothing).startswith("Nothing was handed in")
    assert app.store.get(app.handed_key(reading)) is None


def test_a_page_found_without_music_once_is_still_said_to_be_so_after_a_third_answer(reading_in_groups):
    reading, _ = reading_in_groups(8)
    hand_in(pages_of(range(1, 7)), reading)
    hand_in(["NO MUSIC page=2", one_bar_page(7)], reading)
    whole = text_of(hand_in(["NOT READ page=2: blurred", one_bar_page(8)], reading))
    assert "measures 1 to 8." in whole and "One reading of page 2 found notes there and another found no music." in whole


@pytest.fixture
def chatgpt_in_parts(reading_in_groups, monkeypatch):
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", {"chatgpt"})
    monkeypatch.setattr(app, "platform", lambda ctx: "chatgpt")
    return reading_in_groups


def two_staves(number):
    return f"N1 page={number} div=1 ts=4/4 ks=0\nm{number} len=4\n1.1: 4 C5\n2.1: clef=F 4 C3"


def test_chatgpt_reads_two_pages_then_draws_them_and_asks_before_it_reads_more(chatgpt_in_parts):
    reading, steps = chatgpt_in_parts(5)
    assert "4. Only pages 1 and 2 for now, no other page" in steps and "{" not in steps.replace("${", "")
    assert "The careful reading of pages 1 and 2 is starting." in steps
    said = [text_of(hand_in([one_bar_page(number) for number in group], reading)) for group in ((1, 2), (3, 4), (5,))]
    assert f"with score_id {said[0].split()[1]} for measures 1 to 2, which the user has not seen yet." in said[0]
    assert ('Question for the user, at the end of the reply: "I have read pages 1 and 2 of your score\'s 5 pages. Reading pages 3 and 4 '
            "takes about 5 to 10 minutes more and can again use " + app.ALLOWANCE_FOR_TWO_PAGES) in said[0]
    assert said[0].index("Question for the user") < said[0].index("Only after the user's yes: Next: pages 3 and 4, a helper for each, as in step 4")
    assert "go on in the same turn" not in said[0] and "has changed since" not in "".join(said)
    assert "for measures 3 to 4, which the user" in said[1] and "Shall I go on with page 5, or stop here?" in said[1]
    assert "The careful reading is stored: measures 1 to 5." in said[2] and "Question for the user" not in said[2]
    assert "for measures 5 to 5, which the user has not seen yet" in said[2]
    assert drafts_counted() == 1


def corrected_in_bar_1(code, before="C4", after="D4", bar=1):
    bar_1 = correct.bars_from_musicxml(app.store.get(f"scores/{code}"), bar).replace(before, after)
    corrected = asyncio.run(app.mcp.call_tool("correct_bars", {"score_id": code, "replacement_bars": bar_1}))
    assert not corrected.is_error and corrected.structured_content["changed_bars"], text_of(corrected)
    return code_of(corrected), bar_1.strip()


def test_corrections_made_between_two_parts_are_named_word_for_word_on_every_later_part(chatgpt_in_parts):
    reading, _ = chatgpt_in_parts(7)
    said = [text_of(hand_in([one_bar_page(1), one_bar_page(2)], reading))]
    once, first = corrected_in_bar_1(said[0].split()[1])
    _, second = corrected_in_bar_1(once, "D4", "E4")
    said += [text_of(hand_in([one_bar_page(number) for number in group], reading)) for group in ((3, 4), (5, 6), (7,))]
    for later in said[1:]:
        code = later.split()[1]
        assert f"are not in score_id {code}." in later
        assert later.index(first) < later.index(second) < later.index("draft_analysis and render_analysis")
    assert "correct_bars makes again" not in said[0]


def test_a_correction_made_again_is_named_once(chatgpt_in_parts):
    reading, _ = chatgpt_in_parts(5)
    _, correction = corrected_in_bar_1(code_of(hand_in([one_bar_page(1), one_bar_page(2)], reading)))
    second = hand_in([one_bar_page(3), one_bar_page(4)], reading)
    again = asyncio.run(app.mcp.call_tool("correct_bars", {"score_id": code_of(second), "replacement_bars": correction}))
    assert again.structured_content["changed_bars"] == [1]
    assert text_of(hand_in([one_bar_page(5)], reading)).count(correction) == 1


def test_a_refused_part_lists_the_corrections_and_names_no_score_that_holds_a_refused_one(chatgpt_in_parts):
    reading, _ = chatgpt_in_parts(6)
    part = code_of(hand_in([one_bar_page(1), one_bar_page(2)], reading))
    does_not_add_up = ["N1 page={} div=1 ts=4/4 ks=0\nm{} len=4\n1.1: 3 C4".format(number, number) for number in (3, 5)]
    refused = text_of(hand_in([does_not_add_up[0], one_bar_page(4)], reading))
    assert f"the part read before stays, score_id {part}, and the user" in refused and "correct_bars" not in refused
    confirmed, first = corrected_in_bar_1(part)
    said_no_to, second = corrected_in_bar_1(confirmed, "D4", "E4")

    def names_the_part_and_both_corrections(result, code):
        said = text_of(result)
        assert result.is_error and f"the part read before stays, score_id {code}, and the user" in said
        assert f"are not in score_id {code}." in said and said.index(first) < said.index(second)
        assert confirmed not in said and said_no_to not in said

    names_the_part_and_both_corrections(hand_in([does_not_add_up[0], one_bar_page(4)], reading), part)
    later = code_of(hand_in([one_bar_page(3), one_bar_page(4)], reading))
    names_the_part_and_both_corrections(hand_in([does_not_add_up[1], one_bar_page(6)], reading), later)


def test_a_new_chat_hears_of_the_corrections_before_it_reads_on(chatgpt_in_parts, monkeypatch):
    monkeypatch.setattr(app, "caller", lambda: "person-1")
    reading, steps = chatgpt_in_parts(5)
    part = code_of(hand_in([one_bar_page(1), one_bar_page(2)], reading))

    def new_chat():
        return text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": "QUICK1"})))

    assert "correction" not in new_chat()
    _, correction = corrected_in_bar_1(part)
    assert correction in new_chat()
    hand_in([one_bar_page(3), one_bar_page(4)], reading)
    assert correction in new_chat()


def test_a_yes_answered_with_careful_reading_goes_on_with_the_same_reading(chatgpt_in_parts, monkeypatch):
    monkeypatch.setattr(app, "caller", lambda: "person-1")
    reading, _ = chatgpt_in_parts(5)
    hand_in([one_bar_page(1), one_bar_page(2)], reading)
    again = text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": "QUICK1"})))
    assert "pages 1 and 2 are read and kept" in again and "4. Only pages 3 and 4 for now" in again and f"own score_id ({reading})" in again
    monkeypatch.setattr(app, "caller", lambda: "person-2")
    someone_else = text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": "QUICK1"})))
    assert "are read and kept" not in someone_else and f"({reading})" not in someone_else
    monkeypatch.setattr(app, "caller", lambda: None)
    assert "are read and kept" not in text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": "QUICK1"})))


@pytest.mark.parametrize("pages", [2, 5])
def test_careful_reading_with_the_running_readings_own_id_goes_on_with_that_reading(chatgpt_in_parts, pages):
    reading, first = chatgpt_in_parts(pages)

    def asked_with_its_own_id():
        return text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": reading})))

    again = asked_with_its_own_id()
    assert f"own score_id ({reading})" in again and "Where the sandbox still holds a page file" in again
    assert again.replace(app.BEGUN["other"].format(but=""), "") == first
    hand_in([one_bar_page(1), one_bar_page(2)], reading)
    after = asked_with_its_own_id()
    assert ("The careful reading with this id is finished: score_id" in after) == (pages == 2)
    assert ("pages 1 and 2 are read and kept" in after) == (f"({reading})" in after) == (pages == 5)


def asked_again(score_id):
    steps = text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": score_id})))
    return re.search(r"own score_id \((\w+)\)", steps)[1], steps


@pytest.mark.parametrize("by_own_id", [True, False])
def test_a_one_go_reading_sent_back_names_the_page_to_read_again_when_it_is_asked_for_again(chatgpt_in_parts, monkeypatch, by_own_id):
    monkeypatch.setattr(app, "caller", lambda: "person-1")
    reading, _ = chatgpt_in_parts(2)
    sent_back = text_of(hand_in([one_bar_page(1), one_bar_page(2, "C6")], reading))
    assert "not stored yet" in sent_back
    same, steps = asked_again(reading if by_own_id else "QUICK1")
    assert same == reading and sent_back in steps
    assert "it is kept, except for page 2, read again for the reason above: a finished list" in steps
    assert "The careful reading is stored" in text_of(hand_in([one_bar_page(1), one_bar_page(2)], reading))
    assert asked_again("QUICK1")[0] != reading


def test_pages_nobody_could_read_are_read_again_when_the_reading_is_asked_for_again(chatgpt_in_parts, monkeypatch):
    monkeypatch.setattr(app, "caller", lambda: "person-1")
    reading, _ = chatgpt_in_parts(2)
    hand_in(["NOT READ page=1: blurred", "NOT READ page=2: blurred"], reading)
    assert "A page whose file says NOT READ is read again by a new helper." in asked_again("QUICK1")[1]


@pytest.mark.parametrize("by_own_id", [True, False])
@pytest.mark.parametrize("platform, pages, first, last", [("claude", 8, range(1, 7), (7, 8)), ("chatgpt", 4, (1, 2), (3, 4)), ("chatgpt", 5, (1, 2), (3, 4))])
def test_a_reading_in_groups_whose_last_hand_in_was_sent_back_goes_on_with_those_pages(
        reading_in_groups, monkeypatch, platform, pages, first, last, by_own_id):
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", {platform})
    monkeypatch.setattr(app, "platform", lambda ctx: platform)
    monkeypatch.setattr(app, "caller", lambda: "person-1")
    reading, _ = reading_in_groups(pages)
    hand_in([one_bar_page(number) for number in first], reading)
    sent_back = text_of(hand_in([one_bar_page(number, "C6") for number in last], reading))
    assert sent_back.startswith("These pages are kept but not in the score yet")
    same, steps = asked_again(reading if by_own_id else "QUICK1")
    assert same == reading and sent_back in steps
    owed = reading_record(reading)["sent_back"]
    assert "under way: " + careful_pages.page_runs([number for number in (*first, *last) if number not in owed]) in steps
    assert re.search(f"(Only|first) {careful_pages.page_runs(owed)}( for now|, with)", steps)
    said = text_of(hand_in([f"READ AGAIN page={number}\n{one_bar_page(number)}" for number in last], reading))
    assert f"measures 1 to {last[-1]}" in said
    after, steps = asked_again(reading)
    assert (after == reading) == (pages == 5) and "not in the score yet" not in steps
    assert ("Only page 5 for now" in steps) == (pages == 5) == ("is finished: score_id" not in steps)


@pytest.mark.parametrize("first, then, drawn, asks", [
    (["NO MUSIC page=1", "NO MUSIC page=2"], None, None, False),
    (["NOT READ page=1: blurred", "NOT READ page=2: blurred"], None, None, True),
    ([one_bar_page(1), one_bar_page(2)], ["NO MUSIC page=3", "NO MUSIC page=4"], None, False),
    ([one_bar_page(1), one_bar_page(2)], ["NOT READ page=3: blurred", "NOT READ page=4: blurred"], None, True),
    (["NOT READ page=1: blurred", one_bar_page(2)], ["NO MUSIC page=3", "NO MUSIC page=4"], None, False),
    ([one_bar_page(1), one_bar_page(2)], ["NO MUSIC page=3", one_bar_page(4)], "measures 3 to 3", True),
])
def test_chatgpt_draws_only_what_is_new_and_asks_only_after_pages_that_cost_a_reading(chatgpt_in_parts, first, then, drawn, asks):
    reading, _ = chatgpt_in_parts(8)
    said = text_of(hand_in(first, reading))
    if then:
        said = text_of(hand_in(then, reading))
        assert ("for " + drawn + ", which the user has not seen" if drawn else app.NOTHING_NEW_TO_DRAW.strip()) in said
    assert ("Question for the user" in said) == asks == (app.ONLY_AFTER_A_YES in said)
    assert "Next: pages " in said


def test_a_later_part_names_the_measures_handed_in_before_so_that_music_never_drawn_is_drawn_too(chatgpt_in_parts):
    reading, _ = chatgpt_in_parts(5)
    first = text_of(hand_in(pages_of((1, 2)), reading))
    assert "handed in before" not in first.split("Question for the user")[0]
    for group in (pages_of((3, 4)), ["NO MUSIC page=5"]):
        said = text_of(hand_in(group, reading))
        handed = "measures 1 to 2" if group[0].startswith("N1") else "measures 1 to 4"
        assert f"The pages handed in before hold {handed}. If this chat shows no drawing of them, they are drawn now too" in said


def test_a_last_group_without_music_ends_the_reading_without_another_drawing(chatgpt_in_parts):
    reading, _ = chatgpt_in_parts(4)
    hand_in([one_bar_page(1), one_bar_page(2)], reading)
    said = text_of(hand_in(["NO MUSIC page=3", "NO MUSIC page=4"], reading))
    assert "The careful reading is stored: measures 1 to 2." in said and app.NOTHING_NEW_TO_DRAW in said and "Question for the user" not in said


def test_pages_that_change_after_they_were_shown_are_drawn_again_and_the_user_is_told(chatgpt_in_parts):
    reading, _ = chatgpt_in_parts(6)
    hand_in([one_bar_page(1), one_bar_page(2)], reading)
    assert "count the staves again" in text_of(hand_in([two_staves(3), two_staves(4)], reading))
    said = text_of(hand_in([f"READ AGAIN page={number}\n{two_staves(number)}" for number in (1, 2)], reading))
    assert "for measures 1 to 4, which the user has not seen yet" in said
    assert 'Note for the user, if this chat has drawn it before: "The music from pages 1 and 2 has changed since I showed it to you' in said
    out_of_order, _ = chatgpt_in_parts(6)
    hand_in([one_bar_page(1), one_bar_page(3)], out_of_order)
    moved = text_of(hand_in([one_bar_page(2), one_bar_page(4)], out_of_order))
    assert "for measures 2 to 4, which the user" in moved and "The music from page 3 has changed" in moved


def chords_that_open_bars(code):
    return [(bar.name, sorted(event.pitch for event in bar.events if event.pitch and event.staff == 1 and event.onset == 0))
            for bar in score_index(app.store.get(f"scores/{code}")).measures]


def dvorak_with_the_pickup_counted_in_the_printed_numbers():
    pages = [paged_file(path) for path in sorted((DATA / "careful").glob("dvorak-silhouette-1-page*.n1"))]
    return [*pages[:2], pages[2].replace("m1 len=12", "m1 len=12 no=37").replace("m4 len=12", "m4 len=12 no=40")]


def made_again(result, code):
    named = re.search(r"Correction 1:\n(N1 .*?)\n(?=[A-Z])", text_of(result), re.S)[1]
    return code_of(asyncio.run(app.mcp.call_tool("correct_bars", {"score_id": code, "replacement_bars": named})))


def test_a_correction_goes_to_the_same_music_after_later_pages_change_the_bar_numbers(pool, chatgpt_in_parts, monkeypatch):
    monkeypatch.setattr(render, "new_index", render.local_index)
    reading, _ = chatgpt_in_parts(3)
    pages = dvorak_with_the_pickup_counted_in_the_printed_numbers()
    first = code_of(hand_in(pages[:2], reading))
    bar_2 = correct.bars_from_musicxml(app.store.get(f"scores/{first}"), 2).replace("G#5", "G5", 1)
    corrected = code_of(asyncio.run(app.mcp.call_tool("correct_bars", {"score_id": first, "replacement_bars": bar_2})))
    whole = hand_in(pages[2:], reading)
    before, wanted = chords_that_open_bars(first), chords_that_open_bars(corrected)
    assert before[2] == ("2", ["G#4", "G#5"]) and wanted[2] == ("2", ["G#4", "G5"])
    found = chords_that_open_bars(made_again(whole, code_of(whole)))
    assert [name for name, _ in found[:4]] == ["1", "2", "3", "4"]
    assert [chord for _, chord in found[:len(wanted)]] == [chord for _, chord in wanted]


def test_a_correction_made_again_keeps_the_accent_only_the_new_reading_has(pool, chatgpt_in_parts, monkeypatch):
    monkeypatch.setattr(render, "new_index", render.local_index)
    reading, _ = chatgpt_in_parts(3)
    pages = [paged_file(path) for path in sorted((DATA / "careful").glob("dvorak-silhouette-1-page*.n1"))]
    first = code_of(hand_in([pages[0].replace("+C#6>", "+C#6"), pages[1]], reading))
    corrected_in_bar_1(first, "C#2", "D2", bar=5)
    whole = hand_in(pages, reading)
    bar = ET.fromstring(app.store.get(f"scores/{made_again(whole, code_of(whole))}")).findall("part/measure")[5]
    assert [note.findtext("pitch/step") + note.findtext("pitch/octave") for note in bar.findall("note") if note.find("notations/articulations/accent") is not None] == ["C4"]
    assert "D2" in [note.findtext("pitch/step") + note.findtext("pitch/octave") for note in bar.findall("note") if note.find("pitch") is not None]


def test_a_correction_goes_to_the_same_instrument_after_a_later_page_shows_a_staff_hidden_before(chatgpt_in_parts):
    reading, _ = chatgpt_in_parts(4)
    flute_and_cello, all_three = rules("violin-rests-page2")[0].replace("3/4?", "3/4"), rules("three-staves-page1")[0]
    pages = [flute_and_cello.replace("page=2", "page=1"), flute_and_cello, all_three.replace("page=1", "page=3")]
    first = code_of(hand_in(pages[:2], reading))
    bar_1 = correct.bars_from_musicxml(app.store.get(f"scores/{first}"), 1, part="P2").replace("C3", "D3")
    asyncio.run(app.mcp.call_tool("correct_bars", {"score_id": first, "replacement_bars": bar_1, "part": "P2"}))
    said = text_of(hand_in(pages[2:], reading))
    named, bars = re.search(r"Correction 1 \(part=(.*?)\):\n(N1 .*?)\n(?=[A-Z])", said, re.S).groups()
    after = asyncio.run(app.mcp.call_tool("correct_bars", {"score_id": code_of_text(said), "replacement_bars": bars, "part": named}))
    parts = ET.fromstring(app.store.get(f"scores/{code_of(after)}")).findall("part")
    assert [[note.findtext("pitch/step") for note in part.find("measure").iter("note")] for part in parts] == [["E"], [None], ["D"]]


@pytest.mark.parametrize("pages, bar, was, now, part", [
    (("pickup-page2", "completes-the-turn-page3"), 2, "D5", "A5", None),
    (("key-before-the-turn-page1", "key-after-the-turn-page2"), 2, "E5", "A5", "P1"),
    (("piano-hands-page1", "piano-hands-on-four-staves-page2"), 1, "C3", "D3", None),
], ids=["bar completed by the next page", "bar completed in one of two parts", "two more staves"])
def test_a_correction_whose_bar_the_next_page_changes_is_to_be_made_anew_not_repeated(chatgpt_in_parts, pages, bar, was, now, part):
    reading, _ = chatgpt_in_parts(5)
    before, after = rules(*pages)
    first = code_of(hand_in([before], reading))
    corrected_bar = correct.bars_from_musicxml(app.store.get(f"scores/{first}"), bar, part=part).replace(was, now)
    made = asyncio.run(app.mcp.call_tool("correct_bars", {"score_id": first, "replacement_bars": corrected_bar, "part": part}))
    assert not made.is_error, text_of(made)
    said = text_of(hand_in([after], reading))
    assert "correct_bars makes again" not in said
    with_its_part = corrected_bar.strip().replace("\n", f" part={part}\n", 1) if part else corrected_bar.strip()
    assert "cannot be repeated as they are" in said and with_its_part in said


def test_a_correction_of_a_bar_whose_page_was_read_again_with_other_notes_is_to_be_made_anew(chatgpt_in_parts):
    reading, _ = chatgpt_in_parts(6)
    _, correction = corrected_in_bar_1(code_of(hand_in([one_bar_page(1), one_bar_page(2)], reading)))
    said = text_of(hand_in([one_bar_page(1, "G4"), one_bar_page(3)], reading))
    assert "correct_bars makes again" not in said and "cannot be repeated as they are" in said and correction in said


def test_a_correction_whose_bar_cannot_be_found_after_a_page_was_read_again_is_asked_about(chatgpt_in_parts):
    reading, _ = chatgpt_in_parts(6)
    _, correction = corrected_in_bar_1(code_of(hand_in([one_bar_page(1), one_bar_page(2)], reading)))
    two_bars = "N1 page=1 div=1 ts=4/4 ks=0\nm1 len=4\n1.1: 4 E4\nm2 len=4\n1.1: 4 C4"
    said = text_of(hand_in([two_bars, one_bar_page(3)], reading))
    assert app.CORRECTIONS_WITHOUT_A_PLACE.format(corrections="Correction 1:\n" + correction) in said and "correct_bars makes again" not in said
    assert "Correction 1" not in text_of(hand_in([one_bar_page(4), one_bar_page(5)], reading))


@pytest.mark.parametrize("by_own_id", [True, False])
@pytest.mark.parametrize("first, last", [((1, 2), (3, 4)), ((), (1, 2, 3, 4))])
def test_a_reading_the_version_before_sent_back_goes_on_after_the_upgrade(chatgpt_in_parts, monkeypatch, first, last, by_own_id):
    monkeypatch.setattr(app, "caller", lambda: "person-1")
    reading, _ = chatgpt_in_parts(4)
    if first:
        hand_in(pages_of(first), reading)
    sent_back = text_of(hand_in([one_bar_page(number, "C6" if number > 2 else "C4") for number in last], reading))
    assert sent_back.startswith("These pages are kept but not in the score yet")
    written_before = reading_record(reading)
    owed = written_before.pop("sent_back")
    app.store.put(app.handed_key(reading), json.dumps(written_before).encode())
    same, steps = asked_again(reading if by_own_id else "QUICK1")
    assert same == reading and sent_back in steps and "is finished: score_id" not in steps
    assert f"Only {careful_pages.page_runs(owed)} for now" in steps


def test_a_reading_the_version_before_finished_stays_finished_after_the_upgrade(chatgpt_in_parts):
    reading, _ = chatgpt_in_parts(4)
    hand_in(pages_of((1, 2)), reading)
    hand_in(pages_of((3, 4), "C6"), reading)
    hand_in([f"READ AGAIN page={number}\n{one_bar_page(number)}" for number in (3, 4)], reading)
    written_before = reading_record(reading)
    del written_before["sent_back"]
    app.store.put(app.handed_key(reading), json.dumps(written_before).encode())
    assert f"is finished: score_id {written_before['score_id']}" in asked_again(reading)[1]


def test_the_steps_of_a_reading_already_charged_are_given_again_at_the_daily_limit(chatgpt_in_parts, monkeypatch):
    monkeypatch.setitem(app.DAILY_LIMITS, "draft", 1)
    reading, _ = chatgpt_in_parts(5)
    hand_in(pages_of((1, 2)), reading)
    same, steps = asked_again(reading)
    assert same == reading and "Only pages 3 and 4 for now" in steps
    hand_in(pages_of((3, 4)), reading)
    assert "measures 1 to 5." in text_of(hand_in(pages_of((5,)), reading)) and drafts_counted() == 1
    for score_id in (reading, "QUICK1"):
        refused = asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": score_id}))
        assert refused.is_error and text_of(refused) == app.with_reset(app.LIMIT_MESSAGE)



def test_a_group_record_with_fields_this_version_does_not_know_is_read():
    old = json.dumps({"pages": {"1": {"notes": one_bar_page(1)}}, "given": "page 1", "score_id": "A1"}).encode()
    assert app.careful_pages.Record.load(old).pages[1].notes == one_bar_page(1)


def test_a_two_page_score_in_chatgpt_is_read_in_one_go(chatgpt_in_parts):
    reading, steps = chatgpt_in_parts(2)
    assert "One reader for each page" in steps and "A careful reading of this piece's 2 pages takes about 5 to 10 minutes" in steps
    assert "The careful reading is stored: measures 1 to 2." in text_of(hand_in([one_bar_page(1), one_bar_page(2)], reading))


SHARP_SCAN, NARROW_STAVES = (DATA / f"{name}.pdf" for name in ("chopin-op67-joseffy-two-mazurkas-scan", "parry-who-can-dwell-false-movement-scan"))


def picture_pdf(*pictures):
    out = io.BytesIO()
    pictures[0].save(out, "PDF", resolution=72, save_all=True, append_images=pictures[1:])
    return out.getvalue()


def scan_page(width, area=(0, 0, 1, 1), scan=SHARP_SCAN):
    import pypdfium2
    page = pypdfium2.PdfDocument(scan.read_bytes())[0]
    picture = page.render(scale=2480 / page.get_width()).to_pil().convert("L")
    picture = picture.crop([round(side * size) for side, size in zip(area, picture.size * 2)])
    return picture.resize((width, round(picture.height * width / picture.width)), Image.LANCZOS)


@pytest.mark.parametrize("pages, refused", [
    (lambda: [scan_page(340)], True),
    (lambda: [scan_page(450, scan=NARROW_STAVES)], True),
    (lambda: [scan_page(620)], False),
    (lambda: [scan_page(363, (0.05, 0.13, 0.65, 0.22))], False),
    (lambda: [Image.new("L", (300, 400), 255)] * 4 + [scan_page(1800)], False),
    (lambda: [Image.new("L", (200, 10000), 255)], False),
], ids=["a page shrunk to a preview", "staves closer together than usual for the page's width", "a coarse page", "one line cut out of a page",
        "small blank pages before a sharp one", "a long strip"])
def test_only_pages_without_one_readable_staff_are_too_small(pages, refused):
    assert bool(pdf_reader.too_small_to_read(picture_pdf(*pages()))) == refused


def test_a_users_preview_picture_is_too_small():
    path = DATA / "users" / "ballade-preview-picture-too-small.pdf"
    if not path.exists():
        pytest.skip("the user's file is kept outside the repository")
    assert "only 379 pixels wide" in pdf_reader.too_small_to_read(path.read_bytes())


@pytest.mark.parametrize("platform", ["chatgpt", "claude"])
def test_a_scan_too_small_for_any_reading_is_refused_before_a_careful_reading_is_offered(tmp_path, monkeypatch, platform):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", {platform})
    refused = text_of(asyncio.run(app.read_pdf_data(picture_pdf(scan_page(340)), platform, None, "read_pdf")))
    assert "This picture is too small to read: it is only 340 pixels wide" in refused and "Question for the user" not in refused


def test_no_text_names_the_work_mode_chatgpt_no_longer_has():
    root = DATA.parent.parent
    for path in (root / "server/app.py", root / "site/docs.html", root / "openai-plugin/plugin.json", root / "docs/listing.md"):
        assert not re.search(r"(sets?) (it )?to Work|Work mode|Chat mode|ChatGPT Work", path.read_text()), path


def test_the_tool_counts_flats_printed_close_together_in_a_key_signature(tmp_path):
    scan = DATA / "users/piano-six-flats-scan.pdf"
    if not scan.exists():
        pytest.skip("the user's scan is kept out of the repository")
    import pypdfium2
    sys.path.insert(0, str(Path(__file__).parents[1] / "kit"))
    import notetool
    page = tmp_path / "page.png"
    pypdfium2.PdfDocument(str(scan))[0].render(scale=300 / 72).to_pil().convert("L").save(page)
    image, systems = notetool.analyse(str(page))
    assert [notetool.printed_key(image, system) for system in systems] == ["6b"] * 4


def _measured_pitches(page, system_index, staff, x0, x1, clef):
    sys.path.insert(0, str(Path(__file__).parents[1] / "kit"))
    import notetool
    image, systems = notetool.analyse(str(page.resolve(strict=True)))
    system = systems[system_index]
    pad = int(system["sp"])
    flat, xs, _, bottoms = notetool.rectify(image, system, notetool.S, max(0, system["x0"] - pad), min(image.shape[1], system["x1"] + pad))
    return sorted(notetool.pitch(round(head["step"]), clef) for head in notetool.find_heads(flat, bottoms)
                  if head["staff"] == staff and x0 < xs[min(int(head["x"]), len(xs) - 1)] < x1)


def test_the_tool_finds_each_head_of_a_chord_whose_heads_run_together_above_the_staff(tmp_path):
    scan = DATA / "users/piano-six-flats-scan.pdf"
    if not scan.exists():
        pytest.skip("the user's scan is kept out of the repository")
    import pypdfium2
    page = tmp_path / "page.png"
    pypdfium2.PdfDocument(str(scan))[2].render(scale=300 / 72).to_pil().convert("L").save(page)
    assert _measured_pitches(page, 4, 0, 400, 520, "G") == ["B5", "C6", "E5", "E6", "G5"]


def test_the_tool_keeps_both_heads_of_a_second_on_either_side_of_the_stem():
    chord = _measured_pitches(DATA / "local/heads/liszt-orage-scan-second-beside-stem.png", 0, 1, 2240, 2310, "F")
    assert chord == ["A2", "B2", "C2", "C3", "D2", "F2"]


def test_a_ledger_line_hidden_under_a_head_does_not_move_the_other_notes_beyond_the_staff():
    notes = _measured_pitches(DATA / "local/heads/liszt-chapelle-scan-ledger-under-head.png", 0, 1, 300, 1260, "F")
    assert notes == ["B3"] * 15 + ["E4"] * 15 + ["G3"] * 15


def test_the_stretch_beyond_the_staff_is_learnt_for_each_staff_and_side():
    notes = _measured_pitches(DATA / "local/heads/liszt-mal-du-pays-scan-ledgers-both-staves.png", 0, 1, 280, 330, "F")
    assert notes == ["A2", "B1"]


def test_the_stretch_learnt_near_the_staff_does_not_overshoot_a_note_far_from_it():
    notes = _measured_pitches(DATA / "local/heads/liszt-chapelle-scan-ledgers-near-and-far.png", 0, 1, 1850, 1900, "F")
    assert notes == ["G4"]


def test_the_stretch_is_not_carried_far_beyond_the_notes_it_was_learnt_from():
    notes = _measured_pitches(DATA / "heads/medtner-op26-4-scan-samples-close-to-the-staff.png", 0, 1, 920, 960, "F")
    assert notes == ["G1", "G2"]


def test_a_second_whose_heads_touch_across_the_stem_stays_two_heads():
    notes = _measured_pitches(DATA / "local/heads/schulhoff-strait-scan-second-touching-across-the-stem.png", 0, 1, 5300, 5420, "F")
    assert notes == ["B3", "C4", "E4", "G3"]


def test_a_third_beside_the_stem_is_two_heads():
    notes = _measured_pitches(DATA / "heads/medtner-op26-4-scan-third-beside-the-stem.png", 0, 0, 2010, 2080, "G")
    assert notes == ["D5", "F4", "F5", "G4"]


def test_a_head_cut_in_two_by_a_slur_is_one_head():
    notes = _measured_pitches(DATA / "local/heads/liszt-orage-scan-head-cut-by-a-slur.png", 0, 1, 1480, 1530, "F")
    assert notes == ["A2"]


@pytest.mark.xfail(strict=True, reason="one inked head-sized oval spans both heads of this second, so they are merged; waits for a head-shape model that resolves a whole cluster at once")
def test_a_second_whose_heads_overlap_side_by_side_stays_two_heads():
    notes = _measured_pitches(DATA / "local/heads/liszt-orage-scan-head-cut-by-a-slur.png", 0, 0, 2170, 2260, "G")
    assert notes == ["A4", "A5", "B5", "D5"]
