"""Slice F: the must-read core and the larger spot check at the final check and at signing (decision 0048).

- `core_read_in_full`: every must-read entry, and every entry the sort never reached, is on a page the named expert has
  read. One unread entry fails the final check, and signing is refused (409 `final_check_failed`, or
  `final_check_needed` when it changed since the check). The result says how many of how many were read and links to at
  most 50 pages.
- A page whose entries could not be listed has no entry to be in the core, so it has to be read as well.
- A version sorted before the core existed, one with no period set by the expert, or one being sorted now, never
  passes: the result says which.
- Only a read recorded in this case counts, also when another case has the same records.
- `spot_check_done`: a finished check of the old size does not satisfy it, and is still reported.
- A search that failed does not hold signing up; the appendix states it.
- Who may sign, and the recent second factor, are as they were (rules 9 and 10).
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import psycopg
import pytest

from app.core.ai.kit import AiKit
from app.core.contracts import focus
from app.core.contracts.reading import PageReads
from app.core.storage import CaseFileStorage
from app.features.report.checks import MAX_FIXES
from app.features.report.services import ReportServices, configure
from tests.fixtures.report.focus import (
    PERIOD,
    add_core,
    add_unlisted,
    confirm_focus,
    draw_sample,
    record_runs,
    score_none_pile,
)
from tests.fixtures.report.world import CLEAN, CRYPTO, Reads, World, make_ready, store_signature
from tests.http.test_report_focus_second_pass import (  # noqa: F401
    SIGN,
    Answering,
    aconn,
    app,
    code,
    combo,
    flag,
    reads,
    scope_text,
    services,
    steps,
    storage,
    unsigned,
    worker_db,
    world,
)
from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.ai import cell
from tests.support.db import ClientFor
from tests.support.focus import add_focus_version
from tests.support.seed import Seed

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("flag")]

KEY = "core_read_in_full"
Steps = dict[str, Callable[[], Any]]


@pytest.fixture
async def ready(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,  # noqa: F811
    world: World,  # noqa: F811
    reads: Reads,  # noqa: F811
    storage: CaseFileStorage,  # noqa: F811
) -> World:
    """A report ready to sign except for the focused review: pages 1 and 2 read, page 3 not."""
    await make_ready(seed, admin, aconn, world, reads, read_all=False, body=CLEAN)
    await store_signature(storage, admin, world)
    return world


def result(run: dict[str, Any], key: str) -> dict[str, Any]:
    found: dict[str, Any] = next(r for r in run["results"] if r["key"] == key)
    return found


def failures(run: dict[str, Any]) -> set[str]:
    return {r["key"] for r in run["results"] if r["outcome"] == "failed"}


async def sign(client_for: ClientFor, w: World) -> Any:
    return await (await client_for(w.expert)).post(w.url("report/sign"), json=SIGN)


async def test_one_unread_must_read_entry_fails_the_check_and_signing_until_its_page_is_read(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    reads: Reads,  # noqa: F811
    steps: Steps,  # noqa: F811
) -> None:
    version = confirm_focus(admin, ready.case, ready.expert)
    draw_sample(admin, ready.case, version, ready.expert, [])
    add_core(admin, ready.case, version, ready.pages[0])
    add_core(admin, ready.case, version, ready.pages[2], reason="undated")
    await steps["build"]()
    run = await steps["check"]()

    assert failures(run) == {KEY}
    found = result(run, KEY)
    assert (found["checked"], found["total"], found["unit"]) == (1, 2, "entry")
    assert found["fix"] == {"screen": "S09", "item": "3"} and found["fixes"] == [found["fix"]]
    assert "code" not in found or found["code"] is None
    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) == "final_check_failed", refused.text
    assert unsigned(admin, ready)

    reads.rows.add((ready.case, ready.pages[2], 3, ready.expert))
    await steps["build"]()
    run = await steps["check"]()
    assert run["passed"] is True, failures(run)
    assert (await sign(client_for, ready)).status_code == 200


async def test_signing_looks_at_the_must_read_entries_again(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    """The check passed, then a finished sort left a must-read entry the expert has not read."""
    version = confirm_focus(admin, ready.case, ready.expert)
    draw_sample(admin, ready.case, version, ready.expert, [])
    await steps["build"]()
    assert (await steps["check"]())["passed"] is True
    add_core(admin, ready.case, version, ready.pages[2])

    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) == "final_check_needed", refused.text
    assert unsigned(admin, ready)


async def test_someone_elses_reading_does_not_count(
    admin: psycopg.Connection,
    ready: World,
    reads: Reads,  # noqa: F811
    steps: Steps,  # noqa: F811
) -> None:
    version = confirm_focus(admin, ready.case, ready.expert)
    add_core(admin, ready.case, version, ready.pages[2])
    for person in (ready.co_expert, ready.assistant):
        reads.rows.add((ready.case, ready.pages[2], 3, person))
    await steps["build"]()
    assert KEY in failures(await steps["check"]())


async def test_a_must_read_entry_on_a_page_set_aside_is_not_one_to_read(
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    version = confirm_focus(admin, ready.case, ready.expert)
    add_core(admin, ready.case, version, ready.pages[2])
    admin.execute("update app.pages set quarantined = true where id = %s", (ready.pages[2],))
    await steps["build"]()
    found = result(await steps["check"](), KEY)
    assert found["outcome"] == "passed" and (found["checked"], found["total"]) == (0, 0)


async def test_the_result_links_to_at_most_fifty_and_gives_the_true_total(
    seed: Seed,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    version = confirm_focus(admin, ready.case, ready.expert)
    for n in range(4, 4 + MAX_FIXES + 5):
        page = seed.page(ready.case, ready.document, n)
        add_core(admin, ready.case, version, page, 1)
        add_core(admin, ready.case, version, page, 2)  # two entries on one page: one place to go, two entries unread
    await steps["build"]()
    found = result(await steps["check"](), KEY)
    assert len(found["fixes"]) == MAX_FIXES == 50
    assert (found["checked"], found["total"]) == (0, 2 * (MAX_FIXES + 5))


async def test_a_version_sorted_before_the_core_existed_asks_for_the_records_to_be_sorted_again(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    version = confirm_focus(admin, ready.case, ready.expert, runs={})
    draw_sample(admin, ready.case, version, ready.expert, [])
    await steps["build"]()
    run = await steps["check"]()
    found = result(run, KEY)
    assert found["outcome"] == "failed" and found["code"] == "sort_again_needed"
    assert found["fix"] == {"screen": "issues", "item": "confirm"}
    assert (await sign(client_for, ready)).status_code == 409 and unsigned(admin, ready)


@pytest.mark.parametrize(
    "settings",
    [{}, {"index_date": "2019-05-01"}, {"period_start": PERIOD["period_start"]}],
    ids=["none", "worked_out_from_the_index_date", "half_a_period"],
)
async def test_a_version_with_no_period_set_by_the_expert_asks_for_one_even_after_a_new_sort(
    settings: dict[str, str],
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    """Confirmed before decision 0048, then sorted again: the searches are on record, but its core was not made from
    dates the expert chose."""
    version = confirm_focus(admin, ready.case, ready.expert, settings=settings)
    draw_sample(admin, ready.case, version, ready.expert, [])
    add_core(admin, ready.case, version, ready.pages[0])
    await steps["build"]()
    run = await steps["check"]()
    found = result(run, KEY)
    assert failures(run) == {KEY}
    assert (found["code"], found["fix"]) == ("sort_again_needed", {"screen": "issues", "item": "confirm"})
    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) == "final_check_failed", refused.text
    assert unsigned(admin, ready)

    again = add_focus_version(admin, ready.case, 2, ready.expert, {"issues": [], "terms": [], **PERIOD})
    record_runs(admin, ready.case, again)
    draw_sample(admin, ready.case, again, ready.expert, [])
    await steps["build"]()
    assert (await steps["check"]())["passed"] is True


async def test_with_no_period_set_waiting_for_the_sort_is_not_the_next_step(
    seed: Seed,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    confirm_focus(admin, ready.case, ready.expert, settings={})
    await steps["build"]()
    seed.job(ready.case, kind=focus.SCORE_FOCUS)
    assert result(await steps["check"](), KEY)["code"] == "sort_again_needed"


@pytest.mark.parametrize(
    ("status", "said", "place"),
    [
        ("queued", "sorting", {"screen": "S07", "item": "processing"}),
        ("running", "sorting", {"screen": "S07", "item": "processing"}),
        ("failed", "sort_again_needed", {"screen": "issues", "item": "confirm"}),
    ],
)
async def test_a_sort_under_way_or_failed_never_passes_on_what_an_earlier_sort_left(
    status: str,
    said: str,
    place: dict[str, str],
    seed: Seed,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    confirm_focus(admin, ready.case, ready.expert)
    await steps["build"]()
    job = seed.job(ready.case, kind=focus.SCORE_FOCUS)
    if status != "queued":
        admin.execute("update app.jobs set status = 'running' where id = %s", (job,))
    if status == "failed":
        admin.execute("update app.jobs set status = 'failed' where id = %s", (job,))
    found = result(await steps["check"](), KEY)
    assert (found["outcome"], found["code"], found["fix"]) == ("failed", said, place)


async def test_a_finished_check_of_the_old_size_does_not_satisfy_the_new_one_and_is_still_reported(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    version = confirm_focus(admin, ready.case, ready.expert)
    pile = score_none_pile(admin, ready.case, version, ready.pages[0], 20)
    marks = ["relevant"] + ["not_relevant"] * 4
    draw_sample(admin, ready.case, version, ready.expert, marks, entries=pile[:5])
    await steps["build"]()
    found = result(await steps["check"](), "spot_check_done")
    assert found["outcome"] == "failed" and found["code"] == "sort_again_needed"
    assert found["fix"] == {"screen": "issues", "item": "confirm"}
    assert "I marked 1 as relevant and 4 as not relevant." in " ".join(await scope_text(client_for, ready))


async def test_an_entry_the_sort_never_reached_has_to_be_read_like_a_must_read_one(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    reads: Reads,  # noqa: F811
    steps: Steps,  # noqa: F811
) -> None:
    """An entry made after the sort (unread pages tried again) is in no pile and no core: nothing else would show it."""
    version = confirm_focus(admin, ready.case, ready.expert)
    pile = score_none_pile(admin, ready.case, version, ready.pages[0], 1)
    draw_sample(admin, ready.case, version, ready.expert, ["not_relevant"], entries=pile)
    add_entry(admin, ready.case, ready.pages[2], 1)
    await steps["build"]()
    run = await steps["check"]()
    assert failures(run) == {KEY}
    assert (result(run, KEY)["checked"], result(run, KEY)["total"]) == (0, 1)
    assert result(run, KEY)["fix"] == {"screen": "S09", "item": "3"}
    assert "Entries that were not sorted, so no search looked at them: 1. I marked 0 of them as read." in " ".join(
        await scope_text(client_for, ready)
    )
    reads.rows.add((ready.case, ready.pages[2], 3, ready.expert))
    await steps["build"]()
    assert (await steps["check"]())["passed"] is True


async def test_a_page_whose_entries_could_not_be_listed_has_to_be_read(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    reads: Reads,  # noqa: F811
    steps: Steps,  # noqa: F811
) -> None:
    """It has no entry, so it is in no pile and no core, and it may hold something inside the must-read dates."""
    version = confirm_focus(admin, ready.case, ready.expert)
    draw_sample(admin, ready.case, version, ready.expert, [])
    add_core(admin, ready.case, version, ready.pages[0])
    add_unlisted(admin, ready.pages[2])
    for person in (ready.co_expert, ready.assistant):  # someone else's reading does not count
        reads.rows.add((ready.case, ready.pages[2], 3, person))
    await steps["build"]()
    run = await steps["check"]()
    found = result(run, KEY)
    assert failures(run) == {KEY}
    assert found["code"] == "pages_unlisted"
    assert found["fixes"] == [{"screen": "S09", "item": "3"}] and found["count"] == 1
    assert found.get("checked") is None and found.get("total") is None  # every entry is read: "1 of 1" would mislead
    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) == "final_check_failed", refused.text
    assert unsigned(admin, ready)

    reads.rows.add((ready.case, ready.pages[2], 3, ready.expert))
    await steps["build"]()
    run = await steps["check"]()
    assert run["passed"] is True, failures(run)
    assert (result(run, KEY)["checked"], result(run, KEY)["total"]) == (1, 1)
    assert any("could not be listed by computer" in line for line in await scope_text(client_for, ready))
    assert (await sign(client_for, ready)).status_code == 200


async def test_pages_that_could_not_be_listed_are_linked_in_order_with_the_unread_entries(
    seed: Seed,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    version = confirm_focus(admin, ready.case, ready.expert)
    add_unlisted(admin, ready.pages[2])
    add_core(admin, ready.case, version, seed.page(ready.case, ready.document, 4))
    both = seed.page(ready.case, ready.document, 5)  # an entry the expert must read, on a page that then failed
    add_core(admin, ready.case, version, both)
    add_unlisted(admin, both)
    gone = seed.page(ready.case, ready.document, 6)
    add_unlisted(admin, gone)
    admin.execute("update app.pages set quarantined = true where id = %s", (gone,))
    await steps["build"]()
    found = result(await steps["check"](), KEY)
    assert [f["item"] for f in found["fixes"]] == ["3", "4", "5"]
    assert (found["checked"], found["total"], found["unit"], found["code"]) == (0, 2, "entry", "pages_unlisted")


@pytest.mark.parametrize("kind", ["must_read_entry", "page_not_listed"])
async def test_reading_the_same_page_in_another_case_does_not_count(
    kind: str,
    seed: Seed,
    admin: psycopg.Connection,
    ready: World,
    storage: CaseFileStorage,  # noqa: F811
    steps: Steps,  # noqa: F811
) -> None:
    """Two cases on the same records, one expert: the real read log, with the page read only in the other case."""
    configure(ReportServices(crypto=CRYPTO, storage=storage, reads=PageReads(), kit=AiKit(cell(), Answering())))
    other = seed.case(ready.org, ready.expert)
    admin.execute(
        "update app.cases set bundle_id = (select bundle_id from app.cases where id = %s) where id = %s",
        (ready.case, other),
    )

    def read(case: uuid.UUID, page: uuid.UUID) -> None:
        admin.execute(
            "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, via)"
            " values (%s, %s, %s, 20, 'page')",
            (case, page, ready.expert),
        )

    version = confirm_focus(admin, ready.case, ready.expert)
    if kind == "must_read_entry":
        add_core(admin, ready.case, version, ready.pages[2])
    else:
        add_unlisted(admin, ready.pages[2])
    read(other, ready.pages[2])
    await steps["build"]()
    found = result(await steps["check"](), KEY)
    assert (found["outcome"], found["fix"]) == ("failed", {"screen": "S09", "item": "3"})
    read(ready.case, ready.pages[2])
    assert result(await steps["check"](), KEY)["outcome"] == "passed"


async def test_a_pile_of_the_same_size_with_other_entries_was_not_looked_at(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    """Reading the records again makes new entries: a check of the old ones is not a check of these."""
    version = confirm_focus(admin, ready.case, ready.expert)
    score_none_pile(admin, ready.case, version, ready.pages[0], 2)
    draw_sample(admin, ready.case, version, ready.expert, ["not_relevant"] * 2)  # two entries that are gone
    admin.execute("alter table app.focus_spot_checks disable trigger user")
    admin.execute("update app.focus_spot_checks set sample_size = 100 where focus_version_id = %s", (version,))
    admin.execute("alter table app.focus_spot_checks enable trigger user")
    await steps["build"]()
    found = result(await steps["check"](), "spot_check_done")
    assert (found["outcome"], found["fix"]) == ("failed", {"screen": "S09", "item": "spot_check"})
    assert "whole pile" not in (await scope_text(client_for, ready))[2]


async def test_words_found_during_the_check_have_to_be_applied_before_it_is_finished(
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    """Applying them makes a new version and a fresh draw, so a check with words waiting is not the last word."""
    version = confirm_focus(admin, ready.case, ready.expert)
    pile = score_none_pile(admin, ready.case, version, ready.pages[0], 2)
    draw_sample(admin, ready.case, version, ready.expert, ["relevant", "not_relevant"], entries=pile)
    admin.execute("update app.focus_spot_checks set words = '{linctus}' where focus_version_id = %s", (version,))
    await steps["build"]()
    found = result(await steps["check"](), "spot_check_done")
    assert (found["outcome"], found["code"]) == ("failed", "words_waiting")
    assert found["fix"] == {"screen": "S09", "item": "spot_check"}
    admin.execute("update app.focus_spot_checks set words_applied_at = now() where focus_version_id = %s", (version,))
    assert result(await steps["check"](), "spot_check_done")["outcome"] == "passed"


async def test_a_must_read_entry_no_search_raised_is_not_missing_from_the_spot_check(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    version = confirm_focus(admin, ready.case, ready.expert)
    pile = score_none_pile(admin, ready.case, version, ready.pages[0], 2)
    add_core(admin, ready.case, version, ready.pages[1], band="none")
    draw_sample(admin, ready.case, version, ready.expert, ["not_relevant"] * 2, entries=pile)
    await steps["build"]()
    run = await steps["check"]()
    assert run["passed"] is True, failures(run)
    assert run["spot_check_sample_size"] == focus.SPOT_CHECK_SAMPLE_SIZE  # the screen says this number
    assert "smaller than intended" not in " ".join(await scope_text(client_for, ready))


async def test_a_search_that_missed_an_entry_on_a_page_set_aside_says_so_in_the_report(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    version = confirm_focus(admin, ready.case, ready.expert, runs={})
    score_none_pile(admin, ready.case, version, ready.pages[0], 2)
    score_none_pile(admin, ready.case, version, ready.pages[2], 1)
    admin.execute("update app.pages set quarantined = true where id = %s", (ready.pages[2],))
    record_runs(admin, ready.case, version, {"words": "partial"}, considered=2, raised=1, not_covered=1)
    await steps["build"]()
    shown = " ".join(await scope_text(client_for, ready))
    assert "The records hold 2 entries on the pages that were not set aside." in shown
    assert (
        "it looked at 2 entries and put forward 1, not counting pages already set aside then. It could not look at"
        " 1 entry. This can include entries on" in shown
    )


async def test_a_page_set_aside_after_the_sort_does_not_make_the_numbers_of_a_search_untrue(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    """Setting a page aside queues no sort, so the numbers stay those of the last one: the search looked at 2 entries,
    and only 1 of them is on a page that is not set aside now. The report says when it was, never where."""
    version = confirm_focus(admin, ready.case, ready.expert, runs={})
    score_none_pile(admin, ready.case, version, ready.pages[0], 2)
    score_none_pile(admin, ready.case, version, ready.pages[2], 1)
    record_runs(admin, ready.case, version, {"words": "partial"}, considered=2, raised=1, not_covered=1)
    admin.execute("update app.pages set quarantined = true where id = %s", (ready.pages[2],))
    await steps["build"]()
    shown = " ".join(await scope_text(client_for, ready))
    assert "The records hold 2 entries on the pages that were not set aside." in shown
    assert "ran in part. When the records were last sorted, it looked at 2 entries" in shown
    assert "On the pages that were not set aside, it looked at" not in shown


async def test_the_report_says_its_totals_include_pages_only_suggested_as_copies(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    reads: Reads,  # noqa: F811
    steps: Steps,  # noqa: F811
) -> None:
    """WRONG-010: the screens list a suggested copy with the copies, but it is not set aside until the expert confirms
    it. Its entries stay in the totals and on the list to read in full, and the report says so. Confirming the copy
    after the build makes the draft untrue: the check and signing ask for it to be built again."""
    copy = ready.pages[2]
    reads.rows.add((ready.case, copy, 3, ready.expert))
    version = confirm_focus(admin, ready.case, ready.expert)
    draw_sample(admin, ready.case, version, ready.expert, [])
    add_core(admin, ready.case, version, ready.pages[0])
    add_core(admin, ready.case, version, copy)
    admin.execute("update app.pages set duplicate_of_page_id = %s where id = %s", (ready.pages[0], copy))
    admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, duplicate_status)"
        " select id, bundle_id, 'suggested' from app.pages where id = %s"
        " on conflict (page_id) do update set duplicate_status = 'suggested'",
        (copy,),
    )
    await steps["build"]()
    lines = await scope_text(client_for, ready)
    assert lines[0].endswith(" Pages suggested as copies, which I have not confirmed and so did not set aside: 1.")
    core = next(s for s in lines if "I was to read 2 entries in full" in s)
    assert "includes 1 entry on pages suggested as copies" in core
    entries = next(s for s in lines if s.startswith("The records hold 2 entries"))
    assert "includes 1 entry on pages suggested as copies" in entries
    assert (await steps["check"]())["passed"] is True

    admin.execute("update app.page_analysis set duplicate_status = 'confirmed' where page_id = %s", (copy,))
    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) == "final_check_needed", refused.text
    assert failures(await steps["check"]()) == {"review_scope_stated"}
    await steps["build"]()
    lines = await scope_text(client_for, ready)
    assert "Set aside (copies, removed or replaced) and not counted below: 1 page." in lines[0]
    assert "suggested as copies" not in " ".join(lines)
    assert any(s.startswith("The records hold 1 entry on the pages that were not set aside.") for s in lines)


async def test_the_report_does_not_say_who_suggested_a_copy_and_keeping_the_page_makes_the_draft_out_of_date(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    reads: Reads,  # noqa: F811
    steps: Steps,  # noqa: F811
) -> None:
    """An assistant can suggest a copy as the software can, so the report never says that the software did. When the
    expert keeps the page after the check, signing refuses the draft, and the next one says nothing about copies."""
    copy = ready.pages[2]
    reads.rows.add((ready.case, copy, 3, ready.expert))
    version = confirm_focus(admin, ready.case, ready.expert)
    draw_sample(admin, ready.case, version, ready.expert, [])
    add_core(admin, ready.case, version, copy)
    admin.execute("update app.pages set image_path = 'pages/1.png' where id = %s", (ready.pages[0],))
    admin.execute(
        "insert into app.page_analysis (page_id, bundle_id) select id, bundle_id from app.pages where id = %s"
        " on conflict (page_id) do nothing",
        (copy,),
    )
    url = ready.url(f"pages/{copy}/duplicate")
    marked = await (await client_for(ready.assistant)).put(url, json={"copy_of_page_no": 1})
    assert marked.status_code == 200 and marked.json()["status"] == "suggested", marked.status_code
    await steps["build"]()
    lines = await scope_text(client_for, ready)
    about = [s for s in lines if "suggested as copies" in s]
    assert len(about) == 3
    assert not [s for s in lines if re.search(r"(Avodeck|software|computer) suggested[^.]*copies", s)]
    assert (await steps["check"]())["passed"] is True

    kept = await (await client_for(ready.expert)).patch(
        url, json={"action": "undo"}, headers={"if-match": marked.headers["etag"]}
    )
    assert kept.status_code == 200, kept.status_code
    refused = await sign(client_for, ready)
    assert refused.status_code == 409 and code(refused) == "final_check_needed", refused.text
    assert failures(await steps["check"]()) == {"review_scope_stated"}
    await steps["build"]()
    assert "copies" not in " ".join(await scope_text(client_for, ready))
    assert (await steps["check"]())["passed"] is True


async def test_a_search_that_failed_is_stated_and_does_not_block_signing(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    version = confirm_focus(admin, ready.case, ready.expert, runs={"words": "ran", "meaning": "failed"})
    draw_sample(admin, ready.case, version, ready.expert, [])
    await steps["build"]()
    assert (await steps["check"]())["passed"] is True
    assert any("did not run" in line for line in await scope_text(client_for, ready))
    assert (await sign(client_for, ready)).status_code == 200


async def test_the_appendix_states_the_entries_and_an_earlier_versions_find(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    first = confirm_focus(admin, ready.case, ready.expert)
    draw_sample(admin, ready.case, first, ready.expert, ["relevant", "not_relevant"])
    second = add_focus_version(admin, ready.case, 2, ready.expert)
    record_runs(admin, ready.case, second)
    draw_sample(admin, ready.case, second, ready.expert, [])
    add_core(admin, ready.case, second, ready.pages[0], event_date=dt.date(2019, 5, 1))
    add_core(admin, ready.case, second, ready.pages[2], reason="undated")
    await steps["build"]()

    text = await scope_text(client_for, ready)
    joined = "\n".join(text)
    assert "version 1" in joined and "I marked 1 as relevant and 1 as not relevant." in joined
    assert "2019: 1 opened, 0 not opened" in joined and "no date: 0 opened, 1 not opened" in joined
    assert "I marked 1 of them as read" in joined


async def test_who_may_sign_and_the_recent_second_factor_are_unchanged(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    version = confirm_focus(admin, ready.case, ready.expert)
    draw_sample(admin, ready.case, version, ready.expert, [])
    add_core(admin, ready.case, version, ready.pages[0])
    await steps["build"]()
    assert (await steps["check"]())["passed"] is True
    url = ready.url("report/sign")
    late = await (await client_for(ready.expert, mfa_age=timedelta(minutes=15))).post(url, json=SIGN)
    assert late.status_code == 403 and code(late) == "step_up_required"
    for person in (ready.co_expert, ready.assistant, ready.viewer, ready.outsider):
        resp = await (await client_for(person)).post(url, json=SIGN)
        assert resp.status_code in (403, 404), resp.text
    assert unsigned(admin, ready)
    assert (await sign(client_for, ready)).status_code == 200


async def test_a_signed_report_keeps_the_appendix_it_was_sealed_with(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    version = confirm_focus(admin, ready.case, ready.expert)
    draw_sample(admin, ready.case, version, ready.expert, [])
    await steps["build"]()
    assert (await steps["check"]())["passed"] is True
    assert (await sign(client_for, ready)).status_code == 200
    sealed = await scope_text(client_for, ready)
    later = add_focus_version(admin, ready.case, 2, ready.expert)
    record_runs(admin, ready.case, later, {"words": "failed"})
    add_core(admin, ready.case, later, ready.pages[2])
    assert await scope_text(client_for, ready) == sealed


async def test_without_focused_review_the_check_is_not_there(
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    await steps["build"]()
    run = await steps["check"]()
    assert KEY not in {r["key"] for r in run["results"]} and "all_pages_read" in failures(run)
    assert isinstance(ready.case, uuid.UUID)


@pytest.mark.parametrize(("live", "gone"), [(2, 1), (40, 60)], ids=["whole_pile", "a_hundred"])
async def test_entries_looked_at_that_are_no_longer_in_the_records_are_stated_and_do_not_block_signing(
    live: int,
    gone: int,
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    """The reader keeps the answer for an entry whose page was read again or removed: the expert did look at it. The
    check counts it, and the appendix says how many of them are no longer there."""
    version = confirm_focus(admin, ready.case, ready.expert)
    pile = score_none_pile(admin, ready.case, version, ready.pages[0], live)
    lost = [uuid.uuid4() for _ in range(gone)]
    draw_sample(admin, ready.case, version, ready.expert, ["not_relevant"] * (live + gone), entries=[*pile, *lost])
    await steps["build"]()
    run = await steps["check"]()
    assert run["passed"] is True, failures(run)
    found = result(run, "spot_check_done")
    assert (found["checked"], found["total"], found["unit"]) == (live + gone, live + gone, "entry")
    assert (await scope_text(client_for, ready))[2] == (
        f"I looked at {live + gone} entries from the records the searches did not pick up. "
        f"I marked 0 as relevant and {live + gone} as not relevant. "
        f"No longer in the records: {gone} {'entry' if gone == 1 else 'entries'}."
    )
    assert (await sign(client_for, ready)).status_code == 200


async def test_an_earlier_check_says_how_many_of_its_entries_are_no_longer_in_the_records(
    client_for: ClientFor,
    admin: psycopg.Connection,
    ready: World,
    steps: Steps,  # noqa: F811
) -> None:
    first = confirm_focus(admin, ready.case, ready.expert)
    pile = score_none_pile(admin, ready.case, first, ready.pages[0], 1)
    draw_sample(admin, ready.case, first, ready.expert, ["not_relevant"] * 2, entries=[*pile, uuid.uuid4()])
    second = add_focus_version(admin, ready.case, 2, ready.expert)
    record_runs(admin, ready.case, second)
    draw_sample(admin, ready.case, second, ready.expert, [])
    await steps["build"]()
    line = next(s for s in await scope_text(client_for, ready) if "(version 1)" in s)
    assert line.endswith("0 as relevant and 2 as not relevant. No longer in the records: 1 entry.")
