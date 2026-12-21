import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.client.client import Client

from server import app

CHOPIN = Path(__file__).parent / "data/chopin_nocturne_op9_no2.mxl"


@pytest.fixture
def chopin(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "pseudonym_key", None)
    monkeypatch.setattr(app, "publish", lambda data, *kind: "https://example.com/file")
    app.store.put("scores/ABC", CHOPIN.read_bytes())


ONE_CHORD = {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "I", "key": "C"}]}


def renders(chats: list[str], annotations: dict = ONE_CHORD, **arguments) -> list[bool]:
    async def call():
        async with Client(app.mcp) as client:
            results = [await client.call_tool("render_analysis", {"score_id": "ABC", "measure_range": "1-1", "annotations": annotations, **arguments},
                                              meta={"openai/session": chat}) for chat in chats]
        return [bool(result.meta and result.meta.get("ask_for_rating")) for result in results]

    return asyncio.run(call())


def test_a_chat_is_asked_for_a_rating_once_at_its_third_analysis(chopin):
    assert renders(["chat-1", "chat-1", "chat-2", "chat-1", "chat-1"]) == [False, False, False, True, False]


def test_a_clean_copy_is_not_counted_as_an_analysis_and_not_rated(chopin):
    assert renders(["chat-1", "chat-1", "chat-1"], annotations={"annotations": []}, view="clean") == [False] * 3
    assert renders(["chat-1", "chat-1", "chat-1"]) == [False, False, True]


def test_a_rating_is_logged_and_the_tool_is_only_for_the_card(capsys):
    async def call():
        async with Client(app.mcp) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            await client.call_tool("rate_analysis", {"helpful": False})
        return tools["rate_analysis"]

    tool = asyncio.run(call())
    assert tool.meta["ui"]["visibility"] == ["app"]
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    assert any(line.get("event") == "rate_analysis" and line.get("helpful") is False for line in lines)


def test_renders_at_the_same_moment_in_one_chat_are_all_counted(tmp_path, monkeypatch):
    class SlowStore(app.LocalStore):
        def get_versioned(self, key):
            found = super().get_versioned(key)
            time.sleep(0.1)
            return found

        def get(self, key):
            found = super().get(key)
            time.sleep(0.1)
            return found

    monkeypatch.setattr(app, "store", SlowStore(tmp_path))
    monkeypatch.setattr(app, "pseudonym_key", None)
    context = SimpleNamespace(request_context=SimpleNamespace(meta={"openai/session": "chat-1"}))

    async def together():
        return await asyncio.gather(*(app.rating_is_due(context) for _ in range(4)))

    assert sum(asyncio.run(together())) == 1
