"""Slice B, screen S09 (U-067): a fact says when the computer was not sure of the words it cites.

`GET /v1/cases/{id}/pages/{n}/facts` carries `unsure_words`, true when any cited word was read with low
confidence and the expert has not typed it themselves. Still behind rule 3.
"""

# ruff: noqa: F811 (the fixtures of the checking tests are imported and then named as arguments)

from __future__ import annotations

from datetime import date
from typing import Any

import psycopg
import pytest

from tests.http.test_reader_verify_routes import CRYPTO, aconn, app, base, facts, read, world  # noqa: F401
from tests.support.facts_seed import insert_fact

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


async def test_a_figure_or_date_in_handwriting_is_unsure_however_sure_the_reading(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    """ "8.9" read as "89" was read with confidence (BLOCKS-004), and the mark stays once the fact is checked."""
    client, page = world["client"], world["page_id"]
    ids = [r[0] for r in admin.execute("select word_id from app.ocr_words where page_id = %s order by n", (page,))]

    def fact(value: str, words: list[str], dated: list[str]) -> str:
        fact_id = insert_fact(admin, world["case"], page, "result", {}, value, words, date(1986, 5, 12), "suggested")
        admin.execute("update app.facts set date_word_ids = %s where id = %s", (dated, fact_id))
        return str(fact_id)

    figure = fact("TSH 89", ids[0:2], [])
    words_only = fact("seen well", ids[0:2], [])
    by_date = fact("seen well", ids[0:2], [ids[4]])
    split = fact("TSH 8 9", ids[0:2], [])  # the words cannot be told apart: all of them
    detail = fact("seen well", ids[0:2], [])
    dated_only = fact("seen well", ids[0:2], [])
    for fact_id, fields in (
        (detail, '{"examination": "1 x 28"}'),
        (dated_only, '{"date": "12.5.86", "seen": "12 May 1986"}'),
    ):
        admin.execute("update app.facts set fields = %s where id = %s", (fields, fact_id))
    admin.execute(
        "update app.ocr_words set handwritten = true, confidence = 0.97 where page_id = %s and word_id = any(%s)",
        (page, [ids[0], ids[1], ids[4]]),
    )
    await read(client, world)

    async def unsure() -> dict[str, list[str]]:
        got = (await client.get(f"{base(world)}/pages/118/facts")).json()["facts"]
        return {f["id"]: f["unsure_word_ids"] for f in got}

    shown = await unsure()
    assert shown[figure] == [ids[1]]
    assert shown[words_only] == shown[dated_only] == []
    assert shown[detail] == ids[0:2], "a figure in a detail: the words that give it cannot be told apart"
    assert shown[by_date] == [ids[4]]
    assert shown[split] == ids[0:2]
    admin.execute("update app.ocr_words set handwritten = false where page_id = %s", (page,))
    assert set(map(tuple, (await unsure()).values())) == {()}, "typed print read with confidence is not marked"
