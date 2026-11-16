"""Slice A: scoring one record entry against the accepted focus terms (decision 0039, `pipeline/focus.py`).

Pure rules, no database and no model:
- Words are compared after folding case, spacing, hyphens and accents; a term matches only as whole words.
- A term of several words matches as those words in a row. One edit (a letter added, dropped, changed or two
  neighbours swapped) is forgiven only in a single word of six or more letters.
- The topic's short forms count as terms. Negation is not read: "no chest pain" is a match (a person decides).
- A match records ids only (term, page, word ids), never text (rule 6).
- No match: the entry kind or the page's source type can still make it `always`; a similarity to the issue can
  only raise `none` to `possible` (with a topic fact kind it needs less); an unreadable page is `unreadable`,
  keeping any matches. Precedence: unreadable, match, always, possible, none.
The words in these tests are made up and carry no topic of the launch packs (rule 11).
"""

from __future__ import annotations

import dataclasses
import uuid

import pytest

from app.core.contracts.focus import AcceptedTerm
from app.core.packs import default_library
from app.features.pipeline import focus
from tests.support.packs import FIXTURE, LAUNCH, Combo

ISSUE = uuid.uuid4()
PAGE = uuid.uuid4()
RULES = focus.Rules(
    always_kinds=frozenset({"letter"}), always_source_types=frozenset({"letters"}), min_ocr_confidence=0.6
)


def term(text: str, *, abbreviations: tuple[str, ...] = (), fact_kinds: tuple[str, ...] = ()) -> AcceptedTerm:
    return AcceptedTerm(
        id=uuid.uuid4(),
        issue_id=ISSUE,
        term=text,
        topic_key="zz_topic",
        abbreviations=abbreviations,
        fact_kinds=fact_kinds,
    )


def entry(
    text: str,
    *,
    kind: str = "consultation",
    source_type: str | None = "primary_care_record",
    ocr_confidence: float | None = 0.9,
    handwriting: bool = False,
    unreadable: bool = False,
    fact_kinds: tuple[str, ...] = (),
) -> focus.Entry:
    words = tuple(focus.Word(f"w{n}", w) for n, w in enumerate(text.split(), start=1))
    return focus.Entry(
        entry_id=uuid.uuid4(),
        page_id=PAGE,
        kind=kind,
        source_type=source_type,
        ocr_confidence=ocr_confidence,
        handwriting=handwriting,
        unreadable=unreadable,
        words=words,
        fact_kinds=fact_kinds,
    )


def band(text: str, *terms: AcceptedTerm, **kw: object) -> str:
    return focus.score_entry(entry(text, **kw), list(terms), RULES).band  # type: ignore[arg-type]


# Folding ------------------------------------------------------------------------------------------


def test_text_is_folded_for_case_spacing_hyphens_and_accents() -> None:
    assert focus.normalise("  Café  Au-LAIT\t") == "cafe au lait"
    assert focus.normalise("#NOF, 30/500") == "nof 30 500"
    assert focus.normalise("") == ""


def test_one_edit_means_a_letter_added_dropped_changed_or_two_neighbours_swapped() -> None:
    near = [("kitchen", "kitchne"), ("kitchen", "kitche"), ("kitchen", "kitchens"), ("kitchen", "kitchan")]
    far = [("kitchen", "kitcnhe"), ("kitchen", "kitch"), ("kitchen", "citchan"), ("kitchen", "garden")]
    assert all(focus.within_one_edit(a, b) for a, b in near)
    assert not any(focus.within_one_edit(a, b) for a, b in far)


# Matching -----------------------------------------------------------------------------------------


def test_a_term_matches_only_as_a_whole_word_in_any_case_with_punctuation_around_it() -> None:
    needle = term("pain")
    assert band("Chest PAIN, worse today.", needle) == "match"
    assert band("painful joints", needle) == "none"
    assert band("a paint colour", needle) == "none"


def test_a_term_of_several_words_matches_those_words_in_a_row_and_records_their_word_ids() -> None:
    needle = term("chest pain")
    scored = focus.score_entry(
        entry(
            "Seen with chest pain today",
        ),
        [needle],
        RULES,
    )
    assert scored.band == "match"
    assert scored.matched == (focus.Hit(term_id=needle.id, page_id=PAGE, word_ids=("w3", "w4")),)
    assert band("pain in the chest", needle) == "none"
    assert band("chest and pain", needle) == "none"


def test_a_hyphen_or_a_space_between_words_is_the_same_thing() -> None:
    assert band("co codamol 30", term("co-codamol")) == "match"
    assert band("co-codamol 30", term("co-codamol")) == "match"
    assert band("co-codamol 30", term("co codamol")) == "match"


def test_accents_in_the_page_or_the_term_make_no_difference() -> None:
    assert band("Seen at the café", term("cafe")) == "match"
    assert band("Seen at the cafe", term("café")) == "match"


def test_a_single_word_of_six_or_more_letters_forgives_one_edit() -> None:
    assert band("temperature rose", term("temperatuer")) == "match"  # two neighbours swapped
    assert band("temperatur rose", term("temperature")) == "match"  # one letter dropped
    assert band("temperatures rose", term("temperature")) == "match"  # one letter added
    assert band("temperaturo rose", term("temperature")) == "match"  # one letter changed


def test_two_edits_a_short_word_or_a_phrase_are_not_forgiven() -> None:
    assert band("tempratur rose", term("temperature")) == "none", "two letters dropped"
    assert band("fever", term("fevor")) == "none", "five letters: exact only"
    assert band("chest pian", term("chest pain")) == "none", "a phrase must match word for word"
    assert band("gardan", term("garden")) == "match", "six letters are the shortest that are forgiven"
    assert band("tired", term("tirad")) == "none"


def test_a_short_form_of_the_topic_counts_as_a_term_and_is_recorded_against_a_term_of_the_topic() -> None:
    needle = term("elevated pulse", abbreviations=("EP", "BPM"))
    scored = focus.score_entry(entry("ep 118 on arrival"), [needle], RULES)
    assert scored.band == "match"
    assert scored.matched == (focus.Hit(term_id=needle.id, page_id=PAGE, word_ids=("w1",)),)
    assert band("deep sleep", needle) == "none", "a short form is a whole word"


def test_an_abbreviation_with_punctuation_in_it_is_found_as_the_words_it_is() -> None:
    assert band("on #NOF pathway", term("zz", abbreviations=("#NOF",))) == "match"


def test_negation_is_not_read_so_a_negated_mention_is_still_a_match() -> None:
    assert band("No chest pain. Denies chest pain.", term("chest pain")) == "match"


def test_every_distinct_term_found_is_recorded_once_and_more_terms_score_higher() -> None:
    a, b = term("pain"), term("fever")
    one = focus.score_entry(entry("pain pain pain"), [a, b], RULES)
    two = focus.score_entry(entry("pain and fever"), [a, b], RULES)
    assert [h.term_id for h in one.matched] == [a.id]
    assert {h.term_id for h in two.matched} == {a.id, b.id}
    assert two.score > one.score > 0


def test_a_match_holds_ids_and_never_page_text() -> None:
    hit = focus.score_entry(entry("secret words here"), [term("secret")], RULES).matched[0]
    assert {f.name for f in dataclasses.fields(hit)} == {"term_id", "page_id", "word_ids"}
    assert "secret" not in repr(focus.score_entry(entry("secret words here"), [term("secret")], RULES))


def test_nothing_found_with_no_signal_is_none_with_no_score() -> None:
    scored = focus.score_entry(entry("plain note"), [term("zebra")], RULES)
    assert (scored.band, scored.score, scored.matched) == ("none", 0.0, ())
    assert focus.score_entry(entry(""), [term("zebra")], RULES).band == "none"
    assert focus.score_entry(entry("anything"), [], RULES).band == "none"


# The fact kind and similarity signals ----------------------------------------------------------------


def test_a_similar_page_raises_none_to_possible_and_never_to_match() -> None:
    needle = term("zebra")
    high = focus.score_entry(entry("plain note"), [needle], RULES, similarity=0.72)
    assert (high.band, high.score, high.matched) == ("possible", 0.72, ())
    assert focus.score_entry(entry("plain note"), [needle], RULES, similarity=0.59).band == "none"
    assert focus.score_entry(entry("plain note"), [needle], RULES, similarity=None).band == "none"


def test_a_topic_fact_kind_lowers_the_similarity_needed_and_alone_is_not_enough() -> None:
    needle = term("zebra", fact_kinds=("result",))
    agree = entry("plain note", fact_kinds=("result", "task"))
    other = entry("plain note", fact_kinds=("task",))
    assert focus.score_entry(agree, [needle], RULES).band == "none", "a fact kind alone changes nothing"
    assert focus.score_entry(agree, [needle], RULES, similarity=0.5).band == "possible"
    assert focus.score_entry(agree, [needle], RULES, similarity=0.4).band == "none"
    assert focus.score_entry(other, [needle], RULES, similarity=0.5).band == "none"


def test_similarity_never_changes_a_match_or_lowers_a_band() -> None:
    needle = term("zebra")
    matched = focus.score_entry(entry("a zebra crossing"), [needle], RULES, similarity=0.1)
    assert matched.band == "match"
    always = focus.score_entry(entry("note", kind="letter"), [needle], RULES, similarity=0.9)
    assert always.band == "always"


# Always shown and unreadable ----------------------------------------------------------------------------


def test_an_entry_kind_or_a_source_type_the_pack_always_shows_is_always() -> None:
    assert band("nothing here", term("zebra"), kind="letter") == "always"
    assert band("nothing here", term("zebra"), source_type="letters") == "always"
    assert band("nothing here", term("zebra")) == "none"
    assert band("nothing here", term("zebra"), source_type=None) == "none"


def test_a_match_beats_always() -> None:
    assert band("a zebra", term("zebra"), kind="letter") == "match"


def test_a_low_confidence_page_handwriting_or_an_unreadable_page_is_unreadable() -> None:
    needle = term("zebra")
    assert band("nothing", needle, ocr_confidence=0.59) == "unreadable"
    assert band("nothing", needle, ocr_confidence=0.6) == "none", "the floor itself is readable"
    assert band("nothing", needle, ocr_confidence=None) == "none", "no confidence recorded is not unreadable"
    assert band("nothing", needle, handwriting=True) == "unreadable"
    assert band("nothing", needle, unreadable=True) == "unreadable"


def test_unreadable_beats_always_and_keeps_the_matches_it_found() -> None:
    needle = term("zebra")
    assert band("nothing", needle, kind="letter", ocr_confidence=0.2) == "unreadable"
    scored = focus.score_entry(entry("a zebra", ocr_confidence=0.2), [needle], RULES)
    assert scored.band == "unreadable"
    assert [h.term_id for h in scored.matched] == [needle.id]
    assert scored.score > 0


# Pack rules and helpers --------------------------------------------------------------------------------


@pytest.mark.parametrize("combo", [LAUNCH, FIXTURE], ids=["launch", "fixture"])
def test_the_rules_come_from_the_packs_always_show_and_unreadable_blocks(combo: Combo) -> None:
    pack = default_library().combine(*combo.codes)
    rules = focus.Rules.from_pack(pack)
    assert rules.always_kinds == frozenset(pack.focus_always_show()["entry_kinds"])
    assert rules.always_source_types == frozenset(pack.focus_always_show()["source_types"])
    assert rules.min_ocr_confidence == pack.focus_unreadable()["min_ocr_confidence"]


def test_the_fixture_pack_rules_are_not_the_launch_rules() -> None:
    launch = focus.Rules.from_pack(default_library().combine(*LAUNCH.codes))
    fixture = focus.Rules.from_pack(default_library().combine(*FIXTURE.codes))
    assert launch != fixture


def test_cosine_is_one_for_the_same_direction_and_zero_for_a_zero_vector() -> None:
    assert focus.cosine((1.0, 0.0), (2.0, 0.0)) == pytest.approx(1.0)
    assert focus.cosine((1.0, 0.0), (0.0, 1.0)) == pytest.approx(0.0)
    assert focus.cosine((0.0, 0.0), (1.0, 0.0)) == 0.0


def test_one_question_per_issue_is_the_issues_terms_in_order() -> None:
    other = uuid.uuid4()
    terms = [
        term("alpha"),
        term("beta").model_copy(update={"issue_id": other}),
        term("gamma", abbreviations=("GG",)),
    ]
    assert focus.issue_queries(terms) == {ISSUE: "alpha, gamma", other: "beta"}


# Short forms belong to the topic ------------------------------------------------------------------------------


def topic_terms(*texts: str, abbreviations: tuple[str, ...] = ("AB",)) -> list[AcceptedTerm]:
    return [term(text, abbreviations=abbreviations) for text in texts]


def test_a_short_form_is_recorded_against_the_first_term_of_the_topic_that_has_no_hit_of_its_own() -> None:
    first, second = topic_terms("alpha beta", "gamma")
    scored = focus.score_entry(entry("alpha beta ab"), [first, second], RULES)
    assert [(h.term_id, h.word_ids) for h in scored.matched] == [
        (first.id, ("w1", "w2")),
        (second.id, ("w3",)),
    ], "the first term found its own words, so the short form goes to the second"
    again = focus.score_entry(entry("gamma ab"), [first, second], RULES)
    assert [(h.term_id, h.word_ids) for h in again.matched] == [(first.id, ("w2",)), (second.id, ("w1",))]


def test_a_short_form_adds_nothing_when_every_term_of_the_topic_found_its_own_words() -> None:
    first, second = topic_terms("alpha beta", "gamma")
    scored = focus.score_entry(entry("alpha beta gamma ab"), [first, second], RULES)
    assert {h.term_id for h in scored.matched} == {first.id, second.id}
    assert all("w4" not in h.word_ids for h in scored.matched)


def test_a_short_form_alone_is_one_hit_however_many_terms_the_topic_has() -> None:
    first, second, third = topic_terms("alpha beta", "gamma", "delta")
    scored = focus.score_entry(entry("ab and ab"), [first, second, third], RULES)
    assert [(h.term_id, h.word_ids) for h in scored.matched] == [(first.id, ("w1",))]
