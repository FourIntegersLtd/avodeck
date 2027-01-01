# ruff: noqa: F811  (pytest fixtures imported from the world module)
"""Plan v4 P2c (ADR 0050): on a case processed progressively, slice G signs nothing that cites a page whose checks
have not finished. Both of its signing paths (the supplementary report and the written answers) are covered.

Behind `PIPELINE_PROGRESSIVE_READY` and `cases.processing_state`; without both, signing is as before.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import psycopg
import pytest
from psycopg import AsyncConnection

from app.core.contracts import page_states
from app.core.db import Database
from app.core.storage import CaseFileStorage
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
    served,
    services,
    storage,
    worker_db,
    world,
)
from tests.security.test_after_serving_provenance_integrity import (
    SIGN,
    draft_supplementary,
    error_code,
    ready_answers,
)
from tests.support.db import ClientFor
from tests.support.lock_waits import queued_behind_a_lock

pytestmark = pytest.mark.anyio

FLAG = "PIPELINE_PROGRESSIVE_READY"
NOT_CHECKED = ["cut", "words_available", "extracted", "failed"]


@pytest.fixture
def progressive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(FLAG, "true")


# The moves `pages_state_guard` allows from a newly cut page to each state.
ROUTE = {
    "cut": [],
    "words_available": ["words_available"],
    "extracted": ["words_available", "extracted"],
    "checked": ["words_available", "extracted", "checked"],
    "failed": ["failed"],
}


def put_state(admin: psycopg.Connection, w: World, state: str, page: int | None = None) -> None:
    """Move one page, or every page, from `cut` to `state` by the allowed moves."""
    for pid in w.pages if page is None else [w.pages[page]]:
        for step in ROUTE[state]:
            reason = "extraction_failed" if step == "failed" else None
            admin.execute("update app.pages set state = %s, state_reason = %s where id = %s", (step, reason, pid))


def put_states(admin: psycopg.Connection, w: World, cited: int, state: str, others: str = "checked") -> None:
    """The cited page at `state`, every other page at `others`."""
    for i in range(len(w.pages)):
        put_state(admin, w, state if i == cited else others, i)


def processed(admin: psycopg.Connection, w: World, value: str | None = "ready") -> None:
    admin.execute("update app.cases set processing_state = %s where id = %s", (value, w.case))


def check_by_eye(admin: psycopg.Connection, w: World, page: int) -> None:
    """The named expert's recorded check of the whole page (`own_eyes_checks`)."""
    admin.execute(
        "insert into app.own_eyes_checks (case_id, page_id, person_id, revision, image_sha256, outcome)"
        " values (%s, %s, %s, 0, repeat('a', 64), 'legible')",
        (w.case, w.pages[page], w.expert),
    )


class Path:
    """One of slice G's two signing paths, made ready to sign; `page` is the index of the page it cites."""

    def __init__(self, url: str, body: Any, page: int) -> None:
        self.url, self.body, self.page = url, body, page


@pytest.fixture(params=["supplementary", "answers"])
def make_path(
    request: pytest.FixtureRequest,
    client_for: ClientFor,
    storage: CaseFileStorage,
    admin: psycopg.Connection,
    aconn: AsyncConnection,
    worker_db: Database,
    model: Scripted,
    served: World,
) -> Callable[[], Any]:
    async def make() -> Path:
        if request.param == "supplementary":
            _, draft = await draft_supplementary(client_for, worker_db, model, served)
            return Path(served.url(f"report/versions/{draft}/sign"), SIGN, 0)
        body = await ready_answers(client_for, storage, admin, aconn, worker_db, model, served)
        return Path(served.url("written-questions/answers/sign"), body, 1)

    return make


async def sign(client_for: ClientFor, w: World, path: Path) -> Any:
    return await (await client_for(w.expert)).post(path.url, json=path.body)


def assert_refused(resp: Any, admin: psycopg.Connection, w: World) -> None:
    assert resp.status_code == 409 and error_code(resp) == "citation_problems", resp.text
    assert admin.execute(
        "select count(*) from app.report_versions where case_id = %s and type in ('supplementary', 'answers')"
        " and status = 'locked'",
        (w.case,),
    ).fetchone() == (0,), "nothing was locked"


@pytest.mark.parametrize("state", NOT_CHECKED)
async def test_a_cited_page_that_is_not_checked_is_not_signed(
    state: str,
    progressive: None,
    make_path: Callable[[], Any],
    client_for: ClientFor,
    admin: psycopg.Connection,
    served: World,
) -> None:
    path = await make_path()
    put_states(admin, served, path.page, state)
    processed(admin, served)
    assert_refused(await sign(client_for, served, path), admin, served)


async def test_a_checked_cited_page_signs_whatever_the_other_pages_are(
    progressive: None,
    make_path: Callable[[], Any],
    client_for: ClientFor,
    admin: psycopg.Connection,
    served: World,
) -> None:
    path = await make_path()
    put_states(admin, served, path.page, "checked", others="cut")
    processed(admin, served, "extracting")
    resp = await sign(client_for, served, path)
    assert resp.status_code == 200, resp.text


async def test_a_failed_page_the_expert_checked_by_eye_is_still_not_cited(
    progressive: None,
    make_path: Callable[[], Any],
    client_for: ClientFor,
    admin: psycopg.Connection,
    served: World,
) -> None:
    path = await make_path()
    put_states(admin, served, path.page, "failed")
    check_by_eye(admin, served, path.page)
    processed(admin, served)
    assert_refused(await sign(client_for, served, path), admin, served)


@pytest.mark.parametrize("off", ["flag", "processing_state"])
async def test_without_the_flag_or_a_processing_state_signing_is_as_before(
    off: str,
    monkeypatch: pytest.MonkeyPatch,
    make_path: Callable[[], Any],
    client_for: ClientFor,
    admin: psycopg.Connection,
    served: World,
) -> None:
    path = await make_path()
    put_state(admin, served, "failed")
    if off == "flag":
        monkeypatch.delenv(FLAG, raising=False)
        processed(admin, served)
    else:
        monkeypatch.setenv(FLAG, "true")
        processed(admin, served, None)
    resp = await sign(client_for, served, path)
    assert resp.status_code == 200, resp.text


async def test_the_states_are_read_under_the_revision_lock(
    progressive: None,
    make_path: Callable[[], Any],
    client_for: ClientFor,
    admin: psycopg.Connection,
    admin_dsn: str,
    served: World,
) -> None:
    """A writer holding the case's revision lock (as a page move does) makes the signature wait, and the sign then
    sees the state that writer committed."""
    path = await make_path()
    put_state(admin, served, "checked")
    processed(admin, served)
    async with await AsyncConnection.connect(admin_dsn) as writer:
        await page_states.current_revision(writer, served.case, for_write=True)
        signing = asyncio.create_task(sign(client_for, served, path))
        assert await queued_behind_a_lock(signing, admin_dsn), "the sign did not wait"
        await writer.execute(
            "update app.pages set state = 'words_available' where id = %s", (served.pages[path.page],)
        )
        await writer.commit()
        resp = await asyncio.wait_for(signing, 30)
    assert_refused(resp, admin, served)
