"""Slice F, N-041: the final check counts a question as answered by the writing screens' rule (`answered_count`),
not by whether an opinion row holds any characters."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.contracts.step_meters import answered_count
from app.features.report import checks

pytestmark = pytest.mark.anyio


def inputs(*opinions: tuple[str, str | None]) -> tuple[Any, list[uuid.UUID]]:
    ids = [uuid.uuid4() for _ in opinions]
    return (
        SimpleNamespace(
            conn=None,
            crypto=None,
            case_id=uuid.uuid4(),
            pack=None,
            questions=[SimpleNamespace(id=i) for i in ids],
            opinions=[SimpleNamespace(question_id=i, body=b, view=v) for i, (b, v) in zip(ids, opinions, strict=True)],
        ),
        ids,
    )


async def run(i: Any, answered: int) -> checks.Result:
    async def count(*_: Any) -> tuple[int, int]:
        return answered, len(i.questions)

    with answered_count.override(count):
        return await checks._questions_answered(i, checks.Result("questions_answered", "core"))


async def test_an_opinion_holding_only_a_clip_is_not_an_answer() -> None:
    i, ids = inputs(("It was reasonable.", "met"), (" [[clip:1]] \n", "met"))
    out = await run(i, 1)
    assert out.outcome == "failed"
    assert out.fixes == [{"screen": "S15", "item": str(ids[1])}]
    assert (out.checked, out.total) == (2, None)


async def test_words_with_no_view_chosen_are_not_an_answer() -> None:
    i, ids = inputs(("It was reasonable.", "met"), ("It was not.", None))
    out = await run(i, 1)
    assert out.fixes == [{"screen": "S15", "item": str(ids[1])}]


async def test_it_passes_when_the_writing_screens_count_every_question() -> None:
    i, _ = inputs(("It was reasonable.", None))
    assert (await run(i, 1)).outcome == "passed"
