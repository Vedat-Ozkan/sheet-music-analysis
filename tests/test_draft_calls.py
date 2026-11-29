import json
from pathlib import Path

import anyio
import pytest
from mcp.client.client import Client

from engine import reduce, render
from engine.score import ScoreIndex
from server import app
from tests.test_server_process import AGENT_TURN, CLAUDE_CALL, ORDINARY_TURN, UNKNOWN_CHATGPT, called, logged_lines, running_server

DATA = Path(__file__).parent / "data"
LARGE = DATA / "piano/mozart-41.mxl"
SMALL = DATA / "chopin_nocturne_op9_no2.mxl"
CHORALE = DATA / "part_writing_motion.musicxml"
LABELLED = DATA / "check_analysis/musescore-roman.musicxml"
LEAD_SHEET = DATA / "chord_symbols/amazing-grace-lead-sheet.musicxml"
EMPTY_BAR = DATA / "pdf_warnings/fractional_durations.musicxml"
LONG_CHORALE = DATA / "part_writing_bwv245.40.musicxml"
LONG_SONG = DATA / "piano/haydn-104.mxl"
SCORES = {"PIANO": SMALL, "FOUR": CHORALE, "LONGFOUR": LONG_CHORALE, "LEAD": LEAD_SHEET, "LONG": LONG_SONG}
OTHER_CALLERS = (AGENT_TURN, UNKNOWN_CHATGPT, CLAUDE_CALL)
CHECKS = {"PART-WRITING CHECK (": "A PART-WRITING CHECK section", "STUDENT CHECK (": "A STUDENT CHECK section"}


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "pseudonym_key", None)
    return app.store


def draft(capsys, score_id, **arguments):
    async def go():
        async with Client(app.mcp) as client:
            return await client.call_tool("draft_analysis", {"score_id": score_id, **arguments})

    result = anyio.run(go)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    line = next(line for line in reversed(lines) if line.get("tool") == "draft_analysis" and "timings_ms" in line)
    assert not result.is_error
    return result.content[0].text, line


def test_a_long_score_is_drafted_without_comparing_every_note_with_every_moment(server, capsys):
    server.put("scores/LONG", LARGE.read_bytes())
    _, line = draft(capsys, "LONG")
    assert line["timings_ms"]["build"] < 6000


def test_a_draft_asks_the_engraver_for_no_page_layout(server, capsys, monkeypatch):
    asked = []
    new_toolkit = render.new_toolkit

    class Recorded:
        def __init__(self):
            self.toolkit = new_toolkit()

        def __getattr__(self, method):
            asked.append(method)
            return getattr(self.toolkit, method)

    monkeypatch.setattr(render, "new_toolkit", Recorded)
    server.put("scores/SMALL", SMALL.read_bytes())
    draft(capsys, "SMALL")
    assert "getMEI" in asked and "redoLayout" not in asked


def parsed(line):
    return "parse" in line["timings_ms"]


def test_a_second_draft_of_a_score_does_not_load_it_again(server, capsys):
    server.put("scores/ONE", SMALL.read_bytes())
    server.put("scores/OTHER", SMALL.read_bytes())
    assert parsed(draft(capsys, "ONE")[1])
    assert not parsed(draft(capsys, "ONE", measure_range="1-4")[1])
    assert parsed(draft(capsys, "OTHER")[1])
    assert not parsed(draft(capsys, "one")[1])


def test_the_score_unused_longest_makes_room(server, capsys, monkeypatch):
    for code in ("A", "B", "C"):
        server.put(f"scores/{code}", SMALL.read_bytes())
    draft(capsys, "A")
    size = len(app.kept_scores["A"][0])
    monkeypatch.setattr(app, "KEPT_MEI_CHARS", int(2.5 * size))
    for code in ("B", "A", "C"):
        draft(capsys, code)
    assert not parsed(draft(capsys, "A")[1])
    assert parsed(draft(capsys, "B")[1])


def test_a_score_larger_than_the_budget_is_not_kept(server, capsys, monkeypatch):
    server.put("scores/ONE", SMALL.read_bytes())
    monkeypatch.setattr(app, "KEPT_MEI_CHARS", 1000)
    draft(capsys, "ONE")
    assert parsed(draft(capsys, "ONE")[1])


def test_a_score_larger_than_the_budget_pushes_no_other_out(server, capsys, monkeypatch):
    server.put("scores/SHORT", CHORALE.read_bytes())
    server.put("scores/LARGER", SMALL.read_bytes())
    draft(capsys, "SHORT")
    size = len(app.kept_scores["SHORT"][0])
    monkeypatch.setattr(app, "KEPT_MEI_CHARS", int(1.5 * size))
    draft(capsys, "LARGER")
    assert not parsed(draft(capsys, "SHORT")[1])
    assert parsed(draft(capsys, "LARGER")[1])


@pytest.mark.parametrize("score, student", [
    (SMALL, "m1 Eb: I, m2 V7/ii, m3 V7"),
    (CHORALE, "m1 C: I, m2 V"),
    (LABELLED, "score"),
])
def test_a_kept_score_drafts_as_a_freshly_loaded_one(server, capsys, score, student):
    server.put("scores/KEPT", score.read_bytes())
    calls = [{}, {"measure_range": "2-3"}, {"student_analysis": student}, {"measure_range": "1-2"},
             {"measure_range": "2-3", "student_analysis": student}, {}]
    kept = [draft(capsys, "KEPT", **arguments) for arguments in calls]
    assert [parsed(line) for _, line in kept] == [True] + [False] * (len(calls) - 1)
    assert "STUDENT CHECK (" in kept[2][0] and "STUDENT CHECK (" in kept[4][0]
    assert ("PART-WRITING CHECK (" in kept[0][0]) == (score == CHORALE)
    for arguments, (text, _) in zip(calls, kept):
        app.kept_scores.clear()
        assert draft(capsys, "KEPT", **arguments)[0] == text


@pytest.fixture(scope="module")
def drafted_for(tmp_path_factory):
    store = tmp_path_factory.mktemp("routes")
    (store / "scores").mkdir()
    for code, path in SCORES.items():
        (store / "scores" / code).write_bytes(path.read_bytes())
    with running_server(store) as (url, _):
        def ask(caller, score_id, **arguments):
            result = called(url, caller, "draft_analysis", score_id=score_id, **arguments)
            assert not result.get("isError"), result
            return result["content"][0]["text"]

        ask.store = store
        yield ask


def table(text):
    return text.split("\nNOTES (", 1)[1].rsplit("\n\nThe analysis of the bars", 1)[0].splitlines()


def bar_rows_made_from_beat_rows(lines):
    bars = []
    for line in lines:
        if line.startswith("  b"):
            parts = line.strip().split(" | ")
            entry = f"{parts[0]} " + ("rest" if parts[1] == "rest" else f"{parts[1].removeprefix('bass ')}: {parts[2]}")
            bars[-1][1].append(entry)
            bars[-1][2].extend(part.removeprefix("chord symbol ") for part in parts if part.startswith("chord symbol "))
        elif line.startswith("m"):
            bars.append((line, [], []))
    return [" | ".join([heading, *entries, *([f"chord symbol {' '.join(symbols)}"] if symbols else [])])
            for heading, entries, symbols in bars]


@pytest.mark.parametrize("score_id, arguments", [
    ("PIANO", {}), ("LONG", {}), ("LONG", {"measure_range": "1-150"}), ("LONGFOUR", {}),
    ("PIANO", {"student_analysis": "m1 Eb: I"}),
])
def test_an_ordinary_turn_gets_the_small_draft_where_the_full_one_is_too_large(drafted_for, score_id, arguments):
    full = drafted_for(AGENT_TURN, score_id, **arguments)
    assert len(full) > app.SMALL_DRAFT_OVER_CHARS
    small = drafted_for(ORDINARY_TURN, score_id, **arguments)
    assert small.startswith(f"score_id: {score_id}\n" + app.SMALL_DRAFT_IS_MATERIAL + "The score has measures ")
    assert app.ANNOTATION_FORMAT in small and "render_analysis" in small.split("HOW THE NOTES", 1)[0]
    assert app.METHOD in small and app.SMALL_NOTES_GUIDE in small and app.OWN_NUMERALS in small and app.OWN_NUMERALS in full
    assert app.NOTES_GUIDE not in small and "| staff 1:" not in small and "notes beat by beat" not in small
    assert small.endswith(f"score_id {score_id}, as described above; the drawn page is the result the user sees.")
    assert len(small) < len(full)


@pytest.mark.parametrize("score_id, arguments", [
    ("LEAD", {}), ("FOUR", {}), ("PIANO", {"measure_range": "3-6"}), ("PIANO", {"measure_range": "4"}),
    ("LONG", {"measure_range": "1-8"}),
])
def test_an_ordinary_turn_gets_the_full_draft_where_it_is_not_too_large(drafted_for, score_id, arguments):
    full = drafted_for(AGENT_TURN, score_id, **arguments)
    assert len(full) <= app.SMALL_DRAFT_OVER_CHARS
    assert drafted_for(ORDINARY_TURN, score_id, **arguments) == full


@pytest.mark.parametrize("longer_than_the_limit_by, form", [(0, "full"), (1, "small")])
def test_the_small_draft_starts_one_character_past_a_limit_of_25_000(monkeypatch, longer_than_the_limit_by, form):
    assert app.SMALL_DRAFT_OVER_CHARS == 25_000
    full = app.make_draft(LEAD_SHEET.read_bytes(), "EDGE", None)
    monkeypatch.setattr(app, "SMALL_DRAFT_OVER_CHARS", len(full) - longer_than_the_limit_by)
    sent = app.make_draft(LEAD_SHEET.read_bytes(), "EDGE", None, ordinary=True)
    assert (sent == full, reduce.BAR_ROWS in sent) == ((True, False) if form == "full" else (False, True))


@pytest.mark.parametrize("caller, score_id, form", [
    (ORDINARY_TURN, "LONG", "small"), (ORDINARY_TURN, "LEAD", "full"), (AGENT_TURN, "LONG", "full"),
])
def test_the_calls_log_line_says_how_large_the_draft_sent_is_and_which_form_it_has(drafted_for, caller, score_id, form):
    text = drafted_for(caller, score_id)
    line = logged_lines(drafted_for.store, "draft_analysis")[-1]
    assert (line["draft_chars"], line["draft_form"], line["outcome"]) == (len(text), form, "ok")


@pytest.mark.parametrize("score_id", ["PIANO", "LONG"])
def test_every_other_caller_gets_the_full_draft(drafted_for, score_id):
    texts = {drafted_for(caller, score_id) for caller in OTHER_CALLERS}
    assert len(texts) == 1
    full = texts.pop()
    assert app.NOTES_GUIDE in full and app.METHOD in full and reduce.BEAT_ROWS in full and "| staff 1:" in full
    assert app.SMALL_NOTES_GUIDE not in full and reduce.BAR_ROWS not in full


@pytest.mark.parametrize("score_id", ["PIANO", "LONG", "LONGFOUR"])
def test_a_small_draft_holds_the_small_table_of_the_full_ones_notes(drafted_for, score_id):
    full, small = (table(drafted_for(caller, score_id)) for caller in (AGENT_TURN, ORDINARY_TURN))
    rows = [line for line in small if line.startswith("m")]
    assert rows == bar_rows_made_from_beat_rows(full) and reduce.BAR_ROWS in small
    assert not any(line.startswith("  b") for line in small)


def indexed(path):
    return ScoreIndex(render.load_toolkit(path.read_bytes(), to_draw=False).getMEI())


@pytest.mark.parametrize("score", [LEAD_SHEET, EMPTY_BAR])
def test_a_small_table_row_holds_each_beats_lowest_note_pitch_classes_and_chord_symbols(score):
    index = indexed(score)
    full, small = (reduce.table(index, reduce.walk(index), by_bar=by_bar).splitlines() for by_bar in (False, True))
    assert [line for line in small if line.startswith("m")] == bar_rows_made_from_beat_rows(full)


def test_a_small_table_row_names_each_beat_as_the_guide_says():
    index = indexed(LEAD_SHEET)
    small = reduce.table(index, reduce.walk(index), by_bar=True)
    assert reduce.CHORD_SYMBOLS in small and "`beat` is the number after `b`" in app.SMALL_NOTES_GUIDE
    assert "\nm2 | b1 B4: B | b2 B4: B | b3 A4: A | chord symbol G7@1\n" in small


@pytest.mark.parametrize("score_id, arguments, held", [
    ("PIANO", {}, []),
    ("LONGFOUR", {}, ["PART-WRITING CHECK ("]),
    ("PIANO", {"student_analysis": "m1 Eb: I"}, ["STUDENT CHECK ("]),
    ("LONGFOUR", {"student_analysis": "m1 A: I"}, ["PART-WRITING CHECK (", "STUDENT CHECK ("]),
])
def test_a_small_draft_holds_the_same_checks_and_explains_only_those(drafted_for, score_id, arguments, held):
    full, small = (drafted_for(caller, score_id, **arguments) for caller in (AGENT_TURN, ORDINARY_TURN))
    assert small != full
    for heading, rules in CHECKS.items():
        assert (heading in small) == (rules in small) == (heading in held)
        if heading in held:
            assert small[small.index(heading):].split("\n\n")[0] in full
    ledger = [text[text.index("LEDGER LINES ("):].split("\n\n")[0] for text in (full, small) if "LEDGER LINES (" in text]
    assert len(ledger) in (0, 2) and len(set(ledger)) <= 1
