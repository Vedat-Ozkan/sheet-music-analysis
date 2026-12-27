import asyncio
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from engine import correct, reduce
from engine.render import musicxml_text, score_index
from server import app
from tests.test_correct_flow import READING, replacement
from tests.test_server_process import ROUTES, called
from tests.test_structured_results import CALLERS, served, text_of_plain_result, text_of_result  # noqa: F401

DATA = Path(__file__).parent / "data"
BALLADE = (DATA / "chopin_ballade_op23_pdmx.mxl").read_bytes()
NOCTURNE = (DATA / "chopin_nocturne_op9_no2.mxl").read_bytes()
FIRST_SENTENCE = 'Note for the user: "Your score is very long, so I analyse it in 4 parts. This drawing shows bars {} to {} of 262."'
OFFER = 'Offer for the user: "Would you like me to go on with bars {} to {}?"'


def bars_of_notes(draft):
    return re.findall(r"^m(\d+[a-z]*)", draft.split("NOTES (one row per beat")[1], re.M)


def chord(bar, key="g"):
    return {"annotations": [{"type": "harmony", "at": {"measure": bar, "beat": 1}, "label": "i", "key": key}]}


def draft_of(address, caller="ordinary", **arguments):
    return text_of_plain_result(called(address, ROUTES[caller], "draft_analysis", **arguments))


def drawn(address, caller="ordinary", **arguments):
    result = called(address, ROUTES[caller], "render_analysis", **arguments)
    return text_of_result(result, caller), result["structuredContent"]


@pytest.fixture
def ballade(served):  # noqa: F811
    app.store.put("scores/BALLADE", BALLADE)
    return served[0]


def id_of(draft):
    return draft.split("score_id: ")[1].split()[0]


def next_id(page):
    return re.search(r"After a yes, draft_analysis with score_id (\w+) gives their notes", page)[1]


def labels(card):
    music = ET.fromstring(app.store.get(f"files/{card['musicxml_url'].rsplit('/', 1)[1]}"))
    bars = music.findall("part")[0].findall("measure")
    return len(bars), [bar.get("number") for bar in bars if bar.findall(".//lyric[@name='roman-analysis']")
                       or any("Eb:" in (words.text or "") or "g:" in (words.text or "") for words in bar.iter("words"))]


@pytest.mark.parametrize("caller", CALLERS)
def test_the_draft_of_a_very_long_score_gives_an_id_for_its_first_part_unless_bars_are_named(ballade, caller):
    first = draft_of(ballade, caller, score_id="BALLADE")
    part = id_of(first)
    assert bars_of_notes(first) == [str(bar) for bar in range(1, 63)] and len(first) < 45_000
    assert "its notes come in 4 parts, one after the other" in first and first.count('"whole"') == 1
    assert "Only a search through all of it" in first
    assert part != "BALLADE" and part.isalnum() and f"score_id {part}" in first[-300:]
    assert bars_of_notes(draft_of(ballade, caller, score_id=part)) == bars_of_notes(first)
    for score_id in (part, "BALLADE"):
        everything = draft_of(ballade, caller, score_id=score_id, measure_range="whole")
        assert len(bars_of_notes(everything)) == 262 and "very long" not in everything and id_of(everything) == "BALLADE"
        named = draft_of(ballade, caller, score_id=score_id, measure_range="60-70")
        assert bars_of_notes(named) == [str(bar) for bar in range(60, 71)] and "very long" not in named and id_of(named) == "BALLADE"


def test_the_users_own_numerals_are_checked_over_the_whole_of_a_very_long_score(ballade):
    draft = draft_of(ballade, score_id="BALLADE", student_analysis="m8 beat 4 g: i, m200 I")
    assert len(bars_of_notes(draft)) == 262 and "very long" not in draft


def test_the_offers_lead_from_the_first_part_to_the_last(ballade):
    score_id = "BALLADE"
    parts = [(1, 62), (63, 123), (124, 180), (181, 262)]
    for part, following in zip(parts, [*parts[1:], None]):
        draft = draft_of(ballade, score_id=score_id)
        assert bars_of_notes(draft) == [str(bar) for bar in range(part[0], part[1] + 1)]
        page, card = drawn(ballade, score_id=id_of(draft), annotations=chord(part[0]))
        assert card["caption"] == f"Analysis of bars {part[0]}\u2013{part[1]}"
        if following:
            assert FIRST_SENTENCE.format(*part) in page and OFFER.format(*following) in page
            assert page.index("More downloads") < page.index("Your score is very long")
            score_id = next_id(page)
        else:
            assert "very long" not in page and "Offer for the user" not in page


def test_two_chats_with_the_same_score_do_not_change_each_others_part(ballade):
    one = id_of(draft_of(ballade, "claude", score_id="BALLADE"))
    two = next_id(drawn(ballade, "claude", score_id=one, annotations=chord(1))[0])
    draft_of(ballade, "claude", score_id=two)
    draft_of(ballade, "claude", score_id="BALLADE", measure_range="200-210")
    for score_id, bars in ((one, (1, 62)), (two, (63, 123))):
        _, card = drawn(ballade, "claude", score_id=score_id, annotations=chord(bars[0]))
        assert card["caption"] == f"Analysis of bars {bars[0]}\u2013{bars[1]}"


def test_an_id_of_a_part_copied_with_a_mistake_is_refused(ballade):
    part = id_of(draft_of(ballade, score_id="BALLADE"))
    other_bars = part.replace("X1X62X", "X1X61X")
    assert other_bars != part
    for damaged in (part[:-1], part[:-5], other_bars, part.replace("BALLADE", "BALLADF")):
        for tool, arguments in (("draft_analysis", {}), ("render_analysis", {"annotations": chord(1)}), ("play", {})):
            result = called(ballade, ROUTES["ordinary"], tool, score_id=damaged, **arguments)
            assert "No score has that id" in result["content"][-1]["text"], (tool, damaged)
    for copied in (part.lower(), f" {part[:8]}-{part[8:]} "):
        assert id_of(draft_of(ballade, score_id=copied)) == part


def test_marks_outside_the_part_are_not_in_its_files_and_alone_draw_nothing(ballade):
    part = id_of(draft_of(ballade, score_id="BALLADE"))
    second = next_id(drawn(ballade, score_id=part, annotations=chord(1))[0])
    both = {"annotations": [*chord(1)["annotations"], {"type": "harmony", "at": {"measure": 63, "beat": 1}, "label": "V"}]}
    _, card = drawn(ballade, score_id=second, annotations=both)
    assert labels(card) == (262, ["63"])
    text_file = app.store.get(f"files/{card['romantext_url'].rsplit('/', 1)[1]}").decode()
    assert "m63 g: V" in text_file and not re.search(r"^m1\b", text_file, re.M)
    refused = called(ballade, ROUTES["ordinary"], "render_analysis", score_id=second, annotations=chord(1))
    assert "marks outside bars 63-123: 1" in refused["content"][-1]["text"] and second in refused["content"][-1]["text"]


def test_a_correction_in_the_second_part_goes_on_from_that_part(ballade):
    page, _ = drawn(ballade, score_id=id_of(draft_of(ballade, score_id="BALLADE")), annotations=chord(1))
    header, bar, *voices = correct.bars_from_musicxml(BALLADE, score_index(BALLADE).bar("70").number).splitlines()
    pitch = re.search(r"\b([A-G])(?=[#b]*\d)", voices[0])
    other = "D" if pitch[1] != "D" else "E"
    voices[0] = voices[0][:pitch.start()] + other + voices[0][pitch.end():]
    result = called(ballade, ROUTES["ordinary"], "correct_bars", score_id=next_id(page), replacement_bars="\n".join([header, bar, *voices]))
    corrected = result["structuredContent"]["score_id"]
    draft = draft_of(ballade, score_id=corrected)
    assert bars_of_notes(draft) == [str(bar) for bar in range(63, 124)] and id_of(draft) == corrected != next_id(page)
    following = next_id(drawn(ballade, score_id=corrected, annotations=chord(63))[0])
    assert following.startswith(corrected.split("X")[0]) and bars_of_notes(draft_of(ballade, score_id=following))[0] == "124"


def test_the_offer_to_go_on_stands_alone_until_the_last_part(ballade, monkeypatch):
    monkeypatch.setattr(app, "CAREFUL_PLATFORMS", {"chatgpt"})
    monkeypatch.setattr(app, "ASKS_FOR_FEEDBACK", True)
    app.store.put(app.reading_key("BALLADE"), json.dumps({"pages": 12, "pdf_digest": "ballade"}).encode())
    person = app.user_code(ROUTES["ordinary"][1]["openai/subject"])
    app.store.put(f"users/{person}/feedback", json.dumps({"first_analysis": "2026-01-01"}).encode())
    for part, others in ((("1", "62"), 0), (("181", "262"), 1)):
        page, _ = drawn(ballade, score_id=app.id_for("BALLADE", part), annotations=chord(int(part[0])))
        assert page.count("Would you like me to go on") == 1 - others, part
        assert page.count(app.FEEDBACK_QUESTION) == page.count("The reply ends with one extra") == others, part
        assert "ask Sheet Music Analysis here for the careful reading" not in page, part


def test_named_bars_the_whole_piece_and_a_clean_copy_bring_no_offer(ballade):
    part, clean = app.id_for("BALLADE", ("1", "62")), {"annotations": {"annotations": []}, "view": "clean"}
    marked = {"annotations": chord(1)}
    for score_id, bars, marks, caption in (
            ("BALLADE", "1-62", marked, "Analysis of bars 1\u201362"), (part, "1-8", marked, "Analysis of bars 1\u20138"),
            (part, "whole", marked, "Analysis of the whole score"), ("BALLADE", "all", marked, "Analysis of the whole score"),
            (part, "all", clean, "Clean copy of the whole score"), (part, "1-8", clean, "Clean copy of bars 1\u20138")):
        page, card = drawn(ballade, score_id=score_id, measure_range=bars, **marks)
        assert "very long" not in page and "Offer for the user" not in page and card["caption"] == caption
        assert ("with the harmony labels of bars 1-8 only" in page) is (score_id == part and bars == "1-8" and marks is marked)


def with_endings(first, last):
    with zipfile.ZipFile(io.BytesIO(BALLADE)) as packed:
        [name] = [name for name in packed.namelist() if name.endswith("xml") and not name.startswith("META-INF")]
        root = ET.fromstring(packed.read(name))
    bars = root.findall("part")[0].findall("measure")
    for number, (start, end) in enumerate((first, last), start=1):
        for bar, side, kind in ((start, "left", "start"), (end, "right", "stop")):
            [measure] = [bar_ for bar_ in bars if bar_.get("number") == str(bar)]
            line = ET.SubElement(measure, "barline", location=side)
            ET.SubElement(line, "ending", number=str(number), type=kind)
            if number == 1 and kind == "stop":
                ET.SubElement(line, "repeat", direction="backward")
    return ET.tostring(root)


@pytest.mark.parametrize("first, last", [((61, 62), (63, 64)), ((50, 62), (63, 75))])
def test_no_part_ends_between_a_first_and_a_second_ending(first, last):
    rest, parts = score_index(with_endings(first, last)).measures, []
    while rest:
        parts.append(reduce.first_part(rest))
        rest = rest[len(parts[-1]):]
    ends = [part[-1].number for part in parts[:-1]]
    assert sum(len(part) for part in parts) == 262
    assert not any(first[0] - 1 <= end < last[1] for end in ends), ends


def test_the_player_says_that_all_is_the_part_an_id_stands_for_and_whole_is_the_score(ballade):
    part_id = id_of(draft_of(ballade, "claude", score_id="BALLADE"))
    bars = {asked: called(ballade, ROUTES["claude"], "play", score_id=part_id, measure_range=asked)["structuredContent"]["measures"]
            for asked in ("all", "whole")}
    assert bars == {"all": [1, 62], "whole": [1, 262]}
    told = asyncio.run(app.mcp.list_tools())
    assert "the part that the score_id stands for" in next(tool.description for tool in told if tool.name == "play")


def test_the_piano_version_and_the_player_take_the_id_of_a_part(served):  # noqa: F811
    address, _, _ = served
    app.store.put("scores/SYMPHONY", (DATA / "piano" / "dvorak-9-2.mxl").read_bytes())
    draft = draft_of(address, score_id="SYMPHONY")
    bars = bars_of_notes(draft)
    page, card = drawn(address, score_id=id_of(draft), piano=True, annotations=chord(1, "Db"))
    assert card["caption"] == f"Analysis of bars {bars[0]}\u2013{bars[-1]}, piano reduction"
    assert f"Would you like me to go on with bars {int(bars[-1]) + 1} to " in page
    played = called(address, ROUTES["claude"], "play", score_id=id_of(draft))["structuredContent"]["measures"]
    assert [str(bar) for bar in played] == [bars[0], bars[-1]]


def test_the_whole_of_a_large_score_is_drawn_in_one_call_as_its_draft_says(served):  # noqa: F811
    address, _, _ = served
    app.store.put("scores/SYMPHONY", (DATA / "piano" / "dvorak-9-2.mxl").read_bytes())
    draft = draft_of(address, score_id="SYMPHONY", measure_range="whole")
    assert "at most" not in draft and 'the whole piece included (measure_range "all"), as one PDF' in draft
    _, card = drawn(address, score_id="SYMPHONY", measure_range="all", annotations=chord(100, "Db"))
    assert card["caption"] == "Analysis of the whole score"


def test_a_score_that_is_not_very_long_is_given_and_drawn_whole(served):  # noqa: F811
    address, _, _ = served
    app.store.put("scores/NOCTURNE", NOCTURNE)
    draft = draft_of(address, score_id="NOCTURNE")
    assert "very long" not in draft and 'the whole piece included (measure_range "all"), as one PDF' in draft
    page, _ = drawn(address, score_id="NOCTURNE", annotations=chord(1, "Eb"))
    assert "very long" not in page and "Offer for the user" not in page


def test_a_very_long_score_whose_bar_numbers_do_not_fit_an_id_is_given_whole(served):  # noqa: F811
    root = ET.fromstring(musicxml_text(BALLADE))
    for bar in root.iter("measure"):
        bar.set("number", str(int(bar.get("number")) - 11))
    app.store.put("scores/BELOWZERO", ET.tostring(root))
    draft = draft_of(served[0], score_id="BELOWZERO")
    assert id_of(draft) == "BELOWZERO" and "one after the other" not in draft


def test_going_on_with_the_next_part_counts_no_new_score(served, monkeypatch):  # noqa: F811
    address, _, _ = served

    async def download(url):
        return BALLADE

    monkeypatch.setattr(app, "download", download)
    taken = []
    take_score = app.take_score

    async def counting(person, source):
        taken.append(person)
        return await take_score(person, source)

    monkeypatch.setattr(app, "take_score", counting)
    attached = {"score_file": {"download_url": "https://example.com/ballade.mxl", "file_id": "file-2"}}
    first = id_of(draft_of(address, **attached))
    second = next_id(drawn(address, score_id=first, annotations=chord(1))[0])
    assert bars_of_notes(draft_of(address, score_id=second))[0] == "63"
    assert id_of(draft_of(address, **attached)) == first
    assert len(taken) == 1


def test_every_part_of_a_very_long_unusable_reading_is_called_so(ballade):
    app.store.put(app.shaded_key("BALLADE"), json.dumps([bar.number for bar in score_index(BALLADE).measures]).encode())
    app.store.put(app.unusable_key("BALLADE"), b"[]")
    draft = draft_of(ballade, score_id="BALLADE")
    page, _ = drawn(ballade, score_id=id_of(draft), annotations=chord(1))
    following = draft_of(ballade, score_id=next_id(page))
    for reply in (draft, page, following):
        assert reply.count("I could not read this scan well enough") == 1 and "Much of this reading is doubtful" not in reply


CHAT = (ROUTES["ordinary"][0], {**ROUTES["ordinary"][1], "openai/session": "chat-1"})
ANOTHER_CHAT = (CHAT[0], {**CHAT[1], "openai/session": "chat-2"})
METHOD_OPENS, METHOD_ALONE = "Work in this order", 'draft_analysis with measure_range "method" gives it alone'


def notes_for(address, caller, **arguments):
    return text_of_plain_result(called(address, caller, "draft_analysis", **arguments))


@pytest.mark.parametrize("caller", [CHAT, ROUTES["claude"]], ids=["a ChatGPT chat", "Claude"])
def test_a_later_part_comes_without_the_method_which_is_given_alone_without_a_count(ballade, caller, monkeypatch):
    first = notes_for(ballade, caller, score_id="BALLADE")
    later = notes_for(ballade, caller, score_id=app.id_for("BALLADE", ("63", "123")))
    assert METHOD_OPENS in first and METHOD_ALONE not in first
    assert METHOD_OPENS not in later and METHOD_ALONE in later and bars_of_notes(later)[0] == "63"
    assert len(later) < len(first) - 9_000
    assert METHOD_OPENS in notes_for(ballade, caller, score_id=id_of(first))
    taken = []

    async def counting(kind, source, amount=1):
        taken.append(kind)
        return True

    monkeypatch.setattr(app, "take", counting)
    assert notes_for(ballade, caller, measure_range="method") == app.METHOD and not taken


def test_a_chat_that_was_never_given_the_method_gets_it_with_a_later_part_and_after_a_correction(ballade):
    app.store.put("scores/READ18", READING.read_bytes())
    later = app.id_for("BALLADE", ("63", "123"))
    assert METHOD_OPENS in notes_for(ballade, CHAT, score_id="READ18")
    corrected = called(ballade, CHAT, "correct_bars", score_id="READ18", replacement_bars=replacement())["structuredContent"]["score_id"]
    for caller in (ANOTHER_CHAT, ROUTES["claude"]):
        assert METHOD_OPENS in notes_for(ballade, caller, score_id=corrected, measure_range="18-18")
    assert METHOD_OPENS in notes_for(ballade, (CHAT[0], {**CHAT[1], "openai/session": "chat-3"}), score_id=later)
    again = notes_for(ballade, CHAT, score_id=corrected, measure_range="18-18")
    assert METHOD_OPENS not in again and METHOD_ALONE in again and "\nm18" in again
