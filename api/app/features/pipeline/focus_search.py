"""Runs one search of focused review over the entries of a sort and remembers which it could look at (decision 0048).

A search that fails on an entry leaves that entry out: it is counted as not covered, so the run record says `partial`
or `failed`, and an earlier raise for it stays. Only the kind of error is logged (rule 6).

`RankedSearch` is the same for a search that compares all entries with each other before the first one is sorted.
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from collections.abc import Callable, Collection, Mapping
from datetime import UTC, datetime
from typing import cast

from app.core.contracts.focus import RouteKey
from app.features.pipeline.focus import Entry, Raise

log = logging.getLogger(__name__)


class EntrySearch:
    """`look` is None when the search is off: it covers nothing and raises nothing."""

    model_id: str | None = None

    def __init__(self, route: RouteKey, look: Callable[[Entry], tuple[Raise, ...]] | None) -> None:
        self.route = route
        self.started_at = datetime.now(UTC)
        self._look = look
        self._covered: set[uuid.UUID] = set()
        self._errors: Counter[str] = Counter()

    @property
    def covered(self) -> set[uuid.UUID] | None:
        return None if self._look is None else self._covered

    def raises(self, entry: Entry) -> tuple[Raise, ...]:
        if self._look is None or not entry.words:
            return ()
        try:
            found = self._look(entry)
        except Exception as exc:
            self._errors[type(exc).__name__] += 1
            return ()
        self._covered.add(cast(uuid.UUID, entry.entry_id))
        return found

    def report_errors(self, case_id: uuid.UUID) -> None:
        for kind, count in sorted(self._errors.items()):
            log.warning("the %s search left out %d entries of case %s: %s", self.route, count, case_id, kind)


class RankedSearch(EntrySearch):
    """`found`: what it raises for each entry. `covered`: the entries it could compare."""

    def __init__(
        self,
        route: RouteKey,
        found: Mapping[uuid.UUID, tuple[Raise, ...]],
        covered: Collection[uuid.UUID],
        *,
        started_at: datetime,
        model_id: str,
    ) -> None:
        super().__init__(route, None)
        self._found = found
        self._covered = set(covered)
        self.started_at = started_at
        self.model_id = model_id

    @property
    def covered(self) -> set[uuid.UUID]:
        return self._covered

    def raises(self, entry: Entry) -> tuple[Raise, ...]:
        return self._found.get(cast(uuid.UUID, entry.entry_id), ())
