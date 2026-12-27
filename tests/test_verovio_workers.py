import asyncio
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from contextlib import contextmanager
from functools import partial
from pathlib import Path

import anyio
import pytest
from mcp.client.client import Client
from starlette.requests import Request

from engine import read_pdf as pdf_reader
from engine import jobs, render, verovio_workers
from server import app
from server.measuring import Measuring
from tests import open_doors
from tests.test_damaged_files import TYPED, UNREADABLE_NUMBERS, note, score_of
from tests.test_server_process import running_server

DATA = Path(__file__).parent / "data"
CRASH = (DATA / "verovio-crashes/chaminade-l-absente-bar-46.musicxml").read_bytes()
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


def test_a_draft_asked_for_during_a_long_drawing_does_not_wait_for_it(pool, store):
    finished = []

    async def both():
        async with Client(app.mcp) as drawing, Client(app.mcp) as drafting:
            async def ask(client, name, arguments, wait):
                await anyio.sleep(wait)
                result = await client.call_tool(name, arguments)
                finished.append((name, result.is_error))

            async with anyio.create_task_group() as group:
                group.start_soon(ask, drawing, "render_analysis", {"score_id": "BALLADE", "annotations": ONE_MARK}, 0)
                group.start_soon(ask, drafting, "draft_analysis", {"score_id": "CHORALE"}, 1)

    anyio.run(both)
    assert finished == [("draft_analysis", False), ("render_analysis", False)]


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


class KilledAsItLoads:
    def __init__(self, worker):
        self.process, self.replies = worker.process, worker.replies
        self.poll, self.close = worker.replies.poll, worker.replies.close

    def recv(self):
        if (answer := self.replies.recv()) == ("engraver", "loadData"):
            self.process.kill()
        return answer


@pytest.mark.parametrize("stopped", ["killed from outside", "over the time limit"])
def test_a_load_that_we_stopped_or_that_was_killed_from_outside_stays_our_fault(pool, store, monkeypatch, stopped):
    if stopped == "over the time limit":
        monkeypatch.setattr(verovio_workers, "CALL_SECONDS", 0.05)
    else:
        for worker in pool.workers:
            worker.replies = KilledAsItLoads(worker)
    assert text_of(call("draft_analysis", {"score_id": "BALLADE"})).startswith("Something went wrong on our side")


@contextmanager
def drawing_request():
    token = verovio_workers.current.set(verovio_workers.Request(app.DRAWING_WAIT))
    try:
        yield
    finally:
        verovio_workers.current.get().release()
        verovio_workers.current.reset(token)


@pytest.mark.parametrize("limit, seconds", [("CALL_SECONDS", 0.05), ("JOB_SECONDS", 2)])
def test_a_drawing_over_a_time_limit_is_stopped_and_the_same_request_goes_on_with_a_fresh_worker(pool, monkeypatch, limit, seconds):
    before = pids(pool)
    with drawing_request():
        with monkeypatch.context() as limited, pytest.raises(verovio_workers.VerovioFailed) as stopped:
            limited.setattr(verovio_workers, limit, seconds)
            verovio_workers.run(jobs.worksheet, BALLADE, None, False)
        assert f"took over {seconds} s" in stopped.value.reason
        assert verovio_workers.run(jobs.worksheet, CHORALE, None, False).startswith(b"%PDF")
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
    assert refused.is_error and text_of(refused) == app.BUSY_FILE_KEPT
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
    assert finished["third"].is_error and text_of(finished["third"]) == app.BUSY_FILE_KEPT
    assert not finished["first"].is_error and not finished["second"].is_error
    assert len(pool.free) == 2 and not pool.queue

def test_a_worksheet_opened_while_every_worker_stays_taken_gets_the_busy_answer(pool, store, monkeypatch, capsys):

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


def test_careful_readings_that_wait_for_the_page_to_be_measured_leave_the_drawing_workers_to_others(pool, store, monkeypatch):
    monkeypatch.setattr(app, "DRAWING_WAIT", 1)
    monkeypatch.setattr(app, "measuring", Measuring())
    page = (DATA / "careful/picture/chopin-28-4.n1").read_text()
    store.put(app.printed_key("CHOPIN"), PDF)
    store.put(app.reading_key("READING"), json.dumps({"pages": 1, "pdf_digest": "CHOPIN"}).encode())
    finished = {}

    async def ask(name, tool, **arguments):
        async with Client(app.mcp) as client:
            finished[name] = await client.call_tool(tool, arguments)

    async def go():
        places = len(app.measuring.workers)
        await app.measuring.turn.take(first=True, places=places)
        async with anyio.create_task_group() as group:
            for name in ("first", "second"):
                group.start_soon(partial(ask, name, "use_careful_reading", score_id="READING", pages=[page]))
            with anyio.fail_after(60):
                while len(app.measuring.turn.first) < 2:
                    await anyio.sleep(0.05)
            await ask("play", "play", score_id="CHORALE", measure_range="1-2")
            app.measuring.turn.give(places)

    anyio.run(go)
    assert not finished["play"].is_error, text_of(finished["play"])
    assert all("The careful reading is stored" in text_of(finished[name]) for name in ("first", "second"))
    assert len(pool.free) == 2 and not pool.queue


def test_a_download_is_not_held_up_by_another_that_is_still_being_made_and_the_same_one_is_made_once(pool, store, monkeypatch):
    monkeypatch.setattr(app, "DRAWING_WAIT", 1)
    worksheet, _ = app.publish_made_when_opened(BALLADE, None, False, "")
    _, midi = app.publish_made_when_opened(CHORALE, None, False, "")
    finished, made = [], []
    made_when_opened = app.made_when_opened

    async def noted(name):
        made.append(name)
        return await made_when_opened(name)

    monkeypatch.setattr(app, "made_when_opened", noted)

    async def opened(url):
        name = url.rsplit("/", 1)[1]
        answer = await app.files(Request({"type": "http", "method": "GET", "path_params": {"name": name}, "headers": []}))
        finished.append((name.rsplit(".", 1)[1], answer.status_code))

    async def go():
        async with anyio.create_task_group() as group:
            for url in (worksheet, worksheet):
                group.start_soon(opened, url)
            await anyio.sleep(0.5)
            group.start_soon(opened, midi)

    anyio.run(go)
    assert finished == [("mid", 200), ("pdf", 200), ("pdf", 200)]
    assert len(made) == 2 and not app.files_being_made


def test_a_crash_is_a_failure_and_the_same_request_goes_on_with_a_fresh_worker(pool):
    with drawing_request():
        with pytest.raises(verovio_workers.VerovioFailed) as failed:
            verovio_workers.run(jobs.score_index, CRASH)
        assert failed.value.crashed_in == "loadData"
        assert verovio_workers.run(jobs.score_index, CHORALE).measures
    assert len(pool.free) == 2


def test_a_question_from_a_worker_is_asked_as_the_server_itself_asks_it(pool, store, monkeypatch):
    asking = {"score_id": "CHORALE", "student_analysis": "m99 C: I"}
    from_a_worker = text_of(call("draft_analysis", asking))
    monkeypatch.setattr(verovio_workers, "pool", None)
    monkeypatch.setattr(render, "new_index", render.local_index)
    assert "Which bar did you mean for I?" in from_a_worker and from_a_worker == text_of(call("draft_analysis", asking))


def test_a_section_that_fails_in_a_worker_is_in_the_log_even_when_the_call_ends_in_a_question(pool, store, monkeypatch, capsys):
    monkeypatch.setattr(app.jobs, "draft", open_doors.draft_without_part_writing)
    assert "Which bar did you mean" in text_of(call("draft_analysis", {"score_id": "CHORALE", "student_analysis": "m99 C: I"}))
    line = [line for line in logged(capsys) if line.get("tool") == "draft_analysis"][-1]
    assert (line["outcome"], line["section_error"]) == ("degraded", "part_writing: TypeError")
    assert "TypeError" in line["stack_trace"] and {"parse", "build"} <= line["timings_ms"].keys()


DAMAGED = {
    "a length that is never worked out": ("draft_analysis", UNREADABLE_NUMBERS["a note's length"], "draft took over 20 s"),
    "a bar the engraver never finishes": ("draft_analysis", score_of(note() * 20_000), "loadData took over 3 s"),
    "an entry that is never read": ("draft_from_notes", TYPED + "." * 100_000 + "X", "checks_of_notes took over 20 s"),
}


@pytest.mark.parametrize("damage", DAMAGED)
def test_a_damaged_file_that_no_check_stops_ends_at_the_time_limit_and_the_next_call_is_right(pool, store, monkeypatch, capsys, damage):
    tool, given, reason = DAMAGED[damage]
    store.put("scores/DAMAGED", given if tool == "draft_analysis" else b"")
    healthy = text_of(call("draft_analysis", {"score_id": "CHORALE"}))
    with monkeypatch.context() as opened:
        opened.setattr(app.jobs, "draft", open_doors.draft)
        opened.setattr(app.jobs, "checks_of_notes", open_doors.checks_of_notes)
        opened.setattr(verovio_workers, "JOB_SECONDS", 20)
        opened.setattr(verovio_workers, "CALL_SECONDS", 3)
        started = time.monotonic()
        said = call(tool, {"score_id": "DAMAGED"} if tool == "draft_analysis" else {"notes": given})
        assert time.monotonic() - started < 23
    line = [line for line in logged(capsys) if line.get("tool") == tool][-1]
    assert line["verovio"] == reason
    assert text_of(said) == app.OUR_ERROR_MESSAGE.format(reference=line["reference"])
    assert text_of(call("draft_analysis", {"score_id": "CHORALE"})) == healthy
    assert len(pool.free) == 2


def test_a_drawing_whose_call_is_cancelled_is_stopped_at_once_and_its_worker_replaced(pool, store, caplog):
    async def cancelled():
        async with Client(app.mcp) as client:
            with anyio.move_on_after(4):
                await client.call_tool("render_analysis", {"score_id": "BALLADE", "annotations": ONE_MARK})
        ended = time.monotonic()
        while len(pool.free) < 2:
            await anyio.sleep(0.05)
        return time.monotonic() - ended

    before = pids(pool)
    assert anyio.run(cancelled) < 3
    [said] = [record.message for record in caplog.records if record.name == "engine.verovio_workers"]
    assert "stopped: given up in " in said
    assert len(set(before) & set(pids(pool))) == 1
    assert not call("render_analysis", {"score_id": "CHORALE", "annotations": ONE_MARK}).is_error


def test_a_worker_started_from_a_passing_thread_outlives_that_thread(pool):
    pool.free[-1].process.kill()
    pool.free[-1].process.wait()
    replacing = threading.Thread(target=lambda: pool.give_back(pool.take(1)))
    replacing.start()
    replacing.join()
    with drawing_request():
        worker = verovio_workers.current.get().claim()
        assert verovio_workers.run(jobs.score_index, CHORALE).measures
        assert verovio_workers.current.get().claim() is worker


BUSY_SERVER = """
import threading, time
from engine import verovio_workers
from tests import open_doors
from tests.test_damaged_files import UNREADABLE_NUMBERS
pool = verovio_workers.start()
request = verovio_workers.Request(1)
threading.Thread(target=request.run, args=(open_doors.draft, (UNREADABLE_NUMBERS["a note's length"], "X", None)), daemon=True).start()
time.sleep(3)
print(*(worker.process.pid for worker in pool.workers), flush=True)
time.sleep(60)
"""


def test_no_worker_outlives_a_server_that_is_killed_in_the_middle_of_a_job():
    server = subprocess.Popen([sys.executable, "-c", BUSY_SERVER], stdout=subprocess.PIPE, text=True)
    workers = [Path(f"/proc/{pid}/stat") for pid in server.stdout.readline().split()]
    assert len(workers) == 2 and all(worker.exists() for worker in workers)
    server.kill()
    server.wait()
    time.sleep(1)
    assert not [worker for worker in workers if worker.exists() and worker.read_text().rsplit(")", 1)[1].split()[0] != "Z"]


def test_a_job_over_the_memory_limit_is_stopped_and_the_next_one_is_done(pool):
    with drawing_request():
        with pytest.raises(verovio_workers.VerovioFailed, match="fill_memory took over .* bytes of memory"):
            verovio_workers.run(open_doors.fill_memory)
        assert verovio_workers.run(jobs.worksheet, CHORALE, None, False).startswith(b"%PDF")
    assert len(pool.free) == 2


def test_a_worker_gives_back_the_memory_of_a_large_drawing_and_keeps_the_score(pool, store, capsys):
    assert not call("render_analysis", {"score_id": "CHORALE", "annotations": ONE_MARK}).is_error
    before, after_a_small_score = pids(pool), pool.free[-1].memory()
    assert not call("render_analysis", {"score_id": "BALLADE", "annotations": ONE_MARK}).is_error
    assert pids(pool) == before
    assert pool.free[-1].memory() < after_a_small_score + 120_000_000
    assert not call("play", {"score_id": "BALLADE", "measure_range": "1-2"}).is_error
    [_, drawn, played] = [line["timings_ms"] for line in logged(capsys) if line.get("tool") in ("render_analysis", "play")]
    assert played["total"] < drawn["total"] / 5


def test_a_worker_that_still_holds_much_memory_after_its_call_is_replaced_and_the_other_one_is_next(pool, store, monkeypatch, capsys, caplog):
    assert not call("render_analysis", {"score_id": "CHORALE", "annotations": ONE_MARK}).is_error
    before = pids(pool)
    monkeypatch.setattr(verovio_workers, "KEPT_MEMORY", pool.free[-1].memory() + 20_000_000)
    for code in ("CHORALE", "BALLADE"):
        assert not call("render_analysis", {"score_id": code, "annotations": ONE_MARK}).is_error
    [kept] = set(before) & set(pids(pool))
    assert pool.free[-1].process.pid == kept
    [_, small, large] = [line for line in logged(capsys) if line.get("tool") == "render_analysis"]
    assert "worker_replaced_at_mb" not in small
    assert large["worker_replaced_at_mb"] and large["outcome"] == "ok"
    assert not [record for record in caplog.records if record.name == "engine.verovio_workers"]


def test_a_reading_says_in_its_line_that_its_worker_was_replaced(pool, store, monkeypatch, capsys):
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda data: pdf_reader.PdfReading(CHORALE, 1, True))
    monkeypatch.setattr(verovio_workers, "KEPT_MEMORY", 1)
    assert not call("read_pdf", ATTACHED).is_error
    [read] = [line for line in logged(capsys) if line.get("event") == "read_pdf_work"]
    assert read["worker_replaced_at_mb"] and read["outcome"] == "ok"


def no_process(*args, **settings):
    raise BlockingIOError("Resource temporarily unavailable")


@pytest.mark.parametrize("ends", ["after a call", "while it is free"])
def test_a_worker_that_cannot_be_started_keeps_its_place_and_is_started_later(pool, monkeypatch, ends):
    before = pids(pool)
    with monkeypatch.context() as crowded:
        crowded.setattr(verovio_workers.subprocess, "Popen", no_process)
        if ends == "after a call":
            worker = pool.take(1)
            worker.kill()
            pool.give_back(worker)
            assert pool.free[-1] is not worker
        else:
            pool.free[-1].kill()
            with pytest.raises(BlockingIOError):
                pool.take(1)
        assert len(pool.free) == 2 and not pool.queue
    taken = [pool.take(1), pool.take(1)]
    assert len(set(pids(pool)) - set(before)) == 1
    assert all(worker.process.poll() is None for worker in taken)
    for worker in taken:
        pool.give_back(worker)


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
