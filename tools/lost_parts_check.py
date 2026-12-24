"""Follow every part, staff, voice and bar of a score to the drawn page, the note table and the MusicXML download, and list what is missing there.

    python tools/lost_parts_check.py [FILE ...] [--workers N] [--timeout SECONDS] [--out FILE.jsonl]

Without FILE: the files of drawn_notes_check.py and the scores that come with music21, never tests/data/users.
A loss is named by the largest thing that is gone whole: part, staff, voice, bar, or else single notes. Notes the file itself hides are not counted.
Also counted: staves and bars that hold no notes, notes drawn in another bar than most notes of their bar in the file, and downloads that cannot be made.
Not compared: anything about a note but its presence and its bar.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from drawn_notes_check import MEI, SUFFIXES, SVG, XML_ID, corpus, heads_drawn, numbered_notes, where

LEVELS = {"part": ("part",), "staff": ("part", "staff"), "voice": ("part", "staff", "voice"), "bar": ("part", "place")}


def with_places(root: ET.Element, notes: dict[str, dict]) -> dict[str, dict]:
    places = {note.get("id"): place for part in root.findall("part") for place, bar in enumerate(part.findall("measure"), 1) for note in bar.iter("note")}
    return {name: note | {"place": places[name]} for name, note in notes.items()}


def named(notes: dict[str, dict], missing: set[str]) -> list[dict]:
    found, left = [], set(missing)
    for level, keys in LEVELS.items():
        groups = defaultdict(set)
        for name, note in notes.items():
            groups[tuple(note[key] for key in keys)].add(name)
        for group, members in groups.items():
            if members <= missing and members & left:
                found.append({"lost": level, "which": " ".join(map(str, group)), "notes": len(members & left)})
                left -= members
    single = Counter(f"{notes[name]['part']} bar {notes[name]['bar']}" for name in left)
    return found + [{"lost": "single notes", "which": which, "notes": count} for which, count in single.items()]


def staves_of(part: ET.Element) -> int:
    return max([1, *(int(staves.text) for staves in part.iter("staves")), *(int(staff.text) for staff in part.iterfind("measure/note/staff"))])


def frame(root: ET.Element, mei: ET.Element, svgs: list[str]) -> list[dict]:
    parts = root.findall("part")
    expected, bars = sum(map(staves_of, parts)), max(len(part.findall("measure")) for part in parts)
    measures = list(mei.iter(f"{MEI}measure"))
    defined = {staff.get("n") for staff in mei.iter(f"{MEI}staffDef")}
    held = sum(int(rest.get("num", "1")) - 1 for measure in measures for rest in list(measure.iter(f"{MEI}multiRest"))[:1])
    drawn = {group.get("id") for svg in svgs for group in ET.fromstring(svg).iter(f"{SVG}g") if (group.get("class") or "").split()[:1] == ["measure"]}
    counts = [("staves", expected, len(defined)), ("bars", bars, len(measures) + held), ("bars drawn", len(measures), len(drawn))]
    if len(defined) == expected:
        numbers = iter(range(1, expected + 1))
        counts += [(f"bars of {part.get('id')} staff {staff}", len(part.findall("measure")),
                    held + sum(measure.find(f"{MEI}staff[@n='{number}']") is not None for measure in measures))
                   for part in parts for staff, number in zip(range(1, staves_of(part) + 1), numbers)]
    return [{"lost": what, "which": f"{found} of {wanted}", "notes": 0} for what, wanted, found in counts if found < wanted]


def written_table(index) -> set[str]:
    from engine.notes import decode, encode

    def sizes(measures) -> Counter:
        return Counter((bar.name, event.staff, event.layer) for bar in measures for event in bar.events if event.pitch)

    wanted, written = sizes(index.measures), sizes(decode(encode(index)).measures)
    return {f"bar {bar} voice {staff}.{layer}" for (bar, staff, layer), count in wanted.items() if written[bar, staff, layer] != count}


def check_file(path: Path) -> dict:
    from engine.export import export_musicxml
    from engine.render import load_toolkit
    from engine.score import ScoreIndex

    score, notes = numbered_notes(path.read_bytes())
    root = ET.fromstring(score)
    notes = with_places(root, notes)
    toolkit = load_toolkit(score)
    svgs = [toolkit.renderToSVG(page) for page in range(1, toolkit.getPageCount() + 1)]
    text = toolkit.getMEI()
    mei, index = ET.fromstring(text), ScoreIndex(text)
    arrived = {"page": set().union(*map(heads_drawn, svgs)), "note table": {event.id for bar in index.measures for event in bar.events}}
    losses = {}
    for place, names in arrived.items():
        doubles = {where(notes[name]) for name in names & notes.keys()}
        losses[place] = named(notes, {name for name, note in notes.items() if name not in names and where(note) not in doubles})
    losses["page"] += frame(root, mei, svgs)
    even = len({len(part.findall("measure")) for part in root.findall("part")}) == 1
    held_by = {note.get(XML_ID): measure.get(XML_ID) for measure in mei.iter(f"{MEI}measure") for note in measure.iter(f"{MEI}note")}
    stands = defaultdict(Counter)
    for name in notes.keys() & held_by.keys():
        stands[notes[name]["place" if even else "bar"]][held_by[name]] += 1
    strayed = Counter(notes[name]["part"] for name in notes.keys() & held_by.keys()
                      if held_by[name] != stands[notes[name]["place" if even else "bar"]].most_common(1)[0][0])
    losses["page"] += [{"lost": "beside another bar", "which": part, "notes": count} for part, count in strayed.items()]
    losses["note table"] += [{"lost": "in the written table", "which": which, "notes": 0} for which in sorted(written_table(index))]
    label = {"type": "harmony", "at": {"measure": index.measures[0].number, "beat": 1}, "label": "I", "key": "C"}
    try:
        kept = {note.get("id") for note in ET.fromstring(export_musicxml(score, {"annotations": [label]})).iterfind("part/measure/note")}
        losses["download"] = named(notes, notes.keys() - kept)
    except Exception as error:
        losses["download"] = [{"lost": "the download", "which": f"{type(error).__name__}: {error}"[:200], "notes": len(notes)}]
    return {"notes": len(notes), "losses": losses}


def checked(script: str, path: Path, timeout: int) -> dict:
    try:
        done = subprocess.run([sys.executable, script, "--one", str(path)], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"error": f"no result after {timeout} s"}
    found = [line[7:] for line in done.stdout.splitlines() if line.startswith("RESULT ")]
    return json.loads(found[-1]) if found else {"error": f"exit code {done.returncode}: " + (done.stderr.strip().splitlines() or [""])[-1][:200]}


def summarise(results: dict[str, dict]) -> None:
    read = {name: record for name, record in results.items() if "error" not in record}
    print(f"files {len(results)}, checked {len(read)}, notes {sum(record['notes'] for record in read.values())}")
    found = defaultdict(lambda: defaultdict(list))
    for name, record in read.items():
        for place, losses in record["losses"].items():
            for loss in losses:
                found[place, loss["lost"]][name].append(loss)
    for (place, lost), files in sorted(found.items()):
        print(f"\n{place}, {lost}: {sum(map(len, files.values()))} in {len(files)} files, {sum(loss['notes'] for losses in files.values() for loss in losses)} notes")
        for name, losses in sorted(files.items(), key=lambda item: -sum(loss["notes"] for loss in item[1]))[:25]:
            print(f"  {name}: " + "; ".join(f"{loss['which']} ({loss['notes']})" for loss in losses[:4]) + (f" and {len(losses) - 4} more" if len(losses) > 4 else ""))
    for name, record in results.items():
        if "error" in record:
            print(f"\nNOT CHECKED {name}: {record['error']}")


def with_music21() -> list[Path]:
    import music21.corpus

    return corpus() + [path for path in sorted(Path(music21.corpus.__file__).parent.rglob("*")) if path.suffix in SUFFIXES]


def run(script: str, about: str, check, report) -> None:
    parser = argparse.ArgumentParser(description=about, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--one", type=Path)
    args = parser.parse_args()
    if args.one:
        print("RESULT " + json.dumps(check(args.one)))
        return
    files = args.files or with_music21()
    results = {}
    with ThreadPoolExecutor(args.workers) as pool:
        for path, record in zip(files, pool.map(lambda path: checked(script, path, args.timeout), files)):
            results[str(path)] = record
            if args.out:
                with args.out.open("a") as lines:
                    lines.write(json.dumps({"file": str(path), **record}) + "\n")
    report(results)


if __name__ == "__main__":
    run(__file__, __doc__, check_file, summarise)
