"""Storing the page matches of a court bundle costs one network turn, however many pages the expert's bundle has.

`match_trial_bundle` stores one concordance row per numbered page. The rows, the order they are stored in, the page left
for the expert when two are given one trial page, and the refusal of a real clash stay as they were with one statement
sent and answered per page. Turns are counted by the byte proxy of the database round-trip tests, which sits between
the worker's own connection and Postgres.
"""

# ruff: noqa: F811 - pytest fixtures imported from other test files are used as arguments
from __future__ import annotations

import dataclasses
import uuid
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from typing import Any

import psycopg
import pytest
from psycopg.errors import UniqueViolation

from app.core.db import Database
from app.core.jobs import JobContext
from app.core.storage import CaseFileStorage
from app.features.trial import jobs
from app.features.trial.common import sha256, trial_path
from app.features.trial.matching import Match, OurPage, match_pages
from app.features.trial.ports import RecordedChanges
from app.features.trial.services import TrialServices, configure
from tests.fixtures.trial.fixtures import aconn, combo, reads, storage, world  # noqa: F401
from tests.fixtures.trial.world import CRYPTO, PAGE_NOS, REMOVED, RESCANNED, Reads, World, trial_bundle
from tests.repository.test_foundation_db_round_trips import Turns, counted, measure  # noqa: F401

pytestmark = pytest.mark.anyio

ROWS = (
    "select page_id, page_no, trial_page_no, score, method, confirmed from app.concordance"
    " where court_bundle_id = %s order by cmin::text::bigint"  # the order the rows were stored in
)


@pytest.fixture
def api_dsn(worker_dsn: str) -> str:
    """The proxy (`counted`) carries the worker's connection here: this file calls no route."""
    return worker_dsn


@pytest.fixture
async def worker(counted: tuple[Callable[..., Database], Turns]) -> AsyncIterator[Database]:
    database = counted[0](max_size=1)
    await database.open()
    yield database


@pytest.fixture
def turns(counted: tuple[Callable[..., Database], Turns]) -> Turns:
    return counted[1]


@pytest.fixture(autouse=True)
def trial_services(storage: CaseFileStorage, reads: Reads) -> Iterator[None]:
    configure(TrialServices(crypto=CRYPTO, storage=storage, reads=reads, changes=RecordedChanges()))
    yield
    configure(None)


class Bundles:
    """Court bundles waiting to be matched, and the job that matches one."""

    def __init__(self, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, storage: CaseFileStorage) -> None:
        self.admin, self.aconn, self.storage = admin, aconn, storage

    async def add(self, w: World, pdf: bytes) -> Waiting:
        """The case's current court bundle, in place of any earlier one."""
        self.admin.execute("update app.court_bundles set status = 'superseded' where case_id = %s", (w.case,))
        bundle, job = uuid.uuid4(), uuid.uuid4()
        path = trial_path(w.case, "bundles", f"{bundle}.pdf")
        await self.storage.put(path, await CRYPTO.encrypt(self.aconn, w.case, pdf, purpose=path))
        self.admin.execute(
            "insert into app.jobs (id, case_id, kind) values (%s, %s, 'match_trial_bundle')", (job, w.case)
        )
        self.admin.execute(
            "insert into app.court_bundles (id, case_id, status, storage_path, sha256, job_id)"
            " values (%s, %s, 'matching', %s, %s, %s)",
            (bundle, w.case, path, sha256(pdf), job),
        )
        return Waiting(bundle, job, w.case)

    def rows(self, bundle: uuid.UUID) -> list[tuple[Any, ...]]:
        return [(*r[:3], round(r[3], 4), *r[4:]) for r in self.admin.execute(ROWS, (bundle,)).fetchall()]

    def status(self, bundle: uuid.UUID) -> tuple[Any, ...] | None:
        return self.admin.execute(
            "select b.status, b.page_count, (select count(*) from app.job_steps s where s.job_id = b.job_id)"
            " from app.court_bundles b where b.id = %s",
            (bundle,),
        ).fetchone()


@dataclasses.dataclass(frozen=True)
class Waiting:
    bundle: uuid.UUID
    job: uuid.UUID
    case: uuid.UUID

    async def run(self, database: Database) -> None:
        await jobs.match_trial_bundle(JobContext(database, self.job, self.case, "match_trial_bundle", 1))


@pytest.fixture
def bundles(admin: psycopg.Connection, aconn: psycopg.AsyncConnection, storage: CaseFileStorage) -> Bundles:
    return Bundles(admin, aconn, storage)


@pytest.fixture
def only(monkeypatch: pytest.MonkeyPatch) -> Callable[[int], None]:
    """Pretend the expert's bundle has only its first `n` pages (all are read, so nothing else changes)."""
    everything = jobs.our_pages

    def use(n: int) -> None:
        async def first(*args: Any) -> list[OurPage]:
            return (await everything(*args))[:n]

        monkeypatch.setattr(jobs, "our_pages", first)

    return use


async def test_storing_the_matches_takes_one_turn_whatever_the_number_of_pages(
    worker: Database, turns: Turns, world: World, bundles: Bundles, only: Callable[[int], None]
) -> None:
    pdf, _ = trial_bundle()

    async def cost(pages: int) -> int:
        only(pages)
        job = await bundles.add(world, pdf)
        spent = await measure(turns, lambda: job.run(worker))
        assert len(bundles.rows(job.bundle)) == pages
        assert bundles.status(job.bundle) == ("matched", 37, 1)
        return spent

    await cost(1)  # the first job also opens what later ones reuse
    none = await cost(0)
    assert {n: await cost(n) - none for n in (5, 31)} == {5: 1, 31: 1}  # it was one turn a page


async def test_the_rows_and_their_order_are_the_matches_in_page_order(
    worker: Database, world: World, bundles: Bundles, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[list[Match]] = []

    def two_claims(ours: Sequence[OurPage], theirs: Sequence[str]) -> list[Match]:
        """The real matches, but the first page is also given the second one's trial page, less surely."""
        out = match_pages(ours, theirs)
        out[0] = dataclasses.replace(out[0], trial_page_no=out[1].trial_page_no, score=0.7, confirmed=False)
        seen.append(out)
        return out

    monkeypatch.setattr(jobs, "match_pages", two_claims)
    pdf, where = trial_bundle()
    job = await bundles.add(world, pdf)
    await job.run(worker)
    rows, [matches] = bundles.rows(job.bundle), seen
    assert [r[1] for r in rows] == PAGE_NOS
    left = (matches[0].key, PAGE_NOS[0], None, 0, "none", False)  # the weaker claim: for the expert to place
    assert rows == [
        left,
        *(
            (m.key, no, m.trial_page_no, m.score, m.method, m.confirmed)
            for m, no in list(zip(matches, PAGE_NOS, strict=True))[1:]
        ),
    ]
    assert {r[1]: r[2] for r in rows[1:]} == {n: where.get(n) for n in PAGE_NOS[1:]}
    assert [r[1] for r in rows if r[2] is None] == [PAGE_NOS[0], *REMOVED]
    assert [r[1] for r in rows if r[2] is not None and not r[5]] == RESCANNED

    await job.run(worker)  # the step is done: a second run changes nothing
    assert bundles.rows(job.bundle) == rows


def put(admin: psycopg.Connection, job: Waiting, page_no: int, trial_page_no: int) -> None:
    """A row already there for one page, holding a trial page number."""
    done = admin.execute(
        "insert into app.concordance (case_id, court_bundle_id, page_id, page_no, trial_page_no, score, method,"
        " confirmed) select %s, %s, p.id, p.bundle_page_no, %s, 1, 'expert', true from app.pages p"
        " join app.cases c on c.bundle_id = p.bundle_id where c.id = %s and p.bundle_page_no = %s",
        (job.case, job.bundle, trial_page_no, job.case, page_no),
    )
    assert done.rowcount == 1


async def test_a_page_that_already_has_a_row_keeps_it(
    worker: Database, world: World, bundles: Bundles, admin: psycopg.Connection
) -> None:
    pdf, where = trial_bundle()
    job = await bundles.add(world, pdf)
    put(admin, job, RESCANNED[0], where[RESCANNED[0]])
    await job.run(worker)
    rows = {r[1]: r[2:] for r in bundles.rows(job.bundle)}
    assert sorted(rows) == PAGE_NOS
    assert rows[RESCANNED[0]] == (where[RESCANNED[0]], 1, "expert", True)


async def test_a_trial_page_another_row_holds_is_still_refused_and_nothing_is_stored(
    worker: Database, world: World, bundles: Bundles, admin: psycopg.Connection
) -> None:
    pdf, where = trial_bundle()
    job = await bundles.add(world, pdf)
    put(admin, job, REMOVED[0], where[118])  # page 118 comes half-way through the list
    before = bundles.rows(job.bundle)
    with pytest.raises(UniqueViolation) as refused:
        await job.run(worker)
    assert refused.value.diag.constraint_name == "concordance_trial_page"
    assert bundles.rows(job.bundle) == before and len(before) == 1
    assert bundles.status(job.bundle) == ("matching", None, 0)

    admin.execute("delete from app.concordance where court_bundle_id = %s", (job.bundle,))
    await job.run(worker)  # the same connection works, and the job can run again
    assert len(bundles.rows(job.bundle)) == len(PAGE_NOS)
    assert bundles.status(job.bundle) == ("matched", 37, 1)
