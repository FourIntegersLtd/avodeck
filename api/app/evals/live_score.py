"""Scoring for the paid live check: counts and shares only, never a value (rule 6), and the compare
that fails when any accuracy metric of the second run is lower than the first's.
"""

from __future__ import annotations

import collections
import functools
from collections.abc import Mapping, Sequence
from typing import Any

from app.core.ai.provenance import atoms

# Expected-file fields that describe how a page was made, not something the pipeline extracts.
_NOT_FIELDS = {"handwritten", "messy", "setting", "chart", "planted", "issue_type"}
_ALIASES = {"clinician": "clinician_name"}
NOTHING_WORDS = {"null", "none", "n/a", "-", "unknown"}
# Field names that hold a measurement: like a mandatory field, what they say must be the expected fact's own.
_MEASURES = ("value", "unit")
_STRENGTH = "dose"  # a strength, or how to take it: held to the expected words only when it carries a missing figure
_STRENGTHS = "dose_unit"  # the pack's words that follow a figure in a strength or a count
_COUNTS = frozenset(  # of those, what is counted out rather than measured: "2 puffs" says no strength
    "tablet tablets tab tabs capsule capsules cap caps puff puffs drop drops sachet sachets patch patches spray sprays "
    "pessary suppository ampoule application spoonful".split()
)


def _share(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def _text(value: object) -> tuple[str, ...]:
    return tuple(atoms(str(value or "")))


def value_or_quote(wanted: Mapping[str, Any]) -> list[tuple[str, ...]]:
    """The texts that find an expected fact, as atoms: its value, then the words as printed."""
    texts = (_text(wanted.get("value")), _text(wanted.get("quote")))
    return list(dict.fromkeys(t for t in texts if t))


@functools.cache
def _pack_fields() -> tuple[frozenset[str], dict[str, tuple[str, ...]], dict[str, tuple[str, ...]], frozenset[str]]:
    """(names of date fields, each kind's mandatory fields, each kind's fields that name it, the kinds that take a
    strength), from the corpus's packs."""
    from app.core.packs import default_library
    from app.evals.extraction_live import CODES  # imports this module

    pack = default_library().combine(*CODES)
    rules = pack.extraction_rules()
    dated = {name for k in pack.fact_kinds() for name, kind in k["fields"].items() if kind == "date"}
    dated |= {key.partition(".")[2] for key, shape in rules.span_shapes.items() if shape == "date_like"}
    mandatory = {k: tuple(v) for k, v in rules.mandatory_fields.items()}
    named = {k: tuple(n for n in v if rules.span_shapes.get(f"{k}.{n}") == "words") for k, v in mandatory.items()}
    strengths = frozenset(str(k["key"]) for k in pack.fact_kinds() if _STRENGTH in k["fields"])
    return frozenset(dated), mandatory, named, strengths


@functools.cache
def _measures() -> frozenset[str]:
    """The units that make a figure a strength, from the corpus's packs."""
    from app.core.packs import default_library
    from app.evals.extraction_live import CODES

    terms = default_library().combine(*CODES).extraction_rules().sweep["terms"][_STRENGTHS]
    return frozenset(atom for term in terms for atom in atoms(term)) - _COUNTS


def _opens_with_strength(dose: tuple[str, ...]) -> bool:
    """Whether a dose that starts with a figure gives a strength there: a bare figure, a percentage, or a figure
    with a unit of measure. "1 tablet", "1-2 puffs" and "1 each morning" count."""
    if not _figure(dose[0]):
        return False
    after = next((atom for atom in dose if not _figure(atom) and atom not in {"to", "or"}), None)
    return after is None or after in _measures() or any("%" in atom for atom in dose)


def _figure(atom: str) -> bool:
    return any(c.isdigit() for c in atom)


def _needed(value: tuple[str, ...]) -> tuple[str, ...]:
    """The words a split answer must hold. A value that opens with a name and gives a strength ("name 5 unit form")
    may lose what follows the unit: the form or the packaging. Anything else is needed whole."""
    figures = [i for i, atom in enumerate(value) if _figure(atom)]
    if not figures or _figure(value[0]):
        return value
    unit = 0 if value[figures[-1]].endswith("%") else 1
    return value[: figures[-1] + 1 + unit]


def _said(fact: Mapping[str, Any]) -> tuple[dict[str, collections.Counter[str]], list[Any]]:
    """(the words of each field that is not a date or a yes/no, the printed dates)."""
    dated = _pack_fields()[0]
    have = {k: v for k, v in (fact.get("fields") or {}).items() if not isinstance(v, bool) and str(v or "").strip()}
    said = {k: collections.Counter(_text(v)) for k, v in have.items() if k not in dated}
    return said, [v for k, v in have.items() if k in dated]


def _allowed(wanted: Mapping[str, Any], printed: Sequence[Any]) -> collections.Counter[str]:
    """Every word the expected fact says, and the date the lane's fact was printed with."""
    allowed: collections.Counter[str] = collections.Counter()
    for text in (wanted.get("value"), wanted.get("quote"), *(wanted.get("fields") or {}).values(), *printed):
        if isinstance(text, str | int | float) and not isinstance(text, bool):
            allowed |= collections.Counter(_text(text))
    return allowed


def agrees(fact: Mapping[str, Any], wanted: Mapping[str, Any]) -> bool:
    """The strict rule: no field that names or measures contradicts the expected text, and the expected test or
    drug name is given."""
    _, mandatory, named, strengths = _pack_fields()
    kind = str(wanted["kind"])
    said, printed = _said(fact)
    allowed, value = _allowed(wanted, printed), _text(wanted.get("value"))
    if any(said[name] - allowed for name in {*mandatory.get(kind, ()), *_MEASURES} & said.keys()):
        return False
    dose = _text((fact.get("fields") or {}).get(_STRENGTH))
    if collections.Counter(dose) - allowed:  # instructions may say more; another strength may not
        units = {after for before, after in zip(value, value[1:], strict=False) if _figure(before)} - _COUNTS
        if _opens_with_strength(dose) or units.intersection(dose):
            return False
    names = named.get(kind, ())
    expected = [_text((wanted.get("fields") or {}).get(n)) for n in names]
    if not any(expected) and kind in strengths:  # the name is what is printed before the strength
        first = next((i for i, atom in enumerate(value) if _figure(atom)), None)
        expected = [value[:1] if first is None else value[:first]]
    given = sum((said[n] for n in names if n in said), collections.Counter())
    return not any(collections.Counter(words) - given for words in expected)


def split_fits(fact: Mapping[str, Any], wanted: Mapping[str, Any]) -> bool:
    """Whether a lane's fields, dates aside, say the expected fact: together they hold its value's words, and what
    names or measures it says nothing outside the expected value, printed words, own fields and printed date. Other
    fields (a range, a flag, a quantity, narrative) are not held against it, and count only when they are within."""
    mandatory = _pack_fields()[1]
    said, printed = _said(fact)
    allowed = _allowed(wanted, printed)
    value = _text(wanted.get("value"))
    figures = collections.Counter(a for a in value if _figure(a))
    names = {*mandatory.get(str(wanted["kind"]), ()), *_MEASURES}
    rest = sum((words for name, words in said.items() if name != _STRENGTH), collections.Counter())
    if figures - rest:
        names.add(_STRENGTH)
    together: collections.Counter[str] = collections.Counter()
    for name, words in said.items():
        within = not words - allowed
        if name in names and not within:
            return False
        if within:
            together += words
    quote = _text(wanted.get("quote"))  # what is printed: the value may say more than the page does
    return any(need and not collections.Counter(need) - together for need in (_needed(value), _needed(quote)))


def match_facts(
    found: Sequence[Mapping[str, Any]],
    truth: Sequence[Mapping[str, Any]],
    *,
    by_field: bool = False,
    strict: bool = True,
) -> tuple[list[tuple[Mapping[str, Any], Mapping[str, Any]]], list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """(matched pairs, missed truth, extra found): same page and kind, the found value equal to the
    expected value or to the words as printed, each expected fact once.

    `by_field` (a lane's facts): a fact's value there is every field's words joined, date and all, so one left
    unmatched by its value may then be matched by its fields other than its dates, taken together (`split_fits`).
    A lane's fact must also `agree` with the expected one unless `strict` is off (the lenient figure)."""
    index: dict[tuple[int, str, tuple[str, ...]], list[int]] = collections.defaultdict(list)
    for i, wanted in enumerate(truth):
        for text in value_or_quote(wanted):
            index[(int(wanted["page"]), str(wanted["kind"]), text)].append(i)
    used: set[int] = set()
    pairs: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []
    extra: list[Mapping[str, Any]] = []

    def holds(fact: Mapping[str, Any], i: int) -> bool:
        return not (by_field and strict) or agrees(fact, truth[i])

    def take(fact: Mapping[str, Any], value: Any) -> bool:
        key = (int(fact["page"]), str(fact["kind"]), _text(value))
        hit = next((i for i in index.get(key, []) if i not in used and holds(fact, i)), None)
        if hit is not None:
            used.add(hit)
            pairs.append((fact, truth[hit]))
        return hit is not None

    left = [fact for fact in found if not take(fact, fact.get("value"))]
    at: dict[tuple[int, str], list[int]] = collections.defaultdict(list)
    for i, wanted in enumerate(truth):
        at[int(wanted["page"]), str(wanted["kind"])].append(i)
    for fact in left:  # after every whole value, so fields never take what a value names
        here = at.get((int(fact["page"]), str(fact["kind"])), []) if by_field else []
        hit = next((i for i in here if i not in used and split_fits(fact, truth[i]) and holds(fact, i)), None)
        if hit is None:
            extra.append(fact)
        else:
            used.add(hit)
            pairs.append((fact, truth[hit]))
    return pairs, [t for i, t in enumerate(truth) if i not in used], extra


def _counts() -> dict[str, int]:
    return {"matched": 0, "missed": 0, "extra": 0}


def fact_metrics(found: Sequence[Mapping[str, Any]], truth: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    pairs, missed, extra = match_facts(found, truth)
    by_kind: dict[str, dict[str, int]] = collections.defaultdict(_counts)
    for name, rows in (("matched", [p[0] for p in pairs]), ("missed", missed), ("extra", extra)):
        for row in rows:
            by_kind[str(row["kind"])][name] += 1
    fields: dict[str, dict[str, int]] = collections.defaultdict(_counts)
    dates: dict[str, dict[str, int]] = collections.defaultdict(lambda: {"right": 0, "compared": 0})
    repeat = {"right": 0, "compared": 0}
    for got, wanted in pairs:
        have = {k: v for k, v in (got.get("fields") or {}).items() if isinstance(v, str) and v.strip()}
        want = {_ALIASES.get(k, k): v for k, v in (wanted.get("fields") or {}).items() if k not in _NOT_FIELDS}
        for name, value in want.items():
            fields[name]["matched" if _text(have.get(name)) == _text(value) else "missed"] += 1
        for name in have.keys() - want.keys():
            fields[name]["extra"] += 1
        if wanted.get("event_date"):
            score = dates[str(got.get("date_basis") or "none")]
            score["compared"] += 1
            score["right"] += str(got.get("event_date")) == str(wanted["event_date"])
        issue = (wanted.get("fields") or {}).get("issue_type")
        if issue:
            repeat["compared"] += 1
            repeat["right"] += (got.get("fields") or {}).get("repeat") is (str(issue).lower() == "repeat")
    return {"by_kind": dict(by_kind), "fields": dict(fields), "dates": dict(dates), "repeat": repeat}


def null_like(answers: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """How often the model wrote a word for "nothing" instead of leaving a value out, per field name."""
    seen: collections.Counter[str] = collections.Counter()

    def check(name: str, value: object) -> None:
        if isinstance(value, str) and value.strip().lower() in NOTHING_WORDS:
            seen[name] += 1

    for answer in answers:
        for fact in answer.get("facts") or []:
            check("value", fact.get("value"))
            for name, value in (fact.get("fields") or {}).items():
                check(str(name), value)
        for entry in answer.get("entries") or []:
            for name, value in entry.items():
                check(f"entry.{name}", value)
    return dict(seen)


def accuracy(
    facts: Mapping[str, Any],
    *,
    provenance: tuple[int, int],
    availability: tuple[int, int],
    references: tuple[int, int],
    pages_read: tuple[int, int],
) -> dict[str, float]:
    """The metrics compare holds to "no lower". Each pair is (right, out of)."""
    by_kind: Mapping[str, Mapping[str, int]] = facts["by_kind"]
    total = {name: sum(row[name] for row in by_kind.values()) for name in ("matched", "missed", "extra")}
    out: dict[str, float] = {
        "recall": _share(total["matched"], total["matched"] + total["missed"]),
        "precision": _share(total["matched"], total["matched"] + total["extra"]),
    }
    for kind, row in by_kind.items():
        if row["matched"] + row["missed"]:
            out[f"recall.{kind}"] = _share(row["matched"], row["matched"] + row["missed"])
            out[f"precision.{kind}"] = _share(row["matched"], row["matched"] + row["extra"])
    for name, row in facts["fields"].items():
        if row["matched"] + row["missed"]:
            out[f"field.{name}"] = _share(row["matched"], row["matched"] + row["missed"])
    for basis, score in facts["dates"].items():
        out[f"date.{basis}"] = _share(score["right"], score["compared"])
    for name, (right, whole) in (
        ("repeat", (facts["repeat"]["right"], facts["repeat"]["compared"])),
        ("provenance_pass_rate", provenance),
        ("availability_recall", availability),
        ("reference_recall", references),
        ("pages_read_share", pages_read),
    ):
        if whole:
            out[name] = _share(right, whole)
    return {name: round(value, 4) for name, value in sorted(out.items())}


def compare(
    before: Mapping[str, Any], after: Mapping[str, Any]
) -> tuple[list[tuple[str, float | None, float | None, str]], bool]:
    """Every metric side by side, and whether `after` passes: whole runs over the same pages, with no
    metric lower or missing."""
    a: Mapping[str, float] = before.get("accuracy") or {}
    b: Mapping[str, float] = after.get("accuracy") or {}
    table: list[tuple[str, float | None, float | None, str]] = []
    passed = (
        bool(a)
        and not before.get("partial")
        and not after.get("partial")
        and "first_call" not in before  # one batch answered is not a run to compare
        and "first_call" not in after
        and before.get("sample", {}).get("pages") == after.get("sample", {}).get("pages")
        and before.get("pages", {}).get("scored") == after.get("pages", {}).get("scored")
    )
    for name in sorted(set(a) | set(b)):
        old, new = a.get(name), b.get(name)
        worse = old is not None and (new is None or new < old - 1e-9)
        passed = passed and not worse
        table.append((name, old, new, "LOWER" if worse else "ok"))
    return table, passed
