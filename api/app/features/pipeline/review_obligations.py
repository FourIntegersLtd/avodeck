"""The ledger of what the named expert has to read (migration 0181, ninth review 2). Append-only; ids and keys only.

An obligation has ended once it has a disposition or the named expert has a read of its picture. When the picture is
replaced, cut in two or set aside as a confirmed copy, the ones not ended (a quarantined page's too, since a quarantine
can be undone) are copied to where the words now are, one transfer row each, and the old ones are disposed
`transferred`.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace

from psycopg import AsyncConnection

from app.core.contracts.review_obligations import UNENDED, GivenAway, given_away

PROCESSING = "processing_exception"
AI_POSITIVE = "ai_positive"
NO_WORDS, OCR_FAILED, EXTRACTION_FAILED, TOO_LONG = "no_words", "ocr_failed", "extraction_failed", "too_long"


@dataclass(frozen=True)
class _Open:
    id: uuid.UUID
    origin: str
    label_key: str
    issue_id: uuid.UUID | None
    run_id: uuid.UUID | None
    entry_id: uuid.UUID | None
    entry_kind: str | None
    entry_first_n: int | None
    entry_last_n: int | None
    text_version_id: uuid.UUID | None


class Given:
    """The readings the case's pages gave to pages kept, for one run: the whole ledger is loaded at most once, and only
    when a page asked about gave one."""

    def __init__(self, conn: AsyncConnection, case_id: uuid.UUID) -> None:
        self._conn, self._case_id = conn, case_id
        self._pages: set[uuid.UUID] | None = None
        self._away: GivenAway | None = None

    async def handed_on(self, page_id: uuid.UUID) -> list[uuid.UUID]:
        away = await self._of(page_id)
        return [] if away is None else away.handed_on.get(page_id, [])

    async def came_back(self, page_id: uuid.UUID) -> list[uuid.UUID]:
        away = await self._of(page_id)
        return [] if away is None else away.came_back.get(page_id, [])

    async def _of(self, page_id: uuid.UUID) -> GivenAway | None:
        if self._pages is None:
            cur = await self._conn.execute(
                "select distinct o.page_id from app.page_review_obligations o"
                " join app.page_review_obligation_transfers t on t.from_obligation_id = o.id"
                " and t.kind = 'transferred_to_duplicate' where o.case_id = %s",
                (self._case_id,),
            )
            self._pages = {r[0] for r in await cur.fetchall()}
        if page_id not in self._pages:
            return None
        if self._away is None:
            self._away = await given_away(self._conn, self._case_id)
        return self._away


async def add(
    conn: AsyncConnection,
    *,
    case_id: uuid.UUID,
    page_id: uuid.UUID,
    source_version_id: uuid.UUID,
    origin: str,
    label_key: str,
    issue_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    entry_id: uuid.UUID | None = None,
    entry_kind: str | None = None,
    entry_first_n: int | None = None,
    entry_last_n: int | None = None,
    text_version_id: uuid.UUID | None = None,
) -> uuid.UUID | None:
    """The obligation's id, or None when the same one is already there."""
    cur = await conn.execute(
        "insert into app.page_review_obligations (case_id, page_id, source_version_id, origin, label_key, issue_id,"
        " run_id, entry_id, entry_kind, entry_first_n, entry_last_n, text_version_id)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) on conflict do nothing returning id",
        (
            case_id,
            page_id,
            source_version_id,
            origin,
            label_key,
            issue_id,
            run_id,
            entry_id,
            entry_kind,
            entry_first_n,
            entry_last_n,
            text_version_id,
        ),
    )
    row = await cur.fetchone()
    return None if row is None else uuid.UUID(str(row[0]))


async def known(conn: AsyncConnection, source_version_id: uuid.UUID, origin: str, entry_id: uuid.UUID | None) -> bool:
    """Whether the version already has this obligation, whatever words it was judged on."""
    cur = await conn.execute(
        "select 1 from app.page_review_obligations where source_version_id = %s and origin = %s"
        " and entry_id is not distinct from %s and issue_id is null limit 1",
        (source_version_id, origin, entry_id),
    )
    return await cur.fetchone() is not None


async def open_on_version(conn: AsyncConnection, case_id: uuid.UUID, source_version_id: uuid.UUID) -> list[uuid.UUID]:
    return [o.id for o in await _open(conn, case_id, "o.source_version_id = %s", source_version_id)]


async def _open(
    conn: AsyncConnection, case_id: uuid.UUID, where: str, value: uuid.UUID | list[uuid.UUID], which: str = UNENDED
) -> list[_Open]:
    cur = await conn.execute(
        "select o.id, o.origin, o.label_key, o.issue_id, o.run_id, o.entry_id, o.entry_kind, o.entry_first_n,"  # noqa: S608
        " o.entry_last_n, o.text_version_id from app.page_review_obligations o"
        f" where o.case_id = %s and {where} and {which} order by o.created_at, o.id",
        (case_id, value),
    )
    return [_Open(*r) for r in await cur.fetchall()]


async def _copy(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    old: _Open,
    page_id: uuid.UUID,
    version_id: uuid.UUID,
    kind: str,
    *,
    text_version_id: uuid.UUID | None,
) -> bool:
    """Copies `old` to the version, with its transfer row. False when it could not be given one: the same obligation
    is there with a parent already, or has ended, and one that has ended cannot stand for this one.

    Two on a split page that differ only by the words they were judged on are equal on a half, and a row takes one
    transfer. The second is given a row of its own there, under a made-up entry id derived from it and the half, so that
    it can leave the split page. A half that has a copy of `old` on any of its pictures has it already: its own new
    pictures carry it on."""
    if kind == "carried_to_split" and await _copied_to_page(conn, old.id, page_id):
        return False
    fields = {
        "case_id": case_id,
        "page_id": page_id,
        "source_version_id": version_id,
        "origin": old.origin,
        "label_key": old.label_key,
        "issue_id": old.issue_id,
        "run_id": old.run_id,
        "entry_id": old.entry_id,
        "entry_kind": old.entry_kind,
        "entry_first_n": old.entry_first_n,
        "entry_last_n": old.entry_last_n,
        "text_version_id": text_version_id,
    }
    made = await add(conn, **fields)  # type: ignore[arg-type]
    if made is None:
        cur = await conn.execute(
            "select o.id, d.obligation_id is not null from app.page_review_obligations o"
            " left join app.page_review_dispositions d on d.obligation_id = o.id"
            " where o.source_version_id = %s and o.origin = %s"
            " and o.issue_id is not distinct from %s and o.entry_id is not distinct from %s"
            " and o.text_version_id is not distinct from %s",
            (version_id, old.origin, old.issue_id, old.entry_id, text_version_id),
        )
        row = await cur.fetchone()
        assert row is not None
        if row[1]:
            return False
        made = uuid.UUID(str(row[0]))
    cur = await conn.execute(
        "insert into app.page_review_obligation_transfers (case_id, from_obligation_id, to_obligation_id, kind)"
        " values (%s, %s, %s, %s) on conflict (to_obligation_id) do nothing returning id",
        (case_id, old.id, made, kind),
    )
    if await cur.fetchone() is not None:
        return True
    if kind != "carried_to_split":
        return False
    own = replace(old, entry_id=uuid.uuid5(old.id, str(page_id)))
    return await _copy(conn, case_id, own, page_id, version_id, kind, text_version_id=text_version_id)


async def _copied_to_page(conn: AsyncConnection, from_id: uuid.UUID, page_id: uuid.UUID) -> bool:
    cur = await conn.execute(
        "select 1 from app.page_review_obligation_transfers t"
        " join app.page_review_obligations o on o.id = t.to_obligation_id"
        " where t.from_obligation_id = %s and o.page_id = %s limit 1",
        (from_id, page_id),
    )
    return await cur.fetchone() is not None


async def _dispose(conn: AsyncConnection, case_id: uuid.UUID, obligation_id: uuid.UUID) -> None:
    await conn.execute(
        "insert into app.page_review_dispositions (obligation_id, case_id, kind) values (%s, %s, 'transferred')"
        " on conflict (obligation_id) do nothing",
        (obligation_id, case_id),
    )


async def carry_to_new_version(
    conn: AsyncConnection, case_id: uuid.UUID, old_version_id: uuid.UUID, page_id: uuid.UUID, new_version_id: uuid.UUID
) -> None:
    """The page's picture was replaced: what was still to read on the old one is to read on the new one."""
    for old in await _open(conn, case_id, "o.source_version_id = %s", old_version_id):
        moved = await _copy(
            conn,
            case_id,
            old,
            page_id,
            new_version_id,
            "carried_to_new_version",
            text_version_id=old.text_version_id,  # the same page, so the words it was judged on still name it
        )
        if moved:
            await _dispose(conn, case_id, old.id)


async def carry_to_split(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    parent_page_id: uuid.UUID,
    child_page_ids: Sequence[uuid.UUID],
    given_by: Given | None = None,
) -> None:
    """Copies the split page's open obligations to every half and retires its versions. Does nothing until every half
    has a version of its own."""
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"split_carry:{parent_page_id}",))
    cur = await conn.execute(
        "select page_id, id from app.page_source_versions where case_id = %s and superseded_at is null"
        " and page_id = any(%s)",
        (case_id, list(child_page_ids)),
    )
    halves: dict[uuid.UUID, uuid.UUID] = {page: version for page, version in await cur.fetchall()}
    if not child_page_ids or len(halves) < len(set(child_page_ids)):
        return
    # those it gave to a page kept go too while unread there: they come back to the halves, not to a page that is gone
    given = await (given_by or Given(conn, case_id)).handed_on(parent_page_id)
    owed = await _open(conn, case_id, "o.page_id = %s", parent_page_id)
    if given:
        owed += await _open(conn, case_id, "o.id = any(%s)", given, "true")
    for old in owed:
        moved = [
            await _copy(conn, case_id, old, page, halves[page], "carried_to_split", text_version_id=None)
            for page in child_page_ids
        ]
        if any(moved):
            await _dispose(conn, case_id, old.id)
    for table in ("page_text_versions", "page_source_versions"):
        await conn.execute(
            f"update app.{table} set superseded_at = now() where case_id = %s and page_id = %s"  # noqa: S608
            " and superseded_at is null",
            (case_id, parent_page_id),
        )


async def transfer_duplicate(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    set_aside_page_id: uuid.UUID,
    kept_page_id: uuid.UUID,
    given_by: Given | None = None,
) -> bool:
    """A confirmed copy's open obligations, those that came back to it included, move to the page that is kept only
    when both the picture and the words are the same. Anything weaker leaves them where they are. True when any
    moved."""
    cur = await conn.execute(
        "select t.id, t.source_version_id from app.page_source_versions a"
        " join app.page_source_versions b on b.picture_sha256 = a.picture_sha256"
        " join app.page_text_versions s on s.page_id = a.page_id and s.superseded_at is null"
        " join app.page_text_versions t on t.page_id = b.page_id and t.superseded_at is null"
        " and t.words_fingerprint = s.words_fingerprint"
        " where a.case_id = %s and b.case_id = a.case_id and a.page_id = %s and b.page_id = %s"
        " and a.superseded_at is null and b.superseded_at is null",
        (case_id, set_aside_page_id, kept_page_id),
    )
    same = await cur.fetchone()
    if same is None:
        return False
    text_version, source_version = same
    owed = await _open(conn, case_id, "o.page_id = %s", set_aside_page_id)
    back = await (given_by or Given(conn, case_id)).came_back(set_aside_page_id)
    if back:
        owed += await _open(conn, case_id, "o.id = any(%s)", back, "true")
    any_moved = False
    for old in owed:
        moved = await _copy(
            conn,
            case_id,
            old,
            kept_page_id,
            source_version,
            "transferred_to_duplicate",
            text_version_id=None if old.text_version_id is None else text_version,
        )
        if moved:
            await _dispose(conn, case_id, old.id)
            any_moved = True
    return any_moved
