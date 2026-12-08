"""Scoring one record entry against the accepted focus terms (decision 0039). Pure: no database, no model.

An entry lands in one of five piles for the confirmed focus; nothing is ever hidden, the piles only order the reading:

- `unreadable`  the page was read below the pack's confidence floor, is handwriting, or was marked unreadable. Wins over
                everything, and keeps any matches it found.
- `match`       a term or a short form of its topic is on the entry, as whole words (a phrase as words in a row).
                Case, spacing, hyphens and accents are folded; one edit is forgiven in a single term word of six or more
                letters. Negation is not read: "no chest pain" matches, and a person decides what it means.
- `always`      the pack says this kind of entry or source type is always shown, or the entry's own date is within the
                pack's `days_around_index` days of the index date the expert gave (inclusive; one date per entry,
                `record_entries.event_date`). The reason is a short key: `entry_kind`, `source_type` or `index_window`.
                No index date, no window in the pack (0) or no entry date: the window rule does nothing.
- `possible`    no word matched, but the page's meaning is close to an issue (`similarity` from the embedding signal;
                it needs less when a fact of the topic's kinds was read on the entry). It never makes a `match`.
- `none`        nothing found. Still on the page, still readable by the expert.

Hits hold ids only (term, page, word ids), never text (rule 6). Everything country, case type and topic specific comes
in as arguments from the packs and the expert's terms (rule 11).
"""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from typing import Any

from app.core.contracts.focus import AcceptedTerm

SIMILARITY_POSSIBLE = 0.60  # a page this close to an issue is `possible`
SIMILARITY_WITH_KIND = 0.45  # ... when a fact of one of the topic's kinds was read on the entry
MIN_FUZZY_LENGTH = 6  # letters a single term word needs before one edit is forgiven

MATCH, POSSIBLE, ALWAYS, UNREADABLE, NONE = "match", "possible", "always", "unreadable", "none"
BANDS = (MATCH, POSSIBLE, ALWAYS, UNREADABLE, NONE)
ENTRY_KIND, SOURCE_TYPE, INDEX_WINDOW = "entry_kind", "source_type", "index_window"  # why an entry is `always`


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
class Word:
    word_id: str
    text: str = ""

    def __repr__(self) -> str:  # never show page text, not even in a failed assertion or a log line
        return f"Word({self.word_id})"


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

    def __repr__(self) -> str:
        return f"Entry({self.entry_id})"


@dataclass(frozen=True)
class Hit:
    term_id: Hashable
    page_id: Hashable
    word_ids: tuple[str, ...]


@dataclass(frozen=True)
class Scored:
    entry_id: Hashable
    band: str
    score: float
    matched: tuple[Hit, ...]
    reason: str | None = None  # why an `always` entry is shown: a key, never text or a date


# Folding -----------------------------------------------------------------------------------------------


@lru_cache(maxsize=8192)
def normalise(text: str) -> str:
    """Lower case, accents dropped, anything that is not a letter or digit (hyphens, slashes, punctuation) a space, and
    runs of spaces one."""
    folded = unicodedata.normalize("NFKD", text)
    letters = "".join(c for c in folded if not unicodedata.combining(c))
    return " ".join("".join(c if c.isalnum() else " " for c in letters.lower()).split())


def within_one_edit(a: str, b: str) -> bool:
    """True when `a` and `b` differ by one letter added, dropped or changed, or two neighbouring letters swapped."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    if len(a) == len(b):
        if a[i + 1 :] == b[i + 1 :]:
            return True  # one letter changed
        return i + 1 < len(a) and a[i] == b[i + 1] and a[i + 1] == b[i] and a[i + 2 :] == b[i + 2 :]  # swapped
    return a[i:] == b[i + 1 :]  # one letter added to `a`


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


def _tokens(entry: Entry) -> tuple[list[str], list[str]]:
    """The entry's folded tokens and the id of the word each came from (a word like "30/500" is two tokens)."""
    tokens: list[str] = []
    owners: list[str] = []
    for word in entry.words:
        for token in normalise(word.text).split():
            tokens.append(token)
            owners.append(word.word_id)
    return tokens, owners


def _find(phrase: tuple[str, ...], tokens: list[str], where: dict[str, list[int]], *, fuzzy: bool) -> int | None:
    """Where `phrase` first starts in `tokens` as whole words in a row, or None."""
    n = len(phrase)
    if n == 0:
        return None
    for start in where.get(phrase[0], ()):
        if tokens[start : start + n] == list(phrase):
            return start
    if fuzzy and n == 1 and len(phrase[0]) >= MIN_FUZZY_LENGTH:
        word = phrase[0]
        for at, token in enumerate(tokens):
            if len(token) >= MIN_FUZZY_LENGTH and within_one_edit(word, token):
                return at
    return None


def _words_of(owners: list[str], start: int, length: int) -> tuple[str, ...]:
    seen: list[str] = []
    for owner in owners[start : start + length]:
        if owner not in seen:
            seen.append(owner)
    return tuple(seen)


def _hits(entry: Entry, terms: Sequence[AcceptedTerm]) -> tuple[Hit, ...]:
    tokens, owners = _tokens(entry)
    if not tokens:
        return ()
    where: dict[str, list[int]] = {}
    for at, token in enumerate(tokens):
        where.setdefault(token, []).append(at)
    unique = list({t.id: t for t in terms}.values())
    found: dict[Hashable, tuple[int, int]] = {}  # term id -> (first token, tokens in the match)
    for term in unique:
        phrase = tuple(normalise(term.term).split())
        first = _find(phrase, tokens, where, fuzzy=True)
        if first is not None:
            found[term.id] = (first, len(phrase))
    # A short form belongs to the topic (the terms that share a topic key; a term with none is a topic of its own). It
    # is looked for once per topic and recorded as a hit on the first term of the topic that has no hit of its own:
    # terms that found their own words already stand for the topic, so a short form then adds nothing.
    topics: dict[Hashable, list[AcceptedTerm]] = {}
    for term in unique:
        topics.setdefault(term.topic_key if term.topic_key is not None else term.id, []).append(term)
    for group in topics.values():
        target = next((t for t in group if t.id not in found), None)
        if target is None:
            continue
        for short in dict.fromkeys(a for t in group for a in t.abbreviations):
            form = tuple(normalise(short).split())
            start = _find(form, tokens, where, fuzzy=False) if form else None
            if start is not None:
                found[target.id] = (start, len(form))
                break
    return tuple(
        Hit(term_id=t.id, page_id=entry.page_id, word_ids=_words_of(owners, *found[t.id]))
        for t in unique
        if t.id in found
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


def score_entry(
    entry: Entry,
    terms: Sequence[AcceptedTerm],
    rules: Rules,
    *,
    similarity: float | None = None,
    index_date: date | None = None,
) -> Scored:
    """The pile for one entry and a score for ordering inside it. `similarity` is the page's closeness to an issue from
    the embedding signal (None when there is none): it only raises `none` to `possible`. `index_date` is the date of
    the event the case is about (None when the expert gave none): an entry dated in the pack's window of it is
    `always`."""
    hits = _hits(entry, terms)
    found = 1.0 - 0.5 ** len(hits)  # more distinct terms score higher, never above 1
    if _unreadable(entry, rules):
        return Scored(entry.entry_id, UNREADABLE, found, hits)
    if hits:
        return Scored(entry.entry_id, MATCH, found, hits)
    if (reason := _always_reason(entry, rules, index_date)) is not None:
        return Scored(entry.entry_id, ALWAYS, 0.0, (), reason)
    if similarity is not None:
        topic_kinds = {k for t in terms for k in t.fact_kinds}
        needed = SIMILARITY_WITH_KIND if topic_kinds & set(entry.fact_kinds) else SIMILARITY_POSSIBLE
        if similarity >= needed:
            return Scored(entry.entry_id, POSSIBLE, similarity, ())
    return Scored(entry.entry_id, NONE, 0.0, ())
