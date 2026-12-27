import gzip
import json
import re
from fractions import Fraction

import pytest

from engine import correct, notes
from engine.render import musicxml_file
from server import app
from tests.data_files import DATA
from tests.test_bar_names import call, text_of

PRELUDE = "chopin_prelude_op28_no4_reading.musicxml"
PRELUDE_SCAN = "pdf_warnings/chopin_prelude_4_schirmer_scan_reading.musicxml.gz"
TRIO = "homr/corelli-op3-7-reading.musicxml"
QUARTET = "mozart-quartet-k155-reading.musicxml"
SONG = "lyrics/schubert-die-liebe-farbe-opening-openscore.musicxml"
SONATA = "mozart-k545-1-simulated-scan-reading.musicxml"
RAG = "pdf_warnings/joplin_maple_leaf_rag_reading.musicxml.gz"
BANTOCK = "slurs/bantock-return-of-spring-openscore.mxl"
MAHLER = "part_metres/mahler-wenn-mein-schatz-bars-91-92-openscore.musicxml"
WIFE = "piano/guest-the-bonnie-wee-wife-bar-7-openscore.musicxml"
MAZURKA = "homr/chopin-op67-joseffy-p1.musicxml"


def musicxml(name: str) -> bytes:
    data = (DATA / name).read_bytes()
    return musicxml_file(gzip.decompress(data) if name.endswith(".gz") else data)


@pytest.fixture
def sent(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))

    def send(name, bars, **part):
        app.store.put("scores/GIVEN", musicxml(name))
        return call("correct_bars", {"score_id": "GIVEN", "replacement_bars": bars, **part})

    return send


def notes_of(score: bytes, part: str | None, bar: str) -> list[tuple]:
    _, _, index = correct._read(score, part)
    return sorted((e.staff, e.onset, e.duration, e.pitch) for e in index.bar(bar).events if e.pitch)


def corrected(result, part: str | None, bar: str) -> list[tuple]:
    assert not result.is_error, text_of(result)
    return notes_of(app.store.get(f"scores/{result.structured_content['score_id']}"), part, bar)


@pytest.mark.parametrize("name, part, bars, bar, changed", [
    pytest.param(PRELUDE, None, "N1 div=24 ts=2/2 ks=1\nm4 len=96\n1.1: 72 D3 24 Db3\n2.1: 12 E3+G#3+D4 E3+G#3+D4 E3+G#3+D4 E3+G#3+D4 E3+G3+D4 E3+G3+D4 E3+G3+C#4 E3+G3+C#4",
                 "4", {"B4": "D3", "Bb4": "Db3"}, id="key as a number"),
    pytest.param(RAG, None, "N1 div=24 ts=2/4 ks=-4\nm5 len=48\n1.1: 6 r Ab4 Cb5 Fb4+Fb5 r Eb4+Eb5 r Eb4+Eb5\n2.1: 24 Fb2+Fb3 12 Eb2+Eb3 Eb2+Ebb3",
                 "5", {}, id="flats as a negative number"),
    pytest.param(PRELUDE, None, "m4 len=96\n1.1: 72 D3 24 Db3", "4", {"B4": "D3", "Bb4": "Db3"}, id="no first line and one hand"),
    pytest.param(PRELUDE, None, "N1 div=24\nm4 len=96\n1.1: 72 D3 24 Db3", "4", {"B4": "D3", "Bb4": "Db3"}, id="first line without signatures"),
    pytest.param(TRIO, "P1", "N1 div=24 ts=4/4 ks=0\nm4 len=96\n1.1: 24 D4 48 B4 24 B4\n2.1: 24 A4 12 G4 F4 48 E4\n3.1: 24 B3 12 D3 D3 48 C3",
                 "4", {"A4": "B4"}, id="all parts sent and one changed"),
])
def test_what_chat_models_write_is_accepted(sent, name, part, bars, bar, changed):
    before = notes_of(musicxml(name), part, bar)
    after = corrected(sent(name, bars), part, bar)
    if changed:
        assert after == sorted((staff, at, length, changed.get(pitch, pitch) if staff == 1 else pitch) for staff, at, length, pitch in before)


def test_a_part_may_be_named_by_the_beginning_of_its_name_and_a_hand_left_out_stays(sent):
    before = notes_of(musicxml(SONG), "P2", "6")
    after = corrected(sent(SONG, "N1 div=24 ts=2/4 ks=2\nm6 len=48\n1.1: 6 F#4 r F#4 F#4 F#4 F#4 F#4 F#4", part="Piano"), "P2", "6")
    second = [note for note in before if note[0] == 1][1]
    assert after == [note for note in before if note != second]


def test_any_part_name_means_the_only_part(sent):
    after = corrected(sent(PRELUDE, "m4 len=96\n1.1: 72 D3 24 Db3", part="Right hand"), None, "4")
    assert [pitch for staff, _, _, pitch in after if staff == 1] == ["D3", "Db3"]


def test_staves_may_be_numbered_through_the_whole_score(sent):
    before = notes_of(musicxml(SONG), "P2", "6")
    after = corrected(sent(SONG, "N1 div=24 ts=2/4 ks=2s\nm6 len=48\n3.1: 12 D4 r C#4 C#4", part="P2"), "P2", "6")
    assert len(after) == len(before) - 1 and [note for note in after if note[0] == 1] == [note for note in before if note[0] == 1]


def test_changes_in_several_parts_are_refused_with_the_notes_of_each_part(sent):
    result = sent(QUARTET, "N1 div=24 ts=4/4 ks=2\nm4 len=96\n1.1: 96 A4\n2.1: 96 F#4\n3.1: 96 D4\n4.1: 96 D3")
    assert result.is_error and "One call corrects one part" in text_of(result)
    assert all(f'For part="P{number}" (staff {number} of the whole score):\nN1 div=' in text_of(result) for number in range(1, 5))


def test_a_name_that_several_parts_have_is_not_guessed(sent):
    result = sent(QUARTET, "N1 div=24 ts=4/4 ks=2s\nm4 len=96\n1.1: 96 A4", part="Voice")
    assert result.is_error and "'Voice' is the name of several parts" in text_of(result)


@pytest.mark.parametrize("asked", ["m6", "m6 len=48", "N1 div=24 ts=2/4 ks=2s\nm6"])
def test_the_name_of_a_bar_alone_gives_its_notes(sent, asked):
    result = sent(SONG, asked, part="P2")
    assert not result.is_error
    assert "score_id GIVEN is unchanged." in text_of(result) and "\nm6 len=8\n1.1: 1 F#4 F#4" in text_of(result)
    assert sent(SONG, text_of(result).split("to edit:\n")[1], part="P2").structured_content["score_id"] == "GIVEN"


@pytest.mark.parametrize("asked", ["m4\nm10", "N1 div=24 ts=2/2 ks=1s\nm10 len=96\nm4 len=96", "m4, m10", "m4 m10"])
def test_every_bar_asked_for_is_given_and_no_other(sent, asked):
    result = sent(PRELUDE, asked)
    assert not result.is_error and "notes for measures 4, 10, in" in text_of(result)
    assert re.findall(r"(?m)^m(\w+) len=", text_of(result)) == ["4", "10"]


def test_bars_beyond_what_one_call_shows_are_named(sent):
    result = sent(PRELUDE, "\n".join(f"m{number}" for number in range(3, 9)))
    assert re.findall(r"(?m)^m(\w+) len=", text_of(result)) == ["3", "4", "5", "6"]
    assert "Not shown, because one call shows at most 4 measures: 7, 8." in text_of(result)


def test_asking_for_a_bar_the_score_lacks_is_refused_with_the_bars_it_has(sent):
    result = sent(PRELUDE, "m4\nm99")
    assert result.is_error and "Measure 99 does not exist; the score has measures" in text_of(result)


def test_the_time_signature_is_said_again_after_bars_left_out():
    score = (DATA / "song_names/arne-love-relapsd-openscore.mxl").read_bytes()
    index = correct._read(score, "P1")[2]
    for bar in index.measures[3:]:
        text = correct.bars_to_edit(score, [index.measures[0].name, bar.name], "P1")[2]
        assert [(one.name, one.meter, one.key_signature) for one in notes.decode(text).measures][1:] == [(bar.name, bar.meter, bar.key_signature or "0")]


@pytest.mark.parametrize("name, bars, bar", [
    (SONG, "m6 len=8\n2.1: 1 G4 F#4 F#4 F#4 F#4 F#4 F#4 F#4", "6"), (SONG, "m6 len=8\n2.5: 2 D4 r C#4 C#4", "6"), (BANTOCK, "m77 len=8\n2.5: 8 B4", "77"),
])
def test_a_staff_number_that_can_be_counted_in_two_ways_is_asked_back_until_the_text_says_which(sent, name, bars, bar):
    refused = sent(name, "N1 div=4 ts=2/4 ks=2s\n" + bars, part="P2")
    assert refused.is_error and "can be counted within part P2 or through the whole score" in text_of(refused)
    first_line = text_of(refused).split("to edit:\n")[1].splitlines()[0]
    assert first_line.endswith(" part=P2")
    before = notes_of(musicxml(name), "P2", bar)
    for part in ({"part": "P2"}, {}):
        after = corrected(sent(name, re.sub("div=\\d+", "div=4", first_line) + "\n" + bars, **part), "P2", bar)
        assert [note for note in after if note[0] == 1] == [note for note in before if note[0] == 1] and after != before


def test_every_part_is_handed_out_with_its_name_in_the_first_line_and_taken_back_by_it(sent):
    blocks = re.findall(r"N1 [^\n]* part=(\S+)((?:\n\S.*)+)", text_of(sent(SONG, "m6")))
    assert [part for part, _ in blocks] == ["P1", "P2"]
    lines = "N1 div=4 ts=2/4 ks=2s part=P2" + blocks[1][1].replace("2 D4 D4", "2 D4 E4")
    after = corrected(sent(SONG, lines), "P2", "6")
    assert [pitch for staff, _, _, pitch in after if staff == 2] == ["D4", "E4", "C#4", "C#4"]


def test_a_call_for_one_part_with_the_text_of_another_is_refused(sent):
    result = sent(SONG, "N1 div=4 ts=2/4 ks=2s part=P1\nm6 len=8\n1.1: 8 F#4", part="Pianoforte")
    assert result.is_error and "One call corrects one part, and this one names parts P2, P1" in text_of(result)


def test_two_ways_of_counting_staves_in_one_text_are_refused_and_no_hand_is_replaced(sent):
    first_line, *rest = text_of(sent(SONG, "m6 m7", part="P2")).split("to edit:\n")[1].splitlines()
    left_hand = "\n".join(line for line in rest if not line.startswith("1.1:"))
    mixed = left_hand.replace("2.5: 4 E4", "3.5: 4 F#4")
    assert "2.5:" in mixed and "3.5:" in mixed
    result = sent(SONG, f"{first_line}\n{mixed}")
    assert result.is_error and "staff 3 does not exist; the staves are numbered 1 to 2" in text_of(result) and " part=P2\nm6" in text_of(result)


def test_without_a_part_in_the_text_each_bar_says_for_itself_how_its_staves_are_counted(sent):
    bars = "N1 div=4 ts=2/4 ks=2s\nm6 len=8\n{}2.5: 2 D4 D4 C#4 C#4\nm7 len=8\n3.5: 4 F#4 2 D4 B3"
    result = sent(SONG, bars.format(""), part="Piano")
    assert result.is_error and "Staff 2 can be counted within part P2 or through the whole score" in text_of(result)
    upper = "N1 div=4 ts=2/4 ks=2s\nm6 len=8\n2.1: 8 F#4\nm7 len=8\n1.1: 8 G4"
    assert "Staff 2 can be counted within part P2" in text_of(sent(SONG, upper, part="Piano"))
    whole = "N1 div=4 ts=2/4 ks=2s\nm7 len=8\n2.1: 8 F#4\n3.5: 4 F#4 2 D4 B3"
    after = corrected(sent(SONG, whole, part="Piano"), "P2", "7")
    assert [pitch for staff, _, _, pitch in after] == ["F#4", "F#4", "D4", "B3"]


@pytest.mark.parametrize("named, part", [("Voice (cutaway)", "P1"), ('"Voice"', "P2"), ("Voice", "P2"), ("P1 Voice (cutaway)", "P1")])
def test_a_part_in_the_first_line_may_have_a_name_of_several_words(sent, named, part):
    result = sent(WIFE, f"N1 part={named} ts=6/8\nm7")
    assert re.findall(r"^N1 .* part=(\S+)$", text_of(result), re.M) == [part]


def test_two_parts_in_one_first_line_are_refused(sent):
    result = sent(SONG, "N1 div=4 ts=2/4 ks=2s part=P1 part=P2\nm6 len=8\n1.1: 8 F#4")
    assert result.is_error and "this one names parts P1, P2" in text_of(result)


@pytest.mark.parametrize("character", ["\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"])
def test_a_character_that_breaks_a_line_unseen_cannot_empty_a_hand(sent, character):
    result = sent(PRELUDE, f"m4 len=96\n1.1: 96 C4\n1.1w: one{character}2.1: 96 r")
    assert result.is_error and "The note list holds a control character" in text_of(result)


def test_the_note_on_a_correction_counts_staves_as_the_page_shows_them(sent):
    result = sent(SONG, "N1 div=4 ts=2/4 ks=2s part=P2\nm6 len=8\n2.5: 2 D4 r C#4 C#4")
    assert "note groups on staff 3 changed from 4 to 3" in text_of(result)


@pytest.mark.parametrize("asked", ["m92 ts=3/8", "N1 div=4 ts=4/8 ks=0 part=P2\nm92 ts=3/8"])
def test_a_bar_line_as_the_part_has_it_asks_for_the_notes(sent, asked):
    result = sent(MAHLER, asked, **({} if "part=" in asked else {"part": "P2"}))
    assert not result.is_error and "score_id GIVEN is unchanged." in text_of(result)
    assert re.findall(r"^N1 .* part=(\S+)$", text_of(result), re.M) == ["P2"]


def test_a_time_signature_that_only_another_part_has_is_a_correction(sent):
    result = sent(MAHLER, "m92 ts=4/8", part="P2")
    assert result.is_error and "The time signature was not changed" in text_of(result)


@pytest.mark.parametrize("character", ["\x00", "\x01", "\x1f", "\ufffe"])
def test_a_character_that_no_file_can_hold_is_refused(sent, capsys, character):
    word = f"m4 len=96\n1.1: 96 C4\n1.1w: one{character}two"
    result = sent(PRELUDE, word)
    assert result.is_error and "The replacement bars do not fit: The note list holds a control character" in text_of(result)
    drawn = call("render_analysis", {"score_id": "GIVEN", "measure_range": "4", "annotations": {"annotations": [
        {"type": "harmony", "at": {"measure": 4}, "label": "I", "key": "e"}, {"type": "harmony", "at": {"measure": 4, "beat": 2}, "label": "V" + character},
        {"type": "cadence", "at": {"measure": 4}, "label": "HC" + character}]}})
    assert drawn.structured_content["musicxml_url"]
    assert "annotations[1] (harmony): it holds a control character" in text_of(drawn) and "annotations[2] (cadence): it holds" in text_of(drawn)
    assert "Traceback" not in capsys.readouterr().out


@pytest.mark.parametrize("name, sent_bars, bar, time", [
    (PRELUDE, "m4 len=96 ts=4/4", "4", "4/4"), (PRELUDE, "N1 div=24 ts=2/2 ks=1s\nm4 ts=4/4", "4", "4/4"), (SONG, "m6 len=48 ts=4/8", "6", "4/8"),
])
def test_a_time_signature_sent_without_notes_is_written(sent, name, sent_bars, bar, time):
    result = sent(name, sent_bars)
    assert not result.is_error, text_of(result)
    before, after = correct.score_index(musicxml(name)), correct.score_index(app.store.get(f"scores/{result.structured_content['score_id']}"))
    assert before.bar(bar).meter != time == after.bar(bar).meter
    assert [(e.staff, e.onset, e.duration, e.pitch) for m in after.measures for e in m.events] == [(e.staff, e.onset, e.duration, e.pitch) for m in before.measures for e in m.events]


@pytest.mark.parametrize("asked, said", [
    ("m4 ts=3/4", "it can be changed only to one whose bars are as long as before"),
    ("m4 ks=2s", "ks=2s at bar 4 (key signatures cannot be corrected"),
])
def test_a_signature_sent_without_notes_that_cannot_be_written_is_not_passed_over(sent, asked, said):
    assert said in text_of(sent(PRELUDE, asked))


def test_a_bar_line_as_the_score_has_it_asks_for_the_notes(sent):
    assert "score_id GIVEN is unchanged." in text_of(sent(PRELUDE, "m4 len=96 ts=2/2 ks=1s"))


def test_every_staff_sent_is_clear(sent):
    after = corrected(sent(SONG, "N1 div=4 ts=2/4 ks=2s\nm6 len=8\n1.1: 1 F#4 F#4 F#4 F#4 F#4 F#4 F#4 F#4\n2.1: 4 A5 B5", part="P2"), "P2", "6")
    assert [pitch for staff, _, _, pitch in after if staff == 2] == ["A5", "B5"]


def test_a_correction_shows_the_bar_as_it_was(sent):
    result = sent(MAZURKA, "N1 div=24 ts=3/4 ks=0\nm8 len=72\n1.1: 12 C5 B4 24 C5 A4\n1.2: 24 G4 G4 F4\n2.1: 24 A3+E4 A3+E4 D#3+A3")
    assert "Bar 8: grace notes changed from E5 to none" in text_of(result)
    assert "Measures 8 before the correction:\nN1 div=12 ts=3/4 ks=0\nm8 len=36\n1.1: gE5 6 C5 B4 12 C5 A4" in text_of(result)


@pytest.mark.parametrize("name, part, bars, bar, read, full", [
    pytest.param(QUARTET, "P4", "m3 len=16\n1.1: 2 D3 F#3 A3 F#3 4 D3 r", "3", 3, 4, id="too short"),
    pytest.param(RAG, None, "m7 len=8\n1.1: 8 r\n2.1: 1 r Ab2 Cb3 Ab3 2 Ab2 1 Ab3 Cb4\n2.2: 2 Ab1 6 r", "7", Fraction(9, 4), 2, id="too long"),
    pytest.param(RAG, None, "m7 len=8\n2.1: 1 r Ab2 Cb3 Ab3 2 Ab2 1 Ab3 Cb4\n2.2: 2 Ab1 6 r", "7", Fraction(9, 4), 2, id="too long and the silent hand left out"),
])
def test_a_bar_read_with_a_wrong_length_may_be_sent_at_the_length_of_its_time_signature(sent, name, part, bars, bar, read, full):
    before = correct._read(musicxml(name), part)[2]
    result = sent(name, "N1 div=4 ts=4/4 ks=0\n" + bars, **({"part": part} if part else {}))
    after = corrected(result, part, bar)
    index = correct._read(app.store.get(f"scores/{result.structured_content['score_id']}"), part)[2]
    assert (before.bar(bar).length, index.bar(bar).length) == (read, full)
    assert after == sorted((e.staff, e.onset, e.duration, e.pitch) for e in notes.decode("N1 div=4 ts=4/4 ks=0\n" + bars).bar(bar).events)
    assert [measure.length for measure in index.measures if measure.name != bar] == [measure.length for measure in before.measures if measure.name != bar]


@pytest.mark.parametrize("name, part, bars, message, kind", [
    pytest.param(SONATA, None, "N1 div=24 ts=4/4 ks=0\nm1 len=96\n1.1: 48 C5 24 E5 G5\n2.1: 12 C4 G4 E4 G4 C4 G4 E4 G4",
                 "Bar 1 is 8 quarter notes long in this score, and the bar sent is 4", "length", id="another length"),
    pytest.param(PRELUDE, None, "N1 div=24 ts=2/2 ks=1\nm4 len=96\n1.1: 72 D3 12 Db3",
                 "voice 1.1 adds up to 7/2; expected 4 quarter notes (72 + 12 = 84 units at div=24, where the bar has 96)", "sum", id="does not add up"),
    pytest.param(RAG, None, "N1 div=4 ts=2/4 ks=4f\nm7 len=8\n1.1: 8 r", "adds up to 9/4; expected 2 quarter notes", "sum", id="a hand not sent is too long"),
    pytest.param(PRELUDE, None, "N1 div=24 ts=2/2 ks=1\nm4 len=96\n3.1: 96 D3", "staff 3 does not exist; the staves are numbered 1 to 2", "staff", id="no such staff"),
    pytest.param(PRELUDE, None, "N1 div=24 ts=2/2 ks=1\nm4 len=96\n1.1: 96 H3", "'H3' is not a note", "pitch", id="no such note"),
    pytest.param(TRIO, None, "N1 div=24 ts=4/4 ks=0\nm4 len=96\n1.1: 24 D4 48 H4 24 A4\n2.1: 24 A4 12 G4 F4 48 E4\n3.1: 24 B3 12 D3 D3 48 C3",
                 "'H4' is not a note", "pitch", id="no such note in one of all parts"),
    pytest.param(SONG, "Flute", "N1 div=24 ts=2/4 ks=2\nm6 len=48\n1.1: 48 D4", "Part 'Flute' does not exist", "part", id="no such part"),
])
def test_a_refusal_gives_the_bar_to_edit_and_the_log_only_its_kind(sent, capsys, name, part, bars, message, kind):
    result = sent(name, bars, **({"part": part} if part else {}))
    assert result.is_error and message in text_of(result)
    assert "to edit:\n" in text_of(result) and "N1 div=" in text_of(result).split("to edit:\n")[1]
    [line] = [json.loads(line) for line in capsys.readouterr().out.splitlines() if '"tool": "correct_bars"' in line]
    assert (line["error"], line["kind"]) == ("CorrectionError", kind)
    assert not re.search(r"H3|H4|Flute|len=", json.dumps(line))


def test_the_draft_says_how_to_get_the_notes_of_a_bar(sent):
    sent(PRELUDE, "m4")
    assert "correct_bars with only the bar's name, such as m5" in text_of(call("draft_analysis", {"score_id": "GIVEN"}))


@pytest.mark.parametrize("name", [
    TRIO, QUARTET, RAG, "homr/medtner-op26-2-p1.musicxml", "pdf_warnings/lehmann_golden_bridges_reading.musicxml.gz",
    "pdf_warnings/schubert_die_stadt_audiveris.musicxml", "pdf_warnings/haydn_she_never_told_audiveris.musicxml",
    "tuplet_rests/ave_maria_variant0.mxl",
])
def test_every_kind_of_misread_length_in_the_public_readings_can_be_put_right(name):
    score = musicxml(name)
    tried = 0
    for part in re.findall(r'<score-part id="([^"]+)"', score.decode()):
        _, selected, before = correct._read(score, part)
        uneven = [bar for bar in before.measures if not bar.is_pickup and len(bar.segments) == 1 and bar.full_length != bar.length]
        for bar in [*[bar for bar in uneven if bar.length < bar.full_length][:2], *[bar for bar in uneven if bar.length > bar.full_length][:2]]:
            units = int(bar.full_length * 24)
            rests = "\n".join(f"{staff}.1: {units} r" for staff in range(1, correct._staves_of(selected) + 1))
            after = correct._read(correct.replace_bars(score, f"N1 div=24 ts=4/4 ks=0\nm{bar.name} len={units}\n{rests}", part=part), part)[2]
            assert [measure.length for measure in after.measures] == [bar.full_length if measure is bar else measure.length for measure in before.measures]
            tried += 1
    assert tried
