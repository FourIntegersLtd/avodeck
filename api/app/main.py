"""App factory: error handlers, the foundation routers and each slice's router (`app.features`)."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI

from app.core import logs, metrics, sandbox
from app.core.auth.supabase import SupabaseAuth
from app.core.config import (
    ConfigError,
    DatabaseSettings,
    auth_settings,
    cell_settings,
    database_settings,
    listen_url,
    local_mfa_skip,
    rate_settings,
    sse_settings,
    worker_wake_urls,
)
from app.core.contracts.reading import PageReadLog
from app.core.contracts.today import NeedsYouRegistry
from app.core.contracts.today import needs_you as default_needs_you
from app.core.cors import Cors
from app.core.crypto import CaseCrypto, key_provider_from_env
from app.core.db import Database
from app.core.email import Mailer, mail_configured
from app.core.email_live import mailer_from_env
from app.core.errors import install_error_handlers
from app.core.features import DEFAULT_PACKAGE as DEFAULT_FEATURES
from app.core.features import feature_routers, start_features
from app.core.notify import CaseNotifier
from app.core.packs import PackLibrary, default_library
from app.core.rate_limits import StreamCap
from app.core.routes.account import account_public, account_router
from app.core.routes.auth import auth_password, auth_pending, auth_public, auth_signed_in, auth_status
from app.core.routes.case_events import case_events_router
from app.core.routes.cases import cases_router
from app.core.routes.cell import cell_public_router
from app.core.routes.dictation import dictation_socket, transcripts_router
from app.core.routes.focus import focus_router
from app.core.routes.help import help_router
from app.core.routes.jobs import HEARTBEAT_SECONDS, JOB_STREAM_SECONDS, jobs_router
from app.core.routes.legal import legal_router
from app.core.routes.me import me_router
from app.core.routes.notifications import notifications_router
from app.core.routes.ops import ops_router
from app.core.routes.packs import case_pack_router, packs_router
from app.core.routes.support import support_router
from app.core.routes.today import today_router
from app.core.routes.uploads import uploads_router
from app.core.scan import ScannerWake, scanner_from_env
from app.core.speech import SpeechClient
from app.core.storage import CaseFileStorage, storage_settings
from app.core.wake import WakeWorkersMiddleware, WorkerWaker
from app.features.pipeline import pipeline_router
from app.features.reader.focus_words import register_add_focus_word
from app.features.reader.log import ReaderPageReadLog
from app.features.report.routes_colleague import colleague_router
from app.features.setup.routes_focus import add_focus_words
from app.features.trial.routes_webhook import webhook_router as esign_webhook_router

# Slice B's read log is the app's own; a test passing `page_reads=None` gets a gate that stays shut.
READER_LOG = ReaderPageReadLog()
# Slice B's spot check asks for words to be added and slice C owns them; only this root may join the two.
register_add_focus_word(add_focus_words)


def _origins(app: FastAPI, settings: object | None) -> None:
    """Put the cell's allowed web origins on app state: the one source of truth for CORS and the
    origin checks, with `app_origin` kept as the one used to build links."""
    app.state.app_origins = tuple(getattr(settings, "app_origins", ()) or ())
    app.state.app_origin = getattr(settings, "app_origin", None)
    app.state.cookie_domain = getattr(settings, "cookie_domain", None)


def api_database(settings: DatabaseSettings) -> Database:
    """One API process's pool (`API_DB_POOL_MAX`; each process has its own): fails fast when busy (503 `busy`)
    rather than queueing. The worker's has no such limits."""
    return Database(
        settings.url,
        min_size=None if settings.api_pool_min is None else min(settings.api_pool_min, settings.api_pool_max),
        max_size=settings.api_pool_max,
        max_idle=settings.api_max_idle_seconds,
        acquire_timeout=settings.acquire_timeout_seconds,
        max_waiting=settings.max_waiting,
        statement_timeout_ms=settings.statement_timeout_ms,
    )


def create_app(
    *,
    database: Database | None = None,
    region: str | None = None,
    auth: SupabaseAuth | None = None,
    mailer: Mailer | None = None,
    packs: PackLibrary | None = None,
    storage: CaseFileStorage | None = None,
    crypto: CaseCrypto | None = None,
    speech: SpeechClient | None = None,
    needs_you: NeedsYouRegistry | None = None,
    page_reads: PageReadLog | None = READER_LOG,
    features: str = DEFAULT_FEATURES,
) -> FastAPI:
    """A bad `DEV_SKIP_MFA` stops the app being built (ConfigError), so no request ever meets it.

    Without a database, region or Supabase Auth they are read from the environment at start-up.

    Storage and case encryption are also read from the environment when not passed; if the cell is
    missing them, file routes answer 503 until it has them. Speech has no live client yet (no cloud
    accounts): without one, dictation answers `speech_unavailable` and the expert types.

    Without a mailer, mail goes to the in-memory stand-in (`OutboxMailer`) unless the cell has a Resend key
    (then `EMAIL_FROM` is required, or start-up fails).
    Today lists the "needs you" items registered on `needs_you` (the app's own registry unless a test
    passes one). `page_reads` is slice B's read log unless a test passes another; with `None` the
    blind-read gate stays shut (rule 3).
    Packs load here, not in the lifespan: an invalid pack stops the app being built at all.
    Each slice's router under `features` (`app.features.<name>.router`) is mounted with `mount()`.
    """
    local_mfa_skip()  # refuses a bad DEV_SKIP_MFA here, once, so per-request reads never raise

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned: Database | None = None
        scanner = scanner_from_env()  # no scanner configured ends start-up now, not at the first upload
        owned_waker: ScannerWake | None = None
        if getattr(app.state, "scan_waker", None) is None:
            owned_waker = app.state.scan_waker = ScannerWake(scanner)
        if app.state.region is None:
            app.state.region = cell_settings().region
        dsn = os.environ.get("SENTRY_DSN", "").strip()
        if dsn:
            logs.init_sentry(dsn, environment=os.environ.get("SENTRY_ENVIRONMENT", app.state.region))
        if app.state.auth is None:
            app.state.auth = SupabaseAuth(auth_settings())
            _origins(app, app.state.auth.settings)
        if app.state.database is None:
            owned = api_database(database_settings())
            await owned.open()
            app.state.database = owned
        owned_storage: CaseFileStorage | None = None
        if app.state.storage is None:
            try:
                owned_storage = CaseFileStorage(storage_settings())
            except ConfigError:
                owned_storage = None
            app.state.storage = owned_storage
        if app.state.crypto is None:
            try:
                app.state.crypto = CaseCrypto(key_provider_from_env())
            except ConfigError:
                app.state.crypto = None
        if app.state.storage is not None:
            try:
                await app.state.storage.ensure_bucket()
            except Exception as exc:  # noqa: BLE001 - start-up goes on; file routes answer for themselves
                logging.getLogger(__name__).warning("storage bucket check failed: %s", type(exc).__name__)
        owned_notifier: CaseNotifier | None = None
        if app.state.case_notifier is None and (url := listen_url()) is not None:
            # One dedicated LISTEN connection per process (not from the pool): live streams are pushed, not polled.
            owned_notifier = CaseNotifier(url)
            await owned_notifier.start()
            app.state.case_notifier = owned_notifier
        lag = asyncio.create_task(metrics.sample_loop_lag())
        try:
            await start_features(features, app)  # each slice's `on_startup(app)`, database ready
            waker.poke()  # a visitor woke the API: wake the workers too
            yield
        finally:
            lag.cancel()
            await waker.aclose()
            if owned_waker is not None:
                app.state.scan_waker = None
                await owned_waker.aclose()
            await sandbox.stop()  # no parser child outlives the API (F-h); a no-op when none was started
            if owned_notifier is not None:
                app.state.case_notifier = None
                await owned_notifier.stop()
            if owned_storage is not None:
                await owned_storage.aclose()
            if owned is not None:
                await owned.close()

    waker = WorkerWaker(worker_wake_urls())  # WORKER_WAKE_URLS unset: it does nothing
    app = FastAPI(title="Avodeck API", lifespan=lifespan)
    app.state.worker_waker = waker
    app.state.database = database
    app.state.region = region
    app.state.auth = auth
    _origins(app, auth.settings if auth is not None else None)
    app.state.mailer = mailer if mailer is not None else mailer_from_env()
    # Mail that is only a convenience (support's set-password link) is skipped when no mail service is set up.
    app.state.mail_configured = mailer is not None or mail_configured()
    app.state.packs = packs if packs is not None else default_library()
    app.state.storage = storage
    app.state.crypto = crypto
    app.state.speech = speech
    app.state.needs_you = needs_you if needs_you is not None else default_needs_you
    app.state.page_reads = page_reads
    app.state.job_poll_seconds = 1.0  # how often a progress stream looks at its job
    # Then the stream ends and the browser reconnects, under Railway's idle close; the heartbeat keeps a
    # quiet stream from looking silent to the edge (ADR 0031).
    app.state.job_stream_seconds = JOB_STREAM_SECONDS
    app.state.job_heartbeat_seconds = HEARTBEAT_SECONDS
    app.state.case_notifier = None  # set by the lifespan when DATABASE_URL_LISTEN is set; None keeps the timed loop
    app.state.sse_safety_poll_seconds = sse_settings().safety_poll_seconds
    limits = rate_settings()  # per-person limits (scalability PR 12): requests per endpoint, open streams
    app.state.api_rate_per_minute = limits.per_minute
    app.state.api_max_streams_per_person = limits.streams_per_person
    app.state.stream_cap = StreamCap(limits.streams_per_person)
    logs.configure(app.state.packs.identifier_finders())
    app.add_middleware(logs.RequestLog)
    app.add_middleware(WakeWorkersMiddleware, waker=waker)
    # Added last, so it is outermost: a preflight is answered before the session, CSRF and transaction
    # machinery, and every response carries its CORS headers however it was produced.
    app.add_middleware(Cors)
    install_error_handlers(app)
    routers = (
        cell_public_router,
        ops_router,
        auth_public,
        auth_pending,
        auth_status,
        auth_signed_in,
        auth_password,
        account_public,
        account_router,
    )
    files = (uploads_router, jobs_router, case_events_router, transcripts_router, dictation_socket)
    people = (me_router, help_router, today_router, notifications_router, focus_router, support_router, legal_router)
    slices = (pipeline_router, colleague_router, esign_webhook_router)  # public: token- or signature-gated
    for r in (*routers, *people, cases_router, packs_router, case_pack_router, *files, *slices):
        mount(app, r)
    for r in feature_routers(features):
        mount(app, r)
    return app


def mount(app: FastAPI, router: APIRouter) -> None:
    """Add a router's routes to the app itself, not as a lazily included router.

    FastAPI includes routers lazily, so `app.routes` would not list their routes and the rule 9
    guard (tests/guards/test_foundation_case_routes.py) could not see them. Every slice's router
    is mounted with this.
    """
    app.router.routes.extend(router.routes)
    mark_changed = getattr(app.router, "_mark_routes_changed", None)
    if mark_changed is not None:
        mark_changed()


app = create_app()
