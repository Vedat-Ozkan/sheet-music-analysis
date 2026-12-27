from __future__ import annotations

from dataclasses import replace

from engine import chord_count
from engine.annotations import AnnotationList
from engine.check_analysis import ClarificationNeeded, letters_as_figures
from engine.comparison import Label, Timeline, compare, from_annotations
from engine.score import ScoreIndex

FAIR_GAP = 0.18
GAP_IN_ANOTHER_KEY = 0.1
KEY_RARELY_SHARED = 0.35
ROOTS_OFTEN_SHARED = 0.5
FULL_CHORDS = 0.65
FEWEST_BARS = 12
FEWEST_CHORDS = 8


def _in_figures(label: Label) -> Label:
    try:
        return replace(label, figure=letters_as_figures(label.figure))
    except ClarificationNeeded:
        return label


def _in_another_key(counted: list[Label], labels: list[Label], index: ScoreIndex) -> bool:
    shared = compare(counted, labels, index)
    return shared["key"] < KEY_RARELY_SHARED and shared["root"] >= ROOTS_OFTEN_SHARED


def bars_of_misfits(index: ScoreIndex, annotations: AnnotationList, bars: set[int]) -> set[int]:
    labels = [_in_figures(label) for label in from_annotations(annotations.model_dump(exclude_none=True))]
    labelled = {label.measure for label in labels} & bars
    passage = ScoreIndex.from_measures([measure for measure in index.measures if measure.number in labelled], index.meter, index.key_signature)
    timeline = Timeline(passage)
    given, _ = timeline.spans(labels)
    if len(labelled) < FEWEST_BARS or sum(chord is not None for *_, chord in given) < FEWEST_CHORDS:
        return set()
    counted = chord_count.count(index, labelled)
    gap = timeline.fit(timeline.spans(counted.labels)[0]) - timeline.fit(given)
    if counted.full < FULL_CHORDS or gap <= GAP_IN_ANOTHER_KEY:
        return set()
    if gap <= FAIR_GAP and not (annotations.harmony_keys() and _in_another_key(counted.labels, labels, passage)):
        return set()
    return {bar for bar in bars if min(labelled) <= bar <= max(labelled)}
