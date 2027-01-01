"""Why a recorded run ends with fewer facts than the expected file holds, and which of ADR 0049's
escalation signals would have fired for each miss (pipeline v4 package P0a).

Pure functions over three things: the run file `recorded_run.py` writes, the expected facts, and a
`Rules` made from the packs (`rules_from_pack`), so no word list or fact kind is written here (rule 11).
Nothing here prints or returns page text or a fact's value (rule 6): the report holds counts, kinds and
page numbers only.

A fact printed more than once on a page is looked for at its own printing (`occurrences`). A run marked
`recorded` (the default) replayed recordings: what those cannot show is reported as not measurable.

The run file, per page (`detail[str(page)]`): `words` (`id`, `text`, `struck`, `conf`), `answers` (the
T-07b answers in the order asked: `origin` first, coverage or retry, and `facts` with `kind`, `value`,
`word_ids`, `status` kept, refused or struck), `stood` (the index of the answer the job kept), `copy`,
`reason` (the coverage reason stored), `unreadable`, `handwriting`, and the router's own numbers: `entry_share`,
`open_regions`, and each answer's `sound` and `faulted` counts. `facts` holds the stored facts.

A cause is assigned to each miss once, in this order: the page was set aside as a copy; no answer named
the fact; the answer that stood was refused for provenance or dropped as struck; the answer that stood
lacks a fact an earlier answer had (a coverage retry, or any later answer); the answer held the fact twice
and storing kept it once; a stored fact of the same kind differs so the score cannot match it; otherwise
other. On recordings, "no answer named the fact" means the recording lacks it: the recordings are written
from the expected facts, so the causes that need a live model are reported as not measurable.
"""

from __future__ import annotations

import collections
import functools
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.ai import mask
from app.core.ai.provenance import atoms
from app.evals import live_score
from app.features.pipeline import coverage, lanes

ABSENT = "absent_from_recording"
REJECTED = "rejected_by_provenance"
STRUCK = "dropped_as_struck"
REPLACED = "replaced_by_later_answer"
COVERAGE_RETRY = "lost_in_coverage_retry"
COPY = "page_skipped_as_copy"
MERGED = "merged_as_duplicate"
NOT_MATCHED = "found_not_matched_by_score"
OTHER = "other"
CAUSES = (ABSENT, REJECTED, STRUCK, REPLACED, COVERAGE_RETRY, COPY, MERGED, NOT_MATCHED, OTHER)
LABELS = {
    ABSENT: "absent from the recording",
    REJECTED: "rejected by provenance",
    STRUCK: "dropped as struck",
    REPLACED: "replaced by a later answer",
    COVERAGE_RETRY: "lost in the coverage retry",
    COPY: "page skipped as a copy",
    MERGED: "merged with another fact as a duplicate",
    NOT_MATCHED: "found but not matched by the score",
    OTHER: "other",
}
# Causes the recordings cannot show; never entered as zero.
NOT_MEASURABLE = {
    "the model never named the fact (live)": "the recordings are written from the expected facts",
    "truncated output": "a recording is never cut off",
    "schema violation and provider error": "a recording always answers",
}
# Signals a recorded run cannot show; left out of the observability figure for one.
SIGNALS_NOT_ON_RECORDINGS = {
    "coverage_below_floor": "the recorded entries span only each fact's own words, so coverage is low by construction",
}

SIGNALS = (
    "provenance_rejection",
    "coverage_below_floor",
    "refusal_on_fact_region",
    "words_cited_by_nothing",
    "words_cited_by_wrong_fact",
    "filled_row_without_fact",
    "narrative_candidate",
    "high_stakes_visible",
    "handwriting_or_low_confidence",
)
SIGNAL_LABELS = {
    "provenance_rejection": "provenance rejection above the share limit",
    "coverage_below_floor": "coverage below the floor (no facts or low coverage stored)",
    "refusal_on_fact_region": "a refusal on a region that holds the fact",
    "words_cited_by_nothing": "the expected words cited by nothing",
    "words_cited_by_wrong_fact": "the words cited by the wrong fact or field",
    "filled_row_without_fact": "a filled result or medication row with no fact",
    "narrative_candidate": "a narrative-class candidate",
    "high_stakes_visible": "a high-stakes kind visible in the page words",
    "handwriting_or_low_confidence": "handwriting or low OCR confidence",
}
STATUSES = ("kept", "refused", "struck")
Fits = Callable[[int, Mapping[str, Any]], bool]
COVERAGE_REASONS = frozenset({"no_facts", "low_coverage"})  # `coverage.reason_for`'s codes


@dataclass(frozen=True)
class Rules:
    """What the signals need from the packs. `None` means the pack holds no such data yet: the signal is
    reported as not computable, never as false."""

    row_kinds: frozenset[str] | None = None  # fact kinds that are a result or medication row
    narrative_words: frozenset[str] | None = None  # pack narrative vocabulary (none exists yet)
    high_stakes_words: frozenset[str] | None = None  # pack high-stakes vocabulary (none exists yet)
    vocabulary: frozenset[str] = frozenset()  # pack words that make a token fact-like besides figures
    low_confidence: float = mask.MIN_CONFIDENCE
    max_rejected_share: float = 0.2  # ADR 0049 `LANE_MAX_REJECTED_SHARE` default


def rules_from_pack(pack: Any) -> Rules:
    """Row kinds from the pack's result and drug rules, and as vocabulary its one-word result and focus topic
    terms. The pack holds no narrative or high-stakes word lists yet (P1e adds them), so those stay `None`."""
    facts = pack.focus_rule_facts()
    kinds = {x.fact_kind for x in (facts.results, facts.drugs) if x is not None}
    terms = [t for group in pack.result_groups() for t in group["terms"]]
    terms += [t for topic in pack.focus_topics() for t in [*topic["terms"], *topic["abbreviations"]]]
    return Rules(
        row_kinds=frozenset(kinds) if kinds else None,
        vocabulary=frozenset(found[0] for found in (atoms(str(t)) for t in terms) if len(found) == 1),
    )


@dataclass(frozen=True)
class Miss:
    index: int
    page: int
    kind: str
    cause: str
    fact: Mapping[str, Any] = field(repr=False)
    at: tuple[str, ...] = field(default=(), repr=False)  # the words of this fact's own printing; () if not found


@dataclass(frozen=True)
class AnnotationError:
    page: int
    kind: str
    reason: str
    handwriting: bool = False  # the page has handwriting or could not be read


def _detail(run: Mapping[str, Any], page: int) -> Mapping[str, Any]:
    return run.get("detail", {}).get(str(page)) or {}


def _value(fact: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(atoms(str(fact.get("value") or "")))


def _names(fact: Mapping[str, Any], wanted: Mapping[str, Any]) -> bool:
    return str(fact.get("kind")) == str(wanted["kind"]) and _value(fact) in live_score.value_or_quote(wanted)


def _standing(detail: Mapping[str, Any]) -> Sequence[Mapping[str, Any]]:
    answers = detail.get("answers") or []
    return answers[int(detail.get("stood") or 0)]["facts"] if answers else []


def _runs(words: Sequence[Mapping[str, Any]], target: tuple[str, ...], *, struck: bool = False) -> list[list[str]]:
    """The word IDs of each separate run of words whose atoms are `target`, in reading order."""
    flat: list[tuple[str, str]] = []
    for w in words:
        if w.get("struck") and not struck:
            continue
        flat += [(a, str(w["id"])) for a in atoms(str(w["text"]))]
    n, i, found = len(target), 0, []
    while i <= len(flat) - n:
        if all(flat[i + j][0] == target[j] for j in range(n)):
            found.append(list(dict.fromkeys(wid for _, wid in flat[i : i + n])))
            i += n
        else:
            i += 1
    return found


def locate(words: Sequence[Mapping[str, Any]], fact: Mapping[str, Any], *, struck: bool = False) -> list[str]:
    """Word IDs of the first run of words whose atoms are the fact's value or quote. Crossed-out words count
    only with `struck=True`."""
    for target in live_score.value_or_quote(fact):
        if found := _runs(words, target, struck=struck):
            return found[0]
    return []


def occurrences(run: Mapping[str, Any], expected: Sequence[Mapping[str, Any]]) -> list[tuple[str, ...]]:
    """For each expected fact, the words of the printing it stands for. Facts of one page, kind and text take the
    page's printings in turn, those the standing answer cites for them first, since the score matches the earliest
    of them; a fact printed fewer times than expected shares the last. () when no run of words holds it."""
    seen: collections.Counter[tuple[int, str, tuple[str, ...]]] = collections.Counter()
    out: list[tuple[str, ...]] = []
    for fact in expected:
        page, kind = int(fact["page"]), str(fact["kind"])
        detail = _detail(run, page)
        words = detail.get("words") or []
        target: tuple[str, ...] = ()
        runs: list[list[str]] = []
        for target in live_score.value_or_quote(fact):
            if runs := _runs(words, target):
                break
        if not runs:
            out.append(())
            continue
        cited = [set(f["word_ids"]) for f in _standing(detail) if f["status"] == "kept" and _names(f, fact)]
        runs.sort(key=lambda r: not any(ids & set(r) for ids in cited))  # stable: reading order within each half
        out.append(tuple(runs[min(seen[page, kind, target], len(runs) - 1)]))
        seen[page, kind, target] += 1
    return out


def _refused_here(
    f: Mapping[str, Any], fact: Mapping[str, Any], words: Sequence[Mapping[str, Any]], at: Collection[str]
) -> bool:
    """A refused fact is this one when it is of the same kind and cites these words, whatever its value (a wrong
    value is often why it was refused). One with the right value that cites none of the value's printings was
    refused for the words it cites, and counts too."""
    if f["status"] != "refused" or str(f.get("kind")) != str(fact["kind"]):
        return False
    cited = set(f["word_ids"])
    if cited & set(at):
        return True
    printings = {w for t in live_score.value_or_quote(fact) for r in _runs(words, t) for w in r}
    return _names(f, fact) and not cited & printings


def _claims(
    run: Mapping[str, Any], expected: Sequence[Mapping[str, Any]], at: Sequence[Collection[str]], missed: set[int]
) -> list[list[tuple[int, Mapping[str, Any]]]]:
    """The listings each expected fact answers for, as (answer index, listing). Within one answer a listing stands
    for one expected fact only, so a fact printed twice and listed once leaves the second printing with none.
    Facts the score found take a kept listing first. Each missed fact then takes a listing citing its own
    printing, and failing that a spare one of the same value: the recordings cite one printing for every repeat."""
    pages: dict[int, list[int]] = collections.defaultdict(list)
    for i, fact in enumerate(expected):
        pages[int(fact["page"])].append(i)
    out: list[list[tuple[int, Mapping[str, Any]]]] = [[] for _ in expected]
    for page, wanted in pages.items():
        detail = _detail(run, page)
        words = detail.get("words") or []
        for number, answer in enumerate(detail.get("answers") or []):
            left = list(answer.get("facts") or [])

            def names(i: int, f: Mapping[str, Any], words: Sequence[Mapping[str, Any]] = words) -> bool:
                if f["status"] == "refused":
                    return _refused_here(f, expected[i], words, at[i])
                return _names(f, expected[i])

            def own(i: int, f: Mapping[str, Any], names: Fits = names) -> bool:
                return bool(set(f["word_ids"]) & set(at[i])) and names(i, f)

            def kept(i: int, f: Mapping[str, Any], fits: Fits) -> bool:
                return f["status"] == "kept" and fits(i, f)

            found = [i for i in wanted if i not in missed]
            lost = [i for i in wanted if i in missed]
            passes: list[tuple[list[int], Fits]] = [
                (found, functools.partial(kept, fits=own)),
                (found, functools.partial(kept, fits=names)),
                (lost, own),
                (lost, names),
            ]
            for indexes, fits in passes:
                for i in indexes:
                    if any(n == number for n, _ in out[i]):
                        continue
                    can = [k for k, f in enumerate(left) if fits(i, f)]
                    if can:
                        best = min(can, key=lambda k: STATUSES.index(left[k]["status"]))
                        out[i].append((number, left.pop(best)))
    return out


def _stored_as_kept(f: Mapping[str, Any]) -> bool:
    """Kept by the router's reading and by the recorded job's, which drops a fact with any crossed-out word."""
    return f["status"] == "kept" and not f.get("dropped")


def _cause(run: Mapping[str, Any], fact: Mapping[str, Any], matches: Sequence[tuple[int, Mapping[str, Any]]]) -> str:
    page = int(fact["page"])
    detail = _detail(run, page)
    if detail.get("copy"):
        return COPY
    answers = detail.get("answers") or []
    stood = int(detail.get("stood") or 0)
    if not matches:
        return ABSENT
    here = [f for i, f in matches if i == stood]
    stored = [f for f in run["facts"] if int(f["page"]) == page and str(f["kind"]) == str(fact["kind"])]
    kept = [f for f in here if _stored_as_kept(f)]
    if kept:
        same = sum(1 for f in stored if _names(f, fact))
        listed = [f for f in _standing(detail) if _stored_as_kept(f) and _names(f, fact)]
        cited = collections.Counter((_value(f), frozenset(f["word_ids"])) for f in listed)
        if same and len(listed) > same and cited[_value(kept[0]), frozenset(kept[0]["word_ids"])] > 1:
            return MERGED
        if stored and not same:
            return NOT_MATCHED
        return OTHER
    if any(_stored_as_kept(f) for _, f in matches):
        origin = answers[stood].get("origin") if stood < len(answers) else None
        return COVERAGE_RETRY if origin == "coverage" else REPLACED
    if any(f["status"] == "refused" for _, f in matches):
        return REJECTED
    return STRUCK


def classify(run: Mapping[str, Any], expected: Sequence[Mapping[str, Any]]) -> list[Miss]:
    """One cause for each expected fact the score (`live_score.match_facts`) does not match."""
    _, missed, _ = live_score.match_facts(run["facts"], expected)
    order = {id(f): i for i, f in enumerate(expected)}
    at = occurrences(run, expected)
    claims = _claims(run, expected, at, {order[id(f)] for f in missed})
    out = []
    for f in missed:
        i = order[id(f)]
        cause = _cause(run, f, claims[i])
        out.append(Miss(index=i, page=int(f["page"]), kind=str(f["kind"]), cause=cause, fact=f, at=at[i]))
    return out


def count_by_cause(misses: Sequence[Miss]) -> dict[str, int]:
    counts = collections.Counter(m.cause for m in misses)
    return {c: counts.get(c, 0) for c in CAUSES}


def annotation_errors(run: Mapping[str, Any], expected: Sequence[Mapping[str, Any]]) -> list[AnnotationError]:
    """Expected facts whose value and quote are not one unbroken run of the page's words. This does not prove the
    expected file wrong: the reason says whether the words are there, crossed out, or not all found."""
    out = []
    for f in expected:
        detail = _detail(run, int(f["page"]))
        words = detail.get("words") or []
        if locate(words, f):
            continue
        live = {a for w in words if not w.get("struck") for a in atoms(str(w["text"]))}
        if locate(words, f, struck=True):
            reason = "only_struck_words"
        elif any(set(t) <= live for t in live_score.value_or_quote(f)):
            reason = "words_present_not_one_run"
        else:
            reason = "not_on_page"
        hand = bool(detail.get("handwriting") or detail.get("unreadable"))
        out.append(AnnotationError(int(f["page"]), str(f["kind"]), reason, hand))
    return out


def _over_share(answer: Mapping[str, Any], rules: Rules) -> bool:
    """The router's rejected share for one answer, on the counts the run stored; without them, from the statuses:
    each refused fact once, crossed-out ones not offered."""
    statuses = [f["status"] for f in answer.get("facts") or []]
    sound = answer.get("sound", statuses.count("kept"))
    faulted = answer.get("faulted", statuses.count("refused"))
    return lanes.over_rejected_share(sound, faulted, rules.max_rejected_share)


def _below_floor(detail: Mapping[str, Any]) -> bool:
    """The router's coverage check on the stored reason. A run file with no entry share or open regions for a
    page cannot show it was read, so `no_facts` then counts."""
    reason = detail.get("reason")
    share, regions = float(detail.get("entry_share") or 0.0), int(detail.get("open_regions") or 0)
    return reason in COVERAGE_REASONS and lanes.coverage_failed(reason, share, regions)


def signals_for(
    run: Mapping[str, Any], fact: Mapping[str, Any], rules: Rules, at: Collection[str] | None = None
) -> dict[str, bool | None]:
    """Each escalation signal for one expected fact: True, False, or None when the pack data it needs is missing.
    `at` is the words of the fact's own printing (`occurrences`); without it, the first printing."""
    detail = _detail(run, int(fact["page"]))
    words = detail.get("words") or []
    answers = detail.get("answers") or []
    at = set(locate(words, fact) if at is None else at)
    text = {str(w["id"]): str(w["text"]) for w in words}
    kept = [f for f in _standing(detail) if f["status"] == "kept"]
    cited = {w for f in kept if set(f["word_ids"]) & at for w in f["word_ids"]} & at
    uncited = bool(at) and not cited

    wrong = any(set(f["word_ids"]) & at and not _names(f, fact) for f in kept)
    conf = [float(w["conf"]) for w in words if w["id"] in at] or [float(w["conf"]) for w in words]
    low = bool(conf) and sum(conf) / len(conf) < rules.low_confidence
    page_words = {text[w].casefold() for w in text if not any(x["id"] == w and x.get("struck") for x in words)}
    return {
        "provenance_rejection": any(_over_share(a, rules) for a in answers),
        "coverage_below_floor": _below_floor(detail),
        "refusal_on_fact_region": any(
            f["status"] == "refused" and set(f["word_ids"]) & at for a in answers for f in a.get("facts") or []
        ),
        "words_cited_by_nothing": uncited,
        "words_cited_by_wrong_fact": wrong,
        "filled_row_without_fact": None
        if rules.row_kinds is None
        else uncited and str(fact["kind"]) in rules.row_kinds,
        "narrative_candidate": None
        if rules.narrative_words is None
        else any(text[w].casefold() in rules.narrative_words for w in at),
        "high_stakes_visible": None if rules.high_stakes_words is None else bool(page_words & rules.high_stakes_words),
        "handwriting_or_low_confidence": bool(detail.get("unreadable") or detail.get("handwriting") or low),
    }


def not_computable(rules: Rules) -> list[str]:
    probe = {"page": 0, "kind": "", "value": ""}
    found = signals_for({"detail": {}}, probe, rules)
    return [s for s in SIGNALS if found[s] is None]


def fact_like_token(
    run: Mapping[str, Any], fact: Mapping[str, Any], rules: Rules, at: Collection[str] | None = None
) -> bool:
    """Is there a token on the page the sweep could key on: a figure, or a pack vocabulary word, in the words
    holding the expected fact?"""
    page = _detail(run, int(fact["page"])).get("words") or []
    words = {str(w["id"]): str(w["text"]) for w in page}
    return any(
        any(ch.isdigit() for ch in words[w]) or any(a in rules.vocabulary for a in atoms(words[w]))
        for w in (locate(page, fact) if at is None else at)
    )


def cluster_pages(run: Mapping[str, Any], *, similar: float = 0.8, counts: float = 0.9) -> set[int]:
    """Pages with a near-identical layout to another page: their words, leaving out figures, overlap by at
    least `similar` (Jaccard) and their word counts are within `counts` of each other."""
    sig: dict[int, tuple[frozenset[str], int]] = {}
    for n, d in run.get("detail", {}).items():
        ws = [w for w in d.get("words") or [] if not w.get("struck")]
        shape = frozenset(str(w["text"]).casefold() for w in ws if not any(c.isdigit() for c in str(w["text"])))
        if shape:
            sig[int(n)] = (shape, len(ws))
    found: set[int] = set()
    items = sorted(sig.items())
    for i, (a, (sa, na)) in enumerate(items):
        for b, (sb, nb) in items[i + 1 :]:
            if min(na, nb) / max(na, nb) >= counts and len(sa & sb) / len(sa | sb) >= similar:
                found |= {a, b}
    return found


def lane_zero(
    run: Mapping[str, Any], expected: Sequence[Mapping[str, Any]], *, short_below: int = coverage.MIN_WORDS
) -> dict[str, int]:
    """Pages a deterministic lane 0 could skip: blank (no word with a letter or figure) and short (fewer than
    `short_below` such words, the line under which coverage never speaks), with how many of them the expected
    file says hold facts."""
    with_facts = {int(f["page"]) for f in expected}
    blank = short = held = 0
    detail = run.get("detail", {})
    for n, d in detail.items():
        words = d.get("words") or []
        ordered = [(str(w["id"]), str(w["text"])) for w in words]
        count = len(coverage.countable_words(ordered, {str(w["id"]) for w in words if w.get("struck")}))
        if count == 0:
            blank += 1
        elif count < short_below:
            short += 1
        else:
            continue
        held += int(n) in with_facts
    return {
        "pages": len(detail),
        "blank": blank,
        "short": short,
        "lane0": blank + short,
        "short_with_expected_facts": held,
    }


def unmeasurable_signals(run: Mapping[str, Any]) -> dict[str, str]:
    return SIGNALS_NOT_ON_RECORDINGS if run.get("recorded", True) else {}


def signal_pages(run: Mapping[str, Any], rules: Rules) -> dict[str, int | None]:
    """How many pages each signal would send up if a router looked for it anywhere on the page: the price of the
    signal. None where a router cannot see it, or the pack data it needs is missing."""
    counts: collections.Counter[str] = collections.Counter()
    for detail in run.get("detail", {}).values():
        words = detail.get("words") or []
        live = {str(w["id"]): str(w["text"]) for w in words if not w.get("struck")}
        answers = detail.get("answers") or []
        facts = [f for a in answers for f in a.get("facts") or []]
        cited = {w for f in _standing(detail) if f["status"] == "kept" for w in f["word_ids"]}
        uncited = bool(coverage.countable_words(list(live.items()), cited))
        lower = {t.casefold() for t in live.values()}
        low = any(float(w["conf"]) < rules.low_confidence for w in words if str(w["id"]) in live)
        hits = {
            "provenance_rejection": any(_over_share(a, rules) for a in answers),
            "coverage_below_floor": _below_floor(detail),
            "refusal_on_fact_region": any(f["status"] == "refused" for f in facts),
            "words_cited_by_nothing": uncited,
            "narrative_candidate": bool(lower & (rules.narrative_words or frozenset())),
            "high_stakes_visible": bool(lower & (rules.high_stakes_words or frozenset())),
            "handwriting_or_low_confidence": bool(detail.get("unreadable") or detail.get("handwriting") or low),
        }
        counts.update(s for s, hit in hits.items() if hit)
    # A wrong fact needs the expected value; a filled row needs the row layout, which the run file lacks.
    unseen = {"words_cited_by_wrong_fact", "filled_row_without_fact", *not_computable(rules)}
    return {s: None if s in unseen else counts[s] for s in SIGNALS}


def observability(
    run: Mapping[str, Any],
    expected: Sequence[Mapping[str, Any]],
    rules: Rules,
    misses: Sequence[Miss] | None = None,
    *,
    include_unlocated: bool = False,
) -> dict[str, Any]:
    """Misses where at least one measurable signal fires, over the misses whose words were found on the page (over
    all misses with `include_unlocated`). Every expected fact kind has a row."""
    misses = classify(run, expected) if misses is None else misses
    ignore = unmeasurable_signals(run)
    by_kind = {k: {"counted": 0, "fired": 0} for k in sorted({str(f["kind"]) for f in expected})}
    counted = fired = left = 0
    for m in misses:
        if not m.at and not include_unlocated:
            left += 1
            continue
        hit = any(v is True for k, v in signals_for(run, m.fact, rules, m.at).items() if k not in ignore)
        counted += 1
        fired += hit
        by_kind[m.kind]["counted"] += 1
        by_kind[m.kind]["fired"] += hit
    return {
        "misses": len(misses),
        "left_out": left,
        "counted": counted,
        "fired": fired,
        "share": fired / counted if counted else 0.0,
        "by_kind": by_kind,
    }


def build(run: Mapping[str, Any], expected: Sequence[Mapping[str, Any]], rules: Rules) -> dict[str, Any]:
    """Everything the report holds, as counts."""
    misses = classify(run, expected)
    clustered = cluster_pages(run)
    by_cause = count_by_cause(misses)
    kinds = sorted({str(f["kind"]) for f in expected})
    cause_kind: dict[str, dict[str, int]] = {c: collections.Counter() for c in CAUSES}
    signal_cause: dict[str, dict[str, dict[str, int]]] = {
        c: {s: collections.Counter() for s in SIGNALS} for c in CAUSES
    }
    signal_kind: dict[str, dict[str, dict[str, int]]] = {k: {s: collections.Counter() for s in SIGNALS} for k in kinds}
    like = cluster = 0
    like_cause: collections.Counter[str] = collections.Counter()
    cluster_cause: collections.Counter[str] = collections.Counter()
    for m in misses:
        cause_kind[m.cause][m.kind] += 1
        for s, v in signals_for(run, m.fact, rules, m.at).items():
            label = "not_computable" if v is None else ("fires" if v else "quiet")
            signal_cause[m.cause][s][label] += 1
            signal_kind[m.kind][s][label] += 1
        if fact_like_token(run, m.fact, rules, m.at):
            like += 1
            like_cause[m.cause] += 1
        if m.page in clustered:
            cluster += 1
            cluster_cause[m.cause] += 1
    errors = annotation_errors(run, expected)
    return {
        "recorded": bool(run.get("recorded", True)),
        "unmeasurable": list(unmeasurable_signals(run)),
        "pages": run["pages"],
        "expected": len(expected),
        "found": len(expected) - len(misses),
        "misses": len(misses),
        "by_cause": by_cause,
        "cause_kind": {c: dict(v) for c, v in cause_kind.items()},
        "kinds": kinds,
        "expected_by_kind": dict(collections.Counter(str(f["kind"]) for f in expected)),
        "signal_cause": {c: {s: dict(v) for s, v in d.items()} for c, d in signal_cause.items()},
        "signal_kind": {k: {s: dict(v) for s, v in d.items()} for k, d in signal_kind.items()},
        "observability": observability(run, expected, rules, misses),
        "observability_without_merged": observability(run, expected, rules, [m for m in misses if m.cause != MERGED]),
        "observability_without_merged_with_unlocated": observability(
            run, expected, rules, [m for m in misses if m.cause != MERGED], include_unlocated=True
        ),
        "signal_pages": signal_pages(run, rules),
        "struck_with_a_live_printing": sum(1 for m in misses if m.cause == STRUCK and m.at),
        "observability_with_unlocated": observability(run, expected, rules, misses, include_unlocated=True),
        "unlocated_on_handwriting_pages": sum(e.handwriting for e in errors),
        "page_rates": {
            "pages": len(run.get("detail", {})),
            "coverage_reason": sum(1 for d in run.get("detail", {}).values() if d.get("reason") in COVERAGE_REASONS),
            "handwriting_or_unreadable": sum(
                1 for d in run.get("detail", {}).values() if d.get("handwriting") or d.get("unreadable")
            ),
        },
        "fact_like": {"misses": like, "by_cause": dict(like_cause)},
        "cluster": {"misses": cluster, "by_cause": dict(cluster_cause), "pages": len(clustered)},
        "annotation_errors": [(e.page, e.kind, e.reason) for e in errors],
        "lane_zero": lane_zero(run, expected),
        "not_computable": not_computable(rules),
    }


def _pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "n/a"


def _signal_row(profile: Mapping[str, Any], signal: str, counts: Sequence[Mapping[str, int]]) -> str:
    if signal in profile["unmeasurable"]:
        cells = ["not measurable"] * len(counts)
    else:
        cells = [f"{v.get('fires', 0)} / {v.get('quiet', 0)} / {v.get('not_computable', 0)}" for v in counts]
    return f"| {SIGNAL_LABELS[signal]} | " + " | ".join(cells) + " |"


def render(
    profile: Mapping[str, Any],
    *,
    code_lines: Callable[[str], str],
    commands: Sequence[str],
    notes: Sequence[str] = (),
) -> str:
    """The markdown report: counts, kinds and page numbers only."""
    p = profile
    obs = p["observability"]
    every = p["observability_with_unlocated"]
    bare = p["observability_without_merged"]
    bare_every = p["observability_without_merged_with_unlocated"]
    read_first = (
        "**Read this first.** The recorded answers are written by `evals/generator/recordings.py` from the "
        "expected facts; no model wrote them. Causes and signals here show how those recordings meet our pipeline "
        "and the score, not what a live model misses: what the recordings cannot show is marked "
        "*not measurable on recordings*, not entered as zero. Run 1's misses must be profiled again before run 3."
        if p["recorded"]
        else "**Read this first.** This run is not marked as a replay of recordings: the answers are the ones it got."
    )
    lines = [
        "# Miss profile",
        "",
        read_first,
        "",
        "## Total",
        "",
        f"- Pages processed: {p['pages']}",
        f"- Expected facts: {p['expected']}; found by the score: {p['found']}; missed: {p['misses']} "
        f"({_pct(p['misses'], p['expected'])}).",
        "",
        "## Causes",
        "",
        "| Cause | Misses | Share | Fact-like token on page | Cluster-sibling page |",
        "|---|---:|---:|---:|---:|",
    ]
    for c in CAUSES:
        n = p["by_cause"][c]
        lines.append(
            f"| {LABELS[c]} | {n} | {_pct(n, p['misses'])} | {p['fact_like']['by_cause'].get(c, 0)} | "
            f"{p['cluster']['by_cause'].get(c, 0)} |"
        )
    lines += [f"| **All** | **{p['misses']}** | | {p['fact_like']['misses']} | {p['cluster']['misses']} |", ""]
    if p["recorded"]:
        merged, absent = p["by_cause"][MERGED], p["by_cause"][ABSENT]
        struck, live = p["by_cause"][STRUCK], p["struck_with_a_live_printing"]
        lines += [
            f"{merged + absent + live} of the {p['misses']} misses come from how the recordings are written, not "
            f"from a measured loss: {merged} merged as duplicate (the recording cites the wrong printing for a "
            f"repeat), {absent} absent from the recording, and {live} of {struck} dropped as struck where a "
            "printing that is not crossed out exists.",
            "",
        ]
        lines += ["Not measurable on recordings (not zero):", ""]
        lines += [f"- {name}: *not measurable on recordings* ({why})" for name, why in NOT_MEASURABLE.items()]
        lines += [""]
    lines += [
        "A fact-like token is a figure, or a pack vocabulary word, in the words that hold the expected fact. "
        "A cluster sibling is a page whose words (leaving out figures) overlap 80% or more with another page of "
        f"a similar length; {p['cluster']['pages']} pages are in such a cluster.",
        "",
        "## Causes by fact kind",
        "",
        "| Cause | " + " | ".join(p["kinds"]) + " |",
        "|---|" + "---:|" * len(p["kinds"]),
    ]
    for c in CAUSES:
        lines.append(f"| {LABELS[c]} | " + " | ".join(str(p["cause_kind"][c].get(k, 0)) for k in p["kinds"]) + " |")
    lines += ["", "## Signals", "", "Each cell: misses where the signal fires / quiet / not computable.", ""]
    lines += [
        "### By cause",
        "",
        "| Signal | " + " | ".join(LABELS[c] for c in CAUSES) + " |",
        "|---|" + "---:|" * len(CAUSES),
    ]
    for s in SIGNALS:
        lines.append(_signal_row(p, s, [p["signal_cause"][c][s] for c in CAUSES]))
    lines += [
        "",
        "### By fact kind",
        "",
        "| Signal | " + " | ".join(p["kinds"]) + " |",
        "|---|" + "---:|" * len(p["kinds"]),
    ]
    for s in SIGNALS:
        lines.append(_signal_row(p, s, [p["signal_kind"][k][s] for k in p["kinds"]]))
    if p["not_computable"]:
        lines += [
            "",
            "Not computable, because the packs hold no data for them yet (package P1e adds it): "
            + ", ".join(SIGNAL_LABELS[s] for s in p["not_computable"])
            + ". They count as not firing in the figure below, so it is a lower bound.",
        ]
    for s in p["unmeasurable"]:
        lines += [
            "",
            f"*Not measurable on recordings*: {SIGNAL_LABELS[s]} ({SIGNALS_NOT_ON_RECORDINGS[s]}; it is stored on "
            f"{p['page_rates']['coverage_reason']} of {p['page_rates']['pages']} pages). It is left out of the "
            "figures below.",
        ]
    unlocated = len(p["annotation_errors"])
    lines += [
        "",
        "## Router observability",
        "",
        "**This is not a pass of the gate.** Several signals ask about the words that hold the expected fact, and "
        "only the evaluator knows which words those are: a router sees a whole page. Read each count beside the "
        "share of pages the signal would send up (the table after this)."
        + (
            " A signal about uncited words fires on a merged miss only because the recording cites one printing for "
            "every repeat."
            if p["recorded"]
            else ""
        ),
        "",
        f"Router observability: {obs['fired']} of {obs['counted']} misses fire at least one signal "
        f"({_pct(obs['fired'], obs['counted'])}), and without the merged misses {bare['fired']} of "
        f"{bare['counted']} ({_pct(bare['fired'], bare['counted'])}). Both leave out the misses whose words were "
        f"not found on the page ({obs['left_out']}). With those: {every['fired']} of {every['counted']} "
        f"({_pct(every['fired'], every['counted'])}). Without the merged misses and with those not found: "
        f"{bare_every['fired']} of {bare_every['counted']} "
        f"({_pct(bare_every['fired'], bare_every['counted'])}). The figure without the merged misses rests on "
        f"{bare['counted']} of those {bare_every['counted']}.",
        "",
        "| Signal | Pages it would send up | Share of pages |",
        "|---|---:|---:|",
        *[
            f"| {SIGNAL_LABELS[s]} | "
            + (
                "not computable (no pack data) | n/a |"
                if s in p["not_computable"]
                else "not measured: the run file holds no row layout | n/a |"
                if s == "filled_row_without_fact"
                else "not visible to a router | n/a |"
                if p["signal_pages"][s] is None
                else f"{p['signal_pages'][s]} | {_pct(p['signal_pages'][s], p['page_rates']['pages'])} |"
            )
            for s in SIGNALS
            if s not in p["unmeasurable"]
        ],
        "",
        f"Pages marked handwriting or unreadable by the run: {p['page_rates']['handwriting_or_unreadable']} of "
        f"{p['page_rates']['pages']}.",
        "",
        "| Fact kind | Counted | Fired | Share | Without merged | Fired | Share | With not found | Fired | Share |",
        "|---|" + "---:|" * 9,
    ]
    for k in p["kinds"]:
        cells = [
            f"{v['counted']} | {v['fired']} | {_pct(v['fired'], v['counted'])}"
            for v in (o["by_kind"][k] for o in (obs, bare, every))
        ]
        lines.append(f"| {k} | " + " | ".join(cells) + " |")
    reasons = collections.Counter(r for _, _, r in p["annotation_errors"])
    lines += [
        "",
        "## Expected facts not found as one run of words",
        "",
        f"{unlocated} expected facts, {p['unlocated_on_handwriting_pages']} of them on pages with handwriting or "
        "that could not be read. This does not show the expected file is wrong.",
        "",
        f"- Every word of the value or quote is on the page, but not as one unbroken run: "
        f"{reasons.get('words_present_not_one_run', 0)}.",
        f"- Not all the words are on the page: {reasons.get('not_on_page', 0)}.",
        f"- The only words holding it are crossed out, and crossed-out text must never become a fact: "
        f"{reasons.get('only_struck_words', 0)}.",
    ]
    pages = sorted({pg for pg, _, _ in p["annotation_errors"]})
    if pages:
        lines.append(f"- Pages: {', '.join(map(str, pages[:60]))}{' …' if len(pages) > 60 else ''}")
    z = p["lane_zero"]
    lines += [
        "",
        "## Lane 0 share",
        "",
        f"Pages safe to skip: at most {z['lane0'] - z['short_with_expected_facts']} of {z['pages']} "
        f"({_pct(z['lane0'] - z['short_with_expected_facts'], z['pages'])}): lane 0 pages with no expected fact.",
        "",
        f"Rule: a page is lane 0 when it has no word with a letter or figure (blank), or fewer than "
        f"{coverage.MIN_WORDS} such words once crossed-out words are left out "
        "(short: cover, separator and stamp pages), "
        "the line under which `coverage.reason_for` never speaks. Word counts are the recorded OCR's.",
        "",
        f"- Blank: {z['blank']}; short: {z['short']}; "
        f"lane 0: {z['lane0']} of {z['pages']} pages ({_pct(z['lane0'], z['pages'])}).",
        f"- Of those, {z['short_with_expected_facts']} pages hold expected facts, which lane 0 must not drop.",
        "",
        "## The five largest causes and where they arise",
        "",
    ]
    for c in sorted((c for c in CAUSES if p["by_cause"][c]), key=lambda c: -p["by_cause"][c])[:5]:
        lines.append(f"- {LABELS[c]}: {p['by_cause'][c]} misses; `{code_lines(c)}`")
    if notes:
        lines += ["", "## Notes", ""] + [f"- {n}" for n in notes]
    lines += ["", "## Reproduce", "", "```"] + list(commands) + ["```", ""]
    return "\n".join(lines)


# Where each cause arises: the file and a line of it that names the step (the line number is looked up, so it
# follows the file). Paths are from the repository root.
CODE_ANCHORS: dict[str, tuple[str, str]] = {
    ABSENT: ("evals/generator/recordings.py", "def t07b_output"),
    REJECTED: ("api/app/features/pipeline/extract.py", "kept, refused = provenance.check_items(clean, words)"),
    STRUCK: ("api/app/features/pipeline/extract.py", "clean = [f for f in facts if not set(f.get"),
    REPLACED: ("api/app/features/pipeline/service.py", "if not again_result.refused and (more_facts"),
    COVERAGE_RETRY: ("api/app/features/pipeline/service.py", "if not again_result.refused and (more_facts"),
    COPY: ("api/app/features/pipeline/service.py", "await repo.set_aside(conn"),
    MERGED: ("api/app/features/pipeline/repo.py", "def _each_once"),
    NOT_MATCHED: ("api/app/evals/live_score.py", "def match_facts"),
}


def code_location(cause: str, root: Path) -> str:
    """`path:line` of the step where a cause arises, or `none` for a cause with no single place."""
    if cause not in CODE_ANCHORS:
        return "none: no single place in the code"
    path, anchor = CODE_ANCHORS[cause]
    for number, text in enumerate((root / path).read_text().splitlines(), start=1):
        if anchor in text:
            return f"{path}:{number}"
    return f"{path}: (anchor not found)"


def notes_for(run: Mapping[str, Any], expected: Sequence[Mapping[str, Any]]) -> list[str]:
    """Facts about the run worth reading beside the counts (counts only)."""
    pages = run.get("detail", {}).values()
    asked_twice = sum(1 for d in pages if len(d.get("answers") or []) >= 2)
    same = sum(
        1 for d in pages if len(d.get("answers") or []) >= 2 and d["answers"][0]["facts"] == d["answers"][1]["facts"]
    )
    repeated = 0
    for d in pages:
        listed = collections.Counter(
            (f["kind"], f["value"], frozenset(f["word_ids"])) for f in _standing(d) if f["status"] == "kept"
        )
        repeated += sum(n - 1 for n in listed.values())
    notes = [
        f"{asked_twice} of {len(run['detail'])} pages were asked twice; on {same} of them the second answer listed "
        "the same facts as the first."
    ]
    if repeated:
        note = (
            f"{repeated} facts in the standing answers repeat another's kind, value and cited words; storing keeps "
            "one of each (`repo.fact_key`, `repo._each_once`)."
        )
        if run.get("recorded", True):
            note += (
                " The recordings cite the first run of words holding a value for every repeat of it, so these come "
                "from how they are written; what a live model cites for each repeat is not measured here."
            )
        notes.append(note)
    return notes


def main(argv: Sequence[str] | None = None) -> int:
    import argparse
    import json

    from app.core.packs import REPO, default_library
    from app.evals.extraction_live import CODES, EVAL

    parser = argparse.ArgumentParser(description="Write evals/miss-profile.md from a recorded run file.")
    parser.add_argument("--run", type=Path, required=True, help="the file `app.evals.recorded_run` wrote")
    parser.add_argument("--out", type=Path, default=REPO / "evals" / "miss-profile.md")
    args = parser.parse_args(argv)
    run = json.loads(args.run.read_text())
    expected = json.loads((EVAL / "expected" / "facts.json").read_text())
    rules = rules_from_pack(default_library().combine(*CODES))
    commands = [
        "make eval-data",
        "git status --short    # must show nothing",
        "cd api",
        "poetry run python -m app.evals.recorded_run --out <a path outside the repo>/run.json   # needs the three "
        "TEST_DATABASE_* scratch database URLs, see scripts/local_api_env.sh",
        "poetry run python -m app.evals.miss_profile --run <a path outside the repo>/run.json",
    ]
    text = render(
        build(run, expected, rules),
        code_lines=lambda cause: code_location(cause, REPO),
        commands=commands,
        notes=notes_for(run, expected),
    )
    args.out.write_text(text)
    print(f"wrote {args.out.name}: {len(text.splitlines())} lines")  # nothing from the run is printed
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
