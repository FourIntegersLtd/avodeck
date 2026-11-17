"""Screen 06b, second pass on decision 0039: a model that refuses or pauses on the issues does not cost the questions.

The `extract_questions` job asks for the questions (T-06) and then, in a step of its own, for the issues (T-06b).
A refused issues call means no issues and the questions stand. A paused one pauses the job, but only after the
questions are saved, so the job that resumes never asks (and pays for) the questions again. No letter text, prompt or
answer is printed (rule 6).
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import ModelRequest, ModelRequestRefused, ModelResponse, RecordedBedrock
from app.core.ai.kit import AiKit
from app.core.ai.ocr import RecordedOcr
from app.core.ai.recordings import FixtureStore
from app.core.crypto import CaseCrypto
from app.core.db import Database
from app.core.errors import ProcessingPaused
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.features.setup.services import SetupServices, configure
from tests.http.test_setup_focus_issues import ISSUES, issue_rows
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    FIXTURES,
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
from tests.support.ai import cell
from tests.support.db import ClientFor

pytestmark = pytest.mark.anyio


@pytest.fixture
def focus_on(seed: Any, world: dict[str, uuid.UUID]) -> Iterator[None]:
    seed.flag("focus_filter", "person", world["expert"])
    yield


class _IssuesTrouble:
    """The recorded model, except that the issues task is refused or paused while `trouble` is set. It counts how
    often each task was asked."""

    def __init__(self, inner: RecordedBedrock, trouble: Exception | None) -> None:
        self.inner, self.endpoint, self.requests = inner, inner.endpoint, inner.requests
        self.trouble = trouble
        self.questions_asked = 0
        self.issues_asked = 0

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        props = request.schema.get("properties", {})
        if "issues" in props:
            self.issues_asked += 1
            if self.trouble is not None:
                raise self.trouble
        elif "questions" in props:
            self.questions_asked += 1
        return await self.inner.invoke(request)


def serve(storage: CaseFileStorage, crypto: CaseCrypto, trouble: Exception | None) -> _IssuesTrouble:
    settings = cell()
    store = FixtureStore(FIXTURES / "recordings")
    bedrock = _IssuesTrouble(RecordedBedrock(settings, store), trouble)
    configure(
        SetupServices(
            kit=AiKit(settings, bedrock),
            ocr=RecordedOcr(settings, store),
            storage=storage,
            crypto=crypto,
            packs=default_library(),
        )
    )
    return bedrock


async def test_a_refused_issues_call_gives_no_issues_and_the_questions_stand(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    focus_on: None,
    admin: psycopg.Connection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    bedrock = serve(storage, crypto, ModelRequestRefused("ValidationException"))
    try:
        client = await client_for(world["expert"])
        await client.post(url(world, "parties"), json={"role_key": PARTY_ROLE, "name": PARTY})
        added = await add_letter(client, world)
        await run_job(worker_db, world, added["job_id"])  # does not raise
        assert issue_rows(admin, world) == []
        assert len((await client.get(url(world, "questions"))).json()["questions"]) == 4
        assert bedrock.questions_asked == 1
        await run_job(worker_db, world, added["job_id"])  # a retried job asks for nothing again
        assert (bedrock.questions_asked, bedrock.issues_asked) == (1, 1)
        printed = "\n".join(r.getMessage() for r in caplog.records)
        assert PARTY not in printed and not any(issue[:30] in printed for issue in ISSUES)
    finally:
        configure(None)


async def test_a_paused_issues_call_pauses_after_the_questions_are_saved_and_resuming_does_not_ask_again(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    focus_on: None,
    admin: psycopg.Connection,
) -> None:
    bedrock = serve(storage, crypto, ProcessingPaused("service_busy"))
    try:
        client = await client_for(world["expert"])
        await client.post(url(world, "parties"), json={"role_key": PARTY_ROLE, "name": PARTY})
        added = await add_letter(client, world)
        with pytest.raises(ProcessingPaused):
            await run_job(worker_db, world, added["job_id"])
        assert len((await client.get(url(world, "questions"))).json()["questions"]) == 4  # saved before the pause
        assert issue_rows(admin, world) == []
        bedrock.trouble = None  # the service is back: the same job runs again
        await run_job(worker_db, world, added["job_id"])
        assert bedrock.questions_asked == 1  # the questions were not asked for, or paid for, a second time
        assert [r[1] for r in issue_rows(admin, world)] == ISSUES[1:]
        assert len((await client.get(url(world, "questions"))).json()["questions"]) == 4
        await run_job(worker_db, world, added["job_id"])
        assert (bedrock.questions_asked, bedrock.issues_asked) == (1, 3)  # paused once, answered once, then done
    finally:
        configure(None)
