from __future__ import annotations

import contextlib
import io
import itertools
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from argparse import Namespace
from functools import cache
from pathlib import Path

STEPS = ("layout", "labels", "zoom")
ENCODING = ("WEBP", "image/webp")
QUALITY = 60
PAGE = "page.png"
KIT = Path(__file__).parent.parent / "kit"
CHECK_SECONDS = 30


def step_pictures(pdf: bytes, number: int, step: str, clefs: str, changes: str, area: list[int], clef: str | None,
                  budget: int) -> tuple[str, list[tuple[str, bytes]]]:
    import cv2
    from engine import picture_check
    from kit import notetool

    with tempfile.TemporaryDirectory() as folder:
        os.chdir(folder)
        picture_check.page_image(pdf, number, PAGE)
        printed = io.StringIO()
        try:
            with contextlib.redirect_stdout(printed):
                if step == "layout":
                    notetool.layout(Namespace(image=PAGE, out="overview.png"))
                elif step == "labels":
                    notetool.label(Namespace(image=PAGE, outdir="crops", clefs=clefs, change=changes))
                else:
                    notetool.zoom(Namespace(image=PAGE, x0=area[0], x1=area[1], y0=area[2], y1=area[3], out="zoom.png", clef=clef))
        except SystemExit as stop:
            return printed.getvalue() + str(stop), []
        text = printed.getvalue()
        names = {"layout": ["overview.png"], "zoom": ["zoom.png"]}.get(step) or re.findall(r"^ crop (\S+):", text, re.M)
        pictures = []
        for name in names:
            parts = fitted(cv2.imread(name), budget - len(json.dumps(text)))
            pictures += [(name if len(parts) == 1 else f"{name}, part {k} of {len(parts)}", part) for k, part in enumerate(parts, 1)]
        return text, pictures


def fitted(image, budget: int) -> list[bytes]:
    import numpy as np

    rows = image.min(axis=2).mean(axis=1)
    height = len(rows)
    for count in itertools.count(1):
        reach = height // (4 * count)
        cuts = [0]
        for k in range(1, count):
            target = height * k // count
            near = np.arange(max(cuts[-1] + 1, target - reach), max(cuts[-1] + 2, target + reach + 1))
            cuts.append(int(near[np.argmax(rows[near] - 1e-3 * abs(near - target))]))
        cuts.append(height)
        parts = [encoded(image[a:b]) for a, b in zip(cuts, cuts[1:])]
        if all(4 * math.ceil(len(part) / 3) <= budget for part in parts):
            return parts


def encoded(image) -> bytes:
    from PIL import Image

    data = io.BytesIO()
    Image.fromarray(image[..., ::-1]).save(data, format=ENCODING[0], quality=QUALITY)
    return data.getvalue()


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
     "picture 1 of a step also carries the step's printed list and says how many pictures the step has, so ask for picture 1 "
     "first, then 2, 3 and so on."),
    ("## Your files", "## Your page"),
    ("You were given the image of your page, its page number, the number of pages in the piece, and where to write your result.",
     "You were given a score_id, your page's number and the number of pages in the piece."),
    ("Read only your page image, the `kit` folder, and images the tool makes from your page; do not read the other pages, and "
     "do not use web search.",
     "Look only at the pictures look_at_page gives of your page; do not look at the other pages, and do not use web search."),
    ("Write the complete transcription, in N1 only (no commentary inside the file), to the file you were told to write. If your "
     "page has no music on it at all (a title page, a page of text), write only the two words `NO MUSIC` to that file and say "
     "so in your reply. Then reply with: whether the tool's staves and bar lines were right, the number of bars you wrote per "
     "system, how many bars the picture shows in each box the tool marked `wide?`, and a short list of the spots you were least "
     "sure of. Before you reply, run the tool's `check` on your file one last time and fix what it reports.",
     "Before you answer, run the check (step check) on your whole transcription one last time and fix what it reports. Your "
     "answer is the complete transcription in N1 and nothing else: no words before or after it. If your page has no music on "
     "it at all (a title page, a page of text), your answer is only the two words `NO MUSIC`."),
    ("# Reading notes with notetool.py", "# Reading notes with look_at_page"),
    ("Do not write your own image code. Follow the steps in order, one image at a time.",
     "Follow the steps in order, one picture at a time."),
    ("    python3 kit/notetool.py layout IMAGE overview.png\n\nView `overview.png`.",
     "    look_at_page: step layout\n\nLook at every picture of the overview (a tall page comes in parts, from the top down)."),
    ("    python3 kit/notetool.py label IMAGE crops --clefs G,F --change 2.2@1450=G,3.2@900=F\n\n`--clefs` names",
     "    look_at_page: step labels, clefs G,F, clef_changes 2.2@1450=G,3.2@900=F\n\n`clefs` names"),
    ("`--change SYSTEM.STAFF@X=CLEF` switches", "`clef_changes` SYSTEM.STAFF@X=CLEF switches"),
    ("The tool writes enlarged crops (`crops/s1_1.png`, …) and prints, for each bar and staff,",
     "The tool gives enlarged crops (`crops/s1_1.png`, …), one picture each, and prints with picture 1, for each bar and staff,"),
    ("View every crop.", "Look at every crop."),
    ("    python3 kit/notetool.py zoom IMAGE X0 X1 Y0 Y1 zoom.png --clef F\n\n",
     "    look_at_page: step zoom, area [X0, X1, Y0, Y1], clef F\n\n"),
    ("run `label` again with `--change`.", "ask for the labels again with `clef_changes`."),
    ("needs its `t:` line (reader.md).", "needs its `t:` line (see The N1 format above)."),
    ("    python3 kit/notetool.py check YOUR_FILE\n\n", "    look_at_page: step check, notes set to everything you have written\n\n"),
)


@cache
def instructions() -> str:
    text = "\n\n".join((KIT / name).read_text() for name in ("reader.md", "tool.md"))
    for kit_route, tool_route in TOOL_ROUTE:
        if text.count(kit_route) != 1:
            raise ValueError(f"the kit's instructions no longer hold, once, {kit_route[:60]!r}")
        text = text.replace(kit_route, tool_route)
    return text


def checked(notes: str) -> str:
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "page.n1")
        with open(path, "w") as file:
            file.write(notes)
        done = subprocess.run([sys.executable, str(KIT / "notetool.py"), "check", path], capture_output=True, text=True,
                              timeout=CHECK_SECONDS)
    return (done.stdout + done.stderr).strip()
