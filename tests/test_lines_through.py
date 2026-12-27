import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import pytest

from tools.page_gate import S, groups, kind, lines_along, ours, page_checks

DATA = Path(__file__).parent / "data/lines_through"
DASHES, SLUR, VERSES_THAT_END, HELD_OVER_A_LINE_BREAK, FRAMED = (
    "holmes-heure-de-pourpre-bar-42.musicxml", "mackenzie-summer-at-last-bars-22-24.musicxml", "faisst-niederlaendisches-wiegenlied-openscore.mxl",
    "kinkel-traumdeutung-openscore.mxl", "warlock-rutterkin-bar-10.musicxml")


def pages_of(name: str) -> list[ET.Element]:
    return [ET.fromstring(page) for page in ours((DATA / name).read_bytes(), None, None, False)["card"]]


def word_lines(page: ET.Element) -> list[ET.Element]:
    return [line for group in page.iter(f"{S}g") if kind(group) == "syl" for line in group.findall(f"{S}rect")]


@pytest.mark.parametrize("name", [DASHES, SLUR, VERSES_THAT_END, HELD_OVER_A_LINE_BREAK, FRAMED])
def test_no_line_runs_through_other_signs(name):
    assert not page_checks(pages_of(name))["line through"]


def test_the_dashes_after_a_word_are_kept_beside_a_hairpin():
    [system] = groups(pages_of(DASHES)[0], "system")
    assert len(lines_along(system)) > 1 and len(list(groups(system, "hairpin"))) > 0


def test_a_word_held_over_a_line_break_goes_on_in_every_verse():
    systems = [system for page in pages_of(HELD_OVER_A_LINE_BREAK) for system in groups(page, "system")]
    assert len({line.get("y") for line in word_lines(systems[-1])}) == 3


def test_a_word_line_ends_where_another_verse_goes_on():
    lines = [line for page in pages_of(VERSES_THAT_END) for line in word_lines(page) if float(line.get("width")) > 200]
    ends = [float(line.get("x")) + float(line.get("width")) for line in lines]
    assert len(ends) == 3 and max(ends) - min(ends) < 1


def test_a_word_held_while_another_verse_sings_keeps_its_line():
    [page] = pages_of("arne-rule-britannia-bars-8-9.musicxml")
    ends = Counter(round(float(line.get("x")) + float(line.get("width"))) for line in word_lines(page) if float(line.get("width")) > 630)
    assert max(ends.values()) == 4


@pytest.mark.parametrize("name", ["paradis-auferstehungsmorgen-bars-5-8.musicxml", "bizet-douce-mer-bars-21-24.musicxml"])
def test_a_grace_note_under_a_held_word_leaves_the_page_whole(name, caplog):
    assert len(pages_of(name)) == 1
    assert "every page is within paper size" not in caplog.text
