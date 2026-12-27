import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import anyio
import pikepdf
import pypdfium2
import pytest
from PIL import Image, ImageChops, ImageStat

from engine import pictures, read_homr, verovio_workers
from engine.file_kind import PICTURES, kind_of
from engine.read_pdf import PdfReading
from server import app
from server.measuring import Measuring
from tests.test_chatgpt_flow import text_of
from tests.test_file_kinds import attached, chosen, rows
from tests.test_score_links import call, charged

pillow_heif = pytest.importorskip("pillow_heif")
pillow_heif.register_heif_opener()

DATA = Path(__file__).parent / "data"
HOMR = os.environ.get("HOMR", read_homr.HOMR)
READING = (DATA / "chopin_prelude_op28_no4_reading.musicxml").read_bytes()
PAGE = pypdfium2.PdfDocument(DATA / "chopin-op67-small-page-scan.pdf")[0].render(scale=3).to_pil().convert("RGB")
with_homr = pytest.mark.skipif(not os.path.exists(HOMR), reason="homr is not installed; set HOMR")


def saved(picture: Image.Image, form: str, **options) -> bytes:
    out = io.BytesIO()
    picture.save(out, form, **options)
    return out.getvalue()


def taken_with_a_phone(**options) -> bytes:
    facts = Image.Exif()
    facts[0x0112], facts[0x010F] = 6, "The maker of the phone"
    facts.get_ifd(0x8825).update({1: "N", 2: (41.0, 2.0, 3.0)})
    return saved(PAGE.rotate(90, expand=True), "JPEG", quality=92, exif=facts, comment=b"The comment of the phone", **options)


PHOTO = taken_with_a_phone()
KINDS = {"jpeg": PHOTO, "png": saved(PAGE, "PNG"), "webp": saved(PAGE, "WEBP"), "heic": saved(PAGE, "HEIF"),
         "tiff": saved(PAGE.convert("1"), "TIFF", compression="group4")}


def only_image(pdf: bytes) -> Image.Image:
    [page] = pypdfium2.PdfDocument(pdf)
    return page.render(scale=PAGE.width / page.get_width()).to_pil().convert("L").resize(PAGE.size)


@pytest.mark.parametrize("kind", KINDS)
def test_each_kind_of_picture_becomes_the_same_upright_page_every_time(kind):
    assert kind_of(KINDS[kind]) == kind
    made = pictures.as_pdf(KINDS[kind], kind)
    apart = Image.blend(only_image(made), PAGE.convert("L"), 0.5).resize((1, 1)).getpixel((0, 0)) - PAGE.convert("L").resize((1, 1)).getpixel((0, 0))
    left = [sum(page.crop((0, 0, page.width // 2, page.height // 4)).convert("L").histogram()[:128]) for page in (only_image(made), PAGE)]
    assert abs(apart) < 12 and left[0] == pytest.approx(left[1], rel=0.2)
    assert made == pictures.as_pdf(KINDS[kind], kind)
    assert pictures.is_photo(pikepdf.open(io.BytesIO(made))) == (kind != "tiff")


TURNED = {1: 0, 3: 180, 6: 90, 8: 270}


def marked_as_turned(kind: str, mark: int) -> bytes:
    facts = Image.Exif()
    facts[0x0112] = mark
    page = PAGE.rotate(TURNED[mark], expand=True)
    return saved(page.convert("L") if kind == "tiff" else page, PICTURES[kind].pillow, exif=facts.tobytes())


@pytest.mark.parametrize("mark", TURNED)
@pytest.mark.parametrize("kind", PICTURES)
def test_a_picture_with_a_rotation_mark_is_turned_upright_once(kind, mark):
    made = only_image(pictures.as_pdf(marked_as_turned(kind, mark), kind))
    apart = ImageChops.difference(made.resize((200, 280)), PAGE.convert("L").resize((200, 280)))
    assert ImageStat.Stat(apart).mean[0] < 6


def test_a_tiff_whose_only_page_is_marked_as_a_reduced_copy_is_refused(server, monkeypatch):
    answer = attached("read_pdf", saved(PAGE.convert("1"), "TIFF", tiffinfo={pictures.REDUCED_COPY: 1}), monkeypatch)
    assert answer.is_error and app.PICTURE_REFUSED[pictures.PictureRefused] in text_of(answer)


@pytest.mark.parametrize("turns, data", [("heavy_work", KINDS["jpeg"]), ("midi_work", (DATA / "chopin-28-4-mutopia.mid").read_bytes())])
def test_a_file_whose_turn_does_not_come_is_answered_plainly_and_the_other_queue_goes_on(server, monkeypatch, turns, data):
    monkeypatch.setattr(app, "TURN_WAIT", 1)

    async def while_held(held):
        async with getattr(app, held):
            return (await app.arrived(data)).kind

    other = {"heavy_work": "midi_work", "midi_work": "heavy_work"}[turns]
    assert anyio.run(while_held, other) == kind_of(data)
    with pytest.raises(verovio_workers.WorkersBusy):
        anyio.run(while_held, turns)
    monkeypatch.setattr(app, "arrived", lambda sent: while_turn_is_out())
    refused = chosen(server, data)
    assert refused.status_code == 503 and refused.json()["error"] == app.BUSY_CARD


async def while_turn_is_out():
    raise verovio_workers.WorkersBusy("no turn")


def test_nothing_about_the_phone_or_the_place_is_kept():
    made = pictures.as_pdf(PHOTO, "jpeg")
    assert b"of the phone" in PHOTO and b"of the phone" not in made and b"Exif" not in made


def pixels_of(data: bytes) -> tuple[int, int]:
    with pikepdf.open(io.BytesIO(data)) as pdf:
        [image] = pdf.pages[0].get_images().values()
        return int(image.Width), int(image.Height)


def test_a_picture_keeps_its_size_up_to_24_million_pixels_and_a_larger_one_is_reduced_to_that():
    large = PAGE.resize((6000, 6000))
    kept, reduced = (pixels_of(pictures.as_pdf(saved(picture, "JPEG"), "jpeg")) for picture in (PAGE, large))
    assert kept == PAGE.size and reduced[0] * reduced[1] == pytest.approx(pictures.KEPT_PIXELS, rel=0.01)


def test_a_tiff_of_several_pages_becomes_a_pdf_of_as_many_and_too_many_are_refused():
    page = PAGE.convert("1")
    four = saved(page, "TIFF", compression="group4", save_all=True, append_images=[page] * 3)
    many = saved(page, "TIFF", compression="group4", save_all=True, append_images=[page] * pictures.MOST_TIFF_PAGES)
    assert len(pikepdf.open(io.BytesIO(pictures.as_pdf(four, "tiff"))).pages) == 4
    with pytest.raises(pictures.TooManyPages):
        pictures.as_pdf(many, "tiff")


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "HOMR_READS_SCANS", True)
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", set())
    return app.store


@pytest.fixture
def read_by_a_stand_in(monkeypatch):
    def read(data, homr, passes):
        return PdfReading(READING, 1, True, [], [])

    monkeypatch.setattr(read_homr, "_read_scan", read)


def test_a_hostile_picture_is_refused_quickly_and_never_stops_the_server(server, monkeypatch, capsys):
    bomb = saved(Image.new("1", (30000, 30000)), "PNG")
    cut = KINDS["heic"][:4000]
    started = time.monotonic()
    assert app.PICTURE_REFUSED[pictures.TooManyPixels] in text_of(attached("read_pdf", bomb, monkeypatch))
    assert app.PICTURE_REFUSED[pictures.PictureRefused] in text_of(attached("read_pdf", cut, monkeypatch))
    assert time.monotonic() - started < 10
    assert [(line["file_kind"], line["file_bytes"]) for line in rows(capsys, "read_pdf")] == [("png", len(bomb)), ("heic", len(cut))]


def test_a_photo_attached_in_chatgpt_is_read_and_told_as_a_photo(server, read_by_a_stand_in, monkeypatch):
    result = attached("read_pdf", PHOTO, monkeypatch)
    assert not result.is_error and app.PHOTO_WARNING in text_of(result) and "scan" not in text_of(result).split("Note for the user")[1].split("\n")[0].lower()
    assert charged(server, "pdf_page") == 1


def test_a_photo_chosen_in_the_card_is_read_by_the_next_tool_and_the_wrong_tool_leads_there(server, read_by_a_stand_in):
    assert chosen(server, PHOTO).json() == {"kind": "picture"}
    misrouted, read = call("draft_analysis", {"score_id": "CARD"}), call("read_fetched_pdf", {"pdf_id": "CARD"})
    assert misrouted.is_error and "read_fetched_pdf with pdf_id CARD" in text_of(misrouted)
    assert not read.is_error and "The score has measures 0 to 24" in text_of(read)


def test_a_photo_sent_to_the_score_tool_leads_to_the_reading_tool(server, monkeypatch):
    result = attached("draft_analysis", PHOTO, monkeypatch)
    assert result.is_error and text_of(result) == app.READ_IT_FIRST.format(file="a picture")


@with_homr
def test_a_picture_too_tall_to_draw_is_about_the_picture_and_final(server, monkeypatch, capsys):
    monkeypatch.setattr(read_homr, "HOMR", HOMR)
    strip = saved(PAGE.crop((0, 0, PAGE.width // 4, PAGE.height)), "JPEG")
    first, again = attached("read_pdf", strip, monkeypatch), attached("read_pdf", strip, monkeypatch)
    assert pictures.UNREAD + app.PICTURE_NEXT_STEP in text_of(first) and text_of(again) == text_of(first)
    assert [(line["outcome"], line.get("cached")) for line in rows(capsys, "read_pdf")] == [("user_error", None), ("user_error", "unread")]


def test_our_reader_never_takes_over_a_photo_homr_could_not_read(server, monkeypatch):
    def fails(data, homr, passes):
        raise read_homr.HomrFailed("no music on any page")

    monkeypatch.setattr(read_homr, "_read_scan", fails)
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda *args, **kwargs: pytest.fail("our reader read a photo"))
    first, again = attached("read_pdf", PHOTO, monkeypatch), attached("read_pdf", PHOTO, monkeypatch)
    assert pictures.UNREAD + app.PICTURE_NEXT_STEP in text_of(first)
    assert text_of(again) == text_of(first) and "careful" not in text_of(first)
    assert charged(server, "pdf_page") == 1


def test_a_picture_whose_lines_cannot_be_grouped_gets_no_advice_about_light(server, monkeypatch):
    def fails(data, homr, passes):
        raise read_homr.HomrFailed("page 1: GroupingNotKnown: nothing shows for certain which staves belong together")

    monkeypatch.setattr(read_homr, "_read_scan", fails)
    said = text_of(attached("read_pdf", PHOTO, monkeypatch))
    assert pictures.UNGROUPED + app.UNGROUPED_NEXT_STEP in said and "light" not in said


HOMR_THAT_IS_KILLED = """#!/bin/sh
echo started >> {starts}
case "$2" in *homr_read.py) kill -9 $$;; esac
"""
HOMR_WITH_A_BUG = """#!/bin/sh
echo started >> {starts}
case "$2" in *homr_read.py) echo '{{"image": "'$4'", "outcome": "crashed", "problem": "ValueError: a bug"}}';; esac
"""


HOMR_THAT_FINDS_LINES_WITHOUT_MUSIC = """#!/bin/sh
case "$2" in *homr_read.py) echo '<score-partwise><part-list/></score-partwise>' > "${4%.png}.musicxml"
echo '{"image": "'$4'", "outcome": "done", "lines": [[10, 20, 30, 40, 50]]}';; esac
"""


def test_a_photo_with_lines_but_no_music_on_them_could_not_be_read(server, monkeypatch, tmp_path):
    program = tmp_path / "homr"
    program.write_text(HOMR_THAT_FINDS_LINES_WITHOUT_MUSIC)
    program.chmod(0o755)
    monkeypatch.setattr(read_homr, "HOMR", str(program))
    assert pictures.UNREAD + app.PICTURE_NEXT_STEP in text_of(attached("read_pdf", PHOTO, monkeypatch))


@pytest.mark.parametrize("homr", [HOMR_THAT_IS_KILLED, HOMR_WITH_A_BUG, None])
def test_a_failure_of_ours_on_a_photo_is_our_error_and_the_photo_is_read_again_when_sent_again(server, monkeypatch, tmp_path, capsys, homr):
    starts, program = tmp_path / "starts", tmp_path / "homr"
    starts.touch()
    if homr:
        program.write_text(homr.format(starts=starts))
        program.chmod(0o755)
    monkeypatch.setattr(read_homr, "HOMR", str(program))
    first = attached("read_pdf", PHOTO, monkeypatch)
    before = len(starts.read_text().splitlines())
    assert app.OUR_ERROR_MESSAGE.split("{")[0] in text_of(first) and pictures.UNREAD not in text_of(first)
    assert [line["outcome"] for line in rows(capsys, "read_pdf")] == ["server_error"]
    program.write_text(HOMR_THAT_IS_KILLED.format(starts=starts))
    program.chmod(0o755)
    again = attached("read_pdf", PHOTO, monkeypatch)
    assert pictures.UNREAD not in text_of(again) and len(starts.read_text().splitlines()) == before + 1 + read_homr.PROCESSES_FOR_A_SCAN
    assert "[-9, -9]" in json.dumps(rows(capsys, "read_pdf"))


@pytest.fixture
def careful_offered(server, monkeypatch):
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", {"other", "claude"})


def reading_id(text: str) -> str:
    return re.search(r"reading id (\w+)", text)[1]


def test_a_photo_whose_user_wants_the_quick_reading_gets_it(careful_offered, read_by_a_stand_in, monkeypatch):
    question, read = attached("read_pdf", PHOTO, monkeypatch), attached("read_pdf", PHOTO, monkeypatch)
    assert "Your score can be read in two ways" in text_of(question) and "The score has measures 0 to 24" in text_of(read)


@pytest.mark.parametrize("kind, shown", [("jpeg", "made from the user's picture"), ("tiff", "a scan")])
def test_the_careful_reading_in_chatgpt_works_from_the_page_this_server_made_of_the_picture(careful_offered, monkeypatch, tmp_path, kind, shown):
    question = text_of(attached("read_pdf", KINDS[kind], monkeypatch))
    steps = text_of(call("careful_reading", {"score_id": reading_id(question)}))
    address = re.search(r"curl -fsSL (\S+) -o picture\.pdf", steps)[1]
    again = text_of(call("careful_reading", {"score_id": reading_id(question)}))
    assert address in again
    page = app.store.get(f"files/{address.rsplit('/', 1)[1]}")
    (tmp_path / "picture.pdf").write_bytes(page)
    subprocess.run([sys.executable, app.KIT / "notetool.py", "pages", "picture.pdf", "pages"], cwd=tmp_path, check=True)
    assert f"1 page, {shown}" in question and page == pictures.as_pdf(KINDS[kind], kind)
    assert Image.open(tmp_path / "pages/page1.png").width == 2480


def test_the_careful_reading_in_claude_looks_at_the_page_made_of_the_photo(careful_offered, monkeypatch):
    monkeypatch.setattr(app, "platform", lambda ctx: "claude")
    chosen(app.store, PHOTO)
    question = text_of(call("read_fetched_pdf", {"pdf_id": "CARD"}))
    steps = text_of(call("careful_reading", {"score_id": reading_id(question)}))
    own = re.search(r"own score_id \((\w+)\)", steps.replace("\n", " "))[1]
    measuring = Measuring()
    monkeypatch.setattr(app, "measuring", measuring)
    looked = call("look_at_page", {"score_id": own, "page": 1, "step": "layout"})
    measuring.stop()
    assert not looked.is_error and [part.type for part in looked.content][0] == "image" and "system" in text_of(looked)


def test_a_photo_homr_could_not_read_is_offered_the_careful_reading_where_there_is_one(careful_offered, monkeypatch):
    def fails(data, homr, passes):
        raise read_homr.HomrFailed("no music on any page")

    monkeypatch.setattr(read_homr, "_read_scan", fails)
    reading = reading_id(text_of(attached("read_pdf", PHOTO, monkeypatch)))
    unread = text_of(attached("read_pdf", PHOTO, monkeypatch))
    steps = text_of(call("careful_reading", {"score_id": reading}))
    assert unread.endswith(app.PICTURE_CAREFULLY.format(reading=reading)) and not re.search(r"look at.*kit/", unread)
    assert "picture.pdf" in steps and app.NO_QUICK_AT_ALL in steps


@with_homr
def test_homr_reads_a_photo_through_the_server(server, monkeypatch):
    monkeypatch.setattr(read_homr, "HOMR", HOMR)
    result = attached("read_pdf", PHOTO, monkeypatch)
    assert not result.is_error and app.PHOTO_WARNING in text_of(result) and app.WORDS_LEFT_OUT in text_of(result)


def test_pictures_are_refused_plainly_where_homr_does_not_read_scans(server, monkeypatch):
    monkeypatch.setattr(app, "HOMR_READS_SCANS", False)
    for kind, data in KINDS.items():
        result = attached("read_pdf", data, monkeypatch)
        assert result.is_error and text_of(result) == app.PICTURES_NOT_READ, kind
