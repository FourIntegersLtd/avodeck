"""The recall sweep (decision 0049 rule 3): regions of a page that look like facts and no fact cites.

Made-up words and the fixture pack throughout."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from app.core.packs import default_library
from app.features.pipeline import sweep
from app.features.pipeline.lane_types import Candidate, FieldValue, Occurrence, PageWord, PointedFact

PACK = default_library().combine("zz-test", "zz-case", "zz-specialty")


@dataclass(frozen=True)
class Rules:
    sweep: dict[str, dict[str, Sequence[str]]] = field(
        default_factory=lambda: {
            "terms": {
                "drug": ["zzdrug", "zzother", "zzother forte"],
                "dose_unit": ["mg"],
                "frequency": ["zzdaily"],
                "result_unit": ["zzu"],
                "result_flag": ["zzhigh"],
                "action": ["zzarrange", "zzreview", "zzcontact"],
                "diagnosis": ["zzache"],
            },
            "kinds": {
                "drug": ["session"],
                "dose_unit": ["session"],
                "frequency": ["session"],
                "result_unit": ["measurement"],
                "result_flag": ["measurement"],
                "action": ["session"],
                "diagnosis": ["measurement"],
            },
            "not_a_fact": {
                "administrative": ["zzphone"],
                "allergy_list": ["zzallergies"],
                "past_medication_list": ["zzpast medicines"],
                "furniture": [],
            },
        }
    )
    context: dict[str, dict[str, Sequence[str]]] = field(
        default_factory=lambda: {
            "polarity": {"negated": ["zzno"]},
            "temporality": {"historical": ["zzpreviously"], "planned": ["zzwill"]},
            "attribution": {"relative": ["zzfamily history", "zzmother"], "third_party": ["zzneighbour"]},
            "action_status": {"declined": ["zzdeclined"], "done": ["zzdone"]},
        }
    )
    mandatory_fields: dict[str, Sequence[str]] = field(default_factory=lambda: {"session": ["duration_minutes"]})
    action_kinds: Sequence[str] = ("session",)
    clause_splitters: Sequence[str] = ("and then", ";")


def page(*lines: str, kind: str = "line") -> tuple[list[PageWord], list[Occurrence]]:
    words: list[PageWord] = []
    occurrences: list[Occurrence] = []
    for line in lines:
        start = len(words)
        words += [PageWord(f"w{start + i + 1}", text) for i, text in enumerate(line.split())]
        ids = tuple(w.word_id for w in words[start:])
        occurrences.append(Occurrence(ids[0], "row" if kind == "row" else "line", ids))
    return words, occurrences


def ids(words: Sequence[PageWord], *texts: str) -> tuple[str, ...]:
    return tuple(next(w.word_id for w in words if w.text == t) for t in texts)


def fact(kind: str, word_ids: Sequence[str], **fields: str) -> PointedFact:
    return PointedFact(
        kind=kind,
        entry_anchor=word_ids[0],
        occurrence_id=word_ids[0],
        fields={name: FieldValue("x", (word_id,)) for name, word_id in fields.items()},
        value="x",
        word_ids=tuple(word_ids),
    )


def run(
    words: list[PageWord], occurrences: list[Occurrence], facts: Sequence[PointedFact] = ()
) -> tuple[Candidate, ...]:
    return sweep.candidates(words, occurrences, facts, PACK, Rules())


def classes(found: Sequence[Candidate]) -> set[str]:
    return {c for candidate in found for c in candidate.classes}


def checks(found: Sequence[Candidate]) -> list[str]:
    return [c.check for c in found if c.check]


def test_a_date_in_the_packs_format_is_a_candidate() -> None:
    assert "date" in classes(run(*page("seen 03/04/2024 here")))
    assert "date" not in classes(run(*page("seen 03/04 here")))


def test_a_number_with_a_unit_range_or_flag_is_a_candidate() -> None:
    for line in ("count 12 zzu", "count 12zzu", "count 12 zzhigh", "count 12 (3-9)", "count 12 3.5 - 9.0"):
        assert "number_unit" in classes(run(*page(line))), line
    assert "number_unit" not in classes(run(*page("room 12 upstairs")))


def test_each_term_class_matches_whole_words_ignoring_case() -> None:
    for name, line in (("drug", "took ZZDrug today"), ("diagnosis", "has Zzache."), ("action", "zzreview soon")):
        assert name in classes(run(*page(line))), name
    assert run(*page("took zzdrugs and zzach today")) == ()


def test_a_drug_near_a_dose_number_and_a_frequency_is_prescription_like() -> None:
    assert "prescription_like" in classes(run(*page("zzdrug 5 mg zzdaily")))
    assert "prescription_like" not in classes(run(*page("zzdrug was discussed zzdaily")))


def test_low_confidence_or_handwriting_is_a_candidate() -> None:
    words, occurrences = page("smudge here", "plain words")
    low = [PageWord("w1", "smudge", confidence=0.2), PageWord("w2", "here"), *words[2:]]
    assert classes(run(low, occurrences)) == {"low_confidence"}
    written = [PageWord("w1", "smudge", handwritten=True), *words[1:]]
    assert classes(run(written, occurrences)) == {"low_confidence"}
    sure = [PageWord("w1", "smudge", confidence=0.99), *words[1:]]
    assert run(sure, occurrences) == ()


def test_a_table_row_whose_sibling_was_cited_is_a_candidate() -> None:
    words, occurrences = page("alpha one", "beta two", kind="row")
    cited = [fact("measurement", ("w1", "w2"))]
    (found,) = run(words, occurrences, cited)
    assert (found.classes, found.word_ids, found.kinds) == (("table_row",), ("w3", "w4"), ("measurement",))
    assert run(words, occurrences) == ()


def test_a_heading_followed_by_a_value_is_a_candidate() -> None:
    assert "heading_value" in classes(run(*page("Outcome: settled")))
    assert "heading_value" in classes(run(*page("OUTCOME", "settled")))
    assert "heading_value" not in classes(run(*page("Outcome:")))
    assert "heading_value" not in classes(run(*page("the outcome settled")))


def test_a_result_row_without_a_result_fact_fails_the_check() -> None:
    words, occurrences = page("zzalpha 12 zzu", kind="row")
    assert checks(run(words, occurrences)) == ["result_row_without_fact"]
    assert checks(run(words, occurrences, [fact("measurement", ("w1", "w2", "w3"))])) == []
    # the figure cited without its test name is not tied to it
    assert checks(run(words, occurrences, [fact("measurement", ("w2",))])) == ["result_row_without_fact"]


def test_a_prescription_row_missing_a_mandatory_field_fails_the_check() -> None:
    words, occurrences = page("zzdrug 5 mg zzdaily")
    whole = ("w1", "w2", "w3", "w4")
    assert checks(run(words, occurrences, [fact("session", whole)])) == ["prescription_row_incomplete"]
    assert run(words, occurrences, [fact("session", whole, duration_minutes="w2")]) == ()


def test_a_medication_list_row_without_a_fact_fails_the_check() -> None:
    words, occurrences = page("zzdrug 5", "zzother 10")
    cited = [fact("session", ("w1", "w2"), duration_minutes="w2")]
    assert checks(run(words, occurrences, cited)) == ["medication_row_without_fact"]
    both = [*cited, fact("session", ("w3", "w4"), duration_minutes="w4")]
    assert checks(run(words, occurrences, both)) == []
    allergies, rows = page("zzallergies", "zzdrug 5", "zzother 10")
    assert checks(run(allergies, rows)) == []


def test_an_action_pair_without_a_fact_fails_the_check() -> None:
    words, occurrences = page("zzarrange bloods and then zzreview chart")
    both = [fact("session", ("w1", "w2"), duration_minutes="w2"), fact("session", ("w5", "w6"), duration_minutes="w6")]
    assert checks(run(words, occurrences, both)) == []
    assert checks(run(words, occurrences, both[:1])) == ["action_pair_without_fact"]
    # one action on its own is not several pairs
    assert checks(run(*page("zzarrange bloods"))) == []


def test_three_actions_in_one_cited_paragraph_raise_the_missing_ones() -> None:
    words, occurrences = page("zzarrange bloods, zzreview result and zzcontact patient")
    everything = tuple(w.word_id for w in words)
    found = run(words, occurrences, [fact("session", everything, duration_minutes="w2")])
    assert [c.word_ids for c in found if c.check == "action_pair_without_fact"] == [
        ids(words, "zzreview", "result", "and"),
        ids(words, "zzcontact", "patient"),
    ]
    assert len({c.candidate_id for c in found}) == len(found)


def test_a_cited_region_is_not_a_candidate() -> None:
    words, occurrences = page("seen 03/04/2024 took zzdrug")
    assert run(words, occurrences, [fact("session", ("w1", "w2", "w3", "w4"), duration_minutes="w2")]) == ()


def test_a_negated_finding_is_kept_and_labelled() -> None:
    (found,) = run(*page("zzno zzache today"))
    assert found.context["polarity"] == "negated"
    assert (found.context["temporality"], found.context["attribution"]) == ("current", "patient")
    (stated,) = run(*page("zzache today"))
    assert stated.context["polarity"] == "stated"
    (old,) = run(*page("zzpreviously zzache"))
    assert old.context["temporality"] == "historical"


def test_family_history_is_attributed_to_a_relative() -> None:
    (found,) = run(*page("Zzfamily history of zzache"))
    assert found.context["attribution"] == "relative"


def test_an_action_candidate_carries_its_status() -> None:
    (found,) = run(*page("zzreview zzdeclined"))
    assert found.context["action_status"] == "declined"


def test_an_allergy_list_is_ranked_down_but_not_dropped() -> None:
    words, occurrences = page("zzallergies zzdrug", "took zzother")
    found = run(words, occurrences)
    assert [c.word_ids for c in found] == [("w3", "w4"), ("w1", "w2")]
    assert found[1].rank < found[0].rank


def test_every_candidate_is_in_a_batch() -> None:
    found = run(*page(*(["took zzdrug"] * 19)))
    assert sweep.SWEEP_BATCH_REGIONS == 8
    batched = sweep.batches(found)
    assert [len(b) for b in batched] == [8, 8, 3]
    assert tuple(c for batch in batched for c in batch) == found
    assert sweep.batches((), 8) == ()


def test_the_same_code_runs_under_the_fixture_pack() -> None:
    assert PACK.fact_kinds()[0]["key"] == "session"
    assert {k for c in run(*page("count 12 zzu")) for k in c.kinds} == {"measurement"}


def test_the_result_does_not_depend_on_term_order() -> None:
    rules = Rules()
    turned = Rules(
        sweep={n: {k: list(reversed(v)) for k, v in reversed(list(s.items()))} for n, s in rules.sweep.items()}
    )
    words, occurrences = page("zzno zzother forte 5 mg zzdaily", "zzarrange bloods and then zzreview chart")
    assert sweep.candidates(words, occurrences, (), PACK, rules) == sweep.candidates(
        words, occurrences, (), PACK, turned
    )


def test_words_outside_every_occurrence_are_still_swept() -> None:
    words, _ = page("took zzdrug")
    (found,) = run(words, [])
    assert (found.occurrence_id, found.word_ids) == (None, ("w1", "w2"))


def test_a_struck_word_raises_nothing() -> None:
    assert run([PageWord("w1", "zzdrug", struck=True)], []) == ()


def test_an_action_without_a_target_is_still_a_candidate() -> None:
    words, occurrences = page("zzarrange bloods and then zzreview chart and then zzcontact")
    found = run(words, occurrences)
    assert any(ids(words, "zzcontact")[0] in c.word_ids for c in found)


def test_a_reference_range_with_a_unit_is_not_a_result_of_its_own() -> None:
    for line in ("zzalpha 12 zzu (3 - 9 zzu)", "zzalpha 12 3-9 zzu"):
        words, occurrences = page(line, kind="row")
        cited = [fact("measurement", ids(words, "zzalpha", "12") + tuple(w.word_id for w in words if w.text == "zzu"))]
        assert checks(run(words, occurrences, cited[:1])) == [], line
    # a range that is the only figure is still a result
    assert checks(run(*page("zzalpha 3-9 zzu", kind="row"))) == ["result_row_without_fact"]


def by_columns(*rows: str) -> tuple[list[PageWord], list[Occurrence]]:
    """A table whose words are stored column by column; each row is an occurrence."""
    table = [row.split() for row in rows]
    words: list[PageWord] = []
    at: list[list[str]] = [[] for _ in table]
    for column in range(len(table[0])):
        for n, row in enumerate(table):
            words.append(PageWord(f"w{len(words) + 1}", row[column]))
            at[n].append(words[-1].word_id)
    return words, [Occurrence(ids_[0], "row", tuple(ids_)) for ids_ in at]


def test_nearness_is_measured_in_row_order() -> None:
    assert "prescription_like" in classes(run(*by_columns(*["zzdrug 5 zzdaily"] * 12)))
    assert "number_unit" in classes(run(*by_columns(*["zzalpha 12 3-9"] * 12)))


def test_a_not_a_fact_match_lowers_rank_and_keeps_the_checks() -> None:
    words, occurrences = page("zzphone zzalpha 12 zzu", kind="row")
    (found,) = run(words, occurrences, [fact("measurement", ids(words, "12", "zzu"))])
    assert found.check == "result_row_without_fact"
    assert found.rank < 1
    listed = page("zzphone zzdrug 5", "zzphone zzother 10")
    assert checks(run(*listed)) == ["medication_row_without_fact"] * 2


def test_an_allergy_line_does_not_mark_the_list_below_it() -> None:
    words, occurrences = page("zzallergies none", "zzdrug 5 mg zzdaily", "zzother 10 mg zzdaily")
    found = [c for c in run(words, occurrences) if "drug" in c.classes]
    assert [c.check for c in found] == ["medication_row_without_fact"] * 2
    assert all(c.rank > 1 for c in found)


def test_a_heading_carries_into_the_context_below_it() -> None:
    for heading in ("zzfamily history", "ZZFAMILY HISTORY", "Zzfamily History:"):
        found = run(*page(heading, "zzache"))
        (under,) = [c for c in found if "diagnosis" in c.classes]
        assert under.context["attribution"] == "relative", heading
    after = run(*page("zzfamily history", "OTHER", "zzache"))
    assert [c.context["attribution"] for c in after if "diagnosis" in c.classes] == ["patient"]


def test_a_context_cue_stays_in_its_clause() -> None:
    rules = Rules(clause_splitters=("zzbut", ";"))
    words, occurrences = page("zzno fever zzbut zzache today")
    (found,) = sweep.candidates(words, occurrences, (), PACK, rules)
    assert found.context["polarity"] == "stated"


def test_a_context_value_with_no_cue_is_marked_as_a_default() -> None:
    (found,) = run(*page("zzno zzache today"))
    assert found.context["defaulted"] == "attribution,temporality"


def test_overlapping_action_terms_give_one_candidate() -> None:
    rules = Rules()
    rules.sweep["terms"]["action"] = ["zzarrange", "zzarrange urgent"]
    words, occurrences = page("zzarrange urgent bloods and then zzarrange chart")
    found = sweep.candidates(words, occurrences, (), PACK, rules)
    assert len({c.candidate_id for c in found}) == len(found)


def test_common_date_forms_are_candidates() -> None:
    for line in ("seen 3rd April 2024", "seen April 2024", "seen 3 Apr 24"):
        assert "date" in classes(run(*page(line))), line
    for line in ("seen in 2024", "took 3 of 24", "wait 5 min 30", "the year 2024"):
        assert "date" not in classes(run(*page(line))), line


def test_a_title_case_heading_is_a_heading() -> None:
    assert "heading_value" in classes(run(*page("Current Problems", "gout")))


def test_words_outside_every_occurrence_are_split_by_line() -> None:
    boxed = [
        PageWord(f"w{n + 1}", "zzdrug", polygon=(0.0, y, 1.0, y, 1.0, y + 1, 0.0, y + 1))
        for n, y in enumerate((0.0, 0.0, 5.0))
    ]
    assert [c.word_ids for c in run(boxed, [])] == [("w1", "w2"), ("w3",)]
    unboxed = [PageWord(f"w{n}", "zzdrug") for n in range(3000)]
    assert max(len(c.word_ids) for c in run(unboxed, [])) <= 40


def test_an_inline_label_does_not_carry_to_the_lines_below() -> None:
    for line in ("zzfamily history: nil", "Plan: zzwill ring"):
        found = run(*page("zzfamily history", line, "zzache today"))
        (under,) = [c for c in found if "diagnosis" in c.classes]
        assert (under.context["attribution"], under.context["temporality"]) == ("patient", "current"), line


def test_a_title_case_item_does_not_end_a_headings_carry() -> None:
    found = run(*page("zzfamily history", "Goitre", "zzache"))
    (under,) = [c for c in found if "diagnosis" in c.classes]
    assert under.context["attribution"] == "relative"
