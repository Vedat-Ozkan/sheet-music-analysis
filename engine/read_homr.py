from __future__ import annotations

import io
import json
import logging
import os
import re
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

from engine import read_pdf as ours
from engine import verovio_workers
from engine.read_pdf import PdfReading, ScoreError
from engine.render import HOMR_READING, score_index

log = logging.getLogger(__name__)

HOMR = "/opt/homr/bin/python"
HOMR_SECONDS = 300
PAGE_WIDTH = 2480
SHARP_SCAN_SPACING = 4.5
WIDEST_PICKUP = 0.7
READER = f"homr-1.0-c9e60c0-a1-else-{ours.READER}"
RENDER_PAGES = Path(__file__).with_name("homr_pages.py")
READ_IMAGES = Path(__file__).with_name("homr_read.py")
TIMED = {"note", "backup", "forward"}


class HomrFailed(Exception):
    pass


def read_pdf(data: bytes, homr: str = HOMR, audiveris: str = ours.AUDIVERIS) -> PdfReading:
    started = time.monotonic()
    passes: list[dict] = []
    try:
        return _read_scan(data, homr, passes)
    except (HomrFailed, ScoreError, verovio_workers.VerovioFailed, ET.ParseError, subprocess.SubprocessError, OSError) as error:
        log.warning("homr did not read this scan, so our reader does: %s", error)
        passes.append({"reader": "homr", "outcome": "given up", "problem": str(error)[-300:]})
    try:
        reading = ours.read_pdf(data, audiveris, seconds=ours.TIMEOUT - (time.monotonic() - started))
    except ours.ReadError as error:
        error.passes = [*passes, *error.passes]
        raise
    reading.passes = [*passes, *reading.passes]
    return reading


def _read_scan(data: bytes, homr: str, passes: list[dict]) -> PdfReading:
    deadline = time.monotonic() + HOMR_SECONDS
    pdf = ours.open_pdf(data)
    with tempfile.TemporaryDirectory(prefix="read_homr_") as work:
        source = Path(work) / "score.pdf"
        source.write_bytes(data)
        env = {"PATH": os.defpath, "HOME": work}
        subprocess.run([homr, "-I", str(RENDER_PAGES), str(source), work, str(PAGE_WIDTH)],
                       env=env, check=True, capture_output=True, timeout=HOMR_SECONDS)
        images = {number: Path(work) / f"page-{number}.png" for number in range(1, len(pdf.pages) + 1)}
        passes += _read_images(homr, images, env, deadline)
        pages = {record["page"]: images[record["page"]].with_suffix(".musicxml").read_bytes()
                 for record in passes if record["outcome"] == "done"}
    for record in passes:
        if record["outcome"] in ("crashed", "timeout") or "TwoPagesSideBySide" in record.get("problem", ""):
            raise HomrFailed(f"page {record['page']}: {record.get('problem', record['outcome'])}")
    musicxml, skipped = joined_pages(pages, len(images))
    heads = [record["note_head"] * ours.page_width_height(pdf.pages[record["page"] - 1])[0] * ours.READER_DPI / 72 / PAGE_WIDTH
             for record in passes if "note_head" in record]
    spacing = ours.scan_staff_spacing(data, heads)
    return PdfReading(musicxml, len(images), True, skipped, passes,
                      low_resolution=spacing is not None and spacing < SHARP_SCAN_SPACING)


def _read_images(homr: str, images: dict[int, Path], env: dict, deadline: float) -> list[dict]:
    command = [homr, "-I", str(READ_IMAGES), str(os.cpu_count()), *map(str, images.values())]
    unread = "crashed"
    try:
        printed = subprocess.run(command, env=env, capture_output=True, timeout=max(0, deadline - time.monotonic())).stdout
    except subprocess.TimeoutExpired as late:
        printed, unread = late.stdout or b"", "timeout"
    records = {record.pop("image"): record for record in map(json.loads, printed.decode().splitlines())}
    return [{"reader": "homr", "page": page, "outcome": unread, **records.get(str(image), {})} for page, image in images.items()]


def joined_pages(pages: dict[int, bytes], count: int) -> tuple[bytes, list[int]]:
    scores = {page: ET.fromstring(pages[page], parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))) for page in sorted(pages)}
    scores = {page: score for page, score in scores.items() if score.find("part/measure") is not None}
    if not scores:
        raise HomrFailed("no music on any page")
    widths = _bar_widths(scores[min(scores)])
    for score in scores.values():
        _without_comments(score)
        for measure in score.iter("measure"):
            regroup_voices(measure)
    musicxml = ours.repaired(ours.clean(ours.join_movements([_archive(score) for score in scores.values()])))
    return _opening_numbered(musicxml, widths), [page for page in range(1, count + 1) if page not in scores]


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
    if not looks_like_a_pickup or len(widths) < 2 or widths[0] > WIDEST_PICKUP * median(widths[1:]):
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
    return int(element.findtext("duration"))
