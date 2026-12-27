import io
import json
import zipfile
from pathlib import Path

import anyio
import httpx
import pytest

from engine.file_kind import kind_of
from server import app
from tests import test_score_links
from tests.test_score_links import call, charged, text_of

server = test_score_links.server
DATA = Path(__file__).parent / "data"
PDF, MXL = (DATA / "chopin-28-4-mutopia.pdf").read_bytes(), (DATA / "chopin_nocturne_op9_no2.mxl").read_bytes()
READING = (DATA / "chopin_prelude_op28_no4_reading.musicxml").read_bytes()
WEB_PAGE = b"<!DOCTYPE html><html><body>Sign in to continue</body></html>"


def archive(*names: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as made:
        for name in names:
            made.writestr(zipfile.ZipInfo(name), "x")
    return out.getvalue()


MSCZ = archive("META-INF/container.xml", "score.mscx", "Thumbnails/thumbnail.png")


@pytest.mark.parametrize("data, kind", [
    (PDF, "pdf"), (b"\r\n\r\n" + PDF, "pdf"), (MXL, "musicxml"), (READING, "musicxml"),
    (MSCZ, "musescore"), (b'<?xml version="1.0"?>\n<museScore version="4.20">', "musescore"),
    (archive("mimetype", "META-INF/container.xml", "NotationMetadata.xml", "score.dat"), "finale"), (b"ENIGMA BINARY FILE\0", "finale"),
    (archive("META-INF/container.xml", "score.dtn", "scorelibrary.dtn"), "dorico"), (b"\x0fSIBELIUS\0\0", "sibelius"),
    (archive("VERSION", "Content/score.gpif"), "guitar pro"), (archive("a.pdf"), "archive"), (b"PK\x03\x04cut", "archive"),
    (b"MThd\0\0\0\x06", "midi"), (b"\xff\xd8\xff\xe1", "jpeg"), (b"\x89PNG\r\n\x1a\n", "png"), (b"RIFF\0\0\0\0WEBPVP8 ", "webp"),
    (b"\0\0\0\x18ftypheic", "heic"), (b"\0\0\0\x18ftypmif1", "heic"), (b"II*\0\x08", "tiff"), (b"MM\0*\0", "tiff"),
    (b"ID3\x03", "audio"), (b"RIFF\0\0\0\0WAVEfmt ", "audio"), (b"\0\0\0\x18ftypM4A ", "audio"), (b"\0\0\0\x18ftypisom", "video"),
    (WEB_PAGE, "web page"), (b"", "empty"), (b"just words", "text"), (b"\x01\x02\0\x03", "unknown"),
])
def test_a_file_is_named_by_its_first_bytes(data, kind):
    assert kind_of(data) == kind


def rows(capsys, event):
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    return [line for line in lines if line.get("event") == event]


def attached(tool, data, monkeypatch, **arguments):
    async def download(url):
        return data

    monkeypatch.setattr(app, "download", download)
    name = {"read_pdf": "pdf_file", "draft_analysis": "score_file"}[tool]
    return call(tool, {name: {"download_url": "https://example.com/my-secret-name", "file_id": "file-1"}, **arguments})


def chosen(server, data, address="/upload?id=CARD", **headers):
    server.put("scores/CARD.waiting", b"")

    async def send():
        transport = httpx.ASGITransport(app=app.mcp.streamable_http_app(stateless_http=True))
        async with httpx.AsyncClient(transport=transport, base_url="http://card") as browser:
            return await browser.post(address, content=data, headers=headers)

    return anyio.run(send)


def linked(data, monkeypatch):
    async def download(url):
        return data

    monkeypatch.setattr(app, "download", download)
    return call("fetch_score", {"url": "https://example.com/my-secret-name"})


def test_a_musicxml_file_sent_to_the_pdf_tool_is_kept_as_a_score_and_analysed(server, monkeypatch):
    sent = attached("read_pdf", MXL, monkeypatch)
    score_id = text_of(sent).split("score_id ", 1)[1].split()[0]
    drafted = call("draft_analysis", {"score_id": score_id, "measure_range": "1-2"})
    assert not sent.is_error and sent.structured_content == {"status": app.NEEDS_NO_READING_STATUS}
    assert not drafted.is_error and text_of(drafted).startswith(f"score_id: {score_id}")
    assert charged(server, "score") == 1 and charged(server, "pdf_page") == 0


def test_a_pdf_sent_to_the_score_tool_leads_to_the_pdf_tool(server, monkeypatch, capsys):
    result = attached("draft_analysis", PDF, monkeypatch)
    [line] = rows(capsys, "draft_analysis")
    assert result.is_error and "Next, in this turn: read_pdf with the same file reads it" in text_of(result)
    assert (line["file_kind"], line["file_bytes"]) == ("pdf", len(PDF))


@pytest.mark.parametrize("data, kind", [(MSCZ, "musescore"), (b"\xff\xd8\xff\xe1photo", "jpeg"), (b"ID3\x03song", "audio")])
def test_every_door_refuses_the_same_file_the_same_way_and_logs_its_kind_and_size_only(server, monkeypatch, capsys, data, kind):
    answers = {
        "read_pdf": text_of(attached("read_pdf", data, monkeypatch)),
        "draft_analysis": text_of(attached("draft_analysis", data, monkeypatch)),
        "fetch_score": text_of(linked(data, monkeypatch)),
        "upload": chosen(server, data).json()["error"],
    }
    assert len(set(answers.values())) == 1
    printed = capsys.readouterr().out
    lines = [json.loads(line) for line in printed.splitlines() if line.startswith("{")]
    for door in answers:
        [line] = [line for line in lines if line.get("event") == door]
        assert (line["error"], line["file_kind"], line["file_bytes"]) == ("FileRefused", kind, len(data))
    assert "my-secret-name" not in printed
    assert charged(server, "score") == 0


def test_a_file_of_another_music_program_is_answered_with_how_to_export_it_there(server, monkeypatch):
    dorico = attached("read_pdf", archive("META-INF/container.xml", "score.dtn", "scorelibrary.dtn"), monkeypatch)
    assert "In Dorico, choose File, then Export, then MusicXML" in text_of(dorico)
    assert "This is a recording" in text_of(attached("draft_analysis", b"ID3\x03song", monkeypatch))
    for answer in (*app.OTHER_KINDS.values(), app.NOT_A_SCORE):
        assert "MusicXML" in answer and "picture" not in answer


def test_the_card_sends_the_start_of_a_file_that_is_too_large_so_its_kind_is_known(server, capsys):
    answer = chosen(server, PDF[:4096], "/upload?id=CARD&bytes=31000000")
    [line] = rows(capsys, "upload")
    assert answer.status_code == 413 and answer.json() == {"error": app.TOO_LARGE}
    assert (line["file_kind"], line["file_bytes"]) == ("pdf", 31000000)
    assert server.get("scores/CARD.pdf") is None


def test_a_pdf_of_exactly_the_largest_size_is_taken_and_one_byte_more_is_not(server):
    largest = PDF + bytes(app.MAX_SCORE_BYTES - len(PDF))
    assert chosen(server, largest + b"0").status_code == 413
    assert chosen(server, largest).json() == {"kind": "pdf"}
    read = call("read_fetched_pdf", {"pdf_id": "CARD"})
    assert not read.is_error and "The score has measures 0 to 24" in text_of(read)
