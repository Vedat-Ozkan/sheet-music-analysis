import time

import pytest

from engine import notes, render
from kit import note_rules

HANDED_IN = "N1 page=1 div=8 ts=4/4 ks=0\nm1 len=32\n1.1: 32 C4\nm2 len=32\n1.1: 8 "
TYPED = "N1 div=8 ts=4/4 ks=0\nm1 len=32\n1.1: 32 C4\nm2 len=32\n1.1: 8 "
TOO_LONG = "Bar 2: an entry is longer than 400 characters"


@pytest.mark.parametrize("entry", ["." * 100_000 + "X", "tr" * 50_000 + "X", ">" * 401])
def test_an_overlong_entry_of_a_note_list_is_refused_at_once(entry):
    started = time.perf_counter()
    assert note_rules.problems(HANDED_IN + entry)[0].startswith(TOO_LONG)
    with pytest.raises(notes.NotesError, match=TOO_LONG):
        notes.decode(TYPED + entry)
    assert time.perf_counter() - started < 1


def test_the_longest_entry_allowed_is_read():
    chord = "+".join(["C4~"] * 100)
    assert len(chord) < note_rules.MAX_ENTRY
    assert note_rules.long_entry(HANDED_IN + chord) is None
    assert note_rules.long_entry("N1 page=1 div=8 ts=4/4 ks=0\ni: 1=" + "x" * 401).startswith("The heading: an entry is longer")


def score_of(bar: str, divisions: str = "1", root: str = "score-partwise version='4.0'", name: str = "P") -> bytes:
    return (f"<?xml version='1.0'?><{root}><part-list><score-part id='P1'><part-name>{name}</part-name></score-part></part-list>"
            f"<part id='P1'><measure number='1'><attributes><divisions>{divisions}</divisions><time><beats>4</beats><beat-type>4</beat-type>"
            f"</time><clef><sign>G</sign><line>2</line></clef></attributes>{bar}</measure></part></score-partwise>").encode()


def note(duration: str = "4", inside: str = "") -> str:
    return f"<note><pitch><step>C</step><octave>4</octave></pitch><duration>{duration}</duration>{inside}<type>whole</type></note>"


UNREADABLE_NUMBERS = {
    "a note's length": score_of(note("1e1000000000")),
    "a length without end": score_of(note("1e999")),
    "a unit without end": score_of(note(), divisions="1e400"),
    "a negative power": score_of(note("1e-1000000000")),
    "the unit of lengths": score_of(note(), divisions="1E+999999999"),
    "groups of digits": score_of(note("1e1_000_000_000")),
    "a character by its number": score_of(note("1&#101;1000000000")),
    "a tuplet": score_of(note(inside="<time-modification><actual-notes>3e999999999</actual-notes><normal-notes>2</normal-notes></time-modification>")),
    "a place in the bar": score_of("<direction><direction-type><words>x</words></direction-type><offset>2e999999999</offset></direction>" + note()),
    "names of its own": score_of(note("1e1000000000"), root="score-partwise xmlns='http://www.musicxml.org/ns'"),
}


@pytest.mark.parametrize("written", UNREADABLE_NUMBERS)
def test_a_number_that_would_never_be_worked_out_is_refused_at_once(written):
    started = time.perf_counter()
    with pytest.raises(render.ScoreError, match="a note length I cannot read"):
        render.score_index(UNREADABLE_NUMBERS[written])
    assert time.perf_counter() - started < 1


def test_ordinary_numbers_are_let_in():
    render.score_index(score_of(note("4.0")))
    render.score_index(score_of(note("4e0"), divisions="1e00"))


NOT_NUMBERS = {
    "a name that begins with e": ("<note", '<note id="e1234"'),
    "a name with an e in its middle": ("<note", '<note id="123e456"'),
    "words over the staff": ("<note", "<direction><direction-type><words>E1000</words></direction-type></direction><note"),
    "a title": ("<part-list>", "<movement-title>E123</movement-title><part-list>"),
    "a title that reads as such a number": ("<part-list>", "<movement-title>1e1000</movement-title><part-list>"),
}


@pytest.mark.parametrize("written", NOT_NUMBERS)
def test_names_words_and_titles_that_look_like_numbers_are_let_in(written, chopin):
    before, after = NOT_NUMBERS[written]
    text = render.musicxml_text(chopin)
    assert before in text
    assert len(render.score_index(text.replace(before, after, 1).encode()).measures) == len(render.score_index(chopin).measures)


@pytest.mark.parametrize("name", ["P", "&nbsp;P"])
def test_a_bar_of_more_notes_than_can_be_drawn_is_refused(name):
    with pytest.raises(render.ScoreError, match="One bar of this file holds more than"):
        render.refuse_staves_that_cannot_be_drawn(render.musicxml_text(score_of(note() * (render.MOST_NOTES_IN_A_BAR + 1), name=name)))
    render.refuse_staves_that_cannot_be_drawn(render.musicxml_text(score_of(note() * render.MOST_NOTES_IN_A_BAR, name=name)))


def test_a_file_of_more_notes_than_can_be_drawn_is_refused():
    bars, bar = render.MOST_NOTES // render.MOST_NOTES_IN_A_BAR, f"<measure number='2'>{note() * render.MOST_NOTES_IN_A_BAR}</measure>"
    full = score_of("").replace(b"</part>", (bar * bars).encode() + b"</part>")
    render.refuse_staves_that_cannot_be_drawn(render.musicxml_text(full))
    with pytest.raises(render.ScoreError, match="more notes than I can draw at once"):
        render.refuse_staves_that_cannot_be_drawn(render.musicxml_text(full.replace(b"</part>", f"<measure number='3'>{note()}</measure></part>".encode())))
