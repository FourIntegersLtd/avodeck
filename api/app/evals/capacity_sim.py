"""A seeded discrete-event simulation of the pipeline's clock (work package P2d, plan B7). Standard library
only; every number comes from the caller's inputs (`evals/capacity/synthetic.yaml`). It reads no page text.

Order of a page: scan, split, render, OCR, a lane 1 batch, then a sweep question and/or a lane 2 batch.
A page is checked when the last answer it waits for lands; the blind QA call adds load but is not waited for.

Admission keeps two sums. `reserved` is what the provider takes at the start (input plus `max_tokens`,
unweighted). `held` is what this limiter counts against the minute quota. The weight lands at settlement, so
pacing on the reservation alone would pass the quota; `limiter_hold` says what the limiter counts instead:
`settled` is the larger of the reservation and the settlement the call turns out to have (a limiter that knew
every answer's length: the best case), `max_tokens` the larger of the reservation and the largest possible
settlement, cut to the real one when the call ends (the worst case).
"""

from __future__ import annotations

import hashlib
import heapq
import itertools
import random
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

LANES = ("lane1", "lane2")
# A minute, and a hair, so that a charge admitted exactly a minute ago has left however the clock rounds.
WINDOW_S = 60.000001


def reservation(input_tokens: int, max_tokens: int) -> int:
    return input_tokens + max_tokens


def settlement(input_tokens: int, cache_write_tokens: int, output_tokens: int, weight: int) -> int:
    return input_tokens + cache_write_tokens + output_tokens * weight


@dataclass
class Call:
    lane: str
    kind: str  # "batch", "sweep" or "retry"
    pages: int
    ready_s: float
    bundle: int
    page_ids: tuple[int, ...]
    blocking: tuple[bool, ...]
    attempt: int = 0
    reserved: int = 0
    held: int = 0
    settled: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    duration_s: float = 0.0
    admitted_s: float = 0.0
    ended_s: float = 0.0
    counted: bool = False  # still inside the quota window
    outcome: str = "ok"


@dataclass
class LaneStats:
    waits: list[float] = field(default_factory=list)
    calls: int = 0
    throttles: int = 0
    retries: int = 0
    peak_in_flight: int = 0
    peak_reserved: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class Result:
    pages: int
    pages_checked: int
    pages_failed: int
    unfinished_at_deadline: int
    first_page_s: list[float]
    visible_s: list[float]
    first_checked_s: list[float]
    completion_s: list[float]
    lanes: dict[str, LaneStats]
    calls: list[Call]


@dataclass
class _Lane:
    config: Mapping[str, Any]
    queue: deque[Call] = field(default_factory=deque)
    window: deque[Call] = field(default_factory=deque)
    charged: int = 0  # the sum of `held` over the window
    in_flight: int = 0
    reserved: int = 0
    wake_at: float | None = None
    throttled: Call | None = None


class _Run:
    def __init__(self, values: Mapping[str, Any], pages: int, seed: int, bundles: int) -> None:
        self.values = values
        self.pages = pages
        self.seed = seed
        self.bundles = bundles
        self.now = 0.0
        self.events: list[tuple[float, int, Callable[[], None]]] = []
        self.order = itertools.count()
        self.lanes = {name: _Lane(values["lanes"][name]) for name in LANES}
        self.stats = {name: LaneStats() for name in LANES}
        self.calls: list[Call] = []
        # Pages waiting for a full call, by lane and bundle: a call never mixes bundles.
        self.buffers: dict[tuple[str, int], list[tuple[int, bool, float]]] = {}
        self.final: dict[tuple[int, int], float] = {}
        self.failed: set[tuple[int, int]] = set()

    def rng(self, *key: object) -> random.Random:
        """One stream per thing drawn, so a change of quota does not change what a page or call draws."""
        return random.Random(":".join(str(part) for part in (self.seed, *key)))

    def share(self, *key: object) -> float:
        """A number from 0 to 1 for one yes or no draw; far cheaper than a stream of its own."""
        text = ":".join(str(part) for part in (self.seed, *key)).encode()
        return int.from_bytes(hashlib.blake2b(text, digest_size=8).digest()) / 2**64

    def at(self, time: float, action: Callable[[], None]) -> None:
        heapq.heappush(self.events, (time, next(self.order), action))

    # Routing

    def flag(self, reason: str, bundle: int, page: int) -> bool:
        routing = self.values["escalation"]
        rate: float = routing[f"{reason}_rate"]
        if reason != "qa":
            share, multiplier = routing["hard_run_share"], routing["hard_multiplier"]
            hard = self.share("run", bundle, page // routing["run_pages"]) < share
            # Scaled so that the share over all pages stays the configured rate.
            rate *= (multiplier if hard else 1.0) / (1.0 - share + share * multiplier)
        return self.share(reason, bundle, page) < rate

    def answered(self, call: Call) -> None:
        for page, blocking in zip(call.page_ids, call.blocking, strict=True):
            key = (call.bundle, page)
            if call.kind == "sweep":
                unresolved = self.values["escalation"]["sweep_unresolved_share"]
                if call.lane == "lane1" and self.share("unresolved", call.bundle, page) < unresolved:
                    self.buffer("lane2", call.bundle, page, True)
                else:
                    self.passed(call.lane, call.bundle, page)
            elif not blocking:
                continue
            elif call.lane == "lane1" and (self.flag("check", *key) or self.flag("risk", *key)):
                self.buffer("lane2", call.bundle, page, True)
            elif self.flag("sweep", *key):
                self.ready(Call(call.lane, "sweep", 1, self.now, call.bundle, (page,), (True,)))
            else:
                self.passed(call.lane, call.bundle, page)

    def passed(self, lane: str, bundle: int, page: int) -> None:
        self.final[(bundle, page)] = self.now
        if lane == "lane1" and self.flag("qa", bundle, page):
            self.buffer("lane2", bundle, page, False)

    # Batching

    def buffer(self, lane: str, bundle: int, page: int, blocking: bool) -> None:
        waiting = self.buffers.setdefault((lane, bundle), [])
        waiting.append((page, blocking, self.now))
        if len(waiting) >= self.values["batching"]["pages_per_call"]:
            self.flush(lane, bundle)
        elif len(waiting) == 1:
            since = self.now
            self.at(since + self.values["batching"]["max_wait_s"], lambda: self.expire(lane, bundle, since))

    def expire(self, lane: str, bundle: int, since: float) -> None:
        waiting = self.buffers.get((lane, bundle))
        if waiting and waiting[0][2] == since:
            self.flush(lane, bundle)

    def flush(self, lane: str, bundle: int) -> None:
        waiting = self.buffers.pop((lane, bundle))
        pages = tuple(page for page, _, _ in waiting)
        blocking = tuple(flag for _, flag, _ in waiting)
        self.ready(Call(lane, "batch", len(pages), self.now, bundle, pages, blocking))

    # Admission and service

    def ready(self, call: Call) -> None:
        lane = self.lanes[call.lane]
        config = lane.config
        if call.kind == "sweep":
            call.input_tokens = config["sweep_input_tokens"]
            max_tokens = config["max_tokens"]["sweep"]
        else:
            call.input_tokens = call.pages * config["input_tokens_per_page"]
            max_tokens = config["max_tokens"]["retry" if call.kind == "retry" else "batch"]
        call.reserved = reservation(call.input_tokens, max_tokens)
        self.draw(call, config)
        cache = round(call.input_tokens * config["cache_write_share"])
        most = max_tokens if self.values["limiter_hold"] == "max_tokens" else call.output_tokens
        call.held = max(call.reserved, settlement(call.input_tokens, cache, most, config["weight"]))
        if call.held > config["tpm"]:
            raise ValueError(
                f"{call.lane}: one call needs {call.held} tokens and the quota is {config['tpm']} a minute"
            )
        lane.queue.append(call)
        self.admit(call.lane)

    def admit(self, name: str) -> None:
        lane = self.lanes[name]
        stats = self.stats[name]
        while lane.queue:
            call = lane.queue[0]
            # The same sum as the wake-up time below, so rounding cannot leave a charge that never leaves.
            while lane.window and lane.window[0].admitted_s + WINDOW_S <= self.now:
                old = lane.window.popleft()
                old.counted = False
                lane.charged -= old.held
            full = lane.in_flight >= lane.config["concurrency"]
            limited = len(lane.window) >= lane.config["rpm"] or lane.charged + call.held > lane.config["tpm"]
            if full or limited:
                if limited and lane.throttled is not call:
                    lane.throttled = call
                    stats.throttles += 1
                # A full lane is woken by the next call ending; a spent quota by the oldest charge leaving.
                if limited and lane.window:
                    wake = lane.window[0].admitted_s + WINDOW_S
                    if lane.wake_at is None or lane.wake_at <= self.now or wake < lane.wake_at:
                        lane.wake_at = wake
                        self.at(wake, lambda: self.admit(name))
                return
            lane.queue.popleft()
            self.start(lane, stats, call)

    def draw(self, call: Call, config: Mapping[str, Any]) -> None:
        """The call's answer, fixed when it is formed: how long it is, how long it takes and whether it fails."""
        draw = self.rng("call", call.lane, call.kind, call.bundle, call.page_ids, call.attempt)
        first_token_s, tokens_per_s = draw.choice(config["service_samples"])
        maximum = call.reserved - call.input_tokens
        if call.kind == "sweep":
            output = draw.choice(config["sweep_output_tokens_samples"])
        else:
            output = sum(draw.choices(config["output_tokens_per_page_samples"], k=call.pages))
        output = min(output, maximum)
        chance = draw.random()
        if chance < config["error_rate"]:
            call.outcome, output = "error", 0
        elif chance < config["error_rate"] + config["truncation_rate"]:
            call.outcome, output = "truncated", maximum
        call.output_tokens = output
        call.duration_s = first_token_s + output / tokens_per_s

    def start(self, lane: _Lane, stats: LaneStats, call: Call) -> None:
        call.admitted_s = self.now
        call.ended_s = self.now + call.duration_s
        lane.window.append(call)
        lane.charged += call.held
        call.counted = True
        lane.in_flight += 1
        lane.reserved += call.reserved
        stats.calls += 1
        stats.waits.append(self.now - call.ready_s)
        stats.peak_in_flight = max(stats.peak_in_flight, lane.in_flight)
        stats.peak_reserved = max(stats.peak_reserved, lane.reserved)
        self.calls.append(call)
        self.at(call.ended_s, lambda: self.end(call))

    def end(self, call: Call) -> None:
        lane = self.lanes[call.lane]
        stats = self.stats[call.lane]
        cache = round(call.input_tokens * lane.config["cache_write_share"])
        call.settled = settlement(call.input_tokens, cache, call.output_tokens, lane.config["weight"])
        if call.counted:
            lane.charged -= call.held - call.settled
        call.held = call.settled
        lane.in_flight -= 1
        lane.reserved -= call.reserved
        stats.input_tokens += call.input_tokens
        stats.output_tokens += call.output_tokens
        if call.outcome == "ok":
            self.answered(call)
        elif call.attempt < lane.config["max_retries"]:
            stats.retries += 1
            kind = "sweep" if call.kind == "sweep" else "retry"
            self.ready(
                Call(call.lane, kind, call.pages, self.now, call.bundle, call.page_ids, call.blocking, call.attempt + 1)
            )
        else:
            for page, blocking in zip(call.page_ids, call.blocking, strict=True):
                if blocking:
                    self.failed.add((call.bundle, page))
                    self.final.pop((call.bundle, page), None)
        self.admit(call.lane)

    # The clock before the lanes

    def read(self, ocr_done: Sequence[float] | None) -> tuple[float, float]:
        """Queue every page's arrival in lane 1; returns when the first and the last page can be seen."""
        if ocr_done is not None:
            for bundle in range(self.bundles):
                for page, time in enumerate(ocr_done):
                    self.at(time, self.arrival(bundle, page))
            return min(ocr_done), max(ocr_done)
        clock = self.values["clock"]
        start = clock["scan_s"] + clock["scan_s_per_1000_pages"] * self.pages / 1000 + clock["split_s"]
        rendered = [start + (page + 1) / clock["render_pages_per_s"] for page in range(self.pages)]
        size = clock["ocr_pages_per_request"]
        requests = sorted(
            (rendered[min(first + size, self.pages) - 1], bundle, first)
            for bundle in range(self.bundles)
            for first in range(0, self.pages, size)
        )
        slot = 0.0
        for ready, bundle, first in requests:
            # One submission rate is shared by every bundle.
            submitted = max(ready, slot)
            slot = submitted + 1.0 / clock["ocr_submit_per_s"]
            done = submitted + self.rng("ocr", bundle, first).choice(clock["ocr_latency_samples_s"])
            for page in range(first, min(first + size, self.pages)):
                self.at(done, self.arrival(bundle, page))
        return rendered[0], rendered[-1]

    def arrival(self, bundle: int, page: int) -> Callable[[], None]:
        return lambda: self.buffer("lane1", bundle, page, True)


def simulate(
    values: Mapping[str, Any],
    *,
    pages: int,
    seed: int,
    bundles: int = 1,
    ocr_done: Sequence[float] | None = None,
) -> Result:
    """One run. `ocr_done` replaces scan, split, render and OCR with one arrival time per page."""
    if ocr_done is not None and len(ocr_done) != pages:
        raise ValueError("ocr_done needs one time per page")
    run = _Run(values, pages, seed, bundles)
    first_visible, all_visible = run.read(ocr_done)
    while run.events:
        run.now, _, action = heapq.heappop(run.events)
        action()

    clock = values["clock"]
    after = clock["copies_s_per_1000_pages"] * pages / 1000 + clock["gaps_s"] + clock["missing_documents_s"]
    completion, first_checked = [], []
    for bundle in range(bundles):
        checked = [time for (b, _), time in run.final.items() if b == bundle]
        # A bundle's clock stops when its last call ends, whether the pages passed or were given up.
        ends = [c.ended_s for c in run.calls if c.bundle == bundle and any(c.blocking)]
        completion.append(max(ends) + clock["persist_s"] + after)
        first_checked.append(min(checked) + clock["persist_s"] if checked else completion[-1])
    deadline = values["deadline_s"]
    late = sum(1 for time in run.final.values() if time + clock["persist_s"] > deadline)
    return Result(
        pages=pages * bundles,
        pages_checked=len(run.final),
        pages_failed=len(run.failed),
        unfinished_at_deadline=late + len(run.failed),
        first_page_s=[first_visible] * bundles,
        visible_s=[all_visible] * bundles,
        first_checked_s=first_checked,
        completion_s=completion,
        lanes=run.stats,
        calls=run.calls,
    )
