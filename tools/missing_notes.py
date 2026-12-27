"""Counts, for scans with a correct score, the bars whose reading lacks a printed note, by where the note went:
  shared head        the head is read, but once instead of once for each voice that holds it
  at another moment  the note is read elsewhere in its bar
  another pitch      the bar has a note of another pitch that is not printed, one for each such note
  missing            the note is not read at all
A bar counts under each kind it has. A note read with another length is none of them.
    PYTHONPATH=. .venv/bin/python tools/missing_notes.py READING.musicxml=CORRECT.musicxml ... [--bars]"""
import argparse
from collections import Counter
from fractions import Fraction
from pathlib import Path

from engine.render import score_index
from engine.score import Measure, midi

KINDS = "shared head", "at another moment", "another pitch", "missing"
Notes = Counter[tuple[int, Fraction]]


def notes(bar: Measure) -> Notes:
    return Counter((midi(event.pitch), event.onset) for event in bar.events if event.pitch and not event.grace)


def held_by_two_voices(bar: Measure) -> set[tuple[int, Fraction]]:
    heads = Counter((event.staff, midi(event.pitch), event.onset) for event in bar.events if event.pitch and not event.grace)
    return {(pitch, onset) for (_, pitch, onset), voices in heads.items() if voices > 1}


def pitches(at: Notes) -> Counter[int]:
    return Counter(pitch for pitch, _ in at.elements())


def same_bars(printed: list[Notes], read: list[Notes]) -> list[tuple[int, int]]:
    alike = [[sum((pitches(one) & pitches(other)).values()) for other in read] for one in printed]
    best = [[0] * (len(read) + 1) for _ in range(len(printed) + 1)]
    for i in reversed(range(len(printed))):
        for j in reversed(range(len(read))):
            best[i][j] = max(best[i + 1][j], best[i][j + 1], best[i + 1][j + 1] + alike[i][j])
    pairs, i, j = [], 0, 0
    while i < len(printed) and j < len(read):
        if alike[i][j] and best[i][j] == best[i + 1][j + 1] + alike[i][j]:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return pairs


def where_they_went(printed: Measure, read: Measure) -> Counter[str]:
    unread, unprinted = notes(printed) - notes(read), pitches(notes(read) - notes(printed))
    shared = Counter({head: times for head, times in unread.items() if head in held_by_two_voices(printed) and head in notes(read)})
    elsewhere = pitches(unread - shared) & unprinted
    left = (unread - shared).total() - elsewhere.total()
    misread = min(left, (unprinted - elsewhere).total())
    return +Counter(dict(zip(KINDS, (shared.total(), elsewhere.total(), misread, left - misread))))


def compared(reading: bytes, correct: bytes) -> tuple[int, dict[int, Counter[str]]]:
    read, printed = (score_index(score).measures for score in (reading, correct))
    pairs = same_bars([notes(bar) for bar in printed], [notes(bar) for bar in read])
    return len(pairs), {i + 1: found for i, j in pairs if (found := where_they_went(printed[i], read[j]))}


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("pairs", nargs="+")
    options.add_argument("--bars", action="store_true")
    chosen = options.parse_args()
    bars, lacking, total, alone = 0, 0, Counter(), Counter()
    for pair in chosen.pairs:
        reading, correct = map(Path, pair.split("="))
        count, found = compared(reading.read_bytes(), correct.read_bytes())
        bars, lacking = bars + count, lacking + len(found)
        for bar, kinds in found.items():
            total.update(kinds.keys())
            alone.update(kinds.keys() if len(kinds) == 1 else ())
            if chosen.bars:
                print(correct.stem, "bar", bar, dict(kinds))
    print(f"{bars} bars compared, {lacking} lack a printed note")
    for kind in KINDS:
        print(f"{kind:18}{total[kind]:5} bars, {alone[kind]} of them with no other kind")


if __name__ == "__main__":
    main()
