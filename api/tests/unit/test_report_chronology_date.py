"""A-13: a chronology line says its date once, though the record's words start with it."""

import uuid
from datetime import UTC, date, datetime

from app.core import packs
from app.core.contracts.facts import Fact
from app.features.report.assemble import _chronology, _without_leading_date
from tests.support.packs import FIXTURE_ROOT, LAUNCH, LAUNCH_ROOT


def _fact(value: str, page: uuid.UUID) -> Fact:
    return Fact(
        id=uuid.uuid4(),
        case_id=uuid.uuid4(),
        page_id=page,
        kind="consultation",
        value=value,
        word_ids=["w1"],
        event_date=date(2021, 3, 12),
        status="verified",
        version=1,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def test_a_leading_date_in_the_words_is_not_printed_twice() -> None:
    pack = packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT).combine(*LAUNCH.codes)
    page = uuid.uuid4()
    lines = _chronology(
        [
            _fact("12/03/2021 Seen with a cough", page),
            _fact("12 March 2021: reviewed", page),
            _fact("Seen 14/03/2021 again", page),
        ],
        {page: 3},
        pack,
        pack.language,
        "page",
    )
    assert [p.text for p in lines] == [
        "12/03/2021 Seen with a cough [p.3]",
        "12/03/2021 reviewed [p.3]",
        "12/03/2021 Seen 14/03/2021 again [p.3]",
    ]


def test_taking_the_date_off_never_takes_a_minus_sign_or_a_range() -> None:
    """R4-03: a minus sign stays with its number, and a range keeps both of its dates."""
    pack = packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT).combine(*LAUNCH.codes)
    on = date(2021, 3, 12)
    kept = {
        "12/03/2021 -2.5 T-score spine": "-2.5 T-score spine",
        "12/03/2021: -2.5 T-score spine": "-2.5 T-score spine",
        "12/03/2021 - 14/03/2021 admitted": "12/03/2021 - 14/03/2021 admitted",
        "12/03/2021 \u2013 14/03/2021 admitted": "12/03/2021 \u2013 14/03/2021 admitted",
        "12/03/2021 -14/03/2021 admitted": "12/03/2021 -14/03/2021 admitted",
        "12/03/2021 - 14 to 16 admitted": "12/03/2021 - 14 to 16 admitted",
        "12/03/2021 - seen with a cough": "seen with a cough",
    }
    for value, expected in kept.items():
        assert _without_leading_date(value, on, pack) == expected, value


def test_a_leading_date_however_it_is_written_is_taken_off() -> None:
    """R4-09: two-figure years, ordinals and dotted dates, read in the pack's order; another day stays."""
    pack = packs.load_library(LAUNCH_ROOT, FIXTURE_ROOT).combine(*LAUNCH.codes)
    on = date(2021, 3, 12)
    for value in ("12/03/21 seen", "12.3.2021 seen", "12-03-2021 seen", "12th March 2021 seen", "12 Mar 21 seen"):
        assert _without_leading_date(value, on, pack) == "seen", value
    for value in ("12/03/19 seen", "03/12/2021 seen", "12/03/1921 seen"):
        assert _without_leading_date(value, on, pack) == value, value
