"""The old pipeline and the new one on the same pages: what the command takes, and what an old run is scored on."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.evals import extraction_live, lanes_live, lanes_report, live_sample, run
from app.evals.extraction_live import EVAL, Scratch
from tests.unit.test_foundation_eval_lanes_copies import page, skipped, stored, wanted

SCRATCH = Scratch(admin_dsn="a", api_dsn="b", worker_dsn="c", auth_env={})
REPORT: dict[str, Any] = {
    "partial": False, "stopped": None, "spent_pounds": 0.0, "unanswered": 0, "pages_never_asked": 0,
    "pages_not_finished": 0, "refused": 0, "not_sent": {}, "figures": [],
}  # fmt: skip


def argv(tmp_path: Path, *flags: str) -> list[str]:
    out = str(tmp_path / "run.jsonl")
    common = ["--task", "lanes-live", "--max-pounds", "5", "--out", out, "--scratch-dir", str(tmp_path), "--recorded"]
    return [*common, *flags]


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def execute(**options: Any) -> dict[str, Any]:
        calls.append(options)
        return REPORT

    monkeypatch.setattr(lanes_live, "execute", execute)
    monkeypatch.setattr(lanes_live, "_scratch_from", lambda folder: SCRATCH)
    return calls


def test_the_old_pipeline_runs_with_both_switches_off() -> None:
    old = lanes_live.run_env({}, pipeline="old")
    assert (old["PIPELINE_LANES"], old["PIPELINE_PROGRESSIVE_READY"]) == ("0", "0")
    assert old["AI_PRIMARY_PROVIDER"] == "anthropic"
    new = lanes_live.run_env({})
    assert {k for k in new if new[k] != old.get(k)} == {"PIPELINE_LANES", "PIPELINE_PROGRESSIVE_READY"}


def test_both_pipelines_are_given_the_same_fixed_pages(tmp_path: Path, ran: list[dict[str, Any]]) -> None:
    for pipeline in ("old", "v4"):
        assert run.main(argv(tmp_path, "--sample-pages", "150", "--pipeline", pipeline), env={}) == 0
    old, new = ran
    assert (old["pipeline"], new["pipeline"]) == ("old", "v4")
    assert old["pages"] == new["pages"] == live_sample.select(EVAL / "expected", 150).pages


def test_without_the_new_flags_it_is_the_whole_bundle_on_the_new_pipeline(
    tmp_path: Path, ran: list[dict[str, Any]]
) -> None:
    assert run.main(argv(tmp_path), env={}) == 0
    assert ran[0]["pages"] is None and ran[0]["pipeline"] == "v4"


def test_a_sample_too_small_to_cover_the_bundle_is_refused(
    tmp_path: Path, ran: list[dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run.main(argv(tmp_path, "--sample-pages", "5"), env={}) == run.NEEDS_CLOUD
    assert not ran and "needs" in capsys.readouterr().err


@pytest.mark.parametrize(
    "saved",
    [
        {"pipeline": "v4", "page_numbers": [1, 2]},
        {"pipeline": "old", "page_numbers": [1, 3]},
        {"page_numbers": [1, 2]},  # saved before there was a choice: the new pipeline's
    ],
)
@pytest.mark.anyio
@pytest.mark.parametrize("use", ["resume", "replay"])
async def test_a_saved_run_of_the_other_pipeline_or_other_pages_is_not_used(
    tmp_path: Path, saved: dict[str, Any], use: str
) -> None:
    earlier = tmp_path / "earlier.jsonl"
    lines = [{"type": "header", "mode": "recorded", "pages": 2, **saved}, {"type": "carried"}]
    earlier.write_text("".join(json.dumps(line) + "\n" for line in lines))
    lanes_live.ledger_path(earlier).write_text("")
    options: dict[str, Any] = {use: earlier}
    with pytest.raises(ValueError, match="same"):
        await lanes_live.execute(
            scratch=SCRATCH, out=tmp_path / "run.jsonl", paid=False, env={}, limit_pounds=1.0, pages=[1, 2],
            pipeline="old", check=lambda dsn: None, **options,
        )  # fmt: skip
    assert not (tmp_path / "run.jsonl").exists()


def test_the_spare_scratch_port_is_taken_and_the_apps_are_not() -> None:
    for port in (57322, 57422):
        extraction_live.check_scratch_dsn(f"postgresql://postgres:postgres@127.0.0.1:{port}/postgres")
    for port in (55322, 56322, 54322, 62322):
        with pytest.raises(ValueError):
            extraction_live.check_scratch_dsn(f"postgresql://postgres:postgres@127.0.0.1:{port}/postgres")
    with pytest.raises(ValueError):
        extraction_live.check_scratch_dsn("postgresql://postgres:postgres@db.example.com:57422/postgres")


def test_the_scratch_connections_use_the_port_the_scratch_project_is_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Status:
        returncode = 0
        stdout = (
            'DB_URL="postgresql://postgres:postgres@127.0.0.1:57422/postgres"\nAPI_URL="http://127.0.0.1:57421"\n'
            'ANON_KEY="a"\nSERVICE_ROLE_KEY="s"\n'
        )

    monkeypatch.setattr("app.evals.extraction_live.subprocess.run", lambda *a, **k: Status())
    found = extraction_live._scratch_from(tmp_path)
    assert "127.0.0.1:57422/" in found.api_dsn and "127.0.0.1:57422/" in found.worker_dsn


# The old pipeline leaves no lane reports, so which pages were sent is the run's own record.
def test_an_old_runs_copy_that_was_sent_and_failed_is_a_failure() -> None:
    pages = {"1": page("143"), "2": skipped(1, "143")}
    truth = {
        "facts": [wanted(1, "143"), wanted(2, "143")],
        "pages": [{"page": n, "source_key": "result"} for n in (1, 2)],
    }

    def figures(asked: list[int]) -> dict[str, tuple[float, float]]:
        state = {"pages": pages, "facts": [stored(1, "143")], "reports": [], "asked": asked}
        return {f["name"]: (f["part"], f["whole"]) for f in lanes_report.figures(state, [], truth)}

    sent, not_sent = figures([1, 2]), figures([1])
    assert sent["pages_failed"] == (1, 2) and sent["recall.blended"] == (1, 2)
    assert not_sent["pages_failed"] == (0, 2) and not_sent["recall.blended"] == (1, 1)


def test_an_old_run_that_stopped_is_scored_on_the_pages_it_was_asked_about_and_stored() -> None:
    state = {"pages": {"4": page("a"), "7": {**page("b"), "failed": True}, "9": page("")}, "reports": []}
    assert lanes_live._read_to_the_end(state, asked={4, 7}, pipeline="old") == {4}
