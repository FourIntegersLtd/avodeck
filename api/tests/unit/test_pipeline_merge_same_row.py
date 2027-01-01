"""One printed row read twice (decision 0049 rule 4): a faulted reading gives way to the sound one that cites all
its words, and one date written two ways is one date. Every value here is invented.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.config import LaneConfig, LaneSettings
from app.core.packs import default_library
from app.features.pipeline import lane_rules, lanes, merge, repo, steplog, sweep, sweep_ask
from app.features.pipeline.lane_types import Candidate, FieldValue, PointedFact
from tests.support.packs import LAUNCH
from tests.unit.test_pipeline_lane_router_fixes_unit import pointed, words_of
from tests.unit.test_pipeline_lane_router_second_unit import page_of, run_of
from tests.unit.test_pipeline_merge import ORDER, RULES, fact, merged, words

pytestmark = pytest.mark.anyio

# As the packs have it, unlike the stand-in: a result is not proven without its value.
PACKED = replace(RULES, mandatory_fields={"result": ("test", "value"), "prescription": ("drug",)})


def read(*answers: Any) -> merge.MergedPage:
    return merge.merge_page(answers, PACKED, ORDER)


def folded(first: PointedFact, second: PointedFact) -> PointedFact:
    (one,) = read([first], [second]).facts
    assert read([first], [second]).possible_duplicates == ()
    return one


def all_kept(poor: list[PointedFact], sound: PointedFact) -> None:
    for answers in ((poor, [sound]), ([sound], poor)):
        assert sorted(read(*answers).facts, key=repr) == sorted((*poor, sound), key=repr)


def both_kept(first: PointedFact, second: PointedFact) -> None:
    for one, other in ((first, second), (second, first)):
        assert sorted(read([one], [other]).facts, key=repr) == sorted((first, second), key=repr)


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
    page = read([poor_result()], [sound_result()])
    assert len(page.facts) == 1
    assert read(read([poor_result()]).facts, [sound_result()]) == page
    assert read(page.facts) == page
    assert read([poor_result()], [sound_result()], [poor_result()]) == page


def esr(*extra: int) -> PointedFact:
    at = (1, 2, 3, *extra)
    return fact("result", at, test=("ESR", (1,)), value=("7", (2,)), unit=("mm", (3,)), answer="a2")


def test_a_proven_field_the_sound_reading_lacks_is_carried_over() -> None:
    poor = fact("result", (1, 4), test=("ESR", (1,)), method=("Westergren", (4,)), incomplete=True)
    assert folded(poor, esr(4)).fields["method"] == FieldValue("Westergren", words(4))


def test_a_field_that_overlaps_words_already_shown_is_not_carried_over() -> None:
    poor = fact("result", (1, 2, 4), test=("ESR", (1,)), method=("7 Westergren", (2, 4)), incomplete=True)
    assert folded(poor, esr(4)).fields == esr(4).fields


def test_a_second_faulted_reading_is_compared_with_the_record_as_joined_so_far() -> None:
    first = fact("result", (1, 4), test=("ESR", (1,)), method=("Westergren", (4,)), incomplete=True)
    later = fact("result", (2, 4), value=("7", (2,)), specimen=("Westergren", (4,)), incomplete=True, answer="a3")
    (one,) = read([first, later], [esr(4)]).facts
    assert set(one.fields) == {"test", "value", "unit", "method"}
    assert set(one.answer_ids) == {"a1", "a2", "a3"}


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


def test_a_faulted_reading_of_words_that_two_sound_facts_cite_is_kept() -> None:
    poor = fact("prescription", (1, 2), drug=("morphine", (1,)), dose=("5 mg", (2,)), incomplete=True)
    fits = fact(
        "prescription", (1, 2, 4), drug=("morphine", (1,)), dose=("5 mg", (2,)), route=("IV", (4,)), answer="a2"
    )
    other = fact("prescription", (1, 2, 3), drug=("morphine", (1,)), dose=("10 mg", (3,)), answer="a2")
    assert merged([poor], [fits, other]).facts == (poor, fits, other)


def test_a_reading_in_another_row_is_kept() -> None:
    poor = replace(fact("result", (1,), test=("Sodium", (1,))), occurrence_id="w9", field_refused=True)
    both_kept(poor, fact("result", (1, 2), test=("Sodium", (1,)), value=("138", (2,)), answer="a2"))


def test_a_reading_that_cites_only_words_two_records_share_is_kept() -> None:
    heading = replace(fact("result", (1,), flag=("12/03/2019", (1,))), field_refused=True, incomplete=True)
    first = fact("result", (1, 2), test=("Na", (2,)), value=("138", (2,)), answer="a2")
    second = fact("result", (1, 3), test=("K", (3,)), value=("4.2", (3,)), answer="a2")
    assert len(read([heading], [first, second]).facts) == 3


def test_two_faulted_values_are_not_lost_in_one_run_together_reading() -> None:
    first = fact("result", (2,), value=("138", (2,)), incomplete=True)
    later = fact("result", (3,), value=("141", (3,)), incomplete=True)
    all_kept([first, later], fact("result", (1, 2, 3), test=("Na", (1,)), value=("138 141", (2, 3)), answer="a2"))


def test_a_reading_with_every_mandatory_field_and_another_identity_is_kept() -> None:
    poor = replace(fact("result", (1, 2), test=("Na", (1,)), value=("138", (2,))), field_refused=True)
    both_kept(poor, fact("result", (1, 2, 3), test=("Na", (1,)), value=("138 141", (2, 3)), answer="a2"))


def test_booleans_that_differ_on_overlapping_words_stay_two() -> None:
    poor = fact("prescription", (1, 2, 3), drug=("morphine", (1,)), status=(True, (2, 3)), incomplete=True)
    both_kept(poor, fact("prescription", (1, 2, 3), drug=("morphine", (1,)), status=(False, (2,)), answer="a2"))


def test_a_number_with_and_without_its_unit_on_one_word_stays_two() -> None:
    poor = fact("prescription", (1, 2), drug=("morphine", (1,)), dose=("5 mg", (2,)), incomplete=True)
    sound = fact("prescription", (1, 2), drug=("morphine", (1,)), dose=("5", (2,)), answer="a2")
    assert len(merged([poor], [sound]).facts) == 2


def test_two_roles_keep_both_readings() -> None:
    poor = replace(poor_result(), fields={}, clinician_role="nurse")
    both_kept(poor, replace(sound_result(), clinician_role="doctor"))
    assert folded(poor, replace(sound_result(), clinician_role="nurse")).clinician_role == "nurse"


def test_two_faulted_readings_with_two_roles_are_both_kept() -> None:
    first = replace(fact("result", (1,), test=("Na", (1,)), incomplete=True), clinician_role="nurse")
    later = replace(fact("result", (2,), value=("138", (2,)), incomplete=True), clinician_role="doctor")
    all_kept([first, later], fact("result", (1, 2), test=("Na", (1,)), value=("138", (2,)), answer="a2"))


def one_answer_at_a_time(*answers: list[PointedFact]) -> tuple[PointedFact, ...]:
    held: tuple[PointedFact, ...] = ()
    for answer in answers:
        held = read(held, answer).facts
    return held


def lone_value(value: str, word: int, answer: str) -> PointedFact:
    return fact("result", (word,), value=(value, (word,)), incomplete=True, answer=answer)


@pytest.mark.parametrize("order", [(0, 1, 2), (1, 0, 2), (1, 2, 0)])
def test_faulted_values_from_later_answers_are_not_lost_in_a_run_together_record(order: tuple[int, ...]) -> None:
    wide = fact("result", (1, 2, 3), test=("Na", (1,)), value=("138 141", (2, 3)), answer="a2")
    given = [wide, lone_value("138", 2, "a3"), lone_value("141", 3, "a4")]
    held = one_answer_at_a_time(*[[given[n]] for n in order])
    assert sorted(held, key=repr) == sorted(given, key=repr)


def test_a_name_is_not_lost_in_a_later_record_that_runs_a_row_together() -> None:
    sodium = fact("result", (1, 3), test=("Sodium", (1,)), value=("138", (3,)))
    potassium = replace(fact("result", (2,), test=("Potassium", (2,)), incomplete=True), field_refused=True)
    row = fact("result", (1, 2, 3, 4), test=("Sodium Potassium", (1, 2)), value=("138 4.2", (3, 4)), answer="a2")
    for answers in (([sodium, potassium], [row]), ([row], [sodium, potassium])):
        assert sorted(one_answer_at_a_time(*answers), key=repr) == sorted((sodium, potassium, row), key=repr)


def test_a_complete_reading_whose_wider_value_the_sound_one_splits_is_kept() -> None:
    wide = fact("prescription", (1, 2, 3), drug=("insulin", (1,)), dose=("10 12 units", (2, 3)))
    split = fact(
        "prescription", (1, 2, 3), drug=("insulin", (1,)), dose=("10", (2,)), quantity=("12 units", (3,)), answer="a2"
    )
    both_kept(replace(wide, field_refused=True), split)  # only its date was refused


# --- one date written two ways -----------------------------------------------------------------------


def dates_read(*answers: list[PointedFact]) -> merge.MergedPage:
    date_of = merge.date_reader(default_library().combine(*LAUNCH.codes))
    return merge.merge_page(answers, RULES_DATED, ORDER, date_of)


RULES_DATED = replace(RULES, identity_fields={"result": ("test", "value", "date")})


def dated(written: str, ids: tuple[int, ...], answer: str = "a1") -> PointedFact:
    return fact("result", (1, 2, *ids), test=("HbA1c", (1,)), value=("48", (2,)), date=(written, ids), answer=answer)


@pytest.mark.parametrize("label", ["", "COLLECTED "])
def test_one_date_written_two_ways_is_one_date(label: str) -> None:
    (one,) = dates_read([dated(f"{label}07/09/2004", (3, 4))], [dated(f"{label}7 September 2004", (4,), "a2")]).facts
    assert one.fields["date"] == FieldValue(f"{label}07/09/2004", words(3, 4), (words(4),))
    assert one.conflicts == {}


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("07/09/2004", "08/09/2004"),
        ("07/09/04", "07/09/2004"),  # a two-digit year is ambiguous: compared as text
        ("07/09/2004 10:00", "07/09/2004 14:00"),  # two times of one day are two specimens
        ("about September", "07/09/2004"),
        ("07/09/2004 am", "07/09/2004 pm"),
        ("07/09/2004 noon", "07/09/2004 midnight"),
        ("07/09/2004 am", "07/09/2004"),  # a word on one side only may tell them apart
        ("COLLECTED 07/09/2004", "07/09/2004"),  # no pack lists date labels
    ],
)
def test_dates_that_may_differ_stay_two(first: str, second: str) -> None:
    assert len(dates_read([dated(first, (3,))], [dated(second, (4,), "a2")]).facts) == 2


def test_same_record_reads_dates_too() -> None:
    date_of = merge.date_reader(default_library().combine(*LAUNCH.codes))
    first, later = dated("Collected: 07/09/2004", (3, 4)), dated("Collected: 7 September 2004", (5, 6, 7))
    assert merge.same_record(first, later, RULES_DATED, date_of)
    assert not merge.same_record(first, later, RULES_DATED)


def test_a_date_written_two_ways_does_not_keep_a_faulted_reading_apart() -> None:
    poor = replace(fact("result", (3, 4), date=("COLLECTED 07/09/2004", (3, 4))), incomplete=True)
    assert len(dates_read([poor], [dated("COLLECTED 7 September 2004", (3, 4), "a2")]).facts) == 1


# --- in the lanes -----------------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["verified", "edited", "rejected"])
def test_a_checked_faulted_fact_is_left_as_it_is(monkeypatch: pytest.MonkeyPatch, status: str) -> None:
    run = run_of(monkeypatch)
    checked = repo.HeldFact(
        "result", status, "w1", "w1", {"test": "Lymphocytes 2.7"}, {"test": ["w1", "w2"]}, ["w1", "w2"]
    )
    new = replace(sound_result(), occurrence_id="w1")
    # A refusal stands only for exactly what was refused: another reading of those words is written beside it.
    assert run.already_held(new, [checked], {"w1": "Lymphocytes", "w2": "2.7"}, set()) is (status != "rejected")


async def test_a_second_lane_that_replaces_a_poor_reading_counts_nothing_added(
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
    assert [(row["added"], row["sweep_recovered"]) for row in page.report] == [(1, 0), (0, 0)]


def two_poor() -> tuple[PointedFact, ...]:
    def poor(name: str, value: str, word: str) -> PointedFact:
        fields = {name: FieldValue(value, (word,))}
        return PointedFact("result", "p1w1", "p1w1", fields, value, (word,), answer_ids=("a1",), incomplete=True)

    return poor("test", "Lymphocytes", "p1w1"), poor("value", "2.7", "p1w2")


async def test_a_sound_reading_that_folds_an_earlier_lanes_poor_ones_is_not_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = run_of(monkeypatch)
    page = page_of(run, words_of("Lymphocytes 2.7"))
    monkeypatch.setattr(sweep, "candidates", lambda *a: ())
    monkeypatch.setattr(lanes.HashSampler, "__call__", lambda self, purpose, rate: False)
    page.facts = two_poor()
    page.models["a1"] = "anthropic.claude-test-v1:0"
    good = pointed("result", "p1w1", test="p1w1", value="p1w2")
    await run.lane_on(1, page, {"page_no": 1, "source_type": None, "facts": [good], "entries": []})
    assert len(page.facts) == 1
    assert (page.report[-1]["added"], page.report[-1]["sweep_recovered"]) == (0, 0)


@pytest.mark.parametrize(
    ("same_lane", "counted"),
    [(True, (1, 1)), (False, (0, 0))],
    ids=["this lane's poor readings", "an earlier lane's"],
)
async def test_a_sweep_is_counted_as_recovering_only_what_no_earlier_lane_had(
    monkeypatch: pytest.MonkeyPatch, same_lane: bool, counted: tuple[int, int]
) -> None:
    run = run_of(monkeypatch)
    page = page_of(run, words_of("Lymphocytes 2.7"))
    raised = (Candidate("c1", ("number",), ("result",), ("p1w1", "p1w2"), "p1w1"),)

    async def asked(*args: object) -> Any:
        return sweep_ask.SweepAnswer(("one",), (), 0), ()  # type: ignore[arg-type]

    @asynccontextmanager
    async def step(*args: object) -> Any:
        yield SimpleNamespace()

    found = pointed("result", "p1w1", test="p1w1", value="p1w2")
    monkeypatch.setattr(run, "ask_regions", asked)
    monkeypatch.setattr(run, "pointed_page", lambda *a: {"facts": [found]})
    monkeypatch.setattr(steplog, "timed_step", step)
    monkeypatch.setattr(sweep, "candidates", lambda *a: raised)
    monkeypatch.setattr(sweep_ask, "still_open", lambda *a: ())
    monkeypatch.setattr(lanes.HashSampler, "__call__", lambda self, purpose, rate: False)
    read: list[dict[str, Any]] = []
    if same_lane:
        read = [pointed("result", "p1w1", test="p1w1"), pointed("result", "p1w1", value="p1w2")]
    else:
        page.facts = two_poor()
        page.models["a1"] = "anthropic.claude-test-v1:0"
    await run.lane_on(1, page, {"page_no": 1, "source_type": None, "facts": read, "entries": []})
    assert len(page.facts) == 1
    assert (page.report[-1]["added"], page.report[-1]["sweep_recovered"]) == counted


# --- a short task inside a longer one ----------------------------------------------------------------


def test_one_instruction_of_a_task_that_spans_several_is_kept() -> None:
    pack = default_library().combine(*LAUNCH.codes)
    rules, date_of = lane_rules.adapt(pack.extraction_rules()), merge.date_reader(pack)
    wide = fact("task", (1, 2, 3, 4), description=("Book bloods and send referral", (1, 2, 3, 4)))
    swept = replace(
        fact("task", (3, 4), description=("send referral", (3, 4)), answer="a2"), field_refused=True
    )  # its done_on was refused
    for answers in (([wide], [swept]), ([swept], [wide])):
        assert sorted(merge.merge_page(answers, rules, ORDER, date_of).facts, key=repr) == sorted(
            (wide, swept), key=repr
        )
