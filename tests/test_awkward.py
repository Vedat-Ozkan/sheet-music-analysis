import gzip
import io
import re
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from engine import annotate, correct, notes, page_key, piano, reduce
from engine.annotate import render
from engine.annotations import Alternative, AnnotationList
from engine.check_analysis import ClarificationNeeded, from_musicxml, from_text, student_labels
from engine.check_analysis import as_text as student_check
from engine.export import export_musicxml
from engine.part_writing import applies, as_text, check
from engine.performance import marked_index, perform
from engine.overlay import NotOnPage, S
from engine.read_pdf import problem_spots
from engine.render import Engraving, ScoreError, load_toolkit, musicxml_file, musicxml_text, require_notes
from engine.score import PositionError, ScoreIndex
from tests.data_files import data_files

DATA = Path(__file__).parent / "data"
SCORES = {
    "pickup-repeat-split": DATA / "part_writing_bwv303.musicxml",
    "key-change-tuplets": DATA / "triplet_brahms_fruhlingstrost.musicxml",
    "compound-6-8-grace": DATA / "export-mozart-k458.musicxml",
    "compound-9-8": DATA / "export-debussy-clair.musicxml",
    "tuplets-6-8": DATA / "triplet_hensel.musicxml",
    "tuplets-4-4": DATA / "triplet_mayer.musicxml",
    "grace-mixed-meter": DATA / "chopin_nocturne_op9_no2.mxl",
    "cross-staff": DATA / "export-brahms-118-2.musicxml",
    "two-parts": DATA / "cadential_64.musicxml",
    "four-parts-pickup": DATA / "part_writing_motion.musicxml",
    "pdf-reading-prelude": DATA / "chopin_prelude_op28_no4_reading.musicxml",
    "pdf-reading-overrun": DATA / "awkward" / "kinkel-op8-5-trennung-reading.musicxml",
    "additive-and-mixed-meters": DATA / "awkward" / "additive-and-mixed-meters.musicxml",
}
TWO_HANDS = {"compound-9-8", "grace-mixed-meter", "cross-staff", "two-parts", "pdf-reading-prelude"}
KNOWN: dict[tuple[str, str], str] = {
}
HALF_A_STAFF = 24

score_ids = pytest.mark.parametrize("name", list(SCORES))


def known(request, test, name):
    if reason := KNOWN.get((test, name)):
        request.applymarker(pytest.mark.xfail(reason=reason, strict=False))


def load(name):
    data = SCORES[name].read_bytes()
    return data, ScoreIndex(load_toolkit(data).getMEI())


@score_ids
def test_index_loads(name):
    _, index = load(name)
    assert index.measures


@score_ids
def test_every_bar_has_the_time_signature_the_file_gives_it(name):
    _, index = load(name)
    assert all(measure.meter for measure in index.measures)


def test_additive_and_mixed_time_signatures_are_read_as_their_sum():
    _, index = load("additive-and-mixed-meters")
    eighth = Fraction(1, 2)
    assert [(measure.meter, measure.beat_length, measure.declared_length) for measure in index.measures] == [
        ("5/8", eighth, 5 * eighth), ("5/8", eighth, 5 * eighth), ("7/8", eighth, 7 * eighth), ("7/8", eighth, 7 * eighth),
        ("8/8", eighth, 8 * eighth), ("8/8", eighth, 8 * eighth), ("5/8", eighth, 5 * eighth), ("5/8", eighth, 5 * eighth)]
    assert [measure.number for measure in index.measures] == list(range(1, 9))


def test_numerals_on_late_beats_of_summed_time_signatures_are_read_back_on_those_beats():
    data, index = load("additive-and-mixed-meters")
    placed = [(1, 4.0), (3, 5.0), (5, 7.0), (6, 8.0)]
    analysis = {"annotations": [{"type": "harmony", "at": {"measure": bar, "beat": beat}, "key": "C", "label": "V"} for bar, beat in placed]}
    exported = export_musicxml(data, analysis)
    assert [(label.measure, label.beat) for label in from_musicxml(exported, index=index)] == placed
    assert [(label.measure, label.beat) for label in from_musicxml(exported)] == placed


@score_ids
def test_numerals_written_into_the_score_are_read_back_at_their_bar_and_beat(name):
    data, index = load(name)
    sounding = [[event for event in measure.events if event.pitch and not event.grace] for measure in index.measures[1:4]]
    placed = [(events[0].measure, float(index.measure(events[0].measure).beat_of(min(event.onset for event in events))))
              for events in sounding if events]
    analysis = {"annotations": [{"type": "harmony", "at": {"measure": bar, "beat": beat}, "key": "C", "label": "I"} for bar, beat in placed]}
    exported = export_musicxml(data, analysis)
    assert [(label.measure, label.beat) for label in from_musicxml(exported, index=index)] == placed


@score_ids
def test_problem_spots(name):
    data, _ = load(name)
    bars, _ = problem_spots(musicxml_file(data))
    assert all(isinstance(bar, int) for bar in bars)


@score_ids
def test_export_trivial_analysis(request, name):
    known(request, "export", name)
    data, index = load(name)
    first = index.measures[0]
    analysis = {"annotations": [{"type": "harmony", "at": {"measure": first.number, "beat": 1}, "key": "C", "label": "I"}]}
    assert export_musicxml(data, analysis)


@score_ids
def test_part_writing(request, name):
    known(request, "part_writing", name)
    _, index = load(name)
    if applies(index):
        check(index)
        as_text(index)


@score_ids
def test_engrave_a_range(request, name):
    known(request, "engrave", name)
    data, index = load(name)
    numbers = [m.number for m in index.measures if m.number > 0]
    first, last = numbers[0], numbers[min(3, len(numbers) - 1)]
    notes = AnnotationList.model_validate(
        {"annotations": [{"type": "harmony", "at": {"measure": first, "beat": 1}, "key": "C", "label": "I"}]})
    assert render(data, notes, measures=(first, last)).png(1)


@score_ids
def test_correct_roundtrip(request, name):
    known(request, "correct_roundtrip", name)
    data, index = load(name)
    part = ET.fromstring(musicxml_file(data)).find("part").get("id")
    flagged = problem_spots(musicxml_file(data))[0]
    numbers = [m.number for m in index.measures]
    failures = []
    for bar in dict.fromkeys([numbers[0], numbers[-1], *flagged[:4]]):
        try:
            correct.replace_bars(data, correct.bars_from_musicxml(data, bar, part=part), part=part)
        except Exception as error:
            failures.append(f"bar {bar}: {type(error).__name__}: {error}")
    assert not failures, failures


@score_ids
def test_student_check_finds_the_notes_of_every_beat(name):
    _, index = load(name)
    beats = [(measure.number, beat) for measure in index.measures
             for beat in range(1, int(measure.length / measure.beat_length + Fraction(95, 96)) + 1)]
    labels = from_text(" ".join(f"m{bar} b{beat} I" for bar, beat in beats), index=index)
    rows = [line for line in student_check(labels, index).splitlines() if re.match(r"m\d", line)]
    assert len(rows) == len(labels) == len(set(beats))
    assert all((row.split(" | ")[2] == "rest") == row.endswith("no notes in this beat") for row in rows)


@score_ids
def test_student_check_bass_is_the_lowest_note_sounding_as_the_beat_starts(name):
    _, index = load(name)
    beats = [(measure, beat) for measure in index.measures
             for beat in range(1, int(measure.length / measure.beat_length + Fraction(95, 96)) + 1)]
    labels = from_text(" ".join(f"m{measure.number} b{beat} I" for measure, beat in beats), index=index)
    rows = [line.split(" | ") for line in student_check(labels, index).splitlines() if re.match(r"m\d", line)]
    for (measure, beat), row in zip(beats, rows, strict=True):
        start = (beat - 1) * measure.beat_length
        sounding = [event.pitch for event in measure.events if event.pitch and not event.grace
                    and event.onset <= start < event.onset + event.duration]
        if sounding:
            assert row[2] == min(sounding, key=reduce.midi), (row, sounding)


SIGNATURE_KEYS = {
    "pickup-repeat-split": "D", "key-change-tuplets": "A", "compound-6-8-grace": "Bb", "compound-9-8": "Db",
    "tuplets-6-8": "F", "tuplets-4-4": "Eb", "grace-mixed-meter": "Eb", "cross-staff": "A", "two-parts": "C",
    "four-parts-pickup": "C", "pdf-reading-prelude": "G", "pdf-reading-overrun": "Ab",
    "additive-and-mixed-meters": "C",
}


@score_ids
def test_student_numerals_without_a_key_follow_the_key_signature(name):
    data, index = load(name)
    labels = student_labels(" ".join(f"m{measure.number} I" for measure in index.measures), data, index)
    assert {label.key for label in labels} == {SIGNATURE_KEYS[name]}


def test_student_numerals_without_a_key_follow_a_change_of_key_signature():
    data = (DATA / "part_metres/jaell-nourmahal-openscore.mxl").read_bytes()
    index = ScoreIndex(load_toolkit(data).getMEI())
    assert [label.key for label in student_labels("m68 I m69 I", data, index)] == ["F", "D"]


@score_ids
def test_student_numerals_outside_the_score_ask(name):
    data, index = load(name)
    last = index.measures[-1]
    beats = int(last.sounding_length / last.beat_length + Fraction(95, 96))
    for text in (f"m{last.number} b{beats + 1} I", f"m{last.number + 1} I", f"m{index.measures[0].number - 1} I"):
        with pytest.raises(ClarificationNeeded):
            student_labels(text, data, index)


@score_ids
def test_student_numerals_without_beats_one_per_beat_or_ask(name):
    data, index = load(name)
    for measure in index.measures:
        beats = int(measure.length / measure.beat_length + Fraction(95, 96))
        bar = f"m{measure.number} "
        if beats >= 2:
            placed = student_labels(bar + " ".join(["I"] * beats), data, index)
            assert [label.beat for label in placed] == list(range(1, beats + 1))
        unclear = [bar + " ".join(["I"] * (beats + 1)), bar + "b2 I V"]
        if beats >= 3:
            unclear.append(bar + " ".join(["I"] * (beats - 1)))
        for text in unclear:
            with pytest.raises(ClarificationNeeded, match="Which beat"):
                student_labels(text, data, index)


@score_ids
def test_note_list_keeps_every_bar_key(name):
    _, index = load(name)
    decoded = notes.decode(notes.encode(index))
    assert [m.key_signature or "0" for m in decoded.measures] == [m.key_signature or "0" for m in index.measures]



@score_ids
def test_piano_reduction(name):
    data, index = load(name)
    numbers = [m.number for m in index.measures]
    assert piano.reduce(data, (numbers[0], numbers[-1]))



@score_ids
def test_notes_table_shows_the_bars_of_the_note_list(name):
    _, index = load(name)
    numbers = [m.number for m in index.measures if m.number > 0]
    first, last = numbers[0], numbers[min(3, len(numbers) - 1)]
    listed = [line.split()[0] for line in notes.encode(index, first, last).splitlines() if line.startswith("m")]
    table = reduce.as_text(index, first, last)
    assert [line.split()[0] for line in table.splitlines() if line.startswith("m")] == listed
    unit = float(index.measure(int(listed[0][1:])).beat_length)
    assert f"one beat = {unit:g} quarter note" in table.splitlines()[0]



@score_ids
def test_played_range_stops_before_the_next_bar(name):
    data, _ = load(name)
    index = marked_index(data)
    numbers = [m.number for m in index.measures]
    for first, last in zip(numbers, numbers[1:-1]):
        played, _, _ = perform(index, (first, last))
        _, _, next_bar = perform(index, (numbers[numbers.index(last) + 1],) * 2)
        if played:
            assert max(note.start for note in played) < next_bar, (first, last)


TYPED = [line for line in (DATA / "awkward" / "typed.txt").read_text().splitlines() if line.strip()]


def test_typed_answers_are_plentiful():
    assert len(TYPED) >= 40


@pytest.mark.parametrize("line", TYPED)
def test_typed_answer_parses_or_asks(line):
    try:
        labels = from_text(line)
    except ClarificationNeeded:
        return
    assert labels and all(re.fullmatch(r"\S+", label.figure) for label in labels)


@score_ids
def test_alternative_bracket_reaches_every_chord_it_replaces(request, name):
    known(request, "alternative_bracket", name)
    data, index = load(name)
    bars = [measure.number for measure in index.measures if measure.number > 0][:3]
    harmonies = [{"type": "harmony", "at": {"measure": bar, "beat": 1}, "key": "C", "label": "I"} for bar in bars]
    alternative = Alternative.model_validate({"type": "alternative", "start": {"measure": bars[0]}, "end": {"measure": bars[-1], "beat": 1},
                                              "label": " ".join(["V"] * len(bars))})
    page = render(data, AnnotationList.model_validate({"annotations": harmonies + [alternative.model_dump()]}), measures=(bars[0], bars[-1]))
    for layout in page.layouts:
        pieces = {piece.system.index: piece for piece in layout.segments(alternative.start, layout.alternative_end(alternative))}
        for system, centre, *_ in layout.numerals.values():
            assert system in pieces and pieces[system].x0 <= centre <= pieces[system].x1, (name, bars)


@score_ids
def test_one_chord_alternative_is_drawn(name):
    data, index = load(name)
    bars = [measure.number for measure in index.measures if measure.number > 0][:2]
    harmonies = [{"type": "harmony", "at": {"measure": bar, "beat": 1}, "key": "C", "label": "I"} for bar in bars]
    alternative = {"type": "alternative", "start": {"measure": bars[0], "beat": 1}, "end": {"measure": bars[0], "beat": 1}, "label": "V"}
    svg = render(data, AnnotationList.model_validate({"annotations": harmonies + [alternative]}), measures=(bars[0], bars[-1])).svgs[0]
    assert 'stroke-dasharray="1 70"' in svg and ">V<" in svg


@score_ids
@pytest.mark.parametrize("excerpt", [False, True], ids=["whole", "excerpt"])
def test_every_system_holds_the_bars_chosen_for_it(name, excerpt, monkeypatch):
    data, index = load(name)
    numbers = [measure.number for measure in index.measures if measure.number > 0]
    chosen, choose = [], annotate._breaks

    def watched_choice(widths, *args):
        starts = choose(widths, *args)
        chosen.append([end - start for start, end in zip([0, *starts], [*starts, len(widths)])])
        return starts

    monkeypatch.setattr(annotate, "_breaks", watched_choice)
    engraving = render(data, AnnotationList.model_validate({"annotations": []}), measures=(numbers[0], numbers[min(7, len(numbers) - 1)]) if excerpt else None)
    drawn = [len(re.findall(r'class="measure"', system)) for svg in engraving.svgs for system in svg.split('class="system"')[1:]]
    assert not chosen or chosen[0] == drawn, name


@score_ids
def test_a_bar_stands_alone_on_a_thin_line_only_when_no_neighbour_fits_beside_it(name, monkeypatch):
    data, _ = load(name)
    choices, choose = [], annotate._breaks

    def watched_choice(widths, line, widest, penalty, opening=0.0, first_opening=0.0, rigid=frozenset()):
        starts = choose(widths, line, widest, penalty, opening, first_opening, rigid)
        choices.append((widths, line, widest, opening, first_opening, rigid, starts))
        return starts

    monkeypatch.setattr(annotate, "_breaks", watched_choice)
    render(data, AnnotationList.model_validate({"annotations": []}))
    for widths, line, widest, opening, first_opening, rigid, starts in choices:
        for bar in annotate._lone_bars(widths, starts, line, opening, first_opening):
            for pair in ((bar - 1, bar), (bar, bar + 1)):
                if 0 <= pair[0] and pair[1] < len(widths) and not rigid.intersection(pair):
                    shared = widths[pair[0]] + widths[pair[1]] + (opening if pair[0] else first_opening)
                    assert shared > widest, (name, bar)


@score_ids
@pytest.mark.parametrize("view", ["all", "clean"])
@pytest.mark.parametrize("excerpt", [False, True], ids=["whole", "excerpt"])
def test_every_page_of_the_pdf_is_a_letter_sheet_with_the_guide_at_its_foot(name, excerpt, view, monkeypatch):
    from pypdf import PdfReader

    pages, draw = [], page_key.draw

    def watch(layouts, layout, size=page_key.PRINT_SIZE, foot=None, *notice, **more):
        if foot is not None:
            pages.extend(layouts)
        return draw(layouts, layout, size, foot, *notice, **more)

    monkeypatch.setattr(page_key, "draw", watch)

    data, index = load(name)
    numbers = [measure.number for measure in index.measures if measure.number > 0]
    marks = AnnotationList.model_validate({"annotations": [{"type": "cadence", "at": {"measure": numbers[0], "beat": 1}, "label": "PAC"}] if view == "all" else []})
    engraving = render(data, marks, measures=(numbers[0], numbers[min(7, len(numbers) - 1)]) if excerpt else None, view=view,
                       shaded_bars=numbers[::2] if view == "clean" else None, key=True)
    sheets = PdfReader(io.BytesIO(engraving.pdf())).pages
    assert {(round(float(sheet.mediabox.width)), round(float(sheet.mediabox.height))) for sheet in sheets} == {(612, 792)}, name
    assert len(pages) == len(sheets), name
    foot = annotate.FOOT_MARGIN * annotate.UNIT
    for number, layout in enumerate(pages):
        _, _, width, height = map(float, layout.root.find(f"{S}svg").get("viewBox").split())
        assert height / width == pytest.approx(11 / 8.5, abs=0.001), (name, number)
        bottom = page_key._sheet_bottom(layout)
        lowest = max(system.bottom() for system in layout.systems)
        guide = [float(text.get("y")) for group in layout.root.iter(f"{S}g") if group.get("class") == "page-key" for text in group.iter(f"{S}text")]
        assert bool(guide) == (number == 0), (name, number)
        assert lowest <= bottom - foot, (name, number)
        if guide:
            assert bottom - foot - page_key.PRINT_SIZE <= max(guide) <= bottom - foot, (name, number)
            assert lowest <= min(guide) - page_key.SMALLEST_SIZE, (name, number)


@score_ids
def test_marks_of_neighbouring_systems_leave_a_clear_strip_between_them(name, request):
    known(request, "clear_strip", name)
    data, index = load(name)
    bars = [measure for measure in index.measures if measure.number > 0][:16]
    marks = [{"type": "harmony", "at": {"measure": bar.number, "beat": 1}, "label": "V", "function": "D", **({"key": "C"} if not number else {})}
             for number, bar in enumerate(bars)]
    for start in range(0, len(bars), 4):
        phrase = bars[start : start + 4]
        marks += [{"type": "phrase", "start": {"measure": phrase[0].number}, "end": {"measure": phrase[-1].number}, "label": "a"},
                  {"type": "cadence", "at": {"measure": phrase[-1].number, "beat": 1}, "label": "PAC"},
                  {"type": "callout", "at": {"measure": phrase[0].number, "beat": 1}, "number": start // 4 + 1}]
    engraving = render(data, AnnotationList.model_validate({"annotations": marks}), measures=(bars[0].number, bars[-1].number))
    for svg in engraving.svgs:
        page = Engraving([svg])._raster(1, 1400)
        inked = [bool(ImageChops.difference(page.crop((0, row, page.width, row + 1)), Image.new("RGB", (page.width, 1), "#ffffff")).getbbox())
                 for row in range(page.height)]
        first, last = inked.index(True), len(inked) - inked[::-1].index(True)
        strips = [len(run) for run in "".join(" x"[row] for row in inked[first:last]).split("x") if len(run) >= HALF_A_STAFF]
        assert len(strips) >= svg.count('class="system"') - 1, (name, strips, svg.count('class="system"'))


@score_ids
def test_bracket_for_the_second_staff_stands_above_a_pianists_two_hands_and_at_its_staff_elsewhere(request, name):
    known(request, "staff_bracket", name)
    data, index = load(name)
    bars = [measure.number for measure in index.measures if measure.number > 0][:4]
    region = {"type": "region", "start": {"measure": bars[0]}, "end": {"measure": bars[-1]}, "staff": 2, "label": "pedal"}
    marks = AnnotationList.model_validate({"annotations": [region]})
    page = render(data, marks, measures=(bars[0], bars[-1]))
    drawn = 0
    for layout in page.layouts:
        try:
            pieces = layout.segments(marks.annotations[0].start, marks.annotations[0].end)
        except NotOnPage:
            pieces = []
        brackets = [float(re.findall(r"L[-\d]+,([-\d]+)", path.get("d"))[0]) for path in layout.over if path.get("stroke-dasharray") == "110 70"]
        assert len(brackets) == len(pieces), (name, len(brackets), len(pieces))
        drawn += len(brackets)
        for piece, line in zip(pieces, brackets):
            first_staff = [measure.numbered[1] for measure in piece.system.measures if {1, 2} <= measure.numbered.keys()]
            if name in TWO_HANDS:
                assert line < min(staff.y for staff in first_staff), (name, piece.system.index)
            else:
                assert line > max((staff.bottom for staff in first_staff), default=-1e9), (name, piece.system.index)
    assert drawn, name


@score_ids
def test_page_key_sits_below_every_mark_of_the_last_system(name):
    data, index = load(name)
    bars = [measure for measure in index.measures if measure.number > 0][:4]
    last = bars[-1]
    lowest = max((event for event in last.events if event.pitch and not event.grace), key=lambda event: (event.staff, -reduce.midi(event.pitch)))
    marks = [{"type": "harmony", "at": {"measure": bar.number, "beat": 1}, "label": label, "function": job, **({"key": "C"} if not number else {})}
             for number, (bar, label, job) in enumerate(zip(bars, ["I", "IV", "V", "I"], ["T", "PD", "D", "T"]))]
    marks += [{"type": "cadence", "at": {"measure": last.number, "beat": 1}, "label": "PAC"},
              {"type": "callout", "at": {"measure": last.number, "beat": 1}, "number": 1},
              {"type": "phrase", "start": {"measure": bars[0].number}, "end": {"measure": last.number}, "label": "a"},
              {"type": "alternative", "start": {"measure": bars[-2].number}, "end": {"measure": last.number, "beat": 1}, "label": "vi V"},
              {"type": "nct", "note": {"measure": last.number, "beat": last.beat_of(lowest.onset), "staff": lowest.staff, "pitch": lowest.pitch},
               "label": "PT"}]
    engraving = render(data, AnnotationList.model_validate({"annotations": marks}), measures=(bars[0].number, last.number), key=True)
    for svg in (engraving.preview.svgs[0], engraving.print_pages()[0]):
        assert_key_below_marks(svg)


def assert_key_below_marks(svg):
    root = ET.fromstring(svg)
    for parent in root.iter():
        for group in [child for child in parent if child.get("class") == "page-key"]:
            parent.remove(group)
    keyed, plain = (Engraving([page])._raster(1, 1400) for page in (svg, ET.tostring(root, encoding="unicode")))
    marks_bottom = ImageChops.difference(plain, Image.new("RGB", plain.size, "#ffffff")).getbbox()[3]
    key_box = ImageChops.difference(keyed, plain).getbbox()
    assert key_box and key_box[1] > marks_bottom, (key_box, marks_bottom)


def test_key_at_the_foot_of_a_full_printed_page_sits_below_the_chord_labels():
    data, index = load("key-change-tuplets")
    bars = [measure.number for measure in index.measures if 0 < measure.number <= 38]
    marks = [{"type": "harmony", "at": {"measure": bar, "beat": 1}, "key": "C", "label": "V65", "function": "D"} for bar in bars]
    marks.append({"type": "region", "start": {"measure": bars[0]}, "end": {"measure": bars[0]}, "label": "x"})
    engraving = render(data, AnnotationList.model_validate({"annotations": marks}), measures=(bars[0], bars[-1]), key=True)
    assert_key_below_marks(engraving.print_pages()[0])


def test_every_score_in_the_test_data_has_notes():
    refused = []
    for path in data_files("**/*"):
        if path.name.endswith((".musicxml", ".mxl", ".musicxml.gz", ".mxl.gz")):
            data = path.read_bytes()
            try:
                require_notes(gzip.decompress(data) if path.suffix == ".gz" else data)
            except ScoreError:
                refused.append(path.relative_to(DATA).as_posix())
    assert not refused


def test_every_note_of_a_bar_longer_than_its_time_signature_is_listed_and_can_be_marked():
    notes_of_the_bar = "".join(f"<note><pitch><step>{step}</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>" for step in "CDEFGAB")
    score = (f'<score-partwise version="4.0"><part-list><score-part id="P1"><part-name/></score-part></part-list><part id="P1"><measure number="1">'
             "<attributes><divisions>1</divisions><time><beats>1</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>"
             f"{notes_of_the_bar}</measure></part></score-partwise>").encode()
    index = ScoreIndex(load_toolkit(score).getMEI())
    assert all(f"{step}4@{beat}" in reduce.as_text(index, None, None) for beat, step in enumerate("CDEFGAB", start=1))
    assert index.measures[0].offset_of(7) == 6


def test_a_note_held_past_the_end_of_its_bar_adds_no_beat():
    index = ScoreIndex(load_toolkit((DATA / "piano/dvorak-9-2.mxl").read_bytes()).getMEI())
    bar = index.measure(93)
    assert bar.content_length > bar.length == bar.sounding_length
    with pytest.raises(PositionError):
        bar.offset_of(5)


def test_a_bar_whose_length_no_single_rest_has_is_reduced_for_piano():
    measures = "".join(f'<measure number="{bar}">' + ("<attributes><divisions>2</divisions><clef><sign>G</sign><line>2</line></clef></attributes>" if bar == 1 else "")
                       + "<note><pitch><step>E</step><octave>5</octave></pitch><duration>1</duration><type>eighth</type></note>" * count + "</measure>"
                       for bar, count in enumerate((5, 9, 10, 17, 21), start=1))
    score = f'<score-partwise version="4.0"><part-list><score-part id="P1"><part-name/></score-part></part-list><part id="P1">{measures}</part></score-partwise>'
    reduced = ScoreIndex(load_toolkit(piano.reduce(score.encode(), None)).getMEI())
    assert [bar.content_length for bar in reduced.measures] == [Fraction(count, 2) for count in (5, 9, 10, 17, 21)]


def test_instruments_get_their_readable_names_when_the_file_writes_single_quotes():
    root = ET.fromstring(musicxml_text((DATA / "piano/mozart-41.mxl").read_bytes()))
    for part in root.findall("part"):
        for bar in part.findall("measure")[1:]:
            part.remove(bar)
    score = re.sub(r'\bid="([^"]*)"', r"id='\1'", ET.tostring(root, encoding="unicode"))
    assert re.findall(r"<label\b[^>]*>([^<]*)", load_toolkit(score.encode()).getMEI())[:3] == ["Flute", "Oboe I", "Oboe II"]
