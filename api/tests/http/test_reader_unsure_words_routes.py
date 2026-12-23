"""Slice B, screen S09 (U-067): a fact says when the computer was not sure of the words it cites.

`GET /v1/cases/{id}/pages/{n}/facts` carries `unsure_words`, true when any cited word was read with low
confidence and the expert has not typed it themselves. Still behind rule 3.
"""

# ruff: noqa: F811 (the fixtures of the checking tests are imported and then named as arguments)

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from tests.http.test_reader_verify_routes import CRYPTO, aconn, app, base, facts, read, world  # noqa: F401

pytestmark = pytest.mark.anyio


async def test_a_fact_on_shaky_words_says_so_and_others_do_not(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = world["client"]
    first = admin.execute(
        "select id, word_ids from app.facts where page_id = %s order by created_at, id limit 1", (world["page_id"],)
    ).fetchone()
    assert first is not None
    changed = admin.execute(
        "update app.ocr_words set confidence = 0.3 where page_id = %s and word_id = %s",
        (world["page_id"], first[1][0]),
    )
    assert changed.rowcount == 1
    await read(client, world)

    got = (await client.get(f"{base(world)}/pages/118/facts")).json()["facts"]

    by_id = {f["id"]: f for f in got}
    assert by_id[str(first[0])]["unsure_words"] is True
    others = [f for f in got if not set(f["word_ids"]) & {first[1][0]}]
    assert all(f["unsure_words"] is False for f in others)
