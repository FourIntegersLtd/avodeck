"""Screen 06b: when an issue found in the letter and an issue from a question are the same issue (decision 0039).

A candidate issue (from the letter pass, or from a question the expert confirms) is a duplicate only when its words,
squashed for spacing and case, equal an existing issue's, or every one of its letter words is already covered by ONE
existing issue (it adds nothing). One that reaches beyond an existing issue, or that only shares some words with it
or with two of them, is kept as its own suggested issue and the expert decides. An issue the expert removed
suppresses only a candidate with the same words or the same or a contained span. The rule is the same in both orders
(letter pass after a question, question after the letter pass). No wording is made up here (rules 1 and 2).
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.core.packs import load_library
from app.features.setup.focus import seed_issues_from_questions
from app.features.setup.jobs import _save_issues
from app.features.setup.letter import Found
from tests.support.db import scope_for
from tests.support.packs import FIXTURE, FIXTURE_ROOT, LAUNCH_ROOT

pytestmark = pytest.mark.anyio


class Case:
    def __init__(self, seed: Any, admin: psycopg.Connection, api_db: Any) -> None:
        self.admin, self.api_db = admin, api_db
        self.expert = seed.person()
        org = seed.org(kind="personal", members={self.expert: "owner"})
        admin.execute("update app.people set focus_review_default = true where id = %s", (self.expert,))
        self.case = seed.case(org, self.expert, status="active")
        seed.flag("focus_filter", "person", self.expert)
        self.pack = load_library(LAUNCH_ROOT, FIXTURE_ROOT).combine(*FIXTURE.codes)
        self.numbers = 0

    def issue(self, text: str, ids: list[str], status: str = "suggested") -> None:
        self.numbers += 1
        self.admin.execute(
            "insert into app.focus_issues (case_id, number, text_verbatim, source_word_ids, origin, status)"
            " values (%s, (select coalesce(max(number), 0) + 1 from app.focus_issues where case_id = %s), %s, %s,"
            " 'letter', 'suggested')",
            (self.case, self.case, text, ids),
        )
        if status != "suggested":
            self.admin.execute(
                "update app.focus_issues set status = %s where case_id = %s and text_verbatim = %s",
                (status, self.case, text),
            )

    def question(self, text: str, ids: list[str]) -> uuid.UUID:
        row = self.admin.execute(
            "insert into app.questions (case_id, number, text_verbatim, source_word_ids, source, kind)"
            " values (%s, (select coalesce(max(number), 0) + 1 from app.questions where case_id = %s), %s, %s,"
            " 'letter', 'k') returning id",
            (self.case, self.case, text, ids),
        ).fetchone()
        assert row is not None
        self.admin.execute("update app.questions set status = 'confirmed' where id = %s", (row[0],))
        return uuid.UUID(str(row[0]))

    async def seed(self) -> int:
        async with self.api_db.request(scope_for(self.expert)) as conn:
            return await seed_issues_from_questions(conn, self.case, self.pack)

    async def letter_pass(self, *found: tuple[str, list[str]]) -> None:
        async with self.api_db.request(scope_for(self.expert)) as conn:
            await _save_issues(conn, self.case, [Found(word_ids=i, text=t, start=n) for n, (t, i) in enumerate(found)])

    def issues(self) -> list[tuple[Any, ...]]:
        return self.admin.execute(
            "select text_verbatim, status, source_word_ids from app.focus_issues where case_id = %s order by number",
            (self.case,),
        ).fetchall()


@pytest.fixture
def case(seed: Any, admin: psycopg.Connection, api_db: Any) -> Case:
    return Case(seed, admin, api_db)


def words(*n: int) -> list[str]:
    return [f"w{i}" for i in n]


async def test_a_question_that_only_shares_some_words_with_an_issue_is_its_own_issue(case: Case) -> None:
    case.issue("Whether the review was arranged", words(3, 4, 5))
    case.question("Whether the review was arranged and the results acted on", words(1, 2, 3, 4))
    assert await case.seed() == 1
    assert [i[0] for i in case.issues()] == [
        "Whether the review was arranged",
        "Whether the review was arranged and the results acted on",
    ]
    assert case.issues()[1][1:] == ("suggested", words(1, 2, 3, 4))


async def test_a_letter_issue_that_only_shares_some_words_with_a_seeded_question_is_kept(case: Case) -> None:
    case.question("Whether the referral was made", words(1, 2, 3))
    assert await case.seed() == 1
    await case.letter_pass(("Whether the referral was made in time and the patient told", words(3, 4, 5, 6)))
    assert [i[2] for i in case.issues()] == [words(1, 2, 3), words(3, 4, 5, 6)]


async def test_a_long_issue_over_two_questions_is_kept_once_one_of_them_is_seeded(case: Case) -> None:
    case.question("Whether the first matter was raised", words(1, 2))
    case.question("Whether the second matter was raised", words(3, 4))
    assert await case.seed() == 2
    await case.letter_pass(("Whether both matters were raised", words(1, 2, 3, 4)))
    assert len(case.issues()) == 3 and case.issues()[2][2] == words(1, 2, 3, 4)


async def test_a_span_inside_one_existing_issue_adds_nothing_in_either_order(case: Case) -> None:
    case.issue("Whether the whole plan was recorded", words(1, 2, 3, 4, 5))
    await case.letter_pass(("the plan", words(2, 3)))
    case.question("recorded plan", words(3, 4))
    assert await case.seed() == 0
    assert len(case.issues()) == 1
    row = case.admin.execute(
        "select seeded_issue_id is not null from app.questions where case_id = %s", (case.case,)
    ).fetchone()
    assert row == (True,)  # tied to the issue that stands for it, so it is not looked at again

    other = case.question("Whether the plan was kept", words(10, 11, 12, 13))
    assert other and await case.seed() == 1
    await case.letter_pass(("the plan", words(11, 12)))  # inside the seeded question's span
    assert len(case.issues()) == 2


async def test_a_span_that_reaches_beyond_an_existing_issue_is_kept(case: Case) -> None:
    case.issue("Whether the results were seen", words(2, 3))
    await case.letter_pass(("Whether the results were seen and the patient called back", words(1, 2, 3, 4)))
    assert len(case.issues()) == 2


async def test_the_same_words_are_one_issue_whatever_the_spacing_and_case(case: Case) -> None:
    case.issue("Whether the results were seen", words(1, 2))
    await case.letter_pass(("  WHETHER the results   were seen", words(8, 9)))
    assert len(case.issues()) == 1


async def test_a_removed_issue_only_suppresses_the_same_words_or_a_span_inside_it(case: Case) -> None:
    case.issue("Whether the dose was checked", words(1, 2, 3), status="removed")
    await case.letter_pass(("Whether the dose was checked and recorded", words(3, 4)))  # only some words in common
    assert [i[1] for i in case.issues()] == ["removed", "suggested"]
    await case.letter_pass(("the dose", words(1, 2)))  # inside it
    await case.letter_pass(("whether the dose was checked", words(20, 21)))  # the same words
    assert len(case.issues()) == 2
    case.question("Whether the dose was checked and who by", words(3, 9, 10))
    assert await case.seed() == 1  # a question that reaches beyond a removed issue still gives its own
    assert len(case.issues()) == 3
