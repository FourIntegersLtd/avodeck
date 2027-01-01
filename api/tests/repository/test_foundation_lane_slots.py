"""One lane's quota, shared by every worker process (migration 0094, decision 0049)."""

from __future__ import annotations

import asyncio
import contextlib
import io
import random
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from PIL import Image

from app.core.ai import lane_slots, mask
from app.core.ai.bedrock import ServiceBusy
from app.core.ai.bedrock_live import _params as bedrock_params
from app.core.ai.kit import AiKit, AiTask
from app.core.ai.lane_quota import LaneQuota, LaneRequestTooLarge
from app.core.ai.ocr import OcrWord
from app.core.config import LaneConfig
from app.core.db import Database
from app.core.errors import ProcessingPaused
from app.core.packs import MergedPack, default_library
from tests.support.ai import NAME, ScriptedBedrock, cell, response
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

T0 = datetime(2030, 1, 1, tzinfo=UTC)


def lane(**changes: Any) -> LaneConfig:
    values: dict[str, Any] = {
        "lane": 1,
        "model_id": "anthropic.claude-lane1-test-v1:0",
        "output_burndown": 10,
        "input_tpm": 1_000_000,
        "rpm": 100,
        "concurrency": 10,
        "burst": 100,
        "max_tokens_batch": 1,
        "max_tokens_sweep": 1,
        "max_tokens_retry": 1,
        "max_reservation": 100_000,
        "max_in_flight": 500_000,
    }
    values.update(changes)
    return LaneConfig(**values)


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
    return seed.case(org, expert, packs=LAUNCH.case_row())


@pytest.fixture(autouse=True)
def empty_lanes(admin: psycopg.Connection) -> None:
    admin.execute("delete from app.ai_request_slots where provider like 'lane%'")


async def ask(
    db: Database,
    case_id: uuid.UUID,
    job_id: uuid.UUID,
    config: LaneConfig,
    input_tokens: int = 50,
    max_tokens: int = 50,
    at: float | None = 0.0,
) -> tuple[uuid.UUID | None, str | None, float | None]:
    """One poll of a fresh waiting call: the slot if admitted, else why not (its waiting row is dropped)."""
    now = None if at is None else T0 + timedelta(seconds=at)
    async with db.job(case_id) as conn:
        slot = await lane_slots.queue(conn, job_id, "lane1", now=now)
        answer = await lane_slots.admit(conn, slot, config, input_tokens, max_tokens, now=now)
        if not answer.granted:
            await lane_slots.discard(conn, slot)
            return None, answer.reason, answer.wait_seconds
        return slot, None, 0.0


async def close(db: Database, case_id: uuid.UUID, slot: uuid.UUID, spent_in: int, spent_out: int, at: float) -> None:
    async with db.job(case_id) as conn:
        await lane_slots.close(conn, slot, spent_in, spent_out, now=T0 + timedelta(seconds=at))


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"input_tpm": 150}, "tpm"),
        ({"tokens_per_day": 150}, "tokens_per_day"),
        ({"rpm": 1}, "rpm"),
        ({"concurrency": 1}, "concurrency"),
        ({"burst": 1}, "burst"),
        ({"max_in_flight": 150}, "in_flight"),
    ],
)
async def test_two_connections_asking_at_once_never_pass_a_limit(
    worker_db: Database, seed: Seed, case: uuid.UUID, changes: dict[str, Any], reason: str
) -> None:
    jobs = [seed.job(case) for _ in range(6)]
    config = lane(**changes)

    async def poll(job_id: uuid.UUID) -> tuple[uuid.UUID | None, str | None]:
        async with worker_db.job(case) as conn:
            slot = await lane_slots.queue(conn, job_id, "lane1", now=T0)
        for _ in range(500):
            async with worker_db.job(case) as conn:
                answer = await lane_slots.admit(conn, slot, config, 50, 51, now=T0)
                if answer.reason not in (None, "queue"):
                    await lane_slots.discard(conn, slot)  # so the jobs behind it get their own answer
            if answer.reason != "queue":
                break
            await asyncio.sleep(0.01)
        return (slot if answer.granted else None), answer.reason

    found = await asyncio.gather(*(poll(j) for j in jobs))
    assert sum(1 for slot, _ in found if slot) == 1, found
    assert reason in {r for _, r in found}


async def test_settle_release_and_window(worker_db: Database, seed: Seed, case: uuid.UUID) -> None:
    job = seed.job(case)
    config = lane(input_tpm=20_000)
    slot, _, _ = await ask(worker_db, case, job, config, 7_500, 12_000)
    assert slot is not None
    assert (await ask(worker_db, case, job, config, 7_500, 12_000, at=1))[1] == "tpm"
    await close(worker_db, case, slot, 0, 0, at=1)  # released: the tokens come back
    slot, _, _ = await ask(worker_db, case, job, config, 7_500, 12_000, at=2)
    assert slot is not None
    await close(worker_db, case, slot, 7_500, 55_000, at=10)  # settled over the limit
    refused = await ask(worker_db, case, job, config, 1, 1, at=20)
    assert refused[1] == "tpm" and refused[2] == pytest.approx(50.0)
    assert (await ask(worker_db, case, job, config, 1, 1, at=70))[0] is not None


async def test_a_crashed_workers_reservation_expires(worker_db: Database, seed: Seed, case: uuid.UUID) -> None:
    job = seed.job(case)
    config = lane(concurrency=1, max_in_flight=100, input_tpm=100)
    assert (await ask(worker_db, case, job, config))[0] is not None
    assert (await ask(worker_db, case, job, config, at=599))[0] is None
    assert (await ask(worker_db, case, job, config, at=601))[0] is not None


async def test_the_job_granted_longest_ago_goes_first(
    worker_db: Database, admin: psycopg.Connection, seed: Seed, case: uuid.UUID
) -> None:
    first, second = seed.job(case), seed.job(case)
    config = lane()
    assert (await ask(worker_db, case, first, config))[0] is not None
    async with worker_db.job(case) as conn:
        mine = await lane_slots.queue(conn, first, "lane1", now=T0)
        theirs = await lane_slots.queue(conn, second, "lane1", now=T0)
        assert (await lane_slots.admit(conn, mine, config, 1, 1, now=T0)).reason == "queue"
        assert (await lane_slots.admit(conn, theirs, config, 1, 1, now=T0)).granted
        assert (await lane_slots.admit(conn, mine, config, 1, 1, now=T0)).granted


async def test_a_waiting_row_nobody_polls_blocks_no_one(worker_db: Database, seed: Seed, case: uuid.UUID) -> None:
    dead, alive = seed.job(case), seed.job(case)
    async with worker_db.job(case) as conn:
        await lane_slots.queue(conn, dead, "lane1", now=T0)
    assert (await ask(worker_db, case, alive, lane(), at=120))[0] is not None


async def test_another_cases_job_cannot_admit_my_waiting_call(worker_db: Database, seed: Seed) -> None:
    expert = seed.person()
    org = seed.org(members={expert: "owner"})
    mine, other = seed.case(org, expert), seed.case(org, expert)
    async with worker_db.job(mine) as conn:
        slot = await lane_slots.queue(conn, seed.job(mine), "lane1")
    with pytest.raises(psycopg.Error):
        async with worker_db.job(other) as conn:
            await lane_slots.admit(conn, slot, lane(), 1, 1)


@pytest.mark.parametrize("split", [False, True])
async def test_sql_and_lane_quota_agree_on_a_seeded_sequence(
    worker_db: Database, seed: Seed, case: uuid.UUID, split: bool
) -> None:
    job = seed.job(case)
    config = lane(
        input_tpm=6_000,
        output_tpm=4_800 if split else None,
        tokens_per_day=40_000,
        rpm=6,
        concurrency=3,
        burst=2,
        max_reservation=2_000,
        max_in_flight=4_000,
    )
    quota = LaneQuota(config)
    rng = random.Random(49)
    now = 0.0
    live: list[tuple[Any, uuid.UUID]] = []
    reasons: set[str | None] = set()
    for _ in range(400):
        now += rng.choice((0.0, 0.25, 1.0, 7.0))
        act = rng.random()
        if act < 0.6:
            asked = (rng.randint(1, 600), rng.randint(1, 600))
            mine = quota.admit(*asked, now)
            slot, reason, wait = await ask(worker_db, case, job, config, *asked, at=now)
            assert (mine.reservation is None, mine.reason) == (slot is None, reason), (now, asked)
            assert mine.wait_seconds == pytest.approx(wait), (now, asked, reason)
            reasons.add(reason)
            if mine.reservation is not None:
                assert slot is not None
                live.append((mine.reservation, slot))
        elif live:
            reservation, slot = live.pop(rng.randrange(len(live)))
            if act < 0.85:
                out = rng.randint(0, reservation.max_tokens)
                quota.settle(reservation, input_tokens=reservation.input_tokens, output_tokens=out, now=now)
                await close(worker_db, case, slot, reservation.input_tokens, out * 10, at=now)
            elif act < 0.92:
                quota.charge(reservation, now)
                await close(worker_db, case, slot, reservation.input_tokens, reservation.max_tokens, at=now)
            else:
                quota.release(reservation)
                await close(worker_db, case, slot, 0, 0, at=now)
    assert {"tpm", "rpm", "burst", "concurrency", "tokens_per_day"} <= reasons


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"input_tpm": 99}, "tpm"),
        ({"input_tpm": 49, "output_tpm": 100}, "tpm"),
        ({"input_tpm": 100, "output_tpm": 49}, "tpm"),
        ({"tokens_per_day": 99}, "tokens_per_day"),
        ({"max_reservation": 99}, "reservation"),
        ({"max_in_flight": 99}, "in_flight"),
    ],
)
async def test_sql_and_lane_quota_agree_on_a_call_that_can_never_fit(
    worker_db: Database, seed: Seed, case: uuid.UUID, changes: dict[str, Any], reason: str
) -> None:
    config = lane(**changes)
    mine = LaneQuota(config).admit(50, 50, 0.0)
    assert (mine.reservation, mine.reason, mine.wait_seconds) == (None, reason, None)
    assert await ask(worker_db, case, seed.job(case), config, 50, 50) == (None, reason, None)


# --- through the kit ----------------------------------------------------------------------------------------------

SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False}
NEEDED = {
    "INPUT_TPM": "1000000",
    "RPM": "100",
    "CONCURRENCY": "10",
    "BURST": "100",
    "MAX_TOKENS_BATCH": "1000",
    "MAX_TOKENS_SWEEP": "1000",
    "MAX_TOKENS_RETRY": "1000",
    "MAX_RESERVATION": "100000",
    "MAX_IN_FLIGHT": "500000",
}


def env(*numbers: int, **extra: str) -> dict[str, str]:
    values = {"PIPELINE_LANES": "1", **extra}
    for n in numbers:
        values[f"BEDROCK_LANE{n}_MODEL_ID"] = f"anthropic.claude-lane{n}-test-v1:0"
        values.update({f"BEDROCK_LANE{n}_{k}": v for k, v in NEEDED.items() if f"BEDROCK_LANE{n}_{k}" not in extra})
    return values


def task(model: str, max_tokens: int = 1000) -> AiTask:
    return AiTask(
        task_id="T-lane", prompt_version="1", model=model, system="Point.", schema=SCHEMA, max_tokens=max_tokens
    )


@pytest.fixture
def pack() -> MergedPack:
    return default_library().combine(*LAUNCH.codes)


async def no_sleep(_seconds: float) -> None:
    return None


def rows(admin: psycopg.Connection, provider: str = "lane1") -> list[tuple[Any, ...]]:
    return admin.execute(
        "select input_tokens, max_tokens, spent_input, spent_output, in_flight from app.ai_request_slots"
        " where provider = %s order by granted_at",
        (provider,),
    ).fetchall()


async def test_a_lane_call_reserves_settles_and_is_recorded(
    worker_db: Database, admin: psycopg.Connection, seed: Seed, case: uuid.UUID, pack: MergedPack
) -> None:
    model = ScriptedBedrock([response({}, 120, 8)])
    kit = AiKit(cell(**env(1)), model, sleep=no_sleep)
    await kit.run_detached(
        worker_db, case, task("lane1"), pack=pack, text=f"{NAME} seen.", names=[NAME], job_id=seed.job(case)
    )
    [sent] = model.requests
    assert sent.model_id == "anthropic.claude-lane1-test-v1:0"
    assert NAME not in sent.text and sent.thinking == "off"
    [(estimate, max_tokens, spent_in, spent_out, in_flight)] = rows(admin)
    assert estimate > len(sent.text) // 4 and max_tokens == 1000
    assert (spent_in, spent_out, in_flight) == (120, 80, False)
    assert admin.execute(
        "select task_id, model_id, input_tokens, output_tokens from app.ai_calls where case_id = %s", (case,)
    ).fetchall() == [("T-lane", "anthropic.claude-lane1-test-v1:0", 120, 8)]


async def test_lane_3_sends_its_picture_with_pinned_thinking(
    worker_db: Database, admin: psycopg.Connection, seed: Seed, case: uuid.UUID, pack: MergedPack
) -> None:
    out = io.BytesIO()
    Image.new("RGB", (600, 300), "white").save(out, format="PNG")
    word = OcrWord("p1w1", "clear", (0.1, 0.5, 0.6, 0.5, 0.6, 0.7, 0.1, 0.7), 0.95)
    picture = mask.mask_page(out.getvalue(), [word], (4.0, 2.0), [])
    model = ScriptedBedrock([response({}, 300, 5)])
    kit = AiKit(cell(**env(3, BEDROCK_LANE3_THINKING="low")), model, sleep=no_sleep)
    await kit.run_image_detached(worker_db, case, task("lane3"), picture, pack=pack, job_id=seed.job(case))
    [sent] = model.requests
    assert sent.image is picture and sent.image_sha256 == picture.sha256 and sent.thinking == "low"
    [row] = rows(admin, "lane3")
    assert row[0] >= 600 * 300 // 750


async def test_a_call_that_can_never_fit_fails_at_once(
    worker_db: Database, admin: psycopg.Connection, seed: Seed, case: uuid.UUID, pack: MergedPack
) -> None:
    model = ScriptedBedrock([response({})])
    kit = AiKit(cell(**env(1, BEDROCK_LANE1_MAX_RESERVATION="1001")), model, sleep=no_sleep)
    with pytest.raises(LaneRequestTooLarge, match="reservation"):
        await kit.run_detached(worker_db, case, task("lane1"), pack=pack, text="x" * 100, job_id=seed.job(case))
    assert model.requests == [] and rows(admin) == []


async def test_a_failed_call_releases_and_a_timed_out_call_stays_charged(
    worker_db: Database, admin: psycopg.Connection, seed: Seed, case: uuid.UUID, pack: MergedPack
) -> None:
    slow = ServiceBusy()
    slow.timed_out = True
    model = ScriptedBedrock([ServiceBusy(), slow])
    kit = AiKit(cell(**env(1)), model, sleep=no_sleep, retries=1)
    with pytest.raises(ProcessingPaused):
        await kit.run_detached(worker_db, case, task("lane1"), pack=pack, text="x", job_id=seed.job(case))
    (released, charged) = rows(admin)
    assert released[2:] == (0, 0, False)
    assert charged[2:] == (charged[0], 1000, False)


async def test_a_direct_lane_call_takes_the_direct_providers_slot(
    worker_db: Database, admin: psycopg.Connection, seed: Seed, case: uuid.UUID, pack: MergedPack
) -> None:
    answer = replace(response({}), model_id="claude-sonnet-4-6")  # the live direct client names its model
    direct = ScriptedBedrock([answer], endpoint="https://api.anthropic.com")
    fallback = ScriptedBedrock([response({})])
    settings = cell(**env(2, AI_PRIMARY_PROVIDER="anthropic", ANTHROPIC_API_KEY="k"))
    job = seed.job(case)
    await AiKit(settings, fallback, direct=direct, sleep=no_sleep).run_detached(
        worker_db, case, task("lane2"), pack=pack, text="x", job_id=job
    )
    assert [r.model_id for r in direct.requests] == ["claude-sonnet-4-6"] and fallback.requests == []
    assert admin.execute("select provider from app.ai_request_slots where job_id = %s", (job,)).fetchall() == [
        ("anthropic",)
    ]
    assert admin.execute("select region from app.ai_calls where case_id = %s", (case,)).fetchall() == [
        ("anthropic-direct",)
    ]


async def test_a_cancelled_wait_leaves_no_waiting_row(
    worker_db: Database, admin: psycopg.Connection, seed: Seed, case: uuid.UUID, pack: MergedPack
) -> None:
    async def stop(_seconds: float) -> None:
        raise asyncio.CancelledError()

    config = env(1, BEDROCK_LANE1_RPM="1")
    model = ScriptedBedrock([response({})])
    kit = AiKit(cell(**config), model, sleep=stop)
    job = seed.job(case)
    await kit.run_detached(worker_db, case, task("lane1"), pack=pack, text="x", job_id=job)
    with pytest.raises(asyncio.CancelledError):
        await kit.run_detached(worker_db, case, task("lane1"), pack=pack, text="x", job_id=job)
    assert len(rows(admin)) == 1


class StopsAfter:
    """A database whose `n`th transaction commits and is then cancelled, as a worker stopping at that moment is."""

    def __init__(self, database: Database, n: int) -> None:
        self._database, self._left = database, n

    @contextlib.asynccontextmanager
    async def job(self, case_id: uuid.UUID) -> AsyncIterator[Any]:
        async with self._database.job(case_id) as conn:
            yield conn
        self._left -= 1
        if self._left == 0:
            raise asyncio.CancelledError()


async def test_a_call_cancelled_as_it_is_granted_gives_its_reservation_back(
    worker_db: Database, admin: psycopg.Connection, seed: Seed, case: uuid.UUID, pack: MergedPack
) -> None:
    model = ScriptedBedrock([response({})])
    stopping: Any = StopsAfter(worker_db, 3)  # the cost check, the waiting row, then the grant
    with pytest.raises(asyncio.CancelledError):
        await AiKit(cell(**env(1)), model, sleep=no_sleep).run_detached(
            stopping, case, task("lane1"), pack=pack, text="x", job_id=seed.job(case)
        )
    assert model.requests == []
    [row] = rows(admin)
    assert row[2:] == (0, 0, False)


@pytest.mark.parametrize("thinking", ["off", "low"])
async def test_a_lane_call_sends_bedrock_no_temperature(
    worker_db: Database, seed: Seed, case: uuid.UUID, pack: MergedPack, thinking: str
) -> None:
    """Haiku 5.5 refuses any temperature but 1 with a 400, thinking or not."""
    model = ScriptedBedrock([response({})])
    kit = AiKit(cell(**env(1, BEDROCK_LANE1_THINKING=thinking)), model, sleep=no_sleep)
    await kit.run_detached(worker_db, case, task("lane1"), pack=pack, text="x", job_id=seed.job(case))
    assert bedrock_params(model.requests[0])["inferenceConfig"] == {"maxTokens": 1000}


async def test_every_resend_of_an_ordinary_call_takes_its_own_slot(
    worker_db: Database, admin: psycopg.Connection, seed: Seed, case: uuid.UUID, pack: MergedPack
) -> None:
    job = seed.job(case)
    kit = AiKit(cell(), ScriptedBedrock([ServiceBusy(), ServiceBusy()]), sleep=no_sleep, retries=1)
    with pytest.raises(ProcessingPaused):
        await kit.run_detached(worker_db, case, task("sonnet"), pack=pack, text="x", job_id=job)
    assert (
        admin.execute("select provider, in_flight from app.ai_request_slots where job_id = %s", (job,)).fetchall()
        == [("bedrock", False)] * 2
    )
