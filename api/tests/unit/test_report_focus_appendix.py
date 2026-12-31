"""Slice F: the facts the "What I reviewed" appendix states for a focused review (decision 0048).

Counts, dates and page-level opening only. It never gives a percentage, says how well the searches work or names AI
unless a search that uses it ran, under the launch packs and the fixture packs alike.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

import pytest

from app.core.contracts.focus import ROUTES, FocusPeriod, RouteRun, VersionSpotCheck
from app.core.packs import MergedPack, default_library
from app.features.report.scope_facts import EntryOpened, ScopeFacts, fact_lines
from app.features.report.words import _WORDS, word
from tests.support.packs import BOTH, Combo

NOW = datetime(2026, 1, 1, tzinfo=UTC)
CLAIMS = re.compile(r"%|per ?cent|recall|accura|sensitiv|reliab|confiden|probab|complete|\ball relevant|certain", re.I)


@pytest.fixture(params=BOTH, ids=["launch", "fixture"])
def pack(request: pytest.FixtureRequest) -> MergedPack:
    combo: Combo = request.param
    return default_library().combine(*combo.codes)


def run(route: str, status: str, considered: int = 0, raised: int = 0, missed: int = 0) -> RouteRun:
    return RouteRun.model_validate(
        {
            "route": route,
            "status": status,
            "considered": considered,
            "raised": raised,
            "not_covered": missed,
            "started_at": NOW,
            "finished_at": NOW,
        }
    )


def check(version: int, drawn: int, relevant: int, not_relevant: int) -> VersionSpotCheck:
    return VersionSpotCheck(
        version=version,
        focus_version_id=uuid.uuid4(),
        done=relevant + not_relevant == drawn,
        drawn=drawn,
        relevant=relevant,
        not_relevant=not_relevant,
    )


@pytest.fixture
def facts(pack: MergedPack) -> ScopeFacts:
    first, second = (str(k["key"]) for k in pack.entry_kinds()[:2])
    return ScopeFacts(
        period=FocusPeriod(start=date(2019, 1, 1), end=date(2020, 6, 30), source="expert"),
        core=("period", "period", "undated", "kind", "source"),
        core_read=4,
        entries=(
            EntryOpened(second, 2020, False),
            EntryOpened(first, 2019, True),
            EntryOpened(first, 2019, False),
            EntryOpened(first, None, True),
        ),
        routes=("words", "codes", "meaning", "rules"),
        runs=(
            run("words", "ran", 40, 12),
            run("codes", "failed", 0, 0, 40),
            run("meaning", "partial", 30, 5, 10),
            run("ai_read", "off"),
        ),
        checks=(check(1, 5, 1, 4), check(2, 8, 2, 1), check(3, 100, 0, 100)),
        current=3,
    )


def text(facts: ScopeFacts, pack: MergedPack) -> str:
    return "\n".join(fact_lines(facts, pack))


def test_the_core_its_dates_how_it_was_defined_and_how_much_was_read(pack: MergedPack, facts: ScopeFacts) -> None:
    said = text(facts, pack)
    assert "2019" in said and "2020" in said and "January" in said and "June" in said
    assert "I was to read 5 entries in full whatever the searches found" in said
    assert "I marked 4 of them as read" in said
    assert "2 dated in that period, 1 with no date, 1 of a kind that is always read, 1 from a source" in said


@pytest.mark.parametrize("source", ["expert", "index_date", None])
def test_who_set_the_period_is_stated(source: str | None, pack: MergedPack, facts: ScopeFacts) -> None:
    period = None if source is None else FocusPeriod.model_validate({**dict(facts.period or ()), "source": source})
    said = text(replace(facts, period=period), pack)
    assert ("I set the dates I would read in full: " in said) is (source == "expert")
    assert ("either side of the date of the event" in said) is (source == "index_date")
    assert ("No dates to read in full were set." in said) is (source is None)


def test_entries_opened_and_not_opened_by_type_and_by_year(pack: MergedPack, facts: ScopeFacts) -> None:
    lines = fact_lines(facts, pack)
    first, second = (str(k["key"]).replace("_", " ") for k in pack.entry_kinds()[:2])
    assert any(f"{first}: 2 opened, 1 not opened; {second}: 0 opened, 1 not opened" in line.lower() for line in lines)
    assert any("2019: 1 opened, 1 not opened; 2020: 0 opened, 1 not opened; no date: 1 opened" in s for s in lines)
    assert "I opened 2 and did not open 2." in "\n".join(lines)


def test_each_search_says_whether_it_ran_ran_in_part_failed_or_was_off(pack: MergedPack, facts: ScopeFacts) -> None:
    lines = [s for s in fact_lines(facts, pack) if s.startswith("Search")]
    assert len(lines) == len(ROUTES)
    words, codes, meaning, rules, ai_read = lines
    assert "ran" in words and "40 entries" in words and "12" in words
    assert "did not run" in codes and "40 entries" in codes
    assert "ran in part" in meaning and "30 entries" in meaning and "10 entries" in meaning
    assert "no record that it ran" in rules  # switched on when the issues were confirmed, with no record of a run
    assert "switched off" in ai_read


def test_a_search_that_was_on_with_nothing_to_look_for_is_not_called_switched_off(
    pack: MergedPack, facts: ScopeFacts
) -> None:
    lines = fact_lines(replace(facts, runs=(run("words", "ran", 4), run("codes", "off"), run("rules", "off"))), pack)
    codes, ai_read = (next(s for s in lines if s.startswith(w)) for w in ("Search for codes", "Search by reading"))
    assert "did not run" in codes and "nothing to look for" in codes and "switched off" not in codes
    assert "switched off" in ai_read


def test_the_search_by_meaning_says_what_it_compared(pack: MergedPack, facts: ScopeFacts) -> None:
    assert "Search for pages close in meaning to the issues above" in text(facts, pack)
    said = text(replace(facts, meaning_by_entry=True), pack)
    assert "Search for entries close in meaning" in said and "Search for pages" not in said


def test_reading_is_by_page_and_the_appendix_says_so(pack: MergedPack, facts: ScopeFacts) -> None:
    assert "An entry counts as read when its page was marked as read." in text(facts, pack)


def test_entries_the_sort_did_not_reach_and_pages_with_no_entries_are_stated(
    pack: MergedPack, facts: ScopeFacts
) -> None:
    said = text(replace(facts, unsorted=3, unsorted_read=2, unlisted=(4, 5, 9)), pack)
    assert "Entries that were not sorted, so no search looked at them: 3. I marked 2 of them as read." in said
    assert "The entries on these pages could not be listed by computer, so no search looked at them: 4-5, 9" in said
    assert "not sorted" not in text(facts, pack) and "could not be listed" not in text(facts, pack)


def test_a_version_with_no_record_of_its_searches_says_so(pack: MergedPack, facts: ScopeFacts) -> None:
    said = text(replace(facts, runs=(), core=(), core_read=0), pack)
    assert "No record was kept of which searches ran" in said
    assert "No list of entries to read in full was made" in said and "I marked 0 of them" not in said


def test_no_sentence_of_the_report_uses_a_name_the_screens_do_not(pack: MergedPack) -> None:
    """The screens say "The dates you will read in full" and "Must read in full" (glossary)."""
    assert not [key for key, said in _WORDS["en"].items() if "must-read" in said.lower()]


def test_every_earlier_check_is_stated_with_its_size_and_finds(pack: MergedPack, facts: ScopeFacts) -> None:
    said = text(facts, pack)
    assert "(version 1)" in said and "5 entries" in said and "I marked 1 as relevant and 4 as not relevant" in said
    assert "(version 2)" in said and "I marked 3 of 8 entries: 2 as relevant and 1 as not relevant" in said
    assert "(version 3)" not in said  # the current one has its own line, above these


def test_the_appendix_says_what_the_searches_did_and_never_judges_the_records(
    pack: MergedPack, facts: ScopeFacts
) -> None:
    """FR-13: an entry is one "the searches did not pick up", never one that "did not match my issues"."""
    assert "I looked at 5 entries the searches did not pick up. I marked 1 as relevant" in text(facts, pack)
    ours = [said for key, said in _WORDS["en"].items() if key.startswith("scope_")]
    assert ours and not [said for said in ours if re.search(r"\bmatch", said)]


def test_no_sentence_claims_more_than_was_recorded() -> None:
    """The must-read list, unsorted and unreadable entries are left out of the sample whether or not a search raised
    them, so an empty or fully checked sample says nothing about every entry; and marking one entry marks its page."""
    ours = " ".join(said for key, said in _WORDS["en"].items() if key.startswith("scope_"))
    for claim in ("picked up every", "every entry the searches", "entry by entry"):
        assert claim not in ours, claim


def test_what_a_sample_does_not_show(pack: MergedPack, facts: ScopeFacts) -> None:
    limit = "It does not show what is in the entries I did not look at."
    assert limit in text(facts, pack)
    assert limit not in text(replace(facts, checks=()), pack)


@pytest.mark.parametrize(("status", "named"), [("ran", True), ("partial", True), ("failed", False), ("off", False)])
def test_ai_is_named_only_when_a_search_that_uses_it_ran(
    status: str, named: bool, pack: MergedPack, facts: ScopeFacts
) -> None:
    looked = 5 if status in ("ran", "partial") else 0
    said = text(replace(facts, runs=(run("ai_read", status, looked, 0, 0 if status in ("ran", "off") else 3),)), pack)
    assert "A computer sorted the records and set the order they were shown to me in." in said
    assert bool(re.search(r"\bAI\b", said)) is named


@pytest.mark.parametrize("bare", [False, True])
def test_no_percentage_and_no_claim_about_how_well_it_works(bare: bool, pack: MergedPack, facts: ScopeFacts) -> None:
    if bare:
        facts = ScopeFacts(None, (), 0, (), ("words",), (), (), 1)
    lines = fact_lines(facts, pack)
    assert lines and not [s for s in lines if CLAIMS.search(s)]


ORDER_ONLY = "The AI model only suggested the order in which to read the entries."


@pytest.mark.parametrize("status", ["ran", "partial", "failed", "off", "missing"])
def test_the_ai_read_states_its_run_what_it_missed_and_that_it_only_suggested_an_order(
    status: str, pack: MergedPack, facts: ScopeFacts
) -> None:
    """The search by an AI model is stated as the others are; that it only suggested a reading order is said only when
    it read something."""
    runs: dict[str, tuple[Any, ...]] = {
        "ran": ("ran", 9, 2, 0),
        "partial": ("partial", 5, 1, 4),
        "failed": ("failed", 0, 0, 9),
        "off": ("off",),
    }
    found = (run("ai_read", *runs[status]),) if status in runs else (run("words", "ran", 9),)
    lines = fact_lines(replace(facts, runs=found, routes=("words", "ai_read")), pack)
    said = next(s for s in lines if s.startswith(("Search by an AI", "Search by reading")))
    expected = {
        "ran": "ran. It looked at 9 entries and put forward 2.",
        "partial": "ran in part. It looked at 5 entries and put forward 1. It could not look at 4 entries.",
        "failed": "did not run. It could not look at 9 entries.",
        "off": "did not run. It had nothing to look for.",
        "missing": "there is no record that it ran.",
    }
    assert said.endswith(expected[status])
    assert (ORDER_ONLY in lines) is (status in ("ran", "partial"))
    assert not [s for s in lines if CLAIMS.search(s)]


@pytest.mark.parametrize("route", ["words", "ai_read"])
def test_with_pages_set_aside_a_search_says_when_its_numbers_were_counted(
    route: str, pack: MergedPack, facts: ScopeFacts
) -> None:
    """The numbers are those of the last sort, and setting a page aside later queues none. What a search looked at was
    counted without the pages set aside then, what it could not look at with them. So the line says when it was
    counted, never that all of it is on pages not set aside now. A search whose only gap is on a page set aside is not
    said to have failed to run."""

    def said(status: str, considered: int, raised: int, missed: int) -> str:
        found = replace(
            facts, aside=1, routes=("words", "ai_read"), runs=(run(route, status, considered, raised, missed),)
        )
        lines = fact_lines(found, pack)
        assert not [s for s in lines if CLAIMS.search(s)]
        return next(s for s in lines if "looked at" in s and s.startswith("Search "))

    assert said("partial", 2, 1, 1).endswith(
        ": ran in part. When the records were last sorted, it looked at 2 entries and put forward 1, not counting"
        " pages already set aside then. It could not look at 1 entry. This can include entries on pages that were set"
        " aside."
    )
    failed = said("failed", 0, 0, 1)
    assert "did not run" not in failed
    assert failed.endswith(
        ": when the records were last sorted, it looked at no entries, not counting pages already set aside then. It"
        " could not look at 1 entry. This can include entries on pages that were set aside."
    )
    assert said("ran", 2, 1, 0).endswith(
        ": ran. When the records were last sorted, it looked at 2 entries and put forward 1, not counting pages already"
        " set aside then."
    )


def test_entries_on_pages_only_suggested_as_copies_are_counted_and_said_to_be(
    pack: MergedPack, facts: ScopeFacts
) -> None:
    """The screens list a suggested copy with the copies, but only a confirmed one is set aside: the totals keep its
    entries and say how many there are (WRONG-010). Nothing is said when there are none."""
    said = fact_lines(replace(facts, copies=2, core_copies=1), pack)
    core = next(s for s in said if "I was to read" in s)
    entries = next(s for s in said if s.startswith("The records hold"))
    assert "I was to read 5 entries in full" in core and "The records hold 4 entries" in entries
    assert core.endswith(
        " The list I was to read in full includes 1 entry on pages suggested as copies, which I have not confirmed."
    )
    assert entries.endswith(" The total includes 2 entries on pages suggested as copies, which I have not confirmed.")
    assert not [s for s in said if CLAIMS.search(s)]
    assert "copies" not in text(facts, pack)


def test_entries_of_an_earlier_check_that_are_no_longer_in_the_records_are_counted(
    pack: MergedPack, facts: ScopeFacts
) -> None:
    lines = fact_lines(replace(facts, gone={1: 2, 2: 1, 3: 7}), pack)
    first, second = (next(s for s in lines if f"(version {n})" in s) for n in (1, 2))
    assert first.endswith("1 as relevant and 4 as not relevant. No longer in the records: 2 entries.")
    assert second.endswith("2 as relevant and 1 as not relevant. No longer in the records: 1 entry.")
    assert "No longer in the records" not in text(facts, pack)


def test_the_picture_sent_to_a_colleague_carries_the_name_the_screens_use() -> None:
    """The screens say "Checks by colleagues"; "spot check" is the expert's own sample of the records."""
    assert word("en", "spot_check_watermark", ref="1a2b3c4d") == "Check by a colleague 1a2b3c4d"


def test_entries_whose_date_is_to_check_are_their_own_group_not_a_year(pack: MergedPack, facts: ScopeFacts) -> None:
    kind = facts.entries[0].kind
    entries = (*facts.entries, EntryOpened(kind, 1945, True, to_check=True))
    lines = fact_lines(replace(facts, entries=entries), pack)
    by_year = next(line for line in lines if line.startswith("Entries by year"))
    assert "date to check: 1 opened, 0 not opened" in by_year and "1945" not in by_year
