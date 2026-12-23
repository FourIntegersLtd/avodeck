"""Every call that goes without the strict schema says so, once, with the task and a reason code and nothing
else (rule 6): a refused schema was remembered and every later call went plain without a word."""

from __future__ import annotations

import logging
from typing import Any

import httpx2
import pytest

from app.core.ai.anthropic_live import LiveAnthropic
from app.core.ai.bedrock import ModelRequest
from app.core.config import ai_settings
from tests.support.ai import cell_env
from tests.support.live_ai import sse_events

pytestmark = pytest.mark.anyio

SECRET = "zzsecretwords"
SCHEMA: dict[str, Any] = {"type": "object", "required": ["a"], "properties": {"a": {"type": "string"}}}
REPLY: dict[str, Any] = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": "claude-sonnet-4-6",
    "content": [{"type": "tool_use", "id": "t1", "name": "record_output", "input": {"a": SECRET}}],
    "stop_reason": "tool_use",
    "stop_sequence": None,
    "usage": {"input_tokens": 1, "output_tokens": 1},
}


def client(refuse_strict: bool, request_id: str = "req_abc123") -> LiveAnthropic:
    def handle(req: httpx2.Request) -> httpx2.Response:
        if refuse_strict and b'"strict":true' in req.content.replace(b" ", b""):
            error = {"type": "invalid_request_error", "message": SECRET}
            headers = {"request-id": request_id}
            return httpx2.Response(400, json={"type": "error", "error": error}, headers=headers)
        return httpx2.Response(200, content=sse_events(REPLY), headers={"content-type": "text/event-stream"})

    settings = ai_settings(cell_env(AI_PRIMARY_PROVIDER="anthropic", ANTHROPIC_API_KEY="sk-ant-test-not-real"))
    return LiveAnthropic(settings, "sk-ant-test-not-real", transport=httpx2.MockTransport(handle))


def request() -> ModelRequest:
    return ModelRequest(
        model_id="claude-sonnet-4-6", system="s", context={}, text=SECRET, schema=SCHEMA, max_tokens=64, task_id="T-x"
    )


def fallbacks(caplog: pytest.LogCaptureFixture) -> list[tuple[int, str]]:
    return [
        (r.levelno, r.getMessage())
        for r in caplog.records
        if r.name == "app.ai.anthropic" and r.getMessage().startswith("strict schema fallback:")
    ]


async def test_each_call_sent_without_strict_logs_one_line_and_only_the_refusal_warns(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="app")
    live = client(refuse_strict=True)
    await live.invoke(request())
    await live.invoke(request())
    await live.invoke(request())
    earlier = (logging.INFO, "strict schema fallback: task=T-x reason=refused_earlier")
    assert fallbacks(caplog) == [
        (logging.WARNING, "strict schema fallback: task=T-x reason=schema_refused request_id=req_abc123"),
        earlier,
        earlier,
    ]
    assert SECRET not in caplog.text


async def test_a_request_id_that_is_not_an_id_is_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="app")
    await client(refuse_strict=True, request_id=f"{SECRET} and more").invoke(request())
    assert fallbacks(caplog) == [
        (logging.WARNING, "strict schema fallback: task=T-x reason=schema_refused request_id=-")
    ]
    assert SECRET not in caplog.text


async def test_a_call_that_stays_strict_logs_no_fallback(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="app")
    await client(refuse_strict=False).invoke(request())
    assert fallbacks(caplog) == []
