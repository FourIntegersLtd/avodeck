"""Slice F, review scope and the final check for a focused review (decision 0039, flag `focus_filter`).

For a case with a confirmed focus version (and the flag on) the final check swaps `all_pages_read` for
`review_scope_stated` (the built report's "What I reviewed" appendix agrees with the read log and the confirmed
issues) and `spot_check_done` (every item of the current sample is marked), and the built report gains that
appendix, ending with what the AI did. A case with no confirmed version, or the flag off, is exactly as before.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI

from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.core.ai.kit import AiKit
from app.core.contracts import focus as focus_contract
from app.core.db import Database
from app.core.jobs import JobContext
from app.core.storage import CaseFileStorage
from app.features.pipeline.paths import page_image_path
from app.features.report.jobs import build_report, final_check
from app.features.report.services import ReportServices, configure
from tests.fixtures.report.focus import (
    PERIOD,
    add_core,
    confirm_focus,
    draw_sample,
    person_flag,
    read_via_entry,
    record_runs,
    score_none_pile,
    serve_page,
    set_choice,
)
from tests.fixtures.report.world import CLEAN, CRYPTO, Reads, World, app_for, build, make_ready
from tests.support.ai import CELL_ENV, cell
from tests.support.db import ClientFor
from tests.support.files import local_storage
from tests.support.focus import add_focus_version
from tests.support.packs import BOTH, Combo
from tests.support.page_versions import version_page
from tests.support.review_rows import stamp_basis
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

CORE_WITHOUT_READ = [
    "report_built",
    "draft_current",
    "questions_locked",
    "citations_resolve",
    "facts_unchanged_since_cited",
    "quotes_verbatim",
    "findings_decided",
    "dates_cited",
    "no_provisional_opinions",
    "sections_written",
    "lint_dismissals_explained",
    "conflicts_declared",
    "expert_details_complete",
    "signature_ready",
    "declaration_acknowledged",
    "age_consistent",
]
SCOPE = "review_scope"
AI_STATEMENT = (
    "Avodeck numbered and read the pages by computer and suggested facts, each linked to the words on the page. "
    "It sorted the records using the issues and words above. It wrote none of my opinion. "
    "I checked every fact I cite against the page."
)
SAMPLE_LIMIT = (
    "A sample shows only what is in the entries I looked at. It does not show what is in the entries I did not look at."
)
# What decision 0048 adds before the AI statement, for a case with no entries and no period and the fixture's runs
FACTS = [
    "No dates to read in full were set. No entry was on the list I had to read in full whatever the searches found.",
    "The records hold 0 entries on the pages that were not set aside. I opened 0 and did not open 0. An entry counts as"
    " opened when its page was opened.",
    "Search for the words above: ran. It looked at 9 entries and put forward 4.",
    "Search for codes in the records: switched off.",
    "Search for pages close in meaning to the issues above: ran. It looked at 9 entries and put forward 4.",
    "Search by set rules: switched off.",
    "Search by reading each entry: switched off.",
    "A computer sorted the records and set the order they were shown to me in.",
]

# Such a case has no list of the pages to read that can be trusted (migration 0188), and the appendix says so.
INCOMPLETE = "The list of pages that had to be read was not complete when this was written."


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
def model(reads: Reads, storage: CaseFileStorage) -> Iterator[None]:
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
def flag_on(admin: psycopg.Connection) -> Iterator[None]:
    """`focus_filter` on for the cell (the worker reads cell and global flags only)."""
    admin.execute("insert into app.feature_flags (key, scope, enabled) values ('focus_filter', 'cell', true)")
    yield
    admin.execute("delete from app.feature_flags where key = 'focus_filter' and scope = 'cell'")


async def build_now(client_for: ClientFor, worker_db: Database, w: World) -> None:
    queued = await (await client_for(w.expert)).post(w.url("report/build"))
    assert queued.status_code == 202, queued.text
    await build_report(JobContext(worker_db, uuid.UUID(queued.json()["job_id"]), w.case, "build_report", 1))


async def check_now(client_for: ClientFor, worker_db: Database, w: World) -> Any:
    client = await client_for(w.expert)
    queued = await client.post(w.url("report/final-check"))
    assert queued.status_code == 202, queued.text
    await final_check(JobContext(worker_db, uuid.UUID(queued.json()["job_id"]), w.case, "final_check", 1))
    async with worker_db.job(w.case) as conn:
        job = queued.json()["job_id"]
        await conn.execute("update app.jobs set status = 'running' where id = %s", (job,))
        await conn.execute("update app.jobs set status = 'done', finished_at = now() where id = %s", (job,))
    latest = await client.get(w.url("report/final-check/latest"))
    assert latest.status_code == 200, latest.text
    return latest.json()


def keys(run: dict[str, Any]) -> list[str]:
    return [r["key"] for r in run["results"] if r["source"] == "core"]


def failed(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["key"]: r for r in run["results"] if r["outcome"] == "failed"}


async def appendix(client_for: ClientFor, w: World) -> list[str]:
    found = await (await client_for(w.expert)).get(w.url("report/paragraphs"), params={"section": SCOPE})
    assert found.status_code == 200, found.text
    return [p["text"] for p in found.json()["paragraphs"]]


async def ready(seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, w: World, reads: Reads) -> None:
    await make_ready(seed, admin, aconn, w, reads, read_all=False, body=CLEAN)


# the final check -----------------------------------------------------------------------------------------------


async def test_a_case_with_no_confirmed_focus_keeps_all_pages_read_exactly(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    flag_on: None,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    await build_now(client_for, worker_db, world)
    run = await check_now(client_for, worker_db, world)

    assert "all_pages_read" in keys(run)
    assert SCOPE + "_stated" not in keys(run) and "spot_check_done" not in keys(run)
    assert failed(run)["all_pages_read"]["fix"] == {"screen": "S09", "item": "3"}


async def test_with_the_flag_off_a_confirmed_focus_changes_nothing(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    confirm_focus(admin, world.case, world.expert)
    await build_now(client_for, worker_db, world)
    run = await check_now(client_for, worker_db, world)

    assert "all_pages_read" in keys(run) and "review_scope_stated" not in keys(run)
    assert failed(run)["all_pages_read"]["fix"] == {"screen": "S09", "item": "3"}
    assert (
        await (await client_for(world.expert)).get(world.url("report/paragraphs"), params={"section": SCOPE})
    ).json()["paragraphs"] == []
    sections = (await (await client_for(world.expert)).get(world.url("report"))).json()["sections"]
    assert SCOPE not in [s["key"] for s in sections]


@pytest.mark.usefixtures("flag_on")
async def test_a_confirmed_focus_replaces_all_pages_read_in_its_place_and_an_unread_page_no_longer_fails(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, ["not_relevant", "not_relevant"])
    await build_now(client_for, worker_db, world)
    run = await check_now(client_for, worker_db, world)

    swapped = (
        CORE_WITHOUT_READ[:6] + ["review_scope_stated", "spot_check_done", "obligations_read"] + CORE_WITHOUT_READ[6:]
    )
    assert keys(run) == swapped
    assert failed(run) == {}
    assert run["passed"] is True


@pytest.mark.usefixtures("flag_on")
@pytest.mark.parametrize(
    "marks",
    [None, ["not_relevant", None]],
    ids=["no_draw_row_yet", "one_unmarked"],
)
async def test_the_spot_check_must_be_drawn_and_every_item_marked(
    marks: list[str | None] | None,
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    if marks is not None:
        draw_sample(admin, world.case, version, world.expert, marks)
    await build_now(client_for, worker_db, world)
    run = await check_now(client_for, worker_db, world)

    problems = failed(run)
    assert set(problems) == {"spot_check_done"}
    assert problems["spot_check_done"]["fix"] == {"screen": "S09", "item": "spot_check"}
    assert run["passed"] is False


@pytest.mark.usefixtures("flag_on")
async def test_an_empty_not_matched_pile_counts_as_checked_and_the_appendix_says_there_was_nothing_to_sample(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, [])  # F134: a draw row with no entries, answered at once
    await build_now(client_for, worker_db, world)
    run = await check_now(client_for, worker_db, world)

    assert failed(run) == {} and run["passed"] is True
    text = await appendix(client_for, world)
    assert text[2] == "No sample was checked, because there were no entries to choose one from."
    assert "I have not yet checked" not in " ".join(text)


@pytest.mark.usefixtures("flag_on")
async def test_the_appendix_says_the_whole_pile_when_every_entry_of_the_not_matched_pile_was_looked_at(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    pile = score_none_pile(admin, world.case, version, world.pages[0], 2)
    draw_sample(admin, world.case, version, world.expert, ["not_relevant", "relevant"], entries=pile)
    await build_now(client_for, worker_db, world)

    text = await appendix(client_for, world)
    assert text[2] == (
        "I looked at every entry there was to choose a sample from: 2 entries "
        "the searches did not pick up. I marked 1 as relevant and 1 as not relevant."
    )
    assert "chosen at random" not in " ".join(text)


@pytest.mark.usefixtures("flag_on")
async def test_a_sample_smaller_than_the_pile_is_still_described_as_chosen_at_random(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    pile = score_none_pile(admin, world.case, version, world.pages[0], 3)
    draw_sample(admin, world.case, version, world.expert, ["not_relevant", "not_relevant"], entries=pile[:2])
    await build_now(client_for, worker_db, world)

    assert "I looked at 2 entries chosen at random" in (await appendix(client_for, world))[2]


@pytest.mark.usefixtures("flag_on")
async def test_a_spot_check_of_an_earlier_focus_version_does_not_count(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    first = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, first, world.expert, ["not_relevant"])  # drawn for version 1
    second = add_focus_version(admin, world.case, 2, world.expert, {"issues": [], "terms": [], **PERIOD})  # current
    record_runs(admin, world.case, second)
    stamp_basis(admin, world.case)  # the pipeline reconciles after the sort
    await build_now(client_for, worker_db, world)

    assert set(failed(await check_now(client_for, worker_db, world))) == {"spot_check_done"}


@pytest.mark.usefixtures("flag_on")
async def test_the_appendix_must_agree_with_the_read_log_so_a_page_read_after_the_build_fails_it(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, ["not_relevant"])
    await build_now(client_for, worker_db, world)
    reads.rows.add((world.case, world.pages[2], 3, world.expert))
    run = await check_now(client_for, worker_db, world)

    assert set(failed(run)) == {"review_scope_stated"}
    assert failed(run)["review_scope_stated"]["fix"] == {"screen": "S16", "item": "build"}


@pytest.mark.usefixtures("flag_on")
async def test_a_report_built_before_the_focus_was_confirmed_has_no_appendix_and_fails_it(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    await build_now(client_for, worker_db, world)
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, ["not_relevant"])
    run = await check_now(client_for, worker_db, world)

    assert set(failed(run)) == {"review_scope_stated"}


# the appendix ---------------------------------------------------------------------------------------------------


@pytest.mark.usefixtures("flag_on")
async def test_the_appendix_says_what_was_read_what_was_not_the_issues_and_words_the_spot_check_and_the_ai(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    for n in (4, 5, 6, 9):  # more pages in the bundle that the expert never opened
        seed.page(world.case, world.document, n)
    version = confirm_focus(admin, world.case, world.expert, settings={})
    draw_sample(admin, world.case, version, world.expert, ["not_relevant", "not_relevant", "relevant"])
    await build_now(client_for, worker_db, world)

    assert await appendix(client_for, world) == [
        "I received 7 pages. I read 2 pages in full. I did not open 5 pages; their page numbers are listed at the end"
        " of this appendix.",
        "Issue 1: Whether the result was acted on (words used: ferritin, Hb)",
        "I looked at 3 entries chosen at random from the records the searches did not pick up. "
        "I marked 1 as relevant and 2 as not relevant. "
        "No longer in the records: 3 entries.",  # the drawn ids belong to no entry here
        SAMPLE_LIMIT,
        *FACTS,
        AI_STATEMENT,
        "Pages not opened: 3-6, 9",
        INCOMPLETE,
    ]
    sections = (await (await client_for(world.expert)).get(world.url("report"))).json()["sections"]
    scope = [s for s in sections if s["key"] == SCOPE]
    assert len(scope) == 1 and scope[0]["generated"] is True and scope[0]["written"] is False


@pytest.mark.usefixtures("flag_on")
async def test_what_i_reviewed_is_not_done_until_a_report_was_built_with_it(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    """FR-10: a draft built before the issues were confirmed holds no such appendix, so the section is still to do."""

    async def done() -> bool:
        body = (await (await client_for(world.expert)).get(world.url("report"))).json()
        [scope] = [s for s in body["sections"] if s["key"] == SCOPE]
        return bool(scope["generated"])

    await ready(seed, admin, aconn, world, reads)
    await build_now(client_for, worker_db, world)
    confirm_focus(admin, world.case, world.expert)
    assert await appendix(client_for, world) == []
    assert await done() is False
    await build_now(client_for, worker_db, world)
    assert await appendix(client_for, world) != []
    assert await done() is True


@pytest.mark.usefixtures("flag_on")
async def test_the_appendix_claims_a_full_read_only_when_every_page_was_read_and_says_when_no_sample_was_checked(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)
    confirm_focus(admin, world.case, world.expert, settings={})
    await build_now(client_for, worker_db, world)

    assert await appendix(client_for, world) == [
        "I received 3 pages and read all of them in full.",
        "Issue 1: Whether the result was acted on (words used: ferritin, Hb)",
        "I have not yet checked a sample of the records the searches did not pick up.",
        *FACTS,
        AI_STATEMENT,
        INCOMPLETE,
    ]


@pytest.mark.usefixtures("flag_on")
async def test_a_page_that_could_not_be_read_is_listed_apart_from_pages_not_opened(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    seed.page(world.case, world.document, 4)  # never opened
    admin.execute("update app.pages set unreadable = true where id = %s", (world.pages[2],))
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, [])
    await build_now(client_for, worker_db, world)

    text = await appendix(client_for, world)
    assert text[0] == (
        "I received 4 pages. I read 2 pages in full. I did not open 1 page; its page number is listed at the end of"
        " this appendix. I have not read 1 page that the computer could not read and nobody has typed in;"
        " its page number is listed at the end of this appendix."
    )
    assert text[-2:] == [
        "Pages not opened: 4",
        "Pages I have not read, that the computer could not read and nobody has typed in: 3",
    ]


@pytest.mark.usefixtures("flag_on")
async def test_a_focused_report_is_still_blocked_by_a_page_that_cannot_be_read_and_has_no_typing(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    admin.execute("update app.pages set unreadable = true where id = %s", (world.pages[2],))
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, [])
    await build_now(client_for, worker_db, world)
    problems = failed(await check_now(client_for, worker_db, world))

    assert set(problems) == {"review_scope_stated"}
    assert problems["review_scope_stated"]["fix"] == {"screen": "S10", "item": "3"}


@pytest.mark.usefixtures("flag_on")
async def test_a_focused_report_is_still_blocked_while_the_bundle_is_not_finished_processing(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, [])
    await build_now(client_for, worker_db, world)
    job = seed.job(world.case, kind="process_bundle")
    admin.execute("update app.jobs set status = 'running' where id = %s", (job,))
    admin.execute("update app.jobs set status = 'paused', error_code = 'service_busy' where id = %s", (job,))
    problems = failed(await check_now(client_for, worker_db, world))

    assert set(problems) == {"review_scope_stated"}
    assert problems["review_scope_stated"]["fix"] == {"screen": "S07", "item": "processing"}


@pytest.mark.usefixtures("flag_on")
async def test_the_appendix_holds_no_record_words_in_the_stored_results_and_is_built_by_the_worker_only(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    confirm_focus(admin, world.case, world.expert)
    await build_now(client_for, worker_db, world)
    run = await check_now(client_for, worker_db, world)

    stored = admin.execute(
        "select results::text from app.final_check_runs where case_id = %s", (world.case,)
    ).fetchone()
    assert stored is not None and "ferritin" not in stored[0] and "acted on" not in stored[0]
    assert run["current"] is True


# who the flag is for ---------------------------------------------------------------------------------------------


async def test_the_flag_is_worked_out_for_the_named_expert_so_a_flag_set_for_the_expert_alone_builds_the_appendix(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    person_flag(admin, "focus_filter", world.expert)  # not the cell, not global: this person only
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, ["not_relevant"])
    await build_now(client_for, worker_db, world)
    run = await check_now(client_for, worker_db, world)

    assert (await appendix(client_for, world))[0].startswith("I received")
    assert "review_scope_stated" in keys(run) and "all_pages_read" not in keys(run)
    # a colleague who has no flag of their own still sees the section the expert's report has
    sections = (await (await client_for(world.viewer)).get(world.url("report"))).json()["sections"]
    assert SCOPE in [s["key"] for s in sections]


async def test_a_flag_set_for_someone_other_than_the_named_expert_does_not_turn_the_appendix_on(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    person_flag(admin, "focus_filter", world.viewer)  # the viewer has it, the expert does not
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, ["not_relevant"])
    await build_now(client_for, worker_db, world)
    run = await check_now(client_for, worker_db, world)

    assert await appendix(client_for, world) == []
    assert "all_pages_read" in keys(run) and "review_scope_stated" not in keys(run)
    sections = (await (await client_for(world.viewer)).get(world.url("report"))).json()["sections"]
    assert SCOPE not in [s["key"] for s in sections]


async def test_a_flag_turned_off_for_the_expert_beats_one_set_for_the_cell(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    flag_on: None,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    person_flag(admin, "focus_filter", world.expert, enabled=False)  # the most specific level wins
    confirm_focus(admin, world.case, world.expert)

    sections = (await (await client_for(world.viewer)).get(world.url("report"))).json()["sections"]
    assert SCOPE not in [s["key"] for s in sections]


# the flag turned off after a build ---------------------------------------------------------------------------------


@pytest.mark.parametrize("what", ["paragraphs_section", "paragraphs_all", "sections", "final_check"])
async def test_turning_the_flag_off_after_a_build_shows_no_stale_appendix_and_all_pages_read_is_back(
    what: str,
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)
    flag = admin.execute(
        "insert into app.feature_flags (key, scope, enabled) values ('focus_filter', 'cell', true) returning id"
    ).fetchone()
    assert flag is not None
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, [])
    await build_now(client_for, worker_db, world)
    assert len(await appendix(client_for, world)) > 0  # it was stored
    admin.execute("delete from app.feature_flags where id = %s", (flag[0],))

    client = await client_for(world.expert)
    if what == "paragraphs_section":
        assert await appendix(client_for, world) == []
    elif what == "paragraphs_all":
        found = (await client.get(world.url("report/paragraphs"))).json()["paragraphs"]
        assert SCOPE not in {p["section"] for p in found}
    elif what == "sections":
        sections = (await client.get(world.url("report"))).json()["sections"]
        assert SCOPE not in [s["key"] for s in sections]
    else:
        run = await check_now(client_for, worker_db, world)
        assert "all_pages_read" in keys(run) and "review_scope_stated" not in keys(run)
        # the sealed files of that build still carry the appendix, so the report has to be built again
        assert failed(run)["all_pages_read"]["fix"] == {"screen": "S16", "item": "build"}


@pytest.mark.parametrize("served", [False, True], ids=["unserved", "served"])
async def test_a_served_report_keeps_its_sealed_appendix_when_the_flag_goes_but_an_unserved_one_hides_it(
    served: bool,
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)
    flag = admin.execute(
        "insert into app.feature_flags (key, scope, enabled) values ('focus_filter', 'cell', true) returning id"
    ).fetchone()
    assert flag is not None
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, [])
    await build_now(client_for, worker_db, world)
    sealed = await appendix(client_for, world)
    assert len(sealed) > 0
    if served:  # Rule 8: a served version is exactly what was sealed
        latest = admin.execute(
            "select id from app.report_versions where case_id = %s order by version_no desc limit 1", (world.case,)
        ).fetchone()
        assert latest is not None
        admin.execute(
            "update app.report_versions set status = 'locked', sha256 = %s where id = %s", ("c" * 64, latest[0])
        )
        admin.execute("update app.report_versions set status = 'served' where id = %s", (latest[0],))
    admin.execute("delete from app.feature_flags where id = %s", (flag[0],))

    client = await client_for(world.expert)
    sections = [s["key"] for s in (await client.get(world.url("report"))).json()["sections"]]
    found = (await client.get(world.url("report/paragraphs"))).json()["paragraphs"]
    assert (SCOPE in sections) is served
    assert (SCOPE in {p["section"] for p in found}) is served
    assert (await appendix(client_for, world) == sealed) if served else (await appendix(client_for, world) == [])


# how each page was read -------------------------------------------------------------------------------------------


@pytest.mark.usefixtures("flag_on")
async def test_the_appendix_tells_pages_read_in_full_from_pages_read_through_an_entry_and_pages_opened_not_read(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)  # page 3 read in full
    entry_page = seed.page(world.case, world.document, 4)
    reads.rows.add((world.case, entry_page, 4, world.expert))
    read_via_entry(admin, world.case, entry_page, world.expert)
    opened = seed.page(world.case, world.document, 5)
    serve_page(admin, opened, world.expert)  # picture sent, never marked read
    seed.page(world.case, world.document, 6)  # never opened
    confirm_focus(admin, world.case, world.expert, settings={})
    await build_now(client_for, worker_db, world)

    assert await appendix(client_for, world) == [
        "I received 6 pages. I read 3 pages in full. I marked 1 page as read from an entry"
        " on the page. I opened 1 page but did not read it; "
        "its page number is listed at the end of this appendix. I did"
        " not open 1 page; its page number is listed at the end of this appendix.",
        "Issue 1: Whether the result was acted on (words used: ferritin, Hb)",
        "I have not yet checked a sample of the records the searches did not pick up.",
        *FACTS,
        AI_STATEMENT,
        "Pages opened but not read: 5",
        "Pages not opened: 6",
        INCOMPLETE,
    ]


@pytest.mark.usefixtures("flag_on")
async def test_pages_only_read_through_entries_never_make_the_appendix_claim_a_full_read(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    for page in world.pages:  # every page of the bundle is read, each one through an entry
        reads.rows.add((world.case, page, 0, world.expert))
        read_via_entry(admin, world.case, page, world.expert)
    confirm_focus(admin, world.case, world.expert)
    await build_now(client_for, worker_db, world)

    head = (await appendix(client_for, world))[0]
    assert head.startswith("I received 3 pages. I read 0 pages in full. I marked 3 pages as read from an entry")
    assert "read all of them" not in head


@pytest.mark.usefixtures("flag_on")
async def test_pages_only_read_through_entries_are_called_marked_as_read_everywhere_in_the_report(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    for no, page in enumerate(world.pages, 1):
        reads.rows.add((world.case, page, no, world.expert))
        read_via_entry(admin, world.case, page, world.expert)
        add_core(admin, world.case, version, page)
    await build_now(client_for, worker_db, world)

    said = await appendix(client_for, world)
    assert said[0].startswith("I received 3 pages. I read 0 pages in full. I marked 3 pages as read from an entry")
    core = next(line for line in said if "whatever the searches found" in line)
    assert core.endswith("I marked 3 of them as read. An entry counts as read when its page was marked as read.")
    listed = await (await client_for(world.expert)).get(world.url("report/paragraphs"))
    method = [p["text"] for p in listed.json()["paragraphs"] if p["section"] == "methodology"]
    assert "Pages marked as read: 3 / 3" in method
    everything = "\n".join([*said, *method])
    assert "I read 3" not in everything and "Pages read:" not in everything


@pytest.mark.usefixtures("flag_on")
async def test_another_persons_entry_read_or_opening_does_not_count_for_the_expert(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    other = seed.page(world.case, world.document, 4)
    serve_page(admin, other, world.assistant)  # the assistant opened it, the expert did not
    confirm_focus(admin, world.case, world.expert)
    await build_now(client_for, worker_db, world)

    text = await appendix(client_for, world)
    assert "Pages not opened: 3-4" in text  # page 3 was not read in this setup
    assert not any(t.startswith("Pages opened but not read") for t in text)


def set_aside_pile(seed: Seed, admin: psycopg.Connection, w: World, version: uuid.UUID, count: int) -> list[uuid.UUID]:
    """`count` not-matched entries on a new page that is then set aside: they can no longer be drawn or looked at."""
    page = seed.page(w.case, w.document, 4)
    found = score_none_pile(admin, w.case, version, page, count)
    admin.execute("update app.pages set quarantined = true where id = %s", (page,))
    return found


@pytest.mark.usefixtures("flag_on")
async def test_the_appendix_says_when_the_spot_check_was_smaller_than_intended_because_pages_were_set_aside(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    live = score_none_pile(admin, world.case, version, world.pages[0], 2)
    set_aside_pile(seed, admin, world, version, 3)  # a pile of 5: the check is meant to cover 5, only 2 can be seen
    draw_sample(admin, world.case, version, world.expert, ["not_relevant", "relevant"], entries=live)
    await build_now(client_for, worker_db, world)

    text = await appendix(client_for, world)
    assert text[2] == (
        "I looked at 2 entries from the records the searches did not pick up. "
        "I marked 1 as relevant and 1 as not relevant. "
        "This check was smaller than intended: it was meant to cover 5 entries, "
        "and the others are on pages that were set aside."
    )
    assert "whole pile" not in text[2] and "chosen at random" not in text[2]


@pytest.mark.usefixtures("flag_on")
async def test_the_appendix_never_says_nothing_to_sample_when_the_whole_not_matched_pile_is_set_aside(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    set_aside_pile(seed, admin, world, version, 3)
    draw_sample(admin, world.case, version, world.expert, [])  # nothing live to draw: the draw is empty and done
    await build_now(client_for, worker_db, world)

    text = await appendix(client_for, world)
    assert text[2] == (
        "I could not check a sample of the records the searches did not pick up. "
        "The check was meant to cover 3 entries, and all of them are on pages that were set aside."
    )
    assert "nothing in the records" not in " ".join(text)


@pytest.mark.usefixtures("flag_on")
async def test_a_sample_short_of_its_intended_size_for_any_other_reason_is_still_stated_as_smaller(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    pile = score_none_pile(admin, world.case, version, world.pages[0], 3)  # all three can be seen; two were drawn
    draw_sample(admin, world.case, version, world.expert, ["not_relevant", "not_relevant"], entries=pile[:2])
    await build_now(client_for, worker_db, world)

    text = await appendix(client_for, world)
    assert text[2] == (
        "I looked at 2 entries chosen at random from the records the searches did not pick up. "
        "I marked 0 as relevant and 2 as not relevant. "
        "This check was smaller than intended: it was meant to cover 3 entries."
    )
    assert "set aside" not in text[2]


async def test_the_contract_says_the_intended_size_counting_entries_on_pages_set_aside(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    live = score_none_pile(admin, world.case, version, world.pages[0], 4)
    set_aside_pile(seed, admin, world, version, 3)  # a pile of 7, under the hundred: the whole pile
    draw_sample(admin, world.case, version, world.expert, [None] * 4, entries=live)

    spot = await focus_contract.spot_check_outcome(aconn, world.case)
    assert (await focus_contract.spot_check_intended(aconn, world.case), spot.drawn, spot.done) == (7, 4, False)


@pytest.mark.usefixtures("flag_on")
@pytest.mark.parametrize("drawn", [0, 2], ids=["empty_draw", "short_draw"])
async def test_a_draw_that_can_still_be_topped_up_is_not_a_finished_spot_check(
    drawn: int,
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    pile = score_none_pile(admin, world.case, version, world.pages[0], 3)  # three entries that can all be seen
    draw_sample(admin, world.case, version, world.expert, ["not_relevant"] * drawn, entries=pile[:drawn])
    await build_now(client_for, worker_db, world)
    run = await check_now(client_for, worker_db, world)

    problems = failed(run)
    assert set(problems) == {"spot_check_done"}  # opening the spot check draws the entries that are still missing
    assert problems["spot_check_done"]["fix"] == {"screen": "S09", "item": "spot_check"}


@pytest.mark.usefixtures("flag_on")
async def test_a_whole_pile_looked_at_before_one_of_its_pages_was_set_aside_is_not_called_a_random_sample(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    live = score_none_pile(admin, world.case, version, world.pages[0], 2)
    gone = set_aside_pile(seed, admin, world, version, 1)  # looked at, then its page was set aside
    draw_sample(admin, world.case, version, world.expert, ["not_relevant"] * 3, entries=[*live, *gone])
    await build_now(client_for, worker_db, world)
    run = await check_now(client_for, worker_db, world)

    assert failed(run) == {}
    assert (await appendix(client_for, world))[2] == (
        "I looked at every entry there was to choose a sample from: 3 entries "
        "the searches did not pick up. I marked 0 as relevant and 3 as not relevant."
    )


@pytest.mark.usefixtures("flag_on")
async def test_a_shrunk_draw_that_keeps_an_answered_entry_on_a_set_aside_page_still_names_the_pages_set_aside(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    live = score_none_pile(admin, world.case, version, world.pages[0], 2)
    gone = set_aside_pile(seed, admin, world, version, 2)  # a pile of 4; one of the two set aside had an answer
    draw_sample(
        admin, world.case, version, world.expert, ["relevant", "not_relevant", "not_relevant"], entries=[gone[0], *live]
    )
    await build_now(client_for, worker_db, world)
    run = await check_now(client_for, worker_db, world)

    assert failed(run) == {}
    assert (await appendix(client_for, world))[2] == (
        "I looked at 3 entries from the records the searches did not pick up. "
        "I marked 1 as relevant and 2 as not relevant. "
        "This check was smaller than intended: it was meant to cover 4 entries, "
        "and the others are on pages that were set aside."
    )


# the expert's choice for the case, beneath the flag (decision 0039, amendment of 2026-11-18) --------------------------


async def test_flag_on_and_choice_off_all_pages_read_is_back_and_no_appendix_even_with_a_confirmed_focus(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    flag_on: None,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)  # confirmed while the choice was on
    draw_sample(admin, world.case, version, world.expert, ["not_relevant"])
    set_choice(admin, world.case, world.expert, False)
    await build_now(client_for, worker_db, world)
    run = await check_now(client_for, worker_db, world)

    assert "all_pages_read" in keys(run)
    assert "review_scope_stated" not in keys(run) and "spot_check_done" not in keys(run)
    assert failed(run)["all_pages_read"]["fix"] == {"screen": "S09", "item": "3"}
    assert await appendix(client_for, world) == []
    sections = (await (await client_for(world.viewer)).get(world.url("report"))).json()["sections"]
    assert SCOPE not in [s["key"] for s in sections]


async def test_with_the_flag_on_and_the_choice_on_the_review_scope_checks_stand_in_place_of_all_pages_read(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    flag_on: None,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, ["not_relevant"])
    await build_now(client_for, worker_db, world)
    run = await check_now(client_for, worker_db, world)

    assert "review_scope_stated" in keys(run) and "spot_check_done" in keys(run)
    assert "all_pages_read" not in keys(run)
    assert len(await appendix(client_for, world)) > 0


async def test_with_the_flag_off_and_the_choice_on_focused_review_is_off(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    set_choice(admin, world.case, world.expert, True)
    draw_sample(admin, world.case, version, world.expert, ["not_relevant"])
    await build_now(client_for, worker_db, world)
    run = await check_now(client_for, worker_db, world)

    assert "all_pages_read" in keys(run) and "review_scope_stated" not in keys(run)
    assert await appendix(client_for, world) == []


@pytest.mark.parametrize(
    ("case_choice", "default", "focused"),
    [(False, True, False), (True, False, True)],
    ids=["case_off_default_on", "case_on_default_off"],
)
async def test_the_choice_is_the_cases_own_and_never_the_account_default(
    case_choice: bool,
    default: bool,
    focused: bool,
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    flag_on: None,
) -> None:
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, ["not_relevant"])
    set_choice(admin, world.case, world.expert, case_choice)
    admin.execute("update app.people set focus_review_default = %s where id = %s", (default, world.expert))
    # the viewer's default is the opposite: it is the named expert's that counts, not that of whoever is asking
    admin.execute("update app.people set focus_review_default = %s where id = %s", (not default, world.viewer))
    await build_now(client_for, worker_db, world)  # the worker's own read of the case
    run = await check_now(client_for, worker_db, world)

    assert ("review_scope_stated" in keys(run)) is focused and ("all_pages_read" in keys(run)) is not focused
    assert (len(await appendix(client_for, world)) > 0) is focused
    sections = (await (await client_for(world.viewer)).get(world.url("report"))).json()["sections"]
    assert (SCOPE in [s["key"] for s in sections]) is focused


async def test_switching_the_account_default_off_keeps_the_appendix_of_a_rebuilt_report(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    flag_on: None,
) -> None:
    """BLOCKS-002: the account switch is for new cases. It took "What I reviewed" out of a report rebuilt after it."""
    await ready(seed, admin, aconn, world, reads)
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, ["not_relevant"])
    client = await client_for(world.expert)
    assert (await client.put("/v1/me/focus-default", json={"enabled": True})).status_code == 200
    admin.execute(
        "delete from app.focus_case_choices where case_id = %s", (world.case,)
    )  # its own switch never pressed
    (script,) = (Path(__file__).resolve().parents[3] / "supabase" / "migrations").glob("0092_foundation_*.sql")
    admin.execute(script.read_text())
    await build_now(client_for, worker_db, world)
    before = await appendix(client_for, world)
    assert len(before) > 0
    assert (await client.put("/v1/me/focus-default", json={"enabled": False})).status_code == 200
    await build_now(client_for, worker_db, world)
    assert await appendix(client_for, world) == before


@pytest.mark.parametrize("what", ["paragraphs_section", "sections", "final_check"])
async def test_switching_the_choice_off_after_a_build_shows_no_stale_appendix_and_all_pages_read_is_back(
    what: str,
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    flag_on: None,
) -> None:
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, [])
    await build_now(client_for, worker_db, world)
    assert len(await appendix(client_for, world)) > 0  # it was stored
    set_choice(admin, world.case, world.expert, False)

    client = await client_for(world.expert)
    if what == "paragraphs_section":
        assert await appendix(client_for, world) == []
    elif what == "sections":
        assert SCOPE not in [s["key"] for s in (await client.get(world.url("report"))).json()["sections"]]
    else:
        run = await check_now(client_for, worker_db, world)
        assert "all_pages_read" in keys(run) and "review_scope_stated" not in keys(run)
        assert failed(run)["all_pages_read"]["fix"] == {"screen": "S16", "item": "build"}


@pytest.mark.parametrize("status", ["locked", "served"])
async def test_a_signed_or_served_report_is_not_touched_by_a_later_change_of_the_choice(
    status: str,
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    flag_on: None,
) -> None:
    await make_ready(seed, admin, aconn, world, reads, read_all=True, body=CLEAN)
    version = confirm_focus(admin, world.case, world.expert)
    draw_sample(admin, world.case, version, world.expert, [])
    await build_now(client_for, worker_db, world)
    sealed = await appendix(client_for, world)
    assert len(sealed) > 0
    latest = admin.execute(
        "select id from app.report_versions where case_id = %s order by version_no desc limit 1", (world.case,)
    ).fetchone()
    assert latest is not None
    admin.execute("update app.report_versions set status = 'locked', sha256 = %s where id = %s", ("c" * 64, latest[0]))
    if status == "served":
        admin.execute("update app.report_versions set status = 'served' where id = %s", (latest[0],))
    set_choice(admin, world.case, world.expert, False)

    client = await client_for(world.expert)
    assert SCOPE in [s["key"] for s in (await client.get(world.url("report"))).json()["sections"]]
    assert await appendix(client_for, world) == sealed


@pytest.mark.usefixtures("flag_on")
async def test_a_page_opened_before_focused_review_was_switched_on_is_never_said_to_be_not_opened(
    client_for: ClientFor,
    worker_db: Database,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
    reads: Reads,
) -> None:
    """BLOCKS-005: the page is opened through the reader's own route while the case's switch is off."""
    await ready(seed, admin, aconn, world, reads)
    seed.page(world.case, world.document, 4)  # never opened
    set_choice(admin, world.case, world.expert, False)
    path = page_image_path(world.case, world.pages[2])
    admin.execute("update app.pages set image_path = %s where id = %s", (path, world.pages[2]))
    await storage.put(path, await CRYPTO.encrypt(aconn, world.case, b"a picture", purpose=path))
    version_page(admin, world.case, world.pages[2])
    assert (await (await client_for(world.expert)).get(world.url("pages/3/image"))).status_code == 200

    confirm_focus(admin, world.case, world.expert)  # switches the case on
    await build_now(client_for, worker_db, world)
    text = await appendix(client_for, world)
    assert "I opened 1 page but did not read it" in text[0]
    assert text[-2:] == ["Pages opened but not read: 3", "Pages not opened: 4"]
