import itertools
import json
import re
from pathlib import Path

import pytest
import verovio

from engine import annotate, output_checks, page_key, render
from engine.annotations import AnnotationList
from engine.export import export_romantext
from engine.overlay import Box, PageLayout
from engine.render import engrave, load_toolkit, musicxml_text
from engine.score import ScoreIndex
from server.app import CARD_PAGES
from tests.data_files import data_files
from tests.test_awkward import SCORES

DATA = Path(__file__).parent / "data"
TALL = DATA / "users" / "tall"
CORPUS = sorted({*SCORES.values(), *data_files("*.mxl"), *data_files("*.musicxml")})


def printed_with_checks(path: Path, monkeypatch) -> tuple[list[list[int]], list[tuple[str, list[int]]]]:
    found, reported = [], []
    tallest = output_checks.tallest_system
    monkeypatch.setattr(output_checks, "tallest_system", lambda layouts: found.append(output_checks.systems_off_the_page(layouts)) or tallest(layouts))
    monkeypatch.setattr(output_checks, "report", lambda rule, pages, *_: rule == output_checks.SYSTEM_INSIDE_PAGE and reported.append((rule, pages)))
    annotate.render(path.read_bytes(), AnnotationList(annotations=[])).print_pages()
    return found, reported


@pytest.mark.parametrize("path", CORPUS, ids=lambda path: path.stem)
def test_every_printed_system_lies_inside_its_page(path, monkeypatch):
    _, reported = printed_with_checks(path, monkeypatch)
    assert reported == [(output_checks.SYSTEM_INSIDE_PAGE, [])]


def test_a_box_around_an_empty_line_does_not_shrink_the_printed_page(monkeypatch):
    found, reported = printed_with_checks(DATA / "marks/stanford-op-68-2-bars-20-22-piano.musicxml", monkeypatch)
    assert found == [[]] and reported == [(output_checks.SYSTEM_INSIDE_PAGE, [])]


@pytest.mark.parametrize("name", ["5e1094-orchestra", "4a3d12-orchestra", "9315e5-band"])
def test_a_system_taller_than_the_page_is_fitted_onto_it(name, monkeypatch):
    path = TALL / f"{name}.musicxml"
    if not path.exists():
        pytest.skip(f"{path} is a user's file kept out of the repository")
    found, reported = printed_with_checks(path, monkeypatch)
    assert found[0] != [] and reported == [(output_checks.SYSTEM_INSIDE_PAGE, [])]


@pytest.mark.parametrize("path", [*CORPUS, *sorted(TALL.glob("*.m*"))], ids=lambda path: path.stem)
def test_brackets_stacked_over_every_line_keep_each_printed_system_inside_its_page(path, caplog, monkeypatch):
    score = path.read_bytes()
    bars = [bar.number for bar in ScoreIndex(load_toolkit(score).getMEI()).measures if not bar.is_pickup]
    marks = [{"type": "region", "start": {"measure": bars[first]}, "end": {"measure": bars[min(first + span, len(bars) - 1)]}, "staff": 1,
              "label": f"region {first} {span}"} for first in range(0, len(bars), 3) for span in (1, 2, 3)]
    assert stacking_faults(score, marks, caplog, monkeypatch) == []


@pytest.mark.parametrize("path", [*CORPUS, *sorted(TALL.glob("*.m*"))], ids=lambda path: path.stem)
def test_a_phrase_over_a_region_over_a_callout_on_every_line_stays_inside_the_printed_page(path, caplog, monkeypatch):
    score = path.read_bytes()
    bars = [bar.number for bar in ScoreIndex(load_toolkit(score).getMEI()).measures if not bar.is_pickup]
    groups = [(bars[first], bars[min(first + 3, len(bars) - 1)]) for first in range(0, len(bars), 4)]
    marks = [mark for number, (first, last) in enumerate(groups, 1) for mark in (
        {"type": "callout", "at": {"measure": first}, "number": number},
        {"type": "region", "start": {"measure": first}, "end": {"measure": last}, "label": "pedal on G"},
        {"type": "phrase", "start": {"measure": first}, "end": {"measure": last}, "label": "transition F → C"})]
    assert stacking_faults(score, marks, caplog, monkeypatch) == []


def stacking_faults(score: bytes, marks: list[dict], caplog, monkeypatch, measures=None) -> list[tuple]:
    caplog.set_level("WARNING", logger="engine.output_checks")
    drawn = drawn_layouts(score, marks, measures, monkeypatch)
    faults = sorted((rule, output) for rule, output in failed_rules(caplog)
                    if rule in (output_checks.LABEL_INSIDE_PAGE, output_checks.SYSTEM_INSIDE_PAGE, output_checks.MARKS_FIT))
    for output, layouts in drawn.items():
        for page, layout in enumerate(layouts, 1):
            width, left, top, height = output_checks._frame(layout)
            faults += [("a mark leaves the page", output, page, round(box.x), round(box.y)) for _, _, box in layout.level_marks
                       if box.x + left < 0 or box.right + left > width or box.y + top < 0 or box.bottom + top > height]
            faults += [("a mark crosses the score's text", output, page, round(box.x), round(box.y)) for _, system, box in layout.level_marks
                       for text in layout.score_texts.get(system, []) if crossing(box, text)]
            faults += [("two marks overlap", output, page, round(box.x), round(box.y)) for number, (mark, system, box) in enumerate(layout.level_marks)
                       for other, other_system, other_box in layout.level_marks[number + 1:] if mark != other and system == other_system and crossing(box, other_box)]
    return faults


def crossing(a, b) -> bool:
    return min(a.right, b.right) > max(a.x, b.x) and min(a.bottom, b.bottom) > max(a.y, b.y)


@pytest.mark.parametrize("path", [TALL / "4a3d12-orchestra.musicxml", DATA / "movements" / "choral-songs-02-invalid-page-1.mxl"],
                         ids=["hidden-top-staff", "resting-top-staff"])
def test_the_room_for_marks_stands_over_the_top_staff_shown_on_each_line(path, monkeypatch):
    if not path.exists():
        pytest.skip(f"{path} is a user's file kept out of the repository")
    score = path.read_bytes()
    bars = [bar.number for bar in ScoreIndex(load_toolkit(score).getMEI()).measures if not bar.is_pickup]
    marks = [{"type": "region", "start": {"measure": first}, "end": {"measure": bars[min(number + 3, len(bars) - 1)]}, "label": "pedal on G"}
             for number, first in enumerate(bars) if number % 4 == 0]
    misplaced = []
    for output, layouts in drawn_layouts(score, marks, None, monkeypatch).items():
        for page, layout in enumerate(layouts, 1):
            for _, number, box in layout.level_marks:
                system = layout.systems[number]
                top_line = min(lines.y for measure in system.measures for lines in measure.numbered.values())
                for measure in system.measures:
                    room = measure.rooms.get(1)
                    if measure.x1 > box.x + 90 and measure.x0 < box.right - 90 and (room is None or room.bottom > top_line + 1):
                        misplaced.append((output, page, measure.id))
    assert misplaced == []


def test_two_long_labels_on_neighbouring_beats_do_not_overlap(caplog, monkeypatch):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    marks = [{"type": "region", "start": {"measure": 1, "beat": 1}, "end": {"measure": 1, "beat": 2}, "staff": 1,
              "label": "extended tonic pedal with a prolonged upper neighbour"},
             {"type": "region", "start": {"measure": 1, "beat": 2}, "end": {"measure": 1, "beat": 3}, "staff": 1,
              "label": "extended dominant pedal with a prolonged upper neighbour"}]
    assert stacking_faults(score, marks, caplog, monkeypatch, (1, 4)) == []


@pytest.mark.parametrize("second, overlapping", [("G: V65 I43", False), ("G: viio65/viio viio43/viio", True)])
def test_the_figures_of_one_chord_of_a_second_reading_are_one_label_and_two_chords_on_each_other_are_not(second, overlapping, caplog):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    marks = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "C"}, {"type": "harmony", "at": {"measure": 1, "beat": 1.5}, "label": "V"},
             {"type": "alternative", "start": {"measure": 1, "beat": 1}, "end": {"measure": 1}, "label": second}]
    assert ((output_checks.TEXTS_APART, "card") in drawn_failures(score, marks, caplog, (1, 4))) == overlapping


def stacked_over(bars: list[int]) -> list[dict]:
    return [mark for number, bar in enumerate(bars, 1) for mark in (
        {"type": "callout", "at": {"measure": bar}, "number": number},
        {"type": "region", "start": {"measure": bar - 1}, "end": {"measure": bar + 1}, "label": "pedal on G"},
        {"type": "phrase", "start": {"measure": bar - 2}, "end": {"measure": bar + 2}, "label": "transition F → C"})]


def test_marks_stacked_over_every_boxed_rehearsal_letter_keep_clear_of_the_letters(caplog, monkeypatch):
    path = TALL / "066403-concert-band-25-staves.mxl"
    if not path.exists():
        pytest.skip(f"{path} is a user's file kept out of the repository")
    lettered = [13, 20, 29, 37, 43, 53, 61, 69, 77, 89, 97, 105, 113, 119]
    assert stacking_faults(path.read_bytes(), stacked_over(lettered), caplog, monkeypatch) == []


OVERLONG = "extended tonic pedal " * 100


def test_a_label_wider_than_the_line_is_wrapped_inside_the_page(caplog, monkeypatch):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    marks = [{"type": "region", "start": {"measure": 1}, "end": {"measure": 2}, "staff": 1, "label": OVERLONG.strip()}]
    assert stacking_faults(score, marks, caplog, monkeypatch, (1, 4)) == []


def test_marks_taller_than_the_printed_page_are_reported_and_still_drawn(caplog, monkeypatch):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    marks = [{"type": "region", "start": {"measure": 1}, "end": {"measure": 2}, "staff": 1, "label": (OVERLONG * 5).strip()}]
    caplog.set_level("WARNING", logger="engine.output_checks")
    drawn = drawn_layouts(score, marks, (1, 4), monkeypatch)
    assert (output_checks.MARKS_FIT, "PDF") in failed_rules(caplog)
    assert all(layout.level_marks for layout in drawn["PDF"][:1])


def test_a_label_on_a_narrower_line_is_wrapped_to_that_line(caplog, monkeypatch):
    path = TALL / "4a3d12-orchestra.musicxml"
    if not path.exists():
        pytest.skip(f"{path} is a user's file kept out of the repository")
    label = " ".join(["extended tonic pedal"] * 10 + ["on the dominant"])
    marks = [{"type": "region", "start": {"measure": 20, "beat": 3}, "end": {"measure": 23}, "label": label}]
    outside = []
    for output, layouts in drawn_layouts(path.read_bytes(), marks, None, monkeypatch).items():
        for page, layout in enumerate(layouts, 1):
            for string, box in layout.texts:
                line = min((system for system in layout.systems if system.staff_top > box.bottom), key=lambda system: system.staff_top, default=None)
                if string in label and line:
                    x, right, left, edge = map(round, (box.x, box.right, line.left, line.right))
                    if x < left or right > edge:
                        outside.append((output, page, x, right, left, edge))
    assert outside == []


def test_a_room_never_grows_taller_than_the_page(caplog, monkeypatch):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    marks = [{"type": "region", "start": {"measure": 1}, "end": {"measure": 2}, "staff": 1, "label": (OVERLONG * 5).strip()}]
    drawn = drawn_layouts(score, marks, (1, 4), monkeypatch)
    paper = annotate.PRINT_OPTIONS["pageHeight"] * annotate.UNIT
    assert [(page, round(room.height)) for page, layout in enumerate(drawn["PDF"], 1)
            for measure in layout.measures.values() for room in measure.rooms.values() if room.height > paper] == []


def test_a_fit_whose_corrected_layout_moves_a_line_break_keeps_the_measured_lines_and_reports_it(caplog, monkeypatch):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    marks = [{"type": "region", "start": {"measure": 1}, "end": {"measure": 2}, "staff": 1, "label": " ".join(["extended tonic pedal"] * 8)}]
    measured = {output: annotate._line_starts(layouts) for output, layouts in drawn_layouts(score, marks, (1, 4), monkeypatch).items()}
    with_rooms = annotate._with_rooms

    def with_a_moved_break(mei, staves, heights):
        mei = with_rooms(mei, staves, heights)
        second = mei.index("<measure ", mei.index("<measure ") + 1)
        return mei[:second] + "<sb />" + mei[second:] if heights else mei

    monkeypatch.setattr(annotate, "_with_rooms", with_a_moved_break)
    caplog.set_level("WARNING", logger="engine.output_checks")
    delivered = {output: annotate._line_starts(layouts) for output, layouts in drawn_layouts(score, marks, (1, 4), monkeypatch).items()}
    assert delivered == measured
    assert {(output_checks.MARKS_FIT, "card"), (output_checks.MARKS_FIT, "PDF")} <= failed_rules(caplog)


def test_a_room_still_short_after_the_first_correction_is_corrected_once_more(caplog, monkeypatch):
    score = (DATA / "chopin_nocturne_op9_no2.mxl").read_bytes()
    bars = [bar.number for bar in ScoreIndex(load_toolkit(score).getMEI()).measures if not bar.is_pickup]
    marks = [{"type": "region", "start": {"measure": bars[first]}, "end": {"measure": bars[min(first + span, len(bars) - 1)]}, "staff": 1,
              "label": f"region {first} {span}"} for first in range(0, len(bars), 3) for span in (1, 2, 3)]
    refitted = []
    monkeypatch.setattr(annotate.log, "info", lambda message, *values: refitted.append(message % values))
    assert stacking_faults(score, marks, caplog, monkeypatch) == []
    assert any("refitted once more" in message for message in refitted)


def test_the_delivered_check_reports_a_rehearsal_box_reaching_into_a_mark(monkeypatch):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    layout = drawn_layouts(score, [{"type": "callout", "at": {"measure": 2}, "number": 1}], (1, 4), monkeypatch)["PDF"][0]
    assert not output_checks.marks_unfitted(layout)
    _, system, mark = layout.level_marks[0]
    layout.score_texts.setdefault(system, []).append(Box(mark.x, mark.y - REHEARSAL_BOX + 60, REHEARSAL_BOX, REHEARSAL_BOX))
    assert output_checks.marks_unfitted(layout)


def test_the_delivered_check_reports_a_text_of_the_next_line_reaching_into_a_mark(monkeypatch):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    layout = drawn_layouts(score, [{"type": "callout", "at": {"measure": 2}, "number": 1}], (1, 4), monkeypatch)["PDF"][0]
    assert not output_checks.marks_unfitted(layout)
    _, system, mark = layout.level_marks[0]
    layout.score_texts.setdefault(system + 1, []).append(Box(mark.x, mark.y, mark.width, mark.height))
    assert output_checks.marks_unfitted(layout)


def test_a_fit_whose_corrected_layout_hides_a_staff_below_the_top_keeps_the_measured_staves_and_reports_it(caplog, monkeypatch):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    marks = [{"type": "region", "start": {"measure": 1}, "end": {"measure": 2}, "staff": 1, "label": " ".join(["extended tonic pedal"] * 8)}]

    def shown(layouts):
        return [(measure.id, sorted(measure.numbered)) for layout in layouts for system in layout.systems for measure in system.measures]

    measured = {output: shown(layouts) for output, layouts in drawn_layouts(score, marks, (1, 4), monkeypatch).items()}
    with_rooms = annotate._with_rooms

    def without_staff_2_in_bar_2(mei, staves, heights):
        mei = with_rooms(mei, staves, heights)
        second = mei.index("<measure ", mei.index("<measure ") + 1)
        end = mei.index("</measure>", second)
        return mei[:second] + re.sub(r'<staff\b[^>]*\bn="2".*?</staff>', "", mei[second:end], flags=re.S) + mei[end:] if heights else mei

    monkeypatch.setattr(annotate, "_with_rooms", without_staff_2_in_bar_2)
    caplog.set_level("WARNING", logger="engine.output_checks")
    delivered = {output: shown(layouts) for output, layouts in drawn_layouts(score, marks, (1, 4), monkeypatch).items()}
    assert delivered == measured
    assert {(output_checks.MARKS_FIT, "card"), (output_checks.MARKS_FIT, "PDF")} <= failed_rules(caplog)


DENSE_STACK = [{"type": "region", "start": {"measure": 1}, "end": {"measure": 2}, "staff": 1, "label": f"layer {number}"} for number in range(60)]


def test_the_first_room_for_a_dense_stack_is_no_taller_than_the_page(monkeypatch):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    toolkit = load_toolkit(score, annotate.ANNOTATED_OPTIONS)
    options = toolkit.getOptions()
    usable = (options["pageHeight"] - options["pageMarginTop"] - options["pageMarginBottom"]) * annotate.UNIT
    heights = []
    spacer = annotate._room_spacer
    monkeypatch.setattr(annotate, "_room_spacer", lambda staff, height, top: (heights.append(height), spacer(staff, height, top))[1])
    index = ScoreIndex(toolkit.getMEI())
    lowest = {segment.id: 2 for measure in index.measures for segment in measure.segments}
    annotate._with_room_reserved(toolkit.getMEI(), lowest, annotate._usable(toolkit), index, AnnotationList.model_validate({"annotations": DENSE_STACK}))
    assert heights and max(heights) <= usable


def test_a_fit_that_falls_back_keeps_the_room_no_taller_than_its_page(monkeypatch):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    with_rooms, fit = annotate._with_rooms, annotate._fit_marks

    def with_a_moved_break(mei, staves, heights):
        mei = with_rooms(mei, staves, heights)
        second = mei.index("<measure ", mei.index("<measure ") + 1)
        return mei[:second] + "<sb />" + mei[second:] if heights else mei

    tall = []

    def measured(toolkit, *rest):
        options = toolkit.getOptions()
        usable = (options["pageHeight"] - options["pageMarginTop"] - options["pageMarginBottom"]) * annotate.UNIT
        layouts = fit(toolkit, *rest)
        tall.extend((rest[-1], round(room.height), round(usable)) for layout in layouts for measure in layout.measures.values()
                    for room in measure.rooms.values() if room.height > usable + annotate.UNIT)
        return layouts

    monkeypatch.setattr(annotate, "_with_rooms", with_a_moved_break)
    monkeypatch.setattr(annotate, "_fit_marks", measured)
    drawn_layouts(score, DENSE_STACK, (1, 4), monkeypatch)
    assert tall == []

REHEARSAL_BOX = 512


def test_a_mark_is_placed_above_a_rehearsal_box_that_starts_above_the_baseline(monkeypatch):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    callout = [{"type": "callout", "at": {"measure": 2}, "number": 1}]
    init = PageLayout.__init__
    monkeypatch.setattr(PageLayout, "__init__", lambda layout, svg, index: (setattr(layout, "source", svg), init(layout, svg, index))[1])
    drawn = drawn_layouts(score, callout, (1, 4), monkeypatch)["PDF"][0]
    _, system, mark = drawn.level_marks[0]
    layout = PageLayout(drawn.source, drawn.index)
    letter = Box(mark.x, mark.bottom - 60, REHEARSAL_BOX, REHEARSAL_BOX)
    assert letter.y < min(measure.rooms[1].bottom for measure in layout.systems[system].measures if 1 in measure.rooms)
    layout.systems[system].content.append(letter)
    layout.draw(AnnotationList.model_validate({"annotations": callout}))
    assert [box for _, _, box in layout.level_marks if crossing(box, letter)] == []


def test_the_printed_key_goes_on_the_first_page_with_music_when_pages_without_music_stand_around_it():
    score = (DATA / "chopin_prelude_op28_no4_reading.musicxml").read_bytes()
    toolkit = load_toolkit(score, annotate.ANNOTATED_OPTIONS)
    index = ScoreIndex(toolkit.getMEI())
    blank = verovio.toolkit()
    blank.loadData(re.sub(r"<section\b.*</section>", "<section />", toolkit.getMEI(), flags=re.S))
    pages = [PageLayout(blank.renderToSVG(1), index), PageLayout(toolkit.renderToSVG(1), index), PageLayout(blank.renderToSVG(1), index)]
    marks = AnnotationList.model_validate({"annotations": [{"type": "region", "start": {"measure": 1}, "end": {"measure": 3}, "label": "pedal on E"}]})
    for page in pages:
        page.draw(marks, "all", None)
    keyed = page_key.first_page_with_music(pages)
    assert keyed is pages[1] and page_key.draw(pages, keyed, foot=annotate.FOOT_MARGIN * annotate.UNIT)
    assert "page-key" in keyed.to_svg()


def test_a_key_that_is_short_of_room_is_set_smaller_before_a_line_of_music_moves_to_the_next_page():
    score_path, analysis_path = ANALYSED["bach-bwv404"]
    marks = AnnotationList.model_validate({"annotations": json.loads(analysis_path.read_text())["annotations"]})
    page = annotate.render(score_path.read_bytes(), marks, key=True).layouts[0]
    room = page_key._sheet_bottom(page) - page.systems[-1].bottom()
    left, right = page_key.edges(page)
    loose, tight = (page_key.height([page], left, right, size) for size in (page_key.PRINT_SIZE, page_key.SMALLEST_SIZE))
    assert tight < loose
    assert page_key.largest_size([page], page, room - loose) == page_key.PRINT_SIZE
    assert page_key.SMALLEST_SIZE <= page_key.largest_size([page], page, room - (loose + tight) / 2) < page_key.PRINT_SIZE
    assert page_key.largest_size([page], page, room) == page_key.SMALLEST_SIZE


ANALYSED = {
    "mozart-k545-1": (DATA / "mozart-k545-1-simulated-scan-reading.musicxml", DATA / "analyses" / "mozart-k545-1-sonnet.json"),
    "bach-bwv404": (DATA / "part_writing_bwv404.musicxml", DATA / "check_display" / "bach-reviewed.json"),
}


@pytest.mark.parametrize("name", list(ANALYSED))
def test_printing_a_real_analysis_never_takes_more_pages_than_its_layout_before_the_fit(name, monkeypatch):
    score_path, analysis_path = ANALYSED[name]
    score = score_path.read_bytes()
    index = ScoreIndex(load_toolkit(score).getMEI())
    annotations = AnnotationList.model_validate({"annotations": json.loads(analysis_path.read_text())["annotations"]})
    laid_out = []
    tallest = output_checks.tallest_system
    monkeypatch.setattr(output_checks, "tallest_system", lambda layouts: laid_out.append(len(layouts)) or tallest(layouts))
    engraving, _, _ = annotate.leave_out_rejected(lambda kept: annotate.render(score, kept, key=True), annotations,
                                                  lambda given: annotate.by_number(given, index))
    printed = engraving.print_pages()
    assert len(printed) <= laid_out[0]


@pytest.mark.parametrize("path", CORPUS, ids=lambda path: path.stem)
def test_no_system_break_is_drawn_inside_an_ending(path, monkeypatch):
    balanced, laid_out = annotate._balance_systems, []

    def balance(toolkit, *rest):
        balanced(toolkit, *rest)
        laid_out.append(toolkit.getMEI())

    monkeypatch.setattr(annotate, "_balance_systems", balance)
    annotate.render(path.read_bytes(), AnnotationList(annotations=[]))
    assert laid_out and not re.search(r"<ending\b[^>]*>\s*<sb\b", laid_out[0])


@pytest.mark.parametrize("bars", [4, 6, 8, 46])
@pytest.mark.parametrize("path", CORPUS, ids=lambda path: path.stem)
def test_a_passage_has_the_lines_chosen_for_it_on_the_card_and_in_the_pdf(path, bars, monkeypatch):
    chosen, choose = [], annotate._breaks

    def watched_choice(widths, *args):
        starts = choose(widths, *args)
        chosen.append([end - start for start, end in zip([0, *starts], [*starts, len(widths)])])
        return starts

    monkeypatch.setattr(annotate, "_breaks", watched_choice)
    score = path.read_bytes()
    numbers = [measure.number for measure in ScoreIndex(load_toolkit(score).getMEI()).measures if measure.number > 0][:bars]
    engraving = annotate.render(score, AnnotationList(annotations=[]), measures=(numbers[0], numbers[-1]))
    card, pdf = ([len(line) for svg in pages for line in annotate._bars_by_system(svg)] for pages in (engraving.svgs, engraving.print_pages()))
    assert card == pdf and (not chosen or chosen[-1] == card)


@pytest.mark.parametrize("bars", [4, 8, 46])
@pytest.mark.parametrize("path", CORPUS, ids=lambda path: path.stem)
def test_a_passage_has_every_tie_the_engraver_alone_draws_for_it(path, bars):
    score = path.read_bytes()
    index = ScoreIndex(load_toolkit(score, print_pedals=True).getMEI())
    numbers = [measure.number for measure in index.measures if measure.number > 0][:bars]
    alone = load_toolkit(score, print_pedals=True)
    alone.select({"measureRange": index.measure_range(numbers[0], numbers[-1])})
    alone.redoLayout()
    ties = lambda pages: set(re.findall(r'<g id="([^"]+)" class="tie">\s*<path', "".join(pages)))
    engraving = annotate.render(score, AnnotationList(annotations=[]), measures=(numbers[0], numbers[-1]))
    wanted = ties(alone.renderToSVG(page) for page in range(1, alone.getPageCount() + 1))
    assert (wanted - ties(engraving.svgs), wanted - ties(engraving.print_pages())) == (set(), set())


def drawn_layouts(score: bytes, marks: list[dict], measures: tuple[int, int], monkeypatch) -> dict[str, list]:
    drawn, check = {}, output_checks.check_drawing

    def keep(layouts, output, analysed):
        drawn[output] = layouts
        check(layouts, output, analysed)

    monkeypatch.setattr(output_checks, "check_drawing", keep)
    given = AnnotationList.model_validate({"annotations": marks})
    annotate.render(score, given, measures=measures, key=True, preview_pages=CARD_PAGES).print_pages()
    return drawn


@pytest.mark.parametrize("path", CORPUS, ids=lambda path: path.stem)
def test_a_bracket_over_one_staff_leaves_no_bar_alone_and_no_bars_crushed(path, monkeypatch):
    score = path.read_bytes()
    bars = ScoreIndex(load_toolkit(score).getMEI()).measures[:9]
    start = next(bar for bar in bars if not bar.is_pickup)
    marks = [{"type": "region", "start": {"measure": start.number}, "end": {"measure": bars[-1].number}, "staff": 1,
              "label": "left hand slides down by half steps"}]
    pickup = {segment.id for segment in bars[0].segments} if bars[0].is_pickup else set()
    for output, layouts in drawn_layouts(score, marks, (bars[0].number, bars[-1].number), monkeypatch).items():
        systems = [system for layout in layouts for system in layout.systems]
        lone_pickup = len(systems) > 1 and {measure.id for measure in systems[0].measures} <= pickup
        crushed = [gap for layout in layouts for gap in output_checks.note_spacing(layout) if gap < output_checks.CRUSHED_GAP]
        assert (output, lone_pickup, crushed) == (output, False, [])


USERS = DATA / "users" / "output-checks"


def failed_rules(caplog) -> set[tuple[str, str]]:
    return {(found[1], found[2]) for message in caplog.messages
            if (found := re.match(r"output check failed: (.+) \((?:(\w+) )?pages", message))}


def drawn_failures(score: bytes, marks: list[dict], caplog, measures=None, view: str = "all", shaded_bars=()) -> set[tuple[str, str]]:
    caplog.set_level("WARNING", logger="engine.output_checks")
    index = ScoreIndex(load_toolkit(score).getMEI())
    given = AnnotationList.model_validate({"annotations": marks})
    engraving, _, _ = annotate.leave_out_rejected(lambda kept: annotate.render(score, kept, measures=measures, view=view, key=True,
                                                                               shaded_bars=shaded_bars, preview_pages=CARD_PAGES),
                                                  given, lambda marks: annotate.by_number(marks, index))
    engraving.print_pages()
    return failed_rules(caplog)


def without_our_labels(exported: bytes) -> bytes:
    score = re.sub(rb'<lyric\b[^>]*name="roman-analysis[^"]*"[^>]*>.*?</lyric>', b"", exported, flags=re.S)
    return re.sub(rb'<direction placement="below"><direction-type><words>[^<]*</words></direction-type><offset>[^<]*</offset>'
                  rb'<staff>\d+</staff></direction>', b"", score)


def user_call(name: str) -> tuple[bytes, list[dict], tuple[int, int] | None]:
    from engine.comparison import from_romantext
    from engine.render import parse_measures

    folder = USERS / name
    if not folder.exists():
        pytest.skip(f"{folder} is a user's call kept out of the repository")
    score = without_our_labels(next(folder.glob("*.musicxml")).read_bytes())
    marks, key = [], None
    for label in from_romantext(next(folder.glob("*.rntxt")).read_text() if list(folder.glob("*.rntxt")) else ""):
        mark = {"type": "harmony", "at": {"measure": label.measure, "beat": label.beat}, "label": label.figure}
        if label.key != key:
            mark["key"] = key = label.key
        marks.append(mark)
    if (folder / "extra.json").exists():
        marks += json.loads((folder / "extra.json").read_text())
    named = re.search(r"range=(\S+)", (folder / "call.txt").read_text())[1]
    return score, marks, ScoreIndex(load_toolkit(score).getMEI()).numbers(parse_measures(named))


def test_a_real_analysis_on_a_clean_score_fails_no_check(chopin, chopin_annotations, caplog):
    assert drawn_failures(chopin, chopin_annotations.model_dump()["annotations"], caplog, (1, 8)) == set()


@pytest.mark.parametrize("path", data_files("seconds/*.musicxml"), ids=lambda path: path.stem)
def test_chords_with_neighbouring_notes_are_not_taken_for_crushed_notes(path, caplog):
    assert drawn_failures(path.read_bytes(), [], caplog, view="clean") == set()


def all_bars_but_the_last_on_one_line(path: Path) -> PageLayout:
    toolkit = load_toolkit(path.read_bytes(), annotate.ANNOTATED_OPTIONS | {"breaks": "encoded"})
    *bars, last = re.sub(r"<[sp]b\b[^>]*/>", "", toolkit.getMEI()).split("<measure ")
    toolkit.loadData("<measure ".join(bars) + "<sb/><measure " + last)
    layout = PageLayout(toolkit.renderToSVG(1), ScoreIndex(toolkit.getMEI()))
    assert len(layout.systems) == 2
    return layout


def test_all_bars_but_the_last_pressed_onto_one_line_are_crushed():
    assert output_checks.crushed(all_bars_but_the_last_on_one_line(DATA / "triplet_mayer.musicxml"))


def test_wide_chords_standing_in_each_other_are_crushed():
    layout = all_bars_but_the_last_on_one_line(DATA / "crushed/boulanger-les-lilas-bars-29-42.musicxml")
    assert min(output_checks.note_spacing(layout)) > output_checks.CRUSHED_GAP and output_checks.crushed(layout)


def test_a_sign_the_file_puts_dozens_of_beats_before_its_bar_is_drawn_in_its_bar(caplog):
    score = (DATA / "marks/webern-op-3-2-bars-1-4.musicxml").read_bytes()
    assert drawn_failures(score, [], caplog, view="clean") == set()


def test_a_number_in_a_web_address_is_no_junk(caplog):
    assert drawn_failures((DATA / "words/mayer-quartet-bar-1.musicxml").read_bytes(), [], caplog, view="clean") == set()


def test_a_sign_drawn_beside_the_paper_is_told(caplog):
    toolkit = verovio.toolkit()
    toolkit.setOptions(annotate.ANNOTATED_OPTIONS | {"breaks": "auto"})
    toolkit.loadData((DATA / "marks/webern-op-3-2-bars-1-4.musicxml").read_text())
    output_checks.check_drawing([PageLayout(toolkit.renderToSVG(1), ScoreIndex(toolkit.getMEI()))], "card", False)
    assert failed_rules(caplog) == {(output_checks.SIGN_INSIDE_PAGE, "card")}


def test_a_bar_played_on_the_other_staff_before_a_clef_keeps_its_staff_lines(caplog):
    score = (DATA / "clefs/debussy-mandoline-bars-1-6.musicxml").read_bytes()
    assert drawn_failures(score, [], caplog, view="clean") == set()


def test_brackets_stacked_over_the_first_line_of_a_printed_page_stay_on_the_page(caplog):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    marks = json.loads((DATA / "analyses" / "mozart-k545-1-sonnet.json").read_text())["annotations"]
    marks = [{**mark, "type": "region"} if mark["type"] == "phrase" else mark for mark in marks]
    assert not {(output_checks.LABEL_INSIDE_PAGE, "PDF"), (output_checks.SYSTEM_INSIDE_PAGE, "PDF")} & drawn_failures(score, marks, caplog)


@pytest.mark.parametrize("shaded", [[], [2]])
def test_a_drawing_whose_view_hides_every_mark_says_no_analysis_was_drawn(caplog, shaded):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    harmonies = [mark for mark in json.loads((DATA / "analyses" / "mozart-k545-1-sonnet.json").read_text())["annotations"]
                 if mark["type"] == "harmony"]
    assert drawn_failures(score, harmonies, caplog, view="form", shaded_bars=shaded) == {(output_checks.ANALYSIS_DRAWN, "card"),
                                                                       (output_checks.ANALYSIS_DRAWN, "PDF")}


@pytest.mark.parametrize("call, rules", [
    ("2026-11-19-152824", {output_checks.NO_JUNK_TEXT}),
    ("2026-11-23-071311", {output_checks.PAGE_WITHIN_PAPER}),
], ids=["junk-frets", "seven-sheet-card"])
def test_each_drawing_check_fails_on_the_users_page_it_was_made_for(call, rules, caplog):
    score, marks, measures = user_call(call)
    assert {rule for rule, _ in drawn_failures(score, marks, caplog, measures)} == rules


def test_staves_the_file_hides_keep_their_lines_on_a_users_page_and_the_check_sees_them_go(caplog, monkeypatch):
    score, marks, measures = user_call("2026-11-26-004035")
    assert drawn_failures(score, marks, caplog, measures) == set()
    monkeypatch.setattr(render, "_show_every_staff", lambda root: False)
    render._repairs.clear()
    assert {rule for rule, _ in drawn_failures(score, marks, caplog, measures)} == {output_checks.STAFF_LINES_IN_EVERY_BAR}


def test_brackets_over_one_staff_no_longer_crush_a_users_thirty_bars_into_one_line(caplog):
    score, marks, measures = user_call("2026-11-22-165543")
    assert drawn_failures(score, marks, caplog, measures) == set()


def test_numerals_under_a_staff_with_words_are_drawn_below_the_words(caplog):
    score, marks, measures = user_call("2026-11-23-053445")
    assert drawn_failures(score, marks, caplog, measures) == set()


SUNG = [path for path in [*CORPUS, *sorted(DATA.glob("movements/*.mxl")), *sorted(DATA.glob("lyrics/*.musicxml"))] if "<lyric" in musicxml_text(path.read_bytes())]


@pytest.mark.parametrize("path", SUNG, ids=lambda path: path.stem)
def test_numerals_on_every_bar_of_a_sung_score_meet_no_words(path, caplog):
    score = path.read_bytes()
    bars = [bar for bar in ScoreIndex(load_toolkit(score).getMEI()).measures if not bar.is_pickup][:8]
    marks = [{"type": "harmony", "at": {"measure": bar.number}, "label": "V65/V", **({"key": "C"} if not number else {})}
             for number, bar in enumerate(bars)]
    assert output_checks.TEXTS_APART not in {rule for rule, _ in drawn_failures(score, marks, caplog, (bars[0].number, bars[-1].number))}


@pytest.mark.parametrize("measures", [None, (13, 32)], ids=["whole-piece", "silent-bars"])
def test_a_score_of_many_staves_whose_bars_fall_silent_in_every_part_draws_a_staff_in_every_system(measures, caplog):
    score = (DATA / "users" / "tall" / "7tcqtg-silent-middle.musicxml").read_bytes()
    drawn_failures(score, [{"type": "harmony", "at": {"measure": (measures or (1,))[0], "beat": 1}, "label": "I", "key": "G"}], caplog, measures)
    systems = [system for svg in engrave(score, measures).svgs for system in svg.split('class="system"')[1:]]
    assert systems and all('class="staff' in system for system in systems)


def test_a_download_that_does_not_read_back_is_logged(caplog):
    if not USERS.exists():
        pytest.skip(f"{USERS} holds users' files kept out of the repository")
    caplog.set_level("WARNING", logger="engine.output_checks")
    output_checks.check_download("RomanText", (USERS / "downloads" / "valid.rntxt").read_bytes())
    output_checks.check_download("MIDI", b"not a MIDI file")
    output_checks.check_download("RomanText", (USERS / "downloads" / "invalid.rntxt").read_bytes())
    assert caplog.messages == ["output check failed: the MIDI download reads back (pages 1)",
                               "output check failed: the RomanText download reads back (pages 1)"]


KEY_CALLS = DATA / "users" / "key-words"


@pytest.mark.parametrize("call, opens_now", [("2026-11-23-125856", True), ("2026-11-23-132735", False), ("2026-11-25-115556", True)],
                         ids=["words", "german-and-numeral-characters", "short-form"])
def test_a_real_call_with_keys_in_words_keeps_them_in_its_text_download_and_in_figured_bass(call, opens_now):
    folder = KEY_CALLS / call
    if not folder.exists():
        pytest.skip(f"{folder} is a user's call kept out of the repository")
    score = without_our_labels(next(folder.glob("*.musicxml")).read_bytes())
    marks = json.loads((folder / "annotations.json").read_text())
    exported = export_romantext(score, marks)
    assert not output_checks.download_reads_back("RomanText", next(folder.glob("*.rntxt")).read_bytes())
    assert all(output_checks.romantext_keys(exported.decode()))
    assert output_checks.download_reads_back("RomanText", exported) == opens_now
    annotate.check(AnnotationList.model_validate({"style": "figured_bass", **marks}), ScoreIndex(load_toolkit(score).getMEI()))


@pytest.mark.parametrize("keys, logged", [(["e", "F minor", "As-dur"], []), (["e", "D / modal"], [output_checks.KEYS_READ])])
def test_a_key_that_cannot_be_read_is_logged(keys, logged, caplog):
    caplog.set_level("WARNING", logger="engine.output_checks")
    output_checks.check_keys(keys)
    assert [message.removeprefix("output check failed: ").removesuffix(" (pages 1)") for message in caplog.messages] == logged


@pytest.mark.parametrize("reading, read, rule", [
    ("5FAF171233037E83N", 2, output_checks.READING_HAS_NOTES),
    ("3ED952D76B623E3BN", 4, output_checks.READING_PAGES),
], ids=["no-pitched-notes", "39-pages-from-4"])
def test_each_reading_check_fails_on_the_users_reading_it_was_made_for(reading, read, rule, caplog):
    path = USERS / "readings" / f"{reading}.musicxml"
    if not path.exists():
        pytest.skip(f"{path} is a user's reading kept out of the repository")
    caplog.set_level("WARNING", logger="engine.output_checks")
    score = path.read_bytes()
    output_checks.check_reading(score, read, annotate.render(score, AnnotationList(annotations=[])).page_count)
    assert rule in {found for found, _ in failed_rules(caplog)}


def test_a_check_that_cannot_read_its_input_is_logged_and_stops_nothing(caplog):
    caplog.set_level("WARNING", logger="engine.output_checks")
    output_checks.check_reading((Path(__file__).parent / "data" / "chopin_nocturne_op9_no2.mxl").read_bytes(), 1, 1)
    assert caplog.messages == ["output check not run: check_reading (ParseError)"]


def a_fault_line_in_every_bar(score: bytes, bars: int) -> tuple[list[dict], tuple[int, int]]:
    from engine import part_writing

    index = ScoreIndex(load_toolkit(score).getMEI())
    table = part_writing._chorale(index)
    pairs = list(itertools.combinations(table.voices, 2))
    numbers = [bar.number for bar in index.measures if not bar.is_pickup][:bars]
    marks = []
    for bar in numbers:
        upper, lower = pairs[bar % len(pairs)]
        moments = [(place, row) for place, row in table.rows if place[0] == bar and row[upper] and row[lower]][:2]
        if len(moments) < 2:
            continue
        for number, voice in enumerate((upper, lower)):
            ends = [{"measure": bar, "beat": place[1], "staff": voice[0], "pitch": row[voice][0].pitch} for place, row in moments]
            marks.append({"type": "voice_leading", "kind": "line", "from_note": ends[0], "to_note": ends[1], **({"label": "P5"} if number else {})})
    return marks, (numbers[0], numbers[-1])


CHORALES = sorted(DATA.glob("part_writing_bwv*.musicxml"))


@pytest.mark.parametrize("path", CHORALES, ids=lambda path: path.stem)
def test_part_writing_labels_on_a_sung_chorale_meet_no_words(path, caplog):
    score = path.read_bytes()
    marks, measures = a_fault_line_in_every_bar(score, 8)
    failures = drawn_failures(score, marks, caplog, measures, view="voice_leading")
    assert output_checks.TEXTS_APART not in {rule for rule, _ in failures}
