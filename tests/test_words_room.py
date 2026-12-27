import io
import re
from pathlib import Path

import pytest
from PIL import Image

from engine.annotate import ANNOTATED_OPTIONS, _fold_long_words, _in_lines, render
from engine.annotations import AnnotationList
from engine.render import load_toolkit
from tests.test_page_gate import counted
from tools.page_gate import TEMPO_MARK, numbered_notes, ours

DATA = Path(__file__).parent / "data/words"


@pytest.mark.parametrize("name, fault", [("cowen-hail-bars-16-19", "words missing"), ("kinkel-rette-vater-bars-8-16", "words on words"), ("holmes-ton-nom-from-bar-17", "past the edge")])
def test_long_words_stay_on_the_page_and_leave_the_music_its_room(name, fault):
    score, notes = numbered_notes((DATA / f"{name}.musicxml").read_bytes())
    found = counted(ours(score, None, None, False), score, notes)
    assert not found[fault] and not found["mark on mark"]


@pytest.mark.parametrize("name", ["holmes-un-reve-bars-5-6", "mayer-quartet-bar-1"])
def test_a_long_line_of_words_ends_on_the_paper_as_it_is_printed(name):
    engraving = render((DATA / f"{name}.musicxml").read_bytes(), AnnotationList(annotations=[]))
    picture = Image.open(io.BytesIO(engraving.png(1, 2100))).convert("L")
    assert picture.crop((2090, 0, 2100, picture.height)).getextrema()[0] > 200


@pytest.mark.parametrize("name", ["lehmann-sir-spring-bars-1-10", "schumann-op-48-9-bars-44-51", "holmes-les-moutons-bars-6-12"])
def test_a_footnote_that_would_take_many_lines_beside_its_bar_begins_with_the_line_of_music(name):
    score, notes = numbered_notes((DATA / f"{name}.musicxml").read_bytes())
    found = counted(ours(score, None, None, False), score, notes)
    assert not any(found[fault] for fault in ("lines of words too many", "words on words", "words close together", "mark on music"))


def test_a_footnote_stands_below_the_star_that_points_to_it():
    page = render((DATA / "schumann-op-48-9-bars-44-51.musicxml").read_bytes(), AnnotationList(annotations=[])).svgs[0]
    star, footnote = (min(float(height) for height in re.findall(r'<text [^>]*\by="([-\d.]+)"', mark))
                      for text in (">*<", "IMSLP edition") for mark in re.findall(r'<g id="[^"]+" class="(?:dir|tempo)".*?</g>', page, re.S) if text in mark)
    assert star < footnote


def test_the_box_around_long_words_moves_onto_the_page_with_them(caplog):
    engraving = render((DATA / "carreno-quartet-from-bar-136.musicxml").read_bytes(), AnnotationList(annotations=[]))
    boxed = re.findall(r'<rect stroke-width="\d+" fill-opacity="0" x="([\d.]+)"[^>]*/>\s*<text x="([\d.]+)"', engraving.svgs[0])
    assert len(boxed) == 3 and all(float(box) < float(words) for box, words in boxed)
    assert not caplog.messages


def test_long_words_above_the_music_stay_at_their_bar():
    score, notes = numbered_notes((DATA / "arriaga-quartet-movement-note.musicxml").read_bytes())
    assert not counted(ours(score, None, None, False), score, notes)["words missing"]


@pytest.mark.parametrize("mark", ["(\ueca5 \ueca5 = 126)", "\ueca5 \ueca5 \ueca5 = 88", "( \ueca5 = 154 )", "\ueca5 = 60 al 72", "\ueca5 = \ueca5 = 60", "\ueca5 \uecb7 = 112 – 120", "\ueca5 = about 72"])
def test_a_tempo_mark_is_not_broken_inside_however_narrow_its_room(mark):
    assert TEMPO_MARK.fullmatch(mark)
    assert _in_lines(f"Allegro {mark} vivo", 3).count("<lb/>") == 3 and mark in _in_lines(f"Allegro {mark} vivo", 3)


def test_the_page_check_counts_a_tempo_mark_broken_inside(monkeypatch):
    monkeypatch.setattr("engine.annotate.UNBROKEN", re.compile(r"[^ \n]+"))
    score, notes = numbered_notes((DATA / "reger-op-54-2-andante.musicxml").read_bytes())
    assert counted(ours(score, None, None, False), score, notes)["tempo marks broken"]


def printed_lines(name: str) -> list[list[str]]:
    page = render((DATA / f"{name}.musicxml").read_bytes(), AnnotationList(annotations=[])).svgs[0]
    marks = re.findall(r'<g id="[^"]+" class="(?:dir|tempo)".*?</g>', page, re.S)
    return [[" ".join(re.sub(r"<[^>]+>", "", line).split()) for line in re.split(r'<tspan [^>]*class="lb">', mark)] for mark in marks]


def test_the_note_sign_and_number_of_a_tempo_mark_stay_on_one_line():
    assert ["Andante semplice con variazione", "", "( \ueca7 = 84-86)"] in printed_lines("reger-op-54-2-andante")


def test_a_long_remark_keeps_the_lines_of_the_file():
    assert ["pour arriver à ici, encore un peu plus", "lent que", "Tempo", "et rejoindre peu à peu le Tempo I"] in printed_lines("koechlin-op-51-bars-71-74")


def test_words_that_cannot_be_broken_are_not_laid_out_again():
    laid_out = []
    _fold_long_words(load_toolkit((DATA / "mayer-quartet-bar-1.musicxml").read_bytes(), ANNOTATED_OPTIONS), laid_out.append)
    assert not laid_out


def test_a_bar_in_which_a_word_is_only_held_may_share_a_crowded_line():
    score, notes = numbered_notes((DATA / "holmes-un-reve-bars-77-92.mxl").read_bytes())
    assert counted(ours(score, None, None, False), score, notes)["lines"] == 14


def test_blanks_that_are_not_printed_take_no_room():
    score, notes = numbered_notes((DATA / "holmes-la-gloire-bars-36-38.musicxml").read_bytes())
    assert counted(ours(score, None, None, False), score, notes)["lines"] == 1


@pytest.mark.parametrize("name, words", [("davies-cradle-song-bars-1-2", "Moving gently \ueca5 = about 72"), ("bizet-douce-mer-bar-1", "Andantino * (\ueca5 \uecb7 = 52)")])
def test_words_after_the_number_of_a_tempo_mark_are_printed_after_it_and_its_bracket(name, words):
    tempo = re.search(r"<tempo\b.*?</tempo>", load_toolkit((DATA / f"{name}.musicxml").read_bytes()).getMEI(), re.S)
    assert " ".join(re.sub(r"<[^>]+>", "", tempo.group(0)).split()) == words
