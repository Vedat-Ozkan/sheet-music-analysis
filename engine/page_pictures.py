from __future__ import annotations

import contextlib
import io
import itertools
import json
import math
import os
import re
import tempfile
from argparse import Namespace

STEPS = ("layout", "labels", "zoom")
ENCODING = ("WEBP", "image/webp")
QUALITY = 60
PAGE = "page.png"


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
