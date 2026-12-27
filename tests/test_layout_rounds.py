import pytest

from engine import annotate, render
from engine.annotations import AnnotationList
from tests.test_output_checks import CORPUS


class Watched:
    def __init__(self, toolkit, unseen: list[str], layouts: list[str]):
        self._toolkit, self._unseen, self._layouts, self._waiting, self._breaks = toolkit, unseen, layouts, None, "auto"

    def __getattr__(self, method):
        def call(*args):
            if method == "setOptions":
                self._breaks = args[0].get("breaks", self._breaks)
            if method == "redoLayout" or method == "loadData" and self._breaks != "none":
                self._unseen += [self._waiting] if self._waiting else []
                self._layouts.append(method)
                self._waiting = method
            if method in ("renderToSVG", "getPageCount") or method == "getMEI" and args:
                self._waiting = None
            return getattr(self._toolkit, method)(*args)
        return call


@pytest.mark.parametrize("passage", [False, True], ids=["whole", "passage"])
@pytest.mark.parametrize("path", CORPUS, ids=lambda path: path.stem)
def test_no_layout_is_thrown_away_unseen(path, passage, monkeypatch):
    unseen, score = [], path.read_bytes()
    bars = [measure.number for measure in render.score_index(score).measures][:8]
    monkeypatch.setattr(render, "new_toolkit", lambda: Watched(render.local_toolkit(), unseen, []))
    annotate.render(score, AnnotationList(annotations=[]), measures=(bars[0], bars[-1]) if passage else None, view="clean", key=True).print_pages()
    assert unseen == []


@pytest.mark.parametrize("path", CORPUS, ids=lambda path: path.stem)
def test_a_passage_of_one_line_needs_two_layouts_and_one_for_a_repair(path, monkeypatch):
    layouts, score = [], path.read_bytes()
    bar = next(measure.number for measure in render.score_index(score).measures if measure.number > 0)
    monkeypatch.setattr(render, "new_toolkit", lambda: Watched(render.local_toolkit(), [], layouts))
    annotate.render(score, AnnotationList(annotations=[]), measures=(bar, bar), view="clean")
    assert len(layouts) <= 3
