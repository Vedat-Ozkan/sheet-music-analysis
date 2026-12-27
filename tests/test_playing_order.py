import xml.etree.ElementTree as ET
from itertools import pairwise
from pathlib import Path

import pytest

from engine.export import export_midi
from engine.performance import marked_index, perform
from engine.playing_order import PlayedAgain, movement_by_movement
from engine.render import musicxml_text
from engine.score import midi
from tests.test_performance import onsets

DATA = Path(__file__).parent / "data"
MINUET = DATA / "movements/haydn-op20-4-end-of-the-variations-minuet-and-start-of-the-finale-openscore.mxl"
FIVE_MOVEMENTS = DATA / "movements/haydn-op1-1-openscore.mxl"
MINUET_WITHOUT_FINE = DATA / "movements/mozart-k465-minuet-trio-and-start-of-the-finale-openscore.mxl"
TWO_SIGNS = DATA / "movements/busoni-op26-third-movement-and-start-of-the-finale-openscore.mxl"
FIVE_VERSES = DATA / "movements/thys-petit-negre-openscore.mxl"
CHANSON = DATA / "rests/grandval-chanson-rest-of-four-bars-openscore.musicxml"
WIEGENLIED = DATA / "later_parts/schubert-des-baches-wiegenlied-openscore.mxl"
AVON = DATA / "song_names/arne-love-relapsd-openscore.mxl"
NACHTS = DATA / "song_names/cornelius-nachts-openscore.mxl"


def names(first: int, last: int) -> list[str]:
    return [str(number) for number in range(first, last + 1)]


def order(path: Path) -> list[str]:
    return [bar.name for bar in marked_index(path.read_bytes()).played]


def played_from_to(path: Path) -> list[tuple[int, int]]:
    index = marked_index(path.read_bytes())
    place = {segment.id: number for number, segment in enumerate((segment for bar in index.measures for segment in bar.segments), start=1)}
    order = [place[segment.id] for bar in index.played for segment in bar.segments]
    starts = [0, *(later for later in range(1, len(order)) if order[later] != order[later - 1] + 1), len(order)]
    return [(order[first], order[after - 1]) for first, after in pairwise(starts)]


def struck(path: Path, bars: tuple[int, int]) -> list[int]:
    return sorted(pitch for _, pitch, _ in onsets(export_midi(path.read_bytes(), bars)))


def written(path: Path, bars: tuple[int, int]) -> list[int]:
    return sorted(note.pitch for note in perform(marked_index(path.read_bytes()), bars)[0])


def test_after_the_trio_the_minuet_comes_back_alone_and_the_next_movement_follows():
    played = order(MINUET)
    assert played[-25:] == names(4, 24) + names(41, 44)
    assert played.count("41") == 1


def test_a_repeat_goes_back_to_the_beginning_of_its_own_movement():
    played = order(MINUET)
    assert played[:21] == names(1, 12) + names(4, 12)
    assert [played.count(bar) for bar in names(1, 3)] == [1, 1, 1]


def test_a_repeat_without_a_start_sign_goes_back_to_where_its_trio_or_movement_begins():
    first_movement, minuet, trio = [(1, 25), (1, 64), (26, 74)], [(65, 98), (75, 112)], [(99, 126), (113, 126)]
    minuet_again, second_minuet_again, finale = [(65, 98)], [(169, 195), (197, 197)], [(215, 241), (215, 282), (242, 282)]
    second_minuet_and_trio = [(127, 181), (169, 196), (182, 195), (197, 205), (198, 213), (206, 212), (214, 214)]
    assert played_from_to(FIVE_MOVEMENTS) == (first_movement + minuet + trio + minuet_again + second_minuet_and_trio + second_minuet_again + finale)


def test_after_a_trio_the_minuet_comes_back_alone_also_when_no_fine_is_marked():
    minuet, trio, finale = [(1, 21), (1, 65), (22, 82)], [(66, 107), (83, 107)], [(108, 115)]
    assert played_from_to(MINUET_WITHOUT_FINE) == minuet + trio + [(1, 65)] + finale


def test_a_dal_segno_goes_back_to_the_sign_it_names():
    assert played_from_to(TWO_SIGNS) == [(1, 41), (2, 37), (42, 218), (3, 37), (42, 143), (219, 266)]


def test_a_dal_segno_whose_sign_is_missing_stays_in_its_movement():
    root = ET.fromstring(musicxml_text(TWO_SIGNS.read_bytes()))
    ET.SubElement(root.find("part").findall("measure")[264], "sound", dalsegno="segno3")
    finale = 262
    assert movement_by_movement(ET.tostring(root, encoding="unicode"))[1][-1] == PlayedAgain(264, finale, 264)


def test_a_dal_segno_finds_its_sign_and_its_end_also_before_an_earlier_jump():
    verses = [(51, 83), (39, 51), (84, 117), (39, 51), (118, 151), (39, 51), (152, 197)]
    assert played_from_to(FIVE_VERSES)[-len(verses):] == verses


def test_the_upbeat_of_a_repeated_section_is_played_each_time_and_only_then():
    index = marked_index(AVON.read_bytes())
    assert [bar.name for bar in index.played] == names(0, 39) + ["14"] + names(15, 65)
    whole, upbeat = index.bar("14"), index.played[40]
    assert upbeat.sounding_length == whole.sounding_length - whole.segments[1].start == 1
    assert [event.pitch for event in upbeat.events] == [event.pitch for event in whole.events if event.onset >= whole.segments[1].start]


@pytest.mark.parametrize("chorale, bar", [("168.6", "4"), ("303", "4"), ("84.5", "5")])
def test_a_repeat_that_ends_inside_a_bar_leaves_the_rest_of_the_bar_for_the_second_time(chorale, bar):
    index = marked_index((DATA / f"part_writing_bwv{chorale}.musicxml").read_bytes())
    first, second = (played for played in index.played if played.name == bar)
    assert first.sounding_length == index.bar(bar).segments[1].start < second.sounding_length


def test_the_bars_of_a_rest_written_with_a_number_are_all_waited_for():
    index = marked_index(CHANSON.read_bytes())
    assert {bar.name for bar in index.played} == {bar.name for bar in index.measures}


@pytest.mark.parametrize("path, bars", [(MINUET, (41, 44)), (MINUET, (30, 42)), (WIEGENLIED, (18, 24)), (WIEGENLIED, (8, 12))])
def test_an_excerpt_that_leaves_part_of_a_repeat_out_is_played_once_as_written(path, bars):
    assert struck(path, bars) == written(path, bars)


def test_an_excerpt_that_holds_a_whole_repeat_repeats_it():
    assert len(struck(MINUET, (4, 24))) > len(written(MINUET, (4, 24)))


def test_an_excerpt_that_is_a_whole_repeat_is_played_each_time():
    assert len(struck(WIEGENLIED, (5, 22))) == 4 * len(written(WIEGENLIED, (5, 22)))


def test_an_excerpt_sounds_the_notes_held_into_its_first_bar():
    index = marked_index(NACHTS.read_bytes())
    before, first = index.bar("10"), index.bar("11")
    held = {midi(event.pitch) for event in before.events if event.tied and event.onset + event.duration == before.length}
    assert len(held & {midi(event.pitch) for event in first.events if event.pitch and event.onset == 0}) == 4
    notes, _, opening = perform(index, (first.number, first.number + 1))
    assert held <= {note.pitch for note in notes if note.start == opening}
