"""Merge, never replace (decision 0049 rule 4): several answers about one page become one.

Two facts are the same record when their kind and occurrence match and every identity field the pack names for
the kind is on both or neither, with equal values; where neither has one, their words must be equal. Values are
compared as provenance compares them (`atoms`) plus their signs, never corrected. So "same record" is a plain
key. Shared words never make two sound facts one.

A faulted record (incomplete, or a field refused) gives way to the one sound record of its kind and occurrence
that cites all its words, unless the two show they differ (`_takes`), its words are only ones others share, or
faulted records bound for that one disagree. When in doubt both stay. Merging in steps gives what merging at once
gives, except that a faulted record already gone does not come back. A merged
fact's `value` is still its earliest answer's: the caller, which has the page text, rebuilds it from `word_ids`.
Pure: no database, model call, clock or logging.
"""

from __future__ import annotations

import datetime as dt
import unicodedata
from collections.abc import Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import combinations
from typing import NamedTuple, Protocol

from app.core.ai.provenance import atoms, without_ignorable
from app.core.packs import MergedPack
from app.features.pipeline import dates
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


DateOf = Callable[[str, str, str], "_Dated | None"]
"""(kind, field, value) to the one date a date field's value gives with its other words, or None to compare the
value as text."""

_ROLE = "clinician_role"
_PUNCTUATION = frozenset(".,:;()[]'\"")  # differs between two readings of one value without changing it


def _marks(value: str) -> str:
    """The signs `atoms` drops ("+ve" and "-ve", "1-2", an arrow): every dash is one sign."""
    text = unicodedata.normalize("NFKC", without_ignorable(value)).replace("\u2212", "-")
    marks = ("-" if unicodedata.category(c) == "Pd" else c for c in text if not (c.isalnum() or c.isspace()))
    return "".join(c for c in marks if c not in _PUNCTUATION).replace("<=", "≤").replace(">=", "≥")


class _Dated(NamedTuple):
    day: dt.date
    rest: Hashable  # the words beside the date: "am" and "pm" are two readings


def as_text(kind: str, name: str, value: str) -> _Dated | None:
    return None


def date_reader(pack: MergedPack) -> DateOf:
    """Reads the pack's date fields. A value is a date only when it holds exactly one, in full and unambiguous. Every
    other word stays part of it: packs list no date labels, so none is passed over."""
    fields = {(k["key"], n) for k in pack.fact_kinds() for n, t in k.get("fields", {}).items() if t == "date"}

    def read(kind: str, name: str, value: str) -> _Dated | None:
        if (kind, name) not in fields:
            return None
        words = [(str(i), text) for i, text in enumerate(value.split())]
        found = dates.find(words, pack)
        if len(found) != 1 or found[0].ambiguous:
            return None
        rest = " ".join(text for i, text in words if i not in found[0].word_ids)
        return _Dated(found[0].value, (tuple(atoms(rest)), _marks(rest)))

    return read


def _normalised(kind: str, name: str, value: str | bool, date_of: DateOf) -> Hashable:
    if isinstance(value, bool):
        return value
    return date_of(kind, name, value) or (tuple(atoms(value)), _marks(value))


def _identity(fact: PointedFact, rules: Rules, date_of: DateOf) -> dict[str, Hashable]:
    names = rules.identity_fields.get(fact.kind, ())
    return {n: _normalised(fact.kind, n, fact.fields[n].value, date_of) for n in names if n in fact.fields}


def _record(fact: PointedFact, rules: Rules, date_of: DateOf) -> Hashable:
    identity = _identity(fact, rules, date_of)
    told_apart_by: Hashable = frozenset(identity.items()) if identity else frozenset(fact.word_ids)
    return fact.kind, fact.occurrence_id, told_apart_by


def _held_by(fact: PointedFact, date_of: DateOf) -> dict[str, Hashable]:
    return {n: _normalised(fact.kind, n, v.value, date_of) for n, v in fact.fields.items()}


def _differ(first: Mapping[str, Hashable], second: Mapping[str, Hashable]) -> bool:
    return any(first[name] != second[name] for name in first.keys() & second.keys())


def _values(fact: PointedFact, name: str) -> tuple[FieldValue, ...]:
    """Every value a fact holds for a field, the earliest first."""
    if name in fact.conflicts:
        return fact.conflicts[name]
    return (fact.fields[name],) if name in fact.fields else ()


def _add(held: list[FieldValue], new: FieldValue, kind: str, name: str, date_of: DateOf) -> None:
    for i, old in enumerate(held):
        if _normalised(kind, name, old.value, date_of) != _normalised(kind, name, new.value, date_of):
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


def _held(
    first: Sequence[FieldValue], later: Sequence[FieldValue], kind: str, name: str, date_of: DateOf
) -> tuple[FieldValue, ...]:
    held: list[FieldValue] = []
    for value in (*first, *later):
        _add(held, value, kind, name, date_of)
    return tuple(held)


def _join(
    first: PointedFact, later: PointedFact, rules: Rules, word_order: Mapping[str, int], date_of: DateOf
) -> PointedFact:
    """One record. The earlier answer's value and words stay together, as they were checked together."""
    names = dict.fromkeys((*first.fields, *later.fields))
    held = {n: _held(_values(first, n), _values(later, n), first.kind, n, date_of) for n in names}
    fields = {name: values[0] for name, values in held.items()}
    roles = _held(_roles(first), _roles(later), first.kind, _ROLE, date_of)
    missing = any(name not in fields for name in rules.mandatory_fields.get(first.kind, ()))
    return replace(
        first,
        fields=fields,
        conflicts={name: values for name, values in (*held.items(), (_ROLE, roles)) if len(values) > 1},
        incomplete=missing and (first.incomplete or later.incomplete),
        field_refused=first.field_refused and later.field_refused,
        clinician_role=first.clinician_role or later.clinician_role,
        word_ids=tuple(sorted({*first.word_ids, *later.word_ids}, key=lambda w: word_order.get(w, len(word_order)))),
        answer_ids=tuple(dict.fromkeys((*first.answer_ids, *later.answer_ids))),
    )


def _faulted(fact: PointedFact) -> bool:
    return fact.incomplete or fact.field_refused


def _told_apart(
    kind: str, name: str, poor: FieldValue, sound: FieldValue, date_of: DateOf, *, names: bool, complete: bool
) -> bool:
    """Whether a field both give shows two things: two dates; two yes-or-no answers; words of which neither holds the
    other; one set of words read two ways; or, for a field that `names` the record, another value in only some of the
    sound one's words, as one of two values run together has, or in more of them from a `complete` reading, which may
    be the right one."""
    first, second = (_normalised(kind, name, f.value, date_of) for f in (poor, sound))
    if isinstance(poor.value, bool) or isinstance(sound.value, bool):
        return first != second
    if isinstance(first, _Dated) and isinstance(second, _Dated) and (first == second or first.day != second.day):
        return first != second
    mine, theirs = set(poor.word_ids), set(sound.word_ids)
    if names and first != second and (mine < theirs or (theirs < mine and complete)):
        return True
    return not (mine <= theirs or theirs <= mine) or (mine == theirs and first != second)


def _two_roles(first: PointedFact, second: PointedFact) -> bool:
    return bool(first.clinician_role and second.clinician_role) and first.clinician_role != second.clinician_role


def _takes(sound: PointedFact, poor: PointedFact, rules: Rules, date_of: DateOf) -> bool:
    return (
        (sound.kind, sound.occurrence_id) == (poor.kind, poor.occurrence_id)
        and set(poor.word_ids) <= set(sound.word_ids)
        and not _two_roles(poor, sound)
        and not any(
            _told_apart(
                poor.kind,
                n,
                poor.fields[n],
                sound.fields[n],
                date_of,
                names=n in rules.identity_fields.get(poor.kind, ()),
                complete=not poor.incomplete,
            )
            for n in poor.fields.keys() & sound.fields.keys()
        )
    )


def _clash(first: PointedFact, second: PointedFact, date_of: DateOf) -> bool:
    """Whether two faulted readings give one field two ways, however their words sit."""
    return _two_roles(first, second) or _differ(_held_by(first, date_of), _held_by(second, date_of))


def _only_shared_words(i: int, facts: Sequence[PointedFact]) -> bool:
    """Whether each word the fact cites is cited by two or more others of its kind, as a heading's words are."""
    others = [set(f.word_ids) for j, f in enumerate(facts) if j != i and f.kind == facts[i].kind]
    return all(sum(w in cited for cited in others) > 1 for w in facts[i].word_ids)


def _give_way(
    facts: Sequence[PointedFact], rules: Rules, word_order: Mapping[str, int], date_of: DateOf
) -> tuple[PointedFact, ...]:
    """Folds each faulted record into the one sound record of its occurrence that takes it. It brings its answer IDs
    and any field the sound one lacks whose words no field of the sound one shows. Where two faulted records that
    would fold into one disagree, all stay."""
    sound = [i for i, f in enumerate(facts) if not _faulted(f)]
    folding: dict[int, list[int]] = {}  # the sound record's position: the faulted ones it would take
    for i, poor in enumerate(facts):
        # a conflict is the expert's to settle
        if not _faulted(poor) or poor.conflicts or _only_shared_words(i, facts):
            continue
        takers = [j for j in sound if _takes(facts[j], poor, rules, date_of)]
        if len(takers) == 1:
            folding.setdefault(takers[0], []).append(i)
    kept = dict(enumerate(facts))
    for at, poor_ones in folding.items():
        if any(_clash(facts[i], facts[j], date_of) for i, j in combinations(poor_ones, 2)):
            continue
        for i in poor_ones:
            host, poor = kept[at], facts[i]
            if not _takes(host, poor, rules, date_of):  # against the record as joined so far
                continue
            shown = {w for f in host.fields.values() for w in f.word_ids}
            brought = {n: f for n, f in poor.fields.items() if n not in host.fields and shown.isdisjoint(f.word_ids)}
            joined = _join(host, replace(poor, fields=brought), rules, word_order, date_of)
            kept[at] = replace(joined, incomplete=facts[at].incomplete)
            del kept[i]
    return tuple(kept.values())


def _possible_duplicates(facts: Sequence[PointedFact], rules: Rules, date_of: DateOf) -> tuple[tuple[int, int], ...]:
    """Pairs that are not one record yet may be: in one occurrence, where no identity field says they are two; or
    in two occurrences, where the identity is the same and the words overlap."""
    identities = [_identity(f, rules, date_of) for f in facts]

    def possible(i: int, j: int) -> bool:
        first, second = facts[i], facts[j]
        if first.kind != second.kind:
            return False
        if first.occurrence_id == second.occurrence_id:
            return not _differ(identities[i], identities[j])
        return identities[i] == identities[j] and not set(first.word_ids).isdisjoint(second.word_ids)

    return tuple((i, j) for i in range(len(facts)) for j in range(i + 1, len(facts)) if possible(i, j))


def merge_page(
    answers: Sequence[Sequence[PointedFact]], rules: Rules, word_order: Mapping[str, int], date_of: DateOf = as_text
) -> MergedPage:
    """The page's facts from its answers, oldest first, in reading order."""
    records: dict[Hashable, PointedFact] = {}
    for answer in answers:
        for fact in answer:
            key = _record(fact, rules, date_of)
            records[key] = _join(records[key], fact, rules, word_order, date_of) if key in records else fact
    ordered = sorted(records.values(), key=lambda f: min((word_order[w] for w in f.word_ids), default=len(word_order)))
    facts = _give_way(ordered, rules, word_order, date_of)
    return MergedPage(facts, _possible_duplicates(facts, rules, date_of))


def continues(
    previous_page_facts: Sequence[PointedFact],
    page_facts: Sequence[PointedFact],
    heading_between: bool,
    date_of: DateOf = as_text,
) -> tuple[tuple[int, int], ...]:
    """Links, as (position on the previous page, position on this one), between records of one entry that a page
    break may have cut: same kind and entry anchor, no new heading, and no field that both hold differently.
    A link joins no text and merges nothing, and one record may be linked to several: each is only a candidate."""
    if heading_between:
        return ()

    held = [_held_by(f, date_of) for f in previous_page_facts]
    return tuple(
        (i, j)
        for i, before in enumerate(previous_page_facts)
        for j, after in enumerate(page_facts)
        if (before.kind, before.entry_anchor) == (after.kind, after.entry_anchor)
        and not _differ(held[i], _held_by(after, date_of))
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


def same_record(first: PointedFact, later: PointedFact, rules: Rules, date_of: DateOf = as_text) -> bool:
    """Whether the two are one record by their identity. A faulted reading giving way is not asked here."""
    return _record(first, rules, date_of) == _record(later, rules, date_of)
