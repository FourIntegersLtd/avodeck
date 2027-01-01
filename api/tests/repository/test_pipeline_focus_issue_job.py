"""Slice A, P2c: the `read_focus_entries` job answers every confirmed issue for every entry, and no failure is taken for
"no link" (ninth review 6.4, 6.5 and 7.4 (y); seventh review D.4). The model is the stand-in of the read-job tests."""

# ruff: noqa: F811  (the fixtures imported by name are asked for by name)
from __future__ import annotations

import logging
import uuid
from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import ModelResponse, ServiceBusy
from tests.repository.test_pipeline_focus_job import focus_on, run  # noqa: F401  (fixture)
from tests.repository.test_pipeline_focus_read_job import (  # noqa: F401  (fixtures)
    Dated,
    Reader,
    ai_read_on,
    h,
    reader,
    reads,
    recorded,
    storage,
)
from tests.support.focus import add_focus_version
from tests.support.focus_job import frozen, raised, run_numbers
from tests.support.packs import FIXTURE
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("focus_on", "ai_read_on")]


def freeze(admin: psycopg.Connection, h: Any, issues: int = 1, **extra: Any) -> list[uuid.UUID]:
    snapshot = frozen(FIXTURE, ("words", "ai_read"), topic=None, words=("zzword",), **extra)
    first = snapshot["issues"][0]
    snapshot["issues"] = [
        {**first, "id": str(uuid.uuid4()), "number": n, "text": f"Zz issue {n}"} for n in range(1, issues + 1)
    ]
    add_focus_version(admin, h.case_id, 1, h.expert, snapshot)
    return [uuid.UUID(i["id"]) for i in snapshot["issues"]]


def owed(admin: psycopg.Connection, h: Any) -> list[tuple[str, str, uuid.UUID | None, uuid.UUID | None]]:
    found = admin.execute(
        "select origin, label_key, issue_id, entry_id from app.page_review_obligations where case_id = %s"
        " and origin <> 'core' order by origin, label_key",
        (h.case_id,),
    )
    return found.fetchall()


def answers(admin: psycopg.Connection, h: Any, entry: uuid.UUID) -> list[dict[str, Any]]:
    [(found,)] = admin.execute(
        "select issue_results from app.focus_ai_reads where case_id = %s and entry_id = %s", (h.case_id, entry)
    ).fetchall()
    return list(found)


def screened(admin: psycopg.Connection, h: Any) -> list[bool]:
    found = admin.execute(
        "select m.screened_at is not null from app.focus_job_marks m join app.jobs j on j.id = m.job_id"
        " where j.case_id = %s",
        (h.case_id,),
    )
    return [r[0] for r in found.fetchall()]


def cut_off() -> ModelResponse:
    return ModelResponse(output={}, input_tokens=10, output_tokens=8192)


async def test_eleven_issues_go_in_two_groups_and_every_one_is_answered(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    linked, _ = await Dated(admin, seed, h).entry("zz zzclear")
    issues = freeze(admin, h, 11)
    await run(h)
    assert [r.text.count("\n- i") for r in reader.requests] == [10, 1]
    found = answers(admin, h, linked)
    assert [a["issue_id"] for a in found] == [str(i) for i in issues]
    assert [a["grade"] for a in found] == ["clear", *["none"] * 9, "clear"], "the first of each group"
    assert {o[2] for o in owed(admin, h)} == {issues[0], issues[10]}
    assert screened(admin, h) == [True]


async def test_an_entry_is_not_screened_until_both_groups_have_answered(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    """What the first group said stands: its link owes the page a read, though the entry itself is asked again."""
    linked, _ = await Dated(admin, seed, h).entry("zz zzclear")
    issues = freeze(admin, h, 11)
    first = {"results": [Reader.about("e1", "w1 zz\nw2 zzclear", 10)]}
    reader.script = [first, ServiceBusy(), *[ServiceBusy()] * 20]
    await run(h)
    assert reads(admin, h) == {linked: ("not_read", None)}
    assert screened(admin, h) == [False]
    assert owed(admin, h) == [("ai_positive", "zz_visit", issues[0], linked)]
    reader.script = []
    await run(h)
    assert {o[2] for o in owed(admin, h)} == {issues[0], issues[10]} and len(owed(admin, h)) == 2


async def test_a_link_found_by_one_group_is_owed_when_the_entry_fails_in_the_next(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    linked, _ = await Dated(admin, seed, h).entry("zz zzclear")
    issues = freeze(admin, h, 11)
    reader.script = [{"results": [Reader.about("e1", "w1 zz\nw2 zzclear", 10)]}, cut_off()]
    await run(h)
    assert reads(admin, h) == {linked: ("not_read", None)}
    assert owed(admin, h) == [
        ("ai_positive", "zz_visit", issues[0], linked),
        ("processing_exception", "screening_failed", None, linked),
    ]


async def test_a_wrong_entry_is_retried_alone_once_then_owes_its_page_and_the_rest_are_stored(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    rows = Dated(admin, seed, h)
    bad, _ = await rows.entry("zz zz zz")
    good, _ = await rows.entry("zz zz")
    freeze(admin, h)
    again = {"results": [e for e in recorded("unknown_reason")["results"] if e["entry"] == "e1"]}
    reader.script = [recorded("unknown_reason"), again]
    await run(h)
    assert reader.asked() == [2, 1]
    assert reads(admin, h) == {bad: ("not_read", None), good: ("read", "none")}
    assert owed(admin, h) == [("processing_exception", "screening_failed", None, bad)]
    await run(h)
    assert reader.asked() == [2, 1], "a failed entry is not asked about again"


async def test_a_structural_failure_fails_the_batch_after_one_retry(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    rows = Dated(admin, seed, h)
    first, _ = await rows.entry("zz zz")
    second, _ = await rows.entry("zz zz")
    freeze(admin, h)
    reader.script = [recorded("missing_entry"), recorded("missing_entry")]
    await run(h)
    assert reader.asked() == [2, 2]
    assert reads(admin, h) == {first: ("not_read", None), second: ("not_read", None)}
    assert [(o[1], o[3]) for o in owed(admin, h)] in (
        [("screening_failed", first), ("screening_failed", second)],
        [("screening_failed", second), ("screening_failed", first)],
    )


async def test_a_cut_off_batch_is_split_in_two(h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader) -> None:
    rows = Dated(admin, seed, h)
    for _ in range(4):
        await rows.entry("zz zz")
    freeze(admin, h)
    reader.script = [cut_off()]
    await run(h)
    assert reader.asked() == [4, 2, 2]
    assert {grade for _, grade in reads(admin, h).values()} == {"none"} and owed(admin, h) == []


async def test_a_batch_of_one_that_is_cut_off_owes_its_page(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    only, _ = await Dated(admin, seed, h).entry("zz zz")
    freeze(admin, h)
    reader.script = [cut_off()]
    await run(h)
    assert reader.asked() == [1]
    assert reads(admin, h) == {only: ("not_read", None)}
    assert owed(admin, h) == [("processing_exception", "screening_failed", None, only)]
    assert (await run_numbers(h))["ai_read"] == ("failed", 0, 0, 1)


async def test_an_entry_whose_answers_were_lost_is_owed_a_read_once_its_tries_are_used(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    """A call that gave nothing is no failure of the entry, so the next sort asks again. After that nobody asks."""
    only, _ = await Dated(admin, seed, h).entry("zz zz")
    freeze(admin, h)
    reader.script = [RuntimeError("zz")] * 2
    await run(h)
    assert owed(admin, h) == [], "a try is left"
    await run(h)
    assert reads(admin, h) == {only: ("not_read", None)}
    assert owed(admin, h) == [("processing_exception", "screening_failed", None, only)]
    await run(h)
    assert len(owed(admin, h)) == 1


async def test_what_cannot_be_assessed_owes_the_page_and_is_not_no_link(
    h: Any, admin: psycopg.Connection, seed: Seed, reader: Reader
) -> None:
    only, _ = await Dated(admin, seed, h).entry("zz zzcannot")
    freeze(admin, h)
    await run(h)
    assert reads(admin, h) == {only: ("read", "cannot_assess")}
    assert owed(admin, h) == [("processing_exception", "screening_cannot_assess", None, only)]
    assert await raised(h, "ai_read") == []


async def test_a_clear_owes_the_page_a_read_and_a_may_does_not(
    h: Any, admin: psycopg.Connection, seed: Seed, caplog: pytest.LogCaptureFixture
) -> None:
    rows = Dated(admin, seed, h)
    clear, _ = await rows.entry("zzsecretword zzclear")
    await rows.entry("zz zzmay")
    [issue] = freeze(admin, h)
    with caplog.at_level(logging.DEBUG):
        await run(h)
    assert owed(admin, h) == [("ai_positive", "zz_visit", issue, clear)]
    [(run_id,)] = admin.execute(
        "select run_id from app.page_review_obligations where case_id = %s and origin = 'ai_positive'", (h.case_id,)
    ).fetchall()
    assert run_id is not None
    for hidden in ("zzsecretword", "w2", "zzclear"):
        assert hidden not in caplog.text
    [(events,)] = admin.execute(
        "select coalesce(string_agg(e::text, ' '), '') from app.focus_run_events e where e.case_id = %s", (h.case_id,)
    ).fetchall()
    assert "zz" not in events


def core_marked(admin: psycopg.Connection, h: Any) -> bool:
    [(found,)] = admin.execute(
        "select bool_or(m.core_graded_at is not null) from app.focus_job_marks m join app.jobs j on j.id = m.job_id"
        " where j.case_id = %s",
        (h.case_id,),
    ).fetchall()
    return bool(found)


async def core_and_other(admin: psycopg.Connection, seed: Seed, h: Any) -> uuid.UUID:
    rows = Dated(admin, seed, h)
    core, page = await rows.entry("zz zz")
    assert isinstance(page, uuid.UUID)
    other, _ = await rows.entry("zz zz")
    admin.execute("update app.record_entries set event_date = '2020-02-02' where id = %s", (core,))
    freeze(admin, h, period_start="2020-01-01", period_end="2020-12-31")
    return page


async def test_core_graded_at_waits_for_every_core_entry_to_be_owed(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    await core_and_other(admin, seed, h)
    await run(h)
    assert screened(admin, h) == [True] and not core_marked(admin, h)


async def test_core_graded_at_is_written_once_every_core_entry_is_owed(
    h: Any, admin: psycopg.Connection, seed: Seed
) -> None:
    page = await core_and_other(admin, seed, h)
    admin.execute(
        "insert into app.page_source_versions (case_id, page_id, source_event) values (%s, %s, 'zz')",
        (h.case_id, page),
    )
    admin.execute(
        "insert into app.page_review_obligations (case_id, page_id, source_version_id, origin, label_key)"
        " select case_id, page_id, id, 'core', 'period' from app.page_source_versions where page_id = %s",
        (page,),
    )
    await run(h)
    assert core_marked(admin, h)
