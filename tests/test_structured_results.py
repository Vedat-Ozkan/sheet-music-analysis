import asyncio
import io
import json
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import anyio
import pikepdf
import pytest
from mcp.server.transport_security import TransportSecuritySettings

from engine import read_pdf as pdf_reader
from server import app
from tests.test_correct_flow import replacement
from tests.test_read_in_own_request import ATTACHED, CARD_KEY, PDF, READING, reader, serving
from tests.test_server_process import ROUTES, called

CALLERS = ("ordinary", "agent", "unknown", "claude")


@pytest.fixture
def served(monkeypatch, tmp_path):
    http = app.mcp.streamable_http_app(
        stateless_http=True, transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    with serving(http) as (address, open_requests):
        monkeypatch.setattr(app, "OWN_ADDRESS", address)
        yield address, open_requests, reader(monkeypatch, tmp_path, open_requests, READING)


def text_of_result(result, caller):
    text = [part["text"] for part in result["content"] if part["type"] == "text"][-1]
    structured = result["structuredContent"]
    if caller == "claude":
        assert structured["message"] == text
    else:
        assert "message" not in structured, structured
    return text


def text_of_plain_result(result):
    assert "structuredContent" not in result, result["structuredContent"]
    [text] = [part["text"] for part in result["content"] if part["type"] == "text"]
    return text


def read(address, caller):
    if caller == "claude":
        app.store.put("scores/AAA.pdf", PDF)
        return called(address, ROUTES[caller], "read_fetched_pdf", pdf_id="AAA")
    return called(address, ROUTES[caller], "read_pdf", **ATTACHED)


def read_in_its_own_request(reads):
    return len(reads) == 1 and "/read-work" in reads[0]


def crashing(open_requests, reads):
    def read(data):
        reads.append(list(open_requests))
        raise RuntimeError("injected")

    return read


@pytest.mark.parametrize("caller", CALLERS)
def test_the_chooser_card_result_names_its_id_and_note(served, caller):
    address, _, _ = served
    result = called(address, ROUTES[caller], "choose_score")
    message = text_of_result(result, caller)
    assert f"{result['structuredContent']['upload_id']} is the score_id for draft_analysis; for any other file it is the pdf_id for read_fetched_pdf" in message
    assert "Note for the user" in message


@pytest.mark.parametrize("caller", ["agent", "claude"])
def test_the_question_before_a_reading_and_the_careful_steps_after_it(served, monkeypatch, caller):
    address, _, reads = served
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", {"chatgpt", "claude"})
    result = read(address, caller)
    message = text_of_result(result, caller)
    assert "Question for the user" in message and result["structuredContent"]["status"] == app.QUESTION_STATUS
    assert ("In a chat without a code sandbox the quick reading follows at once." in message) == (caller != "claude")
    reading = re.search(r"careful_reading with the reading id (\w+)\.", message)[1]
    assert app.store.get(app.reading_key(reading)) and not reads
    steps = called(address, ROUTES[caller], "careful_reading", score_id=reading)
    assert ("look_at_page" if caller == "claude" else "kit/reader.md") in text_of_plain_result(steps)


@pytest.mark.parametrize("caller", CALLERS)
def test_a_quick_reading_from_the_reading_machine_gives_its_score_id_and_note(served, caller):
    address, _, reads = served
    message = text_of_result(read(address, caller), caller)
    score_id = message.split("score_id: ")[1].split()[0]
    assert read_in_its_own_request(reads)
    assert app.store.get(f"scores/{score_id}") and "Note for the user" in message
    assert message.endswith(f"score_id {score_id} is ready for draft_analysis.")


@pytest.mark.parametrize("caller", ["ordinary", "agent"])
def test_a_reading_that_crashed_on_the_reading_machine_is_shown_in_chatgpt_s_card(served, monkeypatch, caller):
    address, open_requests, reads = served
    monkeypatch.setattr(app.pdf_reader, "read_pdf", crashing(open_requests, reads))
    result = read(address, caller)
    assert read_in_its_own_request(reads)
    assert result["_meta"]["report"]["reference"] in text_of_result(result, caller)


@pytest.mark.parametrize("caller", CALLERS)
def test_a_busy_reading_machine(served, caller):
    address, _, _ = served

    async def locked():
        async with app.pdf_lock:
            return await anyio.to_thread.run_sync(read, address, caller)

    assert text_of_result(asyncio.run(locked()), caller) == (app.BUSY_FILE_KEPT if caller in ("ordinary", "agent") else app.BUSY_MESSAGE)


@pytest.mark.parametrize("caller", CALLERS)
def test_a_reading_still_running_on_another_machine(served, monkeypatch, caller):
    address, _, _ = served
    monkeypatch.setattr(app, "SAME_FILE_WAIT", 0)
    app.store.put(app.marker_of(CARD_KEY), json.dumps({"token": "elsewhere", "started": time.time()}).encode())
    result = read(address, caller)
    assert "still being read" in text_of_result(result, caller)
    assert result["structuredContent"]["status"].startswith(app.STILL_READING_STATUS.split("{")[0])


@pytest.mark.parametrize("caller", CALLERS)
def test_a_draft_and_a_drawn_analysis_that_left_out_a_mark(served, caller):
    address, _, _ = served
    app.store.put("scores/READ18", READING)
    assert "Material for the harmonic analysis" in text_of_plain_result(called(address, ROUTES[caller], "draft_analysis", score_id="READ18"))
    marks = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"},
             {"type": "harmony", "at": {"measure": 99, "beat": 1}, "label": "V"}]
    drawn = called(address, ROUTES[caller], "render_analysis", score_id="READ18",
                   annotations={"annotations": marks}, measure_range="1-4")
    assert "annotations[1] (harmony): Measure 99 does not exist" in text_of_result(drawn, caller)


@pytest.mark.parametrize("caller", CALLERS)
def test_the_player(served, caller):
    address, _, _ = served
    app.store.put("scores/READ18", READING)
    result = called(address, ROUTES[caller], "play", score_id="READ18", measure_range="1-4")
    assert "player" in text_of_result(result, caller)


@pytest.mark.parametrize("caller", CALLERS)
def test_a_correction_gives_its_new_score_id_and_question(served, caller):
    address, _, _ = served
    app.store.put("scores/READ18", READING)
    result = called(address, ROUTES[caller], "correct_bars", score_id="READ18", replacement_bars=replacement())
    message = text_of_result(result, caller)
    assert f"score_id: {result['structuredContent']['score_id']}" in message and "Question for the user" in message
    same = app.correct.bars_from_musicxml(READING, 18)
    unchanged = called(address, ROUTES[caller], "correct_bars", score_id="READ18", replacement_bars=same)
    assert "score_id READ18 stays the one to use" in text_of_result(unchanged, caller)


ONE_CHORD = {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"}]}
DOUBTFUL_READING = "Much of this reading is doubtful"


def with_a_staff_unread_in(bars):
    root = ET.fromstring(READING)
    for position, measure in enumerate(root.findall("part/measure")[:bars], start=1):
        ET.SubElement(measure, "bookmark", id=f"{pdf_reader.UNREAD_STAFF}-{position}")
    return ET.tostring(root)


def warning_for(shaded, clean=False):
    return (f'"{DOUBTFUL_READING}: {shaded} of its 25 bars are shaded because their beats don\'t add up, notes are missing, or notes that '
            'should line up don\'t.' + ('"' if clean else ' The analysis may be wrong in those bars."'))


@pytest.mark.parametrize("caller", CALLERS)
def test_the_warning_about_a_doubtful_reading_opens_every_drawn_page_and_is_not_given_with_the_reading(served, monkeypatch, caller):
    address, _, _ = served
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda data: pdf_reader.PdfReading(with_a_staff_unread_in(13), 1, False))
    message = text_of_result(read(address, caller), caller)
    score_id = message.split("score_id: ")[1].split()[0]
    shaded = len(anyio.run(app.shaded_bars, score_id))
    assert shaded >= 13 and DOUBTFUL_READING not in message and "Note for the user about the reading" in message
    draft = text_of_plain_result(called(address, ROUTES[caller], "draft_analysis", score_id=score_id))
    assert app.WARNING_IN_EVERY_REPLY.format(warning=warning_for(shaded)) in draft and draft.count(DOUBTFUL_READING) == 1
    assert draft.endswith(app.QUESTION_OR_ANALYSIS.format(score_id=score_id))
    failed = called(address, ROUTES[caller], "render_analysis", score_id=score_id, annotations=ONE_CHORD, measure_range="90-99")
    assert failed["isError"] and "the score has measures" in failed["content"][0]["text"]
    for drawing in ({"annotations": ONE_CHORD, "measure_range": "1-4"}, {"annotations": ONE_CHORD},
                    {"annotations": {"annotations": []}, "view": "clean"}):
        page = text_of_result(called(address, ROUTES[caller], "render_analysis", score_id=score_id, **drawing), caller)
        assert page.startswith(f"Warning for the user: {warning_for(shaded, clean='view' in drawing)}\n\n") and page.count(DOUBTFUL_READING) == 1


def test_a_reading_with_few_doubtful_bars_a_careful_reading_and_a_music_file_bring_no_warning(served):
    address, _, _ = served
    for score_id, shaded in (("FEW", 12), ("CAREFUL", 25), ("TYPED", 0)):
        app.store.put(f"scores/{score_id}", READING)
        app.store.put(app.shaded_key(score_id), json.dumps(list(range(1, shaded + 1))).encode())
    app.store.put(app.doubted_key("CAREFUL"), b"[]")
    for score_id in ("FEW", "CAREFUL", "TYPED"):
        draft = called(address, ROUTES["ordinary"], "draft_analysis", score_id=score_id)
        page = called(address, ROUTES["ordinary"], "render_analysis", score_id=score_id, annotations=ONE_CHORD)
        assert DOUBTFUL_READING not in text_of_plain_result(draft) + text_of_result(page, "ordinary")


def test_a_corrected_score_that_is_still_mostly_doubtful_brings_the_warning_with_its_page(served):
    address, _, _ = served
    app.store.put("scores/MOSTLY", with_a_staff_unread_in(20))
    app.store.put(app.shaded_key("MOSTLY"), json.dumps(list(range(1, 21))).encode())
    corrected = called(address, ROUTES["ordinary"], "correct_bars", score_id="MOSTLY", replacement_bars=replacement())
    assert DOUBTFUL_READING not in text_of_result(corrected, "ordinary")
    score_id = corrected["structuredContent"]["score_id"]
    page = called(address, ROUTES["ordinary"], "render_analysis", score_id=score_id, annotations=ONE_CHORD)
    assert text_of_result(page, "ordinary").startswith(f"Warning for the user: {warning_for(len(anyio.run(app.shaded_bars, score_id)))}")


DATA = Path(__file__).parent / "data"
ALL_REFUSED = [{"reader": "homr", "page": number, "outcome": "failed"} for number in range(1, 5)]
OUT_OF_TIME = [{"reader": "homr", "page": number, "outcome": "timeout"} for number in range(1, 5)]
UNUSABLE = "I could not read this scan well enough: most of its bars are probably wrong. "
ANOTHER_EDITION, OR_READ_CAREFULLY = "Another edition of the piece may work better.", "A careful reading or another edition of the piece may work better."
CLEAN = {"annotations": {"annotations": []}, "view": "clean"}


def id_of_a_scan(monkeypatch, reading, passes, scan=(DATA / "chopin-op67-small-page-scan.pdf").read_bytes(), pages=4, skipped=()):
    musicxml = (DATA / "homr" / f"{reading}-reading.musicxml").read_bytes()
    monkeypatch.setattr(app, "HOMR_READS_SCANS", True)
    monkeypatch.setattr(app.read_homr, "read_pdf", lambda data: pdf_reader.PdfReading(musicxml, pages, True, list(skipped), passes))

    async def read_it():
        return await app.read_pdf_data(scan, "claude", None, "read_pdf")

    anyio.run(read_it)
    text = anyio.run(read_it).content[-1].text
    assert "Warning for the user" not in text
    return text.split("score_id: ")[1].split()[0]


def warnings_in(text):
    return re.findall(r'(?:Warning for the user:|or the drawing fails:) "([^"]*)"', text)


def replies(address, caller, score_id):
    yield text_of_plain_result(called(address, ROUTES[caller], "draft_analysis", score_id=score_id))
    for drawing in ({"annotations": ONE_CHORD}, {"annotations": ONE_CHORD}, CLEAN):
        page = text_of_result(called(address, ROUTES[caller], "render_analysis", score_id=score_id, **drawing), caller)
        assert page.startswith("Warning for the user:")
        yield page


@pytest.mark.parametrize("reading, passes", [("corelli-op3-7", ALL_REFUSED[1:3]), ("corelli-op4-7", ALL_REFUSED)],
                         ids=["every bar shaded", "every page refused"])
@pytest.mark.parametrize("caller, platforms, way", [("claude", {"claude"}, OR_READ_CAREFULLY), ("ordinary", {"claude", "chatgpt"}, OR_READ_CAREFULLY),
                                                    ("claude", {"chatgpt"}, ANOTHER_EDITION)])
def test_an_unusable_reading_is_called_so_once_in_every_reply_in_place_of_the_other_warning(served, monkeypatch, reading, passes, caller, platforms, way):
    address, _, _ = served
    score_id = id_of_a_scan(monkeypatch, reading, passes)
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", platforms)
    for reply in replies(address, caller, score_id):
        assert warnings_in(reply) == [UNUSABLE + way] and DOUBTFUL_READING not in reply


@pytest.mark.parametrize("passes", [ALL_REFUSED[:1], OUT_OF_TIME], ids=["one page refused", "out of time"])
def test_a_reading_with_few_pages_refused_or_too_little_time_is_not_called_unusable(served, monkeypatch, passes):
    score_id = id_of_a_scan(monkeypatch, "corelli-op4-7", passes)
    page = called(served[0], ROUTES["claude"], "render_analysis", score_id=score_id, annotations=ONE_CHORD)
    assert warnings_in(text_of_result(page, "claude")) == []


def test_a_refused_page_that_was_left_out_does_not_make_the_pages_kept_unusable(served, monkeypatch):
    two_pages, joined = pikepdf.new(), io.BytesIO()
    for _ in range(2):
        two_pages.pages.extend(pikepdf.open(DATA / "chopin-op67-small-page-scan.pdf").pages)
    two_pages.save(joined)
    passes = [{"reader": "homr", "page": 1, "outcome": "done"}, {"reader": "homr", "page": 2, "outcome": "failed"}]
    score_id = id_of_a_scan(monkeypatch, "corelli-op4-7", passes, joined.getvalue(), 2, [2])
    page = called(served[0], ROUTES["claude"], "render_analysis", score_id=score_id, annotations=ONE_CHORD)
    assert warnings_in(text_of_result(page, "claude")) == []


def corrected_in(address, score_id, bars):
    score = app.store.get(f"scores/{score_id}")
    header, *_ = app.correct.bars_from_musicxml(score, bars[0], part="P1").splitlines()
    written = [app.correct.bars_from_musicxml(score, bar, part="P1").split("\n", 1)[1] for bar in bars]
    changed = [re.sub(r"(?<=[ +])[A-G][#b]*(?=\d)", lambda note: "D" if note[0] != "D" else "E", bar, count=1) for bar in written]
    return called(address, ROUTES["claude"], "correct_bars", score_id=score_id, part="P1",
                  replacement_bars="\n".join([header, *changed]))["structuredContent"]["score_id"]


def test_an_unusable_reading_stays_so_until_half_of_its_bars_are_corrected(served, monkeypatch):
    address, _, _ = served
    score_id = id_of_a_scan(monkeypatch, "corelli-op3-7", ALL_REFUSED[1:3])

    def warning(score_id):
        [said] = warnings_in(text_of_result(called(address, ROUTES["claude"], "render_analysis", score_id=score_id, annotations=ONE_CHORD), "claude"))
        return said

    one_bar = corrected_in(address, score_id, [3])
    assert warning(one_bar) == UNUSABLE + ANOTHER_EDITION
    half = corrected_in(address, one_bar, range(4, 35))
    assert warning(half).startswith(DOUBTFUL_READING) and warning(score_id) == UNUSABLE + ANOTHER_EDITION
