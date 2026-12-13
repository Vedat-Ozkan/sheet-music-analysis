import asyncio
import hashlib
import io
import multiprocessing
import signal
import subprocess
import sys
import time
import json
import re
from collections import OrderedDict
from pathlib import Path

import pikepdf
import pytest

from engine import page_pictures, picture_check
from server import app

DATA = Path(__file__).parent / "data"
LISTS = DATA / "careful/picture"
FULL_SCAN, LOW_SCAN = DATA / "chopin-op67-joseffy-two-mazurkas-scan.pdf", DATA / "chopin-op67-joseffy-80dpi-scan.pdf"


@pytest.fixture(autouse=True)
def careful_reading_on(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", {"other"})
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))


def text_of(result):
    return next(item.text for item in result.content if item.type == "text")


def careful_id(pdf: bytes) -> str:
    asked = text_of(asyncio.run(app.read_pdf_data(pdf, "other", None, "read_pdf")))
    reading = re.search(r"reading id (\w+)", asked)[1]
    steps = text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": reading})))
    return re.search(r"own score_id \((\w+)\)", steps)[1]


def hand_in(reading: str, name: str):
    return asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": reading, "pages": [(LISTS / f"{name}.n1").read_text()]}))


def reasons(result) -> list[str]:
    return [line[2:] for line in text_of(result).splitlines() if line.startswith("- ")]


@pytest.mark.parametrize("name, pdf, sent_back", [
    ("27nov-medium", FULL_SCAN, [
        "Page 1, system 2: next to your bar 9 the page has 5 note heads that are not in your list; a bar may be missing here. "
        "Look at that stretch again.",
        "Page 1, system 3, bar 12: the page has 4 note heads that are not in your list. Look at that bar again.",
        "Page 1, system 3: next to your bar 14 the page has 7 note heads that are not in your list; a bar may be missing here. "
        "Look at that stretch again."]),
    ("28nov-instant", LOW_SCAN, [
        "Page 1, system 6, bar 30: the page has 10 note heads that are not in your list. Look at that bar again."]),
    ("28nov-medium", FULL_SCAN, [
        "Page 1, system 5, bar 22: the page has 3 note heads that are not in your list. Look at that bar again."]),
    ("chorale-269-first-two-bars-left-out", DATA / "bach-chorale-269-verovio-part-names.pdf", [
        "Page 1, system 1: before your first bar the page has 4 note heads that are not in your list; a bar may be missing at "
        "the start of the page. Look at that stretch again.",
        "Page 1, system 1: next to your bar 3 the page has 10 note heads that are not in your list; a bar may be missing here. "
        "Look at that stretch again."]),
])
def test_a_hand_in_that_disagrees_with_the_printed_page_is_sent_back_with_the_bars_named(name, pdf, sent_back):
    result = hand_in(careful_id(pdf.read_bytes()), name)
    assert "these pages do not agree with the rest of the reading or with the printed page" in text_of(result)
    assert reasons(result) == sent_back


@pytest.mark.parametrize("name, pdf", [("chopin-28-4", DATA / "chopin-28-4-mutopia.pdf"),
                                       ("chorale-269", DATA / "bach-chorale-269-verovio-part-names.pdf")])
def test_a_right_page_is_taken_without_a_doubt(name, pdf, caplog):
    caplog.set_level("WARNING", logger="engine.output_checks")
    result = hand_in(careful_id(pdf.read_bytes()), name)
    assert "score_id: " in text_of(result) and "shaded" not in text_of(result)
    assert caplog.messages == []


@pytest.mark.parametrize("name, pdf, said, shaded", [
    ("28nov-instant", LOW_SCAN, ['On page 1, bar 30 does not match the printed notes, and a second reading did not change that. '
                                 'It is shaded because it may be misread.'], [30]),
    ("28nov-medium", FULL_SCAN, ['On page 1, bar 22 does not match the printed notes, and a second reading did not change that. '
                                 'It is shaded because it may be misread.'], [22]),
    ("27nov-medium", FULL_SCAN, ['On page 1, a bar may be missing next to bars 9 and 14, and a second reading did not change that. '
                                 'Bars 9 and 14 are shaded.',
                                 'On page 1, bar 12 does not match the printed notes, and a second reading did not change that. '
                                 'It is shaded because it may be misread.'], [9, 12, 14]),
    ("chorale-269-first-two-bars-left-out", DATA / "bach-chorale-269-verovio-part-names.pdf", [
        'On page 1, a bar may be missing at the start of the page, and a second reading did not change that. Bar 1 is shaded.',
        'On page 1, a bar may be missing next to bar 1, and a second reading did not change that. Bar 1 is shaded.'], [1]),
])
def test_a_page_handed_in_again_keeps_its_measurement_and_shades_only_the_bars_still_in_doubt(name, pdf, said, shaded):
    data = pdf.read_bytes()
    reading = careful_id(data)
    hand_in(reading, name)
    app.store.put(app.printed_key(hashlib.sha256(data).hexdigest()), b"")
    result = hand_in(reading, name)
    code = text_of(result).split("score_id: ")[1].split()[0]
    assert sorted(re.findall(r'Note for the user: "(On page[^"]*)"', text_of(result))) == sorted(said)
    assert json.loads(app.store.get(app.shaded_key(code))) == shaded


def test_a_careful_reading_started_from_an_ordinary_routes_quick_reading_is_checked_against_the_same_pdf(monkeypatch):
    data = LOW_SCAN.read_bytes()
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda pdf: app.pdf_reader.PdfReading(
        (DATA / "chopin_prelude_op28_no4_reading.musicxml").read_bytes(), 2, True))
    quick = text_of(asyncio.run(app.read_pdf_data(data, "other", "ordinary", "read_pdf")))
    score_id = quick.split("score_id ")[-1].split()[0]
    steps = text_of(asyncio.run(app.mcp.call_tool("careful_reading", {"score_id": score_id})))
    result = hand_in(re.search(r"own score_id \((\w+)\)", steps)[1], "28nov-instant")
    assert reasons(result) == ["Page 1, system 6, bar 30: the page has 10 note heads that are not in your list. Look at that bar again."]


def test_a_page_that_cannot_be_measured_is_taken_as_it_is_and_logged(caplog):
    blank = pikepdf.new()
    blank.add_blank_page()
    out = io.BytesIO()
    blank.save(out)
    caplog.set_level("WARNING", logger="engine.output_checks")
    result = asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": careful_id(out.getvalue()),
                                                                   "pages": ["N1 page=1 div=1 ts=4/4 ks=0\nm1 len=4\n1.1: 4 C4"]}))
    assert "score_id: " in text_of(result) and "shaded" not in text_of(result)
    assert caplog.messages == ["output check not run: a page handed in is measured against the PDF (pages 1): NotMeasurable"]


def test_a_page_whose_staves_were_traced_otherwise_than_written_is_left_unjudged(caplog):
    caplog.set_level("WARNING", logger="engine.output_checks")
    result = hand_in(careful_id(FULL_SCAN.read_bytes()), "chorale-269")
    assert "score_id: " in text_of(result) and "shaded" not in text_of(result)
    assert caplog.messages == ["output check left page 1 unjudged: a different number of staves written than traced"]


def test_a_doubt_on_a_page_with_a_bar_split_by_a_repeat_sign_shades_only_its_bar():
    users = DATA / "users/picture"
    if not users.exists():
        pytest.skip(f"{users} holds a user's page kept out of the repository")
    lines = (users / "fc91f4-page1.n1").read_text().splitlines()
    start, end = lines.index("m20 len=8"), lines.index("m21 len=8")
    page = "\n".join(lines[:start] + lines[end:])
    reading = careful_id((users / "fc91f4.pdf").read_bytes())
    for _ in range(2):
        result = asyncio.run(app.mcp.call_tool("use_careful_reading", {"score_id": reading, "pages": [page]}))
    code = text_of(result).split("score_id: ")[1].split()[0]
    assert ('On page 1, a bar may be missing next to bar 19, and a second reading did not change that. Bar 19 is shaded.'
            in text_of(result))
    assert json.loads(app.store.get(app.shaded_key(code))) == [19]


def test_a_measuring_past_the_deadline_is_ended_and_logged_as_late():
    started = time.monotonic()
    assert picture_check.measure_pages(LOW_SCAN.read_bytes(), [1, 2], 0.5) == {1: "deadline", 2: "deadline"}
    assert time.monotonic() - started < 5 and multiprocessing.active_children() == []


def test_measuring_processes_end_when_the_process_that_started_them_is_killed():
    started = subprocess.Popen([sys.executable, "-c", "import sys; from pathlib import Path; from engine import picture_check; "
                                f"picture_check.measure_pages(Path({str(LOW_SCAN)!r}).read_bytes(), [1, 2], 600)"],
                               cwd=Path(__file__).parent.parent)
    workers = []
    for _ in range(100):
        workers = [entry for entry in Path("/proc").iterdir() if entry.name.isdigit() and spawned_by(entry, started.pid)]
        if len(workers) >= 2:
            time.sleep(1.5)
            break
        time.sleep(0.1)
    started.send_signal(signal.SIGKILL)
    started.wait()
    time.sleep(1)
    assert len(workers) >= 2 and not any(entry.exists() for entry in workers)


def spawned_by(entry: Path, parent: int) -> bool:
    try:
        return int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1]) == parent and b"spawn_main" in (entry / "cmdline").read_bytes()
    except OSError:
        return False


def traced(path, page, step="layout", clefs=""):
    pages = OrderedDict()
    text, pictures = page_pictures.step_pictures(pages, key=("t", page), pdf=path.read_bytes(), number=page, step=step, clefs=clefs,
                                                 key_signature="0", changes="", area=None, clef=None, room=app.PICTURE_ROOM)
    return text, pictures, pages[("t", page)]


def private(name):
    path = DATA / "users" / name
    if not path.exists():
        pytest.skip("the user's file is not on this computer")
    return path


def test_two_columns_of_music_on_one_page_are_traced_column_by_column():
    _, _, page = traced(DATA / "mozart-sonatas-peters-title-pages-scan.pdf", 3)
    middle = page.shape[1] / 2
    assert len(page.systems) == 18 and all(len(system["staves"]) == 1 for system in page.systems)
    assert all(system["x1"] < middle or system["x0"] > middle for system in page.systems)


def test_a_photocopied_book_spread_is_traced_page_by_page_and_no_staff_runs_into_the_grey():
    path = private("claude-2026-12-09-aria-scan.pdf")
    for number in (1, 2):
        _, _, page = traced(path, number)
        width = page.shape[1]
        assert all(staff["x1"] < 0.6 * width or staff["x0"] > 0.4 * width for system in page.systems for staff in system["staves"]), number
    assert [len(system["staves"]) for system in page.systems][1:] == [3, 3, 3, 3, 3]


def test_a_chord_diagram_is_not_taken_for_a_staff_and_systems_with_other_staff_counts_take_their_own_clefs():
    path = private("piano-vocal-typeset-publisher-logo-and-cover.pdf")
    _, _, page = traced(path, 2)
    assert [len(system["staves"]) for system in page.systems] == [2, 3, 3]
    one_list, _, _ = traced(path, 2, "labels", "G,F")
    both, pictures, _ = traced(path, 2, "labels", "G,F;G,G,F")
    assert one_list.count("SKIPPED") == 2 and "no clefs list names 3" in one_list and "G,F;G,G,G" in one_list
    assert "SKIPPED" not in both and {re.search(r"crop (s\d)", name)[1] for name, _ in pictures} == {"s1", "s2", "s3"}



def test_a_page_whose_tracing_missed_staves_is_read_in_bands_of_plain_close_ups_and_the_check_follows_the_bands():
    path = private("trombone-duet-soft-staff-lines-traced-wrong.pdf")
    layout, _, page = traced(path, 1)
    labels, pictures, _ = traced(path, 1, "labels", "F,F")
    bands = [[int(v) for v in band] for band in re.findall(r"band \d+: area \[(\d+), (\d+), (\d+), (\d+)\]", layout)]
    assert "THE TRACING MISSED PART OF THIS PAGE" in layout and len(bands) >= 4
    pages = OrderedDict([(("t", 1), page)])
    first = page_pictures.checked(pages, "check", "N1 page=1 div=4 ts=4/4 ks=0\n", ("t", 1), path.read_bytes(), 1, bands[:1], app.PICTURE_ROOM)[0]
    last = page_pictures.checked(pages, "check", "N1 page=1 div=4 ts=4/4 ks=0\n", ("t", 1), path.read_bytes(), 1, bands, app.PICTURE_ROOM)[0]
    assert "band 1," not in first and "band 2," in first and "Not yet looked at" not in last
    trusted, _, _ = traced(DATA / "chopin-28-4-mutopia.pdf", 1)
    assert "THE TRACING MISSED" not in trusted


def test_the_book_spread_of_9_december_whose_systems_are_grouped_wrongly_is_read_in_bands():
    layout, _, _ = traced(private("claude-2026-12-09-aria-scan.pdf"), 1)
    assert "THE TRACING MISSED PART OF THIS PAGE" in layout


@pytest.mark.parametrize("number", [1, 2, 3])
def test_a_page_that_names_no_clefs_is_placed_as_the_score_is_built(number):
    unstated = (DATA / f"careful/dvorak-silhouette-1-page{number}.n1").read_text()
    stated = re.sub(r"^(1\.1:)", r"\1 clef=G", re.sub(r"^(2\.1:)", r"\1 clef=F", unstated, count=1, flags=re.M), count=1, flags=re.M)
    assert picture_check.read_page(unstated).bars == picture_check.read_page(stated).bars
