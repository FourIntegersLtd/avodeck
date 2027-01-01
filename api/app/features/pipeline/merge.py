"""Merge, never replace (decision 0049 rule 4): several answers about one page become one.

Two facts are the same record when their kind and occurrence match and every identity field the pack names for
the kind is on both or neither, with equal values; where neither has one, their words must be equal. Values are
compared as provenance compares them (`atoms`) plus their signs, never corrected. So "same record" is a plain
key, and merging in steps gives what merging at once gives. Shared words never make two facts one. A merged
fact's `value` is still its earliest answer's: the caller, which has the page text, rebuilds it from `word_ids`.
Pure: no database, model call, clock or logging.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Protocol

from app.core.ai.provenance import atoms, without_ignorable
from app.features.pipeline.lane_types import FieldValue, PointedFact, UnresolvedRegion


class Rules(Protocol):
    """The slots of the pack's extraction rules that merging reads."""

    @property
    def identity_fields(self) -> Mapping[str, Sequence[str]]: ...

    @property
    def mandatory_fields(self) -> Mapping[str, Sequence[str]]: ...


@dataclass(frozen=True)
class MergedPage:
    facts: tuple[PointedFact, ...]
    possible_duplicates: tuple[tuple[int, int], ...] = ()


_ROLE = "clinician_role"
_PUNCTUATION = frozenset(".,:;()[]'\"")  # differs between two readings of one value without changing it


def _marks(value: str) -> str:
    """The signs `atoms` drops ("+ve" and "-ve", "1-2", an arrow): every dash is one sign."""
    text = unicodedata.normalize("NFKC", without_ignorable(value)).replace("\u2212", "-")
    marks = ("-" if unicodedata.category(c) == "Pd" else c for c in text if not (c.isalnum() or c.isspace()))
    return "".join(c for c in marks if c not in _PUNCTUATION).replace("<=", "≤").replace(">=", "≥")


def _normalised(value: str | bool) -> Hashable:
    return value if isinstance(value, bool) else (tuple(atoms(value)), _marks(value))


def _identity(fact: PointedFact, rules: Rules) -> dict[str, Hashable]:
    names = rules.identity_fields.get(fact.kind, ())
    return {n: _normalised(fact.fields[n].value) for n in names if n in fact.fields}


def _record(fact: PointedFact, rules: Rules) -> Hashable:
    identity = _identity(fact, rules)
    told_apart_by: Hashable = frozenset(identity.items()) if identity else frozenset(fact.word_ids)
    return fact.kind, fact.occurrence_id, told_apart_by


def _differ(first: Mapping[str, Hashable], second: Mapping[str, Hashable]) -> bool:
    return any(first[name] != second[name] for name in first.keys() & second.keys())


def _values(fact: PointedFact, name: str) -> tuple[FieldValue, ...]:
    """Every value a fact holds for a field, the earliest first."""
    if name in fact.conflicts:
        return fact.conflicts[name]
    return (fact.fields[name],) if name in fact.fields else ()


def _add(held: list[FieldValue], new: FieldValue) -> None:
    for i, old in enumerate(held):
        if _normalised(old.value) != _normalised(new.value):
            continue
        spans = dict.fromkeys((old.word_ids, *old.alternates, new.word_ids, *new.alternates))
        held[i] = replace(old, alternates=tuple(spans)[1:])
        return
    held.append(new)


def _roles(fact: PointedFact) -> tuple[FieldValue, ...]:
    """The roles a fact's answers gave. A role is not read from cited words, so it has none."""
    if _ROLE in fact.conflicts:
        return fact.conflicts[_ROLE]
    return (FieldValue(fact.clinician_role, ()),) if fact.clinician_role else ()


def _held(first: Sequence[FieldValue], later: Sequence[FieldValue]) -> tuple[FieldValue, ...]:
    held: list[FieldValue] = []
    for value in (*first, *later):
        _add(held, value)
    return tuple(held)


def _join(first: PointedFact, later: PointedFact, rules: Rules, word_order: Mapping[str, int]) -> PointedFact:
    """One record. The earlier answer's value and words stay together, as they were checked together."""
    held = {n: _held(_values(first, n), _values(later, n)) for n in dict.fromkeys((*first.fields, *later.fields))}
    fields = {name: values[0] for name, values in held.items()}
    roles = _held(_roles(first), _roles(later))
    missing = any(name not in fields for name in rules.mandatory_fields.get(first.kind, ()))
    return replace(
        first,
        fields=fields,
        conflicts={name: values for name, values in (*held.items(), (_ROLE, roles)) if len(values) > 1},
        incomplete=missing and (first.incomplete or later.incomplete),
        clinician_role=first.clinician_role or later.clinician_role,
        word_ids=tuple(sorted({*first.word_ids, *later.word_ids}, key=lambda w: word_order.get(w, len(word_order)))),
        answer_ids=tuple(dict.fromkeys((*first.answer_ids, *later.answer_ids))),
    )


def _possible_duplicates(facts: Sequence[PointedFact], rules: Rules) -> tuple[tuple[int, int], ...]:
    """Pairs that are not one record yet may be: in one occurrence, where no identity field says they are two; or
    in two occurrences, where the identity is the same and the words overlap."""
    identities = [_identity(f, rules) for f in facts]

    def possible(i: int, j: int) -> bool:
        first, second = facts[i], facts[j]
        if first.kind != second.kind:
            return False
        if first.occurrence_id == second.occurrence_id:
            return not _differ(identities[i], identities[j])
        return identities[i] == identities[j] and not set(first.word_ids).isdisjoint(second.word_ids)

    return tuple((i, j) for i in range(len(facts)) for j in range(i + 1, len(facts)) if possible(i, j))


def merge_page(answers: Sequence[Sequence[PointedFact]], rules: Rules, word_order: Mapping[str, int]) -> MergedPage:
    """The page's facts from its answers, oldest first, in reading order."""
    records: dict[Hashable, PointedFact] = {}
    for answer in answers:
        for fact in answer:
            key = _record(fact, rules)
            records[key] = _join(records[key], fact, rules, word_order) if key in records else fact
    facts = tuple(
        sorted(records.values(), key=lambda f: min((word_order[w] for w in f.word_ids), default=len(word_order)))
    )
    return MergedPage(facts, _possible_duplicates(facts, rules))


def continues(
    previous_page_facts: Sequence[PointedFact], page_facts: Sequence[PointedFact], heading_between: bool
) -> tuple[tuple[int, int], ...]:
    """Links, as (position on the previous page, position on this one), between records of one entry that a page
    break may have cut: same kind and entry anchor, no new heading, and no field that both hold differently.
    A link joins no text and merges nothing, and one record may be linked to several: each is only a candidate."""
    if heading_between:
        return ()
    held = [{n: _normalised(v.value) for n, v in f.fields.items()} for f in previous_page_facts]
    return tuple(
        (i, j)
        for i, before in enumerate(previous_page_facts)
        for j, after in enumerate(page_facts)
        if (before.kind, before.entry_anchor) == (after.kind, after.entry_anchor)
        and not _differ(held[i], {n: _normalised(v.value) for n, v in after.fields.items()})
    )


def regions(answers_regions: Sequence[Sequence[UnresolvedRegion]]) -> tuple[UnresolvedRegion, ...]:
    """The unresolved regions of all answers. A refusal (`no_fact`) stands only if every answer refused it."""
    refused = [{frozenset(r.word_ids) for r in answer if r.reason == "no_fact"} for answer in answers_regions]
    stands = set.intersection(*refused) if refused else set()
    kept: dict[tuple[frozenset[str], str], UnresolvedRegion] = {}
    for answer in answers_regions:
        for region in answer:
            if region.reason != "no_fact" or frozenset(region.word_ids) in stands:
                kept.setdefault((frozenset(region.word_ids), region.reason), region)
    return tuple(kept.values())


def same_record(first: PointedFact, later: PointedFact, rules: Rules) -> bool:
    """Whether `merge_page` would make the two one fact."""
    return _record(first, rules) == _record(later, rules)
