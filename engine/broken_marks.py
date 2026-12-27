from __future__ import annotations

import copy
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import accumulate, chain, count, groupby, islice, pairwise, takewhile, zip_longest
from typing import Callable, Iterator, NamedTuple

from engine.empty_staves import add_to_bar
from engine.score import TOLERANCE, beat_length, musicxml_meter

SHIFTED_STOPS = 3
ROUNDED = Fraction(1, 64)
NUMBER = re.compile(r"\s*[-+]?[\d.]{1,20}\s*")


def mend_marks(root: ET.Element) -> bool:
    repairs = beam_chords_once, _drop_tempo_markers, _leave_out_empty_boxes, _return_hairpin_stops, _end_every_hairpin, _join_beams_across_staves, _end_beams_at_printed_notes, _stay_within_the_bar, _run_on_in_one_voice, _complete_beams, _end_open_ties, _end_open_tuplets, _join_tuplets_within_a_tremolo, _spread_lone_arpeggios
    return any([_mend(repair, part.findall("measure")) for part in root.findall("part") for repair in repairs])


def leave_out_rest_signs_over_notes(root: ET.Element) -> bool:
    parts = [part.findall("measure") for part in root.findall("part")]
    sounding = {place for bars in parts for place, bar in enumerate(bars) if bar.find("note/pitch") is not None or bar.find("note/unpitched") is not None}
    signs = [(attributes, sign, place) for bars in parts for place, bar in enumerate(bars)
             for attributes in bar.findall("attributes") for sign in attributes.findall("measure-style[multiple-rest]")]
    wrong = [(attributes, sign) for attributes, sign, place in signs
             if (length := sign.findtext("multiple-rest").strip()).isdecimal() and any(place <= heard < place + int(length) for heard in sounding)]
    for attributes, sign in wrong:
        attributes.remove(sign)
    return bool(wrong)


def _mend(repair: Callable[[list[ET.Element]], bool], bars: list[ET.Element]) -> bool:
    try:
        return repair(bars)
    except ValueError:
        return False


def number(text: str | None) -> Fraction:
    if text and not NUMBER.fullmatch(text):
        raise ValueError(f"not a number: {text[:20]}")
    return Fraction(text or 0)


def beam_chords_once(bars: list[ET.Element]) -> bool:
    repeated = [(note, beam) for bar in bars for note in bar.findall("note") if note.find("chord") is not None for beam in note.findall("beam")]
    for note, beam in repeated:
        note.remove(beam)
    return bool(repeated)


def _drop_tempo_markers(bars: list[ET.Element]) -> bool:
    changed = False
    for bar in bars:
        for mark, following in zip(list(bar), [*list(bar)[1:], None]):
            if mark.tag != "direction" or _words(mark) not in ("T", "t") or {kind.tag for kind in mark.iterfind("direction-type/*")} != {"words"}:
                continue
            if mark.find("sound[@tempo]") is not None:
                for words in mark.iter("words"):
                    words.text = None
                changed = True
            elif (following is not None and following.tag == "direction" and not _words(following)
                  and following.find("sound[@tempo]") is not None and following.findtext("offset") == mark.findtext("offset")):
                bar.remove(mark)
                changed = True
    return changed


def _leave_out_empty_boxes(bars: list[ET.Element]) -> bool:
    empty = [words for bar in bars for words in bar.iter("words") if words.get("enclosure") and not (words.text or "").strip()]
    for words in empty:
        del words.attrib["enclosure"]
    return bool(empty)


def _words(direction: ET.Element) -> str:
    return "".join(words.text or "" for words in direction.iter("words")).strip()


@dataclass(eq=False)
class Sign:
    at: Fraction
    starts: bool
    bar: ET.Element
    direction: ET.Element
    element: ET.Element

    @property
    def number(self) -> str:
        return self.element.get("number", "1")

    @property
    def staff(self) -> str:
        return self.direction.findtext("staff", "1")

    @property
    def side(self) -> tuple[str, str]:
        return self.staff, self.direction.get("placement", "below")

    def remove(self) -> None:
        for kind in self.direction.findall("direction-type"):
            if self.element in list(kind):
                kind.remove(self.element)
                if not len(kind):
                    self.direction.remove(kind)
        if self.direction.find("direction-type") is None and self.direction.find("sound") is None:
            self.bar.remove(self.direction)


def signs_of(bars: list[ET.Element], kind: str) -> list[Sign]:
    signs = [Sign(time + number(element.findtext("offset")) / divisions, sign.get("type") != "stop", bar, element, sign)
             for bar, element, time, divisions in timed(bars) if element.tag == "direction" and element.find(f"direction-type/{kind}") is not None
             for sign in element.iter(kind) if sign.get("type") != "continue"]
    return sorted(signs, key=lambda sign: sign.at)


def timed(bars: list[ET.Element]) -> Iterator[tuple[ET.Element, ET.Element, Fraction, Fraction]]:
    divisions, begins = Fraction(1), Fraction(0)
    for bar in bars:
        time = end = onset = begins
        for element in bar:
            divisions = number(element.findtext("divisions")) or divisions
            if element.tag == "note" and element.find("chord") is None:
                onset = time
            yield bar, element, onset if element.tag == "note" else time, divisions
            time += advance(element) / divisions
            end = max(end, time)
        begins = end


def advance(element: ET.Element) -> Fraction:
    if element.tag not in ("note", "backup", "forward") or element.find("chord") is not None or element.find("grace") is not None:
        return Fraction(0)
    return number(element.findtext("duration")) * (-1 if element.tag == "backup" else 1)


@dataclass(eq=False)
class ShiftedStop:
    wedge: Sign
    named: Sign | None
    latest: Sign


def _return_hairpin_stops(bars: list[ET.Element]) -> bool:
    started: list[Sign] = []
    closing: dict[str, Sign] = {}
    runs: list[list[ShiftedStop]] = [[]]
    for wedge in sorted(signs_of(bars, "wedge"), key=lambda wedge: (wedge.at, wedge.starts)):
        if wedge.starts:
            started.append(wedge)
            closing[wedge.number] = wedge
            continue
        named = closing.pop(wedge.number, None)
        if len(started) > 1 and named is started[-2] and (wedge if wedge.direction.get("placement") else named).side == started[-1].side:
            runs[-1].append(ShiftedStop(wedge, named, started[-1]))
        elif runs[-1]:
            runs[-1].append(ShiftedStop(wedge, named, started[-1]))
            runs.append([])
    shifted = [run for run in runs if len(run) > SHIFTED_STOPS]
    for run in shifted:
        for stop in run[:-1]:
            stop.wedge.element.set("number", stop.latest.number)
            stop.wedge.element.attrib.pop("spread", None)
        _stop_before(run[0].latest, run[0].named)
        if run[-1].named is run[-2].latest:
            run[-1].wedge.remove()
    return bool(shifted)


def _stop_before(sign: Sign, unstopped: Sign) -> None:
    sign.bar.insert(list(sign.bar).index(sign.direction), _stop_of(unstopped, sign.direction.findall("offset")))


def _stop_of(unstopped: Sign, offsets: list[ET.Element]) -> ET.Element:
    stop = ET.Element("direction", {name: value for name, value in unstopped.direction.attrib.items() if name != "id"})
    ET.SubElement(ET.SubElement(stop, "direction-type"), "wedge", type="stop", number=unstopped.number)
    stop.extend([*offsets, *unstopped.direction.findall("staff")])
    return stop


def _end_open_tuplets(bars: list[ET.Element]) -> bool:
    return any([_end_tuplet_with_its_beam(note, bar) for bar in bars for note in _notes_with_an_open_tuplet(bar)])


def _notes_with_an_open_tuplet(bar: ET.Element) -> list[ET.Element]:
    begun: dict[tuple[str | None, str | None], ET.Element] = {}
    for note in bar.findall("note"):
        for sign in note.iterfind("notations/tuplet"):
            key = note.findtext("voice"), sign.get("number")
            if sign.get("type") == "start":
                begun[key] = note
            else:
                begun.pop(key, None)
    return list(dict.fromkeys(begun.values()))


def _end_tuplet_with_its_beam(note: ET.Element, bar: ET.Element) -> bool:
    def kind(other: ET.Element) -> tuple[str | None, bool]:
        return other.findtext("voice"), other.find("grace") is None

    notes = bar.findall("note")
    alike = [other for other in notes[notes.index(note):] if kind(other) == kind(note)]
    last = next((other for other in alike if other.findtext("beam[@number='1']") == "end"), None)
    if note.find("beam") is None or last is None or last.find("notations/tuplet[@type='stop']") is not None:
        return False
    ET.SubElement(ET.SubElement(last, "notations"), "tuplet", type="stop", number=note.find("notations/tuplet[@type='start']").get("number", "1"))
    return True


def _join_tuplets_within_a_tremolo(bars: list[ET.Element]) -> bool:
    changed = False
    for bar in bars:
        begun: dict[str | None, ET.Element] = {}
        for note in bar.findall("note"):
            voice, tremolo = note.findtext("voice"), note.find("notations/ornaments/tremolo")
            if tremolo is None or note.find("chord") is not None:
                continue
            if tremolo.get("type") == "start":
                begun[voice] = note
            elif tremolo.get("type") == "stop" and voice in begun and note.find("notations/tuplet[@type='start']") is not None:
                for joined, end in (begun.pop(voice), "stop"), (note, "start"):
                    for notations in joined.findall("notations"):
                        for sign in notations.findall(f"tuplet[@type='{end}']"):
                            notations.remove(sign)
                changed = True
    return changed


def _end_every_hairpin(bars: list[ET.Element]) -> bool:
    written: dict[tuple[str, str], list[Sign]] = {}
    for wedge in signs_of(bars, "wedge"):
        written.setdefault((wedge.staff, wedge.number), []).append(wedge)
    loudness = [sign for kind in ("wedge", "dynamics") for sign in signs_of(bars, kind) if sign.starts]
    return any([_end_hairpins(wedges, bars, loudness) for wedges in written.values()])


def _end_hairpins(wedges: list[Sign], bars: list[ET.Element], loudness: list[Sign]) -> bool:
    runs = [list(run) for _, run in groupby(_ends_of_open_hairpins_first(wedges), key=lambda wedge: wedge.starts)]
    if not wedges[0].starts:
        runs.insert(0, [])
    changed = False
    for starts, stops in zip_longest(runs[::2], runs[1::2], fillvalue=[]):
        near = [bars.index(following.bar) <= bars.index(wedge.bar) + 1 for wedge, following in pairwise(starts)]
        overlapping = starts[len(near) - near[::-1].index(False) if False in near else 0:]
        ends = [stop for stop in stops if starts and stop.at > overlapping[0].at][:len(overlapping)]
        for stop in stops:
            if stop not in ends:
                stop.remove()
        for wedge in starts[:len(starts) - len(ends)]:
            _stop_at_the_next_sign_or_leave_out(wedge, loudness)
        changed |= len(ends) != len(starts) or ends != stops
    return changed


def _ends_of_open_hairpins_first(wedges: list[Sign]) -> list[Sign]:
    ordered: list[Sign] = []
    running = 0
    for wedge in wedges:
        ends_an_earlier_one = not wedge.starts and running > 1 and ordered[-1].starts and ordered[-1].at == wedge.at
        ordered.insert(len(ordered) - ends_an_earlier_one, wedge)
        running = running + 1 if wedge.starts else max(running - 1, 0)
    return ordered


def _stop_at_the_next_sign_or_leave_out(unstopped: Sign, loudness: list[Sign]) -> None:
    following = [sign for sign in loudness if sign.bar is unstopped.bar and sign.staff == unstopped.staff and sign.at > unstopped.at]
    if following:
        _stop_before(min(following, key=lambda sign: sign.at), unstopped)
    else:
        unstopped.remove()


MOST_BAR_LINES_NOTE_BY_NOTE = 2


class NamedBeam(NamedTuple):
    notes: tuple[str, ...]
    note_by_note: bool


@dataclass(eq=False)
class Item:
    onset: Fraction
    length: Fraction
    note: ET.Element
    chord: list[ET.Element] = field(default_factory=list)
    beat: tuple[int, Fraction] = (0, Fraction(0))
    after_rest: bool = False

    @property
    def beam(self) -> str | None:
        return _level(self.note, 1)

    @property
    def heads(self) -> list[ET.Element]:
        return [self.note, *self.chord]

    @property
    def printed(self) -> bool:
        return any(head.get("print-object") != "no" for head in self.heads)

    @property
    def hidden_rest(self) -> bool:
        return self.note.find("rest") is not None and self.note.get("print-object") == "no"

    @property
    def end(self) -> Fraction:
        return self.onset + self.length


def _level(note: ET.Element, number: int) -> str | None:
    return next((beam.text for beam in note.findall("beam") if beam.get("number", "1") == str(number)), None)


def _stretches(bar: ET.Element) -> list[list[Item]]:
    stretches: list[list[Item]] = []
    latest: dict[str, list[Item]] = {}
    time, item = Fraction(0), None
    for element in bar:
        if element.tag == "note" and element.find("grace") is None:
            if element.find("chord") is not None:
                if item:
                    item.chord.append(element)
                continue
            voice = element.findtext("voice", "1")
            item = Item(time, advance(element), element)
            if voice not in latest or abs(latest[voice][-1].end - time) >= max(latest[voice][-1].length, Fraction(1)):
                latest[voice] = []
                stretches.append(latest[voice])
            latest[voice].append(item)
        time += advance(element)
    return stretches


def _join_beams_across_staves(bars: list[ET.Element]) -> bool:
    return any([_join_beams_in(bar) for bar in bars])


def _join_beams_in(bar: ET.Element) -> bool:
    stretches = _stretches(bar)
    changed = False
    for away in stretches:
        for run in _unopened_runs(away):
            for home in stretches:
                if home is not away and _splice(bar, run, home):
                    changed = True
                    break
    return changed


def _unopened_runs(stretch: list[Item]) -> list[list[Item]]:
    runs: list[list[Item]] = []
    opened = False
    for item in stretch:
        if item.beam in ("continue", "end") and not opened:
            if runs and runs[-1][-1].end == item.onset and runs[-1][-1].beam == "continue":
                runs[-1].append(item)
            else:
                runs.append([item])
        else:
            opened = item.beam in ("begin", "continue")
    return runs


def _splice(bar: ET.Element, run: list[Item], home: list[Item]) -> bool:
    before = next((item for item in home if item.end == run[0].onset), None)
    gap = [item for item in home if run[0].onset <= item.onset < run[-1].end]
    if (before is None or before.beam not in ("begin", "continue") or before.note.findtext("staff") == run[0].note.findtext("staff")
            or not gap or not all(item.hidden_rest for item in gap) or gap[-1].end < run[-1].end):
        return False
    children = list(bar)
    place = children.index(gap[0].note)
    if children[place:place + len(gap)] != [item.note for item in gap]:
        return False
    moved = [note for item in run for note in (item.note, *item.chord)]
    for item in run:
        bar.insert(list(bar).index(item.note), _forward(item.length, item.note))
    for note in moved:
        bar.remove(note)
        for voice in note.findall("voice"):
            voice.text = before.note.findtext("voice", "1")
    place = list(bar).index(gap[0].note)
    for item in gap:
        bar.remove(item.note)
    if gap[-1].end > run[-1].end:
        moved.append(_forward(gap[-1].end - run[-1].end, before.note))
    for offset, element in enumerate(moved):
        bar.insert(place + offset, element)
    home[home.index(gap[0]):home.index(gap[-1]) + 1] = run
    return True


def _forward(length: Fraction, note: ET.Element) -> ET.Element:
    forward = ET.Element("forward")
    ET.SubElement(forward, "duration").text = f"{float(length):.12g}"
    forward.extend(copy.deepcopy(child) for child in note if child.tag in ("voice", "staff"))
    return forward


def _end_beams_at_printed_notes(bars: list[ET.Element]) -> bool:
    printed = {(place, item.onset, *_line(head)) for place, bar in enumerate(bars) for items in _voices(bar).values() for item in items
               for head in item.heads if head.get("print-object") != "no" and head.find("pitch") is not None}
    changed = False
    for beam in _beams(bars, True):
        on_paper = [place for place, item in enumerate(beam) if item.printed or any((item.beat[0], item.onset, *_line(head)) in printed for head in item.heads)]
        kept = range(on_paper[0], on_paper[-1] + 1) if any(item.printed for item in beam) else ()
        for item in (item for place, item in enumerate(beam) if place not in kept):
            for mark in item.note.findall("beam"):
                item.note.remove(mark)
                changed = True
    return changed


def _line(note: ET.Element) -> tuple[str, str | None, str | None]:
    return note.findtext("staff", "1"), note.findtext("pitch/step"), note.findtext("pitch/octave")


def _stay_within_the_bar(bars: list[ET.Element]) -> bool:
    changed = False
    for bar in bars:
        timed = [element for element in bar if element.tag in ("note", "backup", "forward")]
        ends = list(accumulate(map(advance, timed)))
        for index, back in enumerate(timed):
            before_the_bar = -ends[index]
            if back.tag != "backup" or before_the_bar <= 0:
                continue
            until_the_next = takewhile(lambda element: element.tag != "backup", islice(timed, index + 1, None))
            returning = [element for element in until_the_next if element.tag == "forward"]
            if sum(map(advance, returning)) < before_the_bar:
                continue
            _shorten(back, before_the_bar)
            for forward in returning:
                paid = min(advance(forward), before_the_bar)
                _shorten(forward, paid)
                before_the_bar -= paid
            changed = True
    return changed


def _shorten(element: ET.Element, by: Fraction) -> None:
    length = element.find("duration")
    length.text = f"{float(number(length.text) - by):.12g}"


def _run_on_in_one_voice(bars: list[ET.Element]) -> bool:
    changed, divisions = False, Fraction(1)
    for bar in bars:
        divisions = number(bar.findtext("attributes/divisions")) or divisions
        timed = [element for element in bar if element.tag in ("note", "backup", "forward")]
        sounding: list[ET.Element] = []
        beam_overlaps = False
        for element, following in zip(timed, timed[1:]):
            if element.tag == "note":
                beam_overlaps &= _level(element, 1) != "begin"
                sounding = [*sounding, element] if element.find("chord") is not None else [element]
                continue
            held = [note for note in sounding if note.find("duration") is not None]
            if (element.tag == "backup" and held and following.tag == "note" and following.findtext("voice", "1") == sounding[0].findtext("voice", "1")
                    and -advance(element) < min(number(note.findtext("duration")) for note in held)):
                rounded, mark = -advance(element) <= TOLERANCE * divisions, _level(sounding[0], 1)
                if rounded or _level(following, 1) and (mark in ("begin", "continue") or mark == "end" and beam_overlaps):
                    beam_overlaps |= not rounded
                    for note in held:
                        _shorten(note, -advance(element))
                    bar.remove(element)
                    changed = True
            sounding = []
    return changed


def _complete_beams(bars: list[ET.Element]) -> bool:
    marks = Counter(beam.text for bar in bars for beam in bar.iterfind("note/beam"))
    ends_are_written = 2 * marks["end"] > marks["begin"]
    changed = False
    for beam in _beams(bars, ends_are_written):
        whole = beam[0].beam == "begin" and beam[-1].beam == "end"
        for group in [beam] if whole else _ended_at_rests_and_bar_lines(beam):
            changed |= _complete(group)
    return changed


def take_beams_over_bar_lines(bars: list[ET.Element]) -> list[tuple[list[ET.Element], int]]:
    try:
        beams = _beams(bars, True)
    except ValueError:
        return []
    over = [([item.note for item in beam], bar_lines) for beam in beams if (bar_lines := beam[-1].beat[0] - beam[0].beat[0])]
    for note in chain(*(notes for notes, _ in over)):
        for mark in note.findall("beam"):
            note.remove(mark)
    return over


def beams_by_name(beams: list[tuple[list[ET.Element], int]]) -> list[NamedBeam]:
    return [NamedBeam(tuple(note.get("id") for note in notes), bar_lines <= MOST_BAR_LINES_NOTE_BY_NOTE and len({note.findtext("staff", "1") for note in notes}) == 1)
            for notes, bar_lines in beams]


def place_beams(mei: str, beams: list[NamedBeam]) -> str:
    drawn = set(re.findall(r'<note\b[^>]*\bxml:id="([^"]+)"', mei))
    for beam in beams:
        names = [f"#{name}" for name in beam.notes if name in drawn]
        if len(names) > 1:
            between = f' plist="{" ".join(names)}"' if beam.note_by_note else ""
            mei = add_to_bar(mei, names[0][1:], f'<beamSpan startid="{names[0]}" endid="{names[-1]}"{between} />')
    return mei


def _beams(bars: list[ET.Element], across_bar_lines: bool) -> list[list[Item]]:
    sung = any(bar.find("note/lyric") is not None for bar in bars)
    beams: list[list[Item]] = []
    reaching: dict[tuple[str, int], list[Item]] = {}
    divisions, meter = Fraction(1), (4, 4)
    for place, bar in enumerate(bars):
        divisions = number(bar.findtext("attributes/divisions")) or divisions
        meter = musicxml_meter(bar.find("attributes/time")) or meter
        before, reaching = reaching, {}
        for voice, items in _voices(bar).items():
            beam, rested = before.get(voice, []), False
            for item in items:
                item.beat = place, item.onset // (beat_length(*meter) * divisions)
                if item.beam not in ("begin", "continue", "end"):
                    rested = item.note.find("rest") is not None
                    beam = beam if rested else []
                    continue
                item.after_rest, rested = rested, False
                only_ends = beam and beam[0].beam == "end" and beam[-1].beat == item.beat and not sung
                if not beam or item.beam == "begin" or beam[-1].beam == "end" and not only_ends:
                    beam = []
                    beams.append(beam)
                beam.append(item)
            if across_bar_lines and bar.find("barline/repeat[@direction='backward']") is None:
                reaching[voice] = beam
    return beams


def _voices(bar: ET.Element) -> dict[tuple[str, int], list[Item]]:
    voices: dict[tuple[str, int], list[Item]] = {}
    for stretch in _stretches(bar):
        voice = stretch[0].note.findtext("voice", "1")
        line = next(line for line in count() if (voice, line) not in voices or voices[voice, line][-1].end <= stretch[0].onset)
        voices.setdefault((voice, line), []).extend(stretch)
    return voices


def _ended_at_rests_and_bar_lines(beam: list[Item]) -> list[list[Item]]:
    groups = [[beam[0]]]
    for item, following in zip(beam, beam[1:]):
        if following.beat[0] != item.beat[0] or following.after_rest and following.beat != item.beat:
            groups.append([])
        groups[-1].append(following)
    return groups


def _complete(group: list[Item]) -> bool:
    changed = False
    if len(group) == 1:
        for beam in group[0].note.findall("beam"):
            group[0].note.remove(beam)
        return True
    inside = [item for item in group[1:-1] if item.beam != "continue"]
    for item, mark in ((group[0], "begin"), *((item, "continue") for item in inside), (group[-1], "end")):
        for beam in item.note.findall("beam"):
            if beam.text in ("begin", "continue", "end") and beam.text != mark:
                beam.text = mark
                changed = True
    return changed


@dataclass(eq=False)
class Tone:
    note: ET.Element
    bar: int
    onset: Fraction
    end: Fraction

    @property
    def pitch(self) -> tuple[str | None, Fraction, str | None]:
        return self.note.findtext("pitch/step"), number(self.note.findtext("pitch/alter")), self.note.findtext("pitch/octave")

    @property
    def staff(self) -> str:
        return self.note.findtext("staff", "1")

    @property
    def voice(self) -> str:
        return self.note.findtext("voice", "1")

    def tied(self, side: str) -> bool:
        return any(tie.get("type") == side for tie in [*self.note.findall("tie"), *self.note.findall("notations/tied")])


def _end_open_ties(bars: list[ET.Element]) -> bool:
    places = {bar: place for place, bar in enumerate(bars)}
    notes = [(places[bar], note, onset, divisions) for bar, note, onset, divisions in timed(bars) if note.tag == "note"]
    grace_notes = {(onset, note.findtext("staff", "1")) for _, note, onset, _ in notes if note.find("grace") is not None}
    tones = [Tone(note, bar, onset, end) for bar, note, onset, divisions in notes
             if note.find("pitch/octave") is not None and note.find("grace") is None and note.find("cue") is None
             and note.get("print-object") != "no" and (end := onset + number(note.findtext("duration")) / divisions) > onset]
    starting: dict[tuple, list[Tone]] = {}
    for tone in tones:
        starting.setdefault((tone.staff, tone.pitch), []).append(tone)
    held = {(tone.end, tone.pitch) for tone in tones if tone.tied("start")}
    unclaimed = {place for tone in tones if tone.tied("stop") and (tone.onset, tone.pitch) not in held for place in (tone.onset, (tone.bar, tone.pitch))}
    changed = False
    for tone in tones:
        following = [other for other in starting.get((tone.staff, tone.pitch), []) if 0 <= other.onset - tone.end <= ROUNDED and other.onset > tone.onset] if tone.tied("start") else []
        ends = [other for other in following if other.voice == tone.voice] or following
        if len(ends) != 1 or any(other.tied("stop") for other in following) or (tone.end, tone.staff) in grace_notes:
            continue
        if not unclaimed.isdisjoint([tone.end, (tone.bar, tone.pitch), (tone.bar + 1, tone.pitch)]):
            continue
        goes_back = ends[0].bar > tone.bar and bars[tone.bar].find("barline/repeat[@direction='backward']") is not None
        if goes_back or ends[0].note.find("lyric/text") is not None:
            continue
        _write_tied(tone.note, "start")
        _write_tied(ends[0].note, "stop")
        changed = True
    return changed


def _write_tied(note: ET.Element, side: str) -> None:
    if note.find(f"notations/tied[@type='{side}']") is None:
        notations = _notations(note)
        notations.insert(0 if side == "stop" else len(notations), ET.Element("tied", type=side))


def _notations(note: ET.Element) -> ET.Element:
    printed = [notations for notations in note.findall("notations") if notations.get("print-object") != "no"]
    return printed[0] if printed else ET.SubElement(note, "notations")


def _spread_lone_arpeggios(bars: list[ET.Element]) -> bool:
    starting: dict[Fraction, list[ET.Element]] = {}
    for _, note, onset, _ in timed(bars):
        if note.find("pitch") is not None and note.find("grace") is None:
            starting.setdefault(onset, []).append(note)
    changed = False
    for notes in starting.values():
        signs = {note: sign for note in notes for sign in note.iterfind("notations/*") if sign.tag in ("arpeggiate", "non-arpeggiate")}
        if len({sign.tag for sign in signs.values()}) > 1:
            continue
        for note, sign in signs.items():
            others = [other for other in notes if other is not note and other.get("print-object") != "no"]
            if any(other.findtext("voice", "1") == note.findtext("voice", "1") or other in signs and _number(signs[other]) == _number(sign) for other in others):
                continue
            beside = [other for other in others if other.findtext("staff", "1") == note.findtext("staff", "1")] or others
            signed = [signs[other] for other in beside if other in signs]
            if signed:
                sign.set("number", _number(signed[0]))
            else:
                for other in beside:
                    _notations(other).append(copy.deepcopy(sign))
            changed |= bool(beside)
    return changed


def _number(sign: ET.Element) -> str:
    return sign.get("number", "1")
