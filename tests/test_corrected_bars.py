import gzip
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from engine import correct, from_notes
from engine.read_pdf import ASSUMED_PICKUP, problem_spots, with_fact
from engine.render import load_toolkit
from tools import corrected_bars_check

MEI, XML_ID = "{http://www.music-encoding.org/ns/mei}", "{http://www.w3.org/XML/1998/namespace}id"
DATA = Path(__file__).parent / "data"
SONG = (DATA / "lyrics/davies-a-little-old-man-openscore.mxl").read_bytes()
NOCTURNE = (DATA / "chopin_nocturne_op9_no2.mxl").read_bytes()
BAR = '<measure number="{}">{}</measure>'


def note(name, length, *signs, words="", kind="quarter", rest=False):
    notations = "".join(sign for sign in signs if not sign.startswith("<beam"))
    return (f'<note>{"<rest/>" if rest else f"<pitch><step>{name[0]}</step><octave>{name[1]}</octave></pitch>"}<duration>{length}</duration>'
            f'<voice>1</voice><type>{kind}</type>{"".join(sign for sign in signs if sign.startswith("<beam"))}'
            f'{f"<notations>{notations}</notations>" if notations else ""}{words}</note>')


def slur(kind, number=1):
    return f'<slur type="{kind}" number="{number}"/>'


def sung(word, syllabic="single", verse=1):
    return f'<lyric number="{verse}"><syllabic>{syllabic}</syllabic><text>{word}</text></lyric>'


def score(*bars):
    first = ("<attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
             "<clef><sign>G</sign><line>2</line></clef></attributes>")
    return ('<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Voice</part-name></score-part></part-list><part id="P1">'
            + "".join(BAR.format(number, (first if number == 1 else "") + body) for number, body in enumerate(bars, 1))
            + "</part></score-partwise>").encode()


def corrected(original, bar, *changes):
    text = correct.bars_from_musicxml(original, bar)
    for was, now in changes:
        assert was in text, text
        text = text.replace(was, now, 1)
    return correct.replace_bars(original, text)


def slurs(result):
    return [(bar.get("number"), found.findtext("pitch/step", "r"), mark.get("type"))
            for bar in ET.fromstring(result).iter("measure") for found in bar.findall("note") for mark in found.findall("notations/slur")]


def words(result):
    return [(found.findtext("pitch/step"), lyric.get("number"), lyric.findtext("text")) for found in ET.fromstring(result).iter("note") for lyric in found.findall("lyric")]


def signs_in_order(result, number):
    bar = ET.fromstring(result).find(f"part/measure[@number='{number}']")
    named = {"note": lambda one: one.findtext("pitch/step", "r"), "backup": lambda one: f"back {one.findtext('duration')}", "forward": lambda one: f"on {one.findtext('duration')}",
             "direction": lambda one: one.find("direction-type/*").get("type", "words"), "attributes": lambda one: f"clef {one.findtext('clef/sign')}" if one.find("clef") is not None else ""}
    return [said for one in bar if one.tag in named and (said := named[one.tag](one))]


FILES = ["lyrics/davies-a-little-old-man-openscore.mxl", "chopin_nocturne_op9_no2.mxl", "homr/medtner-op26-4-p3.musicxml", "careful/dvorak-silhouette-1-page1.n1",
         "homr/mendelssohn-op44-3-ii-p1.musicxml", "piano/munktell-si-tu-le-voulais-openscore.mxl"]


@pytest.mark.parametrize("name", FILES)
def test_a_note_with_another_pitch_takes_nothing_else_away(name):
    found = list(corrected_bars_check.check(DATA / name, ["pitch", "added"], 5))
    assert len(found) >= 8
    assert [record for record in found if record.get("lost") != [] or [sign for sign in record["added"] if sign[1] not in {"accidental", "staff"}]] == []


@pytest.mark.parametrize("name", FILES)
def test_another_rhythm_takes_only_signs_of_the_changed_notes_away(name):
    found = [record for record in corrected_bars_check.check(DATA / name, ["rest", "rhythm"], 5) if "refused" not in record]
    regrouped = {"beam", "tuplet", "time-modification", "slur end", "stem", "staff"}
    assert [sign for record in found for sign in record["lost"] if sign[1] not in regrouped] == []


FOUR = note("C5", 2, slur("start"), words=sung("a")) + note("D5", 2, words=sung("lit", "begin")) + note("E5", 2, words=sung("tle", "end")) + note("F5", 2, words=sung("old"))
END = note("G5", 8, slur("stop"), kind="whole", words=sung("man"))


@pytest.mark.parametrize("wanted", ["D3+D3+F#3+A3+B3+D4", "D3+F#3+B3+D4", "D3+D3+F#3+B3+B3+B3+D4"])
def test_a_note_that_stands_twice_in_a_chord_is_corrected_once(wanted):
    scan = gzip.decompress((DATA / "pdf_warnings/chopin_prelude_4_schirmer_scan_reading.musicxml.gz").read_bytes())
    bar = correct.bars_from_musicxml(scan, 25)
    assert bar.count("D3+D3+F#3+B3+B3+D4") == 1
    result = correct.replace_bars(scan, bar.replace("D3+D3+F#3+B3+B3+D4", wanted))
    chord = re.search(r"1\.1: \S+ \S+ (\S+)", correct.bars_from_musicxml(result, 25))[1]
    assert sorted(chord.split("+")) == sorted(wanted.split("+"))


def test_a_slur_over_the_bar_line_and_the_words_stay_with_a_corrected_note():
    original = score(FOUR, END)
    result = corrected(original, 1, ("C5", "B4"))
    assert slurs(result) == [("1", "B", "start"), ("2", "G", "stop")]
    assert [word for _, _, word in words(result)] == [word for _, _, word in words(original)]


def test_a_slur_moves_to_the_nearest_note_when_its_own_becomes_a_rest_and_goes_when_no_two_are_left():
    assert slurs(corrected(score(FOUR, END), 1, ("C5", "r"))) == [("1", "D", "start"), ("2", "G", "stop")]
    assert slurs(corrected(score(FOUR, END), 2, ("G5", "r"))) == [("1", "C", "start"), ("1", "F", "stop")]
    two = note("C5", 2, slur("start")) + note("D5", 2, slur("stop")) + note("E5", 4, kind="half")
    assert slurs(corrected(score(two), 1, ("D5", "r"))) == []


def test_a_note_that_begins_later_in_the_corrected_rhythm_keeps_its_word_and_its_slur():
    result = corrected(score(note("C5", 2, slur("start"), words=sung("a")) + note("D5", 2, slur("stop"), words=sung("b")) + note("E5", 4, words=sung("c"), kind="half")),
                       1, ("div=1 ts=4/4 ks=0\nm1 len=4\n1.1: 1 C5 D5 2 E5", "div=2 ts=4/4 ks=0\nm1 len=8\n1.1: 3 C5 1 D5 4 E5"))
    assert slurs(result) == [("1", "C", "start"), ("1", "D", "stop")]
    assert words(result) == [("C", "1", "a"), ("D", "1", "b"), ("E", "1", "c")]


def test_the_words_follow_their_notes_when_one_that_was_missed_is_added():
    result = corrected(score(FOUR, END), 1, ("div=1 ts=4/4 ks=0\nm1 len=4\n1.1: 1 C5 D5 E5 F5", "div=2 ts=4/4 ks=0\nm1 len=8\n1.1: 1 C5 G4 D5 E5 2 F5 2 r"))
    assert [(name, word) for name, _, word in words(result)][:4] == [("C", "a"), ("D", "lit"), ("E", "tle"), ("F", "old")]


def test_a_new_note_stands_on_the_staff_its_voice_has_moved_to():
    brahms = (DATA / "export-brahms-118-2.musicxml").read_bytes()
    text = correct.bars_from_musicxml(brahms, 5)
    result = ET.fromstring(correct.replace_bars(brahms, text.replace("1.2: 2 A4 D4 A3 F#3", "1.2: 2 A4 D4 1 A3 G#3 F#3 E3")))
    lower = [found.findtext("staff") for found in result.findall("part/measure")[5].findall("note") if found.findtext("pitch/octave") == "3"]
    assert len(lower) == 4 and set(lower) == {"2"}


def test_slurs_written_in_the_text_take_the_place_of_the_printed_ones():
    result = corrected(score(FOUR, END), 1, ("C5 D5 E5 F5", "C5 (D5 E5) G5"))
    assert slurs(result) == [("1", "D", "start"), ("1", "E", "stop")]


def test_a_new_slur_gets_a_number_no_slur_around_it_has():
    voice_2 = "<backup><duration>8</duration></backup>" + note("C4", 8, kind="whole").replace("<voice>1", "<voice>2")
    result = corrected(score(FOUR + voice_2, END + voice_2.replace("<step>C", "<step>D")), 1, ("1.2: 4 C4", "1.2: 2 (C4 D4)"))
    assert [mark.get("number") for mark in ET.fromstring(result).iter("slur")] == ["1", "2", "2", "1"]


def test_a_words_line_takes_the_place_of_the_first_verse_only():
    verses = [(name, sung(one) + sung(two, verse=2)) for name, one, two in (("C5", "a", "x"), ("D5", "b", "y"), ("E5", "c", "z"), ("F5", "d", "w"))]
    original = score("".join(note(name, 2, words=lines) for name, lines in verses))
    text = correct.bars_from_musicxml(original, 1).replace("F5", "G5") + "\n1.1w: one two three four"
    result = correct.replace_bars(original, text)
    assert [word for _, verse, word in words(result) if verse == "1"] == ["one", "two", "three", "four"]
    assert [word for _, verse, word in words(result) if verse == "2"] == ["x", "y", "z", "w"]


def test_a_triplet_keeps_its_bracket_when_one_of_its_notes_becomes_a_rest_or_dotted():
    change = "<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>"
    def third(name, *signs):
        return note(name, 2, *signs, kind="eighth").replace("</type>", f"</type>{change}")
    triplet = third("C5", '<tuplet type="start" bracket="yes"/>') + third("D5") + third("E5", '<tuplet type="stop"/>')
    original = score(triplet + note("F5", 18, kind="half").replace("</type>", "</type><dot/>")).replace(b"<divisions>2<", b"<divisions>6<")
    for was, now in (("D5", "r"), ("div=3 ts=4/4 ks=0\nm1 len=12\n1.1: 1 C5 D5 E5 9 F5", "div=6 ts=4/4 ks=0\nm1 len=24\n1.1: 3 C5 1 D5 2 E5 18 F5")):
        result = ET.fromstring(corrected(original, 1, (was, now)))
        assert [(mark.get("type"), mark.get("bracket")) for mark in result.iter("tuplet")] == [("start", "yes"), ("stop", None)]
        assert len(list(result.iter("time-modification"))) == 3
    assert [(found.findtext("type"), len(found.findall("dot"))) for found in result.iter("note")][:3] == [("eighth", 1), ("16th", 0), ("eighth", 0)]


def test_a_hidden_rest_stays_hidden_in_a_voice_with_another_rhythm():
    hidden = note("C5", 2, rest=True).replace("<note>", '<note print-object="no">')
    result = ET.fromstring(corrected(score(hidden + note("D5", 2) + note("E5", 2) + note("F5", 2)), 1, ("div=1 ts=4/4 ks=0\nm1 len=4\n1.1: 1 r D5 E5 F5", "div=2 ts=4/4 ks=0\nm1 len=8\n1.1: 2 r 3 D5 1 E5 2 F5")))
    assert [found.get("print-object") for found in result.iter("note")] == ["no", None, None, None]


CLEF = "<attributes><clef><sign>F</sign><line>4</line></clef></attributes>"
HALVES = note("C5", 4, kind="half") + CLEF + note("D4", 4, kind="half")


@pytest.mark.parametrize("was, now", [("D4", "E4"), ("div=1 ts=4/4 ks=0\nm1 len=4\n1.1: 2 C5 D4", "div=2 ts=4/4 ks=0\nm1 len=8\n1.1: 2 C5 B4 clef=F 4 D4")])
def test_a_clef_in_the_middle_of_a_corrected_bar_stays_before_its_note(was, now):
    result = corrected(score(HALVES), 1, (was, now))
    assert signs_in_order(result, 1)[-2:] == ["clef F", "D" if "clef=F" in now else "E"]
    assert signs_in_order(result, 1).count("clef F") == 1


def test_a_clef_named_in_the_text_takes_the_place_of_the_printed_one_at_that_moment():
    result = corrected(score(HALVES), 1, ("2 C5 D4", "2 C5 clef=C D4"))
    assert signs_in_order(result, 1)[1:] == ["C", "clef C", "D"]


def test_a_note_across_a_printed_clef_is_refused():
    with pytest.raises(correct.CorrectionError, match="mid-bar attributes cannot be corrected"):
        corrected(score(HALVES), 1, ("2 C5 D4", "3 C5 1 D4"))


def test_a_bar_sent_back_unchanged_leaves_the_file_as_it_is():
    for original in (SONG, NOCTURNE):
        part = ET.fromstring(correct.musicxml_text(original)).find("part").get("id")
        before = corrected_bars_check.signs_by_bar(original, part)
        handed_out = correct.bars_from_musicxml(original, 2, 5, part=part)
        assert corrected_bars_check.signs_by_bar(correct.replace_bars(original, handed_out, part=part), part) == before


def test_a_correction_and_its_reverse_leave_every_sign_of_the_bar():
    text = correct.bars_from_musicxml(NOCTURNE, 7)
    pitch = re.search(r"\b[A-G]b?5\b", text)[0]
    once = correct.replace_bars(NOCTURNE, text.replace(pitch, "C6", 1))
    back = correct.replace_bars(once, text)
    before, after = (corrected_bars_check.signs_by_bar(score, "P1")[7] for score in (NOCTURNE, back))
    assert {sign for sign in before - after if sign[0] not in {"stem", "accidental"}} == set()


def test_a_staff_the_file_leaves_short_is_filled_once_its_bar_is_corrected():
    lower = "<backup><duration>{}</duration></backup>" + note("C3", 8, kind="whole").replace("<voice>1</voice><type>whole</type>", "<voice>5</voice><type>whole</type><staff>2</staff>")
    whole = note("G4", 8, kind="whole") + lower.format(8)
    original = score(whole, note("C5", 2) + note("D5", 2) + lower.format(4), whole).replace(b"</time>", b"</time><staves>2</staves>")
    assert "1.1: 1 C5 D5 2 r" in correct.bars_from_musicxml(original, 2)
    bar = ET.fromstring(corrected(original, 2, ("C3", "D3"))).findall("part/measure")[1]
    assert [(found.findtext("pitch/step", "r"), found.findtext("duration")) for found in bar.findall("note")] == [("C", "2"), ("D", "2"), ("r", "4"), ("D", "8")]


def test_the_upbeat_that_is_made_whole_keeps_the_words_of_its_notes():
    original = (score(note("C5", 2, words=sung("Oh")), END).replace(b'<measure number="1">', b'<measure number="0" implicit="yes">')
                .replace(b'<measure number="2">', b'<measure number="1">'))
    result = correct.replace_bars(with_fact(original, ASSUMED_PICKUP), "N1 div=2 ts=4/4 ks=0\nm0 len=8\n1.1: 6 r 2 D5")
    assert words(result) == [("D", "1", "Oh"), ("G", "1", "man")]


def test_the_hand_that_is_not_sent_is_made_whole_with_the_upbeat():
    lower = "<backup><duration>2</duration></backup>" + note("C3", 2).replace("<voice>1</voice><type>quarter</type>", "<voice>5</voice><type>quarter</type><staff>2</staff>")
    original = (score(note("C5", 2) + lower, END).replace(b"</time>", b"</time><staves>2</staves>")
                .replace(b'<measure number="1">', b'<measure number="0" implicit="yes">').replace(b'<measure number="2">', b'<measure number="1">'))
    result = correct.replace_bars(with_fact(original, ASSUMED_PICKUP), "N1 div=2 ts=4/4 ks=0\nm0 len=8\n1.1: 6 r 2 D5")
    bar = ET.fromstring(result).find("part/measure")
    assert [(found.findtext("staff", "1"), found.findtext("pitch/step", "r")) for found in bar.findall("note")] == [("1", "r"), ("1", "D"), ("2", "r"), ("2", "C")]
    assert 0 not in problem_spots(result)[0]


def shown_rests(result, part, number):
    bar = next(bar for bar in ET.fromstring(correct.musicxml_text(result)).find(f"part[@id='{part}']").findall("measure") if bar.get("number") == number)
    return [found.get("print-object", "yes") for found in bar.findall("note") if found.find("rest") is not None]


def test_a_rest_written_where_a_note_stood_can_be_seen():
    result = corrected(score(note("C5", 2) + note("D5", 2) + '<forward><duration>4</duration></forward>'), 1, ("C5 D5 2 r", "C5 3 r"))
    assert shown_rests(result, "P1", "1") == ["yes"]


def test_the_rest_put_for_a_note_beside_a_gap_can_be_seen_in_a_scan_reading():
    prelude = (DATA / "chopin_prelude_op28_no4_audiveris.mxl").read_bytes()
    result = corrected(prelude, 11, ("12 r 4 A4", "16 r"))
    assert "yes" in shown_rests(result, "P1", "11")


def test_a_second_correction_finds_the_bar_as_long_as_the_first_left_it():
    song = (DATA / "pdf_warnings/kinkel_trennung_variant0.mxl").read_bytes()
    once = correct.replace_bars(song, correct.bars_from_musicxml(song, 1, part="P1").replace("F4~ 2 F4 G4 ", "F4~ 2 F4 1 G4 A4 "), part="P1")
    text = correct.bars_from_musicxml(once, 1, part="P1")
    assert "m1 len=16" in text
    assert "2 F4 G4 " in correct.bars_from_musicxml(correct.replace_bars(once, text.replace("1 G4 A4 ", "2 G4 "), part="P1"), 1, part="P1")


HAIRPIN = '<direction><direction-type><wedge type="{}"/></direction-type></direction>'


def test_a_sign_inside_a_bar_stays_at_its_place_without_an_offset_and_the_bar_is_not_doubtful():
    bar = note("C5", 2) + note("D5", 2) + HAIRPIN.format("crescendo") + note("E5", 2) + note("F5", 2) + HAIRPIN.format("stop")
    result = corrected(score(bar), 1, ("C5 D5 E5 F5", "3 C5 1 F5"))
    assert signs_in_order(result, 1) == ["clef G", "C", "back 2", "crescendo", "on 2", "F", "stop"]
    assert ET.fromstring(result).find(".//offset") is None
    assert problem_spots(result) == ([], False)


def test_a_rhythm_can_be_corrected_in_a_bar_whose_hairpin_ends_far_from_its_start():
    name = "piano/schubert-d887-ii-bar-130-openscore.musicxml"
    found = list(corrected_bars_check.check(DATA / name, ["rest", "rhythm"], 1))
    assert found and all(record["as asked"] for record in found)


@pytest.mark.parametrize("sign", ['<direction><direction-type><dashes type="start"/></direction-type></direction>', '<direction><direction-type><words>slower</words></direction-type><sound tempo="60"/></direction>',
                                  '<sound tempo="60"/>', '<figured-bass><figure><figure-number>6</figure-number></figure></figured-bass>'])
def test_every_kind_of_sign_stays_before_the_note_it_stood_at(sign):
    result = corrected(score(note("C5", 2) + note("D5", 2) + sign + note("E5", 2) + note("F5", 2)), 1, ("div=1 ts=4/4 ks=0\nm1 len=4\n1.1: 1 C5 D5", "div=2 ts=4/4 ks=0\nm1 len=8\n1.1: 1 C5 B4 2 D5"))
    bar = list(ET.fromstring(result).find("part/measure"))
    place = next(place for place, one in enumerate(bar) if one.tag == ET.fromstring(sign).tag)
    assert bar[place + 1].findtext("pitch/step") == "E"


def test_a_tie_can_go_to_the_same_note_on_the_other_staff():
    crossed = note("C5", 4, kind="half") + note("C5", 4, kind="half").replace("</note>", "<staff>2</staff></note>")
    piano = score(crossed).replace(b"<clef>", b'<staves>2</staves><clef number="1">').replace(b"</clef>", b'</clef><clef number="2"><sign>F</sign><line>4</line></clef>', 1)
    result = corrected(piano, 1, ("2 C5 C5", "2 C5~ C5"))
    assert [[tie.get("type") for tie in found.findall("tie")] for found in ET.fromstring(result).iter("note")] == [["start"], ["stop"]]


@pytest.mark.parametrize("small_note, following, ties", [
    ("D5", "C5", [["start"], [], ["stop"]]), ("C5", "C5", [["start"], ["stop"], []]), ("C5", "E5", [["start"], ["stop"], []]), ("D5", "E5", [[], [], []])])
def test_a_tie_goes_past_small_notes_over_the_bar_line_or_into_a_small_note(small_note, following, ties):
    small = note(small_note, 0, kind="eighth").replace("<pitch>", "<grace/><pitch>").replace("<duration>0</duration>", "")
    result = corrected(score(note("C5", 8, kind="whole") + small, note(following, 8, kind="whole")), 1, ("C5", "C5~"))
    assert [[tie.get("type") for tie in found.findall("tie")] for found in ET.fromstring(result).iter("note")] == ties


def drawn_slurs(result):
    mei = ET.fromstring(load_toolkit(result).getMEI())
    sounding = {one.get(XML_ID): sorted(note.get("pname") + note.get("oct") for note in one.iter(f"{MEI}note")) for tag in ("note", "chord") for one in mei.iter(f"{MEI}{tag}")}
    return [(sounding[slur.get("startid")[1:]], sounding[slur.get("endid")[1:]]) for slur in mei.iter(f"{MEI}slur")]


def test_slurs_keep_their_ends_when_the_voices_around_an_untouched_one_are_written_anew():
    piece = (DATA / "homr/medtner-op35-1-p1.musicxml").read_bytes()
    crossing = next(ends for ends in drawn_slurs(piece) if ends == (["a2", "c3"], ["c3", "e3"]))
    result = correct.replace_bars(piece, """N1 div=48 ts=2/4 ks=0
m22 len=96
1.1: 24 E4+C4 E4+C4+A4 12 G#4+E4 A4 24 G#4+B4
1.2: 48 r 24 B3 12 E4 F#4
2.5: 24 E3+C3 C3+A3 12 G#3 A3 24 B3
2.6: 48 r 24 E3 Fb3""")
    assert crossing in drawn_slurs(result)
    assert drawn_slurs(result).count((["a2", "c3"], ["e3"])) == drawn_slurs(piece).count((["a2", "c3"], ["e3"]))


def test_a_voice_added_beside_a_resting_staff_does_not_take_the_number_of_the_rest():
    page = from_notes.score_from_pages([(DATA / "careful/dvorak-silhouette-1-page1.n1").read_text()])
    result = correct.replace_bars(page, correct.bars_from_musicxml(page, 0).rstrip().replace("2.1: 2 r", "2.1: 2 r\n2.2: 1 C4 E4"))
    voices = {(found.findtext("voice"), found.find("rest") is not None) for found in ET.fromstring(result).findall("part/measure[1]/note") if found.findtext("staff") == "2"}
    assert len(voices) == len({voice for voice, _ in voices}) == 2


def test_the_rest_after_a_shortened_note_can_be_seen_beside_another_voice():
    waltz = (DATA / "rests/satie-la-diva-de-lempire-bar-26.musicxml").read_bytes()
    text = correct.bars_from_musicxml(waltz, 26, part="P2")
    result = correct.replace_bars(waltz, text.replace("1.1: 2 r 1 G4+A4 G4+A4 2 G4+A4 G4+A4", "1.1: 2 r 1 G4+A4 G4+A4 G4+A4 r 2 G4+A4"), part="P2")
    assert shown_rests(result, "P2", "26") == ["yes"] * 5


def test_the_end_of_a_voice_the_file_leaves_open_is_filled_with_a_rest_that_can_be_seen():
    reading = (DATA / "octave_lines/medtner-op35-4-bars-52-54-scan-reading.musicxml").read_bytes()
    result = corrected(reading, 54, ("2.5: 9 r 18 E0 9 G0 72 r", "2.5: 9 r 18 E0 uA#0 9 G0 72 r"))
    assert "1.3: 36 r 9 G2+E2 38 r 9 B2 16 r" in correct.bars_from_musicxml(result, 54)
