from collections import Counter
from fractions import Fraction
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

from engine import correct, notes
from engine.check_analysis import from_musicxml
from engine.export import export_musicxml
from engine.read_homr import joined_pages
from engine.render import load_toolkit, musicxml_file
from engine.score import ScoreIndex
from tests.data_files import data_files
from tests.test_read_homr import a_page, ties_of

ROOT = Path(__file__).resolve().parents[1]


def score(body, divisions=1):
    return f'''<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list><part id="P1"><measure number="1"><attributes><divisions>{divisions}</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>{body}</measure></part></score-partwise>'''.encode()


def note(pitch='C', duration=2, kind='half'):
    return f'<note><pitch><step>{pitch}</step><octave>4</octave></pitch><duration>{duration}</duration><type>{kind}</type></note>'


def index(data):
    return ScoreIndex(load_toolkit(data).getMEI())


def summary(data):
    return [(m.number, m.length, [(e.staff, e.layer, e.onset, e.duration, e.pitch, e.grace)
                                 for e in m.events if e.pitch]) for m in index(data).measures]


def timeline(data):
    result = []
    for part in ET.fromstring(musicxml_file(data)).findall('part'):
        divisions = 1
        for bar in part.findall('measure'):
            cursor = previous = Fraction(0)
            for child in bar:
                if child.tag == 'attributes':
                    divisions = int(child.findtext('divisions', str(divisions)))
                elif child.tag in {'direction', 'harmony'}:
                    result.append((part.get('id'), bar.get('number'), child.tag,
                                   cursor + Fraction(child.findtext('offset', '0')) / divisions,
                                   ET.tostring(child.find('direction-type') if child.tag == 'direction' else child.find('root'))))
                elif child.tag in {'backup', 'forward'}:
                    cursor += Fraction(child.findtext('duration')) / divisions * (-1 if child.tag == 'backup' else 1)
                elif child.tag == 'note':
                    chord = child.find('chord') is not None
                    onset = previous if chord else cursor
                    if child.find('grace') is not None:
                        result.append((part.get('id'), bar.get('number'), 'grace', onset,
                                       child.findtext('pitch/step'), child.findtext('pitch/alter', '0'),
                                       child.findtext('pitch/octave'), chord))
                    elif not chord:
                        previous = cursor
                        cursor += Fraction(child.findtext('duration', '0')) / divisions
    return result


def test_retained_direction_and_harmony_onsets():
    original = score(note() + '<direction><direction-type><words>middle</words></direction-type></direction>'
                     + '<harmony><root><root-step>C</root-step></root><kind>major</kind><offset>1</offset></harmony>' + note('D'))
    text = correct.bars_from_musicxml(original, 1)
    for corrected in [text, text.replace('C4', 'E4')]:
        result = correct.replace_bars(original, corrected)
        assert timeline(result) == timeline(original)
    assert summary(correct.replace_bars(original, text)) == summary(original)


def test_sequential_graces_and_grace_chord():
    grace = '<note><grace/>{}<pitch><step>{}</step><octave>4</octave></pitch><type>eighth</type></note>'
    original = score(grace.format('', 'D') + grace.format('', 'E') + grace.format('<chord/>', 'G') + note('C', 4, 'whole'))
    text = correct.bars_from_musicxml(original, 1)
    assert 'gD4 gE4+G4' in text
    assert notes.encode(notes.decode(text)) == text
    for corrected in [text, text.replace('C4', 'F4')]:
        result = correct.replace_bars(original, corrected)
        assert timeline(result) == timeline(original)


def test_export_mid_bar_divisions():
    original = score(note() + '<attributes><divisions>2</divisions></attributes><note><rest/><duration>4</duration><type>half</type></note>')
    result = export_musicxml(original, {'annotations': [{'type': 'harmony', 'at': {'measure': 1, 'beat': 4}, 'label': 'V'}]})
    assert from_musicxml(result, default_key='C')[0].beat == 4
    assert timeline(result)[0][3] == 3


def test_complex_rest_and_pitched_duration():
    original = (ROOT / 'spike/omr/truth/mozart-k545-1.mxl').read_bytes()
    text = correct.bars_from_musicxml(original, 31)
    assert '10 r' in text
    assert summary(correct.replace_bars(original, text)) == summary(original)
    changed = correct.replace_bars(original, text.replace("G4", "A4"))
    assert index(changed).measure(31).events[0].pitch == "A4"
    original = score(note('C', 16, 'whole'), divisions=4)
    text = 'N1 div=4 ts=4/4 ks=0\nm1 len=16\n1.1: 5 r 11 C4'
    result = correct.replace_bars(original, text)
    bar = index(result).measure(1)
    assert sum(e.duration for e in bar.events) == 4
    assert sum(e.duration for e in bar.events if e.pitch) == Fraction(11, 4)
    assert any(e.tied for e in bar.events)


def test_tie_cannot_cross_rest_or_different_attack():
    original = score(note('C', 4, 'whole'))
    for body in ['1 C4~ r C4 r', '1 C4~ D4 C4 r']:
        result = correct.replace_bars(original, 'N1 div=1 ts=4/4 ks=0\nm1 len=4\n1.1: ' + body)
        assert ET.fromstring(result).find('.//tie') is None


def test_a_bar_is_corrected_in_a_score_that_changes_its_time_unit():
    original = score(note() + '<attributes><divisions>2</divisions></attributes>' + note('D', 4))
    root = ET.fromstring(original)
    ET.SubElement(root.find('part'), 'measure', number='2').extend(ET.fromstring('<body>' + note('E', 8, 'whole') + '</body>'))
    corrected = index(correct.replace_bars(ET.tostring(root), 'N1 div=2 ts=4/4 ks=0\nm2 len=8\n1.1: 8 F4'))
    assert [(event.pitch, event.onset, event.duration) for measure in corrected.measures for event in measure.events] == [
        ('C4', 0, 2), ('D4', 2, 2), ('F4', 0, 4)]


FILES = sorted((ROOT / 'spike/omr/truth').glob('*.mxl')) + data_files('*.mxl')
STRIDE = {'chopin_ballade_op23_pdmx.mxl': 10}


@pytest.mark.parametrize('path', FILES, ids=lambda p: p.name)
def test_real_bars_round_trip(path):
    original = path.read_bytes()
    before = summary(original)
    retained = timeline(original)
    part = ET.fromstring(musicxml_file(original)).find("part").get("id")
    bars = index(original).measures[::STRIDE.get(path.name, 1)]
    accepted, rejected = 0, Counter()
    for bar in bars:
        try:
            text = correct.bars_from_musicxml(original, bar.number, part=part)
            result = correct.replace_bars(original, text, part=part)
        except correct.CorrectionError as error:
            rejected[str(error)] += 1
        else:
            accepted += 1
            assert summary(result) == before
            assert timeline(result) == retained
    print(f'ROUNDTRIP {path.name}: accepted={accepted}, rejected={sum(rejected.values())}, reasons={dict(rejected)}')
    expected = {
        'bach-269.mxl': (22, 0, ''),
        'bach-chorale-8.mxl': (20, 0, ''),
        'chopin-prelude-4.mxl': (26, 0, ''),
        'mozart-k545-1.mxl': (73, 0, ''),
        'chopin_nocturne_op9_no2.mxl': (38, 0, ''),
        'chopin_nocturne_op9_no2_pdmx.mxl': (35, 0, ''),
        'chopin_prelude_op28_no4_audiveris.mxl': (26, 0, ''),
        'chopin_ballade_op23_pdmx.mxl': (27, 0, ''),
        'ravel-oiseaux-tristes-scan-verovio-crashed-beam-setting0.mxl': (40, 0, ''),
    }
    passed, failed, reason = expected[path.name]
    assert (accepted, sum(rejected.values())) == (passed, failed)
    assert all(reason in message for message in rejected)
    assert accepted + sum(rejected.values()) == len(bars)


@pytest.mark.parametrize('number', [30, 31, 35, 36])
def test_real_octave_span_edit(number):
    original = (ROOT / 'tests/data/chopin_nocturne_op9_no2.mxl').read_bytes()
    text = correct.bars_from_musicxml(original, number)
    pitch = next(e.pitch for e in notes.decode(text).measure(number).events if e.pitch)
    changed_pitch = 'D' + pitch[-1]
    result = correct.replace_bars(original, text.replace(pitch, changed_pitch))
    expected = notes.decode(text.replace(pitch, changed_pitch)).measure(number)
    def pitched(bar):
        return [(e.staff, e.layer, e.onset, e.duration, e.pitch, e.grace) for e in bar.events if e.pitch]
    assert pitched(index(result).measure(number)) == pitched(expected)
    assert timeline(result) == timeline(original)
    assert [ET.tostring(e) for e in ET.fromstring(result).iter('octave-shift')] == [
        ET.tostring(e) for e in ET.fromstring(musicxml_file(original)).iter('octave-shift')]


@pytest.mark.parametrize('kind,size', [('down', '8'), ('up', '8'), ('down', '15')])
def test_octave_shift_within_note_and_across_bars(kind, size):
    start = f'<direction><direction-type><octave-shift type="{kind}" size="{size}"/></direction-type><offset>1</offset></direction>'
    stop = '<direction><direction-type><octave-shift type="stop" size="' + size + '"/></direction-type><offset>2</offset></direction>'
    original = score(start + note('C', 4, 'whole'))
    root = ET.fromstring(original)
    second = ET.SubElement(root.find('part'), 'measure', number='2')
    second.extend(ET.fromstring('<body>' + stop + note('D', 4, 'whole') + '</body>'))
    original = ET.tostring(root)
    text = correct.bars_from_musicxml(original, 1, 2)
    assert 'C4' in text and 'D4' in text
    result = correct.replace_bars(original, text.replace('C4', 'E4').replace('D4', 'F4'))
    assert [e.pitch for m in index(result).measures for e in m.events if e.pitch] == ['E4', 'F4']
    assert timeline(result) == timeline(original)


def test_real_split_bar_edit_and_range_after_split():
    original = (ROOT / 'spike/omr/truth/bach-269.mxl').read_bytes()
    text = correct.bars_from_musicxml(original, 7, part='P1')
    assert 'm7 len=6' in text and '4 G4 2 B4' in text
    result = correct.replace_bars(original, text.replace('B4', 'C5'), part='P1')
    root = ET.fromstring(result)
    assert root.find("part/measure[@number='7']/note/pitch/step").text == 'G'
    assert root.find("part/measure[@number='7a']/note/pitch/step").text == 'C'
    assert root.find("part/measure[@number='7a']/note/pitch/octave").text == '5'
    assert [(e.onset, e.pitch) for e in index(result).measure(7).events if e.staff == 1 and e.pitch] == [
        (Fraction(0), 'G4'), (Fraction(2), 'C5')]
    assert timeline(result) == timeline(original)
    assert [m.number for m in notes.decode(correct.bars_from_musicxml(original, 8, 15, part='P1')).measures] == list(range(8, 16))
    sustained = correct.replace_bars(original, text.replace('4 G4 2 B4', '6 C5'), part='P1')
    assert [(e.onset, e.duration, e.pitch, e.tied) for e in index(sustained).measure(7).events if e.staff == 1 and e.pitch] == [
        (Fraction(0), Fraction(2), 'C5', True), (Fraction(2), Fraction(1), 'C5', False)]
    for before, after in zip(ET.fromstring(musicxml_file(original)).findall('part'), root.findall('part')):
        if before.get('id') != 'P1':
            assert ET.tostring(before) == ET.tostring(after)
    for before, after in zip(ET.fromstring(musicxml_file(original)).findall('part/measure'), root.findall('part/measure')):
        assert [ET.tostring(e) for e in before.findall('barline')] == [ET.tostring(e) for e in after.findall('barline')]


def test_renumbered_xml_addresses():
    root = ET.fromstring(score(note('C', 4, 'whole')))
    first = root.find('part/measure')
    first.set('number', '5')
    second = ET.SubElement(root.find('part'), 'measure', number='5')
    second.extend(ET.fromstring('<body>' + note('D', 4, 'whole') + '</body>'))
    original = ET.tostring(root)
    assert index(original).renumbered
    text = correct.bars_from_musicxml(original, 2)
    result = correct.replace_bars(original, text.replace('D4', 'F4'))
    assert [e.pitch for m in index(result).measures for e in m.events if e.pitch] == ['C4', 'F4']
    assert [m.get('number') for m in ET.fromstring(result).findall('part/measure')] == ['5', '5']


def bars(*bodies, attributes='<time><beats>4</beats><beat-type>4</beat-type></time>'):
    measures = ''.join(f'<measure number="{n}">' + (f'<attributes><divisions>1</divisions>{attributes}<clef><sign>G</sign><line>2</line></clef></attributes>' if n == 1 else '') + body + '</measure>'
                       for n, body in enumerate(bodies, 1))
    return f'<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list><part id="P1">{measures}</part></score-partwise>'.encode()


def tied(pitch, octave, duration, kind, tie):
    return (f'<note><pitch><step>{pitch}</step><octave>{octave}</octave></pitch><duration>{duration}</duration><tie type="{tie}"/>'
            f'<type>{kind}</type><notations><tied type="{tie}"/></notations></note>')


def test_a_corrected_clef_is_written_when_another_one_is_in_force_whatever_the_order_in_the_file():
    def clef(sign, line):
        return f'<attributes><clef><sign>{sign}</sign><line>{line}</line></clef></attributes>'

    half_way_to_bass = (note('C', 2) + clef('F', 4) + note('D', 2) + '<backup><duration>4</duration></backup>'
                        + clef('G', 2) + note('E', 4, 'whole').replace('<type>', '<voice>2</voice><type>'))
    result = correct.replace_bars(bars(half_way_to_bass, note('C', 4, 'whole')), 'N1 div=1 ts=4/4 ks=0\nm2 len=4\n1.1: clef=G 4 D4')
    assert ET.fromstring(result).findtext('part/measure[2]/attributes/clef/sign') == 'G'


def test_ties_across_a_corrected_bar_stay_while_the_notes_still_match():
    original = bars(note('C', 1, 'quarter') + note('D', 1, 'quarter') + note('E', 1, 'quarter') + tied('G', 4, 1, 'quarter', 'start'),
                    tied('G', 4, 1, 'quarter', 'stop') + note('A', 1, 'quarter') + note('B', 2, 'half'),
                    note('C', 4, 'whole'))

    def ties(result):
        return [(m.number, e.pitch) for m in index(result).measures for e in m.events if e.tied]

    out_of_bar = correct.replace_bars(original, correct.bars_from_musicxml(original, 1).replace('D4', 'F4'))
    into_bar = correct.replace_bars(original, correct.bars_from_musicxml(original, 2).replace('A4', 'F4'))
    assert ties(out_of_bar) == ties(into_bar) == [(1, 'G4')]
    changed_end = correct.replace_bars(original, correct.bars_from_musicxml(original, 1).replace('G4~', 'F4~'))
    changed_start = correct.replace_bars(original, 'N1 div=1 ts=4/4 ks=0\nm2 len=4\n1.1: 1 A4 A4 2 B4')
    for result in (changed_end, changed_start):
        assert ties(result) == []
        assert ET.fromstring(result).find('.//tie') is None and ET.fromstring(result).find('.//tied') is None


def test_correction_of_a_score_without_a_time_signature():
    original = bars(''.join(note(p, 1, 'quarter') for p in 'CDEG'), note('G', 4, 'whole'), attributes='')
    assert correct.bars_from_musicxml(original, 1).startswith('N1 div=1 ts= ks=0')
    result = correct.replace_bars(original, 'N1 div=2 ts= ks=0\nm1 len=8\n1.1: 1 C4 D4 E4 F4 4 G4')
    assert [e.pitch for e in index(result).measure(1).events] == ['C4', 'D4', 'E4', 'F4', 'G4']
    assert ET.fromstring(result).find('.//beam') is not None


def test_a_pitch_fix_keeps_odd_lengths_the_reading_already_had():
    reading = (Path(__file__).parent / "data/mozart-k545-1-simulated-scan-reading.musicxml").read_bytes()
    bar = correct.bars_from_musicxml(reading, 55)
    assert "43 r 36 A3" in bar
    corrected = correct.replace_bars(reading, bar.replace("43 r 36 A3", "43 r 36 B3"))
    assert "B3" in correct.bars_from_musicxml(corrected, 55)


@pytest.mark.parametrize('page, bar, printed, corrected, tie', [
    ('medtner-op35-3-p4', 5, '1.1: 4 Ab5', '1.1: 4 F5', ('G5', (5, 1.5, '1'), (5, 2, '2'))),
    ('medtner-op35-3-p4', 6, '1.1: 4 Ab4', '1.1: 4 F4', ('G4', (6, 1.5, '1'), (6, 2, '2'))),
    ('medtner-op35-3-p4', 7, '1.1: 4 Bb4', '1.1: 4 G4', ('A4', (7, 1.5, '1'), (7, 2, '2'))),
    ('medtner-op26-4-p3', 12, '1.1: 6 E4', '1.1: 6 F4', ('A5', (12, .25, '4'), (12, .5, '3'))),
    ('medtner-op35-3-p4', 5, '4 G5 12 r', '4 G5 12 r\n1.4: 16 r 4 G5 12 r', ('G5', (5, 1.5, '1'), (5, 2, '2'))),
    ('medtner-op35-3-p4', 5, '1.1: 4 Ab5', '1.1: 4 Eb5', ('E-15', (4, 3.5, '1'), (5, 0, '2')))])
def test_a_correction_leaves_both_ends_of_a_tie_where_they_were(page, bar, printed, corrected, tie):
    original = joined_pages([a_page(page)])
    lines = correct.bars_from_musicxml(original, bar)
    assert printed in lines
    ties = ties_of(correct.replace_bars(original, lines.replace(printed, corrected)))
    assert ties == ties_of(original) and tie in ties


def test_a_tie_whose_end_was_corrected_away_ends_in_the_voice_that_now_holds_the_note():
    original = joined_pages([a_page('medtner-op35-3-p4')])
    lines = correct.bars_from_musicxml(original, 5).replace('4 G5 12 r', '4 F5 12 r\n1.4: 16 r 4 G5 12 r')
    assert ('G5', (5, 1.5, '1'), (5, 2, '1004')) in ties_of(correct.replace_bars(original, lines))
