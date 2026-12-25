"""Slice A: the codes search of focused review (decision 0048, item 4; `focus_codes`).

It finds text shaped like a code of the pack's systems in an entry's words and raises the ones the pack lists for the
case's topics on the entry's own date. Telephone numbers, dates and identifier-like numbers are not codes. A pack with
no code list gives no search at all. Codes and words are the fixture pack's inventions.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from app.core.contracts.focus import EntryRaise
from app.core.packs import PackLibrary, default_library
from app.evals import focus_routes
from app.features.pipeline import focus, focus_codes
from tests.support.packs import FIXTURE, FIXTURE_CODED, FIXTURE_ROOT, LAUNCH, REPO

LIBRARY = default_library()
PACK = LIBRARY.combine(*FIXTURE_CODED.codes)
RULES = focus.Rules.from_pack(PACK)
ALPHA, BETA = "zz_alpha_topic", "zz_beta_topic"
OLD, NEW = date(2014, 5, 1), date(2020, 5, 1)  # ZQ-1001 is listed up to 2015-06-30, ZQ-1002 from the day after
TWIN = REPO / "api" / "tests" / "fixtures" / "focus" / "zz_alpha_topic.json"


def entry(text: str, day: date | None = NEW, **extra: Any) -> focus.Entry:
    values: dict[str, Any] = {
        "entry_id": "e1",
        "page_id": "p1",
        "kind": "zz_plain",
        "source_type": None,
        "ocr_confidence": 0.9,
        "handwriting": False,
        "unreadable": False,
        "words": tuple(focus.Word(f"w{n}", w) for n, w in enumerate(text.split(), start=1)),
        "event_date": day,
    }
    return focus.Entry(**{**values, **extra})


def found(text: str, day: date | None = NEW, *topics: str) -> list[tuple[str, ...]]:
    search = focus_codes.CodeSearch.from_pack(PACK, topics or (ALPHA,))
    assert search is not None
    raises = search.raises(entry(text, day))
    assert all(r.route == "codes" and r.reason_key == "listed_code" and r.term_id is None for r in raises)
    return [r.word_ids for r in raises]


def test_a_listed_code_raises_with_the_words_it_is_printed_in() -> None:
    assert found("zz coded ZQ-1002 today") == [("w3",)]
    assert found("(ZQ-1002), zz") == [("w1",)], "punctuation around it does not hide it"


def test_every_place_a_code_stands_is_kept() -> None:
    assert found("ZQ-1002 zz ZQ-1002") == [("w1",), ("w3",)]


def test_the_list_is_the_one_in_use_on_the_entrys_own_date() -> None:
    assert found("ZQ-1001 zz ZQ-1002", OLD) == [("w1",)]
    assert found("ZQ-1001 zz ZQ-1002", NEW) == [("w3",)]
    assert found("ZQ-1001 zz ZQ-1002", None) == [("w1",), ("w3",)], "an undated entry gets every line"


def test_only_the_codes_of_the_cases_topics_raise() -> None:
    assert found("ZQ-2001") == []
    assert found("ZQ-2001", NEW, ALPHA, BETA) == [("w1",)]


@pytest.mark.parametrize(
    "text",
    [
        "01632 960 1002",
        "1002",
        "12/03/2020 1002",
        "2020-10-02",
        "943 476 1002",
        "ZQ-10021",
        "AZQ-1002",
        "ZQ-1002-7",
        "zz ref 7ZQ-1002",
        "ZQ-9999",
    ],
)
def test_telephone_numbers_dates_and_identifiers_are_not_codes(text: str) -> None:
    assert found(text) == []


def test_a_pack_with_no_code_list_or_none_for_the_topics_gives_no_search() -> None:
    launch, plain = LIBRARY.combine(*LAUNCH.codes), LIBRARY.combine(*FIXTURE.codes)
    assert not launch.focus_has_code_list()
    assert focus_codes.CodeSearch.from_pack(launch, [t["key"] for t in launch.focus_topics()]) is None
    assert focus_codes.CodeSearch.from_pack(plain, (ALPHA,)) is None
    assert focus_codes.CodeSearch.from_pack(PACK, ()) is None
    assert focus_codes.CodeSearch.from_pack(PACK, ("zz_gamma_topic",)) is None


# In the piles ---------------------------------------------------------------------------------------------


def test_a_raise_lifts_an_entry_out_of_none_and_never_lowers_one() -> None:
    raised = (focus.Raise("codes", reason_key="listed_code", word_ids=("w1",)),)

    def band(**extra: Any) -> tuple[str, tuple[focus.Raise, ...], float]:
        scored = focus.score_entry(entry("ZQ-1002", **extra), (), RULES, raised=raised)
        return scored.band, scored.raises, scored.score

    assert band()[:2] == ("possible", raised) and 0 < band()[2] <= 1
    assert band(kind="zz_message")[:2] == ("always", raised)
    assert band(handwriting=True)[:2] == ("unreadable", raised)
    assert focus.score_entry(entry("ZQ-1002"), (), RULES).band == "none"


def test_what_is_raised_fits_the_shared_contract() -> None:
    EntryRaise(
        entry_id="00000000-0000-0000-0000-000000000001",  # type: ignore[arg-type]
        route="codes",
        reason_key=focus_codes.LISTED_CODE,
        word_ids=("w1",),
    )


# The gate -------------------------------------------------------------------------------------------------


def test_the_search_passes_its_gate_over_the_twin_bundle() -> None:
    """The twin read with the fixture pack that has a code list; its own pack has none, so there it does not run."""
    library = PackLibrary((FIXTURE_ROOT,))
    twin = focus_routes.load(TWIN, library)
    coded = replace(twin, pack=library.combine(*FIXTURE_CODED.codes))
    assert coded.assigned("codes") == {"zza-p10"}
    assert focus_routes.gate(coded, "codes") == []
    assert focus_routes.report(coded).routes["codes"].irrelevant == ()
    (problem,) = focus_routes.gate(twin, "codes")
    assert problem == "codes: not run (the pack has no code list for the topic)"
