"""Screen 06b: the issues in play (decision 0039, flag `focus_filter`; architecture 5.2 and 6.3 T-06b).

The `extract_questions` job also reads the letter for the issues the expert will have to answer (T-06b, only while
the flag is on). Like a question, an issue is kept only when its words are exactly the letter's words (rules 1 and
2), with the page they came from; the model's own wording never reaches the screen. Only the named expert adds,
edits, confirms or removes an issue (`question.confirm`, rule 9); anyone who can see the case's content reads them.
With the flag off the routes answer 404 and the job makes no second model call. Nothing from the letter is printed
(rule 6).
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import ModelRequest, ModelResponse, RecordedBedrock
from app.core.ai.kit import AiKit
from app.core.ai.ocr import RecordedOcr
from app.core.ai.recordings import FixtureStore
from app.core.crypto import CaseCrypto
from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.features.setup.services import SetupServices, configure
from tests.http.test_setup_focus_confirm import confirm, give_period
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    FIXTURES,
    IDENTIFIERS,
    PARTY,
    PARTY_ROLE,
    add_letter,
    app,
    crypto,
    model,
    run_job,
    services,
    storage,
    url,
    worker_db,
    world,
)
from tests.support.ai import cell
from tests.support.db import ClientFor
from tests.support.focus import add_focus_issue, add_focus_term
from tests.support.packs import LAUNCH

pytestmark = pytest.mark.anyio

ISSUES = [
    "She alleges that the diagnosis was delayed.",
    "Would a reasonably competent general practitioner have referred Mrs Ashworth on the urgent suspected cancer"
    " pathway, and if so by what date?",
]


@pytest.fixture
def focus_on(admin: psycopg.Connection) -> Iterator[None]:
    """The flag on for the cell. Removed afterwards so no other test sees it."""
    admin.execute(
        "insert into app.feature_flags (key, scope, scope_id, enabled) values ('focus_filter', 'cell', null, true)"
    )
    yield
    admin.execute("delete from app.feature_flags where key = 'focus_filter' and scope = 'cell'")


def issue_rows(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> list[tuple[Any, ...]]:
    return admin.execute(
        "select number, text_verbatim, origin, status from app.focus_issues where case_id = %s order by number",
        (world["case"],),
    ).fetchall()


# --- reading the letter ----------------------------------------------------------------------------------------


async def test_the_letter_gives_its_issues_in_its_own_words(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    focus_on: None,
    admin: psycopg.Connection,
) -> None:
    client = await client_for(world["expert"])
    await client.post(url(world, "parties"), json={"role_key": PARTY_ROLE, "name": PARTY})
    added = await add_letter(client, world)
    await run_job(worker_db, world, added["job_id"])
    await run_job(worker_db, world, added["job_id"])  # a retried job adds nothing
    got = (await client.get(url(world, "focus"))).json()
    assert [i["text_verbatim"] for i in got["issues"]] == ISSUES
    assert [i["number"] for i in got["issues"]] == [1, 2]
    assert {(i["origin"], i["status"]) for i in got["issues"]} == {("letter", "suggested")}
    assert all(i["page"] == 1 and i["confirmed_text"] is None for i in got["issues"])
    # the pack's words for them are shown from the start, and none is ticked until the expert ticks it (FR-02)
    assert not [t for i in got["issues"] for t in i["terms"] if t["ticked"]]
    assert got["version"] is None and got["reading"] is False
    assert len(model.requests) == 2  # the questions, then the issues
    # the identifiers are out before the model sees the letter (rule 7)
    assert not [i for i in IDENTIFIERS if any(i in r.text for r in model.requests)]
    # a retry of the job does not ask the model again for a letter that was read
    assert len(issue_rows(admin, world)) == 2


@pytest.mark.parametrize("scope", ["person", "organisation"])
async def test_a_flag_set_for_the_expert_or_their_organisation_runs_the_issues_step_in_the_worker(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    seed: Any,
    admin: psycopg.Connection,
    scope: str,
) -> None:
    """The routes show the Issues step for the signed-in person's flag; the job reads the same flag for the case's
    named expert, so a flag that is not cell-wide still finds the issues."""
    org = admin.execute("select organisation_id from app.cases where id = %s", (world["case"],)).fetchone()
    assert org is not None
    seed.flag("focus_filter", scope, world["expert"] if scope == "person" else org[0])
    client = await client_for(world["expert"])
    await client.post(url(world, "parties"), json={"role_key": PARTY_ROLE, "name": PARTY})
    added = await add_letter(client, world)
    await run_job(worker_db, world, added["job_id"])
    got = (await client.get(url(world, "focus"))).json()
    assert [i["text_verbatim"] for i in got["issues"]] == ISSUES
    assert len(model.requests) == 2


async def test_a_flag_set_for_someone_else_does_not_run_the_issues_step(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    seed: Any,
    admin: psycopg.Connection,
) -> None:
    seed.flag("focus_filter", "person", world["assistant"])  # not the named expert
    client = await client_for(world["expert"])
    await client.post(url(world, "parties"), json={"role_key": PARTY_ROLE, "name": PARTY})
    added = await add_letter(client, world)
    await run_job(worker_db, world, added["job_id"])
    assert len(model.requests) == 1 and issue_rows(admin, world) == []


async def test_with_the_flag_off_the_letter_is_read_for_questions_only(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    admin: psycopg.Connection,
) -> None:
    client = await client_for(world["expert"])
    await client.post(url(world, "parties"), json={"role_key": PARTY_ROLE, "name": PARTY})
    added = await add_letter(client, world)
    await run_job(worker_db, world, added["job_id"])
    assert len(model.requests) == 1
    assert issue_rows(admin, world) == []
    for method, tail in (("get", "focus"), ("post", "focus/issues"), ("post", "focus/confirm")):
        response = await getattr(client, method)(
            url(world, tail), **({"json": {"text": "x"}} if method == "post" else {})
        )
        assert response.status_code == 404, tail


async def test_a_reworded_issue_is_refused(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    focus_on: None,
    admin: psycopg.Connection,
) -> None:
    services(storage, crypto, root="recordings-paraphrased")  # its first issue is reworded
    try:
        client = await client_for(world["expert"])
        await client.post(url(world, "parties"), json={"role_key": PARTY_ROLE, "name": PARTY})
        added = await add_letter(client, world)
        await run_job(worker_db, world, added["job_id"])
        assert [r[1] for r in issue_rows(admin, world)] == ISSUES[1:]
    finally:
        configure(None)


class _BrokenIssues:
    """The recorded model, except that its answer to the issues task never matches the schema."""

    def __init__(self, inner: RecordedBedrock) -> None:
        self.inner, self.endpoint, self.requests = inner, inner.endpoint, inner.requests

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        if "issues" in request.schema.get("properties", {}):
            return ModelResponse(output={"wrong": 1}, input_tokens=10, output_tokens=1)
        return await self.inner.invoke(request)


async def test_issues_that_cannot_be_read_do_not_stop_the_questions(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    focus_on: None,
    admin: psycopg.Connection,
) -> None:
    settings = cell()
    store = FixtureStore(FIXTURES / "recordings")
    configure(
        SetupServices(
            kit=AiKit(settings, _BrokenIssues(RecordedBedrock(settings, store))),
            ocr=RecordedOcr(settings, store),
            storage=storage,
            crypto=crypto,
            packs=default_library(),
        )
    )
    try:
        client = await client_for(world["expert"])
        await client.post(url(world, "parties"), json={"role_key": PARTY_ROLE, "name": PARTY})
        added = await add_letter(client, world)
        await run_job(worker_db, world, added["job_id"])
        assert issue_rows(admin, world) == []
        assert len((await client.get(url(world, "questions"))).json()["questions"]) == 4
    finally:
        configure(None)


async def test_no_letter_text_or_name_reaches_a_log(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    focus_on: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    client = await client_for(world["expert"])
    await client.post(url(world, "parties"), json={"role_key": PARTY_ROLE, "name": PARTY})
    added = await add_letter(client, world)
    await run_job(worker_db, world, added["job_id"])
    await client.get(url(world, "focus"))
    assert "delayed" not in caplog.text and "Ashworth" not in caplog.text and "diagnosis" not in caplog.text


# --- the issues, their routes and who may change them ----------------------------------------------------------


async def test_the_expert_adds_an_issue_in_their_own_words(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None
) -> None:
    client = await client_for(world["expert"])
    first = await client.post(url(world, "focus/issues"), json={"text": "Whether the follow-up was arranged"})
    assert first.status_code == 201 and first.headers["etag"] == '"1"'
    issue = first.json()
    assert (issue["number"], issue["origin"], issue["status"], issue["page"]) == (1, "expert", "confirmed", None)
    assert issue["text_verbatim"] == "Whether the follow-up was arranged" and issue["confirmed_text"] is None
    second = await client.post(url(world, "focus/issues"), json={"text": "Whether the notes were complete"})
    assert second.json()["number"] == 2
    got = (await client.get(url(world, "focus"))).json()
    assert [i["number"] for i in got["issues"]] == [1, 2]
    for bad in ({"text": ""}, {"text": "   "}, {"text": "x" * 3001}, {}, {"text": "ok", "origin": "letter"}):
        assert (await client.post(url(world, "focus/issues"), json=bad)).status_code == 422, bad


async def test_an_issue_is_confirmed_edited_removed_and_brought_back(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    issue = add_focus_issue(admin, world["case"], text=ISSUES[0])
    path = url(world, f"focus/issues/{issue}")

    async def patch(body: dict[str, Any], version: int) -> Any:
        return await client.patch(path, json=body, headers={"if-match": f'"{version}"'})

    confirmed = await patch({"confirm": True}, 1)
    assert confirmed.status_code == 200 and confirmed.json()["status"] == "confirmed"
    assert confirmed.headers["etag"] == '"2"'
    edited = await patch({"text": "Whether the cancer was diagnosed late"}, 2)
    body = edited.json()
    assert (body["status"], body["confirmed_text"], body["text_verbatim"]) == (
        "edited",
        "Whether the cancer was diagnosed late",
        ISSUES[0],
    )  # the letter's words stay beside the expert's
    removed = await patch({"remove": True}, 3)
    assert removed.json()["status"] == "removed"
    back = await patch({"confirm": True}, 4)
    assert back.json()["status"] == "confirmed"
    audit = admin.execute(
        "select count(*) from app.audit_log where case_id = %s and action = 'focus.issue_changed'", (world["case"],)
    ).fetchone()
    assert audit == (4,)


async def test_an_issue_change_needs_the_latest_version_and_one_clear_request(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    issue = add_focus_issue(admin, world["case"])
    path = url(world, f"focus/issues/{issue}")
    assert (await client.patch(path, json={"confirm": True})).status_code == 428
    assert (await client.patch(path, json={"confirm": True}, headers={"if-match": '"7"'})).status_code == 412
    for bad in (
        {},
        {"confirm": True, "remove": True},
        {"text": "a", "confirm": True},
        {"text": ""},
        {"confirm": False},
    ):
        assert (await client.patch(path, json=bad, headers={"if-match": '"1"'})).status_code == 422, bad
    missing = url(world, f"focus/issues/{uuid.uuid4()}")
    assert (await client.patch(missing, json={"confirm": True}, headers={"if-match": '"1"'})).status_code == 404


async def test_only_the_named_expert_changes_issues_and_only_people_on_the_case_see_them(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    issue = add_focus_issue(admin, world["case"])
    path = url(world, f"focus/issues/{issue}")
    for person in ("assistant", "viewer"):
        client = await client_for(world[person])
        assert (await client.get(url(world, "focus"))).status_code == 200, person
        assert (await client.post(url(world, "focus/issues"), json={"text": "a"})).status_code == 403, person
        patched = await client.patch(path, json={"confirm": True}, headers={"if-match": '"1"'})
        assert patched.status_code == 403, person
    outsider = await client_for(world["outsider"])
    assert (await outsider.get(url(world, "focus"))).status_code == 404
    assert (await outsider.post(url(world, "focus/issues"), json={"text": "a"})).status_code == 404
    assert (await outsider.patch(path, json={"confirm": True}, headers={"if-match": '"1"'})).status_code == 404
    row = admin.execute("select status from app.focus_issues where id = %s", (issue,)).fetchone()
    assert row == ("suggested",)


TOPIC_A, TOPIC_B = LAUNCH.raw("specialty", "focus_topics.yaml")["topics"][:2]


def _words(topic: dict[str, Any]) -> list[str]:
    return list(dict.fromkeys(str(t) for t in topic["terms"]))


async def tick(client: Any, world: dict[str, uuid.UUID], issue: str, *words: str) -> None:
    """The expert ticks each word by hand: nothing else ticks one."""
    for word in words:
        term_id, version = await _term_version(client, world, issue, word)
        done = await client.patch(
            url(world, f"focus/terms/{term_id}"), json={"ticked": True}, headers={"if-match": f'"{version}"'}
        )
        assert done.status_code == 200 and done.json()["ticked"] is True


async def test_rewording_an_issue_swaps_the_pack_words_for_the_new_wording(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    """The pack's words for the old wording go back to unticked, so confirming does not search for them; the
    new wording's words come in unticked; the expert's own and the model's ticked words stay as they were."""
    client = await client_for(world["expert"])
    first = (
        await client.post(url(world, "focus/issues"), json={"text": f"Whether {TOPIC_A['triggers'][0]} was seen"})
    ).json()
    issue = uuid.UUID(first["id"])
    add_focus_term(admin, world["case"], issue, "my own word", origin="expert")
    add_focus_term(admin, world["case"], issue, "model word", origin="ai", status="accepted")
    kept_by_b = {w.lower() for w in _words(TOPIC_B)}
    only_a = [w for w in _words(TOPIC_A) if w.lower() not in kept_by_b]
    assert only_a, "the two topics share every word; the test needs two different topics"
    await tick(client, world, first["id"], *only_a)
    got = await client.get(url(world, "focus"))
    version = next(i for i in got.json()["issues"] if i["id"] == first["id"])["version"]
    wording = f"Whether {TOPIC_B['triggers'][0]} was seen"
    patched = await client.patch(
        url(world, f"focus/issues/{issue}"), json={"text": wording}, headers={"if-match": f'"{version}"'}
    )
    assert patched.status_code == 200
    by_word = {t["term"].lower(): t for t in patched.json()["terms"]}
    assert all(by_word[w.lower()]["ticked"] is False and by_word[w.lower()]["status"] == "removed" for w in only_a)
    assert all(by_word[w.lower()]["ticked"] is False for w in _words(TOPIC_B))
    assert by_word["my own word"]["ticked"] is True and by_word["model word"]["ticked"] is True
    chosen = _words(TOPIC_B)[0]
    await tick(client, world, first["id"], chosen)
    give_period(admin, world)
    done = await confirm(client, world)
    assert done.status_code == 200
    snapshot = admin.execute("select snapshot from app.focus_versions where case_id = %s", (world["case"],)).fetchone()
    assert snapshot is not None
    confirmed = {t["term"].lower() for t in snapshot[0]["terms"]}
    assert confirmed == {chosen.lower(), "my own word", "model word"}


async def _term_version(client: Any, world: dict[str, uuid.UUID], issue: str, word: str) -> tuple[str, int]:
    got = await client.get(url(world, "focus"))
    term = next(
        t for i in got.json()["issues"] if i["id"] == issue for t in i["terms"] if t["term"].lower() == word.lower()
    )
    return term["id"], term["version"]


async def test_rewording_back_to_an_earlier_wording_offers_its_pack_words_again_unticked(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    """A word the new wording took away is offered again with the old wording, for the expert to tick; a word the
    expert unticked stays unticked too."""
    client = await client_for(world["expert"])
    wording_a = f"Whether {TOPIC_A['triggers'][0]} was seen"
    wording_b = f"Whether {TOPIC_B['triggers'][0]} was seen"
    first = (await client.post(url(world, "focus/issues"), json={"text": wording_a})).json()
    issue = first["id"]
    kept_by_b = {w.lower() for w in _words(TOPIC_B)}
    only_a = [w for w in _words(TOPIC_A) if w.lower() not in kept_by_b]
    assert len(only_a) >= 2
    unticked, *retired = only_a
    await tick(client, world, issue, *only_a)
    term_id, term_version = await _term_version(client, world, issue, unticked)
    ticked_off = await client.patch(
        url(world, f"focus/terms/{term_id}"), json={"ticked": False}, headers={"if-match": f'"{term_version}"'}
    )
    assert ticked_off.status_code == 200

    async def reword(text: str) -> Any:
        got = await client.get(url(world, "focus"))
        version = next(i for i in got.json()["issues"] if i["id"] == issue)["version"]
        return await client.patch(
            url(world, f"focus/issues/{issue}"), json={"text": text}, headers={"if-match": f'"{version}"'}
        )

    assert (await reword(wording_b)).status_code == 200
    back = await reword(wording_a)
    assert back.status_code == 200
    by_word = {t["term"].lower(): t for t in back.json()["terms"]}
    assert all(by_word[w.lower()]["ticked"] is False for w in retired)  # taken away, and never ticked again for them
    assert by_word[unticked.lower()]["ticked"] is False  # the expert's own choice is kept
    await tick(client, world, issue, retired[0])
    give_period(admin, world)
    done = await confirm(client, world)
    assert done.status_code == 200
    snapshot = admin.execute("select snapshot from app.focus_versions where case_id = %s", (world["case"],)).fetchone()
    assert snapshot is not None
    confirmed = {t["term"].lower() for t in snapshot[0]["terms"]}
    assert confirmed == {retired[0].lower()}


async def test_confirming_an_edited_issue_changes_nothing(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    """An edited issue is already in play (the guard has no edited -> confirmed step): the answer is the issue as it
    is, with its version, and nothing is recorded."""
    client = await client_for(world["expert"])
    issue = add_focus_issue(admin, world["case"], text=ISSUES[0])
    path = url(world, f"focus/issues/{issue}")
    edited = await client.patch(
        path, json={"text": "Whether the cancer was diagnosed late"}, headers={"if-match": '"1"'}
    )
    assert edited.json()["status"] == "edited" and edited.headers["etag"] == '"2"'
    before = admin.execute("select count(*) from app.audit_log where case_id = %s", (world["case"],)).fetchone()
    again = await client.patch(path, json={"confirm": True}, headers={"if-match": '"2"'})
    assert again.status_code == 200
    assert again.json()["status"] == "edited" and again.headers["etag"] == '"2"'
    assert admin.execute("select count(*) from app.audit_log where case_id = %s", (world["case"],)).fetchone() == before


async def test_a_word_two_topics_share_is_filed_under_the_topic_of_the_current_wording(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    """The word is stored once for each topic that brought it. The version records the topic the issue's wording
    brings it in under now."""
    topics = {t["key"]: t for t in LAUNCH.raw("specialty", "focus_topics.yaml")["topics"]}
    first, second = topics["sepsis"], topics["child_fever_illness"]
    shared = {w.lower() for w in _words(first)} & {w.lower() for w in _words(second)}
    assert shared, "the test needs two topics that share a word"
    word = min(shared)
    client = await client_for(world["expert"])
    both = f"Whether {first['triggers'][0]} or {second['triggers'][0]} was seen"
    made = (await client.post(url(world, "focus/issues"), json={"text": both})).json()
    stored = admin.execute(
        "select pack_topic_key from app.focus_terms where issue_id = %s and lower(term) = %s order by pack_topic_key",
        (made["id"], word),
    ).fetchall()
    assert [s for s in stored if s[0] in ("sepsis", "child_fever_illness")] == [("child_fever_illness",), ("sepsis",)]
    got = await client.get(url(world, "focus"))
    version = next(i for i in got.json()["issues"] if i["id"] == made["id"])["version"]
    only_second = f"Whether {second['triggers'][0]} was seen"
    patched = await client.patch(
        url(world, f"focus/issues/{made['id']}"), json={"text": only_second}, headers={"if-match": f'"{version}"'}
    )
    assert patched.status_code == 200
    await tick(client, world, made["id"], word)
    give_period(admin, world)
    assert (await confirm(client, world)).status_code == 200
    snapshot = admin.execute("select snapshot from app.focus_versions where case_id = %s", (world["case"],)).fetchone()
    assert snapshot is not None
    keys = {t["term"].lower(): t["pack_topic_key"] for t in snapshot[0]["terms"]}
    assert keys[word] == "child_fever_illness"
