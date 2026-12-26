"""The date repair job never puts a wrong date in place of a stored one, never drops one that is printed, and gives the
same answer when run again (F12; review of the combined dates work, B1 and B2). Made-up pages."""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from app.core.storage import CaseFileStorage
from app.features.pipeline.paths import word_purpose
from tests.repository.test_pipeline_support import harness, repair_twice
from tests.support.db import scope_for
from tests.support.facts_seed import insert_fact
from tests.support.files import local_storage
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

DAY = dt.date(2021, 5, 12)
HEADING = dt.date(1980, 5, 12)


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


class Case:
    def __init__(self, admin: psycopg.Connection, seed: Seed) -> None:
        self.admin = admin
        self.expert = seed.person()
        self.case_id = seed.case(seed.org(members={self.expert: "owner"}), self.expert, packs=LAUNCH.case_row())
        self.document = seed.document(self.case_id)
        self.page_id = seed.page(self.case_id, self.document, 1)

    async def run(
        self,
        lines: list[str],
        cited: str,
        stored: dt.date | None,
        basis: str | None,
        *,
        api_db: Database,
        worker_dsn: str,
        auth_env: dict[str, str],
        storage: CaseFileStorage,
        fields: dict[str, str] | None = None,
        born: list[dt.date] | None = None,
        status: str = "suggested",
    ) -> tuple[Any, ...]:
        """Stores a suggestion citing `cited` on a page of `lines`, repairs twice, and reads it back."""
        words = [(text, line) for line, row in enumerate(lines) for text in row.split()]
        want = cited.split()
        at = next(i for i in range(len(words)) if [t for t, _ in words[i : i + len(want)]] == want)
        fact = insert_fact(
            self.admin, self.case_id, self.page_id, "consultation", fields=fields or {}, value=cited,
            word_ids=[f"w{n}" for n in range(at + 1, at + len(want) + 1)], event_date=stored, date_basis=basis,
            status=status,
        )  # fmt: skip
        async with harness(
            admin=self.admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None,
            storage=storage, expert=self.expert, case_id=self.case_id, dates_of_birth=born or [],
        ) as h:  # fmt: skip
            async with api_db.request(scope_for(self.expert)) as conn:
                for n, (text, line) in enumerate(words, start=1):
                    sealed = await h.crypto.encrypt(
                        conn, self.case_id, text.encode(), purpose=word_purpose(self.page_id, f"w{n}")
                    )
                    top = 10 * line
                    self.admin.execute(
                        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
                        " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, 0.9, 'ocr')",
                        (self.page_id, self.case_id, n, f"w{n}", sealed, [0, top, 1, top, 1, top + 5, 0, top + 5]),
                    )
            await repair_twice(h, self.admin, self.case_id)
        got = self.admin.execute("select event_date, date_basis from app.facts where id = %s", (fact,)).fetchone()
        assert got is not None
        return tuple(got)


@pytest.fixture
def case(admin: psycopg.Connection, seed: Seed) -> Case:
    return Case(admin, seed)


@pytest.fixture
def env(api_db: Database, worker_dsn: str, auth_env: dict[str, str], storage: CaseFileStorage) -> dict[str, Any]:
    return {"api_db": api_db, "worker_dsn": worker_dsn, "auth_env": auth_env, "storage": storage}


@pytest.mark.parametrize(
    ("lines", "cited"),
    [
        (["BP 140/90 (previous 01/02/2020)", "Signed 12/05/2021"], "BP 140/90 (previous 01/02/2020)"),
        (["Review due 14/06/2021 bloods", "Signed 12/05/2021"], "Review due 14/06/2021 bloods"),
    ],
)
async def test_another_date_in_the_cited_words_never_replaces_the_stored_one(
    case: Case, env: dict[str, Any], lines: list[str], cited: str
) -> None:
    """B1: with no pointer kept, the only date in the cited words is not the fact's by itself."""
    assert await case.run(lines, cited, DAY, "printed", **env) == (DAY, "please_check")


@pytest.mark.parametrize(
    ("lines", "stored", "after"),
    [
        (["Reviewed: 01/02/2020", "TSH 4", "Collected 12/05/2021"], DAY, (DAY, "please_check")),
        (["Reviewed: 01/02/2020", "TSH 4"], DAY, (None, "please_check")),  # printed nowhere: taken back, once
        (["Reviewed: 01/02/2020", "TSH 4"], None, (None, "please_check")),  # a date the first reading refused
    ],
)
async def test_a_refused_date_is_never_filled_from_the_line_above(
    case: Case, env: dict[str, Any], lines: list[str], stored: dt.date | None, after: tuple[Any, ...]
) -> None:
    """B2: the second run used to take the line above for a fact the first run had marked."""
    basis = "printed" if stored else "please_check"
    assert await case.run(lines, "TSH 4", stored, basis, **env) == after


@pytest.mark.parametrize("fields", [{}, {"date": "12/05/2021"}], ids=["no pointer", "pointer"])
async def test_a_date_printed_only_below_the_fact_is_kept_and_marked(
    case: Case, env: dict[str, Any], fields: dict[str, str]
) -> None:
    lines = ["Amoxicillin 500mg", "take with food", "Signed 12/05/2021"]
    got = await case.run(lines, "Amoxicillin 500mg", DAY, "printed", fields=fields, **env)
    assert got == (DAY, "please_check")


async def test_a_kept_pointer_may_correct_the_stored_date(case: Case, env: dict[str, Any]) -> None:
    lines = ["12/05/2021 Consultation", "Amoxicillin 500mg"]
    got = await case.run(
        lines, "Amoxicillin 500mg", dt.date(2019, 1, 1), "printed", fields={"date": "12/05/2021"}, **env
    )
    assert got == (DAY, "printed")


async def test_the_other_century_of_the_same_printed_date_is_taken(case: Case, env: dict[str, Any]) -> None:
    got = await case.run(
        ["04/07/72 rash"], "rash", dt.date(1872, 7, 4), "printed_century", born=[dt.date(1969, 3, 14)], **env
    )
    assert got[0] == dt.date(1972, 7, 4)


@pytest.mark.parametrize(
    ("lines", "after"),
    [
        (["12/05/1980 Consultation", "Seen by Dr A", "Amoxicillin 500mg"], "line_above"),
        (["12/05/80 Consultation", "Seen by Dr A", "Amoxicillin 500mg"], "line_above"),
        (["12/05/1980 Consultation", "previous BP 01/02/1980", "Amoxicillin 500mg"], "please_check"),
        (["Amoxicillin 500mg", "Signed 12/05/1980"], "please_check"),
    ],
)
async def test_a_mark_comes_off_only_when_the_same_date_is_read_again(
    case: Case, env: dict[str, Any], lines: list[str], after: str
) -> None:
    got = await case.run(lines, "Amoxicillin 500mg", HEADING, "please_check", born=[dt.date(1969, 3, 14)], **env)
    assert got == (HEADING, after)


async def test_a_borrowed_two_digit_date_still_says_it_was_on_the_line_above(case: Case, env: dict[str, Any]) -> None:
    got = await case.run(
        ["12/05/80", "Amoxicillin 500mg"],
        "12/05/80 Amoxicillin 500mg",
        HEADING,
        "please_check",
        born=[dt.date(1969, 3, 14)],
        **env,
    )
    assert got == (HEADING, "line_above")


@pytest.mark.parametrize("basis", ["printed", "please_check"])
async def test_a_date_after_the_records_were_received_stays_marked_as_time_passes(
    case: Case, env: dict[str, Any], basis: str
) -> None:
    """ "In the future" is judged against the day the records were received, not the day the job runs."""
    case.admin.execute("update app.documents set received_on = %s where id = %s", (dt.date(2021, 1, 1), case.document))
    got = await case.run(["12/05/2021 Consultation", "Amoxicillin 500mg"], "Amoxicillin 500mg", DAY, basis, **env)
    assert got == (DAY, "please_check")


@pytest.mark.parametrize(
    ("lines", "stored", "basis", "born"),
    [
        (["Name A 14/03/1969", "TSH 4"], dt.date(1969, 3, 14), "printed", [dt.date(1969, 3, 14)]),
        (["12/05/21 seen", "TSH 4"], dt.date(2021, 12, 5), "printed_century", []),  # day and month swapped
        (["05/12/2021 Consultation", "TSH 4"], DAY, "printed", []),
        (["note", "Signed 01/02/20", "12/05/ 21 TSH 4"], dt.date(2020, 2, 1), "printed", []),  # split over words
    ],
    ids=["birth date", "swapped, two-digit year", "swapped", "own line split"],
)
async def test_a_second_run_never_takes_the_mark_off_a_wrong_date(
    case: Case, env: dict[str, Any], lines: list[str], stored: dt.date, basis: str, born: list[dt.date]
) -> None:
    # A stored date that is the recorded date of birth is cleared and stays marked; any other stays, marked.
    after = None if stored in born else stored
    assert await case.run(lines, "TSH 4", stored, basis, born=born, **env) == (after, "please_check")


@pytest.mark.parametrize(
    "written",
    ["12th May 2021", "12 May 21", "12-May-21", "May 12, 2021", "12 / 05 / 2021", "Seen(12/05/2021)"],
)
async def test_a_date_printed_in_a_form_not_read_is_kept_and_marked(
    case: Case, env: dict[str, Any], written: str
) -> None:
    got = await case.run([written, "take with food", "TSH 4"], "TSH 4", DAY, "printed", **env)
    assert got == (DAY, "please_check")


@pytest.mark.parametrize("fields", [{}, {"date": "06/09/10"}], ids=["no pointer", "pointer"])
async def test_a_possible_century_is_not_swapped_when_later_records_arrive(
    case: Case, env: dict[str, Any], fields: dict[str, str]
) -> None:
    """The day the records were received moves on as records are added; the pages did not get any later."""
    case.admin.execute("update app.documents set received_on = %s where id = %s", (dt.date(2024, 1, 1), case.document))
    got = await case.run(["06/09/10 TSH 4"], "TSH 4", dt.date(1910, 9, 6), "printed_century", fields=fields, **env)
    assert got == (dt.date(1910, 9, 6), "printed_century")


async def test_a_birth_date_in_the_cited_words_is_never_a_facts_date(case: Case, env: dict[str, Any]) -> None:
    """With no pointer the only date cited was taken, a birth date too."""
    got = await case.run(
        ["DOB 14/03/1969 TSH 4"], "DOB 14/03/1969 TSH 4", None, None, born=[dt.date(1969, 3, 14)], **env
    )
    assert got == (None, None)


async def test_a_mark_put_on_under_a_heading_stays_on_a_second_run(case: Case, env: dict[str, Any]) -> None:
    """The first run marks it (its own line opens with a date); the second saw the same day there and unmarked it."""
    got = await case.run(["12/05/2021 Consultation", "12/05/21 TSH 4"], "TSH 4", DAY, "printed", **env)
    assert got == (DAY, "please_check")


async def test_a_checked_fact_never_gains_an_unsure_date(case: Case, env: dict[str, Any]) -> None:
    lines = ["12/05/2021 Consultation", "Review: 14/06/2021", "TSH 4"]
    got = await case.run(lines, "TSH 4", None, None, fields={"date": "12/05/2021"}, status="verified", **env)
    assert got == (None, None)


@pytest.mark.parametrize(
    "lines", [["DOB 14/03/1969 TSH 4"], ["DOB 14/03/1969", "TSH 4"]], ids=["same line", "line above"]
)
async def test_a_labelled_birth_date_is_never_a_facts_date_with_none_recorded(
    case: Case, env: dict[str, Any], lines: list[str]
) -> None:
    cited = lines[-1]
    assert await case.run(lines, cited, None, None, **env) == (None, None)


async def test_a_checked_fact_gains_no_date_the_software_worked_out(case: Case, env: dict[str, Any]) -> None:
    """A century chosen after the expert checked it would show as certain: they never saw it."""
    lines = ["12/05/86 TSH 4"]
    assert await case.run(lines, "12/05/86 TSH 4", None, None, status="verified", **env) == (None, None)


BORN = [dt.date(1969, 3, 14)]


@pytest.mark.parametrize(
    ("lines", "born"),
    [
        (["DOB:", "02/05/2019 TSH 4"], []),
        (["Born 02/05/2019 TSH 4"], BORN),
    ],
    ids=["label alone", "not the recorded birth date"],
)
async def test_a_date_a_birth_label_may_not_own_leaves_the_fact_marked_never_silently_undated(
    case: Case, env: dict[str, Any], lines: list[str], born: list[dt.date]
) -> None:
    cited = lines[-1].removeprefix("Born ")
    assert await case.run(lines, cited, None, None, born=born, **env) == (None, "please_check")


async def test_another_date_after_a_label_alone_is_kept_and_marked_when_the_birth_date_is_recorded(
    case: Case, env: dict[str, Any]
) -> None:
    got = await case.run(["DOB:", "02/05/2019 TSH 4"], "02/05/2019 TSH 4", None, None, born=BORN, **env)
    assert got == (dt.date(2019, 5, 2), "please_check")


@pytest.mark.parametrize("born", [[], BORN], ids=["none recorded", "recorded and the same"])
async def test_a_date_right_after_a_birth_label_on_its_line_is_left_out_with_no_mark(
    case: Case, env: dict[str, Any], born: list[dt.date]
) -> None:
    assert await case.run(["DOB: 14/03/1969", "TSH 4"], "TSH 4", None, None, born=born, **env) == (None, None)


@pytest.mark.parametrize(
    "line", ["DOB (14/03/1969) TSH 4", "Date of birth: [14/03/1969] TSH 4", "DOB - (14/03/1969) TSH 4"]
)
async def test_brackets_between_a_birth_label_and_its_date_do_not_hide_it(
    case: Case, env: dict[str, Any], line: str
) -> None:
    assert await case.run([line], line, None, None, **env) == (None, None)


BIRTH_NOTE = ["10/05/2019 Baby born.", "12/05/2019 Discharged, Hb 98"]


@pytest.mark.parametrize("born", [[], BORN], ids=["none recorded", "recorded"])
async def test_born_at_the_end_of_a_sentence_is_not_a_birth_label(
    case: Case, env: dict[str, Any], born: list[dt.date]
) -> None:
    got = await case.run(BIRTH_NOTE, BIRTH_NOTE[1], None, None, born=born, **env)
    assert got == (dt.date(2019, 5, 12), "printed")


async def test_two_dates_around_born_stay_two_dates(case: Case, env: dict[str, Any]) -> None:
    line = " ".join(BIRTH_NOTE)
    assert await case.run([line], line, None, None, **env) == (None, None)


@pytest.mark.parametrize("cited", ["TSH 4", "02/07/2019 TSH 4"])
async def test_a_doubtful_birth_reading_never_lets_another_date_through_unmarked(
    case: Case, env: dict[str, Any], cited: str
) -> None:
    lines = ["Visit 01/06/2019 DOB:", "02/07/2019 TSH 4"]
    assert await case.run(lines, cited, None, None, **env) == (None, "please_check")


@pytest.mark.parametrize(
    "lines",
    [["DOB:", "- 02/05/2019 TSH 4"], ["DOB:", "| 02/05/2019 TSH 4"], ["DOB: ( ) 02/05/2019 TSH 4"],
     ["DOB: || 02/05/2019 TSH 4"]],
    ids=["dash opens the line", "bar opens the line", "empty brackets", "empty cell"],
)  # fmt: skip
async def test_punctuation_after_an_empty_birth_label_is_not_the_label(
    case: Case, env: dict[str, Any], lines: list[str]
) -> None:
    assert await case.run(lines, "TSH 4", None, None, **env) == (None, "please_check")


async def test_one_cell_border_between_a_birth_label_and_its_date_is_no_doubt(case: Case, env: dict[str, Any]) -> None:
    assert await case.run(["DOB | 14/03/1969", "TSH 4"], "TSH 4", None, None, **env) == (None, None)


@pytest.mark.parametrize("basis", ["printed", "line_above"])
async def test_the_repair_marks_a_doubtful_date_whatever_words_are_kept_with_it(
    case: Case, env: dict[str, Any], basis: str
) -> None:
    lines = ["Visit 01/06/2019 DOB:", "02/07/2019 TSH 4"]
    got = await case.run(lines, "TSH 4", dt.date(2019, 6, 1), basis, **env)
    assert got == (dt.date(2019, 6, 1), "please_check")


async def test_the_pointer_still_corrects_a_stored_date_beside_a_doubtful_birth_reading(
    case: Case, env: dict[str, Any]
) -> None:
    lines = ["DOB", "01/06/2019 TSH 4", "01/07/2019 Hb 98"]
    got = await case.run(lines, "Hb 98", dt.date(2019, 6, 1), "printed", fields={"date": "01/07/2019"}, **env)
    assert got == (dt.date(2019, 7, 1), "please_check")


async def test_the_recorded_date_of_birth_under_its_label_costs_the_fact_nothing(
    case: Case, env: dict[str, Any]
) -> None:
    lines = ["Date of birth", "14/03/1969", "01/06/2019 TSH 4"]
    got = await case.run(lines, "01/06/2019 TSH 4", None, None, born=BORN, **env)
    assert got == (dt.date(2019, 6, 1), "printed")
