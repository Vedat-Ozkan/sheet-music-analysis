from __future__ import annotations

import codecs
import functools
import io
import math
import os
import pickle
import re
import sys
import tempfile
import threading
import zipfile
import zlib
import xml.etree.ElementTree as ET
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Callable, Collection
from itertools import accumulate, chain, pairwise
from pathlib import Path
from dataclasses import dataclass, field, replace
from fractions import Fraction
from importlib.resources import files
from typing import TYPE_CHECKING
from xml.sax.saxutils import escape, unescape

import resvg_py
from PIL import Image, ImageChops

from engine import empty_staves, stacked_voices
from engine.absent_bars import fill_absent_bars
from engine.broken_marks import NamedBeam, beams_by_name, leave_out_rest_signs_over_notes, mend_marks, place_beams, take_beams_over_bar_lines
from engine.clefs import fill_bars_before_clefs, keep_the_last_of_two_clefs, place_clefs, place_visiting_notes, show_or_leave_out_hidden_clefs, time_clefs, undo_percussion_clefs_over_sharps_and_flats
from engine.errors import ScoreError
from engine.file_numbers import UNREADABLE, mark_signs_without_a_number, settle_numbers, take_marks_from_signs
from engine.lengths import mark_rests_that_fill_the_bar, one_division, write_halved_notes, write_types
from engine.named_signs import print_endings_with_their_words, write_named_signs
from engine.octave_lines import NamedLine, octave_lines, place_octave_lines, take_octave_signs
from engine.part_keys import keys_of_their_own, leave_out_hidden_keys, place_keys
from engine.part_metres import OwnMetres, metres_of_their_own, place_metres
from engine.pedals import pedals_as_held, pedals_as_printed, pedals_side_by_side
from engine.score import MEI, TOLERANCE, XML_ID, Event, Measure, PositionError, ScoreIndex, midi, musicxml_unit
from engine.score_lines import give_the_first_part_the_lines_of_the_score
from engine.shared_heads import OneDotOnASharedHead, give_shared_heads_their_stems
from engine.signs import drop_signs_of_hidden_notes, set_unseen_graces_apart, write_signs
from engine.text import FONT_DIR, FONT_FILES, MAIN as TEXT_FONT
from engine.tied_in import show_signs_of_notes_tied_in
from engine.ties import NamedSlur, ends_by_name, join_slurs, name_notes, place_slurs, place_ties, slurs_by_name, take_slurs_on_rests, tied_notes
from engine.tuplets import keep_time_with_the_file
from engine.voices import number_from_the_top

if TYPE_CHECKING:
    import verovio

    from engine.overlay import PageLayout



def _font_config() -> str:
    path = Path(tempfile.gettempdir()) / f"sheet-music-fonts-{zlib.crc32(str(FONT_DIR).encode())}.conf"
    part = path.with_suffix(f".{os.getpid()}")
    part.write_text((FONT_DIR / "fonts.conf").read_text().replace("<dir>FONTS</dir>", f"<dir>{escape(str(FONT_DIR))}</dir>"))
    part.replace(path)
    return str(path)


os.environ.setdefault("FONTCONFIG_FILE", _font_config())

PAPER = (8.5, 11)
FALLBACK_WIDTH = 2100
VEROVIO_OPTIONS = {
    "xmlIdChecksum": True,
    "svgViewBox": True,
    "pageWidth": 2100,
    "pageHeight": 2970,
    "scale": 40,
    "header": "none",
    "footer": "none",
    "breaks": "auto",
    "condense": "encoded",
    "lyricVerseCollapse": True,
    "lyricWordSpace": 2.0,
    "defaultTopMargin": 1.0,
    "defaultBottomMargin": 1.0,
}


UNDRAWN = {"breaks": "none"}
MAX_PIXELS = 40_000_000
INK_PROBE_WIDTH = 1000

LARGE_SCORE_STAVES = 4
MAX_MUSICXML_BYTES = 50 * 1024 * 1024
KEPT_REPAIRS = 4
KEPT_REPAIR_BYTES = 32 * 1024 * 1024
Repair = tuple[str, list[NamedLine], dict[str, str | None], list[NamedSlur], list[NamedBeam], dict[str, dict[int, int]], dict[str, OwnMetres]]
_repairs: OrderedDict[bytes, tuple[str, bytes]] = OrderedDict()
_repairs_in_use = threading.Lock()

BRACKET_MAX_STAVES = 5

ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV"}

_SHORT_NAME_SOURCE = {
    "Vln.": "violin, violino, violini, violine, violinen, violon, violons, violins",
    "Vla.": "viola, viole, bratsche, bratschen, violas",
    "Vc.": "cello, violoncello, violoncelli, violoncelle, violoncelles, violoncellos, cellos",
    "Vne.": "violone",
    "Vne. e Org.": "violone e organo",
    "D.B.": "double bass, double basses, contrabass, contrabasses, contrabasso, contrabbasso, contrabbassi, kontrabass, contrebasse",
    "Fl.": "flute, flauto, flauti, flöte, flöten, flûte, flûtes, flutes",
    "Picc.": "piccolo, flauto piccolo, kleine flöte, petite flûte",
    "Ob.": "oboe, oboi, oboen, hautbois, oboes",
    "E.H.": "english horn, cor anglais, corno inglese, englischhorn",
    "Cl.": "clarinet, clarinetto, clarinetti, klarinette, klarinetten, clarinette, clarinettes, clarinets",
    "B. Cl.": "bass clarinet, clarinetto basso, bassklarinette, clarinette basse",
    "Bsn.": "bassoon, fagotto, fagotti, fagott, fagotte, basson, bassons, bassoons",
    "Cbsn.": "contrabassoon, contrafagotto, kontrafagott, contrebasson",
    "Hn.": "horn, horns, corno, corni, waldhorn, waldhörner, hörner, cor, cors, french horn, french horns",
    "Tpt.": "trumpet, trumpets, tromba, trombe, trompete, trompeten, trompette, trompettes",
    "Trb.": "trombone, trombones, tenor trombone, trombone tenore, tromboni, posaune, posaunen",
    "B. Trb.": "bass trombone, trombone basso, bassposaune",
    "Tba.": "tuba",
    "Timp.": "timpani, timpano, timbales, pauken",
    "Hp.": "harp, arpa, harfe, harpe",
    "Org.": "organ, organo, orgel, orgue",
    "Gtr.": "guitar, chitarra, gitarre, guitare",
    "Hpsd.": "harpsichord, clavicembalo, cembalo, clavecin",
    "Pno.": "piano, pianoforte, klavier",
    "S.": "soprano, sopran, s, s.",
    "A.": "alto, contralto, a, a.",
    "T.": "tenor, tenore, t, t.",
    "B.": "bass, basso, bassus, b, b.",
    "Bar.": "baritone, baritono, bariton",
    "Vo.": "voice, voices, vocals, vocalist",
    "Ch.": "choir, chorus, coro, chor, choeur",
    "S. Sax.": "soprano saxophone, soprano sax",
    "A. Sax.": "alto saxophone, alto sax",
    "T. Sax.": "tenor saxophone, tenor sax",
    "B. Sax.": "baritone saxophone, baritone sax",
    "Rec.": "recorder, recorders",
    "Cel.": "celesta",
}
SHORT_NAMES = {name: abbr for abbr, names in _SHORT_NAME_SOURCE.items() for name in names.split(", ")}


WORD_APART = 10
PHRASE_MARK = re.compile(r"[{}]")
SPECIAL_NUMERAL = re.compile(r"@none|(?:Ger|Fr|It|N)\+?\d")
NAME_FROM_A_PROGRAM = re.compile(r"XPart \d+|MusicXML Part")
BLANKS_INSIDE = re.compile(r"(?<=\S) {2,}(?=\S)")
NO_NOTES = ("This file has no notes in it, only empty bars. Export it again from your music program, or send a PDF "
            "of the score.")
SCORE_ROOT = re.compile(r"<score-(?:partwise|timewise)\b")
SOUNDING_NOTE = re.compile(r"<(?:pitch|unpitched)[\s/>]")
SOUNDING_IN_MEI = re.compile(r"<note\b")
SIGN_BEFORE_ITS_BAR = re.compile(r'\ststamp="-[\d.]+"')
EMPTY_TEXT = re.compile(r"<((dir|dynam|tempo|title|persName)\b[^>]*)/>")


def parse_measures(measure_range: str | None) -> tuple[str, str] | None:
    if not measure_range or measure_range.strip().lower() == "all":
        return None
    match = re.fullmatch(r"\s*(\d+[a-z]*)\s*(?:[-\u2013\u2014]\s*(\d+[a-z]*)\s*)?", measure_range.lower())
    if not match:
        raise ScoreError('measure_range must look like "1-8", "5" or "16a-20", or be "all"')
    return match[1], match[2] or match[1]


@dataclass
class Engraving:
    svgs: list[str]
    preview_svgs: list[str] | None = field(default=None, kw_only=True)
    unshaded_svgs: list[str] | None = field(default=None, kw_only=True)
    print_pages: Callable[[], list[str]] | None = field(default=None, kw_only=True, repr=False, compare=False)
    key_drawn: bool = field(default=False, kw_only=True)
    preview_key_drawn: bool = field(default=False, kw_only=True)
    callouts: list[int] = field(default_factory=list, kw_only=True)
    spanned_bars: set[int] = field(default_factory=set, kw_only=True)
    marked: bool = field(default=False, kw_only=True)
    shaded_on_preview: list[int] = field(default_factory=list, kw_only=True)
    layouts: list[PageLayout] = field(default_factory=list, kw_only=True, repr=False, compare=False)

    @property
    def preview(self) -> Engraving:
        return replace(self, svgs=self.preview_svgs, preview_svgs=None, key_drawn=self.preview_key_drawn) if self.preview_svgs else self

    @property
    def unshaded(self) -> Engraving | None:
        return Engraving(self.unshaded_svgs) if self.unshaded_svgs else None

    @property
    def page_count(self) -> int:
        return len(self.svgs)

    def png(self, page: int = 1, width: int = 1400, colors: int = 128, pages: int = 1) -> bytes:
        parts = []
        for number in range(page, min(page + pages, self.page_count + 1)):
            image = self._raster(number, width)
            top, bottom = self._ink(image)
            parts.append(image.crop((0, top, image.width, bottom)))
        image = Image.new("RGB", (max(part.width for part in parts), sum(part.height for part in parts)), "#ffffff")
        y = 0
        for part in parts:
            image.paste(part, (0, y))
            y += part.height
        image = image.quantize(colors, method=Image.Quantize.MAXCOVERAGE, dither=Image.Dither.NONE)
        out = io.BytesIO()
        image.save(out, "PNG", optimize=True)
        return out.getvalue()

    def pdf(self) -> bytes:
        try:
            import cairosvg
            import pikepdf
        except (ImportError, OSError):
            if self.print_pages:
                sheets = Engraving(self.print_pages())
                pages = [sheets._raster(page, FALLBACK_WIDTH) for page in range(1, sheets.page_count + 1)]
            else:
                pages = [Image.open(io.BytesIO(self.png(page, width=FALLBACK_WIDTH))).convert("RGB") for page in range(1, self.page_count + 1)]
            out = io.BytesIO()
            pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=FALLBACK_WIDTH / PAPER[0])
            return out.getvalue()
        documents = []
        printed = self.print_pages() if self.print_pages else []
        for svg in printed:
            x, y, w, h = map(float, re.search(r'viewBox="([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+)"', svg).groups())
            page_svg = svg.replace("<svg ", f'<svg width="{w:g}" height="{h:g}" ', 1)
            if page_svg.startswith("<?xml"):
                page_svg = page_svg[page_svg.index("?>") + 2 :]
            sheet = (
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{PAPER[0] * 96:g}" height="{PAPER[1] * 96:g}" '
                f'viewBox="{x:g} {y:g} {w:g} {h:g}" preserveAspectRatio="xMidYMin meet">{page_svg}</svg>'
            )
            documents.append(pikepdf.Pdf.open(io.BytesIO(cairosvg.svg2pdf(bytestring=sheet.encode()))))
        for page in range(1, 0 if printed else self.page_count + 1):
            svg = self.svgs[page - 1]
            box = re.search(r'viewBox="([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+)"', svg)
            x, y, w, h = map(float, box.groups())
            image = self._raster(page, INK_PROBE_WIDTH)
            top, bottom = self._ink(image)
            scale = h / image.height
            page_svg = svg.replace("<svg ", f'<svg width="{w:g}" height="{h:g}" ', 1)
            if page_svg.startswith("<?xml"):
                page_svg = page_svg[page_svg.index("?>") + 2 :]
            trimmed = (
                f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x:g} {y + top * scale:g} {w:g} {(bottom - top) * scale:g}">'
                f"{page_svg}</svg>"
            )
            documents.append(pikepdf.Pdf.open(io.BytesIO(cairosvg.svg2pdf(bytestring=trimmed.encode(), output_width=794))))
        merged = pikepdf.Pdf.new()
        for document in documents:
            merged.pages.extend(document.pages)
        out = io.BytesIO()
        merged.save(out)
        return out.getvalue()

    def _raster(self, page: int, width: int) -> Image.Image:
        svg = self.svgs[page - 1]
        _, _, w, h = map(float, re.search(r'viewBox="([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+)"', svg).groups())
        width = min(width, math.floor(math.sqrt(MAX_PIXELS * w / h)))
        raw = bytes(
            resvg_py.svg_to_bytes(
                svg_string=svg,
                background="#ffffff",
                width=width,
                skip_system_fonts=True,
                font_files=FONT_FILES,
                font_family=TEXT_FONT,
                serif_family=TEXT_FONT,
            )
        )
        return Image.open(io.BytesIO(raw)).convert("RGB")

    @staticmethod
    def _ink(image: Image.Image) -> tuple[int, int]:
        ink = ImageChops.difference(image, Image.new("RGB", image.size, "#ffffff")).getbbox()
        if not ink:
            return 0, image.height
        pad = round(image.width * 0.025)
        return max(ink[1] - pad, 0), min(ink[3] + pad, image.height)


def local_toolkit() -> verovio.toolkit:
    import verovio
    toolkit = verovio.toolkit(False)
    toolkit.setResourcePath(str(files("verovio") / "data"))
    return toolkit


new_toolkit: Callable[[], verovio.toolkit] = local_toolkit


MOST_STAFF_LINES = 20
STAFF_LINES_IN_TEXT = re.compile(r"<staff-lines\b[^>]*>(.*?)</", re.S)
NOT_READ_AS_TEXT = re.compile(r"<!--.*?-->|<!\[CDATA\[|\]\]>", re.S)
CHARACTER_BY_NUMBER = re.compile(r"&#(?:(\d{1,6})|x([0-9a-fA-F]{1,5}));")
LEADING_NUMBER = re.compile(r"\s*\+?0*(\d+)")
TOO_MANY_STAFF_LINES = (f"This file asks for a staff of more than {MOST_STAFF_LINES} lines, which cannot be drawn. Exporting it again from "
                        "your music program may put it right.")


class TooManyStaffLines(ScoreError):
    pass


MOST_NOTES_IN_A_BAR, MOST_NOTES = 1_000, 65_000
NOTE_IN_TEXT, BAR_IN_TEXT = re.compile(r"<(?:[\w.-]+:)?note[\s/>]"), re.compile(r"<(?:[\w.-]+:)?measure[\s/>]")
TOO_LONG_AN_EXPONENT = dict.fromkeys(("duration", "divisions", "offset", "actual-notes", "normal-notes", "chromatic"), 3) | {"alter": 4}
NUMBER_WITH_AN_EXPONENT = re.compile(r"\s*[-+]?(?=\d|\.\d)[\d._]*[eE][-+]?([\d_]+)\s*")
AGAIN_OR_A_PDF = "Export it again from your music program, or send a PDF of the score."
UNREADABLE_LENGTH = f"This file has a note length I cannot read. {AGAIN_OR_A_PDF}"
TOO_MANY_NOTES_IN_A_BAR = f"One bar of this file holds more than {MOST_NOTES_IN_A_BAR:,} notes, more than I can draw. {AGAIN_OR_A_PDF}"
TOO_MANY_NOTES = "This file holds more notes than I can draw at once. Send one movement or section at a time."


def notes_in_bars(root: ET.Element) -> list[int]:
    in_bars = [0]
    for element in root.iter():
        name = element.tag.rpartition("}")[2]
        if name in ("measure", "part"):
            in_bars.append(0)
        elif name == "note":
            in_bars[-1] += 1
        elif name in TOO_LONG_AN_EXPONENT and (number := NUMBER_WITH_AN_EXPONENT.fullmatch(element.text or "")) and len(number[1]) >= TOO_LONG_AN_EXPONENT[name]:
            raise ScoreError(UNREADABLE_LENGTH)
    return in_bars


@functools.lru_cache(maxsize=2)
def refuse_staves_that_cannot_be_drawn(text: str) -> None:
    try:
        root = ET.fromstring(text)
        in_bars = notes_in_bars(root)
        written = ["".join(lines.itertext()) for lines in root.iterfind(".//{*}staff-lines")]
    except ET.ParseError:
        read_as_text = NOT_READ_AS_TEXT.sub("", text)
        in_bars = [len(NOTE_IN_TEXT.findall(bar)) for bar in BAR_IN_TEXT.split(read_as_text)[1:]]
        written = [CHARACTER_BY_NUMBER.sub(lambda named: chr(int(named[1] or named[2], 10 if named[1] else 16)), found)
                   for found in STAFF_LINES_IN_TEXT.findall(read_as_text)]
    if max(in_bars, default=0) > MOST_NOTES_IN_A_BAR:
        raise ScoreError(TOO_MANY_NOTES_IN_A_BAR)
    if sum(in_bars) > MOST_NOTES:
        raise ScoreError(TOO_MANY_NOTES)
    numbers = [number[1] for number in map(LEADING_NUMBER.match, written) if number]
    if any(len(number) > 2 or int(number) > MOST_STAFF_LINES for number in numbers):
        raise TooManyStaffLines(TOO_MANY_STAFF_LINES)


def require_notes(score: bytes) -> None:
    text = musicxml_text(score)
    if SCORE_ROOT.search(text[:5000]) and not SOUNDING_NOTE.search(text):
        raise ScoreError(NO_NOTES)


def local_index(score: bytes) -> ScoreIndex:
    return ScoreIndex(load_toolkit(score, UNDRAWN).getMEI())


new_index: Callable[[bytes], ScoreIndex] = local_index


@functools.lru_cache(maxsize=2)
def index_and_copy(score: bytes) -> tuple[ScoreIndex, str]:
    return new_index(score), _repair_kept(score, musicxml_text(score))[0]


def score_index(score: bytes) -> ScoreIndex:
    return index_and_copy(score)[0]


def load_toolkit(score: bytes, options: dict | None = None, *, keep_pedals: bool = False, print_pedals: bool = False, labelled_bars: Collection[int] = (),
                 bar_names: dict[int, str] | None = None) -> verovio.toolkit:
    toolkit = ExcerptsKeepTheirLines(OneDotOnASharedHead(new_toolkit()))
    options = {**VEROVIO_OPTIONS, **(options or {})}
    toolkit.setOptions({**options, **UNDRAWN})
    text = musicxml_text(score)
    refuse_staves_that_cannot_be_drawn(text)
    if not SCORE_ROOT.search(text[:5000]):
        raise ScoreError("This file is not MusicXML" + (" but a PDF" if score[:5] == b"%PDF-" else ""))
    print_pedals = print_pedals and not written_by_the_pdf_reader(text)
    importable, lines, tied, slurs, long_beams, own_keys, own_metres = _repair_kept(score, text)
    if keep_pedals:
        importable = pedals_as_held(importable)
    loaded = toolkit.loadData(pedals_as_printed(importable) if print_pedals else importable)
    if not loaded:
        raise ScoreError(UNREADABLE)
    _tidy(toolkit, text, _readable_names(score), keep_pedals, print_pedals, labelled_bars, bar_names, lines, tied, slurs, long_beams, own_keys, own_metres)
    if len(set(re.findall(r'<staffDef\b[^>]*\bn="(\d+)"', toolkit.getMEI()))) <= LARGE_SCORE_STAVES:
        toolkit.setOptions({"systemDivider": "none"})
    if options["breaks"] != "none":
        mei = toolkit.getMEI()
        shown, hidden = empty_staves.left_out(toolkit, mei, text)
        if hidden or 'optimize="true"' in mei:
            toolkit.loadData(empty_staves.keep(shown, empty_staves.used_staves(shown, hidden) if hidden else empty_staves.staves_with_words_or_headings(shown)))
    toolkit.setOptions({"breaks": options["breaks"]})
    mei = toolkit.getMEI()
    bars = [(bar.group(1), not SOUNDING_IN_MEI.search(bar.group(0))) for bar in re.finditer(r'<measure\b[^>]*xml:id="([^"]+)".*?</measure>', mei, flags=re.S)]
    if 'optimize="true"' in mei and any(silent for _, silent in bars):
        toolkit = SilentSystemsShown(toolkit, bars)
    if options["breaks"] != "none":
        toolkit.redoLayout()
    return toolkit


class ExcerptsKeepTheirLines:
    def __init__(self, toolkit: verovio.toolkit):
        self._toolkit = toolkit
        self._mei = ""
        self._selected = ""
        self._breaks = ""

    def __getattr__(self, name: str):
        return getattr(self._toolkit, name)

    def setOptions(self, options: dict) -> bool:
        self._breaks = options.get("breaks", self._breaks)
        return self._toolkit.setOptions(options)

    def loadData(self, data: str) -> bool:
        self._mei, self._selected = data, ""
        return self._toolkit.loadData(data)

    def select(self, selection: dict) -> bool:
        self._selected = selection.get("measureRange", "")
        return self._toolkit.select(selection)

    def redoLayout(self, *options) -> None:
        if self._breaks == "line" and self._selected:
            mei, selected = _with_a_last_line_to_lose(self._mei, self._selected)
            self._toolkit.select({})
            self._toolkit.setOptions(UNDRAWN)
            self._toolkit.loadData(mei)
            self._toolkit.setOptions({"breaks": self._breaks})
            self._toolkit.select({"measureRange": selected})
        self._toolkit.redoLayout(*options)


def break_before(mei: str, bars: list[str]) -> str:
    for id in bars:
        start = mei.rindex("<measure", 0, mei.index(f'xml:id="{id}"'))
        if ending := re.search(r"<ending\b[^>]*>\s*\Z", mei[:start]):
            start = ending.start()
        if not re.search(r"<sb\b[^>]*/>\s*\Z", mei[:start]):
            mei = mei[:start] + "<sb />" + mei[start:]
    return mei


def _with_a_last_line_to_lose(mei: str, selected: str) -> tuple[str, str]:
    first, last = map(int, selected.split("-"))
    bars = list(re.finditer(r'<measure\b[^>]*?xml:id="([^"]+)".*?</measure>', mei, flags=re.S))
    if len(bars) == last or bars[last][1] != "after-the-last-bar":
        numbers = sorted(set(re.findall(r'<staffDef\b[^>]*?\bn="(\d+)"', mei)), key=int)
        staves = "".join(f'<staff n="{number}"><layer n="1"><mSpace /></layer></staff>' for number in numbers)
        end = bars[last - 1].end()
        mei = f'{mei[:end]}<measure xml:id="after-the-last-bar">{staves}</measure>{mei[end:]}'
    return break_before(mei, ["after-the-last-bar"]), f"{first}-{last + 1}"


class RememberedPages:
    def __init__(self, toolkit: verovio.toolkit):
        self._toolkit = toolkit
        self._pages: dict[int, str] = {}
        self._mei: str | None = None

    def __getattr__(self, name: str):
        if name in ("loadData", "redoLayout", "select", "setOptions"):
            self._pages.clear()
            self._mei = None
        return getattr(self._toolkit, name)

    def getMEI(self) -> str:
        self._mei = self._mei or self._toolkit.getMEI()
        return self._mei

    def renderToSVG(self, page: int = 1) -> str:
        if page not in self._pages:
            self._pages[page] = self._toolkit.renderToSVG(page)
        return self._pages[page]


class SilentSystemsShown:
    def __init__(self, toolkit: verovio.toolkit, bars: list[tuple[str, bool]]):
        self._toolkit = toolkit
        self._bars = bars
        self._selected: str | None = None
        self._drawn: dict[int, str] = {}

    def __getattr__(self, name: str):
        return getattr(self._toolkit, name)

    def setOptions(self, options: dict) -> bool:
        self._drawn.clear()
        return self._toolkit.setOptions(options)

    def select(self, selection: dict) -> bool:
        self._drawn.clear()
        self._selected = selection.get("measureRange", "") if selection else None
        return self._toolkit.select(selection)

    def loadData(self, data: str) -> bool:
        self._toolkit.setOptions({"condense": VEROVIO_OPTIONS["condense"]})
        self._selected = None
        loaded = self._toolkit.loadData(data)
        self._show_staves_if_a_system_is_silent()
        return loaded

    def redoLayout(self, *options) -> None:
        self._toolkit.setOptions({"condense": VEROVIO_OPTIONS["condense"]})
        self._toolkit.redoLayout(*options)
        self._show_staves_if_a_system_is_silent()

    def renderToSVG(self, page: int = 1) -> str:
        return self._drawn.pop(page, None) or self._toolkit.renderToSVG(page)

    def _show_staves_if_a_system_is_silent(self) -> None:
        self._drawn.clear()
        if self._a_system_is_silent():
            self._drawn.clear()
            self._toolkit.setOptions({"condense": "none"})
            self._toolkit.redoLayout()

    def _a_system_is_silent(self) -> bool:
        if self._selected is None:
            return any(not SOUNDING_IN_MEI.search(system) for system in re.split(r"<system\b", self._toolkit.getMEI({"scoreBased": False}))[1:])
        first, _, last = self._selected.partition("-")
        selected = self._bars[int(first) - 1:int(last)] if first.isdigit() and last.isdigit() else self._bars
        for page in sorted({self._toolkit.getPageWithElement(id) for id, silent in selected if silent} - {0}):
            self._drawn[page] = self._toolkit.renderToSVG(page)
        return any('class="staff' not in system for svg in self._drawn.values() for system in svg.split('class="system"')[1:])


def _tidy(toolkit: verovio.toolkit, musicxml: str, names: dict[str, str], keep_pedals: bool, print_pedals: bool, labelled_bars: Collection[int],
          bar_names: dict[int, str] | None, lines: list[NamedLine], tied: dict[str, str | None], slurs: list[NamedSlur], long_beams: list[NamedBeam],
          own_keys: dict[str, dict[int, int]], own_metres: dict[str, OwnMetres]) -> None:
    mei = toolkit.getMEI()
    patched = _opening_bar(EMPTY_TEXT.sub(r"<\1></\2>", mei), musicxml)
    rests = _rest_bars(patched)
    patched = re.sub(r"<measure\b(?:(?!</measure>).)*?<multiRest\b.*?</measure>", lambda m: _multi_rest(m, rests, labelled_bars), patched, flags=re.S)
    patched = _count_ahead_in_drawn_bars(patched)
    for part, name in names.items():
        patched = re.sub(rf'(<staffDef\b[^>]*xml:id="{re.escape(part)}"[^>]*>\s*<label\b[^>]*>)[^<]*', lambda m: m.group(1) + escape(name), patched)
    patched = re.sub(
        r"<(label|labelAbbr)\b[^>]*>.*?</\1>",
        lambda m: re.sub(r"accidental(Flat|Sharp|Natural)", lambda a: {"Flat": "♭", "Sharp": "♯", "Natural": "♮"}[a.group(1)], m.group(0)).replace("&amp;amp;", "&amp;"),
        patched,
        flags=re.S,
    )
    patched = re.sub(
        r"<harm\b[^>]*>[^<]*</harm>",
        lambda m: re.sub(r"(?<=[^>])([b#])(?=1?\d)", lambda a: "♭" if a.group(1) == "b" else "♯", m.group(0)),
        patched,
    )
    patched = re.sub(
        r"(<staffDef\b[^>]*?(?<!/)>)((?:(?!</staffDef>).)*?</staffDef>)",
        lambda m: m.group(0) if "<clef" in m.group(2) or "clef.shape" in m.group(1) else m.group(1) + '<clef shape="G" line="2" />' + m.group(2),
        patched,
        flags=re.S,
    )
    patched = place_clefs(patched)
    cancelled = re.findall(r'<clef\b[^>]*xml:id="([^"]+)"[^>]*/>(?=\s*<clef\b(?![^>]*\bsameas=))', patched)
    for clef in cancelled:
        patched = re.sub(rf'<clef\b[^>]*(?:xml:id="{clef}"|sameas="#{clef}")[^>]*/>', "", patched)
    patched = re.sub(
        r'<(dynam|hairpin)\b([^>]*?)\s*\bvgrp="[^"]*"([^>]*>)',
        r"<\1\2\3",
        patched,
    )
    patched = re.sub(
        r'<(dynam|hairpin)\b([^>]*?\bstaff="(\d+)")',
        lambda m: f'<{m.group(1)} vgrp="{900 + int(m.group(3))}"{m.group(2)}',
        patched,
    )
    patched = _short_names_and_bracket(patched, for_one_singer(musicxml))
    if len(re.findall(r"<staffDef\b", patched)) > BRACKET_MAX_STAVES:
        patched = re.sub(r"<scoreDef\b(?![^>]*\boptimize=)", '<scoreDef optimize="true"', patched, count=1)
    patched = take_marks_from_signs(patched)
    patched = _drop_title_and_pedal_words(patched, _movement_names(musicxml), print_pedals)
    if not (keep_pedals or print_pedals):
        patched = re.sub(r"<pedal\b[^>]*/>", "", patched)
    patched = pedals_side_by_side(patched)
    patched = re.sub(r"(<tempo\b[^>]*>(?:(?!</tempo>).)*?</rend>)\(", r"\1 (", patched, flags=re.S)
    patched = _dashes_to_words(patched)
    patched = _end_marks_at_dynamics(patched, own_metres)
    patched = SIGN_BEFORE_ITS_BAR.sub(' tstamp="1"', patched)
    patched = re.sub(r"<measure\b.*?</measure>", _join_words_to_dynamics, patched, flags=re.S)
    patched = re.sub(r"<measure\b.*?</measure>", _merge_simultaneous_dynamics, patched, flags=re.S)
    patched = re.sub(r"<measure\b.*?</measure>", _unalign_words_at_one_moment, patched, flags=re.S)
    patched = _separate_hairpins(patched, own_metres)
    patched = print_endings_with_their_words(patched, musicxml)
    patched = place_ties(patched, tied)
    patched = place_slurs(patched, slurs)
    patched = place_beams(patched, long_beams)
    patched = _drop_copied_chords(patched)
    patched = _slurs_and_beams_to_chords(patched)
    patched = _MEASURE.sub(_draw_each_mark_once, patched)
    patched = _spread_ties(patched)
    patched = _clefs_before_barlines(patched)
    patched = _name_drawn_bars(patched, bar_names)
    patched = _unbeam_noteless(patched)
    patched = number_from_the_top(patched)
    patched = _join_the_words_of_two_voices(patched)
    patched = _keep_a_row_for_word_lines(patched)
    patched = place_octave_lines(patched, lines)
    patched = place_keys(patched, own_keys)
    patched = place_metres(patched, own_metres)
    patched = keep_time_with_the_file(patched)
    patched = place_visiting_notes(patched)
    patched = fill_bars_before_clefs(patched)
    patched = give_shared_heads_their_stems(patched)
    if patched != mei:
        toolkit.loadData(patched)


def _rest_bars(mei: str) -> dict[str, list[Measure]]:
    if "<multiRest" not in mei:
        return {}
    rests: dict[str, list[Measure]] = {}
    first = None
    for measure in ScoreIndex(mei).measures:
        if first is not None and measure.id.startswith(f"{first.id}-"):
            rests[first.id].append(measure)
        else:
            first = measure
            rests[measure.id] = [measure]
    return rests


def _multi_rest(match: re.Match, rests: dict[str, list[Measure]], labelled_bars: Collection[int]) -> str:
    measure = match.group(0)
    opening = measure[: measure.index(">") + 1]
    identity = re.search(r'xml:id="([^"]+)"', opening)
    bars = rests.get(identity.group(1)) if identity else None
    if not bars:
        return measure
    if len(bars) > 1 and not any(bar.number in labelled_bars for bar in bars[1:]):
        return measure
    right = re.search(r'\sright="[^"]*"', opening)
    if right and len(bars) > 1:
        measure = measure.replace(opening, opening.replace(right.group(0), ""), 1)
    staves = "".join(f'<staff n="{n}"><layer n="1"><mRest /></layer></staff>' for n in re.findall(r'<staff\b[^>]*\bn="(\d+)"', measure))
    copies = [f'<measure xml:id="{bar.id}" n="{bar.name}"{right.group(0) if right and bar is bars[-1] else ""}>{staves}</measure>'
              for bar in bars[1:]]
    return re.sub(r"<multiRest\b[^>]*/>", "<mRest />", measure) + "".join(copies)


def _count_ahead_in_drawn_bars(mei: str) -> str:
    measures = re.findall(r"<measure\b.*?</measure>", mei, flags=re.S)
    spans = [int(rest.group(1)) if (rest := re.search(r'<multiRest\b[^>]*\bnum="(\d+)"', measure)) else 1 for measure in measures]
    if all(span == 1 for span in spans):
        return mei
    starts = list(accumulate(spans, initial=0))
    positions = iter(range(len(measures)))

    def redrawn(match: re.Match) -> str:
        position = next(positions)

        def ahead(finish: re.Match) -> str:
            landing = min(bisect_right(starts, starts[position] + int(finish.group(1))) - 1, len(measures) - 1)
            return f'tstamp2="{landing - position}m+'

        return re.sub(r'tstamp2="(\d+)m\+', ahead, match.group(0))

    return re.sub(r"<measure\b.*?</measure>", redrawn, mei, flags=re.S)


def _name_drawn_bars(mei: str, bar_names: dict[int, str] | None) -> str:
    named = {segment.id: (bar_names or {}).get(measure.number, measure.name)
             for measure in ScoreIndex(mei).measures for segment in measure.segments}

    def renamed(match: re.Match) -> str:
        opening = match.group(0)
        identity = re.search(r'xml:id="([^"]+)"', opening)
        written = re.search(r'\bn="([^"]*)"', opening)
        name = named.get(identity.group(1)) if identity else None
        if name is None or (written and written.group(1) == name):
            return opening
        if written is None:
            return opening.replace("<measure", f'<measure n="{name}"', 1)
        return opening.replace(written.group(0), f'n="{name}" label="{written.group(1)}"', 1)

    return re.sub(r"<measure\b[^>]*>", renamed, mei)


HOMR_READING = "homr, read from a PDF"
NUMBERED_AS_PRINTED = "numbered-as-printed"


def read_by_homr(musicxml: str) -> bool:
    return f"<software>{HOMR_READING}<" in musicxml


def written_by_the_pdf_reader(musicxml: str) -> bool:
    return "<software>Audiveris" in musicxml or read_by_homr(musicxml)


def _opening_bar(mei: str, musicxml: str) -> str:
    if not written_by_the_pdf_reader(musicxml) and f'name="{NUMBERED_AS_PRINTED}"' not in musicxml:
        return _number_unmarked_pickup(mei)
    opening = re.search(r"<measure\b[^>]*>", mei)
    if opening is None or 'implicit="yes"' in re.search(r"<measure\s[^>]*>", musicxml).group(0):
        return mei
    return mei.replace(opening.group(0), opening.group(0).replace(' metcon="false"', ""), 1)


def _number_unmarked_pickup(mei: str) -> str:
    measures = ScoreIndex(mei).measures
    if len(measures) < 2 or measures[0].label != "1" or measures[1].label != "2" or not measures[0].is_short:
        return mei
    first = measures[0]
    completed_at_the_end = abs(first.content_length + measures[-1].content_length - first.full_length) <= TOLERANCE
    lengths = {}
    for event in first.events:
        lengths[event.staff] = max(lengths.get(event.staff, Fraction(0)), event.onset + event.duration)
    every_staff_even = set(lengths) == {event.staff for measure in measures for event in measure.events} and len(set(lengths.values())) == 1
    if not (completed_at_the_end or every_staff_even):
        return mei
    mei = re.sub(r'(<measure\b[^>]*\bn=")(\d+)(")', lambda m: f"{m.group(1)}{int(m.group(2)) - 1}{m.group(3)}", mei)
    opening = re.search(rf'<measure\b[^>]*xml:id="{re.escape(first.id)}"[^>]*>', mei).group(0)
    marked = opening if "metcon=" in opening else opening.replace("<measure", '<measure metcon="false"', 1)
    return mei.replace(opening, marked, 1)


SUNG_WORD = re.compile(r"<lyric\b(?:(?!</lyric>).)*?<text\b[^>]*>\s*[^<\s]", re.S)
SEVERAL_STAVES = re.compile(r"<staves>\s*[2-9]")


def _short_name(name: str) -> str:
    name = re.sub(r"<[^>]+>", "", unescape(name)).strip()
    numbers = [
        int(m.group(1)) if m.group(1) else {"I": 1, "II": 2, "III": 3, "IV": 4}[m.group(2)]
        for m in re.finditer(r"(?<![\w.])(?:([1-4])(?:st|nd|rd|th)?|(I{1,3}|IV))(?![\w])", name)
    ]
    base = re.sub(r"(?<![\w.])(?:[1-4](?:st|nd|rd|th)?|I{1,3}|IV)(?!\w)|\bin [A-G][♭♯b#]?(?!\w)|[()&,]", " ", name)
    base = " ".join(base.lower().split())
    short = SHORT_NAMES.get(base) or SHORT_NAMES.get(base.rstrip(" ."))
    if not short:
        return ""
    return short + (" " + ", ".join(ROMAN[n] for n in numbers) if numbers else "")


def for_one_singer(musicxml: str) -> bool:
    parts = [(bool(SUNG_WORD.search(part)), not SEVERAL_STAVES.search(part)) for part in re.findall(r"<part\s.*?</part>", musicxml, flags=re.S)]
    sung = [on_one_staff for with_words, on_one_staff in parts if with_words]
    return (sum(sung) or len(sung)) == 1 and parts.count((False, True)) <= 1


def _short_names_and_bracket(mei: str, one_singer: bool) -> str:

    def add_abbr(match: re.Match) -> str:
        label, abbr = match.group(1), match.group(2)
        short = _short_name(label)
        if not short or (abbr and re.sub(r"<[^>]+>", "", abbr).strip() != re.sub(r"<[^>]+>", "", label).strip()):
            return match.group(0)
        return label + f"<labelAbbr>{escape(short)}</labelAbbr>"

    if one_singer:
        mei = re.sub(r"<labelAbbr\b[^>]*>.*?</labelAbbr>", "", mei, flags=re.S)
    else:
        mei = re.sub(r"(<label\b[^>]*>.*?</label>)\s*(<labelAbbr\b[^>]*>.*?</labelAbbr>)?", add_abbr, mei, flags=re.S)
    staves = set(re.findall(r'<staffDef\b[^>]*\bn="(\d+)"', mei))
    if "<grpSym" not in mei and 2 < len(staves) <= BRACKET_MAX_STAVES:
        mei = re.sub(r"(<staffGrp\b[^>]*?)>", r'\1 bar.thru="true"><grpSym symbol="bracket" />', mei, count=1)
    return mei


def _clefs_before_barlines(mei: str) -> str:
    texts = re.findall(r"<measure\b.*?</measure>", mei, flags=re.S)
    staff = r'<staff\b[^>]*\bn="{}"[^>]*>.*?</staff>'
    for i in range(1, len(texts)):
        for body in re.findall(r"<staff\b.*?</staff>", texts[i], flags=re.S):
            n = re.search(r'\bn="(\d+)"', body).group(1)
            previous = re.search(staff.format(n), texts[i - 1], flags=re.S)
            leading = re.match(r"(.*?)(<clef\b[^>]*/>)", body, flags=re.S)
            if (
                not previous
                or not leading
                or re.search(r"<(note|rest|chord|space|mRest|mSpace)\b", leading.group(1))
                or len(re.findall(r"<layer\b", body)) != 1
                or len(re.findall(r"<layer\b", previous.group(0))) != 1
            ):
                continue
            texts[i] = texts[i].replace(body, body.replace(leading.group(2), "", 1), 1)
            moved = re.sub(r"(</layer>\s*</staff>)$", lambda m: leading.group(2) + m.group(1), previous.group(0))
            texts[i - 1] = texts[i - 1][: previous.start()] + moved + texts[i - 1][previous.end() :]
    parts = re.split(r"<measure\b.*?</measure>", mei, flags=re.S)
    return "".join(part + text for part, text in zip(parts, texts)) + parts[-1]


def _movement_names(musicxml: str) -> set[str]:
    return {unescape(name).strip() for name in re.findall(r"<movement-(?:title|number)\b[^>]*>([^<]+)<", musicxml)}


DIRECTION = re.compile(r"<dir\b.*?</dir>", re.S)
TYPED_PEDAL = re.compile(r"Ped\.?|Pedal")


def _drop_title_and_pedal_words(mei: str, kept: Collection[str] = (), print_pedals: bool = False) -> str:
    head = mei[: mei.find("</meiHead>")]
    names = {unescape(name).strip() for name in re.findall(r"<(?:title|persName)\b[^>]*>([^<]+)<", head)} - set(kept)
    typed_pedals = any(TYPED_PEDAL.fullmatch(_plain_text(words)) for words in DIRECTION.findall(mei))

    def drop(match: re.Match) -> str:
        text = _plain_text(match.group(0))
        heading = re.fullmatch(r"Movement [IVX\d]+", text)
        named = any(name == text or len(name.split()) > 1 and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text) for name in names)
        pedal = TYPED_PEDAL.fullmatch(text) or typed_pedals and text == "*"
        return "" if heading or named or pedal and not print_pedals else match.group(0)

    return DIRECTION.sub(drop, mei)


def _plain_text(words: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", words)).split())


def musicxml_file(score: bytes) -> bytes:
    if score[:2] != b"PK":
        return score
    try:
        with zipfile.ZipFile(io.BytesIO(score)) as archive:
            def member(name: str) -> bytes:
                if archive.getinfo(name).file_size > MAX_MUSICXML_BYTES:
                    raise ScoreError("The score inside this .mxl file is larger than 50 MB")
                return archive.read(name)

            container = ET.fromstring(member("META-INF/container.xml"))
            rootfiles = [e for e in container.iter() if e.tag.endswith("rootfile") and e.get("full-path")]
            chosen = next((e for e in rootfiles if e.get("media-type") in (None, "application/vnd.recordare.musicxml+xml")),
                          rootfiles[0])
            path = chosen.get("full-path")
            return member(path if path in archive.namelist() else path.encode().decode("cp437"))
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, KeyError, IndexError, ET.ParseError) as error:
        raise ScoreError("This file is not MusicXML: its .mxl archive could not be read") from error


def musicxml_text(score: bytes) -> str:
    return xml_text(musicxml_file(score))


def xml_text(data: bytes) -> str:
    if data[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.removeprefix(codecs.BOM_UTF8).decode("latin-1")


def _repair_kept(score: bytes, text: str) -> Repair:
    with _repairs_in_use:
        if score in _repairs:
            _repairs.move_to_end(score)
            importable, values = _repairs[score]
            return importable, *pickle.loads(values)
    importable, *values = _importable(text)
    with _repairs_in_use:
        _repairs[score] = importable, pickle.dumps(values)
        while len(_repairs) > KEPT_REPAIRS or sum(len(file) + sys.getsizeof(kept) + len(packed) for file, (kept, packed) in _repairs.items()) > KEPT_REPAIR_BYTES:
            _repairs.popitem(last=False)
    return importable, *values


def _importable(text: str) -> Repair:
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return text, [], {}, [], [], {}, {}
    settled = mark_signs_without_a_number(root) | settle_numbers(root) | fill_absent_bars(root)
    rescaled = [one_division(part) for part in root.findall("part")]
    if write_types(root) or settled or any(rescaled):
        text = ET.tostring(root, encoding="unicode")
    own_metres = metres_of_their_own(root)
    changed = [undo_percussion_clefs_over_sharps_and_flats(root), leave_out_rest_signs_over_notes(root), set_unseen_graces_apart(root), write_halved_notes(root), mark_rests_that_fill_the_bar(root), write_named_signs(root), _leave_out_names_no_one_gave(root), _number_verses(root), _leave_out_lines_inside_words(root), _state_the_side_of_marks_above_the_staff(root), leave_out_hidden_keys(root), give_the_first_part_the_lines_of_the_score(root), mend_marks(root), _show_every_staff(root)]
    lines = []
    analysed = any(PHRASE_MARK.search(label.get("text", "")) for label in root.iterfind(".//harmony/kind") if label.text == "none")
    for part in root.findall("part"):
        bars, unit = part.findall("measure"), Fraction(1)
        for bar in bars:
            unit = musicxml_unit(bar.findtext("attributes/divisions")) or unit
            if bar.find("note") is not None:
                changed.append(_start_orphan_chords_in(bar) | _step_back_where_the_voice_changes_in(bar) | _separate_voices_in(bar, float(TOLERANCE * unit)) | _printed_harmonies_in(bar, analysed) | _keep_line_breaks_in(bar) | _order_words_by_place_in(bar) | _keep_words_after_the_tempo_number_in(bar) | _take_blanks_that_are_not_printed_in(bar))
        over_part = octave_lines(bars)
        changed += [join_slurs(bars), drop_signs_of_hidden_notes(bars), write_signs(bars, over_part, on_hidden_notes=False), take_octave_signs(bars)]
        lines += over_part
    changed += [keep_the_last_of_two_clefs(root), show_or_leave_out_hidden_clefs(root), time_clefs(root)]
    tied = [pair for part in root.findall("part") for pair in tied_notes(part.findall("measure"))]
    slurs = [slur for part in root.findall("part") for slur in take_slurs_on_rests(part.findall("measure"))]
    long_beams = [beam for part in root.findall("part") for beam in take_beams_over_bar_lines(part.findall("measure"))]
    name_notes(root, [*(note for line in lines for note in line.notes), *(note for tie in tied for note in tie if note is not None), *(note for slur in slurs for note in slur[:2]), *chain(*(notes for notes, _ in long_beams))])
    own_keys = keys_of_their_own(root)
    importable = ET.tostring(root, encoding="unicode") if any(changed) or tied or slurs or long_beams or own_keys or own_metres else text
    return importable, [line.named() for line in lines], ends_by_name(tied), slurs_by_name(slurs), beams_by_name(long_beams), own_keys, own_metres


def _show_every_staff(root: ET.Element) -> bool:
    hiding = [details for details in root.iter("staff-details") if details.get("print-object") == "no"]
    for details in hiding:
        details.set("print-object", "yes")
    return bool(hiding)


def _keep_line_breaks_in(segment: ET.Element) -> bool:
    broken = [(line, following) for together in segment.iter("direction-type") for line, following in pairwise(together.findall("words"))
              if (line.text or "").endswith("\n") and (following.text or "").strip()]
    for line, following in broken:
        line.text, following.text = line.text.rstrip("\n"), "\n" + following.text
    return bool(broken)


def _keep_words_after_the_tempo_number_in(segment: ET.Element) -> bool:
    late = [(direction, sign.find("metronome/per-minute"), following) for direction in segment.iter("direction")
            for sign, following in pairwise(direction.findall("direction-type"))
            if sign.find("metronome/per-minute") is not None and sign.find("metronome[@parentheses='yes']") is None and following.find("words") is not None]
    for direction, number, following in late:
        number.text = " ".join("".join([number.text or "", *(words.text or "" for words in following.iter("words"))]).split())
        direction.remove(following)
    return bool(late)


def _take_blanks_that_are_not_printed_in(segment: ET.Element) -> bool:
    spaced = [words for words in segment.iter("words") if BLANKS_INSIDE.search(words.text or "")]
    for words in spaced:
        words.text = BLANKS_INSIDE.sub(" ", words.text)
    return bool(spaced)


def _order_words_by_place_in(segment: ET.Element) -> bool:
    printed = [(place, element) for place, element in enumerate(segment) if element.tag != "sound"]
    turned = [(at, word, then, sign) for (at, word), (then, sign) in pairwise(printed) if word.tag == sign.tag == "direction"
              and word.find("direction-type/words") is not None and sign.find("direction-type/dynamics") is not None
              and _written_place(word) == _written_place(sign) and {"default-x", "relative-x"} & sign.find("direction-type/dynamics").attrib.keys()
              and _left_edge(sign.find("direction-type/dynamics")) < _left_edge(word.find("direction-type/words")) - WORD_APART]
    for at, word, then, sign in turned:
        segment[at], segment[then] = sign, word
    return bool(turned)


def _written_place(direction: ET.Element) -> tuple[str | None, ...]:
    return direction.findtext("staff"), direction.get("placement"), direction.findtext("offset")


def _left_edge(mark: ET.Element) -> float:
    return sum(float(mark.get(name) or 0) for name in ("default-x", "relative-x"))


def _leave_out_names_no_one_gave(root: ET.Element) -> bool:
    given_by_a_program = [name for name in root.iter("part-name") if NAME_FROM_A_PROGRAM.fullmatch(name.text or "")]
    for name in given_by_a_program:
        name.text = None
    return bool(given_by_a_program)


def _number_verses(root: ET.Element) -> bool:
    named = [(syllable, verse[1]) for syllable in root.iter("lyric") if (verse := re.fullmatch(r"\D.*?(\d+)", syllable.get("number", "")))]
    for syllable, verse in named:
        syllable.set("number", verse)
    return bool(named)


def _leave_out_lines_inside_words(root: ET.Element) -> bool:
    inside = [(syllable, line) for syllable in root.iter("lyric") if [part.text for part in syllable.findall("syllabic")][-1:] in (["begin"], ["middle"]) for line in syllable.findall("extend")]
    for syllable, line in inside:
        syllable.remove(line)
    return bool(inside)


def _state_the_side_of_marks_above_the_staff(root: ET.Element) -> bool:
    above = [mark for mark in root.iter("direction") if mark.get("placement") is None
             and any((musicxml_unit(sign.get("default-y")) or 0) + (musicxml_unit(sign.get("relative-y")) or 0) > 0
                     for sign in mark.findall("direction-type/*") if sign.get("default-y"))]
    for mark in above:
        mark.set("placement", "above")
    return bool(above)


def _printed_harmonies_in(segment: ET.Element, analysed: bool) -> bool:
    changed = False
    for harmony in segment.findall("harmony"):
        kind = harmony.find("kind")
        printed = kind.get("text", "").strip() if kind is not None and kind.text == "none" else None
        if harmony.find("numeral") is not None or printed == "" or printed and (analysed or SPECIAL_NUMERAL.match(printed)):
            segment.remove(harmony)
            changed = True
        elif printed and harmony.find("root/root-step") is not None:
            for extra in harmony.findall("root/root-alter") + harmony.findall("bass") + harmony.findall("degree"):
                (harmony.find("root") if extra.tag == "root-alter" else harmony).remove(extra)
            harmony.find("root/root-step").text = printed
            changed = True
    return changed


def _start_orphan_chords_in(segment: ET.Element) -> bool:
    previous = None
    started = False
    for element in segment:
        if element.tag == "backup":
            previous = None
        elif element.tag == "note":
            chord = element.find("chord")
            if chord is not None and (previous is None or previous.find("rest") is not None):
                element.remove(chord)
                started = True
            previous = element
    return started


def _separate_voices_in(segment: ET.Element, rounding: float) -> bool:
    numbers = [int(voice) for voice in (note.findtext("voice", "1") for note in segment.iter("note")) if voice.isdigit()]
    next_voice = max(numbers, default=1) + 1
    ends: dict[str, float] = {}
    renamed: dict[str, str] = {}
    time = onset = 0.0
    for element in segment:
        if element.tag == "backup":
            time -= float(element.findtext("duration") or 0)
            renamed = {}
        elif element.tag == "forward":
            time += float(element.findtext("duration") or 0)
        elif element.tag == "note":
            chord = element.find("chord") is not None
            onset = onset if chord else time
            duration = 0.0 if element.find("grace") is not None else float(element.findtext("duration") or 0)
            voice = element.findtext("voice", "1")
            if voice not in renamed and duration and onset < ends.get(voice, 0.0) - rounding and not chord:
                renamed[voice] = str(next_voice)
                next_voice += 1
            target = renamed.get(voice, voice)
            if target != voice:
                (element.find("voice") if element.find("voice") is not None else ET.SubElement(element, "voice")).text = target
            ends[target] = max(ends.get(target, 0.0), onset + duration)
            time = time if chord else onset + duration
    return next_voice > max(numbers, default=1) + 1


def _step_back_where_the_voice_changes_in(segment: ET.Element) -> bool:
    voice, changed = None, False
    for element in list(segment):
        if element.tag == "backup":
            voice = None
        elif element.tag == "note" and element.find("chord") is None:
            own = element.findtext("voice", "1")
            if voice not in (None, own):
                step = ET.Element("backup")
                ET.SubElement(step, "duration").text = "0"
                segment.insert(list(segment).index(element), step)
                changed = True
            voice = own
    return changed


def _readable_names(score: bytes) -> dict[str, str]:
    text = musicxml_text(score)
    names = {}
    for part in re.finditer(r"""<score-part\b[^>]*\bid=["']([^"']+)["'](.*?)</score-part>""", text, flags=re.S):
        label = re.search(r"<part-name\b[^>]*>\s*([a-z]+)(\d*)\s*</part-name>", part.group(2))
        instrument = re.search(r"<instrument-name>([^<]+)</instrument-name>", part.group(2))
        if not label or not instrument:
            continue
        name = re.sub(r"^([A-G][♭♯b#]?) (.+)$", r"\2 in \1", instrument.group(1).strip())
        if label.group(2):
            number = ROMAN.get(int(label.group(2)), label.group(2))
            name = name.replace(" in ", f" {number} in ", 1) if " in " in name else f"{name} {number}"
        names[part.group(1)] = name
    return names


_MEASURE = re.compile(r"(<measure\b.*?</measure>)", flags=re.S)
OWN_DASHES = re.compile(r"-\s*-")
GROWING = re.compile(r"\b(cresc|decresc|dim)", re.I)
_LOUDNESS = re.compile(r"(?:\s|<[^>]*>)*(?:p{1,6}|f{1,6}|mp|mf)\b")


def _attribute(tag: str, name: str) -> str | None:
    found = re.search(rf'\s{name}="([^"]*)"', tag)
    return found.group(1) if found else None


def _side(tag: str) -> tuple[str | None, str]:
    return _attribute(tag, "staff"), _attribute(tag, "place") or "below"


def _span(bar: int, tag: str) -> tuple[tuple[int, float], tuple[int, float]] | None:
    begin, finish = _attribute(tag, "tstamp"), re.fullmatch(r"(\d+)m\+([\d.]+)", _attribute(tag, "tstamp2") or "")
    return ((bar, float(begin)), (bar + int(finish.group(1)), float(finish.group(2)))) if begin and finish else None


def _ending_at(bar: int, tag: str, finish: tuple[int, float]) -> str:
    return re.sub(r'\btstamp2="[^"]*"', f'tstamp2="{finish[0] - bar}m+{max(finish[1], 0):g}"', tag)


def _dashes_to_words(mei: str) -> str:
    def moment(tag: str) -> tuple[str | None, str | None]:
        return _attribute(tag, "staff"), _attribute(tag, "tstamp")

    def attach(measure: re.Match) -> str:
        text = measure.group(0)
        lines = re.findall(r'<bracketSpan\b(?=[^>]*\blform="dashed")(?=[^>]*\blstartsym="none")(?=[^>]*\btstamp2=")[^>]*/>', text)
        words = [(opening, plain) for opening, _, inside in re.findall(r"(<(dir|dynam|tempo)\b[^>]*>)(.*?)</\2>", text, flags=re.S)
                 if (plain := re.sub(r"<[^>]*>", "", inside).strip())
                 and (GROWING.search(plain) or not (_LOUDNESS.match(plain) or OWN_DASHES.search(plain)))]
        for line in lines:
            beside = [(opening, plain) for opening, plain in words if moment(opening) == moment(line)]
            if len(beside) != 1 or [moment(other) for other in lines].count(moment(line)) != 1:
                continue
            opening, plain = beside[0]
            if GROWING.search(plain) and "extender=" not in opening:
                text = text.replace(line, "", 1).replace(opening, f'{opening[:-1]} extender="true" tstamp2="{_attribute(line, "tstamp2")}">', 1)
        return text

    return _MEASURE.sub(attach, mei)


def _barlines(pieces: list[str], own_metres: dict[str, OwnMetres], staff: str | None) -> list[float]:
    beats, barlines = 0, []
    for between, bar in zip(pieces[::2], pieces[1::2]):
        counts = re.findall(r'<(?:scoreDef|staffDef|meterSig)\b[^>]*?\b(?:meter\.)?count="([^"]+)"', between)
        beats = sum(map(int, re.findall(r"\d+", counts[-1]))) if counts else beats
        own = own_metres.get(_attribute(bar, "xml:id"))
        barlines.append((own.beats_of(staff) if own else beats) + 1.0)
    return barlines


def _end_marks_at_dynamics(mei: str, own_metres: dict[str, OwnMetres]) -> str:
    pieces = _MEASURE.split(mei)
    dynamics: dict[tuple[str | None, str], list[tuple[tuple[int, float], bool]]] = {}
    for bar, measure in enumerate(pieces[1::2]):
        for tag, text in re.findall(r"(<dynam\b[^>]*\btstamp=[^>]*>)(.*?)</dynam>", measure, flags=re.S):
            dynamics.setdefault(_side(tag), []).append(((bar, float(_attribute(tag, "tstamp"))), bool(_LOUDNESS.match(text))))

    barlines = {staff: _barlines(pieces, own_metres, staff) for staff, _ in dynamics}

    def shorten(bar: int, tag: str) -> str:
        span = _span(bar, tag)
        if not span:
            return tag
        begin, finish = span
        inside = [at for at, loudness in dynamics.get(_side(tag), [])
                  if begin < at < finish and (loudness or at[0] == finish[0] == bar)]
        if not inside:
            return tag
        stop, beat = min(inside)
        before = barlines[_side(tag)[0]][stop - 1]
        return _ending_at(bar, tag, (stop - 1, before) if beat == 1 and stop > bar and before > 1 else (stop, beat))

    for bar, measure in enumerate(pieces[1::2]):
        pieces[2 * bar + 1] = re.sub(r'<hairpin\b[^>]*/>|<(?:dir|dynam)\b[^>]*\bextender="true"[^>]*>', lambda mark: shorten(bar, mark.group(0)), measure)
    return "".join(pieces)


def _join_words_to_dynamics(measure: re.Match) -> str:
    text = measure.group(0)
    for dynam in re.finditer(r'<dynam\b(?=[^>]*\bplace="below")(?=[^>]*\bstaff="(\d+)")(?=[^>]*\btstamp="([\d.]+)")[^>]*>([^<]+)</dynam>', text):
        staff, beat = dynam.group(1), float(dynam.group(2))
        for word in re.finditer(r'<dir\b(?=[^>]*\bplace="below")[^>]*>\s*(?:<rend\b[^>]*>)?\s*([a-zà-ÿ][a-zà-ÿ. ]*)(?:</rend>)?\s*</dir>', text):
            at = re.search(r'\btstamp="([\d.]+)"', word.group(0))
            if f'staff="{staff}"' in word.group(0) and at and beat <= float(at.group(1)) <= beat + 1:
                both = [dynam.group(3), word.group(1).strip()]
                one_word_before = float(at.group(1)) == beat and word.start() < dynam.start() and " " not in both[1]
                if one_word_before and not GROWING.search(both[1]):
                    both.reverse()
                line = "".join(re.findall(r'\s(?:extender|tstamp2|lform)="[^"]*"', word.group(0))) if "tstamp2=" not in dynam.group(0) else ""
                joined = dynam.group(0).replace(f">{dynam.group(3)}</dynam>", f">{' '.join(both)}</dynam>").replace("<dynam", f"<dynam{line}", 1)
                return text.replace(word.group(0), "", 1).replace(dynam.group(0), joined, 1)
    return text


def _join_the_words_of_two_voices(mei: str) -> str:
    if "<syl" not in mei:
        return mei
    moments = {event.id: (measure.number, event.onset) for measure in ScoreIndex(mei).measures for event in measure.events}
    verses: dict[tuple[str | None, str | None], list[tuple[tuple[int, Fraction], str | None, ET.Element]]] = {}
    broken, repeated, printed = set(), set(), set()
    for staff in ET.fromstring(mei).iter(f"{MEI}staff"):
        for layer in staff.iter(f"{MEI}layer"):
            for sung in [*layer.iter(f"{MEI}note"), *layer.iter(f"{MEI}chord")]:
                moment = next((moments[note.get(XML_ID)] for note in sung.iter(f"{MEI}note") if note.get(XML_ID) in moments), None)
                for verse in sung.findall(f"{MEI}verse") if moment else []:
                    place, syllables = (staff.get("n"), verse.get("n")), list(verse.iter(f"{MEI}syl"))
                    if (words := (place, moment, "".join(verse.itertext()).strip())) in printed:
                        repeated |= {syllable.get(XML_ID) for syllable in syllables}
                        continue
                    printed.add(words)
                    verses.setdefault(place, []).extend((moment, layer.get("n"), syllable) for syllable in syllables)
    for syllables in verses.values():
        voices: dict[tuple[int, Fraction], set[str | None]] = {}
        for moment, layer, _ in syllables:
            voices.setdefault(moment, set()).add(layer)
        following = dict(pairwise(sorted(voices)))
        broken |= {syllable.get(XML_ID) for moment, layer, syllable in syllables if syllable.get("con") == "d"
                   and voices[moment] == {layer} and layer not in voices.get(following.get(moment), {layer})}
    return re.sub(r'<syl\b[^>]*\bxml:id="([^"]+)"[^>]*(?<!/)>.*?(?=</syl>)',
                  lambda syllable: "<syl>" if syllable[1] in repeated else re.sub(r'\s(?:con|wordpos)="[^"]*"', "", syllable[0]) + "-" if syllable[1] in broken else syllable[0], mei, flags=re.S)


def _keep_a_row_for_word_lines(mei: str) -> str:
    if 'con="u"' not in mei and 'con="d"' not in mei:
        return mei
    rows, lines, rested = {}, {}, set()
    for staff in ET.fromstring(mei).iter(f"{MEI}staff"):
        for layer in staff.iter(f"{MEI}layer"):
            voice = staff.get("n"), layer.get("n")
            without_a_row = {note for group in (*layer.iter(f"{MEI}chord"), *layer.iter(f"{MEI}graceGrp")) for note in group.iter() if note is not group}
            for element in layer.iter():
                if element.tag in (f"{MEI}rest", f"{MEI}mRest"):
                    rested.add(voice)
                elif element.tag in (f"{MEI}chord", f"{MEI}note") and element not in without_a_row and not element.get("grace"):
                    sung = {verse.get("n"): verse.findall(f"{MEI}syl") for verse in element.iter(f"{MEI}verse")}
                    worded = {verse for verse, syllables in sung.items() if any((syllable.text or "").strip() for syllable in syllables)}
                    held = lines.setdefault(voice, set())
                    missing = held - sung.keys()
                    ending = "<syl>\u00a0</syl>" if voice in rested and worded else ""
                    rows[element.get(XML_ID)] = "".join(f'<verse n="{verse}">{ending}</verse>' for verse in sorted(missing))
                    held -= worded | (missing if ending else set())
                    held |= {verse for verse in worded if sung[verse][-1].get("con") in ("d", "u")}
                    rested.discard(voice)
    return re.sub(r'(<(note|chord)\b[^>]*?\bxml:id="([^"]+)"[^>]*?)(\s*/)?>',
                  lambda sung: f"{sung[1]}>{rows[sung[3]]}" + f"</{sung[2]}>" * bool(sung[4]) if rows.get(sung[3]) else sung[0], mei)


def _merge_simultaneous_dynamics(measure: re.Match) -> str:
    text = measure.group(0)
    groups: dict[tuple[str, str, str], list[re.Match]] = {}
    for dynam in re.finditer(r"<dynam\b[^>]*>.*?</dynam>", text, flags=re.S):
        tag = dynam.group(0)[: dynam.group(0).index(">")]
        key = tuple((re.search(rf'\b{name}="([^"]*)"', tag) or [None, ""])[1] for name in ("staff", "tstamp", "place"))
        groups.setdefault(key, []).append(dynam)
    for marks in groups.values():
        if len(marks) < 2:
            continue
        marks.sort(key=lambda mark: 'val="' not in mark.group(0)[: mark.group(0).index(">")])
        first = marks[0].group(0)
        inside = [re.sub(r"^<dynam\b[^>]*>|</dynam>$", "", mark.group(0)).strip() for mark in marks]
        inner = " ".join({re.sub(r'\s*xml:id="[^"]*"', "", text): text for text in inside}.values())
        text = text.replace(first, first[: first.index(">") + 1] + inner + "</dynam>", 1)
        for mark in marks[1:]:
            text = text.replace(mark.group(0), "", 1)
    return text


def _unalign_words_at_one_moment(measure: re.Match) -> str:
    held: set[tuple[str | None, ...]] = set()

    def on_its_own_height(words: re.Match) -> str:
        place = tuple(_attribute(words.group(0), name) for name in ("staff", "tstamp", "place", "vgrp"))
        if place[-1] and place in held:
            return re.sub(r'\s*\bvgrp="[^"]*"', "", words.group(0))
        held.add(place)
        return words.group(0)

    return re.sub(r"<(?:dir|tempo)\b[^>]*(?<!/)>", on_its_own_height, measure.group(0))


@dataclass
class Hairpin:
    begin: tuple[int, float]
    finish: tuple[int, float]
    bar: int
    tag: str
    doubled: bool = False

    @property
    def redrawn(self) -> str:
        begins = re.sub(r'\btstamp="[^"]*"', f'tstamp="{self.begin[1]:g}"', self.tag)
        return "" if self.doubled else _ending_at(self.begin[0], begins, self.finish)


def _separate_hairpins(mei: str, own_metres: dict[str, OwnMetres]) -> str:
    pieces = _MEASURE.split(mei)
    sides: dict[tuple[str | None, str], list[Hairpin]] = {}
    for bar, measure in enumerate(pieces[1::2]):
        for tag in re.findall(r"<hairpin\b[^>]*/>", measure):
            if span := _span(bar, tag):
                sides.setdefault(_side(tag), []).append(Hairpin(*span, bar, tag))
    for (staff, _), hairpins in sides.items():
        _spread_hairpins(hairpins, _barlines(pieces, own_metres, staff))
        for hairpin in hairpins:
            written, drawn = 2 * hairpin.bar + 1, 2 * hairpin.begin[0] + 1
            if written == drawn:
                pieces[written] = pieces[written].replace(hairpin.tag, hairpin.redrawn, 1)
            else:
                pieces[written] = pieces[written].replace(hairpin.tag, "", 1)
                pieces[drawn] = pieces[drawn].replace("</measure>", hairpin.redrawn + "</measure>")
    return "".join(pieces)


def _spread_hairpins(hairpins: list[Hairpin], barlines: list[float]) -> None:
    hairpins.sort(key=lambda hairpin: (hairpin.begin, hairpin.finish, _attribute(hairpin.tag, "form") != "cres"))
    for first, second in zip(hairpins, hairpins[1:]):
        if first.begin == second.begin:
            if _attribute(first.tag, "form") == _attribute(second.tag, "form"):
                first.doubled = True
            else:
                second.begin = first.finish = _middle(first, barlines) if first.finish == second.finish else first.finish
    drawn = sorted((hairpin for hairpin in hairpins if not hairpin.doubled), key=lambda hairpin: (hairpin.begin, hairpin.finish))
    for first, second in zip(drawn, drawn[1:]):
        first.finish = min(first.finish, second.begin)


def _middle(hairpin: Hairpin, barlines: list[float]) -> tuple[int, float]:
    (bar, beat), (last_bar, last_beat) = hairpin.begin, hairpin.finish
    if last_bar == bar + 1 and last_beat == 1:
        last_bar, last_beat = bar, max(barlines[bar], beat)
    return (bar, (beat + last_beat) / 2) if bar == last_bar else ((bar + last_bar + 1) // 2, 1.0)


def _drop_copied_chords(mei: str) -> str:
    if not re.search(r'<chord\b[^>]*\sstaff="', mei):
        return mei
    root = ET.fromstring(mei)
    events = {event.id: event for measure in ScoreIndex(mei).measures for event in measure.events}
    chords = {chord.get(XML_ID): (chord, [events[note.get(XML_ID)] for note in chord.iter(f"{MEI}note") if note.get(XML_ID) in events]) for chord in root.iter(f"{MEI}chord")}
    chords = {id: (chord, notes) for id, (chord, notes) in chords.items() if notes}
    first_note = events | {id: notes[0] for id, (_, notes) in chords.items()}
    beamed = {element.get(XML_ID) for beam in root.iter(f"{MEI}beam") for element in beam.iter(f"{MEI}chord")}
    spans = [(first_note[first], first_note[last]) for first, last in re.findall(r'<beamSpan\b[^>]*startid="#([^"]+)"[^>]*endid="#([^"]+)"', mei)
             if first in first_note and last in first_note]

    def span_over(note: Event) -> tuple[Event, Event] | None:
        return next(((first, last) for first, last in spans if (first.staff, first.layer) == (note.staff, note.layer)
                     and (first.measure, first.onset) <= (note.measure, note.onset) <= (last.measure, last.onset)), None)

    def sound(notes: list[Event], staff: int) -> tuple:
        return notes[0].measure, staff, notes[0].onset, notes[0].duration, frozenset(note.pitch for note in notes)

    bare = {f"{MEI}{tag}" for tag in ("chord", "note", "accid")}
    unbeamed = {sound(notes, notes[0].staff): (chord, notes) for id, (chord, notes) in chords.items()
                if chord.get("stem.visible") == "false" and {part.tag for part in chord.iter()} <= bare and not chord.get("staff") and id not in beamed and not span_over(notes[0])}

    def signs(chord: ET.Element) -> dict[str, str]:
        return {events[note.get(XML_ID)].pitch: sign.get("accid") for note in chord.iter(f"{MEI}note") if note.get(XML_ID) in events
                for sign in (note, *note.iter(f"{MEI}accid")) if sign.get("accid")}

    silent: set[str] = set()
    moved: dict[str, str] = {}
    signed: dict[str, str] = {}
    for id, (chord, notes) in chords.items():
        span = span_over(notes[0])
        copy, copied = unbeamed.get(sound(notes, int(chord.get("staff") or 0)), (None, []))
        if copy is None or id not in beamed and not span:
            continue
        silent.add(copy.get(XML_ID))
        if span:
            silent |= {rest.id for rest in events.values() if not rest.pitch and span[0].onset <= rest.onset < notes[0].onset
                       and (rest.measure, rest.staff, rest.layer) == (copied[0].measure, copied[0].staff, copied[0].layer)}
        ids = {note.pitch: note.id for note in notes}
        moved |= {copy.get(XML_ID): id} | {note.id: ids[note.pitch] for note in copied}
        signed |= {ids[pitch]: sign for pitch, sign in signs(copy).items() if pitch not in signs(chord)}
    if not silent:
        return mei
    mei = re.sub(r'(<(chord|rest)\b(?=[^>]*xml:id="([^"]+)")[^>]*?)(?:/>|>.*?</\2>)',
                 lambda match: _space(match.group(1)) if match.group(3) in silent else match.group(0), mei, flags=re.S)
    mei = re.sub(r'<note\b(?=[^>]*xml:id="([^"]+)")', lambda note: f'<note accid="{signed[note.group(1)]}"' if note.group(1) in signed else note.group(0), mei)
    return re.sub(r'(?<=[" ]#)[^" ]+', lambda end: moved.get(end.group(0), end.group(0)), mei)


def _draw_each_mark_once(measure: re.Match) -> str:
    drawn: set[tuple[str, ...]] = set()

    def once(mark: re.Match) -> str:
        ends = re.findall(r'(?:startid|endid)="([^"]+)"', mark[0])
        words = re.sub(r"\s+", " ", re.sub(r'\s+(?:xml:id|vgrp)="[^"]*"', "", mark[0]))
        key = (mark[1], *ends) if mark[1] else (words,)
        if key in drawn or mark[1] and len(ends) == 2 and ends[0] == ends[1]:
            return ""
        drawn.add(key)
        return mark[0]

    return re.sub(r"<(tie|slur)\b[^>]*/>|<(harm|dir|tempo)\b[^>]*(?<!/)>.*?</\2>", once, measure[0], flags=re.S)


def _spread_ties(mei: str) -> str:
    index = ScoreIndex(mei)
    events = {e.id: e for m in index.measures for e in m.events if e.pitch}
    drawn_on = {
        id: int(match.group(2))
        for match in re.finditer(r'<(chord|note)\b[^>]*\bstaff="(\d+)"(?:[^>]*/>|.*?</\1>)', mei, flags=re.S)
        for id in re.findall(r'xml:id="([^"]+)"', match.group(0))
    }
    sounding: dict[tuple[int, int], list[Event]] = {}
    for event in events.values():
        sounding.setdefault((event.measure, drawn_on.get(event.id, event.staff)), []).append(event)
    groups: dict[tuple, list[tuple[int, int, str]]] = {}
    below_a_voice = []
    for tie, first in re.findall(r'<tie\b(?![^>]*curvedir)(?=[^>]*endid)[^>]*xml:id="([^"]+)"[^>]*startid="#([^"]+)"', mei):
        if first in events:
            note = events[first]
            staff = drawn_on.get(first, note.staff)
            if _is_below_a_voice(note, sounding[note.measure, staff]):
                below_a_voice.append(tie)
            groups.setdefault((note.measure, staff, note.onset), []).append((midi(note.pitch), -note.layer, tie))
    sides = {}
    for ties in groups.values():
        if len(ties) < 2:
            continue
        ties.sort(key=lambda tie: tie[:2])
        sides |= {ties[0][-1]: "below", ties[-1][-1]: "above"}
    for tie, side in (sides | dict.fromkeys(below_a_voice, "below")).items():
        mei = mei.replace(f'<tie xml:id="{tie}"', f'<tie xml:id="{tie}" curvedir="{side}"', 1)
    return mei


def _is_below_a_voice(note: Event, on_staff: list[Event]) -> bool:
    top = max((midi(e.pitch), -e.layer) for e in on_staff if e.layer == note.layer and e.onset == note.onset)
    others = [(midi(e.pitch), -e.layer) for e in on_staff if e.layer != note.layer and e.onset <= note.onset + note.duration and note.onset < e.onset + e.duration]
    return bool(others) and min(others) > top


def _slurs_and_beams_to_chords(mei: str) -> str:
    chord_of = {
        note: chord.group(1)
        for chord in re.finditer(r'<chord\b[^>]*xml:id="([^"]+)"[^>]*>(.*?)</chord>', mei, flags=re.S)
        for note in re.findall(r'<note\b[^>]*xml:id="([^"]+)"', chord.group(2))
    }

    def retarget(tag: re.Match) -> str:
        return re.sub(r'(?<=[" ]#)[^" ]+', lambda name: chord_of.get(name[0], name[0]), tag.group(0))

    return re.sub(r"<(?:slur|beamSpan)\b[^>]*/>", retarget, mei)


_INNERMOST_BEAM = re.compile(r"<beam\b[^>]*(?<!/)>((?:(?!<beam\b|</beam>).)*)</beam>", flags=re.S)


def noteless_beams(mei: str) -> list[str]:
    return [beam.group(0) for beam in _INNERMOST_BEAM.finditer(mei) if not _holds_notes(beam)]


def _unbeam_noteless(mei: str) -> str:
    while noteless_beams(mei):
        mei = _INNERMOST_BEAM.sub(lambda beam: beam.group(0) if _holds_notes(beam) else beam.group(1), mei)
    return mei


def _holds_notes(beam: re.Match) -> bool:
    return bool(re.search(r"<(?:note|chord)\b", beam.group(1)))


def _space(start_tag: str) -> str:
    length = " ".join(re.findall(r'\b(?:dur|dots)="[^"]+"', start_tag))
    return f"<space {length} />"


def incoming_ties(toolkit: verovio.toolkit, index: ScoreIndex, first: int, *, include_pickup: bool = True) -> dict[str, str]:
    start = index.select(first, include_pickup=include_pickup)[0].index
    earlier = {e.id for m in index.measures if m.last_index < start for e in m.events}
    return {
        tie: last for tie, note, last in re.findall(r'<tie\b[^>]*xml:id="([^"]+)"[^>]*startid="#([^"]+)"[^>]*endid="#([^"]+)"', toolkit.getMEI()) if note in earlier and last not in earlier
    }


def select_passage(toolkit: verovio.toolkit, index: ScoreIndex, measures: tuple[int, int], *, include_pickup: bool = True) -> dict[str, str]:
    ties = incoming_ties(toolkit, index, measures[0], include_pickup=include_pickup)
    mei = toolkit.getMEI()
    if (shown := show_signs_of_notes_tied_in(mei, ties)) != mei:
        toolkit.loadData(shown)
    toolkit.select({"measureRange": index.measure_range(*measures, include_pickup=include_pickup)})
    toolkit.redoLayout()
    return ties


SPACE = 180


def page_in_columns(toolkit: verovio.toolkit, page: int, index: ScoreIndex, ties: dict[str, str]) -> str:
    return shorten_ties(stacked_voices.into_columns(toolkit, page, index), ties)


def shorten_ties(svg: str, ties: dict[str, str]) -> str:

    def shorten(match: re.Match) -> str:
        if match.group(1) not in ties:
            return match.group(0)
        xs = [float(x) for x in re.findall(r"([-\d.]+),[-\d.]+", match.group(2))]
        left, right = min(xs), max(xs)
        start = max(left + SPACE * 3 / 4, right - 2 * SPACE)
        if right - left <= 0 or start >= right:
            return match.group(0)
        scale = (right - start) / (right - left)
        end = right
        if sign := re.search(rf'<g id="{ties[match.group(1)]}" class="note">(?:(?!class="note">).)*?class="accid">\s*(?:<g id="bbox-[^>]*>(?:(?!</g>).)*</g>)?\s*<use [^>]*translate\(([-\d.]+)', svg, re.S):
            end, scale = min(right, float(sign.group(1)) - SPACE / 6), min(scale, 1.2 * SPACE / (right - left))
        path = re.sub(r"([-\d.]+),([-\d.]+)", lambda p: f"{end + (float(p.group(1)) - right) * scale:.0f},{p.group(2)}", match.group(2))
        return match.group(0).replace(match.group(2), path)

    return re.sub(r'<g class="tie id-([^" ]+) spanning">(?:\s*<g id="bbox-[^"]*"[^>]*>(?:(?!</g>).)*</g>)?\s*<path d="([^"]+)"', shorten, svg, flags=re.S)


def check_range(measures: tuple[int, int] | None) -> None:
    if measures and measures[0] > measures[1]:
        raise PositionError(f"Measures {measures[0]}-{measures[1]} run backwards; give the first bar first, e.g. {measures[1]}-{measures[0]}")


def engrave(score: bytes, measures: tuple[int, int] | None = None, *, include_pickup: bool = True) -> Engraving:
    check_range(measures)
    if not measures:
        toolkit = load_toolkit(score)
    else:
        toolkit = load_toolkit(score, {"adjustPageHeight": True, "pageHeight": 60000})
        index = ScoreIndex(toolkit.getMEI())
        ties = select_passage(toolkit, index, measures, include_pickup=include_pickup)
        return Engraving([shorten_ties(toolkit.renderToSVG(page), ties) for page in range(1, toolkit.getPageCount() + 1)])
    return Engraving([toolkit.renderToSVG(page) for page in range(1, toolkit.getPageCount() + 1)])


def engrave_pages(score: bytes, measures: tuple[int, int]) -> Engraving:
    toolkit = load_toolkit(score)
    index = ScoreIndex(toolkit.getMEI())
    ties = select_passage(toolkit, index, measures)
    return Engraving([shorten_ties(toolkit.renderToSVG(page), ties) for page in range(1, toolkit.getPageCount() + 1)])
