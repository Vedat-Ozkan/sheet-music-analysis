import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

from engine.performance import marked_index, performance_text
from server import app

pytestmark = pytest.mark.xdist_group("cards_browser")

ROOT = Path(__file__).parent.parent
PDF = ROOT / "tests/data/chopin-28-4-mutopia.pdf"
TAKEN = app.FILES_TAKEN[0].upper() + app.FILES_TAKEN[1:]
MOST_BYTES = 5 * 1024 * 1024
MUSICXML = ROOT / "tests/data/chopin_nocturne_op9_no2.mxl"
PAGE_PNG = ROOT / "tests/golden/chopin_m1-8_all.png"
UPLOAD_HEADERS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS",
                  "Access-Control-Allow-Headers": "content-type, x-device"}

HOST = """<!doctype html><meta charset=utf-8><iframe id=f style="width:600px;height:60px;border:0"></iframe>
<script>
const f = document.getElementById("f");
window.received = []; window.replies = {}; window.held = []; window.hold = false;
function reply(m) {
  const r = window.replies[m.method];
  f.contentWindow.postMessage(r && r.error ? { jsonrpc: "2.0", id: m.id, error: r.error }
                                           : { jsonrpc: "2.0", id: m.id, result: r ? r.result : {} }, "*");
}
addEventListener("message", (e) => {
  if (e.source !== f.contentWindow) return;
  const m = e.data;
  received.push(m);
  if (m.method === "ui/notifications/size-changed") f.style.height = m.params.height + "px";
  if (m.id === undefined) return;
  if (m.method === "ui/initialize")
    return f.contentWindow.postMessage({ jsonrpc: "2.0", id: m.id, result: { hostContext: { theme: "dark" } } }, "*");
  if (window.hold) held.push(m); else reply(m);
});
window.release = () => held.splice(0).forEach(reply);
window.deliver = (params) => f.contentWindow.postMessage({ jsonrpc: "2.0", method: "ui/notifications/tool-result", params }, "*");
f.src = new URLSearchParams(location.search).get("card");
</script>"""

OPENAI_STUB = """if (window !== window.top) window.openai = {
  openExternal: (a) => window.top.external_links.push(a.href),
  setWidgetState: (s) => { window.openai.widgetState = s; window.top.widget_states.push(s); },
};
if (window === window.top) { window.external_links = []; window.widget_states = []; }"""


class Server(ThreadingHTTPServer):
    upload_reply: tuple[int, dict] | None
    uploads: list


class Handler(BaseHTTPRequestHandler):
    server: Server

    def log_message(self, *args):
        pass

    def answer(self, status, body=b"", kind="text/html", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        port = self.server.server_address[1]
        if path == "/host":
            self.answer(200, HOST.encode())
        elif path.startswith("/cards/"):
            html = (ROOT / "server" / path.removeprefix("/cards/")).read_text()
            html = html.replace("__UPLOAD_URL__", f"http://127.0.0.1:{port}/upload").replace(
                "__SAMPLES__", f"http://127.0.0.1:{port}/piano/").replace("__MOST_BYTES__", str(MOST_BYTES)).replace(
                "__FILES_TAKEN__", TAKEN).replace("__ENDINGS__", app.ENDINGS)
            self.answer(200, html.encode())
        elif path == "/page.png":
            self.answer(200, PAGE_PNG.read_bytes(), "image/png")
        else:
            self.answer(404)

    def do_OPTIONS(self):
        self.answer(204, headers=UPLOAD_HEADERS)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.uploads.append((parse_qs(urlsplit(self.path).query), self.headers["x-device"], body))
        if self.server.upload_reply is None:
            self.close_connection = True
            return
        status, reply = self.server.upload_reply
        self.answer(status, json.dumps(reply).encode(), "application/json", UPLOAD_HEADERS)


@pytest.fixture(scope="module")
def server():
    httpd = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()


@pytest.fixture
def upload_server(server):
    server.uploads, server.upload_reply = [], (200, {"kind": "pdf"})
    return server


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch()
        yield chromium
        chromium.close()


@pytest.fixture
def page(browser):
    context = browser.new_context(color_scheme="light")
    yield context.new_page()
    context.close()


def base(server):
    return f"http://localhost:{server.server_address[1]}"


def open_card(page, server, card, openai=False):
    if openai:
        page.add_init_script(OPENAI_STUB)
    page.goto(f"{base(server)}/host?card=/cards/{card}")
    page.wait_for_function("received.some((m) => m.method === 'ui/notifications/initialized')")
    return page.frame_locator("#f")


def sent(page, method):
    return page.evaluate("(method) => received.filter((m) => m.method === method)", method)


def first_sent(page, method):
    page.wait_for_function("(method) => received.some((m) => m.method === method)", arg=method)
    return sent(page, method)[0]


def deliver(page, structured, meta=None):
    page.evaluate("(p) => deliver(p)", {"structuredContent": structured, "_meta": meta or {}})


def card_frame(page):
    return page.main_frame.child_frames[0]


def test_upload_card_starts_with_its_instructions(page, upload_server):
    card = open_card(page, upload_server, "upload-card.html")
    expect(card.locator("#choose")).to_be_visible()
    expect(card.locator("#choose")).to_have_text("Choose your score")
    expect(card.get_by_role("status")).to_have_text(
        f"{TAKEN}. After you choose it, press Enter to send the "
        "message that appears in your reply box.")
    assert sent(page, "ui/notifications/size-changed")[-1]["params"]["height"] > 0


def test_upload_card_sends_only_the_start_of_a_file_that_is_too_large_and_shows_the_answer(page, upload_server):
    refusal = "This file is larger than 25 MB. Choose a smaller one."
    upload_server.upload_reply = (413, {"error": refusal})
    card = open_card(page, upload_server, "upload-card.html")
    deliver(page, {"upload_id": "ABC123"})
    card.locator("#file").set_input_files(
        files=[{"name": "big.pdf", "mimeType": "application/pdf", "buffer": b"%PDF" + b"0" * MOST_BYTES}])
    expect(card.locator("#status")).to_have_text(refusal)
    expect(card.locator("#status")).to_have_class("error")
    expect(card.locator("#choose")).to_be_visible()
    [(query, _, body)] = upload_server.uploads
    assert query == {"id": ["ABC123"], "bytes": [str(MOST_BYTES + 4)]} and body == b"%PDF" + b"0" * 4092
    assert sent(page, "ui/message") == []


def test_upload_card_sends_a_pdf_and_puts_the_message_in_the_reply_box(page, upload_server):
    card = open_card(page, upload_server, "upload-card.html")
    deliver(page, {"upload_id": "ABC123"})
    card.locator("#file").set_input_files(str(PDF))
    status = card.get_by_role("status")
    expect(status.locator("strong")).to_have_text(
        f"Got {PDF.name}. Press Enter to send the message in your reply box and go on with your PDF.")
    expect(status).to_contain_text("A quick reading usually takes a minute or two")
    expect(status).to_contain_text("If your reply box is empty, type \"I've chosen it\" and send that.")
    expect(card.locator("#status")).to_have_class("got")
    expect(card.locator("#choose")).to_be_hidden()
    [(query, device, body)] = upload_server.uploads
    assert re.fullmatch(r"[0-9a-f]{32}", device) and device == card_frame(page).evaluate("localStorage.getItem('device')")
    assert query == {"id": ["ABC123"]}
    assert body == PDF.read_bytes()
    [message] = sent(page, "ui/message")
    assert message["params"] == {"role": "user", "content": [{"type": "text", "text": f"I've chosen my score: {PDF.name}"}]}


def test_upload_card_words_a_musicxml_file_for_analysis(page, upload_server):
    upload_server.upload_reply = (200, {"kind": "musicxml"})
    card = open_card(page, upload_server, "upload-card.html")
    deliver(page, {"upload_id": "ABC123"})
    card.locator("#file").set_input_files(str(MUSICXML))
    status = card.get_by_role("status")
    expect(status.locator("strong")).to_have_text(
        f"Got {MUSICXML.name}. Press Enter to send the message in your reply box and start the analysis.")
    expect(status).not_to_contain_text("PDF")
    assert sent(page, "ui/message")[0]["params"]["content"][0]["text"] == f"I've chosen my score: {MUSICXML.name}"


def test_upload_card_shows_the_server_error_and_offers_the_button_again(page, upload_server):
    refusal = "A file was already chosen in this card. To choose another, ask Claude for a new card."
    upload_server.upload_reply = (409, {"error": refusal})
    card = open_card(page, upload_server, "upload-card.html")
    deliver(page, {"upload_id": "ABC123"})
    card.locator("#file").set_input_files(str(PDF))
    expect(card.locator("#status")).to_have_text(refusal)
    expect(card.locator("#status")).to_have_class("error")
    expect(card.locator("#choose")).to_be_visible()
    assert sent(page, "ui/message") == []


def test_upload_card_says_to_check_the_connection_when_the_upload_fails(page, upload_server):
    upload_server.upload_reply = None
    card = open_card(page, upload_server, "upload-card.html")
    deliver(page, {"upload_id": "ABC123"})
    card.locator("#file").set_input_files(str(PDF))
    expect(card.locator("#status")).to_have_text(
        "The file could not be sent. Check your connection and choose it again.")
    expect(card.locator("#status")).to_have_class("error")
    expect(card.locator("#choose")).to_be_visible()


def test_upload_card_asks_to_tell_claude_when_the_host_refuses_the_message(page, upload_server):
    card = open_card(page, upload_server, "upload-card.html")
    page.evaluate("replies['ui/message'] = { error: { code: -32000, message: 'refused' } }")
    deliver(page, {"upload_id": "ABC123"})
    card.locator("#file").set_input_files(str(PDF))
    expect(card.get_by_role("status")).to_have_text(f"Got {PDF.name}. Now tell Claude in the chat that you have chosen it.")


def test_upload_card_status_is_a_polite_live_region(page, upload_server):
    status = open_card(page, upload_server, "upload-card.html").locator("#status")
    expect(status).to_have_attribute("role", "status")
    expect(status).to_have_attribute("aria-live", "polite")


def links(server, **changes):
    files = f"{base(server)}/files/chopin"
    result = {"image_url": f"{base(server)}/page.png", "pdf_url": f"{files}.pdf", "musicxml_url": f"{files}.musicxml",
              "worksheet_url": f"{files}-worksheet.pdf", "midi_url": f"{files}.mid", "romantext_url": f"{files}.txt",
              "caption": "Analysis of bars 1–8", "shaded_bars": []}
    result.update(changes)
    return {name: value for name, value in result.items() if value is not None}


EXTRAS = {"musicxml": "MusicXML", "worksheet": "Blank worksheet", "midi": "MIDI", "romantext": "Analysis as text"}


def opened(page):
    return [message["params"]["url"] for message in sent(page, "ui/open-link")]


def test_analysis_card_shows_a_full_result_and_opens_every_download(page, server):
    card = open_card(page, server, "card.html")
    result = links(server)
    deliver(page, result)
    expect(card.get_by_text("Analysis of bars 1–8")).to_be_visible()
    expect(card.locator("#shading")).to_be_hidden()
    expect(card.locator("#rating")).to_be_hidden()
    expect(card.locator("#suggest")).to_be_visible()
    card.get_by_role("button", name="Open the page full size: Analysis of bars 1–8").click()
    card.get_by_role("button", name="Download PDF").click()
    expect(card.locator("#more")).to_be_visible()
    for name, label in EXTRAS.items():
        card.get_by_role("button", name=label, exact=True).click()
    page.wait_for_function("received.filter((m) => m.method === 'ui/open-link').length === 6")
    assert opened(page) == [result["image_url"], result["pdf_url"], *(result[f"{name}_url"] for name in EXTRAS)]


def test_analysis_card_opens_links_through_openai_when_it_is_there(page, server):
    card = open_card(page, server, "card.html", openai=True)
    result = links(server)
    deliver(page, result)
    card.locator("#open-page").click()
    card.locator("#pdf").click()
    page.wait_for_function("external_links.length === 2")
    assert page.evaluate("external_links") == [result["image_url"], result["pdf_url"]]
    assert opened(page) == []


def test_a_clean_copy_s_picture_opens_the_page_without_shading(page, server):
    card = open_card(page, server, "card.html")
    result = links(server, caption="Clean copy of the whole score", page_url=f"{base(server)}/plain.png", shaded_bars=[3])
    deliver(page, result)
    expect(card.locator("#page")).to_have_attribute("src", result["image_url"])
    card.locator("#open-page").click()
    page.wait_for_function("received.some((m) => m.method === 'ui/open-link')")
    assert opened(page) == [result["page_url"]]


def test_analysis_card_hides_downloads_it_has_no_url_for(page, server):
    card = open_card(page, server, "card.html")
    deliver(page, links(server, musicxml_url=None, worksheet_url=None, romantext_url=None))
    expect(card.locator("#midi")).to_be_visible()
    for name in ("musicxml", "worksheet", "romantext"):
        expect(card.locator(f"#{name}")).to_be_hidden()
    deliver(page, links(server, **{f"{name}_url": None for name in EXTRAS}))
    expect(card.locator("#more")).to_be_hidden()


def test_analysis_card_hides_download_pdf_without_a_pdf_url(page, server):
    card = open_card(page, server, "card.html")
    deliver(page, links(server, pdf_url=None))
    expect(card.locator("#open-page")).to_be_visible()
    expect(card.locator("#pdf")).to_be_hidden(timeout=2000)


def test_analysis_card_keys_the_shaded_bars_and_names_them_on_the_image(page, server):
    card = open_card(page, server, "card.html")
    deliver(page, links(server, caption="What I read from your score, every bar", shaded_bars=[18, 19]))
    expect(card.locator("#shading")).to_be_visible()
    expect(card.locator("#shading")).to_have_text("Shaded bars may be misread; check them against your copy.")
    description = "What I read from your score, every bar. Shaded bars, which may be misread: 18, 19"
    expect(card.get_by_role("button", name=f"Open the page full size: {description}")).to_be_visible()
    expect(card.get_by_role("img", name=description)).to_be_visible()


def test_analysis_card_still_shows_an_old_result_without_caption_or_shading(page, server):
    card = open_card(page, server, "card.html")
    deliver(page, links(server, caption=None, shaded_bars=None))
    expect(card.locator("#caption")).to_be_hidden()
    expect(card.locator("#shading")).to_be_hidden()
    expect(card.get_by_role("img", name="Engraved score")).to_be_visible()
    expect(card.get_by_role("button", name="Download PDF")).to_be_visible()


def test_analysis_card_sends_a_rating_and_says_thanks(page, server):
    card = open_card(page, server, "card.html", openai=True)
    deliver(page, links(server), {"ask_for_rating": True})
    expect(card.get_by_text("Was this analysis helpful?")).to_be_visible()
    page.evaluate("hold = true")
    card.get_by_role("button", name="Yes, helpful").click()
    expect(card.get_by_role("button", name="Yes, helpful")).to_be_disabled()
    expect(card.get_by_role("button", name="Not helpful")).to_be_disabled()
    assert first_sent(page, "tools/call")["params"] == {"name": "rate_analysis", "arguments": {"helpful": True}}
    page.evaluate("release()")
    expect(card.locator("#rating-status")).to_have_text("Thanks for telling us.")
    for element in ("#question", "#up", "#down"):
        expect(card.locator(element)).to_be_hidden()
    assert page.evaluate("widget_states") == [{"rated": True}]
    expect(card.locator("#suggest-form")).to_be_hidden()


SHARE_THE_CHAT = "To show us this chat, use its Share button, copy the link and paste it here. We can then read that chat. Please don't share a chat that holds personal details."


def test_analysis_card_asks_what_went_wrong_after_a_thumbs_down_and_says_how_to_share_the_chat(page, server):
    card = open_card(page, server, "card.html", openai=True)
    deliver(page, links(server), {"ask_for_rating": True})
    card.get_by_role("button", name="Not helpful").click()
    expect(card.locator("#rating-status")).to_have_text("Thanks for telling us. You can say what went wrong below.")
    expect(card.locator("#suggestion")).not_to_be_focused()
    expect(card.get_by_text(SHARE_THE_CHAT)).to_be_visible()


def test_analysis_card_asks_to_rate_again_when_the_rating_fails(page, server):
    card = open_card(page, server, "card.html")
    page.evaluate("replies['tools/call'] = { result: { isError: true } }")
    deliver(page, links(server), {"ask_for_rating": True})
    card.get_by_role("button", name="Not helpful").click()
    expect(card.locator("#rating-status")).to_have_text("It could not be sent; please try again.")
    expect(card.get_by_role("button", name="Yes, helpful")).to_be_enabled()
    expect(card.get_by_role("button", name="Not helpful")).to_be_enabled()
    assert first_sent(page, "tools/call")["params"]["arguments"] == {"helpful": False}


REPORT = {"report": {"text": "Something went wrong on our side, not with your score.", "reference": "a1b2c3d4"}}


def test_analysis_card_sends_a_problem_report(page, server):
    card = open_card(page, server, "card.html", openai=True)
    deliver(page, {}, REPORT)
    expect(card.get_by_text(REPORT["report"]["text"])).to_be_visible()
    expect(card.locator("#sending")).to_have_text(
        "Sends us reference a1b2c3d4 so we can look into it. Nothing from your chat is sent.")
    expect(card.locator("#open-page")).to_be_hidden()
    page.evaluate("hold = true")
    card.get_by_role("button", name="Send this problem to us").click()
    expect(card.locator("#send")).to_be_disabled()
    assert first_sent(page, "tools/call")["params"] == {"name": "report_problem", "arguments": {"reference": "a1b2c3d4"}}
    page.evaluate("release()")
    expect(card.locator("#report-status")).to_have_text("Sent. Thank you; we look at every report. You can say what went wrong below.")
    expect(card.locator("#send")).to_be_hidden()
    expect(card.locator("#sending")).to_be_hidden()
    assert page.evaluate("widget_states") == [{"reported": True}]
    expect(card.locator("#suggestion")).not_to_be_focused()
    expect(card.get_by_text(SHARE_THE_CHAT)).to_be_visible()
    page.evaluate("hold = false")
    card.locator("#suggestion").fill("https://chatgpt.com/share/0123")
    card.get_by_role("button", name="Send", exact=True).click()
    expect(card.locator("#suggest-status")).to_have_text("Sent. Thank you; we read every message.")
    assert sent(page, "tools/call")[-1]["params"] == {"name": "send_suggestion", "arguments": {"text": "https://chatgpt.com/share/0123"}}


def test_analysis_card_does_not_offer_a_sent_suggestion_again_after_a_thumbs_down(page, server):
    card = open_card(page, server, "card.html", openai=True)
    deliver(page, links(server), {"ask_for_rating": True})
    card.get_by_role("button", name="Suggest something").click()
    card.locator("#suggestion").fill("Show key changes")
    card.get_by_role("button", name="Send", exact=True).click()
    expect(card.locator("#suggest-status")).to_have_text("Sent. Thank you; we read every message.")
    card.get_by_role("button", name="Not helpful").click()
    expect(card.locator("#rating-status")).to_have_text("Thanks for telling us. You can say what went wrong below.")
    expect(card.locator("#suggestion")).not_to_be_focused()
    expect(card.locator("#suggestion")).to_have_value("")
    expect(card.get_by_role("button", name="Send", exact=True)).to_be_disabled()


def test_analysis_card_still_knows_the_rating_after_a_suggestion_is_sent(page, server):
    card = open_card(page, server, "card.html", openai=True)
    deliver(page, links(server), {"ask_for_rating": True})
    card.get_by_role("button", name="Not helpful").click()
    card.locator("#suggestion").fill("Show key changes")
    card.get_by_role("button", name="Send", exact=True).click()
    expect(card.locator("#suggest-status")).to_have_text("Sent. Thank you; we read every message.")
    assert page.evaluate("widget_states") == [{"rated": True}, {"rated": True, "suggested": True}]


def test_analysis_card_keeps_send_off_while_a_suggestion_is_on_its_way_and_a_thumbs_down_arrives(page, server):
    card = open_card(page, server, "card.html", openai=True)
    deliver(page, links(server), {"ask_for_rating": True})
    card.get_by_role("button", name="Suggest something").click()
    card.locator("#suggestion").fill("Show key changes")
    page.evaluate("hold = true")
    card.get_by_role("button", name="Send", exact=True).click()
    card.get_by_role("button", name="Not helpful").click()
    page.wait_for_function("held.length === 2")
    page.evaluate("reply(held.pop())")
    expect(card.locator("#rating-status")).to_have_text("Thanks for telling us.")
    expect(card.get_by_role("button", name="Send", exact=True)).to_be_disabled()


def test_analysis_card_gives_the_reference_when_a_report_cannot_be_sent(page, server):
    card = open_card(page, server, "card.html")
    page.evaluate("replies['tools/call'] = { result: { isError: true } }")
    deliver(page, {}, REPORT)
    card.get_by_role("button", name="Send this problem to us").click()
    expect(card.locator("#report-status")).to_have_text(
        "It could not be sent from here. You can email support@sheetmusicanalysis.com and mention reference a1b2c3d4.")
    expect(card.locator("#send")).to_be_hidden()


def test_analysis_card_sends_a_suggestion(page, server):
    card = open_card(page, server, "card.html")
    deliver(page, links(server))
    card.get_by_role("button", name="Suggest something").click()
    text = card.get_by_label("What would you like it to do? Ideas, problems, anything.")
    expect(text).to_be_focused()
    send = card.get_by_role("button", name="Send", exact=True)
    expect(send).to_be_disabled()
    text.fill("   ")
    expect(send).to_be_disabled()
    text.fill("  Show key changes  ")
    expect(send).to_be_enabled()
    page.evaluate("hold = true")
    send.click()
    expect(send).to_be_disabled()
    expect(card.get_by_role("button", name="Cancel")).to_be_disabled()
    assert first_sent(page, "tools/call")["params"] == {"name": "send_suggestion", "arguments": {"text": "Show key changes"}}
    page.evaluate("release()")
    expect(card.locator("#suggest-status")).to_have_text("Sent. Thank you; we read every message.")
    expect(card.locator("#suggest-form")).to_be_hidden()


def test_analysis_card_opens_the_box_with_a_question_for_a_returning_user(page, server):
    card = open_card(page, server, "card.html", openai=True)
    deliver(page, links(server), {"ask_for_feedback": True})
    text = card.get_by_label("You've used Sheet Music Analysis before. What is one thing you'd like it to do better?")
    expect(text).to_be_visible()
    expect(text).not_to_be_focused()
    text.fill("Louder bass")
    card.get_by_role("button", name="Send", exact=True).click()
    expect(card.locator("#suggest-status")).to_have_text("Sent. Thank you; we read every message.")
    deliver(page, links(server), {"ask_for_feedback": True})
    expect(card.locator("#suggest-form")).to_be_hidden()


DRAWN = {"drawn": {"drawn_on": "2026-12-19", "analysis": "a1b2c3d4", "proof": "0123456789abcdef"}}


def test_analysis_card_in_claude_sends_the_code_the_browser_keeps_from_chat_to_chat(page, server):
    codes = []
    for _ in range(2):
        open_card(page, server, "card.html")
        deliver(page, links(server), DRAWN)
        deliver(page, links(server), DRAWN)
        first_sent(page, "tools/call")
        call, = sent(page, "tools/call")
        assert call["params"]["name"] == "recognise_browser"
        assert call["params"]["arguments"] == {"browser": call["params"]["arguments"]["browser"], **DRAWN["drawn"]}
        codes.append(call["params"]["arguments"]["browser"])
    assert re.fullmatch(r"[0-9a-f]{32}", codes[0]) and codes[0] == codes[1]
    card = open_card(page, server, "upload-card.html")
    assert card.locator("body").evaluate("() => device()") == codes[0]


def test_analysis_card_in_claude_asks_a_returning_user_and_says_when_they_answered(page, server):
    card = open_card(page, server, "card.html")
    page.evaluate("replies['tools/call'] = { result: { structuredContent: { ask_for_feedback: true } } }")
    deliver(page, links(server), DRAWN)
    card.get_by_label("You've used Sheet Music Analysis before.").fill("Louder bass")
    card.get_by_role("button", name="Send", exact=True).click()
    expect(card.locator("#suggest-status")).to_have_text("Sent. Thank you; we read every message.")
    page.wait_for_function("received.filter((m) => m.method === 'tools/call').length === 3")
    seen, suggestion, answer = [call["params"] for call in sent(page, "tools/call")]
    assert suggestion == {"name": "send_suggestion", "arguments": {"text": "Louder bass"}}
    assert answer == {"name": "recognise_browser", "arguments": {**seen["arguments"], "answered": True}}


def test_analysis_card_without_a_browser_memory_shows_the_analysis_and_sends_no_code(page, server):
    page.add_init_script("Object.defineProperty(window, 'localStorage', { get() { throw new Error('blocked'); } })")
    card = open_card(page, server, "card.html")
    deliver(page, links(server), DRAWN)
    expect(card.get_by_role("button", name="Download PDF")).to_be_visible()
    assert not sent(page, "tools/call")


def test_analysis_card_cancel_closes_the_suggestion_form(page, server):
    card = open_card(page, server, "card.html")
    deliver(page, links(server))
    card.get_by_role("button", name="Suggest something").click()
    expect(card.locator("#suggest-form")).to_be_visible()
    card.get_by_role("button", name="Cancel").click()
    expect(card.locator("#suggest-form")).to_be_hidden()
    expect(card.get_by_role("button", name="Suggest something")).to_be_focused()


def test_analysis_card_says_how_to_send_a_suggestion_that_failed(page, server):
    card = open_card(page, server, "card.html")
    page.evaluate("replies['tools/call'] = { result: { isError: true } }")
    deliver(page, links(server))
    card.get_by_role("button", name="Suggest something").click()
    card.locator("#suggestion").fill("Show key changes")
    card.get_by_role("button", name="Send", exact=True).click()
    expect(card.locator("#suggest-status")).to_have_text(
        "It could not be sent from here. You can copy your message and email it to support@sheetmusicanalysis.com.")
    expect(card.locator("#suggest-send")).to_be_hidden()
    expect(card.get_by_role("button", name="Cancel")).to_be_enabled()
    expect(card.locator("#suggestion")).to_have_value("Show key changes")


STILL_READING = "Still reading your score: 1 min 40 s so far. What I read appears next, then the analysis."


def test_reading_card_shows_only_a_status_line_for_a_result_without_an_image(page, server):
    card = open_card(page, server, "card.html")
    deliver(page, {"status": STILL_READING})
    expect(card.get_by_text(STILL_READING)).to_be_visible()
    for element in ("#caption", "#shading", "#open-page", "#actions", "#more", "#rating", "#report", "#suggest"):
        expect(card.locator(element)).to_be_hidden()
    page.wait_for_function("received.filter((m) => m.method === 'ui/notifications/size-changed').at(-1).params.height > 20")


def test_reading_card_status_line_gives_way_to_the_reading(page, server):
    card = open_card(page, server, "card.html")
    deliver(page, {"status": STILL_READING})
    expect(card.get_by_text(STILL_READING)).to_be_visible()
    deliver(page, links(server, caption="What I read from your score, every bar"))
    expect(card.get_by_text("What I read from your score, every bar")).to_be_visible()
    expect(card.get_by_text(STILL_READING)).to_be_hidden()


CARD_CONTENT = ("#caption", "#shading", "#open-page", "#actions", "#more", "#rating", "#suggest")


def test_reading_card_status_after_a_reading_hides_the_old_reading(page, server):
    card = open_card(page, server, "card.html")
    deliver(page, links(server, shaded_bars=[3]), {"ask_for_rating": True})
    expect(card.locator("#open-page")).to_be_visible()
    deliver(page, {"status": STILL_READING})
    expect(card.get_by_text(STILL_READING)).to_be_visible()
    for element in CARD_CONTENT:
        expect(card.locator(element)).to_be_hidden()


def test_reading_card_status_after_a_reading_hides_the_old_reading_in_chatgpt(page, server):
    page.add_init_script("if (window !== window.top) window.openai = { toolOutput: %s };" % json.dumps(links(server)))
    card = open_card(page, server, "card.html")
    expect(card.locator("#open-page")).to_be_visible()
    card_frame(page).evaluate("""(status) => {
        window.openai.toolOutput = { status };
        window.dispatchEvent(new Event("openai:set_globals"));
    }""", STILL_READING)
    expect(card.get_by_text(STILL_READING)).to_be_visible()
    for element in CARD_CONTENT:
        expect(card.locator(element)).to_be_hidden()


@pytest.mark.parametrize("update", [
    "",
    "window.openai.toolResponseMetadata = { ask_for_rating: true };",
    "window.openai.toolOutput = { result: { caption: 'Analysis of the whole score' } };",
])
def test_analysis_card_keeps_a_result_from_the_host_when_chatgpt_updates_its_globals_without_a_picture(page, server, update):
    card = open_card(page, server, "card.html", openai=True)
    deliver(page, links(server))
    expect(card.locator("#open-page")).to_be_visible()
    card_frame(page).evaluate(update + "window.dispatchEvent(new Event('openai:set_globals'))")
    for element in ("#caption", "#open-page", "#actions", "#more", "#suggest"):
        expect(card.locator(element)).to_be_visible()


CHATGPT_GLOBALS = """(wrapper) => {
    window.openai.toolOutput = null;
    window.openai.toolResponseMetadata = wrapper;
    for (const name of ["safeArea", "displayMode", "theme", "maxWidth", "toolResponseMetadata"])
        window.dispatchEvent(new CustomEvent("openai:set_globals", { detail: { globals: { [name]: window.openai[name] } } }));
}"""
CHATGPT_WRAPPER = {"io.modelcontextprotocol/serverInfo": {"name": "sheet-music-analysis"},
                   "call_tool_result": {"content": [], "structuredContent": {}, "_meta": {}}}


def test_reading_card_keeps_its_problem_report_through_chatgpt_globals_updates(page, server):
    card = open_card(page, server, "card.html", openai=True)
    deliver(page, {}, REPORT)
    expect(card.get_by_text(REPORT["report"]["text"])).to_be_visible()
    card_frame(page).evaluate(CHATGPT_GLOBALS, CHATGPT_WRAPPER)
    page.wait_for_timeout(300)
    expect(card.get_by_text(REPORT["report"]["text"])).to_be_visible()
    expect(card.get_by_role("button", name="Send this problem to us")).to_be_visible()


def test_analysis_card_keeps_its_picture_and_rating_through_chatgpt_globals_updates(page, server):
    card = open_card(page, server, "card.html", openai=True)
    deliver(page, links(server), {"ask_for_rating": True})
    expect(card.locator("#rating")).to_be_visible()
    card_frame(page).evaluate(CHATGPT_GLOBALS, CHATGPT_WRAPPER)
    page.wait_for_timeout(300)
    for element in ("#caption", "#open-page", "#actions", "#rating", "#suggest"):
        expect(card.locator(element)).to_be_visible()


def test_analysis_card_reports_its_size_once_however_often_chatgpt_updates_its_globals(page, server):
    page.add_init_script("if (window !== window.top) window.openai = { toolOutput: %s };" % json.dumps(links(server)))
    card = open_card(page, server, "card.html")
    expect(card.locator("#open-page")).to_be_visible()
    page.wait_for_function("received.filter((m) => m.method === 'ui/notifications/size-changed').at(-1).params.height > 200")
    page.wait_for_timeout(500)
    settled = len(sent(page, "ui/notifications/size-changed"))
    for _ in range(5):
        card_frame(page).evaluate("window.dispatchEvent(new Event('openai:set_globals'))")
    page.wait_for_timeout(500)
    assert len(sent(page, "ui/notifications/size-changed")) == settled


def test_reading_card_shows_the_status_chatgpt_opens_it_with(page, server):
    page.add_init_script("if (window !== window.top) window.openai = { toolOutput: { status: %s } };" % json.dumps(STILL_READING))
    card = open_card(page, server, "card.html")
    expect(card.get_by_text(STILL_READING)).to_be_visible()
    expect(card.locator("#open-page")).to_be_hidden()


def test_analysis_card_takes_the_theme_from_the_host(page, server):
    open_card(page, server, "card.html")
    frame = card_frame(page)
    frame.wait_for_function("document.documentElement.dataset.theme === 'dark'")
    assert frame.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(33, 33, 33)"


@pytest.fixture(scope="module")
def performance():
    return performance_text(marked_index(MUSICXML.read_bytes()), (1, 8))


def total_clock(performance):
    now, total = 0, 0
    for token in performance.split()[1:]:
        if token[0] != "v":
            delta, length, _ = map(int, token.split("."))
            now += delta / 100
            total = max(total, now + length / 100)
    return f"{int(total) // 60}:{int(total) % 60:02d}"


def test_player_stays_hidden_until_a_performance_arrives(page, server, performance):
    card = open_card(page, server, "player.html")
    deliver(page, {"performance": "N1 div=4", "measures": [1, 8]})
    card_frame(page).wait_for_function("document.getElementById('bars').textContent === 'Bars 1–8'")
    expect(card.locator("#play")).to_be_hidden()
    deliver(page, {"performance": performance, "measures": [1, 8]})
    expect(card.locator("#play")).to_be_visible()


def test_player_shows_the_bars_the_time_and_a_44_px_play_button(page, server, performance):
    card = open_card(page, server, "player.html")
    deliver(page, {"performance": performance, "measures": [1, 8]})
    expect(card.locator("#bars")).to_have_text("Bars 1–8")
    play = card.get_by_role("button", name="Play")
    expect(play).to_be_enabled()
    box = play.bounding_box()
    assert (box["width"], box["height"]) == (44, 44)
    expect(card.locator("#time")).to_have_text(f"0:00 / {total_clock(performance)}")
    assert total_clock(performance) != "0:00"


def test_player_names_a_single_bar(page, server, performance):
    card = open_card(page, server, "player.html")
    deliver(page, {"performance": performance, "measures": [5, 5]})
    expect(card.locator("#bars")).to_have_text("Bar 5")


def test_player_shows_no_bar_label_without_measures(page, server, performance):
    card = open_card(page, server, "player.html")
    deliver(page, {"performance": performance})
    expect(card.locator("#play")).to_be_visible()
    expect(card.locator("#bars")).to_be_hidden()


READING = {"offer_analysis": True}
ANALYSE = {"role": "user", "content": [{"type": "text", "text": "Please analyse this score now."}]}


def reading(server):
    return links(server, caption="What I read from your score, every bar")


def tool_calls(page):
    return [message["params"] for message in sent(page, "tools/call")]


def test_reading_card_asks_the_chat_to_analyse_once_and_logs_the_tap(page, server):
    card = open_card(page, server, "card.html")
    deliver(page, reading(server), READING)
    expect(card.get_by_text("If the analysis has not started by itself, tap here.")).to_be_visible()
    card.get_by_role("button", name="Analyse this score").click()
    page.wait_for_function("received.some((m) => m.method === 'tools/call')")
    expect(card.locator("#analyse-status")).to_have_text(ASKED)
    expect(card.get_by_role("button", name="Analyse this score")).to_be_hidden()
    deliver(page, reading(server), READING)
    expect(card.locator("#open-page")).to_be_visible()
    expect(card.locator("#analyse")).to_be_hidden()
    page.wait_for_timeout(300)
    assert [message["params"] for message in sent(page, "ui/message")] == [ANALYSE]
    assert tool_calls(page) == [{"name": "asked_to_analyse", "arguments": {"sent": True}}]


def test_reading_card_keeps_the_button_away_once_chatgpt_holds_the_tap(page, server):
    card = open_card(page, server, "card.html", openai=True)
    deliver(page, reading(server), READING)
    card.get_by_role("button", name="Analyse this score").click()
    page.wait_for_function("received.some((m) => m.method === 'tools/call')")
    assert page.evaluate("widget_states") == [{"asked": True}]
    other = page.context.new_page()
    other.add_init_script("if (window !== window.top) window.openai = { widgetState: { asked: true }, toolOutput: %s, "
                          "toolResponseMetadata: %s };" % (json.dumps(reading(server)), json.dumps(READING)))
    again = open_card(other, server, "card.html")
    expect(again.locator("#open-page")).to_be_visible()
    expect(again.locator("#analyse")).to_be_hidden()


ASKED = "Asked the chat to analyse this score."
NOT_ASKED = 'It could not be started from here. Type "analyse this score" in the chat.'
FOLLOW_UPS = ("if (window === window.top) window.follow_ups = []; else window.openai = "
              "{ sendFollowUpMessage: (m) => { window.top.follow_ups.push(m.prompt); return Promise.resolve(); } };")


@pytest.mark.parametrize("follow_up, sent_by_chatgpt, said", [(False, [], NOT_ASKED), (True, ["Please analyse this score now."], ASKED)])
def test_reading_card_says_what_happened_when_the_host_refuses_the_message(page, server, follow_up, sent_by_chatgpt, said):
    if follow_up:
        page.add_init_script(FOLLOW_UPS)
    card = open_card(page, server, "card.html")
    page.evaluate("replies['ui/message'] = { error: { code: -32000, message: 'Message sending denied' } }")
    deliver(page, reading(server), READING)
    card.get_by_role("button", name="Analyse this score").click()
    page.wait_for_function("received.some((m) => m.method === 'tools/call')")
    expect(card.locator("#analyse-status")).to_have_text(said)
    expect(card.get_by_role("button", name="Analyse this score")).to_be_hidden()
    assert page.evaluate("window.follow_ups || []") == sent_by_chatgpt
    assert tool_calls(page) == [{"name": "asked_to_analyse", "arguments": {"sent": follow_up}}]


def test_reading_card_sends_once_when_the_host_answers_without_a_result(page, server):
    page.add_init_script(FOLLOW_UPS)
    card = open_card(page, server, "card.html")
    page.evaluate("replies['ui/message'] = { result: undefined }")
    deliver(page, reading(server), READING)
    card.get_by_role("button", name="Analyse this score").click()
    page.wait_for_function("received.some((m) => m.method === 'tools/call')")
    page.wait_for_timeout(300)
    assert len(sent(page, "ui/message")) == 1 and page.evaluate("window.follow_ups") == []
    expect(card.locator("#analyse-status")).to_have_text(ASKED)
    assert tool_calls(page) == [{"name": "asked_to_analyse", "arguments": {"sent": True}}]


def test_reading_card_stays_silent_while_the_host_has_not_answered(page, server):
    card = open_card(page, server, "card.html")
    deliver(page, reading(server), READING)
    page.evaluate("hold = true")
    card.get_by_role("button", name="Analyse this score").click()
    page.wait_for_function("received.some((m) => m.method === 'ui/message')")
    page.wait_for_timeout(300)
    expect(card.get_by_role("button", name="Analyse this score")).to_be_hidden()
    expect(card.locator("#analyse-status")).to_have_text("")
    assert tool_calls(page) == []


@pytest.mark.parametrize("structured, meta", [("analysis", {"ask_for_rating": True}), ({}, REPORT), ({"status": STILL_READING}, READING)])
def test_only_a_finished_reading_shows_the_analyse_button(page, server, structured, meta):
    card = open_card(page, server, "card.html")
    deliver(page, links(server) if structured == "analysis" else structured, meta)
    expect(card.locator("#suggest" if structured != {"status": STILL_READING} else "#status")).to_be_visible()
    expect(card.locator("#analyse")).to_have_count(1)
    expect(card.locator("#analyse")).to_be_hidden()


def test_a_reading_the_server_does_not_offer_shows_no_analyse_button(page, server):
    card = open_card(page, server, "card.html")
    deliver(page, reading(server))
    expect(card.locator("#open-page")).to_be_visible()
    expect(card.locator("#analyse")).to_be_hidden()
    expect(card.get_by_text("If the analysis has not started by itself, tap here.")).to_be_hidden()


EMPTY_GLOBALS_STORM = """(wrapper) => {
    for (let burst = 0; burst < 10; burst++) {
        window.openai.toolOutput = {};
        window.openai.toolResponseMetadata = wrapper;
        window.dispatchEvent(new CustomEvent("openai:set_globals", { detail: { globals: { toolOutput: {} } } }));
    }
}"""


@pytest.mark.parametrize("structured, meta, kept", [
    ("reading", READING, ("#open-page", "#analyse", "#suggest")),
    ({}, REPORT, ("#report", "#suggest")),
])
def test_a_card_keeps_what_it_shows_through_a_storm_of_empty_chatgpt_results(page, server, structured, meta, kept):
    card = open_card(page, server, "card.html", openai=True)
    deliver(page, reading(server) if structured == "reading" else structured, meta)
    for element in kept:
        expect(card.locator(element)).to_be_visible()
    loads = card_frame(page).evaluate("performance.getEntriesByType('resource').filter((e) => e.name.endsWith('/page.png')).length")
    card_frame(page).evaluate(EMPTY_GLOBALS_STORM, CHATGPT_WRAPPER)
    page.wait_for_timeout(300)
    for element in kept:
        expect(card.locator(element)).to_be_visible()
    assert card_frame(page).evaluate(
        "performance.getEntriesByType('resource').filter((e) => e.name.endsWith('/page.png')).length") == loads


def test_a_problem_report_chatgpt_opens_the_card_with_shows_though_its_result_is_empty(page, server):
    page.add_init_script("if (window !== window.top) window.openai = { toolOutput: {}, toolResponseMetadata: %s };" % json.dumps(REPORT))
    card = open_card(page, server, "card.html")
    expect(card.get_by_text(REPORT["report"]["text"])).to_be_visible()
