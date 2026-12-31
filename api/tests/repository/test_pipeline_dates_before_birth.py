"""An entry was dated 1945, before the patient was born. The date of birth is often recorded after the pages were
read, so the repair pass checks dates that are already there against it (F12, U-052). Made-up pages."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.features.pipeline.paths import word_purpose
from tests.repository.test_pipeline_support import harness, repair_twice
from tests.support.db import scope_for
from tests.support.facts_seed import insert_fact
from tests.support.files import local_storage
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

BORN = dt.date(1969, 3, 14)
ROWS = ["12/05/45 cough", "03/06/1945 fever", "04/07/72 rash", "05/08/1980 review", "06/09/1945 or 07/10/1981 seen"]
# Each of these entries starts under its date, which belongs to no entry.
ABOVE = ["08/11/1945", "wheeze", "09/12/45", "headache"]


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


async def test_the_repair_pass_catches_dates_before_the_birth(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
    page_id = seed.page(case_id, seed.document(case_id), 1)
    kind = default_library().combine(*LAUNCH.codes).entry_kinds()[0]["key"]
    old = [dt.date(1945, 5, 12), dt.date(1945, 6, 3), dt.date(1872, 7, 4), dt.date(1980, 8, 5), dt.date(1945, 9, 6)]
    bases = ["printed_century", "printed", "printed_century", "printed", "printed"]

    words = [(text, line) for line, row in enumerate([*ROWS, *ABOVE]) for text in row.split()]
    entries: list[uuid.UUID] = []
    at = 1
    for row, day, basis in zip(ROWS, old, bases, strict=True):
        size = len(row.split())
        got = admin.execute(
            "insert into app.record_entries (page_id, bundle_id, kind, first_n, last_n, event_date, date_basis,"
            " extraction_version) values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, %s, 'v')"
            " returning id",
            (page_id, case_id, kind, at, at + size - 1, day, basis),
        ).fetchone()
        assert got is not None
        entries.append(got[0])
        at += size

    above: list[uuid.UUID] = []
    for n, day in ((at + 1, dt.date(1945, 11, 8)), (at + 3, dt.date(1945, 12, 9))):
        got = admin.execute(
            "insert into app.record_entries (page_id, bundle_id, kind, first_n, last_n, event_date, date_basis,"
            " extraction_version) values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s,"
            " 'line_above', 'v') returning id",
            (page_id, case_id, kind, n, n, day),
        ).fetchone()
        assert got is not None
        above.append(got[0])

    def fact(day: dt.date, basis: str, status: str = "suggested") -> uuid.UUID:
        return insert_fact(
            admin, case_id, page_id, "consultation", value="cough", word_ids=["w2"], status=status, event_date=day,
            date_basis=basis,
        )  # fmt: skip

    century, printed = fact(old[0], "printed_century"), fact(old[1], "printed")
    cleared = fact(old[3], "please_check")  # marked while the date of birth was written wrong
    typed = fact(old[1], "expert_entered")
    marked = entries[3]
    admin.execute("update app.record_entries set date_basis = 'please_check' where id = %s", (marked,))
    admin.execute(
        "update app.facts set fields = '{\"date\": \"05/08/1980\"}', word_ids = '{w7,w8}' where id = %s", (cleared,)
    )
    checked, fine = fact(old[1], "printed", "verified"), fact(old[3], "printed")
    admin.execute(
        "update app.facts set fields = '{\"date\": \"05/08/1980\"}', word_ids = '{w7,w8}' where id = %s", (fine,)
    )
    async with harness(
        admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None, storage=storage,
        expert=expert, case_id=case_id, dates_of_birth=[BORN],
    ) as h:  # fmt: skip
        async with api_db.request(scope_for(expert)) as conn:
            for n, (text, line) in enumerate(words, start=1):
                sealed = await h.crypto.encrypt(conn, case_id, text.encode(), purpose=word_purpose(page_id, f"w{n}"))
                top = 10 * line
                admin.execute(
                    "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
                    " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, 0.9, 'ocr')",
                    (page_id, case_id, n, f"w{n}", sealed, [0, top, 1, top, 1, top + 5, 0, top + 5]),
                )

        def dated(table: str, row: uuid.UUID) -> Any:
            return admin.execute(
                f"select event_date, date_basis from app.{table} where id = %s",  # noqa: S608
                (row,),
            ).fetchone()

        await repair_twice(h, admin, case_id)
        assert [dated("record_entries", e) for e in entries] == [
            (old[0], "please_check"),  # no century fits a life that began in 1969: kept, and marked
            (old[1], "please_check"),  # printed in full: kept so it can be listed, and marked
            (dt.date(1972, 7, 4), "printed_century"),  # the other century fits
            (old[3], "printed"),
            (old[4], "please_check"),  # two dates, neither chosen: the one it had stays, marked
        ]
        assert [dated("record_entries", e) for e in above] == [
            (dt.date(1945, 11, 8), "please_check"),
            (dt.date(1945, 12, 9), "please_check"),
        ]
        assert dated("facts", cleared) == (old[3], "printed")
        assert dated("facts", typed) == (old[1], "expert_entered")
        assert dated("facts", century) == (old[0], "please_check")
        assert dated("facts", printed) == (old[1], "please_check")
        assert dated("facts", fine) == (old[3], "printed")
        assert dated("facts", checked) == (old[1], "printed"), "the expert's own check is never rewritten"


# A date marked while the date of birth was written wrong, and possible now that it was put right. The re-read may take
# the mark off; it may never take the date away or put another one in its place.
WAS = dt.date(1980, 5, 12)
HEADED = ["12/05/1980 Consultation", "Seen by Dr A", "Amoxicillin 500mg"]
REVIEWED = ["12/05/1980 Consultation", "Review: 14/06/1980", "Amoxicillin 500mg"]
ENTRY_LINES = [
    "seen 12/05/1980 then 14/06/1981",  # two dates, neither chosen again
    "14/06/1980 review",  # another date is read
    "no date here",
    "12/05/1980 cough",  # the same date is read: the mark comes off
]


async def test_a_date_that_became_possible_is_never_lost(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
    doc = seed.document(case_id)
    headed, reviewed, wordless, listed = (seed.page(case_id, doc, n) for n in (1, 2, 3, 4))
    kind = default_library().combine(*LAUNCH.codes).entry_kinds()[0]["key"]
    came = dt.datetime(1980, 5, 13, tzinfo=dt.UTC)

    def marked(page_id: uuid.UUID, cites: list[str]) -> uuid.UUID:
        return insert_fact(
            admin, case_id, page_id, "consultation", value="Amoxicillin 500mg", word_ids=cites, status="suggested",
            event_date=WAS, date_basis="please_check", available_at=came, availability_basis="own_record",
        )  # fmt: skip

    facts = [marked(headed, ["w7", "w8"]), marked(reviewed, ["w5", "w6"]), marked(wordless, ["w1"])]
    entries: list[uuid.UUID] = []
    at = 1
    for row in ENTRY_LINES:
        size = len(row.split())
        got = admin.execute(
            "insert into app.record_entries (page_id, bundle_id, kind, first_n, last_n, event_date, date_basis,"
            " extraction_version) values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s,"
            " 'please_check', 'v') returning id",
            (listed, case_id, kind, at, at + size - 1, WAS),
        ).fetchone()
        assert got is not None
        entries.append(got[0])
        at += size

    async with harness(
        admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None, storage=storage,
        expert=expert, case_id=case_id, dates_of_birth=[BORN],
    ) as h:  # fmt: skip
        async with api_db.request(scope_for(expert)) as conn:
            for page_id, rows in ((headed, HEADED), (reviewed, REVIEWED), (listed, ENTRY_LINES)):
                words = [(text, line) for line, row in enumerate(rows) for text in row.split()]
                for n, (text, line) in enumerate(words, start=1):
                    sealed = await h.crypto.encrypt(
                        conn, case_id, text.encode(), purpose=word_purpose(page_id, f"w{n}")
                    )
                    top = 10 * line
                    admin.execute(
                        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
                        " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, 0.9, 'ocr')",
                        (page_id, case_id, n, f"w{n}", sealed, [0, top, 1, top, 1, top + 5, 0, top + 5]),
                    )

        await repair_twice(h, admin, case_id)
        assert [
            admin.execute(
                "select event_date, date_basis, available_at, availability_basis from app.facts where id = %s", (f,)
            ).fetchone()
            for f in facts
        ] == [
            (WAS, "line_above", None, None),  # read again under its heading, nothing dated between
            (WAS, "please_check", came, "own_record"),  # another visit's line stands between
            (WAS, "please_check", came, "own_record"),
        ]
        assert admin.execute(
            "select id, event_date, date_basis from app.record_entries where page_id = %s order by first_n",
            (listed,),
        ).fetchall() == [
            (entries[0], WAS, "please_check"),
            (entries[1], WAS, "please_check"),
            (entries[2], WAS, "please_check"),
            (entries[3], WAS, "printed"),
        ]


async def test_a_date_no_century_fits_is_kept_and_marked(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    """The date is never dropped. The day it reached the clinician, worked out from it, is worked out again."""
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
    page_id = seed.page(case_id, seed.document(case_id), 1)
    came = dt.datetime(1945, 5, 13, tzinfo=dt.UTC)
    own, received = (
        insert_fact(
            admin, case_id, page_id, "consultation", value="cough", word_ids=["w1", "w2"], status="suggested",
            event_date=dt.date(1945, 5, 12), date_basis="printed_century", available_at=came, availability_basis=basis,
        )
        for basis in ("own_record", "received_stamp")
    )  # fmt: skip
    async with harness(
        admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None, storage=storage,
        expert=expert, case_id=case_id, dates_of_birth=[BORN],
    ) as h:  # fmt: skip
        async with api_db.request(scope_for(expert)) as conn:
            for n, text in enumerate(("12/05/45", "cough"), start=1):
                sealed = await h.crypto.encrypt(conn, case_id, text.encode(), purpose=word_purpose(page_id, f"w{n}"))
                admin.execute(
                    "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
                    " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, 0.9, 'ocr')",
                    (page_id, case_id, n, f"w{n}", sealed, [0, 0, 1, 0, 1, 5, 0, 5]),
                )
        await repair_twice(h, admin, case_id)
        was = dt.date(1945, 5, 12)
        assert [
            admin.execute(
                "select event_date, date_basis, available_at, availability_basis from app.facts where id = %s", (f,)
            ).fetchone()
            for f in (own, received)
        ] == [(was, "please_check", None, None), (was, "please_check", came, "received_stamp")]


async def test_a_mark_that_comes_off_still_says_the_date_was_on_the_line_above(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    """A borrowed date's words were added to what the fact cites, so the re-read finds the date among them."""
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
    page_id = seed.page(case_id, seed.document(case_id), 1)
    above, beside = (
        insert_fact(
            admin, case_id, page_id, "consultation", value=value, word_ids=cites, status="suggested",
            event_date=day, date_basis="please_check",
        )
        for value, cites, day in (
            ("Amoxicillin 500mg", ["w1", "w2", "w3"], WAS),
            ("cough", ["w4", "w5"], dt.date(1981, 6, 14)),
        )
    )  # fmt: skip
    async with harness(
        admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None, storage=storage,
        expert=expert, case_id=case_id, dates_of_birth=[BORN],
    ) as h:  # fmt: skip
        words = [("12/05/1980", 0), ("Amoxicillin", 1), ("500mg", 1), ("14/06/1981", 2), ("cough", 2)]
        async with api_db.request(scope_for(expert)) as conn:
            for n, (text, line) in enumerate(words, start=1):
                sealed = await h.crypto.encrypt(conn, case_id, text.encode(), purpose=word_purpose(page_id, f"w{n}"))
                top = 10 * line
                admin.execute(
                    "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
                    " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, 0.9, 'ocr')",
                    (page_id, case_id, n, f"w{n}", sealed, [0, top, 1, top, 1, top + 5, 0, top + 5]),
                )
        await repair_twice(h, admin, case_id)
        assert [
            admin.execute("select event_date, date_basis from app.facts where id = %s", (f,)).fetchone()
            for f in (above, beside)
        ] == [(WAS, "line_above"), (dt.date(1981, 6, 14), "printed")]


async def test_a_date_marked_under_a_mistyped_birth_date_is_still_there_once_it_is_put_right(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    """An entry whose date cannot be right keeps it, marked, as a fact does: the date of birth may be the mistake."""
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
    page_id = seed.page(case_id, seed.document(case_id), 1)
    kind = default_library().combine(*LAUNCH.codes).entry_kinds()[0]["key"]
    words = "06/09/1980 or 07/10/1981 seen".split()
    was = dt.date(1980, 9, 6)
    admin.execute(
        "insert into app.record_entries (page_id, bundle_id, kind, first_n, last_n, event_date, date_basis,"
        " extraction_version) values (%s, (select bundle_id from app.cases where id = %s), %s, 1, %s, %s, 'printed',"
        " 'v')",
        (page_id, case_id, kind, len(words), was),
    )
    born = [dt.date(1990, 3, 14)]  # mistyped
    async with harness(
        admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None, storage=storage,
        expert=expert, case_id=case_id, dates_of_birth=born,
    ) as h:  # fmt: skip
        async with api_db.request(scope_for(expert)) as conn:
            for n, text in enumerate(words, start=1):
                sealed = await h.crypto.encrypt(conn, case_id, text.encode(), purpose=word_purpose(page_id, f"w{n}"))
                admin.execute(
                    "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
                    " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, 0.9, 'ocr')",
                    (page_id, case_id, n, f"w{n}", sealed, [0, 0, 1, 0, 1, 5, 0, 5]),
                )

        def stored() -> Any:
            return admin.execute(
                "select event_date, date_basis from app.record_entries where page_id = %s", (page_id,)
            ).fetchall()

        await repair_twice(h, admin, case_id)
        assert stored() == [(was, "please_check")]
        born[0] = dt.date(1969, 3, 14)  # put right
        await repair_twice(h, admin, case_id)
        assert stored() == [(was, "please_check")]
