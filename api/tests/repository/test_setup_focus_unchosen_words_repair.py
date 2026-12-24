"""Pack words a confirm ticked by itself before audit row FR-02 was fixed go back to unticked once (migration 0384).

A tick by the expert has always left an audit row for the word; the confirm left none. A version already recorded is
never edited, so what earlier reports say of it stands.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import psycopg

from tests.support.focus import add_focus_issue, add_focus_term, add_focus_version
from tests.support.seed import Seed

MIGRATIONS = Path(__file__).resolve().parents[3] / "supabase" / "migrations"


def test_only_pack_words_nobody_ticked_are_unticked(admin: psycopg.Connection, seed: Seed) -> None:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert)
    issue = add_focus_issue(admin, case)
    nobody = add_focus_term(admin, case, issue, "alpha", origin="pack", status="accepted")
    ticked = add_focus_term(admin, case, issue, "beta", origin="pack", status="accepted")
    model = add_focus_term(admin, case, issue, "gamma", origin="ai", status="accepted")
    typed = add_focus_term(admin, case, issue, "delta", origin="expert")
    waiting = add_focus_term(admin, case, issue, "epsilon", origin="pack", status="suggested")
    add_focus_version(admin, case, 1, expert, {"issues": [], "terms": [{"id": str(nobody), "term": "alpha"}]})
    admin.execute(
        "insert into app.audit_log (person_id, case_id, action, target) values (%s, %s, 'focus.term_changed', %s)",
        (expert, case, f"focus_term:{ticked}"),
    )
    (script,) = MIGRATIONS.glob("0384_setup_*.sql")
    for _ in range(2):  # safe to run again
        admin.execute(script.read_text())
    found: dict[Any, Any] = dict(
        admin.execute("select id, status from app.focus_terms where case_id = %s", (case,)).fetchall()
    )
    assert found == {
        nobody: "removed",
        ticked: "accepted",
        model: "accepted",
        typed: "accepted",
        waiting: "suggested",
    }
    kept = admin.execute("select snapshot from app.focus_versions where case_id = %s", (case,)).fetchone()
    assert kept is not None and [t["term"] for t in kept[0]["terms"]] == ["alpha"]
