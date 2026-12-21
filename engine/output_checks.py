from __future__ import annotations

import functools
import logging
import re
import statistics
import xml.etree.ElementTree as ET

from engine.overlay import S, Box, PageLayout
from engine.render import PAPER
from engine.score import pitch_class, read_key

log = logging.getLogger(__name__)
SYSTEM_INSIDE_PAGE = "every system lies inside its page"
PAGE_WITHIN_PAPER = "every page is within paper size"
LABEL_INSIDE_PAGE = "every label lies inside its page"
MARKS_FIT = "every mark above the staff fits its room and its page"
TEXTS_APART = "no label overlaps another text"
BAR_LINES_CLEAR_OF_LABELS = "no bar line runs through a label"
STAFF_LINES_IN_EVERY_BAR = "every bar has its staff lines"
NOTES_NOT_CRUSHED = "no notes crushed together"
NO_JUNK_TEXT = "no junk text"
ANALYSIS_DRAWN = "at least one analysis mark is drawn"
DOWNLOAD_READS_BACK = "the {kind} download reads back"
READING_HAS_NOTES = "a reading has pitched notes"
READING_PAGES = "a reading has at most twice the pages read"
KEYS_READ = "every key in the analysis can be read"
ROMANTEXT_BEAT = re.compile(r"(?:^|\s)b[\d.]+(?=\s)")
CARD_SHEETS = 2.0
LABELS_SHARE = 0.25
CRUSHED_GAP = 1.0
COLUMNS_TO_JUDGE = 8
CRUSHED_BARS = 2
JUNK = re.compile(r"-?\d{7,}")


def only_logs(check):
    @functools.wraps(check)
    def checked(*args) -> None:
        try:
            check(*args)
        except Exception as error:
            log.warning("output check not run: %s (%s)", check.__name__, type(error).__name__)

    return checked


def page_frame(layout: PageLayout) -> tuple[float, float, float]:
    _, shift, height = _frame(layout)[1:]
    return shift, 0.0, height


def _frame(layout: PageLayout) -> tuple[float, float, float, float]:
    inner = next(element for element in layout.root.iter() if element.get("class") == "definition-scale")
    width, height = map(float, inner.get("viewBox").split()[2:])
    offset = re.search(r"translate\(([-\d.]+),\s*([-\d.]+)\)", layout.canvas.get("transform", ""))
    return width, (float(offset[1]) if offset else 0.0), (float(offset[2]) if offset else 0.0), height


def tallest_system(layouts: list[PageLayout]) -> float:
    return max((system.bottom() - system.top() for layout in layouts for system in layout.systems), default=0.0)


def systems_off_the_page(layouts: list[PageLayout]) -> list[int]:
    off = []
    for number, layout in enumerate(layouts, 1):
        shift, top, height = page_frame(layout)
        if any(system.top() + shift < top or system.bottom() + shift > height for system in layout.systems):
            off.append(number)
    return off


def _pages(layouts: list[PageLayout], broken) -> list[int]:
    return [number for number, layout in enumerate(layouts, 1) if broken(layout)]


def _too_tall(sheets: float):
    def broken(layout: PageLayout) -> bool:
        width, _, _, height = _frame(layout)
        return height > width * PAPER[1] / PAPER[0] * sheets * 1.01
    return broken


def marks_unfitted(layout: PageLayout) -> bool:
    width, left, top, height = _frame(layout)
    marks = layout.level_marks
    return (layout.marks_above_room()
            or any(_overlap(box, text) for _, _, box in marks for texts in layout.score_texts.values() for text in texts)
            or any(_overlap(box, other_box) for number, (mark, _, box) in enumerate(marks) for other, _, other_box in marks[number + 1:] if mark != other)
            or any(box.x + left < 0 or box.right + left > width or box.y + top < 0 or box.bottom + top > height for _, _, box in layout.level_marks))


def _label_outside(layout: PageLayout) -> bool:
    width, left, top, height = _frame(layout)
    return any(box.x + left < 0 or box.right + left > width or box.y + top < 0 or box.bottom + top > height for _, box in layout.texts)


def _overlap(a: Box, b: Box) -> float:
    across = min(a.right, b.right) - max(a.x, b.x)
    down = min(a.bottom, b.bottom) - max(a.y, b.y)
    return across * down if across > 0 and down > 0 else 0.0


def _one_mark(layout: PageLayout, a: Box, b: Box) -> bool:
    return any(_inside(a, mark) and _inside(b, mark) for _, mark in layout.harmony_labels)


def _inside(box: Box, mark: Box) -> bool:
    return mark.x - 1 <= box.x and box.right <= mark.right + 1 and mark.y - 1 <= box.y and box.bottom <= mark.bottom + 1


def _texts_meet(layout: PageLayout) -> bool:
    labels = [box for _, box in layout.texts]
    words = [box for system in layout.systems for box in system.words]
    return (any(_overlap(a, b) > LABELS_SHARE * min(a.width * a.height, b.width * b.height) and not _one_mark(layout, a, b)
                for number, a in enumerate(labels) for b in labels[number + 1 :])
            or any(_overlap(label, word) > 0 for label in labels for word in words))


def _bar_line_through_a_label(layout: PageLayout) -> bool:
    return any(box.x < x < box.right and top < box.bottom and bottom > box.y for _, box in layout.texts for x, top, bottom in layout.bar_lines())


def _bar_without_lines(layout: PageLayout) -> bool:
    for system in layout.canvas.iter(f"{S}g"):
        if "system" not in system.get("class", "").split():
            continue
        lined: dict[str, set[str]] = {}
        measures = [measure for measure in system.iter(f"{S}g") if "measure" in measure.get("class", "").split()]
        for measure in measures:
            for staff in measure:
                if staff.tag == f"{S}g" and "staff" in staff.get("class", "").split():
                    drawn = staff.get("visibility") != "hidden" and any(child.tag == f"{S}path" for child in staff)
                    lined.setdefault(staff.get("data-n"), set()).update([measure.get("id")] if drawn else [])
        if any(bars and len(bars) < len(measures) for bars in lined.values()):
            return True
    return False


def note_spacing(layout: PageLayout) -> list[float]:
    spacing = []
    for system in layout.systems:
        width = statistics.median(head.width for head in system.heads) if system.heads else 0.0
        by_staff: dict[int, list[float]] = {}
        for head in system.heads:
            by_staff.setdefault(layout.staff_of.get(id(head), 0), []).append(head.x)
        gaps = []
        for xs in map(sorted, by_staff.values()):
            columns = [x for number, x in enumerate(xs) if not number or x - xs[number - 1] > width * 0.3]
            if len(columns) >= COLUMNS_TO_JUDGE:
                gaps.append(statistics.median(b - a for a, b in zip(columns, columns[1:])) / width)
        if gaps and len(system.measures) >= CRUSHED_BARS:
            spacing.append(min(gaps))
    return spacing


def crushed(layout: PageLayout) -> bool:
    return any(gap < CRUSHED_GAP for gap in note_spacing(layout))


def _junk(layout: PageLayout) -> bool:
    return any(JUNK.search(element.text or "") for element in layout.canvas.iter() if element.tag in (f"{S}text", f"{S}tspan"))


@only_logs
def check_drawing(layouts: list[PageLayout], output: str, analysed: bool) -> None:
    for rule, broken in ((PAGE_WITHIN_PAPER, _too_tall(1.0 if output == "PDF" else CARD_SHEETS)), (LABEL_INSIDE_PAGE, _label_outside),
                         (TEXTS_APART, _texts_meet), (BAR_LINES_CLEAR_OF_LABELS, _bar_line_through_a_label), (STAFF_LINES_IN_EVERY_BAR, _bar_without_lines), (NOTES_NOT_CRUSHED, crushed),
                         (NO_JUNK_TEXT, _junk)):
        report(rule, _pages(layouts, broken), output)
    if analysed and not any(layout.harmony_labels or any(kind != "callout" for kind, _ in layout.shown) for layout in layouts):
        report(ANALYSIS_DRAWN, list(range(1, len(layouts) + 1)), output)


def download_reads_back(kind: str, data: bytes) -> bool:
    from music21 import converter, midi

    try:
        if kind == "MIDI":
            midi_file = midi.MidiFile()
            midi_file.readstr(data)
            return bool(midi_file.tracks)
        if kind == "MusicXML":
            return bool(converter.parseData(data.decode(), format="musicxml").recurse().notes)
        text = data.decode()
        numerals = list(converter.parseData(text, format="romantext").recurse().getElementsByClass("RomanNumeral"))
        heard = {(numeral.key.tonic.pitchClass, numeral.key.mode == "minor") for numeral in numerals if numeral.key}
        return bool(numerals) and all(key and (pitch_class(key), key[0].islower()) in heard for key in romantext_keys(text))
    except Exception:
        return False


def romantext_keys(text: str) -> list[str | None]:
    bars = (re.match(r"m\d\S*(.*)", line) for line in text.splitlines())
    return [read_key(chord.rsplit(":", 1)[0]) for bar in bars if bar for chord in ROMANTEXT_BEAT.split(bar[1]) if ":" in chord]


@only_logs
def check_download(kind: str, data: bytes) -> None:
    report(DOWNLOAD_READS_BACK.format(kind=kind), [] if download_reads_back(kind, data) else [1])


@only_logs
def check_keys(written: list[str]) -> None:
    report(KEYS_READ, [] if all(map(read_key, written)) else [1])


@only_logs
def check_reading(musicxml: bytes, pages_read: int, pages_engraved: int) -> None:
    pitched = sum(1 for note in ET.fromstring(musicxml).iter("note") if note.find("pitch") is not None)
    report(READING_HAS_NOTES, [] if pitched else [1])
    report(READING_PAGES, list(range(2 * pages_read + 1, pages_engraved + 1)))


def report(rule: str, pages: list[int], output: str = "") -> None:
    if pages:
        log.warning("output check failed: %s (%spages %s)", rule, f"{output} " if output else "", ", ".join(map(str, pages)))


def recheck(rule: str, page: int, confirmed: bool) -> None:
    log.warning("output check on a second reading: %s (page %s) %s", rule, page, "confirmed" if confirmed else "changed")


def not_run(rule: str, pages: list[int], why: str = "") -> None:
    if pages:
        log.warning("output check not run: %s (pages %s)%s", rule, ", ".join(map(str, pages)), f": {why}" if why else "")


def not_judged(page: int, why: str | None) -> None:
    if why:
        log.warning("output check left page %s unjudged: %s", page, why)
