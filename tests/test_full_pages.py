import re
from pathlib import Path

import pytest

from engine.annotate import render
from engine.annotations import AnnotationList

DATA = Path(__file__).resolve().parent / "data"
PAPER_AT_USUAL_SIZE = 21000


def pdf_pages(name: str) -> tuple[int, set[int]]:
    pages = render((DATA / name).read_bytes(), AnnotationList(annotations=[]), view="clean", key=True).print_pages()
    return len(pages), {int(width) for page in pages for width in re.findall(r'class="definition-scale"[^>]* viewBox="0 0 (\d+) ', page)}


@pytest.mark.parametrize("name, most", [("pdf_warnings/haydn_she_never_told_audiveris.musicxml", 3), ("triplet_brahms_fruhlingstrost.musicxml", 6), ("pdf_warnings/schubert_die_stadt.mxl", 4)])
def test_notes_a_little_smaller_save_a_page_where_the_next_line_nearly_fits(name, most):
    count, widths = pdf_pages(name)
    assert count <= most
    assert PAPER_AT_USUAL_SIZE < max(widths) <= PAPER_AT_USUAL_SIZE / 0.9 + 10


@pytest.mark.parametrize("name", ["tuplet_rests/ave_maria_truth.mxl", "chopin_nocturne_op9_no2.mxl"])
def test_notes_keep_their_size_where_no_page_is_saved(name):
    assert pdf_pages(name)[1] == {PAPER_AT_USUAL_SIZE}


def test_the_pdf_asked_for_twice_has_the_same_pages():
    drawing = render((DATA / "pdf_warnings/haydn_she_never_told_audiveris.musicxml").read_bytes(), AnnotationList(annotations=[]), view="clean", key=True)
    first, second = ([re.sub(r'(?:id|href)="[^"]*"', "", page) for page in drawing.print_pages()] for _ in range(2))
    assert first == second
