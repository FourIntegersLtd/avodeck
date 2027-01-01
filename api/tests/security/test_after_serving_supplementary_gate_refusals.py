# ruff: noqa: F811  (pytest fixtures imported from the world modules)
"""Plan v4 P2c, review round 1 (ADR 0050 section 4): why slice G refuses to sign. A cited page that is unfinished,
failed or has a part left undecided is `not_signable`, with the pages in the same shape as the first report's.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import psycopg
import pytest
from psycopg import AsyncConnection

from app.core.contracts import page_states
from app.core.db import Database
from tests.fixtures.report.manifest import disposition, needs, region
from tests.fixtures.test_after_serving_world import (  # noqa: F401
    Scripted,
    World,
    aconn,
    app,
    combo,
    mailer,
    model,
    ocr,
    reads,
    run_job,
    served,
    services,
    storage,
    worker_db,
    world,
)
from tests.http.test_after_serving_changes import change_body, make_change, run_job_id
from tests.security.test_after_serving_provenance_integrity import SIGN
from tests.security.test_after_serving_supplementary_gate import (  # noqa: F401
    FLAG,
    make_path,
    processed,
    progressive,
    put_state,
    put_states,
    sign,
)
from tests.support.db import ClientFor

pytestmark = pytest.mark.anyio


def refusal(resp: Any) -> list[dict[str, Any]]:
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "not_signable", resp.text
    items: list[dict[str, Any]] = resp.json()["error"]["open"]
    return items


def item(code: str, page: int, count: int = 1) -> dict[str, Any]:
    """`page` is the index in the world's pages; the answer gives bundle page numbers."""
    return {"code": code, "count": count, "pages": [page + 1]}


@pytest.mark.parametrize(
    ("state", "code"),
    [("cut", "processing_incomplete"), ("extracted", "processing_incomplete"), ("failed", "failed_page_cited")],
)
async def test_the_refusal_says_why_and_which_cited_pages(
    state: str,
    code: str,
    progressive: None,
    make_path: Callable[[], Any],
    client_for: ClientFor,
    admin: psycopg.Connection,
    served: World,
) -> None:
    path = await make_path()
    put_states(admin, served, path.page, state, others="cut")
    processed(admin, served)
    assert refusal(await sign(client_for, served, path)) == [item(code, path.page)]


async def test_a_cited_page_with_an_undecided_part_is_not_signed(
    progressive: None,
    make_path: Callable[[], Any],
    client_for: ClientFor,
    admin: psycopg.Connection,
    served: World,
) -> None:
    path = await make_path()
    put_state(admin, served, "checked")
    processed(admin, served)
    region(admin, served.pages[path.page])
    assert refusal(await sign(client_for, served, path)) == [item("region_undecided", path.page)]


async def test_a_decided_part_and_a_part_of_a_page_not_cited_do_not_stop_signing(
    progressive: None,
    make_path: Callable[[], Any],
    client_for: ClientFor,
    admin: psycopg.Connection,
    served: World,
) -> None:
    path = await make_path()
    put_state(admin, served, "checked")
    processed(admin, served)
    page = served.pages[path.page]
    disposition(admin, served.case, page, served.expert, region(admin, page), "no_fact")
    region(admin, served.pages[2])  # neither path cites the third page
    resp = await sign(client_for, served, path)
    assert resp.status_code == 200, resp.text


async def test_of_two_changes_only_the_failed_cited_page_is_named(
    progressive: None,
    client_for: ClientFor,
    admin: psycopg.Connection,
    worker_db: Database,
    model: Scripted,
    served: World,
) -> None:
    expert = await client_for(served.expert)
    await make_change(client_for, worker_db, model, served)  # cites the first page
    second = change_body(
        served,
        paragraph_id=str(served.paragraphs[1]),
        citation_refs=[
            {"fact_id": str(served.facts[1]), "page_id": str(served.pages[1]), "quote_verbatim": "Ferritin 9"}
        ],
    )
    model.answers["T-21e"] = lambda _request: {"dependents": []}
    added = await expert.post(served.url("report-changes"), json=second)
    assert added.status_code == 201, added.text
    await run_job_id(worker_db, served, uuid.UUID(added.json()["job_id"]), "find_dependents")
    built = await expert.post(served.url("report-changes/supplementary"))
    await run_job(worker_db, served, built, "build_supplementary")
    draft = (await expert.get(served.url("report-changes"))).json()["supplementary"]["id"]
    put_states(admin, served, 1, "failed")
    processed(admin, served)
    resp = await expert.post(served.url(f"report/versions/{draft}/sign"), json=SIGN)
    assert refusal(resp) == [item("failed_page_cited", 1)]


@pytest.mark.parametrize(
    ("flag", "state", "expected"), [("true", "ready", True), ("true", None, False), ("", "ready", False)]
)
async def test_a_case_is_progressive_with_the_flag_and_a_processing_state(
    flag: str,
    state: str | None,
    expected: bool,
    monkeypatch: pytest.MonkeyPatch,
    admin: psycopg.Connection,
    aconn: AsyncConnection,
    served: World,
) -> None:
    monkeypatch.setenv(FLAG, flag)
    processed(admin, served, state)
    assert await page_states.is_progressive(aconn, served.case) is expected


# Review round 2: what is still open on a cited page refuses as it does for the first report (`report/manifest.py`).
OPEN = [
    ("conflict", "open_conflict"),
    ("possible_duplicate", "open_duplicate"),
    ("incomplete", "open_incomplete"),
    ("late", "late_facts_unacknowledged"),
]


def open_item(admin: psycopg.Connection, w: World, page: int, what: str) -> None:
    """Leave one fact on the page with `what` still to resolve."""
    row = admin.execute("select id from app.facts where page_id = %s order by id limit 1", (w.pages[page],)).fetchone()
    assert row is not None, "the page has a fact"
    needs(admin, row[0], what)


@pytest.mark.parametrize(("what", "code"), OPEN)
async def test_something_still_open_on_a_cited_page_is_not_signed(
    what: str,
    code: str,
    progressive: None,
    make_path: Callable[[], Any],
    client_for: ClientFor,
    admin: psycopg.Connection,
    served: World,
) -> None:
    path = await make_path()
    put_state(admin, served, "checked")
    processed(admin, served)
    open_item(admin, served, path.page, what)
    assert refusal(await sign(client_for, served, path)) == [item(code, path.page)]


@pytest.mark.parametrize(("what", "code"), OPEN)
async def test_something_open_on_a_page_not_cited_does_not_stop_signing(
    what: str,
    code: str,
    progressive: None,
    make_path: Callable[[], Any],
    client_for: ClientFor,
    admin: psycopg.Connection,
    served: World,
) -> None:
    path = await make_path()
    put_state(admin, served, "checked")
    processed(admin, served)
    open_item(admin, served, 2, what)  # neither path cites the third page
    resp = await sign(client_for, served, path)
    assert resp.status_code == 200, resp.text


async def test_a_cited_page_whose_facts_changed_since_they_were_acknowledged_is_not_signed(
    progressive: None,
    make_path: Callable[[], Any],
    client_for: ClientFor,
    admin: psycopg.Connection,
    served: World,
) -> None:
    path = await make_path()
    put_state(admin, served, "checked")
    processed(admin, served)
    admin.execute(
        "insert into app.late_fact_acknowledgements"
        " (case_id, page_id, person_id, revision, fact_ids, fact_versions, result_hash)"
        " values (%s, %s, %s, 0, '{}', '{}', repeat('a', 64))",
        (served.case, served.pages[path.page], served.expert),
    )
    assert refusal(await sign(client_for, served, path)) == [item("late_facts_unacknowledged", path.page)]


async def test_a_cited_page_that_failed_and_was_then_set_aside_is_a_citation_problem(
    progressive: None,
    make_path: Callable[[], Any],
    client_for: ClientFor,
    admin: psycopg.Connection,
    served: World,
) -> None:
    path = await make_path()
    put_states(admin, served, path.page, "failed")
    processed(admin, served)
    admin.execute("update app.pages set quarantined = true where id = %s", (served.pages[path.page],))
    resp = await sign(client_for, served, path)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "citation_problems", resp.text
