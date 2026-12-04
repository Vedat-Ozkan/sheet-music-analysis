from __future__ import annotations

import ctypes
import hashlib
import multiprocessing
import os
import signal
import tempfile
import threading
import time
from collections import Counter
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from kit import note_rules

HEADS_NOT_WRITTEN = "every sure note head on the page is in the list"
MEASURED = "a page handed in is measured against the PDF"
NOT_MATCHING = "On page {page}, {bars} {verb} not match the printed notes"
BAR_MISSING = "On page {page}, a bar may be missing next to {bars}"
BAR_MISSING_FIRST = "On page {page}, a bar may be missing at the start of the page"
HEADS = 3
MOST_STAVES = 4
WORKERS = 2
CLEF_STEPS = {"G": 30, "F": 18}
GAP, MERGE = -0.3, -0.5
KIT = Path(__file__).parent.parent / "kit"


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
    system: int
    written: list[int]
    count: int
    bar_missing: bool


@cache
def kit_version() -> str:
    return hashlib.sha256((KIT / "notetool.py").read_bytes()).hexdigest()[:12]


def read_page(text: str) -> Page:
    names, bars, opening, unjudged, div, staves = [], [], [], None, 1, set()
    labels = [int(voice[1]) for line in text.splitlines() if (voice := note_rules.VOICE_LABEL.fullmatch(line.partition(":")[0].strip()))]
    clefs = {staff: note_rules.unstated_clef(staff, max(labels)) for staff in set(labels)}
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
        if not note_rules.VOICE_LABEL.fullmatch(label) or not bars:
            continue
        staff, duration = int(label.split(".")[0]), 0
        staves.add(staff)
        opening[-1].setdefault(staff, CLEF_STEPS.get(clefs[staff], CLEF_STEPS["G"]))
        for token in body.split():
            if clef := note_rules.CLEF.fullmatch(token):
                clefs[staff] = clef[1]
                if clef[1] not in CLEF_STEPS or clef[2]:
                    unjudged = unjudged or f"a {token[5:]} clef"
            elif note_rules.OCTAVE_LINE.fullmatch(token):
                unjudged = unjudged or "an octave line"
            elif token.isdigit():
                duration = int(token)
            elif marked := note_rules.MARKED.fullmatch(token):
                sounding = marked[2]
                grace = sounding.startswith(("g", "u"))
                for pitch in note_rules.NAMED_PITCH.finditer(sounding[1:] if grace else sounding):
                    tone = 7 * int(pitch[2]) + "CDEFGAB".index(pitch[1][0])
                    bars[-1].append(Note(staff, tone, tone - CLEF_STEPS.get(clefs[staff], CLEF_STEPS["G"]),
                                         duration < 2 * div, grace))
    pitched = {note.staff for bar in bars for note in bar}
    if staves - pitched:
        unjudged = unjudged or "a staff with no pitched notes"
    return Page(names, bars, opening, max(staves, default=0), unjudged)


def page_image(pdf: bytes, number: int, path: str) -> None:
    from kit import notetool
    import pypdfium2

    page = pypdfium2.PdfDocument(pdf)[number - 1]
    page.render(scale=notetool.PAGE_WIDTH / page.get_width()).to_pil().convert("RGB").save(path)


def measure_page(pdf: bytes, number: int) -> list[dict]:
    from kit import notetool

    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "page.png")
        page_image(pdf, number, path)
        try:
            image, systems = notetool.analyse(path)
        except SystemExit as stop:
            raise NotMeasurable(str(stop)) from None
    measured = []
    for system in systems:
        pad = int(system["sp"])
        flat, xs, _, bottoms = notetool.rectify(image, system, notetool.S, max(0, system["x0"] - pad),
                                               min(image.shape[1], system["x1"] + pad))
        heads = [dict(staff=int(head["staff"]), step=round(float(head["step"])), sure=not head["doubt"],
                      x=int(xs[min(int(head["x"]), len(xs) - 1)])) for head in notetool.find_heads(flat, bottoms)]
        measured.append(dict(staves=len(system["staves"]), bars=[[int(a), int(b)] for a, b in system["bars"]], heads=heads))
    return measured


MEASURING = threading.Lock()
PR_SET_PDEATHSIG = 1


class NotMeasurable(Exception):
    pass


def _dies_with(parent: int) -> None:
    ctypes.CDLL(None, use_errno=True).prctl(PR_SET_PDEATHSIG, signal.SIGKILL)
    if os.getppid() != parent:
        os._exit(1)


def measure_pages(pdf: bytes, numbers: list[int], deadline: float) -> dict[int, list[dict] | str]:
    return dict(zip(numbers, apart(measure_page, [(pdf, number) for number in numbers], deadline)))


def apart(work, calls: list[tuple], deadline: float) -> list:
    ends = time.monotonic() + deadline
    if not MEASURING.acquire(timeout=deadline):
        return ["deadline"] * len(calls)
    try:
        with multiprocessing.get_context("spawn").Pool(min(WORKERS, len(calls)), _dies_with, (os.getpid(),)) as pool:
            waiting = [pool.apply_async(work, call) for call in calls]
            found = []
            for result in waiting:
                try:
                    found.append(result.get(max(0.0, ends - time.monotonic())))
                except multiprocessing.TimeoutError:
                    found.append("deadline")
                except Exception as error:
                    found.append(type(error).__name__)
            return found
    finally:
        MEASURING.release()


def unjudged(page: Page, measured: list[dict]) -> str | None:
    if page.unjudged:
        return page.unjudged
    counts = {system["staves"] for system in measured}
    if len(counts) != 1:
        return "systems with different numbers of staves"
    if max(counts) > MOST_STAVES:
        return f"more than {MOST_STAVES} staves"
    if page.staves != counts.pop():
        return "a different number of staves written than traced"
    return None


def doubts(text: str, measured: list[dict], number: int, numbers: list[int]) -> tuple[list, str | None]:
    from engine.from_notes import Doubt

    page = read_page(text)
    if why := unjudged(page, measured):
        return [], why
    found = []
    for disagreement in disagreements(page, measured):
        where, heads = f"Page {number}, system {disagreement.system}", f"the page has {disagreement.count} note heads that are not in your list"
        if not disagreement.written:
            reason = f"{where}: before your first bar {heads}; a bar may be missing at the start of the page. Look at that stretch again."
            said, bars = BAR_MISSING_FIRST, [numbers[0]] if numbers else []
        else:
            names = listed([page.names[k] for k in disagreement.written])
            bars = [numbers[k] for k in disagreement.written]
            if disagreement.bar_missing:
                reason = f"{where}: next to your {names} {heads}; a bar may be missing here. Look at that stretch again."
                said = BAR_MISSING
            else:
                reason = f"{where}, {names}: {heads}. Look at that bar again."
                said = NOT_MATCHING
        found.append(Doubt(HEADS_NOT_WRITTEN, number, reason, said, tuple(sorted(set(bars)))))
    return found, None


def listed(names: list[str]) -> str:
    return f"bar {names[0]}" if len(names) == 1 else f"bars {', '.join(names[:-1])} and {names[-1]}"


def disagreements(page: Page, measured: list[dict]) -> list[Disagreement]:
    boxes = [(number, [head for head in system["heads"] if a <= head["x"] < b])
             for number, system in enumerate(measured, 1) for a, b in system["bars"]]
    found, before = [], None
    for written, taken in _aligned(page, boxes):
        _, extra = _differences(page, written, [head for _, box in taken for head in box])
        if extra >= HEADS:
            found.append(Disagreement(taken[0][0] if taken else 0, written or ([before] if before is not None else []), extra,
                                      len(taken) > len(written)))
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
