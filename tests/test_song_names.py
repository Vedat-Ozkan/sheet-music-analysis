import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from engine import annotate
from engine.annotations import AnnotationList
from engine.read_pdf import preview
from engine.render import load_toolkit, musicxml_text
from tests.test_page_gate import counted
from tools.page_gate import MEI, XML_ID, groups, numbered_notes, ours, words_close_together

DATA = Path(__file__).parent / "data"
WITH_FLUTE, WORDS_UNDER_THE_PIANO, WIDE_BARS, TWO_LANGUAGES, DUET = (
    DATA / "song_names" / name for name in ("arne-love-relapsd-openscore.mxl", "cornelius-nachts-openscore.mxl", "debussy-la-chevelure-bars-1-13-openscore.mxl", "franz-traenen-openscore.mxl", "mendelssohn-volkslied-openscore.mxl"))
WORDS_FOR_THE_SOPRANO_ONLY = DATA / "part_writing_bwv102.7.musicxml"


def names_by_line(path: Path, bars: tuple[int, int] | None = None, pdf: bool = False) -> list[set[str]]:
    engraving = annotate.render(path.read_bytes(), AnnotationList(annotations=[]), measures=bars, view="clean", key=True)
    lines = [line for page in (engraving.print_pages() if pdf else engraving.svgs) for line in page.split('class="system"')[1:]]
    return [{re.sub(r"<[^>]+>|\s", "", name) for name in re.findall(r'<g id="[^"]*" class="label(?:Abbr)?">(.*?)</g>', line, flags=re.S)} for line in lines]


@pytest.mark.parametrize("pdf", [False, True])
@pytest.mark.parametrize("path", [WITH_FLUTE, WORDS_UNDER_THE_PIANO], ids=lambda path: path.stem)
def test_a_song_for_one_singer_has_names_before_the_first_line_only(path, pdf):
    first, *later = names_by_line(path, pdf=pdf)
    assert {"Voice", "Piano"} <= first and len(later) > 1 and not {"Vo.", "Pno."} & set().union(*later)


def test_an_excerpt_of_a_song_begins_with_the_names():
    first, *later = names_by_line(WITH_FLUTE, (14, 26))
    assert {"Voice", "Piano"} <= first and later and not {"Vo.", "Pno."} & set().union(*later)


@pytest.mark.parametrize("path,names", [(DUET, {"S.I", "S.II", "Pno."}), (WORDS_FOR_THE_SOPRANO_ONLY, {"S.", "A.", "T.", "B."})], ids=["duet", "chorale"])
def test_the_names_that_say_who_sings_stand_before_every_line(path, names):
    _, *later = names_by_line(path)
    assert later and all(names <= line for line in later)


def words_that_almost_touch(mei: str, pages: list[str]) -> int:
    going_on = {syllable.get(XML_ID) for syllable in ET.fromstring(mei).iter(f"{MEI}syl") if syllable.get("con") == "d"}
    return sum(words_close_together(line, going_on) for page in pages for line in groups(ET.fromstring(page), "system"))


@pytest.mark.parametrize("path", [TWO_LANGUAGES, WIDE_BARS])
def test_sung_words_do_not_almost_touch(path):
    song = ours(path.read_bytes(), None, None, True)
    assert words_that_almost_touch(song["mei"], song["card"]) == words_that_almost_touch(song["mei"], song["PDF"]) == 0


def test_sung_words_do_not_almost_touch_in_the_preview_of_a_reading():
    score = musicxml_text(DUET.read_bytes()).encode()
    assert words_that_almost_touch(load_toolkit(score).getMEI(), preview(score, spots=([], [])).svgs) == 0


@pytest.mark.parametrize("name, words", [("brahms-juchhe-bar-25", ["en", "Him", "mel", "hin", "blau-", "Wol", "ken,", "die", "drü", "ber"]),
                                         ("coleridge-taylor-viking-song-bar-52", ["an", "vil,", "On", "the"] * 2)])
def test_a_syllable_two_voices_share_or_the_file_repeats_is_printed_once(name, words):
    score, notes = numbered_notes((DATA / "lyrics" / f"{name}.musicxml").read_bytes())
    drawing = ours(score, None, None, False)
    pages = drawing["card"]
    printed = ["".join(syllable.itertext()).strip() for page in pages for syllable in groups(ET.fromstring(page), "syl")]
    assert sorted(filter(None, printed)) == sorted(words)
    found = counted(drawing, score, notes)
    assert found["syllables missing"] == found["syllables added"] == []
