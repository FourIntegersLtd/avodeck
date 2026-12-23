"""Finding a focus's words in one entry, and what the words around each place say (decision 0048). Pure.

Used by `pipeline/focus.py`. A `Text` is an entry's words folded for comparison; it answers where a phrase, a word one
edit away, a guarded short form or a group of words stands. `Search` is what the case's pack adds for each topic:
guarded short forms, word groups and the cues that label a mention as absent, past or about the family.

A label never lowers or removes anything: the place is raised all the same, and a person decides what it means. When
the cue is cut off by a stop word or the end of a sentence there is no label, so a doubtful mention reads as a plain
one. The words themselves are never logged or stored (rule 6), and none is written here (rule 11).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from app.core.contracts.focus import MentionLabel
from app.core.focus_rules import Cues, ExactAbbreviation, MentionCues

MIN_FUZZY_LENGTH = 6  # letters a single term word needs before one edit is forgiven
_ENDS_SENTENCE = re.compile(r"[.;!?][)\]}\"'\u2019\u201d]*$")

Phrase = tuple[str, ...]


@dataclass(frozen=True)
class Word:
    word_id: str
    text: str = ""

    def __repr__(self) -> str:  # never show page text, not even in a failed assertion or a log line
        return f"Word({self.word_id})"


@lru_cache(maxsize=8192)
def normalise(text: str) -> str:
    """Lower case, accents dropped, anything that is not a letter or digit (hyphens, slashes, punctuation) a space, and
    runs of spaces one."""
    folded = unicodedata.normalize("NFKD", text)
    letters = "".join(c for c in folded if not unicodedata.combining(c))
    return " ".join("".join(c if c.isalnum() else " " for c in letters.lower()).split())


def phrase_of(text: str) -> Phrase:
    return tuple(normalise(text).split())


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


# What the pack adds ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class TopicSearch:
    exact: tuple[ExactAbbreviation, ...]
    groups: tuple[tuple[Phrase, ...], ...]  # every phrase of a group must be in the entry, in any order
    cues: MentionCues


@dataclass(frozen=True)
class Search:
    """`cues`: the pack's own, for the words the expert typed, which belong to no topic."""

    cues: MentionCues = MentionCues()
    topics: Mapping[str, TopicSearch] = field(default_factory=dict)

    @classmethod
    def from_pack(cls, pack: Any) -> Search:
        topics = {}
        for topic in pack.focus_topics():
            rules = pack.focus_topic_rules(topic["key"])
            groups = (tuple(p for w in group if (p := phrase_of(str(w)))) for group in topic["trigger_groups"])
            topics[topic["key"]] = TopicSearch(
                exact=rules.exact_abbreviations, groups=tuple(g for g in groups if g), cues=rules.mention_cues
            )
        return cls(cues=pack.focus_mention_cues(), topics=topics)

    def cues_for(self, topic_key: str | None) -> MentionCues:
        topic = self.topics.get(topic_key) if topic_key is not None else None
        return topic.cues if topic is not None else self.cues


# Places ------------------------------------------------------------------------------------------------

Span = tuple[int, int]  # first token, and the token after the last
Place = tuple[Span, ...]  # one span, or one for each phrase of a word group, in page order


class Text:
    """One entry's words as folded tokens (a word like "30/500" is two). Positions are tokens."""

    def __init__(self, words: Sequence[Word]) -> None:
        self._words = words
        self._tokens: list[str] = []
        self._owners: list[str] = []
        self._ranges: list[Span] = []  # the tokens of each printed word
        self._sentence_ends: set[int] = set()  # the last token before a sentence ends
        self._where: dict[str, list[int]] = {}
        for word in words:
            first = len(self._tokens)
            for token in normalise(word.text).split():
                self._where.setdefault(token, []).append(len(self._tokens))
                self._tokens.append(token)
                self._owners.append(word.word_id)
            self._ranges.append((first, len(self._tokens)))
            if _ENDS_SENTENCE.search(word.text):
                self._sentence_ends.add(len(self._tokens) - 1)

    def __repr__(self) -> str:
        return f"Text({len(self._tokens)} tokens)"

    def exactly(self, phrase: Phrase) -> list[Place]:
        """Every place `phrase` stands as whole words in a row."""
        n, wanted = len(phrase), list(phrase)
        starts = self._where.get(phrase[0], ()) if phrase else ()
        return [((at, at + n),) for at in starts if self._tokens[at : at + n] == wanted]

    def nearly(self, phrase: Phrase) -> list[Place]:
        """Every word one edit away from a single long word; the word itself is `exactly`'s."""
        if len(phrase) != 1 or len(phrase[0]) < MIN_FUZZY_LENGTH:
            return []
        close = [
            at
            for token, places in self._where.items()
            if len(token) >= MIN_FUZZY_LENGTH and token != phrase[0] and within_one_edit(phrase[0], token)
            for at in places
        ]
        return [((at, at + 1),) for at in sorted(close)]

    def guarded(self, short: ExactAbbreviation) -> list[Place]:
        """Every place a guarded short form stands, as the pack's own finder reads the printed words."""
        spans = short.spans([w.text for w in self._words])
        found = [(self._ranges[first][0], self._ranges[last][1]) for first, last in spans]
        return [(span,) for span in found if span[0] < span[1]]

    def together(self, group: Sequence[Phrase]) -> list[Place]:
        """A place for each time the group's first phrase stands, with the nearest of each other phrase; none unless
        all are in the entry."""
        first, *others = ([place[0] for place in self.exactly(phrase)] for phrase in group)
        if not all(others):
            return []
        found = [
            tuple(sorted({at, *(min(spans, key=lambda s: (abs(s[0] - at[0]), s)) for spans in others)})) for at in first
        ]
        return list(dict.fromkeys(found))

    def word_ids(self, place: Place) -> tuple[str, ...]:
        return tuple(dict.fromkeys(owner for start, end in place for owner in self._owners[start:end]))

    # Labels -------------------------------------------------------------------------------------------

    def label(self, place: Place, cues: MentionCues) -> MentionLabel | None:
        """What the cues around the place say. A word group has a label only when it covers every one of its words."""
        labels = {self._label(span, cues) for span in place}
        return labels.pop() if len(labels) == 1 else None

    def _label(self, span: Span, cues: MentionCues) -> MentionLabel | None:
        around: tuple[tuple[MentionLabel, Cues], ...] = (
            ("negated", cues.negated),
            ("historical", cues.historical),
            ("family", cues.family),
        )
        stops = [phrase_of(s) for s in cues.stops]
        for label, each in around:
            gaps = [(cue[1], span[0]) for cue in self._cue_spans(each.before)]
            gaps += [(span[1], cue[0]) for cue in self._cue_spans(each.after)]
            if any(self._reaches(gap, cues.within_words, stops) for gap in gaps):
                return label
        return None

    def _cue_spans(self, phrases: Iterable[str]) -> list[Span]:
        return [place[0] for phrase in phrases for place in self.exactly(phrase_of(phrase))]

    def _reaches(self, gap: Span, within: int, stops: Sequence[Phrase]) -> bool:
        """Whether the words from `gap[0]` up to `gap[1]` let a cue on one side speak for a mention on the other: the
        neighbour is one word away."""
        start, end = gap
        if not 0 <= end - start < within:
            return False
        if any(at in self._sentence_ends for at in range(start - 1, end)):
            return False
        return not any(start <= s and e <= end for stop in stops for ((s, e),) in self.exactly(stop))
