import io
import time
from pathlib import Path

import pikepdf
import pypdfium2
import pytest
from PIL import Image

from engine import read_homr
from engine import read_pdf as pdf_reader
from engine.read_pdf import AudiverisRun, RawReading, ReadError, ScanTooSmall, audiveris_facts, pages_to_read, read_pdf, scan_staff_spacing
from tests.test_read_homr import AUDIVERIS, HOMR, checks_run_out_of_time, homr_with_a_fault, with_audiveris, with_homr

DATA = Path(__file__).parent / "data"
READING = (DATA / "chopin_prelude_op28_no4_audiveris.mxl").read_bytes()
PAGE = pypdfium2.PdfDocument(DATA / "chopin-op67-joseffy-two-mazurkas-scan.pdf")[0].render(scale=200 / 72).to_pil().convert("L")
WIDTH, HEIGHT = 595, round(595 * PAGE.height / PAGE.width)
LOGO = Image.new("L", (300, 120), 60)


def printed_at(dpi: float, share: float = 1) -> Image.Image:
    width = WIDTH / 72 * share * dpi
    return PAGE.resize((round(width), round(width * PAGE.height / PAGE.width)), Image.Resampling.LANCZOS)


def pdf_of(*pages: list[tuple], turned: int = 0, in_a_form: bool = False) -> bytes:
    pdf, out = pikepdf.new(), io.BytesIO()
    for pictures in pages:
        page = pdf.add_blank_page(page_size=(WIDTH, HEIGHT))
        streams, drawing = {}, ""
        for number, (picture, left, bottom, width, height, *mask) in enumerate(pictures):
            def image(of):
                return pdf.make_stream(of.tobytes(), Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image, Width=of.width, Height=of.height,
                                       ColorSpace=pikepdf.Name.DeviceGray, BitsPerComponent=8)
            streams[f"/I{number}"] = image(picture)
            if mask:
                streams[f"/I{number}"].SMask = image(mask[0])
            drawing += f"q {width} 0 0 {height} {left} {bottom} cm /I{number} Do Q\n"
        resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(streams))
        if in_a_form:
            form = pdf.make_stream(drawing.encode(), Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Form, Resources=resources,
                                   BBox=[0, 0, WIDTH, HEIGHT], Matrix=[0.5, 0, 0, 0.5, 0, 0])
            resources, drawing = pikepdf.Dictionary(XObject=pikepdf.Dictionary(F=form)), "2 0 0 2 0 0 cm /F Do"
        page.obj.Resources, page.obj.Contents = resources, pdf.make_stream(drawing.encode())
        if turned:
            page.obj.Rotate = turned
    pdf.save(out)
    return out.getvalue()


def whole(dpi: float) -> list[tuple]:
    return [(printed_at(dpi), 0, 0, WIDTH, HEIGHT)]


def strips(dpi: float, count: int) -> list[tuple]:
    page, made = printed_at(dpi), []
    for number in range(count):
        left, right = page.width * number // count, page.width * (number + 1) // count
        made.append((page.crop((left, 0, right, page.height)), left / page.width * WIDTH, 0, (right - left) / page.width * WIDTH, HEIGHT))
    return made


def centred(dpi: float, share: float) -> list[tuple]:
    return [(printed_at(dpi, share), WIDTH * (1 - share) / 2, HEIGHT * (1 - share) / 2, WIDTH * share, HEIGHT * share)]


TITLE = [(LOGO, 220, 500, 150, 60)]
LAYERS = [(Image.new("L", (100, 140), 255), 0, 0, WIDTH, HEIGHT),
          (Image.new("L", (100, 140), 0), 0, 0, WIDTH, HEIGHT, printed_at(200).point(lambda value: 255 - value))]
SHARP = {
    "a page with a logo first": (pdf_of(TITLE, whole(200)), 2, 200),
    "a page in four strips": (pdf_of(strips(150, 4)), 1, 150),
    "a picture on 45% of the page": (pdf_of(centred(190, 0.45)), 1, 190),
}
SMALL = {"a small scan": (pdf_of(whole(40)), 1, 40), "a small scan with a sharp logo": (pdf_of([*whole(45), (LOGO, 400, 5, 30, 12)]), 1, 45)}
OTHERS = {
    "a picture in the corner of a turned page": (pdf_of([(printed_at(190, 0.45), 0, 0, WIDTH * 0.45, HEIGHT * 0.45)], turned=180), 1, 190),
    "a picture in a form": (pdf_of(whole(200), in_a_form=True), 1, 200),
    "notes kept apart from the paper": (pdf_of(LAYERS), 1, 200),
}


@pytest.mark.parametrize("data, page, dpi", [*SHARP.values(), *SMALL.values(), *OTHERS.values()], ids=[*SHARP, *SMALL, *OTHERS])
def test_the_space_between_staff_lines_is_measured_in_the_picture_under_the_staves(data, page, dpi):
    assert scan_staff_spacing(data, {page: 20}) == pytest.approx(20 * dpi / 300, rel=0.02)


def test_a_page_whose_staves_are_not_found_is_measured_only_when_one_sharpness_covers_it():
    paper = (Image.new("L", (100, 140), 255), 0, 0, WIDTH, HEIGHT)
    assert scan_staff_spacing(pdf_of([paper]), {1: 20}) == pytest.approx(20 * (100 * 140 / (WIDTH * HEIGHT)) ** 0.5 * 72 / 300)
    assert scan_staff_spacing(pdf_of(TITLE), {1: 20}) is None
    assert scan_staff_spacing(pdf_of([paper, (LOGO, 50, 100, 500, 200)]), {1: 20}) is None


def test_the_smallest_page_with_staves_counts():
    assert scan_staff_spacing(pdf_of(whole(200), TITLE, whole(100)), {1: 20, 2: 20, 3: 20}) == pytest.approx(20 / 3, rel=0.02)


def test_a_drawing_that_holds_itself_is_not_measured():
    pdf = pikepdf.open(io.BytesIO(pdf_of(whole(200), in_a_form=True)))
    form = pdf.pages[0].Resources.XObject.F
    form.Resources.XObject.F = form
    form.write(form.read_bytes() + b"/F Do")
    pdf.save(out := io.BytesIO())
    assert scan_staff_spacing(out.getvalue(), {1: 20}) is None


def test_a_page_that_takes_too_long_to_draw_is_not_measured_and_the_first_pages_are_read(monkeypatch):
    pdf = pikepdf.open(io.BytesIO(pdf_of(whole(200), whole(200))))
    for page in pdf.pages:
        page.contents_add(page.obj.Contents.read_bytes() * 40_000)
    pdf.save(out := io.BytesIO())
    monkeypatch.setattr(pdf_reader, "STAFF_CHECK_SECONDS", 3)
    started = time.monotonic()
    assert scan_staff_spacing(out.getvalue(), {1: 20}) is None
    assert pages_to_read(out.getvalue()) == ([1, 2], [])
    assert time.monotonic() - started < 10


def test_a_page_that_takes_too_long_to_draw_does_not_lose_the_answer_for_the_page_before(monkeypatch):
    pdf = pikepdf.open(io.BytesIO(pdf_of(whole(200), whole(100))))
    pdf.pages[1].contents_add(pdf.pages[1].obj.Contents.read_bytes() * 40_000)
    pdf.save(out := io.BytesIO())
    monkeypatch.setattr(pdf_reader, "STAFF_CHECK_SECONDS", 5)
    assert scan_staff_spacing(out.getvalue(), {1: 20, 2: 20}) == pytest.approx(20 * 200 / 300, rel=0.02)


def test_our_reader_names_the_page_of_each_spacing():
    output = "INFO [score#1] ScaleStep | Scale{ interline(21,23,23)}\nINFO [score#3] ScaleStep | Scale{ small_interline(9,9,9) interline(18,20,23)}\n"
    assert audiveris_facts(AudiverisRun("done", 0, output, {}))["interlines"] == {1: [23], 3: [20]}
    assert audiveris_facts(AudiverisRun("done", 0, output.replace("#1", ""), {}))["interlines"] == {1: [23], 3: [20]}


@pytest.mark.parametrize("data, page, small", [(data, page, False) for data, page, _ in SHARP.values()]
                         + [(data, page, True) for data, page, _ in SMALL.values()], ids=[*SHARP, *SMALL])
def test_our_reader_calls_only_a_truly_small_scan_small(data, page, small):
    facts = {"interlines": {page: [21 if small or page == 2 else 25]}}
    assert read_pdf(data, "unused", raw=lambda *args: RawReading(READING, [], {"outcome": "done", **facts})).low_resolution is small
    with pytest.raises(ReadError) as caught:
        read_pdf(data, "unused", raw=lambda *args: RawReading(None, [], {"outcome": "no music", **facts}))
    assert isinstance(caught.value, ScanTooSmall) is small


@with_homr
@pytest.mark.parametrize("data", [data for data, _, _ in SHARP.values()], ids=[*SHARP])
def test_homr_reads_a_normal_scan_however_its_pictures_are_placed(data):
    assert not read_homr.read_pdf(data, HOMR, "/audiveris/is/not/here").low_resolution


@with_homr
@pytest.mark.parametrize("data", [data for data, _, _ in SMALL.values()], ids=[*SMALL])
def test_a_truly_small_scan_is_refused_after_homr(data):
    with pytest.raises(ScanTooSmall, match="only about [23] pixels apart"):
        read_homr.read_pdf(data, HOMR, "/audiveris/is/not/here")


def test_a_truly_small_scan_is_refused_when_its_next_page_fails(tmp_path, monkeypatch):
    checks_run_out_of_time(monkeypatch, 2, [0.0])
    with pytest.raises(ScanTooSmall, match="only about 2 pixels apart"):
        read_homr.read_pdf(pdf_of(whole(40), whole(40)), homr_with_a_fault(tmp_path, 'record["outcome"] = "crashed"'))


@with_audiveris
def test_our_reader_gives_no_size_warning_for_a_page_in_strips():
    assert not read_pdf(pdf_of(strips(200, 4)), AUDIVERIS).low_resolution
