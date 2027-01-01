"""`extraction.yaml` (decision 0049): the merge of its lists, its checks and the frozen `ExtractionRules`.

The slot names are a contract read by the pipeline. Nothing here goes into a prompt context.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

FILE = "extraction.yaml"
TERM_CLASSES = tuple(
    "drug dose_unit frequency investigation procedure result_unit result_flag action referral alert symptom "
    "diagnosis examination history treatment_decision safety_netting consent hospital_event conclusion "
    "follow_up".split()
)
NOT_A_FACT = ("administrative", "allergy_list", "past_medication_list", "furniture")
CONTEXT = {
    "polarity": ("negated",),
    "temporality": ("historical", "planned"),
    "attribution": ("relative", "third_party"),
    "action_status": ("requested", "done", "declined", "considered", "not_indicated"),
}
SLOTS = (
    "identity_fields",
    "mandatory_fields",
    "value_is_not_a_span",
    "span_shapes",
    "high_stakes",
    "action_kinds",
    "clause_splitters",
    "sweep",
    "context",
)

Words = tuple[str, ...]
Lists = Mapping[str, Words]


class _Fixed(dict[str, Any]):
    """A dict that refuses changes and can still be copied with its pack (a `MappingProxyType` cannot)."""

    def _refuse(self, *args: Any, **kwargs: Any) -> Any:
        raise TypeError("extraction rules cannot be changed")

    __setitem__ = __delitem__ = __ior__ = update = pop = popitem = clear = setdefault = _refuse

    def __reduce__(self) -> tuple[type[_Fixed], tuple[dict[str, Any]]]:
        return type(self), (dict(self),)


@dataclass(frozen=True)
class ExtractionRules:
    identity_fields: Lists  # kind -> the fields that make two facts the same record
    mandatory_fields: Lists  # kind -> the fields without which a fact is incomplete
    value_is_not_a_span: Words  # "kind.field"
    span_shapes: Mapping[str, str]  # "kind.field" -> has_number | date_like | words
    high_stakes: Mapping[str, float]  # kind -> sample rate
    action_kinds: Words
    clause_splitters: Words  # literal text
    sweep: Mapping[str, Lists]  # terms, kinds, not_a_fact; each class -> words or kinds
    context: Mapping[str, Lists]  # feature -> value -> cue words


def listed_twice(content: Any) -> list[str]:
    """Risk-list kinds one file names more than once: only a later layer may change a sample rate."""
    rows = content.get("high_stakes") if isinstance(content, dict) else None
    kinds = [row.get("kind") for row in rows or [] if isinstance(row, dict)]
    return sorted({str(kind) for kind in kinds if kinds.count(kind) > 1})


def merge(earlier: Any, later: Any) -> Any:
    """A later layer adds to the lists; a risk-list kind named again takes the later sample rate."""
    if isinstance(earlier, dict) and isinstance(later, dict):
        return {**earlier, **{k: merge(earlier[k], v) if k in earlier else v for k, v in later.items()}}
    if isinstance(earlier, list) and isinstance(later, list):
        rows = {(i["kind"] if isinstance(i, dict) else i): i for i in [*earlier, *later]}
        return list(rows.values())
    return later


def build(label: str, data: Mapping[str, Any], fact_kinds: list[dict[str, Any]]) -> tuple[ExtractionRules, list[str]]:
    """The rules, and every fault found as `<label>: extraction.yaml: <key>: <what is wrong>`."""
    fields = {k["key"]: dict(k.get("fields", {})) for k in fact_kinds}
    refs = {f"{kind}.{name}": type_ for kind, named in fields.items() for name, type_ in named.items()}
    faults: list[str] = []

    def fault(key: str, what: str) -> None:
        faults.append(f"{label}: {FILE}: {key}: {what}")

    def known_kinds(key: str, kinds: Any) -> None:
        for kind in kinds:
            if kind not in fields:
                fault(key, f"'{kind}' is not a fact kind")

    def filled(key: str, lists: Mapping[str, Any], names: Any) -> None:
        for name in names:
            if not lists.get(name):
                fault(f"{key}/{name}", "is missing or empty")

    for slot in SLOTS:
        if slot not in data:
            fault(slot, "is missing")

    for slot in ("identity_fields", "mandatory_fields"):
        by_kind = data.get(slot, {})
        known_kinds(slot, by_kind)
        for kind, named in fields.items():
            if kind not in by_kind:
                fault(slot, f"no entry for fact kind '{kind}'")
                continue
            for name in by_kind[kind]:
                if name not in named:
                    fault(slot, f"'{name}' is not a field of '{kind}'")
    for slot in ("value_is_not_a_span", "span_shapes"):
        for ref in data.get(slot, []):
            if ref not in refs:
                fault(slot, f"'{ref}' is not a field of a fact kind")
    for ref, shape in data.get("span_shapes", {}).items():
        if shape == "date_like" and refs.get(ref, "date") != "date":
            fault("span_shapes", f"'{ref}' is date_like but not a date field")
    known_kinds("high_stakes", [row["kind"] for row in data.get("high_stakes", [])])
    known_kinds("action_kinds", data.get("action_kinds", []))

    sweep = data.get("sweep", {})
    terms, kinds = sweep.get("terms", {}), sweep.get("kinds", {})
    filled("sweep/terms", terms, TERM_CLASSES)
    filled("sweep/not_a_fact", sweep.get("not_a_fact", {}), NOT_A_FACT)
    for name in terms:
        if name not in kinds:
            fault("sweep/kinds", f"class '{name}' of terms is missing")
    for name, named in kinds.items():
        if not named:
            fault(f"sweep/kinds/{name}", "is empty, so the class would look for nothing")
        known_kinds(f"sweep/kinds/{name}", named)
    for feature, values in CONTEXT.items():
        filled(f"context/{feature}", data.get("context", {}).get(feature, {}), values)

    def lists(mapping: Mapping[str, Any]) -> Lists:
        return _Fixed({k: tuple(v) for k, v in mapping.items()})

    def nested(mapping: Mapping[str, Any]) -> Mapping[str, Lists]:
        return _Fixed({k: lists(v) for k, v in mapping.items()})

    rules = ExtractionRules(
        identity_fields=lists(data.get("identity_fields", {})),
        mandatory_fields=lists(data.get("mandatory_fields", {})),
        value_is_not_a_span=tuple(data.get("value_is_not_a_span", [])),
        span_shapes=_Fixed(dict(data.get("span_shapes", {}))),
        high_stakes=_Fixed({r["kind"]: float(r["sample_rate"]) for r in data.get("high_stakes", [])}),
        action_kinds=tuple(data.get("action_kinds", [])),
        clause_splitters=tuple(data.get("clause_splitters", [])),
        sweep=nested(sweep),
        context=nested(data.get("context", {})),
    )
    return rules, faults
