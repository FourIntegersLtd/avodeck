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
from app.features.pipeline.focus_read_repo import CANNOT_ASSESS, SCREENING_FAILED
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
from tests.support.review_rows import set_copy, set_quarantine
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
                " values (%s, %s, %s) returning id",
                self.w.case,
                self.page(no),
                f"zz:{uuid.uuid4()}",
            )
            self.sources[no] = source
            self.texts[no] = self._one(
                "insert into app.page_text_versions (case_id, page_id, source_version_id, words_fingerprint,"
                " word_count, source_event) values (%s, %s, %s, %s, 0, %s) returning id",
                self.w.case,
                self.page(no),
                source,
                bytes(32),
                f"zz:{uuid.uuid4()}",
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


def mark_read(screen: Screen, reads: Reads, no: int) -> None:
    reads.rows.add((screen.w.case, screen.page(no), no, screen.w.expert))


def replace_page_with(admin: psycopg.Connection, page: uuid.UUID, new: uuid.UUID) -> None:
    admin.execute("update app.pages set superseded_by_page_id = %s where id = %s", (new, page))


def added_pages(screen: Screen, *numbers: int, split_of: uuid.UUID | None = None) -> list[uuid.UUID]:
    """The pages of one later document."""
    seed = Seed(screen.admin)
    document = seed.document(screen.w.case)
    screen.admin.execute("update app.documents set split_of_page_id = %s where id = %s", (split_of, document))
    return [seed.page(screen.w.case, document, number) for number in numbers]


def read_page(screen: Screen, page: uuid.UUID) -> str:
    """A counting read of a later page, which gets a picture first."""
    screen.w.pages.append(page)
    return screen.read(len(screen.w.pages))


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
async def test_a_page_quarantined_before_it_was_read_is_said_to_be_removed_not_read(
    client_for: ClientFor,
    admin: psycopg.Connection,
    worker_db: Database,
    screen: Screen,
) -> None:
    screen.owe(1, "core", "period")
    screen.owe(3, "core", "undated")
    at = screen.read(1)
    for no in (1, 3):  # page 1 was read first: what is said of it stays true
        set_quarantine(admin, screen.page(no))
    today = long_date(screen.pack.language, screen.pack.date_order, dt.datetime.now(ZoneInfo(screen.pack.timezone)))

    found = await lines(client_for, worker_db, screen.w)

    assert rows_of(found) == [
        f"Page 1: it is dated in the period I had to read in full. Read on {at}.",
        f"Page 3: closed on {today} because the page was removed.",
    ]


@pytest.mark.usefixtures("obligations_on")
async def test_a_copy_that_owes_again_is_not_said_to_have_moved(
    client_for: ClientFor, worker_db: Database, screen: Screen, admin: psycopg.Connection
) -> None:
    given = screen.owe(3, "core", "period")
    kept = screen.owe(2, "core", "period")
    admin.execute(
        "insert into app.page_review_obligation_transfers (case_id, from_obligation_id, to_obligation_id, kind)"
        " values (%s, %s, %s, 'transferred_to_duplicate')",
        (screen.w.case, given, kept),
    )
    admin.execute(
        "insert into app.page_review_dispositions (obligation_id, case_id, kind) values (%s, %s, 'transferred')",
        (given, screen.w.case),
    )
    set_quarantine(admin, screen.page(2))
    today = long_date(screen.pack.language, screen.pack.date_order, dt.datetime.now(ZoneInfo(screen.pack.timezone)))
    removed = f"Page 2: closed on {today} because the page was removed."

    assert rows_of(await lines(client_for, worker_db, screen.w)) == [removed, "Page 3: I have not read it yet."]

    at = screen.read(3)
    assert rows_of(await lines(client_for, worker_db, screen.w)) == [
        removed,
        f"Page 3: it is dated in the period I had to read in full. Read on {at}.",
    ]


@pytest.mark.usefixtures("obligations_on")
async def test_a_copy_of_a_page_removed_unread_is_listed_as_its_own_to_read(
    client_for: ClientFor, worker_db: Database, screen: Screen, admin: psycopg.Connection
) -> None:
    screen.owe(2, "core", "period")
    screen.version(3)
    set_copy(admin, screen.page(3), screen.page(2))
    set_quarantine(admin, screen.page(2))
    today = long_date(screen.pack.language, screen.pack.date_order, dt.datetime.now(ZoneInfo(screen.pack.timezone)))
    removed = f"Page 2: closed on {today} because the page was removed."

    assert rows_of(await lines(client_for, worker_db, screen.w)) == [removed, "Page 3: I have not read it yet."]

    at = screen.read(3)
    assert rows_of(await lines(client_for, worker_db, screen.w)) == [
        removed,
        f"Page 3: it is dated in the period I had to read in full. Read on {at}.",
    ]


@pytest.mark.usefixtures("obligations_on")
async def test_a_page_replaced_before_it_was_read_is_said_to_be_replaced(
    client_for: ClientFor, worker_db: Database, screen: Screen, admin: psycopg.Connection
) -> None:
    screen.owe(3, "core", "period")
    screen.version(2)  # page 2 is in the read log, with no read of this picture
    replace_page_with(admin, screen.page(3), screen.page(2))
    replaced = "Page 3: replaced by a clearer copy, page 2."

    assert rows_of(await lines(client_for, worker_db, screen.w)) == [
        "Page 2: I have read it, but there is no record that I read the picture it has now.",
        replaced,
    ]

    at = screen.read(2)
    assert rows_of(await lines(client_for, worker_db, screen.w)) == [
        f"Page 2: it is dated in the period I had to read in full. Read on {at}.",
        replaced,
    ]


@pytest.mark.usefixtures("obligations_on")
async def test_a_clearer_copy_read_and_then_given_a_new_picture_is_not_called_unread_on_the_old_pages_line(
    client_for: ClientFor, worker_db: Database, screen: Screen, admin: psycopg.Connection
) -> None:
    screen.owe(3, "core", "period")
    replace_page_with(admin, screen.page(3), screen.page(2))
    screen.read(2)
    admin.execute(
        "update app.page_source_versions set superseded_at = now() where id = %s", (screen.sources.pop(2),)
    )
    admin.execute("update app.page_text_versions set superseded_at = now() where id = %s", (screen.texts.pop(2),))
    screen.version(2)

    assert rows_of(await lines(client_for, worker_db, screen.w)) == [
        "Page 2: I have read it, but there is no record that I read the picture it has now.",
        "Page 3: replaced by a clearer copy, page 2.",
    ]


@pytest.mark.usefixtures("obligations_on")
async def test_a_clearer_copy_quarantined_unread_has_a_line_saying_it_was_removed(
    client_for: ClientFor, worker_db: Database, screen: Screen, admin: psycopg.Connection
) -> None:
    screen.owe(3, "core", "period")
    screen.owe(3, "processing_exception", "ocr_failed")
    new = added_pages(screen, 4)[0]
    replace_page_with(admin, screen.page(3), new)
    set_quarantine(admin, new)
    today = long_date(screen.pack.language, screen.pack.date_order, dt.datetime.now(ZoneInfo(screen.pack.timezone)))

    assert rows_of(await lines(client_for, worker_db, screen.w)) == [
        "Page 3: replaced by a clearer copy, page 4.",
        "Page 3: replaced by a clearer copy, page 4.",
        f"Page 4: closed on {today} because the page was removed.",
    ]


@pytest.mark.usefixtures("obligations_on")
async def test_each_half_of_a_split_clearer_copy_has_its_own_line(
    client_for: ClientFor, worker_db: Database, screen: Screen, admin: psycopg.Connection
) -> None:
    screen.owe(3, "core", "period")
    new = added_pages(screen, 4)[0]
    replace_page_with(admin, screen.page(3), new)
    halves = added_pages(screen, 5, 6, split_of=new)
    at = read_page(screen, halves[0])

    assert rows_of(await lines(client_for, worker_db, screen.w)) == [
        "Page 3: replaced by a clearer copy, page 5-6.",
        f"Page 5: it is dated in the period I had to read in full. Read on {at}.",
        "Page 6: I have not read it yet.",
    ]


@pytest.mark.usefixtures("obligations_on")
async def test_it_says_when_the_list_was_not_complete(
    client_for: ClientFor,
    worker_db: Database,
    screen: Screen,
) -> None:
    screen.ledger(reconciled=False)

    assert INCOMPLETE in await lines(client_for, worker_db, screen.w)


@pytest.mark.usefixtures("obligations_on")
async def test_a_page_read_but_not_in_its_present_picture_is_not_called_unread(
    client_for: ClientFor, worker_db: Database, screen: Screen
) -> None:
    """A read from before pictures had versions, or from the words alone, names no picture."""
    screen.owe(1, "core", "period")  # page 1 is in the read log, with no read of this picture

    assert rows_of(await lines(client_for, worker_db, screen.w)) == [
        "Page 1: I have read it, but there is no record that I read the picture it has now."
    ]


@pytest.mark.usefixtures("obligations_on")
async def test_an_obligation_carried_to_a_new_picture_says_so(
    client_for: ClientFor, admin: psycopg.Connection, worker_db: Database, screen: Screen
) -> None:
    old = screen.owe(3, "core", "period")
    admin.execute("update app.page_text_versions set superseded_at = now() where id = %s", (screen.texts.pop(3),))
    admin.execute("update app.page_source_versions set superseded_at = now() where id = %s", (screen.sources.pop(3),))
    new = screen.owe(3, "core", "period")
    admin.execute(
        "insert into app.page_review_obligation_transfers (case_id, from_obligation_id, to_obligation_id, kind)"
        " values (%s, %s, %s, 'carried_to_new_version')",
        (screen.w.case, old, new),
    )
    admin.execute(
        "insert into app.page_review_dispositions (obligation_id, case_id, kind) values (%s, %s, 'transferred')",
        (old, screen.w.case),
    )

    assert rows_of(await lines(client_for, worker_db, screen.w)) == [
        "Page 3: the page has a new picture, so the new picture had to be read.",
        "Page 3: I have not read it yet.",
    ]


@pytest.mark.usefixtures("obligations_on")
@pytest.mark.parametrize(
    ("label", "why"),
    [
        (SCREENING_FAILED, "the screening gave no answer for an entry on it"),
        (CANNOT_ASSESS, "the screening could not tell whether an entry on it is linked to an issue"),
    ],
)
async def test_a_page_the_screening_gave_no_grade_for_says_which(
    client_for: ClientFor, worker_db: Database, screen: Screen, label: str, why: str
) -> None:
    screen.owe(2, "processing_exception", label)
    at = screen.read(2)

    assert rows_of(await lines(client_for, worker_db, screen.w)) == [f"Page 2: {why}. Read on {at}."]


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
@pytest.mark.parametrize("finished", [True, False], ids=["finished", "abandoned"])
async def test_a_clear_page_an_earlier_run_flagged_and_the_final_one_did_not_is_listed(
    client_for: ClientFor,
    worker_db: Database,
    screen: Screen,
    reads: Reads,
    finished: bool,
) -> None:
    """Whether the earlier run finished or was given up: the expert was shown what it said."""
    first = screen.run(finished=finished)
    entry = screen.grade(first, 3, "clear")
    kept = screen.grade(first, 2, "clear")
    second = screen.run()
    screen.grade(second, 3, "none", entry)
    screen.grade(second, 2, "clear", kept)
    mark_read(screen, reads, 3)

    found = await lines(client_for, worker_db, screen.w)

    assert EARLIER.format("3") in found


@pytest.mark.usefixtures("obligations_on")
async def test_before_serving_an_unread_page_is_not_said_to_have_been_flagged_earlier(
    client_for: ClientFor, worker_db: Database, screen: Screen
) -> None:
    """The draft can be read before the page is, so it does not give the page's grade (rule 3)."""
    entry = screen.grade(screen.run(), 3, "clear")
    screen.grade(screen.run(), 3, "none", entry)

    draft = await lines(client_for, worker_db, screen.w)
    async with worker_db.job(screen.w.case) as conn:
        served = await appendix_lines(
            conn, screen.w.case, screen.pack, page_nos=PAGE_NOS(screen), seen=set(), by_issue=True
        )

    assert not any("earlier screening" in line for line in draft)
    assert EARLIER.format("3") in served


@pytest.mark.usefixtures("obligations_on")
async def test_with_one_screening_nothing_is_said_of_an_earlier_one(
    client_for: ClientFor, admin: psycopg.Connection, worker_db: Database, screen: Screen
) -> None:
    """The page's words were read again and no screening has looked at them since."""
    screen.grade(screen.run(), 2, "clear")
    admin.execute("update app.page_text_versions set superseded_at = now() where id = %s", (screen.texts[2],))

    assert not any("earlier screening" in line for line in await lines(client_for, worker_db, screen.w))


@pytest.mark.usefixtures("obligations_on")
async def test_only_the_final_focus_version_is_counted(
    client_for: ClientFor, worker_db: Database, screen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Answers about issues since confirmed again are not today's answers, for an entry not asked about again too."""
    threshold(monkeypatch, 0.4)
    old = screen.run()
    screen.grade(old, 3, "may")
    screen.grade(old, 1, "none")
    again = screen.entry(2)
    second_issue(screen)
    screen.grade(screen.run(), 2, "clear", again)

    async with worker_db.job(screen.w.case) as conn:
        found = await appendix_lines(conn, screen.w.case, screen.pack, page_nos=PAGE_NOS(screen), seen=set())

    assert not any("did not open" in line for line in found)
    assert any("marked 1 of the 1 entries" in line for line in found)


@pytest.mark.usefixtures("obligations_on")
async def test_a_may_page_set_aside_is_not_listed(
    client_for: ClientFor, admin: psycopg.Connection, worker_db: Database, screen: Screen
) -> None:
    run = screen.run()
    screen.grade(run, 3, "may")
    admin.execute("update app.pages set quarantined = true where id = %s", (screen.page(3),))

    assert not any("possibly linked" in line for line in await lines(client_for, worker_db, screen.w))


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
    entry = grade_issues(screen, run, 3, {screen.issue(): "may"})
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
    assert "Possibly linked to issue 1, and not opened: pages 3." in sealed
    before = await appendix(client_for, w)
    assert not any("linked to issue 1" in line for line in before), "the files the expert signs name no issue"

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


async def test_may_pages_the_pack_requires_are_not_said_to_be_optional(
    client_for: ClientFor, worker_db: Database, screen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where `may` has to be read, its pages are among those still to read, and the screen's "You can still sign" is
    not said of them."""
    monkeypatch.setenv("FOCUS_OBLIGATIONS", "true")
    monkeypatch.setattr(MergedPack, "ai_screening", lambda self: AiScreening(("clear", "may"), None))
    screen.grade(screen.run(), 3, "may")
    await build_now(client_for, worker_db, screen.w)

    assert (await check_now(client_for, worker_db, screen.w))["screening"] == {"may_pages": []}


async def test_only_the_named_expert_is_told_what_they_did_not_open(
    client_for: ClientFor, worker_db: Database, screen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nobody else can see which pages the expert opened, so anyone else would be given a wrong count."""
    monkeypatch.setenv("FOCUS_OBLIGATIONS", "true")
    screen.grade(screen.run(), 3, "may")
    await build_now(client_for, worker_db, screen.w)
    assert "screening" in await check_now(client_for, worker_db, screen.w)

    other = await (await client_for(screen.w.co_expert)).get(screen.w.url("report/final-check/latest"))

    assert other.status_code == 200 and "screening" not in other.json()
