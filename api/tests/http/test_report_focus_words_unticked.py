"""Slice F: words we unticked for the expert stop signing until they confirm their issues again (R9-04).

Migration 0384 unticked the suggested words nobody had ticked, but the version the expert confirmed still holds them,
so the records stay sorted by them and the report still names them. The final check then has a row of its own,
`words_confirmed`, that fails with a way to the issues; signing asks again. With nothing unticked there is no such row.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import psycopg
import pytest

from app.core.storage import CaseFileStorage
from tests.fixtures.report.focus import PERIOD, confirm_focus, draw_sample, record_runs, set_choice
from tests.fixtures.report.world import CLEAN, Reads, World, make_ready, store_signature
from tests.http.test_report_focus_second_pass import (  # noqa: F401
    SIGN,
    aconn,
    app,
    code,
    combo,
    flag,
    reads,
    scope_text,
    services,
    steps,
    storage,
    unsigned,
    worker_db,
    world,
)
from tests.support.db import ClientFor
from tests.support.focus import add_focus_issue, add_focus_term, add_focus_version
from tests.support.review_rows import stamp_basis
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("flag")]

KEY = "words_confirmed"
TO_ISSUES = {"screen": "issues", "item": "confirm"}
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
    """A focused report with everything else done: only the words can stop it."""
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)
    await store_signature(storage, admin, world)
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, [])
    return world


def untick_for_them(admin: psycopg.Connection, w: World) -> None:
    """What migration 0384 leaves: the words removed and marked, the confirmed version as it was."""
    done = admin.execute(
        "update app.focus_terms set status = 'removed', unticked_for_you = true where case_id = %s", (w.case,)
    )
    assert done.rowcount == 2


def rows(run: dict[str, Any], key: str = KEY) -> list[dict[str, Any]]:
    return [r for r in run["results"] if r["key"] == key]


async def test_words_unticked_for_the_expert_fail_the_check_and_signing_until_they_confirm_again(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    untick_for_them(admin, ready)
    await steps["build"]()
    run = await steps["check"]()

    assert {r["key"] for r in run["results"] if r["outcome"] == "failed"} == {KEY}
    [found] = rows(run)
    assert found["fix"] == TO_ISSUES and found["fixes"] == [TO_ISSUES]
    assert run["passed"] is False and run["ready"] is False and run["current"] is True
    refused = await (await client_for(ready.expert)).post(ready.url("report/sign"), json=SIGN)
    assert refused.status_code == 409 and code(refused) == "final_check_failed", refused.text
    assert unsigned(admin, ready)

    # the next confirm clears the marks (slice C): the row goes, and nothing else is in the way
    admin.execute("update app.focus_terms set unticked_for_you = false where case_id = %s", (ready.case,))
    stale = (await (await client_for(ready.expert)).get(ready.url("report/final-check/latest"))).json()
    assert stale["current"] is False
    run = await steps["check"]()
    assert run["passed"] is True and rows(run) == []
    signed = await (await client_for(ready.expert)).post(ready.url("report/sign"), json=SIGN)
    assert signed.status_code == 200, signed.text


async def test_words_unticked_after_the_check_passed_stop_signing_and_the_old_answer(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    await steps["build"]()
    run = await steps["check"]()
    assert run["passed"] is True and run["ready"] is True and rows(run) == []
    untick_for_them(admin, ready)

    client = await client_for(ready.expert)
    latest = (await client.get(ready.url("report/final-check/latest"))).json()
    assert latest["current"] is False and latest["ready"] is False
    refused = await client.post(ready.url("report/sign"), json=SIGN)
    assert refused.status_code == 409 and code(refused) == "final_check_needed", refused.text
    assert unsigned(admin, ready)


async def test_with_focused_review_off_the_words_are_not_used_and_do_not_stop_the_report(
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    untick_for_them(admin, ready)
    set_choice(admin, ready.case, ready.expert, False)
    stamp_basis(admin, ready.case)  # the pipeline reconciles after the switch
    await steps["build"]()
    run = await steps["check"]()
    assert rows(run) == [] and run["passed"] is True


async def take_out(client: httpx.AsyncClient, w: World, number: int) -> None:
    """The expert removes an issue on the issues screen. Nothing is confirmed."""
    shown = (await client.get(w.url("focus"))).json()["issues"]
    issue = next(i for i in shown if i["number"] == number)
    done = await client.patch(
        w.url(f"focus/issues/{issue['id']}"), json={"remove": True}, headers={"if-match": f'"{issue["version"]}"'}
    )
    assert done.status_code == 200 and done.json()["status"] == "removed", done.text


async def test_taking_out_the_issue_of_the_unticked_words_does_not_open_the_gate(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    """The confirmed version still names the issue and the words nobody ticked, so taking the issue out without
    confirming again changes nothing in the report: it must not be signed."""
    texts = {1: "Whether the result was acted on", 2: "Whether the referral was in time"}
    second = add_focus_issue(admin, ready.case, number=2, text=texts[2], status="confirmed")
    add_focus_term(admin, ready.case, second, "referral", origin="expert", topic=None)
    held = admin.execute("select id, issue_id, term from app.focus_terms where case_id = %s", (ready.case,)).fetchall()
    first = next(i for _, i, _ in held if i != second)
    snapshot = {
        "issues": [{"id": str(i), "number": n, "text": texts[n]} for n, i in ((1, first), (2, second))],
        "terms": [{"id": str(t), "issue_id": str(i), "term": word, "pack_topic_key": None} for t, i, word in held],
    }
    version = add_focus_version(admin, ready.case, 2, ready.expert, {**snapshot, **PERIOD})
    record_runs(admin, ready.case, version)
    stamp_basis(admin, ready.case)  # the pipeline reconciles after the sort
    draw_sample(admin, ready.case, version, ready.expert, [])
    admin.execute(
        "update app.focus_terms set status = 'removed', unticked_for_you = true where issue_id = %s", (second,)
    )
    client = await client_for(ready.expert)
    await take_out(client, ready, 2)

    await steps["build"]()
    report = " ".join(await scope_text(client_for, ready))
    assert texts[2] in report and "referral" in report  # what would be sealed
    run = await steps["check"]()
    assert {r["key"] for r in run["results"] if r["outcome"] == "failed"} == {KEY}
    assert rows(run)[0]["fix"] == TO_ISSUES
    refused = await client.post(ready.url("report/sign"), json=SIGN)
    assert refused.status_code == 409 and code(refused) == "final_check_failed", refused.text
    assert unsigned(admin, ready)


async def test_taking_out_the_issue_after_the_check_passed_stops_signing_too(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    await steps["build"]()
    assert (await steps["check"]())["passed"] is True
    untick_for_them(admin, ready)
    client = await client_for(ready.expert)
    await take_out(client, ready, 1)
    assert (await client.get(ready.url("report/final-check/latest"))).json()["current"] is False
    refused = await client.post(ready.url("report/sign"), json=SIGN)
    assert refused.status_code == 409 and code(refused) == "final_check_needed", refused.text
    assert unsigned(admin, ready)


async def test_with_every_issue_taken_out_one_issue_and_a_confirm_clear_the_check(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    """With no issue there is nothing to confirm (409 `no_issues`), so the way out is one issue, then the confirm: the
    check says both (`check.explain.words_confirmed`), and it is never stuck."""
    untick_for_them(admin, ready)
    client = await client_for(ready.expert)
    await take_out(client, ready, 1)
    await steps["build"]()
    assert rows(await steps["check"]())[0]["fix"] == TO_ISSUES

    async def confirm() -> httpx.Response:
        seen = (await client.get(ready.url("focus"))).json()["fingerprint"]
        return await client.post(ready.url("focus/confirm"), json={"seen": seen, "without_words": True})

    refused = await confirm()
    assert refused.status_code == 409 and code(refused) == "no_issues", refused.text
    dates = {"start": PERIOD["period_start"], "end": PERIOD["period_end"]}
    assert (await client.put(ready.url("focus/period"), json=dates)).status_code == 200
    added = await client.post(ready.url("focus/issues"), json={"text": "Whether the result was followed up"})
    assert added.status_code == 201, added.text
    assert rows(await steps["check"]())  # adding one is not a confirm
    confirmed = await confirm()
    assert confirmed.status_code == 200, confirmed.text
    assert rows(await steps["check"]()) == []
