"""The "To" address of the email to the instructing party follows the one shared rule (R2-09)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.features.pipeline.schemas import RequestSent


@pytest.mark.parametrize("address", ["records@example.c", "records@example..com", "records@.example.com"])
def test_an_address_that_cannot_be_delivered_is_refused(address: str) -> None:
    with pytest.raises(ValidationError):
        RequestSent(to=address, subject="s", body="b")


def test_an_ordinary_address_is_accepted() -> None:
    assert RequestSent(to="records@example.co.uk", subject="s", body="b").to == "records@example.co.uk"
