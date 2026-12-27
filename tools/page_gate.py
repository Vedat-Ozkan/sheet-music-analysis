"""Draw a fixed list of public scores three ways and say which scores got worse: the gate before a change to the drawing is merged.

    python tools/page_gate.py BASE_REF [NEW_REF] [--short] [--jobs N] [--only TEXT] [--timeout SECONDS] [--out FILE.json] [--answers FOLDER]

Each score of tools/page_gate.tsv is drawn by the engraver alone, by the code of BASE_REF and by the working tree (or by the code of
NEW_REF), as a clean copy; some also with a stored analysis on them and as PDF pages. BASE_REF "bare" compares with the engraver alone.
Printed: every drawing that stopped or cannot be read; STANDING, all counts of the three versions over the scores all three drew, and whose
the faults of the worst scores are; every score that got worse and where; every score that got better; what is not counted and the known limits.
Ends with 1 when a score got worse, when a file of the list is not there, and when any drawing stops, runs out of time or cannot be read, in any
version, unless the list names the score as crashing the engraver (crashes=alone: the engraver alone; crashes=always: every version).
A new fault counts as worse also when another of its kind is repaired. The pages of a commit are kept in out/page_gate/ and not drawn twice.
--short takes the scores marked "short" (about a minute); --only takes the scores whose name holds TEXT.
--answers takes the counts for the engraver alone and for BASE_REF from FOLDER when an earlier run left them there with the same last commit of
engine/, of the measuring code and of the score, the same engraver version and the same line of the list; it draws the others, and the new side
always. All that it draws it leaves there, so that after a merge the counts of the merged branch are those of the base, unless the merge itself
mixed two changes of engine/. Nothing is taken or left for files with uncommitted changes; a drawing that stopped or ran out of time is never left.

Counted against the file, whose notes get a name before drawing:
  notes missing          notes of the file with no head on a page, or on a staff drawn hidden; off the page: a head drawn outside it
  rests and signs not seen   hidden rests, and the rests, clefs, key and time signatures and accents of a hidden staff, unless the file hides the staff:
                         staff-details print-object="no" holds until "yes", but never in a bar where the staff has notes to print
  notes at another moment  notes the engraver sets a 64th note or more from their moment in the file, which is the sum of the durations before them; where the parts state bars of unlike length, the written note values count, stretched so that all parts fill the same bar
  notes far beside their moment  heads that stand more than FAR_BESIDE heads right of the first head of the same moment on their staff, so that they look later
  notes read at another pitch, accidentals misread, notes read with another length   what a player reads off the page (tools/read_back.py)
  notes without a clef   notes with a pitch and no clef of a pitch before them on their line
  notes not read         notes with a head of an unknown shape, such as a harmonic's diamond: nothing is said about their length
  notes without a moment notes on the page that the engraver's list of moments does not have, grace notes left out
  beams missing, added   notes under no beam on the page that the file joins to another by its marks, at any level, or that stand side by side with
                         another marked note in one beat, but not two that both say "end" in a part with words; and notes beamed on the page whose
                         file has no beam mark
                         a beam goes on after a rest in another beat only when the file begins and ends it, and into the next bar only when it also
                         writes the ends of most beams of the part
  ties missing, added    notes that start a tie in the file and not on the page, and the reverse; notes the file itself does not print can start or end one
  ties left open         ties missing on the page whose end the file does not mark; often the same note follows at once and a player misses the tie
  ties to another note   a tie that ends neither on the note the file ends it on nor on the next note of its pitch in the part
                         a small note's tie must end on the note of its pitch at the same moment, if there is one, whether the file marks that end or not
  ties on one side       chords, or notes of one moment on a staff, whose two or more ties all bend the same way, where no second voice shares the staff
  slurs missing, added   slurs by the moment, staff and voice they start at; two with the same start and end count once; left open: no end in the file
                         a slur from a hidden note may start at a printed note of another voice at that moment on its staff
  slurs to another note  slurs that start where the file starts them and end elsewhere
  slurs unclear          starts and ends are joined by number and time; where an end could belong to two starts and not just one of them is of its voice
                         and staff, the slurs count neither as missing nor as added nor as ending elsewhere, whatever is drawn
                         a slur the file ties to a hidden rest is that of a note at the same moment on the same staff, if there is one
  slurs or ties drawn twice   the same line drawn again between the same two notes
  words missing, added   words, loudness signs and metronome marks, word by word and bar by bar, missing also when they begin outside the page;
                         a remark of more than LONG_REMARK letters below its staff may begin in the first bar of its line of music
  tempo missing          words that set the tempo, or a metronome mark; words turned: two words the file places side by side, printed the other way round
  signs missing, added   fermatas, accents, dots and bowings, breath marks, caesuras, trills, octave lines and hairpins, bar by bar
                         two equal loudness signs, words or hairpins of one staff and moment are two when one stands above the staff and one below
  pedal signs missing, added   "Ped.", stars and pedal lines, bar by bar; not those the file says are not printed (sign="no" without a line),
                               and none in a score read from a PDF or a photo;
                         a drawing with an analysis has none on purpose, so there all are missing, before and after
  bars missing, drawn twice, out of order   by the notes inside; a bar without any stands after the bar before it
  bar lines, endings, time signatures, tuplet numbers, tremolos, arpeggios, ornaments, syllables missing, added   read off the page by tools/read_signs.py:
                         what the sign says and where it stands: the bar; the staff of a time signature; the part and moment of an arpeggio; the note of
                         a tremolo, an ornament (turn, mordent, short trill) and a syllable, which must also stand under its note
Counted on the page alone:
  mark on mark           two loudness signs, words or hairpins of a line cover each other by more than a sixth of a staff space
  mark on music          one of them lies on a note, accidental, rest, stem or beam; past the edge: words that end outside the page
  words on words         two printed words that cover each other, on any two lines of the page: directions, tempo and loudness marks, chord symbols,
                         section letters, sung words, names, bar numbers, fingering; two marks of words count under mark on mark too
  tempo marks broken     note signs, "=", number and bracket of one tempo mark that stand on two lines of words
  lines of words too many   lines a remark takes beyond one more than it needs from one end of the line of music to the other; the file's own lines are kept
  words close together   two sung words side by side under one staff with less than CLOSE of the width of a space between them, line by
                         line; syllables of one word, which a hyphen joins, are left out; the engraver alone keeps them further apart
  pedal signs on pedal signs, on music, on slurs, on words, off the page   "Ped.", a star or a pedal line that covers another one; a note,
                         accidental, rest, stem or beam; a slur; a word, loudness sign or hairpin; or that reaches over the edge of the paper
  slur through           notes, stems, flags, accidentals, clefs, beams and other slurs a slur, dashed or not, runs through, more than 1.4 staff spaces
                         or a fifth of its length from its ends, by the bar where the slur begins; two slurs that cross count once; spike: a slur taller than 2.2 staff spaces and than 60% of the distance between its ends
  lines off the page     slurs, ties, hairpins, octave lines, beams, stems and staves with a point more than five staff spaces outside the page, or further
                         down than the tallest page the engraver is ever asked for
  slur end far from its note   a slur, not cut by a line end, with an end more than 3 staff spaces from the heads and stem of its own note
  slur steeper than its notes  one that rises more than 1.5 times the distance between its ends, and 1.5 times as steeply as its two notes
  rests on notes, signs on notes   a rest whose box lies on a note head; an accidental or clef whose box lies on a note head of its staff
  rests on stems and beams   rests with a stem in their box, or a beam over the left quarter of it, where a short beam to the next note does not reach
  beams on beams, signs on stems and beams   two beams that lie on each other; an accent, dot or bowing whose box lies on a stem or a beam
  beams far from their notes   beams with all their notes on one side, the nearest more than FAR_FROM_A_BEAM away
  line through           notes, stems, beams, accidentals, rests, marks and slurs that an octave line, a bracket, the wavy line of a trill or the dashes
                         after a word or syllable run through; not the syllables themselves, for which the drawing gives no width
  beam ends on nothing   beams with an end at which no stem and no rest stands
  stems beside their head   stems of a note printed without a head of its own, because it shares the head of another voice, that touch no head
  staves with only rests   staves drawn on a line on which they hold no note
  lines too full         lines whose bars would need more than FULL times the width they got; half empty: under HALF, though the
                         first bar of the next line would fit too; the last line apart
  pages with an empty foot   for the PDF: pages, the last apart, whose lowest staff ends above FOOT of the height of the paper
  labels on something    for a score drawn with its analysis: labels of ours that touch the music or each other
  pages, seconds         seconds of processor time are listed, not judged: kept pages carry the seconds of the day they were drawn
Not seen at all: how far an ending, an arpeggio or a glissando reaches, glissandos themselves, the segno and coda signs, dashed and dotted bar lines,
the bracket of a tuplet, an accidental over an ornament, which verse a syllable belongs to and the lines and hyphens after it, the length of rests, stems,
fingering, chord symbols, bar numbers, part names, the place of our labels, and anything that is only ugly.
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from itertools import accumulate, combinations, product
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "tools")]
from drawn_notes_check import MEI, XML_ID, heads_on, numbered_notes, paper, timed, where  # noqa: E402
from read_signs import bars_of, differences, first_notes, places_of, signs_in_the_file, signs_on_the_pages, staves_of  # noqa: E402
from read_back import GLYPH, S, SHORTER, groups, kind, misread, name as id_of, read, unread, without_a_clef, without_the_hidden  # noqa: E402

KEPT = HERE / "out/page_gate"
LIST = HERE / "tools/page_gate.tsv"
MEASURED_BY = ("tools/page_gate.py", "tools/drawn_notes_check.py", "tools/read_signs.py", "tools/read_back.py", "tools/engraving_check.py")
CRASHED = "the program was stopped by signal"
LEFT_OUT = {
    "a typed \"Ped.\" or \"Pedal\" alone": "taken for the pedal sign, which only clean copies have (log entry 457)",
    "title lines": "a word line that repeats the work's title, its number or a person's name, or reads \"Movement 2\": no drawing of ours has the title (entry 347)",
    "the letter T of a playback tempo": "typed by the transcriber for playback, not printed (entry 336)",
    "a chord written without a stem that repeats a chord of the other staff, of the same length and under a beam": "drawn once, under the beam (entries 23 and 383); the ties of the chord kept are counted",
}
LIMITS = {
    "a direction in the first bar that quotes the number of the work": "taken for a title line",
    "a line the file writes twice on one beat and side of a staff": "one print of it is enough",
    "a slur whose partner the file leaves in doubt": "counted as unclear, the same number for every version, and not compared with the page",
    "a slur on a rest the file hides": "looked for at the note of the same moment and staff, as the drawing does",
    "a sharp or flat the file left out under a percussion clef set by mistake": "drawn (entry 462), and so counted under accidentals misread",
    "a word or sign lost and the same one too many in the same bar": "cancel out; accents, dots and bowings only when they stand on one beat",
    "PDF pages": "judged against the base, not listed score by score under STANDING",
}
LOST = ("notes missing", "bars missing", "rests and signs not seen", "notes off the page", "notes without a moment", "notes without a clef", "notes not read", "tempo missing")
PEDAL = re.compile(r"Ped\.?|Pedal")
PED, STAR, PEDAL_LINE = "Ped.", "star", "pedal line"
PEDAL_GLYPHS = {"E650": (PED, 695, 514), "E655": (STAR, 431, 418)}
NOTE_SIGNS = r"[\ue000-\uf8ff](?:\s*[\ue000-\uf8ff])*"
TEMPO_MARK = re.compile(rf"(?:\(\s*)?(?:{NOTE_SIGNS}\s*)?(?:=\s*(?:{NOTE_SIGNS}\s*|(?:[^\s\d=()]+\s+)?\d+(?:\s*[-–]\s*\d+|\s+al?\s+\d+)*))+(?:\s*\))?")
WRITTEN = re.compile(r"[^\W\d_]+|=\s*\d*")
IN_TWO_PIECES = {"mouvt", "ritard"}
ON_THE_NOTE = ("up-bow", "down-bow", "harmonic", "open", "open-string", "stopped", "snap-pizzicato", "double-tongue", "triple-tongue", "heel", "toe", "fingernails")
SIGNS = {"fermata": "fermata", "breath-mark": "breath", "caesura": "caesura", "trill-mark": "trill"} | dict.fromkeys(ON_THE_NOTE, "artic")
ORNAMENTS_BY_ANOTHER_NAME = {"ornamentTrill": ["trill"], "ornamentTurn": [], "ornamentShortTrill": []}
DRAWN_SIGNS = {*SIGNS.values(), "octave"}
JOINS_ON, JOINS_BACK = {"begin", "continue"}, {"continue", "end"}
WORDS = {"dir", "tempo", "dynam", "reh"}
RESTS = {"rest", "mRest", "multiRest"}
LONGEST_SLUR, LONG_REMARK = 8, 40
IN_A_STAFF = RESTS | {"clef", "keySig", "meterSig", "artic", "fermata"}
MARKS = {"dynam", "dir", "tempo", "hairpin", "harm", "reh"}
PRINTED_WORDS = MARKS - {"hairpin"} | {"syl", "label", "labelAbbr", "mNum", "fing"}
MUSIC = {"note", "accid", "rest", "stem"}
COVERED, NEAR_ITS_END, TALL, SPIKE, CLOSE = 30, 250, 400, 0.6, 0.6
FAR_FROM_ITS_NOTE, FAR_FROM_A_BEAM, STEEP = 540, 1080, 1.5
LINES = {"slur", "tie", "hairpin", "octave", "beam", "stem", "staff"}
OFF_THE_PAGE, TALLEST_PAGE, LONGEST_CURVE = 900, 600_000, 200_000
TOUCHING, OVERLAP, HEAD_WIDTH, HALF_HEAD, A_HEAD = 0.15, 10, 295, 125, 100
POINT = re.compile(r"(-?\d+(?:\.\d+)?)[ ,](-?\d+(?:\.\d+)?)")
LEVEL = re.compile(r"M([-\d.]+)[ ,]([-\d.]+) L([-\d.]+)[ ,]\2$")
HEAD = re.compile(r"translate\(([-\d.]+), ?([-\d.]+)\) scale\(([\d.]+)")
QUARTERS = {"breve": 8, "whole": 4, "half": 2} | {name: 0.5 ** place for place, name in enumerate(SHORTER)}
FULL, HALF, APART, A_64TH, MIDDLE_OF_THE_STAFF = 1.15, 0.6, 12, 1 / 16, -20
FOOT = 0.7
FAR_BESIDE = 2


def tokens(text: str) -> list[str]:
    return ["".join(written.split()) for written in WRITTEN.findall(text)]


def size(count: list | float) -> float:
    return len(count) if isinstance(count, list) else count


def places_asked(score: bytes, first: int, last: int) -> tuple[int, int]:
    numbers = [bar.get("number", "") for bar in ET.fromstring(score).find("part").findall("measure")]
    asked = [place for place, number in enumerate(numbers) if number.isdigit() and first <= int(number) <= last]
    return asked[0], asked[-1]


def cut(score: bytes, notes: dict[str, dict], wanted) -> tuple[bytes, dict[str, dict]]:
    root = ET.fromstring(score)
    for part in root.findall("part"):
        running = {}
        for place, bar in enumerate(part.findall("measure")):
            if not wanted(place, bar.get("number", "")):
                running |= {(sign.tag, sign.get("number")): sign for change in bar.findall("attributes") for sign in change}
                part.remove(bar)
            elif running:
                begins = bar.find("attributes")
                opening = ET.Element("attributes")
                opening.extend(sign for (tag, _), sign in running.items() if begins is None or begins.find(tag) is None)
                bar.insert(0, opening)
                running = {}
    left = {note.get("id") for note in root.iter("note")}
    return ET.tostring(root, encoding="utf-8"), {name: note for name, note in notes.items() if name in left}


def spot(note: dict) -> tuple:
    return (*where(note), "grace" in note["traits"])


def placed(word: ET.Element, side: str) -> float | None:
    given = [float(word.get(f"{kind}-{side}")) for kind in ("default", "relative") if word.get(f"{kind}-{side}")]
    return sum(given) if given else None


def hidden_in_the_file(part: ET.Element, printed: dict[str, dict]) -> set[str]:
    staves = {note.findtext("staff", "1") for note in part.iter("note")}
    hidden, names = set(), set()
    for bar in part.findall("measure"):
        for details in bar.iterfind("attributes/staff-details[@print-object]"):
            named = {details.get("number")} if details.get("number") else staves
            hidden = hidden | named if details.get("print-object") == "no" else hidden - named
        on_staff = {note.get("id"): note.findtext("staff", "1") for note in bar.findall("note")}
        sounding = {staff for name, staff in on_staff.items() if name in printed}
        names |= {name for name, staff in on_staff.items() if staff in hidden - sounding}
    return names


def beat_of(time: ET.Element) -> float:
    unit = 4 / int(re.search(r"\d+", time.findtext("beat-type"))[0])
    count = sum(map(int, re.findall(r"\d+", time.findtext("beats"))))
    return 3 * unit if unit < 1 and count > 3 and count % 3 == 0 else min(1, unit)


def chords_of(part: ET.Element) -> list[dict]:
    chords, quarter, beat, sung = [], 1.0, 1.0, part.find("measure/note/lyric") is not None
    for place, _, element, at, length in timed(part):
        quarter = float(element.findtext("divisions") or quarter)
        beat = beat_of(element.find("time")) if element.find("time/beat-type") is not None else beat
        if element.tag != "note":
            continue
        if element.find("chord") is not None and chords:
            chords[-1]["names"].append(element.get("id"))
            chords[-1]["hidden"] &= element.get("print-object") == "no"
            continue
        grace = element.find("grace") is not None
        chords.append({"names": [element.get("id")], "voice": (element.findtext("voice", "1"), grace), "rest": element.find("rest") is not None, "sung": sung, "hidden": element.get("print-object") == "no",
                       "marks": {beam.get("number", "1"): beam.text for beam in element.findall("beam") if beam.text in JOINS_ON | JOINS_BACK},
                       "begins": (place, grace, round(at, 6)), "until": (place, grace, round(at + length, 6)), "beat": (place, round(at / quarter / beat, 6) // 1)})
    return chords


def within_whole_beams(voice: list[dict], over_bar_lines: bool) -> set[tuple[str, str]]:
    pairs, begun = set(), []
    for chord in voice:
        mark = chord["marks"].get("1")
        if mark == "begin" or not mark and not chord["rest"] or begun and not over_bar_lines and chord["begins"][0] != begun[0]["begins"][0]:
            begun = []
        if mark == "begin" or mark and begun:
            begun.append(chord)
        if mark == "end":
            names = [one["names"][0] for one in begun if not one["rest"]]
            pairs |= set(zip(names, names[1:]))
            begun = []
    return pairs


def joined_by_beams(chords: list[dict]) -> set[str]:
    outer = Counter(chord["marks"].get("1") for chord in chords)
    ends_are_written = 2 * outer["end"] > outer["begin"]
    voices, beginning, joined = defaultdict(list), defaultdict(list), set()
    for chord in chords:
        voices[chord["voice"]].append(chord)
        if not chord["rest"]:
            beginning[chord["begins"]].append(chord)
    for voice in voices.values():
        whole = within_whole_beams(voice, ends_are_written)
        for number, one in enumerate(voice):
            following = next((other for other in voice[number + 1:] if not other["rest"]), None)
            if following and (one["names"][0], following["names"][0]) not in whole:
                after_a_rest = voice[number + 1] is not following
                if one["begins"][0] != following["begins"][0] or after_a_rest and one["beat"] != following["beat"]:
                    following = None
            for other in [following, *beginning[one["until"]]] if one["marks"] else []:
                if not other or other is one:
                    continue
                marked = any(one["marks"][level] in JOINS_ON and other["marks"].get(level) in JOINS_BACK for level in one["marks"])
                side_by_side = other is following and other["marks"] and one["until"] == other["begins"] and one["beat"] == other["beat"]
                side_by_side = side_by_side and not (one["sung"] and one["marks"].get("1") == other["marks"].get("1") == "end")
                if (marked or side_by_side) and not one["hidden"] and not other["hidden"]:
                    joined |= {*one["names"], *other["names"]}
                if marked and other is following:
                    break
    return joined


def heads_of(chords: list[dict], printed: dict[str, dict]) -> dict[str, str]:
    drawn_for, twin = {}, {}
    for chord in chords:
        for name in chord["names"]:
            if name in printed and (other := drawn_for.setdefault(spot(printed[name]), chord["names"][0])) != chord["names"][0]:
                twin[chord["names"][0]] = twin.get(other, other)
    return {name: twin.get(chord["names"][0], chord["names"][0]) for chord in chords for name in chord["names"]}


def notes_at_hidden_rests(part: ET.Element, heads: dict[str, str]) -> dict[str, str]:
    notes = [((place, at, note.findtext("staff", "1")), note) for place, _, note, at, _ in timed(part) if note.tag == "note" and note.find("grace") is None]
    heard = {spot: heads[note.get("id")] for spot, note in notes if note.find("rest") is None and note.get("print-object") != "no"}
    return {note.get("id"): heard[spot] for spot, note in notes if note.find("rest") is not None and note.get("print-object") == "no" and spot in heard}


def rests_and_unprinted(part: ET.Element, printed: dict[str, dict]) -> dict[str, dict]:
    return {note.get("id"): {"part": part.get("id"), "bar": bar.get("number"), "at": at, "staff": note.findtext("staff", "1"), "voice": note.findtext("voice", "1"),
                             "pitch": "".join(child.text or "" for tag in ("pitch", "unpitched") for child in note.iterfind(f"{tag}/*")),
                             "traits": ["grace"] if note.find("grace") is not None else []}
            for _, bar, note, at, _ in timed(part) if note.tag == "note" and note.get("id") not in printed}


def slurs_of(part: ET.Element) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    moments = defaultdict(list)
    for place, _, note, at, _ in timed(part):
        if note.tag == "note":
            moments[place, at] += [(slur.get("type"), {"name": note.get("id"), "bar": place, "number": slur.get("number", "1"), "staff": note.findtext("staff", "1"), "voice": note.findtext("voice", "1")})
                                   for slur in note.iterfind("notations/slur") if slur.get("type") in ("start", "stop")]
    waiting, joined, unclear = [], [], []
    for moment in sorted(moments):
        begun = []
        for sort, mark in moments[moment]:
            if sort == "start":
                begun.append(mark)
                continue
            here = [start for start in begun if start["number"] == mark["number"] and start["voice"] == mark["voice"] and start["name"] != mark["name"]]
            open_yet = [start for start in waiting if start["number"] == mark["number"] and mark["bar"] - start["bar"] <= LONGEST_SLUR] + here
            own = [start for start in open_yet if start["staff"] == mark["staff"] and start["voice"] == mark["voice"]]
            could_be = own if len(own) == 1 and own[0] not in unclear else open_yet
            if not could_be:
                continue
            if len(could_be) == 1 and could_be[0] not in unclear:
                joined.append((could_be[0]["name"], mark["name"]))
            else:
                unclear += [start for start in could_be if start not in unclear]
            start = max(reversed(could_be), key=lambda start: start["voice"] == mark["voice"])
            (begun if start in begun else waiting).remove(start)
        waiting += begun
    return joined, [start["name"] for start in waiting if start not in unclear], [start["name"] for start in unclear]


def ties_of(part: ET.Element, notes: dict[str, dict]) -> tuple[dict[tuple, set[tuple]], set[tuple]]:
    of_pitch, ties, ended, starting = defaultdict(list), {}, set(), set()
    for order, (place, _, element, at, _) in enumerate(timed(part)):
        if element.tag == "note":
            marks = {tie.get("type") for tie in [*element.findall("tie"), *element.iterfind("notations/tied")]}
            note = notes[element.get("id")]
            of_pitch[note["pitch"]].append(((place, at, order), note, bool(marks & {"start", "continue"}), bool(marks & {"stop", "continue"})))
    for same in of_pitch.values():
        same.sort(key=lambda sounding: sounding[0])
        waiting = []
        for (place, *_), note, starts, stops in same:
            if stops and (within_reach := [other for bar, other in waiting if place - bar <= 1]):
                first = next((other for other in reversed(within_reach) if all(other[line] == note[line] for line in ("staff", "voice"))), within_reach[-1])
                waiting = [(bar, other) for bar, other in waiting if other is not first]
                ended.add(spot(first))
            if starts:
                waiting.append((place, note))
        for number, (moment, note, starts, _) in enumerate(same):
            if not starts:
                continue
            following = [other for _, other, _, _ in same[number + 1:number + 2]]
            at_once = [other for then, other, _, _ in same[number + 1:number + 2] if "grace" in note["traits"] and then[:2] == moment[:2]]
            ends = at_once or [other for _, other, _, stops in same[number + 1:] if stops]
            own = [other for other in ends if all(other[line] == note[line] for line in ("staff", "voice"))]
            ties.setdefault(spot(note), set()).update(map(spot, [*following, *(own or ends)[:1]]))
            starting.add(spot(note))
            if at_once:
                ended.add(spot(note))
    return ties, starting - ended


def side_of(direction: ET.Element) -> str | None:
    heights = [height for sign in direction.iterfind("direction-type/*") if (height := placed(sign, "y")) is not None]
    return direction.get("placement") or (heights and ("above" if heights[0] > MIDDLE_OF_THE_STAFF else "below") or None)


def lines_of(direction: ET.Element) -> list[tuple[str, float | None, float | None]]:
    found, before = [], ""
    for word in direction.iterfind("direction-type/*"):
        if word.tag not in ("words", "dynamics", "rehearsal", "metronome") or word.get("print-object") == "no":
            continue
        written = word.text or ""
        if word.tag == "dynamics":
            written = " ".join(sign.text or sign.tag for sign in word)
        if word.tag == "metronome":
            written = f"= {word.findtext('per-minute', '')}" if word.find("per-minute") is not None or len(word.findall("beat-unit")) > 1 else ""
        x, y = placed(word, "x"), placed(word, "y")
        if tokens(before)[-1:] and written and "".join([*tokens(before)[-1:], *tokens(written)[:1]]).lower() in IN_TWO_PIECES:
            found[-1] = (f"{found[-1][0]}{' '.join(written.split())}", *found[-1][1:])
        else:
            found.append((" ".join(written.split()), x, y))
        before = written if word.tag == "words" else ""
    return found


def words_of(part: ET.Element, names: set[str]) -> dict[str, list]:
    found, said, walk = {"words": [], "need not be there": [], "tempos": []}, set(), list(timed(part))
    for (place, bar, element, at, _), (_, next_bar, following, _, _) in zip(walk, [*walk[1:], *walk[-1:]]):
        if element.tag != "direction":
            continue
        written, beat = [], (place, element.findtext("staff", "1"), at + float(element.findtext("offset") or 0), side_of(element))
        for word in lines_of(element):
            (written if (*beat, word[0]) not in said else found["need not be there"]).append((bar.get("number"), *word))
        said |= {(*beat, text) for _, text, _, _ in written}
        line = " ".join(text for _, text, _, _ in written if not text.startswith("="))
        timed_here = element.find("sound[@tempo]") is not None or element.find("direction-type/metronome") is not None or \
            next_bar is bar and following.tag == "sound" and following.get("tempo") is not None or re.search(r"=\s*\d", line)
        titled = re.fullmatch(r"Movement [IVX\d]+", line) or any(name == line or place == 0 and len(name.split()) > 1 and name in line for name in names)
        if PEDAL.fullmatch(line) or titled or line in ("T", "t") and timed_here:
            found["need not be there"] += [word for word in written if not word[1].startswith("=")]
            written = [word for word in written if word[1].startswith("=")]
        found["words"] += [word for word in written if tokens(word[1])]
        if timed_here and any(element.find(f"direction-type/{tag}") is not None for tag in ("words", "metronome")):
            found["tempos"] += [(bar.get("number"), tokens(piece)) for piece in re.split(r"(=\s*\d*)", " ".join(text for _, text, _, _ in written)) if tokens(piece)]
    return found


def read_from_paper(root: ET.Element) -> bool:
    return any((software.text or "").startswith(("Audiveris", "homr")) for software in root.iter("software"))


def pedal_signs_of(part: ET.Element) -> list[tuple[str, str]]:
    asked = {}
    for place, bar, element, at, _ in timed(part):
        for pedal in element.iterfind("direction-type/pedal") if element.tag == "direction" else ():
            sort, line, sign = pedal.get("type"), pedal.get("line") == "yes", pedal.get("sign")
            begins, ends = sort in ("start", "resume", "change"), sort in ("stop", "change")
            if pedal.get("color") in ("#00000000", "#FFFFFF"):
                continue
            printed = [PEDAL_LINE] * (line and begins) + [PED] * (begins and (sign == "yes" if line else sign != "no")) + [STAR] * (ends and not line and sign != "no")
            asked |= {(place, at + float(element.findtext("offset") or 0), what): (bar.get("number"), what) for what in printed}
    return list(asked.values())


def pedal_boxes(group: ET.Element) -> list[tuple[str, tuple[float, float, float, float]]]:
    found = []
    for glyph in group.iter(f"{S}use"):
        (x, y, scale), (what, width, height) = map(float, HEAD.search(glyph.get("transform")).groups()), PEDAL_GLYPHS[glyph.get(GLYPH)[1:5]]
        found.append((what, (x, y - height * scale, x + width * scale, y)))
    for rect in group.findall(f"{S}rect"):
        x, y, width, height = (float(rect.get(side)) for side in ("x", "y", "width", "height"))
        found.append((PEDAL_LINE, (x, y, x + width, y + height)))
    return found


def lies_on(one: tuple[float, float, float, float], other: tuple[float, float, float, float]) -> bool:
    return all(min(one[side + 2], other[side + 2]) - max(one[side], other[side]) > min(COVERED, (one[side + 2] - one[side]) / 2, (other[side + 2] - other[side]) / 2)
               for side in (0, 1))


def signs_on(element: ET.Element) -> list[str]:
    marks, ornaments = [], []
    for mark in element.iterfind("notations/articulations/*"):
        if mark.get("smufl") in ORNAMENTS_BY_ANOTHER_NAME:
            ornaments += ORNAMENTS_BY_ANOTHER_NAME[mark.get("smufl")]
        elif mark.tag not in SIGNS:
            marks.append(mark.tag)
    return [SIGNS[sign.tag] for sign in element.iter() if sign.tag in SIGNS] + ornaments + ["artic"] * (len(marks) + marks.count("detached-legato"))


def phrase(file: dict, name: str | None) -> tuple | None:
    if name not in file["heads"]:
        return ("", "?", name) if name else None
    note = file["notes"][file["heads"][name]]
    return (*where(note)[:3], note["staff"], note["voice"])


def letters(text: str) -> str:
    return re.sub(r"[\W_]", "", text)


def remarks_of(root: ET.Element) -> tuple[dict[str, list[str]], dict[str, set[str]]]:
    lines, bars = {}, defaultdict(set)
    for bar in root.iter("measure"):
        for direction in bar.iter("direction"):
            text = "".join(word.text or "" for kind in direction.iterfind("direction-type") for word in [*kind.findall("words"), *kind.iterfind("metronome/per-minute")])
            lines[letters(text)] = [line for line in map(letters, text.split("\n")) if line]
            bars[letters(text)].add(bar.get("number"))
    return lines, bars


def in_the_file(score: bytes, printed: dict[str, dict]) -> dict:
    root = ET.fromstring(score)
    for note in root.iter("note"):
        for hidden in note.findall("notations[@print-object='no']"):
            note.remove(hidden)
    names = {" ".join(name.text.split()) for tag in ("work/work-title", "work/work-number", "identification/creator") for name in root.iterfind(tag) if name.text and name.text.strip()}
    file = {"notes": {**printed}, "heads": {}, "ties": {}, "ties left open": set(), "beamed": set(), "marked with a beam": set(), "hidden": set(),
            "joined by slurs": set(), "slurs from hidden notes": set(), "slurs left open": Counter(), "slurs unclear": Counter(), "signs": Counter(), "signs written twice": Counter(), "words": [], "need not be there": [], "tempos": [],
            "pedal signs": Counter(sign for part in root.findall("part") for sign in pedal_signs_of(part) if not read_from_paper(root)), "shaping": signs_in_the_file(root, printed), "staves": staves_of(root),
            "places": {note.get("id"): place for part in root.findall("part") for place, bar in enumerate(part.findall("measure")) for note in bar.findall("note")},
            "root": root, **dict(zip(("lines of remarks", "bars of remarks"), remarks_of(root))),
            "numbers": [bar.get("number") for bar in max(root.findall("part"), key=len).findall("measure")]}
    for part in root.findall("part"):
        file["notes"] |= rests_and_unprinted(part, printed)
        chords, hairpins = chords_of(part), Counter()
        file["heads"] |= heads_of(chords, printed)
        file["heads"] |= notes_at_hidden_rests(part, file["heads"])
        file["beamed"] |= joined_by_beams(chords) & printed.keys()
        file["marked with a beam"] |= {name for chord in chords if chord["marks"] for name in chord["names"]}
        file["hidden"] |= hidden_in_the_file(part, printed)
        joined, left_open, unclear = slurs_of(part)
        file["joined by slurs"] |= {(phrase(file, start), phrase(file, end)) for start, end in joined}
        file["slurs left open"].update({phrase(file, start) for start in left_open})
        file["slurs unclear"].update(phrase(file, start) for start in unclear)
        file["slurs from hidden notes"] |= {phrase(file, start) for start, _ in joined if start not in printed}
        ties, without_an_end = ties_of(part, file["notes"])
        file["ties"] |= ties
        file["ties left open"] |= without_an_end
        for name, found in words_of(part, names).items():
            file[name] += found
        bars, ends = part.findall("measure"), defaultdict(float)
        for place, _, element, at, length in timed(part):
            ends[place] = max(ends[place], at + length if element.tag == "note" and element.find("rest") is None else 0)
        for place, bar, element, at, _ in timed(part):
            file["signs"].update((bar.get("number"), sign, at if sign == "artic" else None) for sign in signs_on(element))
            before_the_next = at + float(element.findtext("offset") or 0) >= ends[place] and place + 1 < len(bars)
            file["signs"].update(((bars[place + 1] if before_the_next else bar).get("number"), "octave", None)
                                 for line in element.iterfind("direction-type/octave-shift") if line.get("type") in ("up", "down"))
            hairpins.update((bar.get("number"), place, element.findtext("staff", "1"), at + float(element.findtext("offset") or 0), side_of(element), wedge.get("type"))
                            for wedge in element.iterfind("direction-type/wedge") if wedge.get("type") in ("crescendo", "diminuendo"))
        file["signs"].update((number, "hairpin", None) for number, *_ in hairpins)
        file["signs written twice"].update((number, "hairpin", None) for number, *_ in (hairpins - Counter(set(hairpins))).elements())
    return file


def off_the_paper(page: ET.Element) -> set[str]:
    left, top, right, bottom = paper(page)
    begins = {group.get("id"): [(float(text.get("x")), float(text.get("y"))) for text in group.iter(f"{S}text") if text.get("x") and text.get("y")]
              for group in page.iter(f"{S}g") if kind(group) in WORDS}
    return {name for name, places in begins.items() if places and not any(left <= x <= right and top <= y <= bottom for x, y in places)}


def not_seen(pages: list[ET.Element], hidden_by_the_file: set[str], numbers: dict[str, str]) -> list[str]:
    found = []
    for bar in (bar for page in pages for bar in groups(page, "measure")):
        for staff in (staff for staff in bar if kind(staff) == "staff"):
            inside = [group for group in staff.iter(f"{S}g") if kind(group)]
            if staff.get("visibility") != "hidden":
                unseen = [group for group in inside if kind(group) in RESTS and group.get("visibility") == "hidden"]
            else:
                unseen = [group for group in inside if kind(group) in IN_A_STAFF] if not hidden_by_the_file & {group.get("id") for group in inside} else []
            found += [f"bar {numbers[id_of(bar)]} {kind(group)}" for group in unseen]
    return found


def printed_text(element: ET.Element) -> str:
    texts = [" " if element.tag == f"{MEI}lb" else element.text, *(text for child in element for text in (printed_text(child), child.tail))]
    return "".join(text for text in texts if text and (text.strip() or "\n" not in text))


def on_the_page(root: ET.Element, pages: list[ET.Element], file: dict, numbers: dict[str, str]) -> dict:
    drawn = {group.get("id") for page in pages for group in page.iter(f"{S}g") if kind(group) and len(group)} - set().union(*map(off_the_paper, pages))
    first_of = first_notes(root)
    notes, page = file["notes"], {"ties": set(), "words": [], "signs": Counter(), "pedal signs": Counter()}
    pedals = defaultdict(set)
    for group in (group for page in pages for group in groups(page, "pedal")):
        pedals[id_of(group)] |= {(what, number if what != PEDAL_LINE else 0) for number, (what, _) in enumerate(pedal_boxes(group))}
    slurs, curves, on = set(), Counter(), {sign: holder.get(XML_ID) for holder in root.iter() if holder.tag in (f"{MEI}note", f"{MEI}chord") for sign in holder.findall(f"{MEI}artic")}
    lines = {line[0]: line for system in (system for page in pages for system in groups(page, "system")) if (line := [numbers[id_of(bar)] for bar in groups(system, "measure")])}
    for bar in root.iter(f"{MEI}measure"):
        for element in bar.iter():
            tag = element.tag.removeprefix(MEI)
            if element.get(XML_ID) not in drawn or element.get("type") == "analysis-room":
                continue
            first, last = ((element.get(end) or "").lstrip("#") for end in ("startid", "endid"))
            start = first_of.get(first, first)
            number = notes[start]["bar"] if start in notes else numbers[bar.get(XML_ID)]
            if tag in ("tie", "slur"):
                curves[tag, first, last, number] += 1
            if tag == "tie":
                page["ties"].add((spot(notes[first]) if first in notes else ("", "?", 0, first), spot(notes[last]) if last in notes else None))
            elif tag == "slur":
                slurs.add((phrase(file, start), phrase(file, first_of.get(last, last))))
            elif tag == "pedal":
                page["pedal signs"].update((number, what) for what, _ in pedals[element.get(XML_ID)])
            elif tag == "hairpin":
                page["signs"][number, tag, None] += 1
            elif tag in WORDS:
                text = " ".join(printed_text(element).split())
                own = file["bars of remarks"].get(letters(text), set()) & set(lines.get(number, [])) if len(text) > LONG_REMARK and element.get("place") == "below" else set()
                page["words"].append((number if number in own else min(own, default=number), text))
            elif tag == "artic":
                holder = first_of.get(on.get(element), on.get(element))
                page["signs"][number, tag, notes[holder]["at"] if holder in notes else None] += len(element.get("artic").split())
            elif tag in DRAWN_SIGNS:
                page["signs"][number, tag, None] += 1
    return page | {"joined by slurs": slurs, "drawn twice": [f"bar {number} {tag}" for tag, _, _, number in (curves - Counter(set(curves))).elements()]}


def far_beside_their_moment(pages: list[ET.Element], notes: dict[str, dict]) -> list[str]:
    found = []
    for staff in (staff for page in pages for bar in groups(page, "measure") for staff in bar if kind(staff) == "staff"):
        together = defaultdict(list)
        for group in groups(staff, "note"):
            note = notes.get(id_of(group))
            if note and "grace" not in note["traits"]:
                together[note["bar"], note["moment"]] += [(left, right - left) for left, _, right, _ in heads(group)]
        found += [f"bar {bar}" for (bar, _), places in together.items() for left, width in places if left - min(places)[0] > FAR_BESIDE * width]
    return found


def ties_on_one_side(root: ET.Element, pages: list[ET.Element], notes: dict[str, dict]) -> list[str]:
    chords, voices, below = defaultdict(list), defaultdict(set), {}
    for note in notes.values():
        voices[note["part"], note["bar"], note["staff"]].add(note["voice"])
    for tie in (group for page in pages for group in page.iter(f"{S}g") if kind(group) == "tie"):
        if line := curve(tie):
            below.setdefault(tie.get("id"), line[len(line) // 2][1] > (line[0][1] + line[-1][1]) / 2)
    for tie in root.iter(f"{MEI}tie"):
        note = notes.get((tie.get("startid") or "").lstrip("#"))
        if note and tie.get(XML_ID) in below and len(voices[note["part"], note["bar"], note["staff"]]) == 1:
            chords[(*spot(note)[:3], note["staff"], spot(note)[-1])].append(below[tie.get(XML_ID)])
    return [f"bar {chord[1]}" for chord, sides in chords.items() if len(sides) > 1 and len(set(sides)) == 1]


def loaded(text: str, options: dict, failure: str):
    from engine import render

    toolkit = render.local_toolkit()
    toolkit.setOptions({**render.VEROVIO_OPTIONS, **options})
    if not toolkit.loadData(text):
        raise ValueError(failure)
    return toolkit


def moments(mei: str) -> dict[str, float]:
    root = ET.fromstring(mei)
    for parent in list(root.iter()):
        for child in [child for child in parent if child.tag == f"{MEI}arpeg" or child.get("grace")]:
            parent.remove(child)
    section, bars, found = root.find(f".//{MEI}score/{MEI}section"), list(root.iter(f"{MEI}measure")), {}
    if section is None:
        raise ValueError("the engraver could not read the drawn file to time its notes")
    ET.register_namespace("", MEI[1:-1])
    for bar in bars:
        section[:] = [bar]
        toolkit = loaded(ET.tostring(root, encoding="unicode"), {"breaks": "none"}, "the engraver could not read the drawn file to time its notes")
        for moment in toolkit.renderToTimemap():
            for name in moment.get("on", []):
                found.setdefault(name, moment["qstamp"])
    ET.register_namespace("", S[1:-1])
    return found


def lost_and_new_slurs(file: dict, starts: Counter, drawn: Counter) -> tuple[Counter, Counter]:
    lost, new = starts - drawn, drawn - starts - file["slurs left open"] - file["slurs unclear"]
    for start in [start for start in lost.elements() if start in file["slurs from hidden notes"]]:
        on_the_printed_head = next((other for other in new if other[:-1] == start[:-1]), None)
        if on_the_printed_head:
            lost -= Counter([start])
            new -= Counter([on_the_printed_head])
    return lost, new


def inventory(file: dict, root: ET.Element, svgs: list[ET.Element], engraved: dict[str, float], notes: dict[str, dict]) -> dict:
    numbers = {bar.get(XML_ID): next((file["notes"][name]["bar"] for element in bar.iter() if (name := element.get(XML_ID)) in file["notes"]), bar.get("n")) for bar in root.iter(f"{MEI}measure")}
    unseen = not_seen(svgs, file["hidden"], numbers)
    pages = [without_the_hidden(page) for page in svgs]
    page, seen = on_the_page(root, pages, file, numbers), read(root, pages)
    starts, drawn = (Counter(start for start, _ in side["joined by slurs"]) for side in (file, page))
    heads = {name: inside for svg in pages for name, inside in heads_on(svg).items()}
    twins = Counter(spot(notes[name]) for name in heads if name in notes)
    bar = {name: f"bar {note['bar']}" for name, note in notes.items()}
    started = {start for start, _ in page["ties"]}
    slurs_lost, slurs_new = lost_and_new_slurs(file, starts, drawn)
    found = {"notes": len(notes), "notes missing": [bar[name] for name in notes if name not in heads and not twins[spot(notes[name])]],
             "rests and signs not seen": unseen,
             "notes off the page": [bar[name] for name, inside in heads.items() if not inside and name in notes],
             "notes at another moment": [bar[name] for name, note in notes.items() if name in heads and name in engraved and abs(engraved[name] - note["moment"]) >= A_64TH],
             "notes without a moment": [bar[name] for name in heads if name in notes and name not in engraved and "grace" not in notes[name]["traits"]],
             "notes without a clef": [bar[name] for name in heads if name in notes and without_a_clef(notes[name], seen.get(name))],
             "notes not read": [bar[name] for name in heads if name in notes and unread(seen.get(name))],
             "notes drawn once for two": [bar[name] for name in notes if name not in heads and twins[spot(notes[name])]],
             "beams missing": [bar[name] for name in file["beamed"] if name in heads and not seen.get(name, {}).get("beamed")],
             "beams added": [bar[name] for name in seen if seen[name]["beamed"] and name in notes and name not in file["marked with a beam"]],
             "ties missing": [f"bar {start[1]} {start[3]}" for start in file["ties"].keys() - file["ties left open"] if twins[start] and start not in started],
             "ties left open": [f"bar {start[1]} {start[3]}" for start in file["ties left open"] if twins[start] and start not in started],
             "ties added": [f"bar {start[1]} {start[3]}" for start in started if start not in file["ties"]],
             "ties to another note": [f"bar {start[1]} {start[3]}" for start, ends in file["ties"].items()
                                      if ends and start in started and not any((start, end) in page["ties"] for end in ends)],
             "slurs missing": [f"bar {start[1]}" for start in slurs_lost.elements()],
             "slurs to another note": [f"bar {start[1]}" for start in (Counter(start for start, _ in file["joined by slurs"] - page["joined by slurs"]) - (starts - drawn)).elements()],
             "slurs left open": [f"bar {start[1]}" for start in (file["slurs left open"] - (drawn - starts)).elements()],
             "slurs unclear": [f"bar {start[1]}" for start in file["slurs unclear"].elements()],
             "slurs added": [f"bar {start[1]}" for start in slurs_new.elements()],
             "slurs or ties drawn twice": page["drawn twice"], "ties on one side": ties_on_one_side(root, pages, notes),
             "notes far beside their moment": far_beside_their_moment(pages, notes)} | misread(seen, notes)
    wanted, printed, allowed = (Counter((number, token) for number, text, *_ in lines for token in tokens(text)) for lines in (file["words"], page["words"], file["need not be there"]))
    lines = [tokens(text) for _, text in page["words"]]
    found["tempo missing"] = [f"bar {number} {' '.join(tempo)}" for number, tempo in file["tempos"] if not any(tempo == line[start:start + len(tempo)] for line in lines for start in range(len(line)))]
    found["words turned"] = [f"bar {number} {right} {left}" for (number, left, x, y), (_, right, right_x, right_y) in zip(file["words"], file["words"][1:])
                             if None not in (x, y, right_x, right_y) and x < right_x - APART and abs(y - right_y) < APART and tokens(right) + tokens(left) in lines]
    for name, places in {"words missing": wanted - printed, "words added": printed - wanted - allowed,
                         "signs missing": file["signs"] - page["signs"], "signs added": page["signs"] - file["signs"] - file["signs written twice"],
                         "pedal signs missing": file["pedal signs"] - page["pedal signs"], "pedal signs added": page["pedal signs"] - file["pedal signs"]}.items():
        found[name] = [f"bar {number} {what}" for number, what, *_ in places.elements()]
    systems = [system for page in pages for system in groups(page, "system")]
    place_of = places_of(systems, file["places"])
    shaping, shown = signs_on_the_pages(root, systems, file["staves"], file["notes"], place_of)
    return found | differences(file["shaping"], shaping, shown, list(place_of.values()), file["numbers"])


def points(text: str) -> list[tuple[float, float]]:
    return [tuple(map(float, point.split(","))) for point in text.split()]


def height_at(line: list[tuple[float, float]], x: float) -> list[float]:
    return [ya + (x - xa) * (yb - ya) / (xb - xa) for (xa, ya), (xb, yb) in zip(line, line[1:]) if xa != xb and min(xa, xb) <= x <= max(xa, xb)]


def boxes(group: ET.Element, kinds: set[str]) -> list[tuple[float, float, float, float]]:
    found = []
    for box in group.iter(f"{S}g"):
        names = (box.get("class") or "").split()
        for rect in box.findall(f"{S}rect") if names[1:] == ["bounding-box"] and names[0] in kinds else []:
            x, y, width, height = (float(rect.get(side)) for side in ("x", "y", "width", "height"))
            found.append((x, y, x + width, y + height))
    return found


def limits(line: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs, ys = zip(*line)
    return min(xs), min(ys), max(xs), max(ys)


def outline(box: tuple[float, float, float, float]) -> list[tuple[float, float]]:
    left, top, right, bottom = box
    return [(left, top), (right, top), (right, bottom), (left, bottom), (left, top)]


def shape(mark: ET.Element) -> list[tuple[float, float]]:
    lines = [corner for line in mark.iter(f"{S}polyline") for corner in points(line.get("points"))]
    if lines:
        return [*sorted(lines), sorted(lines)[0]] if len(lines) == 3 else [lines[0], lines[1], lines[3], lines[2], lines[0]] if len(lines) > 3 else []
    found = boxes(mark, {"text", "dynam"})
    return outline((min(box[0] for box in found), min(box[1] for box in found), max(box[2] for box in found), max(box[3] for box in found))) if found else []


def printed_words(page: ET.Element) -> list[tuple[list, tuple]]:
    from engine.text import width

    found = []
    for group in (group for group in page.iter(f"{S}g") if kind(group) in PRINTED_WORDS):
        drawn = boxes(group, {"text"})
        for line in [] if drawn else group.iterfind(f".//{S}text[@x]"):
            spans = [(span.text, float(span.get("font-size")[:-2])) for span in line.iter(f"{S}tspan") if (span.text or "").strip() and span.get("font-family") != "Leipzig"]
            left, foot = float(line.get("x")), float(line.get("y"))
            drawn += [(left, foot - 0.7 * size, left + sum(width(*span) for span in spans), foot) for size in [size for _, size in spans][:1]]
        if drawn:
            lefts, tops, rights, bottoms = zip(*drawn)
            box = min(lefts), min(tops), max(rights), max(bottoms)
            found.append((outline(box), box))
    return found


def printed_lines(remark: ET.Element) -> list[tuple[str, float]]:
    lines = [("", 0.0)]
    for element in remark.iter():
        if element.tag == f"{S}tspan" and element.get("class") == "lb":
            lines.append(("", 0.0))
        elif element.tag == f"{S}rect":
            lines[-1] = (lines[-1][0], max(lines[-1][1], float(element.get("width"))))
        elif element.tag == f"{S}tspan" and element.get("font-size"):
            lines[-1] = (lines[-1][0] + (element.text or ""), lines[-1][1])
    return lines


def lines_too_many(lines: list[tuple[str, float]], in_file: list[str], room: float) -> int:
    ends, widths, read = list(accumulate(map(len, in_file))), Counter(), 0
    for text, width in lines:
        widths[bisect_right(ends, read)] += width
        read += len(letters(text))
    return max(0, sum(bool(text.strip()) for text, _ in lines) - sum(math.ceil(width / room) for width in widths.values()) - 1)


def broken_remarks(pages: list[ET.Element], in_file: dict[str, list[str]]) -> dict:
    found = {"tempo marks broken": [], "lines of words too many": []}
    for number, page in enumerate(pages, 1):
        staff_lines = [level for path in page.iter(f"{S}path") if (level := LEVEL.match(path.get("d")))]
        room = max(float(level[3]) for level in staff_lines) - min(float(level[1]) for level in staff_lines)
        for line, system in enumerate(groups(page, "system"), 1):
            for lines in (printed_lines(group) for group in groups(system, "dir", "tempo") if "analysis-room" not in group.get("class")):
                text = "\n".join(line for line, _ in lines)
                counted = {"tempo marks broken": sum("\n" in mark for mark in TEMPO_MARK.findall(text)),
                           "lines of words too many": lines_too_many(lines, in_file.get(letters(text), [letters(text)]), room)}
                for name, count in counted.items():
                    found[name] += [f"page {number} line {line}"] * count
    return found


def words_close_together(system: ET.Element, going_on: frozenset[str] | set[str]) -> int:
    from engine.text import width

    verses = defaultdict(list)
    for syllable in groups(system, "syl"):
        for line in syllable.iterfind(f".//{S}text[@x]"):
            spans = [(span.text, float(span.get("font-size")[:-2])) for span in line.iter(f"{S}tspan") if (span.text or "").strip()]
            left = float(line.get("x"))
            for size in [size for _, size in spans][:1]:
                verses[line.get("y")].append((left, left + sum(width(*span) for span in spans), CLOSE * width(" ", size), syllable.get("id")))
    return sum(following - right < space for verse in verses.values()
               for (_, right, space, name), (following, *_) in zip(sorted(verse), sorted(verse)[1:]) if name not in going_on)


def lines_off_the_page(page: ET.Element) -> int:
    left, top, right, bottom = paper(page)
    bottom = min(bottom, top + TALLEST_PAGE)
    off = 0
    for group in groups(page, *LINES):
        drawn = [shape.get("d") or shape.get("points") for tag in ("path", "polyline", "polygon") for shape in group.iterfind(f"{S}{tag}")]
        ends = [(float(x), float(y)) for line in drawn for x, y in POINT.findall(line)]
        off += any(max(left - x, x - right, top - y, y - bottom) > OFF_THE_PAGE for x, y in ends)
    return off


def cover(one: tuple[list, tuple], other: tuple[list, tuple], least: float = COVERED) -> bool:
    (line, (a_left, a_top, a_right, a_bottom)), (other_line, (b_left, b_top, b_right, b_bottom)) = one, other
    left, right = max(a_left, b_left), min(a_right, b_right)
    if right - left <= least or min(a_bottom, b_bottom) - max(a_top, b_top) <= COVERED:
        return False
    for x in (left + 1, (left + right) / 2, right - 1):
        a, b = height_at(line, x), height_at(other_line, x)
        if a and b and min(max(a), max(b)) - max(min(a), min(b)) > COVERED:
            return True
    return False


def curve(slur: ET.Element) -> list[tuple[float, float]] | None:
    path = slur.find(f"{S}path")
    ends = points(re.sub(r"[MC]", "", path.get("d")))[:4] if path is not None else []
    if len(ends) < 4:
        return None
    steps = max(20, int(min(math.dist(ends[0], ends[3]), LONGEST_CURVE) / 40))
    weights = [((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t**2 * (1 - t), t**3) for t in (step / steps for step in range(steps + 1))]
    return [tuple(sum(w * end[axis] for w, end in zip(weight, ends)) for axis in (0, 1)) for weight in weights]


def away_from_its_ends(line: list[tuple[float, float]]) -> list[tuple[float, float]]:
    own_end = min(NEAR_ITS_END, math.dist(line[0], line[-1]) / 5)
    return [point for point in line if min(math.dist(point, line[0]), math.dist(point, line[-1])) > own_end]


def runs_through(line: list[tuple[float, float]], things: list[tuple[list, tuple]]) -> int:
    middle = away_from_its_ends(line)
    through = 0
    for thing, (left, top, right, bottom) in things:
        through += any(left <= x <= right and top < y < bottom and (heights := height_at(thing, x)) and min(heights) < y < max(heights) for x, y in middle)
    return through


def cross(one: list[tuple[float, float]], other: list[tuple[float, float]]) -> bool:
    middle = away_from_its_ends(other)
    return len({y > heights[0] for x, y in away_from_its_ends(one) if (heights := height_at(middle, x))}) > 1


def begins_in(slur: ET.Element, bar_of: dict[str, str]) -> str | None:
    names = [slur.get("id"), *(name.removeprefix("id-") for name in (slur.get("class") or "").split())]
    return next((f"bar {bar_of[name]}" for name in names if name in bar_of), None)


def spike(line: list[tuple[float, float]]) -> bool:
    (x0, y0), (x1, y1) = line[0], line[-1]
    length = math.dist(line[0], line[-1]) or 1
    return max(abs((x1 - x0) * (y - y0) - (y1 - y0) * (x - x0)) / length for x, y in line) > max(TALL, SPIKE * length)


def distance(point: tuple[float, float], box: tuple[float, float, float, float]) -> float:
    return math.hypot(max(box[0] - point[0], 0, point[0] - box[2]), max(box[1] - point[1], 0, point[1] - box[3]))


def steepness(one: tuple[float, float], other: tuple[float, float]) -> float:
    return abs(other[1] - one[1]) / max(1, abs(other[0] - one[0]))


def slur_ends(root: ET.Element, pages: list[ET.Element]) -> dict:
    found = {"slur end far from its note": [], "slur steeper than its notes": []}
    ends_of = {slur.get(XML_ID): [(slur.get(end) or "").lstrip("#") for end in ("startid", "endid")] for slur in root.iter(f"{MEI}slur")}
    holder_of = {note.get(XML_ID): chord.get(XML_ID) for chord in root.iter(f"{MEI}chord") for note in chord.iter(f"{MEI}note")}
    cut = {name.removeprefix("id-") for page in pages for group in page.iter(f"{S}g") if "spanning" in (names := (group.get("class") or "").split()) for name in names}
    for number, page in enumerate(pages, 1):
        for line, system in enumerate(groups(page, "system"), 1):
            drawn = {group.get("id"): group for group in system.iter(f"{S}g") if group.get("id")}
            for id in (ends_of.keys() & drawn.keys()) - cut:
                curved, own = curve(drawn[id]), [boxes(drawn[end], {"note"}) if end in drawn else [] for end in ends_of[id]]
                if not curved or not all(own):
                    continue
                ends = curved[0], curved[-1]
                stems = [boxes(drawn[holder_of.get(end, end)], {"stem"}) for end in ends_of[id]]
                far = any(min(distance(end, box) for box in [*notes, *stem]) > FAR_FROM_ITS_NOTE for end, notes, stem in zip(ends, own, stems))
                middles = [min((((left + right) / 2, (top + bottom) / 2) for left, top, right, bottom in notes), key=lambda middle: math.dist(middle, end)) for end, notes in zip(ends, own)]
                found["slur end far from its note"] += [f"page {number} line {line}"] * far
                found["slur steeper than its notes"] += [f"page {number} line {line}"] * (steepness(*ends) > STEEP * max(1, steepness(*middles)))
    return {name: sorted(places) for name, places in found.items()}


def heads(group: ET.Element) -> list[tuple[float, float, float, float]]:
    drawn = [head.find(f"{S}use") for head in group.iter(f"{S}g") if kind(head) == "notehead"]
    places = [tuple(map(float, found.groups())) for glyph in drawn if glyph is not None and (found := HEAD.search(glyph.get("transform", "")))]
    return [(x, y - HALF_HEAD * scale, x + HEAD_WIDTH * scale, y + HALF_HEAD * scale) for x, y, scale in places]


def touch(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    across, down = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    return across > 0 and down > 0 and across * down > TOUCHING * min((box[2] - box[0]) * (box[3] - box[1]) for box in (a, b))


def on_a_stem(rest: tuple[float, float, float, float], stem: tuple[float, float, float, float]) -> bool:
    return min(rest[2], stem[2]) - max(rest[0], stem[0]) > OVERLAP and min(rest[3], stem[3]) - max(rest[1], stem[1]) > OVERLAP


def on_a_beam(rest: tuple[float, float, float, float], beam: list[tuple[float, float]]) -> bool:
    left, top, right, bottom = rest
    heights = height_at(beam, left + (right - left) / 4)
    return bool(heights) and min(bottom, max(heights)) - max(top, min(heights)) > OVERLAP


def lines_of_beam(beam: ET.Element) -> list[list[tuple[float, float]]]:
    return [[*line, line[0]] for group in beam.iter(f"{S}polygon") if (line := points(group.get("points")))]


def far_from_its_notes(beam: ET.Element) -> bool:
    lines, notes = [limits(line) for line in lines_of_beam(beam)], heads(beam)
    if not lines or not notes:
        return False
    highest, lowest = min(line[1] for line in lines), max(line[3] for line in lines)
    return all(bottom < highest - FAR_FROM_A_BEAM for _, _, _, bottom in notes) or all(top > lowest + FAR_FROM_A_BEAM for _, top, _, _ in notes)


def without_unprinted(group: ET.Element) -> Iterator[ET.Element]:
    for child in group:
        if child.get("visibility") != "hidden":
            yield child
            yield from without_unprinted(child)


def beam_ends_on_nothing(system: ET.Element) -> int:
    printed = list(without_unprinted(system))
    held = [box for part in printed if kind(part) in ("stem", *RESTS) for box in boxes(part, {"stem", *RESTS})]
    ends = 0
    for beam in (part for part in printed if kind(part) in ("beam", "beamSpan")):
        corners = sorted(corner for line in without_unprinted(beam) if line.tag == f"{S}polygon" for corner in points(line.get("points")))
        for end, height in (corners[0], corners[-1]) if corners else ():
            ends += not any(left - A_HEAD < end < right + A_HEAD and top - A_HEAD < height < bottom + A_HEAD for left, top, right, bottom in held)
    return ends


def stems_beside_their_head(staves: list[tuple[ET.Element, list]]) -> int:
    beside = 0
    for staff, inside in staves:
        for note in without_unprinted(staff):
            if kind(note) == "note" and not any(kind(part) == "notehead" for part in note):
                beside += sum(not any(left < right_edge + OVERLAP and left_edge - OVERLAP < right and top < bottom_edge and top_edge < bottom
                                      for left_edge, top_edge, right_edge, bottom_edge in inside) for left, top, right, bottom in boxes(note, {"stem"}))
    return beside


def lines_along(system: ET.Element) -> list[tuple[float, float, float]]:
    found = []
    for group in groups(system, "octave", "bracketSpan", "trill", "syl", *WORDS - {"reh"}):
        found += [(float(line[1]), float(line[2]), float(line[3])) for path in group.findall(f"{S}path") if (line := LEVEL.match(path.get("d")))]
        found += [(x, y + height / 2, x + width) for rect in group.findall(f"{S}rect") if rect.get("fill-opacity") != "0" for x, y, width, height in [[float(rect.get(side)) for side in ("x", "y", "width", "height")]]]
        if kind(group) == "trill" and len(group.findall(f"{S}use")) > 1:
            found += [(left, (top + bottom) / 2, right) for left, top, right, bottom in boxes(group, {"trill"})]
    return found


def crossed(line: tuple[float, float, float], things: list[tuple[tuple[list, tuple], float]], slurs: list[list[tuple[float, float]]]) -> int:
    start, height, end = line
    through = 0
    for (outlined, (left, top, right, bottom)), least in things:
        first, last = max(start, left), min(end, right)
        through += last - first > least and top < height < bottom and bool(heights := height_at(outlined, (first + last) / 2)) and min(heights) < height < max(heights)
    return through + sum(any(start < x < end and (y - height) * (after - height) < 0 for (x, y), (_, after) in zip(slur, slur[1:])) for slur in slurs)


def line_fills(pages: list[ET.Element], natural: dict[str, float]) -> dict:
    lines = [(f"page {number} line {line}", bars_of(system)) for number, page in enumerate(pages, 1) for line, system in enumerate(groups(page, "system"), 1)]
    fills, with_the_next_bar = [], []
    for (place, bars), (_, following) in zip(lines, [*lines[1:], ("", [])]):
        wanted, room = sum(natural[name] for name, _, _ in bars), bars[-1][2] - bars[0][1]
        fills.append((place, round(wanted / room, 3)))
        with_the_next_bar.append((wanted + sum(natural[name] for name, _, _ in following[:1])) / room)
    return {"lines": len(fills), "lines too full": [f"{place} {fill:.2f}" for place, fill in fills if fill > FULL],
            "lines half empty": [f"{place} {fill:.2f}" for (place, fill), fuller in list(zip(fills, with_the_next_bar))[:-1] if fill < HALF and fuller <= FULL]}


def empty_feet(pages: list[ET.Element]) -> list[str]:
    found = []
    for number, page in enumerate(pages[:-1], 1):
        _, top, _, bottom = paper(page)
        lowest = max(float(line[2]) for staff in groups(page, "staff") for path in staff.findall(f"{S}path") if (line := LEVEL.match(path.get("d"))))
        if lowest - top < FOOT * (bottom - top):
            found.append(f"page {number}")
    return found


def page_checks(pages: list[ET.Element], going_on: frozenset[str] | set[str] = frozenset(), bar_of: dict[str, str] | None = None) -> dict:
    found = {name: [] for name in ("mark on mark", "mark on music", "past the edge", "slur through", "spike", "words on words", "words close together", "rests on notes", "rests on stems and beams", "signs on notes", "beams on beams", "signs on stems and beams", "beams far from their notes", "line through", "pedal signs on pedal signs", "pedal signs on music", "pedal signs on slurs", "pedal signs on words", "pedal signs off the page", "staves with only rests", "lines off the page", "beam ends on nothing", "stems beside their head")}
    for number, page in enumerate(pages, 1):
        paper_left, _, edge, foot = paper(page)
        words = printed_words(page)
        found["lines off the page"] += [f"page {number}"] * lines_off_the_page(page)
        found["words on words"] += [f"page {number}"] * sum(cover(one, other) for one, other in combinations(words, 2))
        for line, system in enumerate(groups(page, "system"), 1):
            place = f"page {number} line {line}"
            drawn = [group for group in system.iter(f"{S}g") if kind(group) and "analysis-room" not in group.get("class")]
            marks = [(kind(group), (outlined, limits(outlined))) for group in drawn if kind(group) in MARKS and (outlined := shape(group))]
            music = [((outline(box), box), 0 if sort == "stem" else COVERED) for sort in sorted(MUSIC) for box in boxes(system, {sort})]
            rests, stems = boxes(system, RESTS), boxes(system, {"stem"})
            beams = [[*beam, beam[0]] for group in system.iter(f"{S}polygon") if (beam := points(group.get("points")))]
            music += [((beam, limits(beam)), COVERED) for beam in beams]
            joined = [[(line, limits(line)) for line in lines_of_beam(beam)] for beam in groups(system, "beam", "beamSpan")]
            crossable = [*music, *((mark, COVERED) for _, mark in marks if mark[1][3] - mark[1][1] > COVERED)]
            curves = [(begins_in(group, bar_of or {}) or place, curved) for group in drawn if kind(group) == "slur" and (curved := curve(group))]
            slurs = [curved for _, curved in curves]
            in_the_way = [thing for thing, _ in music] + [(outline(box), box) for box in boxes(system, {"clef", "flag"})]
            found["slur through"] += [bar for bar, slur in curves for _ in range(runs_through(slur, in_the_way))]
            found["slur through"] += [bar for (bar, slur), (_, other) in combinations(curves, 2) if cross(slur, other)]
            pedals = [box for group in drawn if kind(group) == "pedal" for box in pedal_boxes(group)]
            staves = [(staff, heads(staff)) for bar in groups(system, "measure") for staff in bar if kind(staff) == "staff"]
            counted = {"mark on mark": sum(cover(one, other) for (_, one), (_, other) in combinations(marks, 2)),
                       "mark on music": sum(any(cover(mark, thing, least) for thing, least in music) for _, mark in marks),
                       "pedal signs on pedal signs": sum(lies_on(one, other) for (sort, one), (other_sort, other) in combinations(pedals, 2) if {sort, other_sort} != {PEDAL_LINE}),
                       "pedal signs on music": sum(any(cover((outline(box), box), thing, 0) for thing, _ in music) for _, box in pedals),
                       "pedal signs on slurs": sum(any(left < x < right and top < y < bottom for slur in slurs for x, y in slur) for _, (left, top, right, bottom) in pedals),
                       "pedal signs on words": sum(any(lies_on(box, word) for _, word in [*words, *(mark for sort, mark in marks if sort == "hairpin")]) for _, box in pedals),
                       "pedal signs off the page": sum(left < paper_left or right > edge or bottom > foot for _, (left, _, right, bottom) in pedals),
                       "past the edge": sum(sort != "hairpin" and right > edge for sort, (_, (_, _, right, _)) in marks),
                       "words close together": words_close_together(system, going_on),
                       "spike": sum(map(spike, slurs)),
                       "rests on notes": sum(any(touch(rest, head) for _, inside in staves for head in inside) for rest in rests),
                       "rests on stems and beams": sum(any(on_a_stem(rest, stem) for stem in stems) or any(on_a_beam(rest, beam) for beam in beams) for rest in rests),
                       "signs on notes": sum(any(touch(sign, head) for head in inside) for staff, inside in staves for sign in boxes(staff, {"accid", "clef"})),
                       "beams on beams": sum(any(cover(one, other) for one, other in product(*pair)) for pair in combinations(joined, 2)),
                       "signs on stems and beams": sum(any(on_a_stem(sign, stem) for stem in stems) or any(cover((outline(sign), sign), (beam, limits(beam))) for beam in beams) for sign in boxes(system, {"artic"})),
                       "beams far from their notes": sum(map(far_from_its_notes, groups(system, "beam"))),
                       "line through": sum(crossed(line, crossable, slurs) for line in lines_along(system)),
                       "beam ends on nothing": beam_ends_on_nothing(system), "stems beside their head": stems_beside_their_head(staves),
                       "staves with only rests": len({staff.get("data-n") for staff, _ in staves} - {staff.get("data-n") for staff, inside in staves if inside})}
            for name, count in counted.items():
                found[name] += [place] * count
    return found


def stated_length(time: ET.Element) -> float | None:
    counts, units = ([element.text or "" for element in time.findall(tag)] for tag in ("beats", "beat-type"))
    readable = len(counts) == len(units) == 1 and re.fullmatch(r"\d+(\+\d+)*", counts[0]) and re.fullmatch(r"[1-9]\d*", units[0])
    return 4 * sum(map(int, counts[0].split("+"))) / int(units[0]) if readable else None


def length_by_its_note_value(note: ET.Element) -> float | None:
    kind, dots = note.findtext("type"), len(note.findall("dot"))
    normal, actual = (float(note.findtext(f"time-modification/{notes}") or 1) for notes in ("normal-notes", "actual-notes"))
    return QUARTERS[kind] * (2 - 0.5 ** dots) * normal / actual if kind in QUARTERS else None


def moments_in_the_bar(bar: ET.Element, quarter: float, ratio: float | None = None) -> tuple[dict[str, float], float]:
    in_file = now = onset = full = 0.0
    found = {}
    for element in bar:
        stated = float(element.findtext("duration") or 0) / quarter
        written = length_by_its_note_value(element) if ratio and stated and element.tag == "note" else None
        length = stated if written is None else written * ratio
        if element.tag == "backup":
            now, in_file = 0.0 if stated == in_file else max(now - stated, 0.0), max(in_file - stated, 0.0)
        elif element.tag == "forward":
            now, in_file = now + stated, in_file + stated
        elif element.tag == "note":
            if element.find("chord") is None:
                onset, now, in_file = now, now + length, in_file + stated
            found[element.get("id")], full = onset, max(full, now)
    return found, full


def moments_in_unlike_bars(root: ET.Element, engraved: dict[str, float]) -> dict[str, float]:
    def missed(moments: dict[str, float]) -> int:
        return sum(abs(engraved.get(name, moment) - moment) >= A_64TH for name, moment in moments.items())

    parts, found = root.findall("part"), {}
    lengths, quarters = [None] * len(parts), [1.0] * len(parts)
    for bars in zip(*(part.findall("measure") for part in parts)):
        for number, bar in enumerate(bars):
            quarters[number] = float(bar.findtext("attributes/divisions") or quarters[number])
            lengths[number] = stated_length(bar.find("attributes/time")) if bar.find("attributes/time") is not None else lengths[number]
        if None in lengths or len(set(lengths)) == 1:
            continue
        choices = []
        for shared in sorted(set(lengths)):
            together = {}
            for bar, quarter, own in zip(bars, quarters, lengths):
                as_written, full = moments_in_the_bar(bar, quarter)
                fitted, _ = moments_in_the_bar(bar, quarter, shared / own)
                together |= min([fitted, as_written] if abs(full - shared) < A_64TH else [fitted], key=missed)
            choices.append(together)
        found |= min(choices, key=missed)
    return found


def natural_widths(mei: str) -> dict[str, float]:
    from engine.annotate import ANNOTATED_OPTIONS

    options = {**ANNOTATED_OPTIONS, "breaks": "none", "noJustification": True, "svgBoundingBoxes": False, "pageHeight": 60000}
    toolkit = loaded(re.sub(r"<slur\b[^>]*/>", "", mei), options, "the engraver could not read the drawn file to measure its bars")
    pages = [ET.fromstring(toolkit.renderToSVG(page)) for page in range(1, toolkit.getPageCount() + 1)]
    return {name: right - left for page in pages for system in groups(page, "system") for name, left, right in bars_of(system)}


def bare(score: bytes, passage: tuple[int, int] | None = None) -> dict:
    from engine.annotate import ANNOTATED_OPTIONS

    toolkit = loaded(score.decode(), ANNOTATED_OPTIONS, "the engraver could not read the file")
    if passage:
        first, last = places_asked(score, *passage)
        toolkit.select({"measureRange": f"{first + 1}-{last + 1}"})
        toolkit.redoLayout()
    return {"mei": toolkit.getMEI(), "card": [toolkit.renderToSVG(page) for page in range(1, toolkit.getPageCount() + 1)]}


def ours(score: bytes, analysis: dict | None, bars: tuple[int, int] | None, pdf: bool) -> dict:
    from engine import annotate, output_checks
    from engine.annotations import AnnotationList

    kept, loaded, check, load = {}, [], output_checks.check_drawing, annotate.load_toolkit

    class Kept(annotate.PageLayout):
        def __init__(self, svg, index):
            self.source = svg
            super().__init__(svg, index)

    def keep(layouts, output, *more):
        kept[output] = layouts
        return check(layouts, output, *more)

    def remember(*given, **named):
        loaded.append(load(*given, **named))
        return loaded[-1]

    watching = collisions = None
    if analysis:
        from tools.engraving_check import collisions, watching
    annotations = AnnotationList.model_validate(analysis or {"annotations": []})
    with watching() if analysis else patch.object(annotate, "PageLayout", Kept), patch.object(output_checks, "check_drawing", keep), patch.object(annotate, "load_toolkit", remember):
        engraving = annotate.render(score, annotations, measures=bars, view="all" if analysis else "clean", key=True)
        drawing = {"mei": loaded[-1].getMEI(), "card": [layout.source for layout in kept["card"]]}
        if analysis:
            drawing["labels on something"] = collisions(kept["card"])["overlapping"]
        if pdf:
            engraving.print_pages()
            drawing["PDF"] = [layout.source for layout in kept["PDF"]]
    return drawing


def measure(drawing: dict, file: dict, notes: dict[str, dict]) -> dict:
    root, natural, engraved = ET.fromstring(drawing["mei"]), natural_widths(drawing["mei"]), moments(drawing["mei"])
    in_one_bar = moments_in_unlike_bars(file["root"], engraved)
    notes = {name: note | {"moment": in_one_bar.get(name, note["moment"])} for name, note in notes.items()}
    going_on = {syllable.get(XML_ID) for syllable in root.iter(f"{MEI}syl") if syllable.get("con") == "d"}
    bar_of = {slur.get(XML_ID): bar.get("n") for bar in root.iter(f"{MEI}measure") for slur in bar.iter(f"{MEI}slur")}
    measured = {}
    for output in (output for output in ("card", "PDF") if output in drawing):
        if not drawing[output]:
            raise ValueError(f"no page was drawn for the {output}")
        pages = [ET.fromstring(svg) for svg in drawing[output]]
        measured[output] = line_fills(pages, natural) | inventory(file, root, pages, engraved, notes) | page_checks(pages, going_on, bar_of) | broken_remarks(pages, file["lines of remarks"]) | slur_ends(root, pages) | {"pages": len(pages), "seconds": round(drawing["seconds"], 1)}
    if "PDF" in measured:
        measured["PDF"]["pages with an empty foot"] = empty_feet([ET.fromstring(svg) for svg in drawing["PDF"]])
    if "labels on something" in drawing:
        measured["card"]["labels on something"] = drawing["labels on something"]
    return measured


def one(args: argparse.Namespace) -> dict:
    sys.path.insert(0, str(args.tree))
    score, notes = numbered_notes(args.score.read_bytes())
    if args.bars:
        score, notes = cut(score, notes, lambda place, number: place < args.bars)
    passage = score
    if args.passage:
        first, last = places_asked(score, *args.passage)
        passage, notes = cut(score, notes, lambda place, number: first <= place <= last)
    kept = args.keep if args.keep and args.keep.exists() else None
    if kept:
        drawing = json.loads(gzip.decompress(kept.read_bytes()))
    else:
        analysis = json.loads(args.analysis.read_text()) if args.analysis else None
        asked = tuple(args.passage) if args.passage else None
        begun = time.process_time()
        drawing = bare(score, asked) if args.bare else ours(score, analysis, asked, args.pdf)
        drawing["seconds"] = time.process_time() - begun
        if args.keep:
            unfinished = args.keep.with_suffix(".unfinished")
            unfinished.write_bytes(gzip.compress(json.dumps(drawing).encode(), 5))
            unfinished.replace(args.keep)
    file = in_the_file(passage, notes)
    if args.analysis:
        file["pedal signs"].clear()
    return measure(drawing, file, notes)


def entries(short: bool, only: str | None) -> tuple[list[dict], list[str]]:
    import music21.corpus
    from correct_corpus_check import main_checkout

    roots = {"repo": HERE, "main": main_checkout(), "music21": Path(music21.corpus.__file__).parent}
    found, missing = [], []
    for line in LIST.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, sort, place, *more = line.split("\t")
        root, _, rest = place.partition(":")
        path = roots[root] / rest if root in roots else Path(place)
        entry = {"name": name, "kind": sort, "path": path, "line": line} | dict(word.partition("=")[::2] for extra in more for word in extra.split())
        if short and "short" not in entry or only and only not in name:
            continue
        (found if path.exists() else missing).append(entry if path.exists() else f"{name}: {path}")
    return found, missing


def code_of(ref: str) -> tuple[Path, str]:
    commit = subprocess.run(["git", "rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=HERE, capture_output=True, text=True, check=True).stdout.strip()
    folder = KEPT / commit[:12]
    if not (folder / "engine").exists():
        folder.mkdir(parents=True, exist_ok=True)
        packed = subprocess.run(["git", "archive", commit, "engine"], cwd=HERE, capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", str(folder)], input=packed, check=True)
    return folder, commit[:8]


def drawn(entry: dict, tree: Path, keep: Path | None, timeout: int, bare_engraver: bool = False) -> dict:
    command = [sys.executable, __file__, "--one", "--tree", str(tree), "--score", str(entry["path"])]
    command += ["--bars", entry["bars"]] if "bars" in entry else []
    command += ["--passage", *entry["passage"].split("-")] if "passage" in entry else []
    if bare_engraver:
        command += ["--bare"]
    else:
        command += ["--pdf"] if "pdf" in entry else []
        command += ["--analysis", str(HERE / entry["analysis"])] if "analysis" in entry else []
        command += ["--keep", str(keep / f"{entry['name']}-{entry.get('bars', 'whole')}-{'pdf' if 'pdf' in entry else 'card'}.json.gz")] if keep else []
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, cwd=HERE)
    except subprocess.TimeoutExpired:
        return {"error": f"no answer after {timeout} s"}
    answer = [line[7:] for line in done.stdout.splitlines() if line.startswith("RESULT ")]
    return json.loads(answer[-1]) if answer else {"error": f"{CRASHED} {-done.returncode}" if done.returncode < 0 else done.stderr.strip()[-200:]}


def last_commit(files: list[str], ref: str | None = None) -> str | None:
    def git(*words: str) -> str:
        return subprocess.run(["git", *words, "--", *files], cwd=HERE, capture_output=True, text=True, check=True).stdout.strip()

    return None if not ref and git("status", "--porcelain") else git("log", "-1", "--format=%H", ref or "HEAD")


def place_of_answer(folder: Path, entry: dict, engine: str, drawing: str) -> Path | None:
    import verovio

    in_the_tree = [str(entry["path"])] if entry["path"].resolve().is_relative_to(HERE) else []
    measured_by = last_commit([*MEASURED_BY, *in_the_tree, *([entry["analysis"]] if "analysis" in entry else [])])
    made_of = f"{engine}-{measured_by}-{verovio.toolkit(False).getVersion()}"
    return folder / made_of / drawing / (entry["line"].replace("\t", "/") + ".json") if measured_by else None


def by_place(places: list | float) -> bool:
    return isinstance(places, list) and not any(place.startswith("page ") for place in places)


def beyond(places: list | float, others: list | float) -> list | float:
    if by_place(places) and by_place(others):
        return list((Counter(places) - Counter(others)).elements())
    return max(0, size(places) - size(others))


def changes(old: dict, new: dict, alone: dict, unjudged: tuple[str, ...]) -> tuple[list[str], list[str]]:
    if "error" in new:
        return [] if "error" in old else [f"STOPS WITH AN ERROR: {new['error']}"], []
    if "error" in old:
        return [], [f"is drawn; the base stopped: {old['error']}"]
    worse, better = [], []
    for output in sorted({*old, *new}):
        before, after = old.get(output, {}), new.get(output, {})
        worse += [f"{output}: {name} is {'gone' if name in before else 'not in the base'}, so nothing is compared" for name in sorted(before.keys() ^ after.keys())]
        for name in (name for name in after if name in before and name not in unjudged):
            beside = f", engraver alone {size(alone['card'][name])}" if output == "card" and name in alone.get("card", {}) else ""
            for lines, more in ((worse, beyond(after[name], before[name])), (better, beyond(before[name], after[name]))):
                places = [*dict.fromkeys(more if isinstance(more, list) else (Counter(after[name]) - Counter(before[name])) if lines is worse and isinstance(after[name], list) else [])]
                if size(more):
                    lines.append(f"{output}: {name} {size(before[name])} -> {size(after[name])}{beside}" + (": " + "; ".join(places[:6]) + (" ..." if len(places) > 6 else "") if places else ""))
    return worse, better


def whose(places: list | float, base: list | float, alone: list | float | None) -> str:
    if alone is None:
        return f"{size(places)} (base {size(base)})"
    own = size(beyond(places, alone))
    return f"{size(places)} (base {size(base)}, engraver alone {size(alone)}): " + ("the engraver's" if not own else "ours" if own == size(places) else f"{own} ours")


def standing(results: dict[str, dict[str, dict]], titles: dict[str, str], unjudged: tuple[str, ...]) -> None:
    alike = {name: versions for name, versions in results.items() if not any("error" in versions[version] for version in titles)}
    print(f"\nSTANDING, whatever the base does: every count over the {len(alike)} scores that all three versions drew")
    print(" " * 40 + "".join(f"{title:>16}" for title in titles.values()))
    names = {(output, name): None for versions in alike.values() for output in ("card", "PDF") for name in versions["new"].get(output, {})}
    for output, name in sorted(names, key=lambda count: (count[0] == "PDF", count[1] in unjudged, count[1])):
        found = {score: {version: versions[version].get(output, {}).get(name) for version in titles} for score, versions in alike.items()}
        totals = {version: [size(of[version]) for of in found.values() if of[version] is not None] for version in titles}
        if not any(map(any, totals.values())):
            continue
        print(f"  {f'{output}: {name}':38}" + "".join(f"{round(sum(totals[version])) if totals[version] else '-':>16}" for version in titles))
        most = sorted((score for score, of in found.items() if of["new"] is not None and size(of["new"])), key=lambda score: (-size(found[score]["new"]), score))
        for score in [] if output == "PDF" or name in unjudged else most if name in LOST else most[:3]:
            of = found[score]
            print(f"      {score} {whose(of['new'], of['base'], of['bare'])}" + (": " + "; ".join([*dict.fromkeys(of["new"])][:8]) if name in LOST else ""))
    for name, versions in results.items():
        if name not in alike and "error" not in versions["new"]:
            print(f"  not in these sums, because a version stopped: {name}: "
                  + ", ".join(f"{count} {size(places)}" for count, places in versions["new"]["card"].items() if count not in unjudged and size(places)))


def report(results: dict[str, dict[str, dict]], titles: dict[str, str], missing: list[str], crashes: dict[str, str]) -> bool:
    for line in missing:
        print("MISSING SCORE", line)
    against_the_engraver = titles["bare"] in (titles["base"], titles["new"])
    unjudged = ("notes", "lines", "notes drawn once for two", "seconds") + (("pages",) if against_the_engraver else ())
    if against_the_engraver:
        results = {name: {version: outputs if "error" in outputs else {"card": {count: places for count, places in outputs["card"].items() if count != "labels on something"}}
                          for version, outputs in versions.items()} for name, versions in results.items()}
    judged = {name: changes(versions["base"], versions["new"], versions["bare"], unjudged) for name, versions in results.items()}
    stopped = [(name, version, versions[version]["error"]) for name, versions in results.items() for version in titles if "error" in versions[version]]
    known = {(name, version) for name, version, error in stopped
             if error.startswith(CRASHED) and (crashes.get(name) == "always" or crashes.get(name) == "alone" and titles[version] == titles["bare"])}
    print(f"\nSTOPPED OR NOT READ: {len(stopped)} drawings, {len(stopped) - len(known)} of them not listed in {LIST.name} as crashing the engraver")
    for name, version, error in stopped:
        print(f"  {name}, {titles[version]}: {error}" + (" (listed)" if (name, version) in known else ""))
    standing(results, titles, (*unjudged, "pages"))
    compared = sum(not any("error" in versions[version] for version in ("base", "new")) for versions in results.values())
    for heading, side in (("WORSE", 0), ("BETTER", 1)):
        found = {name: lines[side] for name, lines in judged.items() if lines[side]}
        print(f"\n{heading}: {len(found)} of {len(results)} scores, {compared} compared")
        for name, lines in found.items():
            print(f"  {name}")
            for line in lines:
                print(f"      {line}")
    for heading, reasons in (("Left out on purpose, and so not counted", LEFT_OUT), ("Known limits, faults this check does not tell", LIMITS)):
        print(f"\n{heading}:")
        for what, why in reasons.items():
            print(f"  {what}: {why}")
    return any(lines[0] for lines in judged.values()) or len(stopped) > len(known)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", nargs="?")
    parser.add_argument("new", nargs="?")
    parser.add_argument("--short", action="store_true")
    parser.add_argument("--only")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--answers", type=Path)
    parser.add_argument("--one", action="store_true")
    parser.add_argument("--tree", type=Path, default=HERE)
    parser.add_argument("--score", type=Path)
    parser.add_argument("--bars", type=int)
    parser.add_argument("--bare", action="store_true")
    parser.add_argument("--pdf", action="store_true")
    parser.add_argument("--analysis", type=Path)
    parser.add_argument("--passage", type=int, nargs=2)
    parser.add_argument("--keep", type=Path)
    args = parser.parse_args()
    if args.one:
        try:
            print("RESULT " + json.dumps(one(args)))
        except Exception as error:
            print("RESULT " + json.dumps({"error": f"{type(error).__name__}: {error}"[:200]}))
        return
    if not args.base:
        parser.error("BASE_REF is needed: a commit or branch, or \"bare\" for the engraver alone")
    scores, missing = entries(args.short, args.only)
    if not scores:
        parser.error("no score of the list fits")
    sides = {side: (HERE, None, "working tree") if not ref else (HERE, None, "engraver alone") if ref == "bare" else (*code_of(ref), ref)
             for side, ref in (("base", args.base), ("new", args.new))}
    titles = {"bare": "engraver alone", "base": sides["base"][2][:15], "new": sides["new"][2][:15]}
    jobs = [(entry, version) for entry in sorted(scores, key=lambda entry: -entry["path"].stat().st_size) for version in titles if version == "bare" or sides[version][2] != "engraver alone"]

    engines = {side: last_commit(["engine"], ref) if args.answers and ref != "bare" else None for side, ref in (("base", args.base), ("new", args.new))}
    taken = []

    def run(job: tuple[dict, str]) -> dict:
        entry, version = job
        side = "base" if version == "bare" else version
        tree, commit, _ = sides[side]
        place = place_of_answer(args.answers, entry, engines[side], "bare" if version == "bare" else "ours") if engines[side] else None
        if place and version != "new" and place.exists():
            taken.append(job)
            return json.loads(place.read_text())
        answer = drawn(entry, tree, tree if commit and version != "bare" and not place else None, args.timeout, bare_engraver=version == "bare")
        if place and "error" not in answer:
            place.parent.mkdir(parents=True, exist_ok=True)
            unfinished = place.with_suffix(f".{os.getpid()}")
            unfinished.write_text(json.dumps(answer))
            unfinished.replace(place)
        return answer

    with ThreadPoolExecutor(args.jobs) as pool:
        answers = list(pool.map(run, jobs))
    results = {entry["name"]: {} for entry in scores}
    for (entry, version), answer in zip(jobs, answers):
        results[entry["name"]][version] = answer
    for versions in results.values():
        for version in titles:
            versions.setdefault(version, versions["bare"])
    if args.out:
        args.out.write_text(json.dumps(results))
    print(f"page gate: {len(scores)} scores; {titles['new']} against {titles['base']}")
    if args.answers:
        print(f"engraver alone and base: {len(taken)} answers taken from {args.answers}, {sum(version != 'new' for _, version in jobs) - len(taken)} drawn")
    sys.exit(1 if report(results, titles, missing, {entry["name"]: entry["crashes"] for entry in scores if "crashes" in entry}) or missing else 0)


if __name__ == "__main__":
    main()
