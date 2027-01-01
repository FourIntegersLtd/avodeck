"""Foundation: the miss profile (pipeline v4 package P0a): why a recorded run ends with fewer facts than
the expected file holds, and which of ADR 0049's escalation signals would have fired for each miss.

Everything here is made up. A page is words and answers built in the helpers below; the functions under
test are pure (`app.evals.miss_profile`), so no database and no model is involved.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.evals import miss_profile as mp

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
    assert len(misses) == len(truth) - sum(1 for _ in whole["facts"] if _["value"] == VALUE)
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
