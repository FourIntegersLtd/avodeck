"""An instructing party's address is checked by the one rule for an email address (R2-10)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.features.setup.routes_case import InstructingPartyIn

FIELDS: dict[str, Any] = {"type_key": "lawyer", "name": "A Person", "firm": "A Firm"}


@pytest.mark.parametrize("address", ["b,a@example.test", "a@example.test?subject=x", "a@example.t", "abc"])
def test_an_address_that_would_go_elsewhere_or_nowhere_is_refused(address: str) -> None:
    with pytest.raises(ValidationError):
        InstructingPartyIn(**FIELDS, email=address)


def test_a_plain_address_is_kept_and_an_empty_box_is_no_address() -> None:
    assert InstructingPartyIn(**FIELDS, email=" a@example.test ").email == "a@example.test"
    assert InstructingPartyIn(**FIELDS, email="  ").email is None
