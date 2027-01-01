"""Merge, never replace (decision 0049 rule 4). Every value here is invented."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

from app.features.pipeline import merge
from app.features.pipeline.lane_types import FieldValue, PointedFact, UnresolvedRegion


@dataclass(frozen=True)
class Rules:
    """Stand-in for the pack's extraction rules; names some fields the launch pack does not have yet."""

    identity_fields: Mapping[str, tuple[str, ...]] = field(
        default_factory=lambda: {
            "prescription": ("drug", "dose", "route", "indication", "status", "date"),
            "result": ("test", "value", "specimen", "specimen_date"),
            "action": ("action", "target", "due"),
            "diagnosis": ("diagnosis", "status"),
        }
    )
    mandatory_fields: Mapping[str, tuple[str, ...]] = field(
        default_factory=lambda: {"prescription": ("drug", "frequency"), "result": ("test",)}
    )


RULES = Rules()
ORDER = {f"w{n}": n for n in range(1, 60)}


def words(*ids: int) -> tuple[str, ...]:
    return tuple(f"w{n}" for n in ids)


def fact(
    kind: str,
    at: tuple[int, ...],
    occurrence: str = "w1",
    *,
    answer: str = "a1",
    entry: str = "w1",
    incomplete: bool = False,
    **fields: tuple[str | bool, tuple[int, ...]],
) -> PointedFact:
    built = {name: FieldValue(value, words(*ids)) for name, (value, ids) in fields.items()}
    return PointedFact(
        kind=kind,
        entry_anchor=entry,
        occurrence_id=occurrence,
        fields=built,
        value=" ".join(str(f.value) for f in built.values()),
        word_ids=words(*at),
        answer_ids=(answer,),
        incomplete=incomplete,
    )


def merged(*answers: Sequence[PointedFact]) -> merge.MergedPage:
    return merge.merge_page(answers, RULES, ORDER)


def kept_apart(first: PointedFact, second: PointedFact) -> None:
    page = merged([first], [second])
    assert page.facts == (first, second)
    assert page.possible_duplicates == ()


def test_restart_and_hold_of_one_drug_in_one_consultation() -> None:
    kept_apart(
        fact("prescription", (1, 2), drug=("apixaban", (2,)), status=("restart", (1,))),
        fact("prescription", (3, 4), drug=("apixaban", (4,)), status=("hold", (3,)), answer="a2"),
    )


def test_two_results_of_one_test() -> None:
    kept_apart(
        fact("result", (1, 2), test=("HbA1c", (1,)), value=("48", (2,))),
        fact("result", (3, 4), test=("HbA1c", (3,)), value=("62", (4,)), answer="a2"),
    )


def test_two_prescriptions_in_one_row_differing_only_in_dose() -> None:
    kept_apart(
        fact("prescription", (1, 2), drug=("morphine", (1,)), dose=("5 mg", (2,))),
        fact("prescription", (1, 3), drug=("morphine", (1,)), dose=("10 mg", (3,)), answer="a2"),
    )


def test_a_wide_and_a_narrow_citation_of_one_fact() -> None:
    wide = fact("prescription", (1, 2, 3, 4), drug=("Amoxicillin", (2,)), dose=("500mg", (3,)))
    narrow = fact("prescription", (2, 3), drug=("amoxicillin", (2,)), dose=("500 mg", (3,)), answer="a2")
    page = merged([wide], [narrow])
    assert len(page.facts) == 1
    assert (page.facts[0].value, page.facts[0].word_ids) == (wide.value, wide.word_ids)
    assert page.possible_duplicates == ()


def test_one_span_covering_two_facts() -> None:
    kept_apart(
        fact("prescription", (1, 2, 3), drug=("aspirin", (1,))),
        fact("prescription", (1, 2, 3), drug=("ramipril", (3,)), answer="a2"),
    )


def test_the_same_drug_by_a_different_route() -> None:
    kept_apart(
        fact("prescription", (1, 2), drug=("morphine", (1,)), route=("oral", (2,))),
        fact("prescription", (1, 3), drug=("morphine", (1,)), route=("IV", (3,)), answer="a2"),
    )


def test_a_diagnosis_as_history_and_as_assessment_in_two_places_and_on_one_line() -> None:
    for place in ("w1", "w9"):
        kept_apart(
            fact("diagnosis", (1, 2), diagnosis=("asthma", (2,)), status=("history", (1,))),
            fact("diagnosis", (9, 10), place, diagnosis=("asthma", (10,)), status=("current", (9,)), answer="a2"),
        )
    history = fact("diagnosis", (1, 2), diagnosis=("asthma", (2,)), status=("history", (1,)))
    elsewhere = fact("diagnosis", (9, 10), "w9", diagnosis=("asthma", (10,)), status=("history", (9,)))
    kept_apart(history, elsewhere)


def test_two_identical_regimens_with_different_indications_in_one_sentence() -> None:
    kept_apart(
        fact("prescription", (1, 2, 3), drug=("morphine", (1,)), dose=("10 mg", (2,)), indication=("pain", (3,))),
        fact("prescription", (4, 5, 6), drug=("morphine", (4,)), dose=("10 mg", (5,)), indication=("dressing", (6,))),
    )


def test_two_specimens_of_one_investigation_with_equal_values() -> None:
    kept_apart(
        fact("result", (1, 2, 3), test=("culture", (1,)), value=("negative", (2,)), specimen=("urine", (3,))),
        fact("result", (1, 2, 4), test=("culture", (1,)), value=("negative", (2,)), specimen=("blood", (4,))),
    )


def test_repeat_u_and_e_today_and_in_one_week() -> None:
    kept_apart(
        fact("action", (1, 2, 3), action=("repeat", (1,)), target=("U&E", (2,)), due=("today", (3,))),
        fact("action", (1, 2, 5), action=("repeat", (1,)), target=("U&E", (2,)), due=("in one week", (5,))),
    )


def test_a_prescription_split_over_two_ocr_rows() -> None:
    both = fact("prescription", (1, 2, 3), drug=("metformin", (1,)), dose=("500 mg", (2, 3)))
    head = fact("prescription", (1,), drug=("metformin", (1,)), answer="a2")
    tail = fact("prescription", (2, 3), "w2", dose=("500 mg", (2, 3)), answer="a3")
    page = merged([both], [head], [tail])
    assert page.facts == (both, head, tail)
    assert page.possible_duplicates == ((0, 1),)


def test_an_abbreviation_against_the_full_test_name() -> None:
    kept_apart(
        fact("result", (1, 2), test=("Hb", (1,)), value=("120", (2,))),
        fact("result", (1, 2), test=("haemoglobin", (1,)), value=("120", (2,)), answer="a2"),
    )


def test_a_specimen_date_found_by_only_one_answer() -> None:
    first = fact("result", (1, 2), test=("HbA1c", (1,)), value=("48", (2,)))
    dated = fact("result", (1, 2, 3), test=("HbA1c", (1,)), value=("48", (2,)), specimen_date=("3/4/20", (3,)))
    page = merged([first], [dated])
    assert page.facts == (first, dated)
    assert page.possible_duplicates == ((0, 1),)


def test_without_identity_fields_only_equal_words_are_the_same_record() -> None:
    first = fact("prescription", (1, 2), quantity=("28", (2,)))
    same = fact("prescription", (1, 2), quantity=("28", (2,)), answer="a2")
    other = fact("prescription", (2, 3), quantity=("28", (2,)), answer="a3")
    page = merged([first], [same], [other])
    assert [f.word_ids for f in page.facts] == [words(1, 2), words(2, 3)]
    assert page.possible_duplicates == ((0, 1),)


def test_a_proven_field_is_never_dropped() -> None:
    first = fact("prescription", (1, 2, 3), drug=("aspirin", (1,)), quantity=("28", (3,)))
    later = fact("prescription", (1, 2), drug=("aspirin", (1,)), frequency=("daily", (2,)), answer="a2")
    for answers in (([first], [later]), ([later], [first])):
        (one,) = merged(*answers).facts
        assert {name: (v.value, v.word_ids) for name, v in one.fields.items()} == {
            "drug": ("aspirin", words(1)),
            "quantity": ("28", words(3)),
            "frequency": ("daily", words(2)),
        }


def test_incomplete_clears_when_a_later_answer_supplies_the_mandatory_field() -> None:
    first = fact("prescription", (1,), drug=("aspirin", (1,)), incomplete=True)
    later = fact("prescription", (1, 2), drug=("aspirin", (1,)), frequency=("daily", (2,)), answer="a2")
    still = fact("prescription", (1,), drug=("aspirin", (1,)), incomplete=True, answer="a2")
    assert not merged([first], [later]).facts[0].incomplete
    assert merged([first], [still]).facts[0].incomplete


def test_equal_values_keep_the_earlier_words_and_the_other_span() -> None:
    first = fact("prescription", (1, 2), drug=("Aspirin", (1,)))
    later = fact("prescription", (1, 7), drug=("aspirin", (7,)), answer="a2")
    (one,) = merged([first], [later]).facts
    assert one.fields["drug"] == FieldValue("Aspirin", words(1), (words(7),))
    assert one.conflicts == {}


def test_different_values_are_a_conflict_with_both_spans() -> None:
    first = fact("prescription", (1, 2), drug=("aspirin", (1,)), quantity=("28", (2,)))
    later = fact("prescription", (1, 3), drug=("aspirin", (1,)), quantity=("56", (3,)), answer="a2")
    (one,) = merged([first], [later]).facts
    assert one.fields["quantity"] == FieldValue("28", words(2))
    assert one.conflicts == {"quantity": (FieldValue("28", words(2)), FieldValue("56", words(3)))}


def test_marks_with_no_letters_or_numbers_are_not_all_equal() -> None:
    first = fact("result", (1, 2), test=("Na", (1,)), flag=("↑", (2,)))
    later = fact("result", (1, 3), test=("Na", (1,)), flag=("↓", (3,)), answer="a2")
    (one,) = merged([first], [later]).facts
    assert [v.value for v in one.conflicts["flag"]] == ["↑", "↓"]


def test_signs_and_ranges_are_part_of_a_value() -> None:
    for one, other in (("+ve", "-ve"), ("½ tablet", "1-2 tablet"), ("1-2", "1 2")):
        kept_apart(
            fact("result", (1, 2), test=("culture", (1,)), value=(one, (2,))),
            fact("result", (1, 3), test=("culture", (1,)), value=(other, (3,)), answer="a2"),
        )
    first = fact("prescription", (1, 2), drug=("aspirin", (1,)), quantity=("1-2", (2,)))
    later = fact("prescription", (1, 3), drug=("aspirin", (1,)), quantity=("½", (3,)), answer="a2")
    assert set(merged([first], [later]).facts[0].conflicts) == {"quantity"}


def test_number_format_case_and_dash_style_do_not_make_values_differ() -> None:
    for one, other in (("1,000 mg", "1000MG"), ("5.0", "5"), ("1-2", "1–2"), ("aspirin.", "Aspirin")):
        first = fact("prescription", (1, 2), drug=("aspirin", (1,)), quantity=(one, (2,)))
        later = fact("prescription", (1, 3), drug=("aspirin", (1,)), quantity=(other, (3,)), answer="a2")
        assert merged([first], [later]).facts[0].conflicts == {}


def test_a_record_cites_every_word_its_fields_cite_in_reading_order() -> None:
    first = fact("prescription", (3,), "w3", drug=("aspirin", (3,)))
    later = fact("prescription", (2, 3, 7), "w3", drug=("aspirin", (3,)), frequency=("daily", (2, 7)), answer="a2")
    assert merged([first], [later]).facts[0].word_ids == words(2, 3, 7)
    assert merged([later], [first]).facts[0].word_ids == words(2, 3, 7)


def test_clinician_roles_that_differ_are_a_conflict() -> None:
    first = replace(fact("action", (1,), action=("repeat", (1,))), clinician_role="doctor")
    later = replace(fact("action", (1,), action=("repeat", (1,)), answer="a2"), clinician_role="nurse")
    unknown = fact("action", (1,), action=("repeat", (1,)), answer="a3")
    page = merged([first], [unknown], [later])
    assert page.facts[0].clinician_role == "doctor"
    assert page.facts[0].conflicts == {"clinician_role": (FieldValue("doctor", ()), FieldValue("nurse", ()))}
    assert merged([first], [unknown], [later], [first], [unknown], [later]) == page
    assert merged([unknown], [later]).facts[0].clinician_role == "nurse"


def test_one_record_placed_in_two_occurrences_over_the_same_words_is_nominated() -> None:
    first = fact("prescription", (1, 2), "w1", drug=("aspirin", (1,)), dose=("75 mg", (2,)))
    later = fact("prescription", (1, 2), "w2", drug=("aspirin", (1,)), dose=("75 mg", (2,)), answer="a2")
    elsewhere = fact("prescription", (8, 9), "w8", drug=("aspirin", (8,)), dose=("75 mg", (9,)), answer="a2")
    page = merged([first], [later, elsewhere])
    assert page.facts == (first, later, elsewhere)
    assert page.possible_duplicates == ((0, 1),)


def test_an_ocr_difference_is_never_corrected_to_force_a_match() -> None:
    kept_apart(
        fact("prescription", (1,), drug=("amoxicillin", (1,))),
        fact("prescription", (2,), drug=("amoxicil1in", (2,)), answer="a2"),
    )


def test_a_refusal_stands_only_if_all_refused() -> None:
    refused = UnresolvedRegion(words(1, 2), "no_fact")
    other = UnresolvedRegion(words(5), "no_fact")
    unread = UnresolvedRegion(words(9), "unreadable")
    assert merge.regions([[refused, other], [refused]]) == (refused,)
    assert merge.regions([[refused, unread], []]) == (unread,)
    assert merge.regions([[refused], [refused]]) == (refused,)
    assert merge.regions([]) == ()


def _three_answers() -> tuple[list[PointedFact], list[PointedFact], list[PointedFact]]:
    return (
        [fact("prescription", (3, 4), "w3", drug=("aspirin", (3,)), quantity=("28", (4,)))],
        [
            fact("prescription", (3, 5), "w3", drug=("aspirin", (5,)), quantity=("56", (4,)), answer="a2"),
            fact("prescription", (1,), drug=("ramipril", (1,)), answer="a2"),
        ],
        [
            fact("prescription", (3, 6), "w3", drug=("aspirin", (6,)), quantity=("28", (6,)), answer="a3"),
            fact("prescription", (1, 2), drug=("ramipril", (1,)), dose=("5 mg", (2,)), answer="a3"),
        ],
    )


def test_merging_twice_changes_nothing() -> None:
    a, b, c = _three_answers()
    page = merged(a, b, c)
    assert merged(page.facts) == page
    assert merged(a, b, c, a, b, c) == page
    assert merged(page.facts, page.facts) == page


def test_merging_in_steps_is_the_same_as_at_once() -> None:
    a, b, c = _three_answers()
    assert merged(merged(a, b).facts, c) == merged(a, b, c)
    assert merged(merged(a).facts, b) == merged(a, b)


def test_an_incomplete_record_merges_the_same_in_steps_at_once_and_twice() -> None:
    a = [fact("prescription", (1,), drug=("aspirin", (1,)), incomplete=True)]
    b = [fact("prescription", (1,), drug=("aspirin", (1,)), incomplete=True, answer="a2")]
    c = [fact("prescription", (1, 2), drug=("aspirin", (1,)), frequency=("daily", (2,)), answer="a3")]
    page = merged(a, b, c)
    assert not page.facts[0].incomplete
    assert merged(merged(a, b).facts, c) == page
    assert merged(a, b, c, a, b, c) == page
    assert merged(merged(a, b).facts) == merged(a, b) == merged(a, b, a, b)


def test_source_answers_are_recorded() -> None:
    a, b, c = _three_answers()
    assert [f.answer_ids for f in merged(a, b, c).facts] == [("a2",), ("a3",), ("a1", "a2", "a3")]


def test_a_record_continues_over_a_page_break_only_without_a_new_heading() -> None:
    before = [
        fact("result", (1, 2), test=("HbA1c", (1,)), value=("48", (2,))),
        fact("prescription", (3,), drug=("metformin", (3,))),
    ]
    after = [
        fact("prescription", (40,), "w40", dose=("500 mg", (40,))),
        fact("result", (41, 42), "w41", test=("HbA1c", (41,)), value=("62", (42,))),
        fact("prescription", (43,), "w43", entry="w43", drug=("metformin", (43,))),
    ]
    assert merge.continues(before, after, heading_between=False) == ((1, 0),)
    assert merge.continues(before, after, heading_between=True) == ()
