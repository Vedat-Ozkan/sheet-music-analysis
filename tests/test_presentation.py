import re
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from engine.render import _short_name, load_toolkit


def _score(names: list[str], *, directions: tuple[str, ...] = (), group: str = "") -> bytes:
    parts = "".join(f'<score-part id="P{i}"><part-name>{escape(n)}</part-name></score-part>' for i, n in enumerate(names))
    bodies = "".join(
        f'<part id="P{i}"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>'
        f'<clef><sign>G</sign><line>2</line></clef></attributes>'
        + (
            "".join(f"<direction placement=\"below\"><direction-type><words>{d}</words></direction-type></direction>" for d in directions)
            if i == 0
            else ""
        )
        + '<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>'
        for i in range(len(names))
    )
    return f'<?xml version="1.0"?><score-partwise version="3.1"><part-list>{group}{parts}</part-list>{bodies}</score-partwise>'.encode()


def _mei(names: list[str], **kwargs) -> str:
    return load_toolkit(_score(names, **kwargs)).getMEI()


@pytest.mark.parametrize(
    "name,short",
    [
        ("Violin", "Vln."),
        ("Violin 2", "Vln. II"),
        ("1st Violin", "Vln. I"),
        ("Violino I", "Vln. I"),
        ("Violoncello", "Vc."),
        ("Violoncello.", "Vc."),
        ("Violin II.", "Vln. II"),
        ("Violone", "Vne."),
        ("Violone e Organo", "Vne. e Org."),
        ("Contrabbasso", "D.B."),
        ("Violoncellos", "Vc."),
        ("Contrabasses", "D.B."),
        ("Oboi", "Ob."),
        ("Clarinetto in B", "Cl."),
        ("Horns in F 1 & 2", "Hn. I, II"),
        ("Bass Clarinet", "B. Cl."),
        ("Alto Saxophone", "A. Sax."),
        ("Tenor Trombone", "Trb."),
        ("Soprano", "S."),
        ("T", "T."),
        ("Choir", "Ch."),
        ("VIOLA", "Vla."),
    ],
)
def test_known_part_names_get_the_standard_abbreviation(name, short):
    assert _short_name(name) == short


@pytest.mark.parametrize("name", ["Right hand", "Left hand", "Violn", "Synth Pad", "Cowbell", "Staff 1", ""])
def test_unknown_names_get_no_short_name(name):
    assert _short_name(name) == ""


def test_short_names_reach_the_mei_only_for_known_parts():
    mei = _mei(["Violin 1", "Cowbell"])
    assert re.findall(r"<labelAbbr\b[^>]*>(?:<[^>]+>)*([^<]*)", mei) == ["Vln. I"]


def test_quartet_gets_one_whole_ensemble_bracket():
    mei = _mei(["Violin 1", "Violin 2", "Viola", "Cello"])
    assert len(re.findall(r'<grpSym\b[^>]*symbol="bracket"', mei)) == 1


def test_large_ungrouped_score_gets_no_bracket():
    mei = _mei([f"Part {i}" for i in range(9)])
    assert "<grpSym" not in mei


def test_piano_gets_no_added_bracket():
    mei = _mei(["Piano", "Piano"])
    assert 'symbol="bracket"' not in mei


def test_file_that_defines_a_group_is_untouched():
    group = '<part-group type="start" number="1"><group-symbol>brace</group-symbol></part-group>'
    stop = '<part-group type="stop" number="1"/>'
    names = ["Violin 1", "Violin 2", "Viola", "Cello"]
    parts = "".join(f'<score-part id="P{i}"><part-name>{n}</part-name></score-part>' for i, n in enumerate(names))
    score = _score(names).decode().replace(parts, group + parts + stop).encode()
    mei = load_toolkit(score).getMEI()
    assert 'symbol="brace"' in mei and 'symbol="bracket"' not in mei


@pytest.mark.parametrize("word", ["Ped.", "Ped", "Pedal"])
def test_typed_pedal_signs_are_removed(word):
    assert not {word, "*"} & set(re.sub(r"<[^>]+>", "|", _mei(["Violin"], directions=(word, "*"))).split("|"))


@pytest.mark.parametrize("word", ["2. Ped", "Ped. simile", "senza Ped.", "con Pedale"])
def test_words_about_the_pedal_stay(word):
    assert word in re.sub(r"<[^>]+>", "|", _mei(["Violin"], directions=(word,))).split("|")


def test_typed_pedal_signs_stay_on_a_clean_copy():
    mei = load_toolkit(_score(["Violin"], directions=("Ped.", "*")), print_pedals=True).getMEI()
    assert {"Ped.", "*"} <= set(re.sub(r"<[^>]+>", "|", mei).split("|"))


def test_a_star_that_points_to_a_footnote_stays():
    score = (Path(__file__).parent / "data/words/schumann-op-48-9-bars-44-51.musicxml").read_bytes()
    assert re.findall(r">\s*(\*)\s*<", load_toolkit(score).getMEI())


def test_a_pedal_word_after_an_empty_mark_takes_no_bar_with_it():
    passage = (Path(__file__).parent / "data/kinkel-op15-2-bars-1-3-piano.musicxml").read_bytes()
    root = ET.fromstring(passage)
    first, _, third = root.iter("measure")
    for bar, words in ((first, "<words />"), (third, "<words>Ped.</words>")):
        bar.append(ET.fromstring(f"<direction><direction-type>{words}</direction-type></direction>"))
    count = lambda mei: (mei.count("<measure "), mei.count("<note "))
    marked = load_toolkit(ET.tostring(root)).getMEI()
    assert "Ped." not in marked
    assert count(marked) == count(load_toolkit(passage).getMEI())


def test_other_directions_stay():
    mei = _mei(["Violin"], directions=("dolce", "Pedro", "Ped.", "*"))
    text = re.sub(r"<[^>]+>", "|", mei)
    assert "dolce" in text and "Pedro" in text


def test_only_large_scores_hide_resting_staves():
    assert 'optimize="true"' not in _mei(["Violin 1", "Violin 2", "Viola", "Cello"])
    assert 'optimize="true"' in _mei([f"Part {i}" for i in range(9)])


def test_only_directions_that_name_the_piece_or_composer_are_dropped():
    header = ('<movement-title>I</movement-title>'
              '<identification><creator type="composer">W. A. Mozart</creator></identification><part-list>')
    score = _score(["Violin"], directions=("Tempo I", "Il basso", "Sonata by W. A. Mozart", "W. A. Mozart"))
    text = re.sub(r"<[^>]+>", "|", load_toolkit(score.replace(b"<part-list>", header.encode(), 1)).getMEI().split("</meiHead>")[1]).split("|")
    assert "Tempo I" in text and "Il basso" in text
    assert "Sonata by W. A. Mozart" not in text and "W. A. Mozart" not in text


def test_a_name_no_one_gave_a_part_is_not_printed():
    labels = re.findall(r"<label\b[^>]*>([^<]*)</label>", _mei(["XPart 1", "XPart 0", "MusicXML Part", "Part of the choir"]))
    assert labels == ["Part of the choir"]
