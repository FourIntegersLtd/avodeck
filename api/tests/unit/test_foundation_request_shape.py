"""The request shape each in-region model accepts (P4a): thinking, temperature and tool choice per model family,
and an unknown model refused before anything is sent. Nothing here reaches AWS.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest
from botocore.stub import Stubber

from app.core.ai.bedrock import (
    ModelRequest,
    ModelUnavailable,
    ServiceBusy,
    _request_record,
)
from app.core.ai.bedrock_live import AwsCredentials, LiveBedrock, _params
from app.core.ai.request_shape import (
    ANSWER_RULE,
    RequestShape,
    ShapeNotSupported,
    UnknownModel,
    model_family,
    request_shape,
)
from app.core.config import ConfigError, ai_settings
from tests.support.ai import cell, cell_env
from tests.support.live_ai import AWS_KEYS, converse_response

pytestmark = pytest.mark.anyio

CREDS = AwsCredentials(AWS_KEYS["AWS_ACCESS_KEY_ID"], AWS_KEYS["AWS_SECRET_ACCESS_KEY"])
TOOL = "record_output"
FORCED = {"tool": {"name": TOOL}}
AUTO: dict[str, Any] = {"auto": {}}
DISABLED = {"thinking": {"type": "disabled"}}


def request(model_id: str, **changes: Any) -> ModelRequest:
    values: dict[str, Any] = {
        "model_id": model_id,
        "system": "Label each line.",
        "context": {},
        "text": "line one",
        "schema": {"type": "object"},
        "task_id": "T-test",
        **changes,
    }
    return ModelRequest(**values)


def shape(model_id: str, **changes: Any) -> RequestShape:
    return request_shape(model_id, request(model_id, **changes), tool=TOOL)


@pytest.mark.parametrize(
    ("model_id", "family"),
    [
        ("anthropic.claude-sonnet-5-test-v1:0", "sonnet-5"),
        ("anthropic.claude-sonnet-5-5", "sonnet-5-5"),
        ("anthropic.claude-haiku-5-5", "haiku-5-5"),
        ("anthropic.claude-sonnet-4-6", "sonnet-4-6"),
        ("anthropic.claude-opus-4-6-v1", "opus-4-6"),
        ("anthropic.claude-haiku-4-5-20251001-v1:0", "haiku-4-5"),
        ("anthropic.claude-sonnet-4-20250514-v1:0", "sonnet-4"),
    ],
)
def test_the_family_is_read_from_the_model_id(model_id: str, family: str) -> None:
    assert model_family(model_id) == family


@pytest.mark.parametrize(
    ("family", "fields", "temperature", "tool_choice", "rule"),
    [
        # as sent before this package
        ("sonnet-5", DISABLED, 0.0, FORCED, False),
        ("sonnet-4-6", DISABLED, 0.0, FORCED, False),
        ("opus-4-6", DISABLED, 0.0, FORCED, False),
        ("haiku-4-5", DISABLED, 0.0, FORCED, False),
        # no sampling parameters
        ("opus-4-7", DISABLED, None, FORCED, False),
        ("opus-4-8", DISABLED, None, FORCED, False),
        ("opus-5", DISABLED, None, FORCED, False),
        ("haiku-5-5", DISABLED, None, FORCED, False),
        # `disabled` refused, and no forced tool call
        ("sonnet-5-5", {"thinking": {"type": "between_tools"}}, None, AUTO, True),
        # thinking cannot be turned off
        ("opus-5-5", {"thinking": {"type": "adaptive"}, "output_config": {"effort": "low"}}, None, AUTO, True),
        ("opus-5-6", {"thinking": {"type": "adaptive"}, "output_config": {"effort": "low"}}, None, AUTO, True),
        ("sonnet-5-6", {"thinking": {"type": "adaptive"}, "output_config": {"effort": "low"}}, None, AUTO, True),
    ],
)
def test_each_family_gets_the_shape_it_accepts(
    family: str, fields: dict[str, Any], temperature: float | None, tool_choice: dict[str, Any], rule: bool
) -> None:
    got = shape(f"anthropic.claude-{family}-test-v1:0")
    assert got == RequestShape(fields, temperature, tool_choice, rule)


@pytest.mark.parametrize("family", ["sonnet-4-6", "sonnet-5", "sonnet-5-5", "haiku-5-5", "opus-5-5"])
def test_asked_to_think_takes_no_temperature_and_no_forced_tool(family: str) -> None:
    got = shape(f"anthropic.claude-{family}-test-v1:0", thinking="medium")
    assert got == RequestShape(
        {"thinking": {"type": "adaptive"}, "output_config": {"effort": "medium"}}, None, AUTO, True
    )


@pytest.mark.parametrize(
    ("model_id", "thinking"),
    [
        ("anthropic.claude-haiku-4-5-v1:0", "low"),
        ("anthropic.claude-sonnet-5-test-v1:0", "lots"),
        # this effort came after these two
        ("anthropic.claude-sonnet-4-6", "xhigh"),
        ("anthropic.claude-opus-4-6-v1", "xhigh"),
    ],
)
def test_a_thinking_value_the_model_cannot_take_is_refused(model_id: str, thinking: str) -> None:
    with pytest.raises(ShapeNotSupported):
        shape(model_id, thinking=thinking)


@pytest.mark.parametrize(
    "model_id",
    [
        "anthropic.claude-test",
        "anthropic.claude-sonnet-9-v1:0",
        "anthropic.claude-sonnet-4-20250514-v1:0",
        "anthropic.claude-fable-5-2",
        # a later version is not read as the one its number starts with
        "anthropic.claude-sonnet-5-10-v1:0",
        "anthropic.claude-opus-5-12",
        "anthropic.claude-sonnet-5-5-1",
        "anthropic.titan-text-v1",
    ],
)
def test_an_unknown_model_is_refused_naming_no_content(model_id: str) -> None:
    with pytest.raises(UnknownModel) as caught:
        shape(model_id)
    assert isinstance(caught.value, ModelUnavailable), "the kit pauses, as for a withdrawn model"
    assert "line one" not in str(caught.value) and "Label" not in str(caught.value)


def test_a_cell_setting_names_the_family_of_an_id_that_does_not_say() -> None:
    model = "anthropic.claude-house-v1:0"
    settings = cell(AI_MODEL_FAMILIES=f" {model}=sonnet-5-5 ,")
    assert dict(settings.model_families) == {model: "sonnet-5-5"}
    got = request_shape(model, request(model), tool=TOOL, families=settings.model_families)
    assert got.fields == {"thinking": {"type": "between_tools"}}


@pytest.mark.parametrize("value", ["anthropic.claude-x-v1:0", "global.anthropic.claude-x=sonnet-5", "=sonnet-5"])
def test_a_wrong_family_setting_is_a_config_error(value: str) -> None:
    with pytest.raises(ConfigError, match="AI_MODEL_FAMILIES"):
        ai_settings(cell_env(AI_MODEL_FAMILIES=value))


def test_no_family_setting_by_default() -> None:
    assert dict(cell().model_families) == {}


def test_thinking_off_is_the_default_and_keeps_todays_recording_key() -> None:
    model = cell().models["sonnet"]
    plain = request(model)
    assert plain.thinking == "off"
    assert set(_request_record(plain)) == {
        "model_id",
        "system",
        "context",
        "text",
        "schema",
        "temperature",
        "max_tokens",
    }
    assert _request_record(request(model, thinking="low"))["thinking"] == "low"


async def test_the_live_client_sends_the_shape_of_the_model_it_asks() -> None:
    model = "anthropic.claude-sonnet-5-5"
    live = LiveBedrock(cell(BEDROCK_SONNET_MODEL_ID=model), CREDS)
    with Stubber(live.client) as stub:
        stub.add_response("converse", converse_response({"a": 1}))
        sent: list[dict[str, Any]] = []
        live.client.meta.events.register(
            "provide-client-params.bedrock-runtime.Converse", lambda params, **_: sent.append(dict(params))
        )
        await live.invoke(request(model))
    assert sent[0]["additionalModelRequestFields"] == {"thinking": {"type": "between_tools"}}
    assert sent[0]["toolConfig"]["toolChoice"] == AUTO
    assert sent[0]["inferenceConfig"] == {"maxTokens": 4096}
    assert sent[0]["system"][0]["text"].endswith(ANSWER_RULE.format(tool=TOOL))


def test_params_without_a_shape_are_as_before() -> None:
    sent = _params(request("m"))
    assert sent["additionalModelRequestFields"] == DISABLED
    assert sent["toolConfig"]["toolChoice"] == FORCED


async def test_an_unknown_model_is_refused_before_the_client_is_called(caplog: pytest.LogCaptureFixture) -> None:
    model = "anthropic.claude-mystery-v1:0"
    live = LiveBedrock(cell(BEDROCK_SONNET_MODEL_ID=model), CREDS)
    calls: list[str] = []
    live.client.meta.events.register("before-call.bedrock-runtime.Converse", lambda **_: calls.append("sent"))
    with Stubber(live.client), caplog.at_level(logging.DEBUG), pytest.raises(UnknownModel):
        await live.invoke(request(model, text="Ada Pemberton-Vale"))
    assert calls == []
    assert "Pemberton" not in caplog.text


async def test_no_log_line_holds_prompt_or_answer_text(caplog: pytest.LogCaptureFixture) -> None:
    model = cell().models["opus"]
    live = LiveBedrock(cell(), CREDS)
    with Stubber(live.client) as stub, caplog.at_level(logging.DEBUG):
        stub.add_response("converse", converse_response({"labels": ["Quillon-answer"]}))
        await live.invoke(request(model, text="Zebrine-prompt", system="Vexil-system"))
    assert caplog.records
    for canary in ("Quillon", "Zebrine", "Vexil"):
        assert canary not in caplog.text


@pytest.mark.parametrize(("code", "timed_out"), [("ModelTimeoutException", True), ("ThrottlingException", False)])
async def test_a_busy_failure_says_whether_the_call_may_have_run(code: str, timed_out: bool) -> None:
    live = LiveBedrock(cell(), CREDS)
    with Stubber(live.client) as stub:
        stub.add_client_error("converse", service_error_code=code, http_status_code=429)
        with pytest.raises(ServiceBusy) as caught:
            await live.invoke(request(cell().models["sonnet"]))
    assert caught.value.timed_out is timed_out


@pytest.mark.parametrize(("error", "timed_out"), [("ReadTimeoutError", True), ("ConnectTimeoutError", False)])
async def test_a_dropped_connection_says_whether_the_call_may_have_run(
    error: str, timed_out: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    import botocore.exceptions

    live = LiveBedrock(cell(), CREDS)

    def fail(**_: Any) -> None:
        raise getattr(botocore.exceptions, error)(endpoint_url=live.endpoint)

    monkeypatch.setattr(live.client, "converse", fail)
    with pytest.raises(ServiceBusy) as caught:
        await live.invoke(request(cell().models["sonnet"]))
    assert caught.value.timed_out is timed_out


@pytest.mark.parametrize(
    ("model_id", "thinking", "code"),
    [
        ("anthropic.claude-mystery-v1:0", "off", "unknown_model_family"),
        ("anthropic.claude-sonnet-5-test-v1:0", "lots", "thinking_not_supported"),
    ],
)
async def test_a_refused_shape_is_logged_with_its_reason_and_no_content(
    model_id: str, thinking: str, code: str, caplog: pytest.LogCaptureFixture
) -> None:
    live = LiveBedrock(cell(BEDROCK_SONNET_MODEL_ID=model_id), CREDS)
    with caplog.at_level(logging.WARNING), pytest.raises((UnknownModel, ShapeNotSupported)) as caught:
        await live.invoke(request(model_id, text="Ada Pemberton-Vale", thinking=thinking))
    assert str(caught.value) == code, "a code, so the kit keeps it"
    assert f"not sent: {code} (task T-test)" in caplog.text
    assert "Pemberton" not in caplog.text
