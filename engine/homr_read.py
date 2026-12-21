# SPDX-License-Identifier: AGPL-3.0-only
import contextlib
import io
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from collections import defaultdict, namedtuple
from itertools import pairwise, zip_longest
from pathlib import Path
from statistics import median
from types import SimpleNamespace

import cv2
import homr.main
import homr.staff_detection
import homr.staff_parsing
import homr.staff_relations
import homr.transformer.decoder_inference
import homr.transformer.vocabulary
import numpy as np
import onnxruntime
from homr.main import NoStaffDetectedError, ProcessingConfig, process_image
from homr.model import BarLine, MultiStaff
from homr.music_xml.builder import PartBuilder
from homr.music_xml_generator import XmlGeneratorArguments, last_time_signatures
from homr.resize import calc_target_image_size
from homr.staff_parsing import _assign_parts
from homr.transformer.vocabulary import EncodedSymbol, _flatten_chords, _group_into_chords

sys.path += [os.path.dirname(__file__), os.path.dirname(os.path.dirname(__file__))]
from homr_lengths import SIGN, has, in_the_metre, is_unmeasured, printed_metre, trust_the_upbeats_all_parts_share, with_tuplets_doubted
from number_places import number_in_picture
from engine.score import CARRIED_TIME, GUESSED_TIME

LEVEL_ENOUGH = 1
LEFT_OF_THE_MUSIC = 3
SHORT_STAFF = 0.75
STAFF_ENDS = 4
IN_PLACE = 0.5
JOINING_LINE = 0.8
DARKER_THAN_AROUND = 0.85
SURROUNDINGS = 51
TINY_SPACING, USUAL_SPACING = 9, 14
WIDE_ENOUGH, KEPT_MARGIN = 0.8, 0.02
AT_THE_LEFT = (-4, 2)
AT_A_BAR_LINE = (-0.5, 0.5)
BAR_LINE_IN_PLACE, BAR_LINE_OUT_OF_PLACE = 1, 2
JOINED, NOT_JOINED = 4, 4
ENOUGH = 2
FEWEST_GAPS, EVEN_GAPS = 3, 0.09
TOGETHER, APART = 1, -1
BRANCHES = ("length", "pitch", "accidental")
CERTAINTY = "cost of the lengths, least certain length, pitch, accidental"

threads, images = int(sys.argv[1]), sys.argv[2:]
open_model = onnxruntime.InferenceSession
crop = homr.main.autocrop_with_offset
detect_staff = homr.main.detect_staff
detect_single_staffs = homr.main.detect_single_staffs
repair_systems = homr.main.repair_systems
left_page = homr.staff_detection._left_page
join_pieces = homr.staff_relations.join_pieces_with_model
parse_staffs = homr.main.parse_staffs
add_notes, on_time, build = PartBuilder.on_notes, PartBuilder.on_time, PartBuilder.build
cropped_widths, out_of_level = [], []
cropped_at, lines_read = [], []
last_crop, sides_kept = [], [None]
staffs_before_grouping = []
carried_over, symbols_in, times_in, carried_times = {}, defaultdict(list), {}, set()
time_signs = SimpleNamespace(page=False, printed=False, none=False, unmeasured=False)
printed_numbers, numbers_not_read = [], []
apart_by_spacing = []
Boundary = namedtuple("Boundary", "in_place out_of_place joined_at_the_left joined")


class TwoPagesSideBySide(Exception):
    pass


class GroupingNotKnown(Exception):
    pass


class LastOutputs(onnxruntime.IOBinding):
    def get_outputs(self):
        LastOutputs.kept = super().get_outputs()
        return LastOutputs.kept


def symbol_with_its_chances(**read):
    symbol = EncodedSymbol(**read)
    symbol.chances = [output.numpy()[0, -1] for output in LastOutputs.kept[:len(BRANCHES)]]
    return symbol


def open_without_busy_waiting(*args, **kwargs):
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = threads
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    model = open_model(*args, **kwargs | {"sess_options": options})
    model.io_binding = lambda: LastOutputs(model)
    return model


def as_read(symbols):
    return symbols


def clefs_in(chords):
    return {symbol.rhythm for chord in chords for symbol in chord if symbol.rhythm.startswith("clef")}


def parts_in_their_metre(*args, **kwargs):
    parts = [_group_into_chords(symbols) for symbols in parse_staffs(*args, **kwargs)]
    if any(apart_by_spacing) and any(len(clefs_in(chords)) > 1 for chords in parts):
        raise GroupingNotKnown("evenly spaced staves with different clefs")
    time_signs.page = any(has(chords, SIGN) for chords in parts)
    time_signs.unmeasured = not (time_signs.page or time_signs.printed) and (time_signs.none or is_unmeasured(parts))
    time_signs.printed |= time_signs.page
    if time_signs.unmeasured:
        time_signs.none = True
        carried_over.clear()
        return [_flatten_chords(with_tuplets_doubted(chords)) for chords in parts]
    for number, chords in enumerate(parts):
        parts[number], carried_over[number] = in_the_metre(chords, carried_over.get(number))
    trust_the_upbeats_all_parts_share(parts)
    return [_flatten_chords(chords) for chords in parts]


def a_time_is_known():
    return any(carried.sign and printed_metre(carried.sign) for carried in carried_over.values())


def add_notes_and_remember_them(builder, group, index):
    add_notes(builder, group, index)
    symbols_in[builder.part.id, str(builder.measure.number)] += [symbol for symbol in group.symbols if hasattr(symbol, "chances")]


def time_and_whether_guessed(builder, group, index):
    on_time(builder, group, index)
    times_in[builder.part.id, str(builder.measure.number)] = any(getattr(symbol, "guessed", False) for symbol in group.symbols)


def built_and_a_time_without_a_sign_guessed(builder):
    measures = build(builder)
    opening = builder.part.id, str(measures[0].number)
    if opening not in times_in and builder.inherited_time is not None:
        carried_times.add(opening)
    times_in.setdefault(opening, builder.inherited_time is None)
    return measures


def mark_guessed_and_carried_times(score, page):
    for part in score.iter("part"):
        for measure in part.iter("measure"):
            place = part.get("id"), measure.get("number")
            mark = GUESSED_TIME if times_in.get(place) else CARRIED_TIME if place in carried_times else None
            if mark:
                for sign in measure.iter("time"):
                    sign.set("id", f"{mark}-{page}-{part.get('id')}-{measure.get('number')}")


def without_times(score):
    for attributes in score.iter("attributes"):
        for sign in attributes.findall("time"):
            attributes.remove(sign)


def certainty(symbols):
    cost = max((symbol.cost_of_the_bar for symbol in symbols if hasattr(symbol, "cost_of_the_bar")), default=0)
    least = [min((1 / np.exp(branch - branch.max()).sum() for branch in branches), default=1)
             for branches in zip(*(symbol.chances for symbol in symbols))] or [1] * len(BRANCHES)
    return " ".join(f"{number:.4f}" for number in (cost, *least))


def write_certainty(score):
    for part in score.iter("part"):
        for measure in part.iter("measure"):
            measure.append(ET.Comment(f" {CERTAINTY}: {certainty(symbols_in[part.get('id'), measure.get('number')])} "))


def turned(image, degrees):
    height, width = image.shape[:2]
    turn = cv2.getRotationMatrix2D((width / 2, height / 2), degrees, 1)
    cosine, sine = abs(turn[0, 0]), abs(turn[0, 1])
    size = round(height * sine + width * cosine), round(height * cosine + width * sine)
    turn[:, 2] += (size[0] - width) / 2, (size[1] - height) / 2
    return cv2.warpAffine(image, turn, size, flags=cv2.INTER_CUBIC, borderValue=(255, 255, 255))


def sides_around_tiny_music(staffs, shown_width):
    spacing = median(staff.average_unit_size for staff in staffs)
    if spacing >= TINY_SPACING:
        return None
    [image], width = last_crop, last_crop[0].shape[1]
    grey = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    ink = np.flatnonzero((grey < DARKER_THAN_AROUND * cv2.blur(grey, (SURROUNDINGS, SURROUNDINGS))).any(axis=0))
    scale, margin = width / shown_width, KEPT_MARGIN * width
    first = min([*ink[:1], *(staff.min_x * scale for staff in staffs)]) - margin
    last = max([*ink[-1:], *(staff.max_x * scale for staff in staffs)]) + margin
    spare = max(0, width * spacing / USUAL_SPACING - (last - first)) / 2
    first, last = max(0, int(first - spare)), min(width, int(last + spare))
    return (first, last) if last - first < WIDE_ENOUGH * width else None


def crop_level_and_keep_width(image):
    cropped, offset = crop(image)
    last_crop[:] = [cropped]
    if sides_kept[-1]:
        cropped = cropped[:, slice(*sides_kept[-1])]
    height = cropped.shape[0]
    if abs(out_of_level[-1]) >= LEVEL_ENOUGH:
        cropped = turned(cropped, out_of_level[-1])
    cropped_widths.append(cropped.shape[1])
    cropped_at[:] = offset[1] - (cropped.shape[0] - height) / 2, cropped.shape[0], image.shape[0]
    return cropped, offset


def slope_of(staff):
    return np.polyfit([point.x for point in staff.grid], [point.y[2] for point in staff.grid], 1)[0]


def degrees_out_of_level(staffs):
    degrees = np.degrees(np.arctan([slope_of(staff) for staff in staffs]))
    all_agree = np.ptp(degrees) < 2 * LEVEL_ENOUGH
    return median(degrees) if all_agree else 0


def staffs_of_a_level_page(*args):
    out_of_level.append(0)
    sides_kept.append(None)
    found = detect_single_staffs(*args)
    out_of_level.append(degrees_out_of_level(found.staffs))
    sides_kept.append(sides_around_tiny_music(found.staffs, found.debug.original_image.shape[1]))
    return found if abs(out_of_level[-1]) < LEVEL_ENOUGH and not sides_kept[-1] else detect_single_staffs(*args)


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


def lean_of_upright_lines(staffs):
    square_to_the_staffs = [(x, -slope_of(staff), staff.average_unit_size) for staff in staffs for x in (staff.min_x, staff.max_x)]
    bar_lines = [(symbol.center[0], -np.tan(np.radians(symbol.box.angle)), symbol.box.size[1])
                 for staff in staffs for symbol in staff.symbols if isinstance(symbol, BarLine)]
    x, lean, length = zip(*square_to_the_staffs, *bar_lines)
    return np.poly1d(np.polyfit(x, lean, 1, w=length))


def line_joins(upper, lower, x, y, reach, lean, ink):
    rows = np.arange(line_height(upper, -1, x), line_height(lower, 0, x))
    space = upper.average_unit_size
    if len(rows) < space:
        return False
    columns = np.arange(int(x + reach[0] * space), int(x + reach[1] * space) + 1) + np.rint((rows - y) * lean(x)).astype(int)[:, None]
    gap = np.where((columns >= 0) & (columns < ink.shape[1]), ink[rows[:, None], columns.clip(0, ink.shape[1] - 1)], 0).astype(np.uint8)
    return cv2.dilate(gap, np.ones((3, int(space / 2) | 1), np.uint8)).mean(axis=0).max() >= JOINING_LINE


def inner_bar_lines(staff):
    ends = STAFF_ENDS * staff.average_unit_size
    return [symbol.center for symbol in staff.symbols
            if isinstance(symbol, BarLine) and staff.min_x + ends < symbol.center[0] < staff.max_x - ends]


def boundary_between(upper, lower, lean, ink):
    bar_lines = [inner_bar_lines(upper), inner_bar_lines(lower)]
    carried_down = [x + (line_height(lower, 2, x) - y) * lean(x) for x, y in bar_lines[0]]
    fewer, more = sorted((carried_down, [x for x, _ in bar_lines[1]]), key=len)
    in_place = sum(any(abs(place - other) <= IN_PLACE * upper.average_unit_size for other in more) for place in fewer)
    joined_at_the_left = any(line_joins(upper, lower, staff.min_x, line_height(staff, 2, staff.min_x), AT_THE_LEFT, lean, ink)
                             for staff in (upper, lower))
    joined = joined_at_the_left or any(line_joins(upper, lower, *center, AT_A_BAR_LINE, lean, ink) for center in sum(bar_lines, []))
    return Boundary(in_place, len(fewer) - in_place, joined_at_the_left, joined)


def are_evenly_spaced(staffs):
    gaps = [(line_height(lower, 2, x) - line_height(upper, 2, x)) / upper.average_unit_size
               for upper, lower in pairwise(staffs) for x in [(upper.min_x + upper.max_x) / 2]]
    return len(gaps) >= FEWEST_GAPS and max(gaps) - min(gaps) <= EVEN_GAPS * median(gaps)


def evidence_for_together(pool, lines_would_show):
    bar_lines = sum(BAR_LINE_IN_PLACE * boundary.in_place - BAR_LINE_OUT_OF_PLACE * boundary.out_of_place for boundary in pool)
    if 2 * sum(boundary.joined for boundary in pool) > len(pool):
        return bar_lines + JOINED
    return bar_lines - NOT_JOINED * lines_would_show


def all_are(answer, pools, lines_would_show):
    return all(answer * evidence_for_together(pool, lines_would_show) >= ENOUGH
               and all(answer * evidence_for_together([boundary], lines_would_show) > -ENOUGH for boundary in pool) for pool in pools)


def staffs_by_place(system, parts, staffs):
    def as_found(piece):
        middle = (piece.min_x + piece.max_x) / 2
        return min(staffs, key=lambda staff: abs(line_height(staff, 2, middle) - line_height(piece, 2, middle)))

    return [((part, number), as_found(piece)) for part, staff in zip(parts, system.staffs)
            for number, piece in enumerate(staff.is_grandstaff and staff.split() or [staff])]


def boundaries_by_place(systems, staffs, page):
    parts = _assign_parts(systems)
    if parts is None:
        return None
    rows = [staffs_by_place(system, of_system, staffs) for system, of_system in zip(systems, parts)]
    if [id(staff) for row in rows for _, staff in row] != [id(staff) for staff in staffs]:
        return None
    inside, between, boundaries = defaultdict(list), defaultdict(list), iter(page)
    for row, following in zip_longest(rows, rows[1:]):
        for (place, _), (next_place, _) in pairwise(row):
            inside[place, next_place].append(next(boundaries))
        if following:
            between[row[-1][0], following[0][0], len(row), len(following)].append(next(boundaries))
    return inside.values(), between.values()


def number_printed_beside(system, following, image):
    top, bottom = system.staffs[0], system.staffs[-1]
    left = min(staff.min_x for staff in system.staffs)
    next_top = line_height(following.staffs[0], 0, left) if following else image.shape[0]
    return number_in_picture(image, left, line_height(top, 0, left), line_height(bottom, -1, left), top.average_unit_size, next_top)


def place_on_the_page(staff, shown_height):
    start, height, page_height = cropped_at
    return round((start + line_height(staff, 0, (staff.min_x + staff.max_x) / 2) / shown_height * height) / page_height, 4)


def systems_and_their_numbers(debug, systems):
    found = systems_of_the_page(debug, systems)
    lines_read[:] = [[place_on_the_page(staff, debug.original_image.shape[0]) for found_staff in system.staffs
                      for staff in (found_staff.split() if found_staff.is_grandstaff else [found_staff])] for system in found]
    try:
        printed_numbers[:] = [number_printed_beside(system, following, debug.original_image) for system, following in zip_longest(found, found[1:])]
    except Exception as error:
        numbers_not_read.append(f"{type(error).__name__}: {error}"[-300:])
    return found


def systems_of_the_page(debug, systems):
    staffs = staffs_before_grouping
    grey = cv2.cvtColor(debug.original_image, cv2.COLOR_BGR2GRAY)
    ink = grey < DARKER_THAN_AROUND * cv2.blur(grey, (SURROUNDINGS, SURROUNDINGS))
    lean = lean_of_upright_lines(staffs)
    page = [boundary_between(upper, lower, lean, ink) for upper, lower in pairwise(staffs)]
    any_joined = any(boundary.joined for boundary in page)
    lines_would_show = any(boundary.joined_at_the_left for boundary in page)
    pools = [pool for pool in (page[::2], page[1::2]) if pool]
    apart = all_are(APART, pools, lines_would_show)
    agreeing_bar_lines = sum(boundary.in_place - boundary.out_of_place for boundary in page) > 0
    apart_by_spacing[:] = [not apart and not any_joined and not agreeing_bar_lines and are_evenly_spaced(staffs)
                           and all_are(APART, pools, True)]
    if apart or any(apart_by_spacing):
        return [MultiStaff([staff], []) for staff in staffs]
    repaired = repair_systems(debug, systems)
    by_place = any_joined and boundaries_by_place(repaired, staffs, page)
    if by_place and all_are(TOGETHER, by_place[0], lines_would_show) and all_are(APART, by_place[1], lines_would_show):
        return repaired
    raise GroupingNotKnown("nothing shows for certain which staves belong together")


onnxruntime.InferenceSession = open_without_busy_waiting
onnxruntime.set_default_logger_severity(3)
homr.main.autocrop_with_offset = crop_level_and_keep_width
homr.main.detect_staff = staffs_of_the_music
homr.main.detect_single_staffs = staffs_of_a_level_page
homr.main.repair_systems = systems_and_their_numbers
homr.staff_relations.join_pieces_with_model = join_pieces_and_keep_staffs
homr.staff_detection._left_page = both_pages_or_none
homr.transformer.decoder_inference.EncodedSymbol = symbol_with_its_chances
homr.transformer.vocabulary._fix_over_eager_tuplets = as_read
homr.staff_parsing.restore_unmarked_triplets = as_read
homr.main.parse_staffs = parts_in_their_metre
PartBuilder.on_notes = add_notes_and_remember_them
PartBuilder.on_time = time_and_whether_guessed
PartBuilder.build = built_and_a_time_without_a_sign_guessed
config = ProcessingConfig(enable_debug=False, enable_cache=False, write_staff_positions=False, read_staff_positions=False,
                          selected_staff=-1, transformer_use_gpu=False, segnet_use_gpu=False, coreml_encoder=False,
                          title_detection=False)
meters = None
pages_without_a_sign = []
waiting = list(images)
for place, image in enumerate(waiting, start=1):
    started = time.monotonic()
    printed = io.StringIO()
    symbols_in.clear()
    times_in.clear()
    printed_numbers.clear()
    numbers_not_read.clear()
    time_signs.unmeasured = False
    carried_times.clear()
    try:
        with contextlib.redirect_stderr(printed):
            read = process_image(image, config, XmlGeneratorArguments(), meters)
        score = ET.parse(read, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
        write_certainty(score)
        if not (time_signs.page or a_time_is_known()):
            without_times(score)
        if time_signs.unmeasured:
            waiting[place:place] = pages_without_a_sign
            pages_without_a_sign.clear()
        mark_guessed_and_carried_times(score, Path(image).stem)
        score.write(read, encoding="utf-8", xml_declaration=True)
        meters = last_time_signatures(score.getroot())
        record = {"outcome": "done", "printed_numbers": list(printed_numbers), "lines": list(lines_read),
                  **({"numbers_not_read": numbers_not_read[0]} if numbers_not_read else {}), **({"metre": "none"} if not a_time_is_known() else {"metre": "guessed"} if any(times_in.values()) else {})}
        if not (time_signs.printed or time_signs.unmeasured):
            pages_without_a_sign.append(image)
    except NoStaffDetectedError:
        record = {"outcome": "no music"}
    except Exception as error:
        refused = isinstance(error, (TwoPagesSideBySide, GroupingNotKnown))
        record = {"outcome": "failed" if refused else "crashed", "problem": f"{type(error).__name__}: {error}"[-300:]}
    note_heads = re.findall(r"Average note head height: ([\d.]+)", printed.getvalue())
    if note_heads:
        width = cropped_widths[-1]
        record["note_head"] = round(float(note_heads[-1]) * width / calc_target_image_size(width, 1)[0], 1)
    print(json.dumps({"image": image, **record, "seconds": round(time.monotonic() - started, 1)}), flush=True)
