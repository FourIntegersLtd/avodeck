"""WRONG-007: each way a readable page can end with no facts, and what is kept that says which it was.

`page_analysis.reason` and `refusal_codes` (codes only). A letter whose sentences name its patient used to end in
the second way although the model copied it faithfully. The letter and the answers are made up."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from tests.repository.test_pipeline_support import facts_of, harness, text_pdf
from tests.support.ai import CELL_ENV, response
from tests.support.files import local_storage
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

NAME = "Anna Maria Testcase"
LETTER = [
    "Dear Doctor thank you for asking me to see this lady in clinic today",
    f"I reviewed {NAME} in the clinic and she reports fatigue",
    f"Mrs {NAME} has lost weight over the last six weeks",
    "She will have a blood test and will be seen again in two weeks",
    "Yours sincerely the consultant who dictated this letter but has not signed it",
]
Lines = Sequence[tuple[str, str]]


class Model:
    """Answers from the text it was sent, as (word id, shown words) lines."""

    endpoint = CELL_ENV["BEDROCK_ENDPOINT"]

    def __init__(self, facts: Callable[[Lines], Any]) -> None:
        self.facts = facts
        self.requests: list[ModelRequest] = []

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        lines = [(a, t) for a, _, t in (x.partition(" ") for x in request.text.split("\n")) if a.startswith("p1w")]
        answer = {
            "source_type": None, "printed_dates": [], "facts": self.facts(lines), "references_out": [],
            "availability_evidence": [], "actions_requested_of_clinician": [], "entries": [],
        }  # fmt: skip
        return response(answer)


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


def fact(run: Lines, value: str | None = None) -> dict[str, Any]:
    kind = default_library().combine(*LAUNCH.codes).fact_kinds()[0]["key"]
    return {
        "kind": kind, "clinician_role": None, "fields": {},
        "value": value or " ".join(t for _, t in run), "word_ids": [w for w, _ in run],
    }  # fmt: skip


def sentences_with_the_name(lines: Lines) -> list[dict[str, Any]]:
    """Two sentences, copied exactly as shown: each holds the placeholder that stands for the name."""
    at = [n for n, (_, text) in enumerate(lines) if "[NAME_" in text]
    assert len(at) == 2, "the name was not masked"
    return [fact(lines[n - 1 : n + 4]) for n in at]


@pytest.mark.parametrize(
    ("facts", "reason", "codes", "kept"),
    [
        (sentences_with_the_name, "low_coverage", None, 2),
        (lambda lines: [], "no_facts", None, 0),
        (lambda lines: [fact(lines[:3], "never printed")], "not_in_words", ["not_in_words"], 0),
        (lambda lines: [{**fact(lines[:3]), "word_ids": []}], "invalid_output", None, 0),
    ],
    ids=["a masked name", "none listed", "refused", "wrong shape"],
)
async def test_the_reason_a_page_has_no_facts_is_kept(
    facts: Callable[[Lines], Any],
    reason: str,
    codes: list[str] | None,
    kept: int,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
    model = Model(facts)
    async with harness(
        admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None, storage=storage,
        expert=expert, case_id=case_id, bedrock=model, names=[NAME],
    ) as h:  # fmt: skip
        await h.upload(text_pdf([LETTER]))
        assert set((await h.drain()).values()) == {"done"}
        found = facts_of(h)
        assert len(found) == kept
        assert all("[" not in f["value"] for f in found), "a placeholder was stored"
        row = admin.execute(
            "select a.reason, a.refusal_codes from app.page_analysis a join app.pages p on p.id = a.page_id"
            " where p.bundle_id = (select bundle_id from app.cases where id = %s)",
            (case_id,),
        ).fetchone()
        assert row == (reason, codes)
        assert not any(NAME.split()[-1] in r.text for r in model.requests), "the name reached the model"
