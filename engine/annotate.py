from __future__ import annotations

import logging
import math
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from fractions import Fraction
from itertools import combinations, pairwise
from typing import TYPE_CHECKING, NamedTuple, TypeVar
from xml.sax.saxutils import escape

from engine import empty_staves, notation, rests, slurs, stacked_voices, tint
from engine.errors import UserError
from engine.annotations import Alternative, AnnotationList, Cadence, Callout, Harmony, NoteRef, NonChordTone, Phrase, Position, RangeEnd, Region, VoiceLeading
from engine.overlay import ASCENT, LABEL_PAD, S, Levels, MeasureGeometry, PageLayout, System, level_staff, levels_above, still_sounding, with_moments
from engine import output_checks
from engine.octave_lines import reach_over_every_note
from engine.render import PAPER, UNDRAWN, VEROVIO_OPTIONS, Engraving, RememberedPages, break_before, check_range, incoming_ties, load_toolkit, musicxml_text, page_in_columns, score_index
from engine.score import Measure, PositionError, ScoreIndex
from engine.tied_in import show_signs_of_notes_tied_in
from kit.note_rules import NOT_TEXT

if TYPE_CHECKING:
    from engine.comparison import Label

Drawn = TypeVar("Drawn")
ONE_PAGE_HEIGHT = 60000
UNIT = 10
PAGE_HEIGHT = round(VEROVIO_OPTIONS["pageWidth"] * PAPER[1] / PAPER[0])
SIDE_MARGIN = 50
log = logging.getLogger(__name__)
PRINT_MARGIN = 130
PRINT_RIGHT_MARGIN = 70
FOOT_MARGIN = 50
KEY_GAP = 15
PRINT_OPTIONS = {"pageHeight": PAGE_HEIGHT, "pageMarginTop": PRINT_MARGIN, "pageMarginRight": PRINT_RIGHT_MARGIN, "pageMarginBottom": PRINT_MARGIN,
                 "adjustPageHeight": False,
                 "justifyVertically": True, "justificationMaxVertical": 0.03, "justificationBraceGroup": 0.15, "justificationStaff": 0.4}
SMALLEST_PRINT = 0.9
ONE_PAGE_BARS = 32
THIN_LINE = 0.67
STRETCH_OF_BARS = 100
MOST_SQUEEZE = 1.12
MISJUDGED_LINE = 1.2
FULLEST_SUNG_LINE = 1.05
FULLEST_SHARED_LINE = 1.26
SQUEEZE_COST = 2.75
SYSTEM_GAP = 420
WIDEST_SPACING = 48
DEEPEST_FOOT = 500
HALF_SPACE = 90
SPACER_OVERLAP = {True: 0, False: 460}
POINT = 31
HYPHENS_ACROSS = 6
ABOVE_A_LINE = 110
ROOM_LINE = 390
ROOM_CORRECTIONS = 2
ROOM_LINE_SIZE = 10
ROOM_TOP_SIZE = 16
KEY_ROOM = re.compile(r'<reh\b(?=[^>]*type="analysis-room key-room").*?</reh>', flags=re.S)
TOP_ROOM = re.compile(r'<tempo\b(?=[^>]*type="analysis-room top-room")[^>]*\bstaff="(?P<staff>\d+)".*?</tempo>', flags=re.S)
ROOM_BELOW = re.compile(r'(<(?:harm|dir)\b(?=[^>]*place="below")(?=[^>]*type="analysis-room")[^>]*\bstaff=")\d+')
LABEL_ON_BEAT_1 = re.compile(r'<harm\b(?=[^>]*\btstamp="1")[^>]*\btype="analysis-room"')

LEVEL_LINE = re.compile(r"M([-\d.]+) [-\d.]+ L([-\d.]+) ")

ANNOTATED_OPTIONS = {
    "svgBoundingBoxes": True,
    "svgAdditionalAttribute": ["staff@n", "fermata@staff", "dynam@staff"],
    "adjustPageHeight": True,
    "spacingSystem": 8,
    "pageMarginTop": 230,
    "pageMarginBottom": 260,
}


class Bar(NamedTuple):
    id: str
    left: float
    right: float


class AnnotationError(UserError):
    def __init__(self, problems: list[str], rejected: set[int] | None = None):
        super().__init__("\n".join(problems))
        self.problems = problems
        self.rejected = rejected or set()

    def __reduce__(self):
        return type(self), (self.problems, self.rejected)


def by_number(annotations: AnnotationList, index: ScoreIndex) -> AnnotationList:
    problems, rejected, numbered = [], set(), []
    for number, annotation in enumerate(annotations.annotations):
        places = {}
        if any(NOT_TEXT.search(text) for text in vars(annotation).values() if isinstance(text, str)):
            problems.append(f"annotations[{number}] ({annotation.type}): it holds a control character; write only plain text")
            rejected.add(number)
        for name, place in vars(annotation).items():
            if hasattr(place, "measure"):
                try:
                    places[name] = place.model_copy(update={"measure": index.bar(place.measure).number})
                except PositionError as error:
                    problems.append(f"annotations[{number}] ({annotation.type}): {error}")
                    rejected.add(number)
        numbered.append(annotation.model_copy(update=places))
    if problems:
        raise AnnotationError(problems, rejected)
    return annotations.model_copy(update={"annotations": numbered})


def check(annotations: AnnotationList, index: ScoreIndex) -> None:
    problems, rejected = [], set()
    key = None
    for number, harmony in sorted(((number, a) for number, a in enumerate(annotations.annotations) if isinstance(a, Harmony)),
                                  key=lambda pair: (pair[1].at.measure, pair[1].at.beat)):
        key = harmony.key or key
        if annotations.style == "figured_bass":
            try:
                notation.numeral(harmony.label, key, annotations.style, 440)
            except ValueError as error:
                problems.append(f"harmony at measure {index.name_of(harmony.at.measure)} beat {harmony.at.beat}: {error}")
                rejected.add(number)
    for number, annotation in enumerate(annotations.annotations):
        try:
            if isinstance(annotation, (Harmony, Cadence, Callout)):
                index.measure(annotation.at.measure).offset_of(annotation.at.beat)
            elif isinstance(annotation, (Phrase, Region, Alternative)):
                index.measure(annotation.start.measure).offset_of(annotation.start.beat)
                end = index.measure(annotation.end.measure)
                if annotation.end.beat is not None:
                    end.offset_of(annotation.end.beat)
            elif isinstance(annotation, NonChordTone):
                index.find_note(**annotation.note.model_dump())
            elif isinstance(annotation, VoiceLeading):
                index.find_note(**annotation.from_note.model_dump())
                if annotation.to_note:
                    index.find_note(**annotation.to_note.model_dump())
        except PositionError as error:
            problems.append(f"annotations[{number}] ({annotation.type}): {error}")
            rejected.add(number)
    harmonies = [h for number, h in enumerate(annotations.annotations) if isinstance(h, Harmony) and number not in rejected]
    for number, annotation in enumerate(annotations.annotations):
        if isinstance(annotation, Alternative) and number not in rejected:
            where = lambda measure, beat: (index.measure(measure).index, beat)
            last = where(annotation.end.measure, annotation.end.beat if annotation.end.beat is not None else math.inf)
            count = sum(where(annotation.start.measure, annotation.start.beat) <= where(h.at.measure, h.at.beat) <= last
                        for h in harmonies)
            tokens = len(annotation.key_and_chords()[1].split())
            if tokens != count:
                problems.append(f"annotations[{number}] (alternative): its label has {tokens} chords but those bars have {count} "
                                "harmony labels; give one chord per harmony label, '-' where unchanged")
                rejected.add(number)
    if problems:
        raise AnnotationError(problems, rejected)


def leave_out_rejected(draw: Callable[[AnnotationList], Drawn], annotations: AnnotationList,
                       prepare: Callable[[AnnotationList], AnnotationList] = lambda given: given,
                       ) -> tuple[Drawn, AnnotationList, list[str]]:
    numbers, left_out, rounds = list(range(len(annotations.annotations))), [], 2

    def leave_out(error: AnnotationError) -> None:
        nonlocal annotations, numbers
        if not error.rejected:
            raise error
        left_out.extend(_renumbered(error, numbers).problems)
        kept = [position for position in range(len(numbers)) if position not in error.rejected]
        annotations = annotations.model_copy(update={"annotations": [annotations.annotations[i] for i in kept]})
        numbers = [numbers[i] for i in kept]

    while True:
        try:
            prepared = prepare(annotations)
        except AnnotationError as error:
            leave_out(error)
            continue
        try:
            return draw(prepared), prepared, left_out
        except AnnotationError as error:
            if not rounds:
                raise
            rounds -= 1
            leave_out(error)


def _renumbered(error: AnnotationError, numbers: list[int]) -> AnnotationError:
    return AnnotationError([re.sub(r"^annotations\[(\d+)\]", lambda match: f"annotations[{numbers[int(match[1])]}]", problem) for problem in error.problems],
                           {numbers[position] for position in error.rejected})


def render(
    score: bytes,
    annotations: AnnotationList,
    measures: tuple[int, int] | None = None,
    view: str = "all",
    role: str | None = None,
    piano: bool = False,
    student_labels: list[Label] | None = None,
    shaded_bars: list[int] | None = None,
    key: bool = False,
    preview_pages: int = 1,
) -> Engraving:
    check_range(measures)
    bar_names = None
    if piano:
        score, annotations, bar_names = _piano_version(score, annotations, measures, view, role)
    labelled_bars = {place.measure for annotation in annotations.annotations for place in vars(annotation).values() if hasattr(place, "measure")}
    labelled_bars |= {label.measure for label in student_labels or []} | set(shaded_bars or [])
    analysed = bool(annotations.annotations) or student_labels is not None
    toolkit = RememberedPages(load_toolkit(score, {**ANNOTATED_OPTIONS, **UNDRAWN}, print_pedals=not (analysed or piano), labelled_bars=labelled_bars, bar_names=bar_names))
    index = ScoreIndex(toolkit.getMEI())
    shaded_bars = [number for number in shaded_bars or [] if any(measure.number == number for measure in index.measures)]
    check(annotations, index)
    if measures:
        bars = index.select(*measures)
        annotations = _lines_between_notes_of(bars, _sections_from(bars[0], annotations, index), index)
    annotations = _over_their_closing_cadence(annotations, index, view, role)
    results = None
    if student_labels is not None:
        from engine import check_display
        results = check_display.compare(student_labels, annotations.model_dump(exclude_none=True), index)
        annotations = check_display.reserve(results)
    ties = incoming_ties(toolkit, index, measures[0]) if measures else {}
    mei = show_signs_of_notes_tied_in(toolkit.getMEI(), ties)
    leaves_out_resting_staves = 'optimize="true"' in mei
    mei, hidden = empty_staves.left_out(toolkit, mei, musicxml_text(score))
    used = empty_staves.used_staves(mei, hidden)
    levels = levels_above(annotations, index)
    for mark in annotations.annotations:
        for bar in levels.covered.get(id(mark), []):
            used[bar] |= hidden & {getattr(mark, "staff", None)}
    roomy = _with_room_reserved(mei, {bar: max(staves) for bar, staves in used.items()}, _usable(toolkit), index, annotations)
    if hidden or leaves_out_resting_staves:
        roomy = empty_staves.keep(roomy, used if hidden else empty_staves.staves_with_words(mei))
    paged = not measures or index.bars_drawn(measures) > ONE_PAGE_BARS
    toolkit.setOptions({"pageHeight": VEROVIO_OPTIONS["pageHeight"] if paged else ONE_PAGE_HEIGHT})

    def choose_lines(mei: str) -> None:
        _balance_systems(toolkit, mei, index, measures, annotations)
        if hidden:
            _room_below_the_lowest_staff(toolkit, index, measures)

    choose_lines(rests.merge(roomy, index))

    def relayout(mei: str) -> None:
        _lay_out(toolkit, mei, index, measures)

    def fit_new_page_size() -> None:
        if hidden and measures:
            relayout(toolkit.getMEI())
        else:
            toolkit.redoLayout()

    _fold_long_words(toolkit, relayout)
    stacked_voices.part(toolkit, relayout, index)
    rests.clear(toolkit, relayout, index)
    joined = slurs.untangle(toolkit, relayout)

    def page_svg(page: int) -> str:
        return reach_over_every_note(slurs.redraw(_signs_side_by_side(_words_on_the_page(page_in_columns(toolkit, page, index, ties))), *joined))

    _settle_marks(toolkit, relayout)

    def fit(output: str, layouts: list[PageLayout] | None = None) -> list[PageLayout]:
        return layouts or draw_pages() if results is not None else _fit_marks(toolkit, relayout, index, draw_pages, annotations, layouts, output)

    def draw_pages(count: int | None = None) -> list[PageLayout]:
        layouts = []
        for page in range(1, (count or toolkit.getPageCount()) + 1):
            layout = PageLayout(page_svg(page), index)
            if results is None:
                layout.draw(annotations, view, role)
            else:
                check_display.draw(layout, results, page == toolkit.getPageCount())
            layouts.append(layout)
        return layouts

    drawn = None
    if results is not None:
        _make_room_for_checks(toolkit, relayout, index, page_svg, results)
    else:
        drawn = _make_room_for_codes(toolkit, relayout, index, page_svg, annotations, view, role)
    drawn = _part_systems(toolkit, relayout, draw_pages, drawn)
    drawn = fit("card", drawn)
    output_checks.check_drawing(drawn, "card", analysed)
    marked = any(len(layout.over) for layout in drawn)
    for layout in drawn:
        tint.flag_bars(layout, index, shaded_bars)
    pages = [layout.to_svg() for layout in drawn]
    callouts = sorted({int(number) for layout in drawn for kind, number in layout.shown if kind == "callout"})
    spanned_bars = set().union(*(layout.spanned_bars for layout in drawn))
    with_key = key and results is None
    unshaded_print = view == "clean" and with_key

    print_size: dict[str, int] = {}
    key_room = 0.0
    foot = PRINT_MARGIN

    def print_at(scale: int) -> None:
        print_size.update({"pageWidth": round(VEROVIO_OPTIONS["pageWidth"] * VEROVIO_OPTIONS["scale"] / scale),
                           "pageHeight": round(PAGE_HEIGHT * VEROVIO_OPTIONS["scale"] / scale), "scale": scale})
        toolkit.setOptions(print_size)

    def shrunk_to_fit(printed: list[PageLayout]) -> bool:
        shift, _, height = output_checks.page_frame(printed[0])
        options = toolkit.getOptions()
        room = height - shift - PRINT_MARGIN * UNIT
        larger = output_checks.tallest_system(printed) / room
        if key_room:
            larger = max(larger, output_checks.tallest_system(printed[:1]) / (room - key_room))
        if larger <= 1:
            return False
        print_at(max(1, math.floor(options["scale"] / larger)))
        return True

    def print_with(lay_out=fit_new_page_size) -> list[PageLayout]:
        nonlocal foot
        toolkit.setOptions({**PRINT_OPTIONS, "pageMarginBottom": foot, **print_size})
        lay_out()
        printed = fit("PDF", _part_systems(toolkit, relayout, draw_pages, None))
        if shrunk_to_fit(printed):
            choose_lines(toolkit.getMEI())
            printed = fit("PDF", _part_systems(toolkit, relayout, draw_pages, None))
            if shrunk_to_fit(printed):
                fit_new_page_size()
                printed = fit("PDF")
        needed = min(DEEPEST_FOOT, math.ceil(output_checks.reach_of_marks_off_the_page(printed) / UNIT))
        if needed > foot:
            foot = needed
            return print_with()
        if not unshaded_print:
            for layout in printed:
                tint.flag_bars(layout, index, shaded_bars)
        return printed

    def print_pages() -> list[str]:
        nonlocal key_room
        systems = [system for layout in drawn for system in layout.systems]
        notice = page_key.misread(drawn, index, shaded_bars) if unshaded_print else ""
        guide = 0.0
        if with_key and systems:
            right = max(system.right for system in systems) - (PRINT_RIGHT_MARGIN - SIDE_MARGIN) * UNIT
            guide = page_key.height(drawn, min(system.left for system in systems), right, notice=notice)
        toolkit.setOptions(PRINT_OPTIONS)
        if guide:
            key_room = guide + (FOOT_MARGIN + KEY_GAP - PRINT_MARGIN) * UNIT
            first = page_key.first_page_with_music(drawn).systems[0].measures[0]
            relayout(_with_key_room(toolkit.getMEI(), first, key_room))
        usual = VEROVIO_OPTIONS["scale"]
        sizes = range(usual, math.ceil(usual * SMALLEST_PRINT) - 1, -1)
        before, spacing = toolkit.getMEI(), toolkit.getOptions()["spacingSystem"]

        def pages_at(size: int) -> int:
            print_at(size)
            fit_new_page_size()
            return toolkit.getPageCount()

        pages = {size: pages_at(size) for size in (sizes[-1], usual)}
        if pages[sizes[-1]] < pages[usual]:
            pages |= {size: pages_at(size) for size in sizes[1:-1]}
        laid_out = next(reversed(pages))
        size = min(pages, key=lambda size: (pages[size] / size, -size))
        print_at(size)
        printed = print_with((lambda: None) if size == laid_out else fit_new_page_size)
        if size < usual and len(printed) >= pages[usual]:
            toolkit.setOptions({"spacingSystem": spacing})
            print_at(usual)
            printed = print_with(lambda: relayout(before))
        for tries_left in range(4 if guide else -1, -1, -1):
            keyed = page_key.first_page_with_music(printed)
            keyed.lift(PRINT_MARGIN * UNIT)
            guide = page_key.height(printed, *page_key.edges(keyed), notice=notice)
            covered = page_key.covered(keyed, guide, FOOT_MARGIN * UNIT)
            if covered <= 0 or not tries_left:
                break
            if tries_left > 2 and print_size["scale"] > sizes[-1]:
                print_at(print_size["scale"] - 1)
                printed = print_with()
            else:
                key_room += covered
                printed = print_with(lambda: relayout(_with_key_room(toolkit.getMEI(), first, key_room)))
        output_checks.report(output_checks.SYSTEM_INSIDE_PAGE, output_checks.systems_off_the_page(printed), "PDF")
        output_checks.check_drawing(printed, "PDF", analysed)
        if guide:
            keyed, margin = page_key.first_page_with_music(printed), FOOT_MARGIN * UNIT
            page_key.draw(printed, keyed, page_key.largest_size(printed, keyed, margin, notice), margin, notice)
        return [layout.to_svg() for layout in printed]

    if not with_key:
        return Engraving(pages, print_pages=print_pages if results is None else None, callouts=callouts, spanned_bars=spanned_bars, marked=marked, layouts=drawn)
    from engine import page_key
    shown = drawn[:preview_pages]
    on_preview = tint.bars_on(shown, index, shaded_bars)
    preview_key = page_key.draw(shown, drawn[0], page_key.SCREEN_SIZE)
    preview = [drawn[0].to_svg(), *pages[1:]]
    unshaded = None
    if unshaded_print and (notice := page_key.misread(shown, index, shaded_bars)):
        plain = draw_pages(len(shown))
        page_key.draw(plain, page_key.first_page_with_music(plain), page_key.SCREEN_SIZE, notice=notice)
        unshaded = [layout.to_svg() for layout in plain]
    if len(drawn) == len(shown):
        return Engraving(preview, preview_svgs=preview, unshaded_svgs=unshaded, print_pages=print_pages, key_drawn=preview_key, preview_key_drawn=preview_key,
                         callouts=callouts, spanned_bars=spanned_bars, marked=marked, shaded_on_preview=on_preview, layouts=drawn)
    key_drawn = page_key.draw(drawn, drawn[0])
    return Engraving([drawn[0].to_svg(), *pages[1:]], preview_svgs=preview, unshaded_svgs=unshaded, print_pages=print_pages, key_drawn=key_drawn,
                     preview_key_drawn=preview_key, callouts=callouts, spanned_bars=spanned_bars, marked=marked, shaded_on_preview=on_preview, layouts=drawn)


def _sections_from(first: Measure, annotations: AnnotationList, index: ScoreIndex) -> AnnotationList:
    return annotations.model_copy(update={"annotations": [
        annotation.model_copy(update={"start": Position(measure=first.number)})
        if isinstance(annotation, Phrase) and annotation.label
        and index.measure(annotation.start.measure).index < first.index <= index.measure(annotation.end.measure).index
        else annotation
        for annotation in annotations.annotations]})


def _lines_between_notes_of(bars: list[Measure], annotations: AnnotationList, index: ScoreIndex) -> AnnotationList:
    drawn = {bar.index for bar in bars}
    return annotations.model_copy(update={"annotations": [
        mark for mark in annotations.annotations
        if not isinstance(mark, VoiceLeading) or all(index.measure(ref.measure).index in drawn for ref in _note_refs(mark))]})


def _over_their_closing_cadence(annotations: AnnotationList, index: ScoreIndex, view: str, role: str | None) -> AnnotationList:
    def place(position: Position | RangeEnd) -> tuple[int, Fraction]:
        measure = index.measure(position.measure)
        return measure.index, measure.offset_of(position.beat)

    brackets = [mark for mark in annotations.annotations if isinstance(mark, (Phrase, Region)) and annotations.visible(mark.type, mark, view, role)]
    begun = {place(mark.start) for mark in brackets}
    cadences = {place(mark.at) for mark in annotations.annotations if isinstance(mark, Cadence)}

    def ends_with_a_cadence(mark) -> bool:
        if not isinstance(mark, (Phrase, Region)) or mark.end.beat is None:
            return False
        end = place(mark.end)
        return end in cadences and end not in begun

    def after(end: RangeEnd) -> RangeEnd:
        measure = index.measure(end.measure)
        later = [event.onset for event in measure.events if event.pitch and not event.grace and event.onset > measure.offset_of(end.beat)]
        return RangeEnd(measure=end.measure, beat=measure.beat_of(min(later)) if later else None)

    return annotations.model_copy(update={"annotations": [
        mark.model_copy(update={"end": after(mark.end)}) if ends_with_a_cadence(mark) else mark
        for mark in annotations.annotations]})


def _make_room_for_checks(toolkit, relayout, index, page_svg, results) -> None:
    from engine import check_display

    base = toolkit.getMEI()
    lines: dict[str, int] = {}
    bottom_staff: dict[str, int] = {}
    for _ in range(6):
        needs: dict[str, int] = {}
        for page in range(1, toolkit.getPageCount() + 1):
            layout = PageLayout(page_svg(page), index)
            needs.update(check_display.draw(layout, results, page == toolkit.getPageCount()))
            bottom_staff.update({measure.id: max(measure.numbered) for measure in layout.measures.values()})
        if not needs:
            return
        for measure_id, more in needs.items():
            lines[measure_id] = lines.get(measure_id, 0) + more
        relayout(check_display.with_room(base, lines, bottom_staff))


def _make_room_for_codes(toolkit, relayout, index, page_svg, annotations, view, role) -> list[PageLayout] | None:
    if not any(isinstance(a, VoiceLeading) for a in annotations.annotations):
        return None
    base = toolkit.getMEI()
    lines: dict[tuple[str, str, int, str], int] = {}
    asked: dict[tuple[str, str, int, str], int] = {}
    gaps: dict[tuple[str, int], tuple[str, str, int, str]] = {}
    for _ in range(7):
        needs: dict[tuple[str, str, int, str], int] = {}
        layouts = []
        for page in range(1, toolkit.getPageCount() + 1):
            layout = PageLayout(page_svg(page), index)
            layout.draw(annotations, view, role)
            layouts.append(layout)
            for event, place, short, first in layout.code_room:
                measure = index.measure(event.measure)
                segment = next(segment for segment in measure.segments if segment.id == event.segment)
                need = (segment.id, f"{measure.tstamp_of(segment, event.onset):g}", event.staff, place)
                need = gaps.setdefault((segment.id, event.staff if place == "below" else event.staff - 1), need)
                more = short if need in lines else first
                needs[need] = max(needs.get(need, 0), more)
        grown = {need: more for need, more in needs.items() if asked.get(need, 0) < 4}
        given_up = [need for need in needs if asked.get(need, 0) == 4]
        if not grown and not given_up:
            return layouts
        for need, more in grown.items():
            lines[need] = lines.get(need, 0) + more
            asked[need] = asked.get(need, 0) + 1
        for need in given_up:
            lines.pop(need, None)
            asked[need] = 5
        mei = base
        for (measure_id, tstamp, staff, place), count in lines.items():
            room = f'<dir staff="{staff}" tstamp="{tstamp}" place="{place}" type="analysis-room">-{"<lb/>-" * (count - 1)}</dir>'
            mei = empty_staves.add_to_bar(mei, measure_id, room)
        relayout(mei)
    return None


def _part_systems(toolkit, relayout, draw_pages: Callable[[], list[PageLayout]], drawn: list[PageLayout] | None) -> list[PageLayout] | None:
    mei = toolkit.getMEI()
    bodies = re.findall(r'<measure\b[^>]*xml:id="([^"]+)"(.*?)</measure>', mei, flags=re.S)
    labelled = {measure for measure, body in bodies if LABEL_ON_BEAT_1.search(body)}
    sung = {(measure, int(staff)) for measure, body in bodies
            for staff, notes in re.findall(r'<staff\b[^>]*\bn="(\d+)"(.*?)</staff>', body, flags=re.S) if "<verse" in notes}
    room: dict[tuple[str, int], float] = {}
    spacing = ANNOTATED_OPTIONS["spacingSystem"]
    for _ in range(3):
        crowded, wider = {}, spacing
        drawn = drawn or draw_pages()
        for layout in drawn:
            for upper, lower in zip(layout.systems, layout.systems[1:]):
                missing = SYSTEM_GAP - (lower.top() - upper.bottom())
                if missing <= HALF_SPACE or not upper.measures or not upper.measures[0].numbered:
                    continue
                staff = max(upper.measures[0].numbered)
                if any((measure.id, staff) in sung for measure in upper.measures):
                    wider = max(wider, min(WIDEST_SPACING, spacing + math.ceil(missing / HALF_SPACE)))
                else:
                    measure = _deepest_bar(upper, [measure for measure in upper.measures if measure.id in labelled] or upper.measures)
                    crowded[measure.id, staff] = missing
        if not crowded and wider == spacing:
            break
        spacing = wider
        toolkit.setOptions({"spacingSystem": spacing})
        for place, missing in crowded.items():
            room[place] = room.get(place, SPACER_OVERLAP[place[0] in labelled]) + missing
        roomier = mei
        for (measure, staff), height in room.items():
            spacer = f'<dir staff="{staff}" tstamp="1" place="below" type="analysis-room"><rend fontsize="{math.ceil(height / POINT)}pt">-</rend></dir>'
            roomier = empty_staves.add_to_bar(roomier, measure, spacer)
        relayout(roomier)
        drawn = None
    return drawn


def _deepest_bar(system: System, measures: list[MeasureGeometry]) -> MeasureGeometry:
    def depth(measure: MeasureGeometry) -> float:
        left, right = min(box.x for box in measure.staves), max(box.right for box in measure.staves)
        return max((box.bottom for box in system.content if left <= box.x and box.right <= right), default=0.0)

    return max(measures, key=depth)


def _piano_version(score: bytes, annotations: AnnotationList, measures: tuple[int, int] | None, view: str = "all",
                   role: str | None = None) -> tuple[bytes, AnnotationList, dict[int, str]]:
    from engine import piano as piano_reduction

    original = score_index(score)
    check(annotations, original)
    numbers = list(range(len(annotations.annotations)))
    if measures:
        numbers, annotations = _within(original.select(*measures), annotations, original)
    drawn = [place for place, mark in enumerate(annotations.annotations) if not _note_refs(mark) or annotations.visible(mark.type, mark, view, role)]
    numbers, annotations = [numbers[place] for place in drawn], annotations.model_copy(update={"annotations": [annotations.annotations[place] for place in drawn]})
    refs = [ref for a in annotations.annotations for ref in _note_refs(a)]
    found = [original.find_note(**ref.model_dump()) for ref in refs]
    keep = [(ref.measure, event.onset, event.pitch, event.duration) for ref, event in zip(refs, found)]
    reduced = piano_reduction.reduce(score, measures, keep)
    index = score_index(reduced)
    moved = {}
    for ref, event in zip(refs, found):
        kept = index.sounding_as(event.pitch, ref.measure, ref.beat)
        moved[id(ref)] = ref.model_copy(update={"staff": kept and kept.staff, "pitch": kept.pitch if kept else event.pitch})
    pointed = []
    for annotation in annotations.annotations:
        if isinstance(annotation, NonChordTone):
            annotation = annotation.model_copy(update={"note": moved[id(annotation.note)]})
        elif isinstance(annotation, VoiceLeading):
            annotation = annotation.model_copy(update={"from_note": moved[id(annotation.from_note)], "to_note": moved.get(id(annotation.to_note))})
        elif isinstance(annotation, Region) and annotation.staff:
            annotation = annotation.model_copy(update={"staff": None})
        pointed.append(annotation)
    annotations = annotations.model_copy(update={"annotations": pointed})
    try:
        check(annotations, index)
    except AnnotationError as error:
        raise _renumbered(error, numbers) from error
    return reduced, annotations, {m.number: m.name for m in original.measures}


def _within(bars: list[Measure], annotations: AnnotationList, index: ScoreIndex) -> tuple[list[int], AnnotationList]:
    first, last = bars[0], bars[-1]
    kept, keys, key = {}, {}, None
    for number, harmony in sorted(((number, mark) for number, mark in enumerate(annotations.annotations) if isinstance(mark, Harmony)),
                                  key=lambda pair: (index.measure(pair[1].at.measure).index, pair[1].at.beat)):
        key = keys[number] = harmony.key or key
    for number, mark in enumerate(annotations.annotations):
        places = [index.measure(place.measure).index for place in vars(mark).values() if hasattr(place, "measure")]
        if first.index <= min(places) and max(places) <= last.index:
            kept[number] = mark.model_copy(update={"key": keys[number]}) if number in keys else mark
        elif isinstance(mark, (Phrase, Region)) and min(places) <= last.index and max(places) >= first.index:
            kept[number] = mark.model_copy(update={"start": mark.start if min(places) >= first.index else Position(measure=first.number),
                                                   "end": mark.end if max(places) <= last.index else RangeEnd(measure=last.number)})
    return list(kept), annotations.model_copy(update={"annotations": list(kept.values())})


def _note_refs(annotation) -> list[NoteRef]:
    if isinstance(annotation, NonChordTone):
        return [annotation.note]
    if isinstance(annotation, VoiceLeading):
        return [annotation.from_note, *([annotation.to_note] if annotation.to_note else [])]
    return []


MARK = re.compile(r'<g (?:id="([^"]+)" class="(dir|dynam|hairpin)"|class="(dir|dynam|hairpin) id-([^" ]+) spanning")')
RECT = re.compile(r'<rect x="([-\d.]+)" y="([-\d.]+)" height="([-\d.]+)" width="([-\d.]+)"')
SIGN_PLACE = re.compile(r'(<(?:text|tspan|rect)\b[^>]*?\sx="|<use\b[^>]*?translate\()([-\d.]+)')
PAGE_WIDTH = re.compile(r'class="definition-scale"[^>]* viewBox="0 0 (\d+) .*?class="page-margin" transform="translate\((\d+)', re.S)
FOLDS, NARROWEST_FOLD, WIDER_IN_PRINT = 3, 1 / 3, 1.03
DIRECTION = re.compile(r'<g id="([^"]+)" class="(?:dir|tempo)"')
FIRST_BAR = re.compile(r'<g id="([^"]+)" class="measure"')
NOTE_PLACE = re.compile(r'class="(?:note|rest|mRest) bounding-box">\s*<rect x="([-\d.]+)"')
TALL_SIGN = re.compile(r"[\ue000-\uf8ff]")
LETTER = re.compile(r"(<lb\b[^>]*>)|<[^>]+>|([ \t\n]+)|(.)")
UNBROKEN = re.compile(r"(?:\([ \xa0]*)?(?:[\ue000-\uf8ff][ \xa0]*)*=[ \xa0]*(?:[^ \d\n)]+ +)?[^ \n]+(?:[ \xa0]+(?:al )?[-–=)\d\ue000-\uf8ff][^ \n]*)*|[^ \n]+")
WORDS = re.compile(r'(?:<rect x=[^>]*/>\s*</g>\s*<rect stroke-width="\d+" fill-opacity="0"[^>]*/>\s*)?<text\b[^>]*(?<!/)>.*?</text>', re.S)
WORD_PLACE = re.compile(r'(<(?:text|tspan|rect)\b[^>]*?\sx=")([-\d.]+)')
WEDGE = re.compile(r'<polyline [^>]*points="([^"]+)"')


class Mark(NamedTuple):
    id: str
    kind: str
    left: float
    top: float
    right: float
    bottom: float


def _settle_marks(toolkit, relayout) -> None:
    turned: set[str] = set()
    edge = _right_edge(toolkit.renderToSVG(1))
    for _ in range(3):
        before = mei = toolkit.getMEI()
        systems = [system for page in range(1, toolkit.getPageCount() + 1) for system in toolkit.renderToSVG(page).split('class="system"')[1:]]
        marks = [_marks(system) for system in systems]
        turn = {id for system, drawn in zip(systems, marks) for id in _on_stems_or_beams(system, drawn)} - turned
        for id in turn:
            mei = _changed(mei, id, lambda tag: re.sub(r'\bplace="(above|below)"', lambda side: f'place="{"below" if side.group(1) == "above" else "above"}"', tag))
        turned |= turn
        rows = {id: (row, 'place="above"' in tag) for tag, row, id in re.findall(r'(<(?:dynam|hairpin)\b(?=[^>]*\bvgrp="([^"]+)")[^>]*\bxml:id="([^"]+)"[^>]*>)', mei)}
        for id in {id for drawn in marks for id in _crowded(drawn, rows, edge)}:
            mei = _changed(mei, id, lambda tag: re.sub(r'\s+vgrp="[^"]*"', "", tag))
        if mei == before:
            return
        relayout(mei)


def _changed(mei: str, id: str, change: Callable[[str], str]) -> str:
    return re.sub(rf'<(?:dir|dynam|hairpin)\b(?=[^>]*\bxml:id="{re.escape(id)}")[^>]*>', lambda tag: change(tag.group(0)), mei, count=1)


def _marks(system: str) -> list[Mark]:
    marks = []
    for found in MARK.finditer(system):
        body = system[found.start():slurs.group_end(system, found.start())]
        corners = [tuple(map(float, point.split(","))) for points in WEDGE.findall(body) for point in points.split()]
        corners = corners or [corner for x, y, h, w in (map(float, box) for box in RECT.findall(body)) for corner in ((x, y), (x + w, y + h))]
        if corners:
            xs, ys = zip(*corners)
            marks.append(Mark(found.group(1) or found.group(4), found.group(2) or found.group(3), min(xs), min(ys), max(xs), max(ys)))
    return marks


def _on_stems_or_beams(system: str, marks: list[Mark]) -> set[str]:
    boxes, beams = slurs.obstacles(system)
    stems = [box[1:] for box in boxes if box[0] == "stem"]
    return {mark.id for mark in marks
            if mark.kind != "hairpin" and any(x < mark.right and mark.left < x + w and y < mark.bottom and mark.top < y + h for x, y, w, h in stems)
            or any(_on_beam(mark, beam) for beam in beams)}


def _on_beam(mark: Mark, beam: list[tuple[float, float]]) -> bool:
    left, right = max(mark.left, min(x for x, _ in beam)), min(mark.right, max(x for x, _ in beam))
    heights = [y for x in (left, right) for y in slurs.crossings(beam, x)] if left < right else []
    return bool(heights) and min(heights) < mark.bottom and mark.top < max(heights)


def _fold_long_words(toolkit, relayout) -> None:
    as_written = laid_out = toolkit.getMEI()
    lowest = max(int(staff) for staff in re.findall(r'<staffDef\b[^>]*\bn="(\d+)"', as_written))
    under_the_music = re.compile(rf'<dir\b(?=[^>]*\bplace="below")(?=[^>]*\bstaff="{lowest}")(?![^>]*\b(?:tstamp2|endid)=)')
    folded: dict[str, str] = {}
    for _ in range(FOLDS):
        before = dict(folded)
        for page in range(1, toolkit.getPageCount() + 1):
            svg = toolkit.renderToSVG(page)
            edge = _right_edge(svg)
            for words in DIRECTION.finditer(svg):
                id, printed_words = words.group(1), "".join(WORDS.findall(svg, words.start(), slurs.group_end(svg, words.start())))
                boxes = [tuple(map(float, box)) for box in RECT.findall(printed_words)]
                left = min((x for x, *_ in boxes), default=0)
                printed = _printed_width(boxes)
                room = max(edge - left, edge * NARROWEST_FOLD)
                if printed > room:
                    text = _words_of(as_written, id).group(2)
                    longest = max((line.strip() for line in _plain(before.get(id, text)).split("\n")), key=len)
                    if id not in before or not UNBROKEN.fullmatch(longest):
                        line = svg.rfind('class="system"', 0, words.start())
                        margin = min(map(float, NOTE_PLACE.findall(svg, line, words.start())), default=left)
                        at_its_note, across = (len(longest) * width / printed for width in (room, edge - margin))
                        from_the_margin = under_the_music.match(_words_of(as_written, id).group(0)) and _times_broken(_in_lines(text, at_its_note)) > _times_broken(_in_lines(text, across)) + 1
                        if from_the_margin:
                            as_written = _begun_in(FIRST_BAR.search(svg, line).group(1), id, as_written)
                        folded[id] = _in_lines(_words_of(as_written, id).group(2), across if from_the_margin else at_its_note)
        mei = as_written
        for id, text in folded.items():
            written = _words_of(mei, id)
            mei = mei[:written.start(2)] + text + mei[written.end(2):]
        if mei == laid_out:
            return
        relayout(mei)
        laid_out = mei


def _begun_in(bar: str, id: str, mei: str) -> str:
    words = _words_of(mei, id).group(0)
    opening, text = re.fullmatch(r"<dir\b([^>]*>)(.*)</dir>", words, re.S).groups()
    opening = re.sub(r'\b(?:tstamp|startid)="[^"]*"', 'tstamp="1"', opening, count=1)
    below_other_words = f'<tempo{opening}<rend fontstyle="italic" fontweight="normal">{text}</rend></tempo>'
    return empty_staves.add_to_bar(mei.replace(words, ""), bar, below_other_words)


def _times_broken(text: str) -> int:
    return len(re.findall("(?:<lb/>)+", text))


def _words_of(mei: str, id: str) -> re.Match:
    return re.search(rf'<(dir|tempo)\b[^>]*\bxml:id="{re.escape(id)}"[^>]*>(.*?)</\1>', mei, re.S)


def _letters(text: str) -> list[tuple[str, int]]:
    return [({1: "\n", 2: " "}.get(found.lastindex, found.group(0)), found.start()) for found in LETTER.finditer(text) if found.lastindex]


def _plain(text: str) -> str:
    return "".join(letter for letter, _ in _letters(text))


def _in_lines(text: str, room: float) -> str:
    plain, places = _plain(text), [place for _, place in _letters(text)]
    units = [unit.span() for unit in UNBROKEN.finditer(plain)]
    breaks, line = [], units[0][0]
    for (_, before), (start, end) in pairwise(units):
        if "\n" in plain[before:start]:
            line = start
        elif end - line > room:
            breaks.append((places[start], "<lb/><lb/>" if TALL_SIGN.search(plain, start, end) else "<lb/>"))
            line = start
    for place, new_line in reversed(breaks):
        text = text[:place] + new_line + text[place:]
    return text


def _right_edge(svg: str) -> int:
    width, margin = map(int, PAGE_WIDTH.search(svg).groups())
    return width - margin - 2 * HALF_SPACE


def _printed_width(boxes: list[tuple[float, ...]]) -> float:
    return WIDER_IN_PRINT * (max((x + width for x, _, _, width in boxes), default=0) - min((x for x, *_ in boxes), default=0))


def _words_on_the_page(svg: str) -> str:
    edge = _right_edge(svg)

    def moved(words: re.Match) -> str:
        boxes = [tuple(map(float, box)) for box in RECT.findall(words.group(0))]
        left = min((x for x, *_ in boxes), default=0)
        over = min(left + _printed_width(boxes) - edge, left)
        return WORD_PLACE.sub(lambda place: f"{place.group(1)}{float(place.group(2)) - over:.0f}", words.group(0)) if over > 0 else words.group(0)

    return WORDS.sub(moved, svg)


def _crowded(marks: list[Mark], rows: dict[str, tuple[str, bool]], edge: int) -> set[str]:
    beside = [(one, other) for one, other in combinations(marks, 2) if _covered(one, other) and not (_giving_way(one, other, edge) or _giving_way(other, one, edge))]
    return {mark.id for pair in beside for mark, other in (pair, pair[::-1]) if mark.id in rows
            and (rows[mark.id] == rows[other.id] and not mark.kind == "hairpin" != other.kind if other.id in rows else _level(mark, other))}


def _covered(one: Mark, other: Mark) -> bool:
    return min(one.right, other.right) - max(one.left, other.left) > rests.CLEAR


def _level(one: Mark, other: Mark) -> bool:
    return min(one.bottom, other.bottom) - max(one.top, other.top) >= min(rests.CLEAR, one.bottom - one.top, other.bottom - other.top)


def _giving_way(mark: Mark, sign: Mark, edge: int) -> Mark | None:
    left, right, half = mark.left, mark.right, (mark.right - mark.left) / 2
    if mark.kind == "hairpin" != sign.kind:
        left, right = sign.right if sign.left <= left else left, sign.left if sign.right >= right else right
    elif mark.kind == sign.kind == "dynam" and sign.left < left < sign.right:
        left, right = sign.right, sign.right + 2 * half
    return mark._replace(left=left, right=right) if (left, right) != (mark.left, mark.right) and right - left >= half and left - mark.left <= half and right <= max(edge, mark.right) else None


def _signs_side_by_side(svg: str) -> str:
    start, *systems = svg.split('class="system"')
    edge = _right_edge(svg)
    return 'class="system"'.join([start, *(_side_by_side(system, edge) for system in systems)])


def _side_by_side(system: str, edge: int) -> str:
    placed: list[Mark] = []
    for mark in sorted(_marks(system), key=lambda mark: (mark.kind == "hairpin", mark.left)):
        drawn = mark
        for sign in placed:
            if _covered(drawn, sign) and _level(drawn, sign):
                drawn = _giving_way(drawn, sign, edge) or drawn
        placed.append(drawn)
        if drawn != mark:
            start = next(found.start() for found in MARK.finditer(system) if mark.id in found.groups())
            end = slurs.group_end(system, start)
            system = system[:start] + _drawn_at(system[start:end], mark, drawn) + system[end:]
    return system


def _drawn_at(body: str, mark: Mark, drawn: Mark) -> str:
    def moved(place: re.Match) -> str:
        return f"{place.group(1)}{drawn.left + (float(place.group(2)) - mark.left) * (drawn.right - drawn.left) / (mark.right - mark.left):.0f}"

    return WEDGE.sub(lambda line: re.sub(r'([" ])([-\d.]+)(?=,)', moved, line.group(0)), SIGN_PLACE.sub(moved, body))


def _with_room_reserved(mei: str, bottom_staff: dict[str, int], usable: float, index: ScoreIndex, annotations: AnnotationList) -> str:
    added: dict[str, list[str]] = {}
    _reserve_numeral_room(added, bottom_staff, index, annotations)
    _reserve_bracket_room(added, bottom_staff, usable, index, annotations)
    return re.sub(r'<measure\b[^>]*?xml:id="([^"]+)".*?(?=</measure>)', lambda measure: measure[0] + "".join(added.get(measure[1], [])), mei, flags=re.S)


def _room_below_the_lowest_staff(toolkit, index: ScoreIndex, measures: tuple[int, int] | None) -> None:
    shown = _shown_staves([PageLayout(toolkit.renderToSVG(page), index) for page in range(1, toolkit.getPageCount() + 1)])
    mei = toolkit.getMEI()
    moved = empty_staves.BAR.sub(
        lambda bar: ROOM_BELOW.sub(rf"\g<1>{shown[bar[1]][-1]}", bar[0]) if shown.get(bar[1]) else bar[0], mei)
    if moved != mei:
        _lay_out(toolkit, moved, index, measures)


def _reserve_numeral_room(added: dict[str, list[str]], bottom_staff: dict[str, int], index: ScoreIndex, annotations: AnnotationList) -> None:
    key = None
    harmonies = sorted((a for a in annotations.annotations if isinstance(a, Harmony)),
                       key=lambda h: (index.measure(h.at.measure).index, h.at.beat))
    moments = with_moments(harmonies, index)
    chorded = {index.measure(h.at.measure).segment_at(moment[1]).id for moment, h in moments}
    for bar in bottom_staff.keys() - chorded:
        if again := still_sounding(moments, index, bar):
            rows = "-<lb/>-<lb/>-" if again[0].function else "-"
            added.setdefault(bar, []).append(f'<dir staff="{bottom_staff[bar]}" tstamp="1" place="below" type="analysis-room">{rows}</dir>')
    for harmony in harmonies:
        key = harmony.key or key
        label = _widest_label(harmony.label, key)
        measure = index.measure(harmony.at.measure)
        offset = measure.offset_of(harmony.at.beat)
        segment = measure.segment_at(offset)
        added.setdefault(segment.id, []).append(
            f'<harm staff="{bottom_staff[segment.id]}" tstamp="{measure.tstamp_of(segment, offset):g}" place="below" type="analysis-room">{escape(label)}\u00a0\u00a0</harm>'
        )


def _widest_label(label: str, key: str | None) -> str:
    widest, widest_width = label, 0.0
    for style in ("current", "abrsm", "figured_bass"):
        try:
            chunks, total = notation.numeral(label, key, style, 440)
        except ValueError:
            continue
        if total > widest_width:
            widest, widest_width = "".join(chunk.text for chunk in chunks), total
    return widest


def _reserve_bracket_room(added: dict[str, list[str]], bottom_staff: dict[str, int], usable: float, index: ScoreIndex, annotations: AnnotationList) -> None:
    def spanned(start: Position, end: Position) -> list[str]:
        first, last = index.measure(start.measure).index, index.measure(end.measure).last_index
        return [segment.id for measure in index.measures for segment in measure.segments if first <= segment.index <= last]

    def at(position: Position) -> str:
        measure = index.measure(position.measure)
        return measure.segment_at(measure.offset_of(position.beat)).id

    for alternative in annotations.annotations:
        if isinstance(alternative, Alternative):
            for segment in spanned(alternative.start, alternative.end):
                added.setdefault(segment, []).append(f'<dir staff="{bottom_staff[segment]}" tstamp="1" place="below" type="analysis-room">-<lb/>-</dir>')
    for (segment, staff), height in _room_heights(annotations, levels_above(annotations, index), index).items():
        added.setdefault(segment, []).append(_room_spacer(staff, min(height, usable), staff == 1))
    below = {at(mark.at) for mark in annotations.annotations if isinstance(mark, Cadence) or isinstance(mark, Harmony) and mark.function}
    for segment in below:
        added.setdefault(segment, []).append(f'<dir staff="{bottom_staff[segment]}" tstamp="1" place="below" type="analysis-room">-<lb/>-</dir>')


def _lay_out(toolkit, mei: str, index: ScoreIndex, measures: tuple[int, int] | None) -> None:
    breaks = toolkit.getOptions()["breaks"]
    toolkit.setOptions(UNDRAWN)
    toolkit.loadData(mei)
    toolkit.setOptions({"breaks": breaks})
    if measures:
        toolkit.select({"measureRange": index.measure_range(*measures)})
    toolkit.redoLayout()


def _with_key_room(mei: str, first: MeasureGeometry, height: float) -> str:
    start = mei.index(f'xml:id="{first.id}"')
    end = mei.index("</measure>", start)
    size = math.ceil((height - ABOVE_A_LINE) / POINT)
    if size < 1:
        return mei[:start] + KEY_ROOM.sub("", mei[start:end]) + mei[end:]
    room = (f'<reh staff="{min(first.numbered)}" tstamp="1" place="above" type="analysis-room key-room">'
            f'<rend fontsize="{size}pt">{"-" * math.ceil(HYPHENS_ACROSS * VEROVIO_OPTIONS["pageWidth"] * UNIT / height)}</rend></reh>')
    return mei[:start] + KEY_ROOM.sub("", mei[start:end]) + room + mei[end:]


def _room_spacer(staff: int, height: float, top: bool) -> str:
    under = POINT * (1 - ASCENT) * ROOM_LINE_SIZE
    lines = max(1, math.ceil((height - under - POINT * ASCENT * ROOM_TOP_SIZE) / ROOM_LINE))
    size = max(1, math.ceil((height - under - ROOM_LINE * lines) / (POINT * ASCENT)))
    rends = "<lb/>".join([f'<rend fontsize="{size}pt">-</rend>'] + [f'<rend fontsize="{ROOM_LINE_SIZE}pt">-</rend>'] * lines)
    return f'<tempo staff="{staff}" tstamp="1" place="above" type="analysis-room{" top-room" if top else ""}">{rends}</tempo>'


def _room_heights(annotations: AnnotationList, levels: Levels, index: ScoreIndex) -> dict[tuple[str, int], float]:
    highest: dict[tuple[str, int], int] = {}
    for mark in annotations.annotations:
        for segment in levels.covered.get(id(mark), []):
            place = segment, level_staff(mark, index)
            highest[place] = max(highest.get(place, 0), levels.level[id(mark)])
    return {(segment, staff): levels.below(staff, level + 1) + LABEL_PAD for (segment, staff), level in highest.items()}


def _fit_marks(toolkit, relayout, index: ScoreIndex, draw_pages: Callable[[], list[PageLayout]], annotations: AnnotationList,
               layouts: list[PageLayout] | None, output: str) -> list[PageLayout]:
    layouts = layouts or draw_pages()
    if not any(staff == 1 for _, staff in _room_heights(annotations, levels_above(annotations, index), index)):
        return layouts
    lines = _line_starts(layouts), _shown_staves(layouts)
    tops = {measure_id: staff for layout in layouts for measure_id, staff in layout.top_staves().items()}
    usable = _usable(toolkit)
    mei = toolkit.getMEI()
    changes = []
    if any(_room_staff(mei, measure_id) not in (None, staff) for measure_id, staff in tops.items()):
        changes.append({})
    changes += [None] * ROOM_CORRECTIONS
    for number, heights in enumerate(changes):
        if heights is None:
            heights = {measure_id: need for layout in layouts for measure_id, need in layout.room_needs(usable).items()}
            if not heights:
                break
            if number and changes[number - 1] is None:
                log.info("marks refitted once more on %s pages, %d rooms still short", output, len(heights))
        changed = _with_rooms(mei, tops, heights)
        relayout(changed)
        fresh = draw_pages()
        if (_line_starts(fresh), _shown_staves(fresh)) != lines:
            over = {measure.id: usable for layout in layouts for measure in layout.measures.values() if 1 in measure.rooms and measure.rooms[1].height > usable}
            relayout(_with_rooms(mei, tops, over) if over else mei)
            output_checks.report(output_checks.MARKS_FIT, list(range(1, len(layouts) + 1)), output)
            return draw_pages() if over else layouts
        mei, layouts = changed, fresh
    output_checks.report(output_checks.MARKS_FIT, [number for number, layout in enumerate(layouts, 1) if output_checks.marks_unfitted(layout)], output)
    return layouts


def _line_starts(layouts: list[PageLayout]) -> list[str]:
    return [system.measures[0].id for layout in layouts for system in layout.systems]


def _shown_staves(layouts: list[PageLayout]) -> dict[str, list[int]]:
    return {measure.id: sorted(measure.numbered) for layout in layouts for system in layout.systems for measure in system.measures}


def _usable(toolkit) -> float:
    options = toolkit.getOptions()
    return (options["pageHeight"] - options["pageMarginTop"] - options["pageMarginBottom"]) * UNIT


def _room_staff(mei: str, measure_id: str) -> int | None:
    start = mei.find(f'xml:id="{measure_id}"')
    room = TOP_ROOM.search(mei, start, mei.index("</measure>", start)) if start >= 0 else None
    return int(room["staff"]) if room else None


def _with_rooms(mei: str, staves: dict[str, int], heights: dict[str, float]) -> str:
    for measure_id, staff in staves.items():
        start = mei.find(f'xml:id="{measure_id}"')
        room = TOP_ROOM.search(mei, start, mei.index("</measure>", start)) if start >= 0 else None
        if room is None:
            continue
        if measure_id in heights:
            mei = mei[:room.start()] + _room_spacer(staff, heights[measure_id], True) + mei[room.end():]
        else:
            mei = mei[:room.start("staff")] + str(staff) + mei[room.end("staff"):]
    return mei


def _balance_systems(toolkit, mei: str, index: ScoreIndex, measures: tuple[int, int] | None, annotations: AnnotationList) -> None:
    justified = {"noJustification": False, "breaks": VEROVIO_OPTIONS["breaks"], "svgBoundingBoxes": True}
    unjustified = {**justified, "noJustification": True, "svgBoundingBoxes": False}
    toolkit.setOptions(unjustified)
    _lay_out(toolkit, mei, index, measures)
    systems = settled = _bars_by_line(toolkit)
    unbroken = re.sub(r"<(sb|pb)\b[^>]*/>", "", mei)
    if len(systems) < 2:
        toolkit.setOptions({**justified, "breaks": "line"})
        _lay_out(toolkit, empty_staves.marks_on_drawn_staves(unbroken), index, measures)
        if not output_checks.crushed(PageLayout(toolkit.renderToSVG(1), index)):
            return
        toolkit.setOptions(unjustified)
    if measures:
        toolkit.redoLayout()
        settled = _bars_by_line(toolkit)
    bars = _bars_on_one_line(toolkit, index, measures)
    toolkit.setOptions(justified)
    options = toolkit.getOptions()
    right_edge = (options["pageWidth"] - options["pageMarginLeft"] - options["pageMarginRight"]) * UNIT
    stretched = [system for system in systems if system is not systems[-1] or system[-1].right > options["minLastJustification"] * right_edge] or systems
    page = right_edge - min(system[0].left for system in stretched)
    starts_natural = {system[0].id: system[0].right - system[0].left for system in settled[1:]}
    width = dict(bars)
    opening = [starts_natural[id] - width[id] for id in starts_natural if id in width]
    opening = sum(opening) / len(opening) if opening else 0.0
    natural = [sum(width.get(bar.id, 0.0) for bar in system) for system in systems]
    worded = {found.group(1) for found in re.finditer(r'<measure\b[^>]*xml:id="([^"]+)"(?:(?!</measure>).)*?<syl\b[^>]*>(?:<rend\b[^>]*>)*\s*[^<\s]', mei, flags=re.S)}
    sung = bool(worded)
    fullest = page * (FULLEST_SUNG_LINE if sung else MISJUDGED_LINE)
    first_opening = (opening if measures else 0.0) + (systems[0][0].left - (right_edge - page) if sung else 0.0)
    ordinary = [length + (opening if number else first_opening if sung else 0.0) for number, length in enumerate(natural) if length <= fullest]
    line = min(fullest, max([page, *ordinary]))
    widest = min(line * MOST_SQUEEZE, page * FULLEST_SHARED_LINE)
    number = {segment.id: measure.number for measure in index.measures for segment in measure.segments}
    good, bad = set(), set()
    for annotation in annotations.annotations:
        if isinstance(annotation, (Phrase, Region)):
            start = annotation.start
            good.add(start.measure if start.beat < 1.5 else start.measure + 1)
        elif isinstance(annotation, Cadence):
            good.add(annotation.at.measure + 1)
            if annotation.at.beat < 2:
                bad.add(annotation.at.measure)
    first_bar = [position == 0 or number.get(bars[position - 1][0]) != number.get(bars[position][0]) for position in range(len(bars))]
    penalty = [
        0.0 if number.get(id) in good else 40.0 if number.get(id) in bad or not first_bar[position] else 6.0
        for position, (id, _) in enumerate(bars)
    ]
    rigid = {position for position, (id, _) in enumerate(bars) if id in worded}
    starts = _breaks([width for _, width in bars], line, widest, penalty, opening, first_opening, rigid)
    own_lines = [[id for id, _ in bars[first:last]] for first, last in zip([0, *starts], [*starts, len(bars)])]
    toolkit.setOptions({"breaks": "line", "minLastJustification": 0})
    _lay_out(toolkit, empty_staves.marks_on_drawn_staves(break_before(unbroken, [of_line[0] for of_line in own_lines[1:]])), index, measures)


def _bars_on_one_line(toolkit, index: ScoreIndex, measures: tuple[int, int] | None) -> list[tuple[str, float]]:
    first, last = map(int, index.measure_range(*measures).split("-")) if measures else (1, len(re.findall(r"<measure\b", toolkit.getMEI())))
    toolkit.setOptions(UNDRAWN)
    widths = []
    for start in range(first, last + 1, STRETCH_OF_BARS):
        before = max(start - 1, first)
        if last - first >= STRETCH_OF_BARS:
            toolkit.select({"measureRange": f"{before}-{min(start + STRETCH_OF_BARS - 1, last)}"})
        toolkit.redoLayout()
        widths += [(bar.id, bar.right - bar.left) for system in _bars_by_line(toolkit) for bar in system][start - before:]
    return widths


def _bars_by_line(toolkit) -> list[list[Bar]]:
    return [system for page in range(1, toolkit.getPageCount() + 1) for system in _bars_by_system(toolkit.renderToSVG(page))]


def _bars_by_system(svg: str) -> list[list[Bar]]:
    systems = [[_bar(measure) for measure in system.iter(f"{S}g") if measure.get("class") == "measure"]
               for system in ET.fromstring(svg).iter(f"{S}g") if system.get("class") == "system"]
    return [bars for bars in systems if bars]


def _bar(measure: ET.Element) -> Bar:
    staves = [group for group in measure if group.get("class", "").startswith("staff")]
    ledgers = [group for staff in staves for group in staff if group.get("class", "").startswith("ledgerLines")]
    lines = [line for group in staves for line in group.findall(f"{S}path")] + [line for group in ledgers for line in group.iter(f"{S}path")]
    ends = [(*map(float, LEVEL_LINE.match(line.get("d")).groups()), int(line.get("stroke-width"))) for line in lines]
    return Bar(measure.get("id"), min(left - (width + 1) // 2 for left, _, width in ends), max(right + width // 2 for _, right, width in ends))


def _breaks(widths: list[float], line: float, widest: float, penalty: list[float], opening: float = 0.0, first_opening: float = 0.0,
            rigid: set[int] = frozenset()) -> list[int]:
    starts = _cheapest_breaks(widths, line, widest, penalty, opening, first_opening, set(), rigid)
    lone = _lone_bars(widths, starts, line, opening, first_opening)
    if not lone - rigid:
        return starts
    squeezed = _cheapest_breaks(widths, line, widest, penalty, opening, first_opening, lone - rigid, rigid)
    return squeezed if len(_lone_bars(widths, squeezed, line, opening, first_opening)) < len(lone) else starts


def _cheapest_breaks(widths: list[float], line: float, widest: float, penalty: list[float], opening: float, first_opening: float,
                     squeezable: set[int], rigid: set[int]) -> list[int]:
    count = len(widths)
    best: list[tuple[float, int]] = [(0.0, -1)] + [(math.inf, -1)] * count
    for end in range(1, count + 1):
        for begin in range(end - 1, -1, -1):
            width = sum(widths[begin:end]) + (opening if begin else first_opening)
            if width > widest and end - begin > 1:
                break
            fill = width / line
            if fill > 1 and end - begin > 1:
                if not squeezable.intersection(range(begin, end)) or rigid.intersection(range(begin, end)):
                    continue
                shortfall = SQUEEZE_COST * (fill - 1)
            else:
                shortfall = 2 * max(0.0, 0.75 - fill) if end == count else 1 - fill
            cost = best[begin][0] + 100 * shortfall**2 + 10 + (penalty[begin] if begin else 0)
            if cost < best[end][0]:
                best[end] = (cost, begin)
    starts, end = [], count
    while end:
        end = best[end][1]
        if end:
            starts.append(end)
    return sorted(starts)


def _lone_bars(widths: list[float], starts: list[int], line: float, opening: float, first_opening: float) -> set[int]:
    return {
        begin for begin, end in zip([0, *starts], starts)
        if end - begin == 1 and widths[begin] + (opening if begin else first_opening) < THIN_LINE * line
    }
