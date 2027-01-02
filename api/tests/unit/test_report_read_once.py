"""Slice F: `ReadOnce`, the connection of one answer that only reads, asks the database each question once."""

from __future__ import annotations

from typing import Any, cast

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.features.report.read_once import ReadOnce

pytestmark = pytest.mark.anyio


class Rows:
    description = ("n", "s")

    def __init__(self, rows: list[Any]) -> None:
        self.rows = rows

    async def fetchall(self) -> list[Any]:
        return self.rows


class Database:
    """Answers with how many statements it has run, so an answer from memory shows."""

    def __init__(self) -> None:
        self.ran: list[tuple[str, Any]] = []
        self.factories: list[Any] = []

    async def execute(self, query: str, params: Any = None) -> Rows:
        self.ran.append((query, params))
        return Rows([(len(self.ran), "a"), (len(self.ran), "b")])

    def cursor(self, *, row_factory: Any = None) -> Any:
        self.factories.append(row_factory)
        outer = self

        class Cursor:
            description = ("n", "s")

            async def __aenter__(self) -> Cursor:
                return self

            async def __aexit__(self, *_: Any) -> None:
                return None

            async def execute(self, query: str, params: Any = None) -> None:
                self.found = await outer.execute(query, params)

            async def fetchall(self) -> list[Any]:
                return [{"n": n, "s": s} for n, s in self.found.rows]

        return Cursor()


def once() -> tuple[Database, AsyncConnection]:
    database = Database()
    return database, cast(AsyncConnection, ReadOnce(cast(AsyncConnection, database)))


async def test_the_same_question_is_asked_once_and_each_reader_gets_every_row() -> None:
    database, conn = once()
    first = await conn.execute("select a from t where id = %s", (1,))
    assert await first.fetchone() == (1, "a")
    second = await conn.execute("select a from t where id = %s", (1,))
    assert await second.fetchall() == [(1, "a"), (1, "b")]
    assert await first.fetchall() == [(1, "b")] and await first.fetchone() is None
    assert [str(c) for c in second.description or ()] == ["n", "s"]  # `questions.confirmed_questions` reads the names
    assert len(database.ran) == 1


async def test_another_question_or_other_values_are_asked() -> None:
    database, conn = once()
    for query, params in (("select a", (1,)), ("select a", ("1",)), ("select b", (1,)), ("select a", (True,))):
        await conn.execute(query, params)
    assert len(database.ran) == 4


async def test_a_change_goes_through_and_is_seen_by_what_is_read_after_it() -> None:
    database, conn = once()
    await conn.execute("select a", ())
    await conn.execute("insert into t values (%s)", (1,))
    await conn.execute("insert into t values (%s)", (1,))
    assert await (await conn.execute("select a", ())).fetchone() == (4, "a")


async def test_rows_asked_for_in_another_shape_are_not_mixed_up() -> None:
    database, conn = once()
    assert await (await conn.execute("select a", ())).fetchone() == (1, "a")
    for _ in range(2):
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute("select a", ())
            assert await cur.fetchall() == [{"n": 2, "s": "a"}, {"n": 2, "s": "b"}]
    assert len(database.ran) == 2 and database.factories == [dict_row]


async def test_a_read_that_starts_with_its_tables_is_remembered_and_forgets_nothing() -> None:
    database, conn = once()
    await conn.execute("select a", ())
    for _ in range(2):  # `updated_at` is a column, not a change
        await conn.execute("with links as (select updated_at from t) select * from links", ())
    await conn.execute("select a", ())
    assert len(database.ran) == 2


@pytest.mark.parametrize(
    "query",
    [
        "with x as (insert into t values (1) returning a) select * from x",
        "with x as (UPDATE t set a = 1 returning a) select * from x",
        "with x as (delete\nfrom t returning a) select * from x",
        "with x as (select 1) merge into t using x on true when matched then do nothing",
        "with x as (select a from t for update) select * from x",
    ],
)
async def test_a_statement_that_may_change_or_lock_goes_through_and_forgets(query: str) -> None:
    database, conn = once()
    await conn.execute("select a", ())
    await conn.execute(query, ())
    await conn.execute(query, ())
    await conn.execute("select a", ())
    assert len(database.ran) == 4


async def test_a_question_that_starts_with_a_named_part_is_still_a_question() -> None:
    """The open obligations are asked for as `with … select`: it forgot everything read before it."""
    database, conn = once()
    asked = "with links as (select a from t) select deleted_at from links"
    await conn.execute("select a", ())
    for _ in range(2):
        await conn.execute(asked, ())
    assert await (await conn.execute("select a", ())).fetchone() == (1, "a")
    assert len(database.ran) == 2


@pytest.mark.parametrize("change", ["insert into t values (1)", "UPDATE t set a = 1", "delete from t", "merge into t"])
async def test_a_named_part_that_changes_something_is_a_change(change: str) -> None:
    database, conn = once()
    await conn.execute("select a", ())
    await conn.execute(f"with done as ({change} returning a) select a from done", ())
    assert await (await conn.execute("select a", ())).fetchone() == (3, "a")
