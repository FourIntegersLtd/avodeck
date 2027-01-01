"""Slice F, second pass over the focused review (decision 0039, flag `focus_filter`).

Signing re-checks what the "What I reviewed" appendix claims (it must be true when it is sealed); a served or signed
report shows exactly the appendix it was sealed with, whatever the flag says now; and the appendix states its counts
truthfully (pages read page by page after an entry, pages set aside).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import anyio
import psycopg
import pytest
from fastapi import FastAPI

from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.core.ai.kit import AiKit
from app.core.db import Database
from app.core.jobs import JobContext
from app.core.storage import CaseFileStorage
from app.features.report.jobs import build_report, final_check
from app.features.report.services import ReportServices, configure
from tests.fixtures.report.focus import (
    PERIOD,
    add_core,
    confirm_focus,
    draw_sample,
    read_via_entry,
    record_runs,
    set_choice,
)
from tests.fixtures.report.world import CLEAN, CRYPTO, Reads, World, app_for, build, make_ready, store_signature
from tests.support.ai import CELL_ENV, cell
from tests.support.db import ClientFor
from tests.support.files import local_storage
from tests.support.focus import add_focus_version
from tests.support.packs import BOTH, Combo
from tests.support.review_rows import stamp_basis
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

SIGN = {"declaration_confirmed": True}
SCOPE = "review_scope"


class Answering:
    def __init__(self) -> None:
        self.endpoint = CELL_ENV["BEDROCK_ENDPOINT"]

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        return ModelResponse(output={"issues": []}, input_tokens=100, output_tokens=10)


@pytest.fixture(params=BOTH, ids=["launch", "fixture"])
def combo(request: pytest.FixtureRequest) -> Combo:
    combo: Combo = request.param
    return combo


@pytest.fixture
def reads() -> Reads:
    return Reads()


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    yield store
    await store.aclose()


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str], combo: Combo, reads: Reads, storage: CaseFileStorage) -> FastAPI:
    return app_for(api_db, auth_env, combo, reads, storage)


@pytest.fixture(autouse=True)
def services(reads: Reads, storage: CaseFileStorage) -> Iterator[None]:
    configure(ReportServices(crypto=CRYPTO, storage=storage, reads=reads, kit=AiKit(cell(), Answering())))
    yield
    configure(None)


@pytest.fixture
async def aconn(admin_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


@pytest.fixture
async def worker_db(worker_dsn: str) -> AsyncIterator[Database]:
    database = Database(worker_dsn, max_size=2)
    await database.open()
    yield database
    await database.close()


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection, combo: Combo, reads: Reads) -> World:
    return build(seed, admin, combo, reads)


@pytest.fixture
def flag(admin: psycopg.Connection) -> Iterator[uuid.UUID]:
    """`focus_filter` on for the cell (the worker reads cell and global flags only); the test may delete it."""
    row = admin.execute(
        "insert into app.feature_flags (key, scope, enabled) values ('focus_filter', 'cell', true) returning id"
    ).fetchone()
    assert row is not None
    yield row[0]
    admin.execute("delete from app.feature_flags where key = 'focus_filter' and scope = 'cell'")


@pytest.fixture
def steps(
    client_for: ClientFor, worker_db: Database, admin: psycopg.Connection, world: World
) -> dict[str, Callable[[], Any]]:
    def finished(job_id: str) -> None:
        admin.execute("update app.jobs set status = 'running' where id = %s", (job_id,))
        admin.execute("update app.jobs set status = 'done', finished_at = now() where id = %s", (job_id,))

    async def build_now() -> None:
        queued = await (await client_for(world.expert)).post(world.url("report/build"))
        assert queued.status_code == 202, queued.text
        await build_report(JobContext(worker_db, uuid.UUID(queued.json()["job_id"]), world.case, "build_report", 1))
        finished(queued.json()["job_id"])

    async def check_now() -> dict[str, Any]:
        client = await client_for(world.expert)
        queued = await client.post(world.url("report/final-check"))
        assert queued.status_code == 202, queued.text
        await final_check(JobContext(worker_db, uuid.UUID(queued.json()["job_id"]), world.case, "final_check", 1))
        finished(queued.json()["job_id"])
        latest = await client.get(world.url("report/final-check/latest"))
        assert latest.status_code == 200, latest.text
        run: dict[str, Any] = latest.json()
        return run

    return {"build": build_now, "check": check_now}


def code(resp: Any) -> str:
    return str(resp.json()["error"]["code"])


async def passed_check(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    storage: CaseFileStorage,
    steps: dict[str, Callable[[], Any]],
    *,
    sample: bool = True,
) -> uuid.UUID:
    """A focused case (one confirmed issue) whose latest draft passed a current final check, signature on file."""
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)
    await store_signature(storage, admin, world)
    version = confirm_focus(admin, world.case, world.expert)
    if sample:
        draw_sample(admin, world.case, version, world.expert, [])
    await steps["build"]()
    run = await steps["check"]()
    assert run["passed"] is True, [r for r in run["results"] if r["outcome"] == "failed"]
    return version


def unsigned(admin: psycopg.Connection, world: World) -> bool:
    row = admin.execute(
        "select status from app.report_versions where case_id = %s order by version_no desc limit 1", (world.case,)
    ).fetchone()
    return row is not None and row[0] == "draft"


# signing re-checks what the appendix claims ----------------------------------------------------------------------


async def test_a_new_focus_version_after_the_check_sends_the_expert_back_to_the_final_check_before_signing(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    storage: CaseFileStorage,
    steps: dict[str, Callable[[], Any]],
    flag: uuid.UUID,
) -> None:
    first = await passed_check(seed, admin, aconn, world, reads, storage, steps)
    row = admin.execute("select snapshot from app.focus_versions where id = %s", (first,)).fetchone()
    assert row is not None
    snapshot = row[0]
    snapshot["terms"].append(
        {"id": str(uuid.uuid4()), "issue_id": snapshot["issues"][0]["id"], "term": "creatinine", "pack_topic_key": None}
    )
    add_focus_version(admin, world.case, 2, world.expert, json.loads(json.dumps(snapshot)))  # no sample drawn for it

    resp = await (await client_for(world.expert)).post(world.url("report/sign"), json=SIGN)
    assert resp.status_code == 409 and code(resp) == "final_check_needed", resp.text
    assert unsigned(admin, world)


async def test_switching_the_flag_off_after_the_check_sends_the_expert_back_to_the_final_check_before_signing(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    storage: CaseFileStorage,
    steps: dict[str, Callable[[], Any]],
    flag: uuid.UUID,
) -> None:
    await passed_check(seed, admin, aconn, world, reads, storage, steps)
    admin.execute("delete from app.feature_flags where id = %s", (flag,))

    resp = await (await client_for(world.expert)).post(world.url("report/sign"), json=SIGN)
    assert resp.status_code == 409 and code(resp) == "final_check_needed", resp.text
    assert unsigned(admin, world)


async def test_a_page_read_after_the_check_is_never_sealed_as_not_opened(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    storage: CaseFileStorage,
    steps: dict[str, Callable[[], Any]],
    flag: uuid.UUID,
) -> None:
    later = seed.page(world.case, world.document, 4)  # never opened when the report was built
    await passed_check(seed, admin, aconn, world, reads, storage, steps)
    reads.rows.add((world.case, later, 4, world.expert))  # read after the check

    resp = await (await client_for(world.expert)).post(world.url("report/sign"), json=SIGN)
    assert resp.status_code == 409 and code(resp) == "final_check_needed", resp.text
    assert unsigned(admin, world)


async def test_signing_still_goes_through_when_nothing_about_the_scope_changed(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    storage: CaseFileStorage,
    steps: dict[str, Callable[[], Any]],
    flag: uuid.UUID,
) -> None:
    await passed_check(seed, admin, aconn, world, reads, storage, steps)
    resp = await (await client_for(world.expert)).post(world.url("report/sign"), json=SIGN)
    assert resp.status_code == 200, resp.text


async def test_a_focus_version_confirmed_while_signing_waits_cannot_be_sealed_over(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    storage: CaseFileStorage,
    steps: dict[str, Callable[[], Any]],
    flag: uuid.UUID,
) -> None:
    """Confirm holds `focus_confirm:<case>` while it records a version; sign takes the same lock before it re-checks,
    so it waits for that confirm and then sees the new version instead of sealing over the old one."""
    first = await passed_check(seed, admin, aconn, world, reads, storage, steps)
    row = admin.execute("select snapshot from app.focus_versions where id = %s", (first,)).fetchone()
    assert row is not None
    snapshot = row[0]
    snapshot["terms"].append(
        {"id": str(uuid.uuid4()), "issue_id": snapshot["issues"][0]["id"], "term": "creatinine", "pack_topic_key": None}
    )
    client = await client_for(world.expert)
    results: list[Any] = []

    async def sign() -> None:
        results.append(await client.post(world.url("report/sign"), json=SIGN))

    async with anyio.create_task_group() as tg:
        async with aconn.transaction():
            await aconn.execute(
                "select pg_advisory_xact_lock(hashtextextended('focus_confirm:' || %s::text, 0))", (world.case,)
            )
            tg.start_soon(sign)
            await anyio.sleep(1.0)
            assert results == []  # sign is waiting for the confirm, not racing it
            add_focus_version(admin, world.case, 2, world.expert, json.loads(json.dumps(snapshot)))
        # the confirm's transaction ends here, releasing the lock
    assert len(results) == 1
    assert results[0].status_code == 409 and code(results[0]) == "final_check_needed", results[0].text
    assert unsigned(admin, world)


# a sealed report shows exactly the appendix it was sealed with ---------------------------------------------------


def seal(admin: psycopg.Connection, world: World, *, served: bool) -> None:
    latest = admin.execute(
        "select id from app.report_versions where case_id = %s order by version_no desc limit 1", (world.case,)
    ).fetchone()
    assert latest is not None
    admin.execute("update app.report_versions set status = 'locked', sha256 = %s where id = %s", ("c" * 64, latest[0]))
    if served:
        admin.execute("update app.report_versions set status = 'served' where id = %s", (latest[0],))


async def shown(client_for: ClientFor, world: World) -> tuple[bool, bool, list[str]]:
    """Whether the appendix is among the sections, among all the paragraphs, and its own paragraphs' text."""
    client = await client_for(world.expert)
    sections = [s["key"] for s in (await client.get(world.url("report"))).json()["sections"]]
    every = (await client.get(world.url("report/paragraphs"))).json()["paragraphs"]
    own = (await client.get(world.url("report/paragraphs"), params={"section": SCOPE})).json()["paragraphs"]
    return SCOPE in sections, SCOPE in {p["section"] for p in every}, [p["text"] for p in own]


@pytest.mark.parametrize("served", [False, True], ids=["signed", "served"])
async def test_a_sealed_report_with_no_appendix_does_not_gain_an_empty_one_when_the_flag_is_turned_on(
    served: bool,
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
) -> None:
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)
    await steps["build"]()  # flag off: built with no appendix
    seal(admin, world, served=served)
    admin.execute("insert into app.feature_flags (key, scope, enabled) values ('focus_filter', 'cell', true)")
    try:
        confirm_focus(admin, world.case, world.expert)
        assert await shown(client_for, world) == (False, False, [])
    finally:
        admin.execute("delete from app.feature_flags where key = 'focus_filter' and scope = 'cell'")


async def test_a_signed_report_not_yet_served_keeps_its_sealed_appendix_when_the_flag_is_turned_off(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
    flag: uuid.UUID,
) -> None:
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, [])
    await steps["build"]()
    sealed = (await shown(client_for, world))[2]
    assert len(sealed) > 0
    seal(admin, world, served=False)
    admin.execute("delete from app.feature_flags where id = %s", (flag,))

    assert await shown(client_for, world) == (True, True, sealed)


# the appendix counts truthfully ---------------------------------------------------------------------------------


async def scope_text(client_for: ClientFor, world: World) -> list[str]:
    return (await shown(client_for, world))[2]


async def test_a_page_read_through_an_entry_and_later_page_by_page_counts_as_read_in_full(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
    flag: uuid.UUID,
) -> None:
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)
    page = seed.page(world.case, world.document, 4)
    reads.rows.add((world.case, page, 4, world.expert))
    read_via_entry(admin, world.case, page, world.expert)
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, via) values (%s, %s, %s, 20, 'page')",
        (world.case, page, world.expert),
    )
    confirm_focus(admin, world.case, world.expert)
    await steps["build"]()

    assert (await scope_text(client_for, world))[0] == "I received 4 pages and read all of them in full."


@pytest.mark.parametrize("unopened", [False, True], ids=["all_read", "some_unopened"])
async def test_the_appendix_states_the_pages_received_and_the_pages_set_aside(
    unopened: bool,
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
    flag: uuid.UUID,
) -> None:
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)
    copy = seed.page(world.case, world.document, 4)
    admin.execute("update app.pages set quarantined = true where id = %s", (copy,))
    if unopened:
        seed.page(world.case, world.document, 5)
    confirm_focus(admin, world.case, world.expert)
    await steps["build"]()

    head = (await scope_text(client_for, world))[0]
    aside = "Set aside (copies, removed or replaced) and not counted below: 1 page."
    if unopened:
        assert head == (
            f"I received 5 pages. {aside} I read 3 pages in full. I did not open 1 page; its page number is listed"
            " at the end of this appendix."
        )
    else:
        assert head == f"I received 4 pages. {aside} I read in full every page that was not set aside."


# the appendix says when the AI suggested some of the words ------------------------------------------------------

AI_STATEMENT = (
    "Avodeck numbered and read the pages by computer and suggested facts, each linked to the words on the page. "
    "It sorted the records using the issues and words above. It wrote none of my opinion. "
    "I checked every fact I cite against the page."
)
AI_TERMS = "Some of the words above were suggested by Avodeck."
PACK_TERMS = "Some of the words above came from a list kept in Avodeck."


def focus_with_origins(
    admin: psycopg.Connection, world: World, version: int, origins: dict[str, str | None]
) -> uuid.UUID:
    """A confirmed focus version, one issue with a word for each (word, origin); origin None leaves the key out, as a
    version confirmed before origins were written does. The expert's choice for the case is on, as it is for an
    expert who confirmed their issues with focused review switched on."""
    set_choice(admin, world.case, world.expert, True)
    issue = str(uuid.uuid4())
    terms = []
    for word, origin in origins.items():
        term: dict[str, object] = {"id": str(uuid.uuid4()), "issue_id": issue, "term": word, "pack_topic_key": None}
        if origin is not None:
            term["origin"] = origin
        terms.append(term)
    snapshot: dict[str, object] = {
        "issues": [{"id": issue, "number": 1, "text": "Whether the result was acted on"}],
        "terms": terms,
        **PERIOD,
    }
    return add_focus_version(admin, world.case, version, world.expert, snapshot)


@pytest.mark.parametrize(
    ("origins", "said"),
    [
        ({"ferritin": "expert", "Hb": "ai"}, [AI_TERMS]),
        ({"ferritin": "pack", "Hb": "expert"}, [PACK_TERMS]),
        ({"ferritin": "pack", "Hb": "ai"}, [PACK_TERMS, AI_TERMS]),
        ({"ferritin": "expert"}, []),
        ({"ferritin": None, "Hb": None}, []),
    ],
    ids=["an_ai_word", "pack_and_expert_words", "pack_and_ai_words", "own_words", "older_version_no_origin"],
)
async def test_the_appendix_says_where_the_words_came_from_and_never_that_the_expert_accepted_them(
    origins: dict[str, str | None],
    said: list[str],
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
    flag: uuid.UUID,
) -> None:
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)
    focus_with_origins(admin, world, 1, origins)
    await steps["build"]()

    text = await scope_text(client_for, world)
    at = text.index(AI_STATEMENT)
    assert text[at + 1 : at + 1 + len(said)] == said
    assert [line for line in text if line in (AI_TERMS, PACK_TERMS)] == said
    # A stored word records where it came from, not that the expert ticked it (FR-03).
    assert "accepted" not in " ".join(text)


async def test_a_report_built_before_an_ai_word_was_accepted_is_sent_back_to_the_final_check(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    storage: CaseFileStorage,
    steps: dict[str, Callable[[], Any]],
    flag: uuid.UUID,
) -> None:
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)
    await store_signature(storage, admin, world)
    first = focus_with_origins(admin, world, 1, {"ferritin": "expert", "Hb": "expert"})
    record_runs(admin, world.case, first)
    stamp_basis(admin, world.case)  # the pipeline reconciles after the sort
    draw_sample(admin, world.case, first, world.expert, [])
    await steps["build"]()
    assert (await steps["check"]())["passed"] is True
    # the same words, but one of them is now the AI's suggestion the expert accepted
    second = focus_with_origins(admin, world, 2, {"ferritin": "expert", "Hb": "ai"})
    record_runs(admin, world.case, second)
    stamp_basis(admin, world.case)  # the pipeline reconciles after the sort
    draw_sample(admin, world.case, second, world.expert, [])

    resp = await (await client_for(world.expert)).post(world.url("report/sign"), json=SIGN)
    assert resp.status_code == 409 and code(resp) == "final_check_needed", resp.text
    run = await steps["check"]()
    assert [r["key"] for r in run["results"] if r["outcome"] == "failed"] == ["review_scope_stated"]


# a check that answered another question is not shown as the current one (FR-04, FR-05, FR-10) -----------------------


async def latest(client_for: ClientFor, world: World, person: uuid.UUID | None = None) -> dict[str, Any]:
    client = await client_for(person or world.expert)
    resp = await client.get(world.url("report/final-check/latest"))
    assert resp.status_code == 200, resp.text
    run: dict[str, Any] = resp.json()
    return run


async def test_a_check_from_before_the_issues_were_confirmed_is_out_of_date_and_the_next_asks_for_the_core(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
    flag: uuid.UUID,
) -> None:
    await make_ready(seed, admin, aconn, world, reads, read_all=False, body=CLEAN)
    await steps["build"]()
    before = await steps["check"]()
    by_key = {r["key"]: r for r in before["results"]}
    assert by_key["all_pages_read"]["outcome"] == "failed" and before["current"] is True

    version = confirm_focus(admin, world.case, world.expert)
    add_core(admin, world.case, version, world.pages[0])  # the one must-read entry, on a page already read
    draw_sample(admin, world.case, version, world.expert, [])

    # everyone who can see the check is told, not only the named expert
    for person in (world.expert, world.viewer):
        old = await latest(client_for, world, person)
        assert old["current"] is False and old["ready"] is False

    await steps["build"]()
    now = await steps["check"]()
    by_key = {r["key"]: r for r in now["results"]}
    assert "all_pages_read" not in by_key  # an unread page that is not must-read does not stop signing (0048)
    assert by_key["obligations_read"]["outcome"] == "passed"
    assert now["current"] is True


async def test_switching_focused_review_off_after_a_passed_check_makes_it_out_of_date(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    storage: CaseFileStorage,
    steps: dict[str, Callable[[], Any]],
    flag: uuid.UUID,
) -> None:
    await passed_check(seed, admin, aconn, world, reads, storage, steps)
    assert (await latest(client_for, world))["ready"] is True
    set_choice(admin, world.case, world.expert, False)

    run = await latest(client_for, world)
    assert run["current"] is False and run["ready"] is False


@pytest.mark.parametrize("focused", [False, True], ids=["every_page", "focused_review"])
async def test_a_page_read_since_the_check_makes_it_out_of_date_for_the_named_expert(
    focused: bool,
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
    flag: uuid.UUID,
) -> None:
    await make_ready(seed, admin, aconn, world, reads, read_all=False, body=CLEAN)
    if focused:
        confirm_focus(admin, world.case, world.expert)
    await steps["build"]()
    assert (await steps["check"]())["current"] is True

    reads.rows.add((world.case, world.pages[2], 3, world.expert))
    assert (await latest(client_for, world))["current"] is False
    # the read log is the expert's: someone else is not told the check is behind for a reason they cannot see
    assert (await latest(client_for, world, world.viewer))["current"] is True


async def test_a_check_that_found_the_appendix_behind_stays_current_until_something_changes(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
    flag: uuid.UUID,
) -> None:
    await make_ready(seed, admin, aconn, world, reads, read_all=False, body=CLEAN)
    confirm_focus(admin, world.case, world.expert)
    await steps["build"]()
    reads.rows.add((world.case, world.pages[2], 3, world.expert))
    run = await steps["check"]()  # checked again without building again
    assert {r["key"]: r for r in run["results"]}["review_scope_stated"]["outcome"] == "failed"
    assert run["current"] is True


async def test_another_page_owed_in_place_of_the_one_read_makes_the_check_out_of_date(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
    flag: uuid.UUID,
) -> None:
    """The counts stay the same, so only the page "Fix it" opens tells the two answers apart."""
    from tests.http.test_report_obligations import owe, read_version  # it imports this module
    await make_ready(seed, admin, aconn, world, reads, read_all=False, body=CLEAN)
    page_4 = seed.page(world.case, world.document, 4)
    version = confirm_focus(admin, world.case, world.expert, settings=PERIOD)
    draw_sample(admin, world.case, version, world.expert, [])
    owe(admin, world, world.pages[2])
    await steps["build"]()
    run = await steps["check"]()
    owed = {r["key"]: r for r in run["results"]}["obligations_read"]
    assert owed["fix"] == {"screen": "S09", "item": "3"} and run["current"] is True

    read_version(admin, world, world.pages[2], world.expert)
    owe(admin, world, page_4)
    assert (await latest(client_for, world))["current"] is False
