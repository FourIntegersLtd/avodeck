"""Reading a sealed fact value back in tests (`facts.value_sealed`, `fact_verifications.*_value_sealed`)."""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from psycopg.rows import tuple_row

from app.core.crypto import CaseCrypto, key_provider_from_env
from app.core.db import Database


async def open_sealed(
    admin_dsn: str, crypto: CaseCrypto, case_id: uuid.UUID, fact_id: Any, plain: str | None, sealed: bytes | None
) -> str | None:
    """The value as the application reads it: the sealed copy when there is one, else the plain column."""
    if sealed is None:
        return plain
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as conn:
        opened = await crypto.decrypt(conn, case_id, bytes(sealed), purpose=f"facts/{fact_id}/value")
    return opened.decode()


def cell_crypto() -> CaseCrypto:
    return CaseCrypto(key_provider_from_env())


def open_now(admin: psycopg.Connection, crypto: CaseCrypto, case_id: uuid.UUID, fact_id: Any, sealed: bytes) -> str:
    """`open_sealed` for a test that is not async: unwraps the case's key with the cell's provider."""
    with admin.cursor(row_factory=tuple_row) as cur:
        cur.execute("select wrapped_key from app.case_keys where case_id = %s", (case_id,))
        row = cur.fetchone()
    assert row is not None
    key = crypto.provider.decrypt_data_key(bytes(row[0]), {"case_id": str(case_id)})
    aad = case_id.bytes + f"|facts/{fact_id}/value".encode()
    return (AESGCM(key).decrypt(bytes(sealed)[1:13], bytes(sealed)[13:], aad)).decode()


def log_as_read(admin: psycopg.Connection, crypto: CaseCrypto, fact_id: Any, columns: str) -> list[tuple[Any, ...]]:
    """The fact's check-log rows with `old_value` / `new_value` as the application reads them: the sealed copy when
    there is one. `columns` is a fixed list from a test."""
    names = [c.strip() for c in columns.split(",")]
    with admin.cursor(row_factory=tuple_row) as cur:
        cur.execute(
            f"select {columns}, case_id, old_value_sealed, new_value_sealed from app.fact_verifications"  # noqa: S608
            " where fact_id = %s order by seq",
            (fact_id,),
        )
        rows = cur.fetchall()
    out = []
    for row in rows:
        got, (case_id, old, new) = list(row[: len(names)]), row[len(names) :]
        for name, sealed in (("old_value", old), ("new_value", new)):
            if sealed is not None:
                got[names.index(name)] = open_now(admin, crypto, case_id, uuid.UUID(str(fact_id)), sealed)
        out.append(tuple(got))
    return out


async def seal_case(worker_dsn: str, crypto: CaseCrypto, case_id: uuid.UUID) -> int:
    """Seals every plain value of the case, as the backfill does, so a test's seeded facts are sealed ones."""
    from app.features.pipeline.fact_seal import seal_batch

    database = Database(worker_dsn, max_size=1)
    await database.open()
    try:
        async with database.job(case_id) as conn:
            sealed = await seal_batch(conn, crypto, case_id, limit=10_000)
    finally:
        await database.close()
    assert sealed, "nothing was sealed, so the test would not be about a sealed value"
    return sealed
