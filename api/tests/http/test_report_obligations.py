"""Slice F: the final check built on the review obligations (ninth review 4.3, and 7.4 rows (s) and (t)).

- One open obligation blocks the check and signing, naming page numbers and a count and nothing else about the page;
  a read of the current version of the page by the named expert unblocks it.
- A case that is not reconciled (`test_report_obligations_only.py`) blocks: an empty table is not "nothing to read".
- A stored result goes stale when an obligation, a read or a reconciliation arrives after it.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import psycopg
import pytest

from app.core.storage import CaseFileStorage
from tests.fixtures.report.focus import confirm_focus, draw_sample
from tests.fixtures.report.world import CLEAN, Reads, World, make_ready, store_signature
from tests.http.test_report_focus_second_pass import (  # noqa: F401
    SIGN,
    aconn,
    app,
    code,
    combo,
    flag,
    reads,
    services,
    steps,
    storage,
    unsigned,
    worker_db,
    world,
)
from tests.support.db import ClientFor
from tests.support.review_rows import set_copy, set_quarantine, stamp_basis
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

KEY = "obligations_read"
MARKER = "zz_label_marker"
Steps = dict[str, Callable[[], Any]]


@pytest.fixture
async def ready(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,  # noqa: F811
    world: World,  # noqa: F811
    reads: Reads,  # noqa: F811
    storage: CaseFileStorage,  # noqa: F811
) -> World:
    """A report ready to sign: every page read."""
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)
    await store_signature(storage, admin, world)
    return world


def ledger(admin: psycopg.Connection, w: World, *, reconciled: bool = True, done: int = 3) -> None:
    admin.execute(
        "insert into app.case_review_ledgers (case_id, initialised_at, reconciled_at, pages_total, pages_versioned,"
        " pages_reconciled) values (%s, now(), case when %s then now() end, 3, 3, %s)"
        " on conflict (case_id) do update set reconciled_at = excluded.reconciled_at,"
        " pages_reconciled = excluded.pages_reconciled",
        (w.case, reconciled, done),
    )
    stamp_basis(admin, w.case)


def version(admin: psycopg.Connection, w: World, page: uuid.UUID) -> uuid.UUID:
    """The page's current picture, made if there is none."""
    row = admin.execute(
        "select id from app.page_source_versions where page_id = %s and superseded_at is null", (page,)
    ).fetchone()
    if row is None:
        row = admin.execute(
            "insert into app.page_source_versions (case_id, page_id, source_event) values (%s, %s, 'zz:1')"
            " returning id",
            (w.case, page),
        ).fetchone()
    assert row is not None
    found_id: uuid.UUID = row[0]
    return found_id


def owe(
    admin: psycopg.Connection, w: World, page: uuid.UUID, *, origin: str = "core", issue: uuid.UUID | None = None
) -> None:
    admin.execute(
        "insert into app.page_review_obligations (case_id, page_id, source_version_id, origin, label_key, issue_id)"
        " values (%s, %s, %s, %s, %s, %s)",
        (w.case, page, version(admin, w, page), origin, MARKER, issue),
    )


def read_version(admin: psycopg.Connection, w: World, page: uuid.UUID, person: uuid.UUID) -> None:
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, source_version_id)"
        " values (%s, %s, %s, 20, %s)",
        (w.case, page, person, version(admin, w, page)),
    )


def run_finished_since(admin: psycopg.Connection, seed: Seed, w: World) -> None:
    job = seed.job(w.case, kind="process_pages")
    admin.execute("update app.jobs set status = 'running' where id = %s", (job,))
    admin.execute("update app.jobs set status = 'done', finished_at = now() where id = %s", (job,))


def found(run: dict[str, Any], key: str = KEY) -> dict[str, Any] | None:
    return next((r for r in run["results"] if r["key"] == key), None)


def failures(run: dict[str, Any]) -> set[str]:
    return {r["key"] for r in run["results"] if r["outcome"] == "failed"}


async def sign(client_for: ClientFor, w: World) -> Any:
    return await (await client_for(w.expert)).post(w.url("report/sign"), json=SIGN)


async def latest(client_for: ClientFor, w: World) -> dict[str, Any]:
    resp = await (await client_for(w.expert)).get(w.url("report/final-check/latest"))
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def checked(steps: Steps) -> dict[str, Any]:  # noqa: F811
    await steps["build"]()
    run: dict[str, Any] = await steps["check"]()
    return run


# (s) reconciled -------------------------------------------------------------------------------------------------


async def test_one_open_obligation_blocks_with_its_page_and_count(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    ledger(admin, ready)
    owe(admin, ready, ready.pages[2])
    run = await checked(steps)
    assert failures(run) == {KEY}
    result = found(run)
    assert result is not None and result["count"] == 1
    assert result["fixes"] == [{"screen": "S09", "item": "3"}]
    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) == "final_check_failed", refused.text
    assert unsigned(admin, ready)


async def test_a_read_of_the_current_version_unblocks(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    ledger(admin, ready)
    owe(admin, ready, ready.pages[2])
    read_version(admin, ready, ready.pages[2], ready.expert)
    run = await checked(steps)
    assert found(run) is not None and found(run)["outcome"] == "passed", failures(run)  # type: ignore[index]
    assert (await sign(client_for, ready)).status_code == 200


async def test_with_none_open_the_check_passes_and_signing_is_allowed(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    ledger(admin, ready)
    run = await checked(steps)
    result = found(run)
    assert result is not None and result["outcome"] == "passed" and result["count"] == 0
    assert (await sign(client_for, ready)).status_code == 200


async def test_two_obligations_on_one_page_count_once(
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    ledger(admin, ready)
    owe(admin, ready, ready.pages[0], origin="core")
    owe(admin, ready, ready.pages[0], origin="processing_exception")
    owe(admin, ready, ready.pages[2])
    result = found(await checked(steps))
    assert result is not None and result["count"] == 2
    assert result["fixes"] == [{"screen": "S09", "item": "1"}, {"screen": "S09", "item": "3"}]


async def test_a_quarantined_page_no_longer_blocks_signing_but_another_owed_page_still_does(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    ledger(admin, ready)
    owe(admin, ready, ready.pages[0])
    owe(admin, ready, ready.pages[2])
    set_quarantine(admin, ready.pages[2])  # "not this person's record": the reader no longer serves it
    run = await checked(steps)
    result = found(run)
    assert result is not None and result["fixes"] == [{"screen": "S09", "item": "1"}], failures(run)
    assert (await sign(client_for, ready)).status_code == 409
    read_version(admin, ready, ready.pages[0], ready.expert)
    run = await checked(steps)
    assert run["passed"] is True, failures(run)
    assert (await sign(client_for, ready)).status_code == 200


async def test_undoing_a_quarantine_after_the_check_passed_refuses_signing(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    ledger(admin, ready)
    owe(admin, ready, ready.pages[2])
    set_quarantine(admin, ready.pages[2])
    assert (await checked(steps))["passed"] is True
    set_quarantine(admin, ready.pages[2], False)
    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) in {"final_check_needed", "final_check_failed"}, refused.text
    assert unsigned(admin, ready)


async def test_a_confirmed_copy_of_a_page_removed_unread_blocks_signing_until_read(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
    seed: Seed,
) -> None:
    ledger(admin, ready)
    owe(admin, ready, ready.pages[2])
    (document,) = admin.execute("select document_id from app.pages where id = %s", (ready.pages[2],)).fetchone() or ()
    copy = seed.page(ready.case, document, 4)  # pages 1 and 2 are read and cited, so the copy is one more
    version(admin, ready, copy)
    set_copy(admin, copy, ready.pages[2])
    set_quarantine(admin, ready.pages[2])  # the report cites page 1, so the original is another
    result = found(await checked(steps))
    assert result is not None and result["fixes"] == [{"screen": "S09", "item": "4"}]
    assert (await sign(client_for, ready)).status_code == 409
    read_version(admin, ready, copy, ready.expert)
    run = await checked(steps)
    assert run["passed"] is True, failures(run)
    assert (await sign(client_for, ready)).status_code == 200


# (t) not reconciled ---------------------------------------------------------------------------------------------


def _no_row(admin: psycopg.Connection, seed: Seed, w: World) -> None:
    admin.execute("delete from app.case_review_ledgers where case_id = %s", (w.case,))


def _never_reconciled(admin: psycopg.Connection, seed: Seed, w: World) -> None:
    ledger(admin, w, reconciled=False)


def _pages_left(admin: psycopg.Connection, seed: Seed, w: World) -> None:
    ledger(admin, w, done=2)


def _run_since(admin: psycopg.Connection, seed: Seed, w: World) -> None:
    ledger(admin, w)
    run_finished_since(admin, seed, w)


NOT_RECONCILED = [
    pytest.param(_no_row, id="no ledger row"),
    pytest.param(_never_reconciled, id="never reconciled"),
    pytest.param(_pages_left, id="pages left over"),
    pytest.param(_run_since, id="a run finished since"),
]


# asked again at signing, and stale ------------------------------------------------------------------------------


async def test_an_obligation_made_after_the_check_is_refused_by_the_server_at_signing(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    ledger(admin, ready)
    assert (await checked(steps))["passed"] is True
    owe(admin, ready, ready.pages[2])
    assert (await latest(client_for, ready))["current"] is False
    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) == "final_check_needed", refused.text
    assert unsigned(admin, ready)


async def test_an_obligation_made_while_the_report_is_being_signed_is_refused(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    storage: CaseFileStorage,  # noqa: F811
    steps: Steps,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Another connection commits it after signing's first look and before the seal: the last look finds it."""
    ledger(admin, ready)
    assert (await checked(steps))["passed"] is True
    real_put = storage.put
    owed: list[str] = []

    async def owe_then_put(path: str, data: bytes) -> None:
        if not owed:
            owe(admin, ready, ready.pages[2])
            owed.append(path)
        await real_put(path, data)

    monkeypatch.setattr(storage, "put", owe_then_put)
    refused = await sign(client_for, ready)
    assert owed, "signing was refused before it reached its files"
    assert refused.status_code == 409 and code(refused) == "final_check_needed", refused.text
    assert unsigned(admin, ready)


async def test_a_read_made_after_the_check_makes_it_stale(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    ledger(admin, ready)
    owe(admin, ready, ready.pages[2])
    await checked(steps)
    assert (await latest(client_for, ready))["current"] is True
    read_version(admin, ready, ready.pages[2], ready.expert)
    assert (await latest(client_for, ready))["current"] is False


async def test_a_reconciliation_after_the_check_makes_it_stale(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
    flag: uuid.UUID,  # noqa: F811
) -> None:
    # focused review on: with it off no ledger is asked for, so a reconciliation changes nothing
    version_id = confirm_focus(admin, ready.case, ready.expert)
    draw_sample(admin, ready.case, version_id, ready.expert, [])
    _no_row(admin, seed, ready)
    assert (await checked(steps))["current"] is True
    ledger(admin, ready)
    assert (await latest(client_for, ready))["current"] is False


# what an unread page gives away ---------------------------------------------------------------------------------


async def test_the_result_says_no_origin_issue_or_grade_of_an_unread_page(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    issue = uuid.uuid4()
    ledger(admin, ready)
    owe(admin, ready, ready.pages[2], origin="processing_exception", issue=issue)
    run = await checked(steps)
    result = found(run)
    assert result is not None and set(result) <= {"key", "source", "outcome", "count", "fix", "fixes"} | {
        name for name, value in result.items() if value is None
    }
    assert all(set(place) == {"screen", "item"} for place in result["fixes"])
    rows = "select results::text from app.final_check_runs where case_id = %s"
    stored = admin.execute(rows, (ready.case,)).fetchall()
    for text in (json.dumps(run), *(row[0] for row in stored)):
        assert not any(word in text for word in (MARKER, "processing_exception", "ai_positive", str(issue)))
