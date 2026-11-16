"""Slice B, focused review (decision 0039, flag `focus_filter`): the piles and reading an entry.

- `GET /v1/cases/{id}/entries?pile=&cursor=&limit=`: `status` (`none`, `idle`, `scoring`, `failed`, `ready`), the
  focus version, a count for each pile, the confirmed terms (id and word, so the screen can name them) and the entries
  of the pile with the words that matched as term id, page number and word ids. Never page text. When the scoring
  has not finished or failed it says so and lists no entries: the reader falls back to page order.
- `POST /v1/cases/{id}/entries/{entry_id}/read` `{dwell_seconds}`: records the entry's page as read through the
  page read log, so the blind-read gate (423 on facts) opens exactly as for "Mark as read". Reading again adds
  nothing. A page lost to the parser has no picture to read: 409.
- With the flag off every route is 404 and the reader is as it was. Anyone who cannot see the case gets 404;
  `page.read` is needed to read.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI

from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.files import build_app
from tests.support.focus import add_focus_issue, add_focus_term, add_focus_version
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

CRYPTO = CaseCrypto(LocalKeyProvider.generate())
BANDS = ("match", "possible", "always", "unreadable", "none")


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str]) -> FastAPI:
    return build_app(api_db, auth_env, crypto=CRYPTO)


@pytest.fixture
def world(admin: psycopg.Connection, seed: Seed) -> dict[str, Any]:
    expert, assistant, viewer, stranger = seed.person(), seed.person(), seed.person(), seed.person()
    case = seed.case(seed.org(kind="team", members={expert: "owner"}), expert, status="active")
    seed.case_member(case, assistant, "assistant", added_by=expert)
    seed.case_member(case, viewer, "viewer", added_by=expert)
    seed.case(seed.org(kind="personal", members={stranger: "owner"}), stranger, status="active")
    doc = seed.document(case)
    pages = {n: seed.page(case, doc, n) for n in (1, 2, 3, 4, 5)}
    issue = add_focus_issue(admin, case)
    term = add_focus_term(admin, case, issue, "anaemia")
    version = add_focus_version(
        admin,
        case,
        1,
        expert,
        {
            "issues": [{"id": str(issue), "number": 1, "text": "x"}],
            "terms": [{"id": str(term), "issue_id": str(issue), "term": "anaemia", "pack_topic_key": None}],
        },
    )
    kinds = {1: "consultation", 2: "letter", 3: "consultation", 4: "note", 5: "consultation"}
    entries = {n: add_entry(admin, case, pages[n], 1, kind=kinds[n]) for n in pages}
    for n, band in zip(pages, BANDS, strict=True):
        matched = (
            [{"term_id": str(term), "page_id": str(pages[n]), "word_ids": ["w1", "w2"]}] if band == "match" else []
        )
        admin.execute(
            "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
            " values (%s, %s, %s, %s, 1, %s)",
            (entries[n], case, version, band, json.dumps(matched)),
        )
    for person in (expert, assistant, viewer, stranger):
        seed.flag("focus_filter", "person", person)
    return {
        "case": case,
        "expert": expert,
        "assistant": assistant,
        "viewer": viewer,
        "stranger": stranger,
        "pages": pages,
        "entries": entries,
        "term": term,
        "version": version,
    }


def base(w: dict[str, Any]) -> str:
    return f"/v1/cases/{w['case']}"


async def test_the_piles_with_counts_terms_and_matched_word_ids(client_for: Any, world: dict[str, Any]) -> None:
    client = await client_for(world["expert"])
    got = (await client.get(f"{base(world)}/entries")).json()
    assert got["status"] == "ready" and got["focus_version"] == 1
    assert got["counts"] == dict.fromkeys(BANDS, 1)
    assert got["terms"] == [{"id": str(world["term"]), "term": "anaemia"}]
    assert [e["band"] for e in got["entries"]] == list(BANDS)
    first = got["entries"][0]
    assert first["id"] == str(world["entries"][1]) and first["kind"] == "consultation"
    assert (first["first_page"], first["last_page"], first["read"]) == (1, 1, False)
    assert first["matched"] == [{"term_id": str(world["term"]), "page_no": 1, "word_ids": ["w1", "w2"]}]
    assert got["next_cursor"] is None


async def test_one_pile_at_a_time_and_a_page_of_entries(client_for: Any, world: dict[str, Any]) -> None:
    client = await client_for(world["expert"])
    none = (await client.get(f"{base(world)}/entries", params={"pile": "none"})).json()
    assert [e["id"] for e in none["entries"]] == [str(world["entries"][5])]
    assert none["counts"] == dict.fromkeys(BANDS, 1)  # counts are for the whole bundle, not the pile shown
    paged = (await client.get(f"{base(world)}/entries", params={"limit": 2})).json()
    assert len(paged["entries"]) == 2 and paged["next_cursor"] == 2
    rest = (await client.get(f"{base(world)}/entries", params={"limit": 2, "cursor": 2})).json()
    assert [e["band"] for e in rest["entries"]] == ["always", "unreadable"]
    assert (await client.get(f"{base(world)}/entries", params={"pile": "nonsense"})).status_code == 422


async def test_the_response_carries_no_page_text_only_ids_and_numbers(client_for: Any, world: dict[str, Any]) -> None:
    client = await client_for(world["expert"])
    got = (await client.get(f"{base(world)}/entries")).json()
    assert set(got["entries"][0]) == {"id", "kind", "event_date", "band", "first_page", "last_page", "read", "matched"}


async def test_with_the_flag_off_the_routes_are_not_there(
    client_for: Any, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    admin.execute(
        "update app.feature_flags set enabled = false where key = 'focus_filter' and scope_id = %s", (world["expert"],)
    )
    client = await client_for(world["expert"])
    assert (await client.get(f"{base(world)}/entries")).status_code == 404
    entry = world["entries"][1]
    assert (await client.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 5})).status_code == 404


async def test_a_stranger_gets_404_and_a_viewer_may_look_but_not_read(client_for: Any, world: dict[str, Any]) -> None:
    stranger = await client_for(world["stranger"])
    assert (await stranger.get(f"{base(world)}/entries")).status_code == 404
    entry = world["entries"][1]
    assert (await stranger.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 5})).status_code == 404
    viewer = await client_for(world["viewer"])
    assert (await viewer.get(f"{base(world)}/entries")).status_code == 200
    assert (await viewer.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 5})).status_code == 403


async def test_reading_an_entry_logs_its_page_and_opens_the_blind_read_gate(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    assert (await client.get(f"{base(world)}/pages/1/facts")).status_code == 423
    entry = world["entries"][1]
    done = await client.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 40})
    assert done.status_code == 200
    assert done.json() == {"entry_id": str(entry), "pages_read": [1], "read": True}
    assert (await client.get(f"{base(world)}/pages/1/facts")).status_code == 200
    rows = admin.execute(
        "select person_id, dwell_seconds, via, counts_for_citing from app.page_reads where page_id = %s",
        (world["pages"][1],),
    ).fetchall()
    assert rows == [(world["expert"], 40, "page", True)]
    listed = (await client.get(f"{base(world)}/entries", params={"pile": "match"})).json()
    assert listed["entries"][0]["read"] is True
    again = await client.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 10})
    assert again.status_code == 200 and again.json()["pages_read"] == []
    count = admin.execute("select count(*) from app.page_reads where page_id = %s", (world["pages"][1],)).fetchone()
    assert count == (1,)


async def test_facts_stay_locked_on_pages_of_entries_not_read(client_for: Any, world: dict[str, Any]) -> None:
    client = await client_for(world["expert"])
    await client.post(f"{base(world)}/entries/{world['entries'][1]}/read", json={"dwell_seconds": 5})
    assert (await client.get(f"{base(world)}/pages/2/facts")).status_code == 423


async def test_an_assistants_read_is_logged_but_does_not_count_for_citing(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = await client_for(world["assistant"])
    assert (
        await client.post(f"{base(world)}/entries/{world['entries'][1]}/read", json={"dwell_seconds": 5})
    ).status_code == 200
    rows = admin.execute(
        "select person_id, counts_for_citing from app.page_reads where page_id = %s", (world["pages"][1],)
    ).fetchall()
    assert rows == [(world["assistant"], False)]


async def test_an_unknown_entry_and_another_cases_entry_are_404(
    client_for: Any, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    assert (
        await client.post(f"{base(world)}/entries/{uuid.uuid4()}/read", json={"dwell_seconds": 5})
    ).status_code == 404
    other_expert = seed.person()
    other = seed.case(seed.org(members={other_expert: "owner"}), other_expert, status="active")
    foreign = add_entry(admin, other, seed.page(other, seed.document(other), 1), 1)
    assert (await client.post(f"{base(world)}/entries/{foreign}/read", json={"dwell_seconds": 5})).status_code == 404


async def test_a_page_lost_to_the_parser_cannot_be_read_by_entry(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    admin.execute("update app.pages set unreadable = true, image_path = null where id = %s", (world["pages"][4],))
    client = await client_for(world["expert"])
    lost = await client.post(f"{base(world)}/entries/{world['entries'][4]}/read", json={"dwell_seconds": 5})
    assert lost.status_code == 409


async def test_a_case_with_no_confirmed_focus_says_so(
    client_for: Any, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    other = seed.case(seed.org(members={world["expert"]: "owner"}), world["expert"], status="active")
    got = (await (await client_for(world["expert"])).get(f"/v1/cases/{other}/entries")).json()
    assert got["status"] == "none" and got["entries"] == [] and got["focus_version"] is None
    assert got["counts"] == dict.fromkeys(BANDS, 0)


async def test_while_scoring_runs_or_after_it_failed_the_reader_falls_back_to_page_order(
    client_for: Any, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    admin.execute("delete from app.entry_focus_scores where case_id = %s", (world["case"],))
    job = seed.job(world["case"], kind="score_focus")
    client = await client_for(world["expert"])
    waiting = (await client.get(f"{base(world)}/entries")).json()
    assert waiting["status"] == "scoring" and waiting["entries"] == []
    admin.execute("update app.jobs set status = 'running' where id = %s", (job,))  # a job fails only after it ran
    admin.execute("update app.jobs set status = 'failed' where id = %s", (job,))
    failed = (await client.get(f"{base(world)}/entries")).json()
    assert failed["status"] == "failed" and failed["entries"] == [] and failed["focus_version"] == 1
    assert (await client.get(f"{base(world)}/pages")).status_code == 200  # page order is untouched
