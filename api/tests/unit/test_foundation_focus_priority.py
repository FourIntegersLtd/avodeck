"""The priority levels an entry is ordered by before its page is read (seventh review C.1, fifth review B.4).

The levels are the pack's (`focus_topics.yaml`, `priority_levels`): five lists of matchers, the first level first. An
entry takes the first level any of its evidence matches, and the last level when none does. No level is named in code.
Runs under the launch and the fixture packs.
"""

from __future__ import annotations

from typing import Any

import jsonschema_rs
import pytest
import yaml

from app.core import packs
from app.core.contracts.focus import Evidence, priority_level
from tests.support.packs import BOTH, FIXTURE, FIXTURE_ROOT, LAUNCH_ROOT, Combo, copy_packs

SCHEMA = LAUNCH_ROOT / "schema" / "focus_topics.schema.json"


@pytest.fixture(scope="module")
def library() -> packs.PackLibrary:
    return packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT)


def _raw(combo: Combo) -> list[list[dict[str, str]]]:
    return list(combo.raw("specialty", "focus_topics.yaml")["priority_levels"])


def _evidence(matcher: dict[str, str]) -> Evidence:
    return Evidence(route=matcher.get("route"), strength=matcher.get("strength"), grade=matcher.get("grade"))


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_five_levels_come_from_the_pack_file(library: packs.PackLibrary, combo: Combo) -> None:
    levels = library.combine(*combo.codes).focus_priority_levels()
    assert [list(map(dict, level)) for level in levels] == _raw(combo)
    assert len(levels) == 5


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_evidence_takes_the_first_level_that_lists_it(library: packs.PackLibrary, combo: Combo) -> None:
    levels = library.combine(*combo.codes).focus_priority_levels()
    seen: list[dict[str, str]] = []
    for number, matchers in enumerate(_raw(combo), start=1):
        for matcher in matchers:
            if matcher not in seen:
                assert priority_level([_evidence(matcher)], levels) == number, matcher
                seen.append(matcher)


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_the_highest_of_several_wins_and_no_evidence_is_the_last_level(
    library: packs.PackLibrary, combo: Combo
) -> None:
    levels = library.combine(*combo.codes).focus_priority_levels()
    raw = _raw(combo)
    assert priority_level([_evidence(raw[3][0]), _evidence(raw[0][0])], levels) == 1
    assert priority_level([], levels) == 5


def test_the_order_is_the_packs_alone(tmp_path: Any) -> None:
    launch, root = copy_packs(tmp_path)
    path = root / "specialty" / FIXTURE.specialty / "focus_topics.yaml"
    data = yaml.safe_load(path.read_text())
    data["priority_levels"].reverse()
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    turned = packs.load_library(launch, root).combine(*FIXTURE.codes).focus_priority_levels()
    first_was_last = _raw(FIXTURE)[-1][0]
    assert priority_level([_evidence(first_was_last)], turned) == 1


def test_a_pack_that_names_no_level_puts_every_entry_on_the_last(tmp_path: Any) -> None:
    launch, root = copy_packs(tmp_path)
    path = root / "specialty" / FIXTURE.specialty / "focus_topics.yaml"
    data = yaml.safe_load(path.read_text())
    del data["priority_levels"]
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    levels = packs.load_library(launch, root).combine(*FIXTURE.codes).focus_priority_levels()
    assert levels == ()
    assert priority_level([Evidence(strength="strong")], levels) == 5


@pytest.mark.parametrize(
    "levels",
    [[[]] * 4, [[]] * 6, [[{"nonsense": "x"}], [], [], [], []], [[{}], [], [], [], []]],
    ids=["four", "six", "unknown", "empty_matcher"],
)
def test_the_schema_takes_exactly_five_levels_of_known_matchers(levels: list[Any]) -> None:
    schema = jsonschema_rs.validator_for(yaml.safe_load(SCHEMA.read_text()))
    always = {"entry_kinds": [], "source_types": [], "days_around_index": 0}
    base = {"topics": [], "always_show": always, "unreadable": {"min_ocr_confidence": 0.5}}
    assert schema.is_valid(base | {"priority_levels": [[]] * 5})
    assert not schema.is_valid(base | {"priority_levels": levels})
