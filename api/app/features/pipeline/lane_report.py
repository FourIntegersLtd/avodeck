"""The figures the evaluation reads from the stored lane reports (the lane columns of `page_stage_results`,
decision 0049 rule 3 and audit B9). Pure: counts only. A page that failed is counted and left out of every average.
Nothing in the app calls `summarise`: the evaluation does (work package P1h).

A page's report is `{"failed", "lane_reached", "lanes": [{"lane", "action", "reasons", "groups", "facts", "added",
"regions_raised", "regions_open", "sweep_recovered", "sweep_answer_ids", "flagged"}]}`; `from_rows` builds it from
the page's rows. Only the rows of each page's current reading count
(`repo.lane_result_rows`). Sweep recall against gold misses needs the gold set: `flagged` (word ids the sweep raised)
and
`sweep_answer_ids` (which facts the sweep's question produced, by `facts.answer_ids`) are what it is worked out
from."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

_GROUPS = {"check_failure": ("check_failure",), "qa_risk": ("qa", "risk"), "sweep": ("sweep",)}


_NO_ANSWER = {"provider_error", "schema", "truncated", "refused", "refused_with_candidates"}
_LANE = (
    "lane",
    "action",
    "reasons",
    "facts",
    "added",
    "regions_raised",
    "regions_open",
    "sweep_recovered",
    "sweep_answer_ids",
)


def from_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One report for each page row (`extract`, `extract_failed`) of `page_stage_results`, in the rows' order, with
    the lane rows of the same page and stage version. The enum arrays may be read as `text[]`. Rows of an earlier
    reading of a page are left out."""
    current: dict[Any, int] = {}
    for r in rows:
        current[r["page_id"]] = max(current.get(r["page_id"], 1), r.get("reading", 1))
    rows = [r for r in rows if r.get("reading", 1) == current[r["page_id"]]]
    read = {(r["page_id"], r["stage_version"]) for r in rows if r["lane"] is None and not r["failed"]}
    rows = [r for r in rows if not (r["stage"].endswith("_failed") and (r["page_id"], r["stage_version"]) in read)]
    lanes: dict[tuple[Any, int, bool], list[Mapping[str, Any]]] = {}
    for row in rows:
        if row["lane"] is not None:
            key = (row["page_id"], row["stage_version"], row["stage"].endswith("_failed"))
            lanes.setdefault(key, []).append(row)
    return [
        {
            "failed": row["failed"],
            "lane_reached": row["lane_reached"],
            "lanes": [
                {
                    **{name: lane[name] for name in _LANE},
                    "groups": lane["reason_groups"],
                    "flagged": lane["flagged_word_ids"],
                }
                for lane in sorted(
                    lanes.get((row["page_id"], row["stage_version"], row["failed"]), []), key=lambda r: r["lane"]
                )
            ],
        }
        for row in rows
        if row["lane"] is None
    ]


def summarise(reports: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    done = [r for r in reports if not r.get("failed")]
    rates: dict[str, float] = {}
    added: Counter[int] = Counter()
    sweep: Counter[str] = Counter()
    sampled = with_more = 0
    first = [r["lanes"][0] for r in done if r["lanes"]]
    if first:  # over the pages a model lane read: not those lane 0 set aside or that were never read
        rates["first_pass"] = sum(1 for lane in first if not lane["groups"]) / len(first)
        for name, groups in _GROUPS.items():
            rates[name] = sum(1 for lane in first if set(groups) & set(lane["groups"])) / len(first)
    for report in done:
        lanes = report["lanes"]
        for lane in lanes:
            added[lane["lane"]] += lane["added"]
            sweep["raised"] += lane["regions_raised"]
            sweep["recovered"] += lane["sweep_recovered"]
        if lanes:
            sweep["open"] += lanes[-1]["regions_open"]
        if (
            len(lanes) > 1
            and "qa" in lanes[0]["groups"]
            and "check_failure" not in lanes[0]["groups"]
            and not _NO_ANSWER & set(lanes[1].get("reasons") or ())  # a failed second look says nothing either way
        ):
            sampled += 1  # the blind sample is drawn from pages that passed: router recall is read from these
            with_more += lanes[1]["added"] > 0
    return {
        "pages": len(done),
        "failed_pages": len(reports) - len(done),
        "rates": rates,
        "facts_per_lane": dict(added),
        "router": {"sampled": sampled, "sampled_with_more": with_more},
        "sweep": {key: sweep[key] for key in ("raised", "recovered", "open")},
    }
