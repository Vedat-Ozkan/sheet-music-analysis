import io
import os
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pikepdf
import pypdfium2
import pytest

from engine import from_notes, printed_numbers, read_homr
from engine import read_pdf as pdf_reader
from engine.render import score_index
from engine.score import PositionError
from kit import note_rules

AUDIVERIS = os.environ.get("AUDIVERIS", pdf_reader.AUDIVERIS)
HOMR = os.environ.get("HOMR", read_homr.HOMR)
ETUDE = (Path(__file__).parent / "data/chopin-op10-1-mutopia.pdf").read_bytes()
with_audiveris = pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
with_homr = pytest.mark.skipif(not os.path.exists(HOMR), reason="homr is not installed; set HOMR")

NEW_LINE, DOUBLE_LINE = '<print new-system="yes"/>', '<barline><bar-style>light-light</bar-style></barline>'
OPENING = ("<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
           "<clef><sign>G</sign><line>2</line></clef></attributes>")


def names(musicxml: bytes) -> list[str]:
    return [measure.name for measure in score_index(musicxml).measures]


def numbers(first: int, last: int) -> list[str]:
    return [str(number) for number in range(first, last + 1)]


def reading(bars: list[tuple[int, str]], first: int = 1) -> bytes:
    note = "<note><pitch><step>C</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>"
    measures = "".join(f'<measure number="{number}">{before}{OPENING if number == first else ""}{note * beats}</measure>'
                       for number, (beats, before) in enumerate(bars, first))
    return ('<score-partwise version="4.0"><identification><encoding><software>Audiveris 5.11.0</software></encoding></identification>'
            '<part-list><score-part id="P1"><part-name>P</part-name></score-part></part-list>'
            f'<part id="P1">{measures}</part></score-partwise>').encode()


def lines_of_four(lines: int) -> list[tuple[int, str]]:
    return [(4, NEW_LINE if line and not bar else "") for line in range(lines) for bar in range(4)]


def as_an_archive(musicxml: bytes) -> bytes:
    sink = io.BytesIO()
    with zipfile.ZipFile(sink, "w") as archive:
        archive.writestr("score.xml", musicxml)
    return sink.getvalue()


@pytest.mark.parametrize("printed, expected", [
    ({0: 105, 4: 109, 8: 113}, numbers(105, 116)),
    ({4: 109, 8: 113}, numbers(105, 116)),
    ({4: 6, 8: 10}, numbers(1, 4) + numbers(6, 13)),
    ({0: 21, 4: 25, 8: 28}, [*numbers(21, 27), "27a", *numbers(28, 31)]),
    ({0: 105, 4: 3, 8: 113}, numbers(105, 116)),
    ({0: 1, 4: 5, 8: 1, 12: 5}, numbers(1, 16)),
    ({4: 4, 8: 1, 12: 5}, numbers(1, 16)),
    ({4: 5, 8: 20, 12: 24}, [*numbers(1, 8), *numbers(20, 27)]),
    ({0: 293, 4: 297, 8: 299, 12: 303}, [*numbers(293, 298), "298a", "298b", *numbers(299, 306)]),
])
def test_bars_take_the_numbers_printed_at_the_start_of_their_lines(printed, expected):
    numbered = pdf_reader.numbered_as_printed(reading(lines_of_four(4 if 12 in printed else 3)), printed)
    assert names(numbered) == expected


@pytest.mark.parametrize("printed", [{}, {0: 105}, {4: 3, 8: 5}, {0: 105, 4: 212}, {0: 79, 4: 83, 8: 5, 12: 9}, {4: 6},
                                     {4: 37, 8: 5, 12: 9}, {8: 5, 12: 9}])
def test_numbers_that_do_not_agree_with_the_bars_or_start_again_change_nothing(printed):
    read = reading(lines_of_four(4))
    assert pdf_reader.numbered_as_printed(read, printed) == read


@pytest.mark.parametrize("printed", [{3: 4}, {3: 4, 7: 8}])
def test_a_pickup_the_print_counts_as_bar_1_is_bar_1(printed):
    read = reading([(1, ""), *[(4, NEW_LINE if bar in (3, 7) else "") for bar in range(1, 10)]], first=0)
    numbered = pdf_reader.numbered_as_printed(read.replace(b'number="0"', b'number="0" implicit="yes"'), printed)
    assert names(numbered) == numbers(1, 10)
    assert pdf_reader.problem_spots(numbered)[0] == []


def test_a_pickup_of_one_note_is_bar_0_where_the_print_does_not_count_it():
    read = reading([(1, ""), *[(4, NEW_LINE if bar == 3 else "") for bar in range(1, 8)]])
    assert names(pdf_reader.numbered_as_printed(read, {3: 3})) == numbers(0, 7)


def test_a_bar_the_print_does_not_have_is_not_found_in_the_numbers():
    index = score_index(pdf_reader.numbered_as_printed(reading(lines_of_four(3)), {0: 105, 4: 109}))
    assert index.bar(105).index == 1
    with pytest.raises(PositionError):
        index.bar(1)


def test_the_two_parts_of_a_bar_split_by_the_end_of_a_line_are_one_bar():
    hymn = [(1, ""), (4, ""), (3, ""), (1, NEW_LINE), (4, ""), (3, ""), (1, NEW_LINE), (4, ""), (3, "")]
    assert names(pdf_reader.numbered_as_printed(reading(hymn, first=0), {})) == numbers(0, 6)
    assert names(pdf_reader.numbered_as_printed(reading(hymn, first=0), {3: 3, 6: 6})) == numbers(0, 8)


@pytest.mark.parametrize("opening", [2, 4])
def test_two_bars_that_lost_beats_around_the_end_of_a_line_stay_two_bars(opening):
    bars = [(opening, ""), (4, ""), (3, ""), (1, NEW_LINE), (4, ""), (4, "")]
    assert names(pdf_reader.numbered_as_printed(reading(bars), {})) == numbers(1, 6)


def test_a_long_rest_written_as_one_bar_does_not_renumber_the_bars_before_it():
    part = note_list(12, {5: 16, 9: 20}).replace("m2 len=4\n1.1: 4 C5", "m2 len=4\n1.1: 4 r")
    assert names(from_notes.hand_in([part]).score) == [*numbers(1, 4), *numbers(16, 23)]


def test_short_bars_inside_a_line_stay_two_bars():
    assert names(pdf_reader.clean(as_an_archive(reading([(4, ""), (3, ""), (1, ""), (4, "")])))) == numbers(1, 4)


@with_audiveris
def test_a_page_from_the_middle_of_a_piece_keeps_the_numbers_of_the_print():
    second_page = pdf_reader.read_pdf(pdf_reader.only_pages(ETUDE, [2]), AUDIVERIS)
    found = names(second_page.musicxml)
    assert (found[0], found[-1]) == ("11", "23")


@with_audiveris
def test_numbers_are_found_on_a_page_whose_small_staves_the_reader_enlarges():
    small = pikepdf.open(io.BytesIO(pdf_reader.only_pages(ETUDE, [2])))
    small.pages[0].contents_add(b"q 0.65 0 0 0.65 0 0 cm", prepend=True)
    small.pages[0].contents_add(b"Q")
    sink = io.BytesIO()
    small.save(sink)
    found = names(pdf_reader.read_pdf(sink.getvalue(), AUDIVERIS).musicxml)
    assert (found[0], found[-1]) == ("11", "23")


@with_homr
def test_a_scan_of_a_page_from_the_middle_of_a_piece_keeps_the_numbers_of_the_print():
    scan = io.BytesIO()
    pypdfium2.PdfDocument(ETUDE)[1].render(scale=300 / 72).to_pil().convert("RGB").save(scan, "PDF", resolution=300)
    found = names(read_homr.read_pdf(scan.getvalue(), HOMR, "/audiveris/is/not/here").musicxml)
    assert (found[0], found[-1]) == ("11", "23")


def note_list(bars: int, printed: dict[int, int], first: int = 1, page: int = 1) -> str:
    written = [f"m{bar} len={1 if bar == 0 else 4}{f' no={printed[bar]}' if bar in printed else ''}\n1.1: {1 if bar == 0 else 4} C5"
               for bar in range(first, first + bars)]
    return "\n".join([f"N1 page={page} div=1 ts=4/4 ks=0", "i: 1=Flute", *written]).replace("1.1: ", "1.1: clef=G ", 1)


def test_a_careful_reading_takes_the_numbers_its_pages_print():
    pages = [note_list(8, {1: 56, 5: 60}, page=4), note_list(8, {1: 64, 5: 68}, page=5)]
    assert [problem for page in pages for problem in note_rules.problems(page)] == []
    built = from_notes.hand_in(pages)
    assert names(built.score) == numbers(56, 71)
    assert {page: list(bars) for page, bars in built.bars.items()} == {4: list(range(56, 64)), 5: list(range(64, 72))}


def test_a_careful_reading_counts_the_pickup_as_the_print_does():
    assert names(from_notes.hand_in([note_list(10, {6: 7}, first=0)]).score) == numbers(1, 10)
    assert names(from_notes.hand_in([note_list(10, {6: 6}, first=0)]).score) == numbers(0, 9)


def test_a_printed_number_is_a_number():
    assert note_rules.problems(note_list(2, {1: "x"})) == ["The bar number printed at a bar is written no=12, not no=x"]
