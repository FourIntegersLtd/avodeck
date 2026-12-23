"""A-13: a chronology line says its date once, though the record's words start with it."""

import uuid
from datetime import UTC, date, datetime

from app.core import packs
from app.core.contracts.facts import Fact
from app.features.report.assemble import _chronology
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
