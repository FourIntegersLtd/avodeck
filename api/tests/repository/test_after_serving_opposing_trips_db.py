# ruff: noqa: F811  (pytest fixtures imported from the world module)
"""Screen 21 costs few network trips, however many claims rest on the same pages, and says the same as before.

Trips are true network turns, counted by the byte proxy of `test_foundation_db_round_trips.py`. Each claim of the
list is compared with the single-claim path (`claim_out` as the PATCH uses it), which reads one page at a time.

The read log is slice B's real one, never the in-memory stand-in: its `read_page_ids` lists only reads that count
for citing (the named expert's), so an assistant's own read is found by `has_read` alone. Words of a page this
viewer has not read are never opened (rule 3). Words are short made-up ones; nothing here is a real record.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from functools import partial
from typing import Any

import psycopg
import pytest
from psycopg import AsyncConnection

from app.core.contracts.document_words import word_purpose
from app.core.db import Database
from app.features.after_serving.common import CLAIM, CLAIM_VALUE, fetch_all
from app.features.after_serving.routes_new_material import (
    _CLAIM,
    NewSinceServed,
    OpposingReport,
    claim_out,
    new_since_served,
    opposing_report,
)
from app.features.reader import repo
from app.features.reader.log import ReaderPageReadLog
from tests.fixtures.test_after_serving_world import (  # noqa: F401
    CRYPTO,
    World,
    aconn,
    add_words,
    combo,
    reads,
    served,
    world,
)
from tests.repository.test_foundation_db_round_trips import Turns, counted, measure  # noqa: F401
from tests.support.contracts import add_fact
from tests.support.db import scope_for
from tests.support.page_versions import backfilled
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

LOG = ReaderPageReadLog()
Counted = tuple[Callable[..., Database], Turns]
# (page number, word ids, what our page says there)
PLACES: tuple[tuple[int, list[str], str], ...] = (
    (2, ["w1", "w2", "w3"], "Ferritin 9 ug/L"),
    (1, ["w7", "w8", "w9"], "Bloods arranged today"),
    (2, ["w6", "w5"], "118 g/L"),  # in page order, not in the order cited
    (1, ["w1", "w2"], "Plan review"),
)


class Opened:
    """The case's crypto, noting the purpose of every text it opens."""

    def __init__(self) -> None:
        self.purposes: list[str] = []

    async def decrypt(self, conn: AsyncConnection, case_id: uuid.UUID, blob: bytes, *, purpose: str = "") -> bytes:
        self.purposes.append(purpose)
        return await CRYPTO.decrypt(conn, case_id, blob, purpose=purpose)


async def add_claims(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: AsyncConnection,
    w: World,
    places: list[tuple[uuid.UUID | None, list[str]]],
) -> uuid.UUID:
    """The other expert's checked report, one claim per place."""
    document = seed.document(w.case)
    admin.execute(
        "insert into app.opposing_reports (case_id, document_id, received_on, checked_at, claims_found)"
        " values (%s, %s, '2026-04-02', now(), %s)",
        (w.case, document, len(places)),
    )
    for n, (page, word_ids) in enumerate(places, start=1):
        text = await CRYPTO.encrypt(aconn, w.case, f"Their claim {n}".encode(), purpose=CLAIM)
        value = await CRYPTO.encrypt(aconn, w.case, f"value {n}".encode(), purpose=CLAIM_VALUE)
        admin.execute(
            "insert into app.opposing_claims (case_id, document_id, claim_no, paragraph_ref, text_verbatim, word_ids,"
            " cited_page_ref, cited_value, status, checked_by, evidence_page_id, evidence_word_ids, reason)"
            " values (%s, %s, %s, %s, %s, '{w1}', '2', %s, %s, 'code', %s, %s, 'made up')",
            (
                w.case,
                document,
                n,
                str(n),
                text,
                value,
                "not_on_page" if page is None else "wrong_value",
                page,
                word_ids,
            ),
        )
    return document


async def record_read(db: Database, w: World, person: uuid.UUID, *pages: uuid.UUID) -> None:
    async with db.request(scope_for(person)) as conn:
        for page in pages:
            await repo.record_read(conn, w.case, page, person, 30)


async def show(db: Database, w: World, person: uuid.UUID, document: uuid.UUID, crypto: Any = CRYPTO) -> OpposingReport:
    async with db.request(scope_for(person)) as conn:
        return await opposing_report(w.case, document, None, conn, crypto, LOG)  # type: ignore[arg-type]


async def one_by_one(db: Database, w: World, person: uuid.UUID, document: uuid.UUID) -> list[str]:
    """Every claim as the single-claim path answers it, as JSON."""
    async with db.request(scope_for(person)) as conn:
        rows = await fetch_all(
            conn, f"select {_CLAIM} from app.opposing_claims where document_id = %s order by claim_no", (document,)
        )
        return [(await claim_out(conn, CRYPTO, w.case, r, LOG)).model_dump_json() for r in rows]


def as_json(report: OpposingReport) -> list[str]:
    return [c.model_dump_json() for c in report.claims]


async def test_more_claims_on_the_same_pages_cost_no_more_trips(
    counted: Counted, api_db: Database, seed: Seed, admin: psycopg.Connection, aconn: AsyncConnection, served: World
) -> None:
    make, turns = counted
    db = make()
    await db.open()
    await record_read(api_db, served, served.expert, *served.pages[:2])
    few_places: list[tuple[uuid.UUID | None, list[str]]] = [(served.pages[n - 1], ids) for n, ids, _ in PLACES]
    few = await add_claims(seed, admin, aconn, served, few_places)
    many = await add_claims(seed, admin, aconn, served, few_places * 5)
    await show(db, served, served.expert, few)  # the case key is known from here on

    trips_few = await measure(turns, lambda: show(db, served, served.expert, few))
    trips_many = await measure(turns, lambda: show(db, served, served.expert, many))
    # BEGIN, the report, its claims; page numbers, who is asking, the read log, words, corrections; the served
    # version, its citations and paragraphs, the questions; COMMIT.
    assert (trips_few, trips_many) == (13, 13)

    report = await show(db, served, served.expert, many)
    assert [(c.our_page_no, c.our_quote) for c in report.claims] == [(n, quote) for n, _, quote in PLACES] * 5
    assert as_json(report) == await one_by_one(api_db, served, served.expert, many)


async def test_an_assistant_sees_the_checks_of_pages_they_have_read_themselves_and_no_others(
    api_db: Database, seed: Seed, admin: psycopg.Connection, aconn: AsyncConnection, served: World
) -> None:
    """The assistant's read never counts for citing, so the read log's list of citing reads leaves it out."""
    first, second, third = served.pages
    await record_read(api_db, served, served.assistant, second)
    await record_read(api_db, served, served.expert, first, second, third)
    document = await add_claims(
        seed, admin, aconn, served, [(first, ["w1"]), (second, ["w1", "w2"]), (second, ["w3"]), (third, []), (None, [])]
    )
    opened = Opened()
    report = await show(api_db, served, served.assistant, document, opened)
    assert [(c.status, c.our_page_no, c.our_quote) for c in report.claims] == [
        ("read_first", 1, None),
        ("wrong_value", 2, "Ferritin 9"),
        ("wrong_value", 2, "ug/L"),
        ("read_first", 3, None),
        ("not_on_page", None, None),
    ]
    assert word_purpose(second, "w1") in opened.purposes
    shut = {word_purpose(page, f"w{n}") for page in (first, third) for n in range(1, 20)}
    assert not shut & set(opened.purposes), "words of a page this viewer has not read stay sealed"
    assert as_json(report) == await one_by_one(api_db, served, served.assistant, document)

    opened = Opened()
    other = await show(api_db, served, served.viewer, document, opened)
    assert [c.status for c in other.claims] == ["read_first"] * 4 + ["not_on_page"], "each viewer reads for themselves"
    assert all(c.our_quote is None and c.checked_by is None and c.reason is None for c in other.claims[:4])
    assert not {word_purpose(second, f"w{n}") for n in range(1, 20)} & set(opened.purposes)
    assert as_json(other) == await one_by_one(api_db, served, served.viewer, document)


async def test_a_correction_is_put_in_place_on_the_whole_page_before_the_claims_words_are_picked(
    api_db: Database, seed: Seed, admin: psycopg.Connection, aconn: AsyncConnection, served: World
) -> None:
    """A corrected run's reading belongs to its first word on the page: a claim citing only the run's second word
    does not get it, and the same word ids on another page are untouched."""
    first, second, _ = served.pages
    await record_read(api_db, served, served.expert, first, second)
    async with api_db.request(scope_for(served.expert)) as conn:
        await repo.save_correction(conn, CRYPTO, served.case, second, ["w1", "w2"], "Folate 7", served.expert)
    document = await add_claims(
        seed,
        admin,
        aconn,
        served,
        [(second, ["w1", "w2", "w3"]), (second, ["w2", "w3"]), (first, ["w1", "w2"]), (second, ["w2"])],
    )
    report = await show(api_db, served, served.expert, document)
    assert [c.our_quote for c in report.claims] == ["Folate 7  ug/L", " ug/L", "Plan review", None]
    assert as_json(report) == await one_by_one(api_db, served, served.expert, document)


async def test_new_pages_already_read_cost_no_trip_each_and_an_assistants_own_read_still_counts(
    counted: Counted, api_db: Database, seed: Seed, admin: psycopg.Connection, aconn: AsyncConnection, served: World
) -> None:
    make, turns = counted
    db = make()
    await db.open()
    added = seed.document(served.case)
    pages = [seed.page(served.case, added, n) for n in range(4, 12)]
    backfilled(admin, pages)
    fact = add_fact(admin, served.case, pages[0], value="made up")
    admin.execute(
        "insert into app.may_matter (case_id, page_id, fact_id, question_id, why) values (%s, %s, %s, %s, 'made up')",
        (served.case, pages[0], fact, served.question),
    )
    await record_read(api_db, served, served.expert, *pages)
    await record_read(api_db, served, served.assistant, pages[0])

    async def listed(person: uuid.UUID) -> NewSinceServed:
        async with db.request(scope_for(person)) as conn:
            return await new_since_served(served.case, None, conn, LOG)  # type: ignore[arg-type]

    await listed(served.expert)
    # BEGIN, when it was served, the pages, what may matter, who is asking, the read log, COMMIT.
    assert await measure(turns, lambda: listed(served.expert)) == 7
    expert, assistant, viewer = [await listed(p) for p in (served.expert, served.assistant, served.viewer)]
    assert [p.page_no for p in expert.pages] == list(range(4, 12)) and expert.read_count == 8
    assert [p.read for p in assistant.pages] == [True] + [False] * 7
    assert [m.fact_id for m in assistant.pages[0].may_matter] == [fact]
    assert viewer.read_count == 0 and all(p.may_matter == [] for p in viewer.pages)


async def test_new_pages_cost_no_trip_each_for_a_person_who_is_not_the_named_expert(
    counted: Counted, api_db: Database, seed: Seed, admin: psycopg.Connection, aconn: AsyncConnection, served: World
) -> None:
    """Their reads never count for citing, so the list of citing reads leaves them all out."""
    make, turns = counted
    db = make()
    await db.open()
    added = seed.document(served.case)
    pages = [seed.page(served.case, added, n) for n in range(4, 20)]
    backfilled(admin, pages)
    await record_read(api_db, served, served.assistant, *pages[:3])

    async def listed(person: uuid.UUID) -> NewSinceServed:
        async with db.request(scope_for(person)) as conn:
            return await new_since_served(served.case, None, conn, LOG)  # type: ignore[arg-type]

    await listed(served.assistant)
    # BEGIN, when it was served, the pages, who is asking, their read log, what may matter, COMMIT.
    for person, read in ((served.assistant, 3), (served.viewer, 0)):
        assert await measure(turns, partial(listed, person)) == 7
        assert (await listed(person)).read_count == read
