import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.test_read_in_own_request import CARD_KEY, PDF, READING
from tests.test_server_process import as_client, upload
from tests.test_wire_contract import MARKS, PROFILES, shape

SAMPLE_PDF = "https://sheetmusicanalysis.com/samples/chopin-prelude-op28-no4.pdf"
SEEDED = "SMOKE1N"
ROUTES = ("chatgpt-agent", "chatgpt-ordinary", "claude")


def seed(data_dir: Path) -> None:
    scores = data_dir / "scores"
    scores.mkdir(parents=True, exist_ok=True)
    (scores / SEEDED).write_bytes(READING)
    (scores / f"{SEEDED}.reading").write_text(json.dumps({"pages": 1}))
    (data_dir / CARD_KEY).write_text(json.dumps({
        "score_id": SEEDED, "pages": 1, "of_pages": 1, "scan": False, "measures": "1 to 25", "bars": 25,
        "notice": "", "image_url": "", "pdf_url": "", "page_images": []}))


def rpc(address, caller, method, params):
    agent, meta = caller
    answer = json.loads(as_client(address, agent, method, {**params, "_meta": meta}))
    return answer.get("result", answer)


def tool(address, caller, name, **arguments):
    return rpc(address, caller, "tools/call", {"name": name, "arguments": arguments})


def show(step, result, width):
    print(f"\n--- {step}")
    if "content" not in result:
        print(json.dumps(result, ensure_ascii=False)[:width])
        return
    print(json.dumps(shape(result), ensure_ascii=False))
    for part in result["content"]:
        text = part["text"] if part["type"] == "text" else f"[{part['type']}]"
        print(text if len(text) <= width else text[:width] + f" … ({len(text)} characters)")
    if result.get("structuredContent"):
        brief = {key: value for key, value in result["structuredContent"].items() if key != "page_images"}
        print("structuredContent:", json.dumps(brief, ensure_ascii=False)[:width])


def score_id_of(result):
    structured = result.get("structuredContent") or {}
    if structured.get("score_id"):
        return structured["score_id"]
    texts = " ".join(part.get("text", "") for part in result.get("content", []))
    found = re.search(r"score_id:? ([A-Z0-9]{4,})", texts)
    return found.group(1) if found else None


def read(address, route, caller, pdf_url, width, polls):
    if route == "claude":
        chosen = tool(address, caller, "choose_score")
        show("choose_score", chosen, width)
        pdf_id = chosen["structuredContent"]["upload_id"]
        status, _, answer = upload(address, PDF, pdf_id, origin="https://smoke.claudemcpcontent.com")
        print(f"\n--- upload {pdf_id}: {status} {json.dumps(answer)[:width]}")
        name, arguments = "read_fetched_pdf", {"pdf_id": pdf_id}
    else:
        name, arguments = "read_pdf", {"pdf_file": {"download_url": pdf_url, "file_id": "file-smoke"}}
    for turn in range(1, polls + 1):
        result = tool(address, caller, name, **arguments)
        show(f"{name} ({turn})", result, width)
        if result.get("isError") or (score_id := score_id_of(result)):
            return result, score_id_of(result)
    return result, None


def smoke(address, route, pdf_url, width, polls):
    caller = PROFILES[route]
    print(f"\n========== {route}")
    started = rpc(address, caller, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                  "clientInfo": {"name": f"host-smoke {route}", "version": "1"}})
    print("\n--- initialize")
    print(started.get("instructions"))
    tools = rpc(address, caller, "tools/list", {})["tools"]
    print("\n--- tools/list")
    for listed in tools:
        print(f"{listed['name']}: {listed.get('description', '')[:width]}")
    _, score_id = read(address, route, caller, pdf_url, width, polls)
    if not score_id:
        print(f"\n{route}: no score_id after {polls} read calls; stopped before draft_analysis")
        return False
    show("draft_analysis", tool(address, caller, "draft_analysis", score_id=score_id, measure_range="1-4"), width)
    drawn = tool(address, caller, "render_analysis", score_id=score_id, annotations={"annotations": MARKS},
                 measure_range="1-4")
    show("render_analysis", drawn, width)
    return not drawn.get("isError")


def main():
    parser = argparse.ArgumentParser(
        description="Run ChatGPT's ordinary and agent call sequences and Claude's against a running server "
                    "(initialize, tools/list, the PDF read, draft_analysis, render_analysis) and print each answer.")
    parser.add_argument("address", help="the server, e.g. http://127.0.0.1:8080")
    parser.add_argument("--token", help="identity token for a server behind sign-in (staging)")
    parser.add_argument("--seed", type=Path, metavar="DATA_DIR",
                        help="local server only: store a finished quick reading of the sample PDF in its DATA_DIR, "
                             "so the read answers at once")
    parser.add_argument("--route", action="append", choices=ROUTES, help="one caller only (repeatable); all by default")
    parser.add_argument("--pdf-url", default=SAMPLE_PDF, help="PDF ChatGPT's calls attach (must be the sample when seeded)")
    parser.add_argument("--width", type=int, default=1500, help="characters printed of each text")
    parser.add_argument("--polls", type=int, default=6, help="read calls before giving up on a score_id")
    args = parser.parse_args()
    if args.token:
        opener = urllib.request.build_opener()
        opener.addheaders = [("Authorization", f"Bearer {args.token}")]
        urllib.request.install_opener(opener)
    if args.seed:
        seed(args.seed)
    results = {route: smoke(args.address.rstrip("/"), route, args.pdf_url, args.width, args.polls)
               for route in args.route or ROUTES}
    print("\n========== summary")
    for route, drawn in results.items():
        print(f"{route}: {'drawn' if drawn else 'NOT drawn'}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
