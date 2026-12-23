"""The cost guard again, after the wait: a call that was let in before the case's allowance ran out, and then
waited (for a provider slot, a busy resend, a second ask or the fallback), is not sent once it has run out. A
call already at the provider finishes and is recorded, and keeps its slot until its row is written, so no
waiting call can take the place before the guard can see what was used."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable

import psycopg
import pytest

from app.core.ai.bedrock import ModelRequest, ModelResponse, ModelUnavailable, ServiceBusy
from app.core.ai.kit import AiKit, AiTask, UsageEvent
from app.core.db import Database
from app.core.errors import ProcessingPaused
from app.core.packs import load_library
from tests.support.ai import cell, response
from tests.support.packs import FIXTURE
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

OVER = 10**8  # far past any allowance of these cases
TASK = AiTask(
    task_id="T-x",
    prompt_version="1",
    model="sonnet",
    system="s",
    schema={"type": "object", "required": ["a"], "properties": {"a": {"type": "string"}}},
    max_tokens=64,
)
GOOD = {"a": "b"}
PACK = load_library(FIXTURE.root).combine(*FIXTURE.codes)


@pytest.fixture
async def worker_db(worker_dsn: str) -> AsyncIterator[Database]:
    database = Database(worker_dsn, max_size=8)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture
def case(seed: Seed) -> uuid.UUID:
    expert = seed.person()
    org = seed.org(members={expert: "owner"})
    return seed.case(org, expert)


class Model:
    """Answers each send with what `answer` returns (or raises), and counts the sends."""

    def __init__(self, endpoint: str, answer: Callable[[], Awaitable[ModelResponse]]) -> None:
        self.endpoint = endpoint
        self.answer = answer
        self.sent = 0

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        self.sent += 1
        return await self.answer()


def spend(admin: psycopg.Connection, case: uuid.UUID) -> None:
    """Another call of this case is recorded and takes it past its allowance."""
    admin.execute(
        "insert into app.ai_calls (case_id, task_id, model_id, region, prompt_version, input_tokens, output_tokens,"
        " outcome) values (%s, 'T-other', 'zz', 'zz', '1', %s, 0, 'ok')",
        (case, OVER),
    )
    admin.commit()


def outcomes(admin: psycopg.Connection, case: uuid.UUID) -> list[str]:
    rows = admin.execute("select outcome from app.ai_calls where case_id = %s and task_id = 'T-x'", (case,))
    return [r[0] for r in rows.fetchall()]


def slots_in_flight(admin: psycopg.Connection, job: uuid.UUID) -> int:
    row = admin.execute("select count(*) from app.ai_request_slots where job_id = %s and in_flight", (job,)).fetchone()
    assert row is not None
    return int(row[0])


async def ask(kit: AiKit, database: Database, case: uuid.UUID, job: uuid.UUID) -> object:
    return await kit.run_detached(database, case, TASK, pack=PACK, text="t", job_id=job)


async def test_no_call_waiting_for_a_slot_is_sent_once_the_guard_has_tripped(
    worker_db: Database, admin: psycopg.Connection, seed: Seed, case: uuid.UUID
) -> None:
    job = seed.job(case)
    admin.commit()
    finish = asyncio.Event()

    async def answer() -> ModelResponse:
        await finish.wait()
        return response(GOOD, input_tokens=OVER)

    settings = cell(BEDROCK_CONCURRENCY="2", BEDROCK_RPM_LIMIT="1000")
    model = Model(settings.bedrock_endpoint, answer)
    kit = AiKit(settings, model, slot_poll_seconds=0.02)  # type: ignore[arg-type]
    held_when_recorded: list[int] = []

    def recorded(_event: UsageEvent) -> None:
        held_when_recorded.append(slots_in_flight(admin, job))

    kit.usage_hooks.append(recorded)
    calls = [asyncio.create_task(ask(kit, worker_db, case, job)) for _ in range(6)]
    async with asyncio.timeout(20):
        while model.sent < 2:
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.2)  # the other four are polling for a slot
        assert model.sent == 2
        finish.set()
        results = await asyncio.gather(*calls, return_exceptions=True)

    assert model.sent == 2
    assert [r for r in results if isinstance(r, dict)] == [GOOD, GOOD]
    refused = [r for r in results if not isinstance(r, dict)]
    assert [(type(r), getattr(r, "reason", r)) for r in refused] == [(ProcessingPaused, "cost_guard")] * 4
    assert outcomes(admin, case) == ["ok", "ok"]  # a refused call records nothing
    assert held_when_recorded[0] == 2  # the slot is still held while the answer is recorded
    assert slots_in_flight(admin, job) == 0


@pytest.mark.parametrize("detached", [True, False], ids=["run_detached", "run"])
async def test_a_second_ask_is_not_sent_once_the_first_answer_has_used_the_allowance(
    worker_db: Database, admin: psycopg.Connection, seed: Seed, case: uuid.UUID, detached: bool
) -> None:
    job = seed.job(case)
    admin.commit()

    async def answer() -> ModelResponse:
        return response({"wrong": 1}, input_tokens=OVER)

    settings = cell()
    model = Model(settings.bedrock_endpoint, answer)
    kit = AiKit(settings, model)  # type: ignore[arg-type]
    with pytest.raises(ProcessingPaused) as paused:
        if detached:
            await ask(kit, worker_db, case, job)
        else:
            async with worker_db.job(case) as conn:
                await kit.run(conn, TASK, pack=PACK, text="t", case_id=case)
    assert paused.value.reason == "cost_guard"
    assert model.sent == 1
    assert slots_in_flight(admin, job) == 0
    if detached:  # `run` rolls back with its caller's transaction
        assert outcomes(admin, case) == ["invalid_output"]


@pytest.mark.parametrize("failure", [ServiceBusy, ModelUnavailable], ids=["direct retry", "fallback"])
async def test_no_resend_or_fallback_once_the_guard_has_tripped(
    worker_db: Database, admin: psycopg.Connection, seed: Seed, case: uuid.UUID, failure: type[Exception]
) -> None:
    job = seed.job(case)
    admin.commit()
    settings = cell(AI_PRIMARY_PROVIDER="anthropic", ANTHROPIC_API_KEY="sk-ant-test-not-real")

    async def fail() -> ModelResponse:
        spend(admin, case)
        raise failure()

    async def good() -> ModelResponse:
        return response(GOOD)

    async def no_wait(_seconds: float) -> None:
        return None

    direct = Model(settings.anthropic_endpoint, fail)
    bedrock = Model(settings.bedrock_endpoint, good)
    kit = AiKit(settings, bedrock, direct=direct, sleep=no_wait)  # type: ignore[arg-type]
    with pytest.raises(ProcessingPaused) as paused:
        await ask(kit, worker_db, case, job)
    assert paused.value.reason == "cost_guard"
    assert (direct.sent, bedrock.sent) == (1, 0)
    assert slots_in_flight(admin, job) == 0
