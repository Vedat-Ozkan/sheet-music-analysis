import json
import os
import re
from pathlib import Path

import pytest

from server import app
from tests.test_read_in_own_request import ATTACHED, PDF, READING
from tests.test_server_process import AGENT_TURN, CLAUDE_CALL, ORDINARY_TURN, as_client, called
from tests.test_structured_results import served  # noqa: F401

ROOT = Path(__file__).parent.parent
GOLDEN = Path(__file__).parent / "golden" / "wire"
SKILL = ROOT / "dist" / "sheet-music-analysis" / "skills" / "sheet-music-analysis" / "SKILL.md"
PROFILES = {"chatgpt-ordinary": ORDINARY_TURN, "chatgpt-agent": AGENT_TURN, "claude": CLAUDE_CALL,
            "claude-code": ("claude-code/2.1.0 (cli)", {})}
ORDER_WORDS = re.compile(r"\b(must|never|only|tell the user|call \w+|in these words)\b", re.I)
MARKS = [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"}]


def order_words(text):
    return sorted({found.lower() for found in ORDER_WORDS.findall(text or "")})


def rpc(address, caller, method, params):
    agent, meta = caller
    return json.loads(as_client(address, agent, method, {**params, "_meta": meta}))["result"]


def shape(result):
    texts = [part["text"] for part in result["content"] if part["type"] == "text"]
    return {"content": [part["type"] for part in result["content"]],
            "structuredContent": sorted(result.get("structuredContent") or []),
            "_meta": sorted(result.get("_meta") or []),
            "isError": result.get("isError", False),
            "order_words": order_words("\n".join(texts))}


def first_read(address, profile, caller):
    if profile.startswith("claude"):
        app.store.put("scores/AAA.pdf", PDF)
        return called(address, caller, "read_fetched_pdf", pdf_id="AAA")
    return called(address, caller, "read_pdf", **ATTACHED)


def wire(address, profile, caller):
    started = rpc(address, caller, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                    "clientInfo": {"name": profile, "version": "1"}})
    tools = rpc(address, caller, "tools/list", {})["tools"]
    resources = rpc(address, caller, "resources/list", {})["resources"]
    app.store.put("scores/READ18", READING)
    app.store.put("scores/DOUBT18", READING)
    app.store.put(app.shaded_key("DOUBT18"), b"[18]")
    calls = {
        "choose_score": called(address, caller, "choose_score"),
        "read": first_read(address, profile, caller),
        "draft_analysis": called(address, caller, "draft_analysis", score_id="READ18"),
        "render_analysis": called(address, caller, "render_analysis", score_id="READ18",
                                  annotations={"annotations": MARKS}, measure_range="1-4"),
        "render_analysis without marks": called(address, caller, "render_analysis", score_id="READ18", annotations={"annotations": []}),
        "render_analysis, a clean copy": called(address, caller, "render_analysis", score_id="READ18",
                                                annotations={"annotations": []}, view="clean", measure_range="1-4"),
        "render_analysis, a clean copy with a doubtful bar": called(address, caller, "render_analysis", score_id="DOUBT18",
                                                                    annotations={"annotations": []}, view="clean"),
        "play": called(address, caller, "play", score_id="READ18", measure_range="1-4"),
    }
    return {
        "initialize": {key: started[key] for key in ("protocolVersion", "capabilities", "instructions")},
        "instructions_order_words": order_words(started.get("instructions")),
        "tools": tools,
        "tools_order_words": {tool["name"]: words for tool in tools if (words := order_words(tool.get("description")))},
        "resources": [{key: resource.get(key) for key in ("uri", "name", "mimeType", "_meta")} for resource in resources],
        "calls": {name: shape(result) for name, result in calls.items()},
    }


@pytest.mark.parametrize("profile", PROFILES)
def test_what_each_caller_is_sent_matches_its_golden_record(served, monkeypatch, profile):  # noqa: F811
    address, _, _ = served
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", {"chatgpt", "claude"})
    sent = wire(address, profile, PROFILES[profile])
    if profile.startswith("chatgpt"):
        assert not [name for name, call in sent["calls"].items() if "message" in call["structuredContent"]]
    golden = GOLDEN / f"{profile}.json"
    if os.environ.get("WIRE_GOLDEN") == "write":
        golden.parent.mkdir(parents=True, exist_ok=True)
        golden.write_text(json.dumps(sent, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    assert sent == json.loads(golden.read_text()), (
        f"what {profile} is sent changed; if meant, rewrite with WIRE_GOLDEN=write and plan a staging round")


def test_every_tool_the_published_skill_names_is_offered_to_claude(served, monkeypatch):  # noqa: F811
    address, _, _ = served
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", {"chatgpt", "claude"})
    tools = rpc(address, CLAUDE_CALL, "tools/list", {})["tools"]
    offered = {tool["name"] for tool in tools}
    schemas = json.dumps([tool["inputSchema"] for tool in tools])
    named = set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", SKILL.read_text()))
    unknown = {name for name in named - offered if f'"{name}"' not in schemas}
    assert named & offered and not unknown, unknown
