"""Slice F: what makes the last final check out of date, and what signing says of the same change (ROUGH-019).

One row for each thing that can move on after a check that passed. Both answers were written down before the final
check was made to ask fewer questions of the database, and must stay the same: a faster answer may not call an old
check current, or refuse a signature that was allowed. Each row also compares the answer with the checks run in full.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from typing import Any

import psycopg
import pytest

import app.main  # noqa: F401 - every slice registers its entry points
from app.core.ai.kit import AiKit
from app.core.auth.access import check_case_access
from app.core.db import Database
from app.core.errors import ApiError
from app.core.storage import CaseFileStorage
from app.features.report.checks import CORE_CHECKS, Result, gather, reading_keys
from app.features.report.routes_final_check import latest_final_check
from app.features.report.services import ReportServices, configure
from tests.fixtures.report.focus import add_core, add_unlisted, confirm_focus, draw_sample, serve_page, set_choice
from tests.fixtures.report.world import CRYPTO, Reads, build, make_ready, store_signature
from tests.http.test_report_focus_second_pass import flag  # noqa: F401
from tests.repository.test_pipeline_record_entries import add_entry
from tests.repository.test_report_sign_current import (  # noqa: F401
    Answering,
    Case,
    aconn,
    add_finding,
    older_draft,
    rename,
    storage,
    worker_db,
)
from tests.support.ai import cell
from tests.support.db import scope_for
from tests.support.focus import add_focus_version
from tests.support.packs import BOTH
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("flag")]

COMBO = BOTH[1]
AGAIN = "final_check_needed"


@pytest.fixture
def reads() -> Reads:
    return Reads()


@pytest.fixture(autouse=True)
def services(reads: Reads, storage: CaseFileStorage) -> Iterator[None]:  # noqa: F811
    configure(ReportServices(crypto=CRYPTO, storage=storage, reads=reads, kit=AiKit(cell(), Answering())))
    yield
    configure(None)


@dataclass
class Checked:
    """A case with a check that passed, and what a change needs to be made with."""

    case: Case
    seed: Seed
    admin: psycopg.Connection
    version: uuid.UUID | None

    @property
    def id(self) -> uuid.UUID:
        return self.case.world.case

    def sql(self, statement: str, *values: Any) -> None:
        self.admin.execute(statement, values)

    def page(self, *, read: bool) -> uuid.UUID:
        """One more page of the records."""
        w = self.case.world
        page = self.seed.page(w.case, w.document, 4)
        if read:
            self.case.reads.rows.add((w.case, page, 4, w.expert))
        return page

    def core(self, page: uuid.UUID) -> None:
        assert self.version is not None
        add_core(self.admin, self.id, self.version, page)


Make = Callable[[bool], Any]


@pytest.fixture
async def make(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,  # noqa: F811
    api_db: Database,
    worker_db: Database,  # noqa: F811
    reads: Reads,
    storage: CaseFileStorage,  # noqa: F811
) -> AsyncIterator[Make]:
    async def ready(focused: bool) -> Checked:
        w = build(seed, admin, COMBO, reads)
        await make_ready(seed, admin, aconn, w, reads)
        await store_signature(storage, admin, w)
        version = confirm_focus(admin, w.case, w.expert) if focused else None
        if version is not None:
            draw_sample(admin, w.case, version, w.expert, [])
        case = Case(w, api_db, worker_db, admin, reads, storage)
        await case.check()
        return Checked(case, seed, admin, version)

    yield ready


def new_version(c: Checked) -> None:
    row = c.admin.execute("select snapshot from app.focus_versions where id = %s", (c.version,)).fetchone()
    assert row is not None
    add_focus_version(c.admin, c.id, 2, c.case.world.expert, row[0])


def opened(c: Checked) -> None:
    page = c.page(read=False)
    c.sql("insert into app.page_pictures_served (page_id, person_id) values (%s, %s)", page, c.case.world.expert)


def nothing(_: Checked) -> None:
    pass


EVERY_PAGE: dict[str, tuple[Callable[[Checked], Any], bool, str | None]] = {
    "nothing": (nothing, True, None),
    "a page not read": (lambda c: c.page(read=False), False, AGAIN),
    "a page read": (lambda c: c.page(read=True), False, None),
    "a page set aside": (
        lambda c: c.sql("update app.pages set quarantined = true where id = %s", c.case.world.pages[2]),
        False,
        None,
    ),
    "a page that cannot be read": (
        lambda c: c.sql("update app.pages set unreadable = true where id = %s", c.case.world.pages[2]),
        False,
        AGAIN,
    ),
    "records being processed": (
        lambda c: c.sql("insert into app.jobs (case_id, kind) values (%s, 'process_pages')", c.id),
        False,
        AGAIN,
    ),
    "focused review confirmed": (
        lambda c: confirm_focus(c.admin, c.id, c.case.world.expert),
        False,
        AGAIN,
    ),
    "a name changed": (lambda c: rename(c.case, "Zed Quill"), False, AGAIN),
    "a finding made": (lambda c: add_finding(c.case), False, AGAIN),
    "an older builder": (lambda c: older_draft(c.case, "an older one"), False, AGAIN),
    "writing saved": (
        lambda c: c.sql(
            "update app.report_section_texts set updated_at = now() + interval '1 second' where case_id = %s", c.id
        ),
        False,
        AGAIN,
    ),
    "other pack rules": (
        lambda c: c.sql("update app.final_check_runs set rules_sha = 'zz' where case_id = %s", c.id),
        False,
        AGAIN,
    ),
}
FOCUSED: dict[str, tuple[Callable[[Checked], Any], bool, str | None]] = {
    "nothing": (nothing, True, None),
    "a page not read": (lambda c: c.page(read=False), False, AGAIN),
    "a page opened": (opened, False, AGAIN),
    "a page set aside": (EVERY_PAGE["a page set aside"][0], False, AGAIN),
    "an entry to read in full, not read": (lambda c: c.core(c.page(read=False)), False, AGAIN),
    "an entry to read in full, read": (lambda c: c.core(c.case.world.pages[2]), False, AGAIN),
    "an entry the sort never reached": (
        lambda c: add_entry(c.admin, c.id, c.case.world.pages[2], 1),
        False,
        AGAIN,
    ),
    "a page whose entries could not be listed": (
        lambda c: add_unlisted(c.admin, c.page(read=False)),
        False,
        AGAIN,
    ),
    "a new version of the issues": (new_version, False, AGAIN),
    "focused review switched off": (
        lambda c: set_choice(c.admin, c.id, c.case.world.expert, False),
        False,
        AGAIN,
    ),
    "words unticked": (
        lambda c: c.sql(
            "update app.focus_terms set status = 'removed', unticked_for_you = true where case_id = %s", c.id
        ),
        False,
        AGAIN,
    ),
    "the spot check taken away": (
        lambda c: c.sql("delete from app.focus_spot_checks where case_id = %s", c.id),
        False,
        AGAIN,
    ),
    "a sort under way": (
        lambda c: c.sql("insert into app.jobs (case_id, kind) values (%s, 'score_focus')", c.id),
        False,
        AGAIN,
    ),
}
ROWS = [
    pytest.param(focused, *row, id=f"{'focused' if focused else 'every-page'}: {name}")
    for focused, rows in ((False, EVERY_PAGE), (True, FOCUSED))
    for name, row in rows.items()
]
READING = {"all_pages_read", *reading_keys(True, 1)}


async def answers(c: Checked) -> tuple[Any, bool]:
    """The route's answer, and whether the reading checks run in full now say what the stored run says."""
    case, w = c.case, c.case.world
    async with case.api_db.request(scope_for(w.expert)) as conn:
        access = await check_case_access(conn, w.case, "case.view_content")
        run = await latest_final_check(w.case, access, conn, CRYPTO, case.pack, case.reads)
        full = await gather(conn, w.case, case.pack, CRYPTO, case.reads, run.report_version_id)
        now = [
            (await CORE_CHECKS[key](full, Result(key, "core"))).out()
            for key in reading_keys(full.focused, full.unticked)
        ]

    def said(r: dict[str, Any]) -> tuple[Any, ...]:
        places = [(f["screen"], f["item"]) for f in r["fixes"]]
        return (r["key"], r["outcome"], r["count"], r.get("code"), r.get("checked"), r.get("total"), places)

    stored = [r.model_dump() for r in run.results if r.source == "core" and r.key in READING]
    return run, [said(r) for r in now] == [said(r) for r in stored]


@pytest.mark.parametrize(("focused", "change", "current", "signing"), ROWS)
async def test_the_last_check_and_signing_answer_a_change_as_they_always_have(
    make: Make, focused: bool, change: Callable[[Checked], Any], current: bool, signing: str | None
) -> None:
    c = await make(focused)
    change(c)
    run, reading_stands = await answers(c)
    assert run.current is current and run.ready is current
    assert reading_stands or not run.current, "never current while a reading check would say something else"
    try:
        await c.case.sign()
        refused = None
    except ApiError as error:
        refused = error.code
    assert refused == signing


async def test_a_page_opened_and_not_read_is_known_to_the_last_check_and_to_signing(make: Make) -> None:
    """ "What I reviewed" says which pages were opened and not read. Opened before the check, it still stands and may be
    signed; opened after it, the appendix is no longer true."""
    c = await make(True)
    page = c.page(read=False)
    await c.case.check()
    assert (await answers(c))[0].ready is True, "not opened, and the report says so"
    serve_page(c.admin, page, c.case.world.expert)
    run, reading_stands = await answers(c)
    assert run.current is False and reading_stands is False
    assert await c.case.refused() == AGAIN
    await c.case.check()
    run, reading_stands = await answers(c)
    assert run.ready is True and reading_stands is True
    await c.case.sign()
