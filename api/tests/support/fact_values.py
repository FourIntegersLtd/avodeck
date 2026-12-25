"""Reading a sealed fact value back in tests (`facts.value_sealed`, `fact_verifications.*_value_sealed`)."""

from __future__ import annotations

import uuid
from typing import Any

import psycopg

from app.core.crypto import CaseCrypto, key_provider_from_env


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
