# P1d. The lane router

Branch `slice/a-lane-router`. Act as pipeline-owner (`.claude/agents/pipeline-owner.md`); for files marked (F), as foundation-owner.

## Goal
Decide, from checks the server can make, whether a page's answer stands or goes to a stronger model. Hold each model lane's quota so that calls are admitted only when there is room.

## Read first
- `docs/decisions/0049-escalation-by-verification.md`: "2. Cheap first, escalate on verification".
- `docs/chatgpt-audit-review.md`: "Part 2. Cheap first, escalate on evidence" and "B7. Capacity arithmetic after Part 1 (modelled)".
- `api/app/core/config.py` (`AiSettings`, `ProviderLimits`, the code that reads `BEDROCK_*`), `api/app/core/ai/cell.py`, `api/app/core/ai/kit.py` (how requests are limited and retried), `api/app/features/pipeline/coverage.py`.
- Load the `claude-api` skill for Haiku 5.5's thinking setting, if it is available.

## Files you may change
- New `api/app/features/pipeline/lane_types.py` (below), `lanes.py`, `lane_zero.py`
- (F) `api/app/core/config.py`; new `api/app/core/ai/lane_quota.py`; `api/app/core/ai/cell.py` only to accept lane model IDs; `api/.env.example`
- New `api/tests/unit/test_pipeline_lanes.py`, `test_pipeline_lane_zero.py`, `test_foundation_lane_config.py`, `test_foundation_lane_quota.py`

Every other path is off limits. Leave `BEDROCK_OVERFLOW_MODEL_IDS` working: it is retired in P1f.

## Shared types
Four packages are built at the same time and share these shapes. Create `api/app/features/pipeline/lane_types.py` **exactly as below, byte for byte**, whether or not you use all of it. The other three branches create the same file, so any difference becomes a merge conflict.

```python
"""Shapes shared by the lane modules (decision 0049). Word IDs are those of one page."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

RegionReason = Literal["no_fact", "unreadable", "struck", "not_asked", "conflict", "unresolved_after_escalation"]


@dataclass(frozen=True)
class PageWord:
    word_id: str
    text: str
    polygon: tuple[float, ...] | None = None
    confidence: float | None = None
    handwritten: bool = False
    struck: bool = False


@dataclass(frozen=True)
class Occurrence:
    """A table row, a line or a clause. `occurrence_id` is its first word's ID."""

    occurrence_id: str
    kind: Literal["row", "line", "clause"]
    word_ids: tuple[str, ...]


@dataclass(frozen=True)
class FieldValue:
    value: str | bool
    word_ids: tuple[str, ...]
    alternates: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class PointedFact:
    """A fact whose values the server built from the cited words."""

    kind: str
    entry_anchor: str
    occurrence_id: str
    fields: Mapping[str, FieldValue]
    value: str
    word_ids: tuple[str, ...]
    clinician_role: str | None = None
    answer_ids: tuple[str, ...] = ()
    incomplete: bool = False
    conflicts: Mapping[str, tuple[FieldValue, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class Candidate:
    """A region that looks like a fact and is cited by none."""

    candidate_id: str
    classes: tuple[str, ...]
    kinds: tuple[str, ...]
    word_ids: tuple[str, ...]
    occurrence_id: str | None = None
    context: Mapping[str, str] = field(default_factory=dict)
    check: str | None = None
    rank: float = 0.0


@dataclass(frozen=True)
class UnresolvedRegion:
    word_ids: tuple[str, ...]
    reason: RegionReason
```

Pack rules come from `MergedPack.extraction_rules()`, built in package P1e (`docs/plans/pipeline-v4-briefs/P1e.md` gives every slot's name and shape). If `api/app/core/pack_extraction.py` is not on `build/pipeline-v4` yet, take the rules as a parameter typed with a small `Protocol` in your own module that names only the slots you use, and give the tests a plain stand-in. Do not create anything under `api/app/core/` for this.

Your module must be pure: no database, no model call, no clock, no logging of page text. A later package (P1f) connects it to `service.py`, so **do not touch `service.py`, `repo.py` or `extract.py`**.

## Build
1. (F) Settings, read from the environment: `PIPELINE_LANES` (default off); `BEDROCK_LANE1_MODEL_ID`, `BEDROCK_LANE2_MODEL_ID`, `BEDROCK_LANE3_MODEL_ID`, each checked with the existing `in_region_model_id`; an unset lane is absent. Thresholds: `LANE_MAX_REJECTED_SHARE` 0.2, `LANE_MAX_UNRESOLVED_REGIONS` 3, `LANE_QA_SAMPLE_RATE` (default 0.02), `SWEEP_BATCH_REGIONS` 8. Per lane, as `BEDROCK_LANE<n>_…`: input and output TPM, tokens per day, output burndown weight, RPM, concurrency, burst, `max_tokens` for a page batch, a sweep question and a retry, the largest single and total in-flight reservation, and the thinking setting. Quota values the cell has not set stay unset: do not invent AWS limits. A lane that is switched on without the quota it needs is refused at start-up with a clear message. The burndown weights in ADR 0049 may be defaults keyed by lane.
2. (F) `lane_quota.LaneQuota`: pure accounting with the clock passed in. `admit(input_tokens, max_tokens, now)` reserves `input + max_tokens`, unweighted; `settle(...)` replaces the reservation with input plus cache writes plus output times the weight; `release(...)` gives it back on a timeout or failure; a retry reserves again. It never admits past TPM, RPM, tokens per day, concurrency, burst or the in-flight limit. It says how long to wait.
3. `lane_zero.is_empty(words, page)`: true only for a page that is certainly blank, a cover or a separator sheet with nothing a fact could rest on. When unsure it says no. Any date, number with a unit, or pack term means no. Never decide on word count alone: in the 900-page corpus 50 pages have fewer than 40 words, and 47 of them hold expected facts (`evals/miss-profile.md`, package P0a).
4. `lanes.decide(outcome: LaneOutcome, config, rules, sampler) -> Decision`. `LaneOutcome` holds only counts and codes: lane, facts kept and refused, coverage reason, unresolved regions, sweep candidates and their kinds, kinds of fact found, whether the page was refused, truncated, broke the schema, or failed after retries. `Decision` is `accept`, `escalate` or `stop`, with every reason that fired, and one group per reason out of `check_failure`, `risk`, `qa`, `sweep`.
5. The risk list reads the sweep's candidate kinds as well as the facts, so a high-stakes fact the lane missed can still trip it. Sampling is a hash of case, page and a version, so a re-run makes the same choice. Pass IDs in as opaque strings.
6. A QA re-run is marked as blind. It never replaces the first answer.
7. Lane 3 is chosen only for a handwriting page, only when its ID is set, and the decision carries `needs_masked_image=True`. An absent lane is skipped. With nothing stronger left, the page stops and its open regions become `unresolved_after_escalation`.

## Tests to write first
`test_pipeline_lanes.py`: each check just below, at and just above its limit; each of truncated, schema, provider error and refusal with candidates; `test_a_missed_prescription_still_trips_the_risk_list`; `test_sampling_repeats_for_the_same_page`; `test_all_reasons_are_reported_not_only_the_first`; `test_an_absent_lane_is_skipped`; `test_lane_three_needs_handwriting_and_a_masked_image`; `test_a_blind_sample_never_replaces_the_answer`; `test_it_runs_under_the_fixture_pack`.
`test_pipeline_lane_zero.py`: blank, separator and cover pages are empty; a cover with a date, a faint scan with few words and a page with one result are not.
`test_foundation_lane_config.py`: `eu.`, `global.` and ARN IDs are refused for each lane; lanes are off by default; defaults are as above; a lane without its quota is refused at start-up.
`test_foundation_lane_quota.py`: `test_a_five_page_haiku_call_reserves_19500_and_settles_at_62500` (7,500 in, 5,500 out, limit 12,000, weight 10); release on failure; a retry reserves again; no limit is ever passed, in a seeded run of random calls.

## Acceptance check
From plan section B9: router recall at or above 0.95 (measured at paid run 3); identifiers sent to AI, zero. Nothing changes with `PIPELINE_LANES` off.

## AGENTS.md rules that matter most here
1 (no opinion; only fixed reason labels), 2 (every value comes from cited words), 5 (in-region models, IDs from config), 6 (no page text in logs, errors or test output), 7 (identifiers out before AI), 11 (no country, case type or specialty in code or prompts).

## Rules for this session

- Work only on the branch named above. Create it from `origin/build/pipeline-v4`, not `main`. Use the `tdd-feature` skill.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(pipeline): …`. Then write the smallest code that passes and commit as `feat(pipeline): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322.
- Keep to the file list. If another file must change, do not change it: say so in the PR.
- Commit small and push. Open the PR against `build/pipeline-v4` as a **draft** and leave it a draft: the full suite runs once at the end. So run the unit tests for your files, `tests/guards`, `make lint` and `make check-spec` yourself and give each result. Say plainly which tests you could not run (for example, no local database).
- Copy `docs/spec/reviewer-checklist.md` into the PR and tick it. Do not merge. Finish by reporting the PR number.
- Never report a number you did not measure.
