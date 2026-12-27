"""Change one note of a bar through engine.correct.replace_bars and count what else in the score is lost or added.

    python tools/corrected_bars_check.py [--kinds pitch,added,rest,rhythm] [--bars N] [--out FILE.jsonl] FILE [FILE ...]

FILE is a MusicXML file, or a page of a careful reading (.n1). From each part of each file, N bars spread over the piece are taken.
Each bar gets four corrections of its own, each of one chord chosen at random but always the same one:
  pitch   one note moves up one letter name
  added   one note joins a chord
  rest    one chord becomes a rest
  rhythm  two notes of one length become a dotted one and a short one
Everything the file says is compared, by its moment in the bar: slurs, words, beams, stems, small notes, signs, rests, directions and
so on. What must change with the note itself (its pitch, its ties and accidentals) is left out of the count.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import xml.etree.ElementTree as ET
from collections import Counter
from fractions import Fraction
from pathlib import Path

from engine import correct, from_notes, notes
from engine.errors import UserError

KINDS = ("pitch", "added", "rest", "rhythm")
NEXT_LETTER = dict(zip("CDEFGAB", "DEFGABC"))
PLAIN = re.compile(r"[A-G](?:#+|b+)?[0-9]~?(?:\+[A-G](?:#+|b+)?[0-9]~?)*")
ON_CHORDS = ("beam", "stem", "time-modification", "cue", "notehead", "lyric")


def said(element: ET.Element) -> str:
    attributes = " ".join(f"{name}={value}" for name, value in sorted(element.attrib.items())
                          if name not in ("id", "default-x", "default-y", "relative-x", "relative-y", "bezier-x", "bezier-y", "bezier-x2", "bezier-y2")
                          and not (element.tag in ("slur", "tied", "tuplet") and name == "number"))
    inside = "".join(said(child) for child in element)
    return f"<{element.tag} {attributes}>{(element.text or '').strip()}{inside}"


def name_of(pitch: ET.Element) -> str:
    alter = int(float(pitch.findtext("alter", "0")))
    return pitch.findtext("step") + ("#" * alter if alter > 0 else "b" * -alter) + pitch.findtext("octave")


def signs_of(bar: ET.Element, unit: Fraction) -> Counter:
    found: Counter = Counter()
    now = start = Fraction(0)
    for element in bar:
        length = Fraction(element.findtext("duration") or 0) / unit
        if element.tag == "backup":
            now -= length
        elif element.tag == "forward":
            now += length
        elif element.tag == "note":
            grace = element.find("grace") is not None
            if element.find("chord") is None:
                start = now
                now += 0 if grace else length
            at = element.findtext("staff", "1"), str(start), "small" if grace else ""
            pitch = element.find("pitch")
            if element.find("rest") is not None:
                found["hidden rest" if element.get("print-object") == "no" else "rest", *at, str(length)] += 1
                rest = "of a rest"
            else:
                rest = ""
                found["staff", *at] += 1
                if element.get("print-object") == "no":
                    found["hidden note", *at] += 1
            if grace:
                found["small note", *at, said(element.find("grace")), element.findtext("type", "")] += 1
            for name in ON_CHORDS:
                for sign in element.findall(name):
                    if element.find("chord") is None or name in ("lyric", "notehead"):
                        found[name, *at, said(sign), rest] += 1
            name = pitch is not None and name_of(pitch)
            for sign in element.findall("accidental"):
                found["accidental", *at, name, said(sign)] += 1
            for tie in element.findall("tie"):
                found["tie " + tie.get("type", ""), *at, name] += 1
            for sign in element.findall("notations/*"):
                if sign.tag in ("articulations", "ornaments", "technical"):
                    for one in sign:
                        found[one.tag, *at, said(one)] += 1
                elif sign.tag == "slur":
                    found["slur end", *at, said(sign)] += 1
                elif sign.tag != "tied":
                    found[sign.tag, *at, said(sign)] += 1
        elif element.tag in ("direction", "harmony"):
            at = now + Fraction(element.findtext("offset") or 0) / unit
            staff = element.findtext("staff", "1")
            whole = [said(child) for child in element if child.tag not in ("offset", "voice", "staff")]
            what = "+".join(sorted({child.tag for child in element.findall("direction-type/*")})) or element.tag
            found[what, staff, str(at), "".join(whole), element.get("placement", "")] += 1
        elif element.tag == "attributes":
            for sign in element:
                if sign.tag != "divisions":
                    found[f"{sign.tag} in the bar" if now else sign.tag, sign.get("number", ""), str(now), said(sign)] += 1
        elif not (element.tag == "bookmark"):
            found[element.tag, "", str(now) if element.tag != "barline" else "", said(element)] += 1
    return found


def signs_by_bar(score: bytes, part: str) -> list[Counter]:
    unit, found = Fraction(1), []
    for bar in ET.fromstring(correct.musicxml_text(score)).find(f"part[@id='{part}']").findall("measure"):
        unit = Fraction(bar.findtext("attributes/divisions") or unit)
        found.append(signs_of(bar, unit))
    return found


def altered(text: str, kind: str, chance: random.Random) -> tuple[str, set[str], tuple[str, set[str]]] | None:
    lines = text.splitlines()
    places = []
    for number, line in enumerate(lines):
        if line.startswith(("m", "x:", "N")) or ":" not in line:
            continue
        length, tokens = 0, line.split()
        for place, token in enumerate(tokens[1:], 1):
            if token.isdigit():
                length = int(token)
            elif PLAIN.fullmatch(token) and (kind != "rhythm" or length % 2 == 0 and "~" not in token and place + 1 < len(tokens)
                                             and PLAIN.fullmatch(tokens[place + 1])):
                places.append((number, place, length))
    if not places:
        return None
    number, place, length = chance.choice(places)
    tokens = lines[number].split()
    chord = tokens[place].split("+")
    if kind == "pitch":
        one = chance.randrange(len(chord))
        letter = NEXT_LETTER[chord[one][0]]
        octave = int(re.search(r"\d", chord[one])[0]) + (letter == "C")
        touched = {chord[one].rstrip("~"), f"{letter}{octave}"}
        chord[one] = f"{letter}{octave}" + "~" * chord[one].endswith("~")
        if len({name.rstrip("~") for name in chord}) < len(chord):
            return None
        tokens[place] = "+".join(chord)
    elif kind == "added":
        letter = NEXT_LETTER[NEXT_LETTER[chord[-1][0]]]
        octave = int(re.search(r"\d", chord[-1])[0]) + (letter in "CD")
        touched = {f"{letter}{octave}"}
        if any(name.startswith(letter) for name in chord):
            return None
        tokens[place] = "+".join([*chord, f"{letter}{octave}"])
    elif kind == "rest":
        touched = {name.rstrip("~") for name in chord}
        tokens[place] = "r"
    else:
        touched = {name.rstrip("~") for name in chord + tokens[place + 1].split("+")}
        tokens[place:place + 2] = [str(length * 3 // 2), tokens[place], str(length // 2), tokens[place + 1], str(length)]
    unit = int(re.search(r"div=(\d+)", lines[0])[1])
    start = _begins(lines[number], place)
    moments = {str(Fraction(at, unit)) for at in (start, start + length, start + length * 3 // 2)[:3 if kind == "rhythm" else 1]}
    where = lines[number].split(".")[0], moments
    lines[number] = " ".join(tokens)
    return "\n".join(lines), touched, where


def _begins(line: str, place: int) -> int:
    at = length = 0
    for token in line.split()[1:place]:
        if token.isdigit():
            length = int(token)
        elif not token.startswith(("g", "u")):
            at += length
    return at


def differences(before: list[Counter], after: list[Counter], place: int, touched: set[str], where: tuple[str, set[str]]) -> dict[str, list]:
    found: dict[str, list] = {"lost": [], "added": [], "its own": []}
    letters = {name[0] for name in touched}
    for number, (was, now) in enumerate(zip(before, after)):
        for name, some in (("lost", was - now), ("added", now - was)):
            for sign, count in some.items():
                if sign[0].startswith("tie ") and sign[4] in touched or sign[0] == "accidental" and sign[4] and sign[4][0] in letters:
                    continue
                own = number == place and sign[1] == where[0] and sign[2] in where[1]
                found["its own" if own and name == "lost" else name] += [[number - place, *map(str, sign)]] * count
    return found


def scores(path: Path) -> list[tuple[bytes, str]]:
    score = from_notes.score_from_pages([re.sub(r"^N1 (page=\d+ )?", "N1 page=1 ", path.read_text())]) if path.suffix == ".n1" else path.read_bytes()
    root = ET.fromstring(correct.musicxml_text(score))
    return [(score, part.get("id")) for part in root.findall("part")]


def check(path: Path, kinds: list[str], bars: int):
    for score, part in scores(path):
        try:
            _, selected, index = correct._read(score, part)
        except UserError as error:
            yield {"file": path.name, "part": part, "refused": str(error)}
            continue
        sounding = [bar for bar in index.measures if any(event.pitch for event in bar.events)]
        for bar in sounding[:: max(len(sounding) // bars, 1)][:bars]:
            handed_out = correct._bars_from_index([selected], index, bar.number)
            kept = signs_by_bar(correct.replace_bars(score, handed_out, part=part), part)
            for kind in kinds:
                change = altered(handed_out, kind, random.Random(f"{path.name} {part} {bar.name}"))
                if change is None:
                    continue
                record = {"file": path.name, "part": part, "bar": bar.name, "kind": kind}
                try:
                    corrected = correct.replace_bars(score, change[0], part=part)
                    read_back = notes.decode(correct.bars_from_musicxml(corrected, bar.number, part=part)).measures[-1]
                    asked = notes.decode(change[0]).measures[-1]
                    record["as asked"] = _notes(read_back) == _notes(asked)
                    record |= differences(kept, signs_by_bar(corrected, part), bar.segments[0].index - 1, *change[1:])
                except UserError as error:
                    record["refused"] = re.sub(r"\d+[a-z]?", "N", str(error))
                except Exception as error:
                    record["crashed"] = f"{type(error).__name__}: {error}"
                yield record


def _notes(bar) -> list[tuple]:
    return sorted((event.staff, event.layer, event.onset, event.duration, event.pitch, event.grace, event.tied) for event in bar.events)


def summarise(records: list[dict]) -> None:
    for kind in KINDS:
        some = [record for record in records if record.get("kind") == kind]
        done = [record for record in some if "lost" in record]
        if not some:
            continue
        print(f"\n{kind}: {len(done)} bars corrected in {len({(record['file']) for record in done})} files, "
              f"{sum(not record['as asked'] for record in done)} of them not read back as asked")
        for reason, count in Counter(record.get("refused") or record.get("crashed") for record in some if "lost" not in record).most_common():
            print(f"  not corrected {count}: {reason}")
        rows: dict[str, Counter] = {}
        for record in done:
            for side in ("lost", "added", "its own"):
                for name, count in Counter(sign[1] for sign in record[side]).items():
                    rows.setdefault(name, Counter()).update({f"{side} bars": 1, side: count})
        print(f"  bars with nothing lost beside the changed note: {sum(not record['lost'] for record in done)}; its own signs too: {sum(not record['lost'] and not record['its own'] for record in done)}")
        for name, row in sorted(rows.items(), key=lambda found: (-found[1]["lost"], -found[1]["its own"])):
            print(f"  {name:28} lost {row['lost']:5} in {row['lost bars']:4} bars   added {row['added']:5} in {row['added bars']:4} bars   its own lost {row['its own']:4}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--kinds", default=",".join(KINDS))
    parser.add_argument("--bars", type=int, default=10)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    records = []
    for path in args.files:
        for record in check(path, args.kinds.split(","), args.bars):
            records.append(record)
            if args.out:
                with args.out.open("a") as out:
                    out.write(json.dumps(record) + "\n")
    summarise(records)


if __name__ == "__main__":
    main()
