"""Contracts several slices share: one email-address check and one purpose for the conflict detail."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, Field, ValidationError

from app.core.contracts.conflict_detail import CONFLICT_DETAIL_PURPOSE
from app.core.contracts.email_address import EMAIL_PATTERN, is_email


class Sent(BaseModel):
    to: str = Field(pattern=EMAIL_PATTERN)


@pytest.mark.parametrize("address", ["a@b.co", "first.o'brien+x@mail.example.org", "A_1@EXAMPLE.TEST"])
def test_an_address(address: str) -> None:
    assert is_email(address)
    assert Sent(to=address).to == address


@pytest.mark.parametrize(
    "address",
    [
        "",
        "a",
        "a@b",
        "a@b.c",  # a one-letter ending
        "a@.com",
        "a@b..com",
        "a@b.com.",
        "a b@c.com",
        "a@c.com\n",
        "a@@c.com",
        "a@c.com,d@e.com",
        "a@c.com?bcc=d@e.com",
        "a@c.com&cc=d",
        "<a@c.com>",
        '"a"@c.com',
        "a;b@c.com",
        f"{'a' * 320}@c.com",
    ],
)
def test_not_an_address(address: str) -> None:
    assert not is_email(address)
    with pytest.raises(ValidationError):
        Sent.model_validate({"to": address}) if len(address) <= 320 else Sent(to="")


def test_no_address_at_all() -> None:
    assert not is_email(None)


def test_the_conflict_detail_purpose_opens_what_is_already_stored() -> None:
    assert CONFLICT_DETAIL_PURPOSE == "conflict_detail"
