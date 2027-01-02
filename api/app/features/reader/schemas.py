"""Request and response shapes for the reader routes (screens S09 and S10). Page numbers and ids only in errors."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.features.reader.search import searchable


class PageSummary(BaseModel):
    page_no: int
    page_id: uuid.UUID
    source_type: str | None
    read: bool
    in_period: bool | None
    unreadable: bool
    duplicate_of_page_no: int | None
    turn: int = Field(description="How the page is turned for reading, clockwise: 0, 90, 180 or 270. Display only.")


class PageList(BaseModel):
    pages: list[PageSummary]
    next_cursor: int | None


class PageDetail(PageSummary):
    """One page. Never carries facts: they come from `/facts`, behind the blind-read gate (rule 3)."""

    period_start: date | None
    period_end: date | None
    rotation: int
    relevance: str | None
    needs_clearer_copy: bool
    superseded_by_page_no: int | None
    handwriting: bool | None
    has_transcription: bool
    first_read_at: datetime | None
    # The day the papers were received: a two-digit year is read back from it (R2-09). Given by GET one page.
    received_day: date | None = None


class ReadIn(BaseModel):
    dwell_seconds: int = Field(ge=0, le=86_400)
    source_version_id: uuid.UUID = Field(description="The version of the page picture that was shown (its ETag).")


class ReadOut(BaseModel):
    page_no: int
    read: bool
    first_read_at: datetime
    page_changed: bool = Field(description="The page's picture has changed since the one that was read.")


class RelatedFact(BaseModel):
    """Another record found on the same page for the same day (a visit and its prescription)."""

    fact_id: uuid.UUID
    kind: str
    value: str | None
    event_date: date | None
    status: str
    date_to_check: bool = Field(default=False, description="A suggestion whose date needs checking on the page.")


class FactOut(BaseModel):
    id: uuid.UUID
    kind: str
    fields: dict[str, Any]
    value: str | None
    word_ids: list[str]
    bbox: dict[str, Any] | None
    event_date: date | None
    date_basis: str | None = Field(
        default=None, description="How the date was read; 'please_check': unclear, or not printed where the fact is."
    )
    status: str
    version: int
    flagged: bool = Field(description="Sent to Points against (a 'points' flag) only.")
    needs_recheck: bool = Field(
        default=False,
        description="Flagged 'Please check': its page was read again and its words were not found; or, on a "
        "suggestion, what it joins may not be printed together, or it has a name and no value.",
    )
    cites_correction: bool = Field(
        default=False, description="Cites words the expert read differently from the computer ('Read by you')."
    )
    can_undo_not_right: bool = Field(
        default=False, description="Marked not right by the expert, so `undo` can put it back to what it was."
    )
    unsure_words: bool = Field(
        default=False,
        description="The computer was not sure of a cited word, or a figure or date in it is handwritten.",
    )
    unsure_word_ids: list[str] = Field(default_factory=list, description="The cited words it was not sure of.")
    verified_by: uuid.UUID | None = Field(
        default=None, description="Who last checked it (right, changed or not right); none while it is only suggested."
    )
    verified_at: datetime | None = Field(default=None, description="When that check was made.")
    related: list[RelatedFact] = Field(
        default_factory=list,
        description="Other suggestions or checked facts on this page for the same day, of another kind.",
    )


class Highlight(BaseModel):
    id: uuid.UUID
    word_ids: list[str]
    bbox: dict[str, Any] | None


class FactList(BaseModel):
    facts: list[FactOut]
    total: int = Field(default=0, description="How many suggestions the page has.")
    done: int = Field(
        default=0,
        description="How many are dealt with: checked as right or changed (and not asked again), or marked not right.",
    )
    highlights: list[Highlight] = Field(
        default_factory=list, description="The words to mark on the page picture: every fact not marked not right."
    )
    reassigned: bool = Field(
        default=False,
        description="A fact on this page is suggested again because the case's named expert changed.",
    )
    needs_check: bool = Field(
        default=False,
        description="We couldn't pick out everything on this page; the expert should read it carefully.",
    )


class PageWord(BaseModel):
    word_id: str
    text: str
    box: dict[str, float] | None = Field(
        description="The word's box as a share of the page (x0, y0, x1, y1); null for a typed-out word."
    )


class PageWords(BaseModel):
    """The page's words in reading order, for choosing the words a changed fact cites."""

    words: list[PageWord]
    reading: str = Field(
        description="The page's current reading as one text (the expert's corrections in place),"
        " to start a type-out from."
    )


class Progress(BaseModel):
    read: int
    total: int
    seconds_left: int


class CorrectedWordsIn(BaseModel):
    """What some of the cited words really say, when the computer misread them (decision 0018)."""

    word_ids: list[str] = Field(min_length=1, max_length=50)
    text: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def _said(self) -> CorrectedWordsIn:
        if not self.text.strip():
            raise ValueError("say what the words say")
        return self


class VerifyIn(BaseModel):
    action: Literal["correct", "not_right", "edit"]
    new_value: str | None = Field(default=None, max_length=2000)
    word_ids: list[str] | None = Field(default=None, min_length=1, max_length=400)
    reason: str | None = Field(default=None, max_length=500)
    fields: dict[str, Any] | None = Field(default=None, max_length=40)
    event_date: date | None = None
    corrected_words: CorrectedWordsIn | None = None


class MoveIn(BaseModel):
    to_page_no: int = Field(gt=0)
    word_ids: list[str] = Field(min_length=1, max_length=400)


class CheckSetItem(BaseModel):
    id: uuid.UUID
    version: int


class CheckSetIn(BaseModel):
    """One set of results, each fact named with the version the expert saw (decision 0041)."""

    facts: list[CheckSetItem] = Field(min_length=1, max_length=200)


class CheckSetOut(BaseModel):
    facts: list[FactOut]


class FlagOut(BaseModel):
    fact_id: uuid.UUID
    flagged: bool


Relevance = Literal["relevant", "background", "nothing"]


class UnreadablePage(BaseModel):
    page_no: int
    page_id: uuid.UUID
    source_type: str | None
    handwriting: bool | None
    relevance: str | None
    has_transcription: bool
    needs_clearer_copy: bool
    is_copy: bool = Field(description="Set aside as a copy of another page.")
    has_clearer_copy: bool = Field(description="A clearer copy has been added for it.")
    done: bool


class UnreadableQueue(BaseModel):
    pages: list[UnreadablePage]
    done: int
    total: int
    hard_pages: list[int] = Field(
        default_factory=list, description="Pages that were read but hard to read, to be read carefully."
    )


class TranscriptionIn(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    relevance: Relevance | None = None


class PageChange(BaseModel):
    relevance: Relevance | None = None
    needs_clearer_copy: bool | None = None

    @model_validator(mode="after")
    def _something(self) -> PageChange:
        if not self.model_fields_set:
            raise ValueError("nothing to change")
        return self


class RotateIn(BaseModel):
    degrees: Literal[90, 180, 270]


class TurnIn(BaseModel):
    """How the page is turned for reading, clockwise and absolute (so undo sends the turn before)."""

    degrees: Literal[0, 90, 180, 270]


class JobOut(BaseModel):
    job_id: uuid.UUID


class SearchIn(BaseModel):
    """Words to find in the bundle. In the body, never the address, and never logged (rule 6)."""

    q: str = Field(max_length=100)

    @model_validator(mode="after")
    def _enough(self) -> SearchIn:
        if not searchable(self.q):
            raise ValueError("Type at least two letters or numbers.")
        return self


class Box(BaseModel):
    """A place on the page as a share of the page (0 to 1)."""

    x0: float
    y0: float
    x1: float
    y1: float


class SearchPage(BaseModel):
    page_no: int
    hits: int
    boxes: list[Box] = Field(description="Each hit's place on the page; never the words themselves.")


class SearchOut(BaseModel):
    pages: list[SearchPage]
    total_hits: int


class MyNoteIn(BaseModel):
    """The person's own bookmark and private note for a page; both cleared removes them."""

    bookmarked: bool = False
    note: str = Field(default="", max_length=2000)


class MyNote(BaseModel):
    page_no: int
    bookmarked: bool
    note: str
    updated_at: datetime | None


class MyNotes(BaseModel):
    notes: list[MyNote]


# --- reading by transcript (ADR 0028): printed lines only, never a fact or a suggestion (rule 3) ---------


class TranscriptUnsure(BaseModel):
    """Where the computer was not sure of the printed words: a place in the entry's lines, never the words."""

    model_config = ConfigDict(from_attributes=True)

    part: Literal["before", "lines", "after"]
    line: int  # which line of that part, from 0
    start: int  # whole characters (code points) into the line
    end: int  # just past the last one


class TranscriptEntryOut(BaseModel):
    id: uuid.UUID
    page_no: int
    kind: str
    kind_label: str  # the pack's i18n key for the kind
    folded: bool
    author_role: str | None
    author_label: str | None  # the pack's i18n key for the author's role
    specialty: str | None
    event_date: date | None
    date_basis: str | None
    lines: list[str]
    results: list[str]  # result groups of checked facts only
    result_labels: list[str]  # the pack's i18n keys, same order
    section: str | None = None  # key of the pack section the entry is in
    before: list[str] = []  # words on the page before the entry that lie in no entry, as printed lines
    after: list[str] = []  # words after the last entry of the page that lie in no entry
    # Read with low confidence and not typed by the expert since (the facts panel's threshold), cited or checked or not.
    unsure: list[TranscriptUnsure] = []


class TranscriptList(BaseModel):
    status: Literal["idle", "preparing", "ready", "failed"]
    total: int
    entries: list[TranscriptEntryOut]
    picture_pages: list[int] = []  # pages with no entries: read by opening the picture
    unread_pages: list[int] = []  # pages the computer could not read: read by opening the picture
    # Pages not read into entries yet (U-005): the list holds the others meanwhile.
    waiting_pages: list[int] = []
    # While the record is not ready (counts only, never text):
    prepared_pages: int = 0  # pages whose entries have been read (or failed)
    total_pages: int = 0
    extracted_pages: int = 0  # pages the pipeline has read
    waiting_for: Literal["pipeline", "entries"] | None = None  # what the wait is on
    pipeline_running: bool = False
    can_prepare: bool = True  # this person's visit starts the work (needs page.read)


class TranscriptFileIn(BaseModel):
    format: Literal["docx", "pdf"] = "docx"


class OutlineYear(BaseModel):
    year: int | None  # None: the entries with no date, always last
    offset: int  # position of the year's first entry in the paged list (same scale as OutlineSection.offset)
    count: int
    date_to_check: bool = Field(default=False, description="Every entry of the year has a date to check.")


class OutlineSection(BaseModel):
    key: str
    label: str  # the pack's i18n key
    count: int
    offset: int  # position of the section's first entry in the paged list
    first_date: date | None = None  # earliest dated entry in the section
    last_date: date | None = None
    pages: int = 0  # distinct bundle pages the section's entries come from
    years: list[OutlineYear] = []


class OutlineCoverage(BaseModel):
    total_pages: int
    with_entries: int
    no_entries: int
    unreadable: int
    set_aside: int


class TranscriptOutline(BaseModel):
    """The shape of the transcript: sections and the page coverage. Counts, labels and positions only (rule 3)."""

    status: Literal["idle", "preparing", "ready", "failed"]
    coverage: OutlineCoverage | None = None
    sections: list[OutlineSection] = []


class RetryOut(BaseModel):
    status: Literal["idle", "preparing", "ready", "failed"]


class SeenIn(BaseModel):
    entry_id: uuid.UUID | None = None
    dwell_ms: int = Field(default=0, ge=0, le=600_000)
    page_no: int | None = Field(default=None, ge=1)
    picture_opened: bool = False

    @model_validator(mode="after")
    def _one_kind_of_view(self) -> SeenIn:
        if (self.entry_id is not None) == (self.picture_opened and self.page_no is not None):
            raise ValueError("name an entry, or a page whose picture was opened")
        return self


class SeenOut(BaseModel):
    pages_read: list[int]
