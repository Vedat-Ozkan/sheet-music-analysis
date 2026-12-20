import asyncio
import codecs
import io
import zipfile
from pathlib import Path

import pytest

from engine import correct
from server import app

LABELLED = Path(__file__).parent / "data/check_analysis/musescore-roman.musicxml"
DECLARATION = b'<?xml version="1.0" encoding="UTF-8"?>'


def packed(score: bytes, media_type: str | None, rootfile: bool = True, path: str = "score.xml") -> bytes:
    kind = f' media-type="{media_type}"' if media_type else ""
    listed = f'<rootfile full-path="{path}"{kind}/>' if rootfile else ""
    container = f'<?xml version="1.0"?><container><rootfiles>{listed}</rootfiles></container>'
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as mxl:
        mxl.writestr("META-INF/container.xml", container)
        mxl.writestr("score.xml", score)
    return archive.getvalue()


def packed_under_an_accented_name_not_marked_as_utf8(score: bytes) -> bytes:
    name = "été.xml"
    return packed(score, None, path=name).replace(b"score.xml", name.encode())


def utf16(score: bytes) -> bytes:
    return score.replace(DECLARATION, b'<?xml version="1.0" encoding="UTF-16"?>').decode("utf-8").encode("utf-16")


VARIANTS = {
    "mxl-application-xml": lambda score: packed(score, "application/xml"),
    "mxl-text-xml": lambda score: packed(score, "text/xml"),
    "mxl-musicxml-type": lambda score: packed(score, "application/vnd.recordare.musicxml+xml"),
    "mxl-no-type": lambda score: packed(score, None),
    "mxl-accented-name": packed_under_an_accented_name_not_marked_as_utf8,
    "utf-8-bom": lambda score: codecs.BOM_UTF8 + score,
    "utf-16": utf16,
}


@pytest.fixture
def local_store(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))


def student_check(score_id: str) -> str:
    text = asyncio.run(app.draft_analysis(None, score_id=score_id, student_analysis="score")).content[0].text
    return text.split("STUDENT CHECK (", 1)[1].split("## Method", 1)[0]


@pytest.mark.parametrize("variant", VARIANTS)
def test_every_way_a_musicxml_file_comes_is_read_as_the_plain_file(local_store, variant):
    plain = LABELLED.read_bytes()
    app.store.put("scores/PLAIN", plain)
    app.store.put("scores/VARIANT", VARIANTS[variant](plain))
    assert student_check("VARIANT") == student_check("PLAIN")
    bars = correct.bars_from_musicxml(plain, 1, 1)
    assert correct.bars_from_musicxml(VARIANTS[variant](plain), 1, 1) == bars
    changed = asyncio.run(app.mcp.call_tool("correct_bars", {
        "score_id": "VARIANT", "replacement_bars": bars.replace("1.1: 4 G4", "1.1: 4 A4")}))
    assert not changed.is_error, changed.content[0].text
    assert changed.structured_content["changed_bars"] == [1]


def test_an_mxl_without_a_rootfile_is_refused_as_not_musicxml(local_store):
    app.store.put("scores/EMPTY", packed(LABELLED.read_bytes(), None, rootfile=False))
    result = asyncio.run(app.draft_analysis(None, score_id="EMPTY"))
    assert result.is_error and "This file is not MusicXML: its .mxl archive could not be read" in result.content[0].text


def with_bytes_changed(mxl: bytes, signature: bytes, at: int, changed: bytes) -> bytes:
    data, start = bytearray(mxl), -1
    while (start := data.find(signature, start + 1)) >= 0:
        data[start + at:start + at + len(changed)] = changed
    return bytes(data)


@pytest.mark.parametrize("signature, at, changed", [
    (b"PK\x03\x04", 60, b"\xff" * 8),
    (b"PK\x01\x02", 10, b"\x63\x00"),
    (b"PK\x01\x02", 8, b"\x01\x00"),
], ids=["damaged", "unknown-compression", "encrypted"])
def test_an_mxl_that_cannot_be_unpacked_is_refused_as_the_files_fault(local_store, signature, at, changed):
    app.store.put("scores/LOCKED", with_bytes_changed(packed(LABELLED.read_bytes(), None), signature, at, changed))
    result = asyncio.run(app.mcp.call_tool("draft_analysis", {"score_id": "LOCKED"}))
    assert result.is_error and "its .mxl archive could not be read" in result.content[0].text
