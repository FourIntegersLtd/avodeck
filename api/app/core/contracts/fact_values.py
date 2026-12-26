"""`facts.value` sealed with the case key, like page text (ADR 0032; decided 2026-10-18; migration 0242).

The value is copied from the page and can hold names, so it is written to `facts.value_sealed` under the purpose
`facts/{fact_id}/value` and `value` is left null. Rows from before are plain until the `seal_fact_values` job
reaches them, so every reader takes the sealed copy when there is one and else the plain column. Nothing compares,
sorts or searches the value in SQL. The check log keeps copies of the sealed blob
(`fact_verifications.old_value_sealed` / `new_value_sealed`), opened under the same purpose.

The code may be running before 0242 is applied: then everything is written and read plain.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, MutableMapping
from typing import Any

from psycopg import AsyncConnection

from app.core.crypto import CaseCrypto, CryptoError

CryptoSource = CaseCrypto | Callable[[], CaseCrypto] | None
"""The case crypto, or how to get it: asked for only when there is something sealed to open."""

_ready = False


def value_purpose(fact_id: uuid.UUID) -> str:
    return f"facts/{fact_id}/value"


async def sealing_ready(conn: AsyncConnection) -> bool:
    """Whether 0242 is applied. Once it is, that is remembered; until then it is asked again."""
    global _ready
    if not _ready:
        cur = await conn.execute(
            "select exists (select 1 from pg_catalog.pg_attribute where attrelid = 'app.facts'::regclass"
            " and attname = 'value_sealed' and not attisdropped)"
        )
        row = await cur.fetchone()
        _ready = bool(row and row[0])
    return _ready


async def value_columns(conn: AsyncConnection, alias: str = "f") -> str:
    """`value, value_sealed` of `app.facts` (as `alias`) for a select list, before 0242 too."""
    sealed = f"{alias}.value_sealed" if await sealing_ready(conn) else "null::bytea as value_sealed"
    return f"{alias}.value, {sealed}"


async def seal_value(
    conn: AsyncConnection, crypto: CaseCrypto, case_id: uuid.UUID, fact_id: uuid.UUID, value: str
) -> bytes:
    return await crypto.encrypt(conn, case_id, value.encode(), purpose=value_purpose(fact_id))


async def open_value(
    conn: AsyncConnection,
    crypto: CryptoSource,
    case_id: uuid.UUID,
    fact_id: uuid.UUID,
    plain: str | None,
    sealed: bytes | None,
) -> str | None:
    """The fact's value in plain text, in memory only (never logged). Refuses rather than showing no value when
    it is sealed and there is no key service to open it with."""
    if sealed is None:
        return plain
    if crypto is None:
        raise CryptoError("a sealed fact value cannot be opened without the case key service")
    if not isinstance(crypto, CaseCrypto):
        crypto = crypto()
    opened = await crypto.decrypt(conn, case_id, bytes(sealed), purpose=value_purpose(fact_id))
    return opened.decode()


async def open_rows(
    conn: AsyncConnection,
    crypto: CryptoSource,
    case_id: uuid.UUID,
    rows: Iterable[MutableMapping[str, Any]],
    *,
    id_key: str = "id",
    keep_sealed: bool = False,
) -> None:
    """Puts the plain value in each row's `value`, from its `value_sealed` (taken off the row unless kept)."""
    for row in rows:
        sealed = row["value_sealed"] if keep_sealed else row.pop("value_sealed", None)
        row["value"] = await open_value(conn, crypto, case_id, row[id_key], row["value"], sealed)
