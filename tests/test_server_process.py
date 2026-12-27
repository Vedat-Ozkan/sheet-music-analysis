import asyncio
import base64
import hashlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import pytest
from mcp.client.client import Client

from engine import chord_count, correct, page_pictures
from engine import read_pdf as pdf_reader
from engine.render import TOO_MANY_STAFF_LINES, score_index
from kit import notetool
from server import app
from tests.test_chord_symbols import PRINTED


NOCTURNE = Path(__file__).parent / "data" / "chopin_nocturne_op9_no2.mxl"
STOPS_THE_DRAWING = Path(__file__).parent / "data/verovio-crashes/chaminade-l-absente-bar-46.musicxml"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return tmp_path_factory.mktemp("store")


def listening_ports(pid):
    sockets = set()
    for fd in Path(f"/proc/{pid}/fd").iterdir():
        try:
            sockets.add(os.readlink(fd))
        except OSError:
            pass
    rows = [line.split() for line in Path("/proc/net/tcp").read_text().splitlines()[1:]]
    return {int(row[1].split(":")[1], 16) for row in rows if row[3] == "0A" and f"socket:[{row[9]}]" in sockets}


def started_server(store, settings):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {**os.environ, "PORT": str(port), "DATA_DIR": str(store), **settings}
    env.pop("BUCKET", None)
    env.pop("K_SERVICE", None)
    with (Path(store) / "server-log.jsonl").open("a") as log_file:
        process = subprocess.Popen([sys.executable, "-m", "server.app"], env=env, stdout=log_file, stderr=subprocess.DEVNULL)
    for _ in range(480):
        if process.poll() is not None:
            return None
        if port in listening_ports(process.pid):
            return port, process
        time.sleep(0.25)
    process.kill()
    raise TimeoutError("the server did not start listening within 120 s")


@contextmanager
def running_server(store, **settings):
    for _ in range(3):
        if started := started_server(store, settings):
            break
    else:
        raise RuntimeError("the server could not take a free port three times")
    port, process = started
    try:
        yield f"http://127.0.0.1:{port}", process
    finally:
        process.terminate()
        process.wait(10)


@pytest.fixture(scope="module")
def server(store):
    with running_server(store) as (url, _):
        yield url


def test_a_get_on_the_mcp_path_is_refused_at_once(server):
    started = time.monotonic()
    request = urllib.request.Request(f"{server}/mcp", headers={"Accept": "text/event-stream"})
    with pytest.raises(urllib.error.HTTPError) as refused:
        urllib.request.urlopen(request, timeout=10)
    assert refused.value.code == 405 and refused.value.headers["Allow"] == "POST"
    assert time.monotonic() - started < 2


def test_tools_still_answer_over_post(server):
    async def tools():
        async with Client(f"{server}/mcp") as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    assert "draft_analysis" in asyncio.run(tools())


def test_tool_inputs_spell_out_every_field(server):
    async def schemas():
        async with Client(f"{server}/mcp") as client:
            return {tool.name: tool.input_schema for tool in (await client.list_tools()).tools}

    listed = asyncio.run(schemas())
    assert "render_analysis" in listed
    for name, schema in listed.items():
        assert "$ref" not in json.dumps(schema), name


def as_client(server, agent, method, params, timeout=120, **headers):
    request = urllib.request.Request(
        f"{server}/mcp", method="POST",
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
        headers={"User-Agent": agent, "Content-Type": "application/json", "Accept": "application/json, text/event-stream", **headers})
    body = urllib.request.urlopen(request, timeout=timeout).read().decode()
    return next(line[5:] for line in body.splitlines() if line.startswith("data:"))


def test_claude_is_offered_the_upload_card_score_links_and_cards_on_its_own_domain(server):
    listed = {tool["name"]: tool for tool in json.loads(as_client(server, "Claude-User", "tools/list", {}))["result"]["tools"]}
    card = json.loads(as_client(server, "Claude-User", "resources/read", {"uri": "ui://sheet-music-analysis/card-v2.html"}))
    assert set(listed) == {"choose_score", "fetch_score", "read_fetched_pdf", "draft_analysis", "correct_bars", "render_analysis",
                           "play", "draft_from_notes", "send_suggestion", "recognise_browser"}
    assert "score_file" not in listed["draft_analysis"]["inputSchema"]["properties"]
    assert set(listed["play"]["inputSchema"]["properties"]) == {"score_id", "measure_range", "tempo", "play_id", "notes"}
    assert "fetch_score" in listed["draft_analysis"]["description"] and "read_fetched_pdf" in listed["correct_bars"]["description"]
    assert "(Blank worksheet, MIDI, Analysis as text)" in listed["render_analysis"]["description"]
    assert not [name for name, tool in listed.items() if re.search("RomanText|worksheet PDF", tool["description"])]
    assert card["result"]["contents"][0]["_meta"]["ui"]["domain"].endswith(".claudemcpcontent.com")


def test_the_source_address_leads_to_the_code_that_runs(server):
    class Stay(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    with pytest.raises(urllib.error.HTTPError) as sent_on:
        urllib.request.build_opener(Stay).open(f"{server}/source", timeout=30)
    assert (sent_on.value.code, sent_on.value.headers["location"]) == (307, "https://github.com/Vedat-Ozkan/sheet-music-analysis")


def test_a_chat_can_download_the_careful_reading_kit(server):
    opening = {"notetool.py": "import argparse", "note_rules.py": "import re", "tool.md": "# Reading notes with notetool.py", "reader.md": "# Read one page of printed music"}
    for name, first_words in opening.items():
        assert urllib.request.urlopen(f"{server}/kit/{name}", timeout=30).read().decode().startswith(first_words)
    with pytest.raises(urllib.error.HTTPError) as refused:
        urllib.request.urlopen(f"{server}/kit/app.py", timeout=30)
    assert refused.value.code == 404


CAREFUL_PAGES = [(NOCTURNE.parent / f"careful/dvorak-silhouette-1-page{number}.n1").read_text() for number in (1, 2, 3)]
CHATGPT, CLAUDE = "openai-mcp/1.0.0", "Claude-User"


def read_scan(server, agent, pdf_id):
    return json.loads(as_client(server, agent, "tools/call", {"name": "read_fetched_pdf", "arguments": {"pdf_id": pdf_id}}))["result"]


def careful_call(server, agent, name, **arguments):
    return json.loads(as_client(server, agent, "tools/call", {"name": name, "arguments": arguments}))["result"]


def listed_tools(server, agent):
    return {tool["name"] for tool in json.loads(as_client(server, agent, "tools/list", {}))["result"]["tools"]}


def store_a_read_scan(tmp_path):
    pdf = (NOCTURNE.parent / "chopin-28-4-mutopia.pdf").read_bytes()
    scores = tmp_path / "scores"
    scores.mkdir()
    (scores / "SCAN1.pdf").write_bytes(pdf)
    (scores / "QUICK1N").write_bytes((NOCTURNE.parent / "chopin_prelude_op28_no4_reading.musicxml").read_bytes())
    (scores / "QUICK1N.reading").write_text(json.dumps({"pages": 3}))
    card = {"score_id": "QUICK1N", "pages": 3, "of_pages": 3, "scan": True, "measures": "1 to 25", "bars": 25, "notice": "", "image_url": "",
            "pdf_url": "", "page_images": []}
    (scores / f"pdf-card-{pdf_reader.READER}-{hashlib.sha256(pdf).hexdigest()}.json").write_text(json.dumps(card))
    typeset = pdf + b"\n"
    (scores / "TYPESET1.pdf").write_bytes(typeset)
    (scores / "TYPESET1N").write_bytes((scores / "QUICK1N").read_bytes())
    (scores / f"pdf-card-{pdf_reader.READER}-{hashlib.sha256(typeset).hexdigest()}.json").write_text(
        json.dumps({**card, "score_id": "TYPESET1N", "scan": False}))


CHOPIN_BAR_1 = correct.bars_from_musicxml((NOCTURNE.parent / "chopin_prelude_op28_no4_reading.musicxml").read_bytes(), 1)
CHOPIN_MARK = {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"}]}


def drawn_text(server, agent, score_id, **arguments):
    drawn = careful_call(server, agent, "render_analysis", score_id=score_id, annotations=CHOPIN_MARK, **arguments)
    assert not drawn.get("isError"), drawn
    return drawn["content"][-1]["text"]


def test_only_chatgpt_is_offered_the_analyse_button_on_a_reading(tmp_path):
    store_a_read_scan(tmp_path)
    with running_server(tmp_path) as (url, _):
        offered = {agent: read_scan(url, agent, "SCAN1").get("_meta", {}).get("offer_analysis") for agent in (CHATGPT, CLAUDE, "curl/8.5")}
    assert offered == {CHATGPT: True, CLAUDE: None, "curl/8.5": None}


@pytest.mark.parametrize("setting, offered_to", [(None, set()), ("chatgpt", {CHATGPT}), ("claude", {CLAUDE}),
                                                 ("chatgpt,claude", {CHATGPT, CLAUDE})])
def test_the_careful_reading_is_offered_only_on_the_platforms_it_is_switched_on_for(tmp_path, setting, offered_to):
    store_a_read_scan(tmp_path)
    with running_server(tmp_path, **({"CAREFUL_READING": setting} if setting is not None else {})) as (url, _):
        careful_tools = {"careful_reading", "use_careful_reading"}
        assert careful_tools <= listed_tools(url, CHATGPT)
        assert careful_tools & listed_tools(url, CLAUDE) == (careful_tools if CLAUDE in offered_to else set())
        for agent in (CHATGPT, CLAUDE):
            first = read_scan(url, agent, "SCAN1")["content"][-1]["text"]
            assert ("Question for the user, before any reading" in first) == (agent in offered_to), agent
            reading = read_scan(url, agent, "SCAN1")["content"][-1]["text"] if agent in offered_to else first
            assert "Question for the user" not in reading and reading.endswith("\nscore_id QUICK1N is ready for draft_analysis."), agent
            assert "careful" not in drawn_text(url, agent, "QUICK1N").lower(), agent
        steps = careful_call(url, CHATGPT, "careful_reading", score_id="QUICK1N")
        handed_in = careful_call(url, CHATGPT, "use_careful_reading", score_id="QUICK1N", pages=CAREFUL_PAGES)
        assert not steps.get("isError") and "kit/reader.md" in steps["content"][0]["text"]
        assert not handed_in.get("isError") and handed_in["content"][0]["text"].startswith("score_id: ")
        warning = app.careful_warning(3, "chatgpt")
        assert steps["content"][0]["text"].startswith("These steps are for after the user's yes to this question")
        assert f'"{warning} Shall I go ahead?"' in steps["content"][0]["text"].split("\n", 1)[0]
        assert steps["content"][0]["text"].split("\n")[1] == app.CAREFUL_STARTING_IN_GROUPS["other"].format(minutes="5 to 10", now="pages 1 and 2").rstrip("\n")
        if CLAUDE in offered_to:
            asked_in_claude, starting_in_claude = careful_call(url, CLAUDE, "careful_reading", score_id="QUICK1N")["content"][0]["text"].split("\n")[:2]
            assert f'"{app.careful_warning(3, "claude")} Shall I go ahead?"' in asked_in_claude and "usage allowance" in asked_in_claude
            assert starting_in_claude == app.CAREFUL_STARTING["claude"].format(minutes="15 to 25").rstrip("\n")


def test_the_chord_symbols_of_pages_handed_in_reach_the_table_of_notes(tmp_path):
    store_a_read_scan(tmp_path)
    page = (NOCTURNE.parent / "chord_symbols/amazing-grace-lead-sheet-page.n1").read_text()
    with running_server(tmp_path, CAREFUL_READING="chatgpt") as (url, _):
        handed_in = careful_call(url, CHATGPT, "use_careful_reading", score_id="QUICK1N", pages=[page])
        code = handed_in["content"][0]["text"].split()[1]
        drafted = careful_call(url, CHATGPT, "draft_analysis", score_id=code)
    table = "".join(part.get("text", "") for part in drafted["content"]).split("\nNOTES (", 1)[1]
    assert re.findall(r"chord symbol (\S+)@1(?!\d)", table)[:3] == ["G", "G7", "C"]
    assert "chord symbol Em@3\nm14" in table
    assert re.findall(r"chord symbol (\S+)@\d", table) == PRINTED


def test_chatgpt_keeps_its_tools_and_attachment_arguments(server):
    listed = {tool["name"]: tool for tool in json.loads(as_client(server, "openai-mcp/1.0.0", "tools/list", {}))["result"]["tools"]}
    assert set(listed) == {"draft_analysis", "render_analysis", "correct_bars", "read_pdf", "rate_analysis", "report_problem", "send_suggestion", "send_feedback",
                           "asked_to_analyse", "careful_reading", "use_careful_reading"}
    assert "pdf_file" in listed["read_pdf"]["inputSchema"]["properties"]
    assert "score_file" in listed["draft_analysis"]["inputSchema"]["properties"]


@pytest.mark.parametrize("url", ["http://example.com/score.pdf", "https://127.0.0.1/score.pdf", "https://localhost/score.pdf",
                                 "https://169.254.169.254/computeMetadata/v1/", "https://metadata.google.internal/",
                                 "https://10.0.0.1/score.pdf", "https://[::1]/score.pdf"])
def test_links_to_private_addresses_are_refused(server, url):
    result = json.loads(as_client(server, "Claude-User", "tools/call", {"name": "fetch_score", "arguments": {"url": url}}))["result"]
    assert result["isError"] and "not a public https URL" in result["content"][0]["text"]


def test_a_whole_piece_drawn_for_claude_fits_its_result_limit(server, store):
    (store / "scores").mkdir(exist_ok=True)
    (store / "scores" / "NOCTURNE").write_bytes(NOCTURNE.read_bytes())
    index = score_index(NOCTURNE.read_bytes())
    marks = [{"type": "harmony", "at": {"measure": label.measure, "beat": label.beat}, "label": label.figure, "key": label.key}
             for label in chord_count.count(index, {measure.number for measure in index.measures}).labels]
    arguments = {"name": "render_analysis", "arguments": {"score_id": "NOCTURNE", "annotations": {"annotations": marks}}}
    claude, chatgpt = (as_client(server, agent, "tools/call", arguments) for agent in ("Claude-User", "openai-mcp/1.0.0"))
    assert len(claude) < 150_000
    assert "image" in [part["type"] for part in json.loads(chatgpt)["result"]["content"]]
    content = json.loads(claude)["result"]["content"]
    assert [part["type"] for part in content] == ["text", "text"] and "left out" in content[0]["text"]
    assert json.loads(claude)["result"]["structuredContent"]["image_url"]


def test_a_reading_too_large_for_claude_still_ends_with_the_next_step(server, store):
    pdf = (NOCTURNE.parent / "chopin-28-4-mutopia.pdf").read_bytes()
    pdf_id = card_id(server)
    upload(server, pdf, pdf_id)
    page = base64.b64encode(os.urandom(60_000)).decode()
    card = {"score_id": "READ1N", "pages": 1, "scan": False, "measures": "1 to 25", "bars": 25, "notice": "",
            "image_url": "", "pdf_url": "", "page_images": [page, page]}
    (store / app.card_of(hashlib.sha256(pdf).hexdigest())).write_text(json.dumps(card))
    content = as_claude(server, "tools/call", {"name": "read_fetched_pdf", "arguments": {"pdf_id": pdf_id}})["content"]
    assert "image" in [part["type"] for part in content] and "left out" in content[-2]["text"]
    assert content[-1]["text"].endswith("\nscore_id READ1N is ready for draft_analysis.")


def damaged(written: str) -> bytes:
    opening = ("<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
               "<clef><sign>G</sign><line>2</line></clef></attributes>")
    note = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>"
    bars = "".join(f"<measure number='{number}'>{opening if number == 1 else ''}{note * 4}</measure>" for number in range(1, 9))
    score = f"<score-partwise><part-list><score-part id='P1'><part-name>P</part-name></score-part></part-list><part id='P1'>{bars}</part></score-partwise>"
    return score.replace(*written.split(" -> ")).encode()


def test_a_file_that_stops_the_drawing_step_is_called_the_files_fault_and_a_good_score_beside_it_is_answered(server, store):
    (store / "scores").mkdir(exist_ok=True)
    (store / "scores" / "DAMAGED").write_bytes(STOPS_THE_DRAWING.read_bytes())
    (store / "scores" / "NOCTURNE").write_bytes(NOCTURNE.read_bytes())
    marks = {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "C"}]}
    with ThreadPoolExecutor() as together:
        answers = [together.submit(as_client, server, agent, "tools/call", {"name": name, "arguments": arguments})
                   for agent in (CHATGPT, CLAUDE)
                   for name, arguments in (("draft_analysis", {"score_id": "DAMAGED"}), ("render_analysis", {"score_id": "DAMAGED", "annotations": marks}),
                                           ("draft_analysis", {"score_id": "NOCTURNE", "measure_range": "1-2"}))]
        results = [json.loads(answer.result())["result"] for answer in answers]
    for stopped in (results[0], results[1], results[3], results[4]):
        said = " ".join(part["text"] for part in stopped["content"] if part["type"] == "text")
        assert "could not be drawn" in said and "exporting it again" in said and "on our side" not in said
    assert results[1]["_meta"]["report"]["text"] == app.CANNOT_BE_DRAWN_FOR_CARD
    assert all(not good.get("isError") and "NOTES" in good["content"][0]["text"] for good in (results[2], results[5]))
    stopped = [line for line in logged_lines(store, "draft_analysis") if line.get("verovio")]
    assert stopped and all(line["outcome"] == "server_error" and "loadData" in line["verovio"] for line in stopped)


def test_a_staff_with_more_lines_than_any_music_has_is_refused_at_once(server, store):
    (store / "scores").mkdir(exist_ok=True)
    (store / "scores" / "LINES").write_bytes(damaged("</attributes> -> <staff-details><staff-lines id='a'>1000000000</staff-lines></staff-details></attributes>"))
    marks = {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "C"}]}
    bar = "N1 div=1 ts=4/4 ks=0\nm1 len=4\n1.1: 1 C4 D4 E4 F4"
    started = time.monotonic()
    answers = [json.loads(as_client(server, CHATGPT, "tools/call", {"name": name, "arguments": {"score_id": "LINES", **arguments}}))["result"]
               for name, arguments in (("render_analysis", {"annotations": marks}), ("draft_analysis", {}), ("correct_bars", {"replacement_bars": bar}))]
    assert time.monotonic() - started < 20
    assert all(answer["isError"] and answer["content"][0]["text"] == TOO_MANY_STAFF_LINES for answer in answers)


def as_claude(server, method, params):
    return json.loads(as_client(server, "Claude-User", method, params))["result"]


def card_id(server):
    return as_claude(server, "tools/call", {"name": "choose_score", "arguments": {}})["structuredContent"]["upload_id"]


def upload(server, data, code, origin="https://abc.claudemcpcontent.com", **headers):
    request = urllib.request.Request(f"{server}/upload?id={code}", data=data, method="POST", headers={"Origin": origin, **headers})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.headers, json.loads(response.read())
    except urllib.error.HTTPError as refused:
        return refused.code, refused.headers, json.loads(refused.read())


def test_the_upload_card_tool_shows_the_card_that_sends_to_this_server(server):
    listed = {tool["name"]: tool for tool in as_claude(server, "tools/list", {})["tools"]}
    uri = listed["choose_score"]["_meta"]["ui"]["resourceUri"]
    shown = as_claude(server, "tools/call", {"name": "choose_score", "arguments": {}})
    card = as_claude(server, "resources/read", {"uri": uri})["contents"][0]
    port = server.rsplit(":", 1)[1]
    code = shown["structuredContent"]["upload_id"]
    assert not shown.get("isError") and "the next step comes with their message" in shown["content"][0]["text"]
    assert f"{code} is the score_id for draft_analysis; for any other file it is the pdf_id for read_fetched_pdf" in shown["content"][0]["text"]
    assert f"{code} is the score_id for draft_analysis" in shown["content"][0]["text"]
    assert "choose the same file again in the card below" in shown["content"][0]["text"]
    assert card["_meta"]["ui"]["domain"].endswith(".claudemcpcontent.com")
    assert card["_meta"]["ui"]["csp"]["connectDomains"] == [f"http://localhost:{port}"]
    assert f'"http://localhost:{port}/upload"' in card["text"]


def test_a_score_chosen_in_the_card_is_kept_drafted_and_drawn_for_claude(server, store):
    score_id = card_id(server)
    too_soon = as_claude(server, "tools/call", {"name": "draft_analysis", "arguments": {"score_id": score_id}})
    status, headers, body = upload(server, NOCTURNE.read_bytes(), score_id)
    again = upload(server, NOCTURNE.read_bytes(), score_id)
    assert not too_soon.get("isError") and "has not chosen their file in the card yet" in too_soon["content"][0]["text"]
    assert status == 200 and headers["Access-Control-Allow-Origin"] == "*" and body == {"kind": "musicxml"}
    assert again[0] == 409 and "already chosen in this card" in again[2]["error"]
    assert (store / "scores" / score_id).is_file()
    drafted = as_claude(server, "tools/call", {"name": "draft_analysis", "arguments": {"score_id": score_id, "measure_range": "1-2"}})
    marks = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "Eb"}]
    drawn = as_claude(server, "tools/call", {"name": "render_analysis", "arguments": {
        "score_id": score_id, "measure_range": "1-2", "annotations": {"annotations": marks}}})
    assert not drafted.get("isError") and drafted["content"][0]["text"].startswith(f"score_id: {score_id}")
    assert not drawn.get("isError") and drawn["structuredContent"]["image_url"]


def test_a_score_saved_as_utf_16_is_kept_drafted_and_drawn(server, store):
    intermezzo = (NOCTURNE.parent / "export-brahms-118-2.musicxml").read_text(encoding="utf-8")
    score = intermezzo.replace("encoding='utf-8'", "encoding='UTF-16'", 1).encode("utf-16")
    score_id = card_id(server)
    status, _, body = upload(server, score, score_id)
    drafted = as_claude(server, "tools/call", {"name": "draft_analysis", "arguments": {"score_id": score_id, "measure_range": "1-2"}})
    marks = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "A"}]
    drawn = as_claude(server, "tools/call", {"name": "render_analysis", "arguments": {
        "score_id": score_id, "measure_range": "1-2", "annotations": {"annotations": marks}}})
    assert "encoding='UTF-16'" in score.decode("utf-16")
    assert status == 200 and body == {"kind": "musicxml"}
    assert not drafted.get("isError") and drafted["content"][0]["text"].startswith(f"score_id: {score_id}")
    assert not drawn.get("isError") and drawn["structuredContent"]["image_url"]


def test_a_pdf_chosen_in_the_card_is_kept_for_the_pdf_reader(server, store):
    pdf = (NOCTURNE.parent / "chopin-28-4-mutopia.pdf").read_bytes()
    pdf_id = card_id(server)
    status, _, body = upload(server, pdf, pdf_id)
    assert status == 200 and body == {"kind": "pdf"}
    assert (store / "scores" / f"{pdf_id}.pdf").is_file()


def test_an_upload_without_a_card_id_from_this_server_is_refused(server, store):
    unknown = upload(server, NOCTURNE.read_bytes(), "0123456789ABCDEF")
    missing = upload(server, NOCTURNE.read_bytes(), "")
    assert unknown[0] == missing[0] == 404 and "This card has expired" in unknown[2]["error"]
    assert not (store / "scores" / "0123456789ABCDEF").exists()


def test_the_upload_refuses_what_is_not_a_score_and_answers_the_browser_s_preflight(server):
    preflight = urllib.request.Request(f"{server}/upload", method="OPTIONS",
                                       headers={"Access-Control-Request-Headers": "content-type,x-device"})
    with urllib.request.urlopen(preflight, timeout=10) as response:
        assert response.status == 204 and "POST" in response.headers["Access-Control-Allow-Methods"]
        assert response.headers["Access-Control-Allow-Headers"] == "content-type, x-device"
    page = upload(server, b"<!DOCTYPE html><html><body>Sign in</body></html>", card_id(server))
    empty = upload(server, b"", card_id(server))
    assert page[0] == 415 and page[1]["Access-Control-Allow-Origin"] == "*" and page[2]["error"] == app.NOT_A_SCORE
    assert empty[0] == 415


def test_an_upload_announced_over_the_limit_is_refused_before_its_body_is_read(server):
    host, port = server.removeprefix("http://").split(":")
    code = card_id(server)
    with socket.create_connection((host, int(port)), timeout=10) as connection:
        connection.sendall(f"POST /upload?id={code} HTTP/1.1\r\nHost: x\r\nContent-Length: 30000000\r\n\r\n".encode())
        answer = b""
        while b"larger than" not in answer and (part := connection.recv(4096)):
            answer += part
    answer = answer.decode()
    assert answer.startswith("HTTP/1.1 413") and "larger than 25 MB" in answer


def test_health_still_answers(server):
    assert urllib.request.urlopen(f"{server}/health", timeout=5).read() == b"ok"


def test_with_a_proxy_key_set_only_requests_that_carry_it_are_served(tmp_path):
    with running_server(tmp_path, PROXY_KEY="the key of this test") as (locked, _):
        with pytest.raises(urllib.error.HTTPError) as no_key:
            as_client(locked, "Claude-User", "tools/list", {})
        with pytest.raises(urllib.error.HTTPError) as wrong_key:
            as_client(locked, "Claude-User", "tools/list", {}, **{"X-Proxy-Key": "another key"})
        with pytest.raises(urllib.error.HTTPError) as upload_without:
            urllib.request.urlopen(urllib.request.Request(f"{locked}/upload?id=0123456789ABCDEF", data=b"x", method="POST"), timeout=10)
        listed = json.loads(as_client(locked, "Claude-User", "tools/list", {}, **{"X-Proxy-Key": "the key of this test"}))
        health = urllib.request.urlopen(f"{locked}/health", timeout=10)
    assert no_key.value.code == wrong_key.value.code == upload_without.value.code == 403
    assert "mcp.sheetmusicanalysis.com" in no_key.value.read().decode()
    assert "draft_analysis" in {tool["name"] for tool in listed["result"]["tools"]}
    assert health.status == 200


def test_every_answer_from_our_server_carries_the_mark_the_proxy_retries_without(tmp_path):
    def answer(path, key="the key of this test", **sent):
        request = urllib.request.Request(f"{locked}{path}", headers={"X-Proxy-Key": key, "Accept": "application/json, text/event-stream",
                                                                     "Content-Type": "application/json"}, **sent)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, response.headers.get("x-answered-by")
        except urllib.error.HTTPError as refused:
            return refused.code, refused.headers.get("x-answered-by")

    listing = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}).encode()
    with running_server(tmp_path, PROXY_KEY="the key of this test") as (locked, _):
        answers = [answer("/mcp", data=listing, method="POST"), answer("/mcp", key="another key", data=listing, method="POST"),
                   answer("/mcp"), answer("/files/nothing-here.png"), answer("/health")]
    assert [status for status, _ in answers] == [200, 403, 405, 404, 200]
    assert {mark for _, mark in answers} == {"sheet-music-analysis"}


def test_a_request_without_the_key_gets_the_whole_refusal_while_its_body_is_still_arriving(tmp_path):
    size = 2_000_000

    def refused(port):
        with socket.create_connection(("127.0.0.1", port), timeout=10) as connection:
            connection.sendall(f"POST /mcp HTTP/1.1\r\nHost: x\r\nConnection: close\r\nContent-Length: {size}\r\n\r\n".encode())
            connection.sendall(b"x" * size)
            answer = b""
            while part := connection.recv(4096):
                answer += part
            return answer.decode()

    with running_server(tmp_path, PROXY_KEY="the key of this test") as (locked, _):
        answers = [refused(int(locked.rsplit(":", 1)[1])) for _ in range(10)]
    assert all(answer.startswith("HTTP/1.1 403") and "mcp.sheetmusicanalysis.com" in answer for answer in answers)


def test_a_read_meant_for_another_machine_gets_the_whole_refusal_while_its_upload_is_still_arriving(tmp_path):
    size = 2_000_000
    asked = f"POST /read-work HTTP/1.1\r\nHost: x\r\nConnection: close\r\nx-read-machine: {app.MACHINE}\r\nContent-Length: {size}\r\n\r\n"

    def refused(port):
        with socket.create_connection(("127.0.0.1", port), timeout=10) as connection:
            connection.sendall(asked.encode())
            connection.sendall(b"x" * size)
            answer = b""
            while part := connection.recv(4096):
                answer += part
            return answer.decode()

    with running_server(tmp_path) as (address, _):
        answers = [refused(int(address.rsplit(":", 1)[1])) for _ in range(10)]
    assert all(answer.startswith("HTTP/1.1 409") for answer in answers)


def test_a_request_without_the_key_whose_body_never_ends_is_refused_after_a_short_wait_and_holds_no_one_up(tmp_path):
    with running_server(tmp_path, PROXY_KEY="the key of this test") as (locked, _):
        with socket.create_connection(("127.0.0.1", int(locked.rsplit(":", 1)[1])), timeout=30) as stalled:
            stalled.sendall(b"POST /mcp HTTP/1.1\r\nHost: x\r\nConnection: close\r\nContent-Length: 10000000\r\n\r\nxx")
            started = time.monotonic()
            listed = json.loads(as_client(locked, "Claude-User", "tools/list", {}, **{"X-Proxy-Key": "the key of this test"}))
            served = time.monotonic() - started
            answer = b""
            while part := stalled.recv(4096):
                answer += part
            refused = time.monotonic() - started
    assert "draft_analysis" in {tool["name"] for tool in listed["result"]["tools"]}
    assert served < refused
    assert answer.startswith(b"HTTP/1.1 403") and refused < app.REFUSED_BODY_SECONDS + 5


def test_while_the_key_changes_the_previous_key_is_served_too(tmp_path):
    with running_server(tmp_path, PROXY_KEY="the new key", PROXY_KEY_PREVIOUS="the old key") as (changing, _):
        old = json.loads(as_client(changing, "Claude-User", "tools/list", {}, **{"X-Proxy-Key": "the old key"}))
        new = json.loads(as_client(changing, "Claude-User", "tools/list", {}, **{"X-Proxy-Key": "the new key"}))
        with pytest.raises(urllib.error.HTTPError) as other:
            as_client(changing, "Claude-User", "tools/list", {}, **{"X-Proxy-Key": "another key"})
    assert "draft_analysis" in {tool["name"] for tool in old["result"]["tools"]} & {tool["name"] for tool in new["result"]["tools"]}
    assert other.value.code == 403



NO_NOTES = ("This file has no notes in it, only empty bars. Export it again from your music program, or send a PDF "
            "of the score.")
WHOLE_BAR_REST = '<note><rest measure="yes"/><duration>4</duration></note>'
PITCHED = '<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>'
UNPITCHED = ('<note><unpitched><display-step>E</display-step><display-octave>4</display-octave></unpitched>'
             '<duration>4</duration><type>whole</type></note>')


def one_bar_score(*parts):
    listed = "".join(f'<score-part id="P{n}"><part-name>Part {n}</part-name></score-part>' for n in range(1, len(parts) + 1))
    attributes = ("<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
                  "<clef><sign>G</sign><line>2</line></clef></attributes>")
    written = "".join(f'<part id="P{n}">' + (f'<measure number="1">{attributes}{content}</measure>' if content else "") + "</part>"
                      for n, content in enumerate(parts, start=1))
    return (f'<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list>{listed}</part-list>'
            f"{written}</score-partwise>").encode()


def packed(score):
    sink = io.BytesIO()
    with zipfile.ZipFile(sink, "w") as archive:
        archive.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="score.xml"/></rootfiles></container>')
        archive.writestr("score.xml", score)
    return sink.getvalue()


WITHOUT_NOTES = {"a-whole-bar-rest": one_bar_score(WHOLE_BAR_REST), "two-silent-parts": one_bar_score(WHOLE_BAR_REST, ""),
                 "no-bars": one_bar_score(""), "packed": packed(one_bar_score(WHOLE_BAR_REST)),
                 "utf-16": one_bar_score(WHOLE_BAR_REST).decode().replace("UTF-8", "UTF-16").encode("utf-16")}


def tool_answer(server, agent, name, **arguments):
    return json.loads(as_client(server, agent, "tools/call", {"name": name, "arguments": arguments}))["result"]


def refused_plainly(answer):
    return answer.get("isError") and [part["text"] for part in answer["content"]] == [NO_NOTES]


@pytest.mark.parametrize("kind", list(WITHOUT_NOTES))
def test_a_score_with_no_notes_chosen_in_the_card_is_answered_plainly_by_every_tool_claude_gives_it_to(server, kind):
    score_id = card_id(server)
    assert upload(server, WITHOUT_NOTES[kind], score_id)[0] == 200
    answers = {name: tool_answer(server, CLAUDE, name, score_id=score_id, **arguments) for name, arguments in {
        "draft_analysis": {}, "render_analysis": {"annotations": {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "C"}]}}, "play": {}}.items()}
    assert {name for name, answer in answers.items() if refused_plainly(answer)} == set(answers), answers


def test_a_reading_with_no_notes_can_still_be_read_carefully_and_corrected(tmp_path):
    store_a_read_scan(tmp_path)
    (tmp_path / "scores" / "QUICK1N").write_bytes(one_bar_score(WHOLE_BAR_REST))
    with running_server(tmp_path, CAREFUL_READING="chatgpt") as (url, _):
        steps = careful_call(url, CHATGPT, "careful_reading", score_id="QUICK1N")
        corrected = careful_call(url, CHATGPT, "correct_bars", score_id="QUICK1N", replacement_bars="")
    assert not steps.get("isError") and "kit/reader.md" in steps["content"][0]["text"]
    assert not refused_plainly(corrected)


@pytest.mark.parametrize("kind", list(WITHOUT_NOTES))
def test_a_stored_score_with_no_notes_is_answered_plainly_to_chatgpt(server, store, kind):
    (store / "scores").mkdir(exist_ok=True)
    (store / "scores" / "NONOTES").write_bytes(WITHOUT_NOTES[kind])
    drafted = tool_answer(server, CHATGPT, "draft_analysis", score_id="NONOTES")
    drawn = tool_answer(server, CHATGPT, "render_analysis", score_id="NONOTES", annotations={"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "C"}]})
    assert refused_plainly(drafted) and refused_plainly(drawn), (drafted, drawn)


@pytest.mark.parametrize("score", [one_bar_score(PITCHED), one_bar_score(UNPITCHED), one_bar_score(WHOLE_BAR_REST, PITCHED)],
                         ids=["pitched", "percussion", "one-silent-part-among-sounding-ones"])
def test_a_score_with_any_note_is_drafted(server, score):
    score_id = card_id(server)
    upload(server, score, score_id)
    drafted = tool_answer(server, CLAUDE, "draft_analysis", score_id=score_id)
    assert not drafted.get("isError") and drafted["content"][0]["text"].startswith(f"score_id: {score_id}")


@pytest.mark.parametrize("name, arguments", [
    ("draft_analysis", {"score_file": {"download_url": "https://example.com/score.musicxml", "file_id": "file-1"}}),
    ("fetch_score", {"url": "https://example.com/score.musicxml"})])
def test_a_file_with_no_notes_that_is_attached_or_linked_is_a_user_error_with_the_sentence_as_its_reason(
        monkeypatch, tmp_path, capsys, name, arguments):
    async def download(url):
        return WITHOUT_NOTES["a-whole-bar-rest"]

    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "download", download)

    async def go():
        async with Client(app.mcp) as client:
            answered = await client.call_tool(name, arguments)
            if name == "fetch_score":
                score_id = answered.content[0].text.split("score_id: ", 1)[1].split()[0]
                answered = await client.call_tool("draft_analysis", {"score_id": score_id})
            return answered

    answered = asyncio.run(go())
    line = [json.loads(line) for line in capsys.readouterr().out.splitlines() if '"tool": "draft_analysis"' in line][-1]
    assert answered.is_error and [part.text for part in answered.content] == [NO_NOTES]
    assert (line["outcome"], line["error"], line["reason"]) == ("user_error", "ScoreError", NO_NOTES)
    if name == "draft_analysis":
        assert not list(tmp_path.glob("scores/*")) and not list(tmp_path.glob("limits/*")) and not list(tmp_path.glob("usage/*"))


AGENT_TURN = ("openai-mcp/1.0.0 (Codex)",
              {"callId": "exec-1", "itemId": "item-1", "sessionId": "session-1", "windowId": "window-1",
               "io.modelcontextprotocol/clientInfo": {"name": "openai-mcp (Codex)", "version": "1.0.0"},
               "openai/subject": "user-1"})
ORDINARY_TURN = ("openai-mcp/1.0.0",
                 {"io.modelcontextprotocol/clientInfo": {"name": "openai-mcp", "version": "1.0.0"},
                  "openai/locale": "en-US", "openai/userAgent": "Mozilla/5.0", "timezone": "America/New_York",
                  "timezone_offset_minutes": -300, "openai/subject": "user-1"})
SOMEONE_ELSE = (ORDINARY_TURN[0], {**ORDINARY_TURN[1], "openai/subject": "user-2"})
UNKNOWN_CHATGPT = (CHATGPT, {})
CLAUDE_CALL = (CLAUDE, {})


def logged_lines(store, tool):
    lines = [json.loads(line) for line in (store / "server-log.jsonl").read_text().splitlines() if line.startswith("{")]
    return [line for line in lines if line.get("tool") == tool]


def test_an_ordinary_chatgpt_turn_is_told_how_to_start_the_careful_reading_and_the_others_get_the_steps(tmp_path):
    store_a_read_scan(tmp_path)
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        answers = {}
        for name, (agent, meta) in {"agent": AGENT_TURN, "ordinary": ORDINARY_TURN, "unknown": UNKNOWN_CHATGPT,
                                    "claude": CLAUDE_CALL}.items():
            call = {"name": "careful_reading", "arguments": {"score_id": "QUICK1N"}, "_meta": meta}
            answers[name] = json.loads(as_client(url, agent, "tools/call", call))["result"]["content"][0]["text"]
    for name in ("agent", "unknown", "claude"):
        assert ("look_at_page" if name == "claude" else "kit/reader.md") in answers[name] and "If you can choose" not in answers[name], name
    ordinary = answers["ordinary"]
    assert "kit/" not in ordinary and "curl" not in ordinary and "is starting" not in ordinary
    assert ('Note for the user: "The careful reading does not work with the present setting. If you can choose Medium in a menu next to '
            'the message box, choose it and ask Sheet Music Analysis here for the careful reading. If you cannot choose it, the quick '
            'reading is what I can give you here."') in ordinary
    assert "thinking" not in ordinary
    assert "QUICK1N" not in ordinary
    assert ordinary.endswith("Meanwhile the quick reading stays as it is, and its analysis goes ahead now if it is not drawn yet.")
    lines = logged_lines(tmp_path, "careful_reading")
    assert [(line.get("route"), line["answer"]) for line in lines] == [
        ("agent", "steps"), ("ordinary", "needs_the_agent"), ("unknown", "steps"), (None, "steps")]
    assert lines[0]["user"] == lines[1]["user"] and len(lines[0]["user"]) == 16
    with running_server(tmp_path, CAREFUL_READING="chatgpt", CHATGPT_APP_NAME="sheet-music-staging") as (url, _):
        call = {"name": "careful_reading", "arguments": {"score_id": "QUICK1N"}, "_meta": SOMEONE_ELSE[1]}
        on_staging = json.loads(as_client(url, ORDINARY_TURN[0], "tools/call", call))["result"]["content"][0]["text"]
    assert "ask sheet-music-staging here for the careful reading" in on_staging


def called(server, caller, name, **arguments):
    agent, meta = caller
    return json.loads(as_client(server, agent, "tools/call", {"name": name, "arguments": arguments, "_meta": meta}))["result"]


def test_an_ordinary_turn_is_told_the_same_every_time_and_the_agent_still_gets_the_steps(tmp_path):
    store_a_read_scan(tmp_path)
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        first, second, someone_else, with_the_agent = (
            called(url, caller, "careful_reading", score_id="QUICK1N")["content"][0]["text"]
            for caller in (ORDINARY_TURN, ORDINARY_TURN, SOMEONE_ELSE, AGENT_TURN))
    assert first == second == someone_else and "If you cannot choose it, the quick reading is what I can give you here." in first
    assert "kit/" not in first and "is starting" not in first
    assert first.endswith("Meanwhile the quick reading stays as it is, and its analysis goes ahead now if it is not drawn yet.")
    assert "kit/reader.md" in with_the_agent
    assert [line["answer"] for line in logged_lines(tmp_path, "careful_reading")] == [
        "needs_the_agent", "needs_the_agent", "needs_the_agent", "steps"]


PDFS = {"scan": NOCTURNE.parent / "chopin-op67-small-page-scan.pdf", "typeset": NOCTURNE.parent / "chopin-28-4-mutopia.pdf"}
READ_PAGES = {"scan": NOCTURNE.parent / "careful/picture/28nov-medium.n1", "typeset": NOCTURNE.parent / "careful/picture/chopin-28-4.n1"}
ROUTES = {"agent": AGENT_TURN, "ordinary": ORDINARY_TURN, "unknown": UNKNOWN_CHATGPT, "claude": CLAUDE_CALL}


HOW_TO_START_AFTER_THE_ANALYSIS = (
    "\nThe reply ends with one extra: the note below. Whatever else is due of the card's downloads, the part-writing check, the piano "
    "version (each once per conversation) and a closer look comes in a later reply.\n"
    'Note for the user: "This analysis rests on a quick reading of your score, which can have mistakes that are not shaded. If you can '
    'choose Medium in a menu next to the message box, choose it and ask Sheet Music Analysis here for the careful reading: it is more '
    'accurate, but takes longer and uses a lot of your plan."')


HOW_TO_START_AFTER_A_CLEAN_COPY = HOW_TO_START_AFTER_THE_ANALYSIS.replace("This analysis rests", "This copy rests")


def store_pdfs_per_route(tmp_path, kind):
    scores = tmp_path / "scores"
    scores.mkdir()
    for number, route in enumerate(ROUTES, 1):
        for answer, extra in (("yes", b"\n" * number), ("no", b" " * number)):
            pdf = PDFS[kind].read_bytes() + extra
            (scores / f"{route.upper()}{answer.upper()}.pdf").write_bytes(pdf)
            if answer == "no":
                code = f"QUICK{route.upper()}N"
                (scores / code).write_bytes((NOCTURNE.parent / "chopin_prelude_op28_no4_reading.musicxml").read_bytes())
                card = {"score_id": code, "pages": 1, "of_pages": 1, "scan": kind == "scan", "measures": "1 to 25", "bars": 25,
                        "notice": "", "image_url": "", "pdf_url": "", "page_images": []}
                (scores / f"pdf-card-{pdf_reader.READER}-{hashlib.sha256(pdf).hexdigest()}.json").write_text(json.dumps(card))


def test_an_ordinary_turn_after_the_question_is_told_of_a_quick_reading_only_once_there_is_one(tmp_path):
    store_pdfs_per_route(tmp_path, "scan")
    with running_server(tmp_path, CAREFUL_READING="chatgpt") as (url, _):
        question = called(url, AGENT_TURN, "read_fetched_pdf", pdf_id="AGENTNO")["content"][-1]["text"]
        reading = re.search(r"careful_reading with the reading id (\w+)\.", question)[1]
        before = called(url, ORDINARY_TURN, "careful_reading", score_id=reading)["content"][0]["text"]
        called(url, ORDINARY_TURN, "read_fetched_pdf", pdf_id="AGENTNO")
        after = called(url, ORDINARY_TURN, "careful_reading", score_id=reading)["content"][0]["text"]
        again = called(url, AGENT_TURN, "read_fetched_pdf", pdf_id="AGENTNO")["content"][-1]["text"]
    assert before.endswith("Meanwhile there is no quick reading to use yet: read_fetched_pdf again with the same pdf_id gives it.")
    assert "stays" not in before
    assert after.endswith("Meanwhile the quick reading stays: score_id QUICKAGENTN is ready for draft_analysis, and its "
                          "analysis goes ahead now if it is not drawn yet.")
    assert "Question for the user" not in again and "score_id QUICKAGENTN is ready" in again


def test_the_note_after_the_analysis_is_once_per_person_only_for_a_pdf_reading_and_only_where_careful_reading_is_on(tmp_path):
    store_pdfs_per_route(tmp_path, "typeset")
    (tmp_path / "scores" / "PLAIN").write_bytes((NOCTURNE.parent / "chopin_prelude_op28_no4_reading.musicxml").read_bytes())
    with running_server(tmp_path, CAREFUL_READING="chatgpt") as (url, _):
        called(url, ORDINARY_TURN, "read_fetched_pdf", pdf_id="ORDINARYNO")
        results = [called(url, caller, "render_analysis", score_id=score, annotations=CHOPIN_MARK)
                   for caller, score in ((ORDINARY_TURN, "QUICKORDINARYN"), (SOMEONE_ELSE, "QUICKORDINARYN"),
                                         (SOMEONE_ELSE, "QUICKORDINARYN"), (ORDINARY_TURN, "PLAIN"))]
    drawn = [result["content"][-1]["text"] for result in results]
    assert all(", shown in a card. PDF: " in text and not result.get("isError") for result, text in zip(results, drawn))
    assert [text.endswith(HOW_TO_START_AFTER_THE_ANALYSIS) for text in drawn] == [True, True, False, False]
    assert "careful" not in drawn[3].lower()
    with running_server(tmp_path, CAREFUL_READING="claude") as (url, _):
        called(url, ORDINARY_TURN, "read_fetched_pdf", pdf_id="UNKNOWNNO")
        off = called(url, ORDINARY_TURN, "render_analysis", score_id="QUICKUNKNOWNN", annotations=CHOPIN_MARK)
    assert "careful" not in off["content"][-1]["text"].lower()


def test_the_note_after_a_clean_copy_speaks_of_the_copy(tmp_path):
    store_pdfs_per_route(tmp_path, "typeset")
    with running_server(tmp_path, CAREFUL_READING="chatgpt") as (url, _):
        called(url, ORDINARY_TURN, "read_fetched_pdf", pdf_id="ORDINARYNO")
        drawn = called(url, ORDINARY_TURN, "render_analysis", score_id="QUICKORDINARYN", annotations={"annotations": []}, view="clean")
    assert drawn["content"][-1]["text"].endswith(HOW_TO_START_AFTER_A_CLEAN_COPY)


def test_a_read_started_by_an_ordinary_turn_is_the_callers_quick_reading_and_the_next_agent_turn_is_not_asked(tmp_path):
    store_pdfs_per_route(tmp_path, "scan")
    with running_server(tmp_path, CAREFUL_READING="chatgpt") as (url, _):
        answers = [called(url, turn, "read_fetched_pdf", pdf_id="AGENTNO")["content"][-1]["text"]
                   for turn in (ORDINARY_TURN, AGENT_TURN)]
    assert all(answer.endswith("\nscore_id QUICKAGENTN is ready for draft_analysis.") for answer in answers)
    assert not any("Question for the user, before any reading" in answer for answer in answers)


def test_each_product_has_its_own_reading_id_for_one_pdf_and_is_told_only_its_own_call(tmp_path):
    scores = tmp_path / "scores"
    scores.mkdir()
    (scores / "SAME.pdf").write_bytes(PDFS["scan"].read_bytes())
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        said = {}
        for name in ("agent", "claude"):
            question = called(url, ROUTES[name], "read_fetched_pdf", pdf_id="SAME")["content"][-1]["text"]
            reading = re.search(r"careful_reading with the reading id (\w+)\.", question)[1]
            said[name] = reading, called(url, ROUTES[name], "draft_analysis", score_id=reading)["content"][0]["text"]
    assert said["agent"][0] != said["claude"][0]
    assert all("read_fetched_pdf again with the same pdf_id reads it" in refused for _, refused in said.values())


@pytest.mark.parametrize("kind", PDFS)
def test_every_route_that_can_read_carefully_asks_before_any_reading_and_a_yes_or_a_no_goes_on_from_there(tmp_path, kind):
    store_pdfs_per_route(tmp_path, kind)
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        for name, caller in ROUTES.items():
            asked = name != "ordinary"
            if asked:
                question = called(url, caller, "read_fetched_pdf", pdf_id=f"{name.upper()}YES")
                text = question["content"][-1]["text"]
                repeated = {"message": text} if name == "claude" else {}
                assert question["structuredContent"] == {"status": app.QUESTION_STATUS, **repeated} and "score_id:" not in text, name
                assert f"This PDF is not read yet: it has 1 page, {'a scan' if kind == 'scan' else 'typeset'}." in text, name
                assert ("takes about 15 to 25 minutes with one helper per page" in text) == (name == "claude"), name
                assert ("takes about 5 to 10 minutes, far longer than the quick one" in text) == (name != "claude"), name
                reading = re.search(r"careful_reading with the reading id (\w+)\.", text)[1]
                refused = called(url, caller, "draft_analysis", score_id=reading)
                assert refused["isError"] and "This id names a PDF that is not read yet" in refused["content"][0]["text"], name
                steps = called(url, caller, "careful_reading", score_id=reading)["content"][0]["text"]
                assert ("If they say no, the quick reading follows: read_fetched_pdf again with the same pdf_id reads the PDF."
                        in steps), name
                own = re.search(r"use_careful_reading takes this careful reading's own score_id \((\w+)\)", steps)[1]
                page = [READ_PAGES[kind].read_text()]
                handed_in = called(url, caller, "use_careful_reading", score_id=own, pages=page)
                stored = handed_in["content"][0]["text"]
                assert not handed_in.get("isError") and "my careful reading of your score" in stored, (name, stored)
                assert not called(url, caller, "draft_analysis", score_id=stored.split()[1]).get("isError"), name
            pdf_id = f"{name.upper()}NO"
            first = called(url, caller, "read_fetched_pdf", pdf_id=pdf_id)["content"][-1]["text"]
            assert ("Question for the user, before any reading" in first) == asked, name
            read = called(url, caller, "read_fetched_pdf", pdf_id=pdf_id)["content"][-1]["text"] if asked else first
            assert read.endswith(f"\nscore_id QUICK{name.upper()}N is ready for draft_analysis."), name
            assert "If you can choose" not in read, name
            first_drawn, second_drawn = (called(url, caller, "render_analysis", score_id=f"QUICK{name.upper()}N",
                                                annotations=CHOPIN_MARK)["content"][-1]["text"] for _ in range(2))
            assert first_drawn.endswith(HOW_TO_START_AFTER_THE_ANALYSIS) == (name == "ordinary"), name
            assert "careful" not in first_drawn.lower() or name == "ordinary", name
            assert "careful" not in second_drawn.lower(), name
    lines = [json.loads(line) for line in (tmp_path / "server-log.jsonl").read_text().splitlines() if line.startswith("{")]
    assert not [line for line in lines if line.get("event") == "read_pdf_work"]
    assert len(list((tmp_path / "scores").glob("pdf-card-*"))) == 4
    reads = [(line.get("route"), line.get("careful"), line.get("cached")) for line in lines if line.get("tool") == "read_fetched_pdf"]
    assert reads == [("agent", "asked", None), ("agent", "asked", None), ("agent", "no", "card"), ("ordinary", None, "card"),
                     ("unknown", "asked", None), ("unknown", "asked", None), ("unknown", "no", "card"),
                     (None, "asked", None), (None, "asked", None), (None, "no", "card")]
    assert [line.get("careful") for line in lines if line.get("tool") == "careful_reading"] == ["yes", "yes", "yes"]
    waits = [line["timings_ms"]["total"] for line in lines if line.get("tool") == "read_fetched_pdf" and line.get("careful") == "asked"]
    print(f"{kind}: time to the question, ms: {waits}")
    assert max(waits) < 2000


def test_a_claude_helper_gets_every_picture_of_a_page_inside_its_result_and_chatgpt_is_not_offered_the_tool(tmp_path):
    pdf = (NOCTURNE.parent / "mozart-k545-1-scan.pdf").read_bytes()
    digest = hashlib.sha256(pdf).hexdigest()
    (tmp_path / "scores").mkdir()
    (tmp_path / "scores" / f"pdf-{digest}.pdf").write_bytes(pdf)
    (tmp_path / "scores" / "MOZART1.reading").write_text(json.dumps({"pages": 2, "pdf_digest": digest}))
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        assert "look_at_page" in listed_tools(url, CLAUDE) and "look_at_page" not in listed_tools(url, CHATGPT)
        steps = careful_call(url, CLAUDE, "careful_reading", score_id="MOZART1")["content"][0]["text"]
        own = re.search(r"own score_id \((\w+)\)", steps)[1]
        asked = {"layout": {}, "labels": {"clefs": "G,F"}, "zoom": {"area": [1300, 1700, 300, 600], "clef": "G"}}
        for step, arguments in asked.items():
            first = careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step=step, **arguments)
            count = int(re.search(r"picture 1 of (\d+)", first["content"][-1]["text"])[1])
            for number in range(1, count + 1):
                result = careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step=step, picture=number, **arguments)
                [image] = [part for part in result["content"] if part["type"] == "image"]
                assert not result.get("isError") and image["mimeType"] == "image/webp", (step, number)
                assert len(json.dumps(result, separators=(",", ":"))) <= app.CLAUDE_RESULT_CHARS, (step, number)
            assert count > 10 if step == "labels" else count >= 1
        layout = careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step="layout")["content"][-1]["text"]
    assert "bar lines" in layout and "system 1:" in layout


def test_a_claude_caller_reads_a_page_carefully_with_tool_calls_only_and_chatgpt_keeps_its_kit_steps(tmp_path):
    pdf = (NOCTURNE.parent / "chopin-28-4-mutopia.pdf").read_bytes()
    digest = hashlib.sha256(pdf).hexdigest()
    (tmp_path / "scores").mkdir()
    (tmp_path / "scores" / f"pdf-{digest}.pdf").write_bytes(pdf)
    (tmp_path / "scores" / "PRELUDE1.reading").write_text(json.dumps({"pages": 1, "pdf_digest": digest}))
    page = (NOCTURNE.parent / "careful/picture/chopin-28-4.n1").read_text()
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        listed = {agent: {tool["name"]: tool for tool in json.loads(as_client(url, agent, "tools/list", {}))["result"]["tools"]}
                  for agent in (CLAUDE, CHATGPT)}
        steps = {agent: careful_call(url, agent, "careful_reading", score_id="PRELUDE1")["content"][0]["text"]
                 for agent in (CLAUDE, CHATGPT)}
        own = re.search(r"own score_id \((\w+)\)", steps[CLAUDE])[1]
        brief = re.search(r'Each helper\'s brief: "([^"]+)"', steps[CLAUDE])[1].replace("page N", "page 1")
        instructions = careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step="instructions")["content"][0]["text"]
        seen = [careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, **asked)["content"]
                for asked in ({"step": "layout"}, {"step": "labels", "clefs": "G,F"}, {"step": "zoom", "area": [400, 800, 400, 700]})]
        checked = careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step="check", notes=page)["content"]
        handed_in = careful_call(url, CLAUDE, "use_careful_reading", score_id=own, pages=[page])
        kit_reader = urllib.request.urlopen(f"{url}/kit/tool.md", timeout=30).read().decode()
    assert f"Call look_at_page with score_id {own}, page 1 and step instructions" in brief and len(brief.split(". ")) <= 3
    for said in (steps[CLAUDE], listed[CLAUDE]["careful_reading"]["description"]):
        assert not re.search(r"curl|kit/|python|downloaded script|code sandbox\.|in the chat's code sandbox", said), said
    assert '"A careful reading of this piece\'s 1 page' in steps[CLAUDE] and "uses a small measuring tool from Sheet Music Analysis." in steps[CLAUDE]
    assert not re.search(r"python|notetool|kit/|\.md\b|\.n1\b|sandbox|download|file you were told", instructions)
    for rule in ("## The N1 format", "## 3. What to trust", "## 4. What never to trust", "# Reading notes with look_at_page",
                 "look_at_page: step labels, clefs G,F"):
        assert rule in instructions, rule
    assert all(content[0]["type"] == "image" for content in seen)
    assert checked[0]["type"] == "image" and "0 errors, 92 pitches outside the key signature\nNot yet looked at" in checked[-1]["text"]
    assert not handed_in.get("isError") and handed_in["content"][0]["text"].startswith("score_id: ")
    assert "in the chat's code sandbox" in steps[CHATGPT] and "curl -fsSL" in steps[CHATGPT] and "kit/reader.md" in steps[CHATGPT]
    assert app.RUNS_A_TOOL in steps[CHATGPT]
    described = {agent: listed[agent]["careful_reading"]["description"] for agent in listed}
    assert "look_at_page" not in listed[CHATGPT] and "measuring script downloaded from this server" in described[CHATGPT]
    assert "a ChatGPT turn at Medium effort or higher" in described[CHATGPT] and "ChatGPT" not in described[CLAUDE]
    assert "ready for draft_analysis" in described[CHATGPT] and "new chat" not in described[CHATGPT]
    assert "python3 kit/notetool.py layout IMAGE overview.png" in kit_reader


def own_id(steps):
    return re.search(r"own score_id \((\w+)\)", steps)[1]


def asked_two_hours_ago(tmp_path, asked):
    record = tmp_path / "scores" / f"{asked}.reading"
    record.write_text(json.dumps({**json.loads(record.read_text()), "asked": time.time() - 2 * app.ASKED_FOR_SECONDS}))


def said_by(server, caller, name, **arguments):
    return called(server, caller, name, **arguments)["content"][-1]["text"]


def test_a_claude_reading_that_stopped_before_its_first_hand_in_goes_on_from_the_checked_notes_for_the_same_user_only(tmp_path):
    pdf = (NOCTURNE.parent / "mozart-k545-1-scan.pdf").read_bytes()
    notes = "N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 8 C5 4 E5 4 G5"
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        def asked_in_a_new_chat(device):
            pdf_id = card_id(url)
            assert upload(url, pdf, pdf_id, **({"x-device": device * 32} if device else {}))[0] == 200
            question = said_by(url, CLAUDE_CALL, "read_fetched_pdf", pdf_id=pdf_id)
            return question, re.search(r"careful_reading with the reading id (\w+)\.", question)[1]

        question, asked = asked_in_a_new_chat("a")
        first = said_by(url, CLAUDE_CALL, "careful_reading", score_id=asked)
        reading = own_id(first)

        def instructions(page, of=reading):
            return said_by(url, CLAUDE_CALL, "look_at_page", score_id=of, page=page, step="instructions")

        before = instructions(1)
        said_by(url, CLAUDE_CALL, "look_at_page", score_id=reading, page=1, step="check", notes=notes)
        same_chat = said_by(url, CLAUDE_CALL, "careful_reading", score_id=asked)
        question_again, asked_again = asked_in_a_new_chat("a")
        new_chat = said_by(url, CLAUDE_CALL, "careful_reading", score_id=asked_again)
        going_on = [instructions(page) for page in (1, 2)]
        others = [asked_in_a_new_chat(device) for device in ("b", None)]
        others = [(text, said_by(url, CLAUDE_CALL, "careful_reading", score_id=other)) for text, other in others]
        for _ in range(2):
            handed_in = said_by(url, CLAUDE_CALL, "use_careful_reading", score_id=reading, pages=[notes])
        finished = said_by(url, CLAUDE_CALL, "careful_reading", score_id=asked_again)
    assert "started before" not in question + first and notes not in before
    assert "what it has of page 1 is kept" in question_again
    for steps in (same_chat, new_chat):
        assert own_id(steps) == reading and "had checked for page 1 are kept" in steps
    assert going_on == [before + app.GO_ON_FROM.format(page=1, notes=notes), before]
    for text, steps in others:
        assert "started before" not in text + steps and own_id(steps) != reading
    assert "The careful reading is stored" in handed_in
    assert own_id(finished) != reading and "started before" not in finished


def test_a_finished_careful_reading_is_given_again_when_the_same_browser_sends_the_file_once_more_and_to_nobody_else(tmp_path):
    pdf, another_pdf = ((NOCTURNE.parent / name).read_bytes() for name in ("mozart-k545-1-scan.pdf", "chopin-28-4-mutopia.pdf"))
    notes = "N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 8 C5 4 E5 4 G5"
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        def sent(device, file=pdf):
            pdf_id = card_id(url)
            assert upload(url, file, pdf_id, **({"x-device": device * 32} if device else {}))[0] == 200
            return pdf_id

        def asked(pdf_id):
            return said_by(url, CLAUDE_CALL, "read_fetched_pdf", pdf_id=pdf_id)

        def read_carefully(question):
            steps = said_by(url, CLAUDE_CALL, "careful_reading", score_id=re.search(r"careful_reading with the reading id (\w+)\.", question)[1])
            for _ in range(2):
                handed_in = said_by(url, CLAUDE_CALL, "use_careful_reading", score_id=own_id(steps), pages=[notes])
            return re.search(r"score_id: (\w+)\nThe careful reading is stored", handed_in)[1]

        asked(sent("a"))
        finished = read_carefully(asked(sent("a")))
        later = sent("a")
        given = [asked(later), asked(later)]
        named_as_a_score = said_by(url, CLAUDE_CALL, "draft_analysis", score_id=later)
        anew = [asked(sent("a")), asked(later)]
        finished_anew = read_carefully(anew[0])
        given_anew = asked(sent("a"))
        others = [asked(sent("b")), asked(sent(None)), asked(sent("a", another_pdf))]
    assert all(app.READ_CAREFULLY.format(score_id=finished) + app.READ_CAREFULLY_BEFORE in answer for answer in [*given, anew[1]])
    assert "Shall I read it carefully, or quickly?" in anew[0] and finished not in anew[0]
    assert finished_anew != finished and app.READ_CAREFULLY.format(score_id=finished_anew) in given_anew
    assert app.PDF_ID_HAS_A_READING.format(kind="careful", score_id=finished) in named_as_a_score
    assert all("Shall I read it carefully, or quickly?" in answer and finished not in answer for answer in others)


def test_a_careful_reading_with_pages_nobody_read_is_not_given_again_so_that_they_can_be_read(tmp_path):
    pdf = (NOCTURNE.parent / "chopin-op67-joseffy-two-mazurkas-scan.pdf").read_bytes()
    pages = ["N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 8 C5 4 E5 4 G5", "NOT READ page=2: too blurred to make out the notes"]
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        def asked():
            pdf_id = card_id(url)
            assert upload(url, pdf, pdf_id, **{"x-device": "a" * 32})[0] == 200
            return said_by(url, CLAUDE_CALL, "read_fetched_pdf", pdf_id=pdf_id)

        steps = said_by(url, CLAUDE_CALL, "careful_reading", score_id=re.search(r"careful_reading with the reading id (\w+)\.", asked())[1])
        for _ in range(2):
            handed_in = said_by(url, CLAUDE_CALL, "use_careful_reading", score_id=own_id(steps), pages=pages)
        again = asked()
    assert "The careful reading is stored" in handed_in
    assert "Shall I read it carefully, or quickly?" in again


def test_the_quick_reading_promised_after_a_refused_hand_in_is_given_without_another_question(tmp_path):
    pdf = (NOCTURNE.parent / "mozart-k545-1-scan.pdf").read_bytes()
    scores = tmp_path / "scores"
    scores.mkdir()
    (scores / "MOZART1.pdf").write_bytes(pdf)
    (scores / "QUICK1N").write_bytes((NOCTURNE.parent / "chopin_prelude_op28_no4_reading.musicxml").read_bytes())
    (tmp_path / app.card_of(hashlib.sha256(pdf).hexdigest())).write_text(json.dumps(
        {"score_id": "QUICK1N", "pages": 4, "of_pages": 4, "scan": True, "measures": "1 to 25", "bars": 25, "notice": "", "image_url": "",
         "pdf_url": "", "page_images": []}))
    notes = "N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 8 C5 4 E5 4 G5"
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        question = said_by(url, CLAUDE_CALL, "read_fetched_pdf", pdf_id="MOZART1")
        asked = re.search(r"careful_reading with the reading id (\w+)\.", question)[1]
        asked_two_hours_ago(tmp_path, asked)
        reading = own_id(said_by(url, CLAUDE_CALL, "careful_reading", score_id=asked))
        said_by(url, CLAUDE_CALL, "look_at_page", score_id=reading, page=1, step="check", notes=notes)
        (scores / f"{asked}.reading-yes").write_text(str(time.time() - 2 * app.ASKED_FOR_SECONDS))
        refused = said_by(url, CLAUDE_CALL, "use_careful_reading", score_id=reading, pages=[notes.replace("8 C5", "4 C5")])
        quick = said_by(url, CLAUDE_CALL, "read_fetched_pdf", pdf_id="MOZART1")
    assert "the quick reading follows: read_fetched_pdf again" in refused
    assert "score_id QUICK1N is ready for draft_analysis." in quick and "Shall I read it" not in quick


def test_chatgpt_asked_for_the_same_file_on_a_later_day_offers_to_go_on_with_the_careful_reading(tmp_path):
    (tmp_path / "scores").mkdir()
    (tmp_path / "scores" / "LONG1.pdf").write_bytes((NOCTURNE.parent / "chopin-op10-1-mutopia.pdf").read_bytes())
    somebody_else = (AGENT_TURN[0], {**AGENT_TURN[1], "openai/subject": "user-2"})
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        question = said_by(url, AGENT_TURN, "read_fetched_pdf", pdf_id="LONG1")
        asked = re.search(r"careful_reading with the reading id (\w+)\.", question)[1]
        first = said_by(url, AGENT_TURN, "careful_reading", score_id=asked)
        nothing_handed_in = said_by(url, AGENT_TURN, "careful_reading", score_id=asked)
        said_by(url, AGENT_TURN, "use_careful_reading", score_id=own_id(first), pages=["NO MUSIC page=1", "NO MUSIC page=2"])
        asked_two_hours_ago(tmp_path, asked)
        (tmp_path / "scores" / f"{asked}.reading-yes").write_text(str(time.time() - 2 * app.ASKED_FOR_SECONDS))
        later = said_by(url, AGENT_TURN, "read_fetched_pdf", pdf_id="LONG1")
        steps = said_by(url, AGENT_TURN, "careful_reading", score_id=asked)
        other = said_by(url, somebody_else, "read_fetched_pdf", pdf_id="LONG1")
    assert "started before" not in question + first + other
    assert own_id(nothing_handed_in) == own_id(first) and "Where the sandbox still holds a page file" in nothing_handed_in
    assert "what it has of pages 1 and 2 is kept" in later and "Shall I read it carefully, or quickly?" in later
    assert own_id(steps) == own_id(first) and "pages 1 and 2 are read and kept" in steps and "Only page" in steps


def test_each_check_shows_the_next_close_up_not_yet_looked_at_until_every_staff_has_been_seen(tmp_path):
    store_careful_pdf(tmp_path, NOCTURNE.parent / "chopin-28-4-mutopia.pdf", "PRELUDE1")
    page = (NOCTURNE.parent / "careful/picture/chopin-28-4.n1").read_text()
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        steps = careful_call(url, CLAUDE, "careful_reading", score_id="PRELUDE1")["content"][0]["text"]
        own = re.search(r"own score_id \((\w+)\)", steps)[1]

        def check():
            content = careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step="check", notes=page)["content"]
            return content[0]["type"] == "image", content[-1]["text"]

        careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step="plain", area=[0, 2000, 300, 500])
        walked = [check()]
        while walked[-1][0] and len(walked) < 60:
            walked.append(check())
    first = walked[0][1]
    assert walked[0][0] and len(set(re.findall(r"staff (\d+\.\d+), x", first))) >= 8 and "\nThis picture is a close-up of x" in first
    assert len({re.search(r"close-up of x \d+-\d+, y \d+-\d+", text)[0] for _, text in walked[:-1]}) == len(walked) - 1 > 8
    assert not walked[-1][0] and "Not yet looked at" not in walked[-1][1]
    assert walked[-1][1].endswith("0 errors, 92 pitches outside the key signature")


def test_each_close_up_a_check_shows_is_the_whole_area_it_names(tmp_path):
    from PIL import Image

    users = NOCTURNE.parent / "users"
    if not users.exists():
        pytest.skip(f"{users} holds users' files kept out of the repository")
    store_careful_pdf(tmp_path, users / "trio-four-staves-scan-mostly-shaded.pdf", "TRIO1")

    def size(content):
        return Image.open(io.BytesIO(base64.b64decode(content[0]["data"]))).size

    with running_server(tmp_path, CAREFUL_READING="claude") as (url, _):
        own = re.search(r"own score_id \((\w+)\)", careful_call(url, CLAUDE, "careful_reading", score_id="TRIO1")["content"][0]["text"])[1]
        shown = []
        while len(shown) < 60:
            content = careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step="check", notes="N1 page=1 div=4 ts=4/4 ks=0")["content"]
            if content[0]["type"] != "image":
                break
            area = [int(v) for v in re.search(r"close-up of x (\d+)-(\d+), y (\d+)-(\d+)", content[-1]["text"]).groups()]
            plain = careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step="plain", area=area)["content"]
            shown.append((area, size(content), size(plain), "picture 1 of 1" in plain[-1]["text"]))
    assert len(shown) > 4 and "Not yet looked at" not in content[-1]["text"]
    assert all(dealt == alone and one for _, dealt, alone, one in shown)


def store_careful_pdf(tmp_path, path, reading, pages=1):
    pdf = path.read_bytes()
    digest = hashlib.sha256(pdf).hexdigest()
    (tmp_path / "scores").mkdir(exist_ok=True)
    (tmp_path / "scores" / f"pdf-{digest}.pdf").write_bytes(pdf)
    (tmp_path / "scores" / f"{reading}.reading").write_text(json.dumps({"pages": pages, "pdf_digest": digest}))


def test_look_at_page_answers_only_claude_with_the_careful_reading_on_and_says_what_is_wrong_with_a_request(tmp_path):
    store_careful_pdf(tmp_path, NOCTURNE.parent / "chopin-28-4-mutopia.pdf", "PRELUDE1")
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        own = re.search(r"own score_id \((\w+)\)", careful_call(url, CLAUDE, "careful_reading", score_id="PRELUDE1")["content"][0]["text"])[1]
        refused = careful_call(url, CHATGPT, "look_at_page", score_id=own, page=1, step="instructions")

        def look(**arguments):
            result = careful_call(url, CLAUDE, "look_at_page", score_id=own, **{"page": 1, **arguments})
            return bool(result.get("isError")), result["content"][-1]["text"]

        answers = {
            "page 0": look(page=0, step="layout"), "page 2": look(page=2, step="layout"),
            "X0 above X1": look(step="zoom", area=[800, 500, 100, 300]), "empty area": look(step="zoom", area=[500, 500, 100, 300]),
            "three numbers": look(step="zoom", area=[500, 800, 100]), "outside the page": look(step="zoom", area=[0, 9000, 0, 300]),
            "clefs with a space": look(step="labels", clefs="G, F"), "a bad change": look(step="labels", clefs="G,F", clef_changes="1.2=G"),
            "a key in words": look(step="labels", clefs="G,F", key="E minor"),
            "notes too long": look(step="check", notes="m1 len=4\n" * 20_000), "no notes": look(step="check"),
            "picture 0": look(step="layout", picture=0), "picture 99": look(step="layout", picture=99),
        }
        checked = look(step="check", notes=(NOCTURNE.parent / "careful/picture/chopin-28-4.n1").read_text())
        labels = look(step="labels", clefs="G,F", key="1#")
        zoom = look(step="zoom", area=[400, 800, 400, 700])
        above_the_staves = look(step="zoom", area=[400, 800, 0, 40])
    with running_server(tmp_path, CAREFUL_READING="chatgpt") as (url, _):
        switched_off = careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step="instructions")
    for result in (refused, switched_off):
        assert result.get("isError") and result["content"][0]["text"] == app.NOT_HERE
    for name, (error, text) in answers.items():
        assert "calling again" not in text and "Traceback" not in text, name
        assert error or name == "outside the page", name
    assert answers["outside the page"][1] == "area [X0, X1, Y0, Y1] must lie inside the page, which is 2480 pixels wide and 3508 pixels high."
    assert answers["notes too long"][1] == app.CHECK_NEEDS.format(most=app.NOTES_MOST) and answers["X0 above X1"][1] == app.AREA_NEEDS
    assert answers["clefs with a space"][1] == answers["a bad change"][1] == answers["a key in words"][1] == app.LABELS_NEED
    assert re.fullmatch(r"This step of page 1 has (\d+) picture\(s\); picture takes a number from 1 to \1\.", answers["picture 99"][1])
    assert not checked[0] and "0 errors, 92 pitches outside the key signature\nNot yet looked at" in checked[1]
    assert above_the_staves == (False, page_pictures.ZOOM_NOT_MADE)
    for _, text in (labels, zoom):
        assert ".png" not in text and "--" not in text
    assert re.search(r"\bF#\d", labels[1]) and not re.search(r"\bF\d", labels[1])
    assert "picture 1 of 24, crop s1_1." in labels[1] and " crop s1_2: bars" in labels[1]
    lines = [json.loads(line) for line in (tmp_path / "server-log.jsonl").read_text().splitlines() if line.startswith("{")]
    measured = [line for line in lines if line.get("event") == "look_at_page" and "worked" in line]
    assert measured and all({"waited", "worked"} <= set(line) for line in measured)


def test_a_page_without_staves_is_answered_in_plain_words_with_the_page_itself(tmp_path):
    users = NOCTURNE.parent / "users"
    if not users.exists():
        pytest.skip(f"{users} holds users' files kept out of the repository")
    store_careful_pdf(tmp_path, users / "padrino-classical-guitar.pdf", "TITLE1")
    with running_server(tmp_path, CAREFUL_READING="claude") as (url, _):
        own = re.search(r"own score_id \((\w+)\)", careful_call(url, CLAUDE, "careful_reading", score_id="TITLE1")["content"][0]["text"])[1]
        results = [careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, **arguments)
                   for arguments in ({"step": "layout"}, {"step": "labels", "clefs": "G"}, {"step": "zoom", "area": [100, 400, 100, 400]})]
    for result in results:
        assert not result.get("isError") and result["content"][0]["type"] == "image"
        assert result["content"][-1]["text"].endswith(page_pictures.UNMEASURABLE) and ".png" not in result["content"][-1]["text"]


def test_a_page_the_tool_cannot_trace_is_shown_with_rulers_and_read_from_plain_close_ups(tmp_path):
    store_careful_pdf(tmp_path, NOCTURNE.parent / "mozart-sonatas-peters-title-pages-scan.pdf", "TITLES1", pages=4)
    store_careful_pdf(tmp_path, NOCTURNE.parent / "chopin-28-4-mutopia.pdf", "PRELUDE1")
    crashed = NOCTURNE.parent / "users" / "hymn-phone-photo-tilted-measuring-crashed.pdf"
    if crashed.exists():
        store_careful_pdf(tmp_path, crashed, "HYMN1", pages=2)
    with running_server(tmp_path, CAREFUL_READING="claude") as (url, _):
        def look(reading, **arguments):
            own = re.search(r"own score_id \((\w+)\)", careful_call(url, CLAUDE, "careful_reading", score_id=reading)["content"][0]["text"])[1]
            return careful_call(url, CLAUDE, "look_at_page", score_id=own, **arguments)

        unmeasured = [look("TITLES1", page=1, step="layout"), *([look("HYMN1", page=2, step="layout")] if crashed.exists() else [])]
        close_up = look("TITLES1", page=1, step="plain", area=[300, 1300, 800, 1400])
        traced_page = look("PRELUDE1", page=1, step="plain")
        outside = look("PRELUDE1", page=1, step="plain", area=[0, 9000, 0, 300])
    for result in unmeasured:
        assert not result.get("isError") and result["content"][0]["type"] == "image"
        assert result["content"][-1]["text"].endswith(page_pictures.UNMEASURABLE)
    for result in (close_up, traced_page):
        assert not result.get("isError") and result["content"][0]["type"] == "image"
        assert notetool.PLAIN in result["content"][-1]["text"]
    assert ", plain close-up" in close_up["content"][-1]["text"]
    assert ", the page" in traced_page["content"][-1]["text"]
    assert outside["content"][-1]["text"].startswith("area [X0, X1, Y0, Y1] must lie inside the page")


def test_a_page_whose_helper_stopped_is_built_from_the_last_list_it_checked_and_the_check_counts_the_key(tmp_path):
    store_careful_pdf(tmp_path, NOCTURNE.parent / "chopin-28-4-mutopia.pdf", "PRELUDE1")
    page = (NOCTURNE.parent / "careful/picture/chopin-28-4.n1").read_text()
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        steps = careful_call(url, CLAUDE, "careful_reading", score_id="PRELUDE1")["content"][0]["text"]
        own = re.search(r"own score_id \((\w+)\)", steps)[1]
        stopped = careful_call(url, CLAUDE, "use_careful_reading", score_id=own, pages=["NOT READ page=1: the helper stopped"])
        wrong_key = "".join(careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step="check", picture=number,
                                         notes=page.replace(" ks=1s", " ks=3f", 1))["content"][-1]["text"] for number in (1, 2))
        careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step="check", notes=page)
        careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step="check", notes=page.replace("m1 len=48\n", "m1 len=48\n1.1: 4 C4\n", 1))
        own_verdict = careful_call(url, CLAUDE, "use_careful_reading", score_id=own, pages=["NOT READ page=1: too blurred to make out"])
        handed_in = careful_call(url, CLAUDE, "use_careful_reading", score_id=own, pages=["NOT READ page=1: the helper stopped"])
    assert stopped.get("isError") and "every helper answered NOT READ" in stopped["content"][0]["text"]
    assert "KEY DIFFERS in system 1" in wrong_key and "ks=3f" in wrong_key
    said = handed_in["content"][0]["text"]
    assert not handed_in.get("isError") and said.startswith("score_id: ")
    assert "The reading of page 1 stopped before it was finished, so I used what it had written so far (page 1: 26 bars)" in said
    assert "could not make out" not in said and own_verdict.get("isError")


def test_a_band_counts_as_seen_only_for_the_pictures_of_it_the_helper_asked_for(tmp_path):
    path = Path(__file__).parent / "data" / "users" / "trombone-duet-soft-staff-lines-traced-wrong.pdf"
    if not path.exists():
        pytest.skip("the user's file is not on this computer")
    store_careful_pdf(tmp_path, path, "DUET1", pages=4)
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        steps = careful_call(url, CLAUDE, "careful_reading", score_id="DUET1")["content"][0]["text"]
        own = re.search(r"own score_id \((\w+)\)", steps)[1]
        layout = careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step="layout")["content"][-1]["text"]
        band = [int(v) for v in re.search(r"band 1: area \[(\d+), (\d+), (\d+), (\d+)\]", layout).groups()]

        def check():
            return careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step="check", notes="N1 page=1 div=4 ts=4/4 ks=0\n")["content"][-1]["text"]

        first = careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step="plain", area=band)["content"][-1]["text"]
        count = int(re.search(r"picture 1 of (\d+)", first)[1])
        after_one = check()
        for number in range(2, count + 1):
            careful_call(url, CLAUDE, "look_at_page", score_id=own, page=1, step="plain", area=band, picture=number)
        after_all = check()
    assert count > 1 and "band 1, x" in after_one and "band 1, x" not in after_all


@pytest.mark.parametrize("reader, promised", [("homr", True), ("", False)])
def test_photos_are_promised_only_where_homr_reads_scans(tmp_path, reader, promised):
    with running_server(tmp_path, SCAN_READER=reader) as (url, _):
        card = as_claude(url, "resources/read", {"uri": app.UPLOAD_CARD_URI})["contents"][0]["text"].split("<script>")[0]
        shown = [json.dumps(as_claude(url, "tools/list", {})), as_client(url, CHATGPT, "tools/list", {}), card]
    for text in shown:
        assert ("photo of one printed page" in text) == ("JPEG" in text) == promised and "MIDI" in text
    assert (".heic" in card) == promised


@pytest.mark.parametrize("groups", [((1, 2, 3, 4, 5, 6), (7, 8)), ((7, 8), (3, 4), (5, 6), (1, 2)), ((1, 2, 3, 4, 5, 6, 7, 8),) * 3])
def test_groups_handed_in_by_calls_at_the_same_moment_end_in_one_whole_score_counted_once(tmp_path, groups):
    (tmp_path / "scores").mkdir()
    (tmp_path / "scores" / "PRELUDE1.reading").write_text(json.dumps({"pages": 8}))
    (tmp_path / "scores" / "PRELUDE1").write_bytes(NOCTURNE.read_bytes())
    groups = [[f"N1 page={page} div=1 ts=4/4 ks=0\nm{page} len=4\n1.1: 4 C4" for page in group] for group in groups]
    with running_server(tmp_path, CAREFUL_READING="chatgpt,claude") as (url, _):
        steps = careful_call(url, CLAUDE, "careful_reading", score_id="PRELUDE1")["content"][0]["text"]
        own = re.search(r"own score_id \((\w+)\)", steps)[1]

        def handed_in(pages):
            return careful_call(url, CLAUDE, "use_careful_reading", score_id=own, pages=pages)["content"][0]["text"]

        with ThreadPoolExecutor(len(groups)) as calls:
            answers = list(calls.map(handed_in, groups))
        again = [handed_in(pages) for pages in groups]
    whole = {answer for answer in answers if "The careful reading is stored: measures 1 to 8." in answer}
    assert len(whole) == 1 and set(again) == whole
    assert sum(json.loads(path.read_text())["draft"] for path in tmp_path.glob("usage/*.json")) == 1
