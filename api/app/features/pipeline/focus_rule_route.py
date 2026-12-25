"""The rules search of focused review (decision 0048): results, medicines and appointments a rule of the pack names.

It reads the facts already extracted from an entry. A result is compared only with the range printed beside it on the
page; no range, unit or number is written here, and what cannot be compared is raised: doubt includes. When no fact
of the kind a rule reads was extracted, the entry's own words are searched for the names in the rule, and for its
outcome words too if nothing at all was extracted. The pack's rules are in `core/focus_rules.py` (rule 11).
Pure: no database and no model. A raise holds word ids and the rule's reason key, never a value.
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from app.core.focus_rules import AppointmentRule, DrugRule, Outcome, ResultFields, ResultRule, RuleFacts
from app.features.pipeline.focus import Entry, EntryFact, Raise
from app.features.pipeline.focus_words import Text, Word, phrase_of

NO_RULES = "the pack has no rules for the topic"

Cited = tuple[str, ...]  # word ids


@dataclass(frozen=True)
class RuleSearch:
    facts: RuleFacts  # which facts and fields hold what
    results: tuple[ResultRule, ...] = ()
    drugs: tuple[DrugRule, ...] = ()
    appointments: tuple[AppointmentRule, ...] = ()

    @classmethod
    def from_pack(cls, pack: Any, topics: Collection[str]) -> RuleSearch | None:
        """None when the pack has no rule for these topics: there is nothing to look for."""
        rules = [pack.focus_topic_rules(t["key"]) for t in pack.focus_topics() if t["key"] in topics]
        search = cls(
            facts=pack.focus_rule_facts(),
            results=tuple(r for topic in rules for r in topic.result_rules),
            drugs=tuple(r for topic in rules for r in topic.drug_rules),
            appointments=tuple(r for topic in rules for r in topic.appointment_rules),
        )
        return search if search.results or search.drugs or search.appointments else None

    def raises(self, entry: Entry) -> tuple[Raise, ...]:
        """One raise for each fact or place that answers a rule. Two rules with one reason give it once."""
        text = Text(entry.words)
        found = [
            Raise("rules", reason_key=reason, word_ids=cited)
            for reason, places in (
                *((r.reason, self._result(r, entry, text)) for r in self.results),
                *((r.reason, self._drug(r, entry, text)) for r in self.drugs),
                *((r.reason, self._appointment(r, entry, text)) for r in self.appointments),
            )
            for cited in places
        ]
        return tuple(dict.fromkeys(found))

    def _result(self, rule: ResultRule, entry: Entry, text: Text) -> Iterable[Cited]:
        fields = self.facts.results
        read = _naming(entry, fields.fact_kind, (fields.test,)) if fields else []
        if fields is None or not read:
            return _places(text, rule.tests if entry.facts else (*rule.tests, *rule.words))
        return (_cited(f, entry) for f in read if _says(f, (fields.test,), rule.tests) and _answers(rule, f, fields))

    def _drug(self, rule: DrugRule, entry: Entry, text: Text) -> Iterable[Cited]:
        fields = self.facts.drugs
        read = _naming(entry, fields.fact_kind, (fields.name,)) if fields else []
        if fields is None or not read:
            return _places(text, rule.names)
        return (_cited(f, entry) for f in read if _says(f, (fields.name,), rule.names))

    def _appointment(self, rule: AppointmentRule, entry: Entry, text: Text) -> Iterable[Cited]:
        read = [
            (fact, named.fields)
            for named in self.facts.appointments
            if named.fact_kind in rule.fact_kinds
            for fact in _naming(entry, named.fact_kind, named.fields)
        ]
        if not read:
            return _places(text, rule.words)
        return (_cited(fact, entry) for fact, fields in read if _says(fact, fields, rule.words))


# Facts and words -----------------------------------------------------------------------------------------


def _field(fact: EntryFact, name: str | None) -> str:
    value = fact.fields.get(name) if name else None
    return "" if value is None else str(value).strip()


def _naming(entry: Entry, kind: str, fields: Sequence[str]) -> list[EntryFact]:
    """The facts of `kind` that say what they are of. One that does not is no answer, so the words are searched."""
    return [f for f in entry.facts if f.kind == kind and any(_field(f, name) for name in fields)]


def _says(fact: EntryFact, fields: Sequence[str | None], phrases: Iterable[str]) -> bool:
    texts = [Text([Word("", _field(fact, name))]) for name in fields]
    return any(True for phrase in phrases for text in texts for _ in _found(text, phrase))


def _found(text: Text, phrase: str) -> Iterator[tuple[tuple[int, int], ...]]:
    wanted = phrase_of(phrase)
    yield from text.exactly(wanted)
    yield from text.nearly(wanted)


def _places(text: Text, phrases: Iterable[str]) -> list[Cited]:
    places = {place for phrase in phrases for place in _found(text, phrase)}
    return [text.word_ids(place) for place in sorted(places)]


def _cited(fact: EntryFact, entry: Entry) -> Cited:
    return tuple(w.word_id for w in entry.words if w.word_id in fact.word_ids)


# A value and the range printed beside it -----------------------------------------------------------------

End = tuple[float, int]  # a number, and whether the end is just below it (-1), on it (0) or just above it (1)
Interval = tuple[End, End]

_NUMBER = r"\d+(?:\.\d+)?"
_ONE = re.compile(rf"(<=|>=|\u2264|\u2265|<|>)?\s*({_NUMBER})")
_TWO = re.compile(rf"({_NUMBER})\s*(?:[-\u2013\u2014]|[^\W\d_]{{2,}})\s*({_NUMBER})")  # any dash, or any one word
_LOWEST, _HIGHEST = (-math.inf, 0), (math.inf, 0)


def _answers(rule: ResultRule, fact: EntryFact, fields: ResultFields) -> bool:
    """Whether the result has one of the rule's words or outcomes, or might have."""
    if _says(fact, (fields.value, fields.flag), rule.words):
        return True
    printed = _field(fact, fields.value)
    if not rule.outcomes:
        return not printed
    unit = _field(fact, fields.unit)
    value, normal = _one(_bare(printed, unit)), _range(_bare(_field(fact, fields.reference_range), unit))
    return value is None or normal is None or any(_may_be(outcome, value, normal) for outcome in rule.outcomes)


def _may_be(outcome: Outcome, value: Interval, normal: Interval) -> bool:
    """False only when every number the value can stand for is on the other side of the range's end, or on it."""
    below, above = value[0] < normal[0], value[1] > normal[1]
    return {"below_range": below, "above_range": above, "outside_range": below or above}[outcome]


def _bare(text: str, unit: str) -> str:
    """The text without its unit and the brackets around it."""
    if unit:
        text = re.sub(re.escape(unit), " ", text, flags=re.IGNORECASE)
    return text.strip().strip("()[]").strip()


def _one(text: str) -> Interval | None:
    """What a number or a limit ("<4") can stand for; None when the text is anything else."""
    match = _ONE.fullmatch(text)
    if match is None:
        return None
    number = float(match.group(2))
    match match.group(1):
        case "<":
            return _LOWEST, (number, -1)
        case "<=" | "\u2264":
            return _LOWEST, (number, 0)
        case ">":
            return (number, 1), _HIGHEST
        case ">=" | "\u2265":
            return (number, 0), _HIGHEST
        case _:
            return (number, 0), (number, 0)


def _range(text: str) -> Interval | None:
    """The printed range, from two numbers or one limit. A lone number is not a range."""
    if two := _TWO.fullmatch(text):
        low, high = float(two.group(1)), float(two.group(2))
        return ((low, 0), (high, 0)) if low <= high else None
    one = _one(text)
    return one if one is not None and one[0] != one[1] else None
