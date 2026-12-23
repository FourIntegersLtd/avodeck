"""Slice F, R2-11: the pack says which report section holds a required part, and one word is not content."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.features.report import checks

pytestmark = pytest.mark.anyio


def pack(*items: dict[str, str]) -> Any:
    return SimpleNamespace(
        report_sections=lambda: [{"key": "summary"}, {"key": "zz_reading"}],
        report_appendices=lambda: [],
        compliance_checklist=lambda: {"items": list(items)},
    )


async def unmet(the_pack: Any, paragraphs: list[tuple[str, str]], ticked: tuple[str, ...] = ()) -> list[str]:
    inputs = SimpleNamespace(
        pack=the_pack,
        paragraphs=[SimpleNamespace(section=section, text=text) for section, text in paragraphs],
        addressed=list(ticked),
    )
    result = await checks._required_contents(inputs, checks.Result("required_contents_present", "pack"))  # type: ignore[arg-type]
    return [f["item"] for f in result.fixes]


async def test_the_section_the_pack_names_is_where_the_part_is_looked_for() -> None:
    named = pack({"key": "zz_part", "section": "zz_reading"})
    assert checks.found_in(named) == {"zz_part": "zz_reading"}
    assert await unmet(named, [], ticked=("zz_part",)) == ["zz_reading"], "a tick does not stand in for the section"
    assert await unmet(named, [("zz_reading", "Two sources.")]) == []


async def test_a_one_word_section_does_not_count_as_the_part() -> None:
    named = pack({"key": "summary", "section": "summary"})
    assert await unmet(named, [("summary", "Done.")]) == ["summary"]
    assert await unmet(named, [("summary", "Done."), ("summary", "  ")]) == ["summary"]
    assert await unmet(named, [("summary", "Care fell short.")]) == []


async def test_a_part_the_pack_names_no_section_for_stays_a_hand_tick() -> None:
    unnamed = pack({"key": "summary"})
    assert checks.found_in(unnamed) == {}
    assert await unmet(unnamed, [], ticked=("summary",)) == []


async def test_a_part_naming_a_section_the_case_does_not_have_stays_a_hand_tick() -> None:
    elsewhere = pack({"key": "zz_part", "section": "zz_missing"})
    assert checks.found_in(elsewhere) == {}
    assert await unmet(elsewhere, [], ticked=("zz_part",)) == []
