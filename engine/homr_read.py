# SPDX-License-Identifier: AGPL-3.0-only
import contextlib
import io
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from itertools import pairwise
from statistics import median

import cv2
import homr.main
import homr.staff_detection
import numpy as np
import onnxruntime
from homr.main import NoStaffDetectedError, ProcessingConfig, process_image
from homr.model import BarLine, MultiStaff
from homr.music_xml_generator import XmlGeneratorArguments, last_time_signatures
from homr.resize import calc_target_image_size
from homr.staff_parsing import _assign_parts

LEFT_OF_THE_MUSIC = 3
SHORT_STAFF = 0.75
JOINING_LINE = 0.8
STAFF_ENDS = 4
BAR_LINES_IN_LINE = 0.35

threads, images = int(sys.argv[1]), sys.argv[2:]
open_model = onnxruntime.InferenceSession
crop = homr.main.autocrop_with_offset
detect_staff = homr.main.detect_staff
repair_systems = homr.main.repair_systems
left_page = homr.staff_detection._left_page
cropped_widths = []


class TwoPagesSideBySide(Exception):
    pass


class StavesGroupedWrongly(Exception):
    pass


def open_without_busy_waiting(*args, **kwargs):
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = threads
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return open_model(*args, sess_options=options, **kwargs)


def crop_and_keep_width(image):
    cropped, offset = crop(image)
    cropped_widths.append(cropped.shape[1])
    return cropped, offset


def both_pages_or_none(staffs):
    kept = left_page(staffs)
    if len(kept) < len(staffs):
        raise TwoPagesSideBySide(f"{len(staffs) - len(kept)} of {len(staffs)} staves are on a second page")
    return kept


def staffs_of_the_music(*args):
    staffs = detect_staff(*args)
    if not staffs:
        return staffs
    left = median(staff.min_x for staff in staffs)
    width = median(staff.max_x - staff.min_x for staff in staffs)
    return [staff for staff in staffs
            if staff.min_x > left - LEFT_OF_THE_MUSIC * staff.average_unit_size or staff.max_x - staff.min_x > SHORT_STAFF * width]


def single_staffs(systems):
    parts = [part for system in systems for staff in system.staffs
             for part in (staff.is_grandstaff and staff.split() or [staff])]
    return sorted(parts, key=lambda staff: staff.min_y)


def line_height(staff, line, x):
    return int(np.interp(x, [point.x for point in staff.grid], [point.y[line] for point in staff.grid]))


def joined_at_the_left(upper, lower, ink):
    space, left = upper.average_unit_size, min(upper.min_x, lower.min_x)
    gap = ink[line_height(upper, -1, left):line_height(lower, 0, left),
              max(0, int(left - 4 * space)):int(left + 2 * space)]
    if gap.shape[0] < space:
        return False
    return cv2.dilate(gap, np.ones((3, int(space / 2) | 1), np.uint8)).mean(axis=0).max() >= JOINING_LINE


def bar_line_places(staff, bar_lines):
    ends, width = STAFF_ENDS * staff.average_unit_size, staff.max_x - staff.min_x
    return [(x - staff.min_x) / width for x, y in bar_lines
            if staff.min_x + ends < x < staff.max_x - ends and line_height(staff, 0, x) <= y <= line_height(staff, -1, x)]


def share_of_bar_lines_in_line(neighbours, bar_lines):
    in_line = compared = 0
    for upper, lower in neighbours:
        above, below = bar_line_places(upper, bar_lines), bar_line_places(lower, bar_lines)
        space = upper.average_unit_size / (upper.max_x - upper.min_x)
        in_line += sum(any(abs(place - other) <= space for other in below) for place in above)
        compared += max(len(above), len(below))
    return in_line / compared if compared else float("nan")


def bar_lines_of(systems):
    return [symbol.center for system in systems for staff in system.staffs
            for symbol in staff.symbols if isinstance(symbol, BarLine)]


def is_one_staff(system):
    return len(single_staffs([system])) == 1


def neighbours_by_place(systems):
    places = defaultdict(list)
    for system in systems:
        staffs = single_staffs([system])
        for place, pair in enumerate(pairwise(staffs)):
            places[len(staffs), place].append(pair)
    return places.values()


def systems_of_the_page(debug, systems):
    grey = cv2.cvtColor(debug.original_image, cv2.COLOR_BGR2GRAY)
    ink = cv2.threshold(grey, 0, 1, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    bar_lines = bar_lines_of(systems)

    def share(neighbours):
        return share_of_bar_lines_in_line(neighbours, bar_lines)

    def any_joined(neighbours):
        return any(joined_at_the_left(upper, lower, ink) for upper, lower in neighbours)

    neighbours = list(pairwise(single_staffs(systems)))
    if not share(neighbours) >= BAR_LINES_IN_LINE and not any_joined(neighbours):
        return [MultiStaff([staff], []) for staff in single_staffs(systems)]
    repaired = repair_systems(debug, systems)
    beside_one_staff = [(single_staffs([upper])[-1], single_staffs([lower])[0]) for upper, lower in pairwise(repaired)
                        if is_one_staff(upper) or is_one_staff(lower)]
    if share(beside_one_staff) >= BAR_LINES_IN_LINE:
        raise StavesGroupedWrongly("staves that share their bar lines were not put together")
    if any(share(pairs) < BAR_LINES_IN_LINE and not any_joined(pairs) for pairs in neighbours_by_place(repaired)):
        raise StavesGroupedWrongly("staves that do not share their bar lines were put together")
    if _assign_parts(repaired) is None:
        raise StavesGroupedWrongly("systems with different staves that do not fit together")
    return repaired


onnxruntime.InferenceSession = open_without_busy_waiting
onnxruntime.set_default_logger_severity(3)
homr.main.autocrop_with_offset = crop_and_keep_width
homr.main.detect_staff = staffs_of_the_music
homr.main.repair_systems = systems_of_the_page
homr.staff_detection._left_page = both_pages_or_none
config = ProcessingConfig(enable_debug=False, enable_cache=False, write_staff_positions=False, read_staff_positions=False,
                          selected_staff=-1, transformer_use_gpu=False, segnet_use_gpu=False, coreml_encoder=False,
                          title_detection=False)
meters = None
for image in images:
    started = time.monotonic()
    printed = io.StringIO()
    try:
        with contextlib.redirect_stderr(printed):
            read = process_image(image, config, XmlGeneratorArguments(), meters)
        meters = last_time_signatures(ET.parse(read).getroot())
        record = {"outcome": "done"}
    except NoStaffDetectedError:
        record = {"outcome": "no music"}
    except Exception as error:
        record = {"outcome": "failed", "problem": f"{type(error).__name__}: {error}"[-300:]}
    note_head = re.search(r"Average note head height: ([\d.]+)", printed.getvalue())
    if note_head:
        width = cropped_widths[-1]
        record["note_head"] = round(float(note_head.group(1)) * width / calc_target_image_size(width, 1)[0], 1)
    print(json.dumps({"image": image, **record, "seconds": round(time.monotonic() - started, 1)}), flush=True)
    if record["outcome"] == "failed":
        break
