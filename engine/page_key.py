from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from engine import part_writing, text, tint
from engine.overlay import ERROR, INK, LABEL_PAD, LABEL_SIZE, LINE, NUMERAL_SIZE, S, Box, PageLayout
from engine.score import ScoreIndex

PRINT_SIZE = LABEL_SIZE
SCREEN_SIZE = NUMERAL_SIZE
LINE_STEP = 1.5
GAP = 900
BETWEEN = "\u2003"
SAMPLE = 1.6
DESCENT = 0.25

NCT_WORDS = {"PT": "passing tone", "NT": "neighbour tone", "SUS": "suspension", "APP": "appoggiatura", "ET": "escape tone",
             "RET": "retardation", "ANT": "anticipation", "PED": "pedal tone"}
CADENCE_WORDS = {"PAC": "perfect authentic cadence", "IAC": "imperfect authentic cadence", "HC": "half cadence", "DC": "deceptive cadence"}


def fault_words() -> dict[str, str]:
    words: dict[str, list[str]] = {}
    for rule, code in part_writing.LABELS.items():
        words.setdefault(code, []).append(rule.replace("_", " "))
    return {code: " or ".join(names) for code, names in words.items()}


@dataclass
class Entry:
    sample: str
    meaning: str
    noun: str = ""
    codes: list[tuple[str, str]] = field(default_factory=list)
    code_colour: str = INK
    boxed: bool = False


def entries(shown: set[tuple[str, str]], printed: bool) -> list[Entry]:
    found: dict[str, list[str]] = {}
    for kind, code in sorted(shown):
        found.setdefault(kind, []).append(code)
    result = []
    if "cadence" in found:
        result += [Entry("", "", codes=[(code, CADENCE_WORDS[code])], boxed=True) for code in CADENCE_WORDS if code in found["cadence"]]
    if "alternative" in found:
        result.append(Entry("alternative", "another reading a teacher would accept"))
    if "nct" in found:
        result.append(Entry("nct", "", codes=[(code, words) for code, words in NCT_WORDS.items() if code in found["nct"]]))
    if "fault" in found:
        known = fault_words()
        result.append(Entry("fault", "red marks are part-writing faults",
                            codes=[(code, words) for code, words in known.items() if code in found["fault"]], code_colour=ERROR))
    if "region" in found:
        result.append(Entry("region", "a passage named by what it is built on"))
    if "callout" in found:
        result.append(Entry("callout", "explained in the chat" if printed else "see below"))
    if "shaded" in found:
        result.append(Entry("shaded", "may be misread from the PDF; check it against the original"))
    return result


def misread(layouts: list[PageLayout], index: ScoreIndex, bars: list[int]) -> str:
    return may_be_misread(index, tint.bars_on(layouts, index, bars))


def may_be_misread(index: ScoreIndex, bars: list[int]) -> str:
    if not bars:
        return ""
    named = text.listed(bars, lambda bar: index.measure(bar).printed)
    return (f"Bar {named} may have been misread; check it against your own copy." if len(bars) == 1
            else f"Bars {named} may have been misread; check them against your own copy.")


def _pieces(layouts: list[PageLayout], printed: bool, notice: str) -> list[Entry]:
    return [Entry("", notice)] if notice else entries(set().union(*(page.shown for page in layouts)), printed)


def draw(layouts: list[PageLayout], layout: PageLayout, size: float = PRINT_SIZE, foot: float | None = None, notice: str = "") -> bool:
    pieces = _pieces(layouts, foot is not None, notice)
    if not pieces:
        return False
    over = layout.over
    layout.over = ET.SubElement(over, f"{S}g", {"class": "page-key"})
    left = min(system.left for system in layout.systems)
    right = max(system.right for system in layout.systems)
    if foot is None:
        last = layout.systems[-1]
        y = max([box.bottom for box in last.content + last.words] + [last.staff_bottom]) + GAP
    else:
        y = _sheet_bottom(layout) - foot - height(layouts, left, right, size, notice) + size
    pen = _Pen(layout, left, right, y, size)
    _write(pen, pieces)
    layout.over = over
    if foot is None:
        _grow_page(layout, pen.y + size)
    return True


def covered(layout: PageLayout, height: float, foot: float) -> float:
    return layout.systems[-1].bottom() - (_sheet_bottom(layout) - foot - height)


def last_page_with_music(layouts: list[PageLayout]) -> PageLayout:
    return next(layout for layout in reversed(layouts) if layout.systems)


def height(layouts: list[PageLayout], left: float, right: float, size: float = PRINT_SIZE, notice: str = "") -> float:
    pieces = _pieces(layouts, True, notice)
    if not pieces:
        return 0.0
    pen = _Pen(None, left, right, 0.0, size)
    _write(pen, pieces)
    return pen.y + DESCENT * size + size


def _write(pen: _Pen, pieces: list[Entry]) -> None:
    for number, entry in enumerate(pieces):
        if not entry.sample and not entry.codes:
            pen.keep([[("text", word, INK)] for word in entry.meaning.split()])
            continue
        lead = [] if number == 0 else [("text", BETWEEN, INK)]
        if entry.sample:
            head = lead + [("sample", entry.sample, INK)]
            head += [("text", entry.meaning + (":" if entry.codes else ""), INK)] if entry.meaning else []
        else:
            said = f"{entry.noun} = {entry.meaning}" if entry.noun else entry.meaning
            head = lead + ([("text", said + (":" if entry.codes else ""), INK)] if said else [])
        pen.keep([head + _code_piece(entry, 0)] + [_code_piece(entry, position) for position in range(1, len(entry.codes))])


def _code_piece(entry: Entry, position: int) -> list[tuple[str, str, str]]:
    if not entry.codes:
        return []
    code, words = entry.codes[position]
    piece = [("boxed" if entry.boxed else "code", code, entry.code_colour)]
    tail = ("," if position < len(entry.codes) - 1 else "")
    if words:
        piece.append(("text", words + tail, INK))
    elif tail:
        piece[-1] = (piece[-1][0], code + tail, entry.code_colour)
    return piece


class _Pen:
    def __init__(self, layout: PageLayout | None, left: float, right: float, y: float, size: float):
        self.layout, self.left, self.right, self.x, self.y, self.size = layout, left, right, left, y, size

    def keep(self, pieces: list[list[tuple[str, str, str]]]) -> None:
        if len(pieces) > 2:
            pieces = pieces[:-2] + [pieces[-2] + pieces[-1]]
        for piece in pieces:
            self._put(piece)

    def _span(self, parts: list[tuple[str, str, str]]) -> float:
        return sum(self._width(kind, string) for kind, string, _ in parts) + text.width(" ", self.size) * len(parts)

    def _break(self) -> None:
        self.x, self.y = self.left, self.y + LINE_STEP * self.size

    def _put(self, parts: list[tuple[str, str, str]]) -> None:
        if not parts:
            return
        space = text.width(" ", self.size)
        if self.x > self.left and self.x + self._span(parts) > self.right:
            self._break()
            if parts[0] == ("text", BETWEEN, INK):
                parts = parts[1:]
        for kind, string, colour in parts:
            if self.x > self.left:
                self.x += space
            self.x = self._draw(kind, string, colour)

    def _width(self, kind: str, string: str) -> float:
        if kind == "sample":
            return SAMPLE * self.size
        return text.width(string, self.size) + (2 * self._pad if kind == "boxed" else 0)

    @property
    def _pad(self) -> float:
        return LABEL_PAD * self.size / PRINT_SIZE

    def _draw(self, kind: str, string: str, colour: str) -> float:
        layout, x, y, size = self.layout, self.x, self.y, self.size
        if layout is None:
            return x + self._width(kind, string)
        if kind == "sample":
            _sample(layout, string, Box(x, y - size * 0.7, SAMPLE * size, size * 0.8), size)
            return x + SAMPLE * size
        if kind == "boxed":
            width = text.width(string, size) + 2 * self._pad
            layout._add("rect", x=round(x), y=round(y - size * 0.78), width=round(width), height=round(size * 0.98),
                        fill="#ffffff", stroke=INK, stroke_width=LINE)
            layout._text(x + self._pad, y, string, size, fill=colour)
            return x + width
        return layout._text(x, y, string, size, fill=colour).right


def _sample(layout: PageLayout, kind: str, box: Box, size: float) -> None:
    scale = size / PRINT_SIZE
    x0, x1, top, bottom, mid = box.x + 30 * scale, box.right - 30 * scale, box.y, box.bottom, box.cy
    if kind == "region":
        layout._add("path", d=f"M{x0:.0f},{bottom:.0f} L{x0:.0f},{mid:.0f} L{x1:.0f},{mid:.0f} L{x1:.0f},{bottom:.0f}",
                    fill="none", stroke=INK, stroke_width=LINE, stroke_linejoin="round", stroke_dasharray="110 70")
    elif kind == "alternative":
        layout._add("path", d=f"M{x0:.0f},{top:.0f} L{x0:.0f},{mid:.0f} L{x1:.0f},{mid:.0f} L{x1:.0f},{top:.0f}",
                    fill="none", stroke=INK, stroke_width=LINE * 2, stroke_linejoin="round", stroke_dasharray="1 70", stroke_linecap="round")
    elif kind == "nct":
        layout._add("ellipse", cx=round(box.cx), cy=round(mid), rx=round(150 * scale), ry=round(120 * scale), fill="none", stroke=INK, stroke_width=LINE)
    elif kind == "fault":
        layout._add("ellipse", cx=round(box.cx), cy=round(mid), rx=round(150 * scale), ry=round(120 * scale), fill="none", stroke=ERROR, stroke_width=30)
    elif kind == "callout":
        layout._add("circle", cx=round(box.cx), cy=round(mid), r=round(170 * scale), fill=INK)
        layout._text(box.cx, mid + size * 0.3, "1", size * 0.9, bold=True, fill="#ffffff", anchor="middle")
    elif kind == "shaded":
        layout._add("rect", x=round(x0), y=round(top), width=round(x1 - x0), height=round(bottom - top),
                    fill=tint.FLAG_BAR, fill_opacity=tint.FLAG_OPACITY)


def _sheet(layout: PageLayout) -> tuple[ET.Element, float, tuple[float, float, float, float]]:
    inner = layout.root.find(f"{S}svg")
    top = float(re.search(r"translate\([-\d.]+,\s*([-\d.]+)", layout.canvas.get("transform")).group(1))
    return inner, top, tuple(map(float, inner.get("viewBox").split()))


def _sheet_bottom(layout: PageLayout) -> float:
    _, top, (_, _, _, h) = _sheet(layout)
    return h - top


def _grow_page(layout: PageLayout, bottom: float) -> None:
    inner, top, (x, y, w, h) = _sheet(layout)
    needed = top + bottom + 400
    if needed <= h:
        return
    ox, oy, ow, oh = map(float, layout.root.get("viewBox").split())
    inner.set("viewBox", f"{x:g} {y:g} {w:g} {needed:g}")
    layout.root.set("viewBox", f"{ox:g} {oy:g} {ow:g} {oh * needed / h:g}")
