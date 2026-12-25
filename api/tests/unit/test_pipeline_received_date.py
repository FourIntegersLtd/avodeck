"""N-019: records cannot have been received after today, counted in the court's time zone."""

from __future__ import annotations

import datetime as dt

from app.features.pipeline.received_date import in_future

LATE = dt.datetime(2026, 6, 1, 23, 30, tzinfo=dt.UTC)  # already 2 June in London


def test_a_day_after_today_is_in_the_future() -> None:
    assert in_future(dt.date(2030, 1, 1), "Europe/London", LATE)


def test_today_and_earlier_are_accepted_in_the_packs_time_zone() -> None:
    assert not in_future(dt.date(2026, 6, 2), "Europe/London", LATE)
    assert in_future(dt.date(2026, 6, 2), "UTC", LATE)
    assert not in_future(dt.date(2024, 1, 1), "Europe/London", LATE)
