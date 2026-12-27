from __future__ import annotations

import copy
import re
import struct
import xml.etree.ElementTree as ET
from bisect import bisect_right
from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import pairwise, takewhile

from engine.errors import UserError
from engine.playing_order import bars_as_played, movement_by_movement
from engine.render import UNDRAWN, load_toolkit, musicxml_text
from engine.score import ALTERATIONS, LETTERS, MEI, SEMITONES, XML_ID, Event, Mark, Measure, ScoreIndex, midi, spelled
from kit.note_rules import TEMPO_RANGE, playable_tempo

LEVELS = {"ppp": 30, "pp": 42, "p": 55, "mp": 66, "mf": 78, "f": 92, "ff": 105, "fff": 118}
ACCENTS = {"sf": 20, "sfz": 20, "sffz": 24, "fz": 18, "rf": 14, "rfz": 16, "z": 16}
SWELLS = ("cresc", "crescendo", "dim", "dimin", "diminuendo", "decresc")
DYNAMICS = {*LEVELS, *ACCENTS, "fp", *SWELLS}
DEFAULT_LEVEL = 66
DEFAULT_TEMPO = 120.0
TEMPO_WORDS = {"grave": 40, "largo": 50, "larghetto": 60, "lento": 60, "adagio": 66, "adagietto": 76, "andante": 80,
               "andantino": 90, "moderato": 100, "allegretto": 112, "allegro": 132, "vivace": 150, "presto": 170,
               "prestissimo": 190}
SWELL = 15
ORNAMENT_NOTE_MS = 70
SLASHED_GRACE_MS = 30
SHARP_ORDER, FLAT_ORDER = "FCGDAEB", "BEADGCF"
TEXT_VERSION, TEXT_UNIT_MS = "P1", 10
UPPER_NOTE_COMPOSERS = {"bach", "handel", "händel", "vivaldi", "scarlatti", "telemann", "couperin", "rameau", "purcell", "corelli", "haydn", "mozart", "clementi"}
ORNAMENT_CODES = {("trill", "upper"): "tr", ("trill", "lower"): "tr", ("mordent", "upper"): "mu", ("mordent", "lower"): "ml",
                  ("turn", "upper"): "tu", ("turn", "lower"): "tl"}


@dataclass
class Note:
    start: float
    end: float
    pitch: int
    velocity: int = DEFAULT_LEVEL
    instrument: int = 0


def performance_midi(score: bytes, measures: tuple[int, int] | None = None) -> bytes:
    index = marked_index(score)
    chosen = _with_its_repeats(index, measures) if index.played and measures else None
    if index.played and (chosen or not measures):
        index = copy.copy(index)
        index.measures = index.played
    return _write(*perform(index, measures, chosen=chosen))


def _with_its_repeats(index: ScoreIndex, measures: tuple[int, int]) -> list[Measure] | None:
    asked = [segment.id for bar in index.select(*measures) for segment in bar.segments]
    held = [{segment.id for segment in bar.segments} for bar in index.played]
    first = next((place for place, names in enumerate(held) if asked[0] in names), len(held))
    together = list(takewhile(set(asked).issuperset, held[first:]))
    length = max((place for place, names in enumerate(together, start=1) if asked[-1] in names), default=0)
    if set().union(*together[:length]) != set(asked):
        return None
    return index.played[first:first + length]


def performance_text(index: ScoreIndex, measures: tuple[int, int] | None = None, tempo: float | None = None) -> str:
    notes, pedals, offset = perform(index, measures, tempo)
    tokens, previous, velocity = [TEXT_VERSION], 0, None
    for note in sorted(notes, key=lambda note: (note.start, note.pitch)):
        start = max(round((note.start - offset) / TEXT_UNIT_MS), previous)
        end = round((_held(note.end, pedals) - offset) / TEXT_UNIT_MS)
        if note.velocity != velocity:
            tokens.append(f"v{note.velocity}")
            velocity = note.velocity
        tokens.append(f"{start - previous}.{max(end - start, 1)}.{note.pitch}")
        previous = start
    return " ".join(tokens)


def marked_index(score: bytes) -> ScoreIndex:
    in_the_file = musicxml_text(score)
    in_movements, played_again = movement_by_movement(in_the_file)
    mei = load_toolkit(score if in_movements is in_the_file else in_movements.encode(), UNDRAWN, keep_pedals=True).getMEI()
    root = ET.fromstring(mei)
    index = ScoreIndex(mei)
    starts = _bar_starts(index)
    bars = list(root.iter(f"{MEI}measure"))
    bar_ids = [bar.get(XML_ID) for bar in bars]
    events = {event.id: measure for measure in index.measures for event in measure.events}

    def place(bar_id: str, tstamp: str) -> tuple[Measure, Fraction]:
        measure, segment = index.locate_segment(bar_id)
        return measure, measure.offset_at_tstamp(segment, tstamp)

    for score_def in root.iter(f"{MEI}scoreDef"):
        if playable_tempo(score_def.get("midi.bpm", "")) and index.measures:
            index.measures[0].marks.append(Mark("tempo", Fraction(0), score_def.get("midi.bpm")))
        break
    worded = []
    for bar in bars:
        bar_id = bar.get(XML_ID)
        for element in bar:
            tag = element.tag.replace(MEI, "")
            tstamp = element.get("tstamp")
            if tag in ("dir", "tempo") and tstamp and not playable_tempo(element.get("midi.bpm", "")):
                word = next((word for word in re.findall(r"[a-z]+", "".join(element.itertext()).lower()) if word in TEMPO_WORDS), None)
                if word:
                    measure, offset = place(bar_id, tstamp)
                    worded.append((measure, Mark("tempo", offset, word if measure.beat_length == 2 else f"{TEMPO_WORDS[word] * float(measure.beat_length):g}")))
            if tag == "dynam" and tstamp:
                measure, offset = place(bar_id, tstamp)
                text = next((word for word in re.findall(r"[a-z]+", "".join(element.itertext()).lower()) if word in DYNAMICS), None)
                if text:
                    measure.marks.append(Mark("dynamic", offset, text))
            elif tag == "hairpin" and tstamp and element.get("tstamp2") and element.get("form") in ("cres", "dim"):
                measure, offset = place(bar_id, tstamp)
                ahead, beat = re.fullmatch(r"(\d+)m\+([\d.]+)", element.get("tstamp2")).groups()
                target, target_offset = place(bar_ids[min(bar_ids.index(bar_id) + int(ahead), len(bar_ids) - 1)], beat)
                length = max(starts[id(target)] + target_offset - starts[id(measure)] - offset, Fraction(0))
                measure.marks.append(Mark("hairpin", offset, "<" if element.get("form") == "cres" else ">", length))
            elif tag == "pedal" and tstamp and element.get("dir") in ("down", "up", "bounce"):
                measure, offset = place(bar_id, tstamp)
                measure.marks.append(Mark("pedal", offset, "up" if element.get("dir") == "up" else "down"))
            elif tag == "tempo" and tstamp and playable_tempo(element.get("midi.bpm", "")):
                measure, offset = place(bar_id, tstamp)
                measure.marks.append(Mark("tempo", offset, element.get("midi.bpm")))
            elif tag in ("trill", "mordent", "turn") and element.get("startid", "").lstrip("#") in events:
                note_id = element.get("startid").lstrip("#")
                measure = events[note_id]
                event = next(event for event in measure.events if event.id == note_id)
                code = ORNAMENT_CODES[(tag, element.get("form", "upper"))]
                upper, lower = ("", "") if tag == "mordent" else (element.get("accidupper", ""), element.get("accidlower", ""))
                measure.marks.append(Mark("ornament", event.onset, code, pitch=event.pitch, upper=_known(upper), lower=_known(lower)))
    if not any(mark.kind == "tempo" for measure in index.measures for mark in measure.marks):
        for measure, mark in worded:
            measure.marks.append(mark)
    for measure in index.measures:
        measure.marks.sort(key=lambda mark: mark.offset)
    _release_the_last_pedal(index)
    index.ornaments_from_above = _starts_ornaments_above(root)
    index.instruments = _instruments(root, in_the_file)
    index.played = bars_as_played(index, root, played_again)
    return index


def _instruments(root: ET.Element, score: str) -> dict[int, int]:
    parts = set(re.findall(r"""<score-part\b[^>]*\bid=["']([^"']+)""", score))
    staves = [[int(staff.get("n")) for staff in group.iter(f"{MEI}staffDef")] for group in root.iter(f"{MEI}staffGrp") if group.get(XML_ID) in parts]
    return {staff: together[0] for together in staves for staff in together}


def unclear_tempos(index: ScoreIndex, measures: tuple[int, int] | None = None) -> list[tuple[str, str]]:
    tempos = [(measure, mark) for measure in index.measures for mark in measure.marks if mark.kind == "tempo"]
    if measures:
        chosen = index.select(*measures)
        position = {id(measure): number for number, measure in enumerate(index.measures)}
        first, last = position[id(chosen[0])], position[id(chosen[-1])]
        inside = [(measure, mark) for measure, mark in tempos if first <= position[id(measure)] <= last]
        before = [(measure, mark) for measure, mark in tempos if position[id(measure)] < first][-1:]
        replaced = any(measure is chosen[0] and mark.offset == 0 for measure, mark in inside)
        tempos = ([] if replaced else before) + inside
    return [(measure.name, mark.value) for measure, mark in tempos if mark.value in TEMPO_WORDS]


def perform(index: ScoreIndex, measures: tuple[int, int] | None = None, tempo: float | None = None,
            chosen: list[Measure] | None = None) -> tuple[list[Note], list[tuple[float, int]], float]:
    if tempo and not playable_tempo(str(tempo)):
        raise UserError(f"A tempo of {tempo:g} cannot be played; give it in quarter notes per minute, {TEMPO_RANGE}.")
    starts = _bar_starts(index)

    def bpm(measure: Measure, value: str) -> float:
        if value not in TEMPO_WORDS:
            try:
                return float(value)
            except ValueError:
                raise UserError(f"Bar {measure.name} is marked {value!r}; give the tempo in quarter notes per minute "
                                 f"or as one of {', '.join(TEMPO_WORDS)}") from None
        return tempo or TEMPO_WORDS[value] * float(measure.beat_length)

    clock = _Clock([(starts[id(measure)] + mark.offset, bpm(measure, mark.value)) for measure in index.measures
                    for mark in measure.marks if mark.kind == "tempo"])
    at = {id(measure): (lambda offset, measure=measure: float(starts[id(measure)] + offset)) for measure in index.measures}
    notes, heads = _notes(index, starts, clock)

    dynamics, pedals = [], []
    for measure in index.measures:
        for mark in measure.marks:
            q = at[id(measure)](mark.offset)
            if mark.kind == "dynamic":
                dynamics.append((q, mark.value, None))
            elif mark.kind == "hairpin":
                dynamics.append((q, "cres" if mark.value == "<" else "dim", q + float(mark.length)))
            elif mark.kind == "pedal":
                pedals.append((clock.ms(q), 127 if mark.value == "down" else 0))
    loudness = _Loudness(sorted(dynamics, key=lambda mark: mark[0]), clock)
    for note, _ in notes:
        note.velocity = loudness.at(note.start)

    ornaments = {}
    for measure in index.measures:
        for mark in measure.marks:
            if mark.kind == "ornament":
                event = next((event for event in measure.events if not event.grace and event.onset == mark.offset
                              and event.pitch == mark.pitch and (id(measure), event.id) in heads), None)
                if event:
                    ornaments[id(heads[id(measure), event.id])] = (mark, measure, event)
    performed = []
    for note, _ in notes:
        if id(note) not in ornaments:
            performed.append(note)
            continue
        mark, measure, event = ornaments[id(note)]
        key = _key_alterations(measure.key_signature)
        upper = _neighbour(event, measure, 1, mark.upper, key)
        lower = note.pitch - 1 if mark.value in ("tu", "tl") and not mark.lower else _neighbour(event, measure, -1, mark.lower, key)
        performed.extend(_ornamented(note, mark.value, upper, lower, index.ornaments_from_above))

    performed = _struck_once(performed)
    window = (0.0, max((note.end for note in performed), default=0.0))
    if measures:
        chosen = chosen or index.select(*measures)
        ids = {id(measure) for measure in chosen}
        opening = clock.ms(float(starts[id(chosen[0])]))
        begins = [note.start for note, measure in notes if id(measure) in ids]
        held = [replace(note, start=opening) for note in performed if note.start < min([opening, *begins]) - 1 and note.end > opening + 1]
        window = (min(begins + [note.start for note in held], default=opening), clock.ms(float(starts[id(chosen[-1])] + chosen[-1].sounding_length)))
        performed = held + [note for note in performed if window[0] - 1 <= note.start < window[1]]
    jumps = [after for before, after in pairwise(index.measures) if after.segments[0].index != before.segments[-1].index + 1]
    releases = [(clock.ms(float(starts[id(measure)])), 0) for measure in jumps] + [(window[1], 0)]
    pedal_events, down = [], False
    for time, value in _released_before_each_press(sorted(pedals + releases)):
        if time <= window[0]:
            down = bool(value)
        elif (time, value) <= (window[1], 0):
            pedal_events.append((time, value))
    if down:
        pedal_events.insert(0, (window[0], 127))
    return performed, pedal_events, window[0]


def _release_the_last_pedal(index: ScoreIndex) -> None:
    pressed = [(measure, mark) for measure in index.measures for mark in measure.marks if mark.kind == "pedal"][-1:]
    for measure, mark in pressed:
        if mark.value == "down":
            measure.marks.append(Mark("pedal", measure.sounding_length, "up"))


def _released_before_each_press(pedals: list[tuple[float, int]]) -> list[tuple[float, int]]:
    held, played = 0, []
    for time, value in pedals:
        if held:
            played.append((time, 0))
        if value:
            played.append((time, value))
        held = value
    return played


def _struck_once(notes: list[Note]) -> list[Note]:
    struck: dict[tuple[int, float, int], Note] = {}
    for note in notes:
        first = struck.setdefault((note.instrument, note.start, note.pitch), note)
        first.end, first.velocity = max(first.end, note.end), max(first.velocity, note.velocity)
    return list(struck.values())


def _held(end: float, pedals: list[tuple[float, int]]) -> float:
    before = [value for time, value in pedals if time <= end]
    if not before or not before[-1]:
        return end
    return next((time for time, value in pedals if time > end and not value), end)


def _bar_starts(index: ScoreIndex) -> dict[int, Fraction]:
    starts, position = {}, Fraction(0)
    for measure in index.measures:
        starts[id(measure)] = position
        position += measure.sounding_length
    return starts


class _Clock:
    def __init__(self, tempos: list[tuple[Fraction, float]]):
        self.points = [(0.0, 0.0, DEFAULT_TEMPO)]
        for q, bpm in sorted(tempos):
            q0, t0, previous = self.points[-1]
            time = t0 + (float(q) - q0) * 60_000 / previous
            if float(q) == q0:
                self.points[-1] = (q0, t0, bpm)
            else:
                self.points.append((float(q), time, bpm))
        self.quarters = [q for q, _, _ in self.points]

    def ms(self, q: float) -> float:
        q0, t0, bpm = self.points[max(bisect_right(self.quarters, q) - 1, 0)]
        return t0 + (q - q0) * 60_000 / bpm


def _notes(index: ScoreIndex, starts: dict[int, Fraction], clock: _Clock) -> tuple[list[tuple[Note, Measure]], dict[tuple[int, str], Note]]:
    notes, heads, open_ties, graces, mains, latest = [], {}, {}, {}, {}, {}
    tied_to = {begins: ends for ends, begins in index.tied_from.items()}
    for place, measure in enumerate(index.measures):
        here = {event.id for event in measure.events}
        for event in measure.events:
            if not event.pitch:
                continue
            tied_from, bar_before = latest.get(index.tied_from.get(event.id), (None, 0))
            if tied_from and (place - bar_before > 1 or tied_from.pitch != midi(event.pitch)):
                tied_from = None
            if event.grace:
                graces.setdefault((id(measure), event.staff, event.onset, event.slashed), []).append(event)
                if tied_from:
                    heads[id(measure), event.id] = tied_from
                    latest[event.id] = tied_from, place
                continue
            begin, finish = starts[id(measure)] + event.onset, starts[id(measure)] + event.onset + event.duration
            pitch, tie = midi(event.pitch), (event.staff, midi(event.pitch))
            instrument = index.instruments.get(event.staff, event.staff)
            held = next((entry for entry in open_ties.get(tie, []) if entry[1] == begin and (entry[2] == event.id or entry[2] not in here)), None)
            if held:
                open_ties[tie].remove(held)
                tied_from = held[0]
            if tied_from:
                note = tied_from
                note.end = max(note.end, clock.ms(float(finish)))
            else:
                note = Note(clock.ms(float(begin)), clock.ms(float(finish)), pitch, instrument=instrument)
                notes.append((note, measure))
                mains.setdefault((id(measure), event.staff, event.onset), []).append(note)
            heads[id(measure), event.id] = note
            latest[event.id] = note, place
            if event.tied:
                open_ties.setdefault(tie, []).append((note, finish, tied_to.get(event.id)))
    beside = {id(measure): (id(measure), id(after)) for measure, after in zip(index.measures, [*index.measures[1:], None])}
    for (measure_id, staff, onset, slashed), group in graces.items():
        instrument = index.instruments.get(staff, staff)
        measure = next(measure for measure in index.measures if id(measure) == measure_id)
        arrival = clock.ms(float(starts[measure_id] + onset))
        main = mains.get((measure_id, staff, onset), [])
        span = SLASHED_GRACE_MS * len(group) if slashed or not main else min(note.end - note.start for note in main) / 2
        begins, length = arrival - span if slashed else arrival, span / len(group)
        joined = []
        for position, event in enumerate(group):
            start = begins + position * length
            if tied_from := heads.get((measure_id, event.id)):
                tied_from.end = max(tied_from.end, start + length)
                continue
            held = next((heads[bar, tied_to.get(event.id)] for bar in beside[measure_id] if (bar, tied_to.get(event.id)) in heads), None)
            if held and held.start == arrival and held not in joined:
                joined.append(held)
                held.start = start
            else:
                notes.append((Note(start, start + length, midi(event.pitch), instrument=instrument), measure))
        for note in main if not slashed else []:
            if note not in joined:
                note.start += span
    notes.sort(key=lambda item: item[0].start)
    return notes, heads


class _Loudness:
    def __init__(self, marks: list[tuple[float, str, float | None]], clock: _Clock):
        self.levels, self.accents, self.swells = [], [], []
        for q, text, end in marks:
            moment = clock.ms(q)
            if end is not None or text in SWELLS:
                rising = text.startswith("cres")
                self.swells.append((moment, clock.ms(end) if end is not None else None, rising))
            elif text == "fp":
                self.accents.append((moment, LEVELS["f"] - LEVELS["p"]))
                self.levels.append((moment, LEVELS["p"]))
            elif text in LEVELS:
                self.levels.append((moment, LEVELS[text]))
            elif text in ACCENTS:
                self.accents.append((moment, ACCENTS[text]))
        self.levels.sort()
        self.times = [time for time, _ in self.levels]

    def level(self, ms: float) -> int:
        position = bisect_right(self.times, ms) - 1
        return self.levels[position][1] if position >= 0 else DEFAULT_LEVEL

    def at(self, ms: float) -> int:
        value = float(self.level(ms))
        for begin, end, rising in self.swells:
            after = bisect_right(self.times, begin)
            following = self.times[after] if after < len(self.times) else None
            finish = end if end is not None else following if following is not None else begin + 4000
            if not begin <= ms < finish:
                continue
            target = self.level(following) if following is not None and following <= finish + 1000 else self.level(begin) + (SWELL if rising else -SWELL)
            value += (target - self.level(begin)) * (ms - begin) / max(finish - begin, 1)
        for moment, boost in self.accents:
            if abs(ms - moment) < 40:
                value += boost
        return max(1, min(127, round(value)))


def _key_alterations(signature: str) -> dict[str, int]:
    alterations = dict.fromkeys(LETTERS, 0)
    match = re.fullmatch(r"(\d+)([sf])", signature or "")
    if match:
        count, kind = int(match.group(1)), match.group(2)
        for letter in (SHARP_ORDER if kind == "s" else FLAT_ORDER)[:count]:
            alterations[letter] = 1 if kind == "s" else -1
    return alterations


def _known(accidental: str) -> str:
    return accidental if accidental in ALTERATIONS else ""


def _starts_ornaments_above(root: ET.Element) -> bool:
    composers = " ".join("".join(name.itertext()) for name in root.iter(f"{MEI}persName") if name.get("role") == "composer")
    return any(word in UPPER_NOTE_COMPOSERS for word in re.findall(r"\w+", composers.lower()))


def _neighbour(event: Event, measure: Measure, direction: int, printed: str, key: dict[str, int]) -> int:
    letter, octave, _ = spelled(event.pitch)
    position = LETTERS.index(letter) + direction
    letter, octave = LETTERS[position % 7], octave + position // 7
    if printed in ALTERATIONS:
        alteration = ALTERATIONS[printed]
    else:
        earlier = [(other.onset, spelled(other.pitch)[2]) for other in measure.events
                   if other.pitch and other.staff == event.staff and other.onset < event.onset
                   and spelled(other.pitch)[:2] == (letter, octave)]
        alteration = max(earlier)[1] if earlier else key[letter]
    return 12 * (octave + 1) + SEMITONES[LETTERS.index(letter)] + alteration


def _ornamented(note: Note, code: str, upper: int, lower: int, upper_start: bool) -> list[Note]:
    length = note.end - note.start
    step = min(ORNAMENT_NOTE_MS, length / 4)
    if code == "tr":
        pairs = max(int(length // step - 1) // 2, 1)
        pitches = [upper, note.pitch] * pairs if upper_start else [note.pitch, upper] * pairs + [note.pitch]
    elif code in ("mu", "ml"):
        pitches = [note.pitch, upper if code == "mu" else lower, note.pitch]
    else:
        first, second = (upper, lower) if code == "tu" else (lower, upper)
        pitches = [first, note.pitch, second, note.pitch] if upper_start else [note.pitch, first, note.pitch, second, note.pitch]
        step = length / len(pitches)
    played = []
    for position, pitch in enumerate(pitches):
        start = note.start + position * step
        end = note.end if position == len(pitches) - 1 else start + step
        played.append(Note(start, end, pitch, note.velocity, note.instrument))
    return played


def _write(notes: list[Note], pedals: list[tuple[float, int]], offset: float) -> bytes:
    events = []
    for note in notes:
        events.append((note.start, 1, bytes((0x90, note.pitch, note.velocity))))
        events.append((max(note.end, note.start + 20), 0, bytes((0x80, note.pitch, 0))))
    for time, value in pedals:
        events.append((time, 2 if value else 0, bytes((0xB0, 64, value))))
    track = bytearray(b"\x00\xff\x51\x03" + (1_000_000).to_bytes(3, "big"))
    now = 0
    for time, _, data in sorted(events, key=lambda event: (event[0], event[1])):
        tick = max(round(time - offset), 0)
        track += _length(tick - now) + data
        now = tick
    track += b"\x00\xff\x2f\x00"
    return b"MThd" + struct.pack(">IHHH", 6, 0, 1, 1000) + b"MTrk" + struct.pack(">I", len(track)) + bytes(track)


def _length(value: int) -> bytes:
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append(0x80 | (value & 0x7F))
        value >>= 7
    return bytes(reversed(out))
