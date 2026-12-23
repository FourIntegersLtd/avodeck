"""N-036: the guidance beside an opinion is that of the consultation the opinion is about."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from app.core.contracts.facts import Fact
from app.core.packs import default_library
from app.features.write.guidance import consultation_day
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
