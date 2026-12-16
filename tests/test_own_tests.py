import hashlib
import http.client
import json
import urllib.parse
import urllib.request

import pytest

from server import app
from tests.test_read_in_own_request import READ_WORK, READING, lines_of, read_the_pdf, reader, serving
from tests.test_server_process import NOCTURNE, as_client, running_server

KEY = "the key of this test"
NAME = "0123456789abcdef0123456789abcdef"
MARKED = {"X-Proxy-Key": KEY, "X-Own-Test": "1", "X-Own-Ui-Domain": NAME}
PUBLIC_DOMAIN = hashlib.sha256(b"https://mcp.sheetmusicanalysis.com/mcp").hexdigest()[:32] + ".claudemcpcontent.com"


@pytest.fixture(scope="module")
def locked(tmp_path_factory):
    store = tmp_path_factory.mktemp("own-tests")
    with running_server(store, PROXY_KEY=KEY) as (url, _):
        yield url, store


def claude(server, method, params, **headers):
    return json.loads(as_client(server, "Claude-User", method, params, **headers))["result"]


def card_domains(server, **headers):
    listed = claude(server, "resources/list", {}, **headers)["resources"]
    read = [claude(server, "resources/read", {"uri": resource["uri"]}, **headers)["contents"][0] for resource in listed]
    return {item["_meta"]["ui"].get("domain") for item in listed + read if "domain" in item.get("_meta", {}).get("ui", {})}


def logged(store, event):
    return [line for line in map(json.loads, (store / "server-log.jsonl").read_text().splitlines()) if line.get("event") == event]


def uploaded_from_a_card(server, store, **headers):
    code = claude(server, "tools/call", {"name": "choose_score", "arguments": {}}, **headers)["structuredContent"]["upload_id"]
    sent = urllib.request.Request(f"{server}/upload?id={code}", data=NOCTURNE.read_bytes(), method="POST",
                                  headers={"Origin": "https://abc.claudemcpcontent.com", "X-Proxy-Key": KEY})
    assert urllib.request.urlopen(sent, timeout=30).status == 200
    return code


def test_a_call_by_our_own_address_is_logged_as_ours_with_its_cards_on_that_address_s_domain(locked):
    server, store = locked
    assert card_domains(server, **MARKED) == {f"{NAME}.claudemcpcontent.com"}
    code = uploaded_from_a_card(server, store, **MARKED)
    upload = [line for line in logged(store, "upload") if line.get("kind")]
    assert logged(store, "choose_score")[-1].get("ours") is True
    assert (store / "scores" / code).is_file() and upload[-1].get("ours") is True


def test_our_own_upload_refused_as_too_large_is_logged_as_ours(locked):
    server, store = locked
    code = claude(server, "tools/call", {"name": "choose_score", "arguments": {}}, **MARKED)["structuredContent"]["upload_id"]
    connection = http.client.HTTPConnection(urllib.parse.urlsplit(server).netloc, timeout=30)
    connection.putrequest("POST", f"/upload?id={code}")
    for name, value in {"Origin": "https://abc.claudemcpcontent.com", "X-Proxy-Key": KEY,
                        "Content-Length": str(app.MAX_SCORE_BYTES + 1)}.items():
        connection.putheader(name, value)
    connection.endheaders()
    assert connection.getresponse().status == 413
    assert [line.get("ours") for line in logged(store, "upload") if line.get("file_bytes") == app.MAX_SCORE_BYTES + 1][-1] is True


def test_our_own_call_with_arguments_the_tool_does_not_take_is_logged_as_ours(locked):
    server, store = locked
    for marks in (MARKED, {"X-Proxy-Key": KEY}):
        claude(server, "tools/call", {"name": "render_analysis", "arguments": {}}, **marks)
    rejected = [line for line in map(json.loads, (store / "server-log.jsonl").read_text().splitlines())
                if "rejected arguments" in line.get("message", "")]
    assert [line.get("ours") for line in rejected[-2:]] == [True, None]


@pytest.mark.parametrize("marks", [
    {},
    {"X-Own-Test": "1"},
    {"X-Own-Ui-Domain": NAME},
    {"X-Own-Test": "yes", "X-Own-Ui-Domain": NAME},
    {"X-Own-Test": "1", "X-Own-Ui-Domain": NAME.upper()},
    {"X-Own-Test": "1", "X-Own-Ui-Domain": NAME[:31]},
    {"X-Own-Test": "1", "X-Own-Ui-Domain": f"{NAME}.example.com"},
])
def test_a_call_without_a_whole_mark_is_a_user_s_call_with_the_public_card_domain(locked, marks):
    server, store = locked
    before = len(logged(store, "upload"))
    assert card_domains(server, **{"X-Proxy-Key": KEY, **marks}) == {PUBLIC_DOMAIN}
    uploaded_from_a_card(server, store, **{"X-Proxy-Key": KEY, **marks})
    assert not [line for line in logged(store, "upload")[before:] if "ours" in line]
    assert "ours" not in logged(store, "choose_score")[-1]


def test_without_a_proxy_key_set_no_mark_is_trusted(tmp_path):
    with running_server(tmp_path) as (server, _):
        domains = card_domains(server, **{"X-Own-Test": "1", "X-Own-Ui-Domain": NAME})
        claude(server, "tools/call", {"name": "choose_score", "arguments": {}}, **{"X-Own-Test": "1", "X-Own-Ui-Domain": NAME})
    assert domains == {PUBLIC_DOMAIN}
    assert "ours" not in logged(tmp_path, "choose_score")[-1]


def test_a_reading_started_by_our_own_call_is_logged_as_ours_on_the_machine_that_reads_it(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(app, "PROXY_KEYS", [KEY.encode()])
    with serving(app.own_tests_known(READ_WORK)) as (address, _):
        reads = reader(monkeypatch, tmp_path, reading=READING)
        monkeypatch.setattr(app, "OWN_ADDRESS", address)
        token = app.own_ui_domain_name.set(NAME)
        try:
            result = read_the_pdf()
        finally:
            app.own_ui_domain_name.reset(token)
    lines = lines_of(capsys)
    assert reads and not result.is_error
    assert [line.get("ours") for line in lines if line.get("event") in ("read_pdf", "read_pdf_work")] == [True, True]
