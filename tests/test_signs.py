import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path

import music21
import pytest

from engine import correct, piano
from engine.midi_score import rebuild
from engine.octave_lines import octave_lines
from engine.performance import marked_index, perform
from engine.render import load_toolkit, musicxml_text
from engine.score import MEI, XML_ID, ScoreIndex, midi, spelled
from engine.signs import write_signs
from tests.data_files import data_files

DATA = Path(__file__).parent / "data"
ALTER = {"s": 1, "f": -1, "n": 0, "x": 2, "ss": 2, "ff": -2, "xs": 3, "ts": 3, "tf": -3, "ns": 1, "nf": -1}
SIGNS_DISAGREE_WITH_PITCHES = {
    "ravel-barque-bars-36-37.musicxml",
    "grieg-op38-7-scan-reading-verovio-crashed-chord.musicxml", "choral-songs-02-invalid-page-1.mxl",
    "choral-songs-02-invalid-page-3.mxl", "schubert_die_stadt_audiveris.musicxml",
    "ravel-oiseaux-tristes-scan-verovio-crashed-beam-setting0.mxl", "ravel-jeux-d-eau.mxl", "ravel-barque-bar-35.musicxml",
    "ravel-barque-bars-70-71.musicxml", "ravel-barque-bar-71.musicxml", "ravel-jeux-deau-bars-53-54.musicxml", "debussy-reflets-bar-32.musicxml",
}
THE_SIGN_STANDS_ON_THE_SAME_NOTE_OF_ANOTHER_VOICE_OR_BEFORE_THE_TIE = {
    "export-debussy-clair.musicxml", "medtner-op26-2-p1.musicxml", "triplet_brahms_fruhlingstrost.musicxml", "chopin_ballade_op23_pdmx.mxl", "jaell-reverie-bars-81-82.musicxml",
}

GETS_A_SIGN_NEXT_TO_AN_OCTAVE_MARK = {"chopin_ballade_op23_pdmx.mxl", "chopin_nocturne_op9_no2_pdmx.mxl"}
BEGINS_ON_A_NOTE_TIED_FROM_A_BAR_THAT_WAS_CUT_AWAY = {"berg-op3-ii-bars-9-12.musicxml", "koechlin-op-51-bars-71-74.musicxml",
                                                      "boulanger-les-lilas-bars-29-42.musicxml",
                                                      "boulanger-un-poete-disait-bars-44-45-openscore.musicxml",
                                                      "ravel-quartet-iii-bar-52-openscore.musicxml"}

PITCHES_ARE_KNOWN_BY_THE_SIGNS_ALONE = {"mozart-k465-ii-bars-52-60-openscore.musicxml", "faure-op121-iii-bars-35-36-59-60-openscore.musicxml", "mozart-k465-minuet-trio-and-start-of-the-finale-openscore.mxl"}


def scores():
    return [path for pattern in ("*.musicxml", "*.mxl") for path in data_files(f"**/{pattern}") if path.parent.name != "verovio-crashes"]


def without_signs(score: bytes) -> bytes:
    return re.sub(r"<accidental\b[^>]*?(/>|>[^<]*</accidental>)", "", musicxml_text(score)).encode()


def with_hidden_keys(score: bytes) -> bytes:
    return re.sub(r"<key\b[^>]*>", '<key print-object="no">', musicxml_text(score)).encode()


def signature_shown(key: ET.Element):
    return signature(key.get("sig") if key.get("visible") != "false" else None)


def signature(sig):
    count = int(sig[:-1] or 0) if sig and sig != "0" else 0
    return dict.fromkeys("fcgdaeb"[:count], 1) if count and sig[-1] == "s" else dict.fromkeys("beadgcf"[:count], -1)


def notes_a_player_would_misread(mei: str) -> list[str]:
    root = ET.fromstring(mei)
    held = {tie.get("endid", "").lstrip("#") for tie in root.iter(f"{MEI}tie")}
    keys, unsigned, misread = {}, set(), []
    bars = iter(ScoreIndex(mei).measures)
    events = {event.id: event for bar in bars for event in bar.events if event.pitch}

    def define(element):
        shared = element.find(f"{MEI}keySig")
        if shared is not None:
            keys.update((number, signature_shown(shared)) for number in keys)
        for staff in element.iter(f"{MEI}staffDef"):
            keys.setdefault(staff.get("n"), {})
            own = staff.find(f"{MEI}keySig")
            if own is not None or shared is not None:
                keys[staff.get("n")] = signature_shown(shared if own is None else own)
            elif staff.get("keysig") is not None:
                keys[staff.get("n")] = signature(staff.get("keysig"))
            clef = staff.find(f"{MEI}clef")
            if clef is not None:
                (unsigned.add if clef.get("shape") in ("perc", "TAB") else unsigned.discard)(staff.get("n"))

    for element in root.iter():
        if element.tag == f"{MEI}scoreDef":
            define(element)
        elif element.tag == f"{MEI}measure":
            printed_on = defaultdict(list)
            for staff in element.findall(f"{MEI}staff"):
                for item in staff.iter():
                    if item.tag in (f"{MEI}chord", f"{MEI}note"):
                        for note in item.iter(f"{MEI}note"):
                            if item.tag == f"{MEI}chord":
                                note.set("staff", note.get("staff") or item.get("staff") or staff.get("n"))
                            elif note.get(XML_ID) in events:
                                printed_on[note.get("staff") or staff.get("n")].append(note)
            for number, found in printed_on.items():
                if number in unsigned:
                    continue
                drawn = [note for note in found if "false" not in (note.get("visible"), note.get("head.visible"))]
                inside = sorted(drawn, key=lambda note: (events[note.get(XML_ID)].onset, not events[note.get(XML_ID)].grace))
                state = {}
                for _, together in groupby(inside, key=lambda note: (events[note.get(XML_ID)].onset, events[note.get(XML_ID)].grace)):
                    together = list(together)
                    written = {}
                    for note in together:
                        sign = note.get("accid") or next((a.get("accid") for a in note.findall(f"{MEI}accid") if a.get("accid")), None)
                        if sign is not None:
                            written[note.get(XML_ID)] = state[note.get("pname"), note.get("oct")] = ALTER.get(sign)
                    for note in together:
                        sounds = note.get("accid.ges") or next((a.get("accid.ges") for a in note.findall(f"{MEI}accid") if a.get("accid.ges")), None)
                        sounding = written.get(note.get(XML_ID), ALTER.get(sounds, 0))
                        if note.get(XML_ID) in written or note.get(XML_ID) in held:
                            continue
                        line = note.get("pname"), note.get("oct")
                        if state.get(line, keys.get(number, {}).get(line[0], 0)) != sounding:
                            misread.append(f"bar {element.get('n')} staff {number} {line[0]}{line[1]} sounds {sounding}")
    return misread


def sounding_notes(mei: str):
    return [(event.measure, event.staff, event.layer, event.onset, event.duration, event.pitch, event.grace, event.tied)
            for bar in ScoreIndex(mei).measures for event in bar.events]


@pytest.mark.parametrize("path", [path for path in scores() if path.name not in PITCHES_ARE_KNOWN_BY_THE_SIGNS_ALONE], ids=lambda path: path.name)
def test_a_score_sent_without_signs_is_drawn_with_the_signs_its_notes_need(path):
    given = path.read_bytes()
    drawn = load_toolkit(without_signs(given)).getMEI()
    assert sounding_notes(drawn) == sounding_notes(load_toolkit(given).getMEI())
    assert notes_a_player_would_misread(drawn) == []


@pytest.mark.parametrize("path", [path for path in scores() if path.name not in THE_SIGN_STANDS_ON_THE_SAME_NOTE_OF_ANOTHER_VOICE_OR_BEFORE_THE_TIE],
                         ids=lambda path: path.name)
def test_a_score_whose_keys_are_all_hidden_has_a_sign_on_every_note_that_needs_one(path):
    assert notes_a_player_would_misread(load_toolkit(with_hidden_keys(without_signs(path.read_bytes()))).getMEI()) == []


@pytest.mark.parametrize("path", sorted((DATA / "hidden_keys").iterdir()), ids=lambda path: path.name)
def test_where_the_file_hides_a_key_the_page_still_reads_as_it_sounds(path):
    assert notes_a_player_would_misread(load_toolkit(path.read_bytes()).getMEI()) == []


@pytest.mark.parametrize("path", [path for path in scores()
                                  if path.name not in SIGNS_DISAGREE_WITH_PITCHES | GETS_A_SIGN_NEXT_TO_AN_OCTAVE_MARK
                                  | BEGINS_ON_A_NOTE_TIED_FROM_A_BAR_THAT_WAS_CUT_AWAY], ids=lambda path: path.name)
def test_a_score_with_its_own_signs_keeps_them_and_gets_no_others(path):
    printed = ET.fromstring(musicxml_text(path.read_bytes()))
    if printed.find(".//accidental") is None:
        pytest.skip("has no signs")
    ours = ET.fromstring(without_signs(path.read_bytes()))
    for root in (printed, ours):
        signs_before = [note.findtext("accidental") for note in root.iter("note")]
        added = [write_signs(bars := part.findall("measure"), octave_lines(bars)) for part in root.findall("part")]
        if root is printed:
            assert not any(added) and [note.findtext("accidental") for note in root.iter("note")] == signs_before
    for theirs, note in zip(printed.iter("note"), ours.iter("note"), strict=True):
        if note.find("accidental") is not None and theirs.find("accidental") is not None:
            assert note.findtext("accidental") == theirs.findtext("accidental").removeprefix("natural-")


def note(pitch, length=1, voice=1, staff=1, extra="", before="", after=""):
    step, alter, octave = re.fullmatch(r"([A-G])([#b]*)(\d)", pitch).groups()
    value = len(alter) * (1 if "#" in alter else -1)
    kind = {1: "quarter", 2: "half", 4: "whole"}[length]
    timed = "" if "<grace" in before else f"<duration>{length}</duration>"
    return (f"<note>{before}<pitch><step>{step}</step>{f'<alter>{value}</alter>' if value else ''}<octave>{octave}</octave></pitch>{timed}{extra}"
            f"<voice>{voice}</voice><type>{kind}</type>{after}<staff>{staff}</staff></note>")


def piece(*bars, fifths=0, clef="<sign>G</sign><line>2</line>", staves=1):
    clefs = "".join(f'<clef number="{n}">{clef}</clef>' for n in range(1, staves + 1))
    opening = (f"<attributes><divisions>1</divisions><key><fifths>{fifths}</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>"
               f"<staves>{staves}</staves>{clefs}</attributes>")
    measures = "".join(f'<measure number="{n}">{opening if n == 1 else ""}{bar}</measure>' for n, bar in enumerate(bars, 1))
    return (f'<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>'
            f'<part id="P1">{measures}</part></score-partwise>').encode()


def drawn_signs(score: bytes) -> list[tuple[str, str]]:
    root = ET.fromstring(load_toolkit(score).getMEI())
    found = []
    for drawn in root.iter(f"{MEI}note"):
        sign = drawn.get("accid") or next((a.get("accid") for a in drawn.findall(f"{MEI}accid") if a.get("accid")), "")
        found.append((drawn.get("pname") + drawn.get("oct"), sign))
    return found


BACK = "<backup><duration>4</duration></backup>"
TIE_START, TIE_STOP = '<tie type="start"/>', '<tie type="stop"/>'
TIED = "<notations><tied type='{}'/></notations>"


def octave_shift(kind):
    return f'<direction placement="above"><direction-type><octave-shift type="{kind}" size="8"/></direction-type><staff>1</staff></direction>'


@pytest.mark.parametrize("score,signs", [
    (piece(note("F#4") + note("F#4") + note("F4") + note("F#5")), ["s", "", "n", "s"]),
    (piece(note("F4") + note("F#4", 2) + note("B4"), fifths=1), ["n", "s", ""]),
    (piece(note("F#4", 4, extra=TIE_START), note("F#4", 2, extra=TIE_STOP) + note("F#4", 2)), ["s", "", "s"]),
    (piece(note("F#4", before="<grace/>") + note("F#4", 2) + note("F4", 2)), ["s", "", "n"]),
    (piece(note("G4", before="<grace/>") + note("G#4", before="<grace/>") + note("A4", 4)), ["", "s", ""]),
    (piece(note("F4", before="<grace/>") + "<note><grace/><chord/><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><voice>1</voice><type>quarter</type></note>" + note("A4", 4)), ["n", "s", ""]),
    (piece(note("F#4", 4, extra=TIE_START) + BACK + note("F#4", 4, 2, extra=TIE_START), note("F#4", 4, extra=TIE_STOP) + BACK + note("F#4", 4, 2, extra=TIE_STOP)), ["s", "", "", ""]),
    (piece(note("F#4", 4).replace("<alter>1<", "<alter>0.5<"), fifths=1), [""]),
    (piece(note("F#4", 4) + BACK + note("D4", 2, 2) + note("F#4", 2, 2)), ["s", "", ""]),
    (piece(note("D5", 2) + note("F4", 2) + BACK + note("F#4", 4, 2)), ["", "n", "s"]),
    (piece(note("F#4", 4) + BACK + note("F#4", 4, 2, 2), staves=2), ["s", "s"]),
    (piece(octave_shift("down") + note("F#6", 2) + octave_shift("stop") + note("F#6", 2)), ["s", "s"]),
    (piece(octave_shift("down") + note("F#6", 2) + octave_shift("stop") + note("F5", 2)), ["s", "n"]),
    (piece(note("F4", 4) + BACK + note("F#4", 4, 2)), ["n", "s"]),
    (piece(note("F#4", 4), clef="<sign>percussion</sign>"), [""]),
    (piece(note("F#4", 2, after="<accidental>sharp</accidental>") + note("F#4", 2, after="<accidental cautionary='yes'>sharp</accidental>"),
           note("F#4", 2) + note("F#4", 2)), ["s", "s", "s", ""]),
], ids=["within a bar", "against the key", "tie over a bar line", "grace note", "grace notes one after the other", "grace notes in a chord", "tie in two voices", "quarter tone", "two voices", "later in another voice", "two staves",
        "after an octave mark", "same line after an octave mark", "two notes on one line", "percussion", "signs in one bar only"])
def test_each_drawn_note_reads_as_it_sounds(score, signs):
    assert [sign for _, sign in drawn_signs(score)] == signs


@pytest.mark.parametrize("name", ["franz-schlummerlied-bars-9-10.musicxml", "brahms-dein-blaues-auge-bars-15-16.musicxml"])
def test_an_old_sign_of_a_natural_and_a_sharp_or_flat_sounds_as_the_file_says(name):
    score = (DATA / "signs" / name).read_bytes()
    written = Counter((pitch.findtext("step"), int(pitch.findtext("octave")), int(pitch.findtext("alter", "0"))) for pitch in ET.fromstring(score).iter("pitch"))
    index = marked_index(score)
    pitches = [event.pitch for bar in index.measures for event in bar.events if event.pitch]
    assert Counter(map(spelled, pitches)) == written
    assert {note.pitch for note in perform(index)[0]} == set(map(midi, pitches))


def test_a_corrected_bar_leaves_the_rest_of_a_score_without_signs_readable():
    score = piece(note("F#4", 4), note("G4", 4), note("C#5", 4))
    corrected = correct.replace_bars(score, correct.bars_from_musicxml(score, 2).replace("G4", "G#4"))
    assert notes_a_player_would_misread(load_toolkit(corrected).getMEI()) == []
    assert [sign for _, sign in drawn_signs(corrected)] == ["s", "s", "s"]


@pytest.mark.parametrize("path", [path for path in sorted(DATA.rglob("*.mid")) if "played" not in path.name], ids=lambda path: path.name)
def test_a_midi_file_is_drawn_with_the_signs_its_notes_need(path):
    assert notes_a_player_would_misread(load_toolkit(rebuild(path.read_bytes())).getMEI()) == []


def test_the_piano_version_of_a_score_without_signs_has_them():
    bare = without_signs((DATA / "export-mozart-k458.musicxml").read_bytes())
    assert notes_a_player_would_misread(load_toolkit(piano.reduce(bare, None)).getMEI()) == []


def test_a_note_after_two_pitches_on_its_line_has_its_sign():
    version = piano.reduce((DATA / "signs/schumann-op41-3-bar-597.musicxml").read_bytes(), None)
    assert notes_a_player_would_misread(load_toolkit(version).getMEI()) == []


@pytest.mark.parametrize("value", ["", " ", "x", "nan", "1e999", "-1e30"])
@pytest.mark.parametrize("field", ["alter", "octave", "step", "fifths"])
def test_a_value_that_cannot_be_read_does_not_stop_the_score_loading(field, value):
    score = piece(note("F#4") + note("F#4", 2) + note("G4"))
    broken = re.sub(rf"<{field}>[^<]*</{field}>", f"<{field}>{value}</{field}>", score.decode(), count=1).encode()
    assert "<measure" in load_toolkit(broken).getMEI()


def test_a_sign_printed_above_its_note_is_not_printed_beside_it_too():
    root = ET.fromstring(musicxml_text((Path(music21.__file__).parent / "corpus/lusitano/allor_che_ignuda.mxl").read_bytes()))
    for part in root.findall("part"):
        write_signs(part.findall("measure"), [])
    marked = [note for note in root.iter("note") if note.find("notations/accidental-mark") is not None]
    assert len(marked) == 4 and not [note for note in marked if note.find("accidental") is not None]
