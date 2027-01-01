"""Slice F: the review obligations are the one way of deciding what must be read (package P6a; ninth review 4.3).

No flag is set here, and none changes anything. An open obligation blocks signing; a case that is not reconciled, one
with no ledger row included, blocks signing and is never passed: said to be still checking only while a job is queued
or running that will finish it, and otherwise said to have stopped, with the place to go. A case with every
obligation satisfied signs. Both fixture pack combinations run through `combo`.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

import psycopg
import pytest

from tests.fixtures.report.focus import add_core, confirm_focus, draw_sample, set_choice
from tests.fixtures.report.world import Reads, World
from tests.http.test_report_focus_second_pass import (  # noqa: F401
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
from tests.http.test_report_obligations import (  # noqa: F401
    KEY,
    NOT_RECONCILED,
    Steps,
    checked,
    failures,
    found,
    latest,
    ledger,
    owe,
    read_version,
    ready,
    sign,
)
from tests.support.db import ClientFor
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True, params=[None, "false", "true"], ids=["unset", "set to false", "set to true"])
def no_flag(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.param is None:
        monkeypatch.delenv("FOCUS_OBLIGATIONS", raising=False)
    else:
        monkeypatch.setenv("FOCUS_OBLIGATIONS", request.param)


async def test_an_open_obligation_blocks_signing(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    steps: Steps,  # noqa: F811
) -> None:
    ledger(admin, ready)
    owe(admin, ready, ready.pages[2])
    run = await checked(steps)
    assert failures(run) == {KEY}
    assert found(run)["fixes"] == [{"screen": "S09", "item": "3"}]  # type: ignore[index]
    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) == "final_check_failed", refused.text
    assert unsigned(admin, ready)


@pytest.fixture
def focused(admin: psycopg.Connection, ready: World, flag: uuid.UUID) -> None:  # noqa: F811
    """Focused review on, issues confirmed and the spot check answered: the one path that asks for a ledger."""
    version_id = confirm_focus(admin, ready.case, ready.expert)
    draw_sample(admin, ready.case, version_id, ready.expert, [])


PROCESSING = [{"screen": "S07", "item": "processing"}]
FINISHES_IT = ["process_bundle", "process_pages", "reprocess_case", "retry_unread_pages", "extract_entries",
               "score_focus", "compare_copies", "reconcile_review"]


def job(admin: psycopg.Connection, seed: Seed, w: World, kind: str, status: str, error: str | None = None) -> None:
    made = seed.job(w.case, kind=kind)
    if status in ("running", "done", "failed", "paused"):
        admin.execute("update app.jobs set status = 'running' where id = %s", (made,))
    if status != "running":
        admin.execute(
            "update app.jobs set status = %s, error_code = %s,"
            " finished_at = case when %s in ('done', 'failed') then now() end where id = %s",
            (status, error, status, made),
        )


async def blocked_as(
    client_for: ClientFor, admin: psycopg.Connection, w: World, steps: Steps, code_: str  # noqa: F811
) -> dict[str, object]:
    run = await checked(steps)
    result = found(run)
    assert result is not None and (result["outcome"], result["code"]) == ("failed", code_)
    assert run["passed"] is False
    refused = await sign(client_for, w)
    assert refused.status_code == 409 and code(refused) == "final_check_failed", refused.text
    assert unsigned(admin, w)
    return result


@pytest.mark.usefixtures("focused")
@pytest.mark.parametrize("state", NOT_RECONCILED)
async def test_a_case_that_is_not_reconciled_with_nothing_running_says_it_has_stopped(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    steps: Steps,  # noqa: F811
    state: Callable[[psycopg.Connection, Seed, World], None],
) -> None:
    state(admin, seed, ready)  # with no obligation at all: an empty table is not "nothing to read"
    result = await blocked_as(client_for, admin, ready, steps, "checking_stopped")
    assert result["fixes"] == PROCESSING


@pytest.mark.usefixtures("focused")
async def test_focused_review_going_off_half_way_through_a_check_does_not_skip_the_ledger(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    steps: Steps,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The check began as a focused one, so it never asks for every page: it may not drop the ledger as well."""

    async def off(*_: object) -> str:
        return "off"

    monkeypatch.setattr("app.core.contracts.focus.core_basis", off)
    ledger(admin, ready, reconciled=False)
    await blocked_as(client_for, admin, ready, steps, "checking_stopped")


@pytest.mark.usefixtures("focused")
@pytest.mark.parametrize("status", ["queued", "running"])
@pytest.mark.parametrize("kind", FINISHES_IT)
async def test_while_a_job_that_will_finish_it_is_queued_or_running_it_is_still_checking(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    steps: Steps,  # noqa: F811
    kind: str,
    status: str,
) -> None:
    ledger(admin, ready, reconciled=False)
    job(admin, seed, ready, kind, status)
    # a sort has its own words, said before the ledger is looked at
    await blocked_as(client_for, admin, ready, steps, "sorting" if kind == "score_focus" else "still_checking")


@pytest.mark.usefixtures("focused")
@pytest.mark.parametrize(
    "kind,status,error",
    [
        ("compare_copies", "failed", "job_error"),
        ("process_bundle", "failed", "job_error"),
        ("process_bundle", "paused", "processing_paused"),
        ("process_bundle", "queued", "case_on_hold"),
        ("process_bundle", "done", None),
        ("repair_fact_dates", "queued", None),
    ],
)
async def test_a_job_that_will_not_finish_it_does_not_count(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    steps: Steps,  # noqa: F811
    kind: str,
    status: str,
    error: str | None,
) -> None:
    ledger(admin, ready, reconciled=False)
    job(admin, seed, ready, kind, status, error)
    result = await blocked_as(client_for, admin, ready, steps, "checking_stopped")
    assert result["fixes"] == PROCESSING


@pytest.mark.usefixtures("flag")
async def test_with_no_period_set_it_points_to_the_issues_even_with_a_job_running(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    steps: Steps,  # noqa: F811
) -> None:
    """Focused review is on and nothing is confirmed yet, so there is no period and no job can finish the list."""
    set_choice(admin, ready.case, ready.expert, True)
    job(admin, seed, ready, "compare_copies", "queued")
    result = await blocked_as(client_for, admin, ready, steps, "checking_stopped")
    assert result["fixes"] == [{"screen": "issues", "item": "confirm"}]


async def test_a_case_with_every_obligation_satisfied_signs(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    steps: Steps,  # noqa: F811
) -> None:
    ledger(admin, ready)
    owe(admin, ready, ready.pages[0])
    owe(admin, ready, ready.pages[2], origin="processing_exception")
    for page in (ready.pages[0], ready.pages[2]):
        read_version(admin, ready, page, ready.expert)
    run = await checked(steps)
    assert found(run)["outcome"] == "passed", failures(run)  # type: ignore[index]
    assert (await sign(client_for, ready)).status_code == 200


async def test_without_focused_review_every_page_is_still_asked_for_though_none_is_owed(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    reads: Reads,  # noqa: F811
    steps: Steps,  # noqa: F811
) -> None:
    """Such a case owes only the pages that failed to process, so the obligations alone would let it be signed
    unread: `all_pages_read` is what holds it."""
    ledger(admin, ready)
    page_3 = (ready.case, ready.pages[2], 3, ready.expert)
    reads.rows.discard(page_3)
    run = await checked(steps)
    assert found(run)["outcome"] == "passed"  # type: ignore[index]
    assert failures(run) == {"all_pages_read"}
    assert found(run, "all_pages_read")["fixes"] == [{"screen": "S09", "item": "3"}]  # type: ignore[index]
    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) == "final_check_failed", refused.text
    assert unsigned(admin, ready)

    reads.rows.add(page_3)
    assert (await checked(steps))["passed"] is True
    reads.rows.discard(page_3)  # asked again at signing, not only at the check
    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) == "final_check_needed", refused.text
    assert unsigned(admin, ready)


@pytest.mark.usefixtures("flag")
async def test_a_focused_report_is_decided_by_the_obligations_alone(
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    reads: Reads,  # noqa: F811
    steps: Steps,  # noqa: F811
) -> None:
    """An entry the old rules called core, with no obligation, blocks nothing: the pipeline writes what is owed."""
    ledger(admin, ready)
    focus_version = confirm_focus(admin, ready.case, ready.expert)
    draw_sample(admin, ready.case, focus_version, ready.expert, [])
    add_core(admin, ready.case, focus_version, ready.pages[2])
    reads.rows.discard((ready.case, ready.pages[2], 3, ready.expert))
    run = await checked(steps)
    keys = {r["key"] for r in run["results"]}
    assert KEY in keys and "core_read_in_full" not in keys
    assert found(run)["outcome"] == "passed"  # type: ignore[index]


async def test_a_stored_run_holding_a_check_that_is_gone_is_out_of_date_and_does_not_show_it(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    steps: Steps,  # noqa: F811
) -> None:
    """A run stored before the old coverage check was removed: the screen has no words for its row."""
    ledger(admin, ready)
    await checked(steps)
    admin.execute(
        "insert into app.final_check_runs select (jsonb_populate_record(r, jsonb_build_object('id',"
        " gen_random_uuid(), 'created_at', now(), 'results', r.results || jsonb_build_array(jsonb_build_object("
        " 'key', 'zz_retired', 'source', 'core', 'outcome', 'passed', 'count', 0, 'fix', null, 'fixes',"
        " jsonb_build_array()))))).* from app.final_check_runs r where r.case_id = %s",
        (ready.case,),
    )
    run = await latest(client_for, ready)
    assert run["current"] is False
    assert "zz_retired" not in {r["key"] for r in [*run["results"], *run["passed_checks"]]}

    # a signed version keeps what it was signed with, the row included
    admin.execute(
        "update app.report_versions set status = 'locked', sha256 = %s where case_id = %s and status = 'draft'",
        ("c" * 64, ready.case),
    )
    signed = await latest(client_for, ready)
    assert "zz_retired" in {r["key"] for r in [*signed["results"], *signed["passed_checks"]]}


# focused review off: a ledger is not asked for, every page is ----------------------------------------------------


@pytest.mark.parametrize("state", NOT_RECONCILED)
async def test_without_focused_review_a_case_never_reconciled_signs_once_every_page_is_read(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    steps: Steps,  # noqa: F811
    state: Callable[[psycopg.Connection, Seed, World], None],
) -> None:
    """A case read before entries existed is never reconciled: `all_pages_read` decides it, as it did before."""
    state(admin, seed, ready)
    run = await checked(steps)
    assert run["passed"] is True, failures(run)
    assert (await sign(client_for, ready)).status_code == 200


async def test_without_focused_review_and_no_ledger_an_unread_page_is_still_refused(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    reads: Reads,  # noqa: F811
    steps: Steps,  # noqa: F811
) -> None:
    reads.rows.discard((ready.case, ready.pages[2], 3, ready.expert))
    run = await checked(steps)
    assert failures(run) == {"all_pages_read"}
    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) == "final_check_failed", refused.text
    assert unsigned(admin, ready)


async def test_with_focused_review_on_an_unread_owed_page_is_refused(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    reads: Reads,  # noqa: F811
    steps: Steps,  # noqa: F811
    focused: None,
) -> None:
    ledger(admin, ready)
    owe(admin, ready, ready.pages[2])
    reads.rows.discard((ready.case, ready.pages[2], 3, ready.expert))
    run = await checked(steps)
    assert failures(run) == {KEY}
    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) == "final_check_failed", refused.text
    assert unsigned(admin, ready)


@pytest.mark.usefixtures("flag")
async def test_switching_focused_review_on_after_a_passed_check_refuses_until_reconciled(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    steps: Steps,  # noqa: F811
) -> None:
    assert (await checked(steps))["passed"] is True
    version_id = confirm_focus(admin, ready.case, ready.expert, reconciled=False)
    draw_sample(admin, ready.case, version_id, ready.expert, [])
    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) == "final_check_needed", refused.text
    await blocked_as(client_for, admin, ready, steps, "checking_stopped")
    ledger(admin, ready)
    assert (await checked(steps))["passed"] is True
    assert (await sign(client_for, ready)).status_code == 200
