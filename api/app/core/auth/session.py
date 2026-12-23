"""Device sessions (architecture 9, Login).

The browser holds two cookies: `av_session`, a random token (httpOnly, Secure, SameSite=Strict),
and `av_csrf`, a second random token the web app copies into the `X-CSRF-Token` header on every
state-changing request (double submit). The database keeps only the SHA-256 of each. A session
ends after 30 minutes without activity or 12 hours after sign-in. MFA completed in the last
10 minutes (`aal2`) is the step-up that risky actions need (rule 10).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Request, Response
from psycopg import AsyncConnection

from app.core.auth.supabase import AuthTokens
from app.core.config import ConfigError, local_mfa_skip
from app.core.crypto import CiphertextInvalid, cell_secret_box
from app.core.db import Database
from app.core.errors import ApiError

SESSION_COOKIE = "av_session"
CSRF_COOKIE = "av_csrf"
CSRF_HEADER = "x-csrf-token"
IDLE_TIMEOUT = timedelta(minutes=30)
MAX_AGE = timedelta(hours=12)
STEP_UP_WINDOW = timedelta(minutes=10)
DEVICE_LABEL_MAX = 120


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def email_target(email: str) -> str:
    """How an audit row names an address it may not store."""
    return "email:" + digest(email.strip().lower())


def not_signed_in() -> ApiError:
    return ApiError("not_signed_in", "Please sign in.", 401)


@dataclass(frozen=True)
class Session:
    id: uuid.UUID
    person_id: uuid.UUID
    email: str = field(repr=False)
    full_name: str | None = field(repr=False)
    csrf_hash: str = field(repr=False)
    aal: str
    mfa_enrolled: bool
    mfa_verified_at: datetime | None
    last_seen_at: datetime
    auth_access_token: str | None = field(repr=False)
    auth_refresh_token: str | None = field(repr=False)
    auth_expires_at: datetime | None
    must_change_password: bool = False  # signed in with a temporary password from support (ADR 0024)

    @property
    def mfa_complete(self) -> bool:
        return self.aal == "aal2" and self.mfa_enrolled

    @property
    def step_up_until(self) -> datetime | None:
        if not self.mfa_complete or self.mfa_verified_at is None:
            return None
        return self.mfa_verified_at + STEP_UP_WINDOW

    @property
    def stepped_up(self) -> bool:
        until = self.step_up_until
        return until is not None and until > datetime.now(UTC)

    def csrf_matches(self, token: str | None) -> bool:
        return bool(token) and hmac.compare_digest(digest(token or ""), self.csrf_hash)


async def resolve(database: Database, token: str | None, *, touch: bool) -> Session:
    """The session behind the cookie; 401 `not_signed_in` or `session_expired` otherwise."""
    if not token:
        raise not_signed_in()
    # One round trip: the lookup (and its touch, inside the function) in its own anonymous transaction.
    row = await database.anonymous_one(RESOLVE_SQL, resolve_args(token, touch=touch))
    outcome = from_row(row)
    if isinstance(outcome, ApiError):
        raise outcome
    return outcome


RESOLVE_SQL = "select * from app.session_resolve(%s, %s, %s, %s)"


def resolve_args(token: str, *, touch: bool) -> tuple[str, timedelta, timedelta, bool]:
    return digest(token), IDLE_TIMEOUT, MAX_AGE, touch


def _mfa_skipped() -> bool:
    """`DEV_SKIP_MFA`, read per request. A bad value is refused once when the app is built (`create_app`), so
    here it never raises: a request is not turned into a 500, and the code step stays on."""
    try:
        return local_mfa_skip()
    except ConfigError:
        return False


def from_row(row: tuple[Any, ...] | None) -> Session | ApiError:
    """What `app.session_resolve` returned: the session, or the error to answer with (returned, not raised,
    so a caller inside a transaction can still commit what the function wrote)."""
    if row is None:
        return not_signed_in()
    *fields, state = row
    if state == "expired":
        return ApiError("session_expired", "Your session has ended. Please sign in again.", 401)
    if state != "active":
        return not_signed_in()
    session = Session(*fields)
    if _mfa_skipped():
        session = replace(session, aal="aal2", mfa_enrolled=True, mfa_verified_at=datetime.now(UTC))
    return replace(
        session,
        auth_access_token=_open(session.auth_access_token, "access", session.person_id),
        auth_refresh_token=_open(session.auth_refresh_token, "refresh", session.person_id),
    )


def _seal(token: str | None, kind: str, person_id: uuid.UUID) -> str | None:
    """Supabase Auth tokens are stored sealed (core/crypto.py), bound to their kind and person."""
    if token is None:
        return None
    return cell_secret_box().seal(token, purpose=f"session.auth_{kind}", subject=str(person_id))


def _open(sealed: str | None, kind: str, person_id: uuid.UUID) -> str | None:
    if sealed is None:
        return None
    try:
        return cell_secret_box().open(sealed, purpose=f"session.auth_{kind}", subject=str(person_id))
    except CiphertextInvalid:
        return None  # sealed under another key: the person signs in again when it is needed


def current_session(request: Request) -> Session:
    session = getattr(request.state, "session", None)
    if not isinstance(session, Session):
        raise RuntimeError("the session is only available on routes built with app.core.http.router()")
    return session


_BROWSERS = (
    ("Edge", ("Edg/", "EdgA/", "EdgiOS/")),
    ("Opera", ("OPR/",)),
    ("Firefox", ("Firefox/", "FxiOS/")),
    ("Chrome", ("Chrome/", "CriOS/")),
    ("Safari", ("Safari/",)),
)  # order matters: most browsers also claim to be the ones below them
_MACHINES = (
    ("iPad", "iPad"),
    ("iPhone", "iPhone"),
    ("Android", "Android"),
    ("Windows", "Windows"),
    ("Mac OS X", "Mac"),
    ("CrOS", "Chromebook"),
    ("Linux", "Linux"),
)


def readable_device(agent: str) -> str:
    """ "Chrome on Mac" for a browser's own long string; anything else is kept, cut to fit."""
    if not agent.startswith("Mozilla/"):
        return agent[:DEVICE_LABEL_MAX]
    browser = next((name for name, marks in _BROWSERS if any(m in agent for m in marks)), None)
    machine = next((name for mark, name in _MACHINES if mark in agent), None)
    return " on ".join(part for part in (browser, machine) if part)


def device_label(request: Request) -> str:
    return readable_device(request.headers.get("user-agent") or "")


@dataclass(frozen=True)
class NewTokens:
    session: str = field(repr=False)
    csrf: str = field(repr=False)


def new_tokens() -> NewTokens:
    return NewTokens(secrets.token_urlsafe(32), secrets.token_urlsafe(32))


async def open_session(conn: AsyncConnection, auth: AuthTokens, label: str) -> tuple[uuid.UUID, NewTokens]:
    """A new aal1 session after the password step. Runs as the person (RLS)."""
    tokens = new_tokens()
    cur = await conn.execute(
        """
        insert into app.sessions (person_id, email, token_hash, csrf_hash, device_label, aal, mfa_enrolled,
                                  auth_session_id, auth_access_token, auth_refresh_token, auth_expires_at)
        values (%s, %s, %s, %s, %s, 'aal1', %s, %s, %s, %s, %s) returning id
        """,
        (
            auth.person_id,
            auth.email,
            digest(tokens.session),
            digest(tokens.csrf),
            label,
            auth.mfa_enrolled,
            auth.session_id,
            _seal(auth.access_token, "access", auth.person_id),
            _seal(auth.refresh_token, "refresh", auth.person_id),
            auth.expires_at,
        ),
    )
    row = await cur.fetchone()
    assert row is not None
    return row[0], tokens


async def store_auth_tokens(conn: AsyncConnection, session_id: uuid.UUID, auth: AuthTokens) -> None:
    await conn.execute(
        "update app.sessions set auth_session_id = %s, auth_access_token = %s, auth_refresh_token = %s,"
        " auth_expires_at = %s where id = %s",
        (
            auth.session_id,
            _seal(auth.access_token, "access", auth.person_id),
            _seal(auth.refresh_token, "refresh", auth.person_id),
            auth.expires_at,
            session_id,
        ),
    )


async def revoke(
    conn: AsyncConnection, reason: str, *, session_id: uuid.UUID | None = None, keep: uuid.UUID | None = None
) -> int:
    """Ends one of the person's sessions, or all of them (but `keep`). Returns how many ended."""
    query = "update app.sessions set revoked_at = now(), revoked_reason = %s where revoked_at is null"
    params: tuple[object, ...] = (reason,)
    if session_id is not None:
        query += " and id = %s"
        params += (session_id,)
    if keep is not None:
        query += " and id <> %s"
        params += (keep,)
    cur = await conn.execute(query, params)
    return cur.rowcount


def _cookie(response: Response, name: str, value: str, *, http_only: bool, domain: str | None = None) -> None:
    response.set_cookie(
        name,
        value,
        max_age=int(MAX_AGE.total_seconds()),
        path="/",
        domain=domain,
        secure=True,
        httponly=http_only,
        samesite="strict",
    )


def set_cookies(response: Response, tokens: NewTokens, domain: str | None = None) -> None:
    """Sets both cookies. `domain` (the cell's `COOKIE_DOMAIN`) widens the CSRF cookie only.

    With the API on its own host (ADR 0031), a host-only CSRF cookie would be invisible to page
    script on the web app's origin, which has to read it to send it back in `X-CSRF-Token`. The
    session cookie stays host-only: it is httpOnly, nothing reads it, and narrower is better. Both
    hosts are the same site, so `SameSite=Strict` is sent to either way.
    """
    _cookie(response, SESSION_COOKIE, tokens.session, http_only=True)
    _cookie(response, CSRF_COOKIE, tokens.csrf, http_only=False, domain=domain)
    response.headers["cache-control"] = "no-store"


def clear_cookies(response: Response, domain: str | None = None) -> None:
    """Deletes both cookies. A cookie only goes when the `Set-Cookie` matches the domain it was set on."""
    for name, http_only, on_domain in ((SESSION_COOKIE, True, None), (CSRF_COOKIE, False, domain)):
        response.delete_cookie(name, path="/", domain=on_domain, secure=True, httponly=http_only, samesite="strict")
