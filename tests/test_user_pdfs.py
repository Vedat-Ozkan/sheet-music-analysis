import os
import xml.etree.ElementTree as ET
from pathlib import Path

import anyio
import pytest
from mcp.client.client import Client

from engine import read_pdf as pdf_reader
from server import app

AUDIVERIS = os.environ.get("AUDIVERIS", "/opt/audiveris/bin/Audiveris")
USERS = Path(__file__).parent / "data" / "users"
PARRY = Path(__file__).parent / "data" / "parry-who-can-dwell-false-movement-scan.pdf"
ATTACHED = {"pdf_file": {"download_url": "https://example.com/score.pdf", "file_id": "file-1"}}
READINGS = {}


def reading(name: str) -> pdf_reader.PdfReading:
    path = USERS / name
    if not path.exists():
        pytest.skip(f"{path} is kept only on the owner's machines")
    if not os.path.exists(AUDIVERIS):
        pytest.skip("Audiveris is not installed; set AUDIVERIS")
    if name not in READINGS:
        READINGS[name] = pdf_reader.read_pdf(path.read_bytes(), AUDIVERIS)
    return READINGS[name]


def part_names(score: bytes) -> list[str]:
    return [part.findtext("part-name") for part in ET.fromstring(score).iter("score-part")]


def test_a_bar_the_reader_left_empty_is_shaded():
    score = reading("padrino-classical-guitar.pdf").musicxml
    assert 21 in pdf_reader.problem_spots(score)[0]


def test_guitar_fingering_letters_are_not_read_as_dynamics_or_words():
    root = ET.fromstring(reading("padrino-classical-guitar.pdf").musicxml)
    assert list(root.iter("dynamics")) == []
    assert [words.text for words in root.iter("words")] == ["atempo"]
    assert list(root.iter("fingering")) == [] and list(root.iter("pluck")) == []


def test_an_unlabelled_part_has_no_name_and_a_heading_instrument_names_it():
    assert part_names(reading("padrino-classical-guitar.pdf").musicxml) == [""]
    assert part_names(reading("radetzky-snare-part.pdf").musicxml) == ["Snare Drum"]


def test_tab_staves_with_no_notes_are_left_out():
    root = ET.fromstring(reading("bond-theme-guitar-tab.pdf").musicxml)
    parts = root.findall("part")
    assert len(parts) == 2 and part_names(ET.tostring(root)) == ["", ""]
    assert all(any(note.find("rest") is None for note in part.iter("note")) for part in parts)


def test_the_page_drawn_from_a_mostly_doubtful_reading_opens_with_a_warning(monkeypatch, tmp_path):
    if not os.path.exists(AUDIVERIS):
        pytest.skip("Audiveris is not installed; set AUDIVERIS")
    scan = PARRY.read_bytes()
    parry = pdf_reader.read_pdf(scan, AUDIVERIS)

    async def download(url):
        return scan

    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "download", download)
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda data: parry)

    async def call():
        async with Client(app.mcp) as client:
            read = await client.call_tool("read_pdf", ATTACHED)
            score_id = read.content[-1].text.split()[1]
            chord = {"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "C"}
            return read, score_id, await client.call_tool("render_analysis", {"score_id": score_id, "annotations": {"annotations": [chord]}})

    result, score_id, drawn = anyio.run(call)
    shaded = len(anyio.run(app.shaded_bars, score_id))
    assert 0 < len(result.structured_content["shaded_bars"]) < shaded
    assert "Much of this reading is doubtful" not in result.content[-1].text
    assert drawn.content[-1].text.startswith(f'Warning for the user: "Much of this reading is doubtful: {shaded} of its 16 bars')


def test_bars_missing_a_staff_stay_shaded_after_the_reading(monkeypatch, tmp_path):
    if not os.path.exists(AUDIVERIS):
        pytest.skip("Audiveris is not installed; set AUDIVERIS")
    pdf = (Path(__file__).parent / "data" / "chopin-28-4-mutopia.pdf").read_bytes()
    chopin = pdf_reader.read_pdf(pdf, AUDIVERIS)
    root = ET.fromstring(chopin.musicxml)
    ET.SubElement(root.find("part/measure[@number='5']"), "bookmark", id=f"{pdf_reader.UNREAD_STAFF}-5")
    chopin.musicxml = ET.tostring(root)

    async def download(url):
        return pdf

    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "download", download)
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda data: chopin)

    async def call():
        async with Client(app.mcp) as client:
            return await client.call_tool("read_pdf", ATTACHED)

    result = anyio.run(call)
    assert 5 in result.structured_content["shaded_bars"]
    assert [5 in app.json.loads(path.read_bytes()) for path in tmp_path.rglob("*.shaded")] == [True]


def test_a_typeset_pdf_with_a_publisher_logo_on_every_page_is_not_told_it_is_a_small_scan():
    read = reading("lead-sheet-typeset-small-logo.pdf")
    notice = pdf_reader.notice(read.musicxml, read.scan, read.skipped, low_resolution=read.low_resolution)
    assert not read.scan and not read.low_resolution
    assert pdf_reader.SCAN_WARNING not in notice and pdf_reader.LOW_RESOLUTION_WARNING not in notice
