"""Compares the piano version of whole scores with the full score as it is drawn (a tremolo between two notes as its short notes): bars, bar lengths, repeats, endings, time
signatures, keys (with the sounding key most pitched staves of the file have), bars that lose their fermatas, loudness marks missing from their bar (but for a level already in force), notes missing or added at each moment (by name, in any octave;
"only in another octave" are the notes whose name sounds, but not at their height), notes let go before their end, and among them the lowest notes of the score at that time ("bass let go"),
moments at which the name of the lowest sounding note is silent ("bass silent"), notes struck anew inside a bar though the version was holding them and no staff strikes them ("struck again"), tremolo signs on single notes,
moments with another lowest (but for one let go) or highest note, notes of the tune (top line of the staff with the words, else of the top staff)
not struck at their moment and height, notes outside the piano's keys, signs a player would read as another pitch, chords no key spells so (names more than an augmented sixth apart), bars of
one hand that write a key as a sharp and as a flat, notes on more than --lines ledger lines, chords struck wider than a tenth with no sign to roll them, sung syllables missing from their bar.
What a pianist would mind: "torn figures" (three or more notes in a row of one voice of one staff, equally long, an eighth or shorter, that no one hand plays whole),
"leaps" (a hand that must move more than a tenth within half a beat, where no staff of the score does), "short rolls" (roll signs on chords shorter than a quarter) and "crowded rolls" (bars with more than two),
both without the signs of the score itself, "not as printed" (bars of a song in which only its piano plays, and with other notes, lengths or hands than printed; a voice keeps its hand where it is written on the other staff),
"repeated levels" (a loudness mark, with no other mark or word beside it, that says again what the last one said), "repeated signs" (a sharp, flat or natural that says again what an earlier one on its line in the bar said, grace notes not counted) and "levels of no staff" (bars whose loudness marks no one staff of the score has together).
As information only: what a hand holds wider than a tenth or of more than five notes; seconds of work and most memory to make the version.
Each score has its own process.
    PYTHONPATH=. .venv/bin/python tools/piano_against_score.py --list scores.txt --out after.json [--compare before.json] [--jobs 2]"""
import argparse
import json
import re
import resource
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from fractions import Fraction
from itertools import pairwise
from pathlib import Path

from engine import annotate
from engine.annotations import AnnotationList
from engine.errors import UserError
from engine.hands import put_each_voice_on_the_staff_of_its_hand
from engine.broken_marks import timed
from engine.ledger import _clefs, _steps
from engine.piano import is_for_solo_piano
from engine.render import UNDRAWN, load_toolkit, musicxml_text
from engine.score import MEI, XML_ID, ScoreIndex, beat_length, midi, parse_meter, spelled
from tests.test_signs import notes_a_player_would_misread
from tools.piano_check import DATA, _data, scores
from tools.tremolos import write_out_tremolos

ROUNDING = Fraction(1, 24)
TENTH, FINGERS = 16, 5
LOWEST_KEY, HIGHEST_KEY = 21, 108
SHORT_NOTE, QUARTER, FIGURE, ROLLS_IN_A_BAR = Fraction(1, 2), 1, 3, 2
LEVELS = {"pppp", "ppp", "pp", "p", "mp", "mf", "f", "ff", "fff", "ffff"}
FIFTHS, AUGMENTED_SIXTH = "FCGDAEB", 10
SIGNS = {"rptstart": ("starts",), "rptend": ("ends",), "rptboth": ("starts", "ends"), "dbl": ("double",), "end": ("final",)}


class Side:
    def __init__(self, score: bytes, lines: int):
        self.mei = load_toolkit(score, UNDRAWN).getMEI()
        self.root, self.index = ET.fromstring(self.mei), ScoreIndex(self.mei)
        self.place = {segment.id: segment.index for measure in self.index.measures for segment in measure.segments}
        self.lines = lines
        starts = {segment.id: segment.start for measure in self.index.measures for segment in measure.segments}
        held = {tie.get("endid", "").lstrip("#") for tie in self.root.iter(f"{MEI}tie")} | {note.get(XML_ID) for note in self.root.iter(f"{MEI}note") if note.get("tie") in ("m", "t")}
        self.notes, self.graces, self.lengths, self.names = defaultdict(list), Counter(), {}, defaultdict(set)
        self.voices = defaultdict(lambda: defaultdict(list))
        for measure in self.index.measures:
            for segment in measure.segments:
                self.lengths[segment.index] = Fraction(0)
            for event in measure.events:
                place = self.place[event.segment]
                start = event.onset - starts[event.segment]
                self.lengths[place] = max(self.lengths[place], start + event.duration)
                if event.pitch and event.grace:
                    self.graces[place] += 1
                elif event.pitch:
                    self.names[place, event.staff, start].add(spelled(event.pitch))
                    self.voices[place, event.staff, event.layer][start].append((event.duration, midi(event.pitch)))
                    self.notes[place].append((start, start + event.duration, midi(event.pitch), event.staff, event.id in held))

    def signatures(self, kind: str) -> dict[int, str]:
        return {segment.index: getattr(measure, kind) for measure in self.index.measures for segment in measure.segments}

    def barlines(self) -> set[tuple[int, str]]:
        return {(self.place[bar.get(XML_ID)] - (side == "left"), sign) for bar in self.root.iter(f"{MEI}measure") if bar.get(XML_ID) in self.place
                for side in ("left", "right") for sign in SIGNS.get(bar.get(side), ())}

    def endings(self) -> set[tuple[int, int, str]]:
        found = set()
        for ending in self.root.iter(f"{MEI}ending"):
            places = [self.place[bar.get(XML_ID)] for bar in ending.iter(f"{MEI}measure") if bar.get(XML_ID) in self.place]
            found.add((min(places), max(places), re.sub(r"\W", "", ending.get("n", ""))))
        return found

    def tune(self, place: int) -> list[tuple[Fraction, int]]:
        sung = next((int(staff.get("n")) for staff in self.root.iter(f"{MEI}staff") if staff.find(f".//{MEI}syl") is not None), 1)
        top = {}
        for start, _, pitch, staff, tied in self.notes[place]:
            if staff == sung:
                top[start] = max(top.get(start, (0, False)), (pitch, tied))
        return [(start, pitch) for start, (pitch, tied) in top.items() if not tied]

    def figures(self) -> list[tuple[int, list[tuple[Fraction, int]]]]:
        found = []
        for (place, *_), moments in self.voices.items():
            run, length, ends = [], None, None
            for start, notes in [*sorted(moments.items()), (None, [(None, 0)])]:
                if start is None or start != ends or notes[0][0] != length:
                    if len({at for at, _ in run}) >= FIGURE and length <= SHORT_NOTE:
                        found.append((place, run))
                    run, length = [], notes[0][0]
                run = run + [(start, pitch) for _, pitch in notes]
                ends = start + length if start is not None else None
        return found

    def struck(self) -> dict[tuple[int, int], dict[Fraction, set[int]]]:
        found, begins = defaultdict(lambda: defaultdict(set)), Fraction(0)
        for place in sorted(self.lengths):
            for start, _, pitch, staff, tied in self.notes[place]:
                if not tied:
                    found[staff][place, begins + start].add(pitch)
            begins += round(self.lengths[place] / ROUNDING) * ROUNDING
        return found

    def leaps(self, meters: dict[int, str]) -> list[tuple[int, frozenset]]:
        found = []
        for moments in self.struck().values():
            for ((place, start), before), ((_, then), after) in pairwise(sorted(moments.items())):
                half_a_beat = beat_length(*parse_meter(meters[place])) / 2 if meters.get(place) else Fraction(1, 2)
                notes = [(pitch, start) for pitch in before] + [(pitch, then) for pitch in after]
                reach = max(notes)[0] - min(notes)[0]
                if then - start <= half_a_beat and reach > max(TENTH, *(max(here) - min(here) for here in (before, after))):
                    found.append((place, frozenset((min(notes), max(notes)))))
        return found

    def syllables(self) -> Counter:
        sung = Counter()
        for bar in self.root.iter(f"{MEI}measure"):
            if bar.get(XML_ID) in self.place:
                sung[self.place[bar.get(XML_ID)]] += sum(1 for _ in bar.iter(f"{MEI}syl"))
        return sung

    def singing(self) -> set[str]:
        return {staff.get("n") for staff in self.root.iter(f"{MEI}staff") if staff.find(f".//{MEI}syl") is not None}

    def outside_the_keys(self) -> dict[int, int]:
        return +Counter({place: sum(not LOWEST_KEY <= pitch <= HIGHEST_KEY for _, _, pitch, *_ in notes) for place, notes in self.notes.items()})

    def misspelled_chords(self) -> dict[int, int]:
        fifths = {where: [FIFTHS.index(letter) + 7 * alter for letter, _, alter in names] for where, names in self.names.items()}
        return Counter(place for (place, *_), found in fifths.items() if max(found) - min(found) > AUGMENTED_SIXTH)

    def keys_with_two_names(self) -> dict[int, int]:
        written = defaultdict(set)
        for (place, staff, _), names in self.names.items():
            for letter, _, alter in names:
                written[place, staff, midi(f"{letter}{'#' * alter if alter > 0 else 'b' * -alter}4") % 12].add(letter)
        return Counter(place for (place, *_), letters in written.items() if len(letters) > 1)

    def rolled(self) -> set[tuple[int, int, Fraction]]:
        marked = {name.lstrip("#") for sign in self.root.iter(f"{MEI}arpeg") for name in f"{sign.get('plist', '')} {sign.get('startid', '')}".split()}
        marked |= {note.get(XML_ID) for chord in self.root.iter(f"{MEI}chord") if chord.get(XML_ID) in marked for note in chord.iter(f"{MEI}note")}
        starts = {segment.id: segment.start for measure in self.index.measures for segment in measure.segments}
        return {(self.place[event.segment], event.staff, event.onset - starts[event.segment])
                for measure in self.index.measures for event in measure.events if event.id in marked}

    def on_many_lines(self) -> dict[int, int]:
        clefs, found = _clefs(self.root), Counter()
        written = {note.get(XML_ID): f"{note.get('pname').upper()}{note.get('oct')}" for note in self.root.iter(f"{MEI}note") if note.get("pname")}
        for measure in self.index.measures:
            for event in measure.events:
                if event.pitch and clefs.get(event.id):
                    height = _steps(written[event.id]) - clefs[event.id][0]
                    found[self.place[event.segment]] += max((height - 8) // 2, -height // 2) > self.lines
        return +found


def _played(score: bytes) -> bytes:
    root = ET.fromstring(musicxml_text(score))
    return ET.tostring(root) if write_out_tremolos(root) else score


def _by_hand(score: bytes) -> bytes | None:
    root = ET.fromstring(musicxml_text(score))
    if not put_each_voice_on_the_staff_of_its_hand(root):
        return None
    write_out_tremolos(root)
    return ET.tostring(root)


def _keys(score: bytes) -> dict[int, int]:
    votes = defaultdict(Counter)
    for part in ET.fromstring(musicxml_text(score)).findall("part"):
        clefs, keys, semitones, steps, staves = {}, {}, 0, 0, 1
        for place, bar in enumerate(part.findall("measure"), 1):
            for signs in bar.findall("attributes"):
                clefs |= {clef.get("number", "1"): clef.findtext("sign") for clef in signs.findall("clef")}
                keys |= {key.get("number", "1"): int(key.findtext("fifths", "0")) for key in signs.findall("key") if key.get("print-object") != "no"}
                staves = int(signs.findtext("staves", staves))
                if (moved := signs.find("transpose")) is not None:
                    semitones, steps = int(moved.findtext("chromatic", "0")), int(moved.findtext("diatonic", "0"))
            if part.find("measure/note/pitch") is not None and set(clefs.values()) != {"percussion"}:
                votes[place][keys.get("1", 0) + 7 * semitones - 12 * steps] += staves
    return {place: max(found, key=found.get) for place, found in votes.items()}


def _fermatas(score: bytes) -> set[int]:
    return {place for part in ET.fromstring(musicxml_text(score)).findall("part") for place, bar in enumerate(part.findall("measure"), 1)
            if bar.find("note/notations/fermata") is not None}


def _loudness(score: bytes) -> set[tuple[int, str]]:
    return {(place, sign.tag) for part in ET.fromstring(musicxml_text(score)).findall("part") for place, bar in enumerate(part.findall("measure"), 1)
            for marks in bar.findall("direction/direction-type/dynamics") for sign in marks if sign.tag != "other-dynamics"}


def _marks(score: bytes) -> list[tuple[int, Fraction, str, tuple[int, str]]]:
    found = []
    for part_number, part in enumerate(ET.fromstring(musicxml_text(score)).findall("part")):
        bars = part.findall("measure")
        place = {bar: number for number, bar in enumerate(bars, 1)}
        found += [(place[bar], onset + Fraction(element.findtext("offset") or 0) / divisions, sign.tag, (part_number, element.findtext("staff", "1")))
                  for bar, element, onset, divisions in timed(bars) if element.tag == "direction"
                  for marks in element.findall("direction-type/dynamics") for sign in marks]
    return sorted(found)


def _in_force(marks: list, places: list[int]) -> set[tuple[int, str]]:
    levels = [(place, sign) for place, _, sign, _ in marks if sign in LEVELS]
    return {(place, before[-1]) for place in places if (before := [sign for at, sign in levels if at < place])}


def _repeated_levels(marks: list) -> Counter:
    beside = Counter((place, onset) for place, onset, *_ in marks)
    levels = [(place, onset, sign) for place, onset, sign, _ in marks if sign in LEVELS]
    return Counter(place for (*_, before), (place, onset, sign) in pairwise(levels) if before == sign and beside[place, onset] == 1)


def _levels_of_no_staff(marks: list, in_the_score: list) -> list[int]:
    shown, written = defaultdict(set), defaultdict(lambda: defaultdict(set))
    for place, _, sign, _ in marks:
        shown[place] |= {sign} & LEVELS
    for place, _, sign, staff in in_the_score:
        written[place][staff] |= {sign} & LEVELS
    return sorted(place for place, signs in shown.items() if signs and not any(signs <= of_staff for of_staff in written[place].values()))


def _repeated_signs(score: bytes) -> Counter:
    found: Counter = Counter()
    for part in ET.fromstring(musicxml_text(score)).findall("part"):
        bars = part.findall("measure")
        place, shown = {bar: number for number, bar in enumerate(bars, 1)}, {}
        signs = [(place[bar], onset, note) for bar, note, onset, _ in timed(bars)
                 if note.tag == "note" and note.find("accidental") is not None and note.find("pitch") is not None and note.find("grace") is None]
        for bar, onset, note in sorted(signs, key=lambda sign: sign[:2]):
            line = bar, note.findtext("staff", "1"), note.findtext("pitch/step"), note.findtext("pitch/octave")
            earlier, shown[line] = shown.get(line), (note.findtext("pitch/alter", "0"), onset)
            found[bar] += earlier is not None and earlier[0] == shown[line][0] and earlier[1] != onset
    return +found


def _articulations(score: bytes) -> int:
    return sum(1 for marks in ET.fromstring(musicxml_text(score)).iter("articulations") for _ in marks)


def _own_piano(score: bytes) -> int | None:
    staves, piano = 1, []
    for part in ET.fromstring(musicxml_text(score)).findall("part"):
        own = max([int(count.text) for count in part.iter("staves")], default=1)
        piano += [staves] * (own == 2)
        staves += own
    return piano[0] if len(piano) == 1 and staves > 3 else None


def _joined(notes: list, first_staff: int) -> set[tuple[Fraction, Fraction, int, int]]:
    whole: list = []
    for start, end, pitch, staff, tied in sorted(notes):
        before = next((n for n in whole if tied and n[1:] == [start, pitch, staff - first_staff]), None)
        if before:
            before[1] = end
        else:
            whole.append([start, end, pitch, staff - first_staff])
    return {tuple(note) for note in whole}


def _torn(figures: list, version: dict[int, list]) -> dict[int, int]:
    torn = Counter()
    for place, figure in figures:
        hands = [{staff for at, _, p, staff, _ in version.get(place, ()) if p == pitch and abs(at - start) <= ROUNDING} for start, pitch in figure]
        torn[place] += not set.intersection({1, 2}, *filter(None, hands))
    return +torn


def _only_in_another_octave(notes: list, others: list) -> int:
    names, keys = _heard(others), defaultdict(list)
    for start, end, pitch, *_ in sorted(others):
        keys[pitch].append((start, end))
    return sum(_covered(start, start + 2 * ROUNDING, names[pitch % 12]) and not _covered(start, start + 2 * ROUNDING, keys[pitch])
               for start, _, pitch, _, tied in notes if not tied)


def _bass_let_go(notes: list, others: list) -> int:
    heard, count = _heard(others), 0
    for start, end, pitch, *_ in notes:
        spans = heard[pitch % 12]
        reached = max((ends for begins, ends in spans if begins <= start + ROUNDING), default=start)
        count += start + ROUNDING < reached < end - ROUNDING and not _covered(start, end, spans) and pitch == min(
            p for begins, ends, p, *_ in notes if begins < end and ends > reached)
    return count


def _bass_silent(notes: list, others: list) -> int:
    heard, count = _heard(others), 0
    for moment, until in pairwise(sorted({edge for start, end, *_ in notes for edge in (start, end)})):
        here = [pitch for start, end, pitch, *_ in notes if start <= moment < end]
        count += bool(here) and until - moment > ROUNDING and not _covered(moment, until, heard[min(here) % 12])
    return count


def _struck_again(notes: list, others: list) -> int:
    return sum(not tied and any(p == pitch and begins < start and abs(end - start) <= ROUNDING for begins, end, p, *_ in others)
               and not any(p == pitch and not held and abs(at - start) <= ROUNDING for at, _, p, _, held in notes) for start, _, pitch, _, tied in others)


def _single_tremolos(score: bytes) -> int:
    return sum(sign.get("type", "single") == "single" for sign in ET.fromstring(musicxml_text(score)).iterfind("part/measure/note/notations/ornaments/tremolo"))


def _apart(notes: list, others: list) -> tuple[int, int]:
    heard = _heard(others)
    apart = [(start, tied, heard[pitch % 12]) for start, end, pitch, _, tied in notes if not _covered(start, end, heard[pitch % 12])]
    let_go = sum(tied or _covered(start, start + 2 * ROUNDING, spans) for start, tied, spans in apart)
    return len(apart) - let_go, let_go


def _heard(notes: list) -> dict[int, list]:
    heard = defaultdict(list)
    for start, end, pitch, *_ in sorted(notes):
        heard[pitch % 12].append((start, end))
    return heard


def _covered(start: Fraction, end: Fraction, spans: list) -> bool:
    for begins, ends in spans:
        if begins <= start + ROUNDING:
            start = max(start, ends)
    return start >= end - ROUNDING


def _others_at_the(edge, notes: list, ours: list) -> int:
    count = 0
    for moment in {start for start, *_ in notes}:
        here = {pitch for start, end, pitch, *_ in ours if start <= moment + ROUNDING < end}
        theirs = {pitch for start, end, pitch, _, tied in notes if start <= moment + ROUNDING < end
                  and (edge is max or (start == moment and not tied) or pitch in here)}
        count += edge(theirs, default=None) != edge(here, default=None)
    return count


def compared(data: bytes, lines: int) -> dict:
    if is_for_solo_piano(data):
        return {"state": "written for piano"}
    begun = time.process_time()
    try:
        version = annotate._piano_version(data, AnnotationList(annotations=[]), None)[0]
    except UserError as error:
        return {"state": "refused", "why": str(error)}
    seconds, megabytes = round(time.process_time() - begun, 1), resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    full, drawn = Side(_played(data), lines), Side(version, lines)
    played = _played(version)
    piano = drawn if played is version else Side(played, lines)
    places = sorted(full.lengths)
    found: dict = {"state": "made", "seconds": seconds, "megabytes": megabytes, "bars": [len(places), len(piano.lengths)], "notes": sum(map(len, full.notes.values()))}
    meters, keys, written = full.signatures("meter"), _keys(data), _keys(version)
    timed = piano.signatures("meter")
    found["meter"] = [place for place in places if timed.get(place) != meters[place]]
    found["key_signature"] = [place for place in places if place in keys and written.get(place) != keys[place]]
    numbers = [{segment.index: measure.number for measure in side.index.measures for segment in measure.segments} for side in (full, piano)]
    found["numbers"] = [place for place in places if numbers[0][place] != numbers[1].get(place)]
    whole = {segment.index: measure.full_length or 0 for measure in full.index.measures for segment in measure.segments}
    found["longer"] = [place for place in places if piano.lengths.get(place, 0) > max(full.lengths[place], whole[place]) + ROUNDING]
    found["shorter"] = [place for place in places if piano.lengths.get(place, 0) < max((end for _, end, *_ in full.notes[place]), default=0) - ROUNDING]
    for kind in ("barlines", "endings"):
        ours, theirs = getattr(piano, kind)(), getattr(full, kind)()
        found[f"{kind} missing"], found[f"{kind} added"] = sorted(theirs - ours), sorted(ours - theirs)
    apart = {place: _apart(full.notes[place], piano.notes[place]) for place in places}
    found["missing"], found["let go"] = ({place: counts[which] for place, counts in apart.items() if counts[which]} for which in (0, 1))
    found["bass let go"] = {place: n for place in places if (n := _bass_let_go(full.notes[place], piano.notes[place]))}
    for kind, counted in (("bass silent", _bass_silent), ("struck again", _struck_again)):
        found[kind] = {place: n for place in places if (n := counted(full.notes[place], piano.notes[place]))}
    found["single tremolos"] = [_single_tremolos(data), _single_tremolos(version)]
    found["added"] = {place: n for place in places if (n := sum(_apart(piano.notes[place], full.notes[place])))}
    for kind, edge in (("other bass", min), ("other top", max)):
        found[kind] = {place: n for place in places if (n := _others_at_the(edge, full.notes[place], piano.notes[place]))}
    found["fermatas missing"] = sorted(_fermatas(data) - _fermatas(version))
    found["loudness missing"], found["loudness"] = sorted(_loudness(data) - _loudness(version) - _in_force(_marks(version), places)), len(_loudness(data))
    found["graces"] = [sum(full.graces.values()), sum(piano.graces.values())]
    found["ledger"], found["ledger in the score"] = piano.on_many_lines(), full.on_many_lines()
    struck = {place: {(start, pitch) for start, _, pitch, _, tied in notes if not tied} for place, notes in piano.notes.items()}
    found["tune"] = {place: n for place in places if (n := sum(
        not any(p == pitch and abs(at - start) <= ROUNDING for at, p in struck.get(place, ())) for start, pitch in full.tune(place)))}
    found["only in another octave"] = {place: n for place in places if (n := _only_in_another_octave(full.notes[place], piano.notes[place]))}
    if len(full.singing()) == 1:
        found["syllables missing"] = +(full.syllables() - drawn.syllables())
    by_hand = _by_hand(data)
    hands = Side(by_hand, lines) if by_hand else full
    figures = hands.figures()
    found["torn figures"], found["figures"] = _torn(figures, piano.notes), len(figures)
    in_the_score = [leap for _, leap in hands.leaps(meters)]
    whole_staves = [{(pitch, start) for (_, start), pitches in moments.items() for pitch in pitches} for moments in hands.struck().values()]
    found["leaps"] = Counter(place for place, leap in piano.leaps(meters) if not any(leap <= staff for staff in whole_staves))
    found["leaps in the score"] = len(in_the_score)
    first_staff = _own_piano(data)
    if first_staff:
        alone = [place for place in places if full.notes[place] and all(staff in (first_staff, first_staff + 1) for *_, staff, _ in full.notes[place])]
        found["alone"], found["not as printed"] = len(alone), [place for place in alone if _joined(hands.notes[place], first_staff) != _joined(piano.notes[place], 1)]
    marks, in_the_score = _marks(version), _marks(data)
    found["repeated levels"], found["levels of no staff"] = _repeated_levels(marks), _levels_of_no_staff(marks, in_the_score)
    found["repeated signs"], found["articulations"] = _repeated_signs(version), [_articulations(data), _articulations(version)]
    for kind in ("outside_the_keys", "misspelled_chords", "keys_with_two_names"):
        found[kind], found[f"{kind} in the score"] = getattr(piano, kind)(), getattr(full, kind)()
    found["misread"], found["misread in the score"] = notes_a_player_would_misread(drawn.mei), notes_a_player_would_misread(full.mei)
    rolled, found["to roll"] = drawn.rolled(), Counter()
    printed = {(place, moment) for place, _, moment in full.rolled()}
    lengths = defaultdict(list)
    for place, notes in drawn.notes.items():
        held_over = {(start, pitch, staff) for start, _, pitch, staff, tied in notes if tied}
        for start, end, pitch, staff in _joined(notes, 0):
            if (start, pitch, staff) not in held_over:
                lengths[place, staff, start].append(end - start)
    ours = [sign for sign in rolled if (sign[0], sign[2]) not in printed]
    found["rolls"], found["short rolls"] = len(ours), Counter(sign[0] for sign in ours if min(lengths[sign], default=0) < QUARTER)
    found["crowded rolls"] = sorted(place for place, count in Counter(place for place, *_ in ours).items() if count > ROLLS_IN_A_BAR)
    found["wide"], found["many"] = [0, 0], [0, 0]
    for place, notes in piano.notes.items():
        for staff in (1, 2):
            for moment in {start for start, _, _, on, _ in notes if on == staff}:
                hand = {pitch for start, end, pitch, on, _ in notes if on == staff and start <= moment < end}
                found["wide"][staff - 1] += max(hand) - min(hand) > TENTH
                found["many"][staff - 1] += len(hand) > FINGERS
                begun_here = {pitch for start, _, pitch, on, tied in notes if on == staff and start == moment and not tied}
                found["to roll"][place] += len(begun_here) > 1 and max(begun_here) - min(begun_here) > TENTH and (place, staff, moment) not in rolled
    found["to roll"] = +found["to roll"]
    return found


def watched(path: str, lines: int, seconds: int) -> dict:
    try:
        run = subprocess.run([sys.executable, __file__, "--one", path, "--lines", str(lines)], capture_output=True, text=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        return {"state": f"not finished in {seconds} seconds"}
    return json.loads(run.stdout.splitlines()[-1]) if run.returncode == 0 else {"state": "stopped", "why": f"{run.returncode} {run.stderr.strip()[-200:]}"}


def summary(results: dict) -> dict:
    made = [found for found in results.values() if found["state"] == "made"]
    counts = {"states": dict(Counter(found["state"] for found in results.values())), "other number of bars": sum(len(set(found["bars"])) > 1 for found in made)}
    for kind in ("numbers", "meter", "key_signature", "longer", "shorter", "barlines missing", "barlines added", "endings missing", "endings added", "fermatas missing", "loudness missing", "misread", "misread in the score",
                 "not as printed", "levels of no staff", "crowded rolls"):
        counts[f"{kind}: scores, places"] = [sum(bool(found.get(kind)) for found in made), sum(len(found.get(kind, ())) for found in made)]
    for kind in ("missing", "let go", "bass let go", "bass silent", "struck again", "added", "other bass", "other top", "tune", "outside_the_keys", "outside_the_keys in the score",
                 "misspelled_chords", "misspelled_chords in the score", "keys_with_two_names", "keys_with_two_names in the score", "to roll",
                 "ledger", "ledger in the score", "only in another octave", "syllables missing", "torn figures", "leaps", "short rolls", "repeated levels", "repeated signs"):
        counts[f"{kind}: scores, count"] = [sum(bool(found.get(kind)) for found in made), sum(sum(found.get(kind, {}).values()) for found in made)]
    for kind, meaning in (("figures", "figures in the scores"), ("leaps in the score", "leaps in the scores"), ("rolls", "roll signs added"), ("alone", "bars in which only the song's piano plays")):
        counts[meaning] = sum(found.get(kind, 0) for found in made)
    counts["loudness marks in the scores"] = sum(found["loudness"] for found in made)
    counts["notes in the scores"] = sum(found["notes"] for found in made)
    for kind, meaning in (("graces", "grace notes"), ("single tremolos", "tremolo signs on single notes"), ("articulations", "dots, accents and other articulation")):
        counts[f"{meaning}: score, version"] = [sum(found[kind][side] for found in made) for side in (0, 1)]
    for kind, meaning in (("wide", "wider than a tenth"), ("many", "of more than five notes")):
        counts[f"moments {meaning}: right hand, left hand"] = [sum(found[kind][hand] for found in made) for hand in (0, 1)]
    counts["seconds of work, longest"] = [round(sum(found["seconds"] for found in made)), max((found["seconds"] for found in made), default=0)]
    counts["most memory in MB"] = max((found["megabytes"] for found in made), default=0)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list", type=Path, help="a file with one score path per line; without it, tests/data without tests/data/users")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--compare", type=Path, help="an earlier --out file")
    parser.add_argument("--lines", type=int, default=4)
    parser.add_argument("--seconds", type=int, default=900)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--one", type=Path)
    args = parser.parse_args()
    if args.one:
        print(json.dumps(compared(_data(args.one), args.lines)))
        return
    paths = args.list.read_text().splitlines() if args.list else [str(p) for p in scores() if "users" not in p.relative_to(DATA).parts]
    results = {}
    with ThreadPoolExecutor(args.jobs) as pool:
        for done in as_completed(jobs := {pool.submit(watched, path, args.lines, args.seconds): path for path in paths}):
            results[jobs[done]] = done.result()
            args.out.write_text(json.dumps(results, indent=1))
    print(json.dumps(summary(results), indent=1))
    if args.compare:
        earlier = json.loads(args.compare.read_text())
        print("before:", json.dumps(summary({path: earlier[path] for path in results if path in earlier}), indent=1))


if __name__ == "__main__":
    main()
