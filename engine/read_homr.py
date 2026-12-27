from __future__ import annotations

import io
import json
import logging
import math
import os
import re
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from contextlib import suppress
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from statistics import median

from engine import read_pdf as ours
from engine.broken_marks import advance, number as value
from engine.read_pdf import PdfReading
from engine.render import HOMR_READING, score_index
from engine.ties import joined_by_time, keep_slurs, slur_ends

log = logging.getLogger(__name__)

HOMR = "/opt/homr/bin/python"
SECONDS_WITHOUT_A_PAGE = 200
SECONDS_BETWEEN_LOOKS = 0.2
PROCESSES_FOR_A_SCAN = 2
FREED_MEMORY_GOES_BACK = {"MALLOC_ARENA_MAX": "2", "MALLOC_MMAP_THRESHOLD_": "8000000", "MALLOC_TRIM_THRESHOLD_": "32000000"}
PAGE_WIDTH = 2480
SHARP_SCAN_SPACING = 4.5
SMALLEST_USEFUL_SPACING = 3.5
WIDEST_PICKUP = 0.7
TOO_TALL = 3
LONGEST_SLUR = 8
READER = f"homr-1.0-c9e60c0-a17-else-{ours.READER}"
RENDER_PAGES = Path(__file__).with_name("homr_pages.py")
READ_IMAGES = Path(__file__).with_name("homr_read.py")
CERTAINTY = re.compile("cost of the lengths, least certain length, pitch, accidental: (.+)")
RIGHT_BARS = json.loads(Path(__file__).with_name("homr_right_bars.json").read_text())
TIMED = {"note", "backup", "forward"}
SURE_ACCIDENTAL = 0.9


class HomrFailed(Exception):
    pass


class HomrCrashed(HomrFailed):
    pass


def read_pdf(data: bytes, homr: str = HOMR, audiveris: str = ours.AUDIVERIS) -> PdfReading:
    started = time.monotonic()
    passes: list[dict] = []
    try:
        return _read_scan(data, homr, passes, audiveris)
    except ours.ScanTooSmall:
        raise
    except Exception as error:
        log.warning("homr did not read this scan, so our reader does", exc_info=True)
        refused = type(error) is HomrFailed and not any(record["outcome"] == "timeout" for record in passes)
        passes.append({"reader": "homr", "outcome": "given up", "problem": f"{type(error).__name__}: {error}"[-300:]})
    try:
        reading = ours.read_pdf(data, audiveris, seconds=ours.TIMEOUT - (time.monotonic() - started))
    except ours.ReadError as error:
        error.passes = [*passes, *error.passes]
        error.lasting = error.lasting and refused
        raise
    reading.passes = [*passes, *reading.passes]
    return reading


def _read_scan(data: bytes, homr: str, passes: list[dict], audiveris: str = ours.AUDIVERIS) -> PdfReading:
    with tempfile.TemporaryDirectory(prefix="read_homr_") as work:
        return _read_scan_in(work, data, homr, passes, audiveris)


def _read_scan_in(work: str, data: bytes, homr: str, passes: list[dict], audiveris: str) -> PdfReading:
    started = time.monotonic()
    pdf = ours.open_pdf(data)
    source = Path(work) / "score.pdf"
    source.write_bytes(data)
    env = {"PATH": os.defpath, "HOME": work, **FREED_MEMORY_GOES_BACK}
    drawn = subprocess.run([homr, "-I", str(RENDER_PAGES), str(source), work, str(PAGE_WIDTH), str(ours.MOST_DRAWN_PIXELS), str(TOO_TALL)],
                           env=env, capture_output=True, timeout=SECONDS_WITHOUT_A_PAGE)
    if drawn.returncode == TOO_TALL:
        raise HomrFailed(drawn.stderr.decode(errors="replace").strip())
    drawn.check_returncode()
    images = {number: Path(work) / f"page-{number}.png" for number in range(1, len(pdf.pages) + 1)}
    records = _read_images(homr, images, env, started + ours.TIMEOUT)
    passes += records
    read = {record["page"]: ET.fromstring(images[record["page"]].with_suffix(".musicxml").read_bytes(), parser=_with_comments())
            for record in records if record["outcome"] == "done"}
    for record in records:
        if record["page"] in read and read[record["page"]].find("part/measure") is None:
            del read[record["page"]]
            record["outcome"] = "no bars"
    if not read:
        crashed = any(record["outcome"] == "crashed" for record in records)
        raise (HomrCrashed if crashed else HomrFailed)("; ".join(f"page {record['page']}: {_why_not_read(record)}" for record in records))
    heads = {record["page"]: record["note_head"] for record in records if record["outcome"] == "done" and "note_head" in record}
    spacing = ours.scan_staff_spacing(data, heads, lambda width: PAGE_WIDTH / width)
    if spacing is not None and spacing < SMALLEST_USEFUL_SPACING:
        raise ours.ScanTooSmall(ours.SCAN_TOO_SMALL.format(ours._pixels(max(1, round(spacing))), ours.SHARP_SCAN_INTERLINE), passes, lasting=True)
    staves_homr_found = {_staves_in_all(page) for page in read.values()}
    for number in [record["page"] for record in records if record["outcome"] not in ("done", "no music")]:
        page = _read_by_ours(data, number, audiveris, started + ours.TIMEOUT, passes)
        if page is not None and _staves_in_all(page) in staves_homr_found:
            read[number] = page
    _mark_lines_left_out(read, {record["page"]: record["lines"] for record in records if record["outcome"] == "done" and "lines" in record}, images)
    numbers = {record["page"]: record.get("printed_numbers", []) for record in records}
    musicxml = joined_pages([page for _, page in sorted(read.items())], [numbers[number] for number in sorted(read)])
    if ours.guessed_times(ET.fromstring(musicxml)):
        musicxml = ours.with_fact(musicxml, ours.GUESSED_METRE)
    return PdfReading(musicxml, len(images), True, sorted(images.keys() - read.keys()), passes,
                      low_resolution=spacing is not None and spacing < SHARP_SCAN_SPACING)


def _why_not_read(record: dict) -> str:
    if "problem" not in record and "reader_exits" in record:
        return f"{record['outcome']}, the reader's processes ended with {record['reader_exits']}"
    return record.get("problem", record["outcome"])


def _mark_lines_left_out(read: dict[int, ET.Element], lines_read: dict[int, list[list[float]]], images: dict[int, Path]) -> None:
    for number, left_out in zip(lines_read, ours.lines_not_read([(images[number], lines) for number, lines in lines_read.items()])):
        bars = _lines_of_music(read[number].find("part"))
        if len(bars) != len(lines_read[number]):
            continue
        for place, lines_before in enumerate(left_out):
            mark, bar = (ours.UNREAD_LINE_AFTER, bars[lines_before - 1][-1]) if lines_before else (ours.UNREAD_LINE_BEFORE, bars[0][0])
            ET.SubElement(bar, "bookmark", id=f"{mark}-{number}-{place}")


def _with_comments() -> ET.XMLParser:
    return ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))


def _layout(page: ET.Element) -> list[str]:
    return [part.findtext("measure/attributes/staves", "1") for part in page.findall("part")]


def _staves_in_all(page: ET.Element) -> int:
    return sum(map(int, _layout(page)))


def _read_by_ours(data: bytes, page: int, audiveris: str, deadline: float, passes: list[dict]) -> ET.Element | None:
    try:
        reading = ours.read_pdf(ours.only_pages(data, [page]), audiveris, seconds=deadline - time.monotonic())
    except ours.ReadError as error:
        passes += [record | {"page": page} for record in error.passes]
        return None
    passes += [record | {"page": page} for record in reading.passes]
    score = ET.fromstring(reading.musicxml)
    ours.without_fact(score, ours.NUMBERED_AS_PRINTED)
    return score


def _read_images(homr: str, images: dict[int, Path], env: dict, deadline: float) -> list[dict]:
    command = [homr, "-I", str(READ_IMAGES), str(os.cpu_count()), *map(str, images.values())]
    records, exits, unread = {}, {}, "crashed"
    last_new_page = time.monotonic()
    for _ in range(PROCESSES_FOR_A_SCAN):
        with tempfile.NamedTemporaryFile() as told, subprocess.Popen(command, env=env, stdout=told, stderr=subprocess.DEVNULL) as reader:
            try:
                while (running := reader.poll() is None) and time.monotonic() < min(last_new_page + SECONDS_WITHOUT_A_PAGE, deadline):
                    with suppress(subprocess.TimeoutExpired):
                        reader.wait(SECONDS_BETWEEN_LOOKS)
                    found = _pages_told(told.name)
                    if found.keys() - records.keys():
                        last_new_page = time.monotonic()
                    records |= found
            finally:
                reader.kill()
            reader.wait()
            records |= _pages_told(told.name)
        if running:
            unread = "timeout"
        left = [page for page, image in images.items() if str(image) not in records]
        if unread == "timeout" or not left:
            break
        for page in left:
            exits.setdefault(page, {"reader_exits": []})["reader_exits"].append(reader.returncode)
    return [{"reader": "homr", "page": page, "outcome": unread, **records.get(str(image), {}), **exits.get(page, {})} for page, image in images.items()]


def _pages_told(file: str) -> dict[str, dict]:
    whole_lines = Path(file).read_bytes().rpartition(b"\n")[0]
    return {record.pop("image"): record for record in map(json.loads, whole_lines.splitlines())}


def joined_pages(pages: list[ET.Element], numbers: list[list[int | None]] | None = None) -> bytes:
    widths = _bar_widths(pages[0])
    layouts = [_layout(page) for page in pages]
    printed, bars_before = {}, 0
    for number, page in enumerate(pages, start=1):
        unusual = 2 * layouts.count(_layout(page)) <= len(pages)
        doubtful = _make_staves_equally_long(page)
        for position, bars in enumerate(zip(*(part.findall("measure") for part in page.findall("part"))), start=1):
            if unusual or position in doubtful or chance_of_a_right_bar(bars) < RIGHT_BARS["limit"] or unsure_of_an_accidental(bars):
                for part, bar in enumerate(bars, start=1):
                    ours.mark_doubtful(bar, f"{number}-{part}-{position}")
        _without_comments(page)
        lines = list(map(len, _lines_of_music(page.find("part"))))
        if numbers and len(numbers[number - 1]) == len(lines):
            printed |= {bars_before + sum(lines[:line]): found for line, found in enumerate(numbers[number - 1]) if found}
        bars_before += sum(lines)
        for part in page.iter("part"):
            bars = part.findall("measure")
            for name, bar in enumerate(bars, start=0 if bars[0].get("number") == "0" else 1):
                bar.set("number", str(name))
                if name:
                    bar.attrib.pop("implicit", None)
                regroup_voices(bar)
                carry_double_flats(bar)
    joined = ours.repaired(ours.clean(ours.join_movements([_archive(page) for page in pages])))
    score = ET.fromstring(ours.numbered_as_printed(_opening_numbered(joined, widths), printed))
    for part in score.iter("part"):
        tie_held_notes(part)
        pair_slurs(part)
    return ET.tostring(score, encoding="utf-8", xml_declaration=True)


def _certainties(bars: tuple[ET.Element, ...]) -> list[list[float]]:
    found = [CERTAINTY.search(comment.text) for bar in bars for comment in bar if comment.tag is ET.Comment]
    return [[float(number) for number in certainty[1].split()] for certainty in found if certainty]


def unsure_of_an_accidental(bars: tuple[ET.Element, ...]) -> bool:
    return any(accidental < SURE_ACCIDENTAL for *_, accidental in _certainties(bars))


def chance_of_a_right_bar(bars: tuple[ET.Element, ...]) -> float:
    certainties = _certainties(bars)
    if len(certainties) < len(bars):
        return 0
    return 1 / (1 + math.exp(-RIGHT_BARS["start"] - sum(map(math.prod, zip(RIGHT_BARS["weights"], signs_of_doubt(certainties))))))


def signs_of_doubt(certainties: list[list[float]]) -> list[float]:
    costs, *least_certain = zip(*certainties)
    return [math.log(sum(costs) + 0.1), *(math.log(1.02 - min(chances)) for chances in least_certain)]


def _make_staves_equally_long(page: ET.Element) -> set[int]:
    parts = page.findall("part")
    lines = [_lines_of_music(part) for part in parts]
    if len({len(of_part) for of_part in lines}) > 1:
        lines = [[part.findall("measure")] for part in parts]
    doubtful, bars_before = set(), 0
    for beside in zip(*lines):
        longest = max(len(bars) for bars in beside)
        for bars in beside:
            if len(bars) < longest:
                doubtful.update(range(bars_before + 1, bars_before + longest + 1))
                bars.extend(ET.Element("measure") for _ in range(longest - len(bars)))
        bars_before += longest
    if doubtful:
        for part, of_part in zip(parts, lines):
            part[:] = [bar for bars in of_part for bar in bars]
    return doubtful


def _lines_of_music(part: ET.Element) -> list[list[ET.Element]]:
    lines = [[]]
    for bar in part.findall("measure"):
        if bar.find("print[@new-system='yes']") is not None and lines[-1]:
            lines.append([])
        lines[-1].append(bar)
    return lines


def _without_comments(score: ET.Element) -> None:
    for element in list(score.iter()):
        for comment in [child for child in element if child.tag is ET.Comment]:
            element.remove(comment)


def _archive(score: ET.Element) -> bytes:
    score.find("identification/encoding/software").text = HOMR_READING
    sink = io.BytesIO()
    with zipfile.ZipFile(sink, "w") as archive:
        archive.writestr("score.xml", ET.tostring(score, encoding="utf-8", xml_declaration=True))
    return sink.getvalue()


def _bar_widths(page: ET.Element) -> list[int]:
    widths = []
    for bars in list(zip(*(part.findall("measure") for part in page.findall("part"))))[:4]:
        places = [int(found.group(1)) for bar in bars for comment in bar.iter(ET.Comment)
                  if (found := re.search(r"imgpos: (\d+)", comment.text))]
        widths.append(max(places) - min(places) if places else 0)
    return widths


def _opening_numbered(musicxml: bytes, widths: list[int]) -> bytes:
    unmarked = musicxml.replace(HOMR_READING.encode(), b"homr")
    looks_like_a_pickup = score_index(unmarked).measures[0].name == "0"
    if not looks_like_a_pickup or not any(widths[1:]) or widths[0] > WIDEST_PICKUP * median(widths[1:]):
        return musicxml
    root = ET.fromstring(musicxml)
    for part in root.iter("part"):
        for measure in part.findall("measure"):
            measure.set("number", re.sub(r"\d+", lambda number: str(int(number.group()) - 1), measure.get("number"), count=1))
        part.find("measure").set("implicit", "yes")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


@dataclass
class Onset:
    start: int
    length: int
    lane: tuple[str, str]
    items: list[ET.Element] = field(default_factory=list)

    @property
    def end(self) -> int:
        return self.start + self.length


def carry_double_flats(bar: ET.Element) -> None:
    sounding: dict[tuple[str | None, ...], list[tuple[int, ET.Element]]] = {}
    tied_from: set[tuple[str | None, int]] = set()
    tied_to: set[tuple[str | None, int]] = set()
    time = onset = 0
    for element in bar:
        if element.tag in ("backup", "forward"):
            time += _duration(element) * (-1 if element.tag == "backup" else 1)
        elif element.tag == "note":
            if element.find("chord") is None:
                onset, time = time, time + _duration(element)
            if element.find("pitch") is not None:
                place = tuple(element.findtext(name) for name in ("staff", "pitch/step", "pitch/octave"))
                sounding.setdefault(place, []).append((onset, element))
                if element.find("tie[@type='start']") is not None:
                    tied_from.add((element.findtext("voice"), onset + _duration(element)))
                if element.find("tie[@type='stop']") is not None:
                    tied_to.add((element.findtext("voice"), onset))
    for notes in sounding.values():
        notes.sort(key=lambda note: note[0], reverse=True)
        for (later, double), (earlier, plain) in pairwise(notes):
            voice = double.findtext("voice")
            if (earlier < later == earlier + _duration(plain) and double.findtext("pitch/alter") == "-2"
                    and plain.findtext("pitch/alter", "0") == "0" and plain.findtext("voice") == voice
                    and (voice, later) in tied_from & tied_to):
                _make_double_flat(plain)


def _make_double_flat(note: ET.Element) -> None:
    pitch = note.find("pitch")
    if pitch.find("alter") is None:
        pitch.insert(1, ET.Element("alter"))
    pitch.find("alter").text = "-2"
    if note.find("accidental") is not None:
        note.find("accidental").text = "flat-flat"


@dataclass
class ArcEnd:
    note: ET.Element
    pitch: tuple[str | None, ...]
    chord: dict[tuple[str | None, ...], ET.Element]
    sign: ET.Element
    bar: int


def tie_held_notes(part: ET.Element) -> None:
    starts, stops, slurred_graces = [], defaultdict(list), set()
    bar_end, divisions, chord = Fraction(0), Fraction(1), {}
    for number, bar in enumerate(part.findall("measure")):
        time = onset = bar_end
        for element in bar:
            divisions = value(element.findtext("divisions")) or divisions
            if element.find("pitch") is not None:
                if element.find("chord") is None:
                    onset, chord = time, {}
                staff = element.findtext("staff")
                pitch = tuple(element.findtext(f"pitch/{name}") for name in ("step", "alter", "octave"))
                if element.find("grace") is None:
                    chord.setdefault(pitch, element)
                end = onset + value(element.findtext("duration")) / divisions
                for sign in [*element.findall("notations/tied"), *element.findall("notations/slur")]:
                    if element.find("grace") is not None:
                        if sign.tag == "slur":
                            slurred_graces.add((staff, onset))
                    elif sign.get("type") == "start":
                        starts.append(((staff, end), ArcEnd(element, pitch, chord, sign, number)))
                    else:
                        stops[staff, onset].append(ArcEnd(element, pitch, chord, sign, number))
            time += advance(element) / divisions
            bar_end = max(bar_end, time)
    struck_again = []
    for place, start in starts:
        fitting = [stop for stop in stops[place] if stop.sign.tag == start.sign.tag]
        held = next((stop for stop in fitting if stop.pitch == start.pitch), None)
        if start.sign.tag == "tied":
            if held and _struck_again(start, held):
                _slur_instead_of_tie(start, "start")
                if held not in struck_again:
                    struck_again.append(held)
            continue
        joined = held or next((stop for stop in fitting if _holds_a_whole_chord(start, stop)), None)
        if joined and place not in slurred_graces and not _struck_again(start, joined):
            stops[place].remove(joined)
            together = [(start.note, joined.note)] if held else [(start.chord[pitch], joined.chord[pitch]) for pitch in start.chord.keys() & joined.chord.keys()]
            for first, second in together:
                _tie(first, "start")
                _tie(second, "stop")
            for end in (start, joined):
                end.note.find("notations").remove(end.sign)
    for held in struck_again:
        _slur_instead_of_tie(held, "stop")


def _holds_a_whole_chord(start: ArcEnd, stop: ArcEnd) -> bool:
    first, second = start.chord.keys(), stop.chord.keys()
    return first <= second or start.bar < stop.bar and second <= first


def _struck_again(start: ArcEnd, stop: ArcEnd) -> bool:
    return all(any(note.find("notations/articulations/staccato") is not None for note in end.chord.values()) for end in (start, stop))


def _tie(note: ET.Element, kind: str) -> None:
    if note.find(f"tie[@type='{kind}']") is None:
        note.insert(list(note).index(note.find("duration")) + 1, ET.Element("tie", type=kind))
        notations = note.find("notations")
        if notations is None:
            notations = ET.SubElement(note, "notations")
        ET.SubElement(notations, "tied", type=kind)


def _slur_instead_of_tie(end: ArcEnd, kind: str) -> None:
    for tie in end.note.findall(f"tie[@type='{kind}']"):
        end.note.remove(tie)
    if any(other.find(f"notations/slur[@type='{kind}']") is not None for other in end.chord.values()):
        end.note.find("notations").remove(end.sign)
    else:
        end.sign.tag, end.sign.attrib = "slur", {"type": kind, "number": end.note.findtext("staff", "1")}


def pair_slurs(part: ET.Element) -> None:
    ends = slur_ends(part.findall("measure"))
    keep_slurs(ends, joined_by_time(ends, lambda first, last: last.bar - first.bar <= LONGEST_SLUR))


def regroup_voices(measure: ET.Element) -> None:
    children = list(measure)
    timed = [position for position, child in enumerate(children) if child.tag in TIMED]
    if not timed:
        return
    body, after = children[timed[0]:], children[timed[-1] + 1:]
    onsets, waiting, elsewhere = _onsets(children[timed[0]:timed[-1] + 1])
    for child in body:
        measure.remove(child)
    _write_voices(measure, _voices(onsets), max((onset.end for onset in onsets), default=0), waiting)
    measure.extend(after)
    ours.put_at_their_times(measure, elsewhere)


def _onsets(elements: list[ET.Element]) -> tuple[list[Onset], list[ET.Element], list[tuple[int, ET.Element]]]:
    onsets, waiting, elsewhere, cursor = [], [], [], 0
    for element in elements:
        if element.tag in ("backup", "forward"):
            elsewhere += [(cursor, mark) for mark in waiting if mark.tag != "note"]
            onsets += _small_notes_alone(cursor, waiting)
            waiting = []
            cursor += _duration(element) * (-1 if element.tag == "backup" else 1)
        elif element.tag != "note" or element.find("grace") is not None:
            waiting.append(element)
        elif element.find("chord") is not None and onsets:
            onsets[-1].items.append(element)
        else:
            onsets.append(Onset(cursor, _duration(element), _lane(element), [*waiting, element]))
            waiting, cursor = [], cursor + _duration(element)
    onsets += _small_notes_alone(cursor, waiting)
    return onsets, [mark for mark in waiting if mark.tag != "note"], elsewhere


def _small_notes_alone(time: int, waiting: list[ET.Element]) -> list[Onset]:
    small = [note for note in waiting if note.tag == "note"]
    return [Onset(time, 0, _lane(small[0]), small)] if small else []


def _lane(note: ET.Element) -> tuple[str, str]:
    return note.findtext("staff", "1"), note.findtext("voice", "1")


def _voices(onsets: list[Onset]) -> list[tuple[str, list[Onset]]]:
    lanes: dict[tuple[str, str], list[list[Onset]]] = {}
    for onset in sorted(onsets, key=lambda onset: (onset.start, onset.length > 0)):
        voices = lanes.setdefault(onset.lane, [])
        voice = next((voice for voice in voices if voice[-1].end <= onset.start), None)
        if voice is None:
            voice = []
            voices.append(voice)
        voice.append(onset)
    return [(staff, voice) for (staff, _), voices in sorted(lanes.items()) for voice in voices]


def _write_voices(measure: ET.Element, voices: list[tuple[str, list[Onset]]], end: int,
                  trailing: list[ET.Element]) -> None:
    cursor, number = 0, 1
    for number, (staff, voice) in enumerate(voices, start=1):
        if cursor:
            measure.append(_timed("backup", cursor))
        cursor = 0
        for onset in voice:
            if onset.start > cursor:
                measure.append(_timed("forward", onset.start - cursor, staff, str(number)))
            _append_in_voice(measure, onset.items, number)
            cursor = onset.end
    if cursor < end:
        measure.append(_timed("forward", end - cursor))
    _append_in_voice(measure, trailing, number)


def _append_in_voice(measure: ET.Element, items: list[ET.Element], number: int) -> None:
    for item in items:
        if item.find("voice") is not None:
            item.find("voice").text = str(number)
        measure.append(item)


def _timed(tag: str, length: int, staff: str | None = None, voice: str | None = None) -> ET.Element:
    element = ET.Element(tag)
    ET.SubElement(element, "duration").text = str(length)
    if voice:
        ET.SubElement(element, "voice").text = voice
        ET.SubElement(element, "staff").text = staff
    return element


def _duration(element: ET.Element) -> int:
    return int(element.findtext("duration") or 0)
