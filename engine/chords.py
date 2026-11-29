from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction

from engine.reduce import midi
from engine.score import Event, Measure, ScoreIndex

QUALITIES = {
    "": (0, 4, 7),
    "m": (0, 3, 7),
    "dim": (0, 3, 6),
    "aug": (0, 4, 8),
    "sus4": (0, 5, 7),
    "sus2": (0, 2, 7),
    "7": (0, 4, 7, 10),
    "maj7": (0, 4, 7, 11),
    "m7": (0, 3, 7, 10),
    "m7b5": (0, 3, 6, 10),
    "dim7": (0, 3, 6, 9),
    "6": (0, 4, 7, 9),
    "m6": (0, 3, 7, 9),
    "7sus4": (0, 5, 7, 10),
}
PREFERENCE = list(QUALITIES)
CHORDS = {(root, quality): frozenset((root + step) % 12 for step in steps) for root in range(12) for quality, steps in QUALITIES.items()}
ADDED_TONE = {"7": (10, ""), "maj7": (11, ""), "m7": (10, "m"), "m7b5": (10, "dim"), "dim7": (9, "dim"), "6": (9, ""), "m6": (9, "m"),
              "7sus4": (10, "sus4")}
COMPLEXITY = {"": 0, "m": 0, "dim": 0.25, "aug": 0.3, "sus4": 0.25, "sus2": 0.3, "7": 0.2, "maj7": 0.25, "m7": 0.2,
              "m7b5": 0.3, "dim7": 0.3, "6": 0.35, "m6": 0.35, "7sus4": 0.35}
SHARP_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLAT_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
MELODY = 0.5
ROOTLESS = 0.15
BASS = 0.5
MISSING = 0.35
MISSING_FIFTH = 0.1
OUTSIDE = 1.0
CHANGE = 0.3
FIT = 0.8
MARGIN = 0.3
STRONG = 0.25
PASSING = 0.25
PRINTED_SHARE = 0.5
STEP = 2
THIRDS = (3, 4)
FEWEST_PITCHES = 3
FEWEST_LEAPS = 2


@dataclass(frozen=True)
class Stretch:
    measure: int
    start: Fraction
    end: Fraction
    name: str | None
    root: int | None = None
    quality: str | None = None
    bass: int | None = None
    profile: tuple[tuple[int, float], ...] = ()
    heard: frozenset[int] = frozenset()


@dataclass(frozen=True)
class _Fit:
    score: float
    root: int
    quality: str
    explained: float
    margin: float


def name_chords(measures: list[Measure]) -> list[Stretch]:
    stretches: list[Stretch] = []
    for measure in measures:
        stretches += _measure_stretches(measure)
    return _carry_over(stretches)


def _sounding(measure: Measure) -> list[Event]:
    return [event for event in measure.events if event.pitch and not event.grace and event.duration > 0]


def _profile(notes: list[Event], start: Fraction, end: Fraction, beat: Fraction, tops: set[int], passing: set[int]) -> tuple[dict[int, float], int | None]:
    weights: dict[int, float] = defaultdict(float)
    present = [event for event in notes if event.onset < end and event.onset + event.duration > start]
    strengths: dict[int, list[tuple[Fraction, Fraction, float]]] = defaultdict(list)
    for event in present:
        voice = (MELODY if id(event) in tops else 1.0) * (PASSING if id(event) in passing else 1.0)
        strengths[midi(event.pitch) % 12].append((max(start, event.onset), min(end, event.onset + event.duration), voice))
    for pc, spans in strengths.items():
        cuts = sorted({at for span in spans for at in span[:2]})
        for left, right in zip(cuts, cuts[1:]):
            weights[pc] += float((right - left) / beat) * max((strength for a, b, strength in spans if a <= left and right <= b), default=0.0)
    if not present:
        return {}, None
    basses = [_bass(present, slot, min(slot + beat, end)) for slot in _slots(start, end, beat)]
    for slot_bass in basses:
        if slot_bass is not None:
            weights[slot_bass] += BASS
    return dict(weights), next(slot_bass for slot_bass in basses if slot_bass is not None)


def _slots(start: Fraction, end: Fraction, beat: Fraction) -> list[Fraction]:
    slots, at = [], start
    while at < end:
        slots.append(at)
        at += beat
    return slots


def _bass(notes: list[Event], start: Fraction, end: Fraction) -> int | None:
    inside = [event for event in notes if event.onset < end and event.onset + event.duration > start]
    if not inside:
        return None
    first = min(max(event.onset, start) for event in inside)
    opening = [event for event in inside if max(event.onset, start) == first]
    return midi(min(opening, key=lambda event: midi(event.pitch)).pitch) % 12


def _passing(notes: list[Event]) -> set[int]:
    lines: dict[tuple[int, int], dict[Fraction, list[Event]]] = defaultdict(lambda: defaultdict(list))
    for event in notes:
        lines[(event.staff, event.layer)][event.onset].append(event)
    passing = set()
    for line in lines.values():
        onsets = sorted(line)
        for before, at, after in zip(onsets, onsets[1:], onsets[2:]):
            if not all(len(line[onset]) == 1 for onset in (before, at, after)):
                continue
            previous, event, following = line[before][0], line[at][0], line[after][0]
            joined = previous.onset + previous.duration == event.onset and event.onset + event.duration == following.onset
            if joined and abs(midi(event.pitch) - midi(previous.pitch)) <= STEP and abs(midi(following.pitch) - midi(event.pitch)) <= STEP:
                passing.add(id(event))
    return passing


def _melody(notes: list[Event]) -> set[int]:
    tops = set()
    for onset in {event.onset for event in notes}:
        sounding = [event for event in notes if event.onset <= onset < event.onset + event.duration]
        if len(sounding) > 1:
            tops.add(id(max(sounding, key=lambda event: midi(event.pitch))))
    return tops


def _fit(weights: dict[int, float], agreement: dict[tuple[int, str], float], filled: int, bass: int,
         moments: list[tuple[set[int], set[int]]]) -> _Fit | None:
    total = sum(weights.values())
    if total <= 0:
        return None
    candidates = []
    for root in weights:
        for quality, steps in QUALITIES.items():
            tones = {(root + step) % 12 for step in steps}
            inside = sum(weight for pc, weight in weights.items() if pc in tones)
            missing = sum(MISSING_FIFTH if step == 7 else MISSING for step in steps if (root + step) % 12 not in weights)
            cost = missing + COMPLEXITY[quality] + (ROOTLESS if root != bass else 0)
            score = agreement[(root, quality)] - cost * filled
            named = ADDED_TONE[quality][1] if quality in ADDED_TONE and not _added_tone_heard(root, steps[1], ADDED_TONE[quality][0], moments) else quality
            candidates.append((score, root, named, inside / total, frozenset(tones)))
    if not candidates:
        return None
    candidates.sort(key=lambda c: (-c[0], PREFERENCE.index(c[2])))
    best = candidates[0]
    rival = next((c for c in candidates[1:] if c[4] != best[4] and not (c[4] <= best[4] or best[4] <= c[4])), None)
    margin = (best[0] - rival[0]) / max(filled, 1) if rival else 1.0
    return _Fit(best[0], best[1], best[2], best[3], margin)


def _added_tone_heard(root: int, second: int, added: int, moments: list[tuple[set[int], set[int]]]) -> bool:
    core = {root, (root + second) % 12}
    return any((root + added) % 12 in attacked and core <= sounding for attacked, sounding in moments)


def _moment(notes: list[Event], at: Fraction) -> tuple[set[int], set[int]]:
    sounding = [event for event in notes if event.onset <= at < event.onset + event.duration]
    return {midi(event.pitch) % 12 for event in sounding if event.onset == at}, {midi(event.pitch) % 12 for event in sounding}


def _agreement(tones: set[int], weights: dict[int, float]) -> float:
    total = sum(weights.values())
    if total <= 0:
        return 0.0
    inside = sum(weight for pc, weight in weights.items() if pc in tones)
    return (inside - OUTSIDE * (total - inside)) / total


def _measure_stretches(measure: Measure) -> list[Stretch]:
    notes = _sounding(measure)
    beat = measure.beat_length
    count = max(measure.beat_count, 1)
    if not notes:
        return []
    edges = [beat * number for number in range(count)] + [max(measure.length, beat * count)]
    tops, passing = _melody(notes), _passing(notes)
    profiles = [_profile(notes, edges[number], edges[number + 1], beat, tops, passing) for number in range(count)]
    running = [dict.fromkeys(CHORDS, 0.0)]
    for weights, _ in profiles:
        running.append({key: running[-1][key] + _agreement(tones, weights) for key, tones in CHORDS.items()})
    moments = [_moment(notes, edges[number]) for number in range(count)]
    best: list[tuple[float, list[tuple[int, int]]]] = [(0.0, [])] + [(float("-inf"), [])] * count
    fits: dict[tuple[int, int], _Fit | None] = {}
    for stop in range(1, count + 1):
        for begin in range(stop):
            weights, bass = _joined(profiles[begin:stop])
            agreement = {key: running[stop][key] - running[begin][key] for key in CHORDS}
            filled = sum(1 for part, _ in profiles[begin:stop] if part)
            fit = _fit(weights, agreement, filled, bass, moments[begin:stop]) if bass is not None else None
            fits[(begin, stop)] = fit
            value = best[begin][0] + (fit.score if fit else 0.0) - CHANGE
            if value > best[stop][0]:
                best[stop] = (value, best[begin][1] + [(begin, stop)])
    stretches = []
    for begin, stop in best[count][1]:
        weights, bass = _joined(profiles[begin:stop])
        fit = fits[(begin, stop)]
        stretches.append(_named(measure, notes, edges[begin], edges[stop], weights, bass, fit))
    return stretches


def _joined(profiles: list[tuple[dict[int, float], int | None]]) -> tuple[dict[int, float], int | None]:
    weights: dict[int, float] = defaultdict(float)
    for part, _ in profiles:
        for pc, weight in part.items():
            weights[pc] += weight
    return dict(weights), next((bass for _, bass in profiles if bass is not None), None)


def _named(measure: Measure, notes: list[Event], start: Fraction, end: Fraction, weights: dict[int, float], bass: int | None,
           fit: _Fit | None) -> Stretch:
    if fit is None or bass is None:
        return Stretch(measure.number, start, end, None)
    tones = {(fit.root + step) % 12 for step in QUALITIES[fit.quality]}
    honest = (len(weights) >= FEWEST_PITCHES and fit.explained >= FIT and fit.margin >= MARGIN and _chordal(notes, start, end)
              and all(pc in weights for pc in tones if (pc - fit.root) % 12 in THIRDS) and _clear_suspension(fit, weights, notes, start, end, measure.beat_length))
    if not honest:
        passing = _passing(notes)
        heard = frozenset(midi(event.pitch) % 12 for event in notes
                          if event.onset < end and event.onset + event.duration > start and id(event) not in passing)
        return Stretch(measure.number, start, end, None, bass=bass, profile=tuple(weights.items()), heard=heard)
    spelling = _spelling(measure, start, end)
    name = spelling(fit.root) + fit.quality + (f"/{spelling(bass)}" if bass != fit.root else "")
    return Stretch(measure.number, start, end, name, fit.root, fit.quality, bass, tuple(weights.items()))


def _clear_suspension(fit: _Fit, weights: dict[int, float], notes: list[Event], start: Fraction, end: Fraction, beat: Fraction) -> bool:
    if "sus" not in fit.quality:
        return True
    suspended = (fit.root + QUALITIES[fit.quality][1]) % 12
    thirds = {(fit.root + step) % 12 for step in THIRDS}
    basses = {_bass(notes, slot, min(slot + beat, end)) for slot in _slots(start, end, beat)} - {None}
    return (basses == {fit.root} and not thirds & weights.keys() and weights.get(suspended, 0) >= STRONG * max(weights.values())
            and _together(notes, start, end, fit.root, suspended))


def _together(notes: list[Event], start: Fraction, end: Fraction, first: int, second: int) -> bool:
    inside = [event for event in notes if event.onset < end and event.onset + event.duration > start]
    for event in inside:
        moment = max(event.onset, start)
        heard = {midi(other.pitch) % 12 for other in inside if other.onset <= moment < other.onset + other.duration}
        if first in heard and second in heard:
            return True
    return False


def _chordal(notes: list[Event], start: Fraction, end: Fraction) -> bool:
    inside = [event for event in notes if event.onset < end and event.onset + event.duration > start]
    together = any(len({midi(other.pitch) % 12 for other in inside if other.onset <= max(event.onset, start) < other.onset + other.duration}) > 1
                   for event in inside)
    struck = [[midi(event.pitch) for event in inside if event.onset == onset] for onset in sorted({event.onset for event in inside})]
    line = [min(pitches) for pitches in struck]
    moves = [abs(after - before) for before, after in zip(line, line[1:]) if after != before]
    return together or (len(moves) >= FEWEST_LEAPS and all(move > STEP for move in moves))


def _spelling(measure: Measure, start: Fraction, end: Fraction):
    seen: dict[int, str] = {}
    for event in _sounding(measure):
        if event.onset < end and event.onset + event.duration > start:
            seen.setdefault(midi(event.pitch) % 12, event.pitch.rstrip("0123456789-"))
    flats = sum(name.count("b") for name in seen.values()) > sum(name.count("#") for name in seen.values()) or \
        measure.key_signature.endswith("f")
    return lambda pc: seen.get(pc) or (FLAT_NAMES if flats else SHARP_NAMES)[pc]


def _carry_over(stretches: list[Stretch]) -> list[Stretch]:
    carried: list[Stretch] = []
    for stretch in stretches:
        previous = carried[-1] if carried else None
        if previous and previous.name and stretch.bass is not None and (stretch.name is None or stretch.measure == previous.measure):
            tones = {(previous.root + step) % 12 for step in QUALITIES[previous.quality]}
            own = {(stretch.root + step) % 12 for step in QUALITIES[stretch.quality]} if stretch.name else stretch.heard
            weights = dict(stretch.profile)
            strong = {pc for pc, weight in weights.items() if weight >= STRONG * max(weights.values())}
            if stretch.bass in tones and strong <= tones and own <= tones:
                if stretch.measure == previous.measure:
                    carried[-1] = Stretch(previous.measure, previous.start, stretch.end, previous.name, previous.root, previous.quality,
                                          previous.bass, previous.profile)
                else:
                    carried.append(Stretch(stretch.measure, stretch.start, stretch.end, previous.name, previous.root, previous.quality,
                                           previous.bass, previous.profile))
                continue
        carried.append(stretch)
    return carried


CHORD_NAMES = (
    "CHORD NAMES (worked out by the server from the notes, as a player would write them; one line a bar, a name "
    "with @beat starts there, a name without one starts on beat 1)\n"
    "A dash means the notes give no clear chord there: say so rather than name one. When the user asks for chord "
    "names, give these unchanged; Roman numerals still come from the NOTES table.\n"
)


def as_text(index: ScoreIndex, first: int | None = None, last: int | None = None) -> str:
    played = [measure for measure in index.measures if any(event.pitch for event in measure.events)]
    if sum(1 for measure in played if measure.chord_symbols) >= PRINTED_SHARE * len(played):
        return ""
    shown = index.select(first, last)
    start = index.measures.index(shown[0])
    by_bar: dict[int, list[Stretch]] = defaultdict(list)
    for stretch in name_chords(index.measures[:start + len(shown)]):
        by_bar[stretch.measure].append(stretch)
    lines = []
    for measure in shown:
        names = []
        for stretch in by_bar[measure.number]:
            if stretch.name or not names or not names[-1].startswith("—"):
                names.append((stretch.name or "—") + ("" if stretch.start == 0 else f"@{round(measure.beat_of(stretch.start), 2):g}"))
        lines.append(f"m{measure.name}: " + ("  ".join(names) or "—"))
    return CHORD_NAMES + "\n".join(lines)
