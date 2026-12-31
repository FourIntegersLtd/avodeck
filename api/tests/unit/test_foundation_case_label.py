"""A case label made only of spaces is no label: the case routes' request bodies refuse it."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.routes.cases import CaseCreate, CaseUpdate

_CREATE: dict[str, Any] = {"organisation_id": uuid.uuid4(), "jurisdiction": "j", "case_type": "c", "specialty": "s"}


@pytest.mark.parametrize("blank", ["   ", "\t\n"])
def test_a_spaces_only_label_is_refused_on_create_and_on_update(blank: str) -> None:
    with pytest.raises(ValidationError):
        CaseCreate(**_CREATE, label=blank)
    with pytest.raises(ValidationError):
        CaseUpdate(label=blank)


def test_the_spaces_around_a_label_are_not_kept() -> None:
    assert CaseCreate(**_CREATE, label="  Zz matter ").label == "Zz matter"
    assert CaseUpdate(label=" Zz matter ").label == "Zz matter"
