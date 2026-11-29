import asyncio
import hashlib
import io
import multiprocessing
import os
import signal
import json
import re
from pathlib import Path

from concurrent.futures import ThreadPoolExecutor

import pikepdf
import pytest

from engine import picture_check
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


def test_a_worker_that_dies_is_replaced_on_the_next_hand_in():
    hand_in(careful_id((DATA / "chopin-28-4-mutopia.pdf").read_bytes()), "chopin-28-4")
    for worker in multiprocessing.active_children():
        os.kill(worker.pid, signal.SIGKILL)
    result = hand_in(careful_id(LOW_SCAN.read_bytes()), "28nov-instant")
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
    assert caplog.messages == ["output check not run: a page handed in is measured against the PDF (pages 1): SystemExit"]


def test_a_bar_flagged_only_on_the_second_hand_in_is_not_said_to_have_been_read_again():
    reading = careful_id(FULL_SCAN.read_bytes())
    hand_in(reading, "28nov-medium")
    said = re.findall(r'Note for the user: "(On page[^"]*)"', text_of(hand_in(reading, "27nov-medium")))
    assert sorted(said) == sorted(['On page 1, a bar may be missing next to bars 9 and 14, and I could not check it again. '
                                   'Bars 9 and 14 are shaded.',
                                   'On page 1, bar 12 does not match the printed notes, and I could not check it again. '
                                   'It is shaded because it may be misread.'])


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


def test_two_hand_ins_in_flight_when_the_workers_die_are_both_measured_on_the_next_try():
    pdf = LOW_SCAN.read_bytes()
    picture_check.measure_pages(pdf, [1], 120)
    for worker in multiprocessing.active_children():
        os.kill(worker.pid, signal.SIGKILL)
    with ThreadPoolExecutor(2) as both:
        first = list(both.map(lambda _: picture_check.measure_pages(pdf, [1], 120)[1], range(2)))
    again = [picture_check.measure_pages(pdf, [1], 120)[1] for _ in range(2)]
    assert all(isinstance(systems, (list, str)) for systems in first)
    assert all(isinstance(systems, list) for systems in again)
