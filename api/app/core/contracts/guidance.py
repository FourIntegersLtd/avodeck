"""Which dated guidance belongs with the questions asked (N-036). Slices D and E split it by this one rule.

The subjects are the pack's focus topics (`pack.focus_topics_for`), so nothing here names a specialty."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol


class FocusTopics(Protocol):
    def focus_topics_for(self, text: str) -> Sequence[Mapping[str, Any]]: ...


def split_by_questions(
    rows: Sequence[Mapping[str, Any]], pack: FocusTopics, wordings: Sequence[str]
) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """(matched, other): a row is set apart only when the pack's focus topics place its `title` in a subject
    that none of the questions is in. A title in no topic stays with the matched ones, and so does every row
    when there is no question, or no question in any topic, to compare with. Nothing is dropped."""
    asked = {t["key"] for w in wordings for t in pack.focus_topics_for(w)}
    matched: list[Mapping[str, Any]] = []
    other: list[Mapping[str, Any]] = []
    for row in rows:
        topics = {t["key"] for t in pack.focus_topics_for(str(row.get("title") or ""))}
        (other if asked and topics and not topics & asked else matched).append(row)
    return matched, other
