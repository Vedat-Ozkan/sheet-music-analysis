import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from engine.annotate import render
from engine.annotations import AnnotationList
from engine.render import HOMR_READING
from page_gate import in_the_file, measure, numbered_notes, ours

DATA = ROOT / "tests/data/pedals"
FAURE, BERG, COWEN, FALTIS = "faure-en-sourdine-bars-4-8", "berg-nacht-bars-1-4", "cowen-hail-bars-37-39", "faltis-unklarheit-bars-12-13"
A_CHORD = {"annotations": [{"type": "harmony", "at": {"measure": 4, "beat": 1}, "label": "I", "key": "Eb"}]}


def score_of(name: str) -> bytes:
    return (DATA / f"{name}.musicxml").read_bytes()


def pages(name: str, annotations: dict | None = None, **asked) -> str:
    drawn = render(score_of(name), AnnotationList.model_validate(annotations or {"annotations": []}), **asked)
    return "".join([*drawn.svgs, *drawn.print_pages()])


def counted(score: bytes) -> dict[str, dict[str, list]]:
    score, notes = numbered_notes(score)
    found = measure(ours(score, None, None, True) | {"seconds": 0}, in_the_file(score, notes), notes)
    return {output: {name: places for name, places in counts.items() if name.startswith("pedal signs") and places} for output, counts in found.items()}


@pytest.mark.parametrize("name", [FAURE, BERG, COWEN, FALTIS])
def test_a_clean_copy_has_every_pedal_sign_of_the_file_clear_of_everything(name):
    assert counted(score_of(name)) == {"card": {}, "PDF": {}}


def test_a_line_that_changes_goes_on_after_the_change():
    root = ET.fromstring(score_of(BERG))
    pedals = [(bar, direction, direction.find("direction-type/pedal")) for bar in root.iter("measure") for direction in bar.findall("direction") if direction.find("direction-type/pedal") is not None]
    for bar, direction, pedal in pedals[2::2]:
        bar.remove(direction)
    for sort, (_, _, pedal) in zip(("start", *["change"] * 3, "stop"), [pedals[0], *pedals[1::2]]):
        pedal.set("type", sort)
        pedal.set("sign", "no")
    assert counted(ET.tostring(root))["card"] == {}


@pytest.mark.parametrize("unseen", ["#00000000", "#FFFFFF"])
def test_a_sign_in_a_colour_nobody_can_see_is_not_printed(unseen):
    root = ET.fromstring(score_of(COWEN))
    for pedal in root.iter("pedal"):
        pedal.set("color", unseen)
    assert 'class="pedal' not in "".join(render(ET.tostring(root), AnnotationList(annotations=[])).svgs)


@pytest.mark.parametrize("untyped", ["<pedal/>", '<pedal sign="yes" line="no"/>', '<pedal line="yes"/>'])
def test_a_pedal_mark_that_does_not_say_what_it_does_is_left_out(untyped):
    root = ET.fromstring(score_of(FAURE))
    bar = root.find("part[2]/measure[2]")
    bar.insert(list(bar).index(bar.findall("note")[1]) + 1, ET.fromstring(f"<direction><direction-type>{untyped}</direction-type><staff>2</staff></direction>"))
    signs = [len(re.findall('class="pedal', "".join(render(score, AnnotationList(annotations=[])).svgs))) for score in (score_of(FAURE), ET.tostring(root))]
    assert signs[0] == signs[1] > 0


@pytest.mark.parametrize("sort", ["start", "stop"])
def test_words_written_together_with_a_pedal_mark_stay_where_they_are(sort):
    drawn = {}
    for together in (True, False):
        root = ET.fromstring(score_of(FAURE))
        bar, direction = next((bar, direction) for bar in root.iter("measure") for direction in bar.findall("direction")
                              if direction.find(f"direction-type/pedal[@type='{sort}']") is not None)
        words = ET.fromstring('<direction placement="above"><direction-type><words>espress.</words></direction-type><staff>1</staff></direction>')
        if together:
            words.append(direction.find("direction-type"))
            words[:] = [words[0], words[2], *direction.findall("offset"), words[1]]
            bar[list(bar).index(direction)] = words
        else:
            bar.insert(list(bar).index(direction), words)
        svg = "".join(render(ET.tostring(root), AnnotationList(annotations=[])).svgs)
        drawn[together] = [re.findall(r"translate\([^)]+\)", svg), re.findall(r'<text x="[^>]*', svg), svg.count('class="pedal'), svg.count("espress.")]
    assert drawn[True] == drawn[False]


@pytest.mark.parametrize("reader", ["Audiveris 5.4", HOMR_READING])
def test_a_score_read_from_a_pdf_or_a_photo_has_no_pedal_marks(reader):
    root = ET.fromstring(score_of(FAURE))
    for software in root.iter("software"):
        software.text = reader
    assert 'class="pedal' not in "".join(render(ET.tostring(root), AnnotationList(annotations=[])).svgs)
    assert counted(ET.tostring(root)) == {"card": {}, "PDF": {}}


def test_an_end_that_belongs_to_no_line_takes_no_line_away():
    root = ET.fromstring(score_of(BERG))
    bar = root.find("part[2]/measure")
    bar.insert(1, ET.fromstring('<direction><direction-type><pedal type="stop" line="yes"/></direction-type><staff>2</staff></direction>'))
    assert counted(ET.tostring(root))["card"] == {}


def test_signs_of_one_staff_stand_at_one_height_on_a_line():
    svg = render(score_of(BERG), AnnotationList(annotations=[])).svgs[0]
    for system in svg.split('class="system"')[1:]:
        heights = re.findall(r'<use [^>]*#E650[^>]*translate\([-\d.]+, ([-\d.]+)\)', system)
        assert len(set(heights)) == 1 < len(heights)


@pytest.mark.parametrize("asked", [{"annotations": A_CHORD}, {"piano": True}], ids=["analysis", "piano version"])
def test_only_a_clean_copy_of_the_score_has_pedal_signs(asked):
    assert 'class="pedal' in pages(FAURE)
    assert 'class="pedal' not in pages(FAURE, **asked)


@pytest.mark.parametrize("annotations", [None, A_CHORD], ids=["clean copy", "analysis"])
def test_words_about_the_pedal_are_on_every_page(annotations):
    root = ET.fromstring(score_of(FAURE))
    for words in ("con Pedale", "senza Ped."):
        root.find("part/measure").insert(1, ET.fromstring(f'<direction placement="above"><direction-type><words>{words}</words></direction-type></direction>'))
    drawn = render(ET.tostring(root), AnnotationList.model_validate(annotations or {"annotations": []}))
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", "".join(drawn.svgs)))
    assert "con Pedale" in text and "senza Ped." in text
