"""The recorded-answer gate (P0c): recall, precision per lane and per kind, enforced by exit code,
plus the merge replay. Free and offline; output holds counts and shares only (rule 6)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.evals import recorded_score
from app.evals.run import main


def _write(path: Path, data: Any) -> Path:
    path.write_text(json.dumps(data) if not isinstance(data, str) else data)
    return path


def _truth(n: int, kind: str = "alpha") -> list[dict[str, Any]]:
    return [
        {"page": i + 1, "kind": kind, "value": f"secret-value-{kind}-{i}", "quote": f"secret-value-{kind}-{i}"}
        for i in range(n)
    ]


def _found(rows: list[dict[str, Any]], lane: str | None = "lane1") -> list[dict[str, Any]]:
    return [{"page": r["page"], "kind": r["kind"], "value": r["value"], "lane": lane} for r in rows]


def _run(tmp: Path, found: list[dict[str, Any]], truth: list[dict[str, Any]], *extra: str) -> int:
    facts = _write(tmp / "facts.json", {"pages": 10, "facts": found})
    expected = _write(tmp / "expected.json", truth)
    return main(["--task", "extraction-recorded", "--facts", str(facts), "--expected", str(expected), *extra])


def test_recall_below_the_gate_exits_1_and_names_recall(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    truth = _truth(10)
    assert _run(tmp_path, _found(truth[:8]), truth) == 1
    assert "recall" in capsys.readouterr().err


def test_recall_exactly_at_the_gate_passes(tmp_path: Path) -> None:
    truth = _truth(10)
    assert _run(tmp_path, _found(truth[:9]), truth) == 0


def test_an_expected_fact_is_matched_once_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    truth = _truth(10)
    # nine real facts plus the first repeated five times: the repeats are extra, not extra recall
    found = _found(truth[:9]) + _found(truth[:1]) * 5
    assert _run(tmp_path, found, truth, "--threshold", "0.5") == 0
    score = recorded_score.score(found, truth)
    assert score.matched == 9 and score.missed == 1 and score.extra == 5
    capsys.readouterr()


def test_recall_and_precision_are_reported_per_kind_and_per_lane(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    truth = _truth(5, "alpha") + _truth(5, "beta")
    found = _found(truth[:5], "lane1") + _found(truth[5:], "lane2") + _found(truth[:1], None)
    _run(tmp_path, found, truth)
    out = capsys.readouterr().out
    for name in ("alpha", "beta", "lane1", "lane2", "none"):
        assert name in out
    assert "recall" in out and "precision" in out


def test_one_lane_below_precision_fails_even_when_the_blend_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    truth = _truth(100)
    wrong = [{"page": 1, "kind": "alpha", "value": f"nonsense {i}", "lane": "weak"} for i in range(3)]
    found = _found(truth[:95], "strong")[:95] + _found(truth[95:], "weak") + wrong  # weak: 5 of 8 right
    score = recorded_score.score(found, truth)
    assert score.precision >= 0.95 and score.recall >= 0.90
    assert _run(tmp_path, found, truth) == 1
    assert "weak" in capsys.readouterr().err


def test_merge_replay_reports_a_page_whose_result_depends_on_order() -> None:
    a = [{"page": 1, "kind": "k", "value": "one"}]
    b = [{"page": 1, "kind": "k", "value": "two"}]
    answers = {1: [a, b], 2: [a, a]}

    def keep_first(ordered: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
        return list(ordered[0])

    assert recorded_score.merge_replay(answers, keep_first) == [1]
    assert recorded_score.merge_replay(answers, recorded_score.union) == []


@pytest.mark.parametrize("content", [None, "not json", '{"pages": 3}', '{"pages": 3, "facts": [{"page": 1}]}', "[]"])
def test_a_missing_or_malformed_facts_file_exits_2(
    tmp_path: Path, content: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    facts = tmp_path / "facts.json"
    if content is not None:
        facts.write_text(content)
    code = main(
        [
            "--task",
            "extraction-recorded",
            "--facts",
            str(facts),
            "--expected",
            str(_write(tmp_path / "e.json", _truth(1))),
        ]
    )
    assert code == 2
    assert "Traceback" not in capsys.readouterr().err


def test_output_holds_no_values(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    truth = _truth(10)
    _run(tmp_path, _found(truth[:5]) + [{"page": 1, "kind": "alpha", "value": "leaky-extra", "lane": "x"}], truth)
    seen = capsys.readouterr()
    assert "secret-value" not in seen.out + seen.err
    assert "leaky-extra" not in seen.out + seen.err


def test_one_kind_below_recall_fails_even_when_the_blend_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    truth = _truth(95, "alpha") + _truth(5, "beta")
    assert _run(tmp_path, _found(truth[:97]), truth) == 1
    err = capsys.readouterr().err
    assert "GATE FAILED: recall.kind.beta" in err and "(2 of 5)" in err
    assert "GATE FAILED: recall 0" not in err


def test_only_the_named_kinds_are_gated_when_kinds_are_named(tmp_path: Path) -> None:
    truth = _truth(95, "alpha") + _truth(5, "beta")
    assert _run(tmp_path, _found(truth[:97]), truth, "--gate-kinds", "alpha") == 0
    assert _run(tmp_path, _found(truth[:97]), truth, "--gate-kinds", "alpha,beta") == 1


def test_clinical_actions_are_gated_together(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    truth = _truth(90, "alpha") + _truth(5, "beta") + _truth(5, "gamma")
    args = ("--gate-kinds", "alpha", "--action-kinds", "beta,gamma")
    assert _run(tmp_path, _found(truth[:98]), truth, *args) == 1
    assert "GATE FAILED: recall.clinical_actions" in capsys.readouterr().err
    assert _run(tmp_path, _found(truth[:99]), truth, *args) == 0


@pytest.mark.parametrize("option", ["--action-kinds", "--gate-kinds"])
def test_a_named_kind_with_no_expected_facts_exits_2(
    tmp_path: Path, option: str, capsys: pytest.CaptureFixture[str]
) -> None:
    truth = _truth(10)
    assert _run(tmp_path, _found(truth), truth, option, "alpha,mistyped") == 2
    assert "mistyped" in capsys.readouterr().err


@pytest.mark.parametrize("expected", [[], ["not a fact"], [{"page": "one", "kind": "alpha", "value": "v"}], {}])
def test_an_empty_or_malformed_expected_file_exits_2(
    tmp_path: Path, expected: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(tmp_path, [], expected) == 2
    assert "expected facts" in capsys.readouterr().err


def test_finding_nothing_has_no_precision() -> None:
    assert recorded_score.score([], _truth(3)).precision == 0.0


def test_merge_replay_sees_a_different_field_and_a_repeated_fact() -> None:
    low: list[dict[str, Any]] = [{"page": 1, "kind": "k", "value": "one", "fields": {"dose": "5"}}]
    high: list[dict[str, Any]] = [{"page": 1, "kind": "k", "value": "one", "fields": {"dose": "10"}}]

    def first(ordered: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
        return list(ordered[0])

    assert recorded_score.merge_replay({1: [low, high], 2: [low, low + low]}, first) == [1, 2]
    assert recorded_score.merge_replay({1: [low, high], 2: [low, low + low]}, recorded_score.union) == []
