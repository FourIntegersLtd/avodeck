"""Merge, never replace (decision 0049 rule 4): several answers about one page become one.

Two facts are the same record when their kind and occurrence match and every identity field the pack names for
the kind is on both or neither, with equal values. Values are compared as provenance compares them (`atoms`),
never corrected. So "same record" is a plain key, and merging in steps gives what merging at once gives. Facts
are compared by occurrence and identity alone: shared words never make two facts one. Pure: no database, model
call, clock or logging.
"""

from __future__ import annotations

from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Protocol

from app.core.ai.provenance import atoms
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


def _same_value(value: str | bool) -> Hashable:
    if isinstance(value, bool):
        return value
    # A mark with no letters or numbers (an arrow) has no atoms, and is compared as it stands.
    return tuple(atoms(value)) or value.strip().casefold()


def _identity(fact: PointedFact, rules: Rules) -> dict[str, Hashable]:
    names = rules.identity_fields.get(fact.kind, ())
    return {n: _same_value(fact.fields[n].value) for n in names if n in fact.fields}


def _record(fact: PointedFact, rules: Rules) -> Hashable:
    identity = _identity(fact, rules)
    told_apart_by: Hashable = frozenset(identity.items()) if identity else frozenset(fact.word_ids)
    return fact.kind, fact.occurrence_id, bool(identity), told_apart_by


def _differ(first: Mapping[str, Hashable], second: Mapping[str, Hashable]) -> bool:
    return any(first[name] != second[name] for name in first.keys() & second.keys())


def _values(fact: PointedFact, name: str) -> tuple[FieldValue, ...]:
    """Every value a fact holds for a field, the earliest first."""
    if name in fact.conflicts:
        return fact.conflicts[name]
    return (fact.fields[name],) if name in fact.fields else ()


def _add(held: list[FieldValue], new: FieldValue) -> None:
    for i, old in enumerate(held):
        if _same_value(old.value) != _same_value(new.value):
            continue
        spans = dict.fromkeys((old.word_ids, *old.alternates, new.word_ids, *new.alternates))
        held[i] = replace(old, alternates=tuple(spans)[1:])
        return
    held.append(new)


def _join(first: PointedFact, later: PointedFact, rules: Rules) -> PointedFact:
    """One record. The earlier answer's value and words stay together, as they were checked together."""
    fields: dict[str, FieldValue] = {}
    conflicts: dict[str, tuple[FieldValue, ...]] = {}
    for name in dict.fromkeys((*first.fields, *later.fields)):
        held: list[FieldValue] = []
        for value in (*_values(first, name), *_values(later, name)):
            _add(held, value)
        fields[name] = held[0]
        if len(held) > 1:
            conflicts[name] = tuple(held)
    mandatory = rules.mandatory_fields.get(first.kind, ())
    if any(name not in fields for name in mandatory):
        incomplete = first.incomplete or later.incomplete
    else:  # it stays only where neither answer brought the other a mandatory field
        supplied = any((name in first.fields) != (name in later.fields) for name in mandatory)
        incomplete = first.incomplete and later.incomplete and not supplied
    return replace(
        first,
        fields=fields,
        conflicts=conflicts,
        incomplete=incomplete,
        clinician_role=first.clinician_role or later.clinician_role,
        answer_ids=tuple(dict.fromkeys((*first.answer_ids, *later.answer_ids))),
    )


def _possible_duplicates(facts: Sequence[PointedFact], rules: Rules) -> tuple[tuple[int, int], ...]:
    """Pairs in one occurrence that are not one record, yet no identity field says they are two."""
    identities = [_identity(f, rules) for f in facts]
    return tuple(
        (i, j)
        for i, first in enumerate(facts)
        for j in range(i + 1, len(facts))
        if (first.kind, first.occurrence_id) == (facts[j].kind, facts[j].occurrence_id)
        and not _differ(identities[i], identities[j])
    )


def merge_page(answers: Sequence[Sequence[PointedFact]], rules: Rules, word_order: Mapping[str, int]) -> MergedPage:
    """The page's facts from its answers, oldest first, in reading order."""
    records: dict[Hashable, PointedFact] = {}
    for answer in answers:
        for fact in answer:
            key = _record(fact, rules)
            records[key] = _join(records[key], fact, rules) if key in records else fact
    facts = tuple(
        sorted(records.values(), key=lambda f: min((word_order[w] for w in f.word_ids), default=len(word_order)))
    )
    return MergedPage(facts, _possible_duplicates(facts, rules))


def continues(
    previous_page_facts: Sequence[PointedFact], page_facts: Sequence[PointedFact], heading_between: bool
) -> tuple[tuple[int, int], ...]:
    """Links, as (position on the previous page, position on this one), between records of one entry that a page
    break may have cut: same kind and entry anchor, no new heading, and no field that both hold differently.
    A link joins no text and merges nothing."""
    if heading_between:
        return ()
    held = [{n: _same_value(v.value) for n, v in f.fields.items()} for f in previous_page_facts]
    return tuple(
        (i, j)
        for i, before in enumerate(previous_page_facts)
        for j, after in enumerate(page_facts)
        if (before.kind, before.entry_anchor) == (after.kind, after.entry_anchor)
        and not _differ(held[i], {n: _same_value(v.value) for n, v in after.fields.items()})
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
