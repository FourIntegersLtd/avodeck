"""R4-10 (rule 7): the date of birth is what the identifier strip looks for, so a misread one hides nothing.

A year needs four figures, the date is never in the future, and a day or month that cannot be is refused in
every order a pack may write dates, never read the other way round."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from typing import cast

import pytest

from app.core.packs import MergedPack
from app.features.setup.identity import read_date_of_birth
from tests.support.packs import BOTH
from tests.unit.test_setup_prefill_checks import pack_for

# 4 March 1961, the same day and month swapped where that cannot be, and a two-figure year.
WRITTEN = {
    "DMY": ("04/03/1961", "03/14/1961", "14/03/61"),
    "MDY": ("03/04/1961", "14/03/1961", "03/14/61"),
    "YMD": ("1961/03/04", "1961/14/03", "61/03/14"),
}


def pack_with(order: str) -> MergedPack:
    """The fixture packs give DMY and MDY; no pack writes YMD yet, so it is stood in for."""
    for combo in BOTH:
        pack = pack_for(combo)
        if pack.date_order == order:
            return pack
    return cast(MergedPack, SimpleNamespace(date_order=order, language="en"))


@pytest.mark.parametrize("order", sorted(WRITTEN))
def test_a_whole_date_is_read_in_the_packs_order(order: str) -> None:
    pack = pack_with(order)
    assert read_date_of_birth(WRITTEN[order][0], pack) == date(1961, 3, 4)
    assert read_date_of_birth("1961-03-04", pack) == date(1961, 3, 4)
    assert read_date_of_birth("4 March 1961", pack) == date(1961, 3, 4)


@pytest.mark.parametrize("order", sorted(WRITTEN))
def test_an_impossible_month_is_refused_and_never_swapped(order: str) -> None:
    pack = pack_with(order)
    assert read_date_of_birth(WRITTEN[order][1], pack) is None


@pytest.mark.parametrize("order", sorted(WRITTEN))
def test_an_impossible_day_is_refused(order: str) -> None:
    text = {"DMY": "31/02/1961", "MDY": "02/31/1961", "YMD": "1961/02/31"}[order]
    assert read_date_of_birth(text, pack_with(order)) is None


@pytest.mark.parametrize("order", sorted(WRITTEN))
def test_a_two_figure_year_is_refused(order: str) -> None:
    pack = pack_with(order)
    assert read_date_of_birth(WRITTEN[order][2], pack) is None
    assert read_date_of_birth("4 March 61", pack) is None


@pytest.mark.parametrize("order", sorted(WRITTEN))
def test_a_date_of_birth_in_the_future_is_refused(order: str) -> None:
    ahead = date.today() + timedelta(days=2)
    assert read_date_of_birth(ahead.isoformat(), pack_with(order)) is None
