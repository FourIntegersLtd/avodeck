"""The spot check on recorded answers (P7a): counts and row ids only, over bundles of planted rows.

A small made-up bundle in the fixture pack's words. No model, network or database.
"""

from __future__ import annotations

import json
import re
import socket
from pathlib import Path
from typing import Any

import pytest

from app.core.ai import bedrock_live, clients
from app.core.packs import PackLibrary
from app.evals import focus_routes, focus_spot_check
from app.evals.focus_routes import Bundle
from tests.support.packs import FIXTURE_ROOT, REPO

TEXTS = {
    "zzs-p01": "zzcount 3 zz_low and filed away",
    "zzs-p02": "Supplied zz syrup two spoons",
    "zzs-p03": "zzscan booked and zz not present",
    "zzs-n001": "zz alphabet cards used here",
    "zzs-n002": "zz room is being painted",
    "zzs-n003": "Loss of zz umbrella reported",
}


def made_up(folder: Path, topic: str = "zz_alpha_topic") -> Bundle:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{topic}.json"
    rows = [
        {
            "id": row_id,
            "kind": "zz_session",
            "source_type": "clinic_notes",
            "event_date": "2031-03-02",
            "text": text,
            "planted": "-p" in row_id,
        }
        for row_id, text in TEXTS.items()
    ]
    data = {
        "topic": topic,
        "pack": {"jurisdiction": "zz-test", "case_type": "zz-case", "specialty": "zz-specialty"},
        "issue_text": "The zz practitioner failed to respond to falling zzalpha measurements.",
        "period": {"start": "2031-03-01", "end": "2031-05-31"},
        "entries": rows,
    }
    path.write_text(json.dumps(data))
    return focus_routes.load(path, PackLibrary((FIXTURE_ROOT,)))


def every_grade(bundle: Bundle) -> focus_spot_check.Result:
    verdicts = {
        "zzs-p01": "clear",
        "zzs-p02": "may",
        "zzs-p03": "failed",
        "zzs-n001": "clear",
        "zzs-n002": "none",
        # zzs-n003: nothing came back
    }
    return focus_spot_check.result(bundle, verdicts, focus_spot_check.HAND_MADE)


def test_rows_are_counted_by_grade_with_their_ids(tmp_path: Path) -> None:
    bundle = made_up(tmp_path)
    found = every_grade(bundle)
    assert found.ids == {
        "clear": ("zzs-p01", "zzs-n001"),
        "may": ("zzs-p02",),
        "none": ("zzs-n002",),
        "cannot_assess": (),
        "not returned": ("zzs-n003",),
        "failed": ("zzs-p03",),
    }
    assert (found.issue, found.rows, found.planted) == ("i1", 6, ("zzs-p01", "zzs-p02", "zzs-p03"))


def test_the_report_holds_counts_and_ids_and_marks_the_planted_ones(tmp_path: Path) -> None:
    text = focus_spot_check.render([every_grade(made_up(tmp_path))])
    assert "## zz_alpha_topic, issue i1" in text
    assert "| clear | 2 | 1 |" in text
    assert "| may | 1 | 1 |" in text
    assert "| cannot_assess | 0 | 0 |" in text
    assert "| not returned | 1 | 0 |" in text
    assert "| failed | 1 | 1 |" in text
    assert "- clear: zzs-p01 (planted) zzs-n001\n" in text
    assert "- may: zzs-p02 (planted)\n" in text
    assert "- failed: zzs-p03 (planted)\n" in text
    assert focus_spot_check.HAND_MADE in text


def test_the_report_says_what_recordings_cannot_show(tmp_path: Path) -> None:
    text = focus_spot_check.render([every_grade(made_up(tmp_path))])
    limits = text.split("## What this cannot show")[1].split("\n## ")[0]
    for cannot in ("accuracy on real records", "speed", "cost", "how a live model grades"):
        assert cannot in limits


def test_the_report_holds_no_entry_text_and_no_percent_sign(tmp_path: Path) -> None:
    text = focus_spot_check.render([every_grade(made_up(tmp_path))])
    assert "%" not in text and "per cent" not in text and not re.search(r"\d\.\d", text)
    assert not [row for row in TEXTS.values() if row in text]
    assert "zzalpha measurements" not in text


def test_a_bundle_with_no_answers_is_not_run_with_its_reason(tmp_path: Path) -> None:
    found = focus_spot_check.not_run(made_up(tmp_path), "no recorded answers")
    assert found.ids == {}
    text = focus_spot_check.render([found])
    assert "| zz_alpha_topic | i1 | 6 | 3 | not run: no recorded answers |" in text
    assert "| none |" not in text


def answers_file(bundle: Bundle, **data: Any) -> Path:
    path = bundle.folder / "ai_read" / f"{bundle.topic}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(data))
    return path


def test_a_bundle_without_an_answers_file_is_not_run(tmp_path: Path) -> None:
    found = focus_spot_check.spot(made_up(tmp_path))
    assert (found.reason, found.ids) == ("no recorded answers", {})


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        ({"hand_made": True, "prompt_version": "old", "batches": []}, "the recorded answers are for another prompt"),
        ({"batches": []}, "the answers do not say where they came from"),
        (
            {"hand_made": True, "batches": [{"rows": ["zzs-p99"], "answer": {}}]},
            "the answers name a row the bundle does not hold",
        ),
        ({"hand_made": True}, "the answers file cannot be read"),
    ],
)
def test_answers_that_cannot_be_used_are_not_run(tmp_path: Path, data: dict[str, Any], reason: str) -> None:
    bundle = made_up(tmp_path)
    answers_file(bundle, **{"prompt_version": focus_spot_check.prompt_version(), **data})
    found = focus_spot_check.spot(bundle)
    assert (found.reason, found.ids) == (reason, {})


def test_two_runs_give_the_same_bytes_with_no_network_and_no_model_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(*_: Any, **__: Any) -> Any:
        raise AssertionError("the spot check must stay offline")

    monkeypatch.setattr(socket.socket, "connect", refused)
    monkeypatch.setattr(socket, "getaddrinfo", refused)
    monkeypatch.setattr(clients, "live_or_recorded", refused)
    monkeypatch.setattr(bedrock_live.LiveBedrock, "__init__", refused)
    first, second = tmp_path / "first.md", tmp_path / "second.md"
    assert focus_spot_check.main(["--out", str(first)]) == 0
    assert focus_spot_check.main(["--out", str(second)]) == 0
    assert first.read_bytes() == second.read_bytes()
    written = first.read_text()
    files = focus_routes.bundle_files()
    assert files and all(f"| {path.stem} |" in written for path in files)
    assert "%" not in written
    texts = [r["text"] for path in files for r in json.loads(path.read_text())["entries"]]
    assert not [n for n, text in enumerate(texts) if len(text) > 12 and text in written]


def test_the_committed_report_is_what_the_target_writes(tmp_path: Path) -> None:
    fresh = tmp_path / "report.md"
    assert focus_spot_check.main(["--out", str(fresh)]) == 0
    assert (REPO / "evals" / "focus-spot-check.md").read_bytes() == fresh.read_bytes()
