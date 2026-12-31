"""N-036: guidance matching none of the questions asked is set apart, never dropped."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import psycopg
import pytest
from psycopg import AsyncConnection

from app.core.packs import default_library
from app.features.write.guidance import beside
from app.features.write.ports import WorkspaceGuidance
from tests.support.contracts import add_question
from tests.support.packs import FIXTURE
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


def _guide(code: str, title: str) -> WorkspaceGuidance:
    return WorkspaceGuidance(
        source="zz_body", code=code, title=title, version_label="v1", in_force_from=date(2023, 1, 1),
        in_force_to=None, url=None,
    )  # fmt: skip


class Book:
    async def in_force(
        self, conn: Any, case_id: uuid.UUID, pack: Any, start: date, end: date
    ) -> list[WorkspaceGuidance]:
        return [_guide("A", "About zzalpha"), _guide("B", "About zzbeta"), _guide("C", "About nothing listed")]


async def test_guidance_on_a_subject_nobody_asked_about_is_set_apart(
    seed: Seed, admin: psycopg.Connection, admin_dsn: str
) -> None:
    expert = seed.person()
    org = seed.org(kind="team", members={expert: "expert"})
    case = seed.case(org, expert, status="active", packs=FIXTURE.case_row())
    asked = add_question(admin, case, status="confirmed")
    admin.execute("update app.questions set confirmed_text = %s where id = %s", ("Was zzalpha met?", asked))
    pack = default_library().combine(*FIXTURE.codes)

    async with await AsyncConnection.connect(admin_dsn, autocommit=True) as conn:
        matched, other = await beside(conn, case, pack, [(date(2024, 1, 1), date(2024, 1, 1))], Book())
        none = await beside(conn, case, pack, [], Book())

    assert ([g.code for g in matched], [g.code for g in other]) == (["A", "C"], ["B"])
    assert none == ([], [])


class Changed:
    """One title whose version was replaced on 1 January 2024."""

    async def in_force(
        self, conn: Any, case_id: uuid.UUID, pack: Any, start: date, end: date
    ) -> list[WorkspaceGuidance]:
        old = _guide("A", "About zzalpha").model_copy(update={"in_force_to": date(2024, 1, 1)})
        new = _guide("A", "About zzalpha").model_copy(update={"version_label": "v2", "in_force_from": date(2024, 1, 1)})
        return [g for g in (old, new) if g.in_force_from <= end and (g.in_force_to is None or start < g.in_force_to)]


async def test_every_version_in_force_in_the_dates_is_shown_once(
    seed: Seed, admin: psycopg.Connection, admin_dsn: str
) -> None:
    expert = seed.person()
    org = seed.org(kind="team", members={expert: "expert"})
    case = seed.case(org, expert, status="active", packs=FIXTURE.case_row())
    pack = default_library().combine(*FIXTURE.codes)
    long, late = (date(2023, 6, 1), date(2024, 6, 1)), (date(2024, 3, 1), date(2024, 3, 1))
    async with await AsyncConnection.connect(admin_dsn, autocommit=True) as conn:
        both, _ = await beside(conn, case, pack, [long, late], Changed())
        one, _ = await beside(conn, case, pack, [late], Changed())
    assert [g.version_label for g in both] == ["v1", "v2"]
    assert [g.version_label for g in one] == ["v2"]
