import json
from pathlib import Path

import anyio
import pytest
from mcp.client.client import Client

from engine import render
from server import app

DATA = Path(__file__).parent / "data"
LARGE = DATA / "piano/mozart-41.mxl"
SMALL = DATA / "chopin_nocturne_op9_no2.mxl"
CHORALE = DATA / "part_writing_motion.musicxml"
LABELLED = DATA / "check_analysis/musescore-roman.musicxml"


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
