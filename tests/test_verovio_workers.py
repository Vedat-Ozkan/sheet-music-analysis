import asyncio
import hashlib
import json
import os
import subprocess
import threading
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

import anyio
import pytest
from mcp.client.client import Client

from engine import read_pdf as pdf_reader
from engine import render, verovio_workers
from server import app
from tests.test_server_process import running_server

DATA = Path(__file__).parent / "data"
CRASH = (DATA / "verovio-crashes" / "mozart-k545-1-homr-reading-clef-change.musicxml").read_bytes()
BALLADE = (DATA / "chopin_ballade_op23_pdmx.mxl").read_bytes()
CHORALE = (DATA / "part_writing_bwv64.4.musicxml").read_bytes()
NOCTURNE = (DATA / "chopin_nocturne_op9_no2.mxl").read_bytes()
NOCTURNE_MARKS = json.loads((Path(__file__).parent.parent / "examples/chopin_op9_no2_m1-8.json").read_text())
PDF = (DATA / "chopin-28-4-mutopia.pdf").read_bytes()
AUDIVERIS = os.environ.get("AUDIVERIS", "/opt/audiveris/bin/Audiveris")
ATTACHED = {"pdf_file": {"download_url": "https://example.com/score.pdf", "file_id": "file-1"}}
ONE_MARK = {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "C"}]}
READ_PDF = pdf_reader.read_pdf


@pytest.fixture
def pool(monkeypatch):
    pool = verovio_workers.Pool()
    monkeypatch.setattr(verovio_workers, "pool", pool)
    monkeypatch.setattr(render, "new_toolkit", verovio_workers.toolkit)
    yield pool
    pool.stop()


@pytest.fixture
def store(monkeypatch, tmp_path):
    async def download(url):
        return PDF

    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "download", download)
    app.store.put("scores/BALLADE", BALLADE)
    app.store.put("scores/CHORALE", CHORALE)
    app.store.put("scores/CRASH", CRASH)
    return app.store


def text_of(result):
    return " ".join(part.text for part in result.content if part.type == "text")


def call(name, arguments):
    async def go():
        async with Client(app.mcp) as client:
            return await client.call_tool(name, arguments)

    return anyio.run(go)


def logged(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]


def pids(pool):
    return [worker.process.pid for worker in pool.workers]


def crashing_reader(data, audiveris, setting, leland, deadline, stop):
    return pdf_reader.RawReading(CRASH, [], {"outcome": "done"})


def test_a_reading_that_crashes_the_drawing_is_a_server_error_and_keeps_the_pdf(pool, store, monkeypatch, capsys):
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda data: pdf_reader.PdfReading(CRASH, 1, True))
    before = pids(pool)
    result = call("read_pdf", ATTACHED)
    assert not result.is_error and result.meta["report"]["text"] == app.OUR_ERROR_FOR_CARD
    reference = result.meta["report"]["reference"]
    assert text_of(result) == app.FAILED_CALL + app.OUR_ERROR_MESSAGE.format(reference=reference) + app.CARD_SHOWS_PROBLEM
    digest = hashlib.sha256(PDF).hexdigest()
    assert store.get(f"failed/{digest}.pdf") == PDF
    assert not list(Path(store.folder, "scores").glob("pdf-reading-*"))
    lines = logged(capsys)
    work = [line for line in lines if line.get("event") == "read_pdf_work"][-1]
    assert work["outcome"] == "server_error" and work["verovio"].startswith("crashed")
    assert "VerovioFailed" in work["stack_trace"]
    call_line = [line for line in lines if line.get("tool") == "read_pdf"][-1]
    assert call_line["outcome"] == "server_error" and call_line["reference"] == reference

    drawn = call("render_analysis", {"score_id": "CHORALE", "annotations": ONE_MARK})
    assert not drawn.is_error
    assert len(set(before) & set(pids(pool))) == 1
    assert len(pool.free) == 2


@pytest.mark.parametrize("tool, given", [("draft_analysis", "score_file"), ("read_pdf", "pdf_file")])
def test_a_score_that_crashes_the_drawing_is_kept_and_named_in_the_log(pool, store, monkeypatch, capsys, tool, given):
    async def download(url):
        return CRASH

    async def from_chatgpt():
        async with Client(app.mcp) as client:
            attached = {given: {"download_url": "https://example.com/score.musicxml", "file_id": "file-1"}}
            return await client.call_tool(tool, attached, meta={"openai/subject": "a-person"})

    monkeypatch.setattr(app, "download", download)
    result = anyio.run(from_chatgpt)
    digest = hashlib.sha256(CRASH).hexdigest()
    assert store.get(f"failed/{digest}") == CRASH
    line = [line for line in logged(capsys) if line.get("tool") == tool][-1]
    assert line["outcome"] == "server_error" and line["digest"] == digest and "VerovioFailed" in line["stack_trace"]
    assert line["reference"] in text_of(result)


def test_a_reading_the_drawing_cannot_load_is_a_server_error_not_the_users_mistake(pool, store, monkeypatch, capsys):
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda data: pdf_reader.PdfReading(b"<music/>", 1, True))
    result = call("read_pdf", ATTACHED)
    assert result.meta["report"]["text"] == app.OUR_ERROR_FOR_CARD and "MusicXML" not in text_of(result)
    work = [line for line in logged(capsys) if line.get("event") == "read_pdf_work"][-1]
    assert work["outcome"] == "server_error" and "ScoreError" in work["stack_trace"]


def test_a_crash_in_one_reading_leaves_a_drawing_on_the_other_worker_running(pool, store, monkeypatch):
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda data: READ_PDF(data, raw=crashing_reader))
    finished = {}

    async def both():
        async with Client(app.mcp) as drawing, Client(app.mcp) as reading:
            async def draw():
                finished["drawing"] = await drawing.call_tool("render_analysis", {"score_id": "BALLADE", "annotations": ONE_MARK}), time.monotonic()

            async def read():
                await anyio.sleep(0.5)
                finished["reading"] = await reading.call_tool("read_pdf", ATTACHED), time.monotonic()

            async with anyio.create_task_group() as group:
                group.start_soon(draw)
                group.start_soon(read)

    anyio.run(both)
    (drawn, drawn_at), (read, read_at) = finished["drawing"], finished["reading"]
    assert not read.is_error and text_of(read).startswith(app.UNREAD_PDF + pdf_reader.NOTHING_READ)
    assert read_at < drawn_at
    assert not drawn.is_error and "shown in a card" in text_of(drawn)
    again = call("render_analysis", {"score_id": "CHORALE", "annotations": ONE_MARK})
    assert not again.is_error


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
def test_a_pdf_is_read_with_audiveris_and_drawn_through_the_workers(pool, store, monkeypatch):
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda data: READ_PDF(data, AUDIVERIS))
    result = call("read_pdf", ATTACHED)
    assert not result.is_error and "score_id:" in text_of(result)
    assert len(pool.free) == 2


@pytest.fixture(scope="module")
def server_process(tmp_path_factory):
    folder = tmp_path_factory.mktemp("store")
    (folder / "scores").mkdir()
    (folder / "scores" / "CRASH").write_bytes(CRASH)
    (folder / "scores" / "CHORALE").write_bytes(CHORALE)
    (folder / "scores" / "NOCTURNE").write_bytes(NOCTURNE)
    with running_server(folder) as started:
        yield started


def workers_of(process):
    found = subprocess.run(["pgrep", "-P", str(process.pid)], capture_output=True, text=True).stdout.split()
    return sorted(int(pid) for pid in found)


def test_the_server_starts_two_workers_and_never_loads_the_drawing_library_itself(server_process):
    url, process = server_process
    assert len(workers_of(process)) == 2
    assert "_verovio" not in Path(f"/proc/{process.pid}/maps").read_text()


def test_the_server_survives_a_score_that_crashes_the_drawing_library(server_process):
    url, process = server_process

    async def draw(score_id):
        async with Client(f"{url}/mcp") as client:
            return await client.call_tool("render_analysis", {"score_id": score_id, "annotations": ONE_MARK})

    before = workers_of(process)
    crashed = asyncio.run(draw("CRASH"))
    assert text_of(crashed).startswith(app.FAILED_CALL + "This score could not be drawn")
    drawn = asyncio.run(draw("CHORALE"))
    assert not drawn.is_error and "shown in a card" in text_of(drawn)
    assert process.poll() is None
    after = workers_of(process)
    assert len(after) == 2 and len(set(before) & set(after)) == 1
    assert "_verovio" not in Path(f"/proc/{process.pid}/maps").read_text()


def test_a_score_that_crashes_the_drawing_as_it_is_loaded_is_not_called_our_fault_nor_the_files(pool, store):
    said = text_of(call("draft_analysis", {"score_id": "CRASH"}))
    assert said.startswith("This score could not be drawn: something in it stops the drawing") and "on our side" not in said
    assert "file" not in said and "PDF" not in said


@pytest.mark.parametrize("stopped", ["killed from outside", "over the time limit"])
def test_a_load_that_we_stopped_or_that_was_killed_from_outside_stays_our_fault(pool, store, monkeypatch, stopped):
    answer = verovio_workers._Worker.call

    def stopping(worker, handle, method, args=()):
        if method == "loadData" and stopped == "killed from outside":
            worker.process.kill()
        monkeypatch.setattr(verovio_workers, "CALL_SECONDS", 0.001 if method == "loadData" and stopped == "over the time limit" else 120)
        return answer(worker, handle, method, args)

    monkeypatch.setattr(verovio_workers._Worker, "call", stopping)
    render.score_index.cache_clear()
    assert text_of(call("draft_analysis", {"score_id": "BALLADE"})).startswith("Something went wrong on our side")


def test_a_call_over_the_time_limit_is_stopped_and_the_next_request_gets_a_fresh_worker(pool, monkeypatch):
    before = pids(pool)
    monkeypatch.setattr(verovio_workers, "CALL_SECONDS", 0.05)
    token = verovio_workers.current.set(verovio_workers.Request(app.DRAWING_WAIT))
    with pytest.raises(verovio_workers.VerovioFailed) as stopped:
        render.load_toolkit(BALLADE)
    verovio_workers.current.get().release()
    verovio_workers.current.reset(token)
    assert "took over" in stopped.value.reason
    monkeypatch.setattr(verovio_workers, "CALL_SECONDS", 120)
    token = verovio_workers.current.set(verovio_workers.Request(app.DRAWING_WAIT))
    assert render.engrave(CHORALE).page_count
    verovio_workers.current.get().release()
    verovio_workers.current.reset(token)
    assert len(set(before) & set(pids(pool))) == 1
    assert len(pool.free) == 2


def test_a_worksheet_is_drawn_through_the_workers_when_it_is_first_downloaded(server_process):
    url, process = server_process

    async def draw():
        async with Client(f"{url}/mcp") as client:
            return await client.call_tool("render_analysis", {"score_id": "NOCTURNE", "annotations": NOCTURNE_MARKS,
                                                              "measure_range": "1-8"})

    drawn = asyncio.run(draw())
    assert not drawn.is_error
    with urllib.request.urlopen(drawn.structured_content["worksheet_url"], timeout=120) as response:
        assert response.status == 200 and response.read().startswith(b"%PDF")


def test_three_drawings_sent_together_to_the_server_are_all_drawn(server_process):
    url, process = server_process
    finished = {}

    async def draw(name, score_id):
        async with Client(f"{url}/mcp") as client:
            finished[name] = await client.call_tool("render_analysis", {"score_id": score_id, "annotations": ONE_MARK})

    async def three():
        async with anyio.create_task_group() as group:
            group.start_soon(draw, "first", "NOCTURNE")
            group.start_soon(draw, "second", "NOCTURNE")
            await anyio.sleep(1)
            group.start_soon(draw, "third", "CHORALE")

    anyio.run(three)
    assert len(finished) == 3
    assert all(not result.is_error and "shown in a card" in text_of(result) for result in finished.values())


@contextmanager
def drawing_request():
    token = verovio_workers.current.set(verovio_workers.Request(app.DRAWING_WAIT))
    try:
        yield
    finally:
        verovio_workers.current.get().release()
        verovio_workers.current.reset(token)


def test_requests_that_find_every_worker_taken_are_drawn_in_the_order_they_came(pool, store):
    taken = [pool.take(1), pool.take(1)]
    finished = []

    async def draw(client, name):
        result = await client.call_tool("render_analysis", {"score_id": "CHORALE", "annotations": ONE_MARK})
        finished.append((name, result.is_error))

    async def two():
        async with Client(app.mcp) as first, Client(app.mcp) as second:
            async with anyio.create_task_group() as group:
                group.start_soon(draw, first, "first")
                await anyio.sleep(1)
                group.start_soon(draw, second, "second")
                await anyio.sleep(1)
                assert finished == [] and len(pool.queue) == 2
                pool.give_back(taken.pop())

    anyio.run(two)
    pool.give_back(taken.pop())
    assert finished == [("first", False), ("second", False)]
    assert len(pool.free) == 2 and not pool.queue


def test_a_request_whose_turn_does_not_come_gets_the_busy_answer(pool, store, monkeypatch, capsys):
    monkeypatch.setattr(app, "DRAWING_WAIT", 1)
    taken = [pool.take(1), pool.take(1)]
    refused = call("render_analysis", {"score_id": "CHORALE", "annotations": ONE_MARK})
    for worker in taken:
        pool.give_back(worker)
    assert refused.is_error and text_of(refused) == app.BUSY_MESSAGE
    assert [line for line in logged(capsys) if line.get("tool") == "render_analysis"][-1]["outcome"] == "busy"
    assert not call("render_analysis", {"score_id": "CHORALE", "annotations": ONE_MARK}).is_error
    assert len(pool.free) == 2 and not pool.queue


def test_a_third_request_while_two_ballades_draw_gets_the_busy_answer(pool, store, monkeypatch):
    monkeypatch.setattr(app, "DRAWING_WAIT", 1)
    finished = {}

    async def draw(name, score_id):
        async with Client(app.mcp) as client:
            finished[name] = await client.call_tool("render_analysis", {"score_id": score_id, "annotations": ONE_MARK})

    async def three():
        async with anyio.create_task_group() as group:
            group.start_soon(draw, "first", "BALLADE")
            group.start_soon(draw, "second", "BALLADE")
            await anyio.sleep(2)
            group.start_soon(draw, "third", "CHORALE")

    anyio.run(three)
    assert finished["third"].is_error and text_of(finished["third"]) == app.BUSY_MESSAGE
    assert not finished["first"].is_error and not finished["second"].is_error
    assert len(pool.free) == 2 and not pool.queue

def test_a_worksheet_opened_while_every_worker_stays_taken_gets_the_busy_answer(pool, store, monkeypatch, capsys):
    from starlette.requests import Request

    store.put("scores/NOCTURNE", NOCTURNE)
    drawn = call("render_analysis", {"score_id": "NOCTURNE", "annotations": NOCTURNE_MARKS, "measure_range": "1-8"})
    name = drawn.structured_content["worksheet_url"].rsplit("/", 1)[1]

    def opened():
        return anyio.run(app.files, Request({"type": "http", "method": "GET", "path_params": {"name": name}, "headers": []}))

    monkeypatch.setattr(app, "DRAWING_WAIT", 1)
    taken = [pool.take(1), pool.take(1)]
    refused = opened()
    for worker in taken:
        pool.give_back(worker)
    assert refused.status_code == 503 and refused.headers["Retry-After"] == "60"
    assert refused.body == b"The service is busy right now. Please try again in a minute."
    assert [line for line in logged(capsys) if line.get("event") == "worksheet"] == [{"event": "worksheet", "outcome": "busy"}]
    made = opened()
    assert made.status_code == 200 and made.body.startswith(b"%PDF")

@pytest.mark.parametrize("go_wrong", [lambda: render.engrave(CRASH), lambda: render.new_toolkit().renderToSVG("first")],
                         ids=["crash", "method error"])
def test_a_crash_and_a_drawing_method_error_are_one_failure_and_the_next_request_is_drawn(pool, go_wrong):
    with drawing_request(), pytest.raises(verovio_workers.VerovioFailed) as failed:
        go_wrong()
    assert type(failed.value) is verovio_workers.VerovioFailed and failed.value.reason
    with drawing_request():
        assert render.engrave(CHORALE).page_count
    assert len(pool.free) == 2


def test_a_request_ended_while_its_claim_waits_for_a_worker_gives_that_worker_back(pool):
    taken = [pool.take(1), pool.take(1)]
    request = verovio_workers.Request(5)
    claiming = threading.Thread(target=request.claim)
    claiming.start()
    while not pool.queue:
        time.sleep(0.01)
    ending = threading.Thread(target=request.release)
    ending.start()
    time.sleep(0.2)
    pool.give_back(taken.pop())
    claiming.join(5)
    ending.join(5)
    pool.give_back(taken.pop())
    assert len(pool.free) == 2


def test_a_worker_asked_for_after_its_request_ended_is_refused_and_none_is_taken(pool):
    request = verovio_workers.Request(1)
    request.release()
    with pytest.raises(RuntimeError):
        request.claim()
    assert len(pool.free) == 2
