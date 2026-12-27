import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests/data"
sys.path.insert(0, str(ROOT / "tools"))

from import_faults_check import SVG, XML_ID, check_file

from engine import stacked_voices
from engine.annotate import render
from engine.annotations import AnnotationList
from engine.octave_lines import octave_lines
from engine.render import load_toolkit, musicxml_text
from engine.score import MEI
from engine.signs import drop_signs_of_hidden_notes, write_signs


@pytest.fixture(autouse=True)
def engine_as_it_was(monkeypatch):
    from engine import render

    for name in ("_join_words_to_dynamics", "_drop_title_and_pedal_words", "_importable"):
        monkeypatch.setattr(render, name, getattr(render, name))


@pytest.mark.parametrize("name, kind", [
    ("import_faults/schubert-am-meer-bars-13-17.musicxml", "time"),
    ("import_faults/debussy-reflets-bar-24.musicxml", "time"),
    ("import_faults/debussy-reflets-bar-24.musicxml", "order"),
    ("import_faults/written-by-us-triplets-inside-triplets.musicxml", "apart"),
    ("local/import_faults/ravel-oiseaux-tristes-bar-17.musicxml", "apart"),
    ("chopin_ballade_op23_pdmx.mxl", "time"),
    ("pdf_warnings/lang_auf_der_reise_audiveris.musicxml", "time"),
    ("chopin_ballade_op23_pdmx.mxl", "sign"),
    ("chopin_ballade_op23_pdmx.mxl", "grace ties"),
    ("import_faults/white-swallows-bars-31-33.musicxml", "words"),
    ("import_faults/schubert-fruehlingssehnsucht-bars-35-39.musicxml", "dashes"),
])
def test_the_page_says_what_the_file_says(name, kind):
    assert check_file(DATA / name)[kind] == []


def words(mei: str, tag: str) -> list[str]:
    return ["".join(mark.itertext()).strip() for mark in ET.fromstring(mei).iter(f"{MEI}{tag}")]


def test_a_word_before_a_loudness_sign_is_drawn_before_it():
    assert "rall. f" in words(load_toolkit((DATA / "import_faults/white-swallows-bars-31-33.musicxml").read_bytes()).getMEI(), "dynam")


def test_a_word_cut_by_a_change_of_voice_keeps_its_hyphen():
    syllables = words(load_toolkit((DATA / "import_faults/schubert-fruehlingssehnsucht-bars-35-39.musicxml").read_bytes()).getMEI(), "syl")
    assert {"grü-", "ssen-", "bräut-"} <= set(syllables)


def test_an_opening_tempo_that_names_the_movement_stays():
    root = ET.fromstring(musicxml_text((DATA / "chopin_nocturne_op9_no2.mxl").read_bytes()))
    if (title := root.find("movement-title")) is None:
        title = ET.Element("movement-title")
        root.insert(1 if root.find("work") is not None else 0, title)
    title.text = "Andante"
    assert "Andante" in words(load_toolkit(ET.tostring(root)).getMEI(), "dir")


def test_notes_from_the_other_staff_follow_a_clef_that_stands_before_them():
    toolkit = load_toolkit((DATA / "import_faults/debussy-reflets-bar-71.musicxml").read_bytes())
    bar = next(ET.fromstring(toolkit.getMEI()).iter(f"{MEI}measure"))
    page = {group.get("id"): group for group in ET.fromstring(toolkit.renderToSVG(1)).iter(f"{SVG}g")}
    crossing = [chord for chord in bar.iter(f"{MEI}chord") if chord.get("staff") == "2"]
    g4 = [note for chord in crossing for note in chord.iter(f"{MEI}note") if (note.get("pname"), note.get("oct")) == ("g", "4")]
    heights = {re.search(r",\s*(-?\d+)", next(page[sign.get(XML_ID)].iter(f"{SVG}use")).get("transform"))[1] for sign in [*g4, *bar.iter(f"{MEI}clef")]}
    assert g4 and len(heights) == 1


@pytest.mark.parametrize("length", [-43, 0, 1])
def test_a_note_with_an_impossible_length_does_not_stop_the_page(length, tmp_path):
    bar = (DATA / "import_faults/debussy-reflets-bar-24.musicxml").read_text().replace("<duration>43</duration>", f"<duration>{length}</duration>", 1)
    (tmp_path / "bar.musicxml").write_text(bar.replace("<divisions>1024<", "<divisions>1024000<") if length == 1 else bar)
    draw = "import sys; from pathlib import Path; from engine.render import load_toolkit; print(load_toolkit(Path(sys.argv[1]).read_bytes()).getMEI())"
    drawn = subprocess.run([sys.executable, "-c", draw, tmp_path / "bar.musicxml"], cwd=ROOT, capture_output=True, text=True, timeout=30, check=True).stdout
    assert drawn[drawn.index("<measure"):].count("<note ") == bar.count("<pitch>")


def hidden_brackets(bar: ET.Element) -> list[ET.Element]:
    return [tuplet for tuplet in bar.iter(f"{MEI}tuplet") if tuplet.get("num.visible") == tuplet.get("bracket.visible") == "false"]


def test_a_part_without_a_time_unit_does_not_stop_the_page():
    root = ET.parse(DATA / "part_writing_bwv282.musicxml").getroot()
    broken = root.findall("part")[1]
    for unit in broken.iter("divisions"):
        unit.text = "0"
    assert len(re.findall("<staffDef ", load_toolkit(ET.tostring(root)).getMEI())) == 4


def test_a_voice_that_is_in_time_is_left_as_it_was():
    mei = load_toolkit((DATA / "local/ravel-oiseaux-tristes-scan-verovio-crashed-beam-setting0.mxl").read_bytes()).getMEI()
    bar = next(bar for bar in ET.fromstring(mei).iter(f"{MEI}measure") if bar.get("n") == "37")
    assert hidden_brackets(bar) == []


def test_a_voice_whose_triplets_fill_the_bar_gets_no_empty_one():
    mei = load_toolkit((DATA / "import_faults/jaell-reverie-bars-81-82.musicxml").read_bytes()).getMEI()
    bar = next(bar for bar in ET.fromstring(mei).iter(f"{MEI}measure") if bar.get("n") == "82")
    brackets = hidden_brackets(bar)
    assert brackets and all(bracket.find(f".//{MEI}note") is not None for bracket in brackets)


def test_a_whole_rest_in_a_bar_of_three_quarters_keeps_its_width():
    score = musicxml_text((DATA / "pdf_warnings/schubert_die_stadt.mxl").read_bytes())
    drawn = ET.fromstring(load_toolkit(re.sub(r'<rest measure="yes"/>(.*?</voice>)', r"<rest/>\1<type>whole</type>", score, flags=re.S).encode()).getMEI())
    as_written = ET.fromstring(load_toolkit(score.encode()).getMEI())
    assert len(list(drawn.iter(f"{MEI}mRest"))) == len(list(as_written.iter(f"{MEI}mRest"))) > 0
    assert not any(bracket.find(f"{MEI}rest[@dur='1']") is not None for bracket in hidden_brackets(drawn))


def test_a_note_tied_to_a_hidden_one_shows_its_sign():
    score = ET.fromstring(musicxml_text((DATA / "chopin_prelude_op28_no4_reading.musicxml").read_bytes()))
    bars = score.find("part").findall("measure")
    first, held = (next(note for note in bar.iter("note") if note.findtext("pitch/step") == "G" and note.findtext("pitch/alter") == "1"
                        and note.find(f"tie[@type='{end}']") is not None) for bar, end in ((bars[8], "start"), (bars[9], "stop")))
    first.set("print-object", "no")
    drop_signs_of_hidden_notes(bars)
    write_signs(bars, octave_lines(bars), on_hidden_notes=False)
    assert held.findtext("accidental") == "sharp"


def test_a_gap_put_in_time_keeps_its_length_for_the_steps_after_it():
    mei = ET.fromstring(load_toolkit((DATA / "import_faults/debussy-reflets-bar-71.musicxml").read_bytes()).getMEI())
    gaps = [gap for bracket in hidden_brackets(mei) for gap in bracket.iter(f"{MEI}space")]
    assert gaps and all(gap.get("dur.ppq") for gap in gaps)


@pytest.mark.parametrize("name, tremolos", [("viardot-reve-de-jesus-bar-2", 2), ("mahler-in-diesem-wetter-bar-5", 1)])
def test_a_tremolo_between_two_notes_has_both_notes_and_its_beams(name, tremolos):
    drawn = render((DATA / f"import_faults/{name}.musicxml").read_bytes(), AnnotationList(annotations=[]), view="clean")
    pairs = [group for page in drawn.svgs for group in ET.fromstring(page).iter(f"{SVG}g") if group.get("class") == "fTrem"]
    heads = [sum(part.get("class") == "notehead" for part in pair.iter(f"{SVG}g")) for pair in pairs]
    assert (heads, [len(pair.findall(f"{SVG}polygon")) for pair in pairs]) == ([2] * tremolos, [3] * tremolos)


@pytest.mark.parametrize("kind", ["bTrem", "fTrem"])
def test_a_tremolo_that_makes_room_for_another_voice_keeps_its_notes(kind):
    toolkit = load_toolkit((DATA / "import_faults/viardot-reve-de-jesus-bar-2.musicxml").read_bytes())
    toolkit.loadData(re.sub(r'<fTrem\b[^>]*(xml:id="[^"]*")[^>]*>(.*?<note\b[^>]*/>).*?</fTrem>', r"<bTrem \1>\2</bTrem>", toolkit.getMEI(), flags=re.S) if kind == "bTrem" else toolkit.getMEI())
    before = toolkit.getMEI()
    notes = [note.get(XML_ID) for tremolo in ET.fromstring(before).iter(f"{MEI}{kind}") for note in tremolo.iter(f"{MEI}note")]
    toolkit.loadData(stacked_voices._step_aside(before, dict.fromkeys(notes, 1)))
    assert notes and [note.get(XML_ID) for tremolo in ET.fromstring(toolkit.getMEI()).iter(f"{MEI}{kind}") for note in tremolo.iter(f"{MEI}note")] == notes
