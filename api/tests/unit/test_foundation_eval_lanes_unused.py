"""What the paid run's first re-score showed wrong in the figures themselves. Every model here is a stand-in; all
words are made up."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.evals import lanes_live, lanes_report
from tests.unit.test_foundation_eval_lanes_fixes import Pages, pages_request
from tests.unit.test_foundation_eval_lanes_live import Slow, client, request
from tests.unit.test_foundation_eval_lanes_second import gold, got
from tests.unit.test_foundation_eval_lanes_third import charged, paid

pytestmark = pytest.mark.anyio


async def test_a_replay_counts_the_answers_it_paid_for_and_never_asked_for(tmp_path: Path) -> None:
    """The run asked twice because it refused the first answer; the replay takes the first and stops."""
    first = paid(tmp_path, "a.jsonl", Pages())
    for _ in range(2):
        await first.invoke(pages_request(1, 2))

    inner = lanes_live.ReplayClient(tmp_path / "a.jsonl")
    replayed = client(tmp_path, inner, 100)
    await replayed.invoke(pages_request(1, 2))
    left = inner.saved.unused_charges()
    assert charged(replayed) + sum(x["pounds"] for x in left) == pytest.approx(charged(first))
    assert {x["lane"] for x in left} == {first.records[0]["lane"]}
    assert sorted(n for x in left for n in x["pages"]) == [1, 2]


async def test_a_whole_question_never_asked_again_is_counted_too(tmp_path: Path) -> None:
    first = paid(tmp_path, "a.jsonl", Slow())
    for n in (0, 1):
        await first.invoke(request(n))
    inner = lanes_live.ReplayClient(tmp_path / "a.jsonl")
    replayed = client(tmp_path, inner, 100)
    await replayed.invoke(request(0))
    left = inner.saved.unused_charges()
    assert charged(replayed) + sum(x["pounds"] for x in left) == pytest.approx(charged(first))


async def test_a_replay_that_asks_for_everything_has_nothing_left_over(tmp_path: Path) -> None:
    first = paid(tmp_path, "a.jsonl", Pages())
    await first.invoke(pages_request(1, 2))
    inner = lanes_live.ReplayClient(tmp_path / "a.jsonl")
    replayed = client(tmp_path, inner, 100)
    for _ in range(2):  # the second ask is served the same answer again
        await replayed.invoke(pages_request(1, 2))
    assert inner.saved.unused_charges() == []


async def test_unused_answers_are_shown_apart_from_failed_calls_and_counted_by_answer(tmp_path: Path) -> None:
    """One question with three saved answers, one of them used, leaves two."""
    first = paid(tmp_path, "a.jsonl", Pages())
    for _ in range(3):
        await first.invoke(pages_request(1))
    inner = lanes_live.ReplayClient(tmp_path / "a.jsonl")
    replayed = client(tmp_path, inner, 100)
    await replayed.invoke(pages_request(1))
    for charge in inner.saved.unused_charges():
        replayed.carry_charge(charge)
    figures = {
        f["name"]: f
        for f in lanes_report.figures(
            {"pages": {}, "facts": []}, replayed.records, {"facts": []}, failed=replayed.failed
        )
    }
    unused, failed = figures["cost_pounds.answers_not_used"], figures["cost_pounds.retries_and_failed"]
    assert unused["whole"] == 2 and unused["part"] == pytest.approx(charged(first) * 2 / 3)
    assert (failed["part"], failed["whole"]) == (0, 0)


async def test_a_replay_of_a_replay_still_knows_which_answers_were_never_used(tmp_path: Path) -> None:
    first = paid(tmp_path, "a.jsonl", Pages())
    for _ in range(3):
        await first.invoke(pages_request(1))
    inner = lanes_live.ReplayClient(tmp_path / "a.jsonl")
    replayed = client(tmp_path, inner, 100)
    await replayed.invoke(pages_request(1))
    left = inner.saved.unused_charges()
    for charge in left:
        replayed.carry_charge(charge)
    assert [c.get("unused") for c in lanes_live.failed_charges(tmp_path / "run.jsonl")] == [2]
    assert [c.get("unused") for c in left] == [2]


def test_precision_is_also_given_over_the_pages_that_have_expected_facts() -> None:
    """Some pages of the bundle hold facts nobody listed. They still count against the gate, and are shown apart."""

    def found(page: int) -> dict[str, Any]:
        return {**got(test="MCV", value="87", unit="fL"), "page": page, "word_ids": [f"p{page}w1"], "lane": "lane1"}

    state = {"pages": {"1": {"words": []}, "2": {"words": []}}, "facts": [found(1), found(2)]}
    made = lanes_report.figures(state, [], {"facts": [gold("87 fL", "MCV 87 fL", test="MCV")]})
    figures = {f["name"]: f for f in made}
    strict, apart = figures["precision.blended"], figures["precision.pages_with_expected_facts"]
    assert (strict["part"], strict["whole"], strict["gate"]) == (1, 2, 0.95)
    assert (apart["part"], apart["whole"], apart["gate"]) == (1, 1, None)
