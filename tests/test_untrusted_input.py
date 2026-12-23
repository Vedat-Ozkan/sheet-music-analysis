import asyncio
import codecs
import io
import json
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from mcp.client.client import Client

from engine import render
from server import app

CHOPIN = Path(__file__).parent / "data/chopin_nocturne_op9_no2.mxl"


class Files(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            self.answer()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def answer(self):
        if self.path == "/public/redirect":
            self.send_response(302)
            self.send_header("Location", "/private")
            self.end_headers()
        elif self.path == "/public/huge":
            self.send_response(200)
            self.end_headers()
            chunk = b"x" * (1 << 20)
            for _ in range(30):
                self.wfile.write(chunk)
        elif self.path == "/public/nowhere":
            self.send_response(302)
            self.end_headers()
        elif self.path == "/public/named":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(self.headers["Host"].encode())
        elif self.path.startswith("/public/expired"):
            self.send_response(403)
            self.end_headers()
        elif self.path == "/public/slow":
            self.send_response(200)
            self.end_headers()
            for _ in range(20):
                self.wfile.write(b"x")
                self.wfile.flush()
                time.sleep(0.5)
        else:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"private")

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Files)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture
def only_public_paths(monkeypatch):
    monkeypatch.setattr(app, "is_public_https", lambda url: "/public/" in url)
    monkeypatch.setattr(app, "public_address", lambda host: host)


def fetch(url):
    return asyncio.run(app.download(url))


def test_a_redirect_to_a_private_address_is_refused(site, only_public_paths):
    with pytest.raises(app.ScoreError, match="not a public https URL"):
        fetch(f"{site}/public/redirect")


def test_a_download_stops_at_the_size_limit(site, only_public_paths):
    with pytest.raises(app.ScoreError, match="larger than 25 MB"):
        fetch(f"{site}/public/huge")


def test_a_slow_download_stops_at_the_deadline(site, only_public_paths, monkeypatch):
    monkeypatch.setattr(app, "DOWNLOAD_SECONDS", 2)
    started = time.monotonic()
    with pytest.raises(app.ScoreError, match="longer than 2 seconds"):
        fetch(f"{site}/public/slow")
    assert time.monotonic() - started < 5


def test_a_redirect_without_a_location_is_the_links_answer_not_a_crash(site, only_public_paths):
    with pytest.raises(app.httpx.HTTPStatusError) as raised:
        fetch(f"{site}/public/nowhere")
    assert raised.value.response.status_code == 302


def test_a_download_connects_to_the_address_that_was_checked_without_asking_for_the_name_again(site, only_public_paths, monkeypatch):
    real = app.socket.getaddrinfo

    def resolve(host, *args, **kwargs):
        if host == "files.example":
            raise app.socket.gaierror("the name was looked up again")
        return real(host, *args, **kwargs)

    monkeypatch.setattr(app.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(app, "public_address", lambda host: "127.0.0.1" if host == "files.example" else None)
    port = site.rsplit(":", 1)[1]
    assert fetch(f"http://files.example:{port}/public/named") == f"files.example:{port}".encode()


@pytest.mark.parametrize("url, public", [
    ("https://1.1.1.1/score.mxl", True),
    ("https://1.1.1.1:443/score.mxl", True),
    ("https://1.1.1.1:8443/score.mxl", False),
    ("https://1.1.1.1:99999/score.mxl", False),
    ("http://1.1.1.1/score.mxl", False),
])
def test_only_https_on_its_own_port_is_downloaded(url, public):
    assert app.is_public_https(url) is public


@pytest.mark.parametrize("address, public", [("1.1.1.1", "1.1.1.1"), ("127.0.0.1", None), ("10.0.0.8", None), ("169.254.169.254", None)])
def test_a_name_is_downloaded_from_only_when_every_address_it_has_is_public(address, public, monkeypatch):
    monkeypatch.setattr(app.socket, "getaddrinfo", lambda host, *args, **kwargs: [(None, None, None, "", (address, 443))])
    assert app.public_address("files.example") == public


def test_a_reversed_bar_range_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    app.store.put("scores/ABC", CHOPIN.read_bytes())

    async def call():
        async with Client(app.mcp) as client:
            return await client.call_tool("render_analysis", {"score_id": "ABC", "measure_range": "8-1", "annotations": {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "C"}]}})

    result = asyncio.run(call())
    assert result.is_error and "run backwards; give the first bar first, e.g. 1-8" in result.content[0].text


def test_an_attachment_that_cannot_be_downloaded_gets_a_plain_answer_and_logs_the_status(site, only_public_paths, capsys):
    link = f"{site}/public/expired?signature=secret"

    async def call():
        async with Client(app.mcp) as client:
            return await client.call_tool("read_pdf", {"pdf_file": {"download_url": link, "file_id": "file-1"}})

    result = asyncio.run(call())
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    line = next(line for line in reversed(lines) if line.get("event") == "read_pdf")
    assert result.is_error and "HTTP 403" in result.content[0].text and "secret" not in result.content[0].text
    assert line["status"] == 403 and line["host"] == "127.0.0.1" and "secret" not in json.dumps(line)


def test_a_score_with_a_byte_order_mark_is_recognised_when_a_letter_is_cut_at_the_end_of_the_part_looked_at():
    head = codecs.BOM_UTF8 + b'<?xml version="1.0" encoding="UTF-8"?><score-partwise version="3.1"><work><work-title>'
    score = head + b"a" * (65535 - len(head)) + "é".encode() + b"</work-title></work></score-partwise>"
    assert score[65535:65537] == "é".encode()
    assert app.kind_of(score) == "musicxml"


MANY = "1000000000"


def staff_of(lines: str, tag: str = "staff-lines", closing: str = "staff-lines", before: str = "") -> str:
    note = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>"
    return (f"{before}<score-partwise><part-list><score-part id='P1'><part-name>P</part-name></score-part></part-list><part id='P1'><measure number='1'>"
            "<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>"
            f"<staff-details><{tag}>{lines}</{closing}></staff-details></attributes>{note * 4}</measure></part></score-partwise>")


def packed(score: str) -> bytes:
    sink = io.BytesIO()
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("META-INF/container.xml", "<container><rootfiles><rootfile full-path='a.xml'/></rootfiles></container>")
        archive.writestr("a.xml", score)
    return sink.getvalue()


TOO_MANY_LINES = {
    "plain": staff_of(MANY).encode(), "spaces round the number": staff_of(f" \n{MANY}\t ").encode(),
    "space in the opening tag": staff_of(MANY, "staff-lines ").encode(), "space in the closing tag": staff_of(MANY, closing="staff-lines ").encode(),
    "line break in the opening tag": staff_of(MANY, "staff-lines\n").encode(), "attribute": staff_of(MANY, "staff-lines id='a'").encode(),
    "remark before": staff_of("<!--x-->" + MANY).encode(), "remark after": staff_of(MANY + "<!--x-->").encode(),
    "remark in the middle": staff_of("10000<!--x-->00000").encode(), "plus sign": staff_of("+" + MANY).encode(),
    "decimal": staff_of(MANY + ".5").encode(), "letter after": staff_of(MANY + "x").encode(), "character by its number": staff_of("&#49;000000000").encode(),
    "cdata": staff_of(f"<![CDATA[{MANY}]]>").encode(), "named in the doctype": staff_of("&n;", before=f"<!DOCTYPE score-partwise [<!ENTITY n '{MANY}'>]>").encode(),
    "20 digits": staff_of("1" * 20).encode(), "5000 digits": staff_of("1" * 5000).encode(),
    "utf-16": staff_of(MANY, before="<?xml version='1.0' encoding='UTF-16'?>").encode("utf-16"),
    "latin-1": staff_of(MANY, before="<?xml version='1.0' encoding='ISO-8859-1'?><!--\xe9-->").encode("latin-1"),
    "packed": packed(staff_of(MANY)), "packed, attribute": packed(staff_of(MANY, "staff-lines id='a'")),
    "attribute, in a file only the drawing step can read": staff_of(MANY, "staff-lines id='a'").replace("<part-name>P", "<part-name>&nbsp;P").encode(),
    "remark before, in such a file": staff_of("<!--x-->" + MANY, "staff-lines id='a'").replace("<part-name>P", "<part-name>&nbsp;P").encode(),
    "cdata, in such a file": staff_of(f"<![CDATA[{MANY}]]>").replace("<part-name>P", "<part-name>&nbsp;P").encode(),
    "character by its number, in such a file": staff_of("&#49;000000000").replace("<part-name>P", "<part-name>&nbsp;P").encode(),
    "names of its own": staff_of(MANY).replace("<score-partwise", "<score-partwise xmlns='http://www.musicxml.org/ns'", 1).encode(),
    "21 lines": staff_of("21").encode(), "100 lines, attribute": staff_of("100", "staff-lines id='a'").encode(),
}
FEW_ENOUGH_LINES = {
    "5 lines": staff_of("5").encode(), "20 lines": staff_of("20").encode(), "a negative number": staff_of("-" + MANY).encode(),
    "inside a remark": staff_of("5").replace("<staff-details>", f"<!--<staff-lines>{MANY}</staff-lines>--><staff-details>").encode(),
    "a doctype": staff_of("5", before="<!DOCTYPE score-partwise PUBLIC 'a' 'b'>").encode(),
}


@pytest.mark.parametrize("written", TOO_MANY_LINES)
def test_a_staff_of_more_lines_than_can_be_drawn_is_refused_however_it_is_written(written):
    with pytest.raises(render.TooManyStaffLines, match="more than 20 lines"):
        render.refuse_staves_that_cannot_be_drawn(render.musicxml_text(TOO_MANY_LINES[written]))


@pytest.mark.parametrize("written", FEW_ENOUGH_LINES)
def test_a_staff_of_few_enough_lines_is_let_in(written):
    render.refuse_staves_that_cannot_be_drawn(render.musicxml_text(FEW_ENOUGH_LINES[written]))
