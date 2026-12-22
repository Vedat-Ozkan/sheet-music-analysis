import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from mcp.client.client import Client

from server import app
from tests.test_rating import chopin  # noqa: F401

ROOT = Path(__file__).parent.parent
ONE_CHORD = {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "C"}]}


@pytest.fixture
def on_day(chopin, monkeypatch):  # noqa: F811
    monkeypatch.setattr(app, "ASKS_FOR_FEEDBACK", True)

    def call(day, tool="render_analysis", person="person-1", **arguments):
        monkeypatch.setattr(app, "today", lambda: day)

        async def go():
            async with Client(app.mcp) as client:
                return await client.call_tool(tool, arguments or {"score_id": "ABC", "measure_range": "1-1", "annotations": ONE_CHORD},
                                              meta={"openai/subject": person} if person else {})
        return asyncio.run(go())
    return call


def asked(result):
    in_card, in_chat = bool((result.meta or {}).get("ask_for_feedback")), app.FEEDBACK_QUESTION in result.content[-1].text
    assert in_card == in_chat
    return in_card


def test_a_returning_user_is_asked_once_in_thirty_days_and_not_after_an_answer(on_day, capsys):
    days = ["2026-12-01", "2026-12-01", "2026-12-02", "2026-12-02", "2026-12-31", "2027-01-01"]
    assert [asked(on_day(day)) for day in days] == [False, False, True, False, False, True]
    assert not asked(on_day("2027-01-01", person="person-2"))
    capsys.readouterr()
    assert not on_day("2027-01-01", "send_feedback", text="  Louder bass notes  ").is_error
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    assert [(line["text"], line["typed_in"]) for line in lines if line.get("text")] == [("Louder bass notes", "chat")]
    assert not asked(on_day("2027-03-01"))


def calls_logged(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith('{"event"')]


def test_a_drawing_that_ends_with_the_question_is_still_logged_as_a_drawing(on_day, capsys):
    on_day("2026-12-01")
    on_day("2026-12-02")
    assert [(line["event"], line.get("feedback_asked")) for line in calls_logged(capsys)] == [
        ("render_analysis", None), ("render_analysis", True)]


def test_a_question_held_back_until_the_tool_is_published_is_not_used_up(on_day, monkeypatch):
    monkeypatch.setattr(app, "ASKS_FOR_FEEDBACK", False)
    assert not any(asked(on_day(day)) for day in ("2026-12-01", "2026-12-02"))
    monkeypatch.setattr(app, "ASKS_FOR_FEEDBACK", True)
    assert asked(on_day("2026-12-02"))


def test_an_answer_in_the_card_also_ends_the_questions(on_day):
    on_day("2026-12-01")
    on_day("2026-12-02", "send_suggestion", text="Show key changes")
    assert not asked(on_day("2026-12-03"))


def test_someone_we_cannot_recognise_is_not_asked(on_day):
    assert not any(asked(on_day(day, person=None)) for day in ("2026-12-01", "2026-12-02"))


def seen_in_claude(on_day, day, browser="ab" * 16, drawn_on=None, **facts):
    drawn = {"drawn_on": drawn_on or day, "analysis": "a1b2c3d4"}
    result = on_day(day, "recognise_browser", person=None, browser=browser, proof=app.proof_of_drawing(**drawn), **drawn, **facts)
    assert not result.is_error
    return result.structured_content["ask_for_feedback"]


def test_a_browser_that_comes_back_in_claude_is_asked_once_in_thirty_days_and_not_after_an_answer(on_day, capsys):
    days = ["2026-12-01", "2026-12-01", "2026-12-02", "2026-12-02", "2026-12-31", "2027-01-01"]
    assert [seen_in_claude(on_day, day) for day in days] == [False, False, True, False, False, True]
    assert not seen_in_claude(on_day, "2027-01-01", browser="cd" * 16)
    assert len({line["user"] for line in calls_logged(capsys)}) == 2
    assert not seen_in_claude(on_day, "2027-01-01", drawn_on="2026-12-31", answered=True)
    assert not seen_in_claude(on_day, "2027-03-01")


def test_an_old_analysis_opened_again_in_claude_is_no_new_visit(on_day, capsys):
    seen_in_claude(on_day, "2026-12-01")
    capsys.readouterr()
    assert not seen_in_claude(on_day, "2026-12-02", drawn_on="2026-12-01")
    assert "user" not in calls_logged(capsys)[0]
    assert seen_in_claude(on_day, "2026-12-02")


def test_only_a_browser_code_with_an_analysis_we_drew_is_recognised(on_day, capsys):
    drawn = {"drawn_on": "2026-12-01", "analysis": "a1b2c3d4"}
    proof = app.proof_of_drawing(**drawn)
    for wrong in ({"browser": "me@example.com"}, {"analysis": "00000000"}, {"proof": "0" * 16}):
        call = {"browser": "ab" * 16, "proof": proof, **drawn, **wrong}
        assert on_day("2026-12-01", "recognise_browser", person=None, **call).is_error
    assert not any("user" in line for line in calls_logged(capsys))


def test_a_question_about_a_partly_read_score_waits(on_day, monkeypatch):
    on_day("2026-12-01")

    async def partly_read(score_id):
        return {"caption": " (pages 1 and 2)", "warning": "Only pages 1 and 2."}
    with monkeypatch.context() as patched:
        patched.setattr(app, "partial_reading", partly_read)
        assert not asked(on_day("2026-12-02"))
    assert asked(on_day("2026-12-02"))


def test_a_failing_record_does_not_stop_the_drawing(on_day, monkeypatch, capsys):
    on_day("2026-12-01")
    capsys.readouterr()
    monkeypatch.setattr(app, "change_feedback_record", lambda *_: 1 / 0)
    result = on_day("2026-12-02")
    assert not result.is_error and not asked(result)
    assert not on_day("2026-12-02", "send_feedback", text="Good").is_error
    lines = calls_logged(capsys)
    assert [line["event"] for line in lines] == ["render_analysis", "send_suggestion"]
    assert all("ZeroDivisionError" in line["feedback_error"] and "error" not in line for line in lines)


def test_only_chatgpt_lists_the_feedback_tool():
    async def go():
        async with Client(app.mcp) as client:
            return {tool.name: tool for tool in (await client.list_tools()).tools}
    tool = asyncio.run(go())["send_feedback"]
    assert "recognise_browser" in app.CLAUDE_TOOLS & app.CLAUDE_ONLY_TOOLS
    assert "ui" not in (tool.meta or {}) and "send_feedback" not in app.CLAUDE_TOOLS
    assert f"at most {app.SUGGESTION_LENGTH} characters" in tool.description


def test_a_returning_user_is_asked_after_a_clean_copy_too(on_day):
    clean = {"score_id": "ABC", "measure_range": "1-1", "annotations": {"annotations": []}, "view": "clean"}
    assert [asked(on_day(day, **clean)) for day in ("2026-12-01", "2026-12-02")] == [False, True]


def usage_report(tmp_path, entries: str, objects: str) -> str:
    gcloud = tmp_path / "gcloud"
    gcloud.write_text(f"""#!/bin/sh
case "$1" in
  logging) echo '{entries}' ;;
  storage) {objects} ;;
esac
""")
    gcloud.chmod(0o755)
    run = subprocess.run([sys.executable, str(ROOT / "tools/usage_report.py")], capture_output=True, text=True,
                         env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"})
    assert run.returncode == 0, run.stderr
    return run.stdout


def test_the_usage_report_counts_a_clean_copy_on_its_own(tmp_path):
    drawn = {"event": "render_analysis", "platform": "chatgpt", "outcome": "ok", "measure_range": "all"}
    entries = [{"timestamp": "2026-12-21T10:00:00Z", "jsonPayload": {**drawn, **line}}
               for line in ({"view": "all"}, {"view": "clean"}, {"view": "clean", "piano": True})]
    [line] = [line for line in usage_report(tmp_path, json.dumps(entries), "true").splitlines() if line.startswith("2026-12-21")]
    assert "renders 1  piano 0  clean copies 2  " in line
    assert "views [all 1]  ranges [all x1]" in line


def test_the_usage_report_does_not_count_a_feedback_record_as_a_month(tmp_path):
    objects = "echo users/abc/2026-11; echo users/abc/2026-12; echo users/abc/feedback; echo users/claude-abc/2026-12"
    report = usage_report(tmp_path, "[]", objects)
    assert [line for line in report.splitlines() if "active" in line] == [
        "2026-11  active 1  new 1  returning 0", "2026-12  active 1  new 0  returning 1", "2026-12  active 1  new 1  returning 0"]
