"""What the five searches of focused review read from the packs (decision 0048): word groups, guarded short forms,
questions for the meaning search, rules over results, drugs and appointments, cues, reason keys, codes and dated
guidance. Runs under the launch and the fixture packs; made-up values are read from the fixture files (rule 11)."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from app.core import packs
from app.core.focus_rules import ExactAbbreviation, TopicRules
from tests.support.packs import (
    BOTH,
    FIXTURE,
    FIXTURE_CODED,
    FIXTURE_ROOT,
    LAUNCH,
    LAUNCH_ROOT,
    Combo,
    copy_packs,
    write,
)

ALL = [*BOTH, FIXTURE_CODED]
TOPIC = "colorectal_cancer"
SENTENCE = "Failure to investigate rectal bleeding and anaemia"
REASON_KEY = re.compile(r"^[a-z][a-z0-9_]{0,59}$")


@pytest.fixture(scope="module")
def library() -> packs.PackLibrary:
    return packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT)


@pytest.fixture(scope="module")
def launch(library: packs.PackLibrary) -> packs.MergedPack:
    return library.combine(*LAUNCH.codes)


@pytest.fixture(scope="module")
def coded(library: packs.PackLibrary) -> packs.MergedPack:
    return library.combine(*FIXTURE_CODED.codes)


def hits(rules: TopicRules, text: str) -> list[tuple[int, int]]:
    return [span for a in rules.exact_abbreviations for span in a.spans(text.split())]


# --- the issue's words select the topic ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        SENTENCE,
        "whether the bleeding was rectal in origin",
        "blood seen in the stools was not acted on",
        "a change of bowel habit",
        "delay in diagnosing bowel cancer",
    ],
)
def test_the_issues_words_select_the_topic(launch: packs.MergedPack, text: str) -> None:
    assert TOPIC in [t["key"] for t in launch.focus_topics_for(text)]


def test_an_unrelated_issue_does_not_select_the_topic(launch: packs.MergedPack) -> None:
    for text in ("Whether sepsis was missed", "bleeding after a tooth was taken out", "a change of address"):
        assert TOPIC not in [t["key"] for t in launch.focus_topics_for(text)], text


FEVER_ISSUE = (
    "It is alleged that on 9 December 2019 the Defendant failed to assess the Claimant, a 7 month old baby with a high"
    " fever, using the traffic light system, did not record heart rate or capillary refill, and failed to send him to"
    " hospital."
)
PAINKILLER_ISSUE = (
    "The Claimant alleges that from June 2017 to May 2018 the Defendant prescribed increasing doses of opioid"
    " painkillers for low back pain without review, did not warn her about addiction, and did not act on signs that she"
    " had become dependent."
)


@pytest.mark.parametrize(
    ("text", "topic"),
    [
        (FEVER_ISSUE, "child_fever_illness"),
        ("whether the child should have been seen the same day for her fever", "child_fever_illness"),
        ("a toddler sent home with a high temperature", "child_fever_illness"),
        (PAINKILLER_ISSUE, "opiate_dependence"),
        ("she became addicted to the painkillers he prescribed", "opiate_dependence"),
        ("back pain with numbness and loss of bladder control", "cauda_equina"),
        ("the cause of his worsening back pain was not looked for", "cauda_equina"),
        ("the red flags of back pain were not asked about", "cauda_equina"),
    ],
)
def test_an_issue_selects_its_own_topic_and_no_other(launch: packs.MergedPack, text: str, topic: str) -> None:
    assert [t["key"] for t in launch.focus_topics_for(text)] == [topic]


def test_a_passing_mention_does_not_select_a_topic(launch: packs.MergedPack) -> None:
    for text in ("fever in a man of 58", "a baby not weighed at the clinic", "tablets given for back pain"):
        assert launch.focus_topics_for(text) == [], text


@pytest.mark.parametrize("combo", ALL, ids=lambda c: c.specialty)
def test_every_word_group_selects_its_topic_backwards(library: packs.PackLibrary, combo: Combo) -> None:
    pack = library.combine(*combo.codes)
    groups = [(t["key"], g) for t in pack.focus_topics() for g in t["trigger_groups"]]
    assert groups
    for key, group in groups:
        assert key in [t["key"] for t in pack.focus_topics_for(" zq ".join(reversed(group)))], group


# --- short forms that look like ordinary words --------------------------------------------------------------------

LOOKALIKES = [
    "Fit note issued for two weeks",
    "FIT NOTE ISSUED",
    "FIT notes sent",
    "looks fit and well",
    "FIT AND WELL",
    "keeps fit by swimming",
    "KEEPS FIT",
    "fit-note printed",
    "FIT for work from Monday",
    "outfit and fitness",
]


@pytest.mark.parametrize("text", LOOKALIKES)
def test_a_lookalike_is_not_the_test_nor_a_seizure(launch: packs.MergedPack, text: str) -> None:
    assert hits(launch.focus_topic_rules(TOPIC), text) == []
    assert hits(launch.focus_topic_rules("cancer_referral"), text) == []
    assert hits(launch.focus_topic_rules("epilepsy_seizure"), text) == []


@pytest.mark.parametrize(
    ("text", "span"),
    [
        ("FIT requested today", (0, 0)),
        ("sent for (FIT), await", (2, 2)),
        ("Requested FIT. Note sent to lab", (1, 1)),
        ("FIT for occult blood", (0, 0)),
    ],
)
def test_the_short_form_itself_is_found_where_it_is_printed(
    launch: packs.MergedPack, text: str, span: tuple[int, int]
) -> None:
    for key in (TOPIC, "cancer_referral"):
        assert span in hits(launch.focus_topic_rules(key), text), key


def test_a_seizure_is_still_found(launch: packs.MergedPack) -> None:
    rules = launch.focus_topic_rules("epilepsy_seizure")
    assert hits(rules, "witnessed fit at school") == [(1, 1)]
    assert hits(rules, "FIT test sent") == []


def test_no_topic_searches_for_a_guarded_word_without_its_guard(launch: packs.MergedPack) -> None:
    for topic in launch.focus_topics():
        guarded = {a.text.lower() for a in launch.focus_topic_rules(topic["key"]).exact_abbreviations}
        plain = {w.lower() for w in [*topic["terms"], *topic["abbreviations"]]}
        assert not guarded & plain, topic["key"]
        assert "fit" not in plain, topic["key"]


def test_the_finder_matches_whole_words_with_case_and_guards() -> None:
    short = ExactAbbreviation("ZQ-1", not_followed_by=("red door",), not_preceded_by=("old",))
    assert short.spans("ZQ-1 then ZQ 1".split()) == [(0, 0), (2, 3)]
    assert short.spans("zq-1".split()) == []
    assert ExactAbbreviation("ZQ-1", match_case=False).spans(["zq-1,"]) == [(0, 0)]
    assert short.spans("ZQ-1 Red Door".split()) == []
    assert short.spans("ZQ-1 red gate".split()) == [(0, 0)]
    assert short.spans("ZQ-1. Red door".split()) == [(0, 0)], "a full stop ends the phrase"
    assert short.spans("OLD ZQ-1".split()) == []
    assert short.spans("old. ZQ-1".split()) == [(1, 1)]
    assert short.spans([]) == []


# --- questions, rules, cues and reasons ---------------------------------------------------------------------------


@pytest.mark.parametrize("combo", ALL, ids=lambda c: c.specialty)
def test_every_topic_has_typed_rules_and_every_reason_is_on_the_closed_list(
    library: packs.PackLibrary, combo: Combo
) -> None:
    pack = library.combine(*combo.codes)
    reasons = [r.key for r in pack.focus_raise_reasons()]
    assert reasons and len(reasons) == len(set(reasons))
    assert all(REASON_KEY.match(r) for r in reasons)
    used = set()
    for topic in pack.focus_topics():
        rules = pack.focus_topic_rules(topic["key"])
        assert rules.topic == topic["key"]
        used |= {r.reason for r in rules.result_rules}
        used |= {r.reason for r in rules.drug_rules}
        used |= {r.reason for r in rules.appointment_rules}
        assert all(q.text and q.top > 0 for q in rules.sub_queries)
    assert used and used <= set(reasons)


@pytest.mark.parametrize("combo", ALL, ids=lambda c: c.specialty)
def test_the_pack_says_which_facts_the_rules_read(library: packs.PackLibrary, combo: Combo) -> None:
    pack = library.combine(*combo.codes)
    facts = pack.focus_rule_facts()
    fields = {k["key"]: set(k["fields"]) for k in pack.fact_kinds()}
    assert facts.results and facts.drugs and facts.appointments
    assert {facts.results.test, facts.results.value} <= fields[facts.results.fact_kind]
    assert facts.drugs.name in fields[facts.drugs.fact_kind]
    for source in facts.appointments:
        assert set(source.fields) <= fields[source.fact_kind]


def test_the_new_topic_carries_every_kind_of_rule_and_awaits_sign_off(launch: packs.MergedPack) -> None:
    rules = launch.focus_topic_rules(TOPIC)
    assert rules.awaiting_sign_off
    assert rules.sub_queries and rules.appointment_rules
    results = {(test.lower(), outcome) for r in rules.result_rules for test in r.tests for outcome in r.outcomes}
    assert {("haemoglobin", "below_range"), ("ferritin", "below_range")} <= results
    assert any("positive" in r.words for r in rules.result_rules)
    assert any(name.startswith("ferrous") for r in rules.drug_rules for name in r.names)
    assert rules.mention_cues.negated.before and rules.mention_cues.within_words > 0


def test_a_topics_cues_are_added_to_the_packs(library: packs.PackLibrary) -> None:
    pack = library.combine(*FIXTURE.codes)
    raw = FIXTURE.raw("specialty", "focus_topics.yaml")
    base, topic = raw["mention_cues"], raw["topics"][0]
    cues = pack.focus_topic_rules(topic["key"]).mention_cues
    assert cues.negated.before == (*base["negated"]["before"], *topic["mention_cues"]["negated"]["before"])
    assert cues.family.before == tuple(base["family"]["before"])
    assert cues.stops == tuple(base["stops"])
    assert pack.focus_topic_rules(raw["topics"][2]["key"]).mention_cues.negated.before == tuple(
        base["negated"]["before"]
    )


def test_the_packs_own_cues_can_be_read_without_a_topic(library: packs.PackLibrary) -> None:
    """For the words the expert typed: they belong to no topic."""
    pack = library.combine(*FIXTURE.codes)
    base = FIXTURE.raw("specialty", "focus_topics.yaml")["mention_cues"]
    cues = pack.focus_mention_cues()
    assert cues.negated.before == tuple(base["negated"]["before"])
    assert (cues.stops, cues.within_words) == (tuple(base["stops"]), base["within_words"])


def test_a_topic_with_no_rules_gives_empty_ones_and_an_unknown_topic_is_an_error(
    library: packs.PackLibrary,
) -> None:
    pack = library.combine(*FIXTURE.codes)
    rules = pack.focus_topic_rules("zz_gamma_topic")
    assert (rules.exact_abbreviations, rules.sub_queries, rules.result_rules) == ((), (), ())
    assert (rules.drug_rules, rules.appointment_rules, rules.awaiting_sign_off) == ((), (), False)
    with pytest.raises(KeyError):
        pack.focus_topic_rules("no_such_topic")


# --- codes and dated guidance -------------------------------------------------------------------------------------


def test_the_launch_code_list_is_empty_until_its_licence_is_confirmed(launch: packs.MergedPack) -> None:
    assert launch.focus_code_systems()
    assert not any(s.licence_confirmed for s in launch.focus_code_systems())
    assert all(s.source for s in launch.focus_code_systems())
    assert launch.focus_codes(None) == ()
    assert launch.focus_has_code_list() is False
    assert launch.focus_guidance(None) == ()


def test_a_pack_without_the_file_has_no_codes(library: packs.PackLibrary) -> None:
    pack = library.combine(*FIXTURE.codes)
    assert pack.focus_code_systems() == () and pack.focus_codes(None) == ()
    assert pack.focus_has_code_list() is False and pack.focus_guidance(None) == ()


def raw_codes() -> dict[str, list[dict[str, str | None]]]:
    return dict(FIXTURE_CODED.raw("overlay", "focus_codes.yaml"))


@pytest.mark.parametrize("name", ["codes", "guidance"])
def test_codes_and_guidance_follow_the_entrys_date(coded: packs.MergedPack, name: str) -> None:
    key = "code" if name == "codes" else "key"
    read = coded.focus_codes if name == "codes" else coded.focus_guidance
    rows = raw_codes()[name]
    days = {date.fromisoformat(str(r[f])) for r in rows for f in ("valid_from", "valid_to") if r[f]}
    seen = set()
    for day in days:
        wanted = [r[key] for r in rows if str(r["valid_from"]) <= day.isoformat() <= str(r["valid_to"] or "9999-12-31")]
        assert [getattr(line, key) for line in read(day)] == wanted, day
        seen.add(tuple(wanted))
    assert len(seen) > 1, "the fixture has lines that come and go"
    assert read(date(1900, 1, 1)) == ()
    assert [getattr(line, key) for line in read(None)] == [r[key] for r in rows], "an undated entry gets every line"
    assert all(line.source for line in read(None))


def test_code_patterns_find_codes_and_not_dates_or_phone_numbers(coded: packs.MergedPack) -> None:
    assert coded.focus_has_code_list()
    systems = {s.key: s for s in coded.focus_code_systems()}
    for line in coded.focus_codes(None):
        assert systems[line.system].find(f"seen today ({line.code}) and sent home") == [line.code]
    for text in ("12/05/2019", "2019-05-12", "07700 900123", "07700900123", "020 7946 0000"):
        assert all(s.find(text) == [] for s in systems.values()), text


def test_the_launch_patterns_do_not_read_dates_or_phone_numbers_as_codes(launch: packs.MergedPack) -> None:
    for text in ("12/05/2019", "12.05.2019", "2019-05-12", "07700 900123", "07700900123", "020 7946 0000"):
        assert all(s.find(text) == [] for s in launch.focus_code_systems()), text


# --- refused files ------------------------------------------------------------------------------------------------


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    return copy_packs(tmp_path)[1]


CODES = "overlay/zz-test/zz-coded/focus_codes.yaml"
TOPICS = "specialty/zz-specialty/focus_topics.yaml"


@pytest.mark.parametrize(
    ("file", "old", "new", "match"),
    [
        (CODES, "confirmed: true", "confirmed: false", "licence"),
        (CODES, "topic: zz_alpha_topic", "topic: zz_nope", "zz_nope"),
        (CODES, "system: zz_codes", "system: zz_other", "zz_other"),
        (CODES, 'code: "ZQ-1001"', 'code: "1001"', "1001"),
        (CODES, 'valid_from: "2010-01-01"', 'valid_from: "2010-02-31"', "2010-02-31"),
        (CODES, 'valid_from: "2010-01-01"', 'valid_from: "2030-01-01"', "2030-01-01"),
        (CODES, "ZQ-\\d{4}", "ZQ-(\\d{4}", "regular expression"),
        (TOPICS, "reason: zz_low_measure", "reason: zz_unlisted", "zz_unlisted"),
        (TOPICS, "test: name", "test: zz_no_field", "zz_no_field"),
        (TOPICS, "[zzalpha, zzreview]", "[zzalpha]", "focus_topics.yaml"),
        (TOPICS, "top: 5", "top: 0", "focus_topics.yaml"),
    ],
)
def test_a_file_that_does_not_fit_is_refused(tree: Path, file: str, old: str, new: str, match: str) -> None:
    path = tree / file
    text = path.read_text()
    assert old in text, "the fixture file has the line this test breaks"
    write(path, text.replace(old, new, 1))
    with pytest.raises(packs.PackError, match=re.escape(match)):
        packs.load_library(tree)
