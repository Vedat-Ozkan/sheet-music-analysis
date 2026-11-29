from __future__ import annotations

from collections.abc import Callable, Iterator
from fractions import Fraction
from functools import partial

from engine.score import STEPS, Event, Measure, ScoreIndex, alteration

SIGNATURES = {"f": "flat", "s": "sharp"}
Beat = tuple[list[Event], list[Event], list[Event], list[str]]


def midi(pitch: str) -> int:
    accidental = pitch[1:].rstrip("0123456789-")
    octave = int(pitch[1 + len(accidental) :])
    return STEPS[pitch[0]] + alteration(accidental) + 12 * (octave + 1)


def describe_key_signature(signature: str) -> str:
    if not signature or signature == "0":
        return "no sharps or flats"
    count, kind = signature[:-1], SIGNATURES.get(signature[-1], "")
    return f"{count} {kind}{'' if count == '1' else 's'}"


def _beats(measure: Measure) -> Iterator[Beat]:
    notes = [event for event in measure.events if event.pitch and not event.grace]
    for number in range(measure.beat_count):
        start, end = number * measure.beat_length, (number + 1) * measure.beat_length
        starting = [event for event in notes if start <= event.onset < end]
        held = [event for event in notes if event.onset < start < event.onset + event.duration]
        printed = [f"{symbol}@{round(measure.beat_of(at), 2):g}" for at, symbol in sorted(measure.chord_symbols) if start <= at < end]
        yield starting, held, sorted(starting + held, key=lambda event: midi(event.pitch)), printed


def _classes(sounding: list[Event]) -> str:
    return " ".join(dict.fromkeys(event.pitch.rstrip("0123456789") for event in sounding))


def _chord_symbols(printed: list[str]) -> str:
    return f" | chord symbol {' '.join(printed)}" if printed else ""


def _bar_row(heading: str, beats: list[Beat]) -> str:
    entries = [f"b{number} " + (f"{sounding[0].pitch}: {_classes(sounding)}" if sounding else "rest")
               for number, (_, _, sounding, _) in enumerate(beats, 1)]
    return " | ".join([heading, *entries]) + _chord_symbols([symbol for *_, printed in beats for symbol in printed])


def _beat_rows(measure: Measure, beats: list[Beat]) -> list[str]:
    rows = []
    for number, (starting, held, sounding, printed) in enumerate(beats):
        chord_symbols = _chord_symbols(printed)
        if not sounding:
            rows.append(f"  b{number + 1} | rest{chord_symbols}")
            continue
        row = f"  b{number + 1} | bass {sounding[0].pitch} | {_classes(sounding)}"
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
    return table(index, first, last)(by_bar=False)


def table(index: ScoreIndex, first: int | None = None, last: int | None = None) -> Callable[..., str]:
    return partial(_written, index, [(measure, list(_beats(measure))) for measure in index.select(first, last)])


def _written(index: ScoreIndex, walked: list[tuple[Measure, list[Beat]]], *, by_bar: bool) -> str:
    measures = [measure for measure, _ in walked]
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
        BAR_ROWS if by_bar else BEAT_ROWS,
        *([CHORD_SYMBOLS] if any(measure.chord_symbols for measure in measures) else []),
        "",
    ]
    meter, key = shown.meter, shown.key_signature
    for measure, beats in walked:
        changes = []
        if measure.meter != meter:
            changes.append(f"{measure.meter}; one beat = {_beat(measure)}")
        if measure.key_signature != key:
            changes.append(f"key signature: {describe_key_signature(measure.key_signature)}")
        meter, key = measure.meter, measure.key_signature
        heading = f"m{measure.name}" + (f" ({'; '.join(changes)})" if changes else "")
        lines += [_bar_row(heading, beats)] if by_bar else [heading, *_beat_rows(measure, beats)]
    return "\n".join(lines)


BEAT_ROWS = "Each row: beat | lowest note | pitch classes sounding, low to high | notes per staff as pitch@beat-where-it-starts."
BAR_ROWS = ("Each row is one bar, with an entry for each beat: b and the beat's number, its lowest note, then after the colon "
            "the pitch classes sounding, low to high.")
CHORD_SYMBOLS = (
    "The user's copy prints chord symbols above the staff; a row ends with them as 'chord symbol NAME@beat'. Relate "
    "your own labels to them (for example A7 in E major is IV7), and tell the user where your reading of the notes "
    "differs from a printed symbol."
)


def _beat(measure: Measure) -> str:
    unit = float(measure.beat_length)
    return f"{unit:g} quarter note{'' if unit == 1 else 's'}"
