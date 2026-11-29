import json
from pathlib import Path

import pytest

from engine import chords, from_notes
from engine.render import load_toolkit
from engine.score import ScoreIndex
from tests.test_chord_symbols import LEAD_SHEET
from tests.test_server_process import AGENT_TURN, CLAUDE_CALL, ORDINARY_TURN, UNKNOWN_CHATGPT, as_client, running_server

DATA = Path(__file__).parent / "data"
SCORES = {
    "K545": DATA / "mozart-k545-1-simulated-scan-reading.musicxml",
    "NOCTURNE": DATA / "chopin_nocturne_op9_no2.mxl",
    "HAYDN": DATA / "piano/haydn-104.mxl",
    "BALLADE": DATA / "chopin_ballade_op23_pdmx.mxl",
    "BRAHMS": DATA / "triplet_brahms_fruhlingstrost.musicxml",
}
BB_MINOR_THEN_DB_OVER_A_BASS_STEPPING_TO_GB = from_notes.score_from_pages([
    "N1 page=1 div=2 ts=4/4 ks=5f\nm1 len=8\n1.1: clef=G 2 r 1 r Ab4 Db5 C5 Bb4 Ab4\n1.2: 2 Db4 Db4 gC4 1 Db4 C4 gAb3 Bb3 Ab3\n"
    "2.1: clef=F 2 F3 F3 Db3+Ab3 Gb2+Db3\n2.2: 4 Bb2 r"])
ONE_PRINTED_SYMBOL = SCORES["K545"].read_text().replace(
    "<note", "<harmony><root><root-step>C</root-step></root><kind>major</kind></harmony><note", 1)
A_MINOR_BAR_WITH_ITS_THIRD_LOW = from_notes.score_from_pages([
    "N1 page=1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: clef=G 3 E4 1 C4 2 C4 r 3 B3 1 A3 2 A3 r\n2.1: clef=F 4 B2 r A2 r\n"
    "3.1: clef=F 3 A1 1 A1 2 A1 E1 3 A1 1 A1 2 A1 E1"])


def drafted(url, code, turn=ORDINARY_TURN, bars="all"):
    agent, meta = turn
    call = {"name": "draft_analysis", "arguments": {"score_id": code, "measure_range": bars}, "_meta": meta}
    return json.loads(as_client(url, agent, "tools/call", call))["result"]["content"][0]["text"]


def section(text):
    assert chords.CHORD_NAMES in text
    return text.split(chords.CHORD_NAMES, 1)[1].split("\n\nNOTES (", 1)[0].splitlines()


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    store = tmp_path_factory.mktemp("chord-names")
    (store / "scores").mkdir()
    for code, path in SCORES.items():
        (store / "scores" / code).write_bytes(path.read_bytes())
    (store / "scores" / "LEADSHEET").write_bytes(LEAD_SHEET)
    (store / "scores" / "ONESYMBOL").write_text(ONE_PRINTED_SYMBOL)
    (store / "scores" / "AMINOR").write_bytes(A_MINOR_BAR_WITH_ITS_THIRD_LOW)
    (store / "scores" / "BASSSTEP").write_bytes(BB_MINOR_THEN_DB_OVER_A_BASS_STEPPING_TO_GB)
    with running_server(store) as (url, _):
        yield url


@pytest.fixture(scope="module")
def names(server):
    return {code: section(drafted(server, code)) for code in SCORES}


def test_only_chatgpts_ordinary_route_gets_the_chord_names_before_the_notes_table(server):
    ordinary = drafted(server, "K545", bars="1-8")
    assert ordinary.index(chords.CHORD_NAMES) < ordinary.index("\n\nNOTES (")
    assert [line.split(":")[0] for line in section(ordinary)] == [f"m{bar}" for bar in range(1, 9)]
    for turn in (AGENT_TURN, UNKNOWN_CHATGPT, CLAUDE_CALL):
        assert "CHORD NAMES" not in drafted(server, "K545", turn, "1-8")


def test_a_score_that_prints_its_own_chord_symbols_gets_no_chord_names(server):
    text = drafted(server, "LEADSHEET")
    assert "CHORD NAMES" not in text and "| chord symbol G7@1" in text


def test_a_few_printed_symbols_leave_the_chord_names_in(server):
    text = drafted(server, "ONESYMBOL", bars="1-2")
    assert "| chord symbol C@" in text and section(text)[0] == "m1: C"


def test_the_lowest_note_of_each_beat_counts_for_the_whole_beat(names):
    assert "m2: G/D  C@3" in names["K545"]


def test_the_top_note_counts_less_than_the_notes_under_it(names):
    assert "m12: Cm  F@2  —@3" in names["NOCTURNE"]


def test_notes_reached_and_left_by_step_count_little(names):
    assert "m28: Bbsus4  Bb@2  Eb@3" in names["NOCTURNE"]


def test_a_note_doubled_in_octaves_counts_once(names):
    assert "m61: E  A/C#@2" in names["HAYDN"]


def test_a_missing_fifth_costs_little_and_a_close_rival_leaves_no_name(names):
    assert "m19: —  Bm/D@3" in names["K545"]


def test_each_beat_of_a_stretch_must_fit_its_chord(names):
    assert "m15: —  D/A@2" in names["K545"]


def test_a_melody_alone_gets_no_name_and_a_broken_chord_in_one_line_does(names):
    assert "m9: —" in names["K545"]
    assert "m25: D" in names["K545"] and "m29: Gm  D@4" in names["K545"]


def test_a_chord_must_explain_most_of_what_sounds(names):
    assert "m32: —" in names["NOCTURNE"]


def test_a_chord_whose_third_is_not_heard_gets_no_name(names):
    assert "m4: —" in names["BALLADE"]


def test_a_sus_chord_needs_its_note_against_the_root_and_the_root_in_the_bass(names):
    assert "m15: —  D/A@2" in names["K545"]
    assert "m131: —" in names["HAYDN"]


def test_a_seventh_heard_only_off_the_beat_or_before_the_third_leaves_the_plain_triad(names):
    assert "m1: Eb" in names["NOCTURNE"]
    assert "m81: D" in names["HAYDN"]


def test_a_sus_chord_is_not_named_where_its_third_sounds(server):
    assert section(drafted(server, "AMINOR")) == ["m1: —"]


def test_a_sus_chord_needs_its_root_in_the_bass_on_every_beat(server):
    assert section(drafted(server, "BASSSTEP")) == ["m1: Bbm  —@3"]


def test_one_chord_keeps_one_name_in_a_bar_while_the_bass_walks(names):
    assert "m119: F#7/E" in names["BALLADE"]
    assert "m4: C#m/G#  E7/G#@2" in names["BRAHMS"]


def test_an_unnamed_stretch_takes_the_chord_before_only_when_all_its_notes_belong(names):
    assert "m174: Bb7/D  Bb7@2" in names["BALLADE"]
    assert "m118: —" in names["HAYDN"]


@pytest.mark.parametrize("piece", ["K545", "NOCTURNE", "BALLADE"])
def test_a_range_of_bars_reads_as_it_does_in_the_whole_score(piece):
    index = ScoreIndex(load_toolkit(SCORES[piece].read_bytes()).getMEI())
    whole = set(chords.as_text(index).splitlines())
    for first in range(2, min(len(index.measures) - 3, 90), 5):
        assert set(chords.as_text(index, first, first + 2).splitlines()) <= whole


def test_a_scale_in_octaves_is_one_line_not_a_broken_chord():
    index = ScoreIndex(load_toolkit((DATA / "piano/mozart-41.mxl").read_bytes()).getMEI())
    assert chords.as_text(index, 1, 1).splitlines()[-1] == "m1: —"
