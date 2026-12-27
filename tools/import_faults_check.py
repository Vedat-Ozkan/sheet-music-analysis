"""Count what goes wrong between a score file and the engraver, over the whole public corpus.

    python tools/import_faults_check.py [FILE ...] [--workers N] [--timeout SECONDS] [--out FILE.jsonl]

Without FILE: the files of tools/drawn_notes_check.py and every *.musicxml in the folders given with --folder, never tests/data/users.
Set CORRECT_ENGINE_ROOT to a folder holding another copy of engine/ to check that copy instead.
Counted, each with its bar:
  time       a note or rest that the engraver plays at another moment of its bar than the file gives it, by more than a sixteenth of a quarter
             (the bar is played alone, because the engraver's clock over a long piece overflows)
  apart      notes of one staff that begin together in the file and that the engraver plays one after the other
  order      a note drawn to the left of the note before it in its voice
  sign       a visible note that reads as another pitch, because the only sign for it stands on a note that is not drawn
  loose sign an accidental kept on a note without a head
  words      a word written before a loudness sign at the same moment, drawn after it ("più p" as "p più")
  text       words of the file taken out because they are in the title
  dashes     a word dash that runs to another syllable than the next one of its verse
  grace ties a grace note whose tie is gone, or leads to another note than the one the file ties it to
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from itertools import count
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [os.environ.get("CORRECT_ENGINE_ROOT", str(HERE)), str(HERE / "tools")]
from engine.absent_bars import fill_absent_bars  # noqa: E402
from engine.score import musicxml_unit  # noqa: E402

MEI = "{http://www.music-encoding.org/ns/mei}"
SVG = "{http://www.w3.org/2000/svg}"
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
NOTICEABLE = 1 / 16
ONE_MOMENT = 1 / 256
KINDS = ("time", "apart", "order", "sign", "loose sign", "words", "text", "dashes", "grace ties")


def plain(element: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", element).split())


def numbered(text: str) -> tuple[bytes, dict[str, tuple[Fraction, str]]]:
    root = ET.fromstring(text)
    fill_absent_bars(root)
    moments, serial = {}, count()
    for part in root.findall("part"):
        divisions = Fraction(1)
        for bar in part.findall("measure"):
            now = onset = Fraction(0)
            for element in bar:
                divisions = musicxml_unit(element.findtext("divisions")) or divisions
                length = Fraction(element.findtext("duration") or 0) / divisions
                if element.tag == "note":
                    element.set("id", element.get("id") or f"numbered-{next(serial)}")
                    onset = onset if element.find("chord") is not None else now
                    if element.find("grace") is None:
                        moments[element.get("id")] = onset, bar.get("number", "")
                if element.tag == "backup":
                    now = max(Fraction(0), now - length)
                elif element.tag == "forward" or element.tag == "note" and element.find("chord") is None:
                    now += length
    return ET.tostring(root, encoding="utf-8"), moments


def drawn_at_another_time(mei: str, moments: dict[str, tuple[Fraction, str]], faults: Callable[[list[Played]], list[Played]]) -> list:
    root = ET.fromstring(mei)
    for parent in list(root.iter()):
        for child in [child for child in parent if child.tag in (f"{MEI}arpeg", f"{MEI}graceGrp") or child.get("grace")]:
            parent.remove(child)
    suspects = {note.name for note in faults(played(root, moments))}
    parents = {child: parent for parent in root.iter() for child in parent}
    bars = [(bar, parents[bar]) for bar in root.iter(f"{MEI}measure")]
    for bar, parent in bars:
        parent.remove(bar)
    found = []
    for bar, parent in bars:
        if any(element.get(XML_ID) in suspects for element in bar.iter()):
            parent.append(bar)
            found += [[note.bar, round(float(note.onset), 3), round(note.late, 3), note.name] for note in faults(played(root, moments))]
            parent.remove(bar)
    return found


class Played(NamedTuple):
    name: str
    staff: tuple[str, str]
    bar: str
    onset: Fraction
    late: float


def played(root: ET.Element, moments: dict[str, tuple[Fraction, str]]) -> list[Played]:
    from engine.render import new_toolkit

    staff_of = {element.get(XML_ID): (bar.get(XML_ID), staff.get("n")) for bar in root.iter(f"{MEI}measure") for staff in bar.iter(f"{MEI}staff") for element in staff.iter()}
    toolkit = new_toolkit()
    toolkit.setOptions({"breaks": "none"})
    toolkit.loadData(ET.tostring(root, encoding="unicode").replace("xmlns:ns0=", "xmlns=").replace("ns0:", ""))
    clock = toolkit.renderToTimemap({"includeMeasures": True, "includeRests": True})
    begins = {moment["measureOn"]: moment["qstamp"] for moment in clock if "measureOn" in moment}
    found = {}
    for moment in clock:
        for name in moment.get("on", []) + moment.get("restsOn", []):
            if name in moments and staff_of.get(name, ("",))[0] in begins:
                onset, bar = moments[name]
                found.setdefault(name, Played(name, staff_of[name], bar, onset, moment["qstamp"] - begins[staff_of[name][0]] - float(onset)))
    return list(found.values())


def at_another_moment(notes: list[Played]) -> list[Played]:
    return [note for note in notes if abs(note.late) > NOTICEABLE]


def no_longer_together(notes: list[Played]) -> list[Played]:
    together = defaultdict(list)
    for note in notes:
        together[note.staff, note.onset].append(note)
    return [note for group in together.values() for note in group if note.late - min(other.late for other in group) > ONE_MOMENT]


def drawn_out_of_order(mei: str, page: str) -> list:
    places = {}
    for group in ET.fromstring(page).iter(f"{SVG}g"):
        head = next(group.iter(f"{SVG}use"), None)
        if "note" in group.get("class", "").split() and head is not None:
            places[group.get("id")] = int(re.search(r"translate\((-?\d+)", head.get("transform"))[1])
    found = []
    for bar in ET.fromstring(mei).iter(f"{MEI}measure"):
        for voice in bar.iter(f"{MEI}layer"):
            chords = [list(chord.iter(f"{MEI}note")) for chord in voice.iter(f"{MEI}chord") if not chord.get("grace")]
            in_chords = {note for chord in chords for note in chord}
            first_of_chord = {chord[0] for chord in chords if chord}
            notes = [note.get(XML_ID) for note in voice.iter(f"{MEI}note")
                     if not note.get("grace") and (note not in in_chords or note in first_of_chord) and note.get(XML_ID) in places]
            found += [[bar.get("n"), later] for earlier, later in zip(notes, notes[1:]) if places[later] < places[earlier]]
    return found


def hidden(note: ET.Element) -> bool:
    return note.get("print-object") == "no" or note.findtext("notehead") == "none"


def wrongly_read(root: ET.Element) -> list:
    from engine import signs
    from engine.octave_lines import octave_lines

    found = []
    for part in root.findall("part"):
        bars = part.findall("measure")
        octaves = {note: line.octaves for line in octave_lines(bars) for note in line.notes}
        staves, tied = {}, set()
        for bar in bars:
            seen, everything = {}, {}
            for note in sorted(signs._sounding(bar, staves, octaves), key=lambda sounding: sounding.time):
                if note.printed:
                    everything[note.line] = note.alter
                    if not hidden(note.note):
                        seen[note.line] = note.alter
                elif not hidden(note.note) and not (note.tied("stop") and note.pitch in tied):
                    if seen.get(note.line, note.in_key) != note.alter == everything.get(note.line, note.in_key):
                        found.append([bar.get("number"), *map(str, note.pitch)])
                if note.tied("start"):
                    tied.add(note.pitch)
    return found


def words_turned(before: str, after: str) -> list:
    marks = [(tag, re.search(r'\bstaff="[^"]*"', opening), re.search(r'\btstamp="[^"]*"', opening), plain(inside))
             for tag, opening, inside in re.findall(r"<(dir|dynam)\b([^>]*(?<!/)>)(.*?)</\1>", before, flags=re.S)]
    drawn = [plain(mark) for mark in re.findall(r"<dynam\b[^>]*(?<!/)>.*?</dynam>", after, flags=re.S)]
    return [f"{word[3]} {sign[3]}" for place, word in enumerate(marks) for sign in marks[place + 1:]
            if word[0] == "dir" and sign[0] == "dynam" and all(a and b and a.group(0) == b.group(0) for a, b in zip(word[1:3], sign[1:3]))
            and f"{sign[3]} {word[3]}" in drawn]


def astray_dashes(mei: str, index) -> list:
    bar_of = {event.id: (measure.number, event.onset, measure.name) for measure in index.measures for event in measure.events}
    verses = defaultdict(list)
    for staff in ET.fromstring(mei).iter(f"{MEI}staff"):
        for layer in staff.iter(f"{MEI}layer"):
            for holder in [*layer.iter(f"{MEI}note"), *layer.iter(f"{MEI}chord")]:
                place = next((bar_of[note.get(XML_ID)] for note in holder.iter(f"{MEI}note") if note.get(XML_ID) in bar_of), None)
                for verse in holder.findall(f"{MEI}verse") if place else []:
                    for syllable in verse.findall(f"{MEI}syl"):
                        verses[staff.get("n"), verse.get("n")].append((place, layer.get("n"), syllable))
    found = []
    for syllables in verses.values():
        syllables.sort(key=lambda syllable: syllable[0][:2])
        for place, (at, layer, syllable) in enumerate(syllables[:-1]):
            if syllable.get("con") == "d" and layer != syllables[place + 1][1]:
                found.append([at[2], syllable.text])
    return found


def tied_grace_notes(root: ET.Element) -> dict[str, tuple[str, str, str]]:
    leads_to = {}
    for part in root.findall("part"):
        notes = [(place, bar.get("number"), note) for place, bar in enumerate(part.findall("measure")) for note in bar.findall("note")]
        sides = [{tie.get("type") for tie in note.findall("tie") + note.findall("notations/tied")} for _, _, note in notes]
        pitches = [tuple(note.findtext(f"pitch/{name}", "0") for name in ("step", "octave", "alter")) for _, _, note in notes]
        for at, (place, bar, note) in enumerate(notes):
            if note.find("grace") is None or "start" not in sides[at]:
                continue
            ends = [end for end in range(at + 1, len(notes)) if notes[end][0] <= place + 1 and pitches[end] == pitches[at] and "stop" in sides[end]]
            if ends:
                end = min(ends, key=lambda end: (notes[end][0], notes[end][2].findtext("voice") != note.findtext("voice"), end))
                leads_to[note.get("id")] = bar, "".join(pitches[at][:2]), notes[end][2].get("id")
    return leads_to


def astray_grace_ties(score: bytes, mei: str) -> list:
    drawn = dict(re.findall(r'<tie\b[^>]*startid="#([^"]+)"[^>]*endid="#([^"]+)"', mei))
    return [[bar, pitch, "elsewhere" if note in drawn else "gone"]
            for note, (bar, pitch, end) in tied_grace_notes(ET.fromstring(score)).items() if drawn.get(note) != end]


def check_file(path: Path) -> dict:
    from engine import render
    from engine.score import ScoreIndex

    turned, gone, handed_over = [], [], []
    join, drop, prepare = render._join_words_to_dynamics, render._drop_title_and_pedal_words, render._importable

    def joined(measure: re.Match) -> str:
        text = join(measure)
        bar = re.match(r'<measure\b[^>]*?\bn="([^"]*)"', text)
        turned.extend([bar and bar[1], words] for words in words_turned(measure.group(0), text))
        return text

    def dropped(mei: str, *names) -> str:
        kept = drop(mei, *names)
        words = Counter(text for text in map(plain, re.findall(r"<dir\b.*?</dir>", mei, flags=re.S)) if text != "*" and not render.TYPED_PEDAL.fullmatch(text))
        gone.extend((words - Counter(map(plain, re.findall(r"<dir\b.*?</dir>", kept, flags=re.S)))).elements())
        return kept

    def prepared(text: str) -> tuple:
        handed_over.append(prepare(text))
        return handed_over[-1]

    render._join_words_to_dynamics, render._drop_title_and_pedal_words, render._importable = joined, dropped, prepared
    score, moments = numbered(render.musicxml_text(path.read_bytes()))
    render._repairs.clear()
    toolkit = render.load_toolkit(score, {"breaks": "none"})
    mei = toolkit.getMEI()
    index = ScoreIndex(mei)
    loose = [[measure.get("n"), note.get("pname")] for measure in ET.fromstring(mei).iter(f"{MEI}measure") for note in measure.iter(f"{MEI}note")
             if note.get("head.visible") == "false" and (note.get("accid") or any(sign.get("accid") for sign in note.findall(f"{MEI}accid")))]
    return {"time": drawn_at_another_time(mei, moments, at_another_moment), "apart": drawn_at_another_time(mei, moments, no_longer_together), "order": drawn_out_of_order(mei, toolkit.renderToSVG(1)), "sign": wrongly_read(ET.fromstring(handed_over[-1][0])), "loose sign": loose,
            "words": turned, "text": gone, "dashes": astray_dashes(mei, index), "grace ties": astray_grace_ties(score, mei)}


def checked(paths: list[Path], timeout: int) -> dict[str, dict]:
    records = {}
    while waiting := [path for path in paths if str(path) not in records]:
        try:
            done = subprocess.run([sys.executable, __file__, "--here", *map(str, waiting)], capture_output=True, text=True, timeout=timeout)
            out, failure = done.stdout, f"exit code {done.returncode}"
        except subprocess.TimeoutExpired as expired:
            out, failure = (expired.stdout or b"").decode(), f"no result after {timeout} s"
        found = [json.loads(line[7:]) for line in out.splitlines() if line.startswith("RESULT ")]
        records |= {record.pop("file"): record for record in found}
        if len(found) < len(waiting):
            records[str(waiting[len(found)])] = {"error": failure}
    return records


def summarise(results: dict[str, dict]) -> None:
    read = {name: record for name, record in results.items() if "error" not in record}
    print(f"files {len(results)}, read {len(read)}")
    for kind in KINDS:
        files = {name: record[kind] for name, record in read.items() if record[kind]}
        bars = sum(len({entry[0] for entry in found}) for found in files.values())
        print(f"\n{kind}: {sum(map(len, files.values()))} in {len(files)} files" + (f", {bars} bars" if kind != "text" else ""))
        for name, found in sorted(files.items(), key=lambda item: -len(item[1]))[:40]:
            print(f"  {len(found):5d}  {name[-90:]}  {found[:2]}")
    for name, record in results.items():
        if "error" in record:
            print(f"\nNOT CHECKED {name}: {record['error']}")


def main() -> None:
    from drawn_notes_check import corpus

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--folder", action="append", type=Path, default=[])
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--here", action="store_true")
    args = parser.parse_args()
    if args.here:
        for path in args.files:
            try:
                record = check_file(path)
            except Exception as error:
                record = {"error": f"{type(error).__name__}: {error}"[:200]}
            print("RESULT " + json.dumps({"file": str(path), **record}), flush=True)
        return
    paths = args.files or [*corpus(), *(path for folder in args.folder for path in sorted(folder.glob("*.musicxml")))]
    results = {}
    with ThreadPoolExecutor(args.workers) as pool:
        for records in pool.map(lambda start: checked(paths[start:start + 12], args.timeout), range(0, len(paths), 12)):
            results |= records
    if args.out:
        args.out.write_text("".join(json.dumps({"file": name, **record}) + "\n" for name, record in results.items()))
    summarise(results)


if __name__ == "__main__":
    main()
