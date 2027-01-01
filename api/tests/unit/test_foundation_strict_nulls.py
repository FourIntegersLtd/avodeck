"""A strict answer in the plain form (`AI_STRICT_FLAT_NULLS` off): an optional property comes back `null`, because
the form sent requires every property. It must reach the task's own check as left out.

Every model here is a stand-in; nothing reaches the network. All words and numbers are made up.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import httpx2
import jsonschema_rs
import pytest

from app.core.ai.anthropic_live import LiveAnthropic
from app.core.ai.bedrock import ModelRequest
from app.core.ai.strict import from_strict, strict_schema
from app.core.config import ai_settings
from app.core.packs import MergedPack, default_library
from app.evals import lanes_live
from app.features.pipeline import point
from tests.support.ai import cell_env
from tests.support.live_ai import sse_events
from tests.support.packs import FIXTURE
from tests.unit.test_foundation_strict_flat import message

pytestmark = pytest.mark.anyio

FIELD: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name"],
    "properties": {
        "name": {"type": "string"},
        "yes": {"type": "boolean"},
        "value": {"type": "string", "minLength": 1},
        "pick": {"enum": ["a", "b"]},
        "maybe": {"type": ["string", "null"]},
        "parts": {"type": "array", "items": {"type": "string"}},
    },
}
PAGE: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["page_no", "fields"],
    "properties": {"page_no": {"type": "integer"}, "fields": {"type": "array", "items": FIELD}},
}
SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["pages"],
    "properties": {"pages": {"type": "array", "items": PAGE}},
}
NULLS = {"name": "x", "yes": None, "value": None, "pick": None, "maybe": None, "parts": None}
WRITTEN = {"pages": [{"page_no": 1, "fields": [NULLS, {**NULLS, "yes": False, "value": "w"}]}]}
OWN = {
    "pages": [
        {
            "page_no": 1,
            "fields": [{"name": "x", "maybe": None}, {"name": "x", "yes": False, "value": "w", "maybe": None}],
        }
    ]
}


def asking(text: str = "=== PAGE 1 ===\n> p1w1 word") -> ModelRequest:
    return ModelRequest(
        model_id="claude-haiku-5-5", system="s", context={}, text=text, schema=SCHEMA, max_tokens=64, task_id="T-07b"
    )


def test_a_null_the_task_does_not_take_is_left_out_and_one_it_takes_is_kept() -> None:
    jsonschema_rs.validate(strict_schema(SCHEMA), WRITTEN)  # what strict mode lets the model write
    before = copy.deepcopy(WRITTEN)
    own = from_strict(WRITTEN, SCHEMA)
    assert own == OWN
    jsonschema_rs.validate(SCHEMA, own)
    assert before == WRITTEN
    assert from_strict(own, SCHEMA) == own  # an answer already turned back is unchanged


def test_a_null_for_a_required_property_is_passed_on_for_the_check_to_refuse() -> None:
    wrong = {"pages": [{"page_no": 1, "fields": [{"name": None}]}]}
    assert from_strict(wrong, SCHEMA) == wrong


def test_a_null_is_left_out_inside_a_branch_and_behind_a_local_definition() -> None:
    schema = {
        "type": "object",
        "required": ["one", "two"],
        "properties": {"one": {"$ref": "#/$defs/f"}, "two": {"anyOf": [FIELD, {"type": "null"}]}},
        "$defs": {"f": FIELD},
    }
    own = from_strict({"one": NULLS, "two": NULLS}, schema)
    assert own == {"one": {"name": "x", "maybe": None}, "two": {"name": "x", "maybe": None}}


def test_the_form_sent_carries_no_marks_of_ours() -> None:
    assert "x-flat" not in json.dumps(strict_schema(SCHEMA))


async def test_the_direct_client_returns_the_answer_in_the_task_s_own_shape() -> None:
    def handle(_: httpx2.Request) -> httpx2.Response:
        content = sse_events(message(WRITTEN))
        return httpx2.Response(200, content=content, headers={"content-type": "text/event-stream"})

    settings = ai_settings(cell_env(AI_PRIMARY_PROVIDER="anthropic", ANTHROPIC_API_KEY="sk-ant-test-not-real"))
    client = LiveAnthropic(settings, "sk-ant-test-not-real", transport=httpx2.MockTransport(handle))
    assert (await client.invoke(asking())).output == OWN


async def test_a_saved_answer_from_before_is_replayed_in_the_task_s_own_shape(tmp_path: Path) -> None:
    request = asking()
    line = {
        "type": "answer",
        "key": lanes_live.request_id(request),
        "pages": [(no, lanes_live._page_key(request, block)) for no, block in lanes_live._blocks(request)],
        "usage": {"input": 10, "output": 5},
        "output": WRITTEN,
    }
    (tmp_path / "run.jsonl").write_text(json.dumps(line) + "\n")
    replay = lanes_live.ReplayClient(tmp_path / "run.jsonl")
    answer = await replay.invoke(request)
    assert replay.unanswered == 0
    jsonschema_rs.validate(SCHEMA, answer.output)
    assert answer.output == OWN


def _page_packs() -> list[MergedPack]:
    launch = default_library().combine("gb-eaw", "clin-neg-breach", "general-practice")
    return [launch, default_library().combine(*FIXTURE.codes)]


@pytest.mark.parametrize("pack", _page_packs(), ids=["launch", "fixture"])
@pytest.mark.parametrize("handwriting", [False, True])
def test_the_page_task_accepts_a_field_written_with_every_optional_part_null(
    pack: MergedPack, handwriting: bool
) -> None:
    """What the paid run of 2027-01-01 was refused for: `yes` written `null` on a field that is not a yes/no."""
    schema = point.output_schema(pack, handwriting=handwriting)
    facts = schema["properties"]["pages"]["items"]["properties"]["facts"]["items"]
    field = facts["properties"]["fields"]["items"]
    optional = set(field["properties"]) - set(field["required"])
    given = {"name": field["properties"]["name"]["enum"][0], "word_ids": ["p1w1"]}
    one = {"type": "object", "required": ["fields"], "properties": {"fields": {"type": "array", "items": field}}}
    written = {"fields": [{**given, **dict.fromkeys(optional)}]}
    jsonschema_rs.validate(strict_schema(one), written)
    own = from_strict(written, one)
    assert own == {"fields": [given]}
    jsonschema_rs.validate(one, own)
