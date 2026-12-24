"""The words for why a search raised an entry come from the case's packs (rule 11): every reason key a rule or the AI
read may give, and every question the search by meaning asks, has a label in the specialty's vocabulary. The labels are
for the screen, so they are not among the words an AI prompt may use."""

from __future__ import annotations

import pytest

from app.core import packs
from tests.support.packs import BOTH, FIXTURE, FIXTURE_CODED, FIXTURE_ROOT, LAUNCH, LAUNCH_ROOT, Combo

ALL = [*BOTH, FIXTURE_CODED]


@pytest.fixture(scope="module")
def library() -> packs.PackLibrary:
    return packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT)


def reason_keys(pack: packs.MergedPack) -> set[str]:
    questions = {q.key for t in pack.focus_topics() for q in pack.focus_topic_rules(t["key"]).sub_queries}
    return {r.key for r in pack.focus_raise_reasons()} | questions


@pytest.mark.parametrize("combo", ALL, ids=lambda c: "/".join(c.codes))
def test_every_reason_a_search_may_give_has_a_label_that_is_not_its_key(
    library: packs.PackLibrary, combo: Combo
) -> None:
    pack = library.combine(*combo.codes)
    labels = {key: pack.focus_reason_label(key) for key in reason_keys(pack)}
    assert [k for k, label in labels.items() if not label or label == k or "_" in label] == []


def test_the_label_is_the_packs_own(library: packs.PackLibrary) -> None:
    launch, fixture = library.combine(*LAUNCH.codes), library.combine(*FIXTURE.codes)
    assert launch.focus_reason_label("test_result") == "Test result"
    assert launch.focus_reason_label("zz_low_measure") is None
    assert fixture.focus_reason_label("zz_low_measure") == "zz low measure"
    assert fixture.focus_reason_label("test_result") is None


@pytest.mark.parametrize("combo", ALL, ids=lambda c: "/".join(c.codes))
def test_the_labels_are_not_given_to_a_prompt(library: packs.PackLibrary, combo: Combo) -> None:
    assert "focus_reasons" not in str(library.combine(*combo.codes).prompt_context())
