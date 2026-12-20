from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field, fields, replace

from engine.from_notes import Doubt
from kit import note_rules

WITHOUT_NOTES = re.compile(r"\s*(?:(NOT READ) page=([1-9]\d*):|(NO MUSIC) page=([1-9]\d*)\b)")
READ_AGAIN = re.compile(r"\s*READ AGAIN page=([1-9]\d*)[^\S\n]*\n")
NOTES, NO_MUSIC, NOT_READ = "notes", "NO MUSIC", "NOT READ"
HELPER_STOPPED = "the helper stopped"
MOST_PAGES = 20


@dataclass(frozen=True)
class Answer:
    page: int
    kind: str
    text: str
    second_reading: bool = False

    @property
    def stopped(self) -> bool:
        return self.kind == NOT_READ and HELPER_STOPPED in self.text


def parsed(text: str) -> Answer | None:
    again = READ_AGAIN.match(text)
    text = text[again.end():] if again else text
    said = WITHOUT_NOTES.match(text)
    page = int(said[2] or said[4]) if said else note_rules.page_number(text)
    if not page or again and int(again[1]) != page:
        return None
    return Answer(page, (said[1] or said[3]) if said else NOTES, text, bool(again))


def page_runs(numbers: list[int]) -> str:
    runs: list[list[int]] = []
    for number in numbers:
        if runs and number == runs[-1][-1] + 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    named = [name for run in runs for name in ([f"{run[0]} to {run[-1]}"] if len(run) > 2 else map(str, run))]
    listed = named[0] if len(named) == 1 else f"{', '.join(named[:-1])} and {named[-1]}"
    return f"page{'s' * (len(numbers) > 1)} {listed}"


@dataclass
class Coverage:
    lists: list[tuple[int, str]]
    unfinished: list[int]
    not_read: list[int]
    no_music: list[int]
    awaited: list[int]
    beyond: list[int]

    @property
    def in_score(self) -> list[int]:
        return sorted(number for number, _ in self.lists)

    @property
    def lacks(self) -> bool:
        return bool(self.not_read or self.awaited or self.beyond)


def coverage(lists: list[tuple[int, str]], unfinished: dict[int, str], not_read: set[int], pdf_pages: int,
             no_music: set[int] | None = None) -> Coverage:
    numbered = [*lists, *unfinished.items()]
    with_music = sorted([*(number for number, _ in numbered), *not_read])[:MOST_PAGES]
    last = with_music[-1] if len(with_music) == MOST_PAGES else pdf_pages
    left_out = [number for number in range(1, last + 1) if number not in with_music]
    awaited = [] if no_music is None else [number for number in left_out if number not in no_music]
    return Coverage(
        lists=[(number, page) for number, page in numbered if number <= last],
        unfinished=sorted(number for number in unfinished if number <= last),
        not_read=sorted(number for number in not_read if number <= last),
        no_music=[number for number in left_out if number not in awaited],
        awaited=awaited,
        beyond=list(range(last + 1, pdf_pages + 1)))


@dataclass
class Page:
    notes: str | None = None
    checked: str | None = None
    without_notes: str | None = None
    doubted: list[str] = field(default_factory=list)
    second_answer: str | None = None


@dataclass
class Record:
    pages: dict[int, Page] = field(default_factory=dict)
    charged: bool = False
    score_id: str | None = None
    shown: dict[int, str] = field(default_factory=dict)
    answer: str | None = None
    sent_back: list[int] = field(default_factory=list)

    @classmethod
    def load(cls, raw: bytes | None) -> Record:
        kept = {name: value for name, value in json.loads(raw or b"{}").items() if name in {known.name for known in fields(cls)}}
        return cls(**kept | {"pages": {int(number): Page(**page) for number, page in kept.get("pages", {}).items()},
                             "shown": {int(number): said for number, said in kept.get("shown", {}).items()}})

    def dump(self) -> bytes:
        return json.dumps(asdict(self)).encode()

    def with_answers(self, answers: list[Answer], checked: dict[int, str]) -> Record:
        pages = dict(self.pages)
        for answer in answers:
            page = pages.get(answer.page, Page())
            kept_no_music = page.without_notes == NO_MUSIC and (page.notes or page.checked)
            answered = (replace(page, notes=answer.text) if answer.kind == NOTES else replace(
                page, without_notes=NO_MUSIC if kept_no_music else answer.kind, checked=checked.get(answer.page, page.checked)))
            if page.doubted and (answer.second_reading or answered != page):
                answered = replace(answered, second_answer=answer.kind)
            pages[answer.page] = answered
        return replace(self, pages=pages, answer=self.answer if pages == self.pages else None)

    def coverage(self, pdf_pages: int) -> Coverage:
        def without(kind: str) -> set[int]:
            return {number for number, page in self.pages.items() if not (page.notes or page.checked) and page.without_notes == kind}

        return coverage([(number, page.notes) for number, page in self.pages.items() if page.notes],
                        {number: page.checked for number, page in self.pages.items() if page.checked and not page.notes},
                        without(NOT_READ), pdf_pages, without(NO_MUSIC))

    def both_notes_and_no_music(self, in_score: list[int]) -> list[int]:
        return [number for number in in_score if self.pages[number].without_notes == NO_MUSIC]

    def to_read_again(self, doubts: list[Doubt]) -> list[Doubt]:
        return [doubt for doubt in doubts if not (page := self.pages[doubt.page]).doubted or not page.second_answer]

    def send_back(self, doubts: list[Doubt]) -> None:
        for doubt in doubts:
            page = self.pages[doubt.page]
            self.pages[doubt.page] = replace(page, doubted=sorted({*page.doubted, doubt.rule}))

    def second_answer(self, doubt: Doubt) -> str | None:
        page = self.pages[doubt.page]
        return page.second_answer if page.second_answer != NOTES or doubt.rule in page.doubted else None
