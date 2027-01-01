"""Rule 3 through the routes (ninth review 7.4 (p)): the facts of a page answer 423 until its current picture is read,
and again after a new one, as does every route that checks a fact. Everything else that shows a suggestion, or the words
a search matched, follows the same rule, and the page itself says it is to be read again. Made-up ids."""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI

from app.core.crypto import CaseCrypto, LocalKeyProvider
from tests.fixtures.write.world import Reads, build
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.db import ClientFor
from tests.support.facts_seed import insert_fact
from tests.support.focus import add_focus_issue, add_focus_term, add_focus_version
from tests.support.packs import FIXTURE
from tests.support.review_rows import add_read, new_page_version, new_picture, new_words
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


async def test_facts_are_shut_until_the_current_picture_is_read(
    client_for: ClientFor, admin: psycopg.Connection, seed: Seed
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert)
    page = seed.page(case, seed.document(case), 1)
    client = await client_for(expert)
    url = f"/v1/cases/{case}/pages/1"

    async def status() -> int:
        return (await client.get(f"{url}/facts")).status_code

    async def read(version: uuid.UUID) -> Any:
        admin.execute(
            "insert into app.page_pictures_served (page_id, case_id, person_id, source_version_id)"
            " values (%s, %s, %s, %s) on conflict do nothing",
            (page, case, expert, version),
        )
        got = await client.post(f"{url}/read", json={"dwell_seconds": 5, "source_version_id": str(version)})
        assert got.status_code == 200, got.text
        return got.json()

    first = new_page_version(admin, case, page)
    assert await status() == 423
    await read(first)
    assert await status() == 200
    new_words(admin, case, page)
    assert await status() == 200, "new words on the same picture"
    second = new_page_version(admin, case, page)
    assert await status() == 423
    check = await client.post(f"{url}/facts/check", json={"facts": [{"id": str(uuid.uuid4()), "version": 1}]})
    assert check.status_code == 423, check.text
    await read(second)
    assert await status() == 200


async def test_the_page_says_it_is_to_be_read_again_when_its_picture_is_new(
    client_for: ClientFor, admin: psycopg.Connection, seed: Seed
) -> None:
    """Else the reader shows a page as read, with its suggestions shut and no button to open them."""
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert)
    page = seed.page(case, seed.document(case), 1)
    client = await client_for(expert)

    async def read() -> bool:
        return bool((await client.get(f"/v1/cases/{case}/pages/1")).json()["read"])

    first = new_page_version(admin, case, page, legacy=True)
    assert await read() is False
    add_read(admin, case, page, expert, None)
    assert await read() is True, "a read from before versions stands while the picture is the same"
    add_read(admin, case, page, expert, first)
    second = new_picture(admin, case, page)  # its words are still to come
    assert await read() is False
    add_read(admin, case, page, expert, second)
    assert await read() is True
    new_words(admin, case, page)
    assert await read() is True


async def test_the_timeline_hides_the_suggestions_of_a_page_with_a_new_picture(
    client_for: ClientFor, admin: psycopg.Connection, seed: Seed
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert, status="active")
    page = seed.page(case, seed.document(case), 1)
    insert_fact(admin, case, page, "zz_kind", value="zz", event_date=date(2024, 5, 1), status="suggested")
    client = await client_for(expert)

    async def suggested() -> int:
        return int((await client.get(f"/v1/cases/{case}/timeline")).json()["counts"]["please_check"])

    add_read(admin, case, page, expert, new_page_version(admin, case, page))
    assert await suggested() == 1
    second = new_page_version(admin, case, page)
    assert await suggested() == 0
    add_read(admin, case, page, expert, second)
    assert await suggested() == 1


async def test_a_pile_hides_the_words_it_matched_on_a_page_with_a_new_picture(
    client_for: ClientFor, admin: psycopg.Connection, seed: Seed
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert, status="active")
    page = seed.page(case, seed.document(case), 1)
    issue = add_focus_issue(admin, case)
    term = add_focus_term(admin, case, issue, "zz")
    version = add_focus_version(admin, case, 1, expert, {"issues": [], "terms": []})
    entry = add_entry(admin, case, page, 1, kind="note")
    matched = [{"term_id": str(term), "page_id": str(page), "word_ids": ["w1"]}]
    admin.execute(
        "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
        " values (%s, %s, %s, 'match', 1, %s)",
        (entry, case, version, json.dumps(matched)),
    )
    seed.flag("focus_filter", "person", expert)
    admin.execute(
        "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, true, %s)"
        " on conflict (case_id) do update set enabled = true",
        (case, expert),
    )
    client = await client_for(expert)

    async def shown() -> tuple[bool, list[str] | None]:
        """Whether it counts as read, and the words it matched: not even the key is sent while the page is shut."""
        entry = (await client.get(f"/v1/cases/{case}/entries")).json()["entries"][0]
        return entry["read"], entry["matched"][0]["word_ids"] if "matched" in entry else None

    assert await shown() == (False, None)
    add_read(admin, case, page, expert, new_page_version(admin, case, page))
    assert await shown() == (True, ["w1"])
    new_page_version(admin, case, page)
    assert await shown() == (False, None)


async def test_a_question_offers_no_suggestion_of_a_page_with_a_new_picture(
    client_for: ClientFor, admin: psycopg.Connection, seed: Seed, app: FastAPI
) -> None:
    app.state.crypto = CaseCrypto(LocalKeyProvider.generate())
    w = build(seed, admin, FIXTURE, Reads())
    for person in (w.expert, w.co_expert):
        seed.flag("verify_at_cite", "person", person)

    async def offered(person: uuid.UUID) -> list[str]:
        got = await (await client_for(person)).get(w.url(f"questions/{w.question}/workspace"))
        assert got.status_code == 200, got.text
        return [s["fact_id"] for s in got.json()["suggested"]]

    first = new_page_version(admin, w.case, w.read_page)
    add_read(admin, w.case, w.read_page, w.expert, first)
    add_read(admin, w.case, w.read_page, w.co_expert, first)
    assert await offered(w.expert) == await offered(w.co_expert) == [str(w.suggested)]
    second = new_page_version(admin, w.case, w.read_page)
    assert await offered(w.expert) == await offered(w.co_expert) == []
    add_read(admin, w.case, w.read_page, w.expert, second)
    assert await offered(w.expert) == [str(w.suggested)]
    assert await offered(w.co_expert) == [], "each person's own read"


@pytest.mark.parametrize("number", [2**31, 2**63])
async def test_a_page_number_past_any_page_is_shut_not_an_error(
    client_for: ClientFor, seed: Seed, number: int
) -> None:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert)
    got = await (await client_for(expert)).get(f"/v1/cases/{case}/pages/{number}/facts")
    assert got.status_code == 423, got.text
