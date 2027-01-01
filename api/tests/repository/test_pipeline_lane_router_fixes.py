"""First round of review findings on the router (PR #500): what a page's stored refusal codes hold."""

from __future__ import annotations

import pytest

from tests.repository import test_pipeline_lane_wiring as wiring
from tests.repository.test_pipeline_lane_wiring import RESULT, Opener, model_of, result_fact, rows

pytestmark = pytest.mark.anyio
storage = wiring.storage
lane_kit = wiring.lane_kit
world = wiring.world


async def test_a_role_the_page_does_not_print_is_not_stored_as_a_refusal(world: Opener) -> None:
    model = model_of(lambda lane, page: [{**result_fact(page), "clinician_role": "Zz Orderly"}])
    async with world(model, [RESULT]) as h:
        (row,) = rows(
            h,
            "select a.refusal_codes from app.page_analysis a where a.bundle_id ="
            " (select bundle_id from app.cases where id = %s)",
            h.case_id,
        )
        assert not row["refusal_codes"]  # no codes are stored as null
