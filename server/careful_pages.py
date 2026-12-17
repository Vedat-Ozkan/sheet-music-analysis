from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

from engine.from_notes import Doubt
from kit import note_rules

NOT_READ = re.compile(r"\s*NOT READ page=([1-9]\d*):")
NO_MUSIC = re.compile(r"\s*NO MUSIC page=([1-9]\d*)\b")
NO_MUSIC_UNNUMBERED = re.compile(r"\s*NO MUSIC\s*")
READ_AGAIN = re.compile(r"\s*READ AGAIN page=[1-9]\d*[^\S\n]*\n")
HELPER_STOPPED = "the helper stopped"
MOST_PAGES = 20


def note_list(answer: str) -> str | None:
    return None if NOT_READ.match(answer) or NO_MUSIC.match(answer) else READ_AGAIN.sub("", answer, count=1)


def page_of(answer: str) -> int:
    said = NOT_READ.match(answer) or NO_MUSIC.match(answer)
    return int(said[1]) if said else note_rules.page_number(note_list(answer)) or 0


def stopped(answer: str) -> bool:
    return bool(NOT_READ.match(answer)) and HELPER_STOPPED in answer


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
    lists: list[str]
    in_score: list[int]
    unfinished: list[int]
    not_read: list[int]
    left_out: list[int]
    no_music: list[int]
    awaited: list[int]
    beyond: list[int]

    @property
    def lacks(self) -> bool:
        return bool(self.not_read or self.awaited or self.beyond)


def coverage(lists: list[str], unfinished: dict[int, str], not_read: set[int], pdf_pages: int, no_music: set[int] | None = None) -> Coverage:
    numbered = [(note_rules.page_number(page) or 0, page) for page in [*lists, *unfinished.values()]]
    with_music = sorted([*(number for number, _ in numbered), *not_read])[:MOST_PAGES]
    last = with_music[-1] if len(with_music) == MOST_PAGES else pdf_pages
    left_out = [number for number in range(1, last + 1) if number not in with_music]
    return Coverage(
        lists=[page for number, page in numbered if number <= last],
        in_score=sorted(number for number, _ in numbered if number <= last),
        unfinished=sorted(number for number in unfinished if number <= last),
        not_read=sorted(number for number in not_read if number <= last),
        left_out=left_out,
        no_music=[number for number in left_out if number in (no_music or ())],
        awaited=[] if no_music is None else [number for number in left_out if number not in no_music],
        beyond=list(range(last + 1, pdf_pages + 1)))


@dataclass
class Page:
    answers: list[str] = field(default_factory=list)
    checked: str | None = None
    doubted: list[str] = field(default_factory=list)
    answers_when_sent_back: int | None = None
    second_reading_logged: bool = False

    @property
    def lists(self) -> list[str]:
        return [notes for answer in self.answers if (notes := note_list(answer))]

    @property
    def said_no_music(self) -> bool:
        return any(map(NO_MUSIC.match, self.answers))

    @property
    def waits_for_second_answer(self) -> bool:
        return self.answers_when_sent_back == len(self.answers)

    @property
    def read_twice(self) -> bool:
        return self.answers_when_sent_back is not None and any(map(note_list, self.answers[self.answers_when_sent_back:]))


@dataclass
class Record:
    pages: dict[int, Page] = field(default_factory=dict)
    charged: bool = False
    score_id: str | None = None
    given: str | None = None
    answer: str | None = None

    @classmethod
    def load(cls, raw: bytes | None) -> Record:
        kept = json.loads(raw or b"{}")
        return cls(**kept | {"pages": {int(number): Page(**page) for number, page in kept.get("pages", {}).items()}})

    def dump(self) -> bytes:
        return json.dumps(asdict(self)).encode()

    def add(self, answers: list[str], checked: dict[int, str]) -> bool:
        added = False
        for answer in answers:
            page = self.pages.setdefault(page_of(answer), Page())
            if answer not in page.answers:
                page.answers.append(answer)
                page.checked = checked.get(page_of(answer), page.checked) if stopped(answer) else page.checked
                added = True
        if added:
            self.answer = None
        return added

    def coverage(self, pdf_pages: int) -> Coverage:
        lists, unfinished, not_read, no_music = [], {}, set(), set()
        for number, page in self.pages.items():
            if page.lists:
                lists.append(page.lists[-1])
            elif page.checked:
                unfinished[number] = page.checked
            else:
                (no_music if NO_MUSIC.match(page.answers[-1]) else not_read).add(number)
        return coverage(lists, unfinished, not_read, pdf_pages, no_music)

    def both_notes_and_no_music(self, in_score: list[int]) -> list[int]:
        return [number for number in in_score if self.pages[number].said_no_music]

    def to_read_again(self, doubts: list[Doubt]) -> list[Doubt]:
        return [doubt for doubt in doubts
                if (page := self.pages[doubt.page]).answers_when_sent_back is None or page.waits_for_second_answer]

    def send_back(self, doubts: list[Doubt]) -> None:
        for doubt in doubts:
            page = self.pages[doubt.page]
            page.answers_when_sent_back = len(page.answers)
            page.doubted = sorted({*page.doubted, doubt.rule})

    def read_again(self, doubt: Doubt) -> bool:
        page = self.pages[doubt.page]
        return page.read_twice and doubt.rule in page.doubted
