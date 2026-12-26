"""The row check may never cost a fact (F149): when it fails, each result of the page is stored marked "Please check"
without its unit, range and flag. The page and the answers are made up."""

from __future__ import annotations

from collections.abc import AsyncIterator

import psycopg
import pytest

from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.features.pipeline import result_rows
from tests.repository.test_pipeline_support import facts_of, harness, text_pdf
from tests.support.ai import ScriptedBedrock, response
from tests.support.files import local_storage
from tests.support.packs import BOTH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

# p1w1 TSH, p1w2 2.6, p1w3 mU/L; p1w4 Cholesterol, p1w5 4.8, p1w6 mmol/L
LINES = ["TSH 2.6 mU/L", "Cholesterol 4.8 mmol/L"]


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


async def test_a_check_that_fails_costs_no_fact_of_the_page(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    combo = BOTH[0]
    pack = default_library().combine(*combo.codes)
    result = pack.focus_rule_facts().results
    assert result is not None and result.unit is not None

    def broken(*_: object) -> result_rows.Checked:
        raise ValueError("odd words")

    monkeypatch.setattr(result_rows, "check_result", broken)
    facts = [
        {
            "kind": result.fact_kind, "clinician_role": None, "value": text, "word_ids": ids,
            "fields": {result.test: name, result.value: text.split()[0], result.unit: text.split()[1]},
        }
        for name, text, ids in (("TSH", "2.6 mU/L", ["p1w2", "p1w3"]), ("Cholesterol", "4.8 mmol/L", ["p1w5", "p1w6"]))
    ]  # fmt: skip
    answer = response(
        {
            "source_type": pack.source_types()[0]["key"], "printed_dates": [], "facts": facts, "references_out": [],
            "availability_evidence": [], "actions_requested_of_clinician": [], "entries": [],
        }
    )  # fmt: skip
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=combo.case_row())
    async with harness(
        admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None, storage=storage,
        expert=expert, case_id=case_id, bedrock=ScriptedBedrock([answer]),
    ) as h:  # fmt: skip
        await h.upload(text_pdf([LINES]))
        assert set((await h.drain()).values()) == {"done"}
        stored = facts_of(h)
        assert {f["value"] for f in stored} == {"2.6 mU/L", "4.8 mmol/L"}
        assert all(result.unit not in f["fields"] and result.test in f["fields"] for f in stored)
        flagged = admin.execute(
            "select fact_id from app.fact_flags where case_id = %s and flagged_for = 'recheck'", (case_id,)
        ).fetchall()
        assert {row[0] for row in flagged} == {f["id"] for f in stored}
