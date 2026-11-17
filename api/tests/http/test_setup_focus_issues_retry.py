"""Screen 06b, final review of decision 0039: a letter whose issues call failed outright is asked for its issues again.

The questions are saved in their own step before the issues call. When that call fails on every attempt (a crypto or
database error, not a pause) the job ends `failed`, and the letter must still count as awaiting its issues: asking
to read again queues a job that asks only for the issues (never the questions again), and the case is not told
"every letter has been read". A letter whose issues call was refused is finished (no issues), so it is not asked
again. With the flag off nothing changes. No letter text is printed (rule 6).
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import ModelRequestRefused
from app.core.crypto import CaseCrypto
from app.core.db import Database
from app.core.storage import CaseFileStorage
from app.features.setup.services import configure
from tests.http.test_setup_focus_issues import ISSUES, issue_rows
from tests.http.test_setup_focus_issues_refused import focus_on, serve  # noqa: F401
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    PARTY,
    PARTY_ROLE,
    add_letter,
    app,
    crypto,
    model,
    run_job,
    services,
    storage,
    url,
    worker_db,
    world,
)
from tests.support.db import ClientFor

pytestmark = pytest.mark.anyio


def fail(admin: psycopg.Connection, job_id: str) -> None:
    """The job's attempts are spent (the guard allows only queued -> running -> failed)."""
    for status in ("running", "failed"):
        admin.execute("update app.jobs set status = %s, error_code = 'job_error' where id = %s", (status, job_id))


async def read_then_fail(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    admin: psycopg.Connection,
    trouble: Exception | None,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
) -> tuple[Any, Any]:
    bedrock = serve(storage, crypto, trouble)
    client = await client_for(world["expert"])
    await client.post(url(world, "parties"), json={"role_key": PARTY_ROLE, "name": PARTY})
    added = await add_letter(client, world)
    try:
        await run_job(worker_db, world, added["job_id"])
    except RuntimeError:
        pass
    fail(admin, added["job_id"])
    return client, bedrock


async def test_a_letter_whose_issues_step_failed_is_asked_for_its_issues_by_read_again(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    focus_on: None,
    admin: psycopg.Connection,
) -> None:
    try:
        client, bedrock = await read_then_fail(
            client_for, world, worker_db, admin, RuntimeError("down"), storage, crypto
        )
        assert issue_rows(admin, world) == []
        shown = (await client.get(url(world, "questions"))).json()
        assert len(shown["questions"]) == 4 and shown["read_failed"] is True  # the button to try again is there
        again = await client.post(url(world, "questions/read-again"))
        assert again.status_code == 202, again.text  # not "every letter has been read"
        bedrock.trouble = None
        await run_job(worker_db, world, again.json()["job_id"])
        assert bedrock.questions_asked == 1  # the questions were not asked for a second time
        assert [r[1] for r in issue_rows(admin, world)] == ISSUES
        assert len((await client.get(url(world, "questions"))).json()["questions"]) == 4  # and not duplicated
        assert (await client.post(url(world, "questions/read-again"))).status_code == 409  # nothing left now
    finally:
        configure(None)


async def test_a_letter_whose_issues_were_refused_is_not_asked_again(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    focus_on: None,
    admin: psycopg.Connection,
) -> None:
    try:
        client, bedrock = await read_then_fail(
            client_for, world, worker_db, admin, ModelRequestRefused("ValidationException"), storage, crypto
        )
        assert bedrock.issues_asked == 1
        again = await client.post(url(world, "questions/read-again"))  # a job that is marked failed for another reason
        assert again.status_code == 202
        await run_job(worker_db, world, again.json()["job_id"])
        assert (bedrock.questions_asked, bedrock.issues_asked) == (1, 1)  # the refusal finished the letter
        assert issue_rows(admin, world) == []
    finally:
        configure(None)


async def test_with_the_flag_off_a_letter_read_for_questions_has_nothing_left_to_read(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    admin: psycopg.Connection,
) -> None:
    try:
        client, bedrock = await read_then_fail(client_for, world, worker_db, admin, None, storage, crypto)
        shown = (await client.get(url(world, "questions"))).json()
        assert len(shown["questions"]) == 4 and shown["read_failed"] is False
        refused = await client.post(url(world, "questions/read-again"))
        assert refused.status_code == 409
        assert (bedrock.questions_asked, bedrock.issues_asked) == (1, 0)
    finally:
        configure(None)
