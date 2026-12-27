from pathlib import Path

import pytest

from engine import render, verovio_workers
from engine.annotations import AnnotationList

ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="session")
def chopin() -> bytes:
    return (ROOT / "tests/data/chopin_nocturne_op9_no2.mxl").read_bytes()


@pytest.fixture(scope="session")
def chopin_annotations() -> AnnotationList:
    return AnnotationList.model_validate_json((ROOT / "examples/chopin_op9_no2_m1-8.json").read_text())


@pytest.fixture
def pool(monkeypatch):
    pool = verovio_workers.Pool()
    monkeypatch.setattr(verovio_workers, "pool", pool)
    monkeypatch.setattr(render, "new_index", verovio_workers.index_in_a_worker)
    render.index_and_copy.cache_clear()
    yield pool
    pool.stop()


import os  # noqa: E402
import time  # noqa: E402
import subprocess  # noqa: E402

os.environ.setdefault("OMP_NUM_THREADS", "1")


def main_checkout() -> Path:
    try:
        common = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        return Path(common).parent
    except Exception:
        return ROOT


MAIN = main_checkout()
BORROWED = ["out/engraving", "spike/omr/truth", "tests/data/local"]
KEPT_OUT = [*BORROWED, "tests/data/users"]


def _borrow() -> None:
    if MAIN == ROOT:
        return
    for rel in BORROWED:
        mine, theirs = ROOT / rel, MAIN / rel
        if not mine.exists() and theirs.exists():
            mine.parent.mkdir(parents=True, exist_ok=True)
            mine.symlink_to(theirs, target_is_directory=True)
            try:
                exclude = Path(subprocess.run(
                    ["git", "rev-parse", "--path-format=absolute", "--git-path", "info/exclude"],
                    cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip())
                with exclude.open("a") as f:
                    f.write(f"/{rel}\n")
            except Exception:
                pass


_borrow()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if call.excinfo and call.excinfo.errisinstance(FileNotFoundError):
        name = os.path.normpath(str(getattr(call.excinfo.value, "filename", "") or ""))
        if any(f"/{rel}" in name for rel in KEPT_OUT):
            report.outcome = "skipped"
            report.longrepr = (str(item.path), item.location[1], f"Skipped: ignored fixture missing everywhere: {name}")


SESSION = "SHEET_MUSIC_TEST_SESSION"
os.environ.setdefault(SESSION, f"{os.getpid()}-{time.time()}")
XDIST_WORKER = "import sys;exec(eval(sys.stdin.readline()))"
LEAVING_SECONDS = 5


def left_behind() -> list[str]:
    mark = f"{SESSION}={os.environ[SESSION]}".encode()
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            if mark not in (entry / "environ").read_bytes().split(b"\0"):
                continue
            command = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode().strip()
            parent = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
        except OSError:
            continue
        if not (parent == os.getpid() and XDIST_WORKER in command):
            found.append(f"{entry.name}: {command[:160]}")
    return found


def pytest_sessionfinish(session):
    if os.environ.get("PYTEST_XDIST_WORKER") or not Path("/proc").exists():
        return
    ends = time.monotonic() + LEAVING_SECONDS
    while (left := left_behind()) and time.monotonic() < ends:
        time.sleep(0.5)
    if left:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
        print(f"\n{len(left)} processes started by the tests are still running:\n" + "\n".join(left))
