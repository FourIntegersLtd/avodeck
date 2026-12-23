"""N-018: the suggestions table takes the new fields (the firm, the other side, who the case is about)."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from tests.repository.test_setup_later_tables import params, world  # noqa: F401

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    "field", ["instructing_party_firm", "other_side_name", "subject_name", "subject_date_of_birth"]
)
def test_a_suggestion_for_a_new_field_can_be_stored(
    admin: psycopg.Connection,
    world: dict[str, uuid.UUID],  # noqa: F811
    field: str,
) -> None:
    admin.execute(
        "insert into app.prefill_suggestions (case_id, instruction_version_id, field, value, word_ids, model_task,"
        " prompt_version) values (%(c)s, %(v)s, %(f)s, '\\x00', '{w1}', 'T-04', 'p1')",
        {**params(world), "f": field},
    )
