"""The timing lines (pipeline steps, model and OCR calls) reach the process log whatever the root level.

The worker configures no root logger, so their INFO lines were dropped in production. Each case runs in a clean
interpreter: pytest's own root handlers would otherwise hide exactly what is being tested.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

API = Path(__file__).resolve().parents[2]
TIMING = ("app.ai.anthropic", "app.ai.bedrock", "app.ai.ocr")

SCRIPT = """
import logging, sys, uuid
exec(sys.argv[1])
from app.core import logs
logs.configure([])
logs.configure([])
from app.features.pipeline.steplog import StepRun
StepRun(uuid.uuid4(), uuid.uuid4(), "ocr", unit="page", todo=39, done=0, concurrency=4, attempt=1).begin()
for name in ("app.request", *TIMING):
    logging.getLogger(name).info("timing %s for a@example.com", name)
for name in ("app.jobs", "httpx", "anthropic"):
    logging.getLogger(name).info("unwanted %s", name)
"""


@pytest.mark.parametrize(
    "root_setup",
    ["pass", "logging.basicConfig(level=logging.INFO)", "logging.basicConfig()"],
    ids=["worker: no root handler", "schedules: root at INFO", "root at WARNING"],
)
def test_timing_lines_are_written_once_and_scrubbed(root_setup: str) -> None:
    script = SCRIPT.replace("TIMING", repr(TIMING))
    done = subprocess.run(
        [sys.executable, "-c", script, root_setup], cwd=API, capture_output=True, text=True, check=True, timeout=60
    )
    lines = (done.stdout + done.stderr).splitlines()
    assert sum("pipeline step=ocr event=start" in line for line in lines) == 1
    for name in ("app.request", *TIMING):
        assert sum(f"timing {name} for [email]" in line for line in lines) == 1, name
    assert "a@example.com" not in done.stderr
    if "level=logging.INFO" not in root_setup:  # a root at INFO asks for everything itself
        assert not [line for line in lines if "unwanted" in line]
