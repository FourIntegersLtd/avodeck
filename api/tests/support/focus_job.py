"""A case with focused review on, a worker for its `score_focus` job, and readers of what the job stored. For the
searches of decision 0048, under any pack combination. Words are made up."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

import psycopg

from app.core.contracts import focus as contract
from app.core.db import Database
from app.core.packs import default_library
from tests.repository.test_pipeline_focus_job import choose
from tests.repository.test_pipeline_support import harness
from tests.support.db import scope_for
from tests.support.packs import Combo
from tests.support.seed import Seed


def open_case(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: Any,
    combo: Combo,
    **extra: Any,
) -> Any:
    expert = seed.person()
    case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=combo.case_row())
    choose(admin, case_id)
    return harness(
        admin=admin,
        api_db=api_db,
        worker_dsn=worker_dsn,
        auth_env=auth_env,
        client_for=None,
        storage=storage,
        expert=expert,
        case_id=case_id,
        ocr_store=None,
        **extra,
    )


def frozen(
    combo: Combo,
    routes: Sequence[str],
    *,
    topic: str | None = "zz_alpha_topic",
    words: Sequence[str] = ("zzunusedword",),
    issue_text: str = "An issue",
    **extra: Any,
) -> dict[str, Any]:
    """A version's snapshot that froze `routes`; its words belong to `topic`."""
    issue = str(uuid.uuid4())
    return {
        "issues": [{"id": issue, "number": 1, "text": issue_text}],
        "terms": [{"id": str(uuid.uuid4()), "issue_id": issue, "term": w, "pack_topic_key": topic} for w in words],
        "pack_versions": dict(default_library().combine(*combo.codes).versions),
        "rule_set": contract.FOCUS_RULE_SET,
        "routes": list(routes),
        **extra,
    }


async def run_numbers(h: Any, version: int | None = None) -> dict[str, tuple[str, int, int, int]]:
    async with h.api_db.request(scope_for(h.expert)) as conn:
        found = await contract.route_runs(conn, h.case_id, version)
    return {r.route: (r.status, r.considered, r.raised, r.not_covered) for r in found}


async def raised(h: Any, route: str) -> list[contract.EntryRaise]:
    async with h.api_db.request(scope_for(h.expert)) as conn:
        return [r for r in await contract.entry_raises(conn, h.case_id) if r.route == route]
