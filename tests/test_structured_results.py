import asyncio
import json
import re
import time

import anyio
import pytest
from mcp.server.transport_security import TransportSecuritySettings

from server import app
from tests.test_correct_flow import replacement
from tests.test_read_in_own_request import ATTACHED, CARD_KEY, PDF, READING, reader, serving
from tests.test_server_process import ROUTES, called

CALLERS = ("ordinary", "agent", "unknown", "claude")


@pytest.fixture
def served(monkeypatch, tmp_path):
    http = app.mcp.streamable_http_app(
        stateless_http=True, transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    with serving(http) as (address, open_requests):
        monkeypatch.setattr(app, "OWN_ADDRESS", address)
        yield address, open_requests, reader(monkeypatch, tmp_path, open_requests, READING)


def text_of_result(result, caller):
    text = [part["text"] for part in result["content"] if part["type"] == "text"][-1]
    structured = result["structuredContent"]
    if caller == "claude":
        assert structured["message"] == text
    else:
        assert "message" not in structured, structured
    return text


def text_of_plain_result(result):
    assert "structuredContent" not in result, result["structuredContent"]
    [text] = [part["text"] for part in result["content"] if part["type"] == "text"]
    return text


def read(address, caller):
    if caller == "claude":
        app.store.put("scores/AAA.pdf", PDF)
        return called(address, ROUTES[caller], "read_fetched_pdf", pdf_id="AAA")
    return called(address, ROUTES[caller], "read_pdf", **ATTACHED)


def read_in_its_own_request(reads):
    return len(reads) == 1 and "/read-work" in reads[0]


def crashing(open_requests, reads):
    def read(data):
        reads.append(list(open_requests))
        raise RuntimeError("injected")

    return read


@pytest.mark.parametrize("caller", CALLERS)
def test_the_chooser_card_result_names_its_id_and_note(served, caller):
    address, _, _ = served
    result = called(address, ROUTES[caller], "choose_score")
    message = text_of_result(result, caller)
    assert f"{result['structuredContent']['upload_id']} is the score_id for draft_analysis; for any other file it is the pdf_id for read_fetched_pdf" in message
    assert "Note for the user" in message


@pytest.mark.parametrize("caller", ["agent", "claude"])
def test_the_question_before_a_reading_and_the_careful_steps_after_it(served, monkeypatch, caller):
    address, _, reads = served
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", {"chatgpt", "claude"})
    result = read(address, caller)
    message = text_of_result(result, caller)
    assert "Question for the user" in message and result["structuredContent"]["status"] == app.QUESTION_STATUS
    assert ("In a chat without a code sandbox the quick reading follows at once." in message) == (caller != "claude")
    reading = re.search(r"careful_reading with the reading id (\w+)\.", message)[1]
    assert app.store.get(app.reading_key(reading)) and not reads
    steps = called(address, ROUTES[caller], "careful_reading", score_id=reading)
    assert ("look_at_page" if caller == "claude" else "kit/reader.md") in text_of_plain_result(steps)


@pytest.mark.parametrize("caller", CALLERS)
def test_a_quick_reading_from_the_reading_machine_gives_its_score_id_and_note(served, caller):
    address, _, reads = served
    message = text_of_result(read(address, caller), caller)
    score_id = message.split("score_id: ")[1].split()[0]
    assert read_in_its_own_request(reads)
    assert app.store.get(f"scores/{score_id}") and "Note for the user" in message
    assert message.endswith(f"score_id {score_id} is ready for draft_analysis.")


@pytest.mark.parametrize("caller", ["ordinary", "agent"])
def test_a_reading_that_crashed_on_the_reading_machine_is_shown_in_chatgpt_s_card(served, monkeypatch, caller):
    address, open_requests, reads = served
    monkeypatch.setattr(app.pdf_reader, "read_pdf", crashing(open_requests, reads))
    result = read(address, caller)
    assert read_in_its_own_request(reads)
    assert result["_meta"]["report"]["reference"] in text_of_result(result, caller)


@pytest.mark.parametrize("caller", CALLERS)
def test_a_busy_reading_machine(served, caller):
    address, _, _ = served

    async def locked():
        async with app.pdf_lock:
            return await anyio.to_thread.run_sync(read, address, caller)

    assert text_of_result(asyncio.run(locked()), caller) == app.BUSY_MESSAGE


@pytest.mark.parametrize("caller", CALLERS)
def test_a_reading_still_running_on_another_machine(served, monkeypatch, caller):
    address, _, _ = served
    monkeypatch.setattr(app, "SAME_FILE_WAIT", 0)
    app.store.put(app.marker_of(CARD_KEY), json.dumps({"token": "elsewhere", "started": time.time()}).encode())
    result = read(address, caller)
    assert "still being read" in text_of_result(result, caller)
    assert result["structuredContent"]["status"].startswith(app.STILL_READING_STATUS.split("{")[0])


@pytest.mark.parametrize("caller", CALLERS)
def test_a_draft_and_a_drawn_analysis_that_left_out_a_mark(served, caller):
    address, _, _ = served
    app.store.put("scores/READ18", READING)
    assert "Material for the harmonic analysis" in text_of_plain_result(called(address, ROUTES[caller], "draft_analysis", score_id="READ18"))
    marks = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"},
             {"type": "harmony", "at": {"measure": 99, "beat": 1}, "label": "V"}]
    drawn = called(address, ROUTES[caller], "render_analysis", score_id="READ18",
                   annotations={"annotations": marks}, measure_range="1-4")
    assert "annotations[1] (harmony): Measure 99 does not exist" in text_of_result(drawn, caller)


@pytest.mark.parametrize("caller", CALLERS)
def test_the_player(served, caller):
    address, _, _ = served
    app.store.put("scores/READ18", READING)
    result = called(address, ROUTES[caller], "play", score_id="READ18", measure_range="1-4")
    assert "player" in text_of_result(result, caller)


@pytest.mark.parametrize("caller", CALLERS)
def test_a_correction_gives_its_new_score_id_and_question(served, caller):
    address, _, _ = served
    app.store.put("scores/READ18", READING)
    result = called(address, ROUTES[caller], "correct_bars", score_id="READ18", replacement_bars=replacement())
    message = text_of_result(result, caller)
    assert f"score_id: {result['structuredContent']['score_id']}" in message and "Question for the user" in message
    same = app.correct.bars_from_musicxml(READING, 18)
    unchanged = called(address, ROUTES[caller], "correct_bars", score_id="READ18", replacement_bars=same)
    assert "score_id READ18 stays the one to use" in text_of_result(unchanged, caller)
