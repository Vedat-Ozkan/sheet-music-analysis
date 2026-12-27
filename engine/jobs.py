from __future__ import annotations

import hashlib
import re
import time
import traceback
import xml.etree.ElementTree as ET
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction

from engine import correct, label_fit, ledger, midi_score, output_checks, part_writing, reduce
from engine.draft import add_timing
from engine import notes as note_list
from engine import read_pdf as pdf_reader
from engine.annotate import by_number, leave_out_rejected, render
from engine.annotations import AnnotationList
from engine.check_analysis import ClarificationNeeded, student_labels
from engine.check_analysis import as_text as student_check
from engine.chord_count import as_text as chord_count
from engine.comparison import Label
from engine.correct import as_meant, bars_asked_for, bars_to_edit, part_meant
from engine.export import export_midi, export_musicxml, export_romantext
from engine.from_notes import HandIn, hand_in
from engine.notes import decode
from engine.performance import marked_index, performance_text
from engine.piano import is_for_solo_piano
from engine.render import Engraving, load_toolkit, read_by_homr, require_notes, score_index, xml_text
from engine.score import ScoreIndex
from engine.verovio_workers import add_to_the_call

__all__ = ["as_meant", "bars_asked_for", "bars_of_misfits", "bars_to_edit", "checks", "checks_of_notes", "chord_count", "correction", "corrections_moved", "decode", "draft", "draw",
           "export_musicxml", "hand_in", "marked_index", "midi", "music", "part_meant", "performance_text", "reading_card", "review", "romantext",
           "score_index", "shaded_after", "worksheet"]
CARD_PAGES = 2
MOSTLY_DOUBTFUL = 0.5


@dataclass
class Draft:
    code: str
    parts: int
    later_part: bool
    measures: str
    beats: dict[str, Fraction]
    by_homr: bool
    assumed_from_midi: list[str] | None
    doubtful: str
    notes: str
    texts: dict[str, str]


@dataclass
class Drawing:
    annotations: AnnotationList
    problems: list[str]
    already_for_piano: bool
    marked: bool
    page_count: int
    callouts: list[int]
    spanned_bars: set[int]
    shaded_on_card: list[int]
    key_drawn: bool
    png: bytes = b""
    image: bytes = b""
    pdf: bytes = b""
    unshaded: bytes = b""


@dataclass
class ReadingCard:
    score: bytes
    renumbered: bool
    notice: str
    measures: str
    bars: int
    shaded: list[int]
    shaded_names: list[int | str]
    on_card: list[int | str]
    page_count: int
    image: bytes
    pdf: bytes
    pages: list[bytes]


@contextmanager
def timed(name: str):
    started = time.perf_counter()
    try:
        yield
    finally:
        add_timing(name, time.perf_counter() - started)


PART_ID = re.compile(r"(\w+)X(\d+[A-Z]*)X(\d+[A-Z]*)X[0-9A-F]{4}")


def id_for(code: str, part: tuple[str, str] | None) -> str:
    if part is None:
        return code
    bars = f"{code}X{part[0]}X{part[1]}".upper()
    return f"{bars}X{hashlib.sha256(bars.encode()).hexdigest()[:4]}".upper()


def score_and_part(score_id: str) -> tuple[str, tuple[str, str] | None]:
    given = re.sub(r"[^A-Za-z0-9]", "", score_id).upper()
    if found := PART_ID.fullmatch(given):
        part = found[2].lower(), found[3].lower()
        if id_for(found[1], part) == given:
            return found[1], part
    return given, None


def fits_an_id(part: tuple[str, str]) -> bool:
    return score_and_part(id_for("0", part))[1] == part


def doubtful_reading(score: bytes, index: ScoreIndex, shaded: int, clean: bool = False) -> str:
    bars = len(index.measures)
    if not shaded or shaded < MOSTLY_DOUBTFUL * bars:
        return ""
    why = ("they may be misread" if read_by_homr(xml_text(score)) else
           "their beats don't add up, notes are missing, or notes that should line up don't")
    return (f"\"Much of this reading is doubtful: {shaded} of its {bars} bars are shaded because {why}."
            + ("\"" if clean else " The analysis may be wrong in those bars.\""))


def music(score: bytes) -> bytes:
    require_notes(score)
    return note_list.encode(marked_index(score)).encode()


def bars_of_misfits(index: ScoreIndex, annotations: AnnotationList, bars: set[int], view: str) -> tuple[set[int], list[str]]:
    if view not in ("all", "harmony") or annotations.style == "figured_bass":
        return set(), []
    _, fitting, nowhere = leave_out_rejected(lambda kept: None, annotations, lambda given: by_number(given, index))
    return label_fit.bars_of_misfits(index, fitting, bars), nowhere


def sections(makers: dict[str, Callable[[], str]]) -> dict[str, str]:
    texts = {}
    for name, make in makers.items():
        try:
            texts[name] = make()
        except ClarificationNeeded:
            raise
        except Exception as error:
            texts[name] = ""
            add_to_the_call(outcome="degraded", section_error=f"{name}: {type(error).__name__}", stack_trace=traceback.format_exc())
    return texts


def checks(index: ScoreIndex, measures: tuple[int, int] | None = None, student: list[Label] | None = None) -> dict[str, str]:
    return sections({"part_writing": lambda: part_writing.as_text(index, None, *(measures or (None, None))),
                     "student_check": lambda: student_check(student, index) if student else ""})


def checks_of_notes(notes: str, student_analysis: str | None) -> dict[str, str]:
    with timed("parse"):
        index = decode(notes)
        student = student_labels(student_analysis, None, index) if student_analysis else None
    with timed("build"):
        return checks(index, None, student)


def draft(score: bytes, code: str, named: tuple[str, str] | None, student_analysis: str | None = None, whole: bool = False,
          shaded: int = 0) -> Draft:
    with timed("parse"):
        mei = load_toolkit(score).getMEI()
        index = ScoreIndex(mei)
    with timed("build"):
        if not (named or whole or student_analysis):
            first_part = reduce.first_part(index.measures)
            if len(first_part) < len(index.measures) and fits_an_id(reduce.span(first_part)):
                named = reduce.span(first_part)
                code = id_for(code, named)
        _, part = score_and_part(code)
        spans = [reduce.span(some) for some in reduce.parts(index.measures)] if part else []
        first, last = index.numbers(named) or (None, None)
        texts = sections({
            "part_writing": lambda: part_writing.as_text(index, None, first, last),
            "ledger": lambda: ledger.as_text(mei, index, first, last),
            "student_check": lambda: student_check(student_labels(student_analysis, score, index), index) if student_analysis else ""})
        text = xml_text(score)
        return Draft(code, len(spans), bool(part) and part[0] != spans[0][0], index.name_span,
                     {bar.meter: bar.beat_length for bar in index.select(first, last)}, read_by_homr(text), midi_score.assumed_in(text),
                     doubtful_reading(score, index, shaded), reduce.as_text(index, first, last), texts)


def card_image(engraving: Engraving) -> bytes:
    return engraving.png(1, width=1400, colors=256, pages=CARD_PAGES)


def draw(score: bytes, annotations: AnnotationList, index: ScoreIndex, measures: tuple[int, int] | None, view: str,
         piano: bool, shaded: list[int]) -> Drawing:
    already_for_piano = piano and is_for_solo_piano(score)
    engraving, annotations, problems = leave_out_rejected(
        lambda kept: render(score, kept, measures=measures, view=view, piano=piano and not already_for_piano, shaded_bars=shaded, key=True, preview_pages=CARD_PAGES),
        annotations, lambda given: by_number(given, index))
    preview = engraving.preview
    drawing = Drawing(annotations, problems, already_for_piano, engraving.marked, engraving.page_count, engraving.callouts, engraving.spanned_bars,
                      engraving.shaded_on_preview, preview.key_drawn)
    if view == "clean" or engraving.marked:
        drawing.png, drawing.image, drawing.pdf = preview.png(1, pages=CARD_PAGES), card_image(preview), engraving.pdf()
        drawing.unshaded = card_image(engraving.unshaded) if engraving.unshaded else b""
    return drawing


def romantext(score: bytes, analysis: dict, measures: tuple[int, int] | None) -> bytes | None:
    if text := export_romantext(score, analysis, measures):
        output_checks.check_download("RomanText", text)
    return text


def midi(score: bytes, measures: tuple[int, int] | None) -> bytes:
    data = export_midi(score, measures)
    output_checks.check_download("MIDI", data)
    return data


def worksheet(score: bytes, measures: tuple[int, int] | None, piano: bool) -> bytes:
    return render(score, AnnotationList(annotations=[]), measures=measures, piano=piano).pdf()


def reading_card(score: bytes, reading: dict, photo: bool, opening: str) -> ReadingCard:
    renumbered = pdf_reader.number_packed_pickup(score)
    score = pdf_reader.without_slurs(renumbered or score)
    spots = pdf_reader.problem_spots(score)
    index = score_index(score)

    def names(bars: list[int]) -> list[int | str]:
        return [index.measure(bar).printed for bar in bars]

    to_shade = pdf_reader.shaded_bars(score, spots[0])
    printed = render(score, AnnotationList(annotations=[]), shaded_bars=to_shade, key=True)
    output_checks.check_reading(score, reading["pages"], printed.page_count)
    shown = pdf_reader.preview(score, spots=spots, preview_pages=CARD_PAGES)
    notice = pdf_reader.notice(score, reading["scan"] and not photo, reading["skipped"], (names(spots[0]), spots[1]),
                               reading.get("low_resolution", False), opening=opening, late=reading.get("late", []))
    with ThreadPoolExecutor(4) as pool:
        image, pdf = pool.submit(card_image, shown), pool.submit(printed.pdf)
        pages = list(pool.map(shown.png, range(1, min(shown.page_count, CARD_PAGES) + 1)))
        return ReadingCard(score, bool(renumbered), notice, index.name_span, len(index.measures), to_shade, names(to_shade), names(shown.shaded_on_preview),
                           shown.page_count, image.result(), pdf.result(), pages)


def correction(before: bytes, replacement_bars: str, part: str | None) -> tuple[bytes, list[str]]:
    return correct.replace_bars(before, replacement_bars, part=part), correct.not_applied(before, replacement_bars, part=part)


def part_names(score: bytes) -> dict[str, str]:
    return {part.get("id").casefold(): part.findtext("part-name", "").strip().casefold() for part in ET.fromstring(score).iter("score-part")}


def corrections_moved(corrections: list[dict], before: bytes, shown: dict[int, str], built: HandIn,
                      named: dict[int, str]) -> tuple[list[dict], list[dict]]:
    old_bars = [measure.name for measure in score_index(before).measures]
    kept_bars = sorted({bar for page in shown for bar in built.bars.get(page, [])})
    names = dict(zip(old_bars, (named[bar] for bar in kept_bars)))
    old_parts, parts = part_names(before), part_names(built.score)
    moved, without_a_place = [], []
    for made in corrections:
        part, found = made["part"], len(old_bars) == len(kept_bars)
        if part and parts != old_parts:
            part = old_parts.get(part.casefold(), part.casefold())
            found = found and bool(part) and list(parts.values()).count(part) == 1
        named_in_it = {bar.lower() for bar in re.findall(r"(?m)^\s*m(\w+)", made["bars"])}
        if found and correct.same_bars(before, made["part"], built.score, part, {bar: names[bar] for bar in named_in_it}):
            bars = re.sub(r"(?m)^(\s*m)(\w+)", lambda bar: bar[1] + names[bar[2].lower()], made["bars"])
            moved.append({"part": part, "bars": bars})
        else:
            without_a_place.append(made)
    return moved, without_a_place


def review(before: bytes, after: bytes, part: str | None) -> tuple[list[int | str], dict[int | str, str], list[bytes], list[bytes]]:
    found = correct.review_correction(before, after, part=part)
    pages = [(engraving, page) for engraving in found.engravings for page in range(1, engraving.page_count + 1)]
    return (found.changed_bars, found.notes, [engraving.png(page) for engraving, page in pages],
            [engraving.png(page, width=2800, colors=256) for engraving, page in pages])


def shaded_after(before: bytes, after: bytes, replacement_bars: str, shaded: list[int], doubted: list[int],
                 changed_bars: list[int | str]) -> tuple[set[int], set[int], set[int]]:
    replaced, index = correct.bars_named(before, replacement_bars), score_index(before)
    still_doubted = set(doubted) - (replaced & {index.bar(name).number for name in changed_bars})
    uneven = pdf_reader.shaded_bars(after, pdf_reader.problem_spots(after)[0], replaced)
    flagged = pdf_reader.shaded_bars(before, pdf_reader.problem_spots(before)[0])
    return set(uneven) - (set(flagged) - set(shaded)) | still_doubted, still_doubted, replaced
