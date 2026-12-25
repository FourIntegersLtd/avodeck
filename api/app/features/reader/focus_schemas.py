"""Slice B, focused review (decision 0039): what the piles and the spot check send. Ids, numbers and short labels only,
never the words of a page (rule 6): the screen finds the matched words again from the page's own word ids."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.contracts.focus import CoreReason, MentionLabel, RouteKey

Pile = Literal["match", "possible", "always", "unreadable", "none", "unsorted"]
ScoringState = Literal["none", "idle", "scoring", "failed", "partial", "ready"]
Answer = Literal["relevant", "not_relevant"]


class FocusTermOut(BaseModel):
    id: uuid.UUID
    term: str


class MatchedOut(BaseModel):
    """One of the expert's own words that matched. `word_ids` is empty while the entry is locked."""

    term_id: uuid.UUID
    page_no: int
    word_ids: list[str]


class RaiseOut(BaseModel):
    """Why one search raised the entry: sent only once the person asking has read its page (rule 3)."""

    route: RouteKey
    reason_key: str | None
    label: str | None  # the case pack's words for the reason; None when it has none (the screen says so neutrally)
    mention: MentionLabel | None
    term_id: uuid.UUID | None
    word_ids: list[str]


class PileEntry(BaseModel):
    id: uuid.UUID
    kind: str
    event_date: date | None
    date_basis: str | None = None  # `please_check`: the screen says to check the date on the page
    band: Pile
    first_page: int
    last_page: int
    read: bool
    matched: list[MatchedOut]
    core: bool  # in the must-read core, whatever its pile
    core_reason: CoreReason | None
    routes: list[RouteKey]  # the searches that raised it, by name
    locked: bool  # until this person has read the page, `raises` and every `word_ids` are empty
    raises: list[RaiseOut]


class PileList(BaseModel):
    status: ScoringState
    focus_version: int | None
    counts: dict[str, int]
    terms: list[FocusTermOut]
    entries: list[PileEntry]
    next_cursor: int | None
    # Sent only when the must-read core is asked for (`core=true`): about all of it, whatever part is shown.
    core_total: int = 0
    core_read: int = 0  # how many of them the person asking has read
    # Words we had ticked for the expert and unticked: the order rests on them until the issues are confirmed again.
    # Sent only when there are any.
    unticked_for_you: int = 0
    # Sent only while true: this is the last finished order, and the records are being sorted again by the same focus.
    updating: bool = False


class NextEntryOut(BaseModel):
    """The entry to read next. With none, everything is read only when `status` is `ready` or `partial`; any other
    status means there is no reading order at the moment."""

    status: ScoringState
    entry: PileEntry | None


class FocusSearchOut(BaseModel):
    """How one search of the version went, in counts of entries. `nothing`: the version froze it and it had
    nothing to look for; `off`: the version did not freeze it; `not_finished`: nothing is recorded for it yet."""

    route: RouteKey
    status: Literal["ran", "partial", "failed", "nothing", "off", "not_finished"]
    considered: int
    raised: int
    not_covered: int


class EntriesMoved(BaseModel):
    """Entries in another group than under the last version that was sorted: counts only (rule 6). An entry of the
    must-read core moves with its own group, as in the counts of the groups; joining or leaving the core is apart."""

    earlier: int
    later: int
    core_joined: int = 0
    core_left: int = 0
    added: int = 0  # the last sort did not have them: not moved, but counted in their groups now


class FocusSearchesOut(BaseModel):
    focus_version: int | None
    searches: list[FocusSearchOut]
    moved: EntriesMoved | None = None  # sent only once the records are sorted again: nothing to compare before that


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
    date_basis: str | None = None
    first_page: int
    last_page: int
    answer: Answer | None
    read: bool


class FocusSpotCheckOut(BaseModel):
    drawn: bool
    answered: bool
    focus_version: int | None
    entries: list[SpotEntry]
    sample_size: int  # the most entries this check takes: the draw's own rule, or the one a new draw will have
    # Set once there is a draw: how many entries it is meant to hold and how many it holds (what the report counts).
    # `drawn_size` below `intended_size` means the check is smaller than intended (pages set aside).
    intended_size: int = 0
    drawn_size: int = 0
    answered_count: int = 0  # how many of the whole draw have an answer, whatever part of it is shown
    # The expert's own words added during the check and not applied yet; none are sent before there is a draw.
    waiting_words: list[str] | None = None
    next_cursor: int | None = None


class SpotAnswerIn(BaseModel):
    answer: Answer


class SpotAnswerOut(FocusSpotCheckOut):
    offer_add_word: bool


class AddWordIn(BaseModel):
    term: str = Field(min_length=1)  # the longest is the route's to say, in plain words (`MAX_WORD_LENGTH`)


class ApplyWordsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seen: str = Field(
        pattern=r"^[0-9a-f]{64}$",
        description="The `fingerprint` of the issues the expert was shown: using the words confirms them too.",
    )


class AddWordOut(BaseModel):
    focus_version: int
    waiting_words: list[str]
