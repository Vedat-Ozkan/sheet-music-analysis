from __future__ import annotations

import copy
import math
import re
import xml.etree.ElementTree as ET
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field, replace
from fractions import Fraction
from itertools import chain, groupby, pairwise

from music21 import chord, clef, tie, converter, duration, dynamics, expressions, instrument, key, layout, meter, note, pitch, stream
from music21.common.numberTools import opFrac
from music21.exceptions21 import Music21Exception
from music21.stream import makeNotation
from music21.musicxml.m21ToXml import GeneralObjectExporter

from engine.beams import beam_score
from engine.errors import UserError
from engine.file_numbers import UNREADABLE, settle_numbers
from engine.hand_clefs import give_each_hand_its_clefs
from engine.hands import put_each_voice_on_the_staff_of_its_hand
from engine.part_metres import write_exact_lengths
from engine.read_pdf import with_fact
from engine.render import NUMBERED_AS_PRINTED, SHORT_NAMES, index_and_copy, musicxml_text, written_by_the_pdf_reader
from engine.score import TOLERANCE, Measure, beat_length, spelled
from engine.score_lines import give_every_part_the_lines_of
from engine.signs import drop_repeated_signs
from engine.tremolos import colour_of, mark_tremolos, strokes_and_kind, write_marked_tremolos

PARTS_DO_NOT_LINE_UP = ("A piano version can't be made for this score: its parts don't line up bar for bar, "
                        "which happens when a PDF was read badly. The full score can still be drawn.")
ONLY_DRUMS = "A piano version can't be made for this score: it has only drums. The full score can still be drawn."
QUARTER_TONES = "A piano version can't be made for this score: it has quarter tones, and a piano has no keys for them. The full score can still be drawn."
UNWRITABLE_BAR = ("A piano version can't be made for bars {first}-{last}: putting all the notes of bar {name} on two staves "
                  "would need a note length that can't be written down. Try bars that leave out bar {name}. The full score "
                  "can still be drawn.")
UNWRITABLE_LENGTHS = {"inexpressible", "2048th"}
FAMILIES = {
    "Piccolo", "Flute", "Oboe", "EnglishHorn", "Clarinet", "BassClarinet", "Bassoon", "Contrabassoon", "Horn", "Trumpet",
    "Trombone", "BassTrombone", "Tuba", "Timpani", "Harp", "Violin", "Viola", "Violoncello", "Contrabass",
    "SopranoSaxophone", "AltoSaxophone", "TenorSaxophone", "BaritoneSaxophone", "Euphonium", "Piano", "Organ",
}
BASS = {"Violoncello", "Contrabass", "Bassoon", "Contrabassoon", "Tuba", "Trombone", "BassTrombone", "BassClarinet", "BaritoneSaxophone"}
LOWEST_RIGHT_HAND = 55
OCTAVE = 12
NINTH = 14
TENTH = 16
FINGERS = 5
SUNG_ON_TOP = 1 / 2
OUT_OF_REACH = 10
TORN = 8
LEAP = 3
UNWRITABLE = 1000
LEFT_TO_THE_PEDAL = 4
FIGURE = 3
SHORT_NOTE = 0.5
QUARTER = 1.0
BELOW_THE_RIGHT_HAND = 6
OUT_OF_THE_PRINTED_HAND = 0.5
MOST_SIGNS = 3
WORDS_BY_THE_NAME_MUSIC21_READS = "other-dynamic"
LEVELS = {"pppp", "ppp", "pp", "p", "mp", "mf", "f", "ff", "fff", "ffff"}
STRETCHED = 3
LET_GO = 1
LEFT_OUT = 0.5
HOLDING = 0.25
WAYS_KEPT = 12
HIGHEST_LEFT_HAND = 64
FLAGS = {"eighth": 1, "16th": 2, "32nd": 3, "64th": 4}
PLAIN = (1.0, 0.5, 0.25, 0.125, 0.0625, 0.03125)
TUPLETS = (Fraction(2, 3), Fraction(4, 5), Fraction(4, 7))
PIANO_NAMES = {name for name, short in SHORT_NAMES.items() if short == "Pno."}
HANDS = {"right", "left", "hand", "rechte", "linke"}

class PianoError(UserError):
    pass


def is_for_solo_piano(score: bytes) -> bool:
    text = musicxml_text(score)
    root = ET.fromstring(text)
    settle_numbers(root)
    names = [set(re.findall(r"\w+", name.text.lower())) for name in root.findall("part-list/score-part/part-name") if name.text]
    staves = [max([int(count.text) for count in part.iter("staves")], default=1) for part in root.findall("part")]
    return (staves in ([2], [3], [1, 1]) and len(names) == len(staves) and not written_by_the_pdf_reader(text)
            and all(name & PIANO_NAMES and name <= PIANO_NAMES | HANDS for name in names))


def reduce(score: bytes, measures: tuple[int, int] | None, keep: Iterable[tuple[int, Fraction, str, Fraction]] = ()) -> bytes:
    if len({tuple(bar.get("number") for bar in part.findall("measure")) for part in ET.fromstring(musicxml_text(score)).findall("part")}) > 1:
        raise PianoError(PARTS_DO_NOT_LINE_UP)
    index, repaired = index_and_copy(score)
    owners = {segment.index: (measure, segment.start, following.start if following else None)
              for measure in index.measures
              for segment, following in zip(measure.segments, measure.segments[1:] + [None])}
    first = index.select(*measures)[0].index if measures else 1
    last = index.measure(measures[1]).last_index if measures else max(owners)
    source = ET.fromstring(repaired)
    write_exact_lengths(source)
    mark_tremolos(source)
    parts = _parts(source, (first, last))
    kept: dict[int, list[tuple[Fraction, pitch.Pitch, float]]] = {}
    for number, offset, name, length in keep:
        kept.setdefault(number, []).append((offset, _m21_pitch(name), float(length)))
    reference = next(iter(parts.values()))
    flat_key = _signatures(parts.values(), owners[first][0], 0)[0].sharps < 0
    right_hand, left_hand = stream.Part(), stream.Part()
    previous_lead = None
    with_words = _with_words(parts)
    singer = _singer(source, parts, with_words)
    carried: dict = {}
    loudness = ""
    in_force = None, None
    for number, ref in enumerate(reference.measures):
        bar = {name: part.measures[number] for name, part in parts.items()}
        owner, start, end = owners[first + number]
        before, in_force = in_force, _signatures(parts.values(), owner, number)
        new = [sign for sign, earlier in zip(in_force, before) if sign and _written_as(sign) != _written_as(earlier)]
        whole_bar = in_force[1].barDuration.quarterLength if in_force[1] else ref.barDuration.quarterLength
        if len(owner.segments) > 1:
            whole_bar = opFrac((owner.content_length if end is None else end) - start)
        playing = [part for part in parts.values() if part.measures[number].recurse().notes]
        length = max(part.end(number, whole_bar) for part in playing or parts.values()) or whole_bar
        here = [(float(offset - start), found, length) for offset, found, length in kept.get(owner.number, [])
                if start <= offset and (end is None or offset < end)]
        context = (bar, parts, ref, (new, in_force[1], length),
                   owner.number, here, flat_key, previous_lead, number == 0, carried, with_words, singer, loudness)
        made = _reduce_bar(*context)
        if any(_is_unwritable(element.duration) for hand in made[:2] for element in hand.recurse().notesAndRests):
            made = _reduce_bar(*context, rhythms_apart=True)
        right, left, previous_lead, carried, loudness = made
        right_hand.append(right)
        left_hand.append(left)
    for hand in (right_hand, left_hand):
        _pair_ties(hand)
    out = stream.Score([right_hand, left_hand])
    out.insert(0, layout.StaffGroup([right_hand, left_hand], symbol="brace", name="Piano"))
    for hand in (right_hand, left_hand):
        _notate(hand)
        bar = _unwritable_bar(hand)
        if bar is not None:
            span = (index.name_of(owners[first][0].number), index.name_of(owners[last][0].number))
            raise PianoError(UNWRITABLE_BAR.format(first=span[0], last=span[1], name=index.name_of(bar)))
    exporter = GeneralObjectExporter(out)
    exporter.makeNotation = False
    root = ET.fromstring(exporter.parse())
    give_every_part_the_lines_of(source.find("part").findall("measure"), first - 1, last - 1, root)
    _drop_signs_without_a_name(root)
    for part in root.findall("part"):
        drop_repeated_signs(part.findall("measure"))
    give_each_hand_its_clefs(root)
    beam_score(root)
    write_marked_tremolos(root)
    opening = owners[first][0]
    if opening.number == 1 and opening.declared_length is None:
        for part in root.findall("part"):
            part.find("measure").set("implicit", "yes")
    reduced = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return with_fact(reduced, NUMBERED_AS_PRINTED) if opening.number == 1 else reduced


def _drop_signs_without_a_name(root: ET.Element) -> None:
    for written in root.iter("note"):
        for sign in written.findall("accidental"):
            if sign.text == "other":
                written.remove(sign)


def _unwritable_bar(hand: stream.Part) -> int | None:
    return next((measure.number for measure in hand.getElementsByClass(stream.Measure) for element in measure.recurse().notesAndRests
                 if _is_unwritable(element.duration) or (element.duration.type == "complex" and not element.isRest)), None)


def _is_unwritable(length: duration.Duration) -> bool:
    return bool(UNWRITABLE_LENGTHS & {length.type, *(group.durationNormal.type for group in length.tuplets)})


def _notate(hand: stream.Part) -> None:
    for measure in hand.getElementsByClass(stream.Measure):
        measure.flattenUnnecessaryVoices(inPlace=True)
    for measure in hand.getElementsByClass(stream.Measure):
        for written in (measure, *measure.voices):
            if not written.streamStatus.tuplets:
                makeNotation.makeTupletBrackets(written, inPlace=True)
                _leave_out_numbers_over_unlike_groups(written)
    hand.splitAtDurations(recurse=True)


def _leave_out_numbers_over_unlike_groups(written: stream.Stream) -> None:
    under = []
    for group in (group for element in written.notesAndRests for group in element.duration.tuplets[:1]):
        under = [group] if group.type == "start" else under + [group]
        if group.type == "stop" and any(each.numberNotesActual % under[0].numberNotesActual for each in under):
            under[0].type = group.type = None


def _pair_ties(part: stream.Part) -> None:
    heads = []
    for n in part.recurse().notes:
        start = opFrac(n.getOffsetInHierarchy(part))
        heads += [(start, opFrac(start + n.quarterLength), written) for written in (n.notes if n.isChord else [n])]
    kind = lambda w: w.tie.type if w.tie else None
    starts = {(s, w.pitch.ps) for s, _, w in heads if kind(w) in ("stop", "continue")}
    ends = {(e, w.pitch.ps) for _, e, w in heads if kind(w) in ("start", "continue")}
    last = opFrac(part.highestTime)
    for s, e, w in heads:
        goes = kind(w) in ("start", "continue") and ((e, w.pitch.ps) in starts or e == last)
        comes = kind(w) in ("stop", "continue") and ((s, w.pitch.ps) in ends or s == 0)
        w.tie = _edge_tie(comes, goes)


def _edge_tie(comes_in: bool, goes_out: bool):
    if comes_in and goes_out:
        return tie.Tie("continue")
    return tie.Tie("stop") if comes_in else tie.Tie("start") if goes_out else None


class _Part:
    def __init__(self, part: stream.Part, name: str, family: str, hand: str):
        self.measures = list(part.getElementsByClass(stream.Measure))
        self.times = [m.timeSignature or m.getContextByClass(meter.TimeSignature) for m in self.measures]
        self.keys = [m.keySignature or m.getContextByClass(key.KeySignature) or key.KeySignature(0) for m in self.measures]
        self.name, self.family, self.hand = name, family, hand

    def end(self, number: int, whole_bar: float) -> float:
        bar = self.measures[number].recurse()
        return max((whole_bar if e.isRest and e.fullMeasure in (True, "always") else opFrac(e.getOffsetInHierarchy(bar.srcStream) + e.quarterLength)
                    for e in bar.notesAndRests if not e.duration.isGrace), default=0)


def _family(part: stream.Part, inst: instrument.Instrument) -> str:
    family = type(inst).__name__
    if family in FAMILIES:
        return family
    for name in (inst.instrumentName, part.partName):
        try:
            return type(instrument.fromString(name)).__name__ if name else family
        except instrument.InstrumentException:
            continue
    return family


def _signatures(parts: Collection[_Part], bar: Measure, number: int) -> tuple[key.KeySignature, meter.TimeSignature | None]:
    written = [part.times[number] for part in parts if part.times[number]]
    shared = next((time for time in written if f"{time.numerator}/{time.denominator}" == bar.meter), None)
    keys = Counter(part.keys[number].sharps for part in parts)
    return key.KeySignature(max(keys, key=keys.get)), shared or (meter.TimeSignature(bar.meter) if bar.meter else None)


def _written_as(sign: key.KeySignature | meter.TimeSignature | None) -> tuple:
    return (sign.sharps,) if isinstance(sign, key.KeySignature) else (sign.ratioString, sign.symbol) if sign else ()


def _without_signs_the_version_leaves_out(root: ET.Element) -> str:
    for holder, sign in ((".//harmony/..", "harmony"), (".//metronome/..", "metronome"), (".//notations[@print-object='no']", "ornaments")):
        for parent in root.findall(holder):
            for mark in parent.findall(sign):
                parent.remove(mark)
    for bar in root.findall("part/measure"):
        for drum in bar.findall("note[unpitched]"):
            if drum.find("chord") is None and drum.find("grace") is None:
                drum.find("unpitched").tag = "rest"
            else:
                bar.remove(drum)
    for marks in root.iter("dynamics"):
        for words in marks.findall("other-dynamics"):
            if (words.text or "").strip():
                words.tag = WORDS_BY_THE_NAME_MUSIC21_READS
            else:
                marks.remove(words)
    for part in root.findall("part"):
        if {sign.text for sign in part.findall(".//clef/sign")} == {"TAB"}:
            _read_tablature_as_it_sounds(part)
    return ET.tostring(root, encoding="unicode")


def _read_tablature_as_it_sounds(part: ET.Element) -> None:
    for attributes in part.iter("attributes"):
        for transpose in attributes.findall("transpose"):
            attributes.remove(transpose)


def _parts(root: ET.Element, positions: tuple[int, int]) -> dict[str, _Part]:
    put_each_voice_on_the_staff_of_its_hand(root)
    parsed = _parsed(_without_signs_the_version_leaves_out(root))
    excerpt = parsed.measures(positions[0] - 1, positions[1], indicesNotNumbers=True)
    try:
        excerpt = excerpt.toSoundingPitch()
    except pitch.AccidentalException as error:
        raise PianoError(QUARTER_TONES) from error
    if not any(part.flatten().pitches for part in parsed.parts if not _is_drums(part)):
        raise PianoError(ONLY_DRUMS)
    every_part = [(part, part.getInstrument()) for part in excerpt.parts if not _tablature_of_another_staff(part, parsed.parts) and not _is_drums(part)]
    found = [(part, inst) for part, inst in every_part if part.flatten().pitches] or every_part
    families = [_family(part, inst) for part, inst in found]
    parts = {}
    for (part, inst), family in zip(found, families):
        name = str(len(parts))
        parts[name] = _Part(part, name, family, _printed_hand(part, parsed.parts))
    return parts


def _is_drums(part: stream.Part) -> bool:
    return isinstance(part.getInstrument(), instrument.UnpitchedPercussion)


def _printed_hand(part: stream.Part, parts: Iterable[stream.Part]) -> str:
    staves = Counter(str(staff.id).partition("-Staff")[0] for staff in parts)
    player, _, staff = str(part.id).partition("-Staff")
    return {"1": "R", "2": "L"}.get(staff, "") if staves[player] == 2 and list(staves.values()).count(2) == 1 else ""


def _parsed(score: str) -> stream.Score:
    try:
        parsed = converter.parseData(score, format="musicxml")
    except (ValueError, OverflowError, Music21Exception) as error:
        raise PianoError(UNREADABLE) from error
    if not all(abs(p.alter) <= MOST_SIGNS for p in parsed.flatten().pitches):
        raise PianoError(UNREADABLE)
    return parsed


def _tablature_of_another_staff(part: stream.Part, parts: Iterable[stream.Part]) -> bool:
    of_one_player = [staff for staff in parts if str(staff.id).partition("-Staff")[0] == str(part.id).partition("-Staff")[0]]
    notated = [staff for staff in of_one_player if not staff[clef.TabClef]]
    return bool(notated) and part.id not in {staff.id for staff in notated}


def _m21_pitch(name: str) -> pitch.Pitch:
    letter, octave, alter = spelled(name)
    return pitch.Pitch(f"{letter}{'#' * alter if alter > 0 else '-' * -alter}{octave}")


def _attacks(measure: stream.Measure) -> list:
    return [n for n in measure.recurse().notes if not (n.tie and n.tie.type in ("stop", "continue"))]


def _rhythm(measure: stream.Measure) -> list[float]:
    return [round(float(n.getOffsetInHierarchy(measure)), 3) for n in _attacks(measure)]


def _similar(a: list[float], b: list[float]) -> bool:
    return len(set(a) & set(b)) >= 0.8 * max(len(a), len(b))


def _respell(p: pitch.Pitch, flat_key: bool) -> pitch.Pitch:
    if p.accidental is None or abs(p.alter) <= 2:
        return p
    q = p.simplifyEnharmonic(mostCommon=True)
    if flat_key and q.accidental is not None and q.accidental.name == "sharp":
        q = q.getHigherEnharmonic()
    return q


def _beat(signature: meter.TimeSignature | None) -> float | Fraction:
    if signature is None:
        return 1.0
    try:
        return opFrac(signature.beatDuration.quarterLength)
    except meter.TimeSignatureException:
        return opFrac(beat_length(signature.numerator, signature.denominator))


@dataclass(eq=False)
class _Note:

    start: float
    end: float
    pitch: pitch.Pitch
    line: str
    comes_in: bool
    goes_out: bool
    keep: bool = False
    hand: str = ""
    printed_hand: str = ""
    away: float = 0.0
    voice: int = 0
    figure: tuple | None = None
    rolled: bool = False
    tremolo: tuple[int, str] | None = None
    pinned: bool = False
    let_go: bool = False
    repeated: int = 0
    highest: bool = False
    lowest: bool = False
    outer: bool = False
    spare: bool = False
    names: list = field(default_factory=list)
    graces: list = field(default_factory=list)
    printed: duration.Duration | None = None

    @property
    def ps(self) -> float:
        return self.pitch.ps


def _sounding(measure: stream.Measure, line: str, hand: str = "") -> list[_Note]:
    found: list[_Note] = []
    waiting: list = []
    first_half: list[_Note] = []
    for n in measure.recurse().notes:
        start = opFrac(n.getOffsetInHierarchy(measure))
        if n.duration.isGrace:
            waiting.append((start, n))
            continue
        end = opFrac(start + n.quarterLength)
        tremolo, repeated = _tremolo(n), _repeated(n)
        if tremolo and tremolo[1] == "stop":
            for m in first_half:
                m.end = end
            start = first_half[0].start
        already = len(found)
        for p in n.pitches:
            kind = (n.getTie(p) if n.isChord else n.tie)
            kind = kind.type if kind else None
            before = None if tremolo else next((f for f in found if f.ps == p.ps and f.end == start and f.goes_out), None)
            if before is not None and kind in ("stop", "continue"):
                before.end, before.goes_out = end, kind == "continue"
                before.repeated = repeated if repeated == before.repeated else 0
            else:
                found.append(_Note(start, end, copy.deepcopy(p), line, kind in ("stop", "continue"), kind in ("start", "continue"), names=[(line, p.ps)], printed_hand=hand,
                                   voice=id(n.activeSite), rolled=any(isinstance(sign, expressions.ArpeggioMark) for sign in n.expressions), tremolo=tremolo, repeated=repeated, printed=n.duration))
        if tremolo and tremolo[1] == "start":
            first_half = found[already:]
        for n in found[already:] if tremolo else ():
            n.figure = line, start, "tremolo"
        if waiting:
            found[-1].graces = [(grace, found[-1].ps) for at, grace in waiting if at == start]
            waiting = []
    _find_figures(found)
    return found


def _tremolo(n: note.NotRest) -> tuple[int, str] | None:
    written = n.notes[0] if n.isChord else n
    return strokes_and_kind(written.style.color) if written.hasStyleInformation else None


def _repeated(n: note.NotRest) -> int:
    return next((sign.numberOfMarks + FLAGS.get(n.duration.type, 0) for sign in n.expressions if isinstance(sign, expressions.Tremolo)), 0)


def _write_repeats(element: note.GeneralNote, repeated: int) -> None:
    strokes = repeated - FLAGS.get(element.duration.type, 0) if repeated else 0
    element.expressions = [sign for sign in element.expressions if not isinstance(sign, expressions.Tremolo)]
    if strokes > 0:
        sign = expressions.Tremolo()
        sign.numberOfMarks = strokes
        element.expressions.append(sign)


def _repeat_only_what_the_whole_hand_repeats(hand: list[_Note]) -> None:
    together = {n: [m for m in hand if m.start < n.end and n.start < m.end] for n in hand if n.repeated}
    while unlike := [n for n, others in together.items() if n.repeated and (_width(others) > OCTAVE or any(m.repeated != n.repeated for m in others))]:
        for n in unlike:
            n.repeated = 0


def _write_out(tremolo: list[_Note]) -> list[_Note]:
    struck = []
    for n in tremolo:
        strokes, kind = n.tremolo
        length = opFrac(Fraction(1, 2**strokes))
        starts = [n.start + 2 * length * stroke + length * (kind == "stop") for stroke in range(math.ceil((n.end - n.start) / (2 * length)))]
        struck += [replace(n, start=opFrac(start), end=opFrac(start + length), tremolo=None, graces=n.graces if start == n.start else [],
                           comes_in=n.comes_in and start == n.start, goes_out=n.goes_out and start + length == n.end) for start in starts if start < n.end]
    return struck


def _write_out_where(notes: list[_Note], meets: Callable[[_Note, _Note], bool]) -> list[_Note]:
    pairs: dict[tuple, list[_Note]] = {}
    for n in notes:
        if n.tremolo:
            pairs.setdefault((n.start, n.end, n.tremolo[0]), []).append(n)
    broken = [pair for pair in pairs.values() if len({n.tremolo[1] for n in pair}) < 2 or not _writable(pair[0].start, (pair[0].start + pair[0].end) / 2)
              or any(m not in pair and m.start < n.end and n.start < m.end and meets(n, m) for n in pair for m in notes)]
    left = [n for n in notes if not any(n in pair for pair in broken)]
    return left + [short for pair in broken for short in _write_out(pair)]


def _find_figures(notes: list[_Note]) -> None:
    for voice, line in groupby(sorted((n for n in notes if not n.tremolo), key=lambda n: (n.voice, n.start)), key=lambda n: n.voice):
        runs: list[list[list[_Note]]] = [[]]
        for _, together in groupby(line, key=lambda n: n.start):
            here = list(together)
            before = runs[-1][-1][0] if runs[-1] else None
            if before is None or (before.end, before.end - before.start) != (here[0].start, here[0].end - here[0].start):
                runs.append([])
            runs[-1].append(here)
        for place, run in enumerate(runs):
            if len(run) >= FIGURE and run[0][0].end - run[0][0].start <= SHORT_NOTE:
                for n in chain.from_iterable(run):
                    n.figure = voice, place


def _start_of(p: pitch.Pitch, offset: float, notes: list[_Note]) -> float:
    return next((n.start for n in notes if n.ps == p.ps and abs(n.start - offset) <= TOLERANCE), offset)


def _sung_until(n: _Note, tune: list) -> float:
    end = n.start
    for element in tune:
        if element.pitch.ps == n.ps and opFrac(element.offset) == end:
            end = opFrac(end + element.quarterLength)
    return end


def _before(n: _Note, carried: dict) -> tuple[str, bool] | None:
    return next((carried[name] for name in n.names if name in carried), None) if n.comes_in else None


def _merge_unisons(notes: list[_Note], rhythms_apart: bool) -> list[_Note]:
    result: list[_Note] = []
    for n in sorted(notes, key=lambda n: (n.start, -n.end)):
        held = next((m for m in result if m.ps == n.ps and m.start <= n.start < m.end), None)
        if held is None or rhythms_apart and held.start < n.start:
            result.append(n)
        elif held.start == n.start:
            held.goes_out = held.goes_out or (n.goes_out and n.end == held.end)
            held.comes_in, held.pinned = held.comes_in and n.comes_in, held.pinned and n.pinned
            held.keep, held.names, held.graces = held.keep or n.keep, held.names + n.names, held.graces or n.graces
            held.repeated = held.repeated or (n.repeated if n.end == held.end else 0)
        else:
            if held.end >= n.end:
                n.goes_out = held.goes_out or (n.goes_out and held.end == n.end)
                n.repeated = n.repeated if held.end == n.end else 0
                n.end, n.names = held.end, n.names + held.names
            held.end, held.goes_out = n.start, False
            result.append(n)
    return result


def _unwritable_lengths(notes: list[_Note]) -> int:
    edges = sorted({edge for n in notes for edge in (n.start, n.end)})
    return sum(_is_unwritable(duration.Duration(opFrac(until - time))) for time, until in pairwise(edges) if _sounding_at(notes, time))


def _lowest(notes: Iterable[tuple[float, float, float]]) -> dict[float, float]:
    notes = list(notes)
    sounding = {time: [ps for start, end, ps in notes if start <= time < end] for time in {edge for start, end, _ in notes for edge in (start, end)}}
    return {time: min(here) for time, here in sounding.items() if here}


def _on_top(notes: list[_Note]) -> Counter:
    longest: Counter = Counter()
    for time, until in pairwise(sorted({edge for n in notes for edge in (n.start, n.end)})):
        here = [n for n in notes if n.start <= time < n.end]
        for line in {n.line for n in here if n.ps == max(m.ps for m in here)}:
            longest[line] += until - time
    return longest


def _with_words(parts: dict[str, _Part]) -> str | None:
    return next((name for name, part in parts.items() if any(n.lyrics for bar in part.measures for n in bar.recurse().notes)), None)


def _singer(source: ET.Element, parts: dict[str, _Part], singer: str | None) -> str | None:
    if singer is None or sum(part.find("measure/note/lyric") is not None for part in source.findall("part")) != 1:
        return None
    bars = [_on_top([n for name, part in parts.items() for n in _sounding(part.measures[number], name)])
            for number, bar in enumerate(parts[singer].measures) if bar.recurse().notes]
    return singer if sum(on_top[singer] for on_top in bars) >= SUNG_ON_TOP * sum(max(on_top.values()) for on_top in bars) else None


def _is_the_bass(n: _Note, bass: dict[float, float]) -> bool:
    return any(n.ps == low and n.start <= time < n.end for time, low in bass.items())


def _thin(notes: list[_Note]) -> list[_Note]:
    lowest = {n.start: n for n in sorted(notes, key=lambda n: -n.ps)}
    kept = []
    for n in sorted(notes, key=lambda n: (-n.ps, not n.pinned)):
        octave = next((m for m in kept if not n.tremolo and not m.tremolo and m.pitch.pitchClass == n.pitch.pitchClass and m.start == n.start and m.end == n.end), None)
        if octave is None or (n.goes_out and not octave.goes_out if octave.ps == n.ps else
                              n.pinned or n.keep or n.lowest or lowest[n.start] is n and not octave.pinned):
            kept.append(n)
        else:
            octave.graces = octave.graces or n.graces
    return [n for n in notes if n in kept]


def _ties(notes: list[_Note]) -> int:
    edges = sorted({n.start for n in notes} | {n.end for n in notes})
    return sum(bisect_left(edges, n.end) - bisect_right(edges, n.start) for n in notes)


def _sounding_at(notes, t) -> list[float]:
    return [n.ps for n in notes if n.start <= t < n.end]


def _voices(notes: list[_Note], one: bool, rhythms_apart: bool) -> list[list[_Note]]:
    if not one and any(n.tremolo for n in notes) and not all(n.tremolo for n in notes):
        apart = [[n for n in notes if n.tremolo], [n for n in notes if not n.tremolo]]
        return sorted(apart, key=lambda voice: -sum(n.ps for n in voice) / len(voice))
    return _split(notes, one, rhythms_apart)[1]


def _split(notes: list[_Note], one: bool, rhythms_apart: bool) -> tuple[float, list[list[_Note]]]:
    best = (float("inf") if rhythms_apart else float(_ties(notes)), [notes] if notes else [])
    if one:
        return best
    lines: dict[str, list[_Note]] = {}
    for n in notes:
        lines.setdefault(n.line, []).append(n)
    order = sorted(lines.values(), key=lambda line: sum(n.ps for n in line) / len(line))
    splits = [([n for line in order[:k] for n in line], [n for line in order[k:] for n in line]) for k in range(1, len(order))]
    edges = sorted({n.start for n in notes} | {n.end for n in notes})
    held = [n for n in notes if bisect_left(edges, n.end) > bisect_right(edges, n.start)]
    splits.append((held, [n for n in notes if n not in held]))
    if rhythms_apart:
        splits += [(line, [n for n in notes if n not in line]) for line in order]
    for a, b in splits:
        if not a or not b:
            continue
        lower, upper = sorted((a, b), key=lambda v: sum(n.ps for n in v) / len(v))
        crossed = sum(
            1 for t in {n.start for n in notes}
            if (u := _sounding_at(upper, t)) and (d := _sounding_at(lower, t)) and min(u) < max(d)
        )
        cost = _ties(lower) + _ties(upper) + 0.5 + 2 * crossed
        if rhythms_apart:
            cost += UNWRITABLE * (_unwritable_lengths(lower) + _unwritable_lengths(upper))
        if cost < best[0]:
            best = (cost, [upper, lower])
    return best


@dataclass(frozen=True)
class _Way:

    cost: float
    hands: tuple[str, ...] = ()
    let_go: tuple[tuple[int, tuple[str, float]], ...] = ()
    last: tuple[tuple[str | tuple, tuple[frozenset[str], float]], ...] = ()
    places: tuple[tuple[float, float, float], ...] = ((0, 0, -1), (0, 0, -1))


def _hands(notes: list[_Note], waiting: list[_Note], beat: float) -> list[_Note]:
    notes = sorted(notes, key=lambda n: (n.start, n.ps))
    _mark_outer_and_spare(notes)
    ways = [_Way(0.0)]
    for moment, together in groupby(notes, key=lambda n: n.start):
        struck = list(together)
        sounding = [place for place, n in enumerate(notes) if n.start <= moment < n.end]
        tried: dict[tuple, tuple[list[_Note], dict[int, tuple[str, float]], float]] = {}
        found: dict[tuple, _Way] = {}
        for way in ways:
            for hands in _ways_to_strike(struck):
                following = _strike(way, struck, hands, moment)
                taken = [(side, tuple(place for place in sounding if following.hands[place] == side)) for side in "LR"]
                for side, places in taken:
                    if (side, places) not in tried:
                        tried[side, places] = _reached(side, {place: notes[place] for place in places}, moment)
                (left, gone, effort), (right, gone_too, effort_too) = (tried[hand] for hand in taken)
                gone = gone | gone_too
                crossed = OUT_OF_REACH * bool(left and right and _heights(left)[-1] > _heights(right)[0])
                places = tuple(_place(before, kept, moment) for before, kept in zip(way.places, (left, right)))
                leaps = LEAP * sum(_is_a_leap(before, after) for before, after in zip(way.places, places))
                following = replace(following, cost=following.cost + effort + effort_too + crossed + leaps, let_go=(*following.let_go, *gone.items()), places=places,
                                    hands=tuple("" if place in gone else side for place, side in enumerate(following.hands)))
                state = tuple(following.hands[place] for place in sounding), following.last, following.places
                if state not in found or following.cost < found[state].cost:
                    found[state] = following
        ways = sorted(found.values(), key=lambda way: way.cost)[:WAYS_KEPT]
    let_go, alone = dict(ways[0].let_go), []
    bass = _lowest((n.start, n.end, n.ps) for n in notes) if let_go else {}
    for place, n in enumerate(notes):
        n.hand, until = let_go.get(place, (ways[0].hands[place], n.end))
        if until < n.end:
            again = _alone_below(n, until, bass)
            (waiting if again is None else alone).append(replace(n, start=until if again is None else again, comes_in=False, pinned=False, let_go=again is None, graces=[]))
            n.end, n.let_go = until, True
    kept = [n for n in notes if n.end > n.start]
    if alone:
        return _hands([*kept, *alone], waiting, beat)
    for together in (list(group) for _, group in groupby(sorted(kept, key=lambda n: (n.hand, n.start)), key=lambda n: (n.hand, n.start))):
        struck = [n for n in together if not n.comes_in]
        if _width(struck) > TENTH and _can_be_rolled(struck):
            for n in struck:
                n.rolled = True
    for n in sorted(waiting, key=lambda n: (n.start - n.end, n.ps)):
        kept += _taken_up(n, kept, beat)
    return kept


def _alone_below(n: _Note, after: float, bass: dict[float, float]) -> float | None:
    others = [time for time, low in bass.items() if low != n.ps]
    return min((time for time, low in bass.items() if low == n.ps and after <= time and min([n.end, *(other for other in others if other > time)]) - time >= QUARTER), default=None)


def _taken_up(n: _Note, kept: list[_Note], beat: float) -> list[_Note]:
    for side in sorted("LR", key=lambda side: side != n.hand):
        struck = {m.start for m in kept if m.hand == side and m.start > n.start and not m.comes_in and _on(m.start, beat)} | (set() if n.let_go else {n.start})
        for start in sorted(moment for moment in struck if moment < n.end):
            again = replace(n, start=start, hand=side)
            until = _free_until(again, [m for m in kept if m.start < n.end and start < m.end])
            if until - start >= QUARTER and _width([n, *(m for m in kept if m.hand == side and abs(m.start - start) <= SHORT_NOTE)]) <= TENTH:
                return [replace(again, end=until, let_go=until < n.end)]
    return []


def _free_until(n: _Note, together: list[_Note]) -> float:
    if n.tremolo or any(m.start <= n.start and m.pitch.pitchClass == n.pitch.pitchClass for m in together):
        return n.start
    for moment in sorted({max(m.start, n.start) for m in together}):
        here = [m for m in together if m.start <= moment < m.end]
        own, others = [m for m in here if m.hand == n.hand], [m for m in here if m.hand != n.hand]
        if (any(m.ps == n.ps or m.figure or m.tremolo or m.repeated != n.repeated for m in own) or _width([n, *own]) > NINTH or len(own) + 1 >= FINGERS
                or any(m.ps <= n.ps if n.hand == "L" else m.ps >= n.ps for m in others)):
            return moment
    return n.end


def _place(before: tuple[float, float, float], kept: list[_Note], moment: float) -> tuple[float, float, float]:
    heights = _heights(n for n in kept if _is_struck(n, moment))
    return (heights[0], heights[-1], moment) if heights else before


def _is_a_leap(before: tuple[float, float, float], after: tuple[float, float, float]) -> bool:
    return 0 <= before[2] < after[2] <= before[2] + SHORT_NOTE and max(before[1], after[1]) - min(before[0], after[0]) > TENTH


def _mark_outer_and_spare(notes: list[_Note]) -> None:
    for moment in {edge for n in notes for edge in (n.start, n.end)}:
        here = [n for n in notes if n.start <= moment < n.end]
        heights = _heights(here)
        for n in here:
            n.lowest, n.highest = n.lowest or n.ps == heights[0], n.highest or n.ps == heights[-1]
            n.outer = n.outer or n.start == moment and n.ps in (heights[0], heights[-1])
    lowest_struck = {n.start: n for n in reversed(notes)}
    middle = sum(_heights(notes)) / max(len(notes), 1)
    for n in sorted(notes, key=lambda n: abs(n.ps - middle)):
        n.spare = not (n.tremolo or n.lowest or n.highest or n is lowest_struck[n.start] or n.keep or n.graces) and any(
            m is not n and not m.spare and m.pitch.pitchClass == n.pitch.pitchClass and m.start <= n.start and m.end >= n.end
            and (m.start == n.start and m.comes_in <= n.comes_in or m.highest) for m in notes)


def _ways_to_strike(struck: list[_Note]) -> Iterable[tuple[str, ...]]:
    return dict.fromkeys(tuple(n.hand if n.pinned else "L" if place < split else "R" for place, n in enumerate(struck))
                         for split in range(len(struck) + 1))


def _strike(way: _Way, struck: list[_Note], hands: tuple[str, ...], moment: float) -> _Way:
    cost = way.cost + sum(n.away for n, hand in zip(struck, hands) if hand != n.hand)
    last = dict(way.last)
    for line in {n.figure or n.line for n in struck}:
        own = [(n, hand) for n, hand in zip(struck, hands) if (n.figure or n.line) == line]
        now = frozenset(hand for _, hand in own)
        if line in last and last[line][0] != now or len(now) > 1 and own[0][0].tremolo:
            cost += TORN if isinstance(line, tuple) else 2 if last[line][1] >= moment else 1
        last[line] = now, max(n.end for n, _ in own)
    return replace(way, cost=cost, hands=way.hands + hands, last=tuple(sorted(last.items(), key=str)))


def _reached(side: str, hand: dict[int, _Note], moment: float) -> tuple[list[_Note], dict[int, tuple[str, float]], float]:
    cost, gone = 0.0, {}
    hand = {place: n for place, n in hand.items() if _is_struck(n, moment) or n.end - n.start > SHORT_NOTE}
    while (place := _next_to_go(side, hand, moment)) is not None:
        n = hand.pop(place)
        gone[place] = side, moment
        cost += LEFT_OUT if _is_struck(n, moment) else LET_GO + n.end - moment
    struck = {place: n for place, n in hand.items() if _is_struck(n, moment)}
    if not _can_be_rolled(struck.values()):
        for place in _beyond_reach(side, struck):
            hand.pop(place)
            gone[place] = side, moment
            cost += OUT_OF_REACH
    kept = list(hand.values())
    struck = [n for n in kept if _is_struck(n, moment)]
    outer = (min if side == "L" else max)(kept, key=lambda n: n.ps, default=None)
    beyond_reach = sum(abs(n.ps - outer.ps) > TENTH for n in kept)
    far = OUT_OF_REACH if outer in struck else LEFT_TO_THE_PEDAL
    cost += far * beyond_reach or STRETCHED * (_width(kept) > NINTH)
    cost += max(len(set(_heights(kept))) - 4, 0) + HOLDING * bool(struck) * (len(kept) - len(struck))
    beyond = (lambda n: min(max(n.ps - HIGHEST_LEFT_HAND, 0) / 4, 2)) if side == "L" else (lambda n: BELOW_THE_RIGHT_HAND * (n.ps < LOWEST_RIGHT_HAND))
    return kept, gone, cost + sum(beyond(n) for n in kept if n.start == moment and n.printed_hand != side)


def _can_be_rolled(struck: Collection[_Note]) -> bool:
    return all(n.end - n.start >= QUARTER and not n.tremolo for n in struck)


def _beyond_reach(side: str, struck: dict[int, _Note]) -> list[int]:
    if not struck:
        return []
    outer = (min if side == "L" else max)(n.ps for n in struck.values())
    return [place for place, n in struck.items() if abs(n.ps - outer) > TENTH and not (n.keep or n.outer or n.tremolo or n.graces)]


def _next_to_go(side: str, hand: dict[int, _Note], moment: float) -> int | None:
    wide = _width(hand.values()) > TENTH
    if not wide and len(set(_heights(hand.values()))) <= FINGERS:
        return None
    struck = {place: n for place, n in hand.items() if _is_struck(n, moment)}
    anchor = _heights(hand.values())[0 if side == "L" else -1]
    spare = [place for place, n in struck.items() if n.spare and len(struck) > 1 and (not wide or abs(n.ps - anchor) > TENTH)]
    first = max(spare, key=lambda place: abs(hand[place].ps - anchor), default=None)
    if not wide or not struck or _width(struck.values()) > TENTH or (
            len(spare) < len(struck) and _width(n for place, n in hand.items() if place not in spare) <= TENTH):
        return first
    middle = sum(_heights(struck.values())) / len(struck)
    held = [place for place, n in hand.items() if place not in struck and not (n.keep or n.highest or n.lowest)]
    far = max(held, key=lambda place: abs(hand[place].ps - middle), default=None)
    return far if far is not None and _width([hand[far], *struck.values()]) > TENTH else first


def _is_struck(n: _Note, moment: float) -> bool:
    return bool(n.tremolo) or n.start == moment and not n.comes_in


def _heights(notes: Iterable[_Note]) -> list[float]:
    return sorted(n.ps for n in notes)


def _width(notes: Iterable[_Note]) -> float:
    heights = _heights(notes)
    return heights[-1] - heights[0] if heights else 0


def _is_one_symbol(length: float) -> bool:
    return note.Rest(quarterLength=length).duration.type not in ("complex", "inexpressible")


def _lengths(start: float, end: float, beat: float, length: float, note: bool = False) -> list[float]:
    pieces, t = [], start
    while t < end:
        if t == 0 and end == length and not note and _is_one_symbol(length):
            size = length
        elif _on(t, beat) and t + beat <= end:
            whole = [beat * 2**k * dots for k in range(4) for dots in ((1, 1.5) if note else (1,))]
            size = max(s for s in whole if _on(t, s) and t + s <= end)
        else:
            limit = min(end, (t // beat + 1) * beat)
            sizes = _sizes(t, limit, beat, note)
            size = sizes[0] if sizes else limit - t
        pieces.append(opFrac(size))
        t = opFrac(t + size)
    return pieces


def _sizes(t: float, limit: float, beat: float, note: bool) -> list[float]:
    t = Fraction(t)
    within = t % Fraction(beat)
    for factor in (1, *TUPLETS):
        bound = limit if factor == 1 else min(limit, t // 1 + 1)
        smallest = Fraction(PLAIN[-1]) * factor
        if not (_on(t, smallest) and _on(bound, smallest)):
            continue
        units = [Fraction(s) * factor for s in PLAIN if Fraction(s) * factor < beat]
        dotted = (1.5, 1) if note and factor == 1 else (1,)
        sizes = [opFrac(unit * dots) for unit in units for dots in dotted]
        return [size for size in sizes if _on(within, size) and t + size <= bound]
    return []


def _on(time: float, grid: float) -> bool:
    return Fraction(time) % Fraction(grid) == 0


def _writable(start: float, end: float) -> bool:
    written = duration.Duration(opFrac(end - start))
    if written.type in ("inexpressible", "complex", "zero") or written.dots > 2:
        return False
    if not written.tuplets:
        return True
    group = Fraction(duration.convertTypeToQuarterLength(written.type)) * written.tuplets[0].numberNotesNormal
    one_group = Fraction(start) // group == math.ceil(Fraction(end) / group) - 1
    return one_group and all(Fraction(t.numberNotesNormal, t.numberNotesActual) in TUPLETS for t in written.tuplets)


def _note_spans(start: float, end: float, beat: float, length: float) -> list[tuple[float, float]]:
    cuts = [start]
    first = opFrac((start // beat + 1) * beat)
    if start % beat and first < end:
        cuts.append(first)
    last = opFrac(end // beat * beat)
    if beat == 1.5 and end % beat and cuts[-1] < last:
        cuts.append(last)
    spans = []
    for c, d in zip(cuts, cuts[1:] + [end]):
        sizes = [opFrac(d - c)] if _writable(c, d) else _lengths(c, d, beat, length, note=True)
        for size in sizes:
            spans.append((c, opFrac(c + size)))
            c = opFrac(c + size)
    return spans


def _voice(notes: list[_Note], length: float, beat: float, flat_key: bool, rhythms_apart: bool) -> stream.Voice:
    voice = stream.Voice()
    notes = _write_out_where(notes, lambda n, m: True)
    times = sorted({0.0, length} | {n.start for n in notes} | {n.end for n in notes})
    for a, b in zip(times, times[1:]):
        here = [n for n in notes if n.start <= a and n.end >= b]
        if not here:
            _rests(voice, a, b, beat, length)
            continue
        here.sort(key=lambda n: n.ps)
        for n in here:
            if n.start == a:
                _insert_graces(voice, n)
        if here[0].tremolo:
            middle = opFrac((a + b) / 2)
            for start, end, kind in ((a, middle, "start"), (middle, b, "stop")):
                half = [n for n in here if n.tremolo[1] == kind]
                element = chord.Chord([_respell(n.pitch, flat_key) for n in half], quarterLength=end - start)
                for n, written in zip(half, element.notes):
                    written.tie = _edge_tie(n.comes_in and kind == "start", n.goes_out and kind == "stop")
                    written.style.color = colour_of(here[0].tremolo[0], kind)
                voice.insert(start, element)
            continue
        pitches = [_respell(n.pitch, flat_key) for n in here]
        for c, d in _note_spans(a, b, beat, length):
            element = chord.Chord(pitches, quarterLength=d - c) if len(pitches) > 1 else note.Note(pitches[0], quarterLength=d - c)
            if (rhythms_apart or _is_unwritable(element.duration)) and here[0].printed and here[0].printed.quarterLength == element.quarterLength:
                element.duration = copy.deepcopy(here[0].printed)
            if any(n.rolled and _is_struck(n, c) for n in here):
                element.expressions.append(expressions.ArpeggioMark())
            _write_repeats(element, min(n.repeated for n in here))
            for n, written in zip(here, element.notes if element.isChord else [element]):
                written.tie = _edge_tie(n.start < c or n.comes_in, n.end > d or n.goes_out)
            voice.insert(c, element)
    return voice


def _copied(printed: note.GeneralNote, with_words: bool = False) -> note.GeneralNote:
    element = copy.deepcopy(printed)
    element.offset = printed.offset
    if not with_words:
        element.lyrics = []
    if not element.isRest and _tremolo(element):
        element.duration = duration.Duration(element.quarterLength)
    return element


def _copied_voice(printed: stream.Stream, length: float) -> stream.Voice:
    voice = stream.Voice()
    for element in printed.notesAndRests:
        if not element.isRest or element.offset + element.quarterLength <= length:
            voice.insert(element.offset, _copied(element))
    voice.makeRests(refStreamOrTimeRange=(0.0, length), fillGaps=True, hideRests=isinstance(printed, stream.Voice), inPlace=True)
    return voice


def _insert_graces(voice: stream.Voice, n: _Note) -> None:
    for grace, height in n.graces:
        grace = copy.deepcopy(grace)
        for p in grace.pitches:
            p.octave += round((n.ps - height) / 12)
        voice.insert(n.start, grace)


def _rests(voice: stream.Stream, start: float, end: float, beat: float, length: float) -> None:
    for size in _lengths(start, end, beat, length):
        rest = note.Rest(quarterLength=size)
        rest.fullMeasure = "auto" if size == length else False
        voice.insert(start, rest)
        start = opFrac(start + size)


def _staff(target: stream.Measure, voices: list[stream.Voice], length: float, beat: float, as_printed: bool) -> None:
    if not voices:
        _rests(target, 0.0, length, beat, length)
        return
    if as_printed or len(voices) == 1:
        for voice in voices:
            target.insert(0, voice)
        return
    upper, lower = voices
    last = max(e.offset for e in lower.notes)
    for voice, stem in ((upper, "up"), (lower, "down")):
        for element in voice.notesAndRests:
            if not element.isRest:
                element.stemDirection = stem
            elif voice is lower and (element.offset > last or not any(
                not e.isRest and e.offset < element.offset + element.quarterLength and element.offset < e.offset + e.quarterLength
                for e in upper.notesAndRests
            )):
                element.style.hideObjectOnPrint = True
        target.insert(0, voice)


def _has_fermata(e: note.GeneralNote) -> bool:
    return any(isinstance(sign, expressions.Fermata) for sign in e.expressions)


def _loudness(bar: dict[str, stream.Measure], tune: str | None, in_force: str) -> list[tuple[float, dynamics.Dynamic]]:
    marks = {name: [(opFrac(mark.getOffsetInHierarchy(measure)), mark) for mark in measure.recurse().getElementsByClass(dynamics.Dynamic)] for name, measure in bar.items()}
    values = {name: tuple(mark.value for _, mark in marks[name]) for name in marks if marks[name]}
    if not values:
        return []
    with_those_of_the_tune = Counter(found for found in values.values() if set(values.get(tune, ())) <= set(found))
    wanted = max(with_those_of_the_tune, key=lambda found: (with_those_of_the_tune[found], len(found)))
    agreed = min((marks[name] for name in values if values[name] == wanted), key=lambda found: found[0][0])
    chosen = []
    for beat in sorted({offset for offset, _ in agreed + marks.get(tune, [])}):
        shared, own = ([mark for offset, mark in found if offset == beat] for found in (agreed, marks.get(tune, [])))
        here = shared if {mark.value for mark in own} < {mark.value for mark in shared} else own
        stands_alone = len({mark.value for mark in here}) == 1
        for mark in here:
            if mark.value != in_force or not stands_alone:
                chosen.append((beat, mark))
            if mark.value in LEVELS:
                in_force = mark.value
    return chosen


def _reduce_bar(bar, parts, ref, context, number, kept, flat_key, previous_lead, first, carried, with_words, singer, in_force, rhythms_apart=False):
    counts = {n: len(_attacks(m)) for n, m in bar.items()}
    playing = [n for n in bar if counts[n]]
    best = max(counts, key=lambda n: (counts[n], sum(p.ps for p in bar[n].pitches) / max(len(bar[n].pitches), 1)))
    if previous_lead in bar and counts[previous_lead] >= 0.6 * counts[best]:
        best = previous_lead
    group = [n for n in bar if counts[n] and _similar(_rhythm(bar[n]), _rhythm(bar[best]))]
    notes = [n for name in bar for n in _sounding(bar[name], name, parts[name].hand)]
    kept = [(_start_of(p, opFrac(offset), notes), p, span) for offset, p, span in kept]
    as_printed = bool(playing) and singer not in playing and all(n.printed_hand and _before(n, carried) in (None, (n.printed_hand, True)) for n in notes)
    bass = _lowest((n.start, n.end, n.ps) for n in notes)
    on_top = _on_top(notes)
    highest = max(playing, key=lambda n: (on_top[n], max(p.ps for p in bar[n].pitches))) if playing else None
    others = [n for n in playing if n not in group]
    busiest = max([counts[n] for n in others] + [0])
    tune = (
        bool(others)
        and not BASS & {parts[n].family for n in group}
        and (counts[best] > busiest or (best == previous_lead and counts[best] >= 0.6 * busiest))
        and highest in group
    )
    if singer in playing:
        tune, best = True, singer
    elif tune:
        best = highest
    tune = tune and not as_printed and (best == singer or not any(map(_tremolo, bar[best].recurse().notes)))
    tune_voice = list(max(bar[best].voices or [bar[best]], key=lambda voice: max((p.ps for p in voice.pitches), default=0)).notesAndRests) if tune else []
    if best != singer and any(bass.get(opFrac(e.offset)) == max(e.pitches).ps < max(_sounding_at(notes, opFrac(e.offset))) for e in tune_voice if e.pitches and not e.duration.isGrace):
        tune, tune_voice = False, []
    lead = best if tune else None
    melody = []
    for source_element in tune_voice:
        element = _copied(source_element, best == singer)
        if element.isChord and not element.duration.isGrace:
            top = max(element.pitches, key=lambda p: p.ps)
            single = note.Note(top, quarterLength=element.quarterLength)
            single.tie, single.beams = element.getTie(top), element.beams
            single.offset, single.lyrics = element.offset, element.lyrics
            single.expressions = [sign for sign in element.expressions if isinstance(sign, expressions.Tremolo)]
            element = single
        melody.append(element)
    sounding = [m for m in melody if not m.isRest and not m.duration.isGrace]

    def tune_at(time: float) -> float | None:
        return next((e.pitch.ps for e in sounding if e.offset <= time < e.offset + e.quarterLength), None)

    signatures, signature_time, length = context
    in_tune = {(opFrac(e.offset), e.pitch.ps) for e in sounding}
    for n in [n for n in notes if n.line == best and (n.start, n.ps) in in_tune]:
        until = _sung_until(n, sounding)
        if until < n.end:
            n.start, n.comes_in, n.hand, n.pinned = until, True, "R", True
            last = next(e for e in sounding if e.pitch.ps == n.ps and opFrac(e.offset + e.quarterLength) == until)
            last.tie = _edge_tie(bool(last.tie and last.tie.type != "start"), True)
        else:
            notes.remove(n)
    for n in notes:
        n.graces = [led for led in n.graces if not any(led[0] is element for element in tune_voice)]
    marked = {(offset, p.ps) for offset, p, _ in kept}
    for n in notes:
        n.keep = (n.start, n.ps) in marked or n.line == with_words != singer
    for offset, p, span in kept:
        if (offset, p.ps) not in in_tune and not any(n.keep and n.start == offset and n.ps == p.ps for n in notes):
            notes.append(_Note(offset, opFrac(min(offset + span, length)), copy.deepcopy(p), "marked", False, False, keep=True))

    lost = []
    for n in notes:
        before = None if n.pinned else _before(n, carried)
        if before is None:
            continue
        n.hand, n.pinned = before
        n.comes_in = n.pinned
        if not n.pinned and not n.keep and not _is_the_bass(n, bass):
            lost.append(n)
    notes = _merge_unisons(_write_out_where([n for n in notes if n not in lost], lambda n, m: n.ps == m.ps), rhythms_apart)
    above_the_cut = {}
    for n in notes:
        ceiling = tune_at(n.start)
        above_the_cut[id(n)] = n.ps - max((ceiling if ceiling is not None else max(_sounding_at(notes, n.start))) - 12, LOWEST_RIGHT_HAND)
    for n in notes:
        together = [above_the_cut[id(m)] for m in notes if m is n or n.figure and m.figure == n.figure]
        above = sum(together) / len(together)
        n.away = OUT_OF_THE_PRINTED_HAND if n.printed_hand else 0.25 + abs(above) / 12
        if not n.pinned:
            n.hand = n.printed_hand or ("R" if above >= 0 else "L")
    sung = [_Note(opFrac(e.offset), opFrac(e.offset + e.quarterLength), e.pitch, best, bool(e.tie and e.tie.type != "start"), bool(e.tie and e.tie.type != "stop"),
                  keep=True, hand="R", pinned=True, repeated=_repeated(e))
            for e in sounding]
    beat = _beat(signature_time)
    if as_printed:
        written = notes
    else:
        written = _hands([*notes, *sung], [replace(n, comes_in=False) for n in lost], beat)
        written = [n for hand in "RL" for n in _thin([n for n in written if n.hand == hand]) if n not in sung]

    for hand in "RL":
        _repeat_only_what_the_whole_hand_repeats([n for n in (*written, *sung) if n.hand == hand])
    for n, element in zip(sung, sounding):
        _write_repeats(element, n.repeated)

    right, left = stream.Measure(number=number), stream.Measure(number=number)
    for hand in (right, left):
        hand.paddingLeft, hand.paddingRight = ref.paddingLeft, ref.paddingRight
    upper = stream.Voice()
    staves = {}
    for hand in "RL":
        if as_printed:
            staves[hand] = [_copied_voice(voice, length) for name, m in bar.items() if parts[name].hand == hand for voice in m.voices or [m]]
        else:
            staves[hand] = [_voice(g, length, beat, flat_key, rhythms_apart) for g in _voices([n for n in written if n.hand == hand], hand == "R" and tune, rhythms_apart)]
    if tune:
        for n in sung:
            if not any(e.duration.isGrace and opFrac(e.offset) == n.start for e in melody):
                _insert_graces(upper, n)
        for element in melody:
            upper.insert(element.offset, element)
        _rests(upper, opFrac(upper.highestTime), length, beat, length)
        staves["R"] = [upper] + staves["R"]
    _staff(right, staves["R"], length, beat, as_printed)
    _staff(left, staves["L"], length, beat, as_printed)
    for offset in {opFrac(e.getOffsetInHierarchy(m)) for m in bar.values() for e in m.recurse().notesAndRests if _has_fermata(e)}:
        paused = [e for hand in (right, left) for e in hand.recurse().notesAndRests
                  if not e.duration.isGrace and not e.style.hideObjectOnPrint and opFrac(e.getOffsetInHierarchy(hand)) == offset]
        if paused and not any(map(_has_fermata, paused)):
            above = expressions.Fermata()
            above.type = "upright"
            max(paused, key=lambda e: max((p.ps for p in e.pitches), default=0)).expressions.append(above)
    carry = {}
    for n in chain(lost, notes, sorted(written, key=lambda n: n.start)):
        if n.goes_out:
            for name in n.names:
                carry[name] = (n.hand, n in written and not n.let_go or any(m.ps == n.ps and m.goes_out for m in sung[-1:]))
    if sounding and sounding[-1].tie and sounding[-1].tie.type in ("start", "continue"):
        carry[(best, sounding[-1].pitch.ps)] = ("R", True)

    for offset, mark in _loudness(bar, lead or highest, in_force):
        in_force = mark.value if mark.value in LEVELS else in_force
        mark = copy.deepcopy(mark)
        mark.volumeScalar = dynamics.Dynamic(in_force or "mf").volumeScalar
        if best == singer and tune:
            mark.placement = "above"
        (upper if tune else right).insert(offset, mark)
    if first:
        right.insert(0, clef.TrebleClef())
        left.insert(0, clef.BassClef())
    for m in (right, left):
        for found in signatures:
            m.insert(0, copy.deepcopy(found))
    return right, left, lead, carry, in_force
