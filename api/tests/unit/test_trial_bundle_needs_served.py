"""N-046: a court bundle is matched to the pages the served report relies on, so before a report is served the
upload and the re-issue are refused (409 `not_served`) without reading the file or storing anything."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.core.errors import ApiError
from app.features.trial import routes_concordance as routes

pytestmark = pytest.mark.anyio


class _NothingServed:
    """A connection on which every query finds no row; a write would be a fault."""

    async def execute(self, query: str, params: object = None) -> _NothingServed:
        assert query.lstrip().lower().startswith("select"), "nothing may be written"
        return self

    async def fetchone(self) -> None:
        return None


class _Unread:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError("the file must not be read or stored")


async def _refused(call: Any) -> None:
    with pytest.raises(ApiError) as refused:
        await call
    assert (refused.value.status, refused.value.code) == (409, "not_served")


async def test_a_court_bundle_cannot_be_added_before_the_report_is_served() -> None:
    conn: Any = _NothingServed()
    await _refused(
        routes.upload_court_bundle(uuid.uuid4(), _Unread(), conn, None, _Unread(), _Unread())  # type: ignore[arg-type]
    )


async def test_a_court_bundle_cannot_be_reissued_before_the_report_is_served(monkeypatch: pytest.MonkeyPatch) -> None:
    async def found(conn: object, query: str, params: object) -> dict[str, Any]:
        return {"status": "matched", "hearing_id": None, "version": 1}

    monkeypatch.setattr(routes.repo, "one", found)
    conn: Any = _NothingServed()
    await _refused(
        routes.supersede_court_bundle(  # type: ignore[call-arg]
            uuid.uuid4(),
            uuid.uuid4(),
            _Unread(),
            conn,
            None,
            _Unread(),
            _Unread(),  # type: ignore[arg-type]
        )
    )
