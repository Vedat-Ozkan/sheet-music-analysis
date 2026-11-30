import asyncio
import hashlib
import time
from pathlib import Path

import anyio

from server import app, measuring

DATA = Path(__file__).parent / "data"
PAGES = [(DATA / name).read_bytes() for name in ("mozart-k545-1-scan.pdf", "chopin-28-4-mutopia.pdf", "bach-chorale-269-verovio-part-names.pdf")]


def job(pdf: bytes, step: str = "layout", area=None) -> tuple[tuple, dict]:
    digest = hashlib.sha256(pdf).hexdigest()
    return (digest, 1, step, *(area or ())), {"key": (digest, 1), "pdf": pdf, "number": 1, "step": step, "clefs": "G,F",
                                              "changes": "", "area": area, "clef": None, "room": app.PICTURE_ROOM}


def test_the_same_step_asked_twice_at_once_is_measured_once_and_waiting_calls_hold_no_thread():
    async def go():
        queue = measuring.Measuring()
        try:
            asked = [queue.made(*job(pdf)) for pdf in PAGES] + [queue.made(*job(PAGES[0]))]
            tasks = [asyncio.create_task(call) for call in asked]
            borrowed = 0
            while not all(task.done() for task in tasks):
                borrowed = max(borrowed, anyio.to_thread.current_default_thread_limiter().borrowed_tokens)
                await asyncio.sleep(0.05)
            return borrowed, await asyncio.gather(*tasks)
        finally:
            queue.worker.stop()

    borrowed, done = asyncio.run(go())
    assert borrowed == 1
    assert done[0] is done[3]
    assert len({id(each) for each in done}) == 3 and all(each.made[1] for each in done)


def test_a_hand_in_s_picture_check_goes_before_queued_pictures():
    async def go():
        queue = measuring.Measuring()
        try:
            pictures = [asyncio.create_task(queue.made(*job(pdf))) for pdf in PAGES]
            await asyncio.sleep(0.5)
            checked = await queue.first(time.monotonic)
            return checked, await asyncio.gather(*pictures)
        finally:
            queue.worker.stop()

    checked, done = asyncio.run(go())
    assert done[0].ended <= checked < done[1].started < done[2].started


def test_more_than_the_wait_can_serve_is_answered_at_once_and_a_stopped_tool_is_a_plain_answer(monkeypatch):
    async def go():
        queue = measuring.Measuring()
        try:
            running = asyncio.create_task(queue.made(*job(PAGES[0])))
            await asyncio.sleep(0.5)
            queue.estimates["layout"] = 2 * measuring.WAIT_SECONDS
            queue.ends_about = time.monotonic() + 2 * measuring.WAIT_SECONDS
            started = time.monotonic()
            try:
                await queue.made(*job(PAGES[1]))
                busy = None
            except measuring.Busy as refused:
                busy = (refused.seconds, time.monotonic() - started)
            await running
            monkeypatch.setattr(measuring, "JOB_SECONDS", 0.01)
            stopped = await queue.made(*job(PAGES[2]))
            return busy, stopped, job(PAGES[2])[0] in queue.kept
        finally:
            queue.worker.stop()

    busy, stopped, kept = asyncio.run(go())
    assert busy[0] > measuring.WAIT_SECONDS and busy[1] < 0.1
    assert stopped.made == (measuring.TIMED_OUT, []) and not kept


def test_a_printed_list_longer_than_one_result_holds_is_delivered_in_parts_beside_pictures_that_stay_inside():
    async def go():
        queue = measuring.Measuring()
        try:
            return (await queue.made(*job(PAGES[1], "labels"))).made
        finally:
            queue.worker.stop()

    text, pictures = asyncio.run(go())
    for long_text, shown in ((text * 30, pictures), (text * 30, pictures[:2]), (text * 30, [])):
        results, number, delivered = [], 1, []
        while not (result := app.look_result(1, "labels", number, long_text, shown)).is_error:
            results.append(result)
            number += 1
        for result in results:
            assert len(result.model_dump_json(by_alias=True, exclude_none=True)) <= app.CLAUDE_RESULT_CHARS
            said = result.content[-1].text.splitlines()
            delivered += said[2:] if said[1].startswith("Printed list, part") else []
        assert len(results) >= len(shown) and sum(result.content[0].type == "image" for result in results) == len(shown)
        assert delivered == long_text.splitlines()


def test_the_kept_worker_outlives_the_thread_that_ran_its_first_job_and_keeps_its_page():
    async def go():
        queue = measuring.Measuring()
        try:
            first = await queue.made(*job(PAGES[1]))
            worker = queue.worker.process.pid
            await asyncio.gather(*(anyio.to_thread.run_sync(time.sleep, 0.5) for _ in range(3)))
            await asyncio.sleep(12)
            await anyio.to_thread.run_sync(time.sleep, 0.1)
            await asyncio.sleep(1)
            alive = queue.worker.process.poll() is None
            zoom = await queue.made(*job(PAGES[1], "zoom", [400, 800, 400, 700]))
            return alive, queue.worker.process.pid == worker, zoom.ended - zoom.started, first.ended - first.started
        finally:
            queue.worker.stop()

    alive, same, zooming, measuring_the_page = asyncio.run(go())
    assert alive and same and zooming < measuring_the_page / 2
