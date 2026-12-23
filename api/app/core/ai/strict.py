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
  it is: strict mode will refuse it and `LiveAnthropic` then sends the task's own schema);
- the unsupported constraints are dropped;
- a conditional shape `allOf: [{if: {kind: {const: K}}, then: {properties: ...}}]` becomes an `anyOf` with one
  branch per condition, the condition's property narrowed to that value (plus one branch with the base shape
  for any other value, when the property has no `enum`). At the schema's root the conditions are dropped
  instead, as the root must stay an object; the kit's check afterwards covers them.

Anthropic also limits strict schemas (20 strict tools, 24 optional properties, 16 union-typed properties, grammar
size). A schema over a limit is refused with a 400; `LiveAnthropic` then sends it once without strict.
Bedrock's Converse `toolSpec` has no strict flag, so Bedrock requests are not changed.
"""

from __future__ import annotations

import copy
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
MAX_STRICT_TOOLS = 20
MAX_OPTIONAL_PARAMETERS = 24
MAX_UNION_PARAMETERS = 16  # parameters using `anyOf` or a list of types (a nullable type is one)


@dataclass(frozen=True)
class StrictCounts:
    union_parameters: int
    optional_parameters: int

    @property
    def within_limits(self) -> bool:
        return (
            self.union_parameters <= MAX_UNION_PARAMETERS and self.optional_parameters <= MAX_OPTIONAL_PARAMETERS
        )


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


def strict_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    """`schema` in strict-mode form; see the module note. The given schema is not changed."""
    return _schema(copy.deepcopy(dict(schema)), root=True)


def _schema(node: dict[str, Any], root: bool = False) -> dict[str, Any]:
    node = _split_conditions(node, root)
    for key in _DROPPED:
        node.pop(key, None)
    if node.get("minItems", 0) > 1:
        del node["minItems"]
    for key in _MAPS:
        if isinstance(node.get(key), dict):
            node[key] = {name: _schema(sub) for name, sub in node[key].items() if isinstance(sub, dict)}
    for key in _LISTS:
        if isinstance(node.get(key), list):
            node[key] = [_schema(sub) if isinstance(sub, dict) else sub for sub in node[key]]
    if isinstance(node.get("items"), dict):
        node["items"] = _schema(node["items"])
    if node.get("type") == "object" or "properties" in node:
        if not isinstance(node.get("additionalProperties"), dict):
            node["additionalProperties"] = False
        properties = node.get("properties", {})
        optional = set(properties) - set(node.get("required", []))
        for name in optional:
            if isinstance(properties[name], dict):
                properties[name] = _nullable(properties[name])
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
