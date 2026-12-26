"""BLOCKS-003, end to end: a result joined to another row's name, or with no value, is stored marked "Please check"
(`fact_flags` `recheck`, no person) and never as clean (F149). The page and the answers are made up."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest

from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.features.pipeline import result_rows
from tests.repository.test_pipeline_support import facts_of, harness, text_pdf
from tests.support.ai import ScriptedBedrock, response
from tests.support.files import local_storage
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

# p1w1 TSH, p1w2 2.6, p1w3 mU/L; p1w4 Cholesterol, p1w5 4.8, p1w6 mmol/L; p1w7 Ferritin;
# p1w8 Weight, p1w9 72, p1w10 kg, p1w11 BMI, p1w12 24.5, p1w13 kg/m2
LINES = ["TSH 2.6 mU/L", "Cholesterol 4.8 mmol/L", "Ferritin", "Weight 72 kg BMI 24.5 kg/m2"]


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.codes[0])
async def test_a_joined_or_empty_result_is_marked_and_a_whole_one_is_not(
    combo: Combo,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    pack = default_library().combine(*combo.codes)
    result = pack.focus_rule_facts().results
    assert result is not None and result.unit is not None

    def fact(name: str, text: str, ids: list[str], more: dict[str, str]) -> dict[str, Any]:
        fields = {result.test: name, **more}
        return {
            "kind": result.fact_kind, "clinician_role": None, "fields": fields, "value": text, "word_ids": ids,
        }  # fmt: skip

    answer = response(
        {
            "source_type": pack.source_types()[0]["key"],
            "printed_dates": [],
            "facts": [
                fact("Cholesterol", "2.6 mU/L", ["p1w2", "p1w3"], {result.value: "2.6", result.unit: "mU/L"}),
                fact("Ferritin", "Ferritin", ["p1w7"], {}),
                fact("Weight", "72 kg", ["p1w9", "p1w10"], {result.value: "72", result.unit: "kg"}),
                # "kg" is not taken for the start of the name, because the page's other result was read with it.
                fact("BMI", "24.5 kg/m2", ["p1w12", "p1w13"], {result.value: "24.5", result.unit: "kg/m2"}),
                fact("Cholesterol", "4.8 mmol/L", ["p1w5", "p1w6"], {result.value: "4.8", result.unit: "mmol/L"}),
            ],
            "references_out": [],
            "availability_evidence": [],
            "actions_requested_of_clinician": [],
            "entries": [],
        }
    )
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=combo.case_row())
    async with harness(
        admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None, storage=storage,
        expert=expert, case_id=case_id, bedrock=ScriptedBedrock([answer]),
    ) as h:  # fmt: skip
        await h.upload(text_pdf([LINES]))
        assert set((await h.drain()).values()) == {"done"}
        by_value = {f["value"]: f for f in facts_of(h)}
        assert set(by_value) == {"2.6 mU/L", "Ferritin", "4.8 mmol/L", "72 kg", "24.5 kg/m2"}
        flagged = admin.execute(
            "select fact_id, person_id from app.fact_flags where case_id = %s and flagged_for = 'recheck'", (case_id,)
        ).fetchall()
        assert set(flagged) == {(by_value["2.6 mU/L"]["id"], None), (by_value["Ferritin"]["id"], None)}
        assert result.test not in by_value["2.6 mU/L"]["fields"], "the other row's name is not stored with the figure"
        assert by_value["4.8 mmol/L"]["fields"][result.test] == "Cholesterol"


async def test_a_date_split_over_two_words_is_not_read_as_a_figure_beside_a_result(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    """ "12/05/ 86" under a result's range: its "86" is no figure, so the range stays with the result above."""
    combo = BOTH[0]
    pack = default_library().combine(*combo.codes)
    result = pack.focus_rule_facts().results
    assert result is not None and result.unit is not None
    fields = {result.test: "TSH", result.value: "2.6", result.unit: "mU/L", "reference_range": "(0.4-4.0)"}
    answer = response(
        {
            "source_type": pack.source_types()[0]["key"],
            "printed_dates": [],
            "facts": [
                {
                    "kind": result.fact_kind, "clinician_role": None, "fields": fields, "value": "TSH 2.6 mU/L",
                    "word_ids": ["p1w1", "p1w2", "p1w3"],
                }
            ],
            "references_out": [],
            "availability_evidence": [],
            "actions_requested_of_clinician": [],
            "entries": [],
        }
    )  # fmt: skip
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=combo.case_row())
    async with harness(
        admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None, storage=storage,
        expert=expert, case_id=case_id, bedrock=ScriptedBedrock([answer]),
    ) as h:  # fmt: skip
        await h.upload(text_pdf([["TSH 2.6 mU/L", "(0.4-4.0)", "12/05/ 86 Clinic"]]))
        assert set((await h.drain()).values()) == {"done"}
        [stored] = facts_of(h)
        flagged = admin.execute(
            "select fact_id from app.fact_flags where case_id = %s and flagged_for = 'recheck'", (case_id,)
        ).fetchall()
    assert (stored["fields"].get("reference_range"), flagged) == ("(0.4-4.0)", [])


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
