"""Fourth-round findings on the one paid run (P1h fixes 4), through `execute` over the recorded subset: a resumed file
can itself be resumed, and one that was only half copied is not. Recorded answers only."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from app.evals import lanes_live
from app.evals.extraction_live import BUNDLE, Scratch
from tests.repository.test_foundation_eval_lanes_run import answers, asked, recorded, scores
from tests.unit.test_foundation_eval_lanes_live import lines

# The bundle is generated (`make eval-data`), never committed. Without it these run in the weekly job, which builds it
# and sets RUN_SLOW, so there a missing bundle fails.
pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(
        not os.environ.get("RUN_SLOW") and not (BUNDLE / "records.pdf").exists(), reason="needs `make eval-data`"
    ),
]


@pytest.fixture
def scratch(admin_dsn: str, api_dsn: str, worker_dsn: str, auth_env: dict[str, str]) -> Scratch:
    return Scratch(admin_dsn=admin_dsn, api_dsn=api_dsn, worker_dsn=worker_dsn, auth_env=auth_env)


async def test_a_resumed_run_that_stops_at_once_can_be_resumed_again(scratch: Scratch, tmp_path: Path) -> None:
    whole = await recorded(scratch, tmp_path / "whole.jsonl")
    first = await recorded(scratch, tmp_path / "a.jsonl", limit_pounds=whole["spent_pounds"] / 2)
    assert first["stopped"] == "money_limit"
    second = await recorded(scratch, tmp_path / "b.jsonl", resume=tmp_path / "a.jsonl", limit_pounds=0.0001)
    assert second["stopped"] == "money_limit"
    assert second["spent_pounds"] == pytest.approx(first["spent_pounds"])
    kinds = [x["type"] for x in lines(tmp_path / "b.jsonl")]
    assert kinds[0] == "header"
    assert kinds.count("answer") == len(answers(tmp_path / "a.jsonl")) > 0
    assert "answer" not in kinds[kinds.index("carried") :]

    third = await recorded(scratch, tmp_path / "c.jsonl", resume=tmp_path / "b.jsonl")
    assert not third["partial"], third["stopped"]
    assert scores(third) == scores(whole)
    saved, rest = answers(tmp_path / "a.jsonl"), answers(tmp_path / "c.jsonl")
    new = [x for x in rest if not x.get("served")]
    assert not (asked(saved) + asked(new)) - asked(answers(tmp_path / "whole.jsonl")), "no saved request is sent"
    assert third["spent_pounds"] == pytest.approx(first["spent_pounds"] + sum(x["pounds"] for x in new))


async def test_a_crash_part_way_through_the_copy_leaves_the_first_file_to_resume(
    scratch: Scratch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await recorded(scratch, tmp_path / "a.jsonl", limit_pounds=0.30)
    assert len(answers(tmp_path / "a.jsonl")) > 1
    write, copied = lanes_live.Saver.write, [0]

    def crashes(self: lanes_live.Saver, record: Any) -> None:
        if record.get("served"):
            copied[0] += 1
            if copied[0] > 1:
                raise OSError("disk full")
        write(self, record)

    monkeypatch.setattr(lanes_live.Saver, "write", crashes)
    with pytest.raises(OSError, match="disk full"):
        await recorded(scratch, tmp_path / "b.jsonl", resume=tmp_path / "a.jsonl")
    monkeypatch.setattr(lanes_live.Saver, "write", write)
    assert not lanes_live.resumed_path(tmp_path / "a.jsonl").exists()
    with pytest.raises(ValueError, match="resume a.jsonl"):
        await recorded(scratch, tmp_path / "c.jsonl", resume=tmp_path / "b.jsonl")
    again = await recorded(scratch, tmp_path / "d.jsonl", resume=tmp_path / "a.jsonl")
    assert not again["partial"], again["stopped"]
