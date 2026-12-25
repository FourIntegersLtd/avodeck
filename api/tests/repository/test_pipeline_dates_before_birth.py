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
from tests.repository.test_pipeline_support import harness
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

        for _ in range(2):  # a second run changes nothing more
            assert (await h.client.post(f"/v1/cases/{case_id}/repair-fact-dates")).status_code == 202
            assert set((await h.drain()).values()) == {"done"}
            assert [dated("record_entries", e) for e in entries] == [
                (None, "please_check"),  # no century fits a life that began in 1969
                (old[1], "please_check"),  # printed in full: kept so it can be listed, and marked
                (dt.date(1972, 7, 4), "printed_century"),  # the other century fits
                (old[3], "printed"),
                (None, "please_check"),  # two dates, neither chosen
            ]
            assert [dated("record_entries", e) for e in above] == [
                (dt.date(1945, 11, 8), "please_check"),
                (None, "please_check"),
            ]
            assert dated("facts", cleared) == (old[3], "printed")
            assert dated("facts", typed) == (old[1], "expert_entered")
            assert dated("facts", century) == (None, "please_check")
            assert dated("facts", printed) == (old[1], "please_check")
            assert dated("facts", fine) == (old[3], "printed")
            assert dated("facts", checked) == (old[1], "printed"), "the expert's own check is never rewritten"
