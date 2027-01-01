"""Arrange a confirmed focus and a spot-check draw for slice F's tests (decision 0039, flag `focus_filter`).

Rows go into the real tables: `focus_spot_checks` (migration 0231) holds ONE row for each (case, focus version), with
the entries drawn from the not-matched pile and the expert's answer for each.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Mapping, Sequence

import psycopg

from tests.repository.test_pipeline_record_entries import add_entry
from tests.support.focus import add_focus_issue, add_focus_term, add_focus_version
from tests.support.page_versions import served
from tests.support.review_rows import stamp_basis

RAN = {"words": "ran", "meaning": "ran"}
# The must-read period an expert sets before confirming (decision 0048), as a version freezes it.
PERIOD = {"period_start": "2019-01-01", "period_end": "2019-12-31"}


def confirm_focus(
    admin: psycopg.Connection,
    case: uuid.UUID,
    expert: uuid.UUID,
    *,
    words: Sequence[str] = ("ferritin", "Hb"),
    runs: Mapping[str, str] = RAN,
    settings: Mapping[str, object] = PERIOD,
    reconciled: bool = True,
) -> uuid.UUID:
    """One confirmed issue with its words, as version 1; returns the version's id. The expert's choice for the case is
    on, as it is for an expert who switched focused review on and confirmed their issues: the tests of the choice
    itself set it by hand after this. Its sort left a run record for each search in `runs` (decision 0048), with no
    must-read entry; `runs={}` is a version sorted before those records existed. `settings`: what the version froze,
    by default the expert's must-read period and nothing else; `{}` is a version confirmed before there was one.
    `reconciled`: a case already reconciled has been again since, under these; False leaves its ledger as it was."""
    set_choice(admin, case, expert, True)
    issue = add_focus_issue(admin, case, number=1, text="Whether the result was acted on", status="confirmed")
    terms = [(add_focus_term(admin, case, issue, word, origin="expert", topic=None), word) for word in words]
    snapshot = {
        "issues": [{"id": str(issue), "number": 1, "text": "Whether the result was acted on"}],
        "terms": [{"id": str(t), "issue_id": str(issue), "term": word, "pack_topic_key": None} for t, word in terms],
    }
    version = add_focus_version(admin, case, 1, expert, {**snapshot, **settings})
    record_runs(admin, case, version, runs)
    if reconciled:
        stamp_basis(admin, case)
    return version


def record_runs(
    admin: psycopg.Connection,
    case: uuid.UUID,
    version: uuid.UUID,
    runs: Mapping[str, str] = RAN,
    *,
    considered: int = 9,
    raised: int = 4,
    not_covered: int = 2,
) -> None:
    """What a finished sort records for each search (`focus_route_runs`, migration 0154): its status and counts."""
    for route, status in runs.items():
        looked = {"off": 0, "failed": 0}.get(status, considered)
        admin.execute(
            "insert into app.focus_route_runs (case_id, focus_version_id, route, status, considered, raised,"
            " not_covered, pack_versions, rule_set, started_at, finished_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, '{}', 2, now(), now())",
            (
                case,
                version,
                route,
                status,
                looked,
                raised if looked else 0,
                not_covered if status in ("partial", "failed") else 0,
            ),
        )


def add_core(
    admin: psycopg.Connection,
    case: uuid.UUID,
    version: uuid.UUID,
    page: uuid.UUID,
    first: int = 1,
    *,
    reason: str = "period",
    kind: str = "consultation",
    event_date: dt.date | None = None,
    band: str = "none",
) -> uuid.UUID:
    """A must-read entry on `page` (decision 0048), in the core whatever pile it is in; returns its id."""
    entry = add_entry(admin, case, page, first, kind=kind, event_date=event_date)
    admin.execute(
        "insert into app.entry_focus_scores"
        " (entry_id, case_id, focus_version_id, band, score, matched, core, core_reason)"
        " values (%s, %s, %s, %s, 0, '[]'::jsonb, true, %s)",
        (entry, case, version, band, reason),
    )
    return entry


def add_unlisted(admin: psycopg.Connection, page: uuid.UUID) -> None:
    """A page that was processed but whose entries could not be listed: it has no entry, so no search looked at it."""
    admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, stage, extracted_at, entries_failed_at)"
        " select id, bundle_id, 'extract', now(), now() from app.pages where id = %s",
        (page,),
    )


def set_choice(admin: psycopg.Connection, case: uuid.UUID, expert: uuid.UUID, enabled: bool) -> None:
    """The named expert's own choice of focused review for the case (decision 0039, the amendment of 2026-11-18)."""
    admin.execute(
        "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, %s, %s)"
        " on conflict (case_id) do update set enabled = excluded.enabled",
        (case, enabled, expert),
    )


def draw_sample(
    admin: psycopg.Connection,
    case: uuid.UUID,
    version: uuid.UUID,
    expert: uuid.UUID,
    marks: Sequence[str | None],
    *,
    entries: Sequence[uuid.UUID] | None = None,
) -> None:
    """The draw for a version: one entry for each mark (`relevant`, `not_relevant` or None for not yet answered).

    `marks=[]` is the draw of an empty not-matched pile (no entries, answered at once, F134). Pass `entries` to draw
    real entries (as many as there are marks); otherwise the ids are not tied to any entry."""
    ids = list(entries) if entries is not None else [uuid.uuid4() for _ in marks]
    assert len(ids) == len(marks)
    answers = {str(i): m for i, m in zip(ids, marks, strict=True) if m}
    admin.execute(
        "insert into app.focus_spot_checks"
        " (case_id, focus_version_id, seed, entry_ids, answers, created_by, answered_at)"
        " values (%s, %s, 1, %s, %s, %s, case when %s then now() end)",
        (case, version, ids, json.dumps(answers), expert, len(answers) == len(ids)),
    )


def score_none_pile(
    admin: psycopg.Connection, case: uuid.UUID, version: uuid.UUID, page: uuid.UUID, count: int
) -> list[uuid.UUID]:
    """`count` entries on `page`, all scored into the not-matched pile for `version`; returns their ids."""
    found = [add_entry(admin, case, page, n) for n in range(1, count + 1)]
    for entry in found:
        admin.execute(
            "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, matched)"
            " values (%s, %s, %s, 'none', 0, '[]'::jsonb)",
            (entry, case, version),
        )
    return found


def read_via_entry(admin: psycopg.Connection, case: uuid.UUID, page: uuid.UUID, person: uuid.UUID) -> None:
    """The page was read from a group of entries (migration 0233: `page_reads.via = 'entry'`), and the picture was sent
    to the person first, as the reader requires."""
    serve_page(admin, page, person)
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, via) values (%s, %s, %s, 20, 'entry')",
        (case, page, person),
    )


def serve_page(admin: psycopg.Connection, page: uuid.UUID, person: uuid.UUID) -> None:
    """The person was sent the page's picture at full size (`page_pictures_served`, 0233): opened, not read."""
    served(admin, [page], person)


def person_flag(admin: psycopg.Connection, key: str, person: uuid.UUID, *, enabled: bool = True) -> None:
    """A feature flag set for one person (staff set these; no route can)."""
    admin.execute(
        "insert into app.feature_flags (key, scope, scope_id, enabled) values (%s, 'person', %s, %s)",
        (key, person, enabled),
    )
