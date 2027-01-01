"""Foundation: the miss profile (pipeline v4 package P0a): why a recorded run ends with fewer facts than
the expected file holds, and which of ADR 0049's escalation signals would have fired for each miss.

Everything here is made up. A page is words and answers built in the helpers below; the functions under
test are pure (`app.evals.miss_profile`), so no database and no model is involved.
"""

from __future__ import annotations

import collections
from pathlib import Path
from typing import Any

import pytest

from app.core.packs import REPO, load_library
from app.evals import miss_profile as mp
from app.evals import recorded_run
from tests.support.packs import FIXTURE

VALUE = "hb 120"


def words(*texts: str, conf: float = 0.95, struck: tuple[int, ...] = ()) -> list[dict[str, Any]]:
    return [{"id": f"w{i}", "text": t, "struck": i in struck, "conf": conf} for i, t in enumerate(texts, 1)]


def fact(ids: list[str], *, kind: str = "result", value: str = VALUE, status: str = "kept") -> dict[str, Any]:
    return {"kind": kind, "value": value, "word_ids": ids, "status": status}


def answer(*facts: dict[str, Any], origin: str = "first") -> dict[str, Any]:
    return {"origin": origin, "facts": list(facts)}


def page(
    w: list[dict[str, Any]] | None = None,
    answers: list[dict[str, Any]] | None = None,
    *,
    stood: int = 0,
    **over: Any,
) -> dict[str, Any]:
    base = {
        "words": w if w is not None else words("hb", "120", "seen", "today", "ok"),
        "answers": answers if answers is not None else [answer(fact(["w1", "w2"]))],
        "stood": stood,
        "copy": False,
        "reason": None,
        "unreadable": False,
        "handwriting": False,
    }
    return {**base, **over}


def run_of(stored: list[dict[str, Any]], **pages: dict[str, Any]) -> dict[str, Any]:
    return {
        "pages": 900,
        "facts": [{"page": 1, "lane": None, **s} for s in stored],
        "detail": {k.removeprefix("p"): v for k, v in pages.items()},
    }


def wanted(n: int = 1, *, kind: str = "result", value: str = VALUE, page_no: int = 1) -> list[dict[str, Any]]:
    return [{"page": page_no, "kind": kind, "value": value, "quote": value, "fields": {}} for _ in range(n)]


STORED = {"kind": "result", "value": VALUE}

CASES = {
    mp.ABSENT: (run_of([], p1=page(answers=[answer()])), wanted()),
    mp.REJECTED: (run_of([], p1=page(answers=[answer(fact(["w1", "w2"], status="refused"))])), wanted()),
    mp.STRUCK: (run_of([], p1=page(answers=[answer(fact(["w1", "w2"], status="struck"))])), wanted()),
    mp.REPLACED: (
        run_of(
            [],
            p1=page(answers=[answer(fact(["w1", "w2"])), answer(origin="retry")], stood=1),
        ),
        wanted(),
    ),
    mp.COVERAGE_RETRY: (
        run_of(
            [],
            p1=page(answers=[answer(fact(["w1", "w2"])), answer(origin="coverage")], stood=1),
        ),
        wanted(),
    ),
    mp.COPY: (run_of([], p1=page(copy=True)), wanted()),
    mp.MERGED: (
        run_of(
            [STORED],
            p1=page(answers=[answer(fact(["w1", "w2"]), fact(["w1", "w2"]))]),
        ),
        wanted(2),
    ),
    mp.NOT_MATCHED: (run_of([{"kind": "result", "value": "hb 12"}], p1=page()), wanted()),
    mp.OTHER: (run_of([], p1=page()), wanted()),
}


@pytest.mark.parametrize("cause", sorted(CASES))
def test_each_cause_is_assigned_from_a_made_up_example(cause: str) -> None:
    run, truth = CASES[cause]
    misses = mp.classify(run, truth)
    assert [m.cause for m in misses] == [cause]


def test_every_miss_has_exactly_one_cause_and_the_causes_add_up() -> None:
    assert set(CASES) == set(mp.CAUSES)  # a cause with no example above would go untested
    stored: list[dict[str, Any]] = []
    pages: dict[str, Any] = {}
    truth: list[dict[str, Any]] = []
    for n, (_cause, (run, one)) in enumerate(sorted(CASES.items()), start=1):
        pages[f"p{n}"] = run["detail"]["1"]
        stored += [{**s, "page": n} for s in run["facts"]]
        truth += [{**t, "page": n} for t in one]
    whole = {"pages": 900, "facts": stored, "detail": {k.removeprefix("p"): v for k, v in pages.items()}}
    misses = mp.classify(whole, truth)
    assert len(misses) == len(truth) - sum(1 for s in stored if s["value"] == VALUE)
    assert all(m.cause in mp.CAUSES for m in misses)
    counts = mp.count_by_cause(misses)
    assert sum(counts.values()) == len(misses)
    assert set(counts) == set(mp.CAUSES)  # a cause nobody hit is reported as 0 (only on a recording that can show it)


def test_a_fact_found_by_the_score_is_not_a_miss() -> None:
    assert mp.classify(run_of([STORED], p1=page()), wanted()) == []


# --- signals ----------------------------------------------------------------------------------------

RULES = mp.Rules(row_kinds=frozenset({"result"}), low_confidence=0.6, max_rejected_share=0.2)


def fires(run: dict[str, Any], signal: str, rules: mp.Rules = RULES) -> bool | None:
    return mp.signals_for(run, wanted()[0], rules)[signal]


def one(**over: Any) -> dict[str, Any]:
    return run_of([], p1=page(**over))


def test_each_signal_fires_and_stays_quiet() -> None:
    assert set(mp.SIGNALS) == {
        "provenance_rejection",
        "coverage_below_floor",
        "refusal_on_fact_region",
        "words_cited_by_nothing",
        "words_cited_by_wrong_fact",
        "filled_row_without_fact",
        "narrative_candidate",
        "high_stakes_visible",
        "handwriting_or_low_confidence",
    }
    refused_elsewhere = answer(fact(["w1", "w2"]), fact(["w5"], kind="task", value="ok", status="refused"))
    assert fires(one(answers=[refused_elsewhere]), "provenance_rejection") is True
    assert fires(one(), "provenance_rejection") is False
    # at the share limit, not above it
    five = answer(*[fact(["w1", "w2"]) for _ in range(4)], fact(["w5"], value="ok", status="refused"))
    assert fires(one(answers=[five]), "provenance_rejection") is False

    assert fires(one(reason="low_coverage"), "coverage_below_floor") is True
    assert fires(one(reason="no_facts"), "coverage_below_floor") is True
    assert fires(one(), "coverage_below_floor") is False

    on_region = answer(fact(["w1"], status="refused"))
    assert fires(one(answers=[on_region]), "refusal_on_fact_region") is True
    assert fires(one(answers=[refused_elsewhere]), "refusal_on_fact_region") is False

    nothing = answer(fact(["w5"], kind="task", value="ok"))
    assert fires(one(answers=[nothing]), "words_cited_by_nothing") is True
    assert fires(one(), "words_cited_by_nothing") is False

    wrong = answer(fact(["w1"], kind="task", value="hb"))
    assert fires(one(answers=[wrong]), "words_cited_by_wrong_fact") is True
    assert fires(one(), "words_cited_by_wrong_fact") is False
    assert fires(one(answers=[nothing]), "words_cited_by_wrong_fact") is False

    assert fires(one(answers=[nothing]), "filled_row_without_fact") is True
    assert fires(one(), "filled_row_without_fact") is False
    assert fires(one(answers=[nothing]), "filled_row_without_fact", mp.Rules(row_kinds=frozenset({"task"}))) is False

    assert fires(one(), "narrative_candidate", mp.Rules(narrative_words=frozenset({"hb"}))) is True
    assert fires(one(), "narrative_candidate", mp.Rules(narrative_words=frozenset({"zzz"}))) is False

    assert fires(one(), "high_stakes_visible", mp.Rules(high_stakes_words=frozenset({"120"}))) is True
    assert fires(one(), "high_stakes_visible", mp.Rules(high_stakes_words=frozenset({"zzz"}))) is False

    assert fires(one(w=words("hb", "120", conf=0.3)), "handwriting_or_low_confidence") is True
    assert fires(one(handwriting=True), "handwriting_or_low_confidence") is True
    assert fires(one(unreadable=True), "handwriting_or_low_confidence") is True
    assert fires(one(), "handwriting_or_low_confidence") is False


def test_a_signal_needing_pack_data_that_is_missing_is_not_computable_not_false() -> None:
    bare = mp.Rules()
    for signal in ("filled_row_without_fact", "narrative_candidate", "high_stakes_visible"):
        assert fires(one(), signal, bare) is None
    assert mp.not_computable(bare) == ["filled_row_without_fact", "narrative_candidate", "high_stakes_visible"]


# --- router observability -----------------------------------------------------------------------------


def test_router_observability_leaves_out_annotation_errors() -> None:
    # page 1: a miss whose words are cited by nothing (a signal fires); page 2: a miss with no signal;
    # page 3: a miss whose words are not on the page at all (an annotation error, left out).
    nothing = answer(fact(["w5"], kind="task", value="ok"))
    run = {
        "pages": 900,
        "facts": [{"page": 2, **STORED, "lane": None}],
        "detail": {
            "1": page(answers=[nothing]),
            "2": page(),
            "3": page(w=words("aa", "bb")),
        },
    }
    truth = wanted(page_no=1) + wanted(2, page_no=2) + wanted(page_no=3)
    errors = mp.annotation_errors(run, truth)
    assert [(e.page, e.reason) for e in errors] == [(3, "not_on_page")]
    obs = mp.observability(run, truth, RULES)
    assert obs["misses"] == 3 and obs["left_out"] == 1 and obs["counted"] == 2
    assert obs["fired"] == 1 and obs["share"] == 0.5
    assert obs["by_kind"]["result"] == {"counted": 2, "fired": 1}


def test_a_fact_crossed_out_on_the_page_is_an_annotation_error() -> None:
    run = run_of([], p1=page(w=words("hb", "120", "ok", struck=(1, 2))))
    assert [e.reason for e in mp.annotation_errors(run, wanted())] == ["only_struck_words"]


# --- the other per-miss questions, lane 0, the report ----------------------------------------------


def test_fact_like_token_and_cluster_siblings() -> None:
    twin = words("hb", "120", "seen", "today", "ok")
    run = run_of([], p1=page(), p2=page(w=twin), p3=page(w=words("zz", "qq")))
    assert mp.fact_like_token(run, wanted()[0], RULES) is True
    assert mp.fact_like_token(run, {**wanted()[0], "value": "nowhere", "quote": "nowhere"}, RULES) is False
    assert mp.cluster_pages(run) == {1, 2}


def test_lane_zero_share_counts_blank_and_short_pages_and_the_short_ones_that_hold_facts() -> None:
    run = run_of([], p1=page(w=[]), p2=page(w=words("a", "b")), p3=page(w=words(*["x"] * 60)))
    share = mp.lane_zero(run, wanted(page_no=2), short_below=40)
    assert share == {"pages": 3, "blank": 1, "short": 1, "lane0": 2, "short_with_expected_facts": 1}


def test_the_report_holds_no_page_text_or_values() -> None:
    secret = "zebravalue"
    w = words(secret, "7391", "seen", "today", "ok")
    truth = [
        {"page": 1, "kind": "result", "value": f"{secret} 7391", "quote": f"{secret} 7391", "fields": {"x": secret}}
    ]
    run = run_of(
        [],
        p1=page(w=w, answers=[answer(fact(["w1", "w2"], value=f"{secret} 7391", status="refused"))]),
    )
    profile = mp.build(run, truth, RULES)
    text = mp.render(profile, code_lines=lambda cause: f"api/app/x.py:{len(cause)}", commands=["make x"])
    assert secret not in text.lower() and "7391" not in text
    for needle in ("recordings cannot show", "not measurable on recordings", "Router observability"):
        assert needle in text
    for cause in mp.CAUSES:
        assert cause.replace("_", " ") in text or mp.LABELS[cause] in text


# --- repeats, what the recordings cannot show, and words not located --------------------------------

TWICE = ("hb", "120", "seen", "hb", "120")


def test_a_missed_repeat_is_tested_against_its_own_occurrence() -> None:
    # printed twice, listed twice citing the first, stored once: the second printing is cited by nothing
    merged = answer(fact(["w1", "w2"]), fact(["w1", "w2"]))
    run = run_of([STORED], p1=page(w=words(*TWICE), answers=[merged]))
    profile = mp.build(run, wanted(2), RULES)
    assert profile["by_cause"][mp.MERGED] == 1
    for signal in ("words_cited_by_nothing", "filled_row_without_fact"):
        assert profile["signal_cause"][mp.MERGED][signal] == {"fires": 1}
    # only the second printing cited: the miss is the first
    run = run_of([STORED], p1=page(w=words(*TWICE), answers=[answer(fact(["w4", "w5"]))]))
    assert mp.build(run, wanted(2), RULES)["observability"]["fired"] == 1


def test_merged_is_said_only_when_the_cited_words_match() -> None:
    apart = answer(fact(["w1", "w2"]), fact(["w4", "w5"]))
    run = run_of([STORED], p1=page(w=words(*TWICE), answers=[apart]))
    assert [m.cause for m in mp.classify(run, wanted(2))] == [mp.OTHER]


def test_a_refused_fact_is_matched_by_kind_and_cited_words_not_by_value() -> None:
    wrong_value = answer(fact(["w1", "w2"], value="hb 999", status="refused"))
    assert [m.cause for m in mp.classify(one(answers=[wrong_value]), wanted())] == [mp.REJECTED]
    other_kind = answer(fact(["w1", "w2"], kind="task", value="hb 999", status="refused"))
    assert [m.cause for m in mp.classify(one(answers=[other_kind]), wanted())] == [mp.ABSENT]
    elsewhere = answer(fact(["w5"], value="hb 999", status="refused"))
    assert [m.cause for m in mp.classify(one(answers=[elsewhere]), wanted())] == [mp.ABSENT]
    wrong_words = answer(fact(["w5"], status="refused"))  # the right value citing the wrong words
    assert [m.cause for m in mp.classify(one(answers=[wrong_words]), wanted())] == [mp.REJECTED]


def test_the_coverage_signal_is_left_out_of_the_figure_for_a_recorded_run() -> None:
    run = one(reason="low_coverage")  # its only signal
    assert mp.observability(run, wanted(), RULES)["fired"] == 0
    text = mp.render(mp.build(run, wanted(), RULES), code_lines=str, commands=[])
    row = next(line for line in text.splitlines() if line.startswith(f"| {mp.SIGNAL_LABELS['coverage_below_floor']}"))
    assert "not measurable" in row
    live = {**run, "recorded": False}
    assert mp.observability(live, wanted(), RULES)["fired"] == 1
    text = mp.render(mp.build(live, wanted(), RULES), code_lines=str, commands=[])
    assert "not measurable on recordings" not in text and "recordings cannot show" not in text


def test_words_not_found_as_one_run_are_told_apart_and_counted_both_ways() -> None:
    run = run_of([], p1=page(w=words("120", "x", "hb"), answers=[answer()], handwriting=True), p2=page())
    truth = wanted() + [{"page": 2, "kind": "task", "value": "ok", "quote": "ok", "fields": {}}]
    assert [e.reason for e in mp.annotation_errors(run, truth)] == ["words_present_not_one_run"]
    profile = mp.build(run, truth, RULES)
    assert profile["observability"]["counted"] == 1
    assert profile["observability_with_unlocated"]["counted"] == 2
    assert profile["observability_with_unlocated"]["fired"] >= 1  # the handwriting page
    assert profile["unlocated_on_handwriting_pages"] == 1
    assert set(profile["observability"]["by_kind"]) == {"result", "task"}
    assert profile["observability"]["by_kind"]["result"] == {"counted": 0, "fired": 0}


def test_the_pack_gives_the_words_that_make_a_token_fact_like() -> None:
    rules = mp.rules_from_pack(load_library(FIXTURE.root).combine(*FIXTURE.codes))
    assert "alphaterm" in rules.vocabulary
    run = one(w=words("Alphaterm:", "noted"))
    assert mp.fact_like_token(run, {**wanted()[0], "value": "alphaterm noted", "quote": ""}, rules) is True


def test_the_lane_zero_section_leads_with_the_pages_safe_to_skip() -> None:
    run = run_of([], p1=page(w=[]), p2=page(w=words("a", "b")))
    text = mp.render(mp.build(run, wanted(page_no=2), RULES), code_lines=str, commands=[])
    section = text.split("## Lane 0 share")[1].split("##")[0].strip().splitlines()
    assert section[0].startswith("Pages safe to skip: at most 1 of 2")


def test_the_report_states_no_conclusion_the_counts_do_not_give() -> None:
    differs = [answer(fact(["w1", "w2"])), answer(origin="coverage")]
    run = one(answers=differs)
    notes = mp.notes_for(run, wanted())
    text = mp.render(mp.build(run, wanted(), RULES), code_lines=str, commands=[], notes=notes)
    for claim in ("3,499", "773", "near-universal", "changed nothing", "would not lose"):
        assert claim not in text
    assert "0 of them" in notes[0] and len(notes) == 1  # no repeated listing, so nothing said about them
    repeats = one(answers=[answer(fact(["w1", "w2"]), fact(["w1", "w2"]), fact(["w1", "w2"]))])
    assert mp.notes_for(repeats, wanted())[1].startswith("2 ")


def test_each_cause_with_a_place_in_the_code_is_found_there() -> None:
    for cause in mp.CODE_ANCHORS:
        path, _, line = mp.code_location(cause, REPO).rpartition(":")
        assert path == mp.CODE_ANCHORS[cause][0] and line.isdigit()
    assert mp.code_location(mp.OTHER, REPO).startswith("none")


# --- the recorded run -------------------------------------------------------------------------------

TEXTS = {"w1": "hb", "w2": "120", "w3": "gone"}


def raw(*facts: tuple[str, list[str]]) -> dict[str, Any]:
    return {"facts": [{"kind": "result", "value": v, "word_ids": ids} for v, ids in facts]}


def test_each_fact_of_an_answer_is_kept_refused_or_struck() -> None:
    found = recorded_run.fact_statuses(
        raw(("hb 120", ["w1", "w2"]), ("hb 999", ["w1", "w2"]), ("gone", ["w3"])), TEXTS, {"w3"}
    )
    assert [f["status"] for f in found] == ["kept", "refused", "struck"]


def test_a_later_answer_is_a_retry_after_a_refusal_and_a_coverage_ask_otherwise() -> None:
    good, bad = raw(("hb 120", ["w1", "w2"])), raw(("hb 999", ["w1", "w2"]))
    assert [a["origin"] for a in recorded_run.answers_of([good, good], TEXTS, set())] == ["first", "coverage"]
    assert [a["origin"] for a in recorded_run.answers_of([bad, good], TEXTS, set())] == ["first", "retry"]


def test_the_answer_that_stood_is_chosen_as_the_live_check_chooses_it() -> None:
    good, bad = raw(("hb 120", ["w1", "w2"])), raw(("hb 999", ["w1", "w2"]))
    none_stored: collections.Counter[tuple[str, str]] = collections.Counter()
    assert recorded_run.stood_of([bad, raw()], TEXTS, set(), none_stored) == 1  # fewer refused
    assert recorded_run.stood_of([good, good], TEXTS, set(), none_stored) == 0  # a tie keeps the first
    assert recorded_run.stood_of([raw(), good], TEXTS, set(), collections.Counter({("result", "hb 120"): 1})) == 1
    assert recorded_run.stood_of([], TEXTS, set(), none_stored) == 0


@pytest.mark.parametrize(
    "dsn",
    [
        "postgresql://u:p@db.example.com:57322/postgres",
        "postgresql://u:p@127.0.0.1:55322/postgres",
        "postgresql://u:p@127.0.0.1:56322/postgres",
        "postgresql://u:p@127.0.0.1/postgres",
    ],
)
def test_the_run_refuses_any_database_but_the_local_scratch_one(dsn: str) -> None:
    with pytest.raises(SystemExit):
        recorded_run.check_dsn(dsn)


def test_the_run_takes_the_local_scratch_database() -> None:
    recorded_run.check_dsn("postgresql://u:p@127.0.0.1:57322/postgres")


def test_the_run_file_is_never_written_inside_the_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    async def record(out: Path) -> dict[str, Any]:
        raise AssertionError("the run started")

    monkeypatch.setattr(recorded_run, "record", record)
    with pytest.raises(SystemExit, match="outside the repository"):
        recorded_run.main(["--out", str(REPO / "evals" / "run.json")])


# --- repeats are counted one listing per printing ---------------------------------------------------

FIRST = fact(["w1", "w2"])
REPEATS = {
    mp.ABSENT: ((), [answer(FIRST)], 0),
    mp.REJECTED: ((), [answer(FIRST, fact(["w4", "w5"], status="refused"))], 0),
    mp.STRUCK: ((4, 5), [answer(FIRST, fact(["w4", "w5"], status="struck"))], 0),
    mp.COVERAGE_RETRY: ((), [answer(FIRST, fact(["w4", "w5"])), answer(FIRST, origin="coverage")], 1),
}


@pytest.mark.parametrize("cause", sorted(REPEATS))
def test_a_missed_repeat_takes_its_cause_from_its_own_printing(cause: str) -> None:
    struck, answers, stood = REPEATS[cause]
    run = run_of([STORED], p1=page(w=words(*TWICE, struck=struck), answers=answers, stood=stood))
    assert [m.cause for m in mp.classify(run, wanted(2))] == [cause]


# --- observability is not a pass of the gate --------------------------------------------------------


def test_observability_is_also_counted_without_the_merged_misses() -> None:
    merged = answer(fact(["w1", "w2"]), fact(["w1", "w2"]))
    run = run_of([STORED], p1=page(w=words(*TWICE), answers=[merged]))
    profile = mp.build(run, wanted(2), RULES)
    assert profile["observability"]["counted"] == 1
    assert profile["observability_without_merged"]["counted"] == 0


def test_each_signal_has_a_page_base_rate_where_a_router_could_see_it() -> None:
    run = run_of([STORED], p1=page(), p2=page(w=words("hb", "120"), answers=[answer(fact(["w1", "w2"]))]))
    rates = mp.build(run, wanted(), RULES)["signal_pages"]
    assert set(rates) == set(mp.SIGNALS)
    assert rates["words_cited_by_nothing"] == 1  # page 1 has words no fact cites, page 2 has none
    assert rates["words_cited_by_wrong_fact"] is None  # only the evaluator knows which fact is wrong


def test_the_report_does_not_read_as_a_pass_of_the_gate() -> None:
    merged = answer(fact(["w1", "w2"]), fact(["w1", "w2"]))
    run = {**run_of([STORED], p1=page(w=words(*TWICE), answers=[merged])), "recorded": True}
    text = mp.render(mp.build(run, wanted(2), RULES), code_lines=lambda c: c, commands=[])
    assert "not a pass of the gate" in text
    assert "without the merged" in text
    assert "only the evaluator" in text
    assert "how the recordings are written" in text
    assert "measures losses in our own pipeline" not in text


def test_each_stored_fact_in_the_run_file_carries_its_lane() -> None:
    stored = [{"bundle_page_no": 3, "kind": "result", "value": VALUE}]
    assert recorded_run.facts_out(stored) == [{"page": 3, "kind": "result", "value": VALUE, "lane": None}]


def test_a_signal_with_no_pack_data_is_not_called_invisible_to_a_router() -> None:
    text = mp.render(mp.build(one(), wanted(), RULES), code_lines=lambda c: c, commands=[])
    label = mp.SIGNAL_LABELS["narrative_candidate"]
    assert f"| {label} | not computable (no pack data) | n/a |" in text


def test_the_filled_row_signal_has_no_page_base_rate_without_a_row_layout() -> None:
    profile = mp.build(one(), wanted(), RULES)
    assert profile["signal_pages"]["filled_row_without_fact"] is None
    text = mp.render(profile, code_lines=lambda c: c, commands=[])
    label = mp.SIGNAL_LABELS["filled_row_without_fact"]
    assert f"| {label} | not measured: the run file holds no row layout | n/a |" in text


def test_the_headline_also_counts_without_the_merged_misses_and_with_those_not_found() -> None:
    merged = answer(fact(["w1", "w2"]), fact(["w1", "w2"]))
    run = run_of([STORED], p1=page(w=words(*TWICE), answers=[merged]))
    truth = wanted(2) + wanted(value="never printed")
    text = mp.render(mp.build(run, truth, RULES), code_lines=lambda c: c, commands=[])
    assert "Without the merged misses and with those not found: 0 of 1 (0.0%)." in text
    assert "without the merged misses rests on 0 of those 1" in text


def test_the_rejected_share_leaves_crossed_out_facts_out_as_the_router_does() -> None:
    refused = fact(["w1", "w2"], status="refused")
    crossed = [fact(["w3"], status="struck") for _ in range(4)]
    run = one(answers=[answer(refused, *crossed)])
    assert fires(run, "provenance_rejection") is True
    assert mp.signal_pages(run, RULES)["provenance_rejection"] == 1


@pytest.mark.parametrize(
    ("over", "below"),
    [
        ({"entry_share": 1.0}, False),
        ({"entry_share": 1.0, "open_regions": 1}, True),
        ({"entry_share": 0.2}, True),
        ({}, True),
    ],
)
def test_no_facts_is_below_the_floor_only_for_a_page_not_read(over: dict[str, Any], below: bool) -> None:
    run = one(reason="no_facts", **over)
    assert fires(run, "coverage_below_floor") is below
    assert mp.signal_pages(run, RULES)["coverage_below_floor"] == int(below)
