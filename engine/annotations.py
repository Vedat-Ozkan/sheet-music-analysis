from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from engine.errors import UnknownView
from engine.score import read_key

View = Literal["harmony", "voice_leading", "form"]
VIEWS = ("all", "harmony", "voice_leading", "form", "clean")
Role = Literal["student", "composer"]
Style = Literal["current", "abrsm", "figured_bass"]


class Position(BaseModel):
    """A moment in the score. `measure` is the bar's printed number, or its name such as "16a" for a bar the print does
    not number. `beat` is 1-based in the meter's beat unit (a dotted quarter in 12/8)."""

    model_config = ConfigDict(extra="forbid")

    measure: int | str
    beat: float = 1.0


class RangeEnd(BaseModel):
    """Where a range stops. Without `beat` the range runs to the end of the measure."""

    model_config = ConfigDict(extra="forbid")

    measure: int | str
    beat: float | None = None


class NoteRef(Position):
    """One note. `staff` (1 = top) and `pitch` ("Eb4") disambiguate simultaneous notes."""

    staff: int | None = None
    pitch: str | None = None


class Annotation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    views: list[View] | None = Field(None, description="Views that show this; the default depends on the type")
    role: Role | None = Field(None, description="Show only for this role; omitted means both")
    callout: int | None = Field(None, description="Links this mark to the callout with this number; it draws nothing itself, so give the numbered disc its own callout annotation")


class Harmony(Annotation):
    type: Literal["harmony"]
    at: Position
    label: str = Field(description='Roman numeral in RomanText style, e.g. "I", "V65/ii", "viio7/V", "bII6"')
    function: Literal["T", "PD", "D"] | None = Field(None, description="Tonic, predominant or dominant")
    key: str | None = Field(None, description='Set where the local key starts or changes, e.g. "Eb" or "f"')


class Cadence(Annotation):
    type: Literal["cadence"]
    at: Position
    label: str = Field(description='e.g. "PAC", "IAC", "HC", "DC"')


class Phrase(Annotation):
    type: Literal["phrase"]
    start: Position
    end: RangeEnd
    label: str = ""


class Region(Annotation):
    """A stretch of music named for what it is built on rather than for a chord function."""

    type: Literal["region"]
    start: Position
    end: RangeEnd
    label: str = Field(description='e.g. "whole-tone", "E Dorian", "pentatonic", "parallel 9th chords", "pedal on G"')
    staff: int | None = Field(None, description="Draw the bracket at this staff (1 = top) when the region belongs to one instrument, e.g. a theme in the cello; the bracket of a pianist's left hand is drawn above the music, so a label such as theme names the hand")


class Alternative(Annotation):
    type: Literal["alternative"]
    start: Position
    end: RangeEnd = Field(description="The last chord it replaces, that chord included: the same as start for one chord. Without beat, the end of that measure")
    label: str = Field(description='The other reading in numerals, one chord per harmony label in the range, "-" where unchanged, e.g. "F#: V7 I", "- V43/vi vi6"')

    def key_and_chords(self) -> tuple[str, str]:
        head, colon, chords = self.label.partition(": ")
        if colon and (read_key(head) or re.fullmatch(r"\S+", head)):
            return head, chords
        return "", self.label


class NonChordTone(Annotation):
    type: Literal["nct"]
    note: NoteRef
    label: str = Field(description='Open Music Theory abbreviation, e.g. "PT" passing, "NT" neighbor, "SUS" suspension, "APP" appoggiatura, "ET", "ANT", "RET", "PED"; the older "P", "N", "S" are drawn as PT, NT, SUS')


FAULT_ARROW_LABELS = frozenset({"R"})


class VoiceLeading(Annotation):
    """A part-writing mark. Faults are drawn red (every line, ring and bracket, and an arrow labelled with a fault
    word); the label names the fault, once per pair of voices. Any other arrow is an analysis mark, a magenta bow with
    words made from its two notes, such as "F♯ rises to G"; it needs no label."""

    type: Literal["voice_leading"]
    kind: Literal["arrow", "line", "ring", "bracket"] = Field(
        "arrow",
        description="arrow: a tendency tone to the note that follows (to_note); line: one voice of a parallel or "
        "direct interval, no arrowhead (to_note); ring: circle the note (from_note only); bracket: square bracket "
        "spanning two notes of one chord (to_note)")
    from_note: NoteRef
    to_note: NoteRef | None = None
    label: str = ""
    direction: Literal["up", "down"] | None = Field(
        None, description="An improper-resolution arrow (label R) points the way the note should have gone: up for a "
        "leading tone, down for a chordal seventh; down when omitted")

    @model_validator(mode="after")
    def _needs_to_note(self):
        if (self.kind == "ring") == (self.to_note is not None):
            raise ValueError("a ring takes only from_note; every other kind needs to_note")
        return self


class Callout(Annotation):
    type: Literal["callout"]
    at: Position
    number: int


AnyAnnotation = Annotated[
    Harmony | Cadence | Phrase | Region | Alternative | NonChordTone | VoiceLeading | Callout,
    Field(discriminator="type"),
]

DEFAULT_VIEWS: dict[str, set[str]] = {
    "harmony": {"harmony", "voice_leading"},
    "function": {"harmony"},
    "cadence": {"harmony", "form"},
    "phrase": {"form"},
    "region": {"harmony", "form"},
    "alternative": {"harmony"},
    "nct": {"voice_leading"},
    "voice_leading": {"voice_leading"},
    "callout": {"harmony", "voice_leading", "form"},
}


class AnnotationList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    style: Style = "current"
    annotations: list[AnyAnnotation]

    def harmony_keys(self) -> list[str]:
        return [item.key for item in self.annotations if isinstance(item, Harmony) and item.key]

    def written_keys(self) -> list[str]:
        prefixes = (item.key_and_chords()[0] for item in self.annotations if isinstance(item, Alternative))
        return self.harmony_keys() + [prefix for prefix in prefixes if prefix]

    def visible(self, kind: str, annotation: Annotation, view: str, role: str | None) -> bool:
        if role and annotation.role and annotation.role != role:
            return False
        if view == "all":
            return True
        return view in (annotation.views or DEFAULT_VIEWS[kind])


def view_named(view: str) -> str:
    name = view.strip().lower().replace("-", "_").replace(" ", "_")
    if name not in VIEWS:
        raise UnknownView(f"view must be one of {', '.join(VIEWS)}")
    return name
