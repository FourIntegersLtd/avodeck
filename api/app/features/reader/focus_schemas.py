"""Slice B, focused review (decision 0039): what the piles and the spot check send. Ids, numbers and short labels only,
never the words of a page (rule 6): the screen finds the matched words again from the page's own word ids."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

Pile = Literal["match", "possible", "always", "unreadable", "none", "unsorted"]
ScoringState = Literal["none", "idle", "scoring", "failed", "partial", "ready"]
Answer = Literal["relevant", "not_relevant"]


class FocusTermOut(BaseModel):
    id: uuid.UUID
    term: str


class MatchedOut(BaseModel):
    term_id: uuid.UUID
    page_no: int
    word_ids: list[str]


class PileEntry(BaseModel):
    id: uuid.UUID
    kind: str
    event_date: date | None
    band: Pile
    first_page: int
    last_page: int
    read: bool
    matched: list[MatchedOut]


class PileList(BaseModel):
    status: ScoringState
    focus_version: int | None
    counts: dict[str, int]
    terms: list[FocusTermOut]
    entries: list[PileEntry]
    next_cursor: int | None


class EntryReadIn(BaseModel):
    dwell_seconds: int = Field(ge=0, le=86_400)


class EntryReadOut(BaseModel):
    entry_id: uuid.UUID
    pages_read: list[int]
    read: bool


class SpotEntry(BaseModel):
    id: uuid.UUID
    kind: str
    event_date: date | None
    first_page: int
    last_page: int
    answer: Answer | None
    read: bool


class FocusSpotCheckOut(BaseModel):
    drawn: bool
    answered: bool
    focus_version: int | None
    entries: list[SpotEntry]
    # Set once there is a draw: how many entries it is meant to hold and how many it holds (what the report counts).
    # `drawn_size` below `intended_size` means the check is smaller than intended (pages set aside).
    intended_size: int = 0
    drawn_size: int = 0


class SpotAnswerIn(BaseModel):
    answer: Answer


class SpotAnswerOut(FocusSpotCheckOut):
    offer_add_word: bool


class AddWordIn(BaseModel):
    term: str = Field(min_length=1, max_length=100)


class AddWordOut(BaseModel):
    focus_version: int
