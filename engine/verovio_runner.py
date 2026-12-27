import ctypes
import importlib
import logging
import resource
import sys
import threading
import traceback
from logging.handlers import QueueHandler
from multiprocessing.connection import Connection
from multiprocessing.reduction import ForkingPickler
from types import SimpleNamespace

from engine import draft, render, verovio_workers
from engine.processes import dies_with


class Engraver:
    calling = threading.Lock()

    def __init__(self, replies: Connection):
        self._replies = replies
        self._toolkit = render.local_toolkit()

    def __getattr__(self, method: str):
        def call(*args):
            with self.calling:
                self._replies.send(("engraver", method))
                try:
                    return getattr(self._toolkit, method)(*args)
                except Exception as error:
                    raise verovio_workers.VerovioFailed(f"{method}: {type(error).__name__}: {error}") from error
                finally:
                    self._replies.send(("engraver", None))

        return call


def return_unused_memory() -> None:
    if trim := getattr(ctypes.CDLL(None), "malloc_trim", None):
        trim(0)


def serve(requests: Connection, replies: Connection) -> None:
    importlib.import_module("engine.jobs")
    render.local_toolkit()
    render.new_toolkit = lambda: Engraver(replies)
    records = []
    logging.basicConfig(level=logging.WARNING, handlers=[QueueHandler(SimpleNamespace(put_nowait=records.append))])
    while True:
        try:
            job, args = requests.recv()
        except EOFError:
            return
        timings, facts = {}, {}
        draft.timings.set(timings)
        verovio_workers.current_call.set(facts)
        try:
            result, error = job(*args), None
        except Exception as failed:
            failed.add_note(traceback.format_exc())
            result, error = None, failed
        answer = ForkingPickler.dumps(("done", (result, error, timings, facts, records)))
        records.clear()
        del job, args, result, error
        return_unused_memory()
        replies.send_bytes(answer)
        del answer


if __name__ == "__main__":
    dies_with(int(sys.argv[4]))
    resource.setrlimit(resource.RLIMIT_AS, (int(sys.argv[3]), int(sys.argv[3])))
    serve(Connection(int(sys.argv[1]), writable=False), Connection(int(sys.argv[2]), readable=False))
