from __future__ import annotations

import logging
import math
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import TYPE_CHECKING, NamedTuple, TypeVar
from xml.sax.saxutils import escape

from engine import notation, rests, slurs, stacked_voices, tint
from engine.errors import UserError
from engine.annotations import Alternative, AnnotationList, Cadence, Callout, Harmony, NoteRef, NonChordTone, Phrase, Position, Region, VoiceLeading
from engine.overlay import ASCENT, LABEL_PAD, S, Levels, MeasureGeometry, PageLayout, System, level_staff, levels_above
from engine import output_checks
from engine.render import PAPER, VEROVIO_OPTIONS, Engraving, RememberedPages, break_before, check_range, incoming_ties, load_toolkit, score_index, shorten_ties
from engine.score import Measure, PositionError, ScoreIndex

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
FOOT_MARGIN = 70
KEY_GAP = 40
PRINT_OPTIONS = {"pageHeight": PAGE_HEIGHT, "pageMarginTop": PRINT_MARGIN, "pageMarginRight": PRINT_RIGHT_MARGIN, "adjustPageHeight": False,
                 "justifyVertically": True, "justificationMaxVertical": 0.03, "justificationBraceGroup": 0.15, "justificationStaff": 0.4}
ONE_PAGE_BARS = 32
THIN_LINE = 0.67
MOST_SQUEEZE = 1.12
MISJUDGED_LINE = 1.2
SQUEEZE_COST = 2.75
SYSTEM_GAP = 420
WIDEST_SPACING = 16
HALF_SPACE = 90
SPACER_OVERLAP = {True: 0, False: 460}
POINT = 31
ROOM_LINE = 390
ROOM_CORRECTIONS = 2
ROOM_LINE_SIZE = 10
ROOM_TOP_SIZE = 16
TOP_ROOM = re.compile(r'<tempo\b(?=[^>]*type="analysis-room top-room")[^>]*\bstaff="(?P<staff>\d+)".*?</tempo>', flags=re.S)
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


def by_number(annotations: AnnotationList, index: ScoreIndex) -> AnnotationList:
    problems, rejected, numbered = [], set(), []
    for number, annotation in enumerate(annotations.annotations):
        places = {}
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
        left_out.extend(re.sub(r"^annotations\[(\d+)\]", lambda match: f"annotations[{numbers[int(match[1])]}]", problem)
                        for problem in error.problems)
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
        score, annotations, bar_names = _piano_version(score, annotations, measures)
    labelled_bars = {place.measure for annotation in annotations.annotations for place in vars(annotation).values() if hasattr(place, "measure")}
    labelled_bars |= {label.measure for label in student_labels or []} | set(shaded_bars or [])
    toolkit = RememberedPages(load_toolkit(score, ANNOTATED_OPTIONS, labelled_bars=labelled_bars, bar_names=bar_names))
    index = ScoreIndex(toolkit.getMEI())
    shaded_bars = [number for number in shaded_bars or [] if any(measure.number == number for measure in index.measures)]
    check(annotations, index)
    if measures:
        annotations = _sections_from(index.select(*measures)[0], annotations, index)
    analysed = bool(annotations.annotations) or student_labels is not None
    results = None
    if student_labels is not None:
        from engine import check_display
        results = check_display.compare(student_labels, annotations.model_dump(exclude_none=True), index)
        annotations = check_display.reserve(results)
    ties = incoming_ties(toolkit, index, measures[0]) if measures else set()
    roomy = _with_room_reserved(toolkit, index, annotations)
    toolkit.setOptions({"pageHeight": ONE_PAGE_HEIGHT})
    _lay_out(toolkit, roomy, index, measures)
    _balance_systems(toolkit, index, measures, annotations)
    paged = not measures or index.bars_drawn(measures) > ONE_PAGE_BARS

    def set_page_height(height: int) -> None:
        if paged:
            toolkit.setOptions({"pageHeight": height})
            toolkit.redoLayout()

    set_page_height(VEROVIO_OPTIONS["pageHeight"])

    def relayout(mei: str) -> None:
        _lay_out(toolkit, mei, index, measures)

    rests.merge(toolkit, relayout, index)
    stacked_voices.part(toolkit, relayout, index)
    rests.clear(toolkit, relayout, index)
    between_staves = slurs.untangle(toolkit, relayout)

    def page_svg(page: int) -> str:
        return slurs.redraw(shorten_ties(stacked_voices.into_columns(toolkit, page, index), ties), between_staves)

    _move_text_off_stems(toolkit, relayout)
    set_page_height(ONE_PAGE_HEIGHT)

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
    if paged:
        set_page_height(VEROVIO_OPTIONS["pageHeight"])
    drawn = fit("card", None if paged else drawn)
    output_checks.check_drawing(drawn, "card", analysed)
    marked = any(layout.harmony_labels or layout.shown for layout in drawn)
    for layout in drawn:
        tint.flag_bars(layout, index, shaded_bars)
    pages = [layout.to_svg() for layout in drawn]
    callouts = sorted({int(number) for layout in drawn for kind, number in layout.shown if kind == "callout"})
    spanned_bars = set().union(*(layout.spanned_bars for layout in drawn))
    with_key = key and results is None
    unshaded_print = view == "clean" and with_key

    def print_with(bottom_margin: int) -> list[PageLayout]:
        toolkit.setOptions({**PRINT_OPTIONS, "pageMarginBottom": bottom_margin})
        toolkit.redoLayout()
        printed = fit("PDF")
        shift, _, height = output_checks.page_frame(printed[0])
        options = toolkit.getOptions()
        larger = output_checks.tallest_system(printed) / (height - shift - options["pageMarginBottom"] * UNIT)
        if larger > 1:
            scale = max(1, math.floor(options["scale"] / larger))
            toolkit.setOptions({"pageWidth": round(options["pageWidth"] * options["scale"] / scale),
                                "pageHeight": round(options["pageHeight"] * options["scale"] / scale), "scale": scale})
            toolkit.redoLayout()
            printed = fit("PDF")
            toolkit.setOptions({key: options[key] for key in ("pageWidth", "pageHeight", "scale")})
        return printed

    def print_pages() -> list[str]:
        systems = [system for layout in drawn for system in layout.systems]
        notice = page_key.misread(drawn, index, shaded_bars) if unshaded_print else ""
        guide = 0.0
        if with_key and systems:
            right = max(system.right for system in systems) - (PRINT_RIGHT_MARGIN - SIDE_MARGIN) * UNIT
            guide = page_key.height(drawn, min(system.left for system in systems), right, notice=notice)
        room = round(FOOT_MARGIN + guide / UNIT + KEY_GAP) if guide else PRINT_MARGIN
        printed = print_with(room)
        for _ in range(3):
            covered = page_key.covered(page_key.last_page_with_music(printed), guide, FOOT_MARGIN * UNIT) if guide else 0.0
            if covered <= 0:
                break
            room += math.ceil(covered / UNIT)
            printed = print_with(room)
        output_checks.report(output_checks.SYSTEM_INSIDE_PAGE, output_checks.systems_off_the_page(printed), "PDF")
        output_checks.check_drawing(printed, "PDF", analysed)
        if not unshaded_print:
            for layout in printed:
                tint.flag_bars(layout, index, shaded_bars)
        if guide:
            page_key.draw(printed, page_key.last_page_with_music(printed), foot=FOOT_MARGIN * UNIT, notice=notice)
        return [layout.to_svg() for layout in printed]

    if not with_key:
        return Engraving(pages, print_pages=print_pages if results is None else None, callouts=callouts, spanned_bars=spanned_bars, marked=marked, layouts=drawn)
    from engine import page_key
    shown = drawn[:preview_pages]
    on_preview = tint.bars_on(shown, index, shaded_bars)
    preview_key = page_key.draw(shown, shown[-1], page_key.SCREEN_SIZE)
    preview = [*pages[: len(shown) - 1], shown[-1].to_svg(), *pages[len(shown) :]]
    unshaded = None
    if unshaded_print and (notice := page_key.misread(shown, index, shaded_bars)):
        plain = draw_pages(len(shown))
        page_key.draw(plain, page_key.last_page_with_music(plain), page_key.SCREEN_SIZE, notice=notice)
        unshaded = [layout.to_svg() for layout in plain]
    if len(drawn) == len(shown):
        return Engraving(preview, preview_svgs=preview, unshaded_svgs=unshaded, print_pages=print_pages, key_drawn=preview_key, preview_key_drawn=preview_key,
                         callouts=callouts, spanned_bars=spanned_bars, marked=marked, shaded_on_preview=on_preview, layouts=drawn)
    key_drawn = page_key.draw(drawn, drawn[-1])
    return Engraving([*pages[:-1], drawn[-1].to_svg()], preview_svgs=preview, unshaded_svgs=unshaded, print_pages=print_pages, key_drawn=key_drawn,
                     preview_key_drawn=preview_key, callouts=callouts, spanned_bars=spanned_bars, marked=marked, shaded_on_preview=on_preview, layouts=drawn)


def _sections_from(first: Measure, annotations: AnnotationList, index: ScoreIndex) -> AnnotationList:
    return annotations.model_copy(update={"annotations": [
        annotation.model_copy(update={"start": Position(measure=first.number)})
        if isinstance(annotation, Phrase) and annotation.label
        and index.measure(annotation.start.measure).index < first.index <= index.measure(annotation.end.measure).index
        else annotation
        for annotation in annotations.annotations]})


def _make_room_for_checks(toolkit, relayout, index, page_svg, results) -> None:
    from engine import check_display

    base = toolkit.getMEI()
    bottom_staff = max(int(n) for n in re.findall(r'<staffDef\b[^>]*?\bn="(\d+)"', base))
    lines: dict[str, int] = {}
    for _ in range(6):
        needs: dict[str, int] = {}
        for page in range(1, toolkit.getPageCount() + 1):
            layout = PageLayout(page_svg(page), index)
            needs.update(check_display.draw(layout, results, page == toolkit.getPageCount()))
        if not needs:
            return
        for measure_id, more in needs.items():
            lines[measure_id] = lines.get(measure_id, 0) + more
        relayout(check_display.with_room(base, lines, bottom_staff))


def _make_room_for_codes(toolkit, relayout, index, page_svg, annotations, view, role) -> list[PageLayout] | None:
    if not any(isinstance(a, VoiceLeading) and a.label for a in annotations.annotations):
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
            end = mei.index("</measure>", mei.index(f'xml:id="{measure_id}"'))
            room = f'<dir staff="{staff}" tstamp="{tstamp}" place="{place}" type="analysis-room">-{"<lb/>-" * (count - 1)}</dir>'
            mei = mei[:end] + room + mei[end:]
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
            end = roomier.index("</measure>", roomier.index(f'xml:id="{measure}"'))
            spacer = f'<dir staff="{staff}" tstamp="1" place="below" type="analysis-room"><rend fontsize="{math.ceil(height / POINT)}pt">-</rend></dir>'
            roomier = roomier[:end] + spacer + roomier[end:]
        relayout(roomier)
        drawn = None
    return drawn


def _deepest_bar(system: System, measures: list[MeasureGeometry]) -> MeasureGeometry:
    def depth(measure: MeasureGeometry) -> float:
        left, right = min(box.x for box in measure.staves), max(box.right for box in measure.staves)
        return max((box.bottom for box in system.content if left <= box.x and box.right <= right), default=0.0)

    return max(measures, key=depth)


def _piano_version(score: bytes, annotations: AnnotationList, measures: tuple[int, int] | None) -> tuple[bytes, AnnotationList, dict[int, str]]:
    from engine import piano as piano_reduction

    original = score_index(score)
    check(annotations, original)
    refs = [ref for a in annotations.annotations for ref in _note_refs(a)]
    found = [original.find_note(**ref.model_dump()) for ref in refs]
    keep = [(ref.measure, event.onset, event.pitch, event.duration) for ref, event in zip(refs, found)]
    reduced = piano_reduction.reduce(score, measures, keep, original)
    index = score_index(reduced)
    moved = {}
    for ref, event in zip(refs, found):
        try:
            staff = index.find_note(ref.measure, ref.beat, pitch=event.pitch).staff
        except PositionError:
            staff = None
        moved[id(ref)] = ref.model_copy(update={"staff": staff, "pitch": event.pitch})
    pointed = []
    for annotation in annotations.annotations:
        if isinstance(annotation, NonChordTone):
            annotation = annotation.model_copy(update={"note": moved[id(annotation.note)]})
        elif isinstance(annotation, VoiceLeading):
            annotation = annotation.model_copy(update={"from_note": moved[id(annotation.from_note)], "to_note": moved.get(id(annotation.to_note))})
        elif isinstance(annotation, Region) and annotation.staff:
            annotation = annotation.model_copy(update={"staff": None})
        pointed.append(annotation)
    return reduced, annotations.model_copy(update={"annotations": pointed}), {m.number: m.name for m in original.measures}


def _note_refs(annotation) -> list[NoteRef]:
    if isinstance(annotation, NonChordTone):
        return [annotation.note]
    if isinstance(annotation, VoiceLeading):
        return [annotation.from_note, *([annotation.to_note] if annotation.to_note else [])]
    return []


DIR = re.compile(r'<g id="([^"]+)" class="dir">(.*?)</text>', re.S)
RECT = r'class="{}{}bounding-box"[^>]*>\s*<rect x="([-\d.]+)" y="([-\d.]+)" height="([-\d.]+)" width="([-\d.]+)"'


def _move_text_off_stems(toolkit, relayout) -> None:
    mei = toolkit.getMEI()
    crossed = set()
    for page in range(1, toolkit.getPageCount() + 1):
        svg = toolkit.renderToSVG(page)
        stems = [tuple(map(float, box)) for box in re.findall(RECT.format("stem", " "), svg)]
        for id, body in DIR.findall(svg):
            for x, y, h, w in (tuple(map(float, box)) for box in re.findall(RECT.format("text", " "), body)):
                if any(sx < x + w and x < sx + sw and sy < y + h and y < sy + sh for sx, sy, sh, sw in stems):
                    crossed.add(id)
    for id in crossed:
        tag = re.search(rf'<dir\b(?![^>]*type="analysis-room")[^>]*xml:id="{re.escape(id)}"[^>]*>', mei)
        if tag and (side := re.search(r'\bplace="(above|below)"', tag.group(0))):
            flipped = tag.group(0).replace(side.group(0), f'place="{"below" if side.group(1) == "above" else "above"}"')
            mei = mei.replace(tag.group(0), flipped, 1)
    if crossed:
        relayout(mei)


def _with_room_reserved(toolkit, index: ScoreIndex, annotations: AnnotationList) -> str:
    mei = toolkit.getMEI()
    bottom_staff = max(int(n) for n in re.findall(r'<staffDef\b[^>]*?\bn="(\d+)"', mei))
    added: dict[str, list[str]] = {}
    _reserve_numeral_room(added, bottom_staff, index, annotations)
    _reserve_bracket_room(added, bottom_staff, _usable(toolkit), index, annotations)
    return re.sub(r'<measure\b[^>]*?xml:id="([^"]+)".*?(?=</measure>)', lambda measure: measure[0] + "".join(added.get(measure[1], [])), mei, flags=re.S)


def _reserve_numeral_room(added: dict[str, list[str]], bottom_staff: int, index: ScoreIndex, annotations: AnnotationList) -> None:
    key = None
    harmonies = sorted((a for a in annotations.annotations if isinstance(a, Harmony)),
                       key=lambda h: (index.measure(h.at.measure).index, h.at.beat))
    for harmony in harmonies:
        key = harmony.key or key
        label = _widest_label(harmony.label, key)
        measure = index.measure(harmony.at.measure)
        offset = measure.offset_of(harmony.at.beat)
        segment = measure.segment_at(offset)
        added.setdefault(segment.id, []).append(
            f'<harm staff="{bottom_staff}" tstamp="{measure.tstamp_of(segment, offset):g}" place="below" type="analysis-room">{escape(label)}\u00a0\u00a0</harm>'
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


def _reserve_bracket_room(added: dict[str, list[str]], bottom_staff: int, usable: float, index: ScoreIndex, annotations: AnnotationList) -> None:
    def spanned(start: Position, end: Position) -> list[str]:
        first, last = index.measure(start.measure).index, index.measure(end.measure).last_index
        return [segment.id for measure in index.measures for segment in measure.segments if first <= segment.index <= last]

    def at(position: Position) -> str:
        measure = index.measure(position.measure)
        return measure.segment_at(measure.offset_of(position.beat)).id

    for alternative in annotations.annotations:
        if isinstance(alternative, Alternative):
            for segment in spanned(alternative.start, alternative.end):
                added.setdefault(segment, []).append(f'<dir staff="{bottom_staff}" tstamp="1" place="below" type="analysis-room">-<lb/>-</dir>')
    for (segment, staff), height in _room_heights(annotations, levels_above(annotations, index)).items():
        added.setdefault(segment, []).append(_room_spacer(staff, min(height, usable), staff == 1))
    below = {at(mark.at) for mark in annotations.annotations if isinstance(mark, Cadence) or isinstance(mark, Harmony) and mark.function}
    for segment in below:
        added.setdefault(segment, []).append(f'<dir staff="{bottom_staff}" tstamp="1" place="below" type="analysis-room">-<lb/>-</dir>')


def _lay_out(toolkit, mei: str, index: ScoreIndex, measures: tuple[int, int] | None) -> None:
    toolkit.loadData(mei)
    if measures:
        toolkit.select({"measureRange": index.measure_range(*measures)})
    toolkit.redoLayout()


def _room_spacer(staff: int, height: float, top: bool) -> str:
    under = POINT * (1 - ASCENT) * ROOM_LINE_SIZE
    lines = max(1, math.ceil((height - under - POINT * ASCENT * ROOM_TOP_SIZE) / ROOM_LINE))
    size = max(1, math.ceil((height - under - ROOM_LINE * lines) / (POINT * ASCENT)))
    rends = "<lb/>".join([f'<rend fontsize="{size}pt">-</rend>'] + [f'<rend fontsize="{ROOM_LINE_SIZE}pt">-</rend>'] * lines)
    return f'<tempo staff="{staff}" tstamp="1" place="above" type="analysis-room{" top-room" if top else ""}">{rends}</tempo>'


def _room_heights(annotations: AnnotationList, levels: Levels) -> dict[tuple[str, int], float]:
    highest: dict[tuple[str, int], int] = {}
    for mark in annotations.annotations:
        for segment in levels.covered.get(id(mark), []):
            place = segment, level_staff(mark)
            highest[place] = max(highest.get(place, 0), levels.level[id(mark)])
    return {(segment, staff): levels.below(staff, level + 1) + LABEL_PAD for (segment, staff), level in highest.items()}


def _fit_marks(toolkit, relayout, index: ScoreIndex, draw_pages: Callable[[], list[PageLayout]], annotations: AnnotationList,
               layouts: list[PageLayout] | None, output: str) -> list[PageLayout]:
    layouts = layouts or draw_pages()
    if not any(staff == 1 for _, staff in _room_heights(annotations, levels_above(annotations, index))):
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


def _balance_systems(toolkit, index: ScoreIndex, measures: tuple[int, int] | None, annotations: AnnotationList) -> None:
    if toolkit.getPageCount() != 1:
        return
    toolkit.setOptions({"svgBoundingBoxes": False})
    svg = toolkit.renderToSVG(1)
    toolkit.setOptions({"svgBoundingBoxes": True})
    if svg.count('class="system"') < 2 and not output_checks.crushed(PageLayout(toolkit.renderToSVG(1), index)):
        return
    systems = _bars_by_system(svg)
    page = max(system[-1].right - system[0].left for system in systems)
    toolkit.setOptions({"noJustification": True, "svgBoundingBoxes": False})
    toolkit.redoLayout()
    starts_natural = {system[0].id: system[0].right - system[0].left for system in _bars_by_system(toolkit.renderToSVG(1))[1:]}
    toolkit.setOptions({"breaks": "none"})
    toolkit.redoLayout()
    bars = [(bar.id, bar.right - bar.left) for system in _bars_by_system(toolkit.renderToSVG(1)) for bar in system]
    toolkit.setOptions({"noJustification": False, "breaks": "auto", "svgBoundingBoxes": True})
    width = dict(bars)
    opening = [starts_natural[id] - width[id] for id in starts_natural if id in width]
    opening = sum(opening) / len(opening) if opening else 0.0
    natural = [sum(width.get(bar.id, 0.0) for bar in system) for system in systems]
    line = max([page, *(length + (opening if number else 0.0) for number, length in enumerate(natural) if length <= page * MISJUDGED_LINE)])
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
    mei = re.sub(r"<(sb|pb)\b[^>]*/>", "", toolkit.getMEI())
    worded = {found.group(1) for found in re.finditer(r'<measure\b[^>]*xml:id="([^"]+)"(?:(?!</measure>).)*?<verse\b', mei, flags=re.S)}
    rigid = {position for position, (id, _) in enumerate(bars) if id in worded}
    starts = _breaks([width for _, width in bars], line, penalty, opening, opening if measures else 0.0, rigid)
    own_lines = [[id for id, _ in bars[first:last]] for first, last in zip([0, *starts], [*starts, len(bars)])]
    mei = break_before(mei, [of_line[0] for of_line in own_lines[1:]])
    toolkit.setOptions({"breaks": "smart" if measures else "line", "breaksSmartSb": 0.3, "minLastJustification": 0})
    _lay_out(toolkit, mei, index, measures)
    if measures and any(_misjudged(system, width, page, own_lines) for system in _bars_by_system(toolkit.renderToSVG(1))):
        toolkit.setOptions({"breaks": "line"})
        _lay_out(toolkit, mei, index, measures)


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


def _misjudged(bars: list[Bar], width: dict[str, float], page: float, own_lines: list[list[str]]) -> bool:
    of_line = [bar.id for bar in bars]
    if len(of_line) == 1:
        return of_line not in own_lines
    return sum(width.get(id, 0.0) for id in of_line) > page * MISJUDGED_LINE


def _breaks(widths: list[float], line: float, penalty: list[float], opening: float = 0.0, first_opening: float = 0.0,
            rigid: set[int] = frozenset()) -> list[int]:
    starts = _cheapest_breaks(widths, line, penalty, opening, first_opening, set(), rigid)
    lone = _lone_bars(widths, starts, line, opening, first_opening)
    if not lone - rigid:
        return starts
    squeezed = _cheapest_breaks(widths, line, penalty, opening, first_opening, lone - rigid, rigid)
    return squeezed if len(_lone_bars(widths, squeezed, line, opening, first_opening)) < len(lone) else starts


def _cheapest_breaks(widths: list[float], line: float, penalty: list[float], opening: float, first_opening: float,
                     squeezable: set[int], rigid: set[int]) -> list[int]:
    count = len(widths)
    best: list[tuple[float, int]] = [(0.0, -1)] + [(math.inf, -1)] * count
    for end in range(1, count + 1):
        for begin in range(end - 1, -1, -1):
            width = sum(widths[begin:end]) + (opening if begin else first_opening)
            if width > line * MOST_SQUEEZE and end - begin > 1:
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
