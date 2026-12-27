import pickle
import re
from pathlib import Path

import anyio
import pytest
from mcp.client.client import Client

from engine import annotate, correct, jobs
from engine import notes as note_list
from engine import read_pdf as pdf_reader
from engine.performance import marked_index
from engine.render import musicxml_file, score_index
from server import app, careful_pages

DATA = Path(__file__).parent / "data"
PRELUDE = DATA / "chopin_prelude_op28_no4_reading.musicxml"


def text_of(result):
    return " ".join(part.text for part in result.content if part.type == "text")


def id_in(result):
    return re.search(r"score_id: (\w+)", text_of(result))[1]


def with_the_first_note_moved(bar):
    return re.sub(r"\b([A-G])(#|b)?(\d)\b", lambda note: f"{note[1]}{note[2] or ''}{int(note[3]) + 1}", bar, count=1)


def test_marks_that_do_not_fit_are_named_the_same_after_the_way_to_another_process():
    error = pickle.loads(pickle.dumps(annotate.AnnotationError(["annotations[0]: no bar 98", "annotations[1]: no bar 99"], {0, 1})))
    assert (str(error), error.problems, error.rejected) == (
        "annotations[0]: no bar 98\nannotations[1]: no bar 99", ["annotations[0]: no bar 98", "annotations[1]: no bar 99"], {0, 1})


def test_only_a_named_job_is_taken_into_the_turn():
    with pytest.raises(ValueError, match="group_text is not a job of engine/jobs.py"):
        anyio.run(app.in_turn, app.group_text)


def test_every_job_takes_and_gives_only_what_can_be_sent_to_another_process(monkeypatch, tmp_path):
    score, sent = musicxml_file(PRELUDE.read_bytes()), set()
    names = {getattr(jobs, name): name for name in jobs.__all__}
    in_turn = app.in_turn

    async def through_pickle(job, *args):
        sent.add(names[job])
        return pickle.loads(pickle.dumps(await in_turn(*pickle.loads(pickle.dumps((job, *args))))))

    async def download(url):
        return (DATA / "chopin-28-4-mutopia.pdf").read_bytes()

    monkeypatch.setattr(app, "in_turn", through_pickle)
    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "download", download)
    monkeypatch.setattr(app.pdf_reader, "read_pdf", lambda data: pdf_reader.PdfReading(score, 1, False, [], []))
    first, second = [measure.name for measure in score_index(score).measures[1:3]]
    page = correct.bars_from_musicxml(score, int(first)).replace("N1 ", "N1 page=1 ", 1)
    bar = with_the_first_note_moved(correct.bars_from_musicxml(score, int(second)))
    chords = {"annotations": [{"type": "harmony", "at": {"measure": measure.name, "beat": 1}, "label": "viio7", "key": "F#"}
                              for measure in score_index(score).measures[1:60]]}

    async def every_tool():
        async with Client(app.mcp) as client:
            async def call(name, fails=False, **arguments):
                result = await client.call_tool(name, arguments)
                assert bool(result.is_error) == fails, text_of(result)
                return result

            read = await call("read_pdf", pdf_file={"download_url": "https://example.com/score.pdf", "file_id": "file-1"})
            assert read.structured_content["musicxml_url"]
            draft = await call("draft_analysis", score_id=id_in(read))
            await call("draft_analysis", score_id=id_in(read), student_analysis=f"m{first} F#: viio7", measure_range=f"{first}-{second}")
            drawing = {"score_id": id_in(draft), "annotations": chords, "piano": True}
            assert "do not fit the notes" in text_of(await call("render_analysis", fails=True, **drawing))
            links = (await call("render_analysis", **drawing)).structured_content
            await call("play", score_id=id_in(read), measure_range=f"{first}-{second}", tempo=60)
            await call("play", notes=note_list.encode(marked_index(score)), tempo=60)
            await call("draft_from_notes", notes=note_list.encode(marked_index(score)), student_analysis=f"m{first} F#: viio7")
            await call("correct_bars", score_id=id_in(read), replacement_bars=bar)
            await call("correct_bars", fails=True, score_id=id_in(read), replacement_bars=bar.replace("len=", "len=1"))
        async with app.verovio_request(app.DRAWING_WAIT):
            await app.counted_score(score, "somebody", "other")
            built, named, _ = await app.built_from(careful_pages.Coverage([(1, page)], [], [], [], [], []))
            assert built.score and named
            made = [{"part": None, "bars": page}]
            assert await app.in_turn(jobs.corrections_moved, made, score, {1: "1"}, built, named) == ([], made)
            for link in ("worksheet_url", "midi_url"):
                assert await app.made_when_opened(links[link].rsplit("/", 1)[1])

    anyio.run(every_tool)
    assert sent == set(jobs.__all__)
