"""Slice A: the recall gate for focused review (decision 0039).

Made-up entries (`tests/fixtures/focus/recall_bundle.json`) are scored against each issue's launch-pack words with the
real scorer and no live model (no similarity signal, so only the words count). The gate:

- recall counts only the piles the words earn, `match` and `possible`: an entry the pack always shows (a letter, a
  referral) or one marked unreadable is shown anyway, so it never counts as found. At least 95% of the entries
  planted for an issue are found, per issue, and the number is printed;
- no plain distractor is ever outside `none`, except a result: the pack always shows results (decision 0048), so a
  result nobody planted is in `always`, and never in a pile the words earn;
- of the entries NOT planted for an issue (distractors and confusers) fewer than 10% land in `match`, so a word list
  that grows greedy fails here instead of quietly filling the reading list;
- a fact kind of the topic lowers the similarity a page needs to be `possible`, and never makes a `match`.

Pile sizes are printed (counts only, never text) so a change to the word lists can be judged. The data is hand-written
and synthetic; it proves the scorer and the pack words work together, not that real records are covered.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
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
UNPLANTED_MATCH_CEILING = 0.10
FOUND = ("match", "possible")  # the piles the words earn; `always` and `unreadable` rescue nothing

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
        ocr_confidence=row.get("ocr_confidence", 0.9),
        handwriting=bool(row.get("handwriting", False)),
        unreadable=False,
        words=tuple(focus.Word(f"w{n}", w) for n, w in enumerate(row["text"].split(), start=1)),
        fact_kinds=tuple(row.get("fact_kinds", [])),
        event_date=dt.date.fromisoformat(row["event_date"]) if row.get("event_date") else None,
    )


ENTRIES = [(row, entry_of(row)) for row in DATA["entries"]]
ISSUES = DATA["issues"]
INDEX_DATE = dt.date.fromisoformat(DATA["index_date"])


def bands(key: str) -> dict[str, str]:
    terms = terms_for(key)
    return {row["id"]: focus.score_entry(entry, terms, RULES, index_date=INDEX_DATE).band for row, entry in ENTRIES}


def test_the_data_covers_every_issue_and_has_distractors() -> None:
    expected = Counter(i for row in DATA["entries"] for i in row["expect"])
    assert set(expected) == set(ISSUES)
    assert all(count >= 20 for count in expected.values())
    assert (
        sum(
            1
            for row in DATA["entries"]
            if not row["expect"]
            and not row.get("confuser")
            and not row.get("shown_anyway")
            and not row.get("in_window")
        )
        >= 60
    )


def planted(key: str) -> list[str]:
    return [row["id"] for row in DATA["entries"] if key in row["expect"]]


@pytest.mark.parametrize("key", ISSUES)
def test_the_entries_of_an_issue_are_found_by_its_words_alone(key: str) -> None:
    got = bands(key)
    wanted = planted(key)
    missed = [i for i in wanted if got[i] not in FOUND]
    recall = 1 - len(missed) / len(wanted)
    print(
        f"recall {key}: {recall:.3f} ({len(wanted) - len(missed)}/{len(wanted)}) in match or possible,"
        f" piles {dict(Counter(got.values()))}, missed {missed}"
    )
    assert recall >= RECALL_FLOOR, f"{key}: recall {recall:.3f}, missed {missed}"


def test_the_recall_over_all_issues_meets_the_floor() -> None:
    found = total = 0
    for key in ISSUES:
        got = bands(key)
        wanted = planted(key)
        total += len(wanted)
        found += sum(1 for i in wanted if got[i] in FOUND)
    print(f"recall over all issues: {found / total:.3f} ({found}/{total})")
    assert found / total >= RECALL_FLOOR


def test_an_always_shown_entry_is_not_counted_as_found() -> None:
    letter = entry_of({"id": "x", "kind": "letter", "text": "nothing of the topic here"})
    scored = focus.score_entry(letter, terms_for(ISSUES[0]), RULES)
    assert scored.band == "always" and scored.band not in FOUND


@pytest.mark.parametrize("key", ISSUES)
def test_plain_distractors_stay_in_the_none_pile(key: str) -> None:
    """A plain result is in `always`, because the pack always shows results; any other plain distractor is in `none`."""
    got = bands(key)
    plain = [
        row
        for row in DATA["entries"]
        if not row["expect"] and not row.get("confuser") and not row.get("shown_anyway") and not row.get("in_window")
    ]
    wanted = {row["id"]: "always" if row["kind"] == "result" else "none" for row in plain}
    moved = {i: got[i] for i, band in wanted.items() if got[i] != band}
    assert moved == {}, f"{key}: distractors in the wrong pile: {moved}"


@pytest.mark.parametrize("key", ISSUES)
def test_entries_not_planted_for_an_issue_rarely_land_in_its_match_pile(key: str) -> None:
    got = bands(key)
    others = [row["id"] for row in DATA["entries"] if key not in row["expect"]]
    matched = [i for i in others if got[i] == "match"]
    share = len(matched) / len(others)
    print(f"unplanted match {key}: {share:.3f} ({len(matched)}/{len(others)} entries), {matched}")
    assert share < UNPLANTED_MATCH_CEILING


@pytest.mark.parametrize("key", ISSUES)
def test_a_fact_kind_of_the_topic_lowers_the_similarity_a_page_needs_to_be_possible(key: str) -> None:
    """Stub similarity (no model): the entries the words miss become `possible` at 0.5 only when a fact of one of the
    topic's kinds was read on them; without one they need 0.6; neither ever makes a `match`."""
    terms = terms_for(key)
    kinds = tuple(TOPICS[key]["fact_kinds"][:1])
    assert kinds, "the topic names fact kinds"
    got = bands(key)
    missed = [(row, entry) for row, entry in ENTRIES if key in row["expect"] and got[row["id"]] == "none"]
    assert missed, "the gate keeps at least one entry the words alone do not reach"
    for _, entry in missed:
        agree = dataclasses.replace(entry, fact_kinds=kinds)
        bare = dataclasses.replace(entry, fact_kinds=())
        assert focus.score_entry(agree, terms, RULES, similarity=0.5).band == "possible"
        assert focus.score_entry(bare, terms, RULES, similarity=0.5).band == "none"
        assert focus.score_entry(bare, terms, RULES, similarity=0.65).band == "possible"
        assert focus.score_entry(agree, terms, RULES, similarity=0.4).band == "none"
        assert focus.score_entry(agree, terms, RULES).band == "none", "a fact kind alone changes nothing"


@pytest.mark.parametrize("key", ISSUES)
def test_a_handwritten_or_unreadable_entry_lands_in_unreadable_never_none(key: str) -> None:
    """Decision 0039: a handwritten page is a planted hard case. Whatever the words say it is `unreadable`, so the
    expert is told to read it herself; it is never hidden in `none` and never counted as found."""
    got = bands(key)
    shown = [row["id"] for row in DATA["entries"] if row.get("shown_anyway")]
    assert len(shown) >= 3 and any(r.get("handwriting") for r in DATA["entries"] if r.get("shown_anyway"))
    assert {i: got[i] for i in shown} == dict.fromkeys(shown, "unreadable")


@pytest.mark.parametrize("key", ISSUES)
def test_an_ordinary_entry_near_the_index_date_is_always_shown_not_none(key: str) -> None:
    """The pack's window of days around the index event: a plain consultation with none of the listed words, three
    days after the index date, is shown in `always` (never `none`), and without the index date it stays `none`."""
    row, entry = next((r, e) for r, e in ENTRIES if r.get("in_window"))
    assert entry.event_date is not None
    assert 0 < (entry.event_date - INDEX_DATE).days <= RULES.days_around_index
    assert bands(key)[row["id"]] == "always"
    assert focus.score_entry(entry, terms_for(key), RULES).band == "none"
