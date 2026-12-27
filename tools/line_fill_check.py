"""Count, on the printed pages of every public score, how full each line is and what lands on what because of it.

    python tools/line_fill_check.py [FILE_OR_FOLDER ...] [--tree CODE] [--workers N] [--timeout SECONDS] [--out FILE.jsonl]

Without FILE: tests/data, never tests/data/users. --tree draws with the code of another checkout, to compare two versions.
Each score is drawn as a clean copy. Counted for each: pages, lines, how many page widths each line needs at its natural width,
its clef and key included,
accidentals and clefs lying on a note head of their staff, lines of one bar, bars on the last page, staves drawn on a line that hold only rests
there, and processor time.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
S = "{http://www.w3.org/2000/svg}"
SUFFIXES = (".musicxml", ".mxl", ".xml")
TOUCHING = 0.15
HEAD_WIDTH, HALF_HEAD = 295, 125
HEAD = re.compile(r"translate\(([-\d.]+), ?([-\d.]+)\) scale\(([\d.]+)")


def corpus(places: list[Path]) -> list[Path]:
    found = {path for place in places for path in ([place] if place.is_file() else place.rglob("*")) if path.suffix in SUFFIXES}
    return sorted(path for path in found if "users" not in path.parts)


def boxes(group: ET.Element, kind: str) -> list[tuple[float, float, float, float]]:
    found = []
    for box in group.iter(f"{S}g"):
        if box.get("class", "").split() == [kind, "bounding-box"]:
            for rect in box.iter(f"{S}rect"):
                x, y, width, height = (float(rect.get(side)) for side in ("x", "y", "width", "height"))
                found.append((x, y, x + width, y + height))
    return found


def heads(group: ET.Element) -> list[tuple[float, float, float, float]]:
    drawn = [head.find(f"{S}use") for head in group.iter(f"{S}g") if head.get("class") == "notehead"]
    places = [tuple(map(float, HEAD.search(glyph.get("transform")).groups())) for glyph in drawn if glyph is not None]
    return [(x, y - HALF_HEAD * scale, x + HEAD_WIDTH * scale, y + HALF_HEAD * scale) for x, y, scale in places]


def touch(a, b) -> bool:
    across, down = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    smaller = min((box[2] - box[0]) * (box[3] - box[1]) for box in (a, b))
    return across > 0 and down > 0 and across * down > TOUCHING * smaller


def measure(path: Path) -> dict:
    from engine import annotate, output_checks
    from engine.annotations import AnnotationList

    pages, widths, openings, layout_of, choose, breaks = [], {}, [0.0], annotate.PageLayout, annotate._bars_by_system, annotate._breaks

    class KeptPage(layout_of):
        def __init__(self, svg, index):
            self.svg = svg
            super().__init__(svg, index)

    def keep(layouts, output, analysed):
        if output == "PDF":
            pages[:] = [layout.svg for layout in layouts]

    def watch(svg):
        systems = choose(svg)
        if len(systems) == 1:
            widths.update({bar.id: bar.right - bar.left for bar in systems[0]})
        return systems

    def watch_breaks(*given):
        openings.append(given[next(place for place, value in enumerate(given[1:], 1) if isinstance(value, list)) + 1])
        return breaks(*given)

    annotate.PageLayout, output_checks.check_drawing, annotate._bars_by_system, annotate._breaks = KeptPage, keep, watch, watch_breaks
    begun = time.process_time()
    annotate.render(path.read_bytes(), AnnotationList(annotations=[]), view="clean", key=True).print_pages()
    result = {"seconds": time.process_time() - begun, "pages": len(pages), "lines": 0, "bars": [], "fills": [], "touching": [], "empty": 0}
    page_width = max(system[-1].right - system[0].left for svg in pages for system in choose(svg))
    for svg in pages:
        lines_before = result["lines"]
        for system in ET.fromstring(svg).iter(f"{S}g"):
            if system.get("class") != "system":
                continue
            measures = [bar for bar in system.iter(f"{S}g") if bar.get("class") == "measure"]
            staves = [staff for bar in measures for staff in bar if staff.get("class", "").startswith("staff")]
            result["lines"] += 1
            result["bars"].append(len(measures))
            result["fills"].append(round((sum(widths.get(bar.get("id"), 0) for bar in measures) + (openings[-1] if result["lines"] > 1 else 0)) / page_width, 3))
            result["touching"].append(sum(any(touch(sign, head) for head in heads(staff))
                                          for staff in staves for kind in ("accid", "clef") for sign in boxes(staff, kind)))
            sounding = {staff.get("data-n") for staff in staves if any(note.get("class", "").split()[:1] == ["note"] for note in staff.iter(f"{S}g"))}
            result["empty"] += len({staff.get("data-n") for staff in staves} - sounding)
        result["last_page_bars"] = sum(result["bars"][lines_before:])
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("places", nargs="*", type=Path, default=[HERE / "tests/data"])
    parser.add_argument("--tree", type=Path, default=HERE)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--one", action="store_true")
    args = parser.parse_args()
    if args.one:
        sys.path.insert(0, str(args.tree))
        print("RESULT " + json.dumps(measure(args.places[0])))
        return

    def run(path: Path) -> dict:
        command = [sys.executable, __file__, "--one", "--tree", str(args.tree.resolve()), str(path)]
        try:
            done = subprocess.run(command, capture_output=True, text=True, timeout=args.timeout)
        except subprocess.TimeoutExpired:
            return {"file": str(path), "error": "timeout"}
        answer = re.search(r"^RESULT (.*)$", done.stdout, flags=re.M)
        return {"file": str(path), **(json.loads(answer[1]) if answer else {"error": (done.stderr.strip().splitlines() or ["no answer"])[-1][:200]})}

    with ThreadPoolExecutor(args.workers) as pool:
        results = list(pool.map(run, corpus(args.places)))
    if args.out:
        args.out.write_text("".join(json.dumps(result) + "\n" for result in results))
    drawn = [result for result in results if "error" not in result]
    fills = [fill for result in drawn for fill in result["fills"]]
    print(f"{len(drawn)} scores drawn, {len(results) - len(drawn)} not; pages {sum(r['pages'] for r in drawn)}; lines {len(fills)}; "
          f"over 1.0: {sum(f > 1 for f in fills)}, 1.1: {sum(f > 1.1 for f in fills)}, 1.2: {sum(f > 1.2 for f in fills)}, fullest {max(fills):.2f}; "
          f"under 0.6 before the last line: {sum(f < 0.6 for r in drawn for f in r['fills'][:-1])}; "
          f"signs on notes {sum(map(sum, (r['touching'] for r in drawn)))}; lines of one bar {sum(bars == 1 for r in drawn for bars in r['bars'])}; "
          f"last pages of one bar {sum(r['last_page_bars'] == 1 and r['pages'] > 1 for r in drawn)}; staves with only rests {sum(r['empty'] for r in drawn)}; "
          f"processor time {sum(r['seconds'] for r in drawn):.0f} s")
    for result in results:
        if "error" in result:
            print("not drawn:", Path(result["file"]).name, result["error"])


if __name__ == "__main__":
    main()
