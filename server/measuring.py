from __future__ import annotations

import asyncio
import functools
import os
import socket
import subprocess
import sys
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from multiprocessing.connection import Connection
from pathlib import Path

import anyio

from engine import picture_check

PROCESSES = 2
PAGES_REMEMBERED = 8
WAIT_SECONDS = 60
JOB_SECONDS = 120
KEPT_BYTES = 32_000_000
FIRST_ESTIMATE = 10.0
TIMED_OUT = "The tool took too long on this page and was stopped."
STOPPED = "The tool stopped while working on this page."
ROOT = Path(__file__).parent.parent


class Busy(Exception):
    def __init__(self, seconds: float):
        super().__init__(seconds)
        self.seconds = seconds


@dataclass
class Done:
    made: tuple[str, list[tuple[str, bytes]]]
    started: float
    ended: float


class Turn:
    def __init__(self, places: int):
        self.free = places
        self.first: deque[tuple[asyncio.Future, int]] = deque()
        self.later: deque[tuple[asyncio.Future, int]] = deque()

    async def take(self, first: bool, places: int = 1) -> None:
        if self.free >= places and not self.first and not self.later:
            self.free -= places
            return
        waiting = asyncio.get_running_loop().create_future()
        queue = self.first if first else self.later
        queue.append((waiting, places))
        try:
            await waiting
        except asyncio.CancelledError:
            if waiting.done() and not waiting.cancelled():
                self.give(places)
            elif (waiting, places) in queue:
                queue.remove((waiting, places))
                self.give(0)
            raise

    def give(self, places: int = 1) -> None:
        self.free += places
        for queue in (self.first, self.later):
            while queue:
                waiting, wanted = queue[0]
                if waiting.done():
                    queue.popleft()
                    continue
                if wanted > self.free:
                    return
                queue.popleft()
                self.free -= wanted
                waiting.set_result(None)


class Worker:
    def __init__(self):
        self.process: subprocess.Popen | None = None
        self.connection: Connection | None = None
        self.recent: deque[tuple] = deque(maxlen=PAGES_REMEMBERED)

    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def run(self, job: dict) -> tuple[str, list]:
        try:
            self.connection.send(job)
            if self.connection.poll(JOB_SECONDS):
                return self.connection.recv()
            answer = TIMED_OUT
        except (EOFError, OSError):
            answer = STOPPED
        self.stop()
        return answer, []

    def start(self) -> None:
        ours, theirs = socket.socketpair()
        self.process = subprocess.Popen(
            [sys.executable, "-m", "engine.page_pictures", str(theirs.fileno())], pass_fds=(theirs.fileno(),), cwd=ROOT,
            stdout=subprocess.DEVNULL, preexec_fn=functools.partial(picture_check._dies_with, os.getpid()))
        theirs.close()
        self.connection = Connection(ours.detach())

    def stop(self) -> None:
        self.recent.clear()
        if self.process is not None:
            self.process.kill()
            self.process.wait()
        if self.connection is not None:
            self.connection.close()
        self.process = self.connection = None


class Measuring:
    def __init__(self, processes: int = PROCESSES):
        self.turn = Turn(processes)
        self.workers = [Worker() for _ in range(processes)]
        self.idle = list(self.workers)
        self.kept: OrderedDict[tuple, tuple[str, list]] = OrderedDict()
        self.running: dict[tuple, asyncio.Task] = {}
        self.estimates: dict[str, float] = {}
        self.queued: dict[tuple, float] = {}
        self.ends_about: dict[tuple, float] = {}

    def ahead(self) -> float:
        now = time.monotonic()
        return (sum(max(0.0, end - now) for end in self.ends_about.values()) + sum(self.queued.values())) / len(self.workers)

    def stop(self) -> None:
        for worker in self.workers:
            worker.stop()

    def _worker_for(self, page: tuple) -> Worker:
        worker = next((worker for worker in self.idle if page in worker.recent), self.idle[0])
        self.idle.remove(worker)
        if page in worker.recent:
            worker.recent.remove(page)
        if page is not None:
            worker.recent.append(page)
        return worker

    def estimate(self, step: str) -> float:
        return self.estimates.get(step, FIRST_ESTIMATE)

    async def made(self, key: tuple, job: dict) -> Done:
        if key in self.kept:
            self.kept.move_to_end(key)
            now = time.monotonic()
            return Done(self.kept[key], now, now)
        if key not in self.running:
            if (expected := self.ahead()) > WAIT_SECONDS:
                raise Busy(expected)
            self.running[key] = asyncio.get_running_loop().create_task(self.measure(key, job))
        try:
            return await asyncio.wait_for(asyncio.shield(self.running[key]), WAIT_SECONDS + JOB_SECONDS)
        except TimeoutError:
            raise Busy(self.ahead()) from None

    async def measure(self, key: tuple, job: dict) -> Done:
        self.queued[key] = self.estimate(job["step"])
        try:
            await self.turn.take(first=False)
        finally:
            del self.queued[key]
        started = time.monotonic()
        self.ends_about[key] = started + self.estimate(job["step"])
        worker = self._worker_for(job.get("key"))
        try:
            if not worker.alive():
                worker.start()
            made = await anyio.to_thread.run_sync(worker.run, job)
        finally:
            self.idle.append(worker)
            self.turn.give()
            del self.ends_about[key]
            del self.running[key]
        ended = time.monotonic()
        self.estimates[job["step"]] = 0.7 * self.estimates.get(job["step"], ended - started) + 0.3 * (ended - started)
        if made[0] not in (TIMED_OUT, STOPPED) and job["step"] != "check":
            self.kept[key] = made
        while sum(size(kept) for kept in self.kept.values()) > KEPT_BYTES and len(self.kept) > 1:
            self.kept.popitem(last=False)
        return Done(made, started, ended)

    async def first(self, work, *args):
        await self.turn.take(first=True, places=len(self.workers))
        try:
            return await anyio.to_thread.run_sync(work, *args)
        finally:
            self.turn.give(len(self.workers))


def size(made: tuple[str, list]) -> int:
    text, pictures = made
    return len(text) + sum(len(picture) for _, picture in pictures)
