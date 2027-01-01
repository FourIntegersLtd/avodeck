"""The token-aware limiter (P4a): pure accounting, with the clock passed in (seconds, never going back).

A call reserves its input tokens plus its maximum output counted at the output weight, and settles at input plus
output times the weight. The reservation is weighted so that a call can never settle above what was admitted
for it, which keeps tokens in any sixty seconds within the quota (as long as the input estimate is not below
the billed count). It also keeps requests a minute and calls in flight.

The caller has two duties. It keeps one queue and offers the call at its head until that is admitted: a refused call
holds no place here, so smaller calls offered past it could keep it waiting for ever. And it closes every
reservation, a cancelled call's too (`charge`, as it may have run): one left open holds its tokens and its place.

It counts one process only, and is not thread-safe. Processes sharing one quota need the counting in the
database. It writes no log line.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Self

from app.core.config import AiSettings

MINUTE = 60.0
# How long to wait when only another call finishing can make room, which no clock can foretell.
POLL_SECONDS = 1.0
# The shortest wait given: rounding can leave a charge in the window with no time left to run.
_SOONEST = 0.001


@dataclass(frozen=True)
class Reservation:
    id: int
    tokens: int


@dataclass(frozen=True)
class Admission:
    """A reservation (`wait_seconds` 0), or why not. `wait_seconds` None: a call this size can never be admitted.
    A wait is the soonest worth asking again, not a promise of room."""

    reservation: Reservation | None
    wait_seconds: float | None = 0.0
    reason: str | None = None  # tpm, rpm or concurrency


def _counted(input_tokens: int, output_tokens: int, weight: int) -> int:
    if min(input_tokens, output_tokens) < 0:
        raise ValueError("a token count cannot be negative")
    return input_tokens + output_tokens * weight


class TokenLimiter:
    def __init__(self, *, tpm: int | None, rpm: int, concurrency: int, output_weight: int = 10) -> None:
        if (tpm is not None and tpm < 1) or min(rpm, concurrency, output_weight) < 1:
            raise ValueError("every limit must be at least 1")
        self.tpm = tpm  # None: no token limit
        self.rpm = rpm
        self.concurrency = concurrency
        self.output_weight = output_weight
        self._next = 0
        self._open: dict[int, Reservation] = {}
        self._settled: deque[tuple[float, int]] = deque()  # (stamp, tokens), oldest first
        self._admitted: deque[float] = deque()

    @classmethod
    def from_settings(cls, settings: AiSettings) -> Self:
        return cls(
            tpm=settings.limiter_tpm,
            rpm=settings.bedrock_rpm_limit,
            concurrency=settings.bedrock_concurrency,
            output_weight=settings.output_token_weight,
        )

    def _prune(self, now: float) -> None:
        while self._settled and self._settled[0][0] <= now - MINUTE:
            self._settled.popleft()
        while self._admitted and self._admitted[0] <= now - MINUTE:
            self._admitted.popleft()

    def used_tokens(self, now: float) -> int:
        """Tokens settled in the last sixty seconds, plus every open reservation."""
        self._prune(now)
        return sum(t for _, t in self._settled) + sum(r.tokens for r in self._open.values())

    def _token_wait(self, over: int, now: float) -> float:
        """Until settled charges worth `over` have left the window; a poll if open calls hold the room."""
        for at, tokens in self._settled:
            over -= tokens
            if over <= 0:
                return max(at + MINUTE - now, _SOONEST)
        return POLL_SECONDS

    def admit(self, input_tokens: int, max_tokens: int, now: float) -> Admission:
        """Reserve the call, or say why not and how long to wait. A retry is a new call."""
        tokens = _counted(input_tokens, max_tokens, self.output_weight)
        if self.tpm is not None and tokens > self.tpm:
            return Admission(None, None, "tpm")
        used = self.used_tokens(now)
        blocked: list[tuple[str, float]] = []
        if self.tpm is not None and used + tokens > self.tpm:
            blocked.append(("tpm", self._token_wait(used + tokens - self.tpm, now)))
        if len(self._admitted) >= self.rpm:
            blocked.append(("rpm", max(self._admitted[-self.rpm] + MINUTE - now, _SOONEST)))
        if len(self._open) >= self.concurrency:
            blocked.append(("concurrency", POLL_SECONDS))
        if blocked:
            return Admission(None, max(wait for _, wait in blocked), blocked[0][0])
        self._next += 1
        reservation = Reservation(self._next, tokens)
        self._open[reservation.id] = reservation
        self._admitted.append(now)
        return Admission(reservation)

    def _close(self, reservation: Reservation) -> None:
        if self._open.pop(reservation.id, None) is None:
            raise ValueError("this reservation is already settled or released")

    def settle(self, reservation: Reservation, *, input_tokens: int, output_tokens: int, now: float) -> int:
        """Replace the reservation with what the call really used, counted from now. Returns that charge."""
        tokens = _counted(input_tokens, output_tokens, self.output_weight)
        self._close(reservation)
        self._settled.append((now, tokens))
        return tokens

    def charge(self, reservation: Reservation, now: float) -> int:
        """Keep the whole reservation, counted from now: a timed-out call, which the provider may have charged."""
        self._close(reservation)
        self._settled.append((now, reservation.tokens))
        return reservation.tokens

    def release(self, reservation: Reservation) -> None:
        """Give the tokens back after a failure that ran nothing. The request still counts towards RPM."""
        self._close(reservation)
