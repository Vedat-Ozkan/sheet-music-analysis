import collections
import functools
import gzip
import io
import os
import re
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from fractions import Fraction
from pathlib import Path

import numpy
import pikepdf
import pypdfium2
import pytest
from PIL import Image

from engine import tint
from engine.overlay import Box, PageLayout
from engine.performance import marked_index
from engine.missing_staves import bars_read_before_a_left_out_line, printed_staves, read_staves, systems_without_a_staff
from engine.read_pdf import CARRIED_TIME, MOST_DRAWN_PIXELS, MUSIC_LOOKAHEAD, has_staves, pages_to_read, unread_pages, drawn_pixels, enlarged_for_interline, file_facts, is_scan, page_width_height, without_oversize_pages, text_meaning, PREVIEW_OPTIONS, SETTINGS, AudiverisRun, RawReading, ReadError, ScanTooSmall, audiveris_facts, audiveris_options, audiveris_read, bars_under_a_sign_of_one_line, bars_without_a_staff, clean, join_movements, notice, number_bars, open_pdf, preview, problem_spots, _problem_spots, read_pdf, shaded_bars, uses_leland, with_unread_staves_marked, without_slurs
from engine.render import HOMR_READING, engrave, load_toolkit, noteless_beams, score_index
from engine.score import ScoreIndex
from engine.triplets import infer_triplets
from engine.tuplet_rests import infer_tuplet_rests
from kit import notetool
from tests.data_files import data_files

AUDIVERIS = os.environ.get("AUDIVERIS", "/opt/audiveris/bin/Audiveris")


def notes_and_left_hand_chords(score: bytes, first: int, last: int) -> tuple[int, int]:
    index = ScoreIndex(load_toolkit(score).getMEI())
    notes = [e for m in index.measures if first <= m.number <= last for e in m.events if e.pitch and not e.grace]
    onsets = collections.Counter((e.measure, e.onset) for e in notes if e.staff == 2)
    return len(notes), sum(1 for count in onsets.values() if count > 1)


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
def test_reads_an_engraved_pdf_back_into_a_score(chopin):
    engraving = engrave(chopin, (9, 12))
    reading = read_pdf(engraving.pdf(), audiveris=AUDIVERIS)

    assert (reading.pages, reading.scan, reading.skipped) == (1, False, [])
    notes, chords = notes_and_left_hand_chords(chopin, 9, 12)
    read_notes, read_chords = notes_and_left_hand_chords(reading.musicxml, 0, 99)
    assert abs(read_notes - notes) <= notes * 0.05
    assert read_chords >= chords - 2
    assert engrave(reading.musicxml).page_count == 1

    picture = io.BytesIO()
    Image.open(io.BytesIO(engraving.png(1))).convert("RGB").save(picture, "PDF")
    assert is_scan(open_pdf(picture.getvalue()))


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
def test_a_tempo_word_printed_in_the_pdf_reaches_the_playback():
    reading = read_pdf((Path(__file__).parent / "data/chopin-28-4-mutopia.pdf").read_bytes(), audiveris=AUDIVERIS)

    first = marked_index(reading.musicxml).measures[0]
    assert [mark.value for mark in first.marks if mark.kind == "tempo"] == ["largo"]


def test_a_scan_with_a_background_fill_is_still_a_scan():
    data = Path(__file__).parent / "data"
    scan = open_pdf((data / "mozart-k545-1-scan.pdf").read_bytes())
    for page in scan.pages:
        page.contents_add(scan.make_stream(b"q 1 g 0 0 612 792 re f Q"), prepend=True)
    assert is_scan(scan)
    for page in scan.pages:
        scan.Root.Pages.Resources = page.obj.Resources
        del page.obj["/Resources"]
    assert is_scan(scan)
    assert not is_scan(open_pdf((data / "pdf_warnings/hensel_vr/hensel_vr.pdf").read_bytes()))


SCANS = {
    "chopin-op67-joseffy-80dpi-scan.pdf", "chopin-op67-joseffy-two-mazurkas-scan.pdf", "chopin-op67-small-page-scan.pdf",
    "mozart-k545-1-scan.pdf", "mozart-sonatas-peters-title-pages-scan.pdf", "olimpic-6377942-p7-s2-scan-crashed-divisions.pdf",
    "homr/mendelssohn-op44-3-iii-p1-left-edge-cut.pdf",
    "homr/mendelssohn-op44-3-iii-p2-tilted-close-up.pdf",
    "homr/medtner-op26-2-p4.pdf", "homr/medtner-op34-1-p3.pdf", "homr/medtner-op35-1-p1.pdf", "homr/ravel-jeux-deau-p4-left-edge-cut.pdf",
    "homr/bach-bwv269-1-bars-left-edge-cut.pdf", "homr/bach-bwv269-2-bars-left-edge-cut.pdf",
    "users/one-voice-no-time-signature-scan.pdf", "users/one-voice-no-time-signature-scan-page-2.pdf",
    "users/one-voice-no-time-signature-one-line-a-page.pdf",
    "parry-who-can-dwell-false-movement-scan.pdf", "pdf_warnings/kinkel_trennung_scan.pdf",
    "local/ravel-oiseaux-tristes-scan-verovio-crashed-beam.pdf",
    "users/exam-own-staves-page-with-scanned-excerpts.pdf", "users/piano-engraved-systems-pasted-as-pictures.pdf",
    "users/piano-vocal-six-page-scan-mostly-shaded.pdf",
    "users/claude-2026-12-09-aria-scan.pdf", "users/ballade-preview-picture-too-small.pdf",
    "users/piano-six-flats-scan.pdf",
    "users/hymn-phone-photo-tilted-measuring-crashed.pdf",
    "users/trombone-duet-soft-staff-lines-traced-wrong.pdf",
    "users/picture/fc91f4.pdf", "users/trio-four-staves-scan-mostly-shaded.pdf",
    "users/worksheet-then-song-two-kinds-of-pages.pdf",
}
TYPESET_WITH_WORDS_AS_PICTURES_TAKEN_FOR_SCANS = {
    "users/choir-typeset-lyrics-as-pictures.pdf", "users/piano-vocal-typeset-publisher-logo-and-cover.pdf",
}
TYPESET = {
    "bach-chorale-269-verovio-part-names.pdf", "beethoven-op18-4-iii-mutopia-lilypond2-8.pdf",
    "beethoven-op2-1-iii-mutopia-lilypond2-10-trio-pickup.pdf", "chopin-28-4-mutopia.pdf", "chopin-28-4-oversize-page.pdf",
    "chopin-op10-1-mutopia.pdf", "faure-c-est-l-extase-verovio-crashed-removal.pdf", "pdf_warnings/haydn_she_never_told.pdf",
    "pdf_warnings/hensel_vr/hensel_vr.pdf", "local/schubert-29-3-verovio-crashed-metronome.pdf",
    "tchaikovsky-op37-1-mutopia-crashed-flags.pdf", "tuplet_rests/ave_maria.pdf",
    "users/bond-theme-guitar-tab.pdf", "users/lead-sheet-typeset-small-logo.pdf",
    "users/padrino-classical-guitar.pdf", "users/piano-typeset-publisher-logo-staff-as-one-shape.pdf",
    "users/radetzky-snare-part.pdf", "users/quartet-typeset-one-line-percussion-bars-merged.pdf",
    "users/weird-tab-only-musescore.pdf", "users/weiss-allemande-tab-only.pdf",
}


def test_every_pdf_in_the_test_data_is_a_scan_or_typeset_as_listed():
    data = Path(__file__).parent / "data"
    found = {str(Path(folder, name).relative_to(data)): is_scan(open_pdf(Path(folder, name).read_bytes()))
             for folder, _, names in os.walk(data, followlinks=True) for name in names if name.endswith(".pdf")}
    scans = SCANS | TYPESET_WITH_WORDS_AS_PICTURES_TAKEN_FOR_SCANS
    listed = {name: name in scans for name in scans | TYPESET if all((data / kept).exists() or not name.startswith(f"{kept}/") for kept in ("users", "local"))}
    assert found == listed


def mutopia_page_with_a_picture(drawing: bytes, form_matrix=(1, 0, 0, 1, 0, 0)):
    pdf = open_pdf((Path(__file__).parent / "data/chopin-28-4-mutopia.pdf").read_bytes())
    picture = pdf.make_stream(b"\xff", Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image, Width=1, Height=1,
                              ColorSpace=pikepdf.Name.DeviceGray, BitsPerComponent=8)
    for page in pdf.pages:
        form = pdf.make_stream(b"q 100 0 0 10 0 0 cm /Picture Do Q", Type=pikepdf.Name.XObject,
                               Subtype=pikepdf.Name.Form, BBox=[0, 0, 100, 10], Matrix=list(form_matrix),
                               Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Picture=picture)))
        page.add_resource(picture, pikepdf.Name.XObject, pikepdf.Name.Picture)
        page.add_resource(form, pikepdf.Name.XObject, pikepdf.Name.Form)
        page.contents_add(pdf.make_stream(b"\nq " + drawing + b" Q"))
    return pdf


@pytest.mark.parametrize("drawing, form_matrix, scan", [
    (b"60 0 0 60 20 20 cm /Picture Do", (1, 0, 0, 1, 0, 0), False),
    (b"0 60 -60 0 80 20 cm /Picture Do", (1, 0, 0, 1, 0, 0), False),
    (b"/Form Do", (1, 0, 0, 1, 0, 0), False),
    (b"400 0 0 40 50 400 cm /Picture Do", (1, 0, 0, 1, 0, 0), True),
    (b"q 400 0 0 4 50 400 cm /Picture Do Q " * 10, (1, 0, 0, 1, 0, 0), True),
    (b"/Form Do " * 20, (1, 0, 0, 1, 0, 0), True),
    (b"/Form Do", (4, 0, 0, 4, 0, 0), True),
    (b"4 0 0 4 0 0 cm /Form Do", (1, 0, 0, 1, 0, 0), True),
    (b"/Wrong 0 0 60 20 20 cm /Picture Do", (1, 0, 0, 1, 0, 0), True),
], ids=["logo", "turned logo", "logo in a form", "one staff", "one staff in strips", "many small forms",
        "form with its own scale", "enlarged form", "unreadable size"])
def test_a_typeset_page_with_a_picture_is_a_scan_only_when_the_picture_is_as_large_as_a_staff(drawing, form_matrix, scan):
    assert is_scan(mutopia_page_with_a_picture(drawing, form_matrix)) == scan


def test_a_page_whose_size_cannot_be_read_is_no_reason_to_fail_or_to_call_it_typeset():
    pdf = mutopia_page_with_a_picture(b"60 0 0 60 20 20 cm /Picture Do")
    for page in pdf.pages:
        page.obj.MediaBox = pikepdf.Array([0, 0, 3])
        page.obj.CropBox = pikepdf.Array([0, 0, 3])
    assert is_scan(pdf)


def test_only_a_pdf_drawn_with_the_leland_font_is_read_with_leland_shapes():
    data = Path(__file__).parent / "data"
    readings = {name: uses_leland(open_pdf((data / name).read_bytes())) for name in (
        "pdf_warnings/haydn_she_never_told.pdf", "pdf_warnings/hensel_vr/hensel_vr.pdf",
        "chopin-28-4-mutopia.pdf", "mozart-k545-1-scan.pdf")}
    assert readings == {"pdf_warnings/haydn_she_never_told.pdf": True, "pdf_warnings/hensel_vr/hensel_vr.pdf": False,
                        "chopin-28-4-mutopia.pdf": False, "mozart-k545-1-scan.pdf": False}
    assert "org.audiveris.omr.ui.symbol.MusicFont.defaultMusicFamily=Leland" in audiveris_options(1, True)
    assert not any("MusicFont" in option for option in audiveris_options(1, False))


def test_names_the_bars_a_reading_likely_got_wrong():
    score = without_slurs(clean((Path(__file__).parent / "data/chopin_prelude_op28_no4_audiveris.mxl").read_bytes()))

    assert problem_spots(score) == ([11, 12, 18], False)
    assert b"<slur" not in score
    assert notice(score, False, []) == (
        "This is what I read from your PDF; check it against your copy before I analyse it. Bars 11, 12 and 18 (shaded) look "
        "misread: the beats don't add up, or notes that should line up don't. "
        "Slurs are not read, because they are often misread from PDFs."
    )


@pytest.mark.parametrize("reading", ["chopin_prelude_op28_no4_audiveris.mxl", "pdf_warnings/schubert_die_stadt_audiveris.musicxml",
                                     "pdf_warnings/lang_auf_der_reise_audiveris.musicxml"])
def test_a_shaded_reading_preview_pictures_every_page_trimmed(reading):
    data = (Path(__file__).parent / "data" / reading).read_bytes()
    score = without_slurs(clean(data) if reading.endswith(".mxl") else data)
    spots = problem_spots(score)
    assert spots[0]
    engraving = preview(score, spots=spots)
    assert len(engraving.ratios) == engraving.page_count
    for page in range(1, engraving.page_count + 1):
        assert Image.open(io.BytesIO(engraving.png(page))).width == round(1400 * engraving.ratios[page - 1])
    assert Image.open(io.BytesIO(engraving.preview.png())).width == round(1400 * engraving.ratios[0])


def test_names_bars_with_durations_that_disagree_with_written_notes():
    score = (Path(__file__).parent / 'data/pdf_warnings/schubert_die_stadt_audiveris.musicxml').read_bytes()
    uneven, meter = problem_spots(score)
    assert {5, 7, 8, 10, 11} <= set(uneven)
    assert meter
    assert 'The shaded bars (1, 2, 3, 4 and 27 more) look misread' in notice(score, False, [])


def test_names_a_bar_whose_notes_line_up_at_different_times():
    score = (Path(__file__).parent / 'data/pdf_warnings/lang_auf_der_reise_audiveris.musicxml').read_bytes()
    assert 32 in problem_spots(score)[0]


def test_accepts_the_correct_schubert_with_dots_and_triplets():
    score = clean((Path(__file__).parent / 'data/pdf_warnings/schubert_die_stadt.mxl').read_bytes())
    assert problem_spots(score) == ([], False)


@pytest.mark.parametrize('filename', ['haydn_she_never_told_audiveris.musicxml',
                                     'lang_auf_der_reise_audiveris.musicxml'])
def test_names_bars_whose_backup_runs_before_the_start(filename):
    score = (Path(__file__).parent / 'data/pdf_warnings' / filename).read_bytes()
    assert 1 in problem_spots(score)[0]
    assert "(1, " in notice(score, False, [])


def test_haydn_readings_tied_on_problem_bars_keep_the_first_setting():
    folder = Path(__file__).parent / 'data/pdf_warnings'
    variants = [(folder / f'haydn_she_never_told_variant{i}.mxl').read_bytes() for i in (0, 2)]

    def raw(data, audiveris, setting, leland, deadline, stop):
        return RawReading(variants[setting], [], {"outcome": "done"})

    reading = read_pdf((folder / 'haydn_she_never_told.pdf').read_bytes(), raw=raw)
    assert reading.musicxml == infer_triplets(clean(variants[0]))


def test_a_reading_that_dropped_notes_is_not_chosen_for_having_fewer_problem_bars():
    folder = Path(__file__).parent / 'data/pdf_warnings/hensel_vr'
    variants = [gzip.open(folder / f'setting{i}.mxl.gz').read() for i in (0, 2)]

    def pitched(score):
        return sum(1 for note in ET.fromstring(score).iter('note') if note.find('pitch') is not None)

    def raw(data, audiveris, setting, leland, deadline, stop):
        return RawReading(variants[setting], [], {"outcome": "done"})

    counts = [pitched(clean(variant)) for variant in variants]
    reading = read_pdf((folder / 'hensel_vr.pdf').read_bytes(), raw=raw)
    assert pitched(reading.musicxml) >= 0.95 * max(counts)


def test_a_scan_whose_doubled_notes_emptied_a_beam_is_read_and_drawn():
    name = "data/local/ravel-oiseaux-tristes-scan-verovio-crashed-beam"
    setting0 = (Path(__file__).parent / f"{name}-setting0.mxl").read_bytes()

    def raw(data, audiveris, setting, leland, deadline, stop):
        return RawReading(setting0 if setting == 0 else None, [], {"outcome": "done" if setting == 0 else "stopped"})

    reading = read_pdf((Path(__file__).parent / f"{name}.pdf").read_bytes(), raw=raw)
    score = without_slurs(reading.musicxml)
    assert noteless_beams(load_toolkit(score).getMEI()) == []
    assert preview(score).page_count >= 1


def test_a_reading_whose_top_staff_is_silent_keeps_its_bar_numbers():
    root = ET.parse(Path(__file__).parent / "data/mozart-quartet-k155-reading.musicxml").getroot()
    for note in root.find("part").iter("note"):
        for pitch in note.findall("pitch"):
            pitch.tag = "rest"
            pitch.clear()
        for mark in note.findall("chord") + note.findall("beam") + note.findall("notations") + note.findall("tie"):
            note.remove(mark)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as packed:
        packed.writestr("score.xml", ET.tostring(root))
    score = clean(archive.getvalue())
    assert len(ET.fromstring(score).findall("part")) == len(root.findall("part")) - 1
    for svg in engrave(score).svgs:
        assert svg.count('class="mNum') >= svg.count('class="system"') - 1 > 0


@pytest.mark.parametrize("name, bars, problems", [("verovio-crashes/written-by-us-chord-note-first.musicxml", 3, []),
                                                  ("local/grieg-op38-7-scan-reading-verovio-crashed-chord.musicxml", 53, [15, 52])])
def test_a_reading_with_a_chord_note_that_starts_its_voice_is_drawn(name, bars, problems):
    score = (Path(__file__).parent / "data" / name).read_bytes()
    assert len(ScoreIndex(load_toolkit(score).getMEI()).measures) == bars
    assert problem_spots(score)[0] == problems


def test_fractional_durations_do_not_backup_before_the_bar():
    score = (Path(__file__).parent / 'data/pdf_warnings/fractional_durations.musicxml').read_bytes()
    assert problem_spots(score) == ([], False)


def test_kinkel_reading_missing_notes_is_not_chosen():
    folder = Path(__file__).parent / 'data/pdf_warnings'
    variants = [(folder / f'kinkel_trennung_variant{i}.mxl').read_bytes() for i in (0, 2)]

    def raw(data, audiveris, setting, leland, deadline, stop):
        return RawReading(variants[setting], [], {"outcome": "done"})

    reading = read_pdf((folder / 'kinkel_trennung_scan.pdf').read_bytes(), raw=raw)
    assert reading.musicxml == infer_triplets(infer_tuplet_rests(clean(variants[1])))


def test_preview_shades_the_named_bars_and_does_not_ring_the_double_sharp():
    score = without_slurs(clean((Path(__file__).parent / "data/chopin_prelude_op28_no4_audiveris.mxl").read_bytes()))
    svg = preview(score).svgs[0]
    assert svg.count('fill="#FFE066" fill-opacity="0.35"') == 3
    assert "#B07800" not in svg
    assert {str(n) for n in range(2, 25)} <= set(re.findall(r'<(?:text|tspan)[^>]*>(\d+)</', svg))


def test_preview_bar_numbers_stay_clear_of_the_music():
    score = without_slurs(clean((Path(__file__).parent / "data/chopin_prelude_op28_no4_audiveris.mxl").read_bytes()))
    toolkit = load_toolkit(score, PREVIEW_OPTIONS)
    index = ScoreIndex(toolkit.getMEI())
    layout = PageLayout(toolkit.renderToSVG(1), index)
    before = [list(system.content) for system in layout.systems]
    number_bars(layout, index)
    placed = 0
    for system, old in zip(layout.systems, before):
        for box in system.content[len(old):]:
            placed += 1
            core = Box(box.x + 21, box.y + 21, box.width - 42, box.height - 42)
            assert not any(o.x < core.right and o.right > core.x and o.y < core.bottom and o.bottom > core.y for o in old), core
    assert placed >= 15


def test_preview_bar_numbers_rise_above_the_barline_instead_of_moving_beside_noteheads():
    score = gzip.decompress((Path(__file__).parent / "data/pdf_warnings/mozart_k545_scan_reading.musicxml.gz").read_bytes())
    toolkit = load_toolkit(score, PREVIEW_OPTIONS)
    index = ScoreIndex(toolkit.getMEI())
    layout = PageLayout(toolkit.renderToSVG(1), index)
    before = [len(system.content) for system in layout.systems]
    number_bars(layout, index)
    starts = [m.x0 for m in layout.measures.values()]
    added = [box for system, n in zip(layout.systems, before) for box in system.content[n:]]
    assert len(added) >= 8
    assert all(min(abs(box.x + 21 - x) for x in starts) <= 100 for box in added)


def test_preview_draws_the_tint_between_the_staff_lines():
    score = without_slurs(clean((Path(__file__).parent / "data/chopin_prelude_op28_no4_audiveris.mxl").read_bytes()))
    svg = preview(score).svgs[0]
    lines = {float(y) for y in re.findall(r'<path d="M[-\d.]+ ([-\d.]+) L', svg)}
    shaded = re.findall(r'<rect x="[-\d.]+" y="([-\d.]+)" width="[-\d.]+" height="([-\d.]+)" rx="0" fill="#FFE066"', svg)
    assert shaded
    for y, height in shaded:
        assert float(y) in lines and round(float(y) + float(height)) in {round(line) for line in lines}


def test_a_reading_with_no_problems_is_drawn_without_marks_but_with_every_bar_numbered():
    score = clean((Path(__file__).parent / "data/pdf_warnings/schubert_die_stadt.mxl").read_bytes())
    svg = preview(score).svgs[0]
    assert tint.FLAG_BAR not in svg and "bounding-box" not in svg
    assert {str(n) for n in range(2, 9)} <= set(re.findall(r'<(?:text|tspan)[^>]*>(\d+)</', svg))


def zipped(xml: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("score.xml", xml)
    return out.getvalue()


def test_a_reading_without_a_time_signature_is_checked_against_its_most_common_bar_length():
    score = gzip.decompress((Path(__file__).parent / "data/pdf_warnings/mozart_k545_scan_reading.musicxml.gz").read_bytes())
    uneven, guessed = problem_spots(score)
    assert guessed
    assert uneven
    assert _problem_spots(score, timing=False)[0]
    assert ("No time signature was read, so bars were checked against the most common bar length. "
            "The shaded bars") in notice(score, True, [])


QUARTER, HALF, WHOLE = 1, 2, 4
NOTE_NAMES = {QUARTER: "quarter", HALF: "half", WHOLE: "whole"}
CLEFS = ('<staves>2</staves><clef number="1"><sign>G</sign><line>2</line></clef>'
         '<clef number="2"><sign>F</sign><line>4</line></clef>')


def piano(bars: list[tuple[list, list]], *, metre_at: int | None = 1, new_lines: tuple[int, ...] = ()) -> bytes:
    def line(events, staff):
        return "".join(
            f"<note>{event}<duration>{length}</duration><voice>{voice}</voice><type>{NOTE_NAMES[length]}</type><staff>{staff}</staff></note>"
            for event, length, voice in events)

    def bar(number, staves):
        metre = "<time><beats>4</beats><beat-type>4</beat-type></time>" if number == metre_at else ""
        divisions, clefs = ("<divisions>1</divisions>", CLEFS) if number == 1 else ("", "")
        new_line = '<print new-system="yes"/>' if number in new_lines else ""
        upper, lower = staves
        back = sum(length for _, length, _ in upper)
        backup = f"<backup><duration>{back}</duration></backup>" if back and lower else ""
        return (f'<measure number="{number}">{new_line}<attributes>{divisions}{metre}{clefs}</attributes>'
                f"{line(upper, 1)}{backup}{line(lower, 2)}</measure>")

    return ('<score-partwise><part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list><part id="P1">'
            + "".join(bar(number, staves) for number, staves in enumerate(bars, start=1)) + "</part></score-partwise>").encode()


def sounding(*lengths, voice=1, step="C"):
    return [(f"<pitch><step>{step}</step><octave>4</octave></pitch>", length, voice) for length in lengths]


BOTH_HANDS = (sounding(HALF, HALF), sounding(WHOLE, voice=5))


@pytest.mark.parametrize("misread", [
    (sounding(HALF), sounding(WHOLE, voice=5)),
    (sounding(HALF, HALF), []),
    ([], sounding(QUARTER, QUARTER, HALF, voice=5)),
    ([], [('<rest measure="yes"/>', WHOLE, 5)]),
], ids=["short", "lower-empty", "upper-empty", "empty-over-a-rest"])
def test_a_bar_where_one_staff_is_not_filled_is_shaded(misread):
    assert problem_spots(piano([BOTH_HANDS, misread, BOTH_HANDS])) == ([2], False)


def test_a_staff_the_print_leaves_empty_throughout_is_not_shaded():
    upper_only = (sounding(HALF, HALF), [])
    assert problem_spots(piano([upper_only] * 4)) == ([], False)


def test_parts_with_different_time_signatures_at_the_same_time_are_not_shaded():
    def part(name, beats, beat_type, length, dot):
        note = (f"<note><pitch><step>C</step><octave>5</octave></pitch><duration>{length}</duration>"
                f"<voice>1</voice><type>quarter</type>{dot}</note>")
        metre = f"<attributes><divisions>2</divisions><time><beats>{beats}</beats><beat-type>{beat_type}</beat-type></time></attributes>"
        return f'<part id="{name}">' + "".join(
            f'<measure number="{number}">{metre if number == 1 else ""}{note * 3}</measure>' for number in range(1, 5)) + "</part>"

    score = ('<score-partwise><part-list><score-part id="P1"><part-name>Voice</part-name></score-part>'
             '<score-part id="P2"><part-name>Piano</part-name></score-part></part-list>'
             + part("P1", 3, 4, 2, "") + part("P2", 9, 8, 3, "<dot/>") + "</score-partwise>").encode()
    assert problem_spots(score) == ([], False)


def test_a_staff_lost_for_a_whole_line_is_shaded():
    upper_only = (sounding(HALF, HALF), [])
    assert problem_spots(piano([BOTH_HANDS, BOTH_HANDS, upper_only, upper_only], new_lines=(3,))) == ([3, 4], False)


def test_a_bar_with_both_hands_written_on_one_staff_is_not_shaded():
    score = piano([BOTH_HANDS, (sounding(HALF, HALF), sounding(HALF, HALF, voice=5)), BOTH_HANDS])
    two_voices = score.replace(b"<voice>5</voice><type>half</type><staff>2</staff>", b"<voice>5</voice><type>half</type><staff>1</staff>")
    assert two_voices != score
    assert problem_spots(two_voices) == ([], False)


def test_an_empty_staff_beside_two_voices_of_which_one_is_too_short_is_shaded():
    score = piano([BOTH_HANDS, ([], [*sounding(QUARTER, voice=6), *sounding(WHOLE, voice=5)]), BOTH_HANDS])
    short_voice = b"<voice>6</voice><type>quarter</type><staff>2</staff></note>"
    overlaid = score.replace(short_voice, short_voice + b"<backup><duration>1</duration></backup>")
    assert overlaid != score
    assert problem_spots(overlaid) == ([2], False)


def test_a_short_first_bar_with_both_staves_equally_short_is_not_shaded():
    pickup = (sounding(QUARTER), sounding(QUARTER, voice=5))
    score = piano([pickup, BOTH_HANDS, BOTH_HANDS]).replace(b'<measure number="1">', b'<measure number="0" implicit="yes">')
    assert problem_spots(score) == ([], False)


def test_bars_before_the_first_time_signature_that_was_read_are_checked():
    too_long = (sounding(HALF, HALF, HALF), sounding(WHOLE, HALF, voice=5))
    assert problem_spots(piano([BOTH_HANDS, too_long, BOTH_HANDS, BOTH_HANDS, BOTH_HANDS], metre_at=5)) == ([2], False)


def test_bars_before_the_first_time_signature_with_no_usual_length_are_not_shaded_for_their_length():
    free = [(sounding(*[QUARTER] * beats), sounding(*[QUARTER] * beats, voice=5)) for beats in (3, 5, 4, 3, 6, 2, 7)]
    assert problem_spots(piano([*free, BOTH_HANDS], metre_at=8)) == ([], False)


def test_clean_gives_a_part_the_first_bar_the_reader_left_out_as_a_silent_bar():
    score = clean(zipped((Path(__file__).parent / "data/pdf_warnings/schubert_die_stadt_audiveris.musicxml").read_bytes()))
    voice, piano = ET.fromstring(score).findall("part")
    assert [bar.get("number") for bar in voice.iter("measure")] == [bar.get("number") for bar in piano.iter("measure")]
    assert voice.find("measure").find("note/rest").get("measure") == "yes"
    assert voice.find("measure").find("note/pitch") is None
    first = voice.find("measure")
    assert Fraction(int(first.findtext("note/duration")), int(first.findtext("attributes/divisions"))) == 3
    measures = ScoreIndex(load_toolkit(score).getMEI()).measures
    assert {event.staff for measure in measures for event in measure.events} == {1, 2, 3}
    assert [(event.onset, event.pitch) for event in measures[5].events if event.staff == 1 and event.pitch] == [(Fraction(11, 4), "G4")]
    assert [event.onset for event in measures[6].events if event.staff == 1] == [0, Fraction(7, 4), 2, Fraction(11, 4)]


def test_clean_leaves_parts_whose_bar_numbers_are_shifted_as_the_reader_wrote_them():
    reading = gzip.decompress((Path(__file__).parent / "data/pdf_warnings/faisst_lied_der_nacht_audiveris.musicxml.gz").read_bytes())
    def bars(xml):
        return [[bar.get("number") for bar in part.iter("measure")] for part in ET.fromstring(xml).iter("part")]
    assert bars(clean(zipped(reading))) == bars(reading)
    assert len({tuple(numbers) for numbers in bars(reading)}) == 2


def test_clean_drops_a_key_that_only_restates_the_current_one():
    reading = (Path(__file__).parent / "data/chopin_prelude_op28_no4_reading.musicxml").read_bytes()
    assert reading.count(b"<key") == 2
    assert clean(zipped(reading)).count(b"<key") == 1


def test_clean_drops_a_clef_or_time_signature_a_new_page_only_states_again():
    def bar(number, *signs):
        clefs = "".join(f'<clef{f" number={chr(34)}{staff}{chr(34)}" if staff else ""}><sign>{sign}</sign><line>{line}</line></clef>'
                        for staff, sign, line in signs if sign != "time")
        carried = f' id="{CARRIED_TIME}-2-P1-1"' if number > 1 else ""
        time = f"<time{carried}><beats>4</beats><beat-type>4</beat-type></time>" if any(sign == "time" for _, sign, _ in signs) else ""
        rests = "".join(f"<note><rest/><duration>4</duration><voice>{staff}</voice><staff>{staff}</staff></note>{'<backup><duration>4</duration></backup>' if staff == 1 else ''}"
                        for staff in (1, 2))
        return f'<measure number="{number}"><attributes><divisions>1</divisions>{time}{clefs}</attributes>{rests}</measure>'
    bars = [bar(1, (None, "time", 0), ("1", "G", 2), ("2", "F", 4)), bar(2, ("2", "G", 2)),
            bar(3, (None, "time", 0), ("1", "G", 2), ("2", "G", 2)), bar(4, (None, "F", 4)), bar(5, ("2", "F", 4))]
    score = ('<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>'
             f'<part id="P1">{"".join(bars).replace("<attributes><divisions>1</divisions>", "<attributes><divisions>1</divisions><staves>2</staves>", 1)}</part></score-partwise>')
    part = ET.fromstring(clean(zipped(score.encode()))).find("part")
    assert [len(measure.findall("attributes/clef")) for measure in part.iter("measure")] == [2, 1, 0, 1, 1]
    assert [len(measure.findall("attributes/time")) for measure in part.iter("measure")] == [1, 0, 0, 0, 0]


def test_clean_drops_a_clef_stated_again_and_a_time_signature_only_when_the_reader_carried_it_over():
    def bar(number: int, time: str, clefs: str = "") -> str:
        rests = "".join(f"<note><rest/><duration>4</duration><voice>{staff}</voice><staff>{staff}</staff></note>" for staff in (1, 2))
        return (f'<measure number="{number}"><attributes><divisions>1</divisions>{time}{clefs}</attributes>'
                f'{rests.replace("</note><note>", "</note><backup><duration>4</duration></backup><note>")}</measure>')

    def time(carried: bool, inside: str = "", symbol: str = "") -> str:
        return f'<time{f" id={chr(34)}{CARRIED_TIME}-2-P1-1{chr(34)}" if carried else ""}{symbol}><beats>2</beats><beat-type>2</beat-type>{inside}</time>'

    def counted_as(beats: int) -> str:
        return f"<interchangeable><time-relation>equals</time-relation><beats>{beats}</beats><beat-type>4</beat-type></interchangeable>"
    treble, bass = '<clef number="1"><sign>G</sign><line>2</line></clef>', '<clef number="2"><sign>F</sign><line>4</line></clef>'
    bars = [bar(1, time(False, symbol=' symbol="cut"'), treble + bass), bar(2, time(True), "<clef><sign>G</sign><line>2</line></clef>"),
            bar(3, time(True), bass), bar(4, time(False), bass), bar(5, time(True, counted_as(2))), bar(6, time(True, counted_as(3))),
            bar(7, time(True, counted_as(3)))]
    score = ('<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>'
             f'<part id="P1">{"".join(bars).replace("</divisions>", "</divisions><staves>2</staves>", 1)}</part></score-partwise>')
    part = ET.fromstring(clean(zipped(score.encode()))).find("part")
    assert [len(measure.findall("attributes/time")) for measure in part.iter("measure")] == [1, 1, 0, 1, 1, 1, 0]
    assert [len(measure.findall("attributes/clef")) for measure in part.iter("measure")] == [2, 0, 0, 0, 0, 0, 0]


def test_clean_keeps_a_key_whose_octave_moves_to_another_accidental():
    def bar(number: int, octave_on: int) -> str:
        key = ("<key><key-step>F</key-step><key-alter>1</key-alter><key-step>C</key-step><key-alter>1</key-alter>"
               f'<key-octave number="{octave_on}">4</key-octave></key>')
        return f'<measure number="{number}"><attributes><divisions>1</divisions>{key}</attributes><note><rest/><duration>4</duration></note></measure>'
    score = ('<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>'
             f'<part id="P1">{bar(1, 1)}{bar(2, 2)}{bar(3, 2)}</part></score-partwise>')
    part = ET.fromstring(clean(zipped(score.encode()))).find("part")
    assert [len(measure.findall("attributes/key")) for measure in part.iter("measure")] == [1, 1, 0]


def test_clean_keeps_the_home_key_returning_after_a_single_staff_key():
    raw = (Path(__file__).parent / "data/pdf_warnings/schubert_die_stadt_ly_raw.mxl").read_bytes()
    part = ET.fromstring(clean(raw)).findall("part")[1]
    returns = [m.get("number") for m in part.iter("measure") for k in m.findall("attributes/key")
               if k.get("number") is None and k.findtext("fifths") == "-3"]
    assert returns[:6] == ["0", "4", "17", "19", "21", "23"]


def test_clean_drops_endings_when_the_reading_has_no_repeat():
    reading = (Path(__file__).parent / "data/chopin_prelude_op28_no4_reading.musicxml").read_bytes()
    assert b"<ending" in reading and b"<repeat" not in reading
    assert b"<ending" not in clean(zipped(reading))


def test_clean_keeps_real_endings_where_there_are_repeats():
    reading = gzip.decompress((Path(__file__).parent / "data/pdf_warnings/joplin_maple_leaf_rag_reading.musicxml.gz").read_bytes())
    assert reading.count(b"<ending") == 14
    assert clean(zipped(reading)).count(b"<ending") == 14


def test_preview_bar_numbers_stay_clear_of_the_system_above():
    score = gzip.decompress((Path(__file__).parent / "data/pdf_warnings/joplin_maple_leaf_rag_reading.musicxml.gz").read_bytes())
    toolkit = load_toolkit(without_slurs(score), PREVIEW_OPTIONS)
    index = ScoreIndex(toolkit.getMEI())
    checked = 0
    for page in range(1, toolkit.getPageCount() + 1):
        layout = PageLayout(toolkit.renderToSVG(page), index)
        above = [list(system.content) for system in layout.systems]
        before = [len(system.content) for system in layout.systems]
        number_bars(layout, index)
        for system, n in zip(layout.systems[1:], before[1:]):
            for box in system.content[n:]:
                checked += 1
                core = Box(box.x + 21, box.y + 21, box.width - 42, box.height - 42)
                hit = [o for o in above[system.index - 1] if o.x < core.right and o.right > core.x and o.y < core.bottom and o.bottom > core.y]
                assert not hit, (page, core, hit)
    assert checked > 30


def _number_texts(svg: str) -> list[tuple[str, float, float]]:
    return [(n, float(x), float(y)) for x, y, n in re.findall(r'<text x="([-\d.]+)" y="([-\d.]+)"[^>]*font-size="500px"[^>]*font-style="italic"[^>]*>(\d+)</text>', svg)]


@pytest.mark.parametrize("reading", ["joplin_maple_leaf_rag_reading", "mozart_k545_scan_reading"])
def test_preview_bar_numbers_keep_clear_of_the_top_edge_of_every_page(reading):
    score = without_slurs(gzip.decompress((Path(__file__).parent / f"data/pdf_warnings/{reading}.musicxml.gz").read_bytes()))
    engraving = preview(score)
    assert engraving.page_count > 1
    for page, svg in enumerate(engraving.svgs, 1):
        margin = float(re.search(r'class="page-margin" transform="translate\([-\d.]+, ([-\d.]+)\)"', svg).group(1))
        numbers = _number_texts(svg)
        assert numbers
        highest = min(numbers, key=lambda n: n[2])
        top = margin + highest[2] - 500 * 0.75
        assert top >= 0.025 * 21000, f"page {page}: bar {highest[0]} is {top:.0f} units from the top edge"


def test_preview_bar_numbers_at_an_ending_all_sit_above_its_bracket():
    score = without_slurs(gzip.decompress((Path(__file__).parent / "data/pdf_warnings/joplin_maple_leaf_rag_reading.musicxml.gz").read_bytes()))
    checked = 0
    for svg in preview(score).svgs:
        brackets = []
        for group in re.findall(r'<g class="voltaBracket">(.*?)</g>', svg, re.S):
            points = [(float(x), float(y)) for x, y in re.findall(r'M([-\d.]+) ([-\d.]+) L', group)]
            ends = [float(x) for x in re.findall(r'L([-\d.]+) [-\d.]+', group)]
            brackets.append((min(x for x, _ in points), max(ends), min(y for _, y in points)))
        for number, x, baseline in _number_texts(svg):
            for left, right, line in brackets:
                if left - 100 <= x <= right and abs(baseline - line) < 1200:
                    checked += 1
                    assert baseline < line - 40, f"bar {number} sits under its ending's bracket"
    assert checked >= 4


def test_a_reading_is_returned_when_the_other_setting_runs_out_of_time():
    folder = Path(__file__).parent / 'data/pdf_warnings'
    variant = (folder / 'kinkel_trennung_variant2.mxl').read_bytes()

    def raw(data, audiveris, setting, leland, deadline, stop):
        if setting == 0:
            return RawReading(None, [], {"outcome": "timeout"})
        return RawReading(variant, [], {"outcome": "done"})

    reading = read_pdf((folder / 'kinkel_trennung_scan.pdf').read_bytes(), raw=raw)
    assert reading.musicxml == infer_triplets(infer_tuplet_rests(clean(variant)))
    assert [p["outcome"] for p in reading.passes] == ["timeout", "done"]


def test_no_reading_reports_why_each_setting_failed():
    folder = Path(__file__).parent / 'data/pdf_warnings'

    def raw(data, audiveris, setting, leland, deadline, stop):
        return RawReading(None, [], {"outcome": "no music", "problems": ["StepException", "no staff lines found"]})

    with pytest.raises(ReadError) as caught:
        read_pdf((folder / 'kinkel_trennung_scan.pdf').read_bytes(), raw=raw)
    assert str(caught.value) == "No music could be read from this PDF"
    assert [p["problems"] for p in caught.value.passes] == [["StepException", "no staff lines found"]] * len(SETTINGS)


@pytest.mark.parametrize("exit_code, lasting", [(0, True), (137, False)])
def test_finding_no_music_is_lasting_only_when_every_pass_exited_cleanly(exit_code, lasting):
    scan = (Path(__file__).parent / 'data/pdf_warnings/kinkel_trennung_scan.pdf').read_bytes()

    def raw(data, audiveris, setting, leland, deadline, stop):
        return RawReading(None, [], {"outcome": "no music", "exit_code": exit_code if setting == 0 else 0})

    with pytest.raises(ReadError) as caught:
        read_pdf(scan, raw=raw)
    assert caught.value.lasting is lasting


def test_the_reasons_logged_for_a_failed_page_carry_no_text_from_it():
    output = ("WARN  [score]  Book 2044 | Error processing stub org.audiveris.omr.step.StepException: "
              "Sonata in C by A Composer\nSheet score#1 flagged as invalid.\n")
    facts = audiveris_facts(AudiverisRun("done", 1, output, {}))
    assert facts["problems"] == ["StepException", "page flagged as invalid"]


def test_the_second_setting_is_stopped_when_the_first_fails():
    stopped = threading.Event()

    def raw(data, audiveris, setting, leland, deadline, stop):
        if setting == 0:
            raise OSError("reader missing")
        stopped.set() if stop.wait(5) else None
        return RawReading(None, [], {"outcome": "cancelled"})

    with pytest.raises(OSError):
        read_pdf((Path(__file__).parent / 'data/pdf_warnings/kinkel_trennung_scan.pdf').read_bytes(), raw=raw)
    assert stopped.is_set()


def test_a_reader_that_does_not_finish_is_stopped_at_the_deadline(tmp_path):
    reader = tmp_path / "Audiveris"
    reader.write_text("#!/bin/sh\necho 'INFO  [score#1]            StepMonitoring 98   | LOAD'\nexec sleep 60\n")
    reader.chmod(0o755)
    started = time.monotonic()
    got = audiveris_read(b"%PDF-1.4", str(reader), 0, False, time.monotonic() + 2, threading.Event())
    assert time.monotonic() - started < 10
    assert got.mxl is None and got.facts["outcome"] == "timeout"
    assert got.facts["step_seconds"]["LOAD"] >= 1


def _pdf_of(pages: int) -> bytes:
    source = pikepdf.open(Path(__file__).parent / "data/chopin-28-4-mutopia.pdf")
    out = pikepdf.new()
    for _ in range(pages):
        out.pages.append(source.pages[0])
    buffer = io.BytesIO()
    out.save(buffer)
    return buffer.getvalue()


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
def test_flats_of_an_old_lilypond_font_are_not_taken_for_grace_size_signs():
    data = (Path(__file__).parent / "data/beethoven-op18-4-iii-mutopia-lilypond2-8.pdf").read_bytes()
    reading = read_pdf(data, AUDIVERIS)
    root = ET.fromstring(reading.musicxml)
    assert sum(accidental.text == "flat" for accidental in root.iter("accidental")) >= 40


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
@pytest.mark.parametrize("name", ["tchaikovsky-op37-1-mutopia-crashed-flags.pdf",
                                  "local/schubert-29-3-verovio-crashed-metronome.pdf",
                                  "faure-c-est-l-extase-verovio-crashed-removal.pdf",
                                  "olimpic-6377942-p7-s2-scan-crashed-divisions.pdf",
                                  "local/ravel-oiseaux-tristes-scan-verovio-crashed-beam.pdf"])
def test_pdfs_that_crashed_the_reader_are_read_whole(name):
    reading = read_pdf((Path(__file__).parent / "data" / name).read_bytes(), AUDIVERIS)
    assert reading.skipped == []


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
def test_a_narrow_last_flat_stays_in_the_key_signature():
    data = (Path(__file__).parent / "data/beethoven-op18-4-iii-mutopia-lilypond2-8.pdf").read_bytes()
    root = ET.fromstring(read_pdf(data, AUDIVERIS).musicxml)
    assert root.find(".//key/fifths").text == "-3"


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
def test_a_bar_split_by_a_repeat_sign_keeps_one_number_as_printed():
    data = (Path(__file__).parent / "data/beethoven-op2-1-iii-mutopia-lilypond2-10-trio-pickup.pdf").read_bytes()
    index = ScoreIndex(load_toolkit(read_pdf(data, AUDIVERIS).musicxml).getMEI())
    split = [measure.number for measure in index.measures if len(measure.segments) == 2]
    assert split == [14, 40, 50]
    assert index.measures[-1].number == 73


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
def test_parts_named_differently_on_later_systems_stay_one_part():
    data = (Path(__file__).parent / "data/bach-chorale-269-verovio-part-names.pdf").read_bytes()
    root = ET.fromstring(read_pdf(data, AUDIVERIS).musicxml)
    assert len(list(root.iter("part"))) == 4


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
def test_octave_lines_read_as_words_or_stopped_by_their_letters_are_kept():
    data = (Path(__file__).parent / "data/chopin-op10-1-mutopia.pdf").read_bytes()
    root = ET.fromstring(read_pdf(data, AUDIVERIS).musicxml)
    assert sum(shift.get("type") in ("up", "down") for shift in root.iter("octave-shift")) >= 30


@pytest.mark.parametrize("text", ["5 1", "3 2 1", "1", "1 2 351", "81161 ““““5“ ““““ 5"])
def test_fingerings_read_as_text_are_recognised(text):
    assert text_meaning(text) == "fingering"


@pytest.mark.parametrize("text", ["cresc.", "a tempo", "risoluto", "L.H.", "D.C.", "Mit Kraft und Feuer", "dimin."])
def test_musical_words_are_kept(text):
    assert text_meaning(text) == "words"


@pytest.mark.parametrize("text", ["( = 138)", ". = 72", "ca. 48)", "ca 72)"])
def test_tempo_numbers_are_kept(text):
    assert text_meaning(text) == "tempo"


@pytest.mark.parametrize("text", ["= =", "—", "|_ —|", ".C.I{", 'Sum-"5““““\''])
def test_stray_marks_are_recognised(text):
    assert text_meaning(text) == "stray"


@pytest.mark.parametrize("text", ["sf", "Sf", "P", "mf", "ff", "sfz."])
def test_dynamics_read_as_text_are_recognised(text):
    assert text_meaning(text) == "dynamic"


@pytest.mark.parametrize("name, bars", [("chopin-op67-joseffy-two-mazurkas-scan.pdf", 50), ("parry-who-can-dwell-false-movement-scan.pdf", 14)])
@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
def test_every_section_of_a_pdf_is_kept(name, bars):
    root = ET.fromstring(read_pdf((Path(__file__).parent / "data" / name).read_bytes(), AUDIVERIS).musicxml)
    assert max(len(part.findall("measure")) for part in root.iter("part")) >= bars


def test_movements_split_by_an_unreadable_page_are_joined_with_every_bar():
    folder = Path(__file__).parent / "data/movements"
    joined = clean(join_movements([(folder / f"choral-songs-02-invalid-page-{i}.mxl").read_bytes() for i in (1, 2, 3)]))
    root = ET.fromstring(joined)
    lengths = {len(part.findall("measure")) for part in root.iter("part")}
    numbers = [measure.get("number") for measure in root.find("part").iter("measure")]
    assert lengths == {172}
    assert len(set(numbers)) == 172
    assert len(ScoreIndex(load_toolkit(joined).getMEI()).measures) == 172
    pianos = [part for part in root.iter("part") if part.findtext("measure/attributes/staves") == "2"]
    assert len(pianos) == 1
    bars = pianos[0].findall("measure")
    for section in (bars[:109], bars[109:123], bars[123:]):
        assert any(bar.find("note/pitch") is not None for bar in section)


def test_every_page_the_reader_leaves_out_is_named_and_the_pages_around_it_stay_apart(tmp_path):
    folder = Path(__file__).parent / "data/movements"
    reader = tmp_path / "reader"
    reader.write_text("#!/bin/sh\nwhile [ \"$1\" != -output ]; do shift; done\n"
                      + "".join(f"cp '{folder}/choral-songs-02-invalid-page-{i}.mxl' \"$2/score.mvt{i}.mxl\"\n" for i in (1, 2, 3))
                      + "echo 'WARN  [score#7]  GridBuilder 161  | Error in GridBuilder: java.util.ConcurrentModificationException'\n"
                      "echo 'INFO  [score#9]  SheetStub 1194 | Sheet score#9 flagged as invalid.'\n")
    reader.chmod(0o755)
    got = audiveris_read(_pdf_of(12), str(reader), 0, False, time.monotonic() + 30, threading.Event())
    assert got.skipped == [7, 9]
    assert len(read_staves(clean(got.mxl))) == 10


def test_the_reader_is_not_given_the_callers_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("SOME_API_TOKEN", "do-not-pass")
    seen = tmp_path / "environment"
    reader = tmp_path / "reader"
    reader.write_text(f"#!/bin/sh\nenv > {seen}\n")
    reader.chmod(0o755)
    audiveris_read(b"%PDF", str(reader), 0, False, time.monotonic() + 30, threading.Event())
    assert "PATH=" in seen.read_text()
    assert "SOME_API_TOKEN" not in seen.read_text()


@pytest.mark.parametrize("path", data_files("*.pdf"), ids=lambda path: path.name)
def test_only_a_page_the_reader_would_refuse_changes_size(path):
    data = path.read_bytes()
    before = [page_width_height(page) for page in pikepdf.open(io.BytesIO(data)).pages]
    after = [page_width_height(page) for page in pikepdf.open(io.BytesIO(without_oversize_pages(data))).pages]
    for old, new in zip(before, after):
        assert drawn_pixels(*new) <= MOST_DRAWN_PIXELS
        assert new == old or drawn_pixels(*old) > MOST_DRAWN_PIXELS


TALL_PAGE = """import resource, sys
resource.setrlimit(resource.RLIMIT_AS, (2_500_000_000, 2_500_000_000))
import pypdfium2
from engine import picture_check, read_pdf
data = open(sys.argv[1], "rb").read()
print(read_pdf.has_staves(pypdfium2.PdfDocument(data)[0]))
try:
    picture_check.page_image(data, 1, sys.argv[1] + ".png")
except picture_check.NotMeasurable as error:
    print(error)
"""


def test_a_page_as_narrow_and_tall_as_a_thread_takes_little_memory(tmp_path):
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(10, 14400))
    pdf.save(tmp_path / "thread.pdf")
    drawn = subprocess.run([sys.executable, "-c", TALL_PAGE, str(tmp_path / "thread.pdf")], cwd=Path(__file__).parent.parent,
                           capture_output=True, text=True, timeout=60)
    assert drawn.stdout == "False\nthe page is too tall to draw\n", drawn.stderr


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
@pytest.mark.parametrize("name, bars", [("chopin-28-4-oversize-page.pdf", 25), ("chopin-op67-small-page-scan.pdf", 1)])
def test_a_page_of_an_unusual_size_is_read(name, bars):
    reading = read_pdf((Path(__file__).parent / "data" / name).read_bytes(), audiveris=AUDIVERIS)
    assert len(ScoreIndex(load_toolkit(reading.musicxml).getMEI()).measures) >= bars


def test_the_reader_names_why_it_rejected_a_page():
    output = "Sheet#1\n\n With a too low interline value of 8 pixels,\n either this sheet\nSheet#1 flagged as invalid\n"
    facts = audiveris_facts(AudiverisRun("no music", 1, output, {}))
    assert "staff lines too close" in facts["problems"] and facts["too_close_interlines"] == [8]


@pytest.mark.parametrize("box", [[0, 0, 0, 0], ["a", 0, 100, 100]], ids=["empty", "not numbers"])
def test_a_page_box_that_makes_no_sense_leaves_the_pdf_as_it_came(box):
    pdf = pikepdf.open(Path(__file__).parent / "data" / "chopin-28-4-mutopia.pdf")
    pdf.pages[0].CropBox = pikepdf.Array(box)
    out = io.BytesIO()
    pdf.save(out)
    data = out.getvalue()
    assert without_oversize_pages(data) is data
    assert enlarged_for_interline(data, 7) is data
    assert isinstance(file_facts(data), dict)


def test_a_failed_retry_keeps_why_the_first_reading_was_refused():
    data = (Path(__file__).parent / "data" / "chopin-op67-small-page-scan.pdf").read_bytes()
    too_close = {"outcome": "no music", "too_close_interlines": [7]}
    readings = iter([too_close, too_close, {"outcome": "no music"}, {"outcome": "no music"}])
    def raw(*args):
        return RawReading(None, [], next(readings))

    with pytest.raises(ReadError) as caught:
        read_pdf(data, audiveris="unused", raw=raw)
    assert len(caught.value.passes) == 4 and caught.value.passes[0]["too_close_interlines"] == [7]


def test_a_reading_made_by_enlarging_a_small_scan_warns_of_many_mistakes():
    data = (Path(__file__).parent / "data" / "chopin-op67-small-page-scan.pdf").read_bytes()
    score = (Path(__file__).parent / "data" / "chopin_prelude_op28_no4_audiveris.mxl").read_bytes()
    readings = iter([RawReading(None, [], {"outcome": "no music", "too_close_interlines": [7]})] * 2
                    + [RawReading(score, [], {"outcome": "done", "interlines": {1: [20]}})] * 2)

    reading = read_pdf(data, audiveris="unused", raw=lambda *args: next(readings))
    assert reading.low_resolution
    assert "expect many mistakes" in notice(reading.musicxml, True, [], low_resolution=reading.low_resolution)
    assert "expect many mistakes" not in notice(reading.musicxml, True, [])


@pytest.mark.parametrize("name, low", [("chopin-op67-joseffy-80dpi-scan.pdf", True),
                                       ("chopin-op67-joseffy-two-mazurkas-scan.pdf", False)])
def test_a_scan_with_few_pixels_between_staff_lines_warns_though_the_reader_took_it(name, low):
    data = (Path(__file__).parent / "data" / name).read_bytes()
    score = (Path(__file__).parent / "data" / "chopin_prelude_op28_no4_audiveris.mxl").read_bytes()

    reading = read_pdf(data, audiveris="unused", raw=lambda *args: RawReading(score, [], {"outcome": "done", "interlines": {1: [21]}}))
    assert reading.low_resolution is low


@pytest.mark.parametrize("name, outcome, too_small", [("chopin-op67-joseffy-80dpi-scan.pdf", "no music", True),
                                                     ("chopin-op67-joseffy-80dpi-scan.pdf", "timeout", True),
                                                     ("chopin-op67-joseffy-two-mazurkas-scan.pdf", "no music", False),
                                                     ("chopin-28-4-mutopia.pdf", "no music", False)])
def test_a_scan_that_fails_with_few_pixels_between_staff_lines_says_it_is_too_small(name, outcome, too_small):
    data = (Path(__file__).parent / "data" / name).read_bytes()

    with pytest.raises(ReadError) as caught:
        read_pdf(data, audiveris="unused", raw=lambda *args: RawReading(None, [], {"outcome": outcome, "interlines": {1: [21]}}))
    assert isinstance(caught.value, ScanTooSmall) is too_small
    assert ("staff lines are only about 6 pixels apart" in str(caught.value)) is too_small
    assert len(caught.value.passes) == len(SETTINGS)


def test_a_small_scan_whose_enlarged_retry_fails_says_it_is_too_small():
    data = (Path(__file__).parent / "data" / "chopin-op67-small-page-scan.pdf").read_bytes()
    readings = iter([RawReading(None, [], {"outcome": "no music", "too_close_interlines": [7]})] * 2
                    + [RawReading(None, [], {"outcome": "no music", "interlines": {1: [20]}})] * 2)

    with pytest.raises(ScanTooSmall) as caught:
        read_pdf(data, audiveris="unused", raw=lambda *args: next(readings))
    assert len(caught.value.passes) == 4 and caught.value.passes[0]["too_close_interlines"] == [7]
    assert "about 7 pixels apart" in str(caught.value)


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
def test_reading_an_80_dpi_scan_warns_of_many_mistakes():
    reading = read_pdf((Path(__file__).parent / "data" / "chopin-op67-joseffy-80dpi-scan.pdf").read_bytes(), audiveris=AUDIVERIS)
    assert reading.low_resolution


DATA = Path(__file__).parent / "data"
TITLE_PAGES = DATA / "mozart-sonatas-peters-title-pages-scan.pdf"


@pytest.mark.parametrize("path", sorted(path for path in data_files("**/*.pdf") if "users" not in path.relative_to(DATA).parts),
                         ids=lambda path: str(path.relative_to(DATA)))
def test_only_pages_without_music_are_found_to_have_no_staves(path):
    pdf = pypdfium2.PdfDocument(path.read_bytes())
    found = [number for number in range(1, len(pdf) + 1) if not has_staves(pdf[number - 1])]
    assert found == ([1, 2] if path == TITLE_PAGES else [])


def test_title_pages_are_left_out_of_the_pages_read():
    assert pages_to_read(TITLE_PAGES.read_bytes()) == ([3, 4], [1, 2])


def test_a_pdf_with_no_staves_found_is_read_from_its_first_pages():
    pdf = pikepdf.new()
    for _ in range(12):
        pdf.add_blank_page()
    out = io.BytesIO()
    pdf.save(out)
    assert pages_to_read(out.getvalue()) == (list(range(1, 9)), [])


def test_the_pages_left_out_are_named():
    assert unread_pages([3, 4], [1, 2], 4, 20) == " Pages 1-2 have no music."
    assert unread_pages([2], [1], 2, 20) == " Page 1 has no music."
    assert unread_pages(list(range(4, 12)), [1, 2, 3], 20, 20) == (
        " Pages 1-3 have no music, and pages 12-20 were not read, to keep the wait short; to analyse them, send those "
        "pages as a separate PDF (it becomes a score of its own), or ask for the careful reading if I offered it.")
    assert unread_pages([7, 11, 12], [1, 2, 3, 4, 5, 6, 8, 9, 10], 12, 20) == " Pages 1-6, 8-10 have no music."
    assert unread_pages([1, 2], [], 2, 20) == ""
    assert unread_pages([20], list(range(1, 20)), 25, 20) == (
        " Pages 1-19 have no music, and pages 21-25 were not looked at; to analyse them, send those pages as a separate "
        "PDF (it becomes a score of its own), or ask for the careful reading if I offered it, which reads up to "
        "20 pages with music.")
    assert unread_pages(list(range(1, 9)), [], 27, 20).startswith(" Pages 9-27 were not read, to keep the wait short; to analyse them,")
    assert unread_pages(list(range(1, 9)), [], 9, 20) == (
        " Page 9 was not read, to keep the wait short; to analyse it, send that page as a separate PDF (it becomes a "
        "score of its own), or ask for the careful reading if I offered it.")


def test_a_page_with_three_runs_of_ink_has_no_staff_lines():
    ink = numpy.zeros((20, 1), bool)
    ink[[2, 6, 10]] = True
    assert len(notetool.line_fives(ink)[0]) == 0


def pdf_of_pages(numbers: list[int]) -> bytes:
    source = pikepdf.open(TITLE_PAGES)
    pdf = pikepdf.new()
    for number in numbers:
        pdf.pages.append(source.pages[number - 1])
    out = io.BytesIO()
    pdf.save(out)
    return out.getvalue()


def test_music_after_the_pages_looked_at_is_left_for_the_user_to_send():
    title_pages = [1] * (MUSIC_LOOKAHEAD - 1)
    assert pages_to_read(pdf_of_pages(title_pages + [3] * 6)) == ([MUSIC_LOOKAHEAD], list(range(1, MUSIC_LOOKAHEAD)))


def test_a_long_pdf_with_no_staves_on_the_pages_looked_at_is_not_read():
    with pytest.raises(ReadError, match=f"No printed music was found on the first {MUSIC_LOOKAHEAD} pages") as raised:
        pages_to_read(pdf_of_pages([1] * MUSIC_LOOKAHEAD + [3]))
    assert raised.value.lasting


@functools.cache
def chopin_reading() -> bytes:
    return read_pdf((Path(__file__).parent / "data/chopin-28-4-mutopia.pdf").read_bytes(), audiveris=AUDIVERIS).musicxml


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
def test_a_complete_reading_names_no_bar_without_a_staff():
    assert bars_without_a_staff(chopin_reading()) == []


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
def test_a_system_read_with_one_staff_less_than_printed_is_found():
    printed = next(printed_staves((Path(__file__).parent / "data/chopin-28-4-mutopia.pdf").read_bytes(), 1))
    systems = read_staves(chopin_reading())[0]
    assert systems_without_a_staff(printed, systems) == []
    systems[2]["tops"] = systems[2]["tops"][:1]
    assert systems_without_a_staff(printed, systems) == [systems[2]["positions"]]


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
def test_a_last_line_that_was_not_read_is_told():
    whole = (Path(__file__).parent / "data/chopin-28-4-mutopia.pdf").read_bytes()
    pdf = pikepdf.open(io.BytesIO(whole))
    width, height = page_width_height(pdf.pages[0])
    printed = next(printed_staves(whole, 1))
    last_line = height - (printed["systems"][-1]["tops"][0] - 4 * printed["space"]) * width / notetool.PAGE_WIDTH
    pdf.pages[0].contents_add(b"q", prepend=True)
    pdf.pages[0].contents_add(f"Q q 1 g 0 0 {width} {last_line} re f Q".encode())
    sink = io.BytesIO()
    pdf.save(sink)
    reading = read_pdf(sink.getvalue(), audiveris=AUDIVERIS)
    last_read = score_index(reading.musicxml).measures[-1].printed
    told = notice(with_unread_staves_marked(reading, whole).musicxml, False, [])
    assert f"A whole line of music printed after bar {last_read} in your copy was not read, so that music is left out." in told


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
def test_the_bar_before_a_left_out_line_is_found():
    printed = next(printed_staves((Path(__file__).parent / "data/chopin-28-4-mutopia.pdf").read_bytes(), 1))
    systems = read_staves(chopin_reading())[0]
    assert bars_read_before_a_left_out_line(printed, systems) == []
    assert bars_read_before_a_left_out_line(printed, [*systems[:2], *systems[3:]]) == [systems[1]["positions"][-1]]


def melody_between_empty_staves() -> bytes:
    bars = "".join(
        f'<measure number="{number}">' + ("<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
                                          "<clef><sign>G</sign><line>2</line></clef></attributes>" if number == 1 else "")
        + "".join(f"<note><pitch><step>{step}</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>"
                  for step in ("EFGA", "BAGF", "GABG")[number % 3]) + "</measure>" for number in range(1, 24))
    score = ('<score-partwise><part-list><score-part id="P1"><part-name>Violin</part-name></score-part></part-list>'
             f'<part id="P1">{bars}</part></score-partwise>').encode()
    melody = engrave(score).pdf()
    pdf = pikepdf.open(io.BytesIO(melody))
    page = pdf.pages[0]
    width, height = page_width_height(page)
    space = 0.7 * next(printed_staves(melody, 1))["space"] * width / notetool.PAGE_WIDTH
    staves = "".join(f"{0.15 * width} {foot * height + line * space} m {0.85 * width} {foot * height + line * space} l S "
                     for foot in (0.89, 0.05) for line in range(5))
    page.contents_add(f"q 0.7 0 0 0.7 {0.15 * width} {0.15 * height} cm".encode(), prepend=True)
    page.contents_add(f"Q q {space / 10} w {staves} BT /Title {5 * space} Tf {0.3 * width} {0.89 * height} Td (The Youth Book) Tj ET Q".encode())
    page.add_resource(pikepdf.Dictionary(Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name("/Helvetica-Bold")),
                      pikepdf.Name.Font, pikepdf.Name("/Title"))
    sink = io.BytesIO()
    pdf.save(sink)
    return sink.getvalue()


def test_an_empty_staff_holds_no_music_even_under_a_title():
    found = [any(system["music"]()) for system in next(printed_staves(melody_between_empty_staves(), 1))["systems"]]
    assert found == [False, True, True, True, True, False]


@pytest.mark.skipif(not os.path.exists(AUDIVERIS), reason="Audiveris is not installed; set AUDIVERIS")
def test_empty_staves_are_not_told_as_music_left_out():
    data = melody_between_empty_staves()
    score = read_pdf(data, audiveris=AUDIVERIS).musicxml
    read, printed = read_staves(score)[0], next(printed_staves(data, 1))
    assert len(read) < len(printed["systems"])
    assert "A whole line of music" not in notice(score, False, [])
    last_line_lost = read[:-1]
    assert bars_read_before_a_left_out_line(printed, last_line_lost) == [last_line_lost[-1]["positions"][-1]]


def test_the_second_half_of_a_line_traced_in_two_pieces_is_not_a_line_left_out():
    halves = {"space": 10, "systems": [{"tops": [top], "one_line": lambda: 0, "music": lambda: [True]} for top in (100, 300, 500, 103, 302, 502)]}
    read = [{"positions": [bar], "tops": [top]} for bar, top in enumerate((100, 300, 500), start=1)]
    assert bars_read_before_a_left_out_line(halves, read) == []


def test_a_line_read_without_its_key_signature_is_told_and_shaded():
    score = (Path(__file__).parent / "data/mozart-quartet-k155-reading.musicxml").read_bytes()
    assert bars_under_a_sign_of_one_line(score) == [7, 8, 9, 10, 11, 12]
    assert ("Bars 7, 8, 9, 10 and 2 more (shaded) may have wrong notes: the clef or the key signature (the sharps or flats at the "
            "start of the line) that I read there is not the one I read on the lines before and after.") in notice(score, False, [])
    assert set(shaded_bars(score, [])) >= {7, 8, 9, 10, 11, 12}


LOWER_CLEF = '<clef number="2"><sign>{}</sign><line>{}</line></clef>'


def lines_of_two_bars(changes: dict[int, str]) -> bytes:
    score = ET.fromstring(piano([BOTH_HANDS] * 8, new_lines=(3, 5, 7)))
    for number, signs in changes.items():
        attributes = score.find(f"part/measure[@number='{number}']/attributes")
        attributes.extend(ET.fromstring(f"<signs>{signs}</signs>"))
    return ET.tostring(score)


def test_a_clef_that_differs_for_one_line_is_doubted():
    score = lines_of_two_bars({3: LOWER_CLEF.format("G", 2), 5: LOWER_CLEF.format("F", 4)})
    assert bars_under_a_sign_of_one_line(score) == [3, 4]


def test_a_clef_that_differs_for_one_line_is_not_doubted_in_a_homr_reading_which_never_holds_a_clef_at_a_line_end():
    score = lines_of_two_bars({3: LOWER_CLEF.format("G", 2), 5: LOWER_CLEF.format("F", 4)})
    by_homr = score.replace(b"<part-list>", f"<identification><encoding><software>{HOMR_READING}</software></encoding></identification><part-list>".encode())
    assert by_homr != score and bars_under_a_sign_of_one_line(by_homr) == []


def test_a_clef_that_is_printed_again_at_the_end_of_the_line_is_not_doubted():
    score = ET.fromstring(lines_of_two_bars({3: LOWER_CLEF.format("G", 2)}))
    ET.SubElement(score.find("part/measure[@number='4']"), "attributes").append(ET.fromstring(LOWER_CLEF.format("F", 4)))
    assert bars_under_a_sign_of_one_line(ET.tostring(score)) == []


@pytest.mark.parametrize("double_bars, doubted", [((), [3, 4]), ((2, 4), [])], ids=["no-double-bar", "a-section-of-its-own"])
def test_a_key_signature_of_one_line_is_doubted_unless_double_bars_set_the_line_apart(double_bars, doubted):
    flats = "<key><fifths>-4</fifths></key>"
    score = ET.fromstring(lines_of_two_bars({1: flats, 3: "<key><fifths>0</fifths></key>", 5: flats}))
    for number in double_bars:
        score.find(f"part/measure[@number='{number}']").append(
            ET.fromstring('<barline location="right"><bar-style>light-light</bar-style></barline>'))
    assert bars_under_a_sign_of_one_line(ET.tostring(score)) == doubted


def test_bars_missing_a_staff_are_told_and_shaded():
    root = ET.fromstring(without_slurs(clean((Path(__file__).parent / "data/chopin_prelude_op28_no4_audiveris.mxl").read_bytes())))
    ET.SubElement(root.find("part/measure[@number='5']"), "bookmark", id="unread-staff-5")
    score = ET.tostring(root)
    assert bars_without_a_staff(score) == [5]
    assert "Bar 5 is missing a staff that is printed in your copy, so that music is left out (shaded)." in notice(score, False, [])
    assert preview(score).svgs[0].count('fill="#FFE066" fill-opacity="0.35"') == 4
