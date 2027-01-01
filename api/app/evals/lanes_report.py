"""The figures of the one paid run (audit B9), from what the job stored and what each model call used.

Pure: counts, shares and amounts only, never a value or page text (rule 6). Every figure carries its count and,
where B9 sets one, its gate. A figure with nothing to divide by is "not measured", never a bare share of nothing.

Definitions the run fixes, because B9 leaves them open:
- a fact's lane is the model that first stored it;
- a stored fact is an expected one when its value, or failing that one of its text fields, is the expected value or
  printed words: a lane's value joins every field it cited. `recall.blended.whole_value` counts by the value alone;
- a fact whose fields contradict the expected text, or lack the expected test or drug name, is not a match; the
  `.lenient` figures count it, and field association is taken over those pairs so a wrong field stays in it;
- the gold misses for the sweep are the expected facts not stored, plus those stored only because its question
  pointed at them;
- router recall from the blind sample is A / (A + p x N): A pages a check or the sweep escalated that then gained a
  fact (the risk list and the blind sample are not the router catching anything), p the share of sampled pages
  (passed every check) on which the second lane found more, N the pages no check or sweep escalated. Under
  `MIN_SAMPLE` sampled pages it is not measured;
- a copy settled before any model call (ADR 0050) was not read: it is no failed page and has no source type of its
  own, and a fact expected on it is expected on the page it copies, so a page wrongly taken for a copy is a miss;
- detector precision needs a person to judge each candidate, so it is not measured.
"""

from __future__ import annotations

import collections
import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from app.core.ai.provenance import atoms, contains_whole
from app.evals import live_score, miss_profile, recorded_score, sweep_metrics
from app.features.pipeline import lane_report

LANES = ("lane1", "lane2")
MIN_SAMPLE = 30
NOT_A_FAULT = {"risk", "qa_sample"}  # a page sent on for these passed every check
TOKEN_COUNTS = (("in", "input"), ("out", "output"), ("cache_read", "cache_read"), ("cache_write", "cache_write"))
GATED_KINDS = ("prescription", "result")  # B9 names them beside clinical actions
Figure = dict[str, Any]
LABELS = {"provenance": "facts_found_in_their_cited_words"}  # what the printed report calls a figure


def figure(
    name: str, part: float, whole: float, *, gate: float | None = None, kind: str = "share", of: str = ""
) -> Figure:
    """`share` is part of whole; `rate` is part divided by whole (an amount); `total` is the part itself, with
    `whole` the number of things it was counted over; `zero` must have no part at all."""
    value = None if not whole else (part if kind == "total" else part / whole)
    return {"name": name, "part": part, "whole": whole, "value": value, "gate": gate, "kind": kind, "of": of}


def passed(found: Figure) -> bool | None:
    if found["value"] is None:
        return None
    if found["kind"] == "zero":
        return bool(found["part"] == 0)
    if found["gate"] is None:
        return None
    return bool(found["value"] >= found["gate"] - 1e-9)


def _number(value: float) -> str:
    return f"{value:.0f}" if float(value).is_integer() else f"{value:.3f}"


def render(figures: Sequence[Figure], *, partial: str | None = None) -> str:
    lines = [f"PARTIAL: {partial}"] if partial else []
    twinned = {f["name"].removesuffix(".lenient") for f in figures if f["name"].endswith(".lenient")}
    for f in figures:
        gate = "gate 0" if f["kind"] == "zero" else (f"gate {f['gate']:.2f}" if f["gate"] is not None else "")
        name = str(LABELS.get(f["name"], f["name"]))
        if name.endswith(".lenient"):
            name = f"{name.removesuffix('.lenient')} (lenient)"
        strict = " [strict]" if f["name"] in twinned else ""
        if f["value"] is None:
            lines.append(f"{name}: not measured" + (f" ({gate})" if gate else "") + strict)
            continue
        if f["kind"] == "total":
            text = f"{name} = {_number(f['value'])} (over {_number(f['whole'])} {f['of']})"
        else:
            text = f"{name} = {_number(f['value'])} ({_number(f['part'])} of {_number(f['whole'])} {f['of']})"
        ok = passed(f)
        if ok is not None:
            text += f" {gate} {'ok' if ok else 'FAIL'}"
        lines.append(text.replace(" )", ")") + strict)
    return "\n".join(lines)


def _percentile(values: Sequence[float], q: int) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q / 100 * len(ordered)) - 1)] if ordered else 0.0


def _fields(
    found: Sequence[Mapping[str, Any]],
    wanted: Sequence[Mapping[str, Any]],
    read_date: Callable[[str], str | None],
) -> tuple[int, int, int]:
    """Over matched facts' text fields: (right, filled by the pipeline where the gold has one, in the gold).
    A gold date is matched by the printed words that read as it."""
    right = filled = expected = 0
    for got, want in live_score.match_facts(found, wanted, by_field=True, strict=False)[0]:
        have = got.get("fields") or {}
        for name, value in (want.get("fields") or {}).items():
            name = live_score._ALIASES.get(name, name)
            if name in live_score._NOT_FIELDS or not isinstance(value, str) or not value.strip():
                continue
            expected += 1
            mine = have.get(name)
            if isinstance(mine, str) and mine.strip():
                filled += 1
                right += atoms(mine) == atoms(value) or read_date(mine) == value
    return right, filled, expected


def _grounded(fact: Mapping[str, Any], words: Sequence[Mapping[str, Any]]) -> bool:
    """Rule 2, as the job builds a value: every cited word is on the page, and the words hold the value."""
    cited = set(fact["word_ids"])
    on_page = [w for w in words if w["id"] in cited]
    said = [w["text"] for w in on_page if not w.get("struck")]  # a crossed-out word is never part of a value
    # A cited date belongs to the fact but not to its value, so the value is a whole run of the words, not all.
    return len(on_page) == len(cited) > 0 and contains_whole(atoms(" ".join(said)), atoms(str(fact["value"])))


def _accuracy(state: Mapping[str, Any], truth: Mapping[str, Any]) -> list[Figure]:
    found, wanted = list(state.get("facts") or []), list(truth.get("facts") or [])
    whole = len(wanted) if state.get("pages") else 0
    score = recorded_score.score(found, wanted, by_field=True) if whole else recorded_score.Score()
    by_value = recorded_score.score(found, wanted).matched if whole else 0
    loose = recorded_score.score(found, wanted, by_field=True, strict=False) if whole else recorded_score.Score()
    listed = {int(f["page"]) for f in wanted}
    on_listed = sum(int(f["page"]) in listed for f in found) if whole else 0  # a match is always on a listed page
    out = [
        figure("recall.blended", score.matched, whole, gate=0.90),
        figure("precision.blended", score.matched, score.matched + score.extra, gate=0.95),
        figure("precision.pages_with_expected_facts", score.matched, on_listed),
        figure("recall.blended.whole_value", by_value, whole),
        figure("recall.blended.lenient", loose.matched, whole),
        figure("precision.blended.lenient", loose.matched, loose.matched + loose.extra),
    ]
    for kind in GATED_KINDS:
        counts = loose.by_kind.get(kind, recorded_score.Counts())
        out.append(figure(f"recall.kind.{kind}.lenient", counts.matched, counts.matched + counts.missed))
    for lane in LANES:
        for scored, tail, floor in ((score, "", 0.95), (loose, ".lenient", None)):
            counts = scored.by_lane.get(lane, recorded_score.Counts())
            stored = counts.matched + counts.extra
            out.append(figure(f"recall.{lane}{tail}", counts.matched, whole if stored else 0))
            out.append(figure(f"precision.{lane}{tail}", counts.matched, stored, gate=floor))
    kinds = sorted({str(f["kind"]) for f in wanted} | set(score.by_kind) | set(GATED_KINDS))
    for kind in kinds:
        counts = score.by_kind.get(kind, recorded_score.Counts())
        floor = 0.90 if kind in GATED_KINDS else None
        out.append(figure(f"recall.kind.{kind}", counts.matched, counts.matched + counts.missed, gate=floor))
        out.append(figure(f"precision.kind.{kind}", counts.matched, counts.matched + counts.extra))
    for scored, tail, floor in ((score, "", 0.90), (loose, ".lenient", None)):
        actions = [c for k, c in scored.by_kind.items() if k in set(truth.get("action_kinds") or ())]
        matched = sum(c.matched for c in actions)
        of_all = matched + sum(c.missed for c in actions)
        out.append(figure(f"recall.clinical_actions{tail}", matched, of_all, gate=floor))
    right, filled, expected_fields = (
        _fields(found, wanted, truth.get("read_date") or (lambda text: None)) if whole else (0, 0, 0)
    )
    out.append(figure("field_association", right, filled, gate=0.97, of="filled fields the gold also has"))
    out.append(figure("field_recall", right, expected_fields, of="gold fields of matched facts"))

    pages = state.get("pages") or {}
    sources = {int(p["page"]): p["source_key"] for p in truth.get("pages") or []}
    typed = [(p.get("source_type"), sources[int(n)]) for n, p in pages.items() if int(n) in sources]
    out.append(figure("source_type", sum(a == b for a, b in typed), len(typed), gate=0.98))

    good = sum(_grounded(f, (pages.get(str(f["page"])) or {}).get("words", [])) for f in found)
    out.append(figure("provenance", good, len(found), gate=1.0))
    return out


def _own_word(reports: Sequence[Mapping[str, Any]], truth: Mapping[str, Any]) -> list[Figure]:
    """Pages that passed every check though the first lane found no fact: it answered "no fact" to every region
    (`own_word`), or no region was raised to ask about. ADR 0049 has the run count them separately."""
    first = {int(r["page"]): r["lanes"][0] for r in reports if not r.get("failed") and r["lanes"]}
    expected = {int(f["page"]) for f in truth.get("facts") or []}
    empty = {n: x for n, x in first.items() if not x["facts"] and set(x["reasons"]) <= NOT_A_FAULT}
    empty = {n: x for n, x in empty.items() if not x["regions_open"]}
    out = []
    for name, asked in (("own_word", True), ("no_fact_no_region", False)):
        own = {n for n, x in empty.items() if bool(x["regions_raised"]) is asked}
        again = sum(bool({"risk", "qa"} & set(empty[n]["groups"])) for n in own)
        out += [
            figure(f"router.{name}", len(own), len(first), of="pages a lane read"),
            figure(f"router.{name}.with_expected_fact", len(own & expected), len(own), of="those pages"),
            figure(f"router.{name}.read_again", again, len(own), of="those pages"),
        ]
    return out


def _router(state: Mapping[str, Any], truth: Mapping[str, Any]) -> list[Figure]:
    reports = list(state.get("reports") or [])
    summary = lane_report.summarise(reports)
    done = [r["lanes"] for r in reports if not r.get("failed") and r["lanes"]]
    caught = [bool({"check_failure", "sweep"} & set(chain[0]["groups"])) for chain in done]
    caught_and_gained = sum(
        1 for chain, hit in zip(done, caught, strict=True) if hit and any(x["added"] > 0 for x in chain[1:])
    )
    passed_checks = caught.count(False)
    sampled, more = summary["router"]["sampled"], summary["router"]["sampled_with_more"]
    enough = sampled >= MIN_SAMPLE
    missed = more / sampled * passed_checks if enough else 0.0
    out = [
        figure("router.blind_sample_with_more", more, sampled, of="sampled pages"),
        figure(
            "router.recall_from_blind_sample",
            caught_and_gained,
            caught_and_gained + missed if enough else 0,
            gate=0.95,
            of="pages needing escalation (estimated)",
        ),
        *_own_word(reports, truth),
    ]
    pages, wanted = state.get("pages") or {}, list(truth.get("facts") or [])
    seen = {"fired": 0, "counted": 0}
    by_kind: Mapping[str, Mapping[str, int]] = {}
    if pages and wanted:
        run = {
            "recorded": bool(state.get("recorded")),
            "pages": len(pages),
            "facts": list(state.get("facts") or []),
            "detail": {
                n: {
                    **p,
                    "answers": [
                        {
                            "origin": "first",
                            "facts": [
                                {"kind": f["kind"], "value": f["value"], "word_ids": f["word_ids"], "status": "kept"}
                                for f in state["facts"]
                                if str(f["page"]) == n
                            ],
                        }
                    ],
                    "stood": 0,
                }
                for n, p in pages.items()
            },
        }
        # The matcher recall uses, so a fact it finds is no miss here.
        missed = live_score.match_facts(list(state.get("facts") or []), wanted, by_field=True)[1]
        at = miss_profile.occurrences(run, wanted)
        index = {id(f): i for i, f in enumerate(wanted)}
        misses = [
            miss_profile.Miss(index[id(f)], int(f["page"]), str(f["kind"]), miss_profile.ABSENT, f, at[index[id(f)]])
            for f in missed
        ]
        rules = truth.get("rules") or miss_profile.Rules()
        measured = miss_profile.observability(run, wanted, rules, misses)
        seen, by_kind = measured, measured["by_kind"]
    out.append(figure("router.observability", seen["fired"], seen["counted"], of="misses on this run"))
    for kind, counts in sorted(by_kind.items()):
        out.append(figure(f"router.observability.{kind}", counts["fired"], counts["counted"], of="misses"))
    return out


def _sweep(state: Mapping[str, Any], truth: Mapping[str, Any]) -> list[Figure]:
    # Not `sweep_metrics.measure`: it returns shares without their counts, which every figure here shows, and most of
    # its measures need candidates and regions a person has judged, which a run has none of.
    pages, reports = state.get("pages") or {}, list(state.get("reports") or [])
    found, wanted = list(state.get("facts") or []), list(truth.get("facts") or [])
    flagged: dict[int, set[str]] = collections.defaultdict(set)
    swept: set[str] = set()
    raised = recovered = 0
    for report in reports:
        for lane in report["lanes"]:
            flagged[int(report["page"])].update(lane["flagged"])
            swept.update(str(i) for i in lane["sweep_answer_ids"] or [])
            raised += lane["regions_raised"]
            recovered += lane["sweep_recovered"]
    misses: list[sweep_metrics.Miss] = []
    if pages and wanted:
        pairs, missed, _ = live_score.match_facts(found, wanted, by_field=True)
        gold = [(t, False) for t in missed]
        gold += [(t, True) for f, t in pairs if swept.intersection(str(i) for i in f.get("answer_ids") or [])]
        for fact, got in gold:
            words = (pages.get(str(fact["page"])) or {}).get("words", [])
            at = set(miss_profile.locate(words, fact))
            misses.append(
                sweep_metrics.Miss(str(fact["kind"]), got or bool(at & flagged[int(fact["page"])]), recovered=got)
            )
    out = []
    kinds: list[str | None] = [None, *sorted({m.kind for m in misses})]
    for kind in kinds:
        of = [m for m in misses if kind is None or m.kind == kind]
        tail = f".{kind}" if kind else ""
        out.append(figure(f"sweep.recall{tail}", sum(m.flagged for m in of), len(of), gate=0.60, of="gold misses"))
        out.append(figure(f"sweep.recovery{tail}", sum(m.recovered for m in of), len(of), of="gold misses"))
    out.append(figure("detector_precision", 0, 0))
    out.append(figure("sweep.confirmation_rate", recovered, raised, of="regions raised"))
    return out


def _spent_over(state: Mapping[str, Any]) -> tuple[int, int]:
    """The pages the whole spend, and the second lane's, were for. A run that stopped paid for some pages it did
    not finish; one still waiting for the second lane has cost it nothing."""
    if state.get("read") is None:
        return len(state.get("pages") or {}), len(state.get("pages") or {})
    paid = set(state.get("asked", state.get("paid_for", state["read"])))
    return len(paid), len(paid - set(state.get("not_finished") or ()))


def _lanes(
    state: Mapping[str, Any],
    calls: Sequence[Mapping[str, Any]],
    failed: Sequence[Mapping[str, Any]],
    spent_over: tuple[int, int],
) -> list[Figure]:
    rates = lane_report.summarise(list(state.get("reports") or []))
    pages = rates["pages"]
    out = [
        figure(f"rate.{name}", round(rates["rates"].get(name, 0.0) * pages), pages, of="pages read")
        for name in ("first_pass", "check_failure", "qa_risk", "sweep")
    ]
    groups = [(lane, [c for c in calls if c["lane"] == lane]) for lane in LANES]
    groups += [(f"{lane}.sweep", [c for c in own if c["task"] == "T-07s"]) for lane, own in groups]
    for name, own in groups:
        n = len(own)
        out.append(figure(f"calls.{name}", n, n, kind="total", of="calls"))
        for label, key in TOKEN_COUNTS:
            total = sum(c["usage"][key] for c in own)
            out.append(figure(f"tokens_{label}.{name}", total, n, kind="total", of="calls"))
        out.append(figure(f"cost_pounds.{name}", sum(c["pounds"] for c in own), n, kind="total", of="calls"))
        for q in (50, 95):
            seconds = _percentile([c["seconds"] for c in own], q)
            out.append(figure(f"latency_p{q}_seconds.{name}", seconds, n, kind="total", of="calls"))
    chains = [r["lanes"] for r in state.get("reports") or [] if not r.get("failed")]
    second = [chain for chain in chains if len(chain) > 1]
    sampled_only = sum(1 for chain in second if set(chain[0]["groups"]) == {"qa"})
    lane2 = sum(c["pounds"] for c in calls if c["lane"] == "lane2")
    sample_cost = lane2 * sampled_only / len(second) if second else 0.0
    out.append(figure("cost_pounds.blind_sample", sample_cost, sampled_only, kind="total", of="sample-only pages"))
    lost = [c for c in failed if not c.get("unused")]
    out.append(
        figure(
            "cost_pounds.retries_and_failed",
            sum(c["pounds"] for c in lost),
            len(lost),
            kind="total",
            of="charged calls",
        )
    )
    unused = [c for c in failed if c.get("unused")]  # a page's share of a saved answer a replay never asked for
    pounds, answers = sum(c["pounds"] for c in unused), sum(c["unused"] for c in unused)
    out.append(figure("cost_pounds.answers_not_used", pounds, answers, kind="total", of="page answers"))
    every = [*calls, *failed]  # each charge, answered or not
    sonnet = sum(c["pounds"] for c in every if c["lane"] == "lane2")
    everything = sum(c["pounds"] for c in every)
    for name, pounds, over in (
        ("cost_per_1000_pages", everything, spent_over[0]),
        ("sonnet_cost_per_1000_pages", sonnet, spent_over[1]),
    ):
        out.append(figure(name, pounds * 1000, over if every else 0, kind="rate", of="source pages"))
    return out


def _pages(state: Mapping[str, Any]) -> list[Figure]:
    pages = state.get("pages") or {}
    copies = _unread_copies(state)
    failed = [p for n, p in pages.items() if p.get("failed") and n not in copies]
    out = [
        figure("pages_failed", len(failed), len(pages), of="pages"),
        figure("pages_copies_not_read", len(copies), len(pages), of="pages"),
    ]
    for reason, n in sorted(collections.Counter(str(p.get("reason")) for p in failed).items()):
        out.append(figure(f"pages_failed.{reason}", n, len(failed), of="failed pages"))
    out.append(figure("unreadable_pages", sum(bool(p.get("unreadable")) for p in pages.values()), len(pages)))
    regions = collections.Counter(state.get("regions") or [])
    for reason in ("no_fact", "unreadable", "struck", "not_asked", "conflict", "unresolved_after_escalation"):
        out.append(figure(f"regions_per_1000_pages.{reason}", regions[reason] * 1000, len(pages), kind="rate"))
    out.append(figure("identifiers_sent", state.get("leaked", 0), state.get("texts_sent", 0), kind="zero", of="texts"))
    seconds = state.get("seconds") or 0.0  # None: a resumed or replayed run has no one session to time
    out.append(figure("time_to_complete_seconds", seconds, 1 if seconds else 0, kind="total", of="run"))
    out.append(figure("time_to_first_use", 0, 0))
    out.append(figure("capacity_simulation", 0, 0))
    return out


def _unread_copies(state: Mapping[str, Any]) -> dict[str, int]:
    """Each copy the job never sent to a model, and the page it copies. A page with a report was sent; the old
    pipeline leaves no reports, so the run's own list of pages asked about counts too."""
    sent = {int(r["page"]) for r in state.get("reports") or []} | {int(n) for n in state.get("asked") or []}
    return {
        n: int(p["copy_of"])
        for n, p in (state.get("pages") or {}).items()
        if p.get("copy_of") is not None and p.get("failed") and int(n) not in sent
    }


def _expected_on_originals(state: Mapping[str, Any], truth: Mapping[str, Any]) -> Mapping[str, Any]:
    """The truth with each fact of an unread copy on the page it copies, once."""
    copies = _unread_copies(state)
    if not copies:
        return truth

    def same(fact: Mapping[str, Any], page: int) -> tuple[Any, ...]:
        fields = repr(sorted((fact.get("fields") or {}).items()))
        return page, fact["kind"], fact["value"], fact.get("event_date"), fields

    facts = [f for f in truth.get("facts") or [] if str(f["page"]) not in copies]
    already = {same(f, int(f["page"])) for f in facts}
    for fact in truth.get("facts") or []:
        original = copies.get(str(fact["page"]))
        if original is not None and same(fact, original) not in already:
            facts.append({**fact, "page": original})
    return {
        **truth,
        "facts": facts,
        "pages": [p for p in truth.get("pages") or [] if str(p["page"]) not in copies],
    }


def _only(state: Mapping[str, Any], truth: Mapping[str, Any]) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    """A run that stopped is scored on the pages it read (`state["read"]`)."""
    if state.get("read") is None:
        return state, truth
    read = {int(n) for n in state["read"]}
    return (
        {
            **state,
            "pages": {n: p for n, p in (state.get("pages") or {}).items() if int(n) in read},
            "facts": [f for f in state.get("facts") or [] if int(f["page"]) in read],
            "reports": [r for r in state.get("reports") or [] if int(r["page"]) in read],
        },
        {**truth, "facts": [f for f in truth.get("facts") or [] if int(f["page"]) in read]},
    )


def figures(
    state: Mapping[str, Any],
    calls: Sequence[Mapping[str, Any]],
    truth: Mapping[str, Any],
    *,
    failed: Sequence[Mapping[str, Any]] = (),
) -> list[Figure]:
    every = len(state.get("pages") or {})
    spent_over, waiting = _spent_over(state), len(state.get("not_finished") or ())
    state, truth = _only(state, _expected_on_originals(state, truth))
    return [
        figure("pages_read", len(state.get("pages") or {}) - len(_unread_copies(state)), every, of="pages"),
        figure("pages_not_finished", waiting, every, of="pages"),
        *_accuracy(state, truth),
        *_router(state, truth),
        *_sweep(state, truth),
        *_lanes(state, calls, failed, spent_over),
        *_pages(state),
    ]
