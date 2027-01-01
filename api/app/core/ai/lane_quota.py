"""One model lane's quota (decision 0049): pure accounting, with the clock passed in (seconds).

Bedrock reserves input tokens plus `max_tokens` when a call starts, unweighted, and settles at the end to input plus
cache writes plus output times the burndown weight (cache reads cost no quota). `admit` never passes a limit: token
and request limits per minute, tokens per day (a sliding 24 hours), calls in flight, calls admitted within one
second, and tokens reserved by the calls in flight. A settled call may still come out above a token limit; nothing
more is admitted until it has expired. Not thread-safe, and one object counts one process only: the same rules hold
across processes in `app.ai_lane_admit` (migration 0094, `lane_slots`), and a test holds the two together.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass

from app.core.config import LANES, LaneConfig

MINUTE = 60.0
DAY = 86_400.0
BURST_SECONDS = 1.0
# How long to wait when only another call finishing can make room, which no clock can foretell.
POLL_SECONDS = 1.0


# Token estimate before a call: UTF-8 bytes a token (low on purpose, so the estimate is high), and picture pixels
# a token (the providers' own rule of thumb). The call settles at the true count. Neither figure is proven on these
# models: compare estimates with settled counts on the first live run.
BYTES_PER_TOKEN = 3
PIXELS_PER_TOKEN = 750


def lane_role(n: int) -> str:
    """The `AiTask.model` value that asks lane `n` (1, 2 or 3; lane 0 is no model, so no role)."""
    if n not in LANES:
        raise ValueError(f"there is no model lane {n}")
    return f"lane{n}"


LANE_ROLES: dict[str, int] = {lane_role(n): n for n in LANES}


def estimate_input_tokens(*texts: str, image_size: tuple[int, int] | None = None) -> int:
    """A call's input tokens before it is sent, rounded up."""
    tokens = math.ceil(sum(len(text.encode()) for text in texts) / BYTES_PER_TOKEN)
    if image_size is not None:
        tokens += math.ceil(image_size[0] * image_size[1] / PIXELS_PER_TOKEN)
    return tokens


class LaneRequestTooLarge(Exception):
    """The lane could never admit a call this size; `reason` is the limit. The caller asks for less."""

    def __init__(self, lane: int, reason: str) -> None:
        super().__init__(f"lane {lane} can never admit this call: {reason}")
        self.lane = lane
        self.reason = reason


@dataclass(frozen=True)
class Reservation:
    id: int
    input_tokens: int
    max_tokens: int

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.max_tokens


@dataclass(frozen=True)
class Admission:
    """A reservation (`wait_seconds` 0), or why not. `wait_seconds` None: a call this size can never be admitted.
    A wait is the soonest worth asking again, not a promise of room."""

    reservation: Reservation | None
    wait_seconds: float | None = 0.0
    reason: str | None = None


def _wait(charges: Iterable[tuple[float, int]], over: int, window: float, now: float) -> float:
    """Until settled charges (stamp, amount) worth `over` have left the window; a poll if they cannot."""
    for at, amount in sorted(charges):
        if at + window > now:
            over -= amount
            if over <= 0:
                return at + window - now
    return POLL_SECONDS


class LaneQuota:
    def __init__(self, lane: LaneConfig) -> None:
        if lane.missing:
            raise ValueError(f"lane {lane.lane} has no quota for: {', '.join(lane.missing)}")
        self.lane = lane
        self._next = 0
        self._open: dict[int, Reservation] = {}
        self._settled: deque[tuple[float, int, int]] = deque()  # (stamp, input side, output side)
        self._admitted: deque[float] = deque()

    def _prune(self, now: float) -> None:
        # Stamps come from one forward-moving clock, so the oldest are at the front.
        keep = DAY if self.lane.tokens_per_day is not None else MINUTE
        while self._settled and self._settled[0][0] + keep <= now:
            self._settled.popleft()
        while self._admitted and self._admitted[0] + MINUTE <= now:
            self._admitted.popleft()

    def _used(self, now: float, window: float) -> tuple[int, int]:
        spent = [(i, o) for at, i, o in self._settled if at + window > now]
        spent += [(r.input_tokens, r.max_tokens) for r in self._open.values()]  # open calls never expire
        return sum(i for i, _ in spent), sum(o for _, o in spent)

    def used_tokens(self, now: float) -> int:
        """Tokens counted in the last minute, plus every open reservation."""
        return sum(self._used(now, MINUTE))

    def used_today(self, now: float) -> int:
        """The same over 24 hours (kept only when the lane has a daily limit)."""
        return sum(self._used(now, DAY))

    def admit(self, input_tokens: int, max_tokens: int, now: float) -> Admission:
        """Reserve `input_tokens + max_tokens`, or say why not and how long to wait. A retry is a new call."""
        lane = self.lane
        assert lane.input_tpm and lane.rpm and lane.concurrency and lane.burst  # `missing` is empty
        assert lane.max_reservation and lane.max_in_flight
        self._prune(now)
        tokens = input_tokens + max_tokens
        split = lane.output_tpm is not None
        # (reason, limit, asked, in the window now, its settled charges, window)
        checks: list[tuple[str, int, int, int, list[tuple[float, int]], float]] = []
        used_in, used_out = self._used(now, MINUTE)
        if split:
            assert lane.output_tpm is not None
            checks.append(("tpm", lane.input_tpm, input_tokens, used_in, [(a, i) for a, i, _ in self._settled], MINUTE))
            checks.append(("tpm", lane.output_tpm, max_tokens, used_out, [(a, o) for a, _, o in self._settled], MINUTE))
        else:
            both = [(a, i + o) for a, i, o in self._settled]
            checks.append(("tpm", lane.input_tpm, tokens, used_in + used_out, both, MINUTE))
        if lane.tokens_per_day is not None:
            both = [(a, i + o) for a, i, o in self._settled]
            checks.append(("tokens_per_day", lane.tokens_per_day, tokens, self.used_today(now), both, DAY))

        never = [reason for reason, limit, asked, *_ in checks if asked > limit]
        if tokens > lane.max_reservation:
            never.append("reservation")
        if tokens > lane.max_in_flight:
            never.append("in_flight")
        if never:
            return Admission(None, None, never[0])

        blocked: list[tuple[str, float]] = []
        for reason, limit, asked, used, charges, window in checks:
            if used + asked > limit:
                blocked.append((reason, _wait(charges, used + asked - limit, window, now)))
        if len(self._admitted) >= lane.rpm:
            blocked.append(("rpm", self._admitted[-lane.rpm] + MINUTE - now))
        recent = [at for at in self._admitted if at + BURST_SECONDS > now]
        if len(recent) >= lane.burst:
            blocked.append(("burst", recent[-lane.burst] + BURST_SECONDS - now))
        if len(self._open) >= lane.concurrency:
            blocked.append(("concurrency", POLL_SECONDS))
        if sum(r.tokens for r in self._open.values()) + tokens > lane.max_in_flight:
            blocked.append(("in_flight", POLL_SECONDS))
        if blocked:
            return Admission(None, max(wait for _, wait in blocked), blocked[0][0])

        self._next += 1
        reservation = Reservation(self._next, input_tokens, max_tokens)
        self._open[reservation.id] = reservation
        self._admitted.append(now)
        return Admission(reservation)

    def _close(self, reservation: Reservation) -> None:
        if self._open.pop(reservation.id, None) is None:
            raise ValueError("this reservation is already settled or released")

    def settle(
        self,
        reservation: Reservation,
        *,
        input_tokens: int,
        output_tokens: int,
        now: float,
        cache_write_tokens: int = 0,
    ) -> int:
        """Replace the reservation with what the call really used, counted from now. Returns that charge."""
        self._close(reservation)
        spent_in = input_tokens + cache_write_tokens
        spent_out = output_tokens * self.lane.output_burndown
        self._settled.append((now, spent_in, spent_out))
        return spent_in + spent_out

    def charge(self, reservation: Reservation, now: float) -> int:
        """Keep the whole reservation, counted from now: a timed-out call, which the provider may have charged."""
        self._close(reservation)
        self._settled.append((now, reservation.input_tokens, reservation.max_tokens))
        return reservation.tokens

    def release(self, reservation: Reservation) -> None:
        """Give the tokens back after a failure that ran nothing. The request still counts towards RPM and burst."""
        self._close(reservation)
