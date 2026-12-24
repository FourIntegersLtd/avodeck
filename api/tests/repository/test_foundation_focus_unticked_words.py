"""`unticked_for_you_count` (core/contracts/focus.py): how many words migration 0384 unticked for the expert that they
have not looked at since. One number for every screen.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest

from app.core.contracts import focus
from app.core.db import Database
from tests.support.db import scope_for
from tests.support.focus import add_focus_issue, add_focus_term, add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def counted(api_db: Database, person: uuid.UUID, case: uuid.UUID) -> int:
    async with api_db.request(scope_for(person)) as conn:
        await conn.execute("set transaction read only")
        return await focus.unticked_for_you_count(conn, case)


async def test_it_counts_the_words_unticked_for_the_expert_until_they_are_looked_at(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    expert, manager = seed.person(), seed.person()
    org = seed.org(members={expert: "expert", manager: "owner"})
    case, other = seed.case(org, expert), seed.case(org, expert)

    def word(in_case: uuid.UUID, issue: uuid.UUID, term: str, *, status: str, marked: bool) -> uuid.UUID:
        tid = add_focus_term(admin, in_case, issue, term, status=status)
        admin.execute("update app.focus_terms set unticked_for_you = %s where id = %s", (marked, tid))
        return tid

    kept = add_focus_issue(admin, case, number=1, status="confirmed")
    dropped = add_focus_issue(admin, case, number=2, status="removed")
    assert await counted(api_db, expert, case) == 0

    word(case, kept, "zz one", status="removed", marked=True)
    word(case, kept, "zz two", status="removed", marked=True)
    word(case, kept, "zz ticked again", status="accepted", marked=True)
    word(case, kept, "zz unticked by the expert", status="removed", marked=False)
    word(case, dropped, "zz on an issue taken out", status="removed", marked=True)
    word(other, add_focus_issue(admin, other, status="confirmed"), "zz elsewhere", status="removed", marked=True)

    assert await counted(api_db, expert, case) == 2
    assert await counted(api_db, seed.person(), case) == 0  # a stranger
    assert await counted(api_db, manager, case) == 0  # runs the team, may not see the records
    admin.execute("update app.focus_terms set unticked_for_you = false where case_id = %s", (case,))
    assert await counted(api_db, expert, case) == 0


async def test_a_word_on_an_issue_taken_out_still_counts_for_the_report_until_the_expert_confirms(
    api_db: Database, admin: psycopg.Connection, seed: Seed
) -> None:
    """The version in force still names the issue and its words until the next confirm."""
    expert, manager = seed.person(), seed.person()
    case = seed.case(seed.org(members={expert: "expert", manager: "owner"}), expert)
    first = add_focus_issue(admin, case, number=1, status="confirmed", origin="expert")
    second = add_focus_issue(admin, case, number=2, status="confirmed", origin="expert")
    words = [add_focus_term(admin, case, i, "zz word", status="removed") for i in (first, second)]
    again = add_focus_term(admin, case, second, "zz ticked again", status="accepted")
    snapshot: dict[str, object] = {
        "issues": [{"id": str(i), "number": n, "text": "An issue"} for n, i in enumerate((first, second), start=1)],
        "terms": [
            {"id": str(w), "issue_id": str(i), "term": "zz word"} for w, i in zip(words, (first, second), strict=True)
        ],
    }
    add_focus_version(admin, case, 1, expert, snapshot)
    admin.execute("update app.focus_terms set unticked_for_you = true where id = any(%s)", ([*words, again],))

    async def counts(person: uuid.UUID) -> tuple[int, int]:
        async with api_db.request(scope_for(person)) as conn:
            return (
                await focus.unticked_for_you_count(conn, case),
                await focus.unticked_for_you_count(conn, case, include_removed_issues=True),
            )

    assert await counts(expert) == (2, 2)
    admin.execute("update app.focus_issues set status = 'removed' where id = %s", (second,))  # and no confirm
    async with api_db.request(scope_for(expert)) as conn:
        assert [i.number for i in await focus.focus_issues(conn, case)] == [1, 2]
    assert await counts(expert) == (1, 2)
    assert await counts(manager) == (0, 0)
