import pytest

from engine import text


def test_single_figure_is_raised():
    chunks, _ = text.numeral("V7", 400)
    assert [chunk.text for chunk in chunks] == ["V", "7"]
    assert chunks[1].dy < 0 and chunks[1].size < 400


def test_two_figures_are_stacked_before_the_secondary_numeral():
    chunks, width = text.numeral("V65/ii", 400)
    assert [chunk.text for chunk in chunks] == ["V", "6", "5", "/", "ii"]
    six, five = chunks[1], chunks[2]
    assert six.dx == five.dx and six.dy < five.dy
    assert chunks[4].dx > five.dx and width > chunks[4].dx


@pytest.mark.parametrize("label,figures", [("V13", ["13"]), ("V11", ["11"]), ("V9/IV", ["9"]), ("V13/ii", ["13"]), ("V137", ["13", "7"]),
                                           ("V43", ["4", "3"]), ("V42", ["4", "2"]), ("ii/o65", ["6", "5"])])
def test_a_chord_number_of_two_digits_is_one_figure(label, figures):
    chunks, _ = text.numeral(label, 400)
    assert [chunk.text for chunk in chunks if chunk.text.isdigit()] == figures


@pytest.mark.parametrize("label,drawn", [
    ("Bbm", "B♭m"), ("Ebmaj7", "E♭maj7"), ("F#7alt", "F♯7alt"), ("Gb/C", "G♭/C"), ("D/F#", "D/F♯"), ("Em7(b5)", "Em7(♭5)"),
    ("C7(b9,#9)", "C7(♭9,♯9)"), ("C#dim7", "C♯dim7"), ("Absus4", "A♭sus4"), ("bVImaj7", "♭VImaj7"), ("V7 Bb pedal", "V7B♭ pedal"),
    ("C7(bb7)", "C7(♭♭7)"), ("Cadd#11", "Cadd♯11"), ("Bbdom7", "B♭dom7"), ("bVI", "♭VI"), ("bII-V", "♭II-V"), ("Ebno3", "E♭no3"), ("bii/o7", "♭iiø7"),
    ("Bdim", "Bdim"), ("Badd9", "Badd9"), ("bass", "bass"), ("Ebbing", "Ebbing"), ("B♭m", "B♭m")])
def test_chord_names_have_printed_sharps_and_flats(label, drawn):
    assert "".join(chunk.text for chunk in text.numeral(label, 400)[0]) == drawn


@pytest.mark.parametrize("words,drawn", [
    ("Bb pedal", "B♭ pedal"), ("f# minor, then F# major", "f♯ minor, then F♯ major"), ("PAC in Eb", "PAC in E♭"), ("on bVI", "on ♭VI"),
    *[(plain, plain) for plain in ("bitonal", "bimodal", "binary form", "b1", "a1 b1", "motif #2", "bb12-14", "b", "bridge", "bi-tonal", "Theme A (bb2-5)", "Theme (b5-8)", "Abnormal resolution")]])
def test_only_note_names_figures_and_numerals_in_words_get_signs(words, drawn):
    assert text.with_signs(words) == drawn


def test_quality_and_accidental_symbols():
    assert [chunk.text for chunk in text.numeral("viio7", 400)[0]] == ["vii", "°", "7"]
    assert [chunk.text for chunk in text.numeral("ii/o65", 400)[0]] == ["ii", "ø", "6", "5"]
    assert text.numeral("bII6", 400)[0][0].text == "♭II"


def test_flat_sign_stays_in_the_main_font():
    assert text.runs("E♭: V/♮") == [("E♭: V/♮", text.MAIN)]


def test_cadential_six_four_is_drawn_as_v_with_6_4_stacked():
    for label in ("Cad64", "cad64"):
        chunks, _ = text.numeral(label, 400)
        assert [c.text for c in chunks] == ["V", "6", "4"]


def test_cadential_continuation_is_dashed_figures_with_no_root():
    chunks, _ = text.numeral("~73", 400)
    assert sorted(c.text for c in chunks) == ["-", "-", "3", "7"]
