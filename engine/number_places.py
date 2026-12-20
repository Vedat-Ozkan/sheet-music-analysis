from __future__ import annotations

import json
import logging
import math
import re
import sys
from itertools import zip_longest

import cv2
import numpy as np

NUMBER = re.compile(r"[1-9]\d{0,3}")
LEFT_OF_THE_SYSTEM, RIGHT_OF_ITS_START, PICTURE_TO_THE_RIGHT = 14, 2.5, 9
ABOVE, BELOW, CLEAR_OF_THE_STAFF = 7, 5, 0.3
SPACE_IN_PICTURE = 28
CERTAIN_ENOUGH = 0.8
DPI = 300
UPRIGHT_AND_NOT_ENLARGED = {"Global.use_cls": False, "Det.limit_type": "max", "Det.limit_side_len": 960}
_reader = None


def _text_reader():
    global _reader
    if _reader is None:
        from rapidocr import RapidOCR

        logging.disable(logging.CRITICAL)
        _reader = RapidOCR(params=UPRIGHT_AND_NOT_ENLARGED)
    return _reader


def _bands(top: float, bottom: float, space: float, next_top: float) -> list[tuple[float, float]]:
    return [(top - ABOVE * space, top - CLEAR_OF_THE_STAFF * space),
            (bottom + CLEAR_OF_THE_STAFF * space, min(bottom + BELOW * space, (bottom + next_top) / 2))]


def _only_number(texts: list[tuple[float, str]]) -> int | None:
    numbers = [text for at, text in texts if -LEFT_OF_THE_SYSTEM <= at <= RIGHT_OF_ITS_START and NUMBER.fullmatch(text)]
    return int(numbers[0]) if len(numbers) == 1 else None


def number_in_picture(image: np.ndarray, left: float, top: float, bottom: float, space: float, next_top: float) -> int | None:
    start = max(0, int(left - (LEFT_OF_THE_SYSTEM + 1) * space))
    for upper, lower in _bands(top, bottom, space, next_top):
        piece = image[max(0, int(upper)):max(0, int(lower)), start:int(left + PICTURE_TO_THE_RIGHT * space)]
        if min(piece.shape[:2]) < space:
            continue
        scale = SPACE_IN_PICTURE / space
        found = _text_reader()(cv2.resize(piece, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC))
        texts = [((float(box[:, 0].min()) / scale + start - left) / space, text.strip())
                 for box, text, certain in zip(found.boxes, found.txts, found.scores) if certain >= CERTAIN_ENOUGH] if found.txts else []
        if number := _only_number(texts):
            return number
    return None


def _number_in_text(characters: list[tuple[str, float, float, float]], left: float, top: float, bottom: float, space: float,
                    next_top: float) -> int | None:
    for upper, lower in _bands(top, bottom, space, next_top):
        words, end, line = [], -math.inf, None
        for character, start, finish, middle in characters:
            if not upper <= middle <= lower:
                continue
            if words and start - end < space / 2 and abs(middle - line) < space / 2:
                words[-1][1] += character
            else:
                words.append([(start - left) / space, character])
            end, line = finish, middle
        if number := _only_number([(at, text) for at, text in words]):
            return number
    return None


def _characters(page) -> list[tuple[str, float, float, float]]:
    text, height, scale = page.get_textpage(), page.get_height(), DPI / 72
    found = []
    for position in range(text.count_chars()):
        character = text.get_text_range(position, 1)
        if character.strip():
            left, bottom, right, top = text.get_charbox(position)
            found.append((character, left * scale, right * scale, (height - (top + bottom) / 2) * scale))
    return found


def numbers_on_pages(source: str, systems: list[dict]) -> list[int | None]:
    import pypdfium2

    pages, characters, pictures, found = pypdfium2.PdfDocument(source), {}, {}, []
    places = [(system["left"], system["top"], system["bottom"], system["space"],
               following["top"] if following and following["page"] == system["page"] else math.inf)
              for system, following in zip_longest(systems, systems[1:])]
    for system, place in zip(systems, places):
        number = system["page"]
        if number not in characters:
            characters[number] = _characters(pages[number - 1])
        found.append(_number_in_text(characters[number], *place))
    if any(found):
        return found
    try:
        _text_reader()
    except ImportError:
        return found
    for position, system in enumerate(systems):
        number = system["page"]
        if number not in pictures:
            pictures.clear()
            picture = pages[number - 1].render(scale=DPI / 72).to_numpy()
            pictures[number] = cv2.cvtColor(picture, cv2.COLOR_GRAY2BGR) if picture.shape[2] == 1 else picture[:, :, :3]
        found[position] = number_in_picture(pictures[number], *places[position])
    return found


if __name__ == "__main__":
    print(json.dumps(numbers_on_pages(sys.argv[1], json.load(sys.stdin))))
