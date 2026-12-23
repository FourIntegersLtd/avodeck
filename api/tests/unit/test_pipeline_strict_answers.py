"""N-001: a typed letter's page answer goes through the same check `_ask` uses, then provenance.

Synthetic words only; assertions compare counts and ids, never page words (rule 6).
"""

from __future__ import annotations

from typing import Any

import jsonschema_rs

from app.core.ai.bedrock import ModelResponse
from app.core.ai.kit import AiKit
from app.core.ai.strict import strict_schema
from app.core.packs import default_library
from app.features.pipeline import coverage, extract

PACK = default_library().combine("gb-eaw", "clin-neg-breach", "general-practice")
WORDS = [(f"p1w{n}", t) for n, t in enumerate("Thank you for seeing Alpha who has had a cough for weeks".split(), 1)]
TEXTS = dict(WORDS)
ORDERED_IDS = [w for w, _ in WORDS]


def _fields(kind: str) -> list[str]:
    return list(next(k for k in PACK.fact_kinds() if k["key"] == kind)["fields"])


def _answer(kind: str, fields: dict[str, Any]) -> dict[str, Any]:
    """One typed page: a fact with no date, no clinician and no result, and an entry with no author or specialty."""
    fact = {
        "kind": kind,
        "clinician_role": None,
        "fields": fields,
        "value": " ".join(t for _, t in WORDS[7:]),
        "word_ids": ORDERED_IDS[7:],
    }
    entry = {
        "kind": PACK.letter_entry_kind(),
        "first_word_id": ORDERED_IDS[0],
        "last_word_id": ORDERED_IDS[-1],
        "author_role": None,
        "specialty": None,
    }
    page = {
        "page_no": 1,
        "source_type": None,
        "printed_dates": [],
        "facts": [fact],
        "references_out": [],
        "availability_evidence": [],
        "actions_requested_of_clinician": [],
        "entries": [entry],
    }
    return {"pages": [page]}


def _checked(answer: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """The kit's own check of an answer (`_ask` and `_ask_detached` both call it)."""
    task = extract.task_for(PACK)
    response = ModelResponse(output=answer, input_tokens=1, output_tokens=1)
    validator = jsonschema_rs.validator_for(dict(task.schema))
    checked, valid = AiKit.__new__(AiKit)._checked(task, response, validator)
    return checked.output, valid


def _kept(output: dict[str, Any]) -> tuple[int, int, str | None]:
    page = extract.pages_of(output)[1]
    facts = extract.sort_facts(page, TEXTS, set())
    positions = {w: n for n, (w, _) in enumerate(WORDS, 1)}
    entries = extract.sort_entries(page, positions, PACK)
    reason = coverage.reason_for(ordered=WORDS, struck=set(), kept=facts.kept, entries=entries.kept)
    return len(facts.kept), len(entries.kept), reason


def test_a_strict_answer_with_every_optional_field_null_is_kept() -> None:
    for kind in ("letter", "referral"):
        answer = _answer(kind, dict.fromkeys(_fields(kind)))
        assert jsonschema_rs.validator_for(strict_schema(extract.output_schema(PACK))).is_valid(answer)
        output, valid = _checked(answer)
        assert valid
        assert _kept(output) == (1, 1, None)


def test_a_field_of_another_kind_does_not_throw_the_page_away() -> None:
    """A referral has no history or clinician name, but a letter-like page invites both. The pack knows the
    names, so the answer is accepted and those two fields are left out of what is stored."""
    fields = {**dict.fromkeys(_fields("referral")), "history": "a cough", "clinician_name": None}
    output, valid = _checked(_answer("referral", fields))
    assert valid
    assert _kept(output) == (1, 1, None)
    stored = extract.checked_fields("referral", fields, ORDERED_IDS, WORDS, set(), None, PACK)
    assert sorted(stored) == sorted(_fields("referral"))


def test_a_field_no_kind_has_is_still_refused() -> None:
    """Rule 1: the answer stays closed to names the pack does not have."""
    _, valid = _checked(_answer("referral", {"opinion": "x"}))
    assert not valid
