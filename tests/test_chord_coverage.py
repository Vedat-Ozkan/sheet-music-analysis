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
    kept = [mark for mark in marks if mark["type"] == "harmony" and mark["at"]["measure"] in bars]
    kept[0] = {**kept[0], "key": "C"}
    return kept


def test_a_full_analysis_draws_without_a_gap_note(stored, capsys):
    text = drawn(stored("MOZART", MOZART.read_bytes()), MOZART_ANALYSIS, measure_range="1-12")
    assert GAPS not in text
    assert logged(capsys, "render_analysis")[-1]["chords_missing"] is None


def test_an_analysis_that_stops_early_names_the_bare_bars(stored, capsys):
    text = drawn(stored("MOZART", MOZART.read_bytes()), in_bars(MOZART_ANALYSIS, range(1, 5)), measure_range="1-20")
    assert "Bars without a chord mark: 5-20 (4 of the 20 drawn bars that strike new notes have one)." in text
    assert logged(capsys, "render_analysis")[-1]["chords_missing"] == 16


def test_a_voice_leading_view_carries_no_chords_by_design(stored):
    text = drawn(stored("MOZART", MOZART.read_bytes()), in_bars(MOZART_ANALYSIS, range(1, 5)), measure_range="1-20",
                 view="voice_leading")
    assert GAPS not in text


def test_a_chord_held_through_every_other_bar_is_enough(stored):
    text = drawn(stored("MOZART", MOZART.read_bytes()), in_bars(MOZART_ANALYSIS, range(1, 13, 2)), measure_range="1-12")
    assert GAPS not in text


def test_a_real_thin_drawing_counts_only_bars_that_strike_new_notes(stored):
    score, marks, _ = user_call("2026-11-19-152824")
    text = drawn(stored("THIN", score), marks)
    assert "(10 of the 54 drawn bars that strike new notes have one)" in text
