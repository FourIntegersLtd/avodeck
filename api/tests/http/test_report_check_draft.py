"""ROUGH-016: "Check my report" (`POST .../report/final-check?build=true`) makes a new draft only when the report would
now print something else, and says which draft it made.

Opening the final check used to leave another draft each time. Every kind of change to what the report prints must
still give exactly one new draft: a stale draft could otherwise be signed.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI
from psycopg.types.json import Jsonb

from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.core.ai.kit import AiKit
from app.core.db import Database
from app.core.jobs import JobContext
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.features.report import assemble as assembling
from app.features.report import checks as report_checks
from app.features.report import jobs as report_jobs
from app.features.report.jobs import final_check
from app.features.report.services import ReportServices, configure
from tests.fixtures.report.clips import add_clip, figure_line, ref, spoil
from tests.fixtures.report.focus import confirm_focus, serve_page
from tests.fixtures.report.world import (
    CLEAN,
    CRYPTO,
    Reads,
    World,
    app_for,
    build,
    make_ready,
    ready_refs,
    save_opinion,
    save_template,
    template_mapping,
)
from tests.support.ai import CELL_ENV, cell
from tests.support.contracts import add_fact
from tests.support.db import ClientFor
from tests.support.files import local_storage
from tests.support.packs import LAUNCH
from tests.support.seed import Seed
from tests.support.set_aside import mark_page

pytestmark = pytest.mark.anyio


class Quiet:
    def __init__(self) -> None:
        self.endpoint = CELL_ENV["BEDROCK_ENDPOINT"]

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        return ModelResponse(output={"issues": []}, input_tokens=100, output_tokens=10)


@pytest.fixture
def reads() -> Reads:
    return Reads()


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    yield store
    await store.aclose()


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str], reads: Reads, storage: CaseFileStorage) -> FastAPI:
    return app_for(api_db, auth_env, LAUNCH, reads, storage)


@pytest.fixture(autouse=True)
def services(reads: Reads, storage: CaseFileStorage) -> Iterator[None]:
    configure(ReportServices(crypto=CRYPTO, storage=storage, reads=reads))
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


@dataclass
class Case:
    """The ready case, and what a test does to it: `check()` is the expert opening the final check."""

    world: World
    seed: Seed
    admin: psycopg.Connection
    aconn: psycopg.AsyncConnection
    worker_db: Database
    reads: Reads
    storage: CaseFileStorage
    client_for: ClientFor
    monkeypatch: pytest.MonkeyPatch

    async def ask(self) -> uuid.UUID:
        queued = await (await self.client_for(self.world.expert)).post(self.world.url("report/final-check?build=true"))
        assert queued.status_code == 202, queued.text
        return uuid.UUID(queued.json()["job_id"])

    async def run(self, job: uuid.UUID) -> None:
        await final_check(JobContext(self.worker_db, job, self.world.case, "final_check", 1))

    async def latest(self) -> Any:
        found = await (await self.client_for(self.world.expert)).get(self.world.url("report/final-check/latest"))
        assert found.status_code == 200, found.text
        return found.json()

    async def check(self) -> Any:
        job = await self.ask()
        await self.run(job)
        self.admin.execute("update app.jobs set status = 'running' where id = %s", (job,))
        self.admin.execute("update app.jobs set status = 'done', finished_at = now() where id = %s", (job,))
        return await self.latest()

    def versions(self) -> list[int]:
        rows = self.admin.execute(
            "select version_no from app.report_versions where case_id = %s order by version_no", (self.world.case,)
        ).fetchall()
        return [int(r[0]) for r in rows]


@pytest.fixture
async def case(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    worker_db: Database,
    reads: Reads,
    storage: CaseFileStorage,
    client_for: ClientFor,
    monkeypatch: pytest.MonkeyPatch,
) -> Case:
    world = build(seed, admin, LAUNCH, reads)
    await make_ready(seed, admin, aconn, world, reads)
    return Case(world, seed, admin, aconn, worker_db, reads, storage, client_for, monkeypatch)


async def test_opening_the_check_again_with_nothing_changed_makes_no_draft_and_says_so(case: Case) -> None:
    first = await case.check()
    assert first["current"] is True, "a check is up to date right after it ran"
    for _ in range(2):
        again = await case.check()
        assert case.versions() == [1]
        assert again["id"] != first["id"] and again["report_version_id"] == first["report_version_id"]
        assert again["current"] is True and again["passed"] is True
        assert first["new_draft_no"] == 1 and again["new_draft_no"] is None


# what the report prints, one kind of change each ---------------------------------------------------------------


async def change_opinion(c: Case) -> None:
    await save_opinion(c.aconn, c.world.case, c.world.question, CLEAN + " Then reviewed.", ready_refs(c.world))


async def save_the_same_opinion_later(c: Case) -> None:
    # signing refuses a draft older than the last save, so the check must build though the words are the same
    c.admin.execute("update app.opinions set updated_at = now() where case_id = %s", (c.world.case,))


async def change_expert_name(c: Case) -> None:
    c.admin.execute("update app.people set full_name = 'Dr Zz Changed' where id = %s", (c.world.expert,))


async def change_citation_style(c: Case) -> None:
    c.admin.execute("update app.report_settings set citation_style = 'paragraph' where case_id = %s", (c.world.case,))


async def add_a_template(c: Case) -> None:
    mapping, _ = template_mapping(c.world.combo)
    await save_template(c.storage, c.admin, c.world.expert, mapping)


async def set_a_page_aside(c: Case) -> None:
    mark_page(c.admin, c.world.pages[2], "quarantined", c.world.pages[0])


async def confirm_a_copy(c: Case) -> None:
    mark_page(c.admin, c.world.pages[2], "confirmed copy", c.world.pages[0])


async def suggest_a_copy(c: Case) -> None:
    mark_page(c.admin, c.world.pages[2], "suggested copy", c.world.pages[0])


async def replace_a_page(c: Case) -> None:
    mark_page(c.admin, c.world.pages[2], "replaced", c.world.pages[0])


async def read_a_scanned_page(c: Case) -> None:
    # the appendix counts pages read from an image, so both the call and the page's source are in it
    c.admin.execute("update app.pages set text_source = 'ocr' where id = %s", (c.world.pages[0],))
    c.admin.execute(
        "insert into app.ai_calls (case_id, task_id, model_id, region, prompt_version, input_tokens, output_tokens,"
        " outcome) values (%s, 'ocr.page_read', 'zz', 'zz', 'zz', 1, 1, 'ok')",
        (c.world.case,),
    )


async def find_fewer_pages_than_the_file_said(c: Case) -> None:
    c.admin.execute("update app.documents set pages = 3, pages_declared = 5 where id = %s", (c.world.document,))


async def lose_a_page_read(c: Case) -> None:
    c.reads.rows.discard((c.world.case, c.world.pages[2], 3, c.world.expert))


async def verify_another_fact(c: Case) -> None:
    add_fact(c.admin, c.world.case, c.world.pages[0], status="verified", value="zz another entry")


async def rename_a_records_file(c: Case) -> None:
    c.admin.execute("update app.documents set filename = 'zz-renamed.pdf' where id = %s", (c.world.document,))


async def use_another_kind_of_software_help(c: Case) -> None:
    c.admin.execute(
        "insert into app.ai_calls (case_id, task_id, model_id, region, prompt_version, input_tokens, output_tokens,"
        " outcome) values (%s, 'T-13a', 'zz', 'zz', 'zz', 1, 1, 'ok')",
        (c.world.case,),
    )


async def raise_the_build_format(c: Case) -> None:
    c.monkeypatch.setattr(assembling, "BUILD_FORMAT", assembling.BUILD_FORMAT + 1)


async def change_how_the_files_are_laid_out(c: Case) -> None:
    c.monkeypatch.setattr(report_jobs, "LAYOUT", "zz another layout")


async def forget_what_it_printed(c: Case) -> None:
    with c.admin.transaction():  # a draft built before this was recorded: nothing says it is up to date
        c.admin.execute("set local session_replication_role = replica")
        c.admin.execute("update app.report_builds set printed_sha = null where case_id = %s", (c.world.case,))


@pytest.mark.parametrize(
    "change",
    [
        change_opinion,
        save_the_same_opinion_later,
        change_expert_name,
        change_citation_style,
        add_a_template,
        set_a_page_aside,
        confirm_a_copy,
        suggest_a_copy,
        replace_a_page,
        read_a_scanned_page,
        find_fewer_pages_than_the_file_said,
        lose_a_page_read,
        verify_another_fact,
        rename_a_records_file,
        use_another_kind_of_software_help,
        raise_the_build_format,
        change_how_the_files_are_laid_out,
        forget_what_it_printed,
    ],
)
async def test_a_change_to_what_the_report_prints_makes_exactly_one_new_draft(
    case: Case, change: Callable[[Case], Awaitable[None]]
) -> None:
    await case.check()
    await change(case)
    run = await case.check()
    assert case.versions() == [1, 2] and run["new_draft_no"] == 2
    again = await case.check()
    assert case.versions() == [1, 2] and again["new_draft_no"] is None


async def test_keeping_a_page_that_had_been_a_copy_makes_one_new_draft(case: Case) -> None:
    """Focused review is off, and `draft_out_of_date` does not look at copies: only what is printed tells."""
    await confirm_a_copy(case)
    await case.check()
    with case.admin.transaction():
        case.admin.execute("update app.pages set duplicate_of_page_id = null where id = %s", (case.world.pages[2],))
        case.admin.execute(
            "update app.page_analysis set duplicate_status = 'kept' where page_id = %s", (case.world.pages[2],)
        )
    await case.check()
    await case.check()
    assert case.versions() == [1, 2]


async def test_a_picture_that_can_no_longer_be_opened_makes_one_new_draft(case: Case) -> None:
    w = case.world
    clip = await add_clip(case.admin, case.aconn, case.storage, w)
    await save_opinion(case.aconn, w.case, w.question, f"{CLEAN}\n\n{figure_line(1)}", ready_refs(w))
    case.admin.execute("update app.opinions set clip_refs = %s where case_id = %s", (Jsonb([ref(clip)]), w.case))
    await case.check()
    await case.check()
    assert case.versions() == [1]
    await spoil(case.storage, case.aconn, w, clip, None)
    await case.check()
    await case.check()
    assert case.versions() == [1, 2]


async def test_the_appendix_of_a_focused_review_makes_one_new_draft_when_it_would_say_something_else(
    case: Case,
) -> None:
    w = case.world
    await lose_a_page_read(case)
    case.admin.execute("insert into app.feature_flags (key, scope, enabled) values ('focus_filter', 'cell', true)")
    try:
        await case.check()
        confirm_focus(case.admin, w.case, w.expert)
        await case.check()
        await case.check()
        assert case.versions() == [1, 2], "the appendix came in once"
        serve_page(case.admin, w.pages[2], w.expert)  # opened, not read: the appendix lists it as such
        await case.check()
        await case.check()
        assert case.versions() == [1, 2, 3]
    finally:
        case.admin.execute("delete from app.feature_flags where key = 'focus_filter' and scope = 'cell'")


SAID = "The software checked the wording of my report and pointed out phrases to look at again."


async def methodology_says(c: Case) -> bool:
    client = await c.client_for(c.world.expert)
    found = await client.get(c.world.url("report/paragraphs"), params={"section": "methodology"})
    assert found.status_code == 200, found.text
    return SAID in [p["text"] for p in found.json()["paragraphs"]]


async def press_build(c: Case) -> None:
    async with c.worker_db.job(c.world.case) as conn:
        await report_jobs.build(conn, c.world.case, None)


def with_wording_check(reads: Reads, storage: CaseFileStorage) -> None:
    configure(ReportServices(crypto=CRYPTO, storage=storage, reads=reads, kit=AiKit(cell(), Quiet())))


async def test_the_first_check_after_a_build_makes_no_draft(case: Case, reads: Reads, storage: CaseFileStorage) -> None:
    """A report cannot be signed without the wording check, so the build already says the software checks it: the
    check itself changes nothing that is printed."""
    with_wording_check(reads, storage)
    await press_build(case)
    assert await methodology_says(case)
    made = [(await case.check())["new_draft_no"] for _ in range(3)]
    assert made == [None, None, None] and case.versions() == [1]


async def test_a_build_with_no_wording_check_to_run_does_not_say_there_was_one(case: Case) -> None:
    await press_build(case)
    assert not await methodology_says(case)


async def paused(*_: Any) -> tuple[list[dict[str, Any]], str]:
    return [], "not_run"


async def test_a_check_that_could_not_read_a_rewritten_opinion_checks_a_draft_that_does_not_say_it_did(
    case: Case, reads: Reads, storage: CaseFileStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wording check ran on an earlier draft. What it read then says nothing about this one."""
    with_wording_check(reads, storage)
    assert (await case.check())["passed"] is True
    await change_opinion(case)
    monkeypatch.setattr(report_jobs, "tone_warnings", paused)
    found = await case.check()
    assert found["passed"] is True and found["new_draft_no"] == case.versions()[-1]
    assert not await methodology_says(case)
    assert (await case.check())["new_draft_no"] is None


async def test_a_draft_already_read_stays_as_it_is_when_a_later_check_of_it_cannot_run(
    case: Case, reads: Reads, storage: CaseFileStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its words were read, so what it says stays true: no later answer, or lack of one, changes anything printed."""
    with_wording_check(reads, storage)
    assert (await case.check())["passed"] is True
    before = case.versions()
    monkeypatch.setattr(report_jobs, "tone_warnings", paused)
    found = await case.check()
    assert found["passed"] is True and found["new_draft_no"] is None and case.versions() == before
    assert await methodology_says(case)
    third = await case.check()
    assert third["new_draft_no"] is None and case.versions() == before and await methodology_says(case)
    monkeypatch.undo()
    with_wording_check(reads, storage)
    fourth = await case.check()
    assert fourth["new_draft_no"] is None and case.versions() == before and await methodology_says(case)


async def test_a_check_that_runs_on_a_draft_saying_nothing_of_it_checks_one_that_does(
    case: Case, reads: Reads, storage: CaseFileStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_wording_check(reads, storage)
    with monkeypatch.context() as outage:
        outage.setattr(report_jobs, "tone_warnings", paused)
        await case.check()
        assert not await methodology_says(case)
    found = await case.check()
    assert found["passed"] is True and found["new_draft_no"] == case.versions()[-1]
    assert await methodology_says(case)
    assert (await case.check())["new_draft_no"] is None


async def test_the_first_check_of_a_case_that_cannot_run_the_wording_check_still_passes_a_draft_that_can_be_signed(
    case: Case, reads: Reads, storage: CaseFileStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wording check never blocks: the draft that promised it is replaced by one that does not."""
    with_wording_check(reads, storage)
    await press_build(case)
    monkeypatch.setattr(report_jobs, "tone_warnings", paused)
    found = await case.check()
    assert found["passed"] is True and found["new_draft_no"] == 2 and case.versions() == [1, 2]
    assert not await methodology_says(case)
    assert (await case.check())["new_draft_no"] is None


OPINION_ONLY = "My opinion was sent to the software to have its wording checked while I wrote it."


def used_on_the_opinion_screen(c: Case, outcome: str = "ok") -> None:
    c.admin.execute(
        "insert into app.ai_calls (case_id, task_id, model_id, region, prompt_version, input_tokens, output_tokens,"
        " outcome) values (%s, 'T-15a', 'zz.model', 'eu-west-2', 'zz', 1, 1, %s)",
        (c.world.case, outcome),
    )


async def methodology_lines(c: Case) -> list[str]:
    client = await c.client_for(c.world.expert)
    found = await client.get(c.world.url("report/paragraphs"), params={"section": "methodology"})
    assert found.status_code == 200, found.text
    return [p["text"] for p in found.json()["paragraphs"]]


async def test_the_report_says_the_wording_check_on_the_opinion_screen_was_used_when_its_own_could_not_run(
    case: Case, reads: Reads, storage: CaseFileStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The report never says less than the panel of what was used on the case."""
    used_on_the_opinion_screen(case)
    with_wording_check(reads, storage)
    monkeypatch.setattr(report_jobs, "tone_warnings", paused)
    assert (await case.check())["passed"] is True
    lines = await methodology_lines(case)
    assert OPINION_ONLY in lines and SAID not in lines
    assert (await case.check())["new_draft_no"] is None
    monkeypatch.undo()
    with_wording_check(reads, storage)
    assert (await case.check())["passed"] is True
    lines = await methodology_lines(case)
    assert SAID in lines and OPINION_ONLY not in lines, "the check of the report's own words says both"


def only_words_left(c: Case) -> None:
    """No section of the expert's own, so what the opinion screen holds is all they have written."""
    c.admin.execute("delete from app.report_section_texts where case_id = %s", (c.world.case,))


async def test_an_opinion_on_a_question_taken_out_is_not_words_the_wording_check_would_read(
    case: Case, reads: Reads, storage: CaseFileStorage
) -> None:
    with_wording_check(reads, storage)
    only_words_left(case)
    with case.admin.transaction():
        case.admin.execute("set local session_replication_role = replica")
        case.admin.execute("update app.questions set status = 'suggested' where id = %s", (case.world.question,))
    await case.check()
    made = case.versions()
    assert len(made) == 1 and (await case.check())["new_draft_no"] is None and case.versions() == made
    assert not await methodology_says(case)


async def test_a_picture_that_cannot_be_opened_is_not_words_the_wording_check_would_read(
    case: Case, reads: Reads, storage: CaseFileStorage
) -> None:
    w = case.world
    with_wording_check(reads, storage)
    clip = await add_clip(case.admin, case.aconn, case.storage, w)
    only_words_left(case)
    await save_opinion(case.aconn, w.case, w.question, figure_line(1), [])
    case.admin.execute("update app.opinions set clip_refs = %s where case_id = %s", (Jsonb([ref(clip)]), w.case))
    await spoil(case.storage, case.aconn, w, clip, None)
    await case.check()
    made = case.versions()
    assert len(made) == 1 and (await case.check())["new_draft_no"] is None and case.versions() == made
    assert not await methodology_says(case)


EARLIER = "An earlier draft of this report was sent to the software to have its wording checked."


def questions_are(c: Case, status: str) -> None:
    """Reopened by new instructions (their opinions stop printing), or confirmed again."""
    with c.admin.transaction():
        c.admin.execute("set local session_replication_role = replica")
        c.admin.execute("update app.questions set status = %s where id = %s", (status, c.world.question))


@pytest.mark.parametrize("sections", ["no other words", "other words"])
async def test_a_check_that_did_not_read_every_paragraph_now_printed_does_not_count(
    case: Case, reads: Reads, storage: CaseFileStorage, monkeypatch: pytest.MonkeyPatch, sections: str
) -> None:
    """With the question reopened the check reads nothing, or only the written sections. The saved writing is the same
    once it is confirmed again, but the opinion printed then was never read."""
    if sections == "no other words":
        only_words_left(case)
    with_wording_check(reads, storage)
    questions_are(case, "suggested")
    await case.check()
    questions_are(case, "confirmed")
    monkeypatch.setattr(report_jobs, "tone_warnings", paused)
    await case.check()
    assert not await methodology_says(case)


async def test_an_earlier_drafts_wording_check_is_still_said_when_this_drafts_could_not_run(
    case: Case, reads: Reads, storage: CaseFileStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The panel lists it, so the report does too."""
    with_wording_check(reads, storage)
    assert (await case.check())["passed"] is True
    await change_opinion(case)
    monkeypatch.setattr(report_jobs, "tone_warnings", paused)
    assert (await case.check())["passed"] is True
    lines = await methodology_lines(case)
    assert EARLIER in lines and SAID not in lines and OPINION_ONLY not in lines
    assert (await case.check())["new_draft_no"] is None


class Unusable(Quiet):
    async def invoke(self, request: ModelRequest) -> ModelResponse:
        return ModelResponse(output={"issues": "none"}, input_tokens=100, output_tokens=10)


def claims_a_check(lines: list[str]) -> bool:
    return any("checked the wording" in line or "pointed out" in line for line in lines)


async def test_an_answer_nobody_could_use_is_said_as_words_sent_and_no_more(
    case: Case, reads: Reads, storage: CaseFileStorage
) -> None:
    configure(ReportServices(crypto=CRYPTO, storage=storage, reads=reads, kit=AiKit(cell(), Unusable())))
    found = await case.check()
    assert found["passed"] is True and found["warnings_status"] == "not_run"
    lines = await methodology_lines(case)
    assert EARLIER in lines and not claims_a_check(lines)


async def test_an_unusable_answer_on_the_opinion_screen_is_said_as_words_sent_and_no_more(case: Case) -> None:
    used_on_the_opinion_screen(case, "invalid_output")
    await case.check()
    lines = await methodology_lines(case)
    assert OPINION_ONLY in lines and not claims_a_check(lines)


class Counting:
    """The case's crypto, noting what each text it opens is for."""

    def __init__(self) -> None:
        self.opened: list[str] = []

    async def decrypt(self, conn: Any, case_id: uuid.UUID, blob: bytes, *, purpose: str = "") -> bytes:
        self.opened.append(purpose)
        return await CRYPTO.decrypt(conn, case_id, blob, purpose=purpose)


async def test_finding_what_a_check_read_opens_only_the_experts_sections_of_the_newest_draft_that_holds_it(
    case: Case, reads: Reads, storage: CaseFileStorage
) -> None:
    with_wording_check(reads, storage)
    await case.check()
    await change_opinion(case)
    await case.check()
    assert case.versions() == [1, 2]
    pack = default_library().combine(*LAUNCH.codes)
    rows = case.admin.execute(
        "select p.text from app.report_paragraphs p join app.report_versions v on v.id = p.report_version_id"
        " where v.case_id = %s and v.version_no = 2 and p.section = any(%s)",
        (case.world.case, ["opinion", *assembling.writable_keys(pack)]),
    ).fetchall()
    newest = [
        (await CRYPTO.decrypt(case.aconn, case.world.case, bytes(r[0]), purpose=assembling.PARAGRAPH_PURPOSE)).decode()
        for r in rows
    ]
    wanted = [text for text in newest if "Then reviewed" in text]
    assert wanted, "the rewritten words are only in the newest draft"
    counting = Counting()
    async with case.worker_db.job(case.world.case) as conn:
        assert await report_checks.read_by_a_check(
            conn,
            case.world.case,
            pack,
            counting,
            wanted,  # type: ignore[arg-type]
        )
    assert len(counting.opened) == len(newest)


async def test_a_draft_made_as_the_page_is_reloaded_is_still_named_by_the_check_that_follows(
    case: Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The draft is built, the page is reloaded during its check and asks again: the second run is the one the expert
    ends up looking at, so it names the draft too. The check after that says nothing."""
    await case.check()
    await change_opinion(case)
    first, real, second = await case.ask(), report_jobs.check, []

    async def reloaded(conn: Any, case_id: uuid.UUID, job_id: uuid.UUID | None) -> Any:
        if job_id == first:
            second.append(await case.ask())
        return await real(conn, case_id, job_id)

    monkeypatch.setattr(report_jobs, "check", reloaded)
    case.admin.execute("update app.jobs set status = 'running' where id = %s", (first,))
    await case.run(first)
    assert (await case.latest())["new_draft_no"] == 2
    case.admin.execute("update app.jobs set status = 'done', finished_at = now() where id = %s", (first,))
    assert second[0] != first
    await case.run(second[0])
    assert (await case.latest())["new_draft_no"] == 2 and case.versions() == [1, 2]
    case.admin.execute("update app.jobs set status = 'running' where id = %s", (second[0],))
    case.admin.execute("update app.jobs set status = 'done', finished_at = now() where id = %s", (second[0],))
    assert (await case.check())["new_draft_no"] is None


async def test_a_draft_whose_check_failed_for_good_is_named_by_the_next_check(
    case: Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    await case.check()
    await change_opinion(case)
    job, real = await case.ask(), report_jobs.check

    async def broken(*args: Any) -> Any:
        raise RuntimeError

    monkeypatch.setattr(report_jobs, "check", broken)
    with pytest.raises(RuntimeError):
        await case.run(job)
    monkeypatch.setattr(report_jobs, "check", real)
    case.admin.execute("update app.jobs set status = 'running' where id = %s", (job,))
    case.admin.execute("update app.jobs set status = 'failed', finished_at = now() where id = %s", (job,))
    assert case.versions() == [1, 2]
    assert (await case.check())["new_draft_no"] == 2
    assert (await case.check())["new_draft_no"] is None and case.versions() == [1, 2]


async def test_a_check_run_again_by_the_queue_does_not_build_twice(case: Case) -> None:
    job = await case.ask()
    await case.run(job)
    await change_opinion(case)  # even with a change since: this job has had its build
    await case.run(job)
    assert case.versions() == [1]


async def test_an_older_draft_is_never_checked_in_place_of_the_newest_version(case: Case) -> None:
    """A signed (or withdrawn) version is newer than a draft that happens to print what the report would print now."""
    await case.check()
    with case.admin.transaction():
        case.admin.execute("set local session_replication_role = replica")
        case.admin.execute(
            "insert into app.report_versions (case_id, version_no, type, display_name, status, locked_at)"
            " values (%s, 2, 'main', 'zz', 'locked', now())",
            (case.world.case,),
        )
    run = await case.check()
    assert case.versions() == [1, 2, 3] and run["new_draft_no"] == 3


async def test_a_check_without_build_names_no_draft_and_the_build_button_always_builds(
    case: Case, worker_db: Database
) -> None:
    from app.features.report.jobs import build_report

    await case.check()
    client = await case.client_for(case.world.expert)
    queued = await client.post(case.world.url("report/build"))
    await build_report(JobContext(worker_db, uuid.UUID(queued.json()["job_id"]), case.world.case, "build_report", 1))
    assert case.versions() == [1, 2]
    plain = await client.post(case.world.url("report/final-check"))
    await case.run(uuid.UUID(plain.json()["job_id"]))
    assert case.versions() == [1, 2] and (await case.latest())["new_draft_no"] is None
