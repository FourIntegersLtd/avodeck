"""Screen 06b: the words collected in a spot check become the expert's own words (decisions 0039 and 0048).

`add_focus_words` is what setup gives the reader's "add these words" (`POST /focus/spot-check/apply-words`). Every
word goes on every issue that is not removed, ticked, as the expert's own; a word already there is not added twice, one
the expert had unticked is ticked again. All of them make one new confirmed version, with the period and searches of
that moment frozen in it, and one sort. Words, version and sort stand or fall together. The audit keeps ids only.
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.core.contracts.focus import SCORE_FOCUS, version_settings
from app.core.errors import ApiError
from app.features.setup.routes_focus import add_focus_words
from tests.http.test_setup_focus_confirm import arrange, confirm, focus_on, give_period  # noqa: F401
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    app,
    crypto,
    storage,
    url,
    world,
)
from tests.support.db import ClientFor, scope_for
from tests.support.focus import add_focus_issue

pytestmark = pytest.mark.anyio

World = dict[str, uuid.UUID]


async def add(api_db: Any, world: World, *words: str, who: str = "expert", **seen: str) -> int:
    async with api_db.request(scope_for(world[who])) as conn:
        return await add_focus_words(conn, world["case"], world[who], words, **seen)


def rows(admin: psycopg.Connection, sql: str, *args: object) -> list[tuple[Any, ...]]:
    return admin.execute(sql, args).fetchall()


def versions(admin: psycopg.Connection, world: World) -> list[tuple[Any, ...]]:
    return rows(
        admin,
        "select version, snapshot, confirmed_by from app.focus_versions where case_id = %s order by version",
        world["case"],
    )


def sorts(admin: psycopg.Connection, world: World) -> int:
    return len(rows(admin, "select 1 from app.jobs where case_id = %s and kind = %s", world["case"], SCORE_FOCUS))


async def test_several_words_make_one_version_and_one_sort(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    ids = arrange(admin, world)
    client = await client_for(world["expert"])
    assert (await confirm(client, world)).json()["version"] == 1
    admin.execute("update app.jobs set status = 'running' where case_id = %s", (world["case"],))
    admin.execute("update app.jobs set status = 'done' where case_id = %s", (world["case"],))
    before = sorts(admin, world)

    assert await add(api_db, world, "ferritin", "iron  studies", "FERRITIN", "  ") == 2
    kept = versions(admin, world)
    assert [v[0] for v in kept] == [1, 2] and kept[1][2] == world["expert"]
    assert sorts(admin, world) == before + 1
    added = rows(
        admin,
        "select issue_id, term, origin, status from app.focus_terms where case_id = %s"
        " and lower(term) in ('ferritin', 'iron studies')",
        world["case"],
    )
    live = (ids["letter"], ids["own"])  # never the issue the expert removed
    assert set(added) == {(i, w, "expert", "accepted") for i in live for w in ("ferritin", "iron studies")}
    assert len(added) == 4
    was, now = ([t["term"] for t in v[1]["terms"]] for v in kept)
    assert sorted(now) == sorted([*was, "ferritin", "ferritin", "iron studies", "iron studies"])
    async with api_db.request(scope_for(world["expert"])) as conn:
        settings = await version_settings(conn, world["case"])
    assert settings is not None and settings.period is not None and settings.period.source == "expert"
    assert (await client.get(url(world, "focus"))).json()["pending_changes"] is False


async def test_the_audit_names_rows_and_never_the_words(
    world: World, focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    arrange(admin, world)
    await add(api_db, world, "ferritin")
    kept = rows(admin, "select a.action, a.target, a::text from app.audit_log a where case_id = %s", world["case"])
    terms = rows(admin, "select id from app.focus_terms where case_id = %s and term = 'ferritin'", world["case"])
    changed = {t for action, t, _ in kept if action == "focus.term_changed"}
    assert changed == {f"focus_term:{i}" for (i,) in terms}
    assert [t for action, t, _ in kept if action == "focus.confirmed"] == [f"focus_version:{world['case']}:1"]
    assert not any("ferritin" in whole for *_, whole in kept)


async def test_a_word_already_there_is_not_added_twice_and_an_unticked_one_is_ticked_again(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    ids = arrange(admin, world)
    await add(api_db, world, "Fever", "rigors", "colonoscopy")
    on_letter: dict[Any, Any] = dict(
        rows(admin, "select lower(term), status from app.focus_terms where issue_id = %s", ids["letter"])
    )
    assert [on_letter[w] for w in ("fever", "rigors", "colonoscopy")] == ["accepted"] * 3
    origins = rows(admin, "select origin from app.focus_terms where issue_id = %s and term = 'fever'", ids["letter"])
    assert origins == [("pack",)]  # the pack's word stays the pack's

    before = sorts(admin, world)
    assert await add(api_db, world, "fever") == 1  # nothing new to record: the same version, no second sort
    assert len(versions(admin, world)) == 1 and sorts(admin, world) == before


async def test_with_what_the_expert_was_shown_a_change_since_is_refused_and_no_word_is_kept(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    """R10-13: these words confirm every other change waiting too, so what the expert was shown is checked first."""
    arrange(admin, world)
    client = await client_for(world["expert"])
    shown = (await client.get(url(world, "focus"))).json()["fingerprint"]
    add_focus_issue(admin, world["case"], number=9, text="Whether the late issue was seen")
    with pytest.raises(ApiError) as refused:
        await add(api_db, world, "ferritin", seen=shown)
    assert (refused.value.code, refused.value.status) == ("focus_changed", 409)
    assert versions(admin, world) == [] and sorts(admin, world) == 0
    assert rows(admin, "select 1 from app.focus_terms where case_id = %s and term = 'ferritin'", world["case"]) == []
    latest = (await client.get(url(world, "focus"))).json()["fingerprint"]
    assert await add(api_db, world, "ferritin", seen=latest) == 1


async def test_with_what_the_expert_was_shown_the_words_we_unticked_are_no_longer_counted(
    client_for: ClientFor, world: World, focus_on: None, admin: psycopg.Connection, api_db: Any
) -> None:
    ids = arrange(admin, world)
    admin.execute(
        "update app.focus_terms set status = 'removed', unticked_for_you = true where id = %s", (ids["pack"],)
    )
    client = await client_for(world["expert"])
    await add(api_db, world, "ferritin")  # without it they were shown nothing, so the words are still counted
    now = (await client.get(url(world, "focus"))).json()
    assert now["unticked_for_you"] == 1
    await add(api_db, world, "pallor", seen=now["fingerprint"])
    assert (await client.get(url(world, "focus"))).json()["unticked_for_you"] == 0


@pytest.mark.parametrize("missing", ["period", "issue"])
async def test_with_no_period_or_no_issue_nothing_is_kept(
    world: World, focus_on: None, admin: psycopg.Connection, api_db: Any, missing: str
) -> None:
    if missing == "period":
        add_focus_issue(admin, world["case"])
    else:
        give_period(admin, world)
    with pytest.raises(ApiError) as refused:
        await add(api_db, world, "ferritin")
    assert (refused.value.code, refused.value.status) == (
        ("invalid", 422) if missing == "period" else ("no_issues", 409)
    )
    assert versions(admin, world) == [] and sorts(admin, world) == 0
    assert rows(admin, "select 1 from app.focus_terms where case_id = %s", world["case"]) == []


@pytest.mark.parametrize("who", ["assistant", "viewer", "outsider"])
async def test_the_database_refuses_anyone_but_the_named_expert(
    world: World, focus_on: None, admin: psycopg.Connection, api_db: Any, who: str
) -> None:
    arrange(admin, world)
    with pytest.raises((ApiError, psycopg.errors.InsufficientPrivilege)):
        await add(api_db, world, "ferritin", who=who)
    assert versions(admin, world) == [] and sorts(admin, world) == 0
    assert rows(admin, "select 1 from app.focus_terms where case_id = %s and term = 'ferritin'", world["case"]) == []
