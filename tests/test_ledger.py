import pytest

from engine import ledger
from engine.render import load_toolkit
from engine.score import ScoreIndex

from conftest import ROOT

K545 = ROOT / "tests/data/mozart-k545-1-simulated-scan-reading.musicxml"


def ledger_text(score, first, last):
    mei = load_toolkit(score.read_bytes()).getMEI()
    return ledger.as_text(mei, ScoreIndex(mei), first, last)


def test_the_ledger_runs_of_a_real_reading_are_named():
    text = ledger_text(K545, 38, 62)
    assert "Bars 42–45, left hand: notes sit high above the bass staff; many editions switch to treble clef here." in text
    assert "Bars 58–62, left hand: notes sit high above the bass staff" in text
    assert text.count("many editions switch") == 2


def test_a_range_without_long_runs_adds_nothing():
    text = ledger_text(K545, 1, 30)
    assert "LEDGER LINES" not in text


def test_a_bass_clef_string_part_is_named_by_its_part_and_offered_tenor_clef():
    quartet = ROOT / "tests/data/mozart-quartet-k155-reading.musicxml"
    text = ledger_text(quartet, 1, 12)
    assert "Bars 7–10, Voice (staff 4): notes sit high above the bass staff; many editions switch to tenor or treble clef here." in text
    assert "hand" not in text.split("LEDGER LINES")[1]


def test_a_run_above_the_treble_staff_is_offered_an_octave_sign_not_a_clef():
    nocturne = ROOT / "tests/data/chopin_nocturne_op9_no2.mxl"
    text = ledger_text(nocturne, 28, 36)
    assert "Bars 31–35, right hand: notes sit high above the treble staff; many editions write them an octave lower under an 8va sign here." in text


def test_transposing_parts_are_judged_by_their_written_notes():
    symphony = ROOT / "tests/data/piano/mozart-41.mxl"
    text = ledger_text(symphony, 1, 30)
    ledger = text.split("LEDGER LINES")[1]
    assert "Contrabasses" not in ledger and "Horn II in C" not in ledger
    assert "Bars 26–27, Bassoon I (staff 4): notes sit high above the bass staff" in ledger


def musescore_export(part_list, *high_notes):
    parts = "".join(
        f'<part id="P{number}">' + "".join(
            f'<measure number="{bar}">' + (
                f"<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
                f"<clef><sign>{sign}</sign><line>{line}</line></clef></attributes>" if bar == 1 else "")
            + f"<note><pitch><step>C</step><octave>{octave}</octave></pitch><duration>4</duration><type>whole</type></note></measure>"
            for bar in (1, 2)) + "</part>"
        for number, (sign, line, octave) in enumerate(high_notes, 1))
    return (f'<score-partwise version="4.0"><identification><encoding><software>MuseScore Studio 4.6.5</software></encoding>'
            f"</identification><part-list>{part_list}</part-list>{parts}</score-partwise>").encode()


BRACED_PIANO = (
    '<part-group type="start" number="1"><group-symbol>brace</group-symbol></part-group>'
    '<score-part id="P1"><part-name>\n\nPiano</part-name></score-part>'
    '<score-part id="P2"><part-name print-object="no">Piano</part-name></score-part>'
    '<part-group type="stop" number="1"/>')


@pytest.mark.parametrize("part_list, notes, lines", [
    (BRACED_PIANO, (("G", 2, 7), ("F", 4, 5)), ["Bars 1–2, right hand:", "Bars 1–2, left hand:"]),
    ('<score-part id="P1"><part-name>Singstimme\nVoice</part-name></score-part>', (("G", 2, 7),),
     ["Bars 1–2, Singstimme Voice (staff 1):"]),
])
def test_a_part_name_broken_across_lines_is_read_as_one_line(part_list, notes, lines):
    mei = load_toolkit(musescore_export(part_list, *notes)).getMEI()
    written = ledger.as_text(mei, ScoreIndex(mei)).splitlines()[1:]
    assert [line[:len(start)] for line, start in zip(written, lines, strict=True)] == lines


@pytest.mark.parametrize("score, line", [
    ("tuplet_rests/ave_maria_truth.mxl", "Bars 4–6, left hand: notes sit far below the bass staff"),
    ("piano/haydn-104.mxl", "right hand: notes sit"),
])
def test_two_staves_of_one_keyboard_part_are_hands_whatever_the_part_is_called(score, line):
    path = ROOT / "tests/data" / score
    mei = load_toolkit(path.read_bytes()).getMEI()
    written = ledger.as_text(mei, ScoreIndex(mei))
    assert line in written and "(staff" not in written


def two_staff_part(midi_program):
    notes = "".join(
        f"<note><pitch><step>C</step><octave>{octave}</octave></pitch><duration>4</duration><voice>{staff}</voice>"
        f"<type>whole</type><staff>{staff}</staff></note>" + ("<backup><duration>4</duration></backup>" if staff == 1 else "")
        for staff, octave in ((1, 7), (2, 5)))
    attributes = ("<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves>"
                  '<clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>')
    return ('<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Solo</part-name>'
            '<score-instrument id="I1"><instrument-name>Solo</instrument-name></score-instrument>'
            f'<midi-instrument id="I1"><midi-program>{midi_program}</midi-program></midi-instrument></score-part></part-list>'
            f'<part id="P1"><measure number="1">{attributes}{notes}</measure><measure number="2">{notes}</measure></part></score-partwise>').encode()


@pytest.mark.parametrize("midi_program, names", [
    (1, ["right hand:", "left hand:"]), (22, ["right hand:", "left hand:"]), (25, ["Solo (staff 1):", "Solo (staff 2):"]),
    (74, ["Solo (staff 1):", "Solo (staff 2):"]),
])
def test_only_a_keyboard_sound_makes_two_staves_hands(midi_program, names):
    mei = load_toolkit(two_staff_part(midi_program)).getMEI()
    written = ledger.as_text(mei, ScoreIndex(mei)).splitlines()[1:]
    assert [line.split(", ", 1)[1][:len(name)] for line, name in zip(written, names, strict=True)] == names


def keyboard_parts(*names):
    part_list = "".join(f'<score-part id="P{number}"><part-name>{name}</part-name></score-part>' for number, name in enumerate(names, 1))
    return musescore_export(part_list, *[("G", 2, 7)] * len(names))


@pytest.mark.parametrize("names, who", [
    (("Piano",), ["right hand"]),
    (("Piano", "Organ"), ["Piano, right hand", "Organ, right hand"]),
    (("Piano", "Piano", "Organ"), ["Piano, right hand", "Piano, left hand", "Organ, right hand"]),
])
def test_the_part_is_named_only_where_more_than_one_part_is_a_keyboard(names, who):
    mei = load_toolkit(keyboard_parts(*names)).getMEI()
    written = ledger.as_text(mei, ScoreIndex(mei)).splitlines()[1:]
    assert [line.split(", ", 1)[1].split(":")[0] for line in written] == who
