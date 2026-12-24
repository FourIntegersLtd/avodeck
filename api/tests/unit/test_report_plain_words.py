"""Slice F: nothing the expert reads in the report or on the final check is a file name, a setting's name or a line
from the model log (rows FR-08 and FR-09 of docs/EXPERIENCE-GAPS.md)."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.core.contracts.ai_calls import AiCallSummary
from app.core.packs import default_library
from app.features.report.assemble import Methodology
from app.features.report.method_help import sentences
from tests.support.packs import BOTH

WHEN = datetime(2026, 11, 1, tzinfo=UTC)
APP = Path(__file__).resolve().parents[2] / "app"
TASK = re.compile(r"\"(T-\d+[a-z]?)\"")
TASKS = sorted({"ocr.page_read"} | {t for p in APP.rglob("*.py") for t in TASK.findall(p.read_text())})
RAW = re.compile(
    r"T-\d|ocr\.|claude|sonnet|opus|haiku|bedrock|anthropic|model|region|prompt|\bcalls?\b|\d{4}-\d\d", re.I
)
FILE_OR_KEY = re.compile(r"\.ya?ml|\.md\b|\b[a-z]+_[a-z_]+\b")


def used(*tasks: str) -> Methodology:
    calls = [
        AiCallSummary(
            task_id=task,
            model_id="claude-sonnet-4-6",
            region="anthropic-direct",
            prompt_version="2026-11-01.1",
            calls=505,
            first_at=WHEN,
            last_at=WHEN,
        )
        for task in tasks
    ]
    return Methodology(pages_read=1, pages_total=900, tasks=calls)


def test_the_task_list_holds_every_kind_of_task() -> None:
    assert {"T-04", "T-07b", "T-07d", "T-14a", "T-17", "T-20a", "T-21e", "T-24"} <= set(TASKS)


@pytest.mark.parametrize("task", TASKS)
def test_each_kind_of_software_help_is_one_plain_sentence_and_never_a_line_from_the_log(task: str) -> None:
    [said] = sentences(used(task), "en")
    assert said.startswith("The software ") and said.endswith(".")
    assert RAW.search(said) is None, said


def test_all_of_them_together_are_plain_too() -> None:
    said = " ".join(sentences(used(*TASKS), "en"))
    assert RAW.search(said) is None, said


def test_no_final_check_of_a_pack_shows_a_file_or_a_setting_name() -> None:
    checks = [c for combo in BOTH for c in default_library().combine(*combo.codes).final_checks()]
    assert checks
    for check in checks:
        for shown in (check.get("text"), check.get("explain")):
            assert FILE_OR_KEY.search(shown or "") is None, shown
