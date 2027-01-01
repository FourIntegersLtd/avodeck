"""Rule 1 for the AI read of focused review (T-07d, decision 0048): the answer holds closed lists and ids only.

There is no field a sentence could be written in: every string is an enum or an id of a word on the page. The prompt
asks for a grade, a reason key and word ids, and names none of the things it must not ask for.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.core.packs import default_library
from app.features.pipeline import focus_read
from tests.support.packs import BOTH, Combo

PROMPT = Path(focus_read.__file__).parent / "prompts" / "t07d.txt"
NEVER_ASKED = (
    "opinion",
    "conclude",
    "conclusion",
    "summarise",
    "summarize",
    "rewrite",
    "assess whether care was",
)
WORD_ID = r"^p[1-9][0-9]{0,4}w[1-9][0-9]{0,4}$"


def fields(schema: dict[str, Any], name: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    yield name, schema
    for key, sub in schema.get("properties", {}).items():
        yield from fields(sub, key)
    if "items" in schema:
        yield from fields(schema["items"], name)
    for branch in schema.get("oneOf", []):
        yield from fields(branch, name)


@pytest.mark.parametrize("combo", BOTH, ids=["launch", "fixture"])
def test_the_answer_holds_closed_lists_and_word_ids_and_nothing_else(combo: Combo) -> None:
    pack = default_library().combine(*combo.codes)
    task = focus_read.task_for(pack, entries=2, issues=2)
    walked = list(fields(dict(task.schema)))
    assert {name for name, _ in walked} == {
        "", "results", "entry", "issue_results", "issue", "grade", "reason", "spans", "from", "to",
    }  # fmt: skip
    grades, reasons = [], []
    for name, schema in walked:
        kind = schema.get("type")
        if kind == "object":
            assert schema["additionalProperties"] is False, name
            assert set(schema["required"]) == set(schema["properties"]), name
        elif kind == "array":
            assert schema["maxItems"] > 0, name
        elif "oneOf" in schema:
            continue
        elif "enum" not in schema:  # the one open string is the id of a word, which holds no sentence
            assert (schema["type"], schema["pattern"]) == ("string", WORD_ID)
            assert name in ("from", "to") and schema["maxLength"] <= 40
        elif name == "grade":
            grades += schema["enum"]
        elif name == "reason":
            reasons.append(schema["enum"])
    assert grades == ["none", "cannot_assess", "clear", "may"]
    assert reasons == [[r.key for r in pack.focus_raise_reasons()]]
    assert task.mends_labels is False, "an unknown reason is an invalid answer, never another label"


def test_the_prompt_never_asks_for_what_the_ai_may_not_write() -> None:
    prompt = PROMPT.read_text().lower()
    assert [word for word in NEVER_ASKED if word in prompt] == []
    assert focus_read.task_for(default_library().combine(*BOTH[0].codes)).system.lower() == prompt
