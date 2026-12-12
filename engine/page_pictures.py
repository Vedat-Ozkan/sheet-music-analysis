from __future__ import annotations

import contextlib
import ctypes
import io
import itertools
import math
import os
import pickle
import re
import sys
import tempfile
import zlib
from argparse import Namespace
from collections import OrderedDict
from dataclasses import dataclass, field
from multiprocessing.connection import Connection
from pathlib import Path

ENCODING = ("WEBP", "image/webp")
QUALITY = 60
KIT = Path(__file__).parent.parent / "kit"
PAGES_KEPT_BYTES = 60_000_000
CHECK_MOST_CHARS = 20_000
UNMEASURABLE = ("No staves could be found on this page, so the tool cannot measure it; the pictures of this step show the "
                "page as it is, with rulers, from the top down: a tall page goes on in picture 2, 3 and so on, and every one "
                "of them is part of your page. Use them as a map and read the notes from plain close-ups (step "
                "plain with an area read from the rulers). A page without music is answered NO MUSIC.")
AREA_OUTSIDE = "area [X0, X1, Y0, Y1] must lie inside the page, which is {width} pixels wide and {height} pixels high."
NOT_MADE = "The tool could not make this {step} ({why})."
ZOOM_NOT_MADE = ("The tool could not make a close-up of this area: it lies outside the stretch around the staves the tool "
                 "traced. Ask for an area over a staff, with its X and Y read from the rulers on a crop, or for a plain "
                 "close-up of this area (step plain), which names no lines.")
UNSEEN = "\nNot yet looked at, staff by staff, in a close-up of at most a quarter of a system's width: {left}."
DEALT_WIDTH, DEALT_HEIGHT = 30, 30
MORE_LINES = "... and {count} more lines."
UNTRUSTED = ("\nTHE TRACING MISSED PART OF THIS PAGE: ink lies outside the traced staves, or systems hold far more or fewer "
             "staves than the rest, so the staves and bar lines above are not the whole page. Labels are made only for the "
             "systems that were traced: use them where a system printed above matches the page, and nowhere else. Read the "
             "whole page from plain close-ups of these bands, from the top, one band at a time (step plain with the band's "
             "area; a wide band comes as several pictures, from the left): ")
BANDS_UNSEEN = "\nNot yet looked at in a plain close-up: {left}."
DEALT = ("This picture is a {name}, the first area of the page not yet looked at in a close-up (all are listed below). Every "
         "bar is read from a close-up: read those bars in it note by note, correct your list where it differs, and check "
         "again. Each check shows the next such area, until none is left.\n")
A_MAP = "; it is a map of the page, too small to read notes from: every note is read from crops and close-ups"
DOES_NOT_BUILD = ("\nTHE PAGE DOES NOT BUILD: the server would refuse this note list: {why}. Fix it and check again; the page is "
                  "finished only when the check prints no error and no such line.")
KEY_IN_NOTES = ("\nKEY DIFFERS in system {system}: the tool counts {count} {signs} in the key signature at the start of this "
                "system, but the note list says ks={given}. Zoom on the key signature of each staff and count its signs one by "
                "one; if your count differs, correct ks= and every pitch that depends on it.")
PRINTED_FOR_THE_TOOL_ROUTE = ((re.compile(r"crops/(\S+?)\.png"), r"\1"), (re.compile(r"--clefs"), "clefs"), (re.compile(r"--key"), "key"),
                              (re.compile(r"^zoom(-\d+)?\.png: ", re.M), ""))


@dataclass
class Page:
    image: bytes
    systems: list | None
    shape: tuple[int, int]
    kind: str
    pictures: list[tuple[str, bytes]]
    bands: list | None = None
    size: int = field(init=False)

    def __post_init__(self):
        self.size = len(self.image) + len(pickle.dumps(self.systems)) + sum(len(part) for _, part in self.pictures)

    def found(self) -> tuple:
        import numpy as np

        return np.frombuffer(bytearray(zlib.decompress(self.image)), self.kind).reshape(self.shape), self.systems


def serve(descriptor: int) -> None:
    connection = Connection(descriptor)
    pages: OrderedDict[tuple, Page] = OrderedDict()
    while True:
        try:
            job = connection.recv()
        except EOFError:
            return
        try:
            made = checked(pages, **job) if job["step"] == "check" else step_pictures(pages, **job)
        except Exception as error:
            made = ZOOM_NOT_MADE if job["step"] == "zoom" else NOT_MADE.format(step=job["step"], why=type(error).__name__), []
        connection.send(made)
        ctypes.CDLL(None).malloc_trim(0)


def measured(pages: OrderedDict, key: tuple, path: str, room: int) -> Page:
    import cv2
    import numpy as np
    from kit import notetool

    try:
        image, systems = notetool.analyse(path)
        bands = None if notetool.trusted(image, systems) else notetool.bands(image, float(np.median([sy["sp"] for sy in systems])))
        page = Page(zlib.compress(image.tobytes(), 1), systems, image.shape, image.dtype.str, [], bands)
    except SystemExit:
        image = cv2.imread(path)
        page = Page(b"", None, image.shape[:2], "", [("the page", part) for part in fitted(notetool.plain_picture(image), room)])
    pages[key] = page
    while sum(kept.size for kept in pages.values()) > PAGES_KEPT_BYTES and len(pages) > 1:
        pages.popitem(last=False)
    return page


def page_of(pages: OrderedDict, key: tuple, pdf: bytes, number: int, room: int) -> Page:
    from engine import picture_check

    if key in pages:
        pages.move_to_end(key)
        return pages[key]
    with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder):
        picture_check.page_image(pdf, number, "page.png")
        return measured(pages, key, "page.png", room)


def outside(step: str, area: list[int] | None, shape: tuple[int, int]) -> str | None:
    height, width = shape
    if step in ("zoom", "plain") and area and not (area[1] <= width and area[3] <= height):
        return AREA_OUTSIDE.format(width=width, height=height)
    return None


def step_pictures(pages: OrderedDict, key: tuple, pdf: bytes, number: int, step: str, clefs: str, key_signature: str, changes: str,
                  area: list[int], clef: str | None, room: int) -> tuple[str, list[tuple[str, bytes]]]:
    import cv2
    from engine import picture_check
    from kit import notetool

    printed, kit_analyse = io.StringIO(), notetool.analyse
    with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder):
        if step == "plain":
            picture_check.page_image(pdf, number, "page.png")
            image = cv2.imread("page.png")
            if wrong := outside(step, area, image.shape[:2]):
                return wrong, []
            if not area:
                parts = fitted(notetool.plain_picture(image), room)
                return notetool.PLAIN + A_MAP, [(f"the page, part {k} of {len(parts)}" if len(parts) > 1 else "the page", part)
                                                for k, part in enumerate(parts, 1)]
            spaces = [system["sp"] for system in page_of(pages, key, pdf, number, room).systems or []]
            f, tiles = notetool.plain_tiles(area, float(sorted(spaces)[len(spaces) // 2])) if spaces else (None, [area])
            pictures = []
            for tile in tiles:
                parts = fitted(notetool.plain_picture(image, list(tile), f), room)
                name = "plain close-up" + (f", x {tile[0]}-{tile[1]}, y {tile[2]}-{tile[3]}" if len(tiles) > 1 else "")
                pictures += [(f"{name}, part {k} of {len(parts)}" if len(parts) > 1 else name, part) for k, part in enumerate(parts, 1)]
            return notetool.PLAIN, pictures
        page = page_of(pages, key, pdf, number, room)
        if page.systems is None:
            return UNMEASURABLE, page.pictures
        if wrong := outside(step, area, page.shape):
            return wrong, []
        found = page.found()
        notetool.analyse = lambda path: found
        try:
            with contextlib.redirect_stdout(printed):
                if step == "layout":
                    notetool.layout(Namespace(image="page", out="overview.png"))
                elif step == "labels":
                    notetool.label(Namespace(image="page", outdir="crops", clefs=clefs, key=key_signature, change=changes))
                else:
                    notetool.zoom(Namespace(image="page", x0=area[0], x1=area[1], y0=area[2], y1=area[3], out="zoom.png", clef=clef))
        except SystemExit as stop:
            return for_the_tool_route(printed.getvalue() + str(stop)), []
        finally:
            notetool.analyse = kit_analyse
        zooms = re.findall(r"^(zoom(?:-\d+)?\.png): x (\d+-\d+)", printed.getvalue(), re.M)
        files = {"layout": [("overview", "overview.png")],
                 "zoom": [("close-up" + (f", x {span}" if len(zooms) > 1 else ""), file) for file, span in zooms]}.get(step) or [
            (f"crop {name}", f"crops/{name}.png") for name in re.findall(r"^ crop crops/(\S+?)\.png:", printed.getvalue(), re.M)]
        pictures = []
        for name, file in files:
            parts = fitted(cv2.imread(file), room)
            pictures += [(name if len(parts) == 1 else f"{name}, part {k} of {len(parts)}", part) for k, part in enumerate(parts, 1)]
    if page.bands is not None and step == "layout":
        return for_the_tool_route(printed.getvalue()) + UNTRUSTED + in_bands(page.bands), pictures
    return for_the_tool_route(printed.getvalue()), pictures


def in_bands(bands: list) -> str:
    return "; ".join(f"band {n}: area [{x0}, {x1}, {y0}, {y1}]" for n, (x0, x1, y0, y1) in enumerate(bands, 1)) + "."


def for_the_tool_route(text: str) -> str:
    for pattern, replacement in PRINTED_FOR_THE_TOOL_ROUTE:
        text = pattern.sub(replacement, text)
    return text


def chars(data: bytes) -> int:
    return 4 * math.ceil(len(data) / 3)


def fitted(image, room: int) -> list[bytes]:
    import numpy as np

    whole = encoded(image)
    if chars(whole) <= room:
        return [whole]
    rows = image.min(axis=2).mean(axis=1)
    height = len(rows)
    for count in itertools.count(max(2, math.ceil(chars(whole) / room))):
        reach = height // (4 * count)
        cuts = [0]
        for k in range(1, count):
            target = height * k // count
            near = np.arange(max(cuts[-1] + 1, target - reach), max(cuts[-1] + 2, target + reach + 1))
            cuts.append(int(near[np.argmax(rows[near] - 1e-3 * abs(near - target))]))
        cuts.append(height)
        parts = [encoded(image[a:b]) for a, b in zip(cuts, cuts[1:])]
        if all(chars(part) <= room for part in parts):
            return parts


def encoded(image) -> bytes:
    from PIL import Image

    data = io.BytesIO()
    Image.fromarray(image[..., ::-1]).save(data, format=ENCODING[0], quality=QUALITY)
    return data.getvalue()


def checked(pages: OrderedDict, step: str, notes: str, key: tuple, pdf: bytes, number: int, looked: list[list[int]], room: int) -> tuple[str, list]:
    from kit import notetool

    text, _ = check(notes)
    text += builds(notes)
    try:
        page = page_of(pages, key, pdf, number, room)
        spaces = sorted(system["sp"] for system in page.systems or [])
        left, area = (unseen(page.systems or [], looked) if page.bands is None else
                      bands_unseen(page.bands, looked, spaces[len(spaces) // 2]))
        text += key_counted(page, notes) + left
    except Exception:
        return text, []
    if not area:
        return text, []
    area[3] = min(area[3], page.shape[0])
    area = list(notetool.plain_tiles(area, spaces[len(spaces) // 2])[1][0])
    while area[1] - area[0] > 4 * spaces[0]:
        _, pictures = step_pictures(pages, key, pdf, number, "plain", "", "", "", area, None, room)
        if len(pictures) == 1:
            name = f"close-up of x {area[0]}-{area[1]}, y {area[2]}-{area[3]}"
            return DEALT.format(name=name) + text, [(name, pictures[0][1])]
        area[1] = (area[0] + area[1]) // 2
    return text, []


def builds(notes: str) -> str:
    from engine import from_notes
    from engine.errors import UserError
    from kit import note_rules

    if note_rules.problems(notes):
        return ""
    try:
        from_notes.hand_in([notes])
    except UserError as error:
        return DOES_NOT_BUILD.format(why=str(error).rstrip("."))
    except Exception:
        return ""
    return ""


def key_counted(page: Page, notes: str) -> str:
    from kit import notetool

    given = re.match(r"N1 page=\S+ div=\S+ ts=\S+ ks=(0|[1-7][sf])", notes.strip())
    if not given or not page.systems:
        return ""
    changes = re.search(r"^m\d+ len=\d+.* ks=", notes, re.M)
    image, systems = page.found()
    said = notetool.key_name(notetool.key_accidentals(given[1]))
    found = []
    for number, system in enumerate(systems[:1] if changes else systems, 1):
        counted = notetool.printed_key(image, system)
        if counted and counted != said:
            found.append(KEY_IN_NOTES.format(system=number, count=counted[:-1], signs=("sharp" if counted[-1] == "#" else "flat")
                                              + "s" * (counted != f"1{counted[-1]}"), given=given[1]))
    return "".join(found)


def covered(looked: list[list[int]], x0: int, x1: int, y0: int, y1: int, sp: float) -> list[tuple[int, int]]:
    step = max(1, int(sp))
    seen = []
    for x in range(x0, x1, step):
        spans = sorted((max(a[2], y0), min(a[3], y1)) for a in looked if a[0] <= x < a[1] and min(a[3], y1) > max(a[2], y0))
        height, reach = 0, y0
        for top, bottom in spans:
            height += max(0, bottom - max(top, reach))
            reach = max(reach, bottom)
        if height > (y1 - y0) / 2:
            seen.append((x, x + step))
    return seen


def bands_unseen(bands: list, looked: list[list[int]], sp: float) -> tuple[str, list[int] | None]:
    left, first = [], None
    for n, (x0, x1, y0, y1) in enumerate(bands, 1):
        at = x0 + (x1 - x0) // 10
        for a0, a1 in covered(looked, x0, x1, y0, y1, sp) + [(x1, x1)]:
            if min(a0, x1) - at > (x1 - x0) * 0.04:
                left.append(f"band {n}, x {at}-{min(a0, x1)}")
                first = first or [at, min(a0, x1, at + int(DEALT_WIDTH * sp)), y0, y1]
            at = max(at, a1)
    return (BANDS_UNSEEN.format(left="; ".join(left)), first) if left else ("", None)


def unseen(systems: list, looked: list[list[int]]) -> tuple[str, list[int] | None]:
    left, first = [], None
    for number, system in enumerate(systems, 1):
        x0, x1, sp = int(system["x0"]), int(system["x1"]), system["sp"]
        for staff_number, staff in enumerate(system["staves"], 1):
            top, bottom = staff["L"][0].min(), staff["L"][4].max()
            seen = sorted((a[0], a[1]) for a in looked
                          if a[1] - a[0] <= (x1 - x0) / 4 and min(a[3], bottom) - max(a[2], top) > 2 * sp)
            at = max(int(system["bars"][0][0]) if system["bars"] else x0, x0 + (x1 - x0) // 10)
            for a0, a1 in seen + [(x1, x1)]:
                if min(a0, x1) - at > (x1 - x0) * 0.04:
                    bars = [n for n, (p, q) in enumerate(system["bars"], 1) if min(q, a0) - max(p, at) > (q - p) / 3]
                    left.append(f"staff {number}.{staff_number}, x {at}-{min(a0, x1)}, y {int(top)}-{int(bottom)}"
                                + (f" (bars {bars[0]}-{bars[-1]} of the system)" if bars else ""))
                    end = system["staves"][-1]["L"][4].max() + 3 * sp
                    first = first or [at, min(a0, x1, at + (x1 - x0) // 4, at + int(DEALT_WIDTH * sp)),
                                      max(0, int(top - 4 * sp)), int(min(end, top + DEALT_HEIGHT * sp))]
                at = max(at, a1)
    return (UNSEEN.format(left="; ".join(left)), first) if left else ("", None)


def check(notes: str) -> tuple[str, list]:
    from kit import notetool

    printed = io.StringIO()
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "page")
        with open(path, "w") as file:
            file.write(notes)
        with contextlib.redirect_stdout(printed):
            notetool.check(Namespace(file=path))
    lines = printed.getvalue().splitlines()
    shown, total = [], len(lines[-1]) if lines else 0
    for line in lines[:-1]:
        if total + len(line) > CHECK_MOST_CHARS:
            shown.append(MORE_LINES.format(count=len(lines) - 1 - len(shown)))
            break
        shown.append(line)
        total += len(line) + 1
    return "\n".join(shown + lines[-1:]), []


TOOL_ROUTE = (
    ("You are given an image of one page of printed music. Look at the page first:",
     "You are given one page of printed music, which you see through the tool look_at_page. Look at the page first:"),
    ("- Work only from the image. Do not search for the piece, do not read any file other than the ones named in your task, and "
     "do not rely on memory of the music: write what is printed.",
     "- Work only from the pictures look_at_page gives of your page. Do not search for the piece and do not rely on memory of "
     "the music: write what is printed."),
    ("A measuring tool, `notetool.py`, is in the `kit` folder next to this file. Read `kit/tool.md` first and follow its steps "
     "in order. Do not write your own image code: use only the tool's commands (run them with Python 3). Put the tool's output "
     "(overview, crops, zooms) in a folder of your own for your page, so that readers of other pages do not overwrite it.",
     "The measuring tool is look_at_page: every call names the score_id and page of your task and a step. Read \"Reading notes "
     "with look_at_page\" at the end of these instructions first and follow its steps in order. Each call gives one picture; "
     "picture 1 of a step also carries the step's printed list (a long list goes on in the next pictures) and says how many "
     "pictures the step has, so ask for picture 1 first, then 2, 3 and so on."),
    ("## Your files", "## Your page"),
    ("You were given the image of your page, its page number, the number of pages in the piece, and where to write your result.",
     "You were given a score_id, your page's number and the number of pages in the piece."),
    ("Read only your page image, the `kit` folder, and images the tool makes from your page; do not read the other pages, and "
     "do not use web search.",
     "Look only at the pictures look_at_page gives of your page; do not look at the other pages, and do not use web search."),
    ("Write the complete transcription, in N1 only (no commentary inside the file), to the file you were told to write. If your "
     "page has no music on it at all (a title page, a page of text), write only the two words `NO MUSIC` to that file and say "
     "so in your reply. A page whose notes you cannot make out at all is written as `NOT READ page=P:` and why (tool.md, "
     "step 7). Then reply with: whether the tool's staves and bar lines were right, the number of bars you wrote per "
     "system, how many bars the picture shows in each box the tool marked `wide?`, and a short list of the spots you were least "
     "sure of. Before you reply, run the tool's `check` on your file one last time and fix what it reports.",
     "Before you answer, run the check (step check) on your whole transcription and fix what it reports, until it shows no "
     "picture and no error. Your "
     "answer is the complete transcription in N1 and nothing else: no words before or after it. If your page has no music on "
     "it at all (a title page, a page of text), your answer is only the two words `NO MUSIC`; a page whose notes you cannot "
     "make out at all is answered `NOT READ page=P:` and why (step 7 of Reading notes with look_at_page)."),
    ("# Reading notes with notetool.py", "# Reading notes with look_at_page"),
    ("Do not write your own image code. Follow the steps in order, one image at a time.",
     "Follow the steps in order, one picture at a time."),
    ("    python3 kit/notetool.py layout IMAGE overview.png\n\nView `overview.png`.",
     "    look_at_page: step layout\n\nLook at every picture of the overview (a tall page comes in parts, from the top down)."),
    ("    python3 kit/notetool.py label IMAGE crops --clefs G,F --key 2# --change 2.2@1450=G,3.2@900=F\n\n`--clefs` names",
     "    look_at_page: step labels, clefs G,F, key 2#, clef_changes 2.2@1450=G,3.2@900=F\n\n`clefs` names"),
    ("`--key` gives the key signature you counted at the start of the page, as the number of sharps or flats: `--key 2#`, "
     "`--key 3b`, `--key 0`. Where the key signature changes, add `SYSTEM@X=KEY` with the x where the new one is printed: "
     "`--key 4#,2@672=5b`.",
     "`key` gives the key signature you counted at the start of the page, as the number of sharps or flats: `2#`, `3b`, "
     "`0`. Where the key signature changes, add `SYSTEM@X=KEY` with the x where the new one is printed: `4#,2@672=5b`."),
    ("with the key signature from `--key`.", "with the key signature from `key`."),
    ("`--change SYSTEM.STAFF@X=CLEF` switches", "`clef_changes` SYSTEM.STAFF@X=CLEF switches"),
    ("The tool writes enlarged crops (`crops/s1_1.png`, …) and prints, for each bar and staff,",
     "The tool gives enlarged crops (`s1_1`, …), one picture each, and prints with picture 1, for each bar and staff,"),
    ("View every crop.", "Look at every crop."),
    ("    python3 kit/notetool.py zoom IMAGE X0 X1 Y0 Y1 zoom.png --clef F\n\n",
     "    look_at_page: step zoom, area [X0, X1, Y0, Y1], clef F\n\n"),
    ("run `label` again with `--change`.", "ask for the labels again with `clef_changes`."),
    ("needs its `t:` line (reader.md).", "needs its `t:` line (see The N1 format above)."),
    ("    python3 kit/notetool.py check YOUR_FILE\n\n", "    look_at_page: step check, notes set to everything you have written\n\n"),
    ("The check uses the same rules as the server that builds the score from your file.",
     "The check uses the same rules as the server that builds the score from your file, builds your page as the server "
     "will, and compares the key signature of your list with the one it counts on the page. The server keeps the last "
     "list you checked without an error: if you are stopped before you answer, your page is built from it. While part of "
     "the page has not been seen in a close-up, the check also shows the next such area as a close-up: read its bars, "
     "correct your list and check again, until the check shows no picture."),
    ("    python3 kit/notetool.py plain IMAGE page.png\n\n", "    look_at_page: step plain\n\n"),
    ("    python3 kit/notetool.py plain IMAGE plain.png --area X0 X1 Y0 Y1\n\n", "    look_at_page: step plain, area [X0, X1, Y0, Y1]\n\n"),
)


def instructions() -> str:
    text = "\n\n".join((KIT / name).read_text() for name in ("reader.md", "tool.md"))
    for kit_route, tool_route in TOOL_ROUTE:
        if text.count(kit_route) != 1:
            raise ValueError(f"the kit's instructions no longer hold, once, {kit_route[:60]!r}")
        text = text.replace(kit_route, tool_route)
    return text


if __name__ == "__main__":
    serve(int(sys.argv[1]))
