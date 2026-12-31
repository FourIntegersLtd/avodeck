"""Slice A: what a second sort of a version makes of an entry it sorted before (decision 0048): never a lower pile,
never out of the core, never a lost place, unless the words that were the evidence have left the entry."""

from __future__ import annotations

import pytest

from app.features.pipeline.focus import Hit, Scored, Stored, never_lower

HIT, OTHER = Hit("t1", "p1", ("w1",)), Hit("t2", "p1", ("w4",))


@pytest.mark.parametrize("before", ["match", "possible", "always", "unreadable", "none"])
@pytest.mark.parametrize("now", ["match", "possible", "always", "unreadable", "none"])
def test_the_pile_is_the_higher_of_the_two(before: str, now: str) -> None:
    order = ["none", "possible", "always", "match", "unreadable"]
    got = never_lower(
        Scored("e", now, 0.25, (HIT,) if now == "match" else ()),
        Stored(before, 0.75, (HIT,) if before == "match" else ()),
        raised=before == "possible" or now == "possible",
        raises_recorded=True,
    )
    assert got.band == max(before, now, key=order.index)


def test_the_places_found_add_up_and_the_higher_score_stands() -> None:
    got = never_lower(
        Scored("e", "match", 0.5, (OTHER,)), Stored("match", 0.75, (HIT, OTHER)), raised=True, raises_recorded=True
    )
    assert (got.band, got.score, got.matched) == ("match", 0.75, (HIT, OTHER))


def test_the_core_and_its_first_reason_stay() -> None:
    now = Scored("e", "none", 0.0, ())
    before = Stored("none", 0.0, (), "undated")
    assert never_lower(now, before, raised=False, raises_recorded=True).core_reason == "undated"
    now = Scored("e", "none", 0.0, (), core_reason="period")
    assert never_lower(now, before, raised=False, raises_recorded=True).core_reason == "undated"
    assert never_lower(now, None, raised=False, raises_recorded=True).core_reason == "period"


@pytest.mark.parametrize(
    ("before", "raised", "band"),
    [
        (Stored("match", 0.75, ()), False, "none"),
        (Stored("match", 0.75, ()), True, "possible"),
        (Stored("match", 0.75, (), "kind"), False, "always"),
        (Stored("possible", 0.5, ()), False, "none"),
    ],
)
def test_a_pile_whose_evidence_left_the_entry_is_not_kept(before: Stored, raised: bool, band: str) -> None:
    got = never_lower(Scored("e", "none", 0.0, ()), before, raised=raised, raises_recorded=True)
    assert got.band == band and got.score == (0.5 if raised else 0.0)


def test_a_possible_entry_from_before_raises_were_recorded_stays() -> None:
    got = never_lower(Scored("e", "none", 0.0, ()), Stored("possible", 0.7, ()), raised=False, raises_recorded=False)
    assert (got.band, got.score) == ("possible", 0.7)


def test_an_entry_a_search_raised_is_never_in_no_pile() -> None:
    got = never_lower(Scored("e", "none", 0.0, ()), None, raised=True, raises_recorded=True)
    assert (got.band, got.score) == ("possible", 0.5)


@pytest.mark.parametrize(
    ("same_rules", "now", "before", "raised", "band"),
    [
        (True, "none", Stored("unreadable", 0.0, ()), False, "none"),
        (True, "none", Stored("unreadable", 0.0, ()), True, "possible"),
        (True, "none", Stored("unreadable", 0.0, (), "source"), False, "always"),
        (True, "match", Stored("unreadable", 0.0, ()), True, "match"),
        (True, "unreadable", Stored("unreadable", 0.0, ()), False, "unreadable"),
        (False, "none", Stored("unreadable", 0.0, ()), False, "unreadable"),
        (True, "none", Stored("match", 0.75, (HIT,)), True, "match"),
    ],
)
def test_only_a_page_that_can_be_read_now_under_the_same_rules_stops_being_unreadable(
    same_rules: bool, now: str, before: Stored, raised: bool, band: str
) -> None:
    got = never_lower(Scored("e", now, 0.0, ()), before, raised=raised, raises_recorded=True, same_rules=same_rules)
    assert got.band == band
