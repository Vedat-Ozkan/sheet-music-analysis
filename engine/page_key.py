from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from typing import NamedTuple

from engine import notation, part_writing, text, tint
from engine.overlay import ERROR, INK, LABEL_PAD, LABEL_SIZE, LINE, NUMERAL_SIZE, REPEATED, S, Box, PageLayout
from engine.score import ScoreIndex, read_key

PRINT_SIZE = LABEL_SIZE
SMALLEST_SIZE = 280
SCREEN_SIZE = NUMERAL_SIZE
LINE_STEP = 1.3
GAP = 900
BETWEEN = 1.1
SAMPLE = 1.6
DESCENT = 0.25

NCT_WORDS = {"PT": "passes between two chord notes", "NT": "steps away and back", "SUS": "is held over, then steps down",
             "APP": "clashes first, then steps into the chord", "ET": "steps away, then jumps", "RET": "is held over, then steps up",
             "ANT": "comes before its chord", "PED": "stays while the chords change"}
CADENCE_WORDS = {
    **dict.fromkeys(("PAC", "PERFECT", "PERFECT AUTHENTIC"), "a full close"),
    **dict.fromkeys(("IAC", "IMPERFECT AUTHENTIC"), "a close that still sounds a little open"),
    **dict.fromkeys(("HC", "HALF", "IMPERFECT"), "a pause, like a comma"),
    **dict.fromkeys(("DC", "DECEPTIVE", "INTERRUPTED"), "a turn to an unexpected chord"),
    **dict.fromkeys(("PC", "PLAGAL"), "a soft close, as in Amen"),
    **dict.fromkeys(("EC", "EVADED"), "a close that is put off")}
FAULT_WORDS = {"parallel_fifths": "two parts move together a 5th apart", "parallel_octaves": "two parts move together an octave apart",
               "direct_fifths": "two parts move the same way onto a 5th", "direct_octaves": "two parts move the same way onto an octave",
               "voice_crossing": "two parts cross", "voice_overlap": "a part moves past the last note of its neighbour",
               "spacing": "two parts are too far apart", "range": "too high or too low for the voice",
               "doubled_leading_tone": "the note just below home is there twice",
               "unresolved_seventh": "a note does not go where it is pulled", "unresolved_leading_tone": "a note does not go where it is pulled"}
FUNCTION_WORDS = {"tonic": "home", "pre-dom.": "moving away from home", "dominant": "tension that wants to go home"}
DEGREES = {"I": "1st", "II": "2nd", "III": "3rd", "IV": "4th", "V": "5th", "VI": "6th", "VII": "7th"}
NEW_KEYS = 3
CHORD_SYMBOL = re.compile(r"[A-G][b#]{0,2}(?:$|[^A-Za-z]|[Mm]|dim|aug|sus|add)")
LOWEST = {"b": "2nd", "c": "3rd", "d": "4th"}
TENSE = {"°": "a narrow, tense chord", "ø": "a tense chord", "+": "a wide, tense chord"}
MOVED = {"♭": "built on a lowered note", "♯": "built on a raised note"}


class Sign(NamedTuple):
    kind: str
    string: str = ""
    colour: str = INK
    key: str | None = None
    style: str = "current"


Item = list[Sign]


def fault_words() -> dict[str, str]:
    return {code: FAULT_WORDS[rule] for rule, code in part_writing.LABELS.items()}


def _said(words: str) -> Item:
    return [Sign("text", word) for word in words.split()]


def _bold(words: str) -> Item:
    return [Sign("bold", word) for word in words.split()]


def _named(name: str, words: str, kind: str = "bold", colour: str = INK) -> Item:
    return [Sign(kind, name, colour), *_said(words)]


def _listed(kind: str, intro: str, codes: Sequence[tuple[str, str]] = (), colour: str = INK) -> Item:
    item = [Sign(kind)] + _said(intro + (":" if codes else ""))
    for number, (code, words) in enumerate(codes):
        item += _named(code, words + ("," if number < len(codes) - 1 else ""), colour=colour)
    return item


def _keys_and_chords(layouts: list[PageLayout]) -> tuple[list[str], list[tuple[str, str | None]]]:
    keys, chords = [], []
    for label in (label for layout in layouts for label, _ in layout.harmony_labels):
        if label.endswith(":"):
            keys.append(label[:-1])
        elif not text.CONTINUATION.match(label):
            chords.append((label, keys[-1] if keys else None))
    return keys, chords


def _home(key: str) -> str:
    return f"home is {text.pretty_key(key[0].upper() + key[1:])} {'minor' if key[0].islower() else 'major'}"


def _key_letters(keys: list[str], from_the_start: bool) -> list[Item]:
    named = list(dict.fromkeys(name for name in map(read_key, keys) if name))
    if not named:
        return [_named(f"{keys[0]}:", "the key")] if keys else []
    return [_named(f"{text.pretty_key(key)}:", f"the key: {_home(key)}" if from_the_start and key == named[0] else _home(key).replace("is", "is now", 1))
            for key in named[:1 + NEW_KEYS]]


def _in_order(roots: set[str]) -> list[str]:
    usual = sorted(roots, key=lambda root: "I V IV VI II III VII".split().index(root.upper()))
    return sorted(usual[:3], key=lambda root: list(DEGREES).index(root.upper()))


def _root(part: re.Match) -> str:
    return part["accidental"].translate(text.SYMBOLS) + part["root"]


def _chords(chords: list[tuple[str, str | None]], style: str) -> list[Item]:
    read = [(label, key, [text.NUMERAL.fullmatch(part) for part in notation._parts(label)[0]]) for label, key in chords]
    symbols = [label for label, _, parts in read if not all(parts) and CHORD_SYMBOL.match(label)]
    read = sorted(((label, key, parts) for label, key, parts in read if all(parts)), key=lambda chord: len(chord[2]))
    parts = [part for *_, parts in read for part in parts]
    roman = [part for part in parts if part["root"].upper() in DEGREES]
    degrees = {part["root"] for part in roman}
    minor = {part["root"] for part in roman if part["root"].islower() and not part["quality"]}
    items = []
    if degrees:
        shown = _in_order({root for root in degrees if root.isupper()} or degrees)
        said = f"the chord on the {', '.join(DEGREES[root.upper()] for root in shown)} note of the key"
        if minor:
            said += f"; small letters ({', '.join(_in_order(minor)[:2])}) are minor chords"
        items.append(_named(", ".join(shown), said))

    def example(fits) -> list[Sign]:
        return next(([Sign("numeral", label.partition(" ")[0], key=key, style=style)] for label, key, parts in read if fits(parts)), [])

    if style == "abrsm":
        letters = {(label, key): re.findall(r"[bcd](?=/|$)", notation.abrsm(label.partition(" ")[0], key)) for label, key, _ in read}
        if used := sorted(set().union(*letters.values())):
            items.append(_named(", ".join(used), f"at the end: the chord’s {', '.join(LOWEST[letter] for letter in used)} note is the lowest"))
        if seventh := example(lambda parts: any(part["figures"] in ("7", "65", "43", "42", "2") for part in parts)):
            items.append(seventh + _said("with a 7 the chord has one more note"))
    else:
        figures = {(label, key): [chunk.text for chunk in notation.numeral(label.partition(" ")[0], key, style, PRINT_SIZE)[0] if re.search(r"\d", chunk.text)]
                   for label, key, _ in read}
        if figured := min((chord for chord in figures if figures[chord]), key=lambda chord: len(figures[chord]), default=None):
            items.append([Sign("numeral", figured[0].partition(" ")[0], key=figured[1], style=style)]
                         + _said("small numbers count note names up from the lowest note"))
        if altered := sorted(set(re.findall(r"[♭♯♮](?=\d)", " ".join(sum(figures.values(), []))))):
            items.append(_named(", ".join(altered), "before a number: the note it counts has that sign"))
    if applied := next((parts for *_, parts in read if len(parts) == 2), None):
        own, borrowed = map(_root, applied)
        items.append(_named(f"{own}/{borrowed}", f"{own}, as if {borrowed} were home"))
    signs = {text.QUALITIES.get(part["quality"]) for part in roman}
    items += [_named(sign, words) for sign, words in TENSE.items() if sign in signs]
    for sign, words in MOVED.items():
        if moved := next((name for name in map(_root, roman) if sign in name), None):
            items.append(_named(moved, words))
    roots = {part["root"] for part in parts}
    if sixths := [root for root in ("It", "Fr", "Ger") if root in roots]:
        items.append(_named(", ".join(sixths), "a tense chord that leads to V"))
    if "N" in roots:
        items.append(_named("♭II" if style == "abrsm" else "N", "the chord on the lowered 2nd note"))
    if symbols:
        items.append(_named(text.with_signs(min(symbols, key=len)), "a chord built on the note of that name"))
    if common := next((label for label, _ in chords if label.startswith("CT")), None):
        items.append([Sign("numeral", common.partition(" ")[0], style=style), *_said("a tense chord sharing a note with the next")])
    return items


def entries(layouts: list[PageLayout], printed: bool) -> list[list[Item]]:
    shown: dict[str, set[str]] = {}
    for kind, code in set().union(*(layout.shown for layout in layouts)):
        shown.setdefault(kind, set()).add(code)
    groups = []
    keys, chords = _keys_and_chords(layouts)
    groups += [_key_letters(keys, not chords or chords[0][1] is not None), _chords(chords, layouts[0].style)]
    if "repeated" in shown:
        groups.append([_named("(…)", "the chord from the line before still sounds", "text", REPEATED)])
    groups.append([_named(name, words) for name, words in FUNCTION_WORDS.items() if name in shown.get("function", ())])
    if letters := sorted(shown.get("letter", ())):
        said = "the sections; same letter, same music" if len(letters) > 1 else "a section; if the letter returns, so does the music"
        if marked := [letter for letter in letters if len(letter) > 1]:
            said += f"; {marked[0]}: changed"
        groups.append([_named(", ".join([letter for letter in letters if len(letter) == 1][:3] or letters[:1]), said)])
    if "phrase" in shown:
        groups.append([_listed("phrase", "one musical sentence or section")])
    if "cadence" in shown:
        groups.append([_named(text.with_signs(label), CADENCE_WORDS.get(label.upper().removesuffix(" CADENCE"), "a kind of close"), "boxed")
                       for label in sorted(shown["cadence"])])
    if "nct" in shown:
        groups.append([_listed("nct", "a note that does not belong to the chord", [(code, words) for code, words in NCT_WORDS.items() if code in shown["nct"]])])
    if "arrow" in shown:
        groups.append([_listed("arrow", "a note that leads to the next one")])
    if "region" in shown:
        held = [("pedal", "one note goes on while the chords change")] if any("pedal" in label for label in shown["region"]) else []
        groups.append([_listed("region", "a passage with its name above", held)])
    if "alternative" in shown:
        said = "another good way to hear these chords"
        if other := sorted(set(filter(None, map(read_key, shown.get("other key", ())))) - set(map(read_key, keys))):
            said += "; " + ", ".join(f"{text.pretty_key(key)}: {_home(key)}" for key in other)
        groups.append([_listed("alternative", said)])
    if "fault" in shown:
        groups.append([_listed("fault", "red: a rule for writing in parts is broken",
                               [(code, words) for code, words in fault_words().items() if code in shown["fault"]], colour=ERROR)])
    groups = [group for group in groups if group]
    if "callout" in shown:
        number = min(shown["callout"], key=int)
        page = next(page for page, layout in enumerate(layouts, 1) if ("callout", number) in layout.shown)
        begin = "Begin here" + (f", on page {page}" if page > 1 else "")
        groups.insert(0, [[Sign("callout", number)] + _bold(f"{begin}: each number is explained in {'the chat' if printed else 'the text below'}.")])
    elif groups:
        groups.insert(0, [_bold("Begin here: what the signs mean.")])
    if "shaded" in shown:
        groups.append([_listed("shaded", "may be misread from the PDF; check it against the original")])
    return groups


def misread(layouts: list[PageLayout], index: ScoreIndex, bars: list[int]) -> str:
    return may_be_misread(index, tint.bars_on(layouts, index, bars))


def may_be_misread(index: ScoreIndex, bars: list[int]) -> str:
    if not bars:
        return ""
    named = text.listed(bars, lambda bar: index.measure(bar).printed)
    return (f"Bar {named} may have been misread; check it against your own copy." if len(bars) == 1
            else f"Bars {named} may have been misread; check them against your own copy.")


def _groups(layouts: list[PageLayout], printed: bool, notice: str) -> list[list[Item]]:
    return [[_said(notice)]] if notice else entries(layouts, printed)


def draw(layouts: list[PageLayout], layout: PageLayout, size: float = PRINT_SIZE, foot: float | None = None, notice: str = "") -> bool:
    groups = _groups(layouts, foot is not None, notice)
    if not groups:
        return False
    over = layout.over
    for earlier in over.findall(f"{S}g[@class='page-key']"):
        over.remove(earlier)
    layout.over = ET.SubElement(over, f"{S}g", {"class": "page-key"})
    left, right = edges(layout)
    if foot is None:
        last = layout.systems[-1]
        y = max([box.bottom for box in last.content + last.words] + [last.staff_bottom]) + GAP
    else:
        y = _sheet_bottom(layout) - foot - height(layouts, left, right, size, notice) + size
    pen = _Pen(layout, left, right, y, size)
    pen.write(groups)
    layout.over = over
    if foot is None:
        _grow_page(layout, pen.y + size)
    return True


def covered(layout: PageLayout, height: float, foot: float) -> float:
    return layout.systems[-1].bottom() - (_sheet_bottom(layout) - foot - height)


def largest_size(layouts: list[PageLayout], layout: PageLayout, foot: float, notice: str = "") -> float:
    left, right = edges(layout)
    return next((size for size in range(PRINT_SIZE, SMALLEST_SIZE, -10) if covered(layout, height(layouts, left, right, size, notice), foot) <= 0), SMALLEST_SIZE)


def edges(layout: PageLayout) -> tuple[float, float]:
    return min(system.left for system in layout.systems), max(system.right for system in layout.systems)


def first_page_with_music(layouts: list[PageLayout]) -> PageLayout:
    return next(layout for layout in layouts if layout.systems)


def height(layouts: list[PageLayout], left: float, right: float, size: float = SMALLEST_SIZE, notice: str = "") -> float:
    groups = _groups(layouts, True, notice)
    if not groups:
        return 0.0
    pen = _Pen(None, left, right, 0.0, size)
    pen.write(groups)
    return pen.y + DESCENT * size + size


class _Pen:
    def __init__(self, layout: PageLayout | None, left: float, right: float, y: float, size: float):
        self.layout, self.left, self.right, self.x, self.y, self.size = layout, left, right, left, y, size

    def write(self, groups: list[list[Item]]) -> None:
        between = BETWEEN * self.size
        for group in groups:
            whole = sum(self._span(item) for item in group) + between * (len(group) - 1)
            if self.x > self.left and self.x + between + whole > self.right:
                self._break()
            for item in group:
                self.x += between if self.x > self.left else 0
                start = 0
                while start < len(item):
                    stop = next((n for n in range(start, len(item)) if item[n].kind == "text"), len(item) - 1) + 1
                    self._put(item[start:stop])
                    start = stop

    def _span(self, signs: Item) -> float:
        return sum(self._width(sign) for sign in signs) + text.width(" ", self.size) * (len(signs) - 1)

    def _break(self) -> None:
        self.x, self.y = self.left, self.y + LINE_STEP * self.size

    def _put(self, signs: Item) -> None:
        if self.x > self.left and self.x + self._span(signs) > self.right:
            self._break()
        for sign in signs:
            self._draw(sign)
            self.x += self._width(sign) + text.width(" ", self.size)

    def _width(self, sign: Sign) -> float:
        if sign.kind == "numeral":
            return self._numeral(sign)[1]
        if sign.kind in ("text", "bold", "boxed"):
            letters = sum(text.width(letter, self.size, sign.kind == "bold") for letter in sign.string)
            return letters + (2 * self._pad if sign.kind == "boxed" else 0)
        return SAMPLE * self.size

    def _numeral(self, sign: Sign) -> tuple[list[text.Chunk], float]:
        return notation.numeral(sign.string, sign.key, sign.style, self.size)

    @property
    def _pad(self) -> float:
        return LABEL_PAD * self.size / PRINT_SIZE

    def _draw(self, sign: Sign) -> None:
        layout, x, y, size = self.layout, self.x, self.y, self.size
        if layout is None:
            return
        if sign.kind == "numeral":
            for chunk in self._numeral(sign)[0]:
                layout._text(x + chunk.dx, y + chunk.dy, chunk.text, chunk.size)
        elif sign.kind == "boxed":
            layout._add("rect", x=round(x), y=round(y - size * 0.78), width=round(self._width(sign)), height=round(size * 0.98),
                        fill="#ffffff", stroke=INK, stroke_width=LINE)
            layout._text(x + self._pad, y, sign.string, size)
        elif sign.kind in ("text", "bold"):
            layout._text(x, y, sign.string, size, bold=sign.kind == "bold", fill=sign.colour)
        else:
            _sample(layout, sign, Box(x, y - size * 0.7, SAMPLE * size, size * 0.8), size)


def _sample(layout: PageLayout, sign: Sign, box: Box, size: float) -> None:
    kind = sign.kind
    scale = size / PRINT_SIZE
    x0, x1, top, bottom, mid = box.x + 30 * scale, box.right - 30 * scale, box.y, box.bottom, box.cy
    if kind == "phrase":
        layout._add("path", d=f"M{x0:.0f},{bottom:.0f} L{x0:.0f},{mid:.0f} L{x1:.0f},{mid:.0f} L{x1:.0f},{bottom:.0f}",
                    fill="none", stroke=INK, stroke_width=LINE, stroke_linejoin="round")
    elif kind == "arrow":
        rise = (x1 - x0) * 0.2
        layout._stroke_bow(((x0, bottom), (x0 + rise, top - rise), (x1 - rise, top - rise), (x1, bottom)), head=True)
    elif kind == "region":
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
        layout._text(box.cx, mid + size * 0.3, sign.string, size * 0.9, bold=True, fill="#ffffff", anchor="middle")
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
