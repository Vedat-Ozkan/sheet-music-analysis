import asyncio
import gzip
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest
from mcp.client.client import Client

from engine import notes
from engine.export import export_musicxml
from engine.read_pdf import RawReading, number_packed_pickup, problem_spots, read_pdf, without_slurs
from engine.render import load_toolkit, musicxml_file, written_by_the_pdf_reader
from engine.score import ScoreIndex
from server import app
from tests.data_files import data_files
from tests.test_bar_names import ATTRIBUTES, note, score

DATA = Path(__file__).parent / "data"
MARKED = (DATA / "chopin_prelude_op28_no4_reading.musicxml").read_bytes()


def unmarked(reading: bytes) -> bytes:
    text = reading.decode().replace('<measure number="0" implicit="yes"', '<measure number="0"')
    return re.sub(r'<measure number="(\d+)"', lambda m: f'<measure number="{int(m.group(1)) + 1}"', text).encode()


MISSED = unmarked(MARKED)


def musicxml(path: Path) -> bytes:
    data = path.read_bytes()
    return musicxml_file(gzip.decompress(data) if path.suffix == ".gz" else data)


READINGS = [path for path in data_files("**/*") if path.name.endswith((".musicxml", ".mxl", ".musicxml.gz"))
            and "verovio-crashes" not in path.parts and written_by_the_pdf_reader(musicxml(path).decode("utf-8", "replace"))]


SCAN = DATA / "pdf_warnings/chopin_prelude_4_schirmer_scan_reading.musicxml.gz"


def first_bar(musicxml: bytes) -> tuple[int, str, bool, bool]:
    index = ScoreIndex(load_toolkit(musicxml).getMEI())
    first = index.measures[0]
    return first.number, first.name, first.is_pickup, first.number in problem_spots(musicxml)[0]


def test_a_pickup_the_reader_marked_is_bar_0_and_not_doubtful():
    assert first_bar(MARKED) == (0, "0", True, False)


def test_a_short_bar_1_the_reader_did_not_mark_stays_bar_1_and_is_doubtful():
    assert written_by_the_pdf_reader(MISSED.decode())
    assert first_bar(MISSED) == (1, "1", False, True)


def test_the_same_bar_in_an_uploaded_file_is_still_taken_for_a_pickup():
    upload = MISSED.replace(b"<software>Audiveris", b"<software>Other")
    assert first_bar(upload)[:3] == (0, "0", True)


def test_a_reading_without_slurs_is_still_a_reading():
    assert first_bar(without_slurs(MISSED)) == (1, "1", False, True)


def correct_bars(score_id: str, bars: str):
    return asyncio.run(app.mcp.call_tool("correct_bars", {"score_id": score_id, "replacement_bars": "N1 div=24 ts=2/2 ks=1s\n" + bars}))


def corrected(result) -> tuple[bytes, list[int], str]:
    assert not result.is_error, result.content[0].text
    code = result.structured_content["score_id"]
    return app.store.get(f"scores/{code}"), json.loads(app.store.get(app.shaded_key(code))), code


@pytest.fixture
def stored(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    app.store.put("scores/MISSED", MISSED)
    app.store.put(app.shaded_key("MISSED"), json.dumps(problem_spots(MISSED)[0]).encode())
    return "MISSED"


def test_correcting_another_bar_keeps_bar_1_numbered_1_and_shaded(stored):
    after, shaded, _ = corrected(correct_bars(stored, "m5 len=96\n1.1: 72 B4 24 A4\n2.5: 12 E3+G#3+D4 E3+G#3+D4 E3+G#3+D4 E3+G#3+D4 E3+G3+D4 E3+G3+D4 E3+G3+C#4 E3+G3+C#4"))
    assert written_by_the_pdf_reader(after.decode())
    assert first_bar(after) == (1, "1", False, True)
    assert 1 in shaded


def test_bar_1_corrected_to_a_whole_bar_stays_bar_1_and_is_no_longer_shaded(stored):
    after, shaded, _ = corrected(correct_bars(stored, "m1 len=96\n1.1: 72 r 18 B3 6 B4\n2.1: 96 r"))
    assert first_bar(after) == (1, "1", False, False)
    assert 1 not in shaded


def test_bar_1_cannot_be_corrected_to_a_short_bar(stored):
    result = correct_bars(stored, "m1 len=24\n1.1: 18 B3 6 B4\n2.1: 24 r")
    assert result.is_error
    assert "expected 4 quarter notes" in result.content[0].text


def test_a_pickup_the_file_numbers_1_before_a_whole_bar_numbered_1_is_bar_0():
    pickup = score([("1", ATTRIBUTES + note("G", 1, "quarter")), ("1", note("C")), ("2", note("D"))])
    pickup = pickup.replace(b'<measure number="1">', b'<measure number="1" implicit="yes">', 1)
    index = ScoreIndex(load_toolkit(pickup).getMEI())
    assert [(m.number, m.name) for m in index.measures] == [(0, "0"), (1, "1"), (2, "2")]
    listed = [line.split()[0] for line in notes.encode(index, *index.numbers(("1", "2"))).splitlines() if line.startswith("m")]
    assert listed == ["m0", "m1", "m2"]


@pytest.mark.parametrize("path", READINGS, ids=lambda path: path.name)
def test_every_reading_in_the_test_data_is_numbered_from_the_readers_own_pickup_mark(path):
    score = musicxml(path)
    marked = 'implicit="yes"' in re.search(r"<measure\s[^>]*>", score.decode("utf-8", "replace")).group(0)
    first = ScoreIndex(load_toolkit(score).getMEI()).measures[0]
    assert first.is_pickup == marked and (first.number == 0) == marked
    if not marked and first.is_short:
        assert first.number in problem_spots(score)[0]


@pytest.mark.parametrize("software", ["Audiveris 5.6", "Other"])
def test_a_score_with_no_bars_loads_with_no_bars(software):
    empty = (f'<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><identification><encoding>'
             f'<software>{software}</software></encoding></identification><part-list><score-part id="P1">'
             '<part-name>P</part-name></score-part></part-list><part id="P1"></part></score-partwise>').encode()
    assert ScoreIndex(load_toolkit(empty).getMEI()).measures == []
    assert problem_spots(empty)[0] == []


@pytest.mark.parametrize("path", READINGS, ids=lambda path: path.name)
def test_only_the_scan_whose_pickup_the_reader_missed_is_renumbered(path):
    score = musicxml(path)
    assert (number_packed_pickup(score) is not None) == (path == SCAN)


def test_a_short_opening_bar_with_its_notes_spread_out_stays_bar_1():
    spread = re.sub(rb'default-x="158"', b'default-x="300"', musicxml(SCAN), count=2)
    assert number_packed_pickup(spread) is None

def packed(musicxml: bytes) -> bytes:
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as content:
        content.writestr("score.xml", musicxml)
    return archive.getvalue()


@pytest.fixture
def server(tmp_path, monkeypatch):
    reads, given = [], {"reading": musicxml(SCAN)}
    read = read_pdf

    def raw(data, audiveris, setting, leland, deadline, stop):
        return RawReading(packed(given["reading"]), [], {"outcome": "done"})

    def counted(data):
        reads.append(1)
        return read(data, raw=raw)

    async def download(url):
        return (DATA / "chopin-28-4-mutopia.pdf").read_bytes()

    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app.pdf_reader, "read_pdf", counted)
    monkeypatch.setattr(app, "download", download)
    return reads, given


def call(tool: str, **arguments):
    async def once():
        async with Client(app.mcp) as client:
            return await client.call_tool(tool, arguments)

    return asyncio.run(once())


def read_the_pdf() -> str:
    result = call("read_pdf", pdf_file={"download_url": "https://example.com/score.pdf", "file_id": "file-1"})
    assert not result.is_error, result.content
    return re.search(r"score_id: (\w+)", " ".join(part.text for part in result.content if part.type == "text"))[1]


def bar_names(score_id: str) -> list[str]:
    return [bar.name for bar in ScoreIndex(load_toolkit(app.store.get(f"scores/{score_id}")).getMEI()).measures]


def test_a_missed_pickup_is_bar_0_in_the_notes_the_download_and_after_a_correction(server):
    code = read_the_pdf()
    reading, names = app.store.get(f"scores/{code}"), [str(number) for number in range(25)]
    assert bar_names(code) == names
    index = ScoreIndex(load_toolkit(reading).getMEI())
    assert [line.split()[0] for line in notes.encode(index).splitlines() if re.match(r"m\d", line)] == [f"m{name}" for name in names]
    downloaded = ET.fromstring(export_musicxml(reading, {"annotations": []}))
    assert [bar.get("number") for bar in downloaded.iter("measure")] == names
    _, shaded, corrected_code = corrected(correct_bars(code, "m1 len=96\n1.1: 72 B4 24 C5\n2.1: 96 r"))
    assert bar_names(corrected_code) == names
    assert 0 in shaded


@pytest.mark.parametrize("measure_range", ["all", "0-4", "1-4"])
def test_a_doubtful_bar_0_is_shaded_in_every_range_that_draws_it(server, measure_range):
    harmony = {"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i6", "key": "e"}
    drawn = call("render_analysis", score_id=read_the_pdf(), measure_range=measure_range, annotations={"annotations": [harmony]})
    assert drawn.structured_content["shaded_bars"][0] == 0


def even_hands(reading: bytes) -> bytes:
    root = ET.fromstring(reading)
    first = root.find("part/measure")
    for element in first.findall("note"):
        if element.findtext("staff") == "2":
            element.find("duration").text = "30"
    return ET.tostring(root)


def test_a_pickup_the_rule_made_is_doubtful_until_it_is_corrected_to_a_full_bar(server):
    reads, given = server
    given["reading"] = even_hands(musicxml(SCAN))
    code = read_the_pdf()
    assert 0 in json.loads(app.store.get(app.shaded_key(code)))
    after, shaded, corrected_code = corrected(correct_bars(code, "m0 len=96\n1.1: 72 B4 24 C5\n2.1: 96 r"))
    assert ScoreIndex(load_toolkit(after).getMEI()).measures[0].length == 4
    assert bar_names(corrected_code) == bar_names(code)
    assert 0 not in shaded


def opening_in_one_column(width: str | None) -> bytes:
    root = ET.fromstring(musicxml(SCAN))
    first = root.find("part/measure")
    for element in first.findall("note"):
        element.set("default-x", "118" if element.findtext("pitch/octave") == "3" else "140")
    del first.attrib["width"]
    if width:
        first.set("width", width)
    return ET.tostring(root)


def test_an_opening_bar_of_one_column_is_bar_0_when_the_bar_is_narrow(server):
    _, given = server
    given["reading"] = opening_in_one_column("185")
    assert bar_names(read_the_pdf()) == [str(number) for number in range(25)]


@pytest.mark.parametrize("width", ["300", "0", None])
def test_an_opening_bar_of_one_column_stays_bar_1_when_the_bar_is_wide_or_its_width_unknown(width):
    assert number_packed_pickup(opening_in_one_column(width)) is None


def test_a_full_bar_of_rests_before_its_upbeat_note_stays_bar_1():
    root = ET.fromstring(musicxml(SCAN))
    notes = root.find("part/measure").findall("note")
    for element, place in zip(notes, ("20", "150", "150", "150"), strict=True):
        element.set("default-x", place)
    opening = notes[0]
    opening.remove(opening.find("pitch"))
    opening.insert(0, ET.Element("rest"))
    assert number_packed_pickup(ET.tostring(root)) is None


def test_an_opening_bar_with_only_a_rest_stays_bar_1():
    root = ET.fromstring(opening_in_one_column("185"))
    first = root.find("part/measure")
    for element in first.findall("note"):
        if element.find("pitch") is not None:
            first.remove(element)
    assert number_packed_pickup(ET.tostring(root)) is None


def test_a_card_stored_before_the_rule_comes_back_with_its_old_numbers(server, monkeypatch, tmp_path):
    reads, _ = server
    with monkeypatch.context() as before_the_rule:
        before_the_rule.setattr(app.pdf_reader, "number_packed_pickup", lambda score: None)
        old = read_the_pdf()
    assert read_the_pdf() == old and bar_names(old)[0] == "1"
    for card in tmp_path.glob("scores/pdf-card-*"):
        card.unlink()
    new = read_the_pdf()
    assert new != old and bar_names(new)[0] == "0" and bar_names(old)[0] == "1"
    assert len(reads) == 1


def test_a_pickup_the_reader_marked_itself_cannot_be_filled_to_a_full_bar(stored):
    app.store.put("scores/MARKED", without_slurs(MARKED))
    result = correct_bars("MARKED", "m0 len=96\n1.1: 72 r 18 B3 6 B4\n2.1: 96 r")
    assert result.is_error
    assert "expected 1 quarter notes" in result.content[0].text
