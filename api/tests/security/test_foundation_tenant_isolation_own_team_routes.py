"""Every route, called by the victim tenant's own people (audit AUDIT-11): the other half of
`test_foundation_tenant_isolation_http_routes.py`, which calls them as strangers.

The named expert (or organisation owner) is let through on every route that changes something, so the strangers' 404s
mean "not yours"; and four colleagues who are not the named expert get exactly what the permissions matrix says.
A file of its own because CI never splits a file between workers and the two halves share no results.
"""

# ruff: noqa: F811  (fixtures are imported from tests.support.isolation_http and used by name)
from __future__ import annotations

from typing import Any

import pytest
from fastapi.dependencies.models import Dependant

from app.core.auth.permissions import CASE_ACTIONS, allowed
from tests.security.test_foundation_tenant_isolation_http_routes import (
    _PUBLIC,
    _SELF_ONLY_NEVER_CALLED,
    _STAFF_ONLY_PREFIXES,
    _control_person,
    _error_of,
)
from tests.support.isolation_files import STORED_BEFORE_WRITE, dl_env  # noqa: F401  (fixture)
from tests.support.isolation_http import (  # noqa: F401  (fixtures)
    assert_owner_is_let_in,
    changed_tables,
    fill_path,
    fresh,
    iso_app,
    iso_seed,
    iso_send,
    iso_world,
    leaked,
    own_context,
    sample_body,
    sample_query,
    victim_fingerprint,
    walk_routes,
)

pytestmark = pytest.mark.anyio


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


# The same control for every route that changes something: the victim's named expert (or organisation owner) sends a
# valid request for their own objects in a FRESH world (so a delete or a status change cannot affect the next test),
# with the state the route needs seeded by `own_context`. The route must answer neither 404 nor 5xx, except for
# the few routes `assert_owner_is_let_in` names with their exact answer.
_WRITE_CONTROLS = [
    pytest.param(c, id=f"{c.method} {c.path}")
    for c in walk_routes()
    if c.method != "GET"
    and c.placeholders
    and c.path not in _PUBLIC
    and c.path not in _SELF_ONLY_NEVER_CALLED
    and not c.path.startswith(_STAFF_ONLY_PREFIXES)
]
_NO_BODY = ("GET", "DELETE")


@pytest.mark.parametrize("case", _WRITE_CONTROLS)
async def test_the_named_expert_is_let_through_on_every_write_route(  # type: ignore[no-untyped-def]
    case, fresh, iso_send, iso_seed, admin, dl_env
):
    w = fresh
    ctx = own_context(admin, iso_seed, w.victim, case.method, case.path)
    url, _ = fill_path(case.path, w.victim, overrides=ctx.path)
    body = sample_body(case.route) if case.method not in _NO_BODY else None
    if isinstance(body, dict):
        body = {**body, **ctx.body}
    who = w.victim.people[ctx.persona] if ctx.persona else _control_person(w, case.path)
    if (case.method, case.path) in STORED_BEFORE_WRITE:
        await STORED_BEFORE_WRITE[(case.method, case.path)](dl_env, w.victim)
    try:
        response = await iso_send(
            who,
            case.method,
            url,
            json=body,
            params={**sample_query(case.route), **ctx.query},
            headers=ctx.headers,
            timeout=10,
        )
    except TimeoutError:
        return  # a stream opened: the named expert got in
    assert_owner_is_let_in(case.method, case.path, response)


# --- people on the victim's own team: what the permissions matrix says, route by route -------------------------------
# Four people of the victim's organisation who hold no named-expert role: a viewer and an assistant on the case, and
# an owner and an admin of the organisation who are NOT on the case. For each case route the actions it checks are
# looked up in `CASE_ACTIONS`; where the matrix does not give a person ALL of them the answer must be exactly 403 (the
# access check runs first) with nothing of the case in the body and, for a route that changes things, nothing changed.
# Where the matrix gives them the action, a GET must not be refused 403.
MEMBERS = {
    "victim_viewer": ("viewer", "viewer"),  # persona -> (organisation role, case role)
    "victim_assistant": ("assistant", "assistant"),
    "victim_owner": ("owner", None),
    "victim_admin": ("admin", None),
}


# Routes whose handler checks one more action itself, after `require_case_access` passed.
_INLINE_ACTIONS = {"/v1/cases/{case_id}/named-expert/candidates": ["case.reassign_named_expert"]}


def _actions(dependant: Dependant) -> list[str]:
    found: list[str] = []
    for dep in dependant.dependencies:
        action = getattr(dep.call, "case_action", None)
        if action is not None:
            found.append(action)
        found.extend(_actions(dep))
    return found


_MEMBER_CASES = []
for _c in walk_routes():
    if _c.path.startswith("/v1/cases/{case_id}") and _actions(_c.route.dependant):
        _MEMBER_CASES += [pytest.param(p, _c, id=f"{p}|{_c.method} {_c.path}") for p in MEMBERS]


@pytest.mark.parametrize(("persona", "case"), _MEMBER_CASES)
async def test_a_member_of_the_victims_team_gets_what_the_permissions_matrix_says(
    persona: str, case: Any, iso_world: Any, iso_send: Any, admin: Any
) -> None:
    w = iso_world
    org_role, case_role = MEMBERS[persona]
    actions = _actions(case.route.dependant) + _INLINE_ACTIONS.get(case.path, [])
    assert set(actions) <= set(CASE_ACTIONS)
    holds = all(allowed(a, case_role, org_role, "team") for a in actions)
    url, _ = fill_path(case.path, w.victim)
    body = sample_body(case.route) if case.method not in _NO_BODY else None
    mutating = case.method != "GET"
    if holds and mutating:
        pytest.skip("allowed by the matrix: the success side of a write is the named expert's control above")
    before = victim_fingerprint(admin, w.victim) if mutating else {}
    try:
        response = await iso_send(
            w.victim.people[org_role],
            case.method,
            url,
            json=body,
            params=sample_query(case.route),
            timeout=10,
            opened_is_enough=True,
        )
    except TimeoutError:
        assert holds, f"{persona} {case.method} {case.path}: a stream opened for a person the matrix refuses"
        return
    where = f"{persona} {case.method} {case.path} (needs {sorted(set(actions))})"
    if holds:
        assert response.status_code != 403, f"{where}: refused 403 though the matrix allows it ({_error_of(response)})"
        return
    assert response.status_code == 403, f"{where}: status {response.status_code}, the matrix refuses it: expected 403"
    assert not leaked(response, w.victim), f"{where}: the victim's marker is in the refusal"
    if mutating:
        after = victim_fingerprint(admin, w.victim)
        assert changed_tables(before, after, ignore=("sessions",)) == [], f"{where}: a refused request changed rows"
