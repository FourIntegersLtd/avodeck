"""A bug report from Avodeck support to the triage relay (permissions.md "Avodeck staff").

The message is scrubbed (rule 6), the page is cut to its path with ids removed, and screenshots go only when
staff confirm they show no patient or case data. Nothing of the report is stored or logged here: the audit
trail keeps the report's id, its kind and how many screenshots it had.
"""

from __future__ import annotations

import base64
import logging
import re
import uuid
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx
from psycopg import AsyncConnection

from app.core import audit
from app.core.config import TriageSettings
from app.core.errors import ApiError
from app.core.logs import scrub
from app.features.organisations.schemas import MAX_SCREENSHOT_BYTES, SupportBugReportCreate

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 9 * 1024 * 1024  # three screenshots in base64, the message and the JSON around them
_MAGIC = {
    "image/png": re.compile(rb"\x89PNG\r\n\x1a\n"),
    "image/jpeg": re.compile(rb"\xff\xd8\xff"),
    "image/webp": re.compile(rb"RIFF.{4}WEBP", re.DOTALL),
}
_UUID = re.compile(r"[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}")


def _invalid_screenshot() -> ApiError:
    return ApiError("invalid_screenshot", "Use PNG, JPEG or WebP images of 2 MB or less.", 422)


def _not_sent() -> ApiError:
    return ApiError("bug_report_not_sent", "The report could not be sent. Please try again.", 502)


def check_screenshots(body: SupportBugReportCreate) -> None:
    if body.screenshots and not body.no_patient_data:
        raise ApiError("screenshots_need_confirmation", "Confirm the screenshots show no patient or case data.", 422)
    for shot in body.screenshots:
        try:
            data = base64.b64decode(shot.data, validate=True)
        except ValueError:  # binascii.Error, or characters outside ASCII
            raise _invalid_screenshot() from None
        if len(data) > MAX_SCREENSHOT_BYTES or not _MAGIC[shot.type].match(data):
            raise _invalid_screenshot()


def reduce_page(page: str | None) -> str | None:
    """The path alone: no host, query or fragment, ids as `{id}`, and scrubbed."""
    try:
        path = unquote(urlsplit((page or "").strip()).path)
    except ValueError:
        return None
    return scrub(_UUID.sub("{id}", path)) or None


def build_payload(report_id: uuid.UUID, body: SupportBugReportCreate) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": str(report_id),
        "title": "Staff feature request" if body.kind == "feature" else "Support bug report",
        "kind": body.kind,
        "message": scrub(body.message),
        "app": body.app,
        "details": {"page": reduce_page(body.page)},
        "autofix": True,
    }
    if body.screenshots:
        payload["screenshots"] = [shot.model_dump() for shot in body.screenshots]
    return payload


async def _post(
    url: str, secret: str | None, payload: dict[str, Any], transport: httpx.AsyncBaseTransport | None
) -> bool:
    """Whether the relay took it."""
    if secret is None:  # never sent without its bearer secret
        return False
    try:
        async with httpx.AsyncClient(timeout=10.0, transport=transport) as client:
            response = await client.post(url, json=payload, headers={"Authorization": f"Bearer {secret}"})
    except (httpx.HTTPError, httpx.InvalidURL):
        return False
    return response.is_success


async def send(
    conn: AsyncConnection,
    settings: TriageSettings,
    body: SupportBugReportCreate,
    *,
    person_id: uuid.UUID,
    request_key: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> None:
    """Check, clean and pass the report on; a cell with no relay address set sends nothing."""
    check_screenshots(body)
    if settings.url is None:
        return
    # The same person's retry under the same Idempotency-Key is the same report to the relay.
    report_id = uuid.uuid5(uuid.NAMESPACE_URL, f"support-bug-report:{person_id}:{request_key}")
    count = len(body.screenshots)
    if not await _post(settings.url, settings.secret, build_payload(report_id, body), transport):
        logger.warning("bug report not sent: id=%s screenshots=%d", report_id, count)
        raise _not_sent()
    target = f"report:{report_id}/kind:{body.kind}/screenshots:{count}"
    await audit.record(conn, action="support.bug_report_sent", target=target)
