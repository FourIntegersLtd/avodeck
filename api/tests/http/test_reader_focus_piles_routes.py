"""Slice B, focused review (decision 0039, flag `focus_filter`): the piles and reading an entry.

- `GET /v1/cases/{id}/entries?pile=&cursor=&limit=`: `status` (`none`, `idle`, `scoring`, `failed`, `ready`), the
  focus version, a count for each pile, the confirmed terms (id and word, so the screen can name them) and the entries
  of the pile with the words that matched as term id, page number and (once the page is read) word ids. Never page
  text. When the scoring
  has not finished or failed it says so and lists no entries: the reader falls back to page order.
- `POST /v1/cases/{id}/entries/{entry_id}/read` `{dwell_seconds}`: records the entry's page as read through the
  page read log (`via = 'entry'`), so the blind-read gate (423 on facts) opens exactly as for "Mark as read". It needs
  the page's picture to have been sent to this person first (409 `not_seen`): nobody reads a page they never opened.
  Reading again, or at the same moment twice, adds nothing. A page lost to the parser has no picture to read: 409.
- Entries with no score for the current version (new, or split after the sorting) are in the visible group
  `unsorted`, never in no pile, and the status is then `partial`, not `ready`; entries of a quarantined page are not
  counted (the scoring leaves them out too).
- With the flag off every route is 404 and the reader is as it was. Anyone who cannot see the case gets 404;
  `page.read` is needed to read.
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI
from PIL import Image

from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from app.core.storage import CaseFileStorage
from app.features.pipeline.paths import page_image_path
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.facts_seed import insert_fact
from tests.support.files import build_app, local_storage
from tests.support.focus import add_focus_issue, add_focus_term, add_focus_version
from tests.support.page_versions import read_body, version_page
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

CRYPTO = CaseCrypto(LocalKeyProvider.generate())
BANDS = ("match", "possible", "always", "unreadable", "none")
GROUPS = (*BANDS, "unsorted")


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str], storage: CaseFileStorage) -> FastAPI:
    return build_app(api_db, auth_env, storage=storage, crypto=CRYPTO)


@pytest.fixture
async def aconn(admin_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


def _jpeg() -> bytes:
    """A real small picture (the thumbnail route decodes it)."""
    out = io.BytesIO()
    Image.new("RGB", (40, 60), "white").save(out, "JPEG")
    return out.getvalue()


@pytest.fixture
def serve(admin: psycopg.Connection, aconn: psycopg.AsyncConnection, storage: CaseFileStorage, client_for: Any) -> Any:
    """Send a person the page's picture through the real route (what opening the page does)."""

    async def _serve(w: dict[str, Any], person: uuid.UUID, n: int) -> None:
        page = w["pages"][n]
        path = page_image_path(w["case"], page)
        admin.execute("update app.pages set image_path = %s where id = %s", (path, page))
        version_page(admin, w["case"], page)
        await storage.put(path, await CRYPTO.encrypt(aconn, w["case"], _jpeg(), purpose=path))
        got = await (await client_for(person)).get(f"/v1/cases/{w['case']}/pages/{n}/image")
        assert got.status_code == 200

    return _serve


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
    admin.execute(  # the expert's own choice for the case: on (the flag alone no longer turns focused review on)
        "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, true, %s)"
        " on conflict (case_id) do update set enabled = excluded.enabled",
        (case, expert),
    )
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
    assert got["counts"] == {**dict.fromkeys(BANDS, 1), "unsorted": 0}
    assert got["terms"] == [{"id": str(world["term"]), "term": "anaemia"}]
    assert [e["band"] for e in got["entries"]] == list(BANDS)
    first = got["entries"][0]
    assert first["id"] == str(world["entries"][1]) and first["kind"] == "consultation"
    assert (first["first_page"], first["last_page"], first["read"]) == (1, 1, False)
    # which word matched is the expert's own; where it stands on the page waits for the read (rule 3, decision 0048)
    assert first["matched"] == [{"term_id": str(world["term"]), "page_no": 1, "word_ids": []}]
    assert got["next_cursor"] is None
    assert (await client.post(f"{base(world)}/pages/1/read", json=read_body(world["case"], 1, 9))).status_code == 200
    first = (await client.get(f"{base(world)}/entries")).json()["entries"][0]
    assert first["matched"] == [{"term_id": str(world["term"]), "page_no": 1, "word_ids": ["w1", "w2"]}]


async def test_one_pile_at_a_time_and_a_page_of_entries(client_for: Any, world: dict[str, Any]) -> None:
    client = await client_for(world["expert"])
    none = (await client.get(f"{base(world)}/entries", params={"pile": "none"})).json()
    assert [e["id"] for e in none["entries"]] == [str(world["entries"][5])]
    assert none["counts"] == {
        **dict.fromkeys(BANDS, 1),
        "unsorted": 0,
    }  # counts are for the whole bundle, not the pile shown
    paged = (await client.get(f"{base(world)}/entries", params={"limit": 2})).json()
    assert len(paged["entries"]) == 2 and paged["next_cursor"] == 2
    rest = (await client.get(f"{base(world)}/entries", params={"limit": 2, "cursor": 2})).json()
    assert [e["band"] for e in rest["entries"]] == ["always", "unreadable"]
    assert (await client.get(f"{base(world)}/entries", params={"pile": "nonsense"})).status_code == 422


async def test_the_response_carries_no_page_text_only_ids_and_numbers(client_for: Any, world: dict[str, Any]) -> None:
    client = await client_for(world["expert"])
    assert (await client.post(f"{base(world)}/pages/1/read", json=read_body(world["case"], 1, 9))).status_code == 200
    got = (await client.get(f"{base(world)}/entries")).json()
    assert set(got) == {"status", "focus_version", "counts", "terms", "entries", "next_cursor"}
    assert all(set(t) == {"id", "term"} for t in got["terms"])  # the expert's own words, never the page's
    assert {t["term"] for t in got["terms"]} == {"anaemia"}
    for entry in got["entries"]:
        assert set(entry) == {
            *("id", "kind", "event_date", "date_basis", "band", "first_page", "last_page", "read", "matched"),
            *("core", "core_reason", "routes", "locked", "raises"),
        }
        for m in entry["matched"]:
            assert set(m) == {"term_id", "page_no", "word_ids"}
            assert uuid.UUID(m["term_id"]) and isinstance(m["page_no"], int)
            assert all(re.fullmatch(r"w\d+", word_id) for word_id in m["word_ids"])  # ids, not words
    assert any(m["word_ids"] for e in got["entries"] for m in e["matched"])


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


async def test_reading_an_entry_logs_its_page_as_an_entry_read_and_opens_the_blind_read_gate(
    client_for: Any, admin: psycopg.Connection, serve: Any, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    assert (await client.get(f"{base(world)}/pages/1/facts")).status_code == 423
    await serve(world, world["expert"], 1)
    entry = world["entries"][1]
    done = await client.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 40})
    assert done.status_code == 200
    assert done.json() == {"entry_id": str(entry), "pages_read": [1], "read": True}
    assert (await client.get(f"{base(world)}/pages/1/facts")).status_code == 200
    rows = admin.execute(
        "select person_id, dwell_seconds, via, counts_for_citing from app.page_reads where page_id = %s",
        (world["pages"][1],),
    ).fetchall()
    assert rows == [(world["expert"], 40, "entry", True)]
    listed = (await client.get(f"{base(world)}/entries", params={"pile": "match"})).json()
    assert listed["entries"][0]["read"] is True
    again = await client.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 10})
    assert again.status_code == 200 and again.json()["pages_read"] == []
    count = admin.execute("select count(*) from app.page_reads where page_id = %s", (world["pages"][1],)).fetchone()
    assert count == (1,)


async def test_an_entry_cannot_be_read_before_its_page_picture_was_sent_to_that_person(
    client_for: Any, admin: psycopg.Connection, serve: Any, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    entry = world["entries"][1]
    refused = await client.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 40})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "not_seen"
    assert admin.execute("select count(*) from app.page_reads where case_id = %s", (world["case"],)).fetchone() == (0,)
    assert (await client.get(f"{base(world)}/pages/1/facts")).status_code == 423
    # somebody else's sight of the page does not count
    await serve(world, world["assistant"], 1)
    refused = await client.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 40})
    assert refused.status_code == 409
    # nor does a thumbnail of it
    small = await client.get(f"{base(world)}/pages/1/image", params={"size": "small"})
    assert small.status_code == 200
    assert (await client.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 40})).status_code == 409
    await serve(world, world["expert"], 1)
    assert (await client.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 40})).status_code == 200


async def test_reading_an_entry_at_the_same_moment_twice_logs_one_read(
    client_for: Any, admin: psycopg.Connection, serve: Any, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    await serve(world, world["expert"], 1)
    entry = world["entries"][1]
    first, second = await asyncio.gather(
        client.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 5}),
        client.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 6}),
    )
    assert (first.status_code, second.status_code) == (200, 200)
    count = admin.execute("select count(*) from app.page_reads where page_id = %s", (world["pages"][1],)).fetchone()
    assert count == (1,)


async def test_an_entry_read_adds_no_second_row_to_a_page_already_marked_read(
    client_for: Any, admin: psycopg.Connection, serve: Any, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    assert (await client.post(f"{base(world)}/pages/1/read", json=read_body(world["case"], 1, 9))).status_code == 200
    await serve(world, world["expert"], 1)
    got = await client.post(f"{base(world)}/entries/{world['entries'][1]}/read", json={"dwell_seconds": 5})
    assert got.status_code == 200 and got.json()["pages_read"] == []
    rows = admin.execute("select via from app.page_reads where page_id = %s", (world["pages"][1],)).fetchall()
    assert rows == [("page",)]


async def test_an_entry_read_after_a_read_that_named_no_picture_names_the_one_sent(
    client_for: Any, admin: psycopg.Connection, serve: Any, world: dict[str, Any]
) -> None:
    """A read from before 0250 names no picture and satisfies nothing (ninth review 4.1), so reading the page again from
    its group must be recorded with the picture. Until that picture is sent the old read stands and nothing is added."""
    client, page = await client_for(world["expert"]), world["pages"][1]
    version = version_page(admin, world["case"], page)
    admin.execute("update app.page_source_versions set legacy = true where id = %s", (version,))
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds) values (%s, %s, %s, 5)",
        (world["case"], page, world["expert"]),
    )
    url = f"{base(world)}/entries/{world['entries'][1]}/read"
    got = await client.post(url, json={"dwell_seconds": 5})
    assert got.status_code == 200 and got.json()["read"] is True and got.json()["pages_read"] == []

    await serve(world, world["expert"], 1)
    for added in ([1], []):  # once only
        got = await client.post(url, json={"dwell_seconds": 5})
        assert got.status_code == 200 and got.json()["pages_read"] == added
    rows = admin.execute(
        "select via, source_version_id from app.page_reads where page_id = %s order by seq", (page,)
    ).fetchall()
    assert rows == [("page", None), ("entry", version)]


async def test_facts_stay_locked_on_pages_of_entries_not_read(
    client_for: Any, serve: Any, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    await serve(world, world["expert"], 1)
    await client.post(f"{base(world)}/entries/{world['entries'][1]}/read", json={"dwell_seconds": 5})
    assert (await client.get(f"{base(world)}/pages/2/facts")).status_code == 423


async def test_an_assistants_read_is_logged_but_does_not_count_for_citing(
    client_for: Any, admin: psycopg.Connection, serve: Any, world: dict[str, Any]
) -> None:
    client = await client_for(world["assistant"])
    await serve(world, world["assistant"], 1)
    assert (
        await client.post(f"{base(world)}/entries/{world['entries'][1]}/read", json={"dwell_seconds": 5})
    ).status_code == 200
    rows = admin.execute(
        "select person_id, counts_for_citing, via from app.page_reads where page_id = %s", (world["pages"][1],)
    ).fetchall()
    assert rows == [(world["assistant"], False, "entry")]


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
    admin.execute(  # focused review is on for this case too (its own choice), it just has no confirmed version
        "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, true, %s)"
        " on conflict (case_id) do update set enabled = excluded.enabled",
        (other, world["expert"]),
    )
    got = (await (await client_for(world["expert"])).get(f"/v1/cases/{other}/entries")).json()
    assert got["status"] == "none" and got["entries"] == [] and got["focus_version"] is None
    assert got["counts"] == dict.fromkeys(GROUPS, 0)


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


def _scored(
    admin: psycopg.Connection, seed: Seed, w: dict[str, Any], n: int, band: str | None, score: float = 1.0
) -> uuid.UUID:
    """One more page with one entry; scored into `band` (no score row at all when `band` is None)."""
    page = seed.page(w["case"], seed.document(w["case"]), n)
    entry = add_entry(admin, w["case"], page, 1)
    if band is not None:
        admin.execute(
            "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
            " values (%s, %s, %s, %s, %s, '[]')",
            (entry, w["case"], w["version"], band, score),
        )
    w["pages"][n], w["entries"][n] = page, entry
    return entry


async def test_a_pile_lists_the_highest_score_first_and_ties_in_page_order(
    client_for: Any, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    rows = (
        (8, "match", 5.0),
        (7, "match", 5.0),
        (6, "match", 2.0),
        (10, "none", 0.9),
        (9, "none", 0.5),
        (11, "none", 0.9),
    )
    e = {n: _scored(admin, seed, world, n, band, score) for n, band, score in rows}
    client = await client_for(world["expert"])
    match = (await client.get(f"{base(world)}/entries", params={"pile": "match"})).json()
    # pages 7 and 8 tie at 5.0 (page order), then 6 at 2.0, then the original page 1 at 1.0
    assert [x["id"] for x in match["entries"]] == [str(e[7]), str(e[8]), str(e[6]), str(world["entries"][1])]
    none = (await client.get(f"{base(world)}/entries", params={"pile": "none"})).json()
    assert [x["id"] for x in none["entries"]] == [str(world["entries"][5]), str(e[10]), str(e[11]), str(e[9])]
    assert match["counts"]["match"] == 4 and match["counts"]["none"] == 4
    paged = (await client.get(f"{base(world)}/entries", params={"pile": "match", "limit": 3, "cursor": 1})).json()
    assert [x["id"] for x in paged["entries"]] == [str(e[8]), str(e[6]), str(world["entries"][1])]
    assert paged["next_cursor"] is None


async def test_entries_with_no_score_are_in_a_visible_group_and_the_status_is_not_ready(
    client_for: Any, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    fresh = _scored(admin, seed, world, 6, None)  # an entry made after the sorting (a split)
    lost = _scored(admin, seed, world, 7, None)
    admin.execute("update app.pages set quarantined = true where id = %s", (world["pages"][7],))  # left out on purpose
    client = await client_for(world["expert"])
    got = (await client.get(f"{base(world)}/entries")).json()
    assert got["status"] == "partial"
    assert got["counts"] == {**dict.fromkeys(BANDS, 1), "unsorted": 1}
    assert str(lost) not in {e["id"] for e in got["entries"]}
    waiting = (await client.get(f"{base(world)}/entries", params={"pile": "unsorted"})).json()
    assert [(e["id"], e["band"], e["matched"]) for e in waiting["entries"]] == [(str(fresh), "unsorted", [])]
    # every entry that is read is in exactly one group
    seen: list[str] = []
    for pile in GROUPS:
        listed = (await client.get(f"{base(world)}/entries", params={"pile": pile})).json()
        seen += [e["id"] for e in listed["entries"]]
    assert sorted(seen) == sorted(str(x) for n, x in world["entries"].items() if n != 7)


async def test_with_every_entry_scored_the_status_is_ready_and_nothing_is_unsorted(
    client_for: Any, world: dict[str, Any]
) -> None:
    got = (await (await client_for(world["expert"])).get(f"{base(world)}/entries", params={"pile": "unsorted"})).json()
    assert got["status"] == "ready" and got["entries"] == [] and got["counts"]["unsorted"] == 0


async def test_a_quarantined_page_is_in_no_pile_and_its_entry_cannot_be_read(
    client_for: Any, admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    held = _scored(admin, seed, world, 6, "none")
    admin.execute("update app.pages set quarantined = true where id = %s", (world["pages"][6],))
    client = await client_for(world["expert"])
    got = (await client.get(f"{base(world)}/entries")).json()
    assert got["counts"]["none"] == 1 and got["status"] == "ready"
    listed = (await client.get(f"{base(world)}/entries", params={"pile": "none"})).json()
    assert str(held) not in {e["id"] for e in listed["entries"]}
    refused = await client.post(f"{base(world)}/entries/{held}/read", json={"dwell_seconds": 30})
    assert refused.status_code == 404
    assert admin.execute("select count(*) from app.page_reads where page_id = %s", (world["pages"][6],)).fetchone() == (
        0,
    )


def _served_rows(admin: psycopg.Connection, page: uuid.UUID) -> Any:
    return admin.execute("select count(*) from app.page_pictures_served where page_id = %s", (page,)).fetchone()


async def test_a_picture_that_could_not_be_fetched_writes_no_served_row(
    client_for: Any, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, world: dict[str, Any]
) -> None:
    await CRYPTO.encrypt(aconn, world["case"], b"x", purpose="key")  # the case has its key; the picture is missing
    page = world["pages"][1]
    admin.execute(
        "update app.pages set image_path = %s where id = %s", (page_image_path(world["case"], page), page)
    )  # nothing stored there
    got = await (await client_for(world["expert"])).get(f"{base(world)}/pages/1/image")
    assert got.status_code == 404
    assert _served_rows(admin, page) == (0,)


async def test_with_the_flag_off_an_opened_page_is_still_recorded(
    client_for: Any, admin: psycopg.Connection, serve: Any, world: dict[str, Any]
) -> None:
    """BLOCKS-005: focused review may be switched on later, and the report then says which pages were opened."""
    admin.execute(
        "update app.feature_flags set enabled = false where key = 'focus_filter' and scope_id = %s", (world["expert"],)
    )
    await serve(world, world["expert"], 1)  # asserts the picture came back
    await serve(world, world["expert"], 1)  # opened again: still the one row
    assert _served_rows(admin, world["pages"][1]) == (1,)
    await serve(world, world["assistant"], 2)  # another person's opening is their own
    assert admin.execute(
        "select page_id, person_id from app.page_pictures_served where page_id = any(%s) order by first_served_at",
        ([world["pages"][1], world["pages"][2]],),
    ).fetchall() == [(world["pages"][1], world["expert"]), (world["pages"][2], world["assistant"])]


async def test_with_the_flag_off_the_small_picture_is_not_an_opening(
    client_for: Any, admin: psycopg.Connection, serve: Any, world: dict[str, Any]
) -> None:
    admin.execute("update app.feature_flags set enabled = false where key = 'focus_filter'")
    await serve(world, world["assistant"], 1)  # the picture is stored; the expert has not opened it
    small = await (await client_for(world["expert"])).get(f"{base(world)}/pages/1/image", params={"size": "small"})
    assert small.status_code == 200
    assert admin.execute(
        "select person_id from app.page_pictures_served where page_id = %s", (world["pages"][1],)
    ).fetchall() == [(world["assistant"],)]


async def test_a_failed_served_row_sends_no_picture(
    client_for: Any, admin: psycopg.Connection, serve: Any, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """No receipt, no picture (ninth review 3.1). Until 0250 a note that failed still sent the picture."""
    await serve(world, world["assistant"], 1)  # the picture is there and can be sent: asserts a 200

    async def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr("app.features.reader.repo.record_served", broken)
    got = await (await client_for(world["expert"])).get(f"{base(world)}/pages/1/image")
    assert got.status_code == 503 and got.json()["error"]["code"] == "unavailable"
    assert _served_rows(admin, world["pages"][1]) == (1,)  # the assistant's only


def _choose(admin: psycopg.Connection, w: dict[str, Any], enabled: bool | None) -> None:
    """The case's own choice: on, off, or none made (the row removed)."""
    admin.execute("delete from app.focus_case_choices where case_id = %s", (w["case"],))
    if enabled is not None:
        admin.execute(
            "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, %s, %s)",
            (w["case"], enabled, w["expert"]),
        )


async def test_with_the_flag_on_but_the_case_choice_off_the_routes_are_not_there(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    _choose(admin, world, False)
    client = await client_for(world["expert"])
    assert (await client.get(f"{base(world)}/entries")).status_code == 404
    entry = world["entries"][1]
    assert (await client.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 5})).status_code == 404
    assert (await client.get(f"{base(world)}/focus/spot-check")).status_code == 404


async def test_the_account_default_moves_no_case_already_made(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    for case_choice, default, status in ((True, False, 200), (False, True, 404)):
        _choose(admin, world, case_choice)
        admin.execute("update app.people set focus_review_default = %s where id = %s", (default, world["expert"]))
        assert (await client.get(f"{base(world)}/entries")).status_code == status


@pytest.mark.parametrize("chosen", [False, None], ids=["off", "no_choice"])
async def test_with_the_case_choice_off_an_opened_page_is_still_recorded(
    client_for: Any, admin: psycopg.Connection, serve: Any, world: dict[str, Any], chosen: bool | None
) -> None:
    _choose(admin, world, chosen)
    await serve(world, world["expert"], 1)  # asserts the picture came back
    assert _served_rows(admin, world["pages"][1]) == (1,)
    # switched on afterwards, the page counts as seen: an entry on it can be marked as read
    _choose(admin, world, True)
    read = await (await client_for(world["expert"])).post(
        f"{base(world)}/entries/{world['entries'][1]}/read", json={"dwell_seconds": 5}
    )
    assert read.status_code == 200, read.text


async def test_with_the_flag_off_and_the_case_choice_on_it_stays_off(
    client_for: Any, admin: psycopg.Connection, serve: Any, world: dict[str, Any]
) -> None:
    admin.execute("update app.feature_flags set enabled = false where key = 'focus_filter'")
    client = await client_for(world["expert"])
    assert (await client.get(f"{base(world)}/entries")).status_code == 404
    await serve(world, world["expert"], 1)
    assert _served_rows(admin, world["pages"][1]) == (1,)  # the opening is recorded all the same


async def test_switching_the_case_off_deletes_nothing_and_reads_already_recorded_stay(
    client_for: Any, admin: psycopg.Connection, serve: Any, world: dict[str, Any]
) -> None:
    client = await client_for(world["expert"])
    await serve(world, world["expert"], 1)
    entry = world["entries"][1]
    assert (await client.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 40})).status_code == 200
    counts = "select (select count(*) from app.entry_focus_scores where case_id = %(c)s), (select count(*) from app.focus_versions where case_id = %(c)s), (select count(*) from app.page_reads where case_id = %(c)s)"  # noqa: E501
    before = admin.execute(counts, {"c": world["case"]}).fetchone()
    _choose(admin, world, False)
    assert (await client.get(f"{base(world)}/entries")).status_code == 404
    assert admin.execute(counts, {"c": world["case"]}).fetchone() == before
    assert (await client.get(f"{base(world)}/pages/1/facts")).status_code == 200  # the read still stands
    _choose(admin, world, True)  # and switching on again picks up the same version
    assert (await client.get(f"{base(world)}/entries")).json()["focus_version"] == 1


@pytest.mark.parametrize("org_role", ["owner", "admin"])
@pytest.mark.parametrize("chosen", [True, False])
async def test_a_team_member_the_matrix_refuses_gets_403_whatever_the_focus_choice_is(
    client_for: Any, admin: psycopg.Connection, seed: Seed, world: dict[str, Any], org_role: str, chosen: bool
) -> None:
    """The access check answers before the focus gate: a refused person is told 403 (never 404), and never learns
    whether focused review is on for the case. An outsider is still 404."""
    org = admin.execute("select organisation_id from app.cases where id = %s", (world["case"],)).fetchone()[0]  # type: ignore[index]
    member = seed.person()
    seed.membership(org, member, org_role)
    _choose(admin, world, chosen)
    client = await client_for(member)
    entry, other = world["entries"][1], world["entries"][2]
    calls = [
        client.get(f"{base(world)}/entries"),
        client.post(f"{base(world)}/entries/{entry}/read", json={"dwell_seconds": 5}),
        client.get(f"{base(world)}/focus/spot-check"),
        client.post(f"{base(world)}/focus/spot-check"),
        client.post(f"{base(world)}/focus/spot-check/add-word", json={"term": "x"}),
        client.put(f"{base(world)}/focus/spot-check/answers/{other}", json={"answer": "relevant"}),
    ]
    assert [(await c).status_code for c in calls] == [403] * 6
    stranger = await client_for(world["stranger"])
    assert (await stranger.get(f"{base(world)}/entries")).status_code == 404


async def test_an_entry_whose_date_needs_checking_says_so(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    admin.execute("update app.record_entries set date_basis = 'please_check' where id = %s", (world["entries"][1],))
    client = await client_for(world["expert"])
    got = (await client.get(f"{base(world)}/entries")).json()["entries"]
    assert [e["date_basis"] for e in got] == ["please_check", *[None] * (len(got) - 1)]


async def test_an_entry_stops_saying_to_check_its_date_once_the_fact_is_checked(
    client_for: Any, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    entry, page = world["entries"][1], world["pages"][1]
    admin.execute(
        "update app.record_entries set event_date = '2020-05-06', date_basis = 'please_check' where id = %s", (entry,)
    )
    admin.execute(
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " values (%s, (select bundle_id from app.cases where id = %s), 1, 'w1', 'x', %s, 0.9, 'ocr')",
        (page, world["case"], [0, 0, 1, 0, 1, 1, 0, 1]),
    )
    fact = insert_fact(
        admin, world["case"], page, "zz", value="x", word_ids=["w1"], status="suggested",
        event_date=date(2020, 5, 6), date_basis="please_check",
    )  # fmt: skip
    client = await client_for(world["expert"])

    async def basis() -> Any:
        return (await client.get(f"{base(world)}/entries")).json()["entries"][0]["date_basis"]

    assert await basis() == "please_check"
    admin.execute("update app.facts set status = 'verified' where id = %s", (fact,))
    assert await basis() is None
