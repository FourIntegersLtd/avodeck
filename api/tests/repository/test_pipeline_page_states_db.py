"""Page states, processing revisions and lane results at the database (ADR 0049, 0050; state-machines.md "Page")."""

from __future__ import annotations

import asyncio
import itertools
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest

from app.core.contracts.case_tables import BUNDLE_SCOPED_TABLES, CASE_TABLES, PURGE_ORDER
from tests.support.contracts import add_fact
from tests.support.lock_waits import queued_behind_a_lock
from tests.support.seed import Seed

STATES = ("cut", "words_available", "extracted", "checked", "failed")
ALLOWED = {
    ("cut", "words_available"),
    ("cut", "failed"),
    ("words_available", "extracted"),
    ("words_available", "failed"),
    ("extracted", "checked"),
    ("extracted", "failed"),
    ("extracted", "words_available"),
    ("checked", "words_available"),
    ("failed", "cut"),
    ("failed", "words_available"),
}
PATH = {
    "cut": [],
    "words_available": ["words_available"],
    "extracted": ["words_available", "extracted"],
    "checked": ["words_available", "extracted", "checked"],
    "failed": ["failed"],
}
NEW_TABLES = ("processing_revisions", "page_stage_results", "page_regions", "fact_possible_duplicates")
ITEMS = ("incomplete", "conflict", "possible_duplicate", "late")


@pytest.fixture
def world(seed: Seed) -> dict[str, uuid.UUID]:
    w = {"expert": seed.person()}
    w["org"] = seed.org(kind="team", members={w["expert"]: "owner"})
    w["case"] = seed.case(w["org"], w["expert"])
    w["doc"] = seed.document(w["case"])
    w["page"] = seed.page(w["case"], w["doc"], 1)
    return w


def add_word(admin: psycopg.Connection, case: uuid.UUID, page: uuid.UUID, word_id: str = "w1", n: int = 1) -> None:
    admin.execute(
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, 'x'::bytea,"
        " array[0,0,1,0,1,1,0,1]::real[], 0.9, 'ocr')",
        (page, case, n, word_id),
    )


def move(conn: psycopg.Connection, page: uuid.UUID, to: str) -> None:
    conn.execute(
        "update app.pages set state = %s, state_reason = %s where id = %s",
        (to, "ocr_failed" if to == "failed" else None, page),
    )


def worker(dsn: str, case: uuid.UUID) -> psycopg.Connection:
    conn = psycopg.connect(dsn)
    conn.execute("select set_config('app.job_case_id', %s, false)", (str(case),))
    return conn


def person(dsn: str, who: uuid.UUID) -> psycopg.Connection:
    conn = psycopg.connect(dsn)
    conn.execute("select set_config('app.person_id', %s, false)", (str(who),))
    return conn


def refused(err: pytest.ExceptionInfo[psycopg.Error]) -> bool:
    return err.value.sqlstate == "AV409"


# --- states -----------------------------------------------------------------------------------------


def test_a_new_page_is_cut(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> None:
    row = admin.execute("select state, state_reason from app.pages where id = %s", (world["page"],)).fetchone()
    assert row == ("cut", None)


@pytest.mark.parametrize(("start", "target"), sorted(ALLOWED))
def test_each_allowed_move(admin: psycopg.Connection, world: dict[str, uuid.UUID], start: str, target: str) -> None:
    for step in PATH[start]:
        move(admin, world["page"], step)
    before = admin.execute("select state_changed_at from app.pages where id = %s", (world["page"],)).fetchone()
    move(admin, world["page"], target)
    row = admin.execute(
        "select state, state_changed_at > %s from app.pages where id = %s", (before and before[0], world["page"])
    ).fetchone()
    assert row == (target, True)


@pytest.mark.parametrize(("start", "target"), sorted(set(itertools.product(STATES, STATES)) - ALLOWED))
def test_each_refused_move(admin: psycopg.Connection, world: dict[str, uuid.UUID], start: str, target: str) -> None:
    for step in PATH[start]:
        move(admin, world["page"], step)
    with pytest.raises(psycopg.Error) as err:
        move(admin, world["page"], target)
    assert refused(err)


def test_a_failed_page_needs_a_reason_and_no_other_page_has_one(
    admin: psycopg.Connection, world: dict[str, uuid.UUID]
) -> None:
    page = world["page"]
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute("update app.pages set state = 'failed' where id = %s", (page,))
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(
            "update app.pages set state = 'words_available', state_reason = 'ocr_failed' where id = %s", (page,)
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute("update app.pages set state = 'failed', state_reason = 'other' where id = %s", (page,))
    admin.execute("update app.pages set state = 'failed', state_reason = 'extraction_failed' where id = %s", (page,))


def test_only_the_worker_moves_a_page(
    admin: psycopg.Connection, api_dsn: str, worker_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    with person(api_dsn, world["expert"]) as conn, pytest.raises(psycopg.Error) as err:
        move(conn, world["page"], "words_available")
    assert refused(err)
    with worker(worker_dsn, world["case"]) as conn:
        move(conn, world["page"], "words_available")


def test_existing_pages_get_a_state(admin: psycopg.Connection, seed: Seed, world: dict[str, uuid.UUID]) -> None:
    """The function the migration filled existing rows with."""
    case, doc = world["case"], world["doc"]
    analysis = (
        "insert into app.page_analysis (page_id, bundle_id, extracted_at, entries_failed_at, read_failure)"
        " select id, bundle_id, case when %s then now() end, case when %s then now() end, %s"
        " from app.pages where id = %s"
    )
    expected: dict[uuid.UUID, tuple[str, str | None]] = {}
    for n, (text, extracted, failed, read, want) in enumerate(
        [
            (None, False, False, None, ("cut", None)),
            ("ocr", False, False, None, ("words_available", None)),
            ("ocr", True, False, None, ("extracted", None)),
            ("ocr", True, True, None, ("failed", "extraction_failed")),
            (None, False, False, "ocr_failed", ("failed", "ocr_failed")),
            (None, False, False, "altered", ("failed", "ocr_failed")),
        ],
        start=2,
    ):
        page = seed.page(case, doc, n)
        admin.execute("update app.pages set text_source = %s where id = %s", (text, page))
        admin.execute(analysis, (extracted, failed, read, page))
        expected[page] = want
    lost = seed.page(case, doc, 20)
    admin.execute("update app.pages set unreadable = true where id = %s", (lost,))
    expected[lost] = ("failed", "ocr_failed")
    for page, want in expected.items():
        row = admin.execute("select state, reason from app.page_state_from_data(%s)", (page,)).fetchone()
        assert row == want


def test_processing_state_takes_only_its_own_words_and_not_from_the_api(
    admin: psycopg.Connection, api_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    case = world["case"]
    for state in (
        "uploading",
        "security_check",
        "pages_available",
        "reading",
        "extracting",
        "checking",
        "ready",
        "attention_needed",
    ):
        admin.execute("update app.cases set processing_state = %s where id = %s", (state, case))
    assert admin.execute("select status from app.cases where id = %s", (case,)).fetchone() == ("draft",)
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute("update app.cases set processing_state = 'draft' where id = %s", (case,))
    with person(api_dsn, world["expert"]) as conn, pytest.raises(psycopg.Error) as err:
        conn.execute("update app.cases set processing_state = null where id = %s", (case,))
    assert refused(err)


# --- revisions, results, regions --------------------------------------------------------------------


def test_revisions_are_numbered_in_turn_and_append_only(
    admin: psycopg.Connection, worker_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    insert = "insert into app.processing_revisions (case_id, number, hash) values (%s, %s, %s)"
    with worker(worker_dsn, world["case"]) as conn:
        conn.execute(insert, (world["case"], 1, "a" * 64))
        conn.commit()
        with pytest.raises(psycopg.Error) as err:
            conn.execute(insert, (world["case"], 3, "a" * 64))
        assert refused(err)
        conn.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("update app.processing_revisions set hash = %s", ("b" * 64,))
        conn.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("delete from app.processing_revisions")


def test_a_stage_result_is_kept_once_for_a_page_stage_and_version(worker_dsn: str, world: dict[str, uuid.UUID]) -> None:
    insert = (
        "insert into app.page_stage_results (page_id, stage, stage_version, answer_ids) values (%s, 'zz_lane', 1, %s)"
    )
    with worker(worker_dsn, world["case"]) as conn:
        conn.execute(insert, (world["page"], [uuid.uuid4()]))
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute(insert, (world["page"], [uuid.uuid4()]))


def test_a_region_names_words_of_its_page_and_one_of_six_reasons(
    admin: psycopg.Connection, worker_dsn: str, api_dsn: str, seed: Seed, world: dict[str, uuid.UUID]
) -> None:
    add_word(admin, world["case"], world["page"])
    insert = "insert into app.page_regions (page_id, word_ids, reason) values (%s, %s, %s)"
    with worker(worker_dsn, world["case"]) as conn:
        for reason in ("no_fact", "unreadable", "struck", "not_asked", "conflict", "unresolved_after_escalation"):
            conn.execute(insert, (world["page"], ["w1"], reason))
        conn.commit()
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(insert, (world["page"], ["w1"], "other"))
        conn.rollback()
        with pytest.raises(psycopg.Error) as err:
            conn.execute(insert, (world["page"], ["w9"], "no_fact"))
        assert refused(err)
        conn.rollback()
        conn.execute("update app.page_regions set superseded_at = now() where page_id = %s", (world["page"],))
        conn.commit()
        with pytest.raises(psycopg.Error) as err:
            conn.execute("update app.page_regions set superseded_at = null where page_id = %s", (world["page"],))
        assert refused(err)
        conn.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("update app.page_regions set word_ids = '{w1}'")
    outsider = seed.person()
    with person(api_dsn, outsider) as conn:
        assert conn.execute("select count(*) from app.page_regions").fetchone() == (0,)
    with person(api_dsn, world["expert"]) as conn:
        found = conn.execute("select count(*) from app.page_regions where page_id = %s", (world["page"],)).fetchone()
        assert found == (6,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(insert, (world["page"], ["w1"], "no_fact"))


def test_no_new_column_holds_page_text(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> None:
    """Every new text or jsonb column is closed by a rule: codes, ids, field names and word ids only."""
    case, page = world["case"], world["page"]
    add_word(admin, case, page)
    fact = add_fact(admin, case, page)
    words = "Jane Testperson takes 5 mg"
    statements = [
        ("update app.facts set occurrence_id = %s where id = %s", (words, fact)),
        ("update app.facts set occurrence_id = %s where id = %s", ("Testperson", fact)),
        ("update app.facts set entry_anchor = %s where id = %s", (words, fact)),
        ("update app.facts set field_word_ids = %s::jsonb where id = %s", (f'{{"drug": ["{words}"]}}', fact)),
        ("update app.facts set field_word_ids = %s::jsonb where id = %s", (f'{{"{words}": ["w1"]}}', fact)),
        ("update app.facts set field_word_ids = %s::jsonb where id = %s", (f'{{"drug": "{words}"}}', fact)),
        ("update app.facts set alternate_word_ids = %s::jsonb where id = %s", (f'{{"drug": [["{words}"]]}}', fact)),
        ("update app.facts set conflict_word_ids = %s::jsonb where id = %s", ('{"drug": [{"v": 1}]}', fact)),
        ("update app.facts set needs_resolution = array[%s] where id = %s", (words, fact)),
        ("update app.cases set processing_state = %s where id = %s", (words, case)),
        ("update app.pages set state_reason = %s where id = %s", (words, page)),
        (
            "insert into app.processing_revisions (case_id, number, hash) values (%s, 1, %s)",
            (case, words),
        ),
        (
            "insert into app.page_stage_results (page_id, stage, stage_version) values (%s, %s, 1)",
            (page, words),
        ),
        ("insert into app.page_regions (page_id, word_ids, reason) values (%s, array[%s], 'no_fact')", (page, words)),
        ("insert into app.page_regions (page_id, word_ids, reason) values (%s, '{w1}', %s)", (page, words)),
    ]
    for sql, params in statements:
        with pytest.raises(psycopg.Error) as err:
            admin.execute(sql, params)
        assert err.value.sqlstate in ("23514", "AV409"), sql
    admin.execute(
        "update app.facts set occurrence_id = 'o3', entry_anchor = 'w1', field_word_ids = '{\"drug\": [\"p1w2\"]}',"
        " alternate_word_ids = '{\"drug\": [[\"w1\"]]}', conflict_word_ids = '{}', answer_ids = %s where id = %s",
        ([uuid.uuid4()], fact),
    )
    columns = admin.execute(
        "select table_name, column_name from information_schema.columns where table_schema = 'app'"
        " and table_name = any(%s) and data_type in ('text', 'jsonb', 'bytea', 'character varying')"
        " order by 1, 2",
        (list(NEW_TABLES),),
    ).fetchall()
    assert columns == [("page_regions", "reason"), ("page_stage_results", "stage"), ("processing_revisions", "hash")]


# --- facts that need the expert ---------------------------------------------------------------------


@pytest.mark.parametrize("item", ITEMS)
def test_a_fact_needing_resolution_cannot_be_verified(
    admin: psycopg.Connection, api_dsn: str, world: dict[str, uuid.UUID], item: str
) -> None:
    add_word(admin, world["case"], world["page"])
    fact = add_fact(admin, world["case"], world["page"], word_ids=["w1"])
    admin.execute("update app.facts set needs_resolution = array[%s] where id = %s", (item, fact))
    for status in ("verified", "edited"):
        with person(api_dsn, world["expert"]) as conn, pytest.raises(psycopg.Error) as err:
            conn.execute("update app.facts set status = %s where id = %s", (status, fact))
        assert refused(err)
    with person(api_dsn, world["expert"]) as conn:  # saying it is not right is still open
        conn.execute("update app.facts set status = 'rejected' where id = %s", (fact,))


def test_a_checked_fact_that_needs_resolution_cannot_be_checked_again(
    admin: psycopg.Connection, api_dsn: str, worker_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    add_word(admin, world["case"], world["page"])
    fact = add_fact(admin, world["case"], world["page"], word_ids=["w1"], status="verified")
    with worker(worker_dsn, world["case"]) as conn:  # the system may add an item to a checked fact
        conn.execute("update app.facts set needs_resolution = '{conflict}' where id = %s", (fact,))
    with person(api_dsn, world["expert"]) as conn, pytest.raises(psycopg.Error) as err:
        conn.execute("update app.facts set status = 'verified' where id = %s", (fact,))
    assert refused(err)


@pytest.mark.parametrize("role", ["api", "worker"])
def test_an_item_is_cleared_only_with_the_event_that_settles_it(
    admin: psycopg.Connection, api_dsn: str, worker_dsn: str, world: dict[str, uuid.UUID], role: str
) -> None:
    add_word(admin, world["case"], world["page"])
    fact = add_fact(admin, world["case"], world["page"], word_ids=["w1"])
    admin.execute("update app.facts set needs_resolution = '{conflict,late}' where id = %s", (fact,))
    conn = person(api_dsn, world["expert"]) if role == "api" else worker(worker_dsn, world["case"])
    with conn, pytest.raises(psycopg.Error) as err:
        conn.execute("update app.facts set needs_resolution = '{late}' where id = %s", (fact,))
    assert refused(err)


def test_only_the_worker_writes_the_new_provenance_columns(
    admin: psycopg.Connection, api_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    add_word(admin, world["case"], world["page"])
    fact = add_fact(admin, world["case"], world["page"], word_ids=["w1"])
    with person(api_dsn, world["expert"]) as conn, pytest.raises(psycopg.Error) as err:
        conn.execute("update app.facts set entry_anchor = 'w1' where id = %s", (fact,))
    assert refused(err)


def _read(admin: psycopg.Connection, case: uuid.UUID, page: uuid.UUID, who: uuid.UUID) -> None:
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds) values (%s, %s, %s, 5)",
        (case, page, who),
    )


INSERT_FACT = (
    "insert into app.facts (case_id, page_id, kind, value, word_ids)"
    " values (%s, %s, 'zz_result', 'x', '{w1}') returning id"
)


def _needs(admin: psycopg.Connection, fact: uuid.UUID) -> list[str]:
    row = admin.execute("select needs_resolution from app.facts where id = %s", (fact,)).fetchone()
    assert row is not None
    return list(row[0])


def test_a_fact_added_after_the_page_was_read_is_late(
    admin: psycopg.Connection, worker_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    case, page = world["case"], world["page"]
    add_word(admin, case, page)
    admin.execute("update app.cases set processing_state = 'extracting' where id = %s", (case,))
    with worker(worker_dsn, case) as conn:
        before = conn.execute(INSERT_FACT, (case, page)).fetchone()
    assert before is not None and _needs(admin, before[0]) == []
    _read(admin, case, page, world["expert"])
    with worker(worker_dsn, case) as conn:
        after = conn.execute(INSERT_FACT, (case, page)).fetchone()
        conn.execute("update app.facts set value = 'y' where id = %s", (before[0],))
    assert after is not None and _needs(admin, after[0]) == ["late"]
    assert _needs(admin, before[0]) == ["late"], "a change is late too"


def test_another_persons_read_does_not_make_a_fact_late(
    admin: psycopg.Connection, worker_dsn: str, seed: Seed, world: dict[str, uuid.UUID]
) -> None:
    case, page = world["case"], world["page"]
    add_word(admin, case, page)
    admin.execute("update app.cases set processing_state = 'extracting' where id = %s", (case,))
    helper = seed.person()
    admin.execute(
        "insert into app.case_members (case_id, person_id, case_role, added_by) values (%s, %s, 'assistant', %s)",
        (case, helper, world["expert"]),
    )
    _read(admin, case, page, helper)
    with worker(worker_dsn, case) as conn:
        fact = conn.execute(INSERT_FACT, (case, page)).fetchone()
    assert fact is not None and _needs(admin, fact[0]) == []


def test_a_case_without_a_processing_state_gets_no_late_facts(
    admin: psycopg.Connection, worker_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    """Only the progressive pipeline sets `processing_state`; without it the existing pipeline's facts are as before."""
    case, page = world["case"], world["page"]
    add_word(admin, case, page)
    _read(admin, case, page, world["expert"])
    with worker(worker_dsn, case) as conn:
        fact = conn.execute(INSERT_FACT, (case, page)).fetchone()
    assert fact is not None and _needs(admin, fact[0]) == []


# --- deletion ---------------------------------------------------------------------------------------


def test_the_new_tables_are_registered() -> None:
    assert set(NEW_TABLES) <= CASE_TABLES
    assert {"page_stage_results", "page_regions"} <= BUNDLE_SCOPED_TABLES
    order = {t: i for i, t in enumerate(PURGE_ORDER)}
    assert order["fact_possible_duplicates"] < order["facts"]
    assert order["page_stage_results"] < order["pages"] and order["page_regions"] < order["pages"]


def test_deleting_a_case_removes_every_new_row(
    admin: psycopg.Connection, worker_dsn: str, seed: Seed, world: dict[str, uuid.UUID]
) -> None:
    case, page = world["case"], world["page"]
    seed.case_status(case, "processing")
    add_word(admin, case, page)
    first, second = (add_fact(admin, case, page, word_ids=["w1"]) for _ in range(2))
    admin.execute(
        "insert into app.fact_possible_duplicates (case_id, fact_id, other_fact_id) values (%s, %s, %s)",
        (case, first, second),
    )
    admin.execute("insert into app.processing_revisions (case_id, number, hash) values (%s, 1, %s)", (case, "a" * 64))
    admin.execute("insert into app.page_stage_results (page_id, stage, stage_version) values (%s, 'zz', 1)", (page,))
    admin.execute("insert into app.page_regions (page_id, word_ids, reason) values (%s, '{w1}', 'no_fact')", (page,))
    with worker(worker_dsn, case) as conn:
        row = conn.execute("select app.purge_case(%s)", (case,)).fetchone()
    assert row is not None
    assert {t: row[0][t] for t in NEW_TABLES} == {t: 1 for t in NEW_TABLES}
    assert tuple(admin.execute("select app.case_purge_order()").fetchone() or ((),))[0] == list(PURGE_ORDER)


def test_the_runtime_roles_hold_only_the_grants_they_need(admin: psycopg.Connection) -> None:
    rows: Iterator[tuple[str, str, str]] = iter(
        admin.execute(
            "select grantee, table_name, privilege_type from information_schema.role_table_grants"
            " where table_schema = 'app' and table_name = any(%s) and grantee in ('app_api', 'app_worker')",
            (list(NEW_TABLES),),
        ).fetchall()
    )
    assert set(rows) == {
        ("app_api", "processing_revisions", "SELECT"),
        ("app_api", "processing_revisions", "INSERT"),
        ("app_worker", "processing_revisions", "SELECT"),
        ("app_worker", "processing_revisions", "INSERT"),
        ("app_api", "page_stage_results", "SELECT"),
        ("app_worker", "page_stage_results", "SELECT"),
        ("app_worker", "page_stage_results", "INSERT"),
        ("app_api", "page_regions", "SELECT"),
        ("app_worker", "page_regions", "SELECT"),
        ("app_worker", "page_regions", "INSERT"),
        ("app_api", "fact_possible_duplicates", "SELECT"),
        ("app_worker", "fact_possible_duplicates", "SELECT"),
        ("app_worker", "fact_possible_duplicates", "INSERT"),
    }


# --- late: a fact and a read at the same moment -------------------------------------------------------


@pytest.mark.anyio
async def test_a_fact_written_while_the_page_is_being_read_is_late(
    admin: psycopg.Connection, admin_dsn: str, worker_dsn: str, world: dict[str, uuid.UUID]
) -> None:
    case, page = world["case"], world["page"]
    add_word(admin, case, page)
    admin.execute("update app.cases set processing_state = 'extracting' where id = %s", (case,))
    async with (
        await psycopg.AsyncConnection.connect(admin_dsn) as reader,
        await psycopg.AsyncConnection.connect(worker_dsn) as job,
    ):
        await job.execute("select set_config('app.job_case_id', %s, false)", (str(case),))
        await job.commit()
        await reader.execute(
            "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds) values (%s, %s, %s, 5)",
            (case, page, world["expert"]),
        )
        writing = asyncio.create_task(job.execute(INSERT_FACT, (case, page)))
        waited = await queued_behind_a_lock(writing, admin_dsn)
        await reader.commit()
        row = await (await asyncio.wait_for(writing, 5)).fetchone()
        await job.commit()
    assert waited, "the write did not wait for the read being recorded"
    assert row is not None and _needs(admin, row[0]) == ["late"]


# --- migrations on a live database --------------------------------------------------------------------

MIGRATIONS = Path(__file__).parents[3] / "supabase" / "migrations"


def migration(number: str) -> str:
    (found,) = MIGRATIONS.glob(f"{number}_pipeline_*.sql")
    return found.read_text()


@pytest.mark.parametrize("number", ["0169", "0170"])
def test_the_migration_gives_up_soon_rather_than_queue_writes(number: str) -> None:
    sql = migration(number)
    assert sql.index("set lock_timeout = '3s';") < sql.index("alter table") < sql.index("reset lock_timeout;")


def test_the_checks_on_existing_tables_are_added_without_scanning_them(admin: psycopg.Connection) -> None:
    rows = admin.execute(
        "select conname, convalidated from pg_constraint where contype = 'c' and (conrelid, conname) in ("
        " select a.attrelid, x.conname from pg_attribute a join pg_constraint x"
        " on x.conrelid = a.attrelid and a.attnum = any(x.conkey)"
        " where a.attrelid in ('app.pages'::regclass, 'app.cases'::regclass, 'app.facts'::regclass)"
        " and a.attname = any(%s))",
        (
            [
                "state",
                "state_reason",
                "processing_state",
                "occurrence_id",
                "entry_anchor",
                "field_word_ids",
                "alternate_word_ids",
                "conflict_word_ids",
                "needs_resolution",
            ],
        ),
    ).fetchall()
    assert len(rows) == 10 and not any(validated for _, validated in rows), rows


def test_the_new_select_policies_are_left_in_the_once_per_query_form() -> None:
    sql = migration("0170")
    assert sql.index("create policy fact_possible_duplicates_job") < sql.index("select app.use_accessible_id_sets();")


def test_the_backfill_gives_existing_pages_their_state(
    admin: psycopg.Connection, seed: Seed, world: dict[str, uuid.UUID]
) -> None:
    read = seed.page(world["case"], world["doc"], 2)
    admin.execute("update app.pages set text_source = 'ocr' where id = %s", (world["page"],))
    admin.execute("update app.pages set text_source = 'ocr' where id = %s", (read,))
    admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, extracted_at)"
        " select id, bundle_id, now() from app.pages where id = %s",
        (read,),
    )
    admin.execute(migration("0173"))
    rows = admin.execute(
        "select state from app.pages where id = any(%s) order by bundle_page_no", ([world["page"], read],)
    ).fetchall()
    assert rows == [("words_available",), ("extracted",)]
    with pytest.raises(psycopg.Error) as err:  # the guard is back on
        move(admin, world["page"], "checked")
    assert refused(err)
