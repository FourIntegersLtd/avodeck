"""The own-eyes check takes only the facts and parts of the page it is on.

The cross-tenant tests cannot see that limit: row-level security hides another tenant's rows whether or not the
route asks for the page. The rows here are ones the expert CAN see (another case of theirs, another page of this
case), so the route's own limit is all that refuses them, and each must be refused as a made-up id is.
"""

# ruff: noqa: F811  (fixtures are imported from tests.support.isolation_http and used by name)
from __future__ import annotations

import uuid

import pytest

from tests.support.contracts import add_fact
from tests.support.isolation_http import fresh, iso_app, iso_seed, iso_send, own_context  # noqa: F401

pytestmark = pytest.mark.anyio

OWN_EYES = "/v1/cases/{case_id}/pages/{page_no}/own-eyes"


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


def _rows_on(admin, case: uuid.UUID, page: uuid.UUID) -> tuple[str, str]:  # type: ignore[no-untyped-def]
    """A fact and a part of the page."""
    admin.execute(
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " select id, bundle_id, 1, 'w1', %s, array[0,0,1,0,1,1,0,1]::real[], 0.9, 'ocr' from app.pages where id = %s"
        " on conflict do nothing",
        (b"sealed", page),
    )
    region = admin.execute(
        "insert into app.page_regions (page_id, word_ids, reason) values (%s, '{w1}', 'no_fact') returning id", (page,)
    ).fetchone()
    return str(add_fact(admin, case, page, word_ids=["w1"])), str(region[0])


@pytest.mark.parametrize("elsewhere", ["another case of the expert", "another page of the case"])
@pytest.mark.parametrize("field", ["fact_ids", "region_id", "region_ids"])
async def test_own_eyes_refuses_what_is_not_on_the_page(field, elsewhere, fresh, iso_send, iso_seed, admin):  # type: ignore[no-untyped-def]
    mine = fresh.attacker
    expert = mine.people["expert"]
    if elsewhere == "another case of the expert":
        case = iso_seed.case(mine.org, expert)
        page = iso_seed.page(case, iso_seed.document(case), 1)
    else:
        case = mine.case
        page = iso_seed.page(case, iso_seed.document(case), 803)
    fact, region = _rows_on(admin, case, page)
    body = {**own_context(admin, iso_seed, mine, "POST", OWN_EYES).body, "outcome": "legible"}
    url = f"/v1/cases/{mine.case}/pages/1/own-eyes"
    real = fact if field == "fact_ids" else region

    answers = []
    for value in (real, str(uuid.uuid4())):
        response = await iso_send(expert, "POST", url, json={**body, field: value if field == "region_id" else [value]})
        answers.append((response.status_code, response.json().get("error", {}).get("code")))

    assert answers[0] == answers[1] == (422, "invalid"), f"{field}, {elsewhere}: real and made-up ids: {answers}"
    checks = admin.execute("select count(*) from app.own_eyes_checks where case_id = %s", (mine.case,)).fetchone()
    control = await iso_send(expert, "POST", url, json=body)
    assert control.status_code == 200, control.status_code
    after = admin.execute("select count(*) from app.own_eyes_checks where case_id = %s", (mine.case,)).fetchone()
    assert after[0] == checks[0] + 1, "a refused request recorded a check"
