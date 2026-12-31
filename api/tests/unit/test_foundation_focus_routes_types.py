"""The shared types for core entries, raises and route runs (decision 0048): a route can only raise, a raise carries
keys and ids and never prose, and an AI raise always says which words, model and prompt it rests on."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.contracts.focus import CoreEntry, EntryRaise, RouteRun, routes_settled

AT = datetime(2026, 1, 2, tzinfo=UTC)
AI = {
    "route": "ai_read",
    "reason_key": "zz_reason",
    "word_ids": ("w1",),
    "model_id": "zz-model",
    "prompt_version": "2026-01-02.1",
}


def raised(**fields: Any) -> EntryRaise:
    return EntryRaise(entry_id=uuid.uuid4(), **fields)


def run(route: str, status: str, **fields: Any) -> RouteRun:
    return RouteRun(route=route, status=status, started_at=AT, finished_at=AT, **fields)  # type: ignore[arg-type]


@pytest.mark.parametrize("reason", ["period", "undated", "kind", "source"])
def test_a_core_entry_says_why(reason: str) -> None:
    assert CoreEntry(entry_id=uuid.uuid4(), reason=reason).reason == reason  # type: ignore[arg-type]


def test_a_core_entry_has_no_other_reason() -> None:
    with pytest.raises(ValidationError):
        CoreEntry(entry_id=uuid.uuid4(), reason="match")  # type: ignore[arg-type]


def test_each_route_raises_with_what_it_rests_on() -> None:
    assert raised(route="words", term_id=uuid.uuid4(), word_ids=("w1",), mention="negated").mention == "negated"
    assert raised(route="codes", reason_key="zz_code", word_ids=("w1",)).word_ids == ("w1",)
    assert raised(route="meaning", reason_key="zz_question").word_ids == ()
    assert raised(route="rules", reason_key="zz_rule").reason_key == "zz_rule"
    assert raised(**AI).model_id == "zz-model"


@pytest.mark.parametrize("missing", ["reason_key", "word_ids", "model_id", "prompt_version"])
def test_an_ai_raise_without_its_grounds_is_refused(missing: str) -> None:
    with pytest.raises(ValidationError):
        raised(**{k: v for k, v in AI.items() if k != missing})


@pytest.mark.parametrize(
    "fields",
    [
        {"route": "words", "word_ids": ("w1",)},  # no term
        {"route": "words", "term_id": uuid.uuid4()},  # no words
        {"route": "codes", "reason_key": "zz_code"},  # no words
        {"route": "meaning"},  # no reason
        {"route": "guess", "reason_key": "zz_reason"},
        {**AI, "reason_key": "The record shows a missed sign."},
        {**AI, "mention": "likely"},
        {**AI, "lowered": True},
        {**AI, "comment": "free text"},
    ],
)
def test_prose_unknown_values_and_missing_grounds_are_refused(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        raised(**fields)


def test_a_run_says_what_it_did_not_cover() -> None:
    assert run("ai_read", "partial", considered=9, raised=2, not_covered=1).not_covered == 1
    with pytest.raises(ValidationError):
        run("ai_read", "ran", considered=9, raised=2, not_covered=1)  # not fully run, so not `ran`
    with pytest.raises(ValidationError):
        run("codes", "off", raised=1)
    with pytest.raises(ValidationError):
        run("codes", "ran", raised=-1)


def test_the_routes_are_settled_when_every_enabled_one_has_a_run() -> None:
    done = [run("words", "ran"), run("meaning", "failed"), run("codes", "off")]
    assert routes_settled(("words", "meaning", "codes"), done)
    assert not routes_settled(("words", "meaning", "rules"), done)
    assert not routes_settled(("words",), [])
