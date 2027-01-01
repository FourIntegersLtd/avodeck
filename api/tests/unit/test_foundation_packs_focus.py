"""The specialty pack file `focus_topics.yaml` (decision 0039): topics that sort a case's records against the
issues the expert confirms. Runs under the launch and the fixture packs; expected values are read from the pack
files (rule 11), so a test proves a word came from the pack."""

from __future__ import annotations

import json
import re
from pathlib import Path

import jsonschema_rs
import pytest

from app.core import packs
from tests.support.packs import BOTH, FIXTURE, FIXTURE_ROOT, LAUNCH, LAUNCH_ROOT, Combo, copy_packs, write

KEY = re.compile(r"^[a-z][a-z0-9_]*$")
I18N_KEY = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")


@pytest.fixture(scope="module")
def library() -> packs.PackLibrary:
    return packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT)


def merged(library: packs.PackLibrary, combo: Combo) -> packs.MergedPack:
    return library.combine(*combo.codes)


def raw_topics(combo: Combo) -> list[dict[str, object]]:
    return list(combo.raw("specialty", "focus_topics.yaml")["topics"])


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_the_topics_come_from_the_pack_file(library: packs.PackLibrary, combo: Combo) -> None:
    topics = merged(library, combo).focus_topics()
    assert [t["key"] for t in topics] == [t["key"] for t in raw_topics(combo) if t.get("enabled", True)]
    assert topics
    for topic in topics:
        assert KEY.match(topic["key"])
        assert I18N_KEY.match(topic["label"]), topic["label"]
        for field in ("triggers", "terms", "abbreviations", "fact_kinds"):
            assert isinstance(topic[field], list), field
        assert topic["triggers"] and topic["terms"]
        words = [t["text"] if isinstance(t, dict) else t for t in topic["terms"]]  # a term is a word or an object
        assert all(isinstance(w, str) and w.strip() for w in [*topic["triggers"], *words])


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_a_topic_names_only_fact_kinds_the_pack_defines(library: packs.PackLibrary, combo: Combo) -> None:
    pack = merged(library, combo)
    kinds = {k["key"] for k in pack.fact_kinds()}
    named = {k for t in pack.focus_topics() for k in t["fact_kinds"]}
    assert named, "at least one topic points at fact kinds"
    assert named <= kinds


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_always_show_names_entry_kinds_and_source_types_the_pack_defines(
    library: packs.PackLibrary, combo: Combo
) -> None:
    pack = merged(library, combo)
    always = pack.focus_always_show()
    assert always["entry_kinds"] and always["source_types"]
    assert set(always["entry_kinds"]) <= {k["key"] for k in pack.entry_kinds()}
    assert set(always["source_types"]) <= {s["key"] for s in pack.source_types()}
    assert isinstance(always["days_around_index"], int) and always["days_around_index"] >= 0
    raw = combo.raw("specialty", "focus_topics.yaml")["always_show"]
    assert always["entry_kinds"] == raw["entry_kinds"]
    assert always["days_around_index"] == raw["days_around_index"]


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_unreadable_sets_a_confidence_floor(library: packs.PackLibrary, combo: Combo) -> None:
    floor = merged(library, combo).focus_unreadable()["min_ocr_confidence"]
    assert 0 < floor < 1
    assert floor == combo.raw("specialty", "focus_topics.yaml")["unreadable"]["min_ocr_confidence"]


def test_a_result_is_always_shown_at_launch(library: packs.PackLibrary) -> None:
    """Decision 0048: results are part of what the expert reads whatever the searches find."""
    always = merged(library, LAUNCH).focus_always_show()
    assert "result" in always["entry_kinds"]
    assert "results" in always["source_types"]


# --- matching an issue's words to topics --------------------------------------------------------------------------


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_a_trigger_selects_its_topic_whatever_the_case_or_spacing(library: packs.PackLibrary, combo: Combo) -> None:
    pack = merged(library, combo)
    for topic in pack.focus_topics():
        trigger = str(topic["triggers"][0])
        loud = "   ".join(trigger.upper().split(" "))
        found = pack.focus_topics_for(f"Whether the {loud}, as recorded, was missed.")
        assert topic["key"] in [t["key"] for t in found], trigger


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_a_trigger_inside_a_longer_word_does_not_select(library: packs.PackLibrary, combo: Combo) -> None:
    pack = merged(library, combo)
    topic = pack.focus_topics()[0]
    trigger = str(topic["triggers"][0])
    found = pack.focus_topics_for(f"nothing about {trigger}zq here")
    assert topic["key"] not in [t["key"] for t in found]
    assert pack.focus_topics_for("qqq xyzzy") == []
    assert pack.focus_topics_for("") == []


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_matching_keeps_pack_order_and_lists_each_topic_once(library: packs.PackLibrary, combo: Combo) -> None:
    pack = merged(library, combo)
    topics = pack.focus_topics()
    text = " and ".join(str(t["triggers"][0]) for t in reversed(topics)) + " " + str(topics[0]["triggers"][0])
    found = [t["key"] for t in pack.focus_topics_for(text)]
    assert len(found) == len(set(found))
    assert found == [t["key"] for t in topics if t["key"] in found]
    assert set(found) >= {t["key"] for t in topics}


def test_the_pure_matcher_works_on_any_topic_list() -> None:
    topics = [{"key": "a", "triggers": ["red  door"]}, {"key": "b", "triggers": ["blue"]}]
    assert [t["key"] for t in packs.match_focus_topics(topics, "The RED-door was blue")] == ["a", "b"]
    assert packs.match_focus_topics(topics, "reddoor") == []


def test_a_word_group_selects_only_when_all_its_words_are_there_in_any_order() -> None:
    topics = [{"key": "a", "triggers": ["zzz"], "trigger_groups": [["red", "door"], ["old", "blue", "gate"]]}]
    assert [t["key"] for t in packs.match_focus_topics(topics, "The DOOR, which was red")] == ["a"]
    assert [t["key"] for t in packs.match_focus_topics(topics, "blue-painted gate, very old")] == ["a"]
    for text in ("the red window", "a door", "reddish door", "old blue fence", ""):
        assert packs.match_focus_topics(topics, text) == [], text


# --- the launch content -------------------------------------------------------------------------------------------


def test_the_launch_pack_has_about_twenty_five_topics_with_real_terms(library: packs.PackLibrary) -> None:
    pack = merged(library, LAUNCH)
    topics = {t["key"]: t for t in pack.focus_topics()}
    assert 20 <= len(topics) <= 40
    assert {
        "opiate_dependence",
        "ischaemic_heart_disease",
        "endometriosis",
        "sepsis",
        "cauda_equina",
        "diabetes",
        "pulmonary_embolism",
        "stroke_tia",
        "meningitis",
        "ectopic_pregnancy",
        "anticoagulation_monitoring",
        "safeguarding",
        "suicide_risk",
    } <= set(topics)
    opiates = {w.lower() for w in topics["opiate_dependence"]["terms"]}
    assert {"codeine", "co-codamol", "dihydrocodeine", "tramadol", "morphine", "oxycodone", "fentanyl"} <= opiates
    assert {"buprenorphine", "methadone"} <= opiates
    assert {"mst", "ivdu"} <= {w.lower() for w in topics["opiate_dependence"]["abbreviations"]}
    heart = {w.lower() for w in topics["ischaemic_heart_disease"]["terms"]}
    assert {"cholesterol", "angina", "family history", "statin"} <= heart
    assert "qrisk" in {w.lower() for w in topics["ischaemic_heart_disease"]["abbreviations"]}
    assert "dysmenorrhoea" in {w.lower() for w in topics["endometriosis"]["terms"]}


def test_an_opiate_issue_selects_the_opiate_topic_at_launch(library: packs.PackLibrary) -> None:
    found = merged(library, LAUNCH).focus_topics_for("Whether the practice failed to address opiate dependence.")
    assert "opiate_dependence" in [t["key"] for t in found]


# --- refused files ------------------------------------------------------------------------------------------------


@pytest.fixture
def tree(tmp_path: Path) -> tuple[Path, Path]:
    return copy_packs(tmp_path)


def topics_file(fixtures: Path) -> Path:
    return fixtures / "specialty/zz-specialty/focus_topics.yaml"


GOOD_TOPIC = "  - {key: zz_t, label: zz.focus.t, triggers: [tword], terms: [tterm], fact_kinds: [session]}\n"
GOOD_TAIL = (
    "always_show: {entry_kinds: [zz_session], source_types: [clinic_notes], days_around_index: 3}\n"
    "unreadable: {min_ocr_confidence: 0.5}\n"
)


def load_fixture(fixtures: Path) -> None:
    packs.load_library(fixtures).combine(*FIXTURE.codes)


def test_a_good_replacement_file_loads(tree: tuple[Path, Path]) -> None:
    _, fixtures = tree
    write(topics_file(fixtures), "topics:\n" + GOOD_TOPIC + GOOD_TAIL)
    pack = packs.load_library(fixtures).combine(*FIXTURE.codes)
    assert [t["key"] for t in pack.focus_topics()] == ["zz_t"]
    assert pack.focus_topics()[0]["abbreviations"] == []


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("topics:\n" + GOOD_TOPIC.replace("[session]", "[nope_kind]") + GOOD_TAIL, "nope_kind"),
        ("topics:\n" + GOOD_TOPIC + GOOD_TAIL.replace("zz_session", "nope_entry"), "nope_entry"),
        ("topics:\n" + GOOD_TOPIC + GOOD_TAIL.replace("clinic_notes", "nope_source"), "nope_source"),
        ("topics:\n" + GOOD_TOPIC * 2 + GOOD_TAIL, "zz_t"),  # a key twice
        ("topics:\n  - {key: zz_t, label: zz.focus.t, terms: [x]}\n" + GOOD_TAIL, "triggers"),
        ("topics:\n" + GOOD_TOPIC.replace("zz.focus.t", "Plain Words") + GOOD_TAIL, "focus_topics.yaml"),
        ("topics:\n" + GOOD_TOPIC + GOOD_TAIL.replace("0.5", "1.5"), "focus_topics.yaml"),
        ("topics:\n" + GOOD_TOPIC + GOOD_TAIL.replace("days_around_index: 3", "days_around_index: -1"), "focus"),
    ],
)
def test_a_file_that_does_not_fit_is_refused(tree: tuple[Path, Path], text: str, match: str) -> None:
    _, fixtures = tree
    write(topics_file(fixtures), text)
    with pytest.raises(packs.PackError, match=match):
        load_fixture(fixtures)


def test_a_pack_without_the_file_has_no_topics(tree: tuple[Path, Path]) -> None:
    _, fixtures = tree
    topics_file(fixtures).unlink()
    pack = packs.load_library(fixtures).combine(*FIXTURE.codes)
    assert pack.focus_topics() == []
    assert pack.focus_always_show() == {"entry_kinds": [], "source_types": [], "days_around_index": 0}
    assert pack.focus_unreadable() == {"min_ocr_confidence": 0.0}
    assert pack.focus_topics_for("anything") == []


def test_the_schema_refuses_a_topic_without_words() -> None:
    schema = json.loads((LAUNCH_ROOT / "schema" / "focus_topics.schema.json").read_text())
    validator = jsonschema_rs.validator_for(schema)
    topic = {"key": "x", "label": "a.b", "triggers": [], "terms": ["t"]}
    assert not validator.is_valid({"topics": [topic], "always_show": {}, "unreadable": {"min_ocr_confidence": 0.5}})
