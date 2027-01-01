"""A seeded discrete-event simulation of the pipeline's clock (work package P2d, plan B7). It imports only the
limiter's window from the app; every number comes from the caller's inputs (`evals/capacity/synthetic.yaml`). It
reads no page text.

Order of a page: scan, split, render, OCR, a lane 1 batch, then a sweep question and/or a lane 2 batch.
A page is checked when the last answer it waits for lands; the blind QA call adds load but is not waited for.

Each lane is one queue, first come, first served, across bundles: a retry, half of a cut-off call, a sweep
question and an escalated batch all join the back of it.

Admission follows `app/core/ai/lane_quota.py`: a call counts while it is open, however long it runs; when it ends
it is replaced by what it settled at, stamped then, which leaves the minute 60 s later; a failed call gives its
tokens back. `limiter_hold` says what an open call counts: `reservation` is input plus `max_tokens`, unweighted
(what `lane_quota` does, so the settled tokens of a minute can pass the quota); `settled` is the larger of that and
the settlement the call turns out to have (a limiter that knew every answer's length, which never passes);
`max_tokens` the larger of that and the largest possible settlement.

An answer is cut off when a page in it runs long (`truncation_rate`, per page, so a longer answer is cut off more
often) or is longer than its cap. A long page is endless (it fills any cap) unless it is one of
`truncation_fits_split_share`, which is answered within the batch cap once its group has at most
`truncation_fits_group_pages` pages. As `ask_group` does, a cut-off group is split in half and each half asked in turn;
a lone page is asked once with the wider cap; a lane 1 page still cut off escalates to lane 2 (ADR 0049).

Page-level draws are keyed on the page, so they hold when a quota changes. Call-level draws (time, length, error)
are keyed on the call's pages, and which pages share a lane 2 or split call depends on timing, so two scenarios
do not see exactly the same draws. With a rare long tail, a P95 over 100 runs can differ by over 100 seconds for
that reason alone.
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

from app.core.ai.lane_quota import MINUTE

LANES = ("lane1", "lane2")
# A minute, and a hair, so that a charge admitted exactly a minute ago has left however the clock rounds.
WINDOW_S = MINUTE + 0.000001
HOLDS = ("reservation", "settled", "max_tokens")
WIDE = ("wider", "retry")  # kinds asked under the wider cap


def _cap(kind: str) -> str:
    return "sweep" if kind == "sweep" else "retry" if kind in WIDE else "batch"


def reservation(input_tokens: int, max_tokens: int) -> int:
    return input_tokens + max_tokens


def settlement(input_tokens: int, cache_write_tokens: int, output_tokens: int, weight: int) -> int:
    return input_tokens + cache_write_tokens + output_tokens * weight


@dataclass
class Call:
    lane: str
    kind: str  # "batch", "split", "wider", "sweep" or "retry"
    pages: int
    ready_s: float
    bundle: int
    page_ids: tuple[int, ...]
    blocking: tuple[bool, ...]
    attempt: int = 0
    later: tuple[tuple[tuple[int, bool], ...], ...] = ()  # halves of a cut-off call, asked when this one is done
    reserved: int = 0
    held: int = 0
    settled: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    duration_s: float = 0.0
    admitted_s: float = 0.0
    ended_s: float = 0.0
    outcome: str = "ok"


@dataclass
class LaneStats:
    waits: list[float] = field(default_factory=list)
    calls: int = 0
    throttles: int = 0  # calls held back by the minute quota or the request limit
    full: int = 0  # calls held back by the concurrency cap
    truncations: int = 0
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
    admitted: deque[float] = field(default_factory=deque)  # admission times, for the request limit
    settled: deque[Call] = field(default_factory=deque)  # calls ended within the last minute
    charged: int = 0  # `held` over the open calls and `settled`
    in_flight: int = 0
    reserved: int = 0
    wake_at: float | None = None
    throttled: Call | None = None
    filled: Call | None = None


class _Run:
    def __init__(self, values: Mapping[str, Any], seed: int, sizes: Sequence[int], uploaded: Sequence[float]) -> None:
        if values["limiter_hold"] not in HOLDS:
            raise ValueError(f"limiter_hold must be one of {', '.join(HOLDS)}")
        self.values = values
        self.seed = seed
        self.sizes = sizes
        self.uploaded = uploaded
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
        text = ":".join(map(str, (self.seed, *key))).encode()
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

    def ask(
        self,
        lane: str,
        kind: str,
        bundle: int,
        part: Sequence[tuple[int, bool]],
        later: tuple[tuple[tuple[int, bool], ...], ...] = (),
        attempt: int = 0,
    ) -> None:
        pages = tuple(page for page, _ in part)
        blocking = tuple(flag for _, flag in part)
        self.ready(Call(lane, kind, len(pages), self.now, bundle, pages, blocking, attempt, later))

    def cut_off(self, call: Call, config: Mapping[str, Any]) -> None:
        """`ask_group`'s answer to a cut-off call: halve a group, widen a lone page once, else give it up."""
        part = tuple(zip(call.page_ids, call.blocking, strict=True))
        caps = config["max_tokens"]
        if len(part) > 1:
            half = len(part) // 2
            self.ask(call.lane, "split", call.bundle, part[:half], (part[half:], *call.later))
        elif call.kind not in WIDE and caps["retry"] > caps["batch"]:
            self.ask(call.lane, "wider", call.bundle, part, call.later)
        else:
            page, blocking = part[0]
            if blocking and call.lane == "lane1":
                self.buffer("lane2", call.bundle, page, True)  # truncation is an escalation signal (ADR 0049)
            elif blocking:
                self.give_up(call.bundle, page)
            self.ask_the_rest(call)

    def ask_the_rest(self, call: Call) -> None:
        if call.later:
            self.ask(call.lane, "split", call.bundle, call.later[0], call.later[1:])

    def give_up(self, bundle: int, page: int) -> None:
        self.failed.add((bundle, page))
        self.final.pop((bundle, page), None)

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
        else:
            call.input_tokens = call.pages * config["input_tokens_per_page"]
        max_tokens = config["max_tokens"][_cap(call.kind)]
        call.reserved = reservation(call.input_tokens, max_tokens)
        self.draw(call, config)
        hold = self.values["limiter_hold"]
        call.held = call.reserved
        if hold != "reservation":
            cache = round(call.input_tokens * config["cache_write_share"])
            most = max_tokens if hold == "max_tokens" else call.output_tokens
            call.held = max(call.held, settlement(call.input_tokens, cache, most, config["weight"]))
        if call.held > config["tpm"]:
            raise ValueError(
                f"{call.lane}: one call needs {call.held} tokens and the quota is {config['tpm']} a minute"
            )
        lane.queue.append(call)
        self.admit_soon(call.lane)

    def admit_soon(self, name: str) -> None:
        """Admit once everything else due now has happened: calls that end at one instant settle before any new
        call is admitted at it."""
        self.at(self.now, lambda: self.admit(name))

    def admit(self, name: str) -> None:
        lane = self.lanes[name]
        stats = self.stats[name]
        while lane.queue:
            call = lane.queue[0]
            # The same sums as the wake-up times below, so rounding cannot leave a charge that never leaves.
            while lane.settled and lane.settled[0].ended_s + WINDOW_S <= self.now:
                lane.charged -= lane.settled.popleft().held
            while lane.admitted and lane.admitted[0] + WINDOW_S <= self.now:
                lane.admitted.popleft()
            full = lane.in_flight >= lane.config["concurrency"]
            spent = lane.charged + call.held > lane.config["tpm"]
            busy = len(lane.admitted) >= lane.config["rpm"]
            if full and lane.filled is not call:
                lane.filled = call
                stats.full += 1
            if (spent or busy) and lane.throttled is not call:
                lane.throttled = call
                stats.throttles += 1
            if full or spent or busy:
                # A full lane is woken by the next call ending, and so is a quota held by open calls alone.
                wakes = []
                if spent and lane.settled:
                    wakes.append(lane.settled[0].ended_s + WINDOW_S)
                if busy:
                    wakes.append(lane.admitted[0] + WINDOW_S)
                if wakes:
                    wake = min(wakes)
                    if lane.wake_at is None or lane.wake_at <= self.now or wake < lane.wake_at:
                        lane.wake_at = wake
                        self.at(wake, lambda: self.admit_soon(name))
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
        cut = output > maximum
        long = [] if call.kind == "sweep" else self.long_pages(call, config)
        if long and self.fit_split(call, long, config):
            cut, output = False, config["max_tokens"]["batch"]
        elif long:
            cut, output = True, maximum
            lone_wider = call.pages == 1 and call.kind in WIDE and maximum > config["max_tokens"]["batch"]
            page = (call.lane, call.bundle, call.page_ids[0])
            if lone_wider and self.share("wider", *page) < config["truncation_fits_wider_share"]:
                cut, output = False, config["max_tokens"]["batch"]
        if draw.random() < config["error_rate"]:
            call.outcome, output = "error", 0
        elif cut:
            call.outcome, output = "truncated", min(output, maximum)
        call.output_tokens = output
        call.duration_s = first_token_s + output / tokens_per_s

    def long_pages(self, call: Call, config: Mapping[str, Any]) -> list[int]:
        rate = config["truncation_rate"]
        return [page for page in call.page_ids if self.share("long", call.lane, call.bundle, page) < rate]

    def fit_split(self, call: Call, long: Sequence[int], config: Mapping[str, Any]) -> bool:
        """Whether this group is now small enough for every long page in it to be answered in full."""
        share = config["truncation_fits_split_share"]
        return call.pages <= config["truncation_fits_group_pages"] and all(
            self.share("splits", call.lane, call.bundle, page) < share for page in long
        )

    def start(self, lane: _Lane, stats: LaneStats, call: Call) -> None:
        call.admitted_s = self.now
        call.ended_s = self.now + call.duration_s
        lane.admitted.append(self.now)
        lane.charged += call.held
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
        if call.outcome != "error":
            call.settled = settlement(call.input_tokens, cache, call.output_tokens, lane.config["weight"])
        lane.charged += call.settled - call.held
        call.held = call.settled
        lane.settled.append(call)
        lane.in_flight -= 1
        lane.reserved -= call.reserved
        stats.input_tokens += call.input_tokens
        stats.output_tokens += call.output_tokens
        part = tuple(zip(call.page_ids, call.blocking, strict=True))
        if call.outcome == "ok":
            self.answered(call)
            self.ask_the_rest(call)
        elif call.outcome == "truncated":
            stats.truncations += 1
            self.cut_off(call, lane.config)
        elif call.attempt < lane.config["max_retries"]:
            stats.retries += 1
            kind = "sweep" if call.kind == "sweep" else "retry"
            self.ask(call.lane, kind, call.bundle, part, call.later, call.attempt + 1)
        else:
            for page, blocking in part:
                if blocking:
                    self.give_up(call.bundle, page)
            self.ask_the_rest(call)
        self.admit_soon(call.lane)

    # The clock before the lanes

    def cut_and_render(self) -> list[list[float]]:
        """When each page of each bundle is rendered. A worker scans and splits one bundle at a time; all the
        workers' rendering is one shared rate, handed a page at a time to each bundle that is ready in turn."""
        clock = self.values["clock"]
        free = [0.0] * clock["workers"]
        ready = []
        for bundle in sorted(range(len(self.sizes)), key=lambda b: self.uploaded[b]):
            factor = self.rng("scan", bundle).choice(clock["scan_factor_samples"])
            scan = clock["scan_s"] + clock["scan_s_per_1000_pages"] * self.sizes[bundle] / 1000
            done = max(self.uploaded[bundle], heapq.heappop(free)) + scan * factor + clock["split_s"]
            heapq.heappush(free, done)
            ready.append((done, bundle))
        waiting = deque(sorted(ready))
        rate = clock["workers"] * clock["render_pages_per_s_per_worker"]
        cost = [self.rng("render", b).choice(clock["render_factor_samples"]) / rate for b in range(len(self.sizes))]
        rendered: list[list[float]] = [[] for _ in self.sizes]
        turn: deque[int] = deque()
        now = 0.0
        while waiting or turn:
            if not turn:
                now = max(now, waiting[0][0])
            while waiting and waiting[0][0] <= now + 1e-9:  # slots are summed floats
                turn.append(waiting.popleft()[1])
            bundle = turn.popleft()
            now += cost[bundle]
            rendered[bundle].append(now)
            if len(rendered[bundle]) < self.sizes[bundle]:
                turn.append(bundle)
        return rendered

    def read(self, ocr_done: Sequence[float] | None) -> list[tuple[float, float]]:
        """Queue every page's arrival in lane 1; returns when each bundle's first and last page can be seen."""
        if ocr_done is not None:
            for bundle in range(len(self.sizes)):
                for page, time in enumerate(ocr_done):
                    self.at(time, self.arrival(bundle, page))
            return [(min(ocr_done), max(ocr_done))] * len(self.sizes)
        clock = self.values["clock"]
        rendered = self.cut_and_render()
        size = clock["ocr_pages_per_request"]
        requests = sorted(
            (rendered[bundle][min(first + size, pages) - 1], bundle, first)
            for bundle, pages in enumerate(self.sizes)
            for first in range(0, pages, size)
        )
        slot = 0.0
        for ready, bundle, first in requests:
            # One submission rate is shared by every bundle.
            submitted = max(ready, slot)
            slot = submitted + 1.0 / clock["ocr_submit_per_s"]
            done = submitted + self.rng("ocr", bundle, first).choice(clock["ocr_latency_samples_s"])
            for page in range(first, min(first + size, self.sizes[bundle])):
                self.at(done, self.arrival(bundle, page))
        return [(times[0], times[-1]) for times in rendered]

    def arrival(self, bundle: int, page: int) -> Callable[[], None]:
        return lambda: self.buffer("lane1", bundle, page, True)


def simulate(
    values: Mapping[str, Any],
    *,
    pages: int,
    seed: int,
    bundles: int = 1,
    ocr_done: Sequence[float] | None = None,
    behind: tuple[int, float] | None = None,
) -> Result:
    """One run. `ocr_done` replaces scan, split, render and OCR with one arrival time per page. `behind` adds one
    more bundle of that many pages, uploaded that many seconds after the others; every bundle's times are counted
    from its own upload."""
    if ocr_done is not None and (len(ocr_done) != pages or behind is not None):
        raise ValueError("ocr_done needs one time per page, and no bundle behind")
    sizes = [pages] * bundles + ([behind[0]] if behind else [])
    uploaded = [0.0] * bundles + ([behind[1]] if behind else [])
    run = _Run(values, seed, sizes, uploaded)
    seen = run.read(ocr_done)
    while run.events:
        run.now, _, action = heapq.heappop(run.events)
        action()

    clock = values["clock"]
    completion, first_checked = [], []
    for bundle, size in enumerate(sizes):
        after = clock["copies_s_per_1000_pages"] * size / 1000 + clock["gaps_s"] + clock["missing_documents_s"]
        checked = [time for (b, _), time in run.final.items() if b == bundle]
        # A bundle's clock stops when its last call ends, whether the pages passed or were given up.
        ends = [c.ended_s for c in run.calls if c.bundle == bundle and any(c.blocking)]
        completion.append(max(ends) + clock["persist_s"] + after - uploaded[bundle])
        first_checked.append(min(checked) + clock["persist_s"] - uploaded[bundle] if checked else completion[-1])
    deadline = values["deadline_s"]
    late = sum(1 for (b, _), time in run.final.items() if time + clock["persist_s"] - uploaded[b] > deadline)
    return Result(
        pages=sum(sizes),
        pages_checked=len(run.final),
        pages_failed=len(run.failed),
        unfinished_at_deadline=late + len(run.failed),
        first_page_s=[first - uploaded[b] for b, (first, _) in enumerate(seen)],
        visible_s=[last - uploaded[b] for b, (_, last) in enumerate(seen)],
        first_checked_s=first_checked,
        completion_s=completion,
        lanes=run.stats,
        calls=run.calls,
    )
