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
- A confirmed copy is asked the same way, whether or not it ever had a duty of its own. What an original holds is
  every obligation on it or on a piece of it (a half, and a half's halves). While any of that is unread on a removed
  page (and not already answered by the page that gave it), each leaf of each confirmed copy owes it: the copy itself,
  or its halves once split. Where a copy's leaf is removed or has no picture, that copy's own copies are asked too; a
  suggested or superseded one takes no part. A leaf with no picture yet is listed, under the original's picture, only
  while no leaf to be asked has one: it stays open until it does. These are derived on each read, each under an id of
  its own, and never change what is said of the stored rows.
- `page_obligations(conn, case_id, page_ids=None)`: every obligation of the current picture of those pages (default:
  every page), satisfied or not, those that came back to a copy included, for a screen that says why a page was
  to be read. Show it only for a page the person has read (rule 3).
- `sign_off_counts(conn, case_id)`: pages read that were owed, counted by origin, and the numbers only of the pages
  still open (seventh review C.3). A quarantined page with something never read is in neither.
- `ledger_state(conn, case_id)`: whether the case's obligations can be trusted to be complete. An empty list of open
  obligations means "nothing to read" only when it is True. Ask it before `open_obligations`: asked after, a run that
  ends in between could vouch for a list read before it.
- `obligation_history(conn, case_id)`: every obligation with the read that satisfied it, or what became of it.
- `given_away(conn, case_id)`: by page, the readings it gave to a page kept that are still unread, and those that came
  back to it. For the pipeline, which moves them with a split or a new confirmation.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from psycopg import AsyncConnection

from app.core.contracts.focus import core_basis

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
# One statement, so that every number made from it is one look: the obligations, then (no id) the pages duplicate review
# has confirmed as copies and the halves of split pages, each with the named expert's read of its current picture.
_LEDGER = (
    "select o.id, o.page_id, p.bundle_page_no as page_no, o.origin, o.label_key, o.issue_id, o.entry_id,"  # noqa: S608
    " o.source_version_id, own.superseded_at is null, now_.id as current_id, p.quarantined, p.quarantined_at,"
    " d.kind, d.at,"
    f" {_READ_AT.format(version='o.source_version_id')}, {_READ_AT.format(version='now_.id')},"
    " array(select t.to_obligation_id from app.page_review_obligation_transfers t"
    f" where t.from_obligation_id = o.id and t.kind = '{_COPIED}'),"
    " array(select t.to_obligation_id from app.page_review_obligation_transfers t"
    f" where t.from_obligation_id = o.id and t.kind <> '{_COPIED}'),"
    " null::uuid as of_page_id, null::uuid as split_of_page_id, o.created_at as made"
    " from app.page_review_obligations o join app.pages p on p.id = o.page_id"
    " join app.page_source_versions own on own.id = o.source_version_id"
    " left join app.page_source_versions now_ on now_.page_id = o.page_id and now_.superseded_at is null"
    " left join app.page_review_dispositions d on d.obligation_id = o.id"
    " where o.case_id = %(case)s"
    " union all"
    " select null, p.id, p.bundle_page_no, null, null, null, null, null, null, now_.id, p.quarantined,"
    " null, null, null,"
    f" null, {_READ_AT.format(version='now_.id').replace('o.case_id', 'k.id').replace('o.page_id', 'p.id')},"
    " '{}', '{}', case when a.duplicate_status = 'confirmed' then p.duplicate_of_page_id end,"
    " doc.split_of_page_id, null"
    " from app.cases k join app.pages p on p.bundle_id = k.bundle_id"
    " join app.documents doc on doc.id = p.document_id"
    " left join app.page_analysis a on a.page_id = p.id"
    " left join app.page_source_versions now_ on now_.page_id = p.id and now_.superseded_at is null"
    " where k.id = %(case)s and p.superseded_by_page_id is null and (doc.split_of_page_id is not null"
    " or (a.duplicate_status = 'confirmed' and p.duplicate_of_page_id is not null))"
    " order by made, id, page_no, page_id"
)


@dataclass(frozen=True)
class _Page:
    """A confirmed copy, a half of a split page, or both."""

    page_id: uuid.UUID
    page_no: int
    quarantined: bool
    current_id: uuid.UUID | None
    read_at: datetime | None
    copy_of: uuid.UUID | None
    half_of: uuid.UUID | None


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


def _unsettled(r: _Row, fails: Callable[[uuid.UUID], bool]) -> bool:
    """The one rule for a duty handed on. Of the pages kept, it fails only if it fails on every one; of a new picture
    or the halves of a split page, if it fails on any (a split page needs all its halves)."""
    moved = any(fails(to) for to in r.moved_to)
    if not r.copied_to:
        return moved
    return all(fails(to) for to in r.copied_to) and (not r.moved_to or moved)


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
        if r.copied_to and r.current_id is not None and not r.quarantined:  # it has come back here, and is met here
            return False
        return _unsettled(r, self.lost)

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

    def page_of(self, obligation_id: uuid.UUID) -> uuid.UUID:
        return self._by_id[obligation_id].page_id

    def _answered(self) -> set[uuid.UUID]:
        """Obligations on pages kept that need not be asked elsewhere: the page that gave them has them back, or has
        passed them on to another page kept."""
        answered: set[uuid.UUID] = set()
        pending = [to for g in self.rows if g.copied_to and not self.lost(g.id) for to in g.copied_to if self.lost(to)]
        while pending:
            if (to := pending.pop()) not in answered:
                answered.add(to)
                pending += [further for further in self._by_id[to].copied_to if self.lost(further)]
        return answered

    def owed_by_copies(self, pages: list[_Page]) -> list[_Row]:
        """Rows that are not stored, each with an id of its own: what is unread on a removed page is asked of the
        confirmed copies of it, and of each page it is a piece of."""
        copies, halves = _Family(), _Family()
        half_of: dict[uuid.UUID, uuid.UUID] = {}
        for p in pages:
            if p.copy_of is not None:
                copies.setdefault(p.copy_of, []).append(p)
            if p.half_of is not None:
                halves.setdefault(p.half_of, []).append(p)
                half_of[p.page_id] = p.half_of

        def duty(page_id: uuid.UUID, r: _Row) -> tuple[object, ...]:
            return page_id, r.origin, r.label_key, r.issue_id, r.entry_id

        asked = {duty(r.page_id, r) for r in self.rows if self.unread(r)}
        answered = self._answered()
        derived: list[_Row] = []
        for r in self.rows:
            if not (r.quarantined and self.unread(r)) or r.id in answered:
                continue
            originals = [r.page_id]
            while originals[-1] in half_of:
                originals.append(half_of[originals[-1]])
            for leaf in _leaves_to_ask(originals, copies, halves):
                if duty(leaf.page_id, r) in asked:
                    continue
                asked.add(duty(leaf.page_id, r))
                derived.append(
                    replace(
                        r,
                        id=uuid.uuid5(r.id, str(leaf.page_id)),
                        page_id=leaf.page_id,
                        page_no=leaf.page_no,
                        version_id=leaf.current_id or r.version_id,
                        version_current=True,
                        current_id=leaf.current_id,
                        quarantined=False,
                        quarantined_at=None,
                        disposition=None,
                        disposed_at=None,
                        read_own=leaf.read_at,
                        read_current=leaf.read_at,
                        copied_to=[],
                        moved_to=[],
                    )
                )
        return derived


_Family = dict[uuid.UUID, list[_Page]]


def _leaves_to_ask(originals: list[uuid.UUID], copies: _Family, halves: _Family) -> list[_Page]:
    """The pages that can be asked for what an original holds: the leaves (the page, or its halves in turn) of each
    confirmed copy of it. Where one of a copy's leaves cannot be read, the copies of that copy are asked too. A leaf
    with no picture yet is asked only while none of them has one."""

    def pieces(page_id: uuid.UUID) -> list[uuid.UUID]:
        return [page_id] + [q for half in halves.get(page_id, []) for q in pieces(half.page_id)]

    def leaves(page: _Page) -> list[_Page]:
        below = halves.get(page.page_id)
        return [page] if not below else [leaf for half in below for leaf in leaves(half)]

    found: dict[uuid.UUID, _Page] = {}
    seen: set[uuid.UUID] = set()
    pending = list(originals)
    while pending:
        for copy in copies.get(pending.pop(), []):
            if copy.page_id in seen:
                continue
            seen.add(copy.page_id)
            mine = leaves(copy)
            found.update({leaf.page_id: leaf for leaf in mine})
            if any(leaf.quarantined or leaf.current_id is None for leaf in mine):
                pending += pieces(copy.page_id)
    live = [leaf for leaf in found.values() if not leaf.quarantined]
    return [leaf for leaf in live if leaf.current_id is not None] or live


async def _ledger(conn: AsyncConnection, case_id: uuid.UUID) -> _Ledger:
    cur = await conn.execute(_LEDGER, {"case": case_id})
    rows: list[_Row] = []
    pages: list[_Page] = []
    for row in await cur.fetchall():
        if row[0] is None:
            _, page_id, page_no, *_, copy_of, half_of, _ = row
            current_id, quarantined, read_at = row[9], row[10], row[15]
            pages.append(_Page(page_id, page_no, quarantined, current_id, read_at, copy_of, half_of))
        else:
            rows.append(_Row(*row[:-3]))
    ledger = _Ledger(rows)
    ledger.rows = rows + ledger.owed_by_copies(pages)
    return ledger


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
    own end comes after and does not count. It must also have been reconciled under today's answer to what is core
    (`core_basis`): focused review on or off, the confirmed focus and the pack's rules. Anything else, no row
    included, is False: never when in doubt."""
    basis = await core_basis(conn, case_id)
    if basis.startswith("unset:"):
        return False
    cur = await conn.execute(
        "select 1 from app.case_review_ledgers l where l.case_id = %s and l.reconciled_at is not null"
        " and l.pages_reconciled = l.pages_total and l.core_basis = %s"
        " and not exists (select 1 from app.jobs j where j.case_id = l.case_id and j.kind = any(%s)"
        " and j.id is distinct from l.reconciled_job_id and j.finished_at > l.reconciled_at)",
        (case_id, basis, list(PIPELINE_RUN_KINDS)),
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
                tuple(ledger.page_of(to) for to in [*r.copied_to, *r.moved_to]),
                r.quarantined_at if r.quarantined else None,
                back,
            )
        )
    return out


@dataclass(frozen=True)
class GivenAway:
    """By page, the ids of the readings it gave to a page kept."""

    handed_on: dict[uuid.UUID, list[uuid.UUID]]  # not read anywhere they went: they can still come back
    came_back: dict[uuid.UUID, list[uuid.UUID]]  # back already, still unread: the page answers for them again


async def given_away(conn: AsyncConnection, case_id: uuid.UUID) -> GivenAway:
    ledger = await _ledger(conn, case_id)
    by_id = {r.id: r for r in ledger.rows if r.id}

    def unread(obligation_id: uuid.UUID) -> bool:
        r = by_id[obligation_id]
        if r.disposition is None or r.read_own or r.read_current:
            return r.read_own is None and r.read_current is None
        return r.disposition != "transferred" or _unsettled(r, unread)

    found = GivenAway({}, {})
    for r in ledger.rows:
        if not r.copied_to:
            continue
        if unread(r.id):
            found.handed_on.setdefault(r.page_id, []).append(r.id)
        if ledger.came_back(r) and ledger.unread(r):
            found.came_back.setdefault(r.page_id, []).append(r.id)
    return found
