"""Screen 06b: the words that find an issue in the records (decision 0039, flags `focus_filter`, `focus_ai_terms`).

The pack's topics whose triggers appear in an issue offer their words, unticked to start with (rule 11: the words
are read from the pack file). The expert adds words of their own and ticks or unticks any word. For an issue the pack
does not cover, T-06c suggests a few search words from the issue's wording alone after identifiers are taken out
(rule 7); they start unticked too, are cleaned by code, and a model that cannot answer leaves the expert with the pack's
words and their own (failure mode F133). A word is a search word, never a fact. Only the named expert changes words.
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from app.core.ai.kit import AiKit
from app.core.crypto import CaseCrypto
from app.core.packs import default_library, load_library
from app.core.storage import CaseFileStorage
from app.features.setup.focus import MAX_WORD_LENGTH
from app.features.setup.services import SetupServices, configure
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    PARTY,
    PARTY_ROLE,
    app,
    crypto,
    storage,
    url,
    world,
)
from tests.support.ai import ScriptedBedrock, cell, response
from tests.support.db import ClientFor
from tests.support.focus import add_focus_issue, add_focus_term
from tests.support.packs import BOTH, FIXTURE_ROOT, LAUNCH, LAUNCH_ROOT, Combo

pytestmark = pytest.mark.anyio

TOPIC = LAUNCH.raw("specialty", "focus_topics.yaml")["topics"][0]
TOPIC_WORDS = list(dict.fromkeys(str(t) for t in TOPIC["terms"]))
WORDING = f"Whether {TOPIC['triggers'][0]} was recognised in time"  # a wording the pack covers
UNCOVERED = "She alleges that the diagnosis was delayed."  # no pack topic's trigger appears in it


@pytest.fixture
def focus_on(seed: Any, world: dict[str, uuid.UUID], admin: psycopg.Connection) -> Iterator[None]:
    seed.flag("focus_filter", "person", world["expert"])
    yield


@pytest.fixture
def ai_terms_on(seed: Any, world: dict[str, uuid.UUID], focus_on: None) -> None:
    seed.flag("focus_ai_terms", "person", world["expert"])


def serve(
    storage: CaseFileStorage, crypto: CaseCrypto, script: list[Any] | None, *, model: bool = True
) -> ScriptedBedrock:
    """Answer from a script (or, with `model=False`, with no model at all)."""
    bedrock = ScriptedBedrock(script or [response({"terms": []})])
    configure(
        SetupServices(
            kit=AiKit(cell(), bedrock) if model else None,
            ocr=None,
            storage=storage,
            crypto=crypto,
            packs=default_library(),
        )
    )
    return bedrock


@pytest.fixture(autouse=True)
def reset_services() -> Iterator[None]:
    yield
    configure(None)


def words(issue: dict[str, Any]) -> list[tuple[str, str, bool]]:
    return [(t["term"], t["origin"], t["ticked"]) for t in issue["terms"]]


# --- words from the pack ---------------------------------------------------------------------------------------


async def test_an_issue_the_pack_covers_offers_the_pack_words_unticked(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None
) -> None:
    client = await client_for(world["expert"])
    issue = (await client.post(url(world, "focus/issues"), json={"text": WORDING})).json()
    assert words(issue)[: len(TOPIC_WORDS)] == [(w, "pack", False) for w in TOPIC_WORDS]
    assert {t["topic_key"] for t in issue["terms"] if t["origin"] == "pack"} >= {TOPIC["key"]}
    assert all(t["status"] == "suggested" for t in issue["terms"])  # not accepted until the expert ticks it
    assert issue["topic_covered"] is True
    uncovered = (await client.post(url(world, "focus/issues"), json={"text": UNCOVERED})).json()
    assert uncovered["terms"] == [] and uncovered["topic_covered"] is False


async def test_the_expert_adds_unticks_and_ticks_words(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    issue = add_focus_issue(admin, world["case"], origin="expert", text=UNCOVERED)
    base = url(world, f"focus/issues/{issue}/terms")
    added = await client.post(base, json={"term": "  weight   loss "})
    assert added.status_code == 201 and added.headers["etag"] == '"1"'
    term = added.json()
    assert (term["term"], term["origin"], term["status"], term["ticked"], term["topic_key"]) == (
        "weight loss",
        "expert",
        "accepted",
        True,
        None,
    )
    assert (await client.post(base, json={"term": "Weight Loss"})).status_code == 409  # the same word, any case
    for bad in ({"term": ""}, {"term": "  "}, {"term": "x" * 61}, {}, {"term": "ok", "origin": "pack"}):
        assert (await client.post(base, json=bad)).status_code == 422, bad

    path = url(world, f"focus/terms/{term['id']}")
    off = await client.patch(path, json={"ticked": False}, headers={"if-match": '"1"'})
    assert off.json()["status"] == "removed" and off.json()["ticked"] is False and off.headers["etag"] == '"2"'
    on = await client.patch(path, json={"ticked": True}, headers={"if-match": '"2"'})
    assert on.json()["status"] == "accepted" and on.json()["ticked"] is True
    same = await client.patch(path, json={"ticked": True}, headers={"if-match": '"3"'})
    assert same.status_code == 200 and same.json()["status"] == "accepted"  # already ticked: nothing changes
    assert (await client.patch(path, json={"ticked": True})).status_code == 428
    assert (await client.patch(path, json={"ticked": True}, headers={"if-match": '"1"'})).status_code == 412
    assert (await client.patch(path, json={}, headers={"if-match": '"3"'})).status_code == 422


async def test_a_word_the_expert_unticked_comes_back_when_they_add_it_again(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    issue = add_focus_issue(admin, world["case"], origin="expert", text=UNCOVERED)
    gone = add_focus_term(admin, world["case"], issue, "colonoscopy", origin="expert", status="removed")
    again = await client.post(url(world, f"focus/issues/{issue}/terms"), json={"term": "Colonoscopy"})
    assert again.status_code == 201
    assert (again.json()["id"], again.json()["status"]) == (str(gone), "accepted")


async def test_a_removed_issue_takes_no_new_words(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    issue = add_focus_issue(admin, world["case"], status="removed")
    assert (await client.post(url(world, f"focus/issues/{issue}/terms"), json={"term": "a word"})).status_code == 409
    missing = url(world, f"focus/issues/{uuid.uuid4()}/terms")
    assert (await client.post(missing, json={"term": "a word"})).status_code == 404


async def test_only_the_named_expert_changes_words(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    issue = add_focus_issue(admin, world["case"])
    term = add_focus_term(admin, world["case"], issue, "a word", origin="expert")
    for person, status in (("assistant", 403), ("viewer", 403), ("outsider", 404)):
        client = await client_for(world[person])
        added = await client.post(url(world, f"focus/issues/{issue}/terms"), json={"term": "another"})
        ticked = await client.patch(
            url(world, f"focus/terms/{term}"), json={"ticked": False}, headers={"if-match": '"1"'}
        )
        assert (added.status_code, ticked.status_code) == (status, status), person
    row = admin.execute("select status from app.focus_terms where id = %s", (term,)).fetchone()
    assert row == ("accepted",)


# --- words from the model (T-06c) ------------------------------------------------------------------------------


async def test_the_model_suggests_words_for_an_issue_the_pack_does_not_cover(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    ai_terms_on: None,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    admin: psycopg.Connection,
) -> None:
    bedrock = serve(
        storage,
        crypto,
        [
            response(
                {"terms": ["bowel symptoms", "Weight loss", "weight loss", "  ", "colonoscopy", "  rectal   bleeding "]}
            )
        ],
    )
    client = await client_for(world["expert"])
    issue = add_focus_issue(admin, world["case"], origin="expert", text=UNCOVERED)
    add_focus_term(admin, world["case"], issue, "weight loss", origin="expert")  # the issue already has it
    sent = await client.post(url(world, "focus/suggest-terms"), json={"issue_id": str(issue)})
    assert sent.status_code == 200
    out = sent.json()
    assert out["unavailable"] is False
    assert words(out["issue"]) == [
        ("weight loss", "expert", True),
        ("bowel symptoms", "ai", False),  # suggested, never ticked for the expert
        ("colonoscopy", "ai", False),
        ("rectal bleeding", "ai", False),
    ]
    assert [r.text for r in bedrock.requests] == [UNCOVERED]  # the issue's wording and nothing else
    assert len(bedrock.requests) == 1


async def test_what_the_model_sees_has_no_identifier(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    ai_terms_on: None,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    admin: psycopg.Connection,
) -> None:
    bedrock = serve(storage, crypto, [response({"terms": ["Ashworth clinic", "referral", "Margaret"]})])
    client = await client_for(world["expert"])
    assert (await client.post(url(world, "parties"), json={"role_key": PARTY_ROLE, "name": PARTY})).status_code == 201
    issue = add_focus_issue(admin, world["case"], origin="expert", text=f"Whether {PARTY} was referred in time")
    out = (await client.post(url(world, "focus/suggest-terms"), json={"issue_id": str(issue)})).json()
    assert "Ashworth" not in bedrock.requests[0].text and "Margaret" not in bedrock.requests[0].text
    assert [t["term"] for t in out["issue"]["terms"]] == ["referral"]  # a name the model echoes is dropped


async def test_the_pack_covers_the_issue_so_the_model_is_not_asked(
    client_for: ClientFor, world: dict[str, uuid.UUID], ai_terms_on: None, storage: CaseFileStorage, crypto: CaseCrypto
) -> None:
    bedrock = serve(storage, crypto, None)
    client = await client_for(world["expert"])
    issue = (await client.post(url(world, "focus/issues"), json={"text": WORDING})).json()
    refused = await client.post(url(world, "focus/suggest-terms"), json={"issue_id": issue["id"]})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "topic_covered"
    assert bedrock.requests == []


async def test_without_the_flag_there_is_no_suggestion(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    focus_on: None,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    admin: psycopg.Connection,
) -> None:
    bedrock = serve(storage, crypto, None)
    issue = add_focus_issue(admin, world["case"], origin="expert", text=UNCOVERED)
    client = await client_for(world["expert"])
    assert (await client.post(url(world, "focus/suggest-terms"), json={"issue_id": str(issue)})).status_code == 404
    assert bedrock.requests == []
    got = (await client.get(url(world, "focus"))).json()
    assert got["ai_terms_available"] is False


@pytest.mark.parametrize("failure", ["bad_answer", "no_model"])
async def test_when_the_model_cannot_answer_the_expert_keeps_the_pack_words_and_their_own(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    ai_terms_on: None,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    admin: psycopg.Connection,
    failure: str,
) -> None:
    serve(storage, crypto, [response({"terms": "not a list"})], model=failure != "no_model")
    client = await client_for(world["expert"])
    issue = add_focus_issue(admin, world["case"], origin="expert", text=UNCOVERED)
    add_focus_term(admin, world["case"], issue, "their own word", origin="expert")
    sent = await client.post(url(world, "focus/suggest-terms"), json={"issue_id": str(issue)})
    assert sent.status_code == 200
    out = sent.json()
    assert out["unavailable"] is True
    assert words(out["issue"]) == [("their own word", "expert", True)]
    rows = admin.execute("select count(*) from app.focus_terms where case_id = %s", (world["case"],)).fetchone()
    assert rows == (1,)


async def test_only_the_named_expert_asks_for_suggested_words(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    ai_terms_on: None,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    admin: psycopg.Connection,
) -> None:
    bedrock = serve(storage, crypto, None)
    issue = add_focus_issue(admin, world["case"], origin="expert", text=UNCOVERED)
    for person, status in (("assistant", 403), ("viewer", 403), ("outsider", 404)):
        client = await client_for(world[person])
        sent = await client.post(url(world, "focus/suggest-terms"), json={"issue_id": str(issue)})
        assert sent.status_code == status, person
    assert bedrock.requests == []


# --- every change to a word is recorded (the same audit trail issue changes have) ---------------------------------


def term_audits(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> list[str]:
    rows = admin.execute(
        "select target from app.audit_log where case_id = %s and action = 'focus.term_changed' order by seq",
        (world["case"],),
    ).fetchall()
    return [r[0] for r in rows]


async def test_adding_ticking_and_bringing_back_a_word_are_each_recorded(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    issue = add_focus_issue(admin, world["case"], origin="expert", text=UNCOVERED)
    gone = add_focus_term(admin, world["case"], issue, "colonoscopy", origin="expert", status="removed")
    base = url(world, f"focus/issues/{issue}/terms")
    added = (await client.post(base, json={"term": "weight loss"})).json()
    assert len(term_audits(admin, world)) == 1
    assert (await client.post(base, json={"term": "Weight Loss"})).status_code == 409  # refused: nothing changed
    path = url(world, f"focus/terms/{added['id']}")
    await client.patch(path, json={"ticked": False}, headers={"if-match": '"1"'})
    await client.patch(path, json={"ticked": False}, headers={"if-match": '"2"'})  # already unticked: no change
    await client.patch(path, json={"ticked": True}, headers={"if-match": '"2"'})
    assert (await client.post(base, json={"term": "Colonoscopy"})).status_code == 201  # a removed word returns
    audits = term_audits(admin, world)
    assert audits == [f"focus_term:{added['id']}"] * 3 + [f"focus_term:{gone}"]
    assert not [a for a in audits if "weight" in a.lower() or "colonoscopy" in a.lower()]  # ids only (rule 6)


async def test_a_stale_tick_is_refused_and_not_recorded(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    issue = add_focus_issue(admin, world["case"], origin="expert", text=UNCOVERED)
    term = add_focus_term(admin, world["case"], issue, "a word", origin="expert")
    path = url(world, f"focus/terms/{term}")
    assert (await client.patch(path, json={"ticked": False}, headers={"if-match": '"9"'})).status_code == 412
    assert term_audits(admin, world) == []


async def test_suggested_words_are_recorded_once_and_a_failed_ask_is_not(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    ai_terms_on: None,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    admin: psycopg.Connection,
) -> None:
    issue = add_focus_issue(admin, world["case"], origin="expert", text=UNCOVERED)
    client = await client_for(world["expert"])
    serve(storage, crypto, [response({"terms": ["bowel symptoms", "colonoscopy"]})])
    assert (await client.post(url(world, "focus/suggest-terms"), json={"issue_id": str(issue)})).status_code == 200
    assert term_audits(admin, world) == [f"focus_issue:{issue}"]  # one entry for the ask, no words in it
    serve(storage, crypto, [response({"terms": "not a list"})])
    assert (await client.post(url(world, "focus/suggest-terms"), json={"issue_id": str(issue)})).json()["unavailable"]
    assert len(term_audits(admin, world)) == 1


# --- T-06c carries the case's own pack wording, not words fixed in the template (rule 11) ---------------------------


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
async def test_the_related_words_request_carries_the_cases_pack_wording(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    ai_terms_on: None,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    admin: psycopg.Connection,
    seed: Any,
    combo: Combo,
) -> None:
    bedrock = ScriptedBedrock([response({"terms": ["a word"]})])
    configure(
        SetupServices(
            kit=AiKit(cell(), bedrock),
            ocr=None,
            storage=storage,
            crypto=crypto,
            packs=load_library(LAUNCH_ROOT, FIXTURE_ROOT),
        )
    )
    org = admin.execute("select organisation_id from app.cases where id = %s", (world["case"],)).fetchone()
    assert org is not None
    case = world["case"] if combo is LAUNCH else seed.case(org[0], world["expert"], status="active")
    issue = add_focus_issue(admin, case, origin="expert", text=UNCOVERED)
    client = await client_for(world["expert"])
    sent = await client.post(f"/v1/cases/{case}/focus/suggest-terms", json={"issue_id": str(issue)})
    assert sent.status_code == 200
    written = combo.raw("specialty", "focus_topics.yaml")["search_words"]
    assert dict(bedrock.requests[0].context["search_words"]) == {
        "records": written["records"],
        "kinds": written["kinds"],
    }


async def test_a_removed_issue_is_not_asked_about(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    ai_terms_on: None,
    storage: CaseFileStorage,
    crypto: CaseCrypto,
    admin: psycopg.Connection,
) -> None:
    """Like adding a word: an issue that has been removed is not worked on (409), and the model is not asked."""
    bedrock = serve(storage, crypto, [response({"terms": ["bowel symptoms"]})])
    client = await client_for(world["expert"])
    issue = add_focus_issue(admin, world["case"], origin="expert", text=UNCOVERED, status="removed")
    sent = await client.post(url(world, "focus/suggest-terms"), json={"issue_id": str(issue)})
    assert sent.status_code == 409
    assert bedrock.requests == []
    assert term_audits(admin, world) == []


async def test_a_word_that_is_too_long_is_said_to_be_too_long(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    """ROUGH-020: the limit goes back with the refusal, so the screen can say it; the word itself never does."""
    issue = add_focus_issue(admin, world["case"], origin="expert", text="Whether the follow-up was arranged")
    client = await client_for(world["expert"])
    path = url(world, f"focus/issues/{issue}/terms")
    refused = await client.post(path, json={"term": "x" * 400})
    assert refused.status_code == 422
    assert (refused.json()["error"]["code"], refused.json()["error"]["longest"]) == ("word_too_long", 60)
    assert "xxx" not in refused.text
    assert (await client.post(path, json={"term": "  " + "y" * 60 + " "})).status_code == 201  # as it is kept
    assert (await client.post(path, json={"term": "   "})).status_code == 422


async def test_the_schema_says_the_longest_word_so_the_typed_client_carries_it(app: Any) -> None:  # noqa: F811
    """The route answers a longer word itself (422 `word_too_long`, with the limit), and the schema still says it."""
    term = app.openapi()["components"]["schemas"]["NewTerm"]["properties"]["term"]
    assert term["maxLength"] == MAX_WORD_LENGTH and term["minLength"] == 1
