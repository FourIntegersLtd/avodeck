"""Slice A: repair_fact_dates job fills event_date from printed words (F12)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from app.core.packs import MergedPack, default_library
from app.core.storage import CaseFileStorage
from app.features.pipeline import date_repair, dates
from tests.repository.test_pipeline_support import harness
from tests.support.db import scope_for
from tests.support.facts_seed import insert_fact
from tests.support.files import local_storage
from tests.support.packs import BOTH, FIXTURE, LAUNCH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


async def test_repair_job_sets_event_date_from_printed_words(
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
    page_id = seed.page(case_id, doc, 1)
    pack = default_library().combine(*LAUNCH.codes)
    kind = pack.fact_kinds()[0]["key"]
    field = dates.date_field(pack, kind)
    assert field is not None
    fact_id = insert_fact(
        admin,
        case_id,
        page_id,
        kind,
        fields={field: "03/04/2024"},
        value="review",
        word_ids=["w1", "w2"],
        event_date=None,
        status="verified",
    )
    async with harness(
        admin=admin,
        api_db=api_db,
        worker_dsn=worker_dsn,
        auth_env=auth_env,
        client_for=None,
        storage=storage,
        expert=expert,
        case_id=case_id,
        ocr_store=None,
    ) as h:
        from app.features.pipeline.paths import word_purpose

        async with api_db.request(scope_for(expert)) as conn:
            for n, word_id, text in ((1, "w1", "03/04/2024"), (2, "w2", "review")):
                sealed = await h.crypto.encrypt(conn, case_id, text.encode(), purpose=word_purpose(page_id, word_id))
                admin.execute(
                    "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
                    " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, 0.9, 'ocr')",
                    (page_id, case_id, n, word_id, sealed, [0, 0, 1, 0, 1, 1, 0, 1]),
                )
        resp = await h.client.post(f"/v1/cases/{case_id}/repair-fact-dates")
        assert resp.status_code == 202
        await h.drain()
        row = admin.execute("select event_date, date_basis from app.facts where id = %s", (fact_id,)).fetchone()
        assert row == (dt.date(2024, 4, 3), "printed")


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
async def test_repair_job_dates_an_undated_entry_and_leaves_a_dated_one_alone(
    combo: Combo,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=combo.case_row())
    page_id = seed.page(case_id, seed.document(case_id), 1)
    spoken = "Date of birth 12-May-1986 Seen 27-Sep-2018 by nurse".split()
    checked = "Seen 03-Apr-2019 by nurse".split()
    nothing = "no date is printed here".split()
    rows = [nothing, spoken, checked]  # one printed line each, top to bottom
    words = [w for row in rows for w in row]
    already = dt.date(2020, 1, 1)

    def entry(first: int, last: int, when: dt.date | None, basis: str | None) -> uuid.UUID:
        row = admin.execute(
            "insert into app.record_entries"
            " (page_id, bundle_id, kind, first_n, last_n, event_date, date_basis, extraction_version)"
            " values (%s, (select bundle_id from app.cases where id = %s), 'consultation', %s, %s, %s, %s, 'v1')"
            " returning id",
            (page_id, case_id, first, last, when, basis),
        ).fetchone()
        assert row is not None
        return uuid.UUID(str(row[0]))

    blank = entry(1, len(nothing), None, None)
    undated = entry(len(nothing) + 1, len(nothing) + len(spoken), None, None)
    dated = entry(len(nothing) + len(spoken) + 1, len(words), already, "printed")
    async with harness(
        admin=admin,
        api_db=api_db,
        worker_dsn=worker_dsn,
        auth_env=auth_env,
        client_for=None,
        storage=storage,
        expert=expert,
        case_id=case_id,
        ocr_store=None,
        dates_of_birth=[dt.date(1986, 5, 12)],
    ) as h:
        from app.features.pipeline.paths import word_purpose

        async with api_db.request(scope_for(expert)) as conn:
            line_of = [i for i, row in enumerate(rows) for _ in row]
            for n, text in enumerate(words, start=1):
                top = 10 * line_of[n - 1]
                sealed = await h.crypto.encrypt(conn, case_id, text.encode(), purpose=word_purpose(page_id, f"w{n}"))
                admin.execute(
                    "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
                    " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, 0.9, 'ocr')",
                    (page_id, case_id, n, f"w{n}", sealed, [0, top, 1, top, 1, top + 5, 0, top + 5]),
                )
        resp = await h.client.post(f"/v1/cases/{case_id}/repair-fact-dates")
        assert resp.status_code == 202
        await h.drain()

        def row(entry_id: uuid.UUID) -> tuple[Any, ...]:
            got = admin.execute("select event_date, date_basis from app.record_entries where id = %s", (entry_id,))
            return got.fetchone() or ()

        assert row(undated) == (dt.date(2018, 9, 27), "printed"), "the date of birth was not used"
        assert row(dated) == (already, "printed"), "an entry that has a date is never changed"
        assert row(blank) == (None, None)


# ---- century rule and the line above (pure) -------------------------------------------------


def _written(day: int, month: int, year: int, order: str, *, short: bool) -> str:
    yy = f"{year % 100:02d}" if short else str(year)
    first, second = (day, month) if order == "DMY" else (month, day)
    return f"{first:02d}/{second:02d}/{yy}"


def _page(*lines: str) -> tuple[list[tuple[str, str]], dict[str, int]]:
    ordered: list[tuple[str, str]] = []
    line_of: dict[str, int] = {}
    for number, line in enumerate(lines):
        for token in line.split():
            word_id = f"w{len(ordered) + 1}"
            ordered.append((word_id, token))
            line_of[word_id] = number
    return ordered, line_of


def _above(
    pack: MergedPack,
    ordered: Sequence[tuple[str, str]],
    line_of: Mapping[str, int],
    cite: Sequence[str],
    fields: Mapping[str, Any] | None = None,
    anchor: dt.date = dt.date(2000, 1, 1),
) -> tuple[dt.date | None, str | None, list[str]]:
    return date_repair.line_above_date("result", fields or {}, cite, ordered, set(), line_of, pack, anchor=anchor)


@pytest.fixture
def launch_pack():  # type: ignore[no-untyped-def]
    return default_library().combine(*LAUNCH.codes)


def test_a_two_digit_year_gets_a_century_when_allowed_and_not_otherwise(launch_pack) -> None:  # type: ignore[no-untyped-def]
    ordered, _ = _page("03/04/87 review")
    kind = launch_pack.fact_kinds()[0]["key"]
    off = date_repair.resolve_fact_event_date(kind, {}, ["w1"], ordered, set(), launch_pack)
    on = date_repair.resolve_fact_event_date(
        kind, {}, ["w1"], ordered, set(), launch_pack, allow_century=True, anchor=dt.date(2000, 1, 1)
    )
    assert off == (None, None)
    assert on == (dt.date(1987, 4, 3), dates.PRINTED_CENTURY)


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.codes[0])
def test_the_century_rule_follows_the_packs_date_order(combo: Combo) -> None:
    pack = default_library().combine(*combo.codes)
    ordered, _ = _page(_written(3, 4, 1987, pack.date_order, short=True) + " review")
    got = date_repair.resolve_fact_event_date(
        "x", {}, ["w1"], ordered, set(), pack, allow_century=True, anchor=dt.date(2000, 1, 1)
    )
    assert got == (dt.date(1987, 4, 3), dates.PRINTED_CENTURY)


def test_a_four_digit_date_keeps_the_printed_basis(launch_pack) -> None:  # type: ignore[no-untyped-def]
    ordered, _ = _page("03/04/1987 review")
    got = date_repair.resolve_fact_event_date(
        "x", {}, ["w1"], ordered, set(), launch_pack, allow_century=True, anchor=dt.date(2000, 1, 1)
    )
    assert got == (dt.date(1987, 4, 3), dates.PRINTED)


def test_an_unreadable_date_stays_empty(launch_pack) -> None:  # type: ignore[no-untyped-def]
    ordered, _ = _page("181.88 review")
    got = date_repair.resolve_fact_event_date(
        "x", {}, ["w1"], ordered, set(), launch_pack, allow_century=True, anchor=dt.date(2000, 1, 1)
    )
    assert got == (None, None)


def test_a_result_mid_line_takes_the_date_at_the_start_of_its_line(launch_pack) -> None:  # type: ignore[no-untyped-def]
    ordered, line_of = _page("21/10/87 FBC nad Hb 112 g/L")
    when, basis, ids = _above(launch_pack, ordered, line_of, ["w5", "w6", "w7"])
    assert (when, basis) == (dt.date(1987, 10, 21), dates.LINE_ABOVE)
    assert ids == ["w1"]


def test_a_result_takes_the_date_from_the_line_immediately_above(launch_pack) -> None:  # type: ignore[no-untyped-def]
    ordered, line_of = _page("21/10/1987 FBC", "Hb 112 g/L")
    assert _above(launch_pack, ordered, line_of, ["w4", "w5"]) == (dt.date(1987, 10, 21), dates.LINE_ABOVE, ["w1"])


def test_a_date_two_lines_up_is_too_far(launch_pack) -> None:  # type: ignore[no-untyped-def]
    ordered, line_of = _page("21/10/1987 FBC", "nad", "Hb 112 g/L")
    assert _above(launch_pack, ordered, line_of, ["w5", "w6"]) == (None, None, [])


def test_a_date_below_is_never_used(launch_pack) -> None:  # type: ignore[no-untyped-def]
    ordered, line_of = _page("Hb 112 g/L", "21/10/1987 FBC")
    assert _above(launch_pack, ordered, line_of, ["w1", "w2"]) == (None, None, [])


def test_no_date_on_the_page_leaves_the_fact_undated(launch_pack) -> None:  # type: ignore[no-untyped-def]
    ordered, line_of = _page("Hb 112 g/L")
    assert _above(launch_pack, ordered, line_of, ["w1"]) == (None, None, [])


def test_the_nearest_date_above_wins(launch_pack) -> None:  # type: ignore[no-untyped-def]
    ordered, line_of = _page("01/01/1987 old", "21/10/1987 FBC Hb 112")
    assert _above(launch_pack, ordered, line_of, ["w6", "w7"])[0] == dt.date(1987, 10, 21)


def test_a_two_digit_date_above_gets_the_century_rule(launch_pack) -> None:  # type: ignore[no-untyped-def]
    ordered, line_of = _page("21/10/87 FBC Hb 112")
    assert _above(launch_pack, ordered, line_of, ["w4", "w5"])[:2] == (dt.date(1987, 10, 21), dates.LINE_ABOVE)


def test_a_fact_with_a_pointer_is_not_given_a_date_from_the_line(launch_pack) -> None:  # type: ignore[no-untyped-def]
    ordered, line_of = _page("21/10/1987 FBC Hb 112")
    field = dates.date_field(launch_pack, "result")
    assert field is not None
    assert _above(launch_pack, ordered, line_of, ["w4", "w5"], {field: "05/05/1990"}) == (None, None, [])


def test_a_kind_without_a_date_field_is_not_given_one() -> None:
    pack = default_library().combine(*FIXTURE.codes)
    ordered, line_of = _page("10/21/1987 FBC Hb 112")
    got = date_repair.line_above_date("measurement", {}, ["w4"], ordered, set(), line_of, pack)
    assert got == (None, None, [])


def test_the_line_above_reads_in_the_packs_date_order(monkeypatch: pytest.MonkeyPatch) -> None:
    pack = default_library().combine(*FIXTURE.codes)
    monkeypatch.setattr(dates, "date_field", lambda _p, _k: "when")
    ordered, line_of = _page("10/21/87 FBC Hb 112")
    got = date_repair.line_above_date(
        "measurement", {}, ["w4"], ordered, set(), line_of, pack, anchor=dt.date(2000, 1, 1)
    )
    assert got == (dt.date(1987, 10, 21), dates.LINE_ABOVE, ["w1"])


def test_lines_are_told_apart_by_their_height_on_the_page() -> None:
    def box(y: float) -> list[float]:
        return [0.0, y, 1.0, y, 1.0, y + 10, 0.0, y + 10]

    got = dates.line_numbers([("a", box(100)), ("b", box(101)), ("c", box(130)), ("d", [])])
    assert got["a"] == got["b"]
    assert got["c"] == got["a"] + 1
    assert got["d"] not in (got["a"], got["c"], got["c"] + 1)  # an unreadable box is never "the same line"


async def _store_words(h, admin, api_db, expert, case_id, page_id, rows) -> None:  # type: ignore[no-untyped-def]
    from app.features.pipeline.paths import word_purpose

    async with api_db.request(scope_for(expert)) as conn:
        for n, (word_id, text, y) in enumerate(rows, start=1):
            sealed = await h.crypto.encrypt(conn, case_id, text.encode(), purpose=word_purpose(page_id, word_id))
            admin.execute(
                "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
                " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, 0.9, 'ocr')",
                (page_id, case_id, n, word_id, sealed, [0, y, 1, y, 1, y + 10, 0, y + 10]),
            )


async def test_repair_job_reads_century_and_line_above_for_suggested_facts(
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
    page_id = seed.page(case_id, doc, 1)
    pack = default_library().combine(*LAUNCH.codes)
    kind = next(k["key"] for k in pack.fact_kinds() if dates.date_field(pack, k["key"]))
    field = dates.date_field(pack, kind)
    assert field is not None
    rows = [
        ("w1", "03/04/87", 0),
        ("w2", "review", 0),
        ("w3", "12/05/1990", 100),
        ("w4", "seen", 100),
        ("w5", "181.88", 200),
        ("w6", "other", 200),
        ("w7", "Hb", 300),
        ("w8", "112", 300),
    ]

    def fact(fields: dict[str, str], value: str, word: str) -> uuid.UUID:
        return insert_fact(
            admin, case_id, page_id, kind, fields=fields, value=value, word_ids=[word], status="suggested"
        )

    short = fact({field: "03/04/87"}, "a", "w1")
    full = fact({field: "12/05/1990"}, "b", "w3")
    bad = fact({field: "181.88"}, "c", "w5")
    mid = fact({}, "d", "w8")
    async with harness(
        admin=admin,
        api_db=api_db,
        worker_dsn=worker_dsn,
        auth_env=auth_env,
        client_for=None,
        storage=storage,
        expert=expert,
        case_id=case_id,
        ocr_store=None,
    ) as h:
        await _store_words(h, admin, api_db, expert, case_id, page_id, rows)
        resp = await h.client.post(f"/v1/cases/{case_id}/repair-fact-dates")
        assert resp.status_code == 202
        await h.drain()
        got = {
            fid: admin.execute("select event_date, date_basis from app.facts where id = %s", (fid,)).fetchone()
            for fid in (short, full, bad, mid)
        }
    assert got[short] == (dt.date(1987, 4, 3), "printed_century")
    assert got[full] == (dt.date(1990, 5, 12), "printed")
    assert got[bad] == (None, None)
    assert got[mid] == (None, None)  # the line above it holds no readable date


async def test_repair_job_takes_back_a_suggestions_date_that_is_not_printed_where_it_is(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    """Facts stored before BLOCKS-004: free, no model is asked. What the expert checked is left alone."""
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
    page_id = seed.page(case_id, seed.document(case_id), 1)
    pack = default_library().combine(*LAUNCH.codes)
    field = dates.date_field(pack, "result")
    assert field is not None
    rows = [("w1", "12.5.86", 0), ("w2", "TSH", 0), ("w3", "8.9", 0), ("w4", "19.9.86", 100), ("w5", "TSH", 100)]
    rows += [("w6", "3", 200), ("w7", "Feb", 200), ("w8", "2024", 200), ("w9", "seen", 300), ("w10", "TSH", 400)]
    wrong = dt.date(1988, 6, 12)

    def fact(word: str, pointed: str | None, when: dt.date, status: str = "suggested") -> uuid.UUID:
        return insert_fact(
            admin, case_id, page_id, "result", fields={field: pointed} if pointed else {}, value="TSH",
            word_ids=[word], status=status, event_date=when, date_basis="printed_century",
        )  # fmt: skip

    bad = fact("w2", None, wrong)  # its details lost a date that is not on the page
    other_line = fact("w5", "12.5.86", dt.date(1986, 5, 12))
    good = fact("w5", "19.9.86", dt.date(1986, 9, 19))
    checked = fact("w2", None, wrong, "verified")
    spoken = fact("w10", None, dt.date(2024, 2, 3))  # the model wrote 03/02/2024, which is not how the page has it
    admin.execute(
        "update app.facts set available_at = event_date, availability_basis = 'own_record' where id = %s", (other_line,)
    )
    async with harness(
        admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None, storage=storage,
        expert=expert, case_id=case_id, ocr_store=None,
    ) as h:  # fmt: skip
        await _store_words(h, admin, api_db, expert, case_id, page_id, rows)
        assert (await h.client.post(f"/v1/cases/{case_id}/repair-fact-dates")).status_code == 202
        assert set((await h.drain()).values()) == {"done"}

    def row(fact_id: uuid.UUID) -> Any:
        return admin.execute(
            "select event_date, date_basis, date_word_ids from app.facts where id = %s", (fact_id,)
        ).fetchone()

    assert row(bad) == (None, "please_check", []), "a stored date is never swapped for the line above's"
    assert row(other_line) == (dt.date(1986, 5, 12), "please_check", ["w1"]), "printed, but on another visit's line"
    assert row(good) == (dt.date(1986, 9, 19), "printed_century", ["w4"]), "the date holds and now has its words"
    assert row(spoken) == (dt.date(2024, 2, 3), "printed", ["w6", "w7", "w8"])
    arrived = admin.execute("select available_at, availability_basis from app.facts where id = %s", (other_line,))
    assert arrived.fetchone() == (None, None), "worked out again from the date as it is now"
    assert row(checked) == (wrong, "printed_century", []), "the expert's own check is never rewritten"


@pytest.mark.parametrize(
    ("page", "basis"),
    [
        (["12/05/2021 Consultation", "Review: 14/06/2021", "Amoxicillin 500mg"], "please_check"),
        (["Collected: 12/05/2021", "Reported: 13/05/2021 14:20", "TSH 4"], "printed"),
        (["12/05/2021 Consultation", "01/02/2020 previous BP 150/95"], "please_check"),
        (["12/05/2021 Consultation", "Amoxicillin 500mg"], "printed"),
        (["12/05/2021 seen for Amoxicillin 500mg"], "printed"),
    ],
)
async def test_repair_job_never_swaps_a_stored_date_for_the_one_on_the_line_above(
    page: list[str],
    basis: str,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    """The fact's pointer was dropped when it was stored, so the job has only the date itself to go by."""
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
    page_id = seed.page(case_id, seed.document(case_id), 1)
    texts = [(text, 100 * line) for line, row in enumerate(page) for text in row.split()]
    rows = [(f"w{n}", text, top) for n, (text, top) in enumerate(texts, start=1)]
    day = dt.date(2021, 5, 12)
    stored = insert_fact(
        admin, case_id, page_id, "result", value="x", word_ids=[f"w{n}" for n in range(len(rows) - 1, len(rows) + 1)],
        event_date=day, date_basis="printed", status="suggested",
    )  # fmt: skip
    async with harness(
        admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None, storage=storage,
        expert=expert, case_id=case_id, ocr_store=None,
    ) as h:  # fmt: skip
        await _store_words(h, admin, api_db, expert, case_id, page_id, rows)
        for _ in range(2):
            assert (await h.client.post(f"/v1/cases/{case_id}/repair-fact-dates")).status_code == 202
            assert set((await h.drain()).values()) == {"done"}
            got = admin.execute(
                "select event_date, date_basis, cardinality(word_ids) from app.facts where id = %s", (stored,)
            ).fetchone()
            assert got == (day, basis, 2), "the date, how it was read and what the fact cites stay as they were"
