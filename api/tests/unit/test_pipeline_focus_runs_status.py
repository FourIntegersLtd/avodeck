"""Slice A, P2b: a screening run's identity and status are pure functions of its configuration and events."""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

import pytest

from app.features.pipeline import focus_runs
from app.features.pipeline.focus_runs import Event, RunConfig, status_of

JOB, OTHER = uuid.uuid4(), uuid.uuid4()
A, B = uuid.uuid4(), uuid.uuid4()


def config(**changed: Any) -> RunConfig:
    base = RunConfig(
        focus_version_id=A,
        model_id="zz-model",
        prompt_version="zz.1",
        prompt_hash="zz-hash",
        pack_versions={"jurisdiction": "zz@1", "specialty": "zz@2"},
        max_output_tokens=8192,
        batch_settings={"entries_per_call": 30, "pages_per_call": 10, "batches_at_once": 3},
        code_version="zz-code",
    )
    return replace(base, **changed)


@pytest.mark.parametrize(
    "changed",
    [
        {"focus_version_id": B},
        {"model_id": "zz-other"},
        {"prompt_version": "zz.2"},
        {"prompt_hash": "zz-other"},
        {"pack_versions": {"jurisdiction": "zz@2", "specialty": "zz@2"}},
        {"max_output_tokens": 16384},
        {"batch_settings": {"entries_per_call": 20, "pages_per_call": 10, "batches_at_once": 3}},
        {"code_version": "zz-next"},
    ],
)
def test_any_change_of_configuration_changes_its_hash(changed: dict[str, Any]) -> None:
    assert focus_runs.config_hash(config(**changed)) != focus_runs.config_hash(config())


def test_the_hash_does_not_depend_on_key_order() -> None:
    turned = config(pack_versions={"specialty": "zz@2", "jurisdiction": "zz@1"})
    assert focus_runs.config_hash(turned) == focus_runs.config_hash(config())


def test_the_prompt_hash_covers_the_instructions_and_the_schema() -> None:
    first = focus_runs.prompt_hash("zz ask", {"type": "object"})
    assert focus_runs.prompt_hash("zz ask", {"type": "object"}) == first
    assert focus_runs.prompt_hash("zz ask again", {"type": "object"}) != first
    assert focus_runs.prompt_hash("zz ask", {"type": "array"}) != first


def state(entry: uuid.UUID, value: str, job: uuid.UUID = JOB) -> Event:
    return Event("entry_state", job, entry, value)


def test_a_run_with_a_live_job_and_no_finish_is_running() -> None:
    assert status_of([state(A, "asking")], {JOB}) == "running"


def test_a_run_with_no_live_job_and_no_finish_is_abandoned() -> None:
    assert status_of([state(A, "asking")], set()) == "abandoned"
    assert status_of([state(A, "asking")], {OTHER}) == "abandoned"


def test_a_finished_run_whose_entries_were_all_read_is_finished() -> None:
    events = [state(A, "waiting"), state(A, "asking"), state(A, "read"), Event("run_finished", JOB)]
    assert status_of(events, set()) == "finished"


@pytest.mark.parametrize("last", ["waiting", "asking", "not_read", "not_eligible", "stale"])
def test_a_finished_run_with_an_entry_not_read_says_so(last: str) -> None:
    events = [state(A, "read"), state(B, "waiting"), state(B, last), Event("run_finished", JOB)]
    assert status_of(events, set()) == "finished_with_unread"
