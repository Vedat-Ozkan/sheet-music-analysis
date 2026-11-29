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


def draft(capsys, score_id, chat=None, **arguments):
    async def go():
        async with Client(app.mcp) as client:
            return await client.call_tool("draft_analysis", {"score_id": score_id, **arguments},
                                          meta={"openai/session": chat} if chat else None)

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
    size = len(app.kept_scores["A"].mei)
    monkeypatch.setattr(app, "KEPT_SCORE_CHARS", int(2.5 * size))
    for code in ("B", "A", "C"):
        draft(capsys, code)
    assert not parsed(draft(capsys, "A")[1])
    assert parsed(draft(capsys, "B")[1])


def test_a_score_larger_than_the_budget_is_not_kept(server, capsys, monkeypatch):
    server.put("scores/ONE", SMALL.read_bytes())
    monkeypatch.setattr(app, "KEPT_SCORE_CHARS", 1000)
    draft(capsys, "ONE")
    assert parsed(draft(capsys, "ONE")[1])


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


def whole(text):
    held = ["## Method" in text, "HOW THE NOTES ARE USED" in text, "as described above" in text]
    assert len(set(held)) == 1 and ("The method in short" in text) != held[0]
    return held[0]


def test_a_later_part_of_a_score_comes_without_the_method(server, capsys):
    server.put("scores/ONE", SMALL.read_bytes())
    first = draft(capsys, "ONE", chat="chat-1")[0]
    part = draft(capsys, "ONE", chat="chat-1", measure_range="3-6")[0]
    assert whole(first) and not whole(part)
    assert part.startswith("score_id: ONE\nThe notes of bars 3-6 only,")
    assert 'A draft_analysis call with measure_range "all" returns the full method.' in part
    assert app.ANNOTATION_FORMAT in part and "\nm3\n" in part and "\nm6\n" in part and "\nm7\n" not in part
    assert part.endswith("drawn with render_analysis and score_id ONE; the drawn page is the result the user sees.")
    assert len(part) < len(first) / 3
    assert "bar 4 only" in draft(capsys, "ONE", chat="chat-1", measure_range="4")[0]


def test_the_whole_piece_always_comes_with_the_method(server, capsys):
    server.put("scores/ONE", SMALL.read_bytes())
    for _ in range(2):
        assert whole(draft(capsys, "ONE", chat="chat-1")[0])


def test_a_chat_gets_the_method_with_the_first_part_it_asks_for(server, capsys):
    server.put("scores/ONE", SMALL.read_bytes())
    assert whole(draft(capsys, "ONE", chat="chat-1", measure_range="1-4")[0])
    assert not whole(draft(capsys, "ONE", chat="chat-1", measure_range="5-8")[0])
    assert whole(draft(capsys, "ONE", chat="chat-2", measure_range="5-8")[0])


def test_another_score_comes_with_the_method(server, capsys):
    server.put("scores/ONE", SMALL.read_bytes())
    server.put("scores/OTHER", SMALL.read_bytes())
    draft(capsys, "ONE", chat="chat-1")
    assert whole(draft(capsys, "OTHER", chat="chat-1", measure_range="1-4")[0])


def test_a_caller_without_a_conversation_id_always_gets_the_method(server, capsys):
    server.put("scores/ONE", SMALL.read_bytes())
    draft(capsys, "ONE")
    assert whole(draft(capsys, "ONE", measure_range="1-4")[0])


def test_a_score_no_longer_kept_comes_with_the_method(server, capsys):
    server.put("scores/ONE", SMALL.read_bytes())
    draft(capsys, "ONE", chat="chat-1")
    app.kept_scores.clear()
    assert whole(draft(capsys, "ONE", chat="chat-1", measure_range="1-4")[0])


def test_a_part_with_a_student_check_comes_with_the_rules_for_it(server, capsys):
    server.put("scores/ONE", SMALL.read_bytes())
    draft(capsys, "ONE", chat="chat-1")
    assert whole(draft(capsys, "ONE", chat="chat-1", measure_range="1-4", student_analysis="m1 Eb: I")[0])


def test_a_part_with_a_part_writing_check_comes_with_the_rules_for_it(server, capsys):
    server.put("scores/FOUR", CHORALE.read_bytes())
    draft(capsys, "FOUR", chat="chat-1")
    assert whole(draft(capsys, "FOUR", chat="chat-1", measure_range="1-4")[0])


def test_the_conversation_id_is_neither_kept_nor_logged_as_sent(server, capsys):
    server.put("scores/ONE", SMALL.read_bytes())
    line = draft(capsys, "ONE", chat="conversation-as-sent")[1]
    assert "conversation-as-sent" not in json.dumps(line)
    assert app.kept_scores["ONE"].chats_with_method == {app.pseudonym("conversation-as-sent")}
