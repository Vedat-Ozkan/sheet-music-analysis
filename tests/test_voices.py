import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from engine import correct
from engine.annotate import ANNOTATED_OPTIONS
from engine.render import load_toolkit, score_index
from engine.score import MEI, XML_ID

DATA = Path(__file__).parent / "data"
sys.path.insert(0, str(DATA.parents[1] / "tools"))

from page_gate import page_checks  # noqa: E402

MIDDLE_LINE = 900
BACK = "<backup><duration>4</duration></backup>"


def note(pitch, length, voice, stem=""):
    sounding = f"<pitch><step>{pitch[0]}</step><octave>{pitch[1]}</octave></pitch>" if pitch else "<rest/>"
    kind = {1: "quarter", 2: "half", 4: "whole"}[length]
    return f"<note>{sounding}<duration>{length}</duration><voice>{voice}</voice><type>{kind}</type>{stem and f'<stem>{stem}</stem>'}</note>"


def line(voice, *entries, stem=""):
    return "".join(note(pitch, length, voice, stem if pitch else "") for pitch, length in entries)


def piece(*bars):
    opening = ("<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
               "<clef><sign>G</sign><line>2</line></clef></attributes>")
    measures = "".join(f'<measure number="{n}">{opening if n == 1 else ""}{BACK.join(voices)}</measure>' for n, voices in enumerate(bars, 1))
    return (f'<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>'
            f'<part id="P1">{measures}</part></score-partwise>').encode()


HIGH = (("", 1), ("C5", 1), ("D5", 1), ("E5", 1))
LOW = (("E4", 1), ("", 1), ("F4", 2))


def voices_on_the_page(score):
    toolkit = load_toolkit(score)
    svg = toolkit.renderToSVG(1)
    bars = []
    for measure in ET.fromstring(toolkit.getMEI()).iter(f"{MEI}measure"):
        bars.append({})
        for layer in measure.iter(f"{MEI}layer"):
            ids = {kind: [item.get(XML_ID) for item in layer.iter(f"{MEI}{kind}")] for kind in ("note", "rest")}
            stems = {_stem(svg, id) for id in ids["note"]}
            bars[-1][int(layer.get("label") or layer.get("n"))] = stems, [_height(svg, id) for id in ids["rest"]]
    return bars


def _element(svg, id):
    return svg[svg.index(f'id="{id}"'):]


def _height(svg, id):
    return float(re.search(r"translate\([-\d.]+, ([-\d.]+)\)", _element(svg, id)).group(1))


def _stem(svg, id):
    start, end = map(float, re.search(r'class="stem">\s*<path d="M[-\d.]+ ([-\d.]+) L[-\d.]+ ([-\d.]+)"', _element(svg, id)).groups())
    return "up" if min(start, end) < _height(svg, id) - 100 else "down"


@pytest.mark.parametrize("high,low", [(1, 2), (2, 1), (6, 5), (2, 2001), (2001, 2)])
@pytest.mark.parametrize("low_first", [False, True])
def test_the_higher_voice_is_drawn_as_the_upper_one_whatever_its_number(high, low, low_first):
    voices = [line(high, *HIGH), line(low, *LOW)]
    bar, = voices_on_the_page(piece(voices[::-1] if low_first else voices))
    (high_stems, high_rests), (low_stems, low_rests) = bar[high], bar[low]
    assert (high_stems, low_stems) == ({"up"}, {"down"})
    assert max(high_rests) < min(low_rests)


def test_voices_that_cross_inside_a_bar_keep_their_sides():
    crossing = [line(1, ("C5", 1), ("C4", 1), ("C4", 2)), line(2, ("G4", 4))]
    usual = [line(1, *HIGH), line(2, *LOW)]
    assert [bar[1][0] for bar in voices_on_the_page(piece(usual, crossing, usual))] == [{"up"}] * 3


def test_voices_that_cross_for_a_whole_bar_keep_the_sides_of_their_stems():
    crossing = [line(1, ("C4", 2), ("D4", 2), stem="up"), line(2, ("G4", 2), ("A4", 2), stem="down")]
    usual = [line(1, *HIGH, stem="up"), line(2, *LOW, stem="down")]
    bars = voices_on_the_page(piece(usual, crossing, usual))
    assert [(bar[1][0], bar[2][0]) for bar in bars] == [({"up"}, {"down"})] * 3


def test_numbers_that_start_again_in_every_bar_do_not_turn_the_voices_over():
    bars = voices_on_the_page(piece([line(1, *HIGH), line(2, *LOW)], [line(1, *HIGH), line(2, *LOW)], [line(2, *HIGH), line(1, *LOW)]))
    assert [(bar[1][0], bar[2][0]) for bar in bars] == [({"up"}, {"down"})] * 2 + [({"down"}, {"up"})]


def test_stem_directions_in_the_file_decide_before_the_height():
    bar, = voices_on_the_page(piece([line(1, ("", 1), ("E4", 1), ("E4", 2), stem="up"), line(2, ("G4", 2), ("", 2), stem="down")]))
    assert bar[1][0] == {"up"} and bar[2][0] == {"down"}
    assert bar[1][1][0] < bar[2][1][0]


def test_a_low_voice_with_stems_up_far_below_the_first_voice_has_its_rest_below():
    bar, = voices_on_the_page(piece([line(1, ("D5", 2), ("C5", 2), stem="down"), line(2, ("", 1), ("F3", 1), ("F3", 2), stem="up")]))
    assert bar[1][0] == {"down"} and bar[2][0] == {"up"}
    assert bar[2][1][0] > MIDDLE_LINE


@pytest.mark.parametrize("printed,hidden", [(1, 2), (2, 1)])
def test_notes_the_file_hides_are_no_voice_of_the_staff(printed, hidden):
    trill = line(printed, ("B4", 4)).replace("</note>", "<notations><ornaments><trill-mark/></ornaments></notations></note>")
    played = line(hidden, ("C5", 2), ("B4", 2)).replace("<note>", '<note print-object="no">')
    svg = load_toolkit(piece([trill, played])).renderToSVG(1)
    assert float(re.search(r'class="trill">.*?translate\([-\d.]+, ([-\d.]+)\)', svg, re.S).group(1)) < _height(svg, re.search(r'<g id="([^"]+)" class="note"', svg).group(1))


def test_a_middle_voice_is_upper_while_the_top_voice_is_away():
    middle, low = (("", 2), ("G4", 2)), (("C4", 4),)
    all_three = [line(1, ("C6", 4)), line(2, *low), line(3, *middle)]
    _, two = voices_on_the_page(piece(all_three, [line(2, ("C4", 2), ("", 2)), line(3, *middle)]))
    assert (two[3][0], two[2][0]) == ({"up"}, {"down"})


@pytest.mark.parametrize("top,middle,low", [(1, 2, 3), (1, 3, 2), (3, 2, 1), (2, 1, 2001)])
def test_the_lowest_of_three_voices_has_its_stems_down(top, middle, low):
    bar, = voices_on_the_page(piece([line(top, ("G5", 4)), line(middle, ("", 1), ("B4", 1), ("B4", 2)), line(low, ("E4", 2), ("F4", 2))]))
    assert bar[low][0] == {"down"}
    assert bar[top][0] <= {"up"}


def test_voices_of_two_staves_have_no_number_in_common():
    score = (DATA / "chopin_ballade_op23_pdmx.mxl").read_bytes()
    for measure in ET.fromstring(load_toolkit(score).getMEI()).iter(f"{MEI}measure"):
        numbers = [layer.get("n") for layer in measure.iter(f"{MEI}layer")]
        assert len(set(numbers)) == len(numbers)


def test_the_chat_still_names_and_corrects_voices_by_the_numbers_in_the_file():
    score = piece([line(5, *LOW), line(6, *HIGH)], [line(5, *LOW), line(6, *HIGH)])
    handed_out = correct.bars_from_musicxml(score, 1)
    assert re.findall(r"^(\d\.\d+):", handed_out, flags=re.M) == ["1.5", "1.6"]
    corrected = correct.replace_bars(score, handed_out.replace("C5", "B4"))
    first, second = score_index(corrected).measures
    assert [(event.layer, event.pitch) for event in first.events if event.pitch and event.layer == 6] == [(6, "B4"), (6, "D5"), (6, "E5")]
    assert {event.layer for event in second.events} == {5, 6}
    for bar in voices_on_the_page(corrected):
        assert bar[6][0] == {"up"} and bar[5][0] == {"down"}


def test_words_do_not_run_into_the_next_bar_where_another_voice_stands_above_the_singer():
    song = (DATA / "lyrics/schubert-die-liebe-farbe-opening-openscore.musicxml").read_bytes()
    on_one_line = load_toolkit(song, {**ANNOTATED_OPTIONS, "breaks": "none"}).renderToSVG(1)
    assert "Wohl" in on_one_line
    assert page_checks([ET.fromstring(on_one_line)])["words on words"] == []
