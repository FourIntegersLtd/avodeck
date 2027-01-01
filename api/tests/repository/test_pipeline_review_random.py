"""Random sequences of what can happen to pages that are copies of one another, reconciled after each step. The
oracle here is its own: it keeps the pages, halves, copies, held pages and reads itself, and takes only the transfer
rows from the database. Every state is checked as it stands, and again after a reconcile, which some steps go without.
About half the sequences start from a script that hands a reading on, undoes the copy and then removes a page in the
middle. Made-up words. `REVIEW_SEEDS` sets how many sequences run and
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
OPERATIONS = ["copy"] * 4 + ["split"] * 3 + ["replace"] * 3 + ["quarantine"] * 4
OPERATIONS += ["undo", "picture", "restore", "read"]
# The page that is owed, then each step: the operation, its pages by name, and whether a reconcile follows it.
Step = tuple[str, tuple[str, ...], bool]
SCRIPTS: list[tuple[int, list[Step]]] = [
    (
        2,
        [
            ("copy", ("p2", "p1"), True),
            ("undo", ("p2",), True),
            ("copy", ("p1", "p0"), True),
            ("replace", ("p1",), True),
            ("quarantine", ("p0",), True),
            ("quarantine", ("p1'",), True),
        ],
    ),
    (
        1,
        [
            ("copy", ("p1", "p0"), True),
            ("undo", ("p1",), True),
            ("split", ("p0",), False),
            ("quarantine", ("p0h0",), False),
            ("quarantine", ("p0h1",), False),
        ],
    ),
]


@dataclass
class Model:
    """What is true of the pages, kept by the test. `words` is which halves of one picture a page holds."""

    pages: list[uuid.UUID]
    versions: dict[uuid.UUID, uuid.UUID]
    duties: dict[str, uuid.UUID]  # label -> the first obligation
    words: dict[uuid.UUID, frozenset[int]] = field(default_factory=dict)
    names: dict[uuid.UUID, str] = field(default_factory=dict)
    copy_of: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    halves: dict[uuid.UUID, list[uuid.UUID]] = field(default_factory=dict)
    replaced: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)  # old -> new
    held: set[uuid.UUID] = field(default_factory=set)
    read: set[uuid.UUID] = field(default_factory=set)
    met: set[tuple[str, int]] = field(default_factory=set)
    log: list[str] = field(default_factory=list)

    def gone(self, page: uuid.UUID) -> bool:
        return page in self.held or page in self.halves or page in self.replaced

    def readable(self) -> list[uuid.UUID]:
        return [p for p in self.words if not self.gone(p)]

    def name(self, page: uuid.UUID) -> str:
        return self.names[page]

    def linked(self) -> list[tuple[uuid.UUID, uuid.UUID]]:
        links = list(self.copy_of.items()) + list(self.replaced.items())
        return links + [(page, half) for page, halves in self.halves.items() for half in halves]

    def holders(self, carried: set[uuid.UUID], word: int) -> set[uuid.UUID]:
        """The pages that hold `word` of a duty: those it was moved to, and whatever any link joins to them."""
        found = {p for p in carried if word in self.words[p]}
        while True:
            more = {
                other
                for a, b in self.linked()
                for one, other in ((a, b), (b, a))
                if one in found and word in self.words[other]
            } - found
            if not more:
                return found
            found |= more


def lineage(w: World, first: uuid.UUID) -> list[tuple[uuid.UUID, bool]]:
    """Each page the duty's rows are on, and whether that row still stands (nothing disposed of it)."""
    rows = w.rows(
        "with recursive g(id) as (select %s::uuid union select t.to_obligation_id from"
        " app.page_review_obligation_transfers t join g on g.id = t.from_obligation_id)"
        " select o.page_id, not exists (select 1 from app.page_review_dispositions d where d.obligation_id = o.id)"
        " from app.page_review_obligations o join g on g.id = o.id",
        first,
    )
    return [(uuid.UUID(str(r[0])), bool(r[1])) for r in rows]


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


async def step(
    w: World, m: Model, r: random.Random, number: list[int], forced: tuple[str, tuple[str, ...]] | None = None
) -> None:
    operation, names = forced or (r.choice(OPERATIONS), ())

    def pick(pool: list[uuid.UUID], n: int = 0) -> uuid.UUID:
        return next(p for p in pool if m.name(p) == names[n]) if names else r.choice(pool)

    readable = sorted(m.readable(), key=m.name)
    if operation == "copy":
        # onto one of the first two pages or what was made of them, so that chains and shared originals come up
        targets = [p for p in readable if names or m.name(p)[:2] in ("p0", "p1")]
        pool = [p for p in readable if p not in m.copy_of.values()]
        if not pool or not targets:
            return
        copy, original = pick(pool), pick(targets, 1)
        if copy == original or original in m.copy_of or m.words[copy] != m.words[original]:
            return
        confirm_copy_again(w, copy, original)
        m.copy_of[copy] = original
        m.log.append(f"copy {m.name(copy)}->{m.name(original)}")
    elif operation == "undo" and m.copy_of:
        copy = pick(sorted(m.copy_of, key=m.name))
        undo_copy(w, copy)
        del m.copy_of[copy]
        m.log.append(f"undo {m.name(copy)}")
    elif operation == "split":
        pool = [p for p in readable if len(m.words[p]) == 2]
        if not pool:
            return
        page = pick(pool)
        halves, versions = await cut(w, page, number[0])
        number[0] += 2
        m.halves[page] = halves
        for n, half in enumerate(halves):
            m.words[half] = frozenset({n})
            m.names[half] = f"{m.name(page)}h{n}"
        m.versions.update(zip(halves, versions, strict=True))
        m.log.append(f"split {m.name(page)}")
    elif operation == "replace" and readable:
        page = pick(readable)
        new = await w.replacement(page, number[0])
        number[0] += 1
        m.versions[new] = await w.version(new)
        m.replaced[page] = new
        m.words[new] = m.words[page]
        m.names[new] = f"{m.name(page)}'"
        m.log.append(f"replace {m.name(page)}")
    elif operation == "picture" and readable:
        page = pick(readable)
        number[1] += 1
        m.versions[page] = await w.version(page, f"straighten:{number[1]}", f"v{number[1]}")
        m.read.discard(page)
        m.log.append(f"picture {m.name(page)}")
    elif operation == "quarantine" and readable:
        page = pick(readable)
        set_quarantine(w.admin, page)
        m.held.add(page)
        m.log.append(f"quarantine {m.name(page)}")
    elif operation == "restore" and m.held:
        page = r.choice(sorted(m.held, key=m.name))
        set_quarantine(w.admin, page, False)
        m.held.discard(page)
        m.log.append(f"restore {m.name(page)}")
    elif operation == "read" and readable:
        page = pick(readable)
        add_read(w.admin, w.case_id, page, w.expert, m.versions[page])
        m.read.add(page)
        m.log.append(f"read {m.name(page)}")


def openable(m: Model, found: list[tuple[uuid.UUID, str]]) -> str | None:
    for page, label in found:
        if m.gone(page):
            return f"{m.name(page)} is listed for {label} and nobody can open it"
    return None


async def check(w: World, m: Model, reconciling: bool) -> str | None:
    found = await listed(w)
    if wrong := openable(m, found) or nothing_lost(w, m, found):
        return f"{wrong}, before a reconcile"
    if not reconciling:
        return None
    await reconcile(w)
    before, found = written(w), await listed(w)
    await reconcile(w)
    if (written(w), await listed(w)) != (before, found):
        return "a second reconcile changed something"
    if len(set(found)) != len(found):
        return "one page listed twice for one duty"
    return openable(m, found) or nothing_lost(w, m, found)


def nothing_lost(w: World, m: Model, found: list[tuple[uuid.UUID, str]]) -> str | None:
    """Some readable holder owes each unread half. A duty stands on the pages with an undisposed row and on those it
    came back to; with all of those removed it is asked of every readable holder."""
    for label, first in m.duties.items():
        rows = lineage(w, first)
        for word in (0, 1):
            holders = m.holders({page for page, _ in rows}, word)
            if holders & m.read:
                m.met.add((label, word))
            if (label, word) in m.met:
                continue
            live = [p for p in holders if not m.gone(p)]
            owing = {p for p, owed in found if owed == label}
            if live and not owing & holders:
                return f"{label} is unread and no page owes it, though {sorted(map(m.name, live))} can be read"
            standing = [p for p, stands in rows if (stands or (p in owing and not m.gone(p))) and word in m.words[p]]
            if standing and all(m.gone(p) for p in standing) and (missed := set(live) - owing):
                return f"{label} was removed unread and {sorted(map(m.name, missed))} not asked"
    return None


async def read_everything(w: World, m: Model) -> str | None:
    """Reading what is listed must leave nothing open, or signing would be blocked for good."""
    for page in {page for page, _ in await listed(w)}:
        add_read(w.admin, w.case_id, page, w.expert, m.versions[page])
    await reconcile(w)
    if left := await listed(w):
        return f"everything listed was read and {sorted({m.name(p) for p, _ in left})} is still open"
    return None


async def run(admin: psycopg.Connection, seed: Seed, dsn: str, number: int) -> str | None:
    r = random.Random(number)
    w = make_world(admin, seed, dsn, pages=r.randint(4, 6))
    pages, versions = await copies(w, len(w.pages))
    m = Model(pages, dict(zip(pages, versions, strict=True)), {})
    m.words = {p: frozenset({0, 1}) for p in pages}
    m.names = {p: f"p{n}" for n, p in enumerate(pages)}
    owed, script = r.choice(SCRIPTS) if r.random() < 0.5 else (None, [])
    for n in range(r.randint(1, 2)):
        page = pages[owed] if owed is not None and n == 0 else r.choice(pages[:3])
        made = await owe(w, page, m.versions[page], "ai_positive", label_key=f"zz_{n}", entry_id=uuid.uuid4())
        assert made is not None
        m.duties[f"zz_{n}"] = made
    counters = [20, 0]
    for n in range(STEPS):
        done = len(m.log)
        if n < len(script):
            operation, names, reconciling = script[n]
            await step(w, m, r, counters, (operation, names))
        else:
            reconciling = r.random() < 0.75
            await step(w, m, r, counters)
        if len(m.log) == done:
            continue  # nothing happened
        if not reconciling:
            m.log.append("(no reconcile)")
        wrong = await check(w, m, reconciling)
        if wrong:
            return f"seed {number}: {wrong}. After: {'; '.join(m.log)}"
    wrong = await read_everything(w, m)
    return f"seed {number}: {wrong}. After: {'; '.join(m.log)}" if wrong else None


async def test_random_sequences_never_lose_an_unread_duty(
    admin: psycopg.Connection, seed: Seed, worker_dsn: str
) -> None:
    started = time.monotonic()
    wrong = [found for n in range(FIRST, FIRST + SEEDS) if (found := await run(admin, seed, worker_dsn, n))]
    print(f"{SEEDS} sequences from {FIRST} in {time.monotonic() - started:.0f} s")
    assert not wrong, f"{len(wrong)} of {SEEDS}\n" + "\n".join(sorted(wrong, key=len)[:8])
