"""Slice A: every place the words route finds is kept, and a mention that something was absent, past or in the family is
labelled and still raised (decision 0048, items 2 to 4).

The words, short forms, word groups and cues are the fixture pack's, so nothing here depends on a launch pack. A raise
holds ids and keys only.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.core.contracts.focus import AcceptedTerm, EntryRaise
from app.core.packs import default_library
from app.features.pipeline import focus
from tests.support.packs import FIXTURE

PACK = default_library().combine(*FIXTURE.codes)
RULES = focus.Rules.from_pack(PACK)
SEARCH = focus.Search.from_pack(PACK)
TOPIC = next(t for t in PACK.focus_topics() if t["key"] == "zz_alpha_topic")
ISSUE = uuid.uuid4()


def pack_term(text: str) -> AcceptedTerm:
    return AcceptedTerm(
        id=uuid.uuid4(),
        issue_id=ISSUE,
        term=text,
        topic_key=TOPIC["key"],
        abbreviations=tuple(TOPIC["abbreviations"]),
        fact_kinds=tuple(TOPIC["fact_kinds"]),
    )


ALPHA, PAIR = pack_term("alphaterm"), pack_term("alpha term pair")
OWN = AcceptedTerm(id=uuid.uuid4(), issue_id=ISSUE, term="gammaword")  # the expert's own word: no topic


def score(text: str, *terms: AcceptedTerm, search: focus.Search | None = SEARCH, **extra: Any) -> focus.Scored:
    values: dict[str, Any] = {
        "entry_id": uuid.uuid4(),
        "page_id": uuid.uuid4(),
        "kind": "zz_plain",
        "source_type": None,
        "ocr_confidence": 0.9,
        "handwriting": False,
        "unreadable": False,
        "words": tuple(focus.Word(f"w{n}", w) for n, w in enumerate(text.split(), start=1)),
    }
    similarity = extra.pop("similarity", None)
    return focus.score_entry(
        focus.Entry(**{**values, **extra}), terms or (ALPHA,), RULES, similarity=similarity, search=search
    )


def words_raises(scored: focus.Scored) -> list[tuple[uuid.UUID, tuple[str, ...], str | None]]:
    return [(r.term_id, r.word_ids, r.mention) for r in scored.raises if r.route == "words"]  # type: ignore[misc]


def label(text: str, *terms: AcceptedTerm) -> str | None:
    """The label of the only mention in `text`, which must be raised whatever the label."""
    scored = score(text, *terms)
    assert scored.band == "match", "a labelled mention still raises"
    (only,) = words_raises(scored)
    return only[2]


# --- labels ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("seen with alphaterm today", None),
        ("zznot alphaterm today", "negated"),
        ("zz no alphaterm today", "negated"),
        ("ZZNOT, alphaterm today", "negated"),
        ("alphaterm zzabsent today", "negated"),
        ("zz clear of alphaterm", "negated"),
        ("zzformerly alphaterm noted", "historical"),
        ("zz parent had alphaterm", "family"),
        ("alphaterm noted zznot", None),
        ("zzabsent then alphaterm", None),
    ],
    ids=[
        "plain",
        "before",
        "phrase-before",
        "case-and-comma",
        "after",
        "topics-own-cue",
        "historical",
        "family",
        "before-cue-after",
        "after-cue-before",
    ],
)
def test_a_mention_is_labelled_from_the_packs_cues_and_still_raised(text: str, expected: str | None) -> None:
    assert label(text) == expected


def test_a_cue_reaches_only_as_far_as_the_pack_says() -> None:
    reach = SEARCH.cues.within_words
    assert label(" ".join(["zznot", *["zzfill"] * (reach - 1), "alphaterm"])) == "negated"
    assert label(" ".join(["zznot", *["zzfill"] * reach, "alphaterm"])) is None


@pytest.mark.parametrize("text", ["zznot well zzbut alphaterm", "zznot well. alphaterm seen", "alphaterm. zzabsent"])
def test_a_stop_word_or_the_end_of_a_sentence_ends_a_cues_reach(text: str) -> None:
    assert label(text) is None


def test_the_experts_own_word_uses_the_packs_general_cues_and_not_a_topics() -> None:
    assert label("zznot gammaword", OWN) == "negated"
    assert label("zz clear of gammaword", OWN) is None


def test_a_label_never_lowers_an_entry() -> None:
    plain, negated = score("zz zz alphaterm"), score("zz no alphaterm")
    assert (plain.band, plain.score) == (negated.band, negated.score) == ("match", 0.5)


# --- every occurrence --------------------------------------------------------------------------------------------


def test_every_occurrence_is_kept_each_with_its_own_label() -> None:
    scored = score("zznot alphaterm today. later alphaterm again. alphatern misread")
    assert words_raises(scored) == [
        (ALPHA.id, ("w2",), "negated"),
        (ALPHA.id, ("w5",), None),
        (ALPHA.id, ("w7",), None),
    ]
    assert [h.word_ids for h in scored.matched] == [("w2",)], "the piles' own list still holds the first"


def test_each_term_found_keeps_its_own_raises() -> None:
    scored = score("alpha term pair then alphaterm", ALPHA, PAIR)
    assert set(words_raises(scored)) == {(PAIR.id, ("w1", "w2", "w3"), None), (ALPHA.id, ("w5",), None)}


def test_a_short_form_is_raised_at_each_place_even_when_every_term_found_its_own_words() -> None:
    scored = score("alphaterm AZ then ZA", ALPHA)
    assert [w for _, w, _ in words_raises(scored)] == [("w1",), ("w2",), ("w4",)]
    assert {t for t, _, _ in words_raises(scored)} == {ALPHA.id}


def test_an_unreadable_entry_keeps_every_place_that_was_found() -> None:
    scored = score("alphaterm and alphaterm", handwriting=True)
    assert scored.band == "unreadable" and len(words_raises(scored)) == 2


# --- the packs guarded short forms and word groups ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("sent for ZED today", [("w3",)]),
        ("ZED zznote", []),
        ("ZED and zzwell", []),
        ("zzkeeps ZED", []),
        ("zed today", []),
        ("ZED zznote. ZED again", [("w3",)]),
    ],
    ids=["plain", "guard-after", "guard-phrase", "guard-before", "wrong-case", "second-place"],
)
def test_a_guarded_short_form_matches_only_where_the_pack_allows(text: str, found: list[tuple[str, ...]]) -> None:
    scored = score(text)
    assert [w for _, w, _ in words_raises(scored)] == found
    assert scored.band == ("match" if found else "none")


def test_a_word_group_matches_when_all_its_words_are_in_the_entry_in_any_order() -> None:
    scored = score("zzreview of the zzalpha today")
    assert (scored.band, words_raises(scored)) == ("match", [(ALPHA.id, ("w1", "w4"), None)])
    assert score("zzalpha of the zzkey today").band == "none", "words of two groups are not a group"


def test_a_word_group_cites_the_words_nearest_each_other_at_each_place() -> None:
    scored = score("zzreview zz zz zz zz zz zzalpha zzreview")
    assert [w for _, w, _ in words_raises(scored)] == [("w7", "w8")]


def test_a_word_group_is_labelled_only_when_the_cue_covers_all_of_it() -> None:
    assert label("zznot zzalpha zzreview") == "negated"
    assert label("zznot zzalpha. zzreview") is None


def test_the_experts_own_word_brings_no_topic_words_with_it() -> None:
    assert score("ZED zzalpha zzreview", OWN).band == "none"


# --- the meaning route -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("extra", [{}, {"handwriting": True}, {"kind": "zz_message"}], ids=["plain", "faint", "always"])
@pytest.mark.parametrize("text", ["zz nothing", "zz alphaterm"], ids=["no-words", "words"])
def test_a_close_page_is_raised_beside_whatever_the_words_found(text: str, extra: dict[str, Any]) -> None:
    scored = score(text, similarity=0.9, **extra)
    meaning = [r for r in scored.raises if r.route == "meaning"]
    assert [(r.reason_key, r.term_id, r.word_ids) for r in meaning] == [("page_meaning", None, ())]
    assert len(words_raises(scored)) == (1 if "alphaterm" in text else 0)


def test_a_page_that_is_not_close_is_not_raised() -> None:
    assert score("zz nothing", similarity=0.3).raises == ()
    assert score("zz nothing").raises == ()


# --- the shape ---------------------------------------------------------------------------------------------------


def test_every_raise_fits_the_contract_and_shows_no_text() -> None:
    scored = score("zz no alphaterm with ZED and zzalpha zzreview", similarity=0.9)
    assert len(scored.raises) == 4
    for r in scored.raises:
        EntryRaise(
            entry_id=uuid.uuid4(),
            route=r.route,
            reason_key=r.reason_key,
            mention=r.mention,
            term_id=r.term_id,  # type: ignore[arg-type]
            word_ids=r.word_ids,
        )
    assert "alphaterm" not in repr(scored) and "zzreview" not in repr(scored)
