"""Slice F, R4-01 and R4-02: what is signed is what was checked. A change of the expert's printed name, or of any
writing, after the final check asks for the check again. The route functions run here on the app's own database
role (row-level security applies), so these need no sign-in service."""

from __future__ import annotations

import copy
import datetime as dt
import io
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any, cast

import anyio
import docx
import psycopg
import pytest
from psycopg.types.json import Jsonb

import app.main  # noqa: F401 - every slice registers its entry points (the answered count is slice E's)
from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.core.ai.kit import AiKit
from app.core.auth.access import CaseAccess, check_case_access
from app.core.contracts import opinions
from app.core.contracts.wording_lock import try_hold_for_signing
from app.core.db import Database
from app.core.errors import ApiError
from app.core.jobs import JobContext
from app.core.packs import MergedPack, default_library
from app.core.storage import CaseFileStorage
from app.features.report import checks as report_checks
from app.features.report import jobs as report_jobs
from app.features.report import routes_serve, routes_sign, signing, words
from app.features.report.assemble import SECTION_PURPOSE
from app.features.report.jobs import build as build_draft
from app.features.report.jobs import check, final_check
from app.features.report.routes_build import report
from app.features.report.routes_final_check import latest_final_check, run_final_check
from app.features.report.routes_serve import ServeIn, WithdrawIn, serve_version, withdraw_version
from app.features.report.routes_sign import SignIn, sign_report
from app.features.report.services import ReportServices, configure
from app.features.report.words import word
from tests.fixtures.report.world import (
    CRYPTO,
    Reads,
    World,
    body_paragraphs,
    build,
    make_ready,
    store_signature,
)
from tests.support.ai import CELL_ENV, cell
from tests.support.db import scope_for
from tests.support.files import local_storage
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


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
async def storage() -> AsyncIterator[CaseFileStorage]:
    store = await local_storage()
    yield store
    await store.aclose()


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


class Case:
    """A case whose latest draft passed a current final check, driven through the route functions."""

    def __init__(
        self,
        world: World,
        api_db: Database,
        worker_db: Database,
        admin: psycopg.Connection,
        reads: Reads,
        storage: CaseFileStorage,
    ) -> None:
        self.world, self.api_db, self.worker_db, self.admin = world, api_db, worker_db, admin
        self.reads, self.storage = reads, storage
        self.pack: MergedPack = default_library().combine(*world.combo.codes)

    async def check(self) -> None:
        """ "Check my report": build, then check."""
        async with self.api_db.request(scope_for(self.world.expert)) as conn:
            queued = await run_final_check(self.world.case, cast(CaseAccess, None), conn, build=True)
        await final_check(JobContext(self.worker_db, queued.job_id, self.world.case, "final_check", 1))
        self.admin.execute("update app.jobs set status = 'running' where id = %s", (queued.job_id,))
        self.admin.execute("update app.jobs set status = 'done', finished_at = now() where id = %s", (queued.job_id,))

    async def another_draft(self) -> None:
        """A new draft though nothing changed, as the Build button makes, then checked: a check alone would keep the
        draft there is (ROUGH-016)."""
        async with self.worker_db.job(self.world.case) as conn:
            await build_draft(conn, self.world.case, None)
        await self.check()

    async def latest(self, person: uuid.UUID | None = None) -> Any:
        async with self.api_db.request(scope_for(person or self.world.expert)) as conn:
            access = await check_case_access(conn, self.world.case, "case.view_content")
            return await latest_final_check(self.world.case, access, conn, CRYPTO, self.pack)

    async def sign(self) -> Any:
        async with self.api_db.request(scope_for(self.world.expert)) as conn:
            body = SignIn(declaration_confirmed=True)
            return await sign_report(
                self.world.case, body, cast(CaseAccess, None), conn, CRYPTO, self.storage, self.reads, self.pack
            )

    async def refused(self) -> str:
        with pytest.raises(ApiError) as refused:
            await self.sign()
        return refused.value.code

    async def signed_lines(self, aconn: psycopg.AsyncConnection) -> list[str]:
        version = (await self.sign()).version
        row = self.admin.execute("select docx_path from app.report_versions where id = %s", (version.id,)).fetchone()
        assert row is not None
        data = await CRYPTO.decrypt(aconn, self.world.case, await self.storage.get(row[0]), purpose=row[0])
        return [p.text for p in docx.Document(io.BytesIO(data)).paragraphs]


@pytest.fixture
async def ready(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    api_db: Database,
    worker_db: Database,
    combo: Combo,
    reads: Reads,
    storage: CaseFileStorage,
) -> Case:
    world = build(seed, admin, combo, reads)
    await make_ready(seed, admin, aconn, world, reads)
    await store_signature(storage, admin, world)
    case = Case(world, api_db, worker_db, admin, reads, storage)
    await case.check()
    run = await case.latest()
    assert run.ready, [r.key for r in run.failed]
    return case


def rename(case: Case, name: str) -> None:
    case.admin.execute("update app.people set full_name = %s where id = %s", (name, case.world.expert))


# R4-01 (decided 23 Dec): the printed name is part of what is checked -------------------------------------------


async def test_a_changed_name_asks_for_the_check_again(ready: Case) -> None:
    rename(ready, "Zed Quill")
    assert await ready.refused() == "final_check_needed"
    run = await ready.latest()
    assert run.current is False and run.ready is False


async def test_the_title_page_and_signature_block_carry_the_same_name(
    ready: Case, aconn: psycopg.AsyncConnection
) -> None:
    rename(ready, "Zed Quill")
    await ready.check()
    lines = await ready.signed_lines(aconn)
    assert word(ready.pack.language, "title_expert", name="Zed Quill") in lines
    assert "Zed Quill" in lines, "the signature block"
    assert not [line for line in lines if "Test Person" in line]


# R4-02: writing changed after the check is not what was checked ------------------------------------------------


@pytest.mark.parametrize("table", ["opinions", "report_section_texts"])
async def test_writing_changed_after_the_check_refuses_signing_and_is_not_current(ready: Case, table: str) -> None:
    ready.admin.execute(
        f"update app.{table} set updated_at = now() + interval '1 second' where case_id = %s",  # noqa: S608
        (ready.world.case,),
    )
    assert await ready.refused() == "final_check_needed"
    run = await ready.latest()
    assert run.current is False and run.ready is False


@pytest.mark.parametrize(
    ("table", "purpose"), [("opinions", opinions.BODY_PURPOSE), ("report_section_texts", SECTION_PURPOSE)]
)
async def test_other_words_saved_under_an_earlier_time_still_refuse_signing(
    ready: Case, aconn: psycopg.AsyncConnection, table: str, purpose: str
) -> None:
    """R6-04: both times are transaction starts, so a save still in flight as the build starts carries an earlier
    one than the draft's. The words are compared, not the times."""
    w = ready.world
    sealed = await CRYPTO.encrypt(aconn, w.case, b"Other words altogether.", purpose=purpose)
    ready.admin.execute(f"update app.{table} set body = %s where case_id = %s", (sealed, w.case))  # noqa: S608
    # the draft is dated after the save (the opinions table stamps its own time, so the draft's is the one moved)
    ready.admin.execute(
        "update app.report_versions set created_at = now() + interval '1 minute' where case_id = %s", (w.case,)
    )
    assert await ready.refused() == "final_check_needed"
    run = await ready.latest()
    assert run.current is False and run.ready is False


async def test_an_unchanged_case_reads_as_current_to_everyone_who_may_see_it(ready: Case) -> None:
    w = ready.world
    for person in (w.expert, w.co_expert, w.assistant, w.viewer):
        assert (await ready.latest(person)).current is True, person


async def test_the_court_number_and_the_conflicts_section_are_printed_and_checked(
    ready: Case, aconn: psycopg.AsyncConnection
) -> None:
    w = ready.world
    ready.admin.execute("update app.cases set court_number = 'ZZ-44/7' where id = %s", (w.case,))
    await ready.check()
    row = ready.admin.execute(
        "select docx_path from app.report_versions where case_id = %s order by version_no desc limit 1", (w.case,)
    ).fetchone()
    assert row is not None
    data = await CRYPTO.decrypt(aconn, w.case, await ready.storage.get(row[0]), purpose=row[0])
    paragraphs = body_paragraphs(data)
    assert f"{ready.pack.term('court_number')}: ZZ-44/7" in [text for _, text, _ in paragraphs]
    declared = [text for _, text, tag in paragraphs if tag == "section:declarations"]
    at = declared.index(ready.pack.conflicts_wording()["heading"])
    assert declared[at + 1] == ready.pack.conflicts()["statement"]["none"]  # what the screen showed (R6-02)
    ready.admin.execute("update app.cases set court_number = 'ZZ-45/7' where id = %s", (w.case,))
    assert await ready.refused() == "final_check_needed"
    assert (await ready.latest()).current is False


# a thing to look at that turned up after the check was never decided ------------------------------------------


def add_finding(case: Case) -> uuid.UUID:
    """What a re-run of the "Things to look at" checks does: a new open finding that nobody has decided."""
    row = case.admin.execute(
        "insert into app.findings (case_id, check_key, rule, evidence_fact_ids, evidence_page_ids, pack_version)"
        " select case_id, 'found_later', rule, evidence_fact_ids, evidence_page_ids, pack_version from app.findings"
        " where case_id = %s limit 1 returning id",
        (case.world.case,),
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


async def test_a_finding_made_after_the_check_refuses_signing_and_is_not_current(ready: Case) -> None:
    add_finding(ready)
    assert await ready.refused() == "final_check_needed"
    w = ready.world
    for person in (w.expert, w.viewer):
        run = await ready.latest(person)
        assert run.current is False and run.ready is False, person
    await ready.check()
    assert [r.key for r in (await ready.latest()).failed] == ["findings_decided"]
    assert (await ready.latest()).current is True, "the new check knows about it"


async def test_a_finding_made_while_the_report_is_being_signed_is_not_sealed_over(
    ready: Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = routes_sign.frozen  # type: ignore[attr-defined]

    async def slow(*args: Any, **kwargs: Any) -> Any:
        add_finding(ready)  # committed by another session after the first look, before the seal
        return await real(*args, **kwargs)

    monkeypatch.setattr(routes_sign, "frozen", slow)
    assert await ready.refused() == "final_check_needed"
    row = ready.admin.execute(
        "select count(*) from app.report_versions where case_id = %s and status <> 'draft'", (ready.world.case,)
    ).fetchone()
    assert row == (0,)


# FR-08, FR-09: a draft or a check made before the wording changed is out of date ------------------------------


def older_draft(case: Case, marker: str | None, *, signed: bool = True) -> None:
    """The latest draft as an earlier version of the builder left it (no marker: built before there was one)."""
    case.admin.execute(
        "update app.report_builds b set builder_version = %s from app.report_versions v"
        " where v.id = b.report_version_id and b.case_id = %s and (%s or v.locked_at is null)",
        (marker, case.world.case, signed),
    )


async def on_screen(case: Case, person: uuid.UUID | None = None) -> Any:
    async with case.api_db.request(scope_for(person or case.world.expert)) as conn:
        access = await check_case_access(conn, case.world.case, "case.view_content")
        return await report(case.world.case, access, conn, case.pack, CRYPTO)


@pytest.mark.parametrize("marker", [None, "an older one"])
async def test_a_draft_made_by_an_older_builder_is_out_of_date_until_built_again(
    ready: Case, marker: str | None
) -> None:
    assert (await on_screen(ready)).older_wording is False
    older_draft(ready, marker)
    assert await ready.refused() == "final_check_needed"
    w = ready.world
    for person in (w.expert, w.viewer):
        run = await ready.latest(person)
        assert run.current is False and run.ready is False, person
        assert (await on_screen(ready, person)).older_wording is True
    await ready.check()
    assert (await ready.latest()).ready is True and (await on_screen(ready)).older_wording is False


async def test_checking_a_draft_made_by_an_older_builder_says_why_to_build_it_again(ready: Case) -> None:
    older_draft(ready, None)
    async with ready.worker_db.job(ready.world.case) as conn:
        await check(conn, ready.world.case, None)
    [failed] = [r for r in (await ready.latest()).failed if r.key == "draft_current"]
    assert failed.code == "older_wording" and failed.fix is not None
    assert (failed.fix.screen, failed.fix.item) == ("S16", "build")


async def test_a_signed_report_made_by_an_older_builder_is_left_as_it_is(ready: Case) -> None:
    """Rule 8: a locked version is never rewritten, and nothing asks for it to be built again."""
    await ready.sign()
    ready.admin.execute("set session_replication_role = replica")  # signed before there was a marker
    older_draft(ready, None)
    ready.admin.execute("set session_replication_role = default")
    ready.pack = reworded(ready.pack)  # the wording moves on after signing
    assert (await ready.latest()).current is True
    assert (await on_screen(ready)).older_wording is False


async def test_a_served_report_never_asks_for_a_later_draft_to_be_built_again(ready: Case) -> None:
    """The way to build it again is gone once the report is served, so nothing asks for it."""
    signed = (await ready.sign()).version
    await ready.check()
    older_draft(ready, None, signed=False)
    assert (await on_screen(ready)).older_wording is True
    serve(ready, signed.id)
    assert (await on_screen(ready)).older_wording is False


@pytest.mark.parametrize("moved", ["wording", "layout"])
async def test_a_draft_built_before_a_release_changed_what_it_prints_cannot_be_signed(
    ready: Case, monkeypatch: pytest.MonkeyPatch, moved: str
) -> None:
    """Signing compares the whole marker the draft was built with: the standard words, and the code that lays the
    files out (no `BUILD_FORMAT` to remember)."""
    if moved == "wording":
        monkeypatch.setitem(words._WORDS["en"], "no_tasks", "Said in other words.")
    else:
        monkeypatch.setattr(report_checks, "LAYOUT", "zz another layout", raising=False)
    assert await ready.refused() == "final_check_needed"
    assert (await on_screen(ready)).older_wording is True
    await ready.check()
    assert (await ready.sign()).version


HELPED = "The software checked the wording of my report and pointed out phrases to look at again."


async def signed_body(case: Case, aconn: psycopg.AsyncConnection) -> list[str]:
    """The signed report's section text, which sits in content controls (`signed_lines` sees the headings only)."""
    version = (await case.sign()).version
    row = case.admin.execute("select docx_path from app.report_versions where id = %s", (version.id,)).fetchone()
    assert row is not None
    data = await CRYPTO.decrypt(aconn, case.world.case, await case.storage.get(row[0]), purpose=row[0])
    return [text for _, text, _ in body_paragraphs(data)]


def forget_the_wording_checks(case: Case) -> None:
    """As a case the final check has never looked at."""
    with case.admin.transaction():
        case.admin.execute("set local session_replication_role = replica")
        case.admin.execute("delete from app.ai_calls where case_id = %s", (case.world.case,))
        case.admin.execute("delete from app.final_check_runs where case_id = %s", (case.world.case,))


async def could_not_run(*_: Any) -> tuple[list[dict[str, Any]], str]:
    return [], "not_run"


async def test_a_report_is_not_signed_saying_its_wording_was_checked_when_it_was_not(
    ready: Case, aconn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    forget_the_wording_checks(ready)
    monkeypatch.setattr(report_jobs, "tone_warnings", could_not_run)
    await ready.another_draft()  # built expecting the check, which then could not run
    lines = await signed_body(ready, aconn)
    assert len(lines) > 10 and HELPED not in lines


async def test_a_report_is_not_signed_leaving_out_a_wording_check_that_ran(
    ready: Case, aconn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    forget_the_wording_checks(ready)
    with monkeypatch.context() as outage:
        outage.setattr(report_jobs, "tone_warnings", could_not_run)
        await ready.check()
        await ready.another_draft()  # built after the failure: says nothing of a wording check
    await ready.check()  # the service is back and reads the wording
    assert HELPED in await signed_body(ready, aconn)


async def test_a_draft_saying_nothing_of_wording_help_the_panel_lists_cannot_be_signed_until_checked_again(
    ready: Case, aconn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The report's check could not run and logged nothing; then the opinion screen's wording check was used."""
    forget_the_wording_checks(ready)
    monkeypatch.setattr(report_jobs, "tone_warnings", could_not_run)
    await ready.another_draft()  # rebuilt to say nothing, and its check passes
    ready.admin.execute(
        "insert into app.ai_calls (case_id, task_id, model_id, region, prompt_version, input_tokens, output_tokens,"
        " outcome) values (%s, 'T-15a', 'zz.model', 'eu-west-2', 'zz', 1, 1, 'ok')",
        (ready.world.case,),
    )
    assert await ready.refused() == "final_check_needed"
    await ready.check()
    assert any("sent to the software" in line for line in await signed_body(ready, aconn))


SENT_OPINION = "My opinion was sent to the software to have its wording checked while I wrote it."
SENT_EARLIER = "An earlier draft of this report was sent to the software to have its wording checked."


class NobodyCouldUse(Answering):
    async def invoke(self, request: ModelRequest) -> ModelResponse:
        return ModelResponse(output={"issues": "none"}, input_tokens=100, output_tokens=10)


def unusable_answers(case: Case) -> None:
    configure(
        ReportServices(
            crypto=CRYPTO, storage=case.storage, reads=case.reads, kit=AiKit(cell(), NobodyCouldUse())
        )
    )


def opinion_screen_used(case: Case) -> None:
    case.admin.execute(
        "insert into app.ai_calls (case_id, task_id, model_id, region, prompt_version, input_tokens, output_tokens,"
        " outcome) values (%s, 'T-15a', 'zz.model', 'eu-west-2', 'zz', 1, 1, 'ok')",
        (case.world.case,),
    )


async def test_both_kinds_of_words_sent_are_said_when_both_were(
    ready: Case, aconn: psycopg.AsyncConnection
) -> None:
    """The opinion screen's check covers the opinion only; the report's check sent the written sections too."""
    forget_the_wording_checks(ready)
    opinion_screen_used(ready)
    unusable_answers(ready)
    await ready.another_draft()
    lines = await signed_body(ready, aconn)
    assert SENT_OPINION in lines and SENT_EARLIER in lines and HELPED not in lines


async def test_the_opinion_screen_used_after_a_draft_that_says_only_the_other_is_not_left_out(
    ready: Case, aconn: psycopg.AsyncConnection
) -> None:
    forget_the_wording_checks(ready)
    unusable_answers(ready)
    await ready.another_draft()  # says an earlier draft was sent, and its check passes
    opinion_screen_used(ready)  # no word changed
    run = await ready.latest()
    assert run.current is False and run.ready is False, "the screen asks for the check before it offers signing"
    assert await ready.refused() == "final_check_needed"
    await ready.check()
    lines = await signed_body(ready, aconn)
    assert SENT_OPINION in lines and SENT_EARLIER in lines


async def test_wording_help_used_while_the_pictures_are_read_is_not_signed_over(
    ready: Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    forget_the_wording_checks(ready)
    monkeypatch.setattr(report_jobs, "tone_warnings", could_not_run)
    await ready.another_draft()  # says nothing of wording help, and none is listed
    printed_figures = signing.printed_figures

    async def meanwhile(conn: Any, version_id: uuid.UUID) -> Any:
        opinion_screen_used(ready)  # committed after signing first looked
        return await printed_figures(conn, version_id)

    monkeypatch.setattr(routes_sign, "printed_figures", meanwhile)
    assert await ready.refused() == "final_check_needed"


async def test_signing_is_refused_while_an_opinion_check_is_with_the_model(
    ready: Case, aconn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check's call is stored only when it answers: signing may not slip in between."""
    from app.core.contracts.wording_lock import hold_for_a_check

    forget_the_wording_checks(ready)
    monkeypatch.setattr(report_jobs, "tone_warnings", could_not_run)
    await ready.another_draft()  # says nothing of wording help, and none is listed
    async with ready.api_db.request(scope_for(ready.world.expert)) as checking:
        await hold_for_a_check(checking, ready.world.case)
        assert await ready.refused() == "final_check_needed"
        opinion_screen_used(ready)  # the answer arrives
    assert await ready.refused() == "final_check_needed", "the draft says less than the panel now"
    await ready.check()
    assert SENT_OPINION in await signed_body(ready, aconn)


async def test_signing_is_refused_while_a_final_check_is_with_the_model(ready: Case) -> None:
    said: list[str] = []

    class SigningMeanwhile(Answering):
        async def invoke(self, request: ModelRequest) -> ModelResponse:
            try:
                await ready.sign()
                said.append("signed")
            except ApiError as refused:
                said.append(refused.code)
            return await super().invoke(request)

    configure(
        ReportServices(
            crypto=CRYPTO, storage=ready.storage, reads=ready.reads, kit=AiKit(cell(), SigningMeanwhile())
        )
    )
    with anyio.fail_after(60):
        await ready.check()  # nothing changed: the run before it passed, and this one is with the model
    assert said == ["final_check_needed"]
    assert (await ready.sign()).version


async def test_a_final_check_that_reaches_the_words_after_the_seal_leaves_the_signed_report_alone(
    ready: Case, aconn: psycopg.AsyncConnection
) -> None:
    """The check is still gathering when the expert signs: it waits for the seal, then asks no model and writes no
    run, so the panel cannot come to list help the locked report never mentions."""
    admin, case_id = ready.admin, ready.world.case

    def state() -> list[Any]:
        return [
            admin.execute(sql, (case_id,)).fetchall()
            for sql in (
                "select task_id, count(*) from app.ai_calls where case_id = %s group by task_id order by task_id",
                "select count(*) from app.final_check_runs where case_id = %s",
                "select id, version_no from app.report_versions where case_id = %s order by version_no",
            )
        ]

    before = state()
    waiting = "select count(*) from pg_locks where locktype = 'advisory' and not granted"
    with anyio.fail_after(60):
        async with anyio.create_task_group() as tasks:
            async with ready.api_db.request(scope_for(ready.world.expert)) as sealing:
                assert await try_hold_for_signing(sealing, case_id)
                tasks.start_soon(ready.check)
                while (await (await aconn.execute(waiting)).fetchone() or (0,))[0] == 0:
                    await anyio.sleep(0.05)
                signed = await routes_sign.sign_report(
                    case_id,
                    SignIn(declaration_confirmed=True),
                    cast(CaseAccess, None),
                    sealing,
                    CRYPTO,
                    ready.storage,
                    ready.reads,
                    ready.pack,
                )
                sealed = "select status, sha256 from app.report_versions where id = %s"
                at_the_seal = await (await sealing.execute(sealed, (signed.version.id,))).fetchone()
    assert state() == before, "no model was asked, no run written and no draft made"
    assert admin.execute(sealed, (signed.version.id,)).fetchone() == at_the_seal


async def test_signing_waits_for_a_change_of_the_focused_review_choice(
    ready: Case, aconn: psycopg.AsyncConnection
) -> None:
    """Switching focused review on or off takes this lock to the end of its request (`put_focus_choice`): none can
    commit between signing's last look at what was read and the seal."""
    waiting = "select count(*) from pg_locks where locktype = 'advisory' and not granted"
    signed: list[bool] = []

    async def sign() -> None:
        signed.append(bool((await ready.sign()).version))

    with anyio.fail_after(60):
        async with anyio.create_task_group() as tasks:
            async with ready.api_db.request(scope_for(ready.world.expert)) as choosing:
                await choosing.execute(
                    "select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"focus_choice:{ready.world.case}",)
                )
                tasks.start_soon(sign)
                while not signed and (await (await aconn.execute(waiting)).fetchone() or (0,))[0] == 0:
                    await anyio.sleep(0.05)
                assert signed == [], "signed while the choice was being changed"
    assert signed == [True]


def reworded(pack: MergedPack) -> MergedPack:
    """The case's pack after a release that names one of its checks in other words."""
    other = copy.deepcopy(pack)
    checks = other._files.setdefault("final_checks.yaml", {}).setdefault("checks", [])
    checks[:1] = [{**(checks[0] if checks else {"key": "page_limit"}), "text": "Said in other words"}]
    return other


async def test_a_check_that_shows_the_packs_old_words_is_run_again(ready: Case) -> None:
    ready.pack = reworded(ready.pack)
    assert await ready.refused() == "final_check_needed"
    for person in (ready.world.expert, ready.world.viewer):
        run = await ready.latest(person)
        assert run.current is False and run.ready is False, person


def asks_for_more(pack: MergedPack) -> MergedPack:
    """The case's pack after a release that requires one more thing in the report."""
    other = copy.deepcopy(pack)
    items = other._files["report.yaml"]["required_contents"]
    items.append({**items[0], "key": "zz_added"})
    assert len(other.compliance_checklist()["items"]) == len(pack.compliance_checklist()["items"]) + 1
    return other


def allows_fewer_pages(pack: MergedPack) -> MergedPack:
    """The case's pack after a release that lowers the report's page limit."""
    other = copy.deepcopy(pack)
    other._files["report.yaml"]["page_limit"] = {k: v - 1 for k, v in pack.page_limits().items()}
    assert other.compliance_checklist()["page_limit"] != pack.compliance_checklist()["page_limit"]
    return other


@pytest.mark.parametrize("release", [asks_for_more, allows_fewer_pages])
async def test_a_check_made_under_the_packs_earlier_rules_is_run_again(
    ready: Case, release: Callable[[MergedPack], MergedPack]
) -> None:
    ready.pack = release(ready.pack)
    assert await ready.refused() == "final_check_needed"
    for person in (ready.world.expert, ready.world.viewer):
        run = await ready.latest(person)
        assert run.current is False and run.ready is False, person


async def test_a_check_stored_without_the_rules_it_used_is_run_again(ready: Case) -> None:
    ready.admin.execute("update app.final_check_runs set rules_sha = null where case_id = %s", (ready.world.case,))
    assert await ready.refused() == "final_check_needed"
    assert (await ready.latest()).current is False


async def test_a_signed_report_keeps_the_rules_it_was_checked_under(ready: Case) -> None:
    await ready.sign()
    ready.pack = asks_for_more(ready.pack)
    assert (await ready.latest()).current is True


async def test_a_check_made_before_one_of_todays_checks_existed_is_run_again(ready: Case) -> None:
    row = ready.admin.execute(
        "select id, results from app.final_check_runs where case_id = %s order by at desc limit 1", (ready.world.case,)
    ).fetchone()
    assert row is not None
    fewer = [r for r in row[1] if r["key"] != "conflicts_declared"]
    ready.admin.execute(
        "insert into app.final_check_runs (case_id, report_version_id, results, warnings, warnings_status, passed,"
        " pack_versions, rules_sha, at) select case_id, report_version_id, %s, warnings, warnings_status, passed,"
        " pack_versions, rules_sha, now() + interval '1 second' from app.final_check_runs where id = %s",
        (Jsonb(fewer), row[0]),
    )
    assert await ready.refused() == "final_check_needed"
    assert (await ready.latest()).current is False


# rule 8: once a report is served, no draft left over from before can become a second one ----------------------


def serve(case: Case, version_id: uuid.UUID) -> None:
    case.admin.execute("update app.report_versions set status = 'served' where id = %s", (version_id,))


async def check_only(case: Case) -> uuid.UUID | None:
    """The final check as the job runs it, on the latest draft and without a build."""
    async with case.worker_db.job(case.world.case) as conn:
        return await check(conn, case.world.case, None)


async def check_refused(case: Case) -> str:
    with pytest.raises(ApiError) as refused:
        async with case.api_db.request(scope_for(case.world.expert)) as conn:
            await run_final_check(case.world.case, cast(CaseAccess, None), conn, build=False)
    return refused.value.code


def locked(case: Case) -> list[uuid.UUID]:
    rows = case.admin.execute(
        "select id from app.report_versions where case_id = %s and locked_at is not null", (case.world.case,)
    ).fetchall()
    return [r[0] for r in rows]


async def test_a_draft_older_than_the_served_report_can_be_neither_checked_nor_signed(ready: Case) -> None:
    await ready.another_draft()  # a second draft; the first one stays a draft for good
    signed = (await ready.sign()).version
    assert await check_only(ready) is not None, "the older draft passes the check while nothing is served"
    serve(ready, signed.id)
    assert await ready.refused() == "not_built"
    assert await check_refused(ready) == "not_built"
    assert await check_only(ready) is None, "a check queued before serving has nothing left to check"
    assert locked(ready) == [signed.id]


async def test_a_draft_built_between_signing_and_serving_cannot_be_signed_after(ready: Case) -> None:
    signed = (await ready.sign()).version
    await ready.check()
    serve(ready, signed.id)
    assert await ready.refused() == "not_built"
    assert await check_refused(ready) == "not_built"
    assert locked(ready) == [signed.id]


async def test_a_report_served_while_another_draft_is_being_signed_wins(
    ready: Case, aconn: psycopg.AsyncConnection
) -> None:
    signed = (await ready.sign()).version
    await ready.check()
    outcome: list[str] = []

    async def sign() -> None:
        try:
            await ready.sign()
            outcome.append("signed")
        except ApiError as refused:
            outcome.append(refused.code)

    async with anyio.create_task_group() as tasks:
        with ready.admin.transaction():  # served in another session, not committed yet
            serve(ready, signed.id)
            tasks.start_soon(sign)
            for _ in range(100):  # until signing waits for that session (or has gone ahead without it)
                cur = await aconn.execute(
                    "select count(*) from pg_stat_activity where wait_event_type = 'Lock' and usename = 'app_api'"
                )
                row = await cur.fetchone()
                if outcome or (row is not None and row[0]):
                    break
                await anyio.sleep(0.05)
    assert outcome == ["not_built"]
    assert locked(ready) == [signed.id]


async def serve_through_the_route(case: Case, version_id: uuid.UUID) -> str:
    """The version's status once served, or the refusal's code."""
    body = ServeIn(served_on=dt.date(2026, 1, 5), sent_via="post")
    try:
        async with case.api_db.request(scope_for(case.world.expert)) as conn:
            access = cast(CaseAccess, None)
            return (await serve_version(case.world.case, version_id, body, access, conn, case.pack)).status
    except ApiError as refused:
        return refused.code


def served(case: Case) -> list[uuid.UUID]:
    rows = case.admin.execute(
        "select v.id from app.report_versions v join app.report_servings s on s.report_version_id = v.id"
        " where v.case_id = %s and v.status = 'served'",
        (case.world.case,),
    ).fetchall()
    return [r[0] for r in rows]


async def two_signed(case: Case) -> tuple[uuid.UUID, uuid.UUID]:
    first = (await case.sign()).version.id
    await case.check()
    return first, (await case.sign()).version.id


@pytest.mark.parametrize("newest_first", [True, False])
async def test_only_one_of_two_signed_reports_can_be_served(ready: Case, newest_first: bool) -> None:
    first, second = await two_signed(ready)
    one, other = (second, first) if newest_first else (first, second)
    assert await serve_through_the_route(ready, one) == "served"
    assert await serve_through_the_route(ready, other) == "served_use_supplementary"
    assert await serve_through_the_route(ready, one) == "already_served"
    assert served(ready) == [one]


async def test_another_signed_report_can_still_be_served_once_the_served_one_is_withdrawn(ready: Case) -> None:
    first, second = await two_signed(ready)
    assert await serve_through_the_route(ready, first) == "served"
    async with ready.api_db.request(scope_for(ready.world.expert)) as conn:
        await withdraw_version(ready.world.case, first, WithdrawIn(reason="zz_reason"), cast(CaseAccess, None), conn)
    assert await serve_through_the_route(ready, second) == "served"


@pytest.mark.parametrize("same", [False, True], ids=["two-reports", "one-report-twice"])
async def test_two_serves_at_once_serve_one_report_once(
    ready: Case, aconn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch, same: bool
) -> None:
    first, second = await two_signed(ready)
    real = routes_serve._add_serving
    outcome: list[str] = []
    second_started = anyio.Event()

    async def slow(*args: Any, **kwargs: Any) -> Any:
        """The first serve stops here, not committed, until the second waits for it (or has gone ahead)."""
        if not second_started.is_set():
            second_started.set()
            for _ in range(100):
                cur = await aconn.execute(
                    "select count(*) from pg_stat_activity where wait_event_type = 'Lock' and usename = 'app_api'"
                )
                row = await cur.fetchone()
                if outcome or (row is not None and row[0]):
                    break
                await anyio.sleep(0.05)
        return await real(*args, **kwargs)

    async def run(version_id: uuid.UUID) -> None:
        outcome.append(await serve_through_the_route(ready, version_id))

    monkeypatch.setattr(routes_serve, "_add_serving", slow)
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(run, first)
        await second_started.wait()
        tasks.start_soon(run, first if same else second)
    assert sorted(outcome) == sorted(["served", "already_served" if same else "served_use_supplementary"])
    assert served(ready) == [first]


@pytest.mark.parametrize("newest_first", [True, False])
async def test_two_serves_waiting_behind_a_sign_serve_one_report(
    ready: Case, api_dsn: str, aconn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch, newest_first: bool
) -> None:
    """Both serves start while the second report is still a draft, and wait for its signature."""
    first = (await ready.sign()).version.id
    await ready.check()
    newest = "select id from app.report_versions where case_id = %s order by version_no desc limit 1"
    row = ready.admin.execute(newest, (ready.world.case,)).fetchone()
    assert row is not None
    second = row[0]
    real = routes_sign._final_check_gate
    signing, sign_on = anyio.Event(), anyio.Event()
    outcome: dict[uuid.UUID, str] = {}

    async def held(*args: Any, **kwargs: Any) -> None:
        """The sign stops here, holding the case's versions, until both serves wait for it."""
        signing.set()
        await sign_on.wait()
        await real(*args, **kwargs)

    async def run(version_id: uuid.UUID) -> None:
        outcome[version_id] = await serve_through_the_route(ready, version_id)

    async def waiting(count: int) -> None:
        for _ in range(100):
            cur = await aconn.execute(
                "select count(*) from pg_stat_activity where wait_event_type = 'Lock' and usename = 'app_api'"
                " and datname = current_database()"
            )
            if await cur.fetchone() == (count,):
                return
            await anyio.sleep(0.05)
        pytest.fail(f"{count} serves should be waiting for the signature")

    monkeypatch.setattr(routes_sign, "_final_check_gate", held)
    ready.api_db = Database(api_dsn, max_size=3)  # one connection each: the sign and the two serves
    await ready.api_db.open()
    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(ready.sign)
            await signing.wait()
            one, other = (second, first) if newest_first else (first, second)
            tasks.start_soon(run, one)
            await waiting(1)
            tasks.start_soon(run, other)
            await waiting(2)
            sign_on.set()
    finally:
        await ready.api_db.close()
    assert sorted(locked(ready)) == sorted([first, second])
    assert sorted(outcome.values()) == ["served", "served_use_supplementary"]
    assert served(ready) == [v for v, status in outcome.items() if status == "served"]


async def test_signing_waits_for_the_first_version_before_it_holds_any_other(
    ready: Case, aconn: psycopg.AsyncConnection
) -> None:
    """Two signs of different drafts, or a sign and a serve, take the case's versions in one order (by id), so
    neither can hold a row the other needs next."""
    ids = "select id from app.report_versions where case_id = %s order by id"
    newest = "select id from app.report_versions where case_id = %s order by version_no desc limit 1"
    for n in range(30):  # until the draft to sign is not itself the first one
        rename(ready, f"Zed Quill {n}")  # a report that prints the same makes no new draft, so change what it prints
        await ready.check()
        versions = [r[0] for r in ready.admin.execute(ids, (ready.world.case,)).fetchall()]
        if ready.admin.execute(newest, (ready.world.case,)).fetchone() != (versions[0],):
            break
    else:
        pytest.fail("no new draft's id came after the first one's")
    waiting = False
    async with anyio.create_task_group() as tasks:
        with ready.admin.transaction():
            ready.admin.execute("select 1 from app.report_versions where id = %s for update", (versions[0],))
            tasks.start_soon(ready.sign)
            for _ in range(100):
                cur = await aconn.execute(
                    "select count(*) from pg_stat_activity where wait_event_type = 'Lock' and usename = 'app_api'"
                )
                row = await cur.fetchone()
                waiting = row is not None and row[0] > 0
                if waiting:
                    break
                await anyio.sleep(0.05)
            free = await (await aconn.execute(f"{ids} for update skip locked", (ready.world.case,))).fetchall()
    assert waiting, "signing takes its turn on the first version"
    assert [r[0] for r in free] == versions[1:]
