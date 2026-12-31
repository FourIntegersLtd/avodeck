"""Slice A: the must-read core of a focused review is kept apart from the piles (decision 0048, item 1).

An entry is in the core when its date is inside the version's period, when it has no date, or when the pack always
shows its kind or its source; the first of those that applies is its reason. A word match, an unreadable page or a close
page meaning changes the pile and never the core. The piles themselves are as they were. Words and kinds are the
fixture pack's.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any, get_args

import pytest

from app.core.contracts.focus import AcceptedTerm, CoreReason, FocusPeriod
from app.core.packs import default_library
from app.features.pipeline import focus
from tests.support.packs import FIXTURE

PACK = default_library().combine(*FIXTURE.codes)
RULES = focus.Rules.from_pack(PACK)
KIND = sorted(RULES.always_kinds)[0]
SOURCE = sorted(RULES.always_source_types)[0]
START, END = date(2021, 1, 5), date(2021, 6, 30)
PERIOD = FocusPeriod(start=START, end=END, source="expert")
OUTSIDE = END + timedelta(days=400)
TERM = AcceptedTerm(id=uuid.uuid4(), issue_id=uuid.uuid4(), term="alphaterm")


def entry(text: str = "zz plain note", **extra: Any) -> focus.Entry:
    values: dict[str, Any] = {
        "entry_id": uuid.uuid4(),
        "page_id": uuid.uuid4(),
        "kind": "zz_plain",
        "source_type": "zz_plain_source",
        "ocr_confidence": 0.9,
        "handwriting": False,
        "unreadable": False,
        "words": tuple(focus.Word(f"w{n}", w) for n, w in enumerate(text.split(), start=1)),
        "event_date": OUTSIDE,
    }
    return focus.Entry(**{**values, **extra})


def score(e: focus.Entry, *, period: FocusPeriod | None = PERIOD, **extra: Any) -> focus.Scored:
    return focus.score_entry(e, [TERM], RULES, period=period, **extra)


def test_a_dated_plain_entry_outside_the_period_is_not_in_the_core() -> None:
    scored = score(entry())
    assert (scored.core, scored.core_reason, scored.band) == (False, None, "none")


@pytest.mark.parametrize("day", [START, date(2021, 3, 1), END], ids=["first-day", "inside", "last-day"])
def test_an_entry_dated_in_the_period_is_core_on_both_its_edges(day: date) -> None:
    assert (score(entry(event_date=day)).core, score(entry(event_date=day)).core_reason) == (True, "period")


@pytest.mark.parametrize("day", [START - timedelta(days=1), END + timedelta(days=1)], ids=["day-before", "day-after"])
def test_an_entry_a_day_outside_the_period_is_not_core(day: date) -> None:
    assert score(entry(event_date=day)).core is False


def test_an_undated_entry_is_core_and_its_pile_is_as_it_was() -> None:
    scored = score(entry(event_date=None))
    assert (scored.core, scored.core_reason, scored.band) == (True, "undated", "none")


def test_an_undated_entry_is_core_even_when_the_version_has_no_period() -> None:
    assert score(entry(event_date=None), period=None).core_reason == "undated"
    assert score(entry(event_date=date(2021, 3, 1)), period=None).core_reason is None


@pytest.mark.parametrize(
    ("extra", "reason"), [({"kind": KIND}, "kind"), ({"source_type": SOURCE}, "source")], ids=["kind", "source"]
)
def test_the_packs_kinds_and_sources_are_core_whatever_their_date(extra: dict[str, Any], reason: str) -> None:
    assert score(entry(**extra)).core_reason == reason


def test_the_first_reason_that_applies_is_the_one_stored() -> None:
    both = {"kind": KIND, "source_type": SOURCE}
    assert score(entry(event_date=START, **both)).core_reason == "period"
    assert score(entry(event_date=None, **both)).core_reason == "undated"
    assert score(entry(**both)).core_reason == "kind"


CORE = [
    ({"event_date": START}, "period"),
    ({"event_date": None}, "undated"),
    ({"kind": KIND}, "kind"),
    ({"source_type": SOURCE}, "source"),
]
CORE_IDS = [reason for _, reason in CORE]


@pytest.mark.parametrize(("extra", "reason"), CORE, ids=CORE_IDS)
def test_a_word_match_does_not_erase_why_an_entry_must_be_read(extra: dict[str, Any], reason: str) -> None:
    scored = score(entry("zz alphaterm note", **extra))
    assert (scored.band, scored.core, scored.core_reason) == ("match", True, reason)


@pytest.mark.parametrize(("extra", "reason"), CORE, ids=CORE_IDS)
@pytest.mark.parametrize("why", [{"ocr_confidence": 0.1}, {"handwriting": True}, {"unreadable": True}])
def test_a_core_entry_that_cannot_be_read_stays_core(extra: dict[str, Any], reason: str, why: dict[str, Any]) -> None:
    scored = score(entry(**extra, **why))
    assert (scored.band, scored.core, scored.core_reason) == ("unreadable", True, reason)


def test_a_close_page_meaning_does_not_erase_the_core() -> None:
    scored = score(entry(event_date=None), similarity=0.9)
    assert (scored.band, scored.core_reason) == ("possible", "undated")


def test_every_reason_is_one_of_the_contracts_keys() -> None:
    assert {reason for _, reason in CORE} == set(get_args(CoreReason))
