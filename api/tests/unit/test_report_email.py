"""Slice F, R2-10: the report is sent only to what the one shared email check accepts."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.errors import ApiError
from app.features.report import routes_invoices, routes_sign

pytestmark = pytest.mark.anyio

# Each of these would add a second recipient or a header to a `mailto:` link, or is no address at all.
NOT_ADDRESSES = [
    "r.tennant@abc.example?bcc=other",
    "r.tennant@abc.example,other",
    "r.tennant@abc..example",
    "r.tennant@abc.e",
]


@pytest.mark.parametrize("email", NOT_ADDRESSES)
async def test_the_report_is_not_emailed_to_what_is_not_one_address(
    monkeypatch: pytest.MonkeyPatch, email: str
) -> None:
    async def newest(conn: Any, case_id: uuid.UUID) -> list[Any]:
        return [SimpleNamespace(email=email)]

    monkeypatch.setattr(routes_sign, "instructing_party_contacts", newest)
    with pytest.raises(ApiError) as refused:
        await routes_sign.require_recipient_address(None, uuid.uuid4())
    assert refused.value.code == "recipient_email_invalid"


@pytest.mark.parametrize("email", NOT_ADDRESSES)
def test_an_invoice_is_not_sent_to_what_is_not_one_address(email: str) -> None:
    with pytest.raises(ValidationError):
        routes_invoices.SendIn(to=email)
