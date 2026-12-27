from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from itertools import pairwise
from pathlib import Path

from engine.score import letters

log = logging.getLogger(__name__)

TEXT_READER = "/opt/homr/bin/python"
NUMBER_PLACES = Path(__file__).with_name("number_places.py")
SECONDS = 60
BARS_MISCOUNTED = 2
STAFF_TENTHS = 40


def as_printed(names: list[str], printed: dict[int, int], first_line: int, short_opening: bool, silent: set[int]) -> list[str] | None:
    counted = [int(name) if name.isdigit() else None for name in names]
    opening = counted[0]
    moves = {bar: number - counted[bar] for bar, number in sorted(printed.items()) if counted[bar] is not None}
    if opening is None or not moves:
        return None
    sure = {bar for bar, move in moves.items() if list(moves.values()).count(move) > 1}
    starts_again = next((later for earlier, later in pairwise(sorted(sure)) if printed[later] <= printed[earlier]), None)
    if starts_again:
        moves = {bar: move for bar, move in moves.items() if bar < starts_again}
    if sure:
        moves = _agreeing(moves, sure, printed)
    elif len(moves) > 1 or not _pickup_moves(opening, *moves.values(), short_opening):
        return None
    first = next(iter(moves))
    before = moves[first]
    starts_in_the_middle = before >= first_line and not any(bar < first for bar in {*silent, *printed})
    if first >= first_line and not starts_in_the_middle and not _pickup_moves(opening, before, short_opening):
        before = 0
    if counted[first] + before - printed[first] > BARS_MISCOUNTED:
        return None
    if opening + before < (0 if short_opening else 1) or starts_again and opening + before > 1:
        return None
    return _named(names, counted, moves, before)


def _agreeing(moves: dict[int, int], sure: set[int], printed: dict[int, int]) -> dict[int, int]:
    best: dict[int, dict[int, int]] = {}
    for bar, move in moves.items():
        chains = [chain for earlier, chain in best.items() if printed[earlier] < printed[bar]
                  and (abs(move - moves[earlier]) <= BARS_MISCOUNTED or {earlier, bar} <= sure)]
        best[bar] = {**max(chains, key=len, default={}), bar: move}
    return max(best.values(), key=len)


def _pickup_moves(opening: int, move: int, short_opening: bool) -> bool:
    return (opening, move) == (0, 1) or (opening, move) == (1, -1) and short_opening


def _named(names: list[str], counted: list[int | None], moved: dict[int, int], before: int) -> list[str]:
    move, following, named = before, sorted(moved), []
    for bar, (name, count) in enumerate(zip(names, counted)):
        while following and following[0] <= bar:
            move = moved[following.pop(0)]
        if count is None:
            named.append(name.replace(names[bar - 1], named[-1], 1))
            continue
        number = count + move
        most = counted[following[0]] + moved[following[0]] - 1 if following else number
        named.append(str(number) if number <= most else f"{most}{letters(number - most)}")
    return named


@dataclass
class System:
    page: int
    bar: int
    left: float
    top: float
    bottom: float
    space: float


def pages_of(score: ET.Element) -> list[int]:
    return [int(field.get("name").rpartition("-")[2]) for field in score.iter("miscellaneous-field")
            if field.get("name", "").startswith("source-sheet-")]


def systems_of(score: ET.Element, interlines: dict[int, float], page_widths: dict[int, int], bars_before: int = 0) -> list[System]:
    parts = score.findall("part")
    staves = [int(part.findtext("measure/attributes/staves", "1")) for part in parts]
    pages = pages_of(score)
    if not pages or pages[0] not in interlines or pages[0] not in page_widths:
        return []
    layout = score.find("defaults/page-layout")
    width = float(layout.findtext("page-width")) - sum(float(layout.findtext(f"page-margins/{side}-margin")) for side in ("left", "right"))
    enlarged = interlines[pages[0]] * width / 10 / page_widths[pages[0]]
    found, turned, bottom = [], 0, 0.0
    for bar, measures in enumerate(_side_by_side([part.findall("measure") for part in parts])):
        prints = [measure.find("print") if measure is not None else None for measure in measures]
        turned += any(shown is not None and shown.get("new-page") == "yes" for shown in prints)
        shown = [(shown, count) for shown, count in zip(prints, staves) if shown is not None and shown.find("system-layout") is not None]
        if not shown or turned >= len(pages) or pages[turned] not in interlines:
            continue
        space = interlines[pages[turned]] / enlarged
        from_top = shown[0][0].findtext("system-layout/top-system-distance")
        top = float(from_top) if from_top else bottom + float(shown[0][0].findtext("system-layout/system-distance", "0"))
        gaps = sum(float(gap.text) for layout, _ in shown for gap in layout.findall("staff-layout/staff-distance"))
        bottom = top + gaps + STAFF_TENTHS * sum(count for _, count in shown)
        left = float(shown[0][0].findtext("system-layout/system-margins/left-margin", "0"))
        found.append(System(pages[turned], bars_before + bar, *(tenths * space / 10 for tenths in (left, top, bottom)), space))
    return found


def _side_by_side(parts: list[list[ET.Element]]) -> list[tuple[ET.Element | None, ...]]:
    if len({len(bars) for bars in parts}) == 1:
        return list(zip(*parts))
    named = [{bar.get("number"): bar for bar in bars} for bars in parts]
    longest = max(named, key=len)
    if sum(map(len, named)) < sum(map(len, parts)) or set().union(*named) != longest.keys():
        return []
    return [tuple(bars.get(number) for bars in named) for number in longest]


def numbers_beside(source: bytes, systems: list[System], seconds: float = SECONDS) -> dict[int, int]:
    if not systems:
        return {}
    try:
        with tempfile.TemporaryDirectory(prefix="numbers_") as work:
            score = Path(work) / "score.pdf"
            score.write_bytes(source)
            answered = subprocess.run([TEXT_READER if os.path.exists(TEXT_READER) else sys.executable, "-I", str(NUMBER_PLACES), str(score)],
                                      input=json.dumps(list(map(asdict, systems))).encode(), capture_output=True,
                                      env={"PATH": os.defpath, "HOME": work}, timeout=max(0, min(SECONDS, seconds)), check=True)
        return {system.bar: number for system, number in zip(systems, json.loads(answered.stdout)) if number}
    except (subprocess.SubprocessError, OSError, ValueError) as error:
        log.warning("Printed bar numbers not read: %s", type(error).__name__)
        return {}


def starts_a_line(bar: ET.Element) -> bool:
    return any("yes" in (shown.get("new-system"), shown.get("new-page")) for shown in bar.findall("print"))
