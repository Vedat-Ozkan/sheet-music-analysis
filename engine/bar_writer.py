from __future__ import annotations

import copy
import xml.etree.ElementTree as ET
from collections import deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import accumulate, chain, groupby, product

from music21.duration import Duration

from engine import notes
from engine.beams import write_beams
from engine.errors import UserError
from engine.octave_lines import octave_lines
from engine.read_pdf import attributes_in_time_order, is_doubt_mark
from engine.score import Event, Mark, Measure, ScoreIndex, midi, parse_meter, spelled
from engine.signs import write_signs


class CorrectionError(UserError):
    def __init__(self, message: str, kind: str = "notation"):
        super().__init__(message)
        self.kind = kind


SLUR_NUMBERS = range(1, 17)
ORNAMENT_TAGS = {"tr": "trill-mark", "mu": "inverted-mordent", "ml": "mordent", "tu": "turn", "tl": "inverted-turn"}
ACCIDENTAL_MARKS = {"s": "sharp", "f": "flat", "n": "natural", "x": "double-sharp", "ss": "sharp-sharp", "ff": "flat-flat"}
IN_A_NOTE = ("grace", "cue", "chord", "pitch", "unpitched", "rest", "duration", "tie", "instrument", "footnote", "level", "voice", "type", "dot",
             "accidental", "time-modification", "stem", "notehead", "notehead-text", "staff", "beam", "notations", "lyric", "play", "listen")
SHARED_BY_A_CHORD = {"grace", "cue", "duration", "voice", "type", "dot", "time-modification", "stem", "staff"}
SIGNS_WITH_TWO_ENDS = ("ornaments/tremolo", "ornaments/wavy-line", "glissando", "slide", "technical/hammer-on", "technical/pull-off")
STANDS_AT_A_NOTE = {"direction", "harmony", "figured-bass", "sound"}
SIGN_LISTS = {"articulations", "ornaments", "technical"}

Label = tuple[int, int]
Clef = tuple[str, int, int]


@dataclass(frozen=True)
class Group:
    names: str
    duration: Fraction
    grace: str | bool
    slurs_opened: int = 0
    slurs_closed: int = 0
    staccato: bool = False
    accent: bool = False
    clef: str = ""
    word: str = ""
    trill: bool = False
    pause: bool = False

    def piece(self, names: str, duration: Fraction, first: bool, last: bool) -> Group:
        return Group(names, duration, False, self.slurs_opened if first else 0, self.slurs_closed if last else 0,
                     self.staccato and first, self.accent and first, self.clef if first else "", self.word if first else "",
                     self.trill and first, self.pause and last)

    def expressible(self) -> list[Group]:
        written = None if self.grace else Duration(self.duration)
        if written is None or written.type != "complex" or not written.components:
            return [self]
        final = len(written.components) - 1
        return [self.piece("+".join(name if place == final or name == "r" else name.rstrip("~") + "~" for name in self.names.split("+")),
                           Fraction(component.quarterLength), place == 0, place == final)
                for place, component in enumerate(written.components)]


Voices = dict[Label, tuple[Fraction, list[Group]]]


@dataclass(eq=False)
class Chord:
    at: Fraction
    length: Fraction
    grace: str | bool
    notes: dict[ET.Element, str]

    @property
    def head(self) -> ET.Element:
        return next(iter(self.notes))


@dataclass(eq=False)
class Silence:
    at: Fraction
    length: Fraction
    element: ET.Element

    @property
    def hidden(self) -> bool:
        return self.element.tag == "forward" or self.element.get("print-object") == "no"


@dataclass
class Correction:
    owner: Measure
    segment: str
    start: Fraction
    asked: Voices
    handed_out: Voices
    ornaments: list[Mark]
    later: Fraction = Fraction(0)


@dataclass(eq=False)
class PrintedBar:
    element: ET.Element
    end: Fraction
    chords: dict[Label, list[Chord]] = field(default_factory=dict)
    silences: dict[Label, list[Silence]] = field(default_factory=dict)
    voice_of: dict[ET.Element, Label | None] = field(default_factory=dict)
    moment: dict[ET.Element, Fraction] = field(default_factory=dict)
    seen: list[tuple[Label, Fraction, Fraction]] = field(default_factory=list)

    @classmethod
    def read(cls, element: ET.Element, correction: Correction, written: dict[str, ET.Element], divisions: int) -> PrintedBar:
        events = [event for event in correction.owner.events if event.segment == correction.segment and event.id in written]
        bar = cls(element, _end(element) / divisions, _chords(events, written, correction.start))
        voices: dict[tuple[str, str], Label] = {}
        for event in events:
            note, label = written[event.id], (event.staff, event.layer)
            bar.voice_of[note] = label
            voices.setdefault((note.findtext("voice", "1"), note.findtext("staff", "1")), label)
        runs = _runs(element)
        for run in runs:
            bar._name_unseen(run, voices)
            bar.moment |= {one: at / divisions for at, one in run}
        for run in runs:
            for at, one in run:
                label = bar.voice_of.get(one)
                if one.tag == "forward" and label is not None and bar.sounds_in(label, bar.moment[one], _length(one) / divisions, divisions):
                    bar.voice_of[one] = None
                elif label is not None and (one.tag == "forward" or one.find("rest") is not None):
                    if not any(staff == label[0] for staff, _ in bar.chords):
                        label = bar.voice_of[one] = (label[0], 1)
                    bar.silences.setdefault(label, []).append(Silence(bar.moment[one], _length(one) / divisions, one))
        bar.seen = [(label, one.at, one.at + one.length) for found in (bar.chords, bar.silences) for label, timed in found.items() for one in timed
                    if isinstance(one, Chord) or not one.hidden]
        return bar

    def voice_numbers(self) -> dict[Label, set[int]]:
        numbers: dict[Label, set[int]] = {}
        for one, label in self.voice_of.items():
            if label is not None and one.findtext("voice", "").isdigit():
                numbers.setdefault(label, set()).add(int(one.findtext("voice")))
        return numbers

    def sounds_in(self, label: Label, at: Fraction, length: Fraction, divisions: int) -> bool:
        return any(self.voice_of.get(note) == label and note.find("rest") is None and note.find("grace") is None
                   and self.moment[note] < at + length and at < self.moment[note] + _length(note) / divisions for note in self.element.findall("note"))

    def has_a_gap_beside_another_voice(self, label: Label, at: Fraction, length: Fraction) -> bool:
        seen = {other for other, start, end in self.seen if at < end and start < at + length}
        left_empty = sum(max(Fraction(0), min(at + length, one.at + one.length) - max(at, one.at)) for one in self.silences.get(label, ()) if one.hidden)
        return left_empty == length and label not in seen and any(staff == label[0] for staff, _ in seen)

    def clef_in_force(self, staff: int, at: Fraction, before: dict[int, Clef]) -> Clef | None:
        passed = [(moment, clefs[staff]) for one, moment in self.moment.items() if one.tag == "attributes" and moment <= at and staff in (clefs := _clefs_in(one))]
        return max(passed, key=lambda change: change[0])[1] if passed else before.get(staff)

    def change_clef(self, staff: int, at: Fraction, clef: Clef) -> ET.Element:
        for one, moment in self.moment.items():
            for sign in one.findall("clef") if one.tag == "attributes" and moment == at else ():
                if sign.get("number", "1") == str(staff):
                    one.remove(sign)
        change = _clef_change(staff, *clef)
        self.moment[change] = at
        return change

    def staves_cut_short(self, length: Fraction, divisions: int) -> set[int]:
        ends: dict[int, Fraction] = {}
        for one, label in self.voice_of.items():
            if label is not None:
                ends[label[0]] = max(ends.get(label[0], Fraction(0)), self.moment[one] + _length(one) / divisions)
        return {staff for staff, end in ends.items() if end < length}

    def silent_voices(self) -> set[Label]:
        labels = set(self.voice_of.values()) - {None}
        return labels - {label for one, label in self.voice_of.items() if one.tag == "note" and one.find("rest") is None}

    def _name_unseen(self, run: list[tuple[Fraction, ET.Element]], voices: dict[tuple[str, str], Label]) -> None:
        for _, one in run:
            if one.tag == "note" and one not in self.voice_of:
                voice, staff = one.findtext("voice", "1"), one.findtext("staff", "1")
                self.voice_of[one] = voices.get((voice, staff), (int(staff), int(voice) if voice.isdigit() else 1))
        for place, (_, one) in enumerate(run):
            if one.tag == "forward":
                beside = [*(note for _, note in run[place:]), *(note for _, note in reversed(run[:place]))]
                self.voice_of[one] = next((self.voice_of[note] for note in beside if note.tag == "note"), None)

    def heads(self, label: Label) -> list[ET.Element]:
        return [one for one in self.element if self.voice_of.get(one) == label and one.find("chord") is None]


def _chords(events: list[Event], written: dict[str, ET.Element], start: Fraction) -> dict[Label, list[Chord]]:
    attacks: dict[Label, dict[tuple, list[Event]]] = {}
    for event in events:
        if event.pitch:
            attack = event.onset, not event.grace, event.attack if event.grace else ""
            attacks.setdefault((event.staff, event.layer), {}).setdefault(attack, []).append(event)
    return {label: [Chord(together[0].onset - start, together[0].duration, together[0].grace and ("u" if together[0].slashed else "g"),
                          {written[event.id]: event.pitch + "~" * event.tied for event in together})
                    for _, together in sorted(found.items(), key=lambda attack: attack[0][:2])]
            for label, found in attacks.items()}


def _length(element: ET.Element) -> Fraction:
    return Fraction(element.findtext("duration", "0")) if element.tag in {"note", "forward"} and element.find("chord") is None else Fraction(0)


def _runs(bar: ET.Element) -> list[list[tuple[Fraction, ET.Element]]]:
    runs: list[list[tuple[Fraction, ET.Element]]] = [[]]
    now = onset = Fraction(0)
    for element in bar:
        if element.tag == "backup":
            now -= Fraction(element.findtext("duration", "0"))
            runs.append([])
            continue
        onset = onset if element.find("chord") is not None else now
        runs[-1].append((onset, element))
        now += _length(element)
    return runs


def _end(bar: ET.Element) -> Fraction:
    return sum((Fraction(element.findtext("duration", "0")) * (-1 if element.tag == "backup" else 1)
                for element in bar if element.tag == "backup" or _length(element)), Fraction(0))


def timed_notes(bar: ET.Element) -> list[tuple[Fraction, ET.Element]]:
    return [(at, element) for run in _runs(bar) for at, element in run if element.tag == "note"]


def write_bars(part: ET.Element, index: ScoreIndex, written: dict[str, ET.Element], corrections: dict[int, Correction], divisions: int) -> None:
    writer = _Writer(part.findall("measure"), index, written, corrections, divisions)
    clefs: dict[int, Clef] = {}
    for number, bar in enumerate(writer.bars, 1):
        if number in corrections:
            writer.write(number, clefs)
        for attributes in attributes_in_time_order(bar):
            clefs |= _clefs_in(attributes)
    writer.settle()


class _Writer:
    def __init__(self, bars: list[ET.Element], index: ScoreIndex, written: dict[str, ET.Element], corrections: dict[int, Correction], divisions: int):
        self.bars, self.divisions, self.corrections = bars, divisions, corrections
        self.voices_in_use = {(event.staff, event.layer) for measure in index.measures for event in measure.events}
        self.printed = {number: PrintedBar.read(bars[number - 1], correction, written, divisions) for number, correction in corrections.items()}
        self.ties, self.open_ties = _tie_pairs(bars)
        self.slurs = list(_pairs(bars, "slur"))
        self.signs_with_two_ends = [pair for path in SIGNS_WITH_TWO_ENDS for pair in _pairs(bars, path)]
        self.chords: dict[tuple[int, Label], list[Chord]] = {}
        self.gone: dict[ET.Element, tuple[int, Fraction, str, str]] = {}
        self.changed: set[ET.Element] = set()
        self.loose: set[ET.Element] = set()
        self.open_slurs: dict[Label, list[int]] = {}
        self.lyrics: list[tuple[Label, ET.Element, str]] = []
        self._take_out_slurs_written_anew()
        self.slur_numbers_taken = self._slur_numbers_in_use()

    def _take_out_slurs_written_anew(self) -> None:
        anew = {note for number, correction in self.corrections.items() for label, (_, groups) in correction.asked.items()
                if any(group.slurs_opened or group.slurs_closed for group in groups)
                for chord in self.printed[number].chords.get(label, []) for note in chord.notes}
        for pair in [pair for pair in self.slurs if pair.start in anew or pair.stop in anew]:
            self.slurs.remove(pair)
            _take_off(pair.start, pair.opens)
            _take_off(pair.stop, pair.closes)

    def _slur_numbers_in_use(self) -> set[int]:
        place = {note: number for number, bar in enumerate(self.bars, 1) for note in bar.findall("note")}
        return {int(pair.opens.get("number", "1")) for pair in self.slurs
                if any(place[pair.start] <= number <= place[pair.stop] for number in self.corrections)}

    def write(self, number: int, clefs: dict[int, Clef]) -> None:
        correction, printed = self.corrections[number], self.printed[number]
        asked, handed_out = correction.asked, correction.handed_out
        numbers = _voice_numbers(asked, self.voices_in_use, printed.voice_numbers())
        renamed = {new: old for staff in {staff for staff, _ in asked} for new, old in zip(
            sorted(label for label in asked.keys() - handed_out.keys() if label[0] == staff),
            sorted(label for label in handed_out.keys() - asked.keys() if label[0] == staff))}
        staves = [staff for staff, _ in {label for label, (_, groups) in asked.items() if any(group.names != "r" for group in groups)}]
        longest = max(length for length, _ in asked.values())
        shortened = len(correction.owner.segments) == 1 and longest < correction.owner.length
        rewritten = {staff for staff, _ in asked} if shortened else printed.staves_cut_short(longest, self.divisions)
        anew = {}
        for sign in filter(is_doubt_mark, list(printed.element)):
            printed.element.remove(sign)
        for label, voice in sorted(asked.items()):
            chords = printed.chords.get(renamed.get(label, label), [])
            self.chords[number, label] = chords
            alone = staves.count(label[0]) == 1
            if label[0] not in rewritten and voice == handed_out.get(label) and (chords or [staff for staff, _ in asked].count(label[0]) == 1):
                continue
            sounding = [group for group in voice[1] if group.names != "r"]
            if any(group.word for group in sounding):
                _take_off_first_verse(chords)
            if label[0] not in rewritten and label in handed_out and len(chords) == len(sounding) and _lengths(voice) == _lengths(handed_out[label]):
                for chord, group in zip(chords, sounding):
                    self._rename(printed, label, chord, group.names, alone)
                    self._mark(number, label, chord.head, group)
            else:
                anew[label] = self._voice_anew(number, label, renamed.get(label, label), numbers[label], alone, clefs)
        left_out = handed_out.keys() - asked.keys() | (printed.silent_voices() - asked.keys() if shortened else set())
        if anew or left_out:
            self._set_out(number, anew, left_out)
        self._write_ornaments(number)
        for staff in {staff for staff, _ in asked}:
            if len([label for label in printed.chords if label[0] == staff]) != staves.count(staff):
                for note in printed.element.findall("note"):
                    if note.findtext("staff", "1") == str(staff):
                        _let_the_stem_go(note)

    def _rename(self, printed: PrintedBar, label: Label, chord: Chord, names: str, alone: bool) -> None:
        missing = names.split("+")
        was = {note: name.rstrip("~") for note, name in chord.notes.items()}
        now = {}
        for note, pitch in was.items():
            if name := next((name for name in missing if name.rstrip("~") == pitch), None):
                missing.remove(name)
                now[note] = name
        left = [note for note in was if note not in now]
        while left and missing:
            note, name = min(product(left, missing), key=lambda pair: abs(midi(was[pair[0]]) - midi(pair[1].rstrip("~"))))
            left.remove(note)
            missing.remove(name)
            _set_pitch(note, name.rstrip("~"))
            now[note] = name
            self.changed.add(note)
        kept = {note: now[note] for note in was if note in now}
        head = next(iter(kept))
        for note in left:
            _hand_over(note, head)
            printed.element.remove(note)
        last = list(kept)[-1]
        for name in missing:
            note = _beside(head, name.rstrip("~"))
            printed.element.insert(list(printed.element).index(last) + 1, note)
            printed.voice_of[note], printed.moment[note] = label, printed.moment[head]
            kept[note] = name
            self.changed.add(note)
            last = note
        for note, name in kept.items():
            tied, was_tied = name.endswith("~"), chord.notes.get(note, "").endswith("~")
            if note in self.changed:
                _remove_tie(note, "stop")
            if tied and (note in self.changed or not was_tied):
                self._begin_tie(note)
            elif not tied and (note in self.changed or was_tied):
                _remove_tie(note, "start")
        if alone and not chord.grace and head.find("beam") is None and self.changed & kept.keys():
            for note in kept:
                _let_the_stem_go(note)
        chord.notes = kept

    def _begin_tie(self, note: ET.Element) -> None:
        if not _is_tied(note, "start"):
            _write_tie(note, "start")
        self.loose.add(note)

    def _mark(self, number: int, label: Label, head: ET.Element, group: Group) -> None:
        if group.slurs_opened or group.slurs_closed or group.staccato or group.accent or group.pause:
            marks = ET.Element("notations")
            _write_marks(marks, group, self.open_slurs.setdefault(label, []), self.slur_numbers_taken,
                         f"Bar {self.corrections[number].owner.number}, voice {label[0]}.{label[1]}", below=label[1] % 2 == 0)
            for mark in list(marks):
                _put_on(head, mark)
        if group.trill and not any(head.find(f"notations/ornaments/{tag}") is not None for tag in ORNAMENT_TAGS.values()):
            _put_on(head, _ornament(Mark("ornament", Fraction(0), "tr")))
        if group.word:
            self.lyrics.append((label, head, group.word))

    def _write_ornaments(self, number: int) -> None:
        correction = self.corrections[number]
        stated = list(correction.ornaments)
        for label in sorted(correction.asked):
            for chord in self.chords[number, label]:
                for note, name in chord.notes.items():
                    mark = next((mark for mark in stated if not chord.grace and (mark.offset, mark.pitch) == (correction.start + chord.at, name.rstrip("~"))), None)
                    if mark is not None:
                        stated.remove(mark)
                        _state_ornament(note, _ornament(mark))

    def _voice_anew(self, number: int, label: Label, old: Label, voice: int, alone: bool,
                    clefs: dict[int, Clef]) -> list[tuple[Fraction, ET.Element]]:
        correction, printed = self.corrections[number], self.printed[number]
        staff = label[0]
        heads = [(printed.moment[head] + correction.later, head) for head in printed.heads(old)]
        beamed, tuplets = _beam_groups([head for _, head in heads]), self._tuplets(heads)
        groups = correction.asked[label][1]
        before = _same_chords(printed.chords.get(old, []), groups, correction.later)
        gone = {note: (chord.at + correction.later, note.findtext("staff", "1")) for chord in printed.chords.get(old, []) if chord not in before.values() for note in chord.notes}
        stood = [(chord.at + correction.later, chord.head.findtext("staff", str(staff))) for chord in printed.chords.get(old, [])]
        silences = [Silence(silence.at + correction.later, silence.length, silence.element) for silence in printed.silences.get(old, [])]
        content: list[tuple[Fraction, ET.Element]] = []
        chords: list[Chord] = []
        kept: set[ET.Element] = set()
        at = Fraction(0)
        for place, group in enumerate(groups):
            if group.clef and printed.clef_in_force(staff, at, clefs) != notes.CLEFS[group.clef]:
                content.append((at, printed.change_clef(staff, at, notes.CLEFS[group.clef])))
            under = [silence for silence in silences if silence.at < at + group.duration and at < silence.at + silence.length]
            if group == Group("r", group.duration, False) and under and under[0].at == at and sum(silence.length for silence in under) == group.duration:
                content += [(silence.at, silence.element) for silence in under]
                kept |= {silence.element for silence in under}
                at += group.duration
                continue
            for piece in group.expressible():
                chord = before.pop(place, None)
                if chord is not None:
                    self._rename(printed, label, chord, piece.names, alone)
                    if (chord.at + correction.later, chord.length) == (at, piece.duration):
                        kept.add(chord.head)
                    elif chord.length != piece.duration:
                        for note in chord.notes:
                            self._lengthen(note, piece.duration, correction)
                else:
                    chord = Chord(at, piece.duration, piece.grace, self._new_chord(piece, next((there for moment, there in reversed(stood) if moment <= at), str(staff)), correction))
                    if piece.names == "r" and printed.has_a_gap_beside_another_voice(old, at - correction.later, piece.duration):
                        chord.head.set("print-object", "no")
                chord.at, chord.length = at, piece.duration
                for note in chord.notes:
                    printed.voice_of[note] = label
                    if note.findtext("voice") != str(voice):
                        _put(note, "voice", str(voice))
                    content.append((at, note))
                self._mark(number, label, chord.head, piece)
                chords += [chord] if piece.names != "r" else []
                at += piece.duration
        self.gone |= {note: (number, moment, there, str(voice)) for note, (moment, there) in gone.items()}
        self.chords[number, label] = chords
        self._group_anew([(at, note) for at, note in content if note.tag == "note"], kept, beamed, tuplets, correction)
        return content

    def _new_chord(self, group: Group, staff: str, correction: Correction) -> dict[ET.Element, str]:
        chord = {}
        for place, name in enumerate(group.names.split("+")):
            note = ET.Element("note")
            if group.grace:
                ET.SubElement(note, "grace", {"slash": "yes"} if group.grace == "u" else {})
            if place:
                ET.SubElement(note, "chord")
            note.append(ET.Element("rest") if name == "r" else _pitch(name.rstrip("~")))
            if group.grace:
                ET.SubElement(note, "type").text = "eighth"
            else:
                self._lengthen(note, group.duration, correction)
            _put(note, "staff", staff)
            chord[note] = name
            if name.endswith("~"):
                self._begin_tie(note)
        self.changed |= chord.keys()
        return chord

    def _lengthen(self, note: ET.Element, duration: Fraction, correction: Correction) -> None:
        written = Duration(duration)
        if written.type == "complex":
            raise CorrectionError(f"Bar {correction.owner.name}: duration {duration} needs tied notes", "value")
        for tremolo in note.findall("notations/ornaments/tremolo"):
            if tremolo.get("type") in {"start", "stop"}:
                _take_off(note, tremolo)
        _put(note, "duration", str(int(duration * self.divisions)))
        _notate(note, written, [(tag, str(value)) for tuplet in written.tuplets[:1] for tag, value in (
            ("actual-notes", tuplet.numberNotesActual), ("normal-notes", tuplet.numberNotesNormal), ("normal-type", tuplet.durationNormal.type))])
        self.changed.add(note)
        if _is_tied(note, "start"):
            self.loose.add(note)

    def _tuplets(self, heads: list[tuple[Fraction, ET.Element]]) -> list[_Tuplet]:
        ends = {head: at + _length(head) / self.divisions for at, head in heads}
        starts = {head: at for at, head in heads}
        return [_Tuplet(group, starts[group[0]], ends[group[-1]], group[0].findall("notations/tuplet[@type='start']"), group[-1].findall("notations/tuplet[@type='stop']"))
                for group in _joined([head for _, head in heads], lambda head: head.find("notations/tuplet[@type='start']") is not None,
                                     lambda head: head.find("notations/tuplet[@type='stop']") is not None)]

    def _group_anew(self, timed: list[tuple[Fraction, ET.Element]], kept: set[ET.Element], beamed: list[list[ET.Element]], tuplets: list[_Tuplet],
                    correction: Correction) -> None:
        heads = [note for _, note in timed if note.find("chord") is None]
        unbeamed, unbracketed = ({head for head in heads if head not in kept} for _ in range(2))
        unbeamed |= {member for group in beamed if not kept.issuperset(group) for member in group}
        for head in unbeamed:
            for beam in head.findall("beam"):
                head.remove(beam)
        for tuplet in tuplets:
            if not kept.issuperset(tuplet.members):
                for sign in tuplet.opens + tuplet.closes:
                    for member in tuplet.members:
                        _take_off(member, sign)
                inside = [(at, note) for at, note in timed if tuplet.start <= at < tuplet.end and note.find("grace") is None]
                if tuplet.is_filled_by(inside, self.divisions):
                    for note in self.changed & {note for _, note in inside}:
                        _notate(note, tuplet.notated(note, self.divisions), [(part.tag, part.text) for part in tuplet.change])
                    unbracketed -= {note for _, note in inside}
                    _notations(inside[0][1]).extend(tuplet.opens)
                    _notations([note for _, note in inside if note in heads][-1]).extend(tuplet.closes)
                else:
                    unbracketed |= set(tuplet.members) & set(heads)
        for _, stretch in _stretches(heads, lambda head: head in unbracketed or head.find("grace") is not None):
            _bracket_tuplets(stretch)
        measure = correction.owner
        signature = parse_meter(measure.meter or f"{measure.length.numerator}/{4 * measure.length.denominator}")
        for before, stretch in _stretches([head for head in heads if head.find("grace") is None], unbeamed.__contains__):
            passed = sum(map(_length, before), Fraction(0)) / self.divisions
            write_beams(stretch, signature, correction.start + measure.pickup_padding + passed, self.divisions)

    def _set_out(self, number: int, anew: dict[Label, list[tuple[Fraction, ET.Element]]], left_out: Iterable[Label]) -> None:
        correction, printed = self.corrections[number], self.printed[number]
        bar, voice_of, later = printed.element, printed.voice_of, correction.later
        moved = {*anew, *left_out}
        closing = [bar[-1]] if len(bar) and bar[-1].tag == "barline" and bar[-1].get("location", "right") == "right" else []
        for barline in closing:
            bar.remove(barline)
        end = printed.end + later
        runs = [[element for _, element in run] for run in _runs(bar)]
        last = runs[-1]
        runs = _with_room_for_new_voices(runs, voice_of, sorted(anew))
        content = [_by_run(label, anew[label], runs, voice_of, printed.moment, later) for label in sorted(anew)]
        out = _Timeline(self.divisions, _unused_voice(chain(bar, (element for timed in anew.values() for _, element in timed))))
        for run, *voices in zip(runs, *content):
            waiting = [deque(voice) for voice in voices]
            passed: set[ET.Element] = set()
            written = len(out.elements)
            out.begin_run()
            for element in run:
                if voice_of.get(element) in moved:
                    passed.add(element)
                    continue
                at = printed.moment.get(element, Fraction(0))
                at += later if at or element.tag in STANDS_AT_A_NOTE else 0
                if element.find("chord") is None:
                    for voice in waiting:
                        while voice and (voice[0][0] < at or voice[0][0] == at and voice[0][1] in passed or voice[0][1].find("chord") is not None):
                            out.add(*voice.popleft())
                    if len(out.elements) > written and out.now > at and element.tag == "attributes" and any(child.tag != "divisions" for child in element):
                        raise CorrectionError(f"Bar {correction.owner.name}: mid-bar attributes cannot be corrected", "clef")
                out.add(at, element)
            for at, element in chain(*waiting):
                out.add(at, element)
            if run is last and len(out.elements) > written:
                end = out.now
        out.move(end)
        bar[:] = [*out.elements, *closing]

    def settle(self) -> None:
        self._settle_ties()
        self._settle_slurs()
        placed = _placed(self.bars)
        for pair in self.signs_with_two_ends:
            if (pair.opens in placed) != (pair.closes in placed):
                for sign in {pair.opens, pair.closes} & placed.keys():
                    _take_off(placed[sign], sign)
        for (staff, voice), numbers in self.open_slurs.items():
            if numbers:
                raise CorrectionError(f"A slur starts in voice {staff}.{voice} and never ends; close it with ) after its last note", "slur")
        write_signs(self.bars, octave_lines(self.bars))
        _write_lyrics(self.lyrics)

    def _settle_ties(self) -> None:
        timed = [timed_notes(bar) for bar in self.bars]
        place = {note: (number, at) for number, found in enumerate(timed) for at, note in found}
        for start, stop in self.ties:
            if (start in place and stop in place and _is_tied(start, "start") and _is_tied(stop, "stop")
                    and _sounds(start) == _sounds(stop) and start not in self.loose):
                continue
            if stop in place:
                _remove_tie(stop, "stop")
            if start in place and _is_tied(start, "start"):
                self.loose.add(start)
        open_before = {note for note in self.open_ties if note in place and note not in self.loose
                       and any(number in self.corrections for number in (place[note][0] + 1, place[note][0] + 2))}
        for start in sorted((self.loose | open_before) & place.keys(), key=place.__getitem__):
            number, at = place[start]
            end = at + Fraction(start.findtext("duration", "0"))
            voice = start.findtext("voice", "1")
            goes_on = any(moment >= end and note.find("grace") is None and note.findtext("voice", "1") == voice for moment, note in timed[number])
            following = [] if goes_on or number + 1 == len(timed) else timed[number + 1]
            struck = [] if start.find("grace") is not None else _struck(timed[number], end, start, small=True)
            struck = struck or _struck(timed[number], end, start) or _struck(following, Fraction(0), start)
            if start in open_before:
                struck = [note for note in struck if note in self.changed and _is_on_the_staff_of(note, start)]
            if struck:
                _write_tie(max(struck, key=lambda note: (_is_on_the_staff_of(note, start), note.findtext("voice", "1") == voice)), "stop")
            elif start not in open_before:
                _remove_tie(start, "start")

    def _settle_slurs(self) -> None:
        placed = _placed(self.bars)
        timed = [(number, at / self.divisions, note) for number, bar in enumerate(self.bars, 1)
                 for at, note in sorted(timed_notes(bar), key=lambda found: found[0])]
        order = {note: place for place, (_, _, note) in enumerate(timed)}
        for pair in self.slurs:
            if pair.opens in placed and pair.closes in placed:
                continue
            start = placed[pair.opens] if pair.opens in placed else self._nearest(pair.start, timed, opens=True)
            stop = placed[pair.closes] if pair.closes in placed else self._nearest(pair.stop, timed, opens=False)
            joined = start is not None and stop is not None and order[start] < order[stop]
            for sign, note in ((pair.opens, start), (pair.closes, stop)):
                if joined and sign not in placed:
                    _put_on(note, sign)
                elif not joined and sign in placed:
                    _take_off(note, sign)

    def _nearest(self, gone: ET.Element, timed: list[tuple[int, Fraction, ET.Element]], opens: bool) -> ET.Element | None:
        if gone not in self.gone:
            return None
        number, moment, staff, voice = self.gone[gone]
        chords = [(bar, at, note) for bar, at, note in timed if note.findtext("staff", "1") == staff and note.findtext("voice", "1") == voice
                  and note.find("grace") is None and note.find("chord") is None and note.find("rest") is None]
        if opens:
            return next((note for bar, at, note in chords if (bar, at + _length(note) / self.divisions) > (number, moment)), None)
        return next((note for bar, at, note in reversed(chords) if (bar, at) <= (number, moment)), None)


@dataclass(eq=False)
class _Tuplet:
    members: list[ET.Element]
    start: Fraction
    end: Fraction
    opens: list[ET.Element]
    closes: list[ET.Element]

    def __post_init__(self) -> None:
        self.change = copy.deepcopy(self.members[0].find("time-modification"))

    def is_filled_by(self, inside: list[tuple[Fraction, ET.Element]], divisions: int) -> bool:
        if self.change is None or not self.closes or not inside:
            return False
        last, head = inside[-1]
        return (inside[0][0] == self.start and last + Fraction(head.findtext("duration")) / divisions == self.end
                and all(written.type not in {"complex", "inexpressible"} and not written.tuplets
                        for written in (self.notated(note, divisions) for _, note in inside)))

    def notated(self, note: ET.Element, divisions: int) -> Duration:
        ratio = Fraction(int(self.change.findtext("actual-notes")), int(self.change.findtext("normal-notes")))
        return Duration(Fraction(note.findtext("duration")) / divisions * ratio)


class _Timeline:
    def __init__(self, divisions: int, silent_voice: int):
        self.elements: list[ET.Element] = []
        self.now, self.reached, self.divisions, self.silent_voice = Fraction(0), Fraction(0), divisions, silent_voice

    def begin_run(self) -> None:
        self.reached = Fraction(0)

    def add(self, at: Fraction, element: ET.Element) -> None:
        if element.find("chord") is None:
            self.move(at)
        self.elements.append(element)
        self.now += _length(element) / self.divisions
        self.reached = max(self.reached, self.now)

    def move(self, at: Fraction) -> None:
        if at != self.now:
            jump = ET.Element("backup" if at < self.now else "forward")
            ET.SubElement(jump, "duration").text = str(int(abs(at - self.now) * self.divisions))
            if self.now < at <= self.reached:
                ET.SubElement(jump, "voice").text = str(self.silent_voice)
            self.elements.append(jump)
            self.now = at


def _unused_voice(elements: Iterable[ET.Element]) -> int:
    return 1 + max((int(voice) for element in elements if (voice := element.findtext("voice", "1")).isdigit()), default=1)


def _with_room_for_new_voices(runs: list[list[ET.Element]], voice_of: dict[ET.Element, Label | None], labels: list[Label]) -> list[list[ET.Element]]:
    for label in labels:
        voices = [{voice_of.get(element) for element in run} - {None} for run in runs]
        if any(label in found for found in voices):
            continue
        before = [place for place, found in enumerate(voices) if found and min(found) < label]
        if before:
            runs = [*runs[:before[-1] + 1], [voice := ET.Element("note")], *runs[before[-1] + 1:]]
        else:
            opening = next((place for place, element in enumerate(runs[0]) if element.tag in {"note", "forward"}), len(runs[0]))
            runs = [runs[0][:opening], [voice := ET.Element("note")], *runs]
            del runs[2][:opening]
        voice_of[voice] = label
    return runs


def _by_run(label: Label, timed: list[tuple[Fraction, ET.Element]], runs: list[list[ET.Element]], voice_of: dict[ET.Element, Label | None],
            moment: dict[ET.Element, Fraction], later: Fraction) -> list[list[tuple[Fraction, ET.Element]]]:
    begins = {place: moment.get(run[0], Fraction(0)) + later for place, whole in enumerate(runs) if (run := [one for one in whole if voice_of.get(one) == label])}
    found: list[list[tuple[Fraction, ET.Element]]] = [[] for _ in runs]
    for at, element in timed:
        found[max(begins, key=lambda place: (begins[place] <= at, begins[place] if begins[place] <= at else -begins[place]))].append((at, element))
    return found


@dataclass(eq=False)
class _Pair:
    start: ET.Element
    opens: ET.Element
    stop: ET.Element
    closes: ET.Element


def _pairs(bars: list[ET.Element], path: str) -> Iterator[_Pair]:
    waiting: dict[str, list[tuple[ET.Element, ET.Element]]] = {}
    for note in (note for bar in bars for note in bar.findall("note")):
        signs = note.findall(f"notations/{path}")
        if len(signs) == 2 and path != "slur":
            continue
        for sign in sorted(signs, key=lambda sign: sign.get("type") != "stop"):
            begun = waiting.setdefault(sign.get("number", "1"), [])
            if sign.get("type") == "start":
                begun[:] = [(other, opens) for other, opens in begun if other.findtext("voice") != note.findtext("voice")] + [(note, sign)]
            elif sign.get("type") == "stop" and begun:
                start, opens = next((one for one in begun if one[0].findtext("voice") == note.findtext("voice")), begun[-1])
                begun.remove((start, opens))
                yield _Pair(start, opens, note, sign)


def _tie_pairs(bars: list[ET.Element]) -> tuple[list[tuple[ET.Element, ET.Element]], set[ET.Element]]:
    pairs, begun, unended = [], [], set()
    for number, bar in enumerate(bars):
        unended |= {note for before, note in begun if before < number - 1}
        begun = [(before, note) for before, note in begun if before >= number - 1]
        for _, note in sorted(timed_notes(bar), key=lambda timed: timed[0]):
            if _is_tied(note, "stop"):
                same = [one for one in begun if _sounds(one[1]) == _sounds(note)]
                if same:
                    held = max(same, key=lambda one: (one[1].findtext("staff", "1") == note.findtext("staff", "1"), one[1].findtext("voice", "1") == note.findtext("voice", "1")))
                    begun.remove(held)
                    pairs.append((held[1], note))
            if _is_tied(note, "start"):
                begun.append((number, note))
    return pairs, unended | {note for _, note in begun}


def _struck(timed: list[tuple[Fraction, ET.Element]], moment: Fraction, tied: ET.Element, small: bool = False) -> list[ET.Element]:
    return [note for at, note in timed if at == moment and note is not tied and (note.find("grace") is not None) == small
            and _sounds(note) == _sounds(tied) and not _is_tied(note, "stop")]


def _same_chords(old: list[Chord], groups: list[Group], later: Fraction) -> dict[int, Chord]:
    moments = [Fraction(0), *accumulate(group.duration for group in groups)]
    asked = [(place, moments[place], bool(group.grace), set(group.names.replace("~", "").split("+"))) for place, group in enumerate(groups) if group.names != "r"]
    best: list[list[tuple[int, tuple]]] = [[(0, ())] * (len(asked) + 1)]
    for chord in old:
        names = {name.rstrip("~") for name in chord.notes.values()}
        above, row = best[-1], [(0, ())]
        for column, (place, at, grace, wanted) in enumerate(asked):
            choices = [above[column + 1], row[-1]]
            alike = (3 if names == wanted else 0) + (2 if at == chord.at + later else 0)
            if alike and grace == bool(chord.grace):
                score, matched = above[column]
                choices.append((score + alike, (matched, place, chord)))
            row.append(max(choices, key=lambda choice: choice[0]))
        best.append(row)
    found, matched = {}, best[-1][-1][1]
    while matched:
        matched, place, chord = matched
        found[place] = chord
    return found


def _lengths(voice: tuple[Fraction, list[Group]]) -> list[tuple]:
    at, found = Fraction(0), []
    for group in voice[1]:
        if group.names != "r":
            found.append((at, group.duration, group.grace, group.clef))
        elif group.clef or group.pause:
            found.append((at, "a sign on a rest"))
        at += group.duration
    return found


def _stretches(heads: list[ET.Element], wanted) -> Iterator[tuple[list[ET.Element], list[ET.Element]]]:
    passed: list[ET.Element] = []
    for chosen, stretch in groupby(heads, wanted):
        found = list(stretch)
        if chosen:
            yield passed, found
        passed = passed + found


def _beam_groups(heads: list[ET.Element]) -> list[list[ET.Element]]:
    return [group for small in (False, True)
            for group in _joined([head for head in heads if (head.find("grace") is not None) == small],
                                 lambda head: head.findtext("beam[@number='1']") == "begin", lambda head: head.findtext("beam[@number='1']") == "end")]


def _joined(heads: list[ET.Element], begins, ends) -> list[list[ET.Element]]:
    groups, inside = [], False
    for head in heads:
        if begins(head):
            groups.append([])
            inside = True
        if inside:
            groups[-1].append(head)
        if ends(head):
            inside = False
    return groups


def _bracket_tuplets(heads: list[ET.Element]) -> None:
    run: list[tuple[bytes, ET.Element]] = []
    for note in [*heads, None]:
        change = note.find("time-modification") if note is not None else None
        ratio = ET.tostring(change) if change is not None else None
        if run and (ratio != run[0][0] or len(run) == int(run[0][1].findtext("time-modification/actual-notes"))):
            for end, kind in ((run[0][1], "start"), (run[-1][1], "stop")):
                ET.SubElement(_notations(end), "tuplet", type=kind, number="1")
            run = []
        if ratio:
            run.append((ratio, note))


def _voice_numbers(labels: Iterable[Label], written: set[Label], printed: dict[Label, set[int]]) -> dict[Label, int]:
    beside = {label: {number for other in labels if other != label for number in printed.get(other, ())} for label in labels}
    named = {label for label in labels if label in written and (label in printed or label[1] not in beside[label])}
    numbers = {label: label[1] for label in named}
    for staff in sorted({staff for staff, _ in set(labels) - named}):
        unnamed = [label for label in labels if label[0] == staff and label not in named]
        shift = staff * 1000
        while {label[1] + shift for label in unnamed} & {*numbers.values(), *(number for label in unnamed for number in beside[label])}:
            shift += 1000
        numbers |= {label: label[1] + shift for label in unnamed}
    return numbers


def _place_for(note: ET.Element, tag: str) -> int:
    before = IN_A_NOTE[:IN_A_NOTE.index(tag) + 1]
    return max((place for place, child in enumerate(note, 1) if child.tag in before), default=0)


def _put(note: ET.Element, tag: str, text: str | None = None) -> ET.Element:
    found = note.find(tag)
    if found is None:
        found = ET.Element(tag)
        note.insert(_place_for(note, tag), found)
    found.text = text
    return found


def _notate(note: ET.Element, written: Duration, change: list[tuple[str, str]]) -> None:
    for child in [child for child in note if child.tag in {"dot", "time-modification"}]:
        note.remove(child)
    _put(note, "type", written.type)
    for _ in range(written.dots):
        note.insert(_place_for(note, "dot"), ET.Element("dot"))
    if change:
        modified = _put(note, "time-modification")
        for tag, value in change:
            ET.SubElement(modified, tag).text = value


def _notations(note: ET.Element) -> ET.Element:
    found = note.find("notations")
    return found if found is not None else _put(note, "notations")


def _pitch(name: str) -> ET.Element:
    pitch = ET.Element("pitch")
    letter, octave, alter = spelled(name)
    for tag, value in (("step", letter), ("alter", alter), ("octave", octave)):
        ET.SubElement(pitch, tag).text = str(value)
    return pitch


def _set_pitch(note: ET.Element, name: str) -> None:
    place = next(place for place, child in enumerate(note) if child.tag in {"pitch", "unpitched"})
    note[place] = _pitch(name)
    note.attrib.pop("default-y", None)
    for sign in note.findall("accidental"):
        note.remove(sign)
    for sign in note.findall("notations/ornaments/*"):
        if sign.tag in {*ORNAMENT_TAGS.values(), "accidental-mark"}:
            _take_off(note, sign)


def _beside(head: ET.Element, name: str) -> ET.Element:
    note = ET.Element("note")
    note.extend(copy.deepcopy(child) for child in head if child.tag in SHARED_BY_A_CHORD)
    _put(note, "chord")
    note.insert(_place_for(note, "pitch"), _pitch(name))
    return note


def _hand_over(gone: ET.Element, head: ET.Element) -> None:
    if gone.find("chord") is None:
        for mark in head.findall("chord"):
            head.remove(mark)
        for beam in gone.findall("beam"):
            head.insert(_place_for(head, "beam"), beam)
    for lyric in gone.findall("lyric"):
        head.insert(_place_for(head, "lyric"), lyric)
    for sign in gone.findall("notations/*"):
        if sign.tag not in {"tied", "technical", "ornaments"}:
            _put_on(head, sign)


def _put_on(note: ET.Element, sign: ET.Element) -> None:
    notations = _notations(note)
    beside = notations.find(sign.tag)
    if beside is None or sign.tag == "slur":
        notations.append(sign)
    elif sign.tag in SIGN_LISTS:
        beside.extend([one for one in sign if beside.find(one.tag) is None])


def _take_off(note: ET.Element, sign: ET.Element) -> None:
    for holder in note.iterfind(".//notations"):
        for parent in list(holder.iter()):
            if sign in list(parent):
                parent.remove(sign)


def _placed(bars: list[ET.Element]) -> dict[ET.Element, ET.Element]:
    return {sign: note for bar in bars for note in bar.findall("note") for sign in note.findall("notations//*")}


def _let_the_stem_go(note: ET.Element) -> None:
    for stem in note.findall("stem"):
        if stem.text in {"up", "down"}:
            note.remove(stem)


def _take_off_first_verse(chords: list[Chord]) -> None:
    sung = [(note, lyric) for chord in chords for note in chord.notes for lyric in note.findall("lyric")]
    first = min((lyric.get("number", "1") for _, lyric in sung), default=None)
    for note, lyric in sung:
        if lyric.get("number", "1") == first:
            note.remove(lyric)


def _clefs_in(attributes: ET.Element) -> dict[int, Clef]:
    return {int(clef.get("number", "1")): (clef.findtext("sign"), int(clef.findtext("line", "0")), int(clef.findtext("clef-octave-change", "0")))
            for clef in attributes.findall("clef")}


def _clef_change(staff: int, sign: str, line: int, octave: int) -> ET.Element:
    attributes = ET.Element("attributes")
    clef = ET.SubElement(attributes, "clef", number=str(staff))
    ET.SubElement(clef, "sign").text = sign
    ET.SubElement(clef, "line").text = str(line)
    if octave:
        ET.SubElement(clef, "clef-octave-change").text = str(octave)
    return attributes


def _write_marks(notations: ET.Element, group: Group, open_numbers: list[int], taken: set[int], where: str, below: bool) -> None:
    for _ in range(group.slurs_opened):
        number = next((n for n in SLUR_NUMBERS if n not in taken), None)
        if number is None:
            raise CorrectionError(f"{where}: more than {len(SLUR_NUMBERS)} slurs are open at once", "slur")
        taken.add(number)
        open_numbers.append(number)
        ET.SubElement(notations, "slur", type="start", number=str(number))
    if group.staccato or group.accent:
        articulations = ET.SubElement(notations, "articulations")
        for wanted, tag in ((group.accent, "accent"), (group.staccato, "staccato")):
            if wanted:
                ET.SubElement(articulations, tag)
    if group.pause:
        ET.SubElement(notations, "fermata", type="inverted" if below else "upright")
    for _ in range(group.slurs_closed):
        if not open_numbers:
            raise CorrectionError(f"{where}: a slur ends here that was never started; write ( before its first note", "slur")
        number = open_numbers.pop()
        taken.discard(number)
        ET.SubElement(notations, "slur", type="stop", number=str(number))


def _ornament(mark: Mark) -> ET.Element:
    written = ET.Element("ornaments")
    ET.SubElement(written, ORNAMENT_TAGS[mark.value])
    for accidental, placement in ((mark.upper, "above"), (mark.lower, "below")):
        if accidental:
            ET.SubElement(written, "accidental-mark", placement=placement).text = ACCIDENTAL_MARKS[accidental]
    return written


def _state_ornament(note: ET.Element, stated: ET.Element) -> None:
    there = [sign for sign in note.findall("notations/ornaments/*") if sign.tag in {*ORNAMENT_TAGS.values(), "accidental-mark"}]
    if [(sign.tag, sign.text) for sign in there] != [(sign.tag, sign.text) for sign in stated]:
        for sign in there:
            _take_off(note, sign)
        _put_on(note, stated)


def _write_lyrics(lyrics: list[tuple[Label, ET.Element, str]]) -> None:
    inside_word = {}
    for voice, note, word in lyrics:
        goes_on = word.endswith("-") and len(word) > 1
        lyric = ET.SubElement(note, "lyric", number="1")
        ET.SubElement(lyric, "syllabic").text = {(False, False): "single", (False, True): "begin", (True, True): "middle", (True, False): "end"}[inside_word.get(voice, False), goes_on]
        ET.SubElement(lyric, "text").text = word[:-1] if goes_on else word
        inside_word[voice] = goes_on


def _write_tie(note: ET.Element, kind: str) -> None:
    mark = ET.Element("tie", type=kind)
    ties = note.findall("tie")
    note.insert(list(note).index(ties[0]) if ties and kind == "stop" else _place_for(note, "tie"), mark)
    notations = _notations(note)
    held = [place for place, sign in enumerate(notations, 1) if sign.tag == "tied"]
    notations.insert(0 if kind == "stop" else max(held, default=0), ET.Element("tied", type=kind))


def _remove_tie(note: ET.Element, kind: str) -> None:
    for parent in [note, note.find("notations")]:
        if parent is not None:
            for mark in list(parent):
                if mark.tag in {"tie", "tied"} and mark.get("type") == kind:
                    parent.remove(mark)


def _is_tied(note: ET.Element, kind: str) -> bool:
    return any(mark.get("type") == kind for mark in note.findall("tie") + note.findall("notations/tied"))


def _sounds(note: ET.Element) -> tuple:
    return note.findtext("pitch/step"), float(note.findtext("pitch/alter", "0")), note.findtext("pitch/octave")


def _is_on_the_staff_of(note: ET.Element, other: ET.Element) -> bool:
    return note.findtext("staff", "1") == other.findtext("staff", "1")
