"""Random sequences of what can happen to pages that are copies of one another, reconciled after each step. The
oracle here is its own: it keeps the pages, halves, copies, held pages and reads itself, and takes only the transfer
rows from the database. Made-up words. `REVIEW_SEEDS` sets how many sequences run and
`REVIEW_FIRST_SEED` where they start."""

from __future__ import annotations

import os
import random
import time
import uuid
from dataclasses import dataclass, field

import psycopg
import pytest

from app.core.contracts.review_obligations import open_obligations
from tests.repository.test_pipeline_page_versions_support import World, make_world
from tests.repository.test_pipeline_review_obligations import (
    confirm_copy_again,
    copies,
    cut,
    owe,
    reconcile,
    undo_copy,
)
from tests.support.review_rows import add_read, set_quarantine
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

SEEDS = int(os.environ.get("REVIEW_SEEDS", "19"))
FIRST = int(os.environ.get("REVIEW_FIRST_SEED", "31"))
STEPS = 16
OPERATIONS = ["copy"] * 4 + ["split"] * 3 + ["quarantine"] * 4 + ["undo", "picture", "restore", "read"]


@dataclass
class Model:
    """What is true of the pages, kept by the test."""

    pages: list[uuid.UUID]
    versions: dict[uuid.UUID, uuid.UUID]
    duties: dict[str, uuid.UUID]  # label -> the first obligation
    copy_of: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    halves: dict[uuid.UUID, list[uuid.UUID]] = field(default_factory=dict)
    parent: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    held: set[uuid.UUID] = field(default_factory=set)
    read: set[uuid.UUID] = field(default_factory=set)
    met: set[str] = field(default_factory=set)
    log: list[str] = field(default_factory=list)

    def leaves(self, page: uuid.UUID) -> list[uuid.UUID]:
        if page not in self.halves:
            return [page]
        return [leaf for half in self.halves[page] for leaf in self.leaves(half)]

    def readable(self) -> list[uuid.UUID]:
        return [p for root in self.pages for p in self.leaves(root) if p not in self.held]

    def name(self, page: uuid.UUID) -> str:
        if page in self.parent:
            up = self.parent[page]
            return f"{self.name(up)}h{self.halves[up].index(page)}"
        return f"p{self.pages.index(page)}"

    def content(self, carried: set[uuid.UUID]) -> set[uuid.UUID]:
        """The leaves with the words of a duty: the pages it was moved to, and what is confirmed a copy of them."""
        found = {leaf for page in carried for leaf in self.leaves(page)}
        while True:
            more = set()
            for copy, original in self.copy_of.items():
                if found & set(self.leaves(original)) or original in {self.parent.get(p) for p in found}:
                    more |= set(self.leaves(copy)) - found
            if not more:
                return found
            found |= more


def carried_pages(w: World, first: uuid.UUID) -> set[uuid.UUID]:
    rows = w.rows(
        "with recursive g(id) as (select %s::uuid union select t.to_obligation_id from"
        " app.page_review_obligation_transfers t join g on g.id = t.from_obligation_id)"
        " select distinct o.page_id from app.page_review_obligations o join g on g.id = o.id",
        first,
    )
    return {uuid.UUID(str(r[0])) for r in rows}


def written(w: World) -> list[tuple[object, ...]]:
    return w.rows(
        "select (select count(*) from app.page_review_obligations where case_id = %s),"
        " (select count(*) from app.page_review_obligation_transfers where case_id = %s),"
        " (select count(*) from app.page_review_dispositions where case_id = %s)",
        w.case_id,
        w.case_id,
        w.case_id,
    )


async def listed(w: World) -> list[tuple[uuid.UUID, str]]:
    async with w.job() as conn:
        return sorted((o.page_id, o.label_key) for o in await open_obligations(conn, w.case_id))


async def step(w: World, m: Model, r: random.Random, number: list[int]) -> None:
    operation = r.choice(OPERATIONS)
    readable = m.readable()
    if operation == "copy":
        # onto one of the first two pages or their halves, so that chains and shared originals come up
        targets = [p for p in readable if m.parent.get(p, p) in m.pages[:2]]
        pool = [p for p in readable if p not in m.copy_of.values()]
        if not pool or not targets:
            return
        copy, original = r.choice(pool), r.choice(targets)
        if copy == original or original in m.copy_of:
            return
        confirm_copy_again(w, copy, original)
        m.copy_of[copy] = original
        m.log.append(f"copy {m.name(copy)}->{m.name(original)}")
    elif operation == "undo" and m.copy_of:
        copy = r.choice(sorted(m.copy_of, key=m.name))
        undo_copy(w, copy)
        del m.copy_of[copy]
        m.log.append(f"undo {m.name(copy)}")
    elif operation == "split":
        pool = [p for p in readable if p in m.pages]
        if not pool:
            return
        page = r.choice(pool)
        halves, versions = await cut(w, page, number[0])
        number[0] += 2
        m.halves[page] = halves
        m.parent.update({h: page for h in halves})
        m.versions.update(zip(halves, versions, strict=True))
        m.log.append(f"split {m.name(page)}")
    elif operation == "picture" and readable:
        page = r.choice(readable)
        number[1] += 1
        m.versions[page] = await w.version(page, f"straighten:{number[1]}", f"v{number[1]}")
        m.log.append(f"picture {m.name(page)}")
    elif operation == "quarantine" and readable:
        page = r.choice(readable)
        set_quarantine(w.admin, page)
        m.held.add(page)
        m.log.append(f"quarantine {m.name(page)}")
    elif operation == "restore" and m.held:
        page = r.choice(sorted(m.held, key=m.name))
        set_quarantine(w.admin, page, False)
        m.held.discard(page)
        m.log.append(f"restore {m.name(page)}")
    elif operation == "read" and readable:
        page = r.choice(readable)
        add_read(w.admin, w.case_id, page, w.expert, m.versions[page])
        m.read.add(page)
        m.log.append(f"read {m.name(page)}")


async def check(w: World, m: Model) -> str | None:
    await reconcile(w)
    before, found = written(w), await listed(w)
    await reconcile(w)
    if (written(w), await listed(w)) != (before, found):
        return "a second reconcile changed something"
    for page, label in found:
        if page in m.held or page in m.halves:
            return f"{m.name(page)} is listed for {label} and nobody can read it"
    if len(set(found)) != len(found):
        return "one page listed twice for one duty"
    for label, first in m.duties.items():
        content = m.content(carried_pages(w, first))
        # read once anywhere with those words (every half of a split page), the duty is met
        if any(all(leaf in m.read for leaf in m.leaves(p)) for p in content | {m.parent.get(p, p) for p in content}):
            m.met.add(label)
        live = [p for p in content if p not in m.held]
        if label not in m.met and live and label not in {owed for _, owed in found}:
            return f"{label} is unread and no page owes it, though {sorted(map(m.name, live))} can be read"
    return None


async def run(admin: psycopg.Connection, seed: Seed, dsn: str, number: int) -> str | None:
    r = random.Random(number)
    w = make_world(admin, seed, dsn, pages=r.randint(4, 6))
    pages, versions = await copies(w, len(w.pages))
    m = Model(pages, dict(zip(pages, versions, strict=True)), {})
    for n in range(r.randint(1, 2)):
        page = r.choice(pages[:3])
        made = await owe(w, page, m.versions[page], "ai_positive", label_key=f"zz_{n}", entry_id=uuid.uuid4())
        assert made is not None
        m.duties[f"zz_{n}"] = made
    counters = [20, 0]
    for _ in range(STEPS):
        done = len(m.log)
        await step(w, m, r, counters)
        if len(m.log) == done:
            continue  # nothing happened
        wrong = await check(w, m)
        if wrong:
            return f"seed {number}: {wrong}. After: {'; '.join(m.log)}"
    return None


async def test_random_sequences_never_lose_an_unread_duty(
    admin: psycopg.Connection, seed: Seed, worker_dsn: str
) -> None:
    started = time.monotonic()
    wrong = [found for n in range(FIRST, FIRST + SEEDS) if (found := await run(admin, seed, worker_dsn, n))]
    print(f"{SEEDS} sequences from {FIRST} in {time.monotonic() - started:.0f} s")
    assert not wrong, f"{len(wrong)} of {SEEDS}\n" + "\n".join(sorted(wrong, key=len)[:8])
