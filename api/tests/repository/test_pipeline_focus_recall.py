"""Slice A: the recall gate for focused review (decision 0039).

Made-up entries (`tests/fixtures/focus/recall_bundle.json`) are scored against each issue's launch-pack words with the
real scorer and no live model (no similarity signal, so only the words and the fact kinds count). The gate:

- at least 95% of the entries that belong to an issue land outside `none` (they are shown, in some pile);
- no plain distractor is ever `none`-breaking: every one stays `none`;
- the `match` pile for an issue stays under 30% of all entries, so the focus actually narrows the reading.

Pile sizes are printed (counts only, never text) so a change to the word lists can be judged. The data is hand-written
and synthetic; it proves the scorer and the pack words work together, not that real records are covered.
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from app.core.contracts.focus import AcceptedTerm
from app.core.packs import default_library
from app.features.pipeline import focus
from tests.support.packs import LAUNCH

DATA = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "focus" / "recall_bundle.json").read_text())
RECALL_FLOOR = 0.95
MATCH_SHARE_CEILING = 0.30

PACK = default_library().combine(*LAUNCH.codes)
RULES = focus.Rules.from_pack(PACK)
TOPICS = {t["key"]: t for t in PACK.focus_topics()}


def terms_for(key: str) -> list[AcceptedTerm]:
    topic = TOPICS[key]
    issue = uuid.uuid5(uuid.NAMESPACE_URL, f"recall/{key}")
    return [
        AcceptedTerm(
            id=uuid.uuid5(issue, term),
            issue_id=issue,
            term=term,
            topic_key=key,
            abbreviations=tuple(topic["abbreviations"]),
            fact_kinds=tuple(topic["fact_kinds"]),
        )
        for term in topic["terms"]
    ]


def entry_of(row: dict[str, Any]) -> focus.Entry:
    return focus.Entry(
        entry_id=row["id"],
        page_id=row["id"],
        kind=row["kind"],
        source_type=row.get("source_type"),
        ocr_confidence=0.9,
        handwriting=False,
        unreadable=False,
        words=tuple(focus.Word(f"w{n}", w) for n, w in enumerate(row["text"].split(), start=1)),
        fact_kinds=tuple(row.get("fact_kinds", [])),
    )


ENTRIES = [(row, entry_of(row)) for row in DATA["entries"]]
ISSUES = DATA["issues"]


def bands(key: str) -> dict[str, str]:
    terms = terms_for(key)
    return {row["id"]: focus.score_entry(entry, terms, RULES).band for row, entry in ENTRIES}


def test_the_data_covers_every_issue_and_has_distractors() -> None:
    expected = Counter(i for row in DATA["entries"] for i in row["expect"])
    assert set(expected) == set(ISSUES)
    assert all(count >= 20 for count in expected.values())
    assert sum(1 for row in DATA["entries"] if not row["expect"] and not row.get("confuser")) >= 60


@pytest.mark.parametrize("key", ISSUES)
def test_the_entries_of_an_issue_are_found(key: str) -> None:
    got = bands(key)
    wanted = [row["id"] for row in DATA["entries"] if key in row["expect"]]
    missed = [i for i in wanted if got[i] == "none"]
    recall = 1 - len(missed) / len(wanted)
    piles = Counter(got.values())
    print(
        f"recall {key}: {recall:.3f} ({len(wanted) - len(missed)}/{len(wanted)}), piles {dict(piles)}, missed {missed}"
    )
    assert recall >= RECALL_FLOOR, f"{key}: recall {recall:.3f}, missed {missed}"


def test_the_recall_over_all_issues_meets_the_floor() -> None:
    found = total = 0
    for key in ISSUES:
        got = bands(key)
        wanted = [row["id"] for row in DATA["entries"] if key in row["expect"]]
        total += len(wanted)
        found += sum(1 for i in wanted if got[i] != "none")
    assert found / total >= RECALL_FLOOR


@pytest.mark.parametrize("key", ISSUES)
def test_plain_distractors_stay_in_the_none_pile(key: str) -> None:
    got = bands(key)
    plain = [row["id"] for row in DATA["entries"] if not row["expect"] and not row.get("confuser")]
    risen = [i for i in plain if got[i] != "none"]
    assert risen == [], f"{key}: distractors that left none: {risen}"


@pytest.mark.parametrize("key", ISSUES)
def test_the_match_pile_is_a_small_part_of_the_bundle(key: str) -> None:
    got = bands(key)
    share = sum(1 for band in got.values() if band == "match") / len(got)
    print(f"match share {key}: {share:.3f} of {len(got)} entries")
    assert share < MATCH_SHARE_CEILING
