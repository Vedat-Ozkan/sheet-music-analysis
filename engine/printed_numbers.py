from __future__ import annotations

import json
import logging
import os
import re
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


def as_printed(names: list[str], printed: dict[int, int], first_line: int, short_opening: bool) -> list[str] | None:
    counted = [int(name) if name.isdigit() else None for name in names]
    seen = {bar: number for bar, number in sorted(printed.items()) if counted[bar] is not None}
    agreed = _agreeing(seen, counted)
    if _starts_again(seen, agreed, counted):
        return None
    opening = counted[0]
    if opening is None:
        return None
    moved = {bar: number - counted[bar] for bar, number in agreed.items()}
    if not any(one == other for one, other in pairwise(moved.values())):
        lone = len(seen) == 1 and {bar: number - counted[bar] for bar, number in seen.items()}
        pickup_counted_otherwise = {-1} if opening == 1 and short_opening else {1} if opening == 0 else set()
        if not lone or not set(lone.values()) <= pickup_counted_otherwise:
            return None
        moved = lone
    first = next(iter(moved))
    before = moved[first]
    if first >= first_line and not (before >= first_line or _pickup_moves(opening, before, short_opening)):
        before = 0
    if opening + before < (0 if short_opening else 1):
        return None
    return _named(names, counted, moved, before)


def _agreeing(seen: dict[int, int], counted: list[int | None]) -> dict[int, int]:
    best: dict[int, dict[int, int]] = {}
    for bar, number in seen.items():
        chains = [chain for earlier, chain in best.items() if 0 < number - seen[earlier]
                  and abs(number - seen[earlier] - counted[bar] + counted[earlier]) <= BARS_MISCOUNTED]
        best[bar] = {**max(chains, key=len, default={}), bar: number}
    return max(best.values(), key=len, default={})


def _starts_again(seen: dict[int, int], agreed: dict[int, int], counted: list[int | None]) -> bool:
    others = [(number, number - counted[bar]) for bar, number in seen.items() if bar not in agreed]
    return any(one[1] == other[1] for one, other in pairwise(others))


def _pickup_moves(opening: int, move: int, short_opening: bool) -> bool:
    return (opening, move) == (0, 1) or (opening, move) == (1, -1) and short_opening


def _named(names: list[str], counted: list[int | None], moved: dict[int, int], before: int) -> list[str]:
    move, following, named = before, sorted(moved), []
    for bar, (name, count) in enumerate(zip(names, counted)):
        while following and following[0] <= bar:
            move = moved[following.pop(0)]
        if count is None:
            named.append(re.sub(r"\d+", lambda number: str(int(number.group()) + move), name, count=1))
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


def systems_of(score: ET.Element, spaces: dict[int, float], bars_before: int = 0) -> list[System]:
    parts = score.findall("part")
    staves = [int(part.findtext("measure/attributes/staves", "1")) for part in parts]
    pages = [int(field.get("name").rpartition("-")[2]) for field in score.iter("miscellaneous-field")
             if field.get("name", "").startswith("source-sheet-")]
    found, turned, bottom = [], 0, 0.0
    for bar, measures in enumerate(zip(*(part.findall("measure") for part in parts))):
        prints = [measure.find("print") for measure in measures]
        turned += any(shown is not None and shown.get("new-page") == "yes" for shown in prints)
        shown = [(shown, count) for shown, count in zip(prints, staves) if shown is not None and shown.find("system-layout") is not None]
        if not shown or turned >= len(pages) or pages[turned] not in spaces:
            continue
        space = spaces[pages[turned]]
        from_top = shown[0][0].findtext("system-layout/top-system-distance")
        top = float(from_top) if from_top else bottom + float(shown[0][0].findtext("system-layout/system-distance", "0"))
        gaps = sum(float(gap.text) for layout, _ in shown for gap in layout.findall("staff-layout/staff-distance"))
        bottom = top + gaps + STAFF_TENTHS * sum(count for _, count in shown)
        left = float(shown[0][0].findtext("system-layout/system-margins/left-margin", "0"))
        found.append(System(pages[turned], bars_before + bar, *(tenths * space / 10 for tenths in (left, top, bottom)), space))
    return found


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
