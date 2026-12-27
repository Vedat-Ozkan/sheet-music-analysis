import asyncio
import base64
import gzip
import hashlib
import io
import json
import re
import sys
import threading
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import anyio
import pikepdf
import pypdfium2
import pytest
from mcp.client.client import Client
from PIL import Image, ImageOps

from engine import tint
from engine.annotate import render
from engine import read_pdf as pdf_reader
from server import app

DATA = Path(__file__).parent / "data"
PDF = (DATA / "chopin-28-4-mutopia.pdf").read_bytes()
READING = (DATA / "chopin_prelude_op28_no4_reading.musicxml").read_bytes()
NOCTURNE = (DATA / "chopin_nocturne_op9_no2.mxl").read_bytes()
ATTACHED = {"pdf_file": {"download_url": "https://example.com/score.pdf", "file_id": "file-1"}}


@pytest.fixture
def server(monkeypatch, tmp_path):
    async def download(url):
        return PDF

    def read(data):
        return pdf_reader.PdfReading(READING, 1, False, [], [{"setting": 0, "outcome": "done"}])

    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "download", download)
    monkeypatch.setattr(app.pdf_reader, "read_pdf", read)
    return app.store


def call(name, arguments):
    async def go():
        async with Client(app.mcp) as client:
            return await client.call_tool(name, arguments)

    return anyio.run(go)


def text_of(result):
    return " ".join(part.text for part in result.content if part.type == "text")


def charged(store, kind):
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    raw = store.get(f"usage/{day}.json")
    return json.loads(raw).get(kind, 0) if raw else 0


def counted_for(store, person):
    raw = store.get(f"limits/{datetime.now(timezone.utc):%Y-%m-%d}.json")
    return json.loads(raw).get(person, 0) if raw else 0


def score_id_of(result):
    return text_of(result).split("score_id: ", 1)[1].split()[0]


def test_the_stored_card_keeps_the_bar_count_the_release_before_needs_for_its_doubt_warning(server):
    call("read_pdf", ATTACHED)
    card = json.loads(server.get(app.card_of(hashlib.sha256(PDF).hexdigest())))
    assert (card["bars"], len(card["shaded_bars"])) == (25, 1)


def test_a_pdf_reading_states_its_bars_so_the_model_can_ask_for_real_ranges(server, capsys):
    result = call("read_pdf", ATTACHED)
    assert "The score has measures 0 to 24" in text_of(result)
    line = [line for line in logged(capsys, "read_pdf") if line.get("event") == "read_pdf_work"][-1]
    assert (line["bars"], line["bars_shaded"]) == (25, 1)
    assert line["page_points"] and line["image_pixels"] and "scan" in line


def stored_file(url):
    return app.store.get(f"files/{url.rsplit('/', 1)[1]}")


def bars_and_notes(data):
    root = ET.fromstring(data)
    return [(bar.get("number"), len(bar.findall("note"))) for bar in root.find("part").findall("measure")]


def without_the_music_file(server):
    key = app.card_of(hashlib.sha256(PDF).hexdigest())
    card = json.loads(server.get(key))
    del card["musicxml_url"]
    server.put(key, json.dumps(card).encode())
    return key


def test_a_new_pdf_reading_offers_its_music_file_on_the_card_only(server):
    first = call("read_pdf", ATTACHED)
    url = first.structured_content["musicxml_url"]
    kept = server.get(f"scores/{score_id_of(first)}")
    assert bars_and_notes(stored_file(url)) == bars_and_notes(kept) and "<harmony" not in stored_file(url).decode()
    again = call("read_pdf", ATTACHED)
    assert again.structured_content["musicxml_url"] == url
    without_the_music_file(server)
    assert text_of(call("read_pdf", ATTACHED)) == text_of(again) and url not in text_of(again)


def test_a_reading_stored_without_a_music_file_comes_back_as_it_was_stored(server, monkeypatch):
    call("read_pdf", ATTACHED)
    key = without_the_music_file(server)
    stored = server.get(key)
    monkeypatch.setattr(app.jobs, "export_musicxml", lambda *_: pytest.fail("a stored reading made a file"))
    result = call("read_pdf", ATTACHED)
    assert not result.is_error and "musicxml_url" not in result.structured_content and server.get(key) == stored


def test_a_music_file_that_cannot_be_made_never_costs_the_reading(server, monkeypatch, capsys):
    def broken(*_):
        raise ValueError("no")

    monkeypatch.setattr(app.jobs, "export_musicxml", broken)
    new = call("read_pdf", ATTACHED)
    assert not new.is_error and "musicxml_url" not in new.structured_content and new.structured_content["image_url"]
    assert [line["export_error"] for line in logged(capsys, "read_pdf") if "export_error" in line] == ["ValueError"]


CLEAN = {"annotations": {"annotations": []}, "view": "clean"}
ONE_CHORD = {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"}]}


def test_drawing_with_no_marks_draws_nothing_and_asks_whether_a_copy_or_the_analysis_is_wanted(server, capsys):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    result = call("render_analysis", {"score_id": score_id, "annotations": {"annotations": []}, "measure_range": "1-4"})
    assert result.is_error and [part.type for part in result.content] == ["text"]
    text = text_of(result)
    assert text.startswith("Nothing is drawn: the annotation list is empty.")
    assert f'render_analysis with score_id {score_id}, view "clean" and an empty annotation list' in text
    assert f"draft_analysis with score_id {score_id}" in text
    assert "no question is needed" in text and 'Question for the user: "Would you like a clean copy' in text
    assert logged(capsys, "render_analysis")[-1]["error"] == "NothingToDraw" and charged(server, "render") == 0


def test_marks_sent_with_the_clean_copy_are_not_dropped_silently(server, capsys):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    result = call("render_analysis", {"score_id": score_id, "annotations": ONE_CHORD, "view": "clean"})
    assert result.is_error and [part.type for part in result.content] == ["text"]
    assert text_of(result).startswith("Nothing is drawn: a clean copy has no marks, and the annotation list has 1.")
    assert logged(capsys, "render_analysis")[-1]["error"] == "MarksOnACleanCopy" and charged(server, "render") == 0


def test_a_clean_copy_is_drawn_without_marks_and_without_a_word_of_analysis(server, monkeypatch, capsys):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    drawings = []
    monkeypatch.setattr(app.jobs, "render", lambda *args, **kwargs: drawings.append(render(*args, **kwargs)) or drawings[-1])
    result = call("render_analysis", {"score_id": score_id, **CLEAN, "measure_range": "17-20"})
    assert not result.is_error and [part.type for part in result.content] == ["image", "text"]
    links = result.structured_content
    assert sorted(links) == ["caption", "image_url", "midi_url", "musicxml_url", "page_url", "pdf_url", "shaded_bars"]
    assert (links["caption"], links["shaded_bars"]) == ("Clean copy of bars 17\u201320", [18])
    text = text_of(result)
    assert "Clean copy, measures 17-20, shown in a card." in text and app.CLEAN_COPY in text
    assert 'Note for the user: "The shaded bars (18) may have been misread, so check them against your own copy;' in text
    for words in ("their analysis", "callout", "Bars without a chord mark", "Blank worksheet", "Analysis as text", "harmony labels", "view clean"):
        assert words not in text
    [drawing] = drawings
    assert tint.FLAG_BAR in drawing.svgs[0] and 'class="page-key"' in drawing.svgs[-1]
    line = logged(capsys, "render_analysis")[-1]
    assert (line["outcome"], line["view"], line["annotations"], line["harmony"]) == ("ok", "clean", 0, 0)
    assert "chords_missing" not in line or line["chords_missing"] is None
    assert charged(server, "render") == 1
    kept = server.get(f"files/{links['musicxml_url'].rsplit('/', 1)[1]}")
    assert bars_and_notes(kept) == bars_and_notes(server.get(f"scores/{score_id}")) and b"<harmony" not in kept


def kept_file(server, url):
    return server.get(f"files/{url.rsplit('/', 1)[1]}")


def is_shaded(picture):
    return any(count > 200 and red > 240 and red - blue > 25
               for count, (red, _, blue) in picture.convert("RGB").getcolors(picture.width * picture.height))


def downloads(server, score_id, view="clean", annotations=CLEAN["annotations"], bars="all"):
    drawn = call("render_analysis", {"score_id": score_id, "annotations": annotations, "view": view, "measure_range": bars})
    links = drawn.structured_content
    pdf = pypdfium2.PdfDocument(kept_file(server, links["pdf_url"]))
    words = " ".join(" ".join(page.get_textpage().get_text_range() for page in pdf).split())
    pictures = {name: Image.open(io.BytesIO(kept_file(server, links[name]))) for name in ("image_url", "page_url") if name in links}
    return drawn, words, {"pdf": any(is_shaded(page.render(scale=1).to_pil()) for page in pdf)} | {
        name: is_shaded(picture) for name, picture in pictures.items()}


def test_the_downloads_of_a_clean_copy_name_the_doubtful_bar_at_the_foot_and_only_the_card_shades_it(server):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    drawn, words, shaded = downloads(server, score_id)
    assert shaded == {"image_url": True, "page_url": False, "pdf": False}
    assert words.endswith("Bar 18 may have been misread; check it against your own copy.")
    assert f"PNG: {drawn.structured_content['page_url']}\n" in text_of(drawn)
    _, words, shaded = downloads(server, score_id, "all", ONE_CHORD)
    assert shaded == {"image_url": True, "pdf": True} and "check it against the original" in words


def test_a_long_list_of_doubtful_bars_is_written_out_in_full_at_the_foot(server):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    server.put(app.shaded_key(score_id), json.dumps([1, 2, 3, 5, 7, 9, 10, 12, 14, 16, 18, 20, 22, 24]).encode())
    _, words, shaded = downloads(server, score_id)
    assert words.endswith("Bars 1 to 3, 5, 7, 9, 10, 12, 14, 16, 18, 20, 22 and 24 may have been misread; check them against your own copy.")
    assert shaded == {"image_url": True, "page_url": False, "pdf": False}
    _, words, _ = downloads(server, score_id, bars="4-8")
    assert words.endswith("Bars 5 and 7 may have been misread; check them against your own copy.")


def test_a_clean_copy_without_doubtful_bars_has_no_line_at_the_foot(server):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    drawn, words, shaded = downloads(server, score_id, bars="1-8")
    assert "misread" not in words and shaded == {"image_url": False, "pdf": False}
    assert f"PNG: {drawn.structured_content['image_url']}\n" in text_of(drawn)


def test_a_clean_copy_of_a_reading_says_what_may_be_missing_and_one_of_a_music_file_does_not(server):
    missing = 'Note for the user: "The title, words, slurs and some signs of your score may be missing."'
    score_id = score_id_of(call("read_pdf", ATTACHED))
    server.put("scores/TYPED", READING)
    assert missing in text_of(call("render_analysis", {"score_id": score_id, **CLEAN}))
    assert "missing" not in text_of(call("render_analysis", {"score_id": "TYPED", **CLEAN}))
    assert "may be missing" not in text_of(call("render_analysis", {"score_id": score_id, "annotations": ONE_CHORD}))


FILES_ARE_THE_ORIGINAL = 'Note for the user: "The MusicXML and MIDI files hold your original score, not the piano version."'


def test_a_piano_version_says_its_music_files_are_the_original_score(server):
    server.put("scores/QUARTET", (DATA / "mozart-quartet-k155-reading.musicxml").read_bytes())
    bars = {"score_id": "QUARTET", "measure_range": "1-4"}
    piano = call("render_analysis", {**bars, "piano": True, **CLEAN})
    assert FILES_ARE_THE_ORIGINAL in text_of(piano)
    assert len(ET.fromstring(kept_file(server, piano.structured_content["musicxml_url"])).findall("part")) == 4
    assert FILES_ARE_THE_ORIGINAL in text_of(call("render_analysis", {**bars, "piano": True, "annotations": ONE_CHORD}))
    for other in (CLEAN, {"annotations": ONE_CHORD}):
        assert "original score" not in text_of(call("render_analysis", {**bars, **other}))


def test_the_sentence_on_the_music_files_comes_with_the_midi_link_when_the_musicxml_cannot_be_made(server, monkeypatch):
    def fails(*_):
        raise ValueError

    monkeypatch.setattr(app.jobs, "export_musicxml", fails)
    server.put("scores/TYPED", READING)
    drawn = call("render_analysis", {"score_id": "TYPED", "measure_range": "1-4", "piano": True, **CLEAN})
    assert not drawn.is_error and "midi_url" in drawn.structured_content and FILES_ARE_THE_ORIGINAL in text_of(drawn)


def test_a_clean_piano_version_says_what_it_leaves_out_whatever_the_score_came_from(server):
    leaves_out = 'Note for the user: "This piano version leaves out the title, slurs, pedal marks and some other signs of your score. It may also leave out some inner notes where two hands cannot reach them all. The words of a song stay only when the voice has most of the melody."'
    server.put("scores/TYPED", (DATA / "triplet_mayer.musicxml").read_bytes())
    for score_id in ("TYPED", score_id_of(call("read_pdf", ATTACHED))):
        drawn = text_of(call("render_analysis", {"score_id": score_id, "piano": True, "measure_range": "1-4", **CLEAN}))
        assert leaves_out in drawn and "may be missing" not in drawn
        assert "leaves out" not in text_of(call("render_analysis", {"score_id": score_id, "measure_range": "1-4", **CLEAN}))
        analysed = text_of(call("render_analysis", {"score_id": score_id, "piano": True, "measure_range": "1-4", "annotations": ONE_CHORD}))
        assert "leaves out" not in analysed and "This piano version may leave out some inner notes" in analysed


FILES_HOLD_MORE = "The downloaded files hold more bars than the card shows. Of those, "
FILE_HOLDS_ALL = "The MusicXML file holds the whole score. "


@pytest.mark.parametrize("marks, view, bars, why", [
    ([{**ONE_CHORD["annotations"][0], "views": ["harmony"]}], "form", "1-8", "marks not shown in view \"form\": 1"),
    (ONE_CHORD["annotations"], "all", "5-8", "marks outside bars 5-8: 1"),
    ([{**ONE_CHORD["annotations"][0], "at": {"measure": 99, "beat": 1}}], "all", "all", "marks that do not fit the score: 1"),
    ([ONE_CHORD["annotations"][0], {**ONE_CHORD["annotations"][0], "at": {"measure": 99, "beat": 1}},
      {"type": "cadence", "at": {"measure": 12, "beat": 1}, "label": "HC"}], "form", "1-8",
     "marks not shown in view \"form\": 1; marks outside bars 1-8: 1; marks that do not fit the score: 1"),
    ([{"type": "phrase", "start": {"measure": 1, "beat": 1}, "end": {"measure": 1, "beat": 1}, "label": "A"}], "form", "1-4",
     "marks that draw nothing, such as a phrase that ends where it begins: 1"),
    ([{"type": "phrase", "start": {"measure": 2, "beat": 1}, "end": {"measure": 2, "beat": 1}, "label": "first theme"},
      {"type": "phrase", "start": {"measure": 9, "beat": 1}, "end": {"measure": 12}, "label": "B"}], "all", "1-4",
     "marks outside bars 1-4: 1; marks that draw nothing, such as a phrase that ends where it begins: 1"),
])
def test_an_analysis_none_of_whose_marks_would_be_on_the_page_is_not_drawn(server, capsys, marks, view, bars, why):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    result = call("render_analysis", {"score_id": score_id, "annotations": {"annotations": marks}, "view": view, "measure_range": bars})
    assert result.is_error and [part.type for part in result.content] == ["text"]
    text = text_of(result)
    assert text.startswith(f"Nothing is drawn: no mark on the list would be on the page ({why}).")
    assert ("Measure 99 does not exist" in text) == ("do not fit" in why)
    assert f'render_analysis with score_id {score_id}, view "clean" and an empty annotation list' in text
    assert 'Question for the user: "Would you like a clean copy' in text
    assert logged(capsys, "render_analysis")[-1]["error"] == "NoMarkOnThePage"


def test_a_callout_alone_is_drawn(server):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    marks = [{"type": "callout", "at": {"measure": 1, "beat": 1}, "number": 1}]
    assert not call("render_analysis", {"score_id": score_id, "annotations": {"annotations": marks}, "measure_range": "1-4"}).is_error


def with_doubtful_bars(server, bars):
    server.put("scores/LONG", NOCTURNE)
    server.put(app.shaded_key("LONG"), json.dumps(bars).encode())
    return "LONG"


def test_the_card_speaks_only_of_the_shaded_bars_it_shows_and_the_reply_and_the_pdf_of_all(server):
    drawn, words, shaded = downloads(server, with_doubtful_bars(server, [2, 30, 31]))
    assert drawn.structured_content["shaded_bars"] == [2] and shaded == {"image_url": True, "page_url": False, "pdf": False}
    assert "Bars 2, 30 and 31 may have been misread; check them against your own copy." in words
    assert 'Note for the user: "The shaded bars (2) may have been misread' in text_of(drawn)
    assert f'Note for the user: "{FILES_HOLD_MORE}bars 30 and 31 may have been misread; check them against your own copy."' in text_of(drawn)
    drawn, words, _ = downloads(server, with_doubtful_bars(server, [30]))
    assert drawn.structured_content["shaded_bars"] == [] and "The shaded bars" not in text_of(drawn)
    assert FILES_HOLD_MORE + "bar 30 may have been misread; check it against your own copy." in text_of(drawn)
    assert "Bar 30 may have been misread; check it against your own copy." in words


def test_an_analysis_calls_shaded_only_the_bars_shaded_on_the_pages_it_shows(server):
    beyond = call("render_analysis", {"score_id": with_doubtful_bars(server, [30]), "annotations": ONE_CHORD})
    assert beyond.structured_content["shaded_bars"] == [] and "The shaded bars" not in text_of(beyond)
    assert FILES_HOLD_MORE + "bar 30 may have been misread; check it against your own copy." in text_of(beyond)
    both = call("render_analysis", {"score_id": with_doubtful_bars(server, [2, 30]), "annotations": ONE_CHORD})
    assert both.structured_content["shaded_bars"] == [2] and "The shaded bars (2) may have been misread, so their analysis" in text_of(both)
    assert FILES_HOLD_MORE + "bar 30 may have been misread; check it against your own copy." in text_of(both)


def test_an_excerpt_names_the_doubtful_bars_the_whole_score_file_holds_besides(server):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    for arguments in (CLEAN, {"annotations": ONE_CHORD}):
        drawn = call("render_analysis", {"score_id": score_id, "measure_range": "1-8", **arguments})
        assert FILE_HOLDS_ALL + "Bar 18 may have been misread; check it against your own copy." in text_of(drawn)
        assert drawn.structured_content["shaded_bars"] == [] and "The shaded bars" not in text_of(drawn)
        assert bars_and_notes(kept_file(server, drawn.structured_content["musicxml_url"]))[18][0] == "18"
    shows_them = text_of(call("render_analysis", {"score_id": score_id, **CLEAN, "measure_range": "17-20"}))
    assert FILES_HOLD_MORE not in shows_them and FILE_HOLDS_ALL not in shows_them
    server.put(app.partial_key(score_id), json.dumps({"caption": "", "warning": "Pages are missing."}).encode())
    lacks_pages = text_of(call("render_analysis", {"score_id": score_id, "measure_range": "1-8", **CLEAN}))
    assert FILES_HOLD_MORE + "bar 18" in lacks_pages and FILE_HOLDS_ALL not in lacks_pages


def test_the_reading_card_speaks_only_of_the_shaded_bars_it_shows(server, monkeypatch):
    mozart = gzip.decompress((DATA / "pdf_warnings/mozart_k545_scan_reading.musicxml.gz").read_bytes())
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda data: pdf_reader.PdfReading(mozart, 4, True, [], [{"setting": 0, "outcome": "done"}]))
    for _ in range(2):
        shown = call("read_pdf", ATTACHED).structured_content["shaded_bars"]
        assert shown and shown == [bar for bar in asyncio.run(app.shaded_bars(score_id_of(call("read_pdf", ATTACHED)))) if bar <= shown[-1]]
        assert shown[-1] < 60


def test_a_pdf_made_without_the_pdf_tools_follows_the_normal_one(server, monkeypatch):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    normal = call("render_analysis", {"score_id": score_id, **CLEAN}).structured_content["pdf_url"]
    monkeypatch.setitem(sys.modules, "cairosvg", None)
    plain = call("render_analysis", {"score_id": score_id, **CLEAN}).structured_content["pdf_url"]
    normal, plain = (pypdfium2.PdfDocument(kept_file(server, url)) for url in (normal, plain))
    assert len(normal) == len(plain) and [page.get_size() for page in plain] == [pytest.approx((612, 792), abs=1)] * len(plain)
    assert "misread" in normal[len(normal) - 1].get_textpage().get_text_range() and not plain[0].get_textpage().get_text_range()
    for pages in zip(normal, plain):
        one, other = (ImageOps.invert(page.render(scale=1).to_pil().convert("L")).point(lambda ink: 255 * (ink > 60)).getbbox() for page in pages)
        assert other == pytest.approx(one, abs=3)
    assert not any(is_shaded(page.render(scale=1).to_pil()) for page in plain)


@pytest.mark.parametrize("arguments, name", [(CLEAN, "clean-copy"), ({"annotations": ONE_CHORD}, "analysis")])
def test_the_files_of_a_clean_copy_are_named_after_it(server, arguments, name):
    from starlette.requests import Request

    score_id = score_id_of(call("read_pdf", ATTACHED))
    links = call("render_analysis", {"score_id": score_id, **arguments}).structured_content
    for key, ending in (("image_url", "png"), ("page_url", "png"), ("pdf_url", "pdf"), ("musicxml_url", "musicxml"), ("midi_url", "mid")):
        if key in links:
            request = Request({"type": "http", "method": "GET", "path_params": {"name": links[key].rsplit("/", 1)[1]}, "headers": []})
            assert anyio.run(app.files, request).headers["content-disposition"].endswith(f'filename="{name}.{ending}"')


def test_a_stored_reading_of_unknown_kind_gets_the_sentence_of_a_quick_reading(server):
    server.put("scores/OLD", READING)
    server.put(app.shaded_key("OLD"), b"[18]")
    assert app.MAY_BE_MISSING in text_of(call("render_analysis", {"score_id": "OLD", **CLEAN}))


def test_marks_that_fit_are_drawn_and_the_rest_are_listed(server):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    marks = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"},
             {"type": "harmony", "at": {"measure": 99, "beat": 1}, "label": "V"}]
    result = call("render_analysis", {"score_id": score_id, "annotations": {"annotations": marks}, "measure_range": "1-4"})
    assert not result.is_error
    assert "annotations[1] (harmony): Measure 99 does not exist" in text_of(result)


def test_a_request_turned_away_before_any_work_is_not_charged(server):
    result = call("render_analysis", {"score_id": "NOSUCHSCORE", "annotations": {"annotations": []}})
    assert result.is_error and "No score has that id" in text_of(result)
    assert charged(server, "render") == 0


def test_a_failed_correction_shows_the_bars_as_they_are_now(server):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    result = call("correct_bars", {"score_id": score_id, "replacement_bars": "N1 div=24 ts=2/2 ks=1\nm3 len=96\n1.1: 24 C4\n"})
    assert result.is_error
    assert "The score's current notes for measures 3, in" in text_of(result)
    assert "\nm3 len=" in text_of(result)


def test_a_pdf_that_cannot_be_read_says_what_to_try_next(server, monkeypatch):
    def unreadable(data):
        raise pdf_reader.ReadError("No music could be read from this PDF", [{"setting": 0, "outcome": "no music"}])

    monkeypatch.setattr(app.pdf_reader, "read_pdf", unreadable)
    result = call("read_pdf", ATTACHED)
    assert "a MusicXML file" in text_of(result)
    assert text_of(result).startswith("This call failed: no music was read, so there is no score_id")
    assert server.get(f"failed/{hashlib.sha256(PDF).hexdigest()}.pdf") == PDF


def test_a_pdf_that_cannot_be_read_is_not_read_or_charged_again_when_sent_again(server, monkeypatch):
    reads = []

    def unreadable(data):
        reads.append(data)
        raise pdf_reader.ReadError("No music could be read from this PDF", [{"setting": 0, "outcome": "no music", "exit_code": 0}],
                                   lasting=True)

    monkeypatch.setattr(app.pdf_reader, "read_pdf", unreadable)
    first = call("read_pdf", ATTACHED)
    pages = charged(server, "pdf_page")
    again = call("read_pdf", ATTACHED)
    assert len(reads) == 1 and charged(server, "pdf_page") == pages
    assert text_of(again) == text_of(first) and report_of(again) == report_of(first)


def test_a_pdf_whose_reading_failed_for_a_passing_reason_is_read_again_when_sent_again(server, monkeypatch):
    reads = []

    def too_slow(data):
        reads.append(data)
        raise pdf_reader.ReadError("Reading this PDF took too long", [{"setting": 0, "outcome": "timeout"}])

    monkeypatch.setattr(app.pdf_reader, "read_pdf", too_slow)
    call("read_pdf", ATTACHED)
    call("read_pdf", ATTACHED)
    assert len(reads) == 2


def test_a_scan_too_small_to_read_tells_the_user_in_the_card_too(server, monkeypatch):
    too_small = pdf_reader.SCAN_TOO_SMALL.format("3 pixels", pdf_reader.SHARP_SCAN_INTERLINE)
    def unreadable(data):
        raise pdf_reader.ScanTooSmall(too_small, [{"setting": 0, "outcome": "timeout", "interlines": {1: [11]}}])

    monkeypatch.setattr(app.pdf_reader, "read_pdf", unreadable)
    result = call("read_pdf", ATTACHED)
    assert text_of(result).startswith("This call failed: no music was read") and too_small in text_of(result)
    assert report_of(result)["text"] == too_small + "."


def test_losing_the_copy_of_an_unread_pdf_does_not_change_what_the_user_is_told(server, monkeypatch, capsys):
    def unreadable(data):
        raise pdf_reader.ReadError("No music could be read from this PDF", [{"setting": 0, "outcome": "no music"}])

    def no_failed_copies(key, data, keep=server.put):
        if key.startswith("failed/"):
            raise OSError("bucket down")
        keep(key, data)

    monkeypatch.setattr(app.pdf_reader, "read_pdf", unreadable)
    monkeypatch.setattr(server, "put", no_failed_copies)
    result = call("read_pdf", ATTACHED)
    assert "a MusicXML file" in text_of(result) and report_of(result)
    assert [line for line in logged(capsys, "read_pdf") if line.get("event") == "read_pdf_work"][-1]["failed_copy_lost"]


def test_a_whole_piece_comes_back_as_one_pdf_with_every_mark(server):
    server.put("scores/NOCTURNE", NOCTURNE)
    marks = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "Eb"},
             {"type": "harmony", "at": {"measure": 35, "beat": 1}, "label": "V"}]
    result = call("render_analysis", {"score_id": "NOCTURNE", "annotations": {"annotations": marks}})
    assert not result.is_error
    assert "Left out" not in text_of(result)
    pdf = pikepdf.open(io.BytesIO(server.get("files/" + result.structured_content["pdf_url"].rsplit("/", 1)[1])))
    assert len(pdf.pages) > 1


def test_numbers_of_marks_left_out_refer_to_the_list_the_model_sent(server):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    marks = [{"type": "harmony", "at": {"measure": 99, "beat": 1}, "label": "V"},
             {"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"},
             {"type": "harmony", "at": {"measure": 98, "beat": 1}, "label": "V"}]
    result = call("render_analysis", {"score_id": score_id, "annotations": {"annotations": marks}, "measure_range": "1-4"})
    assert "annotations[0] (harmony): Measure 99" in text_of(result)
    assert "annotations[2] (harmony): Measure 98" in text_of(result)


def test_an_alternative_with_the_wrong_number_of_chords_is_left_out_and_the_rest_drawn(server, chopin, chopin_annotations, capsys):
    server.put("scores/NOCTURNE", NOCTURNE)
    marks = chopin_annotations.model_dump(exclude_none=True)["annotations"]
    alternative = {"type": "alternative", "start": {"measure": 6, "beat": 1}, "end": {"measure": 6}, "label": "c: V7 i iv"}
    result = call("render_analysis", {"score_id": "NOCTURNE", "annotations": {"annotations": marks + [alternative]}, "measure_range": "1-8"})
    assert not result.is_error
    assert f"annotations[{len(marks)}] (alternative): its label has 3 chords" in text_of(result)
    assert "Left out" in text_of(result) and "position" not in text_of(result)
    assert base64.b64decode(result.content[0].data) == render(chopin, chopin_annotations, measures=(1, 8), key=True).png(1)
    assert logged(capsys, "render_analysis")[-1]["left_out"] == 1


def logged(capsys, tool):
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    return [line for line in lines if line.get("tool") == tool or line.get("event") == f"{tool}_work"]


def test_a_crash_while_reading_a_pdf_is_a_server_error_with_the_reference_the_user_sees(server, monkeypatch, capsys):
    def crash(data):
        raise RuntimeError("injected")

    monkeypatch.setattr(app.pdf_reader, "read_pdf", crash)
    result = call("read_pdf", ATTACHED)
    lines = logged(capsys, "read_pdf")
    calls = [line for line in lines if line.get("tool") == "read_pdf"]
    assert calls[-1]["outcome"] == "server_error" and calls[-1]["severity"] == "ERROR"
    assert f"reference {calls[-1]['reference']}" in text_of(result)


def test_a_long_pdf_reads_its_first_pages_and_says_which(server, monkeypatch):
    pages_read = []

    def read(data):
        pages_read.append(len(pdf_reader.open_pdf(data).pages))
        return pdf_reader.PdfReading(READING, pages_read[-1], False, [], [])

    def pdf_of(count):
        source = pikepdf.open(DATA / "mozart-sonatas-peters-title-pages-scan.pdf")
        pdf = pikepdf.new()
        for _ in range(count):
            pdf.pages.append(source.pages[2])
        out = io.BytesIO()
        pdf.save(out)
        return out.getvalue()

    async def download(url):
        return pdf_of(27)

    monkeypatch.setattr(app, "download", download)
    monkeypatch.setattr(app.pdf_reader, "read_pdf", read)
    result = call("read_pdf", ATTACHED)
    assert pages_read == [pdf_reader.READ_PAGES]
    assert f"Pages {pdf_reader.READ_PAGES + 1}-27 were not read, to keep the wait short" in text_of(result)
    assert charged(server, "pdf_page") == pdf_reader.READ_PAGES


def test_title_pages_are_left_out_of_the_reading_and_the_count(server, monkeypatch):
    pages_read = []

    def read(data):
        pages_read.append(len(pdf_reader.open_pdf(data).pages))
        return pdf_reader.PdfReading(READING, pages_read[-1], True, [], [])

    async def download(url):
        return (DATA / "mozart-sonatas-peters-title-pages-scan.pdf").read_bytes()

    monkeypatch.setattr(app, "download", download)
    monkeypatch.setattr(app.pdf_reader, "read_pdf", read)
    result = call("read_pdf", ATTACHED)
    assert pages_read == [2]
    assert "Pages 1-2 have no music." in text_of(result) and "were read" not in text_of(result)
    assert charged(server, "pdf_page") == 2


def test_a_whole_score_draft_shows_the_drawing_format_before_the_long_tables(server):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    text = text_of(call("draft_analysis", {"score_id": score_id}))
    assert len(text) > 10000
    example = text.index('{"type": "harmony", "at": {"measure": 1')
    assert example < 500
    line = text[example:].split("\n", 1)[0].rstrip(".")
    marks = json.loads("[" + line + "]")
    result = call("render_analysis", {"score_id": score_id, "annotations": {"annotations": marks}, "measure_range": "1-8"})
    assert not result.is_error
    assert "Left out" not in text_of(result)


def test_an_unknown_view_is_refused_before_it_is_charged(server):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    marks = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"}]
    result = call("render_analysis", {"score_id": score_id, "annotations": {"annotations": marks}, "measure_range": "1-4", "view": "full"})
    assert result.is_error and "view must be one of all, harmony, voice_leading, form" in text_of(result)
    assert charged(server, "render") == 0


def test_the_log_tells_an_unknown_view_from_an_empty_list(server, capsys):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    mark = {"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"}
    call("render_analysis", {"score_id": score_id, "annotations": {"annotations": [mark]}, "view": "full"})
    call("render_analysis", {"score_id": score_id, "annotations": {"annotations": []}})
    assert [line["error"] for line in logged(capsys, "render_analysis")] == ["UnknownView", "NothingToDraw"]


def test_a_view_in_other_case_and_a_range_with_a_long_dash_are_drawn(server):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    marks = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"}]
    result = call("render_analysis", {"score_id": score_id, "annotations": {"annotations": marks}, "measure_range": "1–4", "view": "Harmony"})
    assert not result.is_error
    assert "Analysis, measures 1-4, view harmony" in text_of(result)
    assert result.structured_content["caption"] == "Analysis of bars 1–4, harmony only"


def test_a_whole_score_draft_gives_its_instructions_before_the_method_and_the_notes_last(server):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    text = text_of(call("draft_analysis", {"score_id": score_id}))
    assert text.index("HOW THE NOTES ARE USED") < 1000
    assert text.index("HOW THE NOTES ARE USED") < text.index("## Method") < text.index("NOTES (one row")
    assert "a short sentence before each says what is happening" in app.INSTRUCTIONS
    assert app.INSTRUCTIONS.index("asked before going on.") < 512
    assert "score_id and pdf_id are for tool calls only; replies do not show them to the user." in app.INSTRUCTIONS
    assert "ask which bars they want" not in text and "asks which bars" not in text
    assert "do not stop to ask which bars" in text


def test_the_worksheet_and_the_midi_are_made_when_first_opened_and_the_analysis_as_text_with_the_drawing(server):
    from starlette.requests import Request

    score_id = score_id_of(call("read_pdf", ATTACHED))
    marks = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"}]
    result = call("render_analysis", {"score_id": score_id, "annotations": {"annotations": marks}, "measure_range": "1-4"})
    links = result.structured_content
    names = {key: links[key].rsplit("/", 1)[1] for key in ("worksheet_url", "midi_url", "romantext_url")}
    assert server.get(f"files/{names['worksheet_url']}") is None and server.get(f"files/{names['midi_url']}") is None
    assert server.get(f"files/{names['romantext_url']}").startswith(b"Time Signature")
    server.delete(f"scores/{score_id}")

    def opened(name):
        request = Request({"type": "http", "method": "GET", "path_params": {"name": name}, "headers": []})
        return anyio.run(app.files, request)

    response = opened(names["worksheet_url"])
    assert response.status_code == 200 and response.body.startswith(b"%PDF")
    assert server.get(f"files/{names['worksheet_url']}") == response.body
    played = opened(names["midi_url"])
    assert played.status_code == 200 and played.body.startswith(b"MThd") and server.get(f"files/{names['midi_url']}") == played.body
    assert opened("never-drawn.mid").status_code == 404


def drawn_with_keys(first: str, second: str, style: str):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    marks = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": first},
             {"type": "harmony", "at": {"measure": 3, "beat": 1}, "label": "V", "key": second},
             {"type": "alternative", "start": {"measure": 3, "beat": 1}, "end": {"measure": 3}, "label": f"{first}: ii"}]
    return call("render_analysis", {"score_id": score_id, "annotations": {"style": style, "annotations": marks}, "measure_range": "1-4"})


@pytest.mark.parametrize("style", ["current", "figured_bass"])
def test_keys_written_in_words_are_drawn_as_written_and_exported_as_letters(server, style, caplog):
    result = drawn_with_keys("E minor", "G-dur", style)
    assert not result.is_error and "Left out" not in text_of(result) and "could not be read" not in text_of(result)
    exported = server.get(f"files/{result.structured_content['romantext_url'].rsplit('/', 1)[1]}").decode()
    assert "m1 e: i" in exported and "m3 G: V" in exported
    musicxml = server.get(f"files/{result.structured_content['musicxml_url'].rsplit('/', 1)[1]}").decode()
    assert "E minor: i" in musicxml
    assert not [message for message in caplog.messages if "reads back" in message or "key" in message]


def test_a_key_that_cannot_be_read_is_drawn_and_said_and_gets_no_text_download(server, caplog):
    result = drawn_with_keys("e", "D / modal", "current")
    assert not result.is_error and "romantext_url" not in result.structured_content
    assert app.NO_TEXT_DOWNLOAD.format(keys="\u201cD / modal\u201d") in text_of(result)
    assert "Analysis as text (" not in text_of(result)
    assert "output check failed: every key in the analysis can be read (pages 1)" in caplog.messages


@pytest.mark.parametrize("name, bars", [("chopin_nocturne_op9_no2.mxl", None), ("piano/dvorak-9-2.mxl", ("1", "127"))])
def test_the_draft_says_that_the_whole_score_is_drawn_in_one_call(server, name, bars):
    text = app.draft_text(app.jobs.draft((DATA / name).read_bytes(), "PLAN", bars))
    assert 'the whole piece included (measure_range "all"), as one PDF' in text[:1000]


def test_the_draft_ends_with_the_call_that_draws_the_page(server):
    text = app.draft_text(app.jobs.draft((DATA / "chopin_nocturne_op9_no2.mxl").read_bytes(), "ENDS1", None))
    assert text.endswith(app.QUESTION_OR_ANALYSIS.format(score_id="ENDS1")) and text.count("without asking first") == 1


def test_an_ordinary_score_gets_the_notes_table_and_no_mention_of_a_draft(server):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    result = call("draft_analysis", {"score_id": score_id, "measure_range": "1-4"})
    text = text_of(result)
    assert not result.is_error and "NOTES (one row per beat" in text
    assert "draft" not in text.split("NOTES (one row", 1)[0].lower().replace("draft_analysis", "")


def test_a_score_is_charged_once_however_many_calls_ask_about_it(server):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    for bars in ("1-4", "5-8", "1-8"):
        assert not call("draft_analysis", {"score_id": score_id, "measure_range": bars}).is_error
    assert not call("read_pdf", ATTACHED).is_error
    assert charged(server, "score") == 1


def test_one_chatgpt_account_gets_its_own_daily_limit_of_new_scores(server, monkeypatch):
    monkeypatch.setattr(app, "PERSON_SCORE_LIMIT", 1)
    monkeypatch.setattr(app, "caller", lambda: "0123456789abcdef")
    assert not call("read_pdf", ATTACHED).is_error

    async def nocturne(url):
        return NOCTURNE

    monkeypatch.setattr(app, "download", nocturne)
    refused = call("draft_analysis", {"score_file": ATTACHED["pdf_file"]})
    assert refused.is_error and app.with_reset(app.PERSON_LIMIT_MESSAGE) in text_of(refused)
    assert charged(server, "score") == 1
    assert charged(server, "draft") == 0


def test_every_draft_and_correction_counts_towards_one_shared_daily_number(server, monkeypatch):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    for _ in range(2):
        assert not call("draft_analysis", {"score_id": score_id, "measure_range": "1-2"}).is_error
    call("correct_bars", {"score_id": score_id, "replacement_bars": "N1 div=24 ts=2/2 ks=1\nm3 len=96\n1.1: 24 C4\n"})
    assert charged(server, "draft") == 3
    monkeypatch.setitem(app.DAILY_LIMITS, "draft", 3)
    drafts = call("draft_analysis", {"score_id": score_id, "measure_range": "1-2"})
    corrections = call("correct_bars", {"score_id": score_id, "replacement_bars": "N1 div=24 ts=2/2 ks=1\nm3 len=96\n1.1: 24 C4\n"})
    assert drafts.is_error and app.with_reset(app.LIMIT_MESSAGE) in text_of(drafts)
    assert corrections.is_error and app.with_reset(app.LIMIT_MESSAGE) in text_of(corrections)
    assert charged(server, "draft") == 3


def test_a_pdf_from_which_nothing_was_read_gives_back_the_score_and_keeps_the_pages(server, monkeypatch):
    person = "0123456789abcdef"
    monkeypatch.setattr(app, "caller", lambda: person)

    def crash(data):
        raise RuntimeError("injected")

    def unreadable(data):
        raise pdf_reader.ReadError("No music was found on the page")

    async def another_pdf(url):
        return (DATA / "chopin-op10-1-mutopia.pdf").read_bytes()

    monkeypatch.setattr(app.pdf_reader, "read_pdf", crash)
    assert "on our side" in text_of(call("read_pdf", ATTACHED))
    after_crash = charged(server, "score"), counted_for(server, person), charged(server, "pdf_page")
    monkeypatch.setattr(app.pdf_reader, "read_pdf", unreadable)
    monkeypatch.setattr(app, "download", another_pdf)
    assert "No music was found" in text_of(call("read_pdf", ATTACHED))
    after_unreadable = charged(server, "score"), counted_for(server, person), charged(server, "pdf_page")
    assert after_crash[:2] == (0, 0) and after_crash[2] > 0
    assert after_unreadable[:2] == (0, 0) and after_unreadable[2] > after_crash[2]


def test_a_pdf_past_a_limit_is_refused_before_its_pages_are_looked_at_and_one_without_music_is_not_charged(server, monkeypatch):
    person = "0123456789abcdef"
    monkeypatch.setattr(app, "caller", lambda: person)

    def looked_at(data):
        raise AssertionError("pages looked at")

    monkeypatch.setattr(app.pdf_reader, "pages_to_read", looked_at)
    monkeypatch.setitem(app.DAILY_LIMITS, "pdf_page", 0)
    assert app.new_score_refused("pages") + app.KEPT_UNTIL_THEN == text_of(call("read_pdf", ATTACHED))
    monkeypatch.setitem(app.DAILY_LIMITS, "pdf_page", 75)
    monkeypatch.setattr(app, "PERSON_SCORE_LIMIT", 0)
    assert app.with_reset(app.PERSON_LIMIT_MESSAGE) in text_of(call("read_pdf", ATTACHED))
    monkeypatch.setattr(app, "PERSON_SCORE_LIMIT", 5)

    def no_music(data):
        raise pdf_reader.ReadError("No staves", lasting=True)

    monkeypatch.setattr(app.pdf_reader, "pages_to_read", no_music)
    assert "No staves" in text_of(call("read_pdf", ATTACHED))
    assert (charged(server, "score"), counted_for(server, person), charged(server, "pdf_page")) == (0, 0, 0)


def test_a_score_sent_again_by_the_same_account_even_as_a_rewritten_file_keeps_its_score_id_and_is_not_charged_again(server, monkeypatch):
    async def nocturne(url):
        return NOCTURNE

    monkeypatch.setattr(app, "download", nocturne)
    monkeypatch.setattr(app, "caller", lambda: "0123456789abcdef")
    first = call("draft_analysis", {"score_file": ATTACHED["pdf_file"], "measure_range": "1-2"})
    again = call("draft_analysis", {"score_file": ATTACHED["pdf_file"], "measure_range": "1-2"})
    assert not first.is_error and not again.is_error
    assert score_id_of(again) == score_id_of(first)
    assert charged(server, "score") == 1

    async def nocturne_unzipped_without_beams(url):
        with zipfile.ZipFile(io.BytesIO(NOCTURNE)) as archive:
            score = next(archive.read(name) for name in archive.namelist() if not name.startswith("META-INF"))
        return re.sub(rb"<beam[^>]*>[^<]*</beam>", b"", score)

    monkeypatch.setattr(app, "download", nocturne_unzipped_without_beams)
    rewritten = call("draft_analysis", {"score_file": ATTACHED["pdf_file"], "measure_range": "1-2"})
    assert score_id_of(rewritten) == score_id_of(first)
    assert charged(server, "score") == 1
    monkeypatch.setattr(app, "download", nocturne)
    monkeypatch.setattr(app, "caller", lambda: "fedcba9876543210")
    other = call("draft_analysis", {"score_file": ATTACHED["pdf_file"], "measure_range": "1-2"})
    assert score_id_of(other) != score_id_of(first)
    assert charged(server, "score") == 2


def test_unreadable_files_count_again_after_the_free_ones_of_the_day_and_crashes_never_do(server, monkeypatch):
    person, sent = "0123456789abcdef", []
    monkeypatch.setattr(app, "caller", lambda: person)

    async def another_pdf(url):
        sent.append(url)
        return (DATA / "chopin-28-4-mutopia.pdf").read_bytes() + b"\n%" + str(len(sent)).encode()

    def send():
        call("read_pdf", {"pdf_file": {"download_url": "https://example.com/score.pdf", "file_id": f"file-{len(sent)}"}})

    def fails_with(error):
        def read(data):
            raise error

        monkeypatch.setattr(app.pdf_reader, "read_pdf", read)

    monkeypatch.setattr(app, "download", another_pdf)
    fails_with(pdf_reader.ReadError("No music was found on the page"))
    for _ in range(app.FREE_UNREAD_FILES):
        send()
    assert (charged(server, "score"), counted_for(server, person)) == (0, 0)
    send()
    assert (charged(server, "score"), counted_for(server, person)) == (1, 1)
    fails_with(RuntimeError("injected"))
    send()
    assert len(sent) == app.FREE_UNREAD_FILES + 2 and (charged(server, "score"), counted_for(server, person)) == (1, 1)


class ReadByTwoAtOnce(app.LocalStore):
    def __init__(self, folder, key):
        super().__init__(folder)
        self.key, self.first_two, self.both = key, iter(range(2)), threading.Barrier(2)

    def get(self, key):
        return self.when_both_have_read(key, super().get(key))

    def get_versioned(self, key):
        return self.when_both_have_read(key, super().get_versioned(key))

    def when_both_have_read(self, key, found):
        if key == self.key and next(self.first_two, None) is not None:
            self.both.wait(10)
        return found


def test_two_calls_for_one_file_that_end_together_give_its_score_back_once(server, monkeypatch, tmp_path):
    person = "0123456789abcdef"
    monkeypatch.setattr(app, "store", ReadByTwoAtOnce(tmp_path, app.paid_key("PDF1")))

    async def both():
        for _ in range(2):
            assert await app.take_score(person, "claude") is None
        await app.keep_paid("PDF1", person)
        await asyncio.gather(*(app.give_back_paid("PDF1", "claude", app.give_back_score) for _ in range(2)))

    asyncio.run(both())
    assert (charged(server, "score"), counted_for(server, person)) == (1, 1)


def test_a_pdf_sent_again_after_a_new_reader_version_is_read_again_and_not_charged_again(server, monkeypatch):
    person = "0123456789abcdef"
    monkeypatch.setattr(app, "caller", lambda: person)
    assert not call("read_pdf", ATTACHED).is_error
    pages = charged(server, "pdf_page")
    monkeypatch.setattr(app, "reader_version", lambda homr: "the-next-version")
    assert not call("read_pdf", ATTACHED).is_error
    assert (charged(server, "score"), counted_for(server, person)) == (1, 1) and charged(server, "pdf_page") == 2 * pages


@pytest.mark.parametrize("now, said", [("2026-12-20T03:11", "about 21 hours"), ("2026-12-20T22:30", "about 2 hours"), ("2026-12-20T23:20", "less than an hour")])
def test_a_limit_says_how_long_until_it_resets(monkeypatch, now, said):
    class Clock(datetime):
        @classmethod
        def now(cls, zone=None):
            return cls.fromisoformat(f"{now}+00:00")

    monkeypatch.setattr(app, "datetime", Clock)
    assert f"it resets in {said}" in app.with_reset(app.PERSON_LIMIT_MESSAGE)


def test_a_numeral_on_a_beat_the_bar_lacks_is_asked_about_and_the_answer_is_not_charged_again(server, monkeypatch):
    async def nocturne(url):
        return NOCTURNE

    monkeypatch.setattr(app, "download", nocturne)
    asked = call("draft_analysis", {"score_file": ATTACHED["pdf_file"], "measure_range": "1-2",
                                    "student_analysis": "m1 I, m2 beat 5 ii"})
    assert asked.is_error and text_of(asked).startswith(app.QUESTION_FOR_USER + "Bar 2 has 4 beats (12/8 time)")
    answered = call("draft_analysis", {"score_id": score_id_of(asked), "measure_range": "1-2",
                                       "student_analysis": "m1 I, m2 beat 4 ii"})
    assert not answered.is_error and "| Eb: I |" in text_of(answered)
    assert charged(server, "score") == 1



def test_two_numerals_in_a_four_beat_bar_without_beats_are_asked_about(server, monkeypatch):
    async def nocturne(url):
        return NOCTURNE

    monkeypatch.setattr(app, "download", nocturne)
    asked = call("draft_analysis", {"score_file": ATTACHED["pdf_file"], "measure_range": "1-2",
                                    "student_analysis": "m1 I, m2 ii V"})
    assert asked.is_error and text_of(asked).startswith(
        app.QUESTION_FOR_USER + "Bar 2 has 4 beats (12/8 time). Which beat is each of ii, V on?")
    answered = call("draft_analysis", {"score_id": score_id_of(asked), "measure_range": "1-2",
                                       "student_analysis": "m1 I, m2 beat 1 ii, m2 beat 3 V"})
    assert not answered.is_error and "| Eb: I |" in text_of(answered)
    assert charged(server, "score") == 1

def report_of(result):
    return (result.meta or {}).get("report")


def test_an_unread_pdf_offers_the_user_a_report_that_finds_the_kept_file(server, monkeypatch, capsys):
    def unreadable(data):
        raise pdf_reader.ReadError("No music could be read from this PDF", [{"setting": 0, "outcome": "no music"}])

    monkeypatch.setattr(app.pdf_reader, "read_pdf", unreadable)
    result = call("read_pdf", ATTACHED)
    report = report_of(result)
    assert not result.is_error and report["text"] == app.UNREAD_PDF_FOR_CARD
    lines = logged(capsys, "read_pdf")
    assert [line for line in lines if line.get("tool") == "read_pdf"][-1]["outcome"] == "user_error"
    work = [line for line in lines if line.get("event") == "read_pdf_work"][-1]
    assert work["reference"] == report["reference"]
    assert server.get(f"failed/{work['digest']}.pdf") == PDF
    assert [line for line in lines if line.get("tool") == "read_pdf"][-1]["reference"] == report["reference"]
    assert not call("report_problem", {"reference": report["reference"]}).is_error
    reports = [line for line in logged(capsys, "report_problem") if line.get("event") == "report_problem"]
    assert reports[-1]["about"] == report["reference"]


def test_a_server_error_offers_a_report_with_the_reference_in_the_message(server, monkeypatch):
    def crash(data):
        raise RuntimeError("injected")

    monkeypatch.setattr(app.pdf_reader, "read_pdf", crash)
    result = call("read_pdf", ATTACHED)
    assert not result.is_error and f"reference {report_of(result)['reference']}" in text_of(result)
    assert text_of(result).startswith(app.FAILED_CALL)
    assert report_of(result)["text"] == app.OUR_ERROR_FOR_CARD


def test_a_crash_while_drawing_offers_a_report_and_is_logged_as_ours(server, monkeypatch, capsys):
    score_id = score_id_of(call("read_pdf", ATTACHED))

    def crash(*args, **kwargs):
        raise RuntimeError("injected")

    monkeypatch.setattr(app.jobs, "draw", crash)
    capsys.readouterr()
    result = call("render_analysis", {"score_id": score_id, "annotations": {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "C"}]}})
    assert not result.is_error and f"reference {report_of(result)['reference']}" in text_of(result)
    assert text_of(result).startswith(app.FAILED_CALL)
    line = logged(capsys, "render_analysis")[-1]
    assert (line["outcome"], line["severity"]) == ("server_error", "ERROR")


def test_a_crash_in_a_tool_with_no_card_stays_an_error(server, monkeypatch, capsys):
    score_id = score_id_of(call("read_pdf", ATTACHED))

    def crash(*args, **kwargs):
        raise RuntimeError("injected")

    monkeypatch.setattr(app.jobs, "draft", crash)
    capsys.readouterr()
    result = call("draft_analysis", {"score_id": score_id})
    assert result.is_error and report_of(result) is None and "support@sheetmusicanalysis.com" in text_of(result)
    assert logged(capsys, "draft_analysis")[-1]["outcome"] == "server_error"


def test_limits_and_mistakes_the_model_can_fix_offer_no_report(server, monkeypatch):
    assert report_of(call("render_analysis", {"score_id": "NOSUCHSCORE", "annotations": {"annotations": []}})) is None
    monkeypatch.setitem(app.DAILY_LIMITS, "pdf_page", 0)
    limited = call("read_pdf", ATTACHED)
    assert limited.is_error and text_of(limited) == app.new_score_refused("pages") and report_of(limited) is None


def test_only_the_tools_that_store_nothing_are_announced_as_read_only():
    tools = anyio.run(app.mcp.list_tools)
    assert {tool.name for tool in tools if tool.annotations.read_only_hint} == {"play", "careful_reading", "look_at_page"}
    assert {tool.name for tool in tools if tool.annotations.open_world_hint} == {"fetch_score"}
    assert {tool.name for tool in tools if tool.annotations.idempotent_hint} == {
        "play", "careful_reading", "look_at_page", "read_pdf", "read_fetched_pdf", "draft_analysis"}
    assert not any(tool.annotations.destructive_hint for tool in tools)


def test_only_the_card_can_send_a_report_and_only_a_reference(server):
    async def go():
        async with Client(app.mcp) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            return tools["report_problem"], await client.call_tool("report_problem", {"reference": "see my chat"})

    tool, refused = anyio.run(go)
    assert tool.meta["ui"]["visibility"] == ["app"]
    assert refused.is_error


def test_a_suggestion_from_the_card_is_logged_and_an_empty_or_long_one_refused(server, capsys):
    async def go():
        async with Client(app.mcp) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            sent = await client.call_tool("send_suggestion", {"text": "  Could it show where the key changes?  "})
            refused = [await client.call_tool("send_suggestion", {"text": text})
                       for text in ["   ", "x" * (app.SUGGESTION_LENGTH + 1)]]
            return tools["send_suggestion"], sent, refused

    tool, sent, refused = anyio.run(go)
    assert tool.meta["ui"]["visibility"] == ["app"]
    assert not sent.is_error and all(result.is_error for result in refused)
    lines = [line for line in logged(capsys, "send_suggestion") if line.get("event") == "send_suggestion"]
    assert [line.get("text") for line in lines] == ["Could it show where the key changes?", None, None]


def test_cards_held_for_review_keep_their_old_page():
    async def go():
        async with Client(app.mcp) as client:
            return {uri: (await client.read_resource(uri)).contents[0].text
                    for uri in [app.CARD_URI, *app.HELD_CARD_URIS]}

    pages = anyio.run(go)
    assert "report_problem" in pages[app.CARD_URI] and "send_suggestion" in pages[app.CARD_URI]
    assert "asked_to_analyse" in pages[app.CARD_URI] and not any("asked_to_analyse" in pages[uri] for uri in app.HELD_CARD_URIS)
    assert not any("report_problem" in pages[uri] or "send_suggestion" in pages[uri] for uri in app.HELD_CARD_URIS if "-v2." in uri)


def test_a_tap_on_the_analyse_button_is_logged_without_the_score(server, capsys):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    drafted = call("draft_analysis", {"score_id": score_id, "measure_range": "1-4"})

    async def go():
        async with Client(app.mcp) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            return tools, await client.call_tool("asked_to_analyse", {"sent": True})

    tools, noted = anyio.run(go)
    assert tools["read_pdf"].meta["openai/outputTemplate"] == app.PDF_CARD_URI == "ui://sheet-music-analysis/pdf-card-v4.html"
    assert tools["asked_to_analyse"].meta["ui"]["visibility"] == ["app"] and not noted.is_error
    assert "offer_analysis" not in (call("read_pdf", ATTACHED).meta or {}) and "offer_analysis" not in (drafted.meta or {})
    lines = [line for line in logged(capsys, "asked_to_analyse") if line.get("event") == "asked_to_analyse"]
    assert [(line["sent"], line["platform"]) for line in lines] == [(True, "other")]


def shaded_pixels(result):
    return shade_count(Image.open(io.BytesIO(base64.b64decode(result.content[0].data))))


def shade_count(page):
    return sum(count for count, colour in page.convert("RGB").getcolors(1 << 24)
               if all(abs(a - b) <= 2 for a, b in zip(colour, SHADE)))


SHADE = tuple(round(255 * (1 - float(tint.FLAG_OPACITY)) + int(tint.FLAG_BAR[i:i + 2], 16) * float(tint.FLAG_OPACITY))
              for i in (1, 3, 5))


def test_after_a_pdf_read_the_model_goes_straight_on_to_the_analysis(server):
    result = call("read_pdf", ATTACHED)
    text = text_of(result)
    assert text.endswith(f"\nscore_id {score_id_of(result)} is ready for draft_analysis.")
    assert "it needs no check by the user first" in text
    assert "wait" not in text.lower() and "go ahead" not in text.lower() and "check it against your copy" not in text
    assert "(shaded) looks misread" in text


def test_bars_shaded_in_the_reading_stay_shaded_on_the_analysis(server):
    reading = call("read_pdf", ATTACHED)
    score_id = score_id_of(reading)
    shaded = json.loads(server.get(f"scores/{score_id}.shaded"))
    assert len(shaded) == 1 and reading.structured_content["shaded_bars"] == shaded
    marks = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"}]
    drawn = call("render_analysis", {"score_id": score_id, "annotations": {"annotations": marks}})
    assert f"Note for the user: \"The shaded bars ({shaded[0]}) may have been misread" in text_of(drawn) and drawn.structured_content["shaded_bars"] == shaded
    assert shaded_pixels(drawn) > 1000
    elsewhere = call("render_analysis", {"score_id": score_id, "annotations": {"annotations": marks}, "measure_range": "1-4"})
    assert "shaded bars (" not in text_of(elsewhere) and shaded_pixels(elsewhere) == 0
    assert elsewhere.structured_content["shaded_bars"] == [] and elsewhere.structured_content["caption"] == "Analysis of bars 1–4"


def test_the_readings_pdf_shades_the_bars_the_card_shades_and_says_why(server):
    reading = call("read_pdf", ATTACHED)
    printed = pypdfium2.PdfDocument(server.get("files/" + reading.structured_content["pdf_url"].rsplit("/", 1)[1]))
    assert reading.structured_content["shaded_bars"]
    assert sum(shade_count(page.render(scale=2).to_pil()) for page in printed) > 1000
    assert "may be misread from the PDF" in printed[len(printed) - 1].get_textpage().get_text_range()


def test_a_musicxml_score_is_never_shaded(server):
    server.put("scores/NOCTURNE", NOCTURNE)
    marks = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "Eb"}]
    drawn = call("render_analysis", {"score_id": "NOCTURNE", "annotations": {"annotations": marks}, "measure_range": "1-4"})
    assert "Shaded bars" not in text_of(drawn) and shaded_pixels(drawn) == 0


def test_a_corrected_bar_is_no_longer_shaded(server):
    score_id = score_id_of(call("read_pdf", ATTACHED))
    assert json.loads(server.get(f"scores/{score_id}.shaded")) == [18]
    bar = ("N1 div=24 ts=2/2 ks=1s\nm18 len=96\n1.1: 12 D5 C5 E5 E4 48 A4\n1.2: 48 r 36 F#4 12 A4\n"
           "2.1: 12 A3+C4+E4 A3+C4+E4 A2 E3+F#3+C4 B2+E3+B3 B2+E3+B3 C3+E3+A3 C3+E3+A3\n")
    corrected = call("correct_bars", {"score_id": score_id, "replacement_bars": bar})
    assert not corrected.is_error and "score_id: " in text_of(corrected), text_of(corrected)
    assert json.loads(server.get(f"scores/{score_id_of(corrected)}.shaded")) == []


def test_a_page_the_reader_skipped_after_title_pages_is_named_by_its_page_in_the_pdf(server, monkeypatch):
    async def download(url):
        return (DATA / "mozart-sonatas-peters-title-pages-scan.pdf").read_bytes()

    monkeypatch.setattr(app, "download", download)
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda data: pdf_reader.PdfReading(READING, 2, True, [2], []))
    said = text_of(call("read_pdf", ATTACHED))
    assert "Page 4 could not be read, so that music is missing." in said
    assert "Pages 1-2 have no music." in said and "keep the wait short" not in said


def test_a_page_there_was_no_time_for_is_not_called_unreadable_and_can_be_sent_alone(server, monkeypatch):
    async def download(url):
        return (DATA / "mozart-sonatas-peters-title-pages-scan.pdf").read_bytes()

    passes = [{"reader": "homr", "page": 1, "outcome": "done"}, {"reader": "homr", "page": 2, "outcome": "timeout"}]
    monkeypatch.setattr(app, "download", download)
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda data: pdf_reader.PdfReading(READING, 2, True, [2], passes))
    said = text_of(call("read_pdf", ATTACHED))
    assert ("I had no time left for page 4, so that music is missing; send that page as a separate PDF and I will read it; "
            "it becomes a score of its own, not joined to this one.") in said
    assert "could not be read" not in said
