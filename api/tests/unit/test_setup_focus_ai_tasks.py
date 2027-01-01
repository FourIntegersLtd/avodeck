"""T-06b (issues in play) and T-06c (related words): the output schemas and the word rules (decision 0039).

T-06b returns only copied words, their word ids and a short label (rule 1); T-06c returns a short list of search
words and nothing else. Words from the model are cleaned by code before they are kept: a blank, a repeat, a word the
issue already has, a placeholder or an identifier is dropped. Pack words come from the pack file for the case
(rule 11), so the expected values below are read from it. Runs under the launch and the fixture packs.
"""

from __future__ import annotations

import jsonschema_rs
import pytest

from app.core import packs
from app.features.setup import ai_tasks, focus
from tests.support.packs import BOTH, FIXTURE_ROOT, LAUNCH_ROOT, Combo


@pytest.fixture(scope="module")
def library() -> packs.PackLibrary:
    return packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT)


def topics(combo: Combo) -> list[dict[str, object]]:
    return [t for t in combo.raw("specialty", "focus_topics.yaml")["topics"] if t.get("enabled", True)]


ISSUE = {
    "text_verbatim": "She alleges that the diagnosis was delayed.",
    "word_ids": ["p1w1", "p1w2"],
    "reason": "alleged",
}


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_t06b_returns_copied_words_ids_and_a_short_label_only(library: packs.PackLibrary, combo: Combo) -> None:
    task = ai_tasks.t06b(library.combine(*combo.codes))
    assert task.task_id == "T-06b" and task.prompt_version
    validator = jsonschema_rs.validator_for(dict(task.schema))
    assert validator.is_valid({"issues": [ISSUE]})
    assert validator.is_valid({"issues": []})
    assert not validator.is_valid({"issues": [{**ISSUE, "opinion": "this matters"}]})  # no extra prose field
    assert not validator.is_valid({"issues": [{**ISSUE, "reason": "x" * 81}]})  # a label, not a sentence
    assert not validator.is_valid({"issues": [{**ISSUE, "word_ids": []}]})  # words with no ids are refused
    assert not validator.is_valid({"issues": [{"text_verbatim": ISSUE["text_verbatim"], "word_ids": ["p1w1"]}]})
    assert not validator.is_valid({"issues": [ISSUE] * 21})


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_t06c_returns_a_short_list_of_words_and_nothing_else(library: packs.PackLibrary, combo: Combo) -> None:
    task = ai_tasks.t06c(library.combine(*combo.codes))
    assert task.task_id == "T-06c" and task.prompt_version
    validator = jsonschema_rs.validator_for(dict(task.schema))
    assert validator.is_valid({"terms": ["bowel symptoms", "weight loss"]})
    assert validator.is_valid({"terms": []})
    assert not validator.is_valid({"terms": ["x" * 61]})
    assert not validator.is_valid({"terms": ["a"] * 13})
    assert not validator.is_valid({"terms": [""]})
    assert not validator.is_valid({"terms": [{"term": "bowel symptoms", "reason": "a symptom"}]})
    assert not validator.is_valid({"terms": ["weight loss"], "reason": "why"})


def test_the_prompts_ask_for_no_opinion_and_no_prose() -> None:
    for name in ("t06b", "t06c"):
        _, body = ai_tasks.prompt(name)
        assert "opinion" in body.lower()  # each says plainly it never gives one


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_the_related_words_prompt_names_no_pack_wording_and_points_at_the_context(combo: Combo) -> None:
    """Rule 11: what the records are and what kinds of word they use are the pack's (`search_words`), never the
    template's."""
    _, body = ai_tasks.prompt("t06c")
    written = combo.raw("specialty", "focus_topics.yaml")["search_words"]
    for phrase in (written["records"], written["kinds"]):
        assert phrase.lower() not in body.lower()
    assert "search_words" in body
    for word in ("patient", "symptom", "treatment", "referral"):
        assert word not in body.lower()


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_pack_words_for_an_issue_come_from_the_topics_its_wording_triggers(
    library: packs.PackLibrary, combo: Combo
) -> None:
    pack = library.combine(*combo.codes)
    topic = topics(combo)[0]
    wording = f"Whether {topic['triggers'][0]} was dealt with in time."  # type: ignore[index]
    found = focus.pack_terms(pack, wording)
    assert found, "the first topic's own trigger must find its words"
    assert {key for key, _ in found} >= {topic["key"]}
    own = [term for key, term in found if key == topic["key"]]
    written = (t["text"] if isinstance(t, dict) else str(t) for t in topic["terms"])  # type: ignore[attr-defined]
    assert own == list(dict.fromkeys(written))
    assert focus.pack_terms(pack, "Nothing here matches any pack topic xyzzy.") == []


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_a_word_two_topics_share_is_listed_once(library: packs.PackLibrary, combo: Combo) -> None:
    pack = library.combine(*combo.codes)
    wording = " ".join(str(t["triggers"][0]) for t in topics(combo))  # type: ignore[index]
    lowered = [term.lower() for _, term in focus.pack_terms(pack, wording)]
    assert len(lowered) == len(set(lowered))


def test_words_from_the_model_are_cleaned_by_code() -> None:
    raw = [
        "  Bowel   symptoms ",
        "bowel symptoms",  # a repeat, whatever the case or spacing
        "",
        "   ",
        "Weight loss",  # the issue already has it
        "[NAME_1] clinic",  # a placeholder
        "Ashworth",  # an identifier
        "one two three four five six seven",  # a sentence, not a word
        "colonoscopy",
    ]
    kept = focus.clean_model_words(raw, have=["weight loss"], names=["Margaret Ashworth"])
    assert kept == ["Bowel symptoms", "colonoscopy"]


def test_cleaned_words_are_at_most_twelve() -> None:
    assert len(focus.clean_model_words([f"word{'x' * i}" for i in range(30)], have=[], names=[])) == 12
