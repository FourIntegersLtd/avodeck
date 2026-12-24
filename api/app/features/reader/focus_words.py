"""Adding words from the spot check (decisions 0039 and 0048): the setup slice owns the words, the reader only asks.

A "relevant" answer in the spot check offers to add a word. The words wait on the draw and go to setup together once
the check is finished, in one call, so one check makes one new focus version, one sort and one fresh draw. Until setup
registers its implementation here the routes say it is not available (503). Tests stand in for it with
`add_focus_word_entry.override(...)`.
"""

from __future__ import annotations

import uuid
from typing import Protocol

from psycopg import AsyncConnection

from app.core.contracts.pipeline import EntryPoint, EntryPointMissing


class AddFocusWord(Protocol):
    async def __call__(
        self,
        conn: AsyncConnection,
        case_id: uuid.UUID,
        person_id: uuid.UUID,
        terms: tuple[str, ...],
        /,
        *,
        seen: str | None = None,
    ) -> int:
        """The new focus version number: every word goes into that one version, with the issues as they stand. `seen`
        is the fingerprint of the issues the expert was shown; when they have changed since, it is refused (409
        `focus_changed`) and nothing is added."""
        ...


add_focus_word_entry: EntryPoint[AddFocusWord] = EntryPoint("reader.add_focus_word")


def register_add_focus_word(fn: AddFocusWord) -> AddFocusWord:
    return add_focus_word_entry.register(fn)


def can_add_focus_word() -> bool:
    """Whether setup has registered its implementation (the spot check offers to add a word only then)."""
    try:
        add_focus_word_entry.get()
    except EntryPointMissing:
        return False
    return True
