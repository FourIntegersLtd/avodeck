"""Scoring one record entry against the accepted focus terms (decisions 0039 and 0048). Pure: no database, no model.

An entry lands in one of five piles for the confirmed focus; nothing is ever hidden, the piles only order the reading:

- `unreadable`  the page was read below the pack's confidence floor, is handwriting, or was marked unreadable. Wins over
                everything, and keeps any matches it found.
- `match`       a term or a short form of its topic is on the entry, as whole words (a phrase as words in a row).
                Case, spacing, hyphens and accents are folded; one edit is forgiven in a single term word of six or more
                letters. The pack's guarded short forms and word groups count too. A negated mention matches all the
                same: it is labelled, and a person decides what it means.
- `always`      the pack says this kind of entry or source type is always shown, or the entry's own date is within the
                pack's `days_around_index` days of the index date the expert gave (inclusive; one date per entry,
                `record_entries.event_date`). The reason is a short key: `entry_kind`, `source_type` or `index_window`.
                No index date, no window in the pack (0) or no entry date: the window rule does nothing.
- `possible`    no word matched, but another search raised the entry (`raised`), or the page's meaning is close to an
                issue (`similarity` from the embedding signal; it needs less when a fact of the topic's kinds was read
                on the entry). It never makes a `match`.
- `none`        nothing found. Still on the page, still readable by the expert.

Two things are kept apart from the pile. The "Must read in full" group (`core_reason`): the entry's date is one of the
version's dates to read in full (`period`, both ends included), it has no date (`undated`), or the pack always shows
its kind (`kind`) or its source (`source`); a match or an unreadable page never erases it. And `raises`: every place
every search found, with the label of a mention that reads as absent, past or about the family. A raise only ever adds;
none lowers an entry.

Hits hold ids only (term, page, word ids), never text (rule 6). Everything country, case type and topic specific comes
in as arguments from the packs and the expert's terms (rule 11).
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any

from app.core.contracts.focus import BANDS, AcceptedTerm, CoreReason, FocusPeriod, MentionLabel, RouteKey
from app.features.pipeline.focus_words import Place, Search, Text, Word, normalise, phrase_of, within_one_edit

__all__ = [
    "BANDS",
    "Entry",
    "EntryFact",
    "Hit",
    "Raise",
    "Rules",
    "Scored",
    "Search",
    "Stored",
    "Word",
    "never_lower",
    "normalise",
    "score_entry",
    "within_one_edit",
]

SIMILARITY_POSSIBLE = 0.60  # a page this close to an issue is `possible`
SIMILARITY_WITH_KIND = 0.45  # ... when a fact of one of the topic's kinds was read on the entry

MATCH, POSSIBLE, ALWAYS, UNREADABLE, NONE = "match", "possible", "always", "unreadable", "none"
HIGHER = (NONE, POSSIBLE, ALWAYS, MATCH, UNREADABLE)  # the piles as `score_entry` picks them, lowest first
ONE_RAISE = 0.5  # the score of an entry one search raised
ENTRY_KIND, SOURCE_TYPE, INDEX_WINDOW = "entry_kind", "source_type", "index_window"  # why an entry is `always`
PAGE_MEANING = "page_meaning"  # the reason key of the whole-page meaning search


@dataclass(frozen=True)
class Rules:
    """What the pack says about records the focus never hides (`focus_always_show`, `focus_unreadable`)."""

    always_kinds: frozenset[str]
    always_source_types: frozenset[str]
    min_ocr_confidence: float
    days_around_index: int = 0  # 0: the pack has no window around the index date

    @classmethod
    def from_pack(cls, pack: Any) -> Rules:
        always = pack.focus_always_show()
        return cls(
            always_kinds=frozenset(always["entry_kinds"]),
            always_source_types=frozenset(always["source_types"]),
            min_ocr_confidence=float(pack.focus_unreadable()["min_ocr_confidence"]),
            days_around_index=int(always.get("days_around_index", 0)),
        )


@dataclass(frozen=True)
class EntryFact:
    """A fact read from the entry, with its fields as extracted (or as the expert corrected them)."""

    kind: str
    fields: Mapping[str, Any]
    word_ids: tuple[str, ...]

    def __repr__(self) -> str:  # never show page text
        return f"EntryFact({self.kind})"


@dataclass(frozen=True)
class Entry:
    entry_id: Hashable
    page_id: Hashable
    kind: str
    source_type: str | None
    ocr_confidence: float | None
    handwriting: bool
    unreadable: bool
    words: tuple[Word, ...]
    fact_kinds: tuple[str, ...] = ()
    event_date: date | None = None  # the date printed in the entry (`record_entries.event_date`)
    facts: tuple[EntryFact, ...] = ()  # empty when nothing was extracted from it, or nothing asked for them

    def __repr__(self) -> str:
        return f"Entry({self.entry_id})"


@dataclass(frozen=True)
class Hit:
    term_id: Hashable
    page_id: Hashable
    word_ids: tuple[str, ...]


@dataclass(frozen=True)
class Raise:
    """One search's reason to show the entry: ids and keys only. There is no way to say that it was lowered."""

    route: RouteKey
    term_id: Hashable | None = None
    reason_key: str | None = None
    mention: MentionLabel | None = None
    word_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Scored:
    entry_id: Hashable
    band: str
    score: float
    matched: tuple[Hit, ...]
    reason: str | None = None  # why an `always` entry is shown: a key, never text or a date
    core_reason: CoreReason | None = None
    raises: tuple[Raise, ...] = ()

    @property
    def core(self) -> bool:
        return self.core_reason is not None


@dataclass(frozen=True)
class Stored:
    """What the last sort of the same version made of an entry. `matched` holds only places still in the entry: the
    database takes out those whose words moved to another one."""

    band: str
    score: float
    matched: tuple[Hit, ...]
    core_reason: CoreReason | None = None


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def issue_queries(terms: Sequence[AcceptedTerm]) -> dict[Any, str]:
    """One question per issue: its accepted terms, in order, as the text a page's meaning is compared with."""
    words: dict[Any, list[str]] = {}
    for t in terms:
        words.setdefault(t.issue_id, []).append(t.term)
    return {issue: ", ".join(each) for issue, each in words.items()}


# Matching ----------------------------------------------------------------------------------------------


def _by_words(entry: Entry, terms: Sequence[AcceptedTerm], search: Search) -> tuple[tuple[Hit, ...], tuple[Raise, ...]]:
    """The first place each term was found, which decides the pile, and every place, each a raise with its label."""
    text = Text(entry.words)
    unique = list({t.id: t for t in terms}.values())
    matched: dict[Hashable, Place] = {}
    everywhere: dict[tuple[Hashable, Place], MentionLabel | None] = {}

    def keep(term: AcceptedTerm, places: Sequence[Place]) -> None:
        for place in places:
            everywhere[term.id, place] = text.label(place, search.cues_for(term.topic_key))

    for term in unique:
        phrase = phrase_of(term.term)
        places = [*text.exactly(phrase), *text.nearly(phrase)]
        if places:
            matched[term.id] = places[0]
        keep(term, places)
    # A short form or a word group belongs to the topic (the terms that share a topic key; a term with none is a topic
    # of its own). The first one found is the hit of the first term of the topic that has none of its own: terms that
    # found their own words already stand for the topic, so it then adds nothing to the pile. Every place is a raise.
    topics: dict[Hashable, list[AcceptedTerm]] = {}
    for term in unique:
        topics.setdefault(term.topic_key if term.topic_key is not None else term.id, []).append(term)
    for group in topics.values():
        found = [
            p for a in dict.fromkeys(a for t in group for a in t.abbreviations) for p in text.exactly(phrase_of(a))
        ]
        topic = search.topics.get(group[0].topic_key) if group[0].topic_key is not None else None
        if topic is not None:
            found += [p for short in topic.exact for p in text.guarded(short)]
            found += [p for words in topic.groups for p in text.together(words)]
        target = next((t for t in group if t.id not in matched), None)
        if target is not None and found:
            matched[target.id] = found[0]
        keep(target or group[0], found)
    return (
        tuple(Hit(t.id, entry.page_id, text.word_ids(matched[t.id])) for t in unique if t.id in matched),
        tuple(
            dict.fromkeys(
                Raise("words", term_id=term_id, mention=mention, word_ids=text.word_ids(place))
                for (term_id, place), mention in sorted(everywhere.items(), key=lambda each: each[0][1])
            )
        ),
    )


def _unreadable(entry: Entry, rules: Rules) -> bool:
    low = entry.ocr_confidence is not None and entry.ocr_confidence < rules.min_ocr_confidence
    return low or entry.handwriting or entry.unreadable


def _always_reason(entry: Entry, rules: Rules, index_date: date | None) -> str | None:
    if entry.kind in rules.always_kinds:
        return ENTRY_KIND
    if entry.source_type is not None and entry.source_type in rules.always_source_types:
        return SOURCE_TYPE
    if index_date is not None and entry.event_date is not None and rules.days_around_index > 0:
        if abs(entry.event_date - index_date) <= timedelta(days=rules.days_around_index):
            return INDEX_WINDOW
    return None


def _core_reason(entry: Entry, rules: Rules, period: FocusPeriod | None) -> CoreReason | None:
    """Why the expert must read the entry whatever the searches find: the first reason that applies, or None."""
    if entry.event_date is None:
        return "undated"
    if period is not None and period.start <= entry.event_date <= period.end:
        return "period"
    if entry.kind in rules.always_kinds:
        return "kind"
    if entry.source_type is not None and entry.source_type in rules.always_source_types:
        return "source"
    return None


def _close(entry: Entry, terms: Sequence[AcceptedTerm], similarity: float | None) -> bool:
    if similarity is None:
        return False
    topic_kinds = {k for t in terms for k in t.fact_kinds}
    return similarity >= (SIMILARITY_WITH_KIND if topic_kinds & set(entry.fact_kinds) else SIMILARITY_POSSIBLE)


def score_entry(
    entry: Entry,
    terms: Sequence[AcceptedTerm],
    rules: Rules,
    *,
    similarity: float | None = None,
    index_date: date | None = None,
    period: FocusPeriod | None = None,
    search: Search | None = None,
    by_words: bool = True,
    raised: Sequence[Raise] = (),
) -> Scored:
    """The pile for one entry, a score for ordering inside it, whether it must be read in full, and every raise.

    `similarity` is the page's closeness to an issue from the embedding signal (None when there is none): it only
    raises `none` to `possible`. `index_date` is the date of the event the case is about (None when the expert gave
    none): an entry dated in the pack's window of it is `always`. `period` is the dates the expert will read in
    full, `search` what the pack adds to the words (`Search.from_pack`), and `by_words` False leaves the words
    search out. `raised` is what the other searches found on the entry: it only lifts `none` to `possible`."""
    hits, raises = _by_words(entry, terms, search or Search()) if by_words else ((), ())
    close = _close(entry, terms, similarity)
    if close:
        raises += (Raise("meaning", reason_key=PAGE_MEANING),)
    raises += tuple(raised)

    def result(band: str, score: float, reason: str | None = None) -> Scored:
        return Scored(entry.entry_id, band, score, hits, reason, _core_reason(entry, rules, period), raises)

    found = 1.0 - 0.5 ** len(hits)  # more distinct terms score higher, never above 1
    if _unreadable(entry, rules):
        return result(UNREADABLE, found)
    if hits:
        return result(MATCH, found)
    if (reason := _always_reason(entry, rules, index_date)) is not None:
        return result(ALWAYS, 0.0, reason)
    if close and similarity is not None:
        return result(POSSIBLE, similarity)
    if raised:
        return result(POSSIBLE, 1.0 - 0.5 ** len(raised))
    return result(NONE, 0.0)


def never_lower(
    now: Scored, before: Stored | None, *, raised: bool, raises_recorded: bool, same_rules: bool = False
) -> Scored:
    """The entry as a second sort of the same version may store it: the higher pile and score of the two, the places
    of both, and the core it was already in. A stored pile is given up only when its evidence left the entry: a
    `match` with no place in it any more, a `possible` that no search raises, or an `unreadable` page that can be
    read now. `raised`: some search's raise is stored for the entry. `raises_recorded` is False for a version from
    before raises were, whose `possible` stands by itself. `same_rules`: today's packs are the frozen ones, so an
    entry no longer `unreadable` has a page that was read since."""
    floor, score, matched, core_reason = NONE, 0.0, now.matched, now.core_reason
    if before is not None:
        known = {hit.term_id for hit in before.matched}
        matched = before.matched + tuple(hit for hit in now.matched if hit.term_id not in known)
        core_reason = before.core_reason or now.core_reason
        holds = {
            MATCH: bool(before.matched),
            POSSIBLE: raised or not raises_recorded,
            UNREADABLE: now.band == UNREADABLE or not same_rules,
        }
        if holds.get(before.band, True):
            floor, score = before.band, before.score
        elif before.core_reason in ("kind", "source"):  # what the pack always showed when it was sorted
            floor = ALWAYS
    band, score = max(floor, now.band, key=HIGHER.index), max(score, now.score)
    if band == NONE and raised:
        band, score = POSSIBLE, ONE_RAISE
    return replace(now, band=band, score=score, matched=matched, core_reason=core_reason)
