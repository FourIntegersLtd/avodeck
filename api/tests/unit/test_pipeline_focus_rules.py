"""Slice A: the rules search of focused review (decision 0048; `focus_rules`).

It reads the facts already extracted from an entry (results, medicines, appointments) and raises those a rule of the
case's topics names. "Outside the range" is always the range printed on the page: no number is written in the code.
What cannot be compared is raised, never dropped, and an entry with no such fact is searched for the rule's own words.
Rules and words are made up.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.core.contracts.focus import EntryRaise
from app.core.focus_rules import (
    AppointmentFields,
    AppointmentRule,
    DrugFields,
    DrugRule,
    ResultFields,
    ResultRule,
    RuleFacts,
)
from app.core.packs import PackLibrary, default_library
from app.evals import focus_routes
from app.features.pipeline import focus
from app.features.pipeline.focus_rule_route import RuleSearch
from tests.support.packs import FIXTURE, FIXTURE_ROOT, REPO

PACK = default_library().combine(*FIXTURE.codes)
ALPHA = "zz_alpha_topic"
TWIN = REPO / "api" / "tests" / "fixtures" / "focus" / "zz_alpha_topic.json"
FACTS = RuleFacts(
    results=ResultFields("zz_result", "test", "value", "unit", "range", "flag"),
    drugs=DrugFields("zz_drug", "name"),
    appointments=(AppointmentFields("zz_sent", ("to", "why")), AppointmentFields("zz_missed", ("what",))),
)
LOW = ResultRule("low", "zz_low", ("zzcount",), ("below_range",), ("zzdown",))
HIGH = ResultRule("high", "zz_high", ("zzcount",), ("above_range",))
EITHER = ResultRule("either", "zz_either", ("zzcount",), ("outside_range",))
WORDED = ResultRule("worded", "zz_found", ("zztrace",), (), ("zzfound",))
PILL = DrugRule("pill", "zz_remedy", ("zzpill", "zz syrup"))
SENT = AppointmentRule("sent", "zz_visit", ("zz_sent",), ("zzscan",))


def fact(kind: str, *word_ids: str, **fields: Any) -> focus.EntryFact:
    return focus.EntryFact(kind, fields, word_ids or ("w2", "w3"))


def result(value: Any = "5", printed: str | None = None, *, test: str = "zzcount", **more: Any) -> focus.EntryFact:
    return fact("zz_result", test=test, value=value, **({"range": printed} if printed else {}), **more)


def entry(text: str = "zz one two three", *facts: focus.EntryFact) -> focus.Entry:
    return focus.Entry(
        entry_id="e1",
        page_id="p1",
        kind="zz_plain",
        source_type=None,
        ocr_confidence=0.9,
        handwriting=False,
        unreadable=False,
        words=tuple(focus.Word(f"w{n}", w) for n, w in enumerate(text.split(), start=1)),
        facts=facts,
    )


def search(*rules: Any) -> RuleSearch:
    return RuleSearch(
        facts=FACTS,
        results=tuple(r for r in rules if isinstance(r, ResultRule)),
        drugs=tuple(r for r in rules if isinstance(r, DrugRule)),
        appointments=tuple(r for r in rules if isinstance(r, AppointmentRule)),
    )


def reasons(of: focus.Entry, *rules: Any) -> list[str | None]:
    raises = search(*rules).raises(of)
    assert all(r.route == "rules" and r.word_ids and r.term_id is None for r in raises)
    return [r.reason_key for r in raises]


# A result against the range printed beside it -------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "printed", "raised"),
    [
        ("5", "10 - 20", "low either"),
        ("25", "10 - 20", "high either"),
        ("15", "10 - 20", ""),
        ("10", "10 - 20", ""),
        ("20", "(10-20)", ""),
        ("9.9", "10 zz 20", "low either"),
        ("9.9", "[10.0 \N{EN DASH} 20.0]", "low either"),
        ("1,250", "150 - 400", "low high either"),  # a comma may be a decimal sign: it is not guessed
        ("5", "< 5", "high either"),
        ("4.9", "< 5", ""),
        ("5", "<= 5", ""),
        ("60", "> 60", "low either"),
        ("61", "> 60", ""),
        ("60", "\N{GREATER-THAN OR EQUAL TO}60", ""),
        ("<4", "0 - 5", "low either"),  # it may be below 0 for all the page says
        ("<4", "4 - 10", "low either"),
        ("> 90", "10 - 90", "high either"),
        ("> 80", "10 - 90", "high either"),  # it may be: that is enough
        ("< 4", "< 10", ""),
    ],
)
def test_a_result_is_compared_with_the_printed_range_only(value: str, printed: str, raised: str) -> None:
    found = reasons(entry("zz a b", result(value, printed)), LOW, HIGH, EITHER)
    assert found == [f"zz_{r}" for r in raised.split()]


@pytest.mark.parametrize(
    ("value", "printed"),
    [
        ("5", None),  # no range printed
        ("5", "see over"),
        ("5", "20 - 10"),
        ("5", "10 - 20 - 30"),
        ("five", "10 - 20"),
        ("15?", "10 - 20"),
        ("1S", "10 - 20"),
        ("", "10 - 20"),
        (None, "10 - 20"),
        ("15 zq", "10 - 20"),  # another unit than the one read
    ],
)
def test_what_cannot_be_compared_is_raised(value: str | None, printed: str | None) -> None:
    assert reasons(entry("zz a b", result(value, printed)), LOW, HIGH) == ["zz_low", "zz_high"]


def test_the_unit_may_be_printed_with_the_value_or_the_range() -> None:
    assert reasons(entry("zz a b", result("15 zu/L", "10 - 20 ZU/L", unit="zu/L")), EITHER) == []
    assert reasons(entry("zz a b", result("5 zu/L", "10 - 20", unit="zu/L")), EITHER) == ["zz_either"]


def test_a_number_field_is_read_as_well_as_text() -> None:
    assert reasons(entry("zz a b", result(15, "10 - 20")), EITHER) == []


def test_the_flag_or_the_value_may_say_it_in_the_rules_words() -> None:
    assert reasons(entry("zz a b", result("15", "10 - 20", flag="ZZDOWN")), LOW) == ["zz_low"]
    assert reasons(entry("zz a b", result("zzdown")), LOW) == ["zz_low"]


def test_a_rule_of_words_only_needs_them_unless_the_value_is_missing() -> None:
    assert reasons(entry("zz a b", result("zzfound", test="zztrace")), WORDED) == ["zz_found"]
    assert reasons(entry("zz a b", result("zzclear", test="zztrace")), WORDED) == []
    assert reasons(entry("zz a b", result("", test="zztrace")), WORDED) == ["zz_found"]


def test_only_the_rules_own_tests_count_and_one_wrong_letter_is_forgiven() -> None:
    assert reasons(entry("zz a b", result("5", "10 - 20", test="zzother")), LOW) == []
    assert reasons(entry("zz a b", result("5", "10 - 20", test="serum zzcount")), LOW) == ["zz_low"]
    assert reasons(entry("zz a b", result("5", "10 - 20", test="zzcuont")), LOW) == ["zz_low"]


# Medicines and appointments -------------------------------------------------------------------------------


def test_a_medicine_and_an_appointment_are_raised_by_name() -> None:
    assert reasons(entry("zz a b", fact("zz_drug", name="Zz Syrup 5")), PILL) == ["zz_remedy"]
    assert reasons(entry("zz a b", fact("zz_drug", name="zzother")), PILL) == []
    assert reasons(entry("zz a b", fact("zz_sent", to="zz place", why="zzscan")), SENT) == ["zz_visit"]
    assert reasons(entry("zz a b", fact("zz_sent", to="zz place", why="zzrest")), SENT) == []


def test_an_appointment_rule_reads_only_its_own_kinds_and_their_named_fields() -> None:
    assert reasons(entry("zz a b", fact("zz_missed", what="zzscan")), SENT) == []
    assert reasons(entry("zz a b", fact("zz_sent", to="zz place", other="zzscan")), SENT) == []


def test_a_raise_cites_the_facts_words_inside_the_entry_in_reading_order() -> None:
    (found,) = search(LOW).raises(entry("zz one two three", fact("zz_result", "w4", "w9", "w2", test="zzcount")))
    assert found.word_ids == ("w2", "w4")


# No such fact: the rule's words ---------------------------------------------------------------------------


def test_an_entry_with_no_facts_is_searched_for_the_rules_names_and_words() -> None:
    assert reasons(entry("the zzcount was 15"), LOW) == ["zz_low"], "a value in plain text cannot be compared"
    assert reasons(entry("it is zzdown again"), LOW) == ["zz_low"]
    assert reasons(entry("took zz syrup"), PILL) == ["zz_remedy"]
    assert reasons(entry("zzscan booked"), SENT) == ["zz_visit"]
    assert reasons(entry("zz nothing here"), LOW, PILL, SENT) == []


def test_when_other_facts_were_read_the_name_must_stand_in_the_entry() -> None:
    """The extraction worked, so an outcome word alone says nothing about this test; its name still does."""
    other = fact("zz_note", text="zz")
    assert reasons(entry("it is zzdown again", other), LOW) == []
    assert reasons(entry("the zzcount was 15", other), LOW) == ["zz_low"]
    assert reasons(entry("took zz syrup", other), PILL) == ["zz_remedy"]
    assert reasons(entry("zzscan booked", other), SENT) == ["zz_visit"]


def test_a_fact_that_does_not_say_what_it_is_of_counts_as_no_fact() -> None:
    assert reasons(entry("the zzcount was 15", result("15", "10 - 20", test="")), LOW) == ["zz_low"]
    assert reasons(entry("took zz syrup", fact("zz_drug")), PILL) == ["zz_remedy"]


def test_every_place_is_cited_and_none_twice() -> None:
    found = search(LOW).raises(entry("zzcount zzdown zz zzcount"))
    assert [r.word_ids for r in found] == [("w1",), ("w2",), ("w4",)]
    same = ResultRule("again", "zz_low", ("zzcount",), ("below_range",))
    assert len(search(LOW, same).raises(entry("zz a b", result("5", "10 - 20")))) == 1


# The pack, the sort and the gate --------------------------------------------------------------------------


def test_there_is_no_search_when_the_topics_have_no_rules() -> None:
    assert RuleSearch.from_pack(PACK, ("zz_beta_topic",)) is None
    assert RuleSearch.from_pack(PACK, ()) is None
    assert RuleSearch.from_pack(PACK, ("zz_not_in_the_pack_now",)) is None


def test_the_packs_rules_and_fields_are_used() -> None:
    found = RuleSearch.from_pack(PACK, (ALPHA, "zz_not_in_the_pack_now"))
    assert found is not None
    low = entry("zz a b", fact("measurement", name="zzcount", value="3"))
    assert [r.reason_key for r in found.raises(low)] == ["zz_low_measure"]
    drug = entry("zz a b", fact("measurement", name="zz", via="zzpill"))
    assert [r.reason_key for r in found.raises(drug)] == ["zz_remedy"]


def test_a_raise_puts_the_entry_in_a_pile_and_is_ids_and_keys_only() -> None:
    of = entry("zz a b", fact("zz_drug", name="zzpill"))
    scored = focus.score_entry(of, (), focus.Rules.from_pack(PACK), raised=search(PILL).raises(of))
    assert scored.band == "possible"
    (found,) = scored.raises
    EntryRaise(
        entry_id=uuid.uuid4(), route=found.route, reason_key=found.reason_key, word_ids=found.word_ids, term_id=None
    )
    assert "zzpill" not in repr(of) + repr(of.facts) + repr(found), "no page text in a repr"


def test_it_passes_its_gate_over_the_fixture_twin() -> None:
    twin = focus_routes.load(TWIN, PackLibrary((FIXTURE_ROOT,)))
    assert twin.assigned("rules") == {"zza-p01", "zza-p02", "zza-p03"}
    assert focus_routes.gate(twin, "rules") == []
