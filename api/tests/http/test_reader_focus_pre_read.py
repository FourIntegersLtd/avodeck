"""Slice B, focused review: what the reading order says before a page is read, and after (seventh review C.1 and C.2).

Before the person asking has read the page's current picture, an entry says only where it is (`id`, `first_page`,
`section_position`), whether it is to be read (`list`: `to_read` or `other`), a neutral `sort_order` from 1 to 5 and
`read`. Nothing else is in the response, so nothing in it can influence the expert first. "To read" is the named
expert's open obligations, everything else is "other pages", and every entry is in exactly one. After the read the
entry says everything. Runs under the fixture packs.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.core.contracts.focus import Evidence, priority_level
from app.core.contracts.review_obligations import sign_off_counts
from app.core.packs import default_library
from tests.http.test_reader_focus_piles_routes import aconn, app, base, serve, storage, world  # noqa: F401
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.page_versions import version_page
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

BEFORE = {"id", "first_page", "section_position", "list", "sort_order", "read"}
AFTER = BEFORE | {
    *("kind", "event_date", "date_basis", "matched", "raises"),
    *("obligations", "issues", "grades", "processing_state"),
}
TOP = {"status", "focus_version", "counts", "entries", "next_cursor", "checking"}  # no ledger here: still checking
SECRETS = ("zz_secret_reason", "zz_secret_grade", "zz-model", "zz-prompt", "w7", "w9", "anaemia", "ai_positive")


def _versions(admin: psycopg.Connection, w: dict[str, Any], n: int) -> tuple[uuid.UUID, uuid.UUID]:
    """The page's current picture and words, as the pipeline records them."""
    page, case = w["pages"][n], w["case"]
    source = version_page(admin, case, page)
    row = admin.execute(
        "select id from app.page_text_versions where page_id = %s and superseded_at is null", (page,)
    ).fetchone()
    assert row is not None
    return source, row[0]


def _owe(
    admin: psycopg.Connection, w: dict[str, Any], n: int, origin: str, label: str, entry: bool = True
) -> uuid.UUID:
    source, text = _versions(admin, w, n)
    made = uuid.uuid4()
    admin.execute(
        "insert into app.page_review_obligations (id, case_id, page_id, source_version_id, origin, label_key, entry_id,"
        " text_version_id) values (%s, %s, %s, %s, %s, %s, %s, %s)",
        (made, w["case"], w["pages"][n], source, origin, label, w["entries"][n] if entry else None, text),
    )
    return made


def _raise(admin: psycopg.Connection, w: dict[str, Any], n: int, route: str, term: bool = False) -> None:
    admin.execute(
        "insert into app.entry_focus_raises (entry_id, case_id, focus_version_id, route, reason_key, term_id, word_ids,"
        " model_id, prompt_version) values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            w["entries"][n],
            w["case"],
            w["version"],
            route,
            None if route == "words" else "zz_secret_reason",
            w["term"] if term else None,
            ["w7"],
            "zz-model" if route == "ai_read" else None,
            "zz-prompt" if route == "ai_read" else None,
        ),
    )


def _grade(admin: psycopg.Connection, w: dict[str, Any], n: int, grade: str) -> None:
    run = uuid.uuid4()
    admin.execute(
        "insert into app.focus_runs (id, case_id, focus_version_id, model_id, prompt_version, prompt_hash,"
        " pack_versions, max_output_tokens, batch_settings, config_hash)"
        " values (%s, %s, %s, 'zz-model', 'zz-prompt', 'zz', '{}', 1, '{}', 'zz')",
        (run, w["case"], w["version"]),
    )
    _, text = _versions(admin, w, n)
    admin.execute(
        "insert into app.focus_run_results (case_id, run_id, entry_id, page_id, text_version_id, batch_id, status,"
        " grade, reason_key, word_ids, model_id)"
        " values (%s, %s, %s, %s, %s, %s, 'read', %s, 'zz_secret_grade', %s, 'zz-model')",
        (w["case"], run, w["entries"][n], w["pages"][n], text, uuid.uuid4(), grade, ["w9"]),
    )


async def _read(client: Any, serve: Any, admin: psycopg.Connection, world: dict[str, Any], person: Any, n: int) -> None:  # noqa: F811
    source, _ = _versions(admin, world, n)
    await serve(world, person, n)
    got = await client.post(
        f"{base(world)}/pages/{n}/read", json={"dwell_seconds": 9, "source_version_id": str(source)}
    )
    assert got.status_code == 200, got.text


async def _listed(client: Any, w: dict[str, Any], **params: Any) -> dict[str, Any]:
    got = await client.get(f"{base(w)}/entries", params=params)
    assert got.status_code == 200, got.text
    body: dict[str, Any] = got.json()
    return body


def _by_page(body: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {e["first_page"]: e for e in body["entries"]}


@pytest.fixture
def found(admin: psycopg.Connection, world: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    """Something found about entries 1 to 4: nothing about entry 5."""
    _raise(admin, world, 1, "words", term=True)
    _raise(admin, world, 2, "ai_read")
    _raise(admin, world, 3, "codes")
    _grade(admin, world, 4, "may")
    return world


def _leaves(body: Any) -> str:
    return str(body)


async def test_before_the_read_the_whole_response_has_only_the_allowed_keys(
    client_for: Any, found: dict[str, Any]
) -> None:
    client = await client_for(found["expert"])
    for params in ({}, {"entry_id": str(found["entries"][1])}, {"limit": 2}):
        body = await _listed(client, found, **params)
        assert set(body) == TOP, params
        assert set(body["counts"]) == {"to_read", "other"}
        assert body["entries"] and all(set(e) == BEFORE for e in body["entries"])
        for secret in SECRETS:
            assert secret not in _leaves(body), secret
        assert "score" not in _leaves(body)
    got = (await client.get(f"{base(found)}/entries/next")).json()
    assert set(got) == {"status", "entry"} and set(got["entry"]) == BEFORE


async def test_the_sort_order_is_the_packs_level_of_what_was_found(client_for: Any, found: dict[str, Any]) -> None:
    case = await _case_packs(found)
    levels = default_library().combine(*case).focus_priority_levels()
    expected = {
        1: priority_level([Evidence(route="words", strength="moderate")], levels),
        2: priority_level([Evidence(route="ai_read")], levels),
        3: priority_level([Evidence(route="codes")], levels),
        4: priority_level([Evidence(grade="may")], levels),
        5: priority_level([], levels),
    }
    client = await client_for(found["expert"])
    body = await _listed(client, found)
    assert {n: e["sort_order"] for n, e in _by_page(body).items()} == expected
    order = [(e["sort_order"], e["first_page"]) for e in body["entries"]]
    assert order == sorted(order)


async def _case_packs(w: dict[str, Any]) -> tuple[str, str, str]:
    from tests.support.packs import FIXTURE

    return FIXTURE.codes


async def test_a_page_with_no_listed_reason_looks_like_an_ai_found_one(
    client_for: Any, admin: psycopg.Connection, found: dict[str, Any]
) -> None:
    _owe(admin, found, 5, "processing_exception", "extraction_failed", entry=False)
    _owe(admin, found, 2, "ai_positive", "zz_secret_grade")
    client = await client_for(found["expert"])
    entries = _by_page(await _listed(client, found))

    def same(e: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in e.items() if k not in ("id", "first_page", "section_position")}

    assert same(entries[5]) == same(entries[2])
    assert entries[2]["list"] == "to_read"


async def test_every_entry_is_in_one_list_and_the_totals_add_up(
    client_for: Any, admin: psycopg.Connection, found: dict[str, Any]
) -> None:
    _owe(admin, found, 2, "ai_positive", "zz_secret_grade")
    _owe(admin, found, 4, "core", "period")
    client = await client_for(found["expert"])
    body = await _listed(client, found)
    assert {e["id"] for e in body["entries"]} == {str(i) for i in found["entries"].values()}
    assert len(body["entries"]) == 5
    assert body["counts"] == {"to_read": 2, "other": 3}
    assert [e["first_page"] for e in body["entries"] if e["list"] == "to_read"] == [2, 4]
    assert [e["first_page"] for e in body["entries"]][:2] == [2, 4]
    for name in ("to_read", "other"):
        part = await _listed(client, found, list=name)
        assert part["counts"] == body["counts"]
        assert part["entries"] == [e for e in body["entries"] if e["list"] == name]
    assert (await client.get(f"{base(found)}/entries", params={"list": "match"})).status_code == 422


async def test_a_page_owed_with_no_entry_is_still_listed(
    client_for: Any, admin: psycopg.Connection, seed: Seed, found: dict[str, Any]
) -> None:
    page = seed.page(found["case"], seed.document(found["case"]), 6)
    found["pages"][6] = page
    _owe(admin, found, 6, "processing_exception", "ocr_failed", entry=False)
    client = await client_for(found["expert"])
    body = await _listed(client, found)
    extra = _by_page(body)[6]
    assert extra["id"] == str(page), "a missing id would say that the page could not be taken apart"
    assert set(extra) == BEFORE and extra["list"] == "to_read" and extra["section_position"] == 1
    assert body["counts"] == {"to_read": 1, "other": 5}


async def test_a_page_owed_with_no_entry_is_opened_and_read_like_any_other(
    client_for: Any,
    admin: psycopg.Connection,
    seed: Seed,
    serve: Any,  # noqa: F811
    found: dict[str, Any],
) -> None:
    page = seed.page(found["case"], seed.document(found["case"]), 6)
    found["pages"][6] = page
    _owe(admin, found, 6, "processing_exception", "ocr_failed", entry=False)
    client = await client_for(found["expert"])
    url = f"{base(found)}/entries/{page}/read"
    unseen = await client.post(url, json={"dwell_seconds": 3})
    assert unseen.status_code == 409 and unseen.json()["error"]["code"] == "not_seen"
    await serve(found, found["expert"], 6)
    assert (await client.post(url, json={"dwell_seconds": 3})).json()["pages_read"] == [6]
    (opened,) = (await _listed(client, found, entry_id=str(page)))["entries"]
    assert [o["label_key"] for o in opened["obligations"]] == ["ocr_failed"]
    assert opened["list"] == "other"  # once read it is with the other pages, as an entry would be
    assert (await _listed(client, found))["counts"] == {"to_read": 0, "other": 6}


async def test_a_read_that_closed_nothing_is_asked_for_again(
    client_for: Any,
    admin: psycopg.Connection,
    serve: Any,  # noqa: F811
    found: dict[str, Any],
) -> None:
    """A read from before pictures had versions opens the page but ends no obligation: the page is still to be read,
    the way on leads to it, and reading it again closes it."""
    _owe(admin, found, 2, "core", "period")
    admin.execute("update app.page_source_versions set legacy = true where page_id = %s", (found["pages"][2],))
    for who in ("expert", "assistant"):
        admin.execute(
            "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds) values (%s, %s, %s, 5)",
            (found["case"], found["pages"][2], found[who]),
        )
    client = await client_for(found["expert"])
    entry = _by_page(await _listed(client, found))[2]
    assert (entry["read"], entry["list"], entry["read_again"]) == (True, "to_read", True)
    assert (await client.get(f"{base(found)}/entries/next")).json()["entry"]["first_page"] == 2
    helper = await client_for(found["assistant"])  # only the named expert's read ends an obligation
    assert "read_again" not in _by_page(await _listed(helper, found))[2]
    assert (await helper.get(f"{base(found)}/entries/next")).json()["entry"]["first_page"] != 2
    await serve(found, found["expert"], 2)
    url = f"{base(found)}/entries/{found['entries'][2]}/read"
    assert (await client.post(url, json={"dwell_seconds": 3})).json()["pages_read"] == [2]
    entry = _by_page(await _listed(client, found))[2]
    assert entry["list"] == "other" and "read_again" not in entry


async def test_whether_the_pages_are_checked_is_asked_before_what_is_owed(
    client_for: Any, monkeypatch: pytest.MonkeyPatch, found: dict[str, Any]
) -> None:
    """Asked after, a run that ends in between would vouch for a list read before it."""
    asked: list[str] = []

    def noting(where: str, name: str) -> None:
        module = __import__(f"app.features.reader.{where}", fromlist=[name])
        real = getattr(module, name)

        async def call(*args: Any) -> Any:
            asked.append(name)
            return await real(*args)

        monkeypatch.setattr(module, name, call)

    noting("reading_order", "ledger_state")
    noting("reading_order", "open_obligations")
    noting("focus_routes", "ledger_state")
    noting("focus_routes", "sign_off_counts")
    client = await client_for(found["expert"])
    await _listed(client, found)
    await client.get(f"{base(found)}/reading-left")
    assert asked == ["ledger_state", "open_obligations", "ledger_state", "sign_off_counts"]


async def test_the_sign_off_counts_are_one_look_at_the_obligations(aconn: psycopg.AsyncConnection) -> None:  # noqa: F811
    """Two looks could count, by origin, a page that became owed between them and is not read."""
    looks: list[str] = []

    class Counting:
        async def execute(self, query: Any, params: Any = None) -> Any:
            looks.append(str(query))
            return await aconn.execute(query, params)

    await sign_off_counts(Counting(), uuid.uuid4())  # type: ignore[arg-type]
    assert len(looks) == 1


@pytest.mark.parametrize("params", [{"pile": "match"}, {"core": "true"}, {"pile": "none", "core": "true"}])
async def test_no_filter_picks_entries_by_why_they_are_listed(
    client_for: Any, found: dict[str, Any], params: dict[str, str]
) -> None:
    client = await client_for(found["expert"])
    assert await _listed(client, found, **params) == await _listed(client, found)


async def test_after_the_read_the_entry_says_everything(
    client_for: Any,
    admin: psycopg.Connection,
    serve: Any,  # noqa: F811
    found: dict[str, Any],  # noqa: F811
) -> None:
    _owe(admin, found, 1, "core", "period")
    _grade(admin, found, 1, "clear")
    client = await client_for(found["expert"])
    await _read(client, serve, admin, found, found["expert"], 1)
    body = await _listed(client, found)
    entry = _by_page(body)[1]
    assert set(entry) == AFTER and entry["read"] is True
    assert entry["kind"] == "consultation" and entry["list"] == "other"  # read: no longer owed
    assert [(o["origin"], o["label_key"]) for o in entry["obligations"]] == [("core", "period")]
    assert entry["matched"] == [
        {"term_id": str(found["term"]), "term": "anaemia", "page_no": 1, "word_ids": ["w1", "w2"]}
    ]
    assert [r["word_ids"] for r in entry["raises"]] == [["w7"]]
    (link,) = entry["issues"]
    assert link["issue_number"] == 1
    assert [(i["source"], i["route"], i["strength"], i["word_ids"]) for i in link["evidence"]] == [
        ("word", "words", "moderate", ["w7"])
    ]
    assert [(g["grade"], g["word_ids"]) for g in entry["grades"]] == [("clear", ["w9"])]
    assert entry["processing_state"] == "read"
    assert set(_by_page(body)[2]) == BEFORE  # the other pages stay locked


async def test_another_persons_read_opens_nothing_for_the_expert(
    client_for: Any,
    admin: psycopg.Connection,
    serve: Any,  # noqa: F811
    found: dict[str, Any],  # noqa: F811
) -> None:
    _owe(admin, found, 1, "core", "period")
    assistant = await client_for(found["assistant"])
    await _read(assistant, serve, admin, found, found["assistant"], 1)
    entry = _by_page(await _listed(await client_for(found["expert"]), found))[1]
    assert set(entry) == BEFORE and entry["read"] is False and entry["list"] == "to_read"


async def test_a_new_picture_locks_the_entry_again(
    client_for: Any,
    admin: psycopg.Connection,
    serve: Any,  # noqa: F811
    found: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(found["expert"])
    await _read(client, serve, admin, found, found["expert"], 1)
    assert set(_by_page(await _listed(client, found))[1]) == AFTER
    admin.execute("update app.page_source_versions set superseded_at = now() where page_id = %s", (found["pages"][1],))
    admin.execute("update app.page_text_versions set superseded_at = now() where page_id = %s", (found["pages"][1],))
    _versions(admin, found, 1)
    entry = _by_page(await _listed(client, found))[1]
    assert set(entry) == BEFORE and entry["read"] is False


async def test_sign_off_counts_by_origin_and_names_no_issue_for_an_open_page(
    client_for: Any,
    admin: psycopg.Connection,
    serve: Any,  # noqa: F811
    found: dict[str, Any],  # noqa: F811
) -> None:
    _owe(admin, found, 1, "core", "period")
    _owe(admin, found, 2, "ai_positive", "zz_secret_grade")
    _owe(admin, found, 4, "processing_exception", "no_words")
    client = await client_for(found["expert"])
    await _read(client, serve, admin, found, found["expert"], 1)
    got = await client.get(f"{base(found)}/reading-left")
    assert got.status_code == 200, got.text
    assert got.json() == {
        "read_by_origin": {"core": 1, "processing_exception": 0, "ai_positive": 0},
        "open_pages": [2, 4],
        "checking": True,
    }
    assert "zz_secret" not in got.text
    assert (await (await client_for(found["stranger"])).get(f"{base(found)}/reading-left")).status_code == 404


async def test_an_entry_added_to_a_read_page_is_locked_for_no_one_who_read_it(
    client_for: Any,
    admin: psycopg.Connection,
    serve: Any,  # noqa: F811
    found: dict[str, Any],  # noqa: F811
) -> None:
    client = await client_for(found["expert"])
    await _read(client, serve, admin, found, found["expert"], 1)
    late = add_entry(admin, found["case"], found["pages"][1], 2, kind="note")
    body = await _listed(client, found, entry_id=str(late))
    assert [(e["read"], e["sort_order"]) for e in body["entries"]] == [(True, 5)]


async def test_the_spot_check_asks_for_a_new_picture_to_be_read_before_an_answer(
    client_for: Any,
    admin: psycopg.Connection,
    serve: Any,  # noqa: F811
    found: dict[str, Any],
) -> None:
    client = await client_for(found["expert"])
    url = f"{base(found)}/focus/spot-check"
    drawn = (await client.post(url)).json()["entries"]
    assert drawn, "the world has an entry with no link found"
    page = drawn[0]["first_page"]
    await _read(client, serve, admin, found, found["expert"], page)
    admin.execute(
        "update app.page_source_versions set superseded_at = now() where page_id = %s", (found["pages"][page],)
    )
    admin.execute("update app.page_text_versions set superseded_at = now() where page_id = %s", (found["pages"][page],))
    _versions(admin, found, page)
    entry = (await client.get(url)).json()["entries"][0]
    assert (entry["read"], entry["kind"], entry["event_date"]) == (False, None, None)
    refused = await client.put(f"{url}/answers/{entry['id']}", json={"answer": "relevant"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "not_read"
