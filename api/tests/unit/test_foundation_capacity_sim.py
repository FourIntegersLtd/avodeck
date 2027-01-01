"""Work package P2d: the capacity simulation of the pipeline's clock. Every time in these tests is made up."""

from __future__ import annotations

from statistics import median
from typing import Any

import pytest

from app.core.ai.lane_quota import LaneQuota
from app.core.config import LaneConfig
from app.evals import capacity_sim as sim
from app.evals import capacity_sim_report as report


def _inputs(**lane1: Any) -> dict[str, Any]:
    values = report.load_inputs(report.INPUTS)
    # The report takes each lane's quota from its scenario, so a test that runs the sim itself sets it.
    values["lanes"]["lane1"]["tpm"] = 10_000_000
    values["lanes"]["lane2"]["tpm"] = 20_000_000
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
    values["limiter_hold"] = "settled"  # the strict rule: its own sums never pass the quota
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


def _clock(values: dict[str, Any], **changes: Any) -> None:
    values["clock"].update(scan_s=5.0, scan_s_per_1000_pages=0.0, split_s=3.0, workers=1)
    values["clock"].update(render_pages_per_s_per_worker=10.0, scan_factor_samples=[1.0], render_factor_samples=[1.0])
    values["clock"].update(changes)


def _charged(calls: list[sim.Call], at: float, hold: str) -> int:
    """What a minute holds at `at`, worked from the calls' own times and not from the limiter's sum.

    An open call counts its reservation (or the strict rule's larger figure); an ended one counts what it settled
    at, from the time it ended.
    """
    open_calls = [c for c in calls if c.admitted_s <= at < c.ended_s]
    ended = [c for c in calls if at - 60.0 < c.ended_s <= at and c.admitted_s <= at]
    running = sum(c.reserved if hold == "reservation" else c.held for c in open_calls)
    return running + sum(c.settled for c in ended)


def test_an_open_call_stays_counted_until_it_ends_and_its_settlement_for_a_minute_more() -> None:
    values = _plain()
    values["limiter_hold"] = "reservation"
    lane = values["lanes"]["lane1"]
    lane.update(tpm=20_000, service_samples=[[100.0, 1_000_000_000.0]], output_tokens_per_page_samples=[1_000])
    result = sim.simulate(values, pages=10, seed=1, ocr_done=[0.0] * 10)
    # One reservation of 19,500 fits. The first call runs for 100 s and then counts 57,500 until 160 s.
    assert [round(c.admitted_s) for c in result.calls] == [0, 160]
    assert [c.reserved for c in result.calls] == [19_500, 19_500]
    assert [c.settled for c in result.calls] == [57_500, 57_500]


@pytest.mark.parametrize("hold", ["reservation", "settled"])
def test_the_quota_holds_by_settlement_time(hold: str) -> None:
    values = _inputs(tpm=600_000, service_samples=[[70.0, 100.0], [1.0, 400.0]])
    values["limiter_hold"] = hold
    for seed in range(10):
        calls = [c for c in sim.simulate(values, pages=400, seed=seed).calls if c.lane == "lane1"]
        for call in calls:
            assert _charged(calls, call.admitted_s, hold) <= 600_000
            if hold == "settled":  # the strict rule: not even the settled tokens of any minute pass it
                ended = [c for c in calls if call.ended_s - 60.0 < c.ended_s <= call.ended_s]
                assert sum(c.settled for c in ended) <= 600_000


def test_a_cut_off_group_is_split_then_a_lone_page_gets_the_wider_cap_then_escalates() -> None:
    values = _plain()
    values["lanes"]["lane1"].update(truncation_rate=1.0, truncation_fits_wider_share=0.0)
    result = sim.simulate(values, pages=5, seed=1, ocr_done=[0.0] * 5)
    first = [c for c in result.calls if c.lane == "lane1"]
    assert [c.pages for c in first] == [5, 2, 1, 1, 1, 1, 3, 1, 1, 2, 1, 1, 1, 1]
    assert [c.kind for c in first][:4] == ["batch", "split", "split", "wider"]
    assert all(a.ended_s <= b.admitted_s for a, b in zip(first, first[1:], strict=False))  # one after another
    second = [page for c in result.calls if c.lane == "lane2" for page in c.page_ids]
    assert sorted(second) == [0, 1, 2, 3, 4]
    assert (result.pages_checked, result.pages_failed) == (5, 0)


def test_a_lone_page_that_fits_the_wider_cap_does_not_escalate() -> None:
    values = _plain()
    values["lanes"]["lane1"].update(truncation_rate=1.0, truncation_fits_wider_share=1.0)
    result = sim.simulate(values, pages=5, seed=1, ocr_done=[0.0] * 5)
    assert not [c for c in result.calls if c.lane == "lane2"]
    assert result.pages_checked == 5


def test_a_longer_answer_is_cut_off_more_often() -> None:
    shares = []
    for size in (1, 5):
        values = _plain()
        values["batching"]["pages_per_call"] = size
        values["lanes"]["lane1"]["truncation_rate"] = 0.05
        calls = [c for c in sim.simulate(values, pages=2_000, seed=1).calls if c.kind == "batch" and c.lane == "lane1"]
        shares.append(sum(c.outcome == "truncated" for c in calls) / len(calls))
    assert shares[1] > 3 * shares[0] > 0


def test_escalations_come_at_their_rates_and_together_in_hard_runs() -> None:
    values = _plain()
    values["escalation"].update(check_rate=0.15, hard_run_share=0.2, hard_multiplier=3.0, run_pages=20)
    result = sim.simulate(values, pages=20_000, seed=1, ocr_done=[0.0] * 20_000)
    second = {page for c in result.calls if c.lane == "lane2" for page in c.page_ids}
    assert 0.13 < len(second) / 20_000 < 0.17
    runs = [sum(page in second for page in range(start, start + 20)) for start in range(0, 20_000, 20)]
    mean = len(second) / len(runs)
    # Independent pages would spread the count of a run by about its mean; runs of hard pages spread it further.
    assert sum((count - mean) ** 2 for count in runs) / len(runs) > 1.5 * mean


def test_each_sweep_question_is_a_call_and_an_unresolved_one_goes_to_lane_2() -> None:
    for unresolved, escalated in ((0.0, 0), (1.0, 10)):
        values = _plain()
        values["escalation"].update(sweep_rate=1.0, sweep_unresolved_share=unresolved)
        result = sim.simulate(values, pages=10, seed=1)
        assert len([c for c in result.calls if c.kind == "sweep" and c.lane == "lane1"]) == 10
        assert len({p for c in result.calls if c.lane == "lane2" for p in c.page_ids}) == escalated
        assert result.pages_checked == 10


def test_the_blind_qa_call_is_not_waited_for() -> None:
    values = _plain()
    values["escalation"]["qa_rate"] = 1.0
    values["lanes"]["lane2"]["service_samples"] = [[500.0, 1_000_000_000.0]]
    result = sim.simulate(values, pages=5, seed=1, ocr_done=[0.0] * 5)
    assert [c.lane for c in result.calls] == ["lane1", "lane2"]
    assert round(result.completion_s[0]) == 10


def test_percentile_is_the_nearest_rank() -> None:
    samples = [float(n) for n in range(20, 0, -1)]
    assert [report.percentile(samples, share) for share in (50, 90, 95, 99)] == [10.0, 18.0, 19.0, 20.0]
    assert report.percentile([], 95) == 0.0


def test_bundles_compete_for_scan_split_and_render() -> None:
    values = _plain()
    _clock(values)
    assert sim.simulate(values, pages=100, seed=1).visible_s == [pytest.approx(18.0)]
    # One worker scans and splits one bundle at a time (8 s, then 16 s); the two then share 10 pages a second.
    assert sim.simulate(values, pages=100, seed=1, bundles=2).visible_s == pytest.approx([20.0, 28.0], abs=0.15)
    _clock(values, workers=2)
    assert sim.simulate(values, pages=100, seed=1, bundles=2).visible_s == pytest.approx([18.0, 18.0], abs=0.15)


def test_scan_and_render_spread_from_their_samples() -> None:
    values = _plain()
    _clock(values, scan_factor_samples=[1.0, 2.0], render_factor_samples=[1.0, 2.0])
    assert len({sim.simulate(values, pages=100, seed=s).visible_s[0] for s in range(20)}) == 4


def test_a_small_bundle_waits_behind_a_large_one() -> None:
    values = _inputs(tpm=2_000_000)
    alone = sim.simulate(values, pages=100, seed=1).completion_s[0]
    behind = sim.simulate(values, pages=2_000, seed=1, behind=(100, 60.0))
    assert behind.pages == 2_100
    assert behind.completion_s[1] > 2 * alone


def test_a_full_lane_is_told_apart_from_a_spent_quota() -> None:
    values = _plain()
    values["lanes"]["lane1"]["concurrency"] = 1
    stats = sim.simulate(values, pages=15, seed=1, ocr_done=[0.0] * 15).lanes["lane1"]
    assert (stats.full, stats.throttles) == (2, 0)


def test_the_report_names_what_binds_and_what_it_leaves_open() -> None:
    values = report.load_inputs(report.INPUTS)
    text = report.render(values, runs=2, sizes=(100,), concurrent=((2, 100),), workers=1)
    for wanted in (
        "What binds",
        "Truncation rate",
        "Pages per call",
        "scanner cold",
        "Small bundle behind",
        "first come, first served",
        "concurrency",
        "noise",
        "Synthetic",
    ):
        assert wanted in text, wanted
    assert "never passes the minute quota" not in text


def test_the_same_report_comes_from_one_process_or_several() -> None:
    values = report.load_inputs(report.INPUTS)
    sizes: dict[str, Any] = {"runs": 2, "sizes": (100,), "concurrent": ()}
    assert report.render(values, workers=1, **sizes) == report.render(values, workers=3, **sizes)


def _lane_quota(config: dict[str, Any]) -> LaneQuota:
    huge = 10**12
    return LaneQuota(
        LaneConfig(
            lane=1,
            model_id="made-up",
            output_burndown=config["weight"],
            input_tpm=config["tpm"],
            rpm=config["rpm"],
            concurrency=config["concurrency"],
            burst=huge,
            max_tokens_batch=config["max_tokens"]["batch"],
            max_tokens_sweep=config["max_tokens"]["sweep"],
            max_tokens_retry=config["max_tokens"]["retry"],
            max_reservation=huge,
            max_in_flight=huge,
        )
    )


def _replayed(config: dict[str, Any], calls: list[sim.Call]) -> list[float]:
    """When the real `LaneQuota` would admit these calls, first come first served, each ending after its duration."""
    quota = _lane_quota(config)
    times = {t for c in calls for t in (c.ready_s, c.admitted_s, c.ended_s)}
    times |= {t + sim.WINDOW_S for c in calls for t in (c.admitted_s, c.ended_s)}  # when a charge leaves
    admitted: list[float] = []
    open_calls: list[tuple[sim.Call, Any]] = []
    for now in sorted(times):
        for call, reserved in [pair for pair in open_calls if pair[0].ended_s <= now]:
            if call.outcome == "error":
                quota.release(reserved)
            else:
                cache = round(call.input_tokens * config["cache_write_share"])
                quota.settle(
                    reserved,
                    input_tokens=call.input_tokens,
                    output_tokens=call.output_tokens,
                    cache_write_tokens=cache,
                    now=now,
                )
            open_calls.remove((call, reserved))
        while len(admitted) < len(calls) and calls[len(admitted)].ready_s <= now:
            call = calls[len(admitted)]
            admission = quota.admit(call.input_tokens, call.reserved - call.input_tokens, now)
            if admission.reservation is None:
                break
            open_calls.append((call, admission.reservation))
            admitted.append(now)
    return admitted


@pytest.mark.parametrize("limits", [{"tpm": 600_000}, {"rpm": 20}, {"concurrency": 3}])
def test_the_sim_admits_as_the_real_lane_quota_does(limits: dict[str, int]) -> None:
    values = _inputs(**limits, error_rate=0.2, service_samples=[[70.0, 100.0], [1.0, 400.0]])
    values["limiter_hold"] = "reservation"
    for seed in range(5):
        result = sim.simulate(values, pages=400, seed=seed)
        for name, config in values["lanes"].items():
            calls = [c for c in result.calls if c.lane == name]
            assert _replayed(config, calls) == pytest.approx([c.admitted_s for c in calls], abs=1e-3)
        lane1 = result.lanes["lane1"]
        assert lane1.throttles + lane1.full > 0


@pytest.mark.parametrize(("fits_in", "sizes"), [(1, [5, 2, 1, 1, 3, 1, 2, 1, 1]), (2, [5, 2, 3, 1, 2])])
def test_a_long_page_that_fits_once_split_is_not_escalated(fits_in: int, sizes: list[int]) -> None:
    values = _plain()
    values["lanes"]["lane1"].update(
        truncation_rate=1.0, truncation_fits_split_share=1.0, truncation_fits_group_pages=fits_in
    )
    result = sim.simulate(values, pages=5, seed=1, ocr_done=[0.0] * 5)
    assert [c.pages for c in result.calls] == sizes
    assert [c.outcome for c in result.calls] == ["truncated" if n > fits_in else "ok" for n in sizes]
    assert (result.pages_checked, result.pages_failed) == (5, 0)


def test_more_quota_never_slows_the_median_under_reservation_beyond_the_noise() -> None:
    medians = []
    for tpm in (2_000_000, 5_000_000, 10_000_000, 20_000_000):
        values = _inputs(tpm=tpm)
        values["limiter_hold"] = "reservation"
        medians.append(median(sim.simulate(values, pages=1_000, seed=s).completion_s[0] for s in range(15)))
    noise = values["noise_s"]
    assert all(more <= less + noise for less, more in zip(medians, medians[1:], strict=False))
    assert medians[0] > medians[-1]


def test_binding_is_named_only_from_the_noise_up() -> None:
    assert report._binding(500.0, [420.0, 500.0, 500.0, 500.0, 500.0], 80.0).startswith("the minute quota")
    assert report._binding(500.0, [500.0, 500.0, 419.0, 500.0, 500.0], 80.0).startswith("cut-off answers")
    assert report._binding(500.0, [421.0, 500.0, 500.0, 500.0, 500.0], 80.0).startswith("none of these alone")
    assert report._binding(500.0, [600.0] * 5, 80.0).startswith("none of these alone")


def test_a_gate_at_its_limit() -> None:
    assert report._verdict(90.0, 90, strict=False) == "inside"
    assert report._verdict(90.1, 90, strict=False) == "outside"
    assert report._verdict(300.0, 300, strict=True) == "outside"
    assert report._verdict(299.9, 300, strict=True) == "inside"


def test_the_report_states_the_cut_off_assumption_and_lists_only_the_inputs_it_used() -> None:
    sources: list[tuple[str, Any, str]] = []
    values = report.load_inputs(report.INPUTS, sources)
    text = report.render(values, runs=2, sizes=(100,), concurrent=(), sources=sources, workers=1)
    for wanted in ("endless", "fit alone", "fit in 1-2 pages", "none cut off"):
        assert wanted in text, wanted
    assert "| limiter_hold | reservation |" in text
    assert "| lanes.lane1.tpm |" not in text and "| lanes.lane2.tpm |" not in text
