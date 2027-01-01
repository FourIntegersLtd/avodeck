"""Why a recorded run ends with fewer facts than the expected file holds, and which of ADR 0049's
escalation signals would have fired for each miss (pipeline v4 package P0a).

Pure functions over three things: the run file `recorded_run.py` writes, the expected facts, and a
`Rules` made from the packs (`rules_from_pack`), so no word list or fact kind is written here (rule 11).
Nothing here prints or returns page text or a fact's value (rule 6): the report holds counts, kinds and
page numbers only.

The run file, per page (`detail[str(page)]`): `words` (`id`, `text`, `struck`, `conf`), `answers` (the
T-07b answers in the order asked: `origin` first, coverage or retry, and `facts` with `kind`, `value`,
`word_ids`, `status` kept, refused or struck), `stood` (the index of the answer the job kept), `copy`,
`reason` (the coverage reason stored), `unreadable`, `handwriting`. `facts` holds the stored facts.

A cause is assigned to each miss once, in this order: the page was set aside as a copy; no answer named
the fact; the answer that stood was refused for provenance or dropped as struck; the answer that stood
lacks a fact an earlier answer had (a coverage retry, or any later answer); the answer held the fact twice
and storing kept it once; a stored fact of the same kind differs so the score cannot match it; otherwise
other. On recordings, "no answer named the fact" means the recording lacks it: the recordings are written
from the expected facts, so the causes that need a live model are reported as not measurable.
"""

from __future__ import annotations

import collections
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.ai import mask
from app.core.ai.provenance import atoms
from app.evals import live_score
from app.features.pipeline import coverage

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
    """Row kinds from the pack's result and drug rules. The pack holds no narrative or high-stakes word
    lists yet (P1e adds them), so those stay `None`."""
    facts = pack.focus_rule_facts()
    kinds = {x.fact_kind for x in (facts.results, facts.drugs) if x is not None}
    return Rules(row_kinds=frozenset(kinds) if kinds else None)


@dataclass(frozen=True)
class Miss:
    index: int
    page: int
    kind: str
    cause: str
    fact: Mapping[str, Any] = field(repr=False)


@dataclass(frozen=True)
class AnnotationError:
    page: int
    kind: str
    reason: str


def _detail(run: Mapping[str, Any], page: int) -> Mapping[str, Any]:
    return run.get("detail", {}).get(str(page)) or {}


def _targets(fact: Mapping[str, Any]) -> list[tuple[str, ...]]:
    out = []
    for text in (fact.get("value"), fact.get("quote")):
        found = tuple(atoms(str(text or "")))
        if found and found not in out:
            out.append(found)
    return out


def _key(fact: Mapping[str, Any]) -> tuple[str, tuple[str, ...]]:
    return str(fact["kind"]), tuple(atoms(str(fact.get("value") or "")))


def _names(fact: Mapping[str, Any], wanted: Mapping[str, Any]) -> bool:
    return str(fact.get("kind")) == str(wanted["kind"]) and tuple(atoms(str(fact.get("value") or ""))) in _targets(
        wanted
    )


def locate(words: Sequence[Mapping[str, Any]], fact: Mapping[str, Any], *, struck: bool = False) -> list[str]:
    """Word IDs of the first run of words whose atoms are the fact's value or quote. Crossed-out words count
    only with `struck=True`."""
    flat: list[tuple[str, str]] = []
    for w in words:
        if w.get("struck") and not struck:
            continue
        flat += [(a, str(w["id"])) for a in atoms(str(w["text"]))]
    for target in _targets(fact):
        n = len(target)
        for i in range(len(flat) - n + 1):
            if all(flat[i + j][0] == target[j] for j in range(n)):
                return list(dict.fromkeys(wid for _, wid in flat[i : i + n]))
    return []


def _cause(run: Mapping[str, Any], fact: Mapping[str, Any]) -> str:
    page = int(fact["page"])
    detail = _detail(run, page)
    if detail.get("copy"):
        return COPY
    answers = detail.get("answers") or []
    stood = int(detail.get("stood") or 0)
    matches = [(i, f) for i, a in enumerate(answers) for f in a.get("facts") or [] if _names(f, fact)]
    if not matches:
        return ABSENT
    here = [f for i, f in matches if i == stood]
    stored = [f for f in run["facts"] if int(f["page"]) == page and str(f["kind"]) == str(fact["kind"])]
    if any(f["status"] == "kept" for f in here):
        kept = sum(1 for f in here if f["status"] == "kept")
        same = sum(1 for f in stored if _names(f, fact))
        if kept > 1 and same >= 1:
            return MERGED
        if stored and not same:
            return NOT_MATCHED
        return OTHER
    if any(f["status"] == "kept" for _, f in matches):
        origin = answers[stood].get("origin") if stood < len(answers) else None
        return COVERAGE_RETRY if origin == "coverage" else REPLACED
    if any(f["status"] == "refused" for _, f in matches):
        return REJECTED
    return STRUCK


def classify(run: Mapping[str, Any], expected: Sequence[Mapping[str, Any]]) -> list[Miss]:
    """One cause for each expected fact the score (`live_score.match_facts`) does not match."""
    _, missed, _ = live_score.match_facts(run["facts"], expected)
    order = {id(f): i for i, f in enumerate(expected)}
    return [
        Miss(index=order[id(f)], page=int(f["page"]), kind=str(f["kind"]), cause=_cause(run, f), fact=f) for f in missed
    ]


def count_by_cause(misses: Sequence[Miss]) -> dict[str, int]:
    counts = collections.Counter(m.cause for m in misses)
    return {c: counts.get(c, 0) for c in CAUSES}


def annotation_errors(run: Mapping[str, Any], expected: Sequence[Mapping[str, Any]]) -> list[AnnotationError]:
    """Expected facts nothing could find: the value and the quote are not in the page's words, or only in
    words crossed out on the page."""
    out = []
    for f in expected:
        words = _detail(run, int(f["page"])).get("words") or []
        if locate(words, f):
            continue
        reason = "only_struck_words" if locate(words, f, struck=True) else "not_on_page"
        out.append(AnnotationError(int(f["page"]), str(f["kind"]), reason))
    return out


def signals_for(run: Mapping[str, Any], fact: Mapping[str, Any], rules: Rules) -> dict[str, bool | None]:
    """Each escalation signal for one expected fact: True, False, or None when the pack data it needs is missing."""
    detail = _detail(run, int(fact["page"]))
    words = detail.get("words") or []
    answers = detail.get("answers") or []
    stood = answers[int(detail.get("stood") or 0)] if answers else {"facts": []}
    at = set(locate(words, fact))
    text = {str(w["id"]): str(w["text"]) for w in words}
    kept = [f for f in stood.get("facts") or [] if f["status"] == "kept"]
    cited = {w for f in kept if set(f["word_ids"]) & at for w in f["word_ids"]} & at
    uncited = bool(at) and not cited

    def rejected_share(a: Mapping[str, Any]) -> float:
        facts = a.get("facts") or []
        return sum(f["status"] == "refused" for f in facts) / len(facts) if facts else 0.0

    wrong = any(set(f["word_ids"]) & at and not _names(f, fact) for f in kept)
    conf = [float(w["conf"]) for w in words if w["id"] in at] or [float(w["conf"]) for w in words]
    low = bool(conf) and sum(conf) / len(conf) < rules.low_confidence
    page_words = {text[w].casefold() for w in text if not any(x["id"] == w and x.get("struck") for x in words)}
    return {
        "provenance_rejection": any(rejected_share(a) > rules.max_rejected_share for a in answers),
        "coverage_below_floor": detail.get("reason") in COVERAGE_REASONS,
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


def fact_like_token(run: Mapping[str, Any], fact: Mapping[str, Any], rules: Rules) -> bool:
    """Is there a token on the page the sweep could key on: a figure, or a pack vocabulary word, in the words
    holding the expected fact?"""
    words = {str(w["id"]): str(w["text"]) for w in _detail(run, int(fact["page"])).get("words") or []}
    found = locate(_detail(run, int(fact["page"])).get("words") or [], fact)
    return any(any(ch.isdigit() for ch in words[w]) or words[w].casefold() in rules.vocabulary for w in found)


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
        count = sum(1 for w in d.get("words") or [] if not w.get("struck") and any(c.isalnum() for c in str(w["text"])))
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


def observability(
    run: Mapping[str, Any],
    expected: Sequence[Mapping[str, Any]],
    rules: Rules,
    misses: Sequence[Miss] | None = None,
    ignore: Collection[str] = (),
) -> dict[str, Any]:
    """Misses where at least one signal fires (leaving out the signals in `ignore`), over all misses less
    annotation errors."""
    misses = classify(run, expected) if misses is None else misses
    by_kind: dict[str, dict[str, int]] = collections.defaultdict(lambda: {"counted": 0, "fired": 0})
    counted = fired = left = 0
    for m in misses:
        if not locate(_detail(run, m.page).get("words") or [], m.fact):  # an annotation error
            left += 1
            continue
        hit = any(v is True for k, v in signals_for(run, m.fact, rules).items() if k not in ignore)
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
        "by_kind": dict(by_kind),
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
        for s, v in signals_for(run, m.fact, rules).items():
            label = "not_computable" if v is None else ("fires" if v else "quiet")
            signal_cause[m.cause][s][label] += 1
            signal_kind[m.kind][s][label] += 1
        if fact_like_token(run, m.fact, rules):
            like += 1
            like_cause[m.cause] += 1
        if m.page in clustered:
            cluster += 1
            cluster_cause[m.cause] += 1
    errors = annotation_errors(run, expected)
    return {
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
        "observability_without_coverage": observability(run, expected, rules, misses, ignore=("coverage_below_floor",)),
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
    wo = p["observability_without_coverage"]
    lines = [
        "# Miss profile",
        "",
        "**Read this first.** The recorded answers are written by `evals/generator/recordings.py` "
        "from the expected facts; "
        "no model wrote them. This set measures losses in our own pipeline and in how the score matches facts. "
        "It cannot show what a live model misses, and any cause the recordings cannot show is marked "
        "*not measurable on recordings*, and are not entered as zero. "
        "Run 1's misses must be profiled again before run 3.",
        "",
        "## Total",
        "",
        f"- Pages processed: {p['pages']}",
        f"- Expected facts: {p['expected']}; found by the score: {p['found']}; missed: {p['misses']} "
        f"({_pct(p['misses'], p['expected'])}). The earlier figure was 3,499 found and 773 missed; "
        "this is measured again, not tuned to it.",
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
    lines += ["Not measurable on recordings (not zero):", ""]
    lines += [f"- {name}: *not measurable on recordings* ({why})" for name, why in NOT_MEASURABLE.items()]
    lines += [
        "",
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
        cells = []
        for c in CAUSES:
            v = p["signal_cause"][c][s]
            cells.append(f"{v.get('fires', 0)} / {v.get('quiet', 0)} / {v.get('not_computable', 0)}")
        lines.append(f"| {SIGNAL_LABELS[s]} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "### By fact kind",
        "",
        "| Signal | " + " | ".join(p["kinds"]) + " |",
        "|---|" + "---:|" * len(p["kinds"]),
    ]
    for s in SIGNALS:
        cells = []
        for k in p["kinds"]:
            v = p["signal_kind"][k][s]
            cells.append(f"{v.get('fires', 0)} / {v.get('quiet', 0)} / {v.get('not_computable', 0)}")
        lines.append(f"| {SIGNAL_LABELS[s]} | " + " | ".join(cells) + " |")
    if p["not_computable"]:
        lines += [
            "",
            "Not computable, because the packs hold no data for them yet (package P1e adds it): "
            + ", ".join(SIGNAL_LABELS[s] for s in p["not_computable"])
            + ". They count as not firing in the figure below, so it is a lower bound.",
        ]
    lines += [
        "",
        "## Router observability",
        "",
        f"Router observability: {obs['fired']} of {obs['counted']} misses fire at least one signal "
        f"({_pct(obs['fired'], obs['counted'])}). All misses {obs['misses']}, "
        f"less {obs['left_out']} annotation errors.",
        "",
        "How much weight that carries depends on how often each signal fires on any page. "
        f"The coverage reason is stored on {p['page_rates']['coverage_reason']} of {p['page_rates']['pages']} pages, "
        "(why it is so common was not investigated here), so that signal is near-universal and proves little. "
        f"Without it: {wo['fired']} of {wo['counted']} ({_pct(wo['fired'], wo['counted'])}). "
        f"Pages marked handwriting or unreadable by the run: {p['page_rates']['handwriting_or_unreadable']}.",
        "",
        "| Fact kind | Counted | Fired | Share | Fired without the coverage signal |",
        "|---|---:|---:|---:|---:|",
    ]
    for k, v in sorted(obs["by_kind"].items()):
        w = wo["by_kind"].get(k, {"fired": 0})["fired"]
        lines.append(f"| {k} | {v['counted']} | {v['fired']} | {_pct(v['fired'], v['counted'])} | {w} |")
    kinds_of_error = collections.Counter(r for _, _, r in p["annotation_errors"])
    lines += [
        "",
        "Counted as an annotation error (expected facts that nothing could find):",
        "- `not_on_page`: neither the value nor the quote is in the page's words, so no lane could cite it: "
        f"{kinds_of_error.get('not_on_page', 0)} expected facts.",
        "- `only_struck_words`: the only words holding it are crossed out on the page, and crossed-out text must never "
        f"become a fact: {kinds_of_error.get('only_struck_words', 0)} expected facts.",
    ]
    pages = sorted({pg for pg, _, _ in p["annotation_errors"]})
    if pages:
        lines.append(f"- Pages: {', '.join(map(str, pages[:60]))}{' …' if len(pages) > 60 else ''}")
    z = p["lane_zero"]
    lines += [
        "",
        "## Lane 0 share",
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
    for c in sorted(CAUSES, key=lambda c: -p["by_cause"][c])[:5]:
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
        cited = collections.defaultdict(set)
        count: collections.Counter[tuple[str, str]] = collections.Counter()
        answers = d.get("answers") or []
        for f in answers[int(d.get("stood") or 0)]["facts"] if answers else []:
            if f["status"] == "kept":
                cited[(f["kind"], f["value"])].add(tuple(f["word_ids"]))
                count[(f["kind"], f["value"])] += 1
        repeated += sum(1 for k, n in count.items() if n > 1 and len(cited[k]) == 1)
    return [
        f"{asked_twice} of {len(run['detail'])} pages were asked twice (the coverage retry); on {same} of them the "
        "second answer was the same as the first, so the retry changed nothing on the recordings.",
        f"{repeated} groups of facts that the answer that stood lists more than once cite exactly the same words. "
        "Storing keeps one of each (`repo.fact_key`, `repo._each_once`). The recordings cite the first run of words "
        "holding a value for every repeat of it, so a live model that cites each occurrence's own words would not lose "
        "them this way: the merged-as-duplicate count is an effect of how the recordings are written.",
    ]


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
