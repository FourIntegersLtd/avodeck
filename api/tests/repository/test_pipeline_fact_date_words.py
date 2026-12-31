"""Migration 0165 (BLOCKS-004): a fact can keep the words that print its date; without them the list is empty, so an
API that does not know the column yet still stores facts."""

from __future__ import annotations

import psycopg

from tests.support.facts_seed import insert_fact
from tests.support.seed import Seed


def test_a_fact_keeps_the_words_that_print_its_date(admin: psycopg.Connection, seed: Seed) -> None:
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert)
    page_id = seed.page(case_id, seed.document(case_id), 1)
    fact_id = insert_fact(admin, case_id, page_id, "consultation", value="cough", word_ids=["w2"])

    def kept() -> object:
        row = admin.execute("select date_word_ids from app.facts where id = %s", (fact_id,)).fetchone()
        return row and row[0]

    assert kept() == []
    admin.execute("update app.facts set date_word_ids = '{w1}' where id = %s", (fact_id,))
    assert kept() == ["w1"]
