import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from engine import annotate, output_checks
from engine.annotations import AnnotationList
from engine.overlay import PageLayout
from engine.render import load_toolkit, musicxml_text
from engine.score import ScoreIndex

DATA = Path(__file__).parent / "data"
SCORES = ["part_writing_bwv303.musicxml", "triplet_mayer.musicxml", "export-brahms-118-2.musicxml", "chord_symbols/amazing-grace-lead-sheet.musicxml", "export-mozart-k458.musicxml"]


def index(data: bytes) -> ScoreIndex:
    return ScoreIndex(load_toolkit(data).getMEI())


def facts(data: bytes) -> list:
    return [(bar.name, bar.length, bar.chord_symbols,
             sorted((event.staff, event.onset, event.pitch or "", event.duration, event.grace) for event in bar.events))
            for bar in index(data).measures]


def in_three_times_the_unit_from_the_middle(data: bytes) -> bytes:
    root = ET.fromstring(musicxml_text(data))
    for part in root.findall("part"):
        bars = part.findall("measure")
        divisions = int(part.findtext("measure/attributes/divisions"))
        for bar in bars[len(bars) // 2:]:
            for length in [*bar.iter("duration"), *bar.iter("offset"), *bar.iter("divisions")]:
                length.text = str(int(length.text) * 3)
        middle = bars[len(bars) // 2]
        attributes = ET.Element("attributes")
        ET.SubElement(attributes, "divisions").text = str(divisions * 3)
        middle.insert(0, attributes)
    return ET.tostring(root)


@pytest.mark.parametrize("name", SCORES)
def test_a_score_that_changes_its_time_unit_halfway_reads_the_same(name):
    data = (DATA / name).read_bytes()
    assert facts(in_three_times_the_unit_from_the_middle(data)) == facts(data)


def with_chord_names_at_the_start_of_the_bar(data: bytes) -> bytes:
    root = ET.fromstring(musicxml_text(data))
    for bar in root.iter("measure"):
        cursor = 0
        for element in list(bar):
            if element.tag == "harmony":
                bar.remove(element)
                ET.SubElement(element, "offset").text = str(cursor)
                bar.insert(next(place for place, other in enumerate(bar) if other.tag == "note"), element)
            elif element.find("chord") is None:
                cursor += int(element.findtext("duration") or 0)
    return ET.tostring(root)


def test_chord_names_placed_by_an_offset_stay_on_their_beats_when_the_time_unit_changes():
    data = (DATA / "chord_symbols/amazing-grace-lead-sheet.musicxml").read_bytes()
    moved = with_chord_names_at_the_start_of_the_bar(data)
    chords = [bar.chord_symbols for bar in index(data).measures]
    assert any(at for bar in chords for at, _ in bar)
    assert [bar.chord_symbols for bar in index(in_three_times_the_unit_from_the_middle(moved)).measures] == chords


BLANKS = ["<duration/>", "<offset/>", "<divisions/>", "<divisions>two</divisions>"]


@pytest.mark.parametrize("blank", BLANKS)
def test_a_blank_number_does_not_stop_a_score_that_changes_its_time_unit(blank):
    data = in_three_times_the_unit_from_the_middle((DATA / "chord_symbols/amazing-grace-lead-sheet.musicxml").read_bytes())
    root = ET.fromstring(data)
    bar = root.findall("part/measure")[-1]
    holder = ET.SubElement(bar, {"<duration/>": "forward", "<offset/>": "direction"}.get(blank, "attributes"))
    holder.append(ET.fromstring(blank))
    assert len(index(ET.tostring(root)).measures) == len(index(data).measures)
    assert len(index(without_written_lengths(ET.tostring(root))).measures) == len(index(data).measures)


def without_written_lengths(data: bytes) -> bytes:
    root = ET.fromstring(musicxml_text(data))
    for note in root.iter("note"):
        for holder, tags in ((note, ("type", "dot", "time-modification", "beam", "stem")), (note.find("notations"), ("tuplet",))):
            for tag in tags if holder is not None else ():
                for element in holder.findall(tag):
                    holder.remove(element)
    return ET.tostring(root)


def sounding(data: bytes) -> list:
    found = []
    for bar in index(data).measures:
        ends = {}
        for event in sorted((event for event in bar.events if event.pitch and not event.grace), key=lambda event: event.onset):
            key = event.staff, event.layer, event.pitch
            if (held := ends.get(key)) and held[2] and held[1] == event.onset:
                held[1:] = [event.onset + event.duration, event.tied]
            else:
                ends[key] = held = [event.onset, event.onset + event.duration, event.tied]
                found.append((bar.name, key, held))
    return sorted((name, key, *held[:2]) for name, key, held in found)


def drawn_lengths(data: bytes) -> list[list]:
    mei = ET.fromstring(load_toolkit(data).getMEI())
    graces = {note for grace in mei.iter() if grace.get("grace") for note in grace.iter()}
    name = "{http://www.music-encoding.org/ns/mei}"
    return [sorted((chord.tag, chord.get("dur") or "", chord.get("dots") or "") for chord in bar.iter() if chord.tag in (f"{name}note", f"{name}rest", f"{name}chord")
                   and chord not in graces and (chord.get("dur") or chord.get("dur.ppq"))) for bar in mei.iter(f"{name}measure")]


TYPED = ["part_writing_bwv303.musicxml", "part_writing_bwv245.14.musicxml", "triplet_mayer.musicxml",
         "export-mozart-k458.musicxml", "export-brahms-118-2.musicxml"]


@pytest.mark.parametrize("name", TYPED)
def test_a_score_without_note_types_reads_and_draws_the_lengths_its_durations_give(name):
    data = (DATA / name).read_bytes()
    assert sounding(without_written_lengths(data)) == sounding(data)
    assert drawn_lengths(without_written_lengths(data)) == drawn_lengths(data)


@pytest.mark.parametrize("name", TYPED[1:])
def test_a_score_that_gives_dots_but_no_note_types_draws_each_dot_once(name):
    data = (DATA / name).read_bytes()
    root = ET.fromstring(musicxml_text(data))
    for note in root.iter("note"):
        for kind in note.findall("type"):
            note.remove(kind)
    assert drawn_lengths(ET.tostring(root)) == drawn_lengths(data)


def test_rests_and_long_notes_without_a_type_keep_their_beats_and_are_drawn():
    def note(length: int, pitch: str = "") -> str:
        kind = f"<pitch><step>{pitch}</step><octave>4</octave></pitch>" if pitch else "<rest/>"
        return f"<note>{kind}<duration>{length}</duration></note>"

    bars = [note(3) + note(15, "C") + note(8, "D") + note(4, "E") + note(18, "F"), note(48)]
    opening = "<attributes><divisions>12</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>"
    data = ("<score-partwise><part-list><score-part id='P1'><part-name/></score-part></part-list><part id='P1'>"
            + "".join(f"<measure number='{number}'>{opening if number == 1 else ''}{bar}</measure>" for number, bar in enumerate(bars, 1))
            + "</part></score-partwise>").encode()
    assert [(pitch, start * 12, end * 12) for _, (_, _, pitch), start, end in sorted(sounding(data), key=lambda found: found[2])] == [
        ("C4", 3, 18), ("D4", 18, 26), ("E4", 26, 30), ("F4", 30, 48)]
    mei = load_toolkit(data).getMEI()
    assert mei.count("<mRest") == 1
    assert all("dur=" in element for element in re.findall(r"<(?:note|rest|chord)\b[^>]*>", mei))


def one_note_without_a_type(length: str, inside: str = "") -> bytes:
    return ("<score-partwise><part-list><score-part id='P1'><part-name/></score-part></part-list><part id='P1'><measure number='1'>"
            "<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>"
            f"<note><pitch><step>C</step><octave>4</octave></pitch><duration>{length}</duration>{inside}</note>"
            "</measure></part></score-partwise>").encode()


@pytest.mark.parametrize("length", ["33", "13000", "1000000"])
def test_a_note_without_a_type_that_is_longer_than_any_note_value_is_not_cut_into_tied_notes(length):
    assert load_toolkit(one_note_without_a_type(length)).getMEI().count("<note ") == 1


@pytest.mark.parametrize("ratio", ["<normal-notes>2</normal-notes>", "<actual-notes>3</actual-notes>", "<actual-notes>three</actual-notes><normal-notes>2</normal-notes>",
                                   "<actual-notes>3</actual-notes><normal-notes>0</normal-notes>"])
def test_a_note_without_a_type_in_a_tuplet_that_does_not_give_its_two_numbers_is_left_as_the_file_has_it(ratio):
    assert load_toolkit(one_note_without_a_type("1", f"<time-modification>{ratio}</time-modification>")).getMEI().count("<note ") == 1


def with_a_section_name_over_every_bar(data: bytes) -> bytes:
    root = ET.fromstring(musicxml_text(data))
    for number, bar in enumerate(root.findall("part")[0].findall("measure"), 1):
        name = ET.fromstring(f"<direction placement='above'><direction-type><words>Second verse, part {number} M1 R1</words></direction-type></direction>")
        bar.insert(next(place for place, element in enumerate(bar) if element.tag == "note"), name)
    return ET.tostring(root)


@pytest.mark.parametrize("bars", [None, "first", "middle", "last"])
@pytest.mark.parametrize("name", ["triplet_mayer.musicxml", "export-mozart-k458.musicxml", "part_writing_bwv245.40.musicxml"])
def test_section_names_wider_than_their_bars_crush_no_line_and_lose_no_bar(name, bars, monkeypatch):
    data = with_a_section_name_over_every_bar((DATA / name).read_bytes())
    chosen = index(data).measures
    third = len(chosen) // 3
    chosen = {None: chosen, "first": chosen[:third * 2], "middle": chosen[third:third * 2], "last": chosen[third:]}[bars]
    drawn = {}
    monkeypatch.setattr(output_checks, "check_drawing", lambda layouts, output, _: drawn.update({output: layouts}))
    annotate.render(data, AnnotationList(annotations=[]), measures=bars and (chosen[0].number, chosen[-1].number)).print_pages()
    for layouts in drawn.values():
        lines = [system.measures for layout in layouts for system in layout.systems]
        assert not any(map(output_checks.crushed, layouts))
        assert [bar.id for line in lines for bar in line] == [segment.id for measure in chosen for segment in measure.segments]
        assert all(len(line) > 1 for line in lines[:-1])


def natural_widths(data: bytes, bars: tuple[int, int]) -> dict[str, float]:
    toolkit = load_toolkit(data, annotate.ANNOTATED_OPTIONS | {"breaks": "none", "noJustification": True, "pageHeight": annotate.ONE_PAGE_HEIGHT})
    found = ScoreIndex(toolkit.getMEI())
    toolkit.select({"measureRange": found.measure_range(*bars)})
    toolkit.redoLayout()
    return {bar.id: bar.x1 - bar.x0 for system in PageLayout(toolkit.renderToSVG(1), found).systems for bar in system.measures}


FULLEST_LINE = 1.2


@pytest.mark.parametrize("name, named, bars", [
    ("users/piano-shifted-swell-signs.musicxml", False, (1, 30)), ("users/piano-shifted-swell-signs.musicxml", False, (1, 75)),
    ("pdf_warnings/haydn_she_never_told_variant2.mxl", True, (1, 10)), ("pdf_warnings/haydn_she_never_told_variant2.mxl", True, (9, 24)),
    ("mozart-quartet-k155-reading.musicxml", True, (9, 24)),
], ids=["piano-1-30", "piano-1-75", "haydn-named-1-10", "haydn-named-9-24", "k155-named-9-24"])
def test_an_excerpt_has_no_line_of_one_bar_and_no_line_filled_beyond_its_width(name, named, bars, monkeypatch):
    if not (DATA / name).exists():
        pytest.skip("users' files are kept out of the repository")
    data = (DATA / name).read_bytes()
    data = with_a_section_name_over_every_bar(data) if named else data
    widths = natural_widths(data, bars)
    drawn = {}
    monkeypatch.setattr(output_checks, "check_drawing", lambda layouts, output, _: drawn.update({output: layouts}))
    annotate.render(data, AnnotationList(annotations=[]), measures=bars).print_pages()
    for output, layouts in drawn.items():
        lines = [system for layout in layouts for system in layout.systems]
        assert sorted(bar.id for line in lines for bar in line.measures) == sorted(widths), output
        assert all(len(line.measures) > 1 for line in lines), (output, [len(line.measures) for line in lines])
        filled = [round(sum(widths[bar.id] for bar in line.measures) / (line.right - line.left), 2) for line in lines]
        assert max(filled) <= FULLEST_LINE, (output, filled)


def with_32nds_as_halved_16ths(data: bytes) -> bytes:
    ratio = "<time-modification><actual-notes>2</actual-notes><normal-notes>1</normal-notes></time-modification>"
    return re.sub(r"<type>32nd</type>", f"<type>16th</type>{ratio}", musicxml_text(data)).encode()


@pytest.mark.parametrize("name", ["local/debussy-voiles-bar-17.musicxml", "mozart-quartet-k155-reading.musicxml"])
def test_32nds_written_as_16ths_played_twice_as_fast_are_drawn_as_32nds(name):
    data = (DATA / name).read_bytes()
    assert sounding(with_32nds_as_halved_16ths(data)) == sounding(data)
    assert drawn_lengths(with_32nds_as_halved_16ths(data)) == drawn_lengths(data)
