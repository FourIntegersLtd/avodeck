"""N-014: the drafted email never prints an empty list."""

from __future__ import annotations

import pytest

from app.core.packs import default_library
from app.features.pipeline import missing
from tests.support.packs import BOTH, Combo


def _body(combo: Combo, missing_lines: list[str], copy_lines: list[str]) -> str:
    pack = default_library().combine(*combo.codes)
    return missing.request_wording(
        pack, case_reference="AB/1", missing_lines=missing_lines, copy_lines=copy_lines, expert_name="Dr A"
    )["body"]


def _heading(body_with_both: str, item: str) -> str:
    lines = body_with_both.split("\n")
    return lines[lines.index(item) - 1]


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.codes[0])
def test_an_empty_list_and_its_heading_are_left_out(combo: Combo) -> None:
    both = _body(combo, ["- one record"], ["- one page"])
    missing_heading, copy_heading = _heading(both, "- one record"), _heading(both, "- one page")

    only_missing = _body(combo, ["- one record"], [])
    assert missing_heading in only_missing and copy_heading not in only_missing
    only_copies = _body(combo, [], ["- one page"])
    assert copy_heading in only_copies and missing_heading not in only_copies
    neither = _body(combo, [], [])
    assert missing_heading not in neither and copy_heading not in neither
    for body in (only_missing, only_copies, neither):
        assert "-" not in body.split("\n") and "\n\n\n" not in body
