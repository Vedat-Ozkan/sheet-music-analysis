from __future__ import annotations

import io
import logging
import os
import resource
import subprocess
import sys
import zlib

import pikepdf
from PIL import ExifTags, Image

MOST_PIXELS = 50_000_000
KEPT_PIXELS = 24_000_000
MOST_TIFF_PAGES = 20
A4_POINTS = (595, 842)
QUALITY = 95
SECONDS = 30
MEMORY = 1_200_000_000
REDUCED_COPY = 254
TURNS = {2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180, 4: Image.Transpose.FLIP_TOP_BOTTOM,
         5: Image.Transpose.TRANSPOSE, 6: Image.Transpose.ROTATE_270, 7: Image.Transpose.TRANSVERSE, 8: Image.Transpose.ROTATE_90}
MADE_FROM = "/SheetMusicMadeFrom"
TOO_MANY_PIXELS, TOO_MANY_PAGES = 3, 4
UNREAD = "The notes in this picture could not be read"
UNGROUPED = "I could not tell which lines of music in this picture are played together, so its notes were not read"

log = logging.getLogger(__name__)


class PictureRefused(Exception):
    pass


class TooManyPixels(PictureRefused):
    pass


class TooManyPages(PictureRefused):
    pass


class TookTooLong(PictureRefused):
    pass


def as_pdf(data: bytes, kind: str) -> bytes:
    from engine.file_kind import PICTURES

    try:
        made = subprocess.run([sys.executable, "-P", __file__, PICTURES[kind].pillow], input=data, capture_output=True, timeout=SECONDS,
                              env={name: os.environ[name] for name in ("PATH", "PYTHONPATH") if name in os.environ})
    except subprocess.TimeoutExpired as error:
        raise TookTooLong(f"took over {SECONDS} seconds") from error
    if made.returncode:
        raise {TOO_MANY_PIXELS: TooManyPixels, TOO_MANY_PAGES: TooManyPages}.get(made.returncode, PictureRefused)(made.stderr.decode(errors="replace")[-300:])
    return made.stdout


def is_made_here(pdf: pikepdf.Pdf) -> bool:
    return MADE_FROM in pdf.Root


def is_photo(pdf: pikepdf.Pdf) -> bool:
    return pdf.Root.get(MADE_FROM) == "photo"


def read_photo(data: bytes):
    from engine import read_homr
    from engine.read_pdf import ReadError, ScanTooSmall

    passes: list[dict] = []
    try:
        return read_homr._read_scan(data, read_homr.HOMR, passes)
    except read_homr.HomrCrashed:
        raise
    except (read_homr.HomrFailed, ScanTooSmall, subprocess.TimeoutExpired) as error:
        log.warning("homr did not read this photo", exc_info=True)
        timed_out = isinstance(error, subprocess.TimeoutExpired) or any(record["outcome"] == "timeout" for record in passes)
        passes.append({"reader": "homr", "outcome": "given up", "problem": f"{type(error).__name__}: {error}"[-300:]})
        ungrouped = "GroupingNotKnown" in str(error)
        raise ReadError(UNGROUPED if ungrouped else UNREAD, passes, lasting=not timed_out) from error


def _converted(data: bytes, form: str) -> bytes:
    if form == "HEIF":
        import pillow_heif

        pillow_heif.register_heif_opener(thumbnails=False)
    picture = Image.open(io.BytesIO(data), formats=[form])
    pdf = pikepdf.new()
    for _ in _pages_of(picture, form):
        if picture.width * picture.height > MOST_PIXELS:
            picture.draft(picture.mode, (picture.width // 2, picture.height // 2))
        if picture.width * picture.height > MOST_PIXELS:
            sys.exit(TOO_MANY_PIXELS)
        _add_page(pdf, _upright_on_white(picture))
    if not pdf.pages:
        sys.exit("no page in this picture")
    pdf.Root[MADE_FROM] = pikepdf.String("scan" if form == "TIFF" else "photo")
    out = io.BytesIO()
    pdf.save(out, deterministic_id=True)
    return out.getvalue()


def _pages_of(picture: Image.Image, form: str):
    if form != "TIFF":
        yield picture
        return
    if picture.n_frames > MOST_TIFF_PAGES:
        sys.exit(TOO_MANY_PAGES)
    for number in range(picture.n_frames):
        picture.seek(number)
        if not picture.tag_v2.get(REDUCED_COPY, 0) & 1:
            yield picture


def _upright_on_white(page: Image.Image) -> Image.Image:
    page.load()
    turned = page.getexif().get(ExifTags.Base.Orientation, 1)
    share = min(1, (KEPT_PIXELS / (page.width * page.height)) ** 0.5)
    if page.mode.startswith("I"):
        page = page.convert("I").point(lambda value: value / 256).convert("L")
    if page.has_transparency_data:
        ink = page.convert("RGBA")
        page = Image.new("RGB", ink.size, "white")
        page.paste(ink, mask=ink.getchannel("A"))
    if page.mode == "1" and share < 1:
        page = page.convert("L")
    if page.mode not in ("1", "L"):
        page = page.convert("RGB")
    if share < 1:
        page = page.resize((round(page.width * share), round(page.height * share)), Image.Resampling.LANCZOS)
    if turned in TURNS:
        page = page.transpose(TURNS[turned])
    page.info = {}
    return page


def _add_page(pdf: pikepdf.Pdf, page: Image.Image) -> None:
    short, long = A4_POINTS
    points = min(short / min(page.size), long / max(page.size))
    width, height = page.width * points, page.height * points
    if page.mode == "1":
        stream, encoding = zlib.compress(page.tobytes()), pikepdf.Name.FlateDecode
    else:
        sink = io.BytesIO()
        page.save(sink, "JPEG", quality=QUALITY, subsampling=0)
        stream, encoding = sink.getvalue(), pikepdf.Name.DCTDecode
    image = pdf.make_stream(
        stream, Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image, Width=page.width, Height=page.height, Filter=encoding,
        BitsPerComponent=1 if page.mode == "1" else 8, ColorSpace=pikepdf.Name.DeviceRGB if page.mode == "RGB" else pikepdf.Name.DeviceGray)
    made = pdf.add_blank_page(page_size=(width, height))
    made.obj.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Page=image))
    made.obj.Contents = pdf.make_stream(f"q {width:.4f} 0 0 {height:.4f} 0 0 cm /Page Do Q".encode())


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    Image.MAX_IMAGE_PIXELS = None
    sys.stdout.buffer.write(_converted(sys.stdin.buffer.read(), sys.argv[1]))
