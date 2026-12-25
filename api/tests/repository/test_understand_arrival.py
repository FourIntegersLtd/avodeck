"""When an entry arrived, before the expert has pressed "Check again" (N-007, U-007).

Nothing has stored `available_at` yet on a freshly read case. The clinician's own entries were still in the
record on their own day, so "as seen on" must show them; anything from outside with no mark stays unknown.
"""

from __future__ import annotations

import uuid
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.db import Database
from app.core.packs import default_library
from app.features.understand import repo
from tests.support.db import scope_for
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


def _request() -> Any:
    state = SimpleNamespace(packs=default_library())
    return SimpleNamespace(app=SimpleNamespace(state=state), state=SimpleNamespace())


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
async def test_as_seen_on_a_day_lists_the_own_record_entries_dated_before_it(
    combo: Combo, seed: Seed, api_db: Database
) -> None:
    pack = default_library().combine(*combo.codes)
    own_source = sorted(pack.own_record_sources())[0]
    outside_source = next(s["key"] for s in pack.source_types() if not s.get("own_record"))
    own_kind = next(k["key"] for k in pack.fact_kinds() if not k.get("arrives"))
    expert = seed.person()
    org = seed.org(kind="personal", members={expert: "owner"})
    role = combo.raw("case-type", "pack.yaml")["expert_roles"][0]
    case = seed.case(
        org,
        expert,
        status="active",
        packs={
            "jurisdiction": combo.jurisdiction,
            "case_type": combo.case_type,
            "specialty": combo.specialty,
            "expert_role": role,
        },
    )
    doc = seed.document(case)

    def fact(page_no: int, source: str, on: date) -> uuid.UUID:
        page = seed.page(case, doc, page_no)
        seed.admin.execute("update app.pages set source_type = %s where id = %s", (source, page))
        row = seed.admin.execute(
            "insert into app.facts (case_id, page_id, kind, fields, value, word_ids, event_date)"
            " values (%s, %s, %s, '{}', 'zz', '{w1}', %s) returning id",
            (case, page, own_kind, on),
        ).fetchone()
        assert row is not None
        seed.admin.execute("update app.facts set status = 'verified' where id = %s", (row[0],))
        return uuid.UUID(str(row[0]))

    before = fact(1, own_source, date(1995, 3, 2))
    fact(2, own_source, date(2024, 6, 1))
    outside = fact(3, outside_source, date(2024, 5, 1))

    async with api_db.request(scope_for(expert)) as conn:
        seen = await repo.visible_facts(_request(), conn, case, repo.Filters(as_seen_on=date(2024, 5, 15)))
        everything = await repo.visible_facts(_request(), conn, case)

    assert [f.fact_id for f in seen] == [before]
    assert seen[0].available_at == date(1995, 3, 2)
    assert next(f for f in everything if f.fact_id == outside).available_at is None
