"""The bundle pipeline's entry points (slice A implements them; B and G call them).

Queue with `registry.enqueue(conn, case_id, PROCESS_BUNDLE)` (whole bundle) or `PROCESS_PAGES`
(appended pages only). Pages keep their numbers forever; appended pages continue from the last.

Typed entry point: slice A registers its implementation with `@register_process_pages`; slices B
(rotation, transcription) and G (new records) call `await process_pages(conn, case_id, page_ids)`
without importing slice A. It queues the work on the caller's connection and returns the job ID.

`extract_page_text(conn, case_id, page_id)`: slice B calls it after the expert types out a page the
computer couldn't read. Slice A registers it with `@register_extract_page_text`: it queues a job that
splits `pages.transcribed_by_expert_text` into `ocr_words` with `source = 'expert'`, strips identifiers,
runs extraction on those words only and checks provenance against them; new facts start `suggested`.

`pages.transcribed_by_expert_text` is sealed with the case key like every OCR word: slice B writes it
with `CaseCrypto.encrypt(conn, case_id, text.encode(), purpose=transcription_purpose(page_id))` and
slice A opens it with the same purpose. It is never stored or logged as plain text.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Coroutine, Iterator, Sequence
from contextlib import contextmanager
from typing import Any, Protocol

from psycopg import AsyncConnection

PROCESS_BUNDLE = "process_bundle"
PROCESS_PAGES = "process_pages"
EXTRACT_PAGE_TEXT = "extract_page_text"


def transcription_purpose(page_id: uuid.UUID) -> str:
    """The purpose the expert's typed page text is sealed under, so it cannot be moved to another page."""
    return f"pages/{page_id}/transcribed_by_expert_text"


class ProcessPages(Protocol):
    def __call__(
        self, conn: AsyncConnection, case_id: uuid.UUID, page_ids: Sequence[uuid.UUID]
    ) -> Coroutine[Any, Any, uuid.UUID]: ...


class ExtractPageText(Protocol):
    def __call__(
        self, conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID
    ) -> Coroutine[Any, Any, uuid.UUID]: ...


class EntryPointMissing(LookupError):
    """Nothing implements this entry point yet."""


class EntryPointTaken(RuntimeError):
    """Another implementation is already registered for this entry point."""


class EntryPoint[F: Callable[..., Any]]:
    """One slot that exactly one slice fills."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._impl: F | None = None

    def register(self, fn: F) -> F:
        if self._impl is not None and self._impl is not fn:
            raise EntryPointTaken(f"{self.name} is already implemented")
        self._impl = fn
        return fn

    @property
    def registered(self) -> bool:
        return self._impl is not None

    def get(self) -> F:
        if self._impl is None:
            raise EntryPointMissing(f"{self.name} is not implemented")
        return self._impl

    @contextmanager
    def override(self, fn: F) -> Iterator[F]:
        """For tests: use `fn` for the duration, then restore what was there."""
        previous, self._impl = self._impl, fn
        try:
            yield fn
        finally:
            self._impl = previous


process_pages_entry: EntryPoint[ProcessPages] = EntryPoint(PROCESS_PAGES)


def register_process_pages(fn: ProcessPages) -> ProcessPages:
    return process_pages_entry.register(fn)


async def process_pages(conn: AsyncConnection, case_id: uuid.UUID, page_ids: Sequence[uuid.UUID]) -> uuid.UUID:
    return await process_pages_entry.get()(conn, case_id, page_ids)


extract_page_text_entry: EntryPoint[ExtractPageText] = EntryPoint(EXTRACT_PAGE_TEXT)


def register_extract_page_text(fn: ExtractPageText) -> ExtractPageText:
    return extract_page_text_entry.register(fn)


async def extract_page_text(conn: AsyncConnection, case_id: uuid.UUID, page_id: uuid.UUID) -> uuid.UUID:
    return await extract_page_text_entry.get()(conn, case_id, page_id)
