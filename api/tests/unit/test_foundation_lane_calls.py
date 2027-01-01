"""Lane calls in the AI kit (decision 0049, rules 5, 6 and 7): everything that needs no database."""

from __future__ import annotations

import io
import logging
import math
import uuid
from typing import Any

import pytest
from botocore.exceptions import (
    ConnectTimeoutError,
    EndpointConnectionError,
    IncompleteReadError,
    ReadTimeoutError,
    ResponseStreamingError,
)
from PIL import Image

from app.core import config as core_config
from app.core.ai import mask
from app.core.ai.anthropic_live import _params as anthropic_params
from app.core.ai.bedrock import ModelRequest, ServiceBusy, _request_record
from app.core.ai.bedrock_live import AwsCredentials, LiveBedrock
from app.core.ai.bedrock_live import _params as bedrock_params
from app.core.ai.cell import ModelNotAllowed, check_model, model_for
from app.core.ai.kit import AiKit, AiTask
from app.core.ai.lane_quota import LaneQuota, estimate_input_tokens, lane_role
from app.core.ai.ocr import OcrWord
from app.core.config import LaneConfig, ai_settings
from app.core.packs import default_library
from tests.support.ai import ScriptedBedrock, cell, cell_env, response
from tests.support.packs import LAUNCH

pytestmark = pytest.mark.anyio

NEEDED = {
    "INPUT_TPM": "1000000",
    "RPM": "100",
    "CONCURRENCY": "10",
    "BURST": "100",
    "MAX_TOKENS_BATCH": "1000",
    "MAX_TOKENS_SWEEP": "1000",
    "MAX_TOKENS_RETRY": "1000",
    "MAX_RESERVATION": "100000",
    "MAX_IN_FLIGHT": "500000",
}
SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False}


def lanes(*numbers: int, **extra: str) -> dict[str, str]:
    env = {"PIPELINE_LANES": "1", **extra}
    for n in numbers:
        env[f"BEDROCK_LANE{n}_MODEL_ID"] = f"anthropic.claude-lane{n}-test-v1:0"
        env.update({f"BEDROCK_LANE{n}_{k}": v for k, v in NEEDED.items()})
    return env


def task(model: str) -> AiTask:
    return AiTask(task_id="T-lane", prompt_version="1", model=model, system="Point.", schema=SCHEMA)


def test_a_lane_task_resolves_to_the_lanes_model() -> None:
    settings = cell(**lanes(1, 2, 3))
    for n in (1, 2, 3):
        assert lane_role(n) == f"lane{n}"
        assert model_for(settings, lane_role(n)) == f"anthropic.claude-lane{n}-test-v1:0"


def test_lane_zero_is_not_a_role() -> None:
    with pytest.raises(ValueError):
        lane_role(0)


def test_a_lane_is_refused_when_lanes_are_off_or_it_is_not_configured() -> None:
    off = cell(BEDROCK_LANE1_MODEL_ID="anthropic.claude-lane1-test-v1:0")
    with pytest.raises(ModelNotAllowed):
        model_for(off, "lane1")
    with pytest.raises(ModelNotAllowed):
        model_for(cell(**lanes(1)), "lane2")


@pytest.mark.parametrize("bad", ["eu.anthropic.claude-x", "global.anthropic.claude-x"])
def test_a_lane_model_outside_the_region_is_refused(bad: str) -> None:
    from app.core.config import LaneSettings

    settings = cell(**lanes(1))
    broken = LaneConfig(lane=1, model_id=bad, output_burndown=10)
    object.__setattr__(settings, "lanes", LaneSettings(enabled=True, lanes={1: broken}))
    with pytest.raises(ModelNotAllowed):
        model_for(settings, "lane1")


def test_the_direct_provider_maps_lanes_1_and_2_only() -> None:
    settings = cell(**lanes(1, 2, 3), AI_PRIMARY_PROVIDER="anthropic", ANTHROPIC_API_KEY="k")
    assert dict(settings.direct_lane_models) == {"lane1": "claude-haiku-5-5", "lane2": "claude-sonnet-4-6"}
    assert check_model(settings, "claude-haiku-5-5") == "claude-haiku-5-5"
    assert dict(cell(**lanes(1)).direct_lane_models) == {}
    with pytest.raises(ModelNotAllowed):
        check_model(cell(**lanes(1)), "claude-haiku-5-5")


# --- lane 3 takes only a picture ------------------------------------------------------------------------------------


def masked_image() -> mask.MaskedImage:
    out = io.BytesIO()
    Image.new("RGB", (600, 300), "white").save(out, format="PNG")
    word = OcrWord("p1w1", "clear", (0.1, 0.5, 0.6, 0.5, 0.6, 0.7, 0.1, 0.7), 0.95)
    return mask.mask_page(out.getvalue(), [word], (4.0, 2.0), [])


class NoDatabase:
    """Any use of the database before a refusal fails the test."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError("the database was used")


def no_database() -> Any:
    return NoDatabase()


def pack() -> Any:
    return default_library().combine(*LAUNCH.codes)


async def test_lane_3_without_a_picture_sends_nothing() -> None:
    model = ScriptedBedrock([response({})])
    kit = AiKit(cell(**lanes(3)), model)
    raw: Any = b"raw"
    with pytest.raises(TypeError):
        await kit.run_detached(no_database(), uuid.uuid4(), task("lane3"), pack=pack(), text="x", job_id=uuid.uuid4())
    with pytest.raises(TypeError):
        await kit.run(no_database(), task("lane3"), pack=pack(), text="x", case_id=uuid.uuid4())
    with pytest.raises(TypeError):
        await kit.run_image_detached(no_database(), uuid.uuid4(), task("lane3"), raw, pack=pack(), job_id=uuid.uuid4())
    assert model.requests == []


async def test_lane_3_with_a_picture_changed_after_masking_sends_nothing() -> None:
    model = ScriptedBedrock([response({})])
    picture = masked_image()
    object.__setattr__(picture, "data", picture.data + b"x")
    with pytest.raises(TypeError):
        await AiKit(cell(**lanes(3)), model).run_image_detached(
            no_database(), uuid.uuid4(), task("lane3"), picture, pack=pack(), job_id=uuid.uuid4()
        )
    assert model.requests == []


@pytest.mark.parametrize("method", ["run", "run_image"])
async def test_a_lane_task_is_not_run_on_a_held_connection(method: str) -> None:
    """The reservation must commit before the call, or no other process sees it."""
    model = ScriptedBedrock([response({})])
    kit = AiKit(cell(**lanes(1)), model)
    args: tuple[Any, ...] = (no_database(), task("lane1"))
    if method == "run_image":
        args = (*args, masked_image())
    extra: dict[str, Any] = {} if method == "run_image" else {"text": "x"}
    with pytest.raises(ValueError):
        await getattr(kit, method)(*args, pack=pack(), case_id=uuid.uuid4(), job_id=uuid.uuid4(), **extra)
    assert model.requests == []


# --- thinking -------------------------------------------------------------------------------------------------------


def request(thinking: str | None = None) -> ModelRequest:
    extra: dict[str, Any] = {} if thinking is None else {"thinking": thinking}
    return ModelRequest(model_id="anthropic.claude-x", system="s", context={}, text="t", schema=SCHEMA, **extra)


def test_thinking_off_leaves_todays_request_and_recording_key_unchanged() -> None:
    off = request("off")
    assert _request_record(off) == _request_record(request())
    assert "thinking" not in _request_record(off)
    sent = bedrock_params(off)
    assert sent["additionalModelRequestFields"] == {"thinking": {"type": "disabled"}}
    assert sent["inferenceConfig"] == {"maxTokens": 4096, "temperature": 0.0}
    assert sent["toolConfig"]["toolChoice"] == {"tool": {"name": "record_output"}}
    direct = anthropic_params(off)
    assert direct["thinking"] == {"type": "disabled"}
    assert direct["tool_choice"] == {"type": "tool", "name": "record_output"}
    assert "output_config" not in direct


def test_pinned_thinking_reaches_both_live_clients() -> None:
    on = request("high")
    assert _request_record(on)["thinking"] == "high"
    sent = bedrock_params(on)
    assert sent["additionalModelRequestFields"] == {
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": "high"},
    }
    # A forced tool and a temperature are refused while a model thinks.
    assert sent["toolConfig"]["toolChoice"] == {"auto": {}}
    assert sent["inferenceConfig"] == {"maxTokens": 4096}
    assert "record_output" in sent["system"][0]["text"]
    direct = anthropic_params(on)
    assert direct["thinking"] == {"type": "adaptive"}
    assert direct["output_config"] == {"effort": "high"}
    assert direct["tool_choice"] == {"type": "auto"}
    assert "record_output" in direct["system"][0]["text"]


# --- the quota statement and the estimate ----------------------------------------------------------------------------


def test_the_estimate_rounds_up_over_every_part() -> None:
    assert estimate_input_tokens("ab") == 1
    assert estimate_input_tokens("abcd", "abc") == math.ceil(7 / 3)
    assert estimate_input_tokens("é" * 3) == 2  # bytes, not characters
    assert estimate_input_tokens("", image_size=(750, 2)) == 2


def test_a_timed_out_call_stays_charged_at_its_reservation() -> None:
    lane = LaneConfig(
        lane=1,
        model_id="anthropic.x",
        output_burndown=10,
        input_tpm=1000,
        rpm=10,
        concurrency=1,
        burst=10,
        max_tokens_batch=1,
        max_tokens_sweep=1,
        max_tokens_retry=1,
        max_reservation=1000,
        max_in_flight=1000,
    )
    quota = LaneQuota(lane)
    held = quota.admit(100, 200, 0.0).reservation
    assert held is not None
    assert quota.charge(held, 1.0) == 300
    assert quota.used_tokens(1.0) == 300
    assert quota.admit(1, 1, 2.0).reservation is not None  # the concurrency is free again


@pytest.mark.parametrize(
    ("failure", "may_have_run"),
    [
        (ReadTimeoutError(endpoint_url="x"), True),
        (IncompleteReadError(actual_bytes=1, expected_bytes=2), True),
        (ResponseStreamingError(error="x"), True),
        (ConnectTimeoutError(endpoint_url="x"), False),
        (EndpointConnectionError(endpoint_url="x"), False),
    ],
)
async def test_only_a_call_that_never_reached_bedrock_gives_its_reservation_back(
    monkeypatch: pytest.MonkeyPatch, failure: Exception, may_have_run: bool
) -> None:
    live = LiveBedrock(cell(**lanes(1)), AwsCredentials("id", "secret"))

    def broken(**_params: Any) -> None:
        raise failure

    monkeypatch.setattr(live, "client", type("Client", (), {"converse": staticmethod(broken)})())
    asked = ModelRequest(model_id=cell_env()["BEDROCK_SONNET_MODEL_ID"], system="s", context={}, text="t", schema={})
    with pytest.raises(ServiceBusy) as caught:
        await live.invoke(asked)
    assert caught.value.timed_out is may_have_run


# --- the overflow setting is retired ------------------------------------------------------------------------------


def test_a_cell_still_setting_overflow_models_starts_with_one_warning(caplog: pytest.LogCaptureFixture) -> None:
    core_config.warn_retired_overflow.cache_clear()
    env = cell_env(BEDROCK_OVERFLOW_MODEL_IDS="anthropic.claude-old-v1:0,eu.anthropic.nonsense")
    with caplog.at_level(logging.WARNING, logger="app.config"):
        settings = ai_settings(env)
        ai_settings(env)
    warnings = [r for r in caplog.records if "BEDROCK_OVERFLOW_MODEL_IDS" in r.getMessage()]
    assert len(warnings) == 1
    assert "claude-old" not in warnings[0].getMessage()
    assert not hasattr(settings, "overflow_models")
    with pytest.raises(ModelNotAllowed):
        check_model(settings, "anthropic.claude-old-v1:0")
