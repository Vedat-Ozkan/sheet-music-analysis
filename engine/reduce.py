from __future__ import annotations

import math
import re
from fractions import Fraction
from itertools import accumulate

from engine.score import IN_ENDINGS, TOLERANCE, Event, Measure, ScoreIndex, midi

SIGNATURES = {"f": "flat", "s": "sharp"}


def describe_key_signature(signature: str) -> str:
    if not signature or signature == "0":
        return "no sharps or flats"
    count, kind = signature[:-1], SIGNATURES.get(signature[-1], "")
    return f"{count} {kind}{'' if count == '1' else 's'}"


def _beat_rows(measure: Measure) -> list[str]:
    notes = [event for event in measure.events if event.pitch and not event.grace]
    rows = []
    for number in range(math.ceil(measure.sounding_length / measure.beat_length - TOLERANCE)):
        start, end = number * measure.beat_length, (number + 1) * measure.beat_length
        starting = [event for event in notes if start <= event.onset < end]
        held = [event for event in notes if event.onset < start < event.onset + event.duration]
        printed = " ".join(f"{symbol}@{round(measure.beat_of(at), 2):g}" for at, symbol in sorted(measure.chord_symbols) if start <= at < end)
        chord_symbols = f" | chord symbol {printed}" if printed else ""
        if not starting and not held:
            rows.append(f"  b{number + 1} | rest{chord_symbols}")
            continue
        sounding = sorted(starting + held, key=lambda event: midi(event.pitch))
        classes: list[str] = []
        for event in sounding:
            if event.pitch.rstrip("0123456789") not in classes:
                classes.append(event.pitch.rstrip("0123456789"))
        row = f"  b{number + 1} | bass {sounding[0].pitch} | {' '.join(classes)}"
        staves = sorted({event.staff for event in starting})
        for staff in staves:
            row += f" | staff {staff}: " + _onsets(measure, [event for event in starting if event.staff == staff])
        if held:
            row += " | held: " + " ".join(event.pitch for event in sorted(held, key=lambda event: midi(event.pitch)))
        rows.append(row + chord_symbols)
    return rows


def _onsets(measure: Measure, events: list[Event]) -> str:
    groups: dict[Fraction, list[Event]] = {}
    for event in events:
        groups.setdefault(event.onset, []).append(event)
    parts = []
    for onset in sorted(groups):
        names = "+".join(event.pitch for event in sorted(groups[onset], key=lambda event: midi(event.pitch)))
        parts.append(f"{names}@{round(measure.beat_of(onset), 2):g}")
    return " ".join(parts)


def as_text(index: ScoreIndex, first: int | None = None, last: int | None = None) -> str:
    measures = index.select(first, last)
    shown = measures[0] if measures else index.measures[0]
    lines = [
        f"Key signature: {describe_key_signature(shown.key_signature or index.key_signature)}. Meter: {shown.meter or index.meter or 'unknown'}; "
        f"one beat = {_beat(shown)}.",
        f"The score has measures {index.name_span}"
        + (" (0 is a pickup; its beat 1 is its first note)." if index.measures[0].name == "0" else ".")
        + (" A bar the file does not number gets the name of the bar before it plus a letter, e.g. 16a, as in most"
           " printed copies; the drawn pages show the same names." if any(not m.name.isdigit() for m in index.measures) else "")
        + (" The file's bar numbers start again partway through, so bars are counted here in order from the start, and"
           " the drawn pages show the same numbers; after the restart they run ahead of the user's printed copy, so say"
           " so if the user gives printed bar numbers." if index.named_by_count else ""),
        "Each row: beat | lowest note | pitch classes sounding, low to high | notes per staff as pitch@beat-where-it-starts.",
        *([CHORD_SYMBOLS] if any(measure.chord_symbols for measure in measures) else []),
        *([LOST_NUMBER] if any(SIGN_ALONE.search(symbol) for measure in measures for _, symbol in measure.chord_symbols) else []),
        "",
    ]
    meter, key = shown.meter, shown.key_signature
    for measure in measures:
        changes = []
        if measure.meter != meter:
            changes.append(f"{measure.meter}; one beat = {_beat(measure)}")
        if measure.key_signature != key:
            changes.append(f"key signature: {describe_key_signature(measure.key_signature)}")
        meter, key = measure.meter, measure.key_signature
        lines.append(f"m{measure.name}" + (f" ({'; '.join(changes)})" if changes else ""))
        lines += _beat_rows(measure)
    return "\n".join(lines)


LONGEST_WHOLE_TABLE = 45_000
LONGEST_PART = 30_000


def first_part(measures: list[Measure]) -> list[Measure]:
    ends = list(accumulate(sum(len(row) + 1 for row in _beat_rows(measure)) for measure in measures))
    if ends[-1] <= LONGEST_WHOLE_TABLE:
        return measures
    size = ends[-1] / math.ceil(ends[-1] / LONGEST_PART)

    def fitness(bar: int) -> tuple[bool, int, float]:
        distance = abs(ends[bar - 1] - size)
        near = distance <= size / 4
        return near, measures[bar - 1].closing if near else 0, -distance

    outside_endings = (bar for bar in range(1, len(measures)) if measures[bar - 1].closing != IN_ENDINGS)
    return measures[:max(outside_endings, key=fitness, default=len(measures))]


def parts(measures: list[Measure]) -> list[list[Measure]]:
    found = []
    while measures:
        found.append(first_part(measures))
        measures = measures[len(found[-1]):]
    return found


def span(measures: list[Measure]) -> tuple[str, str]:
    opening = measures[1] if measures[0].is_pickup and measures[1].number == 1 else measures[0]
    return opening.name, measures[-1].name


CHORD_SYMBOLS = (
    "The user's copy prints chord symbols above the staff; a row ends with them as 'chord symbol NAME@beat'. Relate "
    "your own labels to them (for example A7 in E major is IV7), and tell the user where your reading of the notes "
    "differs from a printed symbol."
)

SIGN_ALONE = re.compile(r"[#b]\)")
LOST_NUMBER = (
    "A chord symbol that ends in a sharp or flat with no number after it, such as Fm(#) or C#(5b), is damaged in the user's "
    "file: the sign may belong to the chord's name (F#m) or to one of its notes. Read the chord from the notes and tell the user."
)


def _beat(measure: Measure) -> str:
    unit = float(measure.beat_length)
    return f"{unit:g} quarter note{'' if unit == 1 else 's'}"
