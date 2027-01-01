"""Slice F: the review obligations are the one way of deciding what must be read (package P6a; ninth review 4.3).

No flag is set here, and none changes anything. An open obligation blocks signing; a case that is not reconciled, one
with no ledger row included, blocks signing and is said to be still checking, never passed; a case with every
obligation satisfied signs. Both fixture pack combinations run through `combo`.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import psycopg
import pytest

from app.features.report import checks
from tests.fixtures.report.focus import add_core, confirm_focus, draw_sample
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


def test_no_code_reads_the_flag_that_is_gone() -> None:
    found = [p.name for p in Path(checks.__file__).parents[2].rglob("*.py") if "FOCUS_OBLIGATIONS" in p.read_text()]
    assert found == []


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


@pytest.mark.parametrize("state", NOT_RECONCILED)
async def test_a_case_that_is_not_reconciled_blocks_signing_as_still_checking(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    steps: Steps,  # noqa: F811
    state: Callable[[psycopg.Connection, Seed, World], None],
) -> None:
    state(admin, seed, ready)  # with no obligation at all: an empty table is not "nothing to read"
    run = await checked(steps)
    result = found(run)
    assert result is not None and (result["outcome"], result["code"]) == ("failed", "still_checking")
    assert run["passed"] is False
    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) == "final_check_failed", refused.text
    assert unsigned(admin, ready)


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
