"""Slice F, WRONG-006: the sentences for what the software could not read reliably, for one, several and none."""

from __future__ import annotations

import pytest

from app.features.report.scope_unread import SoftwareUnread, unread_lines

ABOUT = "These figures are about Avodeck's reading, not mine."
COPY = (
    "Avodeck suggested 1 page with no facts listed as a copy of another page, which I have not confirmed."
    " Avodeck's count of pages with no facts listed does not include it; any entries on it are counted in the"
    " entry figures."
)
COPIES = (
    "Avodeck suggested 3 pages with no facts listed as copies of other pages, which I have not confirmed."
    " Avodeck's count of pages with no facts listed does not include them; any entries on them are counted in the"
    " entry figures."
)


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
def test_the_entries_not_read_reliably_are_counted_and_name_no_group(entries: int, counted: str) -> None:
    lines = unread_lines(SoftwareUnread(0, 0, entries), "en")
    assert f"Avodeck could not read {counted.replace(': ', ' reliably: ')} on a page that is handwritten" in lines[0]
    assert "group" not in lines[0]  # the reading order has no group of that name any more
    assert lines[1].startswith(ABOUT) and len(lines) == 2


def test_with_nothing_found_nothing_is_said() -> None:
    """Zero is what the software noticed, not proof that everything was read well, so the report claims nothing."""
    assert unread_lines(SoftwareUnread(0, 0, 0), "en") == []


def test_a_copy_the_software_suggested_is_named_as_left_out_of_the_page_figures() -> None:
    """The bundle screen shows such a page as set aside, so the figure leaves it out, and the report says it did."""
    lines = unread_lines(SoftwareUnread(2, 0, 0, 1), "en")
    assert lines[1].startswith(ABOUT) and lines[2:] == [COPY]
    assert unread_lines(SoftwareUnread(0, 0, 4, 3), "en")[2:] == [COPIES]
    assert unread_lines(SoftwareUnread(0, 0, 0, 3), "en") == [COPIES]  # said even with no other figure
