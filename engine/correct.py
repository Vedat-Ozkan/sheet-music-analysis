from __future__ import annotations

import copy
import math
import re
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import accumulate

from music21.duration import Duration

from engine import notes, tint
from engine.absent_bars import fill_absent_bars
from engine.bar_writer import Correction, CorrectionError, Group, Voices, write_bars
from engine.beams import beam_anew
from engine.clefs import undo_percussion_clefs_over_sharps_and_flats
from engine.file_numbers import settle_numbers
from engine.lengths import WRITTEN
from engine.midi_score import MADE_FROM_MIDI, without_assumed_meter
from engine.octave_lines import reach_over_every_note
from engine.overlay import Box, PageLayout
from engine.part_metres import filled_length
from engine.performance import marked_index
from engine.read_pdf import ASSUMED_PICKUP, GUESSED_METRE, guessed_times, has_fact, without_fact
from engine.render import Engraving, load_toolkit, musicxml_text, page_in_columns, score_index, select_passage
from engine.score import PITCH, Measure, ScoreIndex, musicxml_unit, parse_meter
from kit import note_rules


class NotCorrectable(CorrectionError):
    def __init__(self, message: str):
        super().__init__(message, "score")


class CorrectionFault(Exception):
    pass


MADE_FROM_NOTES = "built-from-note-lists"
BEFORE_TIME = {"footnote", "level", "divisions", "key"}
IN_THE_FILE = "note-in-the-file-"
ENDS_IN_A_NUMBER = re.compile(r"\b(?:\d+|[ivx]+)$")
FIFTHS = re.compile(r"(-?)([1-7])([#b]?)")
CHORD_WITH_SPACES = re.compile(r"(?<=\S) *\+ *(?=[A-G])")
STAFF_LABEL = re.compile(r"(\d+)(\.\d+w?:.*)")
SIGNATURES = ("ts=", "ks=")
PART_IN_THE_FIRST_LINE = re.compile(r"\spart=(\S.*?)(?=\s+\w+=|\s*$)")
PARTS_HANDED_OUT_TOGETHER = 4
BARS_HANDED_OUT_TOGETHER = 4
BAR_ON_A_LINE = re.compile(r"\bm(\d+[a-z]*)\b", re.I)
SIGN_BEFORE_A_BAR = re.compile(r"(=[^\s,]*)[\s,]+(?=m\d)", re.I)
ONLY_BARS = re.compile(r"m\d+[a-z]*|\w+=\S*", re.I)


@contextmanager
def _refusals() -> Iterator[None]:
    try:
        yield
    except CorrectionError:
        raise
    except ZeroDivisionError as error:
        raise CorrectionError("Use a positive meter denominator, e.g. ts=4/4", "meter") from error
    except ValueError as error:
        raise CorrectionError(str(error), getattr(error, "kind", "notation")) from error


def _read(score: bytes, part: str | None):
    root = ET.fromstring(musicxml_text(score))
    if root.tag != "score-partwise":
        raise NotCorrectable("its file is not laid out part by part, which corrections cannot handle yet")
    settle_numbers(root)
    undo_percussion_clefs_over_sharps_and_flats(root)
    fill_absent_bars(root)
    parts = root.findall("part")
    _refuse_parts_of_different_length(parts)
    selected = _part_named(root, part)
    isolated = copy.deepcopy(root)
    for p in isolated.findall("part"):
        if p.get("id") != selected.get("id"):
            isolated.remove(p)
    _drop_absent_parts(isolated.find("part-list"), selected.get("id"))
    for place, note in enumerate(isolated.iter("note")):
        note.set("id", f"{IN_THE_FILE}{place}")
    _give_silent_half_bars_their_length(isolated.find("part"))
    index = score_index(ET.tostring(isolated))
    bars = selected.findall("measure")
    if [s.index for m in index.measures for s in m.segments] != list(range(1, len(bars) + 1)):
        raise CorrectionFault("XML measures cannot be mapped to indexed segments")
    if len(parts) > 1 and _has_an_upbeat_or_bars_in_pieces(parts):
        index.name_bars_as_in(score_index(score))
    if selected.find(".//transpose") is not None:
        raise NotCorrectable("corrections of parts written for a transposing instrument are not supported yet")
    return root, selected, index


def _part_named(root: ET.Element, part: str | None) -> ET.Element:
    parts = root.findall("part")
    names = _part_names(root)
    choices = ", ".join(f"{p.get('id')} {names.get(p.get('id'), '')}".strip() for p in parts)
    if len(parts) == 1:
        return parts[0]
    if part is None:
        raise CorrectionError(f"Choose a part for this score with multiple parts: {choices}", "part")
    found = _parts_called(root, part)
    if len(found) != 1:
        raise CorrectionError(f"Part {part!r} {'is the name of several parts' if found else 'does not exist'}; choose one of: {choices}", "part")
    return found[0]


def _part_names(root: ET.Element) -> dict[str, str]:
    return {sp.get("id"): " ".join(sp.findtext("part-name", "").split()) for sp in root.iter("score-part")}


def _parts_called(root: ET.Element, part: str) -> list[ET.Element]:
    asked, names = " ".join(part.split()).casefold(), _part_names(root)
    named = [(p, p.get("id", "").casefold(), names.get(p.get("id"), "").casefold()) for p in root.findall("part")]
    return ([p for p, code, name in named if asked in (code, f"{code} {name}")] or [p for p, _, name in named if asked == name]
            or [p for p, _, name in named if asked and not ENDS_IN_A_NUMBER.search(asked) and name.startswith(asked)])


def _has_an_upbeat_or_bars_in_pieces(parts: list[ET.Element]) -> bool:
    lengths = [[filled_length(bar, Fraction(1)) for bar in part.findall("measure")] for part in parts]
    return any(bar.get("implicit") == "yes" for bar in parts[0].findall("measure")) or any(of_part[0] < max(of_part) for of_part in lengths if of_part)


def _give_silent_half_bars_their_length(part: ET.Element) -> None:
    unit = Fraction(1)
    bars = part.findall("measure")
    for bar, following in zip(bars, [*bars[1:], None]):
        unit = musicxml_unit(bar.findtext("attributes/divisions")) or unit
        if "yes" not in (bar.get("implicit"), following is not None and following.get("implicit")):
            continue
        for note in bar.findall("note"):
            rest = note.find("rest")
            if rest is not None and (rest.get("measure") == "yes" or note.find("type") is None):
                place = list(bar).index(note)
                bar.remove(note)
                rests = _rests(Fraction(note.findtext("duration") or 0) / unit, unit, note.findtext("voice", "1"), note.findtext("staff", "1"))
                for rest in rests[:1]:
                    rest.set("id", note.get("id"))
                bar[place:place] = rests


def _rests(length: Fraction, unit: Fraction, voice: str, staff: str) -> list[ET.Element]:
    rests = []
    for written, (kind, dots) in sorted(WRITTEN.items(), reverse=True):
        if not dots and written <= length:
            length -= written
            rests.append(ET.Element("note"))
            ET.SubElement(rests[-1], "rest")
            for tag, text in (("duration", str(int(written * unit))), ("voice", voice), ("type", kind), ("staff", staff)):
                ET.SubElement(rests[-1], tag).text = text
    return rests


def _refuse_parts_of_different_length(parts: list[ET.Element]) -> None:
    lengths = {part.get("id"): len(part.findall("measure")) for part in parts}
    if len(set(lengths.values())) > 1:
        raise NotCorrectable("its parts do not all have the same number of bars ("
                             + ", ".join(f"part {name} has {count}" for name, count in lengths.items()) + ")")


def _refuse_parts_of_different_time(parts: list[ET.Element]) -> None:
    times = {tuple((place, sign.findtext("beats"), sign.findtext("beat-type")) for place, bar in enumerate(part.findall("measure"))
                   for sign in bar.iter("time")) for part in parts}
    if len(times) > 1:
        raise NotCorrectable("its parts do not all have the same time signatures, so a time signature cannot be changed in all of them at once")


def _drop_absent_parts(part_list: ET.Element | None, kept: str) -> None:
    if part_list is None:
        return
    for entry in list(part_list):
        if entry.tag == "score-part" and entry.get("id") != kept:
            part_list.remove(entry)
    open_groups: list[tuple[ET.Element, bool]] = []
    empty: list[ET.Element] = []
    for entry in list(part_list):
        if entry.tag == "score-part":
            open_groups = [(group, True) for group, _ in open_groups]
        elif entry.tag == "part-group" and entry.get("type") == "start":
            open_groups.append((entry, False))
        elif entry.tag == "part-group" and open_groups:
            group, filled = open_groups.pop()
            if not filled:
                empty += [group, entry]
    for entry in empty:
        part_list.remove(entry)


def bars_from_musicxml(score: bytes, first: int, last: int | None = None, *, part: str | None = None) -> str:
    _, selected, index = _read(score, part)
    return _bars_from_index([selected], index, first, last)


def _durations(note_list: str) -> set[Fraction]:
    lines = note_list.splitlines()
    div = int(lines[0].split("div=", 1)[1].split()[0])
    return {Fraction(int(token), div) for line in lines[1:] if ":" in line and not line.startswith("x:")
            for token in line.split(":", 1)[1].split() if token.isdigit()}


def bars_to_edit(score: bytes, names: list[str], part: str | None = None) -> tuple[list[str], list[str], str]:
    root = ET.fromstring(musicxml_text(score))
    parts = root.findall("part")
    if part is not None and len(parts) > 1 and len(_parts_called(root, part)) != 1:
        part = None
    if part is None and 1 < len(parts) <= PARTS_HANDED_OUT_TOGETHER:
        found = [(p.get("id"), *bars_to_edit(score, names, p.get("id"))) for p in parts]
        return found[0][1], found[0][2], "\n\n".join(
            f'For part="{code}" (staff {" and ".join(map(str, staves))} of the whole score):\n{text}'
            for (code, _, _, text), staves in zip(found, _staves_in_the_score(parts).values()))
    _, selected, index = _read(score, part)
    index = index if part else marked_index(score)
    asked = sorted({index.measures.index(index.bar(name)) for name in names})
    shown, left_out = ([index.measures[place] for place in places] for places in (asked[:BARS_HANDED_OUT_TOGETHER], asked[BARS_HANDED_OUT_TOGETHER:]))
    text = _bars_from_index([selected], index, shown[0].number, shown[-1].number, only={bar.number for bar in shown})
    if len(parts) > 1:
        text = text.replace("\n", f" part={selected.get('id')}\n", 1)
    return [bar.name for bar in shown], [bar.name for bar in left_out], text


def names_of_bars(sent: str) -> list[str]:
    return [name for line in map(str.strip, sent.splitlines()) if line[:1] in ("m", "M") for name in BAR_ON_A_LINE.findall(line)]


def bars_asked_for(score: bytes, sent: str, part: str | None = None) -> list[str]:
    lines = [line.strip() for line in sent.splitlines() if line.strip()]
    lines = lines[bool(lines) and lines[0].startswith(notes.VERSION):]
    if not _holds_no_notes(lines):
        return []
    signs = [(names_of_bars(line), field[:3], field[3:]) for line in lines for field in line.split() if field[:3] in SIGNATURES]
    if signs:
        part = part_meant(score, sent, part)
        index = _read(score, part)[2] if part else score_index(score)
    return [] if any(_key_as_written_here(value) != _signature(index.bar(name), sign) for names, sign, value in signs for name in names) else names_of_bars(sent)


def _holds_no_notes(bars: list[str]) -> bool:
    return all(ONLY_BARS.fullmatch(field) for line in bars for field in re.split(r"[\s,]+", line) if field)


def _signature(bar: Measure, sign: str) -> str:
    return bar.meter if sign == "ts=" else bar.key_signature or "0"


def _with_the_length_they_have(score: bytes, bars: list[str], part: str | None) -> list[str]:
    _, _, index = _read(score, part)
    return [" ".join([line.split()[0], f"len={int(index.bar(notes.bar_line_name(line)).length * index.ppq)}",
                      *(field for field in line.split()[1:] if not field.startswith("len="))]) for line in bars]


def _each_on_its_own_line(bars: list[str]) -> list[str]:
    named_together = SIGN_BEFORE_A_BAR.sub(r"\1\n", "\n".join(bars)).splitlines()
    return [" ".join([f"m{name}", *(field for field in line.split() if "=" in field)]) for line in named_together for name in names_of_bars(line)]


def as_meant(score: bytes, sent: str, part: str | None = None) -> tuple[str | None, str]:
    with _refusals():
        notes.require_plain_text(sent)
    root = ET.fromstring(musicxml_text(score))
    parts = root.findall("part")
    lines = [CHORD_WITH_SPACES.sub("+", line.strip()) for line in sent.splitlines() if line.strip()]
    header, *bars = lines if lines and not lines[0].startswith("m") else [notes.VERSION, *lines]
    if not bars or _holds_no_notes(bars) and not all(map(names_of_bars, bars)):
        raise CorrectionError('Write each bar as in this example: "N1 div=24 ts=4/4 ks=0", then "m3 len=96", then "1.1: 24 C4 D4 48 E4", each on its own '
                              'line. Only the name of a bar, such as "m3", gives its notes', "header")
    in_the_text = _parts_in_the_first_line(header)
    part = _part_meant(root, part, in_the_text)
    if _holds_no_notes(bars):
        part = part or parts[0].get("id")
        bars = _with_the_length_they_have(score, _each_on_its_own_line(bars), part)
        header = " ".join(field for field in header.split() if not field.startswith("div="))
    named = {int(label[1]) for line in bars if (label := STAFF_LABEL.match(line))}
    own = _staves_in_the_score(parts)
    if part is None and len(parts) > 1 and named == {staff for staves in own.values() for staff in staves}:
        meant = {code: _staves_from_one(bars, staves) for code, staves in own.items()}
        changed = [code for code, text in meant.items() if not _same_music(score, _with_first_line(score, header, text, code), code)]
        if len(changed) > 1:
            raise CorrectionError(f"One call corrects one part, and these bars differ from the score in parts {', '.join(changed)}. Send only "
                                  f'the part the correction is for, by its name, such as part="{changed[-1]}", with staff numbers from 1', "part")
        part = changed[0] if changed else next(iter(own))
        bars = meant[part]
    elif part is not None or len(parts) == 1:
        staves = own[part or parts[0].get("id")]
        if not in_the_text and staves[0] > 1:
            in_both = set(staves) & set(range(1, len(staves) + 1))
            unclear = set().union(*(in_a_bar for in_a_bar in _staves_named_bar_by_bar(bars) if in_a_bar <= in_both))
            if unclear:
                raise CorrectionError(f"Staff {' and '.join(map(str, sorted(unclear)))} can be counted within part {part} or through the whole score. "
                                      f"Send the bar as written below, with its first line: part={part} there says that staves count within the part", "staff")
            if named <= set(staves):
                bars = _staves_from_one(bars, staves)
    return part, _with_first_line(score, header, bars, part)


def _parts_in_the_first_line(sent: str) -> list[str]:
    first_line = sent.strip().split("\n")[0]
    return [name.strip("\"'") for name in PART_IN_THE_FIRST_LINE.findall(first_line)] if first_line.startswith(notes.VERSION) else []


def part_meant(score: bytes, sent: str, part: str | None = None) -> str | None:
    return _part_meant(ET.fromstring(musicxml_text(score)), part, _parts_in_the_first_line(sent))


def _part_meant(root: ET.Element, named: str | None, in_the_text: list[str]) -> str | None:
    given = [_part_named(root, name).get("id") for name in (named, *in_the_text) if name is not None]
    if len(set(given)) > 1:
        raise CorrectionError(f"One call corrects one part, and this one names parts {', '.join(dict.fromkeys(given))}: in part= of the call "
                              "or in the first line of its text. Name the same part in both", "part")
    return given[0] if given else None


def _staves_in_the_score(parts: list[ET.Element]) -> dict[str, range]:
    ends = list(accumulate(map(_staves_of, parts), initial=1))
    return {part.get("id"): range(first, after) for part, first, after in zip(parts, ends, ends[1:])}


def _staves_named_bar_by_bar(bars: list[str]) -> list[set[int]]:
    named = [set()]
    for line in bars:
        if label := STAFF_LABEL.match(line):
            named[-1].add(int(label[1]))
        elif line.startswith("m"):
            named.append(set())
    return named


def _staves_from_one(bars: list[str], staves: range) -> list[str]:
    return [f"{int(label[1]) - staves[0] + 1}{label[2]}" if label else line
            for line in bars if not (label := STAFF_LABEL.match(line)) or int(label[1]) in staves]


def _with_first_line(score: bytes, header: str, bars: list[str], part: str | None) -> str:
    stated = {sign: value for sign, _, value in (field.partition("=") for field in header.split()[1:])}
    stated["ks"] = _key_as_written_here(stated.get("ks", ""))
    if not {"div", "ts"} <= stated.keys() or not notes.METER.fullmatch(stated["ts"]) or not notes.KEY.fullmatch(stated["ks"]):
        _, _, index = _read(score, part)
        given = {"div": str(index.ppq), "ts": index.meter, "ks": index.key_signature or "0"}
        stated = {**given, **{sign: value for sign, value in stated.items() if sign == "div" or sign == "ts" and notes.METER.fullmatch(value)
                              or sign == "ks" and notes.KEY.fullmatch(value)}}
    return "\n".join([f"{notes.VERSION} div={stated['div']} ts={stated['ts']} ks={stated['ks']}", *(
        " ".join("ks=" + _key_as_written_here(field[3:]) if field.startswith("ks=") else field for field in line.split())
        if line.startswith("m") else line for line in bars)])


def _key_as_written_here(key: str) -> str:
    fifths = FIFTHS.fullmatch(key)
    return key if not fifths else fifths[2] + ("f" if "-" in fifths[1] or fifths[3] == "b" else "s")


def _same_music(score: bytes, corrected: str, part: str) -> bool:
    _, selected, index = _read(score, part)

    def music(bar: Measure) -> list[tuple]:
        return sorted((e.staff, e.onset, e.duration, e.pitch, e.grace, e.tied) for e in bar.events if e.pitch)

    with _refusals():
        return all(music(bar) == music(index.bar(bar.name)) for bar in notes.decode(corrected).measures)


def _staves_of(part: ET.Element) -> int:
    return max([int(e.text) for e in part.findall("measure/attributes/staves")] or [1])


def _bars_from_index(parts, index, first, last=None, *, include_pickup=True, only=None):
    staves = sum(_staves_of(part) for part in parts)
    text = notes.encode(index, first, last if last is not None else first, include_pickup=include_pickup, only=only)
    div = index.ppq
    lines = []
    measure = None
    seen = set()

    def finish():
        if measure is not None and measure.length:
            for staff in range(1, staves + 1):
                if staff not in seen:
                    lines.append(f"{staff}.1: {int(measure.length * div)} r")

    for line in text.splitlines():
        if line.startswith("m"):
            finish()
            measure = index.bar(notes.bar_line_name(line))
            seen = set()
        elif ":" in line and not line.startswith("x:"):
            staff, voice = notes.voice_label(line.split(":")[0])
            seen.add(staff)
            events = [e for e in measure.events if e.staff == staff and e.layer == voice and e.pitch]
            end = max((e.onset + e.duration for e in events), default=Fraction(0))
            if end < measure.length:
                line += f" {int((measure.length - end) * div)} r"
        lines.append(line)
    finish()
    return "\n".join(lines)


def _read_voice(body: str, div: int, name: str, label: str) -> tuple[Fraction, list[Group]]:
    duration, total, groups, clef = Fraction(0), Fraction(0), [], ""
    for written in body.split():
        if written.isdigit():
            duration = Fraction(int(written), div)
            if duration <= 0:
                raise CorrectionError(f"Bar {name}: duration must be positive", "value")
            continue
        if change := notes.CLEF.fullmatch(written):
            clef = change[1]
            continue
        token = notes.token(written)
        grace = token.sounding[0] if token.sounding.startswith(("g", "u")) else False
        names = token.sounding[1:] if grace else token.sounding
        if not grace and duration <= 0:
            raise CorrectionError(f"Bar {name}: note/rest has no duration", "value")
        if names != "r" and any(not PITCH.fullmatch(n.removesuffix("~")) for n in names.split("+")):
            raise CorrectionError(notes.not_a_pitch(name, written), "pitch")
        if grace and names == "r":
            raise CorrectionError("Grace rests are not supported", "value")
        groups.append(Group(names, Fraction(0) if grace else duration, grace, token.slurs_opened, token.slurs_closed,
                            token.staccato, token.accent, clef, trill=token.trill, pause=token.pause))
        clef = ""
        if not grace:
            total += duration
    if clef:
        raise CorrectionError(f"Bar {name}, voice {label}: clef={clef} is written after the last note; write it "
                              "in the next bar, before the first note it applies to", "clef")
    return total, groups


def _written_on_bar_lines(corrected: str, index: ScoreIndex, sign: str) -> list[tuple[Measure, str]]:
    return [(index.bar(notes.bar_line_name(line)), field.removeprefix(sign)) for line in map(str.strip, corrected.splitlines()[1:])
            if line.startswith("m") for field in line.split()[1:] if field.startswith(sign) and field != sign]


def _write_time_signatures(root: ET.Element, whole: ScoreIndex, wanted: dict[int, str]) -> bool:
    written, new, before = False, None, ""
    wanted = _upbeat_with_its_first_bar(whole, wanted)
    printed = {place for place, bar in enumerate(root.find("part").findall("measure"), 1) if bar.find("attributes/time") is not None}
    for measure in whole.measures:
        if measure.meter != before or measure.index in printed:
            new = None
        before = measure.meter
        places = [segment.index for segment in measure.segments]
        asked = next((wanted[place] for place in places if place in wanted), new or measure.meter)
        starts = asked != (new or measure.meter)
        if starts:
            new = asked if asked != measure.meter else None
        if not starts and not new:
            continue
        _refuse_parts_of_different_time(root.findall("part"))
        written = True
        for bars in (part.findall("measure") for part in root.findall("part")):
            for place in places:
                for attributes in bars[place - 1].findall("attributes"):
                    for sign in attributes.findall("time"):
                        attributes.remove(sign)
            if starts:
                _write_time_signature(bars[places[0] - 1], asked)
    return written


def _upbeat_with_its_first_bar(whole: ScoreIndex, wanted: dict[int, str]) -> dict[int, str]:
    upbeat, *rest = whole.measures
    if upbeat.is_upbeat and rest and rest[0].index in wanted and rest[0].meter == upbeat.meter:
        return {upbeat.index: wanted[rest[0].index], **wanted}
    return wanted


def _write_time_signature(bar: ET.Element, meter: str) -> None:
    attributes = bar.find("attributes")
    if attributes is None:
        attributes = ET.Element("attributes")
        bar.insert(0, attributes)
    sign = ET.Element("time")
    for tag, number in zip(("beats", "beat-type"), meter.split("/")):
        ET.SubElement(sign, tag).text = number
    attributes.insert(next((i for i, child in enumerate(attributes) if child.tag not in BEFORE_TIME), len(attributes)), sign)


def _refuse_another_bar_length(wanted: list[tuple[Measure, str]]) -> None:
    for bar, asked in wanted:
        if asked != bar.meter and not note_rules.METER.fullmatch(asked):
            raise CorrectionError(f"A time signature looks like ts=3/4, not ts={asked}", "meter")
        count, unit = parse_meter(asked)
        if bar.full_length is None:
            raise CorrectionError(f"The time signature was not changed: bar {bar.name} has none in this score, and one cannot be added here. "
                                  "The user can name the right time signature in the chat instead", "meter")
        if bar.full_length != Fraction(4 * count, unit):
            raise CorrectionError(
                "The time signature was not changed: it can be changed only to one whose bars are as long as before (such as 3/4 and 6/8, "
                f"or 4/4 and 2/2), because otherwise the bar lines would move. Bar {bar.name} is in {bar.meter}, and "
                f"{asked} has bars of another length. The user can name the right time signature in the chat instead", "meter")


def _sounding(bar: Measure) -> list[tuple]:
    return [(e.staff, e.layer, e.onset, e.duration, e.pitch, e.grace, e.tied, e.attack) for e in bar.events]


def _same_notes(selected: ET.Element, index: ScoreIndex, supplied: Measure, staves: set[int]) -> bool:
    reference = _as_handed_out(selected, index, supplied.name)
    return _sounding(supplied) == [sound for sound in _sounding(reference) if sound[0] in staves] and supplied.length == reference.length


def _stays_as_it_is(selected: ET.Element, index: ScoreIndex, supplied: Measure, voices: Voices, handed_out: Voices) -> bool:
    sent = {staff for staff, _ in voices}
    return (_same_notes(selected, index, supplied, sent) and voices.keys() == {label for label in handed_out if label[0] in sent}
            and not any(group.clef or group.pause and group.names == "r" for _, groups in voices.values() for group in groups))


def _as_handed_out(selected: ET.Element, index: ScoreIndex, name: str) -> Measure:
    return notes.decode(_bars_from_index([selected], index, index.bar(name).number)).bar(name)


def same_bars(before: bytes, part: str | None, after: bytes, part_after: str | None, names: dict[str, str]) -> bool:
    try:
        _, old, old_index = _read(before, part)
        _, new, new_index = _read(after, part_after)
    except CorrectionError:
        return False
    return _staves_of(old) == _staves_of(new) and all(
        was.length == now.length and _sounding(was) == _sounding(now)
        for was, now in ((_as_handed_out(old, old_index, name), _as_handed_out(new, new_index, name_after))
                         for name, name_after in names.items()))


def _is_more_than_notes(line: str) -> bool:
    label, body = line.split(":", 1)
    return bool(notes.WORDS_LABEL.fullmatch(label)) or label != "x" and any(
        token.slurs_opened or token.slurs_closed or token.staccato or token.accent or token.trill or token.pause and token.sounding != "r"
        for token in map(notes.token, body.split()))


def not_applied(score: bytes, corrected: str, *, part: str | None = None) -> list[str]:
    _, selected, index = _read(score, part)
    decoded = notes.decode(corrected.strip())
    header = dict(field.split("=", 1) for field in corrected.strip().splitlines()[0].split()[1:])
    first = index.bar(decoded.measures[0].name)
    own = {sign: {bar.number: value for bar, value in _written_on_bar_lines(corrected.strip(), index, sign)} for sign in ("ts=", "ks=")}
    written, name = {}, ""
    for line in map(str.strip, corrected.strip().splitlines()[1:]):
        if line.startswith("m"):
            name = notes.bar_line_name(line).lower()
            written[name] = []
        elif line:
            written[name].append(line)
    ignored = []
    if first.number not in own["ts="] and header["ts"] not in ("", index.meter, first.meter):
        ignored.append(f"ts={header['ts']} in the first line (bar {first.name} is in {first.meter or 'no time signature'}; "
                       f"ts= on the line of a bar changes the time signature from that bar on)")
    if first.number not in own["ks="] and header.get("ks") not in (None, index.key_signature or "0", first.key_signature or "0"):
        own["ks="] = {first.number: header["ks"], **own["ks="]}
    ignored += [f"ks={key} at bar {index.measure(number).name} (key signatures cannot be corrected; the sharps and flats of the notes can)"
                for number, key in own["ks="].items() if key != (index.measure(number).key_signature or "0")]
    marked = marked_index(score) if any(bar.marks for bar in decoded.measures) else index
    for bar in decoded.measures:
        kept = {notes.written_mark(mark) for mark in marked.bar(bar.name).marks}
        new = {mark.kind == "ornament" for mark in bar.marks if notes.written_mark(mark) not in kept}
        if False in new:
            ignored.append(f"the x: line of bar {bar.name} (loudness, pedal and tempo marks stay as they are)")
        more = True in new or any(map(_is_more_than_notes, written[bar.name]))
        voices = _voices_in("\n".join(line for line in written[bar.name] if not notes.WORDS_LABEL.fullmatch(line.split(":")[0])), int(header["div"]), bar.name)
        if more and _stays_as_it_is(selected, index, bar, voices, _voices_handed_out(selected, index, index.bar(bar.name))):
            ignored.append(f"the slurs, dots, accents, ornaments and words of bar {bar.name} (a bar whose notes are the score's own is left as it is)")
    return ignored


def _voices_handed_out(selected: ET.Element, index: ScoreIndex, bar: Measure) -> Voices:
    return _voices_in(_bars_from_index([selected], index, bar.number, include_pickup=False), index.ppq, bar.name)


def _voices_in(text: str, div: int, name: str) -> Voices:
    voices = {}
    for line in text.splitlines():
        if ":" in line and not line.startswith("x:"):
            label, body = line.split(":", 1)
            voices[notes.voice_label(label)] = _read_voice(body, div, name, label)
    return voices


def bars_named(score: bytes, corrected: str) -> set[int]:
    index = score_index(score)
    return {index.bar(notes.bar_line_name(line)).number for line in map(str.strip, corrected.splitlines()) if line.startswith("m")}


def replace_bars(score: bytes, corrected: str, *, part: str | None = None) -> bytes:
    root, selected, index = _read(score, part)
    corrected = corrected.strip()
    try:
        div = int(corrected.splitlines()[0].split("div=", 1)[1].split()[0])
    except (IndexError, ValueError) as error:
        raise CorrectionError('Start with "N1 div=24 ts=4/4 ks=0"; div must be a positive integer', "header") from error
    with _refusals():
        if div <= 0:
            raise CorrectionError("div must be positive", "header")
        decoded = notes.decode(corrected)
        wanted = _written_on_bar_lines(corrected, index, "ts=")
        if any(asked != bar.meter for bar, asked in wanted):
            _refuse_another_bar_length(wanted)
            guessed = guessed_times(root)
            if _write_time_signatures(root, score_index(ET.tostring(root)), {bar.index: meter for bar, meter in wanted}):
                if guessed and not guessed_times(root):
                    without_fact(root, GUESSED_METRE)
                    without_assumed_meter(root)
                if has_fact(root, MADE_FROM_NOTES) or has_fact(root, MADE_FROM_MIDI):
                    beam_anew(root)
                root, selected, index = _read(ET.tostring(root), part)
        replacements = {}
        current = None
        held = {}
        for line in corrected.strip().splitlines()[1:]:
            line = line.strip()
            if not line or line.startswith("x:"):
                continue
            if line.startswith("m"):
                bar = index.bar(notes.bar_line_name(line))
                current, name = bar.number, bar.name
                if current in replacements:
                    raise CorrectionError(f"Bar {name} is repeated", "bar")
                replacements[current] = {}
                continue
            if line.startswith("c:"):
                raise CorrectionError(f"Bar {name}: leave out the c: line; a corrected bar keeps its chord symbols", "chords")
            label, body = line.split(":", 1)
            if notes.WORDS_LABEL.fullmatch(label):
                staff, voice = notes.voice_label(label[:-1])
                if (staff, voice) not in replacements[current]:
                    raise CorrectionError(f"Bar {name}: the words line {label} needs its voice line {label[:-1]} before it", "words")
                total, groups = replacements[current][(staff, voice)]
                replacements[current][(staff, voice)] = (total, _with_words(groups, body.split(), held.get((staff, voice, "before"), False), f"Bar {name}, {label}"))
                continue
            staff, voice = notes.voice_label(label)
            if staff <= 0 or voice <= 0 or (staff, voice) in replacements[current]:
                raise CorrectionError(f"Bar {name}: invalid or repeated voice {label}", "voice")
            total, groups = _read_voice(body, div, name, label)
            held[staff, voice, "before"] = held.get((staff, voice), False)
            held[staff, voice] = _held_after(groups, held[staff, voice, "before"])
            replacements[current][(staff, voice)] = (total, groups)
        staves = max([int(e.text) for e in selected.findall("measure/attributes/staves")] or [1])
        unchanged, as_handed_out, later, given_its_length = set(), {}, {}, {}
        for number, voices in replacements.items():
            original = index.measure(number)
            name = original.name
            canonical = _bars_from_index([selected], index, number, include_pickup=False)
            supplied = decoded.bar(name)
            handed_out = as_handed_out[number] = _voices_in(canonical, index.ppq, name)
            sent = {staff for staff, _ in voices}
            if _stays_as_it_is(selected, index, supplied, voices, handed_out):
                unchanged.add(number)
                continue
            if max(sent, default=0) > staves:
                raise CorrectionError(f"Bar {name}: staff {max(sent)} does not exist; the staves are numbered 1 to {staves}", "staff")
            filled = original.is_pickup and has_fact(root, ASSUMED_PICKUP) and supplied.length == original.full_length
            misread_length = not original.is_pickup and len(original.segments) == 1 and supplied.length == original.full_length != original.length
            expected = original.full_length if filled or misread_length else original.length
            if supplied.length != expected:
                raise CorrectionError(_another_length(original, supplied.length), "length")
            voices.update({label: _with_its_opening_rest_to(voice, expected) if filled else _with_its_closing_rest_to(voice, expected) if misread_length else voice
                           for label, voice in handed_out.items() if label[0] not in sent})
            as_read = _durations(canonical)
            if filled:
                later[number] = expected - original.length
            if misread_length:
                given_its_length[number] = expected
            for label, (total, groups) in voices.items():
                handed = handed_out.get(label)
                if handed == (total, groups) and (total == expected or not misread_length):
                    continue
                if total != expected and not (handed and total == handed[0] and (total < expected or not misread_length)):
                    raise CorrectionError(f"Bar {name}, voice {label[0]}.{label[1]} adds up to {total}; expected {expected} quarter notes "
                                          f"({' + '.join(str(group.duration * div) for group in groups if not group.grace)} = {total * div} units "
                                          f"at div={div}, where the bar has {expected * div})", "sum")
                for group in groups:
                    duration, grace = group.duration, group.grace
                    written = Duration(duration)
                    if not grace and duration not in as_read and (written.type == "inexpressible"
                                      or any(t.durationNormal.type != written.type for t in written.tuplets)):
                        raise CorrectionError(
                            f"Bar {name}: a duration of {duration * div} at div={div} cannot be written as one note; use plain "
                            "or dotted note values, notes of a simple tuplet such as a triplet, or tied notes", "value")

    for number in unchanged:
        del replacements[number]
    if not replacements:
        return ET.tostring(root, encoding="utf-8", xml_declaration=True)

    divisions = _with_one_time_unit(selected, div)
    corrections = {}
    asked, handed_out = (_segment_replacements(index, voices) for voices in (replacements, as_handed_out))
    for number in replacements:
        owner = index.measure(number)
        ornaments = [mark for mark in decoded.bar(owner.name).marks if mark.kind == "ornament"]
        for segment in owner.segments:
            corrections[segment.index] = Correction(owner, segment.id, segment.start, asked[segment.index], handed_out[segment.index], ornaments,
                                                    later.get(number, Fraction(0)))
    written = {f"{IN_THE_FILE}{place}": note for place, note in enumerate(selected.iter("note"))}
    write_bars(selected, index, written, corrections, divisions)
    result = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    _, _, after = _read(result, part)
    def timing(bar):
        return [(e.staff, e.layer, e.onset, e.duration, e.pitch, e.grace) for e in bar.events]
    def ties(bar):
        return [e.tied for e in bar.events]
    for original, following in zip(index.measures, index.measures[1:] + [None]):
        if after.measure(original.number).length != given_its_length.get(original.number, after.measure(original.number).length):
            raise CorrectionError(f"Bar {original.name}: its length could not be changed. " + _another_length(original, given_its_length[original.number]), "length")
        if original.number in replacements:
            continue
        if timing(original) != timing(after.measure(original.number)):
            raise NotCorrectable(f"applying the correction would change the timing of bar {original.name}, which was not corrected")
        if (following is None or following.number not in replacements) and ties(original) != ties(after.measure(original.number)):
            raise CorrectionError(f"Bar {original.name}: the correction would change ties in this untouched bar", "tie")
    return result


def _with_its_closing_rest_to(voice: tuple[Fraction, list[Group]], length: Fraction) -> tuple[Fraction, list[Group]]:
    total, groups = voice
    played = groups[:max((place for place, group in enumerate(groups, 1) if group.names != "r"), default=0)]
    left = length - sum((group.duration for group in played), Fraction(0))
    if left < 0 or played and length > total:
        return voice
    return length, [*played, *([Group("r", left, False)] if left else [])]


def _with_its_opening_rest_to(voice: tuple[Fraction, list[Group]], length: Fraction) -> tuple[Fraction, list[Group]]:
    total, groups = voice
    if all(group.names == "r" for group in groups):
        return length, [Group("r", length, False)]
    return length, [Group("r", length - total, False), *groups]


def _another_length(bar: Measure, sent: Fraction) -> str:
    its_own = f"Bar {bar.name} is {bar.length} quarter notes long in this score, and the bar sent is {sent}. "
    if bar.full_length in (None, bar.length) or bar.is_pickup or len(bar.segments) != 1:
        return its_own + f"A correction keeps the length of this bar: expected {bar.length} quarter notes, rests included"
    return its_own + f"A correction keeps this length or gives the bar the {bar.full_length} quarter notes of its time signature {bar.meter}"


def _with_one_time_unit(part: ET.Element, div: int) -> int:
    divisions = math.lcm(div, *[int(e.text) for e in part.findall("measure/attributes/divisions")])
    if part.find("measure/attributes/divisions") is None:
        first = part.find("measure")
        attributes = first.find("attributes")
        if attributes is None:
            attributes = ET.Element("attributes")
            first.insert(0, attributes)
        ET.SubElement(attributes, "divisions").text = "1"
    old = 1
    for bar in part.findall("measure"):
        for element in bar:
            change = element.find("divisions") if element.tag == "attributes" else None
            if change is not None:
                old = int(change.text)
                change.text = str(divisions)
            for duration in element.findall("duration") + list(element.iter("offset")):
                value = Fraction(duration.text) * divisions / old
                if value.denominator != 1:
                    raise NotCorrectable("some of its note lengths are written as fractions of its timing unit, which corrections cannot handle yet")
                duration.text = str(int(value))
    return divisions


def _held_after(groups: list[Group], held: bool) -> bool:
    for group in groups:
        if not group.grace:
            held = group.names != "r" and "~" in group.names
    return held


def _groups_as_printed(body: str, div: int) -> list[Group]:
    return _read_voice(" ".join(token for token in body.split() if not note_rules.OCTAVE_LINE.fullmatch(token)), div, "", "")[1]


def sung_notes(body: str, div: int, tied_into: bool) -> int:
    groups = _groups_as_printed(body, div)
    return sum(not continues for _, continues in note_rules.word_places(_names_and_graces(groups), tied_into))


def ends_tied(body: str, div: int, tied_into: bool) -> bool:
    return _held_after(_groups_as_printed(body, div), tied_into)


def word_for_every_note(body: str, div: int, words: str, tied_into: bool) -> str:
    groups = _names_and_graces(_groups_as_printed(body, div))
    placed = dict(note_rules.placed_words(words.split(), groups, tied_into) or [])
    return " ".join(f"~{placed.get(position, '')}" if continues else placed.get(position, "_")
                    for position, continues in note_rules.word_places(groups, tied_into))


def _names_and_graces(groups: list[Group]) -> list[tuple[str, bool]]:
    return [(group.names, bool(group.grace)) for group in groups]


def _with_words(groups: list[Group], words: list[str], held: bool, where: str) -> list[Group]:
    if found := note_rules.word_problems(where, words, _names_and_graces(groups), held):
        raise CorrectionError(found[0], "words")
    result = list(groups)
    for position, word in note_rules.placed_words(words, _names_and_graces(groups), held):
        if word not in ("_", ""):
            result[position] = replace(groups[position], word=word)
    return result


@dataclass
class CorrectionReview:
    changed_bars: list[int | str]
    ranges: list[tuple[int, int]]
    engravings: list[Engraving]
    notes: dict[int | str, str]


def review_correction(before: bytes, after: bytes, *, part: str | None = None) -> CorrectionReview:
    _, _, old = _read(before, part)
    root, selected, new = _read(after, part)
    if [m.number for m in old.measures] != [m.number for m in new.measures]:
        raise CorrectionFault("A correction review requires the same bars before and after")

    def events(bar):
        return (Counter((e.staff, e.onset, e.duration, e.pitch, e.tied)
                        for e in bar.events if not e.grace), _grace_attacks(bar))

    above = 0
    for other in root.findall("part"):
        if other is selected:
            break
        above += max((int(s.text) for s in other.iterfind("measure/attributes/staves")), default=1)
    changed, printed, descriptions, marked = [], [], {}, set()
    retimed = _time_signature_notes(old, new)
    for original, corrected in zip(old.measures, new.measures):
        same_notes = events(original) == events(corrected) and original.length == corrected.length
        if same_notes and corrected.number not in retimed:
            continue
        changed.append(corrected.number)
        printed.append(corrected.printed)
        descriptions[corrected.printed] = " ".join(([] if same_notes else [_change_note(original, corrected, above)]) + retimed.get(corrected.number, []))
        if same_notes:
            continue
        marked |= {(corrected.number, e.staff + above, e.onset, e.duration, e.pitch, e.tied, e.grace)
                   for e in _changed_events(original, corrected)}
    ranges = []
    for number in sorted({*changed, *_bar_after_a_retimed_upbeat(new, retimed)}):
        if ranges and number == ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], number)
        else:
            ranges.append((number, number))
    return CorrectionReview(printed, ranges, [_engrave_marked(after, bounds, marked) for bounds in ranges], descriptions)


def _bar_after_a_retimed_upbeat(index: ScoreIndex, retimed: dict[int, list[str]]) -> list[int]:
    upbeat, *rest = index.measures
    return [bar.number for bar in rest[:1] if upbeat.is_upbeat and upbeat.number in retimed]


def _time_signature_notes(old: ScoreIndex, new: ScoreIndex) -> dict[int, list[str]]:
    stretches = []
    for before, after in zip(old.measures, new.measures):
        if before.meter == after.meter:
            stretches.append([])
        elif not stretches or not stretches[-1] or stretches[-1][-1].meter != after.meter:
            stretches.append([after])
        else:
            stretches[-1].append(after)
    return {bars[0].number: [f"Bar {bars[0].name}: the time signature is now {bars[0].meter}, up to bar {bars[-1].name}."]
            for bars in filter(None, stretches)}


def _changed_events(old_bar, new_bar):
    key = lambda e: (e.staff, e.onset, e.duration, e.pitch, e.tied, e.grace)
    unused = Counter(key(e) for e in old_bar.events)
    added = []
    for event in new_bar.events:
        if unused[key(event)]:
            unused[key(event)] -= 1
        else:
            added.append(event)
    added = [e for e in added if e.pitch is not None] or added
    return added or new_bar.events


def _engrave_marked(after: bytes, bounds: tuple[int, int], marked: set) -> Engraving:
    toolkit = load_toolkit(after, {**tint.BOXES, "adjustPageHeight": True, "pageHeight": 60000})
    index = ScoreIndex(toolkit.getMEI())
    ties = select_passage(toolkit, index, bounds, include_pickup=False)
    ids = {e.id for m in index.measures for e in m.events
           if (m.number, e.staff, e.onset, e.duration, e.pitch, e.tied, e.grace) in marked}
    layouts = []
    for page in range(1, toolkit.getPageCount() + 1):
        layout = PageLayout(reach_over_every_note(page_in_columns(toolkit, page, index, ties)), index)
        for id in ids & layout.boxes.keys():
            box = layout.boxes[id]
            pad = 40
            tint.tint(layout, Box(box.x - pad, box.y - pad, box.width + 2 * pad, box.height + 2 * pad), tint.CHANGED)
        layouts.append(layout)
    return tint.finish(layouts, trim=True)


def _grace_attacks(bar):
    groups = {}
    for e in bar.events:
        if e.grace:
            groups.setdefault((e.staff, e.layer, e.attack), (e.onset, []))[1].append(e.pitch)
    staves = {}
    for (staff, _, _), (onset, pitches) in groups.items():
        staves.setdefault(staff, []).append((onset, tuple(sorted(pitches))))
    return staves


def _change_note(before, after, above):
    def attacks(bar):
        groups = {}
        for e in bar.events:
            if e.grace:
                continue
            groups.setdefault((e.staff, e.layer), {}).setdefault((e.onset, e.duration, e.grace, e.tied), []).append(e.pitch)
        return {voice: [(at, duration, grace, tied, sorted(pitches, key=lambda p: p or ""))
                        for (at, duration, grace, tied), pitches in sorted(group.items())]
                for voice, group in groups.items()}

    def pitch_name(pitches):
        if pitches == [None]:
            return "a rest"
        return " + ".join(p.replace("#", " sharp ").replace("b", " flat ") for p in pitches if p)

    old, new = attacks(before), attacks(after)
    changes = []
    old_graces, new_graces = _grace_attacks(before), _grace_attacks(after)
    for staff in sorted(old_graces.keys() | new_graces.keys()):
        a, b = old_graces.get(staff, []), new_graces.get(staff, [])
        if a != b:
            def grace_names(groups):
                return " then ".join(pitch_name(pitches) + (" together" if len(pitches) > 1 else "")
                                     for _, pitches in groups) or "none"
            if [pitches for _, pitches in a] == [pitches for _, pitches in b]:
                changes.append("grace notes start at different times")
            else:
                changes.append(f"grace notes changed from {grace_names(a)} to {grace_names(b)}")
    for staff in sorted({e.staff for e in before.events + after.events}):
        a = sorted([item for voice, items in old.items() if voice[0] == staff for item in items if item[4] != [None]])
        b = sorted([item for voice, items in new.items() if voice[0] == staff for item in items if item[4] != [None]])
        triplets = set()
        for i in range(len(b) - 2):
            group = b[i:i + 3]
            if (all(item[1] == Fraction(1, 3) and not item[2] for item in group)
                    and group[1][0] == group[0][0] + Fraction(1, 3)
                    and group[2][0] == group[0][0] + Fraction(2, 3)
                    and len(a) == len(b)
                    and all(a[j][1] == Fraction(1, 2) and a[j][4] == b[j][4] for j in range(i, i + 3))):
                changes.append("three eighth notes are now a triplet")
                triplets.update(range(i, i + 3))
        if len(a) == len(b):
            for i, (previous, current) in enumerate(zip(a, b)):
                if previous[4] != current[4]:
                    changes.append(f"{pitch_name(previous[4])} changed to {pitch_name(current[4])}")
                if i not in triplets and previous[1] != current[1]:
                    changes.append("note lengths changed")
                if i not in triplets and previous[0] != current[0]:
                    changes.append("notes start at different times")
                if previous[2] != current[2]:
                    changes.append("grace notes changed")
                if previous[3] != current[3]:
                    changes.append("ties changed")
        elif len(a) != len(b):
            changes.append(f"the number of note groups on staff {staff + above} changed from {len(a)} to {len(b)}")
    def rests(bar):
        spans = {}
        for e in sorted((e for e in bar.events if e.pitch is None), key=lambda e: e.onset):
            voice = spans.setdefault((e.staff, e.layer), [])
            if voice and voice[-1][1] >= e.onset:
                voice[-1][1] = max(voice[-1][1], e.onset + e.duration)
            else:
                voice.append([e.onset, e.onset + e.duration])
        return spans
    old_rests, new_rests = rests(before), rests(after)
    if any(old_rests[voice] != new_rests.get(voice) for voice in old_rests) or (
            not old_rests and new_rests):
        changes.append("rests changed")
    if before.length != after.length:
        changes.append("the bar length changed")
    text = "; ".join(dict.fromkeys(changes)) or "the notes changed"
    return f"Bar {after.name}: {text}."


def _segment_replacements(index, replacements):
    result = {}
    for number, voices in replacements.items():
        measure = index.measure(number)
        segments = measure.segments
        for i, segment in enumerate(segments):
            result[segment.index] = {}
            for label, (total, groups) in voices.items():
                end = segments[i + 1].start if i + 1 < len(segments) else total
                cursor = Fraction(0)
                pieces = []
                for group in groups:
                    names, duration = group.names, group.duration
                    if group.grace:
                        if segment.start <= cursor < end or cursor == end == total:
                            pieces.append(group)
                    else:
                        left, right = max(cursor, segment.start), min(cursor + duration, end)
                        if left < right:
                            if right < cursor + duration and names != "r":
                                split_names = "+".join(n.rstrip("~") + "~" for n in names.split("+"))
                            else:
                                split_names = names
                            pieces.append(group.piece(split_names, right - left, left == cursor, right == cursor + duration))
                        cursor += duration
                result[segment.index][label] = (end - segment.start, pieces)
    return result
