"""There is no `clips` flag: clips (decision 0040) are always on, so migration 0086 deletes the row 0085 seeded.

Only the seeded global row is looked for: other tests add a `clips` row for one person, set off, to prove that
nothing reads it, and those rows may still be in a shared test database.
"""

from __future__ import annotations

import psycopg


def test_the_seeded_global_clips_flag_row_is_gone(admin: psycopg.Connection) -> None:
    rows = admin.execute("select 1 from app.feature_flags where key = 'clips' and scope = 'global'").fetchall()
    assert rows == []
