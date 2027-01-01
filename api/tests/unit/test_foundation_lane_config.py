"""core/config.py: the model lanes (decision 0049) come from the cell config, in-region IDs only (rule 5)."""

from __future__ import annotations

import pytest

from app.core.ai.cell import ModelNotAllowed, check_model
from app.core.config import ConfigError, ai_settings, lane_settings

BASE = {
    "REGION": "zz",
    "AWS_REGION": "zz-home-1",
    "BEDROCK_SONNET_MODEL_ID": "anthropic.zz-sonnet",
    "BEDROCK_OPUS_MODEL_ID": "anthropic.zz-opus",
    "BEDROCK_ENDPOINT": "https://bedrock-runtime.zz-home-1.example.com",
    "AZURE_DI_ENDPOINT": "https://di.example.com",
    "AZURE_SPEECH_ENDPOINT": "wss://speech.example.com",
    "AI_ENDPOINT_ALLOW_LIST": "bedrock-runtime.zz-home-1.example.com,di.example.com,speech.example.com",
}
NEEDED = (
    "INPUT_TPM",
    "RPM",
    "CONCURRENCY",
    "BURST",
    "MAX_TOKENS_BATCH",
    "MAX_TOKENS_SWEEP",
    "MAX_TOKENS_RETRY",
    "MAX_RESERVATION",
    "MAX_IN_FLIGHT",
)


def lane_env(lane: int, model: str = "anthropic.zz-lane") -> dict[str, str]:
    env = {f"BEDROCK_LANE{lane}_MODEL_ID": f"{model}-{lane}"}
    env.update({f"BEDROCK_LANE{lane}_{name}": "1000" for name in NEEDED})
    return env


def test_lanes_are_off_by_default_with_the_documented_thresholds() -> None:
    found = lane_settings({})
    assert found.enabled is False
    assert dict(found.lanes) == {}
    assert found.max_rejected_share == 0.2
    assert found.max_unresolved_regions == 3
    assert found.qa_sample_rate == 0.02
    assert found.sweep_batch_regions == 8


@pytest.mark.parametrize("lane", [1, 2, 3])
@pytest.mark.parametrize(
    "model_id",
    [
        "eu.anthropic.zz-model",
        "global.anthropic.zz-model",
        "arn:aws:bedrock:zz-home-1::foundation-model/anthropic.zz-model",
    ],
)
def test_a_cross_region_id_or_arn_is_refused_for_each_lane(lane: int, model_id: str) -> None:
    with pytest.raises(ConfigError, match=f"BEDROCK_LANE{lane}_MODEL_ID"):
        lane_settings({f"BEDROCK_LANE{lane}_MODEL_ID": model_id})


def test_an_unset_lane_is_absent() -> None:
    found = lane_settings({"PIPELINE_LANES": "1", **lane_env(2)})
    assert list(found.lanes) == [2]


@pytest.mark.parametrize("missing", NEEDED)
def test_a_lane_switched_on_without_its_quota_is_refused_at_start_up(missing: str) -> None:
    env = {"PIPELINE_LANES": "1", **lane_env(1)}
    del env[f"BEDROCK_LANE1_{missing}"]
    with pytest.raises(ConfigError, match=f"BEDROCK_LANE1_{missing}"):
        lane_settings(env)
    with pytest.raises(ConfigError, match=f"BEDROCK_LANE1_{missing}"):
        ai_settings({**BASE, **env})


def test_a_lane_needs_no_quota_while_lanes_are_off() -> None:
    found = lane_settings({"BEDROCK_LANE1_MODEL_ID": "anthropic.zz-lane-1"})
    assert found.lanes[1].input_tpm is None


def test_unset_quotas_stay_unset_and_burndown_and_thinking_have_defaults() -> None:
    env = {"PIPELINE_LANES": "1", **lane_env(1), **lane_env(2), **lane_env(3)}
    lanes = lane_settings(env).lanes
    assert [lanes[n].output_burndown for n in (1, 2, 3)] == [10, 5, 5]
    assert all(lanes[n].tokens_per_day is None and lanes[n].output_tpm is None for n in (1, 2, 3))
    assert all(lanes[n].thinking == "off" for n in (1, 2, 3))


def test_the_optional_values_are_read() -> None:
    env = {
        "PIPELINE_LANES": "1",
        **lane_env(1),
        "BEDROCK_LANE1_OUTPUT_TPM": "7",
        "BEDROCK_LANE1_TOKENS_PER_DAY": "8",
        "BEDROCK_LANE1_OUTPUT_BURNDOWN": "9",
        "BEDROCK_LANE1_THINKING": "low",
        "LANE_MAX_REJECTED_SHARE": "0.5",
        "LANE_MAX_UNRESOLVED_REGIONS": "0",
        "LANE_QA_SAMPLE_RATE": "0",
        "SWEEP_BATCH_REGIONS": "2",
    }
    found = lane_settings(env)
    lane = found.lanes[1]
    assert (lane.output_tpm, lane.tokens_per_day, lane.output_burndown, lane.thinking) == (7, 8, 9, "low")
    assert (found.max_rejected_share, found.max_unresolved_regions) == (0.5, 0)
    assert (found.qa_sample_rate, found.sweep_batch_regions) == (0.0, 2)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LANE_MAX_REJECTED_SHARE", "1.1"),
        ("LANE_MAX_REJECTED_SHARE", "nan"),
        ("LANE_QA_SAMPLE_RATE", "-0.1"),
        ("LANE_MAX_UNRESOLVED_REGIONS", "-1"),
        ("SWEEP_BATCH_REGIONS", "0"),
        ("BEDROCK_LANE1_RPM", "0"),
        ("BEDROCK_LANE1_THINKING", "sometimes"),
    ],
)
def test_a_bad_value_is_refused_and_named(name: str, value: str) -> None:
    with pytest.raises(ConfigError, match=name):
        lane_settings({"PIPELINE_LANES": "1", **lane_env(1), name: value})


def test_lane_models_are_allowed_only_while_lanes_are_on() -> None:
    on = ai_settings({**BASE, "PIPELINE_LANES": "1", **lane_env(1)})
    assert check_model(on, "anthropic.zz-lane-1") == "anthropic.zz-lane-1"
    off = ai_settings({**BASE, **lane_env(1)})
    with pytest.raises(ModelNotAllowed):
        check_model(off, "anthropic.zz-lane-1")


@pytest.mark.parametrize("purpose", ["BATCH", "SWEEP", "RETRY"])
@pytest.mark.parametrize("limit", ["MAX_RESERVATION", "MAX_IN_FLIGHT", "INPUT_TPM"])
def test_an_output_allowance_that_no_call_could_reserve_is_refused_at_start_up(purpose: str, limit: str) -> None:
    env = {"PIPELINE_LANES": "1", **lane_env(1)}
    env.update({f"BEDROCK_LANE1_{name}": "12000" for name in NEEDED})
    lane_settings(env)
    env[f"BEDROCK_LANE1_{limit}"] = "8000"
    for other in {"BATCH", "SWEEP", "RETRY"} - {purpose}:
        env[f"BEDROCK_LANE1_MAX_TOKENS_{other}"] = "100"
    with pytest.raises(ConfigError, match=f"BEDROCK_LANE1_MAX_TOKENS_{purpose}"):
        lane_settings(env)


def test_lanes_switched_on_with_no_lane_are_refused_at_start_up() -> None:
    with pytest.raises(ConfigError, match="PIPELINE_LANES"):
        lane_settings({"PIPELINE_LANES": "1"})
