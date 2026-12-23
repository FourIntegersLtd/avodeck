"""How a record states someone's age in years comes from the jurisdiction pack (rule 11, R6-06)."""

from __future__ import annotations

import pytest

from app.core import packs
from tests.support.packs import FIXTURE, LAUNCH, Combo


def ages(combo: Combo, text: str) -> list[int]:
    pack = packs.load_library(combo.root).combine(*combo.codes)
    return [int(m.group("age")) for p in pack.age_patterns() for m in p.finditer(text)]


@pytest.mark.parametrize(
    "words",
    ["aged 50", "Age: 50", "a 50-year-old", "50 years old", "50 yo", "AGED 50 years", "50 years of age", "50 y/o"],
)
def test_the_launch_pack_reads_these_ages(words: str) -> None:
    assert ages(LAUNCH, words) == [50]


@pytest.mark.parametrize("words", ["aged 3 months", "dosage 40 years ago", "age: 3/12"])
def test_the_launch_pack_takes_nothing_else_for_an_age(words: str) -> None:
    assert ages(LAUNCH, words) == []


def test_the_fixture_pack_states_ages_its_own_way() -> None:
    assert ages(FIXTURE, "zz-aged 41") == [41]
    assert ages(FIXTURE, "aged 41") == []
