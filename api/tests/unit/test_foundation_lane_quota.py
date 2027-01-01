"""core/ai/lane_quota.py: one lane's quota, as pure accounting with the clock passed in (decision 0049)."""

from __future__ import annotations

import random

import pytest

from app.core.ai.lane_quota import LaneQuota, Reservation
from app.core.config import LaneConfig


def lane(**changes: object) -> LaneConfig:
    values: dict[str, object] = {
        "lane": 1,
        "model_id": "anthropic.zz-lane",
        "output_burndown": 10,
        "input_tpm": 1_000_000,
        "rpm": 100,
        "concurrency": 10,
        "burst": 100,
        "max_tokens_batch": 12_000,
        "max_tokens_sweep": 2_000,
        "max_tokens_retry": 16_000,
        "max_reservation": 100_000,
        "max_in_flight": 500_000,
    }
    values.update(changes)
    return LaneConfig(**values)  # type: ignore[arg-type]


def held(quota: LaneQuota, input_tokens: int, max_tokens: int, now: float) -> Reservation:
    admission = quota.admit(input_tokens, max_tokens, now)
    assert admission.reservation is not None, admission.reason
    assert admission.wait_seconds == 0
    return admission.reservation


def test_a_five_page_haiku_call_reserves_19500_and_settles_at_62500() -> None:
    quota = LaneQuota(lane())
    reservation = held(quota, 7_500, 12_000, 0.0)
    assert reservation.tokens == 19_500
    assert quota.used_tokens(0.0) == 19_500
    assert quota.settle(reservation, input_tokens=7_500, output_tokens=5_500, now=60.0) == 62_500
    assert quota.used_tokens(60.0) == 62_500
    assert quota.used_tokens(120.0) == 0


def test_cache_writes_count_when_settled() -> None:
    quota = LaneQuota(lane())
    reservation = held(quota, 1_000, 1_000, 0.0)
    assert quota.settle(reservation, input_tokens=100, cache_write_tokens=900, output_tokens=1, now=1.0) == 1_010


def test_release_gives_the_tokens_back_on_failure() -> None:
    quota = LaneQuota(lane(input_tpm=20_000))
    reservation = held(quota, 7_500, 12_000, 0.0)
    assert quota.admit(7_500, 12_000, 1.0).reservation is None
    quota.release(reservation)
    assert quota.used_tokens(1.0) == 0
    held(quota, 7_500, 12_000, 1.0)


def test_a_closed_reservation_cannot_be_closed_again() -> None:
    quota = LaneQuota(lane())
    reservation = held(quota, 1, 1, 0.0)
    quota.release(reservation)
    with pytest.raises(ValueError):
        quota.release(reservation)
    with pytest.raises(ValueError):
        quota.settle(reservation, input_tokens=1, output_tokens=1, now=1.0)


def test_a_retry_reserves_again() -> None:
    quota = LaneQuota(lane(rpm=2))
    first = held(quota, 10, 10, 0.0)
    quota.release(first)
    second = held(quota, 10, 10, 1.0)
    assert second != first
    assert quota.used_tokens(1.0) == 20
    refused = quota.admit(10, 10, 2.0)
    assert refused.reservation is None and refused.reason == "rpm"
    assert refused.wait_seconds == 58.0


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"input_tpm": 150}, "tpm"),
        ({"tokens_per_day": 150}, "tokens_per_day"),
        ({"rpm": 1}, "rpm"),
        ({"concurrency": 1}, "concurrency"),
        ({"burst": 1}, "burst"),
        ({"max_in_flight": 150}, "in_flight"),
    ],
)
def test_each_limit_refuses_and_says_how_long_to_wait(changes: dict[str, object], reason: str) -> None:
    quota = LaneQuota(lane(**changes))
    held(quota, 50, 50, 0.0)
    refused = quota.admit(50, 51 if reason in ("tpm", "tokens_per_day", "in_flight") else 50, 0.5)
    assert refused.reservation is None
    assert refused.reason == reason
    assert refused.wait_seconds is not None and refused.wait_seconds > 0


def test_the_wait_for_a_window_ends_when_enough_has_expired() -> None:
    quota = LaneQuota(lane(input_tpm=100))
    first = held(quota, 30, 30, 0.0)
    quota.settle(first, input_tokens=30, output_tokens=3, now=10.0)
    refused = quota.admit(30, 30, 20.0)
    assert refused.reason == "tpm" and refused.wait_seconds == 50.0
    held(quota, 30, 30, 70.0)


def test_an_open_call_is_counted_however_long_it_runs() -> None:
    quota = LaneQuota(lane(input_tpm=100))
    held(quota, 40, 40, 0.0)
    assert quota.admit(20, 20, 1_000.0).reason == "tpm"


def test_separate_output_limit_counts_output_apart() -> None:
    quota = LaneQuota(lane(input_tpm=100, output_tpm=50))
    held(quota, 100, 50, 0.0)
    assert quota.admit(1, 0, 1.0).reason == "tpm"
    assert LaneQuota(lane(input_tpm=100, output_tpm=50)).admit(1, 51, 0.0).reason == "tpm"


@pytest.mark.parametrize("changes", [{"max_reservation": 99}, {"input_tpm": 99}, {"max_in_flight": 99}])
def test_a_call_that_can_never_fit_has_no_wait(changes: dict[str, object]) -> None:
    refused = LaneQuota(lane(**changes)).admit(50, 50, 0.0)
    assert refused.reservation is None and refused.wait_seconds is None


def test_a_lane_without_its_quota_cannot_be_accounted() -> None:
    with pytest.raises(ValueError):
        LaneQuota(lane(rpm=None))


def test_no_limit_is_ever_passed_in_a_seeded_run() -> None:
    rng = random.Random(49)
    config = lane(
        input_tpm=5_000,
        tokens_per_day=600_000,
        rpm=12,
        concurrency=4,
        burst=2,
        max_reservation=2_000,
        max_in_flight=4_000,
    )
    quota = LaneQuota(config)
    now = 0.0
    live: dict[Reservation, None] = {}
    admitted: list[float] = []
    for _ in range(4_000):
        now += rng.choice((0.0, 0.1, 1.0, 7.0))
        act = rng.random()
        if act < 0.6:
            asked = (rng.randint(1, 1_200), rng.randint(1, 1_200))
            found = quota.admit(*asked, now)
            if found.reservation is None:
                continue
            live[found.reservation] = None
            admitted.append(now)
            assert found.reservation.tokens <= 2_000
            assert quota.used_tokens(now) <= 5_000
            assert quota.used_today(now) <= 600_000
            assert sum(r.tokens for r in live) <= 4_000
            assert len(live) <= 4
            assert sum(1 for at in admitted if at > now - 60) <= 12
            assert sum(1 for at in admitted if at > now - 1) <= 2
        elif live:
            done = rng.choice(list(live))
            del live[done]
            if act < 0.9:
                out = rng.randint(0, done.max_tokens)
                quota.settle(done, input_tokens=done.input_tokens, output_tokens=out, now=now)
            else:
                quota.release(done)
    assert len(admitted) > 50
