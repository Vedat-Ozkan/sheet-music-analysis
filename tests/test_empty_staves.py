import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from engine.annotate import render
from engine.annotations import AnnotationList
from engine.output_checks import STAFF_LINES_IN_EVERY_BAR
from engine.render import musicxml_text

DATA = Path(__file__).parent / "data"
THREE_STAVES = (DATA / "hidden_staves/written-by-us-third-staff-bars-78-85.musicxml").read_bytes()
DVORAK = DATA.parents[1] / "out/engraving/scores/dvorak-9-2.musicxml"
S = "{http://www.w3.org/2000/svg}"


def the_scan() -> bytes:
    return (DATA / "local/ravel-oiseaux-tristes-scan-verovio-crashed-beam-setting0.mxl").read_bytes()


def height_of(paths) -> tuple[float, float]:
    heights = [float(y) for path in paths for y in re.findall(r"-?[\d.]+", path.get("d"))[1::2]]
    return min(heights), max(heights)


def staves_by_bar(marks: list[dict], score: bytes = THREE_STAVES, card: bool = False) -> list[dict[str, bool]]:
    drawing = render(score, AnnotationList.model_validate({"annotations": marks}), view="all" if marks else "clean", key=True)
    pages = drawing.svgs if card else drawing.print_pages()
    bars = [bar for page in pages for bar in ET.fromstring(page).iter(f"{S}g") if bar.get("class") == "measure"]
    return [{staff.get("data-n"): staff.get("visibility") != "hidden" for staff in bar if staff.get("class") == "staff"} for bar in bars]


def test_the_staves_that_hold_music_are_drawn_where_the_file_hides_only_the_third():
    for staves in staves_by_bar([]):
        assert staves["1"] and staves["2"]


def test_an_empty_staff_the_file_hides_somewhere_is_left_out_and_comes_back_for_its_notes():
    drawn = [staves.get("3", False) for staves in staves_by_bar([])]
    assert drawn[2:5] == [True] * 3
    assert not any([drawn[0], *drawn[5:]])


def test_the_staves_the_file_hides_are_left_out_when_it_writes_single_quotes():
    single = re.sub(r'\bprint-object="(\w+)"', r"print-object='\1'", musicxml_text(THREE_STAVES)).encode()
    assert staves_by_bar([], single) == staves_by_bar([])


def test_a_file_in_utf_16_that_hides_staves_is_drawn():
    wide = musicxml_text(THREE_STAVES).replace('encoding="UTF-8"', 'encoding="UTF-16"', 1).encode("utf-16")
    assert staves_by_bar([], wide) == staves_by_bar([])


def test_the_brace_covers_every_staff_of_its_line():
    pages = render(THREE_STAVES, AnnotationList(annotations=[]), view="clean", key=True).print_pages()
    lines = [line for page in pages for line in ET.fromstring(page).iter(f"{S}g") if line.get("class") == "system"]
    counts = set()
    for line in lines:
        staves = {staff.get("data-n"): height_of(staff.findall(f"{S}path")) for staff in line.iter(f"{S}g") if staff.get("class") == "staff"}
        brace = height_of(next(group for group in line.iter(f"{S}g") if group.get("class") == "grpSym").iter(f"{S}path"))
        assert brace == pytest.approx((min(top for top, _ in staves.values()), max(foot for _, foot in staves.values())), abs=60)
        counts.add(len(staves))
    assert counts == {2, 3}


@pytest.mark.parametrize("bar, place", [(78, 0), (84, 6)])
def test_an_empty_staff_stays_where_a_mark_hangs_on_it(bar, place):
    mark = {"type": "region", "start": {"measure": bar}, "end": {"measure": bar}, "staff": 3, "label": "rests"}
    assert staves_by_bar([mark])[place].get("3")


def lines_of_the_scan(mark: dict) -> list[set[str]]:
    pages = render(the_scan(), AnnotationList.model_validate({"annotations": [mark]}), (1, 8), key=True).print_pages()
    lines = [line for page in pages for line in ET.fromstring(page).iter(f"{S}g") if line.get("class") == "system"]
    return [{staff.get("data-n") for staff in line.iter(f"{S}g") if staff.get("class") == "staff"} for line in lines]


def test_a_printed_excerpt_keeps_the_empty_staff_only_on_the_line_of_its_mark():
    first, *others = lines_of_the_scan({"type": "region", "start": {"measure": 1}, "end": {"measure": 2}, "staff": 1, "label": "rests"})
    assert first == {"1", "3", "4"} and others and all(line == {"3", "4"} for line in others)


def test_a_phrase_over_the_whole_line_brings_no_empty_staff_back():
    lines = lines_of_the_scan({"type": "phrase", "start": {"measure": 1}, "end": {"measure": 2}, "label": "a"})
    assert all(line == {"3", "4"} for line in lines)


@pytest.mark.parametrize("name, bars", [("hidden_staves/arne-rule-britannia-openscore.mxl", None), ("local/ravel-oiseaux-tristes-scan-verovio-crashed-beam-setting0.mxl", (28, 34))])
def test_a_resting_bar_has_its_staff_lines_beside_a_bar_that_uses_the_hidden_staff(caplog, name, bars):
    caplog.set_level("WARNING", logger="engine.output_checks")
    render((DATA / name).read_bytes(), AnnotationList(annotations=[]), bars, view="clean")
    assert not [message for message in caplog.messages if STAFF_LINES_IN_EVERY_BAR in message]


def test_room_for_numerals_lies_below_a_staff_that_a_clef_change_keeps():
    def gap(marks):
        pages = render(THREE_STAVES, AnnotationList.model_validate({"annotations": marks})).svgs
        bar = [bar for page in pages for bar in ET.fromstring(page).iter(f"{S}g") if bar.get("class") == "measure"][1]
        heights = {staff.get("data-n"): height_of(staff.findall(f"{S}path")) for staff in bar if staff.get("class") == "staff"}
        return heights["3"][0] - heights["2"][1]

    numeral = {"type": "harmony", "at": {"measure": 79, "beat": 1}, "label": "V7/V", "key": "E", "function": "PD"}
    assert gap([numeral]) == pytest.approx(gap([]), abs=60)


def staves_of_the_first_bar(page: str) -> list[str]:
    bar = next(bar for bar in ET.fromstring(page).iter(f"{S}g") if bar.get("class") == "measure")
    return [staff.get("data-n") for staff in bar if staff.get("class") == "staff" and staff.get("visibility") != "hidden"]


def test_the_card_of_a_reading_leaves_out_the_staves_the_reading_hides():
    from engine import read_pdf
    from engine.render import musicxml_file

    assert staves_of_the_first_bar(read_pdf.preview(musicxml_file(the_scan())).svgs[0]) == staves_of_the_first_bar(render(the_scan(), AnnotationList(annotations=[])).svgs[0]) == ["3", "4"]


def test_the_picture_of_a_corrected_bar_leaves_out_the_staff_the_file_hides_there():
    from engine import correct

    bar = correct.bars_from_musicxml(THREE_STAVES, 78, 78, part="P1")
    corrected = correct.replace_bars(THREE_STAVES, re.sub(r"(?<= )A6", "G6", bar, count=1), part="P1")
    assert corrected != THREE_STAVES
    picture = correct.review_correction(THREE_STAVES, corrected, part="P1").engravings[0]
    assert staves_of_the_first_bar(picture.svgs[0]) == ["1", "2"]


@pytest.mark.skipif(not DVORAK.exists(), reason="the orchestral scores are in the main checkout only")
def test_a_resting_staff_is_drawn_on_the_line_where_words_stand_on_it():
    score = ET.fromstring(musicxml_text(DVORAK.read_bytes()))
    for part in score.findall("part"):
        for bar in part.findall("measure")[10:]:
            part.remove(bar)
    staves = staves_by_bar([], ET.tostring(score, encoding="utf-8"), card=True)
    assert [bar.get("12", False) for bar in staves[5:]] == [True] * 5
    assert not any(bar.get("11", False) for bar in staves[5:])


@pytest.mark.skipif(not DVORAK.exists(), reason="the orchestral scores are in the main checkout only")
def test_the_card_of_a_reading_draws_a_resting_staff_on_the_line_where_words_stand_on_it():
    from engine import read_pdf

    score = ET.fromstring(musicxml_text(DVORAK.read_bytes()))
    for part in score.findall("part"):
        bars = part.findall("measure")
        for bar in [bars[1], *bars[12:]]:
            part.remove(bar)
    pages = read_pdf.preview(ET.tostring(score, encoding="utf-8")).svgs
    second_line = [line for page in pages for line in ET.fromstring(page).iter(f"{S}g") if line.get("class") == "system"][1]
    bars = [bar for bar in second_line if bar.get("class") == "measure"]
    staves = [{staff.get("data-n") for staff in bar if staff.get("class") == "staff" and staff.get("visibility") != "hidden"} for bar in bars]
    assert len(bars) == 5 and all("12" in drawn for drawn in staves)


def test_a_rehearsal_mark_of_resting_staves_stands_once_over_its_bar_and_draws_no_staff():
    score = ET.fromstring(musicxml_text((DATA / "piano/dvorak-9-2.mxl").read_bytes()))
    for part in score.findall("part"):
        for bar in part.findall("measure")[10:]:
            part.remove(bar)
    without = ET.tostring(score)
    for part in score.findall("part")[1:4:2]:
        part.findall("measure")[7].insert(0, ET.fromstring("<direction><direction-type><rehearsal>A</rehearsal></direction-type></direction>"))
    lettered = ET.tostring(score)
    assert staves_by_bar([], lettered, card=True) == staves_by_bar([], without, card=True)
    drawing = render(lettered, AnnotationList(annotations=[]), view="clean", key=True)
    bars = [bar for page in drawing.svgs for bar in ET.fromstring(page).iter(f"{S}g") if bar.get("class") == "measure"]
    (bar, mark), = [(bar, mark) for bar in bars for mark in bar if mark.get("class") == "reh"]
    left = min(float(re.match(r"M(\S+)", staff.find(f"{S}path").get("d"))[1]) for staff in bar if staff.get("class") == "staff" and staff.get("visibility") != "hidden")
    frame = mark.find(f"{S}rect")
    assert bars.index(bar) == 7 and float(frame.get("x")) + float(frame.get("width")) > left


def test_a_heading_of_a_resting_staff_stands_over_the_top_staff_of_its_line_and_draws_no_staff():
    song = (DATA / "hidden_staves/schubert-d710-bars-34-44.musicxml").read_bytes()
    drawing = render(song, AnnotationList(annotations=[]), view="clean", key=True)
    for pages in (drawing.svgs, drawing.print_pages()):
        headed, = [bar for page in pages for bar in ET.fromstring(page).iter(f"{S}g") if bar.get("class") == "measure"
                   and any(mark.get("class") == "tempo" and "Allegretto" in "".join(mark.itertext()) for mark in bar)]
        heading = next(mark for mark in headed if mark.get("class") == "tempo")
        staves = {staff.get("data-n"): height_of(staff.findall(f"{S}path")) for staff in headed if staff.get("class") == "staff" and staff.get("visibility") != "hidden"}
        assert sorted(staves) == ["2", "5", "6"]
        assert float(next(heading.iter(f"{S}text")).get("y")) < staves["2"][0]
