"""U-052: a printed date before the subject's birth or after today is a misreading to check, never a fact."""

from __future__ import annotations

import datetime as dt

import pytest

from app.core.packs import MergedPack
from app.features.pipeline import dates, extract
from tests.support.packs import BOTH, Combo
from tests.unit.test_pipeline_entries import laid_out, pack_of, whole

BORN = dt.date(1969, 3, 14)
TODAY = dt.date.today()


def written(pack: MergedPack, day: dt.date) -> str:
    first, second = (day.day, day.month) if pack.date_order == "DMY" else (day.month, day.day)
    return f"{first}/{second}/{day.year}"


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
@pytest.mark.parametrize("day", [dt.date(1960, 6, 12), TODAY + dt.timedelta(days=400)], ids=["unborn", "future"])
def test_an_entry_with_an_impossible_date_keeps_it_marked_to_check(combo: Combo, day: dt.date) -> None:
    pack = pack_of(combo)
    ordered, lines = laid_out([f"Seen {written(pack, day)} by the nurse"])
    got = extract.entry_date(whole(ordered), ordered, set(), pack, [BORN], lines)
    assert got == (day, dates.PLEASE_CHECK)


def test_only_a_date_outside_the_subjects_life_is_doubted() -> None:
    later = TODAY + dt.timedelta(days=1)
    for day in (BORN, TODAY):
        assert dates.checked(day, dates.PRINTED, [BORN]) == (day, dates.PRINTED)
    assert dates.checked(dt.date(1969, 3, 13), dates.PRINTED, [BORN]) == (dt.date(1969, 3, 13), dates.PLEASE_CHECK)
    assert dates.checked(later, dates.PRINTED_CENTURY, []) == (later, dates.PLEASE_CHECK)
    assert dates.checked(dt.date(1800, 1, 1), dates.PRINTED, []) == (dt.date(1800, 1, 1), dates.PRINTED)
    assert dates.checked(None, None, [BORN]) == (None, None)


def test_a_pages_dates_leave_out_the_impossible_ones() -> None:
    found = [dates.Printed((), d, None, False) for d in (dt.date(1960, 1, 1), BORN, TODAY + dt.timedelta(days=9))]
    assert dates.printed_dates(found, [BORN]) == [BORN]


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_in_the_future_is_judged_against_the_day_the_records_were_received(combo: Combo) -> None:
    pack = pack_of(combo)
    received, day = dt.date(2020, 1, 1), dt.date(2020, 1, 2)
    assert dates.checked(day, dates.PRINTED, [], received) == (day, dates.PLEASE_CHECK)
    assert dates.checked(received, dates.PRINTED, [], received) == (received, dates.PRINTED)
    ordered, lines = laid_out([f"Seen {written(pack, day)} by the nurse"])
    got = extract.entry_date(whole(ordered), ordered, set(), pack, [], lines, received=received)
    assert got == (day, dates.PLEASE_CHECK)
