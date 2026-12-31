"""Pack words a confirm ticked by itself before audit row FR-02 was fixed go back to unticked once (migration 0384).

A tick by the expert has always left an audit row for the word; the confirm left none. A version already recorded is
never edited, so what earlier reports say of it stands. A word the expert typed in a spot check while it was already
ticked left no such row either, but the spot check holds it, so it stays. Each case touched gets one audit row with no
person, and its words are marked (`unticked_for_you`) so that the screen can say why. How a word was chosen is kept from
migration 0385 on.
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


def run(admin: psycopg.Connection, number: str) -> None:
    (script,) = MIGRATIONS.glob(f"{number}_setup_*.sql")
    for _ in range(2):  # safe to run again
        admin.execute(script.read_text())


def checked(admin: psycopg.Connection, case: Any, expert: Any, version: int, words: list[str], applied: bool) -> None:
    """A spot check of one version, with the words the expert typed during it."""
    of = add_focus_version(admin, case, version, expert)
    admin.execute(
        "insert into app.focus_spot_checks (case_id, focus_version_id, seed, created_by, words, words_applied_at)"
        " values (%s, %s, 1, %s, %s, case when %s then now() end)",
        (case, of, expert, words, applied),
    )


def test_a_word_typed_in_a_spot_check_stays_ticked_and_is_typed(admin: psycopg.Connection, seed: Seed) -> None:
    expert = seed.person()
    case = seed.case(seed.org(members={expert: "owner"}), expert)
    other = seed.case(seed.org(members={expert: "owner"}), expert)
    issue = add_focus_issue(admin, case)
    typed = add_focus_term(admin, case, issue, "Blood count", origin="pack", status="accepted")
    waiting = add_focus_term(admin, case, issue, "alpha", origin="pack", status="accepted")
    elsewhere = add_focus_term(admin, case, issue, "beta", origin="pack", status="accepted")
    checked(admin, case, expert, 1, [" blood   COUNT "], applied=True)
    checked(admin, case, expert, 2, ["alpha"], applied=False)  # collected, never added
    checked(admin, other, expert, 1, ["beta"], applied=True)
    run(admin, "0384")
    run(admin, "0385")
    found: dict[Any, Any] = {
        row[0]: row[1:]
        for row in admin.execute(
            "select id, status, chosen from app.focus_terms where case_id = %s", (case,)
        ).fetchall()
    }
    assert found == {typed: ("accepted", "typed"), waiting: ("removed", None), elsewhere: ("removed", None)}


def test_each_case_touched_is_recorded_once_and_its_words_are_marked(admin: psycopg.Connection, seed: Seed) -> None:
    expert = seed.person()
    org = seed.org(members={expert: "owner"})
    touched, untouched = seed.case(org, expert), seed.case(org, expert)
    issue = add_focus_issue(admin, touched)
    ours = {add_focus_term(admin, touched, issue, word, status="accepted") for word in ("alpha", "beta")}
    add_focus_term(admin, touched, issue, "gamma", status="removed")  # the expert's own untick
    add_focus_term(admin, untouched, add_focus_issue(admin, untouched), "delta", origin="expert")
    run(admin, "0384")
    marked = admin.execute(
        "select id from app.focus_terms where case_id = any(%s) and unticked_for_you", ([touched, untouched],)
    ).fetchall()
    assert {row[0] for row in marked} == ours
    trail = admin.execute(
        "select case_id, person_id, organisation_id, target from app.audit_log"
        " where case_id = any(%s) and action = 'focus.words_unticked'",
        ([touched, untouched],),
    ).fetchall()
    assert trail == [(touched, None, org, f"case:{touched}")]
