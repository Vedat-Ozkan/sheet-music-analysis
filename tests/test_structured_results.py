import asyncio

from server import app
from tests import test_chatgpt_flow
from tests.test_careful_question import as_person, read, reading_id
from tests.test_chatgpt_flow import ATTACHED, PDF, call
from tests.test_correct_flow import READING, replacement

server = test_chatgpt_flow.server


def text_of_structured_data(result):
    [text] = [part.text for part in result.content if part.type == "text"]
    assert result.structured_content["message"] == text
    return result.structured_content["message"]


def test_the_chooser_card_result_names_its_id_and_note_in_its_structured_data(server):
    result = call("choose_score", {})
    message = text_of_structured_data(result)
    assert f"{result.structured_content['upload_id']} is the pdf_id for read_fetched_pdf" in message
    assert "Note for the user" in message


def test_the_question_about_a_fetched_pdf_gives_its_reading_id_in_its_structured_data(server, monkeypatch):
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", {"other"})
    server.put("scores/AAA.pdf", PDF)
    result = read(pdf_id="AAA")
    message = text_of_structured_data(result)
    assert "Question for the user" in message
    assert server.get(app.reading_key(reading_id(result))) and "careful_reading with the reading id" in message
    assert result.structured_content["status"] == app.QUESTION_STATUS


def test_a_busy_reading_says_in_its_structured_data_what_its_text_says(server, monkeypatch):
    async def locked():
        async with app.pdf_lock:
            return await app.mcp.call_tool("read_pdf", ATTACHED)

    result = asyncio.run(locked())
    assert text_of_structured_data(result) == app.BUSY_MESSAGE


def test_a_failure_shown_in_the_card_says_in_its_structured_data_what_its_text_says(server, monkeypatch):
    def crash(data):
        raise RuntimeError("injected")

    monkeypatch.setattr(app.pdf_reader, "read_pdf", crash)
    monkeypatch.setattr(app, "platform", lambda ctx: "chatgpt")
    result = call("read_pdf", ATTACHED)
    assert result.meta["report"]["reference"] in text_of_structured_data(result)


def test_a_quick_reading_gives_its_score_id_and_note_in_its_structured_data(server):
    server.put("scores/AAA.pdf", PDF)
    result = call("read_fetched_pdf", {"pdf_id": "AAA"})
    message = text_of_structured_data(result)
    score_id = message.split("score_id: ")[1].split()[0]
    assert server.get(f"scores/{score_id}") and "Note for the user" in message
    assert message.endswith(f"score_id {score_id} is ready for draft_analysis.")


def test_a_drawn_analysis_says_in_its_structured_data_what_its_text_says_and_which_marks_it_left_out(server):
    server.put("scores/READ18", READING.read_bytes())
    marks = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"},
             {"type": "harmony", "at": {"measure": 99, "beat": 1}, "label": "V"}]
    result = call("render_analysis", {"score_id": "READ18", "annotations": {"annotations": marks}, "measure_range": "1-4"})
    assert "annotations[1] (harmony): Measure 99 does not exist" in text_of_structured_data(result)


def test_the_player_result_says_in_its_structured_data_what_its_text_says(server):
    server.put("scores/READ18", READING.read_bytes())
    result = call("play", {"score_id": "READ18", "measure_range": "1-4"})
    assert "player" in text_of_structured_data(result)


def test_a_correction_gives_its_new_score_id_and_question_in_its_structured_data(server):
    server.put("scores/READ18", READING.read_bytes())
    result = call("correct_bars", {"score_id": "READ18", "replacement_bars": replacement()})
    message = text_of_structured_data(result)
    assert f"score_id: {result.structured_content['score_id']}" in message and "Question for the user" in message
    same = app.correct.bars_from_musicxml(READING.read_bytes(), 18)
    unchanged = call("correct_bars", {"score_id": "READ18", "replacement_bars": same})
    assert "score_id READ18 stays the one to use" in text_of_structured_data(unchanged)
