"""Slice A: the ledger records what core was worked out under (migration 0188), and housekeeping reconciles again when
that no longer holds. Proved with jobs run by the worker to their end. Made-up pages."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

import pytest

from app.core.contracts.review_obligations import ledger_state, open_obligations
from tests.repository.test_pipeline_focus_job import choose, focus_on  # noqa: F401 - a fixture
from tests.repository.test_pipeline_record_entries import add_entry
from tests.repository.test_pipeline_review_ledger import h, read, storage, sweep  # noqa: F401 - fixtures
from tests.repository.test_pipeline_support import Harness
from tests.support.db import scope_for
from tests.support.focus import add_focus_version

pytestmark = pytest.mark.anyio

PERIOD: dict[str, object] = {"issues": [], "terms": [], "period_start": "2019-01-01", "period_end": "2019-12-31"}


def basis(h: Harness) -> Any:  # noqa: F811
    row = h.admin.execute("select core_basis from app.case_review_ledgers where case_id = %s", (h.case_id,))
    return row.fetchone()[0]  # type: ignore[index]


def queued(h: Harness) -> int:  # noqa: F811
    row = h.admin.execute(
        "select count(*) from app.jobs where case_id = %s and kind in ('compare_copies', 'reconcile_review')",
        (h.case_id,),
    ).fetchone()
    return int(row[0])  # type: ignore[index]


async def state(h: Harness) -> tuple[bool, list[int]]:  # noqa: F811
    async with h.api_db.request(scope_for(h.expert)) as conn:
        return await ledger_state(conn, h.case_id), [o.page_no for o in await open_obligations(conn, h.case_id)]


def entry_in_the_period(h: Harness) -> uuid.UUID:  # noqa: F811
    return add_entry(h.admin, h.case_id, h.pages()[0]["id"], 1, event_date=dt.date(2019, 6, 1))


async def round_of_work(h: Harness) -> None:  # noqa: F811
    await sweep(h)
    await h.drain()


async def test_switching_focused_review_on_reconciles_again_and_owes_the_core(h: Harness, focus_on: None) -> None:  # noqa: F811
    choose(h.admin, h.case_id, False)
    await read(h)
    entry_in_the_period(h)
    assert basis(h) == "off" and await state(h) == (True, [])
    add_focus_version(h.admin, h.case_id, 1, h.expert, PERIOD)
    choose(h.admin, h.case_id, True)
    assert (await state(h))[0] is False
    await round_of_work(h)
    assert basis(h).startswith("on:")
    assert await state(h) == (True, [1])
    made = queued(h)
    await round_of_work(h)
    assert queued(h) == made, "once is enough"


async def test_switching_it_off_reconciles_again(h: Harness, focus_on: None) -> None:  # noqa: F811
    choose(h.admin, h.case_id, True)
    add_focus_version(h.admin, h.case_id, 1, h.expert, PERIOD)
    await read(h)
    assert basis(h).startswith("on:")
    choose(h.admin, h.case_id, False)
    assert (await state(h))[0] is False
    await round_of_work(h)
    assert basis(h) == "off" and (await state(h))[0] is True


async def test_a_new_period_with_no_sort_reconciles_again(h: Harness, focus_on: None) -> None:  # noqa: F811
    choose(h.admin, h.case_id, True)
    first = add_focus_version(h.admin, h.case_id, 1, h.expert, PERIOD)
    await read(h)
    second = add_focus_version(h.admin, h.case_id, 2, h.expert, {**PERIOD, "period_start": "2018-01-01"})
    assert str(first) in basis(h) and (await state(h))[0] is False
    await round_of_work(h)
    assert str(second) in basis(h) and (await state(h))[0] is True


async def test_a_case_with_no_period_set_is_not_queued_for_ever(h: Harness, focus_on: None) -> None:  # noqa: F811
    choose(h.admin, h.case_id, False)
    await read(h)
    choose(h.admin, h.case_id, True)
    await round_of_work(h)
    assert basis(h).startswith("unset:") and (await state(h))[0] is False
    made = queued(h)
    for _ in range(3):
        await round_of_work(h)
    assert queued(h) == made


async def test_a_row_from_before_the_column_is_queued_and_then_trusted(h: Harness) -> None:  # noqa: F811
    await read(h)
    h.admin.execute("update app.case_review_ledgers set core_basis = null where case_id = %s", (h.case_id,))
    assert (await state(h))[0] is False
    await round_of_work(h)
    assert basis(h) == "off" and (await state(h))[0] is True
    made = queued(h)
    await round_of_work(h)
    assert queued(h) == made
