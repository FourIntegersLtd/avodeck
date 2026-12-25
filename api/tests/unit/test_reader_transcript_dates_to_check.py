"""The transcript's contents never gives a date to check as if it were certain."""

import uuid
from datetime import date

from app.core.contracts.record_entries import RecordEntry
from app.features.reader.transcript import _details


def _entry(on: date, basis: str | None = None) -> RecordEntry:
    return RecordEntry(uuid.uuid4(), uuid.uuid4(), 1, "consultation", 1, 2, None, None, on, basis)


def test_a_date_to_check_is_left_out_of_the_range_and_its_year_says_so() -> None:
    entries = [
        _entry(date(1945, 6, 3), "please_check"),
        _entry(date(2019, 3, 1), "printed"),
        _entry(date(2021, 1, 5), "please_check"),
        _entry(date(2021, 2, 5)),
    ]
    got = _details(entries, [("a", "label")] * len(entries))["a"]
    assert (got.first_date, got.last_date) == (date(2019, 3, 1), date(2021, 2, 5))
    assert [(year, count, unsure) for year, _, count, unsure in got.years] == [
        (1945, 1, True),
        (2019, 1, False),
        (2021, 2, False),
    ]
