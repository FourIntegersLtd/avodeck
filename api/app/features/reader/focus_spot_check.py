"""Slice B, focused review: the spot check of the "not matched" pile (decisions 0039 and 0048).

A seeded random sample of the entries in the `none` pile that are not in the must-read core, kept for the focus version
so that asking again shows the same entries, and the expert's answer for each. The size it was meant to have is kept
with it: a draw with none was made under the old rule of five and is held to that. The expert's own words added during
the check wait on the draw until it is finished. No page text (rule 6). The database refuses an answer that is changed
or for an entry that was not drawn (0231, 0239).
"""

from __future__ import annotations

import json
import random
import secrets
import uuid
from typing import Any

from psycopg import AsyncConnection

from app.core.contracts.focus import SPOT_CHECK_OLD_SAMPLE_SIZE, SPOT_CHECK_SAMPLE_SIZE
from app.core.contracts.record_entries import checked_date_entries

SAMPLE_SIZE = SPOT_CHECK_SAMPLE_SIZE
MAX_WORDS = 100  # as the table's check (0239)
MAX_WORD_LENGTH = 60  # as set-up takes for a search word: a longer one could never be applied

_COLUMNS = "id, entry_ids, answers, seed, sample_size, words, words_applied_at"


def _draw(row: Any) -> dict[str, Any]:
    return {
        "id": row[0],
        "entry_ids": list(row[1]),
        "answers": dict(row[2]),
        "seed": row[3],
        "sample_size": row[4],
        "words": list(row[5]),
        "words_applied": row[6] is not None,
    }


def own_size(draw: dict[str, Any]) -> int:
    """How many entries the draw was made to hold; none stored is the old rule (before 0239)."""
    return int(draw["sample_size"] or SPOT_CHECK_OLD_SAMPLE_SIZE)


def draw_entries(ids: list[uuid.UUID], seed: int, size: int) -> list[uuid.UUID]:
    """`size` of `ids` chosen by `seed` (all of them, sorted, when there are fewer). The order they arrive in does
    not change the draw."""
    ordered = sorted(ids)
    if len(ordered) <= size:
        return ordered
    return random.Random(seed).sample(ordered, size)  # noqa: S311  (a sample, not a secret)


async def find(conn: AsyncConnection, case_id: uuid.UUID, focus_version_id: uuid.UUID) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"select {_COLUMNS} from app.focus_spot_checks where case_id = %s and focus_version_id = %s",
        (case_id, focus_version_id),
    )
    row = await cur.fetchone()
    return None if row is None else _draw(row)


async def keep_drawable(
    conn: AsyncConnection, case_id: uuid.UUID, draw: dict[str, Any], pile: list[uuid.UUID]
) -> dict[str, Any]:
    """Make the stored draw hold only entries that exist and can be read, so the expert can always finish.

    A drawn entry without an answer that is gone (its page was cut again) or whose page is set aside is replaced by
    another entry of the pile not drawn yet, by the same seeded method; when the pile has none left the draw shrinks.
    A draw shorter than the sample (it shrank, and entries became readable again) is topped up the same way, and is
    then no longer finished while the new entries have no answer. An entry that has an answer stays drawn, with its
    answer (the report counts it), and so does one that a later sort raised. `pile` is what may be drawn from: the
    live pile (pages not set aside) without the must-read core. Returns the draw as it now is."""
    ids: list[uuid.UUID] = draw["entry_ids"]
    live = await live_ids(conn, case_id, ids)
    dead = [i for i in ids if i not in live and str(i) not in draw["answers"]]
    short = max(0, own_size(draw) - len(ids))
    taken = set(ids)
    pool = [i for i in pile if i not in taken]
    if not dead and not (short and pool):
        return draw
    picks = draw_entries(pool, int(draw["seed"]), len(dead) + short)
    kept = [i for i in ids if i not in dead] + picks
    cur = await conn.execute(
        "update app.focus_spot_checks set entry_ids = %s,"
        " answered_at = case when cardinality(%s::uuid[]) = (select count(*) from jsonb_object_keys(answers))"
        " then coalesce(answered_at, now()) end"
        " where id = %s and entry_ids = %s",
        (kept, kept, draw["id"], ids),
    )
    if cur.rowcount == 1:
        return {**draw, "entry_ids": kept}
    cur = await conn.execute(  # someone else got there first, or this person may not change the draw
        f"select {_COLUMNS} from app.focus_spot_checks where id = %s", (draw["id"],)
    )
    row = await cur.fetchone()
    return draw if row is None else _draw(row)


async def intended_size(conn: AsyncConnection, case_id: uuid.UUID, version: int | None, draw: dict[str, Any]) -> int:
    """How many entries the draw is meant to hold: the size it was made under, or the whole pile (without the must-read
    core) when it is smaller. The pile counts entries on pages that are set aside, so a draw cut short by setting pages
    aside still reads as short."""
    cur = await conn.execute(
        "select count(*) from app.entry_focus_scores s join app.focus_versions v on v.id = s.focus_version_id"
        " join app.record_entries e on e.id = s.entry_id"
        " where s.case_id = %s and v.version = %s and s.band = 'none' and not s.core",
        (case_id, version),
    )
    row = await cur.fetchone()
    return min(own_size(draw), int(row[0]) if row else 0)


async def live_ids(conn: AsyncConnection, case_id: uuid.UUID, entry_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Those of `entry_ids` that still exist and whose page is not set aside."""
    cur = await conn.execute(
        "select e.id from app.record_entries e join app.pages p on p.id = e.page_id"
        " where e.bundle_id = (select bundle_id from app.cases where id = %s) and e.id = any(%s) and not p.quarantined",
        (case_id, entry_ids),
    )
    return {row[0] for row in await cur.fetchall()}


async def create(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    focus_version_id: uuid.UUID,
    person_id: uuid.UUID,
    pile: list[uuid.UUID],
) -> None:
    """Keep one draw for the version (a second request at the same moment keeps the first)."""
    seed = secrets.randbits(62)
    drawn = draw_entries(pile, seed, SAMPLE_SIZE)
    await conn.execute(
        "insert into app.focus_spot_checks (case_id, focus_version_id, seed, entry_ids, sample_size, created_by,"
        " answered_at) values (%s, %s, %s, %s, %s, %s, case when cardinality(%s::uuid[]) = 0 then now() end)"
        " on conflict (case_id, focus_version_id) do nothing",
        (case_id, focus_version_id, seed, drawn, SAMPLE_SIZE, person_id, drawn),
    )


async def entries(
    conn: AsyncConnection, case_id: uuid.UUID, entry_ids: list[uuid.UUID], person_id: uuid.UUID
) -> list[dict[str, Any]]:
    """The drawn entries in page order, each with whether `person_id` has read its page in this case (another case
    may stand on the same bundle, ADR 0034)."""
    cur = await conn.execute(
        "select e.id, e.kind, e.event_date, p.bundle_page_no, e.date_basis, p.id,"
        " exists (select 1 from app.page_reads r where r.case_id = %s and r.page_id = p.id and r.person_id = %s)"
        " from app.record_entries e join app.pages p on p.id = e.page_id"
        " where e.bundle_id = (select bundle_id from app.cases where id = %s)"
        " and e.id = any(%s) and not p.quarantined"
        " order by p.bundle_page_no, e.first_n",
        (case_id, person_id, case_id, entry_ids),
    )
    out: list[dict[str, Any]] = []
    for entry_id, kind, event_date, page_no, date_basis, page_id, read in await cur.fetchall():
        out.append(
            {
                "id": entry_id,
                "kind": kind,
                "event_date": event_date,
                "date_basis": date_basis,
                "page": page_no,
                "read": bool(read),
                "page_id": page_id,
            }
        )
    settled = await checked_date_entries(conn, case_id, [e["id"] for e in out])
    return [{**e, "date_basis": None} if e["id"] in settled else e for e in out]


async def record_answer(conn: AsyncConnection, draw_id: uuid.UUID, entry_id: uuid.UUID, answer: str) -> None:
    """Set the answer for one drawn entry and note when the last one was given."""
    await conn.execute(
        "update app.focus_spot_checks set answers = answers || %s::jsonb where id = %s",
        (json.dumps({str(entry_id): answer}), draw_id),
    )
    await conn.execute(
        "update app.focus_spot_checks set answered_at = now()"
        ""
        " where id = %s and answered_at is null"
        " and (select count(*) from jsonb_object_keys(answers)) = cardinality(entry_ids)",
        (draw_id,),
    )


async def lock(conn: AsyncConnection, draw_id: uuid.UUID) -> dict[str, Any]:
    """The draw as it is now, held until the request ends, so two requests at once cannot both change its words."""
    cur = await conn.execute(f"select {_COLUMNS} from app.focus_spot_checks where id = %s for update", (draw_id,))
    row = await cur.fetchone()
    assert row is not None  # the caller has just read it, and a draw is never deleted while its case is there
    return _draw(row)


async def add_word(conn: AsyncConnection, draw_id: uuid.UUID, term: str) -> None:
    await conn.execute("update app.focus_spot_checks set words = words || %s::text where id = %s", (term, draw_id))


async def words_applied(conn: AsyncConnection, draw_id: uuid.UUID) -> None:
    await conn.execute("update app.focus_spot_checks set words_applied_at = now() where id = %s", (draw_id,))
