"""Request and response bodies for slice A's routes (page numbers and ids only, never page text)."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Literal, NotRequired, TypedDict

from pydantic import BaseModel, Field, model_validator

from app.core.contracts.email_address import EMAIL_MAX, EMAIL_PATTERN


class DuplicatePage(BaseModel):
    page_id: uuid.UUID
    page_no: int
    copy_of_page_id: uuid.UUID | None
    copy_of_page_no: int | None
    status: Literal["suggested", "confirmed", "kept"]
    version: int


class Duplicates(BaseModel):
    duplicates: list[DuplicatePage]


class DuplicateReview(BaseModel):
    action: Literal["confirm", "undo"]


class DuplicateSetAside(BaseModel):
    copy_of_page_no: int = Field(ge=1)


class MissingItem(BaseModel):
    id: uuid.UUID
    citing_page_id: uuid.UUID
    citing_page_no: int
    word_ids: list[str]
    description: str
    reference_date: dt.date | None
    status: Literal["open", "requested", "received", "not_available"]
    reason: str | None
    received_page_id: uuid.UUID | None
    received_page_no: int | None
    version: int


class PageShortfall(BaseModel):
    """A file whose own page count is higher than the pages that were numbered from it (PV-11)."""

    document_id: uuid.UUID
    filename: str
    declared: int
    found: int


class MissingItems(BaseModel):
    missing_items: list[MissingItem]
    still_missing: list[MissingItem] = []  # the items that still count: open or requested
    still_missing_count: int = 0
    page_shortfalls: list[PageShortfall] = []  # files that state more pages than were found in them


class MissingItemChange(BaseModel):
    status: Literal["open", "not_available", "received"]
    reason: str | None = Field(default=None, max_length=500)
    page_id: uuid.UUID | None = None


class SourceCount(BaseModel):
    source_type: str | None
    pages: int
    first_page_no: int | None = None  # where this source's stack opens the reader


class Document(TypedDict):
    """A file in the bundle; `media_type` and `part_of` are left out until the file is sniffed."""

    id: uuid.UUID
    kind: str
    filename: str
    pages: int | None
    first_page_no: int | None
    last_page_no: int | None
    received_on: dt.date | None
    obtained_how: str | None
    bundle_version: int
    media_type: NotRequired[str]
    part_of: NotRequired[uuid.UUID | None]
    unreadable_reason: NotRequired[
        str
    ]  # `locked`, `damaged` (F2), `infected` (F3) or `too_many_pages` (DP-04): the file was not opened


class Exhibit(BaseModel):
    """A file Avodeck keeps and lists but cannot read: audio, video, imaging. Never paged."""

    id: uuid.UUID
    document_id: uuid.UUID
    filename: str
    media_type: str
    size: int
    part_of: uuid.UUID | None = None
    added_at: dt.datetime


class Exhibits(BaseModel):
    exhibits: list[Exhibit]


class BundleVersion(BaseModel):
    bundle_version: int
    documents: int
    pages: int
    first_page_no: int | None
    last_page_no: int | None
    added_at: dt.datetime


class BundleVersions(BaseModel):
    versions: list[BundleVersion]


QuarantineStatus = Literal["suggested", "confirmed", "dismissed", "undone", "purged"]


class QuarantinePage(BaseModel):
    page_id: uuid.UUID
    page_no: int
    status: QuarantineStatus
    reason: str  # a short code; the screen shows its words
    job_id: uuid.UUID | None = None  # reading the page again, after an undo


class QuarantineAsk(BaseModel):
    reason: str = Field(pattern=r"^[a-z_]{1,40}$")


class ForeignPage(BaseModel):
    page_id: uuid.UUID
    page_no: int
    language: str  # a language code; the screen shows its name


class SortedPage(BaseModel):
    page_id: uuid.UUID
    page_no: int  # the page's own number; sorting never changes it
    source_type: str | None
    # Where the page is from is the software's reading of its words, never confirmed by a person: shown as a suggestion
    # (null when the page has no label). It is set only by T-07b, so its origin is that page's `page_analysis` row.
    source_type_status: Literal["suggested"] | None = None
    date: dt.date | None


class SortedPages(BaseModel):
    pages: list[SortedPage]


class RetryProgress(BaseModel):
    """How far a "Try these pages again" run has got; counts only. Counted by the server, never by the browser."""

    running: bool  # the run is queued or running; false once it has ended (shown for a few minutes)
    paused: bool = False  # the run is held back for now (nothing is moving): say so, do not keep checking
    total: int  # the pages in the run
    done: int  # read well since the run began
    failed: int  # could not be read again
    pause_reason: Literal["cost_guard", "other"] | None = None  # why a paused run is held back: a fixed code
    allowance_used_up: bool = False  # paused by the cost guard and the case is still over its allowance: no button


class NoFacts(BaseModel):
    """Pages that were read, or could not be, and gave no facts, for the expert to read themselves."""

    count: int = 0
    pages: list[int] = []  # all of them: `failed_pages` and `empty_pages` together
    failed_pages: list[int] = []  # the read failed: it says nothing about what the page holds
    empty_pages: list[int] = []  # read, and nothing found to list


class BundleSummary(BaseModel):
    pages: int
    by_source: list[SourceCount]
    duplicates: int
    unreadable: int
    straightened: int = 0  # scans stored the right way up by the detected page angle; numbers unchanged
    gaps: int
    missing_items: int
    documents: list[Document]
    versions: list[BundleVersion]
    quarantine_suggestions: list[QuarantinePage] = []  # pages that may be someone else's, never hidden
    quarantined: list[QuarantinePage] = []  # pages the named expert removed; they keep their numbers
    exhibits: list[Exhibit] = []  # files kept but not readable by Avodeck
    foreign_language: list[ForeignPage] = []  # pages not in the pack's language; never translated
    splits: int = 0  # two-page scans cut into halves (the halves are extra pages)
    # Ready-made groups for the screens: the browser filters nothing (rule 4).
    unopened_documents: list[Document] = []  # files that could not be opened (locked or damaged)
    unopened_count: int = 0
    quarantine_listed: list[QuarantinePage] = []  # screen 30: open suggestions, then pages set aside
    quarantine_confirmed: list[QuarantinePage] = []  # confirmed pages only (left out of a request)
    suggested_count: int = 0
    set_aside_count: int = 0  # confirmed or purged
    failed_pages: int = 0  # pages the model could not read; "Try these pages again" asks about just these
    retrying: bool = False  # a retry of those pages is queued or running
    retry: RetryProgress | None = None  # the latest retry run's progress, while it runs and for a while after
    unread_pages: list[int] = []  # page numbers the processing has not finished; `/process` reads them
    unread_copies: int = 0  # suggested copies not read yet: offered for reading, never listed as missed (WRONG-008)
    processing: bool = False  # a bundle or scan job is waiting, running or paused to carry on by itself
    no_facts: NoFacts = NoFacts()


class ProvenanceChange(BaseModel):
    received_on: dt.date | None = None
    obtained_how: str | None = Field(default=None, max_length=200)


class AppendRecords(BaseModel):
    document_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class Appended(BaseModel):
    job_id: uuid.UUID
    bundle_version: int


class RequestDraftAsk(BaseModel):
    """The draft lists every open missing item and every unreadable page. `extension` adds the pack's
    line asking for more time if the records arrive late."""

    extension: bool = False


class RequestExtension(BaseModel):
    """What the screen offers: ask for `days` more days if records arrive after `after_date`."""

    days: int
    due_date: dt.date
    after_date: dt.date


class OpenedRequest(BaseModel):
    """The email the expert opened and has not yet said they sent, as they had it."""

    to: str | None = None
    subject: str
    body: str
    missing_item_ids: list[uuid.UUID] = []
    clearer_copy_page_ids: list[uuid.UUID] = []
    quarantined_page_ids: list[uuid.UUID] = []
    extension: bool = False  # the line asking for more time was ticked


class RequestDraft(BaseModel):
    label: str
    subject: str
    body: str
    missing_item_ids: list[uuid.UUID]
    clearer_copy_page_ids: list[uuid.UUID]
    clearer_copy_page_nos: list[int]
    translation_page_ids: list[uuid.UUID] = []  # pages to ask a certified translation of (F37)
    translation_page_nos: list[int] = []
    unreadable_document_ids: list[uuid.UUID] = []  # files that could not be opened; a readable copy is asked (F2)
    unreadable_document_names: list[str] = []
    extension: RequestExtension | None = None  # None when the pack sets no day count or the case has no due date
    nothing_to_ask: bool = False  # no missing records, unreadable pages or files, or pages to tell them about
    opened: OpenedRequest | None = None


class RequestSent(BaseModel):
    to: str | None = Field(default=None, max_length=EMAIL_MAX, pattern=EMAIL_PATTERN)
    subject: str = Field(min_length=1, max_length=500)
    body: str = Field(min_length=1, max_length=20000)
    missing_item_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    clearer_copy_page_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5000)
    quarantined_page_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5000)  # pages it tells them about
    follow_up_on: dt.date | None = None
    extension: bool = False  # kept with an opened email, so the box comes back ticked
    sent: bool = True  # False: the expert's email is being opened and nothing has been sent yet


class RequestLogged(BaseModel):
    id: uuid.UUID | None  # None when nothing was recorded as sent
    mailto: str


class JobQueued(BaseModel):
    job_id: uuid.UUID


class ProcessingJob(BaseModel):
    """A processing job's progress: status, step code, percentage, time left, error code (rule 6)."""

    id: uuid.UUID
    kind: str
    status: str
    step: str | None
    pct: int | None
    eta_seconds: int | None
    step_done: int | None = None
    step_total: int | None = None
    error_code: str | None
    updated_at: dt.datetime | None = None


class SortUnderWay(BaseModel):
    """Since when the records are being sorted for the focused review: times, never an estimate."""

    queued_at: dt.datetime  # when the sort was asked for
    started_at: dt.datetime | None  # when it began; none while it waits behind other work


class Processing(BaseModel):
    job: ProcessingJob | None  # the case's latest processing job; none before the first upload
    sort: SortUnderWay | None = None  # none when no sort is under way


class ProcessingCancelled(BaseModel):
    cancelled: bool  # false when nothing was processing (or a stop was already asked for)


class ProcessingRetried(BaseModel):
    requeued: int  # failed processing jobs put back on the queue; 0 when nothing had failed
    blocked: bool | None = (
        None  # true only when a failed job was left alone: another is running and holds the case's lock
    )


class ReplaceAsk(BaseModel):
    document_id: uuid.UUID  # the clearer copy, uploaded as later records


class SplitAsk(BaseModel):
    """Where to cut a two-page scan: down the page (left and right) or across it (top and bottom)."""

    axis: Literal["vertical", "horizontal"]
    at: float = Field(default=0.5, gt=0.0, lt=1.0)
    first: Literal["left", "right", "top", "bottom"]  # the half that takes the lower page number

    @model_validator(mode="after")
    def _first_fits_axis(self) -> SplitAsk:
        if self.first not in (("left", "right") if self.axis == "vertical" else ("top", "bottom")):
            raise ValueError("first does not fit the cut")
        return self


class Split(BaseModel):
    page_id: uuid.UUID
    document_id: uuid.UUID
    job_id: uuid.UUID


class PageReplacement(BaseModel):
    page_id: uuid.UUID
    document_id: uuid.UUID
    new_page_id: uuid.UUID | None  # set once the copy has been cut into pages
    new_page_no: int | None
