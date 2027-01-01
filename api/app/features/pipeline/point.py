"""The answer shape in which the model points at words and the server reads the values (decision 0049 rule 1):
pure pieces, no database, no model call.

- `page_schema`, `output_schema`, `task_for`: T-07b's shape with anchors and per-field word IDs in place of the
  written value. `value` is in the schema only for handwriting, or when the pack lists a field whose value is not
  a span; there are no printed dates.
- `page_text`: the identifier-stripped page, one word per line, with the anchors on offer marked.
- `unmarked`: that text without the marks, which is what `masked.Masked` must be given.
- `read_page`: one page's answer turned into facts. Every value comes from the cited words and passes
  `provenance.check`; what does not is refused with a fixed code, never with page text (rules 2 and 6).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Protocol

from app.core.ai import pii, provenance
from app.core.ai.kit import AiTask
from app.core.packs import MergedPack
from app.features.pipeline import dates, extract
from app.features.pipeline.lane_types import FieldValue, Occurrence, PageWord, PointedFact

PROMPT_VERSION = "2027-01-01.1"
ANCHOR_MARK = "> "
_PLACEHOLDER = re.compile(r"\[([A-Z][A-Z_]*)_\d+\]")  # what `pii.strip` puts in place of an identifier


class Rules(Protocol):
    """The slots of the pack's extraction rules (P1e) that reading an answer uses."""

    @property
    def mandatory_fields(self) -> Mapping[str, Sequence[str]]: ...
    @property
    def value_is_not_a_span(self) -> Sequence[str]: ...
    @property
    def span_shapes(self) -> Mapping[str, str]: ...


@dataclass(frozen=True)
class PointResult:
    facts: tuple[PointedFact, ...]
    refused: int  # facts and fields refused
    struck: int  # facts and fields dropped for a crossed-out word
    codes: tuple[str, ...]  # why: distinct fixed codes, in order of first appearance


@cache
def _system() -> str:
    return (Path(__file__).parent / "prompts" / "t07p.txt").read_text()


def _string(length: int) -> dict[str, Any]:
    return {"type": "string", "minLength": 1, "maxLength": length}


def page_schema(pack: MergedPack, rules: Rules | None = None, *, handwriting: bool = False) -> dict[str, Any]:
    """One page's answer shape: `extract.page_schema` with pointed facts and no printed dates."""
    base = extract.page_schema(pack)
    old = base["properties"]["facts"]["items"]["properties"]
    ids = old["word_ids"]
    kinds = pack.fact_kinds()
    names = sorted({name for kind in kinds for name in kind.get("fields", {})})
    item: dict[str, Any] = {"name": {"enum": names}, "word_ids": ids}
    if any(t == "boolean" for kind in kinds for t in kind.get("fields", {}).values()):
        item["yes"] = {"type": "boolean"}
    if handwriting or (rules is not None and rules.value_is_not_a_span):
        item["value"] = _string(old["value"]["maxLength"])
    field = {"type": "object", "additionalProperties": False, "required": ["name", "word_ids"], "properties": item}
    fact = {
        "kind": old["kind"],
        "clinician_role": old["clinician_role"],
        "entry_anchor": _string(40),
        "record_anchor": _string(40),
        "fields": {"type": "array", "maxItems": max(len(names), 1), "items": field},
    }
    properties = {name: shape for name, shape in base["properties"].items() if name != "printed_dates"}
    properties["facts"] = {
        **properties["facts"],
        "items": {"type": "object", "additionalProperties": False, "required": list(fact), "properties": fact},
    }
    return {**base, "required": list(properties), "properties": properties}


def output_schema(pack: MergedPack, rules: Rules | None = None, *, handwriting: bool = False) -> dict[str, Any]:
    """`extract.output_schema`'s batch wrapper around this module's `page_schema`."""
    whole = extract.output_schema(pack)
    pages = whole["properties"]["pages"]
    page = page_schema(pack, rules, handwriting=handwriting)
    page = {
        **page,
        "required": ["page_no", *page["required"]],
        "properties": {"page_no": pages["items"]["properties"]["page_no"], **page["properties"]},
    }
    return {**whole, "properties": {"pages": {**pages, "items": page}}}


def task_for(
    pack: MergedPack,
    max_tokens: int = extract.BATCH_MAX_TOKENS,
    rules: Rules | None = None,
    *,
    handwriting: bool = False,
) -> AiTask:
    return AiTask(
        task_id=extract.TASK_ID,
        prompt_version=PROMPT_VERSION,
        model=extract.MODEL_ROLE,
        system=_system(),
        schema=output_schema(pack, rules, handwriting=handwriting),
        max_tokens=max_tokens,
        mends_labels=True,
    )


def page_text(words: Sequence[tuple[str, str]], stripped: str, occurrences: Sequence[Occurrence]) -> str:
    """`extract.page_text` (built from the identifier-stripped text only) with `> ` before each anchor. An anchor
    whose word was swallowed by a placeholder is offered on a line of its own, with no text.

    `masked.Masked` reads the ID as the first thing on a line, so give it `unmarked(...)` of this, never this."""
    shown = {line.partition(" ")[0]: line for line in extract.page_text(words, stripped).splitlines()}
    anchors = {o.occurrence_id for o in occurrences}
    lines: list[str] = []
    for word_id, _ in words:
        mark = ANCHOR_MARK if word_id in anchors else ""
        if word_id in shown:
            lines.append(mark + shown[word_id])
        elif mark:
            lines.append(mark + word_id)
    return "\n".join(lines)


def unmarked(sent: str) -> str:
    """`page_text` without its anchor marks and the anchors that stand alone: `extract.page_text`'s own text."""
    lines = (line.removeprefix(ANCHOR_MARK) for line in sent.split("\n"))
    return "\n".join(line for line in lines if " " in line)


def _masked_runs(words: Sequence[PageWord], sent: str) -> tuple[dict[str, tuple[str, ...]], set[str]]:
    """As `masked.Masked` reads it: a line with a placeholder stands for its word and every word up to the next
    line's. Returns each such word's run, and the words of runs that hide something other than a name."""
    place = {w.word_id: n for n, w in enumerate(words)}
    lines = [parts for line in unmarked(sent).split("\n") if (parts := line.partition(" "))[0] in place]
    ends = [place[word_id] for word_id, _, _ in lines[1:]] + [len(words)]
    runs: dict[str, tuple[str, ...]] = {}
    hidden: set[str] = set()
    for (word_id, _, shown), end in zip(lines, ends, strict=False):
        kinds = set(_PLACEHOLDER.findall(shown))
        if not kinds:
            continue
        run = tuple(w.word_id for w in words[place[word_id] : end])
        runs.update(dict.fromkeys(run, run))
        if kinds != {pii.NAME}:
            hidden.update(run)
    return runs, hidden


class _Refused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _shaped(shape: str | None, value: str, cited: Sequence[tuple[str, str]], pack: MergedPack) -> bool:
    if shape is None:
        return True
    if shape == "has_number":
        return any(char.isdigit() for char in value)
    if shape == "date_like":
        return bool(dates.find(cited, pack))
    if shape == "words":
        return any(char.isalpha() for char in value)
    return False  # a shape this code does not know is never waved through


class _Page:
    """One page's words, and what was refused while reading its answer."""

    def __init__(self, words: Sequence[PageWord], pack: MergedPack, rules: Rules, handwriting: bool, sent: str) -> None:
        self.pack, self.rules, self.handwriting = pack, rules, handwriting
        self.runs, self.hidden = _masked_runs(words, sent)
        self.words = {w.word_id: w.text for w in words}
        self.order = {w.word_id: n for n, w in enumerate(words)}
        self.struck = {w.word_id for w in words if w.struck}
        self.said = provenance.atoms(" ".join(w.text for w in words if not w.struck))
        self.refused = 0
        self.crossed_out = 0
        self.codes: dict[str, None] = {}

    def refuse(self, code: str) -> None:
        self.refused += 1
        self.codes[code] = None

    def drop_struck(self) -> None:
        self.crossed_out += 1
        self.codes[extract.CROSSED_OUT] = None

    def in_order(self, ids: Sequence[str]) -> tuple[str, ...]:
        return tuple(sorted(set(ids), key=self.order.__getitem__))

    def unmask(self, ids: Sequence[str]) -> tuple[str, ...]:
        """The cited words, a name placeholder standing for every word of the name. Any other identifier the model
        was not shown is refused: only names are put back (rule 7, `masked`)."""
        whole = self.in_order([w for i in ids for w in self.runs.get(i, (i,))])
        if self.hidden.intersection(whole):
            raise _Refused("masked_identifier")
        return whole

    def text(self, ids: Sequence[str]) -> str:
        return " ".join(" ".join(provenance.without_ignorable(self.words[i]).split()) for i in ids)

    def field(self, kind: str, kind_type: str, item: Mapping[str, Any]) -> FieldValue | None:
        """The field the cited words support, or None when it is refused or crossed out."""
        cited = [str(i) for i in item.get("word_ids") or []]
        if not cited:
            raise _Refused("no_words")
        if any(i not in self.words for i in cited):
            raise _Refused("unknown_word")
        ids = self.unmask(cited)
        if self.struck.intersection(ids):
            return None
        yes = item.get("yes")
        if (kind_type == "boolean") != isinstance(yes, bool):
            raise _Refused("wrong_shape")
        if isinstance(yes, bool):
            return FieldValue(yes, ids)
        path = f"{kind}.{item.get('name')}"
        given = item.get("value")
        written = isinstance(given, str) and (self.handwriting or path in self.rules.value_is_not_a_span)
        value = provenance.without_ignorable(str(given)).strip() if written else self.text(ids)
        try:
            provenance.check(value, ids, self.words)
        except provenance.ProvenanceError as exc:
            raise _Refused(exc.reason) from None
        if not _shaped(self.rules.span_shapes.get(path), value, [(i, self.words[i]) for i in ids], self.pack):
            raise _Refused("wrong_shape")
        return FieldValue(value, ids)

    def value(self, ids: Sequence[str]) -> str:
        """The fact's words as one value. Its fields may be apart on the page, so each unbroken run of them is
        checked against the page by itself."""
        runs: list[list[str]] = []
        for word_id in ids:
            if runs and self.order[word_id] == self.order[runs[-1][-1]] + 1:
                runs[-1].append(word_id)
            else:
                runs.append([word_id])
        said = [run for run in runs if provenance.atoms(self.text(run))]
        if not said:
            raise _Refused("empty_value")
        try:
            for run in said:
                provenance.check(self.text(run), run, self.words)
        except provenance.ProvenanceError as exc:
            raise _Refused(exc.reason) from None
        return self.text(ids)

    def role(self, given: Any) -> str | None:
        """The model's role label, kept only when the page prints those words."""
        if not isinstance(given, str):
            return None
        wanted = [] if provenance.has_hidden_characters(given) else provenance.atoms(given)
        if wanted and provenance.contains_whole(self.said, wanted):
            return given
        self.codes["role_not_printed"] = None
        return None


def _apart(
    page: _Page,
    kind: str,
    types: Mapping[str, Any],
    fields: dict[str, FieldValue],
    record: Occurrence,
    where: Mapping[str, Occurrence],
    anchored: set[str],
) -> None:
    """Compares a fact's fields with its record. A date is often printed elsewhere; any other field must agree.

    Refuses the fact when no cited word is in the record. A field wholly in another occurrence is coded, and left
    out when it is one that must not be borrowed from another record (a shaped or mandatory one). A heading, a line
    above the record with no number that no fact is anchored on, is no record of its own."""
    within = set(record.word_ids)
    undated = {name: f for name, f in fields.items() if types[name] != "date"}
    if fields and not any(within.intersection(f.word_ids) for f in (undated or fields).values()):
        raise _Refused("anchor_mismatch")

    def heading(other: Occurrence) -> bool:
        above = page.order[other.occurrence_id] < page.order[record.occurrence_id]
        numbered = any(char.isdigit() for i in other.word_ids for char in page.words[i])
        return above and not numbered and other.occurrence_id not in anchored

    for name, found in undated.items():
        others = [where[i] for i in found.word_ids if i in where]
        if within.intersection(found.word_ids) or all(map(heading, others)):
            continue
        if f"{kind}.{name}" in page.rules.span_shapes or name in page.rules.mandatory_fields.get(kind, ()):
            page.refuse("other_record")
            del fields[name]
        else:
            page.codes["field_elsewhere"] = None


def read_page(
    answer: Mapping[str, Any],
    words: Sequence[PageWord],
    occurrences: Sequence[Occurrence],
    pack: MergedPack,
    rules: Rules,
    answer_id: str,
    *,
    handwriting: bool = False,
    sent: str = "",
) -> PointResult:
    """One page's answer (`page_schema`) as facts. `handwriting` says the page was sent as handwriting, so a
    written `value` is read; it must still be found in the cited words. `sent` is the `page_text` the model was
    shown, without any header of the page before: pass it whenever identifiers were stripped, or a placeholder
    the model cites is not known to be one."""
    page = _Page(words, pack, rules, handwriting, sent)
    kinds = {k["key"]: k.get("fields", {}) for k in pack.fact_kinds()}
    offered = {o.occurrence_id: o for o in occurrences}
    where = {i: o for o in occurrences for i in o.word_ids}
    anchored = {str(f.get("record_anchor")) for f in answer.get("facts") or []}
    facts: list[PointedFact] = []
    for item in answer.get("facts") or []:
        kind, entry, record = item.get("kind"), item.get("entry_anchor"), item.get("record_anchor")
        if kind not in kinds:
            page.refuse("unknown_kind")
            continue
        if record not in offered or entry not in offered:
            page.refuse("anchor_not_offered")
            continue
        fields: dict[str, FieldValue] = {}
        named: set[str] = set()
        for given in item.get("fields") or []:
            name = given.get("name")
            if name not in kinds[kind]:
                page.refuse("unknown_field")
                continue
            if name in named:
                page.refuse("repeated_field")
                continue
            named.add(name)
            try:
                read = page.field(kind, str(kinds[kind][name]), given)
            except _Refused as exc:
                page.refuse(exc.code)
                continue
            if read is None:
                page.drop_struck()
            else:
                fields[name] = read
        try:
            _apart(page, kind, kinds[kind], fields, offered[record], where, anchored)
            cited = [i for f in fields.values() for i in f.word_ids]
            ids = page.in_order(cited) or page.unmask([i for i in offered[record].word_ids if i not in page.struck])
            if not ids:
                page.drop_struck()
                continue
            value = page.value(ids)
        except _Refused as exc:
            page.refuse(exc.code)
            continue
        facts.append(
            PointedFact(
                kind=kind,
                entry_anchor=entry,
                occurrence_id=record,
                fields=fields,
                value=value,
                word_ids=ids,
                clinician_role=page.role(item.get("clinician_role")),
                answer_ids=(answer_id,),
                incomplete=any(name not in fields for name in rules.mandatory_fields.get(kind, ())),
            )
        )
    return PointResult(tuple(facts), page.refused, page.crossed_out, tuple(page.codes))
