from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Collection

UNSEEN = '<note visible="false" type="keeps-its-staff" />'
BAR = re.compile(r'<measure\b[^>]*?xml:id="([^"]+)".*?</measure>', re.S)
STAFF = re.compile(r'<staff\b[^>]*?\bn="(\d+)"[^>]*>.*?</staff>', re.S)
STAFF_DEF = re.compile(r'<staffDef\b[^>]*?\bn="(\d+)"(?:[^>]*/>|.*?</staffDef>)', re.S)
BRACED = re.compile(r'(<staffGrp\b[^>]*>)((?:(?!</?staffGrp\b).)*?)(<grpSym\b[^>]*symbol="brace"[^>]*/>)((?:(?!</?staffGrp\b).)*)(</staffGrp>)', re.S)
INSTRUMENT = re.compile(r"<instrDef\b[^>]*/>")
SIGN = re.compile(r'<\w+\b[^>]*\sstaff="([\d ]+)"[^>]*>')
WORDS = re.compile(r'<dir\b[^>]*\sstaff="([\d ]+)"[^>]*>')
HEADING = re.compile(r'(<tempo\b(?![^>]*analysis-room)[^>]*\sstaff=")(\d+)(".*?</tempo>)', re.S)
LETTER = re.compile(r'<reh\b(?![^>]*\ststamp=)[^>]*\sstaff="(\d+)".*?</reh>', re.S)
LAST_BAR = re.compile(r'\ststamp2="(\d+)m')


def hidden_in_the_file(musicxml: str) -> set[int]:
    if "staff-details" not in musicxml or not re.search(r"""print-object=["']no""", musicxml):
        return set()
    hidden, above = set(), 0
    for part in ET.fromstring(musicxml).findall("part"):
        staves = max([int(count.text) for count in part.iter("staves") if (count.text or "").isdecimal()], default=1)
        marked = [details.get("number", "") for details in part.iter("staff-details") if details.get("print-object") == "no"]
        hidden |= {above + staff for number in marked for staff in ([int(number)] if number.isdecimal() else range(1, staves + 1))}
        above += staves
    return hidden


def left_out(toolkit, mei: str, musicxml: str) -> tuple[str, set[int]]:
    hidden = set() if 'optimize="true"' in mei else hidden_in_the_file(musicxml)
    if not hidden:
        return mei, hidden
    toolkit.setOptions({"condenseFirstPage": True})
    mei = re.sub(r"<scoreDef\b", '<scoreDef optimize="true"', mei, count=1)
    return BRACED.sub(lambda group: _brace_round_the_others(group, hidden), mei), hidden


def used_staves(mei: str, hidden: Collection[int]) -> dict[str, set[int]]:
    bars = list(BAR.finditer(mei))
    drawn = [{int(staff[1]): "<note" in staff[0] for staff in STAFF.finditer(bar[0])} for bar in bars]
    used = [{staff for staff, sounds in staves.items() if sounds or staff not in hidden} for staves in drawn]
    for number, bar in enumerate(bars if hidden else []):
        for sign in SIGN.finditer(bar[0]):
            length = int(last[1]) if (last := LAST_BAR.search(sign[0])) else 0
            for covered in range(number, min(number + length + 1, len(bars))):
                used[covered] |= drawn[covered].keys() & set(map(int, sign[1].split()))
    return {bar[1]: staves or set(all_staves) for bar, staves, all_staves in zip(bars, used, drawn)}


def staves_with_words(mei: str) -> dict[str, set[int]]:
    return {bar[1]: {int(staff) for words in WORDS.findall(bar[0]) for staff in words.split()} for bar in BAR.finditer(mei)}


def staves_with_words_or_headings(mei: str) -> dict[str, set[int]]:
    words = staves_with_words(mei)
    return {bar[1]: words[bar[1]] | {int(staff) for _, staff, _ in HEADING.findall(bar[0])} for bar in BAR.finditer(mei)}


def keep(mei: str, used: dict[str, set[int]]) -> str:
    def kept(staff: re.Match, of_bar: set[int]) -> str:
        silent = int(staff[1]) in of_bar and "<note" not in staff[0]
        return staff[0].replace("</layer>", UNSEEN + "</layer>", 1) if silent else staff[0]

    return BAR.sub(lambda bar: STAFF.sub(lambda staff: kept(staff, used[bar[1]]), bar[0]), mei)


def add_to_bar(mei: str, id: str, sign: str) -> str:
    end = mei.index("</measure>", mei.index(f'xml:id="{id}"'))
    return mei[:end] + sign + mei[end:]


def marks_on_drawn_staves(mei: str) -> str:
    if 'optimize="true"' not in mei:
        return mei
    braces = [set(STAFF_DEF.findall(group[4])) for group in BRACED.finditer(mei)]

    def of_line(number: int, line: str) -> str:
        playing = {staff[1] for staff in STAFF.finditer(line) if "<note" in staff[0]}
        first, *others = line.split("</measure>")
        bars = [_letters_of_a_bar(first, playing, ""), *(_letters_of_a_bar(bar, playing, ' tstamp="1"') for bar in others)]
        if number and playing:
            drawn = playing.union(*(brace for brace in braces if brace & playing))
            bars = [_headings_of_a_bar(bar, drawn) for bar in bars]
        return "</measure>".join(bars)

    return "".join(of_line(number, line) for number, line in enumerate(re.split(r"(?=<sb\b)", mei)))


def _headings_of_a_bar(bar: str, drawn: set[str]) -> str:
    shown = {_text(heading[0]) for heading in HEADING.finditer(bar) if heading[2] in drawn}

    def on_the_top_staff(heading: re.Match) -> str:
        if heading[2] in drawn:
            return heading[0]
        repeated = _text(heading[0]) in shown
        shown.add(_text(heading[0]))
        return "" if repeated else heading[1] + min(drawn, key=int) + heading[3]

    return HEADING.sub(on_the_top_staff, bar)


def _text(mark: str) -> str:
    return re.sub(r"<[^>]*>|\s", "", mark)


def _letters_of_a_bar(bar: str, playing: set[str], place: str) -> str:
    drawn = set()

    def on_the_top_staff(letter: re.Match) -> str:
        text = _text(letter[0])
        repeated = text in drawn
        drawn.add(text)
        return letter[0] if letter[1] in playing else "" if repeated else letter[0].replace("<reh", f"<reh{place}", 1)

    return LETTER.sub(on_the_top_staff, bar)


def _brace_round_the_others(group: re.Match, hidden: Collection[int]) -> str:
    staves = list(STAFF_DEF.finditer(group[4]))
    others = [staff for staff in staves if int(staff[1]) not in hidden]
    if not others or len(others) == len(staves):
        return group[0]
    first, last = others[0], others[-1]
    inner = group[4][first.start():last.end()]
    if len(STAFF_DEF.findall(inner)) > len(others):
        return group[0]
    before = group[2] + group[3] + group[4][:first.start()]
    instrument = "".join(INSTRUMENT.findall(before))
    return f'{group[1]}{INSTRUMENT.sub("", before)}<staffGrp bar.thru="true">{instrument}{inner}</staffGrp>{group[4][last.end():]}{group[5]}'
