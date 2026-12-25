"""The AI read of the entries no other search raised (T-07d, architecture 6.2 and 7, decision 0048): pure pieces, no
database.

- `task_for(pack)`: the task with its neutral prompt. The answer is a grade and a reason key from closed lists and word
  ids for each entry: there is no field a sentence could be written in (rule 1).
- `batches(rows, pages)`: whole entries in page order, up to so many pages and `MAX_ENTRIES`.
- `request_text(issues, items, strip)`: the issues and the entries' words, identifiers taken out (rule 7).
- `checked(items, answer, reasons)`: the entries answered as asked. A word that is not the entry's own (rule 2), an
  unknown key, a missing or doubled entry leaves that entry without a grade, which is never read as "no link".
- `read_batch(ask, items, reasons)`: asks, and asks once more about what was answered wrongly or not at all.
- `raised(read)`: what a grade adds to the piles. The two upper grades raise the entry; the lowest adds nothing, and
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
from app.core.ai.kit import AiTask, InvalidOutput
from app.core.errors import ProcessingPaused
from app.core.packs import MergedPack
from app.features.pipeline import extract
from app.features.pipeline.focus import Raise, Word

log = logging.getLogger(__name__)

TASK_ID = "T-07d"
PROMPT_VERSION = "2026-12-23.1"
MODEL_ROLE = "sonnet"
MAX_ENTRIES = 30  # entries in one call: keeps the answer well inside MAX_TOKENS
MAX_TOKENS = 8192
_CITED = 12  # word ids for one entry
_WORD_ID = r"^[A-Za-z]+[0-9]+([A-Za-z]+[0-9]+)*$"
_FIELDS = frozenset({"entry", "grade", "reason", "word_ids"})

Grade = Literal["clear", "may", "none"]
RAISING: tuple[Grade, ...] = ("clear", "may")
GRADES: tuple[Grade, ...] = (*RAISING, "none")


@dataclass(frozen=True)
class Item:
    """One entry to ask about, with the words inside it."""

    entry_id: uuid.UUID
    page_id: uuid.UUID
    words: tuple[Word, ...]


@dataclass(frozen=True)
class Read:
    """An answer that passed every check: ids and keys only."""

    entry_id: uuid.UUID
    grade: Grade
    reason_key: str | None
    word_ids: tuple[str, ...]


@dataclass(frozen=True)
class BatchRead:
    """The entries of a batch that were answered. `paused` is why the model could not be asked, if it could not.
    `asked`: the entries the model answered about, whatever came of it: those cost money. `unanswered`: the entries
    whose request cannot have reached the model. An entry in neither may have cost money."""

    reads: dict[uuid.UUID, Read]
    paused: str | None = None
    asked: frozenset[uuid.UUID] = frozenset()
    unanswered: frozenset[uuid.UUID] = frozenset()


# Why the kit pauses before the model has anything to answer.
NOT_SENT = frozenset({"cost_guard", "model_unavailable", "key_service_unreachable"})

Ask = Callable[[Sequence[Item]], Awaitable[Mapping[str, Any]]]


class _OnPage(Protocol):
    @property
    def page_id(self) -> uuid.UUID: ...


@cache
def _system() -> str:
    return (Path(__file__).parent / "prompts" / "t07d.txt").read_text()


def output_schema(pack: MergedPack) -> dict[str, Any]:
    entry = {
        "type": "object",
        "additionalProperties": False,
        "required": ["entry", "grade", "reason", "word_ids"],
        "properties": {
            "entry": {"enum": [_label(n) for n in range(1, MAX_ENTRIES + 1)]},
            "grade": {"enum": list(GRADES)},
            "reason": {"enum": [*(reason.key for reason in pack.focus_raise_reasons()), None]},
            "word_ids": {
                "type": "array",
                "maxItems": _CITED,
                "items": {"type": "string", "pattern": _WORD_ID, "maxLength": 40},
            },
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["entries"],
        "properties": {"entries": {"type": "array", "maxItems": MAX_ENTRIES, "items": entry}},
    }


def task_for(pack: MergedPack) -> AiTask:
    return AiTask(
        task_id=TASK_ID,
        prompt_version=PROMPT_VERSION,
        model=MODEL_ROLE,
        system=_system(),
        schema=output_schema(pack),
        max_tokens=MAX_TOKENS,
    )


def _label(n: int) -> str:
    return f"e{n}"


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
    """An entry is named by its place in the batch, never by its own id."""
    parts = ["\n".join(["=== ISSUES ===", *(f"- {strip(' '.join(issue.split()))}" for issue in issues)])]
    for n, item in enumerate(items, start=1):
        words = [(w.word_id, w.text) for w in item.words]
        parts.append(f"=== ENTRY {_label(n)} ===\n{extract.page_text(words, strip(extract.plain_text(words)))}")
    return "\n\n".join(parts)


def checked(items: Sequence[Item], answer: Mapping[str, Any], reasons: Collection[str]) -> dict[uuid.UUID, Read]:
    by_label = {_label(n): item for n, item in enumerate(items, start=1)}
    rows = [row for row in answer.get("entries", ()) if isinstance(row, Mapping)]
    times = Counter(str(row.get("entry")) for row in rows)
    if not times.keys() <= by_label.keys():
        return {}  # it speaks of an entry it was not given: nothing in it can be trusted to be about the right one
    reads = [_read(by_label[str(row["entry"])], row, reasons) for row in rows if times[str(row["entry"])] == 1]
    return {read.entry_id: read for read in reads if read is not None}


def _read(item: Item, row: Mapping[str, Any], reasons: Collection[str]) -> Read | None:
    if row.keys() != _FIELDS or row["grade"] not in GRADES:
        return None
    grade = cast(Grade, row["grade"])
    if grade not in RAISING:
        return Read(item.entry_id, grade, None, ())
    word_ids = tuple(dict.fromkeys(row["word_ids"] or ()))
    if row["reason"] not in reasons or not word_ids or not set(word_ids) <= {w.word_id for w in item.words}:
        return None
    return Read(item.entry_id, grade, row["reason"], word_ids)


def raised(read: Read) -> Raise | None:
    if read.grade not in RAISING:
        return None
    return Raise(route="ai_read", reason_key=read.reason_key, word_ids=read.word_ids)


async def read_batch(ask: Ask, items: Sequence[Item], reasons: Collection[str]) -> BatchRead:
    """Never raises for a failed call: what has no answer is left out, and the caller counts it as not covered. An
    answer the schema refused was already asked for twice (`AiKit`), so it is not asked for again here. `asked` holds
    the entries the model answered about, also when the answer was invalid or cut off. The others are `unanswered`
    only when the request was stopped before it was sent (`NOT_SENT`, or a model or endpoint that is not this cell's).
    Any other failure may have been paid for: a timeout and a dropped connection arrive as `service_busy`, and a
    refusal can come after a reply."""
    reads: dict[uuid.UUID, Read] = {}
    asked: frozenset[uuid.UUID] = frozenset()
    for _ in range(2):
        waiting = [item for item in items if item.entry_id not in reads]
        if not waiting:
            break
        ids = {item.entry_id for item in waiting}
        try:
            answer = await ask(waiting)
            asked |= ids
            reads |= checked(waiting, answer, reasons)
        except ProcessingPaused as why:
            unsent = ids - asked if why.reason in NOT_SENT else set()
            return BatchRead(reads, paused=why.reason, asked=asked, unanswered=frozenset(unsent))
        except Exception as exc:
            log.warning("a batch of entries has no AI read: %s", type(exc).__name__)
            if isinstance(exc, InvalidOutput):
                asked |= ids
            if isinstance(exc, ModelNotAllowed | EndpointNotAllowed):
                return BatchRead(reads, asked=asked, unanswered=frozenset(ids - asked))
            break
    return BatchRead(reads, asked=asked)
