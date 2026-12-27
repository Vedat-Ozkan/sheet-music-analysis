import hashlib
import io
import json
import re
import threading
import time
import zipfile
from pathlib import Path

import anyio
import pikepdf
from mcp.client.client import Client
from PIL import Image

from engine import output_checks
from engine import read_pdf as pdf_reader
from server import app

DATA = Path(__file__).parent / "data"
PDF = (DATA / "chopin-28-4-mutopia.pdf").read_bytes()
READING = (DATA / "chopin_prelude_op28_no4_reading.musicxml").read_bytes()
ATTACHED = {"pdf_file": {"download_url": "https://example.com/score.pdf", "file_id": "file-1"}}


def slow_reader(monkeypatch, tmp_path, seconds):
    reads = []

    def read(data):
        reads.append(threading.get_ident())
        time.sleep(seconds)
        return pdf_reader.PdfReading(READING, 1, False, [], [{"setting": 0, "outcome": "done"}])

    async def download(url):
        return PDF

    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "download", download)
    monkeypatch.setattr(app.pdf_reader, "read_pdf", read)
    return reads


def call_twice(second_after):
    results = {}

    async def both():
        async with Client(app.mcp) as first, Client(app.mcp) as second:
            async def call(name, client, delay):
                await anyio.sleep(delay)
                results[name] = await client.call_tool("read_pdf", ATTACHED)

            async with anyio.create_task_group() as group:
                group.start_soon(call, "first", first, 0)
                group.start_soon(call, "second", second, second_after)

    anyio.run(both)
    return results


def text_of(result):
    return " ".join(part.text for part in result.content if part.type == "text")


READER_BEFORE_PRINTED_NUMBERS = "5.11.0-sma.9-best2-tuplet-rests-eight-leland-ocr-r9-page-size-marks-thin-beams-fingering"


def test_a_reading_stored_before_bars_took_their_printed_numbers_is_not_served(monkeypatch, tmp_path):
    reads = slow_reader(monkeypatch, tmp_path, 0)
    stored = {"score_id": "BEFOREN", "pages": 3, "of_pages": 3, "scan": False, "measures": "1 to 25", "bars": 25, "notice": "",
              "image_url": "", "pdf_url": "", "page_images": []}
    app.store.put(f"scores/pdf-card-{READER_BEFORE_PRINTED_NUMBERS}-{hashlib.sha256(PDF).hexdigest()}.json", json.dumps(stored).encode())

    async def read():
        async with Client(app.mcp) as client:
            return await client.call_tool("read_pdf", ATTACHED)

    result = anyio.run(read)
    assert len(reads) == 1 and "BEFOREN" not in text_of(result)


def test_a_repeat_of_the_same_pdf_waits_for_the_reading_already_running(monkeypatch, tmp_path):
    reads = slow_reader(monkeypatch, tmp_path, 2)
    results = call_twice(0.5)
    assert len(reads) == 1
    for result in results.values():
        assert not result.is_error and "score_id:" in text_of(result)


def test_the_call_that_starts_a_read_stays_for_it_and_a_repeat_is_told_it_is_still_being_read(monkeypatch, tmp_path):
    reads = slow_reader(monkeypatch, tmp_path, 3)
    monkeypatch.setattr(app, "SAME_FILE_WAIT", 1)
    results = call_twice(0.5)
    assert len(reads) == 1
    assert "score_id:" in text_of(results["first"])
    assert not results["second"].is_error and "still being read" in text_of(results["second"])
    assert "up to about 10 minutes." in text_of(results["second"])
    assert re.fullmatch(r"Still reading your score: \d+ s so far\. What I read appears next, then the analysis\.",
                        results["second"].structured_content["status"])


def test_a_read_carries_on_when_the_call_that_started_it_is_cancelled(monkeypatch, tmp_path):
    reads = slow_reader(monkeypatch, tmp_path, 2)

    async def cancel_then_resend():
        async with Client(app.mcp) as client:
            with anyio.move_on_after(0.5):
                await client.call_tool("read_pdf", ATTACHED)
            return await client.call_tool("read_pdf", ATTACHED)

    result = anyio.run(cancel_then_resend)
    assert len(reads) == 1
    assert not result.is_error and "score_id:" in text_of(result)


def test_a_pdf_read_once_comes_back_from_the_saved_card(monkeypatch, tmp_path):
    reads = slow_reader(monkeypatch, tmp_path, 0)

    async def call():
        async with Client(app.mcp) as client:
            return await client.call_tool("read_pdf", ATTACHED)

    first = anyio.run(call)
    monkeypatch.setattr(app, "read_pdf_card", None)
    second = anyio.run(call)
    assert len(reads) == 1
    assert text_of(first) == text_of(second)


def test_a_call_on_the_other_machine_waits_for_that_machines_reading(monkeypatch, tmp_path):
    reads = slow_reader(monkeypatch, tmp_path, 0)

    async def call():
        async with Client(app.mcp) as client:
            return await client.call_tool("read_pdf", ATTACHED)

    first = anyio.run(call)
    card_key = next(key for key in (p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*"))
                    if "pdf-card-" in key)
    card = app.store.get(card_key)
    app.store.delete(card_key)
    app.store.put(app.marker_of(card_key), json.dumps({"token": "other", "started": time.time()}).encode())
    monkeypatch.setattr(app, "POLL_SECONDS", 0.2)

    async def other_machine_finishes_then_call():
        async def finish():
            await anyio.sleep(1)
            app.store.put(card_key, card)

        async with anyio.create_task_group() as group:
            group.start_soon(finish)
            result = await call()
        return result

    second = anyio.run(other_machine_finishes_then_call)
    assert len(reads) == 1
    assert text_of(first) == text_of(second)


def test_a_marker_left_by_a_machine_that_stopped_is_taken_over(monkeypatch, tmp_path):
    reads = slow_reader(monkeypatch, tmp_path, 0)
    digest = __import__("hashlib").sha256(PDF).hexdigest()
    card_key = f"scores/pdf-card-{pdf_reader.READER}-{digest}.json"
    app.store.put(app.marker_of(card_key), json.dumps({"token": "gone", "started": time.time() - 3600}).encode())

    async def call():
        async with Client(app.mcp) as client:
            return await client.call_tool("read_pdf", ATTACHED)

    result = anyio.run(call)
    assert len(reads) == 1 and "score_id:" in text_of(result)
    assert app.store.get(app.marker_of(card_key)) is None


def test_a_marker_older_than_the_longest_reading_is_not_believed(monkeypatch, tmp_path):
    reads = slow_reader(monkeypatch, tmp_path, 0)
    monkeypatch.setattr(app, "SAME_FILE_WAIT", 0.2)
    digest = __import__("hashlib").sha256(PDF).hexdigest()
    card_key = f"scores/pdf-card-{pdf_reader.READER}-{digest}.json"
    died = time.time() - app.READ_MINUTES * 60 - 30
    app.store.put(app.marker_of(card_key), json.dumps({"token": "gone", "started": died}).encode())

    async def call():
        async with Client(app.mcp) as client:
            return await client.call_tool("read_pdf", ATTACHED)

    result = anyio.run(call)
    assert len(reads) == 1 and "score_id:" in text_of(result)


def reading_card(monkeypatch, tmp_path, musicxml):
    async def download(url):
        return PDF

    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "download", download)
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda data: pdf_reader.PdfReading(musicxml, 6, False, [], []))

    async def call():
        async with Client(app.mcp) as client:
            return await client.call_tool("read_pdf", ATTACHED)

    return anyio.run(call)


def stored(url):
    return app.store.get("files/" + url.rsplit("/", 1)[1])


def test_the_reading_card_of_a_long_score_shows_two_pages_and_the_pdf_has_them_all(monkeypatch, tmp_path):
    from music21 import corpus
    archive = zipfile.ZipFile(corpus.getWork("beethoven/opus59no1/movement1"))
    musicxml = next(archive.read(name) for name in archive.namelist() if not name.startswith("META-INF"))
    result = reading_card(monkeypatch, tmp_path, musicxml)
    data = result.structured_content
    assert len([part for part in result.content if part.type == "image"]) == app.CARD_PAGES
    image = Image.open(io.BytesIO(stored(data["image_url"])))
    assert image.height < 2.5 * image.width
    assert len(pikepdf.open(io.BytesIO(stored(data["pdf_url"]))).pages) > app.CARD_PAGES
    assert "first 2 pages" in data["caption"]
    assert "download the PDF to check the rest" in text_of(result)


def test_the_reading_card_of_a_short_score_shows_every_bar(monkeypatch, tmp_path):
    result = reading_card(monkeypatch, tmp_path, READING)
    assert result.structured_content["caption"] == "What I read from your score, every bar"
    assert "download the PDF" not in text_of(result)


def test_the_reading_cards_pdf_is_printed_by_the_same_path_as_an_analysis_with_its_page_check(monkeypatch, tmp_path):
    checked = []
    monkeypatch.setattr(output_checks, "report", lambda rule, pages, *_: rule == output_checks.SYSTEM_INSIDE_PAGE and checked.append((rule, pages)))
    result = reading_card(monkeypatch, tmp_path, READING)
    assert checked == [(output_checks.SYSTEM_INSIDE_PAGE, [])]
    printed = pikepdf.open(io.BytesIO(stored(result.structured_content["pdf_url"])))
    assert [round(float(value)) for value in printed.pages[0].mediabox] == [0, 0, 612, 792]


def waiter_outcome(monkeypatch, tmp_path, capsys, failure_error, text):
    slow_reader(monkeypatch, tmp_path, 0)
    digest = __import__("hashlib").sha256(PDF).hexdigest()
    card_key = f"scores/pdf-card-{pdf_reader.READER}-{digest}.json"
    started = time.time() - 5
    app.store.put(app.marker_of(card_key), json.dumps({"token": "other", "started": started}).encode())
    app.store.put(app.failure_of(card_key), json.dumps({"at": time.time(), "error": failure_error, "text": text}).encode())

    async def call():
        async with Client(app.mcp) as client:
            return await client.call_tool("read_pdf", ATTACHED)

    result = anyio.run(call)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    return result, next(line for line in lines if line.get("tool") == "read_pdf" and "outcome" in line)


def test_a_busy_reading_on_the_other_machine_is_logged_as_busy(monkeypatch, tmp_path, capsys):
    result, line = waiter_outcome(monkeypatch, tmp_path, capsys, "busy", app.BUSY_MESSAGE)
    assert text_of(result) == app.BUSY_MESSAGE
    assert result.is_error and result.structured_content["status"] == app.BUSY_STATUS
    assert line["outcome"] == "busy"


def test_a_limit_on_the_other_machine_is_logged_as_a_limit(monkeypatch, tmp_path, capsys):
    result, line = waiter_outcome(monkeypatch, tmp_path, capsys, "limit", app.with_reset(app.LIMIT_MESSAGE))
    assert text_of(result) == app.with_reset(app.LIMIT_MESSAGE)
    assert line["outcome"] == "limit"


def test_a_failed_reading_on_the_other_machine_stays_a_user_error(monkeypatch, tmp_path, capsys):
    result, line = waiter_outcome(monkeypatch, tmp_path, capsys, "ReadError", "No music could be read from this PDF")
    assert line["outcome"] == "user_error"


def test_an_unread_pdf_on_the_other_machine_shows_its_card_and_stays_a_user_error(monkeypatch, tmp_path, capsys):
    slow_reader(monkeypatch, tmp_path, 0)

    def unreadable(data):
        raise pdf_reader.ReadError("Reading this PDF took too long", [{"setting": 0, "outcome": "timeout"}])

    monkeypatch.setattr(app.pdf_reader, "read_pdf", unreadable)

    async def call():
        async with Client(app.mcp) as client:
            return await client.call_tool("read_pdf", ATTACHED)

    first = anyio.run(call)
    digest = __import__("hashlib").sha256(PDF).hexdigest()
    card_key = f"scores/pdf-card-{pdf_reader.READER}-{digest}.json"
    app.store.put(app.marker_of(card_key), json.dumps({"token": "other", "started": time.time() - 60}).encode())
    capsys.readouterr()
    waiter = anyio.run(call)
    line = next(json.loads(line) for line in capsys.readouterr().out.splitlines()
                if line.startswith("{") and json.loads(line).get("tool") == "read_pdf")
    assert not waiter.is_error and waiter.meta["report"] == first.meta["report"]
    assert text_of(waiter) == text_of(first)
    assert line["outcome"] == "user_error" and line["other_machine"]
