"""N-036: the guidance beside an opinion is that of the consultation the opinion is about."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any, cast

import pytest

from app.core.contracts.facts import Fact
from app.core.packs import default_library
from app.features.write.guidance import consultation_day
from app.features.write.ports import PackGuidance
from tests.support.packs import LAUNCH

NOW = datetime(2025, 1, 1, tzinfo=UTC)
PACK = default_library().combine(*LAUNCH.codes)
VISIT = next(str(k["key"]) for k in PACK.fact_kinds() if k.get("author_field"))
OTHER = next(str(k["key"]) for k in PACK.fact_kinds() if not k.get("author_field"))


def fact(kind: str, day: date | None) -> Fact:
    return Fact(
        id=uuid.uuid4(), case_id=uuid.uuid4(), page_id=uuid.uuid4(), kind=kind, value="x", word_ids=["w1"],
        event_date=day, status="verified", version=1, created_at=NOW, updated_at=NOW,
    )  # fmt: skip


FIRST, SECOND = fact(VISIT, date(2024, 2, 10)), fact(VISIT, date(2024, 5, 15))
LATER_RESULT, EARLY_RESULT = fact(OTHER, date(2024, 9, 1)), fact(OTHER, date(2023, 1, 1))
LINKED = [LATER_RESULT, SECOND, FIRST, EARLY_RESULT]


def test_the_consultation_the_opinion_cites_gives_the_day() -> None:
    assert consultation_day(PACK, LINKED, LINKED, [LATER_RESULT.id, SECOND.id]) == date(2024, 5, 15)


def test_with_nothing_cited_it_is_the_first_linked_consultation_not_the_latest_entry() -> None:
    assert consultation_day(PACK, LINKED, LINKED, []) == date(2024, 2, 10)


def test_with_no_consultation_the_cited_entry_then_the_first_linked_one() -> None:
    results = [LATER_RESULT, EARLY_RESULT]
    assert consultation_day(PACK, results, results, [LATER_RESULT.id]) == date(2024, 9, 1)
    assert consultation_day(PACK, results, results, []) == date(2023, 1, 1)
    assert consultation_day(PACK, [fact(VISIT, None)], [], []) is None


class _Table:
    """A pack whose one title was replaced on 1 January 2020: the old version's last day is the day before."""

    def guidelines(self) -> list[dict[str, Any]]:
        row = {"source": "zz", "code": "ZZ1", "title": "Made up", "url": None}
        return [
            {**row, "version_label": "old", "in_force_from": "2015-01-01", "in_force_to": "2020-01-01"},
            {**row, "version_label": "new", "in_force_from": "2020-01-01", "in_force_to": None},
        ]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("start", "end", "labels"),
    [
        (date(2014, 1, 1), date(2014, 12, 31), []),
        (date(2014, 1, 1), date(2015, 1, 1), ["old"]),
        (date(2019, 12, 31), date(2019, 12, 31), ["old"]),
        (date(2019, 12, 31), date(2020, 1, 1), ["old", "new"]),
        (date(2020, 1, 1), date(2020, 1, 1), ["new"]),
    ],
)
async def test_a_version_counts_from_its_first_day_to_the_day_before_it_stopped(
    start: date, end: date, labels: list[str]
) -> None:
    got = await PackGuidance().in_force(cast(Any, None), uuid.uuid4(), cast(Any, _Table()), start, end)
    assert [g.version_label for g in got] == labels
