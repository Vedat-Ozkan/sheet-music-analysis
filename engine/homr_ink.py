# SPDX-License-Identifier: AGPL-3.0-only
import xml.etree.ElementTree as ET
from copy import deepcopy
from fractions import Fraction
from types import SimpleNamespace

import cv2
import numpy as np

SPACE = 10
STEPS = "CDEFGAB"
HEIGHT_OF_THE_CLEF_LINE = {"G": 32, "F": 24, "C": 28}
WIDEST_LOOK = 8
LEFT_OF_THE_HEAD, RIGHT_OF_THE_HEAD, ABOVE_AND_BELOW = 4.6, 2.2, 3.0
CROSS_FITS, CROSS_OVER_HEAD = 0.71, 0.05
CROSS_SIZES = ((0.9, 0.18), (1.0, 0.25), (1.1, 0.3))
ROOM_OF_A_TALLER_SIGN = 27
LOWEST_STEPS_THE_READER_WRITES = 17, 18
HEAD_FITS, HEAD_FITS_BETTER = 0.6, 0.1
OVER_THE_STAFF, UNDER_THE_STAFF = (-11, -0.6), (4.7, 13)
FIRST_DASH_BEFORE_THE_NOTE, FIRST_DASH_AFTER_THE_NOTE = 5, 2.5
FEWEST_DASHES, WIDEST_GAP, STEEPEST_ROW, PAST_THE_LAST_DASH = 4, 6, 0.3, 0.5
SIGNS = {-2: "flat-flat", -1: "flat", 0: "natural", 1: "sharp", 2: "double-sharp"}
STANDS_BEFORE_THE_SIGN = {"grace", "chord", "pitch", "duration", "tie", "voice", "type", "dot"}


def _cross(size, thickness):
    reach, side = size / 2, round((size + 0.7) * SPACE)
    across, up = np.meshgrid(*2 * [abs(np.linspace(-side, side, 16 * side)) / (2 * SPACE)])
    arms, ends = abs(across - up) < thickness / 2 ** 0.5, np.minimum(across, up) > reach - 0.34
    return cv2.resize(((arms | ends) & (np.maximum(across, up) < reach)).astype(np.float32), (side, side), interpolation=cv2.INTER_AREA)


CROSSES = [_cross(*size) for size in CROSS_SIZES]
HEAD = cv2.ellipse(np.zeros((17, 20), np.float32), (10, 8), (6, 4), -20, 0, 360, 1, -1)


def repair_from_the_print(score, image, lines, note_head):
    picture = cv2.imread(image, cv2.IMREAD_GRAYSCALE)
    if picture is None or not note_head:
        return
    page, notes, touched = _Page(picture, lines, note_head), _notes_of(score), set()
    for line in {id(note.octave_line): note.octave_line for note in notes if note.octave_line and note.octave_line.steps}.values():
        moved = _end_with_the_dashes(line, [note for note in notes if note.octave_line is line and note.x is not None], page)
        touched |= {(note.part, note.bar) for note in moved}
    for note in notes:
        if note.steps_down in LOWEST_STEPS_THE_READER_WRITES and page.shows_the_head_a_ledger_line_lower(note):
            touched |= {(moved.part, moved.bar) for moved in _put_a_ledger_line_lower(note, notes)}
    for bar in touched:
        _write_the_signs([note for note in notes if (note.part, note.bar) == bar])
    for note in notes:
        if note.sign is not None and note.sign.text == "natural" and note.alter == 0 and page.shows_a_cross_before(note):
            for same in _sounding_with(note, notes):
                _make_double_sharp(same)


class _Page:
    def __init__(self, picture, lines, note_head):
        self.edge = round(WIDEST_LOOK * note_head)
        self.ink = 255 - cv2.copyMakeBorder(picture, *4 * [self.edge], cv2.BORDER_REPLICATE)
        self.height, self.width = picture.shape
        self.lines, self.note_head, self.staves_measured = lines, note_head, {}

    def shows_a_cross_before(self, note):
        place = self._place(note)
        if place is None:
            return False
        around = _without_staff_lines(self._around(*place), note.steps_down % 2 == 0)
        found = []
        for cross in CROSSES:
            side = len(cross)
            room_above = (ROOM_OF_A_TALLER_SIGN - side) // 2
            alone = np.pad(cross, ((room_above, ROOM_OF_A_TALLER_SIGN - side - room_above), (0, 0)))
            _, fit, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(around[12:48, 8:-8], alone, cv2.TM_CCOEFF_NORMED))
            found.append((fit, 8 + x, 12 + room_above + y, cross))
        fit, left, top, cross = max(found, key=lambda one: one[0])
        side = len(cross)
        x, y = left + side // 2, top + side // 2
        as_a_cross = cv2.matchTemplate(around[top:top + side, left:left + side], cross, cv2.TM_CCOEFF_NORMED).max()
        as_a_head = cv2.matchTemplate(around[y - 10:y + 11, x - 12:x + 13], HEAD, cv2.TM_CCOEFF_NORMED).max()
        return fit >= CROSS_FITS and as_a_cross > as_a_head + CROSS_OVER_HEAD

    def shows_the_head_a_ledger_line_lower(self, note):
        place = self._place(note)
        if place is None:
            return False
        around = _without_staff_lines(self._around(*place), note.steps_down % 2 == 0)[:, 16:]
        as_read, lower = (cv2.matchTemplate(around[row - 11:row + 12], HEAD, cv2.TM_CCOEFF_NORMED).max() for row in (30, 40))
        return lower >= HEAD_FITS and lower >= as_read + HEAD_FITS_BETTER

    def end_of_the_dashes(self, first, over):
        if first.line >= len(self.lines) or first.staff_on_the_page >= len(self.lines[first.line]):
            return None
        unit, top = self.note_head, self.lines[first.line][first.staff_on_the_page] * self.height
        above, below = (top + edge * unit for edge in (OVER_THE_STAFF if over else UNDER_THE_STAFF))
        left = max(0, first.x - FIRST_DASH_BEFORE_THE_NOTE * unit)
        marks = self._small_flat_marks(left, max(0, above), min(self.height, below))
        rows = [_row_of_dashes(marks[place:], unit) for place, mark in enumerate(marks) if mark.left <= first.x + FIRST_DASH_AFTER_THE_NOTE * unit]
        longest = max(rows, key=len, default=[])
        return longest[-1].right if len(longest) >= FEWEST_DASHES and longest[-1].right >= first.x else None

    def _small_flat_marks(self, left, top, bottom):
        paper, printed = np.percentile(self.ink[::7, ::7], (50, 99.5))
        dark = self._part(left, self.width, top, bottom) > paper + (printed - paper) / 3
        _, _, boxes, centres = cv2.connectedComponentsWithStats(dark.astype(np.uint8), connectivity=8)
        unit = self.note_head
        return sorted((SimpleNamespace(left=left + x, right=left + x + width, y=y) for (x, _, width, height, area), (_, y) in zip(boxes[1:], centres[1:])
                       if height <= 0.42 * unit and 0.08 * unit <= width <= 3 * unit and area >= 3), key=lambda mark: mark.left)

    def _place(self, note):
        if note.x is None or note.top is None or note.line >= len(self.lines) or note.staff_on_the_page >= len(self.lines[note.line]):
            return None
        if not 0 <= note.x < self.width:
            return None
        column = note.line, note.staff_on_the_page, int(note.x // (4 * self.note_head))
        if column not in self.staves_measured:
            self.staves_measured[column] = self._staff_lines_near(note.x, self.lines[note.line][note.staff_on_the_page] * self.height)
        top, spacing = self.staves_measured[column]
        y = top + note.steps_down * spacing / 2
        return (note.x, y, spacing) if 0 <= y < self.height else None

    def _staff_lines_near(self, x, expected):
        unit = self.note_head
        across = self._part(x - 7 * unit, x + 7 * unit, expected - 2.5 * unit, expected + 7 * unit).mean(axis=1)
        thickness = max(1, round(unit / 6))
        across = np.convolve(across, np.ones(thickness) / thickness, "same")
        spacings, tops = unit * np.arange(0.85, 1.25, 0.03), np.arange(int(4.5 * unit))
        on_lines = across[np.rint(tops[:, None] + spacings[:, None, None] * np.arange(5)).astype(int)]
        between = across[np.rint(tops[:, None] + spacings[:, None, None] * (np.arange(4) + 0.5)).astype(int)]
        tops = tops + expected - 2.5 * unit
        fit = on_lines.mean(2) - between.mean(2) + 0.5 * on_lines.min(2) - 6 * abs(tops - expected) / unit
        spacing, top = np.unravel_index(fit.argmax(), fit.shape)
        return tops[top], spacings[spacing]

    def _around(self, x, y, spacing):
        part = self._part(x - LEFT_OF_THE_HEAD * spacing, x + RIGHT_OF_THE_HEAD * spacing, y - ABOVE_AND_BELOW * spacing, y + ABOVE_AND_BELOW * spacing)
        return cv2.resize(part, (int((LEFT_OF_THE_HEAD + RIGHT_OF_THE_HEAD) * SPACE), int(2 * ABOVE_AND_BELOW * SPACE)), interpolation=cv2.INTER_AREA).astype(np.float32)

    def _part(self, left, right, top, bottom):
        left, right, top, bottom = (self.edge + round(place) for place in (left, right, top, bottom))
        return self.ink[top:bottom, left:right]


def _row_of_dashes(marks, unit):
    row = marks[:1]
    while following := [mark for mark in marks if _follows(mark, row, unit)]:
        row.append(min(following, key=lambda mark: mark.left - row[-1].right + 3 * _off_the_row(mark, row)))
    return row


def _follows(mark, row, unit):
    gap = mark.left - row[-1].right
    return 0 < gap <= WIDEST_GAP * unit and _off_the_row(mark, row) <= 0.13 * unit + 0.15 * min(gap + mark.right - mark.left, unit)


def _off_the_row(mark, row):
    last, earlier = row[-1], row[-8:][0]
    slope = np.clip((last.y - earlier.y) / (last.left - earlier.left), -STEEPEST_ROW, STEEPEST_ROW) if len(row) >= 5 else 0
    return min(abs(mark.y - last.y - slope * (mark.left - last.left)), abs(mark.y - last.y))


def _end_with_the_dashes(line, notes, page):
    first = min(notes, key=lambda note: (note.onset, note.x), default=None)
    end = first and page.end_of_the_dashes(first, over=line.steps > 0)
    if end is None:
        return []
    last_under_it = max((note.onset for note in notes if note.x <= end + PAST_THE_LAST_DASH * page.note_head), default=None)
    beyond = [note for note in line.notes if last_under_it is not None and note.onset > last_under_it]
    if not beyond:
        return []
    if line.end:
        line.end.bar.remove(line.end.sign)
    stop = deepcopy(line.sign)
    stop.find("direction-type/octave-shift").set("type", "stop")
    bar = beyond[0].bar_element
    place = list(bar).index(beyond[0].element)
    while bar[place].find("chord") is not None:
        place -= 1
    bar.insert(place, stop)
    for note in beyond:
        _move(note, -line.steps)
    return beyond


def _without_staff_lines(around, on_a_line):
    cleaned = around.copy()
    for line in range(-5, 6):
        row = len(around) / 2 + (line if on_a_line else line + 0.5) * SPACE - 0.5
        first, last = round(row - 2), round(row + 2)
        if first >= 1 and last + 1 < len(around):
            cleaned[first:last + 1] = np.minimum(around[first:last + 1], np.maximum(around[first - 1], around[last + 1]))
    return cleaned


def _notes_of(score):
    notes, staves_before = [], 0
    for part_number, part in enumerate(score.iter("part")):
        divisions, line, bar_start, clefs, shifts, signature = 1, 0, Fraction(0), {}, {}, {}
        for number, bar in enumerate(part.findall("measure")):
            line += number > 0 and bar.find("print[@new-system='yes']") is not None
            time = onset = longest = Fraction(0)
            events = []
            for element in bar:
                length = Fraction(int(element.findtext("duration") or 0), divisions)
                if element.tag == "attributes":
                    divisions = int(element.findtext("divisions") or divisions)
                    events += [(time, 0, clefs, clef.get("number", "1"), _height_of_the_top_line(clef)) for clef in element.findall("clef")]
                    events += [(time, 0, signature, step, alter) for key in element.findall("key") for step, alter in _signed_steps(key).items()]
                elif element.tag == "direction":
                    events += [(time, 0, shifts, element.findtext("staff", "1"),
                                SimpleNamespace(steps={"down": 7, "up": -7}.get(shift.get("type"), 0), sign=element, bar=bar, notes=[], end=None))
                               for shift in element.iter("octave-shift")]
                elif element.tag in ("backup", "forward"):
                    time += length if element.tag == "forward" else -length
                elif element.tag == "note":
                    if element.find("chord") is None:
                        onset, time = time, time + length
                    if element.find("pitch") is not None:
                        note = _note(element)
                        vars(note).update(part=part_number, bar=number, bar_element=bar, line=line, onset=bar_start + onset,
                                          restated=onset == 0 and bar.find("print[@new-system='yes']") is not None,
                                          end=bar_start + onset + length, staff_on_the_page=staves_before + int(note.staff) - 1)
                        events.append((onset, 1, None, note.staff, note))
                longest = max(longest, time)
            for _, _, kept, staff, value in sorted(events, key=lambda event: event[:2]):
                if kept is not None:
                    if kept is shifts and staff in shifts and not value.steps:
                        shifts[staff].end = value
                    kept[staff] = value
                    continue
                value.top, value.signature = clefs.get(staff), dict(signature)
                value.octave_line = shifts.get(staff)
                if value.octave_line:
                    value.octave_line.notes.append(value)
                value.steps_down = value.top and value.top + (value.octave_line.steps if value.octave_line else 0) - value.height
                notes.append(value)
            bar_start += longest
        staves_before += int(part.findtext("measure/attributes/staves", "1"))
    return notes


def _signed_steps(key):
    fifths = int(key.findtext("fifths"))
    return {step: (fifths > place) - (fifths < place - 6) for place, step in enumerate("FCGDAEB")}


def _height_of_the_top_line(clef):
    sign = clef.findtext("sign")
    if sign in HEIGHT_OF_THE_CLEF_LINE:
        return HEIGHT_OF_THE_CLEF_LINE[sign] + 2 * (5 - int(clef.findtext("line"))) + 7 * int(clef.findtext("clef-octave-change", "0"))


def _note(element):
    place = next((comment.text.split(":")[1].split(",") for comment in element.iter(ET.Comment) if "imgpos:" in comment.text), None)
    return SimpleNamespace(element=element, staff=element.findtext("staff", "1"), sign=element.find("accidental"),
                           height=int(element.findtext("pitch/octave")) * 7 + STEPS.index(element.findtext("pitch/step")),
                           alter=int(element.findtext("pitch/alter", "0")), x=place and int(place[0]))


def _put_a_ledger_line_lower(note, notes):
    held = sorted(_tied_together(note, notes), key=lambda one: one.onset)
    first, in_the_signature = held[0], lambda one: one.signature.get(STEPS[one.height % 7], 0)
    has_its_own_sign = first.sign is not None and first.alter != in_the_signature(first)
    for one in held:
        _move(one, -2)
        one.steps_down += 2
    earlier = [other for other in _at_the_height_of(first, notes) if other.bar == first.bar and other.onset < first.onset]
    in_force = max(earlier, key=lambda other: other.onset).alter if earlier else in_the_signature(first)
    for one in held:
        _alter(one, first.alter if has_its_own_sign else in_force if first.sign is None else in_the_signature(first))
    return held


def _write_the_signs(bar):
    in_force, printed = {}, set()
    for note in sorted(bar, key=lambda one: (one.onset, one.element.find("grace") is None)):
        if _tied(note, "stop") and not note.restated:
            continue
        place = note.staff, note.height
        needed = note.alter != in_force.get(place, note.signature.get(STEPS[note.height % 7], 0))
        in_force[place] = note.alter
        if note.sign is not None:
            note.element.remove(note.sign)
            note.sign = None
        if needed and (note.onset, place, note.alter) not in printed:
            before = [child for child in note.element if child.tag in STANDS_BEFORE_THE_SIGN]
            note.sign = ET.Element("accidental")
            note.sign.text = SIGNS[note.alter]
            note.element.insert(list(note.element).index(before[-1]) + 1, note.sign)
            if note.element.find("grace") is None:
                printed.add((note.onset, place, note.alter))


def _move(note, steps):
    note.height += steps
    octave, step = divmod(note.height, 7)
    note.element.find("pitch/step").text, note.element.find("pitch/octave").text = STEPS[step], str(octave)


def _tied_together(note, notes):
    same, reached = _at_the_height_of(note, notes), [note]
    for one in reached:
        reached += [other for other in same if other not in reached and (_tied_over(one, other) or _tied_over(other, one))]
    return reached


def _at_the_height_of(note, notes):
    return [other for other in notes if (other.part, other.staff, other.height) == (note.part, note.staff, note.height)]


def _sounding_with(note, notes):
    same = _at_the_height_of(note, notes)
    reached = [note] + [other for other in same if other.sign is None and other.onset == note.onset]
    for earlier in reached:
        reached += [held for held in same if _tied_over(earlier, held) and held not in reached]
    return [other for other in reached if other.alter == 0]


def _tied_over(earlier, later):
    return later.onset == earlier.end and _tied(earlier, "start") and _tied(later, "stop")


def _tied(note, kind):
    return note.element.find(f"tie[@type='{kind}']") is not None


def _alter(note, alter):
    pitch = note.element.find("pitch")
    for written in pitch.findall("alter"):
        pitch.remove(written)
    if alter:
        pitch.insert(1, ET.Element("alter"))
        pitch[1].text = str(alter)
    note.alter = alter


def _make_double_sharp(note):
    _alter(note, 2)
    if note.sign is not None:
        note.sign.text = "double-sharp"
