"""Slice A: the always-shown window of days around the index event (decision 0039, "Always-shown categories").

An entry whose own date (`record_entries.event_date`, one date) is within the pack's `days_around_index` days of the
index date, either side and inclusive at both ends, lands in `always` with the reason `index_window`, by the same
precedence as the pack's always-shown entry kinds and source types (unreadable, match, always, possible, none).
No index date, no window in the pack, or an entry without a date: the rule does nothing. The window comes from the
pack (the fixture pack here, where it is not the launch number), never from the code. The scorer sees dates and
reason keys only; none is logged or stored as text. Words are made up.
"""

from __future__ import annotations

import dataclasses
import uuid
from datetime import date, timedelta

import pytest

from app.core.contracts.focus import AcceptedTerm
from app.core.packs import default_library
from app.features.pipeline import focus
from tests.support.packs import FIXTURE, LAUNCH

INDEX = date(2021, 6, 15)
RULES = focus.Rules.from_pack(default_library().combine(*FIXTURE.codes))
DAYS = RULES.days_around_index
PAGE = uuid.uuid4()


def entry(
    text: str = "Eczema review settled",
    *,
    event_date: date | None = None,
    kind: str = "consultation",
    source_type: str | None = "primary_care_record",
    unreadable: bool = False,
) -> focus.Entry:
    return focus.Entry(
        entry_id=uuid.uuid4(),
        page_id=PAGE,
        kind=kind,
        source_type=source_type,
        ocr_confidence=0.9,
        handwriting=False,
        unreadable=unreadable,
        words=tuple(focus.Word(f"w{n}", w) for n, w in enumerate(text.split(), start=1)),
        event_date=event_date,
    )


def term(text: str) -> AcceptedTerm:
    return AcceptedTerm(
        id=uuid.uuid4(), issue_id=uuid.uuid4(), term=text, topic_key="zz_topic", abbreviations=(), fact_kinds=()
    )


def score(e: focus.Entry, *, index: date | None = INDEX, rules: focus.Rules = RULES, terms=(), **kw):  # type: ignore[no-untyped-def]
    return focus.score_entry(e, list(terms), rules, index_date=index, **kw)


def test_the_window_is_the_packs_and_is_not_the_launch_number() -> None:
    launch = focus.Rules.from_pack(default_library().combine(*LAUNCH.codes))
    assert DAYS > 0 and launch.days_around_index > 0 and DAYS != launch.days_around_index


@pytest.mark.parametrize(
    "offset", [-DAYS, -1, 0, 1, DAYS], ids=["before-edge", "day-before", "same", "day-after", "after-edge"]
)
def test_an_entry_inside_the_window_or_exactly_on_a_boundary_is_always_shown_with_its_reason(offset: int) -> None:
    scored = score(entry(event_date=INDEX + timedelta(days=offset)))
    assert (scored.band, scored.reason, scored.matched) == ("always", "index_window", ())


@pytest.mark.parametrize("offset", [-DAYS - 1, DAYS + 1, -400, 400], ids=["before", "after", "far-before", "far-after"])
def test_an_entry_just_outside_the_window_is_not_moved(offset: int) -> None:
    scored = score(entry(event_date=INDEX + timedelta(days=offset)))
    assert (scored.band, scored.reason) == ("none", None)


def test_no_index_date_means_the_rule_does_nothing() -> None:
    assert score(entry(event_date=INDEX), index=None).band == "none"


def test_an_entry_with_no_date_is_not_moved() -> None:
    assert score(entry(event_date=None)).band == "none"


def test_a_pack_with_no_window_does_nothing() -> None:
    none = dataclasses.replace(RULES, days_around_index=0)
    assert score(entry(event_date=INDEX), rules=none).band == "none"


def test_the_window_is_not_used_when_rules_are_built_without_it() -> None:
    bare = focus.Rules(always_kinds=frozenset(), always_source_types=frozenset(), min_ocr_confidence=0.5)
    assert bare.days_around_index == 0 and score(entry(event_date=INDEX), rules=bare).band == "none"


def test_a_match_stays_a_match_and_an_unreadable_page_stays_unreadable_inside_the_window() -> None:
    inside = INDEX + timedelta(days=1)
    matched = score(entry("Seen with chest pain", event_date=inside), terms=[term("chest pain")])
    assert (matched.band, matched.reason) == ("match", None) and matched.matched
    faint = score(entry("Eczema review", event_date=inside, unreadable=True))
    assert (faint.band, faint.reason) == ("unreadable", None)


def test_the_window_beats_possible_and_the_packs_own_always_reasons_come_first() -> None:
    inside = INDEX + timedelta(days=1)
    assert score(entry(event_date=inside), similarity=0.99).band == "always"
    kind = sorted(RULES.always_kinds)[0]
    assert score(entry(kind=kind, event_date=inside)).reason == "entry_kind"
    source = sorted(RULES.always_source_types)[0]
    assert score(entry(source_type=source, event_date=inside)).reason == "source_type"
    assert score(entry(kind=kind)).reason == "entry_kind"  # the same reasons with no window in play
    assert score(entry(source_type=source), index=None).reason == "source_type"
