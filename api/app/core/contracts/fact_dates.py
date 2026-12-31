"""Resolve a fact's calendar date from printed OCR words (slice A implements; slice B calls on verify)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any, Protocol

from psycopg import AsyncConnection

from app.core.contracts.pipeline import EntryPoint
from app.core.packs import MergedPack

DATE_BASIS_PRINTED = "printed"
DATE_BASIS_EXPERT = "expert_entered"  # a date the expert typed, not one read from the page


class ResolveFactEventDate(Protocol):
    def __call__(
        self,
        kind: str,
        fields: Mapping[str, Any],
        word_ids: Sequence[str],
        ordered: Sequence[tuple[str, str]],
        struck: set[str],
        pack: MergedPack,
        *,
        allow_century: bool = False,
        anchor: dt.date | None = None,
        dates_of_birth: Collection[dt.date] = (),
        boxes: Sequence[tuple[str, Sequence[float]]] | None = None,
    ) -> tuple[dt.date | None, str | None]: ...


_resolve_entry: EntryPoint[ResolveFactEventDate] = EntryPoint("resolve_fact_event_date")


def register_resolve_fact_event_date(fn: ResolveFactEventDate) -> ResolveFactEventDate:
    return _resolve_entry.register(fn)


async def latest_printed_date(conn: AsyncConnection, case_id: uuid.UUID) -> dt.date | None:
    """The latest date printed in full on any page of the case read so far (never after today)."""
    cur = await conn.execute(
        "select max(d) from app.page_analysis a, unnest(a.printed_dates) d where a.bundle_id = (select bundle_id from "
        "app.cases where id = %s) and d <= %s",
        (case_id, dt.date.today()),
    )
    row = await cur.fetchone()
    return row[0] if row and row[0] else None


async def received_day(conn: AsyncConnection, case_id: uuid.UUID) -> dt.date:
    """The day the bundle was received: the latest day given on a document, or else the day it was uploaded;
    never after today."""
    cur = await conn.execute(
        "select least(current_date, max(coalesce(received_on, created_at::date))) from app.documents"
        " where bundle_id = (select bundle_id from app.cases where id = %s)",
        (case_id,),
    )
    row = await cur.fetchone()
    return row[0] if row and row[0] else dt.date.today()


async def case_anchor(conn: AsyncConnection, case_id: uuid.UUID) -> dt.date:
    """The date a two-digit year is read back from: the day the papers were received (N-005)."""
    return await received_day(conn, case_id)


def resolve_fact_event_date(
    kind: str,
    fields: Mapping[str, Any],
    word_ids: Sequence[str],
    ordered: Sequence[tuple[str, str]],
    struck: set[str],
    pack: MergedPack,
    *,
    allow_century: bool = False,
    anchor: dt.date | None = None,
    dates_of_birth: Collection[dt.date] = (),
    boxes: Sequence[tuple[str, Sequence[float]]] | None = None,
) -> tuple[dt.date | None, str | None]:
    return _resolve_entry.get()(
        kind,
        fields,
        word_ids,
        ordered,
        struck,
        pack,
        allow_century=allow_century,
        anchor=anchor,
        dates_of_birth=dates_of_birth,
        boxes=boxes,
    )
