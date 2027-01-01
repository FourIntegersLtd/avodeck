"""Which entries and which issues go in each screening call (ninth review 6, seventh review D).

Pure functions. Sizes are token counts from a function the caller gives; nothing here estimates them, reads an
entry or logs anything (rule 6), and nothing is country-specific (rule 11). An entry is never cut: its words are
its provenance, so one too large for a call of its own is handed back.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Any

from app.core.config import ConfigError, FocusBatchSettings


@dataclass(frozen=True)
class Batch[E, I]:
    """One call: a group of issues and the entries asked about them, in key order."""

    issues: tuple[I, ...]
    entries: tuple[E, ...]


@dataclass(frozen=True)
class Plan[E, I]:
    """Every call, group by group, and the entries too long to be asked about at all."""

    batches: tuple[Batch[E, I], ...]
    too_long: tuple[E, ...]


@dataclass(frozen=True)
class Split[E, I]:
    """What to do with a call whose answer was cut short: ask `retry`; `failed` cannot be made smaller."""

    retry: tuple[Batch[E, I], ...]
    failed: tuple[E, ...]


def output_bound(issue_count: int, settings: FocusBatchSettings) -> int:
    """The most tokens one entry's answer can take."""
    return settings.output_base_tokens + settings.output_tokens_per_issue * issue_count


def entries_per_call(issue_count: int, settings: FocusBatchSettings) -> int:
    """How many entries' longest answers fit in one answer, never more than the maximum. 0: not even one."""
    budget = settings.output_cap * (100 - settings.output_margin_percent) // 100
    return min(settings.max_entries, budget // output_bound(issue_count, settings))


def issue_groups[I](issues: Sequence[I], size: int) -> list[tuple[I, ...]]:
    return [tuple(issues[start : start + size]) for start in range(0, len(issues), size)]


def plan[E, I](
    entries: Iterable[E],
    issues: Sequence[I],
    count: Callable[[E], int],
    settings: FocusBatchSettings,
    *,
    key: Callable[[E], Any],
) -> Plan[E, I]:
    """The calls for `entries` against `issues`; `count` gives the tokens of one entry's request text.

    Entries are taken in order of `key`, which must differ for every entry, so the order they arrive in never
    changes the plan and a job that is retried asks the same calls. Issues keep the order given.
    A setting under which a full group leaves room for no entry is refused, however few issues this case has."""
    if entries_per_call(settings.group_size, settings) < 1:
        raise ConfigError(
            "no entry's answer fits: raise FOCUS_BATCH_OUTPUT_CAP_TOKENS or lower FOCUS_BATCH_ISSUE_GROUP_SIZE"
        )
    if not issues:
        return Plan((), ())
    ordered = sorted(((key(entry), entry) for entry in entries), key=lambda pair: pair[0])
    if any(before[0] == after[0] for before, after in pairwise(ordered)):
        raise ValueError("two entries have the same key")
    sized: list[tuple[E, int]] = []
    too_long: list[E] = []
    for _, entry in ordered:
        tokens = count(entry)
        if tokens < 0:
            raise ValueError("an entry's token count is negative")
        if tokens > settings.entry_ceiling:
            too_long.append(entry)
        else:
            sized.append((entry, tokens))
    batches: list[Batch[E, I]] = []
    for group in issue_groups(issues, settings.group_size):
        most = entries_per_call(len(group), settings)
        current: list[E] = []
        total = 0
        for entry, tokens in sized:
            if current and (len(current) >= most or total + tokens > settings.input_limit):
                batches.append(Batch(group, tuple(current)))
                current, total = [], 0
            current.append(entry)
            total += tokens
        if current:
            batches.append(Batch(group, tuple(current)))
    return Plan(tuple(batches), tuple(too_long))


def split[E, I](batch: Batch[E, I]) -> Split[E, I]:
    """Halve a call whose answer was cut short. A call of one has failed: the caller records an obligation."""
    if len(batch.entries) < 2:
        return Split((), batch.entries)
    half = (len(batch.entries) + 1) // 2
    return Split((Batch(batch.issues, batch.entries[:half]), Batch(batch.issues, batch.entries[half:])), ())
