"""Adding a word from the spot check (decision 0039): the setup slice owns the words, the reader only asks.

A "relevant" answer in the spot check offers to add a word. The setup slice makes the next focus version and queues
the scoring; until it registers its implementation here the route says it is not available (503). Tests stand in
for it with `add_focus_word_entry.override(...)`.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

from psycopg import AsyncConnection

from app.core.contracts.pipeline import EntryPoint, EntryPointMissing

AddFocusWord = Callable[[AsyncConnection, uuid.UUID, uuid.UUID, str], Awaitable[int]]
"""`(conn, case_id, person_id, term) -> the new focus version number`."""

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
