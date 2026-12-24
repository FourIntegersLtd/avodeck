"""The meaning search per entry of focused review (decision 0048, architecture 7).

It asks each question the pack holds for the case's topics (`sub_queries`), and each issue in its own words, and raises
the entries closest to it: as many as the question's number says, by rank. There is no closeness an entry must reach,
so one relevant line on a page about something else is found, and a question with no good answer still raises its
number. What a raise records is the question's key, never a text (rule 6).

Pure functions over vectors: `entry_embeddings.py` makes and stores them, `focus_job.py` runs the search.
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from app.core.packs import MergedPack
from app.features.pipeline.focus import Raise

ISSUE_TEXT = "issue_text"  # the reason key of a raise from an issue's own words
ISSUE_TOP = 20  # entries an issue's own words raise: a pack gives a number for its questions, and an issue has none


@dataclass(frozen=True)
class Question:
    key: str
    text: str
    top: int


def questions(pack: MergedPack, topics: Iterable[str], issue_texts: Iterable[str]) -> list[Question]:
    """The pack's questions for `topics` (one it no longer has gives none), then each issue's own words."""
    known = {topic["key"] for topic in pack.focus_topics()}
    asked = [
        Question(q.key, q.text, q.top)
        for topic in topics
        if topic in known
        for q in pack.focus_topic_rules(topic).sub_queries
    ]
    return asked + [Question(ISSUE_TEXT, text, ISSUE_TOP) for text in issue_texts if text.strip()]


def raises[Id: Hashable](
    asked: Sequence[tuple[Question, Sequence[float]]], vectors: Mapping[Id, Sequence[float]]
) -> dict[Id, tuple[Raise, ...]]:
    """What each question raises. `vectors` are in reading order, which decides between entries equally close."""
    if not asked or not vectors:
        return {}
    ids = list(vectors)
    entries = _units(np.asarray([vectors[i] for i in ids], dtype=np.float64))
    found: dict[Id, dict[str, Raise]] = {}
    for question, vector in asked:
        closeness = np.round(entries @ _units(np.asarray([vector], dtype=np.float64))[0], 9)
        for place in np.argsort(-closeness, kind="stable")[: question.top]:
            found.setdefault(ids[place], {})[question.key] = Raise("meaning", reason_key=question.key)
    return {entry: tuple(by_key.values()) for entry, by_key in found.items()}


def _units(rows: np.ndarray) -> np.ndarray:
    lengths = np.linalg.norm(rows, axis=1, keepdims=True)
    units: np.ndarray = rows / np.where(lengths == 0, 1.0, lengths)
    return units
