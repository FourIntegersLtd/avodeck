"""Work package P2d: the capacity simulation of the pipeline's clock. Every time in these tests is made up."""

from __future__ import annotations

from statistics import median
from typing import Any

from app.evals import capacity_sim as sim
from app.evals import capacity_sim_report as report


def _inputs(**lane1: Any) -> dict[str, Any]:
    values = report.load_inputs(report.INPUTS)
    values["lanes"]["lane1"].update(lane1)
    return values


def _plain() -> dict[str, Any]:
    """No escalation, no failures, one fixed service time of 10 s and no time outside the lanes."""
    values = _inputs()
    values["escalation"].update(check_rate=0.0, risk_rate=0.0, sweep_rate=0.0, qa_rate=0.0)
    values["clock"].update(persist_s=0.0, copies_s_per_1000_pages=0.0, gaps_s=0.0, missing_documents_s=0.0)
    for lane in values["lanes"].values():
        lane.update(error_rate=0.0, truncation_rate=0.0, service_samples=[[10.0, 1_000_000_000.0]])
    return values


def test_the_same_seed_gives_the_same_run() -> None:
    values = _inputs()
    assert sim.simulate(values, pages=300, seed=7) == sim.simulate(values, pages=300, seed=7)
    assert sim.simulate(values, pages=300, seed=7) != sim.simulate(values, pages=300, seed=8)


def test_one_server_matches_a_queue_worked_by_hand() -> None:
    values = _plain()
    values["lanes"]["lane1"]["concurrency"] = 1
    # 15 pages all read at 0 s make three calls; one server at 10 s each ends them at 10, 20 and 30 s.
    result = sim.simulate(values, pages=15, seed=1, ocr_done=[0.0] * 15)
    assert [round(c.admitted_s, 3) for c in result.calls] == [0.0, 10.0, 20.0]
    assert [round(c.ended_s, 3) for c in result.calls] == [10.0, 20.0, 30.0]
    assert [round(w, 3) for w in result.lanes["lane1"].waits] == [0.0, 10.0, 20.0]
    assert result.lanes["lane1"].peak_in_flight == 1
    assert round(result.completion_s[0], 3) == 30.0


def test_quota_is_never_passed() -> None:
    values = _inputs(tpm=400_000, rpm=12)
    values["lanes"]["lane2"].update(tpm=300_000)
    for seed in range(25):
        result = sim.simulate(values, pages=400, seed=seed)
        for name, lane in values["lanes"].items():
            calls = [c for c in result.calls if c.lane == name]
            for call in calls:
                window = [c for c in calls if call.admitted_s - 60.0 < c.admitted_s <= call.admitted_s]
                assert sum(c.held for c in window) <= lane["tpm"]
                assert len(window) <= lane["rpm"]
                assert call.settled <= call.held
        assert result.lanes["lane1"].throttles > 0


def test_a_five_page_haiku_call_reserves_19500_and_settles_at_62500() -> None:
    assert sim.reservation(input_tokens=7_500, max_tokens=12_000) == 19_500
    assert sim.settlement(input_tokens=7_500, cache_write_tokens=0, output_tokens=5_500, weight=10) == 62_500


def test_a_retry_reserves_again() -> None:
    values = _plain()
    values["lanes"]["lane1"].update(error_rate=1.0, max_retries=2)
    result = sim.simulate(values, pages=5, seed=1)
    lane = values["lanes"]["lane1"]
    first = sim.reservation(5 * lane["input_tokens_per_page"], lane["max_tokens"]["batch"])
    again = sim.reservation(5 * lane["input_tokens_per_page"], lane["max_tokens"]["retry"])
    assert [c.reserved for c in result.calls] == [first, again, again]
    assert result.lanes["lane1"].retries == 2
    assert result.pages_failed == 5
    assert result.pages_checked == 0


def test_every_page_finishes_or_is_counted_unfinished() -> None:
    values = _inputs(error_rate=0.3, truncation_rate=0.1, max_retries=1)
    for seed in range(10):
        result = sim.simulate(values, pages=337, seed=seed, bundles=2)
        assert result.pages == 674
        assert result.pages_checked + result.pages_failed == 674
        assert result.pages_failed <= result.unfinished_at_deadline <= 674
        assert len(result.completion_s) == 2


def test_more_quota_never_makes_the_median_slower() -> None:
    medians = []
    for tpm in (2_000_000, 5_000_000, 10_000_000, 20_000_000):
        values = _inputs(tpm=tpm)
        medians.append(median(sim.simulate(values, pages=1_000, seed=s).completion_s[0] for s in range(15)))
    assert medians == sorted(medians, reverse=True)
    assert medians[0] > medians[-1]


def test_partial_batches_leave_after_the_maximum_wait() -> None:
    values = _plain()
    wait = values["batching"]["max_wait_s"]
    result = sim.simulate(values, pages=7, seed=1, ocr_done=[0.0] * 6 + [100.0])
    assert [(c.pages, round(c.ready_s, 3)) for c in result.calls] == [(5, 0.0), (1, wait), (1, 100.0 + wait)]


def test_the_report_says_the_times_are_synthetic() -> None:
    values = report.load_inputs(report.INPUTS)
    text = report.render(values, runs=2, sizes=(100,), concurrent=((2, 100),))
    assert text.splitlines()[0] == "Synthetic service times: not evidence that a target is met"
    assert "inside" in text or "outside" in text
    for gate in ("Pages visible", "All pages checked"):
        assert gate in text


def test_cost_is_left_out_without_a_price() -> None:
    values = report.load_inputs(report.INPUTS)
    for lane in values["lanes"].values():
        del lane["price_input_usd_per_million"]
    text = report.render(values, runs=2, sizes=(100,), concurrent=())
    assert "Cost left out" in text
