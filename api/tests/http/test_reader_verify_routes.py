"""Slice B, screen S09: checking a suggestion (architecture 5, 09 Reader; state-machines facts; rule 2).

- `POST /v1/cases/{id}/facts/{fact_id}/verify` with If-Match `{action, new_value?, word_ids?, reason?}`:
  `correct` → verified, `not_right` → rejected (optional short reason), `edit` → edited when the new
  value is found in the cited words, or in newly chosen words on the same page; otherwise 422.
  Only the named expert checks (403 for anyone else on the case); 423 `blind_read` until the expert has
  read the page. Every check appends a `fact_verifications` row and the fact's version goes up.
  A change the fact's state does not allow is 409 (a checked fact may be changed: see
  `test_reader_edit_checked_routes.py`).
- `POST /v1/cases/{id}/facts/{fact_id}/flag-point` / `DELETE` the same: send a checked fact to Points
  against, or take it back. Unchecked facts cannot be sent (409). Slice E reads the flags through
  `app.core.contracts.fact_flags.flagged_fact_ids`.
- `POST /v1/cases/{id}/facts/{fact_id}/move` `{to_page_no, word_ids}`: move a fact to the clearer copy
  of its page, citing that page's words. Any other page is 409; the clearer copy must be read first.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from app.core.contracts.fact_flags import flagged_fact_ids
from app.core.contracts.facts import citable_facts
from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from app.core.http import etag
from app.features.pipeline.paths import word_purpose
from app.features.reader import timeline_date
from app.features.reader.log import ReaderPageReadLog
from tests.fixtures.stub_facts import load_stub_facts
from tests.support.contracts import add_question
from tests.support.db import scope_for
from tests.support.facts_seed import insert_fact
from tests.support.lock_waits import queued_behind_a_lock
from tests.support.packs import BOTH, LAUNCH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

CRYPTO = CaseCrypto(LocalKeyProvider.generate())


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str]) -> FastAPI:
    from tests.support.files import build_app

    return build_app(api_db, auth_env, crypto=CRYPTO)


@pytest.fixture
async def aconn(admin_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


@pytest.fixture
async def world(seed: Seed, aconn: psycopg.AsyncConnection, client_for: Any) -> dict[str, Any]:
    expert, assistant = seed.person(), seed.person()
    # The stub facts are the launch packs' kinds, so the case is under the launch packs.
    case = seed.case(
        seed.org(kind="personal", members={expert: "owner"}), expert, status="active", packs=LAUNCH.case_row()
    )
    seed.case_member(case, assistant, "assistant", added_by=expert)
    loaded = await load_stub_facts(aconn, case, pages=[118], crypto=CRYPTO)
    return {
        "case": case,
        "expert": expert,
        "assistant": assistant,
        "page_id": loaded[118].page_id,
        "client": await client_for(expert),
    }


def base(w: dict[str, Any]) -> str:
    return f"/v1/cases/{w['case']}"


async def read(client: httpx.AsyncClient, w: dict[str, Any], n: int = 118) -> None:
    assert (await client.post(f"{base(w)}/pages/{n}/read", json={"dwell_seconds": 20})).status_code == 200


async def facts(client: httpx.AsyncClient, w: dict[str, Any], n: int = 118) -> list[dict[str, Any]]:
    response = await client.get(f"{base(w)}/pages/{n}/facts")
    assert response.status_code == 200, response.text
    return response.json()["facts"]  # type: ignore[no-any-return]


async def act(
    client: httpx.AsyncClient, w: dict[str, Any], fact: dict[str, Any], what: str = "verify", **body: Any
) -> httpx.Response:
    return await client.post(
        f"{base(w)}/facts/{fact['id']}/{what}", json=body, headers={"if-match": etag(fact["version"])}
    )


def log(admin: psycopg.Connection, fact_id: str) -> list[tuple[Any, ...]]:
    return admin.execute(
        "select action, person_id, old_value, new_value, old_word_ids, new_word_ids, reason, old_page_id, new_page_id"
        " from app.fact_verifications where fact_id = %s order by seq",
        (fact_id,),
    ).fetchall()


async def test_a_suggestion_on_an_unread_page_cannot_be_checked(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    fact_id = admin.execute(
        "select id, version from app.facts where page_id = %s limit 1", (world["page_id"],)
    ).fetchone()
    assert fact_id is not None
    response = await act(world["client"], world, {"id": fact_id[0], "version": fact_id[1]}, action="correct")
    assert response.status_code == 423 and response.json()["error"]["code"] == "blind_read"
    assert log(admin, fact_id[0]) == []


async def test_correct_verifies_the_fact_and_logs_who_checked_it(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = world["client"]
    await read(client, world)
    fact = (await facts(client, world))[0]

    response = await act(client, world, fact, action="correct")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "verified" and body["version"] == fact["version"] + 1
    assert response.headers["etag"] == etag(body["version"])
    assert log(admin, fact["id"]) == [
        ("correct", world["expert"], fact["value"], fact["value"], fact["word_ids"], fact["word_ids"], None, None, None)
    ]


async def test_not_right_rejects_it_with_an_optional_reason_and_can_be_undone(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = world["client"]
    await read(client, world)
    fact = (await facts(client, world))[0]

    rejected = await act(client, world, fact, action="not_right", reason="wrong_page")
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
    shown = {f["id"]: f for f in await facts(client, world)}
    assert shown[fact["id"]]["status"] == "rejected", "a rejected suggestion stays on the page so it can be undone"
    again = await act(client, world, shown[fact["id"]], "undo")
    assert again.status_code == 200 and again.json()["status"] == "suggested", "never checked, so not checked now"
    assert [(r[0], r[6]) for r in log(admin, fact["id"])] == [("not_right", "wrong_page"), ("undo", None)]


async def test_an_edit_must_be_found_in_the_words_it_cites(admin: psycopg.Connection, world: dict[str, Any]) -> None:
    client = world["client"]
    await read(client, world)
    first, second = [f for f in await facts(client, world) if f["value"]][:2]
    assert first["value"].lower() != second["value"].lower()

    refused = await act(client, world, first, action="edit", new_value=second["value"])
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid"

    same_words = await act(client, world, first, action="edit", new_value=first["value"].upper())
    assert same_words.status_code == 200 and same_words.json()["status"] == "edited"
    assert same_words.json()["value"] == first["value"].upper()

    other_words = await act(client, world, second, action="edit", new_value=first["value"], word_ids=first["word_ids"])
    assert other_words.status_code == 200
    assert other_words.json()["word_ids"] == first["word_ids"]
    assert log(admin, second["id"])[0][:6] == (
        "edit",
        world["expert"],
        second["value"],
        first["value"],
        second["word_ids"],
        first["word_ids"],
    )


async def test_words_from_another_page_are_refused(seed: Seed, world: dict[str, Any]) -> None:
    client = world["client"]
    await read(client, world)
    fact = (await facts(client, world))[0]
    response = await act(client, world, fact, action="edit", new_value=fact["value"], word_ids=["no_such_word"])
    assert response.status_code == 422


async def test_a_change_the_state_does_not_allow_is_409(world: dict[str, Any]) -> None:
    client = world["client"]
    await read(client, world)
    fact = (await facts(client, world))[0]
    verified = (await act(client, world, fact, action="correct")).json()
    assert (await act(client, world, verified, action="correct")).status_code == 409


async def test_only_the_named_expert_checks_and_versions_must_match(client_for: Any, world: dict[str, Any]) -> None:
    assistant = await client_for(world["assistant"])
    await read(assistant, world)
    fact = (await facts(assistant, world))[0]
    assert (await act(assistant, world, fact, action="correct")).status_code == 403

    client = world["client"]
    await read(client, world)
    stale = await act(client, world, {**fact, "version": fact["version"] + 5}, action="correct")
    assert stale.status_code == 412
    bare = await client.post(f"{base(world)}/facts/{fact['id']}/verify", json={"action": "correct"})
    assert bare.status_code == 428


async def test_a_checked_fact_goes_to_points_against_and_back(
    api_db: Database, client_for: Any, world: dict[str, Any]
) -> None:
    client = world["client"]
    await read(client, world)
    fact = (await facts(client, world))[0]
    assert (await act(client, world, fact, "flag-point")).status_code == 409, "only checked facts are sent"

    verified = (await act(client, world, fact, action="correct")).json()
    for _ in range(2):
        sent = await act(client, world, verified, "flag-point")
        assert sent.status_code == 200 and sent.json()["flagged"] is True
    shown = {f["id"]: f for f in await facts(client, world)}
    assert shown[fact["id"]]["flagged"] is True
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await flagged_fact_ids(conn, world["case"], "points") == {uuid.UUID(fact["id"])}

    assistant = await client_for(world["assistant"])
    assert (await assistant.post(f"{base(world)}/facts/{fact['id']}/flag-point")).status_code == 403

    taken_back = await client.delete(f"{base(world)}/facts/{fact['id']}/flag-point")
    assert taken_back.status_code == 200 and taken_back.json()["flagged"] is False
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await flagged_fact_ids(conn, world["case"], "points") == set()


async def clearer_copy(
    seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, w: dict[str, Any], number: int
) -> uuid.UUID:
    """A clearer copy of page 118 with the same words, sealed for the new page."""
    doc = admin.execute("select document_id from app.pages where id = %s", (w["page_id"],)).fetchone()
    assert doc is not None
    new = seed.page(w["case"], doc[0], number)
    admin.execute("update app.pages set superseded_by_page_id = %s where id = %s", (new, w["page_id"]))
    for n, word_id, text, polygon, source in admin.execute(
        "select n, word_id, text, polygon, source from app.ocr_words where page_id = %s order by n", (w["page_id"],)
    ).fetchall():
        plain = await CRYPTO.decrypt(aconn, w["case"], bytes(text), purpose=word_purpose(w["page_id"], word_id))
        sealed = await CRYPTO.encrypt(aconn, w["case"], plain, purpose=word_purpose(new, word_id))
        admin.execute(
            "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
            " values (%s, (select bundle_id from app.cases where id = %s), %s, %s, %s, %s, 0.99, %s)",
            (new, w["case"], n, word_id, sealed, polygon, source),
        )
    return new


async def test_a_fact_moves_to_the_clearer_copy_and_nowhere_else(
    seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, world: dict[str, Any]
) -> None:
    client = world["client"]
    await read(client, world)
    fact = (await facts(client, world))[0]
    new = await clearer_copy(seed, admin, aconn, world, 901)
    seed.page(world["case"], seed.document(world["case"]), 902)

    unread = await act(client, world, fact, "move", to_page_no=901, word_ids=fact["word_ids"])
    assert unread.status_code == 423
    await read(client, world, 901)
    await read(client, world, 902)
    elsewhere = await act(client, world, fact, "move", to_page_no=902, word_ids=fact["word_ids"])
    assert elsewhere.status_code == 409

    moved = await act(client, world, fact, "move", to_page_no=901, word_ids=fact["word_ids"])
    assert moved.status_code == 200, moved.text
    assert moved.json()["version"] == fact["version"] + 1
    assert [f["id"] for f in await facts(client, world, 901)] == [fact["id"]]
    assert fact["id"] not in [f["id"] for f in await facts(client, world)]
    row = log(admin, fact["id"])[-1]
    assert (row[0], row[7], row[8]) == ("move", world["page_id"], new)


async def test_a_change_updates_the_details_and_box_and_logs_old_and_new(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    """Change a detail: `fields` and `event_date` change when sent, the box follows the chosen words,
    and the log keeps the real old and new details."""
    admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, width, height)"
        " values (%s, (select bundle_id from app.cases where id = %s), 1000, 1400)"
        " on conflict (page_id) do update set width = 1000, height = 1400",
        (world["page_id"], world["case"]),
    )
    client = world["client"]
    await read(client, world)
    first, second = [f for f in await facts(client, world) if f["value"]][:2]
    string_key = next(k for k, t in kind_fields(LAUNCH)[second["kind"]].items() if t == "string")
    new_fields = {string_key: first["value"]}

    response = await act(
        client,
        world,
        second,
        action="edit",
        new_value=first["value"],
        word_ids=first["word_ids"],
        fields=new_fields,
        event_date="2019-03-04",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["fields"] == new_fields and body["event_date"] == "2019-03-04"
    assert body["bbox"] is not None and body["bbox"] != second["bbox"]
    for side in ("x0", "y0", "x1", "y1"):
        assert abs(body["bbox"][side] - first["bbox"][side]) < 0.01, side
    row = admin.execute(
        "select old_fields, new_fields, old_value, new_value from app.fact_verifications where fact_id = %s",
        (second["id"],),
    ).fetchone()
    assert row == (second["fields"], new_fields, second["value"], first["value"])


async def test_a_change_without_details_keeps_them(admin: psycopg.Connection, world: dict[str, Any]) -> None:
    client = world["client"]
    await read(client, world)
    fact = next(f for f in await facts(client, world) if f["value"])
    body = (await act(client, world, fact, action="edit", new_value=fact["value"].upper())).json()
    assert (body["fields"], body["event_date"]) == (fact["fields"], fact["event_date"])


def recheck(admin: psycopg.Connection, w: dict[str, Any], fact_id: str) -> None:
    admin.execute(
        "insert into app.fact_flags (case_id, fact_id, flagged_for, person_id) values (%s, %s, 'recheck', null)",
        (w["case"], fact_id),
    )


async def test_a_please_check_flag_is_not_points_against_and_goes_when_checked_again(
    admin: psycopg.Connection, api_db: Database, world: dict[str, Any]
) -> None:
    client = world["client"]
    await read(client, world)
    fact = (await facts(client, world))[0]
    verified = (await act(client, world, fact, action="correct")).json()
    recheck(admin, world, fact["id"])

    shown = {f["id"]: f for f in await facts(client, world)}[fact["id"]]
    assert (shown["flagged"], shown["needs_recheck"]) == (False, True), "a recheck is not in Points against"
    assert (await client.delete(f"{base(world)}/facts/{fact['id']}/flag-point")).status_code == 200
    assert {f["id"]: f for f in await facts(client, world)}[fact["id"]]["needs_recheck"] is True

    sent = (await act(client, world, shown, "flag-point")).json()
    assert sent["flagged"] is True
    shown = {f["id"]: f for f in await facts(client, world)}[fact["id"]]
    assert (shown["flagged"], shown["needs_recheck"]) == (True, True)

    again = await act(client, world, shown, action="correct")
    assert again.status_code == 200, again.text
    assert again.json()["status"] == verified["status"]
    assert (again.json()["flagged"], again.json()["needs_recheck"]) == (True, False)
    async with api_db.request(scope_for(world["expert"])) as conn:
        assert await flagged_fact_ids(conn, world["case"], "recheck") == set()
        assert await flagged_fact_ids(conn, world["case"], "points") == {uuid.UUID(fact["id"])}
    assert [r[0] for r in log(admin, fact["id"])] == ["correct", "correct"]


async def test_a_checked_fact_with_no_please_check_flag_still_cannot_be_correct_again(world: dict[str, Any]) -> None:
    client = world["client"]
    await read(client, world)
    fact = (await facts(client, world))[0]
    verified = (await act(client, world, fact, action="correct")).json()
    assert (await act(client, world, verified, action="correct")).status_code == 409


async def test_rejecting_a_fact_flagged_please_check_takes_the_flag_off(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = world["client"]
    await read(client, world)
    fact = (await facts(client, world))[0]
    verified = (await act(client, world, fact, action="correct")).json()
    recheck(admin, world, fact["id"])
    rejected = await act(client, world, verified, action="not_right")
    assert rejected.status_code == 200 and rejected.json()["needs_recheck"] is False


async def test_a_please_check_fact_whose_words_are_gone_cannot_be_confirmed_as_it_was(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    """Rule 2: after a re-read the old word ids may point at nothing or at other text."""
    client = world["client"]
    await read(client, world)
    fact = next(f for f in await facts(client, world) if f["value"] and f["word_ids"])
    verified = (await act(client, world, fact, action="correct")).json()
    recheck(admin, world, fact["id"])
    admin.execute(
        "delete from app.ocr_words where page_id = %s and word_id = any(%s)", (world["page_id"], fact["word_ids"])
    )
    again = await act(client, world, verified, action="correct")
    assert again.status_code == 422, again.text
    shown = {f["id"]: f for f in await facts(client, world)}[fact["id"]]
    assert shown["needs_recheck"] is True and shown["version"] == verified["version"]


async def test_a_please_check_fact_can_be_changed_to_cite_the_words_on_the_page_now(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = world["client"]
    await read(client, world)
    fact = next(f for f in await facts(client, world) if f["value"] and f["word_ids"])
    verified = (await act(client, world, fact, action="correct")).json()
    recheck(admin, world, fact["id"])
    changed = await act(
        client, world, verified, action="edit", new_value=fact["value"].upper(), word_ids=fact["word_ids"]
    )
    assert changed.status_code == 200, changed.text
    assert (changed.json()["status"], changed.json()["needs_recheck"]) == ("edited", False)


async def test_a_please_check_fact_cannot_be_changed_without_choosing_words(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = world["client"]
    await read(client, world)
    fact = next(f for f in await facts(client, world) if f["value"] and f["word_ids"])
    verified = (await act(client, world, fact, action="correct")).json()
    recheck(admin, world, fact["id"])
    assert (await act(client, world, verified, action="edit", new_value=fact["value"])).status_code == 422


# Changed details are checked against the case's pack -------------------------------------------------

GOOD = {"string": "Alpha", "integer": 3, "number": 2.5, "date": "2024-05-15", "boolean": True}
WRONG = {"string": 123, "integer": "many", "number": "lots", "date": "not a date", "boolean": "yes"}


def kind_fields(combo: Combo) -> dict[str, dict[str, str]]:
    """Each fact kind's fields, from the pack file as written (rule 11: never typed into the test)."""
    return {k["key"]: dict(k.get("fields") or {}) for k in combo.raw("specialty", "facts.yaml")["fact_kinds"]}


@pytest.fixture(params=BOTH, ids=lambda c: c.specialty)
async def pack_world(
    request: pytest.FixtureRequest,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    client_for: Any,
) -> dict[str, Any]:
    """A case under one pack set with a suggested fact of the pack's first kind that has fields."""
    combo: Combo = request.param
    expert = seed.person()
    case = seed.case(
        seed.org(kind="personal", members={expert: "owner"}), expert, status="active", packs=combo.case_row()
    )
    page = seed.page(case, seed.document(case), 7)
    sealed = await CRYPTO.encrypt(aconn, case, b"Alpha", purpose=word_purpose(page, "w1"))
    admin.execute(
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " values (%s, (select bundle_id from app.cases where id = %s), 1, 'w1', %s, '{10,10,60,10,60,30,10,30}', 0.99, "
        "'ocr')",
        (page, case, sealed),
    )
    kind, fields = next((k, f) for k, f in kind_fields(combo).items() if f)
    fact_id = insert_fact(admin, case, page, kind, value="Alpha", word_ids=["w1"], status="suggested")
    w = {"case": case, "client": await client_for(expert), "fact_id": fact_id, "fields": fields, "combo": combo}
    await read(w["client"], w, 7)
    return w


async def the_fact(w: dict[str, Any]) -> dict[str, Any]:
    return next(f for f in await facts(w["client"], w, 7) if f["id"] == str(w["fact_id"]))


async def test_a_change_naming_a_detail_the_pack_does_not_have_is_refused(pack_world: dict[str, Any]) -> None:
    fact = await the_fact(pack_world)
    response = await act(
        pack_world["client"], pack_world, fact, action="edit", new_value="Alpha", fields={"zz_not_a_field": "Alpha"}
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_fields"
    assert (await the_fact(pack_world))["version"] == fact["version"]


async def test_a_detail_of_the_wrong_type_is_refused(pack_world: dict[str, Any]) -> None:
    """Each field type the pack uses: a value of another type is 422 (a date must be a real date)."""
    fact = await the_fact(pack_world)
    for key, kind_type in pack_world["fields"].items():
        response = await act(
            pack_world["client"], pack_world, fact, action="edit", new_value="Alpha", fields={key: WRONG[kind_type]}
        )
        assert response.status_code == 422, (key, kind_type, response.text)
        assert response.json()["error"]["code"] == "invalid_fields"


async def test_details_of_the_right_names_and_types_are_kept(
    admin: psycopg.Connection, pack_world: dict[str, Any]
) -> None:
    sent = {key: GOOD[kind_type] for key, kind_type in pack_world["fields"].items()}
    fact = await the_fact(pack_world)
    response = await act(pack_world["client"], pack_world, fact, action="edit", new_value="Alpha", fields=sent)
    assert response.status_code == 200, response.text
    assert response.json()["fields"] == sent
    row = admin.execute("select fields from app.facts where id = %s", (pack_world["fact_id"],)).fetchone()
    assert row is not None and row[0] == sent


async def test_edit_can_change_fields_without_resending_the_headline(pack_world: dict[str, Any]) -> None:
    """One wrong detail line: fields alone may be sent; value and word_ids stay as they were."""
    fact = await the_fact(pack_world)
    key = next(iter(pack_world["fields"]))
    kind_type = pack_world["fields"][key]
    new_line = GOOD[kind_type] if GOOD[kind_type] != (fact.get("fields") or {}).get(key) else "Updated detail"
    sent = {**(fact.get("fields") or {}), key: new_line}
    response = await act(pack_world["client"], pack_world, fact, action="edit", fields=sent)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "edited"
    assert body["value"] == fact["value"]
    assert body["word_ids"] == fact["word_ids"]
    assert body["fields"][key] == new_line


async def test_a_wrong_date_or_yes_no_is_refused_under_the_launch_packs(
    seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, client_for: Any
) -> None:
    """The launch packs use `date` and `boolean` fields; both are checked."""
    kinds = kind_fields(LAUNCH)
    kind = next(k for k, f in kinds.items() if "date" in f.values() and "boolean" in f.values())
    date_key = next(k for k, t in kinds[kind].items() if t == "date")
    bool_key = next(k for k, t in kinds[kind].items() if t == "boolean")
    expert = seed.person()
    case = seed.case(
        seed.org(kind="personal", members={expert: "owner"}), expert, status="active", packs=LAUNCH.case_row()
    )
    page = seed.page(case, seed.document(case), 3)
    sealed = await CRYPTO.encrypt(aconn, case, b"Alpha", purpose=word_purpose(page, "w1"))
    admin.execute(
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " values (%s, (select bundle_id from app.cases where id = %s), 1, 'w1', %s, '{10,10,60,10,60,30,10,30}', 0.99, "
        "'ocr')",
        (page, case, sealed),
    )
    fact_id = insert_fact(admin, case, page, kind, value="Alpha", word_ids=["w1"], status="suggested")
    w = {"case": case, "client": await client_for(expert)}
    await read(w["client"], w, 3)
    fact = next(f for f in await facts(w["client"], w, 3) if f["id"] == str(fact_id))
    for bad in ({date_key: "15th of May"}, {date_key: "2024-02-30"}, {bool_key: "yes"}, {bool_key: 1}):
        response = await act(w["client"], w, fact, action="edit", new_value="Alpha", fields=bad)
        assert response.status_code == 422, (bad, response.text)
    good = await act(
        w["client"], w, fact, action="edit", new_value="Alpha", fields={date_key: "2024-05-15", bool_key: False}
    )
    assert good.status_code == 200, good.text


async def test_a_please_check_change_without_words_asks_for_words_by_code(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    """The screen shows its own words for `words_needed` (choose the words on the page)."""
    client = world["client"]
    await read(client, world)
    fact = next(f for f in await facts(client, world) if f["value"] and f["word_ids"])
    verified = (await act(client, world, fact, action="correct")).json()
    recheck(admin, world, fact["id"])
    response = await act(client, world, verified, action="edit", new_value=fact["value"])
    assert response.status_code == 422 and response.json()["error"]["code"] == "words_needed"


async def test_a_suggestion_names_the_other_records_of_the_same_day_on_its_page(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = world["client"]
    await read(client, world)
    listed = await facts(client, world)
    by_kind = {f["kind"]: f for f in listed if f["kind"] in ("prescription", "examination", "result")}
    related = by_kind["prescription"]["related"]
    assert {r["kind"] for r in related} == {"examination", "safety_netting"}
    assert all(r["event_date"] == "2024-05-15" and r["fact_id"] and r["status"] == "suggested" for r in related)
    assert by_kind["result"]["related"] == []  # same day, same kind: not another record
    exam = next(r for r in related if r["kind"] == "examination")
    assert exam["value"] == "64.2 kg"

    prescription = by_kind["prescription"]
    exam = next(f for f in listed if f["kind"] == "examination")
    assert (await act(client, world, exam, action="correct")).status_code == 200
    again = {f["kind"]: f for f in await facts(client, world)}
    assert next(r for r in again["prescription"]["related"] if r["kind"] == "examination")["status"] == "verified"
    assert prescription["id"] == again["prescription"]["id"]


async def test_the_facts_reply_counts_the_checked_ones_for_the_screen(world: dict[str, Any]) -> None:
    client = world["client"]
    await read(client, world)
    first = (await client.get(f"{base(world)}/pages/118/facts")).json()
    assert first["total"] == len(first["facts"]) > 1 and first["done"] == 0
    a, b = first["facts"][0], first["facts"][1]
    assert (await act(client, world, a, action="correct")).status_code == 200
    assert (await act(client, world, b, action="not_right")).status_code == 200  # marked not right counts as dealt with
    after = (await client.get(f"{base(world)}/pages/118/facts")).json()
    assert after["done"] == 2 and after["total"] == first["total"]


@pytest.mark.parametrize("reason", ["duplicate", "reread", "replaced", "split"])
async def test_a_suggestion_the_system_withdrew_is_not_on_the_page_at_all(
    admin: psycopg.Connection, world: dict[str, Any], reason: str
) -> None:
    """WRONG-013: it showed as "Not right" although nobody had said so. The expert's own Not right still shows."""
    client = world["client"]
    await read(client, world)
    url = f"{base(world)}/pages/118/facts"
    first = (await client.get(url)).json()
    withdrawn, refused = first["facts"][0], first["facts"][1]
    admin.execute(
        "update app.facts set status = 'rejected', withdrawn_reason = %s where id = %s", (reason, withdrawn["id"])
    )
    assert (await act(client, world, refused, action="not_right")).status_code == 200
    after = (await client.get(url)).json()
    shown = {f["id"]: f["status"] for f in after["facts"]}
    assert withdrawn["id"] not in shown and shown[refused["id"]] == "rejected"
    assert (after["done"], after["total"]) == (1, first["total"] - 1)
    assert withdrawn["id"] not in [h["id"] for h in after["highlights"]]
    assert withdrawn["id"] not in [r["fact_id"] for f in after["facts"] for r in f["related"]]


async def test_highlights_leave_out_facts_marked_not_right_and_stay_behind_the_blind_read(
    world: dict[str, Any],
) -> None:
    client = world["client"]
    assert (await client.get(f"{base(world)}/pages/118/facts")).status_code == 423
    await read(client, world)
    fact = (await facts(client, world))[0]
    before = (await client.get(f"{base(world)}/pages/118/facts")).json()
    assert fact["id"] in [h["id"] for h in before["highlights"]]
    shown = next(h for h in before["highlights"] if h["id"] == fact["id"])
    assert shown["word_ids"] == fact["word_ids"] and shown["bbox"] == fact["bbox"]
    assert (await act(client, world, fact, action="not_right")).status_code == 200
    after = (await client.get(f"{base(world)}/pages/118/facts")).json()
    assert fact["id"] not in [h["id"] for h in after["highlights"]]
    assert fact["id"] in [f["id"] for f in after["facts"]]


# Undoing a check (decision 0042): verified goes back to suggested while nothing written rests on it.


async def _checked(world: dict[str, Any], action: str = "correct", **body: Any) -> dict[str, Any]:
    client = world["client"]
    await read(client, world)
    fact = (await facts(client, world))[0]
    response = await act(client, world, fact, action=action, **body)
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


async def test_undo_takes_a_check_back_and_keeps_the_history(admin: psycopg.Connection, world: dict[str, Any]) -> None:
    client = world["client"]
    checked = await _checked(world)

    response = await act(client, world, checked, "undo")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "suggested" and body["version"] == checked["version"] + 1
    assert body["value"] == checked["value"] and body["word_ids"] == checked["word_ids"]
    assert body["verified_by"] is None and body["verified_at"] is None
    assert response.headers["etag"] == etag(body["version"])
    assert [r[0] for r in log(admin, checked["id"])] == ["correct", "undo"]
    again = next(f for f in await facts(client, world) if f["id"] == checked["id"])
    assert again["status"] == "suggested" and again["verified_by"] is None
    audited = admin.execute(
        "select count(*) from app.audit_log where case_id = %s and action = 'fact.check_undone' and target = %s",
        (world["case"], f"fact:{checked['id']}"),
    ).fetchone()
    assert audited == (1,)

    # It can be checked again.
    assert (await act(client, world, body, action="correct")).json()["status"] == "verified"


async def test_a_suggestion_and_an_edited_fact_have_nothing_to_undo(world: dict[str, Any]) -> None:
    client = world["client"]
    await read(client, world)
    fact = (await facts(client, world))[0]
    assert (await act(client, world, fact, "undo")).status_code == 409
    edited = (await act(client, world, fact, action="edit", new_value=fact["value"])).json()
    assert edited["status"] == "edited"
    assert (await act(client, world, edited, "undo")).status_code == 409


# Undoing "Not right" (BLOCKS-001): the fact goes back to what it was before, and is never checked by the undo.


async def _citable(api_db: Database, world: dict[str, Any]) -> dict[str, Any]:
    """What a report may cite, without what every change moves (version, time)."""
    async with api_db.request(scope_for(world["expert"])) as conn:
        found = await citable_facts(conn, world["case"], ReaderPageReadLog())
    return {str(f.id): f.model_dump(exclude={"version", "updated_at"}) for f in found}


@pytest.mark.parametrize("first", [None, "correct", "edit"])
async def test_undoing_not_right_gives_back_the_status_it_had(
    admin: psycopg.Connection, api_db: Database, world: dict[str, Any], first: str | None
) -> None:
    client = world["client"]
    await read(client, world)
    start = next(f for f in await facts(client, world) if f["value"])
    if first == "edit":
        start = (await act(client, world, start, action="edit", new_value=start["value"].upper())).json()
    elif first:
        start = (await act(client, world, start, action=first)).json()
    assert start["status"] == {None: "suggested", "correct": "verified", "edit": "edited"}[first]
    citable_before = await _citable(api_db, world)
    assert (start["id"] in citable_before) == (first is not None)

    now = start
    for _ in range(2):  # and again: each undo goes back one rejection, never to an older state
        now = (await act(client, world, now, action="not_right")).json()
        assert now["status"] == "rejected" and now["id"] not in await _citable(api_db, world)
        undone = await act(client, world, now, "undo")
        assert undone.status_code == 200, undone.text
        now = undone.json()
        assert undone.headers["etag"] == etag(now["version"])
        same = ("status", "value", "fields", "word_ids", "bbox", "event_date", "needs_recheck")
        assert {k: now[k] for k in same} == {k: start[k] for k in same}
        assert (now["verified_by"], now["verified_at"]) == (start["verified_by"], start["verified_at"])
        assert (
            next(f for f in await facts(client, world) if f["id"] == start["id"])["verified_at"]
            == (start["verified_at"])
        )
        assert await _citable(api_db, world) == citable_before, "a citation of it is right again, or it has none"

    assert [r[0] for r in log(admin, start["id"])][-4:] == ["not_right", "undo"] * 2
    audited = admin.execute(
        "select count(*) from app.audit_log where case_id = %s and action = 'fact.rejection_undone' and target = %s",
        (world["case"], f"fact:{start['id']}"),
    ).fetchone()
    assert audited == (2,)


async def test_a_check_taken_back_before_not_right_stays_taken_back(world: dict[str, Any]) -> None:
    client = world["client"]
    undone = (await act(client, world, await _checked(world), "undo")).json()
    rejected = (await act(client, world, undone, action="not_right")).json()
    assert (await act(client, world, rejected, "undo")).json()["status"] == "suggested"


async def test_correct_on_a_fact_marked_not_right_is_refused(admin: psycopg.Connection, world: dict[str, Any]) -> None:
    """A tab still open with the old screen sends this for its Undo button: it must not check the fact."""
    client = world["client"]
    rejected = await _checked(world, "not_right")
    assert rejected["can_undo_not_right"] is True
    refused = await act(client, world, rejected, action="correct")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "undo_first"
    assert next(f for f in await facts(client, world) if f["id"] == rejected["id"])["status"] == "rejected"
    assert [r[0] for r in log(admin, rejected["id"])] == ["not_right"]


async def test_only_the_named_expert_undoes_not_right_at_the_version_they_see(
    client_for: Any, world: dict[str, Any]
) -> None:
    rejected = await _checked(world, "not_right")
    assistant = await client_for(world["assistant"])
    assert (await act(assistant, world, rejected, "undo")).status_code == 403
    stale_copy = {**rejected, "version": rejected["version"] - 1}
    assert (await act(world["client"], world, stale_copy, "undo")).status_code == 412


async def test_a_suggestion_the_system_withdrew_cannot_be_undone(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = world["client"]
    await read(client, world)
    fact = (await facts(client, world))[0]
    admin.execute(
        "update app.facts set status = 'rejected', withdrawn_reason = 'reread' where id = %s returning version",
        (fact["id"],),
    )
    withdrawn = {**fact, "version": fact["version"] + 1}
    refused = await act(client, world, withdrawn, "undo")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "nothing_to_undo"


async def test_a_rejection_the_log_does_not_know_says_it_cannot_be_undone(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = world["client"]
    await read(client, world)
    known, unknown = (await facts(client, world))[:2]
    assert (await act(client, world, known, action="not_right")).status_code == 200
    admin.execute("update app.facts set status = 'rejected' where id = %s", (unknown["id"],))
    shown = {f["id"]: f for f in await facts(client, world)}
    assert shown[known["id"]]["can_undo_not_right"] is True
    assert shown[unknown["id"]]["can_undo_not_right"] is False
    refused = await act(client, world, shown[unknown["id"]], "undo")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "nothing_to_undo"


async def test_undoing_not_right_brings_please_check_back(admin: psycopg.Connection, world: dict[str, Any]) -> None:
    client = world["client"]
    checked = await _checked(world)
    recheck(admin, world, checked["id"])
    rejected = (await act(client, world, checked, action="not_right")).json()
    assert rejected["needs_recheck"] is False
    undone = (await act(client, world, rejected, "undo")).json()
    assert undone["status"] == "verified" and undone["needs_recheck"] is True


@pytest.mark.parametrize("before", ["correct", None])
async def test_a_fact_whose_words_went_while_it_was_not_right_comes_back_to_be_checked(
    admin: psycopg.Connection, api_db: Database, world: dict[str, Any], before: str | None
) -> None:
    """Rule 2: the page was read again in between, so the words no longer show the value."""
    client = world["client"]
    await read(client, world)
    fact = next(f for f in await facts(client, world) if f["value"] and f["word_ids"])
    if before:
        fact = (await act(client, world, fact, action=before)).json()
    rejected = (await act(client, world, fact, action="not_right")).json()
    admin.execute(
        "delete from app.ocr_words where page_id = %s and word_id = any(%s)", (world["page_id"], fact["word_ids"])
    )
    undone = await act(client, world, rejected, "undo")
    assert undone.status_code == 200, undone.text
    assert (undone.json()["status"], undone.json()["needs_recheck"]) == (fact["status"], before is not None)
    assert fact["id"] not in await _citable(api_db, world)


async def test_undoing_not_right_asks_for_a_check_when_the_words_do_not_show_the_value(
    admin: psycopg.Connection, api_db: Database, world: dict[str, Any]
) -> None:
    """Rule 2: the undo checks nothing itself. A checked fact whose cited words do not show its value (a row changed
    outside the app, with no page read again to say so) comes back asking for a check, and cannot be cited."""
    client = world["client"]
    await read(client, world)
    fact = next(f for f in await facts(client, world) if f["value"] and f["word_ids"])
    checked = (await act(client, world, fact, action="correct")).json()
    rejected = (await act(client, world, checked, action="not_right")).json()
    changed = admin.execute(
        "update app.facts set value = value || ' never printed' where id = %s returning version", (fact["id"],)
    ).fetchone()
    assert changed is not None
    undone = await act(client, world, {**rejected, "version": changed[0]}, "undo")
    assert undone.status_code == 200, undone.text
    assert (undone.json()["status"], undone.json()["needs_recheck"]) == ("verified", True)
    assert fact["id"] not in await _citable(api_db, world)


async def test_only_the_named_expert_undoes_a_check(client_for: Any, world: dict[str, Any]) -> None:
    checked = await _checked(world)
    assistant = await client_for(world["assistant"])
    assert (await act(assistant, world, checked, "undo")).status_code == 403


async def test_undo_needs_the_current_version(world: dict[str, Any]) -> None:
    checked = await _checked(world)
    stale_copy = {**checked, "version": checked["version"] - 1}
    assert (await act(world["client"], world, stale_copy, "undo")).status_code == 412


# A page read again deletes its words and stores new ones: same ids here, another time and place on the picture.
_READ_AGAIN = (
    "update app.ocr_words set created_at = clock_timestamp(),"
    " polygon = (select array_agg(v * 0.5 order by i) from unnest(polygon) with ordinality as u(v, i))"
    " where page_id = %s and word_id = any(%s)"
)
_CORRECTED = (
    "insert into app.word_corrections (page_id, word_ids, text, person_id, created_at)"
    " select %s, (%s::text[])[1:1], 'sealed', %s, clock_timestamp()"
)


@pytest.mark.parametrize("before", [None, "correct", "edit"])
async def test_a_page_read_again_while_the_fact_was_not_right_asks_for_a_check_and_draws_the_box_again(
    admin: psycopg.Connection, api_db: Database, world: dict[str, Any], before: str | None
) -> None:
    """The value may still be there while another cited word reads differently, and the earlier words are gone, so
    nobody can say: "Please check", as when a checked fact's page is read again."""
    client = world["client"]
    await read(client, world)
    fact = next(f for f in await facts(client, world) if f["value"] and f["word_ids"] and f["bbox"])
    if before:
        extra = {"new_value": fact["value"]} if before == "edit" else {}
        fact = (await act(client, world, fact, action=before, **extra)).json()
    rejected = (await act(client, world, fact, action="not_right")).json()
    admin.execute(_READ_AGAIN, (world["page_id"], fact["word_ids"]))
    undone = (await act(client, world, rejected, "undo")).json()
    assert (undone["status"], undone["needs_recheck"]) == (fact["status"], before is not None)
    assert undone["bbox"] != fact["bbox"], "the box is where the words are now"
    assert fact["id"] not in await _citable(api_db, world)


async def test_undo_waits_for_a_page_being_read_again_and_then_sees_its_new_words(
    admin_dsn: str, api_db: Database, world: dict[str, Any]
) -> None:
    """The re-read does not see the fact as checked, so it does not flag it; Undo must not miss the re-read too."""
    client = world["client"]
    checked = await _checked(world)
    rejected = (await act(client, world, checked, action="not_right")).json()
    async with await psycopg.AsyncConnection.connect(admin_dsn) as rereading:  # commits at the end of the block
        await rereading.execute(_READ_AGAIN, (world["page_id"], checked["word_ids"]))
        # `store_words` ends by changing the page's row, before it settles the checked facts
        await rereading.execute("update app.pages set ocr_confidence = 0.9 where id = %s", (world["page_id"],))
        undoing = asyncio.create_task(act(client, world, rejected, "undo"))
        await asyncio.wait({undoing}, timeout=1)
        waited = not undoing.done()
    undone = (await asyncio.wait_for(undoing, 10)).json()
    assert waited, "Undo did not wait for the re-read"
    assert (undone["status"], undone["needs_recheck"]) == ("verified", True)
    assert checked["id"] not in await _citable(api_db, world)


async def test_please_check_put_on_a_fact_while_it_was_not_right_stays_when_that_is_undone(
    admin: psycopg.Connection, api_db: Database, world: dict[str, Any]
) -> None:
    """A re-read that began before "Not right" flags the fact after it: undoing must not take that flag off."""
    client = world["client"]
    checked = await _checked(world)
    rejected = (await act(client, world, checked, action="not_right")).json()
    recheck(admin, world, checked["id"])
    undone = (await act(client, world, rejected, "undo")).json()
    assert (undone["status"], undone["needs_recheck"]) == ("verified", True)
    assert checked["id"] not in await _citable(api_db, world)

    again = (await act(client, world, undone, action="not_right")).json()
    assert again["needs_recheck"] is False
    undone = (await act(client, world, again, "undo")).json()
    assert (undone["status"], undone["needs_recheck"]) == ("verified", True), "it had the flag, so it has it again"

    # Confirmed: the flag is gone for good, and a later "Not right" and Undo bring back no old one.
    confirmed = (await act(client, world, undone, action="correct")).json()
    assert confirmed["needs_recheck"] is False
    again = (await act(client, world, confirmed, action="not_right")).json()
    assert (await act(client, world, again, "undo")).json()["needs_recheck"] is False
    assert checked["id"] in await _citable(api_db, world)


async def test_a_cited_word_the_expert_read_differently_since_asks_for_a_check(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = world["client"]
    checked = await _checked(world)
    rejected = (await act(client, world, checked, action="not_right")).json()
    admin.execute(_CORRECTED, (world["page_id"], checked["word_ids"], world["expert"]))
    undone = (await act(client, world, rejected, "undo")).json()
    assert (undone["status"], undone["needs_recheck"]) == ("verified", True)


async def test_a_page_set_aside_comes_back_with_the_edited_fact_of_another_case_on_the_bundle(
    admin: psycopg.Connection, seed: Seed, world: dict[str, Any]
) -> None:
    """ADR 0034: two cases of one expert on one bundle. Undoing it from one case restores the facts of both."""
    client, expert = world["client"], world["expert"]
    other = seed.case(
        seed.org(kind="personal", members={expert: "owner"}), expert, status="active", packs=LAUNCH.case_row()
    )
    admin.execute(
        "update app.cases set bundle_id = (select bundle_id from app.cases where id = %s) where id = %s",
        (world["case"], other),
    )
    fact = insert_fact(admin, other, world["page_id"], "zz_result", value="val", status="edited")
    url = f"{base(world)}/pages/{world['page_id']}/quarantine"
    assert (await client.post(url, json={"reason": "not_this_person"})).status_code == 200
    undone = await client.delete(url)
    assert undone.status_code == 200, undone.text
    assert admin.execute("select status from app.facts where id = %s", (fact,)).fetchone() == ("verified",)


def _cite_in_opinion(admin: psycopg.Connection, world: dict[str, Any], fact_id: str) -> None:
    question = add_question(admin, world["case"], status="confirmed")
    admin.execute(
        "insert into app.opinions (case_id, question_id, body, citation_refs)"
        " values (%s, %s, %s, jsonb_build_array(jsonb_build_object('fact_id', %s::text)))",
        (world["case"], question, b"sealed", fact_id),
    )


def _make_point(admin: psycopg.Connection, world: dict[str, Any], fact_id: str, status: str = "accepted") -> None:
    question = add_question(admin, world["case"], status="confirmed")
    # A dismissed point starts as the assistant's suggestion: the database refuses one that starts dismissed.
    origin, first = ("expert", "accepted") if status == "accepted" else ("ai", "suggested")
    row = admin.execute(
        "insert into app.points (case_id, question_id, fact_id, side, status, origin, fact_version)"
        " values (%s, %s, %s, 'neutral', %s, %s, 2) returning id",
        (world["case"], question, fact_id, first, origin),
    ).fetchone()
    assert row is not None
    if status == "dismissed":
        admin.execute(
            "update app.points set status = 'dismissed', dismissed_reason = 'not relevant' where id = %s", (row[0],)
        )


def _flag(admin: psycopg.Connection, world: dict[str, Any], fact_id: str) -> None:
    admin.execute(
        "insert into app.fact_flags (case_id, fact_id, flagged_for, person_id) values (%s, %s, 'points', %s)",
        (world["case"], fact_id, world["expert"]),
    )


def _cite_in_written(admin: psycopg.Connection, sql: str, params: tuple[Any, ...], fact_id: str) -> None:
    """A row whose `citation_refs` names the fact. Replica mode skips the guards and keys of the served report
    these rows hang from, which this test is not about."""
    with admin.transaction():
        admin.execute("set local session_replication_role = replica")
        admin.execute(sql, (*params, fact_id))


_REFS = "jsonb_build_array(jsonb_build_object('fact_id', %s::text))"


def _cite_in_report_section(admin: psycopg.Connection, world: dict[str, Any], fact_id: str) -> None:
    _cite_in_written(
        admin,
        "insert into app.report_section_texts (case_id, section, body, citation_refs)"
        f" values (%s, 'history', %s, {_REFS})",
        (world["case"], b"sealed"),
        fact_id,
    )


def _cite_in_written_answer(admin: psycopg.Connection, world: dict[str, Any], fact_id: str) -> None:
    _cite_in_written(
        admin,
        "insert into app.written_questions (case_id, round_id, number, text_verbatim, citation_refs)"
        f" values (%s, %s, 1, %s, {_REFS})",
        (world["case"], uuid.uuid4(), b"sealed"),
        fact_id,
    )


def _cite_in_report_change(admin: psycopg.Connection, world: dict[str, Any], fact_id: str) -> None:
    _cite_in_written(
        admin,
        "insert into app.report_changes (case_id, served_version_id, kind, paragraph_id, old_text, new_text,"
        f" reason, citation_refs) values (%s, %s, 'correction', %s, %s, %s, %s, {_REFS})",
        (world["case"], uuid.uuid4(), uuid.uuid4(), b"sealed", b"sealed", b"sealed"),
        fact_id,
    )


# A `stale` point also holds the check: since slice E's 05xx change only an accepted point goes stale.
@pytest.mark.parametrize(
    "rely",
    [_cite_in_opinion, _make_point, _flag, _cite_in_report_section, _cite_in_written_answer, _cite_in_report_change],
)
async def test_a_fact_that_something_rests_on_keeps_its_check(
    admin: psycopg.Connection, world: dict[str, Any], rely: Any
) -> None:
    checked = await _checked(world)
    rely(admin, world, checked["id"])

    response = await act(world["client"], world, checked, "undo")
    assert response.status_code == 409 and response.json()["error"]["code"] == "fact_relied_on"
    assert [r[0] for r in log(admin, checked["id"])] == ["correct"]


async def test_a_dismissed_point_does_not_hold_the_check(admin: psycopg.Connection, world: dict[str, Any]) -> None:
    checked = await _checked(world)
    _make_point(admin, world, checked["id"], status="dismissed")
    assert (await act(world["client"], world, checked, "undo")).status_code == 200


async def test_the_database_refuses_to_uncheck_a_relied_on_fact_too(
    admin: psycopg.Connection, api_db: Database, world: dict[str, Any]
) -> None:
    checked = await _checked(world)
    _make_point(admin, world, checked["id"])
    with pytest.raises(psycopg.DatabaseError, match="relied on"):
        async with api_db.request(scope_for(world["expert"])) as conn:
            await conn.execute("update app.facts set status = 'suggested' where id = %s", (checked["id"],))


def _queued_link_jobs(admin: psycopg.Connection, world: dict[str, Any]) -> int:
    row = admin.execute(
        "select count(*) from app.jobs where case_id = %s and kind = 'suggest_links'", (world["case"],)
    ).fetchone()
    assert row is not None
    return int(row[0])


async def test_checking_facts_queues_one_set_of_link_suggestions(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    add_question(admin, world["case"], status="confirmed")
    client = world["client"]
    await read(client, world)
    first, second = (await facts(client, world))[:2]

    assert (await act(client, world, first, action="correct")).status_code == 200
    assert _queued_link_jobs(admin, world) == 1
    assert (await act(client, world, second, action="correct")).status_code == 200
    assert _queued_link_jobs(admin, world) == 1, "the job still waiting reads this fact too"


async def test_no_link_suggestions_without_a_checked_fact_and_a_confirmed_question(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = world["client"]
    await read(client, world)
    first, second = (await facts(client, world))[:2]

    assert (await act(client, world, first, action="correct")).status_code == 200
    add_question(admin, world["case"], status="confirmed")
    assert (await act(client, world, second, action="not_right")).status_code == 200
    assert _queued_link_jobs(admin, world) == 0


async def test_not_right_waits_for_a_page_being_read_again_and_undo_then_asks_for_a_check(
    admin_dsn: str, api_db: Database, world: dict[str, Any]
) -> None:
    """Not right holds the page as Undo does, so a re-read comes wholly before or after it. One that was being saved
    as the fact was marked must not leave Undo giving the fact back as checked."""
    client = world["client"]
    checked = await _checked(world)
    async with await psycopg.AsyncConnection.connect(admin_dsn) as rereading:  # commits at the end of the block
        await rereading.execute("update app.pages set ocr_confidence = 0.9 where id = %s", (world["page_id"],))
        rejecting = asyncio.create_task(act(client, world, checked, action="not_right"))
        waited = await queued_behind_a_lock(rejecting, admin_dsn)
        await rereading.execute(_READ_AGAIN, (world["page_id"], checked["word_ids"]))
    rejected = (await asyncio.wait_for(rejecting, 10)).json()
    assert waited, "Not right did not wait for the re-read"
    undone = (await act(client, world, rejected, "undo")).json()
    assert (undone["status"], undone["needs_recheck"]) == ("verified", True)
    assert checked["id"] not in await _citable(api_db, world)


@pytest.mark.parametrize("action", ["correct", "move", "check"])
async def test_every_fact_action_waits_for_a_page_being_set_aside(
    seed: Seed,
    admin_dsn: str,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    world: dict[str, Any],
    action: str,
) -> None:
    """One lock order, the page row before its facts and the audit trail: a fact action that took them in another
    order while the page was being set aside could be ended by the database with an error."""
    client = world["client"]
    await read(client, world)
    fact = next(f for f in await facts(client, world) if f["value"] and f["word_ids"])
    if action == "move":
        await clearer_copy(seed, admin, aconn, world, 901)
        await read(client, world, 901)
        call = act(client, world, fact, "move", to_page_no=901, word_ids=fact["word_ids"])
    elif action == "check":
        result = insert_fact(
            admin,
            world["case"],
            world["page_id"],
            "result",
            {},
            fact["value"],
            fact["word_ids"],
            date(2024, 5, 15),
            "suggested",
        )
        body = {"facts": [{"id": str(result), "version": 1}]}
        call = client.post(f"{base(world)}/pages/118/facts/check", json=body)
    else:
        call = act(client, world, fact, action="correct")
    async with await psycopg.AsyncConnection.connect(admin_dsn) as setting_aside:
        await setting_aside.execute("select 1 from app.pages where id = %s for update", (world["page_id"],))
        pressing = asyncio.create_task(call)
        waited = await queued_behind_a_lock(pressing, admin_dsn)
    done = await asyncio.wait_for(pressing, 10)
    assert waited, f"{action} did not wait for the page"
    assert done.status_code == 200, done.text


async def test_checking_a_set_takes_every_fact_before_it_writes_the_audit_trail(
    admin_dsn: str, admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    """One order for a set too: facts, then the audit trail. Else it can hold the trail while it waits for a fact
    whose holder is waiting for the trail."""
    client = world["client"]
    await read(client, world)
    fact = next(f for f in await facts(client, world) if f["value"] and f["word_ids"])
    ids = sorted(
        insert_fact(
            admin,
            world["case"],
            world["page_id"],
            "result",
            {},
            fact["value"],
            fact["word_ids"],
            date(2024, 5, 15),
            "suggested",
        )
        for _ in range(2)
    )
    body = {"facts": [{"id": str(i), "version": 1} for i in ids]}
    async with await psycopg.AsyncConnection.connect(admin_dsn) as holder:
        await holder.execute("select 1 from app.facts where id = %s for update", (ids[1],))
        pressing = asyncio.create_task(client.post(f"{base(world)}/pages/118/facts/check", json=body))
        waited = await queued_behind_a_lock(pressing, admin_dsn)
        cur = await holder.execute("select pg_try_advisory_xact_lock(7410001)")
        free = await cur.fetchone()
    done = await asyncio.wait_for(pressing, 10)
    assert waited and free == (True,)
    assert done.status_code == 200, done.text


async def test_another_record_of_the_day_says_when_its_date_needs_checking(
    admin: psycopg.Connection, world: dict[str, Any]
) -> None:
    client = world["client"]
    await read(client, world)
    admin.execute("update app.facts set date_basis = 'please_check' where kind = 'examination'")
    listed = await facts(client, world)
    related = next(f for f in listed if f["kind"] == "prescription")["related"]
    assert {r["kind"]: r["date_to_check"] for r in related} == {"examination": True, "safety_netting": False}


async def test_checking_keeps_the_mark_on_a_date_that_was_refused(
    admin: psycopg.Connection, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check resolver answers "no date, please check": that is what is stored, not nothing at all."""

    async def refused(*_: Any) -> tuple[None, str]:
        return None, "please_check"

    monkeypatch.setattr(timeline_date, "resolve_for_verify", refused)
    client = world["client"]
    await read(client, world)
    fact = next(f for f in await facts(client, world) if f["kind"] == "examination")
    admin.execute("update app.facts set event_date = null, date_basis = null where id = %s", (fact["id"],))
    fact = next(f for f in await facts(client, world) if f["id"] == fact["id"])
    assert (await act(client, world, fact, action="correct")).status_code == 200
    stored = admin.execute("select event_date, date_basis from app.facts where id = %s", (fact["id"],)).fetchone()
    assert stored == (None, "please_check")


@pytest.mark.parametrize(
    "steps", [("correct",), ("correct", "undo"), ("not_right",), ("not_right", "undo")], ids="-".join
)
async def test_the_mark_on_an_undated_fact_survives_checking_and_its_undo(
    steps: tuple[str, ...], admin: psycopg.Connection, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check resolver reads no line positions, so it may find no doubt where ingest did: the mark stays."""

    async def nothing(*_: Any) -> tuple[None, None]:
        return None, None

    monkeypatch.setattr(timeline_date, "resolve_for_verify", nothing)
    client = world["client"]
    await read(client, world)
    fact = next(f for f in await facts(client, world) if f["kind"] == "examination")
    admin.execute("update app.facts set event_date = null, date_basis = 'please_check' where id = %s", (fact["id"],))
    for step in steps:
        fact = next(f for f in await facts(client, world) if f["id"] == fact["id"])
        call = {"what": "undo"} if step == "undo" else {"action": step}  # checking is one route with an action
        response = await act(client, world, fact, **call)
        assert response.status_code == 200, response.text
        stored = admin.execute("select event_date, date_basis from app.facts where id = %s", (fact["id"],)).fetchone()
        assert stored == (None, "please_check"), step
