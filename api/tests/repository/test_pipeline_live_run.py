"""The live check run end to end through the real `process_bundle` job, over the committed pages, with a
stand-in model: the spend bounds hold and the result holds counts only, never page text (rule 6).
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit

import pytest

from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.evals import extraction_live
from tests.repository.test_pipeline_support import (
    ROOT,
    expected,
    recorded_source_keys,
    subset_entries,
    subset_numbers,
)
from tests.support.ai import cell_env

pytestmark = pytest.mark.anyio

SENTINEL = "zzsentinel"
PAGE = re.compile(r"=== PAGE (\d+) ===\n(.*?)(?=\n\n=== PAGE |\Z)", re.DOTALL)
WORD = re.compile(r"^(p\d+w\d+) (\S+)$", re.MULTILINE)


class StandIn:
    """Answers each page with one fact quoting its first word, plus text that must never be written out."""

    endpoint = "https://api.anthropic.com"

    def __init__(self) -> None:
        self.requests: list[ModelRequest] = []
        self.words: set[str] = set()

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        pages = []
        for number, body in PAGE.findall(request.text):
            found = WORD.findall(body)
            self.words.update(word for _, word in found)
            facts: list[dict[str, Any]] = [
                {
                    "kind": "result",
                    "value": word,
                    "word_ids": [word_id],
                    "clinician_role": None,
                    "fields": {"test": SENTINEL},
                }
                for word_id, word in found[:1]
            ]
            pages.append(
                {
                    "page_no": int(number),
                    "source_type": sorted(recorded_source_keys().values())[0],
                    "printed_dates": [],
                    "facts": facts,
                    "references_out": [],
                    "availability_evidence": [],
                    "actions_requested_of_clinician": [],
                    "entries": [],
                }
            )
        return ModelResponse(output={"pages": pages}, input_tokens=100, output_tokens=50, model_id=request.model_id)


@pytest.fixture(autouse=True)
def scratch_port(monkeypatch: pytest.MonkeyPatch, admin_dsn: str) -> int:
    """These runs take the test database they are given as their scratch one (CI's port is not the founder's
    scratch port); the guard itself is unchanged and still refuses every other port."""
    port = urlsplit(admin_dsn).port
    assert port is not None
    monkeypatch.setattr(extraction_live, "SCRATCH_PORT", port)
    return port


def source() -> extraction_live.Source:
    return extraction_live.Source(
        pages={int(e["page"]): (ROOT / str(e["file"])).read_bytes() for e in subset_entries()},
        recordings=ROOT,
        case=expected("case.json"),
    )


async def execute(
    fake: StandIn, admin_dsn: str, api_dsn: str, worker_dsn: str, auth_env: dict[str, str], **options: Any
) -> dict[str, Any]:
    settings: dict[str, Any] = {"arm": "on", "max_calls": 50, "first_call_only": False, **options}
    return await extraction_live.execute(
        sample=sorted(subset_numbers()),
        source=source(),
        env=cell_env(AI_PRIMARY_PROVIDER="anthropic", ANTHROPIC_API_KEY="test-key", AI_EXTRACTION_BATCH_SIZE="4"),
        scratch=extraction_live.Scratch(admin_dsn, api_dsn, worker_dsn, auth_env),
        client_factory=lambda _settings: fake,
        **settings,
    )


async def test_a_full_run_scores_every_page_and_writes_no_page_text(
    admin_dsn: str, api_dsn: str, worker_dsn: str, auth_env: dict[str, str]
) -> None:
    fake = StandIn()
    result = await execute(fake, admin_dsn, api_dsn, worker_dsn, auth_env)

    assert result["partial"] is False
    assert result["arm"] == "on"
    assert result["calls"]["sent"] == len(fake.requests) > 0
    assert result["calls"]["accepted_strict"] == result["calls"]["sent"]
    assert result["pages"]["sampled"] == len(subset_numbers())
    assert result["provenance"]["pass_rate"] == 1.0
    assert set(result["accuracy"]) >= {"recall", "precision", "provenance_pass_rate"}

    written = json.dumps(result)
    assert SENTINEL not in written
    case = expected("case.json")
    for text in [*case["case_names"], case["nhs_number"], case["postcode"], case["dob"]]:
        assert str(text) not in written
    strings = set(re.findall(r'"([^"]*)"', written))
    own_words = {"result", "letter", "consultation", "prescription", "value", "test", "pages", "task", "results"}
    own_words |= {"fields", "repeat", "sent"}  # the result's own key names
    leaked = {word for word in fake.words if len(word) > 3 and word.lower() not in own_words} & strings
    assert not leaked, f"{len(leaked)} page words were written"


async def test_the_call_cap_stops_exactly_and_the_result_says_partial(
    admin_dsn: str, api_dsn: str, worker_dsn: str, auth_env: dict[str, str]
) -> None:
    fake = StandIn()
    result = await execute(fake, admin_dsn, api_dsn, worker_dsn, auth_env, max_calls=2)

    assert len(fake.requests) == 2
    assert result["calls"]["sent"] == 2
    assert result["partial"] is True


async def test_first_call_only_sends_exactly_one_call(
    admin_dsn: str, api_dsn: str, worker_dsn: str, auth_env: dict[str, str]
) -> None:
    fake = StandIn()
    result = await execute(fake, admin_dsn, api_dsn, worker_dsn, auth_env, first_call_only=True)

    assert len(fake.requests) == 1
    assert result["first_call"] == {"accepted_strict": True, "fallback_reason": None, "answered": True}


async def test_the_guard_still_refuses_any_other_port(
    scratch_port: int, admin_dsn: str, api_dsn: str, worker_dsn: str, auth_env: dict[str, str]
) -> None:
    fake = StandIn()
    for n in range(3):
        dsns = [admin_dsn, api_dsn, worker_dsn]
        dsns[n] = dsns[n].replace(f":{scratch_port}/", f":{scratch_port + 1}/")
        with pytest.raises(ValueError, match="scratch database"):
            await execute(fake, dsns[0], dsns[1], dsns[2], auth_env)
    assert fake.requests == []
