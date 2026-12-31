"""Pack data other slices read: views and legal test per question type, registration number forms, and the
wording of the offer of more time (N-016, N-040, N-033)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.core import packs
from tests.support.packs import BOTH, FIXTURE, FIXTURE_ROOT, LAUNCH, LAUNCH_ROOT, Combo, copy_packs, write


@pytest.fixture(scope="module")
def library() -> packs.PackLibrary:
    return packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT)


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.case_type)
def test_every_question_type_says_which_views_it_offers(library: packs.PackLibrary, combo: Combo) -> None:
    pack = library.combine(*combo.codes)
    known = {v["code"] for v in pack.opinion_views()}
    for kind in pack.question_types():
        assert set(kind["opinion_views"]) <= known, kind["key"]
    assert any(kind["opinion_views"] for kind in pack.question_types())


def test_a_launch_causation_question_offers_no_breach_views_or_breach_test(library: packs.PackLibrary) -> None:
    pack = library.combine(*LAUNCH.codes)
    types = {t["key"]: t for t in pack.question_types()}
    offered = [key for key, t in types.items() if t["opinion_views"]]
    assert offered == ["breach"]
    assert types["breach"]["opinion_views"] == [v["code"] for v in pack.opinion_views()]
    assert [key for key, t in types.items() if "legal_test" in t] == ["breach"]
    assert f"## {types['breach']['legal_test']}\n" in pack.legal_tests()


@pytest.mark.parametrize(
    ("combo", "body", "good", "bad"),
    [
        (LAUNCH, "GMC", ["1234567"], ["abc", "123456", "12345678"]),
        (LAUNCH, "NMC", ["98A1234E"], ["abc", "1234567"]),
        (FIXTURE, "ZZ-REG", ["ZZ1234"], ["abc", "1234"]),
    ],
    ids=["gmc", "nmc", "fixture"],
)
def test_registration_number_forms(
    library: packs.PackLibrary, combo: Combo, body: str, good: list[str], bad: list[str]
) -> None:
    form = library.combine(*combo.codes).registration_number_format(body)
    assert form is not None
    assert all(re.fullmatch(form, number) for number in good)
    assert not any(re.fullmatch(form, number) for number in bad)


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_a_body_with_no_form_takes_any_number(library: packs.PackLibrary, combo: Combo) -> None:
    assert library.combine(*combo.codes).registration_number_format("Another body") is None


def test_a_form_that_is_not_a_pattern_is_refused_at_load(tmp_path: Path) -> None:
    launch, fixtures = copy_packs(tmp_path)
    meta = fixtures / f"jurisdiction/{FIXTURE.jurisdiction}/pack.yaml"
    old = "registration_number_formats: {ZZ-REG: 'ZZ\\d{4}'}"
    text = meta.read_text()
    assert old in text
    write(meta, text.replace(old, "registration_number_formats: {ZZ-REG: '('}"))
    with pytest.raises(packs.PackError, match="registration_number_formats"):
        packs.load_library(launch, fixtures)


def test_the_offer_of_more_time_speaks_to_the_reader(library: packs.PackLibrary) -> None:
    text = library.combine(*LAUNCH.codes).extension_request(days="14")
    assert "whether you can agree" in text
    assert library.combine(*LAUNCH.codes).instructing_party_types()[0]["label"] not in text
