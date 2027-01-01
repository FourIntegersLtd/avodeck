"""The token-aware limiter (P4a): pure accounting with the clock passed in. A call reserves input plus maximum
output (output counted at the output weight) and settles at input plus output times the weight.
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass

import pytest

from app.core.ai.limiter import POLL_SECONDS, Reservation, TokenLimiter
from app.core.config import ConfigError, ai_settings
from tests.support.ai import cell, cell_env


def limiter(tpm: int | None = 1000, rpm: int = 100, concurrency: int = 100, weight: int = 10) -> TokenLimiter:
    return TokenLimiter(tpm=tpm, rpm=rpm, concurrency=concurrency, output_weight=weight)


@pytest.mark.parametrize(("input_tokens", "admitted"), [(899, True), (900, True), (901, False)])
def test_tokens_a_minute_at_just_under_and_just_over(input_tokens: int, admitted: bool) -> None:
    got = limiter().admit(input_tokens, 10, now=0.0)  # reserves input + 10 * 10
    assert (got.reservation is not None) is admitted


def test_a_second_call_waits_until_the_settled_tokens_leave_the_window() -> None:
    quota = limiter()
    first = quota.admit(500, 10, now=0.0).reservation
    assert first is not None
    assert quota.settle(first, input_tokens=500, output_tokens=5, now=2.0) == 550
    assert quota.admit(350, 10, now=3.0).reservation is not None  # 550 + 450 = 1000
    quota = limiter()
    first = quota.admit(500, 10, now=0.0).reservation
    assert first is not None
    quota.settle(first, input_tokens=500, output_tokens=5, now=2.0)
    refused = quota.admit(351, 10, now=3.0)
    assert (refused.reason, refused.wait_seconds) == ("tpm", 59.0)
    assert quota.admit(351, 10, now=61.9).reservation is None
    assert quota.admit(351, 10, now=62.0).reservation is not None


@pytest.mark.parametrize(("calls", "admitted"), [(2, True), (3, True), (4, False)])
def test_requests_a_minute_at_just_under_and_just_over(calls: int, admitted: bool) -> None:
    quota = limiter(tpm=None, rpm=3)
    got = [quota.admit(1, 1, now=float(i)) for i in range(calls)]
    assert (got[-1].reservation is not None) is admitted
    if not admitted:
        assert (got[-1].reason, got[-1].wait_seconds) == ("rpm", 57.0)
        assert quota.admit(1, 1, now=59.9).reservation is None
        assert quota.admit(1, 1, now=60.0).reservation is not None


@pytest.mark.parametrize(("calls", "admitted"), [(1, True), (2, True), (3, False)])
def test_calls_in_flight_at_just_under_and_just_over(calls: int, admitted: bool) -> None:
    quota = limiter(tpm=None, concurrency=2)
    got = [quota.admit(1, 1, now=0.0) for _ in range(calls)]
    assert (got[-1].reservation is not None) is admitted
    if not admitted:
        assert (got[-1].reason, got[-1].wait_seconds) == ("concurrency", POLL_SECONDS)
        first = got[0].reservation
        assert first is not None
        quota.release(first)
        assert quota.admit(1, 1, now=0.0).reservation is not None


@pytest.mark.parametrize(("input_tokens", "max_tokens"), [(901, 10), (1, 100)])
def test_a_call_larger_than_the_quota_is_refused_at_once(input_tokens: int, max_tokens: int) -> None:
    got = limiter().admit(input_tokens, max_tokens, now=0.0)
    assert (got.reservation, got.wait_seconds, got.reason) == (None, None, "tpm")


def test_a_timed_out_call_keeps_its_reservation_until_the_window_passes() -> None:
    quota = limiter()
    first = quota.admit(500, 20, now=0.0).reservation
    assert first is not None
    assert quota.charge(first, now=30.0) == 700
    assert quota.used_tokens(now=89.9) == 700
    assert quota.admit(400, 0, now=89.9).reservation is None
    assert quota.used_tokens(now=90.0) == 0


def test_a_call_that_ran_nothing_gives_its_tokens_back_but_counts_as_a_request() -> None:
    quota = limiter(rpm=1)
    first = quota.admit(900, 10, now=0.0).reservation
    assert first is not None
    quota.release(first)
    assert quota.used_tokens(now=0.0) == 0
    assert quota.admit(1, 1, now=1.0).reason == "rpm"
    with pytest.raises(ValueError):
        quota.release(first)


def test_a_negative_token_count_is_refused_and_makes_no_room() -> None:
    quota = limiter()
    for counts in ((-1, 10), (10, -1)):
        with pytest.raises(ValueError):
            quota.admit(*counts, now=0.0)
    first = quota.admit(500, 10, now=0.0).reservation
    assert first is not None
    for spent in ((-1, 10), (10, -1)):
        with pytest.raises(ValueError):
            quota.settle(first, input_tokens=spent[0], output_tokens=spent[1], now=1.0)
    assert quota.used_tokens(now=1.0) == 600, "the reservation is still held"


def test_no_token_quota_means_no_token_limit() -> None:
    assert limiter(tpm=None).admit(10**9, 10**6, now=0.0).reservation is not None


def test_todays_settings_are_the_defaults() -> None:
    settings = cell(BEDROCK_RPM_LIMIT="7", BEDROCK_CONCURRENCY="4")
    assert (settings.limiter_tpm, settings.output_token_weight) == (None, 10)
    quota = TokenLimiter.from_settings(settings)
    assert (quota.tpm, quota.rpm, quota.concurrency, quota.output_weight) == (None, 7, 4, 10)
    set_up = TokenLimiter.from_settings(cell(AI_LIMITER_TPM="3000000", AI_OUTPUT_TOKEN_WEIGHT="5"))
    assert (set_up.tpm, set_up.output_weight) == (3_000_000, 5)


@pytest.mark.parametrize("name", ["AI_LIMITER_TPM", "AI_OUTPUT_TOKEN_WEIGHT"])
@pytest.mark.parametrize("value", ["0", "-1", "lots"])
def test_a_wrong_limiter_setting_is_a_config_error(name: str, value: str) -> None:
    with pytest.raises(ConfigError, match=name):
        ai_settings(cell_env(**{name: value}))


@dataclass
class _Call:
    input_tokens: int
    max_tokens: int
    output_tokens: int
    seconds: float
    end: str  # ok, failed or timed_out


@pytest.mark.parametrize("seed", range(8))
def test_simulation_never_passes_a_quota_and_admits_every_call(seed: int) -> None:
    rng = random.Random(seed)
    tpm, rpm, concurrency, weight = 60_000, 12, 4, 10
    quota = limiter(tpm, rpm, concurrency, weight)
    waiting = []
    for _ in range(150):
        max_tokens = rng.choice([50, 400, 2000])
        waiting.append(
            _Call(
                input_tokens=rng.randint(10, tpm - max_tokens * weight),
                max_tokens=max_tokens,
                output_tokens=rng.choice([0, max_tokens // 3, max_tokens]),
                seconds=rng.uniform(0.5, 90.0),
                end=rng.choice(["ok", "ok", "ok", "failed", "timed_out"]),
            )
        )
    now = 0.0
    running: list[tuple[float, _Call, Reservation]] = []
    admitted: list[float] = []
    charges: list[tuple[float, int]] = []
    for _ in range(100_000):
        if not waiting and not running:
            break
        wait = None
        while waiting:
            call = waiting[0]
            got = quota.admit(call.input_tokens, call.max_tokens, now)
            if got.reservation is None:
                assert got.wait_seconds is not None and got.wait_seconds > 0
                wait = got.wait_seconds
                break
            waiting.pop(0)
            admitted.append(now)
            running.append((now + call.seconds, call, got.reservation))
            assert len(running) <= concurrency
            held = sum(c.input_tokens + c.max_tokens * weight for _, c, _ in running)
            assert held + sum(t for at, t in charges if at > now - 60) <= tpm
        nexts = [end for end, _, _ in running] + ([now + wait] if wait is not None else [])
        now = min(nexts)
        for item in [r for r in running if r[0] <= now]:
            running.remove(item)
            _, call, reservation = item
            if call.end == "ok":
                charges.append(
                    (
                        now,
                        quota.settle(
                            reservation, input_tokens=call.input_tokens, output_tokens=call.output_tokens, now=now
                        ),
                    )
                )
            elif call.end == "timed_out":
                charges.append((now, quota.charge(reservation, now)))
            else:
                quota.release(reservation)
    assert not waiting and not running, "every admissible call is eventually admitted"
    assert len(admitted) == 150
    for start in admitted:
        assert sum(1 for at in admitted if start <= at < start + 60) <= rpm
    for start, _ in charges:
        assert sum(t for at, t in charges if start <= at < start + 60) <= tpm


def test_the_limiter_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        quota = limiter()
        got = quota.admit(1, 1, now=0.0).reservation
        assert got is not None
        quota.settle(got, input_tokens=1, output_tokens=1, now=1.0)
        quota.admit(10**9, 1, now=1.0)
    assert caplog.records == []
