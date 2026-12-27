import re
from html import unescape
from pathlib import Path

import pytest

from engine.annotate import ANNOTATED_OPTIONS
from engine.render import load_toolkit

DATA = Path(__file__).parent / "data/word_marks"


def printed(name: str) -> list[str]:
    mei = load_toolkit((DATA / f"{name}.musicxml").read_bytes(), ANNOTATED_OPTIONS).getMEI()
    marks = re.findall(r"<(dir|dynam|tempo)\b[^>]*>(.*?)</\1>", mei, flags=re.S)
    return [" ".join(unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<lb\b[^>]*/>", " / ", inside))).split()) for _, inside in marks]


@pytest.mark.parametrize("name, words", [("franz-um-mitternacht-bar-28", "frei im Takt / senza tempo"),
                                         ("lindsay-good-night-bar-39", "without repeat / but with Coda, / & then 2nd verse")])
def test_words_on_several_lines_do_not_run_together(name, words):
    assert words in printed(name)


@pytest.mark.parametrize("name, words", [("schubert-staendchen-d889-bar-38", "Da Capo / al Fine."), ("puget-bon-cure-bar-30", "To \ue048")])
def test_formatting_tags_inside_words_are_not_printed(name, words):
    assert words in printed(name)


@pytest.mark.parametrize("name", ["dittersdorf-quartet-bar-65", "janacek-quartet-2-bar-252"])
def test_a_loudness_mark_the_file_writes_twice_at_one_moment_is_printed_once(name):
    assert not [words for words in printed(name) if re.fullmatch(r"(\w+) \1", words)]


@pytest.mark.parametrize("name, words", [("berg-nacht-bar-11", "mf marcato"), ("mendelssohn-op12-quartet-bar-258", "dolce p")])
def test_a_word_beside_a_loudness_mark_stands_on_the_side_the_file_gives_it(name, words):
    assert words in printed(name)


def test_two_words_at_one_moment_are_not_printed_over_each_other():
    page = load_toolkit((DATA / "ravel-quartet-finale-bar-1.musicxml").read_bytes(), ANNOTATED_OPTIONS).renderToSVG(1)
    heights = re.findall(r'class="dir[^"]*">.*?<text x="[^"]*" y="(\d+)"', page, flags=re.S)
    assert len(heights) == len(set(heights)) == 9


def test_words_before_and_after_a_metronome_mark_stay_on_its_line():
    assert "Con moto ( \ueca5 = 116)" in printed("corder-loves-journey-bar-1")[0]


def test_a_word_above_the_staff_keeps_its_order_with_a_loudness_mark_below():
    assert printed("delius-quartet-bar-181")[:2] == ["cantabile", "mf"]
