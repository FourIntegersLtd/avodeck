"""The AI read of the entries no other search raised (T-07d, architecture 6.2 and 7, decision 0048): pure pieces, no
database.

- `task_for(pack, entries=, issues=)`: the task with its neutral prompt. For each entry and each confirmed issue the
  answer is a grade, and for the upper grades a reason key from the pack's list and one or two runs of word ids: there
  is no field a sentence could be written in (rule 1). The model is held to that shape; the answer is only refused as a
  whole when it is broken as a whole (`accepted_schema`), so that one wrong entry costs no other.
- `issue_groups(issues)`: at most `GROUP_SIZE` issues go in one request. `joined(reads)`: an entry's answers about the
  groups put together, which is only done once every group has answered for it.
- `batches(rows, pages)`: whole entries in page order, up to so many pages and `MAX_ENTRIES`.
- `request_text(issues, items, strip)`: the issues and the entries' words, identifiers taken out (rule 7).
- `checked(items, answer, reasons, issues)`: the entries answered as asked, each span written out as its word ids. A
  word that is not the entry's own (rule 2), an unknown key, a missing or repeated issue leaves that entry without an
  answer, which is never read as "no link". `structural(items, answer)`: the answer is wrong as a whole.
- `read_batch(ask, items, reasons, issues)`: asks. A broken answer is asked for once more; one cut off splits the
  batch; an entry answered wrongly is asked about alone, once. What still has no answer is `failed`.
- `raised(read)`: what a grade adds to the piles. The two upper grades raise the entry; the others add nothing, and
  no grade can take anything away.
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Literal, Protocol, cast

from app.core.ai.cell import EndpointNotAllowed, ModelNotAllowed
from app.core.ai.kit import AiTask, InvalidOutput, OutputTruncated
from app.core.errors import ProcessingPaused
from app.core.packs import MergedPack
from app.features.pipeline import extract
from app.features.pipeline.focus import Raise, Word

log = logging.getLogger(__name__)

TASK_ID = "T-07d"
PROMPT_VERSION = "2027-01-01.1"
MODEL_ROLE = "sonnet"
MAX_ENTRIES = 30  # entries in one call: keeps the answer well inside MAX_TOKENS
MAX_TOKENS = 8192
GROUP_SIZE = 10  # issues in one request (ninth review 6.4)
MAX_LINK_WORDS = 40  # words of one link, over both spans
WORD_ID = r"^p[1-9][0-9]{0,4}w[1-9][0-9]{0,4}$"

Grade = Literal["clear", "may", "none", "cannot_assess"]
RAISING: tuple[Grade, ...] = ("clear", "may")
UNRAISED: tuple[Grade, ...] = ("none", "cannot_assess")
GRADES: tuple[Grade, ...] = (*RAISING, *UNRAISED)
_STRENGTH: tuple[Grade, ...] = ("clear", "may", "cannot_assess", "none")  # an entry's grade is its strongest


@dataclass(frozen=True)
class Item:
    """One entry to ask about, with the words inside it."""

    entry_id: uuid.UUID
    page_id: uuid.UUID
    words: tuple[Word, ...]


@dataclass(frozen=True)
class IssueRead:
    """The answer about one issue: a grade, and for the upper two a reason key and the words of the spans."""

    grade: Grade
    reason_key: str | None = None
    word_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Read:
    """An answer that passed every check: ids and keys only. `grade`, `reason_key` and `word_ids` are those of the
    strongest issue; `issues` is in the order asked; `assessed` is every word the entry was asked about with."""

    entry_id: uuid.UUID
    grade: Grade
    reason_key: str | None
    word_ids: tuple[str, ...]
    issues: tuple[IssueRead, ...] = ()
    assessed: tuple[str, ...] = ()


@dataclass(frozen=True)
class BatchRead:
    """The entries of a batch that were answered. `failed`: those the model answered about wrongly, twice, or only
    with an answer cut off. `paused` is why the model could not be asked, if it could not. `asked`: the entries the
    model answered about, whatever came of it: those cost money. `unanswered`: the entries whose request cannot have
    reached the model. An entry in neither may have cost money."""

    reads: dict[uuid.UUID, Read]
    paused: str | None = None
    asked: frozenset[uuid.UUID] = frozenset()
    unanswered: frozenset[uuid.UUID] = frozenset()
    failed: frozenset[uuid.UUID] = frozenset()


# Why the kit pauses before the model has anything to answer.
NOT_SENT = frozenset({"cost_guard", "model_unavailable", "key_service_unreachable"})

Ask = Callable[[Sequence[Item]], Awaitable[Mapping[str, Any]]]


class _OnPage(Protocol):
    @property
    def page_id(self) -> uuid.UUID: ...


@cache
def _system() -> str:
    return (Path(__file__).parent / "prompts" / "t07d.txt").read_text()


def _object(**properties: Any) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


def _array(items: Any, least: int, most: int) -> dict[str, Any]:
    return {"type": "array", "minItems": least, "maxItems": most, "items": items}


def output_schema(pack: MergedPack, *, entries: int, issues: int) -> dict[str, Any]:
    """The shape for `entries` entries and `issues` issues (seventh review B.2). `oneOf` says which grades carry a
    reason and spans."""
    word = {"type": "string", "pattern": WORD_ID, "maxLength": 12}
    issue = {"enum": [f"i{n}" for n in range(1, issues + 1)]}
    link = _object(
        issue=issue,
        grade={"enum": list(RAISING)},
        reason={"enum": [reason.key for reason in pack.focus_raise_reasons()]},
        spans=_array(_object(**{"from": word, "to": word}), 1, 2),
    )
    result = {"oneOf": [_object(issue=issue, grade={"enum": list(UNRAISED)}), link]}
    entry = _object(entry={"enum": _labels(entries)}, issue_results=_array(result, issues, issues))
    return _object(results=_array(entry, entries, entries))


def accepted_schema(*, entries: int) -> dict[str, Any]:
    """The least an answer must be to be checked entry by entry (ninth review 6.5): every entry asked about, by a
    known label. What an entry says is the server's to check."""
    entry = {"type": "object", "required": ["entry"], "properties": {"entry": {"enum": _labels(entries)}}}
    return _object(results=_array(entry, entries, entries))


def task_for(
    pack: MergedPack, *, entries: int = MAX_ENTRIES, issues: int = GROUP_SIZE, max_tokens: int = MAX_TOKENS
) -> AiTask:
    return AiTask(
        task_id=TASK_ID,
        prompt_version=PROMPT_VERSION,
        model=MODEL_ROLE,
        system=_system(),
        schema=output_schema(pack, entries=entries, issues=issues),
        accepts=accepted_schema(entries=entries),
        max_tokens=max_tokens,
    )


def _label(n: int) -> str:
    return f"e{n}"


def _labels(entries: int) -> list[str]:
    return [_label(n) for n in range(1, entries + 1)]


def issue_groups[T](issues: Sequence[T], size: int = GROUP_SIZE) -> list[list[T]]:
    return [list(issues[at : at + size]) for at in range(0, len(issues), size)]


def batches[T: _OnPage](rows: Sequence[T], pages: int) -> list[list[T]]:
    out: list[list[T]] = []
    on: set[uuid.UUID] = set()
    for row in rows:
        if not out or len(out[-1]) >= MAX_ENTRIES or len(on | {row.page_id}) > pages:
            out.append([])
            on = set()
        out[-1].append(row)
        on.add(row.page_id)
    return out


def request_text(issues: Sequence[str], items: Sequence[Item], strip: Callable[[str], str]) -> str:
    """An entry is named by its place in the batch, never by its own id, and an issue by its place in its group."""
    listed = [f"- i{n}: {strip(' '.join(issue.split()))}" for n, issue in enumerate(issues, start=1)]
    parts = ["\n".join(["=== ISSUES ===", *listed])]
    for n, item in enumerate(items, start=1):
        words = [(w.word_id, w.text) for w in item.words]
        parts.append(f"=== ENTRY {_label(n)} ===\n{extract.page_text(words, strip(extract.plain_text(words)))}")
    return "\n\n".join(parts)


def _rows(items: Sequence[Item], answer: Mapping[str, Any]) -> dict[str, Mapping[str, Any]] | None:
    """The answer's entries by label, or None when it is broken as a whole: no list, an entry left out, named twice
    or not given."""
    found = answer.get("results")
    if not isinstance(found, list) or not all(isinstance(row, Mapping) for row in found):
        return None
    labels = [str(row.get("entry")) for row in found]
    if Counter(labels) != Counter(_labels(len(items))):
        return None
    return dict(zip(labels, found, strict=True))


def structural(items: Sequence[Item], answer: Mapping[str, Any]) -> bool:
    return _rows(items, answer) is None


def checked(
    items: Sequence[Item], answer: Mapping[str, Any], reasons: Collection[str], issues: int
) -> dict[uuid.UUID, Read]:
    rows = _rows(items, answer)
    if rows is None:
        return {}
    reads = [_read(item, rows[_label(n)], reasons, issues) for n, item in enumerate(items, start=1)]
    return {read.entry_id: read for read in reads if read is not None}


def _read(item: Item, row: Mapping[str, Any], reasons: Collection[str], issues: int) -> Read | None:
    results = row.get("issue_results")
    if row.keys() != {"entry", "issue_results"} or not isinstance(results, list):
        return None
    if not all(isinstance(r, Mapping) and isinstance(r.get("issue"), str) for r in results):
        return None
    by_issue = {r["issue"]: r for r in results}
    if len(results) != issues or by_issue.keys() != {f"i{n}" for n in range(1, issues + 1)}:
        return None
    at = {w.word_id: n for n, w in enumerate(item.words)}
    found = [_issue(by_issue[f"i{n}"], item, at, reasons) for n in range(1, issues + 1)]
    if any(one is None for one in found):
        return None
    return _entry_read(item.entry_id, cast("list[IssueRead]", found), tuple(at))


def _issue(
    row: Mapping[str, Any], item: Item, at: Mapping[str, int], reasons: Collection[str]
) -> IssueRead | None:
    grade = row.get("grade")
    if grade in UNRAISED:
        return IssueRead(grade) if row.keys() == {"issue", "grade"} else None
    if grade not in RAISING or row.keys() != {"issue", "grade", "reason", "spans"}:
        return None
    spans, reason = row["spans"], row["reason"]
    if not isinstance(reason, str) or reason not in reasons or not isinstance(spans, list) or not 1 <= len(spans) <= 2:
        return None
    inside: set[int] = set()
    for span in spans:
        if not isinstance(span, Mapping) or span.keys() != {"from", "to"}:
            return None
        first, last = at.get(str(span["from"])), at.get(str(span["to"]))
        if first is None or last is None or first > last:
            return None
        inside.update(range(first, last + 1))
    if len(inside) > MAX_LINK_WORDS:
        return None
    return IssueRead(grade, reason, tuple(item.words[n].word_id for n in sorted(inside)))


def _entry_read(entry_id: uuid.UUID, issues: Sequence[IssueRead], assessed: tuple[str, ...]) -> Read:
    strongest = min(issues, key=lambda one: _STRENGTH.index(one.grade))
    return Read(entry_id, strongest.grade, strongest.reason_key, strongest.word_ids, tuple(issues), assessed)


def joined(reads: Sequence[Read]) -> Read:
    """One entry's answers about each group of issues, in group order."""
    return _entry_read(reads[0].entry_id, [one for read in reads for one in read.issues], reads[0].assessed)


def raised(read: Read) -> Raise | None:
    if read.grade not in RAISING:
        return None
    return Raise(route="ai_read", reason_key=read.reason_key, word_ids=read.word_ids)


async def read_batch(ask: Ask, items: Sequence[Item], reasons: Collection[str], issues: int) -> BatchRead:
    """Never raises for a failed call: what has no answer is left out, and the caller counts it as not covered.

    A broken answer is asked for once more (`AiKit` has already done so when it raises `InvalidOutput`); one cut off
    splits the batch in two, each half sent once, and an entry cut off on its own fails; an entry answered wrongly is
    asked about alone, once. `asked` holds the entries the model answered about, also when the answer was invalid or
    cut off. The others are `unanswered` only when the request was stopped before it was sent (`NOT_SENT`, or a model
    or endpoint that is not this cell's). Any other failure may have been paid for: a timeout and a dropped connection
    arrive as `service_busy`, and a refusal can come after a reply."""
    reads: dict[uuid.UUID, Read] = {}
    asked: set[uuid.UUID] = set()
    failed: set[uuid.UUID] = set()
    wrong: list[Item] = []  # answered, but not as asked: asked about alone

    async def send(batch: Sequence[Item], *, again: bool, alone: bool) -> None:
        ids = {item.entry_id for item in batch}
        try:
            answer = await ask(batch)
        except OutputTruncated:
            asked.update(ids)
            if len(batch) == 1:
                failed.update(ids)
                return
            half = (len(batch) + 1) // 2
            for part in (batch[:half], batch[half:]):
                await send(part, again=again, alone=alone)
            return
        except InvalidOutput:
            asked.update(ids)
            failed.update(ids)
            return
        asked.update(ids)
        if structural(batch, answer):
            if again:
                await send(batch, again=False, alone=alone)
            else:
                failed.update(ids)
            return
        reads.update(checked(batch, answer, reasons, issues))
        for item in batch:
            if item.entry_id not in reads:
                if alone:
                    failed.add(item.entry_id)
                else:
                    wrong.append(item)

    paused, unsent = None, frozenset[uuid.UUID]()
    try:
        if items:
            await send(items, again=True, alone=False)
        while wrong:
            await send([wrong.pop(0)], again=False, alone=True)
    except ProcessingPaused as why:
        paused = why.reason
        if why.reason in NOT_SENT:
            unsent = frozenset(item.entry_id for item in items) - asked
    except Exception as exc:
        log.warning("a batch of entries has no AI read: %s", type(exc).__name__)
        if isinstance(exc, ModelNotAllowed | EndpointNotAllowed):
            unsent = frozenset(item.entry_id for item in items) - asked
    return BatchRead(reads, paused, frozenset(asked), unsent, frozenset(failed))
