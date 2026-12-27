from __future__ import annotations

import logging
import os
import resource
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from importlib.util import find_spec
from multiprocessing.connection import Connection
from pathlib import Path

from engine import render
from engine.draft import add_timing
from engine.score import ScoreIndex

WORKERS = 2
CALL_SECONDS = 120
JOB_SECONDS = 900
MEMORY = 3_000_000_000
KEPT_MEMORY = 350_000_000
ROOT = Path(__file__).parent.parent
log = logging.getLogger(__name__)


class VerovioFailed(RuntimeError):
    def __init__(self, reason: str, crashed_in: str | None = None):
        super().__init__(reason)
        self.reason = reason
        self.crashed_in = crashed_in


class WorkersBusy(Exception):
    pass


class _Worker:
    def __init__(self):
        parent_read, child_write = os.pipe()
        child_read, parent_write = os.pipe()
        self.process = subprocess.Popen([sys.executable, "-m", "engine.verovio_runner", str(child_read), str(child_write), str(MEMORY), str(os.getpid())],
                                        pass_fds=(child_read, child_write), cwd=ROOT)
        os.close(child_read)
        os.close(child_write)
        self.replies = Connection(parent_read, writable=False)
        self.requests = Connection(parent_write, readable=False)
        self.given_up = False

    def run(self, job: Callable, args: tuple):
        method, ends = None, time.monotonic() + JOB_SECONDS
        try:
            self.requests.send((job, args))
            while True:
                left = max(ends - time.monotonic(), 0)
                if not self.replies.poll(min(left, CALL_SECONDS) if method else left):
                    raise self.stopped(f"{method or job.__name__} took over {CALL_SECONDS if method and left > CALL_SECONDS else JOB_SECONDS} s")
                kind, answer = self.replies.recv()
                if kind == "done":
                    break
                method = answer
        except (EOFError, OSError):
            self.process.wait()
            if self.given_up:
                raise self.stopped(f"given up in {job.__name__}") from None
            killed = self.process.returncode == -signal.SIGKILL
            raise self.stopped(f"crashed (exit {self.process.returncode}) in {method or job.__name__}", None if killed else method) from None
        result, error, timings, facts, records = answer
        for name, milliseconds in timings.items():
            add_timing(name, milliseconds / 1000)
        add_to_the_call(**facts)
        for record in records:
            logging.getLogger(record.name).handle(record)
        if isinstance(error, MemoryError):
            raise self.stopped(f"{job.__name__} took over {MEMORY:,} bytes of memory")
        if error:
            raise error
        return result

    def memory(self) -> int:
        return int(Path(f"/proc/{self.process.pid}/statm").read_text().split()[1]) * resource.getpagesize()

    def stopped(self, reason: str, crashed_in: str | None = None) -> VerovioFailed:
        self.kill()
        log.warning("Drawing worker %s stopped: %s", self.process.pid, reason)
        return VerovioFailed(reason, crashed_in)

    def kill(self) -> None:
        self.process.kill()
        self.process.wait()

    def close(self) -> None:
        self.kill()
        self.replies.close()
        self.requests.close()


class Request:
    def __init__(self, wait: float):
        self.wait = wait
        self.worker: _Worker | None = None
        self.claiming = threading.Lock()
        self.running = threading.Lock()
        self.released = False

    def claim(self) -> _Worker:
        with self.claiming:
            if self.released:
                raise RuntimeError("A drawing worker was asked for after its request had ended")
            self.worker = pool.running(self.worker) if self.worker else pool.take(self.wait)
            return self.worker

    def run(self, job: Callable, args: tuple):
        with self.running:
            return self.claim().run(job, args)

    def release(self) -> None:
        with self.claiming:
            self.released = True
        self.give_back()

    def give_back(self) -> None:
        with self.claiming:
            worker, self.worker = self.worker, None
        if worker is None:
            return
        if self.running.locked():
            worker.given_up = True
            worker.kill()
        with self.running:
            pool.give_back(worker)


current: ContextVar[Request | None] = ContextVar("verovio_request", default=None)
current_call: ContextVar[dict | None] = ContextVar("current_call", default=None)


def add_to_the_call(**facts) -> None:
    if (call := current_call.get()) is not None:
        call.update(facts)


class Pool:
    def __init__(self, size: int = WORKERS):
        self.turns = threading.Condition()
        self.lasting_thread = ThreadPoolExecutor(1)
        self.workers = [self.started() for _ in range(size)]
        self.free = list(self.workers)
        self.queue: deque[object] = deque()

    def take(self, wait: float) -> _Worker:
        ticket = object()
        with self.turns:
            self.queue.append(ticket)
            try:
                if not self.turns.wait_for(lambda: self.queue[0] is ticket and self.free, wait):
                    raise WorkersBusy(f"no drawing worker came free within {wait} s")
                worker = self.running(self.free[-1])
                self.free.pop()
                return worker
            finally:
                self.queue.remove(ticket)
                self.turns.notify_all()

    def running(self, worker: _Worker) -> _Worker:
        if worker.process.poll() is None:
            return worker
        worker.close()
        self.workers[self.workers.index(worker)] = fresh = self.started()
        return fresh

    def started(self) -> _Worker:
        return self.lasting_thread.submit(_Worker).result()

    def give_back(self, worker: _Worker) -> None:
        if worker.process.poll() is None and (held := worker.memory()) > KEPT_MEMORY:
            add_to_the_call(worker_replaced_at_mb=held // 1_000_000)
            worker.kill()
        used = worker.process.poll() is None
        try:
            worker = self.running(worker)
        except OSError as error:
            log.warning("No new drawing worker: %s", error)
        with self.turns:
            self.free.insert(len(self.free) if used else 0, worker)
            self.turns.notify_all()

    def stop(self) -> None:
        for worker in self.workers:
            worker.close()
        self.lasting_thread.shutdown()


pool: Pool | None = None


def run(job: Callable, *args):
    if pool is None:
        return job(*args)
    request = current.get()
    if request is None:
        raise RuntimeError("A job on a score was given outside a request")
    return request.run(job, args)


def index_in_a_worker(score: bytes) -> ScoreIndex:
    return run(render.score_index, score)


def claim() -> None:
    if pool is not None and (request := current.get()) is not None:
        request.claim()


def give_back() -> None:
    if pool is not None and (request := current.get()) is not None:
        request.give_back()


def start() -> Pool:
    global pool
    pool = Pool()
    render.new_index = index_in_a_worker
    return pool


def library_files() -> list[str]:
    return [str(path) for path in Path(find_spec("verovio").origin).parent.iterdir() if path.is_file()]
