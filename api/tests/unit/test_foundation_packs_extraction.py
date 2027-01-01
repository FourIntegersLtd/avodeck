"""The pack file `extraction.yaml` (decision 0049): identity fields, span shapes, the risk list, sweep
vocabularies, context cues and clause splitting, read through `MergedPack.extraction_rules()`."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from app.core import packs
from tests.support.packs import BOTH, FIXTURE, FIXTURE_CODED, FIXTURE_ROOT, LAUNCH_ROOT, Combo, copy_packs, write

TERM_CLASSES = (
    "drug dose_unit frequency investigation procedure result_unit result_flag action referral alert symptom "
    "diagnosis examination history treatment_decision safety_netting consent hospital_event conclusion follow_up"
).split()
NOT_A_FACT = ("administrative", "allergy_list", "past_medication_list", "furniture")
CONTEXT = {
    "polarity": ("negated",),
    "temporality": ("historical", "planned"),
    "attribution": ("relative", "third_party"),
    "action_status": ("requested", "done", "declined", "considered", "not_indicated"),
}
SPECIALTY_FILE = "specialty/zz-specialty/extraction.yaml"


@pytest.fixture(scope="module")
def library() -> packs.PackLibrary:
    return packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT)


@pytest.mark.parametrize("combo", BOTH, ids=["launch", "fixture"])
def test_the_launch_pack_and_the_fixture_pack_both_fill_every_slot(library: packs.PackLibrary, combo: Combo) -> None:
    rules = library.combine(*combo.codes).extraction_rules()
    assert rules.identity_fields and rules.mandatory_fields and rules.span_shapes
    assert rules.high_stakes and all(0 <= rate <= 1 for rate in rules.high_stakes.values())
    assert rules.action_kinds and rules.clause_splitters
    assert rules.value_is_not_a_span == ()
    assert set(rules.sweep["terms"]) == set(rules.sweep["kinds"]) == set(TERM_CLASSES)
    assert set(rules.sweep["not_a_fact"]) == set(NOT_A_FACT)
    assert {feature: set(values) for feature, values in rules.context.items()} == {
        feature: set(values) for feature, values in CONTEXT.items()
    }
    lists = [*rules.sweep["terms"].values(), *rules.sweep["not_a_fact"].values()]
    lists += [cues for values in rules.context.values() for cues in values.values()]
    assert all(isinstance(words, tuple) and words for words in lists)


@pytest.mark.parametrize("combo", BOTH, ids=["launch", "fixture"])
def test_every_fact_kind_has_identity_and_mandatory_fields(library: packs.PackLibrary, combo: Combo) -> None:
    pack = library.combine(*combo.codes)
    rules = pack.extraction_rules()
    fields = {kind["key"]: set(kind["fields"]) for kind in pack.fact_kinds()}
    for slot in (rules.identity_fields, rules.mandatory_fields):
        assert set(slot) == set(fields)
        assert all(names and set(names) <= fields[kind] for kind, names in slot.items())


def test_the_rules_are_built_once_and_cannot_be_changed(library: packs.PackLibrary) -> None:
    pack = library.combine(*FIXTURE.codes)
    rules = pack.extraction_rules()
    assert pack.extraction_rules() is rules
    with pytest.raises(TypeError):
        rules.high_stakes["session"] = 1.0  # type: ignore[index]
    with pytest.raises(TypeError):
        rules.sweep["terms"]["drug"] = ()  # type: ignore[index]
    with pytest.raises(TypeError):
        rules.context["polarity"]["negated"] = ()  # type: ignore[index]


@pytest.fixture
def tree(tmp_path: Path) -> tuple[Path, Path]:
    return copy_packs(tmp_path)


def test_a_specialty_without_the_file_loads_and_says_so_when_asked(tree: tuple[Path, Path]) -> None:
    _, fixtures = tree
    assert not (fixtures / "specialty/zz-coded/extraction.yaml").exists()
    (fixtures / SPECIALTY_FILE).unlink()  # zz-coded extends zz-specialty, so it would inherit the file
    library = packs.load_library(fixtures)
    for combo in (FIXTURE, FIXTURE_CODED):
        with pytest.raises(packs.PackError, match=combo.specialty):
            library.combine(*combo.codes).extraction_rules()


def _set(path: str, value: Any) -> Callable[[dict[str, Any]], None]:
    def change(data: dict[str, Any]) -> None:
        *parents, last = path.split("/")
        for key in parents:
            data = data[key]
        data[last] = value

    return change


def _drop(path: str) -> Callable[[dict[str, Any]], None]:
    def change(data: dict[str, Any]) -> None:
        *parents, last = path.split("/")
        for key in parents:
            data = data[key]
        del data[last]

    return change


BAD = {
    "unknown kind": (_set("identity_fields/zz_none", ["name"]), "identity_fields.*zz_none"),
    "unknown identity field": (_set("identity_fields/session", ["zz_none"]), "identity_fields.*zz_none"),
    "unknown mandatory field": (_set("mandatory_fields/session", ["zz_none"]), "mandatory_fields.*zz_none"),
    "unknown span field": (_set("span_shapes", {"session.zz_none": "words"}), "span_shapes.*zz_none"),
    "unknown span kind": (_set("span_shapes", {"zz_none.name": "words"}), "span_shapes.*zz_none"),
    "unknown value field": (_set("value_is_not_a_span", ["session.zz_none"]), "value_is_not_a_span.*zz_none"),
    "unknown risk kind": (_set("high_stakes", [{"kind": "zz_none", "sample_rate": 0.1}]), "high_stakes.*zz_none"),
    "unknown action kind": (_set("action_kinds", ["zz_none"]), "action_kinds.*zz_none"),
    "unknown sweep kind": (_set("sweep/kinds/drug", ["zz_none"]), "sweep.*zz_none"),
    "no identity fields": (_drop("identity_fields/session"), "identity_fields.*session"),
    "no mandatory fields": (_drop("mandatory_fields/session"), "mandatory_fields.*session"),
    "class without kinds": (_drop("sweep/kinds/drug"), "sweep.*kinds.*drug"),
    "not a date": (_set("span_shapes", {"measurement.name": "date_like"}), "span_shapes.*measurement.name"),
    "rate above one": (_set("high_stakes", [{"kind": "session", "sample_rate": 1.5}]), "high_stakes"),
    "rate below zero": (_set("high_stakes", [{"kind": "session", "sample_rate": -0.1}]), "high_stakes"),
    "empty term class": (_set("sweep/terms/drug", []), "sweep.*terms.*drug"),
    "missing term class": (_drop("sweep/terms/drug"), "sweep.*terms.*drug"),
    "empty not-a-fact class": (_set("sweep/not_a_fact/furniture", []), "not_a_fact.*furniture"),
    "empty context cues": (_set("context/polarity/negated", []), "context.*negated"),
    "missing slot": (_drop("clause_splitters"), "clause_splitters"),
    "class that looks for no kind": (_set("sweep/kinds/drug", []), "sweep.*kinds.*drug"),
    "risk kind listed twice": (
        _set("high_stakes", [{"kind": "session", "sample_rate": 0.1}, {"kind": "session", "sample_rate": 0}]),
        "high_stakes.*session",
    ),
    "unknown key": (_set("zz_extra", []), "zz_extra"),
}


@pytest.mark.parametrize("case", BAD)
def test_each_bad_entry_is_refused_with_the_file_and_key(tree: tuple[Path, Path], case: str) -> None:
    _, fixtures = tree
    change, key = BAD[case]
    data = yaml.safe_load((fixtures / SPECIALTY_FILE).read_text())
    change(data)
    write(fixtures / SPECIALTY_FILE, yaml.safe_dump(data))
    with pytest.raises(packs.PackError, match=rf"(?s)extraction\.yaml.*({key})|({key}).*extraction\.yaml"):
        packs.load_library(fixtures)


def test_the_overlay_adds_to_the_specialty_lists(tree: tuple[Path, Path]) -> None:
    _, fixtures = tree
    before = packs.load_library(fixtures).combine(*FIXTURE.codes).extraction_rules()
    overlay = fixtures / "overlay/zz-test/zz-specialty"
    write(overlay / "pack.yaml", "jurisdiction: zz-test\nspecialty: zz-specialty\nversion: 0.0.1\n")
    write(
        overlay / "extraction.yaml",
        yaml.safe_dump(
            {
                "identity_fields": {"session": ["duration_minutes"], "measurement": ["via"]},
                "clause_splitters": ["zz-then"],
                "high_stakes": [{"kind": "session", "sample_rate": 0.9}],
                "sweep": {"terms": {"drug": ["zzlocal"]}},
                "context": {"polarity": {"negated": ["zznever"]}},
            }
        ),
    )
    packs.load_library.cache_clear()
    after = packs.load_library(fixtures).combine(*FIXTURE.codes).extraction_rules()
    assert after.sweep["terms"]["drug"] == (*before.sweep["terms"]["drug"], "zzlocal")
    assert after.context["polarity"]["negated"] == (*before.context["polarity"]["negated"], "zznever")
    assert after.clause_splitters == (*before.clause_splitters, "zz-then")
    assert after.identity_fields["measurement"] == (*before.identity_fields["measurement"], "via")
    assert after.identity_fields["session"] == before.identity_fields["session"]  # listed twice, kept once
    assert after.high_stakes == {**before.high_stakes, "session": 0.9}


def test_the_new_slots_never_reach_a_prompt(tree: tuple[Path, Path]) -> None:
    _, fixtures = tree
    tasks = (None, "T-02", "T-04", "T-06", "T-07d", "T-15a")
    filled = packs.load_library(fixtures).combine(*FIXTURE.codes)
    with_file = [filled.prompt_context(task) for task in tasks]
    (fixtures / SPECIALTY_FILE).unlink()
    packs.load_library.cache_clear()
    bare = packs.load_library(fixtures).combine(*FIXTURE.codes)
    assert [bare.prompt_context(task) for task in tasks] == with_file
