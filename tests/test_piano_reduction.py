import gc
import gzip
import tempfile
import xml.etree.ElementTree as ET
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

import pytest
from music21 import converter, key, meter, stream

from engine import piano
from engine.annotate import _piano_version
from engine.annotations import AnnotationList
from engine.render import load_toolkit, musicxml_text, score_index
from engine.signs import drop_repeated_signs
from tools.piano_against_score import compared
from tools.piano_check import _data
from tools.robustness import CORPUS

MEI = "{http://www.music-encoding.org/ns/mei}"
SCORES = Path(__file__).parent / "data" / "piano"
LOCAL = Path(__file__).parent / "data/local/piano"
CORPUS_SCORES = {"mozart-k458": "mozart/k458/movement1.mxl", "beethoven-59-1": "beethoven/opus59no1/movement1.mxl",
                 "weber-concertino": "weber/concertino_clarinet.mxl", "monteverdi-4-2": "monteverdi/madrigal.4.2.mxl"}


def _score(name: str) -> bytes:
    if name in CORPUS_SCORES:
        return (CORPUS / CORPUS_SCORES[name]).read_bytes()
    return (SCORES / f"{name}.mxl").read_bytes()


def _parse(data: bytes):
    with tempfile.NamedTemporaryFile(suffix=".mxl" if data[:2] == b"PK" else ".musicxml") as file:
        file.write(data)
        file.flush()
        return converter.parse(file.name, format="musicxml")


@lru_cache(maxsize=None)
def _both(name: str, first: int, last: int):
    data = _score(name)
    return _parse(data).toSoundingPitch(), _parse(piano.reduce(data, (first, last)))


def _notes(part, number: int, offsets_in=None):
    measure = next(m for m in part.getElementsByClass(stream.Measure) if m.number == number)
    def tie(n, p):
        t = n.getTie(p) if n.isChord else n.tie
        return t.type if t else None

    return [
        (float(n.getOffsetInHierarchy(offsets_in if offsets_in is not None else measure)), float(n.quarterLength), p.ps, tie(n, p))
        for n in measure.recurse().notes
        for p in n.pitches
    ]


def _sounding(parts, number: int, step=0.25):
    notes = [n for part in parts for n in _notes(part, number)]
    bar = float(next(m for m in parts[0].getElementsByClass(stream.Measure) if m.number == number).barDuration.quarterLength)
    slices = {}
    for k in range(int(bar / step)):
        t = k * step + step / 2
        slices[k * step] = {ps for o, d, ps, _ in notes if o <= t < o + d}
    return slices


def _tied_pairs(part, number: int):
    notes = _notes(part, number)
    return [(ps, o + d) for o, d, ps, tie in notes if tie in ("start", "continue") and any(
        ps2 == ps and abs(o2 - (o + d)) < 1e-6 and t2 in ("stop", "continue") for o2, _, ps2, t2 in notes)]


def test_melody_notes_keep_their_offsets():
    original, reduced = _both("mozart-k458", 0, 8)
    measure = next(m for m in reduced.parts[0].getElementsByClass(stream.Measure) if m.number == 5)
    tune = {(o, ps) for o, d, ps, _ in _notes(original.parts[0], 5)}
    voices = [measure] + list(measure.voices)
    assert tune <= {(o, ps) for o, d, ps, _ in _notes(reduced.parts[0], 5)}
    for voice in measure.voices:
        assert sum(float(e.quarterLength) for e in voice.notesAndRests) == pytest.approx(3.0), voices


def test_bar_5_beams_follow_the_6_8_groups():
    _, reduced = _both("mozart-k458", 0, 8)
    for part in reduced.parts:
        measure = next(m for m in part.getElementsByClass(stream.Measure) if m.number == 5)
        for voice in [measure, *measure.voices]:
            run = []
            for e in voice.notes:
                beam = e.beams.getByNumber(1) if e.beams.beamsList else None
                if beam is not None:
                    run.append(float(e.getOffsetInHierarchy(measure)))
                    if beam.type == "stop":
                        assert (min(run) < 1.5) == (max(run) < 1.5), run
                        run = []


def test_bar_8_has_the_originals_pitches_and_no_invented_ties():
    original, reduced = _both("mozart-k458", 0, 8)
    assert _sounding(reduced.parts, 8) == _sounding(original.parts, 8)
    for part in reduced.parts:
        for ps, end in _tied_pairs(part, 8):
            assert any(o < end < o + d and p == ps for orig in original.parts for o, d, p, _ in _notes(orig, 8)), (ps, end)


@pytest.mark.parametrize("name,first,last", [("dvorak-9-2", 5, 12), ("mozart-41", 1, 8), ("munktell-si-tu-le-voulais-openscore", 72, 73)])
def test_the_lowest_note_of_the_original_is_struck(name, first, last):
    original, reduced = _both(name, first, last)
    for number in range(first, last + 1):
        before, after = _sounding(original.parts, number), _sounding(reduced.parts, number)
        struck = {(start, ps) for part in original.parts for start, _, ps, tied in _notes(part, number) if tied not in ("stop", "continue")}
        for start, pitches in before.items():
            if pitches and (start, min(pitches)) in struck:
                assert min(pitches) in after[start], (number, start)


def test_dvorak_left_hand_is_not_chopped_up_by_ties():
    _, reduced = _both("dvorak-9-2", 5, 12)
    for number in range(5, 13):
        bass = min(ps for _, _, ps, _ in _notes(reduced.parts[1], number))
        tied = _tied_pairs(reduced.parts[1], number)
        assert all(ps != bass for ps, _ in tied) and len({start for _, start in tied}) <= 1, (number, tied)


OPENINGS = [("mozart-k458", 0, 40), ("mozart-41", 1, 40), ("dvorak-9-2", 1, 40), ("beethoven-59-1", 1, 40), ("haydn-104", 1, 40)]


@pytest.mark.parametrize("name,first,last", OPENINGS)
def test_every_tie_lands_and_every_voice_fills_its_bar(name, first, last):
    original, reduced = _both(name, first, last)
    for part in reduced.parts:
        heads = [(start, start + length, ps, tie) for number in range(first, last + 1)
                 for start, length, ps, tie in _notes(part, number, offsets_in=part)]
        heads = [(round(s, 4), round(e, 4), ps, t) for s, e, ps, t in heads]
        starts = {(s, ps) for s, _, ps, t in heads if t in ("stop", "continue")}
        ends = {(e, ps) for _, e, ps, t in heads if t in ("start", "continue")}
        bars = list(part.getElementsByClass(stream.Measure))
        outside = (round(float(bars[0].offset), 4), round(float(bars[-1].offset + bars[-1].quarterLength), 4))
        for s, e, ps, t in heads:
            if t in ("start", "continue"):
                assert (e, ps) in starts or e == outside[1], (name, s, ps)
            if t in ("stop", "continue"):
                assert (s, ps) in ends or s == outside[0], (name, s, ps)
        for measure in bars:
            length = float(original.parts[0].measure(measure.number).quarterLength)
            for voice in list(measure.voices) or [measure]:
                time = 0.0
                for e in [e for e in voice.notesAndRests if float(e.offset) < length]:
                    assert float(e.offset) == pytest.approx(time), (name, measure.number)
                    time = float(e.offset + e.quarterLength)
                assert time == pytest.approx(length), (name, measure.number)


def _in_reach(ps, start, end, hand, other, side):
    together = [p for o, d, p, _ in hand if o < end and start < o + d]
    beyond = [p for o, d, p, _ in other if o < end and start < o + d]
    crossed = any(p <= ps if side == "L" else p >= ps for p in beyond)
    return not crossed and max([*together, ps]) - min([*together, ps]) <= piano.TENTH and len({*together, ps}) <= piano.FINGERS


def _lost_without_need(original, reduced, number):
    right, left = (_notes(part, number) for part in reduced.parts)
    printed = [n for part in original.parts for n in _notes(part, number) if n[1]]
    lost = [(start, length, ps) for start, length, ps, tied in printed if tied not in ("stop", "continue") and not any(
        p % 12 == ps % 12 and o <= start + 1 / 24 < o + d for o, d, p, _ in right + left)]
    return [(start, ps) for start, length, ps in lost
            if ps in (min(p for o, d, p, _ in printed if o <= start < o + d), max(p for o, d, p, _ in printed if o <= start < o + d))
            or length > piano.SHORT_NOTE and (_in_reach(ps, start, start + length, right, left, "R") or _in_reach(ps, start, start + length, left, right, "L"))]


@pytest.mark.parametrize("name,first,last", [*OPENINGS, ("monteverdi-4-2", 1, 40)])
def test_only_an_inner_note_neither_hand_can_reach_is_left_out(name, first, last):
    original, reduced = _both(name, first, last)
    assert not {number: lost for number in range(first, last + 1) if (lost := _lost_without_need(original, reduced, number))}


@pytest.mark.parametrize("name", ["written-by-us-analysis-codes", "written-by-us-empty-tempo-mark"])
def test_an_analysis_code_or_an_empty_tempo_mark_does_not_stop_the_piano_version(name):
    score = (SCORES / f"{name}.musicxml").read_bytes()
    pitches = lambda index: [{event.pitch for event in measure.events if event.pitch} for measure in index.measures]
    assert pitches(score_index(piano.reduce(score, None))) == pitches(score_index(score))


def test_a_bar_whose_lengths_cannot_be_written_is_refused_by_its_name():
    with pytest.raises(piano.PianoError, match="all the notes of bar 52 on two staves"):
        piano.reduce(_excerpt("ravel-quartet-iii-bar-52"), None)


@pytest.mark.parametrize("name", ["brahms-op67-i-bars-21-22", "beethoven-op18-1-ii-bar-96", "schubert-d887-ii-bar-130"])
def test_a_group_of_seven_or_fourteen_notes_keeps_all_its_notes(name):
    found = compared(_excerpt(name), 4)
    assert not [kind for kind in ("missing", "added", "longer", "shorter", "misread") if found[kind]]


def _numbers_shown(name: str) -> list[tuple[str, set[str]]]:
    shown, under = [], None
    for part in ET.fromstring(piano.reduce(_excerpt(name), None)).findall("part"):
        for note in part.iter("note"):
            kinds = {bracket.get("type") for bracket in note.iter("tuplet")}
            number = note.findtext("time-modification/actual-notes")
            under = (number, set()) if "start" in kinds else under
            if under and number:
                under[1].add(number)
            if "stop" in kinds:
                shown, under = shown + [under], None
    return shown


def test_no_number_stands_over_notes_of_groups_with_other_numbers():
    shown = _numbers_shown("schubert-d887-ii-bar-130")
    assert shown and all(numbers == {number} for number, numbers in shown)


def test_a_number_stays_over_notes_of_one_number_in_unlike_times():
    assert _numbers_shown("debussy-op10-iv-bar-352").count(("19", {"19"})) == 2


def test_a_number_stays_over_notes_that_divide_its_group_further():
    assert ("7", {"7", "28"}) in _numbers_shown("boulanger-un-poete-disait-bar-25")


def test_a_group_inside_a_group_keeps_its_printed_lengths():
    score = (SCORES / "reichardt-novalis-bar-30.musicxml").read_bytes()
    left = ET.fromstring(piano.reduce(score, None)).findall("part")[1]
    printed = [(note.findtext("type"), note.findtext("time-modification/actual-notes")) for note in left.iter("note") if note.find("pitch") is not None]
    assert printed.count(("32nd", "35")) == 5
    assert not compared(score, 4)["missing"]


def test_a_marked_note_after_rounded_lengths_is_found_at_its_exact_place():
    score = _excerpt("beethoven-op18-1-ii-bar-96")
    marked = next(event for event in score_index(score).measures[0].events if event.pitch == "G5")
    sounding = lambda reduced: [(event.pitch, event.onset) for bar in score_index(reduced).measures for event in bar.events if event.pitch]
    assert sounding(piano.reduce(score, None, [(96, marked.onset, marked.pitch, marked.duration)])) == sounding(piano.reduce(score, None))


def test_a_bar_of_a_piano_part_is_copied_also_when_its_voices_together_would_need_lengths_that_cannot_be_written():
    path = LOCAL / "medtner-op26-1-bar-25.musicxml"
    if not path.exists():
        pytest.skip("this score is not in the public repo")
    struck = lambda score: [sorted((event.staff, event.pitch, round(event.duration * 24)) for event in bar.events if event.pitch) for bar in score_index(score).measures]
    assert struck(piano.reduce(path.read_bytes(), None)) == struck(path.read_bytes())


def test_a_time_signature_of_two_metres_is_read_as_the_drawing_reads_it():
    score = (SCORES / "written-by-us-two-metres.musicxml").read_bytes()
    lengths = lambda index: [(bar.name, bar.meter, bar.content_length) for bar in index.measures]
    assert lengths(score_index(piano.reduce(score, None))) == lengths(score_index(score)) == [("16", "6/8", 3), ("17", "6/8", 3)]


@pytest.mark.parametrize("path, solo", [
    ("chopin_ballade_op23_pdmx.mxl", True), ("local/piano/debussy-clair-de-lune-bars-1-2.musicxml", True),
    ("chopin_prelude_op28_no4_audiveris.mxl", False), ("triplet_mayer.musicxml", False), ("piano/haydn-104.mxl", False),
    (CORPUS / "beethoven/opus59no1/movement1.mxl", False)])
def test_only_a_score_that_names_a_piano_on_every_part_is_for_solo_piano(path, solo):
    assert piano.is_for_solo_piano((SCORES.parent / path).read_bytes()) is solo


def test_words_beside_a_loudness_mark_are_kept_and_leave_the_mark_after_them_in_place():
    score = (SCORES / "lang-op26-1-bar-1.musicxml").read_bytes()
    drawn = ET.fromstring(load_toolkit(piano.reduce(score, None)).getMEI())
    marks = {(mark.get("place"), mark.get("tstamp"), "".join(mark.itertext()).strip()) for mark in drawn.iter(f"{MEI}dynam")}
    assert marks >= {("above", "1", "p espressivo il canto"), ("below", "1", "pp")}


def test_a_bar_whose_part_runs_past_its_time_signature_is_written_at_the_signatures_length():
    _, reduced = _both("weber-concertino", 1, 10)
    assert [float(m.quarterLength) for m in reduced.parts[0].getElementsByClass(stream.Measure)] == [3.0] * 10


def test_a_range_in_which_no_part_sounds_is_the_same_bars_of_rests():
    score = (Path(__file__).parent / "data/part_writing_motion.musicxml").read_bytes()
    reduced = converter.parse(piano.reduce(score, (24, 24)), format="musicxml")
    hands = list(reduced.parts)
    assert len(hands) == 2
    assert all(len(hand.getElementsByClass(stream.Measure)) == 1 and not hand.flatten().notes for hand in hands)


def test_the_opening_signatures_are_written_when_the_parsed_score_is_collected_before_the_bars_are_read(monkeypatch):
    score = (Path(__file__).parent / "data/part_writing_motion.musicxml").read_bytes()
    original = piano._parts

    def collected(data, positions):
        parts = original(data, positions)
        gc.collect()
        return parts

    monkeypatch.setattr(piano, "_parts", collected)
    reduced = converter.parse(piano.reduce(score, (3, 6)), format="musicxml")
    for hand in reduced.parts:
        first = hand.getElementsByClass(stream.Measure)[0]
        assert first.getElementsByClass(meter.TimeSignature) and first.getElementsByClass(key.KeySignature)


def test_a_score_whose_parts_share_a_name_is_drawn_with_the_notes_of_all_its_parts():
    data = (Path(__file__).parent / "data/triplet_mayer.musicxml").read_bytes()
    written = _parse(data).measures(1, 4).toSoundingPitch().flatten().pitches
    reduced = _parse(piano.reduce(data, (1, 4))).flatten().pitches
    assert (min(p.ps for p in reduced), max(p.ps for p in reduced)) == (min(p.ps for p in written), max(p.ps for p in written))


@pytest.mark.parametrize("path, first, last", [("piano/mozart-41.mxl", 1, 12), ("triplet_brahms_fruhlingstrost.musicxml", 1, 12)])
def test_the_piano_version_names_no_instruments(path, first, last):
    from engine.annotate import render
    from engine.annotations import AnnotationList

    engraving = render((Path(__file__).parent / "data" / path).read_bytes(), AnnotationList(annotations=[]), measures=(first, last), piano=True)
    assert not any('class="dir"' in svg for svg in engraving.svgs)


def _bars(score):
    return [list(part.getElementsByClass(stream.Measure)) for part in score.parts]


@pytest.mark.parametrize("path, first, last", [("triplet_brahms_fruhlingstrost.musicxml", 1, 6), ("triplet_mayer.musicxml", 1, 4)])
def test_the_piano_version_writes_only_lengths_a_musician_writes(path, first, last):
    data = (Path(__file__).parent / "data" / path).read_bytes()
    ratios = {(t.numberNotesActual, t.numberNotesNormal) for e in _parse(data).recurse().notesAndRests for t in e.duration.tuplets}
    grid = Fraction(1, 32)
    for hand in _bars(_parse(piano.reduce(data, (first, last)))):
        for bar in hand:
            for voice in bar.voices or [bar]:
                group = []
                for element in [*voice.notesAndRests, None]:
                    written = element.duration if element is not None else None
                    if written is not None and not (element.isRest and element.fullMeasure in (True, "always")):
                        assert written.dots <= 2 and written.type not in ("inexpressible", "complex"), (bar.number, element)
                    kind = [(t.numberNotesActual, t.numberNotesNormal) for t in written.tuplets] if written is not None else []
                    assert set(kind) <= ratios, (bar.number, element, kind)
                    if group and kind != group[0][0]:
                        start, end = Fraction(group[0][1].offset), Fraction(group[-1][1].offset) + Fraction(group[-1][1].quarterLength)
                        assert start % grid == 0 and end % grid == 0, (bar.number, start, end)
                        group = []
                    if kind:
                        group.append((kind, element))


@pytest.mark.parametrize("path, first, last", [("triplet_mayer.musicxml", 1, 4), ("movements/choral-songs-02-invalid-page-3.mxl", 46, 47),
                                               ("triplet_brahms_fruhlingstrost.musicxml", 37, 40), ("chopin_nocturne_op9_no2_pdmx.mxl", 31, 34)])
def test_both_hands_are_as_long_as_the_longest_part_of_each_bar(path, first, last):
    data = (Path(__file__).parent / "data" / path).read_bytes()
    source = _bars(_parse(data).measures(first, last))
    longest = [max(max((e.offset + e.quarterLength for e in bar.recurse().notesAndRests), default=0) for bar in bars) for bars in zip(*source)]
    for hand in _written_lengths(piano.reduce(data, (first, last))):
        assert hand == longest


def _written_lengths(xml: bytes) -> list[list[Fraction]]:
    hands = []
    for part in ET.fromstring(xml).iter("part"):
        lengths, divisions = [], 1
        for bar in part.iter("measure"):
            divisions = int(bar.findtext("attributes/divisions") or divisions)
            time = end = 0
            for child in bar:
                step = int(child.findtext("duration") or 0)
                if child.tag == "backup":
                    time -= step
                elif child.tag == "forward" or (child.tag == "note" and child.find("chord") is None):
                    time += step
                end = max(end, time)
            lengths.append(Fraction(end, divisions))
        hands.append(lengths)
    return hands


@pytest.mark.parametrize("name", ["schubert_die_stadt_audiveris.musicxml", "faisst_lied_der_nacht_audiveris.musicxml.gz", "hensel_vr/setting0.mxl.gz"])
def test_a_reading_whose_parts_hold_different_bars_gets_no_piano_version(name):
    from engine.annotate import render
    from engine.annotations import AnnotationList

    data = _data(Path(__file__).parent / "data/pdf_warnings" / name)
    for bars in ((2, 5), (10, 13)):
        with pytest.raises(piano.PianoError) as refused:
            render(data, AnnotationList(annotations=[]), measures=bars, piano=True)
        assert str(refused.value) == piano.PARTS_DO_NOT_LINE_UP
    assert render(data, AnnotationList(annotations=[]), measures=(2, 5)).page_count == 1


def test_the_piano_version_of_a_reading_given_its_missing_first_bar_keeps_every_part_in_step():
    from engine.read_pdf import clean
    from tests.test_read_pdf import zipped

    score = clean(zipped((Path(__file__).parent / "data/pdf_warnings/schubert_die_stadt_audiveris.musicxml").read_bytes()))
    source, reduced = _parse(score).toSoundingPitch(), _parse(piano.reduce(score, (6, 8)))
    def attacks(parts):
        return {(onset, ps) for part in parts for onset, _, ps, _ in _notes(part, 7)}
    assert attacks(reduced.parts) == attacks(source.parts)
    assert (0.0, 67.0) in attacks(source.parts[:1])


def test_a_reading_whose_first_system_became_extra_parts_still_gets_no_piano_version():
    from engine.annotate import render
    from engine.annotations import AnnotationList
    from engine.read_pdf import clean
    from tests.test_read_pdf import zipped

    reading = gzip.decompress((Path(__file__).parent / "data/pdf_warnings/faisst_lied_der_nacht_audiveris.musicxml.gz").read_bytes())
    with pytest.raises(piano.PianoError) as refused:
        render(clean(zipped(reading)), AnnotationList(annotations=[]), measures=(5, 8), piano=True)
    assert str(refused.value) == piano.PARTS_DO_NOT_LINE_UP


def test_a_whole_bar_rest_makes_a_piano_bar_as_long_as_its_time_signature_not_its_written_length():
    from engine.read_pdf import clean
    from tests.test_read_pdf import zipped

    kept_out_of_the_repo = Path(__file__).parent / "data/users/clara_schumann_polonaise_3_scan_reading.musicxml.gz"
    if not kept_out_of_the_repo.exists():
        pytest.skip("this reading is not in the public repo")
    reading = gzip.decompress(kept_out_of_the_repo.read_bytes())
    reduced = _parse(piano.reduce(clean(zipped(reading)), (45, 45)))
    for hand in reduced.parts:
        assert [float(bar.duration.quarterLength) for bar in hand.getElementsByClass(stream.Measure)] == [3.0]


def test_a_whole_bar_rest_written_too_long_after_the_notes_leaves_the_piano_bar_its_time_signature_length():
    from engine.read_pdf import clean
    from tests.test_read_pdf import zipped

    constructed = (Path(__file__).parent / "data/pdf_warnings/whole_bar_rest_after_notes.musicxml").read_bytes()
    reduced = _parse(piano.reduce(clean(zipped(constructed)), (1, 2)))
    for hand in reduced.parts:
        assert [float(bar.duration.quarterLength) for bar in hand.getElementsByClass(stream.Measure)] == [3.0, 3.0]


def test_a_tune_that_starts_its_beamed_groups_on_chords_keeps_its_beams():
    data = (Path(__file__).parent / "data/chopin_ballade_op23_pdmx.mxl").read_bytes()
    right = _bars(_parse(piano.reduce(data, (36, 38))))[0]
    for bar in right:
        eighths = [e for v in bar.voices or [bar] for e in v.notes if e.duration.type == "eighth" and e.offset in (1.0, 1.5, 2.0, 2.5, 4.0, 4.5, 5.0, 5.5)]
        assert eighths and all(e.beams.beamsList for e in eighths), bar.number


def test_each_triplet_is_beamed_on_its_own_in_a_6_4_bar():
    data = (Path(__file__).parent / "data/triplet_brahms_fruhlingstrost.musicxml").read_bytes()
    for hand in _bars(_parse(piano.reduce(data, (1, 4)))):
        for bar in hand:
            for voice in bar.voices or [bar]:
                run = []
                for element in voice.notes:
                    kinds = [b.type for b in element.beams.beamsList[:1]]
                    if kinds and element.duration.tuplets:
                        run.append(Fraction(element.offset))
                        if kinds == ["stop"]:
                            assert len({start // 1 for start in run}) == 1, (bar.number, run)
                            run = []


THE_SAME_IN_BOTH = ("numbers", "meter", "key_signature", "longer", "shorter", "barlines missing", "barlines added", "endings missing", "endings added",
                    "added", "other bass", "repeated levels", "levels of no staff")


@pytest.mark.parametrize("path", [
    "later_parts/cornelius-wiegenlied-openscore.mxl", "later_parts/schubert-des-baches-wiegenlied-openscore.mxl",
    "later_parts/elgar-queen-marys-song-openscore.mxl", "hidden_keys/zumsteeg-religion-openscore.mxl",
    "part_metres/chabrier-gros-dindons-openscore.mxl", "part_metres/jaell-nourmahal-openscore.mxl",
    "part_metres/debussy-le-jet-d-eau-openscore.mxl",
    "piano/schubert-coronach-openscore.mxl",
    CORPUS / "bach/bwv12.7.mxl", CORPUS / "bach/bwv172.6.mxl", CORPUS / "monteverdi/madrigal.4.17.mxl"])
def test_the_piano_version_has_the_bars_lines_signatures_bass_and_grace_notes_of_the_score(path):
    found = compared((SCORES.parent / path).read_bytes(), 4)
    assert not {kind: found[kind] for kind in THE_SAME_IN_BOTH if found[kind]}
    in_the_score, in_the_version = found["graces"]
    assert in_the_version == in_the_score


@pytest.mark.parametrize("path", ["part_metres/chabrier-gros-dindons-openscore.mxl", "part_metres/debussy-le-jet-d-eau-openscore.mxl"])
def test_every_sung_note_is_struck_also_where_the_piano_lies_above_the_voice(path):
    assert not compared((SCORES.parent / path).read_bytes(), 4)["tune"]


def test_a_tablature_staff_of_a_part_that_also_has_notes_is_left_out():
    root = ET.fromstring(musicxml_text((SCORES.parent / "part_metres/jaell-nourmahal-openscore.mxl").read_bytes()))
    root.find("part[2]/measure/attributes/clef[@number='2']/sign").text = "TAB"
    version = score_index(piano.reduce(ET.tostring(root), (1, 4)))
    without = [note for note in root.findall("part[2]/measure/note") if note.findtext("staff") == "2"]
    for note in without:
        for pitch in note.findall("pitch"):
            note.remove(pitch)
            note.insert(0, ET.Element("rest"))
    left = score_index(piano.reduce(ET.tostring(root), (1, 4)))
    pitches = lambda index: [sorted({event.pitch for event in bar.events if event.pitch}) for bar in index.measures]
    assert pitches(version) == pitches(left)


def test_a_hand_that_plays_high_for_whole_bars_changes_its_clef():
    score = (SCORES.parent / "hidden_keys/holmes-le-ruban-rose-openscore.mxl").read_bytes()
    left = ET.fromstring(piano.reduce(score, (30, 45))).findall("part")[1]
    assert [(bar.get("number"), bar.findtext("attributes/clef/sign")) for bar in left.findall("measure") if bar.find("attributes/clef") is not None] == [
        ("30", "G"), ("32", "F"), ("36", "G"), ("39", "F")]


def test_the_left_hand_keeps_its_clef_while_a_tremolo_lies_over_a_held_bass():
    score = _score("dvorak-9-2")
    left = ET.fromstring(piano.reduce(score, (91, 98))).findall("part")[1]
    assert [sign.text for sign in left.iterfind("measure/attributes/clef/sign")] == ["F"]


def test_a_held_note_is_let_go_for_far_notes_but_never_the_lowest_of_the_score():
    found = compared((SCORES.parent / "part_metres/debussy-le-jet-d-eau-openscore.mxl").read_bytes(), 4)
    assert found["let go"] and not found["bass let go"] and not found["many"][1]


BEETHOVEN_9 = SCORES / "beethoven-9-iv-bars-192-193-openscore.musicxml"


def test_a_note_struck_while_others_hold_its_octave_over_the_bar_line_sounds():
    score = BEETHOVEN_9.read_bytes()
    original, reduced = _parse(score).toSoundingPitch(), _parse(piano.reduce(score, None))
    assert not _lost_without_need(original, reduced, 192) and not _lost_without_need(original, reduced, 193)
    assert not compared(score, 4)["bass let go"]


def test_a_held_note_is_struck_again_when_it_becomes_the_lowest():
    left = _parse(piano.reduce(_score("dvorak-9-2"), (115, 117))).parts[1]
    assert (2.0, 2.0, 56.0, "start") in _notes(left, 116)


def test_a_chord_let_go_in_one_bar_comes_back_in_the_next_where_a_hand_is_free():
    score = (SCORES.parent / "clefs/boulanger-les-lilas-bars-28-30-openscore.musicxml").read_bytes()
    right = _parse(piano.reduce(score, None)).parts[0]
    assert (0.0, 69.0, "start") in [(start, ps, tied) for start, _, ps, tied in _notes(right, 29)]


def test_a_note_marked_by_an_analysis_sounds_also_when_it_was_let_go_in_the_bar_before():
    score = (SCORES.parent / "part_metres/debussy-le-jet-d-eau-openscore.mxl").read_bytes()
    marked = AnnotationList(annotations=[{"type": "nct", "note": {"measure": 95, "pitch": "A4", "beat": 1}, "label": "SUS"}])
    assert _piano_version(score, marked, (94, 95))[1].annotations[0].note.staff == 1


@pytest.mark.parametrize("path, bar, beat, staff, pitch, kept", [
    ("piano/dvorak-9-2.mxl", 116, 1, 14, "F4", "Gbb4"),
    ("piano/dvorak-9-2.mxl", 116, 1, 7, "Gbb4", "Gbb4"),
    ("later_parts/quatre-heures-du-matin-openscore.mxl", 30, 2, 2, "Cb5", "B4"),
    ("crushed/boulanger-les-lilas-bars-29-42.musicxml", 33, 1, 1, "Gb5", "F#5"),
    ("lines_through/warlock-rutterkin-bar-10.musicxml", 10, 6.5, 1, "Eb5", "D#5")])
def test_a_mark_reaches_the_note_the_piano_version_keeps_however_its_instrument_spells_it(path, bar, beat, staff, pitch, kept):
    marked = AnnotationList(annotations=[{"type": "nct", "note": {"measure": bar, "beat": beat, "staff": staff, "pitch": pitch}, "label": "PT"}])
    assert _piano_version((SCORES.parent / path).read_bytes(), marked, (bar, bar))[1].annotations[0].note.pitch == kept


def test_the_words_of_a_bow_name_the_note_as_the_piano_version_prints_it():
    from engine.annotate import render
    score = (SCORES.parent / "later_parts/quatre-heures-du-matin-openscore.mxl").read_bytes()
    bow = AnnotationList(annotations=[{"type": "voice_leading", "kind": "arrow", "from_note": {"measure": 30, "beat": 2, "staff": 2, "pitch": "Cb5"},
                                       "to_note": {"measure": 30, "beat": 3.5, "staff": 1, "pitch": "Bb4"}}])
    assert "B falls to B♭" in [mark.text for mark in render(score, bow, measures=(30, 30), piano=True).layouts[0].over.iter() if mark.text]


def test_a_mark_the_view_hides_chooses_no_note_of_the_piano_version():
    from engine.annotate import render
    score = (SCORES.parent / "clefs/boulanger-les-lilas-bars-28-30-openscore.musicxml").read_bytes()
    chord = {"type": "harmony", "at": {"measure": 29}, "label": "I", "key": "B"}
    passing = {"type": "nct", "note": {"measure": 29, "beat": 1, "staff": 2, "pitch": "D#4"}, "label": "PT"}

    def top(marks, view):
        page = render(score, AnnotationList(annotations=marks), measures=(28, 29), piano=True, view=view).layouts[0]
        return [event.pitch for event in page.index.measure(29).events if event.pitch and event.staff == 1 and event.onset == 0 and not event.grace]

    assert top([chord, passing], "harmony") == top([chord], "harmony") == ["A4"]
    assert top([chord, passing], "all") == ["D#4"]


def test_a_note_the_tune_leaves_while_another_voice_holds_it_is_tied():
    score = (SCORES.parent / "lost_beams/schubert-erstarrung-bar-24.musicxml").read_bytes()
    assert not compared(score, 4)["struck again"]


@pytest.mark.parametrize("path,bars,shown", [
    ("named_signs/reichardt-fruehlingslied-endings.musicxml", (12, 16), [("12", "1", "start"), ("14", "1", "stop"), ("15", "2", "start"), ("16", "2", "discontinue")]),
    ("song_names/mendelssohn-volkslied-openscore.mxl", (21, 25), [("21", "1", "start"), ("24", "1", "stop"), ("25", "2", "start"), ("25", "2", "discontinue")])])
def test_an_excerpt_that_begins_or_ends_inside_an_ending_shows_the_part_it_has(path, bars, shown):
    for part in ET.fromstring(piano.reduce((SCORES.parent / path).read_bytes(), bars)).findall("part"):
        assert [(bar.get("number"), ending.get("number"), ending.get("type")) for bar in part.findall("measure") for ending in bar.findall("barline/ending")] == shown


def test_a_percussion_staff_on_top_does_not_take_the_key_signature_away():
    score = ET.fromstring(BEETHOVEN_9.read_bytes())
    triangle = next(part for part in score.findall("part") if part.findtext("measure/attributes/clef/sign") == "percussion")
    listed = score.find(f"part-list/score-part[@id='{triangle.get('id')}']")
    for found, of_all in ((triangle, score), (listed, score.find("part-list"))):
        of_all.remove(found)
        of_all.insert(list(of_all).index(of_all.find(found.tag)), found)
    assert not compared(ET.tostring(score), 4)["key_signature"]


def test_fermatas_written_only_in_the_bass_part_are_kept():
    assert not compared((CORPUS / "bach/bwv149.7.mxl").read_bytes(), 4)["fermatas missing"]


def test_three_voices_on_the_staves_of_one_part_keep_the_words_of_the_highest():
    data = (SCORES / "kinkel-sehnsucht-nach-griechenland-openscore.mxl").read_bytes()
    words = [[lyric.findtext("text").strip() for note in ET.fromstring(musicxml_text(found)).iterfind("part[1]/measure/note") if note.findtext("staff", "1") == "1"
              for lyric in note.findall("lyric")] for found in (data, piano.reduce(data, None))]
    assert words[0] and words[0] == words[1]


@pytest.mark.parametrize("path,kept", [("part_metres/bizet-chant-d-amour-openscore.mxl", True), (CORPUS / "monteverdi/madrigal.5.8.mxl", False),
                                       ("part_metres/debussy-le-jet-d-eau-openscore.mxl", False), (CORPUS / "verdi/laDonnaEMobile.mxl", True)])
def test_the_tune_of_a_song_keeps_all_its_words_and_no_other_piece_gets_fragments(path, kept):
    score = (SCORES.parent / path).read_bytes()
    words = lambda data: [lyric.findtext("text") for lyric in ET.fromstring(musicxml_text(data)).iterfind("part/measure/note/lyric")]
    assert words(piano.reduce(score, None)) == (words(score) if kept else [])


def test_a_note_an_octave_above_a_sung_tune_stays():
    assert sum(compared((SCORES / "munktell-si-tu-le-voulais-openscore.mxl").read_bytes(), 4)["other top"].values()) <= 1


def test_a_held_note_that_began_together_with_the_sung_tune_goes_on_after_it():
    assert not compared((SCORES / "faisst-das-mitleidige-maedel-openscore.mxl").read_bytes(), 4)["other top"]


def test_grace_notes_of_a_part_that_doubles_the_tune_stay():
    written, kept = compared((CORPUS / "haydn/opus74no1/movement3.mxl").read_bytes(), 4)["graces"]
    assert written == kept


def test_a_melody_in_the_second_voice_of_a_staff_stays_the_highest_line():
    found = compared((SCORES.parent / "later_parts/elgar-queen-marys-song-openscore.mxl").read_bytes(), 4)
    assert not {64, 65, 66, 67} & set(found["other top"])


@pytest.mark.parametrize("bars", [None, (1, 4)])
def test_a_short_opening_bar_the_print_calls_1_is_bar_1_in_the_piano_version(bars):
    from engine import from_notes
    from engine.annotate import render
    from engine.annotations import AnnotationList
    from engine.render import score_index

    notes = (Path(__file__).parent / "data/careful/mozart-k458-i-viola-enters-in-alto-clef.n1").read_text()
    score = from_notes.hand_in([notes.replace("m2 len=12", "m2 len=12 no=3")]).score
    last = score_index(score).measures[-1]
    analysis = AnnotationList(annotations=[{"type": "harmony", "at": {"measure": bar}, "label": "I"} for bar in (1, 2, 4 if bars else last.number)])
    drawn = [render(score, analysis, measures=bars, piano=piano).layouts[0].index.measures for piano in (False, True)]
    assert [(bar.name, bar.content_length) for bar in drawn[1][:4]] == [(bar.name, bar.content_length) for bar in drawn[0][:4]]


def _excerpt(name: str) -> bytes:
    return (SCORES / f"{name}-openscore.musicxml").read_bytes()


def test_a_free_right_hand_takes_low_notes_the_left_hand_cannot_reach():
    left_hand = _parse(piano.reduce(_excerpt("schubert-am-feierabend-bars-1-8"), (1, 1))).parts[1]
    heights = [ps for _, _, ps, _ in _notes(left_hand, 1)]
    assert max(heights) - min(heights) <= piano.TENTH


def test_a_short_chord_wider_than_a_tenth_loses_inner_notes_and_a_long_one_is_rolled():
    short = compared(_excerpt("schubert-am-feierabend-bars-1-8"), 4)
    assert short["missing"] and not short["rolls"] and not short["to roll"] and not short["other bass"] and not short["other top"]
    assert compared(_score("mozart-41"), 4)["rolls"]


def test_no_roll_sign_stands_on_a_chord_shorter_than_a_quarter():
    found = compared(_excerpt("schubert-halt-bars-53-54"), 4)
    assert not found["rolls"] and not found["missing"]


def test_a_reduced_score_on_two_staves_keeps_its_dots_accents_and_voices():
    found = compared(_score("haydn-104"), 4)
    in_the_score, in_the_version = found["articulations"]
    assert in_the_version == in_the_score
    right_hand = ET.fromstring(piano.reduce(_score("haydn-104"), (21, 22))).find("part")
    assert [len({note.findtext("voice") for note in bar.findall("note")}) for bar in right_hand.findall("measure")] == [2, 2]


def test_a_loudness_level_the_reader_missed_in_the_first_violin_comes_from_the_other_parts():
    score = (SCORES.parent / "mozart-quartet-k155-reading.musicxml").read_bytes()
    bars = ET.fromstring(piano.reduce(score, (1, 3))).find("part").findall("measure")
    assert [[mark.tag for marks in bar.findall("direction/direction-type/dynamics") for mark in marks] for bar in bars] == [["f", "p"], [], ["f", "p"]]


@pytest.mark.parametrize("path", ["piano/beethoven-9-iv-bars-192-193-openscore.musicxml", "words/koechlin-op-51-bars-71-74.musicxml", "words/kinkel-rette-vater-bars-8-16.musicxml"])
def test_no_sharp_flat_or_natural_is_repeated_on_its_line_in_the_bar(path):
    found = compared((SCORES.parent / path).read_bytes(), 4)
    assert not found["repeated signs"] and not found["misread"]


def test_a_sign_shown_only_on_a_grace_note_is_written_again():
    root = ET.fromstring("<part><measure><attributes><divisions>1</divisions></attributes>" + "".join(
        f"<note>{grace}<pitch><step>B</step><alter>0</alter><octave>4</octave></pitch>{'' if grace else '<duration>1</duration>'}<accidental>natural</accidental></note>"
        for grace in ("<grace/>", "", "")) + "</measure></part>")
    drop_repeated_signs(root.findall("measure"))
    assert [note.find("accidental") is not None for note in root.iter("note")] == [True, True, False]


@pytest.mark.parametrize("path", ["piano/schubert-am-feierabend-bars-1-8-openscore.musicxml", "later_parts/elgar-queen-marys-song-openscore.mxl"])
def test_a_songs_own_piano_part_stays_as_printed_where_the_voice_rests_also_with_a_hand_on_the_other_staff(path):
    found = compared((SCORES.parent / path).read_bytes(), 4)
    assert found["alone"] and not found["not as printed"] and not found["torn figures"]


def test_a_figure_of_equal_notes_stays_in_one_hand_in_nearly_every_bar():
    found = compared(_score("mozart-41"), 4)
    assert found["torn figures"].total() < 0.05 * found["figures"]


def test_the_loudness_marks_of_the_accompaniment_stay_and_stand_above_the_words():
    bar = ET.fromstring(piano.reduce(_excerpt("schumann-die-lotosblume-bars-1-2"), None)).find("part/measure")
    before_the_first_note = list(bar)[:list(bar).index(bar.find("note"))]
    assert [sign.get("placement") for sign in before_the_first_note if sign.find("direction-type/dynamics/p") is not None] == ["above"]


def test_a_tremolo_between_two_notes_stays_a_tremolo_sign():
    score = _excerpt("dvorak-op96-i-bars-1-3")
    found = compared(score, 4)
    assert not found["missing"] and not found["added"]
    bar = ET.fromstring(piano.reduce(score, None)).find("part").findall("measure")[1]
    signs = [(note.findtext("type"), note.findtext("time-modification/actual-notes"), sign.get("type"), sign.text)
             for note in bar.findall("note") for sign in note.findall("notations/ornaments/tremolo")]
    assert signs == [("half", "2", "start", "2"), ("half", "2", "stop", "2")] * 2


def test_a_tremolo_that_goes_over_to_the_other_staff_stays_in_one_hand():
    score = _excerpt("viardot-reve-de-jesus-bars-75-76")
    found = compared(score, 4)
    assert not found["missing"] and not found["added"]
    signs = [sign.get("type") for sign in ET.fromstring(piano.reduce(score, None)).findall("part/measure/note/notations/ornaments/tremolo")]
    assert signs == ["start", "stop"] * 8


def test_a_hand_that_plays_a_tremolo_gets_no_figure_out_of_its_reach():
    score = _excerpt("holmes-le-vin-bar-79")
    found = compared(score, 4)
    assert not found["wide"][1] and not found["torn figures"]
    left = ET.fromstring(piano.reduce(score, None)).findall("part")[1]
    assert [sign.get("type") for sign in left.iter("tremolo")] == ["start", "stop"] * 2 and len(left.findall("measure/note")) == 4


def test_a_repeated_note_keeps_its_sign_where_the_whole_hand_repeats_it():
    left = ET.fromstring(piano.reduce(_score("dvorak-9-2"), (46, 52))).findall("part")[1]
    signs = [(note.findtext("type"), sign.get("type"), sign.text) for note in left.findall("measure[2]/note") for sign in note.iter("tremolo")]
    assert signs == [("half", "single", "3")] * 2


def test_a_chord_note_without_a_voice_belongs_to_the_note_before_it():
    assert not compared((CORPUS / "schubert/Lindenbaum.xml").read_bytes(), 4)["added"]


def test_a_sharp_written_as_natural_and_sharp_does_not_take_the_other_sharps_away():
    assert not compared(_excerpt("lang-schmetterling-bars-36-39"), 4)["misread"]


@pytest.mark.parametrize("alter", ["nan", "x", "1e30", "1e999", "99"])
def test_a_sign_that_is_no_number_is_refused_with_a_sentence(alter):
    score = _excerpt("schubert-am-feierabend-bars-1-8").replace(b"<alter>1</alter>", f"<alter>{alter}</alter>".encode(), 1)
    with pytest.raises(piano.PianoError, match="its music could not be read"):
        piano.reduce(score, None)


@pytest.mark.parametrize("alter", ["0.5", "-0.5", "1.5"])
def test_a_quarter_tone_sign_does_not_stop_the_piano_version(alter):
    score = _excerpt("schubert-am-feierabend-bars-1-8").replace(b"<alter>1</alter>", f"<alter>{alter}</alter>".encode(), 1)
    assert f"<alter>{alter}</alter>".encode() in piano.reduce(score, None)


def test_a_quarter_tone_a_transposing_part_cannot_move_is_refused_with_a_sentence():
    half_a_step_down = b"</clef><transpose><diatonic>-1</diatonic><chromatic>-1</chromatic></transpose>"
    score = _excerpt("schubert-am-feierabend-bars-1-8").replace(b"<alter>1</alter>", b"<alter>1.5</alter>", 1).replace(b"</clef>", half_a_step_down, 1)
    with pytest.raises(piano.PianoError, match="it has quarter tones"):
        piano.reduce(score, None)


@pytest.mark.parametrize("named", [True, False])
def test_a_score_with_only_drums_is_refused_with_a_sentence(named):
    score = ET.fromstring((CORPUS / "demos/drum_sample.xml").read_bytes())
    for holder, entry in ((".//score-part", "score-instrument"), (".//score-part", "midi-instrument"), (".//note", "instrument")):
        for parent in score.findall(holder):
            for found in [] if named else parent.findall(entry):
                parent.remove(found)
    with pytest.raises(piano.PianoError, match="it has only drums"):
        piano.reduce(ET.tostring(score), None)


def test_a_bar_in_which_a_part_has_only_notes_without_a_pitch_does_not_stop_the_piano_version():
    score = ET.fromstring(_excerpt("schubert-am-feierabend-bars-1-8"))
    for note in score.findall("part")[1].findall("measure")[1].findall("note[pitch]"):
        note.remove(note.find("pitch"))
        note.insert(int(note.find("chord") is not None), ET.Element("unpitched"))
    assert len(ET.fromstring(piano.reduce(ET.tostring(score), None)).findall("part[1]/measure")) == 8


def test_parts_that_enter_one_after_another_equally_loud_need_one_loudness_mark():
    bar = ET.fromstring(piano.reduce(_excerpt("dvorak-op96-i-bars-1-3"), None)).find("part/measure")
    assert [mark.tag for marks in bar.findall("direction/direction-type/dynamics") for mark in marks] == ["pp"]


def test_a_loudness_mark_only_the_tune_has_stays_when_the_others_agree_on_the_rest():
    bar = ET.fromstring(piano.reduce(_excerpt("arriaga-quartet-2-bars-332-333"), None)).find("part").findall("measure")[1]
    assert [mark.tag for marks in bar.findall("direction/direction-type/dynamics") for mark in marks] == ["p", "f", "p", "f"]


def test_words_beside_a_loudness_mark_stay_when_the_tune_has_the_mark_alone():
    marks = ET.fromstring(piano.reduce(_excerpt("barnard-millys-faith-bars-15-16"), None)).iter("other-dynamics")
    assert [mark.text.strip() for mark in marks] == ["legato"]


def test_a_loudness_mark_written_letter_by_letter_does_not_stop_the_piano_version():
    marks = ET.fromstring(piano.reduce(_excerpt("guest-the-bonnie-wee-wife-bar-7"), None)).findall(".//dynamics/*")
    assert [mark.text or mark.tag for mark in marks] == ["s", "morz."]


def test_hidden_ornaments_do_not_stop_the_piano_version():
    assert compared(_excerpt("haydn-op76-6-bar-342"), 4)["state"] == "made"


AN_OCTAVE_LOWER = "<transpose><diatonic>0</diatonic><chromatic>0</chromatic><octave-change>-1</octave-change></transpose>"


def test_a_tablature_staff_is_read_as_it_sounds():
    root = ET.fromstring(_excerpt("dvorak-op96-i-bars-1-3"))
    cello = root.findall("part")[-1]
    cello.find(".//clef/sign").text = "TAB"
    cello.find("measure/attributes").append(ET.fromstring(AN_OCTAVE_LOWER))
    left_hand = _parse(piano.reduce(ET.tostring(root), None)).parts[1]
    assert min(ps for _, _, ps, _ in _notes(left_hand, 2)) == 41


def test_a_staff_with_notes_beside_a_tablature_staff_keeps_its_transposition():
    root = ET.fromstring(_excerpt("schubert-am-feierabend-bars-1-8"))
    accompaniment = root.findall("part")[-1]
    accompaniment.find(".//clef[@number='1']/sign").text = "TAB"
    lowest = []
    for transposition in ("", AN_OCTAVE_LOWER):
        accompaniment.find("measure/attributes").extend(ET.fromstring(f"<add>{transposition}</add>"))
        lowest.append(min(ps for _, _, ps, _ in _notes(_parse(piano.reduce(ET.tostring(root), (1, 1))).parts[1], 1)))
    assert lowest[1] == lowest[0] - 12


def test_a_piano_version_that_begins_after_a_silent_half_bar_has_the_bars_asked_for():
    from engine.annotate import render

    page = render((Path(__file__).parent / "data/rests/brahms-op48-6-silent-half-bar-openscore.mxl").read_bytes(), AnnotationList(annotations=[]), measures=(24, 28), piano=True)
    assert [measure.name for measure in page.layouts[0].index.measures] == ["24", "25", "26", "27", "28"]
