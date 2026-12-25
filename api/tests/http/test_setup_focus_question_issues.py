"""Screen 06 and 06b: each question the expert confirms also becomes a suggested issue (decision 0039, amended).

While focused review is on for the case, a confirmed question is also offered as an issue in play, beside the ones
the letter pass (T-06b) found. No new model call is made: the issue is the question's own wording and, for a letter
question, its own letter words (rules 1 and 2). A question the expert reworded, or added by hand, has no letter span,
so its issue is the expert's own wording (`origin 'expert'`, which the table starts confirmed). The expert still
confirms, edits or removes each issue. An issue is never made twice for one span, in either order; an issue the
expert removed stays removed; nothing already made is deleted when a question changes. Questions confirmed while it
was off are seeded when it is switched on. Nothing from the letter is printed (rule 6).
"""

# ruff: noqa: F811  (the shared fixtures are imported from the questions tests)

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import RecordedBedrock
from app.core.db import Database
from app.core.packs import load_library
from app.features.setup.focus import pack_terms, seed_issues_from_questions
from tests.http.test_setup_focus_choice_routes import choice, finish_jobs, jobs
from tests.http.test_setup_focus_confirm import confirm as confirm_issues
from tests.http.test_setup_focus_confirm import give_period
from tests.http.test_setup_focus_issues import ISSUES
from tests.http.test_setup_questions_routes import (  # noqa: F401  (fixtures and helpers)
    PARTY,
    PARTY_ROLE,
    add_letter,
    app,
    confirm_each,
    crypto,
    model,
    read_letter,
    run_job,
    storage,
    url,
    worker_db,
    world,
)
from tests.support.db import ClientFor, scope_for
from tests.support.packs import FIXTURE, FIXTURE_ROOT, LAUNCH, LAUNCH_ROOT

pytestmark = pytest.mark.anyio


@pytest.fixture
def flag_on(seed: Any, world: dict[str, uuid.UUID]) -> Iterator[None]:
    seed.flag("focus_filter", "person", world["expert"])
    yield


def rows(admin: psycopg.Connection, world: dict[str, uuid.UUID]) -> list[tuple[Any, ...]]:
    return admin.execute(
        "select number, text_verbatim, origin, status, source_word_ids from app.focus_issues"
        " where case_id = %s order by number",
        (world["case"],),
    ).fetchall()


async def confirm(client: Any, world: dict[str, uuid.UUID], q: dict[str, Any]) -> dict[str, Any]:
    done = await client.patch(
        url(world, f"questions/{q['id']}"), json={"confirm": True}, headers={"if-match": f'"{q["version"]}"'}
    )
    assert done.status_code == 200, done.text
    return dict(done.json())


async def reword(client: Any, world: dict[str, uuid.UUID], q: dict[str, Any], text: str) -> dict[str, Any]:
    done = await client.patch(
        url(world, f"questions/{q['id']}"), json={"text": text}, headers={"if-match": f'"{q["version"]}"'}
    )
    assert done.status_code == 200, done.text
    return dict(done.json())


def by_number(got: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {q["number"]: q for q in got["questions"]}


# --- confirming a question ------------------------------------------------------------------------------------


async def test_a_confirmed_question_becomes_a_suggested_issue_in_its_own_words_and_costs_no_model_call(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    assert len(rows(admin, world)) == 2  # the letter pass found two
    asked = len(model.requests)
    q = by_number(got)[1]
    await confirm(client, world, q)
    made = rows(admin, world)
    assert len(made) == 3
    assert made[2][:4] == (3, q["text_verbatim"], "letter", "suggested")
    assert made[2][4] == q["source_word_ids"]  # the question's own letter words, so the page and words show
    assert len(model.requests) == asked
    shown = (await client.get(url(world, "focus"))).json()["issues"]
    assert [i["text_verbatim"] for i in shown][-1] == q["text_verbatim"] and shown[-1]["page"] == 1


async def test_a_question_the_letter_pass_already_gave_as_an_issue_adds_no_second_one(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    third = by_number(got)[3]
    assert third["text_verbatim"] == ISSUES[1]
    before = rows(admin, world)
    await confirm(client, world, third)
    assert rows(admin, world) == before


async def test_the_same_words_with_other_spacing_or_the_same_letter_span_are_one_issue(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    first, second = by_number(got)[1], by_number(got)[2]
    insert = (
        "insert into app.focus_issues (case_id, number, text_verbatim, source_word_ids, origin, status)"
        " values (%s, %s, %s, %s, 'letter', 'suggested')"
    )
    spaced = "  ".join(first["text_verbatim"].upper().split(" "))  # same words, case and spacing differ
    admin.execute(insert, (world["case"], 3, spaced, ["zz1"]))
    admin.execute(insert, (world["case"], 4, "Some other wording of the same place", second["source_word_ids"]))
    before = rows(admin, world)
    await confirm(client, world, first)
    await confirm(client, world, second)
    assert rows(admin, world) == before


async def test_a_reworded_question_gives_the_experts_own_wording_as_their_issue_with_the_packs_words(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    topic = LAUNCH.raw("specialty", "focus_topics.yaml")["topics"][0]
    text = f"Whether the {topic['triggers'][0]} was recognised"
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    await reword(client, world, by_number(got)[1], text)
    made = rows(admin, world)
    assert len(made) == 3
    assert made[2][:4] == (3, text, "expert", "confirmed") and made[2][4] == []  # the table starts these confirmed
    issue = admin.execute(
        "select id from app.focus_issues where case_id = %s and number = 3", (world["case"],)
    ).fetchone()
    assert issue is not None
    terms = admin.execute(
        "select term, status from app.focus_terms where issue_id = %s and origin = 'pack'",
        (issue[0],),
    ).fetchall()
    pack = load_library(LAUNCH_ROOT, FIXTURE_ROOT).combine(*LAUNCH.codes)
    assert terms and {t[0] for t in terms} == {w for _, w in pack_terms(pack, text)}
    # the words are offered, not yet in play: suggested until the expert ticks them
    assert {t[1] for t in terms} == {"suggested"}
    assert admin.execute("select count(*) from app.focus_versions where case_id = %s", (world["case"],)).fetchone() == (
        0,
    )  # so nothing is sorted by them before a version is confirmed


async def test_confirming_does_not_tick_the_packs_words_of_a_seeded_expert_issue(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    topic = LAUNCH.raw("specialty", "focus_topics.yaml")["topics"][0]
    text = f"Whether the {topic['triggers'][0]} was recognised"
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    await reword(client, world, by_number(got)[1], text)
    issue = admin.execute(
        "select id from app.focus_issues where case_id = %s and number = 3", (world["case"],)
    ).fetchone()
    assert issue is not None
    words = {
        r[0]
        for r in admin.execute(
            "select term from app.focus_terms where issue_id = %s and origin = 'pack'", (issue[0],)
        ).fetchall()
    }
    assert words
    give_period(admin, world)
    done = await confirm_issues(client, world)
    assert done.status_code == 200 and done.json()["version"] == 1
    after = admin.execute(
        "select term, status from app.focus_terms where issue_id = %s and origin = 'pack'", (issue[0],)
    ).fetchall()
    assert {t[0] for t in after} == words and {t[1] for t in after} == {"suggested"}
    snapshot = admin.execute("select snapshot from app.focus_versions where case_id = %s", (world["case"],)).fetchone()
    assert snapshot is not None and snapshot[0]["terms"] == []


async def test_a_question_the_expert_added_gives_an_expert_issue_once_it_is_confirmed(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    body = {
        "text": "Did the practice review the results in time?",
        "para_ref": "5(a)",
        "kind": got["questions"][0]["kind"],
    }
    added = (await client.post(url(world, "questions"), json=body)).json()
    assert len(rows(admin, world)) == 2  # not until it is confirmed
    await confirm(client, world, added)
    made = rows(admin, world)
    assert len(made) == 3 and made[2][:4] == (3, body["text"], "expert", "confirmed") and made[2][4] == []


async def test_confirm_all_leaves_one_issue_for_each_question_and_makes_none_twice(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    await confirm_each(client, world, got)
    # four questions: the third is already an issue, so the two from the letter pass and three more, one each
    assert len(rows(admin, world)) == 5
    assert (await client.post(url(world, "questions/confirm-all"))).status_code == 200
    assert len(rows(admin, world)) == 5
    texts = [r[1] for r in rows(admin, world)]
    assert len(set(texts)) == 5


async def test_an_issue_the_expert_removed_stays_removed_when_the_case_is_switched_off_and_on(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    await confirm(client, world, by_number(got)[1])
    issue = next(i for i in (await client.get(url(world, "focus"))).json()["issues"] if i["number"] == 3)
    gone = await client.patch(
        url(world, f"focus/issues/{issue['id']}"), json={"remove": True}, headers={"if-match": f'"{issue["version"]}"'}
    )
    assert gone.status_code == 200
    await client.put(choice(world), json={"enabled": False})
    await client.put(choice(world), json={"enabled": True})
    await confirm_each(client, world, (await client.get(url(world, "questions"))).json())
    assert (await client.post(url(world, "questions/confirm-all"))).status_code == 200
    kept = [r for r in rows(admin, world) if r[1] == by_number(got)[1]["text_verbatim"]]
    assert len(kept) == 1 and kept[0][3] == "removed"
    assert len(rows(admin, world)) == 5  # and nothing else was made twice


async def test_nothing_made_is_deleted_when_the_case_is_switched_off(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    await confirm(client, world, by_number(got)[1])
    before = rows(admin, world)
    await client.put(choice(world), json={"enabled": False})
    await confirm(client, world, by_number((await client.get(url(world, "questions"))).json())[2])  # off: no issue
    assert rows(admin, world) == before


# --- only while focused review is on, and when it is switched on later ---------------------------------------


async def test_with_focused_review_off_a_confirmed_question_makes_no_issue(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    admin: psycopg.Connection,
) -> None:
    """No staff flag: the screens and routes for issues do not exist for this expert."""
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    await confirm_each(client, world, got)
    assert rows(admin, world) == []


async def test_questions_confirmed_before_it_was_switched_on_are_made_issues_then_and_the_letter_pass_adds_no_copy(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    admin.execute("update app.focus_case_choices set enabled = false where case_id = %s", (world["case"],))
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    finish_jobs(admin, world)
    await confirm(client, world, by_number(got)[1])
    await confirm(client, world, by_number(got)[3])
    assert rows(admin, world) == []

    assert (await client.put(choice(world), json={"enabled": True})).json()["on"] is True
    seeded = rows(admin, world)
    assert [(r[0], r[1], r[2], r[3]) for r in seeded] == [
        (1, by_number(got)[1]["text_verbatim"], "letter", "suggested"),
        (2, by_number(got)[3]["text_verbatim"], "letter", "suggested"),
    ]
    await run_job(worker_db, world, str(jobs(admin, world)[-1][0]))  # the issues the letter pass still owes
    texts = [r[1] for r in rows(admin, world)]
    assert texts == [by_number(got)[1]["text_verbatim"], ISSUES[1], ISSUES[0]]  # the third question is not asked twice
    await client.put(choice(world), json={"enabled": False})
    await client.put(choice(world), json={"enabled": True})
    assert [r[1] for r in rows(admin, world)] == texts  # and switching again makes nothing new


async def test_a_reworded_question_seeded_on_switching_on_stops_the_letter_pass_adding_the_same_span(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    admin.execute("update app.focus_case_choices set enabled = false where case_id = %s", (world["case"],))
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    finish_jobs(admin, world)
    await reword(client, world, by_number(got)[3], "Was the urgent referral made in time?")
    await client.put(choice(world), json={"enabled": True})
    assert [(r[1], r[2], r[3]) for r in rows(admin, world)] == [
        ("Was the urgent referral made in time?", "expert", "confirmed")
    ]
    await run_job(worker_db, world, str(jobs(admin, world)[-1][0]))
    assert [r[1] for r in rows(admin, world)] == ["Was the urgent referral made in time?", ISSUES[0]]


# --- on without the switch ever being pressed (WRONG-009) -------------------------------------------------------


def on_with_no_seeding(admin: psycopg.Connection, world: dict[str, uuid.UUID], enabled: bool) -> None:
    """The case's row as it stands when nothing pressed the case's own switch, so none of its steps ran."""
    admin.execute(
        "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, %s, %s)"
        " on conflict (case_id) do update set enabled = excluded.enabled",
        (world["case"], enabled, world["expert"]),
    )


async def test_issues_still_to_find_are_said_and_found_when_the_expert_asks(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    on_with_no_seeding(admin, world, False)
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    finish_jobs(admin, world)
    await confirm(client, world, by_number(got)[1])
    await confirm(client, world, by_number(got)[3])
    on_with_no_seeding(admin, world, True)

    shown = (await client.get(url(world, "focus"))).json()
    assert (shown["issues"], shown["reading"], shown["issues_to_find"]) == ([], False, True)
    before = len(jobs(admin, world))
    found = await client.post(url(world, "focus/find-issues"))
    assert found.status_code == 200, found.text
    assert found.json() == {"found": 2, "reading": True}
    shown = (await client.get(url(world, "focus"))).json()
    assert [i["text_verbatim"] for i in shown["issues"]] == [by_number(got)[n]["text_verbatim"] for n in (1, 3)]
    assert (shown["reading"], shown["issues_to_find"]) == (True, False)  # the letter's own issues are on their way
    again = await client.post(url(world, "focus/find-issues"))  # a double tap makes nothing twice
    assert again.json() == {"found": 0, "reading": True}
    assert len(jobs(admin, world)) == before + 1

    letter_pass = jobs(admin, world)[-1][0]
    await run_job(worker_db, world, str(letter_pass))
    for status in ("running", "done"):
        admin.execute("update app.jobs set status = %s where id = %s", (status, letter_pass))
    shown = (await client.get(url(world, "focus"))).json()
    assert len(shown["issues"]) == 3 and (shown["reading"], shown["issues_to_find"]) == (False, False)
    assert (await client.post(url(world, "focus/find-issues"))).json() == {"found": 0, "reading": False}
    changed = admin.execute(
        "select count(*) from app.audit_log where case_id = %s and action = 'focus.choice_changed'", (world["case"],)
    ).fetchone()
    assert changed == (0,)  # nobody changed the switch, and nothing says they did


async def test_a_letter_that_waits_for_a_name_is_not_said_to_be_being_read(
    client_for: ClientFor, world: dict[str, uuid.UUID], flag_on: None, admin: psycopg.Connection
) -> None:
    """Nothing reads a letter before the person it is about is named, so "still reading" would stand for ever."""
    on_with_no_seeding(admin, world, True)
    client = await client_for(world["expert"])
    await add_letter(client, world)
    assert (await client.get(url(world, "focus"))).json()["reading"] is True
    admin.execute("delete from app.case_subject_identity where case_id = %s", (world["case"],))
    shown = (await client.get(url(world, "focus"))).json()
    assert (shown["reading"], shown["issues_to_find"]) == (False, False)
    assert (await client.get(url(world, "questions"))).json()["warnings"] == ["setup.questions.warning.needs_name"]


async def test_after_the_letter_pass_failed_the_way_on_is_to_read_the_letter_again(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    on_with_no_seeding(admin, world, False)
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    finish_jobs(admin, world)
    on_with_no_seeding(admin, world, True)
    assert (await client.get(url(world, "focus"))).json()["letter_failed"] is False
    assert (await client.post(url(world, "focus/find-issues"))).json()["reading"] is True
    looked = admin.execute(
        "select count(*) from app.audit_log where case_id = %s and action = 'focus.issues_looked_for'",
        (world["case"],),
    ).fetchone()
    assert looked == (1,)
    letter_pass = jobs(admin, world)[-1][0]
    for status in ("running", "failed"):
        admin.execute("update app.jobs set status = %s where id = %s", (status, letter_pass))
    shown = (await client.get(url(world, "focus"))).json()
    assert (shown["issues"], shown["reading"], shown["issues_to_find"]) == ([], False, False)
    assert shown["letter_failed"] is True
    assert (await client.get(url(world, "questions"))).json()["read_failed"] is True  # where "Read it again" is
    await confirm(client, world, by_number(got)[1])  # its issue is there, and the letter's own are still missing
    shown = (await client.get(url(world, "focus"))).json()
    assert (len(shown["issues"]), shown["letter_failed"]) == (1, True)


async def test_only_the_named_expert_asks_for_the_issues_and_only_while_it_is_on(
    client_for: ClientFor, world: dict[str, uuid.UUID], flag_on: None, admin: psycopg.Connection
) -> None:
    on_with_no_seeding(admin, world, True)
    path = url(world, "focus/find-issues")
    assert (await (await client_for(None)).post(path)).status_code == 401
    for person in ("assistant", "viewer"):
        assert (await (await client_for(world[person])).post(path)).status_code == 403, person
    assert (await (await client_for(world["outsider"])).post(path)).status_code == 404
    client = await client_for(world["expert"])
    assert (await client.post(path)).json() == {"found": 0, "reading": False}  # no letter and no question yet
    on_with_no_seeding(admin, world, False)
    assert (await client.post(path)).status_code == 404


# --- no wording of its own in the code, and no text in logs ---------------------------------------------------


async def test_it_works_under_the_fixture_packs_and_adds_the_packs_words_not_the_codes(
    seed: Any, api_db: Any, admin: psycopg.Connection
) -> None:
    expert = seed.person()
    org = seed.org(kind="personal", members={expert: "owner"})
    admin.execute("update app.people set focus_review_default = true where id = %s", (expert,))
    case = seed.case(org, expert, status="active")  # the fixture packs
    seed.flag("focus_filter", "person", expert)
    topic = FIXTURE.raw("specialty", "focus_topics.yaml")["topics"][0]
    wording = f"Whether the {topic['triggers'][0]} was recognised"
    inserted = admin.execute(
        "insert into app.questions (case_id, number, text_verbatim, source_word_ids, source, kind)"
        " values (%s, 1, %s, '{}', 'expert', 'k') returning id",
        (case, wording),
    ).fetchone()
    assert inserted is not None
    admin.execute("update app.questions set status = 'confirmed' where id = %s", (inserted[0],))
    pack = load_library(LAUNCH_ROOT, FIXTURE_ROOT).combine(*FIXTURE.codes)
    async with api_db.request(scope_for(expert)) as conn:
        assert await seed_issues_from_questions(conn, case, pack) == 1
        assert await seed_issues_from_questions(conn, case, pack) == 0  # once
    made = admin.execute(
        "select id, text_verbatim, origin, status from app.focus_issues where case_id = %s", (case,)
    ).fetchall()
    assert [(m[1], m[2], m[3]) for m in made] == [(wording, "expert", "confirmed")]
    terms = admin.execute("select term from app.focus_terms where issue_id = %s", (made[0][0],)).fetchall()
    assert {t[0] for t in terms} == {w for _, w in pack_terms(pack, wording)} and terms


async def test_no_question_or_issue_text_reaches_a_log(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    await confirm_each(client, world, got)
    await client.post(url(world, "questions/confirm-all"))
    printed = "\n".join(r.getMessage() for r in caplog.records)
    assert PARTY not in printed
    assert not any(q["text_verbatim"][:30] in printed for q in got["questions"])


async def test_deleting_the_experts_question_removes_the_issue_it_gave(
    client_for: ClientFor,
    world: dict[str, uuid.UUID],
    worker_db: Database,
    model: RecordedBedrock,
    flag_on: None,
    admin: psycopg.Connection,
) -> None:
    client = await client_for(world["expert"])
    got = await read_letter(client, world, worker_db)
    body = {"text": "Was the safety netting advice enough?", "kind": got["questions"][0]["kind"]}
    mine = (await client.post(url(world, "questions"), json=body)).json()
    mine = await confirm(client, world, mine)
    assert rows(admin, world)[-1][1:4] == (body["text"], "expert", "confirmed")
    before = rows(admin, world)[:-1]
    gone = await client.delete(url(world, f"questions/{mine['id']}"), headers={"if-match": f'"{mine["version"]}"'})
    assert gone.status_code == 204, gone.status_code
    assert rows(admin, world)[-1][1:4] == (body["text"], "expert", "removed")
    assert rows(admin, world)[:-1] == before
