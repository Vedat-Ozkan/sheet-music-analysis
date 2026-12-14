import json
from pathlib import Path

import anyio
import pytest
from mcp.client.client import Client

from server import app
from tests.test_chatgpt_flow import logged
from tests.test_output_checks import user_call

DATA = Path(__file__).parent / "data"
MOZART = DATA / "mozart-k545-1-simulated-scan-reading.musicxml"
MELODY = DATA / "lyrics" / "twinkle-melody-with-words.musicxml"
MOZART_ANALYSIS = json.loads((DATA / "analyses" / "mozart-k545-1-sonnet.json").read_text())["annotations"]
GAPS = "Bars without a chord mark"


@pytest.fixture
def stored(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))

    def put(name: str, score: bytes) -> str:
        app.store.put(f"scores/{name}", score)
        return name

    return put


def drawn(score_id: str, annotations: list[dict], **arguments) -> str:
    async def go():
        async with Client(app.mcp) as client:
            return await client.call_tool("render_analysis", {"score_id": score_id, "annotations": {"annotations": annotations},
                                                              **arguments})

    return " ".join(part.text for part in anyio.run(go).content if part.type == "text")


def in_bars(marks: list[dict], bars) -> list[dict]:
    kept = [{key: value for key, value in mark.items() if key != "function"} for mark in marks
            if mark["type"] == "harmony" and mark["at"]["measure"] in bars]
    kept[0] = {**kept[0], "key": "C"}
    return kept


def test_a_full_analysis_draws_without_a_gap_note(stored, capsys):
    text = drawn(stored("MOZART", MOZART.read_bytes()), MOZART_ANALYSIS, measure_range="1-12")
    assert GAPS not in text
    assert logged(capsys, "render_analysis")[-1]["chords_missing"] is None


def test_an_analysis_that_stops_early_names_the_bare_bars(stored, capsys):
    text = drawn(stored("MOZART", MOZART.read_bytes()), in_bars(MOZART_ANALYSIS, range(1, 5)), measure_range="1-20")
    assert "Bars without a chord mark: 5-20 (4 of the 18 drawn bars that have a chord to name have one)." in text
    assert logged(capsys, "render_analysis")[-1]["chords_missing"] == 14


def test_a_voice_leading_view_carries_no_chords_by_design(stored):
    text = drawn(stored("MOZART", MOZART.read_bytes()), in_bars(MOZART_ANALYSIS, range(1, 5)), measure_range="1-20",
                 view="voice_leading")
    assert GAPS not in text


def test_a_chord_held_through_every_other_bar_is_enough(stored):
    text = drawn(stored("MOZART", MOZART.read_bytes()), in_bars(MOZART_ANALYSIS, range(1, 9, 2)), measure_range="1-8")
    assert GAPS not in text


def test_a_real_thin_drawing_leaves_out_bars_held_over_or_single_line(stored):
    score, marks, _ = user_call("2026-11-19-152824")
    text = drawn(stored("THIN", score), marks)
    assert "(10 of the 50 drawn bars that have a chord to name have one)" in text


def test_under_half_with_only_short_gaps_is_enough(stored):
    text = drawn(stored("MOZART", MOZART.read_bytes()), in_bars(MOZART_ANALYSIS, (1, 4, 7)), measure_range="1-8")
    assert GAPS not in text


def test_a_melody_alone_has_no_chord_to_name(stored):
    text = drawn(stored("MELODY", MELODY.read_bytes()), [{"type": "harmony", "at": {"measure": 1}, "label": "I", "key": "C"}])
    assert GAPS not in text


def test_a_region_bracket_covers_the_bars_it_spans(stored):
    pedal = {"type": "region", "start": {"measure": 5}, "end": {"measure": 20}, "label": "pedal on G"}
    text = drawn(stored("MOZART", MOZART.read_bytes()), [*in_bars(MOZART_ANALYSIS, range(1, 5)), pedal], measure_range="1-20")
    assert GAPS not in text


def test_a_function_bracket_covers_the_bars_it_is_drawn_under(stored):
    marks = in_bars(MOZART_ANALYSIS, range(1, 5))
    marks[-1] = {**marks[-1], "function": "D"}
    text = drawn(stored("MOZART", MOZART.read_bytes()), marks, measure_range="1-20")
    assert GAPS in text and "Bars without a chord mark: 5-20" not in text
