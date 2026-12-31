"""The flat form of a strict schema (`AI_STRICT_FLAT_NULLS`): the launch extraction schema fits the direct API's
limit of 16 union-typed parameters by sending an absent value as an empty string instead of a null union, and
the answer is put back in the task's own shape before anything reads it. No network, no live model."""

from __future__ import annotations

import copy
import json
import random
from typing import Any

import httpx2
import jsonschema_rs
import pytest

from app.core.ai.anthropic_live import LiveAnthropic, _params
from app.core.ai.bedrock import ModelRequest
from app.core.ai.strict import from_flat, strict_limits, strict_schema
from app.core.config import ConfigError, ai_settings
from app.core.packs import MergedPack, load_library
from app.features.pipeline import extract
from tests.support.ai import cell_env
from tests.support.live_ai import sse_events
from tests.support.packs import FIXTURE, LAUNCH_ROOT

pytestmark = pytest.mark.anyio


def launch_packs() -> list[MergedPack]:
    """Every combination the launch cell offers, through the pack loader."""
    library = load_library(LAUNCH_ROOT)
    combos = library.combinations_in(ai_settings(cell_env()).region)
    assert combos
    return [library.combine(*(p.code for p in combo)) for combo in combos]


def fixture_pack() -> MergedPack:
    return load_library(FIXTURE.root).combine(*FIXTURE.codes)


# An invented task with every kind of value that can be left out.
MIXED: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["kept", "nullable"],
    "properties": {
        "kept": {"type": "string"},
        "nullable": {"type": ["string", "null"]},
        "text": {"type": "string"},
        "count": {"type": "integer"},
        "score": {"type": ["number", "null"]},
        "flag": {"type": "boolean"},
        "maybe": {"type": ["boolean", "null"]},
        "label": {"type": "string", "enum": ["x", "y"]},
        "bare": {"enum": ["x", "y"]},
        "blank_label": {"enum": ["", "y"]},  # "" is a listed value, so it cannot mean absent
        "dated": {"type": "string", "format": "date"},  # "" is not a date
        "list": {"type": "array", "items": {"type": "string"}},
        "linked": {"$ref": "#/$defs/thing"},
    },
    "$defs": {"thing": {"type": "object", "properties": {"n": {"type": "string"}}}},
}


def resolve(node: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    return root["$defs"][node["$ref"].rsplit("/", 1)[1]] if "$ref" in node else node


def types_of(node: dict[str, Any]) -> list[str]:
    kind = node.get("type", [])
    return [kind] if isinstance(kind, str) else list(kind)


def sample(node: dict[str, Any], root: dict[str, Any], rng: random.Random) -> Any:
    """A random answer valid under the task's own schema. An optional property that could also be null is left
    out, never written as null: the two mean the same, and the flat form keeps only the first."""
    node = resolve(node, root)
    if "enum" in node:
        return rng.choice(node["enum"])
    if "anyOf" in node:
        return sample(rng.choice(node["anyOf"]), root, rng)
    kinds = types_of(node)
    real = [k for k in kinds if k != "null"]
    if "null" in kinds and (not real or rng.random() < 0.3):
        return None
    kind = rng.choice(real) if real else ("object" if "properties" in node else "string")
    if kind == "object":
        return sample_object(node, root, rng)
    if kind == "array":
        most = node.get("maxItems", 3)
        count = rng.randint(node.get("minItems", 0), min(most, node.get("minItems", 0) + 2))
        return [sample(node["items"], root, rng) for _ in range(count)]
    if kind == "boolean":
        return rng.random() < 0.5
    if kind == "integer":
        return rng.randint(node.get("minimum", -5), node.get("maximum", 500))
    if kind == "number":
        return rng.choice([0, -3, 2.5, 1000000.25])
    if node.get("format") == "date":
        return "2001-02-03"
    return rng.choice(["a", "false", "0", "nil", "none", " x ", "12 mg"])[: node.get("maxLength", 40)]


def sample_object(node: dict[str, Any], root: dict[str, Any], rng: random.Random) -> dict[str, Any]:
    properties = dict(node.get("properties", {}))
    required = set(node.get("required", []))
    out: dict[str, Any] = {}
    for name, sub in properties.items():
        if name not in required and rng.random() < 0.5:
            continue
        value = sample(sub, root, rng)
        if value is None and name not in required:
            continue
        out[name] = value
    for condition in node.get("allOf", []):  # `if kind == K then fields: ...`
        [(on, test)] = condition["if"]["properties"].items()
        if out.get(on) == test["const"]:
            for name, sub in condition["then"]["properties"].items():
                out[name] = sample({**properties[name], **sub}, root, rng)
    return out


def to_flat(value: Any, node: dict[str, Any], root: dict[str, Any]) -> Any:
    """What a model held to the flat schema writes for `value`: every property, "" for what it leaves out."""
    node = resolve(node, root)
    if "anyOf" in node:
        for branch in node["anyOf"]:
            if branch.get("type") == "null":
                continue
            if isinstance(value, dict) and any(
                len(p.get("enum", [])) == 1 and value.get(n) != p["enum"][0]
                for n, p in branch.get("properties", {}).items()
            ):
                continue
            return to_flat(value, branch, root) if value is not None else None
    if isinstance(value, dict):
        out = {}
        for name, sub in node["properties"].items():
            given = value.get(name)
            sub_types = types_of(resolve(sub, root))
            if given is None:
                takes_null = "null" in sub_types or None in sub.get("enum", []) or "anyOf" in sub
                out[name] = None if takes_null else ""
            elif isinstance(given, bool) and sub_types == ["string"]:
                out[name] = "true" if given else "false"
            elif isinstance(given, int | float) and sub_types == ["string"]:
                out[name] = json.dumps(given)
            else:
                out[name] = to_flat(given, sub, root)
        return out
    if isinstance(value, list):
        return [to_flat(item, node["items"], root) for item in value]
    return value


def schemas() -> list[tuple[str, dict[str, Any], set[str]]]:
    """(name, the task's schema, every fact kind its `anyOf` has a branch for)."""
    packs = [("fixture", fixture_pack()), *((f"launch{i}", p) for i, p in enumerate(launch_packs()))]
    found = [(name, extract.output_schema(p), {k["key"] for k in p.fact_kinds()}) for name, p in packs]
    return [("mixed", MIXED, set()), *found]


@pytest.mark.parametrize(("_name", "schema", "kinds"), schemas(), ids=[n for n, _, _ in schemas()])
def test_any_valid_answer_survives_the_trip_through_the_flat_form(
    _name: str, schema: dict[str, Any], kinds: set[str]
) -> None:
    before = copy.deepcopy(schema)
    sent = strict_schema(schema, flat_nulls=True)
    original = jsonschema_rs.validator_for(schema)
    flat = jsonschema_rs.validator_for(sent)
    rng = random.Random(20261223)
    seen: set[str] = set()
    for _ in range(60):
        answer = sample(schema, schema, rng)
        assert original.is_valid(answer), list(original.iter_errors(answer))[:1]
        written = to_flat(answer, sent, sent)
        assert flat.is_valid(written), list(flat.iter_errors(written))[:1]
        assert from_flat(written, schema) == answer
        seen.update(f["kind"] for page in answer.get("pages", []) for f in page.get("facts", []))
    assert seen == kinds
    assert schema == before


def test_the_launch_extraction_schema_fits_the_published_limits_when_flat() -> None:
    for pack in launch_packs():
        assert not strict_limits(strict_schema(extract.output_schema(pack))).within_limits  # why flat exists
        counts = strict_limits(strict_schema(extract.output_schema(pack), flat_nulls=True))
        assert counts.within_limits, counts


def test_flat_keeps_every_field_and_every_listed_value() -> None:
    def walk(node: Any, found: dict[str, set[Any]]) -> dict[str, set[Any]]:
        if isinstance(node, dict):
            for name, sub in node.get("properties", {}).items():
                found.setdefault(name, set()).update(sub.get("enum", []))
            for key, value in node.items():
                if key != "enum":
                    walk(value, found)
        elif isinstance(node, list):
            for value in node:
                walk(value, found)
        return found

    for pack in [*launch_packs(), fixture_pack()]:
        schema = extract.output_schema(pack)
        now, flat = walk(strict_schema(schema), {}), walk(strict_schema(schema, flat_nulls=True), {})
        assert set(flat) == set(now)
        for name, values in now.items():
            assert values - {None} <= flat[name]
            assert flat[name] - values <= {"", "true", "false"}
        assert "x-flat" not in json.dumps(strict_schema(schema, flat_nulls=True))


def test_no_real_value_collides_with_the_absent_marker() -> None:
    """ "" is absent only where it cannot be a listed value or a formatted one; those stay a null union."""
    props = strict_schema(MIXED, flat_nulls=True)["properties"]
    assert props["blank_label"] == {"anyOf": [{"enum": ["", "y"]}, {"type": "null"}]}
    assert props["dated"]["type"] == ["string", "null"]
    assert props["list"]["type"] == ["array", "null"]
    assert (props["maybe"]["type"], props["maybe"]["enum"]) == ("string", ["true", "false", ""])
    assert props["count"]["type"] == "string"
    assert from_flat({"blank_label": "", "dated": None, "text": ""}, MIXED) == {"blank_label": ""}
    # The words "false", "0" and "none" are values, never absence.
    assert from_flat({"text": "none", "count": "0", "flag": "false"}, MIXED) == {
        "text": "none",
        "count": 0,
        "flag": False,
    }


def test_each_flattened_property_says_what_the_empty_string_means() -> None:
    """Nothing else sent says it, and the prompt says "leave it null" (the setting off sends no description)."""
    props = strict_schema(MIXED, flat_nulls=True)["properties"]
    for name in ("nullable", "text", "count", "score", "flag", "maybe", "label", "bare"):
        assert "empty string means the page does not give it" in props[name]["description"].lower(), name
    for name in ("kept", "blank_label", "dated", "list", "linked"):  # not flattened
        assert "description" not in props[name], name
    assert "description" not in json.dumps(strict_schema(MIXED))
    own = {"type": "object", "properties": {"a": {"type": "string", "description": "A short code."}}}
    said = strict_schema(own, flat_nulls=True)["properties"]["a"]["description"]
    assert said.startswith("A short code. ") and "empty string" in said.lower()


@pytest.mark.parametrize("written", ["null", "NULL", " Null "])
def test_null_written_as_text_is_absent_except_in_a_closed_list_or_a_field_not_flattened(written: str) -> None:
    answer = {name: written for name in ("kept", "nullable", "text", "count", "score", "label")}
    # `score` could be null or left out (the same thing), so it is left out, as the other optional ones are.
    assert from_flat(answer, MIXED) == {"kept": written, "nullable": None, "label": written}


WORDS = [("w1", "Received"), ("w2", "3"), ("w3", "March"), ("w4", "2001"), ("w5", "None")]


def launch_page(written: str) -> dict[str, Any]:
    """One page of a flat answer with `written` in a date, a text and a number-like field, mapped back."""
    fact = {
        "kind": "prescription",
        "clinician_role": written,
        "fields": {"date": written, "dose": written, "quantity": written},
        "value": "Received",
        "word_ids": ["w1"],
    }
    evidence = {"kind": "received", "date": written, "word_ids": ["w1", "w2", "w3", "w4"]}
    answer = {"pages": [{"page_no": 1, "facts": [fact], "availability_evidence": [evidence]}]}
    page: dict[str, Any] = from_flat(answer, extract.output_schema(launch_packs()[0]))["pages"][0]
    return page


def stored_fields(page: dict[str, Any], words: list[tuple[str, str]] = WORDS) -> dict[str, Any]:
    fact = page["facts"][0]
    return extract.checked_fields(
        fact["kind"], fact["fields"], fact["word_ids"], words, set(), None, launch_packs()[0]
    )


@pytest.mark.parametrize("written", ["null", "Null"])
def test_the_pipeline_reads_a_written_null_as_not_given(written: str) -> None:
    page = launch_page(written)
    assert page["facts"][0]["clinician_role"] is None
    assert page["facts"][0]["fields"] == {}
    assert stored_fields(page) == {}
    [kept] = extract.sort_evidence(page, WORDS, set(), launch_packs()[0])
    assert kept["date"] == "2001-03-03"  # still dated from its own words


def test_none_stays_the_page_s_own_word_and_is_held_to_the_page_like_any_other() -> None:
    """ "none" is not mapped: a page can print it. What is not on the page is still dropped by the pipeline."""
    page = launch_page("none")
    assert page["facts"][0]["fields"] == {"date": "none", "dose": "none", "quantity": "none"}
    assert stored_fields(page) == {"date": "none", "dose": "none", "quantity": "none"}  # "None" is printed
    assert stored_fields(page, WORDS[:4]) == {}  # and is dropped from a page that does not print it
    assert extract.sort_evidence(page, WORDS, set(), launch_packs()[0]) == []  # no words print that date


@pytest.mark.parametrize("written", ["twelve", "NaN", "1e999", "true", "1.5"])
def test_a_number_that_is_not_one_is_left_for_the_schema_check_to_refuse(written: str) -> None:
    assert from_flat({"count": written}, {"type": "object", "properties": {"count": {"type": "integer"}}}) == {
        "count": written
    }


def test_an_answer_in_the_wrong_shape_is_passed_on_not_raised() -> None:
    schema = extract.output_schema(fixture_pack())
    for wrong in ({}, {"pages": "x"}, {"pages": [None, 3, {"facts": [{"kind": 7, "fields": []}]}]}):
        assert from_flat(wrong, schema) == wrong


def test_the_setting_is_off_unless_the_cell_turns_it_on() -> None:
    assert ai_settings(cell_env()).strict_flat_nulls is False
    assert ai_settings(cell_env(AI_STRICT_FLAT_NULLS="1")).strict_flat_nulls is True
    with pytest.raises(ConfigError, match="AI_STRICT_FLAT_NULLS"):
        ai_settings(cell_env(AI_STRICT_FLAT_NULLS="maybe"))


def message(output: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-4-6",
        "content": [{"type": "tool_use", "id": "t1", "name": "record_output", "input": output}],
        "stop_reason": "tool_use",
        "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }


SMALL: dict[str, Any] = {
    "type": "object",
    "required": ["kind"],
    "properties": {"kind": {"type": ["string", "null"]}, "note": {"type": "string"}},
}
# Over the limit of 16 union-typed parameters, so the flat form is needed.
MANY = {f"p{i}": {"type": ["string", "null"]} for i in range(17)}
OVER: dict[str, Any] = {**SMALL, "properties": {**SMALL["properties"], **MANY}}


def asking(schema: dict[str, Any]) -> ModelRequest:
    return ModelRequest(
        model_id="claude-sonnet-4-6", system="s", context={}, text="t", schema=schema, max_tokens=64, task_id="T-x"
    )


ASK = asking(OVER)


async def ask(
    refuse_strict: bool, schema: dict[str, Any] = OVER, **env: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    seen: list[dict[str, Any]] = []

    def handle(req: httpx2.Request) -> httpx2.Response:
        body = json.loads(req.content)
        seen.append(body)
        if refuse_strict and body["tools"][0].get("strict"):
            return httpx2.Response(
                400, json={"type": "error", "error": {"type": "invalid_request_error", "message": "refused"}}
            )
        content = sse_events(message({"kind": "", "note": ""}))
        return httpx2.Response(200, content=content, headers={"content-type": "text/event-stream"})

    settings = ai_settings(cell_env(AI_PRIMARY_PROVIDER="anthropic", ANTHROPIC_API_KEY="sk-ant-test-not-real", **env))
    client = LiveAnthropic(settings, "sk-ant-test-not-real", transport=httpx2.MockTransport(handle))
    return (await client.invoke(asking(schema))).output, seen


async def test_off_the_request_is_today_s_and_the_answer_is_left_alone() -> None:
    output, seen = await ask(refuse_strict=False)
    assert output == {"kind": "", "note": ""}
    assert seen[0]["tools"][0]["input_schema"] == strict_schema(OVER)
    assert seen[0]["tools"] == _params(ASK)["tools"]


async def test_on_the_flat_schema_is_sent_and_the_answer_comes_back_in_the_task_s_shape() -> None:
    output, seen = await ask(refuse_strict=False, AI_STRICT_FLAT_NULLS="1")
    assert seen[0]["tools"][0]["input_schema"] == strict_schema(OVER, flat_nulls=True)
    assert seen[0]["system"] == _params(ASK)["system"] and seen[0]["messages"] == _params(ASK)["messages"]
    assert output == {"kind": None}


async def test_on_a_refused_schema_still_falls_back_and_that_answer_is_not_mapped() -> None:
    output, seen = await ask(refuse_strict=True, AI_STRICT_FLAT_NULLS="1")
    assert seen[1]["tools"][0]["input_schema"] == OVER
    assert output == {"kind": "", "note": ""}


async def test_on_a_schema_already_within_the_limits_is_sent_and_read_as_with_the_setting_off() -> None:
    off_output, off = await ask(refuse_strict=False, schema=SMALL)
    on_output, on = await ask(refuse_strict=False, schema=SMALL, AI_STRICT_FLAT_NULLS="1")
    assert on == off
    assert on_output == off_output == {"kind": "", "note": ""}
