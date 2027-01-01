"""A task's output schema in the form the direct API accepts for strict tool use.

With `strict: true` the API itself only lets the model answer in the schema (an `enum` is a closed list, an
extra key cannot be written), instead of the kit finding out afterwards. Strict mode takes a subset of JSON
Schema (https://platform.claude.com/docs/en/build-with-claude/structured-outputs):

- every object has `additionalProperties: false` (and the examples always list `required`);
- not supported: `minLength`/`maxLength`, `minimum`/`maximum`/`multipleOf`, array constraints beyond `minItems`
  0 or 1 (so `maxItems`), recursive schemas; `if`/`then` is not listed as supported;
- supported: `enum`, `const`, `anyOf`, `allOf` (without `$ref`), `$ref` to local definitions, simple `pattern`s,
  the common string `format`s.

`strict_schema` returns a copy (the task's schema is never changed, and the kit still validates every answer
against it afterwards: that is the backstop for lengths and ranges) in which

- every object is closed and requires all its properties; a property that was optional also accepts `null`, so
  the model is not forced to invent a value (a map with a schema for its values keeps `additionalProperties` as
  it is: strict mode will refuse it and `LiveAnthropic` then sends the task's own schema). `from_strict` leaves
  such a `null` out of the answer again, unless the task's own schema takes it;
- the unsupported constraints are dropped;
- a conditional shape `allOf: [{if: {kind: {const: K}}, then: {properties: ...}}]` becomes an `anyOf` with one
  branch per condition, the condition's property narrowed to that value (plus one branch with the base shape
  for any other value, when the property has no `enum`). At the schema's root the conditions are dropped
  instead, as the root must stay an object; the kit's check afterwards covers them.

Anthropic also limits strict schemas (20 strict tools, 24 optional properties, 16 union-typed properties, grammar
size; only one tool is ever sent here). A schema over a limit is refused with a 400; `LiveAnthropic` then sends it
once without strict. Bedrock's Converse `toolSpec` has no strict flag, so Bedrock requests are not changed.

`flat_nulls` (cell setting `AI_STRICT_FLAT_NULLS`, off by default; used only for a schema over the limits) keeps
it under the union limit: a property that may be left out or null is instead required with one plain type, and the
empty string means "not given"; each such property carries a description saying so. No page's value is taken for
absence:

- text, dates and other strings: `""`. The page's own words are never empty, and an empty field was never stored;
- yes/no: a string from `"true"`, `"false"`, `""`;
- numbers: a string holding the number, or `""`;
- closed lists of text: `""` is added to the list.

- the text "null" (any case) is read as not given too, except in a closed list: the model can only write text
  there. "none" is a value, as a page can say it.

A property keeps its null union where `""` could mean something else or could not be written: a list that already
has `""`, a string with a `format` or `pattern`, an object, a list of items, a union of two types. `from_flat`
puts an answer back in the task's own shape: a property that was optional is left out again (also when it could
have been null: the two mean the same), a required nullable one is `null`, and types are the schema's own.
"""

from __future__ import annotations

import copy
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# Keywords strict mode refuses. `minItems` of 0 or 1 is kept (handled below).
_DROPPED = frozenset(
    {
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "maxItems",
        "uniqueItems",
        "minContains",
        "maxContains",
        "minProperties",
        "maxProperties",
    }
)
_MAPS = ("properties", "$defs", "definitions", "patternProperties")
_LISTS = ("anyOf", "allOf", "oneOf", "prefixItems")

# The published limits on the strict schemas of one request
# (https://platform.claude.com/docs/en/build-with-claude/structured-outputs, "Schema complexity limits").
# The grammar's size has a limit too, but no published number, so it cannot be counted here.
MAX_OPTIONAL_PARAMETERS = 24
MAX_UNION_PARAMETERS = 16  # parameters using `anyOf` or a list of types (a nullable type is one)


@dataclass(frozen=True)
class StrictCounts:
    union_parameters: int
    optional_parameters: int

    @property
    def within_limits(self) -> bool:
        return self.union_parameters <= MAX_UNION_PARAMETERS and self.optional_parameters <= MAX_OPTIONAL_PARAMETERS


def strict_limits(schema: Mapping[str, Any]) -> StrictCounts:
    """What `schema`, in the form it is sent, counts against the limits. Every node is counted, a list's item
    as much as a named property, so the count is never below the provider's."""
    union = int("anyOf" in schema or isinstance(schema.get("type"), list))
    optional = len(set(schema.get("properties", {})) - set(schema.get("required", [])))
    for child in _children(schema):
        counts = strict_limits(child)
        union += counts.union_parameters
        optional += counts.optional_parameters
    return StrictCounts(union, optional)


def _children(node: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The schema nodes directly under `node` (never an `enum`'s values or a property's name)."""
    found: list[Any] = []
    for key in _MAPS:
        if isinstance(node.get(key), dict):
            found.extend(node[key].values())
    for key in _LISTS:
        if isinstance(node.get(key), list):
            found.extend(node[key])
    found.extend([node.get("items"), node.get("additionalProperties")])
    return [child for child in found if isinstance(child, dict)]


# Where a property was changed so that it can say "not given": how to read it back. Never sent. `drop`: it was
# optional, so "not given" leaves it out (else it is `null`). `type`: what it was before it became text; None when
# it has a null union. `open`: it was not a closed list, so "null" written as text can only mean not given.
_FLAT = "x-flat"
# Sent with each flattened property: nothing else says what "" means, and prompts say "leave it null".
_ABSENT = "An empty string means the page does not give it."


def strict_schema(schema: Mapping[str, Any], *, flat_nulls: bool = False) -> dict[str, Any]:
    """`schema` in strict-mode form; see the module note. The given schema is not changed."""
    made: dict[str, Any] = _unmarked(_schema(copy.deepcopy(dict(schema)), root=True, flat=flat_nulls))
    return made


def from_strict(answer: Any, schema: Mapping[str, Any]) -> Any:
    """An `answer` to `strict_schema(schema)` in `schema`'s own shape: a `null` written for an optional property
    that does not take one is left out. Anything else is passed on as it is; the given answer is not changed."""
    marked = _schema(copy.deepcopy(dict(schema)), root=True)
    return _restore(answer, marked, marked)


def from_flat(answer: Any, schema: Mapping[str, Any]) -> Any:
    """An `answer` to `strict_schema(schema, flat_nulls=True)` in `schema`'s own shape. An answer that does not fit
    is passed on as it is, for the check against `schema` to refuse. The given answer is not changed."""
    marked = _schema(copy.deepcopy(dict(schema)), root=True, flat=True)
    return _restore(answer, marked, marked)


def _restore(value: Any, node: Mapping[str, Any], root: Mapping[str, Any]) -> Any:
    if "$ref" in node:  # local definitions only (`#/$defs/name`), as strict mode requires
        _, where, name = str(node["$ref"]).split("/")
        node = root[where][name]
    if "anyOf" in node:
        branch = next((b for b in node["anyOf"] if b.get("type") != "null" and _fits(value, b)), None)
        return value if branch is None else _restore(value, branch, root)
    if isinstance(value, list) and isinstance(node.get("items"), dict):
        return [_restore(item, node["items"], root) for item in value]
    if not isinstance(value, dict):
        return value
    out: dict[str, Any] = {}
    for name, given in value.items():
        sub = node.get("properties", {}).get(name)
        mark = sub.get(_FLAT) if sub is not None else None
        if mark is not None and (given is None or _written_absent(given, mark)):
            if not mark["drop"]:
                out[name] = None
        elif sub is None:
            out[name] = given
        elif mark is not None and isinstance(given, str):
            out[name] = _typed(given, mark["type"])
        else:
            out[name] = _restore(given, sub, root)
    return out


def _written_absent(given: Any, mark: Mapping[str, Any]) -> bool:
    """Whether the text written for a flattened property means "not given". "none" is not one: a page can say it."""
    if mark["type"] is None or not isinstance(given, str):
        return False
    return given == "" or (mark["open"] and given.strip().lower() == "null")


def _fits(value: Any, branch: Mapping[str, Any]) -> bool:
    """Whether `value` belongs to this branch: every property the branch narrows to one value has that value."""
    if not isinstance(value, dict):
        return True
    return all(
        value.get(name) == sub["enum"][0]
        for name, sub in branch.get("properties", {}).items()
        if len(sub.get("enum", ())) == 1
    )


def _typed(text: str, kind: str | None) -> Any:
    """The text written for a yes/no or a number, as that type; anything else unchanged."""
    if kind == "boolean":
        return {"true": True, "false": False}.get(text, text)
    if kind in ("integer", "number"):
        try:
            number = json.loads(text)
        except (ValueError, RecursionError):
            return text
        wanted = (int,) if kind == "integer" else (int, float)
        if type(number) in wanted and math.isfinite(number):
            return number
    return text


def _flat(node: dict[str, Any]) -> tuple[dict[str, Any], str] | None:
    """`node` as one plain type that can also say "not given" with `""`, and what it was; None when it cannot."""
    if "anyOf" in node or "const" in node or "format" in node or "pattern" in node:
        return None
    declared = node.get("type")
    listed = [declared] if isinstance(declared, str) else list(declared or [])
    kinds = [kind for kind in listed if kind != "null"]
    values = [value for value in node.get("enum", []) if value is not None]
    if "enum" in node and (not all(isinstance(value, str) for value in values) or "" in values):
        return None
    if not listed and "enum" in node:
        return {**node, "enum": [*values, ""]}, "string"
    if len(kinds) != 1:
        return None
    kind = kinds[0]
    if kind == "string":
        return {**node, "type": "string", **({"enum": [*values, ""]} if "enum" in node else {})}, kind
    if "enum" in node:
        return None
    if kind == "boolean":
        return {**node, "type": "string", "enum": ["true", "false", ""]}, kind
    if kind in ("integer", "number"):
        return {**node, "type": "string"}, kind
    return None


def _takes_null(node: Mapping[str, Any]) -> bool:
    kind = node.get("type")
    return isinstance(kind, list) and "null" in kind


def _accepts_null(node: Mapping[str, Any]) -> bool:
    """Whether the task's own schema takes `null` here. A `$ref` counts as not: left out means the same."""
    if "$ref" in node or ("enum" in node and None not in node["enum"]) or node.get("const") is not None:
        return False
    if "anyOf" in node:
        return any(isinstance(branch, dict) and _accepts_null(branch) for branch in node["anyOf"])
    return "type" not in node or node["type"] == "null" or _takes_null(node)


def _unmarked(node: Any) -> Any:
    if isinstance(node, dict):
        return {key: _unmarked(value) for key, value in node.items() if key != _FLAT}
    if isinstance(node, list):
        return [_unmarked(value) for value in node]
    return node


def _schema(node: dict[str, Any], root: bool = False, flat: bool = False) -> dict[str, Any]:
    node = _split_conditions(node, root)
    for key in _DROPPED:
        node.pop(key, None)
    if node.get("minItems", 0) > 1:
        del node["minItems"]
    for key in _MAPS:
        if isinstance(node.get(key), dict):
            node[key] = {name: _schema(sub, flat=flat) for name, sub in node[key].items() if isinstance(sub, dict)}
    for key in _LISTS:
        if isinstance(node.get(key), list):
            node[key] = [_schema(sub, flat=flat) if isinstance(sub, dict) else sub for sub in node[key]]
    if isinstance(node.get("items"), dict):
        node["items"] = _schema(node["items"], flat=flat)
    if node.get("type") == "object" or "properties" in node:
        if not isinstance(node.get("additionalProperties"), dict):
            node["additionalProperties"] = False
        properties = node.get("properties", {})
        optional = set(properties) - set(node.get("required", []))
        for name, value in properties.items():
            if not isinstance(value, dict) or not (name in optional or (flat and _takes_null(value))):
                continue
            made = _flat(value) if flat else None
            if made is not None:
                said = " ".join(filter(None, [value.get("description"), _ABSENT]))
                mark = {"drop": name in optional, "type": made[1], "open": "enum" not in value}
                properties[name] = {**made[0], "description": said, _FLAT: mark}
            elif name in optional:
                added = flat or not _accepts_null(value)
                properties[name] = _nullable(value)
                if added:
                    properties[name][_FLAT] = {"drop": True, "type": None}
        node["required"] = list(properties)
    return node


def _nullable(node: dict[str, Any]) -> dict[str, Any]:
    """`node` also accepting `null`."""
    kind = node.get("type")
    if "anyOf" in node:
        if not any(isinstance(b, dict) and b.get("type") == "null" for b in node["anyOf"]):
            node["anyOf"] = [*node["anyOf"], {"type": "null"}]
        return node
    if isinstance(kind, str) and "const" not in node:
        node["type"] = [kind, "null"] if kind != "null" else kind
    elif isinstance(kind, list) and "const" not in node:
        if "null" not in kind:
            node["type"] = [*kind, "null"]
    else:
        return {"anyOf": [node, {"type": "null"}]}
    if "enum" in node and None not in node["enum"]:
        node["enum"] = [*node["enum"], None]
    return node


def _condition(entry: Any) -> tuple[str, Any] | None:
    """(property, value) for an `{if: {properties: {p: {const: v}}}, then: {...}}` entry, else None."""
    if not isinstance(entry, dict) or "if" not in entry or not isinstance(entry.get("then"), dict):
        return None
    if set(entry) - {"if", "then"}:
        return None
    props = entry["if"].get("properties") if isinstance(entry["if"], dict) else None
    if not isinstance(props, dict) or len(props) != 1:
        return None
    [(name, test)] = props.items()
    if not isinstance(test, dict) or set(test) != {"const"}:
        return None
    return name, test["const"]


def _split_conditions(node: dict[str, Any], root: bool = False) -> dict[str, Any]:
    """An object carrying `allOf` if/then entries on one property becomes an `anyOf` of one branch per value.
    At the root the entries are dropped instead (the root must stay an object; the kit's check covers them)."""
    entries = node.get("allOf")
    if not isinstance(entries, list):
        return node
    conditions = [(entry, _condition(entry)) for entry in entries]
    found = [(entry, cond) for entry, cond in conditions if cond is not None]
    if not found or len({cond[0] for _, cond in found if cond}) != 1:
        return node
    name = found[0][1][0] if found[0][1] else ""
    base = {key: value for key, value in node.items() if key != "allOf"}
    rest = [entry for entry, cond in conditions if cond is None]
    if root:
        return {**base, **({"allOf": rest} if rest else {})}
    branches: list[dict[str, Any]] = []
    covered: list[Any] = []
    for entry, cond in found:
        assert cond is not None
        value = cond[1]
        covered.append(value)
        branch = copy.deepcopy(base)
        props = branch.setdefault("properties", {})
        props[name] = {"enum": [value]}
        for other, sub in entry["then"].get("properties", {}).items():
            props[other] = {**props.get(other, {}), **sub}
        branches.append(branch)
    declared = base.get("properties", {}).get(name, {})
    left = [value for value in declared.get("enum", []) if value not in covered]
    if left or "enum" not in declared:  # other values keep the shape they had
        branch = copy.deepcopy(base)
        if left:
            branch.setdefault("properties", {})[name] = {"enum": left}
        branches.append(branch)
    return {"anyOf": branches, **({"allOf": rest} if rest else {})}
