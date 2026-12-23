"""R5-06: what trial builds from the served report is open once any version is served (not only a main report),
and each refusal before that keeps the trial screen's own wording."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from app.core.contracts.served import AFTER_SERVING_TYPES
from app.core.errors import ApiError
from app.features.trial import routes_concordance, routes_meetings, routes_offline, routes_pack

pytestmark = pytest.mark.anyio


class _Served:
    """A connection over a case whose served versions have these types; anything but a read is a fault."""

    def __init__(self, *types: str) -> None:
        self.types = types
        self.row: tuple[uuid.UUID] | None = None

    async def execute(self, query: str, params: Any = None) -> _Served:
        assert query.lstrip().lower().startswith("select"), "nothing may be written"
        excluded = params[1]
        self.row = (uuid.uuid4(),) if any(t not in excluded for t in self.types) else None
        return self

    async def fetchone(self) -> tuple[uuid.UUID] | None:
        return self.row


class _Passed(Exception):
    """Raised by the first step after the served check."""


async def _passed(*args: object, **kwargs: object) -> Any:
    raise _Passed


class _Ports:
    class hearings:
        belongs = staticmethod(_passed)


def _upload(conn: Any) -> Any:
    return routes_concordance.upload_court_bundle(uuid.uuid4(), None, conn, None, None, None)  # type: ignore[arg-type]


def _supersede(conn: Any) -> Any:
    return routes_concordance.supersede_court_bundle(
        uuid.uuid4(),
        uuid.uuid4(),
        None,
        conn,
        None,
        None,
        None,  # type: ignore[arg-type]
    )


def _meeting(conn: Any) -> Any:
    body: Any = type("Body", (), {"type": "any", "hearing_id": None})()
    return routes_meetings.create_meeting(uuid.uuid4(), body, conn, None, None, None)  # type: ignore[arg-type]


def _pack(conn: Any) -> Any:
    return routes_pack.build_pack(uuid.uuid4(), conn, None)  # type: ignore[arg-type]


def _offline(conn: Any) -> Any:
    return routes_offline.content(conn, None, None, None, uuid.uuid4())  # type: ignore[arg-type]


ROUTES: list[tuple[Callable[[Any], Any], str]] = [
    (_upload, "The report has not been served yet."),
    (_supersede, "The report has not been served yet."),
    (_meeting, "Serve the report before setting this up."),
    (_pack, "A trial pack is built from the served report. Serve it first."),
    (_offline, "The offline copy is made from the served report. Serve it first."),
]


@pytest.fixture(autouse=True)
def next_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    async def current_row(*args: object) -> dict[str, Any]:
        return {"status": "matched", "hearing_id": None, "version": 1}

    monkeypatch.setattr(routes_concordance.repo, "one", current_row)
    monkeypatch.setattr(routes_concordance, "current", _Ports)
    monkeypatch.setattr(routes_concordance, "pdf_body", _passed)
    monkeypatch.setattr(routes_meetings, "meeting_type", lambda pack, kind: {})
    monkeypatch.setattr(routes_meetings, "current", _Ports)
    monkeypatch.setattr(routes_pack.registry, "enqueue", _passed)
    monkeypatch.setattr(routes_offline, "latest_served", _passed)


@pytest.mark.parametrize(("route", "wording"), ROUTES)
async def test_any_served_version_is_enough(route: Callable[[Any], Any], wording: str) -> None:
    with pytest.raises(_Passed):
        await route(_Served(AFTER_SERVING_TYPES[0]))


@pytest.mark.parametrize(("route", "wording"), ROUTES)
async def test_nothing_served_is_refused_in_the_screens_own_words(route: Callable[[Any], Any], wording: str) -> None:
    with pytest.raises(ApiError) as refused:
        await route(_Served())
    assert (refused.value.status, refused.value.code, refused.value.message) == (409, "not_served", wording)


async def test_the_trial_page_numbers_answer_counts_any_served_version(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_bundle(*args: object) -> None:
        return None

    monkeypatch.setattr(routes_concordance.repo, "current_bundle", no_bundle)
    nothing: Any = None
    conn: Any = _Served(AFTER_SERVING_TYPES[0])
    out = await routes_concordance.get_concordance(uuid.uuid4(), conn, nothing, nothing)
    assert out.served
