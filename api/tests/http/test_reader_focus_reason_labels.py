"""Slice B, focused review: the words for a reason come from the case's packs (rule 11), with the reason itself.

`GET /v1/cases/{id}/entries` sends each raise with its `reason_key` and `label`: the words the case's specialty gives
that key, or null when it has none (a key the searches add themselves, or one the pack no longer names). Like the
reason, the label is sent only once the person asking has read the entry's page (rule 3).
"""

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from tests.http.test_reader_focus_piles_routes import (  # noqa: F401
    BEFORE,
    aconn,
    app,
    base,
    storage,
    world,
)
from tests.support.packs import FIXTURE, LAUNCH, Combo
from tests.support.page_versions import read_body

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("combo", "key", "label"),
    [
        (FIXTURE, "zz_low_measure", "zz low measure"),
        (FIXTURE, "zz_alpha_signs", "zz alpha signs"),
        (LAUNCH, "test_result", "Test result"),
        (LAUNCH, "bowel_habit", "A change in bowel habit"),
    ],
)
async def test_a_reason_comes_with_its_packs_words_once_the_page_is_read(
    client_for: Any,
    admin: psycopg.Connection,
    world: dict[str, Any],  # noqa: F811
    combo: Combo,
    key: str,
    label: str,
) -> None:
    admin.execute(
        "update app.cases set jurisdiction = %s, case_type = %s, specialty = %s where id = %s",
        (*combo.codes, world["case"]),
    )
    for reason in (key, "listed_code"):
        admin.execute(
            "insert into app.entry_focus_raises (case_id, focus_version_id, entry_id, route, reason_key, word_ids)"
            " values (%s, %s, %s, 'rules', %s, '{w7}')",
            (world["case"], world["version"], world["entries"][1], reason),
        )
    client = await client_for(world["expert"])
    before = await client.get(f"{base(world)}/entries")
    assert before.status_code == 200 and set(before.json()["entries"][0]) == BEFORE
    assert label not in before.text and key not in before.text
    assert (await client.post(f"{base(world)}/pages/1/read", json=read_body(world["case"], 1, 9))).status_code == 200
    raises = (await client.get(f"{base(world)}/entries")).json()["entries"][0]["raises"]
    assert {r["reason_key"]: r["label"] for r in raises} == {key: label, "listed_code": None}
