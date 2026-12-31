"""What an opinion on one question is asked for, from the packs (rule 11).

A question type may name its `opinion_views` (codes of the case type's views) and its `legal_test` (a `## heading`
of the jurisdiction's legal tests). Once any type names one, a type that does not is offered none; a pack that names
none for any type offers the case type's views and the whole text, as before. A question outside the expert's
expertise is offered neither.
"""

from __future__ import annotations

import uuid
from typing import Any

from app.core.http import DbConn
from app.core.packs import MergedPack
from app.features.write.lint_regex import without_clip_lines


def views_for(pack: MergedPack, kind: str, *, outside: bool) -> list[dict[str, str]]:
    if outside:
        return []
    every = pack.opinion_views()
    types = pack.question_types()
    if not any("opinion_views" in t for t in types):
        return every
    codes = _entry(types, kind).get("opinion_views", [])
    return [v for v in every if v["code"] in codes]


def test_for(pack: MergedPack, kind: str, *, outside: bool) -> str:
    if outside:
        return ""
    types = pack.question_types()
    if not any("legal_test" in t for t in types):
        return pack.legal_tests()
    heading = _entry(types, kind).get("legal_test")
    for section in pack.legal_tests().split("\n## "):
        if section.removeprefix("## ").split("\n", 1)[0].strip() == heading:
            return "## " + section.removeprefix("## ").strip()
    return ""


def is_answered(body: str, view: str | None, views: list[dict[str, str]]) -> bool:
    """The one rule for "answered": words written and, where views are offered for the question, one chosen."""
    return is_answered_as(has_words(body), view, views)


def has_words(body: str) -> bool:
    return bool(without_clip_lines(body).strip())


def is_answered_as(words: bool, view: str | None, views: list[dict[str, str]]) -> bool:
    """The same rule where only "are there words" is known (Today reads no sealed text)."""
    return words and (not views or view in {v["code"] for v in views})


def _entry(types: list[dict[str, Any]], kind: str) -> dict[str, Any]:
    return next((t for t in types if t["key"] == kind), {})


async def asked_of(conn: DbConn, question_id: uuid.UUID) -> tuple[str, bool]:
    """The question's kind, and whether it is outside the expert's expertise."""
    cur = await conn.execute("select kind, outside_expertise from app.questions where id = %s", (question_id,))
    row = await cur.fetchone()
    assert row is not None  # callers have already required the question
    return row[0], row[1]
