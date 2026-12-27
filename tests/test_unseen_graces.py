import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from engine.annotate import render
from engine.annotations import AnnotationList
from engine.render import load_toolkit
from engine.score import MEI

SLURS = Path(__file__).parent / "data" / "slurs"
SVG = "{http://www.w3.org/2000/svg}"
TALLEST_PAGE = 60_000


@pytest.mark.parametrize("name", ["berg-op3-2-bars-176-179", "berg-op3-2-bars-219-221", "bridge-tis-but-a-week-bars-17-18"])
def test_a_slur_or_tie_on_a_grace_note_nobody_sees_leaves_everything_on_the_page(name):
    for svg in render((SLURS / f"{name}.musicxml").read_bytes(), AnnotationList(annotations=[])).svgs:
        page = ET.fromstring(svg).find(f"{SVG}svg")
        width, height = map(float, page.get("viewBox").split()[2:])
        lines = [shape.get("d") or shape.get("points") for shape in page.iter() if shape.tag in (f"{SVG}path", f"{SVG}polyline", f"{SVG}polygon")]
        assert height < TALLEST_PAGE
        assert all(abs(float(number)) <= max(width, height) for line in lines for number in re.findall(r"-?\d+(?:\.\d+)?", line))


def test_grace_notes_nobody_sees_have_no_beam():
    mei = ET.fromstring(load_toolkit((SLURS / "haydn-op2-3-unseen-turn.musicxml").read_bytes()).getMEI())
    assert sum(note.get("visible") == "false" for note in mei.iter(f"{MEI}note")) == 4
    assert not any(all(note.get("visible") == "false" for note in beam.iter(f"{MEI}note")) for beam in mei.iter(f"{MEI}beam"))
