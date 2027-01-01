"""Slice F: a case reconciled while focused review was off cannot be signed once it is switched on with a page of the
period unread (migration 0188): not before it is reconciled again, and not after. The pipeline's own reconciliation
writes the ledger. Made-up pages."""

from __future__ import annotations

import datetime as dt
import uuid

import psycopg
import pytest

from app.core.db import Database
from app.core.packs import default_library
from app.features.pipeline import paths, review_reconcile
from tests.fixtures.report.focus import confirm_focus, draw_sample, set_choice
from tests.fixtures.report.world import CRYPTO, World
from tests.http.test_report_focus_second_pass import (  # noqa: F401
    aconn,
    app,
    code,
    combo,
    reads,
    services,
    steps,
    storage,
    unsigned,
    worker_db,
    world,
)
from tests.http.test_report_obligations import KEY, Steps, checked, found, ready, sign  # noqa: F401
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.db import ClientFor

pytestmark = pytest.mark.anyio


async def give_words(aconn: psycopg.AsyncConnection, admin: psycopg.Connection, w: World) -> None:  # noqa: F811
    """One word on every page, searched for entries: what the reconciliation needs to call a page done."""
    for page in w.pages:
        sealed = await CRYPTO.encrypt(aconn, w.case, b"zz", purpose=paths.word_purpose(page, "w1"))
        await aconn.commit()
        admin.execute(
            "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
            " select id, bundle_id, 1, 'w1', %s, array[0,0,1,0,1,1,0,1]::real[], 0.9, 'ocr'"
            " from app.pages where id = %s",
            (sealed, page),
        )
        admin.execute("update app.pages set text_source = 'ocr' where id = %s", (page,))
        admin.execute(
            "insert into app.page_analysis (page_id, bundle_id, stage, extracted_at, entries_extracted_at)"
            " select id, bundle_id, 'extract', now(), now() from app.pages where id = %s",
            (page,),
        )


async def reconcile(worker_db: Database, w: World) -> None:  # noqa: F811
    async with worker_db.job(w.case) as conn:
        pack = default_library().combine(*w.combo.codes)
        await review_reconcile.reconcile(conn, w.case, crypto=CRYPTO, pack=pack, event=f"reconcile:{uuid.uuid4()}")


@pytest.mark.parametrize("how", ["the case's choice", "the staff flag"])
async def test_signing_is_refused_with_the_core_page_unread_before_and_after_reconciling(
    client_for: ClientFor,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,  # noqa: F811
    ready: World,  # noqa: F811
    steps: Steps,  # noqa: F811
    worker_db: Database,  # noqa: F811
    how: str,
) -> None:
    flag = "insert into app.feature_flags (key, scope, enabled) values ('focus_filter', 'cell', true)"
    try:
        admin.execute("delete from app.case_review_ledgers where case_id = %s", (ready.case,))
        await give_words(aconn, admin, ready)
        add_entry(admin, ready.case, ready.pages[2], 1, event_date=dt.date(2019, 6, 1))
        if how == "the staff flag":
            set_choice(admin, ready.case, ready.expert, True)
        else:
            admin.execute(flag)
            set_choice(admin, ready.case, ready.expert, False)
        await reconcile(worker_db, ready)
        assert (await checked(steps))["passed"] is True  # focused review is off: every page is read, none is owed

        version = confirm_focus(admin, ready.case, ready.expert, reconciled=False)
        if how == "the staff flag":
            admin.execute(flag)
        else:
            set_choice(admin, ready.case, ready.expert, True)
        draw_sample(admin, ready.case, version, ready.expert, [])
        run = await checked(steps)
        assert found(run)["outcome"] == "failed"  # type: ignore[index]
        refused = await sign(client_for, ready)
        assert refused.status_code == 409 and code(refused) == "final_check_failed", refused.text
        assert unsigned(admin, ready)

        await reconcile(worker_db, ready)
        run = await checked(steps)
        assert found(run, KEY)["fixes"] == [{"screen": "S09", "item": "3"}]  # type: ignore[index]
        refused = await sign(client_for, ready)
        assert refused.status_code == 409 and code(refused) == "final_check_failed", refused.text
        assert unsigned(admin, ready)
    finally:
        admin.execute("delete from app.feature_flags where key = 'focus_filter' and scope = 'cell'")
