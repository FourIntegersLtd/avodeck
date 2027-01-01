"""Slices A and F: a confirmed copy that is undone owes its own read again, and blocks signing until it has one
(focused review, ninth review 2.5). Made-up rows."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from tests.fixtures.report.world import Reads, World
from tests.http.test_report_focus_second_pass import (  # noqa: F401
    aconn,
    app,
    combo,
    flag,
    reads,
    services,
    steps,
    storage,
    unsigned,
    worker_db,
    world,
)
from tests.http.test_report_obligations import (  # noqa: F401
    Steps,
    checked,
    found,
    ledger,
    owe,
    read_version,
    ready,
    sign,
    version,
)
from tests.support.db import ClientFor
from tests.support.review_rows import set_copy
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


def hand_on(admin: psycopg.Connection, w: World, page: uuid.UUID, kept: uuid.UUID) -> None:
    """The ledger as confirming the copy leaves it: the page's duty has moved to the page kept."""
    owe(admin, w, page)
    owe(admin, w, kept)
    rows = admin.execute("select page_id, id from app.page_review_obligations where case_id = %s", (w.case,)).fetchall()
    ids: dict[uuid.UUID, uuid.UUID] = dict(rows)
    admin.execute(
        "insert into app.page_review_obligation_transfers (case_id, from_obligation_id, to_obligation_id, kind)"
        " values (%s, %s, %s, 'transferred_to_duplicate')",
        (w.case, ids[page], ids[kept]),
    )
    admin.execute(
        "insert into app.page_review_dispositions (obligation_id, case_id, kind) values (%s, %s, 'transferred')",
        (ids[page], w.case),
    )
    set_copy(admin, page, kept)


async def test_an_undone_copy_blocks_signing_until_it_is_read(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,  # noqa: F811
    steps: Steps,  # noqa: F811
    seed: Seed,
    reads: Reads,  # noqa: F811
) -> None:
    kept = ready.pages[2]
    (document,) = admin.execute("select document_id from app.pages where id = %s", (kept,)).fetchone() or ()
    copy = seed.page(ready.case, document, 4)
    version(admin, ready, copy)
    hand_on(admin, ready, copy, kept)
    read_version(admin, ready, kept, ready.expert)
    ledger(admin, ready)
    assert (await checked(steps))["passed"] is True

    expert = await client_for(ready.expert)
    (held,) = admin.execute(
        "select coalesce(duplicate_version, 0) from app.page_analysis where page_id = %s", (copy,)
    ).fetchone() or (0,)
    undone = await expert.patch(
        ready.url(f"pages/{copy}/duplicate"), json={"action": "undo"}, headers={"if-match": f'"{held}"'}
    )
    assert undone.status_code == 200, undone.text
    ledger(admin, ready)  # as the runs the undo queued leave it
    # Taken as read by the all-pages check, which a focused review does not run: only what is owed can refuse now.
    reads.rows.add((ready.case, copy, 4, ready.expert))

    assert (await sign(client_for, ready)).status_code == 409
    assert unsigned(admin, ready)
    result = found(await checked(steps))
    assert result is not None and result["fixes"] == [{"screen": "S09", "item": "4"}]
    assert (await sign(client_for, ready)).status_code == 409
    assert unsigned(admin, ready)

    read_version(admin, ready, copy, ready.expert)
    run = await checked(steps)
    assert run["passed"] is True, [r for r in run["results"] if r["outcome"] == "failed"]
    assert (await sign(client_for, ready)).status_code == 200
