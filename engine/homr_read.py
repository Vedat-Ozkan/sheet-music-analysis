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
import homr.staff_relations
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
EMPTY_EDGE = 0.5
PAPER_AT_THE_LEFT = 2
LINES_THAT_SHOW = 0.5
STAFF_ENDS = 4
IN_ONE_SYSTEM = 2 / 3

threads, images = int(sys.argv[1]), sys.argv[2:]
open_model = onnxruntime.InferenceSession
crop = homr.main.autocrop_with_offset
detect_staff = homr.main.detect_staff
repair_systems = homr.main.repair_systems
left_page = homr.staff_detection._left_page
join_pieces = homr.staff_relations.join_pieces_with_model
cropped_widths = []
staffs_before_grouping = []


class TwoPagesSideBySide(Exception):
    pass


class GroupingNotKnown(Exception):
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


def join_pieces_and_keep_staffs(*args):
    staffs_before_grouping[:] = sorted(join_pieces(*args), key=lambda staff: staff.min_y)
    return list(staffs_before_grouping)


def line_height(staff, line, x):
    return int(np.interp(x, [point.x for point in staff.grid], [point.y[line] for point in staff.grid]))


def line_at_the_left(upper, lower, ink):
    space, left = upper.average_unit_size, min(upper.min_x, lower.min_x)
    gap = ink[line_height(upper, -1, left):line_height(lower, 0, left),
              max(0, int(left - 4 * space)):int(left + 2 * space)]
    if gap.shape[0] < space:
        return 0
    return cv2.dilate(gap, np.ones((3, int(space / 2) | 1), np.uint8)).mean(axis=0).max()


def left_edge_shows(staff, ink):
    space, thick = staff.average_unit_size, cv2.dilate(ink, np.ones((5, 1), np.uint8))
    contrast = []
    for x in range(int(staff.min_x + space), int(staff.min_x + 12 * space)):
        lines = [line_height(staff, line, x) for line in range(5)]
        contrast.append(np.mean([thick[y, x] for y in lines]) - np.mean([ink[(y + below) // 2, x] for y, below in pairwise(lines)]))
    return staff.min_x > PAPER_AT_THE_LEFT * space and np.mean(contrast) > LINES_THAT_SHOW


def bar_line_places(staff):
    ends, width = STAFF_ENDS * staff.average_unit_size, staff.max_x - staff.min_x
    places = [symbol.center[0] for symbol in staff.symbols if isinstance(symbol, BarLine)]
    return [(x - staff.min_x) / width for x in places if staff.min_x + ends < x < staff.max_x - ends]


def bar_lines_in_line(neighbours):
    in_line = compared = 0
    for upper, lower in neighbours:
        fewer, more = sorted((bar_line_places(upper), bar_line_places(lower)), key=len)
        space = upper.average_unit_size / (upper.max_x - upper.min_x)
        in_line += sum(any(abs(place - other) <= space for other in more) for place in fewer)
        compared += len(fewer)
    return in_line, compared


def in_line_as_in_a_system(neighbours):
    in_line, compared = bar_lines_in_line(neighbours)
    return compared > 0 and in_line >= IN_ONE_SYSTEM * compared


def clearly_not_in_line(neighbours):
    in_line, compared = bar_lines_in_line(neighbours)
    standard_error = (compared * IN_ONE_SYSTEM * (1 - IN_ONE_SYSTEM)) ** 0.5
    return in_line < IN_ONE_SYSTEM * compared - 2 * standard_error


def mostly_joined(neighbours, ink):
    return median(line_at_the_left(*pair, ink) for pair in neighbours) >= JOINING_LINE


def each_staff_stands_alone(staffs, ink):
    neighbours = list(pairwise(staffs))
    if all(clearly_not_in_line(pairs) for pairs in (neighbours[::2], neighbours[1::2]) if pairs):
        return True
    return (all(left_edge_shows(staff, ink) for staff in staffs)
            and all(line_at_the_left(*pair, ink) < EMPTY_EDGE and not in_line_as_in_a_system([pair]) for pair in neighbours))


def staffs_by_place(system, parts, staffs):
    def as_found(piece):
        middle = (piece.min_x + piece.max_x) / 2
        return min(staffs, key=lambda staff: abs(line_height(staff, 2, middle) - line_height(piece, 2, middle)))

    return [((part, number), as_found(piece)) for part, staff in zip(parts, system.staffs)
            for number, piece in enumerate(staff.is_grandstaff and staff.split() or [staff])]


def staffs_belong_together(systems, staffs, ink):
    parts = _assign_parts(systems)
    if parts is None:
        return False
    rows = [staffs_by_place(system, of_system, staffs) for system, of_system in zip(systems, parts)]
    maybe_one_system = [(upper[-1][1], lower[0][1]) for upper, lower in pairwise(rows)
                        if len(upper) + len(lower) <= max(map(len, rows))]
    if in_line_as_in_a_system(maybe_one_system):
        return False
    neighbours = defaultdict(list)
    for row in rows:
        for (place, upper), (next_place, lower) in pairwise(row):
            neighbours[place, next_place].append((upper, lower))
    return len(neighbours) > 0 and all(in_line_as_in_a_system(pairs) or mostly_joined(pairs, ink) for pairs in neighbours.values())


def systems_of_the_page(debug, systems):
    grey = cv2.cvtColor(debug.original_image, cv2.COLOR_BGR2GRAY)
    ink = cv2.threshold(grey, 0, 1, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    if each_staff_stands_alone(staffs_before_grouping, ink):
        return [MultiStaff([staff], []) for staff in staffs_before_grouping]
    repaired = repair_systems(debug, systems)
    if staffs_belong_together(repaired, staffs_before_grouping, ink):
        return repaired
    raise GroupingNotKnown("nothing shows for certain which staves belong together")


onnxruntime.InferenceSession = open_without_busy_waiting
onnxruntime.set_default_logger_severity(3)
homr.main.autocrop_with_offset = crop_and_keep_width
homr.main.detect_staff = staffs_of_the_music
homr.main.repair_systems = systems_of_the_page
homr.staff_relations.join_pieces_with_model = join_pieces_and_keep_staffs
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
