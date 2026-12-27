import re
import xml.etree.ElementTree as ET
from pathlib import Path

import music21
import pytest

from engine.render import musicxml_text
from engine.ties import take_slurs_on_rests
from tests.test_page_gate import counted
from tools.page_gate import MEI, S, bare, first_notes, numbered_notes, ours, page_checks, shape

CORPUS = Path(music21.__file__).parent / "corpus"
DATA = Path(__file__).parent / "data"
SCANNED = "local/ravel-oiseaux-tristes-scan-verovio-crashed-beam-setting0.mxl"


def drawn_pages(score: bytes, output: str = "card", bars: tuple[int, int] | None = None) -> list[ET.Element]:
    return [ET.fromstring(page) for page in ours(score, None, bars, output == "PDF")[output]]


def drawn(pages: list[ET.Element], *kinds: str) -> list[ET.Element]:
    return [group for page in pages for group in page.iter(f"{S}g") if group.get("class") in kinds]


@pytest.mark.parametrize("name, bars", [("piano/dvorak-9-2.mxl", (15, 19)), (SCANNED, None), ("local/hairpins/ravel-barque-bar-98.musicxml", None)])
def test_signs_words_and_hairpins_stand_clear_of_each_other_and_of_the_notes(name, bars):
    pages = drawn_pages((DATA / name).read_bytes(), bars=bars)
    found = page_checks(pages)
    assert drawn(pages, "dynam", "dir", "tempo", "hairpin") and not found["mark on mark"] and not found["mark on music"]


@pytest.mark.parametrize("name, bars", [("beethoven/opus18no1/movement2.mxl", (105, 105)), ("beethoven/opus18no1/movement2.mxl", (98, 98)), ("haydn/opus74no1/movement2.mxl", (147, 147))])
def test_signs_that_belong_together_stay_on_one_row_for_each_player(name, bars):
    pages = drawn_pages((CORPUS / name).read_bytes(), bars=bars)
    signs = map(shape, drawn(pages, "dynam", "hairpin"))
    heights = sorted(sum(y for _, y in sign[:4]) / 4 for sign in signs if sign)
    assert 1 + sum(below - above > 180 for above, below in zip(heights, heights[1:])) == 4
    assert not page_checks(pages)["mark on mark"]


@pytest.mark.parametrize("name, lost", [("slurs/holmes-viens-bar-50.musicxml", 3), ("slurs/chaminade-tu-me-dirais-bar-32.musicxml", 2), ("local/slurs/ravel-barque-bars-60-64.musicxml", 5)])
def test_slurs_on_rests_join_what_the_file_joins(name, lost):
    score, notes = numbered_notes((DATA / name).read_bytes())
    alone, found = (counted(drawing, score, notes) for drawing in (bare(score), ours(score, None, None, False)))
    assert len(alone["slurs missing"]) == lost
    assert not found["slurs missing"] and not found["slurs to another note"] and not found["slurs added"] and not found["spike"]


@pytest.mark.parametrize("name", ["slurs/stanford-sweet-and-low-bar-19.musicxml", "local/slurs/ravel-barque-bar-71.musicxml"])
def test_a_slur_from_a_rest_goes_over_the_run_that_follows(name):
    [slur] = drawn(drawn_pages((DATA / name).read_bytes()), "slur")
    start, middle, _, end = [float(y) for y in re.findall(r",([\d.]+)", slur.find(f"{S}path").get("d"))][:4]
    assert middle < min(start, end)


def test_a_slur_on_a_rest_whose_end_is_written_before_its_start_keeps_that_end():
    bar = "<measure>{}<backup><duration>4</duration></backup>{}</measure>"
    note = '<note id="{}">{}<duration>{}</duration><voice>{}</voice>{}</note>'
    slur = '<notations><slur type="{}" number="1"/></notations>'
    pitch = "<pitch><step>E</step><octave>5</octave></pitch>"
    first = bar.format(note.format("a", pitch, 2, 1, "") + note.format("b", pitch, 2, 1, slur.format("stop")), note.format("c", "<rest/>", 4, 2, slur.format("start")))
    second = bar.format(note.format("d", pitch, 4, 1, slur.format("stop")), note.format("e", pitch, 4, 2, ""))
    bars = ET.fromstring(f"<part>{first}{second}</part>").findall("measure")
    assert [(start.get("id"), end.get("id")) for start, end, _ in take_slurs_on_rests(bars)] == [("c", "b")]


@pytest.mark.parametrize("name, start, end", [
    ("homr/medtner-op26-2-p1.musicxml", ("7", "2", "G4"), ("8", "1", "G4")),
    ("movements/choral-songs-02-invalid-page-1.mxl", ("15", "2", "F4"), ("16", "1", "D4")),
])
def test_a_slur_into_another_voice_keeps_its_end(name, start, end):
    score, notes = numbered_notes((DATA / name).read_bytes())
    places = {name: (note["bar"], note["voice"], note["pitch"].replace("-1", "")) for name, note in notes.items()}
    root = ET.fromstring(ours(score, None, None, False)["mei"])
    first_of = first_notes(root)
    slurs = [[places.get(first_of.get(slur.get(side)[1:], slur.get(side)[1:])) for side in ("startid", "endid")] for slur in root.iter(f"{MEI}slur") if slur.get("endid")]
    assert [start, end] in slurs


def test_no_slur_shoots_up_as_a_spike():
    pages = drawn_pages((DATA / "chopin_ballade_op23_pdmx.mxl").read_bytes(), bars=(25, 31))
    assert drawn(pages, "slur") and not page_checks(pages)["spike"]


@pytest.mark.parametrize("output", ["card", "PDF"])
def test_long_words_at_the_end_of_a_line_stay_on_the_page(output):
    root = ET.parse(DATA / "export-brahms-118-2.musicxml").getroot()
    for measure in root.find("part").findall("measure"):
        note = [place for place, element in enumerate(measure) if element.tag == "note"][-1]
        measure.insert(note, ET.fromstring('<direction placement="below"><direction-type><words>ed appassionato poco a poco</words></direction-type><staff>2</staff></direction>'))
    pages = drawn_pages(ET.tostring(root), output)
    assert drawn(pages, "dir") and not page_checks(pages)["past the edge"]


def heights_of_the_words(score: bytes) -> list[float]:
    page = drawn_pages(score, bars=(1, 3))[0]
    return [float(text.get("y")) for verse in page.iter(f"{S}g") if verse.get("class") == "verse" for text in verse.iter(f"{S}text") if text.get("y")]


def test_words_numbered_as_a_second_verse_stand_as_near_to_their_staff_as_a_first():
    score = musicxml_text((CORPUS / "bach/bwv427.mxl").read_bytes())
    assert 'number="1"' not in "".join(re.findall(r"<lyric\b[^>]*>", score))
    assert heights_of_the_words(score.encode()) == heights_of_the_words(re.sub(r'(<lyric\b[^>]*\bnumber=)"2"', r'\1"1"', score).encode())


def test_a_slur_from_a_rest_to_a_rest_below_another_voice_bends_downwards():
    [path] = [path for slur in drawn(drawn_pages((DATA / "slurs/satie-tendrement-bars-75-78.musicxml").read_bytes()), "slur") for path in slur.iter(f"{S}path")]
    points = [(float(x), float(y)) for x, y in re.findall(r"([\d.]+),([\d.]+)", path.get("d"))[:4]]
    (x0, y0), (x1, y1), _, (x3, y3) = points
    assert y1 > y0 + (y3 - y0) * (x1 - x0) / (x3 - x0)
