import json
from pathlib import Path

import pytest

from engine import annotate, output_checks
from engine.annotations import AnnotationList
from engine.overlay import PageLayout
from engine.render import load_toolkit, parse_measures
from engine.score import ScoreIndex
from tests.test_output_checks import drawn_failures

DATA = Path(__file__).parent / "data"
CHOPIN_MARKS = [
    *({"type": "harmony", "at": {"measure": bar, "beat": beat}, "label": label, **({"key": "e"} if bar == 1 else {})}
      for bar, beat, label in [(1, 1, "i"), (2, 1, "V43"), (3, 1, "Fr43/iv"), (4, 1, "V7/iv"), (5, 1, "iv43"), (5, 2, "iiø42"),
                               (6, 2, "viio7"), (7, 1, "V7/III"), (8, 1, "iv7/iv"), (8, 2, "viio43/iv")]),
    {"type": "region", "start": {"measure": 1}, "end": {"measure": 8}, "staff": 2, "label": "left hand slides down by half steps"},
    {"type": "nct", "note": {"measure": 2, "beat": 1, "staff": 2, "pitch": "E4"}, "label": "SUS"},
    {"type": "voice_leading", "kind": "arrow", "from_note": {"measure": 3, "beat": 1, "staff": 2, "pitch": "D#4"},
     "to_note": {"measure": 3, "beat": 2, "staff": 2, "pitch": "D4"}, "label": "falls, not rises"},
    *({"type": "callout", "at": {"measure": bar, "beat": beat}, "number": number} for number, bar, beat in [(1, 3, 1), (2, 7, 1), (3, 1, 2)]),
]


def every_bar(path: Path, bars: str) -> tuple[bytes, list[dict], tuple[int, int]]:
    score = path.read_bytes()
    index = ScoreIndex(load_toolkit(score).getMEI())
    measures = index.numbers(parse_measures(bars))
    numbers = [bar.number for bar in index.select(*measures) if not bar.is_pickup]
    marks = [{"type": "harmony", "at": {"measure": number}, "label": "I", **({"key": "C"} if not position else {})}
             for position, number in enumerate(numbers)]
    marks.append({"type": "phrase", "start": {"measure": numbers[0]}, "end": {"measure": numbers[-1]}, "label": "a"})
    return score, marks, measures


def piece(name: str) -> tuple[bytes, list[dict], tuple[int, int] | None]:
    if name == "pickup-slice":
        score = (DATA / "chopin_prelude_op28_no4_reading.musicxml").read_bytes()
        return score, CHOPIN_MARKS, ScoreIndex(load_toolkit(score).getMEI()).numbers(("0", "8"))
    if name == "song-with-words":
        return every_bar(DATA / "lyrics" / "twinkle-melody-with-words.musicxml", "1-8")
    if name == "chorale":
        score = (DATA / "part_writing_bwv404.musicxml").read_bytes()
        return score, json.loads((DATA / "check_display" / "bach-reviewed.json").read_text())["annotations"], None
    if name == "mozart-k545":
        score = (DATA / "mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
        return score, json.loads((DATA / "analyses" / "mozart-k545-1-sonnet.json").read_text())["annotations"], (1, 12)
    if name == "six-voices-and-piano":
        return every_bar(DATA / "movements" / "choral-songs-02-invalid-page-2.mxl", "1-8")
    raise ValueError(f"no marked piece named {name}")


@pytest.mark.parametrize("name", [
    "pickup-slice",
    "song-with-words",
    "chorale",
    "mozart-k545",
    "six-voices-and-piano",
])
def test_a_marked_piece_is_drawn_with_no_failed_check_on_the_card_or_the_print(name, caplog, monkeypatch):
    score, marks, measures = piece(name)
    systems, check = {}, output_checks.check_drawing

    def keep(layouts, output, analysed):
        systems[output] = [len(system.measures) for layout in layouts for system in layout.systems]
        check(layouts, output, analysed)

    monkeypatch.setattr(output_checks, "check_drawing", keep)
    failed = drawn_failures(score, marks, caplog, measures)
    assert (failed, sorted(systems)) == (set(), ["PDF", "card"])
    assert all(0 not in counts and (len(counts) == 1 or counts[0] > 1) for counts in systems.values()), systems


def test_no_page_of_an_excerpt_is_drawn_twice_from_one_layout(monkeypatch):
    score, marks, measures = piece("song-with-words")
    drawn = []

    class Counted(PageLayout):
        def __init__(self, svg, index):
            super().__init__(svg, index)
            self.source = svg

        def draw(self, *given):
            drawn.append(self.source)
            super().draw(*given)

    monkeypatch.setattr(annotate, "PageLayout", Counted)
    annotate.render(score, AnnotationList.model_validate({"annotations": marks}), measures)
    assert drawn and len(drawn) == len(set(drawn))
