from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from functools import cache
from itertools import groupby

import numpy as np

from engine.comparison import Label, sounding
from engine.score import Measure, ScoreIndex, fifths_of_signature, midi

MAJOR = {"I": 1, "I7": .6, "ii": .9, "ii7": .9, "iii": .6, "IV": .9, "IV7": .6, "V": 1, "V7": 1.3, "vi": .8, "vi7": .6,
         "viio": 1.1, "viiø7": 1.1, "viio7": .8, "iio": .3, "iiø7": .3, "iv": .3, "V/V": .35, "V7/V": .35, "V7/IV": .3,
         "V/ii": .2, "V7/ii": .3, "V/vi": .2, "V7/vi": .25}
MINOR = {"i": 1, "i7": .5, "iio": 1, "iiø7": 1.1, "III": .7, "iv": .9, "iv7": .7, "v": .3, "V": 1.1, "V7": 1.3, "VI": .8,
         "VI7": .5, "VII": .4, "VII7": .4, "viio": 1.1, "viio7": 1.3, "bII": .4, "V/iv": .25, "V7/iv": .3, "V/V": .25,
         "V7/V": .3, "V/VII": .3}
MAJOR_KEYS = ("C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
MINOR_KEYS = ("c", "c#", "d", "eb", "e", "f", "f#", "g", "g#", "a", "bb", "b")
KEYS = [name for pair in zip(MAJOR_KEYS, MINOR_KEYS) for name in pair]
INVERSIONS = {3: ("", "6", "64"), 4: ("7", "65", "43", "42")}
USUAL = 0.2
SEVENTH = 0.0375
RARE_SEVENTH = 0.05
SILENT_TONE = 0.18
ROOT_LOWEST = 0.0445
FAR_FROM_SIGNATURE = 0.02
CHORD_CHANGE = 0.08
OFF_THE_STRONG_BEATS = 0.05
KEY_CHANGE = 0.75
CADENCE = 0.147
OCTAVE = 12


@dataclass(frozen=True)
class Beat:
    measure: Measure
    onset: Fraction
    sounding: np.ndarray
    lowest: list[int]
    change: float


class Chords:
    def __init__(self) -> None:
        self.key, self.figure, self.tones, worth = [], [], [], []
        self.dominant, self.tonic = [], []
        for number, name in enumerate(KEYS):
            for figure, usual in (MINOR if number % 2 else MAJOR).items():
                chord = sounding(name, figure)
                tones = sorted(chord.tones, key=lambda tone: (tone - chord.root) % 12)
                shape = tuple((tone - chord.root) % 12 for tone in tones)
                self.key.append(number)
                self.figure.append(figure)
                self.tones.append(tones)
                self.dominant.append(figure in ("V", "V7", "viio", "viio7", "viiø7"))
                self.tonic.append(figure in ("I", "i"))
                worth.append(USUAL * usual - SEVENTH * (len(tones) == 4) - RARE_SEVENTH * (shape in ((0, 4, 7, 11), (0, 3, 7, 10))))
        self.key, self.dominant, self.tonic, self.worth = map(np.array, (self.key, self.dominant, self.tonic, worth))
        self.holds = np.array([[tone in tones for tone in range(12)] for tones in self.tones], float)
        self.root = np.array([tones[0] for tones in self.tones])

    def far_from(self, fifths: int) -> np.ndarray:
        steps = np.array([((number // 2 + 3 * (number % 2)) * 7 - fifths) % 12 for number in range(24)])
        return np.minimum(steps, 12 - steps)[self.key]

    def best_of_each_key(self, scores: np.ndarray) -> np.ndarray:
        order = np.lexsort((scores, self.key))
        return order[np.flatnonzero(np.diff(self.key[order], append=24))][self.key]


chords = cache(Chords)


def beats(index: ScoreIndex, bars: set[int]) -> list[Beat]:
    found = []
    for measure in index.measures:
        if measure.number not in bars:
            continue
        count = max(1, int(measure.length / measure.beat_length))
        step = measure.length / count
        notes = [(event.onset, event.onset + event.duration, midi(event.pitch)) for event in measure.events if event.pitch and not event.grace]
        for number in range(count):
            start, end = number * step, (number + 1) * step
            heard, lowest = np.zeros(12), set()
            for onset, stop, pitch in notes:
                heard[pitch % 12] += max(0, float(min(end, stop) - max(start, onset)))
            for moment in {start} | {onset for onset, *_ in notes if start <= onset < end}:
                lowest.add(min((pitch for onset, stop, pitch in notes if onset <= moment < stop), default=None))
            strong = 0 if number == 0 else 0.5 if 2 * number == count else 1
            if heard.any():
                found.append(Beat(measure, start, heard, sorted(lowest - {None}), CHORD_CHANGE + OFF_THE_STRONG_BEATS * strong))
    return found


def best_path(found: list[Beat]) -> list[int]:
    known = chords()
    everything = np.arange(len(known.worth))
    scores, steps = None, []
    for beat in found:
        fit = known.worth - FAR_FROM_SIGNATURE * known.far_from(fifths_of_signature(beat.measure.key_signature))
        fit += known.holds @ beat.sounding / beat.sounding.sum() - SILENT_TONE * (known.holds @ (beat.sounding == 0))
        fit += ROOT_LOWEST * (known.root == beat.lowest[0] % 12)
        if scores is not None:
            in_key = known.best_of_each_key(scores)
            dominant = known.best_of_each_key(np.where(known.dominant, scores, -np.inf))
            choices = np.stack([scores, scores[in_key] - beat.change,
                                np.where(known.tonic, scores[dominant] - beat.change + CADENCE, -np.inf),
                                np.full(len(everything), scores.max() - beat.change - KEY_CHANGE)])
            sources = np.stack([everything, in_key, dominant, np.full(len(everything), scores.argmax())])
            chosen = choices.argmax(axis=0)
            steps.append(sources[chosen, everything])
            fit += choices[chosen, everything]
        scores = fit
    path = [int(scores.argmax())]
    for step in reversed(steps):
        path.append(int(step[path[-1]]))
    return path[::-1]


@dataclass(frozen=True)
class Count:
    labels: list[Label]
    full: float


def count(index: ScoreIndex, bars: set[int]) -> Count:
    found = beats(index, bars)
    if not found:
        return Count([], 0.0)
    labels, before, lowest, full = [], None, None, 0
    path = best_path(found)
    for chord, group in groupby(zip(found, path), key=lambda pair: pair[1]):
        held = [beat for beat, _ in group]
        heard = sum(beat.sounding for beat in held)
        full += len(held) * (sum(heard[tone] > 0 for tone in chords().tones[chord]) >= 3)
    for beat, chord in zip(found, path):
        tones = chords().tones[chord]
        bass = next((pitch for pitch in beat.lowest if pitch % 12 in tones), None)
        above_the_bass = None not in (bass, lowest) and bass > lowest + OCTAVE
        if before and before[0] == chord and (bass is None or bass % 12 == before[1] or above_the_bass or beat.change == CHORD_CHANGE + OFF_THE_STRONG_BEATS):
            continue
        before, lowest = (chord, tones[0] if bass is None else bass % 12), bass
        head, slash, target = chords().figure[chord].partition("/")
        figure = head.rstrip("7") + INVERSIONS[len(tones)][tones.index(before[1])] + slash + target
        labels.append(Label(beat.measure.number, float(beat.measure.beat_of(beat.onset)), KEYS[chords().key[chord]], figure))
    return Count(labels, full / len(found))


def as_text(index: ScoreIndex, bars: set[int]) -> str:
    lines, key = {}, None
    for label in count(index, bars).labels:
        line = lines.setdefault(label.measure, [])
        line.append(f"b{label.beat:g} " + ("" if line and label.key == key else f"{label.key}: ") + label.figure)
        key = label.key
    return "\n".join(f"m{index.name_of(bar)}: " + ", ".join(line) for bar, line in lines.items())
