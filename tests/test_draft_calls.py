import json
from pathlib import Path

import anyio
import pytest
from mcp.client.client import Client

from server import app

DATA = Path(__file__).parent / "data"
LARGE = DATA / "piano/mozart-41.mxl"


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "pseudonym_key", None)
    return app.store


def draft(capsys, score_id, **arguments):
    async def go():
        async with Client(app.mcp) as client:
            return await client.call_tool("draft_analysis", {"score_id": score_id, **arguments})

    result = anyio.run(go)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    line = next(line for line in reversed(lines) if line.get("tool") == "draft_analysis" and "timings_ms" in line)
    assert not result.is_error
    return result.content[0].text, line


def test_a_long_score_is_drafted_without_comparing_every_note_with_every_moment(server, capsys):
    server.put("scores/LONG", LARGE.read_bytes())
    _, line = draft(capsys, "LONG")
    assert line["timings_ms"]["build"] < 6000
