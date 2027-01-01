"""Slice A, the bundle pipeline: scanning, splitting, reading and sorting an uploaded bundle.

Importing this package registers its job kinds on the app's registry, subscribes to
`DocumentUploaded` and fills the `process_pages` and `extract_page_text` entry points. `mount_on(app)` adds its routes.
"""

from __future__ import annotations

import dataclasses
import os

from fastapi import FastAPI
from psycopg import AsyncConnection

from app.core import jobs, sandbox
from app.core.config import sandbox_settings
from app.core.contracts.events import DocumentUploaded, events
from app.core.contracts.fact_dates import register_resolve_fact_event_date
from app.core.contracts.focus import READ_FOCUS
from app.core.contracts.pipeline import (
    PROCESS_BUNDLE,
    PROCESS_PAGES,
    register_extract_page_text,
    register_process_pages,
)
from app.core.jobs import QUEUE_ROW_MAY_RESUME, RESUMABLE_PAUSES
from app.features.pipeline import date_repair, record_gaps_reader, repo, wiring
from app.features.pipeline.focus_job import SCORE_FOCUS, score_focus
from app.features.pipeline.focus_read_job import read_focus_entries
from app.features.pipeline.router import pipeline_router
from app.features.pipeline.service import (
    COMPARE_COPIES,
    EXTRACT_ENTRIES,
    PURGE_QUARANTINED,
    READ_PAGE_BATCH,
    RECONCILE_REVIEW,
    REPAIR_FACT_DATES,
    REPROCESS_CASE,
    RETRY_UNREAD_PAGES,
    SCAN_DOCUMENT,
    compare_copies,
    extract_entries,
    process_bundle,
    purge_quarantined,
    queue_page_text,
    queue_pages,
    read_page_batch,
    reconcile_review,
    repair_fact_dates,
    reprocess_case,
    retry_unread_pages,
    scan_document,
)

SANDBOX_PREWARM = ("app.features.pipeline.parsing",)  # what a parser child imports as it starts (the worker's list)
API_SANDBOX_CHILDREN = 2  # the API cuts a page now and then (the split route); the worker holds the bulk pool

__all__ = ["mount_on", "pipeline_router", "record_gaps_reader", "register", "wiring"]


async def on_startup(app: FastAPI) -> None:
    """The split route runs its cut in the parser sandbox, so the API starts it now with the parsing module
    imported: the first split does not wait for a child to start and load the pipeline."""
    cfg = sandbox_settings()
    await sandbox.start(
        dataclasses.replace(cfg, pool_size=min(cfg.pool_size, API_SANDBOX_CHILDREN)), prewarm=SANDBOX_PREWARM
    )


async def heal_runs(conn: AsyncConnection) -> None:
    """The housekeeping round for page-batch runs: re-queue what lost its queue row, wake parents, fire the next run
    (`app.pipeline_heal_runs`). The codes that may resume are the worker's own list."""
    await repo.heal_runs(conn, sorted(RESUMABLE_PAUSES))


async def settle_cases(conn: AsyncConnection) -> None:
    """Opens the cases whose bundle job ended without doing so (`app.pipeline_settle_cases`). `resuming` and
    `busy_processing` are pauses that carry on too."""
    await repo.settle_cases(conn, sorted(QUEUE_ROW_MAY_RESUME))


def register(registry: jobs.JobRegistry) -> None:
    registry.kind(SCAN_DOCUMENT, interactive=True)(scan_document)
    registry.kind(PROCESS_BUNDLE)(process_bundle)
    registry.kind(READ_PAGE_BATCH, changes_case=False)(read_page_batch)
    registry.sweep("pipeline_heal_runs")(heal_runs)
    registry.sweep("pipeline_settle_cases")(settle_cases)
    registry.kind(PROCESS_PAGES)(process_bundle)
    registry.kind(REPROCESS_CASE)(reprocess_case)
    registry.kind(REPAIR_FACT_DATES)(repair_fact_dates)
    registry.kind(COMPARE_COPIES)(compare_copies)
    registry.kind(RECONCILE_REVIEW, runs_on_hold=True)(reconcile_review)

    async def queue_copy_compares(conn: AsyncConnection) -> None:
        await repo.queue_copy_compares(conn, registry.queue_for(COMPARE_COPIES), os.environ.get("CODE_VERSION") or None)

    registry.sweep("pipeline_compare_copies")(queue_copy_compares)
    registry.kind(EXTRACT_ENTRIES)(extract_entries)
    registry.kind(SCORE_FOCUS)(score_focus)
    registry.kind(READ_FOCUS, changes_case=False)(read_focus_entries)
    registry.kind(RETRY_UNREAD_PAGES)(retry_unread_pages)
    registry.schedule(PURGE_QUARANTINED)(purge_quarantined)


def mount_on(app: FastAPI) -> None:
    from app.main import mount

    mount(app, pipeline_router)


@events.subscribe_in_transaction(DocumentUploaded)
async def queue_scan(conn: AsyncConnection, event: DocumentUploaded) -> None:
    """Completing an upload queues its virus scan in the same transaction; later records join the
    next bundle version (shared by every file appended before processing reaches them)."""
    if event.appended:
        await repo.join_next_version(conn, event.case_id, event.document_id)
    await wiring.registry().enqueue(conn, event.case_id, SCAN_DOCUMENT)


if SCAN_DOCUMENT not in jobs.registry.kinds:
    register(jobs.registry)
register_process_pages(queue_pages)
register_extract_page_text(queue_page_text)
register_resolve_fact_event_date(date_repair.resolve_fact_event_date)
