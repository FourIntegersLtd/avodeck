"""The sweep's one short question about a page's candidate regions, and the reading of its answer (decision 0049
rules 1 and 3). Pure: no database, no model call, no logging.

The model points and writes no value: for each region, whether it holds a fact and, if so, its kind, anchors and
the word IDs of each field. The server builds the values later, from the cited words (rule 2).

- `task_for(pack, max_tokens)`: the task, its answer shape generated from the case's packs.
- `question(batch, page_text)`: `page_text` (already identifier-stripped, rule 7) and the regions by word ID,
  with fixed labels only: no word of the page is added.
- `read_answer(output, batch, words, pack)`: the pointed answers, and the regions still unresolved with a label.
- `still_open(...)`: after the pointed facts are built, every asked region the sweep still raises.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from app.core.ai.kit import AiTask
from app.core.packs import MergedPack
from app.features.pipeline import sweep
from app.features.pipeline.extract import MODEL_ROLE
from app.features.pipeline.lane_types import (
    Candidate,
    Occurrence,
    PageWord,
    PointedFact,
    RegionReason,
    UnresolvedRegion,
)

TASK_ID = "T-07s"
PROMPT_VERSION = "2027-01-01.1"
REGIONS_MARK = "=== REGIONS ==="
_ID = 40
_MAX_ANSWERS = 64
_MAX_CITED = 200


@dataclass(frozen=True)
class PointedAnswer:
    candidate_id: str
    kind: str
    entry_anchor: str
    record_anchor: str
    fields: tuple[tuple[str, tuple[str, ...]], ...]  # (field name, word IDs)


@dataclass(frozen=True)
class UnknownCitation:
    """An answer that cites a word the page does not have: no fact is built from it, but it was offered."""

    code: str
    kind: str
    word_ids: frozenset[str]  # the cited words the page does have
    record_anchor: str
    fields: tuple[tuple[str, tuple[str, ...]], ...] = ()  # each field's cited words, known or not


@dataclass(frozen=True)
class SweepAnswer:
    pointed: tuple[PointedAnswer, ...]
    unresolved: tuple[UnresolvedRegion, ...]
    refused: int  # answers about a region that was not asked
    unknown: tuple[UnknownCitation, ...] = ()


@cache
def _system() -> str:
    return (Path(__file__).parent / "prompts" / "t07s.txt").read_text()


def _closed(**properties: Any) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


def task_for(pack: MergedPack, max_tokens: int) -> AiTask:
    kinds = pack.fact_kinds()
    names = sorted({name for kind in kinds for name in kind.get("fields", {})})
    one_id = {"type": "string", "minLength": 1, "maxLength": _ID}
    anchor = {"type": ["string", "null"], "maxLength": _ID}
    cited = {"type": "array", "minItems": 1, "maxItems": _MAX_CITED, "items": one_id}
    region = _closed(
        candidate_id=one_id,
        has_fact={"type": "boolean"},
        kind={"enum": [*(k["key"] for k in kinds), None]},
        entry_anchor=anchor,
        record_anchor=anchor,
        fields={"type": "array", "maxItems": len(names), "items": _closed(name={"enum": names}, word_ids=cited)},
    )
    return AiTask(
        task_id=TASK_ID,
        prompt_version=PROMPT_VERSION,
        model=MODEL_ROLE,
        system=_system(),
        schema=_closed(regions={"type": "array", "maxItems": _MAX_ANSWERS, "items": region}),
        max_tokens=max_tokens,
    )


def _line(candidate: Candidate) -> str:
    parts = [candidate.candidate_id, "words " + " ".join(candidate.word_ids), "looks " + " ".join(candidate.classes)]
    if candidate.kinds:
        parts.append("may be " + " ".join(candidate.kinds))
    if candidate.check:
        parts.append(f"check {candidate.check}")
    if candidate.context:
        parts.append(" ".join(f"{k}={v}" for k, v in sorted(candidate.context.items())))
    return " | ".join(parts)


def question(batch: Sequence[Candidate], page_text: str) -> str:
    return "\n".join([page_text, "", REGIONS_MARK, *(_line(c) for c in batch)])


def _pointed(
    answer: Mapping[str, Any],
    candidate: Candidate,
    fields_of: Mapping[str, Mapping[str, Any]],
    words: Mapping[str, PageWord],
) -> PointedAnswer | RegionReason:
    kind, entry, record = answer.get("kind"), answer.get("entry_anchor"), answer.get("record_anchor")
    if kind not in fields_of or entry not in words or record not in words:
        return "not_asked"
    fields = tuple((f["name"], tuple(f["word_ids"])) for f in answer.get("fields", []))
    if any(name not in fields_of[str(kind)] for name, _ in fields):
        return "not_asked"
    ids = [w for _, cited in fields for w in cited]
    if any(w not in words for w in ids) or not set(ids) & set(candidate.word_ids):  # must be about this region
        return "not_asked"
    if any(words[w].struck for w in ids):
        return "struck"
    return PointedAnswer(str(answer["candidate_id"]), str(kind), str(entry), str(record), fields)


def _unknown(
    answer: Mapping[str, Any], fields_of: Mapping[str, Mapping[str, Any]], words: Mapping[str, PageWord]
) -> UnknownCitation | None:
    kind, entry, record = answer.get("kind"), answer.get("entry_anchor"), answer.get("record_anchor")
    if kind not in fields_of:
        return None
    ids = [str(w) for f in answer.get("fields", []) for w in f["word_ids"]]
    if any(w not in words for w in ids):
        code = "unknown_word"
    elif any(a is not None and a not in words for a in (entry, record)):
        code = "anchor_not_offered"
    else:
        return None
    fields = tuple((str(f["name"]), tuple(str(w) for w in f["word_ids"])) for f in answer.get("fields", []))
    return UnknownCitation(code, str(kind), frozenset(w for w in ids if w in words), str(record), fields)


def read_answer(
    output: Mapping[str, Any] | None, batch: Sequence[Candidate], words: Sequence[PageWord], pack: MergedPack
) -> SweepAnswer:
    """A region left out, or answered in a way that cannot be used, is `not_asked`: never taken to hold no fact.

    A pointed answer does not mean its region is closed: it may cite only part of it. The caller must build the
    facts and then run `still_open`, whose result replaces `unresolved`."""
    by_id = {w.word_id: w for w in words}
    fields_of = {k["key"]: k.get("fields", {}) for k in pack.fact_kinds()}
    asked = {c.candidate_id for c in batch}
    answers = list((output or {}).get("regions", []))
    refused = sum(1 for a in answers if a.get("candidate_id") not in asked)
    pointed: list[PointedAnswer] = []
    unresolved: list[UnresolvedRegion] = []
    unknown: dict[UnknownCitation, None] = {}
    for candidate in batch:
        mine = [a for a in answers if a.get("candidate_id") == candidate.candidate_id]
        said = {bool(a.get("has_fact")) for a in mine}
        reason: RegionReason
        if not mine:
            reason = "not_asked"
        elif len(said) > 1:
            reason = "conflict"
        elif said == {False}:
            reason = "unreadable" if candidate.classes == ("low_confidence",) else "no_fact"
        else:
            read = [_pointed(a, candidate, fields_of, by_id) for a in mine]
            unknown.update(dict.fromkeys(u for a in mine if (u := _unknown(a, fields_of, by_id))))
            usable = list(dict.fromkeys(r for r in read if isinstance(r, PointedAnswer)))
            pointed += usable
            if all(isinstance(r, PointedAnswer) for r in read):
                continue
            reason = "struck" if "struck" in read else "not_asked"
        unresolved.append(UnresolvedRegion(candidate.word_ids, reason))
    return SweepAnswer(tuple(pointed), tuple(unresolved), refused, tuple(unknown))


def still_open(
    asked: Sequence[Candidate],
    answer: SweepAnswer,
    words: Sequence[PageWord],
    occurrences: Sequence[Occurrence],
    facts: Sequence[PointedFact],
    pack: MergedPack,
    rules: sweep.SweepRules,
) -> tuple[UnresolvedRegion, ...]:
    """The page's unresolved regions once `facts` (those already held and those built from `answer`) are in: the
    answer's own, with their reasons, and every other asked region that the sweep still raises on some of its words
    in the same occurrence."""
    raised = sweep.candidates(words, occurrences, facts, pack, rules)
    said = {r.word_ids for r in answer.unresolved}
    left = [
        UnresolvedRegion(c.word_ids, "unresolved_after_escalation")
        for c in asked
        if c.word_ids not in said
        and any(r.occurrence_id == c.occurrence_id and set(r.word_ids) & set(c.word_ids) for r in raised)
    ]
    return (*answer.unresolved, *left)
