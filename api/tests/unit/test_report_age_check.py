"""Slice F, A-14: an age stated in a verified fact agrees with the date of birth on the day of that entry, one
year either way; when it cannot be checked the card says which of the two dates is missing."""

from __future__ import annotations

import uuid
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.packs import default_library
from app.features.report import checks
from app.features.report.provenance import PageState
from tests.support.packs import BOTH, Combo

pytestmark = pytest.mark.anyio

BORN = date(1970, 6, 15)
PAGE = uuid.uuid4()
LAUNCH, FIXTURE = (default_library().combine(*combo.codes) for combo in BOTH)


def fact(value: str, on: date | None = date(2020, 7, 1), **fields: str) -> Any:
    return SimpleNamespace(value=value, fields=fields, event_date=on, page_id=PAGE)


async def run(
    monkeypatch: pytest.MonkeyPatch, *facts: Any, born: tuple[date, ...] = (BORN,), pack: Any = LAUNCH
) -> checks.Result:
    async def identity(conn: Any, crypto: Any, case_id: uuid.UUID) -> Any:
        return SimpleNamespace(names=[], dates_of_birth=list(born))

    monkeypatch.setattr(checks, "identity_for", identity)
    inputs = SimpleNamespace(
        conn=None,
        crypto=None,
        case_id=uuid.uuid4(),
        pack=pack,
        citable={uuid.uuid4(): f for f in facts},
        states={PAGE: PageState(no=7, set_aside=False, untyped=False)},
    )
    return await checks._age_consistent(inputs, checks.Result("age_consistent", "core"))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "words", ["aged 50", "Age: 49", "a 51-year-old", "51 years old", "50 yo", "aged 50 years", "50 years of age"]
)
async def test_an_age_within_a_year_of_the_date_of_birth_agrees(monkeypatch: pytest.MonkeyPatch, words: str) -> None:
    assert (await run(monkeypatch, fact(words))).outcome == "passed"


@pytest.mark.parametrize("words", ["aged 45", "a 52 year old", "48 years old"])
async def test_an_age_further_out_is_pointed_out_at_its_page(monkeypatch: pytest.MonkeyPatch, words: str) -> None:
    result = await run(monkeypatch, fact(words))
    assert result.outcome == "warning"
    assert result.fixes == [{"screen": "S09", "item": "7"}]


async def test_the_age_is_measured_at_the_date_of_the_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    assert (await run(monkeypatch, fact("aged 30", date(2000, 7, 1)))).outcome == "passed"


async def test_ages_in_other_fields_count_and_young_ages_in_months_do_not(monkeypatch: pytest.MonkeyPatch) -> None:
    assert (await run(monkeypatch, fact("seen", note="aged 20"))).outcome == "warning"
    assert (await run(monkeypatch, fact("aged 3 months"), fact("dosage 40 years ago"))).outcome == "passed"


async def test_no_date_of_birth_is_said(monkeypatch: pytest.MonkeyPatch) -> None:
    result = await run(monkeypatch, fact("aged 50"), born=())
    assert (result.outcome, result.code) == ("not_run", "no_date_of_birth")


async def test_an_age_on_an_undated_entry_is_said(monkeypatch: pytest.MonkeyPatch) -> None:
    result = await run(monkeypatch, fact("aged 50", None), fact("aged 50"))
    assert (result.outcome, result.code) == ("not_run", "fact_undated")
    # a disagreement that can be seen is still pointed out
    assert (await run(monkeypatch, fact("aged 50", None), fact("aged 20"))).outcome == "warning"


async def test_the_packs_own_phrases_state_an_age(monkeypatch: pytest.MonkeyPatch) -> None:
    """R6-06: how an age is written is the jurisdiction's (report.yaml `age_phrases`), not report code."""
    assert (await run(monkeypatch, fact("zz-aged 20"), pack=FIXTURE)).outcome == "warning"
    assert (await run(monkeypatch, fact("aged 20"), pack=FIXTURE)).outcome == "passed"
