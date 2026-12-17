from __future__ import annotations

import copy
import math
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, replace
from fractions import Fraction

from music21 import meter, note as m21note
from music21.duration import Duration

from engine import notes, tint
from engine.errors import UserError
from engine.midi_score import ASSUMED_METER, without_assumed_meter
from engine.overlay import Box, PageLayout
from engine.read_pdf import ASSUMED_PICKUP, DOUBTFUL, GUESSED_METRE, fact_text, has_fact, is_doubt_mark, mark_doubtful, without_fact
from engine.render import Engraving, incoming_ties, load_toolkit, musicxml_text, read_by_homr, score_index, shorten_ties
from engine.score import PITCH, Mark, Measure, ScoreIndex, spelled


class CorrectionError(UserError):
    pass


class NotCorrectable(CorrectionError):
    pass


class CorrectionFault(Exception):
    pass


ACCIDENTALS = {-3: "triple-flat", -2: "flat-flat", -1: "flat", 0: "natural", 1: "sharp", 2: "double-sharp", 3: "triple-sharp"}
BEFORE_TIME = {"footnote", "level", "divisions", "key"}
AFTER_ACCIDENTAL = {"time-modification", "stem", "notehead", "staff", "beam", "notations", "lyric"}
SLUR_NUMBERS = range(1, 17)
ORNAMENT_TAGS = {"tr": "trill-mark", "mu": "inverted-mordent", "ml": "mordent", "tu": "turn", "tl": "inverted-turn"}
ACCIDENTAL_MARKS = {"s": "sharp", "f": "flat", "n": "natural", "x": "double-sharp", "ss": "sharp-sharp", "ff": "flat-flat"}


@dataclass(frozen=True)
class Group:
    names: str
    duration: Fraction
    grace: str | bool
    slurs_opened: int = 0
    slurs_closed: int = 0
    staccato: bool = False
    accent: bool = False
    clef: str = ""
    word: str = ""

    def piece(self, names: str, duration: Fraction, first: bool, last: bool) -> Group:
        return Group(names, duration, False, self.slurs_opened if first else 0, self.slurs_closed if last else 0,
                     self.staccato and first, self.accent and first, self.clef if first else "", self.word if first else "")


def _read(score: bytes, part: str | None):
    root = ET.fromstring(musicxml_text(score))
    if root.tag != "score-partwise":
        raise NotCorrectable("its file is not laid out part by part, which corrections cannot handle yet")
    parts = root.findall("part")
    names = {sp.get("id"): sp.findtext("part-name", "").strip() for sp in root.iter("score-part")}
    choices = ", ".join(_part_names(root).values())
    if part is None and len(parts) != 1:
        raise CorrectionError(f"Choose a part for this score with multiple parts: {choices}")
    selected = next((p for p in parts if part is None or part.casefold() in (
        p.get("id", "").casefold(), names.get(p.get("id"), "").casefold())), None)
    if selected is None:
        raise CorrectionError(f"Part {part!r} does not exist; choose one of: {choices}")
    isolated = copy.deepcopy(root)
    for p in isolated.findall("part"):
        if p.get("id") != selected.get("id"):
            isolated.remove(p)
    _drop_absent_parts(isolated.find("part-list"), selected.get("id"))
    index = score_index(ET.tostring(isolated))
    bars = selected.findall("measure")
    if [s.index for m in index.measures for s in m.segments] != list(range(1, len(bars) + 1)):
        _refuse_parts_of_different_length(parts)
        raise CorrectionFault("XML measures cannot be mapped to indexed segments")
    if selected.find(".//transpose") is not None:
        raise NotCorrectable("corrections of parts written for a transposing instrument are not supported yet")
    return root, selected, index


def _part_names(root: ET.Element) -> dict[str, str]:
    names = {sp.get("id"): sp.findtext("part-name", "").strip() for sp in root.iter("score-part")}
    return {part.get("id"): f"{part.get('id')} {names.get(part.get('id'), '')}".strip() for part in root.findall("part")}


def _staves(part: ET.Element) -> int:
    return max((int(count.text) for count in part.iterfind("measure/attributes/staves")), default=1)


def _refuse_parts_of_different_length(parts: list[ET.Element]) -> None:
    lengths = {part.get("id"): len(part.findall("measure")) for part in parts}
    if len(set(lengths.values())) > 1:
        raise NotCorrectable("its parts do not all have the same number of bars ("
                             + ", ".join(f"part {name} has {count}" for name, count in lengths.items()) + ")")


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
    return _bars_from_index(selected, index, first, last)


def _durations(note_list: str) -> set[Fraction]:
    lines = note_list.splitlines()
    div = int(lines[0].split("div=", 1)[1].split()[0])
    return {Fraction(int(token), div) for line in lines[1:] if ":" in line and not line.startswith("x:")
            for token in line.split(":", 1)[1].split() if token.isdigit()}


def _bars_from_index(selected, index, first, last=None, *, include_pickup=True):
    staves = _staves(selected)
    text = notes.encode(index, first, last if last is not None else first, include_pickup=include_pickup)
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
        elif ":" in line:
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
                raise CorrectionError(f"Bar {name}: duration must be positive")
            continue
        if change := notes.CLEF.fullmatch(written):
            clef = change[1]
            continue
        token = notes.token(written)
        grace = token.sounding[0] if token.sounding.startswith(("g", "u")) else False
        names = token.sounding[1:] if grace else token.sounding
        if not grace and duration <= 0:
            raise CorrectionError(f"Bar {name}: note/rest has no duration")
        if names != "r" and any(not PITCH.fullmatch(n.removesuffix("~")) for n in names.split("+")):
            raise CorrectionError(notes.not_a_pitch(name, written))
        if grace and names == "r":
            raise CorrectionError("Grace rests are not supported")
        groups.append(Group(names, Fraction(0) if grace else duration, grace, token.slurs_opened, token.slurs_closed,
                            token.staccato, token.accent, clef))
        clef = ""
        if not grace:
            total += duration
    if clef:
        raise CorrectionError(f"Bar {name}, voice {label}: clef={clef} is written after the last note; write it "
                              "in the next bar, before the first note it applies to")
    return total, groups


def _written_on_bar_lines(corrected: str, index: ScoreIndex, sign: str) -> list[tuple[Measure, str]]:
    return [(index.bar(notes.bar_line_name(line)), field.removeprefix(sign)) for line in map(str.strip, corrected.splitlines()[1:])
            if line.startswith("m") for field in line.split()[1:] if field.startswith(sign) and field != sign]


def _write_time_signatures(root: ET.Element, whole: ScoreIndex, wanted: dict[int, str]) -> set[int]:
    retimed, new, before = set(), None, ""
    for measure in whole.measures:
        if measure.meter != before:
            new = None
        before = measure.meter
        places = [segment.index for segment in measure.segments]
        asked = next((wanted[place] for place in places if place in wanted), new or measure.meter)
        starts = asked != (new or measure.meter)
        if starts:
            new = asked if asked != measure.meter else None
        if not starts and not new:
            continue
        _refuse_parts_of_different_length(root.findall("part"))
        if new:
            retimed.update(places)
        for bars in (part.findall("measure") for part in root.findall("part")):
            for place in places:
                for attributes in bars[place - 1].findall("attributes"):
                    for sign in attributes.findall("time"):
                        attributes.remove(sign)
            if starts:
                _write_time_signature(bars[places[0] - 1], asked)
    return retimed


def _write_time_signature(bar: ET.Element, meter: str) -> None:
    attributes = bar.find("attributes")
    if attributes is None:
        attributes = ET.Element("attributes")
        bar.insert(0, attributes)
    sign = ET.Element("time")
    for tag, number in zip(("beats", "beat-type"), meter.split("/")):
        ET.SubElement(sign, tag).text = number
    attributes.insert(next((i for i, child in enumerate(attributes) if child.tag not in BEFORE_TIME), len(attributes)), sign)


def _bars_named(bars: list[Measure]) -> str:
    names = [bar.name for bar in bars]
    return f"bar {names[0]}" if len(names) == 1 else f"bars {', '.join(names[:4])}" + (f" and {len(names) - 4} more" if len(names) > 4 else "")


def _quarters(length: Fraction) -> str:
    return f"{float(length):g} quarter note{'' if length == 1 else 's'}"


def _misfits(root: ET.Element, whole: ScoreIndex) -> list[tuple[Measure, dict[str, Fraction]]]:
    part_on_staff = [part.get("id") for part in root.findall("part") for _ in range(_staves(part))]
    pickup, found = {}, []
    for bar in whole.measures:
        held: dict[str, Fraction] = {}
        for event in bar.events:
            part = part_on_staff[event.staff - 1]
            held[part] = max(held.get(part, Fraction(0)), event.onset + event.duration)
        if bar.is_pickup:
            pickup = held
        full = bar.full_length
        if full is None:
            continue
        ends = bar is whole.measures[-1] or root.find(f"part/measure[{bar.last_index}]/barline/repeat[@direction='backward']") is not None
        wrong = {part: length for part, length in held.items() if length > full or 0 < length < full and not (
            bar.is_pickup or ends and length + pickup.get(part, 0) == full)}
        if wrong:
            found.append((bar, wrong))
    return found


def _refuse_bars_put_together_anew(before: ScoreIndex, after: ScoreIndex) -> None:
    if [(bar.number, bar.index) for bar in before.measures] != [(bar.number, bar.index) for bar in after.measures]:
        raise NotCorrectable("this time signature would change which bars belong together")


def _refuse_bars_of_another_length(root: ET.Element, selected: str, before: ScoreIndex, after: ScoreIndex,
                                   retimed: set[int]) -> list[tuple[Measure, dict[str, Fraction]]]:
    _refuse_bars_put_together_anew(before, after)
    old_length = {bar.index: bar.full_length for bar in before.measures}
    left_over = [(bar, held) for bar, held in _misfits(root, after) if bar.index in retimed and bar.full_length != old_length[bar.index]]
    if 2 * len(left_over) > sum(bar.index in retimed for bar in after.measures):
        bar, held = left_over[0]
        several = len(root.findall("part")) > 1
        names = _part_names(root)
        who = f"In bar {bar.name} " + ", ".join(f"{names[part]} holds {_quarters(length)}" for part, length in held.items()) if several else (
            f"Bar {bar.name} holds {_quarters(*held.values())}")
        raise CorrectionError(
            f"The time signature was not changed: {_bars_named([bar for bar, _ in left_over])} {'does' if len(left_over) == 1 else 'do'} not fit "
            f"{bar.meter}. {who}, and a bar of {bar.meter} holds {_quarters(bar.full_length)}. Bars are not joined or stretched, because the "
            "score does not show how the printed bars go. " + (
                "A call holds the notes of one part, so a time signature that gives the bars of the other parts another length cannot be corrected here"
                if any(part != selected for _, held in left_over for part in held) else
                f"Send these bars again in the same call with their notes as printed, each with the new length, and ts={bar.meter} on the line of "
                "the first one"))
    return left_over


def _finished(root: ET.Element, selected: str, before: ScoreIndex | None, retimed: set[int]) -> bytes:
    if retimed:
        after = score_index(ET.tostring(root))
        left_over = _refuse_bars_of_another_length(root, selected, before, after, retimed)
        if read_by_homr(ET.tostring(root, encoding="unicode")):
            still_wrong = {f"{DOUBTFUL}-time-{part}-{bar.index}" for bar, held in _misfits(root, after) for part in held}
            for measure in root.iterfind("part/measure"):
                for mark in measure.findall("bookmark"):
                    if mark.get("id", "").startswith(f"{DOUBTFUL}-time-") and mark.get("id") not in still_wrong:
                        measure.remove(mark)
            for bar, held in left_over:
                for part in held:
                    measure = root.find(f"part[@id='{part}']").findall("measure")[bar.index - 1]
                    if not any(map(is_doubt_mark, measure)):
                        mark_doubtful(measure, f"time-{part}-{bar.index}")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _same_notes(selected: ET.Element, index: ScoreIndex, supplied: Measure) -> bool:
    reference = notes.decode(_bars_from_index(selected, index, index.bar(supplied.name).number, include_pickup=False)).measures[0]

    def sounding(bar: Measure) -> list[tuple]:
        return [(e.staff, e.layer, e.onset, e.duration, e.pitch, e.grace, e.tied, e.attack) for e in bar.events]

    return sounding(supplied) == sounding(reference) and supplied.length == reference.length


def _is_more_than_notes(line: str) -> bool:
    label, body = line.split(":", 1)
    return bool(notes.WORDS_LABEL.fullmatch(label)) or label != "x" and any(
        token.slurs_opened or token.slurs_closed or token.staccato or token.accent for token in map(notes.token, body.split()))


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
    if first.number not in own["ks="] and header.get("ks", "0") not in (index.key_signature or "0", first.key_signature or "0"):
        own["ks="] = {first.number: header["ks"], **own["ks="]}
    ignored += [f"ks={key} at bar {index.measure(number).name} (key signatures cannot be corrected; the sharps and flats of the notes can)"
                for number, key in own["ks="].items() if key != (index.measure(number).key_signature or "0")]
    for bar in decoded.measures:
        kept = {(mark.kind, mark.value, mark.offset) for mark in index.bar(bar.name).marks}
        if any(mark.kind != "ornament" and (mark.kind, mark.value, mark.offset) not in kept for mark in bar.marks):
            ignored.append(f"the x: line of bar {bar.name} (loudness, pedal and tempo marks stay as they are)")
        more = any(map(_is_more_than_notes, written[bar.name])) or any(
            mark.kind == "ornament" and mark not in index.bar(bar.name).marks for mark in bar.marks)
        if more and _same_notes(selected, index, bar):
            ignored.append(f"the slurs, dots, accents, ornaments and words of bar {bar.name} (a bar whose notes are the score's own is left as it is)")
    return ignored


def _handed_out_voices(canonical: str, div: int, name: str) -> dict[tuple[int, int], tuple[Fraction, list]]:
    voices = {}
    for line in canonical.splitlines():
        if ":" in line and not line.startswith("x:"):
            label, body = line.split(":", 1)
            voices[notes.voice_label(label)] = _read_voice(body, div, name, label)
    return voices


def replace_bars(score: bytes, corrected: str, *, part: str | None = None) -> bytes:
    root, selected, index = _read(score, part)
    corrected = corrected.strip()
    try:
        div = int(corrected.splitlines()[0].split("div=", 1)[1].split()[0])
    except (IndexError, ValueError) as error:
        raise CorrectionError('Start with "N1 div=24 ts=4/4 ks=0"; div must be a positive integer') from error
    try:
        if div <= 0:
            raise CorrectionError("div must be positive")
        decoded = notes.decode(corrected)
        before, whole, retimed = index, None, set()
        if wanted := {bar.index: meter for bar, meter in _written_on_bar_lines(corrected, index, "ts=")}:
            whole = score_index(ET.tostring(root))
            retimed = _write_time_signatures(root, whole, wanted)
        if retimed:
            root, selected, index = _read(ET.tostring(root), part)
            _refuse_bars_put_together_anew(before, index)
            in_force = {bar.meter for bar in index.measures if not bar.is_pickup}
            if not in_force & set(fact_text(root, GUESSED_METRE).split()):
                without_fact(root, GUESSED_METRE)
            if ASSUMED_METER not in in_force:
                without_assumed_meter(root)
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
                    raise CorrectionError(f"Bar {name} is repeated")
                replacements[current] = {}
                continue
            if line.startswith("c:"):
                raise CorrectionError(f"Bar {name}: leave out the c: line; a corrected bar keeps its chord symbols")
            label, body = line.split(":", 1)
            if notes.WORDS_LABEL.fullmatch(label):
                staff, voice = notes.voice_label(label[:-1])
                if (staff, voice) not in replacements[current]:
                    raise CorrectionError(f"Bar {name}: the words line {label} needs its voice line {label[:-1]} before it")
                total, groups = replacements[current][(staff, voice)]
                replacements[current][(staff, voice)] = (total, _with_words(groups, body.split(), held.get((staff, voice, "before"), False), f"Bar {name}, {label}"))
                continue
            staff, voice = notes.voice_label(label)
            if staff <= 0 or voice <= 0 or (staff, voice) in replacements[current]:
                raise CorrectionError(f"Bar {name}: invalid or repeated voice {label}")
            total, groups = _read_voice(body, div, name, label)
            held[staff, voice, "before"] = held.get((staff, voice), False)
            held[staff, voice] = _held_after(groups, held[staff, voice, "before"])
            replacements[current][(staff, voice)] = (total, groups)
        staves = _staves(selected)
        unchanged = set()
        for number, voices in replacements.items():
            original = index.measure(number)
            name = original.name
            canonical = _bars_from_index(selected, before, number, include_pickup=False)
            supplied = decoded.bar(name)
            canonical_voices = {line.split(":", 1)[0] for line in canonical.splitlines() if ":" in line}
            if (_same_notes(selected, before, supplied)
                    and {f"{staff}.{voice}" for staff, voice in voices} == canonical_voices
                    and not any(group.clef for _, groups in voices.values() for group in groups)):
                unchanged.add(number)
                continue
            for segment in original.segments:
                timed = False
                for element in selected.findall("measure")[segment.index - 1]:
                    if timed and element.tag == "attributes" and any(child.tag != "divisions" for child in element):
                        raise CorrectionError(f"Bar {name}: mid-bar attributes cannot be corrected")
                    timed = timed or element.tag in {"note", "backup", "forward"}
            if set(s for s, _ in voices) != set(range(1, staves + 1)):
                raise CorrectionError(f"Bar {name}: include all {staves} staves")
            may_be_filled = original.index in retimed or original.is_pickup and has_fact(root, ASSUMED_PICKUP)
            filled = may_be_filled and supplied.length == original.full_length
            expected = original.full_length if filled else original.length
            if original.index in retimed and len(original.segments) > 1 and expected != before.measure(number).length:
                raise CorrectionError(f"Bar {name} is written in two pieces around a repeat or double bar line, so it cannot get another length")
            as_read = _durations(canonical)
            handed_out = _handed_out_voices(canonical, index.ppq, name)
            for label, (total, groups) in voices.items():
                handed = handed_out.get(label)
                if handed == (total, groups):
                    continue
                if total != expected and not (handed and total == handed[0]):
                    raise CorrectionError(f"Bar {name}, voice {label[0]}.{label[1]} adds up to {total}; expected {expected} quarter notes")
                for group in groups:
                    duration, grace = group.duration, group.grace
                    written = Duration(duration)
                    if not grace and duration not in as_read and (written.type == "inexpressible"
                                      or any(t.durationNormal.type != written.type for t in written.tuplets)):
                        raise CorrectionError(
                            f"Bar {name}: a duration of {duration * div} at div={div} cannot be written as one note; use plain "
                            "or dotted note values, notes of a simple tuplet such as a triplet, or tied notes")
            if supplied.length != expected:
                raise CorrectionError(f"Bar {name}: len must match the existing bar length")
    except CorrectionError:
        raise
    except ZeroDivisionError as error:
        raise CorrectionError("Use a positive meter denominator, e.g. ts=4/4") from error
    except ValueError as error:
        raise CorrectionError(str(error)) from error

    for number in unchanged:
        del replacements[number]
    if not replacements:
        return _finished(root, selected.get("id"), whole, retimed)

    changed_numbers = set(replacements)
    ornaments = {number: [(None, None, mark.offset, mark.pitch, _ornament(mark))
                          for mark in decoded.bar(index.measure(number).name).marks if mark.kind == "ornament"]
                 for number in replacements}
    replacements = _segment_replacements(index, replacements, {number: decoded.bar(index.measure(number).name).length for number in replacements})
    owners = {segment.index: m for m in index.measures for segment in m.segments}
    _drop_crossings(selected, set(replacements))
    pending_voices = {}
    written_voices = {(e.staff, e.layer) for m in index.measures for e in m.events}
    open_slurs, slur_numbers_taken = {}, set()
    clefs, fifths, keys, lyrics = {}, 0, {}, []
    divisions = math.lcm(div, *[int(e.text) for e in selected.findall("measure/attributes/divisions")])
    if selected.find("measure/attributes/divisions") is None:
        first = selected.find("measure")
        attributes = first.find("attributes")
        if attributes is None:
            attributes = ET.Element("attributes")
            first.insert(0, attributes)
        ET.SubElement(attributes, "divisions").text = "1"
    old = 1
    for position_in_file, bar in enumerate(selected.findall("measure"), 1):
        for element in bar:
            change = element.find("divisions") if element.tag == "attributes" else None
            if element.tag == "attributes":
                fifths = int(element.findtext("key/fifths", str(fifths)))
                for clef in element.findall("clef"):
                    clefs[int(clef.get("number", "1"))] = (clef.findtext("sign"), int(clef.findtext("line", "0")),
                                                          int(clef.findtext("clef-octave-change", "0")))
            if change is not None:
                old = int(change.text)
                change.text = str(divisions)
            for duration in element.findall("duration") + list(element.iter("offset")):
                value = Fraction(duration.text) * divisions / old
                if value.denominator != 1:
                    raise NotCorrectable("some of its note lengths are written as fractions of its timing unit, which corrections cannot handle yet")
                duration.text = str(int(value))
        number = position_in_file
        if number not in replacements:
            continue
        keys[number] = fifths
        cursor = start = Fraction(0)
        owner = owners[number]
        segment_start = next(segment.start for segment in owner.segments if segment.index == number)
        printed = ornaments[owner.number]
        stated = {(onset, name) for _, _, onset, name, _ in printed}
        for element in bar:
            if element.tag in {"direction", "harmony"}:
                offset = element.find("offset")
                onset = cursor + Fraction(offset.text if offset is not None else "0")
                if offset is None:
                    offset = ET.Element("offset")
                    insertion_offset = next((i for i, child in enumerate(element)
                                             if child.tag in {"voice", "staff", "sound"}), len(element))
                    element.insert(insertion_offset, offset)
                offset.text = str(onset)
            elif element.tag in {"backup", "forward"}:
                cursor += Fraction(element.findtext("duration", "0")) * (-1 if element.tag == "backup" else 1)
            elif element.tag == "note" and element.find("grace") is None:
                if element.find("chord") is None:
                    start = cursor
                    cursor += Fraction(element.findtext("duration", "0"))
                if element.find("pitch") is not None and (found := element.find("notations/ornaments")) is not None:
                    place = (segment_start + start / divisions, _pitch_name(element.find("pitch")))
                    staff = int(element.findtext("staff", "1"))
                    layers = {event.layer for event in owner.events
                              if (event.onset, event.pitch) == place and event.staff == staff and not event.grace}
                    if place not in stated:
                        printed.append((staff, layers.pop() if len(layers) == 1 else None, *place, found))
        for element in list(bar):
            if element.tag in {"note", "backup", "forward"} or is_doubt_mark(element):
                bar.remove(element)
        insertion = len(bar)
        if len(bar) and bar[-1].tag == "barline" and bar[-1].get("location", "right") == "right":
            insertion -= 1
        content = []
        previous_length = None
        for (staff, voice), (length, groups) in sorted(replacements[number].items()):
            if previous_length is not None:
                backup = ET.Element("backup")
                ET.SubElement(backup, "duration").text = str(int(previous_length * divisions))
                content.append(backup)
            previous_length = length
            pending = pending_voices.setdefault((owners[number].number, staff, voice), {})
            written_voice = voice if (staff, voice) in written_voices else staff * 1000 + voice
            at = segment_start
            voice_notes = []
            expanded = []
            for group in groups:
                d = Duration(group.duration) if not group.grace else None
                components = d.components if d is not None and d.type == "complex" else []
                if components:
                    for i, component in enumerate(components):
                        split_names = "+".join(name if i == len(components) - 1 or name == "r"
                                               else name.rstrip("~") + "~" for name in group.names.split("+"))
                        expanded.append(group.piece(split_names, Fraction(component.quarterLength), i == 0, i == len(components) - 1))
                else:
                    expanded.append(group)
            for group in expanded:
                names, duration, grace = group.names, group.duration, group.grace
                if group.clef and clefs.get(staff) != notes.CLEFS[group.clef]:
                    clefs[staff] = notes.CLEFS[group.clef]
                    content.append(_clef_change(staff, *clefs[staff]))
                if not grace:
                    next_pitches = {name.rstrip("~") for name in names.split("+")} - {"r"}
                    for pitch in list(pending):
                        if pitch not in next_pitches:
                            _remove_tie(pending.pop(pitch), "start")
                for chord, name in enumerate(names.split("+")):
                    note = ET.Element("note")
                    if grace:
                        ET.SubElement(note, "grace", {"slash": "yes"} if grace == "u" else {})
                    if chord:
                        ET.SubElement(note, "chord")
                    pitch = name.rstrip("~")
                    if name == "r":
                        ET.SubElement(note, "rest")
                    else:
                        letter, octave, alter = spelled(pitch)
                        p = ET.SubElement(note, "pitch")
                        ET.SubElement(p, "step").text = letter
                        ET.SubElement(p, "alter").text = str(alter)
                        ET.SubElement(p, "octave").text = str(octave)
                    if not grace:
                        ET.SubElement(note, "duration").text = str(int(duration * divisions))
                    ties = (["stop"] if pitch in pending else []) + (["start"] if name.endswith("~") else [])
                    pending.pop(pitch, None)
                    if name.endswith("~"):
                        pending[pitch] = note
                    for kind in ties:
                        ET.SubElement(note, "tie", type=kind)
                    ET.SubElement(note, "voice").text = str(written_voice)
                    d = Duration(duration if not grace else Fraction(1, 2))
                    if d.type == "complex":
                        raise CorrectionError(f"Bar {owners[number].name}: duration {duration} needs tied notes")
                    ET.SubElement(note, "type").text = d.type
                    for _ in range(d.dots):
                        ET.SubElement(note, "dot")
                    if d.tuplets:
                        t = d.tuplets[0]
                        mod = ET.SubElement(note, "time-modification")
                        ET.SubElement(mod, "actual-notes").text = str(t.numberNotesActual)
                        ET.SubElement(mod, "normal-notes").text = str(t.numberNotesNormal)
                        ET.SubElement(mod, "normal-type").text = t.durationNormal.type
                    ET.SubElement(note, "staff").text = str(staff)
                    marked = not chord and (group.slurs_opened or group.slurs_closed or group.staccato or group.accent)
                    ornament = None if grace else _taken(printed, staff, voice, at, pitch)
                    if ties or marked or ornament is not None:
                        notations = ET.SubElement(note, "notations")
                        for kind in ties:
                            ET.SubElement(notations, "tied", type=kind)
                        if marked:
                            _write_marks(notations, group, open_slurs.setdefault((staff, voice), []), slur_numbers_taken,
                                         f"Bar {owners[number].number}, voice {staff}.{voice}")
                        if ornament is not None:
                            notations.append(ornament)
                    if group.word and not chord:
                        lyrics.append(((staff, voice), note, group.word))
                    content.append(note)
                    voice_notes.append(note)
                if not grace:
                    at += duration
            run = []
            for note in voice_notes + [None]:
                mod = note.find("time-modification") if note is not None else None
                ratio = ET.tostring(mod) if mod is not None else None
                if run and (ratio != run[0][0] or len(run) == int(run[0][1].findtext("time-modification/actual-notes"))):
                    for endpoint, kind in [(run[0][1], "start"), (run[-1][1], "stop")]:
                        notations = endpoint.find("notations")
                        if notations is None:
                            notations = ET.SubElement(endpoint, "notations")
                        ET.SubElement(notations, "tuplet", type=kind, number="1")
                    run = []
                if ratio and note.find("chord") is None:
                    run.append((ratio, note))
            _beam_voice(voice_notes, owners[number], number, divisions)
        bar[insertion:insertion] = content
    _join_ties(selected, set(replacements))
    for (staff, voice), numbers in open_slurs.items():
        if numbers:
            raise CorrectionError(f"A slur starts in voice {staff}.{voice} and never ends; close it with ) after its last note")
    bars = selected.findall("measure")
    for number, key in keys.items():
        _write_accidentals(bars[number - 1], key)
    _write_lyrics(lyrics)
    result = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    _, _, after = _read(result, part)
    def timing(bar):
        return [(e.staff, e.layer, e.onset, e.duration, e.pitch, e.grace) for e in bar.events]
    def ties(bar):
        return [e.tied for e in bar.events]
    for original, following in zip(index.measures, index.measures[1:] + [None]):
        if original.number in changed_numbers:
            continue
        if timing(original) != timing(after.measure(original.number)):
            raise NotCorrectable(f"applying the correction would change the timing of bar {original.name}, which was not corrected")
        if (following is None or following.number not in changed_numbers) and ties(original) != ties(after.measure(original.number)):
            raise CorrectionError(f"Bar {original.name}: the correction would change ties in this untouched bar")
    return _finished(root, selected.get("id"), whole, retimed)


def _held_after(groups: list[Group], held: bool) -> bool:
    for group in groups:
        if not group.grace:
            held = group.names != "r" and "~" in group.names
    return held


def sung_notes(body: str, div: int, tied_into: bool) -> int:
    return len(_sung_positions(_read_voice(body, div, "", "")[1], tied_into))


def ends_tied(body: str, div: int, tied_into: bool) -> bool:
    return _held_after(_read_voice(body, div, "", "")[1], tied_into)


def _sung_positions(groups: list[Group], held: bool) -> list[int]:
    sung = []
    for position, group in enumerate(groups):
        if group.grace or group.names == "r":
            held = held and bool(group.grace)
            continue
        if not held:
            sung.append(position)
        held = "~" in group.names
    return sung


def _with_words(groups: list[Group], words: list[str], held: bool, where: str) -> list[Group]:
    sung = _sung_positions(groups, held)
    if len(words) != len(sung):
        raise CorrectionError(f"{where}: {len(words)} entries for {len(sung)} sung notes; write one entry for each note "
                              "that is not a rest, a grace note or the continuation of a tie, and _ where no syllable is printed")
    result = list(groups)
    for position, word in zip(sung, words):
        if word != "_":
            result[position] = replace(groups[position], word=word)
    return result


def _clef_change(staff: int, sign: str, line: int, octave: int) -> ET.Element:
    attributes = ET.Element("attributes")
    clef = ET.SubElement(attributes, "clef", number=str(staff))
    ET.SubElement(clef, "sign").text = sign
    ET.SubElement(clef, "line").text = str(line)
    if octave:
        ET.SubElement(clef, "clef-octave-change").text = str(octave)
    return attributes


def _write_marks(notations: ET.Element, group: Group, open_numbers: list[int], taken: set[int], where: str) -> None:
    for _ in range(group.slurs_opened):
        number = next((n for n in SLUR_NUMBERS if n not in taken), None)
        if number is None:
            raise CorrectionError(f"{where}: more than {len(SLUR_NUMBERS)} slurs are open at once")
        taken.add(number)
        open_numbers.append(number)
        ET.SubElement(notations, "slur", type="start", number=str(number))
    if group.staccato or group.accent:
        articulations = ET.SubElement(notations, "articulations")
        for wanted, tag in ((group.accent, "accent"), (group.staccato, "staccato")):
            if wanted:
                ET.SubElement(articulations, tag)
    for _ in range(group.slurs_closed):
        if not open_numbers:
            raise CorrectionError(f"{where}: a slur ends here that was never started; write ( before its first note")
        number = open_numbers.pop()
        taken.discard(number)
        ET.SubElement(notations, "slur", type="stop", number=str(number))


def _ornament(mark: Mark) -> ET.Element:
    written = ET.Element("ornaments")
    ET.SubElement(written, ORNAMENT_TAGS[mark.value])
    for accidental, placement in ((mark.upper, "above"), (mark.lower, "below")):
        if accidental:
            ET.SubElement(written, "accidental-mark", placement=placement).text = ACCIDENTAL_MARKS[accidental]
    return written


def _taken(ornaments: list, staff: int, voice: int, at: Fraction, pitch: str) -> ET.Element | None:
    for position, (on_staff, in_voice, onset, name, element) in enumerate(ornaments):
        if onset == at and name == pitch and on_staff in (None, staff) and in_voice in (None, voice):
            del ornaments[position]
            return element
    return None


def _pitch_name(pitch: ET.Element) -> str:
    alter = int(float(pitch.findtext("alter", "0")))
    return pitch.findtext("step") + ("#" * alter if alter > 0 else "b" * -alter) + pitch.findtext("octave")


def _write_accidentals(bar: ET.Element, fifths: int) -> None:
    in_key = {step: 1 for step in "FCGDAEB"[:max(fifths, 0)]} | {step: -1 for step in "BEADGCF"[:max(-fifths, 0)]}
    cursor = onset = Fraction(0)
    sounding = []
    for element in bar:
        if element.tag in {"backup", "forward"}:
            cursor += Fraction(element.findtext("duration", "0")) * (-1 if element.tag == "backup" else 1)
        elif element.tag == "note":
            if element.find("chord") is None:
                onset = cursor
                if element.find("grace") is None:
                    cursor += Fraction(element.findtext("duration", "0"))
            if element.find("pitch") is not None:
                sounding.append((onset, len(sounding), element))
    altered = {}
    for _, _, note in sorted(sounding, key=lambda entry: entry[:2]):
        if any(tie.get("type") == "stop" for tie in note.findall("tie")):
            continue
        place = (note.findtext("staff", "1"), note.findtext("pitch/step"), note.findtext("pitch/octave"))
        alter = int(float(note.findtext("pitch/alter", "0")))
        if alter != altered.get(place, in_key.get(place[1], 0)) and alter in ACCIDENTALS:
            sign = ET.Element("accidental")
            sign.text = ACCIDENTALS[alter]
            note.insert(next((i for i, child in enumerate(note) if child.tag in AFTER_ACCIDENTAL), len(note)), sign)
        altered[place] = alter


def _write_lyrics(lyrics: list[tuple[tuple[int, int], ET.Element, str]]) -> None:
    inside_word = {}
    for voice, note, word in lyrics:
        goes_on = word.endswith("-") and len(word) > 1
        lyric = ET.SubElement(note, "lyric", number="1")
        ET.SubElement(lyric, "syllabic").text = {(False, False): "single", (False, True): "begin", (True, True): "middle", (True, False): "end"}[inside_word.get(voice, False), goes_on]
        ET.SubElement(lyric, "text").text = word[:-1] if goes_on else word
        inside_word[voice] = goes_on


def _beam_voice(voice_notes, measure, segment, divisions):
    length = measure.length
    signature = meter.TimeSignature(measure.meter or f"{length.numerator}/{4 * length.denominator}")
    offset = next(s.start for s in measure.segments if s.index == segment)
    offset += measure.pickup_padding
    run, start, ratio = [], offset, None

    def finish():
        if not run:
            return
        rhythm = []
        for element in run:
            value = m21note.Rest() if element.find("rest") is not None else m21note.Note()
            value.duration = Duration(Fraction(element.findtext("duration")) / divisions)
            rhythm.append(value)
        try:
            beams = signature.getBeams(rhythm, measureStartOffset=0 if ratio else start)
        except meter.MeterException:
            return
        if ratio and len(run) > 1 and all(b is not None for b in beams):
            for i, beam in enumerate(beams):
                beam.setByNumber(1, "start" if i == 0 else "stop" if i == len(run) - 1 else "continue")
        for element, group in zip(run, beams):
            if group is None or element.find("rest") is not None:
                continue
            insertion = next((i for i, child in enumerate(element) if child.tag == "notations"), len(element))
            for beam in group:
                value = {"start": "begin", "stop": "end", "continue": "continue",
                         "partial": "forward hook" if beam.direction == "right" else "backward hook"}[beam.type]
                mark = ET.Element("beam", number=str(beam.number))
                mark.text = value
                element.insert(insertion, mark)
                insertion += 1

    for element in voice_notes:
        if element.find("chord") is not None or element.find("grace") is not None:
            continue
        mod = element.find("time-modification")
        current = ET.tostring(mod) if mod is not None else None
        if run and (current != ratio or element.find("notations/tuplet[@type=\"start\"]") is not None):
            finish()
            run = []
        if not run:
            start, ratio = offset, current
        run.append(element)
        offset += Fraction(element.findtext("duration")) / divisions
        if element.find("notations/tuplet[@type=\"stop\"]") is not None:
            finish()
            run = []
    finish()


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
        above += _staves(other)
    changed, printed, descriptions, marked = [], [], {}, set()
    retimed = _time_signature_notes(old, new, root)
    for original, corrected in zip(old.measures, new.measures):
        same_notes = events(original) == events(corrected) and (original.length == corrected.length or original.meter != corrected.meter)
        if same_notes and corrected.number not in retimed:
            continue
        changed.append(corrected.number)
        printed.append(corrected.printed)
        descriptions[corrected.printed] = " ".join(([] if same_notes else [_change_note(original, corrected)]) + retimed.get(corrected.number, []))
        if same_notes:
            continue
        marked |= {(corrected.number, e.staff + above, e.onset, e.duration, e.pitch, e.tied, e.grace)
                   for e in _changed_events(original, corrected)}
    ranges = []
    for number in changed:
        if ranges and number == ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], number)
        else:
            ranges.append((number, number))
    return CorrectionReview(printed, ranges, [_engrave_marked(after, bounds, marked) for bounds in ranges], descriptions)


def _time_signature_notes(old: ScoreIndex, new: ScoreIndex, root: ET.Element) -> dict[int, list[str]]:
    stretches = []
    for before, after in zip(old.measures, new.measures):
        if before.meter == after.meter:
            stretches.append([])
        elif not stretches or not stretches[-1] or stretches[-1][-1].meter != after.meter:
            stretches.append([after])
        else:
            stretches[-1].append(after)
    if not any(stretches):
        return {}
    uneven_places = {segment.index for bar, _ in _misfits(root, score_index(ET.tostring(root))) for segment in bar.segments}
    found = {}
    for bars in filter(None, stretches):
        found[bars[0].number] = [f"Bar {bars[0].name}: the time signature is now {bars[0].meter}, up to bar {bars[-1].name}."]
        if uneven := [bar for bar in bars if bar.index in uneven_places]:
            found[bars[0].number].append(f"The notes do not add up to {bars[0].meter} in {_bars_named(uneven)}.")
    return found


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
    ties = incoming_ties(toolkit, index, bounds[0], include_pickup=False)
    toolkit.select({"measureRange": index.measure_range(*bounds, include_pickup=False)})
    toolkit.redoLayout()
    ids = {e.id for m in index.measures for e in m.events
           if (m.number, e.staff, e.onset, e.duration, e.pitch, e.tied, e.grace) in marked}
    layouts = []
    for page in range(1, toolkit.getPageCount() + 1):
        layout = PageLayout(shorten_ties(toolkit.renderToSVG(page), ties), index)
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


def _change_note(before, after):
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
            changes.append(f"the number of note groups on staff {staff} changed from {len(a)} to {len(b)}")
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


def _segment_replacements(index, replacements, lengths):
    result = {}
    for number, voices in replacements.items():
        measure = index.measure(number)
        segments = measure.segments
        for i, segment in enumerate(segments):
            result[segment.index] = {}
            for label, (total, groups) in voices.items():
                end = segments[i + 1].start if i + 1 < len(segments) else max(lengths[number], total)
                cursor = Fraction(0)
                pieces = []
                for group in groups:
                    names, duration = group.names, group.duration
                    if group.grace:
                        if segment.start <= cursor < end or cursor == end == lengths[number]:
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


def _drop_crossings(part: ET.Element, replaced: set[int]) -> None:
    starts = {}
    for number, bar in enumerate(part.findall("measure"), 1):
        for note in bar.findall("note"):
            notations = note.find("notations")
            for mark in list(notations) if notations is not None else []:
                if mark.tag != "slur":
                    continue
                key = mark.get("number", "1")
                if mark.get("type") == "start":
                    starts[key] = (number, notations, mark)
                elif mark.get("type") == "stop" and key in starts:
                    first, owner, start = starts.pop(key)
                    if first != number and any(first <= bar <= number for bar in replaced):
                        owner.remove(start)
                        notations.remove(mark)


def _join_ties(part: ET.Element, replaced: set[int]) -> None:
    bars = part.findall("measure")
    for number in sorted({n for r in replaced for n in (r - 1, r)} - {0}):
        starts, _ = _loose_ties(bars[number - 1])
        _, stops = _loose_ties(bars[number]) if number < len(bars) else ({}, {})
        rewritten = number + 1 in replaced
        opening = _opening_notes(bars[number]) if rewritten else {}
        for key, loose in starts.items():
            landing = stops.pop(key, [])
            for note in landing[len(loose):]:
                _remove_tie(note, "stop")
            waiting = loose[len(landing):]
            if waiting and key in opening:
                target = opening[key]
                target.insert(list(target).index(target.find("duration")) + 1, ET.Element("tie", type="stop"))
                notations = target.find("notations")
                if notations is None:
                    notations = ET.SubElement(target, "notations")
                ET.SubElement(notations, "tied", type="stop")
                waiting = waiting[1:]
            for note in waiting:
                _remove_tie(note, "start")
        for stopping in stops.values():
            for note in stopping:
                _remove_tie(note, "stop")


def _tie_key(note: ET.Element):
    return (note.findtext("staff", "1"), note.findtext("pitch/step"),
            float(note.findtext("pitch/alter", "0")), note.findtext("pitch/octave"))


def _loose_ties(bar: ET.Element):
    starts, stops = {}, {}
    for note in bar.findall("note"):
        kinds = {mark.get("type") for mark in note.findall("tie") + note.findall("notations/tied")}
        key = _tie_key(note)
        if "stop" in kinds:
            if starts.get(key):
                starts[key].pop()
            else:
                stops.setdefault(key, []).append(note)
        if "start" in kinds:
            starts.setdefault(key, []).append(note)
    return starts, stops


def _opening_notes(bar: ET.Element):
    cursor = onset = Fraction(0)
    found = {}
    for element in bar:
        if element.tag in {"backup", "forward"}:
            cursor += Fraction(element.findtext("duration", "0")) * (-1 if element.tag == "backup" else 1)
        elif element.tag == "note" and element.find("grace") is None:
            if element.find("chord") is None:
                onset = cursor
                cursor += Fraction(element.findtext("duration", "0"))
            if onset == 0 and element.find("pitch") is not None:
                found.setdefault(_tie_key(element), element)
    return found


def _remove_tie(note: ET.Element, kind: str) -> None:
    for parent in [note, note.find("notations")]:
        if parent is not None:
            for mark in list(parent):
                if mark.tag in {"tie", "tied"} and mark.get("type") == kind:
                    parent.remove(mark)
