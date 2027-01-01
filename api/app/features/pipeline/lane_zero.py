"""Lane 0 (decision 0049): is a page certainly blank, a cover or a separator sheet? Pure; no model.

When unsure the answer is no. A page with words is empty only if every one of them is the pack's administrative or
furniture wording, or a short bare number beside such wording. So a date, a number with a unit, a pack term or any
unknown word keeps the page, whatever the word count.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from app.features.pipeline.lane_types import PageWord

MIN_CONFIDENCE = 0.8  # below this the page is too faint to call
_COVER_CLASSES = ("administrative", "furniture")
_EDGES = re.compile(r"^\W+|\W+$")
_SHORT_NUMBER = re.compile(r"\d{1,3}")  # a section or page number; longer could be a year
_DIGIT = re.compile(r"\d")


class LaneZeroRules(Protocol):
    """The slots of the pack's extraction rules (package P1e) that lane 0 reads."""

    @property
    def sweep_terms(self) -> Mapping[str, Sequence[str]]: ...
    @property
    def sweep_not_a_fact(self) -> Mapping[str, Sequence[str]]: ...


@dataclass(frozen=True)
class PageLook:
    """What the caller knows of the page besides its words. `image_blank` is True only when the picture is known
    to carry nothing; None means not known."""

    rules: LaneZeroRules
    image_blank: bool | None = None


def _fold(text: str) -> str:
    return _EDGES.sub("", text).casefold()


def _matches(tokens: Sequence[str], phrases: Sequence[str]) -> Iterator[range]:
    """Where any phrase occurs, as whole words, case ignored."""
    for phrase in phrases:
        parts = [_fold(part) for part in phrase.split()]
        for start in range(len(tokens) - len(parts) + 1):
            if parts and list(tokens[start : start + len(parts)]) == parts:
                yield range(start, start + len(parts))


def is_empty(words: Sequence[PageWord], page: PageLook) -> bool:
    if not words:
        return page.image_blank is True
    if any(w.handwritten or w.struck or (w.confidence is not None and w.confidence < MIN_CONFIDENCE) for w in words):
        return False
    tokens = [token for token in (_fold(w.text) for w in words) if token]  # punctuation alone says nothing
    terms = [phrase for phrases in page.rules.sweep_terms.values() for phrase in phrases]
    if any(True for _ in _matches(tokens, terms)):
        return False
    wording = [p for name in _COVER_CLASSES for p in page.rules.sweep_not_a_fact.get(name, ())]
    covered = {index for span in _matches(tokens, wording) for index in span}
    if not covered:
        return False
    # A short bare number may sit beside the wording; any other digits, even inside a phrase, keep the page.
    return all(
        _SHORT_NUMBER.fullmatch(token) is not None or (index in covered and not _DIGIT.search(token))
        for index, token in enumerate(tokens)
    )
