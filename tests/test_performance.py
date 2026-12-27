import re
from collections import Counter
from fractions import Fraction
from pathlib import Path

import pytest
from music21 import midi

from engine.export import export_midi
from engine import notes as note_list
from engine.performance import marked_index, perform, performance_text
from engine.score import midi as midi_number

DATA = Path(__file__).parent / "data"
NOCTURNE = DATA / "chopin_nocturne_op9_no2_pdmx.mxl"

NOTE_ON, NOTE_OFF, CONTROLLER = midi.ChannelVoiceMessages.NOTE_ON, midi.ChannelVoiceMessages.NOTE_OFF, midi.ChannelVoiceMessages.CONTROLLER_CHANGE


def timeline(data: bytes) -> list[tuple[int, midi.MidiEvent]]:
    file = midi.MidiFile()
    file.readstr(data)
    now, found = 0, []
    for event in file.tracks[0].events:
        if isinstance(event, midi.DeltaTime):
            now += event.time
        else:
            found.append((now, event))
    return found


def onsets(data: bytes) -> list[tuple[int, int, int]]:
    return [(time, event.pitch, event.velocity) for time, event in timeline(data) if event.type == NOTE_ON]


@pytest.fixture(scope="module")
def nocturne():
    return NOCTURNE.read_bytes()


@pytest.fixture(scope="module")
def opening(nocturne):
    return export_midi(nocturne, (1, 8))


def test_only_the_chosen_bars_are_played(opening):
    assert 48_000 < timeline(opening)[-1][0] < 52_000


def test_the_sustain_pedal_is_kept(opening):
    pedal = [event.parameter2 for _, event in timeline(opening) if event.type == CONTROLLER and event.parameter1 == 64]
    assert 127 in pedal and 0 in pedal


def test_dynamics_and_hairpins_change_the_loudness(opening):
    assert len({velocity for _, _, velocity in onsets(opening)}) > 5


def fast_runs(notes, lowest, slowest=130):
    top = [(time, pitch) for time, pitch, _ in notes if pitch >= lowest]
    runs, current = [], [top[0][1]]
    for (before, previous), (time, pitch) in zip(top, top[1:]):
        if 40 <= time - before <= slowest and abs(pitch - previous) <= 3:
            current.append(pitch)
        else:
            if len(current) > 2:
                runs.append(current)
            current = [pitch]
    return runs + [current] * (len(current) > 2)


def test_ornaments_are_played_out(nocturne):
    starts = [run[:4] for run in fast_runs(onsets(export_midi(nocturne)), 70)]
    assert any(start[:3] == [77, 79, 77] for start in starts)
    assert [75, 74, 75, 77] in starts
    assert any(start[:3] == [75, 77, 75] for start in starts)


@pytest.fixture(scope="module")
def bach_trills():
    return [run[:2] for run in fast_runs(onsets(export_midi((DATA / "ornament_accidentals.musicxml").read_bytes())), 60)]


def test_a_trill_in_bach_starts_on_the_upper_note(bach_trills):
    assert bach_trills[2] == [65, 64]


def test_an_accidental_earlier_in_the_bar_raises_the_upper_note(bach_trills):
    assert bach_trills[0] == [66, 64]


def test_an_accidental_printed_on_the_trill_sets_the_upper_note(bach_trills):
    assert bach_trills[1] == [70, 69]


def test_a_romantic_turn_starts_on_its_note_and_dips_a_semitone_below():
    runs = fast_runs(onsets(export_midi((DATA / "chopin_nocturne_op9_no2.mxl").read_bytes(), (1, 4))), 70, slowest=200)
    assert [72, 73, 72, 71, 72] in [run[:5] for run in runs]


def test_a_turn_dips_a_semitone_below_unless_the_score_prints_another_note():
    runs = fast_runs(onsets(export_midi((DATA / "ornament_accidentals.musicxml").read_bytes())), 60, slowest=300)
    assert [71, 69, 68, 69] in [run[:4] for run in runs]
    assert [74, 72, 70, 72] in [run[:4] for run in runs]


def read_text(text):
    notes, now, velocity = [], 0, None
    for token in text.split()[1:]:
        if token[0] == "v":
            velocity = int(token[1:])
            continue
        delta, length, pitch = (int(part) for part in token.split("."))
        now += delta * 10
        notes.append((now, now + length * 10, pitch, velocity))
    return notes


def test_the_performance_text_holds_the_same_notes_as_the_midi(nocturne, opening):
    played = read_text(performance_text(marked_index(nocturne), (1, 8)))
    midi = sorted(onsets(opening), key=lambda note: (note[0], note[1]))
    assert [pitch for _, _, pitch, _ in played] == [pitch for _, pitch, _ in midi]
    assert all(abs(start - time) <= 10 for (start, *_), (time, _, _) in zip(played, midi))


def test_notes_released_under_the_pedal_ring_until_it_lifts(nocturne):
    lengths = [end - start for start, end, _, _ in read_text(performance_text(marked_index(nocturne), (1, 1)))]
    assert max(lengths) >= 2_500


def pedal_of(name: str, bars: tuple[int, int] | None = None) -> list[tuple[int, int]]:
    return [(time, event.parameter2) for time, event in timeline(export_midi((DATA / "pedals" / name).read_bytes(), bars)) if event.type == CONTROLLER and event.parameter1 == 64]


def test_a_pedal_is_released_where_the_file_ends_it_without_a_sign():
    assert pedal_of("schumann-das-ist-ein-floeten-openscore.mxl") == [(375, 127), (712, 0)]


def test_a_pedal_without_an_end_is_released_by_the_next_one_and_the_last_at_the_end_of_its_bar():
    pedal = pedal_of("burleigh-till-i-wake-bars-25-32.musicxml")
    assert [value for _, value in pedal] == [127, 0] * 4
    assert pedal[-1][0] - pedal[-2][0] == pytest.approx(1_500, abs=1)


@pytest.mark.parametrize("bars, pedal", [((29, 32), []), ((28, 32), [(0, 127), (1_500, 0)])])
def test_an_excerpt_from_where_the_pedal_is_let_go_is_played_without_it(bars, pedal):
    assert pedal_of("burleigh-till-i-wake-bars-25-32.musicxml", bars) == pedal


@pytest.mark.parametrize("name", sorted(path.name for path in (DATA / "pedals").iterdir() if path.suffix != ".md"))
def test_every_pedal_that_is_pressed_is_released(name):
    pedal = [value for _, value in pedal_of(name)]
    assert pedal == [127, 0] * (len(pedal) // 2) != []


def test_the_note_list_carries_everything_the_performance_needs(nocturne):
    index = marked_index(nocturne)
    relayed = note_list.decode(note_list.encode(index))
    assert performance_text(relayed) == performance_text(index)


def test_a_tempo_word_sets_the_speed_when_there_is_no_metronome_mark():
    plain = (DATA / "ornament_accidentals.musicxml").read_bytes()
    worded = plain.replace(b"<note><pitch><step>F</step>", b"<direction placement=\"above\"><direction-type><words>Adagio</words></direction-type></direction><note><pitch><step>F</step>", 1)
    assert timeline(export_midi(plain))[-1][0] == 6_000
    assert timeline(export_midi(worded))[-1][0] == round(6_000 * 120 / 66)
    titled = worded.replace(b"<part-list>", b"<movement-title>Adagio</movement-title><part-list>", 1)
    assert timeline(export_midi(titled))[-1][0] == timeline(export_midi(worded))[-1][0]


def test_a_pedal_printed_just_before_the_barline_reads_back():
    index = marked_index((DATA / "chopin_ballade_op23_pdmx.mxl").read_bytes())
    pedals = [(mark.offset, mark.value) for mark in note_list.decode(note_list.encode(index, 246, 246)).measures[0].marks if mark.kind == "pedal"]
    assert (0, "down") in pedals


def test_a_trill_after_a_key_change_takes_its_upper_note_from_the_new_key():
    played, _, _ = perform(marked_index((DATA / "piano" / "dvorak-9-2.mxl").read_bytes()), (91, 91))
    pitches = {note.pitch for note in played}
    assert {82, 85} <= pitches


def test_a_range_stops_before_the_next_bar_begins(nocturne):
    index = marked_index(nocturne)
    played, _, _ = perform(index, (1, 2))
    _, _, next_bar = perform(index, (3, 3))
    assert max(note.start for note in played) < next_bar


def test_a_note_list_of_rests_plays_nothing():
    assert perform(note_list.decode("N1 div=1 ts=4/4 ks=0\nm1 len=4\nm2 len=4"))[0] == []
    assert perform(note_list.decode("N1 div=1 ts=4/4 ks=0\nm1 len=4\n1.1: 4 C4\nm2 len=4"), (2, 2))[0] == []


def test_an_unknown_tempo_word_is_named_in_the_error():
    index = note_list.decode("N1 div=1 ts=4/4 ks=0\nm1 len=4\nx: q=lively@0\n1.1: 4 C4")
    with pytest.raises(ValueError, match="Bar 1 is marked 'lively'"):
        perform(index)


def test_repeats_and_endings_play_in_order():
    def bar(number, step, barlines=""):
        return (f'<measure number="{number}">{barlines.split("|")[0]}'
                f'<note><pitch><step>{step}</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note>'
                f'{barlines.split("|")[1] if "|" in barlines else ""}</measure>')

    first_ending = ('<barline location="left"><ending number="1" type="start"/></barline>|<barline location="right">'
                    '<bar-style>light-heavy</bar-style><ending number="1" type="stop"/><repeat direction="backward"/></barline>')
    second_ending = ('<barline location="left"><ending number="2" type="start"/></barline>|'
                     '<barline location="right"><ending number="2" type="discontinue"/></barline>')
    score = f'''<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>P</part-name></score-part></part-list>
<part id="P1">{bar(1, "C").replace("<note>", '<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note>', 1)}
{bar(2, "D", first_ending)}{bar(3, "E", second_ending)}</part></score-partwise>'''.encode()
    assert [pitch for _, pitch, _ in onsets(export_midi(score))] == [72, 74, 72, 76]


def test_a_note_both_hands_share_is_struck_once_and_held_to_the_later_end():
    score = (DATA / "lost_beams/parry-good-night-bars-1-2.musicxml").read_bytes()
    index = marked_index(score)
    first = sorted(event.duration for event in index.measures[0].events if event.pitch == "Eb3" and event.onset == 0)
    played = [note for note in perform(index)[0] if note.pitch == 51]
    downloaded = [(time, event.type) for time, event in timeline(export_midi(score)) if getattr(event, "pitch", None) == 51]
    assert first == [Fraction(1, 4), 1]
    assert len(played) == 2 and played[0].end - played[0].start == (1 + 0.75) * 60_000 / 96
    assert max(Counter((note.start, note.pitch) for note in played).values()) == 1
    assert [kind for _, kind in downloaded[:3]] == [NOTE_ON, NOTE_OFF, NOTE_ON]


def test_a_shared_note_is_struck_once_when_the_file_writes_its_ids_in_single_quotes():
    score = re.sub(r'\bid="([^"]*)"', r"id='\1'", (DATA / "lost_beams/parry-good-night-bars-1-2.musicxml").read_text())
    played = perform(marked_index(score.encode()))[0]
    assert max(Counter((note.start, note.pitch) for note in played).values()) == 1


def test_two_instruments_in_unison_are_both_heard():
    index = marked_index((DATA / "triplet_brahms_fruhlingstrost.musicxml").read_bytes())
    played = perform(index)[0]
    assert max(Counter((note.start, note.pitch) for note in played).values()) == 2
    assert max(Counter((note.start, note.pitch, note.instrument) for note in played).values()) == 1


def test_a_bar_with_more_beats_than_its_time_signature_is_played_to_its_last_note_before_the_next_begins():
    score = (DATA / "triplet_hensel.musicxml").read_bytes()
    bar = marked_index(score).bar("9")
    printed = sorted(midi_number(pitch) for _, pitch in {(event.onset, event.pitch) for event in bar.events if event.pitch})
    assert bar.sounding_length > bar.length
    alone, with_the_next = ([pitch for _, pitch in dict.fromkeys((time, pitch) for time, pitch, _ in onsets(export_midi(score, (9, last))))] for last in (9, 10))
    assert sorted(alone) == printed
    assert sorted(with_the_next[:len(printed)]) == printed and len(with_the_next) > len(printed)


@pytest.mark.parametrize("path, bars, times", [
    ("clefs/boulanger-les-lilas-bars-28-30-openscore.musicxml", (28, 30), {63: 2, 65: 1, 35: 1}),
    ("piano/munktell-si-tu-le-voulais-openscore.mxl", (2, 2), {71: 1}),
    ("part_metres/debussy-le-jet-d-eau-openscore.mxl", (30, 30), {69: 3}),
    ("part_metres/debussy-le-jet-d-eau-openscore.mxl", (33, 33), {72: 1, 79: 2}),
    ("later_parts/elgar-queen-marys-song-openscore.mxl", (36, 37), {64: 2, 67: 1}),
], ids=["through-small-notes", "small-notes", "other-staff", "broken-chord", "other-staff-in-the-next-bar"])
def test_a_tied_note_is_struck_once_wherever_its_tie_begins(path, bars, times):
    struck = Counter(pitch for _, pitch, _ in onsets(export_midi((DATA / path).read_bytes(), bars)))
    assert {pitch: struck[pitch] for pitch in times} == times


def test_a_voice_that_strikes_again_is_heard_while_another_voice_holds_the_note():
    index = marked_index((DATA / "piano/schubert-coronach-openscore.mxl").read_bytes())
    bar = index.bar("7")
    again = next(event for event in bar.events if (event.staff, event.layer, event.pitch, event.onset) == (1, 1, "Db5", Fraction(3, 2)))
    notes, _, opening = perform(index, (bar.number, bar.number))
    beat = max(note.end for note in notes) - opening
    assert again.id not in index.tied_from
    assert any(note.pitch == 73 and note.start == opening + beat * again.onset / bar.length for note in notes)


def test_a_note_tied_into_a_small_note_lasts_until_the_next_note():
    notes, _, _ = perform(marked_index((DATA / "slurs/bridge-tis-but-a-week-bars-17-18.musicxml").read_bytes()))
    low_e, low_g = (next(note for note in notes if note.pitch == pitch) for pitch in (52, 43))
    assert low_e.end == low_g.start


def test_an_ornament_is_played_each_time_its_bar_comes_again():
    trill = (DATA / "ornament_accidentals.musicxml").read_bytes()
    once = onsets(export_midi(trill))
    again = trill.replace(b"</measure>\n  </part>", b'<barline location="right"><repeat direction="backward"/></barline></measure>\n  </part>', 1)
    assert again != trill
    assert len(onsets(export_midi(again))) == 2 * len(once)


@pytest.mark.parametrize("score, bars", [("piano/munktell-si-tu-le-voulais-openscore.mxl", (3, 3)),
                                         ("crushed/boulanger-les-lilas-bars-29-42.musicxml", (36, 36))])
def test_a_passage_that_opens_with_a_grace_note_tied_to_its_first_note_strikes_no_note_more_than_the_whole_piece(score, bars):
    index = marked_index((DATA / score).read_bytes())
    passage, whole = (Counter((note.instrument, note.pitch, note.end) for note in perform(index, played)[0]) for played in (bars, None))
    assert passage <= whole


def test_a_grace_note_does_not_push_a_short_note_of_its_chord_past_its_end():
    notes = perform(marked_index((DATA / "chopin_ballade_op23_pdmx.mxl").read_bytes()))[0]
    assert all(note.start < note.end for note in notes)
