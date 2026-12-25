"""Slice F, WRONG-006: the sentences for what the software could not read reliably, for one, several and none."""

from __future__ import annotations

import pytest

from app.features.report.scope_unread import SoftwareUnread, unread_lines

ABOUT = "These figures are about Avodeck's reading, not mine."


@pytest.mark.parametrize(
    ("failed", "empty", "said"),
    [
        (1, 0, "Avodeck listed no facts from 1 page because it could not read it properly."),
        (2, 0, "Avodeck listed no facts from 2 pages because it could not read them properly."),
        (0, 1, "Avodeck listed no facts from 1 page because it found nothing to list on it."),
        (0, 2, "Avodeck listed no facts from 2 pages because it found nothing to list on them."),
        (
            156,
            18,
            "Avodeck listed no facts from 174 pages: it could not read 156 pages properly, and it found nothing"
            " to list on 18 pages.",
        ),
        (
            1,
            1,
            "Avodeck listed no facts from 2 pages: it could not read 1 page properly, and it found nothing to"
            " list on 1 page.",
        ),
    ],
)
def test_the_pages_with_no_facts(failed: int, empty: int, said: str) -> None:
    lines = unread_lines(SoftwareUnread(failed, empty, 0), "en")
    assert lines[0] == said
    assert lines[1].startswith(ABOUT) and len(lines) == 2


@pytest.mark.parametrize(("entries", "counted"), [(1, "1 entry: it is"), (201, "201 entries: each is")])
def test_the_entries_carry_the_name_of_their_group(entries: int, counted: str) -> None:
    lines = unread_lines(SoftwareUnread(0, 0, entries), "en")
    assert f'Avodeck\'s group "Could not be read reliably" holds {counted} on a page that is handwritten' in lines[0]
    assert lines[1].startswith(ABOUT) and len(lines) == 2


def test_with_nothing_found_nothing_is_said() -> None:
    """Zero is what the software noticed, not proof that everything was read well, so the report claims nothing."""
    assert unread_lines(SoftwareUnread(0, 0, 0), "en") == []
