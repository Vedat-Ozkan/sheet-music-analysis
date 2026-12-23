"""Compare every note of a score with the notes on its drawn pages, and name the step that lost the missing ones.

    python tools/drawn_notes_check.py [FILE ...] [--workers N] [--timeout SECONDS] [--out FILE.jsonl]

Without FILE: tests/data, the main checkout's out/eval, out/engraving and stored PDF readings, never tests/data/users.
Each note gets an id before the score is drawn. Notes the file itself hides (print-object="no", or a note head "none") are not counted.
Steps: import (gone when the engraver has read the file), tidy (gone after engine.render's own changes), page (not on any page),
off page (drawn outside the page), octave (drawn an octave off, with no octave sign drawn over it), under a sign (drawn at its own height, but an
octave sign stands over it), not as the file (the octaves it is moved by are not those of the line the file puts over it, so a line left out is seen;
a line whose sign the file writes on a staff without its notes is named here too, though it is drawn over them).
A note drawn once for two staves is "drawn as its double", not lost.
Not compared: the time and length a note is drawn with (a longer note merged into a shorter double counts as drawn), and staff, accidentals,
stems, beams and slurs.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from collections.abc import Iterator
from itertools import count
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "tools")]
from correct_corpus_check import main_checkout, scores  # noqa: E402

MEI = "{http://www.music-encoding.org/ns/mei}"
SVG = "{http://www.w3.org/2000/svg}"
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
PLACE = re.compile(r"translate\(([-\d.]+), ?([-\d.]+)\)")
SUFFIXES = (".musicxml", ".mxl", ".xml")


def corpus() -> list[Path]:
    main = main_checkout()
    others = [path for folder in ("out/eval", "out/engraving") for path in sorted((main / folder).rglob("*")) if path.suffix in SUFFIXES]
    return [path for path in [*scores(), *others] if "users" not in path.parts]


def timed(part: ET.Element) -> Iterator[tuple[int, ET.Element, ET.Element, float, float]]:
    for place, bar in enumerate(part.findall("measure")):
        now = onset = 0.0
        for element in bar:
            length = float(element.findtext("duration") or 0)
            if element.tag in ("backup", "forward"):
                now += -length if element.tag == "backup" else length
            if element.tag == "note" and element.find("chord") is None:
                onset, now = now, now + length
            yield place, bar, element, onset if element.tag == "note" else now, length


def octaves_in_the_file(part: ET.Element) -> dict[tuple[str, int, float], int]:
    signs, places = [], set()
    for place, _, element, at, _ in timed(part):
        if element.tag == "note":
            places.add((element.findtext("staff", "1"), place, at))
        for shift in element.findall("direction-type/octave-shift"):
            begins = place, at + float(element.findtext("offset") or 0)
            signs.append((begins, element.findtext("staff", "1"), shift.get("number", "1"), shift.get("type"), int(shift.get("size", "8")) // 7))
    signs.sort(key=lambda sign: sign[0])
    octaves = {}
    for order, (start, staff, number, kind, size) in enumerate(signs):
        later = [sign for sign in signs[order + 1:] if sign[1] == staff]
        if kind in ("up", "down") and next((sign[3] for sign in later if sign[2] == number and sign[3] != "continue"), None) == "stop":
            end = next(sign[0] for sign in later if sign[2] == number and sign[3] == "stop" or sign[3] in ("up", "down"))
            octaves |= {spot: size if kind == "down" else -size for spot in places if spot[0] == staff and start <= spot[1:] < end}
    return octaves


def numbered_notes(score: bytes) -> tuple[bytes, dict[str, dict]]:
    from engine.render import musicxml_text

    root = ET.fromstring(musicxml_text(score))
    notes, serial = {}, count()
    for part in root.findall("part"):
        octaves, quarter = octaves_in_the_file(part), 1.0
        for place, bar, element, onset, length in timed(part):
            quarter = float(element.findtext("divisions") or quarter)
            if element.tag != "note":
                continue
            name = f"handed-over-{next(serial)}"
            element.set("id", name)
            if element.find("rest") is None and element.get("print-object") != "no" and element.findtext("notehead") != "none":
                pitch = element.find("pitch") if element.find("pitch") is not None else element.find("unpitched")
                notes[name] = {
                    "part": part.get("id"), "bar": bar.get("number"), "at": onset, "moment": onset / quarter, "staff": element.findtext("staff", "1"),
                    "voice": element.findtext("voice", "1"), "type": element.findtext("type"), "dots": len(element.findall("dot")), "plain": element.findtext("stem") != "none" and element.find("notehead[@filled]") is None, "length": length,
                    "octaves": octaves.get((element.findtext("staff", "1"), place, onset), 0) if element.find("pitch") is not None else 0,
                    "pitch": "".join(child.text or "" for child in pitch) if pitch is not None else "",
                    "traits": [trait for trait in ("grace", "cue", "chord", "unpitched", "time-modification") if element.find(trait) is not None],
                }
    return ET.tostring(root, encoding="utf-8"), notes


def ids_in(mei: str) -> set[str]:
    return set(re.findall(r'<note\b[^>]*?xml:id="([^"]+)"', mei))


def signs_drawn(svg: str) -> set[str]:
    return {group.get("id") for group in ET.fromstring(svg).iter(f"{SVG}g") if group.get("class") == "octave" and len(group)}


def misread_octaves(mei: str, signs: set[str]) -> dict[str, str]:
    from engine.score import ScoreIndex

    root = ET.fromstring(mei)
    measures = ScoreIndex(mei).measures
    places = {event.id: (measure.number, event.onset) for measure in measures for event in measure.events}
    numbers = {segment.id: measure.number for measure in measures for segment in measure.segments}
    for measure in root.iter(f"{MEI}measure"):
        places |= {rest.get(XML_ID): (numbers[measure.get(XML_ID)], 0) for rest in measure.iter(f"{MEI}mRest")}
    for chord in root.iter(f"{MEI}chord"):
        places[chord.get(XML_ID)] = next((places[note.get(XML_ID)] for note in chord.iter(f"{MEI}note") if note.get(XML_ID) in places), None)
    covered = defaultdict(list)
    for line in root.iter(f"{MEI}octave"):
        ends = [places.get((line.get(end) or "").lstrip("#")) for end in ("startid", "endid")]
        if line.get(XML_ID) in signs and all(ends):
            covered[line.get("staff")].append(ends)
    on_staff = {note: chord.get("staff") for chord in root.iter(f"{MEI}chord") for note in chord.iter(f"{MEI}note")}
    misread = {}
    for staff in root.iter(f"{MEI}staff"):
        for note in staff.iter(f"{MEI}note"):
            name, moved = note.get(XML_ID), note.get("oct.ges") is not None
            if name in places and moved != any(start <= places[name] <= end for start, end in covered[note.get("staff") or on_staff.get(note) or staff.get("n")]):
                misread[name] = "octave" if moved else "under a sign"
    return misread


def octaves_moved(mei: str) -> dict[str, int]:
    return {note.get(XML_ID): int(note.get("oct.ges", note.get("oct"))) - int(note.get("oct")) for note in ET.fromstring(mei).iter(f"{MEI}note") if note.get("oct")}


def paper(page: ET.Element) -> tuple[float, float, float, float]:
    sheet = next(inner for inner in page.iter(f"{SVG}svg") if inner.get("class") == "definition-scale")
    margin = next(group for group in sheet.iter(f"{SVG}g") if group.get("class") == "page-margin")
    left, top = map(float, PLACE.search(margin.get("transform")).groups())
    width, height = map(float, sheet.get("viewBox").split()[2:])
    return -left, -top, width - left, height - top


def heads_on(page: ET.Element) -> dict[str, bool]:
    left, top, right, bottom = paper(page)
    drawn = {}
    for note in page.iter(f"{SVG}g"):
        if (note.get("class") or "").split()[:1] != ["note"]:
            continue
        places = [PLACE.search(head.get("transform", "")) for heads in note.iter(f"{SVG}g")
                  if "notehead" in (heads.get("class") or "").split() for head in heads.iter(f"{SVG}use")]
        drawn[note.get("id")] = any(left <= float(place[1]) <= right and top <= float(place[2]) <= bottom for place in places if place)
    return drawn


def heads_drawn(svg: str) -> dict[str, bool]:
    return heads_on(ET.fromstring(svg))


def check_file(path: Path) -> dict:
    from engine import render

    numbered, notes = numbered_notes(path.read_bytes())
    imported = {}
    tidy = render._tidy

    def remember(toolkit, *args):
        imported["mei"] = toolkit.getMEI()
        tidy(toolkit, *args)

    render._tidy = remember
    toolkit = render.load_toolkit(numbered)
    steps = {"import": ids_in(imported["mei"]), "tidy": ids_in(toolkit.getMEI())}
    heads, signs = {}, set()
    for page in range(1, toolkit.getPageCount() + 1):
        svg = toolkit.renderToSVG(page)
        heads |= heads_drawn(svg)
        signs |= signs_drawn(svg)
    steps |= {"page": set(heads), "off page": {name for name, inside in heads.items() if inside}}
    drawn = Counter(where(note) for name, note in notes.items() if name in steps["off page"])
    lost, misread, moved = [], misread_octaves(toolkit.getMEI(), signs), octaves_moved(toolkit.getMEI())
    for name, note in notes.items():
        step = next((step for step, kept in steps.items() if name not in kept), misread.get(name))
        if not step and moved.get(name, 0) != note["octaves"]:
            step = "not as the file"
        if step:
            lost.append(note | {"step": "drawn as its double" if step == "tidy" and drawn[where(note)] else step})
    return {"notes": len(notes), "lost": lost, "under a line in the file": sum(note["octaves"] != 0 for note in notes.values()),
            "under a line as drawn": sum(moved.get(name, 0) != 0 and name not in misread for name in notes)}


def where(note: dict) -> tuple:
    return note["part"], note["bar"], note["at"], note["pitch"]


def summarise(results: dict[str, dict]) -> None:
    unread = {name: record["error"] for name, record in results.items() if "error" in record}
    read = {name: record for name, record in results.items() if "error" not in record}
    print("Compared: whether each note is drawn, and its octave. Not compared: time, length, staff, accidentals, stems, beams, slurs.")
    print(f"files {len(results)}, drawn {len(read)}, notes {sum(record['notes'] for record in read.values())}")
    print("notes under an octave line: " + ", ".join(f"{sum(record[count] for record in read.values())} {count.removeprefix('under a line ')}"
                                                    for count in ("under a line in the file", "under a line as drawn")))
    steps = Counter(note["step"] for record in read.values() for note in record["lost"])
    for step, count in steps.most_common():
        files = {name: found for name, record in read.items() if (found := sum(note["step"] == step for note in record["lost"]))}
        print(f"\n{step}: {count} notes in {len(files)} files")
        for name, found in sorted(files.items(), key=lambda item: -item[1])[:25]:
            print(f"  {found:5d} of {read[name]['notes']:6d}  {name}")
    for name, error in unread.items():
        print(f"\nNOT CHECKED {name}: {error}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--one", type=Path)
    args = parser.parse_args()
    if args.one:
        print("RESULT " + json.dumps(check_file(args.one)))
        return
    queue, running, results = args.files or corpus(), [], {}
    while queue or running:
        while queue and len(running) < args.workers:
            path = queue.pop(0)
            command = [sys.executable, __file__, "--one", str(path)]
            running.append((path, time.monotonic(), subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)))
        for entry in list(running):
            path, started, process = entry
            try:
                out, err = process.communicate(timeout=0.05)
                found = [line[7:] for line in out.splitlines() if line.startswith("RESULT ")]
                record = json.loads(found[-1]) if found else {"error": (err.strip().splitlines() or [f"exit code {process.returncode}"])[-1][:200]}
            except subprocess.TimeoutExpired:
                if time.monotonic() - started < args.timeout:
                    continue
                process.kill()
                process.communicate()
                record = {"error": f"no result after {args.timeout} s"}
            running.remove(entry)
            results[str(path)] = record
            if args.out:
                with args.out.open("a") as lines:
                    lines.write(json.dumps({"file": str(path), **record}) + "\n")
    summarise(results)


if __name__ == "__main__":
    main()
