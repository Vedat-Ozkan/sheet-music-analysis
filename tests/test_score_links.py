import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import anyio
import httpx
import pytest
from mcp.client.client import Client

from engine import read_pdf as pdf_reader
from server import app

DATA = Path(__file__).parent / "data"
FILES = {
    "/public/nocturne.mxl": (DATA / "chopin_nocturne_op9_no2.mxl").read_bytes(),
    "/public/prelude.pdf": (DATA / "chopin-28-4-mutopia.pdf").read_bytes(),
    "/public/reading.musicxml": (DATA / "chopin_prelude_op28_no4_reading.musicxml").read_bytes(),
    "/public/sign-in": b"<!DOCTYPE html><html><body>Sign in to continue</body></html>",
}
REDIRECTS = {"/public/moved": "/public/nocturne.mxl", "/public/to-imslp": "https://imslp.org/wiki/Special:ImagefromIndex/1"}


class Files(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in REDIRECTS:
            self.send_response(302)
            self.send_header("Location", REDIRECTS[self.path])
            self.end_headers()
        elif self.path in FILES:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(FILES[self.path])
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Files)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture
def server(monkeypatch, tmp_path):
    def read(data):
        return pdf_reader.PdfReading(FILES["/public/reading.musicxml"], 1, False, [], [{"setting": 0, "outcome": "done"}])

    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "is_public_https", lambda url: "/public/" in url)
    monkeypatch.setattr(app, "public_address", lambda host: host)
    monkeypatch.setattr(app.pdf_reader, "read_pdf", read)
    return app.store


def call(name, arguments):
    async def go():
        async with Client(app.mcp) as client:
            return await client.call_tool(name, arguments)

    return anyio.run(go)


def text_of(result):
    return " ".join(part.text for part in result.content if part.type == "text")


def id_of(result, name):
    return text_of(result).split(f"{name}: ", 1)[1].split()[0]


def charged(store, kind):
    raw = store.get(f"usage/{datetime.now(timezone.utc):%Y-%m-%d}.json")
    return json.loads(raw).get(kind, 0) if raw else 0


def test_a_musicxml_link_is_drafted_and_counted_like_an_attached_score(server, site):
    fetched = call("fetch_score", {"url": f"{site}/public/moved"})
    assert not fetched.is_error and "ready for draft_analysis" in text_of(fetched)
    score_id = id_of(fetched, "score_id")
    drafted = call("draft_analysis", {"score_id": score_id, "measure_range": "1-2"})
    assert not drafted.is_error and text_of(drafted).startswith(f"score_id: {score_id}")
    assert charged(server, "score") == 1


def test_a_pdf_link_is_read_and_its_pages_counted_like_an_attached_pdf(server, site):
    fetched = call("fetch_score", {"url": f"{site}/public/prelude.pdf"})
    assert "It is a PDF, for read_fetched_pdf" in text_of(fetched)
    read = call("read_fetched_pdf", {"pdf_id": id_of(fetched, "pdf_id")})
    assert not read.is_error and "The score has measures 0 to 24" in text_of(read)
    assert "Slurs are not read" in text_of(read) and "keep_slurs" not in text_of(read)
    assert "it needs no check by the user first" in text_of(read) and "stop and wait" not in text_of(read)
    assert charged(server, "pdf_page") == 1 and charged(server, "score") == 1


def test_a_pdf_chosen_in_the_card_is_read_and_its_pages_counted_like_an_attached_pdf(server):
    server.put("scores/CARD.waiting", b"")

    async def send():
        transport = httpx.ASGITransport(app=app.mcp.streamable_http_app(stateless_http=True))
        async with httpx.AsyncClient(transport=transport, base_url="http://card") as browser:
            return await browser.post("/upload?id=CARD", content=FILES["/public/prelude.pdf"],
                                      headers={"Origin": "https://abc.claudemcpcontent.com"})

    assert anyio.run(send).json() == {"kind": "pdf"}
    misrouted = call("draft_analysis", {"score_id": "CARD"})
    read = call("read_fetched_pdf", {"pdf_id": "CARD"})
    assert misrouted.is_error and "read_fetched_pdf with pdf_id CARD reads it" in text_of(misrouted)
    assert "choose_score is not needed again" in text_of(misrouted)
    assert not read.is_error and "The score has measures 0 to 24" in text_of(read)
    assert charged(server, "pdf_page") == 1 and charged(server, "score") == 1
    after_reading = call("draft_analysis", {"score_id": "CARD"})
    assert after_reading.is_error and f"its quick reading is score_id {id_of(read, 'score_id')}" in text_of(after_reading)


def test_a_musicxml_file_chosen_in_the_card_and_sent_to_the_pdf_tool_is_named_as_ready(server):
    server.put("scores/CARD.waiting", b"")

    async def send():
        transport = httpx.ASGITransport(app=app.mcp.streamable_http_app(stateless_http=True))
        async with httpx.AsyncClient(transport=transport, base_url="http://card") as browser:
            return await browser.post("/upload?id=CARD", content=FILES["/public/nocturne.mxl"],
                                      headers={"Origin": "https://abc.claudemcpcontent.com"})

    assert anyio.run(send).json() == {"kind": "musicxml"}
    misrouted = call("read_fetched_pdf", {"pdf_id": "CARD"})
    assert misrouted.is_error and "score_id CARD is ready for draft_analysis" in text_of(misrouted)
    assert "The score has measures 0 to 37" in text_of(call("draft_analysis", {"score_id": "CARD"}))


def test_a_card_whose_file_is_not_chosen_yet_is_a_plain_answer_not_an_error(server, capsys):
    server.put("scores/CARD.waiting", b"")
    for tool, arguments in (("read_fetched_pdf", {"pdf_id": "CARD"}), ("draft_analysis", {"score_id": "CARD"})):
        result = call(tool, arguments)
        assert not result.is_error and text_of(result) == app.NOT_CHOSEN_YET
        lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
        row = [line for line in lines if line.get("tool") == tool][-1]
        assert row["outcome"] == "ok" and row["not_chosen"] and "error" not in row


def test_a_file_past_the_daily_score_limit_is_refused_and_not_kept(server, site, monkeypatch):
    monkeypatch.setitem(app.DAILY_LIMITS, "score", 0)
    server.put("scores/CARD.waiting", b"")

    async def send():
        transport = httpx.ASGITransport(app=app.mcp.streamable_http_app(stateless_http=True))
        async with httpx.AsyncClient(transport=transport, base_url="http://card") as browser:
            return await browser.post("/upload?id=CARD", content=FILES["/public/prelude.pdf"],
                                      headers={"Origin": "https://abc.claudemcpcontent.com", "x-device": "a" * 32})

    refused = anyio.run(send)
    assert refused.status_code == 429 and refused.json() == {"error": app.with_reset(app.UPLOAD_LIMIT_MESSAGE)}
    assert server.get("scores/CARD.pdf") is None
    assert json.loads(server.get(f"limits/{app.today()}.json")) == {f"device:{'a' * 32}": 0}
    linked = call("fetch_score", {"url": f"{site}/public/moved"})
    assert linked.is_error and app.new_score_refused("shared") == text_of(linked)


def test_one_device_gets_its_own_daily_limit_of_new_scores_and_a_file_sent_again_is_free(server, monkeypatch):
    monkeypatch.setattr(app, "PERSON_SCORE_LIMIT", 1)

    async def send(card, device, file):
        server.put(f"scores/{card}.waiting", b"")
        transport = httpx.ASGITransport(app=app.mcp.streamable_http_app(stateless_http=True))
        async with httpx.AsyncClient(transport=transport, base_url="http://card") as browser:
            return await browser.post(f"/upload?id={card}", content=FILES[file],
                                      headers={"Origin": "https://abc.claudemcpcontent.com", "x-device": device})

    first, same, new, other = (anyio.run(send, card, device, file) for card, device, file in
                               (("CARD1", "a" * 32, "/public/prelude.pdf"), ("CARD2", "a" * 32, "/public/prelude.pdf"),
                                ("CARD3", "a" * 32, "/public/nocturne.mxl"), ("CARD4", "b" * 32, "/public/prelude.pdf")))
    assert first.status_code == 200 and same.status_code == 200 and other.status_code == 200
    assert new.status_code == 429 and new.json() == {"error": app.with_reset(app.UPLOAD_PERSON_MESSAGE)}
    assert "already sent can still be analysed" in app.with_reset(app.UPLOAD_PERSON_MESSAGE)
    assert server.get("scores/CARD3") is None and charged(server, "score") == 2


def test_a_card_that_still_puts_its_device_code_in_the_address_is_the_same_device(server):
    async def send(card, address, headers):
        server.put(f"scores/{card}.waiting", b"")
        transport = httpx.ASGITransport(app=app.mcp.streamable_http_app(stateless_http=True))
        async with httpx.AsyncClient(transport=transport, base_url="http://card") as browser:
            return await browser.post(address, content=FILES["/public/prelude.pdf"], headers=headers)

    now = anyio.run(send, "CARD1", "/upload?id=CARD1", {"x-device": "a" * 32})
    before = anyio.run(send, "CARD2", f"/upload?id=CARD2&device={'a' * 32}", {})
    assert now.status_code == 200 and before.status_code == 200 and charged(server, "score") == 1


def test_an_upload_sent_without_its_length_is_stopped_at_the_limit(server):
    server.put("scores/CARD.waiting", b"")

    async def flood():
        for _ in range(26):
            yield bytes(1024 * 1024)

    async def send():
        transport = httpx.ASGITransport(app=app.mcp.streamable_http_app(stateless_http=True))
        async with httpx.AsyncClient(transport=transport, base_url="http://card") as browser:
            return await browser.post("/upload?id=CARD", content=flood())

    answer = anyio.run(send)
    assert answer.status_code == 413 and "larger than 25 MB" in answer.json()["error"]


def test_an_upload_that_arrives_too_slowly_is_given_up(server, monkeypatch):
    monkeypatch.setattr(app, "DOWNLOAD_SECONDS", 0.5)
    server.put("scores/CARD.waiting", b"")

    async def trickle():
        yield b"%PDF"
        await anyio.sleep(2)
        yield b"-1.4"

    async def send():
        transport = httpx.ASGITransport(app=app.mcp.streamable_http_app(stateless_http=True))
        async with httpx.AsyncClient(transport=transport, base_url="http://card") as browser:
            return await browser.post("/upload?id=CARD", content=trickle())

    answer = anyio.run(send)
    assert answer.status_code == 408 and "took longer than 0.5 seconds" in answer.json()["error"]


def test_a_web_page_instead_of_a_score_says_how_to_share_the_file(server, site):
    result = call("fetch_score", {"url": f"{site}/public/sign-in"})
    assert result.is_error and "anyone with the link can view it" in text_of(result)


def test_a_missing_file_reports_the_status(server, site):
    result = call("fetch_score", {"url": f"{site}/public/gone"})
    assert result.is_error and "HTTP 404" in text_of(result)


def test_a_redirect_to_imslp_is_refused_without_contacting_it(server, site):
    result = call("fetch_score", {"url": f"{site}/public/to-imslp"})
    assert result.is_error and "downloads the PDF in their own browser" in text_of(result)


@pytest.mark.parametrize("url", [
    "https://imslp.org/wiki/Nocturnes,_Op.9_(Chopin,_Fr%C3%A9d%C3%A9ric)",
    "https://imslp.org/wiki/Special:ImagefromIndex/12345",
    "https://cn.imslp.org/images/b/be/S548.pdf",
    "https://imslp.eu/files/imglnks/euimg/a/a1/IMSLP1-PMLP1.pdf",
    "https://petruccimusiclibrary.ca/files/imglnks/caimg/a/a1/IMSLP1.pdf",
])
def test_imslp_links_are_refused_before_any_download(url):
    with pytest.raises(app.ScoreError, match="does not download from IMSLP"):
        app.direct_link(url)


@pytest.mark.parametrize("url, direct", [
    ("https://drive.google.com/file/d/1AbC-d_E/view?usp=sharing",
     "https://drive.google.com/uc?export=download&id=1AbC-d_E"),
    ("https://drive.google.com/open?id=1AbC-d_E", "https://drive.google.com/uc?export=download&id=1AbC-d_E"),
    ("https://drive.google.com/file/d/1AbC/view?usp=drive_link&resourcekey=0-xyz",
     "https://drive.google.com/uc?export=download&id=1AbC&resourcekey=0-xyz"),
    ("https://www.dropbox.com/scl/fi/abc123/nocturne.mxl?rlkey=k9&dl=0",
     "https://www.dropbox.com/scl/fi/abc123/nocturne.mxl?rlkey=k9&dl=1"),
    ("https://www.dropbox.com/s/abc123/prelude.pdf", "https://www.dropbox.com/s/abc123/prelude.pdf?dl=1"),
    ("https://example.com/scores/prelude.pdf?v=2", "https://example.com/scores/prelude.pdf?v=2"),
])
def test_share_links_become_direct_downloads(url, direct):
    assert app.direct_link(url) == direct


@pytest.mark.parametrize("url", [
    "https://drive.google.com/drive/folders/1AbC?usp=sharing",
    "https://www.dropbox.com/scl/fo/abc123/xyz?rlkey=k9&dl=0",
    "https://www.dropbox.com/sh/abc123/xyz?dl=0",
])
def test_folder_links_are_refused(url):
    with pytest.raises(app.ScoreError, match="link to a folder"):
        app.direct_link(url)


@pytest.mark.parametrize("url", ["https://a..b/score.pdf", "https://[::1/score.pdf", "not a link"])
def test_a_malformed_link_is_the_user_s_mistake_not_ours(server, url):
    result = call("fetch_score", {"url": url})
    assert result.is_error and "on our side" not in text_of(result)


PUBLIC = "https://93.184.215.14"


@pytest.fixture
def remote(monkeypatch, tmp_path):
    asked = []

    def answer(request):
        asked.append(str(request.url))
        if request.url.path == "/to-private":
            return httpx.Response(302, headers={"Location": "https://10.0.0.5/score.mxl"})
        if request.url.path == "/large.mxl":
            return httpx.Response(200, content=b"PK" + bytes(app.MAX_SCORE_BYTES))
        return httpx.Response(200, content=FILES["/public/nocturne.mxl"])

    class Mocked(httpx.AsyncClient):
        def __init__(self, **kwargs):
            super().__init__(transport=httpx.MockTransport(answer), **kwargs)

    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app.httpx, "AsyncClient", Mocked)
    return asked


def test_a_public_link_that_redirects_to_a_private_address_is_refused(remote):
    result = call("fetch_score", {"url": f"{PUBLIC}/to-private"})
    assert result.is_error and "not a public https URL" in text_of(result)
    assert remote == [f"{PUBLIC}/to-private"]


def test_a_download_over_the_limit_is_refused(remote):
    result = call("fetch_score", {"url": f"{PUBLIC}/large.mxl"})
    assert result.is_error and "larger than 25 MB" in text_of(result)


def test_a_link_counts_towards_the_callers_own_daily_limit_of_new_scores(server, monkeypatch, site):
    monkeypatch.setattr(app, "PERSON_SCORE_LIMIT", 1)
    monkeypatch.setattr(app, "caller", lambda: "0123456789abcdef")
    first = call("fetch_score", {"url": f"{site}/public/prelude.pdf"})
    second = call("fetch_score", {"url": f"{site}/public/nocturne.mxl"})
    assert not first.is_error and second.is_error and app.with_reset(app.PERSON_LIMIT_MESSAGE) in text_of(second)
    assert charged(server, "score") == 1


@pytest.mark.parametrize("kind", [pdf_reader.ReadError, pdf_reader.ScanTooSmall])
def test_a_pdf_chosen_in_claude_from_which_nothing_is_read_gives_the_score_back_once(server, site, monkeypatch, kind):
    device = {"x-device": "a" * 32}
    server.put("scores/CARD1.waiting", b"")

    async def choose():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.mcp.streamable_http_app()), base_url="http://test") as client:
            return await client.post("/upload?id=CARD1", content=(DATA / "chopin-28-4-mutopia.pdf").read_bytes(),
                                     headers={"Origin": "https://abc.claudemcpcontent.com", **device})

    def unreadable(data):
        raise kind("No music was found on the page")

    assert anyio.run(choose).status_code == 200 and charged(server, "score") == 1
    monkeypatch.setattr(app.pdf_reader, "read_pdf", unreadable)
    for _ in range(2):
        assert "No music was found" in text_of(call("read_fetched_pdf", {"pdf_id": "CARD1"}))
        assert charged(server, "score") == 0
    assert json.loads(server.get(f"limits/{app.today()}.json")) == {f"device:{'a' * 32}": 0, f"unread:device:{'a' * 32}": 1}


def test_two_calls_that_fail_on_the_same_pdf_together_give_its_score_back_once(server, site, monkeypatch):
    pdf_id = id_of(call("fetch_score", {"url": f"{site}/public/prelude.pdf"}), "pdf_id")
    call("fetch_score", {"url": f"{site}/public/nocturne.mxl"})
    assert charged(server, "score") == 2
    paid, both_have_looked = app.paid_key(pdf_id), threading.Barrier(2)

    def look_together(look):
        def looked(key):
            found = look(key)
            if key == paid:
                try:
                    both_have_looked.wait(5)
                except threading.BrokenBarrierError:
                    pass
            return found
        return looked

    def unreadable(data):
        raise pdf_reader.ReadError("No music was found on the page")

    monkeypatch.setattr(app.pdf_reader, "read_pdf", unreadable)
    for name in ("get", "get_versioned"):
        monkeypatch.setattr(server, name, look_together(getattr(server, name)))
    answers = []

    async def both():
        async def one():
            async with Client(app.mcp) as client:
                answers.append(text_of(await client.call_tool("read_fetched_pdf", {"pdf_id": pdf_id})))

        async with anyio.create_task_group() as calls:
            calls.start_soon(one)
            calls.start_soon(one)

    anyio.run(both)
    assert len(answers) == 2 and all("No music was found" in answer for answer in answers)
    assert charged(server, "score") == 1
