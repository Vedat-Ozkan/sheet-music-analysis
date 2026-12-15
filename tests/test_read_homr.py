import hashlib
import os
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

import anyio
import pytest
from mcp.client.client import Client

from engine import read_homr
from engine import read_pdf as pdf_reader
from engine.read_homr import joined_pages, regroup_voices
from engine.read_pdf import preview, problem_spots, without_slurs
from engine.render import score_index
from server import app

HOMR = os.environ.get("HOMR", read_homr.HOMR)
AUDIVERIS = os.environ.get("AUDIVERIS", pdf_reader.AUDIVERIS)
DATA = Path(__file__).parent / "data"
PAGES = DATA / "homr"
PICKUP, NO_PICKUP = (PAGES / "dvorak-op8-1-p1.musicxml").read_bytes(), (PAGES / "medtner-op26-2-p1.musicxml").read_bytes()
SCAN, TYPESET = DATA / "chopin-op67-small-page-scan.pdf", DATA / "chopin-28-4-mutopia.pdf"
READING = (DATA / "chopin_prelude_op28_no4_reading.musicxml").read_bytes()
with_homr = pytest.mark.skipif(not os.path.exists(HOMR), reason="homr is not installed; set HOMR")
with_audiveris = pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")


def notes_in_time(measure: ET.Element) -> tuple[Counter, dict[str, list[tuple[int, int]]]]:
    found, voices, cursor, onset = Counter(), defaultdict(list), 0, 0
    for element in measure:
        length = int(element.findtext("duration") or 0)
        if element.tag == "backup":
            cursor -= length
        elif element.tag == "forward":
            cursor += length
        elif element.tag == "note" and element.find("grace") is None:
            if element.find("chord") is None:
                onset = cursor
                cursor += length
                voices[element.findtext("voice", "1")].append((onset, cursor))
            pitch = element.find("pitch")
            found[(element.findtext("staff", "1"), onset, length,
                   None if pitch is None else (pitch.findtext("step"), pitch.findtext("octave"), pitch.findtext("alter")))] += 1
    return found, voices


@pytest.mark.parametrize("page", [PICKUP, NO_PICKUP], ids=["dvorak", "medtner"])
def test_regrouped_voices_keep_every_note_in_time_and_never_overlap(page):
    for measure in ET.fromstring(page).iter("measure"):
        before, _ = notes_in_time(measure)
        regroup_voices(measure)
        after, voices = notes_in_time(measure)
        assert after == before, measure.get("number")
        for spans in voices.values():
            assert all(end <= start for (_, end), (start, _) in zip(spans, spans[1:])), measure.get("number")


@pytest.mark.parametrize("page, first", [(PICKUP, "0"), (NO_PICKUP, "1")], ids=["dvorak", "medtner"])
def test_only_a_narrow_opening_bar_is_numbered_as_a_pickup(page, first):
    musicxml, _ = joined_pages({1: page}, 1)
    assert score_index(without_slurs(musicxml)).measures[0].name == first


def test_pages_join_and_one_without_music_is_named():
    musicxml, skipped = joined_pages({1: PICKUP, 2: b"<score-partwise><part-list/></score-partwise>", 3: PICKUP}, 3)
    assert skipped == [2]
    bars = len(ET.fromstring(PICKUP).find("part").findall("measure"))
    score = without_slurs(musicxml)
    assert [len(part.findall("measure")) for part in ET.fromstring(score).findall("part")] == [2 * bars]
    assert preview(score, problem_spots(score)).page_count >= 1


@with_homr
def test_homr_reads_a_real_scan():
    reading = read_homr.read_pdf(SCAN.read_bytes(), HOMR, "/audiveris/is/not/here")
    assert reading.scan and reading.skipped == []
    assert [(record["reader"], record["outcome"]) for record in reading.passes] == [("homr", "done")] * reading.pages
    assert len(ET.fromstring(reading.musicxml).find("part").findall("measure")) > 10


@with_audiveris
def test_our_reader_reads_a_scan_that_homr_cannot():
    reading = read_homr.read_pdf(SCAN.read_bytes(), "/homr/is/not/here", AUDIVERIS)
    assert reading.passes[0]["outcome"] == "given up" and len(reading.passes) > 1
    assert "<software>Audiveris" in reading.musicxml.decode()


def test_the_server_gives_scans_to_homr_and_other_pdfs_to_our_reader(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "HOMR_READS_SCANS", True)
    used = []
    for name, reader in (("homr", app.read_homr), ("ours", app.pdf_reader)):
        monkeypatch.setattr(reader, "read_pdf", lambda data, name=name: used.append(name) or pdf_reader.PdfReading(READING, 1, name == "homr"))

    async def send(pdf):
        async def download(url):
            return pdf.read_bytes()

        monkeypatch.setattr(app, "download", download)
        async with Client(app.mcp) as client:
            return await client.call_tool("read_pdf", {"pdf_file": {"download_url": "https://example.com/score.pdf", "file_id": "file-1"}})

    for pdf in (SCAN, TYPESET, SCAN, TYPESET):
        anyio.run(send, pdf)
    assert used == ["homr", "ours"]
    for pdf, version in ((SCAN, read_homr.READER), (TYPESET, pdf_reader.READER)):
        assert app.store.get(f"scores/pdf-card-{version}-{hashlib.sha256(pdf.read_bytes()).hexdigest()}.json")
