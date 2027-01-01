"""SQL for slice A's tables (and the page rows the pipeline creates)."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.core.config import CostGuard
from app.core.contracts import fact_dates, page_states, record_entries
from app.core.contracts.fact_flags import flag_for_recheck
from app.core.contracts.fact_values import open_value, seal_value, sealing_ready, value_columns
from app.core.contracts.focus import READ_FOCUS, SCORE_FOCUS
from app.core.contracts.page_states import FailureReason, PageMove, PageStateName, lock_if_progressive
from app.core.contracts.pipeline import PROCESS_BUNDLE
from app.core.contracts.served import cited_in_served_sql
from app.core.crypto import CaseCrypto, key_provider_from_env
from app.features.pipeline import gaps, verification_log
from app.features.pipeline.batches import BatchScope, PlannedBatch

# A page is set aside as a copy only when the expert has confirmed it (PV-09), and a page a later page replaced is
# always set aside (`core/contracts/set_aside.py`): a copy the pipeline merely suggested is still read and counted.
# Every use pairs it with `not p.quarantined`. Needs `p` (pages) and `a` (page_analysis, outer-joined).
NOT_SET_ASIDE = (
    "(p.superseded_by_page_id is null"
    " and (p.duplicate_of_page_id is null or coalesce(a.duplicate_status, '') <> 'confirmed'))"
)

# A copy the bundle and copies screens show as "set aside" (`summary_counts`), whose original is still in the records:
# confirmed by the expert, or suggested by the software, which matched the words. Those screens never also list it as
# missed (WRONG-008): the page it copies carries what it says, and is listed itself when it was not read. A copy only a
# person suggested stays listed until the expert decides, since no words were compared. So does a copy of a page taken
# out ("not this patient"), which may be the only one left. Needs `p` and `a`.
SHOWN_AS_COPY = (
    "(p.duplicate_of_page_id is not null"
    " and (coalesce(a.duplicate_status, '') = 'confirmed'"
    " or coalesce(a.duplicate_status, '') = 'suggested' and a.duplicate_by is null)"
    " and exists (select 1 from app.pages o where o.id = p.duplicate_of_page_id and not o.quarantined))"
)
_UNREAD = (
    "((p.text_source is null and p.image_path is not null) or (p.text_source is not null and a.extracted_at is null))"
)

RECORDS_KIND = "records"  # the core document kind that becomes numbered pages


@dataclass(frozen=True)
class Document:
    id: uuid.UUID
    storage_path: str
    filename: str = ""
    sha256: str | None = None  # what was uploaded (PV-07): checked against the stored bytes before they are used
    parts: int | None = None  # how many parts the upload sent; None for a file unpacked from another


async def unscanned_documents(conn: AsyncConnection, case_id: uuid.UUID) -> list[Document]:
    cur = await conn.execute(
        "select d.id, d.storage_path from app.documents d"
        " where d.bundle_id = (select bundle_id from app.cases where id = %s) and d.storage_path is not null"
        " and not exists (select 1 from app.document_scans s where s.document_id = d.id)"
        " order by d.created_at, d.id",
        (case_id,),
    )
    return [Document(r[0], r[1]) for r in await cur.fetchall()]


async def record_scan(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    document_id: uuid.UUID,
    clean: bool,
    signature: str | None,
    *,
    sha256: str | None = None,
    size: int | None = None,
    worse_wins: bool = False,
) -> bool:
    """True when this verdict is now the file's: the first one, or (`worse_wins`) a bad one over a clean one."""
    conflict = (
        " on conflict (document_id) do update set clean = false, signature = excluded.signature"
        " where document_scans.clean and not excluded.clean"
        if worse_wins
        else " on conflict (document_id) do nothing"
    )
    cur = await conn.execute(
        "insert into app.document_scans (document_id, bundle_id, clean, signature, sha256, size_bytes)"
        " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s)"
        + conflict
        + " returning document_id",
        (document_id, case_id, clean, signature, sha256, size),
    )
    return await cur.fetchone() is not None


async def clean_unsplit(conn: AsyncConnection, case_id: uuid.UUID) -> list[Document]:
    cur = await conn.execute(
        "select d.id, d.storage_path, d.filename, d.sha256,"
        " (select max(u.chunk_count) from app.uploads u where u.document_id = d.id)"
        " from app.documents d join app.document_scans s on s.document_id = d.id"
        " where d.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and s.clean and s.split_at is null and d.kind = %s"
        " order by d.created_at, d.id",
        (case_id, RECORDS_KIND),
    )
    return [Document(r[0], r[1], r[2], r[3], r[4]) for r in await cur.fetchall()]


async def bundle_queued(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """Whether a read of this case's records is waiting to start, and so will find every file scanned by then."""
    cur = await conn.execute(
        "select exists (select 1 from app.jobs where case_id = %s and kind = %s and status = 'queued')",
        (case_id, PROCESS_BUNDLE),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def bundle_under_way(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    cur = await conn.execute(
        "select exists (select 1 from app.jobs where case_id = %s and kind = %s and status in ('queued', 'running'))",
        (case_id, PROCESS_BUNDLE),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def lock_bundle_numbering(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    await conn.execute(
        "select pg_advisory_xact_lock(hashtextextended((select bundle_id::text from app.cases where id = %s), 12))",
        (case_id,),
    )


async def last_page_no(conn: AsyncConnection, case_id: uuid.UUID) -> int:
    """The bundle's highest page number so far, counting numbers the one pass has reserved for pages not yet drawn
    (its page total: numbers are never reused). Read under `lock_bundle_numbering` when the answer decides
    something."""
    cur = await conn.execute(
        "select greatest("
        " coalesce((select max(p.bundle_page_no) from app.pages p where p.bundle_id = c.bundle_id), 0),"
        " coalesce((select max(s.first_page_no + d.pages - 1) from app.document_scans s"
        "  join app.documents d on d.id = s.document_id where d.bundle_id = c.bundle_id), 0))"
        " from app.cases c where c.id = %s",
        (case_id,),
    )
    row = await cur.fetchone()
    return int(row[0]) if row else 0


async def add_pages(conn: AsyncConnection, case_id: uuid.UUID, document_id: uuid.UUID, count: int) -> bool:
    """Number the document's pages after the case's last page, once. False if already split.

    Splits of one bundle take turns (a transaction-scoped lock on the bundle), so two workers never read the same
    last page number, and anything counted against the bundle here is counted by one split at a time."""
    await lock_bundle_numbering(conn, case_id)
    cur = await conn.execute(
        "select 1 from app.document_scans where document_id = %s and split_at is null for update", (document_id,)
    )
    if await cur.fetchone() is None:
        return False
    # Numbers are never reused (PV-08): the start is the bundle's high-water mark, not the highest page now present.
    cur = await conn.execute(
        "select b.id, greatest(b.page_high_water, coalesce((select max(p.bundle_page_no) from app.pages p"
        " where p.bundle_id = b.id), 0)) from app.bundles b"
        " where b.id = (select bundle_id from app.cases where id = %s) for update",
        (case_id,),
    )
    row = await cur.fetchone()
    assert row is not None
    bundle_id, start = row[0], int(row[1])
    made = await conn.execute(  # a page of the file that already has its row keeps it: one row a page
        "insert into app.pages (bundle_id, document_id, bundle_page_no, source_page_index)"
        " select %s, %s, %s + g, g - 1 from generate_series(1, %s) g"
        " on conflict (document_id, source_page_index) where source_page_index is not null do nothing",
        (bundle_id, document_id, start, count),
    )
    if made.rowcount:
        await conn.execute("update app.bundles set page_high_water = %s where id = %s", (start + count, bundle_id))
    await conn.execute("update app.documents set pages = %s where id = %s", (count, document_id))
    await conn.execute("update app.document_scans set split_at = now() where document_id = %s", (document_id,))
    return True


async def mark_unopened(conn: AsyncConnection, case_id: uuid.UUID, document_id: uuid.UUID, reason: str) -> None:
    """F2: the file could not be opened (`locked` or `damaged`, or `too_many_pages` over a page cap, DP-04). It gets
    no pages and is not tried again."""
    await conn.execute("update app.documents set unreadable_reason = %s where id = %s", (reason, document_id))
    cur = await conn.execute(
        "select 1 from app.document_scans where document_id = %s and first_page_no is not null", (document_id,)
    )
    if await cur.fetchone() is None:
        await add_pages(conn, case_id, document_id, 0)
    else:  # the one pass numbered it: its page count is set once, and the numbers reserved for it are not used again
        await mark_split(conn, document_id)


async def mark_damaged(conn: AsyncConnection, document_id: uuid.UUID) -> None:
    """A document whose cuts keep timing out: listed as damaged and left alone (its pages already made stay)."""
    await conn.execute("update app.documents set unreadable_reason = 'damaged' where id = %s", (document_id,))


async def unopened_documents(conn: AsyncConnection, case_id: uuid.UUID) -> list[tuple[uuid.UUID, str]]:
    """Files that could not be opened, as (id, filename), oldest first."""
    cur = await conn.execute(
        "select id, filename from app.documents"
        " where bundle_id = (select bundle_id from app.cases where id = %s) and unreadable_reason is not null"
        " order by created_at, id",
        (case_id,),
    )
    return [(r[0], r[1]) for r in await cur.fetchall()]


@dataclass(frozen=True)
class PageRow:
    id: uuid.UUID
    document_id: uuid.UUID
    bundle_page_no: int
    source_index: int
    rotation: int = 0


async def pages_without_image(conn: AsyncConnection, case_id: uuid.UUID) -> list[PageRow]:
    cur = await conn.execute(
        "select p.id, p.document_id, p.bundle_page_no,"
        " p.source_page_index, p.rotation"
        " from app.pages p where p.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and p.image_path is null"
        " and not exists (select 1 from app.documents d where d.id = p.document_id and d.unreadable_reason is not null)"
        " and not exists (select 1 from app.document_scans s where s.document_id = p.document_id and not s.clean)"
        " order by p.bundle_page_no",
        (case_id,),
    )
    return [PageRow(r[0], r[1], r[2], r[3], r[4]) for r in await cur.fetchall()]


async def read_again(conn: AsyncConnection, case_id: uuid.UUID, page_ids: list[uuid.UUID]) -> None:
    """The named pages (not quarantined) get new pictures and their words read again on the next run."""
    await conn.execute(
        "update app.pages set image_path = null, text_source = null"
        " where bundle_id = (select bundle_id from app.cases where id = %s) and id = any(%s) and not quarantined",
        (case_id, page_ids),
    )


async def read_typed_again(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> bool:
    """The page's words are taken again from the expert's typed-out text on the next run."""
    cur = await conn.execute(
        "update app.pages set text_source = null"
        " where bundle_id = (select bundle_id from app.cases where id = %s) and id = %s and not quarantined"
        " and transcribed_by_expert_text is not null returning id",
        (case_id, page_id),
    )
    return await cur.fetchone() is not None


@dataclass(frozen=True)
class ReadingState:
    rotation: int
    typed: bytes | None  # sealed: open with `transcription_purpose(page_id)`
    unreadable: bool
    handwriting: bool
    straightened: bool = False
    content_sha256: str | None = None  # the page file's SHA-256 when it was written (PV-07)
    first_reading: bool = False  # never read before and has its picture: a lost page cut again (migration 0076)


async def reading_state(conn: AsyncConnection, page_id: uuid.UUID) -> ReadingState:
    cur = await conn.execute(
        "select rotation, transcribed_by_expert_text, unreadable, handwriting, straightened, content_sha256,"
        " text_source is null and image_path is not null from app.pages where id = %s",
        (page_id,),
    )
    row = await cur.fetchone()
    assert row is not None
    return ReadingState(
        int(row[0]),
        None if row[1] is None else bytes(row[1]),
        bool(row[2]),
        bool(row[3]),
        bool(row[4]),
        row[5],
        bool(row[6]),
    )


async def set_straightened(conn: AsyncConnection, page_id: uuid.UUID, rotation: int) -> None:
    """The page is stored `rotation` degrees clockwise because its scan came in turned; it keeps its number."""
    await conn.execute("update app.pages set rotation = %s, straightened = true where id = %s", (rotation, page_id))


async def straightened_count(conn: AsyncConnection, case_id: uuid.UUID) -> int:
    cur = await conn.execute(
        "select count(*) from app.pages"
        " where bundle_id = (select bundle_id from app.cases where id = %s) and straightened and not quarantined",
        (case_id,),
    )
    row = await cur.fetchone()
    assert row is not None
    return int(row[0])


async def checked_facts(
    conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, crypto: CaseCrypto
) -> list[tuple[uuid.UUID, list[str], str | None, dict[str, list[str]]]]:
    """(fact, cited words, value, each field's words) for the page's facts that a new reading must carry: the checked
    ones, and any a served report cites, whatever its status (it stays, so it must go on naming the words that show it,
    rule 2). The value is opened."""
    cur = await conn.execute(
        f"select facts.id, facts.word_ids, facts.field_word_ids, {await value_columns(conn, 'facts')}"  # noqa: S608
        " from app.facts"
        " where page_id = %s and (status in ('verified', 'edited')"
        " or withdrawn_reason is null and " + cited_in_served_sql() + ") order by created_at",
        (page_id,),
    )
    return [
        (r[0], list(r[1]), await open_value(conn, crypto, case_id, r[0], r[3], r[4]), r[2])
        for r in await cur.fetchall()
    ]


async def settle_facts(
    conn: AsyncConnection,
    page_id: uuid.UUID,
    moved: dict[uuid.UUID, tuple[list[str], dict[str, float] | None, dict[str, list[str]]]],
) -> None:
    """After a page is read again: checked facts move onto their words in the new reading, unchecked
    suggestions are superseded (rejected), and the page is extracted again."""
    for fact_id, (word_ids, bbox, field_word_ids) in moved.items():
        await conn.execute(
            # The words that printed its date are gone with the old reading.
            "update app.facts set word_ids = %s, bbox = %s, date_word_ids = '{}', field_word_ids = %s where id = %s",
            (word_ids, Jsonb(bbox) if bbox is not None else None, Jsonb(field_word_ids), fact_id),
        )
    await conn.execute(
        "update app.facts set status = 'rejected', withdrawn_reason = 'reread'"
        " where page_id = %s and status = 'suggested' and not " + cited_in_served_sql(),
        (page_id,),
    )
    await forget_extraction(conn, [page_id])


async def forget_extraction(conn: AsyncConnection, page_ids: Sequence[uuid.UUID]) -> None:
    """The pages wait to be extracted, and what the lanes stored about their old reading no longer stands."""
    await conn.execute("update app.page_analysis set extracted_at = null where page_id = any(%s)", (list(page_ids),))
    await new_reading(conn, page_ids)


async def new_reading(conn: AsyncConnection, page_ids: Sequence[uuid.UUID]) -> None:
    """The lanes' stage results and open regions of these pages are superseded: the rows stay, a page with results
    counts one reading more, and every open region is closed. A page the lanes stored nothing for is left untouched."""
    cur = await conn.execute(
        "select distinct p.id from app.pages p join app.page_stage_results r"
        " on r.page_id = p.id and r.reading = p.reading where p.id = any(%s)",
        (list(page_ids),),
    )
    stored = [r[0] for r in await cur.fetchall()]
    cur = await conn.execute(
        "select 1 from app.page_regions where page_id = any(%s) and superseded_at is null limit 1", (list(page_ids),)
    )
    if not stored and await cur.fetchone() is None:
        return
    # A re-read or a reset holds this from its start (lock order); taken here for any other caller.
    await page_states.lock_bundle_revisions(conn)
    await conn.execute("update app.pages set reading = reading + 1 where id = any(%s)", (stored,))
    cur = await conn.execute(
        "update app.page_regions set superseded_at = now() where page_id = any(%s) and superseded_at is null"
        " returning id",
        (list(page_ids),),
    )
    if closed := [r[0] for r in await cur.fetchall()]:
        await page_states.record_region_changes(conn, closed)


async def document_to_read(conn: AsyncConnection, document_id: uuid.UUID) -> Document:
    """A stored document with what its upload recorded about its bytes, for the check before it is read (PV-07)."""
    cur = await conn.execute(
        "select d.id, d.storage_path, d.filename, d.sha256,"
        " (select max(u.chunk_count) from app.uploads u where u.document_id = d.id)"
        " from app.documents d where d.id = %s",
        (document_id,),
    )
    row = await cur.fetchone()
    assert row is not None and row[1]
    return Document(row[0], str(row[1]), str(row[2]), row[3], row[4])


# --- pages in another language (F37) --------------------------------------------------------------


async def set_language(conn: AsyncConnection, page_id: uuid.UUID, code: str | None) -> None:
    await conn.execute("update app.pages set language = %s where id = %s", (code, page_id))


async def has_page_languages(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    cur = await conn.execute(
        "select exists (select 1 from app.pages"
        " where bundle_id = (select bundle_id from app.cases where id = %s) and language is not null)",
        (case_id,),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def foreign_pages(conn: AsyncConnection, case_id: uuid.UUID, spoken: str) -> list[tuple[uuid.UUID, int, str]]:
    """Pages whose language is known and is not the pack's, in page order."""
    cur = await conn.execute(
        "select id, bundle_page_no, language from app.pages"
        " where bundle_id = (select bundle_id from app.cases where id = %s)"
        " and language is not null and language <> %s order by bundle_page_no",
        (case_id, spoken),
    )
    return [(r[0], r[1], r[2]) for r in await cur.fetchall()]


# --- files that are not PDFs (F36) -----------------------------------------------------------------


async def part_depth(conn: AsyncConnection, document_id: uuid.UUID) -> int:
    """How many emails or zips the document sits inside."""
    cur = await conn.execute(
        "with recursive up(id, depth) as (select %s::uuid, 0 union all"
        " select p.parent_document_id, up.depth + 1 from app.document_parts p join up on p.document_id = up.id"
        " where up.depth < 50) select max(depth) from up",
        (document_id,),
    )
    row = await cur.fetchone()
    return int(row[0]) if row and row[0] is not None else 0


async def lock_upload_root(conn: AsyncConnection, document_id: uuid.UUID) -> uuid.UUID:
    """Locks the file this document was unpacked from, however deep (the document itself if it is the original),
    until the transaction ends, and returns its id. Splits of sibling files take turns here, so the unpack budget
    of one upload is read and spent by one of them at a time."""
    cur = await conn.execute(
        "with recursive up(id, depth) as (select %s::uuid, 0 union all"
        " select p.parent_document_id, up.depth + 1 from app.document_parts p join up on p.document_id = up.id"
        " where up.depth < 50) select id from up order by depth desc limit 1",
        (document_id,),
    )
    row = await cur.fetchone()
    root: uuid.UUID = row[0] if row else document_id
    await conn.execute("select 1 from app.documents where id = %s for no key update", (root,))
    return root


async def unpacked_so_far(conn: AsyncConnection, root_id: uuid.UUID, document_id: uuid.UUID) -> tuple[int, int]:
    """(files, bytes) already unpacked from one upload: the files under `root_id` that have nothing under them (an
    unopened or kept-whole zip counts as one file, an opened one is replaced by what came out of it), leaving out
    `document_id` and what it holds, which the caller is about to count afresh."""
    cur = await conn.execute(
        "with recursive tree(id) as (select %(root)s::uuid union all"
        " select p.document_id from app.document_parts p join tree t on p.parent_document_id = t.id),"
        " own(id) as (select %(doc)s::uuid union all"
        " select p.document_id from app.document_parts p join own o on p.parent_document_id = o.id)"
        " select count(*), coalesce(sum(dp.size), 0) from tree t join app.document_parts dp on dp.document_id = t.id"
        " where t.id not in (select id from own)"
        " and not exists (select 1 from app.document_parts c where c.parent_document_id = t.id)",
        {"root": root_id, "doc": document_id},
    )
    row = await cur.fetchone()
    return (int(row[0]), int(row[1])) if row else (0, 0)


def stored_name(name: str) -> str:
    """A file's name as kept on its document: no control characters (a NUL cannot be stored at all), at most 255
    characters, never empty. The name is only ever a label; it is not used as a path or a storage key."""
    clean = "".join(c for c in name if ord(c) >= 32 and ord(c) != 127).strip()[:255]
    return clean or "file"


async def received_day(conn: AsyncConnection, case_id: uuid.UUID) -> dt.date:
    """The day the bundle was received, by the one shared rule (N-005)."""
    return await fact_dates.received_day(conn, case_id)


async def add_part(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    parent_id: uuid.UUID,
    part_no: int,
    *,
    document_id: uuid.UUID,
    filename: str,
    media_type: str,
    sha256: str,
    storage_path: str,
    size: int | None = None,
    clean: bool = True,
    signature: str | None = None,
    scanned: bool = False,
) -> bool:
    """A file inside an email or a zip becomes a document of its own, once. False if already made."""
    cur = await conn.execute(
        "select 1 from app.document_parts where parent_document_id = %s and part_no = %s", (parent_id, part_no)
    )
    if await cur.fetchone() is not None:
        return False
    await conn.execute(
        "insert into app.documents (id, bundle_id, kind, filename, storage_path, sha256, received_on, obtained_how,"
        " bundle_version, uploaded_by)"
        " select %s, bundle_id, kind, %s, %s, %s, received_on, obtained_how, bundle_version, uploaded_by"
        " from app.documents where id = %s",
        (document_id, stored_name(filename), storage_path, sha256, parent_id),
    )
    await conn.execute(
        "insert into app.document_scans (document_id, bundle_id, clean, signature, sha256, size_bytes)"
        " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s)",
        (document_id, case_id, clean, signature, sha256 if scanned else None, size if scanned else None),
    )
    await conn.execute(
        "insert into app.document_parts (bundle_id, parent_document_id, document_id, part_no, media_type, size)"
        " values ((select bundle_id from app.cases where id = %s), %s, %s, %s, %s, %s)",
        (case_id, parent_id, document_id, part_no, media_type, size),
    )
    return True


async def set_media_type(conn: AsyncConnection, document_id: uuid.UUID, media_type: str) -> None:
    await conn.execute(
        "update app.document_scans set media_type = %s where document_id = %s", (media_type, document_id)
    )


async def add_exhibit(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    document_id: uuid.UUID,
    *,
    media_type: str,
    size: int,
    sha256: str,
    storage_path: str,
) -> None:
    await conn.execute(
        "insert into app.exhibits (bundle_id, document_id, media_type, size, sha256, storage_path)"
        " values ((select bundle_id from app.cases where id = %s), %s, %s, %s, %s, %s)"
        " on conflict (document_id) do nothing",
        (case_id, document_id, media_type, size, sha256, storage_path),
    )


@dataclass(frozen=True)
class ExhibitRow:
    id: uuid.UUID
    document_id: uuid.UUID
    filename: str
    media_type: str
    size: int
    part_of: uuid.UUID | None
    created_at: Any


async def exhibits(conn: AsyncConnection, case_id: uuid.UUID) -> list[ExhibitRow]:
    cur = await conn.execute(
        "select e.id, e.document_id, d.filename, e.media_type, e.size, p.parent_document_id, e.created_at"
        " from app.exhibits e join app.documents d on d.id = e.document_id"
        " left join app.document_parts p on p.document_id = e.document_id"
        " where e.bundle_id = (select bundle_id from app.cases where id = %s)"
        " order by e.created_at, d.filename",
        (case_id,),
    )
    return [ExhibitRow(*r) for r in await cur.fetchall()]


async def set_image(
    conn: AsyncConnection, page_id: uuid.UUID, image_path: str, content_sha256: str | None = None
) -> None:
    """Records the page image and, with it, the SHA-256 of the page file written (PV-07)."""
    await conn.execute(
        "update app.pages set image_path = %s, content_sha256 = coalesce(%s, content_sha256) where id = %s",
        (image_path, content_sha256, page_id),
    )


async def mark_lost(conn: AsyncConnection, page_id: uuid.UUID) -> None:
    """A page no parser child could cut or draw: listed as unreadable, image still unset so a later run cuts it."""
    await page_states.lock_bundle_revisions(conn)  # lock order: before any row is touched
    cur = await conn.execute(
        "update app.pages set unreadable = true where id = %s returning state, text_source is null", (page_id,)
    )
    row = await cur.fetchone()
    # not drawn: it has no words to be extracted, so it must not look done or still waiting
    if row is not None and row[1] and row[0] in ("cut", "words_available", "extracted", "checked"):
        await walk(conn, {page_id: ("failed", "ocr_failed")})


_IN_RANGE = (
    " and (%(first)s::int is null or {p}bundle_page_no >= %(first)s)"
    " and (%(last)s::int is null or {p}bundle_page_no <= %(last)s)"
)


async def pages_without_words(
    conn: AsyncConnection, case_id: uuid.UUID, *, first: int | None = None, last: int | None = None
) -> list[uuid.UUID]:
    """Pages with an image and no words yet; `first` and `last` (page numbers, both ends included) narrow it to a
    page-batch child's range (ADR 0038)."""
    cur = await conn.execute(
        "select id from app.pages"
        " where bundle_id = (select bundle_id from app.cases where id = %(case)s)"
        " and text_source is null and image_path is not null"
        " and not quarantined" + _IN_RANGE.format(p="") + " order by bundle_page_no",
        {"case": case_id, "first": first, "last": last},
    )
    return [r[0] for r in await cur.fetchall()]


async def pages_without_language(conn: AsyncConnection, case_id: uuid.UUID, min_words: int) -> list[uuid.UUID]:
    """Pages already read that have enough words to name a language but no language yet."""
    cur = await conn.execute(
        "select p.id from app.pages p"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and p.text_source is not null and p.language is null"
        " and not p.quarantined and (select count(*) from app.ocr_words w where w.page_id = p.id) >= %s"
        " order by p.bundle_page_no",
        (case_id, min_words),
    )
    return [r[0] for r in await cur.fetchall()]


async def batch_write_allowed(conn: AsyncConnection, batch_id: uuid.UUID, page_id: uuid.UUID) -> bool:
    """The first statement of every page write of a page-batch child (ADR 0038, F64). False means: write nothing.

    Lock order: the revision locks of a case processed progressively, the batch's run row `for share` (a purge takes
    the case's run rows `for update` and so waits for the write), then the page row `for share` (a quarantine
    confirm takes it `for update`). The quarantine status is read in a later statement, once both locks are held, so
    a confirm that committed meanwhile is seen. Refused when the run is missing or closed, or the page is gone,
    outside the batch's page range, superseded, set aside as quarantined or a confirmed or deleted quarantine."""
    await lock_if_progressive(conn)
    cur = await conn.execute(
        "select 1 from app.pipeline_batches b join app.pipeline_runs r on r.job_id = b.run_job_id"
        " where b.id = %s and r.closed_at is null and r.state <> 'closed' for share of r",
        (batch_id,),
    )
    if await cur.fetchone() is None:
        return False
    cur = await conn.execute(
        "select 1 from app.pages p join app.pipeline_batches b on b.id = %s"
        " where p.id = %s and p.bundle_page_no between b.first_page_no and b.last_page_no"
        " and not p.quarantined and p.superseded_by_page_id is null for share of p",
        (batch_id, page_id),
    )
    if await cur.fetchone() is None:
        return False
    cur = await conn.execute(
        "select exists (select 1 from app.page_quarantines where page_id = %s and status in ('confirmed', 'purged'))",
        (page_id,),
    )
    row = await cur.fetchone()
    return not (row and row[0])


async def batch_run_open(conn: AsyncConnection, batch_id: uuid.UUID) -> bool:
    """Whether the batch's run still exists and is open: told apart from one refused page after a refused guard, so
    a child whose run is gone ends its step instead of reading on (every further call would be wasted)."""
    cur = await conn.execute(
        "select 1 from app.pipeline_batches b join app.pipeline_runs r on r.job_id = b.run_job_id"
        " where b.id = %s and r.closed_at is null and r.state <> 'closed'",
        (batch_id,),
    )
    return await cur.fetchone() is not None


WordRow = tuple[uuid.UUID, uuid.UUID, int, str, bytes, list[float], float, bool, bool, str]


async def store_words(
    conn: AsyncConnection,
    page_id: uuid.UUID,
    rows: list[WordRow],
    *,
    source: str,
    confidence: float,
    handwriting: bool,
    unreadable: bool,
    size: tuple[float, float] | None = None,
    read_failure: str | None = None,
) -> None:
    await conn.execute("delete from app.ocr_words where page_id = %s", (page_id,))
    # Word ids are places on the page: the expert's readings of the old words (slice B, decision 0018)
    # would sit on the new ones, so each is marked replaced with the words, in the same transaction.
    await conn.execute(
        "update app.word_corrections set superseded_at = now() where page_id = %s and superseded_at is null",
        (page_id,),
    )
    # Position 2 of each row was case_id; replace with bundle_id resolved from the page.
    cur0 = await conn.execute("select bundle_id from app.pages where id = %s", (page_id,))
    brow = await cur0.fetchone()
    bundle_id = brow[0] if brow else None
    patched = [(r[0], bundle_id, *r[2:]) for r in rows]
    async with conn.cursor() as cur:
        await cur.executemany(
            "insert into app.ocr_words"
            " (page_id, bundle_id, n, word_id, text, polygon, confidence, handwritten, struck, source)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            patched,
        )
    await conn.execute(
        "update app.pages set text_source = %s, ocr_confidence = %s, handwriting = %s, unreadable = %s where id = %s",
        (source, confidence, handwriting, unreadable, page_id),
    )
    if size is None:  # the expert's own transcription replaces any failed reading
        await conn.execute("update app.page_analysis set read_failure = null where page_id = %s", (page_id,))
    else:
        await conn.execute(
            "insert into app.page_analysis (page_id, bundle_id, stage, word_count, width, height, read_failure)"
            " select id, bundle_id, 'ocr', %s, %s, %s, %s from app.pages where id = %s"
            " on conflict (page_id) do update set stage = excluded.stage, word_count = excluded.word_count,"
            " width = excluded.width, height = excluded.height, read_failure = excluded.read_failure,"
            " updated_at = now()",
            (len(rows), size[0], size[1], read_failure, page_id),
        )


async def set_pages_declared(conn: AsyncConnection, document_id: uuid.UUID, declared: int | None) -> None:
    """The page count the PDF itself states (PV-11), to set against the pages numbered from it."""
    await conn.execute("update app.documents set pages_declared = %s where id = %s", (declared, document_id))


async def page_shortfalls(conn: AsyncConnection, case_id: uuid.UUID) -> list[dict[str, Any]]:
    """Files whose stated page count is higher than the pages numbered from them: pages that may be missing."""
    cur = await conn.execute(
        "select id, filename, pages_declared, pages from app.documents"
        " where bundle_id = (select bundle_id from app.cases where id = %s)"
        " and pages_declared is not null and pages_declared > pages order by created_at, id",
        (case_id,),
    )
    return [{"document_id": r[0], "filename": r[1], "declared": r[2], "found": r[3]} for r in await cur.fetchall()]


async def read_failure(conn: AsyncConnection, page_id: uuid.UUID) -> str | None:
    """Why the page has no words, if its reading failed (`ocr_failed`, `altered`); None for a page read as it is."""
    cur = await conn.execute("select read_failure from app.page_analysis where page_id = %s", (page_id,))
    row = await cur.fetchone()
    return None if row is None else row[0]


async def case_codes(conn: AsyncConnection, case_id: uuid.UUID) -> dict[str, str]:
    """The case's pack codes (`jurisdiction`, `case_type`, `specialty`)."""
    cur = await conn.execute("select jurisdiction, case_type, specialty from app.cases where id = %s", (case_id,))
    row = await cur.fetchone()
    if row is None:
        raise LookupError("case not found")
    return {"jurisdiction": row[0], "case_type": row[1], "specialty": row[2]}


async def pages_to_extract(
    conn: AsyncConnection, case_id: uuid.UUID, *, first: int | None = None, last: int | None = None
) -> list[tuple[uuid.UUID, int]]:
    """Pages with their words read, not set aside as copies, and not yet extracted, with their
    bundle page number (T-07b batches pages by number, so the model is told which is which).
    `first` and `last` narrow it to a page-batch child's range."""
    cur = await conn.execute(
        "select p.id, p.bundle_page_no from app.pages p left join app.page_analysis a on a.page_id = p.id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %(case)s)"
        " and p.text_source is not null and "
        + NOT_SET_ASIDE
        + " and not p.quarantined and a.extracted_at is null"
        + _IN_RANGE.format(p="p.")
        + " order by p.bundle_page_no",
        {"case": case_id, "first": first, "last": last},
    )
    return [(r[0], r[1]) for r in await cur.fetchall()]


async def unread_page_numbers(conn: AsyncConnection, case_id: uuid.UUID) -> list[int]:
    """Pages of the records the processing has not finished: no words yet, or words not yet extracted. Copies,
    suggested ones too, and pages set aside are not pages to read (U-015, WRONG-008)."""
    cur = await conn.execute(
        "select p.bundle_page_no from app.pages p left join app.page_analysis a on a.page_id = p.id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) and not p.quarantined and "
        + NOT_SET_ASIDE
        + " and not "
        + SHOWN_AS_COPY
        + " and "
        + _UNREAD
        + " order by p.bundle_page_no",
        (case_id,),
    )
    return [int(r[0]) for r in await cur.fetchall()]


async def unread_copy_count(conn: AsyncConnection, case_id: uuid.UUID) -> int:
    """The copies nobody has confirmed that `unread_page_numbers` leaves out: the records transcript still waits for
    them, so the screen offers to read them, without calling them missed."""
    cur = await conn.execute(
        "select count(*) from app.pages p left join app.page_analysis a on a.page_id = p.id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) and not p.quarantined and "
        + NOT_SET_ASIDE
        + " and "
        + SHOWN_AS_COPY
        + " and "
        + _UNREAD,
        (case_id,),
    )
    row = await cur.fetchone()
    return int(row[0]) if row else 0


async def no_fact_pages(conn: AsyncConnection, case_id: uuid.UUID) -> tuple[list[int], list[int]]:
    """Page numbers with no facts, as (read failed, nothing found). Pages still waiting to be read are
    `unread_page_numbers`. A fact the expert rejected was still listed; one a re-read took back, or a
    second copy of the same fact, was not. A split page keeps counting as listed: its two halves list what it said."""
    cur = await conn.execute(
        "select p.bundle_page_no, p.unreadable or a.extracted_at is null or a.entries_failed_at is not null"
        " or coalesce(a.reason, '') in ('ocr_failed', 'altered', 'invalid_output', 'not_in_words')"
        " from app.pages p left join app.page_analysis a on a.page_id = p.id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) and not p.quarantined and "
        + NOT_SET_ASIDE
        + " and not "
        + SHOWN_AS_COPY
        + " and (a.extracted_at is not null or (p.unreadable and p.image_path is null))"
        " and not exists (select 1 from app.facts f where f.page_id = p.id"
        " and coalesce(f.withdrawn_reason, '') not in ('replaced', 'reread', 'duplicate'))"
        " order by p.bundle_page_no",
        (case_id,),
    )
    rows = await cur.fetchall()
    return [int(n) for n, failed in rows if failed], [int(n) for n, failed in rows if not failed]


@dataclass(frozen=True)
class StoredWord:
    word_id: str
    sealed: bytes
    polygon: list[float]
    struck: bool
    handwritten: bool = False


async def words_of(conn: AsyncConnection, page_id: uuid.UUID) -> list[StoredWord]:
    cur = await conn.execute(
        "select word_id, text, polygon, struck, handwritten from app.ocr_words where page_id = %s order by n",
        (page_id,),
    )
    return [StoredWord(r[0], bytes(r[1]), list(r[2]), bool(r[3]), bool(r[4])) for r in await cur.fetchall()]


async def word_confidences(conn: AsyncConnection, page_id: uuid.UUID) -> dict[str, float]:
    cur = await conn.execute("select word_id, confidence from app.ocr_words where page_id = %s", (page_id,))
    return {r[0]: float(r[1]) for r in await cur.fetchall()}


async def previous_page_words(
    conn: AsyncConnection, page_id: uuid.UUID, limit: int
) -> tuple[uuid.UUID, list[StoredWord]] | None:
    """The first `limit` words of the page before this one in the same document, if it has any."""
    cur = await conn.execute(
        "select q.id from app.pages p join app.pages q on q.document_id = p.document_id"
        " and q.bundle_page_no = p.bundle_page_no - 1 where p.id = %s and not q.quarantined",
        (page_id,),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    cur = await conn.execute(
        "select word_id, text, polygon, struck, handwritten from app.ocr_words where page_id = %s"
        " and not struck order by n limit %s",
        (row[0], limit),
    )
    words = [StoredWord(r[0], bytes(r[1]), list(r[2]), bool(r[3]), bool(r[4])) for r in await cur.fetchall()]
    return (row[0], words) if words else None


async def page_size(conn: AsyncConnection, page_id: uuid.UUID) -> tuple[float, float] | None:
    cur = await conn.execute("select width, height from app.page_analysis where page_id = %s", (page_id,))
    row = await cur.fetchone()
    return (float(row[0]), float(row[1])) if row and row[0] and row[1] else None


@dataclass(frozen=True)
class NewFact:
    kind: str
    fields: dict[str, Any]
    value: str
    word_ids: list[str]
    bbox: dict[str, float]
    event_date: dt.date | None = None
    date_basis: str | None = None
    date_word_ids: Sequence[str] = ()  # the words that print the date
    doubtful: bool = False  # kept, but flagged "Please check": what it joins may not belong together
    lane: LaneColumns | None = None  # how a lane read it (ADR 0049); None on the one-call path


@dataclass(frozen=True)
class LaneColumns:
    """The columns of migration 0170: word ids, field names, codes and answer ids only."""

    model_id: str
    occurrence_id: str
    entry_anchor: str
    field_word_ids: Mapping[str, Sequence[str]]
    alternate_word_ids: Mapping[str, Sequence[Sequence[str]]]
    conflict_word_ids: Mapping[str, Sequence[Sequence[str]]]
    answer_ids: Sequence[uuid.UUID]
    needs_resolution: Sequence[str]
    opening_anchor: str | None = None


def fact_key(kind: str, value: str, word_ids: Iterable[str], fields: Mapping[str, Any]) -> tuple[Any, ...]:
    """What makes two facts of one answer the same: kind, value, words and details (blank details do not count, nor do
    case and spacing of the value)."""
    details = {k: v for k, v in fields.items() if v not in (None, "")}
    return kind, " ".join(value.split()).casefold(), frozenset(word_ids), json.dumps(details, sort_keys=True)


def _each_once(facts: list[NewFact]) -> list[NewFact]:
    """The facts without those an answer lists again: the same `fact_key` and date. The first stays. Any difference
    makes another fact."""
    seen: dict[tuple[Any, ...], NewFact] = {}
    for f in facts:
        where = id(f) if f.lane else None  # the lanes' merge has already said which are one record
        key = (fact_key(f.kind, f.value, f.word_ids, f.fields), f.event_date, f.date_basis, where)
        first = seen.setdefault(key, f)
        if f.doubtful and not first.doubtful:  # one doubt is enough
            seen[key] = replace(first, doubtful=True)
    return list(seen.values())


@dataclass(frozen=True)
class NewEntry:
    kind: str
    first_n: int
    last_n: int
    author_role: str | None = None
    specialty: str | None = None
    event_date: dt.date | None = None
    date_basis: str | None = None


async def _put_entries(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    entries: list[NewEntry],
    rejected: int,
    version: str,
) -> None:
    """Replaces the page's entries and marks them read, so a rerun gives the same rows (never doubled)."""
    await conn.execute("delete from app.record_entries where page_id = %s", (page_id,))
    async with conn.cursor() as cur:
        await cur.executemany(
            "insert into app.record_entries (page_id, bundle_id, kind, first_n, last_n, author_role, specialty,"
            " event_date, date_basis, extraction_version) values"
            " (%s, (select bundle_id from app.pages where id = %s), %s, %s, %s, %s, %s, %s, %s, %s)",
            [
                (
                    page_id,
                    page_id,
                    e.kind,
                    e.first_n,
                    e.last_n,
                    e.author_role,
                    e.specialty,
                    e.event_date,
                    e.date_basis,
                    version,
                )
                for e in entries
            ],
        )
    await conn.execute(
        "update app.page_analysis set entries_extracted_at = now(), entries_failed_at = null, entries_rejected = %s,"
        " updated_at = now()"
        " where page_id = %s",
        (rejected, page_id),
    )


async def store_entries(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    entries: list[NewEntry],
    *,
    rejected: int,
    version: str,
) -> None:
    """The entries job's write: entries only; the page's facts and notes are left as they are."""
    await _put_entries(conn, case_id, page_id, entries, rejected, version)


async def pages_to_read_entries(conn: AsyncConnection, case_id: uuid.UUID) -> list[uuid.UUID]:
    """Extracted pages whose entries have not been read (a case read before entries existed)."""
    cur = await conn.execute(
        "select p.id from app.pages p join app.page_analysis a on a.page_id = p.id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and a.extracted_at is not null and a.entries_extracted_at is null"
        " and a.entries_failed_at is null and not p.quarantined order by p.bundle_page_no",
        (case_id,),
    )
    return [r[0] for r in await cur.fetchall()]


async def leave_entries_for_person(conn: AsyncConnection, page_id: uuid.UUID) -> None:
    """The entries could not be read after the retry: not marked read, flagged `needs_human`."""
    await conn.execute(
        "update app.page_analysis set needs_human = true, reason = coalesce(reason, 'invalid_output'),"
        " entries_failed_at = now(), updated_at = now() where page_id = %s",
        (page_id,),
    )


async def has_entries(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    cur = await conn.execute(
        "select 1 from app.record_entries where bundle_id = (select bundle_id from app.cases where id = %s) limit 1",
        (case_id,),
    )
    return await cur.fetchone() is not None


async def store_extraction(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    *,
    source_type: str | None,
    facts: list[NewFact],
    sealed: bytes | None,
    needs_human: bool,
    reason: str | None,
    task: str,
    model_id: str,
    prompt_version: str,
    printed_dates: list[dt.date] | None = None,
    availability_evidence: list[dict[str, Any]] | None = None,
    entries: list[NewEntry] | None = None,
    entries_rejected: int = 0,
    refusal_codes: list[str] | None = None,
    crypto: CaseCrypto | None = None,
) -> list[uuid.UUID]:
    """The page's facts and reading. Returns the new facts' ids, in the order given. Each value is sealed with the
    case key (`crypto`; the cell's own if none is given), after the provenance check the caller has run on the plain
    words."""
    new = [(uuid.uuid4(), f) for f in _each_once(facts)]
    column = "value"
    values: list[str | bytes] = [f.value for _, f in new]
    if new and await sealing_ready(conn):
        crypto = crypto or CaseCrypto(key_provider_from_env())
        column = "value_sealed"
        values = [await seal_value(conn, crypto, case_id, i, f.value) for i, f in new]
    async with conn.cursor() as cur:
        await cur.executemany(
            f"insert into app.facts (id, case_id, page_id, kind, fields, {column}, word_ids, bbox, event_date,"  # noqa: S608
            " date_basis, date_word_ids, model_task, model_id, prompt_version, occurrence_id, entry_anchor,"
            " field_word_ids, alternate_word_ids, conflict_word_ids, answer_ids, needs_resolution, opening_anchor)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [
                (
                    fact_id,
                    case_id,
                    page_id,
                    f.kind,
                    Jsonb(f.fields),
                    value,
                    f.word_ids,
                    Jsonb(f.bbox),
                    f.event_date,
                    f.date_basis,
                    list(f.date_word_ids),
                    task,
                    f.lane.model_id if f.lane else model_id,
                    prompt_version,
                    *_lane_values(f.lane),
                )
                for (fact_id, f), value in zip(new, values, strict=True)
            ],
        )
    doubtful = [fact_id for fact_id, f in new if f.doubtful]
    if doubtful:
        await flag_for_recheck(conn, case_id, doubtful)
    if source_type is not None:
        await conn.execute("update app.pages set source_type = %s where id = %s", (source_type, page_id))
    await conn.execute(
        "insert into app.page_analysis (page_id, bundle_id, stage, extraction, needs_human, reason, model_id,"
        " printed_dates, availability_evidence, extracted_at, refusal_codes)"
        " values (%s, (select bundle_id from app.pages where id = %s), 'extract', %s, %s, %s, %s, %s, %s, now(), %s)"
        " on conflict (page_id) do update set stage = excluded.stage, extraction = excluded.extraction,"
        " needs_human = excluded.needs_human, reason = excluded.reason, model_id = excluded.model_id,"
        " printed_dates = excluded.printed_dates, availability_evidence = excluded.availability_evidence,"
        " extracted_at = excluded.extracted_at, refusal_codes = excluded.refusal_codes, updated_at = now()",
        (
            page_id,
            page_id,
            sealed,
            needs_human,
            reason,
            model_id,
            printed_dates or [],
            Jsonb(availability_evidence or []),
            refusal_codes or None,
        ),
    )
    if entries is not None:
        await _put_entries(conn, case_id, page_id, entries, entries_rejected, prompt_version)
    else:  # the model gave no usable answer: the page stays unread, for a person
        await conn.execute("update app.page_analysis set entries_failed_at = now() where page_id = %s", (page_id,))
    return [fact_id for fact_id, _ in new]


def _lane_values(lane: LaneColumns | None) -> tuple[Any, ...]:
    """How a lane read the fact; on the one-call path, the columns' own empty values."""
    if lane is None:
        return None, None, Jsonb({}), Jsonb({}), Jsonb({}), [], [], None
    return (
        lane.occurrence_id,
        lane.entry_anchor,
        Jsonb(dict(lane.field_word_ids)),
        Jsonb(dict(lane.alternate_word_ids)),
        Jsonb(dict(lane.conflict_word_ids)),
        list(lane.answer_ids),
        list(lane.needs_resolution),
        lane.opening_anchor,
    )


# Copies set aside (increment 5) -----------------------------------------------------------------


def stored_by(pages: str = "p") -> str:
    """A SQL condition for the pages whose picture this case stored (the parameter is the case id as text). A case
    opens only its own files and words, so it hashes and compares only these (ADR 0034: a bundle can be shared)."""
    return f"split_part({pages}.image_path, '/', 2) = %s"


async def pages_to_hash(conn: AsyncConnection, case_id: uuid.UUID) -> list[uuid.UUID]:
    """This case's pages with their words read and no picture or word hash yet."""
    cur = await conn.execute(
        "select a.page_id from app.page_analysis a join app.pages p on p.id = a.page_id"
        " where a.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and a.word_count is not null and a.phash is null and not p.quarantined and "
        + stored_by()
        + " order by p.bundle_page_no",
        (case_id, str(case_id)),
    )
    return [r[0] for r in await cur.fetchall()]


NO_HASH_STEP = "nohash_"  # a `job_steps` row per page this job could not hash


async def unhashable_pages(conn: AsyncConnection, job_id: uuid.UUID) -> set[uuid.UUID]:
    """The pages this job has already failed to hash."""
    cur = await conn.execute(
        "select step from app.job_steps where job_id = %s and starts_with(step, %s)", (job_id, NO_HASH_STEP)
    )
    return {uuid.UUID(r[0].removeprefix(NO_HASH_STEP)) for r in await cur.fetchall()}


async def store_hashes(
    conn: AsyncConnection, page_id: uuid.UUID, picture: int, words: list[int], typed_words: int
) -> None:
    await conn.execute(
        "update app.page_analysis set phash = %s, minhash = %s, typed_words = %s, updated_at = now()"
        " where page_id = %s",
        (picture, words, typed_words, page_id),
    )


@dataclass(frozen=True)
class CopyState:
    page_id: uuid.UUID
    page_no: int
    picture: int | None
    words: list[int] | None
    typed_words: int
    checked: bool
    copy_of: uuid.UUID | None
    status: str | None


async def copy_states(conn: AsyncConnection, case_id: uuid.UUID) -> list[CopyState]:
    cur = await conn.execute(
        "select p.id, p.bundle_page_no, a.phash, a.minhash, coalesce(a.typed_words, 0),"
        " a.duplicate_checked_at is not null, p.duplicate_of_page_id, a.duplicate_status"
        " from app.pages p join app.page_analysis a on a.page_id = p.id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and not p.quarantined order by p.bundle_page_no",
        (case_id,),
    )
    return [
        CopyState(r[0], r[1], r[2], list(r[3]) if r[3] is not None else None, r[4], r[5], r[6], r[7])
        for r in await cur.fetchall()
    ]


async def pages_stored_by(conn: AsyncConnection, case_id: uuid.UUID) -> set[uuid.UUID]:
    cur = await conn.execute(
        "select p.id from app.pages p where p.bundle_id = (select bundle_id from app.cases where id = %s) and "
        + stored_by(),
        (case_id, str(case_id)),
    )
    return {r[0] for r in await cur.fetchall()}


async def set_aside(conn: AsyncConnection, copies: dict[uuid.UUID, uuid.UUID]) -> None:
    """Each copy points at the page it copies; nothing on it is removed.

    A page hashed late may already have copies of its own. A copy never points at a copy: those the software only
    suggested move to the new original; if a person has said something of one, the page is left as it is."""
    for page_id, original in copies.items():
        cur = await conn.execute(
            "select 1 from app.pages c join app.page_analysis a on a.page_id = c.id"
            " where c.duplicate_of_page_id = %s"
            " and (coalesce(a.duplicate_status, '') <> 'suggested' or a.duplicate_by is not null)",
            (page_id,),
        )
        if await cur.fetchone() is not None:
            continue
        await conn.execute(
            "update app.pages set duplicate_of_page_id = %s where duplicate_of_page_id = %s", (original, page_id)
        )
        await conn.execute("update app.pages set duplicate_of_page_id = %s where id = %s", (original, page_id))
        await conn.execute(
            "update app.page_analysis set duplicate_status = 'suggested', updated_at = now() where page_id = %s",
            (page_id,),
        )


async def mark_checked(conn: AsyncConnection, page_ids: list[uuid.UUID]) -> None:
    await conn.execute(
        "update app.page_analysis set duplicate_checked_at = now(), updated_at = now()"
        " where page_id = any(%s) and duplicate_checked_at is null",
        (page_ids,),
    )


@dataclass(frozen=True)
class Copy:
    page_id: uuid.UUID
    page_no: int
    copy_of_page_id: uuid.UUID | None
    copy_of_page_no: int | None
    status: str
    version: int


_COPY = (
    "select p.id, p.bundle_page_no, o.id, o.bundle_page_no, coalesce(a.duplicate_status, 'suggested'),"
    " coalesce(a.duplicate_version, 0)"
    " from app.pages p left join app.pages o on o.id = p.duplicate_of_page_id"
    " left join app.page_analysis a on a.page_id = p.id"
)


async def copies(conn: AsyncConnection, case_id: uuid.UUID) -> list[Copy]:
    cur = await conn.execute(
        _COPY + " where p.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and p.duplicate_of_page_id is not null order by p.bundle_page_no",
        (case_id,),
    )
    return [Copy(*r) for r in await cur.fetchall()]


async def copy_review(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> Copy | None:
    """The page's review state; a page never set aside has status `kept` or none (see `review_copy`)."""
    cur = await conn.execute(
        "select p.id, p.bundle_page_no, o.id, o.bundle_page_no, a.duplicate_status, coalesce(a.duplicate_version, 0)"
        " from app.pages p left join app.pages o on o.id = p.duplicate_of_page_id"
        " left join app.page_analysis a on a.page_id = p.id"
        " where p.id = %s and p.bundle_id = (select bundle_id from app.cases where id = %s)",
        (page_id, case_id),
    )
    row = await cur.fetchone()
    return Copy(row[0], row[1], row[2], row[3], row[4] or "", row[5]) if row else None


async def review_copy(
    conn: AsyncConnection, page_id: uuid.UUID, status: str, person_id: uuid.UUID, version: int
) -> int | None:
    """Record the review if `version` is still current; the new version, or None if it moved on."""
    cur = await conn.execute(
        "update app.page_analysis set duplicate_status = %s, duplicate_by = %s, duplicate_at = now(),"
        " duplicate_version = duplicate_version + 1, updated_at = now()"
        " where page_id = %s and duplicate_version = %s returning duplicate_version",
        (status, person_id, page_id, version),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    if status == "kept":
        await conn.execute("update app.pages set duplicate_of_page_id = null where id = %s", (page_id,))
    return int(row[0])


async def set_aside_as_copy(
    conn: AsyncConnection, page_id: uuid.UUID, original: uuid.UUID, status: str, person_id: uuid.UUID
) -> int | None:
    """Point the page at the page it copies and record who decided; the new version, None if it has no notes row."""
    cur = await conn.execute(
        "update app.page_analysis set duplicate_status = %s, duplicate_by = %s, duplicate_at = now(),"
        " duplicate_version = coalesce(duplicate_version, 0) + 1, updated_at = now()"
        " where page_id = %s returning duplicate_version",
        (status, person_id, page_id),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    await conn.execute("update app.pages set duplicate_of_page_id = %s where id = %s", (original, page_id))
    return int(row[0])


async def page_id_of(conn: AsyncConnection, case_id: uuid.UUID, page_no: int) -> uuid.UUID | None:
    cur = await conn.execute(
        "select id from app.pages"
        " where bundle_id = (select bundle_id from app.cases where id = %s)"
        " and bundle_page_no = %s and image_path is not null and not quarantined",
        (case_id, page_no),
    )
    row = await cur.fetchone()
    return row[0] if row else None


# Record gaps and missing documents (increment 6) --------------------------------------------------


async def gap_pages(conn: AsyncConnection, case_id: uuid.UUID) -> list[gaps.Page]:
    """Every page not set aside as a copy, with its printed dates and its facts' kinds and dates."""
    cur = await conn.execute(
        "select p.id, p.bundle_page_no, p.source_type, coalesce(a.printed_dates, '{}'),"
        " coalesce(array_agg(f.kind) filter (where f.id is not null), '{}'),"
        " coalesce(array_agg(f.event_date) filter (where f.id is not null), '{}')"
        " from app.pages p left join app.page_analysis a on a.page_id = p.id"
        " left join app.facts f on f.page_id = p.id and f.status <> 'rejected'"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and " + NOT_SET_ASIDE + " and not p.quarantined"
        " group by p.id, p.bundle_page_no, p.source_type, a.printed_dates order by p.bundle_page_no",
        (case_id,),
    )
    return [
        gaps.Page(
            page_id=r[0],
            page_no=r[1],
            source_type=r[2],
            printed=tuple(r[3]),
            facts=tuple(zip(r[4], r[5], strict=True)),
        )
        for r in await cur.fetchall()
    ]


async def store_gaps(conn: AsyncConnection, case_id: uuid.UUID, found: list[gaps.Gap]) -> None:
    """Keep the case's unreviewed gaps equal to `found`; a gap the expert reviewed is left as it is."""
    for gap in found:
        await conn.execute(
            "insert into app.record_gaps (case_id, source_type, fact_kind, gap_start, gap_end, last_page_id)"
            " values (%s, %s, %s, %s, %s, %s) on conflict (case_id, source_type, fact_kind) do update set"
            " gap_start = excluded.gap_start, gap_end = excluded.gap_end, last_page_id = excluded.last_page_id,"
            " updated_at = now() where app.record_gaps.confirmed is null and (app.record_gaps.gap_start,"
            " app.record_gaps.gap_end, app.record_gaps.last_page_id) is distinct from"
            " (excluded.gap_start, excluded.gap_end, excluded.last_page_id)",
            (case_id, gap.source_type, gap.fact_kind, gap.gap_start, gap.gap_end, gap.last_page_id),
        )
    await conn.execute(
        "delete from app.record_gaps where case_id = %s and confirmed is null"
        " and not (source_type || chr(31) || fact_kind = any(%s::text[]))",
        (case_id, [f"{g.source_type}\x1f{g.fact_kind}" for g in found]),
    )


async def pages_to_match(conn: AsyncConnection, case_id: uuid.UUID) -> list[tuple[uuid.UUID, int]]:
    """Pages read by the model whose references are not matched yet, copies left out."""
    cur = await conn.execute(
        "select p.id, p.bundle_page_no from app.pages p join app.page_analysis a on a.page_id = p.id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and a.extracted_at is not null and a.references_checked_at is null"
        " and " + NOT_SET_ASIDE + " and not p.quarantined order by p.bundle_page_no",
        (case_id,),
    )
    return [(r[0], r[1]) for r in await cur.fetchall()]


async def sealed_extraction(conn: AsyncConnection, page_id: uuid.UUID) -> bytes | None:
    cur = await conn.execute("select extraction from app.page_analysis where page_id = %s", (page_id,))
    row = await cur.fetchone()
    return bytes(row[0]) if row and row[0] is not None else None


async def page_numbers(conn: AsyncConnection, case_id: uuid.UUID) -> set[int]:
    cur = await conn.execute(
        "select bundle_page_no from app.pages where bundle_id = (select bundle_id from app.cases where id = %s)",
        (case_id,),
    )
    return {int(r[0]) for r in await cur.fetchall()}


async def page_numbers_by_id(conn: AsyncConnection, case_id: uuid.UUID) -> dict[uuid.UUID, int]:
    """Each page's number in the bundle, for logs that name pages by number (never by text)."""
    cur = await conn.execute(
        "select id, bundle_page_no from app.pages where bundle_id = (select bundle_id from app.cases where id = %s)",
        (case_id,),
    )
    return {r[0]: int(r[1]) for r in await cur.fetchall()}


@dataclass(frozen=True)
class NewMissing:
    id: uuid.UUID
    reference_key: str
    word_ids: list[str]
    sealed: bytes
    reference_date: dt.date | None
    confidence: float | None


async def add_missing(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, items: list[NewMissing]) -> None:
    """Add the page's missing items (once each) and mark its references matched."""
    for item in items:
        await conn.execute(
            "insert into app.missing_items (id, case_id, citing_page_id, reference_key, word_ids, description,"
            " reference_date, confidence) values (%s, %s, %s, %s, %s, %s, %s, %s)"
            " on conflict (citing_page_id, reference_key) do nothing",
            (
                item.id,
                case_id,
                page_id,
                item.reference_key,
                item.word_ids,
                item.sealed,
                item.reference_date,
                item.confidence,
            ),
        )
    await conn.execute(
        "update app.page_analysis set references_checked_at = now(), updated_at = now() where page_id = %s",
        (page_id,),
    )


@dataclass(frozen=True)
class MissingItem:
    id: uuid.UUID
    citing_page_id: uuid.UUID
    citing_page_no: int
    word_ids: list[str]
    description: bytes
    reference_date: dt.date | None
    status: str
    reason: bytes | None
    received_page_id: uuid.UUID | None
    received_page_no: int | None
    version: int
    created_at: dt.datetime


_MISSING = (
    "select m.id, m.citing_page_id, c.bundle_page_no, m.word_ids, m.description, m.reference_date, m.status,"
    " m.reason, m.received_page_id, r.bundle_page_no, m.version, m.created_at"
    " from app.missing_items m join app.pages c on c.id = m.citing_page_id"
    " left join app.pages r on r.id = m.received_page_id"
)


def _item(r: Any) -> MissingItem:
    return MissingItem(
        r[0],
        r[1],
        r[2],
        list(r[3]),
        bytes(r[4]),
        r[5],
        r[6],
        bytes(r[7]) if r[7] is not None else None,
        r[8],
        r[9],
        r[10],
        r[11],
    )


async def missing_items(conn: AsyncConnection, case_id: uuid.UUID) -> list[MissingItem]:
    cur = await conn.execute(_MISSING + " where m.case_id = %s order by c.bundle_page_no, m.reference_key", (case_id,))
    return [_item(r) for r in await cur.fetchall()]


async def missing_item(conn: AsyncConnection, case_id: uuid.UUID, item_id: uuid.UUID) -> MissingItem | None:
    cur = await conn.execute(_MISSING + " where m.case_id = %s and m.id = %s", (case_id, item_id))
    row = await cur.fetchone()
    return _item(row) if row else None


async def page_added_after(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, after: dt.datetime) -> bool:
    cur = await conn.execute(
        "select 1 from app.pages where id = %s"
        " and bundle_id = (select bundle_id from app.cases where id = %s) and created_at > %s",
        (page_id, case_id, after),
    )
    return await cur.fetchone() is not None


async def change_missing(
    conn: AsyncConnection,
    item_id: uuid.UUID,
    *,
    status: str,
    reason: bytes | None,
    received_page_id: uuid.UUID | None,
    person_id: uuid.UUID,
    version: int,
) -> int | None:
    """Record the change if `version` is still current; the new version, or None if it moved on."""
    cur = await conn.execute(
        "update app.missing_items set status = %s, reason = %s, received_page_id = %s, updated_by = %s,"
        " version = version + 1, updated_at = now() where id = %s and version = %s returning version",
        (status, reason, received_page_id, person_id, item_id, version),
    )
    row = await cur.fetchone()
    return int(row[0]) if row else None


# --- bundle ready ----------------------------------------------------------------------------------


async def claim_ready_notice(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """True once for the pages split so far, and only when nothing in the bundle is still waiting to be read
    (a records file not yet cut, a page with no picture, words or extraction): whoever claims it tells the
    expert the bundle is ready. A page listed as lost and a file that would not open are not waited for."""
    cur = await conn.execute(
        "insert into app.case_processing (case_id, ready_told_at)"
        " select c.id, now() from app.cases c where c.id = %(case)s"
        " and not exists (select 1 from app.documents d join app.document_scans s on s.document_id = d.id"
        "  where d.bundle_id = c.bundle_id and d.kind = %(records)s and d.unreadable_reason is null"
        "  and s.clean and s.split_at is null)"
        " and not exists (select 1 from app.pages p"
        "  join app.documents d on d.id = p.document_id and d.unreadable_reason is null"
        "  left join app.page_analysis a on a.page_id = p.id"
        "  where p.bundle_id = c.bundle_id and not p.quarantined and "
        + NOT_SET_ASIDE
        + "  and ((p.text_source is null and (p.image_path is not null or not p.unreadable))"
        "   or (p.text_source is not null and a.extracted_at is null)))"
        " on conflict (case_id) do update set ready_told_at = now(), updated_at = now()"
        " where app.case_processing.ready_told_at is null or app.case_processing.ready_told_at <"
        " (select max(s.split_at) from app.document_scans s"
        "  where s.bundle_id = (select bundle_id from app.cases where id = excluded.case_id))",
        {"case": case_id, "records": RECORDS_KIND},
    )
    return cur.rowcount > 0


async def split_in_job(conn: AsyncConnection, case_id: uuid.UUID, job_id: uuid.UUID) -> bool:
    """Whether a document of the case was cut into pages since this job was queued."""
    cur = await conn.execute(
        "select exists (select 1 from app.document_scans s join app.jobs j on j.id = %s"
        " where s.bundle_id = (select bundle_id from app.cases where id = %s) and s.split_at >= j.created_at)",
        (job_id, case_id),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def has_records_file(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """A records file is on the case and its scan has not refused it (one still waiting for its scan counts)."""
    cur = await conn.execute(
        "select 1 from app.documents d"
        " where d.bundle_id = (select bundle_id from app.cases where id = %s) and d.kind = %s"
        " and not exists (select 1 from app.document_scans s where s.document_id = d.id and not s.clean) limit 1",
        (case_id, RECORDS_KIND),
    )
    return await cur.fetchone() is not None


async def begin_processing(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    await conn.execute("update app.cases set status = 'processing' where id = %s and status = 'draft'", (case_id,))


async def activate_case(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """A case with pages leaves `draft` or `processing` (a file added without pressing "Prepare" is processed too);
    True when this call opened it."""
    await conn.execute(
        "update app.cases c set status = 'processing' where c.id = %s and c.status = 'draft'"
        " and exists (select 1 from app.pages p where p.bundle_id = c.bundle_id)",
        (case_id,),
    )
    cur = await conn.execute(
        "update app.cases c set status = 'active' where c.id = %s and c.status = 'processing'"
        " and exists (select 1 from app.pages p where p.bundle_id = c.bundle_id)",
        (case_id,),
    )
    return cur.rowcount > 0


async def settle_cases(conn: AsyncConnection, resumable: Sequence[str]) -> None:
    """The housekeeping sweep over cases left in `draft` or `processing` (`app.pipeline_settle_cases`)."""
    await conn.execute("select app.pipeline_settle_cases(%s)", (list(resumable),))


async def queue_copy_compares(conn: AsyncConnection, queue: str, code_version: str | None) -> None:
    """The housekeeping sweep over bundles marked compared without a picture hash
    (`app.pipeline_queue_copy_compare`)."""
    await conn.execute("select app.pipeline_queue_copy_compare(%s, %s)", (queue, code_version))
    await conn.execute("select app.pipeline_queue_review_reconcile(%s, %s)", (queue, code_version))


async def case_on_hold(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    cur = await conn.execute("select on_hold from app.cases where id = %s", (case_id,))
    row = await cur.fetchone()
    return bool(row and row[0])


async def case_people(conn: AsyncConnection, case_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """The case's named expert and its organisation."""
    cur = await conn.execute("select named_expert_id, organisation_id from app.cases where id = %s", (case_id,))
    row = await cur.fetchone()
    assert row is not None
    return row[0], row[1]


# --- embeddings ----------------------------------------------------------------------------------


async def pages_to_embed(
    conn: AsyncConnection, case_id: uuid.UUID, model: str, *, first: int | None = None, last: int | None = None
) -> list[uuid.UUID]:
    """Pages with no embedding from the current model (none yet, or one from an older model); `first` and `last`
    narrow it to a page-batch child's range."""
    cur = await conn.execute(
        "select p.id from app.pages p left join app.page_embeddings e on e.page_id = p.id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %(case)s)"
        " and not p.quarantined and (e.page_id is null or e.model <> %(model)s)"
        + _IN_RANGE.format(p="p.")
        + " order by p.bundle_page_no",
        {"case": case_id, "model": model, "first": first, "last": last},
    )
    return [r[0] for r in await cur.fetchall()]


async def store_embedding(
    conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, model: str, vector: tuple[float, ...]
) -> None:
    literal = "[" + ",".join(repr(float(v)) for v in vector) + "]"
    await conn.execute(
        "insert into app.page_embeddings (page_id, bundle_id, model, embedding)"
        " values (%s, (select bundle_id from app.cases where id = %s), %s, %s::extensions.vector)"
        " on conflict (page_id) do update set model = excluded.model, embedding = excluded.embedding,"
        " updated_at = now()",
        (page_id, case_id, model, literal),
    )


# --- sorted view -----------------------------------------------------------------------------------


async def sorted_pages(conn: AsyncConnection, case_id: uuid.UUID) -> list[tuple[uuid.UUID, int, str | None, Any]]:
    """Each page kept in the reading set: id, number, source and the earliest date printed on it.
    Page-level data only, so an unread page reveals nothing from a suggestion (rule 3). The caller
    orders by the pack's sources."""
    cur = await conn.execute(
        "select p.id, p.bundle_page_no, p.source_type,"
        " (select min(d) from app.page_analysis a, unnest(a.printed_dates) d where a.page_id = p.id)"
        " from app.pages p where p.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and not p.quarantined",
        (case_id,),
    )
    return [(r[0], int(r[1]), r[2], r[3]) for r in await cur.fetchall()]


# --- bundle summary --------------------------------------------------------------------------------


async def source_counts(conn: AsyncConnection, case_id: uuid.UUID) -> list[tuple[str | None, int, int | None]]:
    """Per source: its pages not set aside, and the first of their page numbers."""
    cur = await conn.execute(
        "select source_type, count(*), min(bundle_page_no) from app.pages"
        " where bundle_id = (select bundle_id from app.cases where id = %s) and not quarantined"
        " group by source_type order by count(*) desc, source_type nulls last",
        (case_id,),
    )
    return [(r[0], int(r[1]), r[2]) for r in await cur.fetchall()]


async def summary_counts(conn: AsyncConnection, case_id: uuid.UUID) -> tuple[int, int, int, int]:
    """Pages set aside as copies, unreadable pages, gaps not dismissed and open missing items."""
    cur = await conn.execute(
        "select"
        " (select count(*) from app.pages p join app.page_analysis a on a.page_id = p.id"
        "   where p.bundle_id = (select bundle_id from app.cases where id = %(c)s)"
        "   and p.duplicate_of_page_id is not null and not p.quarantined"
        "   and a.duplicate_status in ('suggested', 'confirmed')),"
        " (select count(*) from app.pages"
        "   where bundle_id = (select bundle_id from app.cases where id = %(c)s) and unreadable and not quarantined),"
        " (select count(*) from app.record_gaps where case_id = %(c)s and confirmed is distinct from false),"
        " (select count(*) from app.missing_items where case_id = %(c)s and status = 'open')",
        {"c": case_id},
    )
    row = await cur.fetchone()
    assert row is not None
    return int(row[0]), int(row[1]), int(row[2]), int(row[3])


@dataclass(frozen=True)
class DocumentRow:
    id: uuid.UUID
    kind: str
    filename: str
    pages: int | None
    first_page_no: int | None
    last_page_no: int | None
    received_on: Any
    obtained_how: str | None
    bundle_version: int
    created_at: Any
    media_type: str | None = None
    part_of: uuid.UUID | None = None
    unreadable_reason: str | None = None


_DOCUMENT = (
    "select d.id, d.kind, d.filename, d.pages, min(p.bundle_page_no), max(p.bundle_page_no), d.received_on,"
    " d.obtained_how, d.bundle_version, d.created_at, s.media_type, dp.parent_document_id,"
    " coalesce(d.unreadable_reason, case when s.clean is false then 'infected' end)"  # V2c: a flagged file is told
    " from app.documents d left join app.pages p on p.document_id = d.id"
    " left join app.document_scans s on s.document_id = d.id"
    " left join app.document_parts dp on dp.document_id = d.id"
)
_GROUP = " group by d.id, s.media_type, s.clean, dp.parent_document_id"


async def documents(conn: AsyncConnection, case_id: uuid.UUID) -> list[DocumentRow]:
    cur = await conn.execute(
        _DOCUMENT
        + " where d.bundle_id = (select bundle_id from app.cases where id = %s)"
        + _GROUP
        + " order by min(p.bundle_page_no) nulls last, d.created_at",
        (case_id,),
    )
    return [DocumentRow(*r) for r in await cur.fetchall()]


async def document(conn: AsyncConnection, case_id: uuid.UUID, document_id: uuid.UUID) -> DocumentRow | None:
    cur = await conn.execute(
        _DOCUMENT + " where d.bundle_id = (select bundle_id from app.cases where id = %s) and d.id = %s" + _GROUP,
        (case_id, document_id),
    )
    row = await cur.fetchone()
    return DocumentRow(*row) if row else None


async def document_storage_paths(
    conn: AsyncConnection, case_id: uuid.UUID, document_id: uuid.UUID
) -> tuple[str | None, list[uuid.UUID]]:
    """The document's storage_path and the page ids whose storage objects must be removed."""
    cur = await conn.execute(
        "select storage_path from app.documents where id = %s"
        " and bundle_id = (select bundle_id from app.cases where id = %s)",
        (document_id, case_id),
    )
    row = await cur.fetchone()
    storage_path = row[0] if row else None
    cur = await conn.execute(
        "select id from app.pages where document_id = %s"
        " and bundle_id = (select bundle_id from app.cases where id = %s)",
        (document_id, case_id),
    )
    page_ids = [r[0] for r in await cur.fetchall()]
    return storage_path, page_ids


async def delete_document(conn: AsyncConnection, case_id: uuid.UUID, document_id: uuid.UUID) -> bool:
    cur = await conn.execute(
        "delete from app.documents where id = %s"
        " and bundle_id = (select bundle_id from app.cases where id = %s) returning id",
        (document_id, case_id),
    )
    return (await cur.fetchone()) is not None


async def change_provenance(conn: AsyncConnection, document_id: uuid.UUID, changes: dict[str, Any]) -> None:
    allowed = {"received_on", "obtained_how"}
    cols = [c for c in changes if c in allowed]
    if not cols:
        return
    sets = ", ".join(f"{c} = %({c})s" for c in cols)
    await conn.execute(f"update app.documents set {sets} where id = %(id)s", {**changes, "id": document_id})  # noqa: S608


def versions_of(rows: list[DocumentRow]) -> list[dict[str, Any]]:
    """What each delivery of records added, from the case's documents."""
    found: dict[int, dict[str, Any]] = {}
    for d in rows:
        v = found.setdefault(
            d.bundle_version,
            {
                "bundle_version": d.bundle_version,
                "documents": 0,
                "pages": 0,
                "first_page_no": None,
                "last_page_no": None,
                "added_at": d.created_at,
            },
        )
        if d.part_of is None:
            v["documents"] += 1
        v["pages"] += d.pages or 0
        if d.first_page_no is not None:
            v["first_page_no"] = min(x for x in (v["first_page_no"], d.first_page_no) if x is not None)
            v["last_page_no"] = max(x for x in (v["last_page_no"], d.last_page_no) if x is not None)
        v["added_at"] = min(v["added_at"], d.created_at)
    return [found[k] for k in sorted(found)]


# --- later records ---------------------------------------------------------------------------------


async def join_next_version(conn: AsyncConnection, case_id: uuid.UUID, document_id: uuid.UUID) -> None:
    """The version after the newest one already cut into pages."""
    await conn.execute(
        "update app.documents set bundle_version = (select coalesce(max(d.bundle_version), 0) + 1"
        " from app.documents d where d.bundle_id = (select bundle_id from app.cases where id = %(c)s)"
        " and d.id <> %(d)s"
        " and exists (select 1 from app.pages p where p.document_id = d.id))"
        " where id = %(d)s and bundle_id = (select bundle_id from app.cases where id = %(c)s)",
        {"c": case_id, "d": document_id},
    )


async def appendable(conn: AsyncConnection, case_id: uuid.UUID, document_ids: list[uuid.UUID]) -> tuple[int, int]:
    """How many of the documents are the case's, and how many of those are already cut into pages."""
    cur = await conn.execute(
        "select count(*), count(*) filter (where exists (select 1 from app.pages p where p.document_id = d.id))"
        " from app.documents d"
        " where d.bundle_id = (select bundle_id from app.cases where id = %s) and d.id = any(%s)",
        (case_id, document_ids),
    )
    row = await cur.fetchone()
    assert row is not None
    return int(row[0]), int(row[1])


async def group_version(conn: AsyncConnection, case_id: uuid.UUID, document_ids: list[uuid.UUID]) -> int:
    """Put the documents in one new version, after every other document's; returns it."""
    cur = await conn.execute(
        "update app.documents set bundle_version = (select coalesce(max(bundle_version), 0) + 1"
        " from app.documents where bundle_id = (select bundle_id from app.cases where id = %(c)s)"
        " and not (id = any(%(ids)s)))"
        " where bundle_id = (select bundle_id from app.cases where id = %(c)s)"
        " and id = any(%(ids)s) returning bundle_version",
        {"c": case_id, "ids": document_ids},
    )
    row = await cur.fetchone()
    assert row is not None
    return int(row[0])


# --- instructing-party requests --------------------------------------------------------------------


async def open_missing(conn: AsyncConnection, case_id: uuid.UUID) -> list[MissingItem]:
    """Open missing items, in page order."""
    return [i for i in await missing_items(conn, case_id) if i.status == "open"]


async def clearer_copy_pages(conn: AsyncConnection, case_id: uuid.UUID) -> list[tuple[uuid.UUID, int]]:
    """Unreadable pages, and pages the expert asked a clearer copy of, still in the bundle (not set aside),
    as (id, page number)."""
    cur = await conn.execute(
        "select id, bundle_page_no from app.pages"
        " where bundle_id = (select bundle_id from app.cases where id = %s)"
        " and (unreadable or needs_clearer_copy) and not quarantined"
        " order by bundle_page_no",
        (case_id,),
    )
    return [(r[0], int(r[1])) for r in await cur.fetchall()]


async def named_expert_name(conn: AsyncConnection, case_id: uuid.UUID) -> str:
    """The named expert's name ('' if not set)."""
    cur = await conn.execute(
        "select coalesce(p.full_name, '') from app.cases c left join app.people p on p.id = c.named_expert_id"
        " where c.id = %s",
        (case_id,),
    )
    row = await cur.fetchone()
    assert row is not None
    return str(row[0])


async def case_due_date(conn: AsyncConnection, case_id: uuid.UUID) -> dt.date | None:
    cur = await conn.execute("select due_date from app.cases where id = %s", (case_id,))
    row = await cur.fetchone()
    return row[0] if row else None


async def count_known(conn: AsyncConnection, table: str, case_id: uuid.UUID, ids: list[uuid.UUID]) -> int:
    assert table in {"missing_items", "pages"}
    if table == "pages":
        col = "bundle_id = (select bundle_id from app.cases where id = %s)"
    else:
        col = "case_id = %s"
    cur = await conn.execute(f"select count(*) from app.{table} where {col} and id = any(%s)", (case_id, ids))
    row = await cur.fetchone()
    return int(row[0]) if row else 0


async def keep_opened_request(conn: AsyncConnection, case_id: uuid.UUID, sealed: bytes) -> None:
    """The email the expert's own program opened, until they say they sent it (S08b)."""
    await conn.execute(
        "insert into app.case_processing (case_id, request_draft) values (%s, %s)"
        " on conflict (case_id) do update set request_draft = excluded.request_draft, updated_at = now()",
        (case_id, sealed),
    )


async def opened_request(conn: AsyncConnection, case_id: uuid.UUID) -> bytes | None:
    cur = await conn.execute("select request_draft from app.case_processing where case_id = %s", (case_id,))
    row = await cur.fetchone()
    return bytes(row[0]) if row and row[0] is not None else None


async def forget_opened_request(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    await conn.execute(
        "update app.case_processing set request_draft = null, updated_at = now()"
        " where case_id = %s and request_draft is not null",
        (case_id,),
    )


async def log_request(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    *,
    request_id: uuid.UUID,
    missing_item_ids: list[uuid.UUID],
    page_ids: list[uuid.UUID],
    subject: bytes,
    body: bytes,
    follow_up_on: dt.date | None,
    person_id: uuid.UUID,
    quarantined_page_ids: list[uuid.UUID] | None = None,
) -> None:
    await conn.execute(
        "insert into app.instructing_party_requests (id, case_id, missing_item_ids, page_ids, subject, body_text,"
        " sent_via, follow_up_on, created_by, quarantined_page_ids)"
        " values (%s, %s, %s, %s, %s, %s, 'mailto', %s, %s, %s)",
        (
            request_id,
            case_id,
            missing_item_ids,
            page_ids,
            subject,
            body,
            follow_up_on,
            person_id,
            quarantined_page_ids or [],
        ),
    )


async def mark_requested(
    conn: AsyncConnection, case_id: uuid.UUID, ids: list[uuid.UUID], person_id: uuid.UUID
) -> list[uuid.UUID]:
    """Open items among `ids` become `requested`; returns the ones that moved."""
    cur = await conn.execute(
        "update app.missing_items set status = 'requested', updated_by = %s, version = version + 1,"
        " updated_at = now() where case_id = %s and id = any(%s) and status = 'open' returning id",
        (person_id, case_id, ids),
    )
    return [r[0] for r in await cur.fetchall()]


LIVE_MINUTES = 30  # a running job unchanged for this long is taken for an orphan
BUNDLE_JOBS = ("process_bundle", "process_pages", "reprocess_case")


async def latest_processing(
    conn: AsyncConnection, case_id: uuid.UUID, kinds: tuple[str, ...]
) -> dict[str, object] | None:
    """The job the screen follows: the one running now, else the newest. A job waiting behind a running one
    (they share the case's lock) is never shown in its place. Progress only, never page text."""
    cur = await conn.execute(
        "select id, kind, status, step, pct, eta_seconds, step_done, step_total, error_code, updated_at"
        " from app.jobs where case_id = %s and kind = any(%s)"
        " and not (status = 'paused' and error_code = 'busy_processing')"
        f" order by (status = 'running' and updated_at > now() - interval '{LIVE_MINUTES} minutes') desc,"
        " created_at desc, id desc limit 1",
        (case_id, list(kinds)),
    )
    return _progress(await cur.fetchone())


_PROGRESS = (
    "id",
    "kind",
    "status",
    "step",
    "pct",
    "eta_seconds",
    "step_done",
    "step_total",
    "error_code",
    "updated_at",
)


def _progress(row: tuple[object, ...] | None) -> dict[str, object] | None:
    return None if row is None else dict(zip(_PROGRESS, row, strict=True))


async def stopped_reconcile(
    conn: AsyncConnection, case_id: uuid.UUID, kinds: tuple[str, ...]
) -> dict[str, object] | None:
    """The newest failed job of these kinds (compare and reconcile only) with none queued, running or done since."""
    cur = await conn.execute(
        "select id, kind, status, step, pct, eta_seconds, step_done, step_total, error_code, updated_at"
        " from app.jobs j where case_id = %(case)s and kind = any(%(kinds)s) and status = 'failed'"
        " and not exists (select 1 from app.jobs n where n.case_id = j.case_id and n.kind = any(%(kinds)s)"
        " and n.status in ('queued', 'running', 'done') and n.created_at > j.created_at)"
        " order by created_at desc, id desc limit 1",
        {"case": case_id, "kinds": list(kinds)},
    )
    return _progress(await cur.fetchone())


async def sort_under_way(conn: AsyncConnection, case_id: uuid.UUID) -> tuple[dt.datetime, dt.datetime | None] | None:
    """When the case's sort for the focused review was asked for and when it began, or None when none is under way
    (waiting, running or paused, as `scoring_status` reads it). A running sort goes before one that waits behind it.
    The AI read belongs to the sort that queued it, so while only that runs the times are the newest sort's. A sort put
    back to wait keeps the start of its last try in the row; it is not told."""
    live = "in ('queued', 'running', 'paused')"
    cur = await conn.execute(
        "select created_at, case when status <> 'queued' then started_at end from app.jobs"
        f" where case_id = %(case)s and kind = %(sort)s and (status {live}"
        f" or exists (select 1 from app.jobs r where r.case_id = %(case)s and r.kind = %(read)s and r.status {live}))"
        f" order by status = 'running' desc, status {live} desc, created_at desc, id limit 1",
        {"case": case_id, "sort": SCORE_FOCUS, "read": READ_FOCUS},
    )
    row = await cur.fetchone()
    return None if row is None else (row[0], row[1])


# When a job's work began: its creation, or the last reopen of its page-batch run if later (migration 0141).
_SINCE = "greatest(j.created_at, coalesce(app.pipeline_reopened_at(j.id), j.created_at))"


async def request_cancel(conn: AsyncConnection, case_id: uuid.UUID, person_id: uuid.UUID) -> bool:
    """Asks the bundle jobs queued or running now to stop at the next page boundary. False when nothing
    is processing or a stop is already asked for every such job. A job counts from its creation or, for a
    page-batch run reopened by Try again, from the reopen: a stop made before it is old news."""
    cur = await conn.execute(
        f"with live as (select max({_SINCE}) as since from app.jobs j"
        "   where j.case_id = %(case)s and j.kind = any(%(kinds)s) and j.status in ('queued', 'running'))"
        " insert into app.case_processing (case_id, cancel_requested_at, cancel_requested_by)"
        " select %(case)s, now(), %(person)s from live where live.since is not null"
        " on conflict (case_id) do update set cancel_requested_at = now(),"
        "   cancel_requested_by = excluded.cancel_requested_by, updated_at = now()"
        " where app.case_processing.cancel_requested_at is null or app.case_processing.cancel_requested_at <"
        f"   (select max({_SINCE}) from app.jobs j where j.case_id = %(case)s and j.kind = any(%(kinds)s)"
        "    and j.status in ('queued', 'running'))"
        " returning case_id",
        {"case": case_id, "person": person_id, "kinds": list(BUNDLE_JOBS)},
    )
    return await cur.fetchone() is not None


async def failed_job_ids(
    conn: AsyncConnection, case_id: uuid.UUID, kinds: tuple[str, ...]
) -> list[tuple[uuid.UUID, str]]:
    """The case's failed jobs of these kinds, oldest first: id and kind only."""
    cur = await conn.execute(
        "select id, kind from app.jobs where case_id = %s and kind = any(%s) and status = 'failed'"
        " order by created_at, id",
        (case_id, list(kinds)),
    )
    return [(r[0], r[1]) for r in await cur.fetchall()]


async def has_live_bundle_job(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """A bundle job is running now: it holds the case's lock, so a job queued behind it only waits. A
    'running' row untouched for `LIVE_MINUTES` is an orphan (its worker died) and does not count."""
    cur = await conn.execute(
        "select exists (select 1 from app.jobs where case_id = %s and kind = any(%s) and status = 'running'"
        f" and updated_at > now() - interval '{LIVE_MINUTES} minutes')",
        (case_id, list(BUNDLE_JOBS)),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def case_busy(conn: AsyncConnection, case_id: uuid.UUID, resumable: Sequence[str]) -> bool:
    """A page-batch run of the case is busy (ADR 0038): its parent running or queued, paused with a resumable code,
    or a child with a queue row (a sleeping one included). A run left open by a Stop, a failure or a cost-guard
    pause is not busy, and a case with no run at all never is."""
    cur = await conn.execute("select app.pipeline_case_busy(%s, %s)", (case_id, list(resumable)))
    row = await cur.fetchone()
    return bool(row and row[0])


async def requeue_failed(
    conn: AsyncConnection, job_id: uuid.UUID, queue: str, priority: int, changes_case: bool
) -> bool:
    """failed -> queued through the database function; False when the job was no longer failed."""
    cur = await conn.execute("select app.requeue_failed_job(%s, %s, %s, %s)", (job_id, queue, priority, changes_case))
    row = await cur.fetchone()
    return bool(row and row[0])


async def retry_limited(conn: AsyncConnection, job_id: uuid.UUID) -> bool:
    """A failed job the person may put back but has already put back the most times (BG-07)."""
    cur = await conn.execute("select app.pipeline_retry_limited(%s)", (job_id,))
    row = await cur.fetchone()
    return bool(row and row[0])


async def live_bundle_job(conn: AsyncConnection, case_id: uuid.UUID, resumable: Sequence[str]) -> uuid.UUID | None:
    """The case's `process_bundle` job that is still going to run (BG-08): queued, running with a recent heartbeat,
    or paused to resume by itself (`resumable` codes, `resuming`, or waiting for a page-batch run to end). A job
    paused for a person (cancelled, cost guard), finished or failed is not live. A running job whose page-batch run
    is open has planned its pages already: a request made now (an append, or a start after a Stop that the sweep has
    not mirrored yet) gets a run of its own (ADR 0038), so it is not returned. Takes the case's request lock, so
    two requests at once see each other's job."""
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"process_bundle:{case_id}",))
    cur = await conn.execute(
        "select id from app.jobs where case_id = %s and kind = 'process_bundle' and ("
        " status = 'queued'"
        f" or (status = 'running' and updated_at > now() - interval '{LIVE_MINUTES} minutes')"
        " or (status = 'paused' and error_code = any(%s))"
        ") and not (status = 'running' and app.pipeline_run_open(id))"
        " order by (status = 'running') desc, created_at, id limit 1",
        (case_id, [*resumable, "resuming", "busy_processing"]),
    )
    row = await cur.fetchone()
    return None if row is None else row[0]


async def cancel_requested(conn: AsyncConnection, job_id: uuid.UUID) -> bool:
    """Whether a stop was asked for after this job was queued (or, for a page-batch run, last reopened)."""
    cur = await conn.execute(
        "select exists (select 1 from app.jobs j join app.case_processing c on c.case_id = j.case_id"
        f" where j.id = %s and c.cancel_requested_at > {_SINCE})",
        (job_id,),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def opt_in_reprocess(conn: AsyncConnection, case_id: uuid.UUID, person_id: uuid.UUID) -> None:
    await conn.execute(
        "insert into app.case_processing (case_id, reprocess_opted_at, reprocess_opted_by) values (%s, now(), %s)"
        " on conflict (case_id) do update set reprocess_opted_at = now(),"
        " reprocess_opted_by = excluded.reprocess_opted_by, updated_at = now()",
        (case_id, person_id),
    )


async def reset_for_reprocess(conn: AsyncConnection, case_id: uuid.UUID) -> int:
    """Pages extracted before the expert opted in to reprocessing are extracted again: their unverified
    suggestions are superseded (rejected); verified and edited facts are left as they are."""
    await page_states.lock_bundle_revisions(conn)  # lock order: before any row is touched
    cur = await conn.execute(
        "select a.page_id from app.page_analysis a"
        " join app.cases cs on cs.bundle_id = a.bundle_id"
        " join app.case_processing c on c.case_id = cs.id"
        " where cs.id = %s and a.extracted_at < c.reprocess_opted_at",
        (case_id,),
    )
    stale = [r[0] for r in await cur.fetchall()]
    if stale:
        await conn.execute(
            "update app.facts set status = 'rejected', withdrawn_reason = 'replaced'"
            " where page_id = any(%s) and status = 'suggested' and not " + cited_in_served_sql(),
            (stale,),
        )
        await forget_extraction(conn, stale)
    return len(stale)


async def reset_unread(conn: AsyncConnection, case_id: uuid.UUID, job_id: uuid.UUID | None = None) -> int:
    """Pages the model could not read are made ready to be extracted again: their unverified suggestions are
    superseded (rejected) and they are marked as waiting to be extracted, and as taken by the run `job_id` (so
    its progress counts only these pages). Their failed marker stays until an extraction succeeds, so a retry
    that fails leaves them retryable. Verified and edited facts and every other page are left as they are."""
    await page_states.lock_bundle_revisions(conn)  # lock order: before any row is touched
    ids = await record_entries.retryable_unread_page_ids(conn, case_id)
    if ids:
        await conn.execute(
            "update app.facts set status = 'rejected', withdrawn_reason = 'replaced'"
            " where page_id = any(%s) and status = 'suggested' and not " + cited_in_served_sql(),
            (ids,),
        )
        await conn.execute(
            "update app.page_analysis set extracted_at = null, updated_at = now(), retry_job_id = %s"
            " where page_id = any(%s)",
            (job_id, ids),
        )
        await new_reading(conn, ids)
    return len(ids)


RETRY_RESULT_SECONDS = 600  # how long a finished retry run's result is still shown


@dataclass(frozen=True)
class RetryProgress:
    running: bool  # queued or running: pages are being tried
    paused: bool  # held back (e.g. by the cost guard): nothing is moving, so the page must not wait for it
    total: int  # the pages the run took: read since it began, failed again, and still waiting
    done: int
    failed: int  # failed again since the run began
    pause_reason: str | None = None  # why it is held back, as a fixed code: `cost_guard` or `other`; None unless paused
    allowance_used_up: bool = False  # paused by the cost guard and the case is still over its allowance


async def _waits_in_queue(conn: AsyncConnection, job: uuid.UUID) -> bool:
    cur = await conn.execute("select app.job_waits_in_queue(%s)", (job,))
    row = await cur.fetchone()
    return bool(row and row[0])


async def retry_progress(
    conn: AsyncConnection, case_id: uuid.UUID, guard: CostGuard | None = None
) -> RetryProgress | None:
    """How far the case's latest "Try these pages again" run has got, counted over the pages that run took
    (`page_analysis.retry_job_id`), never over other pages processed meanwhile: a page whose entries were read
    since the job was queued is done, one that failed again since is failed, one still failed from before is
    waiting. None when no run has been made, or the last one ended more than `RETRY_RESULT_SECONDS` ago."""
    cur = await conn.execute(
        "select id, status, created_at, error_code from app.jobs"
        " where case_id = %s and kind = %s"
        " and (status in ('queued', 'running', 'paused') or finished_at > now() - make_interval(secs => %s))"
        " order by created_at desc limit 1",
        (case_id, record_entries.RETRY_UNREAD, RETRY_RESULT_SECONDS),
    )
    job = await cur.fetchone()
    if job is None:
        return None
    cur = await conn.execute(
        "select count(*) filter (where a.entries_extracted_at >= %(since)s),"
        " count(*) filter (where a.entries_extracted_at is null and a.entries_failed_at >= %(since)s),"
        " count(*) filter (where a.entries_extracted_at is null and a.entries_failed_at < %(since)s)"
        " from app.page_analysis a join app.pages p on p.id = a.page_id"
        " where a.retry_job_id = %(job)s"
        " and p.bundle_id = (select bundle_id from app.cases where id = %(case)s)"
        " and p.text_source is not null and not p.quarantined and " + NOT_SET_ASIDE,
        {"since": job[2], "job": job[0], "case": case_id},
    )
    done, failed, waiting = await cur.fetchone() or (0, 0, 0)
    # A paused run handed back by "Try again" (code `resuming`) is waiting for the worker: it counts as running,
    # but only while a queue row is there to be picked up (a hold placed before the pickup leaves none).
    handed_back = job[1] == "paused" and job[3] == "resuming" and await _waits_in_queue(conn, job[0])
    # A retry paused `busy_processing` only waits for a page-batch run to end; the sweep hands it back (ADR 0038).
    waiting_turn = job[1] == "paused" and job[3] == "busy_processing"
    paused = job[1] == "paused" and not handed_back and not waiting_turn
    over = False
    if paused and job[3] == "cost_guard" and guard is not None:
        # The guard's own test (`used >= allowance`): Try again cannot work while the case is still over it.
        over = await record_entries.case_over_allowance(conn, case_id, guard)
    return RetryProgress(
        running=job[1] in ("queued", "running") or handed_back or waiting_turn,
        paused=paused,
        total=done + failed + waiting,
        done=done,
        failed=failed,
        pause_reason=("cost_guard" if job[3] == "cost_guard" else "other") if paused else None,
        allowance_used_up=over,
    )


# Pages that are not this person's record (increment 11b) ------------------------------------------


async def pages_for_identity(conn: AsyncConnection, case_id: uuid.UUID) -> list[uuid.UUID]:
    """Pages with words, not copies and not quarantined: the pages whose identifiers are compared."""
    cur = await conn.execute(
        "select p.id from app.pages p left join app.page_analysis a on a.page_id = p.id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and p.text_source is not null"
        " and " + NOT_SET_ASIDE + " and not p.quarantined order by p.bundle_page_no",
        (case_id,),
    )
    return [r[0] for r in await cur.fetchall()]


async def add_suggestions(conn: AsyncConnection, case_id: uuid.UUID, page_ids: list[uuid.UUID], reason: str) -> None:
    """The pipeline's suggestions; a page anyone has suggested, decided or dismissed before is left alone."""
    await conn.execute(
        "insert into app.page_quarantines (case_id, bundle_id, page_id, reason)"
        " select %s, (select bundle_id from app.cases where id = %s), p, %s from unnest(%s::uuid[]) as p"
        " where not exists (select 1 from app.page_quarantines q where q.page_id = p)",
        (case_id, case_id, reason, page_ids),
    )


@dataclass(frozen=True)
class Quarantine:
    id: uuid.UUID
    page_id: uuid.UUID
    page_no: int
    status: str
    reason: str


_QUARANTINE = (
    "select q.id, q.page_id, p.bundle_page_no, q.status, q.reason from app.page_quarantines q"
    " join app.pages p on p.id = q.page_id"
)


async def quarantines(conn: AsyncConnection, case_id: uuid.UUID) -> list[Quarantine]:
    """The case's open suggestions and confirmed quarantines (deleted or not), in page order."""
    cur = await conn.execute(
        _QUARANTINE + " where q.case_id = %s and q.status in ('suggested', 'confirmed', 'purged')"
        " order by p.bundle_page_no",
        (case_id,),
    )
    return [Quarantine(*r) for r in await cur.fetchall()]


# Lock order wherever it is decided whether a file's pages may be shown: the revision lock (`lock_bundle_revisions`;
# a job only, a person's request records no revision), then the document's row (`lock_document`, or `lock_page`),
# then page rows.
async def lock_document(conn: AsyncConnection, document_id: uuid.UUID) -> None:
    """Holds the document's row until this transaction ends: a verdict on the file, a window of its pages being
    stored and one of them being put back take turns."""
    await conn.execute("select 1 from app.documents where id = %s for no key update", (document_id,))


async def scan_clean(conn: AsyncConnection, document_id: uuid.UUID) -> bool:
    cur = await conn.execute("select clean from app.document_scans where document_id = %s", (document_id,))
    row = await cur.fetchone()
    return bool(row and row[0])


async def lock_page(conn: AsyncConnection, page_id: uuid.UUID) -> None:
    """Holds the page's row until this transaction ends. Setting a page aside and putting it back take it before
    anything else, as the reader's fact actions do (page, then facts, then the audit trail), so neither can hold what
    the other waits for. A person whose role may not change pages locks nothing: they only suggest.

    The page's document is locked before it, so that a page cannot be put back while its file's verdict changes."""
    await conn.execute(
        "select 1 from app.documents d join app.pages p on p.document_id = d.id where p.id = %s for no key update of d",
        (page_id,),
    )
    await conn.execute("select 1 from app.pages where id = %s for update", (page_id,))


async def live_quarantine(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> Quarantine | None:
    cur = await conn.execute(
        _QUARANTINE + " where q.case_id = %s and q.page_id = %s and q.status in ('suggested', 'confirmed')",
        (case_id, page_id),
    )
    row = await cur.fetchone()
    return Quarantine(*row) if row else None


async def page_no_of(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> int | None:
    cur = await conn.execute(
        "select bundle_page_no from app.pages where id = %s"
        " and bundle_id = (select bundle_id from app.cases where id = %s)",
        (page_id, case_id),
    )
    row = await cur.fetchone()
    return int(row[0]) if row else None


async def suggest_quarantine(
    conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, reason: str, person_id: uuid.UUID
) -> Quarantine:
    await conn.execute(
        "insert into app.page_quarantines (case_id, bundle_id, page_id, reason, suggested_by)"
        " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s)",
        (case_id, case_id, page_id, reason, person_id),
    )
    found = await live_quarantine(conn, case_id, page_id)
    assert found is not None
    return found


async def confirm_quarantine(conn: AsyncConnection, q: Quarantine, reason: str, person_id: uuid.UUID) -> None:
    """The page is quarantined and every fact on it rejected; their earlier statuses are kept for undo.

    The page row is locked first: a page-batch child's write holds it `for share` (`batch_write_allowed`), so a
    confirm and a child write on one page take turns and no suggestion is left on a quarantined page (F64)."""
    await conn.execute("select 1 from app.pages where id = %s for update", (q.page_id,))
    cur = await conn.execute(
        "select id, status from app.facts where page_id = %s and status <> 'rejected'", (q.page_id,)
    )
    prior = [{"id": str(r[0]), "status": r[1]} for r in await cur.fetchall()]
    if prior:
        rejected = [uuid.UUID(f["id"]) for f in prior]
        await conn.execute("update app.facts set status = 'rejected' where id = any(%s)", (rejected,))
        await verification_log.log_status_change(
            conn, rejected, person_id=person_id, action="not_right", reason=verification_log.PAGE_SET_ASIDE
        )
    await conn.execute(
        "update app.page_quarantines set status = 'confirmed', reason = %s, confirmed_by = %s, confirmed_at = now(),"
        " prior_facts = %s where id = %s",
        (reason, person_id, Jsonb(prior), q.id),
    )
    await conn.execute(
        "update app.pages set quarantined = true, quarantine_reason = %s, quarantined_by = %s,"
        " quarantined_at = now() where id = %s",
        (reason, person_id, q.page_id),
    )


async def close_quarantine(conn: AsyncConnection, q: Quarantine, person_id: uuid.UUID) -> str:
    """Dismisses a suggestion, or undoes a quarantine: the page comes back and the facts that were
    verified or edited before it are verified again. Returns the new status."""
    if q.status == "suggested":
        await conn.execute(
            "update app.page_quarantines set status = 'dismissed', closed_by = %s, closed_at = now() where id = %s",
            (person_id, q.id),
        )
        return "dismissed"
    cur = await conn.execute(
        "update app.page_quarantines set status = 'undone', closed_by = %s, closed_at = now() where id = %s"
        " returning prior_facts",
        (person_id, q.id),
    )
    row = await cur.fetchone()
    # a page of a file whose scan did not find it clean stays hidden, whatever quarantine is ended
    cur = await conn.execute(
        "select 1 from app.pages p join app.document_scans s on s.document_id = p.document_id"
        " where p.id = %s and not s.clean",
        (q.page_id,),
    )
    if await cur.fetchone() is not None:
        await conn.execute(
            "update app.pages set quarantined = true, quarantined_at = coalesce(quarantined_at, now()),"
            " quarantine_reason = null, quarantined_by = null where id = %s",
            (q.page_id,),
        )
        return "undone"
    kept = [uuid.UUID(f["id"]) for f in (row[0] if row else []) if f["status"] in ("verified", "edited")]
    if kept:
        cur = await conn.execute(
            "update app.facts set status = 'verified' where id = any(%s) and status = 'rejected' returning id", (kept,)
        )
        await verification_log.log_status_change(
            conn,
            [r[0] for r in await cur.fetchall()],
            person_id=person_id,
            action="correct",
            reason=verification_log.QUARANTINE_UNDONE,
        )
    await conn.execute(
        "update app.pages set quarantined = false, quarantine_reason = null, quarantined_by = null,"
        " quarantined_at = null where id = %s",
        (q.page_id,),
    )
    return "undone"


async def reset_undone(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    """A page brought back from quarantine is extracted again."""
    await conn.execute(
        "update app.page_analysis a set extracted_at = null from app.page_quarantines q"
        " where q.page_id = a.page_id"
        " and a.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and q.status = 'undone' and q.closed_at > a.extracted_at",
        (case_id,),
    )


async def count_quarantined(conn: AsyncConnection, case_id: uuid.UUID, page_ids: list[uuid.UUID]) -> int:
    """How many of `page_ids` the case has set aside: still, already deleted, or since returned to the bundle
    (the email that listed them was sent with them in it; a returned page is never deleted)."""
    cur = await conn.execute(
        "select count(distinct page_id) from app.page_quarantines"
        " where case_id = %s and page_id = any(%s) and status in ('confirmed', 'purged', 'undone')",
        (case_id, page_ids),
    )
    row = await cur.fetchone()
    return int(row[0]) if row else 0


async def was_purged(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> bool:
    cur = await conn.execute(
        "select 1 from app.page_quarantines where case_id = %s and page_id = %s and status = 'purged'",
        (case_id, page_id),
    )
    return await cur.fetchone() is not None


@dataclass(frozen=True)
class PurgeCandidate:
    quarantine_id: uuid.UUID
    case_id: uuid.UUID
    page_id: uuid.UUID
    codes: dict[str, str]
    confirmed_on: dt.date
    told: bool


async def quarantines_to_purge(conn: AsyncConnection, run_date: dt.date) -> list[PurgeCandidate]:
    """Every confirmed quarantine, across cases (the worker's daily schedule only)."""
    cur = await conn.execute("select * from app.quarantines_to_purge(%s)", (run_date,))
    return [
        PurgeCandidate(r[0], r[1], r[2], {"jurisdiction": r[3], "case_type": r[4], "specialty": r[5]}, r[6], bool(r[7]))
        for r in await cur.fetchall()
    ]


async def purge_quarantined_page(conn: AsyncConnection, quarantine_id: uuid.UUID) -> str | None:
    """Deletes the page's text; returns where the uploaded file was kept once no page of it remains."""
    cur = await conn.execute("select app.purge_quarantined_page(%s)", (quarantine_id,))
    row = await cur.fetchone()
    return None if row is None or row[0] is None else str(row[0])


async def document_in_case(conn: AsyncConnection, case_id: uuid.UUID, document_id: uuid.UUID) -> bool:
    cur = await conn.execute(
        "select 1 from app.documents where id = %s and bundle_id = (select bundle_id from app.cases where id = %s)",
        (document_id, case_id),
    )
    return await cur.fetchone() is not None


async def replacement_taken(conn: AsyncConnection, page_id: uuid.UUID, document_id: uuid.UUID) -> bool:
    """The page is already superseded or being replaced, or the copy already replaces a page."""
    cur = await conn.execute(
        "select 1 from app.page_replacements where page_id = %s or document_id = %s"
        " union all select 1 from app.pages where id = %s and superseded_by_page_id is not null",
        (page_id, document_id, page_id),
    )
    return await cur.fetchone() is not None


async def lock_replacements(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    """One request at a time for a case, to the end of its transaction, so two cannot make a loop between them."""
    await conn.execute("select pg_advisory_xact_lock(hashtextextended('replace:' || %s, 0))", (str(case_id),))


async def replacement_loops(
    conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, document_id: uuid.UUID
) -> bool:
    """The copy's first page is the page itself, or the page has come from it: replaced or cut in two, at once or in
    turn, whether or not a replacement asked for has been linked yet. Or the page is a half and the copy is a scan it
    was cut from, or its own other half. A copy not yet cut into pages has none, so it cannot loop."""
    cur = await conn.execute(
        "with recursive"
        " edges(from_id, to_id) as ("
        "  select p.id, p.superseded_by_page_id from app.cases k join app.pages p on p.bundle_id = k.bundle_id"
        "  where k.id = %(case)s and p.superseded_by_page_id is not null"
        "  union select r.page_id, f.id from app.page_replacements r cross join lateral"
        "  (select p.id from app.pages p where p.document_id = r.document_id order by p.bundle_page_no limit 1) f"
        "  where r.case_id = %(case)s"
        "  union select d.split_of_page_id, p.id from app.cases k join app.documents d on d.bundle_id = k.bundle_id"
        "  join app.pages p on p.document_id = d.id where k.id = %(case)s and d.split_of_page_id is not null),"
        " chain(id) as ("
        "  (select p.id from app.pages p where p.document_id = %(document)s order by p.bundle_page_no limit 1)"
        "  union select e.to_id from edges e join chain c on c.id = e.from_id),"
        " up(id) as ("
        "  select %(page)s::uuid"
        "  union select d.split_of_page_id from up join app.pages p on p.id = up.id"
        "  join app.documents d on d.id = p.document_id where d.split_of_page_id is not null)"
        " select 1 from chain where id = %(page)s"
        " union all select 1 from up join app.pages p on p.id = up.id join app.documents d on d.id = p.document_id"
        " join app.pages parent on parent.id = d.split_of_page_id"
        " where %(document)s in (d.id, parent.document_id)",
        {"case": case_id, "page": page_id, "document": document_id},
    )
    return await cur.fetchone() is not None


async def ask_replacement(
    conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID, document_id: uuid.UUID, person_id: uuid.UUID
) -> None:
    await conn.execute(
        "insert into app.page_replacements (case_id, bundle_id, page_id, document_id, requested_by)"
        " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s)",
        (case_id, case_id, page_id, document_id, person_id),
    )


async def link_replacements(conn: AsyncConnection, case_id: uuid.UUID) -> dict[uuid.UUID, tuple[uuid.UUID, int]]:
    """Each replacement whose copy has been cut into pages: the old page is superseded by the copy's
    first page. Returns old page -> (new page, its number) for the ones linked now."""
    cur = await conn.execute(
        "with first as ("
        "  select distinct on (p.document_id) p.document_id, p.id, p.bundle_page_no from app.pages p"
        "  join app.page_replacements r on r.document_id = p.document_id"
        "  where r.case_id = %s and r.new_page_id is null order by p.document_id, p.bundle_page_no)"
        " update app.page_replacements r set new_page_id = f.id, linked_at = now() from first f"
        " where r.document_id = f.document_id and r.new_page_id is null"
        " returning r.page_id, f.id, f.bundle_page_no",
        (case_id,),
    )
    linked = {r[0]: (r[1], int(r[2])) for r in await cur.fetchall()}
    for old, (new, _) in linked.items():
        await conn.execute(
            "update app.pages set superseded_by_page_id = %s where id = %s and superseded_by_page_id is null",
            (new, old),
        )
    return linked


async def split_blocked(conn: AsyncConnection, page_id: uuid.UUID) -> bool:
    """The page is set aside (a clearer copy replaces it) or is already split."""
    cur = await conn.execute(
        "select 1 from app.pages where id = %s and superseded_by_page_id is not null"
        " union all select 1 from app.page_replacements where page_id = %s"
        " union all select 1 from app.documents where split_of_page_id = %s",
        (page_id, page_id, page_id),
    )
    return await cur.fetchone() is not None


async def add_split_document(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    *,
    document_id: uuid.UUID,
    filename: str,
    sha256: str,
    storage_path: str,
) -> int:
    """The halves of a page, as a generated document of their own; returns its bundle version."""
    await conn.execute(
        "insert into app.documents (id, bundle_id, kind, filename, storage_path, sha256, split_of_page_id, uploaded_by)"
        " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, %s, app.current_person_id())",
        (document_id, case_id, RECORDS_KIND, filename, storage_path, sha256, page_id),
    )
    return await group_version(conn, case_id, [document_id])


async def link_splits(conn: AsyncConnection, case_id: uuid.UUID) -> int:
    """Pages of a split document point back at the page they came from, and the original's unchecked
    suggestions are rejected (the halves read the same words). Checked facts are never touched."""
    cur = await conn.execute(
        "update app.pages p set split_of_page_id = d.split_of_page_id from app.documents d"
        " where p.document_id = d.id"
        " and d.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and d.split_of_page_id is not null"
        " and p.split_of_page_id is null returning d.split_of_page_id",
        (case_id,),
    )
    originals = list({r[0] for r in await cur.fetchall()})
    if originals:
        await conn.execute(
            "update app.facts set status = 'rejected', withdrawn_reason = 'split'"
            " where page_id = any(%s) and status = 'suggested' and not " + cited_in_served_sql(),
            (originals,),
        )
    return len(originals)


async def split_family(conn: AsyncConnection, document_id: uuid.UUID) -> tuple[uuid.UUID, list[uuid.UUID]] | None:
    """For a document holding the halves of a page: that page and all its halves."""
    cur = await conn.execute(
        "select d.split_of_page_id, array_agg(h.id order by h.bundle_page_no) from app.documents d"
        " join app.pages h on h.split_of_page_id = d.split_of_page_id"
        " where d.id = %s and d.split_of_page_id is not null group by d.split_of_page_id",
        (document_id,),
    )
    row = await cur.fetchone()
    return None if row is None else (row[0], list(row[1]))


async def split_count(conn: AsyncConnection, case_id: uuid.UUID) -> int:
    cur = await conn.execute(
        "select count(*) from app.documents"
        " where bundle_id = (select bundle_id from app.cases where id = %s) and split_of_page_id is not null",
        (case_id,),
    )
    row = await cur.fetchone()
    return int(row[0]) if row else 0


@dataclass(frozen=True)
class UndatedFact:
    fact_id: uuid.UUID
    page_id: uuid.UUID
    kind: str
    fields: dict[str, Any]
    word_ids: list[str]
    status: str
    event_date: dt.date | None = None  # the date it has now, when the repair job is asked to check it
    date_has_words: bool = False  # the words that print it are kept with it (0165)
    date_basis: str | None = None
    from_lanes: bool = False  # its own words may stand apart on the page


async def undated_facts(conn: AsyncConnection, case_id: uuid.UUID) -> list[UndatedFact]:
    """The case's facts the repair job looks at: every one without a date, and every suggestion nobody has checked
    whose date was read from print (it may not be printed where the fact is, or its century may not fit) or is marked
    (the mark may be needless now)."""
    cur = await conn.execute(
        "select id, page_id, kind, fields, word_ids, status, event_date, date_word_ids <> '{}', date_basis,"
        " occurrence_id is not null"
        " from app.facts where case_id = %s and (event_date is null and status <> 'rejected'"
        " or status = 'suggested' and date_basis in ('printed', 'printed_century', 'line_above', 'please_check'))"
        " order by page_id, id",
        (case_id,),
    )
    return [
        UndatedFact(
            fact_id=uuid.UUID(str(r[0])),
            page_id=uuid.UUID(str(r[1])),
            kind=str(r[2]),
            fields=dict(r[3] or {}),
            word_ids=list(r[4] or []),
            status=str(r[5]),
            event_date=r[6],
            date_has_words=bool(r[7]),
            date_basis=r[8],
            from_lanes=bool(r[9]),
        )
        for r in await cur.fetchall()
    ]


@dataclass(frozen=True)
class UndatedEntry:
    entry_id: uuid.UUID
    page_id: uuid.UUID
    kind: str
    first_n: int
    last_n: int
    event_date: dt.date | None = None  # the date it has now, when the repair job is asked to check it
    date_basis: str | None = None


async def undated_entries(conn: AsyncConnection, case_id: uuid.UUID) -> list[UndatedEntry]:
    """The case's entries the repair job looks at, page by page: every entry without a date, and every dated
    entry too, since the job re-dates one whose date is a birth date and splits a card at its dated lines."""
    cur = await conn.execute(
        "select e.id, e.page_id, e.kind, e.first_n, e.last_n, e.event_date, e.date_basis"
        " from app.record_entries e"
        " join app.cases c on c.bundle_id = e.bundle_id"
        " where c.id = %s order by e.page_id, e.first_n",
        (case_id,),
    )
    return [
        UndatedEntry(uuid.UUID(str(r[0])), uuid.UUID(str(r[1])), str(r[2]), int(r[3]), int(r[4]), r[5], r[6])
        for r in await cur.fetchall()
    ]


async def replace_entry(conn: AsyncConnection, entry_id: uuid.UUID, pieces: Sequence[NewEntry]) -> None:
    """Puts `pieces` (contiguous word ranges covering the entry) in place of the entry: the first reuses its row
    and the others copy its kind, author, specialty and extraction version."""
    first, *rest = pieces
    for piece in rest:
        await conn.execute(
            "insert into app.record_entries (page_id, bundle_id, kind, first_n, last_n, author_role, specialty,"
            " event_date, date_basis, extraction_version)"
            " select page_id, bundle_id, kind, %s, %s, author_role, specialty, %s, %s, extraction_version"
            " from app.record_entries where id = %s",
            (piece.first_n, piece.last_n, piece.event_date, piece.date_basis, entry_id),
        )
    await conn.execute(
        "update app.record_entries set first_n = %s, last_n = %s, event_date = %s, date_basis = %s where id = %s",
        (first.first_n, first.last_n, first.event_date, first.date_basis, entry_id),
    )


async def entry_ranges(conn: AsyncConnection, page_id: uuid.UUID) -> list[tuple[int, int]]:
    """The word-number ranges `(first_n, last_n)` of every entry on the page, dated or not."""
    cur = await conn.execute(
        "select first_n, last_n from app.record_entries where page_id = %s order by first_n", (page_id,)
    )
    return [(int(r[0]), int(r[1])) for r in await cur.fetchall()]


async def set_entry_event_date(conn: AsyncConnection, entry_id: uuid.UUID, when: dt.date | None, basis: str) -> bool:
    """Dates an entry that has none; an entry that already has a date is never changed."""
    cur = await conn.execute(
        "update app.record_entries set event_date = %s, date_basis = %s where id = %s and event_date is null"
        " returning id",
        (when, basis, entry_id),
    )
    return (await cur.fetchone()) is not None


async def mark_impossible_facts(
    conn: AsyncConnection, case_id: uuid.UUID, born: dt.date | None, received: dt.date
) -> int:
    """Marks every unchecked suggestion dated before the birth or after the day the records were `received`
    `please_check`, and returns how many; one
    whose century the software chose (`printed_century`) is left to the job. The date is kept, so it can be listed:
    nothing here ever takes one away (the job reads each fact again first and changes its date only through
    `set_fact_event_date`)."""
    cur = await conn.execute(
        "update app.facts set date_basis = 'please_check'"
        " where case_id = %s and status = 'suggested' and date_basis in ('printed', 'line_above')"
        " and (event_date < %s::date or event_date > %s)",
        (case_id, born, received),
    )
    return cur.rowcount


async def set_fact_event_date(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    fact_id: uuid.UUID,
    when: dt.date | None,
    basis: str,
    word_ids: Sequence[str] | None = None,
    *,
    date_word_ids: Sequence[str] = (),
    was: dt.date | None = None,
) -> bool:
    """Dates a fact whose date is still `was` (none, or a suggestion's date that does not hold). `word_ids`, when
    given, replace what it cites (now with the date's words).

    The new words always contain the fact's own (`date_repair.cited_with`), so they only widen it. A fact the
    expert has checked (`verified`, `edited`) changes only with a row in the check log, in the same transaction."""
    cur = await conn.execute(
        "select status, word_ids, date_basis from app.facts where case_id = %s and id = %s "
        " and event_date is not distinct from %s and (event_date is null or status = 'suggested') for update",
        (case_id, fact_id, was),
    )
    before = await cur.fetchone()
    if before is None:
        return False
    await conn.execute(
        "update app.facts set event_date = %s, date_basis = %s, word_ids = coalesce(%s::text[], word_ids),"
        " date_word_ids = %s,"
        # When it reached the clinician was worked out from the old date: the screens work it out again (slice D).
        " available_at = case when availability_basis = 'own_record' then null else available_at end,"
        " availability_basis = nullif(availability_basis, 'own_record') where case_id = %s and id = %s",
        (when, basis, list(word_ids) if word_ids is not None else None, list(date_word_ids), case_id, fact_id),
    )
    if before[0] in ("verified", "edited"):
        await verification_log.log_date_repair(
            conn, fact_id, old_word_ids=before[1], old_date=None, old_basis=before[2]
        )
    return True


# --- page-batch runs (ADR 0038) ------------------------------------------------------------------------------------
# Every function here is a thin call to one statement or one SQL function (0136, 0137, 0142). The lock order is the
# database's: the case lock, run rows, page rows, batch rows, job rows, queue rows.


async def run_state(conn: AsyncConnection, job_id: uuid.UUID) -> str | None:
    """The state of the job's page-batch run, or None when it has none (the flag was off, or it is not planned yet)."""
    cur = await conn.execute("select state from app.pipeline_runs where job_id = %s", (job_id,))
    row = await cur.fetchone()
    return str(row[0]) if row else None


async def open_ranges(conn: AsyncConnection, case_id: uuid.UUID, run: uuid.UUID) -> list[tuple[int, int]]:
    """The page ranges of the batches of the case's other runs that are not finished: those pages belong to them."""
    cur = await conn.execute(
        "select b.first_page_no, b.last_page_no from app.pipeline_batches b"
        " join app.pipeline_runs r on r.job_id = b.run_job_id"
        " where b.case_id = %s and b.run_job_id <> %s and r.state not in ('done', 'closed') and r.closed_at is null"
        " order by b.first_page_no",
        (case_id, run),
    )
    return [(int(r[0]), int(r[1])) for r in await cur.fetchall()]


async def pages_to_plan(conn: AsyncConnection, case_id: uuid.UUID) -> int:
    """Pages that still need words or still need extracting: what a run would have to do (`worth_batching`)."""
    cur = await conn.execute(
        "select count(*) from app.pages p left join app.page_analysis a on a.page_id = p.id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) and not p.quarantined"
        " and ((p.text_source is null and p.image_path is not null)"
        "      or (p.text_source is not null and " + NOT_SET_ASIDE + " and a.extracted_at is null))",
        (case_id,),
    )
    row = await cur.fetchone()
    return int(row[0]) if row else 0


async def page_numbers_waiting_for_words(conn: AsyncConnection, case_id: uuid.UUID) -> list[int]:
    cur = await conn.execute(
        "select bundle_page_no from app.pages"
        " where bundle_id = (select bundle_id from app.cases where id = %s)"
        " and text_source is null and image_path is not null and not quarantined order by bundle_page_no",
        (case_id,),
    )
    return [int(r[0]) for r in await cur.fetchall()]


async def close_runs(conn: AsyncConnection, case_id: uuid.UUID, by_job: uuid.UUID, resumable: Sequence[str]) -> int:
    """A new bundle job takes over the case's open runs that are not healthy (parent paused or failed, or a stop asked
    after the parent was created): they are closed, oldest first. A healthy run stays open. Returns how many closed."""
    cur = await conn.execute("select app.pipeline_close_runs(%s, %s, %s)", (case_id, by_job, list(resumable)))
    row = await cur.fetchone()
    return int(row[0]) if row else 0


async def create_run(
    conn: AsyncConnection, job_id: uuid.UUID, case_id: uuid.UUID, *, batch_pages: int, window: int, child_queue: str
) -> None:
    await conn.execute(
        'insert into app.pipeline_runs (job_id, case_id, batch_pages, "window", child_queue)'
        " values (%s, %s, %s, %s, %s)",
        (job_id, case_id, batch_pages, window, child_queue),
    )


async def add_batches(
    conn: AsyncConnection, run: uuid.UUID, case_id: uuid.UUID, phase: str, planned: Sequence[PlannedBatch]
) -> None:
    for b in planned:
        await conn.execute(
            "insert into app.pipeline_batches"
            " (run_job_id, case_id, phase, seq, first_page_no, last_page_no, page_count)"
            " values (%s, %s, %s, %s, %s, %s, %s)",
            (run, case_id, phase, b.seq, b.first_page_no, b.last_page_no, b.page_count),
        )


async def set_run_state(
    conn: AsyncConnection, run: uuid.UUID, state: str, *, date_anchor: dt.date | None = None, set_anchor: bool = False
) -> None:
    """Moves the run to `state` (`ocr_ready`, `sort_waiting` or `sort_ready`: the planning steps). The anchor is
    written with the state that fixes it."""
    await conn.execute(
        "update app.pipeline_runs set state = %s, updated_at = now(),"
        " ready_at = case when right(%s, 6) = '_ready' then now() else ready_at end,"
        " date_anchor = case when %s then %s else date_anchor end"
        " where job_id = %s and state in ('ocr_waiting', 'ocr_ready')",
        (state, state, set_anchor, date_anchor, run),
    )


async def sort_batch_count(conn: AsyncConnection, run: uuid.UUID) -> int:
    """How many sort batches the run planned: none means no page was extracted in it."""
    cur = await conn.execute(
        "select count(*) from app.pipeline_batches where run_job_id = %s and phase = 'sort'", (run,)
    )
    row = await cur.fetchone()
    return int(row[0]) if row else 0


async def start_phase(conn: AsyncConnection, run: uuid.UUID) -> None:
    """Queues the first children of the phase just planned (up to the run's window)."""
    await conn.execute("select app.pipeline_start_phase(%s)", (run,))


async def enter_run(conn: AsyncConnection, run: uuid.UUID) -> str:
    """What a batch-mode parent does now: `end`, `wake_a`, `tail` or `park`."""
    cur = await conn.execute("select app.pipeline_enter(%s)", (run,))
    row = await cur.fetchone()
    return str(row[0]) if row else "end"


async def batch_scope(conn: AsyncConnection, child_job_id: uuid.UUID) -> tuple[str, BatchScope] | None:
    """The batch a child job was queued for (phase and scope), or None when the batch is finished or its run is
    closed or gone: a retry of a child that already did its work, or one whose run was stopped, has nothing to do."""
    cur = await conn.execute(
        "select b.phase, b.id, b.run_job_id, b.first_page_no, b.last_page_no, r.date_anchor"
        " from app.pipeline_batches b join app.pipeline_runs r on r.job_id = b.run_job_id"
        " where b.child_job_id = %s and b.completed_at is null and r.closed_at is null and r.state <> 'closed'",
        (child_job_id,),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    return str(row[0]), BatchScope(row[2], row[1], int(row[3]), int(row[4]), row[5])


async def complete_batch(conn: AsyncConnection, batch_id: uuid.UUID) -> bool:
    """Marks the batch finished and tops up or wakes the run (`app.pipeline_complete_batch`).

    CALLER RULE (reviewer, PR 17): call this FIRST in its own transaction, before touching any job row there. The
    function takes the run, page and batch rows and only then job rows, the order the heal sweep waits in; a
    transaction that had updated a job row before calling it could deadlock with the sweep."""
    cur = await conn.execute("select app.pipeline_complete_batch(%s)", (batch_id,))
    row = await cur.fetchone()
    return bool(row and row[0])


async def report_progress(conn: AsyncConnection, run: uuid.UUID) -> None:
    """Puts the run's step, bar and counts on the parent's row from live page counts."""
    await conn.execute("select app.pipeline_report_progress(%s)", (run,))


async def finish_run(conn: AsyncConnection, run: uuid.UUID) -> bool:
    """`finishing` -> `done`; False when the run was not finishing (closed, say)."""
    cur = await conn.execute("select app.pipeline_finish_run(%s)", (run,))
    row = await cur.fetchone()
    return bool(row and row[0])


async def heal_runs(conn: AsyncConnection, resumable: Sequence[str]) -> int:
    """The housekeeping sweep over every case's runs (`app.pipeline_heal_runs`); the number of changes."""
    cur = await conn.execute("select app.pipeline_heal_runs(%s)", (list(resumable),))
    row = await cur.fetchone()
    return int(row[0]) if row else 0


# The model lanes (decision 0049, migrations 0170 and 0171) -----------------------------------------


@dataclass(frozen=True)
class HeldFact:
    """A fact the case already holds on a page: what is needed to tell whether a reading is the same record."""

    kind: str
    status: str
    occurrence_id: str | None
    entry_anchor: str | None
    fields: dict[str, Any]
    field_word_ids: dict[str, list[str]]
    word_ids: list[str]
    opening_anchor: str | None = None  # the entry it was read under, if that is the page's first


_HELD = "f.kind, f.status, f.occurrence_id, f.entry_anchor, f.fields, f.field_word_ids, f.word_ids, f.opening_anchor"


async def held_facts(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> list[HeldFact]:
    cur = await conn.execute(
        f"select {_HELD} from app.facts f where f.case_id = %s and f.page_id = %s"  # noqa: S608
        " and coalesce(f.withdrawn_reason, '') not in ('reread', 'replaced')"  # the machine's own withdrawals
        " order by f.created_at, f.id",
        (case_id, page_id),
    )
    return [HeldFact(*r) for r in await cur.fetchall()]


async def previous_page_facts(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> list[HeldFact]:
    """The lanes' facts on the page before this one in the same document."""
    cur = await conn.execute(
        f"select {_HELD} from app.pages p join app.pages q on q.document_id = p.document_id"  # noqa: S608
        " and q.bundle_page_no = p.bundle_page_no - 1 join app.facts f on f.page_id = q.id"
        " where p.id = %s and not q.quarantined and f.case_id = %s and f.entry_anchor is not null"
        " and f.status <> 'rejected' order by f.created_at, f.id",
        (page_id, case_id),
    )
    return [HeldFact(*r) for r in await cur.fetchall()]


async def linkable_pages(
    conn: AsyncConnection, case_id: uuid.UUID, *, first: int | None = None, last: int | None = None
) -> list[tuple[uuid.UUID, int, bool]]:
    """The pages whose opening entry may have to be linked, as (page, number, whether the page before it in the same
    document holds an entry to continue). Without one, only a page still carrying an older link is listed, so that it
    gets its own anchor back; a quarantined page before it holds none. In page order, within `first` to `last`."""
    cur = await conn.execute(
        "select q.id, q.bundle_page_no, e.held from app.pages p join app.pages q on q.document_id = p.document_id"
        " and q.bundle_page_no = p.bundle_page_no + 1"
        " cross join lateral (select not p.quarantined and exists (select 1 from app.facts f where f.page_id = p.id"
        " and f.case_id = %(case)s and f.entry_anchor is not null and f.status <> 'rejected') as held) e"
        " where not q.quarantined"
        " and q.bundle_page_no between coalesce(%(first)s, 0) and coalesce(%(last)s, 2147483647)"
        " and exists (select 1 from app.facts f where f.page_id = q.id and f.case_id = %(case)s"
        " and f.status = 'suggested' and f.opening_anchor is not null"
        " and (e.held or f.entry_anchor is distinct from f.opening_anchor))"
        " order by q.bundle_page_no",
        {"case": case_id, "first": first, "last": last},
    )
    return [(r[0], r[1], r[2]) for r in await cur.fetchall()]


async def lane_result_rows(conn: AsyncConnection, case_id: uuid.UUID) -> list[dict[str, Any]]:
    """The stage results of the current reading of each page of the case: what `lane_report.from_rows` takes."""
    cur = await conn.cursor(row_factory=dict_row).execute(
        "select r.*, r.reasons::text[] as reasons, r.reason_groups::text[] as reason_groups,"
        " r.action::text as action from app.page_stage_results r join app.pages p on p.id = r.page_id"
        " and p.reading = r.reading where p.bundle_id = (select bundle_id from app.cases where id = %s)"
        " order by p.bundle_page_no, r.stage_version",
        (case_id,),
    )
    return await cur.fetchall()


async def anchored_facts(
    conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID
) -> list[tuple[uuid.UUID, HeldFact]]:
    cur = await conn.execute(
        f"select f.id, {_HELD} from app.facts f where f.case_id = %s and f.page_id = %s"  # noqa: S608
        " and f.entry_anchor is not null and f.status <> 'rejected' order by f.created_at, f.id",
        (case_id, page_id),
    )
    return [(r[0], HeldFact(*r[1:])) for r in await cur.fetchall()]


async def set_entry_anchor(conn: AsyncConnection, fact_ids: Sequence[uuid.UUID], anchor: str) -> bool:
    """Whether any suggested fact's entry changed."""
    cur = await conn.execute(
        "update app.facts set entry_anchor = %s where id = any(%s) and status = 'suggested'"
        " and entry_anchor is distinct from %s",
        (anchor, list(fact_ids), anchor),
    )
    return cur.rowcount > 0


async def page_states_of(conn: AsyncConnection, page_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
    cur = await conn.execute("select id, state from app.pages where id = any(%s)", (list(page_ids),))
    return {r[0]: r[1] for r in await cur.fetchall()}


async def has_stage_result(conn: AsyncConnection, page_id: uuid.UUID, stage: str, version: int) -> bool:
    cur = await conn.execute(
        "select 1 from app.page_stage_results r join app.pages p on p.id = r.page_id and p.reading = r.reading"
        " where r.page_id = %s and r.stage = %s and r.stage_version = %s",
        (page_id, stage, version),
    )
    return await cur.fetchone() is not None


async def add_page_result(
    conn: AsyncConnection,
    page_id: uuid.UUID,
    stage: str,
    version: int,
    answer_ids: Sequence[uuid.UUID],
    *,
    failed: bool,
    lane_reached: int,
) -> None:
    await conn.execute(
        "insert into app.page_stage_results (page_id, stage, stage_version, reading, answer_ids, failed, lane_reached)"
        " select id, %s, %s, reading, %s, %s, %s from app.pages where id = %s"
        " on conflict (page_id, stage, stage_version, reading) do nothing",
        (stage, version, list(answer_ids), failed, lane_reached, page_id),
    )


async def add_lane_result(
    conn: AsyncConnection, page_id: uuid.UUID, stage: str, version: int, lane: Mapping[str, Any]
) -> None:
    """One lane's line of the report (`lane_report`): counts, closed codes and ids only."""
    await conn.execute(
        "insert into app.page_stage_results (page_id, stage, stage_version, reading, lane, action, reasons,"
        " reason_groups, facts, added, regions_raised, regions_open, sweep_recovered, sweep_answer_ids,"
        " flagged_word_ids)"
        " select id, %s, %s, reading, %s, %s, %s::app.lane_reason[], %s::app.lane_reason_group[], %s, %s, %s, %s, %s,"
        " %s::uuid[], %s::text[] from app.pages where id = %s"
        " on conflict (page_id, stage, stage_version, reading) do nothing",
        (
            stage,
            version,
            lane["lane"],
            lane["action"],
            lane["reasons"],
            lane["groups"],
            lane["facts"],
            lane["added"],
            lane["regions_raised"],
            lane["regions_open"],
            lane["sweep_recovered"],
            lane["sweep_answer_ids"],
            lane["flagged"],
            page_id,
        ),
    )


async def mark_extracted(conn: AsyncConnection, page_id: uuid.UUID) -> None:
    """The page's reading at this stage version is already stored: it only stops waiting."""
    await conn.execute(
        "update app.page_analysis set extracted_at = now(), updated_at = now() where page_id = %s", (page_id,)
    )


async def replace_regions(
    conn: AsyncConnection, page_id: uuid.UUID, regions: Sequence[tuple[list[str], str]]
) -> list[uuid.UUID]:
    """The page's live regions become these. Returns the ids superseded and added, to be recorded."""
    cur = await conn.execute(
        "update app.page_regions set superseded_at = now() where page_id = %s and superseded_at is null returning id",
        (page_id,),
    )
    changed = [r[0] for r in await cur.fetchall()]
    for ids, reason in regions:
        added = await conn.execute(
            "insert into app.page_regions (page_id, word_ids, reason) values (%s, %s, %s) returning id",
            (page_id, ids, reason),
        )
        row = await added.fetchone()
        assert row is not None
        changed.append(row[0])
    return changed


async def add_possible_duplicates(
    conn: AsyncConnection, case_id: uuid.UUID, pairs: Sequence[tuple[uuid.UUID, uuid.UUID]]
) -> None:
    async with conn.cursor() as cur:
        await cur.executemany(
            "insert into app.fact_possible_duplicates (case_id, fact_id, other_fact_id) values (%s, %s, %s)",
            [(case_id, first, second) for first, second in pairs],
        )


# --- the one pass from scan to page files (ingest.py, ADR 0050) --------------------------------------------------


@dataclass(frozen=True)
class IngestDocument:
    id: uuid.UUID
    storage_path: str
    filename: str
    sha256: str | None  # what was uploaded, or what was unpacked
    parts: int | None
    scanned_sha256: str | None  # what the scanner was sent
    scanned_size: int | None
    first_page_no: int | None  # set once its pages have their numbers
    pages: int
    stored_size: int | None  # the upload's or the unpacked member's size


_INGEST = (
    "select d.id, d.storage_path, d.filename, d.sha256,"
    " (select max(u.chunk_count) from app.uploads u where u.document_id = d.id),"
    " s.sha256, s.size_bytes, s.first_page_no, coalesce(d.pages, 0),"
    " coalesce((select max(u.size) from app.uploads u where u.document_id = d.id),"
    "  (select dp.size from app.document_parts dp where dp.document_id = d.id))"
    " from app.documents d left join app.document_scans s on s.document_id = d.id"
)


async def unscanned_records(conn: AsyncConnection, case_id: uuid.UUID) -> list[IngestDocument]:
    cur = await conn.execute(
        _INGEST + " where d.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and d.storage_path is not null and d.kind = %s and s.document_id is null order by d.created_at, d.id",
        (case_id, RECORDS_KIND),
    )
    return [IngestDocument(*r) for r in await cur.fetchall()]


async def ingest_documents(conn: AsyncConnection, case_id: uuid.UUID) -> list[IngestDocument]:
    """Clean records files not yet cut to the last page, in the order that numbers them."""
    cur = await conn.execute(
        _INGEST + " where d.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and s.clean and s.split_at is null and d.kind = %s"
        # files found in one archive share a time: they keep their place in it
        " order by d.created_at, (select dp.part_no from app.document_parts dp where dp.document_id = d.id), d.id",
        (case_id, RECORDS_KIND),
    )
    return [IngestDocument(*r) for r in await cur.fetchall()]


async def ingest_document(conn: AsyncConnection, document_id: uuid.UUID) -> IngestDocument:
    cur = await conn.execute(_INGEST + " where d.id = %s", (document_id,))
    row = await cur.fetchone()
    assert row is not None
    return IngestDocument(*row)


async def is_numbered(conn: AsyncConnection, document_id: uuid.UUID) -> bool:
    """Whether the file has its page numbers already, or is done with."""
    cur = await conn.execute(
        "select 1 from app.document_scans where document_id = %s"
        " and (first_page_no is not null or split_at is not null)",
        (document_id,),
    )
    return await cur.fetchone() is not None


async def has_cut_page(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """Whether the case has any page that is not `failed`."""
    cur = await conn.execute(
        "select exists (select 1 from app.pages p join app.cases c on c.bundle_id = p.bundle_id"
        " where c.id = %s and p.state is distinct from 'failed')",
        (case_id,),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def refuse_scan(conn: AsyncConnection, document_id: uuid.UUID, signature: str) -> None:
    await conn.execute(
        "update app.document_scans set clean = false, signature = %s where document_id = %s", (signature, document_id)
    )


async def reserve_pages(conn: AsyncConnection, case_id: uuid.UUID, document_id: uuid.UUID, count: int) -> None:
    """Give the document its page numbers before any page is drawn; the rows follow as their files are stored.
    Numbers are never reused (PV-08). Call under `lock_bundle_numbering`; does nothing if already numbered."""
    cur = await conn.execute(
        "select 1 from app.document_scans where document_id = %s and split_at is null and first_page_no is null"
        " for update",
        (document_id,),
    )
    if await cur.fetchone() is None:
        return
    cur = await conn.execute(
        "update app.bundles b set page_high_water = %s + greatest(b.page_high_water,"
        " coalesce((select max(p.bundle_page_no) from app.pages p where p.bundle_id = b.id), 0))"
        " where b.id = (select bundle_id from app.cases where id = %s) returning b.page_high_water",
        (count, case_id),
    )
    row = await cur.fetchone()
    assert row is not None
    await conn.execute(
        "update app.document_scans set first_page_no = %s where document_id = %s",
        (int(row[0]) - count + 1, document_id),
    )
    await conn.execute("update app.documents set pages = %s where id = %s", (count, document_id))


async def made_pages(conn: AsyncConnection, document_id: uuid.UUID) -> set[int]:
    cur = await conn.execute("select source_page_index from app.pages where document_id = %s", (document_id,))
    return {int(r[0]) for r in await cur.fetchall()}


async def insert_page(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    page: PageRow,
    *,
    image_path: str | None,
    content_sha256: str | None,
) -> bool:
    """One page's row, written only once its files are stored (or it could not be drawn: no image). False if there."""
    cur = await conn.execute(
        "insert into app.pages (id, bundle_id, document_id, bundle_page_no, source_page_index, image_path,"
        " content_sha256, unreadable)"
        " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, %s, %s)"
        " on conflict do nothing returning id",
        (
            page.id,
            case_id,
            page.document_id,
            page.bundle_page_no,
            page.source_index,
            image_path,
            content_sha256,
            image_path is None,
        ),
    )
    return await cur.fetchone() is not None


async def record_new_pages(conn: AsyncConnection, page_ids: list[uuid.UUID]) -> None:
    """New `cut` pages as one cheap, chained revision (`app.record_page_moves`, 0170)."""
    await conn.execute("select app.record_page_moves(%s::uuid[])", (page_ids,))


async def mark_split(conn: AsyncConnection, document_id: uuid.UUID) -> None:
    await conn.execute("update app.document_scans set split_at = now() where document_id = %s", (document_id,))


async def pages_to_redraw(conn: AsyncConnection, case_id: uuid.UUID) -> list[PageRow]:
    """`pages_without_image` of files already cut to the last page (the rest are still the one pass's own)."""
    unfinished = await conn.execute(
        "select p.id from app.pages p join app.document_scans s on s.document_id = p.document_id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) and s.split_at is null",
        (case_id,),
    )
    skip = {r[0] for r in await unfinished.fetchall()}
    return [p for p in await pages_without_image(conn, case_id) if p.id not in skip]


async def leave_for_one_pass(conn: AsyncConnection, document_ids: list[uuid.UUID]) -> None:
    await conn.execute("update app.documents set one_pass = true where id = any(%s)", (document_ids,))


async def left_for_one_pass(conn: AsyncConnection, case_id: uuid.UUID) -> set[uuid.UUID]:
    cur = await conn.execute(
        "select id from app.documents where bundle_id = (select bundle_id from app.cases where id = %s) and one_pass",
        (case_id,),
    )
    return {r[0] for r in await cur.fetchall()}


async def one_pass_pending(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """A records file the one pass numbered and has not finished, or was left and has not scanned."""
    cur = await conn.execute(
        "select exists (select 1 from app.documents d left join app.document_scans s on s.document_id = d.id"
        " where d.bundle_id = (select bundle_id from app.cases where id = %s) and d.kind = %s"
        " and d.storage_path is not null and ((d.one_pass and s.document_id is null)"
        " or (s.clean and s.first_page_no is not null and s.split_at is null)))",
        (case_id, RECORDS_KIND),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def case_progress(conn: AsyncConnection, case_id: uuid.UUID) -> tuple[str | None, bool]:
    """(processing state, whether the case has any page)."""
    cur = await conn.execute(
        "select c.processing_state, exists (select 1 from app.pages p where p.bundle_id = c.bundle_id)"
        " from app.cases c where c.id = %s",
        (case_id,),
    )
    row = await cur.fetchone()
    assert row is not None
    return row[0], bool(row[1])


async def hide_pages(conn: AsyncConnection, document_id: uuid.UUID) -> None:
    """Every page already made from a file found to be unsafe stops being shown."""
    await conn.execute(
        "update app.pages set quarantined = true, quarantined_at = now() where document_id = %s and not quarantined",
        (document_id,),
    )


async def earlier_split_times(conn: AsyncConnection, case_id: uuid.UUID, job_id: uuid.UUID) -> tuple[int, int | None]:
    """(time this job's earlier runs of the split took, the first page's time as the first of them recorded it)."""
    cur = await conn.execute(
        "select coalesce(sum(ms), 0), (array_agg(first_page_ms order by started_at)"
        " filter (where first_page_ms is not null))[1]"
        " from app.stage_timings where case_id = %s and job_id = %s and stage = 'split'",
        (case_id, job_id),
    )
    row = await cur.fetchone()
    assert row is not None
    return int(row[0]), row[1]


async def has_unfinished_pages(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """Whether an earlier run of the one pass stored pages of a file it did not finish."""
    cur = await conn.execute(
        "select exists (select 1 from app.pages p join app.document_scans s on s.document_id = p.document_id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and s.clean and s.first_page_no is not null and s.split_at is null)",
        (case_id,),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


# --- page events (progressive.py, ADR 0050) ---------------------------------------------------------------------

CLAIM_LEASE = "15 minutes"  # a claim older than this belongs to a worker that died


async def any_page_read(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    cur = await conn.execute(
        "select exists (select 1 from app.pages where bundle_id = (select bundle_id from app.cases where id = %s)"
        " and text_source is not null)",
        (case_id,),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def pages_with_words_to_extract(conn: AsyncConnection, page_ids: Sequence[uuid.UUID]) -> list[uuid.UUID]:
    """Those of `page_ids` whose reading of words did not fail."""
    cur = await conn.execute(
        "select p.id from app.pages p left join app.page_analysis a on a.page_id = p.id"
        " where p.id = any(%s) and a.read_failure is null",
        (list(page_ids),),
    )
    return [r[0] for r in await cur.fetchall()]


async def claim_pages(conn: AsyncConnection, page_ids: Sequence[uuid.UUID], job_id: uuid.UUID) -> list[uuid.UUID]:
    """The pages `job_id` may now extract: those nobody else holds. Two claimers cannot both win a page (the second
    waits for the first's row lock, then sees its claim)."""
    cur = await conn.execute(
        "update app.pages set extract_job = %(job)s, extract_claimed_at = now() where id = any(%(ids)s)"
        " and (extract_job is null or extract_job = %(job)s or extract_claimed_at < now() - %(lease)s::interval)"
        " returning id",
        {"job": job_id, "ids": list(page_ids), "lease": CLAIM_LEASE},
    )
    return [r[0] for r in await cur.fetchall()]


async def release_pages(conn: AsyncConnection, page_ids: Sequence[uuid.UUID], job_id: uuid.UUID) -> None:
    await conn.execute(
        "update app.pages set extract_job = null, extract_claimed_at = null where id = any(%s) and extract_job = %s",
        (list(page_ids), job_id),
    )


async def renew_pages(conn: AsyncConnection, page_ids: Sequence[uuid.UUID], job_id: uuid.UUID) -> None:
    await conn.execute(
        "update app.pages set extract_claimed_at = now() where id = any(%s) and extract_job = %s",
        (list(page_ids), job_id),
    )


async def begin_own_run(conn: AsyncConnection, case_id: uuid.UUID) -> None:
    """The case's own job answers for its processing state from here: no other case's job finishes it."""
    await conn.execute(
        "update app.case_processing set reopened_with_bundle = false, updated_at = now()"
        " where case_id = %s and reopened_with_bundle",
        (case_id,),
    )


async def reopen_bundle_siblings(conn: AsyncConnection) -> None:
    """Every other `ready` case on the job's bundle leaves it: a page it shares is read or extracted again."""
    await conn.execute("select app.reopen_bundle_siblings()")


async def close_bundle_siblings(conn: AsyncConnection) -> None:
    """The cases `reopen_bundle_siblings` moved are `ready` again. Call once no page of the bundle is waiting."""
    await conn.execute("select app.close_bundle_siblings()")


async def page_event_times(conn: AsyncConnection, case_id: uuid.UUID) -> tuple[int, int]:
    """Milliseconds from the first file's upload to the first page cut and to the last page checked."""
    cur = await conn.execute(
        "with f as (select c.bundle_id, min(d.created_at) as began from app.cases c"
        "  join app.documents d on d.bundle_id = c.bundle_id where c.id = %s group by c.bundle_id)"
        " select coalesce(extract(epoch from min(p.created_at) - f.began) * 1000, 0)::bigint,"
        " coalesce(extract(epoch from max(p.state_changed_at) filter (where p.state = 'checked') - f.began)"
        "  * 1000, 0)::bigint"
        " from f join app.pages p on p.bundle_id = f.bundle_id group by f.began",
        (case_id,),
    )
    row = await cur.fetchone()
    return (int(row[0]), int(row[1])) if row else (0, 0)


@dataclass(frozen=True)
class StreamPage:
    id: uuid.UUID
    page_no: int
    has_words: bool
    state: str
    quarantined: bool
    extracted: bool
    copy: bool  # set aside as a copy or replaced: it is not sent to a model
    original_state: str | None  # of the page it follows; None when there is none, or that page is set aside
    to_compare: bool  # read, and not yet compared with the pages before it
    failure: str | None  # what an extracted page failed with
    drawn: bool  # it has its picture

    @property
    def needs_extraction(self) -> bool:
        return self.has_words and not self.extracted and not self.copy and not self.quarantined


async def stream_pages(conn: AsyncConnection, case_id: uuid.UUID) -> list[StreamPage]:
    """Every page of the case's bundle in page order."""
    cur = await conn.execute(
        "select p.id, p.bundle_page_no, p.text_source is not null, p.state, p.quarantined,"  # noqa: S608
        " a.extracted_at is not null,"
        " (not " + NOT_SET_ASIDE + " or " + SHOWN_AS_COPY + "),"
        " orig.state,"
        " a.word_count is not null and a.duplicate_checked_at is null and not p.quarantined and " + stored_by() + ","
        " case when a.read_failure is not null then 'ocr_failed'"
        "  when a.extraction is null and a.reason = 'invalid_output' then 'extraction_failed' end,"
        " p.image_path is not null"
        " from app.pages p left join app.page_analysis a on a.page_id = p.id"
        " left join app.pages orig on orig.id = coalesce(p.superseded_by_page_id, p.duplicate_of_page_id)"
        "  and not orig.quarantined"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s) order by p.bundle_page_no",
        (str(case_id), case_id),
    )
    return [StreamPage(*r) for r in await cur.fetchall()]


# the allowed moves (state-machines.md "Page") that lead from each state to each target
_PATHS: dict[str, dict[str, tuple[PageStateName, ...]]] = {
    "words_available": {
        "cut": ("words_available",),
        "extracted": ("words_available",),
        "checked": ("words_available",),
        "failed": ("words_available",),
    },
    "checked": {
        "cut": ("words_available", "extracted", "checked"),
        "words_available": ("extracted", "checked"),
        "extracted": ("checked",),
        "failed": ("words_available", "extracted", "checked"),
    },
    "failed": {
        "cut": ("failed",),
        "words_available": ("failed",),
        "extracted": ("failed",),
        "checked": ("words_available", "failed"),
    },
}


async def walk(conn: AsyncConnection, targets: Mapping[uuid.UUID, tuple[PageStateName, FailureReason | None]]) -> None:
    """Take each page to its target state by allowed moves; a page already there is left alone. Worker only."""
    if not targets:
        return
    await page_states.lock_bundle_revisions(conn)
    cur = await conn.execute("select id, state from app.pages where id = any(%s)", (list(targets),))
    paths = {page_id: _PATHS[targets[page_id][0]].get(state, ()) for page_id, state in await cur.fetchall()}
    for step in range(max(map(len, paths.values()), default=0)):
        await page_states.advance_pages(
            conn,
            [
                PageMove(page_id, path[step], targets[page_id][1] if path[step] == "failed" else None)
                for page_id, path in paths.items()
                if len(path) > step
            ],
        )
