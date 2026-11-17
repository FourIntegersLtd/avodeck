"""There is no `clips` flag: clips (decision 0040) are always on, so migration 0086 deletes every row of it."""

from __future__ import annotations

import psycopg


def test_no_clips_flag_row_exists_in_any_scope(admin: psycopg.Connection) -> None:
    rows = admin.execute("select scope, scope_id from app.feature_flags where key = 'clips'").fetchall()
    assert rows == []
