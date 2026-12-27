import re
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import music21
import pytest

from engine.broken_marks import mend_marks
from engine.export import export_midi
from engine.render import _spread_ties, load_toolkit, musicxml_text, score_index
from engine.score import ScoreIndex
from tests.data_files import data_files
from tests.test_performance import onsets

DATA = Path(__file__).parent / "data"
CORPUS = Path(music21.__file__).parent / "corpus"
MADRIGAL = CORPUS / "monteverdi/madrigal.4.9.mxl"
QUARTET = CORPUS / "beethoven/opus18no4.mxl"


def passage(path: Path, first: int, last: int) -> bytes:
    root = ET.fromstring(musicxml_text(path.read_bytes()))
    for part in root.findall("part"):
        bars = part.findall("measure")
        attributes = [found for bar in bars[:first] if (found := bar.find("attributes")) is not None]
        for bar in bars[:first - 1] + bars[last:]:
            part.remove(bar)
        if bars[first - 1].find("attributes") is None:
            bars[first - 1].insert(0, attributes[0])
    return ET.tostring(root)


def ties(score: bytes) -> list[tuple]:
    notes = {event.id: (measure.name, event.staff, event.pitch, float(event.onset)) for measure in score_index(score).measures for event in measure.events}
    drawn = re.findall(r'<tie\b[^>]*startid="#([^"]+)"[^>]*endid="#([^"]+)"', load_toolkit(score).getMEI())
    return sorted((notes[first], notes[last]) for first, last in drawn)


def in_the_next_bar(bar: str, staff: int, pitch: str, onset: float) -> tuple:
    return (bar, staff, pitch, onset), (str(int(bar) + 1), staff, pitch, 0.0)


@pytest.mark.parametrize("path,first,last,held", [
    (MADRIGAL, 1, 14, [in_the_next_bar("9", 1, "C5", 2.0), in_the_next_bar("9", 2, "A4", 2.0), in_the_next_bar("9", 5, "A2", 2.0)]),
    (QUARTET, 61, 61, [(("61", staff, pitch, 1.5), ("61", staff, pitch, 2.0)) for staff, pitch in enumerate(("Bb5", "Eb4", "Bb3", "G3"), 1)]),
    (CORPUS / "schumann_clara/opus17/movement3.xml", 76, 77, [
        in_the_next_bar("76", 1, "G4", 0.0), in_the_next_bar("76", 2, "G2", 1.5), in_the_next_bar("76", 2, "G3", 1.5),
        (("77", 1, "C4", 1.5), ("77", 1, "C4", 2.5))]),
    (CORPUS / "schumann_robert/opus48no2.mxl", 5, 5, [(("5", 3, "E4", 0.0), ("5", 3, "E4", 1.0))]),
], ids=["no end in the file", "only the sounding tie in the file", "ends in another voice", "none from a hidden cue note"])
def test_a_tie_without_an_end_is_drawn_to_the_same_note_that_follows(path, first, last, held):
    assert ties(passage(path, first, last)) == held


@pytest.mark.parametrize("path,first,last", [
    (CORPUS / "schumann_clara/opus17/movement3.xml", 62, 64),
    (CORPUS / "monteverdi/madrigal.4.1.mxl", 107, 108),
    (QUARTET, 138, 138),
], ids=["another note follows", "the next note has its own syllable", "grace notes stand between"])
def test_a_tie_without_a_sure_end_stays_as_it_is(path, first, last):
    assert ties(passage(path, first, last)) == []


@pytest.mark.parametrize("whole,broken", [(r"<octave>\d</octave>", ""), (r"<duration>\d+</duration>", ""), ("<divisions>", "<divisions>-")],
                         ids=["no octave", "no duration", "negative divisions"])
def test_notes_without_a_pitch_or_a_length_are_not_tied(whole, broken):
    damaged = ET.fromstring(re.sub(whole, broken, passage(QUARTET, 61, 61).decode()))
    mend_marks(damaged)
    assert damaged.find(".//tied[@type='stop']") is None


def test_a_held_note_is_struck_once_and_needs_no_second_sign():
    quartet = passage(QUARTET, 61, 61)
    assert len(onsets(export_midi(quartet))) == len({(e.staff, e.onset) for e in score_index(quartet).measures[0].events if e.pitch}) - 4
    page = load_toolkit(passage(MADRIGAL, 40, 41)).getMEI()
    assert len(re.findall(r'<accid\b[^>]*\baccid="', page)) == 1


@pytest.mark.parametrize("path", [
    *(CORPUS / name for name in ("monteverdi/madrigal.4.2.mxl", "monteverdi/madrigal.4.9.mxl", "trecento/PMFC_06_8-In Verde Prato.xml",
                                 "beach/prayer_of_a_tired_child.musicxml", "schumann_clara/opus17/movement3.xml")),
    *(path for path in data_files("**/*.m*xl") if "users" not in path.parts),
], ids=lambda path: path.stem)
def test_no_tie_is_left_open_before_its_own_note(path):
    mei = load_toolkit(path.read_bytes()).getMEI()
    begins, after, events = Fraction(0), {}, {}
    for measure in ScoreIndex(mei).measures:
        for event in measure.events:
            if not event.grace:
                events[event.id] = event, begins + event.onset + event.duration
                after[event.staff, event.pitch, begins + event.onset] = measure.name
        begins += measure.length
    drawn = re.findall(r'<tie\b[^>]*startid="#([^"]+)"(?:[^>]*endid="#([^"]+)")?', mei)
    open_ties = [first for first, last in drawn if last in ("", first)]
    assert [place for tie in open_ties if tie in events and (place := after.get((events[tie][0].staff, events[tie][0].pitch, events[tie][1])))] == []


@pytest.mark.parametrize("path,first,last", [
    (DATA / "triplet_brahms_fruhlingstrost.musicxml", ("9", 3, "A1", 6.5), ("10", 3, "A1", 0.0)),
    (DATA / "triplet_brahms_fruhlingstrost.musicxml", ("10", 3, "A1", 6.0), ("11", 3, "A1", 0.0)),
    (DATA / "hidden_keys/zumsteeg-religion-openscore.mxl", ("13", 2, "E4", 1.5), ("13", 2, "E4", 2.0)),
    (DATA / "part_metres/debussy-le-jet-d-eau-openscore.mxl", ("30", 3, "A4", 0.5), ("30", 2, "A4", 1.0)),
    (DATA / "movements/choral-songs-02-invalid-page-1.mxl", ("15", 2, "F5", 1.0), ("15", 2, "F5", 5.0)),
    (CORPUS / "haydn/opus74no1/movement2.mxl", ("96", 2, "G4", 0.0), ("96", 2, "G4", 0.0)),
], ids=["a voice longer than its bar", "the next tie of that voice", "an end in another voice", "an end on the other staff", "three notes held one after another", "a small note and its chord"])
def test_a_tie_joins_the_two_notes_the_file_ties(path, first, last):
    assert [end for start, end in ties(path.read_bytes()) if start == first] == [last]


def test_one_end_is_not_given_to_two_ties():
    assert [start for start, _ in ties((DATA / "ties/written-by-us-small-chord-after-a-tie.musicxml").read_bytes()) if start[2:] == ("C5", 1.0)] == []


@pytest.mark.parametrize("whole,broken", [(r"<alter>[^<]*</alter>", "<alter>x</alter>"), ("<step>A</step>", "<step>x</step>")], ids=["no number", "no such note"])
def test_a_note_that_cannot_be_read_costs_no_tie(whole, broken):
    score = (DATA / "triplet_brahms_fruhlingstrost.musicxml").read_text()
    mei = load_toolkit(re.sub(whole, broken, score).encode()).getMEI()
    assert len(re.findall(r'<tie\b[^>]*endid="#', mei)) == len(re.findall(r"<tie\b", mei)) == 32


def test_the_outer_ties_of_a_chord_bend_apart():
    score = (DATA / "ties/written-by-us-small-chord-after-a-tie.musicxml").read_bytes()
    pitch = {event.id: event.pitch for event in score_index(score).measures[0].events if event.onset == Fraction(3, 2)}
    ties = [dict(re.findall(r'([\w:.]+)="([^"]*)"', tie)) for tie in re.findall(r"<tie\b[^>]*/>", load_toolkit(score).getMEI())]
    sides = {pitch[tie["startid"][1:]]: tie.get("curvedir") for tie in ties if tie["startid"][1:] in pitch}
    assert (sides["C4"], sides["C5"]) == ("below", "above")


def test_a_tie_without_an_end_takes_no_side_from_the_others():
    ties = re.findall(r"<tie\b[^>]*/>", load_toolkit((DATA / "ties/written-by-us-small-chord-after-a-tie.musicxml").read_bytes()).getMEI())
    endless = [tie for tie in ties if "endid" not in tie]
    assert len(endless) == 2 and not any("curvedir" in tie for tie in endless)


def test_the_sides_of_ties_on_one_pitch_do_not_hang_on_their_names():
    mei = re.sub(r'(<tie\b[^>]*?)\s*curvedir="[^"]*"', r"\1", load_toolkit((DATA / "piano/schubert-coronach-openscore.mxl").read_bytes()).getMEI())

    def sides(names) -> list[str | None]:
        renamed = re.sub(r'<tie xml:id="[^"]*"', lambda _: f'<tie xml:id="tie-{next(names):04}"', mei)
        return [side[1] if (side := re.search(r'curvedir="(\w+)"', tie)) else None for tie in re.findall(r"<tie\b[^>]*/>", _spread_ties(renamed))]

    assert sides(iter(range(9999))) == sides(iter(range(9999, 0, -1)))
