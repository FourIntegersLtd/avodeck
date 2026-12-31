"""ROUGH-016: the hash of what a draft printed covers the page each cited fact is on, as the final check does."""

from __future__ import annotations

import datetime as dt
import uuid

from app.core.contracts.facts import Fact
from app.features.report.assemble import Assembly, Block, Cited, Para
from app.features.report.jobs import printed_sha


def hashed(fact: Fact) -> str:
    para = Para("Seen [p.1].", cites=[Cited(1, fact, "seen", 1)])
    return printed_sha(Assembly("page", "en", [Block("opinion", [para])]), "zz", None, None, {})


def test_a_cited_fact_now_on_another_page_is_a_change() -> None:
    fact = Fact.model_construct(
        id=uuid.uuid4(), version=1, value="seen", page_id=uuid.uuid4(), created_at=dt.datetime.now(dt.UTC)
    )
    assert hashed(fact) == hashed(fact.model_copy())
    assert hashed(fact) != hashed(fact.model_copy(update={"page_id": uuid.uuid4()}))
