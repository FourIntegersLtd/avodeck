"""One printed row read twice (decision 0049 rule 4): a faulted reading gives way to the sound one that cites all
its words, and one date written two ways is one date. Every value here is invented.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from app.core.config import LaneConfig, LaneSettings
from app.core.packs import default_library
from app.features.pipeline import lanes, merge, repo, sweep
from app.features.pipeline.lane_types import FieldValue, PointedFact
from tests.support.packs import LAUNCH
from tests.unit.test_pipeline_lane_router_fixes_unit import pointed, words_of
from tests.unit.test_pipeline_lane_router_second_unit import page_of, run_of
from tests.unit.test_pipeline_merge import ORDER, RULES, fact, merged, words

pytestmark = pytest.mark.anyio


def folded(first: PointedFact, second: PointedFact) -> PointedFact:
    (one,) = merged([first], [second]).facts
    assert merged([first], [second]).possible_duplicates == ()
    return one


def both_kept(first: PointedFact, second: PointedFact) -> None:
    for one, other in ((first, second), (second, first)):
        assert sorted(merged([one], [other]).facts, key=repr) == sorted((first, second), key=repr)


def sound_result(answer: str = "a2") -> PointedFact:
    return fact("result", (1, 2), test=("Lymphocytes", (1,)), value=("2.7", (2,)), answer=answer)


def poor_result(answer: str = "a1") -> PointedFact:
    return fact("result", (1, 2), test=("Lymphocytes 2.7", (1, 2)), incomplete=True, answer=answer)


# --- a faulted reading inside a sound one -----------------------------------------------------------


def test_an_incomplete_reading_gives_way_to_the_sound_one_in_either_order() -> None:
    for first, second in ((poor_result(), sound_result()), (sound_result(), poor_result())):
        one = folded(first, second)
        assert one.fields == sound_result().fields
        assert (one.word_ids, one.incomplete, one.conflicts) == (words(1, 2), False, {})
        assert set(one.answer_ids) == {"a1", "a2"}
        assert one.answer_ids[0] == "a2"  # the reading shown is the sound one's


def test_a_reading_with_a_refused_field_gives_way_too() -> None:
    poor = replace(fact("result", (1,), test=("Lymphocytes", (1,))), field_refused=True)
    assert folded(poor, sound_result()).fields == sound_result().fields


def test_a_record_one_answer_read_cleanly_is_not_faulted() -> None:
    refused = replace(fact("result", (1,), test=("Lymphocytes", (1,))), field_refused=True)
    clean = fact("result", (1,), test=("Lymphocytes", (1,)), answer="a2")
    for first, second in ((refused, clean), (clean, refused)):
        assert not merged([first], [second]).facts[0].field_refused


def test_merging_in_steps_twice_or_at_once_gives_the_same() -> None:
    # As the packs have it, and unlike the stand-in above: a result with no value stays incomplete however often read.
    rules = replace(RULES, mandatory_fields={"result": ("test", "value")})

    def read(*answers: Any) -> merge.MergedPage:
        return merge.merge_page(answers, rules, ORDER)

    page = read([poor_result()], [sound_result()])
    assert len(page.facts) == 1
    assert read(read([poor_result()]).facts, [sound_result()]) == page
    assert read(page.facts) == page
    assert read([poor_result()], [sound_result()], [poor_result()]) == page


def test_a_proven_field_the_sound_reading_lacks_is_carried_over() -> None:
    poor = fact("result", (1, 2, 3), test=("ESR", (1,)), method=("rate mm", (2, 3)), incomplete=True)
    sound = fact("result", (1, 2, 3), test=("ESR", (1,)), value=("7", (2,)), unit=("mm", (3,)), answer="a2")
    assert folded(poor, sound).fields["method"] == FieldValue("rate mm", words(2, 3))


def test_a_field_whose_words_another_field_shows_is_not_carried_over() -> None:
    poor = fact("result", (1, 2), test=("ESR", (1,)), method=("7", (2,)), incomplete=True)
    sound = fact("result", (1, 2), test=("ESR", (1,)), value=("7", (2,)), answer="a2")
    assert folded(poor, sound).fields == sound.fields


# --- traps: what stays two -------------------------------------------------------------------------


def test_two_prescriptions_in_one_row_differing_only_in_dose() -> None:
    poor = fact("prescription", (1, 2), drug=("morphine", (1,)), dose=("5 mg", (2,)), incomplete=True)
    narrow = fact("prescription", (1, 3), drug=("morphine", (1,)), dose=("10 mg", (3,)), answer="a2")
    wide = fact("prescription", (1, 2, 3), drug=("morphine", (1,)), dose=("10 mg", (3,)), answer="a2")
    both_kept(poor, narrow)
    both_kept(poor, wide)


def test_two_results_of_one_test_in_one_row() -> None:
    poor = fact("result", (1, 2), test=("K", (1,)), value=("5.1", (2,)), incomplete=True)
    both_kept(poor, fact("result", (1, 3), test=("K", (1,)), value=("4.2", (3,)), answer="a2"))
    wide = fact("result", (1, 2, 3), test=("K", (1,)), value=("4.2", (3,)), previous=("5.1", (2,)), answer="a2")
    both_kept(poor, wide)


def test_an_equal_value_printed_twice_is_two() -> None:
    poor = fact("result", (1, 2), test=("K", (1,)), value=("5", (2,)), incomplete=True)
    sound = fact(
        "result",
        (1, 2, 3),
        test=("K", (1,)),
        value=("5", (3,)),
        previous=("5", (2,)),
        specimen=("K", (1,)),
        answer="a2",
    )
    both_kept(poor, sound)


def test_the_same_words_read_as_different_values_stay_two() -> None:
    poor = fact("prescription", (1, 2), drug=("morphine", (1,)), status=(True, (2,)), incomplete=True)
    both_kept(poor, fact("prescription", (1, 2), drug=("morphine", (1,)), status=(False, (2,)), answer="a2"))


def test_a_faulted_reading_sharing_only_some_words_is_kept() -> None:
    poor = fact("result", (2, 9), test=("ESR", (9,)), incomplete=True)
    both_kept(poor, sound_result())


def test_two_sound_facts_over_the_same_words_are_kept() -> None:
    both_kept(fact("result", (1, 2), test=("Lymphocytes 2.7", (1, 2))), sound_result())


def test_two_faulted_facts_are_both_kept() -> None:
    both_kept(poor_result(), replace(sound_result(), incomplete=True))


def test_a_fact_never_gives_way_to_another_kind() -> None:
    both_kept(fact("prescription", (1,), drug=("Lymphocytes", (1,)), incomplete=True), sound_result())


def test_a_faulted_reading_with_a_conflict_is_kept() -> None:
    conflicting = replace(poor_result(), conflicts={"flag": (FieldValue("H", words(1)), FieldValue("L", words(2)))})
    assert len(merged([conflicting], [sound_result()]).facts) == 2


def test_a_faulted_reading_inside_two_different_sound_facts_is_kept() -> None:
    poor = fact("prescription", (1,), drug=("morphine", (1,)), incomplete=True)
    first = fact("prescription", (1, 2), drug=("morphine", (1,)), dose=("5 mg", (2,)), answer="a2")
    second = fact("prescription", (1, 3), drug=("morphine", (1,)), dose=("10 mg", (3,)), answer="a2")
    assert merged([poor], [first, second]).facts == (poor, first, second)
    assert len(merged([poor], [second]).facts) == 1


def test_it_gives_way_to_the_one_sound_fact_that_does_not_differ_from_it() -> None:
    poor = fact("prescription", (1, 2), drug=("morphine", (1,)), dose=("5 mg", (2,)), incomplete=True)
    fits = fact(
        "prescription", (1, 2, 4), drug=("morphine", (1,)), dose=("5 mg", (2,)), route=("IV", (4,)), answer="a2"
    )
    other = fact("prescription", (1, 2, 3), drug=("morphine", (1,)), dose=("10 mg", (3,)), answer="a2")
    assert [f.word_ids for f in merged([poor], [fits, other]).facts] == [words(1, 2, 4), words(1, 2, 3)]


# --- one date written two ways -----------------------------------------------------------------------


def dates_read(*answers: list[PointedFact]) -> merge.MergedPage:
    date_of = merge.date_reader(default_library().combine(*LAUNCH.codes))
    return merge.merge_page(answers, RULES_DATED, ORDER, date_of)


RULES_DATED = replace(RULES, identity_fields={"result": ("test", "value", "date")})


def dated(written: str, ids: tuple[int, ...], answer: str = "a1") -> PointedFact:
    return fact("result", (1, 2, *ids), test=("HbA1c", (1,)), value=("48", (2,)), date=(written, ids), answer=answer)


def test_one_date_with_and_without_its_label_is_one_date() -> None:
    (one,) = dates_read([dated("COLLECTED 07/09/2004", (3, 4))], [dated("07/09/2004", (4,), "a2")]).facts
    assert one.fields["date"] == FieldValue("COLLECTED 07/09/2004", words(3, 4), (words(4),))
    assert one.conflicts == {}


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("07/09/2004", "08/09/2004"),
        ("07/09/04", "07/09/2004"),  # a two-digit year is ambiguous: compared as text
        ("07/09/2004 10:00", "07/09/2004 14:00"),  # two times of one day are two specimens
        ("about September", "07/09/2004"),
    ],
)
def test_dates_that_may_differ_stay_two(first: str, second: str) -> None:
    assert len(dates_read([dated(first, (3,))], [dated(second, (4,), "a2")]).facts) == 2


def test_same_record_reads_dates_too() -> None:
    date_of = merge.date_reader(default_library().combine(*LAUNCH.codes))
    first, later = dated("Collected: 07/09/2004", (3, 4)), dated("7 September 2004", (5, 6, 7))
    assert merge.same_record(first, later, RULES_DATED, date_of)
    assert not merge.same_record(first, later, RULES_DATED)


def test_a_date_written_two_ways_does_not_keep_a_faulted_reading_apart() -> None:
    poor = replace(fact("result", (3, 4), date=("COLLECTED 07/09/2004", (3, 4))), incomplete=True)
    assert len(dates_read([poor], [dated("07/09/2004", (3, 4), "a2")]).facts) == 1


# --- in the lanes -----------------------------------------------------------------------------------


def test_a_checked_faulted_fact_is_left_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    run = run_of(monkeypatch)
    checked = repo.HeldFact(
        "result", "verified", "w1", "w1", {"test": "Lymphocytes 2.7"}, {"test": ["w1", "w2"]}, ["w1", "w2"]
    )
    new = replace(sound_result(), occurrence_id="w1")
    assert run.already_held(new, [checked], {"w1": "Lymphocytes", "w2": "2.7"}, set())


async def test_a_second_lane_that_replaces_a_poor_reading_never_reports_a_negative_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = run_of(monkeypatch)
    page = page_of(run, words_of("Lymphocytes 2.7"))

    lanes_on = {n: LaneConfig(n, "anthropic.claude-test-v1:0", 5) for n in (1, 2)}
    monkeypatch.setattr(run, "config", LaneSettings(enabled=True, lanes=lanes_on))

    async def no_sweep(lane: int, page: Any, raised: Any) -> Any:
        raise AssertionError("nothing is left to ask about")

    monkeypatch.setattr(run, "ask_regions", no_sweep)
    monkeypatch.setattr(sweep, "candidates", lambda *a: ())
    monkeypatch.setattr(lanes.HashSampler, "__call__", lambda self, purpose, rate: False)
    poor = pointed("result", "p1w1", test="p1w1 p1w2")
    good = pointed("result", "p1w1", test="p1w1", value="p1w2")
    for lane, facts in ((1, [poor, poor]), (2, [good])):
        await run.lane_on(lane, page, {"page_no": 1, "source_type": None, "facts": facts, "entries": []})
    assert [f.fields["test"].value for f in page.facts] == ["Lymphocytes"]
    assert all(row["added"] >= 0 and row["sweep_recovered"] >= 0 for row in page.report)


async def test_a_lane_that_folds_two_poor_readings_reports_no_negative_count(monkeypatch: pytest.MonkeyPatch) -> None:
    run = run_of(monkeypatch)
    page = page_of(run, words_of("Lymphocytes 2.7"))
    monkeypatch.setattr(sweep, "candidates", lambda *a: ())
    monkeypatch.setattr(lanes.HashSampler, "__call__", lambda self, purpose, rate: False)
    page.facts = (
        fact("result", (1,), test=("Lymphocytes", (1,)), incomplete=True),
        fact("result", (2,), value=("2.7", (2,)), incomplete=True),
    )
    page.facts = tuple(
        replace(f, word_ids=(f"p1w{n}",), fields={k: replace(v, word_ids=(f"p1w{n}",)) for k, v in f.fields.items()})
        for n, f in enumerate(page.facts, 1)
    )
    page.models["a1"] = "anthropic.claude-test-v1:0"
    good = pointed("result", "p1w1", test="p1w1", value="p1w2")
    await run.lane_on(1, page, {"page_no": 1, "source_type": None, "facts": [good], "entries": []})
    assert len(page.facts) == 1
    assert page.report[-1]["added"] == 0
