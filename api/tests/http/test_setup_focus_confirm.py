"""Screen 06b: confirming the issues in play (decision 0039, flag `focus_filter`).

`POST /cases/{id}/focus/confirm` records a numbered focus version from the issues that are not removed and the
words that are ticked, then queues the scoring of the records against it (`score_focus`, owned by the pipeline
slice; the queue is a no-op until that slice registers it). A suggested issue is confirmed with it; a word
the pack or the model suggested is used only if the expert ticked it: confirming ticks nothing (audit row FR-02).
Confirming the same thing again changes nothing. Only the named expert confirms (`question.confirm`, no step-up); a
confirmed version is never edited, so a later change is a new version (state-machines.md).
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from app.core.contracts.focus import SCORE_FOCUS, accepted_terms, current_focus_version
from app.features.setup import routes_focus
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    app,
    crypto,
    storage,
    url,
    world,
)
from tests.support.db import ClientFor
from tests.support.focus import add_focus_issue, add_focus_term

pytestmark = pytest.mark.anyio


@pytest.fixture
def focus_on(seed: Any, world: dict[str, uuid.UUID]) -> Iterator[None]:
    seed.flag("focus_filter", "person", world["expert"])
    yield


async def confirm(client: Any, world: dict[str, uuid.UUID]) -> Any:
    """Confirm what the screen shows now: its fingerprint goes back as `seen`, which every confirm must carry."""
    shown = (await client.get(url(world, "focus"))).json()  # someone refused the page is refused the confirm too
    seen = {"seen": shown.get("fingerprint", "0" * 64)}
    done = await client.post(url(world, "focus/confirm"), json=seen)
    if done.status_code == 409 and done.json()["error"]["code"] == "no_words":  # warned, as the expert is, and goes on
        done = await client.post(url(world, "focus/confirm"), json={**seen, "without_words": True})
    return done


def give_period(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> None:
    """The days the expert reads in full, already set: a confirm needs them (decision 0048)."""
    admin.execute(
        "insert into app.focus_settings (case_id, period_start, period_end)"
        " values (%s, current_date - 730, current_date - 30)",
        (world["case"],),
    )


def arrange(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> dict[str, uuid.UUID]:
    """The period, a letter issue left suggested, an issue of the expert's own, one removed issue, and words of
    each kind."""
    case = world["case"]
    give_period(admin, world)
    letter = add_focus_issue(admin, case, number=1, text="She alleges that the diagnosis was delayed.")
    own = add_focus_issue(admin, case, number=2, origin="expert", text="Whether the follow-up was arranged")
    gone = add_focus_issue(admin, case, number=3, status="removed", text="Whether the notes were complete")
    return {
        "letter": letter,
        "own": own,
        "gone": gone,
        "pack": add_focus_term(admin, case, letter, "fever", origin="pack", topic="sepsis", status="accepted"),
        "pack_waiting": add_focus_term(
            admin, case, letter, "shivering", origin="pack", topic="sepsis", status="suggested"
        ),
        "ai_ticked": add_focus_term(admin, case, letter, "bowel symptoms", origin="ai", status="accepted"),
        "ai_unticked": add_focus_term(admin, case, letter, "colonoscopy", origin="ai", status="suggested"),
        "expert": add_focus_term(admin, case, own, "review letter", origin="expert"),
        "removed_issue_word": add_focus_term(admin, case, gone, "notes", origin="expert"),
        "unticked_pack": add_focus_term(admin, case, letter, "rigors", origin="pack", topic="sepsis", status="removed"),
    }


async def test_confirming_records_a_version_of_the_issues_and_ticked_words(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    rows = arrange(admin, world)
    client = await client_for(world["expert"])  # no step-up: this is not a risky action
    done = await confirm(client, world)
    assert done.status_code == 200
    out = done.json()
    assert (out["version"], out["issues"], out["words"], out["changed"]) == (1, 2, 3, True)
    assert out["scoring_queued"] is True  # the pipeline slice registers the `score_focus` kind
    status: dict[Any, Any] = dict(
        admin.execute("select id, status from app.focus_issues where case_id = %s", (world["case"],)).fetchall()
    )
    assert (status[rows["letter"]], status[rows["own"]], status[rows["gone"]]) == ("confirmed", "confirmed", "removed")
    terms: dict[Any, Any] = dict(
        admin.execute("select id, status from app.focus_terms where case_id = %s", (world["case"],)).fetchall()
    )
    assert terms[rows["pack"]] == "accepted" and terms[rows["ai_ticked"]] == "accepted"
    assert terms[rows["pack_waiting"]] == "suggested"  # nobody ticked it, so confirming does not
    assert terms[rows["ai_unticked"]] == "suggested" and terms[rows["unticked_pack"]] == "removed"
    version = admin.execute(
        "select version, snapshot, confirmed_by from app.focus_versions where case_id = %s", (world["case"],)
    ).fetchone()
    assert version is not None and version[0] == 1 and version[2] == world["expert"]
    snap = version[1]
    assert [i["number"] for i in snap["issues"]] == [1, 2]
    assert snap["issues"][0]["text"] == "She alleges that the diagnosis was delayed."
    assert sorted(t["term"] for t in snap["terms"]) == ["bowel symptoms", "fever", "review letter"]
    assert {t["term"]: t["pack_topic_key"] for t in snap["terms"]}["fever"] == "sepsis"
    audit = admin.execute(
        "select count(*) from app.audit_log where case_id = %s and action = 'focus.confirmed'", (world["case"],)
    ).fetchone()
    assert audit == (1,)


async def test_the_confirmed_focus_is_what_the_other_slices_read(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    from tests.support.db import scope_for

    arrange(admin, world)
    client = await client_for(world["expert"])
    await confirm(client, world)
    async with api_db.request(scope_for(world["expert"])) as conn:
        current = await current_focus_version(conn, world["case"])
        found = await accepted_terms(conn, world["case"])
    assert current is not None and current.version == 1
    by_term = {t.term: t for t in found}
    assert set(by_term) == {"bowel symptoms", "fever", "review letter"}
    assert by_term["fever"].topic_key == "sepsis" and by_term["review letter"].topic_key is None
    shown = (await client.get(url(world, "focus"))).json()
    assert shown["version"] == 1


async def test_confirming_again_changes_nothing_and_a_change_makes_a_new_version(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    rows = arrange(admin, world)
    client = await client_for(world["expert"])
    first = (await confirm(client, world)).json()
    again = (await confirm(client, world)).json()
    assert (again["version"], again["changed"], again["scoring_queued"]) == (1, False, False)
    count = admin.execute("select count(*) from app.focus_versions where case_id = %s", (world["case"],)).fetchone()
    assert count == (1,) and first["version"] == 1
    off = await client.patch(
        url(world, f"focus/terms/{rows['pack']}"), json={"ticked": False}, headers={"if-match": '"2"'}
    )
    assert off.status_code == 200
    third = (await confirm(client, world)).json()
    assert (third["version"], third["changed"], third["words"]) == (2, True, 2)
    versions = admin.execute(
        "select version from app.focus_versions where case_id = %s order by version", (world["case"],)
    ).fetchall()
    assert versions == [(1,), (2,)]  # the first version is kept as it was
    first_snapshot = admin.execute(
        "select snapshot from app.focus_versions where case_id = %s and version = 1", (world["case"],)
    ).fetchone()
    assert first_snapshot is not None and len(first_snapshot[0]["terms"]) == 3


async def test_confirming_queues_the_scoring_when_the_pipeline_has_registered_it(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    focus_on: None,
    admin: psycopg.Connection,
) -> None:
    arrange(admin, world)
    client = await client_for(world["expert"])
    out = (await confirm(client, world)).json()
    assert out["scoring_queued"] is True
    queued = admin.execute(
        "select count(*) from app.jobs where case_id = %s and kind = %s", (world["case"], SCORE_FOCUS)
    ).fetchone()
    assert queued == (1,)
    again = (await confirm(client, world)).json()
    assert again["scoring_queued"] is False  # nothing changed, so nothing to score again
    assert admin.execute("select count(*) from app.jobs where case_id = %s", (world["case"],)).fetchone() == (1,)


async def test_there_is_nothing_to_confirm_without_an_issue(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    client = await client_for(world["expert"])
    refused = await confirm(client, world)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "no_issues"
    add_focus_issue(admin, world["case"], status="removed")
    assert (await confirm(client, world)).json()["error"]["code"] == "no_issues"
    assert admin.execute("select count(*) from app.focus_versions where case_id = %s", (world["case"],)).fetchone() == (
        0,
    )


async def test_only_the_named_expert_confirms(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    arrange(admin, world)
    for person, status in (("assistant", 403), ("viewer", 403), ("outsider", 404)):
        client = await client_for(world[person])
        assert (await confirm(client, world)).status_code == status, person
    assert admin.execute("select count(*) from app.focus_versions where case_id = %s", (world["case"],)).fetchone() == (
        0,
    )


async def test_confirms_at_the_same_moment_record_one_version_and_none_fails(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    focus_on: None,
    admin: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two confirms (a double tap, or two tabs) both read 'no version yet'; the second must not fail with a server
    error when the first wins. It is told nothing changed."""
    give_period(admin, world)
    add_focus_issue(admin, world["case"], origin="expert", text="Whether the follow-up was arranged")
    real = routes_focus._snapshot

    async def slow(*args: Any, **kwargs: Any) -> dict[str, Any]:
        await asyncio.sleep(0.2)  # every request is past its first read before any of them records its version
        return await real(*args, **kwargs)

    client = await client_for(world["expert"])
    seen = {"seen": (await client.get(url(world, "focus"))).json()["fingerprint"], "without_words": True}
    monkeypatch.setattr(routes_focus, "_snapshot", slow)
    done = await asyncio.gather(*(client.post(url(world, "focus/confirm"), json=seen) for _ in range(4)))
    assert [d.status_code for d in done] == [200, 200, 200, 200]
    assert sorted(d.json()["changed"] for d in done) == [False, False, False, True]
    assert {d.json()["version"] for d in done} == {1}
    versions = admin.execute("select count(*) from app.focus_versions where case_id = %s", (world["case"],)).fetchone()
    assert versions == (1,)


async def test_an_issue_with_no_ticked_word_is_confirmed_only_after_a_warning(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    """WRONG-015: nothing is searched for such an issue, so the server says which it is and records nothing until the
    expert says to go on."""
    rows = arrange(admin, world)
    bare = add_focus_issue(admin, world["case"], number=4, text="Whether the advice was adequate")
    add_focus_term(admin, world["case"], bare, "colic", origin="ai", status="suggested")  # offered, not ticked
    client = await client_for(world["expert"])
    seen = (await client.get(url(world, "focus"))).json()["fingerprint"]

    refused = await client.post(url(world, "focus/confirm"), json={"seen": seen})
    assert refused.status_code == 409, refused.text
    assert (refused.json()["error"]["code"], refused.json()["error"]["issues"]) == ("no_words", [4])
    left = admin.execute(
        "select (select count(*) from app.focus_versions where case_id = %s),"
        " (select status from app.focus_issues where id = %s), (select status from app.focus_issues where id = %s)",
        (world["case"], rows["letter"], bare),
    ).fetchone()
    assert left == (0, "suggested", "suggested")  # nothing was confirmed on the way

    done = await client.post(url(world, "focus/confirm"), json={"seen": seen, "without_words": True})
    assert done.status_code == 200, done.text
    assert (done.json()["issues"], done.json()["words"]) == (3, 3)
    # confirming the same again records nothing, so there is nothing to warn of
    now = (await client.get(url(world, "focus"))).json()["fingerprint"]
    again = await client.post(url(world, "focus/confirm"), json={"seen": now})
    assert again.status_code == 200 and again.json()["changed"] is False


async def test_no_warning_when_every_issue_has_a_word_or_every_issue_is_taken_out(
    client_for: ClientFor, world: dict[str, uuid.UUID], focus_on: None, admin: psycopg.Connection
) -> None:
    arrange(admin, world)  # the removed issue's word does not matter
    client = await client_for(world["expert"])
    for issues in (2, 0):
        seen = (await client.get(url(world, "focus"))).json()["fingerprint"]
        done = await client.post(url(world, "focus/confirm"), json={"seen": seen})
        assert done.status_code == 200, done.text
        assert done.json()["issues"] == issues
        admin.execute("update app.focus_issues set status = 'removed' where case_id = %s", (world["case"],))
