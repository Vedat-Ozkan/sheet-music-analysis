import re
from pathlib import Path

import pytest

from engine.performance import marked_index
from engine.render import load_toolkit

DATA = Path(__file__).parent / "data/named_signs"
OPEN_STRING, TURN, SHORT_TRILL = "#E5E7", "#E567", "#E56C"


@pytest.mark.parametrize("name, sign, times", [("dvorak-op61-bar-267", OPEN_STRING, 7), ("haydn-op76-5-bar-74", TURN, 1), ("schubert-d887-bar-118", SHORT_TRILL, 1)])
def test_a_sign_under_another_name_is_drawn(name, sign, times):
    assert load_toolkit((DATA / f"{name}.musicxml").read_bytes()).renderToSVG(1).count(sign) == times


def test_an_ending_is_printed_with_the_words_of_the_file_and_not_its_number():
    page = load_toolkit((DATA / "reichardt-fruehlingslied-endings.musicxml").read_bytes()).renderToSVG(1)
    endings = [re.sub(r"<[^>]*>|\s", "", text).strip("()") for text in re.findall(r'class="voltaBracket">(.*?)</text>', page, re.S)]
    assert set(endings) == {"1.-5.", "6."}


@pytest.mark.parametrize("words", [("1.-5.", "6."), ("[1.2.3.4.5.]", "[6.]"), ("la première fois", "la dernière fois")])
def test_the_words_of_an_ending_are_printed_and_leave_the_playing_order_as_it_was(words):
    score = (DATA / "reichardt-fruehlingslied-endings.musicxml").read_text()
    for before, after in zip(("1.-5.", "6."), words):
        score = score.replace(f">{before}</ending>", f">{after}</ending>")
    assert re.findall(r'<ending\b[^>]*\bn="([^"]*)"', load_toolkit(score.encode()).getMEI()) == list(words)
    assert [bar.name for bar in marked_index(score.encode()).played] == ["9", "10", "11", "12", "13", "14", "9", "15", "16", "17", "18", "19"]
