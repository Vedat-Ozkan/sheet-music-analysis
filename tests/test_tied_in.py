import re
import zipfile
from pathlib import Path

import music21
import pytest
import verovio

from engine.annotate import render
from engine.annotations import AnnotationList
from engine.correct import review_correction
from engine.render import engrave, engrave_pages, musicxml_text
from tools.page_gate import cut

CORPUS = Path(music21.__file__).parent / "corpus"
FLAT, NATURAL = "E260", "E261"


def movement(name: str) -> bytes:
    with zipfile.ZipFile(CORPUS / f"beethoven/{name}.mxl") as packed:
        return next(packed.read(name) for name in packed.namelist() if name.endswith("xml") and "META" not in name)


@pytest.fixture(scope="module")
def quartet() -> bytes:
    return movement("opus59no2/movement2")


def printed_flats(svg: str) -> list[int]:
    return [int(x) for x in re.findall(r'class="accid">(?:(?!class="note">).)*?#' + FLAT + r'-[^"]*" transform="translate\((\d+)', svg, re.S)]


@pytest.mark.parametrize("draw", [
    lambda score, bars: engrave(score, bars),
    lambda score, bars: engrave_pages(score, bars),
    lambda score, bars: render(score, AnnotationList(annotations=[]), measures=bars),
])
def test_a_passage_shows_the_sign_of_a_note_tied_in_from_before_it(quartet, draw):
    alone, with_the_bar_before = ("".join(draw(quartet, bars).svgs) for bars in ((63, 63), (62, 63)))
    of_the_viola = re.search(r'class="tie id-\S+ spanning">.*?<path d="([^"]+)"', alone, re.S)[1]
    end_of_the_tie = max(int(float(x)) for x in re.findall(r"([\d.]+),[\d.]+", of_the_viola))
    flats = printed_flats(alone)
    assert len(flats) == 4
    assert end_of_the_tie < min(flats)
    assert "spanning" not in with_the_bar_before


def test_the_next_note_on_the_line_gets_a_sign_when_it_sounds_otherwise():
    score = movement("opus132")
    two_bars, _ = cut(score, {}, lambda place, number: number in ("62", "63"))
    signs = re.findall(r'class="accid">(?:(?!class="note">).)*?#(E26\d)-', "".join(engrave(two_bars, (63, 63)).svgs), re.S)
    assert signs == [NATURAL, FLAT] * 2


@pytest.mark.parametrize("bar, gets_a_sign", [(63, True), (64, False)])
def test_a_corrected_bar_is_loaded_again_only_when_it_gets_a_sign(quartet, monkeypatch, bar, gets_a_sign):
    before = musicxml_text(quartet)
    note = re.compile(rf'(<measure\b[^>]*number="{bar}".*?<octave>)(\d)', re.S)
    after = note.sub(lambda found: found[1] + str(int(found[2]) + 1), before, count=1)
    loaded = []
    load = verovio.toolkit.loadData
    monkeypatch.setattr(verovio.toolkit, "loadData", lambda toolkit, notation: loaded.append(notation) or load(toolkit, notation))
    review_correction(before.encode(), after.encode(), part="P1")
    assert any('<note accid="' in notation for notation in loaded) == gets_a_sign
