import json
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

import anyio
import pytest
from mcp.client.client import Client
from music21 import converter, meter, midi

from engine import correct, midi_score
from engine.render import load_toolkit
from engine.score import ScoreIndex
from server import app
from tests import test_file_kinds as file_kinds
from tests import test_score_links
from tests.test_score_links import text_of

server = test_score_links.server
DATA = Path(__file__).parent / "data"
PLAYED = DATA / "bach-bwv862-giantmidi-played.mid"
WRITTEN = sorted(path for path in DATA.glob("*.mid") if path != PLAYED)
PRELUDE = DATA / "chopin-28-4-mutopia.mid"
ETUDE = DATA / "chopin-op10-1-mutopia.mid"
NOCTURNE = DATA / "chopin-op9-2-mutopia.mid"


def without_time_signatures(data: bytes) -> bytes:
    file = midi.MidiFile()
    file.readstr(data)
    for track in file.tracks:
        kept, carried = [], 0
        for event in track.events:
            if event.isDeltaTime():
                event.time += carried
                carried = 0
                kept.append(event)
            elif event.type.name == "TIME_SIGNATURE":
                carried = kept.pop().time
            else:
                kept.append(event)
        track.events = kept
    return file.writestr()


def score_of(rebuilt: bytes):
    return converter.parse(rebuilt, format="musicxml")


def assumed_in(rebuilt: bytes) -> list[str]:
    return midi_score.assumed_in(rebuilt.decode())[1:]


def starts_of(score) -> set[tuple[Fraction, int]]:
    found = set()
    for part in score.parts:
        for element in part.recurse().notes:
            if element.tie is not None and element.tie.type != "start":
                continue
            start = Fraction(element.getOffsetInHierarchy(part)).limit_denominator(midi_score.GRID)
            found |= {(start, p.midi) for p in element.pitches}
    return found


@pytest.mark.parametrize("path", WRITTEN, ids=lambda path: path.name)
def test_every_note_of_a_midi_file_is_in_its_score_once_at_its_own_time(path):
    events = midi_score.read_events(path.read_bytes())
    played = {(n.start, n.midi) for notes in events.tracks for n in notes}
    assert starts_of(score_of(midi_score.rebuild(path.read_bytes()))) == played


@pytest.mark.parametrize("path", WRITTEN, ids=lambda path: path.name)
def test_every_inner_bar_of_a_rebuilt_score_is_as_long_as_its_time_signature(path):
    score = score_of(midi_score.rebuild(path.read_bytes()))
    for part in score.parts:
        bars = list(part.getElementsByClass("Measure"))
        wrong = [bar.number for bar in bars[1:-1] if bar.duration.quarterLength != bar.barDuration.quarterLength]
        assert not wrong


@pytest.mark.parametrize("path", WRITTEN, ids=lambda path: path.name)
def test_a_rebuilt_score_is_read_by_the_engine_bar_for_bar(path):
    rebuilt = midi_score.rebuild(path.read_bytes())
    index = ScoreIndex(load_toolkit(rebuilt).getMEI())
    assert len(index.measures) == len(score_of(rebuilt).parts[0].getElementsByClass("Measure"))
    assert midi_score.METER_ASSUMED not in assumed_in(rebuilt)


def test_a_midi_file_recorded_by_playing_is_refused():
    with pytest.raises(midi_score.PlayedIn):
        midi_score.rebuild(PLAYED.read_bytes())


def test_a_midi_file_without_a_time_signature_is_written_in_4_4_and_says_so():
    rebuilt = midi_score.rebuild(without_time_signatures(ETUDE.read_bytes()))
    first = score_of(rebuilt).parts[0].getElementsByClass("Measure")[0]
    assert assumed_in(rebuilt) == [midi_score.METER_ASSUMED] and first.timeSignature.ratioString == "4/4"


def midi_of(score: str) -> bytes:
    return midi.translate.streamToMidiFile(converter.parse(DATA / score)).writestr()


def test_long_notes_in_the_middle_of_the_bar_do_not_move_the_bar_lines():
    rebuilt = midi_score.rebuild(midi_of("lyrics/twinkle-melody-with-words.musicxml"))
    bars = score_of(rebuilt).parts[0].getElementsByClass("Measure")
    assert [[p.midi for p in bar.pitches] for bar in bars[:2]] == [[60, 60, 67, 67], [69, 69, 67]]
    assert assumed_in(rebuilt) == [midi_score.PICKUP_UNCLEAR]


def test_a_pickup_the_file_does_not_mark_is_found_and_the_user_is_told():
    rebuilt = midi_score.rebuild(midi_of("chord_symbols/amazing-grace-lead-sheet.musicxml"))
    first, second = score_of(rebuilt).parts[0].getElementsByClass("Measure")[:2]
    assert (first.number, first.duration.quarterLength, second.number, second.duration.quarterLength) == (0, 1, 1, 3)
    assert assumed_in(rebuilt) == [midi_score.PICKUP_UNCLEAR]


def test_an_upbeat_hidden_by_notes_about_as_long_on_the_files_first_beat_is_told():
    rebuilt = midi_score.rebuild(midi_of("part_writing_bwv168.6.musicxml"))
    first = score_of(rebuilt).parts[0].getElementsByClass("Measure")[0]
    assert (first.number, first.duration.quarterLength) == (1, 4) and assumed_in(rebuilt) == [midi_score.PICKUP_UNCLEAR]


def test_a_clear_pickup_starts_the_score_and_an_unclear_one_leaves_the_bars_as_the_file_has_them():
    prelude, nocturne = midi_score.rebuild(PRELUDE.read_bytes()), midi_score.rebuild(NOCTURNE.read_bytes())
    prelude_first = score_of(prelude).parts[0].getElementsByClass("Measure")[0]
    nocturne_first = score_of(nocturne).parts[0].getElementsByClass("Measure")[0]
    assert assumed_in(prelude) == [midi_score.PICKUP_UNCLEAR] and prelude_first.number == 0 and prelude_first.duration.quarterLength == 1
    assert assumed_in(nocturne) == [midi_score.PICKUP_UNCLEAR] and nocturne_first.number == 1 and nocturne_first.duration.quarterLength == 6


def with_bars(data: bytes, lengths: list[tuple[int, int]]) -> bytes:
    file = midi.MidiFile()
    file.readstr(without_time_signatures(data))
    events, at = [], 0
    for number, (count, unit) in enumerate(lengths):
        if number == 0 or lengths[number - 1] != (count, unit):
            wait = midi.DeltaTime(file.tracks[0], time=at)
            events += [wait, *midi.translate.timeSignatureToMidiEvents(meter.TimeSignature(f"{count}/{unit}"), includeDeltaTime=False)]
            at = 0
        at += file.ticksPerQuarterNote * 4 * count // unit
    marks = midi.MidiTrack(99)
    marks.events = [*events, midi.DeltaTime(marks, time=at), *midi.translate.getEndEvents(marks)[-1:]]
    file.tracks.insert(0, marks)
    return file.writestr()


@pytest.mark.parametrize("split, bars", [([(3, 4), (1, 4)], 1), ([(1, 4), (3, 4)], 1), ([(2, 4), (3, 4)], 2)])
def test_a_bar_split_at_a_phrase_end_is_one_bar_and_bars_of_their_own_stay(split, bars):
    whole = (4, 4) if (1, 4) in split else (5, 4)
    meters = midi_score.read_events(with_bars(ETUDE.read_bytes(), [whole] * 3 + split + [whole] * 3)).meters
    assert len(meters) == 4
    lines = midi_score.bar_lines(midi_score.without_split_bars(meters), Fraction(6 * whole[0] + sum(count for count, _ in split)))
    assert len(lines) == 6 + bars


def test_a_midi_file_that_takes_too_long_is_refused_in_plain_words(chatgpt, monkeypatch):
    monkeypatch.setattr(midi_score, "SECONDS", 0.1)
    result, text = attach(chatgpt, PRELUDE.read_bytes())
    assert result.is_error and text == app.MIDI_REFUSED[midi_score.TooLarge]


@pytest.fixture
def chatgpt(monkeypatch, tmp_path):
    attached = {}

    async def download(url):
        return attached[url]

    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "download", download)
    return attached


def attach(attached: dict, data: bytes):
    url = f"https://files.example/{len(attached)}"
    attached[url] = data

    async def go():
        async with Client(app.mcp) as client:
            return await client.call_tool("draft_analysis", {"score_file": {"download_url": url, "file_id": url}})

    result = anyio.run(go)
    return result, " ".join(part.text for part in result.content if part.type == "text")


def anything_counted() -> int:
    raw = app.store.get(f"usage/{datetime.now(timezone.utc):%Y-%m-%d}.json")
    return sum(json.loads(raw).values()) if raw else 0


def test_an_attached_midi_file_is_drafted_with_a_sentence_for_the_user_about_where_it_came_from(chatgpt):
    result, text = attach(chatgpt, PRELUDE.read_bytes())
    assert not result.is_error and app.FROM_MIDI.format(assumed=app.ASSUMED_FROM_MIDI[midi_score.PICKUP_UNCLEAR]) in text
    assert "The score has measures 0 to 25." in text


def test_an_attached_midi_file_says_what_was_assumed_about_its_time_and_pickup(chatgpt):
    _, assumed = attach(chatgpt, without_time_signatures(ETUDE.read_bytes()))
    _, unclear = attach(chatgpt, NOCTURNE.read_bytes())
    assert app.FROM_MIDI.format(assumed=app.ASSUMED_FROM_MIDI[midi_score.METER_ASSUMED]) in assumed
    assert app.FROM_MIDI.format(assumed=app.ASSUMED_FROM_MIDI[midi_score.PICKUP_UNCLEAR]) in unclear


def test_a_clean_copy_of_a_midi_file_says_that_details_may_differ(chatgpt):
    said = ('Note for the user: "I turned your MIDI file into written notes. Small details, such as a sharp written as a flat, or which '
            'hand plays a note, may differ from your own score."')
    _, text = attach(chatgpt, PRELUDE.read_bytes())
    score_id = text.split("score_id: ", 1)[1].split()[0]
    app.store.put("scores/TYPED", (DATA / "chopin_nocturne_op9_no2.mxl").read_bytes())

    def drawn(code, **arguments):
        return text_of(file_kinds.call("render_analysis", {"score_id": code, "measure_range": "1-4", **arguments}))

    clean = {"annotations": {"annotations": []}, "view": "clean"}
    chord = {"annotations": {"annotations": [{"type": "harmony", "at": {"measure": 1, "beat": 1}, "label": "i", "key": "e"}]}}
    assert said in drawn(score_id, **clean) and said not in drawn(score_id, **chord) and said not in drawn("TYPED", **clean)


def test_an_attached_midi_file_recorded_by_playing_or_a_file_that_is_not_a_score_is_refused_and_not_counted(chatgpt):
    played, played_text = attach(chatgpt, PLAYED.read_bytes())
    other, other_text = attach(chatgpt, (DATA / "label_pairs_in_use.tsv").read_bytes())
    assert played.is_error and played_text == app.MIDI_REFUSED[midi_score.PlayedIn]
    assert other.is_error and other_text == app.NOT_A_SCORE
    assert anything_counted() == 0


def test_a_midi_file_comes_in_through_every_door_and_the_notice_stays_after_a_correction(server, monkeypatch):
    data = PRELUDE.read_bytes()
    to_the_pdf_tool, from_a_link, in_the_card = (
        file_kinds.attached("read_pdf", data, monkeypatch), file_kinds.linked(data, monkeypatch), file_kinds.chosen(server, data))
    score_id = text_of(to_the_pdf_tool).split("score_id ", 1)[1].split()[0]
    corrected = file_kinds.call("correct_bars", {"score_id": score_id, "replacement_bars": "N1 div=24 ts=2/2 ks=1s\nm1 len=96\n1.1: 96 B4\n2.1: 96 G3"})
    notice = app.FROM_MIDI.format(assumed=app.ASSUMED_FROM_MIDI[midi_score.PICKUP_UNCLEAR])
    assert in_the_card.json() == {"kind": "midi"}
    for code in (score_id, text_of(from_a_link).split("score_id: ", 1)[1].split()[0], "CARD", text_of(corrected).split("score_id: ", 1)[1].split()[0]):
        assert notice in text_of(file_kinds.call("draft_analysis", {"score_id": code, "measure_range": "1-2"}))


def test_the_note_that_4_4_was_assumed_stays_until_no_bar_is_left_in_it(chatgpt):
    _, text = attach(chatgpt, without_time_signatures(ETUDE.read_bytes()))

    def after(text: str, bar: int, back_at: int | None = None) -> str:
        code = text.split("score_id: ", 1)[1].split()[0]
        score = app.store.get(f"scores/{code}")
        bars = correct.bars_from_musicxml(score, bar).replace(f"m{bar} ", f"m{bar} ts=2/2 ")
        if back_at:
            bars += "\n" + correct.bars_from_musicxml(score, back_at).split("\n", 1)[1].replace(f"m{back_at} ", f"m{back_at} ts=4/4 ")
        corrected = text_of(file_kinds.call("correct_bars", {"score_id": code, "replacement_bars": bars}))
        return text_of(file_kinds.call("draft_analysis", {"score_id": corrected.split("score_id: ", 1)[1].split()[0], "measure_range": "1-2"}))

    assumed = app.ASSUMED_FROM_MIDI[midi_score.METER_ASSUMED]
    from_bar_2 = after(text, 2)
    assert assumed in text and assumed in from_bar_2
    for everywhere in (after(text, 1), after(from_bar_2, 1), after(text, 1, back_at=5)):
        assert app.FROM_MIDI.format(assumed="") in everywhere
