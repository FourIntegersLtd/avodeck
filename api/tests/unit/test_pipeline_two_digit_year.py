"""N-005: a two-digit year never falls before the date of birth or after the day the bundle was received."""

from __future__ import annotations

import datetime as dt

from app.core.packs import default_library
from app.features import pipeline  # noqa: F401  (registers the fact date resolver)
from app.features.pipeline import date_repair, dates

ORDERED = [("w1", "21/10/24"), ("w2", "Hb"), ("w3", "112")]
LINES = {"w1": 1, "w2": 1, "w3": 1}
BIRTH = dt.date(1950, 2, 1)


def _dated(anchor: dt.date) -> tuple[dt.date | None, str | None]:
    pack = default_library().combine("gb-eaw", "clin-neg-breach", "general-practice")
    when, basis, _ = date_repair.resolve_dated(
        "result", {}, ["w2", "w3"], ORDERED, set(), LINES, pack, anchor=anchor, dates_of_birth=[BIRTH]
    )
    return when, basis


def test_the_year_is_the_latest_one_on_or_before_the_day_the_bundle_was_received() -> None:
    assert _dated(dt.date(2026, 12, 1)) == (dt.date(2024, 10, 21), dates.LINE_ABOVE)


def test_a_year_that_fits_no_century_gives_no_date() -> None:
    """2024 is after the day received and 1924 is before the birth: neither is shown as a date."""
    assert _dated(dt.date(2024, 1, 1)) == (None, None)
