from __future__ import annotations

import bisect
import re
import resource
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from music21 import chord, clef, duration, key, layout, meter, note, pitch, stream, tempo, tie
from music21.musicxml.m21ToXml import GeneralObjectExporter

from engine.beams import beam_score
from engine.errors import UserError
from engine.read_pdf import GUESSED_TIME
from kit.note_rules import MAX_BAR_LENGTH, MAX_BARS, MAX_STAVES

DRUMS = 9
MAX_NOTES = 10_000
MAX_WRITTEN = 12_000
LONGEST_UNIT = 64
TEMPI = (10, 1000)
GRID = 48
ON_GRID = 0.9
MAX_VOICES = 4
WIDE = 24
LOWEST_SPLIT, HIGHEST_SPLIT = 55, 70
PICKUP_STEP = Fraction(1, 2)
CLEAR_PICKUP = 1.5
KEY_WINDOW = 2
SECONDS = 30
MEMORY = 400_000_000
REFUSED = 3
MAJOR = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
MINOR = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)
MADE_FROM_MIDI = "rebuilt-from-midi"
METER_ASSUMED, PICKUP_UNCLEAR = "meter-assumed", "pickup-unclear"
NATURALS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


class NotMidi(UserError):
    pass


class NoNotes(UserError):
    pass


class PlayedIn(UserError):
    pass


class TooLarge(UserError):
    pass


@dataclass(frozen=True)
class Played:
    start: Fraction
    end: Fraction
    midi: int


@dataclass(frozen=True)
class Meter:
    at: Fraction
    count: int
    unit: int

    @property
    def bar_length(self) -> Fraction:
        return Fraction(4 * self.count, self.unit)

    @property
    def label(self) -> str:
        return f"{self.count}/{self.unit}"


@dataclass(frozen=True)
class Bar:
    start: Fraction
    end: Fraction
    label: str


@dataclass(frozen=True)
class Events:
    tracks: list[list[Played]]
    meters: list[Meter]
    keys: list[tuple[Fraction, int]]
    tempo: int | None
    on_grid: bool


def on_grid(starts: list[int], ticks: int) -> bool:
    step = Fraction(ticks, GRID)
    tolerance = min(Fraction(1), step / 8)
    close = sum(1 for start in starts if abs(start - round(start / step) * step) <= tolerance)
    return close >= ON_GRID * len(starts)


def in_quarters(tick: int, ticks: int) -> Fraction:
    return Fraction(round(Fraction(tick * GRID, ticks)), GRID)


class Reader:
    def __init__(self, data: bytes, at: int = 0, end: int | None = None):
        self.data, self.at, self.end = data, at, len(data) if end is None else end

    def take(self, count: int) -> bytes:
        if count < 0 or self.at + count > self.end:
            raise NotMidi("This MIDI file ends in the middle of its data")
        piece = self.data[self.at:self.at + count]
        self.at += count
        return piece

    def byte(self) -> int:
        return self.take(1)[0]

    def number(self) -> int:
        value = 0
        for _ in range(4):
            part = self.byte()
            value = (value << 7) | (part & 0x7F)
            if part < 0x80:
                return value
        raise NotMidi("A length in this MIDI file runs over four bytes")


def chunks(data: bytes) -> tuple[int, list[tuple[int, int]]]:
    reader = Reader(data)
    if reader.take(4) != b"MThd":
        raise NotMidi("This file does not start as a MIDI file")
    size = int.from_bytes(reader.take(4), "big")
    if size < 6:
        raise NotMidi("This MIDI file's header is too short")
    header = Reader(reader.take(size))
    kind, declared, ticks = (int.from_bytes(header.take(2), "big") for _ in range(3))
    if kind not in (0, 1) or ticks == 0 or ticks & 0x8000:
        raise NotMidi("This MIDI file's header is not one that can be read")
    tracks = []
    while len(tracks) < declared:
        name, size = reader.take(4), int.from_bytes(reader.take(4), "big")
        reader.take(size)
        if name == b"MTrk":
            tracks.append((reader.at - size, reader.at))
    if kind == 0 and declared != 1:
        raise NotMidi("This MIDI file holds a different number of tracks than it says")
    return ticks, tracks


def meter_of(data: bytes, at: Fraction) -> Meter:
    if len(data) < 2 or data[0] == 0 or 2 ** data[1] > LONGEST_UNIT or Meter(at, data[0], 2 ** data[1]).bar_length > MAX_BAR_LENGTH:
        raise NotMidi("This MIDI file has a time signature that cannot be read")
    return Meter(at, data[0], 2 ** data[1])


def read_events(data: bytes) -> Events:
    ticks, spans = chunks(data)
    raw, meters, keys, tempos, count = [], [], [], [], 0
    for begin, end in spans:
        reader, tick, status, sounding, played = Reader(data, begin, end), 0, None, {}, []
        signatures = len(meters) + len(keys)
        while reader.at < reader.end:
            tick += reader.number()
            first = reader.byte()
            if first == 0xFF:
                kind, body = reader.byte(), reader.take(reader.number())
                if kind == 0x2F:
                    break
                if kind == 0x58:
                    meters.append(meter_of(body, in_quarters(tick, ticks)))
                elif kind == 0x59 and len(body) >= 2:
                    sharps = int.from_bytes(body[:1], "big", signed=True)
                    if abs(sharps) > 7 or body[1] > 1:
                        raise NotMidi("This MIDI file has a key signature that cannot be read")
                    keys.append((in_quarters(tick, ticks), sharps))
                elif kind == 0x51 and len(body) == 3:
                    tempos.append((tick, int.from_bytes(body, "big")))
                if len(meters) + len(keys) - signatures > 2 * MAX_BARS:
                    raise TooLarge(f"more than {2 * MAX_BARS:,} time and key signatures in one track")
                continue
            if first in (0xF0, 0xF7):
                reader.take(reader.number())
                continue
            if first >= 0x80:
                status, values = first, [reader.byte()]
            elif status is None:
                raise NotMidi("This MIDI file has a note without a message before it")
            else:
                values = [first]
            message, channel = status & 0xF0, status & 0x0F
            if message not in (0xC0, 0xD0):
                values.append(reader.byte())
            if max(values) > 0x7F:
                raise NotMidi("This MIDI file has a message that cannot be read")
            if message not in (0x80, 0x90) or channel == DRUMS:
                continue
            held = sounding.setdefault((channel, values[0]), [])
            if message == 0x90 and values[1]:
                held.append(tick)
                count += 1
                if count > MAX_NOTES:
                    raise TooLarge(f"more than {MAX_NOTES:,} notes")
            elif held:
                played.append((held.pop(0), tick, values[0]))
        if played:
            raw.append(played)
    if len(raw) > MAX_STAVES:
        raise TooLarge(f"{len(raw)} parts, and at most {MAX_STAVES} can be shown")
    starts = [start for played in raw for start, _, _ in played]
    tracks = [sorted((Played(in_quarters(start, ticks), max(in_quarters(stop, ticks), in_quarters(start, ticks) + Fraction(1, GRID)), number)
                      for start, stop, number in played), key=lambda n: (n.start, n.midi)) for played in raw]
    by_time = sorted(meters, key=lambda m: m.at)
    meters = [m for i, m in enumerate(by_time) if i + 1 == len(by_time) or by_time[i + 1].at != m.at]
    return Events(tracks, meters, sorted(keys), min(tempos)[1] if tempos else None, bool(starts) and on_grid(starts, ticks))


def split_hands(notes: list[Played]) -> list[list[Played]]:
    pitches = [n.midi for n in notes]
    if max(pitches) - min(pitches) < WIDE or min(pitches) >= 60 or max(pitches) < 60:
        return [notes]
    counts = [pitches.count(p) for p in range(LOWEST_SPLIT, HIGHEST_SPLIT + 1)]
    split = LOWEST_SPLIT + counts.index(min(counts))
    return [[n for n in notes if n.midi >= split], [n for n in notes if n.midi < split]]


def clipped(notes: list[Played]) -> list[Played]:
    next_start: dict[int, Fraction] = {}
    kept = []
    for n in sorted(notes, key=lambda n: (-n.start, n.midi)):
        end = min(n.end, next_start.get(n.midi, n.end))
        if end > n.start:
            kept.append(Played(n.start, end, n.midi))
        next_start[n.midi] = n.start
    return sorted(kept, key=lambda n: (n.start, n.midi))


def with_pickup(meters: list[Meter], notes: list[Played]) -> tuple[list[Meter], bool]:
    first = meters[0]
    until = meters[1].at if len(meters) > 1 else None
    if until is not None and until <= first.bar_length and (until < first.bar_length or meters[1].label != first.label):
        return meters, False
    length = first.bar_length
    counted = [n for n in notes if until is None or n.start < until]

    weights = {PICKUP_STEP * i: 0.0 for i in range(max(1, int(length / PICKUP_STEP)))}
    for n in counted:
        shift = n.start % length
        if shift in weights:
            weights[shift] += float(min(n.end - n.start, length))
    best = max(weights, key=weights.get)
    clear = all(weights[best] >= CLEAR_PICKUP * other for shift, other in weights.items() if shift != best)
    if best == 0:
        return meters, not clear
    on_a_strong_beat = first.count % 2 == 0 and best * 2 == length
    if not clear or on_a_strong_beat:
        return meters, True
    return [first, Meter(best, first.count, first.unit), *meters[1:]], True


def bar_lines(meters: list[Meter], last: Fraction) -> list[Bar]:
    bars = []
    for i, m in enumerate(meters):
        until = meters[i + 1].at if i + 1 < len(meters) else None
        start = m.at
        while start < (last if until is None else min(until, last)):
            end = start + m.bar_length if until is None else min(start + m.bar_length, until)
            bars.append(Bar(start, end, m.label))
            if len(bars) > MAX_BARS:
                raise TooLarge(f"more than {MAX_BARS:,} bars")
            start = end
    return regular(bars)


def without_split_bars(meters: list[Meter]) -> list[Meter]:
    kept, rest = meters[:1], meters[1:]
    while rest:
        around, (first, second, after) = kept[-1], (*rest[:3], None, None)[:3]
        split = (after is not None and after.label == around.label and 1 in (first.count, second.count)
                 and first.at + first.bar_length == second.at and second.at + second.bar_length == after.at
                 and after.at - first.at == around.bar_length and (first.at - around.at) % around.bar_length == 0)
        kept, rest = (kept, rest[3:]) if split else ([*kept, first], rest[1:])
    return kept


def bars_of(meters: list[Meter], notes: list[Played]) -> tuple[list[Bar], bool]:
    from_start = without_split_bars(meters if meters and meters[0].at == 0 else [Meter(Fraction(0), 4, 4), *meters])
    shifted, unclear = with_pickup(from_start, notes)
    return bar_lines(shifted, max(n.end for n in notes)), unclear


def regular(bars: list[Bar]) -> list[Bar]:
    def label(i: int) -> str:
        own = bars[i].label
        alone = (i == 0 or bars[i - 1].label != own) and (i + 1 == len(bars) or bars[i + 1].label != own)
        if not alone or len(bars) == 1:
            return own
        neighbour = bars[i + 1].label if i == 0 else bars[i - 1].label
        count, unit = map(int, neighbour.split("/"))
        return neighbour if bars[i].end - bars[i].start < Fraction(4 * count, unit) else own
    return [Bar(bar.start, bar.end, label(i)) for i, bar in enumerate(bars)]


def spelling(midi_pitch: int, centre: int) -> tuple[str, int, int]:
    fifths = (7 * midi_pitch) % 12
    fifths += 12 * -(-(centre - 5 - fifths) // 12)
    step, alter = "FCGDAEB"[(fifths + 1) % 7], (fifths + 1) // 7
    return step, alter, (midi_pitch - alter - NATURALS[step]) // 12 - 1


def spelled(midi_pitch: int, centre: int) -> pitch.Pitch:
    step, alter, octave = spelling(midi_pitch, centre)
    found = pitch.Pitch(step, octave=octave)
    if alter:
        found.accidental = pitch.Accidental(alter)
    return found


def best_key(weights: list[float]) -> tuple[int, int]:
    def fit(profile: tuple[float, ...], tonic: int) -> float:
        rotated = [profile[(pc - tonic) % 12] for pc in range(12)]
        mean_w, mean_p = sum(weights) / 12, sum(rotated) / 12
        top = sum((w - mean_w) * (p - mean_p) for w, p in zip(weights, rotated))
        spread = (sum((w - mean_w) ** 2 for w in weights) * sum((p - mean_p) ** 2 for p in rotated)) ** 0.5
        return top / spread if spread else 0
    return max(((tonic, mode) for tonic in range(12) for mode in (0, 1)), key=lambda k: fit(MINOR if k[1] else MAJOR, k[0]))


def signature_of(tonic: int, mode: int) -> int:
    return ((7 * tonic) % 12 - 3 * mode + 6) % 12 - 6


def tonic_fifths(tonic: int, mode: int, sharps: int) -> int:
    fifths = (7 * tonic) % 12
    return fifths + 12 * round((sharps + 3 * mode - fifths) / 12)


def keys_by_bar(given: list[tuple[Fraction, int]], staves: list[list[Played]], bars: list[Bar]) -> list[tuple[int, int]]:
    starts = [bar.start for bar in bars]
    weights = [[0.0] * 12 for _ in bars]
    for notes in staves:
        for n in notes:
            weights[max(bisect.bisect_right(starts, n.start) - 1, 0)][n.midi % 12] += float(n.end - n.start)
    signatures = given or [(Fraction(0), signature_of(*best_key([sum(w[pc] for w in weights) for pc in range(12)])))]
    at = [time for time, _ in signatures]
    found: list[tuple[int, int]] = []
    for k, bar in enumerate(bars):
        sharps = signatures[max(bisect.bisect_right(at, bar.start) - 1, 0)][1]
        window = [sum(w[pc] for w in weights[max(k - KEY_WINDOW, 0):k + KEY_WINDOW + 1]) for pc in range(12)]
        if any(window):
            found.append((sharps, tonic_fifths(*best_key(window), sharps)))
        else:
            found.append((sharps, found[-1][1] if found else sharps))
    return found


def pieces(length: Fraction) -> list[Fraction]:
    whole = duration.Duration(length)
    return [Fraction(c.quarterLength) for c in whole.components] if whole.type == "complex" else [length]


def voices_of(notes: list[Played]) -> list[list[tuple[Fraction, Fraction, list[int]]]]:
    chords: dict[tuple[Fraction, Fraction], list[int]] = {}
    for n in notes:
        chords.setdefault((n.start, n.end), []).append(n.midi)
    voices: list[list] = []
    for (start, end), pitches in sorted(chords.items(), key=lambda c: (c[0][0], -c[0][1])):
        free = next((v for v in voices if v[-1][1] <= start), None)
        if free is None and len(voices) < MAX_VOICES:
            voices.append(free := [])
        if free is None:
            free = min(voices, key=lambda v: v[-1][1])
            last_start, last_end, held = free[-1]
            if last_start == start:
                free[-1] = (start, min(end, last_end), held + pitches)
                continue
            free[-1] = (last_start, start, held)
        free.append((start, end, pitches))
    return voices


@dataclass(frozen=True)
class Piece:
    at: Fraction
    length: Fraction
    pitches: tuple[int, ...]
    tie: str | None


@dataclass(frozen=True)
class Written:
    bars: list[dict[int, list[Piece]]]
    several: bool
    middle: int
    count: int


def written(notes: list[Played], bars: list[Bar], budget: int) -> Written:
    starts = [bar.start for bar in bars] + [bars[-1].end]
    placed: list[dict[int, list[Piece]]] = [{} for _ in bars]
    count = 0

    def add(k: int, v: int, piece: Piece | None) -> None:
        nonlocal count
        count += 1
        if count > budget:
            raise TooLarge(f"more than {MAX_WRITTEN:,} notes, rests and voices to write out")
        if piece is not None:
            placed[k].setdefault(v, []).append(piece)
    for v, events in enumerate(voices_of(notes)):
        for start, end, pitches in events:
            cut = start
            while cut < end:
                k = bisect.bisect_right(starts, cut) - 1
                for length in pieces(min(end, starts[k + 1]) - cut):
                    whole = (cut, cut + length) == (start, end)
                    add(k, v, Piece(cut - starts[k], length, tuple(sorted(pitches)),
                                    None if whole else "start" if cut == start else "stop" if cut + length == end else "continue"))
                    cut += length
    several = any(len(layers) > 1 or 0 not in layers for layers in placed if layers)
    for k, bar in enumerate(bars):
        layers = placed[k] or {0: []}
        placed[k] = {}
        for v, items in sorted(layers.items()):
            cursor = Fraction(0)
            for piece in sorted(items, key=lambda p: p.at) + [Piece(bar.end - bar.start, Fraction(0), (), None)]:
                for length in pieces(piece.at - cursor) if piece.at > cursor else []:
                    add(k, v, Piece(cursor, length, (), None))
                    cursor += length
                if piece.length:
                    placed[k].setdefault(v, []).append(piece)
                    cursor = piece.at + piece.length
    for k, layers in enumerate(placed):
        for v, items in layers.items():
            items.sort(key=lambda p: p.at)
            if several:
                add(k, v, None)
    return Written(placed, several, sorted(n.midi for n in notes)[len(notes) // 2], count)


def staff_part(plan: Written, bars: list[Bar], keys: list[tuple[int, int]], pickup: bool) -> stream.PartStaff:
    part = stream.PartStaff()
    for k, bar in enumerate(bars):
        measure = stream.Measure(number=k if pickup else k + 1)
        if k == 0:
            measure.insert(0, clef.TrebleClef() if plan.middle >= 60 else clef.BassClef())
        if k == 0 or keys[k][0] != keys[k - 1][0]:
            measure.insert(0, key.KeySignature(keys[k][0]))
        if k == 0 or bar.label != bars[k - 1].label:
            measure.insert(0, meter.TimeSignature(bar.label))
        full = Meter(bar.start, *map(int, bar.label.split("/"))).bar_length
        for v, items in sorted(plan.bars[k].items()):
            target = stream.Voice(id=str(v + 1)) if plan.several else measure
            for piece in items:
                if not piece.pitches:
                    element = note.Rest(quarterLength=piece.length, fullMeasure=piece.length == full)
                else:
                    names = [spelled(p, keys[k][1]) for p in piece.pitches]
                    element = note.Note(names[0]) if len(names) == 1 else chord.Chord(names)
                    element.duration = duration.Duration(piece.length)
                    if piece.tie:
                        element.tie = tie.Tie(piece.tie)
                target.insert(piece.at, element)
            if target is not measure:
                measure.insert(0, target)
        if k == 0 and pickup:
            measure.paddingLeft = float(full - (bar.end - bar.start))
        part.append(measure)
    return part


def assumed_in(musicxml: str) -> list[str] | None:
    found = re.search(rf'<miscellaneous-field name="{MADE_FROM_MIDI}">([^<]*)<', musicxml)
    return found[1].split() if found else None


def without_assumed_meter(root: ET.Element) -> None:
    for field in root.iterfind(f"identification/miscellaneous/miscellaneous-field[@name='{MADE_FROM_MIDI}']"):
        field.text = " ".join(fact for fact in field.text.split() if fact != METER_ASSUMED)


def _saying_so(musicxml: bytes, assumed: list[str]) -> bytes:
    root = ET.fromstring(musicxml)
    for written in root.iter("note"):
        for mark in written.findall("beam") + written.findall("stem"):
            written.remove(mark)
    beam_score(root)
    facts = ET.SubElement(root.find("identification"), "miscellaneous")
    ET.SubElement(facts, "miscellaneous-field", name=MADE_FROM_MIDI).text = " ".join(["yes", *assumed])
    if METER_ASSUMED in assumed:
        for part in root.findall("part"):
            part.find("measure/attributes/time").set("id", f"{GUESSED_TIME}-{part.get('id')}")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def rebuild(data: bytes) -> bytes:
    events = read_events(data)
    if not events.tracks:
        raise NoNotes("This MIDI file has no notes")
    if not events.on_grid:
        raise PlayedIn("This MIDI file was recorded by playing, not written as notes")
    tracks = split_hands(events.tracks[0]) if len(events.tracks) == 1 else events.tracks
    staves = [kept for kept in (clipped(notes) for notes in tracks) if kept]
    bars, pickup_unclear = bars_of(events.meters, [n for notes in staves for n in notes])
    first = bars[0]
    count, unit = map(int, first.label.split("/"))
    pickup = len(bars) > 1 and first.end - first.start < Fraction(4 * count, unit)
    keys = keys_by_bar(events.keys, staves, bars)
    plans, budget = [], MAX_WRITTEN
    for notes in staves:
        plans.append(written(notes, bars, budget))
        budget -= plans[-1].count
    parts = [staff_part(plan, bars, keys, pickup) for plan in plans]
    if events.tempo and TEMPI[0] <= 60_000_000 / events.tempo <= TEMPI[1]:
        parts[0].getElementsByClass("Measure")[0].insert(0, tempo.MetronomeMark(number=round(60_000_000 / events.tempo)))
    score = stream.Score()
    for number, part in enumerate(parts, 1):
        part.id = f"P{number}"
        score.insert(0, part)
    if len(parts) == 2:
        score.insert(0, layout.StaffGroup(parts, symbol="brace"))
    assumed = [METER_ASSUMED] * (not events.meters) + [PICKUP_UNCLEAR] * pickup_unclear
    return _saying_so(GeneralObjectExporter(score).parse(), assumed)


def rebuild_apart(data: bytes) -> bytes:
    try:
        made = subprocess.run([sys.executable, "-m", "engine.midi_score"], input=data, capture_output=True, timeout=SECONDS,
                              cwd=Path(__file__).parent.parent)
    except subprocess.TimeoutExpired as error:
        raise TooLarge(f"took over {SECONDS} seconds") from error
    if made.returncode == REFUSED:
        name, reason = made.stderr.decode().splitlines()[-1].split(": ", 1)
        raise {kind.__name__: kind for kind in (NotMidi, NoNotes, PlayedIn, TooLarge)}[name](reason)
    if made.returncode:
        raise NotMidi(made.stderr.decode(errors="replace")[-300:])
    return made.stdout


def rebuild_within_memory(sent) -> bytes:
    try:
        return rebuild(sent.read())
    except MemoryError:
        pass
    raise TooLarge(f"took over {MEMORY:,} bytes of memory")


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    try:
        sys.stdout.buffer.write(rebuild_within_memory(sys.stdin.buffer))
    except UserError as refusal:
        print(f"{type(refusal).__name__}: {refusal}", file=sys.stderr)
        sys.exit(REFUSED)
