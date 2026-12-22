from __future__ import annotations

import contextvars
import copy
import difflib
import inspect
import io
import json
import logging
import math
import os
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import combinations
from pathlib import Path
from typing import NamedTuple

import pikepdf
from music21 import instrument

from engine import printed_numbers, text, tint, verovio_workers
from engine.errors import UserError
from engine.lengths import one_division
from engine.line_signs import positions_under_a_sign_of_one_line
from engine.missing_staves import positions_before_left_out_lines, positions_without_a_staff, printed_staves, read_staves, staves_in_pictures
from engine.overlay import S, Box, PageLayout
from engine.render import NUMBERED_AS_PRINTED, Engraving, ScoreError, load_toolkit, read_by_homr, score_index, xml_text
from engine.score import CARRIED_TIME, GUESSED_TIME, NOTE_TYPE_LENGTH, TOLERANCE, ScoreIndex, bar_length, musicxml_meter
from engine.triplets import infer_triplets
from engine.tuplet_rests import infer_tuplet_rests

log = logging.getLogger(__name__)

AUDIVERIS = "/opt/audiveris/bin/Audiveris"
TIMEOUT = 480
SECOND_PASS_SECONDS = 400
READ_PAGES = 8
MUSIC_LOOKAHEAD = 20
STAFF_CHECK_WIDTHS = (1000, 1500)
STAFF_CHECK_SECONDS = 60
READER_DPI = 300
MOST_DRAWN_PIXELS = 19_900_000
A4_DRAWN_PIXELS = 8_700_000
READABLE_INTERLINE = 20
SHARP_SCAN_INTERLINE = 11
SMALLEST_READABLE_INTERLINE = 3.5
USUAL_INTERLINE_OF_PAGE_WIDTH = 0.008
NOTHING_READ = "No music could be read from this PDF"
NO_STAVES_FOUND = "No printed music was found on the first {} pages of this PDF, so none of it was read"
NEXT_STEP = (
    ". What may work instead: a PDF exported from notation software reads best; a scan "
    "should be straight, sharp and about 300 dpi; a long PDF can be sent a few pages at a time; a MusicXML file "
    "(.mxl or .musicxml) needs no reading at all."
)
PAINT_OPERATORS = {"S", "s", "f", "F", "f*", "B", "B*", "b", "b*"}
SMALL_PICTURE_SHARE = 0.02
STAFF_POINTS = 50
SAME_SHARPNESS = 1.1
MOST_DRAWING_STEPS = 200_000
CHECK = "This is what I read from your PDF; check it against your copy before I analyse it."
SCAN_WARNING = "Scanned pages often have reading mistakes, so the analysis may be wrong where the reading is."
SLURS_LEFT_OUT = "Slurs are not read, because they are often misread from PDFs."
MAY_BE_MISREAD = ("may be misread: the reader was not sure of the notes or their lengths there. Bars without shading can be wrong too: "
                  "in our tests on old scans, about 1 in 5 of them had a mistake.")
STAFF_NOT_READ = "{bars} {verb} missing a staff that is printed in your copy, so that music is left out (shaded)."
LINE_NOT_READ = "A whole line of music printed {place} in your copy was not read, so that music is left out."
LINES_NOT_READ = "{lines} whole lines of music printed {place} in your copy were not read, so that music is left out."
SIGN_OF_ONE_LINE = ("{bars} (shaded) may have wrong notes: the clef or the key signature (the sharps or flats at the start of the line) that I read there "
                    "is not the one I read on the lines before and after.")
METRE_GUESSED = ("A time signature (the two numbers that say how many beats are in a bar) could not be read, so I worked it out from "
                 "the length of the bars. Please compare it with your score: if it is wrong, the beat numbers in the analysis are wrong too.")
NO_METRE = ("No time signature (the two numbers that say how many beats are in a bar) was found, and the bars have different lengths, so I "
            "kept the notes as printed, without one. If your copy has a time signature, tell me: the beat numbers in the analysis depend on it.")
SHOWN = 4
DEFAULT_PART_NAMES = {"Voice", "NoName"}
INSTRUMENT_NAMES = sorted({kind().instrumentName for _, kind in inspect.getmembers(instrument, inspect.isclass)
                           if issubclass(kind, instrument.Instrument) and kind().instrumentName} - DEFAULT_PART_NAMES)
SAME_BAR_WIDTH = 0.02
PICKUP_SPREAD = 1 / 3
ASSUMED_PICKUP, GUESSED_METRE = "assumed-pickup", "guessed-metre"
DOUBTFUL, UNREAD_STAFF = "doubtful", "unread-staff"
UNREAD_LINE_AFTER, UNREAD_LINE_BEFORE = "unread-line-after", "unread-line-before"
DOUBLE_BARS = {"light-light", "light-heavy", "heavy-light", "heavy-heavy"}
_SWITCH = "org.audiveris.omr.sheet.ProcessingSwitches."
_BASE = ["-option", _SWITCH + "indentations=false",
         "-option", "org.audiveris.omr.sig.inter.RestInter.minInterChordDx=0.0",
         "-option", "org.audiveris.omr.sig.inter.AbstractTimeInter.optionalTimes=6/4, 7/8, 8/8",
         "-option", _SWITCH + "tremolos=true", "-option", _SWITCH + "fingerings=true",
         "-option", "org.audiveris.omr.sig.relation.ChordGraceRelation.xGapMax=4.0"]
_SMALL = ["-option", _SWITCH + "smallHeads=true", "-option", _SWITCH + "smallBeams=true"]
SETTINGS = [_BASE, _BASE + _SMALL + ["-option", _SWITCH + "implicitTuplets=true"]]
THIN_BEAM_SETTINGS = [setting + ["-option", "org.audiveris.omr.sheet.ScaleBuilder.beamMinFraction=0.2"]
                      for setting in SETTINGS]
_LELAND = ["-option", "org.audiveris.omr.ui.symbol.MusicFont.defaultMusicFamily=Leland"]
READER = "5.11.0-sma.9-best2-tuplet-rests-eight-leland-ocr-r9-page-size-marks-thin-beams-fingering"
MIN_NOTES = 0.95
RETRY_ABOVE = 3

class ReadError(UserError):
    def __init__(self, message: str, passes: list[dict] | None = None, *, lasting: bool = False):
        super().__init__(message)
        self.passes = passes or []
        self.lasting = lasting


class ScanTooSmall(ReadError):
    pass


@dataclass
class PdfReading:
    musicxml: bytes
    pages: int
    scan: bool
    skipped: list[int] = field(default_factory=list)
    passes: list[dict] = field(default_factory=list)
    low_resolution: bool = False

PICTURE_TOO_SMALL = ("This picture is too small to read: it is only {} wide, so its staff lines are too close together to tell the "
                     "notes apart. The original photo or file, not a small preview of it, should let the notes be read")
SCAN_TOO_SMALL = ("This scan is too small to read: its staff lines are only about {} apart, and a sharp scan "
                  "has at least {}. Scanning the pages again at a higher resolution should let them be read")
LOW_RESOLUTION_WARNING = ("This scan is too small to read well, so expect many mistakes, including in bars that are "
                          "not shaded. A sharper scan will read much better.")


def notice(score: bytes, scan: bool, skipped: list[int], spots=None, low_resolution: bool = False,
           opening: str = CHECK) -> str:
    text = opening + (" " + SCAN_WARNING if scan else "") + (" " + LOW_RESOLUTION_WARNING if low_resolution else "")
    if skipped:
        pages = ", ".join(str(page) for page in skipped)
        text += f" Page{'s' if len(skipped) > 1 else ''} {pages} could not be read, so that music is missing."
    if unread := bars_without_a_staff(score):
        index = score_index(score)
        text += " " + STAFF_NOT_READ.format(bars=_numbers([index.measure(bar).printed for bar in unread]),
                                            verb="is" if len(unread) == 1 else "are")
    for place, lines in places_of_unread_lines(score):
        text += " " + (LINE_NOT_READ if lines == 1 else LINES_NOT_READ).format(place=place, lines=lines)
    if misread := bars_under_a_sign_of_one_line(score):
        index = score_index(score)
        text += " " + SIGN_OF_ONE_LINE.format(bars=_numbers([index.measure(bar).printed for bar in misread]))
    uneven, guessed = spots or problem_spots(score)
    by_homr = read_by_homr(xml_text(score))
    if guessed:
        text += f" {METRE_GUESSED}" if by_homr else " No time signature was read, so bars were checked against the most common bar length."
    elif by_homr and ET.fromstring(score).find("part/measure/attributes/time") is None:
        text += f" {NO_METRE}"
    if uneven:
        who = f"The shaded bars ({_numbers(uneven)[5:]})" if len(uneven) > SHOWN else f"{_numbers(uneven)} (shaded)"
        if by_homr:
            text += f" {who} {MAY_BE_MISREAD}"
        else:
            text += f" {who} {'looks' if len(uneven) == 1 else 'look'} misread: the beats don't add up, or notes that should line up don't."
    return text + " " + SLURS_LEFT_OUT


def _numbers(bars: list[int]) -> str:
    shown = [str(bar) for bar in bars[:SHOWN]]
    if len(bars) == 1:
        return f"Bar {shown[0]}"
    if len(bars) <= SHOWN:
        return f"Bars {', '.join(shown[:-1])} and {shown[-1]}"
    return f"Bars {', '.join(shown)} and {len(bars) - SHOWN} more"


def problem_spots(score: bytes) -> tuple[list[int], bool]:
    if read_by_homr(xml_text(score)):
        return marked_doubtful(score), has_fact(ET.fromstring(score), GUESSED_METRE)
    return _problem_spots(score, timing=True)


def mark_doubtful(bar: ET.Element, place: str) -> None:
    ET.SubElement(bar, "bookmark", id=f"{DOUBTFUL}-{place}")


def is_doubt_mark(element: ET.Element) -> bool:
    return element.tag == "bookmark" and element.get("id", "").startswith(DOUBTFUL)


def marked_doubtful(score: bytes) -> list[int]:
    return _marked(score, is_doubt_mark)


def bars_without_a_staff(score: bytes) -> list[int]:
    return _marked(score, _is_bookmark(UNREAD_STAFF))


def places_of_unread_lines(score: bytes) -> list[tuple[str, int]]:
    index, root = score_index(score), ET.fromstring(score)
    return [(f"{word} bar {index.measure(bar).printed}", lines) for word, mark in (("before", UNREAD_LINE_BEFORE), ("after", UNREAD_LINE_AFTER))
            for position, bar_of_parts in enumerate(zip(*(part.iter("measure") for part in root.iter("part"))), start=1)
            if (lines := sum(map(_is_bookmark(mark), (element for bar in bar_of_parts for element in bar))))
            for bar in _bars_at(score, {position})]


def _is_bookmark(mark: str):
    return lambda element: element.tag == "bookmark" and element.get("id", "").startswith(mark)


def bars_under_a_sign_of_one_line(score: bytes) -> list[int]:
    signs = {"key"} if read_by_homr(xml_text(score)) else {"key", "clef"}
    return _bars_at(score, set(positions_under_a_sign_of_one_line(ET.fromstring(score), signs)))


def _marked(score: bytes, is_mark) -> list[int]:
    return _bars_at(score, {position for part in ET.fromstring(score).iter("part")
                            for position, bar in enumerate(part.iter("measure"), start=1) if any(map(is_mark, bar))})


def _bars_at(score: bytes, positions: set[int]) -> list[int]:
    if not positions:
        return []
    return [measure.number for measure in score_index(score).measures if any(segment.index in positions for segment in measure.segments)]


def shaded_bars(score: bytes, uneven: list[int], replaced: set[int] = frozenset()) -> list[int]:
    return sorted(set(uneven) | set(bars_without_a_staff(score)) | (set(bars_under_a_sign_of_one_line(score)) - replaced))


def with_unread_staves_marked(reading: PdfReading, data: bytes) -> PdfReading:
    laid_out = read_staves(reading.musicxml)
    if not laid_out:
        return reading
    pages = [number for number in range(1, len(open_pdf(data).pages) + 1) if number not in reading.skipped]
    printed = staves_printed_on(data, *pages)
    if not printed:
        return reading
    positions, lines_after = positions_without_a_staff(printed, laid_out), positions_before_left_out_lines(printed, laid_out)
    if not positions and not lines_after:
        return reading
    root = ET.fromstring(reading.musicxml)
    bars = root.find("part").findall("measure")
    for position in positions:
        ET.SubElement(bars[position - 1], "bookmark", id=f"{UNREAD_STAFF}-{position}")
    for position in lines_after:
        ET.SubElement(bars[max(position - 1, 0)], "bookmark", id=f"{UNREAD_LINE_AFTER if position else UNREAD_LINE_BEFORE}-{position}")
    reading.musicxml = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return reading


def _problem_spots(score: bytes, *, timing: bool) -> tuple[list[int], bool]:
    measures = score_index(score).measures
    number_at = {segment.index: measure.number for measure in measures for segment in measure.segments}
    bars = []
    timing_errors = set()
    inferred = False
    columns = defaultdict(list)
    empty, last_filled = [], 0
    written = defaultdict(lambda: defaultdict(list))
    root = ET.fromstring(score)
    for part_index, part in enumerate(root.iter("part")):
        divisions, full, staves = 1, None, 1
        part_bars = []
        for position, measure in enumerate(part.iter("measure"), start=1):
            staves = int(measure.findtext("attributes/staves") or staves)
            if measure.find("attributes/divisions") is not None:
                divisions = int(measure.find("attributes/divisions").text)
            full = _full_bar(measure) or full
            same_length = written[position, full]
            for staff in range(1, staves + 1):
                same_length[part_index, str(staff)]
            voices, staff_of, gap = {}, {}, {}
            cursor = onset = Fraction(0)
            for element in measure:
                if element.tag == "backup" and element.findtext("duration"):
                    cursor -= Fraction(element.findtext("duration")) / divisions
                    if cursor < -TOLERANCE and (number := number_at.get(position)) is not None:
                        timing_errors.add(number)
                if (element.tag == "note" and element.find("pitch") is not None
                        and element.find("grace") is None and element.find("time-modification") is None
                        and element.findtext("duration")):
                    expected = NOTE_TYPE_LENGTH.get(element.findtext("type"))
                    if expected is not None:
                        expected *= 2 - Fraction(1, 2 ** len(element.findall("dot")))
                        if abs(Fraction(element.findtext("duration")) / divisions - expected) > TOLERANCE:
                            if (number := number_at.get(position)) is not None:
                                timing_errors.add(number)
                if element.tag == "note" and element.find("grace") is None:
                    if element.find("chord") is None:
                        onset = cursor
                    if element.find("pitch") is not None and element.get("default-x"):
                        columns[position].append((part_index, element.findtext("voice", "1"), onset, float(element.get("default-x"))))
                timed = element.tag == "forward" or (element.tag == "note" and element.find("chord") is None)
                if timed and element.find("grace") is None and element.findtext("duration"):
                    voice = element.findtext("voice", "1")
                    length = Fraction(element.findtext("duration")) / divisions
                    if element.tag == "note":
                        whole = element.find("rest[@measure='yes']") is not None
                        same_length[part_index, element.findtext("staff", "1")].append(Written(cursor, cursor + length, voice, whole))
                    cursor += length
                    if element.tag == "forward" and voices.get(voice, 0) == gap.get(voice, 0):
                        gap[voice] = gap.get(voice, 0) + length
                    voices[voice] = voices.get(voice, 0) + length
                    staff_of.setdefault(voice, element.findtext("staff", "1"))
            voices = {(staff_of[voice], voice, gap.get(voice, 0)): length for voice, length in voices.items()}
            if voices:
                part_bars.append((position, number_at.get(position), full, voices))
                last_filled = max(last_filled, position)
            else:
                empty.append((position, number_at.get(position)))
        unmetred = [length for *_, full, voices in part_bars if not full and (length := max(voices.values())) > 0]
        never_metred = not any(full for _, _, full, _ in part_bars)
        common, count = Counter(unmetred).most_common(1)[0] if unmetred else (None, 0)
        if common and never_metred:
            inferred = True
        elif 2 * count <= len(unmetred):
            common = None
        bars.extend((position, number, full or common, voices, not full) for position, number, full, voices in part_bars if full or common)
    opens_with_a_pickup = bool(measures) and (measures[0].is_pickup or root.find("part/measure").get("implicit") == "yes")
    sure_pickup = opens_with_a_pickup and not has_fact(root, ASSUMED_PICKUP)
    uneven = []
    for i, (position, number, full, voices, guessed) in enumerate(bars):
        longest = max(voices.values())
        overlapping = any(
            staff == other_staff and voice != other and short_length < length - TOLERANCE and gap_after > 0
            and short_length > gap_after + TOLERANCE
            for (staff, voice, _), short_length in voices.items()
            for (other_staff, other, gap_after), length in voices.items()
        )
        short = longest < full - TOLERANCE and not guessed
        neighbours = [bars[j] for j in (i - 1, i + 1) if 0 <= j < len(bars) and bars[j][0] != position]
        halves = any(abs(longest + max(other[3].values()) - full) <= TOLERANCE for other in neighbours)
        first, last = position == 1 and sure_pickup, position == max(bar[0] for bar in bars)
        pickup = max(bars[0][3].values()) if opens_with_a_pickup and max(bars[0][3].values()) < bars[0][2] else Fraction(0)
        completes = last and abs(pickup + longest - full) <= TOLERANCE
        if longest > full + TOLERANCE or overlapping or (short and not (first or completes or halves)):
            if number is not None and number not in uneven:
                uneven.append(number)
    uneven += [number for position, number in empty if position <= last_filled and number is not None]
    timing_errors.update(number_at[position] for position, notes in columns.items()
                         if position in number_at and _columns_disagree(notes))
    timing_errors.update(number_at[position] for position in _bars_with_an_unfilled_staff(written) if position in number_at)
    return sorted(set(uneven) | (timing_errors if timing else set())), inferred


class Written(NamedTuple):
    start: Fraction
    end: Fraction
    voice: str
    whole_bar_rest: bool


def _bars_with_an_unfilled_staff(written: dict[tuple[int, Fraction | None], dict[tuple[int, str], list[Written]]]) -> set[int]:
    used = {staff for staves in written.values() for staff, events in staves.items() if events}
    return {position for (position, _), staves in written.items() for staff in staves if staff in used and _is_unfilled(staff, staves)}


def _is_unfilled(staff: tuple[int, str], staves: dict[tuple[int, str], list[Written]]) -> bool:
    own = staves[staff]
    if any(event.whole_bar_rest for event in own):
        return False
    beside = [events for other, events in staves.items() if other[0] == staff[0] and other != staff]
    bar_end = max((event.end for events in staves.values() for event in events if not event.whole_bar_rest), default=Fraction(0))
    if not own:
        both_hands = any(len({event.voice for event in events if event.end >= bar_end - TOLERANCE}) > 1 for events in beside)
        return not both_hands and any(staves.values())
    voices = {event.voice for event in own}
    crossing = [event for events in beside for event in events if event.voice in voices]
    reached = Fraction(0)
    for event in sorted(own + crossing):
        if event.start > reached + TOLERANCE:
            return True
        reached = max(reached, event.end)
    return reached < bar_end - TOLERANCE


def _full_bar(measure: ET.Element) -> Fraction | None:
    meter = musicxml_meter(measure.find("attributes/time"))
    return bar_length(*meter) if meter else None


def _columns_disagree(notes: list[tuple[int, str, Fraction, float]]) -> bool:
    for (part, voice, onset, x), (other_part, other_voice, other_onset, other_x) in combinations(notes, 2):
        if (part, voice) == (other_part, other_voice):
            continue
        apart = abs(x - other_x)
        if (onset != other_onset and apart <= SAME_COLUMN) or (onset == other_onset and apart > SAME_TIME_APART):
            return True
    return False


SAME_COLUMN, SAME_TIME_APART = 3, 25
PREVIEW_OPTIONS = {**tint.BOXES, "spacingSystem": 7}
BAR_NUMBER_SIZE = 500
TOP_CLEARANCE = 3 * tint.SPACE


def preview(score: bytes, spots=None) -> Engraving:
    uneven, guessed = spots or problem_spots(score)
    shaded = shaded_bars(score, uneven)
    return shade(load_toolkit(score, PREVIEW_OPTIONS, labelled_bars=shaded), (shaded, guessed))


def _ending_brackets(layout: PageLayout) -> list[Box]:
    found = []
    for group in layout.root.iter(f"{S}g"):
        if group.get("class") == "voltaBracket":
            points = [(float(x), float(y)) for path in group.findall(f"{S}path")
                      for x, y in re.findall(r"[ML]([-\d.]+) ([-\d.]+)", path.get("d", ""))]
            if points:
                xs, ys = [x for x, _ in points], [y for _, y in points]
                found.append(Box(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)))
    return found


def number_bars(layout: PageLayout, index: ScoreIndex) -> float | None:
    for parent in list(layout.root.iter()):
        for child in [c for c in parent if "mNum" in (c.get("class") or "").split()]:
            parent.remove(child)
    brackets = _ending_brackets(layout)
    highest = None
    for measure in index.measures:
        geometry = layout.measures.get(measure.segments[0].id)
        if geometry is None or measure.number < 2:
            continue
        system = layout.systems[geometry.system]
        string = measure.name
        width, height = text.width(string, BAR_NUMBER_SIZE), BAR_NUMBER_SIZE
        top = min(box.y for box in geometry.lines)
        spots = [(geometry.x0 + 60, top - 90 - rise) for rise in range(0, 2400, 100)]

        def padded(spot):
            return Box(spot[0] - 20, spot[1] - height * 0.75 - 20, width + 40, height + 40)

        over = [b for b in brackets if top - 2400 < b.y < top]

        def clear_of_brackets(box):
            return not any(b.x < box.right and b.right > box.x and box.bottom > b.y for b in over)

        neighbours = layout.systems[max(system.index - 1, 0) : system.index + 1]
        spot = next((s for s in spots if clear_of_brackets(padded(s)) and all(layout._is_free(n, padded(s)) for n in neighbours)), None) \
            or min(spots, key=lambda s: sum(layout._overlap(n, padded(s)) for n in neighbours))
        box = layout._text(*spot, string, BAR_NUMBER_SIZE, italic=True)
        layout._reserve(system, box, pad=20)
        highest = box.y if highest is None else min(highest, box.y)
    return highest


def fit_top_margin(toolkit, index: ScoreIndex) -> list[PageLayout]:
    for _ in range(3):
        layouts, highest = [], None
        for page in range(1, toolkit.getPageCount() + 1):
            layout = PageLayout(toolkit.renderToSVG(page), index)
            top = number_bars(layout, index)
            if top is not None:
                highest = top if highest is None else min(highest, top)
            layouts.append(layout)
        margin = toolkit.getOptions()["pageMarginTop"] * 10
        short = TOP_CLEARANCE - (margin + highest) if highest is not None else 0
        if short <= 0:
            break
        toolkit.setOptions({"pageMarginTop": math.ceil((margin + short) / 10)})
        toolkit.redoLayout()
    return layouts


def shade(toolkit, spots) -> Engraving:
    uneven, _ = spots
    index = ScoreIndex(toolkit.getMEI())
    layouts = fit_top_margin(toolkit, index)
    for layout in layouts:
        tint.flag_bars(layout, index, uneven)
    return tint.finish(layouts)


def without_slurs(score: bytes) -> bytes:
    root = ET.fromstring(score)
    for notations in root.iter("notations"):
        for slur in notations.findall("slur"):
            notations.remove(slur)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def open_pdf(data: bytes) -> pikepdf.Pdf:
    try:
        return pikepdf.open(io.BytesIO(data))
    except (pikepdf.PdfError, pikepdf.PasswordError) as error:
        raise ReadError("This file could not be opened as a PDF", lasting=True) from error


def unread_pages(read: list[int], no_music: list[int], total: int, careful: int) -> str:
    looked = len(read) + len(no_music)
    if looked == total:
        if not no_music:
            return ""
        return f"{_only(read, total)}: {_without_music(no_music)}."
    reach = "" if total <= careful else f", which reads up to {careful} pages with music"
    offer = f"send those pages as a separate PDF, or ask for the careful reading if I offered it{reach}."
    if len(read) < READ_PAGES:
        return (f"{_only(read, total)}: {_without_music(no_music)}, and {_pages(list(range(looked + 1, total + 1)))} "
                f"{'was' if looked + 1 == total else 'were'} not looked at; to analyse them, {offer}")
    if no_music:
        return f"{_only(read, total)}: {_without_music(no_music)}, and the rest were left out to keep the wait short; to analyse the rest, {offer}"
    return f"{_only(read, total)}, to keep the wait short; to analyse the rest, {offer}"


def _only(read: list[int], total: int) -> str:
    return f" Only {_pages(read)} of the {total} {'was' if len(read) == 1 else 'were'} read"


def _without_music(no_music: list[int]) -> str:
    return f"{_pages(no_music)} {'has' if len(no_music) == 1 else 'have'} no music"


def _pages(numbers: list[int]) -> str:
    runs = []
    for number in numbers:
        if runs and number == runs[-1][-1] + 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    named = ", ".join(str(run[0]) if len(run) == 1 else f"{run[0]}-{run[-1]}" for run in runs)
    return f"page{'s' if len(numbers) > 1 else ''} {named}"


def pages_to_read(data: bytes) -> tuple[list[int], list[int]]:
    import pypdfium2

    try:
        pdf = pypdfium2.PdfDocument(data)
    except pypdfium2.PdfiumError as error:
        raise ReadError("This file could not be opened as a PDF", lasting=True) from error
    first = list(range(1, min(len(pdf), READ_PAGES) + 1))
    if len(pdf) == 1:
        return first, []
    looked_at = _drawn_apart(_pages_with_music, data)
    if looked_at is None:
        return first, []
    music, no_music = looked_at
    if music:
        return music, no_music
    if len(pdf) > MUSIC_LOOKAHEAD:
        raise ReadError(NO_STAVES_FOUND.format(MUSIC_LOOKAHEAD), lasting=True)
    return first, []


def _pages_with_music(data: bytes) -> tuple[list[int], list[int]]:
    import pypdfium2

    pdf = pypdfium2.PdfDocument(data)
    music, no_music = [], []
    for number in range(1, min(len(pdf), MUSIC_LOOKAHEAD) + 1):
        (music if has_staves(pdf[number - 1]) else no_music).append(number)
        if len(music) == READ_PAGES:
            break
    return music, no_music


def staves_printed_on(data: bytes, *numbers: int) -> list[dict | None] | None:
    return _drawn_apart(printed_staves, data, *numbers)


def staves_drawn_in(pictures: list[Path]) -> list[dict | None] | None:
    return _drawn_apart(staves_in_pictures, json.dumps(list(map(str, pictures))).encode())


def _drawn_apart(work, data: bytes, *numbers: int):
    command = [sys.executable, "-c", f"from engine import read_pdf; read_pdf.answer(read_pdf.{work.__name__})", *map(str, numbers)]
    try:
        answered = subprocess.run(command, input=data, stdout=subprocess.PIPE, timeout=STAFF_CHECK_SECONDS, check=True,
                                  cwd=Path(__file__).parent.parent)
        return json.loads(answered.stdout)
    except (subprocess.SubprocessError, OSError, ValueError) as error:
        log.warning("Staves not looked for: %s", type(error).__name__)
        return None


def answer(work) -> None:
    print(json.dumps(work(sys.stdin.buffer.read(), *map(int, sys.argv[1:]))))


def has_staves(page) -> bool:
    return bool(_points_on_staves(page))


def _points_on_staves(page) -> list[tuple[float, float]]:
    if page.get_width() <= 0:
        return []
    return next((points for width in STAFF_CHECK_WIDTHS if (points := _points_on_staves_at(page, width))), [])


def _points_on_staves_at(page, width: int) -> list[tuple[float, float]]:
    from kit import notetool

    drawn = page.render(scale=width / page.get_width(), grayscale=True)
    grey = drawn.to_numpy()
    columns, lines, spacings = notetool.line_fives(notetool.flat(grey, grey.shape[1] // 20) < 0.7)
    if (len(set(columns.tolist())) < 0.2 * grey.shape[1]
            and _longest_straight_staff(columns.tolist(), lines[0].tolist(), spacings.tolist()) < 1):
        return []
    on_page = drawn.get_posconv(page)
    few = slice(None, None, max(1, len(columns) // STAFF_POINTS))
    return [on_page.to_page(int(x), int(y)) for x, y in zip(columns[few], lines[2][few])]


def _longest_straight_staff(columns: list[int], tops: list[float], spacings: list[float]) -> float:
    lengths, longest = defaultdict(list), 0.0
    for column, top, spacing in sorted(zip(columns, tops, spacings)):
        length = 1 + max((before for other, before in lengths[column - 1] if abs(other - top) <= 1.5), default=0)
        lengths[column].append((top, length))
        longest = max(longest, length / spacing)
    return longest


def only_pages(data: bytes, numbers: list[int]) -> bytes:
    pdf = open_pdf(data)
    for index in reversed(range(len(pdf.pages))):
        if index + 1 not in numbers:
            del pdf.pages[index]
    out = io.BytesIO()
    pdf.save(out)
    return out.getvalue()


def drawn_pixels(width: float, height: float) -> float:
    return width * height * (READER_DPI / 72) ** 2


def scale_page(page: pikepdf.Page, factor: float) -> None:
    media, crop = page.mediabox, page.cropbox
    page.contents_add(f"q {factor:.6f} 0 0 {factor:.6f} 0 0 cm\n".encode(), prepend=True)
    page.contents_add(b"\nQ")
    page.MediaBox = pikepdf.Array([float(edge) * factor for edge in media])
    page.CropBox = pikepdf.Array([float(edge) * factor for edge in crop])


def page_width_height(page: pikepdf.Page) -> tuple[float, float]:
    left, bottom, right, top = (float(edge) for edge in page.cropbox)
    return abs(right - left), abs(top - bottom)


UNUSUAL_PDF = (TypeError, ValueError, AttributeError, ArithmeticError, pikepdf.PdfError)


def scaled_pages(data: bytes, factor_of) -> bytes:
    try:
        pdf = open_pdf(data)
        factors = [factor_of(*page_width_height(page)) for page in pdf.pages]
        if all(factor == 1 for factor in factors):
            return data
        for page, factor in zip(pdf.pages, factors):
            if factor != 1:
                scale_page(page, factor)
        out = io.BytesIO()
        pdf.save(out)
        return out.getvalue()
    except UNUSUAL_PDF:
        log.exception("Pages left at their own size")
        return data


def without_oversize_pages(data: bytes) -> bytes:
    def factor(width: float, height: float) -> float:
        drawn = drawn_pixels(width, height)
        return (A4_DRAWN_PIXELS / drawn) ** 0.5 if drawn > MOST_DRAWN_PIXELS else 1

    return scaled_pages(data, factor)


def enlarged_for_interline(data: bytes, interline: int) -> bytes:
    def factor(width: float, height: float) -> float:
        room = (MOST_DRAWN_PIXELS / drawn_pixels(width, height)) ** 0.5
        return max(1, min(READABLE_INTERLINE / interline, room))

    return scaled_pages(data, factor)


def file_facts(data: bytes) -> dict:
    try:
        pdf = open_pdf(data)
        return {"scan": is_scan(pdf),
                "page_points": [[round(side) for side in page_width_height(page)] for page in pdf.pages],
                "image_pixels": [[[int(image.Width), int(image.Height)] for image in page.get_images().values()]
                                 for page in pdf.pages]}
    except UNUSUAL_PDF:
        log.exception("File details not read")
        return {}


def is_scan(pdf: pikepdf.Pdf) -> bool:
    shapes_drawn, all_small = False, True
    for page in pdf.pages:
        kinds, picture_area = _drawn_on(page)
        if kinds == {"paths"}:
            return False
        shapes_drawn = shapes_drawn or "paths" in kinds
        all_small = all_small and _is_small_on(page, picture_area)
    return not (shapes_drawn and all_small)


def _is_small_on(page: pikepdf.Page, picture_area: float) -> bool:
    try:
        width, height = page_width_height(page)
    except UNUSUAL_PDF:
        return False
    return picture_area <= SMALL_PICTURE_SHARE * width * height


def _drawn_on(page: pikepdf.Page) -> tuple[set, float]:
    kinds, form_areas = set(), {}

    def picture_area(stream, resources) -> float:
        xobjects = resources.get("/XObject", {}) or {}
        area, scale, saved_scales = 0.0, 1.0, []
        for operands, operator in pikepdf.parse_content_stream(stream):
            name = str(operator)
            if name in PAINT_OPERATORS:
                kinds.add("paths")
            elif name == "q":
                saved_scales.append(scale)
            elif name == "Q" and saved_scales:
                scale = saved_scales.pop()
            elif name == "cm":
                scale *= _area_scale(operands)
            elif name == "INLINE IMAGE":
                kinds.add("image")
                area += scale
            elif name == "Do" and operands and str(operands[0]) in xobjects:
                xobject = xobjects[str(operands[0])]
                if xobject.get("/Subtype") == "/Image":
                    kinds.add("image")
                    area += scale
                elif xobject.get("/Subtype") == "/Form":
                    if xobject.objgen not in form_areas:
                        form_areas[xobject.objgen] = 0.0
                        form_areas[xobject.objgen] = picture_area(xobject, xobject.get("/Resources", resources))
                    if form_areas[xobject.objgen]:
                        area += form_areas[xobject.objgen] * scale * _area_scale(xobject.get("/Matrix", (1, 0, 0, 1, 0, 0)))
        return area

    return kinds, picture_area(page.obj, _inherited_resources(page.obj))


def _inherited_resources(node):
    while node is not None and "/Resources" not in node:
        node = node.get("/Parent")
    return node.Resources if node is not None else {}


def _pictures_on(page: pikepdf.Page) -> list[tuple[pikepdf.Matrix, float]]:
    pictures, steps = [], 0

    def place(stream, resources, matrix) -> None:
        nonlocal steps
        xobjects, saved, drawing = resources.get("/XObject", {}) or {}, [], pikepdf.parse_content_stream(stream)
        steps += 1 + len(drawing)
        if steps > MOST_DRAWING_STEPS:
            raise ValueError("too many drawing steps on one page")
        for operands, operator in drawing:
            name = str(operator)
            if name == "q":
                saved.append(matrix)
            elif name == "Q" and saved:
                matrix = saved.pop()
            elif name == "cm":
                matrix = pikepdf.Matrix(*map(float, operands)) @ matrix
            elif name == "INLINE IMAGE":
                pictures.append((matrix, operands[0].width * operands[0].height))
            elif name == "Do" and str(operands[0]) in xobjects:
                drawn = xobjects[str(operands[0])]
                if drawn.get("/Subtype") == "/Image":
                    layers = [drawn, *(drawn[mask] for mask in ("/SMask", "/Mask") if isinstance(drawn.get(mask), pikepdf.Stream))]
                    pictures.append((matrix, max(int(layer.Width) * int(layer.Height) for layer in layers)))
                elif drawn.get("/Subtype") == "/Form":
                    own = pikepdf.Matrix(*map(float, drawn.get("/Matrix", (1, 0, 0, 1, 0, 0))))
                    place(drawn, drawn.get("/Resources", resources), own @ matrix)

    place(page.obj, _inherited_resources(page.obj), pikepdf.Matrix())
    return [(matrix, (pixels / area) ** 0.5) for matrix, pixels in pictures if (area := abs(matrix.a * matrix.d - matrix.b * matrix.c))]


def _points_all_over(page: pikepdf.Page) -> list[tuple[float, float]]:
    left, bottom, right, top = map(float, page.cropbox)
    steps = [(step + 0.5) / 10 for step in range(10)]
    return [(left + across * (right - left), bottom + up * (top - bottom)) for across in steps for up in steps]


def _pixels_per_point_of_the_music(on_staves: list[tuple[float, float]], page: pikepdf.Page) -> float | None:
    points = on_staves or _points_all_over(page)
    pictures = [(matrix.inverse(), sharpness) for matrix, sharpness in _pictures_on(page)]
    under = []
    for point in points:
        sharpest = max((sharpness for inside, sharpness in pictures if all(0 <= side <= 1 for side in inside.transform(point))), default=None)
        if sharpest:
            under.append(sharpest)
    if 2 * len(under) <= len(points) or (not on_staves and max(under) > SAME_SHARPNESS * min(under)):
        return None
    return statistics.median(under)


def _area_scale(matrix) -> float:
    try:
        a, b, c, d, _, _ = (float(value) for value in matrix)
    except UNUSUAL_PDF:
        return math.inf
    return abs(a * d - b * c)


def uses_leland(pdf: pikepdf.Pdf) -> bool:
    return any(isinstance(item, pikepdf.Dictionary) and item.get("/Type") == "/Font"
               and str(item.get("/BaseFont", "")).split("+")[-1].lstrip("/") == "Leland" for item in pdf.objects)


def read_pdf(data: bytes, audiveris: str = AUDIVERIS, raw=None, seconds: float = TIMEOUT) -> PdfReading:
    pdf = open_pdf(data)
    pages, scan, leland = len(pdf.pages), is_scan(pdf), uses_leland(pdf)
    data = without_oversize_pages(data)
    deadline = time.monotonic() + seconds
    try:
        return with_unread_staves_marked(
            _resolution_checked(_read_with_every_setting(data, audiveris, raw, pages, scan, leland, deadline), data, scan), data)
    except ReadError as error:
        interlines = [value for record in error.passes for value in record.get("too_close_interlines", []) if value]
        if not interlines:
            raise _explained(error, scan, (data, error.passes))
        first_passes = error.passes
    enlarged = enlarged_for_interline(data, min(interlines))
    try:
        reading = _resolution_checked(_read_with_every_setting(enlarged, audiveris, raw, pages, scan, leland, deadline),
                                      enlarged, scan)
    except ReadError as error:
        retry_passes = error.passes
        error.passes = [*first_passes, *retry_passes]
        raise _explained(error, scan, (data, first_passes), (enlarged, retry_passes))
    reading.passes = [*first_passes, *reading.passes]
    return with_unread_staves_marked(reading, enlarged)


def _resolution_checked(reading: PdfReading, data: bytes, scan: bool) -> PdfReading:
    spacing = scan_staff_spacing(data, _interlines_by_page(reading.passes)) if scan else None
    reading.low_resolution = spacing is not None and spacing < SHARP_SCAN_INTERLINE
    return reading


def _interlines_by_page(passes: list[dict]) -> dict[int, float]:
    found = defaultdict(list)
    for record in passes:
        for page, interlines in record.get("interlines", {}).items():
            found[page] += interlines
    return {page: statistics.median(interlines) for page, interlines in found.items()}


def _explained(error: ReadError, scan: bool, *attempts: tuple[bytes, list[dict]]) -> ReadError:
    spacings = [scan_staff_spacing(data, _interlines_by_page(passes))
                for data, passes in attempts] if scan else []
    spacing = min((value for value in spacings if value), default=None)
    if spacing is None or spacing >= SHARP_SCAN_INTERLINE:
        return error
    return ScanTooSmall(SCAN_TOO_SMALL.format(_pixels(max(1, round(spacing))), SHARP_SCAN_INTERLINE), error.passes,
                        lasting=error.lasting)


def _pixels(count: int) -> str:
    return f"{count} pixel{'' if count == 1 else 's'}"


def scan_staff_spacing(data: bytes, drawn_spacings: dict[int, float]) -> float | None:
    if not drawn_spacings:
        return None
    return smallest_spacing(drawn_spacings, widths_and_sharpness(data, *drawn_spacings), lambda width: READER_DPI / 72)


def widths_and_sharpness(data: bytes, *numbers: int) -> dict[int, tuple[float, float | None]]:
    return dict(zip(numbers, _drawn_apart(_widths_and_sharpness, data, *numbers) or []))


def smallest_spacing(drawn_spacings: dict[int, float], measured: dict[int, tuple[float, float | None]], drawn_pixels_per_point) -> float | None:
    return min((drawn_spacings[number] / drawn_pixels_per_point(width) * sharpness
                for number, (width, sharpness) in measured.items() if sharpness and number in drawn_spacings), default=None)


def _widths_and_sharpness(data: bytes, *numbers: int) -> list[tuple[float, float | None]]:
    import pypdfium2

    pdf, drawn = open_pdf(data), pypdfium2.PdfDocument(data)
    found = []
    for number in numbers:
        page, sharpness = drawn[number - 1], None
        try:
            sharpness = _pixels_per_point_of_the_music(_points_on_staves(page), pdf.pages[number - 1])
        except (*UNUSUAL_PDF, IndexError, RecursionError, pypdfium2.PdfiumError):
            log.exception("Scan resolution of page %s not read", number)
        found.append((page.get_width(), sharpness))
    return found


def too_small_to_read(data: bytes) -> str | None:
    widest = _drawn_apart(_pixels_across_if_all_too_small, data)
    return PICTURE_TOO_SMALL.format(_pixels(widest)) if widest else None


def _pixels_across_if_all_too_small(data: bytes) -> int | None:
    import pypdfium2

    widest = 0
    for number, page in enumerate(pypdfium2.PdfDocument(data), 1):
        [(width, sharpness)] = _widths_and_sharpness(data, number)
        if not sharpness or _staff_spacing_in_pixels(page, width, sharpness) >= SMALLEST_READABLE_INTERLINE:
            return None
        widest = max(widest, round(width * sharpness))
    return widest


def _staff_spacing_in_pixels(page, width: float, sharpness: float) -> float:
    import numpy
    from kit import notetool

    height = page.get_height()
    if notetool.PAGE_WIDTH ** 2 * height / width > MOST_DRAWN_PIXELS:
        return math.inf
    picture = page.render(scale=notetool.PAGE_WIDTH / width, grayscale=True).to_numpy()
    if traced := notetool.staff_spacing(numpy.squeeze(picture), notetool.PAGE_WIDTH // 4):
        return width * sharpness * traced / notetool.PAGE_WIDTH
    return width * sharpness * USUAL_INTERLINE_OF_PAGE_WIDTH if height > width else math.inf


def _read_with_every_setting(data: bytes, audiveris: str, raw, pages: int, scan: bool, leland: bool,
                             deadline: float) -> PdfReading:
    raw = raw or audiveris_read
    results = _read_settings(data, audiveris, raw, leland, deadline, range(len(SETTINGS)))
    if not scan and _beams_unmeasured(results) and time.monotonic() < deadline:
        results += _read_settings(data, audiveris, raw, leland, deadline,
                                  range(len(SETTINGS), 2 * len(SETTINGS)))
    passes = [record for record, _ in results]
    readings = [reading for _, reading in results if reading is not None]
    if not readings:
        timed_out = any(record["outcome"] == "timeout" for record in passes)
        found_nothing = bool(passes) and all(record["outcome"] == "no music" and record.get("exit_code") == 0 for record in passes)
        raise ReadError("Reading this PDF took too long" if timed_out else NOTHING_READ, passes, lasting=found_nothing)
    counts = [_pitched_notes(reading[0]) for reading in readings]
    complete = [reading for reading, count in zip(readings, counts) if count >= MIN_NOTES * max(counts)]
    musicxml, skipped, _, systems = min(complete, key=lambda reading: (len(reading[1]), len(reading[2])))
    printed = printed_numbers.numbers_beside(data, systems, deadline - time.monotonic())
    return PdfReading(numbered_as_printed(repaired(musicxml), printed), pages, scan, skipped, passes)


def repaired(musicxml: bytes) -> bytes:
    for repair in (infer_tuplet_rests, infer_triplets):
        try:
            musicxml = repair(musicxml)
        except Exception:
            log.exception("PDF reading repair %s failed", repair.__name__)
    return musicxml


def _read_settings(data: bytes, audiveris: str, raw, leland: bool, deadline: float, settings: range) -> list:
    stop = threading.Event()
    with ThreadPoolExecutor(len(settings)) as pool:
        second = min(deadline, time.monotonic() + SECOND_PASS_SECONDS)
        futures = [pool.submit(contextvars.copy_context().run, _read, data, audiveris, setting, leland,
                               deadline if setting == settings[0] else second, raw, stop)
                   for setting in settings]
        try:
            first = futures[0].result()
            if _good_enough(first[1]):
                stop.set()
            return [first, *(future.result() for future in futures[1:])]
        finally:
            stop.set()


def _good_enough(reading) -> bool:
    return reading is not None and not reading[1] and len(reading[2]) <= RETRY_ABOVE


def _beams_unmeasured(results: list) -> bool:
    return (any(record.get("beam_unmeasured") for record, _ in results)
            and not any(_good_enough(reading) for _, reading in results))


_TEMPO_NUMBER = re.compile(r"=\s*\d|\bca\.?\s*\d")
_OCTAVE_TEXT = re.compile(r"(8|15)\s*[v0o]?(a|b|ma|mb)?[\s,.'\"_|—–-]*$", re.IGNORECASE)
_ROMAN_NUMERAL = re.compile(r"[ivIV]+[o+]?[\d()/ivIVo+]*$")
_EXPRESSION = re.compile(r"(?:de)?cresc|dim|rit|rall|dolce|espr|legato|sempre|poco", re.IGNORECASE)
_RIGHT_HAND = re.compile(r"(?=.*[pima])[pima1][pima1\s.,]*$")
RIGHT_HAND_MARKS = 3
_DYNAMIC = re.compile(r"(?:p{1,4}|f{1,4}|mp|mf|fp|sf|sfz|sfp|fz|rf|rfz)\.?$", re.IGNORECASE)


def text_meaning(text: str) -> str:
    stripped = text.strip()
    if _TEMPO_NUMBER.search(stripped):
        return "tempo"
    letters = sum(char.isalpha() for char in stripped)
    if letters == 0:
        return "fingering" if any(char.isdigit() for char in stripped) else "stray"
    if _DYNAMIC.match(stripped):
        return "dynamic"
    if _OCTAVE_TEXT.match(stripped):
        return "octave"
    if _ROMAN_NUMERAL.match(stripped):
        return "numeral"
    return "words" if letters / len(stripped.replace(" ", "")) >= 0.5 else "stray"


def _keep_meaningful_text(root: ET.Element) -> None:
    for measure in root.iter("measure"):
        for direction in measure.findall("direction"):
            for kind in direction.findall("direction-type"):
                for words in kind.findall("words"):
                    meaning = text_meaning(words.text or "")
                    if meaning in {"fingering", "stray"}:
                        kind.remove(words)
                    elif meaning == "dynamic":
                        kind.remove(words)
                        ET.SubElement(ET.SubElement(kind, "dynamics"), (words.text or "").strip().rstrip(".").lower())
                if len(kind) == 0:
                    direction.remove(kind)
            if direction.find("direction-type") is None:
                measure.remove(direction)


def _lyrics_to_directions(root: ET.Element) -> None:
    for part in root.iter("part"):
        lyrics = [(measure, note, lyric) for measure in part.iter("measure") for note in measure.findall("note")
                  for lyric in note.findall("lyric")]
        marks = [item for item in lyrics if text_meaning(item[2].findtext("text") or "") == "dynamic"
                 or _EXPRESSION.match((item[2].findtext("text") or "").strip())]
        split = sum(item[2].findtext("syllabic") in {"begin", "middle", "end"} for item in lyrics)
        if 5 * split >= len(lyrics) and 2 * len(marks) < len(lyrics):
            continue
        for measure, note, lyric in marks:
            note.remove(lyric)
            text = (lyric.findtext("text") or "").strip()
            direction = ET.Element("direction", placement="below")
            kind = ET.SubElement(direction, "direction-type")
            if text_meaning(text) == "dynamic":
                ET.SubElement(ET.SubElement(kind, "dynamics"), text.rstrip(".").lower())
            else:
                ET.SubElement(kind, "words").text = text
            if note.find("staff") is not None:
                ET.SubElement(direction, "staff").text = note.findtext("staff")
            measure.insert(list(measure).index(note), direction)


def _pitched_notes(musicxml: bytes) -> int:
    return sum(1 for note in ET.fromstring(musicxml).iter("note") if note.find("pitch") is not None)


def _read(data: bytes, audiveris: str, setting: int, leland: bool, deadline: float, raw, stop: threading.Event):
    started = time.monotonic()
    read = raw(data, audiveris, setting, leland, deadline, stop)
    record = {"setting": setting, **read.facts, "seconds": round(time.monotonic() - started, 1)}
    if read.mxl is None:
        return record, None
    try:
        musicxml = clean(read.mxl)
        return record, (musicxml, read.skipped, _problem_spots(musicxml, timing=False)[0], read.systems)
    except (ScoreError, verovio_workers.VerovioFailed, zipfile.BadZipFile, ET.ParseError) as error:
        record["outcome"] = f"unusable output ({type(error).__name__})"
        return record, None


def audiveris_options(setting: int, leland: bool) -> list[str]:
    return (SETTINGS + THIN_BEAM_SETTINGS)[setting] + (_LELAND if leland else [])


def audiveris_read(data: bytes, audiveris: str, setting: int, leland: bool, deadline: float,
                   stop: threading.Event) -> RawReading:
    options = audiveris_options(setting, leland)
    with tempfile.TemporaryDirectory(prefix="read_pdf_") as work:
        source = Path(work) / "score.pdf"
        source.write_bytes(data)
        env = {"PATH": os.defpath, "HOME": work, "TESSDATA_PREFIX": str(Path(audiveris).parent.parent / "tessdata"),
               "_JAVA_OPTIONS": "-Xmx1g -Djava.awt.headless=true -Dsun.java2d.uiScale=1"}
        run_ = run(audiveris, options, setting, source, work, env, deadline, stop)
        facts = audiveris_facts(run_)
        books = sorted(Path(work).glob("*.omr"))
        if run_.ending == "done" and not list(Path(work).glob("*.mxl")) and books:
            export = run(audiveris, options, setting, books[0], work, env, deadline, stop)
            facts["outcome"] = "done" if export.ending == "done" else export.ending
        scores = sorted(Path(work).glob("*.mxl"), key=_movement_number)
        if facts["outcome"] != "done":
            return RawReading(None, [], facts)
        if not scores:
            facts["outcome"] = "no music"
            return RawReading(None, [], facts)
        skipped = sorted({int(page) for page in re.findall(r"Sheet \S+#(\d+) flagged as invalid", run_.output)})
        facts["movements"] = len(scores)
        movements = [score.read_bytes() for score in scores]
        return RawReading(join_movements(movements), skipped, facts, _systems(movements, facts))


def _systems(movements: list[bytes], facts: dict) -> list[printed_numbers.System]:
    interlines = {page: statistics.median(found) for page, found in facts["interlines"].items()}
    widths = {page: int(size.split("x")[0]) for page, size in enumerate(facts["images"], 1)}
    systems, bars_before = [], 0
    for movement in map(_archived_score, movements):
        systems += printed_numbers.systems_of(movement, interlines, widths, bars_before)
        bars_before += len(_longest_part(movement))
    return systems


def _movement_number(score: Path) -> int:
    found = re.search(r"\.mvt(\d+)\.mxl$", score.name)
    return int(found.group(1)) if found else 0


def _archived_score(mxl: bytes) -> ET.Element:
    with zipfile.ZipFile(io.BytesIO(mxl)) as archive:
        name = next(n for n in archive.namelist() if n.endswith((".xml", ".musicxml")) and not n.startswith("META-INF"))
        return ET.fromstring(archive.read(name))


def join_movements(movements: list[bytes]) -> bytes:
    if len(movements) == 1:
        return movements[0]
    joined, *following = [_archived_score(movement) for movement in movements]
    for movement in following:
        _append_movement(joined, movement)
    sink = io.BytesIO()
    with zipfile.ZipFile(sink, "w") as archive:
        archive.writestr("score.xml", ET.tostring(joined, encoding="utf-8", xml_declaration=True))
    return sink.getvalue()


def _append_movement(joined: ET.Element, movement: ET.Element) -> None:
    parts = joined.findall("part")
    bars_before = _longest_part(joined)
    bars_beside = _longest_part(movement)
    offset = max(_bar_number(bar) for bar in bars_before) + 1 - min(_bar_number(bar) for bar in bars_beside)
    for bar in movement.iter("measure"):
        _shift_number(bar, offset)
    unmatched = list(parts)
    silent = list(parts)
    for part in movement.findall("part"):
        staves = _staves(part)
        target = next((candidate for candidate in unmatched if _staves(candidate) == staves), None)
        if target is None:
            target = _new_part(joined, movement, part, bars_before)
        else:
            unmatched = unmatched[unmatched.index(target) + 1:]
            silent = [other for other in silent if other is not target]
        target.extend(part.findall("measure"))
    for part in silent:
        part.extend(_silent_bar(bar, *state) for bar, state in zip(bars_beside, _in_force(bars_beside)))


def _longest_part(score: ET.Element) -> list[ET.Element]:
    return max((part.findall("measure") for part in score.findall("part")), key=len)


def _bar_number(bar: ET.Element) -> int:
    return int(re.match(r"\d*", bar.get("number")).group() or 0)


def _staves(part: ET.Element) -> int:
    return int(part.findtext("measure/attributes/staves", "1"))


def _new_part(joined: ET.Element, movement: ET.Element, part: ET.Element, bars_before: list[ET.Element]) -> ET.Element:
    part_id = f"P{len(joined.findall('part')) + 1}"
    listed = ET.SubElement(joined.find("part-list"), "score-part", id=part_id)
    named = next(entry for entry in movement.iter("score-part") if entry.get("id") == part.get("id"))
    ET.SubElement(listed, "part-name").text = named.findtext("part-name")
    added = ET.SubElement(joined, "part", id=part_id)
    added.extend(_silent_bar(bar, *state) for bar, state in zip(bars_before, _in_force(bars_before)))
    added.find("measure/attributes").extend(
        copy.deepcopy(element) for element in part.findall("measure[1]/attributes/*") if element.tag in ("staves", "clef"))
    return added


def _in_force(bars: list[ET.Element], divisions: int | None = None) -> list[tuple[int | None, tuple[int, int] | None]]:
    states, meter = [], None
    for bar in bars:
        divisions = int(bar.findtext("attributes/divisions") or divisions or 0) or None
        meter = musicxml_meter(bar.find("attributes/time")) or meter
        states.append((divisions, meter))
    return states


def _silent_bar(beside: ET.Element, divisions: int | None, meter: tuple[int, int] | None) -> ET.Element:
    bar = ET.Element("measure", number=beside.get("number"))
    attributes = ET.SubElement(bar, "attributes")
    attributes.extend(copy.deepcopy(element) for element in beside.findall("attributes/*") if element.tag in ("divisions", "key", "time"))
    rest = ET.SubElement(bar, "note")
    ET.SubElement(rest, "rest", measure="yes")
    length = bar_length(*meter) * divisions if divisions and meter else None
    ET.SubElement(rest, "duration").text = str(length if length is not None and length.denominator == 1 else _bar_length(beside))
    return bar


def _bar_length(bar: ET.Element) -> int:
    position = longest = 0
    for element in bar:
        position += _advance(element)
        longest = max(longest, position)
    return longest


@dataclass
class RawReading:
    mxl: bytes | None
    skipped: list[int]
    facts: dict
    systems: list[printed_numbers.System] = field(default_factory=list)


@dataclass
class AudiverisRun:
    ending: str
    exit_code: int | None
    output: str
    step_seconds: dict[str, float]


KNOWN_PROBLEMS = {
    "No regularly spaced lines found": "no staff lines found",
    "flagged as invalid": "page flagged as invalid",
    "Too large image": "page too large",
    "too low interline value": "staff lines too close",
    "too high interline value": "staff lines too far apart",
    "OutOfMemoryError": "out of memory",
}
STEP = re.compile(r"StepMonitoring\s+\d+\s+\|\s+([A-Z_]+)\s*$")


def run(audiveris: str, options: list[str], setting: int, source: Path, work: str, env: dict, deadline: float,
        stop: threading.Event) -> AudiverisRun:
    command = ([] if setting % len(SETTINGS) == 0 else ["nice", "-n", "19"]) + [
        audiveris, "-batch", *options, "-export", "-output", work, str(source)]
    output_path = Path(work) / f"audiveris-{source.suffix[1:]}.txt"
    steps: Counter = Counter()
    current, since, pending = "START", time.monotonic(), b""

    def follow(reader) -> None:
        nonlocal current, since, pending
        pending += reader.read()
        *lines, pending = pending.split(b"\n")
        for line in lines:
            if match := STEP.search(line.decode(errors="replace")):
                now = time.monotonic()
                steps[current] += now - since
                current, since = match.group(1), now

    with open(output_path, "wb") as sink, open(output_path, "rb") as reader:
        process = subprocess.Popen(command, stdout=sink, stderr=subprocess.STDOUT, env=env)
        ending = "done"
        try:
            while process.poll() is None:
                if stop.wait(0.25):
                    ending = "cancelled"
                    break
                if time.monotonic() >= deadline:
                    ending = "timeout"
                    break
                follow(reader)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        follow(reader)
        steps[current] += time.monotonic() - since
    return AudiverisRun(ending, process.returncode, output_path.read_text(errors="replace"),
                        {name: round(seconds, 1) for name, seconds in steps.items()})


def _interlines(output: str) -> dict[int, list[int]]:
    found = defaultdict(list)
    for page, interline in re.findall(r"\[score(?:#(\d+))?\].*?\binterline\(\d+,(\d+),\d+\)", output):
        found[int(page or 1)].append(int(interline))
    return dict(found)


def audiveris_facts(run_: AudiverisRun) -> dict:
    output = run_.output
    problems = set(re.findall(r"Error processing stub (?:\S+\.)?(\w+)", output))
    problems |= {label for marker, label in KNOWN_PROBLEMS.items() if marker in output}
    return {"outcome": run_.ending, "exit_code": run_.exit_code,
            "images": re.findall(r"Loaded image #\d+ (\d+x\d+)", output),
            "interlines": _interlines(output),
            "too_close_interlines": [int(value) for value in re.findall(r"too low interline value of (\d+)", output)],
            "beam_unmeasured": "No reliable beam height" in output or any(
                int(share) < 100 for share in re.findall(r"Beam measured height.* at (\d+)% of needed quorum", output)),
            "pages_done": len(re.findall(r"\|\s+PAGE\s*$", output, re.M)),
            "invalid_pages": output.count("flagged as invalid"),
            "problems": sorted(problems), "step_seconds": run_.step_seconds}


def clean(mxl: bytes) -> bytes:
    root = _archived_score(mxl)
    _drop_noteless_parts(root)
    _name_default_parts(root)
    _fill_absent_bars(root)
    for note in root.iter("note"):
        if note.find("chord") is not None:
            for beam in note.findall("beam"):
                note.remove(beam)
    if root.find(".//barline/repeat") is None:
        for measure in root.iter("measure"):
            for barline in measure.findall("barline"):
                endings = barline.findall("ending")
                for ending in endings:
                    barline.remove(ending)
                if endings and len(barline) == 0:
                    measure.remove(barline)
    for part in root.iter("part"):
        one_division(part)
        _drop_restated_signs(part)
        open_lines, unclosed = {}, []
        for measure in part.iter("measure"):
            for direction in _octave_shifts_in_time_order(measure):
                shift = direction.find("direction-type/octave-shift")
                number = shift.get("number", "1")
                if shift.get("type") == "stop":
                    open_lines.pop(number, None)
                elif shift.get("type") != "continue":
                    if number in open_lines:
                        unclosed.append(open_lines[number])
                    open_lines[number] = (measure, direction)
        for measure, direction in unclosed + list(open_lines.values()):
            measure.remove(direction)
    _share_numbers_of_split_bars(root)
    _drop_fingering(root)
    _drop_right_hand_fingering(root)
    _keep_meaningful_text(root)
    _lyrics_to_directions(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _fill_absent_bars(root: ET.Element) -> None:
    parts = root.findall("part")
    for part in parts:
        others = [other for other in parts if other is not part]
        if not others:
            return
        held = set.intersection(*({bar.get("number") for bar in other.findall("measure")} for other in others))
        beside = [bar for bar in others[0].findall("measure") if bar.get("number") in held]
        bars = part.findall("measure")
        own = {bar.get("number"): bar for bar in bars}
        if (len(own) < len(bars) or not held - own.keys() or not _same_columns(own, others)
                or [bar.get("number") for bar in bars] != [bar.get("number") for bar in beside if bar.get("number") in own]):
            continue
        filled = []
        unit = _opening_divisions(part)
        reference = others[0].findall("measure")
        for bar, (beside_unit, meter) in zip(reference, _in_force(reference, _opening_divisions(others[0]))):
            if bar.get("number") in own:
                filled.append(own[bar.get("number")])
                unit = int(filled[-1].findtext("attributes/divisions") or unit or 0) or None
            elif bar.get("number") in held:
                if unit is None or beside_unit is None:
                    break
                filled.append(_silent_bar_in_unit(bar, unit, beside_unit, meter, None if filled else part.find("measure/attributes/clef")))
        else:
            for bar in bars:
                part.remove(bar)
            part.extend(filled)


def _silent_bar_in_unit(beside: ET.Element, unit: int, beside_unit: int, meter: tuple[int, int] | None,
                        clef: ET.Element | None) -> ET.Element:
    bar = _silent_bar(beside, beside_unit, meter)
    bar.find("note/duration").text = str(int(bar.findtext("note/duration")) * unit // beside_unit)
    attributes = bar.find("attributes")
    for divisions in attributes.findall("divisions"):
        attributes.remove(divisions)
    attributes.insert(0, ET.Element("divisions"))
    attributes[0].text = str(unit)
    if clef is not None:
        attributes.append(copy.deepcopy(clef))
    return bar


def _same_columns(own: dict[str, ET.Element], others: list[ET.Element]) -> bool:
    pairs = [(float(own[bar.get("number")].get("width")), float(bar.get("width"))) for other in others for bar in other.findall("measure")
             if bar.get("number") in own and bar.get("width") and own[bar.get("number")].get("width")]
    return bool(pairs) and all(abs(width - other) <= SAME_BAR_WIDTH * other for width, other in pairs)


def _opening_divisions(part: ET.Element) -> int | None:
    opening = []
    for bar in part.findall("measure"):
        if bar.find("attributes/divisions") is not None:
            break
        opening.append(bar)
    if not opening:
        return int(part.findtext("measure/attributes/divisions"))
    units = {Fraction(note.findtext("duration")) / NOTE_TYPE_LENGTH[note.findtext("type")]
             for bar in opening for note in bar.iter("note")
             if note.findtext("type") in NOTE_TYPE_LENGTH and note.findtext("duration") and note.find("dot") is None
             and note.find("time-modification") is None and note.find("grace") is None}
    return int(units.pop()) if len(units) == 1 and next(iter(units)).denominator == 1 else None


def _drop_noteless_parts(root: ET.Element) -> None:
    noteless = [part for part in root.findall("part") if all(note.find("rest") is not None for note in part.iter("note"))]
    if len(noteless) == len(root.findall("part")):
        return
    part_list = root.find("part-list")
    for part in noteless:
        root.remove(part)
        part_list.remove(part_list.find(f"score-part[@id='{part.get('id')}']"))
    for numbering in root.find("part").iter("measure-numbering"):
        numbering.text = "system"


def _name_default_parts(root: ET.Element) -> None:
    listed = root.findall("part-list/score-part")
    unnamed = [part for part in listed if part.findtext("part-name") in DEFAULT_PART_NAMES]
    if not unnamed:
        return
    heading = " / ".join(" ".join(words.text or "" for words in credit.findall("credit-words"))
                         for credit in root.findall("credit") if credit.get("page", "1") == "1")
    named = _instruments_named(heading) if len(listed) == 1 else set()
    for part in unnamed:
        part.find("part-name").text = next(iter(named)) if len(named) == 1 else ""
        for abbreviation in part.findall("part-abbreviation"):
            part.remove(abbreviation)


def _instruments_named(text: str) -> set[str]:
    words = re.findall(r"[^\W\d_]+", text.lower())
    found = set()
    for name in INSTRUMENT_NAMES:
        wanted = name.lower().split()
        for start in range(len(words) - len(wanted) + 1):
            seen = words[start:start + len(wanted)]
            if seen == wanted or (len(wanted) > 1 and seen[0] == wanted[0]
                                  and difflib.SequenceMatcher(None, " ".join(seen), name.lower()).ratio() >= 0.8):
                found.add(name)
    return found


def _drop_fingering(root: ET.Element) -> None:
    for note in root.iter("note"):
        for notations in note.findall("notations"):
            for technical in notations.findall("technical"):
                for fingering in technical.findall("fingering"):
                    technical.remove(fingering)
                if len(technical) == 0:
                    notations.remove(technical)
            if len(notations) == 0:
                note.remove(notations)


def _drop_right_hand_fingering(root: ET.Element) -> None:
    marks = [(kind, words) for kind in root.iter("direction-type") for words in kind.findall("words")
             if _right_hand((words.text or "").strip())]
    if sum((words.text or "").strip() != "p" for _, words in marks) < RIGHT_HAND_MARKS:
        return
    for kind, words in marks:
        kind.remove(words)
    for parent in root.iter():
        for dynamics in parent.findall("dynamics"):
            if [child.tag for child in dynamics] == ["p"]:
                parent.remove(dynamics)
    for note in root.iter("note"):
        for lyric in note.findall("lyric"):
            if _right_hand((lyric.findtext("text") or "").strip().lower()):
                note.remove(lyric)


def _right_hand(text: str) -> bool:
    return bool(_RIGHT_HAND.match(text)) and (text == "p" or not _DYNAMIC.match(text))


def _share_numbers_of_split_bars(root: ET.Element, unnumbered_lines: set[int] = frozenset()) -> None:
    parts = root.findall("part")
    divisions = [int(part.findtext("measure/attributes/divisions") or 1) for part in parts]
    shift, full, before, pickup = 0, None, None, None
    for position, bars in enumerate(zip(*(part.findall("measure") for part in parts))):
        full = _full_bar(bars[0]) or full
        length = max(Fraction(_bar_length(bar), each) for bar, each in zip(bars, divisions))
        if shift:
            for bar in bars:
                _shift_number(bar, -shift)
        pickup = length if position == 0 else pickup
        if before is not None and _second_half(before, (bars, length, full), position in unnumbered_lines and length == pickup):
            for bar in bars:
                bar.set("number", "X" + before[0][0].get("number"))
                bar.set("implicit", "yes")
            shift += 1
        before = (bars, length, full)


def _shift_number(bar: ET.Element, offset: int) -> None:
    bar.set("number", re.sub(r"\d+", lambda number: str(int(number.group()) + offset), bar.get("number"), count=1))


def number_packed_pickup(score: bytes) -> bytes | None:
    root = ET.fromstring(score)
    parts = root.findall("part")
    opening = list(zip(*(part.findall("measure") for part in parts)))[:3]
    if (len(opening) < 3 or opening[0][0].get("number") != "1" or opening[0][0].get("implicit") == "yes"
            or has_fact(root, NUMBERED_AS_PRINTED)):
        return None
    divisions = [int(part.findtext("measure/attributes/divisions") or 1) for part in parts]
    missing, full = [], None
    for bars in opening:
        full = _full_bar(bars[0]) or full
        if full is None:
            return None
        missing.append(full - max(Fraction(_bar_length(bar), each) for bar, each in zip(bars, divisions)))
    short_then_full = TOLERANCE < missing[0] < full and all(abs(length) <= TOLERANCE for length in missing[1:])
    room = _notes_spread if _notes_spread(opening[0]) > SAME_TIME_APART else _room_from_first_note_or_rest
    taken, *next_taken = map(room, opening)
    if not short_then_full or not 0 < taken < PICKUP_SPREAD * min(next_taken):
        return None
    for part in parts:
        for bar in part.findall("measure"):
            _shift_number(bar, -1)
        part.find("measure").set("implicit", "yes")
    return with_fact(ET.tostring(root), ASSUMED_PICKUP)


def numbered_as_printed(score: bytes, printed: dict[int, int]) -> bytes:
    root = ET.fromstring(score)
    parts = [part.findall("measure") for part in root.findall("part")]
    lines = [bar for bar, measure in enumerate(parts[0]) if bar and printed_numbers.starts_a_line(measure)]
    counted = [bar.get("number") for bar in parts[0]]
    _share_numbers_of_split_bars(root, set(lines) - set(printed))
    opening = [bars[0] for bars in parts]
    full = _full_bar(opening[0])
    length = max(Fraction(_bar_length(bar), int(bar.findtext("attributes/divisions") or 1)) for bar in opening)
    silent = {position for position, bars in enumerate(zip(*parts)) if all(bar.find("note/pitch") is None for bar in bars)}
    shared = [bar.get("number") for bar in parts[0]]
    names = printed_numbers.as_printed(shared, printed, lines[0] if lines else len(shared), full is not None and length < full, silent)
    if names is None:
        return score if shared == counted else ET.tostring(root, encoding="utf-8", xml_declaration=True)
    for bars in parts:
        for bar, name in zip(bars, names):
            bar.set("number", name)
        if names[0] == "0":
            bars[0].set("implicit", "yes")
    return with_fact(ET.tostring(root), NUMBERED_AS_PRINTED)


def with_fact(score: bytes, fact: str) -> bytes:
    root = ET.fromstring(score)
    identification = root.find("identification")
    if identification is None:
        identification = ET.Element("identification")
        root.insert(list(root).index(root.find("part-list")), identification)
    details = identification.find("miscellaneous")
    if details is None:
        details = ET.SubElement(identification, "miscellaneous")
    ET.SubElement(details, "miscellaneous-field", name=fact)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def without_fact(root: ET.Element, fact: str) -> None:
    for details in root.findall("identification/miscellaneous"):
        for told in details.findall(f"miscellaneous-field[@name='{fact}']"):
            details.remove(told)


def guessed_times(root: ET.Element) -> list[ET.Element]:
    return [sign for sign in root.iter("time") if sign.get("id", "").startswith(GUESSED_TIME)]


def has_fact(root: ET.Element, fact: str) -> bool:
    return root.find(f"identification/miscellaneous/miscellaneous-field[@name='{fact}']") is not None


def _places(bars: tuple[ET.Element, ...], kind: str) -> list[float]:
    return [float(note.get("default-x")) for bar in bars for note in bar.findall("note")
            if note.find(kind) is not None and note.find("grace") is None and note.get("default-x")]


def _notes_spread(bars: tuple[ET.Element, ...]) -> float:
    places = _places(bars, "pitch")
    return max(places) - min(places) if places else 0


def _room_from_first_note_or_rest(bars: tuple[ET.Element, ...]) -> float:
    notes = _places(bars, "pitch")
    return max(float(bar.get("width") or 0) for bar in bars) - min(notes + _places(bars, "rest")) if notes else 0


def _second_half(before: tuple, after: tuple, turns_the_line: bool) -> bool:
    bars, length, full = before
    later_bars, later_length, later_full = after
    label, later_label = bars[0].get("number", ""), later_bars[0].get("number", "")
    barlines = [barline for bar in bars for barline in bar.findall("barline") if barline.get("location", "right") == "right"]
    barlines += [barline for bar in later_bars for barline in bar.findall("barline") if barline.get("location") == "left"]
    return (full is not None and later_full == full and 0 < length < full and 0 < later_length < full
            and length + later_length == full
            and label.isdigit() and label != "0" and later_label.isdigit() and later_label != label
            and later_bars[0].get("implicit") != "yes"
            and (turns_the_line
                 or any(barline.find("repeat") is not None or barline.findtext("bar-style") in DOUBLE_BARS for barline in barlines)))


def _octave_shifts_in_time_order(measure: ET.Element) -> list[ET.Element]:
    timed, cursor = [], 0
    for element in list(measure):
        if element.tag == "direction" and element.find("direction-type/octave-shift") is not None:
            timed.append((cursor, len(timed), element))
            measure.remove(element)
        else:
            cursor += _advance(element)
    timed.sort(key=lambda item: item[:2])
    cursor, position, ordered = 0, 0, []
    for offset, _, direction in timed:
        while position < len(measure) and (cursor < offset or measure[position].tag in ("attributes", "print")):
            cursor += _advance(measure[position])
            position += 1
        measure.insert(position, direction)
        position += 1
        ordered.append(direction)
    return ordered


def _advance(element: ET.Element) -> int:
    if element.tag == "backup":
        return -int(element.findtext("duration"))
    if element.tag == "forward":
        return int(element.findtext("duration"))
    if element.tag == "note" and element.find("chord") is None and element.find("grace") is None:
        return int(element.findtext("duration") or 0)
    return 0


def _drop_restated_signs(part: ET.Element) -> None:
    for tag in ("key", "clef", "time"):
        whole, per_staff = None, {}
        for measure in part.iter("measure"):
            for attributes in measure.findall("attributes"):
                for sign in attributes.findall(tag):
                    state = _meaning(sign)
                    staff = sign.get("number", "1" if tag == "clef" else None)
                    if staff is None:
                        restated = whole == state and all(other == state for other in per_staff.values())
                        whole, per_staff = state, {number: state for number in per_staff}
                    else:
                        restated = per_staff.get(staff, whole) == state
                        per_staff[staff] = state
                    if restated and (tag != "time" or sign.get("id", "").startswith(CARRIED_TIME)):
                        attributes.remove(sign)
                if len(attributes) == 0:
                    measure.remove(attributes)


def _meaning(sign: ET.Element, ignored: tuple = ("number", "id")) -> tuple:
    return (sign.tag, (sign.text or "").strip(), sorted((name, value) for name, value in sign.attrib.items() if name not in ignored),
            [_meaning(child, ()) for child in sign])


