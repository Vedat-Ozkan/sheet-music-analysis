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
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from statistics import median

from engine import read_pdf as ours
from engine.missing_staves import lines_read_before_each_left_out
from engine.read_pdf import PdfReading
from engine.render import HOMR_READING, score_index

log = logging.getLogger(__name__)

HOMR = "/opt/homr/bin/python"
MOST_PAGES = 4
HOMR_SECONDS = 280
PAGE_WIDTH = 2480
SHARP_SCAN_SPACING = 4.5
SMALLEST_USEFUL_SPACING = 3.5
WIDEST_PICKUP = 0.7
TOO_TALL = 3
LONGEST_SLUR = 8
READER = f"homr-1.0-c9e60c0-a10-else-{ours.READER}"
RENDER_PAGES = Path(__file__).with_name("homr_pages.py")
READ_IMAGES = Path(__file__).with_name("homr_read.py")
CERTAINTY = re.compile("cost of the lengths, least certain length, pitch, accidental: (.+)")
RIGHT_BARS = json.loads(Path(__file__).with_name("homr_right_bars.json").read_text())
NO_STAVES = ours.KNOWN_PROBLEMS["No regularly spaced lines found"]
TIMED = {"note", "backup", "forward"}
SURE_ACCIDENTAL = 0.9


class HomrFailed(Exception):
    pass


class HomrCrashed(HomrFailed):
    pass


def takes(scan: bool, pages: int) -> bool:
    return scan and pages <= MOST_PAGES


def read_pdf(data: bytes, homr: str = HOMR, audiveris: str = ours.AUDIVERIS) -> PdfReading:
    started = time.monotonic()
    passes: list[dict] = []
    try:
        return _read_scan(data, homr, passes, audiveris)
    except ours.ScanTooSmall:
        raise
    except Exception as error:
        log.warning("homr did not read this scan, so our reader does", exc_info=True)
        passes.append({"reader": "homr", "outcome": "given up", "problem": f"{type(error).__name__}: {error}"[-300:]})
    try:
        reading = ours.read_pdf(data, audiveris, seconds=ours.TIMEOUT - (time.monotonic() - started))
    except ours.ReadError as error:
        error.passes = [*passes, *error.passes]
        raise
    reading.passes = [*passes, *reading.passes]
    return reading


def _read_scan(data: bytes, homr: str, passes: list[dict], audiveris: str = ours.AUDIVERIS) -> PdfReading:
    deadline = time.monotonic() + HOMR_SECONDS
    pdf = ours.open_pdf(data)
    with tempfile.TemporaryDirectory(prefix="read_homr_") as work:
        source = Path(work) / "score.pdf"
        source.write_bytes(data)
        env = {"PATH": os.defpath, "HOME": work}
        drawn = subprocess.run([homr, "-I", str(RENDER_PAGES), str(source), work, str(PAGE_WIDTH), str(ours.MOST_DRAWN_PIXELS), str(TOO_TALL)],
                               env=env, capture_output=True, timeout=HOMR_SECONDS)
        if drawn.returncode == TOO_TALL:
            raise HomrFailed(drawn.stderr.decode(errors="replace").strip())
        drawn.check_returncode()
        images = {number: Path(work) / f"page-{number}.png" for number in range(1, len(pdf.pages) + 1)}
        with ThreadPoolExecutor(1) as beside_the_reader:
            looked_at = beside_the_reader.submit(ours.staves_drawn_in, list(images.values()))
            measured = beside_the_reader.submit(ours.widths_and_sharpness, data, *images)
            records = _read_images(homr, images, env, deadline)
        printed = dict(zip(images, looked_at.result() or []))
        passes += records
        read = {record["page"]: ET.fromstring(images[record["page"]].with_suffix(".musicxml").read_bytes(), parser=_with_comments())
                for record in records if record["outcome"] == "done"}
    if not read:
        crashed = any(record["outcome"] == "crashed" for record in records)
        raise (HomrCrashed if crashed else HomrFailed)("; ".join(f"page {record['page']}: {record.get('problem', record['outcome'])}" for record in records))
    heads = {record["page"]: record["note_head"] for record in records if record["outcome"] == "done" and "note_head" in record}
    spacing = ours.smallest_spacing(heads, measured.result(), lambda width: PAGE_WIDTH / width)
    if spacing is not None and spacing < SMALLEST_USEFUL_SPACING:
        raise ours.ScanTooSmall(ours.SCAN_TOO_SMALL.format(ours._pixels(max(1, round(spacing))), ours.SHARP_SCAN_INTERLINE), passes, lasting=True)
    staves_homr_found = {_staves_in_all(page) for page in read.values()}
    without_music = [record["page"] for record in records if record["outcome"] == "no music"]
    with_other_staves = []
    for number in [record["page"] for record in records if record["outcome"] not in ("done", "no music")]:
        page = _read_by_ours(data, number, audiveris, deadline, passes)
        if page is None:
            without_music.append(number)
        elif _staves_in_all(page) in staves_homr_found:
            read[number] = page
        else:
            with_other_staves.append(number)
    if len(with_other_staves) > len(read):
        raise HomrFailed(f"our reader found other staves on pages {with_other_staves} than homr on the other pages")
    _mark_lines_left_out(read, {record["page"]: record["lines"] for record in records if "lines" in record}, printed)
    numbers = {record["page"]: record.get("printed_numbers", []) for record in records}
    musicxml = joined_pages([page for _, page in sorted(read.items())], [numbers[number] for number in sorted(read)])
    if ours.guessed_times(ET.fromstring(musicxml)):
        musicxml = ours.with_fact(musicxml, ours.GUESSED_METRE)
    return PdfReading(musicxml, len(images), True, sorted(without_music + with_other_staves), passes,
                      low_resolution=spacing is not None and spacing < SHARP_SCAN_SPACING)


def _mark_lines_left_out(read: dict[int, ET.Element], lines_read: dict[int, list[list[float]]], printed: dict[int, dict | None]) -> None:
    for number, lines in lines_read.items():
        bars = _lines_of_music(read[number].find("part"))
        if not printed.get(number) or len(bars) != len(lines):
            continue
        for place, lines_before in enumerate(lines_read_before_each_left_out(printed[number], lines)):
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
        if error.passes and all(NO_STAVES in record.get("problems", []) for record in error.passes):
            passes += [record | {"page": page} for record in error.passes]
            return None
        raise HomrFailed(f"page {page}: our reader did not read it either: {error}") from error
    passes += [record | {"page": page} for record in reading.passes]
    score = ET.fromstring(reading.musicxml)
    ours.without_fact(score, ours.NUMBERED_AS_PRINTED)
    return score


def _read_images(homr: str, images: dict[int, Path], env: dict, deadline: float) -> list[dict]:
    command = [homr, "-I", str(READ_IMAGES), str(os.cpu_count()), *map(str, images.values())]
    unread = "crashed"
    try:
        printed = subprocess.run(command, env=env, capture_output=True, timeout=max(0, deadline - time.monotonic())).stdout
    except subprocess.TimeoutExpired as late:
        printed, unread = late.stdout or b"", "timeout"
    records = {record.pop("image"): record for record in map(json.loads, printed.decode().splitlines())}
    return [{"reader": "homr", "page": page, "outcome": unread, **records.get(str(image), {})} for page, image in images.items()]


def joined_pages(pages: list[ET.Element], numbers: list[list[int | None]] | None = None) -> bytes:
    if any(page.find("part/measure") is None for page in pages):
        raise HomrFailed("a page without bars")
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
                    tied_from.add((element.findtext("staff"), onset))
                if element.find("tie[@type='stop']") is not None:
                    tied_to.add((element.findtext("staff"), onset))
    for (staff, *_), notes in sounding.items():
        notes.sort(key=lambda note: note[0], reverse=True)
        for (later, double), (earlier, plain) in pairwise(notes):
            if (earlier < later and double.findtext("pitch/alter") == "-2" and plain.findtext("pitch/alter", "0") == "0"
                    and (staff, earlier) in tied_from and (staff, later) in tied_to):
                _make_double_flat(plain)


def _make_double_flat(note: ET.Element) -> None:
    pitch = note.find("pitch")
    if pitch.find("alter") is None:
        pitch.insert(1, ET.Element("alter"))
    pitch.find("alter").text = "-2"
    if note.find("accidental") is not None:
        note.find("accidental").text = "flat-flat"


def pair_slurs(part: ET.Element) -> None:
    ends = []
    for number, bar in enumerate(part.findall("measure")):
        time = onset = 0
        for element in bar:
            if element.tag in ("backup", "forward"):
                time += _duration(element) * (-1 if element.tag == "backup" else 1)
            elif element.tag == "note":
                if element.find("chord") is None:
                    onset, time = time, time + _duration(element)
                for notations in element.findall("notations"):
                    ends += [((number, onset, element.find("grace") is None), slur.get("type") != "stop", element.findtext("staff"), element.findtext("voice"), notations, slur, len(ends))
                             for slur in notations.findall("slur")]
    ends.sort(key=lambda end: end[:2])
    opened: list[tuple] = []
    pairs = []
    for end in ends:
        place, starts, staff, voice, notations, slur, written = end
        if starts:
            opened.append(end)
            continue
        fitting = [start for start in opened if place[0] - start[0][0] <= LONGEST_SLUR and start[0] < place]
        start = max(fitting, key=lambda start: (start[2] == staff, start[3] == voice, start[0]), default=None)
        if start is None:
            notations.remove(slur)
            continue
        opened.remove(start)
        pairs.append((min(start[6], written), max(start[6], written), start[5], slur))
    for *_, notations, slur, _ in opened:
        notations.remove(slur)
    sounding: list[tuple] = []
    for first, last, *signs in sorted(pairs, key=lambda pair: pair[0]):
        sounding = [(end, number) for end, number in sounding if end > first]
        number = min(set(range(1, len(sounding) + 2)) - {number for _, number in sounding})
        sounding.append((last, number))
        for sign in signs:
            sign.set("number", str(number))


def regroup_voices(measure: ET.Element) -> None:
    children = list(measure)
    timed = [position for position, child in enumerate(children) if child.tag in TIMED]
    if not timed:
        return
    body, after = children[timed[0]:], children[timed[-1] + 1:]
    onsets, waiting = _onsets(children[timed[0]:timed[-1] + 1])
    for child in body:
        measure.remove(child)
    _write_voices(measure, _voices(onsets), max((onset.end for onset in onsets), default=0), waiting)
    measure.extend(after)


def _onsets(elements: list[ET.Element]) -> tuple[list[Onset], list[ET.Element]]:
    onsets, waiting, cursor = [], [], 0
    for element in elements:
        if element.tag == "backup":
            cursor -= _duration(element)
        elif element.tag == "forward":
            cursor += _duration(element)
        elif element.tag != "note" or element.find("grace") is not None:
            waiting.append(element)
        elif element.find("chord") is not None and onsets:
            onsets[-1].items.append(element)
        else:
            lane = (element.findtext("staff", "1"), element.findtext("voice", "1"))
            onsets.append(Onset(cursor, _duration(element), lane, [*waiting, element]))
            waiting, cursor = [], cursor + _duration(element)
    return onsets, waiting


def _voices(onsets: list[Onset]) -> list[tuple[str, list[Onset]]]:
    lanes: dict[tuple[str, str], list[list[Onset]]] = {}
    for onset in sorted(onsets, key=lambda onset: onset.start):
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
