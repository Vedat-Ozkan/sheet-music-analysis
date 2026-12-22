from __future__ import annotations

import json
import os
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from itertools import combinations

import numpy as np

STAFF_HEIGHT = 40
MOST_UNREAD = 3
FEWEST_READ = 3
FIT_WITHIN = 0.5
SAME_LINE = 4
LINE_FILL, LINE_NEAR, LINE_FAR, LINE_ALONE = 0.8, 2, 16, 2
CLEF_FROM, CLEF_TO, CLEF_FILL = 0.5, 3.5, 0.25
NEIGHBOUR_FILL, BAR_LINE_INK, FEWEST_BAR_LINES = 0.3, 0.95, 2


def printed_staves(data: bytes, *numbers: int) -> list[dict | None]:
    from engine.picture_check import page_image

    pages = []
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "page.png")
        for number in numbers:
            page_image(data, number, path)
            image, systems = _traced(path)
            pages.append(_places(image, systems, lambda index: {
                "music": _staves_with_music(image, systems[index]), "one_line": _one_line_staves(image < 0.5, systems, index)}) if systems else None)
    return pages


def lines_left_out(pages: bytes) -> list[list[int]]:
    return [_lines_left_out(path, read) for path, read in json.loads(pages)]


def _lines_left_out(path: str, read: list[list[float]]) -> list[int]:
    image, systems = _traced(path)
    if not systems or not lines_read_before_each_left_out(_places(image, systems, lambda index: {"music": [True]}), read):
        return []
    return lines_read_before_each_left_out(_places(image, systems, lambda index: {"music": _staves_with_music(image, systems[index])}), read)


def _traced(path: str) -> tuple[np.ndarray | None, list[dict]]:
    from kit import notetool

    try:
        return notetool.analyse(path, with_bar_lines=False)
    except SystemExit:
        return None, []


def _places(image: np.ndarray, systems: list[dict], more_about) -> dict:
    return {"height": len(image), "space": float(np.median([system["sp"] for system in systems])),
            "systems": [{"tops": [float(staff["L"][0][_middle(system)]) for staff in system["staves"]], **more_about(index)}
                        for index, system in enumerate(systems)]}


def _middle(system: dict) -> int:
    return (system["x0"] + system["x1"]) // 2


def _staves_with_music(image: np.ndarray, system: dict) -> list[bool]:
    from kit import notetool

    space = system["sp"]
    flat, places, _, bottoms = notetool.rectify(image, system, notetool.S, system["x0"], min(image.shape[1], int(system["x1"] + space)))
    after_the_clef = system["x0"] + notetool.CLEF_ROOM * space
    with_notes = {head["staff"] for head in notetool.find_heads(flat, bottoms)
                  if places[min(int(head["x"]), len(places) - 1)] >= after_the_clef}
    return [index in with_notes and _opens_with_a_clef(image < 0.5, staff, space) for index, staff in enumerate(system["staves"])]


def _opens_with_a_clef(ink: np.ndarray, staff: dict, space: float) -> bool:
    columns = np.arange(int(staff["x0"] + CLEF_FROM * space), int(staff["x0"] + CLEF_TO * space))
    lines = staff["L"][:, columns]
    between = ((lines[:-1] + lines[1:]) / 2).round().astype(int)
    return bool(ink[between, columns].any(0).mean() >= CLEF_FILL)


def _one_line_staves(ink: np.ndarray, systems: list[dict], index: int) -> int:
    system = systems[index]
    space, middle = system["sp"], _middle(system)
    top, bottom = system["staves"][0]["L"][0][middle], system["staves"][-1]["L"][4][middle]
    above = systems[index - 1]["staves"][-1]["L"][4][middle] + LINE_NEAR * space if index else 0
    below = systems[index + 1]["staves"][0]["L"][0][middle] - LINE_NEAR * space if index + 1 < len(systems) else len(ink)
    filled = ink[:, system["x0"]:system["x1"] + 1].mean(1)
    sides = ((range(int(bottom + LINE_NEAR * space), int(min(bottom + LINE_FAR * space, below))), system["staves"][-1]["L"][0]),
             (range(int(top - LINE_NEAR * space), int(max(top - LINE_FAR * space, above)), -1), system["staves"][0]["L"][4]))
    found = 0
    for rows, far_line in sides:
        line = next((row for row in rows if filled[row] >= LINE_FILL and _alone(filled, row, space)), None)
        found += int(line is not None and _bar_lines_to(ink, system, far_line, line) >= FEWEST_BAR_LINES)
    return found


def _alone(filled: np.ndarray, row: int, space: float) -> bool:
    return not any(filled[other] >= NEIGHBOUR_FILL for other in range(max(0, int(row - LINE_ALONE * space)), min(len(filled), int(row + LINE_ALONE * space)))
                   if abs(other - row) > space / 2)


def _bar_lines_to(ink: np.ndarray, system: dict, far_line: np.ndarray, line: int) -> int:
    runs: list[list[int]] = []
    for x in range(system["x0"], system["x1"] + 1):
        first, end = sorted((int(far_line[x]), line))
        if ink[first:end + 1, max(x - 1, 0):x + 2].any(1).mean() < BAR_LINE_INK:
            continue
        if runs and x - runs[-1][-1] <= 2:
            runs[-1].append(x)
        else:
            runs.append([x])
    return sum(len(run) <= system["sp"] for run in runs)


def read_staves(score: bytes) -> list[list[dict]] | None:
    root = ET.fromstring(score)
    parts = root.findall("part")
    staves = [int(part.findtext("measure/attributes/staves") or 1) for part in parts]
    pages: list[list[dict]] = []
    bottom = 0.0
    for position, bars in enumerate(zip(*(part.findall("measure") for part in parts)), start=1):
        prints = [bar.find("print") for bar in bars]
        starts = prints[0] is not None and (prints[0].get("new-system") == "yes" or prints[0].get("new-page") == "yes")
        if pages and not starts:
            pages[-1][-1]["positions"].append(position)
            continue
        if not pages or prints[0] is not None and prints[0].get("new-page") == "yes":
            pages.append([])
            bottom = float(root.findtext("defaults/page-layout/page-margins/top-margin") or 0)
        tops = _staff_tops(prints, staves, bottom)
        if tops is None:
            return None
        pages[-1].append({"positions": [position], "tops": tops})
        bottom = tops[-1] + STAFF_HEIGHT if tops else bottom
    return pages


def _staff_tops(prints: list, staves: list[int], bottom: float) -> list[float] | None:
    tops: list[float] = []
    for laid_out, count in zip(prints, staves):
        system = laid_out.find("system-layout") if laid_out is not None else None
        if system is None:
            continue
        for staff in range(1, count + 1):
            if not tops and staff == 1:
                gap = system.findtext("top-system-distance") or system.findtext("system-distance")
                start = bottom
            else:
                gap = laid_out.findtext(f"staff-layout[@number='{staff}']/staff-distance")
                start = tops[-1] + STAFF_HEIGHT
            if gap is None:
                return None
            tops.append(start + float(gap))
    return tops


def systems_without_a_staff(printed: dict, read: list[dict]) -> list[list[int]]:
    matched = _matched(printed, read)
    if matched is None:
        return []
    left_out, read_in = matched
    missing = {group: system["one_line"] + left_out[group] for group, system in enumerate(printed["systems"])}
    systems = sorted({system for group, found in read_in.items() if missing[group] for system in found})
    return [read[system]["positions"] for system in systems]


def bars_read_before_a_left_out_line(printed: dict, read: list[dict]) -> list[int]:
    matched = _matched(printed, read)
    if matched is None:
        return []
    _, read_in = matched
    systems = printed["systems"]
    left_out = [group for group, system in enumerate(systems) if group not in read_in and any(system["music"])
                and not any(_side_by_side(system, systems[other], printed["space"]) for other in read_in)]
    return sorted({max((read[system]["positions"][-1] for earlier in range(group) for system in read_in.get(earlier, ())),
                       default=read[0]["positions"][0] - 1) for group in left_out})


def lines_read_before_each_left_out(printed: dict, read: list[list[float]]) -> list[int]:
    reach, height = SAME_LINE * printed["space"], printed["height"]
    tops_read = [[top * height for top in line] for line in read]
    rows: list[list[dict]] = []
    for system in sorted(printed["systems"], key=lambda system: system["tops"][0]):
        if rows and any(_side_by_side(system, other, printed["space"]) for other in rows[-1]):
            rows[-1].append(system)
        else:
            rows.append([system])
    tops_printed = [[top for system in row for top in system["tops"]] for row in rows]

    def are_one(line: list[float], row: list[float]) -> bool:
        return any(abs(top - other) < reach for top in line for other in row)

    if not all(any(are_one(line, row) for row in tops_printed) for line in tops_read):
        return []
    return [sum(line[0] < row[0] for line in tops_read) for systems, row in zip(rows, tops_printed)
            if any(any(system["music"]) for system in systems) and not any(are_one(line, row) for line in tops_read)]


def _side_by_side(system: dict, other: dict, space: float) -> bool:
    return system["tops"][0] < other["tops"][-1] + 4 * space and other["tops"][0] < system["tops"][-1] + 4 * space


def _matched(printed: dict, read: list[dict]) -> tuple[Counter, dict[int, set[int]]] | None:
    shown = [(top, group) for group, system in enumerate(printed["systems"]) for top in system["tops"]]
    found = [(top, system) for system, laid_out in enumerate(read) for top in laid_out["tops"]]
    unread = len(shown) - len(found)
    if not 0 <= unread <= MOST_UNREAD or len(found) < FEWEST_READ:
        return None
    heights = np.stack([[top for top, _ in found], np.ones(len(found))], 1)
    best = None
    for left_out in combinations(range(len(shown)), unread):
        kept = np.array([top for index, (top, _) in enumerate(shown) if index not in left_out])
        (scale, shift), *_ = np.linalg.lstsq(heights, kept, rcond=None)
        error = np.abs(heights @ (scale, shift) - kept).max()
        if scale > 0 and (best is None or error < best[0]):
            best = (error, left_out)
    if best is None or best[0] >= FIT_WITHIN * printed["space"]:
        return None
    read_in = defaultdict(set)
    kept_groups = [group for index, (_, group) in enumerate(shown) if index not in best[1]]
    for group, (_, system) in zip(kept_groups, found):
        read_in[group].add(system)
    return Counter(shown[index][1] for index in best[1]), read_in


def positions_without_a_staff(printed: list[dict | None], read: list[list[dict]]) -> list[int]:
    return sorted({position for page, systems in _pages_to_compare(printed, read)
                   for positions in systems_without_a_staff(page, systems) for position in positions})


def positions_before_left_out_lines(printed: list[dict | None], read: list[list[dict]]) -> list[int]:
    return [position for page, systems in _pages_to_compare(printed, read) for position in bars_read_before_a_left_out_line(page, systems)]


def _pages_to_compare(printed: list[dict | None], read: list[list[dict]]) -> list[tuple[dict, list[dict]]]:
    return [(page, systems) for page, systems in zip(printed, read) if page] if len(printed) == len(read) else []
