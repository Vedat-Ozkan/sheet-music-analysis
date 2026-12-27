import xml.etree.ElementTree as ET
from collections import Counter, defaultdict

from tests.test_read_homr import DATA
from tools.missing_notes import compared

SCORE = DATA / "export-brahms-118-2.musicxml"


def is_followed_by_no_chord(bar: ET.Element, note: ET.Element) -> bool:
    after = list(bar)[list(bar).index(note) + 1:][:1]
    return not after or after[0].find("chord") is None


def shared_and_single() -> tuple[ET.Element, ET.Element, ET.Element]:
    score = ET.fromstring(SCORE.read_bytes())
    for bar in score.iter("measure"):
        at, names, start, now = defaultdict(list), Counter(), 0, 0
        for element in bar:
            length = int(element.findtext("duration", "0"))
            if element.tag == "note" and element.find("grace") is None:
                start = start if element.find("chord") is not None else now
                now = start + length
                if element.find("pitch") is not None:
                    name = tuple(element.findtext(f"pitch/{part}") for part in ("step", "alter", "octave"))
                    names[name] += 1
                    at[start, element.findtext("staff"), name].append(element)
            elif element.tag in ("backup", "forward"):
                now += length if element.tag == "forward" else -length
        alone = [notes[0] for (*_, name), notes in at.items() if names[name] == 1 and notes[0].find("chord") is None and is_followed_by_no_chord(bar, notes[0])]
        for copies in at.values():
            if len(copies) == 2 and alone:
                return score, copies[1], alone[0]


def as_a_rest(note: ET.Element) -> None:
    place = list(note).index(pitch := note.find("pitch"))
    note.remove(pitch)
    note.insert(place, ET.Element("rest"))


def test_the_second_copy_of_a_shared_head_is_told_apart_from_a_note_that_was_not_read():
    for lost, kind in ((1, "shared head"), (2, "missing")):
        score, *notes = shared_and_single()
        as_a_rest(notes[lost - 1])
        _, found = compared(ET.tostring(score), SCORE.read_bytes())
        assert [dict(kinds) for kinds in found.values()] == [{kind: 1}]


def test_a_note_of_the_same_bar_read_too_late_is_at_another_moment():
    score = ET.fromstring(SCORE.read_bytes())
    bar = next(bar for bar in score.iter("measure") if bar.find("note/rest") is not None)
    length = bar.findtext("note/duration")
    bar.insert(list(bar).index(bar.find("note")), ET.fromstring(f"<note><rest/><duration>{length}</duration><voice>1</voice><staff>1</staff></note>"))
    _, found = compared(ET.tostring(score), SCORE.read_bytes())
    assert found and all(set(kinds) == {"at another moment"} for kinds in found.values())
