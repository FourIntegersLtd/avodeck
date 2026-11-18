"""A migration may splice a table in beside `case_subject_keys` only once that name is in the purge order.

`supabase start` applies every migration in order on an empty database. The purge order (`app.case_purge_order()`)
first holds `case_subject_keys` in the migration that restates it as a fixed list; a splice that requires the name
before then fails the whole build. A table owned by an earlier range is spliced in by a later migration (the 90xx
range runs last).
"""

from __future__ import annotations

import re
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parents[3] / "supabase" / "migrations"
NEEDS_IT = "case_subject_keys is not in the purge order"


def _number(path: Path) -> int:
    return int(path.name.split("_", 1)[0])


def test_no_migration_requires_case_subject_keys_before_the_purge_order_holds_it() -> None:
    files = sorted(MIGRATIONS.glob("[0-9][0-9][0-9][0-9]_*.sql"), key=_number)
    holds = [_number(p) for p in files if re.search(r"array\[[^\]]*'case_subject_keys'", p.read_text())]
    assert holds, "no migration restates the purge order with case_subject_keys"
    too_early = [p.name for p in files if NEEDS_IT in p.read_text() and _number(p) < min(holds)]
    assert too_early == []
