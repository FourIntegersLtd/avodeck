"""Slice F: nothing reads `FOCUS_OBLIGATIONS` any more (package P6a), so setting it changes nothing."""

from pathlib import Path

import app


def test_no_code_reads_the_flag_that_is_gone() -> None:
    source = Path(str(app.__file__)).parent
    files = list(source.rglob("*.py"))
    assert len(files) > 100
    assert [f.name for f in files if "focus_obligations" in f.read_text().lower()] == []
