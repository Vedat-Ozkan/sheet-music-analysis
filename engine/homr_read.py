import contextlib
import io
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from itertools import pairwise
from statistics import median

import cv2
import homr.main
import homr.staff_detection
import numpy as np
import onnxruntime
from homr.main import NoStaffDetectedError, ProcessingConfig, process_image
from homr.model import MultiStaff
from homr.music_xml_generator import XmlGeneratorArguments, last_time_signatures
from homr.resize import calc_target_image_size

LEFT_OF_THE_MUSIC = 3
SHORT_STAFF = 0.75
JOINING_LINE = 0.8

threads, images = int(sys.argv[1]), sys.argv[2:]
open_model = onnxruntime.InferenceSession
crop = homr.main.autocrop_with_offset
detect_staff = homr.main.detect_staff
repair_systems = homr.main.repair_systems
left_page = homr.staff_detection._left_page
cropped_widths = []


class TwoPagesSideBySide(Exception):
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
        return True
    return cv2.dilate(gap, np.ones((3, int(space / 2) | 1), np.uint8)).mean(axis=0).max() >= JOINING_LINE


def staves_nothing_joins_stay_apart(debug, systems):
    grey = cv2.cvtColor(debug.original_image, cv2.COLOR_BGR2GRAY)
    ink = cv2.threshold(grey, 0, 1, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    staffs = single_staffs(systems)
    if any(joined_at_the_left(upper, lower, ink) for upper, lower in pairwise(staffs)):
        return repair_systems(debug, systems)
    return [MultiStaff([staff], []) for staff in staffs]


onnxruntime.InferenceSession = open_without_busy_waiting
onnxruntime.set_default_logger_severity(3)
homr.main.autocrop_with_offset = crop_and_keep_width
homr.main.detect_staff = staffs_of_the_music
homr.main.repair_systems = staves_nothing_joins_stay_apart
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
    if TwoPagesSideBySide.__name__ in record.get("problem", ""):
        break
