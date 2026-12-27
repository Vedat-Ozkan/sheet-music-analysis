import asyncio
import base64
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from engine import correct
from engine.read_pdf import problem_spots, shaded_bars
from engine.render import load_toolkit
from engine.score import ScoreIndex
from server import app

ROOT = Path(__file__).parent.parent
READING = ROOT / 'tests/data/chopin_prelude_op28_no4_reading.musicxml'


def replacement():
    lines = correct.bars_from_musicxml(READING.read_bytes(), 18).splitlines()
    return '\n'.join(lines[:2] + ['1.1: 12 D5 C5 8 E5 E4 A4 36 F#4 12 A4']
                     + [line for line in lines if line.startswith('2.')])


def check_correction(after):
    before = READING.read_bytes()
    review = correct.review_correction(before, after)
    assert review.changed_bars == [18]
    assert 'three eighth notes are now a triplet' in review.notes[18]
    old = ScoreIndex(load_toolkit(before).getMEI())
    new = ScoreIndex(load_toolkit(after).getMEI())
    signature = lambda bar: [(e.staff, e.onset, e.duration, e.pitch) for e in bar.events]
    assert [signature(m) for m in old.measures if m.number != 18] == [
        signature(m) for m in new.measures if m.number != 18]


def test_replacing_the_bars_of_a_line_read_without_its_key_signature_takes_their_shading_away(tmp_path, monkeypatch):
    monkeypatch.setattr(app, 'store', app.LocalStore(tmp_path))
    score = (ROOT / 'tests/data/mozart-quartet-k155-reading.musicxml').read_bytes()
    app.store.put('scores/QUARTET', score)
    app.store.put(app.shaded_key('QUARTET'), json.dumps(shaded_bars(score, problem_spots(score)[0])).encode())

    def corrected(score_id, bar):
        text = correct.bars_from_musicxml(app.store.get(f'scores/{score_id}'), bar, part='P4')
        sharpened = re.sub(r'\b([FC])(\d)', r'\1#\2', text)
        assert sharpened != text
        result = asyncio.run(app.mcp.call_tool('correct_bars', {'score_id': score_id, 'replacement_bars': sharpened, 'part': 'P4'}))
        assert not result.is_error, result.content
        return result.structured_content['score_id']

    lost_key, uneven = set(range(7, 13)), set(problem_spots(score)[0])
    assert set(asyncio.run(app.shaded_bars('QUARTET'))) >= lost_key
    once = corrected('QUARTET', 10)
    assert set(asyncio.run(app.shaded_bars(once))) & lost_key == lost_key - ({10} - uneven)
    twice = corrected(once, 11)
    assert set(asyncio.run(app.shaded_bars(twice))) & lost_key == lost_key - ({10, 11} - uneven)


def test_server_correct_real_triplet_and_draft_score_loading(tmp_path, monkeypatch):
    monkeypatch.setattr(app, 'store', app.LocalStore(tmp_path))
    app.store.put('scores/READ18', READING.read_bytes())
    result = asyncio.run(app.mcp.call_tool('correct_bars', {
        'score_id': 'READ18', 'replacement_bars': replacement()}))
    assert not result.is_error
    data = result.structured_content
    assert data['score_id'] != 'READ18'
    assert data['changed_bars'] == [18]
    assert 'three eighth notes are now a triplet' in data['notes']['18']
    assert len(data['image_urls']) == 1
    png = app.store.get('files/' + data['image_urls'][0].rsplit('/', 1)[1])
    assert png.startswith(b'\x89PNG')
    images = [item for item in result.content if item.type == 'image']
    assert len(images) == 1
    assert base64.b64decode(images[0].data).startswith(b'\x89PNG')
    text = next(item.text for item in result.content if item.type == 'text')
    assert 'the previous one, READ18, is unchanged' in text
    assert 'Question for the user: do the redrawn bars match their copy?' in text
    tools = asyncio.run(app.mcp.list_tools())
    description = next(tool.description for tool in tools if tool.name == 'correct_bars')
    assert 'read_pdf flagged' in description
    assert 'you can see is misread' in description
    assert 'confident' in description
    assert 'The original score_id stays unchanged.' in description
    assert 'presented as its suggestion' in app.INSTRUCTIONS and 'the old one stays in use after a no' in app.INSTRUCTIONS
    after, given = asyncio.run(app.resolve_score(None, data['score_id']))
    assert given == 'score_id'
    check_correction(after)
    assert app.store.get('scores/READ18') == READING.read_bytes()
    assert app.store.get(f"scores/{data['score_id']}.draft.json") is None
    counts = json.loads(next((tmp_path / 'usage').glob('*.json')).read_text())
    assert counts['render'] == 1
    assert counts['draft'] == 1


@pytest.mark.parametrize('bad, message', [
    ('', 'N1 div='),
    (None, 'voice 1.1 adds up to 7/2; expected 4 quarter notes'),
    ('N1 div=24 ts=2/2 ks=1s\nm18 len=96 ts=400/400\n1.1: 96 D5\n2.1: 96 r', 'A time signature looks like ts=3/4, not ts=400/400'),
    ('N1 div=24 ts=2/2 ks=1s\nm18 len=four\n1.1: 96 D5\n2.1: 96 r', "a bar line looks like 'm3 len=96', not 'm18 len=four'"),
])
def test_server_correct_invalid_bars_are_actionable(tmp_path, monkeypatch, bad, message):
    monkeypatch.setattr(app, 'store', app.LocalStore(tmp_path))
    app.store.put('scores/READ18', READING.read_bytes())
    text = replacement().replace('36 F#4', '24 F#4') if bad is None else bad
    result = asyncio.run(app.mcp.call_tool('correct_bars', {
        'score_id': 'READ18', 'replacement_bars': text}))
    assert result.is_error
    assert message in result.content[0].text
    assert [p.name for p in (tmp_path / 'scores').iterdir()] == ['READ18']
    assert not (tmp_path / 'files').exists()


def test_server_correct_disjoint_bars_and_no_change(tmp_path, monkeypatch):
    monkeypatch.setattr(app, 'store', app.LocalStore(tmp_path))
    before = READING.read_bytes()
    app.store.put('scores/READ18', before)
    bar2 = correct.bars_from_musicxml(before, 2).replace('B4', 'A4')
    text = bar2 + '\n' + '\n'.join(replacement().splitlines()[1:])
    result = asyncio.run(app.mcp.call_tool('correct_bars', {
        'score_id': 'READ18', 'replacement_bars': text}))
    assert not result.is_error
    data = result.structured_content
    assert data['changed_bars'] == [2, 18]
    assert len(data['image_urls']) == 2
    assert len([item for item in result.content if item.type == 'image']) == 2
    after, _ = asyncio.run(app.resolve_score(None, data['score_id']))
    assert correct.review_correction(before, after).changed_bars == [2, 18]
    stored = sorted(p.name for p in (tmp_path / 'scores').iterdir())
    unchanged = asyncio.run(app.mcp.call_tool('correct_bars', {
        'score_id': data['score_id'], 'replacement_bars': text}))
    assert not unchanged.is_error
    assert unchanged.structured_content['changed_bars'] == []
    assert unchanged.structured_content['image_urls'] == []
    assert f"score_id {data['score_id']} stays the one to use" in unchanged.content[0].text
    assert sorted(p.name for p in (tmp_path / 'scores').iterdir()) == stored


def test_server_correct_missing_score_and_render_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(app, 'store', app.LocalStore(tmp_path))
    result = asyncio.run(app.mcp.call_tool('correct_bars', {
        'score_id': 'MISSING', 'replacement_bars': replacement()}))
    assert result.is_error
    assert "No score has that id" in result.content[0].text
    assert not (tmp_path / 'usage').exists()
    app.store.put('scores/READ18', READING.read_bytes())
    asyncio.run(app.take('render', 'other'))
    usage = next((tmp_path / 'usage').glob('*.json'))
    usage.write_text(json.dumps({'render': app.DAILY_LIMITS['render']}))
    limited = asyncio.run(app.mcp.call_tool('correct_bars', {
        'score_id': 'READ18', 'replacement_bars': replacement()}))
    assert limited.is_error
    assert limited.content[0].text == app.with_reset(app.LIMIT_MESSAGE)
    assert [p.name for p in (tmp_path / 'scores').iterdir()] == ['READ18']
    assert not (tmp_path / 'files').exists()


@pytest.mark.parametrize('text, message', [
    ('', 'N1 div='),
    ('N1 ts=2/2 ks=1s\nm18 len=96\n1.1: 96 D5', 'N1 div='),
    ('N1 div=bad ts=2/2 ks=1s\nm18 len=96\n1.1: 96 D5', 'N1 div='),
    ('N1 div=24 ts=4/0 ks=0\nm18 len=96\n1.1: 96 D5\n2.1: 96 r', 'looks like ts=3/4'),
])
def test_malformed_correction_has_actionable_error(text, message):
    with pytest.raises(correct.CorrectionError, match=message):
        correct.replace_bars(READING.read_bytes(), text)


KINKEL = ROOT / 'tests/data/awkward/kinkel-op8-5-trennung-reading.musicxml'
KINKEL_BAR = 'N1 div=2 ts=4/4 ks=4f\nm10 len=8\n1.1: 8 C5'


def call(tmp_path, monkeypatch, score, **arguments):
    monkeypatch.setattr(app, 'store', app.LocalStore(tmp_path))
    app.store.put('scores/SCORE1', score)
    return asyncio.run(app.mcp.call_tool('correct_bars', {'score_id': 'SCORE1', **arguments}))


@pytest.mark.parametrize('part, message', [
    (None, 'P1 Voice, P2 Piano'),
    ('Harp', 'P1 Voice, P2 Piano'),
])
def test_server_correct_multipart_error_lists_parts(tmp_path, monkeypatch, part, message):
    result = call(tmp_path, monkeypatch, KINKEL.read_bytes(), replacement_bars=KINKEL_BAR, part=part)
    assert result.is_error
    assert message in result.content[0].text


@pytest.mark.parametrize('header', ['N1 ts=2/2 ks=1s', 'N1 div=24 ts=4/0 ks=0', 'N1 div=24 ks=1s', 'N1 div=24 2/2 ks=1s', 'N1 div=24 ts=2/2 ks=1'])
def test_server_takes_what_the_first_line_leaves_out_from_the_score(tmp_path, monkeypatch, header):
    result = call(tmp_path, monkeypatch, READING.read_bytes(), replacement_bars=f'{header}\nm18 len=96\n1.1: 96 D5\n2.1: 96 r')
    assert not result.is_error, result.content[0].text
    assert result.structured_content['changed_bars'] == [18]


@pytest.mark.parametrize('part', ['P1', 'voice'])
def test_server_correct_multipart_by_id_or_name(tmp_path, monkeypatch, part):
    result = call(tmp_path, monkeypatch, KINKEL.read_bytes(), replacement_bars=KINKEL_BAR, part=part)
    assert not result.is_error, result.content[0].text
    assert result.structured_content['changed_bars'] == [10]


@pytest.mark.parametrize('text, message', [
    ('N1 div=24 ts=4/4 ks=0\n1.1: 96 D5', "Line 2: a voice line needs a bar line like 'm3 len=96' before it"),
    ('N1 div=24 ts=4/4 ks=0\nm18\n1.1: 96 D5', "bar line 'm18' needs len="),
    ('N1 div=24 ts=4/4 ks=0\nm18 len=96\n1.1 96 r', "Line 3: expected 'staff.voice: tokens', e.g. '1.1: 24 C4'"),
])
def test_server_correct_malformed_lines_say_what_to_fix(tmp_path, monkeypatch, text, message):
    result = call(tmp_path, monkeypatch, READING.read_bytes(), replacement_bars=text)
    assert result.is_error
    assert message in result.content[0].text
def test_server_correct_invalid_bars_count_as_a_draft_and_draw_nothing(tmp_path, monkeypatch):
    result = call(tmp_path, monkeypatch, READING.read_bytes(),
                  replacement_bars=replacement().replace('36 F#4', '24 F#4'))
    assert result.is_error
    counts = json.loads(next((tmp_path / 'usage').glob('*.json')).read_text())
    assert counts['draft'] == 1 and 'render' not in counts


def test_review_note_names_the_staff():
    before = READING.read_bytes()
    bars = correct.bars_from_musicxml(before, 18).splitlines()
    text = '\n'.join(bars[:2] + ['1.1: 96 D5'] + [line for line in bars if line.startswith('2.')])
    after = correct.replace_bars(before, text)
    note = correct.review_correction(before, after).notes[18]
    assert 'note groups on staff 1 changed' in note


def test_review_is_trimmed_to_the_music_and_backs_only_the_changed_notes():
    from PIL import Image
    import io
    before = READING.read_bytes()
    after = correct.replace_bars(before, replacement())
    review = correct.review_correction(before, after)
    svg = review.engravings[0].svgs[0]
    assert svg.count('fill="#FDD478"') == 3
    image = Image.open(io.BytesIO(review.engravings[0].png()))
    assert image.width < 700


def test_server_correct_leaves_a_voice_longer_than_the_bar_alone(tmp_path, monkeypatch):
    score = (ROOT / 'tests/data/correct_voice_longer_than_bar.musicxml').read_bytes()
    handed_out = correct.bars_from_musicxml(score, 6, part='P2')
    result = call(tmp_path, monkeypatch, score, replacement_bars=handed_out.replace('1.2: 4 r 3 D#4 1 E4', '1.2: 4 r 3 D#4 1 F4'), part='P2')
    assert not result.is_error, result.content[0].text
    assert result.structured_content['changed_bars'] == [6]


def test_a_latin1_score_without_an_encoding_line_is_corrected_with_its_title_kept(tmp_path, monkeypatch):
    latin = ROOT / 'tests/data/check_analysis/musescore-roman-latin1.musicxml'
    monkeypatch.setattr(app, 'store', app.LocalStore(tmp_path))
    app.store.put('scores/LATIN', latin.read_bytes())
    bars = correct.bars_from_musicxml(latin.read_bytes(), 1, 1)
    assert '1.1: 4 G4' in bars
    result = asyncio.run(app.mcp.call_tool('correct_bars', {
        'score_id': 'LATIN', 'replacement_bars': bars.replace('1.1: 4 G4', '1.1: 4 A4')}))
    assert not result.is_error, result.content[0].text
    assert result.structured_content['changed_bars'] == [1]
    corrected = app.store.get(f"scores/{result.structured_content['score_id']}")
    assert "Pièce à l'étude" in corrected.decode('utf-8')


def test_a_transposing_part_is_refused_as_not_correctable_and_not_as_bars_that_do_not_fit(tmp_path, monkeypatch):
    monkeypatch.setattr(app, 'store', app.LocalStore(tmp_path))
    app.store.put('scores/SYMPHONY', (ROOT / 'tests/data/piano/mozart-41.mxl').read_bytes())
    result = asyncio.run(app.mcp.call_tool('correct_bars', {
        'score_id': 'SYMPHONY', 'part': 'P6', 'replacement_bars': 'N1 div=1 ts=4/4 ks=0\nm1 len=4\n1.1: 4 C5'}))
    assert result.is_error
    assert result.content[0].text == ('This score cannot be corrected here: corrections of parts written for a transposing '
                                      'instrument are not supported yet. score_id SYMPHONY is unchanged.')


def test_a_correction_is_refused_where_the_parts_cannot_be_lined_up(tmp_path, monkeypatch):
    monkeypatch.setattr(app, 'store', app.LocalStore(tmp_path))
    root = ET.fromstring((ROOT / 'tests/data/pdf_warnings/schubert_die_stadt_audiveris.musicxml').read_bytes())
    root.find('part').findall('measure')[8].set('number', 'unknown')
    app.store.put('scores/STADT', ET.tostring(root))
    result = asyncio.run(app.mcp.call_tool('correct_bars', {
        'score_id': 'STADT', 'part': 'P2', 'replacement_bars': 'N1 div=1 ts=3/4 ks=3f\nm3 len=3\n1.1: 3 r\n2.1: 3 r'}))
    assert result.is_error
    assert result.content[0].text == ('This score cannot be corrected here: its parts do not all have the same number of bars '
                                      '(part P1 has 39, part P2 has 40). score_id STADT is unchanged.')


def test_server_writes_notes_into_a_bar_the_reading_left_out(tmp_path, monkeypatch):
    monkeypatch.setattr(app, 'store', app.LocalStore(tmp_path))
    app.store.put('scores/STADT', (ROOT / 'tests/data/pdf_warnings/schubert_die_stadt_audiveris.musicxml').read_bytes())
    result = asyncio.run(app.mcp.call_tool('correct_bars', {
        'score_id': 'STADT', 'part': 'P1', 'replacement_bars': 'N1 div=1 ts=3/4 ks=3f\nm1 len=3\n1.1: 1 C5 1 D5 1 Eb5'}))
    assert not result.is_error, result.content[0].text


def test_server_corrects_a_bar_whose_first_line_names_no_key(tmp_path, monkeypatch):
    monkeypatch.setattr(app, 'store', app.LocalStore(tmp_path))
    app.store.put('scores/READ18', READING.read_bytes())
    bar = correct.bars_from_musicxml(READING.read_bytes(), 18)
    result = asyncio.run(app.mcp.call_tool('correct_bars', {'score_id': 'READ18', 'replacement_bars': bar.replace(' ks=1s', '', 1)}))
    text = next(item.text for item in result.content if item.type == 'text')
    assert ' ks=1s' in bar and text == 'No bars changed: the replacement matches the score, so score_id READ18 stays the one to use.'


def test_bars_sent_back_as_the_server_handed_them_out_bring_no_note_about_their_pedal_marks(tmp_path, monkeypatch):
    monkeypatch.setattr(app, 'store', app.LocalStore(tmp_path))
    score = READING.read_bytes()
    app.store.put('scores/READ18', score)
    _, _, handed_out = correct.bars_to_edit(score, ['2'])

    def corrected(text):
        result = asyncio.run(app.mcp.call_tool('correct_bars', {'score_id': 'READ18', 'replacement_bars': text}))
        return next(item.text for item in result.content if item.type == 'text')

    assert 'x: Pd@0' in handed_out
    assert corrected(handed_out) == 'No bars changed: the replacement matches the score, so score_id READ18 stays the one to use.'
    assert 'Not changed by this correction: the x: line of bar 2' in corrected(handed_out.replace('x: Pd@0', 'x: Pd@0 ff@0'))


def test_server_corrects_a_time_signature_and_names_what_it_left_out(tmp_path, monkeypatch):
    monkeypatch.setattr(app, 'store', app.LocalStore(tmp_path))
    app.store.put('scores/READ18', READING.read_bytes())
    bar = correct.bars_from_musicxml(READING.read_bytes(), 18)

    def corrected(text):
        result = asyncio.run(app.mcp.call_tool('correct_bars', {'score_id': 'READ18', 'replacement_bars': text}))
        return result.structured_content, next(item.text for item in result.content if item.type == 'text')

    data, text = corrected(bar.replace('m18 len=96', 'm18 len=96 ts=4/4'))
    after = ScoreIndex(load_toolkit(app.store.get(f"scores/{data['score_id']}")).getMEI())
    assert [after.bar(name).meter for name in ('17', '18', '24')] == ['2/2', '4/4', '4/4']
    assert 'the time signature is now 4/4, up to bar 24' in text and len(data['image_urls']) == 1
    data, text = corrected(bar.replace('ts=2/2', 'ts=4/4'))
    assert data['score_id'] == 'READ18' and 'Not changed by this correction: ts=4/4 in the first line' in text


def test_a_draft_says_how_long_a_beat_is_in_each_time_signature():
    bars = correct.bars_from_musicxml(READING.read_bytes(), 18).replace('m18 len=96', 'm18 len=96 ts=4/4')
    after = correct.replace_bars(READING.read_bytes(), bars)
    assert 'One beat = 2 quarter notes in 2/2 and 1 in 4/4.' in app.draft_text(app.jobs.draft(after, 'MIXED', None))
    assert 'One beat = 1 quarter note in 4/4.' in app.draft_text(app.jobs.draft(after, 'MIXED', ('18', '24')))
    assert app.beats_in_words({'': 1, '3/4': 1}) == '1 quarter note in the bars without a time signature and 1 in 3/4'
    assert app.beats_in_words({'': 1}) == '1 quarter note'
    assert 'One beat = 2 quarter notes in 2/2.' in app.draft_text(app.jobs.draft(after, 'MIXED', ('1', '4')))


@pytest.mark.parametrize('name, bar, printed, corrected', [
    ('mozart-k545-1-simulated-scan-reading.musicxml', 9, '12 D4 ', '12 E4 '),
    ('mozart-k545-1-simulated-scan-reading.musicxml', 2, '36 B4 ', '36 C5 '),
    ('homr/dvorak-op8-1-p1.musicxml', 0, 'G#4+G#3', 'F#4+F#3'),
    ('homr/dvorak-op8-1-p1.musicxml', 10, '2 Ab5', '2 Gb5'),
    ('chopin_prelude_op28_no4_reading.musicxml', 23, '48 E4', '48 F#4'),
])
def test_bars_handed_out_for_editing_are_taken_back(tmp_path, monkeypatch, name, bar, printed, corrected):
    score = (ROOT / 'tests/data' / name).read_bytes()
    refused = call(tmp_path, monkeypatch, score, replacement_bars=f'N1 div=24 ts=4/4 ks=0\nm{bar} len=1\n1.1: 1 C4')
    handed_out = refused.content[0].text.split('to edit:\n')[1]
    lines = handed_out.splitlines()
    asked = next(place for place, line in enumerate(lines) if line.startswith(f'm{bar} '))
    edited = '\n'.join([lines[0], *lines[asked:]]).replace(printed, corrected, 1)
    assert edited != handed_out
    result = call(tmp_path, monkeypatch, score, replacement_bars=edited)
    assert not result.is_error, result.content[0].text
    assert result.structured_content['changed_bars'] == [bar]


def test_the_bars_handed_out_for_a_part_are_accepted_back_for_that_part(tmp_path, monkeypatch):
    monkeypatch.setattr(app, 'store', app.LocalStore(tmp_path))
    app.store.put('scores/K155', (ROOT / 'tests/data/mozart-quartet-k155-reading.musicxml').read_bytes())

    def answer(text, **part):
        result = asyncio.run(app.mcp.call_tool('correct_bars', {'score_id': 'K155', 'replacement_bars': text, **part}))
        return next(item.text for item in result.content if item.type == 'text')

    unsure = 'N1 div=8 ts=4/4 ks=2s\nm2 len=32\n1.1: 32 X4'
    assert 'Choose a part' in answer(unsure) and 'For part="P2" (staff 2 of the whole score):\nN1 div=' in answer(unsure)
    handed_out = answer(unsure, part='P2').split('to edit:\n')[1]
    assert answer(handed_out, part='P2').startswith('No bars changed')
    assert answer(handed_out.replace('G4', 'A4', 1), part='P2').startswith('score_id: ')
