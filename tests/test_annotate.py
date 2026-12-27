import io
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import get_args

import pytest
from PIL import Image, ImageChops, ImageStat

from engine.annotate import AnnotationError, render
from engine.annotations import Annotation, AnnotationList
from engine.export import export_midi
from engine.overlay import ARROW, ERROR, PageLayout
from engine.render import engrave, load_toolkit, musicxml_text
from engine.score import PositionError, ScoreIndex
from eval.review import problems_in

GOLDEN = Path(__file__).parent / "golden" / "chopin_m1-8_all.png"
SPEC = Path(__file__).parent.parent / "docs" / "annotation-spec.md"
CHOIR_WITH_A_LONG_SOLO = Path(__file__).parent / "data" / "movements" / "choral-songs-02-invalid-page-1.mxl"


def test_example_renders_on_one_page(chopin, chopin_annotations):
    page = render(chopin, chopin_annotations, measures=(1, 8))
    svg = page.svgs[0]
    assert page.page_count == 1
    assert "bounding-box" not in svg
    assert svg.count(">PAC<") == 2
    assert svg.count("<circle") == 4
    assert svg.count("<ellipse") >= 4


def test_views_show_different_layers(chopin, chopin_annotations):
    harmony = render(chopin, chopin_annotations, measures=(1, 8), view="harmony").svgs[0]
    voices = render(chopin, chopin_annotations, measures=(1, 8), view="voice_leading").svgs[0]
    form = render(chopin, chopin_annotations, measures=(1, 8), view="form").svgs[0]
    assert ">tonic<" in harmony and "fill-opacity" not in harmony and ERROR not in harmony
    assert ARROW in voices and ERROR not in voices and ">tonic<" not in voices and ">PAC<" not in voices
    assert ">PAC<" in form and "ornamented repeat" in form and ">vi<" not in form


def test_all_bad_positions_are_reported_together(chopin):
    annotations = AnnotationList.model_validate(
        {
            "annotations": [
                {"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I"},
                {"type": "harmony", "at": {"measure": 99, "beat": 1}, "label": "V"},
                {"type": "nct", "note": {"measure": 1, "beat": 4, "staff": 2, "pitch": "C2"}, "label": "P"},
            ]
        }
    )
    with pytest.raises(AnnotationError) as error:
        render(chopin, annotations)
    assert len(error.value.problems) == 2
    assert error.value.problems[0].startswith("annotations[1] (harmony): Measure 99 does not exist")
    assert "D2 (staff 2)" in error.value.problems[1]


def test_unknown_fields_are_rejected():
    with pytest.raises(ValueError):
        AnnotationList.model_validate({"annotations": [{"type": "harmony", "at": {"measure": 1}, "label": "I", "x": 3}]})


def test_matches_golden_image(chopin, chopin_annotations):
    png = render(chopin, chopin_annotations, measures=(1, 8)).png(1, width=800)
    if not GOLDEN.exists():
        GOLDEN.write_bytes(png)
        pytest.skip("golden image created")
    actual, expected = (Image.open(source).convert("L") for source in (io.BytesIO(png), GOLDEN))
    assert actual.size == expected.size
    assert ImageStat.Stat(ImageChops.difference(actual, expected)).mean[0] < 1.0


def test_renders_from_a_worker_thread(chopin, chopin_annotations):
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=2) as pool:
        pages = list(pool.map(lambda _: render(chopin, chopin_annotations, measures=(1, 8)).page_count, range(2)))
    assert pages == [1, 1]


def test_chord_symbols_and_regions_for_music_roman_numerals_do_not_fit(chopin):
    annotations = AnnotationList.model_validate(
        {
            "annotations": [
                {"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "Ebmaj7"},
                {"type": "harmony", "at": {"measure": 2, "beat": 1}, "label": "C7(#11)/E"},
                {"type": "region", "start": {"measure": 1, "beat": 1}, "end": {"measure": 2}, "label": "pedal on Eb"},
            ]
        }
    )
    svg = render(chopin, annotations, measures=(1, 2)).svgs[0]
    assert ">E♭maj7<" in svg and ">C7(♯11)<" in svg and ">E<" in svg
    assert "stroke-dasharray" in svg and ">pedal on E♭<" in svg
    assert ">tonic<" not in svg and ">dominant<" not in svg


def test_alternative_reading_is_a_dotted_bracket_under_the_numerals(chopin, chopin_annotations):
    alternative = {"type": "alternative", "start": {"measure": 6, "beat": 1}, "end": {"measure": 6}, "label": "c: V7 i", "callout": 5}
    annotations = AnnotationList.model_validate(
        {"annotations": chopin_annotations.model_dump(exclude_none=True)["annotations"] + [alternative]})
    page = render(chopin, annotations, measures=(1, 8))
    assert page.page_count == 1
    assert ">c:<" in page.svgs[0] and 'stroke-dasharray="1 70"' in page.svgs[0]
    assert ">c:<" not in render(chopin, annotations, measures=(1, 8), view="form").svgs[0]


@pytest.mark.parametrize("next_chord_after", [1, 2])
def test_alternative_at_the_foot_of_a_page_is_drawn_once(chopin, monkeypatch, next_chord_after):
    drawn = []
    to_svg = PageLayout.to_svg
    monkeypatch.setattr(PageLayout, "to_svg", lambda layout: drawn.append(layout) or to_svg(layout))
    chord = lambda bar: {"type": "harmony", "at": {"measure": bar, "beat": 1}, "label": "I", **({"key": "Eb"} if bar == 1 else {})}
    for bar in range(8, 30):
        drawn.clear()
        alternative = {"type": "alternative", "start": {"measure": bar}, "end": {"measure": bar, "beat": 1}, "label": "Gsus4"}
        chords = [chord(1), chord(bar), chord(bar + next_chord_after), chord(bar + 4)]
        render(chopin, AnnotationList.model_validate({"annotations": chords + [alternative]}))
        last_bars = [layout.index.locate_segment(layout.systems[-1].measures[-1].id)[0].number for layout in drawn[:-1]]
        if bar in last_bars:
            break
    else:
        pytest.fail("no page ends with a marked bar")
    dotted = [sum(path.get("stroke-dasharray") == "1 70" for path in layout.over) for layout in drawn]
    named = [sum(string.startswith("G") for string, _ in layout.texts) for layout in drawn]
    page = last_bars.index(bar)
    assert dotted[page:page + 2] == [1, next_chord_after - 1] and sum(dotted) == next_chord_after
    assert named[page] == sum(named) == 1


def test_shipped_examples_still_validate():
    for path in [Path("examples/chopin_op9_no2_m1-8.json"), *Path("examples/engraving").glob("*.json")]:
        AnnotationList.model_validate_json(path.read_text())


def test_piano_reduction_keeps_the_marked_notes():
    from tools.robustness import CORPUS

    score = (CORPUS / "mozart/k458/movement1.mxl").read_bytes()
    annotations = AnnotationList.model_validate_json(Path("examples/engraving/mozart-k458.json").read_text())
    engraving = render(score, annotations, measures=(0, 8), piano=True)
    assert engraving.page_count == 1
    assert set(re.findall(r'class="staff" data-n="(\d+)"', engraving.svgs[0])) == {"1", "2"}


def test_a_piano_excerpt_keeps_the_key_and_the_sections_that_begin_before_it_and_refuses_nothing_outside_it():
    score = Path("tests/data/part_writing_bwv303.musicxml").read_bytes()
    given = AnnotationList.model_validate({"annotations": [
        {"type": "phrase", "label": "A", "start": {"measure": 1}, "end": {"measure": 3}},
        {"type": "region", "label": "pedal", "start": {"measure": 1}, "end": {"measure": 4}},
        {"type": "harmony", "at": {"measure": 1}, "label": "I", "key": "G"},
        {"type": "harmony", "at": {"measure": 2}, "label": "V"},
        {"type": "harmony", "at": {"measure": 4}, "label": "V"}]})
    shown = [render(score, given, measures=(2, 3), piano=piano).layouts[0].shown for piano in (False, True)]
    assert ("key", "G:") in shown[0] and shown[0] == shown[1]
    given.annotations[3].views = ["form"]
    given.annotations.append(given.annotations[4].model_copy(update={"at": given.annotations[1].end.model_copy(update={"measure": 3, "beat": 1.0})}))
    assert all(("key", "G:") in render(score, given, measures=(2, 3), view="harmony", piano=piano).layouts[0].shown for piano in (False, True))


def test_a_mark_the_piano_version_cannot_take_is_refused_under_its_own_number():
    score = Path("tests/data/part_writing_bwv303.musicxml").read_bytes()
    given = AnnotationList.model_validate({"annotations": [
        {"type": "harmony", "at": {"measure": 1}, "label": "I", "key": "G"},
        {"type": "harmony", "at": {"measure": 9}, "label": "V"}]})
    with pytest.raises(AnnotationError, match=r"annotations\[1\]"):
        render(score, given, measures=(2, 3), piano=True)


def test_alternative_with_the_wrong_number_of_chords_is_sent_back(chopin, chopin_annotations):
    alternative = {"type": "alternative", "start": {"measure": 6, "beat": 1}, "end": {"measure": 6}, "label": "c: V7 i iv"}
    annotations = AnnotationList.model_validate(
        {"annotations": chopin_annotations.model_dump(exclude_none=True)["annotations"] + [alternative]})
    with pytest.raises(AnnotationError, match="has 3 chords but those bars have 2"):
        render(chopin, annotations, measures=(1, 8))


def test_the_evaluation_leaves_out_marks_the_score_cannot_take_and_keeps_the_rest(chopin, chopin_annotations):
    marks = [{"type": "phrase", "start": {"measure": 1}, "end": {"measure": 4}, "label": "a"},
             *chopin_annotations.model_dump(exclude_none=True)["annotations"]]
    alternative = {"type": "alternative", "start": {"measure": 6, "beat": 1}, "end": {"measure": 6}, "label": "c: V7 i iv"}
    missing = {"type": "harmony", "at": {"measure": 99, "beat": 1}, "label": "V"}
    reply = "```json\n" + json.dumps({"annotations": marks + [alternative, missing]}) + "\n```\nCommentary."
    data, problems, left_out = problems_in(reply, ScoreIndex(load_toolkit(chopin).getMEI()))
    assert data["annotations"] == marks
    assert problems.splitlines() == [
        f"annotations[{len(marks) + 1}] (harmony): Measure 99 does not exist; the score has measures 0 to 37",
        f"annotations[{len(marks)}] (alternative): its label has 3 chords but those bars have 2 harmony labels; "
        "give one chord per harmony label, '-' where unchanged"]
    assert left_out == 2
    assert problems_in("No list this time.", ScoreIndex(load_toolkit(chopin).getMEI()))[0] is None


def test_a_backwards_bar_range_is_refused(chopin, chopin_annotations):
    for make in (lambda: render(chopin, chopin_annotations, measures=(37, 1)),
                 lambda: engrave(chopin, (37, 1)),
                 lambda: export_midi(chopin, (37, 1))):
        with pytest.raises(PositionError, match="run backwards"):
            make()


def test_the_spec_lists_exactly_the_fields_of_every_annotation_type():
    table = SPEC.read_text().split("## Annotation types", 1)[1].split("|---|---|---|", 1)[1].split("\n## ", 1)[0]
    listed = {name: set(re.findall(r"`(\w+)`", re.sub(r"\(.*?\)", "", fields)))
              for name, fields in re.findall(r"^\| `(\w+)` \| (.*?) \|", table, re.M)}
    shared = set(Annotation.model_fields) | {"type"}
    schema = {get_args(model.model_fields["type"].annotation)[0]: set(model.model_fields) - shared
              for model in Annotation.__subclasses__()}
    assert listed == schema


def test_a_line_on_which_only_the_part_that_lacks_a_bar_sounds_is_drawn():
    root = ET.fromstring(musicxml_text(CHOIR_WITH_A_LONG_SOLO.read_bytes()))
    solo = root.findall("part")[6]
    solo.remove(solo.find("measure[@number='85']"))
    assert render(ET.tostring(root), AnnotationList(annotations=[])).svgs


def lines_of_bars(score: Path, measures: tuple[int, int] | None) -> list[int]:
    svg = ET.fromstring(render(score.read_bytes(), AnnotationList(annotations=[]), measures=measures).svgs[0])
    lines = [line for line in svg.iter("{http://www.w3.org/2000/svg}g") if line.get("class") == "system"]
    return [sum(bar.get("class") == "measure" for bar in line) for line in lines]


def test_the_first_line_of_a_sung_passage_keeps_the_bars_the_engraver_itself_puts_on_it():
    assert lines_of_bars(Path(__file__).parent / "data" / "part_writing_bwv168.6.musicxml", (1, 8)) == [5, 6]


def test_part_names_take_no_bar_from_a_first_line_without_sung_words():
    assert lines_of_bars(Path(__file__).parent / "data" / "chopin_prelude_op28_no4_reading.musicxml", None)[:2] == [5, 4]
