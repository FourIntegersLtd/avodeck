"""The term model of `focus_topics.yaml` (P3a): what a term carries, how a bare string reads, and that a word two
topics share stays two rows, each with its own topic's attributes. Made-up words, fixture packs only (rule 11)."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from app.core.packs import focus_terms_of, load_library
from app.features.setup.focus import pack_term_rows
from tests.support.packs import FIXTURE, FIXTURE_ROOT, LAUNCH_ROOT

DEFAULTS: dict[str, Any] = {
    "strength": "moderate",
    "auto": False,
    "variants": [],
    "guards": {},
    "strength_conditions": {},
}
FULL: dict[str, Any] = {
    "text": "zz full word",
    "strength": "strong",
    "auto": True,
    "variants": ["zz ful word"],
    "guards": {"not_followed_by": ["zznote"], "not_preceded_by": ["zzkeeps"], "exact_only": True},
    "strength_conditions": {"requires_nearby": ["zzcount"], "requires_kind": ["measurement"]},
}


def document(term: Any) -> dict[str, Any]:
    doc: dict[str, Any] = FIXTURE.raw("specialty", "focus_topics.yaml")
    doc["topics"][0]["terms"] = [term]
    return doc


def errors(doc: dict[str, Any]) -> list[str]:
    schema = json.loads((LAUNCH_ROOT / "schema" / "focus_topics.schema.json").read_text())
    return [e.message for e in Draft202012Validator(schema).iter_errors(doc)]


def shared_rows() -> list[tuple[str, dict[str, Any]]]:
    pack = load_library(LAUNCH_ROOT, FIXTURE_ROOT).combine(*FIXTURE.codes)
    return [(k, t) for k, t in pack_term_rows(pack, "Whether zzalpha and zzbeta") if t["text"] == "zzshared"]


def test_bare_string_term_reads_as_moderate_not_auto_no_guards_no_conditions() -> None:
    assert focus_terms_of({"terms": ["  zz   word "]}) == [{"text": "zz word", **DEFAULTS}]


def test_object_term_keeps_strength_auto_variants_guards_and_conditions() -> None:
    assert errors(document(FULL)) == []
    assert focus_terms_of({"terms": [copy.deepcopy(FULL)]}) == [FULL]


@pytest.mark.parametrize(
    "bad",
    [
        {"strength": "huge"},
        {"guards": {"zz_unknown": []}},
        {"strength_conditions": {"zz_unknown": []}},
        {"zz_unknown": 1},
        {"strength_conditions": {"requires_kind": ["Not A Kind"]}},
    ],
)
def test_unknown_strength_guard_key_or_condition_key_fails_the_schema(bad: dict[str, Any]) -> None:
    assert errors(document({"text": "zz word"})) == []
    assert errors(document({"text": "zz word", **bad}))


def test_every_shipped_pack_and_fixture_pack_validates() -> None:
    load_library(LAUNCH_ROOT, FIXTURE_ROOT)  # loading validates every file
    for path in LAUNCH_ROOT.rglob("focus_topics.yaml"):
        import yaml

        assert errors(yaml.safe_load(path.read_text())) == [] or "overlay" in path.parts, path


def test_pack_terms_lists_a_shared_word_once_per_topic_each_with_its_own_strength() -> None:
    assert [(k, t["strength"], t["auto"]) for k, t in shared_rows()] == [
        ("zz_alpha_topic", "strong", True),
        ("zz_beta_topic", "weak", False),
    ]


def test_no_strength_is_computed_across_topics() -> None:
    (_, strong), (_, weak) = shared_rows()
    written = FIXTURE.raw("specialty", "focus_topics.yaml")["topics"]
    for term, topic in ((strong, written[0]), (weak, written[1])):
        own = next(t for t in topic["terms"] if isinstance(t, dict) and t["text"] == "zzshared")
        assert term == {**DEFAULTS, **own}
