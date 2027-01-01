# ruff: noqa: F401, F811 - imported fixtures are arguments
"""Slice F, what the report says about the AI screening (P5b, flag `FOCUS_OBLIGATIONS`).

The "What I reviewed" appendix says, page by page, why each page had to be read and which read satisfied it, lists
the pages the screening marked `may` that the expert did not open, and the pages an earlier run flagged `clear` and
the final one did not. Before the read it shows page numbers and counts only.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from typing import Any
from zoneinfo import ZoneInfo

import psycopg
import pytest
from fastapi import FastAPI
from psycopg.types.json import Jsonb

from app.core.db import Database
from app.core.packs import AiScreening, MergedPack, default_library
from app.core.storage import CaseFileStorage
from app.features.report.screening_appendix import appendix_lines
from app.features.report.words import long_date
from tests.fixtures.report.focus import add_core, confirm_focus, draw_sample, score_none_pile
from tests.fixtures.report.world import CLEAN, Reads, World, make_ready, store_signature
from tests.http.test_report_focus_scope import (
    aconn,
    app,
    appendix,
    build_now,
    check_now,
    combo,
    flag_on,
    model,
    reads,
    storage,
    worker_db,
    world,
)
from tests.support.db import ClientFor
from tests.support.focus import add_focus_issue, add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

ROWS_HEAD = "Pages the review required me to read, and when I read them:"
EARLIER = "Flagged by an earlier screening, not by the final one: pages {}."
INCOMPLETE = "The list of pages that had to be read was not complete when this was written."
SERVE = {"served_on": "2026-01-10", "sent_via": "post"}
SIGN = {"declaration_confirmed": True}


@pytest.fixture
def obligations_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FOCUS_OBLIGATIONS", "true")


@pytest.fixture
async def ready(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: World,
    reads: Reads,
    storage: CaseFileStorage,
    flag_on: None,
) -> World:
    """Ready to sign, pages 1 and 2 read, page 3 not; a confirmed focus and a finished ledger."""
    await make_ready(seed, admin, aconn, world, reads, read_all=False, body=CLEAN)
    await store_signature(storage, admin, world)
    version = confirm_focus(admin, world.case, world.expert)
    add_core(admin, world.case, version, world.pages[0])
    return world


# seeding ------------------------------------------------------------------------------------------------------------


@dataclasses.dataclass
class Screen:
    """The rows the pipeline writes (versions, obligations, runs, results) and the reads, by page number."""

    admin: psycopg.Connection
    w: World
    sources: dict[int, uuid.UUID] = dataclasses.field(default_factory=dict)
    texts: dict[int, uuid.UUID] = dataclasses.field(default_factory=dict)
    entries: dict[int, list[uuid.UUID]] = dataclasses.field(default_factory=dict)

    def _one(self, query: str, *params: object) -> Any:
        row = self.admin.execute(query, params).fetchone()
        assert row is not None
        return row[0]

    def page(self, no: int) -> uuid.UUID:
        return self.w.pages[no - 1]

    def version(self, no: int) -> uuid.UUID:
        if no not in self.sources:
            source = self._one(
                "insert into app.page_source_versions (case_id, page_id, source_event)"
                " values (%s, %s, 'zz:1') returning id",
                self.w.case,
                self.page(no),
            )
            self.sources[no] = source
            self.texts[no] = self._one(
                "insert into app.page_text_versions (case_id, page_id, source_version_id, words_fingerprint,"
                " word_count, source_event) values (%s, %s, %s, %s, 0, 'zz:1') returning id",
                self.w.case,
                self.page(no),
                source,
                bytes(32),
            )
        return self.sources[no]

    def owe(self, no: int, origin: str, label: str, *, issue: uuid.UUID | None = None, run: Any = None) -> uuid.UUID:
        source = self.version(no)
        found: uuid.UUID = self._one(
            "insert into app.page_review_obligations (case_id, page_id, source_version_id, origin, label_key,"
            " issue_id, run_id, text_version_id) values (%s, %s, %s, %s, %s, %s, %s, %s) returning id",
            self.w.case,
            self.page(no),
            source,
            origin,
            label,
            issue,
            run,
            self.texts[no],
        )
        return found

    def read(self, no: int, *, person: uuid.UUID | None = None) -> str:
        """A counting read of the page's current picture; returns the words the report states its time with."""
        at: dt.datetime = self._one(
            "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, source_version_id)"
            " values (%s, %s, %s, 5, %s) returning at",
            self.w.case,
            self.page(no),
            person or self.w.expert,
            self.version(no),
        )
        pack = self.pack
        local = at.astimezone(ZoneInfo(pack.timezone))
        return f"{long_date(pack.language, pack.date_order, local.date())} at {local:%H:%M}"

    @property
    def pack(self) -> MergedPack:
        return default_library().combine(*self.w.combo.codes)

    def issue(self) -> uuid.UUID:
        found: uuid.UUID = self._one(
            "select id from app.focus_issues where case_id = %s order by number limit 1", self.w.case
        )
        return found

    def entry(self, no: int) -> uuid.UUID:
        version = self._one("select id from app.focus_versions where case_id = %s", self.w.case)
        [found] = score_none_pile(self.admin, self.w.case, version, self.page(no), 1)
        self.entries.setdefault(no, []).append(found)
        return found

    def run(self, *, finished: bool = True) -> uuid.UUID:
        run: uuid.UUID = self._one(
            "insert into app.focus_runs (case_id, focus_version_id, model_id, prompt_version, prompt_hash,"
            " pack_versions, max_output_tokens, batch_settings, config_hash) select %s, id, 'zz', '1', 'zz', '{}', 1,"
            " '{}', 'zz' from app.focus_versions where case_id = %s order by version desc limit 1 returning id",
            self.w.case,
            self.w.case,
        )
        if finished:
            job = self._one(
                "insert into app.jobs (case_id, kind) values (%s, 'read_focus_entries') returning id", self.w.case
            )
            for state in ("running", "done"):
                self.admin.execute("update app.jobs set status = %s where id = %s", (state, job))
            self.admin.execute(
                "insert into app.focus_run_events (case_id, run_id, kind, job_id) values (%s, %s, 'run_finished', %s)",
                (self.w.case, run, job),
            )
        return run

    def grade(self, run: uuid.UUID, no: int, grade: str, entry: uuid.UUID | None = None) -> uuid.UUID:
        entry = entry or self.entry(no)
        self.version(no)
        self.admin.execute(
            "insert into app.focus_run_results (case_id, run_id, entry_id, page_id, text_version_id, batch_id,"
            " status, grade, word_ids) values (%s, %s, %s, %s, %s, gen_random_uuid(), 'read', %s, %s)",
            (self.w.case, run, entry, self.page(no), self.texts[no], grade, []),
        )
        return entry

    def ledger(self, *, reconciled: bool = True) -> None:
        self.admin.execute(
            "insert into app.case_review_ledgers (case_id, initialised_at, reconciled_at, pages_total,"
            " pages_versioned, pages_reconciled) values (%s, now(), %s, 3, 3, %s)"
            " on conflict (case_id) do update set reconciled_at = excluded.reconciled_at,"
            " pages_reconciled = excluded.pages_reconciled",
            (self.w.case, dt.datetime.now(dt.UTC) if reconciled else None, 3 if reconciled else 0),
        )


@pytest.fixture
def screen(admin: psycopg.Connection, ready: World) -> Screen:
    found = Screen(admin, ready)
    found.ledger()
    return found


async def lines(client_for: ClientFor, worker_db: Database, w: World) -> list[str]:
    await build_now(client_for, worker_db, w)
    return await appendix(client_for, w)


def PAGE_NOS(screen: Screen) -> dict[uuid.UUID, int]:  # noqa: N802
    return {page: n for n, page in enumerate(screen.w.pages, start=1)}


def rows_of(found: list[str]) -> list[str]:
    return [line for line in found if line.startswith("Page ")]


def threshold(monkeypatch: pytest.MonkeyPatch, share: float | None) -> None:
    monkeypatch.setattr(MergedPack, "ai_screening", lambda self: AiScreening(("clear",), share))


# obligation rows ------------------------------------------------------------------------------------------------------


@pytest.mark.usefixtures("obligations_on")
async def test_each_origin_has_a_row_naming_the_read_that_satisfied_it_and_its_time(
    client_for: ClientFor,
    worker_db: Database,
    screen: Screen,
) -> None:
    screen.owe(1, "core", "period")
    screen.owe(2, "processing_exception", "no_words")
    screen.owe(3, "ai_positive", "zz_reason", issue=screen.issue())
    first, second, third = screen.read(1), screen.read(2), screen.read(3)

    found = await lines(client_for, worker_db, screen.w)

    assert ROWS_HEAD in found
    assert rows_of(found) == [
        f"Page 1: it is dated in the period I had to read in full. Read on {first}.",
        f"Page 2: the computer could not read an entry on it. Read on {second}.",
        f"Page 3: the screening marked it as linked to issue 1. Read on {third}.",
    ]
    assert INCOMPLETE not in found


@pytest.mark.usefixtures("obligations_on")
async def test_an_unread_page_shows_its_number_and_nothing_about_why(
    client_for: ClientFor,
    worker_db: Database,
    screen: Screen,
) -> None:
    screen.owe(3, "ai_positive", "zz_reason", issue=screen.issue())
    screen.read(3, person=screen.w.co_expert)  # someone else's read satisfies nothing

    found = await lines(client_for, worker_db, screen.w)

    assert rows_of(found) == ["Page 3: I have not read it yet."]
    assert not any("zz_reason" in line or "linked to" in line for line in rows_of(found))


@pytest.mark.usefixtures("obligations_on")
async def test_a_transferred_obligation_and_a_removed_page_say_so(
    client_for: ClientFor,
    admin: psycopg.Connection,
    worker_db: Database,
    screen: Screen,
) -> None:
    old = screen.owe(1, "core", "period")
    new = screen.owe(2, "core", "period")
    gone = screen.owe(3, "core", "undated")
    admin.execute(
        "insert into app.page_review_obligation_transfers (case_id, from_obligation_id, to_obligation_id, kind)"
        " values (%s, %s, %s, 'transferred_to_duplicate')",
        (screen.w.case, old, new),
    )
    admin.execute(
        "insert into app.page_review_dispositions (obligation_id, case_id, kind) values (%s, %s, 'transferred')",
        (old, screen.w.case),
    )
    Seed(admin).session(screen.w.expert)
    with admin.transaction():
        admin.execute("select set_config('app.person_id', %s, true)", (str(screen.w.expert),))
        admin.execute(
            "insert into app.page_review_dispositions (obligation_id, case_id, kind, by_person_id)"
            " values (%s, %s, 'page_removed', %s)",
            (gone, screen.w.case, screen.w.expert),
        )
    at = screen.read(2)
    today = long_date(screen.pack.language, screen.pack.date_order, dt.datetime.now(ZoneInfo(screen.pack.timezone)))

    found = await lines(client_for, worker_db, screen.w)

    assert rows_of(found) == [
        "Page 1: what had to be read was moved to page 2.",
        f"Page 2: it is dated in the period I had to read in full. Read on {at}.",
        f"Page 3: closed on {today} because the page was removed.",
    ]


@pytest.mark.usefixtures("obligations_on")
async def test_it_says_when_the_list_was_not_complete(
    client_for: ClientFor,
    worker_db: Database,
    screen: Screen,
) -> None:
    screen.ledger(reconciled=False)

    assert INCOMPLETE in await lines(client_for, worker_db, screen.w)


# may, earlier screening, clear share --------------------------------------------------------------------------------


@pytest.mark.usefixtures("obligations_on")
async def test_a_may_page_not_opened_is_listed_by_number_and_a_read_one_is_not(
    client_for: ClientFor,
    worker_db: Database,
    screen: Screen,
) -> None:
    run = screen.run()
    screen.grade(run, 2, "may")  # read in the read log
    screen.grade(run, 3, "may")

    found = await lines(client_for, worker_db, screen.w)

    assert "Pages the screening marked as possibly linked to an issue that I did not open (1 page): 3." in found


@pytest.mark.usefixtures("obligations_on")
async def test_a_clear_page_an_earlier_run_flagged_and_the_final_one_did_not_is_listed(
    client_for: ClientFor,
    worker_db: Database,
    screen: Screen,
) -> None:
    first = screen.run()
    entry = screen.grade(first, 3, "clear")
    kept = screen.grade(first, 2, "clear")
    second = screen.run()
    screen.grade(second, 3, "none", entry)
    screen.grade(second, 2, "clear", kept)

    found = await lines(client_for, worker_db, screen.w)

    assert EARLIER.format("3") in found


@pytest.mark.usefixtures("obligations_on")
@pytest.mark.parametrize(
    ("share", "warned"), [(0.4, True), (0.5, False), (0.6, False), (None, False)], ids=["above", "equal", "below", "no"]
)
async def test_the_clear_share_warning_appears_only_above_the_packs_threshold(
    client_for: ClientFor,
    worker_db: Database,
    screen: Screen,
    monkeypatch: pytest.MonkeyPatch,
    share: float | None,
    warned: bool,
) -> None:
    run = screen.run()
    screen.grade(run, 1, "clear")
    screen.grade(run, 2, "none")
    screen.read(1)
    threshold(monkeypatch, share)

    found = await lines(client_for, worker_db, screen.w)

    line = (
        "The screening marked 1 of the 2 entries it looked at as clearly linked to an issue. That is more than the"
        " limit set for this kind of case."
    )
    assert (line in found) is warned


def grade_issues(screen: Screen, run: uuid.UUID, no: int, grades: dict[uuid.UUID, str]) -> uuid.UUID:
    """One answer with a grade for each issue, as the screening stores it."""
    entry = screen.grade(run, no, "may" if "may" in grades.values() else "none")
    screen.admin.execute("alter table app.focus_run_results disable trigger focus_run_results_append_only")
    screen.admin.execute(
        "update app.focus_run_results set issue_results = %s where case_id = %s and entry_id = %s",
        (Jsonb([{"issue_id": str(i), "grade": g} for i, g in grades.items()]), screen.w.case, entry),
    )
    screen.admin.execute("alter table app.focus_run_results enable trigger focus_run_results_append_only")
    return entry


def second_issue(screen: Screen) -> uuid.UUID:
    first = screen.issue()
    second = add_focus_issue(
        screen.admin, screen.w.case, number=2, text="Whether the referral was late", status="confirmed"
    )
    issues = [{"id": str(i), "number": n, "text": "zz"} for n, i in enumerate((first, second), start=1)]
    add_focus_version(screen.admin, screen.w.case, 2, screen.w.expert, {"issues": issues, "terms": []})
    return second


@pytest.mark.usefixtures("obligations_on")
async def test_the_served_appendix_groups_unopened_may_pages_by_issue_and_counts_each_once(
    client_for: ClientFor, worker_db: Database, screen: Screen, reads: Reads, app: FastAPI
) -> None:
    first, second = screen.issue(), second_issue(screen)
    run = screen.run()
    grade_issues(screen, run, 3, {first: "may", second: "may"})
    grade_issues(screen, run, 2, {first: "none", second: "may"})  # page 2 was read
    async with worker_db.job(screen.w.case) as conn:
        pack = screen.pack
        draft = await appendix_lines(conn, screen.w.case, pack, page_nos=PAGE_NOS(screen), seen=set())
        served = await appendix_lines(
            conn, screen.w.case, pack, page_nos=PAGE_NOS(screen), seen={screen.page(2)}, by_issue=True
        )

    assert not any("issue 1" in line or "issue 2" in line for line in draft)
    assert "Possibly linked to issue 1, and not opened: pages 3." in served
    assert "Possibly linked to issue 2, and not opened: pages 3." in served
    assert "Pages the screening marked as possibly linked to an issue that I did not open (1 page): 3." in served


# flag off and served ------------------------------------------------------------------------------------------------


async def test_with_the_flag_off_the_appendix_is_unchanged(
    client_for: ClientFor,
    worker_db: Database,
    screen: Screen,
) -> None:
    entry = screen.entry(3)
    before = await lines(client_for, worker_db, screen.w)
    screen.owe(1, "core", "period")
    run = screen.run()
    screen.grade(run, 3, "may", entry)

    assert await lines(client_for, worker_db, screen.w) == before
    assert ROWS_HEAD not in before


@pytest.mark.usefixtures("obligations_on")
async def test_a_served_versions_appendix_is_stored_and_never_changes(
    client_for: ClientFor,
    admin: psycopg.Connection,
    worker_db: Database,
    screen: Screen,
    reads: Reads,
) -> None:
    w = screen.w
    screen.owe(1, "core", "period")
    screen.read(1)
    run = screen.run()
    entry = screen.grade(run, 3, "may")
    version_id = screen._one("select id from app.focus_versions where case_id = %s", w.case)
    draw_sample(admin, w.case, version_id, w.expert, ["not_relevant"], entries=[entry])
    await build_now(client_for, worker_db, w)
    checked = await check_now(client_for, worker_db, w)
    assert checked["passed"] is True, [r for r in checked["results"] if r["outcome"] == "failed"]
    client = await client_for(w.expert)
    signed = await client.post(w.url("report/sign"), json=SIGN)
    assert signed.status_code == 200, signed.text
    version = signed.json()["version"]["id"]
    url = w.url(f"report/versions/{version}/snapshots")

    async def stored() -> list[str] | None:
        found = (await client.get(url)).json()["snapshots"]
        return next((s["content"]["lines"] for s in found if s["kind"] == "screening_appendix"), None)

    assert await stored() is None, "nothing about an unread page's issue before serving"
    served = await client.post(w.url(f"report/versions/{version}/serve"), json=SERVE)
    assert served.status_code == 200, served.text
    sealed = await stored()
    assert sealed is not None and ROWS_HEAD in sealed
    before = await appendix(client_for, w)

    later = screen.run()
    screen.grade(later, 2, "clear")
    screen.read(3)
    reads.rows.add((w.case, w.pages[2], 3, w.expert))
    screen.owe(2, "processing_exception", "ocr_failed")

    assert await stored() == sealed
    assert await appendix(client_for, w) == before


async def test_the_final_check_holds_no_issue_origin_or_grade_for_an_unread_page(
    client_for: ClientFor,
    worker_db: Database,
    screen: Screen,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FOCUS_OBLIGATIONS", "true")
    screen.owe(3, "ai_positive", "zz_reason", issue=screen.issue())
    screen.grade(screen.run(), 3, "clear")
    await build_now(client_for, worker_db, screen.w)

    found = await check_now(client_for, worker_db, screen.w)

    text = str(found)
    for word in ("zz_reason", "ai_positive", "clear", str(screen.issue())):
        assert word not in text


# the sign-off screen ------------------------------------------------------------------------------------------------


async def test_the_final_check_counts_the_unopened_may_pages_and_numbers_them_only(
    client_for: ClientFor, worker_db: Database, screen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FOCUS_OBLIGATIONS", "true")
    threshold(monkeypatch, 0.4)
    run = screen.run()
    grade_issues(screen, run, 3, {screen.issue(): "may"})
    screen.grade(run, 2, "clear")
    await build_now(client_for, worker_db, screen.w)

    found = await check_now(client_for, worker_db, screen.w)

    assert found["screening"] == {"may_pages": [3], "share_clear": 1, "share_screened": 2}
    assert str(screen.issue()) not in str(found)


async def test_with_no_threshold_the_final_check_has_no_share(
    client_for: ClientFor, worker_db: Database, screen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FOCUS_OBLIGATIONS", "true")
    screen.grade(screen.run(), 2, "clear")
    await build_now(client_for, worker_db, screen.w)

    found = await check_now(client_for, worker_db, screen.w)

    assert found["screening"] == {"may_pages": []}


async def test_with_the_flag_off_the_final_check_has_no_screening(
    client_for: ClientFor, worker_db: Database, screen: Screen
) -> None:
    screen.grade(screen.run(), 3, "may")
    await build_now(client_for, worker_db, screen.w)

    assert "screening" not in await check_now(client_for, worker_db, screen.w)
