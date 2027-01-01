"""The expert's page-review events (migration 0244) and `core/contracts/page_reviews.py` (ADR 0050)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import psycopg
import pytest
from psycopg import AsyncConnection

from app.core.contracts.case_tables import CASE_TABLES, PURGE_ORDER
from app.core.contracts.page_states import resolve_fact
from tests.support.contracts import add_fact
from tests.support.seed import Seed

TABLES = ("late_fact_acknowledgements", "fact_resolutions", "region_dispositions", "own_eyes_checks")


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection) -> dict[str, uuid.UUID]:
    w = {"expert": seed.person(), "viewer": seed.person()}
    org = seed.org(kind="team", members={w["expert"]: "owner"})
    w["case"] = seed.case(org, w["expert"], members={w["viewer"]: "viewer"})
    w["page"] = seed.page(w["case"], seed.document(w["case"]), 1)
    for n, word in enumerate(("w1", "w2"), 1):
        admin.execute(
            "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
            " select id, bundle_id, %s, %s, 'x'::bytea, array[0,0,1,0,1,1,0,1]::real[], 0.9, 'ocr'"
            " from app.pages where id = %s",
            (n, word, w["page"]),
        )
    return w


@asynccontextmanager
async def person(dsn: str, who: uuid.UUID) -> AsyncIterator[AsyncConnection]:
    async with await AsyncConnection.connect(dsn) as conn:
        await conn.execute("select set_config('app.person_id', %s, false)", (str(who),))
        await conn.commit()
        yield conn


def fact(admin: psycopg.Connection, w: dict[str, uuid.UUID], needs: str | None = None) -> uuid.UUID:
    fid = add_fact(admin, w["case"], w["page"], word_ids=["w1"])
    if needs:
        admin.execute("update app.facts set needs_resolution = %s where id = %s", ([needs], fid))
    return fid


def version(admin: psycopg.Connection, fid: uuid.UUID) -> int:
    row = admin.execute("select result_version from app.facts where id = %s", (fid,)).fetchone()
    assert row is not None
    return int(row[0])


def region(admin: psycopg.Connection, w: dict[str, uuid.UUID]) -> uuid.UUID:
    row = admin.execute(
        "insert into app.page_regions (page_id, word_ids, reason) values (%s, '{w2}', 'not_asked') returning id",
        (w["page"],),
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def events(admin: psycopg.Connection, w: dict[str, uuid.UUID], fid: uuid.UUID, rid: uuid.UUID) -> None:
    case, page, who = w["case"], w["page"], w["expert"]
    admin.execute(
        "insert into app.late_fact_acknowledgements (case_id, page_id, person_id, revision, fact_ids,"
        " fact_versions, result_hash) values (%s, %s, %s, 0, %s, %s, %s)",
        (case, page, who, [fid], [version(admin, fid)], "a" * 64),
    )
    admin.execute(
        "insert into app.fact_resolutions (case_id, page_id, person_id, revision, fact_id, result_version, item,"
        " choice) values (%s, %s, %s, 0, %s, %s, 'incomplete', 'complete_as_is')",
        (case, page, who, fid, version(admin, fid)),
    )
    admin.execute(
        "insert into app.region_dispositions (case_id, page_id, person_id, revision, region_id, disposition)"
        " values (%s, %s, %s, 0, %s, 'no_fact')",
        (case, page, who, rid),
    )
    admin.execute(
        "insert into app.own_eyes_checks (case_id, page_id, person_id, revision, image_sha256, outcome)"
        " values (%s, %s, %s, 0, %s, 'legible')",
        (case, page, who, "b" * 64),
    )


def test_events_cannot_be_changed_or_deleted(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> None:
    events(admin, world, fact(admin, world), region(admin, world))
    for table in TABLES:
        for sql in (f"update app.{table} set revision = 9", f"delete from app.{table}"):
            with pytest.raises(psycopg.Error, match="append-only"):
                admin.execute(f"{sql} where case_id = %s", (world["case"],))
    rows = admin.execute(
        "select count(*) from information_schema.role_table_grants where table_schema = 'app'"
        " and table_name = any(%s) and grantee in ('app_api', 'app_worker') and privilege_type in ('UPDATE', 'DELETE')",
        (list(TABLES),),
    ).fetchone()
    assert rows == (0,)


def test_deleting_a_case_removes_every_event(
    admin: psycopg.Connection, worker_dsn: str, seed: Seed, world: dict[str, uuid.UUID]
) -> None:
    case = world["case"]
    seed.case_status(case, "processing")
    events(admin, world, fact(admin, world), region(admin, world))
    assert set(TABLES) <= CASE_TABLES
    row = admin.execute("select app.case_purge_order()").fetchone()
    assert row is not None and list(row[0]) == list(PURGE_ORDER)
    for table in TABLES:
        assert PURGE_ORDER.index(table) < min(PURGE_ORDER.index(t) for t in ("facts", "page_regions", "pages"))
    with psycopg.connect(worker_dsn) as conn:
        conn.execute("select set_config('app.job_case_id', %s, false)", (str(case),))
        purged = conn.execute("select app.purge_case(%s)", (case,)).fetchone()
    assert purged is not None and {t: purged[0][t] for t in TABLES} == {t: 1 for t in TABLES}


@pytest.mark.anyio
async def test_late_is_cleared_only_with_an_acknowledgement_of_that_result(
    admin: psycopg.Connection, api_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    fid = fact(admin, world, "late")
    case = world["case"]
    ack = (
        "insert into app.late_fact_acknowledgements (case_id, page_id, person_id, revision, fact_ids,"
        " fact_versions, result_hash) values (%s, %s, %s, 0, %s, %s, %s)"
    )
    async with person(api_dsn, world["expert"]) as conn:
        with pytest.raises(psycopg.Error) as refused:
            await resolve_fact(conn, fid, "late")
        assert refused.value.sqlstate == "AV409"
        await conn.rollback()
        # An acknowledgement of an older version of the fact settles nothing.
        stale = (case, world["page"], world["expert"], [fid], [version(admin, fid) - 1], "a" * 64)
        await conn.execute(ack, stale)
        with pytest.raises(psycopg.Error):
            await resolve_fact(conn, fid, "late")
        await conn.rollback()
        await conn.execute(ack, (case, world["page"], world["expert"], [fid], [version(admin, fid)], "a" * 64))
        assert await resolve_fact(conn, fid, "late")


@pytest.mark.anyio
async def test_a_conflict_is_cleared_only_when_every_field_is_settled(
    admin: psycopg.Connection, api_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    fid = fact(admin, world, "conflict")
    admin.execute(
        'update app.facts set conflict_word_ids = \'{"value": [["w2"]], "unit": [["w2"]]}\' where id = %s', (fid,)
    )
    sql = (
        "insert into app.fact_resolutions (case_id, page_id, person_id, revision, fact_id, result_version, item,"
        " field, choice) values (%s, %s, %s, 0, %s, %s, 'conflict', %s, 'keep_first')"
    )
    async with person(api_dsn, world["expert"]) as conn:
        row = (world["case"], world["page"], world["expert"], fid, version(admin, fid))
        await conn.execute(sql, (*row, "value"))
        await conn.execute("savepoint one")
        with pytest.raises(psycopg.Error):
            await resolve_fact(conn, fid, "conflict")
        await conn.execute("rollback to savepoint one")
        await conn.execute(sql, (*row, "unit"))
        assert await resolve_fact(conn, fid, "conflict")


@pytest.mark.anyio
async def test_only_the_named_expert_settles_and_only_in_their_own_name(
    admin: psycopg.Connection, api_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    rid = region(admin, world)
    sql = (
        "insert into app.region_dispositions (case_id, page_id, person_id, revision, region_id, disposition)"
        " values (%s, %s, %s, 0, %s, 'no_fact')"
    )
    for who, as_whom in (("viewer", "viewer"), ("expert", "viewer")):
        async with person(api_dsn, world[who]) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                await conn.execute(sql, (world["case"], world["page"], world[as_whom], rid))


def test_a_system_change_moves_the_result_version_and_the_experts_does_not(
    admin: psycopg.Connection, api_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    fid = fact(admin, world)
    first = version(admin, fid)
    with psycopg.connect(api_dsn) as conn:
        conn.execute("select set_config('app.person_id', %s, false)", (str(world["expert"]),))
        conn.execute("update app.facts set fields = '{\"unit\": \"g\"}' where id = %s", (fid,))
    assert version(admin, fid) == first
    admin.execute("update app.facts set value = '8 ug/L' where id = %s", (fid,))
    assert version(admin, fid) == first + 1


@pytest.mark.anyio
async def test_page_reviews_lists_what_is_open_and_what_was_done(
    admin: psycopg.Connection, api_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    from app.core.contracts.page_reviews import page_result_hash, page_reviews

    case, page = world["case"], world["page"]
    async with person(api_dsn, world["viewer"]) as conn:
        assert await page_reviews(conn, case) == []
        await conn.rollback()
    late, incomplete = fact(admin, world, "late"), fact(admin, world, "incomplete")
    rid = region(admin, world)
    for disposition in ("illegible", "no_fact"):
        admin.execute(
            "insert into app.region_dispositions (case_id, page_id, person_id, revision, region_id, disposition)"
            " values (%s, %s, %s, 0, %s, %s)",
            (case, page, world["expert"], rid, disposition),
        )
    admin.execute(
        "insert into app.own_eyes_checks (case_id, page_id, person_id, revision, image_sha256, outcome,"
        " limitation_sealed) values (%s, %s, %s, 0, %s, 'partly_legible', %s)",
        (case, page, world["viewer"], "b" * 64, b"sealed"),
    )
    async with person(api_dsn, world["viewer"]) as conn:
        [review] = await page_reviews(conn, case)
        digest = await page_result_hash(conn, case, page)
    assert (review.page_id, review.page_no, review.result_hash) == (page, 1, digest)
    assert review.late_facts == [late] and review.incomplete == [incomplete]
    assert review.conflicts == [] and review.possible_duplicates == []
    assert review.acknowledgement_current is None
    assert [(d.region_id, d.disposition) for d in review.region_dispositions] == [(rid, "no_fact")]
    [check] = review.own_eyes
    assert (check.scope, check.outcome, check.by_named_expert) == ("page", "partly_legible", False)
    assert check.limitation_sealed == b"sealed"


@pytest.mark.anyio
async def test_an_acknowledgement_is_current_only_while_the_result_is_the_same(
    admin: psycopg.Connection, api_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    from app.core.contracts.page_reviews import page_result_hash, page_reviews

    case, page = world["case"], world["page"]
    fid = fact(admin, world, "late")

    async def read() -> Any:
        async with person(api_dsn, world["expert"]) as conn:
            [review] = await page_reviews(conn, case)
            return review, await page_result_hash(conn, case, page)

    _, digest = await read()
    admin.execute(
        "insert into app.late_fact_acknowledgements (case_id, page_id, person_id, revision, fact_ids,"
        " fact_versions, result_hash) values (%s, %s, %s, 0, %s, %s, %s)",
        (case, page, world["expert"], [fid], [version(admin, fid)], digest),
    )
    admin.execute("update app.facts set needs_resolution = '{}' where id = %s", (fid,))
    assert (await read())[0].acknowledgement_current is True
    fact(admin, world)  # the system adds a fact
    review, after = await read()
    assert after != digest and review.acknowledgement_current is False
