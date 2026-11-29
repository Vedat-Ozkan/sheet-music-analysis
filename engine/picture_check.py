from __future__ import annotations

import hashlib
import multiprocessing
import os
import re
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from kit import note_rules

STAVES = "a page writes no more staves than it has"
HEADS_NOT_WRITTEN = "every sure note head on the page is in the list"
NOTES_NOT_FOUND = "every filled note written has a head on the page"
MEASURED = "a page handed in is measured against the PDF"
NOT_MATCHING = "On page {page}, {bars} {verb} not match the printed notes"
BAR_MISSING = "On page {page}, a bar may be missing next to {bars}"
HEADS = 3
NOT_FOUND_PER_BAR = 5
MOST_STAVES = 4
WORKERS = 2
CLEF_STEPS = {"G": 30, "F": 18}
GAP, MERGE = -0.3, -0.5
KIT = Path(__file__).parent.parent / "kit"
CLEF_TOKEN = re.compile(r"clef=(\S+)")
PITCH = re.compile(r"\(*([gu])?([A-G])(?:##?|bb?)?(-?\d)")


@dataclass
class Note:
    staff: int
    tone: int
    step: int
    filled: bool
    grace: bool


@dataclass
class Page:
    names: list[str]
    bars: list[list[Note]]
    opening: list[dict[int, int]]
    staves: int
    unjudged: str | None


@dataclass
class Disagreement:
    rule: str
    system: int
    written: list[int]
    boxes: int
    count: int
    bar_missing: bool = False


@cache
def kit_version() -> str:
    return hashlib.sha256((KIT / "notetool.py").read_bytes()).hexdigest()[:12]


def read_page(text: str) -> Page:
    names, bars, opening, clefs, unjudged, div, staves = [], [], [], {}, None, 1, set()
    for line in filter(None, map(str.strip, text.splitlines())):
        if head := note_rules.HEADER.fullmatch(line):
            div = int(head[2])
            continue
        if note_rules.BAR_LINE.fullmatch(line):
            names.append(line.split()[0][1:])
            bars.append([])
            opening.append({})
            continue
        label, _, body = line.partition(":")
        if label == "t":
            unjudged = unjudged or "a staff with its own key signature"
        if not re.fullmatch(r"\d+\.\d+", label) or not bars:
            continue
        staff, duration = int(label.split(".")[0]), 0
        staves.add(staff)
        opening[-1].setdefault(staff, CLEF_STEPS.get(clefs.get(staff, "G"), CLEF_STEPS["G"]))
        for token in body.split():
            if clef := CLEF_TOKEN.fullmatch(token):
                clefs[staff] = clef[1]
                if clef[1] not in CLEF_STEPS:
                    unjudged = unjudged or f"a {clef[1]} clef"
            elif note_rules.OCTAVE_LINE.fullmatch(token):
                unjudged = unjudged or "an octave line"
            elif token.isdigit():
                duration = int(token)
            else:
                for part in token.split("+"):
                    if pitch := PITCH.match(part):
                        tone = 7 * int(pitch[3]) + "CDEFGAB".index(pitch[2])
                        bars[-1].append(Note(staff, tone, tone - CLEF_STEPS.get(clefs.get(staff, "G"), 30), duration < 2 * div,
                                             bool(pitch[1])))
    pitched = {note.staff for bar in bars for note in bar}
    if staves - pitched:
        unjudged = unjudged or "a staff with no pitched notes"
    return Page(names, bars, opening, max(staves, default=0), unjudged)


def measure_page(pdf: bytes, number: int) -> list[dict]:
    from kit import notetool
    import pypdfium2

    page = pypdfium2.PdfDocument(pdf)[number - 1]
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "page.png")
        page.render(scale=notetool.PAGE_WIDTH / page.get_width()).to_pil().convert("RGB").save(path)
        image, systems = notetool.analyse(path)
    measured = []
    for system in systems:
        pad = int(system["sp"])
        flat, xs, _, bottoms = notetool.rectify(image, system, notetool.S, max(0, system["x0"] - pad),
                                               min(image.shape[1], system["x1"] + pad))
        heads = [dict(staff=int(head["staff"]), step=round(float(head["step"])), sure=not head["doubt"],
                      x=int(xs[min(int(head["x"]), len(xs) - 1)])) for head in notetool.find_heads(flat, bottoms)]
        measured.append(dict(staves=len(system["staves"]), bars=[[int(a), int(b)] for a, b in system["bars"]], heads=heads))
    return measured


POOLS: list[ProcessPoolExecutor] = []


def _pool() -> ProcessPoolExecutor:
    if not POOLS:
        POOLS.append(ProcessPoolExecutor(WORKERS, mp_context=multiprocessing.get_context("spawn")))
    return POOLS[0]


def _replace_broken_pool() -> None:
    POOLS.pop().shutdown(wait=False, cancel_futures=True)


def measure_pages(pdf: bytes, numbers: list[int], deadline: float) -> dict[int, list[dict] | None]:
    try:
        futures = {_pool().submit(measure_page, pdf, number): number for number in numbers}
    except BrokenProcessPool:
        _replace_broken_pool()
        futures = {_pool().submit(measure_page, pdf, number): number for number in numbers}
    done, late = wait(futures, timeout=deadline)
    for future in late:
        future.cancel()
    if any(isinstance(future.exception(), BrokenProcessPool) for future in done):
        _replace_broken_pool()
    return {futures[future]: None if future in late or future.exception() else future.result() for future in futures}


def unjudged(page: Page, measured: list[dict]) -> str | None:
    if page.unjudged:
        return page.unjudged
    counts = {system["staves"] for system in measured}
    if len(counts) != 1:
        return "systems with different numbers of staves"
    if max(counts) > MOST_STAVES:
        return f"more than {MOST_STAVES} staves"
    if page.staves < counts.pop():
        return "fewer staves written than printed"
    return None


def doubts(text: str, measured: list[dict], number: int, score_bars: list[int]) -> tuple[list, str | None]:
    from engine.from_notes import Doubt

    page = read_page(text)
    if why := unjudged(page, measured):
        return [], why
    printed = max(system["staves"] for system in measured)
    if page.staves > printed:
        return [Doubt(STAVES, number, f"Page {number} has {printed} staves in a system; your list has {page.staves}.",
                      f"Page {number} has {printed} staves in a system but the reading has {page.staves}")], None
    found = []
    for disagreement in disagreements(page, measured):
        names = listed([page.names[k] for k in disagreement.written])
        where = f"Page {number}, system {disagreement.system}"
        if disagreement.bar_missing:
            reason = (f"{where}: next to your {names} the page has {disagreement.count} note heads that are not in your "
                      "list; a bar may be missing here. Look at that stretch again.")
        elif disagreement.rule == HEADS_NOT_WRITTEN:
            reason = f"{where}, {names}: the page has {disagreement.count} note heads that are not in your list. Look at that bar again."
        else:
            reason = (f"{where}, {names}: {disagreement.count} of the notes you wrote have no note head on the page. "
                      "Look at that bar again.")
        mapped = len(score_bars) == len(page.names)
        said = (BAR_MISSING if disagreement.bar_missing else NOT_MATCHING) if mapped else f"On page {number}, some bars do not match the printed notes"
        found.append(Doubt(disagreement.rule, number, reason, said, tuple(score_bars[k] for k in disagreement.written) if mapped else ()))
    return found, None


def listed(names: list[str]) -> str:
    return f"bar {names[0]}" if len(names) == 1 else f"bars {', '.join(names[:-1])} and {names[-1]}"


def disagreements(page: Page, measured: list[dict]) -> list[Disagreement]:
    boxes = [(number, [head for head in system["heads"] if a <= head["x"] < b])
             for number, system in enumerate(measured, 1) for a, b in system["bars"]]
    found, before = [], None
    for written, taken in _aligned(page, boxes):
        heads = [head for _, box in taken for head in box]
        missing, extra = _differences(page, written, heads)
        system = taken[0][0] if taken else 0
        if extra >= HEADS:
            found.append(Disagreement(HEADS_NOT_WRITTEN, system, written or ([before] if before is not None else []), len(taken), extra,
                                      len(taken) > len(written)))
        elif missing >= NOT_FOUND_PER_BAR * max(1, len(written)):
            found.append(Disagreement(NOTES_NOT_FOUND, system, written, len(taken), missing))
        before = written[-1] if written else before
    return found


def _differences(page: Page, written: list[int], heads: list[dict]) -> tuple[int, int]:
    notes = [note for k in written for note in page.bars[k] if not note.grace]
    expected = Counter((note.staff, note.step) for note in notes if note.filled)
    placed = Counter((note.staff, note.step) for note in notes)
    every = Counter((head["staff"] + 1, head["step"]) for head in heads)
    sure = Counter((head["staff"] + 1, head["step"]) for head in heads if head["sure"])
    tones = {(note.staff, note.step): note.tone for note in notes}
    clefs: dict[int, set[int]] = {}
    for note in notes:
        clefs.setdefault(note.staff, set()).add(note.tone - note.step)
    for k in written:
        for staff, offset in page.opening[k].items():
            clefs.setdefault(staff, set()).add(offset)
    missing, extra = expected - every, sure - placed
    return (sum(missing.values()) - _across(missing, every - expected, tones, clefs),
            sum(extra.values()) - _across(placed - sure, extra, tones, clefs))


def _across(notes: Counter, heads: Counter, tones: dict, clefs: dict[int, set[int]]) -> int:
    pool = Counter(tones[place] for place, count in notes.items() for _ in range(count))
    matched = 0
    for (staff, step), count in heads.items():
        for _ in range(count):
            tone = next((step + offset for offset in clefs.get(staff, {CLEF_STEPS["G"]}) if pool[step + offset] > 0), None)
            if tone is not None:
                pool[tone] -= 1
                matched += 1
    return matched


def _aligned(page: Page, boxes: list[tuple[int, list[dict]]]) -> list[tuple[list[int], list[tuple[int, list[dict]]]]]:
    def similar(written: list[int], taken: list[int]) -> float:
        heads = [head for k in taken for head in boxes[k][1]]
        missing, extra = _differences(page, written, heads)
        total = sum(note.filled and not note.grace for k in written for note in page.bars[k]) + sum(head["sure"] for head in heads)
        return 1 - (missing + extra) / total if total else 1.0

    n, m = len(page.bars), len(boxes)
    best = [[-1e9] * (m + 1) for _ in range(n + 1)]
    move = [[(0, 0)] * (m + 1) for _ in range(n + 1)]
    best[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            options = []
            if i and j:
                options.append((best[i - 1][j - 1] + similar([i - 1], [j - 1]), (1, 1)))
            if i:
                options.append((best[i - 1][j] + GAP, (1, 0)))
            if j:
                options.append((best[i][j - 1] + GAP, (0, 1)))
            if i > 1 and j:
                options.append((best[i - 2][j - 1] + MERGE + 2 * similar([i - 2, i - 1], [j - 1]), (2, 1)))
            if i and j > 1:
                options.append((best[i - 1][j - 2] + MERGE + 2 * similar([i - 1], [j - 2, j - 1]), (1, 2)))
            if options:
                best[i][j], move[i][j] = max(options)
    steps, i, j = [], n, m
    while i or j:
        a, b = move[i][j]
        steps.append((list(range(i - a, i)), [boxes[k] for k in range(j - b, j)]))
        i, j = i - a, j - b
    return steps[::-1]
