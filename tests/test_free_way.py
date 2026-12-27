import json
from pathlib import Path

import anyio
import httpx
import music21
import pytest
from mcp.client.client import Client

from server import app
from tests.test_pdf_one_person import as_person, attached, call, readers, text_of
from tests.test_server_process import CHOPIN_MARK, CLAUDE_CALL, ORDINARY_TURN, SOMEONE_ELSE, called, running_server
from tests.test_structured_results import served  # noqa: F401

DATA = Path(__file__).parent / "data"
PRELUDE = (DATA / "chopin_prelude_op28_no4_reading.musicxml").read_bytes()
SIX_STAVES = (DATA / "word_marks/lindsay-good-night-bar-39.musicxml").read_bytes()
IN_A_CHAT = (ORDINARY_TURN[0], {**ORDINARY_TURN[1], "openai/session": "chat-1"})
ANOTHER_CHAT = (ORDINARY_TURN[0], {**ORDINARY_TURN[1], "openai/session": "chat-2"})
SOMEONE_ELSE_THERE = (SOMEONE_ELSE[0], {**SOMEONE_ELSE[1], "openai/session": "chat-1"})
UNKNOWN = "No score has that id; scores are kept for 90 days"
ONE_EXTRA = "The reply ends with one extra: "
CORRECTION = ("N1 div=24 ts=2/2 ks=1s\nm18 len=96\n1.1: 12 D5 C5 E5 E4 48 A4\n1.2: 48 r 36 F#4 12 A4\n"
              "2.1: 12 A3+C4+E4 A3+C4+E4 A2 E3+F#3+C4 B2+E3+B3 B2+E3+B3 C3+E3+A3 C3+E3+A3\n")
CHORALE = (Path(music21.__file__).parent / "corpus/bach/bwv40.8.mxl").read_bytes()
FIRST_BAR = {"PRELUDE": 1, "PDFREADING": 1, "SIXSTAVES": 39, "INPART": 1, "CHORALE": 1}


@pytest.fixture
def scores(tmp_path):
    folder = tmp_path / "scores"
    folder.mkdir()
    (folder / "PRELUDE").write_bytes(PRELUDE)
    (folder / "SIXSTAVES").write_bytes(SIX_STAVES)
    (folder / "CHORALE").write_bytes(CHORALE)
    (folder / "PDFREADING").write_bytes(PRELUDE)
    (folder / "PDFREADING.reading").write_text(json.dumps({"pages": 1, "pdf_digest": "0" * 64}))
    return folder


def one_chord(score):
    [mark] = CHOPIN_MARK["annotations"]
    return {"annotations": [{**mark, "at": {"measure": FIRST_BAR[score], "beat": 1}}]}


def said(result):
    return result["content"][-1]["text"]


def id_lost(url, caller):
    unknown = {"score_id": "ABCDEF0123456789"}
    return [said(called(url, caller, "draft_analysis")), said(called(url, caller, "draft_analysis", **unknown)),
            said(called(url, caller, "render_analysis", annotations=CHOPIN_MARK, **unknown))]


def test_a_chat_that_lost_the_id_is_led_back_to_its_own_last_score_and_no_other_chat_or_user_is(tmp_path, scores):
    with running_server(tmp_path) as (url, _):
        nothing_yet = id_lost(url, IN_A_CHAT)
        called(url, IN_A_CHAT, "draft_analysis", score_id="PRELUDE")
        called(url, ANOTHER_CHAT, "draft_analysis", score_id="SIXSTAVES")
        called(url, ORDINARY_TURN, "draft_analysis", score_id="PDFREADING")
        first, second, someone_else, no_chat_mark, claude = (
            id_lost(url, caller) for caller in (IN_A_CHAT, ANOTHER_CHAT, SOMEONE_ELSE_THERE, ORDINARY_TURN, CLAUDE_CALL))
        failed_download = said(called(url, IN_A_CHAT, "draft_analysis", score_file={"download_url": f"{url}/files/gone.mxl", "file_id": "gone"}))
        (scores / "PRELUDE").unlink()
        deleted = id_lost(url, IN_A_CHAT)
    assert nothing_yet == someone_else == no_chat_mark == deleted == [app.NO_SCORE_GIVEN["other"], UNKNOWN, UNKNOWN]
    assert [text.split("\n\nA reply without")[0] for text in claude] == [app.NO_SCORE_GIVEN["claude"], UNKNOWN, UNKNOWN]
    for texts, score in ((first, "PRELUDE"), (second, "SIXSTAVES")):
        for text in texts:
            assert text.endswith(app.LAST_SCORE.format(score_id=score)) and "redrawn bars" not in text
    assert "PRELUDE" not in failed_download


def test_after_a_correction_both_scores_are_found_again_until_one_of_them_is_analysed(tmp_path, scores):
    with running_server(tmp_path) as (url, _):
        corrected = called(url, IN_A_CHAT, "correct_bars", score_id="PRELUDE", replacement_bars=CORRECTION)["structuredContent"]["score_id"]
        waiting = id_lost(url, IN_A_CHAT)
        called(url, IN_A_CHAT, "draft_analysis", score_id=corrected)
        analysed = id_lost(url, IN_A_CHAT)
    assert all("still stored: score_id PRELUDE." in text and text.endswith(f"after the user's yes to the redrawn bars, it is score_id {corrected}.") for text in waiting)
    assert all(f"still stored: score_id {corrected}." in text and "PRELUDE" not in text and "redrawn bars" not in text for text in analysed)


def test_a_reply_with_a_page_ends_with_one_extra_and_only_chatgpt_gets_the_note_on_the_careful_reading(tmp_path, scores):
    clean = {"annotations": {"annotations": []}, "view": "clean"}
    pages = {"careful": ("PDFREADING", {}), "nothing special": ("PRELUDE", {}), "many staves": ("SIXSTAVES", {}),
             "piano version": ("SIXSTAVES", {"piano": True}), "copy": ("PRELUDE", clean), "read in part": ("INPART", {}),
             "chorale": ("CHORALE", {})}
    (scores / "INPART").write_bytes(PRELUDE)
    (tmp_path / app.partial_key("INPART")).write_text(json.dumps({"caption": "", "warning": "Pages 3 to 4 are not read yet."}))
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude", ASK_FOR_FEEDBACK="yes") as (url, _):
        def drawn(caller):
            return {name: called(url, caller, "render_analysis", **{"score_id": score, "annotations": one_chord(score), **more})
                    for name, (score, more) in pages.items()}

        chatgpt, claude = drawn(ORDINARY_TURN), drawn(CLAUDE_CALL)
        [record] = (tmp_path / "users").glob("*/feedback")
        extras = {}
        record.write_text('{"first_analysis": "2026-01-01"}')
        for told in scores.glob("pdf-*told-after-the-analysis*"):
            told.unlink()
        extras["PDFREADING"] = called(url, ORDINARY_TURN, "render_analysis", score_id="PDFREADING", annotations=one_chord("PDFREADING"))
        after_the_question = json.loads(record.read_text())
        extras["again"] = called(url, ORDINARY_TURN, "render_analysis", score_id="PDFREADING", annotations=one_chord("PDFREADING"))
    assert not any(result.get("isError") for result in [*chatgpt.values(), *claude.values(), *extras.values()])
    assert not any("careful reading" in said(result) for result in claude.values())
    for results in (chatgpt, claude):
        assert {name: said(result).count(ONE_EXTRA) for name, result in results.items()} == {
            "careful": 1, "nothing special": 1, "many staves": 1, "piano version": 1, "copy": 0, "read in part": 0, "chorale": 1}
        assert ONE_EXTRA + app.PART_WRITING_OFFER in said(results["chorale"])
    assert ONE_EXTRA + app.CLOSER_LOOK in said(claude["careful"]) and ONE_EXTRA + app.PIANO_VERSION in said(claude["many staves"])
    assert said(chatgpt["careful"]).endswith("uses a lot of your plan.\"")
    assert ONE_EXTRA + app.PIANO_VERSION in said(chatgpt["many staves"])
    assert all(ONE_EXTRA + app.CLOSER_LOOK in said(chatgpt[name]) for name in ("nothing special", "piano version"))
    assert extras["PDFREADING"]["_meta"]["ask_for_feedback"] and "asked" in after_the_question
    assert said(extras["PDFREADING"]).endswith(app.FEEDBACK_QUESTION.lstrip()) and said(extras["PDFREADING"]).count(ONE_EXTRA) == 1
    assert "ask_for_feedback" not in extras["again"].get("_meta", {}) and said(extras["again"]).endswith("uses a lot of your plan.\"")


def test_a_pdf_past_the_daily_limit_is_kept_and_read_later_from_the_same_attachment(tmp_path, monkeypatch):
    readers(monkeypatch, tmp_path, 0)
    monkeypatch.setattr(app, "PERSON_SCORE_LIMIT", 0)
    refused = call("https://example.com/first.pdf", "person-1")
    assert text_of(refused) == app.new_score_refused("person") + app.KEPT_UNTIL_THEN
    monkeypatch.setattr(app, "PERSON_SCORE_LIMIT", 10)

    async def link_expired(url):
        raise app.ScoreError("expired")

    monkeypatch.setattr(app, "download_attachment", link_expired)
    assert text_of(call("https://example.com/first.pdf", "person-1")).startswith("score_id: ")


def test_when_only_the_pdf_pages_are_used_up_note_files_still_work_and_the_text_says_so(tmp_path, monkeypatch):
    readers(monkeypatch, tmp_path, 0)
    monkeypatch.setitem(app.DAILY_LIMITS, "pdf_page", 0)
    refused = text_of(call("https://example.com/first.pdf", "person-1"))
    assert refused == app.new_score_refused("pages") + app.KEPT_UNTIL_THEN
    assert "daily limit of PDF pages and photos" in refused and "A MusicXML or MIDI file can still be analysed" in refused
    assert anyio.run(app.take_score, None, "chatgpt") is None


def test_the_careful_note_comes_once_in_a_chat_also_for_a_second_pdf(tmp_path, scores):
    (scores / "SECONDPDF").write_bytes(PRELUDE)
    (scores / "SECONDPDF.reading").write_text(json.dumps({"pages": 1, "pdf_digest": "1" * 64}))
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        first, second, elsewhere = (
            said(called(url, caller, "render_analysis", score_id=score, annotations=CHOPIN_MARK))
            for caller, score in ((IN_A_CHAT, "PDFREADING"), (IN_A_CHAT, "SECONDPDF"), (ANOTHER_CHAT, "SECONDPDF")))
    assert ["for the careful reading" in text for text in (first, second, elsewhere)] == [True, False, True]


@pytest.mark.parametrize(("person", "kept"), (("person-1", True), (None, False)))
def test_busy_says_the_file_need_not_be_sent_again_only_where_it_is_kept(tmp_path, monkeypatch, person, kept):
    readers(monkeypatch, tmp_path, 0)

    async def while_another_pdf_is_read():
        async with app.pdf_lock:
            async with Client(app.mcp) as client:
                return await client.call_tool("read_pdf", attached("https://example.com/first.pdf"), meta=as_person(person) if person else {})

    result = anyio.run(while_another_pdf_is_read)
    assert text_of(result) == (app.BUSY_FILE_KEPT if kept else app.BUSY_MESSAGE)
    assert ("don't need to send your file again" in result.structured_content["status"]) == kept


@pytest.mark.parametrize(("error", "once_more"), ((httpx.ConnectError("no route"), True), (httpx.HTTPStatusError(
    "refused", request=httpx.Request("GET", "https://example.com"), response=httpx.Response(403)), False)))
def test_a_failed_download_is_tried_once_more_only_after_a_network_error(tmp_path, monkeypatch, error, once_more):
    readers(monkeypatch, tmp_path, 0)

    async def fails(url):
        raise error

    monkeypatch.setattr(app, "download", fails)
    assert ("The same call made once more may work" in text_of(call("https://example.com/first.pdf", "person-1"))) == once_more


def test_a_part_writing_check_that_fails_leaves_the_drawing_with_the_next_extra(served, monkeypatch, capsys):  # noqa: F811
    def failing(*arguments):
        raise ValueError("no check today")

    app.store.put("scores/CHORALE", CHORALE)
    monkeypatch.setattr(app.jobs.part_writing, "as_text", failing)
    result = called(served[0], CLAUDE_CALL, "render_analysis", score_id="CHORALE", annotations=one_chord("CHORALE"))
    assert not result.get("isError") and result["structuredContent"]["image_url"]
    assert ONE_EXTRA + app.CLOSER_LOOK in said(result) and "went wrong" not in said(result)
    [line] = [json.loads(line) for line in capsys.readouterr().out.splitlines() if '"section_error"' in line]
    assert (line["tool"], line["event"], line["section_error"], line["outcome"]) == (
        "render_analysis", "render_analysis", "part_writing: ValueError", "degraded")
