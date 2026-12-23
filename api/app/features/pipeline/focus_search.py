"""Runs one search of focused review over the entries of a sort and remembers which it could look at (decision 0048).

A search that fails on an entry leaves that entry out: it is counted as not covered, so the run record says `partial`
or `failed`, and an earlier raise for it stays. Only the kind of error is logged (rule 6).
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from collections.abc import Callable
from typing import cast

from app.core.contracts.focus import RouteKey
from app.features.pipeline.focus import Entry, Raise

log = logging.getLogger(__name__)


class EntrySearch:
    """`look` is None when the search is off: it covers nothing and raises nothing."""

    def __init__(self, route: RouteKey, look: Callable[[Entry], tuple[Raise, ...]] | None) -> None:
        self.route = route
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
