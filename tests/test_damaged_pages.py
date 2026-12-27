import resource
import subprocess
import sys
from pathlib import Path

import pytest

SLURS = Path(__file__).parent / "data" / "slurs"
TWO_GIGABYTES = 2_000_000_000
PAGE_AS_THE_ENGRAVER_LEAVES_IT = """
import sys
from pathlib import Path
from engine import check_display, slurs
from engine.annotate import ANNOTATED_OPTIONS
from engine.annotations import AnnotationList
from engine.comparison import Label
from engine.overlay import PageLayout
from engine.render import VEROVIO_OPTIONS, new_toolkit
from engine.score import ScoreIndex

toolkit = new_toolkit()
toolkit.setOptions({**VEROVIO_OPTIONS, **ANNOTATED_OPTIONS})
toolkit.loadData(Path(sys.argv[1]).read_text())
svg, index = toolkit.renderToSVG(1), ScoreIndex(toolkit.getMEI())
layout, bar = PageLayout(svg, index), index.measures[0]
staves = [staff.y for measure in layout.measures.values() for staff in measure.numbered.values()]
assert max(staves) - min(staves) > 1_000_000_000
"""
STEPS = {
    "walking along a slur": ("berg-op3-2-bars-176-179", """
for _, *numbers in slurs.SLUR.findall(svg):
    slurs._taken(list(map(float, numbers)), [("note", 0, -5e9, 30_000, 1e10)], [])
"""),
    "a ring between two staves": ("berg-op3-2-bars-219-221", """
for measure in index.measures:
    for note in measure.events:
        if note.pitch and note.staff == 2:
            place = {"measure": measure.number, "beat": float(measure.beat_of(note.onset)), "staff": note.staff, "pitch": note.pitch}
            ring = {"type": "voice_leading", "kind": "ring", "from_note": place, "label": "R"}
            PageLayout(svg, index).draw(AnnotationList(annotations=[ring]), "all", None)
"""),
    "room under a student's labels": ("berg-op3-2-bars-176-179", """
ours = {"annotations": [{"type": "harmony", "at": {"measure": bar.number, "beat": 1}, "label": "V", "key": "C"}]}
asked = check_display.draw(layout, check_display.compare([Label(bar.number, 1.0, "C", "V")], ours, index))
assert 0 < max(asked.values()) < 1000
"""),
}


@pytest.mark.parametrize("score, step", STEPS.values(), ids=STEPS)
def test_a_step_ends_soon_on_a_page_with_staves_and_slurs_far_off_the_paper(score, step):
    limit = lambda: resource.setrlimit(resource.RLIMIT_AS, (TWO_GIGABYTES, TWO_GIGABYTES))
    done = subprocess.run([sys.executable, "-c", PAGE_AS_THE_ENGRAVER_LEAVES_IT + step, SLURS / f"{score}.musicxml"],
                          preexec_fn=limit, timeout=60, capture_output=True, text=True, cwd=Path(__file__).parents[1])
    assert done.returncode == 0, done.stderr[-2000:]
