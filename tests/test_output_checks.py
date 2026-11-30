import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from engine import annotate, output_checks, render
from engine.annotations import AnnotationList
from engine.overlay import PageLayout
from engine.render import load_toolkit
from engine.score import ScoreIndex
from server.app import CARD_PAGES
from tests.test_awkward import SCORES

DATA = Path(__file__).parent / "data"
TALL = DATA / "users" / "tall"
CORPUS = sorted({*SCORES.values(), *DATA.glob("*.mxl"), *DATA.glob("*.musicxml")})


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


@pytest.mark.parametrize("name", ["5e1094-orchestra", "4a3d12-orchestra", "9315e5-band"])
def test_a_system_taller_than_the_page_is_fitted_onto_it(name, monkeypatch):
    path = TALL / f"{name}.musicxml"
    if not path.exists():
        pytest.skip(f"{path} is a user's file kept out of the repository")
    found, reported = printed_with_checks(path, monkeypatch)
    assert found[0] != [] and reported == [(output_checks.SYSTEM_INSIDE_PAGE, [])]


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


USERS = DATA / "users" / "output-checks"


def failed_rules(caplog) -> set[tuple[str, str]]:
    return {(found[1], found[2]) for message in caplog.messages
            if (found := re.match(r"output check failed: (.+) \((?:(\w+) )?pages", message))}


def drawn_failures(score: bytes, marks: list[dict], caplog, measures=None, view: str = "all") -> set[tuple[str, str]]:
    caplog.set_level("WARNING", logger="engine.output_checks")
    index = ScoreIndex(load_toolkit(score).getMEI())
    given = AnnotationList.model_validate({"annotations": marks})
    engraving, _, _ = annotate.leave_out_rejected(lambda kept: annotate.render(score, kept, measures=measures, view=view, key=True,
                                                                               preview_pages=CARD_PAGES),
                                                  given, lambda marks: annotate.by_number(marks, index))
    engraving.print_pages()
    return failed_rules(caplog)


def user_call(name: str) -> tuple[bytes, list[dict], tuple[int, int] | None]:
    from engine.comparison import from_romantext
    from engine.render import parse_measures

    folder = USERS / name
    if not folder.exists():
        pytest.skip(f"{folder} is a user's call kept out of the repository")
    exported = next(folder.glob("*.musicxml")).read_bytes()
    score = re.sub(rb'<lyric\b[^>]*name="roman-analysis[^"]*"[^>]*>.*?</lyric>', b"", exported, flags=re.S)
    score = re.sub(rb'<direction placement="below"><direction-type><words>[^<]*</words></direction-type><offset>[^<]*</offset>'
                   rb'<staff>\d+</staff></direction>', b"", score)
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


def test_a_stored_analysis_whose_top_bracket_runs_off_the_printed_page_is_logged(caplog):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    marks = json.loads((DATA / "analyses" / "mozart-k545-1-sonnet.json").read_text())["annotations"]
    assert {(output_checks.LABEL_INSIDE_PAGE, "PDF"), (output_checks.TEXTS_APART, "card")} <= drawn_failures(score, marks, caplog)


def test_a_drawing_whose_view_hides_every_mark_says_no_analysis_was_drawn(caplog):
    score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    harmonies = [mark for mark in json.loads((DATA / "analyses" / "mozart-k545-1-sonnet.json").read_text())["annotations"]
                 if mark["type"] == "harmony"]
    assert drawn_failures(score, harmonies, caplog, view="form") == {(output_checks.ANALYSIS_DRAWN, "card"),
                                                                       (output_checks.ANALYSIS_DRAWN, "PDF")}


@pytest.mark.parametrize("call, rules", [
    ("2026-11-19-152824", {output_checks.NO_JUNK_TEXT}),
    ("2026-11-26-004035", set()),
    ("2026-11-23-053445", {output_checks.TEXTS_APART}),
    ("2026-11-23-071311", {output_checks.PAGE_WITHIN_PAPER}),
    ("2026-11-22-165543", {output_checks.NOTES_NOT_CRUSHED, output_checks.SYSTEM_INSIDE_PAGE, output_checks.LABEL_INSIDE_PAGE}),
], ids=["junk-frets", "source-staff-hiding", "numerals-on-lyrics", "seven-sheet-card", "thirty-bars-in-a-line"])
def test_each_drawing_check_fails_on_the_users_page_it_was_made_for(call, rules, caplog):
    score, marks, measures = user_call(call)
    assert {rule for rule, _ in drawn_failures(score, marks, caplog, measures)} == rules


RAVEL_READING = DATA / "ravel-oiseaux-tristes-scan-verovio-crashed-beam-setting0.mxl"


def test_a_staff_the_source_hides_in_some_of_its_systems_keeps_its_lines_in_every_bar(caplog):
    failed = {rule for rule, _ in drawn_failures(RAVEL_READING.read_bytes(), [], caplog)}
    assert output_checks.STAFF_LINES_IN_EVERY_BAR not in failed


def test_the_staff_line_check_fails_on_the_engravers_own_drawing_of_the_sources_staff_hiding(caplog):
    caplog.set_level("WARNING", logger="engine.output_checks")
    toolkit = render.local_toolkit()
    toolkit.setOptions({**render.VEROVIO_OPTIONS, **annotate.ANNOTATED_OPTIONS})
    toolkit.loadData(render.musicxml_text(RAVEL_READING.read_bytes()))
    index = ScoreIndex(toolkit.getMEI())
    output_checks.check_drawing([PageLayout(toolkit.renderToSVG(page), index) for page in range(1, toolkit.getPageCount() + 1)], "card", False)
    assert output_checks.STAFF_LINES_IN_EVERY_BAR in {rule for rule, _ in failed_rules(caplog)}


SILENT_BARS = {"four-parts-silent-ending": "2026-11-22-165543", "seven-parts-silent-middle": DATA / "users" / "tall" / "7tcqtg-silent-middle.musicxml"}


def silent_bars_score(name: str) -> bytes:
    path = SILENT_BARS[name]
    if isinstance(path, str):
        return user_call(path)[0]
    if not path.exists():
        pytest.skip(f"{path} is a user's file kept out of the repository")
    return path.read_bytes()


@pytest.mark.parametrize("name", SILENT_BARS)
def test_a_whole_piece_whose_bars_fall_silent_in_every_part_draws_a_staff_in_every_system(name, caplog):
    score = silent_bars_score(name)
    failed = {rule for rule, _ in drawn_failures(score, [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "C"}], caplog)}
    assert output_checks.STAFF_IN_EVERY_SYSTEM not in failed


def engraved_texts(toolkit) -> list[str]:
    return sorted(" ".join("".join(text.itertext()).split()) for page in range(1, toolkit.getPageCount() + 1)
                  for group in ET.fromstring(toolkit.renderToSVG(page)).iter("{http://www.w3.org/2000/svg}g")
                  if group.get("class", "").split()[:1] in (["tempo"], ["dir"], ["reh"])
                  for text in group.iter("{http://www.w3.org/2000/svg}text") if "".join(text.itertext()).strip())


def test_headings_and_tempo_marks_of_a_resting_top_staff_are_drawn_when_its_staff_is_hidden():
    toolkit = load_toolkit(silent_bars_score("four-parts-silent-ending"))
    hidden = engraved_texts(toolkit)
    toolkit.setOptions({"condense": "none"})
    toolkit.redoLayout()
    assert hidden == engraved_texts(toolkit)


def test_brackets_for_staves_that_rest_keep_inside_their_own_system(caplog):
    score, _, measures = user_call("2026-11-22-165543")
    index = ScoreIndex(load_toolkit(score).getMEI())
    bars = index.select(*measures)
    staves = sorted({event.staff for bar in bars for event in bar.events})
    marks = [{"type": "harmony", "at": {"measure": bar.number, "beat": 1}, "label": "I", "key": "C"} for bar in bars]
    for start in range(0, len(bars) - 3, 8):
        first, last = bars[start].number, bars[start + 3].number
        resting = [staff for staff in staves if not any(event.pitch and event.staff == staff for bar in bars[start:start + 4] for event in bar.events)]
        marks += [{"type": "region", "staff": staff, "start": {"measure": first, "beat": 1}, "end": {"measure": last}, "label": f"R{staff}"}
                  for staff in resting[:2]]
        marks += [{"type": "phrase", "start": {"measure": first, "beat": 1}, "end": {"measure": last}, "label": "P"},
                  {"type": "callout", "at": {"measure": first, "beat": 1}, "number": start // 8 + 1}]
    assert output_checks.LINES_IN_OWN_SYSTEM not in {rule for rule, _ in drawn_failures(score, marks, caplog, measures)}


def test_a_download_that_does_not_read_back_is_logged(caplog):
    if not USERS.exists():
        pytest.skip(f"{USERS} holds users' files kept out of the repository")
    caplog.set_level("WARNING", logger="engine.output_checks")
    output_checks.check_download("RomanText", (USERS / "downloads" / "valid.rntxt").read_bytes())
    output_checks.check_download("MIDI", b"not a MIDI file")
    output_checks.check_download("RomanText", (USERS / "downloads" / "invalid.rntxt").read_bytes())
    assert caplog.messages == ["output check failed: the MIDI download reads back (pages 1)",
                               "output check failed: the RomanText download reads back (pages 1)"]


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
