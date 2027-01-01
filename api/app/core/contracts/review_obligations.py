"""What the named expert still has to read (focused review, ninth review 2.5 and 4.3). Runs on the caller's
connection, so row-level security applies. Ids, numbers and closed keys only.

Only the pipeline writes `page_source_versions`, `page_text_versions`, `page_review_obligations`, their transfers and
dispositions, and `case_review_ledgers` (one exception: the named expert's `page_removed` disposition). Everyone else
reads them here.

- `open_obligations(conn, case_id)`: the obligations still open (2.5). One is open while it has no disposition, the
  case's named expert has no read that counts for citing of its source version, and its page is not quarantined. Nobody
  else's read ends one, and a read with no version never does.
- A quarantine ("not this person's record", or a file not scanned clean) ends nothing, because it can be undone: no
  disposition is written, and the same obligation is open again once it is. `UNENDED` is "not disposed of and not
  read", for the pipeline to use on the rows it moves, so that a held page's obligations move with it.
- A reading a confirmed copy gave to the page kept comes back to the copy while the page kept is quarantined with it
  still unread, whether or not the copy has been undone, and down a chain of copies to the nearest page not
  quarantined. It is the copy's obligation that is open again, on the copy's current picture, until the named expert
  reads the copy. Nothing is written: let the page kept back and it owes the read again.
- `page_obligations(conn, case_id, page_ids=None)`: every obligation of the current picture of those pages (default:
  every page), satisfied or not, those that came back to a copy included, for a screen that says why a page was
  to be read. Show it only for a page the person has read (rule 3).
- `sign_off_counts(conn, case_id)`: pages read that were owed, counted by origin, and the numbers only of the pages
  still open (seventh review C.3). A quarantined page with something never read is in neither.
- `ledger_state(conn, case_id)`: whether the case's obligations can be trusted to be complete. An empty list of open
  obligations means "nothing to read" only when it is True. Ask it before `open_obligations`: asked after, a run that
  ends in between could vouch for a list read before it.
- `obligation_history(conn, case_id)`: every obligation with the read that satisfied it, or what became of it.
- `handed_on(conn, case_id, page_id)`: the readings the page gave to a page kept that nobody has read there yet.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from psycopg import AsyncConnection

# The jobs after which the pipeline reconciles a case again (`compare_copies`), and the focus sort, which changes what
# is core.
PIPELINE_RUN_KINDS = (
    "process_bundle",
    "process_pages",
    "reprocess_case",
    "retry_unread_pages",
    "extract_entries",
    "score_focus",
)


# Ninth review 2.5, on `app.page_review_obligations o`: neither disposed of nor read.
UNENDED = (
    " not exists (select 1 from app.page_review_dispositions d where d.obligation_id = o.id)"
    " and not exists (select 1 from app.page_reads r join app.cases c on c.id = r.case_id"
    " and c.named_expert_id = r.person_id where r.case_id = o.case_id and r.page_id = o.page_id"
    " and r.counts_for_citing and r.source_version_id = o.source_version_id)"
)
_COPIED = "transferred_to_duplicate"
# The named expert's first counting read of the page's picture `{version}`.
_READ_AT = (
    "(select min(r.at) from app.page_reads r join app.cases c on c.id = r.case_id and c.named_expert_id = r.person_id"
    " where r.case_id = o.case_id and r.page_id = o.page_id and r.counts_for_citing"
    " and r.source_version_id = {version})"
)
# One statement, so that nothing can change between the parts of one answer.
_LEDGER = (
    "select o.id, o.page_id, p.bundle_page_no, o.origin, o.label_key, o.issue_id, o.entry_id, o.source_version_id,"
    " own.superseded_at is null, now_.id, p.quarantined, p.quarantined_at, d.kind, d.at,"  # noqa: S608
    f" {_READ_AT.format(version='o.source_version_id')}, {_READ_AT.format(version='now_.id')},"
    " array(select t.to_obligation_id from app.page_review_obligation_transfers t"
    f" where t.from_obligation_id = o.id and t.kind = '{_COPIED}'),"
    " array(select t.to_obligation_id from app.page_review_obligation_transfers t"
    f" where t.from_obligation_id = o.id and t.kind <> '{_COPIED}')"
    " from app.page_review_obligations o join app.pages p on p.id = o.page_id"
    " join app.page_source_versions own on own.id = o.source_version_id"
    " left join app.page_source_versions now_ on now_.page_id = o.page_id and now_.superseded_at is null"
    " left join app.page_review_dispositions d on d.obligation_id = o.id"
    " where o.case_id = %s order by o.created_at, o.id"
)


@dataclass(frozen=True)
class _Row:
    id: uuid.UUID
    page_id: uuid.UUID
    page_no: int
    origin: str
    label_key: str
    issue_id: uuid.UUID | None
    entry_id: uuid.UUID | None
    version_id: uuid.UUID
    version_current: bool
    current_id: uuid.UUID | None  # the page's current picture; none once the page is split
    quarantined: bool
    quarantined_at: datetime | None
    disposition: str | None
    disposed_at: datetime | None
    read_own: datetime | None
    read_current: datetime | None
    copied_to: list[uuid.UUID]  # the obligations made on pages kept
    moved_to: list[uuid.UUID]  # those made on a new picture or on the halves


class _Ledger:
    """The case's obligations, and which of them came back to a confirmed copy."""

    def __init__(self, rows: list[_Row]) -> None:
        self.rows = rows
        self._by_id = {r.id: r for r in rows}
        self._lost: dict[uuid.UUID, bool] = {}

    def lost(self, obligation_id: uuid.UUID) -> bool:
        """Whether this obligation, handed to this row, can no longer be met here or further on: the words are on a
        quarantined page, unread."""
        if obligation_id not in self._lost:
            self._lost[obligation_id] = False  # transfers cannot loop; this only keeps a bad row from recursing
            self._lost[obligation_id] = self._is_lost(self._by_id[obligation_id])
        return self._lost[obligation_id]

    def _is_lost(self, r: _Row) -> bool:
        if r.disposition is None:
            return r.read_own is None and r.quarantined
        if r.disposition != "transferred" or r.read_own or r.read_current:  # `page_removed` is the expert's last word
            return False
        moved = any(self.lost(to) for to in r.moved_to)  # half of a split page is enough
        if not r.copied_to:
            return moved
        if r.current_id is not None and not r.quarantined:  # it has come back here, and is met here
            return False
        return all(self.lost(to) for to in r.copied_to) and (not r.moved_to or moved)

    def came_back(self, r: _Row) -> bool:
        """The page kept is quarantined with it unread, so it is this copy's again. Whether the copy is itself
        quarantined is for the caller."""
        return bool(r.copied_to) and r.current_id is not None and all(self.lost(to) for to in r.copied_to)

    def unread(self, r: _Row) -> bool:
        """Something here is still to be read, on a page quarantined or not."""
        if self.came_back(r):
            return r.read_own is None and r.read_current is None
        return r.disposition is None and r.read_own is None

    def is_open(self, r: _Row) -> bool:
        return self.unread(r) and not r.quarantined


async def _ledger(conn: AsyncConnection, case_id: uuid.UUID) -> _Ledger:
    cur = await conn.execute(_LEDGER, (case_id,))
    return _Ledger([_Row(*row) for row in await cur.fetchall()])


@dataclass(frozen=True)
class OpenObligation:
    obligation_id: uuid.UUID
    page_id: uuid.UUID
    page_no: int
    source_version_id: uuid.UUID
    origin: str
    label_key: str


async def open_obligations(conn: AsyncConnection, case_id: uuid.UUID) -> list[OpenObligation]:
    """The case's open obligations, in page order. One that came back to a copy names the copy's current picture."""
    ledger = await _ledger(conn, case_id)
    found = sorted((r for r in ledger.rows if ledger.is_open(r)), key=lambda r: r.page_no)
    return [
        OpenObligation(
            r.id,
            r.page_id,
            r.page_no,
            r.current_id if r.current_id is not None and ledger.came_back(r) else r.version_id,
            r.origin,
            r.label_key,
        )
        for r in found
    ]


async def ledger_state(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """Whether the case is reconciled: it has a ledger row with `reconciled_at`, every page of it was reconciled, and
    no pipeline run has finished since. The job that reconciled (`reconciled_job_id`) does so as its last step, so its
    own end comes after and does not count. Anything else, no row included, is False: never when in doubt."""
    cur = await conn.execute(
        "select 1 from app.case_review_ledgers l where l.case_id = %s and l.reconciled_at is not null"
        " and l.pages_reconciled = l.pages_total"
        " and not exists (select 1 from app.jobs j where j.case_id = l.case_id and j.kind = any(%s)"
        " and j.id is distinct from l.reconciled_job_id and j.finished_at > l.reconciled_at)",
        (case_id, list(PIPELINE_RUN_KINDS)),
    )
    return await cur.fetchone() is not None


ORIGINS = ("core", "processing_exception", "ai_positive")


@dataclass(frozen=True)
class PageObligation:
    page_id: uuid.UUID
    entry_id: uuid.UUID | None
    origin: str
    label_key: str


async def page_obligations(
    conn: AsyncConnection, case_id: uuid.UUID, page_ids: Sequence[uuid.UUID] | None = None
) -> list[PageObligation]:
    """The obligations of the current picture of `page_ids` (default: every page), satisfied or not, without those
    disposed of and not come back."""
    ids = None if page_ids is None else set(page_ids)
    ledger = await _ledger(conn, case_id)
    found = [
        r
        for r in ledger.rows
        if (ids is None or r.page_id in ids) and (ledger.came_back(r) or (r.disposition is None and r.version_current))
    ]
    return [PageObligation(r.page_id, r.entry_id, r.origin, r.label_key) for r in sorted(found, key=lambda r: r.origin)]


@dataclass(frozen=True)
class SignOffCounts:
    read_by_origin: dict[str, int]
    open_pages: tuple[int, ...]


async def sign_off_counts(conn: AsyncConnection, case_id: uuid.UUID) -> SignOffCounts:
    """Pages that were owed and have been read, counted by origin, and the numbers only of the pages still open: a page
    with anything open is in `open_pages` and in no count, so nothing says why it is owed. A quarantined page with
    anything unended is in neither: it is not one to read, and it was not read."""
    ledger = await _ledger(conn, case_id)
    unread = {r.page_id for r in ledger.rows if ledger.unread(r)}
    still = {r.page_id: r.page_no for r in ledger.rows if ledger.is_open(r)}
    read = {
        (r.origin, r.page_id)
        for r in ledger.rows
        if r.page_id not in unread and (ledger.came_back(r) or (r.disposition is None and r.version_current))
    }
    return SignOffCounts({k: sum(origin == k for origin, _ in read) for k in ORIGINS}, tuple(sorted(still.values())))


@dataclass(frozen=True)
class ObligationRecord:
    """One obligation and what became of it. `read_at` is the named expert's first counting read of its picture;
    `disposition` is `transferred` or `page_removed`; `moved_to` the pages its copies are on. `quarantined_at` is when
    its page was quarantined, empty unless it is now. `came_back`: it was handed to a page kept that has since been
    removed unread, so it is this page's again, `read_at` includes a read of this page's current picture, and it must
    not be told as moved."""

    id: uuid.UUID
    page_id: uuid.UUID
    origin: str
    label_key: str
    issue_id: uuid.UUID | None
    read_at: datetime | None
    disposition: str | None
    disposed_at: datetime | None
    moved_to: tuple[uuid.UUID, ...]
    quarantined_at: datetime | None
    came_back: bool


async def obligation_history(conn: AsyncConnection, case_id: uuid.UUID) -> list[ObligationRecord]:
    """Every obligation of the case, oldest first."""
    ledger = await _ledger(conn, case_id)
    page_of = {r.id: r.page_id for r in ledger.rows}
    out = []
    for r in ledger.rows:
        back = ledger.came_back(r)
        reads = [at for at in (r.read_own, r.read_current if back else None) if at is not None]
        out.append(
            ObligationRecord(
                r.id,
                r.page_id,
                r.origin,
                r.label_key,
                r.issue_id,
                min(reads, default=None),
                r.disposition,
                r.disposed_at,
                tuple(page_of[to] for to in [*r.copied_to, *r.moved_to]),
                r.quarantined_at if r.quarantined else None,
                back,
            )
        )
    return out


async def handed_on(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> list[uuid.UUID]:
    """The page's obligations that a page kept answers for and nobody has read there or here yet: they can still come
    back, so a split of the page must take them to its halves."""
    ledger = await _ledger(conn, case_id)
    by_id = {r.id: r for r in ledger.rows}

    def read(r: _Row) -> bool:
        if r.disposition is None or r.read_own or r.read_current:
            return r.read_own is not None or r.read_current is not None
        return any(read(by_id[to]) for to in [*r.copied_to, *r.moved_to])

    return [r.id for r in ledger.rows if r.page_id == page_id and r.copied_to and not read(r)]
