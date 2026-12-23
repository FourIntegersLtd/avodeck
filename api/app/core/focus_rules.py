"""What the searches of focused review read from a case's packs (decision 0048), as typed values.

Every word, rule, code and reason key here is pack data (rule 11): `focus_topics.yaml` (specialty) and
`focus_codes.yaml` (overlay). `MergedPack.focus_*` in `core/packs.py` builds these after the loader has checked them.
Two pure finders live here because they belong to the data's meaning: `ExactAbbreviation.spans` (a short form and its
lookalikes) and `CodeSystem.find` (text shaped like a code). Nothing here ranks, lowers or hides an entry.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType
from typing import Any, Literal, get_args

Outcome = Literal["below_range", "above_range", "outside_range"]
OUTCOMES: tuple[Outcome, ...] = get_args(Outcome)
_TOKEN = re.compile(r"[^\W_]+")
_ENDS_PHRASE = re.compile(r"[.,;:!?)\]]+$")


def _tokens(text: str) -> tuple[str, ...]:
    return tuple(_TOKEN.findall(text))


def _folded(text: str) -> tuple[str, ...]:
    return tuple(t.casefold() for t in _tokens(text))


@dataclass(frozen=True)
class ExactAbbreviation:
    """A short form that looks like an ordinary word. `match_case`: only as printed here. It is not a match when one
    of the `not_followed_by` phrases comes straight after it, or a `not_preceded_by` phrase straight before (any
    case); punctuation that ends a phrase stops the guard, so a doubtful case is found rather than missed."""

    text: str
    match_case: bool = True
    not_followed_by: tuple[str, ...] = ()
    not_preceded_by: tuple[str, ...] = ()

    def spans(self, words: Sequence[str]) -> list[tuple[int, int]]:
        """Where it stands in a page's words, as (first, last) positions in `words`, both included."""
        tokens = [(t, n) for n, word in enumerate(words) for t in _tokens(word)]
        printed = [t for t, _ in tokens]
        folded = [t.casefold() for t in printed]
        wanted = list(_tokens(self.text) if self.match_case else _folded(self.text))
        text, size = (printed if self.match_case else folded), len(wanted)
        after, before = [_folded(p) for p in self.not_followed_by], [_folded(p) for p in self.not_preceded_by]

        def phrase_ends(index: int) -> bool:
            """The token at `index` is the last of its printed word, and that word ends a phrase."""
            last = index + 1 == len(tokens) or tokens[index + 1][1] != tokens[index][1]
            return last and _ENDS_PHRASE.search(words[tokens[index][1]]) is not None

        found = []
        for start in range(len(tokens) - size + 1 if size else 0):
            end = start + size
            if text[start:end] != wanted:
                continue
            if not phrase_ends(end - 1) and any(tuple(folded[end : end + len(p)]) == p for p in after if p):
                continue
            if start and not phrase_ends(start - 1):
                if any(tuple(folded[max(0, start - len(p)) : start]) == p for p in before if p):
                    continue
            found.append((tokens[start][1], tokens[end - 1][1]))
        return found


@dataclass(frozen=True)
class SubQuery:
    """One short question of the meaning search. The `top` closest entries by rank are raised; there is no cut-off."""

    key: str
    text: str
    top: int


@dataclass(frozen=True)
class ResultRule:
    """Raise a result whose test is one of `tests` and which has one of `outcomes` (against the range printed on the
    page) or one of `words` in its value or flag. A value that cannot be compared is for the caller to raise."""

    key: str
    reason: str
    tests: tuple[str, ...]
    outcomes: tuple[Outcome, ...] = ()
    words: tuple[str, ...] = ()


@dataclass(frozen=True)
class DrugRule:
    key: str
    reason: str
    names: tuple[str, ...]


@dataclass(frozen=True)
class AppointmentRule:
    """Raise a fact of one of `fact_kinds` when one of `words` is in the fields `RuleFacts.appointments` names."""

    key: str
    reason: str
    fact_kinds: tuple[str, ...]
    words: tuple[str, ...]


@dataclass(frozen=True)
class Cues:
    """Phrases that label a mention when they stand before or after it."""

    before: tuple[str, ...] = ()
    after: tuple[str, ...] = ()


@dataclass(frozen=True)
class MentionCues:
    """The cues for each `MentionLabel`, how many words away one may stand, and the words that end its reach.
    A label never lowers an entry."""

    negated: Cues = Cues()
    historical: Cues = Cues()
    family: Cues = Cues()
    stops: tuple[str, ...] = ()
    within_words: int = 0


@dataclass(frozen=True)
class RaiseReason:
    """One key of the pack's closed list. It names a subject, never the care given. `label` is an i18n key."""

    key: str
    label: str


@dataclass(frozen=True)
class ResultFields:
    """The fact kind that holds results, and its field names (None when the pack has no such field)."""

    fact_kind: str
    test: str
    value: str
    unit: str | None = None
    reference_range: str | None = None
    flag: str | None = None


@dataclass(frozen=True)
class DrugFields:
    fact_kind: str
    name: str


@dataclass(frozen=True)
class AppointmentFields:
    fact_kind: str
    fields: tuple[str, ...]


@dataclass(frozen=True)
class RuleFacts:
    """Which facts and fields the rules read, so no search names a fact kind itself (rule 11)."""

    results: ResultFields | None = None
    drugs: DrugFields | None = None
    appointments: tuple[AppointmentFields, ...] = ()


@dataclass(frozen=True)
class TopicRules:
    """Everything the searches need for one topic beyond its terms. `awaiting_sign_off`: no clinician has yet
    approved the topic's content."""

    topic: str
    exact_abbreviations: tuple[ExactAbbreviation, ...] = ()
    sub_queries: tuple[SubQuery, ...] = ()
    result_rules: tuple[ResultRule, ...] = ()
    drug_rules: tuple[DrugRule, ...] = ()
    appointment_rules: tuple[AppointmentRule, ...] = ()
    mention_cues: MentionCues = MentionCues()
    awaiting_sign_off: bool = False


@dataclass(frozen=True)
class CodeSystem:
    """A family of codes. `patterns` say what its codes look like, not which exist: compare what `find` returns with
    the pack's list."""

    key: str
    name: str
    source: str
    licence_confirmed: bool
    patterns: tuple[re.Pattern[str], ...]

    def find(self, text: str) -> list[str]:
        """The pieces of `text` shaped like this system's codes, in order, each once."""
        found = sorted((m.start(), m.group(0)) for p in self.patterns for m in p.finditer(text))
        return list(dict.fromkeys(piece for _, piece in found))


@dataclass(frozen=True)
class _Dated:
    topic: str
    source: str
    valid_from: date
    valid_to: date | None  # the last day it applies; None is still in use

    def applies_on(self, day: date | None) -> bool:
        """An entry with no date gets every line: a search may only add, so doubt includes."""
        return day is None or (self.valid_from <= day and (self.valid_to is None or day <= self.valid_to))


@dataclass(frozen=True)
class FocusCode(_Dated):
    system: str
    code: str


@dataclass(frozen=True)
class DatedGuidance(_Dated):
    """Words guidance used for a topic between two dates. Labels, words and links only (decision 0005)."""

    key: str
    title: str
    terms: tuple[str, ...]
    url: str | None = None


# --- built from checked pack data ---------------------------------------------------------------------------------


def _strings(row: Mapping[str, Any], name: str) -> tuple[str, ...]:
    return tuple(str(v) for v in row.get(name, ()))


def mention_cues(base: Mapping[str, Any], extra: Mapping[str, Any] = MappingProxyType({})) -> MentionCues:
    """The pack's cues with a topic's own (`extra`) added."""

    def joined(label: str) -> Cues:
        rows = [data.get(label, {}) for data in (base, extra)]
        return Cues(*(tuple(dict.fromkeys(w for r in rows for w in _strings(r, s))) for s in ("before", "after")))

    return MentionCues(
        negated=joined("negated"),
        historical=joined("historical"),
        family=joined("family"),
        stops=_strings(base, "stops"),
        within_words=int(base.get("within_words", 0)),
    )


def topic_rules(topic: Mapping[str, Any], cues: Mapping[str, Any]) -> TopicRules:
    return TopicRules(
        topic=str(topic["key"]),
        exact_abbreviations=tuple(
            ExactAbbreviation(
                text=a["text"],
                match_case=a.get("match_case", True),
                not_followed_by=_strings(a, "not_followed_by"),
                not_preceded_by=_strings(a, "not_preceded_by"),
            )
            for a in topic.get("exact_abbreviations", ())
        ),
        sub_queries=tuple(SubQuery(q["key"], q["text"], q["top"]) for q in topic.get("sub_queries", ())),
        result_rules=tuple(
            ResultRule(r["key"], r["reason"], _strings(r, "tests"), tuple(r.get("outcomes", ())), _strings(r, "words"))
            for r in topic.get("result_rules", ())
        ),
        drug_rules=tuple(DrugRule(r["key"], r["reason"], _strings(r, "names")) for r in topic.get("drug_rules", ())),
        appointment_rules=tuple(
            AppointmentRule(r["key"], r["reason"], _strings(r, "fact_kinds"), _strings(r, "words"))
            for r in topic.get("appointment_rules", ())
        ),
        mention_cues=mention_cues(cues, topic.get("mention_cues", {})),
        awaiting_sign_off=topic.get("clinical_sign_off") == "awaiting",
    )


def rule_facts(data: Mapping[str, Any]) -> RuleFacts:
    results, drugs = data.get("results"), data.get("drugs")
    return RuleFacts(
        results=ResultFields(**results) if results else None,
        drugs=DrugFields(**drugs) if drugs else None,
        appointments=tuple(
            AppointmentFields(a["fact_kind"], _strings(a, "fields")) for a in data.get("appointments", ())
        ),
    )


def code_system(row: Mapping[str, Any]) -> CodeSystem:
    """Raises `re.error` for a pattern that is not a regular expression."""
    return CodeSystem(
        key=row["key"],
        name=row["name"],
        source=row["source"],
        licence_confirmed=row["licence"]["confirmed"],
        patterns=tuple(re.compile(p) for p in _strings(row, "patterns")),
    )


def _dates(row: Mapping[str, Any]) -> dict[str, Any]:
    """Raises ValueError for a day that does not exist, or an end before the start."""
    try:
        start, end = date.fromisoformat(row["valid_from"]), row["valid_to"] and date.fromisoformat(row["valid_to"])
    except ValueError as exc:
        raise ValueError(f"{row['valid_from']} to {row['valid_to']} holds a day that does not exist") from exc
    if end and end < start:
        raise ValueError(f"valid_from {start} is after valid_to {end}")
    return {"valid_from": start, "valid_to": end}


def focus_code(row: Mapping[str, Any]) -> FocusCode:
    return FocusCode(system=row["system"], code=row["code"], topic=row["topic"], source=row["source"], **_dates(row))


def dated_guidance(row: Mapping[str, Any]) -> DatedGuidance:
    return DatedGuidance(
        key=row["key"],
        topic=row["topic"],
        title=row["title"],
        terms=_strings(row, "terms"),
        source=row["source"],
        url=row.get("url"),
        **_dates(row),
    )


def on_day[T: _Dated](lines: Iterable[T], day: date | None) -> tuple[T, ...]:
    return tuple(line for line in lines if line.applies_on(day))
